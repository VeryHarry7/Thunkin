"""SAM 2.1 backend tests. Skipped unless explicitly enabled and the model is available.

Enable with THUNKIN_SEGMENT_ML_TESTS=1 (CPU) or THUNKIN_GPU_TESTS=1, plus
`pip install 'thunkin[segment-ml]'` and the pinned weights in $THUNKIN_CACHE (the backend
downloads them on first use outside tests; tests never download). Set THUNKIN_SAM2_DEVICE to
choose the device (default cpu). On a 4-core CPU the full-target test takes about an hour.
"""

import os

import numpy as np
import pytest
from segment_checks import check_segmentation
from segment_synth import gt_dict, render, to_project

from thunkin.errors import BackendUnavailable
from thunkin.eval.metrics import mask_iou
from thunkin.segment.stage import check_masks
from thunkin.types import PointPrompt, ShotSpan

pytestmark = [pytest.mark.gpu, pytest.mark.segment_ml]
DEVICE = os.environ.get("THUNKIN_SAM2_DEVICE", "cpu")
RUN_ML = "1" in (os.environ.get("THUNKIN_GPU_TESTS"), os.environ.get("THUNKIN_SEGMENT_ML_TESTS"))


def _iou(pred, gt):
    """IoU of one frame (GT non-empty), via the canonical eval metric."""
    return mask_iou({0: pred}, {0: gt})


@pytest.fixture(scope="module")
def sam2():
    if not RUN_ML:
        pytest.skip("SAM 2 tests are off: set THUNKIN_SEGMENT_ML_TESTS=1 or THUNKIN_GPU_TESTS=1")
    from thunkin.segment import get

    try:
        return get("sam2", device=DEVICE, download=False)
    except BackendUnavailable as exc:
        pytest.skip(f"SAM 2 backend unavailable here: {exc}")


def test_sam2_contract_and_offset_shot(sam2, tmp_path):
    clip = render("two_figures")
    project = to_project(clip, tmp_path)
    project.add_shot(ShotSpan("s002", 3, 14))  # 12 frames, not starting at 0
    frames = project.frames("s002")
    clicks = [PointPrompt(**c) for c in clip.extras["whole_prompts"]["character"] if c["label"]]
    masks = sam2.segment(frames, [*clicks, PointPrompt(12, 5, 5, 0)])
    check_masks(masks, frames.frame_range(), (project.width, project.height), "sam2")
    gt = clip.gt["character"]
    ious = [_iou(masks[i], gt[i]) for i in masks]
    assert min(ious) > 0.8, ious


@pytest.mark.parametrize(
    ("name", "fixture_class"),
    [
        ("baseline", "default"),
        ("occluded", "default"),
        ("two_figures", "default"),
        ("thin_limbs", "thin_limbs"),
    ],
)
def test_sam2_meets_targets(sam2, name, fixture_class, tmp_path):
    clip = render(name)
    project = to_project(clip, tmp_path)
    # SAM 2 needs the whole-figure prompt: a single torso click selects a part (measured).
    project.write_doc("prompts", project.prompts_path("s001", "c1"), clip.extras["whole_prompts"])
    scores = check_segmentation(
        project,
        "c1",
        gt_dict(clip.gt["character"]),
        fixture_class=fixture_class,
        backend="sam2",
        device=DEVICE,
        backend_kwargs={"download": False},
    )
    t = scores["log"]["timings"]
    print(  # noqa: T201  (measured numbers for the handoff, shown with -s)
        f"sam2 {name}: iou={scores['mask_iou']:.4f} bf={scores['mask_boundary_f']:.4f} "
        f"fp={scores['false_positive_px']} character_s={t['character_s']} total_s={t['total_s']}"
    )


def _short_shot(project, clip, before, after):
    """Shot s002: a few frames around the clip's one-click prompt frame."""
    p = clip.prompts["character"][0]["frame"]
    span = ShotSpan("s002", max(0, p - before), min(len(clip.frames) - 1, p + after))
    project.add_shot(span)
    return project.frames("s002"), p


