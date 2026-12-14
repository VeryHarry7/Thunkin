"""colorkey on the WP-01 fixtures, scored by the eval harness against EVALUATION.md targets.

Each fixture project is copied first (the session `fixture_set` is shared with other tests) and
segmented from the fixture's default prompts.json, the clicks a user would make. F06 (3 px
limbs in a field of similar thin strokes) is outside what a colour keyer can do; WP-03 lets
colorkey be exempt there, so its targets are checked strictly but expected to fail.
"""

import shutil

import numpy as np
import pytest

from thunkin.eval import assert_targets, evaluate
from thunkin.eval.metrics import mask_iou
from thunkin.eval.runner import Report
from thunkin.fixtures.export import deepest_point, read_gt_masks
from thunkin.io.project import Project
from thunkin.segment.prompts import add_click, load_prompts
from thunkin.segment.stage import run_segment
from thunkin.types import PointPrompt

MAIN = ["F01", "F02", "F03", "F04", "F05", "F09"]


def _segment_copy(fixture_set, fid, tmp_path):
    root = tmp_path / fid
    shutil.copytree(fixture_set.project_dir(fid), root)
    project = Project.open(root)
    for shot_id in project.shot_ids():
        run_segment(project, shot_id, "c1", backend="colorkey", device="cpu")
    return evaluate(root, fixture_set.gt_dir(fid), stages=["segment"])


@pytest.mark.parametrize("fid", MAIN)
def test_colorkey_meets_segment_targets(fixture_set, tmp_path, fid):
    report = _segment_copy(fixture_set, fid, tmp_path)
    if fid == "F03":  # colorkey's occluder spill is asserted separately below (D17, D19)
        report = Report([r for r in report.results if r.metric != "occluder_spill"])
    if fid == "F04":  # colorkey's shadow is asserted separately below (WP-03c)
        report = Report([r for r in report.results if r.metric != "shadow_iou"])
    assert_targets(report, "segment", [fid])


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="colorkey occluder mask spills onto the similarly coloured house wall (O11/D19); "
    "colorkey is a fixture/CI backend and M1 is signed off with sam2 (D17); not tuned",
)
def test_colorkey_f03_occluder_spill(fixture_set, tmp_path):
    report = _segment_copy(fixture_set, "F03", tmp_path)
    spill = [r for r in report.rows("segment", ["F03"]) if r.metric == "occluder_spill"]
    assert len(spill) == 1 and spill[0].value is not None
    # Measured with the fixture's default prompts: 0.1077 (10.8 percent of the frame) vs 0.001.
    assert_targets(Report(spill), "segment")


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="colorkey's F04 shadow measures 0.5963 against the provisional 0.60 shadow_iou target "
    "added by WP-03c, which took colorkey's number as its reference; colorkey is a fixture/CI "
    "backend (D17) and is not tuned",
)
def test_colorkey_f04_shadow_iou(fixture_set, tmp_path):
    report = _segment_copy(fixture_set, "F04", tmp_path)
    rows = [r for r in report.rows("segment", ["F04"]) if r.metric == "shadow_iou"]
    assert len(rows) == 1 and rows[0].value is not None
    assert_targets(Report(rows), "segment")


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="colorkey is exempt on F06 thin limbs (WP-03); see thunkin/segment/README.md",
)
def test_colorkey_f06_thin_limbs_exempt(fixture_set, tmp_path):
    report = _segment_copy(fixture_set, "F06", tmp_path)
    assert_targets(report, "segment", ["F06"])


