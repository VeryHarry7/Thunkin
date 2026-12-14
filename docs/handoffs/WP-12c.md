# Handoff report — WP-12c plate-ghost and occluder-spill metrics (closes O7 as D18, O11 as D19)

## Status
**complete with gaps**: both metrics, runner rows, targets, docs and proof tests are written and `make lint` passes. The new and touched tests had not finished running when I was told to wrap up (the machine was shared with a heavy competing job), so they are unverified as a suite; the full `make test` was not run. Every number below was measured with a script before the tests were written.

## What was built
- `thunkin/eval/metrics.py`: `plate_outside_hole_residual` (4 px band) and `occluder_spill` (3 px dilation), formulas in docstrings — done.
- `thunkin/eval/runner.py`: plate row (recorded hole, FALLBACK note as other plate rows) and segment row per occluder in GT with predicted masks — done.
- `targets.yaml` and EVALUATION §3/§4: residual ≤ 1.0 on F01, F06; spill ≤ 0.001 on F03 — done.
- Tests — written, not confirmed passing: hand-computed unit tests (`tests/unit/test_metrics.py`, passed 25/25 earlier); GT-as-output and synthetic-spill tests (`test_eval_harness.py`); ghost proof and F06 (`test_plate.py`); strict xfail `test_colorkey_f03_occluder_spill` (`test_segment_fixtures.py`).
- DECISIONS: O7, O11 removed, D18, D19 added; `thunkin/eval/README.md` updated.

## Backends added
none

## Measured results
| Metric | Fixture(s) | Target | Measured | Pass |
|---|---|---|---|---|
| plate_outside_hole_residual, margin 0 | F01 | ≤ 1.0 | 3.989 (plate_psnr 100.0) | no (ghost caught) |
| plate_outside_hole_residual, margin 6 | F01 | ≤ 1.0 | 0.0 | yes |
| plate_outside_hole_residual, margin 0 / 6 | F06 | ≤ 1.0 | 1.827 / 0.0 | no / yes |
| plate_outside_hole_residual, end to end (lossy mp4), margin 6 | F01 | ≤ 1.0 | 2.2636 | no |
| occluder_spill, GT as output | F03 | ≤ 0.001 | 0.0 (asserted) | yes |
| occluder_spill, synthetic 40x120 rectangle | F03 | ≤ 0.001 | 0.0208 (4800 / 230400, asserted) | no (caught) |
| occluder_spill, colorkey default prompts | F03 | ≤ 0.001 | 0.1077 | no (strict xfail) |

## Contract changes
none

## Known gaps
- Tests not confirmed as a run: `test_eval_harness.py`, `test_plate.py`, `test_segment_fixtures.py`, `test_e2e.py` F01/F03 edits. Full `make test` not run.
- End to end F01 reads 2.26 on the residual because the plate is built from the lossy `clip.mp4` against lossless GT, so the 1.0 target cannot hold there; I made the F01 e2e test skip that row (`skip_metrics`) instead of changing the target. The F03 e2e test skips `occluder_spill` for colorkey (D17/D19).
- Existing tests edited out of necessity (new rows appear): `test_missing_outputs_report_not_run_not_perfect` expects the extra NOT_RUN row; the GT-as-output `want` dict gained two metrics; the F03 case of `test_colorkey_meets_segment_targets` filters out the spill row.
- colorkey was not tuned.

## Decisions made inside the package
Band = elliptical dilation of the hole minus the hole; spill allowed region = elliptical dilation of GT occluder; empty-GT frames count all predicted pixels as spill.

## Suggestions for the planning docs
Decide whether the 1.0 residual target should be relaxed or measured against the decoded clip for end-to-end runs.

## How to verify
`make lint`; `pytest tests/unit/test_metrics.py tests/integration/test_eval_harness.py tests/integration/test_plate.py tests/integration/test_segment_fixtures.py tests/integration/test_e2e.py -k "f01 or f03 or F03 or ghost or spill or residual or selfcheck or gt_as"`.

## Next package notes
Resume by running the tests above and fixing any failure; then the full `make test`.
