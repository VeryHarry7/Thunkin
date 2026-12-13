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


def _jitter_row(report, **params):
    rows = [r for r in report.rows("scale") if r.metric == "anchor_jitter"]
    rows = [r for r in rows if all(r.params.get(k) == v for k, v in params.items())]
    assert len(rows) == 1
    return rows[0]


def test_jitter_rows_use_recorded_anchors(fixture_set, tmp_path):
    for fid in ("F01", "F05"):
        proj = project_with_gt_masks(fixture_set, fid, tmp_path / fid)
        run_scale(proj, "e001", 1.4)
        row = _jitter_row(evaluate(proj.root, fixture_set.gt_dir(fid), stages=["scale"]))
        assert "anchors: recorded by transform stage" in row.detail
        doc = json.loads(proj.anchors_json_path("s001", "c1", "e001").read_text())
        assert doc["mode"] == "feet" and len(doc["anchors"]) == 72
        # without the recorded file the harness falls back to the output mask and says so
        proj.anchors_json_path("s001", "c1", "e001").unlink()
        row = _jitter_row(evaluate(proj.root, fixture_set.gt_dir(fid), stages=["scale"]))
        assert "FALLBACK (output mask)" in row.detail


def test_f01_jitter_with_noisy_masks_measured_on_recorded_anchors(fixture_set, tmp_path):
    """Seeded +-1 px mask noise (as in WP-05: per frame erode, dilate or leave, each 1/3) on every
    GT character mask, standing in for real segmentation noise: the recorded anchors meet the
    0.5 px target; the mask fallback does not.  (Eroding or dilating *every* frame, a harsher
    model, gives 0.787 px recorded / 2.143 px fallback with the default 7-frame median; see
    DECISIONS D16.)"""
    import cv2

    proj = project_with_gt_masks(fixture_set, "F01", tmp_path / "proj")
    rng = np.random.default_rng(12)
    kernel = np.ones((3, 3), np.uint8)
    noisy = {}
    for t, m in proj.read_masks("s001", "c1", kind="character").items():
        m = m.astype(np.uint8)
        pick = int(rng.integers(3))
        noisy[t] = m if pick == 1 else (cv2.erode if pick == 0 else cv2.dilate)(m, kernel)
    proj.write_masks("s001", "c1", noisy, kind="character")
    run_scale(proj, "e001", 1.4)
    gt = fixture_set.gt_dir("F01")
    rec = _jitter_row(evaluate(proj.root, gt, stages=["scale"]))
    assert "recorded by transform stage" in rec.detail
    proj.anchors_json_path("s001", "c1", "e001").unlink()
    fb = _jitter_row(evaluate(proj.root, gt, stages=["scale"]))
    sys.stdout.write(
        f"F01 x1.4 noisy masks: recorded {rec.value:.3f} px, fallback {fb.value:.3f} px\n"
    )
    assert rec.value <= 0.5 and fb.value > rec.value
