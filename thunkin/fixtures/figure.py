"""A parametric 2D cartoon figure with a named-joint skeleton.

The figure is drawn front-on: head (circle), torso (rounded rectangle), upper and lower arms and
legs (capsules), and feet (flat-bottomed capsules). Every part is a flat fill with a dark outline.
The `l_` / `r_` joints are the left / right of the image. Angles are measured from straight down
and are positive toward +x (the direction of travel).

All geometry is in index coordinates (pixel centre at integer coordinates, origin top-left).
"""

import math
from dataclasses import dataclass, replace

import cv2
import numpy as np

from thunkin.fixtures.raster import Color, Layer2D, SSCanvas

# Names and order from docs/ARCHITECTURE.md section 3.4.
CONTROL_POINT_NAMES = [
    "head_top",
    "chin",
    "l_shoulder",
    "r_shoulder",
    "l_hip",
    "r_hip",
    "l_knee",
    "r_knee",
    "l_ankle",
    "r_ankle",
    "l_wrist",
    "r_wrist",
]

# The foot's flat bottom sits this far below the integer floor row, so the lowest mask row is
# exactly `floor_y` (the bottom edge covers 90 percent of that row and none of the next).
CONTACT_OFFSET = 0.4


@dataclass(frozen=True)
class FigureStyle:
    """Colours and dimensions (outer sizes in px, outline included)."""

    shirt: Color = (214, 62, 58)
    pants: Color = (52, 76, 170)
    skin: Color = (246, 206, 166)
    shoes: Color = (96, 58, 34)
    outline_color: Color = (24, 22, 34)
    outline_px: float = 2.0
    head_r: float = 17.0
    torso_w: float = 36.0
    torso_h: float = 50.0
    hip_w: float = 16.0
    thigh: float = 30.0
    shin: float = 30.0
    upper_arm: float = 24.0
    fore_arm: float = 22.0
    leg_d: float = 11.0
    arm_d: float = 9.0
    foot_len: float = 14.0
    foot_h: float = 8.0
    head_color: Color | None = None  # defaults to `skin`
    facing: float = 1.0  # +1 faces +x (right), -1 faces left; mirrors swings, feet and eyes


PALETTES: list[dict[str, Color]] = [
    {
        "shirt": (214, 62, 58),
        "pants": (52, 76, 170),
        "skin": (246, 206, 166),
        "shoes": (96, 58, 34),
    },
    {
        "shirt": (236, 170, 40),
        "pants": (40, 120, 90),
        "skin": (226, 170, 130),
        "shoes": (60, 40, 30),
    },
    {
        "shirt": (60, 150, 210),
        "pants": (120, 50, 120),
        "skin": (250, 214, 180),
        "shoes": (40, 40, 50),
    },
    {
        "shirt": (150, 70, 190),
        "pants": (200, 120, 40),
        "skin": (200, 140, 100),
        "shoes": (30, 30, 30),
    },
]


def style_from_palette(index: int, **overrides: float) -> FigureStyle:
    return replace(FigureStyle(**PALETTES[index % len(PALETTES)]), **overrides)


def thin_limb_style() -> FigureStyle:
    """F06 figure: limbs are 3 px wide in total at output resolution (1 px outline)."""
    return FigureStyle(
        shirt=(214, 62, 58),
        pants=(70, 80, 130),
        skin=(76, 86, 138),
        head_color=(246, 206, 166),
        shoes=(60, 68, 112),
        outline_color=(40, 46, 80),
        outline_px=1.0,
        leg_d=3.0,
        arm_d=3.0,
        foot_h=4.0,
        foot_len=9.0,
    )


@dataclass(frozen=True)
class Pose:
    """Joint angles in radians (0 = hanging straight down, positive = toward +x)."""

    l_thigh: float = 0.0
    r_thigh: float = 0.0
    l_bend: float = 0.0  # knee flexion: lower leg angle = thigh angle - bend
    r_bend: float = 0.0
    l_arm: float = 0.0
    r_arm: float = 0.0
    l_elbow: float = 0.0  # elbow flexion: forearm angle = upper-arm angle + elbow
    r_elbow: float = 0.0
    lift: float = 0.0  # height of the lowest foot above the ground, px (>= 0)


