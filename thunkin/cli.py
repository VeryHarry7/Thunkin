"""Thunkin command line. One subcommand per stage plus `run`."""

from pathlib import Path
from typing import Annotated, Any

import typer

from thunkin import __version__
from thunkin.errors import ThunkinError, UserInputError
from thunkin.io.project import Project

USER_GUIDE = """\
Change a character's size in existing animated video.

Quick start (one command, one click on the character in any frame of the shot):

  thunkin run clip.mp4 myproject --click 36:410:300 --scale 1.4

This reads the clip, finds shots, tracks the character, rebuilds the background behind it,
resizes it, composites everything and writes myproject/output/e001.mp4 (plus a side-by-side
e001_compare.mp4). Re-running with a different --scale only redoes the cheap last steps.

Step by step, each stage on its own (every stage reads and writes the project directory):
init, shots detect, segment add-click / run / preview, plate build, transform run,
composite run, render. `thunkin status PROJECT` shows what is done.

Edit only video you have the rights to. Full walkthrough: docs/USER_GUIDE.md."""

app = typer.Typer(
    help=USER_GUIDE,
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode=None,
)


def _first_run_notice() -> None:
    """Print the licensing message the first time Thunkin is used (marker: $THUNKIN_CACHE)."""
    from thunkin.pipeline.firstrun import first_run_message_due

    msg = first_run_message_due()
    if msg:
        typer.echo(msg, err=True)


def _version(value: bool) -> None:
    if value:
        typer.echo(f"thunkin {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option("--version", callback=_version, is_eager=True, help="Show the version."),
    ] = False,
) -> None:
    pass


@app.command()
def init(
    video: Annotated[
        Path,
        typer.Argument(
            help="Input video file (anything ffmpeg decodes), or a directory of PNG frames "
            "(then give --fps). Up to 60 s; frames above 1920x1080 are downscaled."
        ),
    ],
    project: Annotated[Path, typer.Argument(help="Project directory to create (must not exist).")],
    fps: Annotated[
        float | None,
        typer.Option("--fps", help="Frame rate; only for a directory of PNG frames."),
    ] = None,
) -> None:
    """Create a project directory: extract frames and audio and write the manifest."""
    _first_run_notice()
    try:
        proj = Project.create(video, project, fps=fps)
    except ThunkinError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc
    for w in proj.warnings:
        typer.echo(f"warning: {w}", err=True)
    src = proj.manifest["source"]
    typer.echo(
        f"created {proj.root}: {src['frame_count']} frames, "
        f"{src['width']}x{src['height']} @ {src['fps']:g} fps, "
        f"audio: {'yes' if src['has_audio'] else 'no'}"
    )


segment_app = typer.Typer(
    help="Select a character with clicks and track its mask through a shot.",
    no_args_is_help=True,
)
app.add_typer(segment_app, name="segment")

ProjectArg = Annotated[Path, typer.Argument(help="Project directory (made by `thunkin init`).")]
ShotOpt = Annotated[str, typer.Option("--shot", help="Shot id, e.g. s001.")]
CharOpt = Annotated[str, typer.Option("--char", help="Character id, e.g. c1.")]
BackendOpt = Annotated[
    str,
    typer.Option(
        "--backend",
        help="Segmentation backend: 'colorkey' (no model; synthetic test clips only) or 'sam2' "
        "(SAM 2.1 model; needs: pip install 'thunkin\\[segment-ml]').",
    ),
]
DeviceOpt = Annotated[
    str, typer.Option("--device", help="Where the model runs: cpu, cuda, cuda:0, mps.")
]


def _fail(exc: Exception) -> typer.Exit:
    typer.echo(f"error: {exc}", err=True)
    return typer.Exit(1)


def _run_segment(
    project: Path,
    shot: str,
    char: str,
    backend: str,
    device: str,
    temporal_median: bool = False,
    fill_holes_px: int | None = None,
    min_component_px: int | None = None,
    shadow_method: str = "auto",
) -> None:
    from thunkin.segment.postprocess import PostProcess
    from thunkin.segment.stage import run_segment

    defaults = PostProcess()
    post = PostProcess(
        fill_holes_px=defaults.fill_holes_px if fill_holes_px is None else fill_holes_px,
        min_component_px=defaults.min_component_px
        if min_component_px is None
        else min_component_px,
        temporal_median=temporal_median,
    )
    proj = Project.open(project)
    rec = run_segment(
        proj,
        shot,
        char,
        backend=backend,
        device=device,
        post=post,
        shadow_method=shadow_method,
        progress=lambda msg: typer.echo(msg, err=True),
    )
    t = rec["timings"]
    typer.echo(
        f"segmented {shot}/{char}: {rec['frames']} frames with {backend} on {device} in "
        f"{t['total_s']:.1f} s ({', '.join(rec['outputs'])})"
    )
    for w in rec["warnings"]:
        typer.echo(f"warning: {w}", err=True)
    typer.echo(f"check it with: thunkin segment preview {project} --shot {shot} --char {char} "
               "--out preview.mp4")  # fmt: skip


@segment_app.command("run")
def segment_run(
    project: ProjectArg,
    shot: ShotOpt,
    char: CharOpt = "c1",
    backend: BackendOpt = "colorkey",
    device: DeviceOpt = "cpu",
    temporal_median: Annotated[
        bool,
        typer.Option(
            help="Smooth one-frame flicker with a 3-frame median. Off by default: it lowered "
            "accuracy on every test clip because limbs move several pixels per frame."
        ),
    ] = False,
    fill_holes_px: Annotated[
        int | None, typer.Option(help="Fill enclosed holes smaller than this many pixels.")
    ] = None,
    min_component_px: Annotated[
        int | None,
        typer.Option(help="Drop separate blobs smaller than this many pixels (largest is kept)."),
    ] = None,
    shadow_method: Annotated[
        str,
        typer.Option(
            help="How shadow clicks become a shadow mask: auto (sam2: find the darkened floor "
            "near the feet; colorkey: backend), backend (the model follows the click), "
            "photometric, filter, or box (sam2 only). Use backend for a shadow painted in its "
            "own colour."
        ),
    ] = "auto",
) -> None:
    """Track the character through the shot from the clicks saved in prompts.json.

    Writes a mask for every frame of the shot (character, plus shadow and occluders if you
    clicked them) and a timing log in logs/segment.json.
    """
    try:
        _run_segment(
            project, shot, char, backend, device, temporal_median, fill_holes_px,
            min_component_px, shadow_method,
        )  # fmt: skip
    except ThunkinError as exc:
        raise _fail(exc) from exc


