"""Unit tests for the transform stage: anchors, smoothing, gap filling and the affine scale."""

import numpy as np
import pytest

from thunkin.errors import ContractError, UserInputError
from thunkin.eval import metrics as M
from thunkin.transform import BACKENDS
from thunkin.transform.anchor import (
    MAX_GAP,
    centroid_anchor,
    compute_anchors,
    feet_anchor,
    fill_gaps,
    moving_median,
)
from thunkin.transform.run import check_operations
from thunkin.transform.scale import ScaleTransform, scale_layer
from thunkin.types import ShotSpan, TransformContext

W, H = 160, 120


def rect_mask(x0, y0, x1, y1, w=W, h=H):
    m = np.zeros((h, w), np.uint8)
    m[y0:y1, x0:x1] = 255
    return m


def test_feet_anchor_bottom_band_and_lowest_row():
    m = rect_mask(40, 10, 60, 110)  # 100 rows -> band of 3 rows
    m[107:110, 40:50] = 0  # bottom 3 rows only cover x 50..59
    x, y = feet_anchor(m)
    assert y == 109.0 and x == pytest.approx(54.5)
    tiny = rect_mask(5, 5, 8, 6)  # one row: band is at least 1 row
    assert feet_anchor(tiny) == (6.0, 5.0)
    assert feet_anchor(np.zeros((H, W), np.uint8)) is None


def test_centroid_anchor():
    assert centroid_anchor(rect_mask(10, 20, 30, 60)) == (19.5, 39.5)
    assert centroid_anchor(np.zeros((H, W), np.uint8)) is None


def test_moving_median_removes_spikes_keeps_monotone_motion_and_ignores_none():
    raw = {t: (float(t), 100.0) for t in range(20)}
    raw[7] = (7.0, 90.0)  # one-frame spike
    raw[12] = None
    out = moving_median(raw, 5)
    assert out[7] == (7.0, 100.0)  # spike gone
    assert out[12] is None  # None stays None (filled later)
    # linear motion passes unchanged, also at the shot edges and next to the missing frame
    assert all(out[t][0] == float(t) for t in range(20) if t != 12)
    assert out[0] == raw[0]  # no frame before 0: the balanced window is just frame 0
    assert moving_median(raw, 1)[7] == (7.0, 90.0)  # window 1 = no smoothing
    with pytest.raises(UserInputError):
        moving_median(raw, 0)


def test_fill_gaps_interpolates_short_and_holds_long():
    v = {t: None for t in range(40)}
    v[2] = (0.0, 10.0)
    v[2 + MAX_GAP + 1] = (13.0, 23.0)  # gap of exactly MAX_GAP frames: interpolated
    v[30] = (100.0, 100.0)  # gap of 30 - 15 - 1 = 14 frames: held
    out, interp, held = fill_gaps(v)
    assert out[0] == out[1] == (0.0, 10.0)  # leading gap holds the first value
    assert out[8] == pytest.approx((6.0, 16.0))
    assert interp == list(range(3, 15))
    assert all(out[t] == (13.0, 23.0) for t in range(16, 30))  # held last value
    assert all(out[t] == (100.0, 100.0) for t in range(31, 40))
    assert held == [0, 1, *range(16, 30), *range(31, 40)]
    empty, _, _ = fill_gaps({0: None, 1: None})
    assert empty == {0: None, 1: None}


def test_compute_anchors_smooths_noisy_feet():
    rng = np.random.default_rng(0)
    masks = {}
    for t in range(48):
        bottom = 100 + int(rng.integers(-1, 2)) if t % 3 == 0 else 100  # 1 px segmentation noise
        masks[t] = rect_mask(30 + t, 20, 50 + t, bottom + 1)
    raw = compute_anchors(masks, smoothing_frames=1)
    smooth = compute_anchors(masks, smoothing_frames=7)
    jit_raw = np.std(np.diff([raw.anchors[t][1] for t in range(48)]))
    # the balanced window has fewer neighbours in the first and last 3 frames (radius 3)
    jit_smooth = np.std(np.diff([smooth.anchors[t][1] for t in range(3, 45)]))
    assert jit_raw > 0.3 and jit_smooth == 0.0
    assert smooth.anchors[0] == raw.anchors[0]  # frame 0: nothing before it to balance
    assert smooth.anchors[10][0] == pytest.approx(39.5 + 10)  # x follows the walk exactly


def test_feet_anchor_clamped_at_bottom_edge_with_one_warning():
    masks = {t: rect_mask(40, 50, 60, H) for t in range(10)}  # touches the bottom row
    masks[3] = np.zeros((H, W), np.uint8)
    track = compute_anchors(masks, shot_id="s009")
    assert track.clamped_frames == [0, 1, 2, 4, 5, 6, 7, 8, 9]
    assert all(track.anchors[t][1] == H - 1 for t in range(10))
    assert len(track.warnings) == 1
    assert "s009" in track.warnings[0] and "anchor 'point'" in track.warnings[0]
    assert track.pivot(0) == (49.5, H - 0.5)  # bottom edge of the lowest row


