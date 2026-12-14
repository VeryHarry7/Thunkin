"""WP-07: `thunkin run` end to end on the fixtures' clip.mp4 (the way a user starts), CPU only.

Every project here is made by the CLI from the lossy `clip.mp4`, not the pre-registered fixture
project, segmentation is `colorkey` (CI backend, no weights) and the result is scored by the
WP-12 harness against the fixture's ground truth. The re-run tests read `logs/stage_state.json`
to see which stages ran; they do not rely on timing.
"""

import json
import os
import sys
import time

import pytest
from typer.testing import CliRunner

from thunkin import shots
from thunkin.cli import app
from thunkin.eval import evaluate
from thunkin.eval.runner import ERROR, FAIL, NOT_RUN
from thunkin.fixtures.export import read_gt_json
from thunkin.io import ffmpeg
from thunkin.io.project import Project
from thunkin.pipeline.state import StageState
from thunkin.types import ShotSpan

BACKENDS = "segment=colorkey"
TIMES: dict[str, float] = {}  # case -> wall seconds, printed at the end (-s) and in the handoff


def gt_clicks(gt_dir, *, shadow=False, occluders=False) -> list[str]:
    """`thunkin run` click flags from the fixture's default prompts (global frame numbers)."""
    args: list[str] = []
    for doc in read_gt_json(gt_dir, "prompts").values():
        for p in doc["character"]:
            args += [
                "--click" if p["label"] else "--exclude-click",
                f"{p['frame']}:{p['x']}:{p['y']}",
            ]
        for p in doc.get("shadow", []) if shadow else []:
            args += ["--shadow-click", f"{p['frame']}:{p['x']}:{p['y']}"]
        for occ, pts in (doc.get("occluders", {}) if occluders else {}).items():
            for p in pts:
                args += ["--occluder-click", f"{occ}:{p['frame']}:{p['x']}:{p['y']}"]
    return args


def run(case: str, clip, project, *args: str):
    t = time.perf_counter()
    res = CliRunner().invoke(
        app, ["run", str(clip), str(project), "--backends", BACKENDS, *args], catch_exceptions=False
    )
    TIMES[case] = TIMES.get(case, 0.0) + time.perf_counter() - t
    assert res.exit_code == 0, res.output
    return res


def last_run(project) -> dict:
    return StageState(Project.open(project)).last_run()


def check_report(report, fid: str, *, allow_not_run=frozenset(), skip_metrics=frozenset()) -> None:
    """No failing or erroring row; every targeted row measured (except `allow_not_run` stages);
    anchor_jitter was measured on the anchors the transform stage recorded."""
    bad = [
        r
        for r in report.rows(fixtures=[fid])
        if r.metric not in skip_metrics
        and (r.status in (FAIL, ERROR) or (r.status == NOT_RUN and r.stage not in allow_not_run))
    ]
    assert not bad, "\n".join(
        f"{r.stage} {r.metric} {r.params} {r.status} {r.value} {r.target_text} {r.detail}"
        for r in bad
    )
    for r in report.rows():
        assert "FALLBACK" not in r.detail, r
    jitter = [r for r in report.rows("scale") if r.metric == "anchor_jitter"]
    assert jitter and all("recorded by transform stage" in r.detail for r in jitter)


def metrics(report, stage: str) -> set[str]:
    return {r.metric for r in report.rows(stage) if r.value is not None}


def show(fid: str, report) -> None:
    for r in report.rows():
        if r.value is not None and r.stage != "pipeline":
            sys.stdout.write(
                f"{fid} {r.stage} {r.metric} {r.params} = {r.value:.4f} {r.status} "
                f"{r.target_text}\n"
            )


# ---- WP-02 hand-off: shot detection on projects made by `thunkin init` from clip.mp4 -----------


