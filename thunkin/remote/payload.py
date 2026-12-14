"""Payload packing: a shot's cropped character data in, full-frame RGBA layers out.

Only crops leave the machine: each layer is cut to the bounding box of its alpha (the same rule
as `Project.write_layers`) and stored as a lossless PNG with its offset. Never the full frame,
the plate or the background.

Layers archive (`thunkin-layers/1`, a deterministic zip):

    meta.json                {"format", "width", "height", "frames": [...], "kinds": [...]}
    index.json               {"character": {"<frame>": [x0, y0, w, h]}, "shadow": {...}}
    character/%06d.png       RGBA crop (alpha = hard mask)
    shadow/%06d.png          RGBA crop, only when the shot has a shadow
    mask/%06d.png            optional: 0/255 crop of the character mask, same box as character
    control_points.json      optional: WP-09 `tracked` points for these frames (global pixels)

An empty layer is a 1x1 transparent PNG at [0, 0, 1, 1]. Results use the same format; their
boxes may differ from the input (a regenerated silhouette can grow) and may reach past the frame
edge, which is clipped on unpacking.

Stdlib, numpy and Pillow only, so the same module runs inside the provider's container.
"""

from __future__ import annotations

import io
import json
from typing import Any

import numpy as np
from PIL import Image

from thunkin.remote.archive import canonical_json, read_archive, write_archive

FORMAT = "thunkin-layers/1"
KINDS = ("character", "shadow")


class PayloadError(ValueError):
    """A layers archive is malformed."""


def _png(arr: np.ndarray, mode: str) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(arr, mode).save(buf, format="PNG", compress_level=6)
    return buf.getvalue()


def _decode(data: bytes, mode: str) -> np.ndarray:
    with Image.open(io.BytesIO(data)) as im:
        return np.array(im.convert(mode), dtype=np.uint8)


def crop_layer(layer: np.ndarray) -> tuple[np.ndarray, list[int]]:
    """Cut a full-frame RGBA layer to its alpha bounding box; empty -> 1x1 at [0, 0, 1, 1]."""
    ys, xs = np.nonzero(layer[..., 3])
    if len(ys) == 0:
        return np.zeros((1, 1, 4), np.uint8), [0, 0, 1, 1]
    x0, y0, x1, y1 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
    return np.ascontiguousarray(layer[y0:y1, x0:x1]), [x0, y0, x1 - x0, y1 - y0]


def pack_crops(
    crops: dict[str, dict[int, tuple[np.ndarray, list[int]]]],
    *,
    width: int,
    height: int,
    masks: dict[int, np.ndarray] | None = None,
    control_points: dict[str, Any] | None = None,
) -> bytes:
    """Pack already-cropped RGBA layers {kind: {frame: (crop, box)}} into a layers archive."""
    frames = sorted({f for per in crops.values() for f in per})
    members: dict[str, bytes] = {}
    index: dict[str, dict[str, list[int]]] = {}
    for kind, per in crops.items():
        if kind not in KINDS:
            raise PayloadError(f"unknown layer kind {kind!r}")
        if sorted(per) != frames:
            raise PayloadError(f"layer kind {kind!r} does not cover every frame")
        index[kind] = {}
        for f in frames:
            crop, box = per[f]
            if crop.dtype != np.uint8 or crop.ndim != 3 or crop.shape[2] != 4:
                raise PayloadError(f"{kind} frame {f}: crop must be uint8 RGBA")
            if list(crop.shape[:2]) != [box[3], box[2]]:
                raise PayloadError(f"{kind} frame {f}: crop size does not match its box")
            members[f"{kind}/{f:06d}.png"] = _png(crop, "RGBA")
            index[kind][str(f)] = [int(v) for v in box]
    if masks is not None:
        for f in frames:
            x0, y0, w, h = index["character"][str(f)]
            m = masks[f][y0 : y0 + h, x0 : x0 + w]
            if m.shape != (h, w):
                m = np.zeros((h, w), np.uint8)
            members[f"mask/{f:06d}.png"] = _png(np.ascontiguousarray(m), "L")
    if control_points is not None:
        tracked = control_points.get("tracked", {})
        members["control_points.json"] = canonical_json(
            {
                "names": control_points.get("names", []),
                "tracked": {str(f): tracked[str(f)] for f in frames if str(f) in tracked},
            }
        )
    meta = {
        "format": FORMAT,
        "width": int(width),
        "height": int(height),
        "frames": frames,
        "kinds": sorted(crops),
        "has_masks": masks is not None,
    }
    members["meta.json"] = canonical_json(meta)
    members["index.json"] = canonical_json(index)
    return write_archive(members)


