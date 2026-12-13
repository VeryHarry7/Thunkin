"""colorkey on the WP-01 fixtures, scored by the eval harness against EVALUATION.md targets.

Each fixture project is copied first (the session `fixture_set` is shared with other tests) and
segmented from the fixture's default prompts.json, the clicks a user would make. F06 (3 px
limbs in a field of similar thin strokes) is outside what a colour keyer can do; WP-03 lets
colorkey be exempt there, so its targets are checked strictly but expected to fail.
"""

import shutil

import pytest

from thunkin.eval import assert_targets, evaluate
from thunkin.io.project import Project
from thunkin.segment.stage import run_segment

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
    assert_targets(report, "segment", [fid])


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="colorkey is exempt on F06 thin limbs (WP-03); see thunkin/segment/README.md",
)
def test_colorkey_f06_thin_limbs_exempt(fixture_set, tmp_path):
    report = _segment_copy(fixture_set, "F06", tmp_path)
    assert_targets(report, "segment", ["F06"])
