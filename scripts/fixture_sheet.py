"""Render one contact-sheet PNG per fixture: four sample frames and their ground truth.

Rows: the frame (with control points: green = visible, red = hidden), the ground-truth masks
(orange = character, blue = shadow, magenta = occluders, over a dimmed frame), and the true
background plate. Usage:

    python scripts/fixture_sheet.py --out reports/fixture_sheets [--only F01,F03] [--seed 0]
"""

import argparse
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

from thunkin.fixtures import scenes
from thunkin.fixtures.export import parse_only

CELL = (320, 180)
CHAR, SHADOW, OCC = (255, 140, 0), (40, 120, 255), (230, 40, 200)


def _mask_overlay(f: scenes.FrameGT) -> np.ndarray:
    img = (f.rgb.astype(np.float32) * 0.35).astype(np.uint8)
    for mask, color in [(f.shadow_mask, SHADOW), (f.char_mask, CHAR)] + [
        (m, OCC) for m in f.occluder_masks.values()
    ]:
        img[mask > 0] = color
    return img


def _sample_frames(fx: scenes.Fixture) -> list[int]:
    n = len(fx.frames)
    picks = [int(round(i * (n - 1) / 3)) for i in range(4)]
    if fx.cut_frames:  # show both sides of the cut
        picks = [0, fx.cut_frames[0] - 1, fx.cut_frames[0], n - 1]
    if fx.fixture_id == "F03":  # include a full-occlusion frame
        hidden = [i for i, f in enumerate(fx.frames) if not f.char_mask.any()]
        if hidden:
            picks[2] = hidden[len(hidden) // 2]
    if fx.fixture_id == "F05":  # include the apex of the jump
        lifts = [f.anchor_info["lift_px"] for f in fx.frames]
        picks[2] = int(np.argmax(lifts))
    return picks


def sheet(fx: scenes.Fixture) -> Image.Image:
    cw, ch = CELL
    picks = _sample_frames(fx)
    out = Image.new("RGB", (cw * 4, ch * 3 + 18), (20, 20, 20))
    draw = ImageDraw.Draw(out)
    draw.text(
        (4, 3),
        f"{fx.dir_name}  frames {picks}  rows: frame / GT masks / GT background",
        fill=(255, 255, 255),
    )
    for col, idx in enumerate(picks):
        f = fx.frames[idx]
        rgb = f.rgb.copy()
        for x, y, conf in f.control_points.values():
            if 0 <= x < rgb.shape[1] and 0 <= y < rgb.shape[0]:
                cv2.circle(
                    rgb, (int(round(x)), int(round(y))), 3, (0, 255, 0) if conf else (255, 0, 0), -1
                )
        rows = [rgb, _mask_overlay(f), f.background_rgb]
        for row, img in enumerate(rows):
            small = cv2.resize(img, CELL, interpolation=cv2.INTER_AREA)
            out.paste(Image.fromarray(small), (col * cw, 18 + row * ch))
        draw.text((col * cw + 4, 20), f"#{idx}", fill=(255, 255, 0))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--out", type=Path, default=Path("reports/fixture_sheets"))
    ap.add_argument("--only", default=None, help="comma-separated ids or names, e.g. F01,F03")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for fid in parse_only(args.only):
        fx = scenes.build(fid, args.seed)
        path = args.out / f"{fx.dir_name}.png"
        sheet(fx).save(path)
        sys.stdout.write(f"{path}\n")


if __name__ == "__main__":
    main()
