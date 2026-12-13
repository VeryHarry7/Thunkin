"""Rigid parts of the named control points.

A single point inside a flat-coloured limb cannot be followed on its own (aperture problem),
but the limb as a whole can. So the articulated tracker follows *parts*: groups of the named
control points that move rigidly together, each with the image pixels it covers on the seed frame:

* `head`: head_top, chin
* `torso`: any two or more of l_shoulder, r_shoulder, l_hip, r_hip
* `l_thigh`, `l_shin`, `r_thigh`, `r_shin`: hip-knee and knee-ankle
* `l_arm`, `r_arm`: shoulder-wrist
* a lone joint whose partners were not placed becomes a small part of its own (its
  surroundings within 10 px).

When both ends of a chain are not placed (a knee missing, say), the hip-ankle pair becomes one
part. Parts that cannot be formed from the placed names are simply absent: any subset of the
twelve names works.
"""

from dataclasses import dataclass

import cv2
import numpy as np

from thunkin.types import Mask

BONE_PARTS = (
    ("l_thigh", ("l_hip", "l_knee")),
    ("l_shin", ("l_knee", "l_ankle")),
    ("r_thigh", ("r_hip", "r_knee")),
    ("r_shin", ("r_knee", "r_ankle")),
    ("l_arm", ("l_shoulder", "l_wrist")),
    ("r_arm", ("r_shoulder", "r_wrist")),
)
BONE_FALLBACK = (  # used when the middle joint is missing
    ("l_leg", ("l_hip", "l_ankle"), "l_knee"),
    ("r_leg", ("r_hip", "r_ankle"), "r_knee"),
)
TORSO = ("l_shoulder", "r_shoulder", "l_hip", "r_hip")
END_EXTENSION = {
    "l_shin": 16.0,
    "r_shin": 16.0,
    "l_leg": 16.0,
    "r_leg": 16.0,
    "l_arm": 8.0,
    "r_arm": 8.0,
}


@dataclass
class Part:
    name: str
    joints: list[str]
    region: np.ndarray | None = None  # bool mask on the full frame (seed frame)


def part_layout(names: list[str]) -> list[tuple[str, list[str]]]:
    """(part name, joints) for the placed `names`."""
    have = set(names)
    parts: list[tuple[str, list[str]]] = []
    used: set[str] = set()
    if {"head_top", "chin"} <= have:
        parts.append(("head", ["head_top", "chin"]))
        used |= {"head_top", "chin"}
    torso = [n for n in TORSO if n in have]
    if len(torso) >= 2:
        parts.append(("torso", torso))
        used |= set(torso)
    for pname, (a, b) in BONE_PARTS:
        if a in have and b in have:
            parts.append((pname, [a, b]))
            used |= {a, b}
    for pname, (a, b), mid in BONE_FALLBACK:
        if a in have and b in have and mid not in have:
            parts.append((pname, [a, b]))
            used |= {a, b}
    for n in names:
        if n not in used:
            parts.append((f"pt_{n}", [n]))
    return parts


def _dist_to_segment(px: np.ndarray, py: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    ab = b - a
    denom = max(float(ab @ ab), 1e-9)
    t = np.clip(((px - a[0]) * ab[0] + (py - a[1]) * ab[1]) / denom, 0.0, 1.0)
    return np.hypot(px - (a[0] + t * ab[0]), py - (a[1] + t * ab[1]))


def build_parts(
    points: dict[str, tuple[float, float]],
    image: np.ndarray,
    mask: Mask | None,
) -> list[Part]:
    """Parts of the placed points, each with the (seed-frame) pixels it covers."""
    h, w = image.shape
    layout = part_layout(list(points))
    keep = (
        np.ones((h, w), bool) if mask is None else cv2.dilate(mask, np.ones((5, 5), np.uint8)) > 0
    )
    inside = mask > 0 if mask is not None else keep
    dt = cv2.distanceTransform(inside.astype(np.uint8), cv2.DIST_L2, 3)
    ys, xs = np.mgrid[0:h, 0:w]
    xs, ys = xs.astype(np.float32), ys.astype(np.float32)

    # distance of every pixel to every part's (extended) skeleton segment, scaled by its radius
    best = np.full((h, w), np.inf, np.float32)
    owner = np.full((h, w), -1, np.int32)
    torso_poly: np.ndarray | None = None
    for k, (pname, joints) in enumerate(layout):
        pts = np.array([points[j] for j in joints], np.float64)
        if pname == "torso":
            hull = cv2.convexHull(pts.astype(np.float32)).astype(np.int32)
            poly = np.zeros((h, w), np.uint8)
            cv2.fillConvexPoly(poly, hull, 1)
            rad = 5
            if len(joints) < 3:  # a thin sliver of points: grow to the body's half-width
                cx, cy = pts.mean(0)
                rad = int(
                    np.clip(dt[int(np.clip(cy, 0, h - 1)), int(np.clip(cx, 0, w - 1))], 5, 20)
                )
            poly = cv2.dilate(poly, np.ones((2 * rad + 1, 2 * rad + 1), np.uint8))
            torso_poly = (poly > 0) & keep
            continue
        a, b = pts[0], pts[-1]
        if len(joints) == 1:
            r = 10.0
            b = a.copy()
        else:
            ext = END_EXTENSION.get(pname, 0.0)
            seg = b - a
            length = float(np.hypot(*seg))
            if ext and length > 1e-6:
                b = b + seg / length * min(ext, 0.5 * length)
            sample = np.linspace(a, b, 9)
            r = float(
                np.clip(
                    max(
                        dt[int(np.clip(round(y), 0, h - 1)), int(np.clip(round(x), 0, w - 1))]
                        for x, y in sample
                    ),
                    3.0,
                    30.0,
                )
                + 2.0
            )
            if pname == "head":  # circle-ish: the head extends past the two points
                r = max(r, 0.5 * length + 2.0)
        d = _dist_to_segment(xs, ys, a, b) / r
        better = (d < best) & (d <= 1.0)
        best[better] = d[better]
        owner[better] = k
    parts: list[Part] = []
    for k, (pname, joints) in enumerate(layout):
        arm_owned = np.zeros((h, w), bool)
        for k2, (n2, _) in enumerate(layout):
            if n2.endswith("_arm"):
                arm_owned |= owner == k2
        if pname == "torso" and torso_poly is not None:
            region = torso_poly & keep & ~arm_owned
        else:
            region = (owner == k) & keep
            if torso_poly is not None and not pname.endswith("_arm"):
                region = region & ~torso_poly
        part = Part(pname, joints, region=region)
        parts.append(part)
    return parts
