# Handoff report — WP-03c Shadow selection that works with `sam2`, and corrective clicks after a one-click start

## Status
**complete with gaps.**
- On F04, sam2 runs now get a shadow at 0.9904 `shadow_iou` (target ≥ 0.60), with a model-free photometric method.
- On F01, a click on bare floor invents no shadow.
- A later-frame negative click now removes the clicked part. The WP-03b xfail is fixed and its test passes.
- Gaps: the method needs a static background and has not been tried on pans or real footage. Other gaps are listed below.

## What was built
- **Shadow metric**: done.
  - `shadow_iou` in `thunkin/eval/metrics.py`, measured by `thunkin/eval/runner.py`, stage `segment`. It skips frames where both masks are empty. A shadow predicted where GT has none scores 0 on that frame.
  - Target `segment.shadow_iou` ≥ 0.60 on F04 is in `thunkin/eval/targets.yaml` and EVALUATION §3–4. It is marked provisional.
  - GT-as-output scores 1.0 (`tests/integration/test_eval_harness.py::test_gt_as_output_scores_perfect_shadow_iou`).
  - GT plus a floor patch of equal size beside it fails, at about 0.5 (`test_floor_spill_fails_the_shadow_target`).
  - Fixtures without a GT shadow report "not applicable" when the prediction is empty too.
- **Shadow method without colorkey**: done.
  - `thunkin/segment/shadow.py` (numpy/OpenCV only) holds the photometric method:
    - background from a temporal median that excludes the area around the character;
    - a test that keeps pixels whose colour is a near-uniform multiplicative darkening of that background;
    - a hard threshold at half the core darkness;
    - morphological cleanup, keeping only components that touch the feet or sit under the click.
  - `filter_by_darkening` (a proposal ∩ the darkening test) is the combination candidate.
  - Four methods were measured with sam2: `backend`, `photometric`, `filter` and `box`.
- **Where it runs**: done. The method runs inside the segment stage, after the character pass, from the source frames and the character masks. No stage was added and no stage order changed.
  - `run_segment(..., shadow_method="auto"|"backend"|"photometric"|"filter"|"box", shadow_params=...)`.
  - The CLI has `thunkin segment run --shadow-method`.
  - `auto` (the default, also used by `thunkin run`):
    - sam2 runs use `photometric`, with sam2's shadow on frames that have no static background;
    - colorkey runs use `backend`, i.e. colorkey's output is unchanged.
  - `logs/segment.json` entries carry a `shadow` record.
- **Corrective clicks**: done.
  - **Cause:** the model itself, not the mask-prompt start. With `one_click="off"` the lone negative head click also left the clicked pixel at 255.
  - **Fix:** `sam2.correction="mask"` (default). Each click that disagrees with the tracked mask is resolved to the part under it, which is the image model's smallest candidate containing the click. A negative click removes that part and a positive click outside the mask adds it, then the frame is re-prompted with the corrected mask.
  - Code: `expand.part_under_click` and `expand.correct_mask` (numpy, unit-tested), and `Sam2Segmenter.correct` / `last_corrections`. `correction="clicks"` keeps the old behaviour.
  - The xfail marker was removed from `test_sam2_corrective_clicks_after_one_click`. The test now also checks that the whole head is gone. A new test pins the old "clicks" behaviour.
- **Fixture run**: done. `scripts/segment_fixture_eval.py` gains:
  - `--shadow-method` (several methods per run);
  - `--probe-shadow` (a shadow click below the feet on a clip with no shadow);
  - shadow precision, recall, frames-with-shadow and timing columns.
- **CI**:
  - `tests/unit/test_segment_shadow.py`: 9 numpy-only tests on synthetic clips. They cover soft shadows at three darkness levels, no shadow, a painted shadow, a pan, a negative click, the background estimate and the filter.
  - `tests/unit/test_segment_expand.py`: +1 test.
  - `tests/integration/test_segment_fixtures.py`: +4 tests. Photometric and filter on F04 meet the target, `auto` with colorkey and bad method names are checked, and F01 gets no invented shadow.
  - `tests/integration/test_segment_fixtures.py` also gains the strict xfail `test_colorkey_f04_shadow_iou`.
- **Docs**: `thunkin/segment/README.md` (Shadows section, measured table, corrections, limitations), EVALUATION §3–4, DECISIONS **D25**.

## Backends added
| Backend | Device | Weights size | License | Runs in CI? |
|---|---|---|---|---|
| none new. The shadow method runs in the segment stage, numpy/OpenCV only, with no weights. sam2 gains `correction` and an optional `boxes=` argument to `segment`. Its image model is loaded when `correction="mask"` even if `one_click="off"`: same checkpoint, no download | CPU | 0 | project code | yes (shadow method); sam2 tests skip without torch/weights |

## Measured results
Setup:
- 4 CPU cores, shared with other jobs (times are noisy), no GPU; torch 2.15.0+cpu, transformers 5.27.1.
- sam2 Hiera-Tiny float32, `one_click="mask"`.
- Seed-0 fixtures, default prompts, **all frames**.
- Source: `scripts/segment_fixture_eval.py` → harness `evaluate(..., stages=["segment"])`.

