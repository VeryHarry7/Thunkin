"""Render stage: edited + untouched frames -> `output/<edit>.mp4` (and `<edit>_compare.mp4`).

Frames of every shot that has a composite for the edit come from
`edits/<edit>/composite/`; every other frame comes from `source/frames/`. The whole clip is
encoded in one pass by `thunkin.io.ffmpeg.encode`, which tags the container with
`comment=edited with thunkin` and muxes the project's `source/audio.wav` if there is one.

Encoding (decision): one H.264 encode of all frames, CRF 14, yuv420p, AAC audio, same fps and
resolution (odd sizes are padded to even by the wrapper). A lossless pass-through of the untouched
shots (`-c:v copy`) was not used: the project holds decoded PNG frames, not the original bitstream,
so copying would mean re-cutting the original container on GOP boundaries and concatenating
streams with different parameters. One encode keeps frame timing and audio sync trivially correct;
CRF 14 is a notch above the CRF 16 the brief allows for.
"""

from __future__ import annotations

import logging
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from thunkin.errors import ContractError, UserInputError
from thunkin.io import ffmpeg
from thunkin.io.frames import frame_name
from thunkin.io.project import Project
from thunkin.io.stagelog import StageLog

log = logging.getLogger("thunkin.render")

LABELS = ("original", "edited")


@dataclass
class RenderResult:
    output: Path
    compare: Path | None
    edited_shots: dict[str, str]  # shot id -> character id
    edited_frames: int
    total_frames: int
    warnings: list[str] = field(default_factory=list)


def edited_shots(project: Project, edit_id: str) -> dict[str, str]:
    """Shots that have a composite for `edit_id`, mapped to the character that owns it."""
    found: dict[str, str] = {}
    for sid in project.shot_ids():
        chars_root = project.char_dir(sid, "_").parent
        if not chars_root.is_dir():
            continue
        owners = [
            c.name
            for c in sorted(chars_root.iterdir())
            if c.is_dir() and project.composite_dir(sid, c.name, edit_id).is_dir()
        ]
        if len(owners) > 1:
            raise UserInputError(
                f"edit {edit_id} has composites for several characters in {sid} "
                f"({', '.join(owners)}); one character per edit is supported"
            )
        if owners:
            found[sid] = owners[0]
    return found


def frame_sources(project: Project, edit_id: str) -> tuple[dict[int, Path], dict[str, str]]:
    """Path of the frame to show for every frame index of the clip, and the edited shots."""
    shots = edited_shots(project, edit_id)
    if not shots:
        raise UserInputError(
            f"no composite found for edit {edit_id}; run `thunkin composite run` first"
        )
    paths = {i: project.frame_path(i) for i in range(project.frame_count)}
    for sid, char in shots.items():
        span = project.shot(sid)
        d = project.composite_dir(sid, char, edit_id)
        for i in range(span.start_frame, span.end_frame + 1):
            p = d / frame_name(i)
            if not p.is_file():
                raise ContractError(f"missing composite frame: {p}")
            paths[i] = p
    for p in paths.values():
        if not p.is_file():
            raise ContractError(f"missing frame file: {p}")
    return paths, shots


def _link_all(paths: dict[int, Path], tmp: Path) -> None:
    for i, p in paths.items():
        dst = tmp / frame_name(i)
        try:
            os.symlink(p.resolve(), dst)
        except OSError:
            shutil.copyfile(p, dst)


def _read_rgb(path: Path) -> np.ndarray:
    img = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if img is None:
        raise ContractError(f"cannot read frame {path}")
    return cv2.cvtColor(img, cv2.COLOR_BGR2RGB)


def side_by_side(
    left: np.ndarray, right: np.ndarray, labels: tuple[str, str] = LABELS
) -> np.ndarray:
    """`left | right` with a 1 px white divider and a small caption in each top corner."""
    if left.shape != right.shape:
        raise ContractError(f"compare: frame shapes differ ({left.shape} vs {right.shape})")
    h, w = left.shape[:2]
    out = np.concatenate([left, np.full((h, 1, 3), 255, np.uint8), right], axis=1)
    scale = max(0.4, h / 900)
    thick = max(1, round(scale * 2))
    for x0, text in ((6, labels[0]), (w + 1 + 6, labels[1])):
        y = int(14 + 16 * scale)
        pos = (x0, y)
        cv2.putText(
            out, text, pos, cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), thick + 2, cv2.LINE_AA
        )
        cv2.putText(
            out, text, pos, cv2.FONT_HERSHEY_SIMPLEX, scale, (255, 255, 255), thick, cv2.LINE_AA
        )
    return out


def render_edit(project: Project, edit_id: str, *, compare: bool = False) -> RenderResult:
    """Encode the whole clip with `edit_id` applied; optionally a side-by-side comparison."""
    slog = StageLog("render", "ffmpeg", {"edit": edit_id, "compare": compare})
    with slog.timer("assemble_s"):
        paths, shots = frame_sources(project, edit_id)
    audio = project.audio_path
    if audio is None and project.manifest["source"].get("has_audio"):
        slog.warn("the source has audio but source/audio.wav is missing; output has no audio")
    project.output_dir.mkdir(parents=True, exist_ok=True)
    out = project.output_path(edit_id)
    tmp = project.output_dir / f".render_{edit_id}"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    cmp_out: Path | None = None
    try:
        with slog.timer("link_s"):
            _link_all(paths, tmp)
        with slog.timer("encode_s"):
            ffmpeg.encode(tmp, out, project.fps, audio_path=audio)
        if compare:
            cmp_out = project.output_path(edit_id, compare=True)
            cdir = project.output_dir / f".render_{edit_id}_compare"
            shutil.rmtree(cdir, ignore_errors=True)
            cdir.mkdir(parents=True)
            try:
                with slog.timer("compare_s"):
                    for i, p in paths.items():
                        both = side_by_side(_read_rgb(project.frame_path(i)), _read_rgb(p))
                        cv2.imwrite(
                            str(cdir / frame_name(i)),
                            cv2.cvtColor(both, cv2.COLOR_RGB2BGR),
                            [cv2.IMWRITE_PNG_COMPRESSION, 1],
                        )
                    ffmpeg.encode(cdir, cmp_out, project.fps, audio_path=audio)
            finally:
                shutil.rmtree(cdir, ignore_errors=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    edited = sum(project.shot(s).end_frame - project.shot(s).start_frame + 1 for s in shots)
    slog.extra.update(
        {
            "edited_shots": shots,
            "edited_frames": edited,
            "total_frames": project.frame_count,
            "audio": audio is not None,
            "output": str(out.relative_to(project.root)),
            "compare_output": None if cmp_out is None else str(cmp_out.relative_to(project.root)),
            "crf": 14,
        }
    )
    slog.write(project.logs_dir)
    log.info("render %s: %d/%d frames edited", edit_id, edited, project.frame_count)
    return RenderResult(out, cmp_out, shots, edited, project.frame_count, list(slog.warnings))
