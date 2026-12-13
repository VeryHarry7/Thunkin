"""Articulated part tracker (CPU, no weights): rigid parts joined at the named joints.

Why not follow each point on its own? A knee inside a flat-coloured leg has nothing around it for
a point tracker to lock onto (see the `lucas_kanade` backend's measured numbers), but the leg as
a whole is plain to see: its outline, the shoe, the hand. This backend therefore tracks *parts*
(`thunkin.track.parts`: head, torso, thighs, shins, arms) and derives the named points from them.

* On the seed frame every part collects its pixels (nearest-bone assignment inside the character
  mask) and their values in the edge-enhanced image (grey blended with colour gradient
  magnitude, blanked outside the mask).
* The torso is a free rigid body: translation and rotation are found by direct alignment of its
  seed pixels against the current frame, a Lucas-Kanade-style cost minimised by a coarse grid
  followed by pattern search with halving steps, plus template matching when the torso was lost.
* Every other part hangs off a pivot that is already known (head at the chin, thighs at the hips,
  arms at the shoulders, shins at the knees) and only rotates about it: a single angle,
  found by exhaustive search over the full circle and refined to a few hundredths of a degree.
  Limb lengths and joint attachment are therefore exact by construction, a limb is found again
  after occlusion without any search-window guess, and a flat limb does not suffer the aperture
  problem because all its edge pixels vote on the one angle.
* Alignment is always against the seed frame, so the error does not accumulate over time.
* A part whose warped pixels mostly fall outside the current character mask (or whose pixels no
  longer look like the seed) is *hidden*: its points get confidence 0.0, and its pose is
  inherited from its parent until it can be seen again. A point that is not on the mask is
  reported with confidence 0.0 as well.

Assumptions (also in the README): the limbs are rigid in the image plane (no strong
foreshortening or squash and stretch), and the character mask is reasonably accurate.
"""

import logging

import cv2
import numpy as np

from thunkin import registry
from thunkin.track.common import XYC, SeededTracker
from thunkin.track.lucas_kanade import edge_enhance
from thunkin.track.parts import Part, build_parts
from thunkin.types import FrameSource, Mask

log = logging.getLogger("thunkin.track")

# part -> (parent part, pivot joint). The pivot's position follows the parent's transform.
PARENT = {
    "head": ("torso", "chin"),
    "l_thigh": ("torso", "l_hip"),
    "r_thigh": ("torso", "r_hip"),
    "l_arm": ("torso", "l_shoulder"),
    "r_arm": ("torso", "r_shoulder"),
    "l_leg": ("torso", "l_hip"),
    "r_leg": ("torso", "r_hip"),
    "l_shin": ("l_thigh", "l_knee"),
    "r_shin": ("r_thigh", "r_knee"),
}

# the torso hardly rotates about the neck; limbs swing freely
STIFFNESS = {"torso": 100.0}


def _rot(theta: float) -> np.ndarray:
    c, s = np.cos(theta), np.sin(theta)
    return np.array([[c, -s], [s, c]])


def _wrap_arr(a: np.ndarray) -> np.ndarray:
    return (a + np.pi) % (2 * np.pi) - np.pi


