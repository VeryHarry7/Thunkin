# WP-09 — Control-point tracking

Phase 2 · Effort M · Risk Medium · GPU optional · Depends on: WP-01, WP-03 · Unblocks: WP-08

## Goal
Track a dozen user-placed control points on the character through the whole shot, bidirectionally from any number of user-placed frames, surviving short occlusions.

## Read first
`ARCHITECTURE.md` §3.4, §5 (`PointTracker`), `EVALUATION.md` `track_error`.

## Deliverables
1. `thunkin/track/` backends:
   - `lucas_kanade`: pyramidal LK (OpenCV) with forward-backward consistency check, restricted to the character mask, CPU, no weights. CI backend.
   - A dense/long-term point tracking model (CoTracker-class or a current successor; check license), CPU-capable at fixture resolution, GPU-preferred.
2. Multi-seed merge: tracks propagate from every user-placed frame; on each frame the value from the nearest user-placed frame (in time) wins, with a linear blend across a 6-frame window at the midpoint between two seeds to avoid a visible pop. Document it.
3. Occlusion handling: points whose confidence drops below a threshold (or leave the character mask) are marked confidence 0.0 and linearly interpolated from the nearest confident frames on both sides; gaps longer than 24 frames hold the last value and log a warning naming the point and frames.
4. `thunkin track run <project> --shot --char --points '12:head_top=400,180;chin=...'` and `track add <project> --frame 60 --point l_knee=...` (appends to `user_placed`, re-runs). `track preview` draws the skeleton on the frames.
5. Integration tests on F10 (`track_error ≤ 2.0 px`) and F03 (full occlusion: all points recover within 3 px within 5 frames after re-emergence); contract test that every frame and every name is present.
6. README with per-backend accuracy and time, and guidance on where to place points (joints, not silhouette edges).

## Acceptance
Targets met by the CI backend on F10; the model backend measured and reported.

## Notes and traps
- Fixtures have flat colors with no texture inside limbs, which is *harder* for LK than real animation (which has shading). Track on an edge-enhanced image (Sobel magnitude blended with gray) and say so.
- Lock tracked points to the character mask: a point that drifts onto the background is wrong by definition.
- Point names are fixed by the contract; users may omit points (e.g. no wrists); the warp must cope with any subset that includes hips and ankles.
