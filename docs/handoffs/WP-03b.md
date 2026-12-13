# Handoff report — WP-03b Make the real segmentation backend work from one click

## Status
**complete with gaps.** From each fixture's single default click, `sam2` meets every EVALUATION §4 segmentation target on F01–F06 and F09, all frames, F06 included. The gaps:
- the full `make test` was not re-run after my changes (the coordinator asked me to wrap up);
- one new weight-dependent test (a negative click on a later frame) fails and is marked xfail;
- shadow masks from sam2 are poor.

## What was built
- **One-click expansion**: done. `thunkin/segment/expand.py` and `thunkin/segment/sam2.py`.
  - On the first prompted frame with exactly one positive click, the image model (`Sam2Model`, same checkpoint and SHA) returns three candidates. The backend keeps the largest plausible one:
    - it contains the positive clicks and no negative click;
    - its area is ≤ 0.5 of the frame;
    - it touches ≤ 0.25 of the border;
    - its main component holds ≥ 0.9 of its pixels.
    
    If no candidate passes, the model's own choice is kept, with a warning.
  - `one_click="mask"` (default) seeds the video session with the candidate. `"box"` uses the clicks plus the padded bbox. `"off"` is WP-03's behaviour.
  - Not expanded: several positive clicks, later prompted frames (corrections) and `target="shadow"`.
  - The decision is written to `logs/segment.json` as `expansion` (`thunkin/segment/stage.py`).
  - The `Segmenter` signature is unchanged.
- **Fixture run**: done. `scripts/segment_fixture_eval.py`, manual, not CI. It covers:
  - the real stage, then `evaluate(..., stages=["segment"])`;
  - bottom-row jitter and the transform's own feet-anchor jitter;
  - the temporal median, scored offline;
  - shadow and occluder IoU, wall time, and `--keep` / `--frames`.
- **Targets**: done. All met; numbers below.
- **Mask stability**: done. F01 plus all the other fixtures, raw and with the temporal median.
- **CI tests**: done.
  - `tests/unit/test_segment_expand.py`: 9 tests, numpy only, about 1 s, no torch.
  - `tests/gpu/test_segment_sam2.py`: +4 tests. They skip cleanly without `THUNKIN_SEGMENT_ML_TESTS=1` or without weights.
- **Docs**: done. `thunkin/segment/README.md` has the backend description, full measured tables and limitations. The `segment add-click` help text no longer says several clicks are needed.

## Backends added
| Backend | Device | Weights size | License | Runs in CI? |
|---|---|---|---|---|
| none new. `sam2` gains `one_click` (default `mask`), `max_area_frac`, `max_border_frac` and `min_main_frac`; the image model is loaded from the same pinned 156 MB checkpoint | CPU / CUDA / MPS | +0 download; a second copy of the weights in RAM | Apache-2.0 | no |

## Measured results
Setup for all runs:
- Machine: 4 CPU cores shared with other workers, no GPU; torch 2.15.0+cpu, transformers 5.27.1.
- sam2 Hiera-Tiny, float32, `one_click="mask"`, seed-0 fixtures, default `prompts.json`.
- **Every frame of every fixture was run** (no subsets).
- Times are from `logs/segment.json` and are noisy: F01 took 327.4 s in one run and 160.5 s in another, with identical scores.

| Metric | Fixture(s) | Target | Measured | Pass |
|---|---|---|---|---|
| mask_iou | F01 (72 frames) | ≥ 0.92 | 0.9749 (BF 0.9888) | yes |
| mask_iou | F02 (72) | ≥ 0.92 | 0.9711 (BF 0.9876) | yes |
| mask_iou | F03 (96) | ≥ 0.92 | 0.9407 (BF 0.9820) | yes |
| mask_iou | F04 (72) | ≥ 0.92 | 0.9697 (BF 0.9881) | yes |
| mask_iou | F05 (72) | ≥ 0.92 | 0.9749 (BF 0.9888) | yes |
| mask_iou | F06 (72) | ≥ 0.85 | 0.8932 | yes |
| mask_boundary_f | F06 | ≥ 0.80 | 0.9493 | yes |
| mask_iou | F09 (72) | ≥ 0.92 | 0.9687 (BF 0.9856) | yes |

