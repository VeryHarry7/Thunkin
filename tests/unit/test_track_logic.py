"""Backend-independent tracking logic: seed merge, gap filling, parsing, skeleton, parts."""

import logging

import numpy as np
import pytest

from thunkin.errors import UserInputError
from thunkin.track import BACKENDS
from thunkin.track.common import (
    SeededTracker,
    TrackWarnings,
    blend_weight,
    fill_gaps,
    merge_seed_tracks,
)
from thunkin.track.parts import part_layout
from thunkin.track.run import parse_point, parse_points
from thunkin.track.skeleton import Skeleton
from thunkin.types import ShotSpan


def test_backends_registered():
    assert {"lucas_kanade", "articulated"} <= set(BACKENDS)


def test_blend_weight_is_linear_over_six_frames_around_the_midpoint():
    a, b = 10, 30  # midpoint 20
    ws = [blend_weight(t, a, b, 6) for t in range(10, 31)]
    assert ws[0] == 0.0 and ws[-1] == 1.0
    assert blend_weight(16, a, b, 6) == 0.0 and blend_weight(23, a, b, 6) == 1.0
    mid = [blend_weight(t, a, b, 6) for t in range(17, 23)]  # the six frames of the window
    assert all(0.0 < w < 1.0 for w in mid)
    assert np.all(np.diff(mid) > 0) and np.allclose(np.diff(mid), 1 / 6)
    assert abs(blend_weight(20, a, b, 6) + blend_weight(19, a, b, 6) - 1.0) < 1e-9  # symmetric


def test_nearest_seed_wins_and_blends():
    frames = list(range(0, 41))
    ta = {t: (0.0, 0.0, 1.0) for t in frames}  # seed at 0 says x = 0 everywhere
    tb = {t: (100.0, 0.0, 1.0) for t in frames}  # seed at 40 says x = 100
    merged = merge_seed_tracks(frames, {0: ta, 40: tb}, blend=6)
    assert merged[5][0] == 0.0 and merged[35][0] == 100.0
    assert 0.0 < merged[20][0] < 100.0
    xs = [merged[t][0] for t in frames]
    assert xs == sorted(xs)  # no pop: monotone from one seed's value to the other's
    assert max(np.diff(xs)) < 25.0  # the jump of 100 is spread over the 6-frame window


def test_blend_uses_the_other_track_when_one_is_lost():
    frames = list(range(0, 41))
    ta = {t: (0.0, 0.0, 0.0 if t == 19 else 1.0) for t in frames}
    tb = {t: (100.0, 0.0, 1.0) for t in frames}
    assert merge_seed_tracks(frames, {0: ta, 40: tb}, blend=6)[19][0] == 100.0


def test_short_gap_is_interpolated_with_confidence_zero():
    frames = list(range(10))
    track = {t: (float(t), 2.0 * t, 1.0) for t in frames}
    for t in (4, 5, 6):
        track[t] = (999.0, 999.0, 0.0)
    w = TrackWarnings()
    out = fill_gaps(frames, track, "knee", warnings=w)
    for t in (4, 5, 6):
        assert out[t][2] == 0.0
        assert out[t][0] == pytest.approx(t) and out[t][1] == pytest.approx(2 * t)
    assert not w.messages


def test_long_gap_holds_last_value_and_warns(caplog):
    frames = list(range(60))
    track = {t: (float(t), 0.0, 1.0) for t in frames}
    for t in range(10, 40):  # 30 frames lost
        track[t] = (0.0, 0.0, 0.0)
    w = TrackWarnings()
    with caplog.at_level(logging.WARNING, logger="thunkin.track"):
        out = fill_gaps(frames, track, "l_ankle", max_gap=24, warnings=w)
    assert all(out[t][:2] == (9.0, 0.0) and out[t][2] == 0.0 for t in range(10, 40))
    assert len(w.messages) == 1 and "l_ankle" in w.messages[0] and "10-39" in w.messages[0]
    assert "l_ankle" in caplog.text


def test_gap_of_exactly_24_frames_is_still_interpolated():
    frames = list(range(40))
    track = {t: (float(t), 0.0, 1.0) for t in frames}
    for t in range(5, 29):
        track[t] = (0.0, 0.0, 0.0)
    out = fill_gaps(frames, track, "p", max_gap=24, warnings=TrackWarnings())
    assert out[16][0] == pytest.approx(16.0)


