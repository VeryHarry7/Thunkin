"""Pyramidal Lucas-Kanade point tracking with forward-backward checking (CPU, no weights).

Each control point is followed on its own with OpenCV's pyramidal LK, on an *edge-enhanced* image
(grey blended with the colour gradient magnitude), because flat-coloured limbs give LK nothing to
lock onto in plain grey. When a character mask is given, everything outside the (slightly
dilated) mask is blanked so background texture cannot attract points, and a point that ends up
off the mask is reported lost (confidence 0.0). A step is accepted only if following the point
back to the previous frame lands within `fb_px` of where it started.

This is the simple, assumption-free backend. Measured on the fixtures it is NOT accurate enough
for limbs (see README): a knee inside a flat leg has no local structure (aperture problem) and a
fast limb swing exceeds LK's capture range. With `skeleton=True` the per-point measurements are
combined with a soft skeleton prior (`thunkin.track.skeleton`), which helps but does not fix this.
The `articulated` backend is the CI backend that meets the accuracy targets.
"""

import logging

import cv2
import numpy as np

from thunkin import registry
from thunkin.track.common import XYC, SeededTracker
from thunkin.track.skeleton import Skeleton
from thunkin.types import FrameSource, Mask

log = logging.getLogger("thunkin.track")


def edge_enhance(
    rgb: np.ndarray, mask: Mask | None, *, edge_gain: float = 1.0, margin: int = 3
) -> np.ndarray:
    """Edge-enhanced uint8 image (half grey, plus colour gradient magnitude), blanked off-mask."""
    g = cv2.GaussianBlur(rgb.astype(np.float32), (0, 0), 0.8)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt((gx**2 + gy**2).sum(axis=2) / 3.0)
    out = np.clip(0.5 * g.mean(axis=2) + edge_gain * mag, 0, 255)
    if mask is not None:
        k = 2 * margin + 1
        keep = cv2.dilate(mask, np.ones((k, k), np.uint8)) > 0 if margin > 0 else mask > 0
        out = np.where(keep, out, 0.0)
    return out.astype(np.uint8)


def on_mask(mask: Mask | None, x: float, y: float, tol: int) -> bool:
    """True if (x, y) is within `tol` px of the mask (always True without a mask)."""
    if mask is None:
        return True
    h, w = mask.shape
    xi, yi = int(round(x)), int(round(y))
    if not (0 <= xi < w and 0 <= yi < h):
        return False
    return bool(mask[max(0, yi - tol) : yi + tol + 1, max(0, xi - tol) : xi + tol + 1].any())


@registry.register("track", "lucas_kanade")
class LucasKanadeTracker(SeededTracker):
    """Per-point pyramidal LK. See the module docstring."""

    name = "lucas_kanade"

    def __init__(
        self,
        *,
        win: int = 21,
        levels: int = 4,
        fb_px: float = 1.5,
        mask_margin: int = 3,
        mask_tol: int = 2,
        skeleton: bool = False,
    ) -> None:
        super().__init__()
        self.win, self.levels, self.fb_px = win, levels, fb_px
        self.mask_margin, self.mask_tol, self.skeleton = mask_margin, mask_tol, skeleton
        self._lk = dict(
            winSize=(win, win),
            maxLevel=levels,
            criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01),
            minEigThreshold=1e-5,
        )
        self._cache: dict[int, np.ndarray] = {}

    def params(self) -> dict:
        return {
            **super().params(),
            "win": self.win,
            "levels": self.levels,
            "fb_px": self.fb_px,
            "mask_margin": self.mask_margin,
            "mask_tol": self.mask_tol,
            "skeleton": self.skeleton,
        }

    def reset(self) -> None:
        self._cache.clear()

    def _image(self, frames: FrameSource, mask: dict[int, Mask] | None, t: int) -> np.ndarray:
        hit = self._cache.get(t)
        if hit is None:
            m = mask[t] if mask is not None else None
            hit = edge_enhance(frames.get(t), m, margin=self.mask_margin)
            if len(self._cache) > 4:
                self._cache.pop(next(iter(self._cache)))
            self._cache[t] = hit
        return hit

    def _step(self, a: np.ndarray, b: np.ndarray, pts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Follow pts (N,2) from image a to b; returns new points and the round-trip error."""
        p = pts.reshape(-1, 1, 2).astype(np.float32)
        q, st1, _ = cv2.calcOpticalFlowPyrLK(a, b, p, None, **self._lk)
        r, st2, _ = cv2.calcOpticalFlowPyrLK(b, a, q, None, **self._lk)
        fb = np.linalg.norm((r - p).reshape(-1, 2), axis=1)
        fb[(st1.reshape(-1) == 0) | (st2.reshape(-1) == 0)] = np.inf
        return q.reshape(-1, 2), fb

    def propagate(
        self,
        frames: FrameSource,
        mask: dict[int, Mask] | None,
        seed_frame: int,
        points: dict[str, tuple[float, float]],
        first: int,
        last: int,
    ) -> dict[int, dict[str, XYC]]:
        names = list(points)
        out: dict[int, dict[str, XYC]] = {seed_frame: {n: (*points[n], 1.0) for n in names}}
        skel = Skeleton(points) if self.skeleton else None
        for order in (range(seed_frame + 1, last + 1), range(seed_frame - 1, first - 1, -1)):
            prev = self._image(frames, mask, seed_frame)
            cur = np.array([points[n] for n in names], dtype=np.float64)
            for t in order:
                img = self._image(frames, mask, t)
                m = mask[t] if mask is not None else None
                q, fb = self._step(prev, img, cur)
                good = np.array(
                    [
                        fb[i] <= self.fb_px and on_mask(m, q[i][0], q[i][1], self.mask_tol)
                        for i in range(len(names))
                    ]
                )
                new = np.where(good[:, None], q, cur)
                if skel is not None:
                    meas = {nm: (q[i], np.eye(2)) for i, nm in enumerate(names) if good[i]}
                    start = {nm: tuple(new[i]) for i, nm in enumerate(names)}
                    ref = skel.refine(meas, start)
                    new = np.array([ref[nm] for nm in names])
                conf = np.where(good, 1.0 - 0.5 * np.minimum(fb, self.fb_px) / self.fb_px, 0.0)
                out[t] = {
                    nm: (float(new[i][0]), float(new[i][1]), float(conf[i]))
                    for i, nm in enumerate(names)
                }
                prev, cur = img, new
        return out
