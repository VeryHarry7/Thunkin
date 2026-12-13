import math

import numpy as np
import pytest

from thunkin.eval.metrics import frame_boundary_f, frame_iou, mask_boundary_f, mask_iou


def rect(h=40, w=60, x0=10, y0=10, x1=30, y1=30):
    m = np.zeros((h, w), np.uint8)
    m[y0:y1, x0:x1] = 255
    return m


def test_iou_identical_disjoint_and_partial():
    a = rect()
    assert frame_iou(a, a) == 1.0
    assert frame_iou(a, rect(x0=40, x1=50)) == 0.0
    # 20x20 vs 20x20 shifted by 10 px: overlap 200, union 600
    assert frame_iou(a, rect(x0=20, x1=40)) == pytest.approx(200 / 600)
    assert frame_iou(np.zeros_like(a), np.zeros_like(a)) == 1.0


def test_mask_iou_skips_empty_gt_frames_and_accepts_dicts_or_lists():
    gt = {0: rect(), 1: np.zeros((40, 60), np.uint8), 2: rect()}
    pred = {0: rect(), 1: rect(), 2: rect(x0=20, x1=40)}
    # frame 1 (empty GT) is excluded even though pred has a false positive there
    assert mask_iou(pred, gt) == pytest.approx((1.0 + 1 / 3) / 2)
    assert mask_iou(list(pred.values()), list(gt.values())) == pytest.approx((1.0 + 1 / 3) / 2)
    assert math.isnan(mask_iou([rect()], [np.zeros((40, 60), np.uint8)]))


def test_mask_iou_rejects_mismatched_inputs():
    with pytest.raises(ValueError):
        mask_iou({0: rect()}, {1: rect()})
    with pytest.raises(ValueError):
        mask_iou([rect()], [rect(), rect()])
    with pytest.raises(ValueError):
        mask_iou([rect()], [rect(h=30)])
    with pytest.raises(TypeError):
        mask_iou({0: rect()}, [rect()])


def test_boundary_f_tolerance():
    a = rect()
    assert frame_boundary_f(a, a) == 1.0
    # a 1 px shift keeps every boundary pixel within the 2 px tolerance
    assert frame_boundary_f(rect(x0=11, x1=31), a) == 1.0
    # a 6 px shift: only the horizontal edges' overlapping parts stay close
    far = frame_boundary_f(rect(x0=16, x1=36), a)
    assert 0.0 < far < 0.7
    assert frame_boundary_f(np.zeros_like(a), a) == 0.0
    assert frame_boundary_f(a, rect(x0=11, x1=31), tol_px=0) < 1.0


def test_boundary_f_thin_structure_is_sensitive():
    gt = np.zeros((40, 60), np.uint8)
    gt[5:35, 20:23] = 255  # a 3 px limb
    missing = np.zeros_like(gt)
    assert frame_boundary_f(missing, gt) == 0.0
    assert mask_boundary_f([gt], [gt]) == 1.0
    fat = np.zeros_like(gt)
    fat[5:35, 16:27] = 255  # 11 px wide: the long edges sit 4 px off
    assert frame_boundary_f(fat, gt) < 0.5