@segment_app.command("add-click")
def segment_add_click(
    project: ProjectArg,
    shot: ShotOpt,
    frame: Annotated[int, typer.Option("--frame", help="Frame number (as in the source video).")],
    x: Annotated[int, typer.Option("--x", help="Pixel column, full resolution, 0 = left.")],
    y: Annotated[int, typer.Option("--y", help="Pixel row, full resolution, 0 = top.")],
    char: CharOpt = "c1",
    label: Annotated[
        int, typer.Option("--label", help="1 = this is part of it, 0 = this is not part of it.")
    ] = 1,
    kind: Annotated[
        str,
        typer.Option(
            "--kind",
            help="What you clicked: 'character', 'shadow', or 'occluder:<id>' for an object "
            "in front of the character (e.g. occluder:o1).",
        ),
    ] = "character",
    run: Annotated[bool, typer.Option(help="Re-track the shot after saving the click.")] = True,
    backend: BackendOpt = "colorkey",
    device: DeviceOpt = "cpu",
) -> None:
    """Save one click to prompts.json and (by default) re-track the shot.

    One click on the character's body is usually enough: the sam2 backend grows a single
    click to the whole character. If only the clicked part is selected, add clicks on other
    parts (head, legs) of the same frame; to drop something, click it with --label 0.
    Clicks on several frames are all used: each frame of the shot follows the clicks on the
    nearest clicked frame. Add a click on a later frame to fix tracking from there on.
    """
    from thunkin.segment.prompts import add_click
    from thunkin.types import PointPrompt

    try:
        proj = Project.open(project)
        prompts = add_click(proj, shot, char, PointPrompt(frame, x, y, label), kind)
        typer.echo(
            f"saved {'include' if label else 'exclude'} click ({x}, {y}) on frame {frame} "
            f"as {kind} for {shot}/{char}"
        )
        if not run:
            return
        if not any(p.label == 1 for p in prompts.character):
            typer.echo(
                "not tracking yet: click the character itself (--kind character --label 1) first",
                err=True,
            )
            return
        _run_segment(project, shot, char, backend, device)
    except ThunkinError as exc:
        raise _fail(exc) from exc


@segment_app.command("preview")
def segment_preview(
    project: ProjectArg,
    shot: ShotOpt,
    out: Annotated[Path, typer.Option("--out", help="Video file to write, e.g. preview.mp4.")],
    char: CharOpt = "c1",
) -> None:
    """Render the shot with the tracked masks drawn on top so you can check them.

    Character is red, shadow blue, occluders yellow; the frame number is in the top left.
    """
    from thunkin.segment.stage import render_preview

    try:
        path = render_preview(Project.open(project), shot, char, out)
    except ThunkinError as exc:
        raise _fail(exc) from exc
    typer.echo(f"wrote {path}")


shots_app = typer.Typer(help="Shot detection.", no_args_is_help=True)
app.add_typer(shots_app, name="shots")


@shots_app.command("detect")
def shots_detect(
    project: Annotated[Path, typer.Argument(help="Project directory created by `thunkin init`.")],
    backend: Annotated[str, typer.Option(help="Shot detector backend.")] = "histogram",
    min_shot_frames: Annotated[int, typer.Option(help="Minimum shot length in frames.")] = 12,
    override: Annotated[
        str | None,
        typer.Option(help="Comma-separated shot start frames, e.g. 0,96,200; skips detection."),
    ] = None,
    force: Annotated[
        bool, typer.Option(help="Delete existing shots even if they have downstream data.")
    ] = False,
) -> None:
    """Split the source into shots and write shots/<id>/shot.json for each."""
    from thunkin.shots.run import detect_shots

    try:
        proj = Project.open(project)
        spans = detect_shots(
            proj,
            backend=backend,
            min_shot_frames=min_shot_frames,
            override=override,
            force=force,
        )
    except ThunkinError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"{len(spans)} shot(s):")
    for s in spans:
        typer.echo(f"  {s.shot_id}: frames {s.start_frame}-{s.end_frame}")


plate_app = typer.Typer(
    help="Clean background plate: the shot with the character (and shadow) removed.",
    no_args_is_help=True,
)
app.add_typer(plate_app, name="plate")


@plate_app.command("build")
def plate_build(
    project: Annotated[Path, typer.Argument(help="Project directory created by `thunkin init`.")],
    shot: Annotated[str, typer.Option("--shot", help="Shot id, e.g. s001.")],
    char: Annotated[
        str, typer.Option("--char", help="Character id whose masks to remove, e.g. c1.")
    ],
    backend: Annotated[
        str,
        typer.Option(
            help="median+telea (default: rebuild from other frames, inpaint only what was never "
            "seen), median (locked-off camera), aligned_median (panning camera), "
            "telea (per-frame inpainting only)."
        ),
    ] = "median+telea",
    margin_px: Annotated[
        int,
        typer.Option(
            "--margin-px",
            help="Grow the character+shadow mask by this many pixels so outline edges are "
            "removed too. Raise it if you see a faint ghost outline in the plate.",
        ),
    ] = 6,
) -> None:
    """Remove the character and its shadow from every frame of a shot.

    Needs the character masks (`thunkin segment`) for the shot.

    Writes the plate frames, sets the shot's camera type and writes logs/plate.json.
    """
    from thunkin.plate.run import build_plate

    try:
        proj = Project.open(project)
        res = build_plate(proj, shot, char, backend=backend, margin_px=margin_px)
    except ThunkinError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc
    s = res.stats
    typer.echo(
        f"plate {shot}/{char}: camera {res.camera.camera}, {s.get('reconstruction')}; "
        f"{s.get('reconstructed_px', 0)} hole px rebuilt from other frames, "
        f"{s.get('inpainted_px', 0)} inpainted"
    )
    for w in res.warnings:
        typer.echo(f"warning: {w}", err=True)


