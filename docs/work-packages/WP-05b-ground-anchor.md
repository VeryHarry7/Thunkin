# WP-05b — A `ground` anchor for characters that travel, jump or have cut-off feet

Phase 1 · Effort S–M · Risk Low · GPU no · Depends on: WP-05, WP-07 · Blocks: nothing hard; closes O9 for M1

## Why this exists
The `point` anchor is a single fixed spot (DECISIONS O9). A character who travels is scaled about that spot for the whole shot, so contact drifts: F05 at ×2.0 gives `ground_contact_error` 18.95 px, F05 end to end gives `anchor_jitter` 4.19 px, and the run warns in pans. The `feet` anchor fails when the feet are below the frame edge (F07: clamped, about 17 px too high at ×1.4). Real clips have both: medium shots with no feet, and characters who walk.

## Read first
`docs/handoffs/WP-05.md` (Known gaps and the "Contract option for travelling characters" suggestion), `docs/handoffs/WP-07.md`, `thunkin/transform/anchor.py`, `thunkin/transform/README.md`, `ARCHITECTURE.md` §3.5 and §6, `EVALUATION.md` §3–4, `docs/USER_GUIDE.md`.

## Deliverables
1. **`anchor: "ground"`.** The anchor's y is a ground row; its x follows the character each frame (the feet x when the feet are visible, otherwise the mask's horizontal centre of mass in its lowest visible band), smoothed as in §6.
   - The ground row comes from `anchor_point[1]` when the user gives it (CLI: a `--ground-y` option or reuse of `--anchor-point`; pick one and document it), otherwise from the median feet row over frames where the feet are visible and the character is on the ground.
   - In a pan (`shot.json` camera `pan`) a fixed row is still wrong if the camera tilts; detect a vertical camera motion if the plate stage already estimates it, otherwise warn as `point` does.
   - When the feet are cut off and no ground row is given, fail with a clear message telling the user to give one. Do not guess.
2. **Contract.** Add `"ground"` to the anchor values in ARCHITECTURE §3.5 and describe it in §6, in the same PR. `point`, `feet` and `centroid` keep their behaviour exactly. Recorded anchors go to `cache/anchors.json` with `"mode": "ground"` so `anchor_jitter` uses them (D16).
3. **Targets, through the harness.** With GT masks and with the e2e pipeline on the colorkey backend:
   - F05 ×1.4 and ×2.0, `ground`: `ground_contact_error` ≤ 1.5 px on frames where the feet touch the ground; `anchor_jitter` ≤ 0.5 px.
   - F07 ×1.4, `ground` with the true floor row given: `ground_contact_error` ≤ 1.5 px against the GT floor row (add the measurement if the harness does not support it for cut-off feet; it currently reports not applicable). `scale_accuracy` unchanged.
   - F01 ×1.4, `ground` with no row given: the same numbers as `feet` within 0.5 px.
4. **CLI and docs.** `thunkin edit ... --anchor ground`, help text, `docs/USER_GUIDE.md` (when to use which anchor, in plain words), `thunkin/transform/README.md`. Close O9 in DECISIONS as a new decision.
5. **Tests.** Unit tests on synthetic mask sequences (travel, jump, cut-off); integration tests for the targets above; an e2e case for F05 and F07 with `ground`. `make test` stays within its budget.

## Acceptance
`ground` implemented to the contract, targets met through the harness (or the gap stated with numbers), existing anchor modes byte-identical on the existing tests, full `make test` reported.

## Notes and traps
- Jumps: the anchor's y stays on the ground row during the jump, so the character's jump height scales with the factor. That is the intended behaviour for `ground` (unlike `feet`, which keeps the jump height). Say so in the user guide.
- Use the recorded anchors for jitter; do not measure on the output mask.
- `selfcheck` in `tests/integration/test_eval_harness.py` holds `Path`s, not `Project`s (`Path.root` is `/`).
