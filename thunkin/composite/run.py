"""Composite stage runner: plate + transformed layers + occluders -> `composite/%06d.png` + log.

Reads (all via `Project`): source frames, `plate/`, `transformed/{character,shadow}`, `edit.json`,
`masks/{character,shadow}` (only to estimate the shadow darkness), `masks/occluders/<id>`. The
plate stage's recorded hole (`cache/holes/`, ARCHITECTURE section 2) is read when present and only
bounds where feathering may reach.
Writes `edits/<edit_id>/composite/%06d.png` for every frame of the shot and `logs/composite.json`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import cv2

from thunkin.composite.compositor import (
    DEFAULT_SHADOW_DARKNESS,
    composite_frame,
    estimate_shadow_darkness,
)
from thunkin.errors import ContractError, UserInputError
from thunkin.io.frames import frame_name
from thunkin.io.project import Project
from thunkin.io.stagelog import StageLog
from thunkin.transform.run import read_edit
from thunkin.types import Mask

log = logging.getLogger("thunkin.composite")

BACKEND = "feather_over"


def occluder_ids(project: Project, shot: str, char: str) -> list[str]:
    """Occluder ids in user order: the order of `prompts.json["occluders"]`, then any further
    occluder mask directories in name order."""
    ordered: list[str] = []
    prompts = project.prompts_path(shot, char)
    if prompts.is_file():
        doc = Project.read_doc("prompts", prompts)
        ordered = list(doc.get("occluders", {}))
    root = project.masks_dir(shot, char, "occluders", "_").parent
    on_disk = sorted(p.name for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
    return [o for o in ordered if o in on_disk] + [o for o in on_disk if o not in ordered]


def _read_holes(project: Project, shot: str, char: str) -> dict[int, Mask] | None:
    d = project.char_dir(shot, char) / "cache" / "holes"
    span = project.shot(shot)
    out: dict[int, Mask] = {}
    for i in range(span.start_frame, span.end_frame + 1):
        m = cv2.imread(str(d / frame_name(i)), cv2.IMREAD_GRAYSCALE)
        if m is None:
            return None
        out[i] = m
    return out


@dataclass
class CompositeResult:
    frames: int
    feather_px: float
    shadow_darkness: float
    shadow_pixels: int
    occluders: list[str]
    used_holes: bool
    warnings: list[str] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)


def run_composite(
    project: Project,
    shot: str,
    char: str,
    edit_id: str,
    *,
    feather_px: float | None = None,
    shadow_darkness: float | None = None,
) -> CompositeResult:
    """Composite every frame of `shot` for one edit. `feather_px` / `shadow_darkness` override
    `edit.json` / the per-shot estimate."""
    if shot not in project.shot_ids():
        raise UserInputError(f"unknown shot '{shot}'; shots: {', '.join(project.shot_ids())}")
    edit = read_edit(project, shot, char, edit_id)
    if edit["composite"].get("apply_cleanup"):
        raise UserInputError("edit.json asks for cleanup (Phase 3), which this build does not have")
    feather = float(edit["composite"]["feather_px"] if feather_px is None else feather_px)
    if feather < 0:
        raise UserInputError(f"feather_px must be >= 0, got {feather}")
    span = project.shot(shot)
    slog = StageLog(
        "composite", BACKEND, {"shot": shot, "char": char, "edit": edit_id, "feather_px": feather}
    )
    if not project.transformed_dir(shot, char, edit_id, "character").is_dir():
        raise UserInputError(
            f"no transformed/character for {shot}/{char}/{edit_id}; run `thunkin transform run`"
        )
    if not project.plate_dir(shot, char).is_dir():
        raise UserInputError(f"no plate for {shot}/{char}; run `thunkin plate build` first")

    with slog.timer("read_s"):
        n = span.end_frame - span.start_frame + 1
        source = dict(project.frames(span, cache_size=n).iter())
        plate = project.read_frames(project.plate_dir(shot, char), span)
        chars = project.read_full_layers(shot, char, edit_id, kind="character")
        has_shadow_layer = project.transformed_dir(shot, char, edit_id, "shadow").is_dir()
        shadows = (
            project.read_full_layers(shot, char, edit_id, kind="shadow")
            if has_shadow_layer
            else None
        )
        occ_ids = occluder_ids(project, shot, char)
        occ = {o: project.read_masks(shot, char, kind="occluders", occ_id=o) for o in occ_ids}
        holes = _read_holes(project, shot, char)
    if holes is None:
        slog.warn(
            f"{shot}/{char}: no plate hole cache (cache/holes); feathering is bounded by the "
            "layers' own alpha only"
        )

    darkness, dark_px = DEFAULT_SHADOW_DARKNESS, 0
    if shadow_darkness is not None:
        darkness = float(shadow_darkness)
    elif shadows is not None and project.masks_dir(shot, char, "shadow").is_dir():
        with slog.timer("shadow_s"):
            sh_masks = project.read_masks(shot, char, kind="shadow")
            ch_masks = project.read_masks(shot, char, kind="character")
            darkness, dark_px = estimate_shadow_darkness(source, plate, sh_masks, ch_masks)
        if dark_px == 0 and any(m.any() for m in sh_masks.values()):
            slog.warn(f"{shot}/{char}: too little shadow to estimate darkness; default used")

    out = {}
    with slog.timer("composite_s"):
        for i in range(span.start_frame, span.end_frame + 1):
            out[i] = composite_frame(
                plate[i],
                source[i],
                chars[i],
                None if shadows is None else shadows[i],
                [occ[o][i] for o in occ_ids],
                feather_px=feather,
                shadow_darkness=darkness,
                hole=None if holes is None else holes[i],
            )
    for i, f in out.items():
        if f.shape != source[i].shape:
            raise ContractError(f"composite frame {i} has shape {f.shape}")
    with slog.timer("write_s"):
        project.write_frames(project.composite_dir(shot, char, edit_id), span, out)

    for w in list(slog.warnings):
        log.warning(w)
    slog.extra.update(
        {
            "frames": len(out),
            "feather_px": feather,
            "shadow_darkness": round(darkness, 4),
            "shadow_darkness_pixels": dark_px,
            "occluders": occ_ids,
            "used_plate_holes": holes is not None,
            "has_shadow_layer": shadows is not None,
        }
    )
    slog.write(project.logs_dir)
    log.info(
        "composite %s/%s/%s: %d frames, darkness %.3f", shot, char, edit_id, len(out), darkness
    )
    return CompositeResult(
        frames=len(out),
        feather_px=feather,
        shadow_darkness=darkness,
        shadow_pixels=dark_px,
        occluders=occ_ids,
        used_holes=holes is not None,
        warnings=list(slog.warnings),
        stats=dict(slog.extra),
    )
