"""Control-point tracking on the fixtures: accuracy targets, occlusion recovery, contract, CLI."""

import json
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from thunkin.cli import app
from thunkin.eval import assert_targets, evaluate
from thunkin.eval.selftest import copy_project
from thunkin.fixtures.export import read_gt_masks
from thunkin.io.frames import DirFrameSource
from thunkin.io.project import Project
from thunkin.track import get
from thunkin.track.run import run_tracking
from thunkin.types import ShotSpan

SHOT, CHAR = "s001", "c1"
NAMES = [
    "head_top", "chin", "l_shoulder", "r_shoulder", "l_hip", "r_hip",
    "l_knee", "r_knee", "l_ankle", "r_ankle", "l_wrist", "r_wrist",
]  # fmt: skip


def _gt(fixture_set, fid):
    return json.loads((fixture_set.gt_dir(fid) / "control_points.json").read_text())["tracked"]


def _seed(gt, frame):
    """User-placed points as a user would click them: whole pixels."""
    return {n: (float(round(p[0])), float(round(p[1]))) for n, p in gt[str(frame)].items()}


def _project_with_gt_masks(fixture_set, fid, dest: Path) -> Project:
    """A copy of the fixture project whose character masks are the ground-truth masks."""
    proj = Project.open(copy_project(fixture_set.project_dir(fid), dest))
    proj.write_masks(SHOT, CHAR, read_gt_masks(fixture_set.gt_dir(fid), "character"))
    return proj


@pytest.fixture(scope="module")
def f10(fixture_set, tmp_path_factory):
    """F10 tracked through the CLI from its pre-placed seeds (frame 40), then re-tracked with a
    second seed at frame 10 through `track add`. Returns (project dir, run doc, add doc)."""
    root = tmp_path_factory.mktemp("track_f10")
    proj = _project_with_gt_masks(fixture_set, "F10", root / "F10")
    runner = CliRunner()
    # remove the ground-truth `tracked` that the fixture ships so only our output remains
    path = proj.control_points_path(SHOT, CHAR)
    doc = Project.read_doc("control_points", path)
    doc["tracked"] = {}
    Project.write_doc("control_points", path, doc)
    res = runner.invoke(app, ["track", "run", str(proj.root), "--shot", SHOT, "--char", CHAR])
    assert res.exit_code == 0, res.output
    first = Project.read_doc("control_points", path)
    gt = _gt(fixture_set, "F10")
    args = ["track", "add", str(proj.root), "--frame", "10"]
    for n, (x, y) in _seed(gt, 10).items():
        args += ["--point", f"{n}={x:g},{y:g}"]
    res = runner.invoke(app, args)
    assert res.exit_code == 0, res.output
    second = Project.read_doc("control_points", path)
    return proj.root, first, second


def test_f10_meets_the_track_error_target_through_the_harness(f10, fixture_set, tmp_path):
    root, first, _ = f10
    # evaluate the single-seed result: put it back in a scratch copy of the project
    scratch = Project.open(copy_project(root, tmp_path / "scratch"))
    Project.write_doc("control_points", scratch.control_points_path(SHOT, CHAR), first)
    report = evaluate(scratch.root, fixture_set.gt_dir("F10"), stages=["track"])
    assert_targets(report, "track")  # track_error <= 2.0 px on F10


def test_f10_two_seeds_stay_accurate_and_both_are_hard_constraints(f10, fixture_set):
    root, _, second = f10
    gt = _gt(fixture_set, "F10")
    assert sorted(second["user_placed"], key=int) == ["10", "40"]
    for f in ("10", "40"):
        for n, (x, y, c) in second["tracked"][f].items():
            assert c == 1.0
            assert (x, y) == tuple(second["user_placed"][f][n])
    report = evaluate(root, fixture_set.gt_dir("F10"), stages=["track"])
    assert_targets(report, "track")
    errs = [
        np.hypot(p[0] - gt[t][n][0], p[1] - gt[t][n][1])
        for t, pts in second["tracked"].items()
        for n, p in pts.items()
        if gt[t][n][2] == 1.0
    ]
    assert np.mean(errs) <= 2.0


