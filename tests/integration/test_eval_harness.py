"""The evaluation harness checked against itself: ground truth copied in as stage output."""

import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from typer.testing import CliRunner

from thunkin.cli import app
from thunkin.eval import assert_targets, evaluate
from thunkin.eval.runner import FAIL, NOT_RUN, PASS, Report, Result
from thunkin.eval.selftest import copy_project, install_gt_outputs
from thunkin.eval.targets import ALL_FIXTURES, load_targets
from thunkin.io.frames import frame_name
from thunkin.io.project import Project

SELF_FIXTURES = ["F03", "F04", "F05", "F07", "F08", "F10"]
"""Occlusion with empty GT frames, a shadow, a jump, cropped feet, two shots, a proportions edit."""


@pytest.fixture(scope="module")
def selfcheck(fixture_set, tmp_path_factory):
    """{fixture id: (project dir, gt dir, Report)} with the GT installed as output."""
    root = tmp_path_factory.mktemp("selfcheck")
    out = {}
    for fid in SELF_FIXTURES:
        project = copy_project(fixture_set.project_dir(fid), root / fid)
        install_gt_outputs(project, fixture_set.gt_dir(fid), with_proportions=fid == "F10")
        gt = fixture_set.gt_dir(fid)
        out[fid] = (project, gt, evaluate(project, gt))
    return out


# metric -> perfect value. plate_temporal_flicker, errors and jitter are 0; scores are 1.
PERFECT = {
    "mask_iou": 1.0,
    "mask_boundary_f": 1.0,
    "plate_psnr": 100.0,
    "plate_temporal_flicker": 0.0,
    "scale_accuracy": 0.0,
    "anchor_jitter": 0.0,
    "ground_contact_error": 0.0,
    "untouched_identity": 1.0,
    "track_error": 0.0,
    "shot_boundary_f1": 1.0,
}


def test_gt_as_output_scores_perfectly(selfcheck):
    for fid, (_, _, report) in selfcheck.items():
        assert not [r for r in report.results if r.status in ("fail", "error")], (
            fid,
            [(r.metric, r.status, r.value, r.detail) for r in report.results],
        )
        measured = {r.metric for r in report.results if r.value is not None}
        for metric in PERFECT:
            if fid == "F07" and metric in ("anchor_jitter", "ground_contact_error"):
                continue  # the feet are below the frame: nothing to measure
            assert metric in measured, f"{fid}: {metric} was not measured"
        for r in report.results:
            if r.value is None or r.metric == "wall_time_s":
                continue
            want = {
                **PERFECT,
                "occluder_integrity": 1.0,
                "warp_target_error": 0.0,
                "plate_outside_hole_residual": 0.0,
                "occluder_spill": 0.0,
                "shadow_iou": 1.0,
            }[r.metric]
            assert r.value == pytest.approx(want, abs=1e-9), (fid, r.metric, r.params, r.value)


def test_gt_as_output_scores_zero_spill_and_residual(selfcheck):
    f03 = selfcheck["F03"][2]
    spill = [r for r in f03.rows("segment") if r.metric == "occluder_spill"]
    assert [(r.params, r.value, r.status) for r in spill] == [({"occluder": "o1"}, 0.0, PASS)]
    for fid, (_, _, report) in selfcheck.items():
        rows = [r for r in report.rows("plate") if r.metric == "plate_outside_hole_residual"]
        assert [r.value for r in rows] == [0.0], fid


def test_gt_as_output_scores_perfect_shadow_iou(selfcheck):
    rows = [r for r in selfcheck["F04"][2].rows("segment") if r.metric == "shadow_iou"]
    assert [(r.value, r.status, r.threshold) for r in rows] == [(1.0, PASS, 0.6)]
    # fixtures without a shadow: both masks empty on every frame, so not applicable, no row
    f03 = selfcheck["F03"][2]
    assert not [r for r in f03.results if r.metric == "shadow_iou"]
    assert any("F03 shadow_iou: not applicable" in n for n in f03.notes)


