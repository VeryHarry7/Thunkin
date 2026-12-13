# WP-11 — Prompted character regeneration

Phase 3 · Effort XL · Risk **Very high** · GPU remote (via WP-10) · Depends on: M1 signed off, WP-10 (M2), WP-09 · Unblocks: M3

This package has checkpoints; each is a separate PR. Do not start until `docs/evaluation-log.md` has an M1 entry and WP-10 is merged.

## Goal
A user selects a character, types a change ("age this character by 30 years", "make them more muscular"), approves a preview frame of the changed character, and gets the whole shot back with the character regenerated to match: same motion, same timing, consistent across frames, with everything outside the character untouched.

## Read first
PRD §2 (end goal), §6.5, §9; `DECISIONS.md` D1, D14, D20–D22; `ARCHITECTURE.md` §2, §3.5, §5, §7; handoffs for WP-03/03b (masks), WP-04 (plate), WP-06 (compositor), WP-07 (orchestration, `stage_state.json`), WP-09 (skeleton), WP-10 (remote jobs); `thunkin/remote/README.md`.

## Shape of the solution
Regeneration is a `LayerTransform` (`transform`/`regenerate`) that produces full-frame RGBA character layers, so WP-06 composites it unchanged. Inputs per frame: the original character crop, its mask, the WP-09 skeleton if available, and the line art or depth of the crop. Shared inputs: the approved reference image and the prompt. The heavy work runs remotely through WP-10.

## Checkpoint A — Preview frame (one PR)
1. **Prompt handling.** The prompt is used as text conditioning. Add a small parser that recognises a few structured intents worth making explicit to the model (age delta in years, build: more/less muscular, heavier/thinner) and passes them as parameters alongside the free text. Keep it simple; an LLM-based parser is optional and must fall back to passing the raw prompt.
2. **Minimal prompt guard** (DECISIONS D21): a rule list that refuses explicitly sexual or nudity prompts before any job is sent. It must not trigger on ordinary prompts; test with a list of everyday prompts that must pass.
3. **Preview:** `thunkin regenerate preview <project> --shot --char --prompt "..." [--frame N] [--n 4] [--seed S]` picks a clear frame (largest, least-occluded mask if `--frame` is not given), sends the crop to an image-editing model on the remote GPU, and returns N candidates as RGBA on transparent background at source resolution, plus a contact sheet. The user picks one; `thunkin regenerate approve --pick k` stores it as `edits/<id>/reference.png` and records the prompt and seed in `edit.json` (`{"type": "regenerate", "prompt", "reference_image", "reference_frame", "seed", "strength"}` — extend the schema).
4. **Model choice** (D14): survey current image-editing models suited to stylized/animated characters, with commercial-use-compatible licenses, that can (a) keep the character's identity and art style and (b) apply age/build changes from text. Prefer models that accept a structural control (line art, pose) so the preview keeps the original pose. Record license, VRAM, cost per image.
5. Measured on fixtures and the lead's real clips: candidates per minute, cost per preview, and a human look. Report honestly.

## Checkpoint B — Whole-shot regeneration (one PR)
6. `RegenerateTransform`: for every frame, regenerate the character conditioned on (a) the approved reference for appearance and identity, (b) the original frame's motion signal — line art and/or the WP-09 skeleton, and (c) temporal context so frames agree. Survey reference-conditioned video generation / video-to-video models; prefer ones with native temporal consistency over per-frame image edits plus smoothing. Batch frames per remote job to amortise cold starts; cache per chunk via WP-10 hashes.
7. **Matte:** the regenerated character needs alpha. Either generate on a flat key colour and key it, or use a model that outputs alpha, or run segmentation (sam2) on the generated frames. Measure edge quality (boundary F vs the original mask where silhouettes should match).
8. **Silhouette changes are allowed.** The plate covers the original silhouette; composite the new layer over it. Where the new character is larger, it covers more background; where smaller, plate shows through. Occluders are still re-layered on top.
9. `thunkin regenerate run <project> --shot|--all --edit e001` (or via `thunkin run --prompt "..."`, which stops after the preview and asks for approval unless `--auto-approve` is passed). Show a cost and time estimate before starting; respect `--max-usd`.

## Checkpoint C — Evaluation and docs (one PR)
10. Metrics, added to the harness:
    - **Motion fidelity:** re-track the WP-09 skeleton on the regenerated layers and compare to the original track (px error per joint), on F10 and real clips.
    - **Temporal stability:** mean frame-to-frame change inside the character region, relative to the original's.
    - **Identity consistency:** similarity of each frame's character to the reference (document the image embedder used and its license).
    - **Untouched outside:** `untouched_identity` must stay 1.0.
11. Real clips via the lead, rated 1–5 per clip for: did the requested change happen, does it still look like the same character, does it move like the original, flicker. No pass target; record honestly.
12. README: what works, what doesn't, cost and time per second of footage, recommended prompts.

## Acceptance
All checkpoints merged; "age by 30 years" and "more muscular" demonstrated on at least two real clips; metrics and ratings recorded in `docs/evaluation-log.md`; cost per second of footage reported.

## Notes and traps
- Motion fidelity matters more than beauty. A regenerated character that doesn't move in step with the original is unusable. Measure it from the first checkpoint B run.
- Faces are the hardest part of aging: expressions and mouth shapes must survive. Check dialogue shots specifically.
- Expect style drift on real shows. Per-style adapters (LoRAs) are a likely follow-up; don't train any here, but record the evidence for needing them.
- Keep the approve-a-reference step. It is what lets the user control what "older" means before paying for a whole shot.
- Never send more than the job needs to the remote provider: crops, masks, skeleton, reference, prompt.
