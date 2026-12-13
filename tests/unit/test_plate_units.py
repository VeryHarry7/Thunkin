import math

import numpy as np
import pytest
from plate_helpers import DictFrameSource, synthetic_clip

from thunkin import plate
from thunkin.errors import ContractError, UserInputError
from thunkin.plate._metrics import plate_psnr, plate_temporal_flicker
from thunkin.plate.camera import CameraAnalysis, analyse_camera
from thunkin.plate.holes import build_holes, dilate
from thunkin.plate.mosaic import build_mosaic, masked_median, snap_offsets

# ---- holes -------------------------------------------------------------------------------------


def test_dilate_is_a_disk_of_margin_radius():
    m = np.zeros((41, 41), np.uint8)
    m[20, 20] = 255
    d = dilate(m, 6)
    ys, xs = np.nonzero(d)
    assert ys.min() == 14 and ys.max() == 26 and xs.min() == 14 and xs.max() == 26
    assert d[14, 14] == 0  # disk, not square
    assert np.array_equal(dilate(m, 0), m)
    with pytest.raises(UserInputError):
        dilate(m, -1)


def test_build_holes_unions_character_and_shadow():
    c = {0: np.zeros((20, 30), np.uint8)}
    s = {0: np.zeros((20, 30), np.uint8)}
    c[0][2, 2] = 255
    s[0][15, 25] = 255
    h = build_holes(c, s, margin_px=1)[0]
    assert h.dtype == np.uint8 and set(np.unique(h)) == {0, 255}
    assert h[2, 3] == 255 and h[15, 24] == 255 and h[10, 10] == 0
    with pytest.raises(ContractError):
        build_holes(c, {1: s[0]})


# ---- masked median -----------------------------------------------------------------------------


def test_masked_median_ignores_masked_samples():
    stack = np.array([[[10]], [[200]], [[12]], [[11]]], np.uint8)  # (T=4, P=1, C=1)
    valid = np.array([[True], [False], [True], [True]])
    med, count = masked_median(stack, valid)
    assert count[0] == 3 and med[0, 0] == 11


def test_masked_median_even_count_and_empty():
    stack = np.array([[[10, 0]], [[13, 0]]], np.uint8).reshape(2, 1, 2)
    med, count = masked_median(stack, np.array([[True], [True]]))
    assert count[0] == 2 and med[0, 0] == 12  # (10 + 13 + 1) // 2, half up
    med, count = masked_median(stack, np.array([[False], [False]]))
    assert count[0] == 0 and med[0].tolist() == [0, 0]


def test_snap_offsets():
    s = snap_offsets({0: (5.02, -2.4), 1: (0.3, 7.96)}, 0.05)
    assert s == {0: (5.0, -2.4), 1: (0.3, 8.0)}
    assert snap_offsets({0: (5.02, 0.0)}, 0.0) == {0: (5.02, 0.0)}


def test_mosaic_reports_never_seen_pixels():
    f = {i: np.full((10, 10, 3), 50, np.uint8) for i in range(3)}
    h = {i: np.zeros((10, 10), np.uint8) for i in range(3)}
    for i in range(3):
        h[i][4:6, 4:6] = 255  # same spot in every frame: never revealed
    mos = build_mosaic(f, h, {i: (0.0, 0.0) for i in range(3)})
    assert (~mos.seen).sum() == 4 and mos.covered.all()


# ---- camera ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "speed", "camera", "tol"),
    [
        ("static", 0.0, "static", 1e-3),
        ("pan", 3.0, "pan", 0.02),
        ("pan", 2.5, "pan", 0.05),
        ("pan", -1.7, "pan", 0.1),
        ("zoom", 0.0, "other", None),
    ],
)
def test_camera_analysis(kind, speed, camera, tol):
    c = synthetic_clip(kind, speed=speed)
    cam = analyse_camera(c.frames, build_holes(c.masks, margin_px=6))
    assert cam.camera == camera
    if tol is not None:
        err = max(
            math.hypot(cam.offsets[t][0] - x, cam.offsets[t][1] - y)
            for t, (x, y) in c.offsets.items()
        )
        assert err <= tol
    doc = cam.to_json()
    assert CameraAnalysis.from_json(doc).camera == camera


# ---- metrics -----------------------------------------------------------------------------------


