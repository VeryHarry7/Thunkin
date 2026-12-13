"""The ten fixture scenes F01-F10 (docs/EVALUATION.md section 2).

Each `f01_walk_static`-style function returns a `Fixture`: per-frame
`(rgb, char_mask, shadow_mask, background_rgb, anchor_xy, control_points, occluder_masks)` plus
the shot list. Everything is deterministic from `seed`.

Definitions used by the ground truth:
- `char_mask` is the *visible* character: pixels of the character not covered by an occluder.
- `background_rgb` is the scene rendered with the character and its shadow hidden. Everything
  else (props, pillar, the second figure in F09) stays.
- `shadow_mask` is the visible part of the shadow (pixels where the shadow darkens the floor by
  at least half its peak), excluding character and occluder pixels.
- Occluders: the pillar in F03 (`o1`), and the second, nearer figure in F09 (`o1`).
"""

from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from thunkin.fixtures.background import make_background
from thunkin.fixtures.figure import (
    CONTROL_POINT_NAMES,
    Figure,
    FigureStyle,
    Pose,
    jump,
    shadow_alpha,
    style_from_palette,
    thin_limb_style,
    walk_cycle,
)
from thunkin.fixtures.raster import Layer2D, SSCanvas, compose, to_u8

W, H, FPS = 640, 360, 24
CHAR_ID = "c1"
HORIZON = 190
FLOOR_Y = 318
STRIDE = 120.0  # px of travel per full gait cycle (two steps)


@dataclass
class FrameGT:
    rgb: np.ndarray
    char_mask: np.ndarray
    shadow_mask: np.ndarray
    background_rgb: np.ndarray
    anchor_xy: tuple[float, float]
    control_points: dict[str, tuple[float, float, float]]  # name -> (x, y, confidence)
    occluder_masks: dict[str, np.ndarray]
    anchor_info: dict


@dataclass(frozen=True)
class ShotGT:
    shot_id: str
    start_frame: int
    end_frame: int
    camera: str  # "static" | "pan"


@dataclass
class Fixture:
    fixture_id: str
    name: str
    frames: list[FrameGT]
    shots: list[ShotGT]
    fps: float = FPS
    meta: dict = field(default_factory=dict)

    @property
    def dir_name(self) -> str:
        return f"{self.fixture_id}_{self.name}"

    @property
    def cut_frames(self) -> list[int]:
        return [s.start_frame for s in self.shots[1:]]


@dataclass
class Motion:
    x: float  # world x of the pelvis
    floor_y: int
    pose: Pose


@dataclass
class Actor:
    style: FigureStyle
    motion: Callable[[int], Motion]


def walk_motion(x0: float, speed: float, floor_y: int = FLOOR_Y) -> Callable[[int], Motion]:
    period = STRIDE / abs(speed)

    def motion(t: int) -> Motion:
        return Motion(x0 + speed * t, floor_y, walk_cycle(t, period=period))

    return motion


def pillar_layer(x0: int, x1: int) -> Layer2D:
    """A tall stone pillar that spans the whole frame height (an occluder)."""
    cv = SSCanvas(H, W)
    stone, edge, dark = (186, 178, 166), (52, 46, 54), (150, 142, 132)
    cv.rect(x0, -4, x1, 346, edge)
    cv.rect(x0 + 2, -4, x1 - 2, 344, stone)
    for gx in range(x0 + 25, x1 - 10, 25):  # vertical grooves
        cv.rect(gx, 0, gx + 3, 330, dark)
    cv.rect(x0 - 8, 22, x1 + 8, 44, edge)  # capital
    cv.rect(x0 - 6, 24, x1 + 6, 42, stone)
    cv.rect(x0 - 8, 326, x1 + 8, 346, edge)  # base
    cv.rect(x0 - 6, 328, x1 + 6, 344, stone)
    return cv.resolve()


