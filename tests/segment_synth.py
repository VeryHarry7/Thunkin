"""Synthetic clips with exact ground truth for the segment stage tests.

WP-03 builds these itself because the shared fixture set (WP-01) is developed in parallel. They
follow the fixture recipe in docs/EVALUATION.md: a flat-shaded, outlined cartoon figure (circle
head, rectangle torso, capsule limbs, 2 px dark outline) on a painted-looking background, 640x360.

Clips (all deterministic given the seed):
  baseline     figure walks left to right with a soft drop shadow
  occluded     figure walks behind a pillar, fully hidden for >= 8 frames
  two_figures  a second, differently coloured figure crosses in front of the first
  thin_limbs   3 px limbs on a busy background

Rendering is done at 2x and area-downsampled, so edges are anti-aliased like real animation;
the ground-truth mask is the 2x coverage downsampled and thresholded at 50%.
"""

from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from thunkin.io import ffmpeg
from thunkin.io.project import Project
from thunkin.types import ShotSpan

W, H, FPS = 640, 360, 24.0
SS = 2  # supersampling factor
GROUND = 300  # feet y
OUTLINE = (28, 24, 32)


@dataclass(frozen=True)
class Palette:
    skin: tuple[int, int, int]
    shirt: tuple[int, int, int]
    pants: tuple[int, int, int]


PAL_A = Palette(skin=(236, 196, 150), shirt=(210, 58, 52), pants=(52, 80, 170))
PAL_B = Palette(skin=(150, 100, 70), shirt=(70, 170, 80), pants=(150, 70, 160))


@dataclass
class Figure:
    x: float  # hip centre x
    phase: float
    pal: Palette
    thin: bool = False

    def parts(self) -> list[tuple[str, tuple, tuple[int, int, int], float]]:
        """Drawing list (back to front): (shape, geometry, colour, width)."""
        hip_y = GROUND - 40
        top = hip_y - 44
        s = np.sin(self.phase)
        leg_w, arm_w = (3, 3) if self.thin else (10, 8)

        def limb(x0: float, y0: float, length: float, ang: float) -> tuple:
            return ((x0, y0), (x0 + length * np.sin(ang), y0 + length * np.cos(ang)))

        back_leg = limb(self.x + 3, hip_y, 40 - leg_w / 2, -0.45 * s)
        front_leg = limb(self.x - 3, hip_y, 40 - leg_w / 2, 0.45 * s)
        back_arm = limb(self.x + 2, top + 6, 34, 0.5 * s)
        front_arm = limb(self.x - 2, top + 6, 34, -0.5 * s)
        torso = ((self.x - 13, top), (self.x + 13, hip_y + 4))
        head = ((self.x, top - 12), 13)
        p = self.pal
        return [
            ("capsule", back_arm, p.skin, arm_w),
            ("capsule", back_leg, p.pants, leg_w),
            ("rect", torso, p.shirt, 0),
            ("capsule", front_leg, p.pants, leg_w),
            ("circle", head, p.skin, 0),
            ("capsule", front_arm, p.skin, arm_w),
        ]

    def torso_centre(self) -> tuple[int, int]:
        hip_y = GROUND - 40
        return int(round(self.x)), int(round(hip_y - 20))


def _pt(p: tuple[float, float]) -> tuple[int, int]:
    return int(round(p[0] * SS)), int(round(p[1] * SS))


def _draw(
    img: np.ndarray, shape: str, geom: tuple, color: tuple, width: float, grow: float
) -> None:
    """Draw one shape at 2x, enlarged by `grow` (1x px) on every side."""
    if shape == "capsule":
        t = max(1, int(round((width + 2 * grow) * SS)))
        cv2.line(img, _pt(geom[0]), _pt(geom[1]), color, t, cv2.LINE_8)
    elif shape == "rect":
        (x0, y0), (x1, y1) = geom
        cv2.rectangle(img, _pt((x0 - grow, y0 - grow)), _pt((x1 + grow, y1 + grow)), color, -1)
    elif shape == "circle":
        c, r = geom
        cv2.circle(img, _pt(c), int(round((r + grow) * SS)), color, -1, cv2.LINE_8)


def draw_figure(canvas: np.ndarray, cover: np.ndarray, fig: Figure) -> None:
    """Draw `fig` on the 2x canvas (outline then fill per part) and its coverage on `cover`."""
    for shape, geom, color, width in fig.parts():
        if fig.thin and shape == "capsule":
            _draw(canvas, shape, geom, OUTLINE, width, 0)
            _draw(cover, shape, geom, 255, width, 0)
            continue
        _draw(canvas, shape, geom, OUTLINE, width, 2)
        _draw(canvas, shape, geom, color, width, 0)
        _draw(cover, shape, geom, 255, width, 2)


