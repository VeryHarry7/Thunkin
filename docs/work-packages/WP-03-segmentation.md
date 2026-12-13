# WP-03 — Character segmentation and mask tracking

Phase 1 · Effort L · Risk **High** · GPU optional · Depends on: WP-00 (WP-01 for tests) · Unblocks: WP-04, WP-05

## Goal
From a few user clicks on one or more frames, produce a mask of the character on every frame of the shot, plus optional shadow and occluder masks. This is the riskiest package in Phase 1: everything downstream is only as good as these masks.

## Read first
`ARCHITECTURE.md` §3.3, §5 (`Segmenter`), `EVALUATION.md` segmentation targets, `DECISIONS.md` D14 (model choice and licensing).

## Deliverables
1. `thunkin/segment/` with at least two backends:
   - `colorkey`: a **fixture-only** CPU backend (flood/connected-component on the clicked color cluster with temporal propagation by overlap). Its job is to make CI and downstream tests independent of model weights. It must hit targets on F01–F05, F09; F06 may be exempt (document it).
   - A real promptable video segmentation backend (SAM-2 family or a current successor; survey first, check the license). Must run on CPU for 640×360 fixtures even if slowly (document the time), and on GPU when available via a `device` kwarg.
2. Propagation from **multiple prompt frames**: prompts on frame 12 and corrective prompts on frame 60 must both be honored. Implement as: propagate from each prompted frame bidirectionally, merge by nearest prompted frame, and document the merge rule.
3. Shadow and occluder masks via the same backend, driven by `prompts.json` `shadow` and `occluders` entries, written to their contract directories.
4. Post-processing, applied to all backends: fill holes smaller than N px, remove components smaller than M px not connected to the main one, temporal median filter of 3 frames on the mask to kill one-frame flicker (make it optional, measure whether it helps IoU on fixtures).
5. `thunkin segment run <project> --shot s001 --char c1 [--backend] [--device]` and `thunkin segment add-click <project> --shot --char --frame --x --y --label --kind character|shadow|occluder:<id>` which appends to `prompts.json` and re-runs.
6. Preview: `thunkin segment preview <project> --shot --char --out preview.mp4` renders the mask as a colored overlay so the user can confirm (U2).
7. Integration tests against the targets; a contract test; a test proving corrective clicks on a second frame change the result on F09.
8. README: backends, licenses, measured IoU and wall time per fixture per backend per device, known failure modes.

## Acceptance
`EVALUATION.md` segmentation targets met by the real backend on CPU on all listed fixtures, and by `colorkey` on its listed fixtures. Wall time per fixture recorded.

## Notes and traps
- Masks must exist for **every** frame of the shot, zero when the character is absent (F03 full occlusion). A missing file is a contract violation.
- Coordinates in prompts are full-resolution; if you downscale for the model, scale prompts in and masks out, and check for off-by-one at the border.
- The shadow is usually a soft gradient; a hard mask at 50% opacity threshold is fine, but make the threshold a parameter.
- Don't spend the session on the fanciest model. One solid backend that meets targets plus `colorkey` for CI is the deliverable; note stronger candidates for later in the README.
- If the real backend can't meet the F06 (thin limbs) target, ship anyway and report the number honestly; F06 is the canary for Phase 1 real-clip quality.
