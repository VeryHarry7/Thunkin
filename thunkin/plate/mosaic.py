"""Masked temporal median over aligned frames (the reconstruction core of the median backends).

Frames are placed on a mosaic canvas with their camera offsets (see `camera.py` for the
convention). For every mosaic pixel the plate value is the median over the frames that show that
pixel outside their hole; hole pixels are excluded, never averaged in. Pixels no frame ever showed
are reported in `seen == False` and filled by the caller's fallback inpainter.

Integer offsets use nearest-neighbour placement (bit-exact copies); fractional offsets use bicubic
resampling, and for those frames the valid mask is shrunk by one pixel so that interpolation never
mixes hole pixels into the plate.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from thunkin.types import Frame, Mask

# Bytes of the (T, rows, W, 3) uint16 stack processed at once.
_STRIPE_BYTES = 64 << 20


@dataclass
class Mosaic:
    image: np.ndarray  # (Hm, Wm, 3) uint8 RGB; unseen pixels are 0 until filled
    seen: np.ndarray  # (Hm, Wm) bool: some frame showed this pixel outside its hole
    covered: np.ndarray  # (Hm, Wm) bool: inside at least one frame
    origin: tuple[int, int]  # (ox, oy): mosaic(X, Y) = frame_t(X - dx_t - ox, Y - dy_t - oy)


def is_integral(v: float, tol: float = 1e-9) -> bool:
    return abs(v - round(v)) <= tol


def snap_offsets(
    offsets: dict[int, tuple[float, float]], snap_px: float
) -> dict[int, tuple[float, float]]:
    """Round offset components within `snap_px` of an integer (0 disables)."""
    out = {}
    for k, (dx, dy) in offsets.items():
        if snap_px > 0 and abs(dx - round(dx)) <= snap_px:
            dx = float(round(dx))
        if snap_px > 0 and abs(dy - round(dy)) <= snap_px:
            dy = float(round(dy))
        out[k] = (dx, dy)
    return out


def masked_median(stack: np.ndarray, valid: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Median over axis 0 using only `valid` entries.

    `stack` is (T, P, C) uint8, `valid` (T, P) bool. Returns (median (P, C) uint8, count (P,)).
    With an even count the two middle values are averaged and rounded half up. Pixels with
    count 0 get 0.
    """
    t = stack.shape[0]
    vals = stack.astype(np.uint16)
    vals[~valid] = 256  # sentinel above any uint8 value: sorts after all valid samples
    vals.sort(axis=0)
    count = valid.sum(axis=0)
    lo = np.clip((count - 1) // 2, 0, t - 1)
    hi = np.clip(count // 2, 0, t - 1)
    a = np.take_along_axis(vals, lo[None, :, None].repeat(vals.shape[2], 2), axis=0)[0]
    b = np.take_along_axis(vals, hi[None, :, None].repeat(vals.shape[2], 2), axis=0)[0]
    med = ((a + b + 1) // 2).astype(np.uint16)
    med[count == 0] = 0
    return med.astype(np.uint8), count


def _affine(tx: float, ty: float) -> np.ndarray:
    return np.float32([[1, 0, tx], [0, 1, ty]])


def build_mosaic(
    frames: dict[int, Frame],
    holes: dict[int, Mask],
    offsets: dict[int, tuple[float, float]],
) -> Mosaic:
    """Masked temporal median of all frames placed at their offsets on a common canvas."""
    idx = sorted(frames)
    h, w = frames[idx[0]].shape[:2]
    dxs = [offsets[i][0] for i in idx]
    dys = [offsets[i][1] for i in idx]
    ox, oy = -math.floor(min(dxs)), -math.floor(min(dys))
    wm = math.ceil(max(dxs)) + ox + w
    hm = math.ceil(max(dys)) + oy + h
    k3 = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    valid_src: dict[int, np.ndarray] = {}
    interp: dict[int, int] = {}
    for i in idx:
        v = (holes[i] == 0).astype(np.uint8) * 255
        integral = is_integral(offsets[i][0]) and is_integral(offsets[i][1])
        interp[i] = cv2.INTER_NEAREST if integral else cv2.INTER_CUBIC
        if not integral:  # bicubic support is 4x4: keep 2 px away from the hole
            v = cv2.erode(v, k3, iterations=2)
        valid_src[i] = v
    image = np.zeros((hm, wm, 3), np.uint8)
    seen = np.zeros((hm, wm), bool)
    covered = np.zeros((hm, wm), bool)
    ones = np.full((h, w), 255, np.uint8)
    rows = max(1, _STRIPE_BYTES // max(1, len(idx) * wm * 3 * 2))
    for r0 in range(0, hm, rows):
        r1 = min(hm, r0 + rows)
        sh = r1 - r0
        stack = np.zeros((len(idx), sh, wm, 3), np.uint8)
        valid = np.zeros((len(idx), sh, wm), bool)
        for n, i in enumerate(idx):
            dx, dy = offsets[i]
            # dst (X, Yl) samples src (X - dx - ox, Yl + r0 - dy - oy)
            m = _affine(-(dx + ox), r0 - (dy + oy))
            flags = interp[i] | cv2.WARP_INVERSE_MAP
            stack[n] = cv2.warpAffine(
                np.ascontiguousarray(frames[i]),
                m,
                (wm, sh),
                flags=flags,
                borderMode=cv2.BORDER_CONSTANT,
            )
            vflags = cv2.INTER_NEAREST if interp[i] == cv2.INTER_NEAREST else cv2.INTER_LINEAR
            vin = cv2.warpAffine(
                valid_src[i],
                m,
                (wm, sh),
                flags=vflags | cv2.WARP_INVERSE_MAP,
                borderMode=cv2.BORDER_CONSTANT,
            )
            cin = cv2.warpAffine(
                ones,
                m,
                (wm, sh),
                flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP,
                borderMode=cv2.BORDER_CONSTANT,
            )
            valid[n] = vin == 255
            covered[r0:r1] |= cin == 255
        med, count = masked_median(stack.reshape(len(idx), -1, 3), valid.reshape(len(idx), -1))
        image[r0:r1] = med.reshape(sh, wm, 3)
        seen[r0:r1] = (count > 0).reshape(sh, wm)
    return Mosaic(image=image, seen=seen, covered=covered, origin=(ox, oy))


def crop(
    mosaic_img: np.ndarray, offset: tuple[float, float], origin: tuple[int, int], h: int, w: int
) -> np.ndarray:
    """The view of the mosaic that frame `t` (with `offset`) sees: (h, w, ...) array."""
    dx, dy = offset
    tx, ty = dx + origin[0], dy + origin[1]
    if is_integral(tx) and is_integral(ty):
        x0, y0 = round(tx), round(ty)
        return mosaic_img[y0 : y0 + h, x0 : x0 + w].copy()
    return cv2.warpAffine(
        mosaic_img,
        _affine(tx, ty),
        (w, h),
        flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP,
        borderMode=cv2.BORDER_REPLICATE,
    )


def crop_mask(
    mask: np.ndarray, offset: tuple[float, float], origin: tuple[int, int], h: int, w: int
) -> np.ndarray:
    """Like `crop` for a bool mask; fractional offsets keep only pixels fully inside `mask`."""
    dx, dy = offset
    tx, ty = dx + origin[0], dy + origin[1]
    if is_integral(tx) and is_integral(ty):
        x0, y0 = round(tx), round(ty)
        return mask[y0 : y0 + h, x0 : x0 + w].copy()
    m8 = mask.astype(np.uint8) * 255
    k3 = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    m8 = cv2.erode(m8, k3, iterations=2)
    out = cv2.warpAffine(
        m8,
        _affine(tx, ty),
        (w, h),
        flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
        borderMode=cv2.BORDER_CONSTANT,
    )
    return out == 255
