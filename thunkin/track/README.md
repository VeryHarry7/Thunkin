# thunkin.track

Control-point tracking for proportion edits (`PointTracker`, WP-09). Input: the user-placed
points in `shots/<s>/characters/<c>/tracks/control_points.json` (`user_placed`, any number of
frames, any subset of the twelve names), the shot's frames and the character masks. Output:
`tracked[frame][name] = [x, y, confidence]` for **every frame and every seeded name**, in
full-resolution pixels, plus `logs/track.json`.

```
thunkin track run <project> --shot s001 --char c1 --points '40:head_top=330,177;chin=330,203;...'
thunkin track add <project> --frame 12 --point l_knee=335,280 [--point r_knee=325,280]
thunkin track preview <project> --out previews/ [--frames 10,30,50]
```

`run` without `--points` re-tracks the points already stored. `add` appends to `user_placed`
(same name on the same frame is replaced) and re-runs. `preview` writes PNGs with the skeleton
drawn (green confident, orange low confidence, red hollow interpolated).

## Backends

| Backend | Device | Weights | License | In CI | Meets F10 target |
|---|---|---|---|---|---|
| `articulated` (default) | CPU | none | project | yes | yes |
| `lucas_kanade` | CPU | none | project | yes (as a measured baseline) | **no** |
| learned long-term tracker | not implemented | | see survey below | | |

### `articulated`: rigid parts joined at the named joints

Tracks *parts*, not points (`parts.py`): head, torso, thighs, shins, arms, each with the pixels it
covers on the seed frame (nearest-bone assignment inside the mask). The head is the root (a free
rigid body: translation and rotation by direct alignment of its seed pixels against the current
frame, Lucas-Kanade-style cost on the edge-enhanced image, coarse grid then pattern search); the
torso hangs off the neck (chin) and every limb hangs off a known pivot (hips, shoulders, knees)
and only rotates about it, one angle found by exhaustive search over the full circle plus
refinement. Consequences: limb lengths and attachment are exact, flat limbs are not an aperture
problem (all their edge pixels vote on one angle), nothing accumulates (alignment is always to
the seed frame), and a limb that comes back from behind an occluder is found without any search
window guess. A part whose warped pixels mostly land off the current mask is *hidden*: its points
get confidence 0.0 (0.3 while the coasting position is still on the mask) and the root coasts at
its last velocity, which is why the figure is picked up again within a few pixels when it
re-emerges. A point that is not on the mask always gets confidence 0.0.

Assumptions: limbs are rigid in the image plane (no strong foreshortening, no stretchy limbs),
the head/neck/torso chain is roughly rigid, and the character masks are good. None of this holds
for every cartoon, and no real clip has been tried (there is no real footage in the repository).

### `lucas_kanade`: per-point pyramidal LK (baseline, does not meet the target)

OpenCV pyramidal LK on an edge-enhanced image (grey blended with colour-gradient magnitude, since
fixture limbs are flat colour), blanked outside the dilated character mask, with a forward-backward
check (1.5 px) and loss when the point leaves the mask. `skeleton=True` adds a soft distance prior
(`skeleton.py`). It is kept because it is the simplest thing that could work and because the
numbers below are why it is not the CI backend: a knee inside a flat leg has no local structure
and fast limb swings leave LK's capture range, so points slide along limbs or jump to the other leg.

### Learned long-term trackers (survey; none implemented)

Not run, not measured; nothing below is a result of mine except the license text I read.

| Model | License (read from its repository) | Verdict |
|---|---|---|
| CoTracker / CoTracker3 (Meta) | CC BY-NC 4.0 (`LICENSE.md` of facebookresearch/co-tracker) | excluded: non-commercial (D14) |
| TAPIR / BootsTAPIR / TAPNext (Google DeepMind, `tapnet`) | Apache-2.0 repository, PyTorch re-implementations and checkpoints listed in its README | candidate; weight license and size not checked, CPU speed not measured |
| PIPs / PIPs++ | not checked | not evaluated |

A backend would need torch (CPU wheels are reachable from this machine, so it is not a network
problem), would belong behind a `track-ml` extra that is not in `[dev]`, and its tests would skip
without weights. It was not built: the CI backend consumed the time. Treat "CPU-feasible" as
unknown. Likely worth doing before real footage is attempted, since `articulated` is a
fixture-shaped solution.

## Merging seeds, occlusion (`common.py`, all backends)

* Every seed frame is a hard constraint (confidence 1.0, exact user position). Each seed is
  propagated forwards and backwards, but only to the midpoint toward its neighbouring seed plus
  3 frames. On each frame the nearest seed in time wins (ties: the earlier); around the midpoint
  between two seeds the two tracks are blended linearly over 6 frames, so there is no pop. If one
  of the two tracks is lost on a frame the other is used. Seeds are per point name.
