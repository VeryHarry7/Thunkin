"""The ``ground`` anchor (WP-05b) on the fixtures, GT masks standing in for segmentation.

Targets from the WP-05b brief, measured through the WP-12 harness:
- F05 x1.4 and x2.0: ground_contact_error <= 1.5 px (grounded frames), anchor_jitter <= 0.5 px;
- F07 x1.4 with the true floor row given: ground_contact_error <= 1.5 px against the GT floor
  row (feet below the frame: feet row inferred from the top row), scale_accuracy as with feet;
- F01 x1.4 with no row given: the same numbers as ``feet`` within 0.5 px.
"""

import json
import sys

from transform_helpers import project_with_gt_masks, run_scale
from typer.testing import CliRunner

from thunkin.cli import app
from thunkin.eval import evaluate
from thunkin.plate.run import plate_cache_dir

CONTACT, JITTER = 1.5, 0.5


def _row(report, metric, **params):
    rows = [r for r in report.rows("scale") if r.metric == metric]
    rows = [r for r in rows if all(r.params.get(k) == v for k, v in params.items())]
    assert len(rows) == 1, rows
    sys.stdout.write(f"  {metric} {rows[0].params} = {rows[0].value} {rows[0].detail}\n")
    return rows[0]


def test_f05_ground_contact_and_jitter_at_1_4_and_2_0(fixture_set, tmp_path):
    proj = project_with_gt_masks(fixture_set, "F05", tmp_path / "proj")
    for edit_id, f in (("e001", 1.4), ("e002", 2.0)):
        res = run_scale(proj, edit_id, f, anchor="ground")
        assert res.stats["ground_row"] == 318.0 and res.stats["ground_row_source"] == "feet"
        doc = json.loads(proj.anchors_json_path("s001", "c1", edit_id).read_text())
        assert doc["mode"] == "ground" and len(doc["anchors"]) == 72
    report = evaluate(proj.root, fixture_set.gt_dir("F05"), stages=["scale"])
    sys.stdout.write("F05 ground\n")
    for edit_id in ("e001", "e002"):
        gce = _row(report, "ground_contact_error", edit=edit_id)
        jit = _row(report, "anchor_jitter", edit=edit_id)
        _row(report, "scale_accuracy", edit=edit_id)
        assert "recorded by transform stage" in jit.detail
        assert gce.value <= CONTACT and jit.value <= JITTER


def test_f07_ground_with_the_floor_row_via_cli(fixture_set, tmp_path):
    gt = fixture_set.gt_dir("F07")
    floor = json.loads((gt / "anchor.json").read_text())["frames"]["0"]["y"]
    proj = project_with_gt_masks(fixture_set, "F07", tmp_path / "proj")
    runner = CliRunner()
    args = ["transform", "run", str(proj.root), "--shot", "s001", "--char", "c1"]
    # without a row the ground anchor refuses to guess
    r = runner.invoke(app, [*args, "--edit", "e001", "--scale", "1.4", "--anchor", "ground"])
    assert r.exit_code == 1 and "--ground-y" in r.output and "cut off" in r.output
    r = runner.invoke(app, [*args, "--edit", "e009", "--scale", "1.4", "--ground-y", "402"])
    assert r.exit_code == 1 and "--anchor ground" in r.output
    r = runner.invoke(
        app,
        [*args, "--edit", "e001", "--scale", "1.4", "--replace", "--anchor", "ground"]
        + ["--ground-y", str(floor)],
    )
    assert r.exit_code == 0, r.output
    assert "bottom frame edge" not in r.output  # no clamp warning: the row is known
    log = json.loads((proj.logs_dir / "transform.json").read_text())
    assert log["ground_row"] == floor and log["ground_row_source"] == "anchor_point"
    run_scale(proj, "e002", 1.4)  # feet, for comparison
    report = evaluate(proj.root, gt, stages=["scale"])
    sys.stdout.write("F07 ground (e001) vs feet (e002)\n")
    gce = _row(report, "ground_contact_error", edit="e001")
    assert "feet cut off" in gce.detail and gce.value <= CONTACT
    assert _row(report, "anchor_jitter", edit="e001").value <= JITTER
    acc = _row(report, "scale_accuracy", edit="e001").value
    acc_feet = _row(report, "scale_accuracy", edit="e002").value
    feet_gce = _row(report, "ground_contact_error", edit="e002").value
    assert acc <= 0.03 and abs(acc - acc_feet) <= 0.001
    assert feet_gce > 10  # the clamped feet anchor puts the figure ~17 px too high


def test_f01_ground_without_a_row_matches_feet(fixture_set, tmp_path):
    proj = project_with_gt_masks(fixture_set, "F01", tmp_path / "proj")
    run_scale(proj, "e001", 1.4)
    run_scale(proj, "e002", 1.4, anchor="ground")
    report = evaluate(proj.root, fixture_set.gt_dir("F01"), stages=["scale"])
    sys.stdout.write("F01 feet (e001) vs ground (e002)\n")
    for metric in ("ground_contact_error", "anchor_jitter"):
        a, b = _row(report, metric, edit="e001").value, _row(report, metric, edit="e002").value
        assert abs(a - b) <= 0.5 and b <= (CONTACT if metric == "ground_contact_error" else JITTER)
    a = _row(report, "scale_accuracy", edit="e001").value
    b = _row(report, "scale_accuracy", edit="e002").value
    assert abs(a - b) <= 0.001
    feet = json.loads(proj.anchors_json_path("s001", "c1", "e001").read_text())["anchors"]
    ground = json.loads(proj.anchors_json_path("s001", "c1", "e002").read_text())["anchors"]
    assert max(abs(feet[k][i] - ground[k][i]) for k in feet for i in (0, 1)) <= 0.5


def test_ground_follows_a_measured_tilt_and_warns_without_one(fixture_set, tmp_path):
    proj = project_with_gt_masks(fixture_set, "F01", tmp_path / "proj")
    info = proj.shot_info("s001")
    proj.write_doc("shot", proj.shot_json_path("s001"), {**info, "camera": "pan"})
    res = run_scale(proj, "e001", 1.4, anchor="ground")
    assert any("no camera analysis" in w for w in res.warnings)
    assert res.stats["camera_analysis"] == "none"
    # a plate-stage camera analysis with a vertical drift of 0.25 px per frame
    cache = plate_cache_dir(proj, "s001", "c1")
    cache.mkdir(parents=True, exist_ok=True)
    offsets = {str(t): [2.0 * t, 0.25 * t] for t in range(72)}
    (cache / "camera.json").write_text(json.dumps({"camera": "pan", "offsets": offsets}))
    res = run_scale(proj, "e002", 1.4, anchor="ground", anchor_point=[0.0, 318.0])
    assert not any("camera" in w for w in res.warnings)
    assert res.stats["ground_row_follows_camera"] and res.stats["camera_dy_range_px"] == 17.75
    anchors = res.anchors["anchors"]
    assert anchors["0"][1] == 318.0 and anchors["40"][1] == 318.0 - 10.0
    # a horizontal-only pan keeps the row fixed, with no warning
    offsets = {str(t): [2.0 * t, 0.0] for t in range(72)}
    (cache / "camera.json").write_text(json.dumps({"camera": "pan", "offsets": offsets}))
    res = run_scale(proj, "e003", 1.4, anchor="ground")
    assert not res.warnings and not res.stats["ground_row_follows_camera"]
    assert {a[1] for a in res.anchors["anchors"].values()} == {318.0}
