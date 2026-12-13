"""Synthetic clips and the reusable shot-detection check.

`check_shot_detection(detector, frames_source, expected_cut_frames)` is the entry point that the
real fixtures (F08, F01-F07) are meant to be run through: give it any FrameSource and the list of
frames where a new shot starts.
"""

import numpy as np

from thunkin.eval.metrics import shot_boundary_f1
from thunkin.types import ShotSpan

W, H = 160, 90


class ListFrameSource:
    """In-memory FrameSource over a list of RGB frames (global index = list index)."""

    def __init__(self, frames: list[np.ndarray]) -> None:
        self._frames = frames

    def __len__(self) -> int:
        return len(self._frames)

    def frame_range(self) -> ShotSpan:
        return ShotSpan("s000", 0, len(self._frames) - 1)

    def get(self, i: int) -> np.ndarray:
        return self._frames[i]

    def iter(self):
        yield from enumerate(self._frames)


def _noise(rng: np.random.Generator, img: np.ndarray) -> np.ndarray:
    out = img.astype(np.int16) + rng.integers(-3, 4, size=img.shape, dtype=np.int16)
    return np.clip(out, 0, 255).astype(np.uint8)


def _disc(img: np.ndarray, cx: float, cy: float, r: float, color: tuple) -> None:
    yy, xx = np.mgrid[0 : img.shape[0], 0 : img.shape[1]]
    img[(xx - cx) ** 2 + (yy - cy) ** 2 <= r * r] = color


def scene_a(n: int, seed: int = 0) -> list[np.ndarray]:
    """Bright daytime scene: blue sky, green ground, red disc moving left to right."""
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        img = np.zeros((H, W, 3), np.uint8)
        img[:60] = (120, 190, 240)
        img[60:] = (70, 170, 80)
        _disc(img, 20 + 4 * i % (W - 40), 55, 12, (220, 40, 40))
        out.append(_noise(rng, img))
    return out


def scene_b(n: int, seed: int = 1) -> list[np.ndarray]:
    """Dark night interior: purple wall, brown floor, yellow square moving up and down."""
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        img = np.zeros((H, W, 3), np.uint8)
        img[:50] = (60, 30, 90)
        img[50:] = (110, 70, 40)
        y = 20 + int(25 * abs(np.sin(i / 6)))
        img[y : y + 20, 70:90] = (240, 220, 40)
        out.append(_noise(rng, img))
    return out


def two_shot_clip(cut_at: int = 48, total: int = 96) -> tuple[list[np.ndarray], list[int]]:
    return scene_a(cut_at) + scene_b(total - cut_at), [cut_at]


def _panorama(rng: np.random.Generator, width: int = 1400) -> np.ndarray:
    pano = np.zeros((H, width, 3), np.uint8)
    pano[:55] = (130, 200, 235)
    pano[55:] = (90, 160, 90)
    for x in range(0, width, 55):  # trees / posts
        h = int(rng.integers(15, 40))
        pano[55 - h : 55, x : x + 8] = (80, 55, 30)
        _disc(pano, x + 4, 55 - h, 9, (40, 120, 50))
    return pano


def single_scene_fast_motion(n: int = 96, speed: int = 8) -> list[np.ndarray]:
    """One scene, no cuts: background pans `speed` px/frame, a big disc sweeps across fast."""
    rng = np.random.default_rng(3)
    pano = _panorama(rng)
    out = []
    for i in range(n):
        x0 = (i * speed) % (pano.shape[1] - W)
        img = pano[:, x0 : x0 + W].copy()
        _disc(img, (i * 19) % (W + 40) - 20, 40 + 20 * np.sin(i / 3), 14, (230, 30, 30))
        out.append(_noise(rng, img))
    return out


def single_scene_occlusion(n: int = 96) -> list[np.ndarray]:
    """One scene, no cuts: a moving figure is covered by a dark panel that sweeps across."""
    rng = np.random.default_rng(4)
    out = []
    for i in range(n):
        img = scene_a(1, seed=i)[0].copy()
        _disc(img, 40 + (i * 2) % 80, 50, 10, (240, 200, 30))
        px = int(-60 + 3.0 * (i % 60))
        lo, hi = max(px, 0), min(px + 60, W)
        if hi > lo:
            img[20:80, lo:hi] = (30, 30, 40)
        out.append(_noise(rng, img))
    return out


def check_shot_detection(detector, frames_source, expected_cut_frames, *, min_shot_frames=12):
    """Run `detector` and assert exact shot structure; returns (spans, f1).

    Asserts: spans tile the source with no gap/overlap, the detected cuts equal the expected cut
    frames within +-1 frame, and `shot_boundary_f1 == 1.0`.
    """
    spans = detector.detect(frames_source, min_shot_frames=min_shot_frames)
    rng = frames_source.frame_range()
    assert spans[0].start_frame == rng.start_frame
    assert spans[-1].end_frame == rng.end_frame
    for a, b in zip(spans, spans[1:], strict=False):
        assert b.start_frame == a.end_frame + 1
    detected = [s.start_frame for s in spans[1:]]
    f1 = shot_boundary_f1(detected, expected_cut_frames, tolerance=1)
    assert f1 == 1.0, f"detected cuts {detected}, expected {list(expected_cut_frames)}"
    assert len(spans) == len(list(expected_cut_frames)) + 1
    return spans, f1
