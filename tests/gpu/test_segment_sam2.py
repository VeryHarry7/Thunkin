"""SAM 2.1 backend tests. Skipped unless explicitly enabled and the model is available.

Enable with THUNKIN_SEGMENT_ML_TESTS=1 (CPU) or THUNKIN_GPU_TESTS=1, plus
`pip install 'thunkin[segment-ml]'` and the pinned weights in $THUNKIN_CACHE (the backend
downloads them on first use outside tests; tests never download). Set THUNKIN_SAM2_DEVICE to
choose the device (default cpu). On a 4-core CPU the full-target test takes about an hour.
"""

import os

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
