"""`thunkin status`: which stages are done for each shot, character and edit, with timings."""

from dataclasses import dataclass
from pathlib import Path

from thunkin.errors import ContractError
from thunkin.io.project import Project
from thunkin.io.stagelog import read_stage_log
from thunkin.pipeline.state import StageState


@dataclass
class StatusRow:
    stage: str
    where: str  # "s001/c1" or "s001/c1/e001" or ""
    done: bool
    seconds: float | None
    note: str = ""


def _pngs(d: Path) -> int:
    return sum(1 for _ in d.glob("*.png")) if d.is_dir() else 0


def _log_seconds(proj: Project, stage: str, shot: str, char: str, edit: str | None) -> float | None:
    """Timing from logs/<stage>.json for stages that were run by hand (not by `thunkin run`)."""
    doc = read_stage_log(proj.logs_dir, stage)
    entry = doc.get("entries", {}).get(f"{shot}/{char}")
    if entry:
        return entry.get("timings", {}).get("total_s")
    params = doc.get("params", {})
    same = params.get("shot") == shot and params.get("char") == char
    if same and (edit is None or params.get("edit") == edit):
        return doc.get("timings_s", {}).get("total_s")
    return None


def project_status(proj: Project) -> list[StatusRow]:
    state = StageState(proj)
    rows: list[StatusRow] = []

    def row(
        stage: str, key: str, where: str, done: bool, shot: str, char: str, edit: str | None
    ) -> None:
        e = state.get(key)
        secs = (
            e["seconds"] if e else (_log_seconds(proj, stage, shot, char, edit) if done else None)
        )
        note = "" if e or not done else "run by hand (not recorded by `thunkin run`)"
        rows.append(StatusRow(stage, where, done, secs, note))

    shots = proj.shot_ids()
    rows.append(StatusRow("shots", "", bool(shots), (state.get("shots") or {}).get("seconds"),
                          f"{len(shots)} shot(s)"))  # fmt: skip
    for sid in shots:
        try:
            span = proj.shot(sid)
        except ContractError:
            continue
        n = span.end_frame - span.start_frame + 1
        chars_root = proj.char_dir(sid, "_").parent
        chars = (
            sorted(c.name for c in chars_root.iterdir() if c.is_dir())
            if chars_root.is_dir()
            else []
        )
        for c in chars:
            w = f"{sid}/{c}"
            row(
                "segment",
                f"segment:{w}",
                w,
                _pngs(proj.masks_dir(sid, c, "character")) >= n,
                sid,
                c,
                None,
            )
            row("plate", f"plate:{w}", w, _pngs(proj.plate_dir(sid, c)) >= n, sid, c, None)
            edits_root = proj.edit_dir(sid, c, "_").parent
            edits = (
                sorted(e.name for e in edits_root.iterdir() if e.is_dir())
                if edits_root.is_dir()
                else []
            )
            for e in edits:
                we = f"{w}/{e}"
                row(
                    "transform",
                    f"transform:{we}",
                    we,
                    _pngs(proj.transformed_dir(sid, c, e)) >= n,
                    sid,
                    c,
                    e,
                )
                row(
                    "composite",
                    f"composite:{we}",
                    we,
                    _pngs(proj.composite_dir(sid, c, e)) >= n,
                    sid,
                    c,
                    e,
                )
    if proj.output_dir.is_dir():
        for out in sorted(proj.output_dir.glob("*.mp4")):
            if out.stem.endswith("_compare"):
                continue
            ent = state.get(f"render:{out.stem}")
            rows.append(StatusRow("render", out.stem, True, ent["seconds"] if ent else None,
                                  str(out.relative_to(proj.root))))  # fmt: skip
    return rows