colorkey, re-measured with the same script (matches WP-03 to four decimals):

| | F01 | F02 | F03 | F04 | F05 | F06 | F09 |
|---|---|---|---|---|---|---|---|
| IoU | 0.9877 | 0.9707 | 0.9530 | 0.9838 | 0.9858 | 0.5773 | 0.9412 |
| Boundary F | — | — | — | — | — | 0.5664 | — |

- colorkey is 0.01–0.02 IoU higher on F01 and F03–F05.
- sam2 is higher on F06 and F09. On F09's crossing frames 37–42, sam2 scores 0.91–0.96 per frame against colorkey's 0.18–0.67.

sam2 wall time per fixture:

| | F01 | F02 | F03 | F04 | F05 | F06 | F09 |
|---|---|---|---|---|---|---|---|
| Character pass, s | 157.4 | 148.8 | 191.5 | 151.4 | 141.7 | 146.4 | 256.1 |
| Whole stage, s | 160.5 | 149.5 | 389.3 (incl. occluder) | 369.2 (incl. shadow) | 142.4 | 147.0 | 259.0 |

That is 1.97–3.56 s per frame.

**Strategy comparison** (all frames). Values are IoU / BF / bottom-row jitter in px; stage time follows.

| Fixture | off | mask | box |
|---|---|---|---|
| F01 | 0.4022 / 0.3466 / 1.95 (662.8 s) | 0.9749 / 0.9888 / 0.0 (327.4 s) | 0.9751 / 0.9885 / 0.0 (319.8 s) |
| F09 | not run | 0.9687 / 0.9856 / 2.24 | 0.9695 / 0.9865 / 2.24 |
| F06 | not run | 0.8932 / 0.9493 / 0.24 | 0.9004 / 0.9572 / 1.31 (one 11 px outlier) |

- On every fixture's prompt frame, the largest candidate was the whole figure (IoU 0.877–0.974) and it was chosen.
- SAM's own top-scoring candidate was a part (IoU 0.38–0.56) on 6 of 7 fixtures.
- `mask` was kept as the default: box gains at most 0.0072 IoU and adds an outlier on F06.
- Neither strategy uses colorkey.

**Mask stability.** Columns:
- bottom-row jitter: `anchor_jitter`'s formula applied to the masks' lowest row, against GT;
- feet anchor: the transform's `compute_anchors` (7-frame median) against the harness reference; GT masks give 0.0, except F05 with 0.1678.

| Fixture | sam2 bottom-row jitter (max step) | sam2 feet anchor | colorkey bottom-row jitter / feet anchor |
|---|---|---|---|
| F01 | **0.0** (0) | 0.0 | 0.0 / 0.0 |
| F02 | 0.0 | 0.0 | 0.0 / 0.0 |
| F03 | 9.29 (62) | 0.0 | 9.45 / 0.0 |
| F04 | 0.0 | 0.0 | 0.0 / 0.0 |
| F05 | 0.29 (1) | 0.2907 | 0.0 / 0.1678 |
| F06 | 0.24 (1) | 0.0 | 14.23 / 4.65 |
| F09 | 2.24 (13) | 0.0 | 2.21 / 0.5035 |

- F03's large bottom-row values come from re-emergence frames 57–68, where only a sliver is visible. F09's come from crossing frames 37 and 41. Both backends show them, and the feet anchors are unaffected.
- The 3-frame temporal median makes things worse everywhere. On F01 (sam2) IoU falls from 0.9749 to 0.8951 and bottom-row jitter rises from 0.0 to 0.787 px; on other fixtures IoU falls by 0.04–0.08. It stays off.

**Other masks:**
- F03 occluder, one click, expanded: sam2 0.9853, colorkey 0.5398.
- F04 shadow, one click: sam2 **0.115** without expansion and 0.0127 with it (it picked the floor), colorkey 0.5963. That is why shadows are not expanded.

