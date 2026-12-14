"""Transform stage runner: edit.json -> layers -> anchors -> transformed full-frame layers + log.

Reads (via `Project`): source frames, `masks/character` (and `masks/shadow` if present),
`edits/<edit_id>/edit.json`.
Writes:
- `layers/character`, `layers/shadow` (cropped RGBA + index.json; contract),
- `edits/<edit_id>/transformed/{character,shadow}/%06d.png` (full-frame RGBA; contract),
- `edits/<edit_id>/cache/anchors.json` (`mode`, `anchors` = smoothed anchors used by global
  frame; also raw per frame; not a contract; `anchor_jitter` is measured on it),
- `logs/transform.json` via `StageLog`.
For the ``ground`` anchor it also reads, when present, the plate stage's camera analysis
(`characters/<char>/cache/camera.json`, via `thunkin.plate.run.read_camera`) so the ground row
follows a vertical camera motion.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from thunkin import registry
from thunkin.errors import ContractError, UserInputError
from thunkin.io.atomic import atomic_write_json
from thunkin.io.project import Project
from thunkin.io.stagelog import StageLog
from thunkin.transform import scale as _scale  # noqa: F401  (registers the affine backend)
from thunkin.transform.layers import extract_layers
from thunkin.types import Layer, TransformContext

log = logging.getLogger("thunkin.transform")

DEFAULT_BACKEND = "affine"
SUPPORTED_OPERATIONS = ("scale",)


def scale_operation(
    factor: float,
    anchor: str = "feet",
    anchor_point: list[float] | None = None,
    smoothing_frames: int = 7,
) -> dict[str, Any]:
    return {
        "type": "scale",
        "factor": float(factor),
        "anchor": anchor,
        "anchor_point": None if anchor_point is None else [float(v) for v in anchor_point],
        "smoothing_frames": int(smoothing_frames),
    }


def write_edit(
    project: Project,
    shot: str,
    char: str,
    edit_id: str,
    operations: list[dict[str, Any]],
    *,
    feather_px: float = 2,
) -> dict[str, Any]:
    """Write `edits/<edit_id>/edit.json` (validated against the schema) and return it."""
    doc = {
        "edit_id": edit_id,
        "character": char,
        "operations": operations,
        "composite": {"feather_px": feather_px, "apply_cleanup": False},
        "backends": {
            "segment": None,
            "plate": None,
            "transform": DEFAULT_BACKEND,
            "cleanup": None,
        },
    }
    project.write_doc("edit", project.edit_json_path(shot, char, edit_id), doc)
    return doc


def read_edit(project: Project, shot: str, char: str, edit_id: str) -> dict[str, Any]:
    path = project.edit_json_path(shot, char, edit_id)
    if not path.is_file():
        raise UserInputError(
            f"no edit '{edit_id}' for {shot}/{char} ({path} is missing); create it with "
            "`thunkin transform run ... --scale <factor>`"
        )
    doc = Project.read_doc("edit", path)
    if doc["character"] != char:
        raise ContractError(f"{path}: edit is for character {doc['character']}, not {char}")
    return doc


def check_operations(doc: dict[str, Any], where: str = "edit.json") -> dict[str, Any]:
    """Return the single scale operation; any other operation type is a hard error."""
    ops = doc["operations"]
    for op in ops:
        if op.get("type") not in SUPPORTED_OPERATIONS:
            raise ContractError(
                f"{where}: operation type {op.get('type')!r} is not supported by this build "
                f"(supported: {', '.join(SUPPORTED_OPERATIONS)})"
            )
    if len(ops) != 1:
        raise UserInputError(f"{where}: {len(ops)} scale operations; combine them into one factor")
    return ops[0]


@dataclass
class TransformResult:
    edit: dict[str, Any]
    anchors: dict[str, Any]
    stats: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _touches_edge(alpha: np.ndarray) -> bool:
    return bool(alpha[0].any() or alpha[-1].any() or alpha[:, 0].any() or alpha[:, -1].any())


# vertical camera motion below this (px, over the shot) is treated as none
TILT_MIN_PX = 1.0


def _camera_dy(
    project: Project, shot: str, char: str, camera: str
) -> tuple[dict[int, float] | None, list[str], dict[str, Any]]:
    """For the ``ground`` anchor: the plate stage's per-frame vertical camera offsets, if it
    measured a vertical motion, plus warnings and log details."""
    from thunkin.plate.run import read_camera  # the plate stage owns this (non-contract) cache

    try:
        cam = read_camera(project, shot, char)
    except ContractError:
        cam = None
    if cam is None:
        if camera in ("static", "unknown"):
            return None, [], {"camera_analysis": "none"}
        return (
            None,
            [
                f"shot {shot}: anchor 'ground' keeps a fixed row in the frame, but the camera "
                f"is '{camera}' and no camera analysis from the plate stage was found; if the "
                "camera tilts, the ground row is wrong (run the plate stage first)"
            ],
            {"camera_analysis": "none"},
        )
    dys = {t: float(v[1]) for t, v in cam.offsets.items()}
    span = max(dys.values(), default=0.0) - min(dys.values(), default=0.0)
    info = {"camera_analysis": cam.camera, "camera_dy_range_px": round(span, 4)}
    if cam.camera == "other":
        return (
            None,
            [
                f"shot {shot}: anchor 'ground': the camera moves in a way that is not a plain "
                "pan (plate stage: 'other'); the ground row is kept fixed in the frame and may "
                "be wrong"
            ],
            info,
        )
    if span < TILT_MIN_PX:
        return None, [], info
    return dys, [], info


def run_transform(
    project: Project,
    shot: str,
    char: str,
    edit_id: str,
    *,
    backend_kwargs: dict[str, Any] | None = None,
) -> TransformResult:
    """Apply the edit's scale operation to every frame of `shot` and write the outputs.

    `backend_kwargs` go to the backend's constructor (e.g. a remote backend's provider and
    cost limit). A backend with `apply_shot` (remote backends, one job per shot) gets the whole
    shot at once instead of per-frame `apply` calls.
    """
    doc = read_edit(project, shot, char, edit_id)
    where = str(project.edit_json_path(shot, char, edit_id))
    op = check_operations(doc, where)
    backend_name = doc["backends"].get("transform") or DEFAULT_BACKEND
    ground_warnings: list[str] = []
    ground_info: dict[str, Any] = {}
    kwargs: dict[str, Any] = dict(backend_kwargs or {})
    if op.get("anchor") == "ground":
        try:
            cam_name = project.shot_info(shot).get("camera", "unknown")
        except ContractError:
            cam_name = "unknown"
        dy, ground_warnings, ground_info = _camera_dy(project, shot, char, cam_name)
        if dy is not None:
            kwargs["camera_dy"] = dy
    backend = registry.get("transform", backend_name, **kwargs)
    slog = StageLog("transform", backend_name, {"shot": shot, "char": char, "edit": edit_id, **op})

    with slog.timer("layers_s"):
        layers = extract_layers(project, shot, char)
    span = project.shot(shot)
    try:
        camera = project.shot_info(shot).get("camera", "unknown")
    except ContractError:
        camera = "unknown"
    ctx = TransformContext(
        shot=span,
        masks=layers.masks,
        tracks=None,
        params=op,
        width=project.width,
        height=project.height,
    )
    out_char: dict[int, Layer] = {}
    out_shadow: dict[int, Layer] = {}
    clipped: list[int] = []
    with slog.timer("anchors_s"):
        track = backend.anchors(ctx)
    with slog.timer("warp_s"):
        shot_out = None
        if hasattr(backend, "apply_shot"):
            shot_out = backend.apply_shot(
                layers.character, layers.shadow, ctx, logs_dir=project.logs_dir
            )
        for i in range(span.start_frame, span.end_frame + 1):
            if shot_out is not None:
                c, s = shot_out[i]
            else:
                c, s = backend.apply(i, layers.character[i], layers.shadow[i], ctx)
            out_char[i] = c
            out_shadow[i] = s if s is not None else np.zeros_like(c)
            src_alpha = layers.character[i][..., 3]
            if _touches_edge(c[..., 3]) and not _touches_edge(src_alpha):
                clipped.append(i)
    warnings = list(track.warnings) + ground_warnings
    if op["anchor"] == "point" and camera not in ("static", "unknown"):
        warnings.append(
            f"shot {shot}: anchor 'point' is a fixed point in the frame, but the camera is "
            f"'{camera}'; the point does not follow the scene in this build"
        )
    if clipped:
        warnings.append(
            f"shot {shot}: the scaled character reaches the frame edge in {len(clipped)} "
            "frames where the original did not; it is clipped there"
        )
    with slog.timer("write_s"):
        project.write_full_layers(shot, char, edit_id, out_char, kind="character")
        project.write_full_layers(shot, char, edit_id, out_shadow, kind="shadow")
        anchors_doc = track.to_json()
        atomic_write_json(project.anchors_json_path(shot, char, edit_id), anchors_doc)
    for w in warnings:
        slog.warn(w)
    stats = {
        "frames": len(out_char),
        "factor": op["factor"],
        "anchor": op["anchor"],
        "has_shadow": layers.has_shadow,
        "clamped_frames": len(track.clamped_frames),
        "interpolated_frames": len(track.interpolated_frames),
        "held_frames": len(track.held_frames),
        "clipped_frames": len(clipped),
        "empty_frames": sum(1 for m in layers.masks.values() if not m.any()),
    }
    if op["anchor"] == "ground":
        stats.update(
            {k: track.extra[k] for k in ("ground_row", "ground_row_source") if k in track.extra}
        )
        stats["ground_row_follows_camera"] = bool(track.extra.get("ground_row_follows_camera"))
        stats.update(ground_info)
    slog.extra.update(stats)
    if hasattr(backend, "stats"):
        slog.extra.update(backend.stats())  # remote backends: provider, job hash, timings, cost
    slog.write(project.logs_dir)
    log.info("transform %s/%s/%s: %s", shot, char, edit_id, stats)
    return TransformResult(doc, anchors_doc, stats, warnings)
