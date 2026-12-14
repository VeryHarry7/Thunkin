import pytest

from thunkin.eval.metrics import shot_boundary_f1


def test_perfect_and_empty():
    assert shot_boundary_f1([48], [48]) == 1.0
    assert shot_boundary_f1([], []) == 1.0
    assert shot_boundary_f1([5], []) == 0.0
    assert shot_boundary_f1([], [5]) == 0.0


def test_tolerance_is_plus_minus_one():
    assert shot_boundary_f1([49], [48]) == 1.0
    assert shot_boundary_f1([47], [48]) == 1.0
    assert shot_boundary_f1([50], [48]) == 0.0
    assert shot_boundary_f1([50], [48], tolerance=2) == 1.0


def test_known_f1_value():
    # expected {10, 50, 90}; detected {10, 51, 70}: TP=2, FP=1, FN=1 -> P=R=2/3 -> F1=2/3
    assert shot_boundary_f1([10, 51, 70], [10, 50, 90]) == pytest.approx(2 / 3)
    # one spurious extra cut: P=1/2, R=1 -> F1=2/3
    assert shot_boundary_f1([10, 30], [10]) == pytest.approx(2 / 3)


def test_one_to_one_matching():
    # two detections near one expected cut count once
    assert shot_boundary_f1([10, 11], [10]) == pytest.approx(2 / 3)


# ---- WP-12 metrics: every case below is computable by hand ---------------------------------
import numpy as np  # noqa: E402

from thunkin.eval import metrics as M  # noqa: E402


def _m(rows: list[str]) -> np.ndarray:
    return np.array([[255 if c == "#" else 0 for c in r] for r in rows], np.uint8)


def test_mask_iou_known():
    a = _m(["####", "####", "....", "...."])  # 8 px
    b = _m(["....", "####", "####", "...."])  # 8 px, overlap 4, union 12
    assert M.mask_iou({0: a}, {0: b}) == pytest.approx(4 / 12)
    assert M.mask_iou({0: a}, {0: a}) == 1.0
    assert M.mask_iou({0: np.zeros((4, 4), np.uint8)}, {0: a}) == 0.0


def test_mask_iou_skips_empty_gt_and_averages_frames():
    a = _m(["####", "####", "....", "...."])
    b = _m(["....", "####", "####", "...."])
    z = np.zeros((4, 4), np.uint8)
    # frame 1 has empty GT: prediction there is ignored; mean of 1/3 and 1.0
    got = M.mask_iou({0: a, 1: a, 2: a}, {0: b, 1: z, 2: a})
    assert got == pytest.approx((1 / 3 + 1.0) / 2)


def test_mask_iou_raises_when_nothing_to_score_or_frame_missing():
    z = np.zeros((4, 4), np.uint8)
    with pytest.raises(ValueError):
        M.mask_iou({0: z}, {0: z})
    with pytest.raises(ValueError):
        M.mask_iou({}, {0: _m(["#...", "....", "....", "...."])})


def test_mask_boundary_ring():
    sq = np.zeros((9, 9), np.uint8)
    sq[2:7, 2:7] = 255  # 5x5 filled square -> boundary is the 16-pixel ring
    assert int(M.mask_boundary(sq).sum()) == 16
    assert not M.mask_boundary(sq)[4, 4]
    # a full-frame mask has no boundary (border does not count)
    assert int(M.mask_boundary(np.full((5, 5), 255, np.uint8)).sum()) == 0


def test_mask_boundary_f_perfect_and_shift_within_tolerance():
    sq = np.zeros((20, 20), np.uint8)
    sq[5:12, 5:12] = 255
    assert M.mask_boundary_f({0: sq}, {0: sq}) == 1.0
    shifted = np.zeros_like(sq)
    shifted[5:12, 7:14] = 255  # 2 px right: every boundary pixel has a GT boundary pixel within 2
    assert M.mask_boundary_f({0: shifted}, {0: sq}) == 1.0


