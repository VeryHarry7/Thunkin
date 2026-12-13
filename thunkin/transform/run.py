"""Transform stage runner: edit.json -> layers -> anchors -> transformed full-frame layers + log.

Reads (via `Project`): source frames, `masks/character` (and `masks/shadow` if present),
`edits/<edit_id>/edit.json`.
Writes:
- `layers/character`, `layers/shadow` (cropped RGBA + index.json; contract),
- `edits/<edit_id>/transformed/{character,shadow}/%06d.png` (full-frame RGBA; contract),
- `edits/<edit_id>/cache/anchors.json` (`mode`, `anchors` = smoothed anchors used by global
  frame; also raw per frame; not a contract; `anchor_jitter` is measured on it),
- `logs/transform.json` via `StageLog`.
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


def run_transform(project: Project, shot: str, char: str, edit_id: str) -> TransformResult:
    """Apply the edit's scale operation to every frame of `shot` and write the outputs."""
    doc = read_edit(project, shot, char, edit_id)
    where = str(project.edit_json_path(shot, char, edit_id))
    op = check_operations(doc, where)
    backend_name = doc["backends"].get("transform") or DEFAULT_BACKEND
    backend = registry.get("transform", backend_name)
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
        for i in range(span.start_frame, span.end_frame + 1):
            c, s = backend.apply(i, layers.character[i], layers.shadow[i], ctx)
            out_char[i] = c
            out_shadow[i] = s if s is not None else np.zeros_like(c)
            src_alpha = layers.character[i][..., 3]
            if _touches_edge(c[..., 3]) and not _touches_edge(src_alpha):
                clipped.append(i)
    warnings = list(track.warnings)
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
    slog.extra.update(stats)
    slog.write(project.logs_dir)
    log.info("transform %s/%s/%s: %s", shot, char, edit_id, stats)
    return TransformResult(doc, anchors_doc, stats, warnings)
