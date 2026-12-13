"""Pixel regions shared by the plate and composite metrics (one definition, used everywhere)."""

from collections.abc import Mapping

import cv2
import numpy as np

HOLE_MARGIN_PX = 6
"""Dilation of the character-plus-shadow mask that defines the plate hole (EVALUATION fallback)."""

ALPHA_HARD_THRESHOLD = 127
"""A layer pixel counts as part of the figure's hard mask when alpha is above this."""


def dilate(mask: np.ndarray, px: int) -> np.ndarray:
    """Boolean mask dilated by an elliptical structuring element of radius `px` (0 = copy)."""
    m = (mask > 0).astype(np.uint8)
    if px > 0:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * px + 1, 2 * px + 1))
        m = cv2.dilate(m, k)
    return m > 0


def hole_mask(
    character: np.ndarray, shadow: np.ndarray | None = None, *, margin_px: int = HOLE_MARGIN_PX
) -> np.ndarray:
    """The plate hole: (character OR shadow) dilated by `margin_px`. Occluders are not included."""
    union = character > 0
    if shadow is not None:
        union = union | (shadow > 0)
    return dilate(union, margin_px)


def composite_region(
    hole: np.ndarray, *layers: np.ndarray | None, alpha_threshold: int = 0
) -> np.ndarray:
    """The composite region of one frame: where the edited output is allowed to differ.

        region = hole  OR  (alpha of every transformed layer > alpha_threshold)

    `hole` is the dilated plate hole (`hole_mask`, or the one the plate stage recorded); each
    layer is a full-frame RGBA canvas (character, shadow) or None. This is the single definition
    used by `untouched_identity` for the composite and warp stages; do not re-derive it.
    """
    region = hole > 0
    for layer in layers:
        if layer is not None:
            region = region | (layer[..., 3] > alpha_threshold)
    return region


def hard_mask(layer: np.ndarray) -> np.ndarray:
    """The 0/255 hard mask of a full-frame RGBA layer: alpha above `ALPHA_HARD_THRESHOLD`."""
    return np.where(layer[..., 3] > ALPHA_HARD_THRESHOLD, 255, 0).astype(np.uint8)


def restrict(frames: Mapping[int, np.ndarray], keys: set[int]) -> dict[int, np.ndarray]:
    """The subset of a frame dict whose keys are in `keys`."""
    return {k: v for k, v in frames.items() if k in keys}
