"""Segmenter contract (ARCHITECTURE.md section 5) for every backend that can run here."""

import numpy as np
import pytest
from segment_synth import PAL_A, Figure, render, to_project

from thunkin.errors import BackendUnavailable
from thunkin.segment import BACKENDS, get
from thunkin.segment.stage import check_masks
from thunkin.types import PointPrompt, ShotSpan


@pytest.fixture(scope="module")
def offset_shot(tmp_path_factory):
    """The two-figure clip with a shot that does not start at frame 0 (global indices)."""
    clip = render("two_figures")
    project = to_project(clip, tmp_path_factory.mktemp("contract"))
    project.add_shot(ShotSpan("s002", 10, 33))
    return project, clip


@pytest.mark.parametrize("name", sorted(BACKENDS))
def test_segmenter_contract(name, offset_shot):
    project, clip = offset_shot
    try:
        seg = get(name, device="cpu")
    except BackendUnavailable as exc:
        pytest.skip(f"{name}: {exc}")
    frames = project.frames("s002")
    x = int(Figure(x=120.0 + 6.0 * 12, phase=0.0, pal=PAL_A).torso_centre()[0])  # frame 12
    y = clip.prompts["character"][0]["y"]
    prompts = [PointPrompt(12, x, y, 1), PointPrompt(30, 5, 5, 0)]  # two prompted frames
    masks = seg.segment(frames, prompts)
    check_masks(masks, frames.frame_range(), (project.width, project.height), name)
    assert sorted(masks) == list(range(10, 34))
    assert all(m.flags.c_contiguous or m.ndim == 2 for m in masks.values())
    assert masks[12].any()
    # the input frames must not be modified (they are read-only views)
    assert not frames.get(12).flags.writeable


def test_check_masks_rejects_contract_violations():
    span = ShotSpan("s", 3, 4)
    good = {3: np.zeros((2, 2), np.uint8), 4: np.full((2, 2), 255, np.uint8)}
    check_masks(good, span, (2, 2), "x")
    from thunkin.errors import ContractError

    for bad in (
        {3: good[3]},
        {3: good[3], 4: np.ones((2, 2), np.uint8)},
        {3: good[3], 4: np.zeros((2, 2), np.float32)},
        {3: good[3], 4: np.zeros((3, 2), np.uint8)},
    ):
        with pytest.raises(ContractError):
            check_masks(bad, span, (2, 2), "x")
