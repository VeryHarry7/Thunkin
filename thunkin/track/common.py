"""Backend-independent parts of control-point tracking.

`SeededTracker` implements the `PointTracker` protocol on top of one primitive that a backend
supplies, `propagate`: follow some points from one user-placed frame over a range of frames.
Everything else lives here so that every backend behaves the same way:

* **Multi-seed merge.** Every frame holding a user-placed value for a point is a hard constraint.
  Each seed is propagated both ways, but only as far as the midpoint to the neighbouring seed plus
  half the blend window. On each frame the value from the nearest seed (in time; ties go to the
  earlier one) wins. Around the midpoint between two seeds the two tracks are linearly blended
  over `blend_frames` (default 6) frames, so the point does not pop when ownership changes.
* **Occlusion and gap handling.** A frame on which a point has confidence 0.0 (lost, or outside
  the character mask) is filled by linear interpolation between the nearest confident frames on
  both sides and keeps confidence 0.0. A gap longer than `max_gap` (default 24) frames holds the
  last confident value instead, and a warning naming the point and the frames is logged.
  A gap at the start or end of the shot also holds the nearest confident value.

Seeds are per point name: a frame may seed only some of the names.
"""

import logging
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from thunkin.errors import UserInputError
from thunkin.types import FrameSource, Mask

log = logging.getLogger("thunkin.track")

XYC = tuple[float, float, float]
Seeds = dict[int, dict[str, tuple[float, float]]]
Tracks = dict[int, dict[str, XYC]]


@dataclass
class TrackWarnings:
    """Warnings collected during one `track` call (also sent to the `thunkin.track` logger)."""

    messages: list[str] = field(default_factory=list)

    def add(self, message: str) -> None:
        self.messages.append(message)
        log.warning(message)


def _ranges(frames: list[int], seeds_for_name: list[int], blend: int) -> dict[int, tuple[int, int]]:
    """Frame range each seed of one name must propagate over (inclusive)."""
    first, last = frames[0], frames[-1]
    half = blend // 2 + 1
    out: dict[int, tuple[int, int]] = {}
    for i, s in enumerate(seeds_for_name):
        lo = first if i == 0 else (seeds_for_name[i - 1] + s) // 2 - half
        hi = last if i == len(seeds_for_name) - 1 else (s + seeds_for_name[i + 1]) // 2 + half
        out[s] = (max(first, lo), min(last, hi))
    return out


def blend_weight(t: int, a: int, b: int, blend: int) -> float:
    """Weight of seed `b`'s track at frame t, for consecutive seeds a < b of one name.

    0 up to the blend window around the midpoint, 1 after it, linear in between. The window is
    `blend` frames wide; the midpoint (a + b) / 2 is its centre.
    """
    mid = (a + b) / 2.0
    if blend <= 0:
        return 0.0 if t < mid else 1.0
    start = mid - blend / 2.0
    return float(np.clip((t - start + 0.5) / blend, 0.0, 1.0))


def merge_seed_tracks(
    frames: list[int], name_tracks: dict[int, dict[int, XYC]], blend: int = 6
) -> dict[int, XYC]:
    """Merge the propagated tracks of one point from several seeds into one track.

    `name_tracks[seed_frame][t] = (x, y, confidence)`. Seeds themselves are returned with
    confidence 1.0 and their user-placed position (callers put it into the track).
    """
    seeds = sorted(name_tracks)
    out: dict[int, XYC] = {}
    for t in frames:
        if len(seeds) == 1:
            out[t] = name_tracks[seeds[0]][t]
            continue
        # consecutive seeds a < b around t
        b_idx = next((i for i, s in enumerate(seeds) if s > t), len(seeds))
        if b_idx == 0:
            out[t] = name_tracks[seeds[0]][t]
            continue
        if b_idx == len(seeds):
            out[t] = name_tracks[seeds[-1]][t]
            continue
        a, b = seeds[b_idx - 1], seeds[b_idx]
        if t in (a, b):
            out[t] = name_tracks[t][t]
            continue
        w = blend_weight(t, a, b, blend)
        pa, pb = name_tracks[a].get(t), name_tracks[b].get(t)
        if pa is None or w >= 1.0:
            out[t] = pb  # type: ignore[assignment]
        elif pb is None or w <= 0.0:
            out[t] = pa
        elif pa[2] <= 0.0:
            out[t] = pb
        elif pb[2] <= 0.0:
            out[t] = pa
        else:
            out[t] = (
                (1 - w) * pa[0] + w * pb[0],
                (1 - w) * pa[1] + w * pb[1],
                (1 - w) * pa[2] + w * pb[2],
            )
    return out


