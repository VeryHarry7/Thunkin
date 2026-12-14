"""Shadow masks from the character masks and the source frames (numpy/OpenCV only, no weights).

A drop shadow is the floor, darkened. Where the background behind the shadow is known, the
shadow is the set of pixels near the character whose colour is a near-constant multiplicative
darkening of that background: every channel is scaled by about the same factor k < 1.

`photometric_shadow` works in four steps:
1. **Background.** A per-pixel temporal median of the shot's frames, each frame contributing
   only pixels away from its character (the character mask dilated by `exclude_frac` of the
   character's height, which also covers the shadow around the feet). Pixels with fewer than
   `min_samples` contributing frames have no background. A frame whose pixels away from the
   character differ from that background by more than `max_frame_diff` grey levels (a moving
   camera, a lighting change) gets no photometric shadow at all: the method needs a static
   background and says so instead of guessing.
2. **Darkening test.** Per pixel, the channel ratios r_c = (I_c + 1) / (B_c + 1). A candidate
   has a mean ratio k in [`k_min`, `k_max`], channels that agree (max |r_c - k| <= `chroma_tol`
   * k), a background bright enough to measure (luma >= `min_bg_luma`), lies outside the
   character mask, and lies in the search region below and beside the feet (`search_region`).
3. **Hardening at half darkness.** The shadow's core factor k0 is the 10th percentile of k over
   the candidates connected to the feet or the click. The hard mask keeps candidates with
   k <= 1 - (1 - k0) / 2: the contour where a soft shadow reaches half its full darkness, which is
   also how the fixtures define their hard GT shadow (coverage >= 0.5). A flat painted shadow has
   one k everywhere, so any threshold above its k recovers it whole.
4. **Cleanup.** A 3x3 opening drops 1-2 px lines (anti-aliased outlines), a closing and hole
   fill join the shape, and only connected components that touch the character (dilated by
   `contact_frac` of its height) or hold a positive shadow click are kept; a component holding
   a negative shadow click is removed.

Painted shadows: a flat shadow colour that is NOT a scaled copy of the floor (a cool blue-grey
over a warm floor) fails the channel-agreement test, and the method returns nothing for it
rather than a wrong mask; the backend's own shadow (`shadow_method="backend"`) remains the way
to select it. A painted shadow that is a uniform multiplicative tint is found like a physical
one, with a hard edge.

`filter_by_darkening` is the combination: a proposal mask (e.g. from SAM 2) is kept only where
the pixels pass the darkening test at the relaxed `k_max`, then cleaned the same way.
"""

import warnings
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass

import cv2
import numpy as np

from thunkin.types import Mask, PointPrompt

LUMA = np.array([0.299, 0.587, 0.114], np.float32)


@dataclass(frozen=True)
class ShadowParams:
    """Tunables of the photometric shadow (module docstring). Defaults are not fixture colours:
    they are ratios and fractions of the character's own height."""

    exclude_frac: float = 0.6
    min_samples: int = 3
    max_median_frames: int = 64
    max_frame_diff: float = 6.0
    k_min: float = 0.15
    k_max: float = 0.92
    chroma_tol: float = 0.12
    min_bg_luma: float = 12.0
    side_frac: float = 1.0
    above_frac: float = 0.25
    below_frac: float = 0.5
    contact_frac: float = 0.08
    min_area_px: int = 12

    def as_dict(self) -> dict:
        return asdict(self)


