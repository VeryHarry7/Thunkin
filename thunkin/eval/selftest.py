"""Harness self-check: install the ground truth as if a perfect pipeline had produced it.

`install_gt_outputs` writes, into a project directory, every stage output that can be derived
from `gt/`: character/shadow/occluder masks, the plate (GT background) and its recorded hole, an
identity-scale (factor 1.0) edit with full-frame transformed layers and a composite equal to the
source, control points, a warp evaluation file and a shots log. Evaluating that project must give
a perfect score on every applicable metric; anything else is a bug in the harness (orientation,
indexing, region definition), not in a stage.
"""

import json
import shutil
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from thunkin.eval.regions import hole_mask
from thunkin.fixtures.export import read_gt_background, read_gt_json, read_gt_masks
from thunkin.io.atomic import atomic_dir
from thunkin.io.frames import frame_name
from thunkin.io.project import Project
from thunkin.io.stagelog import StageLog
from thunkin.types import ShotSpan


def copy_project(project_dir: str | Path, dest: str | Path) -> Path:
    """Copy a fixture project, symlinking `source/frames` (they are large and read-only)."""
    src, dest = Path(project_dir), Path(dest)
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns("frames"))
    (dest / "source" / "frames").symlink_to((src / "source" / "frames").resolve())
    return dest


def _save_dir(directory: Path, frames: dict[int, np.ndarray], mode: str) -> None:
    """Write PNGs fast (compression level 1; Pillow's default is several times slower on grain)."""
    code = {"RGB": cv2.COLOR_RGB2BGR, "RGBA": cv2.COLOR_RGBA2BGRA}.get(mode)
    with atomic_dir(directory) as tmp:
        for t, a in frames.items():
            img = a if code is None else cv2.cvtColor(a, code)
            cv2.imwrite(str(tmp / frame_name(t)), img, [cv2.IMWRITE_PNG_COMPRESSION, 1])


def install_gt_outputs(
    project_dir: str | Path,
    gt_dir: str | Path,
    *,
    edit_id: str = "e001",
    with_proportions: bool = False,
) -> Project:
    """Write GT-derived outputs for every shot of the project (see module docstring).

    With `with_proportions` the edit also carries a proportions operation, so the harness treats
    it as a warp edit as well.
    """
    project, gt_dir = Project.open(project_dir), Path(gt_dir)
    meta = read_gt_json(gt_dir, "meta")
    char = meta.get("character", "c1")
    masks = {k: read_gt_masks(gt_dir, k) for k in ("character", "shadow")}
    occ = {o: read_gt_masks(gt_dir, "occluders", o) for o in meta.get("occluder_ids", [])}
    bg = read_gt_background(gt_dir)
    cps = read_gt_json(gt_dir, "control_points")

    ops: list[dict] = [
        {
            "type": "scale",
            "factor": 1.0,
            "anchor": "feet",
            "anchor_point": None,
            "smoothing_frames": 7,
        }
    ]
    if with_proportions:
        ops.append(
            {
                "type": "proportions",
                "leg_length": 1.0,
                "torso_length": 1.0,
                "head_size": 1.0,
                "shoulder_width": 1.0,
                "arm_length": 1.0,
                "limb_thickness": 1.0,
            }
        )
    edit = {
        "edit_id": edit_id,
        "character": char,
        "operations": ops,
        "composite": {"feather_px": 2, "apply_cleanup": False},
        "backends": {"segment": None, "plate": None, "transform": None, "cleanup": None},
    }
    log = StageLog("shots", "gt")
    log.write(project.logs_dir)

    for sid in project.shot_ids():
        span: ShotSpan = project.shot(sid)
        rng = range(span.start_frame, span.end_frame + 1)
        project.write_masks(sid, char, {t: masks["character"][t] for t in rng})
        project.write_masks(sid, char, {t: masks["shadow"][t] for t in rng}, kind="shadow")
        for o, m in occ.items():
            project.write_masks(sid, char, {t: m[t] for t in rng}, kind="occluders", occ_id=o)
        _save_dir(project.plate_dir(sid, char), {t: bg[t] for t in rng}, "RGB")
        _save_dir(
            project.char_dir(sid, char) / "cache" / "holes",
            {
                t: np.where(hole_mask(masks["character"][t], masks["shadow"][t]), 255, 0).astype(
                    np.uint8
                )
                for t in rng
            },
            "L",
        )

        src = {t: np.array(Image.open(project.frame_path(t)).convert("RGB")) for t in rng}
        _save_dir(project.composite_dir(sid, char, edit_id), src, "RGB")
        for kind in ("character", "shadow"):
            layers = {}
            for t in rng:
                a = np.zeros((*src[t].shape[:2], 4), np.uint8)
                a[..., :3] = src[t]
                a[..., 3] = masks[kind][t]
                layers[t] = a
            _save_dir(project.transformed_dir(sid, char, edit_id, kind), layers, "RGBA")
        Project.write_doc("edit", project.edit_json_path(sid, char, edit_id), edit)

        sub = {k: v for k, v in cps["tracked"].items() if int(k) in rng}
        tracks = {"names": cps["names"], "user_placed": cps["user_placed"], "tracked": sub}
        Project.write_doc("control_points", project.control_points_path(sid, char), tracks)
        if with_proportions:
            pts = {k: {n: p[:2] for n, p in v.items()} for k, v in sub.items()}
            d = project.edit_dir(sid, char, edit_id) / "cache"
            d.mkdir(parents=True, exist_ok=True)
            (d / "warp_eval.json").write_text(json.dumps({"warped": pts, "targets": pts}))
    return project