@pytest.mark.parametrize("fid", ["F01", "F02", "F03", "F04", "F05", "F06", "F07", "F08"])
def test_shot_detection_on_fixture_clips(fixture_set, tmp_path, fid):
    from shots_helpers import check_shot_detection

    res = CliRunner().invoke(app, ["init", str(fixture_set.video(fid)), str(tmp_path / "p")])
    assert res.exit_code == 0, res.output
    proj = Project.open(tmp_path / "p")
    cuts = read_gt_json(fixture_set.gt_dir(fid), "shots")["cut_frames"]
    assert (cuts == [48]) == (fid == "F08")
    src = proj.frames(ShotSpan("s000", 0, proj.frame_count - 1))
    spans, f1 = check_shot_detection(shots.get("histogram"), src, cuts)
    assert f1 == 1.0 and len(spans) == len(cuts) + 1


# ---- the end-to-end cases ------------------------------------------------------------------------


def test_f01_scale_half_and_1_6_with_rerun_semantics(fixture_set, tmp_path):
    clip, gt = fixture_set.video("F01"), fixture_set.gt_dir("F01")
    proj_dir = tmp_path / "f01"
    clicks = gt_clicks(gt)
    first = run("F01", clip, proj_dir, "--scale", "0.5", "--feather-px", "1", *clicks)
    assert "wrote" in first.output and "created" not in first.output
    ran = last_run(proj_dir)
    stages = ["shots", "segment:s000/c1", "plate:s000/c1", "transform:s000/c1/e001"]
    assert ran["executed"] == [*stages, "composite:s000/c1/e001", "render:e001"]
    assert ran["skipped"] == []
    assert (proj_dir / "output" / "e001.mp4").is_file()
    assert (proj_dir / "output" / "e001_compare.mp4").is_file()
    st = StageState(Project.open(proj_dir))
    seg_log = (proj_dir / "logs" / "segment.json").read_bytes()
    plate_log = (proj_dir / "logs" / "plate.json").read_bytes()
    plate_mtimes = sorted(p.stat().st_mtime_ns for p in (proj_dir / "shots").rglob("plate/*.png"))
    mask_mtimes = sorted(p.stat().st_mtime_ns for p in (proj_dir / "shots").rglob("masks/**/*.png"))
    assert plate_mtimes and mask_mtimes

    # identical re-run: nothing executes (the 6 recorded stages are all skipped)
    again = run("F01", clip, proj_dir, "--scale", "0.5", "--feather-px", "1", *clicks)
    assert "up to date" in again.output
    ran = last_run(proj_dir)
    assert ran["executed"] == [] and len(ran["skipped"]) == 6

    # a new scale on a new edit: transform, composite and render only; segmentation and the
    # plate are neither executed nor touched on disk
    run("F01", clip, proj_dir, "--scale", "1.6", "--edit", "e002", "--feather-px", "1", *clicks)
    ran = last_run(proj_dir)
    assert ran["executed"] == [
        "transform:s000/c1/e002",
        "composite:s000/c1/e002",
        "render:e002",
    ]
    assert set(ran["skipped"]) == {"shots", "segment:s000/c1", "plate:s000/c1"}
    st = StageState(Project.open(proj_dir))
    assert st.get("segment:s000/c1")["runs"] == 1 and st.get("plate:s000/c1")["runs"] == 1
    assert (proj_dir / "logs" / "segment.json").read_bytes() == seg_log
    assert (proj_dir / "logs" / "plate.json").read_bytes() == plate_log
    assert (
        sorted(p.stat().st_mtime_ns for p in (proj_dir / "shots").rglob("plate/*.png"))
        == plate_mtimes
    )
    assert (
        sorted(p.stat().st_mtime_ns for p in (proj_dir / "shots").rglob("masks/**/*.png"))
        == mask_mtimes
    )

    report = evaluate(
        proj_dir, gt, stages=["shots", "segment", "plate", "scale", "composite", "pipeline"]
    )
    show("F01", report)
    # scale_accuracy has targets for 0.5, 1.4 and 2.0; this case measures 0.5 and 1.6 only
    # End to end decodes the lossy clip.mp4 but the GT background is lossless: the band residual
    # reads 2.26 here (the 1.0 target holds on the lossless fixture frames, tests/integration/
    # test_plate.py), the same effect as the 39 dB plate_psnr noted in EVALUATION section 2.
    check_report(
        report, "F01", allow_not_run={"scale"}, skip_metrics={"plate_outside_hole_residual"}
    )
    acc = {r.params["factor"]: r.value for r in report.rows("scale") if r.value is not None
           and r.metric == "scale_accuracy"}  # fmt: skip
    assert set(acc) == {0.5, 1.6} and all(v <= 0.03 for v in acc.values()), acc
    assert {"mask_iou", "plate_psnr", "plate_temporal_flicker", "anchor_jitter",
            "ground_contact_error", "untouched_identity", "shot_boundary_f1"} <= {
        r.metric for r in report.rows() if r.value is not None}  # fmt: skip
    # status reads the same state
    res = CliRunner().invoke(app, ["status", str(proj_dir)])
    assert res.exit_code == 0 and "e002" in res.output and "render" in res.output