def _bilinear(img: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Bilinear samples of a float image at (x, y) of any shape; outside the frame reads 0."""
    h, w = img.shape
    x0, y0 = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    fx, fy = x - x0, y - y0
    inside = (x0 >= 0) & (y0 >= 0) & (x0 < w - 1) & (y0 < h - 1)
    xc, yc = np.clip(x0, 0, w - 2), np.clip(y0, 0, h - 2)
    v = (
        img[yc, xc] * (1 - fx) * (1 - fy)
        + img[yc, xc + 1] * fx * (1 - fy)
        + img[yc + 1, xc] * (1 - fx) * fy
        + img[yc + 1, xc + 1] * fx * fy
    )
    return np.where(inside, v, 0.0)


class _State:
    """Pose of one part relative to the seed frame: x_cur = R x_seed + b."""

    def __init__(self) -> None:
        self.theta = 0.0
        self.b = np.zeros(2)
        self.visible = 1.0
        self.hidden = False

    def copy(self) -> "_State":
        s = _State()
        s.theta, s.b, s.visible, s.hidden = self.theta, self.b.copy(), self.visible, self.hidden
        return s


@registry.register("track", "articulated")
class ArticulatedTracker(SeededTracker):
    """CI backend that meets the F10 / F03 targets. See the module docstring."""

    name = "articulated"

    def __init__(
        self,
        *,
        angle_step_deg: float = 2.0,
        blur: float = 0.8,
        trunc: float = 40.0,
        min_visible: float = 0.35,
        min_visible_child: float = 0.35,
        max_pixels: int = 900,
        continuity: float = 0.08,
        mask_margin: int = 3,
        mask_tol: int = 2,
        search_px: int = 12,
        coarse_blur: float = 3.0,
        trim: float = 0.65,
        off_mask: float = 0.5,
        broad_after: int = 40,
        coast_conf: float = 0.3,
        edge_thresh: float = 4.0,
        motion_prior: float = 1.0,
        rot_prior: float = 3000.0,
    ) -> None:
        super().__init__()
        self.angle_step_deg, self.blur, self.trunc = angle_step_deg, blur, trunc
        self.min_visible_child = min_visible_child
        self.min_visible, self.max_pixels, self.continuity = min_visible, max_pixels, continuity
        self.mask_margin, self.mask_tol, self.search_px = mask_margin, mask_tol, search_px
        self.coarse_blur = coarse_blur
        self.trim = trim
        self.off_mask = off_mask
        self.broad_after = broad_after
        self.coast_conf = coast_conf
        self.edge_thresh = edge_thresh
        self.motion_prior, self.rot_prior = motion_prior, rot_prior
        self._cache: dict[int, tuple[np.ndarray, np.ndarray | None, np.ndarray]] = {}

    def params(self) -> dict:
        return {
            **super().params(),
            "angle_step_deg": self.angle_step_deg,
            "blur": self.blur,
            "trunc": self.trunc,
            "min_visible": self.min_visible,
            "min_visible_child": self.min_visible_child,
            "max_pixels": self.max_pixels,
            "continuity": self.continuity,
            "mask_margin": self.mask_margin,
            "mask_tol": self.mask_tol,
            "search_px": self.search_px,
            "coarse_blur": self.coarse_blur,
            "trim": self.trim,
            "off_mask": self.off_mask,
            "broad_after": self.broad_after,
            "coast_conf": self.coast_conf,
            "edge_thresh": self.edge_thresh,
            "motion_prior": self.motion_prior,
            "rot_prior": self.rot_prior,
        }

    def reset(self) -> None:
        self._cache.clear()

    # ---- images ---------------------------------------------------------------------------

    def _frame(
        self, frames: FrameSource, mask: dict[int, Mask] | None, t: int
    ) -> tuple[np.ndarray, np.ndarray | None, np.ndarray]:
        """(blurred edge image as float32, dilated mask as float32 or None) for frame t."""
        hit = self._cache.get(t)
        if hit is not None:
            return hit
        m = mask[t] if mask is not None else None
        img = edge_enhance(frames.get(t), m, margin=self.mask_margin).astype(np.float32)
        img_c = cv2.GaussianBlur(img, (0, 0), self.coarse_blur)
        img = cv2.GaussianBlur(img, (0, 0), self.blur)
        md = None
        if m is not None:
            md = (cv2.dilate(m, np.ones((2 * self.mask_tol + 1,) * 2, np.uint8)) > 0).astype(
                np.float32
            )
        if len(self._cache) > 6:
            self._cache.pop(next(iter(self._cache)))
        self._cache[t] = (img, md, img_c)
        return self._cache[t]

    def _trim(self, r: np.ndarray, axis: int | None = None) -> float | np.ndarray:
        """Mean of the smallest `trim` fraction of residuals (robust to self-occlusion)."""
        flat = r.reshape(-1) if axis is None else r
        n = flat.shape[-1]
        k = max(1, int(self.trim * n))
        part = np.partition(flat, k - 1, axis=-1)[..., :k]
        out = part.mean(axis=-1)
        return float(out) if axis is None else out

    # ---- cost -----------------------------------------------------------------------------

    def _cost(
        self,
        px: np.ndarray,
        val: np.ndarray,
        img: np.ndarray,
        md: np.ndarray | None,
        rot: np.ndarray,
        b: np.ndarray,
    ) -> tuple[float, float, float]:
        """(trimmed cost incl. off-mask penalty, on-mask fraction, matching fraction)."""
        q = px @ rot.T + b
        d = _bilinear(img, q[:, 0], q[:, 1]) - val
        r = np.minimum(d * d, self.trunc**2)
        if md is None:
            return self._trim(r), 1.0, float((np.abs(d) < 0.5 * self.trunc).mean())
        on = _bilinear(md, q[:, 0], q[:, 1]) > 0.5
        r = np.where(on, r, self.off_mask * self.trunc**2)
        return self._trim(r), float(on.mean()), float((on & (np.abs(d) < 0.5 * self.trunc)).mean())

    def _cost_angles(
        self,
        px: np.ndarray,
        val: np.ndarray,
        img: np.ndarray,
        md: np.ndarray | None,
        pivot_old: np.ndarray,
        pivot_new: np.ndarray,
        thetas: np.ndarray,
    ) -> np.ndarray:
        """Cost of rotating about the pivot by each angle in `thetas` (vectorised)."""
        rel = px - pivot_old  # (N, 2)
        c, s = np.cos(thetas)[:, None], np.sin(thetas)[:, None]
        qx = c * rel[None, :, 0] - s * rel[None, :, 1] + pivot_new[0]
        qy = s * rel[None, :, 0] + c * rel[None, :, 1] + pivot_new[1]
        d = _bilinear(img, qx, qy) - val[None, :]
        r = np.minimum(d * d, self.trunc**2)
        if md is not None:
            on = _bilinear(md, qx, qy) > 0.5
            r = np.where(on, r, self.off_mask * self.trunc**2)
        return self._trim(r, axis=1)

    # ---- per-part solvers -----------------------------------------------------------------

    def _fit_child(
        self,
        part_px: np.ndarray,
        levels: list[tuple[np.ndarray, np.ndarray]],
        md: np.ndarray | None,
        pivot_old: np.ndarray,
        pivot_new: np.ndarray,
        prev_theta: float,
        stiff: float = 1.0,
    ) -> tuple[float, float, float]:
        """Best rotation about the pivot: (theta, cost, visible fraction)."""
        (img_c, val_c), (img, part_val) = levels
        step = np.deg2rad(self.angle_step_deg)
        thetas = np.arange(-np.pi, np.pi, step)
        cost = self._cost_angles(part_px, val_c, img_c, md, pivot_old, pivot_new, thetas)
        cost = cost + stiff * self.continuity * np.rad2deg(_wrap_arr(thetas - prev_theta)) ** 2
        # refine the few best candidates by halving the step
        order = np.argsort(cost)[:3]
        best_theta, best_cost = float(thetas[order[0]]), float(cost[order[0]])
        for k in order:
            th, c0 = float(thetas[k]), float(cost[k])
            h = step
            while h > np.deg2rad(0.03):
                h /= 2
                cand = np.array([th - h, th + h])
                cc = self._cost_angles(part_px, part_val, img, md, pivot_old, pivot_new, cand)
                cc = cc + stiff * self.continuity * np.rad2deg(_wrap_arr(cand - prev_theta)) ** 2
                j = int(np.argmin(cc))
                if cc[j] < c0:
                    th, c0 = float(cand[j]), float(cc[j])
            if c0 < best_cost:
                best_theta, best_cost = th, c0
        rot = _rot(best_theta)
        raw, _, vis = self._cost(part_px, part_val, img, md, rot, pivot_new - rot @ pivot_old)
        return best_theta, raw, vis

    def _fit_root(
        self,
        part_px: np.ndarray,
        levels: list[tuple[np.ndarray, np.ndarray]],
        md: np.ndarray | None,
        centre: np.ndarray,
        guess: _State,
        velocity: np.ndarray,
        broad: bool,
        template: tuple[np.ndarray, np.ndarray, tuple[int, int]] | None,
    ) -> tuple[float, np.ndarray, float, float]:
        """Rigid fit (theta, b, cost, visible) of a free part about its seed `centre`."""

        (img_c, val_c), (img, part_val) = levels
        theta0 = guess.theta
        t0 = guess.b - (centre - _rot(theta0) @ centre) + velocity  # translation about centre

        def evaluate(theta: float, t: np.ndarray, lv: int = 0) -> float:
            rot = _rot(theta)
            i2, v2 = (img_c, val_c) if lv == 0 else (img, part_val)
            c = self._cost(part_px, v2, i2, md, rot, centre - rot @ centre + t)[0]
            if not broad:  # prior: roughly constant velocity, little rotation
                dt = t - t0
                c += self.motion_prior * float(dt @ dt) + self.rot_prior * (theta - theta0) ** 2
            return c

        starts: list[tuple[float, np.ndarray]] = []
        g = self.search_px
        if broad and template is not None and md is not None:
            tpl, tmask, (ox, oy) = template
            res = cv2.matchTemplate(img, tpl, cv2.TM_SQDIFF, mask=tmask)
            h, w = img.shape
            yy, xx = np.mgrid[0 : res.shape[0], 0 : res.shape[1]]
            res = np.where(np.isfinite(res), res, np.inf)
            order = np.argsort(res.reshape(-1))[:1]
            for k in order:
                starts.append(
                    (0.0, np.array([xx.reshape(-1)[k] - ox, yy.reshape(-1)[k] - oy], float))
                )
        starts.append((theta0, t0))
        starts.append((theta0, np.zeros(2) + (guess.b - (centre - _rot(theta0) @ centre))))
        best: tuple[float, float, np.ndarray] | None = None
        for th, tt in starts:
            cand = [
                (th + dth, tt + np.array([dx, dy]))
                for dth in (0.0,)
                for dx in range(-g, g + 1, 2)
                for dy in range(-g, g + 1, 2)
            ]
            costs = [evaluate(a, b, 0) for a, b in cand]
            k = int(np.argmin(costs))
            th_b, t_b, c_b = cand[k][0], cand[k][1], costs[k]
            step_t, step_a = 2.0, np.deg2rad(2.0)
            lv = 0
            c_b = evaluate(th_b, t_b, 0)
            while step_t > 0.03:
                if lv == 0 and step_t < 0.9:
                    lv = 1
                    c_b = evaluate(th_b, t_b, 1)
                    step_t, step_a = 1.0, np.deg2rad(1.0)
                improved = True
                while improved:
                    improved = False
                    for dx, dy, da in (
                        (1, 0, 0),
                        (-1, 0, 0),
                        (0, 1, 0),
                        (0, -1, 0),
                        (0, 0, 1),
                        (0, 0, -1),
                    ):
                        a2, t2 = th_b + da * step_a, t_b + np.array([dx, dy]) * step_t
                        c2 = evaluate(a2, t2, lv)
                        if c2 < c_b - 1e-9:
                            th_b, t_b, c_b, improved = a2, t2, c2, True
                step_t /= 2
                step_a /= 2
            if best is None or c_b < best[0]:
                best = (c_b, th_b, t_b)
        assert best is not None
        _, th, tt = best
        rot = _rot(th)
        b = centre - rot @ centre + tt
        cost, vis, _ = self._cost(part_px, part_val, img, md, rot, b)
        return th, b, cost, vis

    # ---- propagation ----------------------------------------------------------------------

    def propagate(
        self,
        frames: FrameSource,
        mask: dict[int, Mask] | None,
        seed_frame: int,
        points: dict[str, tuple[float, float]],
        first: int,
        last: int,
    ) -> dict[int, dict[str, XYC]]:
        names = list(points)
        out: dict[int, dict[str, XYC]] = {seed_frame: {n: (*points[n], 1.0) for n in names}}
        # a leg placed without its knee gets a virtual knee halfway, so that it can still bend
        points = dict(points)
        for side in ("l", "r"):
            hip, knee, ankle = f"{side}_hip", f"{side}_knee", f"{side}_ankle"
            if hip in points and ankle in points and knee not in points:
                a, b = np.array(points[hip]), np.array(points[ankle])
                points[knee] = tuple((a + b) / 2.0)  # type: ignore[assignment]
        seed_img, _, seed_c = self._frame(frames, mask, seed_frame)
        seed_u8 = edge_enhance(
            frames.get(seed_frame),
            mask[seed_frame] if mask is not None else None,
            margin=self.mask_margin,
        )
        parts = build_parts(points, seed_u8, mask[seed_frame] if mask is not None else None)
        data = self._part_data(parts, seed_img, seed_c)
        for order in (range(seed_frame + 1, last + 1), range(seed_frame - 1, first - 1, -1)):
            self._walk(frames, mask, points, list(points), parts, data, list(order), out)
        return {t: {n: v for n, v in pts.items() if n in names} for t, pts in out.items()}

    def _part_data(
        self, parts: list[Part], seed_img: np.ndarray, seed_c: np.ndarray
    ) -> dict[str, tuple[np.ndarray, np.ndarray, np.ndarray | None]]:
        rng = np.random.default_rng(0)
        gx = cv2.Sobel(seed_img, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(seed_img, cv2.CV_32F, 0, 1, ksize=3)
        grad = np.hypot(gx, gy) / 8.0  # grey levels per pixel
        data = {}
        for part in parts:
            ys, xs = np.nonzero(part.region & (grad > self.edge_thresh))
            if len(xs) < 40:  # an almost featureless part: use everything it covers
                ys, xs = np.nonzero(part.region)
            if len(xs) > self.max_pixels:
                sel = rng.choice(len(xs), self.max_pixels, replace=False)
                xs, ys = xs[sel], ys[sel]
            px = np.stack([xs, ys], 1).astype(np.float64)
            val = seed_img[ys, xs].astype(np.float64) if len(xs) else np.zeros(0)
            template = None
            if len(xs) >= 20 and part.region is not None:
                full_ys, full_xs = np.nonzero(part.region)
                x0, x1, y0, y1 = full_xs.min(), full_xs.max(), full_ys.min(), full_ys.max()
                tpl = seed_img[y0 : y1 + 1, x0 : x1 + 1].astype(np.float32)
                tm = part.region[y0 : y1 + 1, x0 : x1 + 1].astype(np.float32)
                template = (tpl, tm, (int(x0), int(y0)))
            val_c = seed_c[ys, xs].astype(np.float64) if len(xs) else np.zeros(0)
            data[part.name] = (px, [val_c, val], template)
        return data

    def _walk(
        self,
        frames: FrameSource,
        mask: dict[int, Mask] | None,
        points: dict[str, tuple[float, float]],
        names: list[str],
        parts: list[Part],
        data: dict,
        order: list[int],
        out: dict[int, dict[str, XYC]],
    ) -> None:
        by_name = {p.name: p for p in parts}
        seed_pos = {n: np.array(points[n], float) for n in names}
        state = {p.name: _State() for p in parts}
        vel = {p.name: np.zeros(2) for p in parts}
        hidden_for = {p.name: 0 for p in parts}
        # parts are solved parents first
        # the head is the root when it was placed (it is rigid, round and never covered by the
        # character's own limbs); the torso then hangs off the neck
        parent_of = dict(PARENT)
        if "head" in by_name:
            del parent_of["head"]
            parent_of["torso"] = ("head", "chin")

        def depth(name: str) -> int:
            par = parent_of.get(name)
            return 0 if par is None or par[0] not in by_name else 1 + depth(par[0])

        solve_order = sorted(parts, key=lambda p: depth(p.name))
        for t in order:
            img, md, img_c = self._frame(frames, mask, t)
            m = mask[t] if mask is not None else None
            new_state: dict[str, _State] = {}
            for part in solve_order:
                px, (val_c, val), template = data[part.name]
                levels = [(img_c, val_c), (img, val)]
                prev = state[part.name]
                if len(px) < 3:
                    new_state[part.name] = prev.copy()
                    continue
                parent_name, pivot = parent_of.get(part.name, (None, None))
                parent = new_state.get(parent_name) if parent_name else None
                if parent is not None and pivot in seed_pos and parent_name in by_name:
                    pivot_old = seed_pos[pivot]
                    pr = _rot(parent.theta)
                    pivot_new = pr @ pivot_old + parent.b
                    th, cost, vis = self._fit_child(
                        px,
                        levels,
                        md,
                        pivot_old,
                        pivot_new,
                        prev.theta,
                        STIFFNESS.get(part.name, 1.0),
                    )
                    st = _State()
                    st.theta = th
                    st.b = pivot_new - _rot(th) @ pivot_old
                    st.visible = vis
                    st.hidden = vis < self.min_visible_child
                    if st.hidden:  # keep the last relative pose
                        st.theta = prev.theta
                        st.b = pivot_new - _rot(prev.theta) @ pivot_old
                else:
                    centre = px.mean(0)
                    broad = hidden_for[part.name] > self.broad_after
                    th, b, cost, vis = self._fit_root(
                        px, levels, md, centre, prev, vel[part.name], broad, template
                    )
                    st = _State()
                    st.theta, st.b, st.visible = th, b, vis
                    st.hidden = vis < self.min_visible
                    if st.hidden:  # out of sight: coast at the last velocity
                        st.theta, st.b = prev.theta, prev.b + vel[part.name]
                        hidden_for[part.name] += 1
                    else:
                        if not prev.hidden:
                            vel[part.name] = 0.5 * vel[part.name] + 0.5 * (b - prev.b)
                        hidden_for[part.name] = 0
                new_state[part.name] = st
            state = new_state
            res: dict[str, XYC] = {}
            for part in parts:
                st = state[part.name]
                rot = _rot(st.theta)
                for j in part.joints:
                    pos = rot @ seed_pos[j] + st.b
                    conf = 0.0 if st.hidden else float(np.clip((st.visible - 0.3) / 0.5, 0.0, 1.0))
                    on = self._on_mask(m, pos)
                    if st.hidden and on:
                        conf = self.coast_conf  # coasting pose, but the point is on the mask
                    elif not on:
                        conf = 0.0  # off the mask is wrong by definition
                    prior = res.get(j)
                    if prior is not None and prior[2] >= conf:
                        continue
                    res[j] = (float(pos[0]), float(pos[1]), conf)
            out[t] = res

    def _on_mask(self, m: Mask | None, pos: np.ndarray) -> bool:
        if m is None:
            return True
        h, w = m.shape
        x, y = int(round(pos[0])), int(round(pos[1]))
        if not (0 <= x < w and 0 <= y < h):
            return False
        tol = self.mask_tol
        return bool(m[max(0, y - tol) : y + tol + 1, max(0, x - tol) : x + tol + 1].any())