class _Const(SeededTracker):
    """Backend that returns each seed's value everywhere in its range (for testing the merge)."""

    name = "const"

    def propagate(self, frames, mask, seed_frame, points, first, last):
        return {t: {n: (*p, 1.0) for n, p in points.items()} for t in range(first, last + 1)}


class _Frames:
    def __init__(self, a, b):
        self._span = ShotSpan("s", a, b)

    def __len__(self):
        return self._span.end_frame - self._span.start_frame + 1

    def frame_range(self):
        return self._span

    def get(self, i):
        return np.zeros((4, 4, 3), np.uint8)

    def iter(self):
        return iter(())


def test_tracker_returns_every_frame_every_name_with_valid_confidence():
    tr = _Const()
    out = tr.track(_Frames(100, 160), {110: {"a": (0, 0), "b": (5, 5)}, 150: {"a": (100, 0)}}, None)
    assert sorted(out) == list(range(100, 161))
    for pts in out.values():
        assert set(pts) == ({"a", "b"})
        assert all(0.0 <= p[2] <= 1.0 for p in pts.values())
    assert out[110]["a"] == (0.0, 0.0, 1.0) and out[150]["a"] == (100.0, 0.0, 1.0)
    assert out[120]["a"][0] == 0.0 and out[140]["a"][0] == 100.0  # nearest seed wins
    assert out[100]["b"][:2] == (5.0, 5.0)


def test_seed_outside_shot_is_a_user_error():
    with pytest.raises(UserInputError):
        _Const().track(_Frames(0, 10), {50: {"a": (0, 0)}}, None)


def test_parse_points():
    assert parse_point("l_knee=335.5, 280") == ("l_knee", (335.5, 280.0))
    seeds = parse_points("12:head_top=400,180;chin=400,206|60:head_top=410,185")
    assert seeds == {
        12: {"head_top": (400.0, 180.0), "chin": (400.0, 206.0)},
        60: {"head_top": (410.0, 185.0)},
    }
    assert parse_points("a=1,2", default_frame=7) == {7: {"a": (1.0, 2.0)}}
    for bad in ("", "a=1,2", "12:a=1", "12:=1,2"):
        with pytest.raises(UserInputError):
            parse_points(bad)


def test_skeleton_pulls_a_flat_limb_joint_back_between_its_neighbours():
    rest = {"l_hip": (0.0, 0.0), "l_knee": (0.0, 30.0), "l_ankle": (0.0, 60.0)}
    sk = Skeleton(rest)
    eye = np.eye(2)
    # hip and ankle measured well; the knee measurement is 10 px off along the limb but its
    # information is only across the limb (weak along it)
    along_weak = np.array([[1.0, 0.0], [0.0, 0.01]])
    out = sk.refine(
        {
            "l_hip": (np.array([0.0, 0.0]), eye * 4),
            "l_ankle": (np.array([30.0, 40.0]), eye * 4),
            "l_knee": (np.array([0.0, 40.0]), along_weak),
        },
        {n: p for n, p in rest.items()},
    )
    d1 = np.hypot(*np.subtract(out["l_knee"], out["l_hip"]))
    d2 = np.hypot(*np.subtract(out["l_ankle"], out["l_knee"]))
    assert d1 == pytest.approx(30.0, abs=1.0) and d2 == pytest.approx(30.0, abs=1.0)


def test_part_layout_copes_with_subsets():
    full = [
        "head_top", "chin", "l_shoulder", "r_shoulder", "l_hip", "r_hip",
        "l_knee", "r_knee", "l_ankle", "r_ankle", "l_wrist", "r_wrist",
    ]  # fmt: skip
    names = [p for p, _ in part_layout(full)]
    assert names == ["head", "torso", "l_thigh", "l_shin", "r_thigh", "r_shin", "l_arm", "r_arm"]
    minimal = ["l_hip", "r_hip", "l_ankle", "r_ankle"]
    layout = dict(part_layout(minimal))
    assert layout["torso"] == ["l_hip", "r_hip"]
    assert layout["l_leg"] == ["l_hip", "l_ankle"] and layout["r_leg"] == ["r_hip", "r_ankle"]
    assert dict(part_layout(["chin"])) == {"pt_chin": ["chin"]}