def _smooth_noise(rng: np.random.Generator, h: int, w: int, sigma: float) -> np.ndarray:
    n = rng.standard_normal((h, w)).astype(np.float32)
    n = cv2.GaussianBlur(n, (0, 0), sigma)
    return n / (np.abs(n).max() + 1e-6)


def painted_background(rng: np.random.Generator, busy: bool = False) -> np.ndarray:
    """A painted-looking background at 2x: sky, hills, textured ground, some props."""
    h, w = H * SS, W * SS
    yy = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    sky = np.stack([150 + 60 * yy, 190 + 40 * yy, 235 + 0 * yy], -1) * np.ones((1, w, 1))
    img = sky.astype(np.float32)
    clouds = _smooth_noise(rng, h, w, 25)
    img += (clouds[..., None] * 25).clip(0, None)
    horizon = int(0.62 * h)
    hills = horizon - (40 + 30 * _smooth_noise(rng, 1, w, 40)[0]).astype(int) * SS // 2
    ground_tex = _smooth_noise(rng, h, w, 6) * 0.6 + _smooth_noise(rng, h, w, 2) * 0.4
    for x in range(w):
        img[hills[x] : horizon, x] = (96, 140, 88)
    img[hills.min() :] += 18 * _smooth_noise(rng, h - hills.min(), w, 5)[..., None]
    ground = np.array([166, 140, 96], np.float32) + 22 * ground_tex[horizon:, :, None]
    img[horizon:] = ground
    for y in range(horizon + 10, h, 26):  # painted floor strokes
        img[y : y + 3] *= 0.92
    rng2 = np.random.default_rng(int(rng.integers(1 << 31)))
    for _ in range(10):  # bushes along the horizon
        cx, cy = int(rng2.uniform(0, w)), int(horizon - rng2.uniform(0, 20))
        r = int(rng2.uniform(14, 30) * SS)
        col = tuple(float(v) for v in rng2.uniform([40, 100, 40], [90, 150, 80]))
        cv2.circle(img, (cx, cy), r, col, -1, cv2.LINE_AA)
    if busy:
        for _ in range(1800):  # dense confetti: small blobs of random colours, some dark
            cx, cy = int(rng2.uniform(0, w)), int(rng2.uniform(0, h))
            r = int(rng2.uniform(2, 7) * SS)
            col = tuple(float(v) for v in rng2.uniform(20, 255, 3))
            cv2.circle(img, (cx, cy), r, col, -1, cv2.LINE_AA)
        img += 20 * _smooth_noise(rng2, h, w, 1.5)[..., None]
    return np.clip(img, 0, 255).astype(np.uint8)


def _down(img: np.ndarray) -> np.ndarray:
    return cv2.resize(img, (W, H), interpolation=cv2.INTER_AREA)


def _down_mask(cover: np.ndarray) -> np.ndarray:
    m = cv2.resize(cover.astype(np.float32), (W, H), interpolation=cv2.INTER_AREA)
    return np.where(m >= 127.5, 255, 0).astype(np.uint8)


@dataclass
class Clip:
    name: str
    frames: list[np.ndarray]
    gt: dict[str, list[np.ndarray]]  # "character", "shadow", "occluders/o1", "other" -> masks
    prompts: dict = field(default_factory=dict)  # prompts.json content for the main figure
    extras: dict = field(default_factory=dict)  # clip-specific data (e.g. corrective prompts)