def walk_cycle(t: float, *, period: float = 20.0, amplitude: float = 0.5) -> Pose:
    """Walking pose at frame time `t` (frames) for a gait cycle of `period` frames."""
    phase = 2 * math.pi * t / period
    legs = {}
    for side, offset in (("l", 0.0), ("r", math.pi)):
        p = phase + offset
        legs[f"{side}_thigh"] = amplitude * math.sin(p)
        legs[f"{side}_bend"] = 0.9 * max(0.0, math.cos(p))
        legs[f"{side}_arm"] = -0.55 * math.sin(p)
        legs[f"{side}_elbow"] = 0.45
    return Pose(**legs)


def jump(t: float, *, height: float = 70.0) -> Pose:
    """Airborne pose for normalised jump time `t` in [0, 1]: a parabola of peak `height` px."""
    t = min(max(t, 0.0), 1.0)
    return Pose(
        l_thigh=0.55,
        r_thigh=0.25,
        l_bend=1.0,
        r_bend=0.9,
        l_arm=-2.3,
        r_arm=2.3,
        l_elbow=0.2,
        r_elbow=-0.2,
        lift=height * 4.0 * t * (1.0 - t),
    )


@dataclass
class FigureRender:
    layer: Layer2D
    joints: dict[str, tuple[float, float]]
    control_points: dict[str, tuple[float, float]]
    pelvis: tuple[float, float]
    floor_y: int
    lift: float


