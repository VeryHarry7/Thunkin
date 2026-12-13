"""Evaluation metrics (docs/EVALUATION.md section 3).

WP-12 owns this module; WP-03 added only the two segmentation metrics below. Every metric takes
numpy arrays and documents its formula.
"""

from collections.abc import Mapping, Sequence

import cv2
import numpy as np

from thunkin.types import Mask

MaskSeq = Mapping[int, Mask] | Sequence[Mask]


def _pairs(pred: MaskSeq, gt: MaskSeq) -> list[tuple[np.ndarray, np.ndarray]]:
    """Align two mask collections: dicts by key (must match), sequences by position."""
    if isinstance(pred, Mapping) != isinstance(gt, Mapping):
        raise TypeError("pred and gt must both be mappings or both be sequences")
    if isinstance(pred, Mapping) and isinstance(gt, Mapping):
        if set(pred) != set(gt):
            missing = sorted(set(gt) ^ set(pred))[:5]
            raise ValueError(f"pred and gt cover different frames (e.g. {missing})")
        keys = sorted(gt)
        items = [(pred[k], gt[k]) for k in keys]
    else:
        if len(pred) != len(gt):
            raise ValueError(f"pred has {len(pred)} masks, gt has {len(gt)}")
        items = list(zip(pred, gt, strict=True))
    out = []
    for p, g in items:
        p, g = np.asarray(p) > 0, np.asarray(g) > 0
        if p.shape != g.shape:
            raise ValueError(f"shape mismatch: pred {p.shape} vs gt {g.shape}")
        out.append((p, g))
    return out


def frame_iou(pred: Mask, gt: Mask) -> float:
    """|A ∩ B| / |A ∪ B| for one frame (A = pred > 0, B = gt > 0); 1.0 if both are empty."""
    a, b = np.asarray(pred) > 0, np.asarray(gt) > 0
    union = np.count_nonzero(a | b)
    return 1.0 if union == 0 else np.count_nonzero(a & b) / union


def mask_iou(pred: MaskSeq, gt: MaskSeq) -> float:
    """Mean per-frame IoU over frames whose ground-truth mask is non-empty.

    mask_iou = (1 / |T|) · Σ_{t ∈ T} |A_t ∩ B_t| / |A_t ∪ B_t|,  T = {t : |B_t| > 0},
    where A_t = pred_t > 0 and B_t = gt_t > 0. Frames with an empty GT mask are excluded (score
    false positives there separately). Returns nan if T is empty.
    """
    scores = [frame_iou(p, g) for p, g in _pairs(pred, gt) if g.any()]
    return float(np.mean(scores)) if scores else float("nan")


def _boundary(m: np.ndarray) -> np.ndarray:
    """One-pixel inner boundary: m minus its 3x3 (8-connected) erosion. Image border counts."""
    u8 = m.astype(np.uint8)
    padded = cv2.copyMakeBorder(u8, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
    eroded = cv2.erode(padded, np.ones((3, 3), np.uint8))[1:-1, 1:-1]
    return (u8 > 0) & (eroded == 0)


def _disk(radius: int) -> np.ndarray:
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1))


def frame_boundary_f(pred: Mask, gt: Mask, tol_px: int = 2) -> float:
    """Boundary F-measure for one frame (formula in `mask_boundary_f`)."""
    a, b = np.asarray(pred) > 0, np.asarray(gt) > 0
    ba, bb = _boundary(a), _boundary(b)
    na, nb = np.count_nonzero(ba), np.count_nonzero(bb)
    if na == 0 and nb == 0:
        return 1.0
    if na == 0 or nb == 0:
        return 0.0
    disk = _disk(tol_px)
    near_b = cv2.dilate(bb.astype(np.uint8), disk) > 0
    near_a = cv2.dilate(ba.astype(np.uint8), disk) > 0
    precision = np.count_nonzero(ba & near_b) / na
    recall = np.count_nonzero(bb & near_a) / nb
    if precision + recall == 0:
        return 0.0
    return 2 * precision * recall / (precision + recall)


def mask_boundary_f(pred: MaskSeq, gt: MaskSeq, tol_px: int = 2) -> float:
    """Mean boundary F-measure at `tol_px` tolerance over frames with a non-empty GT mask.

    Per frame: ∂X = X \\ erode(X, 3x3) is the one-pixel inner boundary, D_r is a disk of
    radius r = tol_px.
        P = |∂A ∩ dilate(∂B, D_r)| / |∂A|      (predicted boundary near a true boundary)
        R = |∂B ∩ dilate(∂A, D_r)| / |∂B|      (true boundary near a predicted boundary)
        F = 2PR / (P + R)                      (0 if P + R = 0 or A is empty)
    mask_boundary_f = mean of F over T = {t : |B_t| > 0}. Returns nan if T is empty.
    """
    scores = [frame_boundary_f(p, g, tol_px) for p, g in _pairs(pred, gt) if g.any()]
    return float(np.mean(scores)) if scores else float("nan")