@plate_app.command("preview")
def plate_preview(
    project: Annotated[Path, typer.Argument(help="Project directory.")],
    shot: Annotated[str, typer.Option("--shot", help="Shot id, e.g. s001.")],
    char: Annotated[str, typer.Option("--char", help="Character id, e.g. c1.")],
    out: Annotated[Path, typer.Option("--out", help="Video file to write, e.g. plate.mp4.")],
    compare: Annotated[
        bool, typer.Option(help="Show the source on the left and the plate on the right.")
    ] = False,
) -> None:
    """Encode the built plate of a shot to a video so you can check it at full speed."""
    from thunkin.plate.run import preview

    try:
        path = preview(Project.open(project), shot, char, out, compare=compare)
    except ThunkinError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"wrote {path}")


transform_app = typer.Typer(
    help="Resize the character: lift it off the frames and scale it about a stable anchor.",
    no_args_is_help=True,
)
app.add_typer(transform_app, name="transform")


def _parse_point(text: str | None) -> list[float] | None:
    if text is None:
        return None
    try:
        x, y = (float(v) for v in text.split(","))
    except ValueError as exc:
        raise UserInputError(f"--anchor-point must be X,Y in source pixels, got {text!r}") from exc
    return [x, y]


@transform_app.command("run")
def transform_run(
    project: Annotated[Path, typer.Argument(help="Project directory.")],
    shot: Annotated[str, typer.Option("--shot", help="Shot id, e.g. s001.")],
    char: Annotated[str, typer.Option("--char", help="Character id, e.g. c1.")],
    edit: Annotated[str, typer.Option("--edit", help="Edit id, e.g. e001.")] = "e001",
    scale: Annotated[
        float | None,
        typer.Option(
            "--scale",
            help="Size factor, 0.25 to 3.0 (1.4 = 40 percent taller). Creates the edit if it "
            "does not exist yet; without it the existing edit.json is used.",
        ),
    ] = None,
    anchor: Annotated[
        str,
        typer.Option(
            help="What stays put while the character grows or shrinks: feet (default; the "
            "feet stay on the ground), centroid (the middle of the body; for flying or "
            "swimming characters) or point (a fixed point you give with --anchor-point; for a "
            "character that stays roughly in place, e.g. jumping on the spot) or ground (the "
            "character stays on a fixed ground row but can walk and jump; use it for "
            "characters that travel, and with --ground-y when the feet are cut off by the "
            "frame).",
        ),
    ] = "feet",
    anchor_point: Annotated[
        str | None,
        typer.Option(
            "--anchor-point",
            help="X,Y in source pixels for --anchor point: a spot on the ground where the "
            "character stands (Y = the row the feet touch; may be below the frame).",
        ),
    ] = None,
    ground_y: Annotated[
        float | None,
        typer.Option(
            "--ground-y",
            help="For --anchor ground: the row (Y in source pixels) the feet stand on; it may be "
            "below the frame. Leave it out to measure it from the frames where the feet are "
            "visible; it is required when the feet are cut off in every frame.",
        ),
    ] = None,
    smoothing_frames: Annotated[
        int,
        typer.Option(
            "--smoothing-frames",
            help="Steady the anchor over this many frames (a moving median). Raise it if the "
            "resized character shivers; 1 turns smoothing off.",
        ),
    ] = 7,
    replace: Annotated[
        bool, typer.Option(help="With --scale: overwrite an existing edit.json.")
    ] = False,
) -> None:
    """Scale the character (and its shadow) in every frame of a shot.

    Needs the character masks for the shot; shadow masks are used if present.

    Writes the scaled layers under edits/<edit>/transformed/ and logs/transform.json.

    Warnings (feet cut off by the frame, character clipped at the frame edge) are printed.
    """
    from thunkin.transform.run import run_transform, scale_operation, write_edit

    try:
        proj = Project.open(project)
        path = proj.edit_json_path(shot, char, edit)
        if scale is not None:
            if path.is_file() and not replace:
                raise UserInputError(
                    f"edit {edit} already exists ({path}); pass --replace to overwrite it, or "
                    "leave out --scale to run it as it is"
                )
            point = _parse_point(anchor_point)
            if ground_y is not None:
                if anchor != "ground":
                    raise UserInputError("--ground-y goes with --anchor ground")
                point = [0.0, float(ground_y)]  # x is not used by the ground anchor
            elif anchor == "ground" and point is not None:
                raise UserInputError("with --anchor ground give the ground row as --ground-y Y")
            op = scale_operation(scale, anchor, point, smoothing_frames)
            write_edit(proj, shot, char, edit, [op])
        res = run_transform(proj, shot, char, edit)
    except ThunkinError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc
    s = res.stats
    typer.echo(
        f"transform {shot}/{char}/{edit}: scale {s['factor']:g} about {s['anchor']}, "
        f"{s['frames']} frames ({s['empty_frames']} without the character)"
    )
    for w in res.warnings:
        typer.echo(f"warning: {w}", err=True)


fixtures_app = typer.Typer(
    help="Synthetic test clips with exact ground truth.", no_args_is_help=True
)
app.add_typer(fixtures_app, name="fixtures")


