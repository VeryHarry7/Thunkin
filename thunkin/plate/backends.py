"""PlateBuilder backends: `median`, `aligned_median`, `telea` and the default `median+telea`.

All backends implement `thunkin.types.PlateBuilder` exactly: `build(frames, holes, *, margin_px)`
fills the (already dilated) holes and returns a full frame for every frame of the shot; pixels
outside the hole are copied from the source unchanged.

Constructor kwargs shared by all backends:
- `camera`: a `CameraAnalysis` from `camera.analyse_camera`; the stage runner passes the one it
  computed so the analysis runs once. If omitted, backends that need it compute it themselves.
- `inpaint_radius`: neighbourhood radius in px for the Telea fallback (default 5).

After `build`, `stats` (dict) and `warnings` (list of str) describe what was done; the stage
runner copies them into `logs/plate.json`.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

import cv2
import numpy as np

from thunkin import registry
from thunkin.errors import ContractError, UserInputError
from thunkin.plate.camera import CameraAnalysis, analyse_camera
from thunkin.plate.mosaic import build_mosaic, crop, crop_mask, snap_offsets
from thunkin.types import Frame, FrameSource, Mask

log = logging.getLogger("thunkin.plate")


# ---- fallback inpainters (fill pixels never revealed) -----------------------------------------


def telea_fill(image: np.ndarray, mask: np.ndarray, radius: int = 5) -> np.ndarray:
    """OpenCV Telea inpainting of `mask` (bool) in an RGB uint8 image. Pixels outside `mask`
    are returned unchanged."""
    if not mask.any():
        return image.copy()
    bgr = cv2.cvtColor(np.ascontiguousarray(image), cv2.COLOR_RGB2BGR)
    filled = cv2.inpaint(bgr, mask.astype(np.uint8) * 255, radius, cv2.INPAINT_TELEA)
    out = image.copy()
    out[mask] = cv2.cvtColor(filled, cv2.COLOR_BGR2RGB)[mask]
    return out


FALLBACKS: dict[str, Callable[[np.ndarray, np.ndarray, int], np.ndarray]] = {"telea": telea_fill}


def _fallback(name: str) -> Callable[[np.ndarray, np.ndarray, int], np.ndarray]:
    if name not in FALLBACKS:
        raise UserInputError(f"unknown plate fallback '{name}'; available: {', '.join(FALLBACKS)}")
    return FALLBACKS[name]


# ---- helpers ----------------------------------------------------------------------------------


def _load(frames: FrameSource, holes: dict[int, Mask]) -> dict[int, Frame]:
    span = frames.frame_range()
    want = set(range(span.start_frame, span.end_frame + 1))
    if set(holes) != want:
        raise ContractError(
            f"plate holes must cover every frame of {span.shot_id} exactly "
            f"(missing {sorted(want - set(holes))[:5]}, unexpected {sorted(set(holes) - want)[:5]})"
        )
    out = {}
    for i, f in frames.iter():
        if holes[i].shape != f.shape[:2]:
            raise ContractError(f"hole {i}: shape {holes[i].shape} != frame {f.shape[:2]}")
        out[i] = np.array(f, dtype=np.uint8, copy=True)
    return out


def _compose(src: Frame, hole: Mask, fill: Frame) -> Frame:
    out = src.copy()
    m = hole > 0
    out[m] = fill[m]
    return out


class _PlateBase:
    name = "base"

    def __init__(self, *, camera: CameraAnalysis | None = None, inpaint_radius: int = 5) -> None:
        if inpaint_radius < 1:
            raise UserInputError("inpaint_radius must be >= 1")
        self.camera = camera
        self.inpaint_radius = inpaint_radius
        self.stats: dict = {}
        self.warnings: list[str] = []

    def params(self) -> dict:
        return {"inpaint_radius": self.inpaint_radius}

    def _camera(self, src: dict[int, Frame], holes: dict[int, Mask]) -> CameraAnalysis:
        if self.camera is None:
            self.camera = analyse_camera(src, holes)
        return self.camera


# ---- backends ---------------------------------------------------------------------------------


@registry.register("plate", "telea")
class TeleaPlate(_PlateBase):
    """Per-frame OpenCV Telea inpainting of the hole. No temporal information: the floor."""

    name = "telea"

    def build(
        self, frames: FrameSource, holes: dict[int, Mask], *, margin_px: int = 6
    ) -> dict[int, Frame]:
        src = _load(frames, holes)
        out = {}
        hole_px = 0
        for i, f in src.items():
            m = holes[i] > 0
            hole_px += int(m.sum())
            out[i] = _compose(f, holes[i], telea_fill(f, m, self.inpaint_radius))
        self.stats = {
            "reconstruction": "telea",
            "hole_px": hole_px,
            "reconstructed_px": 0,
            "inpainted_px": hole_px,
        }
        return out


class _MedianBase(_PlateBase):
    def __init__(
        self,
        *,
        camera: CameraAnalysis | None = None,
        inpaint_radius: int = 5,
        fallback: str = "telea",
        snap_px: float = 0.05,
    ) -> None:
        super().__init__(camera=camera, inpaint_radius=inpaint_radius)
        self.fallback = fallback
        self._fill = _fallback(fallback)
        if snap_px < 0 or snap_px >= 0.5:
            raise UserInputError("snap_px must be in [0, 0.5)")
        self.snap_px = snap_px

    def params(self) -> dict:
        return {**super().params(), "fallback": self.fallback, "snap_px": self.snap_px}

    def _reconstruct(
        self,
        src: dict[int, Frame],
        holes: dict[int, Mask],
        offsets: dict[int, tuple[float, float]],
        reconstruction: str,
    ) -> dict[int, Frame]:
        offsets = snap_offsets(offsets, self.snap_px)
        mos = build_mosaic(src, holes, offsets)
        unseen = ~mos.seen
        filled = self._fill(mos.image, unseen, self.inpaint_radius)
        h, w = next(iter(src.values())).shape[:2]
        out = {}
        hole_px = inpainted = 0
        fractional = 0
        for i, f in src.items():
            off = offsets[i]
            if off[0] != round(off[0]) or off[1] != round(off[1]):
                fractional += 1
            plate = crop(filled, off, mos.origin, h, w)
            m = holes[i] > 0
            hole_px += int(m.sum())
            inpainted += int((m & ~crop_mask(mos.seen, off, mos.origin, h, w)).sum())
            out[i] = _compose(f, holes[i], plate)
        self.stats = {
            "reconstruction": reconstruction,
            "fallback": self.fallback,
            "mosaic_size": [int(mos.image.shape[1]), int(mos.image.shape[0])],
            "mosaic_never_seen_px": int((unseen & mos.covered).sum()),
            "hole_px": hole_px,
            "reconstructed_px": hole_px - inpainted,
            "inpainted_px": inpainted,
            "fractional_offset_frames": fractional,
        }
        if hole_px and inpainted / hole_px > 0.05:
            self.warnings.append(
                f"{100 * inpainted / hole_px:.1f}% of hole pixels were never revealed by any "
                f"frame and were inpainted with '{self.fallback}'; expect a visible smear there"
            )
        return out


@registry.register("plate", "median")
class MedianPlate(_MedianBase):
    """Static-camera temporal median over frames where each pixel is outside the hole.

    Assumes a locked-off camera (offset 0 for every frame) whatever the camera analysis says.
    Pixels the character never uncovered are inpainted once on the median plate by the fallback,
    so the fill is identical in every frame (no flicker).
    """

    name = "median"

    def build(
        self, frames: FrameSource, holes: dict[int, Mask], *, margin_px: int = 6
    ) -> dict[int, Frame]:
        src = _load(frames, holes)
        return self._reconstruct(src, holes, {i: (0.0, 0.0) for i in src}, "median")


@registry.register("plate", "aligned_median")
class AlignedMedianPlate(_MedianBase):
    """Temporal median after aligning frames by their global translation (pans).

    Builds a wide mosaic, inpaints its never-seen pixels with the fallback, and crops it back per
    frame. Offsets within `snap_px` of an integer are snapped so that integer pans are copied
    bit-exactly; fractional offsets are resampled bicubically.
    """

    name = "aligned_median"

    def build(
        self, frames: FrameSource, holes: dict[int, Mask], *, margin_px: int = 6
    ) -> dict[int, Frame]:
        src = _load(frames, holes)
        cam = self._camera(src, holes)
        if cam.camera == "other":
            self.warnings.append(
                "camera analysis says 'other' (not a pure translation); aligned median may smear"
            )
        return self._reconstruct(src, holes, cam.offsets, "aligned_median")


@registry.register("plate", "median+telea")
class CompositePlate(_MedianBase):
    """Default strategy: reconstruct from other frames first, inpaint only the never-seen rest.

    `static` camera -> `median`; `pan` -> `aligned_median`; `other` -> per-frame fallback
    inpainting with a warning (no trustworthy alignment, so no temporal reconstruction).
    """

    name = "median+telea"

    def build(
        self, frames: FrameSource, holes: dict[int, Mask], *, margin_px: int = 6
    ) -> dict[int, Frame]:
        src = _load(frames, holes)
        cam = self._camera(src, holes)
        if cam.camera == "static":
            return self._reconstruct(src, holes, {i: (0.0, 0.0) for i in src}, "median")
        if cam.camera == "pan":
            return self._reconstruct(src, holes, cam.offsets, "aligned_median")
        self.warnings.append(
            "camera is 'other': no temporal reconstruction; every hole pixel is inpainted per "
            f"frame with '{self.fallback}' (expect a smeared, flickering plate)"
        )
        out = {}
        hole_px = 0
        for i, f in src.items():
            m = holes[i] > 0
            hole_px += int(m.sum())
            out[i] = _compose(f, holes[i], self._fill(f, m, self.inpaint_radius))
        self.stats = {
            "reconstruction": self.fallback,
            "fallback": self.fallback,
            "hole_px": hole_px,
            "reconstructed_px": 0,
            "inpainted_px": hole_px,
        }
        return out
