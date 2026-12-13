"""Multi-prompt-frame propagation plan and the merge rule shared by every backend.

Merge rule ("nearest prompted frame"): let p_1 < ... < p_k be the frames that carry prompts. Frame
t takes its mask from the propagation that started at the prompted frame nearest to t,
    owner(t) = argmin_i |t - p_i|, ties going to the EARLIER prompted frame.
Each prompted frame therefore owns a contiguous run of frames around it: propagation runs
backward from p_i to the first frame it owns and forward to the last one. Every frame is
computed exactly once, and a corrective prompt on frame 60 takes over every frame that is
closer to 60 than to the earlier prompt on frame 12 (here: frames 37 onward).
"""

from collections.abc import Sequence
from dataclasses import dataclass

from thunkin.errors import UserInputError
from thunkin.types import PointPrompt, ShotSpan


@dataclass(frozen=True)
class Run:
    """Propagation from one prompted frame over the frames it owns (inclusive bounds)."""

    prompt_frame: int
    first: int
    last: int
    prompts: tuple[PointPrompt, ...]

    def forward(self) -> range:
        """Frames after the prompted frame, in propagation order."""
        return range(self.prompt_frame + 1, self.last + 1)

    def backward(self) -> range:
        """Frames before the prompted frame, in propagation order (descending)."""
        return range(self.prompt_frame - 1, self.first - 1, -1)


def group_prompts(prompts: Sequence[PointPrompt]) -> dict[int, tuple[PointPrompt, ...]]:
    groups: dict[int, list[PointPrompt]] = {}
    for p in prompts:
        groups.setdefault(p.frame, []).append(p)
    return {f: tuple(groups[f]) for f in sorted(groups)}


def owner(t: int, prompt_frames: Sequence[int]) -> int:
    """The prompted frame whose propagation provides frame t's mask (ties -> earlier)."""
    return min(prompt_frames, key=lambda p: (abs(t - p), p))


def plan(span: ShotSpan, prompts: Sequence[PointPrompt]) -> list[Run]:
    """Split the shot into runs, one per prompted frame, by the nearest-prompted-frame rule."""
    if not prompts:
        raise UserInputError(f"shot {span.shot_id}: no prompts given")
    check_prompts(span, prompts)
    if not any(p.label == 1 for p in prompts):
        raise UserInputError(f"shot {span.shot_id}: at least one positive click (label 1) needed")
    groups = group_prompts(prompts)
    frames = list(groups)
    runs = []
    for i, p in enumerate(frames):
        first = span.start_frame if i == 0 else (frames[i - 1] + p) // 2 + 1
        last = span.end_frame if i == len(frames) - 1 else (p + frames[i + 1]) // 2
        runs.append(Run(p, first, last, groups[p]))
    return runs


def check_prompts(
    span: ShotSpan,
    prompts: Sequence[PointPrompt],
    size: tuple[int, int] | None = None,
) -> None:
    """Raise UserInputError for prompts outside the shot or (if `size`=(w, h) given) the frame."""
    for p in prompts:
        if not span.start_frame <= p.frame <= span.end_frame:
            raise UserInputError(
                f"click on frame {p.frame} is outside shot {span.shot_id} "
                f"[{span.start_frame}, {span.end_frame}]"
            )
        if p.label not in (0, 1):
            raise UserInputError(f"click label must be 0 or 1, got {p.label}")
        if size is not None and not (0 <= p.x < size[0] and 0 <= p.y < size[1]):
            raise UserInputError(
                f"click ({p.x}, {p.y}) on frame {p.frame} is outside the {size[0]}x{size[1]} frame"
            )
