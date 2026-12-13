"""The segment stage: prompts.json -> masks/{character,shadow,occluders/<id>}, logs/segment.json."""

import logging
import shutil
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

from thunkin import registry
from thunkin.errors import ContractError, UserInputError
from thunkin.io import ffmpeg
from thunkin.io.frames import frame_name
from thunkin.io.project import Project
from thunkin.io.stagelog import update_stage_log
from thunkin.segment.postprocess import PostProcess, postprocess
from thunkin.segment.prompts import load_prompts
from thunkin.segment.propagation import check_prompts
from thunkin.types import FrameSource, Mask, PointPrompt, ShotSpan

log = logging.getLogger("thunkin.segment")


def check_masks(masks: dict[int, Mask], span: ShotSpan, size: tuple[int, int], who: str) -> None:
    """Enforce the Segmenter contract: every frame, (H, W) uint8, values 0/255 only."""
    want = set(range(span.start_frame, span.end_frame + 1))
    if set(masks) != want:
        missing = sorted(want - set(masks))[:5]
        raise ContractError(f"{who}: masks must cover every frame of {span.shot_id} ({missing}...)")
    w, h = size
    for i, m in masks.items():
        if not isinstance(m, np.ndarray) or m.dtype != np.uint8 or m.shape != (h, w):
            got = getattr(m, "dtype", type(m)), getattr(m, "shape", None)
            raise ContractError(f"{who}: mask {i} must be uint8 {(h, w)}, got {got}")
        if not np.isin(m, (0, 255)).all():
            raise ContractError(f"{who}: mask {i} has values other than 0 and 255")