def test_mask_boundary_f_hand_case():
    # GT: 1-px-thick horizontal line (a 1xN mask is all boundary): 10 boundary pixels at row 5.
    gt = np.zeros((11, 10), np.uint8)
    gt[5, :] = 255
    # Prediction: same line, but 4 px of it displaced 3 rows (outside the 2 px tolerance).
    pred = gt.copy()
    pred[5, :4] = 0
    pred[8, :4] = 255
    # Precision: the 6 pixels still on row 5 match; the 4 on row 8 are 3 px from B_G -> P = 0.6.
    # Recall: GT pixels (5, 3) and (5, 2) are 1 and 2 px from the pred pixel (5, 4), so match;
    # (5, 1) and (5, 0) are 3 and 4 px from it and 3 px from row 8 -> no. R = 8/10 = 0.8.
    # F = 2 * 0.6 * 0.8 / 1.4 = 24/35.
    assert M.mask_boundary_f({0: pred}, {0: gt}) == pytest.approx(24 / 35)
    # 2 rows away is inside the tolerance
    near = gt.copy()
    near[5, :4] = 0
    near[7, :4] = 255
    assert M.mask_boundary_f({0: near}, {0: gt}) == pytest.approx(1.0)
    # tolerance 1: P = 6/10 (row-7 pixels are 2 px away); R = 7/10 ((5, 3) is 1 px from (5, 4))
    assert M.mask_boundary_f({0: near}, {0: gt}, tolerance_px=1) == pytest.approx(
        2 * 0.6 * 0.7 / 1.3
    )


def test_mask_boundary_f_empty_prediction_and_empty_gt():
    sq = np.zeros((9, 9), np.uint8)
    sq[2:7, 2:7] = 255
    z = np.zeros_like(sq)
    assert M.mask_boundary_f({0: z}, {0: sq}) == 0.0
    with pytest.raises(ValueError):
        M.mask_boundary_f({0: sq}, {0: z})


def _rgb(v: int, h: int = 4, w: int = 4) -> np.ndarray:
    return np.full((h, w, 3), v, np.uint8)


def test_plate_psnr_known_value_and_only_inside_hole():
    hole = np.zeros((4, 4), np.uint8)
    hole[:2, :] = 255  # 8 pixels
    gt = _rgb(100)
    plate = gt.copy()
    plate[:2, :] += 10  # error of 10 inside the hole -> MSE 100
    plate[3, :] += 200  # large error outside the hole must not count
    assert M.plate_psnr({0: plate}, {0: gt}, {0: hole}) == pytest.approx(
        10 * np.log10(255**2 / 100)
    )
    assert M.plate_psnr({0: gt}, {0: gt}, {0: hole}) == M.PSNR_CAP_DB


def test_plate_psnr_averages_frames_and_skips_empty_holes():
    full = np.full((4, 4), 255, np.uint8)
    gt = _rgb(0)
    p1, p2 = _rgb(16), _rgb(0)  # MSE 256 -> 10 log10(255^2/256); MSE 0 -> cap
    got = M.plate_psnr(
        {0: p1, 1: p2, 2: p1}, {0: gt, 1: gt, 2: gt}, {0: full, 1: full, 2: np.zeros((4, 4))}
    )
    assert got == pytest.approx((10 * np.log10(255**2 / 256) + M.PSNR_CAP_DB) / 2)


def test_plate_temporal_flicker_subtracts_gt_change():
    hole = {t: np.full((2, 2), 255, np.uint8) for t in range(3)}
    gt = {0: _rgb(10, 2, 2), 1: _rgb(14, 2, 2), 2: _rgb(18, 2, 2)}  # GT moves 4 per frame
    still = {t: _rgb(50, 2, 2) for t in range(3)}  # plate does not move: diff 0 - 4
    assert M.plate_temporal_flicker(still, gt, hole) == pytest.approx(-4.0)
    assert M.plate_temporal_flicker(gt, gt, hole) == 0.0
    flick = {0: _rgb(10, 2, 2), 1: _rgb(17, 2, 2), 2: _rgb(18, 2, 2)}  # diffs 7 and 1 vs GT 4, 4
    assert M.plate_temporal_flicker(flick, gt, hole) == pytest.approx(((7 - 4) + (1 - 4)) / 2)


def test_plate_temporal_flicker_uses_hole_overlap_only():
    h0 = np.zeros((2, 4), np.uint8)
    h0[:, :2] = 255
    h1 = np.zeros((2, 4), np.uint8)
    h1[:, 1:3] = 255  # overlap = column 1 only
    plate0, plate1 = _rgb(0, 2, 4), _rgb(0, 2, 4)
    plate1[:, 1] = 8
    plate1[:, 3] = 100  # outside the overlap, ignored
    gt = {0: _rgb(0, 2, 4), 1: _rgb(0, 2, 4)}
    assert M.plate_temporal_flicker({0: plate0, 1: plate1}, gt, {0: h0, 1: h1}) == 8.0


