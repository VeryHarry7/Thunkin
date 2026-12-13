"""colorkey: a fixture-only CPU segmenter that needs no model weights.

It exists so CI and downstream packages can run the segment stage without a model. It assumes
the fixture art style (docs/EVALUATION.md section 2): flat-shaded parts, each bounded by a dark
outline, on a background whose colours differ from the character's. It is NOT meant for real
footage.

Outline pixels are found by luma alone (`_outline_map`: pixels at least half covered by a thin
dark line), which survives H.264 chroma subsampling and ignores wide dark areas like shadows.

Object mode (`target="object"`, the character), on each prompted frame:
  1. Flood-fill (fixed colour range) from each positive click, snapped onto the nearest flat
     fill pixel if it landed on an outline: the clicked part.
  2. Grow: absorb outline pixels geodesically attached to the mask, then any flat region just
     across the outline whose own border is mostly outline: the other parts. Regions under
     negative clicks, and their colours, are never absorbed.
  3. The colours of the absorbed parts form the character palette; the frame is re-keyed with it.
Occluder mode (`target="occluder"`) skips step 2 (one click per differently coloured part) and
keeps only 3 px of attached outline, so it cannot grow into a character touching it.
Propagation, frame to frame: palette-coloured pixels inside a window around the previous mask
(sized to fit the whole character around whatever part is visible), plus attached outline
pixels, small holes filled; while fully visible, only pieces within `continuity_px` of the
previous mask are kept. When the mask disappears (full occlusion) the window grows each frame
from the last seen mask until at least `acquire_px` pixels match again.

Shadow mode (`target="shadow"`): a temporal-median background is estimated from the shot
(static camera only); shadow pixels are darker than it by a chroma-preserving ratio, at least
`shadow_threshold` times the darkness under the click. Propagated by window overlap like objects.

Multiple prompted frames follow the merge rule in `propagation.py`. A prompted frame after the
first starts from the mask propagated to it from the previous prompted frame (palette-coloured
pixels only), minus the regions under its negative clicks, plus the regions under its positive
clicks; growth there admits no new colours, because corrective clicks are typically needed
exactly where another figure touches the character.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from thunkin import registry
from thunkin.errors import BackendUnavailable
from thunkin.segment.propagation import Run, plan
from thunkin.types import FrameSource, Mask, PointPrompt

log = logging.getLogger("thunkin.segment")

_K3 = np.ones((3, 3), np.uint8)
_K5 = np.ones((5, 5), np.uint8)
_K7 = np.ones((7, 7), np.uint8)


_LUMA = np.array([0.299, 0.587, 0.114], np.float32)


def _outline_map(img: np.ndarray, contrast: float, line_luma: float, width: int) -> np.ndarray:
    """Pixels at least half covered by a thin dark line.

    The local background luma is the closing of luma over a disk wider than the line; a pixel's
    line coverage is (closing - luma) / (closing - line_luma). Chroma-independent (H.264 chroma
    bleed into the outline does not matter), and wide dark regions such as shadows or dark
    fills give no response because the closing does not bridge them.
    """
    luma = img @ _LUMA
    closing = cv2.morphologyEx(luma, cv2.MORPH_CLOSE, _disk(width))
    bh = closing - luma
    return (bh >= contrast) & (bh >= 0.5 * (closing - line_luma))


def _local_range(img: np.ndarray) -> np.ndarray:
    """Luma 3x3 max - min: ~0 inside flat fills, large at edges and texture. Luma, because
    H.264 subsamples chroma and adds chroma noise to saturated fills."""
    luma = img @ _LUMA
    return cv2.dilate(luma, _K3) - cv2.erode(luma, _K3)


def _disk(r: int) -> np.ndarray:
    r = max(1, int(r))
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def _dilate(m: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    return cv2.dilate(m.astype(np.uint8), kernel) > 0


def _min_dist2(img: np.ndarray, colors: np.ndarray) -> np.ndarray:
    """Per-pixel squared RGB distance to the nearest colour in `colors` (K x 3)."""
    if len(colors) == 0:
        return np.full(img.shape[:2], np.inf, np.float32)
    best = None
    for c in colors:
        d = img - c.astype(np.float32)
        d2 = np.einsum("hwc,hwc->hw", d, d)
        best = d2 if best is None else np.minimum(best, d2)
    return best


def _geodesic(seed: np.ndarray, allowed: np.ndarray, steps: int) -> tuple[np.ndarray, int]:
    """Pixels of `allowed` reachable from `seed` in <= `steps` 8-connected moves through
    `allowed`. Returns (reached allowed pixels, number of steps that still added pixels)."""
    reached = seed.copy()
    allowed_u8 = allowed.astype(np.uint8)
    last_growth = 0
    n = np.count_nonzero(reached)
    for s in range(1, steps + 1):
        grown = (cv2.dilate(reached.astype(np.uint8), _K3) & allowed_u8).astype(bool) | reached
        n_new = np.count_nonzero(grown)
        if n_new == n:
            break
        reached, n = grown, n_new
        last_growth = s
    return reached & allowed, last_growth


def _fill_holes(m: np.ndarray, max_px: int) -> np.ndarray:
    inv = (~m).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(inv, connectivity=4)
    h, w = m.shape
    out = m.copy()
    for i in range(1, n):
        x, y, bw, bh, area = stats[i]
        if x > 0 and y > 0 and x + bw < w and y + bh < h and area < max_px:
            out |= labels == i
    return out


def _drop_small(m: np.ndarray, min_px: int) -> np.ndarray:
    n, labels, stats, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
    keep = np.zeros(n, bool)
    keep[1:] = stats[1:, cv2.CC_STAT_AREA] >= min_px
    return keep[labels]


@dataclass
class _Model:
    """What a prompted frame teaches the tracker."""

    palette: np.ndarray  # K x 3 float32
    neg_colors: np.ndarray  # J x 3 float32
    geo_len: int = 4  # how far (px, through outline pixels) outline may extend from fills
    extent: tuple[int, int] = (0, 0)  # (height, width) of the character's bbox when learned
    area: int = 0  # mask area when learned
    darkness: float = 0.0  # shadow mode: darkness under the click


@dataclass
class _State:
    mask: np.ndarray  # bool
    last_good: np.ndarray  # bool
    lost: int = 0


@registry.register("segment", "colorkey")
class ColorKeySegmenter:
    """Fixture-only CPU segmenter (see module docstring). All kwargs are tuning parameters."""

    name = "colorkey"
    version = "1"

    def __init__(
        self,
        *,
        device: str = "cpu",
        target: str = "object",
        color_tol: int = 28,
        palette_tol: float = 34.0,
        outline_contrast: float = 20.0,
        outline_luma: float = 35.0,
        outline_width: int = 3,
        search_px: int = 24,
        lost_growth_px: int = 12,
        min_part_px: int = 30,
        max_part_frac: float = 0.05,
        min_outline_frac: float = 0.5,
        max_geo_px: int = 60,
        acquire_px: int = 40,
        hole_px: int = 60,
        flat_tol: float = 10.0,
        snap_px: int = 6,
        partial_frac: float = 0.7,
        continuity_px: int = 10,
        shadow_threshold: float = 0.5,
    ) -> None:
        if device != "cpu":
            raise BackendUnavailable(f"colorkey runs on CPU only (got device='{device}')")
        if target not in ("object", "occluder", "shadow"):
            raise ValueError(f"target must be 'object', 'occluder' or 'shadow', got {target!r}")
        self.device = device
        self.target = target
        self.color_tol = color_tol
        self.palette_tol = palette_tol
        self.outline_contrast = outline_contrast
        self.outline_luma = outline_luma
        self.outline_width = outline_width
        self.search_px = search_px
        self.lost_growth_px = lost_growth_px
        self.min_part_px = min_part_px
        self.max_part_frac = max_part_frac
        self.min_outline_frac = min_outline_frac
        self.max_geo_px = max_geo_px
        self.acquire_px = acquire_px
        self.hole_px = hole_px
        self.flat_tol = flat_tol
        self.snap_px = snap_px
        self.partial_frac = partial_frac
        self.continuity_px = continuity_px
        self.shadow_threshold = shadow_threshold
        self._bg: np.ndarray | None = None

    def params(self) -> dict:
        return {
            k: getattr(self, k)
            for k in (
                "target",
                "color_tol",
                "palette_tol",
                "outline_contrast",
                "outline_luma",
                "outline_width",
                "search_px",
                "lost_growth_px",
                "min_part_px",
                "max_part_frac",
                "min_outline_frac",
                "max_geo_px",
                "acquire_px",
                "hole_px",
                "flat_tol",
                "snap_px",
                "partial_frac",
                "continuity_px",
                "shadow_threshold",
            )
        }

    # ---- Segmenter protocol ---------------------------------------------------------------

    def segment(self, frames: FrameSource, prompts: Sequence[PointPrompt]) -> dict[int, Mask]:
        """A 0/255 mask for every frame of `frames`, keyed by global frame index."""
        span = frames.frame_range()
        runs = plan(span, prompts)
        self._frames = frames
        self._cache: dict[int, np.ndarray] = {}
        if self.target == "shadow":
            self._bg = self._background(frames)
        out: dict[int, Mask] = {}
        prev_end: tuple[_Model, _State, int] | None = None
        for i, run in enumerate(runs):
            inherited = None
            if prev_end is not None:
                pmodel, pstate, pframe = prev_end
                inherited = (self._advance(pmodel, pstate, pframe, run.prompt_frame), pmodel)
            elif not any(p.label == 1 for p in run.prompts):
                j = next(k for k, r in enumerate(runs) if any(p.label == 1 for p in r.prompts))
                mask_j, model_j = self._learn(runs[j], None)
                st = _State(mask_j, mask_j.copy())
                at = runs[j].prompt_frame
                inherited = (self._advance(model_j, st, at, run.prompt_frame), model_j)
            seed, model = self._learn(run, inherited)
            out[run.prompt_frame] = seed
            st = _State(seed.copy(), seed.copy())
            for t in run.forward():
                st = self._step(model, st, t)
                out[t] = st.mask
            fwd_state = st
            st = _State(seed.copy(), seed.copy())
            for t in run.backward():
                st = self._step(model, st, t)
                out[t] = st.mask
            if i + 1 < len(runs):
                prev_end = (model, fwd_state, run.last)
        self._cache.clear()
        return {t: np.where(out[t], 255, 0).astype(np.uint8) for t in sorted(out)}

    # ---- helpers -------------------------------------------------------------------------

    def _img(self, t: int) -> np.ndarray:
        """Median-blurred frame as float32 (suppresses compression noise on flat fills)."""
        img = self._cache.get(t)
        if img is None:
            if len(self._cache) > 8:
                self._cache.clear()
            img = cv2.medianBlur(np.ascontiguousarray(self._frames.get(t)), 3).astype(np.float32)
            self._cache[t] = img
        return img

    def _advance(self, model: _Model, st: _State, at: int, to: int) -> np.ndarray:
        """Propagate state `st` (valid at frame `at`) to frame `to`; return the mask there."""
        step = 1 if to >= at else -1
        for t in range(at + step, to + step, step):
            st = self._step(model, st, t)
        return st.mask

    def _outline(self, img: np.ndarray) -> np.ndarray:
        return _outline_map(img, self.outline_contrast, self.outline_luma, self.outline_width)

    def _flood(self, img_u8: np.ndarray, x: int, y: int) -> np.ndarray:
        h, w = img_u8.shape[:2]
        ffmask = np.zeros((h + 2, w + 2), np.uint8)
        tol = (self.color_tol,) * 3
        flags = 4 | cv2.FLOODFILL_FIXED_RANGE | cv2.FLOODFILL_MASK_ONLY | (255 << 8)
        cv2.floodFill(img_u8, ffmask, (int(x), int(y)), 0, tol, tol, flags)
        return ffmask[1:-1, 1:-1] > 0

    def _step(self, model: _Model, st: _State, t: int) -> _State:
        img = self._img(t)
        ref = st.mask if st.mask.any() else st.last_good
        margin = self.search_px + st.lost * self.lost_growth_px
        if not ref.any():
            win = np.ones(img.shape[:2], bool)
        elif self.target == "shadow":
            win = _dilate(ref, _disk(margin))
        else:
            win = _extent_window(ref, model.extent, margin)
        if self.target == "shadow":
            cand = self._shadow_candidates(img, model) & win
            m = _drop_small(cand, self.min_part_px)
        else:
            d_pal = _min_dist2(img, model.palette)
            pal = d_pal < self.palette_tol**2
            if len(model.neg_colors):
                pal &= d_pal < _min_dist2(img, model.neg_colors)
            pal &= win
            pal = _drop_small(pal, 4)
            dark, _ = _geodesic(pal, self._outline(img) & win & ~pal, model.geo_len)
            m = _fill_holes(pal | dark, self.hole_px)
            if st.mask.any() and np.count_nonzero(st.mask) >= self.partial_frac * model.area:
                # Fully visible: only pieces touching the previous mask (dilated by the motion
                # allowance) continue it. The wide window is kept for partial visibility.
                m = _touching(m, _dilate(st.mask, _disk(self.continuity_px)))
        # Too little to be the character: empty. Re-acquiring after a loss needs more evidence.
        if np.count_nonzero(m) < (self.min_part_px if st.mask.any() else self.acquire_px):
            m = np.zeros_like(m)
        if m.any():
            return _State(m, m, 0)
        return _State(m, st.last_good, st.lost + 1)

    # ---- learning on a prompted frame -------------------------------------------------------

    def _learn(self, run: Run, inherited: tuple[np.ndarray, _Model] | None) -> tuple:
        if self.target == "shadow":
            return self._learn_shadow(run, inherited)
        return self._learn_object(run, inherited)

    def _learn_object(
        self, run: Run, inherited: tuple[np.ndarray, _Model] | None
    ) -> tuple[np.ndarray, _Model]:
        img = self._img(run.prompt_frame)
        img_u8 = np.clip(img, 0, 255).astype(np.uint8)
        h, w = img.shape[:2]
        max_part = int(self.max_part_frac * h * w)
        is_outline = self._outline(img)
        flat = _local_range(img) <= self.flat_tol
        fill = flat & ~is_outline
        neg = np.zeros((h, w), bool)
        neg_cols: list[np.ndarray] = []
        for p in run.prompts:
            if p.label == 0:
                r = self._flood(img_u8, *_snap(fill, p.x, p.y, self.snap_px))
                if np.count_nonzero(r) <= max_part:
                    neg |= r
                    neg_cols.append(img[r].mean(0))
        neg_arr = np.array(neg_cols, np.float32).reshape(-1, 3)
        mask = np.zeros((h, w), bool)
        palette: list[np.ndarray] = []
        for p in run.prompts:
            if p.label == 1:
                r = self._flood(img_u8, *_snap(fill, p.x, p.y, self.snap_px)) & ~neg
                mask |= r
                if r.any():
                    palette.append(img[r].mean(0))
        if inherited is not None:
            imask, imodel = inherited
            keep = imask & (_min_dist2(img, imodel.palette) < self.palette_tol**2) & ~neg
            if len(neg_arr):
                keep &= _min_dist2(img, imodel.palette) < _min_dist2(img, neg_arr)
            mask |= keep
            palette.extend(imodel.palette)
        if not mask.any():
            return mask, _Model(np.zeros((0, 3), np.float32), neg_arr)
        is_outline &= ~neg
        tried = neg.copy()
        # On a corrective frame the palette is already known: growth may only re-find parts in
        # known colours (plus those under this frame's positive clicks).
        known = np.array(palette, np.float32).reshape(-1, 3) if inherited is not None else None
        # Occluders: only the clicked regions' colours. Growing into outlined neighbours would
        # swallow the character wherever it touches the occluder.
        for _ in range(30 if self.target == "object" else 0):
            dark, _ = _geodesic(mask, is_outline & ~mask, self.max_geo_px)
            base = mask | dark
            cand = _dilate(base, _K7) & ~base & ~is_outline & ~tried & flat
            added = False
            for y, x in zip(*np.nonzero(cand), strict=True):
                if tried[y, x]:
                    continue
                r = self._flood(img_u8, x, y)
                tried |= r
                area = np.count_nonzero(r)
                if area < self.min_part_px or area > max_part or (r & neg).any():
                    continue
                color = img[r].mean(0)
                if float(color @ _LUMA) < 2 * self.outline_luma:
                    continue  # outline-and-fill mix, not a fill of its own
                if known is not None and _min_dist2(color[None, None], known)[0, 0] >= (
                    self.palette_tol**2
                ):
                    continue  # corrective frame: no new colours (other figures may touch)
                if len(neg_arr) and (_min_dist2(color[None, None], neg_arr)[0, 0]) < (
                    self.palette_tol**2
                ):
                    continue
                ring = _dilate(r, _K5) & ~r
                frac = np.count_nonzero(ring & is_outline) / max(1, np.count_nonzero(ring))
                log.debug(
                    "cand (%d,%d) area %d frac %.2f col %s", x, y, area, frac, color.astype(int)
                )
                if frac >= self.min_outline_frac:
                    mask |= r
                    palette.append(color)
                    added = True
            if not added:
                break
        geo_cap = self.max_geo_px if self.target == "object" else 3
        dark, geo = _geodesic(mask, is_outline & ~mask, geo_cap)
        mask = _fill_holes(mask | dark, self.hole_px)
        pal = _dedupe(np.array(palette, np.float32), self.palette_tol / 3)
        extent = _bbox_size(mask)
        if inherited is not None:
            extent = (
                max(extent[0], inherited[1].extent[0]),
                max(extent[1], inherited[1].extent[1]),
            )
        # An occluder's own outline is all that belongs to it; longer dark paths lead into
        # whatever touches it (the character's outline) and hole filling would then enclose it.
        geo_len = max(4, geo + 2) if self.target == "object" else geo_cap
        area = int(np.count_nonzero(mask))
        if inherited is not None:
            area = max(area, inherited[1].area)
        model = _Model(pal, neg_arr, geo_len, extent, area)
        # Re-key the prompted frame with the learned palette, exactly like a propagated frame,
        # so one under-filled flood (chroma noise) does not leave holes on this frame only.
        rekeyed = self._step(model, _State(mask, mask), run.prompt_frame).mask
        mask = _fill_holes(mask | rekeyed, self.hole_px)
        log.debug(
            "colorkey learned frame %d: %d px, %d colours, geo %d",
            run.prompt_frame,
            mask.sum(),
            len(pal),
            model.geo_len,
        )
        return mask, model

    # ---- shadow mode ---------------------------------------------------------------------

    def _background(self, frames: FrameSource) -> np.ndarray:
        span = frames.frame_range()
        idx = np.unique(np.linspace(span.start_frame, span.end_frame, min(len(frames), 31)))
        stack = np.stack([frames.get(int(i)) for i in idx]).astype(np.float32)
        return np.median(stack, axis=0)

    def _ratio(self, img: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        r = (img + 4.0) / (self._bg + 4.0)
        return r.mean(-1), r.max(-1) - r.min(-1)

    def _shadow_candidates(self, img: np.ndarray, model: _Model) -> np.ndarray:
        ratio, spread = self._ratio(img)
        dark = 1.0 - ratio
        return (dark >= self.shadow_threshold * model.darkness) & (spread < 0.15) & (dark < 0.95)

    def _learn_shadow(
        self, run: Run, inherited: tuple[np.ndarray, _Model] | None
    ) -> tuple[np.ndarray, _Model]:
        img = self._img(run.prompt_frame)
        ratio, _ = self._ratio(img)
        dark = 1.0 - ratio
        darkness = inherited[1].darkness if inherited is not None else 0.0
        for p in run.prompts:
            if p.label == 1:
                y0, x0 = max(0, p.y - 3), max(0, p.x - 3)
                darkness = max(darkness, float(dark[y0 : p.y + 4, x0 : p.x + 4].max()))
        model = _Model(
            np.zeros((0, 3), np.float32), np.zeros((0, 3), np.float32), darkness=darkness
        )
        if darkness <= 0.02:
            log.warning("colorkey shadow: frame %d has no shadow under the click", run.prompt_frame)
            return np.zeros(img.shape[:2], bool), model
        cand = self._shadow_candidates(img, model)
        n, labels = cv2.connectedComponents(cand.astype(np.uint8), connectivity=8)
        mask = inherited[0].copy() & cand if inherited is not None else np.zeros_like(cand)
        for p in run.prompts:
            lab = labels[p.y, p.x]
            if lab:
                if p.label == 1:
                    mask |= labels == lab
                else:
                    mask &= labels != lab
        return mask, model


def _touching(m: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """The 8-connected components of `m` that intersect `ref`."""
    n, labels = cv2.connectedComponents(m.astype(np.uint8), connectivity=8)
    if n <= 1:
        return m
    hit = np.zeros(n, bool)
    hit[np.unique(labels[ref & m])] = True
    hit[0] = False
    return hit[labels]


def _bbox_size(m: np.ndarray) -> tuple[int, int]:
    ys, xs = np.nonzero(m)
    if len(ys) == 0:
        return (0, 0)
    return int(ys.max() - ys.min() + 1), int(xs.max() - xs.min() + 1)


def _extent_window(ref: np.ndarray, extent: tuple[int, int], margin: int) -> np.ndarray:
    """A box around `ref`'s bbox, grown so a character of size `extent` (h, w) fits whichever
    way it extends from the visible part, plus `margin` on every side. Lets parts that reappear
    far from the visible ones (head above a leg emerging from behind a pillar) be found."""
    h, w = ref.shape
    ys, xs = np.nonzero(ref)
    by0, by1, bx0, bx1 = ys.min(), ys.max(), xs.min(), xs.max()
    eh, ew = extent
    y0 = max(0, min(by0, by1 - eh) - margin)
    y1 = min(h, max(by1, by0 + eh) + margin + 1)
    x0 = max(0, min(bx0, bx1 - ew) - margin)
    x1 = min(w, max(bx1, bx0 + ew) + margin + 1)
    win = np.zeros((h, w), bool)
    win[y0:y1, x0:x1] = True
    return win


def _snap(ok: np.ndarray, x: int, y: int, radius: int) -> tuple[int, int]:
    """The nearest pixel of `ok` to (x, y) within `radius` (the click itself if none).

    A click that lands on an outline or an anti-aliased edge would flood-fill a sliver of
    edge colour; moving it onto the adjacent flat fill matches what the user meant."""
    h, w = ok.shape
    if ok[y, x] or radius <= 0:
        return x, y
    y0, y1, x0, x1 = (
        max(0, y - radius),
        min(h, y + radius + 1),
        max(0, x - radius),
        min(w, x + radius + 1),
    )
    ys, xs = np.nonzero(ok[y0:y1, x0:x1])
    if len(ys) == 0:
        return x, y
    d2 = (ys + y0 - y) ** 2 + (xs + x0 - x) ** 2
    k = int(np.argmin(d2))
    if d2[k] > radius * radius:
        return x, y
    return int(xs[k] + x0), int(ys[k] + y0)


def _dedupe(colors: np.ndarray, tol: float) -> np.ndarray:
    out: list[np.ndarray] = []
    for c in colors:
        if all(np.linalg.norm(c - o) > tol for o in out):
            out.append(c)
    return np.array(out, np.float32).reshape(-1, 3)