def _bbox(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    ys, xs = np.nonzero(mask)
    if xs.size == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def _disk(r: int) -> np.ndarray:
    r = max(int(r), 1)
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def character_height(char_masks: Mapping[int, np.ndarray]) -> float:
    """Median bounding-box height of the non-empty character masks (0 if all empty)."""
    hs = [b[3] - b[1] + 1 for b in (_bbox(m > 0) for m in char_masks.values()) if b]
    return float(np.median(hs)) if hs else 0.0


def estimate_background(
    frames: Mapping[int, np.ndarray],
    char_masks: Mapping[int, np.ndarray],
    params: ShadowParams | None = None,
) -> tuple[np.ndarray, np.ndarray, dict[int, float]]:
    """Temporal-median background away from the character (step 1 of the module docstring).

    Returns (background float32 HxWx3, valid bool HxW, per-frame mean abs difference from the
    background outside the excluded zone, in grey levels)."""
    p = params or ShadowParams()
    keys = sorted(frames)
    step = max(1, int(np.ceil(len(keys) / p.max_median_frames)))
    used = keys[::step]
    h = character_height(char_masks)
    kernel = _disk(max(2, round(p.exclude_frac * h)))
    excl = {t: cv2.dilate((char_masks[t] > 0).astype(np.uint8), kernel) > 0 for t in keys}
    stack = np.stack([frames[t] for t in used]).astype(np.float32)
    keep = ~np.stack([excl[t] for t in used])
    stack[~keep] = np.nan
    count = keep.sum(axis=0)
    valid = count >= p.min_samples
    with warnings.catch_warnings():  # all-NaN pixels: no background there (valid is False)
        warnings.simplefilter("ignore", RuntimeWarning)
        bg = np.nanmedian(stack, axis=0)
    bg = np.where(valid[..., None], bg, 0.0).astype(np.float32)
    diffs: dict[int, float] = {}
    for t in keys:
        sel = valid & ~excl[t]
        if not sel.any():
            diffs[t] = float("inf")
            continue
        diffs[t] = float(np.abs(frames[t].astype(np.float32)[sel] - bg[sel]).mean())
    return bg, valid, diffs


def search_region(char_mask: np.ndarray, height: float, params: ShadowParams) -> np.ndarray:
    """Where a drop shadow may lie: around the feet, `side_frac` of the character's height to
    each side of its box, from `above_frac` above its lowest row to `below_frac` below it."""
    out = np.zeros(char_mask.shape, bool)
    box = _bbox(char_mask > 0)
    if box is None or height <= 0:
        return out
    x0, _, x1, y1 = box
    hh, ww = char_mask.shape
    side = round(params.side_frac * height)
    ya = max(0, y1 - round(params.above_frac * height))
    yb = min(hh, y1 + round(params.below_frac * height) + 1)
    out[ya:yb, max(0, x0 - side) : min(ww, x1 + side + 1)] = True
    return out


def darkening(frame: np.ndarray, bg: np.ndarray, params: ShadowParams) -> tuple[np.ndarray, ...]:
    """(k, ok): the mean channel ratio frame/background and whether the pixel is a near-uniform
    darkening of a measurable background (step 2, without the region tests)."""
    r = (frame.astype(np.float32) + 1.0) / (bg + 1.0)
    k = r.mean(axis=2)
    spread = np.abs(r - k[..., None]).max(axis=2)
    bright = (bg @ LUMA) >= params.min_bg_luma
    ok = bright & (k >= params.k_min) & (k <= params.k_max) & (spread <= params.chroma_tol * k)
    return k, ok


def _fill_holes(m: np.ndarray) -> np.ndarray:
    h, w = m.shape
    flood = np.zeros((h + 2, w + 2), np.uint8)
    flood[1:-1, 1:-1] = m
    cv2.floodFill(flood, None, (0, 0), 1)
    return m | (flood[1:-1, 1:-1] == 0)


def _clicked(m: np.ndarray, c: PointPrompt) -> bool:
    h, w = m.shape
    return bool(m[min(max(c.y, 0), h - 1), min(max(c.x, 0), w - 1)])


def clean_components(
    cand: np.ndarray,
    char_mask: np.ndarray,
    height: float,
    clicks: Sequence[PointPrompt],
    params: ShadowParams,
) -> np.ndarray:
    """Step 4: open, close, fill holes; keep components touching the character or a positive
    click, drop those holding a negative click. Returns bool HxW."""
    m = cand.astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, _disk(2))
    m = _fill_holes(m > 0).astype(np.uint8)
    m[char_mask > 0] = 0
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    if n <= 1:
        return np.zeros(m.shape, bool)
    near = _disk(round(params.contact_frac * height))
    contact = cv2.dilate((char_mask > 0).astype(np.uint8), near)
    touching = set(np.unique(lab[(contact > 0) & (lab > 0)]).tolist())
    h, w = m.shape
    for c in clicks:
        lbl = int(lab[min(max(c.y, 0), h - 1), min(max(c.x, 0), w - 1)])
        if lbl and c.label == 1:
            touching.add(lbl)
    for c in clicks:
        lbl = int(lab[min(max(c.y, 0), h - 1), min(max(c.x, 0), w - 1)])
        if lbl and c.label == 0:
            touching.discard(lbl)
    keep = [i for i in touching if stats[i, cv2.CC_STAT_AREA] >= params.min_area_px]
    return np.isin(lab, keep) if keep else np.zeros(m.shape, bool)


