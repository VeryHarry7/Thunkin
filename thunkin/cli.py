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
    ("shots", "Detect shots in a project (not implemented in this build)."),
    ("segment", "Track a clicked character through a shot (not implemented in this build)."),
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
