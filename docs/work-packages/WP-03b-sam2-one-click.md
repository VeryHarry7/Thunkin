# WP-03b — Make the real segmentation backend work from one click

Phase 1 · Effort M · Risk **High** · GPU optional · Depends on: WP-03 · Blocks: M1 sign-off

## Why this exists
WP-03 shipped two backends. `colorkey` meets the fixture targets but is a fixture-only, colour-matching backend tuned to flat synthetic figures; it will not hold up on real footage. `sam2` (SAM 2.1, Apache-2.0) is the backend meant for real clips, but:
- it was never run on the WP-01 fixtures, so WP-03's acceptance criterion for the real backend is unproven;
- with a single click on a flat-shaded figure it selects only the clicked part (WP-03 measured IoU 0.1286 on its synthetic baseline). One click on the character is the core user story (PRD U2), and every fixture's default `prompts.json` is a single click.

M1 cannot be signed off on real clips until this is fixed.

## Read first
`docs/handoffs/WP-03.md`, `thunkin/segment/README.md`, `thunkin/segment/sam2.py`, `thunkin/segment/colorkey.py`, `ARCHITECTURE.md` §3.3 and §5 (`Segmenter`), `EVALUATION.md` segmentation targets, `DECISIONS.md` D14.

## Deliverables
1. **One-click expansion for `sam2`.** From the user's single positive click, derive a prompt SAM 2 can use to select the whole character on the prompt frame. Evaluate at least two strategies and keep the best, for example:
   - multimask output: request SAM 2's multiple candidate masks for the click and choose the largest plausible one (connected, not touching most of the frame border, not covering more than a set fraction of the frame);
   - box prompt: grow a box from the click (via `colorkey`'s region on that frame, or via the largest multimask candidate) and prompt SAM 2 with the box plus the click;
   - mask prompt: seed SAM 2's video propagation with a mask from the chosen candidate rather than the point.
   Negative clicks and multi-frame corrective clicks from WP-03 must keep working.
2. **Fixture run on CPU.** Run `sam2` (tiny) on F01–F06 and F09 with their default `prompts.json`, through `evaluate(..., stages=["segment"])`. To stay within time, a run may use every frame of F01, F03, F09 and a documented subset elsewhere; report frames used, IoU, boundary F and wall time per fixture. This is a manual run, not CI: put it in `scripts/segment_fixture_eval.py` and record the numbers in the README and handoff.
3. **Targets.** `sam2` should meet the EVALUATION §4 segmentation targets on the fixtures it runs on. If it does not, report the numbers honestly and say which strategy came closest; do not tune `colorkey` or the targets.
4. **Mask stability.** Report the frame-to-frame jitter of the mask's bottom row on F01 for `sam2` (WP-12b showed anchor jitter fails above roughly ±1 px of edge noise on every frame). If it is high, try the WP-03 temporal median post-process and report both.
5. CI: unit tests for the expansion logic using small synthetic masks (no weights needed); tests that need weights skip cleanly without them.
6. README and handoff updated with the measured comparison against `colorkey`.

## Acceptance
`sam2` measured on the fixtures from one default click, with the numbers recorded. Targets met, or the gap stated with evidence and a recommendation.

## Notes and traps
- Weights for SAM 2.1 tiny are small; WP-03 already downloaded them through the proxy. Reuse its cache path.
- CPU time is 1.8–6 s per frame at fixture resolution. Budget the run and say what you skipped.
- Do not make `sam2` depend on `colorkey` for real footage unless the dependency degrades gracefully: on real clips colour-matching may give a poor box, so the multimask strategy is the safer default if it works.