@fixtures_app.command("generate")
def fixtures_generate(
    out: Annotated[Path, typer.Option("--out", help="Directory to write the fixtures into.")],
    only: Annotated[
        str | None, typer.Option("--only", help="Comma-separated ids or names, e.g. F01,F03.")
    ] = None,
    seed: Annotated[int, typer.Option(help="Seed; the same seed gives identical fixtures.")] = 0,
    jobs: Annotated[
        int | None, typer.Option(help="Parallel processes (default: min(4, CPU count)).")
    ] = None,
) -> None:
    """Generate synthetic fixture clips: a project directory plus a gt/ folder for each."""
    from thunkin.fixtures.export import generate

    try:
        fs = generate(out, only, seed, jobs=jobs)
    except ThunkinError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc
    for fid in fs.ids:
        typer.echo(f"{fs.dir(fid)}  ({fs.per_fixture_seconds[fid]:.1f} s)")
    typer.echo(f"generated {len(fs.ids)} fixtures in {fs.seconds:.1f} s")


eval_app = typer.Typer(
    help="Evaluation harness: metrics vs targets, contact sheets.", no_args_is_help=True
)
app.add_typer(eval_app, name="eval")


def _fixture_root(fixtures: str, work: Path) -> Path:
    """`all` generates (or reuses) the fixture set under `work`; anything else is a directory."""
    if fixtures != "all":
        root = Path(fixtures)
        if not root.is_dir():
            typer.echo(f"error: fixtures directory {root} does not exist", err=True)
            raise typer.Exit(1)
        return root
    if not (work / "fixtures.json").is_file():
        from thunkin.fixtures.export import generate

        generate(work)
    return work


@eval_app.command("run")
def eval_run(
    fixtures: Annotated[
        str,
        typer.Option(
            help="Directory of fixtures (from `thunkin fixtures generate`), or `all` to "
            "generate/reuse the full set under --work."
        ),
    ] = "all",
    out: Annotated[
        Path | None, typer.Option(help="Report path (default reports/<date>.md).")
    ] = None,
    only: Annotated[
        str | None, typer.Option(help="Comma-separated fixture ids, e.g. F01,F03.")
    ] = None,
    stages: Annotated[
        str | None, typer.Option(help="Comma-separated stages to evaluate (default: all).")
    ] = None,
    work: Annotated[Path, typer.Option(help="Where `--fixtures all` keeps the fixtures.")] = Path(
        ".thunkin_fixtures"
    ),
    sheets: Annotated[
        bool, typer.Option(help="Also write contact sheets next to the report.")
    ] = True,
    gt_as_outputs: Annotated[
        bool,
        typer.Option(
            "--gt-as-outputs",
            help="Harness self-check: first copy each fixture's ground truth in as if it were "
            "stage output (into a scratch copy under --work); every score should be perfect.",
        ),
    ] = False,
) -> None:
    """Evaluate fixture projects against their ground truth and write a Markdown report.

    Exits 1 if any target fails or errors; stages that have not run are reported as "not run".
    """
    import datetime

    from thunkin.eval.runner import evaluate, fixture_dirs
    from thunkin.eval.sheets import contact_sheets

    root = _fixture_root(fixtures, work)
    want = {o.strip().upper() for o in only.split(",")} if only else None
    stage_list = [s.strip() for s in stages.split(",")] if stages else None
    out = out or Path("reports") / f"{datetime.date.today().isoformat()}.md"
    dirs = [d for d in fixture_dirs(root) if want is None or d.name.split("_")[0].upper() in want]
    if not dirs:
        typer.echo(f"error: no fixtures found in {root}", err=True)
        raise typer.Exit(1)
    try:
        from thunkin.eval.runner import Report

        report = Report()
        scratch = work / "gt_as_outputs"
        sheet_root = root
        if gt_as_outputs:
            from thunkin.eval.selftest import copy_project, install_gt_outputs

            sheet_root = scratch
        for d in dirs:
            project = d / "project"
            if gt_as_outputs:
                project = scratch / d.name / "project"
                if not project.exists():
                    copy_project(d / "project", project)
                    install_gt_outputs(project, d / "gt", with_proportions=d.name.startswith("F10"))
                (scratch / d.name / "gt").unlink(missing_ok=True)
                (scratch / d.name / "gt").symlink_to((d / "gt").resolve())
            report = report.merge(evaluate(project, d / "gt", stage_list))
        sheet_paths: list[Path] = []
        if sheets:
            sheet_dir = out.with_suffix("")
            sheet_paths = contact_sheets(sheet_root, sheet_dir, want)
        out.parent.mkdir(parents=True, exist_ok=True)
        rel = [Path(p.parent.name) / p.name for p in sheet_paths]
        out.write_text(report.to_markdown(sheets=rel), encoding="utf-8")
    except ThunkinError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc
    c = report.counts()
    typer.echo(
        f"{out}: {c['pass']} pass, {c['fail']} fail, {c['error']} error, "
        f"{c['not_run']} not run, {c['info']} info"
    )
    if c["fail"] or c["error"]:
        raise typer.Exit(1)


@eval_app.command("sheet")
def eval_sheet(
    fixtures: Annotated[
        str, typer.Option(help="Directory of fixtures, or `all` (see `eval run`).")
    ] = "all",
    out: Annotated[Path, typer.Option(help="Directory for the PNG sheets.")] = Path(
        "reports/sheets"
    ),
    only: Annotated[str | None, typer.Option(help="Comma-separated fixture ids.")] = None,
    work: Annotated[Path, typer.Option(help="Where `--fixtures all` keeps the fixtures.")] = Path(
        ".thunkin_fixtures"
    ),
) -> None:
    """Write one contact sheet per fixture: source, mask, plate and composite for 3 frames.

    Panels whose stage output does not exist are grey placeholders naming the missing stage.
    """
    from thunkin.eval.sheets import contact_sheets

    root = _fixture_root(fixtures, work)
    want = {o.strip().upper() for o in only.split(",")} if only else None
    paths = contact_sheets(root, out, want)
    for p in paths:
        typer.echo(str(p))
    if not paths:
        typer.echo(f"error: no fixtures found in {root}", err=True)
        raise typer.Exit(1)


composite_app = typer.Typer(
    help="Put the resized character back on the clean plate, with occluders in front.",
    no_args_is_help=True,
)
app.add_typer(composite_app, name="composite")


