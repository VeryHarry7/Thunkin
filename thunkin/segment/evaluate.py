"""Scoring a segment run against ground truth, reusable by WP-07 and WP-12 on the real fixtures.

`score_masks(project, char_id, gt_masks)` reads the character masks the stage wrote and returns
the EVALUATION.md segmentation metrics plus false positives on frames where the character is
absent. `SEGMENT_TARGETS` holds the EVALUATION.md section 4 targets.
"""

from collections.abc import Mapping
from typing import Any

import numpy as np

from thunkin.errors import UserInputError
from thunkin.eval.metrics import mask_boundary_f, mask_iou
from thunkin.io.project import Project
from thunkin.types import Mask

# EVALUATION.md section 4, segment rows. Keys are fixture classes; values are minimums.
SEGMENT_TARGETS: dict[str, dict[str, float]] = {
    "default": {"mask_iou": 0.92},  # F01-F05, F09
    "thin_limbs": {"mask_iou": 0.85, "mask_boundary_f": 0.80},  # F06
}


def score_masks(
    project: Project,
    char_id: str,
    gt_masks: Mapping[int, Mask],
    *,
    shot_id: str | None = None,
    kind: str = "character",
    occ_id: str | None = None,
) -> dict[str, Any]:
    """Compare the masks on disk with `gt_masks` (keyed by global frame, covering the shot).

    Returns mask_iou and mask_boundary_f (frames with non-empty GT, EVALUATION.md section 3),
    plus `empty_gt_frames` and `false_positive_px` (predicted pixels on frames whose GT is
    empty: the character is absent there and the mask must be zero).
    """
    if shot_id is None:
        shots = project.shot_ids()
        if len(shots) != 1:
            raise UserInputError(f"project has {len(shots)} shots; pass shot_id")
        shot_id = shots[0]
    pred = project.read_masks(shot_id, char_id, kind=kind, occ_id=occ_id)
    gt = {int(k): np.asarray(v) for k, v in gt_masks.items()}
    if set(gt) != set(pred):
        raise UserInputError(
            f"ground truth covers {len(gt)} frames, the shot has {len(pred)}; they must match"
        )
    empty = [i for i in gt if not gt[i].any()]
    return {
        "mask_iou": mask_iou(pred, gt),
        "mask_boundary_f": mask_boundary_f(pred, gt),
        "frames": len(gt),
        "empty_gt_frames": len(empty),
        "false_positive_px": int(sum(np.count_nonzero(pred[i]) for i in empty)),
    }


def check_targets(scores: Mapping[str, float], fixture_class: str = "default") -> list[str]:
    """Human-readable failures of `scores` against SEGMENT_TARGETS (empty list = pass)."""
    fails = []
    for metric, target in SEGMENT_TARGETS[fixture_class].items():
        value = scores[metric]
        if not value >= target:
            fails.append(f"{metric} {value:.4f} < target {target}")
    return fails
