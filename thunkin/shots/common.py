"""Helpers shared by the shot-detection backends."""

from collections.abc import Iterable

from thunkin.types import FrameSource, ShotSpan


def spans_from_cuts(frames: FrameSource, cuts: Iterable[int]) -> list[ShotSpan]:
    """Turn cut frames into contiguous shots covering the whole source.

    A cut at global index `k` means the new shot starts at `k` (the cut lies between `k-1` and
    `k`); `end_frame` is inclusive. Cuts outside `(start, end]` and duplicates are ignored.
    """
    rng = frames.frame_range()
    starts = [rng.start_frame]
    starts += sorted({int(c) for c in cuts if rng.start_frame < int(c) <= rng.end_frame})
    spans = []
    for n, start in enumerate(starts):
        end = starts[n + 1] - 1 if n + 1 < len(starts) else rng.end_frame
        spans.append(ShotSpan(f"s{n:03d}", start, end))
    return spans


def enforce_min_shot_frames(
    scored: dict[int, float], first: int, last: int, min_shot_frames: int
) -> list[int]:
    """Greedy pruning of candidate cuts so every shot has at least `min_shot_frames` frames.

    `scored` maps candidate cut frame -> strength. Strongest candidates are accepted first; a
    candidate is dropped if it would create a shot shorter than the minimum on either side.
    """
    accepted: list[int] = []
    for cut, _ in sorted(scored.items(), key=lambda kv: (-kv[1], kv[0])):
        if cut - first < min_shot_frames or last - cut + 1 < min_shot_frames:
            continue
        if any(abs(cut - a) < min_shot_frames for a in accepted):
            continue
        accepted.append(cut)
    return sorted(accepted)
