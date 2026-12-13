> **Status: dropped** (DECISIONS D20). Kept for reference only; do not build.

# WP-08 — Proportion warp

Phase 2 · Effort L · Risk Medium · GPU no · Depends on: WP-07 (M1), WP-09 · Unblocks: M2

## Goal
Change a character's proportions (leg length, torso length, head size, shoulder width, arm length, limb thickness) with sliders, as a smooth mesh warp of the character layer driven by tracked control points. Preserves the art style because it moves existing pixels.

## Read first
`ARCHITECTURE.md` §3.4, §3.5 (`proportions` op), §5 (`LayerTransform`, `TransformContext.tracks`), `DECISIONS.md` D8, PRD §9 (bounded ranges).

## Deliverables
1. `thunkin/transform/proportions/targets.py`: from the tracked skeleton on a frame and the slider values, compute the **target** position of every control point. Define the skeleton hierarchy (hips are the root; legs hang from hips; torso from hips to shoulders; head from chin) and document the exact rule per slider, e.g. `leg_length` scales the hip→knee and knee→ankle vectors; `head_size` scales points around the chin; `shoulder_width` moves shoulders apart about the torso axis; `limb_thickness` is handled in the warp by a local scale field, not by point targets. Ground contact is preserved: after computing targets, translate the whole set so the mean ankle y stays where the original was (unless feet are off the ground per the anchor logic from WP-05, in which case preserve the hip position instead).
2. `thunkin/transform/proportions/warp.py`: a thin-plate-spline or moving-least-squares (as-rigid-as-possible preferred for limbs) warp from source control points to target points, applied to the cropped RGBA layer on a full-frame canvas, with the character outline (alpha boundary) sampled as extra fixed/moved points so the silhouette follows the skeleton. Background-fixed boundary points along the layer's bbox so nothing outside the character moves.
3. `limb_thickness`: implement as a normal-direction displacement of alpha-boundary points near limb segments, bounded.
4. Slider ranges, enforced and documented: each factor in `[0.6, 1.6]`; `head_size` `[0.7, 1.5]`. Out-of-range values are a `UserInputError`. These bounds are a deliberate policy choice (PRD §9); don't widen them without the lead.
5. Temporal coherence: targets are computed per frame from tracked points, but warp parameters are smoothed over a 5-frame window to avoid jitter from tracking noise. Measure jitter with and without.
6. `ProportionsTransform(LayerTransform)` registered under `transform`; CLI flags `--leg-length 1.2 --head-size 0.9 ...` on `thunkin run` and `transform run`.
7. Integration tests on F10: `warp_target_error ≤ 1.5 px`, `untouched_identity == 1.0`, ground contact preserved within 1.5 px, and a visual contact sheet. Unit tests for `targets.py` on a hand-built skeleton with every slider at the extremes.
8. README: slider semantics in user terms with before/after sheets from F10; limitations (self-occlusion, foreshortened limbs, extreme sliders tearing the outline).

## Acceptance
Targets met; M2 real-clip rating recorded by the lead.

## Notes and traps
- The warp must not move pixels outside the character's layer. Pin the bbox boundary.
- Shadow: warp the shadow layer with a scale derived from the overall height change only; don't try to warp it precisely.
- When a control point has confidence 0 on a frame (occluded), use its interpolated position but weight it lower in the warp.
- Keep `scale` and `proportions` composable: `edit.json` applies operations in order, and the second operation receives the first's output layers and the *same* context. Make sure the anchor logic in WP-05 still works on a warped layer (it reads masks from context, so recompute the mask from the warped alpha if the scale op comes second — document which order you recommend).
