"""Write fixtures to disk: a project directory plus a `gt/` sibling with exact ground truth.

Layout produced for each fixture (`<out>/F01_walk_static/`):

    clip.mp4                 lossy encode of the frames (what a user would feed `thunkin init`)
    project/                 a valid project directory; source/frames are the lossless renders
    gt/
      masks/character/%06d.png          visible character, 0/255, global frame index
      masks/shadow/%06d.png             visible shadow (all zero when the scene has none)
      masks/occluders/<id>/%06d.png     occluders (F03 pillar, F09 nearer figure)
      background/%06d.png               scene with the character and its shadow hidden
      anchor.json  control_points.json  shots.json  prompts.json  meta.json

`project/` contains shot.json files (camera "unknown", the true camera is in gt/shots.json) and a
default prompts.json per shot so that later stages can run without user input.
"""

import json
import logging
import os
import shutil
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from thunkin.errors import ContractError, UserInputError
from thunkin.fixtures import scenes
from thunkin.fixtures.figure import CONTROL_POINT_NAMES
from thunkin.io import ffmpeg
from thunkin.io.frames import frame_name
from thunkin.io.project import Project
from thunkin.types import Frame, Mask, ShotSpan

log = logging.getLogger("thunkin.fixtures")

MIN_CLIP_PSNR_DB = 30.0  # decoded mp4 vs lossless frames; a sanity check, not a quality target


def parse_only(only: str | None) -> list[str]:
    """Resolve 'F01,walk_pan' style selections to fixture ids, in canonical order."""
    if not only:
        return list(scenes.FIXTURES)
    by_name = {v: k for k, v in scenes.FIXTURE_NAMES.items()}
    picked: set[str] = set()
    for tok in (t.strip() for t in only.split(",") if t.strip()):
        key = tok.upper() if tok.upper() in scenes.FIXTURES else by_name.get(tok.lower())
        if key is None:
            raise UserInputError(
                f"unknown fixture '{tok}'; choose from {', '.join(scenes.FIXTURES)} "
                f"or {', '.join(by_name)}"
            )
        picked.add(key)
    return [k for k in scenes.FIXTURES if k in picked]


# ---- small PNG helpers -------------------------------------------------------------------------
_PNG_FAST = [cv2.IMWRITE_PNG_COMPRESSION, 1, cv2.IMWRITE_PNG_STRATEGY, cv2.IMWRITE_PNG_STRATEGY_RLE]


def _save_png(path: Path, arr: np.ndarray) -> None:
    """Fast lossless PNG (RGB or single-channel). This is the OpenCV boundary: RGB -> BGR."""
    data = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR) if arr.ndim == 3 else arr
    if not cv2.imwrite(str(path), data, _PNG_FAST):
        raise ContractError(f"could not write {path}")