* Frames with confidence 0.0 (lost, hidden, or off the mask) are filled by linear interpolation
  between the nearest confident frames on both sides and stay at confidence 0.0. A gap longer than
  24 frames, or one that touches the start or end of the shot, holds the nearest confident value
  instead and logs `point '<name>': not confidently tracked on frames a-b ...` (also in
  `logs/track.json` under `warnings`).

## Measured results

Machine: 4 cores, no GPU, Python 3.13, OpenCV 5.1. Fixtures at 640x360, seeds are the GT
points rounded to whole pixels (as a user clicks), GT character masks installed as the mask.
`track_error` is `thunkin.eval.metrics.track_error` (mean px error over GT-visible points).

| Run | track_error | Wall time |
|---|---|---|
| F10 `articulated`, one seed (frame 40), 12 points, 72 frames | 1.13 px | 13.3 s |
| F10 `articulated`, seeds at 10 and 40 | 1.44 px | 14.9 s |
| F10 `articulated`, seeds at 0, 36, 71 | 1.93 px | 16.4 s |
| F10 `articulated`, only l/r hip and l/r ankle placed | 57.3 px | 8.6 s |
| F10 `lucas_kanade`, one seed | 48.8 px | 1.3 s |
| F10 `lucas_kanade` + skeleton prior | 35.9 px | 1.2 s |
| F10 `lucas_kanade`, seeds at 10 and 40 | 22.3 px | 1.1 s |
| F03 `articulated`, seed at frame 20 (96 frames, 18 frames fully hidden) | 4.21 px over GT-visible frames | 18.6 s |

Per point (F10, one seed): head_top and chin 0.2 px, shoulders 0.2, hips 0.3, knees 0.9 to 1.6,
ankles 0.8 to 2.3, wrists 2.5 and 4.1 px (arms are the weakest part).

F03 re-emergence (first frame each point is visible again after the occlusion, frames 57 to 76
depending on the point): 11 of 12 points are within 3 px within 5 frames; for several of them
the first one or two frames after reappearing are still interpolated (errors of 150 px for 1 to
2 frames: r_shoulder, r_knee, l_wrist), then 0.3 to 2 px. `r_wrist` does not recover until 11
frames after it first shows (only the hand tip is out from behind the pillar). After recovery a
few points have excursions of up to 5 to 28 px in the frames where the legs cross (frames 82 to
83, l/r_ankle). `time` includes edge-image computation; the tracker is single-threaded numpy.

No GPU model was run.

## Where to place points

Put points on **joints**, not on the silhouette edge: the centre of the shoulder joint, the
middle of the hip, the knee where thigh and shin meet, the ankle at the top of the shoe, the wrist
where the forearm ends. Points on the outline sit half outside the mask and are off by the
outline width. Place them on a frame where the character is fully visible and the limbs are not
crossing or hidden (limbs that cross at the seed frame make the part pixels ambiguous: F10's
seed at 40 is a crossing pose and is the weakest case). Add a second seed (`track add`) where
the pose is very different or after an occlusion; more seeds help only if they are accurate
(rounding a click to whole pixels already costs about 0.3 px). Place head_top, chin, both hips
and both ankles at least; the shoulders, knees and wrists are optional (a leg without a knee gets
a virtual knee halfway). Hips and ankles alone track poorly (see above); add the head and
shoulders.

## Known limitations

- `lucas_kanade` does not meet the accuracy target and is not the CI backend (measured above).
- `articulated` needs rigid limbs and a good mask; it was developed on the synthetic fixtures
  only, so its accuracy on real animation is unknown. Squash and stretch, strong foreshortening and
  a head that turns relative to the torso are not modelled.
- Only hips and ankles placed: 57 px mean error over the whole shot (the torso has too little
  structure). The strict-xfail test `test_articulated_subset_with_hips_and_ankles_only...` records it.
- F03: `r_wrist` recovery takes 11 frames (strict-xfail test), and 1 to 2 frames after a point
  re-emerges it can still be interpolated (confidence 0.0).
- Hidden points are interpolated linearly (as specified), so a walking figure's hidden limbs are
  wrong by tens of pixels in the middle of a long occlusion; confidence 0.0 says so.
- A gap longer than 24 frames holds the last value: in F03 every point is flagged, because the
  character is partly or fully out of the mask for more than 24 frames.
- A learned tracker was surveyed but not built or measured.
- Speed: about 0.2 s per frame per seed on 4 cores for a 640x360 shot; not optimised.