def test_floor_spill_fails_the_shadow_target(selfcheck, tmp_path):
    """GT shadow plus a floor patch as large as the shadow beside it scores about 0.5."""
    project, gt, _ = selfcheck["F04"]
    mut = copy_project(project, tmp_path / "F04")
    proj = Project.open(mut)
    shadow = proj.read_masks("s001", "c1", kind="shadow")
    spilled = {}
    for t, m in shadow.items():
        ys, xs = np.nonzero(m)
        m = m.copy()
        shifted = np.zeros_like(m)
        dx = int(xs.max() - xs.min()) + 4  # beside it, not overlapping
        shifted[ys, np.clip(xs + dx, 0, m.shape[1] - 1)] = 255
        spilled[t] = np.maximum(m, shifted)
    proj.write_masks("s001", "c1", spilled, kind="shadow")
    report = evaluate(mut, gt, stages=["segment"])
    (row,) = [r for r in report.rows("segment") if r.metric == "shadow_iou"]
    assert 0.45 < row.value < 0.55 and row.status == FAIL
    with pytest.raises(AssertionError, match="shadow_iou"):
        assert_targets(report, "segment", ["F04"])


def test_synthetic_spill_fails_the_target(selfcheck, tmp_path):
    """GT occluder plus a 40x120 rectangle beside the pillar (the house wall) in every frame."""
    project, gt, _ = selfcheck["F03"]
    mut = copy_project(project, tmp_path / "F03")
    proj = Project.open(mut)
    occ = proj.read_masks("s001", "c1", kind="occluders", occ_id="o1")
    spilled = {}
    for t, m in occ.items():
        m = m.copy()
        m[60:180, 390:430] = 255  # pillar spans x 225-375; 390 is beyond its 3 px dilation
        spilled[t] = m
    proj.write_masks("s001", "c1", spilled, kind="occluders", occ_id="o1")
    report = evaluate(mut, gt, stages=["segment"])
    (row,) = [r for r in report.rows("segment") if r.metric == "occluder_spill"]
    h, w = occ[0].shape
    assert row.value == pytest.approx(40 * 120 / (h * w))  # 0.0208
    assert row.status == FAIL and row.threshold == 0.001
    with pytest.raises(AssertionError, match="occluder_spill"):
        assert_targets(report, "segment", ["F03"])


def test_cropped_feet_are_not_applicable_not_an_error(selfcheck):
    report = selfcheck["F07"][2]
    assert not [r for r in report.results if r.status == "error"]
    assert report.value("anchor_jitter", "F07") is None
    assert any("F07 anchor_jitter: not applicable" in n for n in report.notes)


def test_gt_as_output_specific_rows(selfcheck):
    f03 = selfcheck["F03"][2]
    assert f03.value("occluder_integrity", "F03") == 1.0  # the pillar is intact
    assert f03.value("mask_iou", "F03") == 1.0  # frames with an empty GT mask are skipped
    f10 = selfcheck["F10"][2]
    assert f10.value("warp_target_error", "F10") == 0.0
    # an edit with a proportions operation reports its identity under both stages
    assert {r.stage for r in f10.results if r.metric == "untouched_identity"} == {
        "composite",
        "warp",
    }
    assert selfcheck["F08"][2].value("shot_boundary_f1", "F08") == 1.0


def test_targets_without_matching_scale_factor_are_not_run(selfcheck):
    # F01 is not in SELF_FIXTURES, but F05/F04 targets exist for anchor_jitter / contact error;
    # the e001 edit has factor 1.0, which no scale_accuracy target lists (0.5 / 1.4 / 2.0).
    rows = selfcheck["F05"][2].rows("scale")
    assert {r.status for r in rows if r.metric == "anchor_jitter"} == {PASS}
    assert not [r for r in rows if r.metric == "scale_accuracy" and r.target_id]


def test_assert_targets_passes_on_perfect_and_names_failures(selfcheck):
    report = selfcheck["F10"][2]
    assert_targets(report, "composite")
    assert_targets(report, "track")
    assert_targets(report, "warp")
    bad = Report(
        [
            Result("plate", "plate_psnr", "F01", FAIL, 25.0, "plate.psnr.static", ">=", 32.0),
            Result("plate", "plate_psnr", "F04", PASS, 40.0, "plate.psnr.static", ">=", 32.0),
        ]
    )
    with pytest.raises(AssertionError) as err:
        assert_targets(bad, "plate")
    text = str(err.value)
    assert "1 of 2 plate target(s) not met" in text
    assert "plate.psnr.static" in text and "F01" in text and "25.00" in text and ">= 32" in text
    assert "F04" not in text
    assert_targets(bad, "plate", fixtures=["F04"])  # the failing fixture is out of scope