def test_f01_changing_only_scale_on_the_same_edit_and_force(fixture_set, tmp_path):
    """Scale change on the same edit id; then --force plate re-runs plate and what reads it."""
    clip, gt = fixture_set.video("F01"), fixture_set.gt_dir("F01")
    proj_dir = tmp_path / "f01b"
    clicks = gt_clicks(gt)
    run("F01 rerun", clip, proj_dir, "--scale", "1.2", "--no-compare", "--feather-px", "1", *clicks)
    run("F01 rerun", clip, proj_dir, "--scale", "1.5", "--no-compare", "--feather-px", "1", *clicks)
    ran = last_run(proj_dir)
    assert [k.split(":")[0] for k in ran["executed"]] == ["transform", "composite", "render"]
    assert [k.split(":")[0] for k in ran["skipped"]] == ["shots", "segment", "plate"]
    run("F01 rerun", clip, proj_dir, "--scale", "1.5", "--no-compare", "--feather-px", "1",
        "--force", "plate", *clicks)  # fmt: skip
    ran = last_run(proj_dir)
    assert [k.split(":")[0] for k in ran["executed"]] == ["plate", "composite", "render"]
    assert [k.split(":")[0] for k in ran["skipped"]] == ["shots", "segment", "transform"]
    # a project made from another clip is refused, not silently reused
    other = CliRunner().invoke(
        app,
        [
            "run",
            str(fixture_set.video("F02")),
            str(proj_dir),
            "--scale",
            "1.5",
            "--click",
            "10:100:100",
        ],  # fmt: skip
    )
    assert other.exit_code == 1 and "different input" in other.output


def test_f03_occluder_stays_in_front(fixture_set, tmp_path):
    clip, gt = fixture_set.video("F03"), fixture_set.gt_dir("F03")
    proj_dir = tmp_path / "f03"
    run("F03", clip, proj_dir, "--scale", "1.4", "--no-compare", "--feather-px", "1",
        *gt_clicks(gt, occluders=True),
        # the fixture's single occluder click lands on the pillar's top cap; colorkey needs one
        # click per differently coloured part (segment README), so click the pillar body too
        "--occluder-click", "o1:82:300:200")  # fmt: skip
    report = evaluate(proj_dir, gt, stages=["shots", "segment", "plate", "scale", "composite"])
    show("F03", report)
    # colorkey's occluder mask spills onto the house wall (DECISIONS D17, O11/D19): occluder_spill
    # fails here and is asserted as a strict xfail in test_segment_fixtures.py.
    check_report(report, "F03", allow_not_run={"scale"}, skip_metrics={"occluder_spill"})
    assert "occluder_integrity" in metrics(report, "composite")