@composite_app.command("run")
def composite_run(
    project: Annotated[Path, typer.Argument(help="Project directory.")],
    shot: Annotated[str, typer.Option("--shot", help="Shot id, e.g. s001.")],
    char: Annotated[str, typer.Option("--char", help="Character id, e.g. c1.")],
    edit: Annotated[str, typer.Option("--edit", help="Edit id, e.g. e001.")] = "e001",
    feather_px: Annotated[
        float | None,
        typer.Option(
            "--feather-px",
            help="Edge softness in pixels (default: the edit's composite.feather_px, 2). Use 1 "
            "or less on small frames; 0 gives hard edges.",
        ),
    ] = None,
    shadow_darkness: Annotated[
        float | None,
        typer.Option(
            "--shadow-darkness",
            help="How dark the shadow is, 0 to 1 (default: measured from the source shot).",
        ),
    ] = None,
) -> None:
    """Composite every frame of a shot: plate, shadow, character, then occluders on top.

    Needs the plate (`thunkin plate build`) and the transformed layers
    (`thunkin transform run`). Occluder masks, if any, are copied from the source frames.

    Writes edits/<edit>/composite/ and logs/composite.json.
    """
    from thunkin.composite.run import run_composite

    try:
        res = run_composite(
            Project.open(project),
            shot,
            char,
            edit,
            feather_px=feather_px,
            shadow_darkness=shadow_darkness,
        )
    except ThunkinError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(
        f"composite {shot}/{char}/{edit}: {res.frames} frames, feather {res.feather_px:g} px, "
        f"shadow darkness {res.shadow_darkness:.2f}, "
        f"occluders: {', '.join(res.occluders) or 'none'}"
    )
    for w in res.warnings:
        typer.echo(f"warning: {w}", err=True)


@app.command()
def render(
    project: Annotated[Path, typer.Argument(help="Project directory.")],
    edit: Annotated[str, typer.Option("--edit", help="Edit id, e.g. e001.")] = "e001",
    compare: Annotated[
        bool,
        typer.Option(help="Also write a side-by-side video (original | edited) with labels."),
    ] = False,
) -> None:
    """Encode the finished video: edited shots from the composite, the rest from the source.

    Same frame rate and size as the input; the original audio is kept; the file is tagged as
    edited with Thunkin. Writes output/<edit>.mp4 (and output/<edit>_compare.mp4).
    """
    from thunkin.render.render import render_edit

    try:
        res = render_edit(Project.open(project), edit, compare=compare)
    except ThunkinError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"wrote {res.output} ({res.edited_frames} of {res.total_frames} frames edited)")
    if res.compare:
        typer.echo(f"wrote {res.compare}")
    for w in res.warnings:
        typer.echo(f"warning: {w}", err=True)


track_app = typer.Typer(help="Control-point tracking for proportion edits.", no_args_is_help=True)
app.add_typer(track_app, name="track")

_TRACK_BACKEND_HELP = (
    "articulated (default; rigid limbs, meets the fixture targets) or lucas_kanade "
    "(plain per-point LK, for comparison)."
)


def _track_summary(res: object) -> None:
    doc = res.doc  # type: ignore[attr-defined]
    log = res.log  # type: ignore[attr-defined]
    typer.echo(
        f"tracked {len(doc['names'])} point(s) over {len(doc['tracked'])} frame(s) "
        f"from seed frame(s) {', '.join(doc['user_placed'])} in {res.seconds:.1f} s "  # type: ignore[attr-defined]
        f"({log.extra['fraction_interpolated']:.0%} of points interpolated)"
    )
    for w in log.warnings:
        typer.echo(f"warning: {w}", err=True)


@track_app.command("run")
def track_run(
    project: Annotated[Path, typer.Argument(help="Project directory.")],
    shot: Annotated[str | None, typer.Option("--shot", help="Shot id, e.g. s001.")] = None,
    char: Annotated[str | None, typer.Option("--char", help="Character id, e.g. c1.")] = None,
    points: Annotated[
        str | None,
        typer.Option(
            "--points",
            help="Seed points: 'FRAME:name=x,y;name=x,y' (several frames separated by '|'), "
            "e.g. '12:head_top=400,180;chin=400,206'. Placed in full-resolution pixels. "
            "Without it the points already stored in control_points.json are used.",
        ),
    ] = None,
    backend: Annotated[str, typer.Option(help=_TRACK_BACKEND_HELP)] = "articulated",
) -> None:
    """Track the placed control points through a shot, from every frame where you placed them.

    Place points on joints (not on the silhouette edge): head_top, chin, l/r_shoulder, l/r_hip,
    l/r_knee, l/r_ankle, l/r_wrist. Needs the character masks (`thunkin segment`) to keep
    points on the character and to notice occlusions. Writes tracks/control_points.json and
    logs/track.json.
    """
    from thunkin.track.run import (
        parse_points,
        read_existing,
        resolve_shot_char,
        run_tracking,
        user_seeds,
    )

    try:
        proj = Project.open(project)
        shot, char = resolve_shot_char(proj, shot, char)
        seeds = user_seeds(read_existing(proj, shot, char))
        if points:
            for f, pts in parse_points(points).items():
                seeds.setdefault(f, {}).update(pts)
        if not seeds:
            raise UserInputError("no seed points: pass --points 'FRAME:name=x,y;...'")
        res = run_tracking(proj, shot, char, seeds, backend=backend)
    except ThunkinError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc
    _track_summary(res)


