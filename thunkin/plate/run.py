"""Plate stage runner: masks -> holes -> camera analysis -> backend -> plate frames + cache + log.

Outputs (all paths via `Project`, except the non-contract cache):
- `shots/<shot>/characters/<char>/plate/%06d.png` — every frame of the shot (contract).
- `shots/<shot>/shot.json` — `camera` set to `static` / `pan` / `other`.
- `shots/<shot>/characters/<char>/cache/holes/%06d.png` — the dilated hole the plate filled, 0/255
  (ARCHITECTURE section 2; read by the eval harness), and
  `shots/<shot>/characters/<char>/cache/camera.json` — per-frame offsets and residuals.
- `logs/plate.json` — via `StageLog`.
"""

from __future__ import annotations

import json
import logging
import shutil
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from thunkin import registry
from thunkin.errors import ContractError, UserInputError
from thunkin.io import ffmpeg
from thunkin.io.atomic import atomic_dir, atomic_write_json
from thunkin.io.frames import frame_name
from thunkin.io.project import Project
from thunkin.io.stagelog import StageLog
from thunkin.plate.camera import CameraAnalysis, analyse_camera
from thunkin.plate.holes import build_holes
from thunkin.types import Frame, Mask

log = logging.getLogger("thunkin.plate")

DEFAULT_BACKEND = "median+telea"


def plate_cache_dir(project: Project, shot_id: str, char_id: str) -> Path:
    """The character's cache directory (ARCHITECTURE section 2: not a contract, except that the
    eval harness reads `holes/` from it)."""
    return project.char_dir(shot_id, char_id) / "cache"


def hole_cache_dir(project: Project, shot_id: str, char_id: str) -> Path:
    return plate_cache_dir(project, shot_id, char_id) / "holes"


def read_holes(project: Project, shot_id: str, char_id: str) -> dict[int, Mask]:
    """The dilated holes recorded by the last `build_plate` run (0/255 uint8 per frame)."""
    span = project.shot(shot_id)
    d = hole_cache_dir(project, shot_id, char_id)
    out = {}
    for i in range(span.start_frame, span.end_frame + 1):
        m = cv2.imread(str(d / frame_name(i)), cv2.IMREAD_GRAYSCALE)
        if m is None:
            raise ContractError(f"missing cached plate hole {d / frame_name(i)}; run plate build")
        out[i] = m
    return out


def read_camera(project: Project, shot_id: str, char_id: str) -> CameraAnalysis:
    path = plate_cache_dir(project, shot_id, char_id) / "camera.json"
    if not path.is_file():
        raise ContractError(f"missing {path}; run plate build")
    return CameraAnalysis.from_json(json.loads(path.read_text("utf-8")))


def check_plate(src: dict[int, Frame], holes: dict[int, Mask], plates: dict[int, Frame]) -> None:
    """Contract: a plate for every frame, uint8 HxWx3, bit-identical to the source outside."""
    if set(plates) != set(src):
        raise ContractError(
            f"plate backend returned frames {sorted(set(plates) ^ set(src))[:5]} wrongly"
        )
    for i, f in src.items():
        p = plates[i]
        if p.dtype != np.uint8 or p.shape != f.shape:
            raise ContractError(f"plate {i}: expected uint8 {f.shape}, got {p.dtype} {p.shape}")
        out = holes[i] == 0
        if not np.array_equal(p[out], f[out]):
            raise ContractError(f"plate {i}: pixels outside the hole differ from the source")


@dataclass
class PlateResult:
    camera: CameraAnalysis
    stats: dict
    warnings: list[str]
    log_path: Path


def build_plate(
    project: Project,
    shot_id: str,
    char_id: str,
    *,
    backend: str = DEFAULT_BACKEND,
    margin_px: int = 6,
    **backend_kwargs: object,
) -> PlateResult:
    """Run the plate stage for one shot and character. See the module docstring for outputs."""
    if margin_px < 0:
        raise UserInputError(f"--margin-px must be >= 0, got {margin_px}")
    if shot_id not in project.shot_ids():
        raise UserInputError(f"unknown shot '{shot_id}'; shots: {', '.join(project.shot_ids())}")
    span = project.shot(shot_id)
    stage = StageLog("plate", backend, {"shot": shot_id, "char": char_id, "margin_px": margin_px})
    with stage.timer("read_s"):
        character = project.read_masks(shot_id, char_id, kind="character")
        shadow = None
        if project.masks_dir(shot_id, char_id, "shadow").is_dir():
            shadow = project.read_masks(shot_id, char_id, kind="shadow")
        frames = project.frames(span, cache_size=len(range(span.start_frame, span.end_frame + 1)))
        src = dict(frames.iter())
    stage.params["shadow"] = shadow is not None
    with stage.timer("holes_s"):
        holes = build_holes(character, shadow, margin_px=margin_px)
    with stage.timer("camera_s"):
        cam = analyse_camera(src, holes)
    builder = registry.get("plate", backend, camera=cam, **backend_kwargs)
    if hasattr(builder, "params"):
        stage.params.update(builder.params())
    with stage.timer("build_s"):
        plates = builder.build(frames, holes, margin_px=margin_px)
    with stage.timer("check_s"):
        check_plate(src, holes, plates)
    with stage.timer("write_s"):
        project.write_frames(project.plate_dir(shot_id, char_id), span, plates)
        cache = plate_cache_dir(project, shot_id, char_id)
        with atomic_dir(hole_cache_dir(project, shot_id, char_id)) as tmp:
            for i, m in holes.items():
                cv2.imwrite(str(tmp / frame_name(i)), m)
        atomic_write_json(cache / "camera.json", cam.to_json())
        info = project.shot_info(shot_id)
        info["camera"] = cam.camera
        project.write_doc("shot", project.shot_json_path(shot_id), info)
    for w in builder.warnings:
        stage.warn(w)
    stats = dict(builder.stats)
    stage.extra.update(
        {
            "camera": cam.camera,
            "camera_max_displacement_px": round(cam.max_displacement(), 4),
            "camera_median_residual": cam.params.get("median_residual"),
            "frames": len(src),
            "stats": stats,
            "cache_dir": str(cache.relative_to(project.root)),
        }
    )
    path = stage.write(project.logs_dir)
    log.info("plate %s/%s: camera %s, %s", shot_id, char_id, cam.camera, stats)
    return PlateResult(camera=cam, stats=stats, warnings=list(builder.warnings), log_path=path)


def preview(
    project: Project, shot_id: str, char_id: str, out: str | Path, *, compare: bool = False
) -> Path:
    """Encode the plate (or source | plate side by side with `compare`) to a video."""
    span = project.shot(shot_id)
    plate_dir = project.plate_dir(shot_id, char_id)
    if not plate_dir.is_dir():
        raise UserInputError(f"no plate for {shot_id}/{char_id}; run `thunkin plate build` first")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if not compare:
        project.read_frames(plate_dir, span)  # fails fast with a clear message if incomplete
        ffmpeg.encode(plate_dir, out, project.fps, start_number=span.start_frame)
        return out
    tmp = plate_cache_dir(project, shot_id, char_id) / ".plate_preview_tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        plates = project.read_frames(plate_dir, span)
        frames = project.frames(span)
        for i, p in plates.items():
            both = np.concatenate([frames.get(i), p], axis=1)
            cv2.imwrite(str(tmp / frame_name(i)), cv2.cvtColor(both, cv2.COLOR_RGB2BGR))
        ffmpeg.encode(tmp, out, project.fps, start_number=span.start_frame)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out
