# WP-02 — Shot detection

Phase 1 · Effort S · Risk Low · GPU no · Depends on: WP-00 · Unblocks: WP-07

## Goal
Split the source into shots at hard cuts, write `shots/<id>/shot.json` for each, and let users override.

## Deliverables
1. `thunkin/shots/` with `ShotDetector` backends: `histogram` (own implementation: HSV histogram difference with adaptive threshold, no new dependency) and `pyscenedetect` (wrapping PySceneDetect's content detector, optional dependency).
2. `thunkin shots detect <project> [--backend] [--min-shot-frames 12] [--override 0,96,200]`: writes `shot.json` per shot with `camera: "unknown"`, updates `manifest.shots`.
3. Integration test on F08 (`shot_boundary_f1 == 1.0`) and on F01–F07 (exactly one shot each — no false cuts on fast motion, pans or full occlusion).
4. README with known limitations (dissolves, flashes).

## Acceptance
Targets in `EVALUATION.md` §4 for `shots`. Both backends pass on fixtures; `histogram` runs in CI.

## Notes
- Prefer a false negative (missed cut) over a false positive (spurious cut) when tuning; a missed cut gives a bad mask in one shot, a spurious cut makes the user click twice.
- A cut between frames `k-1` and `k` means the new shot starts at `k`.
