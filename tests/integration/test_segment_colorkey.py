"""colorkey on the WP-03 synthetic clips: EVALUATION.md targets, multi-frame prompts, outputs.

The same checks run on the real fixture set via `segment_checks.check_segmentation` (WP-07).
"""

import json

import numpy as np
import pytest
from segment_checks import check_segmentation
from segment_synth import gt_dict
from typer.testing import CliRunner

from thunkin.cli import app
from thunkin.eval.metrics import mask_iou
from thunkin.io import ffmpeg
from thunkin.segment.evaluate import score_masks
from thunkin.segment.postprocess import PostProcess
from thunkin.segment.prompts import add_click
from thunkin.segment.stage import run_segment
from thunkin.types import PointPrompt


def _iou(pred, gt):
    """IoU of one frame (GT non-empty), via the canonical eval metric."""
    return mask_iou({0: pred}, {0: gt})


@pytest.mark.parametrize("name", ["baseline", "occluded", "two_figures"])
def test_colorkey_meets_default_targets(name, synth_project, synth_clips):
    project = synth_project(name)
    scores = check_segmentation(project, "c1", gt_dict(synth_clips[name].gt["character"]))
    assert scores["log"]["backend"] == "colorkey"


def test_colorkey_meets_thin_limb_targets(synth_project, synth_clips):
    project = synth_project("thin_limbs")
    gt = gt_dict(synth_clips["thin_limbs"].gt["character"])
    check_segmentation(project, "c1", gt, fixture_class="thin_limbs")


def test_full_occlusion_gives_zero_masks_then_recovers(synth_project, synth_clips):
    clip = synth_clips["occluded"]
    project = synth_project("occluded")
    rec = run_segment(project, "s001", "c1")
    masks = project.read_masks("s001", "c1")
    hidden = [i for i, g in enumerate(clip.gt["character"]) if not g.any()]
    assert len(hidden) >= 8
    assert all(not masks[i].any() for i in hidden)
    after = hidden[-1] + 8  # re-acquired once it is back in view
    assert _iou(masks[after], clip.gt["character"][after]) > 0.85
    assert rec["empty_frames"] >= len(hidden)
    assert any("empty on" in w for w in rec["warnings"])


def test_corrective_clicks_on_second_frame_change_the_result(synth_project, synth_clips):
    clip = synth_clips["two_figures"]
    gt = gt_dict(clip.gt["character"])
    project = synth_project("two_figures")
    run_segment(project, "s001", "c1")
    before = project.read_masks("s001", "c1")
    for p in clip.extras["corrective"]:  # frame 28: exclude the other figure, include the head
        add_click(project, "s001", "c1", PointPrompt(**p))
    rec = run_segment(project, "s001", "c1")
    after = project.read_masks("s001", "c1")
    assert rec["prompt_frames"] == [5, 28]
    # Frames nearer to frame 5 than to 28 (<= 16) keep the first prompts' result exactly.
    assert all(np.array_equal(before[i], after[i]) for i in range(0, 17))
    changed = [i for i in range(17, 48) if not np.array_equal(before[i], after[i])]
    assert 28 in changed and len(changed) >= 5
    owned = list(range(17, 48))
    iou_before = mask_iou({i: before[i] for i in owned}, {i: gt[i] for i in owned})
    iou_after = mask_iou({i: after[i] for i in owned}, {i: gt[i] for i in owned})
    assert iou_after > iou_before
    assert _iou(after[28], gt[28]) > _iou(before[28], gt[28])


def test_shadow_and_occluder_masks_written(synth_project, synth_clips):
    base = synth_project("baseline")
    rec = run_segment(base, "s001", "c1")
    assert "shadow" in rec["outputs"]
    sh = score_masks(base, "c1", gt_dict(synth_clips["baseline"].gt["shadow"]), kind="shadow")
    assert sh["mask_iou"] >= 0.75  # WP-03 regression guard (no EVALUATION.md target)
    occ = synth_project("occluded")
    rec = run_segment(occ, "s001", "c1")
    assert "occluders/o1" in rec["outputs"]
    gt_occ = gt_dict(synth_clips["occluded"].gt["occluders/o1"])
    o = score_masks(occ, "c1", gt_occ, kind="occluders", occ_id="o1")
    assert o["mask_iou"] >= 0.9  # WP-03 regression guard
    char = occ.read_masks("s001", "c1")
    occm = occ.read_masks("s001", "c1", kind="occluders", occ_id="o1")
    assert all(not np.any((char[i] > 0) & (occm[i] > 0)) for i in char)


def test_removed_prompts_remove_their_masks(synth_project):
    project = synth_project("baseline")
    run_segment(project, "s001", "c1")
    assert project.masks_dir("s001", "c1", "shadow").is_dir()
    doc = project.read_doc("prompts", project.prompts_path("s001", "c1"))
    del doc["shadow"]
    project.write_doc("prompts", project.prompts_path("s001", "c1"), doc)
    rec = run_segment(project, "s001", "c1")
    assert not project.masks_dir("s001", "c1", "shadow").exists()
    assert any("removed" in w for w in rec["warnings"])


def test_stage_log_records_timings_and_params(synth_project):
    project = synth_project("two_figures")
    run_segment(project, "s001", "c1", post=PostProcess(temporal_median=True))
    log = json.loads((project.logs_dir / "segment.json").read_text())
    entry = log["entries"]["s001/c1"]
    assert entry["backend"] == "colorkey" and entry["device"] == "cpu"
    assert entry["frames"] == 48 and entry["postprocess"]["temporal_median"] is True
    assert entry["timings"]["total_s"] > 0 and entry["timings"]["character_s"] > 0
    assert entry["backend_params"]["palette_tol"] > 0


def test_cli_add_click_run_and_preview(synth_project, synth_clips, tmp_path):
    project = synth_project("baseline")
    project.prompts_path("s001", "c1").unlink()
    runner = CliRunner()
    root = str(project.root)
    click = synth_clips["baseline"].prompts["character"][0]
    res = runner.invoke(
        app,
        ["segment", "add-click", root, "--shot", "s001", "--frame", "5", "--x", "1", "--y", "1",
         "--label", "0", "--no-run"],
    )  # fmt: skip
    assert res.exit_code == 0, res.output
    res = runner.invoke(
        app,
        ["segment", "add-click", root, "--shot", "s001", "--frame", "5", "--x", "999", "--y",
         "1"],
    )  # fmt: skip
    assert res.exit_code == 1 and "outside" in res.output
    res = runner.invoke(
        app,
        ["segment", "add-click", root, "--shot", "s001", "--frame", str(click["frame"]), "--x",
         str(click["x"]), "--y", str(click["y"])],
    )  # fmt: skip
    assert res.exit_code == 0, res.output
    assert "segmented s001/c1: 48 frames" in res.output
    assert len(project.read_masks("s001", "c1")) == 48
    res = runner.invoke(app, ["segment", "run", root, "--shot", "s001", "--temporal-median"])
    assert res.exit_code == 0, res.output
    res = runner.invoke(app, ["segment", "run", root, "--shot", "s001", "--backend", "nope"])
    assert res.exit_code == 1 and "unknown segment backend" in res.output
    out = tmp_path / "preview.mp4"
    res = runner.invoke(app, ["segment", "preview", root, "--shot", "s001", "--out", str(out)])
    assert res.exit_code == 0, res.output
    info = ffmpeg.probe(out)
    assert (info.width, info.height) == (640, 360)