| Metric | Fixture(s) | Target | Measured | Pass |
|---|---|---|---|---|
| shadow_iou, sam2 + `auto` (photometric) | F04 (72 frames) | ≥ 0.60 | **0.9904** (precision 0.9971, recall 0.9933) | yes |
| shadow_iou, sam2 own shadow (`backend`) | F04 | ≥ 0.60 | 0.1150 (as WP-03b) | no |
| shadow_iou, sam2 + `filter` | F04 | ≥ 0.60 | 0.1805 (precision 0.8121, recall 0.2041; 30 frames non-empty) | no |
| shadow_iou, sam2 + `box` | F04 | ≥ 0.60 | 0.0548 (precision 0.0557; the box takes the floor) | no |
| frames with a shadow, probe click on bare floor, sam2 `auto` | F01 | 0 | **0 / 72** (shadow_iou n/a) | yes |
| same, sam2 `backend` | F01 | 0 | 72 / 72 (shadow_iou 0.0) | no |
| shadow_iou, colorkey masks + photometric | F04 | ≥ 0.60 | 0.9899 | yes |
| shadow_iou, colorkey masks + filter | F04 | ≥ 0.60 | 0.9586 | yes |
| shadow_iou, colorkey's own shadow | F04 | ≥ 0.60 | 0.5963 (strict xfail) | no |
| shadow_iou, colorkey end to end (lossy `clip.mp4`, `test_f04_shadow`) | F04 | ≥ 0.60 | 0.9025 | yes |
| mask_iou, sam2 (unchanged) | F04 / F01 | ≥ 0.92 | 0.9697 / 0.9749 | yes |

Wall time, F04 whole stage from `logs/segment.json`:

| Method | Whole stage | Shadow step | Character pass |
|---|---|---|---|
| auto | 996.1 s | 6.7 s photometric | 981.3 s (heavy CPU contention) |
| backend | 841.8 s | 513.5 s | |
| filter | 779.1 s | 278.8 s + 6.6 s | |
| box | 289.6 s | 146.7 s | |

F01 whole stage: `auto` 159.7 s, `backend` 293.4 s. The photometric step adds about 7 s per 72-frame shot instead of a second sam2 pass.

**Corrective clicks.** Synthetic `baseline` clip, shot p..p+6, negative click on the head at frame p+6:

| one_click | correction | click | head px at p+6 before → after | clicked pixel after |
|---|---|---|---|---|
| mask | clicks (old) | head top edge | 377 → 377 (area 3266 → 3221) | 255 |
| mask | clicks (old) | head centre | 377 → 375 | 255 |
| off | clicks (old) | head top edge | 200 → 192 (the object is only the head: IoU 0.12) | 255 |
| mask | **mask (new)** | head top edge | 377 → **0** (area 3266 → 2538) | 0 |
| mask | **mask (new)** | head centre | 377 → **0** | 0 |
| off | mask (new) | any | unchanged: removing the part would empty the mask, so the clicks are passed as before | 255 |

WP-03's F09 corrective test, re-run with `backend="sam2"`:
- Frames owned by frame 50 change (39–71). Their IoU goes 0.9676 → 0.9660, and F09 overall is 0.9679 (passes).
- Identical numbers with `correction="clicks"`: the clicks already agreed with the tracked mask.
- The colorkey test's assertion that frames nearer the first prompt are bit-identical does **not** hold for sam2: frames 0–23 change by 1–121 px (see Known gaps).

**Tests:**
- With torch and weights, `THUNKIN_SEGMENT_ML_TESTS=1 pytest tests/gpu/test_segment_sam2.py -k "one_click or corrective or correction or shadow"`: 5 passed in 97.7 s.
- **Full suite in a torch-free venv** (`pip install -e ".[dev]"`), run as three commands after merging the integration branch at 3cce504 (WP-05b):

  | Command | Result | Time |
  |---|---|---|
  | `pytest tests/unit tests/gpu` | 247 passed, 10 skipped | 69.6 s |
  | `pytest tests/integration --ignore=tests/integration/test_e2e.py` | 118 passed, 5 skipped, 5 xfailed | 557.5 s |
  | `pytest tests/integration/test_e2e.py` | 17 passed | 281.4 s |

  That is about 908 s (15.1 min) on 4 cores shared with another agent's test run; the budget is under 15 min on 8 cores. The integration branch has since moved to D24 (doc-only merge), and the suite was not re-run after that.
- `ruff check .` and `ruff format --check .` are clean.

## Contract changes
none.
- ARCHITECTURE §5 `Segmenter.segment` is unchanged.
- `Sam2Segmenter.segment` gains an optional keyword `boxes=`, outside the protocol.
- Additive changes:
  - `run_segment` kwargs `shadow_method` and `shadow_params`;
  - a `shadow` record in `logs/segment.json`;
  - sam2 kwarg `correction`;
  - a new harness metric and target (EVALUATION, D25).