def photometric_shadow(
    frames: Mapping[int, np.ndarray],
    char_masks: Mapping[int, np.ndarray],
    clicks: Sequence[PointPrompt] = (),
    params: ShadowParams | None = None,
) -> tuple[dict[int, Mask], dict]:
    """Shadow mask for every frame (0/255) and a small record for the stage log."""
    p = params or ShadowParams()
    keys = sorted(frames)
    shape = frames[keys[0]].shape[:2]
    empty = np.zeros(shape, np.uint8)
    out: dict[int, Mask] = {t: empty.copy() for t in keys}
    height = character_height(char_masks)
    rec: dict = {"method": "photometric", "params": p.as_dict(), "character_height_px": height}
    if height <= 0:
        rec["skipped"] = "character mask empty on every frame"
        return out, rec
    bg, valid, diffs = estimate_background(frames, char_masks, p)
    moving = [t for t in keys if diffs[t] > p.max_frame_diff]
    rec["background_valid_frac"] = round(float(valid.mean()), 4)
    rec["frames_without_static_background"] = len(moving)
    rec["moving_frames"] = moving  # popped by the stage; listed here for direct callers
    by_frame: dict[int, list[PointPrompt]] = {}
    for c in clicks:
        by_frame.setdefault(c.frame, []).append(c)
    cores: list[float] = []
    for t in keys:
        cm = char_masks[t] > 0
        if t in moving or not cm.any():
            continue
        k, ok = darkening(frames[t], bg, p)
        cand = ok & valid & ~cm & search_region(cm, height, p)
        seeds = clean_components(cand, cm, height, by_frame.get(t, []), p)
        if not seeds.any():
            continue
        k0 = float(np.percentile(k[seeds], 10))
        cores.append(k0)
        hard = cand & (k <= 1.0 - (1.0 - k0) / 2.0)
        m = clean_components(hard, cm, height, by_frame.get(t, []), p)
        out[t] = np.where(m, 255, 0).astype(np.uint8)
    rec["frames_with_shadow"] = sum(1 for t in keys if out[t].any())
    if cores:
        rec["core_ratio_median"] = round(float(np.median(cores)), 4)
    return out, rec


def filter_by_darkening(
    proposal: Mapping[int, np.ndarray],
    frames: Mapping[int, np.ndarray],
    char_masks: Mapping[int, np.ndarray],
    clicks: Sequence[PointPrompt] = (),
    params: ShadowParams | None = None,
) -> tuple[dict[int, Mask], dict]:
    """Keep the proposal's pixels that pass the darkening test (combination method)."""
    p = params or ShadowParams()
    keys = sorted(frames)
    height = character_height(char_masks)
    bg, valid, diffs = estimate_background(frames, char_masks, p)
    out: dict[int, Mask] = {}
    by_frame: dict[int, list[PointPrompt]] = {}
    for c in clicks:
        by_frame.setdefault(c.frame, []).append(c)
    for t in keys:
        prop = proposal[t] > 0
        cm = char_masks[t] > 0
        if diffs[t] > p.max_frame_diff or not prop.any():
            out[t] = np.where(prop & ~cm, 255, 0).astype(np.uint8)  # no background: unfiltered
            continue
        _, ok = darkening(frames[t], bg, p)
        m = clean_components(prop & ok & valid & ~cm, cm, height, by_frame.get(t, []), p)
        out[t] = np.where(m, 255, 0).astype(np.uint8)
    rec = {"method": "filter", "params": p.as_dict(), "character_height_px": height}
    return out, rec
