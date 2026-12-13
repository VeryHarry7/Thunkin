"""Compositor units on hand-made arrays: layer order, feather rule, halo, shadow, occluders."""

import numpy as np
import pytest

from thunkin.composite.compositor import (
    composite_frame,
    estimate_shadow_darkness,
    extend_colour,
    feather_alpha,
)

H, W = 40, 60
BG = (200, 180, 90)
FG = (30, 60, 160)


def _plate() -> np.ndarray:
    return np.full((H, W, 3), BG, np.uint8)


def _layer(x0=20, x1=40, y0=10, y1=30, colour=FG) -> np.ndarray:
    lay = np.zeros((H, W, 4), np.uint8)
    lay[y0:y1, x0:x1, :3] = colour
    lay[y0:y1, x0:x1, 3] = 255
    return lay


def test_zero_feather_is_hard_over():
    out = composite_frame(_plate(), _plate(), _layer(), feather_px=0)
    assert (out[10:30, 20:40] == FG).all()
    outside = np.ones((H, W), bool)
    outside[10:30, 20:40] = False
    assert (out[outside] == BG).all()


def test_interior_never_translucent_and_edge_ramps():
    lay = _layer()
    a = feather_alpha(lay, 2.0, np.ones((H, W), bool))
    assert (a[12:28, 22:38] == 1.0).all()  # inside the mask eroded by ceil(feather)
    assert 0.0 < a[20, 19] < 0.5 and 0.5 <= a[20, 20] < 1.0  # ramp straddles the hard edge
    assert a[20, 10] == 0.0 or a[20, 10] < 0.01


def test_no_halo_on_flat_background():
    """Every output pixel is a convex mix of plate and layer colour: no dark or bright fringe."""
    out = composite_frame(
        _plate(), _plate(), _layer(), feather_px=2.0, hole=np.full((H, W), 255, np.uint8)
    ).astype(int)
    lo = np.minimum(BG, FG) - 1
    hi = np.maximum(BG, FG) + 1
    assert (out >= lo).all() and (out <= hi).all()


def test_colour_extension_ignores_transparent_black():
    lay = _layer()  # transparent pixels are (0, 0, 0)
    col = extend_colour(lay, 2.0)
    assert np.allclose(col[20, 18], FG, atol=1)  # just outside the mask: layer colour, not black


def test_feather_bounded_by_layer_and_hole():
    lay = _layer()
    hole = np.zeros((H, W), np.uint8)
    hole[5:35, 15:45] = 255
    a_hole = feather_alpha(lay, 2.0, hole > 0)
    a_none = feather_alpha(lay, 2.0, None)
    assert a_none[20, 18] == 0.0  # no layer alpha, no hole: the compositor does not touch it
    assert a_hole[20, 18] > 0.0
    assert (a_hole[:, :15] == 0).all() and (a_hole[:, 45:] == 0).all()


def test_shadow_is_multiplied_not_blended():
    sh = np.zeros((H, W, 4), np.uint8)
    sh[:, 5:15, 3] = 255
    sh[:, 5:15, :3] = 255  # colour must be ignored
    out = composite_frame(
        _plate(), _plate(), np.zeros((H, W, 4), np.uint8), sh, feather_px=0, shadow_darkness=0.4
    )
    assert np.allclose(out[20, 10], np.array(BG) * 0.6, atol=1)
    assert (out[20, 30] == BG).all()


def test_order_shadow_under_character_and_occluders_on_top():
    sh = np.zeros((H, W, 4), np.uint8)
    sh[:, :, 3] = 255
    src = np.full((H, W, 3), (1, 2, 3), np.uint8)
    occ1 = np.zeros((H, W), np.uint8)
    occ1[0:20, 25:35] = 255
    occ2 = np.zeros((H, W), np.uint8)
    occ2[10:30, 30:45] = 255
    out = composite_frame(
        _plate(), src, _layer(), sh, [occ1, occ2], feather_px=0, shadow_darkness=0.5
    )
    assert (out[25, 22] == FG).all()  # character drawn over the darkened plate
    assert np.allclose(out[35, 5], np.array(BG) * 0.5, atol=1)
    assert (out[5, 30] == (1, 2, 3)).all() and (out[28, 40] == (1, 2, 3)).all()  # occluders


def test_independent_of_layer_content():
    """Any RGBA layer works: a half-transparent, off-centre blob is fine."""
    rng = np.random.default_rng(0)
    lay = np.zeros((H, W, 4), np.uint8)
    lay[5:20, 5:30, :3] = rng.integers(0, 255, (15, 25, 3), dtype=np.uint8)
    lay[5:20, 5:30, 3] = rng.integers(0, 255, (15, 25), dtype=np.uint8)
    out = composite_frame(_plate(), _plate(), lay, feather_px=1.0)
    assert out.shape == (H, W, 3) and out.dtype == np.uint8
    assert (out[:, 40:] == BG).all()


def test_shadow_darkness_estimate():
    src = {0: np.full((H, W, 3), 120, np.uint8)}
    plate = {0: np.full((H, W, 3), 200, np.uint8)}
    sh = {0: np.zeros((H, W), np.uint8)}
    sh[0][10:20, 10:30] = 255
    ch = {0: np.zeros((H, W), np.uint8)}
    d, n = estimate_shadow_darkness(src, plate, sh, ch)
    assert n == 200 and d == pytest.approx(0.4, abs=1e-6)
    ch[0][10:20, 10:20] = 255  # the character covers half the shadow: excluded from the estimate
    assert estimate_shadow_darkness(src, plate, sh, ch)[1] == 100
    d0, n0 = estimate_shadow_darkness(src, plate, {0: np.zeros((H, W), np.uint8)}, ch)
    assert n0 == 0 and d0 == 0.35


def test_shape_checks():
    with pytest.raises(ValueError):
        composite_frame(_plate(), _plate(), np.zeros((H, W, 3), np.uint8))
