"""Mask post-processing applied to every backend's output (WP-03 deliverable 4)."""

from dataclasses import asdict, dataclass

import cv2
import numpy as np

from thunkin.types import Mask


@dataclass(frozen=True)
class PostProcess:
    """Parameters. Areas are in full-resolution pixels.

    fill_holes_px:      fill enclosed background holes smaller than this (0 disables).
    min_component_px:   drop connected components smaller than this, except the largest one.
    temporal_median:    3-frame temporal median (per-pixel majority of t-1, t, t+1).
    """

    fill_holes_px: int = 64
    min_component_px: int = 40
    temporal_median: bool = False

    def as_dict(self) -> dict:
        return asdict(self)


def fill_small_holes(mask: Mask, max_hole_px: int) -> Mask:
    """Set to 255 every 4-connected background region that does not touch the image border
    and has fewer than `max_hole_px` pixels."""
    if max_hole_px <= 0 or not mask.any():
        return mask
    inv = (mask == 0).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(inv, connectivity=4)
    h, w = mask.shape
    out = mask.copy()
    for i in range(1, n):
        x, y, bw, bh, area = stats[i]
        touches = x == 0 or y == 0 or x + bw == w or y + bh == h
        if not touches and area < max_hole_px:
            out[labels == i] = 255
    return out


def remove_small_components(mask: Mask, min_px: int) -> Mask:
    """Keep the largest 8-connected component; drop every other one smaller than `min_px`."""
    if min_px <= 0 or not mask.any():
        return mask
    n, labels, stats, _ = cv2.connectedComponentsWithStats((mask > 0).astype(np.uint8), 8)
    if n <= 2:
        return mask
    areas = stats[1:, cv2.CC_STAT_AREA]
    keep = np.zeros(n, bool)
    keep[1:] = areas >= min_px
    keep[1 + int(np.argmax(areas))] = True
    return np.where(keep[labels], 255, 0).astype(np.uint8)


def temporal_median3(masks: dict[int, Mask]) -> dict[int, Mask]:
    """Per-pixel majority vote over frames t-1, t, t+1 (the median of three binary values).
    The first and last frame of the shot have no full window and are returned unchanged."""
    keys = sorted(masks)
    out: dict[int, Mask] = {}
    for j, k in enumerate(keys):
        if j == 0 or j == len(keys) - 1:
            out[k] = masks[k]
            continue
        votes = sum((masks[keys[i]] > 0).astype(np.uint8) for i in (j - 1, j, j + 1))
        out[k] = np.where(votes >= 2, 255, 0).astype(np.uint8)
    return out


def postprocess(masks: dict[int, Mask], params: PostProcess) -> dict[int, Mask]:
    """Spatial clean-up per frame, then the optional temporal median, then spatial again."""

    def spatial(m: Mask) -> Mask:
        m = remove_small_components(m, params.min_component_px)
        return fill_small_holes(m, params.fill_holes_px)

    out = {k: spatial(m) for k, m in masks.items()}
    if params.temporal_median and len(out) >= 2:
        out = {k: spatial(m) for k, m in temporal_median3(out).items()}
    return out
