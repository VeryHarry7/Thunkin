"""Histogram shot detector: HSV histogram distance between consecutive frames, adaptive threshold.

For each consecutive pair of frames the distance is

    d = 0.5 * (D(global) + mean_over_2x2_blocks D(block)),   D(a, b) = 0.5 * sum |a - b|

where `a`, `b` are normalised HSV histograms (a 2D hue x saturation histogram concatenated with a
value histogram, each half-weighted) so `d` is in [0, 1]: 0 for identical colour statistics, 1 for
disjoint. Frames are downscaled first (speed; histograms are scale invariant).

A frame `k` is a cut candidate when `d[k]` is a strict local maximum, is at least `abs_floor`,
and exceeds the local noise level by a margin:

    d[k] >= max(abs_floor, median(W) + mad_k * 1.4826 * MAD(W), ratio * median(W))

with `W` the distances in a window of +-`window` frames around `k` excluding `k`. Pans, fast
motion and occluders change colour statistics gradually so they never form an isolated spike.
A single-frame flash produces two spikes with matching frames on either side; if the frame
`flash_lookahead` frames later looks like the frame before the spike the candidate is dropped.
Candidates are then pruned so that no shot is shorter than `min_shot_frames` (strongest kept).
Dissolves spread the change over many frames and are not detected (one shot).
"""

import numpy as np

from thunkin import registry
from thunkin.shots.common import enforce_min_shot_frames, spans_from_cuts
from thunkin.types import Frame, FrameSource, ShotSpan

_MAX_WIDTH = 160


def _hsv_hist(img_rgb: np.ndarray) -> np.ndarray:
    import cv2

    hsv = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2HSV)
    hs = cv2.calcHist([hsv], [0, 1], None, [16, 6], [0, 180, 0, 256]).ravel()
    v = cv2.calcHist([hsv], [2], None, [8], [0, 256]).ravel()
    hs /= max(hs.sum(), 1.0)
    v /= max(v.sum(), 1.0)
    return np.concatenate([0.5 * hs, 0.5 * v])


def _features(frame: Frame) -> np.ndarray:
    """Row 0 is the global histogram; rows 1-4 are the 2x2 blocks."""
    import cv2

    h, w = frame.shape[:2]
    if w > _MAX_WIDTH:
        frame = cv2.resize(frame, (_MAX_WIDTH, max(1, round(h * _MAX_WIDTH / w))), cv2.INTER_AREA)
        h, w = frame.shape[:2]
    rows = [_hsv_hist(frame)]
    for ys in (slice(0, h // 2), slice(h // 2, h)):
        for xs in (slice(0, w // 2), slice(w // 2, w)):
            rows.append(_hsv_hist(np.ascontiguousarray(frame[ys, xs])))
    return np.stack(rows)


def _dist(fa: np.ndarray, fb: np.ndarray) -> float:
    d = 0.5 * np.abs(fa - fb).sum(axis=1)
    return float(0.5 * (d[0] + d[1:].mean()))


@registry.register("shots", "histogram")
class HistogramShotDetector:
    name = "histogram"

    def __init__(
        self,
        *,
        abs_floor: float = 0.30,
        ratio: float = 4.0,
        mad_k: float = 6.0,
        window: int = 8,
        flash_lookahead: int = 3,
        flash_return: float = 0.5,
    ) -> None:
        self.abs_floor = abs_floor
        self.ratio = ratio
        self.mad_k = mad_k
        self.window = window
        self.flash_lookahead = flash_lookahead
        self.flash_return = flash_return
        self.last_scores: dict[int, float] = {}
        self.warnings: list[str] = []

    def params(self) -> dict:
        return {
            "abs_floor": self.abs_floor,
            "ratio": self.ratio,
            "mad_k": self.mad_k,
            "window": self.window,
            "flash_lookahead": self.flash_lookahead,
            "flash_return": self.flash_return,
        }

    def detect(self, frames: FrameSource, *, min_shot_frames: int = 12) -> list[ShotSpan]:
        rng = frames.frame_range()
        self.warnings = []
        feats = [_features(f) for _, f in frames.iter()]
        n = len(feats)
        d = np.array([_dist(feats[i - 1], feats[i]) for i in range(1, n)])  # d[i-1]: i-1 -> i
        scored: dict[int, float] = {}
        for i in range(1, n):
            di = d[i - 1]
            if di < self.abs_floor:
                continue
            lo, hi = max(1, i - self.window), min(n - 1, i + self.window)
            neigh = np.array([d[j - 1] for j in range(lo, hi + 1) if j != i])
            if neigh.size and di <= neigh.max():
                continue  # not a strict local maximum
            if neigh.size:
                med = float(np.median(neigh))
                mad = float(np.median(np.abs(neigh - med)))
                thr = max(self.abs_floor, med + self.mad_k * 1.4826 * mad, self.ratio * med)
                if di < thr:
                    continue
            if self._is_flash(feats, i, di):
                self.warnings.append(f"frame {rng.start_frame + i}: flash ignored")
                continue
            scored[rng.start_frame + i] = float(di)
        self.last_scores = scored
        cuts = enforce_min_shot_frames(scored, rng.start_frame, rng.end_frame, min_shot_frames)
        return spans_from_cuts(frames, cuts)

    def _is_flash(self, feats: list[np.ndarray], i: int, di: float) -> bool:
        """True if a frame shortly after `i` looks like frame `i-1` again (spike in, spike out)."""
        for j in range(i + 1, min(len(feats), i + 1 + self.flash_lookahead)):
            if _dist(feats[i - 1], feats[j]) < self.flash_return * di:
                return True
        return False
