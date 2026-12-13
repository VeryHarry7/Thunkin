"""A soft skeleton prior for per-point trackers.

Independent trackers cannot follow a joint inside a flat-coloured limb: the image only tells them
where the limb's edges are (the aperture problem), not where along the limb the joint sits. The
named control points of `control_points.json` have a known structure, though, so this module
combines the per-point measurements with it:

* **rigid group** `head_top, chin, l_shoulder, r_shoulder, l_hip, r_hip`: pairwise distances
  stay close to their values on the seed frame (head and torso move as one piece);
* **bones** `hip-knee`, `knee-ankle`, `shoulder-wrist` (each side): the distance stays close to
  its seed-frame value (limb segments keep their length).

`refine` finds, per frame, the positions that best satisfy the measurements (each weighted by
its own structure tensor, so a measurement only counts along the direction where the image
actually constrains it) and these distances: a small Levenberg-Marquardt problem with at most
2 x 12 unknowns. The constraints are soft (`sigma_rigid`, `sigma_bone` px), so squash and stretch
of the order of a pixel is allowed; a character whose limbs really change length in the image
(strong foreshortening, stretchy cartoon limbs) should be tracked with `skeleton=False`.
Only constraints whose both end points are among the tracked names are used, so any subset of
the points works.
"""

import itertools

import numpy as np

RIGID = ("head_top", "chin", "l_shoulder", "r_shoulder", "l_hip", "r_hip")
BONES = (
    ("l_hip", "l_knee"),
    ("l_knee", "l_ankle"),
    ("r_hip", "r_knee"),
    ("r_knee", "r_ankle"),
    ("l_shoulder", "l_wrist"),
    ("r_shoulder", "r_wrist"),
)


class Skeleton:
    """Distance constraints measured on one frame of user-placed points."""

    def __init__(
        self,
        rest: dict[str, tuple[float, float]],
        *,
        sigma_rigid: float = 0.6,
        sigma_bone: float = 0.6,
    ) -> None:
        self.names = list(rest)
        self.index = {n: i for i, n in enumerate(self.names)}
        pairs: list[tuple[str, str, float]] = []
        for a, b in itertools.combinations(RIGID, 2):
            if a in rest and b in rest:
                pairs.append((a, b, sigma_rigid))
        for a, b in BONES:
            if a in rest and b in rest:
                pairs.append((a, b, sigma_bone))
        self.pairs = [
            (self.index[a], self.index[b], float(np.hypot(*np.subtract(rest[a], rest[b]))), s)
            for a, b, s in pairs
        ]
        self.pairs = [p for p in self.pairs if p[2] > 1e-6]

    def constrained(self) -> set[str]:
        """Names that take part in at least one distance constraint."""
        idx = {i for p in self.pairs for i in p[:2]}
        return {self.names[i] for i in idx}

    def refine(
        self,
        measured: dict[str, tuple[np.ndarray, np.ndarray]],
        start: dict[str, tuple[float, float]],
        *,
        iterations: int = 12,
        robust_px: float = 4.0,
    ) -> dict[str, tuple[float, float]]:
        """Positions for every name.

        `measured[name] = (xy, W)`: a position measurement and its 2x2 information matrix (the
        inverse covariance, in 1/px^2). Names without a measurement are driven by the
        constraints only. `start` gives the initial guess for every name.
        """
        n = len(self.names)
        x = np.array([start[nm] for nm in self.names], dtype=np.float64)
        w_rows: list[tuple[int, np.ndarray, np.ndarray]] = []
        for nm, (q, w) in measured.items():
            if nm in self.index:
                evals, evecs = np.linalg.eigh(np.asarray(w, dtype=np.float64))
                root = (evecs * np.sqrt(np.maximum(evals, 0.0))) @ evecs.T
                w_rows.append((self.index[nm], np.asarray(q, dtype=np.float64), root))
        lam = 1e-3
        for _ in range(iterations):
            rows: list[np.ndarray] = []
            res: list[float] = []
            for i, q, root in w_rows:
                resid = root @ (x[i] - q)
                # Cauchy re-weighting: a measurement far off the model is largely ignored
                wgt = 1.0 / (1.0 + (float(np.hypot(*resid)) / robust_px) ** 2)
                for k in range(2):
                    r = np.zeros(2 * n)
                    r[2 * i : 2 * i + 2] = root[k] * np.sqrt(wgt)
                    rows.append(r)
                    res.append(float(resid[k] * np.sqrt(wgt)))
            for a, b, length, sigma in self.pairs:
                d = x[a] - x[b]
                dist = max(float(np.hypot(*d)), 1e-9)
                r = np.zeros(2 * n)
                r[2 * a : 2 * a + 2] = d / dist / sigma
                r[2 * b : 2 * b + 2] = -d / dist / sigma
                rows.append(r)
                res.append((dist - length) / sigma)
            jac, res_v = np.array(rows), np.array(res)
            h = jac.T @ jac + lam * np.eye(2 * n)
            step = np.linalg.solve(h, -(jac.T @ res_v))
            x = x + step.reshape(n, 2)
            if np.abs(step).max() < 1e-3:
                break
        return {nm: (float(x[i, 0]), float(x[i, 1])) for i, nm in enumerate(self.names)}
