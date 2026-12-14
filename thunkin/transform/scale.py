"""Uniform scale about a temporally smoothed anchor (ARCHITECTURE section 6), backend ``affine``.

For each frame, with pivot p (see `anchor.AnchorTrack.pivot`) and factor f:

    T = translate(p) . scale(f) . translate(-p)        x_out = p + f * (x_src - p)

T is applied in *source* coordinates and the result is drawn on a full-frame transparent canvas;
whatever falls outside the frame is clipped, never shifted back in. The shadow layer uses the
same T, so it stays attached to the feet.

Resampling (premultiplied alpha, so transparent pixels never bleed dark fringes into the edge):
- f > 1: `cv2.warpAffine` with Lanczos (8x8) directly from the cropped layer to the canvas.
- f < 1: `cv2.resize` with area averaging (anti-aliased reduction), then the small residual
  affine (scale = f / achieved resize ratio, about 1, plus translation) with bilinear warp.
- f = 1: the layer is returned unchanged (bit-exact).
Deterministic: no randomness; OpenCV's warp and resize are deterministic for fixed inputs.
"""

from __future__ import annotations

import logging
from typing import Any

import cv2
import numpy as np

from thunkin import registry
from thunkin.errors import ContractError
from thunkin.transform.anchor import AnchorTrack, compute_anchors
from thunkin.types import Layer, TransformContext

log = logging.getLogger("thunkin.transform")

PAD = 4  # transparent border around the crop so the resampling kernels see the edge


def _premultiply(rgba: np.ndarray) -> np.ndarray:
    out = rgba.astype(np.float32)
    out[..., :3] *= out[..., 3:4] / 255.0
    return out


def _unpremultiply(pm: np.ndarray) -> np.ndarray:
    # Divide by the *unclipped* alpha: Lanczos overshoot (ringing) is the same in the
    # premultiplied colour and in alpha, so the ratio stays the true colour; clipping alpha first
    # would brighten flat fills next to the edge.
    a_raw = pm[..., 3]
    a8 = np.rint(np.clip(a_raw, 0.0, 255.0)).astype(np.uint8)
    rgb = np.zeros(pm.shape[:2] + (3,), np.float32)
    ok = (a8 > 0) & (a_raw > 0)
    rgb[ok] = pm[..., :3][ok] * (255.0 / a_raw[ok][:, None])
    out = np.empty(pm.shape[:2] + (4,), np.uint8)
    out[..., :3] = np.rint(np.clip(rgb, 0.0, 255.0)).astype(np.uint8)
    out[..., 3] = a8
    out[~ok] = 0
    return out


def scale_layer(
    layer: Layer, factor: float, pivot: tuple[float, float], width: int, height: int
) -> Layer:
    """Scale a full-frame RGBA layer by `factor` about `pivot` onto a full-frame canvas."""
    if layer.dtype != np.uint8 or layer.shape != (height, width, 4):
        raise ContractError(
            f"layer must be uint8 {(height, width, 4)}, got {layer.dtype} {layer.shape}"
        )
    if factor <= 0:
        raise ContractError(f"scale factor must be positive, got {factor}")
    ys, xs = np.nonzero(layer[..., 3])
    if len(xs) == 0:
        return np.zeros_like(layer)
    if factor == 1.0:
        return layer.copy()
    # crop with a transparent border (crop coordinates u = x - cx0, v = y - cy0)
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    crop = np.zeros((y1 - y0 + 2 * PAD, x1 - x0 + 2 * PAD, 4), np.uint8)
    crop[PAD:-PAD, PAD:-PAD] = layer[y0:y1, x0:x1]
    cx0, cy0 = x0 - PAD, y0 - PAD
    px, py = pivot
    pm = _premultiply(crop)
    if factor > 1.0:
        m = np.array(
            [[factor, 0.0, factor * (cx0 - px) + px], [0.0, factor, factor * (cy0 - py) + py]],
            np.float64,
        )
        out = cv2.warpAffine(
            pm, m, (width, height), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_CONSTANT
        )
    else:
        h, w = pm.shape[:2]
        nw, nh = max(1, int(round(w * factor))), max(1, int(round(h * factor)))
        small = cv2.resize(pm, (nw, nh), interpolation=cv2.INTER_AREA)
        sx, sy = nw / w, nh / h
        # resized pixel i (centre) <-> crop coordinate (i + 0.5) / s - 0.5
        m = np.array(
            [
                [factor / sx, 0.0, factor * (0.5 / sx - 0.5 + cx0 - px) + px],
                [0.0, factor / sy, factor * (0.5 / sy - 0.5 + cy0 - py) + py],
            ],
            np.float64,
        )
        out = cv2.warpAffine(
            small, m, (width, height), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT
        )
    return _unpremultiply(out)


@registry.register("transform", "affine")
class ScaleTransform:
    """`LayerTransform` for the ``scale`` operation (affine warp about the smoothed anchor).

    Anchors depend on the whole shot, so they are computed once per `TransformContext` (on the
    first `apply`) and reused for the remaining frames of that context.
    """

    name = "affine"

    def __init__(self, *, camera_dy: dict[int, float] | None = None) -> None:
        # camera_dy: per-frame vertical camera offset (plate stage's camera analysis); used only
        # by the ``ground`` anchor, so the ground row follows a tilting camera
        self.camera_dy = camera_dy
        self._ctx: TransformContext | None = None
        self._track: AnchorTrack | None = None

    @staticmethod
    def check_params(params: dict[str, Any]) -> None:
        if params.get("type") != "scale":
            raise ContractError(
                f"transform 'affine' applies only 'scale' operations, got {params.get('type')!r}"
            )

    def anchors(self, context: TransformContext) -> AnchorTrack:
        if self._ctx is not context or self._track is None:
            self.check_params(context.params)
            p = context.params
            self._track = compute_anchors(
                context.masks,
                mode=p.get("anchor", "feet"),
                smoothing_frames=int(p.get("smoothing_frames", 7)),
                anchor_point=p.get("anchor_point"),
                width=context.width,
                height=context.height,
                shot_id=context.shot.shot_id,
                camera_dy=self.camera_dy,
            )
            self._ctx = context
            for w in self._track.warnings:
                log.warning(w)
        return self._track

    def apply(
        self, frame_index: int, layer: Layer, shadow: Layer | None, context: TransformContext
    ) -> tuple[Layer, Layer | None]:
        track = self.anchors(context)
        factor = float(context.params["factor"])
        w, h = context.width, context.height
        pivot = track.pivot(frame_index)
        if pivot is None:
            # no anchor anywhere in the shot: nothing of the character to scale
            out = np.zeros((h, w, 4), np.uint8)
            return out, (None if shadow is None else shadow.copy())
        out = scale_layer(layer, factor, pivot, w, h)
        sh = None if shadow is None else scale_layer(shadow, factor, pivot, w, h)
        return out, sh