def test_f10_log_and_contract(f10):
    root, first, _ = f10
    shot = Project.open(root).shot(SHOT)
    frames = range(shot.start_frame, shot.end_frame + 1)
    assert sorted(map(int, first["tracked"])) == list(frames)
    for t in frames:
        pts = first["tracked"][str(t)]
        assert set(pts) == set(NAMES)
        for x, y, c in pts.values():
            assert np.isfinite([x, y, c]).all() and 0.0 <= c <= 1.0
    log = json.loads((root / "logs" / "track.json").read_text())
    assert log["stage"] == "track" and log["backend"] == "articulated"
    assert log["timings_s"]["track_s"] > 0 and log["frames"] == len(frames)


def test_track_preview_draws_the_skeleton(f10, tmp_path):
    root, _, _ = f10
    res = CliRunner().invoke(
        app,
        ["track", "preview", str(root), "--shot", SHOT, "--char", CHAR, "--out", str(tmp_path)],
        catch_exceptions=False,
    )
    assert res.exit_code == 0, res.output
    pngs = sorted(tmp_path.glob("*.png"))
    assert len(pngs) == 6  # every 12th of 72 frames
    from PIL import Image

    src = Image.open(root / "source" / "frames" / pngs[0].name)
    assert np.abs(np.asarray(Image.open(pngs[0]), int) - np.asarray(src, int)).sum() > 0


def test_cli_rejects_bad_input(f10):
    root, _, _ = f10
    runner = CliRunner()
    res = runner.invoke(app, ["track", "run", str(root), "--points", "40:head_top=oops"])
    assert res.exit_code == 1 and "cannot read point" in res.output
    res = runner.invoke(app, ["track", "run", str(root), "--points", "500:head_top=1,2"])
    assert res.exit_code == 1 and "outside shot" in res.output


@pytest.mark.parametrize("backend", ["articulated", "lucas_kanade"])
def test_contract_every_frame_every_seeded_name(fixture_set, backend):
    """Frames 36-48 of F10, seeded at frame 40 with a subset that omits the wrists and head."""
    pdir = fixture_set.project_dir("F10")
    span = ShotSpan(SHOT, 36, 48)
    frames = DirFrameSource(pdir / "source" / "frames", span)
    masks = {t: m for t, m in read_gt_masks(fixture_set.gt_dir("F10"), "character").items()}
    subset = ["l_shoulder", "r_shoulder", "l_hip", "r_hip", "l_ankle", "r_ankle"]
    gt = _gt(fixture_set, "F10")
    seeds = {40: {n: _seed(gt, 40)[n] for n in subset}}
    out = get(backend).track(frames, seeds, {t: masks[t] for t in range(36, 49)})
    assert sorted(out) == list(range(36, 49))
    for pts in out.values():
        assert set(pts) == set(subset)
        for x, y, c in pts.values():
            assert np.isfinite([x, y, c]).all() and 0.0 <= c <= 1.0
    assert all(out[40][n] == (*seeds[40][n], 1.0) for n in subset)


@pytest.mark.xfail(
    strict=True,
    reason="known gap: with only hips and ankles placed (no head, torso or knees) the torso "
    "has too little structure and the legs are lost around the crossing frames; measured mean "
    "error is about 10 px (README, Known limitations). The contract test above covers this subset.",
)
def test_articulated_subset_with_hips_and_ankles_only_tracks_accurately(fixture_set):
    pdir = fixture_set.project_dir("F10")
    frames = DirFrameSource(pdir / "source" / "frames", ShotSpan(SHOT, 34, 46))
    masks = read_gt_masks(fixture_set.gt_dir("F10"), "character")
    gt = _gt(fixture_set, "F10")
    subset = ["l_hip", "r_hip", "l_ankle", "r_ankle"]
    seeds = {40: {n: _seed(gt, 40)[n] for n in subset}}
    out = get("articulated").track(frames, seeds, {t: masks[t] for t in range(34, 47)})
    errs = [
        np.hypot(out[t][n][0] - gt[str(t)][n][0], out[t][n][1] - gt[str(t)][n][1])
        for t in out
        for n in subset
    ]
    assert np.mean(errs) <= 3.0, np.mean(errs)


