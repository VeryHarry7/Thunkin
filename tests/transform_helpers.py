"""Helpers for transform tests: a fixture project with GT masks and a scale edit run on it."""

from plate_helpers import project_with_gt_masks

from thunkin.io.project import Project
from thunkin.transform.run import TransformResult, run_transform, scale_operation, write_edit


def run_scale(
    proj: Project,
    edit_id: str,
    factor: float,
    anchor: str = "feet",
    anchor_point: list[float] | None = None,
    smoothing_frames: int = 7,
) -> TransformResult:
    op = scale_operation(factor, anchor, anchor_point, smoothing_frames)
    write_edit(proj, "s001", "c1", edit_id, [op])
    return run_transform(proj, "s001", "c1", edit_id)


__all__ = ["project_with_gt_masks", "run_scale"]