def _write_seq(directory: Path, arrays: dict[int, np.ndarray]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for i, a in arrays.items():
        _save_png(directory / frame_name(i), a)


def _write_mask_seq(directory: Path, masks: dict[int, np.ndarray]) -> None:
    for i, m in masks.items():
        if m.dtype != np.uint8 or not np.isin(m, (0, 255)).all():
            raise ContractError(f"ground-truth mask {i} in {directory} is not uint8 0/255")
    _write_seq(directory, masks)


# ---- ground-truth readers (for tests and the eval harness) -------------------------------------
def read_gt_masks(
    gt_dir: str | Path, kind: str = "character", occ_id: str | None = None
) -> dict[int, Mask]:
    base = Path(gt_dir) / "masks"
    directory = base / "occluders" / occ_id if kind == "occluders" else base / kind
    if kind == "occluders" and not occ_id:
        raise ValueError("occ_id is required for kind='occluders'")
    out: dict[int, Mask] = {}
    for path in sorted(directory.glob("*.png")):
        with Image.open(path) as im:
            out[int(path.stem)] = np.array(im, dtype=np.uint8)
    if not out:
        raise ContractError(f"no ground-truth masks in {directory}")
    return out


def read_gt_background(gt_dir: str | Path) -> dict[int, Frame]:
    out: dict[int, Frame] = {}
    for path in sorted((Path(gt_dir) / "background").glob("*.png")):
        with Image.open(path) as im:
            out[int(path.stem)] = np.array(im.convert("RGB"), dtype=np.uint8)
    return out


def read_gt_json(gt_dir: str | Path, name: str) -> dict:
    return json.loads((Path(gt_dir) / f"{name}.json").read_text("utf-8"))


# ---- default prompts -----------------------------------------------------------------------------
def deepest_point(mask: np.ndarray) -> tuple[int, int]:
    """The (x, y) pixel of a mask farthest from its boundary (a safe place to click)."""
    dist = cv2.distanceTransform((mask > 0).astype(np.uint8), cv2.DIST_L2, 3)
    y, x = np.unravel_index(int(np.argmax(dist)), dist.shape)
    return int(x), int(y)


def _bbox(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    ys, xs = np.nonzero(mask)
    return None if len(ys) == 0 else (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()))


def pick_click_frame(fx: scenes.Fixture, shot: scenes.ShotGT) -> int:
    """Frame nearest the shot's middle where the character is fully visible (and, in F09,
    well separated from the second figure)."""
    idx = range(shot.start_frame, shot.end_frame + 1)
    areas = {i: int((fx.frames[i].char_mask > 0).sum()) for i in idx}
    best = max(areas.values())
    mid = (shot.start_frame + shot.end_frame) / 2
    other = fx.meta.get("second_figure_occluder_id")

    def ok(i: int) -> bool:
        if areas[i] < 0.97 * best:
            return False
        if other:
            a, b = _bbox(fx.frames[i].char_mask), _bbox(fx.frames[i].occluder_masks[other])
            if a is None or b is None:
                return False
            return a[0] - 12 > b[2] or b[0] - 12 > a[2]
        return True

    candidates = [i for i in idx if ok(i)]
    if not candidates:
        raise ContractError(f"{fx.dir_name}: no suitable click frame in {shot.shot_id}")
    return min(candidates, key=lambda i: abs(i - mid))


def default_prompts(fx: scenes.Fixture, shot: scenes.ShotGT) -> tuple[dict, int]:
    """A sensible prompts.json for one shot, and the frame it clicks on."""
    i = pick_click_frame(fx, shot)
    f = fx.frames[i]
    torso = [f.control_points[n] for n in ("l_shoulder", "r_shoulder", "l_hip", "r_hip")]
    x, y = int(round(np.mean([p[0] for p in torso]))), int(round(np.mean([p[1] for p in torso])))
    if f.char_mask[y, x] == 0:
        x, y = deepest_point(f.char_mask)
    doc: dict = {"character": [{"frame": i, "x": x, "y": y, "label": 1}]}
    second = fx.meta.get("second_figure_occluder_id")
    if second:  # negative click on the other figure
        nx, ny = deepest_point(f.occluder_masks[second])
        doc["character"].append({"frame": i, "x": nx, "y": ny, "label": 0})
    elif f.occluder_masks:
        doc["occluders"] = {
            k: [{"frame": i, "x": ox, "y": oy, "label": 1}]
            for k, m in f.occluder_masks.items()
            for ox, oy in [deepest_point(m)]
        }
    if f.shadow_mask.any():
        sx, sy = deepest_point(f.shadow_mask)
        doc["shadow"] = [{"frame": i, "x": sx, "y": sy, "label": 1}]
    return doc, i


# ---- writing one fixture -------------------------------------------------------------------------
def _psnr(a: np.ndarray, b: np.ndarray) -> float:
    mse = float(np.mean((a.astype(np.float32) - b.astype(np.float32)) ** 2))
    return 99.0 if mse == 0 else 10 * float(np.log10(255.0**2 / mse))


def _control_points_doc(fx: scenes.Fixture, user_placed_frame: int | None) -> dict:
    tracked = {
        str(i): {n: [x, y, c] for n, (x, y, c) in f.control_points.items()}
        for i, f in enumerate(fx.frames)
    }
    user: dict = {}
    if user_placed_frame is not None:
        pts = fx.frames[user_placed_frame].control_points
        user[str(user_placed_frame)] = {
            n: [int(round(x)), int(round(y))] for n, (x, y, c) in pts.items() if c > 0
        }
    return {"names": list(CONTROL_POINT_NAMES), "user_placed": user, "tracked": tracked}


def write_fixture(fx: scenes.Fixture, out_dir: str | Path, seed: int = 0) -> Path:
    """Write `fx` under `out_dir/<id>_<name>/` (replacing any previous copy)."""
    root = Path(out_dir) / fx.dir_name
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    n = len(fx.frames)
    frames = {i: f.rgb for i, f in enumerate(fx.frames)}

    # 1. render an MP4 from the lossless frames and create the project from it
    scratch = root / ".frames"
    _write_seq(scratch, frames)
    clip = root / "clip.mp4"
    ffmpeg.encode(scratch, clip, fx.fps)
    proj = Project.create(clip, root / "project")

    # 2. the project's own frame count/size must match, and the decoded clip must resemble the
    #    lossless frames; then replace source/frames with the lossless renders
    src = proj.manifest["source"]
    if (src["frame_count"], src["width"], src["height"]) != (n, scenes.W, scenes.H):
        raise ContractError(
            f"{fx.dir_name}: clip decoded to {src['frame_count']} frames "
            f"{src['width']}x{src['height']}, expected {n} frames {scenes.W}x{scenes.H}"
        )
    worst = 99.0
    for i in range(n):
        with Image.open(proj.frame_path(i)) as im:
            worst = min(worst, _psnr(np.array(im.convert("RGB")), frames[i]))
    if worst < MIN_CLIP_PSNR_DB:
        raise ContractError(
            f"{fx.dir_name}: decoded clip differs from frames (PSNR {worst:.1f} dB)"
        )
    shutil.rmtree(proj.frames_dir)
    os.replace(scratch, proj.frames_dir)
    for i in range(0, n, 7):  # spot-check the lossless frames bit for bit
        with Image.open(proj.frame_path(i)) as im:
            if not np.array_equal(np.array(im.convert("RGB")), frames[i]):
                raise ContractError(f"{fx.dir_name}: frame {i} was not written losslessly")
    proj.manifest["notes"] = (
        f"synthetic fixture {fx.dir_name}; source/frames are lossless renders, "
        "clip.mp4 is a lossy encode of them"
    )
    Project.write_doc("manifest", proj.manifest_path, proj.manifest)

    # 3. shots and default prompts
    prompts_all: dict[str, dict] = {}
    click_frames: dict[str, int] = {}
    for shot in fx.shots:
        span = ShotSpan(shot.shot_id, shot.start_frame, shot.end_frame)
        proj.add_shot(span, camera="unknown", characters=[scenes.CHAR_ID])
        doc, click = default_prompts(fx, shot)
        proj.write_doc("prompts", proj.prompts_path(shot.shot_id, scenes.CHAR_ID), doc)
        prompts_all[shot.shot_id] = doc
        click_frames[shot.shot_id] = click
    if fx.fixture_id == "F10":  # the user-placed seeds a tracker starts from
        first = fx.shots[0].shot_id
        cp = _control_points_doc(fx, click_frames[first])
        cp["tracked"] = {}
        proj.write_doc("control_points", proj.control_points_path(first, scenes.CHAR_ID), cp)

    # 4. ground truth
    gt = root / "gt"
    _write_mask_seq(gt / "masks" / "character", {i: f.char_mask for i, f in enumerate(fx.frames)})
    _write_mask_seq(gt / "masks" / "shadow", {i: f.shadow_mask for i, f in enumerate(fx.frames)})
    occ_ids = sorted({k for f in fx.frames for k in f.occluder_masks})
    for k in occ_ids:
        _write_mask_seq(
            gt / "masks" / "occluders" / k,
            {i: f.occluder_masks[k] for i, f in enumerate(fx.frames)},
        )
    _write_seq(gt / "background", {i: f.background_rgb for i, f in enumerate(fx.frames)})
    _write_json(
        gt / "anchor.json",
        {
            "convention": (
                "y is the ground-contact row (= the lowest row of the character mask when "
                "contact_visible). x is the mean x of the mask pixels in the bottom 3% of the "
                "mask bbox (ARCHITECTURE section 6) when contact_visible, else the pelvis x. "
                "grounded=false while the feet are off the ground (y is then the ground row "
                "below the figure). y may lie below the frame (F07)."
            ),
            "frames": {str(i): f.anchor_info for i, f in enumerate(fx.frames)},
        },
    )
    cp_doc = _control_points_doc(
        fx, click_frames[fx.shots[0].shot_id] if fx.fixture_id == "F10" else None
    )
    Project.write_doc("control_points", gt / "control_points.json", cp_doc)
    _write_json(
        gt / "shots.json",
        {
            "cut_frames": fx.cut_frames,
            "shots": [
                {
                    "shot_id": s.shot_id,
                    "start_frame": s.start_frame,
                    "end_frame": s.end_frame,
                    "camera": s.camera,
                }
                for s in fx.shots
            ],
        },
    )
    _write_json(gt / "prompts.json", prompts_all)
    _write_json(
        gt / "meta.json",
        {
            "fixture_id": fx.fixture_id,
            "name": fx.name,
            "seed": seed,
            "fps": fx.fps,
            "frame_count": n,
            "width": scenes.W,
            "height": scenes.H,
            "character": scenes.CHAR_ID,
            "occluder_ids": occ_ids,
            "has_shadow": any(f.shadow_mask.any() for f in fx.frames),
            "click_frames": click_frames,
            "min_clip_psnr_db": round(worst, 2),
            **fx.meta,
        },
    )
    return root


def _write_json(path: Path, obj: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1) + "\n", "utf-8")