def render(name: str, seed: int = 0) -> Clip:
    """Render one of the named clips."""
    rng = np.random.default_rng(seed)
    busy = name == "thin_limbs"
    bg = painted_background(rng, busy=busy)
    n = 64 if name == "occluded" else 48
    speed = 4.5 if name == "occluded" else 6.0
    x0 = 100.0 if name == "occluded" else 120.0
    frames: list[np.ndarray] = []
    gt: dict[str, list[np.ndarray]] = {
        "character": [],
        "shadow": [],
        "occluders/o1": [],
        "other": [],
    }
    pillar = ((230, 120), (330, H + 5))
    figs_a: list[Figure] = []
    for t in range(n):
        canvas = bg.copy().astype(np.float32)
        fig = Figure(x=x0 + speed * t, phase=0.55 * t, pal=PAL_A, thin=busy)
        figs_a.append(fig)
        figs = [fig]
        if name == "two_figures":
            figs.append(Figure(x=500.0 - 6.0 * t, phase=0.55 * t + 1.3, pal=PAL_B))
        if name == "baseline":  # soft drop shadow under the feet, multiplied onto the ground
            alpha = np.zeros((H * SS, W * SS), np.float32)
            cv2.ellipse(alpha, _pt((fig.x + 6, GROUND)), (30 * SS, 6 * SS), 0, 0, 360, 1.0, -1)
            alpha = cv2.GaussianBlur(alpha, (0, 0), 4 * SS)
            alpha /= max(alpha.max(), 1e-6)
            canvas *= 1 - 0.55 * alpha[..., None]
            shadow_cover = (alpha >= 0.5).astype(np.uint8) * 255
        canvas = canvas.astype(np.uint8)
        covers = []
        for f in figs:
            cover = np.zeros((H * SS, W * SS), np.uint8)
            draw_figure(canvas, cover, f)
            covers.append(cover)
        cover_a = covers[0]
        for other in covers[1:]:  # later figures are in front of the main one
            cover_a = np.where(other > 0, 0, cover_a).astype(np.uint8)
        occ_cover = np.zeros_like(cover_a)
        if name == "occluded":
            (px0, py0), (px1, py1) = pillar
            cv2.rectangle(canvas, _pt((px0 - 2, py0 - 2)), _pt((px1 + 2, py1)), OUTLINE, -1)
            cv2.rectangle(canvas, _pt((px0, py0)), _pt((px1, py1)), (150, 150, 162), -1)
            for yy in range(py0 + 20, H, 40):  # stone courses
                cv2.line(canvas, _pt((px0, yy)), _pt((px1, yy)), (120, 120, 132), 2 * SS)
            cv2.rectangle(occ_cover, _pt((px0 - 2, py0 - 2)), _pt((px1 + 2, py1)), 255, -1)
            cover_a = np.where(occ_cover > 0, 0, cover_a).astype(np.uint8)
        frames.append(_down(canvas))
        gt["character"].append(_down_mask(cover_a))
        gt["occluders/o1"].append(_down_mask(occ_cover))
        gt["other"].append(_down_mask(covers[1]) if len(covers) > 1 else np.zeros((H, W), np.uint8))
        if name == "baseline":
            sh = np.where(cover_a > 0, 0, shadow_cover).astype(np.uint8)
            gt["shadow"].append(_down_mask(sh))
        else:
            gt["shadow"].append(np.zeros((H, W), np.uint8))

    prompt_frame = {"baseline": 12, "occluded": 5, "two_figures": 5, "thin_limbs": 12}[name]
    cx, cy = figs_a[prompt_frame].torso_centre()
    prompts: dict = {"character": [{"frame": prompt_frame, "x": cx, "y": cy, "label": 1}]}
    extras: dict = {}
    # Whole-figure prompt for part-ambiguous models (SAM 2): one click on the torso alone can
    # select only the arm or torso. Adds head and (thick legs only) upper-leg clicks.
    whole = [{"frame": prompt_frame, "x": cx, "y": GROUND - 96, "label": 1}]
    if not busy:
        whole.append({"frame": prompt_frame, "x": cx, "y": GROUND - 30, "label": 1})
    if name == "baseline":
        f = figs_a[prompt_frame]
        prompts["shadow"] = [{"frame": prompt_frame, "x": int(f.x + 30), "y": GROUND, "label": 1}]
    if name == "occluded":
        prompts["occluders"] = {"o1": [{"frame": 30, "x": 280, "y": 200, "label": 1}]}
    if name == "two_figures":
        # Corrective prompt while the figures overlap: a negative click on the second figure's
        # torso and a positive click on the main figure's head.
        t = 28
        fb = Figure(x=500.0 - 6.0 * t, phase=0.55 * t + 1.3, pal=PAL_B)
        bx, by = fb.torso_centre()
        ax, ay = int(round(figs_a[t].x)), GROUND - 40 - 44 - 12
        extras["corrective"] = [
            {"frame": t, "x": bx, "y": by, "label": 0},
            {"frame": t, "x": ax, "y": ay, "label": 1},
        ]
        prompts["character"].append({"frame": prompt_frame, "x": 500 - 30, "y": cy, "label": 0})
    extras["whole_prompts"] = {**prompts, "character": prompts["character"] + whole}
    return Clip(name, frames, gt, prompts, extras)


def to_project(clip: Clip, root: Path, *, encode: bool = True) -> Project:
    """Write the clip as a project with one shot `s001` and character `c1` (prompts included).

    With `encode`, frames go through the real ingest path (H.264 encode, then `Project.create`),
    so the segmenter sees compression artifacts like on real input.
    """
    root = Path(root)
    src = root / "src_frames"
    src.mkdir(parents=True, exist_ok=True)
    for i, f in enumerate(clip.frames):
        Image.fromarray(f).save(src / f"{i:06d}.png")
    video = root / f"{clip.name}.mp4"
    ffmpeg.encode(src, video, FPS)
    project = Project.create(video, root / "project")
    if not encode:  # overwrite decoded frames with the lossless originals
        for i, f in enumerate(clip.frames):
            Image.fromarray(f).save(project.frame_path(i))
    project.add_shot(ShotSpan("s001", 0, len(clip.frames) - 1), characters=["c1"])
    project.write_doc("prompts", project.prompts_path("s001", "c1"), clip.prompts)
    return project


def gt_dict(masks: list[np.ndarray]) -> dict[int, np.ndarray]:
    return dict(enumerate(masks))
