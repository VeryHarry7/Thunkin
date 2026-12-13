"""Compositor: plate -> shadow (multiply) -> character (feathered over) -> occluders.

Binding spec: docs/ARCHITECTURE.md section 7. Every function here is a pure numpy function of
its arguments; `thunkin.composite.run` does the project I/O. Nothing in this module knows how a
layer was made (affine scale, mesh warp, regenerated pixels): it only sees full-frame RGBA layers.

    out = plate
    out = out * (1 - a_shadow * darkness)                     (shadow: multiplied, not blended)
    out = over(out, character, a_character)                   (feathered matte)
    for occ in occluders (user order): out[occ] = source[occ]  (copied from the SOURCE frame)

Matte (`feather_alpha`): the hard mask (layer alpha above 127) blurred with a Gaussian of sigma
`feather_px`, then raised to 1 everywhere inside the hard mask eroded by `ceil(feather_px)`
pixels, so a flat interior never gets a translucent hole. With `feather_px == 0` the matte is the
hard mask. The blurred alpha is zeroed where neither the layer's own alpha nor the caller's
`allowed` mask (the plate hole) is set: the compositor never changes a pixel that no layer and no
hole touches, which is what keeps `untouched_identity` at 1.0.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import cv2
import numpy as np

from thunkin.types import Frame, Layer, Mask

ALPHA_HARD_THRESHOLD = 127
"""A layer pixel is part of the figure's hard mask when its alpha is above this."""

DEFAULT_FEATHER_PX = 2.0
DEFAULT_SHADOW_DARKNESS = 0.35
MAX_SHADOW_DARKNESS = 0.95


def _disk(radius: int) -> np.ndarray:
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1))


def hard_mask(layer: Layer) -> np.ndarray:
    """Boolean hard mask of a full-frame RGBA layer."""
    return layer[..., 3] > ALPHA_HARD_THRESHOLD


def feather_alpha(layer: Layer, feather_px: float, allowed: np.ndarray | None = None) -> np.ndarray:
    """Matte of `layer` as float32 in [0, 1]; see the module docstring for the rule.

    `allowed` (bool HxW) is the plate hole: outside both it and the layer's own alpha the matte
    is 0, so feathering cannot reach pixels the rest of the pipeline treats as untouched.
    """
    hard = hard_mask(layer)
    hard_f = hard.astype(np.float32)
    if feather_px <= 0:
        return hard_f
    soft = cv2.GaussianBlur(hard_f, (0, 0), sigmaX=float(feather_px), borderType=cv2.BORDER_REFLECT)
    r = max(1, math.ceil(feather_px))
    core = cv2.erode(hard.astype(np.uint8), _disk(r), borderType=cv2.BORDER_CONSTANT, borderValue=0)
    soft = np.where(core > 0, 1.0, soft).astype(np.float32)
    soft = np.where(hard, np.maximum(soft, 0.5), soft)  # never thinner than half on the edge
    support = layer[..., 3] > 0
    if allowed is not None:
        support = support | (allowed > 0)
    soft[~support] = 0.0
    return soft


def extend_colour(layer: Layer, feather_px: float) -> np.ndarray:
    """RGB of `layer` as float32, with the colours of the hard mask spread outwards.

    Pixels outside the hard mask have undefined colour in a layer (usually black), so a feathered
    edge that blended them in would draw a dark halo. Outside the hard mask the colour is the
    normalised Gaussian average of the colours inside it.
    """
    rgb = layer[..., :3].astype(np.float32)
    if feather_px <= 0:
        return rgb
    hard = hard_mask(layer)
    sigma = max(1.0, 1.5 * float(feather_px))
    w = hard.astype(np.float32)
    num = cv2.GaussianBlur(rgb * w[..., None], (0, 0), sigmaX=sigma, borderType=cv2.BORDER_REFLECT)
    den = cv2.GaussianBlur(w, (0, 0), sigmaX=sigma, borderType=cv2.BORDER_REFLECT)
    ext = num / np.maximum(den, 1e-6)[..., None]
    return np.where(hard[..., None], rgb, np.where(den[..., None] > 1e-6, ext, rgb))


def luminance(rgb: np.ndarray) -> np.ndarray:
    """Rec. 601 luma of an RGB array, float32."""
    return (
        0.299 * rgb[..., 0].astype(np.float32)
        + 0.587 * rgb[..., 1].astype(np.float32)
        + 0.114 * rgb[..., 2].astype(np.float32)
    )


def estimate_shadow_darkness(
    source: dict[int, Frame],
    plate: dict[int, Frame],
    shadow: dict[int, Mask],
    character: dict[int, Mask] | None = None,
    *,
    min_pixels: int = 50,
) -> tuple[float, int]:
    """Shot-wide shadow darkness in [0, MAX_SHADOW_DARKNESS] and the number of pixels it rests on.

    darkness = 1 - sum(luma(source)) / sum(luma(plate)) over every pixel that is in the shadow
    mask and not in the character mask, pooled over the shot (a mean luminance ratio, so large
    shadows count more). Returns (DEFAULT_SHADOW_DARKNESS, 0) when fewer than `min_pixels`
    pixels are available (no shadow mask, or a shadow that is fully covered).
    """
    s = p = 0.0
    n = 0
    for i, sh in shadow.items():
        region = sh > 0
        if character is not None:
            region = region & ~(character[i] > 0)
        k = int(np.count_nonzero(region))
        if k == 0:
            continue
        s += float(luminance(source[i])[region].sum())
        p += float(luminance(plate[i])[region].sum())
        n += k
    if n < min_pixels or p <= 0:
        return DEFAULT_SHADOW_DARKNESS, 0
    return float(np.clip(1.0 - s / p, 0.0, MAX_SHADOW_DARKNESS)), n


def composite_frame(
    plate: Frame,
    source: Frame,
    character: Layer,
    shadow: Layer | None = None,
    occluders: Sequence[Mask] = (),
    *,
    feather_px: float = DEFAULT_FEATHER_PX,
    shadow_darkness: float = DEFAULT_SHADOW_DARKNESS,
    hole: np.ndarray | None = None,
) -> Frame:
    """One composited RGB frame (see the module docstring).

    `plate` and `source` are HxWx3 uint8; `character` and `shadow` are full-frame RGBA layers
    (as written under `transformed/`); `occluders` are 0/255 masks in user order; `hole` is the
    plate's dilated hole (0/255 or bool), if known, and bounds where the feather may reach.
    """
    h, w = plate.shape[:2]
    for name, arr, ch in (("plate", plate, 3), ("source", source, 3), ("character", character, 4)):
        if arr.shape != (h, w, ch) or arr.dtype != np.uint8:
            raise ValueError(f"{name}: expected uint8 {(h, w, ch)}, got {arr.dtype} {arr.shape}")
    allowed = None if hole is None else hole > 0
    out = plate.astype(np.float32)

    if shadow is not None and shadow[..., 3].any():
        a_s = feather_alpha(shadow, feather_px, allowed)
        out = out * (1.0 - a_s * float(shadow_darkness))[..., None]

    a_c = feather_alpha(character, feather_px, allowed)
    if a_c.any():
        col = extend_colour(character, feather_px)
        out = out * (1.0 - a_c)[..., None] + col * a_c[..., None]

    res = np.clip(np.rint(out), 0, 255).astype(np.uint8)
    for occ in occluders:
        m = occ > 0
        res[m] = source[m]
    return res
