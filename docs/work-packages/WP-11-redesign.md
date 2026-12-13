# WP-11 — Body redesign from an approved keyframe

Phase 4 · Effort XL · Risk **Very high** · GPU **required** · Depends on: M3 signed off · Unblocks: M4

Do not start until `docs/evaluation-log.md` has an M3 entry. This package has checkpoints; each is a separate PR.

## Goal
Let the user redesign the character's body (body type, gender presentation, build) from a prompt and/or reference image: the tool produces a redesigned keyframe for approval, then regenerates the character layer on every frame to match that keyframe while following the original motion. Quality will be lower than Phases 1–2; the deliverable includes an honest account of where it stands.

## Read first
PRD §6.5 (`redesign`), §9; `ARCHITECTURE.md` §3.5 (`redesign` op), §5; WP-10's safety layer (mandatory, already wired).

## Checkpoint A — Keyframe redesign (one PR)
1. `thunkin redesign keyframe <project> --shot --char --frame 12 --prompt "..." [--reference ref.png] --out edits/e001/reference.png`: image-to-image on the character layer of one frame, conditioned on the original's line art/pose (edge or pose control), producing a redesigned character on transparent background at source resolution. Runs through the prompt filter first and the output check after.
2. Several candidates (`--n 4`) rendered to a contact sheet; the user picks one and it becomes `reference.png`.
3. Measured: style drift metrics from WP-10 against the original layer; a human look.

## Checkpoint B — Propagation (one PR)
4. `RedesignTransform(LayerTransform)`: regenerates the character layer for each frame conditioned on (a) the approved reference (identity/appearance), (b) the original frame's motion signal — line art, or tracked control points rendered as a skeleton, or both — and (c) temporal context. Survey current reference-conditioned video generation / video-to-video models with masking; pick on license, VRAM, and measured temporal consistency on F10 and F01.
5. Alpha: the generated layer needs a matte. Generate on a flat chroma background and key it, or use a model that emits alpha; measure edge quality against the original mask's boundary F.
6. Composite via WP-06 unchanged; optional WP-10 cleanup after.

## Checkpoint C — Evaluation and docs (one PR)
7. On fixtures: a "redesign" that is a known deterministic change (e.g. prompt the figure into a broader build) and measure: temporal flicker inside the region, identity consistency to the reference (feature-embedding cosine, document the embedder), motion fidelity (control points re-tracked on the output vs original, px error).
8. Real clips via the lead; record ratings with no target.
9. README: what works, what doesn't, VRAM/time per second, and a frank recommendation on whether to expose this in the UI by default.

## Acceptance
All checkpoints merged; safety layer verified end-to-end (a refused prompt produces no output files); metrics reported; M4 entry in the evaluation log.

## Notes and traps
- Motion fidelity matters more than beauty. A redesigned character that doesn't walk in step with the original is useless; measure it.
- Expect to need per-style adapters (LoRAs) for real shows. Don't train any in this package; note it as follow-up with the evidence.
- Keep the reference-approval step; a fully automatic path is tempting but gives the user no control over what "broader build" means.
- Everything here goes through the safety layer from WP-10 and cannot be bypassed. If a model's own safety checker is weaker than ours, ours still runs.