@track_app.command("add")
def track_add(
    project: Annotated[Path, typer.Argument(help="Project directory.")],
    frame: Annotated[int, typer.Option("--frame", help="Frame to place the point(s) on.")],
    point: Annotated[
        list[str],
        typer.Option("--point", help="name=x,y (repeat for several points), e.g. l_knee=335,280."),
    ],
    shot: Annotated[str | None, typer.Option("--shot", help="Shot id, e.g. s001.")] = None,
    char: Annotated[str | None, typer.Option("--char", help="Character id, e.g. c1.")] = None,
    backend: Annotated[str, typer.Option(help=_TRACK_BACKEND_HELP)] = "articulated",
) -> None:
    """Correct or add a placed point on one frame and re-track.

    The point is appended to user_placed (replacing the same name on that frame); every placed
    frame is a hard constraint and the track follows the nearest one in time.
    """
    from thunkin.track.run import add_points, parse_point, resolve_shot_char

    try:
        proj = Project.open(project)
        shot, char = resolve_shot_char(proj, shot, char)
        pts = dict(parse_point(p) for p in point)
        res = add_points(proj, shot, char, frame, pts, backend=backend)
    except ThunkinError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc
    _track_summary(res)


@track_app.command("preview")
def track_preview(
    project: Annotated[Path, typer.Argument(help="Project directory.")],
    out: Annotated[Path, typer.Option("--out", help="Directory for the preview PNGs.")],
    shot: Annotated[str | None, typer.Option("--shot", help="Shot id, e.g. s001.")] = None,
    char: Annotated[str | None, typer.Option("--char", help="Character id, e.g. c1.")] = None,
    frames: Annotated[
        str | None, typer.Option("--frames", help="Comma-separated frames (default: every 12th).")
    ] = None,
    step: Annotated[int, typer.Option(help="Frame step when --frames is not given.")] = 12,
) -> None:
    """Draw the tracked skeleton on frames: green confident, orange low, red hollow interpolated."""
    from thunkin.track.run import preview, resolve_shot_char

    try:
        proj = Project.open(project)
        shot, char = resolve_shot_char(proj, shot, char)
        wanted = [int(f) for f in frames.split(",")] if frames else None
        paths = preview(proj, shot, char, out, wanted, step)
    except ThunkinError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc
    for p in paths:
        typer.echo(str(p))


@app.command()
def run(
    video: Annotated[
        Path, typer.Argument(help="Input video file, or a directory of PNG frames (with --fps).")
    ],
    project: Annotated[
        Path, typer.Argument(help="Project directory; created on the first run, reused after.")
    ],
    scale: Annotated[float, typer.Option("--scale", help="Size factor, 0.25 to 3.0.")],
    click: Annotated[
        list[str] | None,
        typer.Option(
            "--click",
            help="A click ON the character: FRAME:X:Y (frame counted from 0, pixels from the top "
            "left of the full frame). Repeat it for several parts or frames; with the sam2 "
            "backend click 2-3 different parts (head, body, legs). Clicks fall into the shot "
            "that contains their frame, so one click per shot edits every shot.",
        ),
    ] = None,
    exclude_click: Annotated[
        list[str] | None,
        typer.Option(
            "--exclude-click",
            help="A click on something that is NOT the character but was picked up: FRAME:X:Y.",
        ),
    ] = None,
    shadow_click: Annotated[
        list[str] | None,
        typer.Option(
            "--shadow-click", help="A click on the character's shadow (it is resized with it)."
        ),
    ] = None,
    occluder_click: Annotated[
        list[str] | None,
        typer.Option(
            "--occluder-click",
            help="A click on something that passes in front of the character: ID:FRAME:X:Y, "
            "e.g. o1:40:200:650. It stays in front after the edit.",
        ),
    ] = None,
    anchor: Annotated[
        str,
        typer.Option(
            help="What stays put while the character resizes: feet (the feet stay on the "
            "ground; default), centroid (middle of the body: flying or swimming), "
            "point:FRAME:X:Y (a fixed spot on the ground: jumps on the spot) or ground / "
            "ground:Y (a fixed ground row, the character free to walk and jump along it; "
            "give Y, the row the feet stand on, when the feet are cut off by the frame). "
            "See docs/USER_GUIDE.md."
        ),
    ] = "feet",
    shot: Annotated[
        str,
        typer.Option(help="Shot to edit: s001, s002 ... or all (default: every shot with clicks)."),
    ] = "all",
    char: Annotated[str, typer.Option(help="Character id (one character per edit).")] = "c1",
    edit: Annotated[
        str,
        typer.Option(
            help="Edit id. Use a new id (e002) to keep the earlier result next to a new scale."
        ),
    ] = "e001",
    backends: Annotated[
        str | None,
        typer.Option(
            help="Backends, e.g. segment=colorkey,plate=median+telea. Without segment=, sam2 is "
            "used when the segment-ml extra and weights are available, else colorkey (synthetic "
            "clips only) with a warning."
        ),
    ] = None,
    device: Annotated[str, typer.Option(help="Where the segmentation model runs.")] = "cpu",
    preview: Annotated[
        bool,
        typer.Option(
            "--preview",
            help="Work at half resolution in PROJECT_preview for a fast look; the full-size "
            "project is not touched.",
        ),
    ] = False,
    force: Annotated[
        str | None,
        typer.Option(
            help="Re-run from this stage on even if it looks up to date: "
            "shots, segment, plate, transform, composite or render."
        ),
    ] = None,
    compare: Annotated[
        bool,
        typer.Option(help="Also write the side-by-side original | edited video."),
    ] = True,
    feather_px: Annotated[
        float | None,
        typer.Option(
            "--feather-px",
            help="Edge softness in pixels (default: 1 below 960 px wide, else 2).",
        ),
    ] = None,
    fps: Annotated[
        float | None, typer.Option("--fps", help="Frame rate, for a directory of PNG frames.")
    ] = None,
    smoothing_frames: Annotated[
        int, typer.Option("--smoothing-frames", help="Anchor smoothing window; see transform run.")
    ] = 7,
    margin_px: Annotated[
        int,
        typer.Option("--margin-px", help="Plate hole margin; raise it if an outline ghost shows."),
    ] = 6,
    remote_provider: Annotated[
        str | None,
        typer.Option(
            "--remote-provider",
            help="Where a remote transform (e.g. --backends transform=remote_identity) runs: "
            "fake (local, for checks) or modal (cloud GPU in the EU). See `thunkin remote "
            "providers`. Only cropped character images leave the machine, encrypted.",
        ),
    ] = None,
    max_usd: Annotated[
        float | None,
        typer.Option(
            "--max-usd",
            help="Refuse a remote job whose estimated cost is above this many US dollars "
            "(default 2, or remote.max_usd in the config file).",
        ),
    ] = None,
) -> None:
    """Run every stage end to end: shots, segment, plate, scale, composite, render.

    Stages whose inputs have not changed are skipped (recorded in logs/stage_state.json), so
    changing only --scale or --anchor does not redo segmentation or the clean plate.
    """
    from thunkin.pipeline.runner import RunOptions, parse_backends, run_pipeline

    _first_run_notice()
    try:
        opts = RunOptions(
            source=video,
            project=project,
            scale=scale,
            clicks=click or [],
            exclude_clicks=exclude_click or [],
            shadow_clicks=shadow_click or [],
            occluder_clicks=occluder_click or [],
            anchor=anchor,
            shot=shot,
            char=char,
            edit=edit,
            backends=parse_backends(backends),
            device=device,
            preview=preview,
            force=force,
            compare=compare,
            feather_px=feather_px,
            smoothing_frames=smoothing_frames,
            margin_px=margin_px,
            fps=fps,
            remote_provider=remote_provider,
            max_usd=max_usd,
        )
        res = run_pipeline(opts, lambda m: typer.echo(m, err=True))
    except ThunkinError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc
    for w in res.warnings:
        typer.echo(f"warning: {w}", err=True)
    typer.echo(
        f"done in {res.total_s:.1f} s: ran {len(res.executed)} stage(s), "
        f"skipped {len(res.skipped)} up to date (segmentation: {res.segment_backend})"
    )
    typer.echo(f"wrote {res.output}")
    if res.compare:
        typer.echo(f"wrote {res.compare}")


