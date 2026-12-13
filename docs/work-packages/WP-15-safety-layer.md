> **Status: deferred** (DECISIONS D21). Originally WP-10. The safety deliverables become a hard requirement before the tool is shared with anyone or deployed. The generative cleanup pass deliverables are deferred until after M3 and may be dropped if regeneration (WP-11) makes them unnecessary. WP-11 already ships a minimal prompt guard; this package replaces it with the full layer.

# WP-15 — Full safety layer (and deferred generative cleanup pass)

Phase 3 · Effort L · Risk High · GPU **required** · Depends on: M1 signed off · Unblocks: WP-11, M3

Do not start until `docs/evaluation-log.md` has an M1 entry.

## Goal
A low-strength, mask-restricted video diffusion pass over the edited region that fixes seams, line weight and resampling softness while leaving everything outside the region untouched — plus the safety layer required before any generative capability ships.

## Read first
PRD §9 in full, `ARCHITECTURE.md` §5 (`Cleaner`), `DECISIONS.md` D12, D14.

## Deliverables — safety (do these first)
1. `thunkin/safety/prompt_filter.py`: refuses prompts (for this and any later generative stage) that request sexual content, nudity, or sexualizing body edits, and refuses any body-edit prompt that references minors or child-coded characters in combination with such content. Deterministic rule layer (keyword and pattern lists, maintained in a data file) plus an optional classifier hook. Returns a structured refusal with a reason category; the CLI prints a plain, non-judgmental message. Unit tests with a maintained list of allowed and refused prompt examples; the refused list is never trimmed to make a feature work.
2. `thunkin/safety/output_check.py`: runs an image classifier for sexual content on the generated character layer (sampled frames + any frame flagged by a cheap skin-tone/nudity heuristic); on a positive, the job is aborted, outputs are not written, and the reason is logged. Pick a permissively licensed classifier; document its measured false-positive rate on the fixtures (should be ~0) and note that false positives are acceptable, false negatives are not.
3. Both are wired into `Cleaner` and into the contract for WP-11, and cannot be disabled by a CLI flag. There is no `--unsafe`.

## Deliverables — cleanup
4. `thunkin/cleanup/` with a `diffusion` backend: masked video-to-video or image-to-image-with-temporal-consistency over the dilated composite region, strength 0.2–0.5, conditioned on the composite itself (and optionally the line art of the composite via an edge-control adapter) so it refines rather than reinvents. Survey current models; choose on license, VRAM ≤ 24 GB, and measured flicker. Document alternatives evaluated.
5. Region discipline: pixels outside the region are copied from the input; the `untouched_identity` test is mandatory here too.
6. Style preservation: measure color histogram drift and edge-density drift inside the region before vs after; add tests that fail if drift exceeds documented bounds on the fixtures.
7. `thunkin cleanup run <project> --shot --char --edit --strength 0.3`; `apply_cleanup: true` in `edit.json` makes `run` include it.
8. `tests/gpu/test_cleanup.py` (manual, reported), `tests/unit` for safety.
9. README: measured results on fixtures and on the lead's real clips (via the lead), VRAM and time per second of footage, and an honest "when it makes things worse" section.

## Acceptance
Safety tests pass in CI. Cleanup measured on GPU; `untouched_identity == 1.0`; M3 real-clip rating recorded with the cleanup on vs off.

## Notes and traps
- The cleanup region is small and the strength is low on purpose. If the only way to fix line weight is strength 0.7, the answer is "line weight isn't fixed yet", not strength 0.7.
- Temporal flicker from per-frame diffusion is the expected failure; prefer a model with native temporal attention over per-frame models plus post-hoc smoothing, and measure `plate_temporal_flicker`-style flicker inside the region.
- Safety filters apply to *prompts and outputs of generative stages*. Phases 1–2 have no prompts and generate nothing; don't bolt the filter onto them.
