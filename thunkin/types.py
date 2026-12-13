"""Shared types and backend Protocols. Binding contract: docs/ARCHITECTURE.md section 5."""

from dataclasses import dataclass
from typing import Iterator, Protocol, Sequence  # noqa: UP035

import numpy as np

Frame = np.ndarray  # HxWx3 uint8 RGB
Mask = np.ndarray  # HxW uint8, values 0 or 255
Layer = np.ndarray  # HxWx4 uint8 RGBA, full-frame canvas


@dataclass(frozen=True)
class PointPrompt:
    frame: int
    x: int
    y: int
    label: int  # label 1 positive, 0 negative


@dataclass(frozen=True)
class ShotSpan:
    shot_id: str
    start_frame: int
    end_frame: int  # inclusive


class FrameSource(Protocol):
    """Random-access, read-only view of a shot's frames by global index."""

    def __len__(self) -> int: ...
    def frame_range(self) -> ShotSpan: ...
    def get(self, frame_index: int) -> Frame: ...
    def iter(self) -> Iterator[tuple[int, Frame]]: ...


class ShotDetector(Protocol):
    def detect(self, frames: FrameSource, *, min_shot_frames: int = 12) -> list[ShotSpan]: ...


class Segmenter(Protocol):
    name: str

    def segment(self, frames: FrameSource, prompts: Sequence[PointPrompt]) -> dict[int, Mask]:
        """Returns a mask for EVERY frame in `frames`, keyed by global index. Absent character → zero mask."""


class PlateBuilder(Protocol):
    name: str

    def build(
        self, frames: FrameSource, holes: dict[int, Mask], *, margin_px: int = 6
    ) -> dict[int, Frame]:
        """Fills `holes` (already dilated by the caller by margin_px). Returns full frames. Pixels outside the hole are returned unchanged."""


class PointTracker(Protocol):
    name: str

    def track(
        self,
        frames: FrameSource,
        seeds: dict[int, dict[str, tuple[float, float]]],
        mask: dict[int, Mask] | None = None,
    ) -> dict[int, dict[str, tuple[float, float, float]]]:
        """seeds[frame][name] = (x, y). Returns [x, y, confidence] for every frame and every name."""


@dataclass
class TransformContext:
    shot: ShotSpan
    masks: dict[int, Mask]  # original character masks for the whole shot (for anchors/smoothing)
    tracks: dict | None  # control_points.json content, Phase 2
    params: dict  # the operation dict from edit.json
    width: int
    height: int


class LayerTransform(Protocol):
    name: str

    def apply(
        self, frame_index: int, layer: Layer, shadow: Layer | None, context: "TransformContext"
    ) -> tuple[Layer, Layer | None]:
        """Returns full-frame RGBA layers. Must be deterministic given identical inputs."""


class Cleaner(Protocol):
    name: str

    def clean(
        self, frames: dict[int, Frame], region: dict[int, Mask], *, strength: float
    ) -> dict[int, Frame]:
        """Pixels outside `region` must be returned unchanged."""