## Known gaps
- **Static background only.**
  - The photometric shadow needs the floor behind the shadow to be visible in at least 3 other frames, at the same place.
  - Frames whose pixels away from the character differ from the median by more than 6 grey levels fall back to sam2's shadow (0.115 class). So on a pan, `auto` is about as weak as before.
  - No fixture has a shadow and a pan, so this is untested on fixtures beyond the synthetic unit test, which checks that pan frames are flagged and left empty.
  - A character standing still for most of the shot leaves too few samples under its shadow.
- **Painted shadows** in their own colour are not found (by design: precision first). The user must pick `--shadow-method backend`, and the stage warns. A uniform multiplicative tint works.
- **The threshold flatters F04.** "Half the core darkness" is the same rule the fixtures use to make their hard GT shadow (coverage ≥ 0.5). On real footage the right edge of a soft shadow is a judgement call.
- **Not run on real footage** and not on a GPU. Not run on F02, F03, F05, F06 or F09 with shadow clicks: only F04 has a shadow, and F01 was the no-shadow check.
- **sam2 frame ownership is not bit-exact.** Adding a later prompted frame changes the frames owned by the earlier one by up to 121 px on F09 (memory-order effect). The colorkey F09 test asserts bit-identity and stays colorkey-only; it was not changed. Before WP-07, nothing asserted this for sam2.
- **Corrections apply only to clicks that disagree with the tracked mask, and need the image model.** A negative click that would remove everything is ignored and the clicks are passed through, as with `one_click="off"` when the object is just the head.
- **The pipeline cache** (`thunkin run`) keys segmentation on backend and prompts, not on `shadow_method`. An existing project segmented before this change keeps its old sam2 shadow until re-segmented with `--force segment`.
- `filter` and `box` were kept as options although they measured worse. `box` is the brief's "shadow prompt derived from the character"; with this box size SAM takes the floor, and smaller boxes were not tried.

## Decisions made inside the package
- **`auto` = photometric for sam2, backend for colorkey.**
  - Measured gain on F04: 0.115 → 0.990, plus no invented shadow on F01.
  - colorkey is left untouched, as the brief requires.
  - The metric is new; colorkey's 0.5963 fails its provisional target and is a strict xfail (D25). The end-to-end colorkey F04 test passes this row (0.9025 on the lossy clip).
- **No model fallback when the click has no darkening under it:** an empty mask plus a warning (precision first). The fallback is only for frames with no static background.
- **The method lives in the segment stage**, because it needs only the source frames and the character masks. It is not a refinement after the plate, so there is no stage-order change.
- **All thresholds are ratios or fractions of the character's height**, not colours: k ∈ [0.15, 0.92], channel agreement 12 percent of k, search region ±1.0 h to the sides, 0.25 h above the feet, 0.5 h below.
- **Corrections via a mask re-prompt**, chosen over re-seeding propagation. It reuses the expansion code path (`input_masks`) and keeps the ownership rule.
- **Decision number D25** (D23 and D24 were taken).

## Suggestions for the planning docs
- Add a fixture with a shadow and a camera pan, to measure the fallback path, and one with a flat painted shadow in its own colour.
- Make the `shadow_iou` target non-provisional once real clips are rated. Consider raising it: two model-free methods score 0.96–0.99.
- Include `shadow_method` in the pipeline's segment cache key (WP-07 owner).
- State in ARCHITECTURE/README that frame ownership under the merge rule is exact for colorkey but approximate for sam2.

## How to verify
```
python -m venv .venv && . .venv/bin/activate
pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
pip install -e ".[dev,segment-ml]"          # sam2 weights cached as in WP-03
thunkin fixtures generate --out fx --only F01,F04,F09
python scripts/segment_fixture_eval.py --fixtures fx --only F04 --shadow-method auto,backend,filter,box   # ~40-60 min CPU
python scripts/segment_fixture_eval.py --fixtures fx --only F01 --shadow-method auto,backend --probe-shadow
python scripts/segment_fixture_eval.py --fixtures fx --only F04,F01 --backend colorkey --shadow-method backend,photometric,filter --probe-shadow
THUNKIN_SEGMENT_ML_TESTS=1 pytest -q tests/gpu/test_segment_sam2.py -k "one_click or corrective or correction or shadow"
# torch-free (CI-like) venv: pip install -e ".[dev]"
pytest -q tests/unit tests/gpu
pytest -q tests/integration --ignore=tests/integration/test_e2e.py
pytest -q tests/integration/test_e2e.py
ruff check . && ruff format --check .
```

## Next package notes
- `thunkin run` with sam2 now writes the photometric shadow by default. `logs/segment.json` → `entries[...]["shadow"]` says which method ran and lists any fallback frames.
- A warning "no darkening of the background under … shadow click(s)" means the shadow is painted or the click missed. Re-run with `--shadow-method backend`.
- Corrective clicks on later frames now remove or add whole parts with sam2. Check `Sam2Segmenter.last_corrections`, which is not yet copied into the stage log.
