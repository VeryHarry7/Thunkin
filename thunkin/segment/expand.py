"""One-click expansion: turn a single positive click into a whole-character prompt.

SAM-class models answer one click with up to three candidate masks (part, larger part, whole
object) and, left to themselves, keep the candidate with the highest predicted IoU. On a
flat-shaded cartoon figure that is almost always the clicked part (the torso), because the
part is the most confident answer. A user who clicks once on a character wants the character.

This module picks, among the candidates, the LARGEST PLAUSIBLE one:
- it contains every positive click and no negative click of that frame;
- it covers at most `max_area_frac` of the frame (a candidate that is "everything" is the
  background or the whole scene);
- it touches at most `max_border_frac` of the frame border (backgrounds wrap the border; a
  character cut by the frame edge touches a little of it);
- its largest 8-connected component holds at least `min_main_frac` of its pixels (a scatter
  of same-coloured regions is not one character).
If no candidate passes, the model's own choice (highest score) is kept, so expansion never
does worse than not expanding by its own rules. Everything here is numpy only: no weights.
"""

from collections.abc import Sequence
from dataclasses import asdict, dataclass

import cv2
import numpy as np

from thunkin.types import PointPrompt


@dataclass(frozen=True)
class Plausibility:
    """Limits a candidate must meet to be chosen (see module docstring)."""

    max_area_frac: float = 0.5
    max_border_frac: float = 0.25
    min_main_frac: float = 0.9

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class CandidateInfo:
    index: int
    area_px: int
    score: float
    reasons: tuple[str, ...]  # why it is implausible; empty when plausible

    @property
    def plausible(self) -> bool:
        return not self.reasons


def border_fraction(mask: np.ndarray) -> float:
    """Fraction of the frame's border pixels that are inside the mask."""
    m = mask > 0
    h, w = m.shape
    if h < 2 or w < 2:
        return float(m.mean())
    border = np.concatenate([m[0, :], m[-1, :], m[1:-1, 0], m[1:-1, -1]])
    return float(border.mean())


def main_component_fraction(mask: np.ndarray) -> float:
    """Share of the mask's pixels in its largest 8-connected component (1.0 for empty)."""
    m = (mask > 0).astype(np.uint8)
    total = int(m.sum())
    if total == 0:
        return 1.0
    n, _, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    return float(stats[1:, cv2.CC_STAT_AREA].max()) / total


def assess(
    index: int,
    mask: np.ndarray,
    score: float,
    clicks: Sequence[PointPrompt],
    limits: Plausibility,
) -> CandidateInfo:
    m = mask > 0
    h, w = m.shape
    area = int(m.sum())
    reasons: list[str] = []
    if area == 0:
        reasons.append("empty")
    else:
        for c in clicks:
            inside = bool(m[min(max(c.y, 0), h - 1), min(max(c.x, 0), w - 1)])
            if c.label == 1 and not inside:
                reasons.append(f"misses positive click ({c.x}, {c.y})")
            if c.label == 0 and inside:
                reasons.append(f"covers negative click ({c.x}, {c.y})")
        if area > limits.max_area_frac * h * w:
            reasons.append(f"area {area / (h * w):.2f} of frame > {limits.max_area_frac}")
        bf = border_fraction(m)
        if bf > limits.max_border_frac:
            reasons.append(f"touches {bf:.2f} of the border > {limits.max_border_frac}")
        mc = main_component_fraction(m)
        if mc < limits.min_main_frac:
            reasons.append(f"largest component {mc:.2f} of area < {limits.min_main_frac}")
    return CandidateInfo(index, area, float(score), tuple(reasons))


def choose_candidate(
    masks: Sequence[np.ndarray],
    scores: Sequence[float],
    clicks: Sequence[PointPrompt],
    limits: Plausibility | None = None,
) -> tuple[int, list[CandidateInfo], bool]:
    """Index of the largest plausible candidate, every candidate's assessment, and whether a
    plausible one was found (False: the highest-scoring candidate is returned instead)."""
    if len(masks) == 0 or len(masks) != len(scores):
        raise ValueError(f"need one score per candidate mask, got {len(masks)} / {len(scores)}")
    limits = limits or Plausibility()
    infos = [
        assess(i, m, s, clicks, limits) for i, (m, s) in enumerate(zip(masks, scores, strict=True))
    ]
    ok = [c for c in infos if c.plausible]
    if ok:
        best = max(ok, key=lambda c: (c.area_px, c.score))
        return best.index, infos, True
    return int(np.argmax(np.asarray(scores, dtype=np.float64))), infos, False


def box_from_mask(mask: np.ndarray, pad_frac: float = 0.05) -> list[float]:
    """[x0, y0, x1, y1] bounding box of the mask, padded by `pad_frac` of its size on each
    side and clipped to the frame. Raises ValueError for an empty mask."""
    ys, xs = np.nonzero(mask > 0)
    if xs.size == 0:
        raise ValueError("box_from_mask: empty mask")
    h, w = mask.shape
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
    px, py = pad_frac * (x1 - x0 + 1), pad_frac * (y1 - y0 + 1)
    return [
        float(max(0.0, x0 - px)),
        float(max(0.0, y0 - py)),
        float(min(w - 1.0, x1 + px)),
        float(min(h - 1.0, y1 + py)),
    ]


def wants_expansion(clicks: Sequence[PointPrompt]) -> bool:
    """Expand only the ambiguous case: exactly one positive click on the frame (negative
    clicks allowed). Several positive clicks already say what the user means."""
    return sum(1 for c in clicks if c.label == 1) == 1


def part_under_click(candidates: Sequence[np.ndarray], x: int, y: int) -> np.ndarray | None:
    """The smallest non-empty candidate that contains (x, y): the clicked part, or None."""
    hits = [m > 0 for m in candidates if (m > 0).any() and m[y, x]]
    return min(hits, key=lambda m: int(m.sum())) if hits else None


def correct_mask(
    tracked: np.ndarray,
    clicks: Sequence[PointPrompt],
    parts: Sequence[np.ndarray | None],
) -> np.ndarray:
    """Apply corrective clicks to an already-tracked mask (a later prompted frame).

    `parts[i]` is the part under `clicks[i]` (`part_under_click`). A negative click inside the
    mask removes its part (dilated by 1 px, so the part's outline goes too); a positive click
    outside the mask adds its part. Clicks that already agree with the mask change nothing.
    Negative clicks win over positive ones. Returns a bool mask."""
    m = tracked > 0
    h, w = m.shape
    kernel = np.ones((3, 3), np.uint8)
    add = np.zeros_like(m)
    remove = np.zeros_like(m)
    for c, part in zip(clicks, parts, strict=True):
        if part is None:
            continue
        x, y = min(max(c.x, 0), w - 1), min(max(c.y, 0), h - 1)
        if c.label == 1 and not m[y, x]:
            add |= part
        elif c.label == 0 and m[y, x]:
            remove |= cv2.dilate(part.astype(np.uint8), kernel) > 0
    return (m | add) & ~remove
