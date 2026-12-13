"""Reusable segment-stage checks: run the stage on a project and assert EVALUATION.md targets.

WP-03 runs these on its own synthetic clips (tests/segment_synth.py). The real fixture set
(WP-01: F01-F05, F09 with fixture_class "default", F06 with "thin_limbs") plugs in by calling
`check_segmentation(project, "c1", gt_masks, fixture_class=...)` with the fixture's project and
`gt/masks/character`; that is where the fixture_set-based tests go (WP-07).
"""

from collections.abc import Mapping
from typing import Any

from thunkin.io.project import Project
from thunkin.segment.evaluate import check_targets, score_masks
from thunkin.segment.stage import run_segment
from thunkin.types import Mask


def check_segmentation(
    project: Project,
    char_id: str,
    gt_masks: Mapping[int, Mask],
    *,
    fixture_class: str = "default",
    backend: str = "colorkey",
    shot_id: str | None = None,
    device: str = "cpu",
    max_false_positive_px: int = 0,
    **run_kwargs: Any,
) -> dict[str, Any]:
    """Run the segment stage, score it against `gt_masks`, assert the targets; return scores
    plus the stage log record (`scores["log"]`)."""
    shot_id = shot_id or project.shot_ids()[0]
    record = run_segment(project, shot_id, char_id, backend=backend, device=device, **run_kwargs)
    scores = score_masks(project, char_id, gt_masks, shot_id=shot_id)
    fails = check_targets(scores, fixture_class)
    if scores["false_positive_px"] > max_false_positive_px:
        fails.append(
            f"{scores['false_positive_px']} px predicted on {scores['empty_gt_frames']} frames "
            "where the character is absent"
        )
    assert not fails, f"{backend} on {project.root.name}: {'; '.join(fails)} ({scores})"
    scores["log"] = record
    return scores