def _bottom_band_anchor(mask: np.ndarray) -> tuple[float, int]:
    """ARCHITECTURE section 6 raw anchor: mean x of the bottom 3% of the bbox, and max y."""
    rows = np.flatnonzero(mask.any(axis=1))
    y0, y1 = int(rows[0]), int(rows[-1])
    band = max(1, int(round(0.03 * (y1 - y0 + 1))))
    xs = np.nonzero(mask[y1 - band + 1 : y1 + 1])[1]
    return float(xs.mean()), y1


def render_scene(
    *,
    plate: np.ndarray,
    n: int,
    primary: Actor,
    cam_x: Callable[[int], int] = lambda t: 0,
    others: dict[str, Actor] | None = None,
    occluders: dict[str, Layer2D] | None = None,
    shadow: dict | None = None,
    hide_character: bool = False,
) -> list[FrameGT]:
    """Render `n` frames. `others` and `occluders` are drawn in front of the primary character."""
    others = others or {}
    occluders = occluders or {}
    if occluders and any(cam_x(t) != 0 for t in range(n)):
        raise ValueError("static occluders need a static camera")
    fig = Figure(primary.style)
    other_figs = {k: Figure(a.style) for k, a in others.items()}
    frames: list[FrameGT] = []
    for t in range(n):
        cam = cam_x(t)
        bg = plate[:, cam : cam + W].astype(np.float32)
        mo = primary.motion(t)
        r = fig.render(mo.pose, mo.x - cam, mo.floor_y, (H, W))

        after: list[tuple[str, Layer2D]] = []
        for k, a in others.items():
            mk = a.motion(t)
            after.append((k, other_figs[k].render(mk.pose, mk.x - cam, mk.floor_y, (H, W)).layer))
        after += list(occluders.items())
        after_layers = [layer for _, layer in after]

        occ_masks: dict[str, np.ndarray] = {}
        for i, (k, layer) in enumerate(after):
            covered = np.zeros((H, W), bool)
            for _, later in after[i + 1 :]:
                covered |= later.mask > 0
            occ_masks[k] = np.where((layer.mask > 0) & ~covered, 255, 0).astype(np.uint8)
        after_hard = np.zeros((H, W), bool)
        for layer in after_layers:
            after_hard |= layer.mask > 0

        background = compose(bg, after_layers)
        s = np.zeros((H, W), np.float32)
        if shadow is not None and not hide_character:
            s = shadow_alpha(
                (H, W),
                r.pelvis[0] + shadow["dx"],
                mo.floor_y - 1.0,
                shadow["rx"],
                shadow["ry"],
                shadow["sigma"],
            )
        if hide_character:
            rgb = background
            char_hard = np.zeros((H, W), bool)
        else:
            lit = bg * (1.0 - s * shadow["dark"])[..., None] if shadow is not None else bg
            rgb = compose(lit, [r.layer, *after_layers])
            char_hard = (r.layer.mask > 0) & ~after_hard
        char_mask = np.where(char_hard, 255, 0).astype(np.uint8)
        shadow_hard = (s >= 0.5) & ~(r.layer.mask > 0) & ~after_hard
        shadow_mask = np.where(shadow_hard, 255, 0).astype(np.uint8)

        grounded = mo.pose.lift <= 1e-6
        rows = np.flatnonzero(char_mask.any(axis=1))
        contact_visible = bool(grounded and len(rows) and int(rows[-1]) == mo.floor_y)
        if contact_visible:
            ax, _ = _bottom_band_anchor(char_mask)
        else:
            ax = float(r.pelvis[0])
        cps: dict[str, tuple[float, float, float]] = {}
        for name in CONTROL_POINT_NAMES:
            px, py = r.control_points[name]
            xi, yi = int(round(px)), int(round(py))
            inside = 0 <= xi < W and 0 <= yi < H and char_mask[yi, xi] > 0
            cps[name] = (round(px, 2), round(py, 2), 1.0 if inside else 0.0)

        frames.append(
            FrameGT(
                rgb=to_u8(rgb),
                char_mask=char_mask,
                shadow_mask=shadow_mask,
                background_rgb=to_u8(background),
                anchor_xy=(round(ax, 2), float(mo.floor_y)),
                control_points=cps,
                occluder_masks=occ_masks,
                anchor_info={
                    "x": round(ax, 2),
                    "y": float(mo.floor_y),
                    "grounded": bool(grounded),
                    "contact_visible": contact_visible,
                    "lift_px": round(float(mo.pose.lift), 2),
                },
            )
        )
    return frames