def test_lucas_kanade_baseline_is_not_accurate_enough_on_limbs(fixture_set):
    """Documents the measured weakness (README): plain per-point LK loses the limbs of F10.

    This is the reason the CI backend is `articulated`; if this ever starts passing the 2.0 px
    target, `lucas_kanade` can take over and this test should be turned into the target check.
    """
    pdir = fixture_set.project_dir("F10")
    frames = DirFrameSource(pdir / "source" / "frames", ShotSpan(SHOT, 40, 60))
    masks = read_gt_masks(fixture_set.gt_dir("F10"), "character")
    gt = _gt(fixture_set, "F10")
    out = get("lucas_kanade").track(
        frames, {40: _seed(gt, 40)}, {t: masks[t] for t in range(40, 61)}
    )
    errs = [
        np.hypot(out[t][n][0] - gt[str(t)][n][0], out[t][n][1] - gt[str(t)][n][1])
        for t in out
        for n in NAMES
    ]
    assert np.mean(errs) > 2.0


# ---- F03: full occlusion ----------------------------------------------------------------


@pytest.fixture(scope="module")
def f03(fixture_set, tmp_path_factory):
    proj = _project_with_gt_masks(fixture_set, "F03", tmp_path_factory.mktemp("track_f03") / "F03")
    gt = _gt(fixture_set, "F03")
    res = run_tracking(proj, SHOT, CHAR, {20: _seed(gt, 20)})
    return res, gt


def _hidden_frames(gt):
    return [t for t in range(96) if all(gt[str(t)][n][2] < 1.0 for n in NAMES)]


def test_f03_has_a_full_occlusion(f03):
    _, gt = f03
    hidden = _hidden_frames(gt)
    assert len(hidden) >= 8 and hidden == list(range(hidden[0], hidden[-1] + 1))


def test_f03_hidden_points_are_not_trusted_and_long_gaps_are_logged(f03):
    res, gt = f03
    hidden = _hidden_frames(gt)
    tracked = res.doc["tracked"]
    for n in NAMES:  # during the full occlusion the points are interpolated, not trusted
        assert all(tracked[str(t)][n][2] <= 0.3 for t in hidden[2:]), n
    # the points are out of the mask for more than 24 frames (partial occlusion included), so
    # the last confident value is held and the stage log names each point and its frames
    for n in NAMES:
        assert any(f"'{n}'" in w and "holding" in w for w in res.log.warnings), n


@pytest.mark.parametrize(
    "name",
    [
        pytest.param(
            n,
            marks=pytest.mark.xfail(
                strict=True,
                reason="known gap: only the hand tip of the arm is visible for about 11 frames after "
                "the occlusion; the arm cannot be fitted from that and the point stays "
                "interpolated until the arm re-emerges (README, Known limitations)",
            ),
        )
        if n == "r_wrist"
        else n
        for n in NAMES
    ],
)
def test_f03_every_point_recovers_within_3px_within_5_frames_of_reappearing(f03, name):
    res, gt = f03
    last_hidden = _hidden_frames(gt)[-1]
    tracked = res.doc["tracked"]

    def err(t):
        p = tracked[str(t)][name]
        return float(np.hypot(p[0] - gt[str(t)][name][0], p[1] - gt[str(t)][name][1]))

    t0 = next(t for t in range(last_hidden + 1, 96) if gt[str(t)][name][2] == 1.0)
    assert min(err(t) for t in range(t0, t0 + 6)) <= 3.0, [
        round(err(t), 1) for t in range(t0, t0 + 6)
    ]
