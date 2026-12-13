"""The project directory: the only state in Thunkin (docs/ARCHITECTURE.md section 2)."""

import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from thunkin import __version__
from thunkin.errors import ContractError, UserInputError
from thunkin.io import ffmpeg
from thunkin.io.atomic import atomic_dir, atomic_write_json
from thunkin.io.frames import DirFrameSource, frame_name
from thunkin.io.schema import validate
from thunkin.types import Frame, Layer, Mask, ShotSpan

LAYER_KINDS = ("character", "shadow")

MAX_SECONDS = 60.0  # PRD 6.1: longer clips are refused
MAX_LONG_SIDE, MAX_SHORT_SIDE = 1920, 1080  # PRD 6.1: larger inputs are downscaled


def fit_size(
    width: int, height: int, scale: float = 1.0
) -> tuple[tuple[int, int] | None, list[str]]:
    """The size to downscale a `width` x `height` input to (None = keep) and the warnings.

    `scale` (< 1) is an extra user-requested reduction (preview); it adds no warning."""
    long_side, short_side = max(width, height), min(width, height)
    k = min(MAX_LONG_SIDE / long_side, MAX_SHORT_SIDE / short_side, 1.0)
    limit_k = k
    k *= scale
    if k >= 1.0:
        return None, []
    w, h = max(2, round(width * k / 2) * 2), max(2, round(height * k / 2) * 2)
    if limit_k >= 1.0:
        return (w, h), []
    w0, h0 = max(2, round(width * limit_k / 2) * 2), max(2, round(height * limit_k / 2) * 2)
    return (w, h), [
        f"input is {width}x{height}, above the 1920x1080 limit; downscaled to {w0}x{h0}. "
        "The output video has the downscaled size."
    ]


def _too_long(seconds: float, limit: float) -> str:
    return (
        f"the clip is {seconds:.1f} s long; Thunkin handles up to {limit:g} s per job. "
        f"Cut it first (for example: ffmpeg -i in.mp4 -t {limit:g} -c copy part1.mp4) and run "
        "the parts one after the other."
    )


def _check_length(frames: int, fps: float, limit: float | None) -> None:
    if limit is not None and frames > round(limit * fps):
        raise UserInputError(_too_long(frames / fps, limit))


def _check_target(root: Path) -> None:
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise UserInputError(f"project directory {root} already exists and is not empty")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _read_json(path: Path) -> Any:
    if not path.is_file():
        raise ContractError(f"missing contract file: {path}")
    try:
        return json.loads(path.read_text("utf-8"))
    except json.JSONDecodeError as exc:
        raise ContractError(f"{path}: not valid JSON: {exc}") from exc