def test_f04_shadow(fixture_set, tmp_path):
    clip, gt = fixture_set.video("F04"), fixture_set.gt_dir("F04")
    proj_dir = tmp_path / "f04"
    run("F04", clip, proj_dir, "--scale", "1.4", "--no-compare", "--feather-px", "1",
        *gt_clicks(gt, shadow=True))  # fmt: skip
    report = evaluate(proj_dir, gt, stages=["shots", "segment", "plate", "scale", "composite"])
    show("F04", report)
    check_report(report, "F04", allow_not_run={"scale"})
    assert {"plate_psnr", "ground_contact_error"} <= metrics(report, "plate") | metrics(
        report, "scale"
    )


def test_f05_point_anchor_while_jumping(fixture_set, tmp_path):
    clip, gt = fixture_set.video("F05"), fixture_set.gt_dir("F05")
    anc = read_gt_json(gt, "anchor")["frames"]["0"]
    proj_dir = tmp_path / "f05"
    run("F05", clip, proj_dir, "--scale", "1.4", "--no-compare", "--feather-px", "1",
        "--anchor", f"point:0:{anc['x']:.0f}:{anc['y']:.0f}", *gt_clicks(gt))  # fmt: skip
    edit = json.loads(next(proj_dir.rglob("edit.json")).read_text())
    assert edit["operations"][0]["anchor"] == "point"
    report = evaluate(proj_dir, gt, stages=["shots", "segment", "plate", "scale", "composite"])
    show("F05", report)
    # The `point` anchor is fixed, so a jump is f times higher while the anchor_jitter reference
    # is the original feet row (WP-05 handoff: 20.7 px at 2.0, "not what the jitter target is
    # about"). The jitter target is met with the feet anchor (tests/integration/test_transform.py);
    # here it is measured and reported but not asserted.
    check_report(report, "F05", allow_not_run={"scale"}, skip_metrics={"anchor_jitter"})
    jitter = [r for r in report.rows("scale") if r.metric == "anchor_jitter"]
    assert len(jitter) == 1 and jitter[0].value is not None
    sys.stdout.write(f"F05 point anchor_jitter (not asserted) = {jitter[0].value:.3f} px\n")


def test_f08_two_shots_one_click_each(fixture_set, tmp_path):
    clip, gt = fixture_set.video("F08"), fixture_set.gt_dir("F08")
    proj_dir = tmp_path / "f08"
    clicks = gt_clicks(gt)
    assert clicks.count("--click") == 2
    run("F08", clip, proj_dir, "--scale", "1.4", "--shot", "all", "--feather-px", "1", *clicks)
    ran = last_run(proj_dir)
    assert {k for k in ran["executed"] if k.startswith("composite")} == {
        "composite:s000/c1/e001",
        "composite:s001/c1/e001",
    }
    proj = Project.open(proj_dir)
    assert proj.shot_ids() == ["s000", "s001"] and proj.shot("s001").start_frame == 48
    info = ffmpeg.probe(proj_dir / "output" / "e001.mp4")
    assert (info.width, info.height) == (proj.width, proj.height)
    report = evaluate(proj_dir, gt, stages=["shots", "segment", "plate", "scale", "composite"])
    show("F08", report)
    check_report(report, "F08", allow_not_run={"scale", "segment", "plate"})
    # restricting to one shot: a click in the other shot is refused with a clear message
    res = CliRunner().invoke(
        app, ["run", str(clip), str(proj_dir), "--scale", "1.4", "--shot", "s000", *clicks]
    )
    assert res.exit_code == 1 and "is in shot s001" in res.output