def test_assert_targets_rejects_vacuous_stage(fixture_set):
    report = evaluate(fixture_set.project_dir("F01"), fixture_set.gt_dir("F01"))
    assert all(r.status == NOT_RUN for r in report.results if r.target_id)
    with pytest.raises(AssertionError, match="not_run"):
        assert_targets(report, "segment")
    assert_targets(report, "segment", allow_not_run=True)
    with pytest.raises(AssertionError, match="no target rows"):
        assert_targets(report, "warp")  # F01 has no warp target


def test_missing_outputs_report_not_run_not_perfect(fixture_set):
    report = evaluate(fixture_set.project_dir("F01"), fixture_set.gt_dir("F01"), stages=["plate"])
    assert [(r.metric, r.status, r.value) for r in report.results] == [
        ("plate_outside_hole_residual", NOT_RUN, None),
        ("plate_psnr", NOT_RUN, None),
        ("plate_temporal_flicker", NOT_RUN, None),
    ]
    with pytest.raises(ValueError):
        evaluate(fixture_set.project_dir("F01"), fixture_set.gt_dir("F01"), stages=["nope"])


def _rewrite(path: Path, fn) -> None:
    arr = np.array(Image.open(path))
    Image.fromarray(fn(arr)).save(path)


def test_harness_detects_corrupted_outputs(selfcheck, tmp_path):
    """Mutations a correct harness must notice (and one it must not)."""
    project, gt, _ = selfcheck["F10"]
    mut = copy_project(project, tmp_path / "mut")
    comp0 = (
        mut
        / "shots"
        / "s001"
        / "characters"
        / "c1"
        / "edits"
        / "e001"
        / "composite"
        / frame_name(0)
    )
    pristine = np.array(Image.open(comp0))

    def poke(y: int, x: int):
        def fn(a: np.ndarray) -> np.ndarray:
            a = a.copy()
            a[y, x] = (a[y, x].astype(int) + 7) % 256
            return a

        return fn

    ok = evaluate(mut, gt, stages=["composite"])
    assert ok.value("untouched_identity", "F10") == 1.0
    # frame 0: the figure starts near x=70, so a pixel in the sky corner is outside the region
    _rewrite(comp0, poke(2, 600))
    far = evaluate(mut, gt, stages=["composite"])
    assert far.value("untouched_identity", "F10", edit="e001") < 1.0
    assert [r.status for r in far.rows("composite") if r.target_id] == [FAIL]
    # a change on the figure itself (inside the composite region) is allowed
    Image.fromarray(pristine).save(comp0)
    ys, xs = np.nonzero(np.array(Image.open(gt / "masks" / "character" / frame_name(0))))
    _rewrite(comp0, poke(int(ys[0]), int(xs[0])))
    inside = evaluate(mut, gt, stages=["composite"])
    assert inside.value("untouched_identity", "F10", edit="e001") == 1.0


def test_harness_detects_flipped_masks_and_wrong_plate(selfcheck, tmp_path):
    project, gt, _ = selfcheck["F05"]
    mut = copy_project(project, tmp_path / "mut")
    char = mut / "shots" / "s001" / "characters" / "c1"
    for sub, fn in (
        ("masks/character", np.flipud),
        ("plate", lambda a: np.clip(a.astype(int) + 20, 0, 255).astype(np.uint8)),
    ):
        for p in sorted((char / sub).glob("*.png")):
            arr = fn(np.array(Image.open(p)))
            p.unlink()
            Image.fromarray(arr).save(p)
    report = evaluate(mut, gt, stages=["segment", "plate"])
    assert report.value("mask_iou", "F05") < 0.5  # a flipped mask no longer overlaps
    psnr = report.value("plate_psnr", "F05")
    assert psnr == pytest.approx(20 * np.log10(255 / 20), abs=0.3)  # uniform +20 error


