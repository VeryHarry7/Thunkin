"""Camera analysis: per-frame global translation and a static / pan / other classification.

Offsets convention: `offsets[t] = (dx, dy)` means frame `t` shows the scene shifted so that
`frame_t(x, y) == mosaic(x + dx, y + dy)`, relative to the first frame of the shot (which has
offset (0, 0)). A camera panning right by 5 px per frame gives `dx = 5 t`.

Estimation uses only pixels outside the hole (character, shadow and margin) in both frames:

1. Phase correlation (OpenCV) on grey frames with hole pixels replaced by the mean of the valid
   pixels gives an initial integer-ish shift.
2. A masked Lucas-Kanade (Gauss-Newton) refinement of a pure translation gives the sub-pixel
   shift, minimising `sum_valid (I_k(x + d) - I_t(x))^2`.

Each frame is matched against a keyframe rather than only its predecessor, so sub-pixel errors do
not accumulate frame by frame; the keyframe moves forward when overlap drops below
`min_overlap`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import cv2
import numpy as np

from thunkin.types import Frame, Mask

log = logging.getLogger("thunkin.plate")

CAMERAS = ("static", "pan", "other")


@dataclass
class CameraAnalysis:
    """Result of `analyse_camera`. `offsets` and `residuals` are keyed by global frame index."""

    camera: str
    offsets: dict[int, tuple[float, float]]
    residuals: dict[int, float] = field(default_factory=dict)
    keyframes: list[int] = field(default_factory=list)
    params: dict = field(default_factory=dict)

    def max_displacement(self) -> float:
        return max((float(np.hypot(dx, dy)) for dx, dy in self.offsets.values()), default=0.0)

    def to_json(self) -> dict:
        return {
            "camera": self.camera,
            "convention": "frame_t(x, y) == mosaic(x + dx, y + dy); first frame is (0, 0)",
            "offsets": {str(k): [round(v[0], 4), round(v[1], 4)] for k, v in self.offsets.items()},
            "residuals": {str(k): round(v, 4) for k, v in self.residuals.items()},
            "keyframes": self.keyframes,
            "max_displacement_px": round(self.max_displacement(), 4),
            "params": self.params,
        }

    @classmethod
    def from_json(cls, doc: dict) -> CameraAnalysis:
        return cls(
            camera=doc["camera"],
            offsets={int(k): (float(v[0]), float(v[1])) for k, v in doc["offsets"].items()},
            residuals={int(k): float(v) for k, v in doc.get("residuals", {}).items()},
            keyframes=list(doc.get("keyframes", [])),
            params=dict(doc.get("params", {})),
        )


def _grey(frame: Frame) -> np.ndarray:
    return cv2.cvtColor(np.ascontiguousarray(frame), cv2.COLOR_RGB2GRAY).astype(np.float32)


def _shift(img: np.ndarray, d: tuple[float, float], interp: int = cv2.INTER_LINEAR) -> np.ndarray:
    """Sample `img` at (x + dx, y + dy); outside the image is 0."""
    m = np.float32([[1, 0, d[0]], [0, 1, d[1]]])
    h, w = img.shape[:2]
    return cv2.warpAffine(
        img, m, (w, h), flags=interp | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_CONSTANT
    )


def _phase_init(
    g_t: np.ndarray, v_t: np.ndarray, g_k: np.ndarray, v_k: np.ndarray
) -> tuple[tuple[float, float], float]:
    def filled(g: np.ndarray, v: np.ndarray) -> np.ndarray:
        out = g.copy()
        out[~v] = float(g[v].mean()) if v.any() else 0.0
        return out

    win = cv2.createHanningWindow(g_t.shape[::-1], cv2.CV_32F)
    # phaseCorrelate(a, b) returns s with b(x) ~ a(x - s); we want I_t(x) ~ I_k(x + d), so d = -s
    (sx, sy), response = cv2.phaseCorrelate(filled(g_k, v_k), filled(g_t, v_t), win)
    return (-sx, -sy), float(response)


def _lk_refine(
    tmpl: np.ndarray,
    tmpl_valid: np.ndarray,
    img: np.ndarray,
    img_valid: np.ndarray,
    d0: tuple[float, float],
    *,
    iters: int = 20,
    eps: float = 0.005,
) -> tuple[tuple[float, float], int]:
    """Masked translation Lucas-Kanade (Gauss-Newton). Returns (d, valid pixel count)."""
    gx = cv2.Sobel(tmpl, cv2.CV_32F, 1, 0, ksize=3) / 8.0
    gy = cv2.Sobel(tmpl, cv2.CV_32F, 0, 1, ksize=3) / 8.0
    gxx, gxy, gyy = gx * gx, gx * gy, gy * gy
    tv = tmpl_valid.astype(np.float32)
    valid_f = img_valid.astype(np.float32)
    d = np.array(d0, dtype=np.float64)
    n = 0
    for _ in range(iters):
        warped = _shift(img, (d[0], d[1]))
        m = tv * (_shift(valid_f, (d[0], d[1])) > 0.999)
        n = int(m.sum())
        if n < 64:
            return (float(d[0]), float(d[1])), n
        e = (warped - tmpl) * m
        h = np.array(
            [
                [float((gxx * m).sum()), float((gxy * m).sum())],
                [float((gxy * m).sum()), float((gyy * m).sum())],
            ]
        )
        b = np.array([float((gx * e).sum()), float((gy * e).sum())])
        if abs(np.linalg.det(h)) < 1e-6:
            break
        delta = -np.linalg.solve(h, b)
        d += delta
        if np.hypot(*delta) < eps:
            break
    return (float(d[0]), float(d[1])), n


def estimate_offsets(
    frames: dict[int, Frame],
    holes: dict[int, Mask],
    *,
    min_overlap: float = 0.5,
    blur_sigma: float = 1.0,
) -> tuple[dict[int, tuple[float, float]], dict[int, float], list[int]]:
    """Per-frame global translation relative to the first frame. See module docstring."""
    idx = sorted(frames)
    if not idx:
        return {}, {}, []
    grey = {}
    raw = {}
    valid = {}
    for i in idx:
        g = _grey(frames[i])
        raw[i] = g
        grey[i] = cv2.GaussianBlur(g, (0, 0), blur_sigma) if blur_sigma > 0 else g
        valid[i] = holes[i] == 0
    h, w = grey[idx[0]].shape
    offsets: dict[int, tuple[float, float]] = {idx[0]: (0.0, 0.0)}
    residuals: dict[int, float] = {idx[0]: 0.0}
    key = idx[0]
    keyframes = [key]
    for n, t in enumerate(idx[1:], start=1):
        prev = idx[n - 1]
        vel = (0.0, 0.0)
        if n >= 2:
            pp = idx[n - 2]
            vel = (offsets[prev][0] - offsets[pp][0], offsets[prev][1] - offsets[pp][1])
        pred = (offsets[prev][0] + vel[0], offsets[prev][1] + vel[1])
        dk = (pred[0] - offsets[key][0], pred[1] - offsets[key][1])
        overlap = max(0.0, (w - abs(dk[0])) * (h - abs(dk[1]))) / (w * h)
        if overlap < min_overlap and key != prev:
            key = prev
            keyframes.append(key)
            dk = (pred[0] - offsets[key][0], pred[1] - offsets[key][1])
        inits = [dk]
        pc, _ = _phase_init(grey[t], valid[t], grey[key], valid[key])
        if np.hypot(pc[0] - dk[0], pc[1] - dk[1]) > 0.5:
            inits.append(pc)
        best: tuple[tuple[float, float], float] | None = None
        for d0 in inits:
            d, cnt = _lk_refine(grey[t], valid[t], grey[key], valid[key], d0)
            if cnt < 64:
                continue
            # score on the unblurred frames so residuals are in grey levels of the source
            warped = _shift(raw[key], d)
            wv = _shift(valid[key].astype(np.float32), d) > 0.999
            m = valid[t] & wv
            if not m.any():
                continue
            res = float(np.abs(warped - raw[t])[m].mean())
            if best is None or res < best[1]:
                best = (d, res)
        if best is None:
            log.warning("frame %d: no overlap with keyframe %d; holding previous offset", t, key)
            offsets[t] = offsets[prev]
            residuals[t] = float("inf")
            continue
        d, res = best
        offsets[t] = (offsets[key][0] + d[0], offsets[key][1] + d[1])
        residuals[t] = res
    return offsets, residuals, keyframes


def analyse_camera(
    frames: dict[int, Frame],
    holes: dict[int, Mask],
    *,
    static_px: float = 0.5,
    other_residual: float = 6.0,
    min_overlap: float = 0.5,
) -> CameraAnalysis:
    """Classify the shot's camera from its frames, ignoring hole pixels.

    - `static`: every frame's offset is within `static_px` of the first frame.
    - `pan`: a pure translation explains the background (median aligned residual, in grey levels
      on the unblurred frames, at most `other_residual`).
    - `other`: anything else (zoom, rotation, parallax, lighting change, failed alignment).
    """
    offsets, residuals, keyframes = estimate_offsets(frames, holes, min_overlap=min_overlap)
    finite = [r for r in residuals.values() if np.isfinite(r)]
    med_res = float(np.median(finite)) if finite else float("inf")
    bad = len(finite) < len(residuals)
    max_disp = max((float(np.hypot(dx, dy)) for dx, dy in offsets.values()), default=0.0)
    if bad or med_res > other_residual:
        camera = "other"
    elif max_disp <= static_px:
        camera = "static"
    else:
        camera = "pan"
    return CameraAnalysis(
        camera=camera,
        offsets=offsets,
        residuals=residuals,
        keyframes=keyframes,
        params={
            "static_px": static_px,
            "other_residual": other_residual,
            "min_overlap": min_overlap,
            "median_residual": round(med_res, 4) if np.isfinite(med_res) else None,
        },
    )
