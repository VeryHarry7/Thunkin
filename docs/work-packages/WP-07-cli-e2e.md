# WP-07 — CLI, end-to-end run, re-run semantics, Phase 1 evaluation

Phase 1 · Effort M · Risk Low · GPU no · Depends on: WP-02–WP-06, WP-12 · Unblocks: M1, WP-08, WP-10, WP-13

## Goal
Make the whole Phase 1 pipeline usable from one command and prove it on the fixtures and the lead's real clips.

## Deliverables
1. `thunkin run <video> <project> --click <frame>:<x>:<y> [--shadow-click ...] [--occluder-click o1:<frame>:<x>:<y>] --scale 1.4 [--anchor feet|centroid|point:<frame>:<x>:<y>] [--shot s001|all] [--backends ...] [--preview]`: runs every stage in order, skipping stages whose outputs exist and whose inputs' hashes haven't changed (write a small `stage_state.json` with input hashes under `logs/`). `--force <stage>` reruns from that stage. `--preview` runs at half resolution into a sibling project and renders a quick MP4.
2. Per-stage subcommands all wired and documented; `thunkin --help` reads as a user guide.
3. First-run message with the licensing stance (PRD §9), shown once and recorded in `$THUNKIN_CACHE/first_run`.
4. `thunkin status <project>`: which stages are done per shot/char/edit, with timings.
5. `tests/integration/test_e2e.py`: full `run` on F01 (scale 0.5 and 1.6), F03, F04, F05 (`point` anchor), F08 (`--shot all` with one click per shot) with CPU backends; asserts the full metric set and total wall time ≤ the budget.
6. Enforce the PRD §6.1 input rules in `thunkin init` / `run`: refuse clips over 60 s with a clear message, downscale inputs above 1920×1080 with a warning, accept a directory of PNG frames plus `--fps`. (Deferred from WP-00.)
7. `scripts/real_clip_eval.sh`: takes a directory of local clips and a clicks file, runs the pipeline, writes comparison renders and a report skeleton for the lead to fill in with 1–5 ratings (`docs/evaluation-log.md` entry format from WP-12).
8. `docs/USER_GUIDE.md`: a short walkthrough with the fixture clip as the example, including how to fix a bad mask with corrective clicks and when to use each anchor mode.

## Acceptance
- E2E test passes within the time budget on CI.
- Lead runs `real_clip_eval.sh` on their clips and records a median ≥ 3 in `docs/evaluation-log.md` → M1.

## Notes and traps
- Re-run semantics are what make iteration tolerable: changing `--scale` must not re-run segmentation or the plate. Test this explicitly (timing of the second run).
- Error messages for user mistakes (click outside frame, clip too long, no ffmpeg) are part of this package. Try each.
- Don't build a UI here; WP-13 does.
