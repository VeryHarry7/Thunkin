"""Evaluation metrics (see docs/EVALUATION.md section 3). WP-12 owns this module."""

import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

import cv2
import numpy as np

from thunkin.eval.regions import dilate


def shot_boundary_f1(
    detected: Iterable[int], expected: Iterable[int], *, tolerance: int = 1
) -> float:
    """F1 of detected vs ground-truth cut frames, matched one-to-one within `tolerance` frames.

    A cut is the index of the first frame of the new shot. Detected cut `d` matches expected cut
    `e` if `|d - e| <= tolerance`; each cut matches at most once (greedy in sorted order, which is
    optimal for points on a line). With TP matched pairs, FP = |detected| - TP and
    FN = |expected| - TP:

        precision = TP / (TP + FP),  recall = TP / (TP + FN),  F1 = 2PR / (P + R)

    Equivalent to F1 = 2 TP / (|detected| + |expected|). If both sets are empty the result is 1.0
    (a single-shot clip with no cuts detected is perfect); if exactly one is empty it is 0.0.
    """
    det = sorted(set(int(x) for x in detected))
    exp = sorted(set(int(x) for x in expected))
    if not det and not exp:
        return 1.0
    i = j = tp = 0
    while i < len(det) and j < len(exp):
        if abs(det[i] - exp[j]) <= tolerance:
            tp += 1
            i += 1
            j += 1
        elif det[i] < exp[j]:
            i += 1
        else:
            j += 1
    return 2.0 * tp / (len(det) + len(exp))


# ---------------------------------------------------------------------------------------------
# Metrics added by WP-12. Conventions shared by all of them:
#   * Frame-wise inputs are `dict[int, array]` keyed by the global frame index. The ground-truth
#     (or reference) dict decides which frames are evaluated; a frame the metric needs that the
#     other input lacks raises ValueError instead of silently counting as zero.
#   * Masks are any array whose non-zero pixels are "set" (0/255 contract masks, bool).
#   * A metric with nothing to evaluate (e.g. all GT masks empty) raises ValueError; the runner
#     reports that as an error, never as a perfect score.
# ---------------------------------------------------------------------------------------------


class NoData(ValueError):
    """Nothing to evaluate (e.g. every GT mask is empty); the runner reports "not applicable"."""


PSNR_CAP_DB = 100.0
"""PSNR reported for a region that is bit-identical (MSE 0 would be infinite)."""


def _need(src: Mapping[int, object], key: int, what: str) -> object:
    if key not in src:
        raise ValueError(f"{what}: missing frame {key}")
    return src[key]


def mask_bbox_height(mask: np.ndarray) -> int:
    """Height in pixels of the bounding box of the set pixels: `y_max - y_min + 1`; 0 if empty."""
    rows = np.flatnonzero((mask > 0).any(axis=1))
    return 0 if len(rows) == 0 else int(rows[-1] - rows[0] + 1)


def mask_lowest_row(mask: np.ndarray) -> float:
    """Index of the lowest set row (`y_max`), or NaN for an empty mask."""
    rows = np.flatnonzero((mask > 0).any(axis=1))
    return float("nan") if len(rows) == 0 else float(rows[-1])


def mask_iou(pred: Mapping[int, np.ndarray], gt: Mapping[int, np.ndarray]) -> float:
    """Mean intersection-over-union over frames whose ground-truth mask is non-empty.

        IoU_t = |P_t AND G_t| / |P_t OR G_t|,    mask_iou = mean over {t : G_t non-empty} of IoU_t

    Frames with an empty GT mask (character fully occluded or absent) are skipped, so a spurious
    prediction on such a frame is not penalised here. `pred` must contain every evaluated frame.
    """
    scores = []
    for t, g in gt.items():
        g = g > 0
        if not g.any():
            continue
        p = np.asarray(_need(pred, t, "mask_iou prediction")) > 0
        scores.append(np.count_nonzero(p & g) / np.count_nonzero(p | g))
    if not scores:
        raise NoData("mask_iou: every ground-truth mask is empty")
    return float(np.mean(scores))


