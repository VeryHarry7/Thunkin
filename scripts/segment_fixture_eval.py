"""Run a segment backend on the WP-01 fixtures from their default prompts.json (manual, not CI).

    python scripts/segment_fixture_eval.py --fixtures fx/ [--only F01,F09] \
        [--backend sam2] [--one-click mask,box,off] [--frames F02=22-57,F04=22-57] \
        [--shadow-method auto,photometric,backend,filter,box] [--probe-shadow] \
        [--jsonl results.jsonl] [--keep out_dir/]

`fx/` is the output of `thunkin fixtures generate`. Each (fixture, one-click mode) run copies
the fixture project to a temporary directory, optionally narrows shot s001 to a frame range
that contains the prompt frame (`--frames`; default: every frame), runs the real segment stage
(`run_segment`, so shadow and occluder clicks are segmented too, as for a user) and scores it
with `thunkin.eval.evaluate(..., stages=["segment"])`, the harness the integration tests use.
Also reported, outside the harness:
- `bottom_jitter`: std over frames of (b_t - b_{t-1}) - (g_t - g_{t-1}), where b and g are the
  lowest rows of the predicted and GT character masks (`anchor_jitter`'s formula applied to the
  mask's bottom row; WP-12b: anchor jitter fails above about +-1 px of edge noise per frame),
  plus the largest |step error| and the share of steps with |error| > 1 px;
- `feet_anchor_jitter`: the transform stage's own feet anchors (`compute_anchors`, mode feet,
  default 7-frame smoothing) on the predicted masks, scored with `anchor_jitter` against the
  harness's GT reference (`anchor.y - lift_px` where the feet are visible), i.e. what the
  scale row would read before any scaling; `feet_anchor_jitter_gt` is the same on GT masks;
- the same three numbers and IoU / boundary F after the WP-03 3-frame temporal median, computed
  from the written masks with `postprocess(..., PostProcess(temporal_median=True))`;
- shadow rows (WP-03c): `shadow_iou` from the harness (frames where both shadows are empty are
  skipped; "n/a" when both are empty everywhere), shadow precision and recall over all frames,
  the number of frames with a predicted shadow and the stage's shadow record. `--shadow-method`
  runs each listed method (auto, backend, photometric, filter, box). `--probe-shadow` adds a
  shadow click 6 px below the character's lowest GT pixel on the prompt frame of a fixture that
  has no shadow (F01), to check that no shadow is invented there;
- occluder IoU when the fixture prompts one; the one-click expansion record
  (`logs/segment.json`); wall time of the whole stage (`timings.total_s`).
Results are printed as Markdown and appended, one JSON object per run, to `--jsonl`. With
`--keep DIR` each segmented project is kept as DIR/<fixture>-<mode> for inspection.
sam2 needs the `segment-ml` extra and cached weights (never downloaded here).
"""

import argparse
import json
import math
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np

from thunkin.eval import evaluate
from thunkin.eval.metrics import anchor_jitter, mask_boundary_f, mask_iou, mask_lowest_row
from thunkin.fixtures.export import read_gt_masks
from thunkin.io.project import Project
from thunkin.io.stagelog import read_stage_log
from thunkin.segment.postprocess import PostProcess, postprocess
from thunkin.segment.prompts import load_prompts
from thunkin.segment.stage import run_segment
from thunkin.transform.anchor import compute_anchors
from thunkin.types import PointPrompt

ALL = ["F01", "F02", "F03", "F04", "F05", "F06", "F09"]


def _out(line: str = "") -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def bottom_row_stats(pred: dict[int, np.ndarray], gt: dict[int, np.ndarray]) -> dict[str, Any]:
    """Frame-to-frame error of the predicted mask's lowest row against GT's (see docstring)."""
    keys = sorted(pred)
    b = np.array([mask_lowest_row(pred[t]) for t in keys])
    g = np.array([mask_lowest_row(gt[t]) for t in keys])
    e = np.diff(b) - np.diff(g)
    e = e[np.isfinite(e)]
    if e.size == 0:
        return {"bottom_jitter": None, "bottom_max_err": None, "bottom_frac_gt1": None}
    return {
        "bottom_jitter": round(anchor_jitter(b, g), 4),
        "bottom_max_err": float(np.abs(e).max()),
        "bottom_frac_gt1": round(float(np.mean(np.abs(e) > 1)), 4),
    }