def _single_shot(
    fid: str, name: str, frames: list[FrameGT], camera: str, **meta: object
) -> Fixture:
    shots = [ShotGT("s001", 0, len(frames) - 1, camera)]
    return Fixture(fid, name, frames, shots, meta={"camera": camera, **meta})


def _seeds(seed: int, index: int) -> tuple[int, int]:
    """(background seed, palette index) for fixture number `index`."""
    return seed * 1000 + index, seed + index - 1


# ---- the ten fixtures ---------------------------------------------------------------------------
def _walk_static(seed: int, n: int, index: int, palette: int | None, hide: bool) -> list[FrameGT]:
    bg_seed, pal = _seeds(seed, index)
    plate = make_background(W, H, bg_seed, palette=pal if palette is None else palette)
    actor = Actor(style_from_palette(seed), walk_motion(70, 6.5))
    return render_scene(plate=plate, n=n, primary=actor, hide_character=hide)


def _walk_pan(seed: int, n: int, index: int, palette: int | None, hide: bool) -> list[FrameGT]:
    bg_seed, pal = _seeds(seed, index)
    cam_speed = 5
    plate = make_background(
        W + cam_speed * n + 20,
        H,
        bg_seed,
        palette=pal if palette is None else palette,
        ground="tiles",
    )
    # the figure drifts 1.5 px/frame on screen while the camera moves 5 px/frame
    actor = Actor(style_from_palette(seed), walk_motion(150, cam_speed + 1.5))
    return render_scene(
        plate=plate,
        n=n,
        primary=actor,
        cam_x=lambda t: cam_speed * t,
        hide_character=hide,
    )


def f01_walk_static(seed: int = 0, *, hide_character: bool = False) -> Fixture:
    frames = _walk_static(seed, 72, 1, None, hide_character)
    return _single_shot("F01", "walk_static", frames, "static", speed_px_per_frame=6.5)


def f02_walk_pan(seed: int = 0, *, hide_character: bool = False) -> Fixture:
    frames = _walk_pan(seed, 72, 2, None, hide_character)
    return _single_shot("F02", "walk_pan", frames, "pan", camera_px_per_frame=5)


def f03_occluded(seed: int = 0, *, hide_character: bool = False) -> Fixture:
    bg_seed, pal = _seeds(seed, 3)
    plate = make_background(W, H, bg_seed, palette=pal, table_x=430)
    actor = Actor(style_from_palette(seed), walk_motion(70, 4.6))
    frames = render_scene(
        plate=plate,
        n=96,
        primary=actor,
        occluders={"o1": pillar_layer(225, 375)},
        hide_character=hide_character,
    )
    return _single_shot("F03", "occluded", frames, "static", pillar_x=[225, 375], table_x=430)


def f04_shadow(seed: int = 0, *, hide_character: bool = False) -> Fixture:
    bg_seed, pal = _seeds(seed, 4)
    plate = make_background(W, H, bg_seed, palette=pal, ground="planks")
    actor = Actor(style_from_palette(seed), walk_motion(70, 6.5))
    shadow = {"dx": 8.0, "rx": 46.0, "ry": 10.0, "sigma": 3.0, "dark": 0.5}
    frames = render_scene(
        plate=plate, n=72, primary=actor, shadow=shadow, hide_character=hide_character
    )
    return _single_shot("F04", "shadow", frames, "static", shadow=shadow)