def test_point_and_centroid_modes():
    masks = {t: rect_mask(10 + t, 10, 30 + t, 50) for t in range(5)}
    pt = compute_anchors(masks, mode="point", anchor_point=[80, 100])
    assert all(pt.anchors[t] == (80.0, 100.0) for t in range(5))
    assert pt.pivot(2) == (80.0, 100.5) and not pt.warnings
    assert compute_anchors(masks, mode="point", anchor_point=[80, 300]).warnings == []
    assert compute_anchors(masks, mode="point", anchor_point=[-5, 100]).warnings
    with pytest.raises(UserInputError, match="anchor_point"):
        compute_anchors(masks, mode="point")
    c = compute_anchors(masks, mode="centroid", smoothing_frames=3)
    assert c.anchors[2] == (21.5, 29.5) and c.pivot(2) == (21.5, 29.5)
    with pytest.raises(UserInputError, match="unknown anchor mode"):
        compute_anchors(masks, mode="head")


def colour_layer(mask, rgb=(200, 60, 30)):
    lay = np.zeros(mask.shape + (4,), np.uint8)
    lay[mask > 0] = (*rgb, 255)
    return lay


@pytest.mark.parametrize("factor", [0.25, 0.5, 0.8, 1.4, 2.0, 3.0])
def test_scale_layer_height_and_ground_row(factor):
    m = rect_mask(70, 60, 90, 100)  # 40 rows, lowest row 99
    pivot = (79.5, 99.5)
    out = scale_layer(colour_layer(m), factor, pivot, W, H)
    hard = out[..., 3] > 127
    rows = np.flatnonzero(hard.any(axis=1))
    expected = min(round(40 * factor), 100)  # clipped at the top for large factors
    assert abs(len(rows) - expected) <= 1
    assert rows[-1] == 99  # the ground row never moves
    assert out.dtype == np.uint8 and out.shape == (H, W, 4)
    # colour is the flat source colour wherever the layer is substantially opaque (no fringe)
    solid = out[..., 3] > 200
    assert np.abs(out[solid, :3].astype(int) - (200, 60, 30)).max() <= 2


def test_scale_layer_clips_instead_of_shifting():
    m = rect_mask(70, 10, 90, 100)  # 90 rows; x2 would need 180 rows
    out = scale_layer(colour_layer(m), 2.0, (79.5, 99.5), W, H)
    rows = np.flatnonzero((out[..., 3] > 127).any(axis=1))
    assert rows[0] == 0 and rows[-1] == 99


def test_scale_layer_identity_empty_and_deterministic():
    rng = np.random.default_rng(3)
    lay = colour_layer(rect_mask(20, 20, 60, 80))
    lay[..., :3] = rng.integers(0, 256, (H, W, 3))
    lay[lay[..., 3] == 0] = 0
    assert np.array_equal(scale_layer(lay, 1.0, (40, 79.5), W, H), lay)
    assert not scale_layer(np.zeros((H, W, 4), np.uint8), 1.7, (5, 5), W, H).any()
    a = scale_layer(lay, 1.37, (40, 79.5), W, H)
    b = scale_layer(lay.copy(), 1.37, (40, 79.5), W, H)
    assert np.array_equal(a, b)
    with pytest.raises(ContractError):
        scale_layer(lay[..., :3], 1.2, (0, 0), W, H)


def test_scale_transform_same_t_for_shadow_and_registered():
    assert BACKENDS["affine"] is ScaleTransform
    masks = {t: rect_mask(60, 40, 80, 100) for t in range(3)}
    shadow_mask = rect_mask(50, 96, 100, 104)
    ctx = TransformContext(
        shot=ShotSpan("s001", 0, 2),
        masks=masks,
        tracks=None,
        params={
            "type": "scale",
            "factor": 2.0,
            "anchor": "feet",
            "anchor_point": None,
            "smoothing_frames": 7,
        },
        width=W,
        height=H,
    )
    tr = ScaleTransform()
    c, s = tr.apply(1, colour_layer(masks[1]), colour_layer(shadow_mask, (0, 0, 0)), ctx)
    # pivot y 99.5: shadow rows 96..103 span 95.5..103.5 -> 91.5..107.5, i.e. rows 92..107
    srows = np.flatnonzero((s[..., 3] > 127).any(axis=1))
    assert (srows[0], srows[-1]) == (92, 107)
    assert M.mask_lowest_row(c[..., 3] > 127) == 99
    assert tr.apply(1, colour_layer(masks[1]), None, ctx)[1] is None
    ctx.params = {**ctx.params, "type": "proportions"}
    with pytest.raises(ContractError, match="only 'scale'"):
        ScaleTransform().apply(0, colour_layer(masks[0]), None, ctx)


def test_unsupported_operations_are_contract_errors():
    doc = {"operations": [{"type": "proportions", "leg_length": 1.2}]}
    with pytest.raises(ContractError, match="not supported"):
        check_operations(doc)
    with pytest.raises(ContractError, match="not supported"):
        check_operations({"operations": [{"type": "teleport"}]})
    op = {"type": "scale", "factor": 1.4}
    assert check_operations({"operations": [op]}) is op
    with pytest.raises(UserInputError, match="combine"):
        check_operations({"operations": [op, op]})
