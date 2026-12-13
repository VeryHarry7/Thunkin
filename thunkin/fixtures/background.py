"""Procedurally "painted" backgrounds, deterministic from a seed.

A background is a wide RGB plate (height x plate_width x 3, uint8). A panning camera is a
horizontal crop of the plate at an integer offset, so the true background of every frame is exact.
The plate has a gradient sky, hills, props (buildings, trees, optionally a table), and a textured
ground with per-pixel grain, so inpainting it is not trivial.
"""

import cv2
import numpy as np

Color = tuple[int, int, int]

# Muted palettes (saturation kept low so the figure stands out).
PALETTES = [
    dict(
        sky_top=(150, 188, 222),
        sky_hz=(214, 228, 238),
        hill=(128, 156, 138),
        ground=(122, 146, 98),
        ground2=(104, 128, 84),
        walls=[(196, 178, 150), (170, 160, 150), (186, 164, 140)],
        roofs=[(134, 104, 92), (112, 108, 118)],
        leaves=[(92, 124, 84), (108, 134, 92)],
    ),
    dict(
        sky_top=(52, 60, 96),
        sky_hz=(188, 150, 130),
        hill=(76, 80, 104),
        ground=(98, 92, 86),
        ground2=(80, 76, 74),
        walls=[(128, 120, 130), (110, 104, 118), (140, 126, 120)],
        roofs=[(70, 66, 84), (84, 74, 80)],
        leaves=[(60, 80, 78), (72, 92, 84)],
    ),
    dict(
        sky_top=(190, 200, 170),
        sky_hz=(236, 232, 206),
        hill=(168, 170, 140),
        ground=(176, 150, 112),
        ground2=(156, 130, 96),
        walls=[(208, 196, 170), (190, 176, 150), (200, 180, 160)],
        roofs=[(150, 110, 90), (130, 120, 100)],
        leaves=[(124, 140, 90), (140, 150, 100)],
    ),
    dict(
        sky_top=(176, 160, 196),
        sky_hz=(236, 206, 196),
        hill=(150, 134, 160),
        ground=(120, 128, 120),
        ground2=(100, 108, 104),
        walls=[(206, 190, 196), (186, 176, 190), (196, 184, 176)],
        roofs=[(120, 98, 112), (104, 100, 120)],
        leaves=[(100, 124, 110), (116, 134, 116)],
    ),
]


def _jitter(rng: np.random.Generator, color: Color, amount: int = 10) -> Color:
    c = np.clip(np.array(color) + rng.integers(-amount, amount + 1, 3), 0, 255)
    return int(c[0]), int(c[1]), int(c[2])


def _blotches(rng: np.random.Generator, h: int, w: int, sigma: float, gain: float) -> np.ndarray:
    n = rng.standard_normal((h, w)).astype(np.float32)
    n = cv2.GaussianBlur(n, (0, 0), sigma)
    return n / (n.std() + 1e-6) * gain