def feet_anchor_jitter(
    masks: dict[int, np.ndarray], gt: dict[int, np.ndarray], anchors: dict
) -> float | None:
    """anchor_jitter of the transform's smoothed feet anchors (see module docstring)."""
    track = compute_anchors(masks, mode="feet")
    ys, ref = [], []
    for t in sorted(masks):
        a = anchors[str(t)]
        feet_visible = bool(gt[t].any()) and (a["contact_visible"] or not a["grounded"])
        ref.append(math.floor(a["y"] - a["lift_px"] + 0.5) if feet_visible else math.nan)
        pt = track.anchors.get(t)
        ys.append(math.nan if pt is None else pt[1])
    try:
        return round(anchor_jitter(ys, ref), 4)
    except ValueError:
        return None


def _fid(path: Path) -> str:
    return path.name.split("_", 1)[0]


def shadow_stats(pred: dict[int, np.ndarray], gt: dict[int, np.ndarray]) -> dict[str, Any]:
    """Pixel precision / recall of the shadow over all frames, and frames with a shadow."""
    tp = sum(int(np.count_nonzero((pred[t] > 0) & (gt[t] > 0))) for t in pred)
    npred = sum(int(np.count_nonzero(pred[t])) for t in pred)
    ngt = sum(int(np.count_nonzero(gt[t])) for t in pred)
    return {
        "shadow_precision": round(tp / npred, 4) if npred else None,
        "shadow_recall": round(tp / ngt, 4) if ngt else None,
        "shadow_pred_px": npred,
        "shadow_frames": sum(1 for t in pred if pred[t].any()),
    }


def _probe_click(project: Project, gt_dir: Path) -> None:
    """Add a shadow click just below the feet on the character's prompt frame (no-shadow test)."""
    from thunkin.segment.prompts import add_click

    sid = project.shot_ids()[0]
    char = load_prompts(project, sid, "c1").character[0]
    m = read_gt_masks(gt_dir)[char.frame] > 0
    ys, xs = np.nonzero(m)
    y = int(ys.max())
    x = int(np.mean(xs[ys >= y - 2]))
    click = PointPrompt(char.frame, x, min(y + 6, m.shape[0] - 1), 1)
    add_click(project, sid, "c1", click, kind="shadow")


