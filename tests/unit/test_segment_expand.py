"""One-click expansion (thunkin.segment.expand) on small synthetic masks: no torch, no weights."""

import numpy as np
import pytest

from thunkin.io.project import Project
from thunkin.io.stagelog import read_stage_log
from thunkin.segment import stage
from thunkin.segment.expand import (
    Plausibility,
    border_fraction,
    box_from_mask,
    choose_candidate,
    main_component_fraction,
    wants_expansion,
)
from thunkin.types import PointPrompt, ShotSpan

H, W = 60, 80
CLICK = PointPrompt(0, 40, 30, 1)


def rect(x0, y0, x1, y1):
    m = np.zeros((H, W), bool)
    m[y0:y1, x0:x1] = True
    return m


TORSO = rect(35, 25, 46, 36)  # the clicked part
FIGURE = rect(30, 10, 51, 55)  # the whole figure, contains the torso
BACKGROUND = ~rect(36, 26, 45, 35) | TORSO  # nearly the whole frame


def test_largest_plausible_candidate_wins_over_model_score():
    # SAM's order: whole-ish, part, larger part; the part has the highest predicted IoU.
    idx, infos, found = choose_candidate([FIGURE, TORSO, BACKGROUND], [0.4, 0.9, 0.6], [CLICK])
    assert found and idx == 0
    assert infos[0].plausible and infos[1].plausible
    assert not infos[2].plausible  # too large and wraps the border
    assert any("area" in r for r in infos[2].reasons)
    assert any("border" in r for r in infos[2].reasons)


def test_candidate_must_hold_positive_and_avoid_negative_clicks():
    neg = PointPrompt(0, 32, 50, 0)  # inside FIGURE, outside TORSO (another figure, say)
    idx, infos, found = choose_candidate([FIGURE, TORSO], [0.5, 0.8], [CLICK, neg])
    assert found and idx == 1
    assert any("negative" in r for r in infos[0].reasons)
    off = rect(0, 0, 10, 10)
    _, infos, _ = choose_candidate([off], [0.9], [CLICK])
    assert any("positive" in r for r in infos[0].reasons)


def test_scattered_candidate_is_implausible():
    scatter = TORSO | rect(2, 2, 12, 12) | rect(65, 45, 77, 57)
    assert main_component_fraction(scatter) < 0.9
    idx, infos, found = choose_candidate([scatter, TORSO], [0.9, 0.5], [CLICK])
    assert found and idx == 1
    assert any("component" in r for r in infos[0].reasons)


def test_no_plausible_candidate_falls_back_to_model_choice():
    empty = np.zeros((H, W), bool)
    idx, infos, found = choose_candidate([BACKGROUND, empty, BACKGROUND], [0.2, 0.1, 0.7], [CLICK])
    assert not found and idx == 2
    assert infos[1].reasons == ("empty",)


def test_limits_are_configurable():
    big = rect(0, 0, 60, 60)  # 0.75 of the frame; covers 0.645 of the border
    _, infos, found = choose_candidate([big], [0.5], [CLICK])
    assert not found
    loose = Plausibility(max_area_frac=0.8, max_border_frac=0.7)
    idx, _, found = choose_candidate([big], [0.5], [CLICK], loose)
    assert found and idx == 0
    with pytest.raises(ValueError):
        choose_candidate([big], [0.5, 0.4], [CLICK])


def test_border_and_component_fractions():
    assert border_fraction(np.zeros((H, W), bool)) == 0.0
    assert border_fraction(np.ones((H, W), bool)) == 1.0
    left = rect(0, 0, 1, H)  # the whole left column
    assert border_fraction(left) == pytest.approx(H / (2 * (W + H) - 4))
    assert main_component_fraction(FIGURE) == 1.0
    assert main_component_fraction(np.zeros((H, W), bool)) == 1.0


def test_box_from_mask_pads_and_clips():
    assert box_from_mask(FIGURE, pad_frac=0.0) == [30.0, 10.0, 50.0, 54.0]
    x0, y0, x1, y1 = box_from_mask(FIGURE, pad_frac=0.1)
    assert (x0, y0, x1, y1) == pytest.approx([27.9, 5.5, 52.1, 58.5])
    assert box_from_mask(rect(0, 0, 80, 60), pad_frac=0.5) == [0.0, 0.0, 79.0, 59.0]
    with pytest.raises(ValueError):
        box_from_mask(np.zeros((H, W), bool))


def test_expansion_only_for_a_single_positive_click():
    neg = PointPrompt(0, 1, 1, 0)
    assert wants_expansion([CLICK])
    assert wants_expansion([CLICK, neg])
    assert not wants_expansion([CLICK, PointPrompt(0, 41, 12, 1)])
    assert not wants_expansion([neg])


class _FakeSegmenter:
    """Stands in for a backend that reports a one-click expansion (as sam2 does)."""

    version = "fake"

    def __init__(self, **_kwargs):
        self.last_expansion = None

    def segment(self, frames, prompts):
        self.last_expansion = {"frame": prompts[0].frame, "mode": "mask", "chosen": 0}
        span = frames.frame_range()
        h, w = frames.get(span.start_frame).shape[:2]
        return {t: np.zeros((h, w), np.uint8) for t in range(span.start_frame, span.end_frame + 1)}


def test_stage_log_records_the_expansion(tiny_video, tmp_path, monkeypatch):
    project = Project.create(tiny_video, tmp_path / "p")
    project.add_shot(ShotSpan("s001", 0, 23), characters=["c1"])
    doc = {"character": [{"frame": 5, "x": 10, "y": 10, "label": 1}]}
    project.write_doc("prompts", project.prompts_path("s001", "c1"), doc)
    monkeypatch.setattr(stage.registry, "get", lambda *_a, **kw: _FakeSegmenter(**kw))
    rec = stage.run_segment(project, "s001", "c1", backend="fake")
    assert rec["expansion"] == {"frame": 5, "mode": "mask", "chosen": 0}
    log = read_stage_log(project.logs_dir, "segment")
    assert log["entries"]["s001/c1"]["expansion"]["chosen"] == 0


def test_correct_mask_removes_and_adds_parts():
    from thunkin.segment.expand import correct_mask, part_under_click

    tracked = np.zeros((40, 40), np.uint8)
    tracked[5:35, 10:20] = 255  # body
    tracked[0:5, 12:18] = 255  # head
    head = np.zeros((40, 40), bool)
    head[0:5, 12:18] = True
    whole = tracked > 0
    arm = np.zeros((40, 40), bool)
    arm[10:14, 20:30] = True
    # the part under a click is the smallest candidate containing it
    assert np.array_equal(part_under_click([whole, head], 14, 2), head)
    assert part_under_click([head], 30, 30) is None
    neg, pos = PointPrompt(3, 14, 2, 0), PointPrompt(3, 25, 12, 1)
    out = correct_mask(tracked, [neg, pos], [head, arm])
    assert not out[0:5].any()  # head gone, with its 1 px border
    assert out[10:14, 20:30].all() and out[20, 15]
    # clicks that agree with the mask change nothing; a missing part is ignored
    agree = correct_mask(
        tracked, [PointPrompt(3, 15, 20, 1), PointPrompt(3, 35, 35, 0)], [None, None]
    )
    assert np.array_equal(agree, whole)
