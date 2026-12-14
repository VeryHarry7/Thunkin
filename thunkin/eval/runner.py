"""Evaluate a project directory against its ground truth and report against the targets.

`evaluate(project_dir, gt_dir, stages=[...])` discovers which stage outputs exist, computes the
applicable metrics, matches them to the targets in `targets.yaml` and returns a `Report`. A stage
whose outputs do not exist is "not run" (a row per target, no number); a stage whose outputs are
broken is "error" with the message. Everything goes through `thunkin.io.project.Project` paths.

Conventions the runner expects from stages (beyond ARCHITECTURE section 2):
  * plate hole: if the plate stage records the dilated hole it used as 0/255 masks in
    `<char_dir>/cache/holes/%06d.png`, `plate_psnr` and the composite region use it; otherwise
    the runner dilates the GT character-plus-shadow mask by 6 px and says so in the row's detail.
  * warp: `<edit_dir>/cache/warp_eval.json` = {"warped": {frame: {name: [x, y]}},
    "targets": {frame: {name: [x, y]}}} enables `warp_target_error`.
"""

import json
import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from thunkin.eval import metrics as M
from thunkin.eval.regions import composite_region, hard_mask, hole_mask
from thunkin.eval.targets import STAGES, Target, default_targets
from thunkin.fixtures.export import read_gt_background, read_gt_json, read_gt_masks
from thunkin.io.frames import frame_name
from thunkin.io.project import Project

DEFAULT_STAGES = STAGES
PASS, FAIL, NOT_RUN, ERROR, INFO = "pass", "fail", "not_run", "error", "info"
_RANK = {s: i for i, s in enumerate(STAGES)}


class NotRun(Exception):
    """Raised inside a stage evaluator when the outputs it needs do not exist."""


@dataclass
class Result:
    """One row of a report: a measured value, or a target with nothing (valid) to measure."""

    stage: str
    metric: str
    fixture: str
    status: str
    value: float | None = None
    target_id: str | None = None
    comparator: str = ""
    threshold: float | None = None
    params: dict[str, Any] = field(default_factory=dict)
    detail: str = ""

    @property
    def qualifier(self) -> str:
        return ", ".join(f"{k}={v}" for k, v in self.params.items())

    @property
    def target_text(self) -> str:
        return "" if self.threshold is None else f"{self.comparator} {self.threshold:g}"


@dataclass
class Report:
    results: list[Result] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def rows(self, stage: str | None = None, fixtures: Iterable[str] | None = None) -> list[Result]:
        fx = None if fixtures is None else set(fixtures)
        return [
            r
            for r in self.results
            if (stage is None or r.stage == stage) and (fx is None or r.fixture in fx)
        ]

    def failures(
        self, stage: str | None = None, fixtures: Iterable[str] | None = None
    ) -> list[Result]:
        return [r for r in self.rows(stage, fixtures) if r.status in (FAIL, ERROR)]

    def value(self, metric: str, fixture: str, **params: Any) -> float | None:
        """The measured value for (metric, fixture, params subset); None if absent."""
        for r in self.results:
            if (
                r.metric == metric
                and r.fixture == fixture
                and r.value is not None
                and all(r.params.get(k) == v for k, v in params.items())
            ):
                return r.value
        return None

    def merge(self, other: "Report") -> "Report":
        notes = self.notes + [n for n in other.notes if n not in self.notes]
        return Report(self.results + other.results, notes)

    def counts(self) -> dict[str, int]:
        out = {s: 0 for s in (PASS, FAIL, NOT_RUN, ERROR, INFO)}
        for r in self.results:
            out[r.status] += 1
        return out

    def to_markdown(self, title: str = "Thunkin evaluation report", sheets: Sequence = ()) -> str:
        return render_markdown(self, title, sheets)


# ---------------------------------------------------------------------------------------------
# reading outputs


def _read_png(path: Path, mode: str) -> np.ndarray:
    with Image.open(path) as im:
        return np.array(im.convert(mode), dtype=np.uint8)


