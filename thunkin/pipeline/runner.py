"""`thunkin run`: every stage in order, skipping what is already up to date.

The stages are called through their own entry points (`detect_shots`, `run_segment`,
`build_plate`, `run_transform`, `run_composite`, `render_edit`); this module only decides which
of them have to run. A stage is skipped when `logs/stage_state.json` holds a token equal to the
one computed now (its parameters plus the tokens of the stages it reads) and its outputs are
complete, so changing only `--scale` re-runs transform, composite and render and nothing before.
"""

from __future__ import annotations

import importlib.util
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from thunkin import registry
from thunkin.errors import BackendUnavailable, UserInputError
from thunkin.io import ffmpeg
from thunkin.io.project import Project
from thunkin.pipeline.state import StageState, token
from thunkin.types import PointPrompt, ShotSpan

FORCE_STAGES = ("shots", "segment", "plate", "transform", "composite", "render")
# What has to run again when a stage is forced (its dependants, in pipeline order).
DOWNSTREAM = {
    "shots": FORCE_STAGES,
    "segment": ("segment", "plate", "transform", "composite", "render"),
    "plate": ("plate", "composite", "render"),
    "transform": ("transform", "composite", "render"),
    "composite": ("composite", "render"),
    "render": ("render",),
}
SCALE_RANGE = (0.25, 3.0)
BACKEND_KEYS = ("shots", "segment", "plate", "transform")
DEFAULTS = {"shots": "histogram", "plate": "median+telea", "transform": "affine"}


# ---- option parsing ----------------------------------------------------------------------------


def _ints(text: str, n: int, what: str, example: str) -> list[int]:
    parts = text.split(":")
    try:
        if len(parts) != n:
            raise ValueError
        return [int(round(float(p))) for p in parts]
    except ValueError:
        raise UserInputError(f"{what} must look like {example}, got '{text}'") from None


def parse_click(text: str, what: str = "--click", label: int = 1) -> PointPrompt:
    """'FRAME:X:Y' (frame number as in the source video, pixels from the top left)."""
    f, x, y = _ints(text, 3, what, "FRAME:X:Y, e.g. 36:410:300")
    return PointPrompt(f, x, y, label)


def parse_occluder_click(text: str) -> tuple[str, PointPrompt]:
    """'o1:FRAME:X:Y'."""
    occ, _, rest = text.partition(":")
    if not occ or not rest:
        raise UserInputError(
            f"--occluder-click must look like ID:FRAME:X:Y, e.g. o1:40:200:650, got '{text}'"
        )
    return occ, parse_click(rest, "--occluder-click", 1)


def parse_anchor(text: str) -> tuple[str, list[float] | None]:
    """'feet' | 'centroid' | 'point:FRAME:X:Y' (the frame is where you read the point) |
    'ground' | 'ground:Y' (Y = the ground row; returned as anchor_point [0, Y], x unused)."""
    if text in ("feet", "centroid", "ground"):
        return text, None
    if text.startswith("ground:"):
        try:
            return "ground", [0.0, float(text.split(":", 1)[1])]
        except ValueError:
            raise UserInputError(f"--anchor ground must look like ground:Y, got '{text}'") from None
    if text.startswith("point:"):
        parts = text.split(":")[1:]
        if len(parts) not in (2, 3):
            raise UserInputError(f"--anchor point must look like point:FRAME:X:Y, got '{text}'")
        try:
            x, y = float(parts[-2]), float(parts[-1])
        except ValueError:
            raise UserInputError(
                f"--anchor point must look like point:FRAME:X:Y, got '{text}'"
            ) from None
        return "point", [x, y]
    raise UserInputError(
        f"--anchor must be feet, centroid, point:FRAME:X:Y, ground or ground:Y, got '{text}'"
    )