def test_corrective_clicks_on_second_frame_change_f09(fixture_set, tmp_path):
    """Clicks on a second frame of F09 (after the figures cross) are honoured: the frames that
    frame owns change and improve, the frames nearer the first prompt are untouched. The clicks
    are placed from GT the way the fixtures' default prompts are (deepest visible point)."""
    root = tmp_path / "F09"
    shutil.copytree(fixture_set.project_dir("F09"), root)
    project = Project.open(root)
    gt_dir = fixture_set.gt_dir("F09")
    gt = read_gt_masks(gt_dir)
    other = read_gt_masks(gt_dir, "occluders", "o1")
    run_segment(project, "s001", "c1")
    before = project.read_masks("s001", "c1")
    first = load_prompts(project, "s001", "c1").character[0].frame
    t = 50  # the figures are apart again; the default prompt frame is before the crossing
    x, y = deepest_point(((gt[t] > 0) & (other[t] == 0)).astype(np.uint8))
    nx, ny = deepest_point((other[t] > 0).astype(np.uint8))
    add_click(project, "s001", "c1", PointPrompt(t, nx, ny, 0))
    add_click(project, "s001", "c1", PointPrompt(t, x, y, 1))
    rec = run_segment(project, "s001", "c1")
    after = project.read_masks("s001", "c1")
    assert rec["prompt_frames"] == [first, t]
    near_first = [i for i in before if abs(i - first) <= abs(i - t)]
    owned = [i for i in before if abs(i - t) < abs(i - first)]
    assert all(np.array_equal(before[i], after[i]) for i in near_first)
    # Measured: only crossing frame 43 changes (IoU 0.691 to 0.783); the rest already agree.
    assert any(not np.array_equal(before[i], after[i]) for i in owned)
    iou_before = mask_iou({i: before[i] for i in owned}, {i: gt[i] for i in owned})
    iou_after = mask_iou({i: after[i] for i in owned}, {i: gt[i] for i in owned})
    assert iou_after > iou_before
    assert_targets(evaluate(root, gt_dir, stages=["segment"]), "segment", ["F09"])


@pytest.mark.parametrize("method", ["photometric", "filter"])
def test_photometric_shadow_on_f04_meets_the_shadow_target(fixture_set, tmp_path, method):
    """The model-free shadow methods (WP-03c), run here on colorkey's character masks; with sam2
    the same code runs on sam2's masks (scripts/segment_fixture_eval.py)."""
    root = tmp_path / "F04"
    shutil.copytree(fixture_set.project_dir("F04"), root)
    project = Project.open(root)
    rec = run_segment(project, "s001", "c1", backend="colorkey", shadow_method=method)
    assert rec["shadow"]["method"] == method
    report = evaluate(root, fixture_set.gt_dir("F04"), stages=["segment"])
    rows = [r for r in report.rows("segment", ["F04"]) if r.metric == "shadow_iou"]
    assert_targets(Report(rows), "segment")


def test_shadow_method_auto_keeps_colorkey_and_rejects_unknown(fixture_set, tmp_path):
    from thunkin.errors import UserInputError

    root = tmp_path / "F04"
    shutil.copytree(fixture_set.project_dir("F04"), root)
    project = Project.open(root)
    rec = run_segment(project, "s001", "c1", backend="colorkey")
    assert rec["shadow"] == {"method": "backend", "requested": "auto"}
    with pytest.raises(UserInputError, match="shadow_method"):
        run_segment(project, "s001", "c1", backend="colorkey", shadow_method="nope")
    with pytest.raises(UserInputError, match="sam2"):
        run_segment(project, "s001", "c1", backend="colorkey", shadow_method="box")


def test_photometric_shadow_invents_nothing_on_f01(fixture_set, tmp_path):
    """A shadow click on F01's floor, which has no shadow: the photometric mask stays empty and
    the stage warns instead of falling back to a model."""
    root = tmp_path / "F01"
    shutil.copytree(fixture_set.project_dir("F01"), root)
    project = Project.open(root)
    char = load_prompts(project, "s001", "c1").character[0]
    gt = read_gt_masks(fixture_set.gt_dir("F01"))[char.frame] > 0
    ys, xs = np.nonzero(gt)
    x = int(np.mean(xs[ys >= ys.max() - 2]))
    add_click(project, "s001", "c1", PointPrompt(char.frame, x, int(ys.max()) + 6, 1), "shadow")
    rec = run_segment(project, "s001", "c1", backend="colorkey", shadow_method="photometric")
    assert rec["shadow"]["frames_with_shadow"] == 0
    assert not any(m.any() for m in project.read_masks("s001", "c1", kind="shadow").values())