class Figure:
    """Computes joint positions for a pose and rasterises the figure."""

    def __init__(self, style: FigureStyle | None = None) -> None:
        self.style = style or FigureStyle()

    # ---- skeleton --------------------------------------------------------------------------
    def _relative_joints(self, pose: Pose) -> dict[str, tuple[float, float]]:
        s = self.style
        j: dict[str, tuple[float, float]] = {"pelvis": (0.0, 0.0)}
        for side, sign in (("l", -1.0), ("r", 1.0)):
            thigh_a = getattr(pose, f"{side}_thigh")
            bend = getattr(pose, f"{side}_bend")
            hip = (sign * s.hip_w / 2, 2.0)
            f = s.facing
            knee = (hip[0] + f * s.thigh * math.sin(thigh_a), hip[1] + s.thigh * math.cos(thigh_a))
            shin_a = thigh_a - bend
            ankle = (knee[0] + f * s.shin * math.sin(shin_a), knee[1] + s.shin * math.cos(shin_a))
            sh = (sign * (s.torso_w - 4) / 2, -s.torso_h + 12)
            arm_a = getattr(pose, f"{side}_arm")
            elb = getattr(pose, f"{side}_elbow")
            elbow = (
                sh[0] + f * s.upper_arm * math.sin(arm_a),
                sh[1] + s.upper_arm * math.cos(arm_a),
            )
            wrist = (
                elbow[0] + f * s.fore_arm * math.sin(arm_a + elb),
                elbow[1] + s.fore_arm * math.cos(arm_a + elb),
            )
            j.update(
                {
                    f"{side}_hip": hip,
                    f"{side}_knee": knee,
                    f"{side}_ankle": ankle,
                    f"{side}_shoulder": sh,
                    f"{side}_elbow": elbow,
                    f"{side}_wrist": wrist,
                }
            )
        j["head"] = (0.0, -s.torso_h - s.head_r + 6.0)
        return j

    def joints(
        self, pose: Pose, x: float, floor_y: int
    ) -> tuple[dict[str, tuple[float, float]], tuple[float, float]]:
        """Absolute joint positions with the lowest foot resting `pose.lift` above the floor.

        Returns (joints, pelvis). The lowest foot bottom edge is at floor_y + CONTACT_OFFSET.
        """
        rel = self._relative_joints(pose)
        lowest = max(rel["l_ankle"][1], rel["r_ankle"][1]) + self.style.foot_h
        py = floor_y + CONTACT_OFFSET - lowest - pose.lift
        absolute = {k: (x + v[0], py + v[1]) for k, v in rel.items()}
        return absolute, (x, py)

    def control_points(
        self, joints: dict[str, tuple[float, float]]
    ) -> dict[str, tuple[float, float]]:
        """The 12 named control points, each placed inside the figure's silhouette."""
        s = self.style
        hx, hy = joints["head"]
        inset = s.outline_px + 2.0
        pts = {
            "head_top": (hx, hy - s.head_r + inset),
            "chin": (hx, hy + s.head_r - inset),
        }
        for name in CONTROL_POINT_NAMES[2:]:
            pts[name] = joints[name]
        return {n: pts[n] for n in CONTROL_POINT_NAMES}

    # ---- drawing ---------------------------------------------------------------------------
    def render(
        self, pose: Pose, x: float, floor_y: int, shape: tuple[int, int], ss: int = 2
    ) -> FigureRender:
        s = self.style
        j, pelvis = self.joints(pose, x, floor_y)
        cv = SSCanvas(shape[0], shape[1], ss)
        o = s.outline_px

        def capsule(
            p0: tuple[float, float], p1: tuple[float, float], d: float, fill: Color
        ) -> None:
            r = d / 2
            cv.capsule(p0, p1, r, s.outline_color)
            cv.capsule(p0, p1, max(r - o, 0.3), fill)

        def foot(side: str) -> None:
            ax, ay = j[f"{side}_ankle"]
            fr = s.foot_h / 2
            f = s.facing
            p0 = (ax - f * (3 - fr), ay + fr)
            p1 = (ax - f * (3 - s.foot_len + fr), ay + fr)
            cv.capsule(p0, p1, fr, s.outline_color)
            cv.capsule(p0, p1, max(fr - o, 0.3), s.shoes)

        for side in ("l", "r"):
            capsule(j[f"{side}_hip"], j[f"{side}_knee"], s.leg_d, s.pants)
            capsule(j[f"{side}_knee"], j[f"{side}_ankle"], s.leg_d, s.pants)
            foot(side)

        px, py = pelvis
        x0, x1 = px - s.torso_w / 2, px + s.torso_w / 2
        y0, y1 = py - s.torso_h, py + 8.0
        cv.rounded_rect(x0, y0, x1, y1, 10.0, s.outline_color)
        cv.rounded_rect(x0 + o, y0 + o, x1 - o, y1 - o, max(10.0 - o, 1.0), s.shirt)

        for side in ("l", "r"):
            capsule(j[f"{side}_shoulder"], j[f"{side}_elbow"], s.arm_d, s.shirt)
            capsule(j[f"{side}_elbow"], j[f"{side}_wrist"], s.arm_d, s.skin)

        hx, hy = j["head"]
        cv.circle(hx, hy, s.head_r, s.outline_color)
        cv.circle(hx, hy, s.head_r - o, s.head_color or s.skin)
        for ex in (5.0, 11.0):
            cv.circle(hx + s.facing * ex, hy - 1.0, 2.0, s.outline_color)

        return FigureRender(
            layer=cv.resolve(),
            joints=j,
            control_points=self.control_points(j),
            pelvis=pelvis,
            floor_y=floor_y,
            lift=pose.lift,
        )


# ---- drop shadow -----------------------------------------------------------------------------
def shadow_alpha(
    shape: tuple[int, int],
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    sigma: float = 3.0,
) -> np.ndarray:
    """Soft elliptical shadow coverage in [0, 1] (float32). Multiply the floor by 1 - a * dark."""
    canvas = np.zeros(shape, np.float32)
    cv2.ellipse(
        canvas,
        (int(round(cx * 16)), int(round(cy * 16))),
        (int(round(rx * 16)), int(round(ry * 16))),
        0,
        0,
        360,
        1.0,
        -1,
        cv2.LINE_AA,
        4,
    )
    return cv2.GaussianBlur(canvas, (0, 0), sigma)
