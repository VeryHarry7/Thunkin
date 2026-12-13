"""Plate stage on the WP-01 fixtures, with GT masks standing in for segmentation (WP-03).

Targets are EVALUATION.md section 4; metrics are the local ones in thunkin/plate/_metrics.py
until WP-12 provides thunkin.eval.metrics.
"""

import json
import sys

import pytest
from plate_helpers import project_with_gt_masks
from typer.testing import CliRunner

from thunkin.cli import app
from thunkin.fixtures.export import read_gt_background, read_gt_json
from thunkin.io.project import Project
from thunkin.plate._metrics import plate_psnr, plate_temporal_flicker
from thunkin.plate.camera import analyse_camera
from thunkin.plate.holes import build_holes
from thunkin.plate.run import build_plate, read_camera, read_holes

# fixture, min PSNR (dB), max flicker (None: no target)
TARGETS = [("F01", 32.0, 1.0), ("F04", 32.0, None), ("F02", 28.0, 1.0)]


@pytest.mark.parametrize(("fid", "min_psnr", "max_flicker"), TARGETS)
def test_plate_targets_default_backend(fixture_set, tmp_path, fid, min_psnr, max_flicker):
    proj = project_with_gt_masks(fixture_set, fid, tmp_path / "proj")
    res = build_plate(proj, "s001", "c1")
    span = proj.shot("s001")
    plates = proj.read_frames(proj.plate_dir("s001", "c1"), span)
    holes = read_holes(proj, "s001", "c1")
    gt_all = read_gt_background(fixture_set.gt_dir(fid))
    gt = {i: gt_all[i] for i in plates}
    psnr = plate_psnr(plates, gt, holes)
    flicker = plate_temporal_flicker(plates, gt, holes)
    sys.stdout.write(f"{fid}: plate_psnr={psnr:.2f} dB flicker={flicker:.4f} stats={res.stats}\n")
    assert psnr >= min_psnr
    if max_flicker is not None:
        assert flicker <= max_flicker
    # camera written into shot.json matches the fixture's true camera
    true_cam = read_gt_json(fixture_set.gt_dir(fid), "shots")["shots"][0]["camera"]
    assert proj.shot_info("s001")["camera"] == true_cam == res.camera.camera
    assert read_camera(proj, "s001", "c1").camera == true_cam
    doc = json.loads((proj.logs_dir / "plate.json").read_text())
    assert doc["stage"] == "plate" and doc["backend"] == "median+telea"
    assert doc["camera"] == true_cam and "total_s" in doc["timings_s"]
    if fid == "F02":  # pans exactly 5 px/frame (integer crop of a wide plate)
        cam = read_camera(proj, "s001", "c1")
        assert max(abs(dx - 5 * t) + abs(dy) for t, (dx, dy) in cam.offsets.items()) < 0.05


def test_two_shot_cameras(fixture_set):
    """F08: the static shot and the pan shot are classified separately (analysis only)."""
    from thunkin.fixtures.export import read_gt_masks

    proj = fixture_set.project("F08")
    gt = fixture_set.gt_dir("F08")
    ch, sh = read_gt_masks(gt, "character"), read_gt_masks(gt, "shadow")
    got = {}
    for sid in proj.shot_ids():
        span = proj.shot(sid)
        r = range(span.start_frame, span.end_frame + 1)
        frames = dict(proj.frames(span, cache_size=len(r)).iter())
        holes = build_holes({i: ch[i] for i in r}, {i: sh[i] for i in r})
        got[sid] = analyse_camera(frames, holes).camera
    assert got == {s["shot_id"]: s["camera"] for s in read_gt_json(gt, "shots")["shots"]}


def test_cli_build_and_preview(fixture_set, tmp_path):
    proj = project_with_gt_masks(fixture_set, "F01", tmp_path / "proj")
    runner = CliRunner()
    r = runner.invoke(
        app,
        ["plate", "build", str(proj.root), "--shot", "s001", "--char", "c1", "--margin-px", "6"],
    )
    assert r.exit_code == 0, r.output
    assert "camera static" in r.output
    out = tmp_path / "plate.mp4"
    r = runner.invoke(
        app,
        ["plate", "preview", str(proj.root), "--shot", "s001", "--char", "c1", "--out", str(out)],
    )
    assert r.exit_code == 0, r.output
    assert out.is_file() and out.stat().st_size > 1000
    r = runner.invoke(app, ["plate", "build", str(proj.root), "--shot", "s009", "--char", "c1"])
    assert r.exit_code == 1 and "unknown shot" in r.output


def test_missing_masks_fail_fast(fixture_set, tmp_path):
    import shutil

    shutil.copytree(fixture_set.project_dir("F01"), tmp_path / "proj")
    proj = Project.open(tmp_path / "proj")
    from thunkin.errors import ContractError

    with pytest.raises(ContractError, match="missing mask"):
        build_plate(proj, "s001", "c1")
    assert not proj.plate_dir("s001", "c1").exists()


def test_rebuild_with_other_backend_replaces_plate(fixture_set, tmp_path):
    proj = project_with_gt_masks(fixture_set, "F01", tmp_path / "proj")
    build_plate(proj, "s001", "c1", backend="telea", margin_px=4)
    holes4 = read_holes(proj, "s001", "c1")
    build_plate(proj, "s001", "c1")
    holes6 = read_holes(proj, "s001", "c1")
    assert all((holes6[i] >= holes4[i]).all() for i in holes4)
    assert sum(int((h > 0).sum()) for h in holes6.values()) > sum(
        int((h > 0).sum()) for h in holes4.values()
    )
