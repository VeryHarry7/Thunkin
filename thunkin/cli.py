"""Thunkin command line. One subcommand per stage plus `run`; init and segment work so far."""

from pathlib import Path
from typing import Annotated

import typer

from thunkin import __version__
from thunkin.errors import ThunkinError
from thunkin.io.project import Project

app = typer.Typer(
    help="Change a character's size and proportions in existing animated video.",
    no_args_is_help=True,
    add_completion=False,
)

LICENSE_NOTICE = (
    "Thunkin is for editing content you have the rights to. It does not download anything."
)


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
    video: Annotated[Path, typer.Argument(help="Input video file (anything ffmpeg decodes).")],
    project: Annotated[Path, typer.Argument(help="Project directory to create (must not exist).")],
) -> None:
    """Create a project directory: extract frames and audio and write the manifest."""
    typer.echo(LICENSE_NOTICE, err=True)
    try:
        proj = Project.create(video, project)
    except ThunkinError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc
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
) -> None:
    """Track the character through the shot from the clicks saved in prompts.json.

    Writes a mask for every frame of the shot (character, plus shadow and occluders if you
    clicked them) and a timing log in logs/segment.json.
    """
    try:
        _run_segment(
            project, shot, char, backend, device, temporal_median, fill_holes_px, min_component_px
        )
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

    Click two or three clearly different parts of the character (head, body, legs): with the
    sam2 backend a single click often selects only the part you clicked. Clicks on several
    frames are all used: each frame of the shot follows the clicks on the nearest clicked
    frame. Add a click on a later frame to fix tracking from there on.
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


def _stub(name: str, help_text: str) -> None:
    def command() -> None:
        typer.echo("not implemented in this build", err=True)
        raise typer.Exit(2)

    command.__doc__ = help_text
    app.command(name=name)(command)


for _name, _help in [
    ("shots", "Detect shots in a project (not implemented in this build)."),
    ("plate", "Build the clean background plate (not implemented in this build)."),
    ("track", "Track control points for proportion edits (not implemented in this build)."),
    ("transform", "Apply an edit to the character layer (not implemented in this build)."),
    ("composite", "Composite edited layers over the plate (not implemented in this build)."),
    ("cleanup", "Run the optional cleanup pass (not implemented in this build)."),
    ("render", "Encode edited frames to a video (not implemented in this build)."),
    ("eval", "Run the evaluation harness (not implemented in this build)."),
    ("run", "Run every stage end to end (not implemented in this build)."),
]:
    _stub(_name, _help)

if __name__ == "__main__":
    app()