def shadow_iou(pred: Mapping[int, np.ndarray], gt: Mapping[int, np.ndarray]) -> float:
    """Mean IoU of the shadow mask over frames where the prediction or the GT is non-empty.

        IoU_t = |P_t AND G_t| / |P_t OR G_t|,    shadow_iou = mean over {t : P_t OR G_t non-empty}

    Unlike `mask_iou`, a frame with an empty GT shadow but a predicted one scores 0, so a shadow
    invented where there is none (or kept after the real one is gone) is penalised; frames where
    both are empty are skipped. The GT dict decides which frames are evaluated; `pred` must hold
    each of them. Raises NoData when every frame is empty in both.
    """
    scores = []
    for t, g in gt.items():
        g = np.asarray(g) > 0
        p = np.asarray(_need(pred, t, "shadow_iou prediction")) > 0
        union = np.count_nonzero(p | g)
        if union:
            scores.append(np.count_nonzero(p & g) / union)
    if not scores:
        raise NoData("shadow_iou: the predicted and GT shadows are empty on every frame")
    return float(np.mean(scores))


def mask_boundary(mask: np.ndarray) -> np.ndarray:
    """One-pixel inner boundary: set pixels with at least one unset 8-neighbour.

    `B = M AND NOT erode(M, 3x3 square)`; the image border is not a boundary (pixels outside the
    frame count as set), so a mask touching the frame edge has no boundary along that edge.
    """
    m = (mask > 0).astype(np.uint8)
    eroded = cv2.erode(m, np.ones((3, 3), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=1)
    return (m > 0) & (eroded == 0)


def _within(a: np.ndarray, b: np.ndarray, tol: float) -> float:
    """Fraction of set pixels of `a` within Euclidean distance `tol` of a set pixel of `b`."""
    dist = cv2.distanceTransform((~b).astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    return float(np.count_nonzero(dist[a] <= tol + 1e-6) / np.count_nonzero(a))


def mask_boundary_f(
    pred: Mapping[int, np.ndarray], gt: Mapping[int, np.ndarray], *, tolerance_px: float = 2.0
) -> float:
    """Mean boundary F-measure at `tolerance_px` over frames with a non-empty GT mask.

    With boundaries B_P, B_G from `mask_boundary` and d(x, B) the Euclidean distance to the
    nearest boundary pixel:

        precision = |{x in B_P : d(x, B_G) <= tol}| / |B_P|
        recall    = |{x in B_G : d(x, B_P) <= tol}| / |B_G|
        F_t       = 2 P R / (P + R)            (0 if P + R = 0, or if B_P is empty)

    `mask_boundary_f` is the mean of F_t over frames whose GT mask is non-empty. A GT mask that
    fills the whole frame has no boundary and would give an empty B_G; such a frame scores 1.0 if
    the prediction also has no boundary, else 0.0.
    """
    scores = []
    for t, g in gt.items():
        if not (g > 0).any():
            continue
        p = np.asarray(_need(pred, t, "mask_boundary_f prediction"))
        bp, bg = mask_boundary(p), mask_boundary(g)
        if not bg.any() or not bp.any():
            scores.append(1.0 if not bg.any() and not bp.any() else 0.0)
            continue
        prec, rec = _within(bp, bg, tolerance_px), _within(bg, bp, tolerance_px)
        scores.append(0.0 if prec + rec == 0 else 2 * prec * rec / (prec + rec))
    if not scores:
        raise NoData("mask_boundary_f: every ground-truth mask is empty")
    return float(np.mean(scores))


def plate_psnr(
    plate: Mapping[int, np.ndarray],
    gt_background: Mapping[int, np.ndarray],
    hole: Mapping[int, np.ndarray],
) -> float:
    """Mean per-frame PSNR in dB between plate and GT background, inside the hole only.

        MSE_t  = mean over hole pixels and RGB channels of (plate_t - gt_t)^2
        PSNR_t = 10 log10(255^2 / MSE_t), capped at `PSNR_CAP_DB` (100 dB) when MSE_t = 0
        plate_psnr = mean over frames with a non-empty hole of PSNR_t

    `hole` is the dilated hole (the plate stage's recorded one, see `runner.load_holes`).
    """
    scores = []
    for t, h in hole.items():
        h = h > 0
        if not h.any():
            continue
        p = np.asarray(_need(plate, t, "plate_psnr plate"), dtype=np.float64)[h]
        g = np.asarray(_need(gt_background, t, "plate_psnr gt background"), dtype=np.float64)[h]
        mse = float(np.mean((p - g) ** 2))
        scores.append(PSNR_CAP_DB if mse == 0 else min(PSNR_CAP_DB, 10 * np.log10(255.0**2 / mse)))
    if not scores:
        raise NoData("plate_psnr: the hole is empty in every frame")
    return float(np.mean(scores))


def plate_outside_hole_residual(
    plate: Mapping[int, np.ndarray],
    gt_background: Mapping[int, np.ndarray],
    hole: Mapping[int, np.ndarray],
    *,
    band_px: int = 4,
) -> float:
    """Mean absolute plate error in a band just outside the hole (catches ghost outlines).

    With H_t the recorded hole and B_t = dilate(H_t, band_px) AND NOT H_t the ring of pixels at
    most `band_px` away from it (elliptical dilation, as `regions.dilate`):

        R_t = mean over B_t and RGB channels of |plate_t - gt_t|     (0-255 scale)
        plate_outside_hole_residual = mean over frames with non-empty H_t and B_t of R_t

    `plate_psnr` and `plate_temporal_flicker` look only inside the hole, so character pixels
    (anti-aliased outline) left in the plate by a too-small margin score perfectly there; they
    lie in this band. A faithful plate is the source outside the hole, so it scores about 0.
    """
    scores = []
    for t, h in hole.items():
        h = h > 0
        if not h.any():
            continue
        band = dilate(h, band_px) & ~h
        if not band.any():
            continue
        p = np.asarray(_need(plate, t, "plate_outside_hole_residual plate"), dtype=np.float64)
        g = np.asarray(_need(gt_background, t, "plate_outside_hole_residual gt"), dtype=np.float64)
        scores.append(float(np.mean(np.abs(p[band] - g[band]))))
    if not scores:
        raise NoData("plate_outside_hole_residual: no frame has a band outside a non-empty hole")
    return float(np.mean(scores))


def plate_temporal_flicker(
    plate: Mapping[int, np.ndarray],
    gt_background: Mapping[int, np.ndarray],
    hole: Mapping[int, np.ndarray],
) -> float:
    """Plate flicker inside the hole in excess of the true background's own change.

    For each pair of consecutive frames (t-1, t), let S = hole_{t-1} AND hole_t (pixels inside
    the hole in both frames) and

        D_X(t) = mean over S and RGB channels of |X_t - X_{t-1}|

        plate_temporal_flicker = mean over pairs with non-empty S of ( D_plate(t) - D_gt(t) )

    A plate that tracks the true background (static or panning) scores about 0; a plate that
    shimmers scores positive, in grey levels (0-255).
    """
    diffs = []
    for t in sorted(hole):
        if t - 1 not in hole:
            continue
        s = (hole[t] > 0) & (hole[t - 1] > 0)
        if not s.any():
            continue

        def d(src: Mapping[int, np.ndarray], what: str, t: int = t, s: np.ndarray = s) -> float:
            a = np.asarray(_need(src, t, what), dtype=np.float64)[s]
            b = np.asarray(_need(src, t - 1, what), dtype=np.float64)[s]
            return float(np.mean(np.abs(a - b)))

        diffs.append(d(plate, "plate_temporal_flicker plate") - d(gt_background, "gt background"))
    if not diffs:
        raise NoData("plate_temporal_flicker: no consecutive frames share a hole")
    return float(np.mean(diffs))


def scale_accuracy(
    source: Mapping[int, np.ndarray], output: Mapping[int, np.ndarray], factor: float
) -> float:
    """Relative error of the measured bounding-box height ratio against the requested factor.

        r_t = height(output_t) / height(source_t)     (`mask_bbox_height`, rows y_min..y_max)
        scale_accuracy = mean over frames with both masks non-empty of |r_t - f| / f

    `source` is the original character mask (GT), `output` the transformed layer's hard mask
    (alpha > 127). Layers clipped by the frame edge shrink r_t; that error is real and is counted.
    """
    if factor <= 0:
        raise ValueError("scale_accuracy: factor must be positive")
    errs = []
    for t, s in source.items():
        hs = mask_bbox_height(s)
        o = output.get(t)
        ho = 0 if o is None else mask_bbox_height(o)
        if hs and ho:
            errs.append(abs(ho / hs - factor) / factor)
    if not errs:
        raise NoData("scale_accuracy: no frame has both a source and an output mask")
    return float(np.mean(errs))


def anchor_jitter(anchor: Sequence[float], gt_anchor: Sequence[float]) -> float:
    """Std (px) of the frame-to-frame anchor movement error.

        e_t = (a_t - a_{t-1}) - (g_t - g_{t-1}),   anchor_jitter = std over t of e_t  (ddof = 0)

    One coordinate at a time (the runner uses the anchor row y). Entries that are NaN in either
    sequence invalidate the pairs they touch. A constant offset between `anchor` and `gt_anchor`
    does not matter, only whether they move together.
    """
    a = np.asarray(anchor, dtype=np.float64)
    g = np.asarray(gt_anchor, dtype=np.float64)
    if a.shape != g.shape or a.ndim != 1:
        raise ValueError("anchor_jitter: sequences must be 1-D and the same length")
    e = np.diff(a) - np.diff(g)
    e = e[np.isfinite(e)]
    if len(e) == 0:
        raise NoData("anchor_jitter: no consecutive valid frames")
    return float(np.std(e))


def ground_contact_error(
    bottom_y: Sequence[float], gt_y: Sequence[float], grounded: Sequence[bool]
) -> float:
    """Mean |transformed bottom row - GT anchor row| in px over grounded frames.

        ground_contact_error = mean over {t : grounded_t and bottom_t finite} of |bottom_t - gt_t|

    `bottom_y` is the lowest row of the transformed layer's hard mask (NaN when empty).
    """
    b = np.asarray(bottom_y, dtype=np.float64)
    g = np.asarray(gt_y, dtype=np.float64)
    ok = np.asarray(grounded, dtype=bool) & np.isfinite(b)
    if not ok.any():
        raise NoData("ground_contact_error: no grounded frame with a visible output")
    return float(np.mean(np.abs(b[ok] - g[ok])))


def untouched_identity(
    output: Mapping[int, np.ndarray],
    source: Mapping[int, np.ndarray],
    region: Mapping[int, np.ndarray],
) -> float:
    """Fraction of pixels outside the composite region that are bit-identical to the source.

        outside_t = NOT region_t,   same_t = all RGB channels equal
        untouched_identity = sum_t |outside_t AND same_t| / sum_t |outside_t|   (pooled)

    1.0 when no pixel outside the region differs. `region` comes from `regions.composite_region`.
    """
    same = total = 0
    for t, r in region.items():
        out = ~(r > 0)
        o = np.asarray(_need(output, t, "untouched_identity output"))
        s = np.asarray(_need(source, t, "untouched_identity source"))
        if o.shape != s.shape:
            raise ValueError(f"untouched_identity: frame {t} shape {o.shape} != {s.shape}")
        eq = (o == s).all(axis=-1)
        same += int(np.count_nonzero(eq & out))
        total += int(np.count_nonzero(out))
    if total == 0:
        return 1.0
    return same / total


def occluder_integrity(
    output: Mapping[int, np.ndarray],
    source: Mapping[int, np.ndarray],
    occluder: Mapping[int, np.ndarray],
    *,
    tolerance: int = 0,
) -> float:
    """IoU of the occluder pixels in the output against the source, mean over frames.

    With M_t the GT occluder mask and K_t the set of pixels where the output frame equals the
    source frame (every channel within `tolerance` grey levels), the occluder pixels present in
    the output are O_t = M_t AND K_t and those in the source are M_t, so

        IoU_t = |O_t AND M_t| / |O_t OR M_t| = |M_t AND K_t| / |M_t|
        occluder_integrity = mean over frames with a non-empty M_t of IoU_t
    """
    scores = []
    for t, m in occluder.items():
        m = m > 0
        if not m.any():
            continue
        o = np.asarray(_need(output, t, "occluder_integrity output")).astype(np.int16)
        s = np.asarray(_need(source, t, "occluder_integrity source")).astype(np.int16)
        k = (np.abs(o - s) <= tolerance).all(axis=-1)
        scores.append(np.count_nonzero(m & k) / np.count_nonzero(m))
    if not scores:
        raise NoData("occluder_integrity: the occluder mask is empty in every frame")
    return float(np.mean(scores))


def _xyz(point: Sequence[float]) -> tuple[float, float, float]:
    return float(point[0]), float(point[1]), float(point[2]) if len(point) > 2 else 1.0


def track_error(tracked: Mapping, gt: Mapping) -> float:
    """Mean Euclidean pixel error of tracked control points against GT, where GT is visible.

        track_error = mean over {(t, name) : gt[t][name].confidence == 1.0}
                      of || (x, y)_tracked - (x, y)_gt ||

    Both arguments follow `control_points.json` `tracked`: `{frame: {name: [x, y, confidence]}}`
    (frame keys may be int or str). A GT-visible point the tracker did not output raises.
    """
    tr = {int(k): v for k, v in tracked.items()}
    errs = []
    for k, pts in gt.items():
        for name, p in pts.items():
            x, y, c = _xyz(p)
            if c < 1.0:
                continue
            q = tr.get(int(k), {}).get(name)
            if q is None:
                raise ValueError(f"track_error: no tracked point for frame {k}, {name}")
            errs.append(float(np.hypot(q[0] - x, q[1] - y)))
    if not errs:
        raise NoData("track_error: no GT-visible control point")
    return float(np.mean(errs))


def warp_target_error(warped: Mapping, targets: Mapping) -> float:
    """Mean distance in px between warped control points and their slider-derived targets.

        warp_target_error = mean over all (t, name) in `targets` of || warped[t][name] - target ||

    Both are `{frame: {name: [x, y, ...]}}`. A target with no warped point raises.
    """
    wp = {int(k): v for k, v in warped.items()}
    errs = []
    for k, pts in targets.items():
        for name, p in pts.items():
            q = wp.get(int(k), {}).get(name)
            if q is None:
                raise ValueError(f"warp_target_error: no warped point for frame {k}, {name}")
            errs.append(float(np.hypot(q[0] - p[0], q[1] - p[1])))
    if not errs:
        raise NoData("warp_target_error: no targets")
    return float(np.mean(errs))


def wall_time_s(log: str | Path | Mapping) -> float:
    """Total wall time in seconds of a stage, from `logs/<stage>.json` (`timings_s.total_s`)."""
    doc = log if isinstance(log, Mapping) else json.loads(Path(log).read_text("utf-8"))
    try:
        return float(doc["timings_s"]["total_s"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("wall_time_s: log has no timings_s.total_s") from exc


def occluder_spill(
    pred_occluder_masks: Mapping[int, np.ndarray],
    gt_occluder_masks: Mapping[int, np.ndarray],
    *,
    dilate_px: int = 3,
) -> float:
    """Predicted-occluder area outside the GT occluder, as a frame fraction, mean over frames.

    With P_t the predicted and G_t the GT occluder mask and D_t = dilate(G_t, dilate_px)
    (elliptical, as `regions.dilate`; an empty G_t stays empty):

        S_t = |P_t AND NOT D_t| / (H * W)
        occluder_spill = mean over the frames of `gt_occluder_masks` of S_t

    `occluder_integrity` scores only pixels inside the GT occluder, so a predicted occluder that
    spreads onto the background (and is re-layered over the character) passes it; this catches
    that. 0.0 is perfect; 0.001 is 0.1 percent of the frame. `pred_occluder_masks` must contain
    every GT frame.
    """
    scores = []
    for t, g in gt_occluder_masks.items():
        p = np.asarray(_need(pred_occluder_masks, t, "occluder_spill prediction")) > 0
        allowed = dilate(np.asarray(g), dilate_px)
        if p.shape != allowed.shape:
            raise ValueError(f"occluder_spill: frame {t} shape {p.shape} != {allowed.shape}")
        scores.append(np.count_nonzero(p & ~allowed) / p.size)
    if not scores:
        raise NoData("occluder_spill: no ground-truth frames")
    return float(np.mean(scores))
