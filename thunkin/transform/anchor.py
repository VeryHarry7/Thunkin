"""Scale anchors: where the character is pinned while it is scaled (ARCHITECTURE section 6).

Pure functions over the shot's mask dict ({global frame index: 0/255 mask}); no I/O.

Modes
- ``feet`` (default): per frame, x = mean x of the mask pixels in the bottom 3% of the mask's
  bbox height (at least one row), y = the lowest mask row. Smoothed over time (centered moving
  median of ``smoothing_frames``, ignoring frames without a mask, kept balanced at the shot edges
  and next to missing frames; see `moving_median`), linearly interpolated across
  gaps of at most ``MAX_GAP`` frames and held beyond. If the mask touches the bottom frame edge
  the feet are cut off by the framing: y is clamped to the bottom row and one warning per shot
  recommends ``anchor: point``.
- ``centroid``: mean x, mean y of the mask pixels, smoothed and gap-filled the same way.
- ``point``: the user's ``anchor_point`` [x, y] in source pixels, the same for every frame
  (a fixed point in the scene; no tracking in Phase 1, so it suits a locked-off camera). It uses
  the feet convention: y is the row the feet stand on (the lowest character row when standing
  there), so a GT or feet anchor can be passed unchanged.
- ``ground``: y is a fixed ground row, x follows the character. The row is ``anchor_point[1]``
  when given (``anchor_point[0]`` is ignored), otherwise the median feet row over the frames where
  the feet are visible (the mask does not touch the bottom frame edge) and on the ground (feet
  row within `ground_tolerance` of the 90th percentile of those rows). If the feet are cut off in
  every frame and no row is given, `compute_anchors` raises `UserInputError`: it does not guess.
  x per frame is the ``feet`` x (mean x of the bottom 3% of the mask's bbox: the feet when they
  are visible, the lowest visible band of the body when they are cut off), smoothed and
  gap-filled exactly like ``feet``. If the plate stage measured a vertical camera motion
  (``camera_dy``), the row is a fixed row *in the scene*: it is given in (or measured relative
  to) the shot's first frame and moves with the camera in the other frames. During a jump the
  anchor stays on the ground row, so the jump height scales with the factor.

Coordinates are pixel coordinates with pixel centres on integers (row y covers y-0.5..y+0.5).
`AnchorTrack.pivot` converts an anchor into the point the affine scale is centred on: for
``feet`` and ``point`` the pivot is the *bottom edge* of the anchor row (y + 0.5), so the lowest
mask row stays the lowest row at every factor; for ``centroid`` the pivot is the anchor itself.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from thunkin.errors import UserInputError
from thunkin.types import Mask

MODES = ("feet", "centroid", "point", "ground")
MAX_GAP = 12  # frames; longer gaps hold the last value
FEET_BAND = 0.03  # fraction of the bbox height used for the feet x
GROUND_PERCENTILE = 90.0  # feet rows near this percentile count as "on the ground"
GROUND_TOL_FRAC = 0.02  # tolerance: this fraction of the median mask bbox height ...
GROUND_TOL_MIN = 2.0  # ... and at least this many px

Point = tuple[float, float]


@dataclass
class AnchorTrack:
    """Smoothed anchors for every frame of a shot, plus what happened on the way."""

    mode: str
    anchors: dict[int, Point | None]  # None only if the shot has no usable anchor at all
    raw: dict[int, Point | None]
    clamped_frames: list[int] = field(default_factory=list)
    interpolated_frames: list[int] = field(default_factory=list)
    held_frames: list[int] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # ``ground`` only (kept out of the JSON for the other modes, so their files are unchanged)
    extra: dict = field(default_factory=dict)

    def pivot(self, frame: int) -> Point | None:
        """The centre of the scale for `frame` (see module docstring)."""
        a = self.anchors.get(frame)
        if a is None:
            return None
        return (a[0], a[1] + 0.5) if self.mode in ("feet", "point", "ground") else a

    def to_json(self) -> dict:
        def pt(p: Point | None) -> list[float] | None:
            return None if p is None else [round(p[0], 4), round(p[1], 4)]

        doc = {
            "mode": self.mode,
            # the smoothed anchors the scale was centred on, by global frame index
            "anchors": {str(t): pt(self.anchors[t]) for t in sorted(self.anchors)},
            "frames": {
                str(t): {"raw": pt(self.raw[t]), "smoothed": pt(self.anchors[t])}
                for t in sorted(self.anchors)
            },
            "clamped_frames": self.clamped_frames,
            "interpolated_frames": self.interpolated_frames,
            "held_frames": self.held_frames,
            "warnings": self.warnings,
        }
        doc.update(self.extra)
        return doc


def feet_anchor(mask: Mask) -> Point | None:
    """Raw feet anchor: (mean x of the bottom 3% of the bbox height, lowest row); None if empty."""
    rows = np.flatnonzero(mask.any(axis=1))
    if len(rows) == 0:
        return None
    y0, y1 = int(rows[0]), int(rows[-1])
    band = max(1, int(round(FEET_BAND * (y1 - y0 + 1))))
    xs = np.nonzero(mask[y1 - band + 1 : y1 + 1])[1]
    return float(xs.mean()), float(y1)


def centroid_anchor(mask: Mask) -> Point | None:
    """Mean (x, y) of the mask pixels; None if empty."""
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    return float(xs.mean()), float(ys.mean())


def moving_median(raw: dict[int, Point | None], window: int) -> dict[int, Point | None]:
    """Centered moving median of x and y (each separately) over `window` frames.

    Frames whose raw value is None are ignored inside every window and stay None in the result
    (they are filled by `fill_gaps`). The window is kept balanced: it uses the same number of
    valid frames before and after t (the nearest ones inside the window), so at the shot edges
    and next to missing frames it shrinks symmetrically instead of becoming one-sided. A
    one-sided median would drag a moving anchor (a walking character's x) towards its
    neighbours by up to half a window of motion. An even window acts like the next lower odd one.
    """
    if window < 1:
        raise UserInputError(f"smoothing_frames must be >= 1, got {window}")
    radius = (window - 1) // 2
    out: dict[int, Point | None] = {}
    for t in sorted(raw):
        here = raw[t]
        if here is None:
            out[t] = None
            continue
        left = [raw[s] for s in range(t - 1, t - radius - 1, -1) if raw.get(s) is not None]
        right = [raw[s] for s in range(t + 1, t + radius + 1) if raw.get(s) is not None]
        n = min(len(left), len(right))
        arr = np.asarray([here, *left[:n], *right[:n]], dtype=np.float64)
        out[t] = (float(np.median(arr[:, 0])), float(np.median(arr[:, 1])))
    return out


def fill_gaps(
    values: dict[int, Point | None], max_gap: int = MAX_GAP
) -> tuple[dict[int, Point | None], list[int], list[int]]:
    """Fill None frames: linear interpolation across interior gaps of <= `max_gap` frames,
    otherwise hold the last known value (or the first known value for a gap at the start).

    Returns (filled, interpolated_frames, held_frames). If no frame has a value, everything
    stays None.
    """
    frames = sorted(values)
    known = [t for t in frames if values[t] is not None]
    out = dict(values)
    interp: list[int] = []
    held: list[int] = []
    if not known:
        return out, interp, held
    i = 0
    while i < len(frames):
        t = frames[i]
        if values[t] is not None:
            i += 1
            continue
        j = i
        while j < len(frames) and values[frames[j]] is None:
            j += 1
        gap = frames[i:j]
        prev = values[frames[i - 1]] if i > 0 else None
        nxt = values[frames[j]] if j < len(frames) else None
        if prev is not None and nxt is not None and len(gap) <= max_gap:
            t0, t1 = frames[i - 1], frames[j]
            for g in gap:
                w = (g - t0) / (t1 - t0)
                out[g] = (prev[0] + w * (nxt[0] - prev[0]), prev[1] + w * (nxt[1] - prev[1]))
            interp.extend(gap)
        else:
            hold = prev if prev is not None else nxt
            for g in gap:
                out[g] = hold
            held.extend(gap)
        i = j
    return out, interp, held


def ground_tolerance(masks: dict[int, Mask]) -> float:
    """px tolerance for "on the ground": 2% of the median mask bbox height, at least 2 px."""
    heights = []
    for m in masks.values():
        rows = np.flatnonzero(m.any(axis=1))
        if len(rows):
            heights.append(int(rows[-1]) - int(rows[0]) + 1)
    med = float(np.median(heights)) if heights else 0.0
    return max(GROUND_TOL_MIN, GROUND_TOL_FRAC * med)


def ground_row(feet_rows: list[float], tol: float) -> tuple[float, int]:
    """Median of the feet rows within `tol` px of their 90th percentile (the frames where the
    character stands on the ground, not mid-jump); returns (row, number of frames used)."""
    ys = np.asarray(feet_rows, dtype=np.float64)
    if len(ys) == 0:
        raise UserInputError("ground_row: no visible feet rows")
    q = float(np.percentile(ys, GROUND_PERCENTILE))
    on = ys[np.abs(ys - q) <= tol]
    return float(np.median(on)), int(len(on))


def _ground_anchors(
    masks: dict[int, Mask],
    frames: list[int],
    *,
    smoothing_frames: int,
    anchor_point: list[float] | tuple[float, float] | None,
    h: int,
    label: str,
    camera_dy: dict[int, float] | None,
) -> AnchorTrack:
    """``ground`` mode (see the module docstring)."""
    dy = {t: float((camera_dy or {}).get(t, 0.0)) for t in frames}
    ref = dy[frames[0]]  # the given row is read in the shot's first frame
    raw = {t: feet_anchor(masks[t]) for t in frames}
    bottom = h - 1
    cut = [t for t in frames if raw[t] is not None and bool(masks[t][bottom].any())]
    cut_set = set(cut)
    visible = [t for t in frames if raw[t] is not None and t not in cut_set]
    tol = ground_tolerance(masks)
    given = anchor_point is not None
    if given:
        if len(anchor_point) != 2 or not math.isfinite(float(anchor_point[1])):
            raise UserInputError(
                f"anchor 'ground': anchor_point must be [x, ground row]; got {anchor_point}"
            )
        row_scene = float(anchor_point[1]) + ref
    elif all(v is None for v in raw.values()):
        row_scene = None
    elif not visible:
        raise UserInputError(
            f"{label}anchor 'ground': the character's feet are cut off by the bottom frame edge "
            f"in every frame ({len(cut)} of {len(frames)}), so the ground row cannot be "
            "measured. Give the row the feet stand on (it may be below the frame), e.g. "
            "--ground-y 402 with `thunkin transform run` or --anchor ground:402 with "
            "`thunkin run`."
        )
    else:
        row_scene, used = ground_row([raw[t][1] + dy[t] for t in visible], tol)  # type: ignore[index]

    smoothed = moving_median(raw, smoothing_frames)
    filled, interp, held = fill_gaps(smoothed)
    anchors: dict[int, Point | None] = {}
    for t in frames:
        a = filled[t]
        anchors[t] = None if a is None or row_scene is None else (a[0], row_scene - dy[t])
    track = AnchorTrack("ground", anchors, raw, interpolated_frames=interp, held_frames=held)
    if row_scene is None or all(v is None for v in raw.values()):
        track.warnings.append(f"{label}the character mask is empty in every frame")
        return track
    follows = any(abs(dy[t] - ref) >= 0.5 for t in frames)
    track.extra = {
        "ground_row": round(row_scene - ref, 4),
        "ground_row_source": "anchor_point" if given else "feet",
        "ground_row_follows_camera": follows,
        "cut_off_frames": cut,
    }
    if not given:
        track.extra["ground_row_frames"] = used
        if cut:
            track.warnings.append(
                f"{label}the feet are cut off by the bottom frame edge in {len(cut)} of "
                f"{len(frames)} frames; the ground row ({row_scene - ref:g}) was measured in the "
                f"{len(visible)} frames where they are visible"
            )
    elif visible:
        seen, _ = ground_row([raw[t][1] + dy[t] for t in visible], tol)  # type: ignore[index]
        if abs(seen - row_scene) > tol:
            track.warnings.append(
                f"{label}anchor 'ground': the given ground row is {row_scene - ref:g}, but the "
                f"visible feet stand on row {seen - ref:g}; the character will float or sink by "
                "the difference times (factor - 1)"
            )
    if held:
        track.warnings.append(
            f"{label}no mask for {len(held)} frames in gaps longer than {MAX_GAP} frames "
            "(or at the shot edges); the anchor x was held there"
        )
    return track


def compute_anchors(
    masks: dict[int, Mask],
    *,
    mode: str = "feet",
    smoothing_frames: int = 7,
    anchor_point: list[float] | tuple[float, float] | None = None,
    width: int | None = None,
    height: int | None = None,
    shot_id: str = "",
    camera_dy: dict[int, float] | None = None,
) -> AnchorTrack:
    """Anchors for every frame in `masks` according to ARCHITECTURE section 6.

    `camera_dy` (``ground`` only): per-frame vertical camera offset from the plate stage's camera
    analysis (`frame_t(x, y) == scene(x + dx, y + dy)`); None for a camera that does not move.
    """
    if mode not in MODES:
        raise UserInputError(f"unknown anchor mode '{mode}'; use one of {', '.join(MODES)}")
    frames = sorted(masks)
    if not frames:
        raise UserInputError("compute_anchors: no frames")
    h = height if height is not None else masks[frames[0]].shape[0]
    w = width if width is not None else masks[frames[0]].shape[1]
    label = f"shot {shot_id}: " if shot_id else ""

    if mode == "point":
        if anchor_point is None or len(anchor_point) != 2:
            raise UserInputError("anchor 'point' needs anchor_point [x, y] in source pixels")
        px, py = float(anchor_point[0]), float(anchor_point[1])
        if not (math.isfinite(px) and math.isfinite(py)):
            raise UserInputError(f"anchor_point must be finite, got {list(anchor_point)}")
        track = AnchorTrack(mode, {t: (px, py) for t in frames}, {t: (px, py) for t in frames})
        if not (0 <= px <= w - 1) or py < 0:
            # a ground row below the frame is fine (feet cut off); left/right/above is unusual
            track.warnings.append(
                f"{label}anchor_point ({px:g}, {py:g}) is left of, right of or above the "
                f"{w}x{h} frame; scaling about it also moves the character sideways or down"
            )
        return track

    if mode == "ground":
        return _ground_anchors(
            masks,
            frames,
            smoothing_frames=smoothing_frames,
            anchor_point=anchor_point,
            h=h,
            label=label,
            camera_dy=camera_dy,
        )

    fn = feet_anchor if mode == "feet" else centroid_anchor
    raw = {t: fn(masks[t]) for t in frames}
    smoothed = moving_median(raw, smoothing_frames)
    filled, interp, held = fill_gaps(smoothed)
    track = AnchorTrack(mode, filled, raw, interpolated_frames=interp, held_frames=held)

    if all(v is None for v in raw.values()):
        track.warnings.append(f"{label}the character mask is empty in every frame")
        return track

    if mode == "feet":
        bottom = h - 1
        cut = [t for t in frames if raw[t] is not None and bool(masks[t][bottom].any())]
        for t in frames:
            a = track.anchors[t]
            if a is None:
                continue
            if t in cut or a[1] > bottom:
                track.anchors[t] = (a[0], float(bottom))
        track.clamped_frames = cut
        if cut:
            track.warnings.append(
                f"{label}the character touches the bottom frame edge in {len(cut)} of "
                f"{len(frames)} frames (feet cut off by the framing); the feet anchor was "
                "clamped to the bottom row there. Use anchor 'point' with a point on the "
                "ground for a reliable result."
            )
    if held:
        track.warnings.append(
            f"{label}no mask for {len(held)} frames in gaps longer than {MAX_GAP} frames "
            "(or at the shot edges); the anchor was held there"
        )
    return track