def test_targets_file_mirrors_evaluation_section_4():
    """Every row of the EVALUATION.md section 4 table is in targets.yaml, with the same numbers."""
    doc = (Path(__file__).parents[2] / "docs" / "EVALUATION.md").read_text("utf-8")
    section = doc.split("## 4. Targets")[1].split("\n## ")[0]
    rows = [ln for ln in section.splitlines() if ln.startswith("| ") and "---" not in ln][1:]
    doc_rows = set()
    for ln in rows:
        stage, metric, fixtures, target = (c.strip() for c in ln.strip("|").split("|"))
        metric = re.search(r"`(\w+)`", metric).group(1)
        ids: set[str] = set()
        if fixtures == "all":
            ids = set(ALL_FIXTURES)
        for a, b in re.findall(r"F(\d\d)–F(\d\d)", fixtures):
            ids |= {f"F{i:02d}" for i in range(int(a), int(b) + 1)}
        ids |= set(re.findall(r"F\d\d", fixtures))
        cmp_ = ">=" if "≥" in target else "<=" if "≤" in target else "=="
        doc_rows.add(
            (stage, metric, frozenset(ids), cmp_, float(re.search(r"[\d.]+", target).group()))
        )
    yaml_rows = {
        (t.stage, t.metric, frozenset(t.fixtures), t.comparator, t.threshold)
        for t in load_targets()
    }
    assert yaml_rows == doc_rows


def test_cli_run_and_sheet_on_unprocessed_fixture(fixture_set, tmp_path):
    runner = CliRunner()
    out = tmp_path / "r" / "report.md"
    res = runner.invoke(
        app,
        ["eval", "run", "--fixtures", str(fixture_set.root), "--only", "F01", "--out", str(out)],
    )
    assert res.exit_code == 0, res.output
    text = out.read_text()
    assert "not run" in text and "plate_psnr" in text and "F01" in text
    sheet = tmp_path / "r" / "report" / "F01_walk_static.png"
    assert sheet.is_file() and "report/F01_walk_static.png" in text
    img = np.array(Image.open(sheet))
    assert img.shape == (24 + 3 * 180, 4 * 320, 3)
    # source panel is a picture; mask, plate and composite panels are mostly placeholder grey
    row = img[24 : 24 + 180]
    assert len(np.unique(row[:, :320].reshape(-1, 3), axis=0)) > 200
    for k in (1, 2, 3):
        panel = row[:, k * 320 : (k + 1) * 320]
        assert (np.all(panel == 96, axis=-1)).mean() > 0.9, k

    res = runner.invoke(
        app,
        [
            "eval",
            "sheet",
            "--fixtures",
            str(fixture_set.root),
            "--only",
            "F02",
            "--out",
            str(tmp_path / "s"),
        ],
    )
    assert res.exit_code == 0 and (tmp_path / "s" / "F02_walk_pan.png").is_file()


def test_cli_exit_code_is_nonzero_on_failed_target(selfcheck, tmp_path):
    project, gt, _ = selfcheck["F05"]
    fx = tmp_path / "F05_jump"
    fx.mkdir()
    mut = copy_project(project, fx / "project")
    (fx / "gt").symlink_to(gt)
    char = mut / "shots" / "s001" / "characters" / "c1" / "masks" / "character"
    for p in char.glob("*.png"):
        p.unlink()
        Image.fromarray(np.zeros((360, 640), np.uint8)).save(p)
    res = CliRunner().invoke(
        app,
        [
            "eval",
            "run",
            "--fixtures",
            str(tmp_path),
            "--out",
            str(tmp_path / "r.md"),
            "--no-sheets",
        ],
    )
    assert res.exit_code == 1
    assert "FAIL" in (tmp_path / "r.md").read_text()


def test_eval_package_does_not_import_torch():
    code = (
        "import sys, thunkin.eval, thunkin.eval.sheets, thunkin.eval.selftest, thunkin.cli;"
        "sys.exit(1 if any(m == 'torch' or m.startswith('torch.') for m in sys.modules) else 0)"
    )
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0
