# WP-06 — Compositor, occluders, render, provenance

Phase 1 · Effort M · Risk Low · GPU no · Depends on: WP-04, WP-05 (can start against the contract using fixture outputs) · Unblocks: WP-07

## Goal
Put the transformed layers back onto the clean plate, restore occluders on top, feather edges without halos, and render the final video (plus a comparison) with provenance metadata.

## Deliverables
1. `thunkin/composite/compositor.py` implementing `ARCHITECTURE.md` §7 exactly: plate → shadow (multiply) → character (feathered over) → occluders (from the source frame). Feather rule: Gaussian-blurred alpha clamped to 255 inside the eroded hard mask.
2. Shadow darkness: estimated per shot from the source (mean luminance ratio of shadow region vs the plate in the same region), parameterizable in `edit.json` later.
3. `thunkin composite run <project> --shot --char --edit` → `composite/%06d.png`.
4. `thunkin/render/`: `thunkin render <project> --edit e001 [--compare]` assembles all frames (edited shots from the edit, others from source), muxes the original audio, writes `output/<edit>.mp4` and optionally a side-by-side `_compare.mp4` with a 1 px divider and labels. Writes the provenance metadata tag via `io.ffmpeg.encode`.
5. Encoding defaults: same fps; H.264 CRF 16 (or ProRes/`-c:v copy` where lossless passthrough of untouched shots is feasible — document what you chose and why). Resolution unchanged.
6. Integration tests: `untouched_identity == 1.0` on all fixtures (composite of an identity scale must equal the source outside the dilated hole; and must equal the source within one gray level inside the hole for factor 1.0 except within 2 px of the hard-mask boundary, where anti-aliased outline pixels below 50% coverage are lost to the plate (measured max 78–83 levels there on F01); report the measured max diff. A soft matte from segmentation would remove this exception); `occluder_integrity` on F03; a halo test on F01 (no pixel in a 3 px band outside the feathered edge differs from the plate by more than 2 levels on a flat region).
7. README with the layering diagram and the limitation list (eyelines, contact, line weight).

## Acceptance
Targets met; render plays, audio in sync (test by comparing stream durations from `probe`).

## Notes and traps
- Occluders are copied from the **source** frame, not the plate, so they keep their original anti-aliased edges against whatever was behind them originally. That introduces a subtle inconsistency when the character is much bigger behind the occluder; accept it and note it.
- Feather radius 2 px default; on 360p fixtures use 1 px or the halo test gets flaky.
- Keep the compositor independent of the transform type: it must work unchanged for Phase 2 warps and Phase 4 regenerated layers.