def test_preview_runs_at_half_size_in_a_sibling_project(fixture_set, tmp_path):
    clip, gt = fixture_set.video("F01"), fixture_set.gt_dir("F01")
    proj_dir = tmp_path / "pv"
    run("preview", clip, proj_dir, "--scale", "1.4", "--preview", "--no-compare", *gt_clicks(gt))
    prev = Project.open(tmp_path / "pv_preview")
    assert (prev.width, prev.height) == (320, 180) and not proj_dir.exists()
    info = ffmpeg.probe(prev.output_path("e001"))
    assert (info.width, info.height) == (320, 180)
    assert os.path.isfile(prev.logs_dir / "stage_state.json")


# ---- WP-05b: the ground anchor end to end (colorkey masks) ----------------------------------


def _scale_value(report, metric: str, edit: str) -> float:
    rows = [r for r in report.rows("scale") if r.metric == metric and r.params.get("edit") == edit]
    assert len(rows) == 1 and rows[0].value is not None, rows
    sys.stdout.write(f"  {metric} {rows[0].params} = {rows[0].value:.4f} {rows[0].detail}\n")
    return rows[0].value


def test_f05_ground_anchor_at_1_4_and_2_0(fixture_set, tmp_path):
    clip, gt = fixture_set.video("F05"), fixture_set.gt_dir("F05")
    proj_dir = tmp_path / "f05g"
    for edit, f in (("e001", "1.4"), ("e002", "2.0")):
        run("F05 ground", clip, proj_dir, "--scale", f, "--edit", edit, "--anchor", "ground",
            "--no-compare", "--feather-px", "1", *gt_clicks(gt))  # fmt: skip
    report = evaluate(proj_dir, gt, stages=["scale"])
    sys.stdout.write("F05 ground (colorkey)\n")
    for edit in ("e001", "e002"):
        assert _scale_value(report, "ground_contact_error", edit) <= 1.5
        assert _scale_value(report, "anchor_jitter", edit) <= 0.5
        _scale_value(report, "scale_accuracy", edit)
    check_report(report, "F05", allow_not_run={"scale"})


def test_f07_ground_anchor_with_the_floor_row(fixture_set, tmp_path):
    clip, gt = fixture_set.video("F07"), fixture_set.gt_dir("F07")
    floor = read_gt_json(gt, "anchor")["frames"]["0"]["y"]
    proj_dir = tmp_path / "f07g"
    run("F07 ground", clip, proj_dir, "--scale", "1.4", "--anchor", f"ground:{floor:g}",
        "--no-compare", "--feather-px", "1", *gt_clicks(gt))  # fmt: skip
    edit = json.loads(next(proj_dir.rglob("edit.json")).read_text())
    assert edit["operations"][0]["anchor"] == "ground"
    assert edit["operations"][0]["anchor_point"][1] == floor
    report = evaluate(proj_dir, gt, stages=["scale"])
    sys.stdout.write("F07 ground (colorkey)\n")
    assert _scale_value(report, "ground_contact_error", "e001") <= 1.5
    assert _scale_value(report, "anchor_jitter", "e001") <= 0.5
    assert _scale_value(report, "scale_accuracy", "e001") <= 0.03


def test_f01_ground_anchor_matches_feet(fixture_set, tmp_path):
    clip, gt = fixture_set.video("F01"), fixture_set.gt_dir("F01")
    proj_dir = tmp_path / "f01g"
    for edit, anchor in (("e001", "feet"), ("e002", "ground")):
        run("F01 ground", clip, proj_dir, "--scale", "1.4", "--edit", edit, "--anchor", anchor,
            "--no-compare", "--feather-px", "1", *gt_clicks(gt))  # fmt: skip
    report = evaluate(proj_dir, gt, stages=["scale"])
    sys.stdout.write("F01 feet (e001) vs ground (e002) (colorkey)\n")
    for metric in ("ground_contact_error", "anchor_jitter"):
        feet, ground = _scale_value(report, metric, "e001"), _scale_value(report, metric, "e002")
        assert abs(feet - ground) <= 0.5
    acc = [_scale_value(report, "scale_accuracy", e) for e in ("e001", "e002")]
    assert abs(acc[0] - acc[1]) <= 0.001
