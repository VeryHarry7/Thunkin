"""Contact sheets: source / mask / plate / composite for a few frames of one fixture."""

from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from thunkin.eval.runner import fixture_dirs
from thunkin.io.frames import frame_name
from thunkin.io.project import Project

PANEL_W, PANEL_H = 320, 180
COLUMNS = ("source", "mask", "plate", "composite")
_GREY = 96
_MASK_TINT = np.array([255, 140, 0], np.float64)


def _read(path: Path, mode: str = "RGB") -> np.ndarray | None:
    if not path.is_file():
        return None
    with Image.open(path) as im:
        return np.array(im.convert(mode), dtype=np.uint8)


def _fit(img: np.ndarray, interpolation: int = cv2.INTER_AREA) -> np.ndarray:
    return cv2.resize(img, (PANEL_W, PANEL_H), interpolation=interpolation)


def _label(img: np.ndarray, text: str, scale: float = 0.45) -> np.ndarray:
    (w, h), base = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)
    cv2.rectangle(img, (0, 0), (w + 12, h + base + 8), (0, 0, 0), -1)
    cv2.putText(
        img, text, (6, h + 4), cv2.FONT_HERSHEY_SIMPLEX, scale, (255, 255, 255), 1, cv2.LINE_AA
    )
    return img


def _placeholder(text: str) -> np.ndarray:
    img = np.full((PANEL_H, PANEL_W, 3), _GREY, np.uint8)
    cv2.putText(
        img,
        text,
        (12, PANEL_H // 2),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.5,
        (240, 240, 240),
        1,
        cv2.LINE_AA,
    )
    return img


def pick_frames(gt_dir: Path | None, frame_count: int, n: int = 3) -> list[int]:
    """`n` frames near 25/50/75 percent of the clip, nudged to ones where GT shows the figure."""
    targets = [round(frame_count * (i + 1) / (n + 1)) for i in range(n)]
    if gt_dir is None:
        return targets
    out = []
    for t in targets:
        for d in sorted(range(-12, 13), key=abs):
            f = t + d
            m = (
                _read(gt_dir / "masks" / "character" / frame_name(f), "L")
                if 0 <= f < frame_count
                else None
            )
            if m is not None and m.any() and f not in out:
                out.append(f)
                break
        else:
            out.append(t)
    return out


def _shot_of(project: Project, frame: int) -> str | None:
    for sid in project.shot_ids():
        s = project.shot(sid)
        if s.start_frame <= frame <= s.end_frame:
            return sid
    return None


def contact_sheet(
    project_dir: str | Path,
    out_path: str | Path,
    *,
    gt_dir: str | Path | None = None,
    frames: list[int] | None = None,
    char_id: str = "c1",
    title: str = "",
) -> Path:
    """Write a PNG with one row per frame and the four columns of `COLUMNS`.

    A panel is drawn only if the stage output for that frame exists; otherwise it is a grey
    placeholder naming the missing stage. The mask panel tints the produced character mask over the
    source; the composite panel shows `cleanup/` if present, else `composite/`, of the first edit.
    """
    project = Project.open(project_dir)
    frames = frames or pick_frames(Path(gt_dir) if gt_dir else None, project.frame_count)
    rows = []
    for f in frames:
        sid = _shot_of(project, f)
        src = _read(project.frame_path(f))
        panels = [
            _label(_fit(src), f"source f{f}")
            if src is not None
            else _placeholder("source: missing")
        ]
        mask = _read(project.masks_dir(sid, char_id) / frame_name(f), "L") if sid else None
        if mask is not None and src is not None:
            m = (mask > 0)[..., None]
            tinted = np.where(m, 0.45 * src + 0.55 * _MASK_TINT, src).astype(np.uint8)
            panels.append(_label(_fit(tinted), "mask"))
        else:
            panels.append(_placeholder("mask: not run"))
        plate = _read(project.plate_dir(sid, char_id) / frame_name(f)) if sid else None
        panels.append(
            _label(_fit(plate), "plate") if plate is not None else _placeholder("plate: not run")
        )
        comp = None
        if sid:
            edits = project.char_dir(sid, char_id) / "edits"
            for e in sorted(p.name for p in edits.iterdir()) if edits.is_dir() else []:
                for d in (
                    project.cleanup_dir(sid, char_id, e),
                    project.composite_dir(sid, char_id, e),
                ):
                    comp = _read(d / frame_name(f))
                    if comp is not None:
                        break
                if comp is not None:
                    break
        panels.append(
            _label(_fit(comp), "composite")
            if comp is not None
            else _placeholder("composite: not run")
        )
        rows.append(np.concatenate(panels, axis=1))
    sheet = np.concatenate(rows, axis=0)
    if title:
        bar = np.full((24, sheet.shape[1], 3), 30, np.uint8)
        cv2.putText(
            bar, title, (8, 17), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA
        )
        sheet = np.concatenate([bar, sheet], axis=0)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(sheet).save(out_path)
    return out_path


def contact_sheets(
    root: str | Path, out_dir: str | Path, only: set[str] | None = None
) -> list[Path]:
    """One sheet per fixture under `root`, written to `out_dir/<fixture dir name>.png`."""
    out = []
    for d in fixture_dirs(root):
        if only and d.name.split("_")[0].upper() not in only:
            continue
        out.append(
            contact_sheet(
                d / "project", Path(out_dir) / f"{d.name}.png", gt_dir=d / "gt", title=d.name
            )
        )
    return out
