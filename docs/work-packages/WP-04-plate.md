# WP-04 — Clean background plate

Phase 1 · Effort L · Risk Medium · GPU optional · Depends on: WP-01, WP-03 · Unblocks: WP-05, WP-06

## Goal
Produce a background plate for every frame with the character (and shadow) removed and the hole filled convincingly. Prefer reconstruction from other frames where the background is actually visible; inpaint only what was never seen.

## Read first
`ARCHITECTURE.md` §5 (`PlateBuilder`), `EVALUATION.md` plate targets, `DECISIONS.md` D14.

## Deliverables
1. Camera analysis `thunkin/plate/camera.py`: classify the shot as `static` / `pan` / `other` by estimating a global translation per frame (phase correlation or sparse feature tracking on the non-masked region). Writes `camera` into `shot.json` and the per-frame offsets into `cache/`.
2. Backends:
   - `median`: for `static` shots, the temporal median of each pixel over frames where it's **not** masked. Pure numpy. Fills whatever the character never covered with a fallback (below).
   - `aligned_median`: for `pan` shots, the same after aligning frames with the estimated offsets, producing a wide mosaic plate and re-cropping per frame.
   - `telea`: OpenCV inpainting per frame as the CPU fallback for pixels never revealed. Expect it to be mediocre; it's the floor.
   - A flow-/diffusion-based video inpainting backend (ProPainter-class or a current successor; check license) as the quality option, GPU-preferred, CPU-capable at fixture resolution.
   - `composite` strategy `median+<fallback>`: reconstruction first, inpaint only the residual never-seen region. This is the default.
3. Hole handling: the caller passes `character ∪ shadow` masks; the plate builder dilates by `margin_px` (default 6) to cover anti-aliased edges and outline bleed, and records the dilated hole mask under `cache/` for the eval harness.
4. `thunkin plate build <project> --shot --char [--backend] [--margin-px]` and `thunkin plate preview ... --out plate.mp4`.
5. Integration tests: `plate_psnr` and `plate_temporal_flicker` targets on F01, F02, F04; contract test that pixels outside the dilated hole are bit-identical to the source.
6. README with measured PSNR per backend per fixture and an honest paragraph on what happens when the background is never revealed (F07-style shots where the figure barely moves).

## Acceptance
`EVALUATION.md` plate targets with the default strategy on CPU.

## Notes and traps
- The `median` approach is the secret weapon for animation: backgrounds are usually static paintings. Make it excellent before touching generative inpainting.
- Median over frames must ignore masked pixels per-frame (use a masked array or count accumulation), not include them.
- Outline bleed: dark anti-aliased outline pixels sit *outside* the hard mask. If `margin_px` is too small you'll see a ghost outline in the plate; the F01 PSNR test will catch it, but look at the contact sheet too.
- For pans, sub-pixel alignment matters for PSNR; integer offsets will plateau around 28 dB. Try sub-pixel refinement if time allows, and report what you got.
