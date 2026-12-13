"""Track stage runner: seeds + masks -> tracker -> `tracks/control_points.json` + `logs/track.json`.

Seeds come from `user_placed` in the existing `control_points.json` (frames are global indices)
plus whatever the caller adds. The stage rewrites `tracked` for every frame of the shot and
keeps `user_placed` as the user's hard constraints. Masks are read through `Project.read_masks`;
without character masks the tracker still runs but cannot use the mask (a warning is logged).
"""

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from thunkin import registry
from thunkin.errors import ContractError, UserInputError
from thunkin.io.frames import frame_name
from thunkin.io.project import Project
from thunkin.io.stagelog import StageLog
from thunkin.track.skeleton import BONES
from thunkin.types import Mask

log = logging.getLogger("thunkin.track")

DEFAULT_BACKEND = "articulated"
CANONICAL_NAMES = [
    "head_top",
    "chin",
    "l_shoulder",
    "r_shoulder",
    "l_hip",
    "r_hip",
    "l_knee",
    "r_knee",
    "l_ankle",
    "r_ankle",
    "l_wrist",
    "r_wrist",
]

Seeds = dict[int, dict[str, tuple[float, float]]]


def parse_point(text: str) -> tuple[str, tuple[float, float]]:
    """`name=x,y` -> (name, (x, y))."""
    try:
        name, xy = text.strip().split("=", 1)
        x, y = (float(v) for v in xy.split(","))
    except ValueError as exc:
        raise UserInputError(f"cannot read point '{text}': expected name=x,y") from exc
    name = name.strip()
    if not name:
        raise UserInputError(f"cannot read point '{text}': empty name")
    return name, (x, y)


def parse_points(text: str, default_frame: int | None = None) -> Seeds:
    """Parse `'12:head_top=400,180;chin=400,206|60:head_top=...'`.

    Groups are separated by `|`, each starts with `FRAME:` (optional for a single group when
    `default_frame` is given); points inside a group are separated by `;`.
    """
    seeds: Seeds = {}
    for group in (g for g in text.split("|") if g.strip()):
        head, sep, rest = group.partition(":")
        if sep and head.strip().isdigit():
            frame, body = int(head), rest
        elif default_frame is not None:
            frame, body = default_frame, group
        else:
            raise UserInputError(
                f"points group '{group}' has no frame: write 'FRAME:name=x,y;...' or pass --frame"
            )
        for item in (i for i in body.split(";") if i.strip()):
            name, xy = parse_point(item)
            seeds.setdefault(frame, {})[name] = xy
    if not seeds:
        raise UserInputError("no points given")
    return seeds


def resolve_shot_char(project: Project, shot: str | None, char: str | None) -> tuple[str, str]:
    ids = project.shot_ids()
    if shot is None:
        if len(ids) != 1:
            raise UserInputError(
                f"the project has {len(ids)} shots; pass --shot ({', '.join(ids)})"
            )
        shot = ids[0]
    elif shot not in ids:
        raise UserInputError(f"unknown shot '{shot}'; known: {', '.join(ids) or '(none)'}")
    if char is None:
        chars = project.shot_info(shot).get("characters") or []
        if len(chars) != 1:
            raise UserInputError(f"pass --char (shot {shot} lists {chars or 'no characters'})")
        char = chars[0]
    return shot, char


def read_existing(project: Project, shot: str, char: str) -> dict | None:
    path = project.control_points_path(shot, char)
    return Project.read_doc("control_points", path) if path.is_file() else None


def user_seeds(doc: dict | None) -> Seeds:
    if doc is None:
        return {}
    return {
        int(f): {n: (float(p[0]), float(p[1])) for n, p in pts.items()}
        for f, pts in doc["user_placed"].items()
    }


def read_masks_or_none(project: Project, shot: str, char: str) -> dict[int, Mask] | None:
    try:
        return project.read_masks(shot, char)
    except ContractError:
        return None


@dataclass
class TrackResult:
    doc: dict
    log: StageLog
    seconds: float


