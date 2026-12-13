"""Transform stage (scale) on the WP-01 fixtures, GT masks standing in for segmentation (WP-03).

Targets (EVALUATION.md section 4, stage `scale`) are checked through the WP-12 harness.
"""

import json
import sys

import numpy as np
from transform_helpers import project_with_gt_masks, run_scale
from typer.testing import CliRunner

from thunkin.cli import app
from thunkin.eval import assert_targets, evaluate
from thunkin.eval import metrics as M
from thunkin.fixtures.export import read_gt_json, read_gt_masks
from thunkin.io.project import Project


def _show(fid, report):
    for r in report.rows("scale"):
        sys.stdout.write(f"{fid}: {r.metric} {r.params} = {r.value} {r.status} {r.target_text}\n")


def test_f01_scale_targets_three_factors(fixture_set, tmp_path):
    proj = project_with_gt_masks(fixture_set, "F01", tmp_path / "proj")
    for edit_id, factor in (("e001", 0.5), ("e002", 1.4), ("e003", 2.0)):
        run_scale(proj, edit_id, factor)
    report = evaluate(proj.root, fixture_set.gt_dir("F01"), stages=["scale"])
    _show("F01", report)
    assert_targets(report, "scale")  # scale_accuracy x3, anchor_jitter, ground_contact_error
    assert {r.params["factor"] for r in report.rows("scale") if r.metric == "scale_accuracy"} == {
        0.5,
        1.4,
        2.0,
    }
    doc = json.loads((proj.logs_dir / "transform.json").read_text())
    assert doc["stage"] == "transform" and doc["backend"] == "affine"
    assert doc["params"]["factor"] == 2.0 and doc["frames"] == 72
    assert {"layers_s", "anchors_s", "warp_s", "write_s", "total_s"} <= set(doc["timings_s"])


def test_f04_ground_contact_with_shadow(fixture_set, tmp_path):
    proj = project_with_gt_masks(fixture_set, "F04", tmp_path / "proj")
    res = run_scale(proj, "e001", 1.4)
    assert res.stats["has_shadow"]
    report = evaluate(proj.root, fixture_set.gt_dir("F04"), stages=["scale"])
    _show("F04", report)
    assert_targets(report, "scale")
    # the shadow is scaled about the same pivot as the character, so it stays under the feet
    anchors = res.anchors["frames"]
    sh_src = read_gt_masks(fixture_set.gt_dir("F04"), "shadow")
    sh_out = proj.read_full_layers("s001", "c1", "e001", kind="shadow")
    for t in (0, 30, 60):
        ys_src = np.flatnonzero(sh_src[t].any(axis=1))
        ys_out = np.flatnonzero((sh_out[t][..., 3] > 127).any(axis=1))
        pivot_y = anchors[str(t)]["smoothed"][1] + 0.5
        expect = (
            pivot_y + 1.4 * (ys_src[0] - 0.5 - pivot_y),
            pivot_y + 1.4 * (ys_src[-1] + 0.5 - pivot_y),
        )
        assert abs(ys_out[0] - 0.5 - expect[0]) <= 1.0 and abs(ys_out[-1] + 0.5 - expect[1]) <= 1.0


def test_f05_feet_jitter_and_point_anchor(fixture_set, tmp_path):
    """F05 jump: feet anchor meets the jitter target; a ground point (the GT anchor at take-off)
    keeps ground contact; the feet anchor does not lift the feet during the jump beyond what
    the smoothing explains."""
    gt = fixture_set.gt_dir("F05")
    anc = read_gt_json(gt, "anchor")["frames"]
    gm = read_gt_masks(gt, "character")
    factor = 1.4

    feet = project_with_gt_masks(fixture_set, "F05", tmp_path / "feet")
    res = run_scale(feet, "e001", factor)
    report = evaluate(feet.root, gt, stages=["scale"])
    _show("F05 feet", report)
    assert_targets(report, "scale")
    out = feet.read_full_layers("s001", "c1", "e001")
    air = [t for t in out if not anc[str(t)]["grounded"]]
    assert len(air) == 20
    lift = max(abs(M.mask_lowest_row(out[t][..., 3] > 127) - M.mask_lowest_row(gm[t])) for t in air)
    dev = max(
        abs(res.anchors["frames"][str(t)]["raw"][1] - res.anchors["frames"][str(t)]["smoothed"][1])
        for t in air
    )
    sys.stdout.write(
        f"F05 feet x{factor}: max airborne feet offset {lift} px, max |raw-smoothed| {dev}\n"
    )
    assert lift <= (factor - 1) * dev + 1.0

    takeoff = min(air) - 1  # last grounded frame before the jump
    point = [anc[str(takeoff)]["x"], anc[str(takeoff)]["y"]]
    pt = project_with_gt_masks(fixture_set, "F05", tmp_path / "point")
    run_scale(pt, "e001", factor, anchor="point", anchor_point=point)
    rep_pt = evaluate(pt.root, gt, stages=["scale"])
    _show("F05 point", rep_pt)
    gce = rep_pt.value("ground_contact_error", "F05", edit="e001", factor=factor)
    sys.stdout.write(f"F05 point {point} x{factor}: ground_contact_error {gce}\n")
    assert gce is not None and gce <= 1.5


def test_f07_cli_warns_about_cut_off_feet(fixture_set, tmp_path):
    proj = project_with_gt_masks(fixture_set, "F07", tmp_path / "proj")
    runner = CliRunner()
    args = ["transform", "run", str(proj.root), "--shot", "s001", "--char", "c1", "--edit", "e001"]
    r = runner.invoke(app, [*args, "--scale", "1.4"])
    assert r.exit_code == 0, r.output
    assert "warning:" in r.output and "bottom frame edge" in r.output
    assert "anchor 'point'" in r.output
    doc = json.loads((proj.logs_dir / "transform.json").read_text())
    edge = [w for w in doc["warnings"] if "bottom frame edge" in w]
    assert len(edge) == 1 and "72 of 72" in edge[0]  # one warning per shot
    assert doc["clamped_frames"] == 72
    edit = Project.read_doc("edit", proj.edit_json_path("s001", "c1", "e001"))
    assert edit["operations"][0]["factor"] == 1.4 and edit["backends"]["transform"] == "affine"
    # re-running without --scale uses the stored edit; --scale again needs --replace
    assert runner.invoke(app, args).exit_code == 0
    again = runner.invoke(app, [*args, "--scale", "2.0"])
    assert again.exit_code == 1 and "--replace" in again.output
    ok = runner.invoke(
        app,
        [*args, "--scale", "2.0", "--replace", "--anchor", "point", "--anchor-point", "320,402"],
    )
    assert ok.exit_code == 0, ok.output
    assert "bottom frame edge" not in ok.output