**Tests and lint:**
- Baseline `make test` before any change, torch installed: 308 passed, 9 skipped, 3 xfailed in 800.13 s.
- After the changes: `make lint` passes ("All checks passed!", 100 files formatted).
- Torch-free venv (CI-like), `pytest tests/unit tests/gpu/test_segment_sam2.py`: 212 passed, 9 skipped in 56.44 s. The weight tests skip cleanly.
- New ML tests with `THUNKIN_SEGMENT_ML_TESTS=1`, torch and weights: 3 passed, 1 failed (now xfail), in 338 s. The two `one_click_selects_the_whole_figure` cases take 96 s (mask) and 92 s (box); the shadow test takes 0.3 s.

## Contract changes
none. Two additive changes: `logs/segment.json` entries may carry `expansion`, and sam2 has new constructor kwargs.

## Known gaps
- **The full `make test` was not run after my changes**: it takes about 13 min, and the coordinator asked me to stop. I ran only the unit tests and the new or affected tests. The run that is still owed: `make test` in a torch-free venv.
- **Later-frame negative click (xfail)**: `test_sam2_corrective_clicks_after_one_click` fails. After a one-click start, a lone negative click on the head at frame p+6 did not remove the head (the pixel stays 255). Only the first frame was expanded, as designed.
  - Unclear whether this is a test-design problem (the head is truly part of the object, so SAM keeps it from memory) or a real loss of corrective power with mask-prompt seeding.
  - Not re-tested with `one_click="off"`. Resume here: run the same test with `sam2.one_click="off"` to compare. Also re-run WP-03's F09 corrective test (`tests/integration/test_segment_fixtures.py::test_corrective_clicks_on_second_frame_change_f09`) with `backend="sam2"`.
- **WP-03's synthetic-clip sam2 tests** (`test_sam2_meets_targets`, about 20 min) were not re-run. They use several positive clicks, so expansion does not apply and the code path is unchanged; the contract test passed in the aborted run.
- **sam2 shadows are weak** (F04 0.115).
- **F03 re-emergence frames** score 0.71–0.93.
- **Not run:** a GPU, real footage, the `small` variant, and box/off on F02–F05.

## Decisions made inside the package
- **Default `mask`** over `box`: equal IoU (within 0.0072), steadier bottom row, and one fewer model decision.
- **Expansion only for the ambiguous case**: one positive click, on the first prompted frame.
- **No colorkey dependency.** Graceful fallback to SAM's own choice, with a warning.
- **Shadows excluded from expansion**, based on the measurement above.
- **Temporal median stays off.**

## Suggestions for the planning docs
- EVALUATION could add a mask-stability row, measured with the script's feet-anchor jitter, since `anchor_jitter` no longer sees mask noise (WP-12b).
- A shadow target is worth adding. Neither backend's shadow is measured by the harness, and sam2's is poor.
- The F03 / F09 bottom-row numbers show that isolated occlusion frames matter more than edge noise.

## How to verify
```
. .venv/bin/activate   # torch CPU + pip install -e ".[segment-ml]"; weights cached as in WP-03
make lint && make test
thunkin fixtures generate --out fx --only F01,F02,F03,F04,F05,F06,F09
python scripts/segment_fixture_eval.py --fixtures fx --one-click mask --jsonl out.jsonl   # ~25-40 min
python scripts/segment_fixture_eval.py --fixtures fx --only F01 --one-click mask,box,off
python scripts/segment_fixture_eval.py --fixtures fx --backend colorkey
THUNKIN_SEGMENT_ML_TESTS=1 pytest -q tests/gpu/test_segment_sam2.py -k "one_click or corrective or shadow"
```

## Next package notes
- WP-07 can run `run_segment(..., backend="sam2")` from the fixtures' default prompts. Expect about 2–3.5 s per frame on CPU.
- Check `record["expansion"]["plausible_found"]`: false means the backend fell back to SAM's part mask.
- Use colorkey's shadow, or several clicks, for the F04 shadow.