class Project:
    """A project directory on disk. Construct with `Project.create` or `Project.open`."""

    def __init__(self, root: Path, manifest: dict) -> None:
        self.root = root
        self.manifest = manifest
        self.warnings: list[str] = []  # input-rule warnings from `create` (e.g. downscaled)

    # ---- creation / opening -------------------------------------------------------------

    @classmethod
    def create(
        cls,
        video_path: str | Path,
        project_dir: str | Path,
        *,
        fps: float | None = None,
        max_seconds: float | None = MAX_SECONDS,
        scale: float = 1.0,
    ) -> "Project":
        """Extract frames and audio from `video_path` into a new project at `project_dir`.

        `video_path` may also be a directory of PNG frames (then `fps` is required). PRD 6.1
        input rules: clips longer than `max_seconds` (60 s) are refused; frames larger than
        1920x1080 are downscaled (the warning is in `project.warnings`). `scale` < 1 shrinks the
        frames further (used for `thunkin run --preview`).
        """
        src = Path(video_path)
        if src.is_dir():
            return cls.create_from_frames(
                src, project_dir, fps=fps, max_seconds=max_seconds, scale=scale
            )
        if fps is not None:
            raise UserInputError(
                "--fps only applies to a directory of PNG frames; a video file has its own rate"
            )
        video = src
        root = Path(project_dir)
        _check_target(root)
        info = ffmpeg.probe(video)
        if max_seconds is not None and info.duration_s and info.duration_s > max_seconds + 0.5:
            raise UserInputError(_too_long(info.duration_s, max_seconds))
        size, warnings = fit_size(info.width, info.height, scale)
        with atomic_dir(root) as tmp:
            frames_dir = tmp / "source" / "frames"
            count = ffmpeg.extract_frames(video, frames_dir, size)
            if count == 0:
                raise UserInputError(f"no frames could be decoded from {video}")
            _check_length(count, info.fps, max_seconds)
            if info.has_audio:
                ffmpeg.extract_audio(video, tmp / "source" / "audio.wav")
            w, h = size or (info.width, info.height)
            proj = cls._finish(
                tmp, root, str(video.resolve()), _sha256(video), w, h, info.fps, count,
                info.has_audio,
            )  # fmt: skip
        proj.warnings = warnings
        return proj

    @classmethod
    def create_from_frames(
        cls,
        frames_dir: str | Path,
        project_dir: str | Path,
        *,
        fps: float | None,
        max_seconds: float | None = MAX_SECONDS,
        scale: float = 1.0,
    ) -> "Project":
        """Create a project from a directory of PNG frames (sorted by natural file name order,
        renumbered 0..n-1) at `fps`. Same input rules as `create`; there is no audio."""
        src = Path(frames_dir)
        root = Path(project_dir)
        _check_target(root)
        if fps is None:
            raise UserInputError(
                f"{src} is a directory of frames: give the frame rate with --fps (e.g. --fps 24)"
            )
        if not 0 < fps <= 240:
            raise UserInputError(f"--fps must be between 0 and 240, got {fps:g}")
        files = sorted(
            (p for p in src.iterdir() if p.is_file() and p.suffix.lower() == ".png"),
            key=lambda p: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", p.name)],
        )
        if not files:
            raise UserInputError(f"no .png files found in {src}")
        _check_length(len(files), fps, max_seconds)
        with Image.open(files[0]) as im:
            w0, h0 = im.size
        size, warnings = fit_size(w0, h0, scale)
        w, h = size or (w0, h0)
        digest = hashlib.sha256()
        with atomic_dir(root) as tmp:
            frames_out = tmp / "source" / "frames"
            frames_out.mkdir(parents=True)
            for i, f in enumerate(files):
                digest.update(f.name.encode() + _sha256(f).encode())
                with Image.open(f) as im:
                    if im.size != (w0, h0):
                        raise UserInputError(
                            f"{f.name} is {im.size[0]}x{im.size[1]} but {files[0].name} is "
                            f"{w0}x{h0}; all frames must have the same size"
                        )
                    rgb = im.convert("RGB")
                    if size is not None:
                        rgb = rgb.resize(size, Image.Resampling.LANCZOS)
                    rgb.save(frames_out / frame_name(i))
            proj = cls._finish(
                tmp, root, str(src.resolve()), digest.hexdigest(), w, h, float(fps), len(files),
                False,
            )  # fmt: skip
        proj.warnings = warnings
        return proj

    @classmethod
    def _finish(
        cls,
        tmp: Path,
        root: Path,
        path: str,
        sha: str,
        width: int,
        height: int,
        fps: float,
        count: int,
        has_audio: bool,
    ) -> "Project":
        for sub in ("shots", "output", "logs"):
            (tmp / sub).mkdir()
        manifest = {
            "schema_version": 1,
            "source": {
                "path": path,
                "sha256": sha,
                "width": width,
                "height": height,
                "fps": fps,
                "frame_count": count,
                "has_audio": has_audio,
            },
            "created_by": f"thunkin {__version__}",
            "shots": [],
            "notes": "",
        }
        validate("manifest", manifest, where="new manifest")
        atomic_write_json(tmp / "manifest.json", manifest)
        return cls(root, manifest)

    @classmethod
    def open(cls, project_dir: str | Path) -> "Project":
        root = Path(project_dir)
        if not root.is_dir():
            raise UserInputError(f"project directory not found: {root}")
        path = root / "manifest.json"
        manifest = _read_json(path)
        validate("manifest", manifest, where=str(path))
        return cls(root, manifest)

    # ---- manifest accessors -------------------------------------------------------------

    @property
    def width(self) -> int:
        return self.manifest["source"]["width"]

    @property
    def height(self) -> int:
        return self.manifest["source"]["height"]

    @property
    def fps(self) -> float:
        return self.manifest["source"]["fps"]

    @property
    def frame_count(self) -> int:
        return self.manifest["source"]["frame_count"]

    # ---- path helpers (every contract path in section 2) ----------------------------------

    @property
    def manifest_path(self) -> Path:
        return self.root / "manifest.json"

    @property
    def frames_dir(self) -> Path:
        return self.root / "source" / "frames"

    @property
    def audio_path(self) -> Path | None:
        p = self.root / "source" / "audio.wav"
        return p if p.is_file() else None

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    @property
    def output_dir(self) -> Path:
        return self.root / "output"

    def frame_path(self, frame: int) -> Path:
        return self.frames_dir / frame_name(frame)

    def shot_dir(self, shot_id: str) -> Path:
        return self.root / "shots" / shot_id

    def shot_json_path(self, shot_id: str) -> Path:
        return self.shot_dir(shot_id) / "shot.json"

    def char_dir(self, shot_id: str, char_id: str) -> Path:
        return self.shot_dir(shot_id) / "characters" / char_id

    def prompts_path(self, shot_id: str, char_id: str) -> Path:
        return self.char_dir(shot_id, char_id) / "prompts.json"

    def masks_dir(
        self, shot_id: str, char_id: str, kind: str = "character", occ_id: str | None = None
    ) -> Path:
        base = self.char_dir(shot_id, char_id) / "masks"
        if kind == "occluders":
            if not occ_id:
                raise ValueError("occ_id is required for kind='occluders'")
            return base / "occluders" / occ_id
        if kind not in LAYER_KINDS:
            raise ValueError(f"mask kind must be 'character', 'shadow' or 'occluders', got {kind}")
        return base / kind

    def control_points_path(self, shot_id: str, char_id: str) -> Path:
        return self.char_dir(shot_id, char_id) / "tracks" / "control_points.json"

    def layers_dir(self, shot_id: str, char_id: str, kind: str = "character") -> Path:
        if kind not in LAYER_KINDS:
            raise ValueError(f"layer kind must be 'character' or 'shadow', got {kind}")
        return self.char_dir(shot_id, char_id) / "layers" / kind

    def plate_dir(self, shot_id: str, char_id: str) -> Path:
        return self.char_dir(shot_id, char_id) / "plate"

    def edit_dir(self, shot_id: str, char_id: str, edit_id: str) -> Path:
        return self.char_dir(shot_id, char_id) / "edits" / edit_id

    def anchors_json_path(self, shot_id: str, char_id: str, edit_id: str) -> Path:
        """Optional debug output of the transform stage (not a contract)."""
        return self.edit_dir(shot_id, char_id, edit_id) / "cache" / "anchors.json"

    def edit_json_path(self, shot_id: str, char_id: str, edit_id: str) -> Path:
        return self.edit_dir(shot_id, char_id, edit_id) / "edit.json"

    def transformed_dir(
        self, shot_id: str, char_id: str, edit_id: str, kind: str = "character"
    ) -> Path:
        if kind not in LAYER_KINDS:
            raise ValueError(f"layer kind must be 'character' or 'shadow', got {kind}")
        return self.edit_dir(shot_id, char_id, edit_id) / "transformed" / kind

    def composite_dir(self, shot_id: str, char_id: str, edit_id: str) -> Path:
        return self.edit_dir(shot_id, char_id, edit_id) / "composite"

    def cleanup_dir(self, shot_id: str, char_id: str, edit_id: str) -> Path:
        return self.edit_dir(shot_id, char_id, edit_id) / "cleanup"

    def output_path(self, edit_id: str, *, compare: bool = False) -> Path:
        return self.output_dir / f"{edit_id}{'_compare' if compare else ''}.mp4"

    # ---- shots ------------------------------------------------------------------------

    def shot_ids(self) -> list[str]:
        return list(self.manifest["shots"])

    def add_shot(
        self,
        span: ShotSpan,
        *,
        camera: str = "unknown",
        characters: tuple[str, ...] | list[str] = (),
    ) -> None:
        """Write shot.json for `span` and register the shot in the manifest."""
        if not 0 <= span.start_frame <= span.end_frame < self.frame_count:
            raise UserInputError(
                f"shot {span.shot_id} [{span.start_frame}, {span.end_frame}] is outside "
                f"the clip (0..{self.frame_count - 1})"
            )
        doc = {
            "shot_id": span.shot_id,
            "start_frame": span.start_frame,
            "end_frame": span.end_frame,
            "camera": camera,
            "characters": list(characters),
        }
        self.write_doc("shot", self.shot_json_path(span.shot_id), doc)
        if span.shot_id not in self.manifest["shots"]:
            self.manifest["shots"] = sorted([*self.manifest["shots"], span.shot_id])
            validate("manifest", self.manifest, where=str(self.manifest_path))
            atomic_write_json(self.manifest_path, self.manifest)

    def shot_info(self, shot_id: str) -> dict:
        path = self.shot_json_path(shot_id)
        doc = _read_json(path)
        validate("shot", doc, where=str(path))
        return doc

    def shot(self, shot_id: str) -> ShotSpan:
        doc = self.shot_info(shot_id)
        return ShotSpan(doc["shot_id"], doc["start_frame"], doc["end_frame"])

    def frames(self, shot: ShotSpan | str, *, cache_size: int = 32) -> DirFrameSource:
        span = self.shot(shot) if isinstance(shot, str) else shot
        return DirFrameSource(self.frames_dir, span, cache_size=cache_size)

    # ---- validated JSON documents -------------------------------------------------------

    @staticmethod
    def write_doc(schema: str, path: str | Path, obj: Any) -> None:
        validate(schema, obj, where=str(path))
        atomic_write_json(path, obj)

    @staticmethod
    def read_doc(schema: str, path: str | Path) -> Any:
        obj = _read_json(Path(path))
        validate(schema, obj, where=str(path))
        return obj

    # ---- frame / mask / layer IO ----------------------------------------------------------

    def _check_coverage(self, span: ShotSpan, keys: set[int], what: str) -> None:
        want = set(range(span.start_frame, span.end_frame + 1))
        if keys != want:
            missing = sorted(want - keys)[:5]
            extra = sorted(keys - want)[:5]
            raise ContractError(
                f"{what}: must cover every frame of {span.shot_id} exactly "
                f"(missing {missing}, unexpected {extra})"
            )

    def write_frames(self, directory: str | Path, span: ShotSpan, frames: dict[int, Frame]) -> None:
        """Atomically write RGB frames (plate, composite, cleanup) for every frame of `span`."""
        self._check_coverage(span, set(frames), str(directory))
        with atomic_dir(directory) as tmp:
            for i, arr in frames.items():
                if arr.dtype != np.uint8 or arr.shape != (self.height, self.width, 3):
                    raise ContractError(
                        f"frame {i}: expected uint8 {(self.height, self.width, 3)}, "
                        f"got {arr.dtype} {arr.shape}"
                    )
                Image.fromarray(arr, "RGB").save(tmp / frame_name(i))

    def read_frames(self, directory: str | Path, span: ShotSpan) -> dict[int, Frame]:
        out: dict[int, Frame] = {}
        for i in range(span.start_frame, span.end_frame + 1):
            path = Path(directory) / frame_name(i)
            if not path.is_file():
                raise ContractError(f"missing frame file: {path}")
            with Image.open(path) as im:
                out[i] = np.array(im.convert("RGB"), dtype=np.uint8)
        return out

    def write_masks(
        self,
        shot_id: str,
        char_id: str,
        masks: dict[int, Mask],
        *,
        kind: str = "character",
        occ_id: str | None = None,
    ) -> None:
        """Atomically write 8-bit 0/255 masks for every frame of the shot."""
        span = self.shot(shot_id)
        directory = self.masks_dir(shot_id, char_id, kind, occ_id)
        self._check_coverage(span, set(masks), str(directory))
        with atomic_dir(directory) as tmp:
            for i, m in masks.items():
                if m.dtype != np.uint8 or m.shape != (self.height, self.width):
                    raise ContractError(
                        f"mask {i}: expected uint8 {(self.height, self.width)}, "
                        f"got {m.dtype} {m.shape}"
                    )
                if not np.isin(m, (0, 255)).all():
                    raise ContractError(f"mask {i}: values must be exactly 0 or 255")
                Image.fromarray(m, "L").save(tmp / frame_name(i))

    def read_masks(
        self,
        shot_id: str,
        char_id: str,
        *,
        kind: str = "character",
        occ_id: str | None = None,
    ) -> dict[int, Mask]:
        span = self.shot(shot_id)
        directory = self.masks_dir(shot_id, char_id, kind, occ_id)
        out: dict[int, Mask] = {}
        for i in range(span.start_frame, span.end_frame + 1):
            path = directory / frame_name(i)
            if not path.is_file():
                raise ContractError(f"missing mask file: {path}")
            with Image.open(path) as im:
                if im.mode != "L":
                    raise ContractError(f"{path}: mask must be 8-bit single channel, got {im.mode}")
                m = np.array(im, dtype=np.uint8)
            if m.shape != (self.height, self.width) or not np.isin(m, (0, 255)).all():
                raise ContractError(f"{path}: mask must be {self.height}x{self.width}, 0/255 only")
            out[i] = m
        return out

    def write_layers(
        self,
        shot_id: str,
        char_id: str,
        layers: dict[int, Layer],
        *,
        kind: str = "character",
    ) -> None:
        """Atomically write full-frame RGBA layers as bbox-cropped PNGs plus index.json.

        index.json maps frame -> [x0, y0, w, h]. A fully transparent layer is stored as a 1x1
        transparent pixel at [0, 0, 1, 1] so every frame still has a file.
        """
        span = self.shot(shot_id)
        directory = self.layers_dir(shot_id, char_id, kind)
        self._check_coverage(span, set(layers), str(directory))
        index: dict[str, list[int]] = {}
        with atomic_dir(directory) as tmp:
            for i, arr in layers.items():
                if arr.dtype != np.uint8 or arr.shape != (self.height, self.width, 4):
                    raise ContractError(
                        f"layer {i}: expected uint8 {(self.height, self.width, 4)}, "
                        f"got {arr.dtype} {arr.shape}"
                    )
                ys, xs = np.nonzero(arr[..., 3])
                if len(ys) == 0:
                    crop, box = np.zeros((1, 1, 4), np.uint8), [0, 0, 1, 1]
                else:
                    x0, y0, x1, y1 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
                    crop = arr[y0:y1, x0:x1]
                    box = [int(x0), int(y0), int(x1 - x0), int(y1 - y0)]
                Image.fromarray(crop, "RGBA").save(tmp / frame_name(i))
                index[str(i)] = box
            atomic_write_json(tmp / "index.json", index)

    def read_layer(
        self, shot_id: str, char_id: str, frame: int, *, kind: str = "character"
    ) -> Layer:
        """Read one layer back onto a full-frame transparent canvas."""
        directory = self.layers_dir(shot_id, char_id, kind)
        index = _read_json(directory / "index.json")
        box = index.get(str(frame))
        path = directory / frame_name(frame)
        if box is None or not path.is_file():
            raise ContractError(f"missing layer for frame {frame}: {path}")
        x0, y0, w, h = box
        with Image.open(path) as im:
            crop = np.array(im.convert("RGBA"), dtype=np.uint8)
        if crop.shape[:2] != (h, w):
            raise ContractError(f"{path}: size {crop.shape[:2]} does not match index {(h, w)}")
        canvas = np.zeros((self.height, self.width, 4), np.uint8)
        canvas[y0 : y0 + h, x0 : x0 + w] = crop
        return canvas

    def read_layers(
        self, shot_id: str, char_id: str, *, kind: str = "character"
    ) -> dict[int, Layer]:
        span = self.shot(shot_id)
        return {
            i: self.read_layer(shot_id, char_id, i, kind=kind)
            for i in range(span.start_frame, span.end_frame + 1)
        }

    def write_full_layers(
        self,
        shot_id: str,
        char_id: str,
        edit_id: str,
        layers: dict[int, Layer],
        *,
        kind: str = "character",
    ) -> None:
        """Atomically write full-frame RGBA layers to `edits/<edit_id>/transformed/<kind>/`.

        Unlike `write_layers` nothing is cropped: every file is a width x height RGBA canvas, so
        the compositor does no bookkeeping (ARCHITECTURE section 2). Every frame of the shot is
        required; an absent character is a fully transparent canvas.
        """
        span = self.shot(shot_id)
        directory = self.transformed_dir(shot_id, char_id, edit_id, kind)
        self._check_coverage(span, set(layers), str(directory))
        with atomic_dir(directory) as tmp:
            for i, arr in layers.items():
                if arr.dtype != np.uint8 or arr.shape != (self.height, self.width, 4):
                    raise ContractError(
                        f"layer {i}: expected uint8 {(self.height, self.width, 4)}, "
                        f"got {arr.dtype} {arr.shape}"
                    )
                Image.fromarray(arr, "RGBA").save(tmp / frame_name(i))

    def read_full_layers(
        self, shot_id: str, char_id: str, edit_id: str, *, kind: str = "character"
    ) -> dict[int, Layer]:
        """Read the full-frame RGBA layers written by `write_full_layers`, one per shot frame."""
        span = self.shot(shot_id)
        directory = self.transformed_dir(shot_id, char_id, edit_id, kind)
        out: dict[int, Layer] = {}
        for i in range(span.start_frame, span.end_frame + 1):
            path = directory / frame_name(i)
            if not path.is_file():
                raise ContractError(f"missing transformed layer file: {path}")
            with Image.open(path) as im:
                arr = np.array(im.convert("RGBA"), dtype=np.uint8)
            if arr.shape != (self.height, self.width, 4):
                raise ContractError(
                    f"{path}: transformed layer must be {self.width}x{self.height} RGBA, "
                    f"got {arr.shape}"
                )
            out[i] = arr
        return out

    def remove(self) -> None:
        """Delete the whole project directory."""
        shutil.rmtree(self.root)