def parse_backends(text: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in (t.strip() for t in (text or "").split(",") if t.strip()):
        key, eq, name = item.partition("=")
        if not eq or key not in BACKEND_KEYS or not name:
            raise UserInputError(
                f"--backends must look like segment=colorkey,plate=median+telea "
                f"(stages: {', '.join(BACKEND_KEYS)}), got '{item}'"
            )
        out[key] = name
    return out


def resolve_segment_backend(requested: str | None) -> tuple[str, list[str]]:
    """The segmentation backend to use and any warnings.

    Explicit choices are never second-guessed. Without one: sam2 when the `segment-ml` extra is
    installed and the pinned weights are already cached (no download is started silently),
    otherwise colorkey with a warning.
    """
    if requested:
        return requested, []
    why = ""
    if (
        importlib.util.find_spec("torch") is None
        or importlib.util.find_spec("transformers") is None
    ):
        why = "the segment-ml extra is not installed (pip install 'thunkin[segment-ml]')"
    else:
        try:
            from thunkin.segment.sam2 import weights_path

            weights_path("tiny", download=False)
            return "sam2", []
        except BackendUnavailable as exc:
            why = f"its weights are not cached ({str(exc).splitlines()[0][:120]})"
    return "colorkey", [
        f"sam2 is not available: {why}. Falling back to the colorkey backend, which only works "
        "on flat-coloured synthetic clips and is unreliable on real footage."
    ]


# ---- options and results -----------------------------------------------------------------------


@dataclass
class RunOptions:
    source: Path
    project: Path
    scale: float
    clicks: list[str] = field(default_factory=list)
    exclude_clicks: list[str] = field(default_factory=list)
    shadow_clicks: list[str] = field(default_factory=list)
    occluder_clicks: list[str] = field(default_factory=list)
    anchor: str = "feet"
    shot: str = "all"
    char: str = "c1"
    edit: str = "e001"
    backends: dict[str, str] = field(default_factory=dict)
    device: str = "cpu"
    preview: bool = False
    force: str | None = None
    compare: bool = True
    feather_px: float | None = None
    smoothing_frames: int = 7
    margin_px: int = 6
    min_shot_frames: int = 12
    shot_override: str | None = None
    fps: float | None = None
    remote_provider: str | None = None  # remote transform backends only (thunkin.remote)
    max_usd: float | None = None  # per remote job; default from the remote config ($2)


@dataclass
class RunResult:
    project: Path
    output: Path
    compare: Path | None
    executed: list[str]
    skipped: list[str]
    seconds: dict[str, float]
    warnings: list[str]
    total_s: float
    segment_backend: str


def _count_pngs(directory: Path) -> int:
    return sum(1 for _ in directory.glob("*.png")) if directory.is_dir() else 0


def source_dims(source: Path) -> tuple[int, int]:
    if source.is_dir():
        from PIL import Image

        first = next((p for p in sorted(source.iterdir()) if p.suffix.lower() == ".png"), None)
        if first is None:
            raise UserInputError(f"no .png files found in {source}")
        with Image.open(first) as im:
            return im.size
    info = ffmpeg.probe(source)
    return info.width, info.height


def _check_same_source(proj: Project, source: Path) -> None:
    src = proj.manifest["source"]
    if source.is_dir():
        same = src["path"] == str(source.resolve()) and src["frame_count"] == _count_pngs(source)
    else:
        from thunkin.io.project import _sha256

        same = src["sha256"] == _sha256(source)
    if not same:
        raise UserInputError(
            f"project {proj.root} was made from a different input than {source}; use another "
            "project directory (or delete this one) to start over"
        )


def _validate(o: RunOptions) -> None:
    if not SCALE_RANGE[0] <= o.scale <= SCALE_RANGE[1]:
        raise UserInputError(
            f"--scale must be between {SCALE_RANGE[0]:g} and {SCALE_RANGE[1]:g}, got {o.scale:g}"
        )
    if o.force is not None and o.force not in FORCE_STAGES:
        raise UserInputError(f"--force must be one of {', '.join(FORCE_STAGES)}, got '{o.force}'")
    if not o.edit.replace("_", "").isalnum() or not o.char.replace("_", "").isalnum():
        raise UserInputError("--edit and --char may only contain letters, digits and '_'")
    if o.smoothing_frames < 1 or o.margin_px < 0:
        raise UserInputError("--smoothing-frames must be >= 1 and --margin-px >= 0")


# ---- click planning ----------------------------------------------------------------------------


def _shot_of(spans: dict[str, ShotSpan], frame: int) -> str:
    for sid, s in spans.items():
        if s.start_frame <= frame <= s.end_frame:
            return sid
    raise UserInputError("frame is outside every shot")  # unreachable after range check


def plan_prompts(
    o: RunOptions, proj: Project, factor: float, say: Callable[[str], None]
) -> dict[str, dict[str, Any]]:
    """Write prompts.json for every shot that got clicks; return {shot: prompts doc} for the
    shots to edit. Without any click flag, shots that already have prompts.json are edited."""
    from thunkin.segment.prompts import Prompts, load_prompts

    spans = {sid: proj.shot(sid) for sid in proj.shot_ids()}
    if o.shot != "all" and o.shot not in spans:
        raise UserInputError(f"unknown shot '{o.shot}'; shots: {', '.join(spans)}")
    w, h = proj.width, proj.height

    tagged: list[tuple[str, str | None, PointPrompt]] = []  # (kind, occ_id, click)
    for c in o.clicks:
        tagged.append(("character", None, parse_click(c, "--click", 1)))
    for c in o.exclude_clicks:
        tagged.append(("character", None, parse_click(c, "--exclude-click", 0)))
    for c in o.shadow_clicks:
        tagged.append(("shadow", None, parse_click(c, "--shadow-click", 1)))
    for c in o.occluder_clicks:
        occ, p = parse_occluder_click(c)
        tagged.append(("occluders", occ, p))

    by_shot: dict[str, Prompts] = {}
    for kind, occ, p in tagged:
        if not 0 <= p.frame < proj.frame_count:
            raise UserInputError(
                f"click on frame {p.frame}: the clip has frames 0 to {proj.frame_count - 1}"
            )
        x, y = round(p.x * factor), round(p.y * factor)
        ow, oh = round(w / factor), round(h / factor)
        if not (0 <= x < w and 0 <= y < h):
            raise UserInputError(
                f"click ({p.x}, {p.y}) on frame {p.frame} is outside the {ow}x{oh} frame"
            )
        sid = _shot_of(spans, p.frame)
        if o.shot != "all" and sid != o.shot:
            raise UserInputError(
                f"click on frame {p.frame} is in shot {sid}, but --shot {o.shot} "
                f"covers frames {spans[o.shot].start_frame} to {spans[o.shot].end_frame}"
            )
        sp = PointPrompt(p.frame, x, y, p.label)
        pr = by_shot.setdefault(sid, Prompts())
        if kind == "character":
            pr.character.append(sp)
        elif kind == "shadow":
            pr.shadow.append(sp)
        else:
            assert occ is not None
            pr.occluders.setdefault(occ, []).append(sp)

    todo: dict[str, dict[str, Any]] = {}
    for sid in spans:
        if o.shot != "all" and sid != o.shot:
            continue
        path = proj.prompts_path(sid, o.char)
        if sid in by_shot:
            doc = by_shot[sid].to_doc()
            if not any(p.label == 1 for p in by_shot[sid].character):
                raise UserInputError(
                    f"shot {sid} has clicks but no --click on the character itself "
                    "(--exclude-click only removes parts)"
                )
            if path.is_file():
                old = load_prompts(proj, sid, o.char).to_doc()
                if old != doc:
                    say(f"note: replacing the clicks saved for {sid}/{o.char} with --click")
                    proj.write_doc("prompts", path, doc)
            else:
                proj.write_doc("prompts", path, doc)
            todo[sid] = doc
        elif path.is_file():
            doc = load_prompts(proj, sid, o.char).to_doc()
            if any(p["label"] == 1 for p in doc["character"]):
                todo[sid] = doc
    if not todo:
        where = f"shot {o.shot}" if o.shot != "all" else "any shot"
        raise UserInputError(
            f"no clicks for {where}: pass --click FRAME:X:Y on the character "
            "(for example --click 36:410:300; frame numbers count from 0)"
        )
    return todo


# ---- the run -----------------------------------------------------------------------------------


def _ensure_project(
    o: RunOptions, proj_dir: Path, scale: float, say: Callable[[str], None]
) -> tuple[Project, bool]:
    if (proj_dir / "manifest.json").is_file():
        proj = Project.open(proj_dir)
        _check_same_source(proj, o.source)
        return proj, False
    if proj_dir.exists() and any(proj_dir.iterdir()):
        raise UserInputError(f"{proj_dir} exists, is not empty and is not a Thunkin project")
    say(f"reading {o.source}")
    proj = Project.create(o.source, proj_dir, fps=o.fps, scale=scale)
    return proj, True


def run_pipeline(o: RunOptions, say: Callable[[str], None]) -> RunResult:
    _validate(o)
    if not o.source.exists():
        raise UserInputError(f"input not found: {o.source}")
    proj_dir = o.project
    scale = 1.0
    if o.preview:
        proj_dir = o.project.with_name(o.project.name + "_preview")
        scale = 0.5
        say(f"preview: working at half size in {proj_dir}")
    t_all = time.perf_counter()
    warnings: list[str] = []
    seg_backend, seg_warn = resolve_segment_backend(o.backends.get("segment"))
    warnings += seg_warn
    import thunkin.plate  # noqa: F401  (importing a stage package registers its backends)
    import thunkin.segment  # noqa: F401
    import thunkin.transform  # noqa: F401

    for name, stage in (("plate", "plate"), ("transform", "transform")):
        b = o.backends.get(name, DEFAULTS[name])
        if b not in registry.backends(stage):
            raise UserInputError(
                f"unknown {stage} backend '{b}'; available: {', '.join(registry.backends(stage))}"
            )

    proj, created = _ensure_project(o, proj_dir, scale, say)
    warnings += proj.warnings
    src_w, src_h = source_dims(o.source)
    # preview clicks are given in source-video pixels; convert them to the preview frame
    factor = proj.width / src_w if proj.width != src_w else 1.0
    if factor != 1.0 and not o.preview and not created:
        factor = 1.0  # an existing downscaled project: clicks are in its own pixels
    state = StageState(proj)
    state.begin_run(
        {
            "scale": o.scale,
            "anchor": o.anchor,
            "edit": o.edit,
            "force": o.force,
            "preview": o.preview,
        }  # fmt: skip
    )
    forced = set(DOWNSTREAM[o.force]) if o.force else set()
    seconds: dict[str, float] = {}
    stage_warnings: list[str] = []

    def stage(
        stage_name: str, key: str, tok: str, complete: Callable[[], bool], fn: Callable[[], Any]
    ) -> Any:
        """Run `fn` unless the stage is current; returns fn's result or None when skipped."""
        full = f"{stage_name}:{key}" if key else stage_name
        entry = state.get(full)
        if stage_name not in forced and state.is_current(full, tok) and complete():
            state.note(full, False)
            say(f"[{full}] up to date, skipped (last run {entry['seconds']:.1f} s)")  # type: ignore[index]
            stage_warnings.extend(entry.get("warnings", []))  # type: ignore[union-attr]
            return None
        say(f"[{full}] running")
        t0 = time.perf_counter()
        res = fn()
        dt = time.perf_counter() - t0
        w: list[str] = list(getattr(res, "warnings", None) or [])
        if isinstance(res, dict):
            w = list(res.get("warnings", []))
        state.record(full, tok, dt, w)
        state.note(full, True)
        seconds[full] = round(dt, 3)
        stage_warnings.extend(w)
        say(f"[{full}] done in {dt:.1f} s")
        state.save()
        return res

    src_sha = proj.manifest["source"]["sha256"]
    state.record("ingest", token("ingest", src_sha), 0.0, proj.warnings) if created else None

    # ---- shots
    from thunkin.shots.run import detect_shots

    shots_backend = o.backends.get("shots", DEFAULTS["shots"])
    shots_tok = token("shots", src_sha, shots_backend, o.min_shot_frames, o.shot_override)
    if proj.shot_ids() and state.get("shots") is None and not o.force:
        state.record("shots", shots_tok, 0.0, [], adopted=True)  # shots made by `shots detect`
    need_detect = not proj.shot_ids() or o.force == "shots"

    def do_shots() -> Any:
        try:
            spans = detect_shots(
                proj,
                backend=shots_backend,
                min_shot_frames=o.min_shot_frames,
                override=o.shot_override,
                force=o.force == "shots",
            )
        except UserInputError as exc:
            raise UserInputError(
                f"{exc}".replace("Pass --force to delete it.", "Pass --force shots to delete it.")
            ) from exc
        say("  " + ", ".join(f"{s.shot_id}: frames {s.start_frame}-{s.end_frame}" for s in spans))
        return None

    if need_detect or not state.is_current("shots", shots_tok):
        stage("shots", "", shots_tok, lambda: bool(proj.shot_ids()) and not need_detect, do_shots)
        proj = Project.open(proj_dir)
    else:
        state.note("shots", False)
        say(f"[shots] up to date ({len(proj.shot_ids())} shot(s)), skipped")

    todo = plan_prompts(o, proj, factor, say)
    anchor_mode, anchor_pt = parse_anchor(o.anchor)
    if anchor_pt is not None:
        anchor_pt = [anchor_pt[0] * factor, anchor_pt[1] * factor]
        if len(todo) > 1 and anchor_mode == "ground":
            warnings.append(
                "the ground row is the same in every edited shot; "
                "run shots with different ground rows as separate edits"
            )
        elif len(todo) > 1:
            warnings.append(
                "the point anchor is the same fixed point in every edited shot; "
                "run shots with different anchors as separate edits"
            )
    feather = o.feather_px if o.feather_px is not None else (1.0 if proj.width < 960 else 2.0)

    from thunkin.composite.run import run_composite
    from thunkin.plate.run import build_plate
    from thunkin.render.render import render_edit
    from thunkin.segment.postprocess import PostProcess
    from thunkin.segment.stage import run_segment
    from thunkin.transform.run import read_edit, run_transform, scale_operation, write_edit

    plate_backend = o.backends.get("plate", DEFAULTS["plate"])
    transform_backend = o.backends.get("transform", DEFAULTS["transform"])
    comp_tokens: dict[str, str] = {}

    def edit_shot(sid: str, prompt_doc: dict[str, Any]) -> None:
        span = proj.shot(sid)
        n = span.end_frame - span.start_frame + 1
        c = o.char
        seg_tok = token(
            "segment", src_sha, [span.start_frame, span.end_frame], prompt_doc, seg_backend,
            o.device, PostProcess().as_dict(),
        )  # fmt: skip
        stage(
            "segment", f"{sid}/{c}", seg_tok,
            lambda: _count_pngs(proj.masks_dir(sid, c, "character")) >= n,
            lambda: run_segment(proj, sid, c, backend=seg_backend, device=o.device,
                                progress=lambda m: say("  " + m)),
        )  # fmt: skip
        info = proj.shot_info(sid)
        if c not in info["characters"]:
            info["characters"] = [*info["characters"], c]
            proj.write_doc("shot", proj.shot_json_path(sid), info)

        plate_tok = token("plate", seg_tok, plate_backend, o.margin_px)
        stage(
            "plate", f"{sid}/{c}", plate_tok,
            lambda: _count_pngs(proj.plate_dir(sid, c)) >= n,
            lambda: build_plate(proj, sid, c, backend=plate_backend, margin_px=o.margin_px),
        )  # fmt: skip

        op = scale_operation(o.scale, anchor_mode, anchor_pt, o.smoothing_frames)
        tr_tok = token("transform", seg_tok, op, transform_backend)
        if anchor_mode == "ground":  # reads the plate stage's camera analysis
            tr_tok = token("transform", seg_tok, op, transform_backend, plate_tok)

        def do_transform() -> Any:
            doc = write_edit(proj, sid, c, o.edit, [op], feather_px=feather)
            doc["backends"].update(
                {"segment": seg_backend, "plate": plate_backend, "transform": transform_backend}
            )
            proj.write_doc("edit", proj.edit_json_path(sid, c, o.edit), doc)
            kwargs = None
            if getattr(registry.backends("transform")[transform_backend], "remote", False):
                kwargs = {"provider": o.remote_provider, "max_usd": o.max_usd}
            return run_transform(proj, sid, c, o.edit, backend_kwargs=kwargs)

        stage(
            "transform", f"{sid}/{c}/{o.edit}", tr_tok,
            lambda: _count_pngs(proj.transformed_dir(sid, c, o.edit)) >= n,
            do_transform,
        )  # fmt: skip

        comp_tok = token("composite", plate_tok, tr_tok, feather)
        comp_tokens[sid] = comp_tok
        stage(
            "composite", f"{sid}/{c}/{o.edit}", comp_tok,
            lambda: _count_pngs(proj.composite_dir(sid, c, o.edit)) >= n,
            lambda: run_composite(proj, sid, c, o.edit),
        )  # fmt: skip
        read_edit(proj, sid, c, o.edit)  # fail early if the edit file is unusable

    for sid, prompt_doc in todo.items():
        edit_shot(sid, prompt_doc)

    out = proj.output_path(o.edit)
    cmp_out = proj.output_path(o.edit, compare=True)
    render_tok = token("render", comp_tokens, o.compare, proj.audio_path is not None)
    stage(
        "render", o.edit, render_tok,
        lambda: out.is_file() and (cmp_out.is_file() or not o.compare),
        lambda: render_edit(proj, o.edit, compare=o.compare),
    )  # fmt: skip
    state.save()
    # de-duplicate while keeping order
    all_warnings = list(dict.fromkeys(warnings + stage_warnings))
    run = state.last_run()
    return RunResult(
        project=proj_dir,
        output=out,
        compare=cmp_out if o.compare else None,
        executed=list(run["executed"]),
        skipped=list(run["skipped"]),
        seconds=seconds,
        warnings=all_warnings,
        total_s=time.perf_counter() - t_all,
        segment_backend=seg_backend,
    )
