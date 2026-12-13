"""Project-level shot detection: run a backend (or manual override) and write shot.json files."""

import shutil

from thunkin import registry
from thunkin.errors import UserInputError
from thunkin.io.atomic import atomic_write_json
from thunkin.io.project import Project
from thunkin.io.stagelog import StageLog
from thunkin.shots.common import spans_from_cuts
from thunkin.types import ShotSpan


def parse_override(text: str, frame_count: int) -> list[int]:
    """Parse '0,96,200' into sorted shot start frames; frame 0 is implied."""
    try:
        starts = sorted({int(p) for p in text.split(",") if p.strip() != ""})
    except ValueError as exc:
        raise UserInputError(
            f"--override must be comma-separated frame numbers, got '{text}'"
        ) from exc
    bad = [s for s in starts if not 0 <= s < frame_count]
    if bad:
        raise UserInputError(f"--override frames {bad} are outside the clip (0..{frame_count - 1})")
    return [s for s in starts if s != 0]


def _clear_existing(project: Project, force: bool) -> None:
    for sid in project.shot_ids():
        d = project.shot_dir(sid)
        extra = [p.name for p in d.iterdir() if p.name != "shot.json"] if d.is_dir() else []
        if extra and not force:
            raise UserInputError(
                f"shot {sid} already has downstream data ({', '.join(sorted(extra))}); "
                "re-detecting would orphan it. Pass --force to delete it."
            )
        shutil.rmtree(d, ignore_errors=True)
    project.manifest["shots"] = []
    atomic_write_json(project.manifest_path, project.manifest)


def detect_shots(
    project: Project,
    *,
    backend: str = "histogram",
    min_shot_frames: int = 12,
    override: str | None = None,
    force: bool = False,
) -> list[ShotSpan]:
    if min_shot_frames < 1:
        raise UserInputError("--min-shot-frames must be at least 1")
    whole = ShotSpan("s000", 0, project.frame_count - 1)
    frames = project.frames(whole)
    if override is not None:
        log = StageLog("shots", "override", {"override": override})
        cuts = parse_override(override, project.frame_count)
        with log.timer("detect_s"):
            spans = spans_from_cuts(frames, cuts)
        short = [s.shot_id for s in spans if s.end_frame - s.start_frame + 1 < min_shot_frames]
        if short:
            log.warn(f"override shots shorter than {min_shot_frames} frames: {', '.join(short)}")
    else:
        detector = registry.get("shots", backend)
        log = StageLog("shots", backend, {"min_shot_frames": min_shot_frames, **detector.params()})
        with log.timer("detect_s"):
            spans = detector.detect(frames, min_shot_frames=min_shot_frames)
        for w in getattr(detector, "warnings", []):
            log.warn(w)
    with log.timer("write_s"):
        _clear_existing(project, force)
        for span in spans:
            project.add_shot(span, camera="unknown")
    log.extra["shots"] = [[s.shot_id, s.start_frame, s.end_frame] for s in spans]
    log.extra["frame_count"] = project.frame_count
    log.write(project.logs_dir)
    return spans
