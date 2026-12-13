"""Before/after contact sheets for the plate stage: source | hole | plate | |plate - GT| x4.

    python scripts/plate_sheet.py --fixtures fx/ --out docs/handoffs/WP-04-sheets \
        [--only F01,F02] [--backend median+telea] [--frames N]

Uses the fixtures' ground-truth masks in place of segmentation. Three sample frames per fixture
(start, middle, end of the shot). `--frames N` keeps only the first N frames of the shot (a
barely-moving figure: the never-revealed case).
"""

import argparse
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from plate_helpers import DictFrameSource  # noqa: E402

from thunkin import plate  # noqa: E402
from thunkin.fixtures.export import read_gt_background, read_gt_masks  # noqa: E402
from thunkin.io.project import Project  # noqa: E402
from thunkin.plate.holes import build_holes  # noqa: E402


def _label(img: np.ndarray, text: str) -> np.ndarray:
    out = img.copy()
    cv2.putText(out, text, (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.putText(out, text, (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
    return out


def sheet(fx_dir: Path, backend: str, n_frames: int | None) -> np.ndarray:
    proj = Project.open(fx_dir / "project")
    sid = proj.shot_ids()[-1]
    span = proj.shot(sid)
    r = list(range(span.start_frame, span.end_frame + 1))[: n_frames or None]
    frames = {i: proj.frames(span).get(i) for i in r}
    ch, sh = read_gt_masks(fx_dir / "gt", "character"), read_gt_masks(fx_dir / "gt", "shadow")
    gt = read_gt_background(fx_dir / "gt")
    holes = build_holes({i: ch[i] for i in r}, {i: sh[i] for i in r})
    out = plate.get(backend).build(DictFrameSource(frames, sid), holes)
    rows = []
    for i in (r[0], r[len(r) // 2], r[-1]):
        hole_vis = frames[i].copy()
        m = holes[i] > 0
        hole_vis[m] = (0.4 * hole_vis[m] + 0.6 * np.array([255, 0, 255])).astype(np.uint8)
        err = np.abs(out[i].astype(int) - gt[i].astype(int)).max(-1)
        err_vis = np.repeat(np.clip(err * 4, 0, 255).astype(np.uint8)[..., None], 3, -1)
        rows.append(
            np.concatenate(
                [
                    _label(frames[i], f"{fx_dir.name} {sid} frame {i}: source"),
                    _label(hole_vis, "dilated hole (6 px)"),
                    _label(out[i], f"plate ({backend})"),
                    _label(err_vis, "|plate - GT| x4"),
                ],
                axis=1,
            )
        )
    return np.concatenate(rows, axis=0)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fixtures", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--only", default="F01,F02,F04")
    ap.add_argument("--backend", default="median+telea")
    ap.add_argument("--frames", type=int, default=None)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for fid in args.only.split(","):
        d = next(args.fixtures.glob(f"{fid}_*"))
        img = sheet(d, args.backend, args.frames)
        suffix = f"_first{args.frames}" if args.frames else ""
        name = f"{d.name}{suffix}_{args.backend.replace('+', '_')}.png"
        small = cv2.resize(
            img, (img.shape[1] // 2, img.shape[0] // 2), interpolation=cv2.INTER_AREA
        )
        cv2.imwrite(str(args.out / name), cv2.cvtColor(small, cv2.COLOR_RGB2BGR))
        sys.stdout.write(f"{args.out / name}\n")


if __name__ == "__main__":
    main()