def pack_layers(
    character: dict[int, np.ndarray],
    shadow: dict[int, np.ndarray] | None = None,
    *,
    masks: dict[int, np.ndarray] | None = None,
    control_points: dict[str, Any] | None = None,
) -> bytes:
    """Crop full-frame RGBA layers and pack them. The shadow kind is left out when `shadow` is
    None or every shadow layer is fully transparent (nothing to send)."""
    if not character:
        raise PayloadError("no frames to pack")
    first = next(iter(character.values()))
    height, width = first.shape[:2]
    crops: dict[str, dict[int, tuple[np.ndarray, list[int]]]] = {
        "character": {f: crop_layer(a) for f, a in character.items()}
    }
    if shadow is not None and any(a[..., 3].any() for a in shadow.values()):
        crops["shadow"] = {f: crop_layer(shadow[f]) for f in character}
    return pack_crops(
        crops, width=width, height=height, masks=masks, control_points=control_points
    )


Crops = dict[str, dict[int, tuple[np.ndarray, list[int]]]]


def read_layers_archive(data: bytes) -> tuple[dict[str, Any], Crops, dict[str, bytes]]:
    """Decode a layers archive: (meta, {kind: {frame: (crop, box)}}, all members)."""
    try:
        members = read_archive(data)
        meta = json.loads(members["meta.json"])
        index = json.loads(members["index.json"])
    except (KeyError, ValueError) as exc:
        raise PayloadError(f"malformed layers archive ({type(exc).__name__})") from None
    if meta.get("format") != FORMAT:
        raise PayloadError(f"unsupported layers format {meta.get('format')!r}")
    out: dict[str, dict[int, tuple[np.ndarray, list[int]]]] = {}
    for kind in meta["kinds"]:
        if kind not in KINDS:
            raise PayloadError(f"unknown layer kind {kind!r}")
        out[kind] = {}
        for f in meta["frames"]:
            box = index[kind][str(f)]
            crop = _decode(members[f"{kind}/{int(f):06d}.png"], "RGBA")
            if list(crop.shape[:2]) != [box[3], box[2]]:
                raise PayloadError(f"{kind} frame {f}: PNG size does not match its box")
            out[kind][int(f)] = (crop, [int(v) for v in box])
    return meta, out, members


def place(crop: np.ndarray, box: list[int], width: int, height: int) -> np.ndarray:
    """Put a crop on a full-frame transparent canvas at `box`, clipping at the frame edge."""
    canvas = np.zeros((height, width, 4), np.uint8)
    x0, y0, w, h = box
    cx0, cy0 = max(0, x0), max(0, y0)
    cx1, cy1 = min(width, x0 + w), min(height, y0 + h)
    if cx1 > cx0 and cy1 > cy0:
        canvas[cy0:cy1, cx0:cx1] = crop[cy0 - y0 : cy1 - y0, cx0 - x0 : cx1 - x0]
    return canvas


def unpack_layers(
    data: bytes, *, width: int, height: int, frames: list[int] | None = None
) -> dict[str, dict[int, np.ndarray]]:
    """Layers archive -> {kind: {frame: full-frame RGBA}}. A missing shadow kind gives fully
    transparent shadow layers. With `frames`, every listed frame must be present."""
    meta, crops, _ = read_layers_archive(data)
    want = sorted(frames) if frames is not None else sorted(int(f) for f in meta["frames"])
    out: dict[str, dict[int, np.ndarray]] = {}
    for kind in KINDS:
        per = crops.get(kind)
        out[kind] = {}
        for f in want:
            if per is None:
                out[kind][f] = np.zeros((height, width, 4), np.uint8)
            elif f not in per:
                raise PayloadError(f"result has no {kind} layer for frame {f}")
            else:
                crop, box = per[f]
                out[kind][f] = place(crop, box, width, height)
    return out


def unpack_to_project(
    data: bytes, project: Any, shot_id: str, char_id: str, edit_id: str
) -> dict[str, dict[int, np.ndarray]]:
    """Write a result layers archive as `edits/<edit_id>/transformed/{character,shadow}/` via
    `Project.write_full_layers` (every frame of the shot). Returns the layers."""
    span = project.shot(shot_id)
    frames = list(range(span.start_frame, span.end_frame + 1))
    layers = unpack_layers(data, width=project.width, height=project.height, frames=frames)
    for kind in KINDS:
        project.write_full_layers(shot_id, char_id, edit_id, layers[kind], kind=kind)
    return layers


def pack_shot(
    project: Any,
    shot_id: str,
    char_id: str,
    *,
    include_masks: bool = False,
    include_skeleton: bool = False,
) -> bytes:
    """Pack a shot's cropped character (and shadow) layers from `layers/` (written by the
    transform stage's layer extraction), plus optional masks and WP-09 skeleton."""
    character = project.read_layers(shot_id, char_id, kind="character")
    shadow = None
    if project.layers_dir(shot_id, char_id, "shadow").is_dir():
        shadow = project.read_layers(shot_id, char_id, kind="shadow")
    masks = project.read_masks(shot_id, char_id) if include_masks else None
    cps = None
    if include_skeleton:
        path = project.control_points_path(shot_id, char_id)
        if path.is_file():
            cps = project.read_doc("control_points", path)
    return pack_layers(character, shadow, masks=masks, control_points=cps)