def run_one(
    fx_dir: Path,
    mode: str,
    backend: str,
    variant: str,
    frames: tuple[int, int] | None,
    keep: Path | None = None,
    shadow_method: str = "auto",
    probe_shadow: bool = False,
) -> dict:
    fid = _fid(fx_dir)
    gt_dir = fx_dir / "gt"
    with tempfile.TemporaryDirectory(prefix=f"segeval-{fid}-") as tmp:
        root = Path(tmp) / "project"
        shutil.copytree(fx_dir / "project", root)
        project = Project.open(root)
        if frames is not None:  # narrow s001 to the range; the prompts must lie inside it
            path = root / "shots" / "s001" / "shot.json"
            doc = json.loads(path.read_text())
            doc["start_frame"], doc["end_frame"] = frames
            path.write_text(json.dumps(doc, indent=2))
            project = Project.open(root)
        has_shadow = bool(json.loads((gt_dir / "meta.json").read_text()).get("has_shadow"))
        if probe_shadow and not has_shadow:
            _probe_click(project, gt_dir)
        kwargs: dict[str, Any] = {}
        if backend == "sam2":
            kwargs.update(download=False, one_click=mode, variant=variant)
        t0 = time.perf_counter()
        recs = {}
        for shot_id in project.shot_ids():
            recs[shot_id] = run_segment(
                project, shot_id, "c1", backend=backend, device="cpu", backend_kwargs=kwargs,
                shadow_method=shadow_method,
            )  # fmt: skip
        wall = time.perf_counter() - t0
        report = evaluate(root, gt_dir, stages=["segment"])
        gt = read_gt_masks(gt_dir)
        pred: dict[int, np.ndarray] = {}
        extra: dict[str, float] = {}
        for shot_id in project.shot_ids():
            pred.update(project.read_masks(shot_id, "c1"))
            if project.masks_dir(shot_id, "c1", "shadow").is_dir():
                sp = project.read_masks(shot_id, "c1", kind="shadow")
                sg = read_gt_masks(gt_dir, "shadow")
                extra.update(shadow_stats(sp, {t: sg[t] for t in sp}))
                v = report.value("shadow_iou", fid)
                extra["shadow_iou"] = None if v is None else round(v, 4)
            occ_root = project.char_dir(shot_id, "c1") / "masks" / "occluders"
            if occ_root.is_dir():
                for d in sorted(p for p in occ_root.iterdir() if p.is_dir()):
                    op = project.read_masks(shot_id, "c1", kind="occluders", occ_id=d.name)
                    og = read_gt_masks(gt_dir, "occluders", d.name)
                    extra[f"occluder_{d.name}_iou"] = round(mask_iou(op, {t: og[t] for t in op}), 4)
        gts = {t: gt[t] for t in pred}
        anchors = json.loads((gt_dir / "anchor.json").read_text())["frames"]
        med = postprocess(pred, PostProcess(temporal_median=True))
        log = read_stage_log(project.logs_dir, "segment") or {}
        entries = log.get("entries", {})
        expansion = [e.get("expansion") for e in entries.values() if e.get("expansion")]
        res = {
            "fixture": fid,
            "backend": backend,
            "variant": variant if backend == "sam2" else None,
            "one_click": mode if backend == "sam2" else None,
            "frames": [min(pred), max(pred)],
            "n_frames": len(pred),
            "prompt_frames": sorted({f for r in recs.values() for f in r["prompt_frames"]}),
            "mask_iou": report.value("mask_iou", fid),
            "mask_boundary_f": report.value("mask_boundary_f", fid),
            "target_status": {
                r.metric: r.status for r in report.rows("segment", [fid]) if r.target_id
            },
            **bottom_row_stats(pred, gts),
            "feet_anchor_jitter": feet_anchor_jitter(pred, gts, anchors),
            "feet_anchor_jitter_gt": feet_anchor_jitter(gts, gts, anchors),
            "median_mask_iou": round(mask_iou(med, gts), 4),
            "median_mask_boundary_f": round(mask_boundary_f(med, gts), 4),
            **{f"median_{k}": v for k, v in bottom_row_stats(med, gts).items()},
            **extra,
            "stage_total_s": round(sum(r["timings"]["total_s"] for r in recs.values()), 1),
            "character_s": round(sum(r["timings"]["character_s"] for r in recs.values()), 1),
            "wall_s": round(wall, 1),
            "expansion": expansion,
            "shadow_method": shadow_method,
            "shadow_record": [e.get("shadow") for e in entries.values() if e.get("shadow")],
            "shadow_s": {
                k: v
                for r in recs.values()
                for k, v in r["timings"].items()
                if k.startswith("shadow") or k == "load_shadow_s"
            },
        }
        if keep is not None:
            dest = keep / f"{fid}-{mode}-{shadow_method}"
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(root, dest)
    return res


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--fixtures", required=True, type=Path)
    ap.add_argument("--only", default=",".join(ALL))
    ap.add_argument("--backend", default="sam2")
    ap.add_argument("--variant", default="tiny")
    ap.add_argument("--one-click", default="mask", help="comma-separated: mask, box, off")
    ap.add_argument("--frames", default="", help="FID=a-b,... (inclusive); default all frames")
    ap.add_argument("--jsonl", type=Path, default=None)
    ap.add_argument("--keep", type=Path, default=None, help="keep segmented projects here")
    ap.add_argument("--shadow-method", default="auto", help="comma-separated shadow methods")
    ap.add_argument("--probe-shadow", action="store_true", help="shadow click on no-shadow clips")
    args = ap.parse_args()
    spans: dict[str, tuple[int, int]] = {}
    for item in filter(None, args.frames.split(",")):
        fid, rng = item.split("=")
        a, b = rng.split("-")
        spans[fid] = (int(a), int(b))
    wanted = args.only.split(",")
    dirs = {_fid(p): p for p in sorted(args.fixtures.iterdir()) if p.is_dir()}
    modes = args.one_click.split(",") if args.backend == "sam2" else ["-"]
    cols = [
        "fixture", "one_click", "frames", "n_frames", "mask_iou", "mask_boundary_f",
        "bottom_jitter", "bottom_frac_gt1", "median_mask_iou", "median_bottom_jitter",
        "stage_total_s",
    ]  # fmt: skip
    _out("| " + " | ".join(cols) + " | extra |")
    _out("|" + "---|" * (len(cols) + 1))
    shadow_methods = args.shadow_method.split(",")
    for fid in wanted:
        for mode, sm in [(m, s) for m in modes for s in shadow_methods]:
            res = run_one(
                dirs[fid], mode, args.backend, args.variant, spans.get(fid), args.keep, sm,
                args.probe_shadow,
            )  # fmt: skip
            if args.jsonl:
                with args.jsonl.open("a") as f:
                    f.write(json.dumps(res) + "\n")
            keys = (
                "shadow_method", "shadow_iou", "shadow_precision", "shadow_recall",
                "shadow_frames", "shadow_s", "occluder_o1_iou",
            )  # fmt: skip
            extra = ", ".join(f"{k}={res[k]}" for k in keys if k in res)
            vals = [res[c] for c in cols]
            _out("| " + " | ".join(f"{v:.4f}" if isinstance(v, float) else str(v) for v in vals)
                 + f" | {extra} |")  # fmt: skip


if __name__ == "__main__":
    main()
