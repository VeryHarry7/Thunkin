# Handoff report — WP-12b anchor_jitter on recorded anchors (resolves O8, closed as D16)

## Status
**complete**: the harness measures `anchor_jitter` on the anchors the transform stage recorded and falls back to the output mask, marked FALLBACK, when they are missing. `make lint` passes and `make test` gives 254 passed, 4 skipped, 2 xfailed.

## What was built
- `thunkin/transform/anchor.py` — done. `AnchorTrack.to_json` now also writes `"anchors": {"<frame>": [x, y] | null}` (smoothed, global frame keys) next to the existing `mode` and raw/smoothed `frames`. `edits/<id>/cache/anchors.json` already existed from WP-05; I extended it rather than replacing it, so nothing that read `frames` breaks.
- `thunkin/io/project.py` — done. `Project.anchors_json_path(shot, char, edit)`. `thunkin/transform/run.py` uses it.
- `thunkin/eval/runner.py` — done. `_recorded_anchor_y` reads the anchors across shots; the jitter row says "anchors: recorded by transform stage", or "FALLBACK (output mask)" with the old computation. The reference is unchanged (`anchor.y − lift_px` where contact is visible). `metrics.py` and `targets.yaml` are untouched.
- Tests (`tests/integration/test_transform.py`) — done. `test_jitter_rows_use_recorded_anchors` (F01 and F05 rows say "recorded"; deleting the file gives FALLBACK) and `test_f01_jitter_with_noisy_masks_measured_on_recorded_anchors`. The existing F01/F05 scale tests pass unchanged.
- Docs — done: EVALUATION §3, ARCHITECTURE §2, DECISIONS (O8 removed, D16 added under Closed), `thunkin/eval/README.md`, `thunkin/transform/README.md`.

## Backends added
none

## Measured results
F01, ×1.4, seeded noise on GT character masks, default smoothing (7-frame median):

| Metric | Fixture(s) | Target | Measured | Pass |
|---|---|---|---|---|
| anchor_jitter, recorded anchors, noise = per frame erode / dilate / leave, 1/3 each (WP-05's model) | F01 | ≤ 0.5 px | 0.459 | yes |
| anchor_jitter, output-mask fallback, same masks | F01 | ≤ 0.5 px | 1.579 | no (old behaviour) |
| anchor_jitter, recorded, every frame eroded or dilated (harsher, not in the test) | F01 | ≤ 0.5 px | 0.787 | no |
| anchor_jitter, fallback, same harsher masks | F01 | ≤ 0.5 px | 2.143 | no |

On noiseless GT masks the F01 and F05 jitter rows pass on recorded anchors. Wall time was not re-measured; nothing in the transform changed except an extra dict in the JSON.

## Contract changes
none. `cache/anchors.json` is not a contract; ARCHITECTURE §2 now lists it among the optional cache outputs the harness reads.

## Known gaps
- The assignment's "±1 px random erode/dilate" is ambiguous. With the harshest reading (every frame shifted by a full pixel in a random direction) the recorded jitter is 0.787 px, above 0.5. The test uses WP-05's model (erode, dilate or leave, 1/3 each). I did not tune this model to pass: it is the one WP-05's numbers came from, so the before/after comparison (1.579 to 0.459) is like for like.
- A 7-frame median cannot absorb ±1 px steps on every frame. If real segmentation looks like the harsher model, WP-03 needs mask stability or the user needs a longer `smoothing_frames`.

## Decisions made inside the package
- Extended the existing anchors.json with an `anchors` key (superset) instead of changing its layout.
- The fallback row stays a measurement (INFO, then pass or fail against the target) so a missing file does not hide a result, but its detail says FALLBACK.

## Suggestions for the planning docs
- WP-07's real-mask end-to-end run should check that jitter rows say "recorded", not FALLBACK.
- Decide whether to add a mask-stability metric for WP-03, since mask-edge noise is no longer visible in `anchor_jitter`.

## How to verify
`. .venv/bin/activate && make lint && make test`; for the numbers, `pytest tests/integration/test_transform.py -s -k jitter`.

## Next package notes
Any stage or backend that changes the anchor should keep writing `anchors` in `cache/anchors.json`. A tracked `point` mode (O9) must write its per-frame points there too.