def fill_gaps(
    frames: list[int],
    track: dict[int, XYC],
    name: str,
    *,
    max_gap: int = 24,
    warnings: TrackWarnings | None = None,
) -> dict[int, XYC]:
    """Replace confidence-0 frames by interpolation (short gaps) or hold-last (long gaps).

    Filled frames keep confidence 0.0. Frames with confidence > 0 are untouched.
    """
    warnings = warnings if warnings is not None else TrackWarnings()
    conf = [t for t in frames if track[t][2] > 0.0]
    if not conf:
        warnings.add(f"point '{name}': never confidently tracked; holding the user-placed value")
        return {t: (track[t][0], track[t][1], 0.0) for t in frames}
    out = dict(track)
    i = 0
    n = len(frames)
    while i < n:
        t = frames[i]
        if track[t][2] > 0.0:
            i += 1
            continue
        j = i
        while j < n and track[frames[j]][2] <= 0.0:
            j += 1
        gap = frames[i:j]
        left = frames[i - 1] if i > 0 else None
        right = frames[j] if j < n else None
        if left is not None and right is not None and len(gap) <= max_gap:
            lx, ly, _ = track[left]
            rx, ry, _ = track[right]
            for t in gap:
                u = (t - left) / (right - left)
                out[t] = (lx + u * (rx - lx), ly + u * (ry - ly), 0.0)
        else:
            src = track[left] if left is not None else track[right]  # type: ignore[index]
            for t in gap:
                out[t] = (src[0], src[1], 0.0)
            if len(gap) > max_gap or left is None or right is None:
                where = (
                    "before the first confident frame"
                    if left is None
                    else "after the last confident frame"
                    if right is None
                    else f"longer than {max_gap} frames"
                )
                warnings.add(
                    f"point '{name}': not confidently tracked on frames {gap[0]}-{gap[-1]} "
                    f"({len(gap)} frames, {where}); holding the last confident value"
                )
        i = j
    return out


class SeededTracker(ABC):
    """Base class: subclasses implement `propagate`; `track` is the shared merge and gap fill."""

    name = "base"
    blend_frames = 6
    max_gap = 24

    def __init__(self) -> None:
        self.warnings = TrackWarnings()

    @abstractmethod
    def propagate(
        self,
        frames: FrameSource,
        mask: dict[int, Mask] | None,
        seed_frame: int,
        points: dict[str, tuple[float, float]],
        first: int,
        last: int,
    ) -> dict[int, dict[str, XYC]]:
        """Follow `points` (placed on `seed_frame`) over frames first..last, both directions.

        Returns `{t: {name: (x, y, confidence)}}` for every t in [first, last] (the seed frame
        included, with the given position and confidence 1.0). Confidence 0.0 means lost.
        """

    def reset(self) -> None:  # noqa: B027
        """Called at the start of every `track` call; drop per-call caches here."""

    def params(self) -> dict:
        return {"blend_frames": self.blend_frames, "max_gap": self.max_gap}

    def track(
        self,
        frames: FrameSource,
        seeds: Seeds,
        mask: dict[int, Mask] | None = None,
        *,
        progress: Callable[[str], None] | None = None,
    ) -> Tracks:
        self.warnings = TrackWarnings()
        self.reset()
        span = frames.frame_range()
        ts = list(range(span.start_frame, span.end_frame + 1))
        seeds = {
            int(k): {n: (float(p[0]), float(p[1])) for n, p in v.items()} for k, v in seeds.items()
        }
        for f in seeds:
            if not span.start_frame <= f <= span.end_frame:
                raise UserInputError(
                    f"seed frame {f} is outside shot {span.shot_id} "
                    f"[{span.start_frame}, {span.end_frame}]"
                )
        names: list[str] = []
        for f in sorted(seeds):
            for n in seeds[f]:
                if n not in names:
                    names.append(n)
        if not names:
            raise UserInputError("no seed points given")

        # per name: seed frames; group names by identical seed-frame sets so they share work
        per_name: dict[str, dict[int, dict[int, XYC]]] = {n: {} for n in names}
        seed_frames = sorted(seeds)
        by_frame_ranges: dict[int, tuple[int, int]] = {}
        for n in names:
            sf = [f for f in seed_frames if n in seeds[f]]
            for s, rng in _ranges(ts, sf, self.blend_frames).items():
                lo, hi = by_frame_ranges.get(s, (rng[0], rng[1]))
                by_frame_ranges[s] = (min(lo, rng[0]), max(hi, rng[1]))
        for s in seed_frames:
            lo, hi = by_frame_ranges[s]
            if progress:
                progress(f"propagating from frame {s} over {lo}-{hi}")
            res = self.propagate(frames, mask, s, seeds[s], lo, hi)
            for n in seeds[s]:
                per_name[n][s] = {t: res[t][n] for t in res if n in res[t]}
                per_name[n][s][s] = (*seeds[s][n], 1.0)

        out: Tracks = {t: {} for t in ts}
        for n in names:
            sf = sorted(per_name[n])
            # frames a seed did not cover (outside its range) fall back to hold of the seed value
            for s in sf:
                for t in ts:
                    per_name[n][s].setdefault(t, (*seeds[s][n], 0.0))
            merged = merge_seed_tracks(ts, per_name[n], self.blend_frames)
            for s in sf:  # seeds are hard constraints
                merged[s] = (*seeds[s][n], 1.0)
            merged = fill_gaps(ts, merged, n, max_gap=self.max_gap, warnings=self.warnings)
            for t in ts:
                x, y, c = merged[t]
                out[t][n] = (float(x), float(y), float(min(1.0, max(0.0, c))))
        return out