def f05_jump(seed: int = 0, *, hide_character: bool = False) -> Fixture:
    bg_seed, pal = _seeds(seed, 5)
    plate = make_background(W, H, bg_seed, palette=pal)
    speed, takeoff, airborne, peak = 6.0, 24, 20, 70.0
    period = STRIDE / speed

    def motion(t: int) -> Motion:
        x = 70 + speed * t
        if takeoff <= t < takeoff + airborne:
            return Motion(x, FLOOR_Y, jump((t - takeoff + 1) / (airborne + 1), height=peak))
        return Motion(x, FLOOR_Y, walk_cycle(t, period=period))

    frames = render_scene(
        plate=plate,
        n=72,
        primary=Actor(style_from_palette(seed), motion),
        hide_character=hide_character,
    )
    return _single_shot(
        "F05",
        "jump",
        frames,
        "static",
        takeoff_frame=takeoff,
        airborne_frames=airborne,
        peak_px=peak,
    )


def f06_thin_limbs(seed: int = 0, *, hide_character: bool = False) -> Fixture:
    bg_seed, pal = _seeds(seed, 6)
    plate = make_background(W, H, bg_seed, palette=pal, reed_color=(74, 84, 136))
    actor = Actor(thin_limb_style(), walk_motion(70, 6.5))
    frames = render_scene(plate=plate, n=72, primary=actor, hide_character=hide_character)
    return _single_shot("F06", "thin_limbs", frames, "static", limb_px=3, outline_px=1)


def f07_cut_off(seed: int = 0, *, hide_character: bool = False) -> Fixture:
    bg_seed, pal = _seeds(seed, 7)
    floor_y = 402  # well below the frame bottom (H - 1 = 359), so both feet are always off-screen
    plate = make_background(W, H, bg_seed, palette=pal)
    actor = Actor(style_from_palette(seed), walk_motion(70, 6.5, floor_y))
    frames = render_scene(plate=plate, n=72, primary=actor, hide_character=hide_character)
    return _single_shot("F07", "cut_off", frames, "static", floor_y=floor_y)


def f08_two_shots(seed: int = 0, *, hide_character: bool = False) -> Fixture:
    n1 = n2 = 48
    a = _walk_static(seed, n1, 8, 0, hide_character)
    b = _walk_pan(seed, n2, 18, 1, hide_character)
    shots = [ShotGT("s001", 0, n1 - 1, "static"), ShotGT("s002", n1, n1 + n2 - 1, "pan")]
    return Fixture("F08", "two_shots", a + b, shots, meta={"cut_frames": [n1]})


def f09_two_figures(seed: int = 0, *, hide_character: bool = False) -> Fixture:
    bg_seed, pal = _seeds(seed, 9)
    plate = make_background(W, H, bg_seed, palette=pal)
    a = Actor(style_from_palette(seed), walk_motion(60, 6.4, 310))
    b = Actor(style_from_palette(seed + 2, facing=-1.0), walk_motion(590, -7.0, 332))
    frames = render_scene(
        plate=plate, n=72, primary=a, others={"o1": b}, hide_character=hide_character
    )
    return _single_shot(
        "F09", "two_figures", frames, "static", second_figure_occluder_id="o1", second_in_front=True
    )


def f10_proportions(seed: int = 0, *, hide_character: bool = False) -> Fixture:
    """F01's scene (same seed, same pixels) shipped with `user_placed` control-point seeds."""
    base = f01_walk_static(seed, hide_character=hide_character)
    return Fixture(
        "F10", "proportions", base.frames, base.shots, meta={**base.meta, "same_scene_as": "F01"}
    )


FIXTURES: dict[str, Callable[..., Fixture]] = {
    "F01": f01_walk_static,
    "F02": f02_walk_pan,
    "F03": f03_occluded,
    "F04": f04_shadow,
    "F05": f05_jump,
    "F06": f06_thin_limbs,
    "F07": f07_cut_off,
    "F08": f08_two_shots,
    "F09": f09_two_figures,
    "F10": f10_proportions,
}
FIXTURE_NAMES = {
    "F01": "walk_static",
    "F02": "walk_pan",
    "F03": "occluded",
    "F04": "shadow",
    "F05": "jump",
    "F06": "thin_limbs",
    "F07": "cut_off",
    "F08": "two_shots",
    "F09": "two_figures",
    "F10": "proportions",
}


def build(fixture_id: str, seed: int = 0, *, hide_character: bool = False) -> Fixture:
    return FIXTURES[fixture_id](seed, hide_character=hide_character)