def test_plate_psnr_formula():
    gt = {0: np.zeros((4, 4, 3), np.uint8), 1: np.zeros((4, 4, 3), np.uint8)}
    p = {0: gt[0].copy(), 1: gt[1].copy()}
    hole = {0: np.zeros((4, 4), np.uint8), 1: np.zeros((4, 4), np.uint8)}
    hole[0][0, 0] = 255
    hole[1][0, 0] = 255
    assert plate_psnr(p, gt, hole) == math.inf
    p[0][0, 0] = 10  # error 10 on 3 of 6 channel samples -> MSE 50
    p[0][3, 3] = 99  # outside the hole: ignored
    assert plate_psnr(p, gt, hole) == pytest.approx(10 * math.log10(255**2 / 50))
    assert math.isnan(plate_psnr(p, gt, {0: hole[0] * 0, 1: hole[1] * 0}))


def test_plate_temporal_flicker_formula():
    gt = {i: np.full((2, 2, 3), 7, np.uint8) for i in range(3)}
    hole = {i: np.full((2, 2), 255, np.uint8) for i in range(3)}
    assert plate_temporal_flicker(gt, gt, hole) == 0.0
    p = {0: gt[0], 1: gt[1] + 4, 2: gt[2]}  # |diff| 4 on both pairs
    assert plate_temporal_flicker(p, gt, hole) == pytest.approx(4.0)
    assert plate_temporal_flicker(gt, p, hole) == pytest.approx(-4.0)


# ---- backends on synthetic clips ---------------------------------------------------------------


@pytest.mark.parametrize("backend", ["median", "aligned_median", "telea", "median+telea"])
def test_backends_keep_pixels_outside_hole_and_cover_every_frame(backend):
    c = synthetic_clip("pan", speed=2.5, n=12)
    holes = build_holes(c.masks, margin_px=6)
    out = plate.get(backend).build(DictFrameSource(c.frames), holes, margin_px=6)
    assert sorted(out) == sorted(c.frames)
    for i, f in c.frames.items():
        assert out[i].dtype == np.uint8 and out[i].shape == f.shape
        assert np.array_equal(out[i][holes[i] == 0], f[holes[i] == 0])


def test_subpixel_alignment_beats_integer_alignment():
    """Fractional pans: sub-pixel resampling is measured against integer-rounded offsets."""
    c = synthetic_clip("pan", speed=2.5)
    holes = build_holes(c.masks, margin_px=6)
    cam = analyse_camera(c.frames, holes)
    fs = DictFrameSource(c.frames)
    sub = plate.get("aligned_median", camera=cam).build(fs, holes)
    rounded = CameraAnalysis(
        "pan", {t: (float(round(x)), float(round(y))) for t, (x, y) in cam.offsets.items()}
    )
    integer = plate.get("aligned_median", camera=rounded).build(fs, holes)
    p_sub, p_int = plate_psnr(sub, c.gt, holes), plate_psnr(integer, c.gt, holes)
    assert p_sub >= 45.0  # measured 51.0 dB
    assert p_sub > p_int + 5.0  # measured 40.1 dB with integer offsets


def test_composite_uses_fallback_for_other_camera():
    c = synthetic_clip("zoom", n=10)
    holes = build_holes(c.masks, margin_px=6)
    b = plate.get("median+telea")
    b.build(DictFrameSource(c.frames), holes)
    assert b.stats["reconstruction"] == "telea" and b.warnings


def test_never_revealed_pixels_are_inpainted_and_reported():
    c = synthetic_clip("static", n=2)  # figure moves 9 px: most of the hole is never revealed
    holes = build_holes(c.masks, margin_px=6)
    b = plate.get("median+telea")
    out = b.build(DictFrameSource(c.frames), holes)
    assert b.stats["inpainted_px"] > 0.5 * b.stats["hole_px"]
    assert any("never revealed" in w for w in b.warnings)
    assert all(not np.array_equal(out[i][holes[i] > 0], c.frames[i][holes[i] > 0]) for i in out)


def test_build_rejects_incomplete_holes():
    c = synthetic_clip("static", n=3)
    holes = build_holes(c.masks)
    del holes[1]
    with pytest.raises(ContractError):
        plate.get("median").build(DictFrameSource(c.frames), holes)


def test_unknown_backend_and_bad_params():
    with pytest.raises(UserInputError):
        plate.get("nope")
    with pytest.raises(UserInputError):
        plate.get("median", fallback="nope")
    with pytest.raises(UserInputError):
        plate.get("aligned_median", snap_px=0.5)
