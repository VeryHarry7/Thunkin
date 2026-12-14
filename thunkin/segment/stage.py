"""The segment stage: prompts.json -> masks/{character,shadow,occluders/<id>}, logs/segment.json."""

import logging
import shutil
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

from thunkin import registry
from thunkin.errors import ContractError, UserInputError
from thunkin.io import ffmpeg
from thunkin.io.frames import frame_name
from thunkin.io.project import Project
from thunkin.io.stagelog import update_stage_log
from thunkin.segment.postprocess import PostProcess, postprocess
from thunkin.segment.prompts import load_prompts
from thunkin.segment.propagation import check_prompts
from thunkin.segment.shadow import (
    ShadowParams,
    character_height,
    filter_by_darkening,
    photometric_shadow,
    search_region,
)
from thunkin.types import FrameSource, Mask, PointPrompt, ShotSpan

log = logging.getLogger("thunkin.segment")

SHADOW_METHODS = ("auto", "backend", "photometric", "filter", "box")
"""How the shadow mask is made from the user's shadow clicks (see `run_segment`)."""


class _LazyFrames(Mapping[int, np.ndarray]):
    """Read-only frame mapping over a FrameSource, so long shots are not held in memory."""

    def __init__(self, frames: FrameSource) -> None:
        self._src = frames
        span = frames.frame_range()
        self._keys = range(span.start_frame, span.end_frame + 1)

    def __getitem__(self, t: int) -> np.ndarray:
        if t not in self._keys:
            raise KeyError(t)
        return self._src.get(t)

    def __iter__(self) -> Iterator[int]:
        return iter(self._keys)

    def __len__(self) -> int:
        return len(self._keys)


def shadow_box(
    char_mask: Mask, height: float, params: ShadowParams | None = None
) -> list[float] | None:
    """[x0, y0, x1, y1] of the shadow search region below and beside the feet, or None."""
    region = search_region(char_mask > 0, height, params or ShadowParams())
    ys, xs = np.nonzero(region)
    if xs.size == 0:
        return None
    return [float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max())]


def check_masks(masks: dict[int, Mask], span: ShotSpan, size: tuple[int, int], who: str) -> None:
    """Enforce the Segmenter contract: every frame, (H, W) uint8, values 0/255 only."""
    want = set(range(span.start_frame, span.end_frame + 1))
    if set(masks) != want:
        missing = sorted(want - set(masks))[:5]
        raise ContractError(f"{who}: masks must cover every frame of {span.shot_id} ({missing}...)")
    w, h = size
    for i, m in masks.items():
        if not isinstance(m, np.ndarray) or m.dtype != np.uint8 or m.shape != (h, w):
            got = getattr(m, "dtype", type(m)), getattr(m, "shape", None)
            raise ContractError(f"{who}: mask {i} must be uint8 {(h, w)}, got {got}")
        if not np.isin(m, (0, 255)).all():
            raise ContractError(f"{who}: mask {i} has values other than 0 and 255")


