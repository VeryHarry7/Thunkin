"""Helpers for composite tests: GT masks (incl. occluders) in a fixture project, then the real
plate and transform stages, then the compositor."""

from plate_helpers import project_with_gt_masks
from transform_helpers import run_scale

from thunkin.composite.run import CompositeResult, run_composite
from thunkin.fixtures.export import read_gt_json, read_gt_masks
from thunkin.io.project import Project
from thunkin.plate.run import build_plate
from thunkin.transform.run import scale_operation, write_edit


def project_with_gt_occluders(fixture_set, fixture_id: str, dest) -> Project:
    """Fixture project with GT character/shadow masks and GT occluder masks (user order)."""
    proj = project_with_gt_masks(fixture_set, fixture_id, dest)
    gt = fixture_set.gt_dir(fixture_id)
    for occ in read_gt_json(gt, "meta").get("occluder_ids", []):
        allm = read_gt_masks(gt, "occluders", occ)
        for sid in proj.shot_ids():
            span = proj.shot(sid)
            sub = {i: allm[i] for i in range(span.start_frame, span.end_frame + 1)}
            proj.write_masks(sid, "c1", sub, kind="occluders", occ_id=occ)
    return proj


def prepare(fixture_set, fixture_id: str, dest, *, occluders: bool = False) -> Project:
    """Masks installed and the real plate stage run on shot s001."""
    make = project_with_gt_occluders if occluders else project_with_gt_masks
    proj = make(fixture_set, fixture_id, dest)
    build_plate(proj, "s001", "c1")
    return proj


def scale_and_composite(
    proj: Project, edit_id: str, factor: float, *, feather_px: float = 1.0, **kw
) -> CompositeResult:
    """Real transform stage (feet anchor) at `factor`, then the compositor."""
    run_scale(proj, edit_id, factor)
    doc = proj.read_doc("edit", proj.edit_json_path("s001", "c1", edit_id))
    write_edit(proj, "s001", "c1", edit_id, doc["operations"], feather_px=feather_px)
    return run_composite(proj, "s001", "c1", edit_id, **kw)


__all__ = ["prepare", "scale_and_composite", "scale_operation"]