remote_app = typer.Typer(
    help="Remote GPU jobs: providers, cost estimates, job status and the result cache. "
    "Only cropped character images (and masks, skeleton or prompt text when a task needs them) "
    "leave the machine, encrypted per job; see thunkin/remote/README.md.",
    no_args_is_help=True,
)
app.add_typer(remote_app, name="remote")
remote_cache_app = typer.Typer(help="The local cache of paid-for results.", no_args_is_help=True)
remote_app.add_typer(remote_cache_app, name="cache")

JobSpecArg = Annotated[
    Path,
    typer.Argument(
        help='Job spec JSON: {"task": ..., "model_ref": ..., "inputs": {name: {"path": file} | '
        '{"json": value}}, "params": {...}, "seed": 0, "units": frames}.'
    ),
]
ProviderOpt = Annotated[
    str | None,
    typer.Option(
        "--provider",
        help="fake or modal (default: THUNKIN_REMOTE_PROVIDER or remote.provider in the config).",
    ),
]
MaxUsdOpt = Annotated[
    float | None,
    typer.Option("--max-usd", help="Cost limit per job in US dollars (default 2)."),
]


def _remote_provider(name: str | None, max_usd: float | None = None) -> tuple[Any, Any]:
    from thunkin.remote import get_provider
    from thunkin.remote.config import RemoteConfig

    cfg = RemoteConfig.load(provider=name, max_usd=max_usd)
    if not cfg.provider:
        raise UserInputError("choose a provider with --provider (fake or modal)")
    return get_provider(cfg.provider, **cfg.provider_kwargs(cfg.provider)), cfg


@remote_app.command("providers")
def remote_providers() -> None:
    """List the remote providers and whether each can be used here (no network is used)."""
    from thunkin.remote import PROVIDERS
    from thunkin.remote.config import RemoteConfig

    cfg = RemoteConfig.load()
    for name, (_, _, desc) in PROVIDERS.items():
        ready = "ready"
        if name == "modal":
            from thunkin.remote.modal_provider import readiness

            ready = readiness()
        mark = " (default)" if cfg.provider == name else ""
        typer.echo(f"{name}{mark}: {desc}\n    {ready}")
    typer.echo(f"cost limit per job: ${cfg.max_usd:.2f}")


@remote_app.command("estimate")
def remote_estimate(
    job: JobSpecArg, provider: ProviderOpt = None, max_usd: MaxUsdOpt = None
) -> None:
    """Estimate time and cost of a job before running it (local; nothing is sent)."""
    from thunkin.remote.job import RemoteJob

    try:
        spec = RemoteJob.from_spec_file(job)
        prov, cfg = _remote_provider(provider, max_usd)
        est = prov.estimate(spec)
        h = spec.content_hash()
    except ThunkinError as exc:
        raise _fail(exc) from exc
    from thunkin.remote.cache import ResultCache

    cached = ResultCache().get(h) is not None
    over = est.usd > cfg.max_usd
    typer.echo(f"job {h}")
    typer.echo(f"task {spec.task}, {spec.units} unit(s), {spec.payload_bytes()} bytes of input")
    typer.echo(f"estimate on {prov.name}: {est.seconds:.0f} s, ${est.usd:.4f} ({est.detail})")
    typer.echo(
        f"limit ${cfg.max_usd:.2f}: "
        + ("OVER THE LIMIT, would be refused" if over else "within the limit")
    )
    if cached:
        typer.echo("already in the cache: running it again costs nothing")