@pytest.mark.parametrize("mode", ["mask", "box"])
def test_sam2_one_click_selects_the_whole_figure(sam2, mode, tmp_path):
    """The default single torso click (WP-03: IoU 0.13 without expansion) now gives the
    whole figure, through either expansion strategy."""
    clip = render("baseline")
    project = to_project(clip, tmp_path)
    frames, p = _short_shot(project, clip, 3, 4)
    clicks = [PointPrompt(**c) for c in clip.prompts["character"]]
    sam2.one_click = mode
    try:
        masks = sam2.segment(frames, clicks)
    finally:
        sam2.one_click = "mask"
    check_masks(masks, frames.frame_range(), (project.width, project.height), "sam2")
    assert sam2.last_expansion["frame"] == p and sam2.last_expansion["plausible_found"]
    gt = clip.gt["character"]
    ious = [_iou(masks[i], gt[i]) for i in masks if gt[i].any()]
    assert float(np.mean(ious)) >= 0.92, ious


def test_sam2_corrective_clicks_after_one_click(sam2, tmp_path):
    """A later prompted frame is a correction, not a new expansion, and a negative click there
    removes the clicked part on that frame. WP-03c measured that the model alone does not do
    this, with or without the mask-prompt start (one_click "mask" and "off": the clicked pixel
    stays 255, 14-63 px change), so `correction="mask"` (default) removes the part under the
    click from the tracked mask and re-prompts the frame with the result."""
    clip = render("baseline")
    project = to_project(clip, tmp_path)
    frames, p = _short_shot(project, clip, 0, 6)
    one = [PointPrompt(**c) for c in clip.prompts["character"]]
    first = sam2.segment(frames, one)
    t = p + 6
    ys, xs = np.nonzero(first[t])
    top = int(ys.min())  # the head: the top rows of the tracked figure
    head = [(x, y) for x, y in zip(xs, ys, strict=True) if y <= top + 4]
    hx, hy = head[len(head) // 2]
    neg = PointPrompt(t, int(hx), int(hy), 0)
    masks = sam2.segment(frames, [*one, neg])
    assert sam2.last_expansion["frame"] == p  # only the first prompted frame was expanded
    assert first[t][hy, hx] == 255 and masks[t][hy, hx] == 0
    (fix,) = sam2.last_corrections
    assert fix["frame"] == t and fix["area_after"] < fix["area_before"]
    # the whole head goes, not only the clicked pixel: nothing is left in the top 20 rows
    assert not masks[t][top : top + 20].any()
    assert all(np.array_equal(first[i], masks[i]) for i in range(p, p + 4))  # owned by p


def test_sam2_correction_clicks_mode_keeps_the_model_behaviour(sam2, tmp_path):
    """correction="clicks" passes corrective clicks to the model unchanged (WP-03b behaviour):
    measured, the lone negative head click then leaves the head in place."""
    clip = render("baseline")
    project = to_project(clip, tmp_path)
    frames, p = _short_shot(project, clip, 0, 6)
    one = [PointPrompt(**c) for c in clip.prompts["character"]]
    first = sam2.segment(frames, one)
    t = p + 6
    ys, xs = np.nonzero(first[t])
    top = int(ys.min())
    head = [(x, y) for x, y in zip(xs, ys, strict=True) if y <= top + 4]
    hx, hy = head[len(head) // 2]
    sam2.correction = "clicks"
    try:
        masks = sam2.segment(frames, [*one, PointPrompt(t, int(hx), int(hy), 0)])
    finally:
        sam2.correction = "mask"
    assert sam2.last_corrections == []
    assert masks[t][top : top + 20].any()


def test_sam2_never_expands_shadow_clicks(sam2):
    """A shadow lies on a larger surface: on F04 the largest plausible candidate for the shadow
    click was the floor (shadow IoU 0.013), so shadow clicks are passed through unchanged."""
    from thunkin.segment import get

    shadow = get("sam2", device=DEVICE, download=False, target="shadow")
    frame = np.zeros((48, 64, 3), np.uint8)
    assert shadow.expand(frame, [PointPrompt(0, 10, 10, 1)]) is None
    assert shadow._image_model is None