def run_tracking(
    project: Project,
    shot: str,
    char: str,
    seeds: Seeds,
    *,
    backend: str = DEFAULT_BACKEND,
    backend_kwargs: Mapping | None = None,
    masks: dict[int, Mask] | None = None,
    use_masks: bool = True,
) -> TrackResult:
    """Track `seeds` through the shot and write `control_points.json` and `logs/track.json`."""
    span = project.shot(shot)
    for f in seeds:
        if not span.start_frame <= f <= span.end_frame:
            raise UserInputError(
                f"seed frame {f} is outside shot {shot} [{span.start_frame}, {span.end_frame}]"
            )
    tracker = registry.get("track", backend, **dict(backend_kwargs or {}))
    slog = StageLog("track", backend, getattr(tracker, "params", lambda: {})())
    if masks is None and use_masks:
        masks = read_masks_or_none(project, shot, char)
    if masks is None:
        slog.warn("no character masks found: tracking without the mask restriction")
        log.warning("no character masks for %s/%s; tracking without the mask", shot, char)
    with slog.timer("track_s"):
        tracked = tracker.track(project.frames(shot), seeds, masks)
    slog.warnings.extend(w for w in getattr(tracker, "warnings", None).messages)  # type: ignore[union-attr]
    names = [n for n in CANONICAL_NAMES if any(n in p for p in seeds.values())]
    names += sorted({n for p in seeds.values() for n in p} - set(names))
    doc = {
        "names": names,
        "user_placed": {
            str(f): {n: [float(x), float(y)] for n, (x, y) in pts.items()}
            for f, pts in sorted(seeds.items())
        },
        "tracked": {
            str(t): {n: [float(v) for v in p] for n, p in pts.items()}
            for t, pts in sorted(tracked.items())
        },
    }
    Project.write_doc("control_points", project.control_points_path(shot, char), doc)
    confs = np.array([p[2] for pts in tracked.values() for p in pts.values()])
    slog.extra.update(
        shot=shot,
        character=char,
        seed_frames=sorted(seeds),
        frames=len(tracked),
        points=len(names),
        fraction_confident=round(float((confs > 0).mean()), 4),
        fraction_interpolated=round(float((confs <= 0).mean()), 4),
        masks_used=masks is not None,
    )
    slog.write(project.logs_dir)
    return TrackResult(doc, slog, slog.timings.get("track_s", 0.0))


def add_points(
    project: Project,
    shot: str,
    char: str,
    frame: int,
    points: dict[str, tuple[float, float]],
    *,
    backend: str | None = None,
    backend_kwargs: Mapping | None = None,
) -> TrackResult:
    """Append `points` to `user_placed[frame]` (replacing same-name entries) and re-run."""
    seeds = user_seeds(read_existing(project, shot, char))
    seeds.setdefault(frame, {}).update(points)
    return run_tracking(
        project,
        shot,
        char,
        seeds,
        backend=backend or DEFAULT_BACKEND,
        backend_kwargs=backend_kwargs,
    )


def _bones(names: set[str]) -> list[tuple[str, str]]:
    pairs = [(a, b) for a, b in BONES if a in names and b in names]
    chain = [("head_top", "chin"), ("l_shoulder", "r_shoulder"), ("l_hip", "r_hip")]
    chain += [("l_shoulder", "l_hip"), ("r_shoulder", "r_hip"), ("chin", "l_shoulder")]
    chain += [("chin", "r_shoulder")]
    return pairs + [(a, b) for a, b in chain if a in names and b in names]


def draw_skeleton(
    frame: np.ndarray, points: Mapping[str, list[float]], label: str = ""
) -> np.ndarray:
    """RGB frame with the skeleton and points drawn (confidence 0 points are hollow, orange)."""
    img = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR).copy()
    for a, b in _bones(set(points)):
        pa, pb = points[a], points[b]
        cv2.line(
            img,
            (round(pa[0]), round(pa[1])),
            (round(pb[0]), round(pb[1])),
            (255, 255, 0),
            1,
            cv2.LINE_AA,
        )
    for name, p in points.items():
        c = (0, 255, 0) if p[2] >= 0.5 else (0, 200, 255) if p[2] > 0 else (0, 0, 255)
        centre = (round(p[0]), round(p[1]))
        cv2.circle(img, centre, 3, c, 1 if p[2] <= 0 else -1, cv2.LINE_AA)
        cv2.putText(
            img,
            name[:8],
            (centre[0] + 4, centre[1] - 3),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.3,
            (255, 255, 255),
            1,
            cv2.LINE_AA,
        )
    if label:
        cv2.putText(
            img, label, (6, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA
        )
    return cv2.cvtColor(img, cv2.COLOR_BGR2RGB)


def preview(
    project: Project,
    shot: str,
    char: str,
    out_dir: str | Path,
    frames: list[int] | None = None,
    step: int = 12,
) -> list[Path]:
    """Write PNGs of the source frames with the tracked skeleton drawn on them.

    Green points: confident; orange: low confidence; red hollow: interpolated / not visible.
    """
    doc = read_existing(project, shot, char)
    if doc is None or not doc["tracked"]:
        raise UserInputError(f"no tracks for {shot}/{char}; run `thunkin track run` first")
    span = project.shot(shot)
    wanted = frames or list(range(span.start_frame, span.end_frame + 1, max(1, step)))
    src = project.frames(shot)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for t in wanted:
        if str(t) not in doc["tracked"]:
            raise UserInputError(f"frame {t} has no tracked points")
        img = draw_skeleton(src.get(t), doc["tracked"][str(t)], f"frame {t}")
        path = out / frame_name(t)
        cv2.imwrite(str(path), cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
        paths.append(path)
    return paths