@remote_app.command("run")
def remote_run(
    job: JobSpecArg,
    provider: ProviderOpt = None,
    max_usd: MaxUsdOpt = None,
    timeout_s: Annotated[
        float | None, typer.Option("--timeout-s", help="Cancel after this many seconds.")
    ] = None,
) -> None:
    """Run one job spec (or reuse its cached result) and print where the outputs are."""
    from thunkin.remote.job import RemoteJob
    from thunkin.remote.runner import run_remote

    try:
        spec = RemoteJob.from_spec_file(job)
        prov, cfg = _remote_provider(provider, max_usd)

        def progress(st: object) -> None:
            p = getattr(st, "progress", None)
            pct = f" {100 * p:.0f}%" if p is not None else ""
            typer.echo(f"  {getattr(st, 'state', '')}{pct} {getattr(st, 'message', '')}", err=True)

        res = run_remote(
            spec,
            prov,
            max_usd=cfg.max_usd,
            poll_s=cfg.poll_s,
            timeout_s=timeout_s or cfg.timeout_s,
            retries=cfg.retries,
            on_progress=progress,
        )
    except ThunkinError as exc:
        raise _fail(exc) from exc
    typer.echo(f"job {res.hash} {'(cached, not resubmitted)' if res.cached else 'done'}")
    for k, v in res.timings.items():
        typer.echo(f"  {k}: {v}")
    if not res.cached:
        typer.echo(f"  cost_usd: {res.cost_usd} (estimate {res.estimate_usd})")
    typer.echo(f"outputs: {res.outputs_dir}")


@remote_app.command("pack")
def remote_pack(
    project: ProjectArg,
    shot: ShotOpt,
    char: CharOpt,
    out: Annotated[Path, typer.Option("--out", help="Directory for layers.zip and job.json.")],
    task: Annotated[str, typer.Option("--task", help="Task to put in job.json.")] = (
        "identity_layer"
    ),
    params: Annotated[
        str, typer.Option("--params", help="Task params as JSON, e.g. '{\"require_gpu\": true}'.")
    ] = "{}",
) -> None:
    """Pack a shot's cropped character layers (layers/, from transform run) into a job spec."""
    import json as _json

    from thunkin.remote.payload import pack_shot

    try:
        proj = Project.open(project)
        data = pack_shot(proj, shot, char)
        span = proj.shot(shot)
        out.mkdir(parents=True, exist_ok=True)
        (out / "layers.zip").write_bytes(data)
        spec = {
            "task": task,
            "model_ref": "none",
            "inputs": {"layers": {"path": "layers.zip"}},
            "params": _json.loads(params),
            "seed": 0,
            "units": span.end_frame - span.start_frame + 1,
        }
        (out / "job.json").write_text(_json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    except (ThunkinError, ValueError) as exc:
        raise _fail(exc) from exc
    typer.echo(f"wrote {out / 'job.json'} ({len(data)} bytes of cropped layers)")


@remote_app.command("status")
def remote_status(
    job_hash: Annotated[str, typer.Argument(help="Job hash (from `remote estimate` or logs).")],
) -> None:
    """Show a job: cached (with timings and cost), in flight, or unknown."""
    from thunkin.remote.cache import ResultCache

    cache = ResultCache()
    try:
        entry = cache.get(job_hash)
        inflight = cache.get_inflight(job_hash)
    except ThunkinError as exc:
        raise _fail(exc) from exc
    if entry is not None:
        m = entry.meta
        typer.echo(f"done (cached) at {entry.path}")
        typer.echo(f"  task {m.get('task')}, provider {m.get('provider')}, {m.get('finished_at')}")
        for k, v in (m.get("timings") or {}).items():
            typer.echo(f"  {k}: {v}")
        typer.echo(f"  device: {m.get('device') or '?'}, attempts: {m.get('attempts')}")
        typer.echo(f"  cost_usd: {m.get('cost_usd')} ({m.get('cost_source')})")
    elif inflight is not None:
        typer.echo(
            f"in flight on {inflight.get('provider')} since {inflight.get('submitted_at')} "
            f"(attempt {inflight.get('attempt')}, process {inflight.get('pid')})"
        )
    else:
        typer.echo("unknown: not in the cache and not in flight")
        raise typer.Exit(1)


@remote_cache_app.command("list")
def remote_cache_list() -> None:
    """List cached results: hash, task, provider, size, cost."""
    from thunkin.remote.cache import ResultCache

    cache = ResultCache()
    entries = cache.entries()
    if not entries:
        typer.echo(f"no cached results in {cache.root}")
        return
    for e in entries:
        m = e.meta
        kb = cache.size_bytes(e) / 1024
        typer.echo(
            f"{e.hash}  {m.get('task', '?'):<16} {m.get('provider', '?'):<6} "
            f"{kb:9.1f} KiB  ${m.get('cost_usd') if m.get('cost_usd') is not None else '?'}  "
            f"{m.get('finished_at', '')}"
        )


@remote_cache_app.command("clear")
def remote_cache_clear(
    job_hash: Annotated[
        str | None, typer.Argument(help="Remove only this entry (default: everything).")
    ] = None,
    yes: Annotated[bool, typer.Option("--yes", help="Do not ask for confirmation.")] = False,
) -> None:
    """Delete cached results. Re-running a cleared job is paid for again."""
    from thunkin.remote.cache import ResultCache

    cache = ResultCache()
    what = job_hash or f"every cached result in {cache.root}"
    if not yes and not typer.confirm(f"delete {what}?"):
        raise typer.Exit(1)
    try:
        n = cache.clear(job_hash)
    except ThunkinError as exc:
        raise _fail(exc) from exc
    typer.echo(f"removed {n} cached result(s)")


@app.command()
def status(project: ProjectArg) -> None:
    """Show which stages are done for each shot, character and edit, with their timings."""
    from thunkin.pipeline.status import project_status

    try:
        proj = Project.open(project)
        rows = project_status(proj)
    except ThunkinError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc
    src = proj.manifest["source"]
    typer.echo(
        f"{proj.root}: {src['frame_count']} frames, {src['width']}x{src['height']} "
        f"@ {src['fps']:g} fps"
    )
    for r in rows:
        mark = "done   " if r.done else "not yet"
        secs = f"{r.seconds:6.1f} s" if r.seconds is not None else "       -"
        typer.echo(f"  {r.stage:<10} {r.where:<16} {mark} {secs}  {r.note}".rstrip())


@app.command()
def cleanup() -> None:
    """Run the optional cleanup pass (not implemented in this build)."""
    typer.echo("not implemented in this build", err=True)
    raise typer.Exit(2)


if __name__ == "__main__":
    app()
