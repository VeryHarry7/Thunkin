"""Helpers for plate tests: an in-memory FrameSource and small synthetic clips with exact GT."""

import shutil
from dataclasses import dataclass

import cv2
import numpy as np

from thunkin.fixtures.background import make_background
from thunkin.fixtures.export import read_gt_masks
from thunkin.io.project import Project
from thunkin.types import ShotSpan


class DictFrameSource:
    """In-memory FrameSource over {global index: frame}."""

    def __init__(self, frames: dict, shot_id: str = "s001") -> None:
        self._frames = frames
        ks = sorted(frames)
        self._span = ShotSpan(shot_id, ks[0], ks[-1])

    def __len__(self) -> int:
        return len(self._frames)

    def frame_range(self) -> ShotSpan:
        return self._span

    def get(self, i: int) -> np.ndarray:
        return self._frames[i]

    def iter(self):
        for i in sorted(self._frames):
            yield i, self._frames[i]


@dataclass
class Clip:
    frames: dict
    masks: dict  # hard character masks (0/255), not dilated
    gt: dict  # true background per frame
    offsets: dict  # true camera offsets (frame_t(x, y) == plate(x + dx, y + dy))


def synthetic_clip(
    kind: str = "static",
    *,
    n: int = 24,
    w: int = 320,
    h: int = 180,
    speed: float = 2.5,
    seed: int = 3,
) -> Clip:
    """A textured background with an outlined ellipse 'character' walking left to right.

    kind: 'static' (no camera motion), 'pan' (camera moves `speed` px/frame to the right, any
    real value; fractional speeds are rendered with bicubic resampling of a wide plate) or 'zoom'
    (1 percent zoom per frame about the centre: not a translation).
    """
    wide = make_background(
        w + int(np.ceil(abs(speed) * n)) + 8, h, seed, ground="tiles", horizon=int(h * 0.55)
    )
    base = max(0.0, -speed * (n - 1))
    frames, masks, gt, offsets = {}, {}, {}, {}
    for t in range(n):
        if kind == "static":
            bg, off = wide[:, :w].copy(), (0.0, 0.0)
        elif kind == "pan":
            off = (speed * t, 0.0)
            m = np.float32([[1, 0, base + off[0]], [0, 1, 0]])
            bg = cv2.warpAffine(wide, m, (w, h), flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP)
        elif kind == "zoom":
            s = 1.0 + 0.01 * t
            m = cv2.getRotationMatrix2D((w / 2, h / 2), 0, s)
            bg = cv2.warpAffine(wide[:, :w], m, (w, h), flags=cv2.INTER_CUBIC)
            off = (0.0, 0.0)
        else:
            raise ValueError(kind)
        cx, cy = int(40 + 9 * t), int(h * 0.55)
        mask = np.zeros((h, w), np.uint8)
        cv2.ellipse(mask, (cx, cy), (18, 34), 0, 0, 360, 255, -1)
        img = bg.copy()
        img[mask > 0] = (220, 120, 60)
        cv2.ellipse(img, (cx, cy), (18, 34), 0, 0, 360, (20, 20, 20), 2, cv2.LINE_AA)
        mask = cv2.dilate(mask, np.ones((3, 3), np.uint8))  # outline core is inside the mask
        frames[t], masks[t], gt[t], offsets[t] = img, mask, bg, off
    return Clip(frames, masks, gt, offsets)


def project_with_gt_masks(fixture_set, fixture_id: str, dest) -> Project:
    """Copy a fixture project to `dest` and install its GT character/shadow masks as c1 masks.

    Stands in for the segmentation stage (WP-03): the plate stage reads masks only through
    `Project.read_masks`, so real masks drop in unchanged.
    """
    shutil.copytree(fixture_set.project_dir(fixture_id), dest)
    proj = Project.open(dest)
    gt = fixture_set.gt_dir(fixture_id)
    for kind in ("character", "shadow"):
        allm = read_gt_masks(gt, kind)
        for sid in proj.shot_ids():
            span = proj.shot(sid)
            sub = {i: allm[i] for i in range(span.start_frame, span.end_frame + 1)}
            proj.write_masks(sid, "c1", sub, kind=kind)
    return proj