class _Ctx:
    """Everything one `evaluate` call needs; GT is loaded lazily and cached."""

    def __init__(self, project: Project, gt_dir: Path, char_id: str | None) -> None:
        self.project = project
        self.gt_dir = gt_dir
        self.meta = read_gt_json(gt_dir, "meta")
        self.fixture: str = self.meta["fixture_id"]
        self.char = char_id or self.meta.get("character", "c1")
        self.measurements: list[Result] = []
        self.notes: list[str] = []
        self._gt: dict[str, Any] = {}
        self._holes: dict[int, np.ndarray] = {}
        self._hole_source: set[str] = set()
        self._identity: dict[str, tuple[float, str]] = {}
        self._frames: dict[str, tuple[dict, dict]] = {}

    # -- ground truth
    def gt_masks(self, kind: str = "character", occ_id: str | None = None) -> dict[int, np.ndarray]:
        key = f"mask/{kind}/{occ_id}"
        if key not in self._gt:
            self._gt[key] = read_gt_masks(self.gt_dir, kind, occ_id)
        return self._gt[key]

    def gt_background(self) -> dict[int, np.ndarray]:
        if "bg" not in self._gt:
            self._gt["bg"] = read_gt_background(self.gt_dir)
        return self._gt["bg"]

    def gt_json(self, name: str) -> dict:
        if name not in self._gt:
            self._gt[name] = read_gt_json(self.gt_dir, name)
        return self._gt[name]

    # -- project layout
    def span(self, sid: str) -> range:
        s = self.project.shot(sid)
        return range(s.start_frame, s.end_frame + 1)

    def gather(self, directory_of: Callable[[str], Path], mode: str) -> dict[int, np.ndarray]:
        """Read `directory_of(shot)` for every shot whose directory exists; NotRun if none."""
        out: dict[int, np.ndarray] = {}
        for sid in self.project.shot_ids():
            d = directory_of(sid)
            if not d.is_dir():
                continue
            for t in self.span(sid):
                p = d / frame_name(t)
                if not p.is_file():
                    raise FileNotFoundError(f"missing output frame {p}")
                out[t] = _read_png(p, mode)
        if not out:
            raise NotRun
        return out

    def gather_alpha(self, directory_of: Callable[[str], Path]) -> dict[int, np.ndarray]:
        """Hard masks (alpha > 127) of full-frame RGBA layers, one per frame."""
        out: dict[int, np.ndarray] = {}
        for sid in self.project.shot_ids():
            d = directory_of(sid)
            if not d.is_dir():
                continue
            for t in self.span(sid):
                p = d / frame_name(t)
                if not p.is_file():
                    raise FileNotFoundError(f"missing output frame {p}")
                out[t] = hard_mask(_read_png(p, "RGBA"))
        if not out:
            raise NotRun
        return out

    def edit_ids(self) -> list[str]:
        ids: set[str] = set()
        for sid in self.project.shot_ids():
            d = self.project.char_dir(sid, self.char) / "edits"
            if d.is_dir():
                ids.update(p.name for p in d.iterdir() if p.is_dir())
        return sorted(ids)

    def edit_doc(self, edit_id: str) -> dict:
        for sid in self.project.shot_ids():
            p = self.project.edit_json_path(sid, self.char, edit_id)
            if p.is_file():
                return Project.read_doc("edit", p)
        raise FileNotFoundError(f"no edit.json for edit {edit_id}")

    def edit_dirs(self, edit_id: str) -> list[Path]:
        return [self.project.edit_dir(s, self.char, edit_id) for s in self.project.shot_ids()]

    # -- plate hole (single definition; see module docstring)
    def holes(self, frames: Iterable[int]) -> dict[int, np.ndarray]:
        frames = list(frames)
        char_gt, shadow_gt = self.gt_masks("character"), self.gt_masks("shadow")
        for sid in self.project.shot_ids():
            rec = self.project.char_dir(sid, self.char) / "cache" / "holes"
            span = self.span(sid)
            todo = [t for t in frames if t in span and t not in self._holes]
            if not todo:
                continue
            recorded = rec.is_dir() and all((rec / frame_name(t)).is_file() for t in todo)
            for t in todo:
                if recorded:
                    self._holes[t] = _read_png(rec / frame_name(t), "L") > 0
                else:
                    self._holes[t] = hole_mask(char_gt[t], shadow_gt[t])
            self._hole_source.add("recorded" if recorded else "fallback")
        return {t: self._holes[t] for t in frames}

    @property
    def hole_note(self) -> str:
        src = self._hole_source
        if src == {"recorded"}:
            return "hole: recorded by plate stage"
        if src == {"fallback"}:
            return "hole: FALLBACK, GT character+shadow dilated 6 px (no cache/holes recorded)"
        return "hole: mixed recorded and fallback" if src else ""

    # -- measuring
    def measure(self, stage: str, metric: str, fn: Callable[[], Any], **params: Any) -> None:
        """Run one metric; record a value, an error row, or nothing if outputs are missing."""
        try:
            out = fn()
        except NotRun:
            return
        except M.NoData as exc:
            self.notes.append(f"{self.fixture} {metric}: not applicable ({exc})")
            return
        except Exception as exc:
            self.measurements.append(
                Result(stage, metric, self.fixture, ERROR, params=params, detail=_err(exc))
            )
            return
        value, detail = out if isinstance(out, tuple) else (out, "")
        self.measurements.append(
            Result(stage, metric, self.fixture, INFO, float(value), params=params, detail=detail)
        )