def _ranges(frames: Sequence[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for f in frames:
        if out and f == out[-1][1] + 1:
            out[-1][1] = f
        else:
            out.append([f, f])
    return out


def run_segment(
    project: Project,
    shot_id: str,
    char_id: str,
    *,
    backend: str = "colorkey",
    device: str = "cpu",
    post: PostProcess | None = None,
    backend_kwargs: dict[str, Any] | None = None,
    subtract_occluders: bool = True,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Segment the character (and its shadow and occluders, if prompted) in one shot.

    Writes every mask directory through `Project.write_masks` (atomic), removes mask
    directories whose prompts were deleted, and records the run in logs/segment.json.
    Occluder masks are subtracted from the character and shadow masks: an
    occluder is in front by definition, so its pixels are never visible character pixels.
    Returns the log record.
    """
    t_start = time.perf_counter()
    post = post or PostProcess()
    say = progress or (lambda _msg: None)
    span = project.shot(shot_id)
    prompts = load_prompts(project, shot_id, char_id)
    size = (project.width, project.height)
    if not prompts.character:
        raise UserInputError(f"{shot_id}/{char_id}: prompts.json has no character clicks")
    for pts in [prompts.character, prompts.shadow, *prompts.occluders.values()]:
        check_prompts(span, pts, size)
    frames = project.frames(shot_id)
    timings: dict[str, float] = {}
    warnings: list[str] = []

    def make(target: str) -> Any:
        kwargs = dict(backend_kwargs or {})
        kwargs.setdefault("device", device)
        kwargs["target"] = target  # "object" | "occluder" | "shadow"; see backend docs
        t = time.perf_counter()
        seg = registry.get("segment", backend, **kwargs)
        timings[f"load_{target}_s"] = round(time.perf_counter() - t, 3)
        return seg

    def segment(seg: Any, pts: list[PointPrompt], what: str) -> dict[int, Mask]:
        say(f"segmenting {what} ({len(frames)} frames, backend {backend})")
        t = time.perf_counter()
        masks = seg.segment(frames, pts)
        timings[f"{what}_s"] = round(time.perf_counter() - t, 3)
        check_masks(masks, span, size, f"backend '{backend}' ({what})")
        return masks

    seg = make("object")
    raw: dict[str, dict[int, Mask]] = {"character": segment(seg, prompts.character, "character")}
    expansion = getattr(seg, "last_expansion", None)  # sam2 one-click expansion, if it ran
    occ_seg = make("occluder") if any(prompts.occluders.values()) else None
    for occ_id, pts in prompts.occluders.items():
        if pts:
            raw[f"occluders/{occ_id}"] = segment(occ_seg, pts, f"occluder {occ_id}")
    if prompts.shadow:
        raw["shadow"] = segment(make("shadow"), prompts.shadow, "shadow")

    t = time.perf_counter()
    masks = {k: postprocess(v, post) for k, v in raw.items()}
    occ_keys = [k for k in masks if k.startswith("occluders/")]
    if subtract_occluders and occ_keys:
        for kind in ("character", "shadow"):
            if kind in masks:
                for i, m in masks[kind].items():
                    occ = np.any([masks[o][i] > 0 for o in occ_keys], axis=0)
                    masks[kind][i] = np.where(occ, 0, m).astype(np.uint8)
    timings["postprocess_s"] = round(time.perf_counter() - t, 3)

    t = time.perf_counter()
    for key, ms in masks.items():
        kind, _, occ_id = key.partition("/")
        project.write_masks(shot_id, char_id, ms, kind=kind, occ_id=occ_id or None)
    stale = []
    if not prompts.shadow:
        stale.append(project.masks_dir(shot_id, char_id, "shadow"))
    occ_root = project.char_dir(shot_id, char_id) / "masks" / "occluders"
    if occ_root.is_dir():
        live = {k.split("/", 1)[1] for k in occ_keys}
        stale += [p for p in occ_root.iterdir() if p.is_dir() and p.name not in live]
    for p in stale:
        if p.is_dir():
            shutil.rmtree(p)
            warnings.append(f"removed {p.relative_to(project.root)}: its prompts are gone")
    timings["write_s"] = round(time.perf_counter() - t, 3)

    char = masks["character"]
    areas = np.array([int(np.count_nonzero(char[i])) for i in sorted(char)])
    empty = [i for i in sorted(char) if not char[i].any()]
    if empty:
        warnings.append(f"character mask is empty on {len(empty)} frames: {_ranges(empty)}")
    total = time.perf_counter() - t_start
    timings["total_s"] = round(total, 3)
    timings["per_frame_s"] = round(total / len(frames), 4)
    record = {
        "backend": backend,
        "backend_version": getattr(seg, "version", "unknown"),
        "device": device,
        "backend_params": seg.params() if hasattr(seg, "params") else {},
        "postprocess": post.as_dict(),
        "subtract_occluders": subtract_occluders,
        "frames": len(frames),
        "shot": [span.start_frame, span.end_frame],
        "resolution": [project.width, project.height],
        "prompt_frames": sorted({p.frame for p in prompts.character}),
        "outputs": sorted(masks),
        "character_area_px": {
            "min": int(areas.min()),
            "median": float(np.median(areas)),
            "max": int(areas.max()),
        },
        "empty_frames": len(empty),
        "timings": timings,
        **({"expansion": expansion} if expansion else {}),
        "warnings": warnings,
    }
    for w in warnings:
        log.warning("%s/%s: %s", shot_id, char_id, w)
    latest = {
        "backend": backend,
        "params": {"shot": shot_id, "char": char_id, "device": device, **record["backend_params"]},
        "timings_s": timings,
        "warnings": warnings,
    }
    update_stage_log(project.logs_dir, "segment", f"{shot_id}/{char_id}", record, latest=latest)
    return record


_COLORS = {"character": (255, 70, 60), "shadow": (60, 110, 255), "occluders": (255, 220, 40)}


def overlay(frame: np.ndarray, layers: list[tuple[str, Mask]], alpha: float = 0.45) -> np.ndarray:
    """Tint each mask's pixels with its kind's colour and draw its outline in that colour."""
    out = frame.astype(np.float32)
    for kind, m in layers:
        sel = m > 0
        color = np.array(_COLORS[kind], np.float32)
        out[sel] = (1 - alpha) * out[sel] + alpha * color
    out_u8 = np.clip(out, 0, 255).astype(np.uint8)
    for kind, m in layers:
        contours, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(out_u8, contours, -1, _COLORS[kind], 1)
    return out_u8


def render_preview(
    project: Project,
    shot_id: str,
    char_id: str,
    out_path: str | Path,
    *,
    frames: FrameSource | None = None,
) -> Path:
    """Encode the shot with the masks drawn over it (character red, shadow blue, occluders
    yellow) and the global frame number in the corner, so the user can confirm the selection."""
    span = project.shot(shot_id)
    frames = frames or project.frames(shot_id)
    layers: list[tuple[str, dict[int, Mask]]] = [
        ("character", project.read_masks(shot_id, char_id))
    ]
    if project.masks_dir(shot_id, char_id, "shadow").is_dir():
        layers.append(("shadow", project.read_masks(shot_id, char_id, kind="shadow")))
    occ_root = project.char_dir(shot_id, char_id) / "masks" / "occluders"
    if occ_root.is_dir():
        for p in sorted(occ_root.iterdir()):
            if p.is_dir():
                ms = project.read_masks(shot_id, char_id, kind="occluders", occ_id=p.name)
                layers.append(("occluders", ms))
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="thunkin-preview-") as tmp:
        for i, frame in frames.iter():
            img = overlay(frame, [(kind, ms[i]) for kind, ms in layers])
            cv2.putText(img, str(i), (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
            Image.fromarray(img).save(Path(tmp) / frame_name(i))
        ffmpeg.encode(tmp, out, project.fps, start_number=span.start_frame)
    return out
