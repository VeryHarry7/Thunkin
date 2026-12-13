"""Local plate metrics (EVALUATION.md section 3) until WP-12's `thunkin.eval.metrics` lands.

Inputs are `dict[int, ndarray]` keyed by global frame index (what `Project` returns), or stacked
arrays (T, H, W, 3) / (T, H, W). Holes are the *dilated* holes the plate builder filled (the stage
writes them under `cache/`); nonzero = inside the hole.
"""

from collections.abc import Mapping

import numpy as np


def _as_list(x: Mapping[int, np.ndarray] | np.ndarray) -> list[np.ndarray]:
    if isinstance(x, Mapping):
        return [x[k] for k in sorted(x)]
    return list(x)


def _check(plates: list, gts: list, holes: list) -> None:
    if not len(plates) == len(gts) == len(holes):
        raise ValueError("plates, ground truth and holes must have the same number of frames")


def plate_psnr(
    plates: Mapping[int, np.ndarray] | np.ndarray,
    gt_background: Mapping[int, np.ndarray] | np.ndarray,
    holes: Mapping[int, np.ndarray] | np.ndarray,
) -> float:
    """PSNR (dB) between plate and ground-truth background, only inside the dilated hole.

    With H_t the set of hole pixels of frame t, c the 3 colour channels and N = 3 * sum_t |H_t|:

        MSE  = (1 / N) * sum_t sum_{p in H_t} sum_c (plate_t[p, c] - gt_t[p, c])^2
        PSNR = 10 * log10(255^2 / MSE)

    The squared error is pooled over all hole pixels of all frames before the log (not a mean of
    per-frame PSNRs). Returns `inf` if MSE is 0 and `nan` if no frame has a hole pixel.
    """
    p, g, h = _as_list(plates), _as_list(gt_background), _as_list(holes)
    _check(p, g, h)
    se = 0.0
    n = 0
    for pi, gi, hi in zip(p, g, h, strict=True):
        m = hi > 0
        d = pi[m].astype(np.float64) - gi[m].astype(np.float64)
        se += float((d * d).sum())
        n += d.size
    if n == 0:
        return float("nan")
    mse = se / n
    return float("inf") if mse == 0 else float(10.0 * np.log10(255.0**2 / mse))


def plate_temporal_flicker(
    plates: Mapping[int, np.ndarray] | np.ndarray,
    gt_background: Mapping[int, np.ndarray] | np.ndarray,
    holes: Mapping[int, np.ndarray] | np.ndarray,
) -> float:
    """Temporal flicker of the plate inside the hole, relative to the ground truth.

    For consecutive frames (t-1, t) let R_t = H_{t-1} ∪ H_t (pixels synthesised in either frame)
    and mad(X)_t = mean over p in R_t and channels c of |X_t[p, c] - X_{t-1}[p, c]|. Then

        flicker = mean_t mad(plate)_t - mean_t mad(gt)_t

    over the pairs with a non-empty R_t (no motion compensation: a correct pan plate flickers
    exactly as much as the true background). 0 means as temporally stable as the truth; it can
    be negative. Returns `nan` if no pair has a hole pixel.
    """
    p, g, h = _as_list(plates), _as_list(gt_background), _as_list(holes)
    _check(p, g, h)
    dp: list[float] = []
    dg: list[float] = []
    for t in range(1, len(p)):
        r = (h[t] > 0) | (h[t - 1] > 0)
        if not r.any():
            continue
        dp.append(float(np.abs(p[t][r].astype(np.int16) - p[t - 1][r].astype(np.int16)).mean()))
        dg.append(float(np.abs(g[t][r].astype(np.int16) - g[t - 1][r].astype(np.int16)).mean()))
    if not dp:
        return float("nan")
    return float(np.mean(dp) - np.mean(dg))