def test_scale_accuracy_hand_case():
    src = np.zeros((20, 10), np.uint8)
    src[4:14, 2:5] = 255  # height 10
    out = np.zeros((20, 10), np.uint8)
    out[2:16, 2:5] = 255  # height 14 -> ratio 1.4
    assert M.mask_bbox_height(src) == 10 and M.mask_bbox_height(out) == 14
    assert M.scale_accuracy({0: src}, {0: out}, 1.4) == pytest.approx(0.0)
    assert M.scale_accuracy({0: src}, {0: out}, 1.0) == pytest.approx(0.4)
    assert M.scale_accuracy({0: src}, {0: out}, 2.0) == pytest.approx(0.3)
    # a frame where the output is empty is skipped, not counted as zero
    assert M.scale_accuracy(
        {0: src, 1: src}, {0: out, 1: np.zeros_like(out)}, 1.4
    ) == pytest.approx(0.0)
    with pytest.raises(ValueError):
        M.scale_accuracy({0: src}, {}, 1.4)


def test_anchor_jitter_hand_case():
    # anchor deltas [1, 2, 0], GT deltas [1, 1, 1] -> errors [0, 1, -1]: mean 0, std sqrt(2/3)
    assert M.anchor_jitter([0, 1, 3, 3], [0, 1, 2, 3]) == pytest.approx(np.sqrt(2 / 3))
    assert M.anchor_jitter([5, 6, 7], [0, 1, 2]) == 0.0  # constant offset is not jitter
    # a NaN invalidates both pairs that touch it; only the pair (3 -> 4) remains: error 0
    assert M.anchor_jitter([0, np.nan, 2, 3], [0, 1, 2, 3]) == 0.0
    with pytest.raises(M.NoData):  # a NoData is a ValueError the runner reports as n/a
        M.anchor_jitter([0, np.nan], [0, 1])
    assert issubclass(M.NoData, ValueError)


def test_ground_contact_error_hand_case():
    got = M.ground_contact_error(
        [100.0, 103.0, 90.0, np.nan], [100.0, 100.0, 100.0, 100.0], [True, True, False, True]
    )
    assert got == pytest.approx((0 + 3) / 2)  # airborne frame and NaN frame excluded
    with pytest.raises(ValueError):
        M.ground_contact_error([1.0], [1.0], [False])


def test_untouched_identity_hand_case():
    src = _rgb(10)
    out = src.copy()
    out[0, 0] = 99  # differs inside the region
    out[3, 3] = 99  # differs outside the region
    region = np.zeros((4, 4), np.uint8)
    region[0, 0] = 255
    # 15 pixels outside the region, one of them differs
    assert M.untouched_identity({0: out}, {0: src}, {0: region}) == pytest.approx(14 / 15)
    assert M.untouched_identity({0: src}, {0: src}, {0: region}) == 1.0
    # one differing channel is enough to count as different
    one = src.copy()
    one[2, 2, 1] += 1
    assert M.untouched_identity({0: one}, {0: src}, {0: region}) == pytest.approx(14 / 15)
    # whole frame inside the region: nothing to compare
    assert M.untouched_identity({0: out}, {0: src}, {0: np.full((4, 4), 255)}) == 1.0


def test_occluder_integrity_hand_case():
    occ = np.zeros((4, 4), np.uint8)
    occ[:, :2] = 255  # 8 pixels
    src = _rgb(10)
    out = src.copy()
    out[0, 0] = 20  # one occluder pixel changed (a layer drawn over it)
    out[0, 3] = 20  # change outside the occluder does not matter here
    assert M.occluder_integrity({0: out}, {0: src}, {0: occ}) == pytest.approx(7 / 8)
    assert M.occluder_integrity({0: src}, {0: src}, {0: occ}) == 1.0
    assert M.occluder_integrity({0: out}, {0: src}, {0: occ}, tolerance=10) == 1.0
    with pytest.raises(ValueError):
        M.occluder_integrity({0: src}, {0: src}, {0: np.zeros((4, 4))})


def test_track_error_only_gt_visible_points():
    gt = {"0": {"a": [10.0, 10.0, 1.0], "b": [0.0, 0.0, 0.0]}, "1": {"a": [20.0, 10.0, 1.0]}}
    tr = {
        "0": {"a": [13.0, 14.0, 1.0], "b": [500.0, 500.0, 1.0]},  # error 5; b is not visible
        "1": {"a": [20.0, 10.0, 0.9]},  # error 0
    }
    assert M.track_error(tr, gt) == pytest.approx(2.5)
    del tr["1"]
    with pytest.raises(ValueError):
        M.track_error(tr, gt)


def test_warp_target_error_hand_case():
    targets = {"0": {"a": [0.0, 0.0], "b": [10.0, 10.0]}}
    warped = {"0": {"a": [3.0, 4.0], "b": [10.0, 10.0]}}
    assert M.warp_target_error(warped, targets) == pytest.approx(2.5)
    with pytest.raises(ValueError):
        M.warp_target_error({"0": {"a": [0, 0]}}, targets)


