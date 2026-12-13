"""Measure every plate backend on the fixtures with ground-truth masks (stand-in for WP-03).

    python scripts/plate_eval.py --fixtures fx/ [--only F01,F02] [--backends median+telea,telea]

`fx/` is the output of `thunkin fixtures generate`. Runs in memory (no project writes) and prints
a Markdown table: canonical PSNR (mean of per-frame PSNRs, capped at 100 dB) and flicker from
thunkin.eval.metrics, a pooled-MSE PSNR for comparison (inf when exact), the share
of hole pixels that had to be inpainted (never revealed), and build time. Extra rows:
- `short`: the first N frames of F01 only, so the figure barely moves (never-revealed case);
- `synthetic pan` clips with fractional camera speeds (sub-pixel alignment), from
  tests/plate_helpers.py.
"""

import argparse
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from plate_helpers import DictFrameSource, synthetic_clip  # noqa: E402

from thunkin import plate  # noqa: E402
from thunkin.eval.metrics import plate_psnr, plate_temporal_flicker  # noqa: E402
from thunkin.fixtures.export import read_gt_background, read_gt_masks  # noqa: E402
from thunkin.io.project import Project  # noqa: E402
from thunkin.plate.camera import CameraAnalysis, analyse_camera  # noqa: E402
from thunkin.plate.holes import build_holes  # noqa: E402


def pooled_psnr(plates: dict, gt: dict, holes: dict) -> float:
    """PSNR of the MSE pooled over all hole pixels of all frames (inf when exact)."""
    se, n = 0.0, 0
    for t, h in holes.items():
        m = h > 0
        d = plates[t][m].astype(np.float64) - gt[t][m].astype(np.float64)
        se, n = se + float((d * d).sum()), n + d.size
    return float("inf") if se == 0 else float(10 * np.log10(255.0**2 * n / se))


def _out(line: str, **_: object) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


BACKENDS = ["median+telea", "median", "aligned_median", "telea"]


def _row(
    name: str,
    shot: str,
    cam: CameraAnalysis,
    backend: str,
    frames: dict,
    holes: dict,
    gt: dict,
) -> str:
    t0 = time.perf_counter()
    b = plate.get(backend, camera=cam)
    out = b.build(DictFrameSource(frames), holes, margin_px=6)
    dt = time.perf_counter() - t0
    hole = b.stats.get("hole_px", 0)
    inp = b.stats.get("inpainted_px", 0)
    return (
        f"| {name} | {shot} | {cam.camera} | {backend} | {plate_psnr(out, gt, holes):.2f} | "
        f"{pooled_psnr(out, gt, holes):.2f} | "
        f"{plate_temporal_flicker(out, gt, holes):.3f} | {100 * inp / max(hole, 1):.1f} | "
        f"{dt:.2f} |"
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fixtures", type=Path, required=True)
    ap.add_argument("--only", default="F01,F02,F03,F04,F05,F06,F07,F08,F09")
    ap.add_argument("--backends", default=",".join(BACKENDS))
    ap.add_argument("--margin-px", type=int, default=6)
    ap.add_argument("--short", type=int, default=8, help="frames in the barely-moving F01 clip")
    args = ap.parse_args()
    backends = args.backends.split(",")
    _out(
        "| fixture | shot | camera | backend | PSNR dB | pooled PSNR dB | flicker | inpainted % "
        "| time s |"
    )
    _out("|---|---|---|---|---|---|---|---|---|")
    for fid in args.only.split(","):
        d = next(args.fixtures.glob(f"{fid}_*"))
        proj = Project.open(d / "project")
        ch, sh = read_gt_masks(d / "gt", "character"), read_gt_masks(d / "gt", "shadow")
        gt = read_gt_background(d / "gt")
        for sid in proj.shot_ids():
            span = proj.shot(sid)
            r = range(span.start_frame, span.end_frame + 1)
            frames = {i: f for i, f in proj.frames(span, cache_size=len(r)).iter()}
            holes = build_holes(
                {i: ch[i] for i in r}, {i: sh[i] for i in r}, margin_px=args.margin_px
            )
            cam = analyse_camera(frames, holes)
            g = {i: gt[i] for i in r}
            for b in backends:
                _out(_row(d.name, sid, cam, b, frames, holes, g), flush=True)
            if fid == "F01" and args.short:
                rs = list(r)[: args.short]
                fs = {i: frames[i] for i in rs}
                hs = {i: holes[i] for i in rs}
                cs = analyse_camera(fs, hs)
                for b in backends:
                    _out(
                        _row(
                            f"{d.name} first {args.short}",
                            sid,
                            cs,
                            b,
                            fs,
                            hs,
                            {i: g[i] for i in rs},
                        )
                    )
    for speed in (2.5, 2.3, -1.7):
        c = synthetic_clip("pan", speed=speed)
        holes = build_holes(c.masks, margin_px=args.margin_px)
        cam = analyse_camera(c.frames, holes)
        name = f"synthetic pan {speed} px/f"
        _out(_row(name, "-", cam, "median+telea", c.frames, holes, c.gt))
        ri = CameraAnalysis(
            "pan", {t: (float(round(x)), float(round(y))) for t, (x, y) in cam.offsets.items()}
        )
        _out(
            _row(name, "-", ri, "aligned_median", c.frames, holes, c.gt).replace(
                "aligned_median", "aligned_median, integer offsets"
            )
        )
    c = synthetic_clip("zoom")
    holes = build_holes(c.masks, margin_px=args.margin_px)
    cam = analyse_camera(c.frames, holes)
    for b in backends:
        _out(_row("synthetic zoom", "-", cam, b, c.frames, holes, c.gt))


if __name__ == "__main__":
    main()
