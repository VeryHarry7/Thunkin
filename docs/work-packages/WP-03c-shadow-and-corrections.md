# WP-03c — Shadow selection that works with `sam2`, and corrective clicks after a one-click start

Phase 1 · Effort M · Risk Medium · GPU optional · Depends on: WP-03b, WP-12c · Blocks: nothing hard; improves M1

## Why this exists
WP-03b made `sam2` select the whole character from one click, and M1 is signed off with `sam2` (D17). Its handoff left two gaps that real clips will expose:
1. **Shadows.** `sam2` scores 0.115 IoU on the F04 shadow (and 0.0127 when one-click expansion is applied: it picked the floor). `colorkey` gets 0.596, but `colorkey` is fixture-only. A bad shadow mask leaves the original shadow in the plate and multiplies a wrong patch at the new size. The harness does not measure shadows at all, so neither number is guarded.
2. **Corrective clicks.** After a one-click start, a negative click on a later frame did not remove the head (`test_sam2_corrective_clicks_after_one_click`, non-strict xfail). The cause is unknown: it may be the test (the head really is part of the object) or a loss of corrective power when propagation is seeded with a mask prompt.

## Read first
`docs/handoffs/WP-03b.md` (Known gaps and "Resume here"), `docs/handoffs/WP-03.md`, `thunkin/segment/README.md`, `thunkin/segment/sam2.py`, `thunkin/segment/expand.py`, `thunkin/segment/stage.py`, `thunkin/eval/` (how a metric and its target are added), `ARCHITECTURE.md` §3.3, §5 and §7, `EVALUATION.md` §3–4, `DECISIONS.md` D14, D17, D19.

## Deliverables
1. **Shadow metric.** Add `shadow_iou` to the harness (segment stage): IoU of the shadow mask against `gt/masks/shadow`, skipping frames where both are empty. Target in `targets.yaml` and EVALUATION §4: F04 ≥ 0.60 (provisional; colorkey's 0.596 is the reference). GT-as-output must score 1.0. Report it for every fixture with a GT shadow.
2. **A shadow method that does not depend on `colorkey`.** Evaluate at least two and keep the best as the default for `sam2` runs. Candidates:
   - a shadow prompt derived from the character: a box below and beside the character's feet on the prompt frame, given to SAM 2 with the user's shadow click;
   - a photometric method: pixels near the character's feet whose colour is a near-constant multiplicative darkening of the local background (estimated from a temporal median, or from neighbouring frames where the character has moved), hardened to 0/255 and cleaned morphologically;
   - a combination (SAM 2 proposal, filtered by the darkening test).
   Shadows may be soft; the mask must stay hard 0/255 (ARCHITECTURE §2). Precision matters more than recall: a mask that spills onto floor texture is multiplied into the composite.
3. **Where it runs.** If the method needs the background, decide whether it belongs in the segment stage (temporal median of source frames) or as a refinement after the plate. Changing stage order or adding a stage is a contract change: avoid it unless the measured gain is large, and if you make it, update ARCHITECTURE in the same PR.
4. **Corrective clicks.** Follow the WP-03b "Resume here": run the failing test with `one_click="off"`, and WP-03's F09 corrective test with `backend="sam2"`. Find out whether a later-frame negative click works after a mask-prompt start. If it does not, fix it (for example, re-prompt that frame with the current mask minus the clicked component, or re-seed propagation from the corrected frame). If the test is wrong, rewrite it to a case that is unambiguous (for example, a negative click on a second figure the expansion wrongly included) and say why. Do not delete it.
5. **Fixture run.** Extend `scripts/segment_fixture_eval.py` with the shadow rows; run on F04 (all frames) and F01 (to check no shadow appears where there is none). Manual, not CI. Record the numbers in the README and the handoff.
6. **CI.** Unit tests for any non-ML shadow logic on small synthetic images. ML tests skip cleanly without torch or weights. `make test` stays within its budget.

## Acceptance
- `shadow_iou` exists, is in `targets.yaml`, and GT-as-output scores 1.0.
- A `sam2`-path shadow method measured on F04 against the target, with numbers. Met, or the gap stated with evidence.
- The corrective-click question answered with a test that passes, or a precise statement of what fails and why.
- Full `make test` run in a torch-free venv and reported.

## Notes and traps
- Do not tune or change `colorkey`, and do not move targets other than adding `shadow_iou`.
- The photometric method must not depend on fixture-specific colours. Real shadows are often painted as a flat darker shape, not a physical darkening; say how the method would behave on one.
- CPU time for `sam2` is 2–3.5 s per frame on fixtures; budget the runs and say what you skipped.
- `selfcheck` in `tests/integration/test_eval_harness.py` holds `Path`s, not `Project`s (`Path.root` is `/`).
