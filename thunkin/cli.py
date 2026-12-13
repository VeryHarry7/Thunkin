"""Thunkin command line. One subcommand per stage plus `run`; only `init` is implemented."""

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


def _stub(name: str, help_text: str) -> None:
    def command() -> None:
        typer.echo("not implemented in this build", err=True)
        raise typer.Exit(2)

    command.__doc__ = help_text
    app.command(name=name)(command)


for _name, _help in [
    ("segment", "Track a clicked character through a shot (not implemented in this build)."),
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