def _err(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------------------------------------
# stage evaluators


def _eval_shots(c: _Ctx) -> None:
    def run() -> float:
        if not (c.project.logs_dir / "shots.json").is_file():
            raise NotRun
        ids = c.project.shot_ids()
        detected = [c.project.shot(s).start_frame for s in ids][1:]
        expected = c.gt_json("shots")["cut_frames"]
        return M.shot_boundary_f1(
            detected, expected
        ), f"detected {sorted(detected)} vs GT {expected}"

    c.measure("shots", "shot_boundary_f1", run)


def _eval_segment(c: _Ctx) -> None:
    box: dict[str, Any] = {}

    def load() -> tuple[dict, dict]:
        if "pred" not in box:
            pred = c.gather(lambda s: c.project.masks_dir(s, c.char, "character"), "L")
            gt = c.gt_masks("character")
            box["pred"], box["gt"] = pred, {t: gt[t] for t in pred}
        return box["pred"], box["gt"]

    c.measure("segment", "mask_iou", lambda: M.mask_iou(*load()))
    c.measure("segment", "mask_boundary_f", lambda: M.mask_boundary_f(*load()))

    def shadow() -> float:
        pred = c.gather(lambda s: c.project.masks_dir(s, c.char, "shadow"), "L")
        gt = c.gt_masks("shadow")
        return M.shadow_iou(pred, {t: gt[t] for t in pred})

    c.measure("segment", "shadow_iou", shadow)

    for occ in c.meta.get("occluder_ids", []):

        def spill(occ: str = occ) -> float:
            pred = c.gather(lambda s: c.project.masks_dir(s, c.char, "occluders", occ), "L")
            gt = c.gt_masks("occluders", occ)
            return M.occluder_spill(pred, {t: gt[t] for t in pred})

        c.measure("segment", "occluder_spill", spill, occluder=occ)


def _eval_plate(c: _Ctx) -> None:
    box: dict[str, Any] = {}

    def load() -> tuple[dict, dict, dict]:
        if "plate" not in box:
            plate = c.gather(lambda s: c.project.plate_dir(s, c.char), "RGB")
            bg = c.gt_background()
            box["plate"] = plate
            box["bg"] = {t: bg[t] for t in plate}
            box["hole"] = c.holes(plate)
        return box["plate"], box["bg"], box["hole"]

    def psnr() -> tuple[float, str]:
        v = M.plate_psnr(*load())
        return v, c.hole_note

    def flicker() -> tuple[float, str]:
        return M.plate_temporal_flicker(*load()), c.hole_note

    c.measure("plate", "plate_psnr", psnr)
    c.measure("plate", "plate_temporal_flicker", flicker)

    def outside() -> tuple[float, str]:
        return M.plate_outside_hole_residual(*load()), c.hole_note

    c.measure("plate", "plate_outside_hole_residual", outside)


def _factor(doc: dict) -> float | None:
    for op in doc["operations"]:
        if op["type"] == "scale":
            return float(op["factor"])
    return None


def _recorded_anchor_y(c: _Ctx, edit_id: str, first: int, last: int) -> list[float] | None:
    """y of the smoothed anchors the transform stage recorded, or None if any shot lacks them."""
    ys: dict[int, float] = {}
    found = False
    for sid in c.project.shot_ids():
        p = c.project.anchors_json_path(sid, c.char, edit_id)
        if not p.is_file():
            continue
        found = True
        doc = json.loads(p.read_text())
        for k, pt in (doc.get("anchors") or {}).items():
            if pt is not None:
                ys[int(k)] = float(pt[1])
    if not found:
        return None
    return [ys.get(t, math.nan) for t in range(first, last + 1)]


def _recorded_anchor_mode(c: _Ctx, edit_id: str) -> str | None:
    """`mode` of the recorded anchors (first shot that has them), or None."""
    for sid in c.project.shot_ids():
        p = c.project.anchors_json_path(sid, c.char, edit_id)
        if p.is_file():
            return json.loads(p.read_text()).get("mode")
    return None


def _cut_off_contact(
    out: dict[int, np.ndarray], gt: dict[int, np.ndarray], anchors: dict, factor: float
) -> tuple[float, str]:
    """ground_contact_error where the feet are below the frame edge (grounded, contact not
    visible): the output's feet row is not visible, so it is inferred from the top row and the
    factor, `top_out - 1 + factor * (gt_y - top_src + 1)` (pixel rows; the source character
    spans top_src - 0.5 .. gt_y + 0.5), and compared with the GT ground row. Frames whose
    output touches the top edge are skipped."""
    errs = []
    for t, o in out.items():
        a = anchors[str(t)]
        if not (a["grounded"] and not a["contact_visible"]) or not np.any(gt[t]):
            continue
        rows_o = np.flatnonzero(o.any(axis=1))
        if len(rows_o) == 0 or rows_o[0] == 0:
            continue
        top_src = float(np.flatnonzero(gt[t].any(axis=1))[0])
        bottom = float(rows_o[0]) - 1.0 + factor * (a["y"] - top_src + 1.0)
        errs.append(abs(bottom - a["y"]))
    if not errs:
        raise M.NoData("ground_contact_error: no grounded frame with a visible output")
    return float(
        np.mean(errs)
    ), f"feet cut off: feet row inferred from the top row ({len(errs)} frames)"


def _eval_scale(c: _Ctx) -> None:
    for edit_id in c.edit_ids():
        _scale_edit(c, edit_id)


def _scale_edit(c: _Ctx, edit_id: str) -> None:
    try:
        factor = _factor(c.edit_doc(edit_id))
        if factor is None:
            return
        out = c.gather_alpha(lambda s: c.project.transformed_dir(s, c.char, edit_id))
    except NotRun:
        return
    except Exception as exc:
        err = Result(
            "scale", "(edit)", c.fixture, ERROR, params={"edit": edit_id}, detail=_err(exc)
        )
        c.measurements.append(err)
        return
    params = {"edit": edit_id, "factor": factor}
    gt = c.gt_masks("character")
    src = {t: gt[t] for t in out}
    anchors = c.gt_json("anchor")["frames"]
    bottom, ref, gt_y, grounded = [], [], [], []
    for t in range(min(out), max(out) + 1):
        a = anchors[str(t)]
        has_gt = bool(np.any(gt[t]))
        bottom.append(M.mask_lowest_row(out[t]) if t in out else math.nan)
        feet_visible = has_gt and (a["contact_visible"] or not a["grounded"])
        # the lowest GT mask row equals round(y - lift_px) whenever the feet are visible
        ref.append(math.floor(a["y"] - a["lift_px"] + 0.5) if feet_visible else math.nan)
        gt_y.append(a["y"])
        grounded.append(bool(a["grounded"] and a["contact_visible"] and has_gt))
    c.measure("scale", "scale_accuracy", lambda: M.scale_accuracy(src, out, factor), **params)
    rec = _recorded_anchor_y(c, edit_id, min(out), max(out))
    if rec is not None and _recorded_anchor_mode(c, edit_id) == "ground":
        # a ground anchor stays on the ground row by design (also mid-jump and with the feet
        # below the frame), so its reference is the GT ground row wherever the character is seen
        ref = [
            a if np.any(gt[t]) else math.nan
            for t, a in zip(range(min(out), max(out) + 1), gt_y, strict=True)
        ]

    def jitter() -> tuple[float, str]:
        if rec is None:
            return M.anchor_jitter(bottom, ref), "FALLBACK (output mask)"
        return M.anchor_jitter(rec, ref), "anchors: recorded by transform stage"

    def contact() -> float | tuple[float, str]:
        try:
            return M.ground_contact_error(bottom, gt_y, grounded)
        except M.NoData:
            return _cut_off_contact(out, gt, anchors, factor)

    c.measure("scale", "anchor_jitter", jitter, **params)
    c.measure("scale", "ground_contact_error", contact, **params)


def _edit_identity(c: _Ctx, edit_id: str) -> tuple[float, str]:
    """untouched_identity of one edit's composite (cached; shared by composite and warp)."""
    if edit_id not in c._identity:
        comp = c.gather(lambda s: c.project.composite_dir(s, c.char, edit_id), "RGB")
        has_char = any(
            c.project.transformed_dir(s, c.char, edit_id, "character").is_dir()
            for s in c.project.shot_ids()
        )
        if not has_char:
            raise ValueError("composite exists but transformed/character is missing: no region")
        holes = c.holes(comp)
        region: dict[int, np.ndarray] = {}
        for sid in c.project.shot_ids():
            dc = c.project.transformed_dir(sid, c.char, edit_id, "character")
            ds = c.project.transformed_dir(sid, c.char, edit_id, "shadow")
            for t in c.span(sid):
                if t not in comp:
                    continue
                ch = _read_png(dc / frame_name(t), "RGBA")
                sh = _read_png(ds / frame_name(t), "RGBA") if ds.is_dir() else None
                region[t] = composite_region(holes[t], ch, sh)
        src = {t: _read_png(c.project.frame_path(t), "RGB") for t in comp}
        c._identity[edit_id] = (M.untouched_identity(comp, src, region), c.hole_note)
        c._frames[edit_id] = (comp, src)
    return c._identity[edit_id]


def _eval_composite(c: _Ctx) -> None:
    for edit_id in c.edit_ids():
        if not any(
            c.project.composite_dir(s, c.char, edit_id).is_dir() for s in c.project.shot_ids()
        ):
            continue
        c.measure(
            "composite", "untouched_identity", lambda e=edit_id: _edit_identity(c, e), edit=edit_id
        )
        for occ in c.meta.get("occluder_ids", []):

            def occluder(e: str = edit_id, occ: str = occ) -> float:
                _edit_identity(c, e)
                comp, src = c._frames[e]
                gt = c.gt_masks("occluders", occ)
                return M.occluder_integrity(comp, src, {t: gt[t] for t in comp})

            c.measure("composite", "occluder_integrity", occluder, edit=edit_id, occluder=occ)


def _eval_track(c: _Ctx) -> None:
    def run() -> float:
        tracked: dict[str, Any] = {}
        gt = c.gt_json("control_points")["tracked"]
        covered: set[str] = set()
        for sid in c.project.shot_ids():
            p = c.project.control_points_path(sid, c.char)
            if not p.is_file():
                continue
            doc = Project.read_doc("control_points", p)
            if doc["tracked"]:
                tracked.update(doc["tracked"])
                covered.update(str(t) for t in c.span(sid))
        if not tracked:
            raise NotRun
        return M.track_error(tracked, {k: v for k, v in gt.items() if k in covered})

    c.measure("track", "track_error", run)


def _eval_warp(c: _Ctx) -> None:
    for edit_id in c.edit_ids():
        try:
            doc = c.edit_doc(edit_id)
        except FileNotFoundError:
            continue
        if not any(op["type"] == "proportions" for op in doc["operations"]):
            continue
        params = {"edit": edit_id}

        def target_err(e: str = edit_id) -> float:
            for d in c.edit_dirs(e):
                p = d / "cache" / "warp_eval.json"
                if p.is_file():
                    j = json.loads(p.read_text("utf-8"))
                    return M.warp_target_error(j["warped"], j["targets"])
            raise NotRun

        c.measure("warp", "warp_target_error", target_err, **params)
        if any(c.project.composite_dir(s, c.char, edit_id).is_dir() for s in c.project.shot_ids()):
            c.measure(
                "warp", "untouched_identity", lambda e=edit_id: _edit_identity(c, e), **params
            )


def _eval_pipeline(c: _Ctx) -> None:
    for p in sorted(c.project.logs_dir.glob("*.json")) if c.project.logs_dir.is_dir() else []:
        if p.stem == "stage_state":  # `thunkin run` bookkeeping, not a stage log (WP-07)
            continue
        c.measure("pipeline", "wall_time_s", lambda p=p: M.wall_time_s(p), log=p.stem)


_EVALUATORS: dict[str, Callable[[_Ctx], None]] = {
    "shots": _eval_shots,
    "segment": _eval_segment,
    "plate": _eval_plate,
    "scale": _eval_scale,
    "composite": _eval_composite,
    "track": _eval_track,
    "warp": _eval_warp,
    "pipeline": _eval_pipeline,
}


# ---------------------------------------------------------------------------------------------
# targets


def _apply_targets(
    fixture: str, stages: Sequence[str], measured: list[Result], targets: Sequence[Target]
) -> list[Result]:
    out: list[Result] = []
    covered: set[tuple[str, str]] = set()  # (target id, which `where` value)
    for r in measured:
        tgt = next(
            (
                t
                for t in targets
                if t.stage == r.stage
                and t.metric == r.metric
                and fixture in t.fixtures
                and t.matches(r.params)
            ),
            None,
        )
        if tgt is None:
            out.append(r)
            continue
        r.target_id, r.comparator, r.threshold = tgt.id, tgt.comparator, tgt.threshold
        if r.status != ERROR:
            r.status = PASS if tgt.check(r.value) else FAIL
        out.append(r)
        covered.add((tgt.id, repr(sorted((k, r.params.get(k)) for k in tgt.where))))
    for t in targets:
        if t.stage not in stages or fixture not in t.fixtures:
            continue
        combos = [{k: v} for k, vs in t.where.items() for v in vs] if t.where else [{}]
        for combo in combos:
            key = (t.id, repr(sorted((k, v) for k, v in combo.items())))
            if key in covered:
                continue
            out.append(
                Result(
                    t.stage,
                    t.metric,
                    fixture,
                    NOT_RUN,
                    target_id=t.id,
                    comparator=t.comparator,
                    threshold=t.threshold,
                    params=combo,
                    detail=t.note,
                )
            )
    out.sort(key=lambda r: (_RANK.get(r.stage, 99), r.metric))
    return out


def evaluate(
    project_dir: str | Path,
    gt_dir: str | Path,
    stages: Sequence[str] | None = None,
    *,
    char_id: str | None = None,
    targets: Sequence[Target] | None = None,
) -> Report:
    """Evaluate one fixture's project directory against its `gt/`.

    `stages` limits the work (default: all of `thunkin.eval.targets.STAGES`). Outputs that do not
    exist give "not run" rows for the targets that would have applied; outputs that exist but
    cannot be evaluated give "error" rows. Metrics with no target are reported as "info".
    """
    stages = list(stages or DEFAULT_STAGES)
    for s in stages:
        if s not in _EVALUATORS:
            raise ValueError(f"unknown stage {s!r}; choose from {', '.join(STAGES)}")
    ctx = _Ctx(Project.open(project_dir), Path(gt_dir), char_id)
    for s in stages:
        try:
            _EVALUATORS[s](ctx)
        except Exception as exc:
            ctx.measurements.append(Result(s, "(stage)", ctx.fixture, ERROR, detail=_err(exc)))
    rows = _apply_targets(ctx.fixture, stages, ctx.measurements, list(targets or default_targets()))
    return Report(rows, ctx.notes)


def fixture_dirs(root: str | Path) -> list[Path]:
    """Fixture directories (each holding `project/` and `gt/`) at or directly under `root`."""
    root = Path(root)
    if (root / "project").is_dir() and (root / "gt").is_dir():
        return [root]
    return sorted(p for p in root.iterdir() if (p / "project").is_dir() and (p / "gt").is_dir())


def evaluate_fixtures(
    root: str | Path, only: Iterable[str] | None = None, stages: Sequence[str] | None = None
) -> Report:
    """Evaluate every fixture under `root` (optionally only the given ids) into one report."""
    want = None if only is None else {o.upper() for o in only}
    report = Report()
    for d in fixture_dirs(root):
        if want is not None and d.name.split("_")[0].upper() not in want:
            continue
        report = report.merge(evaluate(d / "project", d / "gt", stages))
    return report


# ---------------------------------------------------------------------------------------------
# presentation


def _fmt(r: Result) -> str:
    if r.value is None:
        return "-"
    return f"{r.value:.2f}" if r.metric in ("plate_psnr", "wall_time_s") else f"{r.value:.4f}"


_LABEL = {PASS: "PASS", FAIL: "**FAIL**", NOT_RUN: "not run", ERROR: "**ERROR**", INFO: "info"}


def render_markdown(report: Report, title: str, sheets: Sequence = ()) -> str:
    c = report.counts()
    lines = [
        f"# {title}",
        "",
        f"Fixtures: {', '.join(sorted({r.fixture for r in report.results})) or 'none'}. "
        f"{c[PASS]} pass, {c[FAIL]} fail, {c[ERROR]} error, {c[NOT_RUN]} not run, "
        f"{c[INFO]} measured without a target.",
        "",
    ]

    def table(rows: list[Result]) -> list[str]:
        out = [
            "| Stage | Metric | Fixture | Parameters | Target | Measured | Status | Detail |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for r in rows:
            d = r.detail.replace("|", "/").replace("\n", " ")
            out.append(
                f"| {r.stage} | {r.metric} | {r.fixture} | {r.qualifier} | {r.target_text} | "
                f"{_fmt(r)} | {_LABEL[r.status]} | {d} |"
            )
        return out

    with_target = [r for r in report.results if r.status != INFO]
    info = [r for r in report.results if r.status == INFO]
    lines += ["## Targets (docs/EVALUATION.md section 4)", ""] + table(with_target) + [""]
    pipeline = [t for t in default_targets() if not t.fixtures]
    for t in pipeline:
        lines.append(f"- `{t.metric}` {t.comparator} {t.threshold:g}: n/a here ({t.note}).")
    if pipeline:
        lines.append("")
    if info:
        lines += ["## Other measurements (no target)", ""] + table(info) + [""]
    if report.notes:
        lines += ["## Notes", ""] + [f"- {n}" for n in report.notes] + [""]
    if sheets:
        lines += ["## Contact sheets", ""] + [f"- ![{Path(s).stem}]({s})" for s in sheets] + [""]
    return "\n".join(lines)


def format_failures(rows: Sequence[Result]) -> str:
    """Fixed-width text table of result rows (used in assertion messages)."""
    head = ("target", "stage", "metric", "fixture", "params", "want", "got", "status", "detail")
    body = [
        (
            r.target_id or "",
            r.stage,
            r.metric,
            r.fixture,
            r.qualifier,
            r.target_text,
            _fmt(r),
            r.status,
            r.detail,
        )
        for r in rows
    ]
    widths = [max(len(str(x)) for x in col) for col in zip(head, *body, strict=True)]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    return "\n".join([fmt.format(*head), *(fmt.format(*(str(x) for x in b)) for b in body)])


def assert_targets(
    report: Report,
    stage: str,
    fixtures: Iterable[str] | None = None,
    *,
    allow_not_run: bool = False,
) -> None:
    """Raise AssertionError with a table of every failing target row of `stage`.

    Fails on "fail" and "error" rows and, unless `allow_not_run`, on "not run" rows (a stage test
    that forgot to produce its outputs must not pass vacuously). `fixtures` limits the rows
    considered. It is also an error to ask about a stage that has no target rows at all.
    """
    rows = [r for r in report.rows(stage, fixtures) if r.target_id is not None]
    if not rows:
        raise AssertionError(f"assert_targets: the report has no target rows for stage {stage!r}")
    bad = [
        r for r in rows if r.status in (FAIL, ERROR) or (r.status == NOT_RUN and not allow_not_run)
    ]
    if bad:
        raise AssertionError(
            f"{len(bad)} of {len(rows)} {stage} target(s) not met:\n{format_failures(bad)}"
        )