def _generate_one(args: tuple[str, str, int]) -> tuple[str, float]:
    fid, out, seed = args
    t0 = time.perf_counter()
    write_fixture(scenes.build(fid, seed), out, seed)
    return fid, time.perf_counter() - t0


# ---- the whole set -------------------------------------------------------------------------------
@dataclass
class FixtureSet:
    """Handle to a directory of generated fixtures."""

    root: Path
    ids: list[str]
    seed: int = 0
    seconds: float = 0.0
    per_fixture_seconds: dict[str, float] = field(default_factory=dict)

    def dir(self, fixture_id: str) -> Path:
        return self.root / f"{fixture_id}_{scenes.FIXTURE_NAMES[fixture_id]}"

    def project_dir(self, fixture_id: str) -> Path:
        return self.dir(fixture_id) / "project"

    def gt_dir(self, fixture_id: str) -> Path:
        return self.dir(fixture_id) / "gt"

    def video(self, fixture_id: str) -> Path:
        return self.dir(fixture_id) / "clip.mp4"

    def project(self, fixture_id: str) -> Project:
        return Project.open(self.project_dir(fixture_id))

    def __getitem__(self, fixture_id: str) -> Path:
        return self.dir(fixture_id)


def default_jobs() -> int:
    return max(1, min(4, os.cpu_count() or 1))


def generate(
    out: str | Path, only: str | None = None, seed: int = 0, *, jobs: int | None = None
) -> FixtureSet:
    """Generate fixtures into `out`. Fixtures render in parallel processes (`jobs`, default
    min(4, cpu count)); use jobs=1 to render serially."""
    jobs = default_jobs() if jobs is None else jobs
    ids = parse_only(only)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    work = [(fid, str(out), seed) for fid in ids]
    if jobs > 1 and len(work) > 1:
        with ProcessPoolExecutor(max_workers=min(jobs, len(work))) as pool:
            results = list(pool.map(_generate_one, work))
    else:
        results = [_generate_one(w) for w in work]
    fs = FixtureSet(out, ids, seed, time.perf_counter() - t0, dict(results))
    _write_json(
        out / "fixtures.json",
        {
            "seed": seed,
            "fixtures": ids,
            "seconds": round(fs.seconds, 2),
            "per_fixture_seconds": {k: round(v, 2) for k, v in fs.per_fixture_seconds.items()},
        },
    )
    return fs
