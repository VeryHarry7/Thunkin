# WP-05 — Scale transform with anchors and temporal smoothing

Phase 1 · Effort M · Risk Medium · GPU no · Depends on: WP-01, WP-03, WP-04 · Unblocks: WP-06, WP-07

## Goal
Lift the character and shadow into RGBA layers and apply a uniform scale around a temporally stable anchor, exactly as specified in `ARCHITECTURE.md` §6.

## Deliverables
1. `thunkin/transform/layers.py`: `extract_layers(project, shot, char)` — builds the cropped RGBA `layers/character` and `layers/shadow` from source frames and masks, with alpha from the hard mask (the compositor feathers later). Writes `index.json`.
2. `thunkin/transform/anchor.py`: `feet`, `centroid`, `point` anchor computation with the smoothing rules from §6, including the frame-edge clamp and warning. Pure functions over the mask dict; unit-tested on synthetic mask sequences and on F05/F07 GT.
3. `thunkin/transform/scale.py`: `ScaleTransform(LayerTransform)` using an affine warp (OpenCV `warpAffine` with Lanczos for enlargement, area for reduction) on a full-frame canvas. Deterministic.
4. Resampling quality: for factors > 1.0, optionally upscale the cropped layer with a line-art-friendly method before placement (try OpenCV's EDSR/other `dnn_superres` models only if their weights are small and licensed permissively; otherwise Lanczos). Measure and document; don't gold-plate.
5. `thunkin transform run <project> --shot --char --edit e001` reading `edit.json`, writing `transformed/character` and `transformed/shadow` as full-frame RGBA.
6. Integration tests: `scale_accuracy`, `anchor_jitter`, `ground_contact_error` targets on the fixtures listed in `EVALUATION.md`; a test that F07 logs the frame-edge warning; a test that `point` anchor with the GT anchor on F05 gives `ground_contact_error ≤ 1.5` while `feet` on F05 does not float the character during the jump by more than the smoothing allows (document the observed number).
7. README: anchor semantics in user terms, when to use which mode, line-weight limitation.

## Acceptance
Targets met; unknown operation types raise `ContractError`.

## Notes and traps
- Scale about the anchor in **source** coordinates, then the canvas is the full frame; don't scale the crop and then guess where it goes.
- A character scaled by 2.0 may extend past the top of the frame. Clip; don't shift.
- Measure `scale_accuracy` from the transformed layer's alpha bbox vs the original mask bbox, per frame, which is exactly what the harness does, so you can catch sub-pixel drift early.
- The shadow should scale about the same anchor so it stays attached to the feet.