def make_background(
    width: int,
    height: int,
    seed: int,
    *,
    palette: int = 0,
    ground: str = "grass",
    horizon: int = 190,
    table_x: int | None = None,
    reed_color: Color | None = None,
) -> np.ndarray:
    """Render a painted plate.

    `ground` is "grass", "planks" or "tiles". `table_x` adds a table prop at that plate x.
    `reed_color` adds many thin vertical strokes of colours close to it over the whole scene
    (used by the thin-limb fixture so that limbs have similar-coloured detail behind them).
    """
    rng = np.random.default_rng(seed)
    pal = PALETTES[palette % len(PALETTES)]
    img = np.zeros((height, width, 3), np.float32)

    # sky gradient with a few soft clouds
    t = np.clip(np.arange(height, dtype=np.float32) / horizon, 0, 1)[:, None, None]
    img[:] = (
        np.array(pal["sky_top"], np.float32) * (1 - t) + np.array(pal["sky_hz"], np.float32) * t
    )
    clouds = np.zeros((height, width), np.float32)
    for _ in range(max(2, width // 260)):
        cx, cy = int(rng.integers(0, width)), int(rng.integers(20, max(21, horizon - 70)))
        for _k in range(4):
            cv2.ellipse(
                clouds,
                (cx + int(rng.integers(-40, 41)), cy + int(rng.integers(-8, 9))),
                (int(rng.integers(30, 60)), int(rng.integers(8, 16))),
                0,
                0,
                360,
                1.0,
                -1,
            )
    clouds = cv2.GaussianBlur(clouds, (0, 0), 6)[..., None] * 0.55
    img = img * (1 - clouds) + clouds * 250

    # two hill layers
    xs = np.arange(width, dtype=np.float32)
    for depth, shade in ((0, 0.0), (1, -14.0)):
        phase = rng.uniform(0, 6.28, 3)
        prof = (
            horizon
            - 40
            + depth * 14
            + 14 * np.sin(xs / (90 + 30 * depth) + phase[0])
            + 8 * np.sin(xs / 37 + phase[1])
            + 4 * np.sin(xs / 13 + phase[2])
        )
        rows = np.arange(height, dtype=np.float32)[:, None]
        hill = (rows >= prof[None, :]) & (rows < horizon + 2)
        col = np.array(pal["hill"], np.float32) + shade
        img[hill] = col

    # ground
    g0, g1 = np.array(pal["ground"], np.float32), np.array(pal["ground2"], np.float32)
    rows = np.arange(horizon, height, dtype=np.float32)
    gt = ((rows - horizon) / max(1, height - horizon))[:, None, None]
    gnd = g0 * (1 - gt) + g1 * gt
    gnd = np.broadcast_to(gnd, (height - horizon, width, 3)).copy()
    gnd += _blotches(rng, height - horizon, width, 14.0, 7.0)[..., None]
    if ground == "planks":
        y = float(horizon)
        k = 0
        spacing = 10.0
        while y < height:
            y1 = min(height, y + spacing)
            band = slice(int(y) - horizon, int(y1) - horizon)
            gnd[band] += (10.0 if k % 2 == 0 else -10.0) * (0.6 + 0.4 * rng.random())
            gnd[max(0, int(y) - horizon)] -= 26.0  # seam
            x = float(rng.integers(0, 60))
            while x < width:
                gnd[band, int(x) : int(x) + 2] -= 20.0  # vertical joint
                x += float(rng.integers(50, 140))
            y = y1
            spacing *= 1.12
            k += 1
    elif ground == "tiles":
        for yy in range(0, height - horizon, 18):
            gnd[yy] -= 18.0
        for xx in range(0, width, 36):
            gnd[:, xx : xx + 1] -= 14.0
        checker = (
            (np.arange(width)[None, :] // 36 + np.arange(height - horizon)[:, None] // 18) % 2
        ).astype(np.float32)
        gnd += (checker * 12.0 - 6.0)[..., None]
    else:  # grass ticks
        gh = height - horizon
        for _ in range(width * gh // 28):
            x, yy = int(rng.integers(0, width)), int(rng.integers(0, gh))
            ln = int(rng.integers(2, 6))
            gnd[yy : yy + ln, x] += float(rng.choice([-18.0, 16.0]))
    img[horizon:] = gnd

    # props on the horizon line
    u8 = np.clip(img, 0, 255).astype(np.uint8)
    base_y = horizon + 3
    x = int(rng.integers(0, 40))
    while x < width:
        kind = rng.choice(["house", "tree", "bush", "gap"], p=[0.3, 0.3, 0.2, 0.2])
        if kind == "house":
            bw, bh = int(rng.integers(50, 100)), int(rng.integers(40, 90))
            wall = _jitter(rng, pal["walls"][int(rng.integers(len(pal["walls"])))])
            roof = _jitter(rng, pal["roofs"][int(rng.integers(len(pal["roofs"])))])
            cv2.rectangle(u8, (x, base_y - bh), (x + bw, base_y), wall, -1)
            cv2.fillConvexPoly(
                u8,
                np.array(
                    [
                        (x - 6, base_y - bh),
                        (x + bw + 6, base_y - bh),
                        (x + bw // 2, base_y - bh - 26),
                    ],
                    np.int32,
                ),
                roof,
            )
            for wx in range(x + 10, x + bw - 14, 22):
                for wy in range(base_y - bh + 10, base_y - 18, 24):
                    cv2.rectangle(
                        u8, (wx, wy), (wx + 11, wy + 13), _jitter(rng, (92, 108, 128), 12), -1
                    )
            x += bw + int(rng.integers(10, 50))
        elif kind == "tree":
            th = int(rng.integers(50, 100))
            cv2.rectangle(
                u8, (x + 8, base_y - th // 2), (x + 14, base_y), _jitter(rng, (96, 76, 60)), -1
            )
            leaf = _jitter(rng, pal["leaves"][int(rng.integers(len(pal["leaves"])))])
            cv2.ellipse(
                u8,
                (x + 11, base_y - th // 2 - 14),
                (int(rng.integers(22, 34)), th // 2),
                0,
                0,
                360,
                leaf,
                -1,
                cv2.LINE_AA,
            )
            x += int(rng.integers(40, 80))
        elif kind == "bush":
            leaf = _jitter(rng, pal["leaves"][int(rng.integers(len(pal["leaves"])))])
            cv2.ellipse(
                u8,
                (x + 20, base_y - 6),
                (int(rng.integers(18, 30)), int(rng.integers(9, 15))),
                0,
                0,
                360,
                leaf,
                -1,
                cv2.LINE_AA,
            )
            x += int(rng.integers(40, 70))
        else:
            x += int(rng.integers(30, 90))

    if table_x is not None:
        top_y = horizon + 62
        wood, dark = (150, 112, 78), (104, 76, 52)
        cv2.rectangle(u8, (table_x, top_y), (table_x + 120, top_y + 12), wood, -1)
        cv2.rectangle(u8, (table_x, top_y + 12), (table_x + 120, top_y + 16), dark, -1)
        for lx in (table_x + 6, table_x + 106):
            cv2.rectangle(u8, (lx, top_y + 16), (lx + 8, top_y + 58), dark, -1)
        cv2.ellipse(
            u8, (table_x + 40, top_y - 2), (16, 5), 0, 0, 360, (200, 196, 188), -1, cv2.LINE_AA
        )
        cv2.rectangle(u8, (table_x + 76, top_y - 22), (table_x + 90, top_y), (132, 150, 160), -1)

    img = u8.astype(np.float32)

    if reed_color is not None:
        base = np.array(reed_color, np.float32)
        r = np.ascontiguousarray(img)
        for _ in range(width // 5):
            rx = int(rng.integers(0, width))
            rw = int(rng.integers(2, 5))
            y_top = int(rng.integers(horizon - 40, horizon + 70))
            y_bot = int(rng.integers(height - 60, height))
            col = np.clip(base + rng.integers(-16, 17, 3), 0, 255)
            cv2.line(
                r,
                (rx, y_top),
                (rx + int(rng.integers(-4, 5)), y_bot),
                tuple(float(c) for c in col),
                rw,
            )
        img = r

    img += rng.normal(0.0, 2.5, img.shape).astype(np.float32)  # fine grain everywhere
    return np.clip(np.rint(img), 0, 255).astype(np.uint8)
