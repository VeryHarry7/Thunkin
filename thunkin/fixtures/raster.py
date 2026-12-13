"""Supersampled 2D drawing used by the fixture generator.

Shapes are drawn into a buffer `ss` times larger than the output and box-filtered down, so edges
are anti-aliased. The hard mask is derived from the supersampled coverage (more than 50 percent
of the pixel covered), as the brief requires.

Coordinates are "index coordinates": pixel (i, j) has its centre at exactly (i, j).
"""

from dataclasses import dataclass

import cv2
import numpy as np

SHIFT = 4  # cv2 fixed-point fractional bits for sub-pixel shape placement
Color = tuple[int, int, int]


@dataclass
class Layer2D:
    """A rendered RGBA layer at output resolution.

    `rgb` is premultiplied (float32, 0..255), `alpha` is coverage in [0, 1], and `mask` is the
    hard 0/255 mask (coverage above 50 percent).
    """

    rgb: np.ndarray
    alpha: np.ndarray
    mask: np.ndarray


class SSCanvas:
    """Draws filled shapes into a supersampled RGBA buffer."""

    def __init__(self, height: int, width: int, ss: int = 2) -> None:
        self.h, self.w, self.ss = height, width, ss
        self.buf = np.zeros((height * ss, width * ss, 4), np.uint8)

    # -- coordinate helpers ----------------------------------------------------------------
    def _c(self, v: float) -> int:
        return int(round((self.ss * v + (self.ss - 1) / 2) * (1 << SHIFT)))

    def _pt(self, x: float, y: float) -> tuple[int, int]:
        return self._c(x), self._c(y)

    def _len(self, v: float) -> int:
        return int(round(v * self.ss * (1 << SHIFT)))

    @staticmethod
    def _rgba(color: Color) -> tuple[int, int, int, int]:
        return (int(color[0]), int(color[1]), int(color[2]), 255)

    # -- primitives ------------------------------------------------------------------------
    def circle(self, cx: float, cy: float, r: float, color: Color) -> None:
        if r <= 0:
            return
        cv2.circle(
            self.buf, self._pt(cx, cy), self._len(r), self._rgba(color), -1, cv2.LINE_8, SHIFT
        )

    def ellipse(self, cx: float, cy: float, rx: float, ry: float, color: Color) -> None:
        if rx <= 0 or ry <= 0:
            return
        axes = (self._len(rx), self._len(ry))
        cv2.ellipse(
            self.buf, self._pt(cx, cy), axes, 0, 0, 360, self._rgba(color), -1, cv2.LINE_8, SHIFT
        )

    def poly(self, pts: list[tuple[float, float]], color: Color) -> None:
        arr = np.array([self._pt(x, y) for x, y in pts], np.int32)
        cv2.fillConvexPoly(self.buf, arr, self._rgba(color), cv2.LINE_8, SHIFT)

    def rect(self, x0: float, y0: float, x1: float, y1: float, color: Color) -> None:
        """Axis-aligned filled rectangle through (x0, y0) and (x1, y1)."""
        if x1 <= x0 or y1 <= y0:
            return
        self.poly([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], color)

    def capsule(
        self, p0: tuple[float, float], p1: tuple[float, float], r: float, color: Color
    ) -> None:
        if r <= 0:
            return
        (x0, y0), (x1, y1) = p0, p1
        dx, dy = x1 - x0, y1 - y0
        n = float(np.hypot(dx, dy))
        if n > 1e-6:
            nx, ny = -dy / n * r, dx / n * r
            self.poly(
                [(x0 + nx, y0 + ny), (x1 + nx, y1 + ny), (x1 - nx, y1 - ny), (x0 - nx, y0 - ny)],
                color,
            )
        self.circle(x0, y0, r, color)
        self.circle(x1, y1, r, color)

    def rounded_rect(
        self, x0: float, y0: float, x1: float, y1: float, r: float, color: Color
    ) -> None:
        r = max(0.0, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
        if r <= 0:
            self.rect(x0, y0, x1, y1, color)
            return
        self.rect(x0 + r, y0, x1 - r, y1, color)
        self.rect(x0, y0 + r, x1, y1 - r, color)
        for cx, cy in ((x0 + r, y0 + r), (x1 - r, y0 + r), (x0 + r, y1 - r), (x1 - r, y1 - r)):
            self.circle(cx, cy, r, color)

    # -- output ----------------------------------------------------------------------------
    def resolve(self) -> Layer2D:
        small = cv2.resize(self.buf, (self.w, self.h), interpolation=cv2.INTER_AREA)
        alpha8 = small[..., 3]
        # coverage is a multiple of 1/ss^2; "> 50 percent" is alpha8 > 128 for ss == 2
        mask = np.where(alpha8 > 128, 255, 0).astype(np.uint8)
        return Layer2D(small[..., :3].astype(np.float32), alpha8.astype(np.float32) / 255.0, mask)


def compose(base: np.ndarray, layers: list[Layer2D]) -> np.ndarray:
    """Alpha-composite premultiplied layers over a float32 HxWx3 base, in order."""
    out = base
    for layer in layers:
        out = out * (1.0 - layer.alpha[..., None]) + layer.rgb
    return out


def to_u8(img: np.ndarray) -> np.ndarray:
    return np.clip(np.rint(img), 0, 255).astype(np.uint8)