def test_wall_time_s(tmp_path):
    assert M.wall_time_s({"timings_s": {"total_s": 1.5}}) == 1.5
    path = tmp_path / "plate.json"
    path.write_text('{"stage": "plate", "timings_s": {"total_s": 12.25}}')
    assert M.wall_time_s(path) == 12.25
    with pytest.raises(ValueError):
        M.wall_time_s({"stage": "x"})


def test_plate_outside_hole_residual_hand_case():
    hole = np.zeros((9, 9), np.uint8)
    hole[4, 4] = (
        255  # a single-pixel hole; band_px=1 gives the 4-neighbour ring (elliptical 3x3 = plus)
    )
    gt = np.full((9, 9, 3), 100, np.uint8)
    plate = gt.copy()
    plate[4, 4] = 0  # inside the hole: ignored
    plate[0, 0] = 0  # far outside the band: ignored
    plate[3, 4] = (110, 100, 100)  # band pixel, mean abs RGB diff 10/3
    plate[4, 5] = (100, 100, 130)  # band pixel, 30/3 = 10
    # band = {(3,4), (5,4), (4,3), (4,5)}: sum of per-pixel diffs = 10/3 + 10 over 4 pixels
    got = M.plate_outside_hole_residual({0: plate}, {0: gt}, {0: hole}, band_px=1)
    assert got == pytest.approx((10 / 3 + 10) / 4)
    # frames with an empty hole are skipped; the mean is over the other frames
    empty = np.zeros_like(hole)
    two = M.plate_outside_hole_residual(
        {0: plate, 1: gt}, {0: gt, 1: gt}, {0: hole, 1: hole}, band_px=1
    )
    assert two == pytest.approx((10 / 3 + 10) / 8)
    assert (
        M.plate_outside_hole_residual(
            {0: plate, 1: gt}, {0: gt, 1: gt}, {0: hole, 1: empty}, band_px=1
        )
        == got
    )
    with pytest.raises(M.NoData):
        M.plate_outside_hole_residual({1: gt}, {1: gt}, {1: empty})
    with pytest.raises(M.NoData):  # a hole covering the frame has no band
        M.plate_outside_hole_residual({0: gt}, {0: gt}, {0: np.full((9, 9), 255, np.uint8)})


def test_occluder_spill_hand_case():
    gt = np.zeros((10, 10), np.uint8)
    gt[4:6, 4:6] = 255  # 2x2; dilated by 1 px (elliptical, plus-shaped) adds the 8 edge neighbours
    pred = gt.copy()
    pred[4, 3] = 255  # edge neighbour: inside the dilation, not spill
    pred[0, 0] = 255  # spill
    pred[9, 9] = 255  # spill
    assert M.occluder_spill({0: pred}, {0: gt}, dilate_px=1) == pytest.approx(2 / 100)
    assert M.occluder_spill({0: pred}, {0: gt}, dilate_px=0) == pytest.approx(3 / 100)
    # mean over GT frames: the second frame is perfect; an empty GT frame counts every pixel
    assert M.occluder_spill({0: pred, 1: gt}, {0: gt, 1: gt}, dilate_px=1) == pytest.approx(1 / 100)
    assert M.occluder_spill({0: pred}, {0: np.zeros_like(gt)}) == pytest.approx(
        7 / 100
    )  # 4 + 3 predicted pixels
    assert M.occluder_spill({0: gt}, {0: gt}) == 0.0
    with pytest.raises(ValueError):
        M.occluder_spill({}, {0: gt})
    with pytest.raises(M.NoData):
        M.occluder_spill({0: gt}, {})


def test_shadow_iou_hand_case():
    g = np.zeros((10, 10), np.uint8)
    g[2:4, 2:6] = 255  # 8 px
    p = np.zeros_like(g)
    p[2:4, 4:8] = 255  # 8 px, 4 shared -> IoU 4/12
    empty = np.zeros_like(g)
    assert M.shadow_iou({0: g}, {0: g}) == 1.0
    assert M.shadow_iou({0: p}, {0: g}) == pytest.approx(4 / 12)
    # both empty: skipped; a shadow where GT has none: 0 for that frame
    assert M.shadow_iou({0: g, 1: empty}, {0: g, 1: empty}) == 1.0
    assert M.shadow_iou({0: g, 1: p}, {0: g, 1: empty}) == pytest.approx(0.5)
    assert M.shadow_iou({0: empty}, {0: g}) == 0.0
    with pytest.raises(M.NoData):
        M.shadow_iou({0: empty}, {0: empty})
    with pytest.raises(ValueError, match="missing frame"):
        M.shadow_iou({}, {0: g})
