# WP-12 — Evaluation harness and reports

Phase 0 · Effort M · Risk Low · GPU no · Depends on: WP-01 · Unblocks: integration tests in WP-03 onward (those packages can start with their own ad-hoc metric calls, then switch)

## Goal
Implement every metric in `EVALUATION.md` §3 as tested, documented functions; a runner that evaluates a project directory against its `gt/`; a Markdown report with pass/fail against the §4 targets; contact sheets; and the evaluation log format for the lead's real-clip ratings.

## Deliverables
1. `thunkin/eval/metrics.py`: every metric from §3, each with the formula in its docstring and a unit test with a hand-computable case (e.g. two 4×4 masks with known IoU; a plate with a known PSNR).
2. `thunkin/eval/targets.py`: the §4 table as data (stage, metric, fixture ids, comparator, threshold), loaded from `thunkin/eval/targets.yaml` so changing a target is a reviewed diff.
3. `thunkin/eval/runner.py`: `evaluate(project_dir, stages=[...]) -> Report`, discovering what outputs exist and computing the applicable metrics against `gt/`; tolerant of missing stages (reports "not run").
4. `thunkin eval run --fixtures <dir>|all --out reports/<date>.md` and `thunkin eval sheet` producing the contact sheets from `EVALUATION.md` §6.
5. `thunkin.eval.assert_targets(report, stage)` for integration tests to call, which raises with a readable table of failures.
6. `docs/evaluation-log.md` created with the entry format: date, milestone, commit, machine, per-clip table (sha256 prefix, description, edit params, score 1–5, notes), median.
7. Unit tests for every metric; an integration test that runs the harness on a fixture with *GT copied in as outputs* and verifies every metric reports perfect scores (this catches orientation/indexing bugs in the harness itself).

## Acceptance
Harness runs on all fixtures; the GT-as-output test is perfect across the board; report renders.

## Notes
- `plate_psnr` is computed only inside the dilated hole that the plate stage recorded under `cache/`; if it's absent, fall back to dilating the GT mask by 6 px and say so in the report.
- `untouched_identity` compares against `source/frames`, byte for byte, outside the union of all dilated holes and transformed-layer alpha. Define "composite region" in one function and reuse it everywhere.
- Keep the harness free of torch.
