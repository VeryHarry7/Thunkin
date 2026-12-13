"""Hole construction: character ∪ shadow, dilated by `margin_px`."""

import cv2
import numpy as np

from thunkin.errors import ContractError, UserInputError
from thunkin.types import Mask


def dilate(mask: Mask, margin_px: int) -> Mask:
    """Dilate a 0/255 mask by a disk of radius `margin_px` (0 returns a copy)."""
    if margin_px < 0:
        raise UserInputError(f"margin_px must be >= 0, got {margin_px}")
    if margin_px == 0:
        return mask.copy()
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * margin_px + 1, 2 * margin_px + 1))
    return cv2.dilate(mask, k)


def build_holes(
    character: dict[int, Mask],
    shadow: dict[int, Mask] | None = None,
    *,
    margin_px: int = 6,
) -> dict[int, Mask]:
    """Per-frame plate hole: `dilate(character ∪ shadow, margin_px)`, values 0/255.

    The margin covers the anti-aliased outline pixels that sit just outside a hard mask; too small
    a margin leaves a ghost outline in the plate.
    """
    if shadow is not None and set(shadow) != set(character):
        raise ContractError("character and shadow masks must cover the same frames")
    out: dict[int, Mask] = {}
    for i, m in character.items():
        u = m if shadow is None else np.maximum(m, shadow[i])
        out[i] = np.where(dilate(u, margin_px) > 0, 255, 0).astype(np.uint8)
    return out
