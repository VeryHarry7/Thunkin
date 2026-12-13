"""Read-only frame access over a directory of 6-digit PNGs."""

from collections import OrderedDict
from collections.abc import Iterator
from pathlib import Path

import numpy as np
from PIL import Image

from thunkin.errors import ContractError
from thunkin.types import Frame, ShotSpan


def frame_name(index: int) -> str:
    """Canonical file name for a global frame index."""
    return f"{index:06d}.png"


class DirFrameSource:
    """FrameSource over `source/frames`, restricted to a span, with an LRU cache.

    Returned arrays are marked read-only; copy before modifying.
    """

    def __init__(self, frames_dir: str | Path, span: ShotSpan, *, cache_size: int = 32) -> None:
        self._dir = Path(frames_dir)
        self._span = span
        self._cache: OrderedDict[int, Frame] = OrderedDict()
        self._cache_size = max(1, cache_size)

    def __len__(self) -> int:
        return self._span.end_frame - self._span.start_frame + 1

    def frame_range(self) -> ShotSpan:
        return self._span

    def get(self, frame_index: int) -> Frame:
        if not self._span.start_frame <= frame_index <= self._span.end_frame:
            raise IndexError(
                f"frame {frame_index} outside {self._span.shot_id} "
                f"[{self._span.start_frame}, {self._span.end_frame}]"
            )
        cached = self._cache.get(frame_index)
        if cached is not None:
            self._cache.move_to_end(frame_index)
            return cached
        path = self._dir / frame_name(frame_index)
        if not path.is_file():
            raise ContractError(f"missing frame file: {path}")
        with Image.open(path) as im:
            arr = np.array(im.convert("RGB"), dtype=np.uint8)
        arr.flags.writeable = False
        self._cache[frame_index] = arr
        if len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)
        return arr

    def iter(self) -> Iterator[tuple[int, Frame]]:
        for i in range(self._span.start_frame, self._span.end_frame + 1):
            yield i, self.get(i)