def _ranges(frames: Sequence[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for f in frames:
        if out and f == out[-1][1] + 1:
            out[-1][1] = f
        else:
            out.append([f, f])
    return out


def run_segment(
    project: Project,
    shot_id: str,
    char_id: str,
    *,
    backend: str = "colorkey",
    device: str = "cpu",
    post: PostProcess | None = None,
    backend_kwargs: dict[str, Any] | None = None,
    subtract_occluders: bool = True,
    shadow_method: str = "auto",
    shadow_params: ShadowParams | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Segment the character (and its shadow and occluders, if prompted) in one shot.

    Writes every mask directory through `Project.write_masks` (atomic), removes mask
    directories whose prompts were deleted, and records the run in logs/segment.json.
    Occluder masks are subtracted from the character and shadow masks: an
    occluder is in front by definition, so its pixels are never visible character pixels.
    Shadow clicks are turned into a shadow mask by `shadow_method`:
    - "backend": the backend segments the shadow from the clicks, like any object;
    - "photometric": `shadow.photometric_shadow` on the source frames and the character masks
      (no model; needs a static background behind the shadow);
    - "filter": the backend's shadow, kept only where the pixels are a near-uniform darkening of
      the background (`shadow.filter_by_darkening`);
    - "box": sam2 only; the clicks plus a box below and beside the character's feet on each
      shadow-click frame;
    - "auto" (default): "photometric" for sam2, falling back to the backend's shadow on frames
      that have no static background (a warning names them; a positive shadow click with no
      darkening under it only warns: precision first); "backend" for every other backend
      (colorkey is a fixture backend and is unchanged).
    Returns the log record.
    """
    if shadow_method not in SHADOW_METHODS:
        raise UserInputError(f"shadow_method must be one of {SHADOW_METHODS}: {shadow_method!r}")
    if shadow_method == "box" and backend != "sam2":
        raise UserInputError("shadow_method 'box' needs the sam2 backend")
    t_start = time.perf_counter()
    post = post or PostProcess()
    say = progress or (lambda _msg: None)
    span = project.shot(shot_id)
    prompts = load_prompts(project, shot_id, char_id)
    size = (project.width, project.height)
    if not prompts.character:
        raise UserInputError(f"{shot_id}/{char_id}: prompts.json has no character clicks")
    for pts in [prompts.character, prompts.shadow, *prompts.occluders.values()]:
        check_prompts(span, pts, size)
    frames = project.frames(shot_id)
    timings: dict[str, float] = {}
    warnings: list[str] = []

    def make(target: str) -> Any:
        kwargs = dict(backend_kwargs or {})
        kwargs.setdefault("device", device)
        kwargs["target"] = target  # "object" | "occluder" | "shadow"; see backend docs
        t = time.perf_counter()
        seg = registry.get("segment", backend, **kwargs)
        timings[f"load_{target}_s"] = round(time.perf_counter() - t, 3)
        return seg

    def segment(seg: Any, pts: list[PointPrompt], what: str) -> dict[int, Mask]:
        say(f"segmenting {what} ({len(frames)} frames, backend {backend})")
        t = time.perf_counter()
        masks = seg.segment(frames, pts)
        timings[f"{what}_s"] = round(time.perf_counter() - t, 3)
        check_masks(masks, span, size, f"backend '{backend}' ({what})")
        return masks

    seg = make("object")
    raw: dict[str, dict[int, Mask]] = {"character": segment(seg, prompts.character, "character")}
    expansion = getattr(seg, "last_expansion", None)  # sam2 one-click expansion, if it ran
    occ_seg = make("occluder") if any(prompts.occluders.values()) else None
    for occ_id, pts in prompts.occluders.items():
        if pts:
            raw[f"occluders/{occ_id}"] = segment(occ_seg, pts, f"occluder {occ_id}")
    shadow_rec: dict[str, Any] | None = None
    if prompts.shadow:
        raw["shadow"], shadow_rec = _segment_shadow(
            frames, raw["character"], prompts.shadow, backend, shadow_method, shadow_params,
            lambda: make("shadow"), segment, timings, warnings,
        )  # fmt: skip

    t = time.perf_counter()
    masks = {k: postprocess(v, post) for k, v in raw.items()}
    occ_keys = [k for k in masks if k.startswith("occluders/")]
    if subtract_occluders and occ_keys:
        for kind in ("character", "shadow"):
            if kind in masks:
                for i, m in masks[kind].items():
                    occ = np.any([masks[o][i] > 0 for o in occ_keys], axis=0)
                    masks[kind][i] = np.where(occ, 0, m).astype(np.uint8)
    timings["postprocess_s"] = round(time.perf_counter() - t, 3)

    t = time.perf_counter()
    for key, ms in masks.items():
        kind, _, occ_id = key.partition("/")
        project.write_masks(shot_id, char_id, ms, kind=kind, occ_id=occ_id or None)
    stale = []
    if not prompts.shadow:
        stale.append(project.masks_dir(shot_id, char_id, "shadow"))
    occ_root = project.char_dir(shot_id, char_id) / "masks" / "occluders"
    if occ_root.is_dir():
        live = {k.split("/", 1)[1] for k in occ_keys}
        stale += [p for p in occ_root.iterdir() if p.is_dir() and p.name not in live]
    for p in stale:
        if p.is_dir():
            shutil.rmtree(p)
            warnings.append(f"removed {p.relative_to(project.root)}: its prompts are gone")
    timings["write_s"] = round(time.perf_counter() - t, 3)

    char = masks["character"]
    areas = np.array([int(np.count_nonzero(char[i])) for i in sorted(char)])
    empty = [i for i in sorted(char) if not char[i].any()]
    if empty:
        warnings.append(f"character mask is empty on {len(empty)} frames: {_ranges(empty)}")
    total = time.perf_counter() - t_start
    timings["total_s"] = round(total, 3)
    timings["per_frame_s"] = round(total / len(frames), 4)
    record = {
        "backend": backend,
        "backend_version": getattr(seg, "version", "unknown"),
        "device": device,
        "backend_params": seg.params() if hasattr(seg, "params") else {},
        "postprocess": post.as_dict(),
        "subtract_occluders": subtract_occluders,
        "frames": len(frames),
        "shot": [span.start_frame, span.end_frame],
        "resolution": [project.width, project.height],
        "prompt_frames": sorted({p.frame for p in prompts.character}),
        "outputs": sorted(masks),
        "character_area_px": {
            "min": int(areas.min()),
            "median": float(np.median(areas)),
            "max": int(areas.max()),
        },
        "empty_frames": len(empty),
        "timings": timings,
        **({"expansion": expansion} if expansion else {}),
        **({"shadow": shadow_rec} if shadow_rec else {}),
        "warnings": warnings,
    }
    for w in warnings:
        log.warning("%s/%s: %s", shot_id, char_id, w)
    latest = {
        "backend": backend,
        "params": {"shot": shot_id, "char": char_id, "device": device, **record["backend_params"]},
        "timings_s": timings,
        "warnings": warnings,
    }
    update_stage_log(project.logs_dir, "segment", f"{shot_id}/{char_id}", record, latest=latest)
    return record


def _segment_shadow(
    frames: FrameSource,
    char_masks: dict[int, Mask],
    clicks: list[PointPrompt],
    backend: str,
    method: str,
    params: ShadowParams | None,
    make: Callable[[], Any],
    segment: Callable[[Any, list[PointPrompt], str], dict[int, Mask]],
    timings: dict[str, float],
    warnings: list[str],
) -> tuple[dict[int, Mask], dict[str, Any]]:
    """The shadow mask for every frame by `method` (see `run_segment`) and its log record."""
    chosen = method if method != "auto" else ("photometric" if backend == "sam2" else "backend")
    rec: dict[str, Any] = {"method": chosen, "requested": method}
    lazy = _LazyFrames(frames)
    if chosen == "backend":
        return segment(make(), clicks, "shadow"), rec
    if chosen == "box":
        seg = make()
        height = character_height(char_masks)
        boxes = {}
        for f in sorted({c.frame for c in clicks}):
            box = shadow_box(char_masks[f], height, params)
            if box is not None:
                boxes[f] = box
        rec["boxes"] = {str(f): [round(v, 1) for v in b] for f, b in boxes.items()}
        t = time.perf_counter()
        masks = seg.segment(frames, clicks, boxes=boxes)
        timings["shadow_s"] = round(time.perf_counter() - t, 3)
        return masks, rec
    if chosen == "filter":
        proposal = segment(make(), clicks, "shadow")
        t = time.perf_counter()
        masks, info = filter_by_darkening(proposal, lazy, char_masks, clicks, params)
        timings["shadow_filter_s"] = round(time.perf_counter() - t, 3)
        return masks, {**rec, **info, "method": chosen}
    t = time.perf_counter()
    masks, info = photometric_shadow(lazy, char_masks, clicks, params)
    timings["shadow_photometric_s"] = round(time.perf_counter() - t, 3)
    moving = info.pop("moving_frames", [])
    rec.update({k: v for k, v in info.items() if k != "method"})
    if method != "auto":
        return masks, rec
    missed = [c for c in clicks if c.label == 1 and not masks[c.frame][c.y, c.x]]
    if missed:  # precision first: no darkening under the click is evidence, not a failure
        warnings.append(
            f"shadow: no darkening of the background under {len(missed)} positive shadow "
            "click(s); if the shadow is painted in its own colour, re-run with "
            "shadow_method='backend'"
        )
    if moving:  # the photometric test cannot judge these frames: use the backend's shadow
        backend_masks = segment(make(), clicks, "shadow")
        for t_ in moving:
            masks[t_] = backend_masks[t_]
        rec["fallback"] = {"to": backend, "frames": _ranges(moving)}
        warnings.append(
            f"shadow: {len(moving)} frames have no static background behind the shadow; "
            f"using the {backend} shadow there"
        )
    return masks, rec


_COLORS = {"character": (255, 70, 60), "shadow": (60, 110, 255), "occluders": (255, 220, 40)}


def overlay(frame: np.ndarray, layers: list[tuple[str, Mask]], alpha: float = 0.45) -> np.ndarray:
    """Tint each mask's pixels with its kind's colour and draw its outline in that colour."""
    out = frame.astype(np.float32)
    for kind, m in layers:
        sel = m > 0
        color = np.array(_COLORS[kind], np.float32)
        out[sel] = (1 - alpha) * out[sel] + alpha * color
    out_u8 = np.clip(out, 0, 255).astype(np.uint8)
    for kind, m in layers:
        contours, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(out_u8, contours, -1, _COLORS[kind], 1)
    return out_u8


def render_preview(
    project: Project,
    shot_id: str,
    char_id: str,
    out_path: str | Path,
    *,
    frames: FrameSource | None = None,
) -> Path:
    """Encode the shot with the masks drawn over it (character red, shadow blue, occluders
    yellow) and the global frame number in the corner, so the user can confirm the selection."""
    span = project.shot(shot_id)
    frames = frames or project.frames(shot_id)
    layers: list[tuple[str, dict[int, Mask]]] = [
        ("character", project.read_masks(shot_id, char_id))
    ]
    if project.masks_dir(shot_id, char_id, "shadow").is_dir():
        layers.append(("shadow", project.read_masks(shot_id, char_id, kind="shadow")))
    occ_root = project.char_dir(shot_id, char_id) / "masks" / "occluders"
    if occ_root.is_dir():
        for p in sorted(occ_root.iterdir()):
            if p.is_dir():
                ms = project.read_masks(shot_id, char_id, kind="occluders", occ_id=p.name)
                layers.append(("occluders", ms))
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="thunkin-preview-") as tmp:
        for i, frame in frames.iter():
            img = overlay(frame, [(kind, ms[i]) for kind, ms in layers])
            cv2.putText(img, str(i), (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
            Image.fromarray(img).save(Path(tmp) / frame_name(i))
        ffmpeg.encode(tmp, out, project.fps, start_number=span.start_frame)
    return out
