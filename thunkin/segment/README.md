# thunkin.segment

Point-prompted video segmentation (Protocol: `Segmenter`, ARCHITECTURE.md section 5).
From the clicks in `prompts.json` it writes, for every frame of a shot, the character mask and,
when clicked, the shadow mask and one mask per occluder (`masks/{character,shadow,occluders/<id>}`,
0/255, full resolution, global frame numbers). A frame where the character is not visible gets
an all-zero mask.

## Use

```
thunkin segment add-click proj --shot s001 --frame 12 --x 410 --y 300            # include
thunkin segment add-click proj --shot s001 --frame 12 --x 390 --y 520 --label 0  # exclude
thunkin segment add-click proj --shot s001 --frame 12 --x 430 --y 610 --kind shadow
thunkin segment add-click proj --shot s001 --frame 40 --x 200 --y 650 --kind occluder:o1
thunkin segment run proj --shot s001 [--backend colorkey|sam2] [--device cpu|cuda]
thunkin segment preview proj --shot s001 --out preview.mp4   # red: character, blue: shadow, yellow: occluders
```

`add-click` re-runs the stage by default (`--no-run` to only save). Python API:
`thunkin.segment.stage.run_segment(project, shot_id, char_id, backend=..., device=...)`.

## Modules

| Module | What |
|---|---|
| `stage.py` | `run_segment` (stage entry point), `render_preview`, `check_masks` (contract check) |
| `propagation.py` | multi-prompt-frame plan and merge rule, shared by both backends |
| `postprocess.py` | hole fill, small-component removal, optional 3-frame temporal median |
| `prompts.py` | `prompts.json` parsing and `add_click` |
| `colorkey.py` | weights-free CPU backend for synthetic fixtures and CI |
| `sam2.py` | SAM 2.1 backend (PyTorch, CPU or GPU) |
| `expand.py` | one-click expansion: picks the whole-character candidate (numpy only) |
| `shadow.py` | photometric shadow from the character masks and a temporal-median background (numpy/OpenCV only) |
| `evaluate.py` | `score_masks` and the EVALUATION.md segment targets, for WP-07 / WP-12 |

## Multiple prompted frames: the merge rule

Let p_1 < ... < p_k be the frames with clicks. Frame t takes its mask from the propagation that
started at the nearest prompted frame, `argmin_i |t - p_i|`, **ties going to the earlier
frame**. Each prompted frame therefore owns a contiguous run of frames; propagation goes
backward from p_i to the first frame it owns and forward to the last. Clicks on frame 12 and
corrective clicks on frame 60 are both honoured: frames 0–36 follow frame 12, frames 37 onward
follow frame 60.

A prompted frame after the first is a **correction**: tracking is carried forward to it from
the previous prompted frame and its clicks refine that mask, so a lone negative click removes
a wrong part rather than starting from nothing. (sam2, `correction="mask"`, default since WP-03c: each click
that disagrees with the tracked mask is resolved to the image model's smallest candidate under
it, which is removed (negative) or added (positive), and the frame is re-prompted with the
corrected mask. Measured: SAM 2 given the clicks alone left a clicked head in place, 14-63 px
changed, whether the session started from the expanded mask or from the click.
`correction="clicks"` passes the clicks to the model as in the SAM 2 demo.
colorkey: the propagated mask minus regions under negative clicks
plus regions under positive clicks, with no new colours admitted.) If the first prompted frame
has only negative clicks, it inherits from the first frame that has a positive click.

## Stage behaviour

- Occluder masks are subtracted from the character and shadow masks (an occluder is in front
  by definition). Disable with `run_segment(..., subtract_occluders=False)`.
- Post-processing on every backend's output (`PostProcess`): fill enclosed holes < 64 px,
  drop components < 40 px except the largest, optional 3-frame temporal median (**off by
  default**: it lowered IoU on every test clip, see below).
- Mask directories whose prompts were deleted are removed (with a warning in the log).
- `logs/segment.json` holds one entry per `shot/char`: backend and version, device, all
  parameters, prompt frames, per-part timings, empty-frame count and warnings.

## Shadows

Shadow clicks become a shadow mask by `run_segment(..., shadow_method=...)`:

| Method | What | Needs |
|---|---|---|
| `backend` | the backend segments the shadow from the clicks like any object | nothing extra |
| `photometric` | pixels near the feet that are a near-uniform darkening of the background (`shadow.py`) | a static background behind the shadow |
| `filter` | the backend's shadow, kept only where the pixels pass the darkening test | as `photometric`, plus a backend pass |
| `box` | sam2 only: the clicks plus a box below and beside the feet on the click frame | sam2 |
| `auto` (default) | `photometric` for sam2 (with `backend` on frames that have no static background); `backend` for colorkey (unchanged) | |

The photometric method (details in `shadow.py`'s docstring):
1. background = per-pixel temporal median of the shot, each frame contributing only pixels
   away from its character (mask dilated by 0.6 of the character's height); a frame whose
   pixels away from the character differ from it by more than 6 grey levels (camera motion,
   lighting change) gets no photometric shadow and, under `auto`, the backend's shadow;
2. per pixel, the channel ratios frame / background: a candidate has a mean ratio k in
   [0.15, 0.92] with channels agreeing within 12 percent of k, lies outside the character and
   in a region below and beside the feet (1.0 character height to each side, 0.25 above the
   lowest row, 0.5 below it);
3. hardened at **half the core darkness**: k <= 1 - (1 - k0) / 2, where k0 is the 10th
   percentile of k over the candidates touching the feet or the click;
4. 3x3 opening (drops 1-2 px outline remnants), closing, hole fill; only components touching
   the character (within 0.08 of its height) or under a positive shadow click are kept; a
   negative shadow click removes its component.

Precision comes first: a mask that spills onto the floor is multiplied into the composite. A
positive shadow click with no darkening under it gives an empty mask and a warning (no model
fallback), so a click on bare floor (F01) invents nothing. All thresholds are ratios or
fractions of the character's height, not fixture colours.

**Painted shadows.** A flat shadow in its own colour (a blue-grey shape over a warm floor) is
not a scaled copy of the floor and fails the channel-agreement test: the method returns no
shadow and warns; use `shadow_method="backend"` for it. A painted shadow that is a uniform
multiplicative tint is found like a physical one, with its hard edge.

### Measured (WP-03c, all frames, seed-0 fixtures, default prompts)

sam2 Hiera-Tiny on CPU, `one_click="mask"`, 4 shared cores. `shadow_iou` from the harness;
precision and recall are pixel totals over all frames. Times are noisy (other jobs shared the
CPU): "stage s" is the whole stage, "shadow s" the shadow step alone.

| Fixture | shadow method | shadow_iou (target >= 0.60) | precision | recall | frames with a shadow | stage s | shadow s |
|---|---|---|---|---|---|---|---|
| F04 | auto (= photometric on sam2 masks) | **0.9904** | 0.9971 | 0.9933 | 72 / 72 | 996.1 | 6.7 |
| F04 | backend (sam2 follows the click) | 0.1150 | 0.1827 | 0.2044 | 72 | 841.8 | 513.5 |
| F04 | filter (sam2 proposal, darkening test) | 0.1805 | 0.8121 | 0.2041 | 30 | 779.1 | 278.8 + 6.6 |
| F04 | box (click + box below the feet) | 0.0548 | 0.0557 | 0.6849 | 72 | 289.6 | 146.7 |
| F01, probe click below the feet (no shadow) | auto | n/a (both empty) | — | — | **0 / 72** | 159.7 | 6.9 |
| F01, same probe | backend | 0.0 | 0.0 | — | 72 / 72 | 293.4 | 146.0 |

On colorkey character masks (CPU, no model): photometric 0.9899 (precision 0.9987, recall
0.9913), filter 0.9586, colorkey's own shadow 0.5963 (unchanged; a strict xfail against the
new target); on F01 with the probe click, photometric and filter give no shadow, colorkey's
own shadow mode marks 71 of 72 frames. sam2's box prompt selects the floor plank, and the
filter cannot add what SAM 2 missed, so `auto` uses the photometric mask alone.

## Backends

| Backend | Device | Weights | License | In CI |
|---|---|---|---|---|
| `colorkey` | CPU only | none | this repo | yes |
| `sam2` | CPU, CUDA, MPS (`device=`) | SAM 2.1 Hiera-Tiny 156 MB (default) or -Small 184 MB, pinned revision + SHA256 | Apache-2.0 (code and checkpoints, Meta); transformers port Apache-2.0 | no (needs `segment-ml` extra and weights) |

### colorkey (fixture-only)

Keys the character by the flat colours of its parts. It assumes the fixture art style: flat
fills, each part bounded by a dark outline, character colours different from the background.
Outlines are found from luma alone (pixels at least half covered by a thin dark line), which
survives H.264 chroma subsampling and ignores wide dark areas like shadows. On the prompted
frame it flood-fills the clicked part, then absorbs every outline-bounded flat region across
the outline (the other parts); their colours become the palette. A region is not absorbed if
it is much noisier than the clicked part (textured background) or if it is in a new colour that
covers more than 4x its area away from the figure (grass, paving, ground). Each next frame keeps
palette-coloured pixels near the previous mask plus attached outline pixels. When the
character disappears (full occlusion) the search window grows until it is re-acquired.
With a negative click on another figure that shares a colour with the character (skin), that
figure is learned and tracked too, as a rival; pieces both claim go to the figure whose own
pixels border them more (the shirt an arm hangs from). Frames are median-filtered against
compression noise only when the clicked fill is noisy (`denoise="auto"`), so lossless frames
keep 1 px outlines. `target="occluder"` keys only the clicked colours; `target="shadow"` compares against a
temporal-median background (static camera only). All tuning parameters are constructor
kwargs, recorded in the stage log.

Not for real footage: textured or gradient-shaded characters, characters sharing colours with
the background, and moving cameras (shadow mode) break it.

### sam2

SAM 2.1 through the Hugging Face transformers port (`Sam2VideoModel`). One session holds the
shot; the plan above is driven frame by frame. Install:

```
pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu   # CPU wheels
pip install -e ".[segment-ml]"
```

**One click is enough** (`one_click="mask"`, the default). A single click on a flat-shaded
figure is ambiguous and SAM 2 on its own keeps the clicked part (the torso, IoU 0.40 on F01).
So on the first prompted frame, when it has exactly one positive click (negative clicks
allowed), the backend asks the image model (same checkpoint, `Sam2Model`) for its three
candidate masks and keeps the **largest plausible** one (`expand.py`):
- it contains the positive click and none of the negative clicks;
- it covers at most `max_area_frac=0.5` of the frame;
- it touches at most `max_border_frac=0.25` of the frame border;
- its largest connected component holds at least `min_main_frac=0.9` of its pixels.
If none passes, the model's own choice (highest predicted IoU) is kept. The video session then
starts from the chosen candidate as a mask prompt. `one_click="box"` instead prompts with the
clicks plus the candidate's bounding box (padded 5%); `"off"` is WP-03's behaviour. Unchanged:
- several positive clicks on the first frame (they already say what is meant);
- clicks on later prompted frames (corrections refine the tracked mask);
- shadow clicks (`target="shadow"`): a shadow lies on a larger surface, and on F04 the largest
  plausible candidate was the floor.
Occluder clicks are expanded (F03 pillar IoU 0.985 from one click; WP-03 measured 0.151 from
one click on its synthetic pillar). The decision (chosen candidate, areas, scores, reasons) is
in `logs/segment.json` under `expansion`. Cost: one image-model pass on the prompted frame
(about 1 s on CPU) and the image model's weights in memory (same 156 MB file).

Weights download on first use into `$THUNKIN_CACHE/hf` (default `~/.cache/thunkin/hf`) at the
pinned revision; the SHA256 of `model.safetensors` is checked on every load. Pass
`download=False` to forbid downloading (tests do). A requested CUDA/MPS device that is absent
raises `BackendUnavailable`; it never falls back to CPU.

### Survey (December 2026) and choice

| Model | License | Status here |
|---|---|---|
| SAM 2.1 (Hiera T/S/B+/L) | Apache-2.0 | **shipped** as `sam2` (tiny default, small available) |
| SAM 3 | custom license ("other" on the Hub), gated download | not evaluated: gated, and its custom license needs review before it can be called commercial-use-safe |
| EdgeTAM | Apache-2.0 | candidate for a faster CPU backend; not in transformers' video API here, not evaluated |
| EfficientTAM | Apache-2.0 | candidate for a faster CPU backend; not evaluated |
| Cutie (mask propagation) | not checked this session | candidate for mask-in/mask-out refinement; license must be checked before use |

## Measured results

### WP-01 fixtures (colorkey)

`tests/integration/test_segment_fixtures.py`: each fixture project, segmented from its default
`prompts.json` (one click on the torso; F09 adds a negative click on the other figure, F03 an
occluder click, F04 a shadow click), scored by `thunkin.eval.evaluate(..., stages=["segment"])`
and checked with `assert_targets`. Seed 0, same machine as below; time = whole stage, all shots.

| Fixture | mask_iou | mask_boundary_f | Target | Result | Stage time |
|---|---|---|---|---|---|
| F01 walk_static | 0.9877 | 0.9959 | IoU >= 0.92 | pass | 2.1 s |
| F02 walk_pan | 0.9707 | 0.9903 | IoU >= 0.92 | pass | 2.2 s |
| F03 occluded | 0.9530 | 0.9771 | IoU >= 0.92 | pass | 6.7 s |
| F04 shadow | 0.9838 | 0.9946 | IoU >= 0.92 | pass | 4.8 s |
| F05 jump | 0.9858 | 0.9918 | IoU >= 0.92 | pass | 2.0 s |
| F06 thin_limbs | 0.5773 | 0.5664 | IoU >= 0.85, F >= 0.80 | **fail (exempt)** | 1.4 s |
| F09 two_figures | 0.9412 | 0.9499 | IoU >= 0.92 | pass | 3.6 s |

Before the background guards (texture and background colour) colorkey absorbed paving slabs
(F04, IoU 0.164) and ground (F03, 0.078); before rival tracking it kept the second figure's head
and arms after the crossing in F09 (0.835); before `denoise="auto"` it lost F06's 1 px outlines
(0.479). F06 is exempt for colorkey (WP-03 brief): its limbs are 3 px strokes in a field of
similar thin strokes of nearly the same colour, so colour keying finds the head and torso but
not the limbs. F09 recovers after the crossing, but the 4–6 crossing frames themselves score
0.18–0.67. sam2 from the same one click is below.

Corrective clicks on F09 (a negative click on the other figure and a positive click on the
character, placed at the GT deepest points, added to the default prompts; shot IoU 0.9412
without them):

| Second prompted frame | Frames changed | Shot IoU after | Note |
|---|---|---|---|
| 50 (figures apart) | 43 only (0.691 to 0.783) | 0.9425 | tested in `test_segment_fixtures.py` |
| 44 (just apart) | 36 (0.825 to 0.814), 43 (0.691 to 0.778) | 0.9422 | |
| 40 (overlapping) | many | 0.8682 | worse: the character is mostly hidden there |

So on F09 corrective clicks are honoured but change little: the crossing frames 37–42 come
out the same from either prompted frame.

### WP-01 fixtures (sam2, one click)

`scripts/segment_fixture_eval.py` (manual, not CI): each fixture project segmented by the real
stage from its default `prompts.json` (one torso click; F09 adds a negative click on the other
figure, F03 an occluder click, F04 a shadow click), scored by `thunkin.eval.evaluate(...,
stages=["segment"])` against the EVALUATION.md targets. sam2 Hiera-Tiny, CPU float32,
`one_click="mask"` (default), seed 0 fixtures, **every frame of every fixture** (no subset was
needed). Machine: 4 CPU cores shared with other jobs, no GPU, torch 2.15 CPU, transformers
5.27.1. Times are from `logs/segment.json`. They are **noisy**: F01 took 327.4 s in one run and
160.5 s in another with identical masks, and F09 took 289.9 s and 259.0 s. "char s" is the
character pass; "stage s" includes the occluder (F03) and shadow (F04) passes.

| Fixture | Frames | mask_iou | mask_boundary_f | Target | Result | colorkey IoU / F | char s | s/frame | stage s |
|---|---|---|---|---|---|---|---|---|---|
| F01 walk_static | all 72, prompt 40 | 0.9749 | 0.9888 | IoU >= 0.92 | pass | 0.9877 / 0.9959 | 157.4 | 2.19 | 160.5 |
| F02 walk_pan | all 72, prompt 40 | 0.9711 | 0.9876 | IoU >= 0.92 | pass | 0.9707 / 0.9903 | 148.8 | 2.07 | 149.5 |
| F03 occluded | all 96, prompt 82 | 0.9407 | 0.9820 | IoU >= 0.92 | pass | 0.9530 / 0.9771 | 191.5 | 1.99 | 389.3 |
| F04 shadow | all 72, prompt 40 | 0.9697 | 0.9881 | IoU >= 0.92 | pass | 0.9838 / 0.9946 | 151.4 | 2.10 | 369.2 |
| F05 jump | all 72, prompt 36 | 0.9749 | 0.9888 | IoU >= 0.92 | pass | 0.9858 / 0.9918 | 141.7 | 1.97 | 142.4 |
| F06 thin_limbs | all 72, prompt 38 | 0.8932 | 0.9493 | IoU >= 0.85, F >= 0.80 | **pass** | 0.5773 / 0.5664 | 146.4 | 2.03 | 147.0 |
| F09 two_figures | all 72, prompt 26 | 0.9687 | 0.9856 | IoU >= 0.92 | pass | 0.9412 / 0.9499 | 256.1 | 3.56 | 259.0 |

sam2 meets every segmentation target, F06 included, where colorkey fails. colorkey is
0.01–0.02 IoU higher on F01, F03, F04 and F05: its masks follow the fixture's own outline
pixels exactly. On F09's crossing frames 37–42 sam2 scores 0.91–0.96 per frame; colorkey
scores 0.18–0.67. The second run of F01, F06 and F09 reproduced the masks' scores to four
decimals (CPU, float32).

**Strategy comparison** (full 72 frames each):

| Fixture | one_click | mask_iou | mask_boundary_f | bottom-row jitter px (max) | stage s |
|---|---|---|---|---|---|
| F01 | off (WP-03) | 0.4022 | 0.3466 | 1.9524 (4) | 662.8 |
| F01 | mask | 0.9749 | 0.9888 | 0.0 (0) | 327.4 |
| F01 | box | 0.9751 | 0.9885 | 0.0 (0) | 319.8 |
| F09 | mask | 0.9687 | 0.9856 | 2.2392 (13) | 289.9 |
| F09 | box | 0.9695 | 0.9865 | 2.2392 (13) | 592.9 |
| F06 | mask | 0.8932 | 0.9493 | 0.2374 (1) | 256.2 |
| F06 | box | 0.9004 | 0.9572 | 1.3071 (11) | 202.0 |

On every fixture's prompt frame the largest candidate was the whole figure. Its IoU with GT
on that frame was 0.877 (F06) to 0.974, and it was chosen every time. SAM 2's own top-scoring
candidate was a part (IoU 0.38–0.56) on 6 of the 7 fixtures. `box` is at most 0.0072 IoU
better, but it put an 11 px bottom-row outlier into F06. `mask` is the default: its first
frame is the chosen candidate itself, and it is the steadier of the two. Neither strategy
depends on colorkey, so neither degrades on real footage when colour keying fails. Wall times
in this table come from the first, more contended runs.

**Mask stability** (the anchor follows the mask's bottom row; WP-12b: anchor jitter fails above
about +-1 px of edge noise per frame). "bottom-row jitter" = std over frames of (b_t - b_{t-1})
- (g_t - g_{t-1}), with b and g the lowest rows of the predicted and GT masks
(`anchor_jitter`'s formula). "feet anchor jitter" = the transform's own feet anchors
(`compute_anchors`, 7-frame median) on these masks, scored with `anchor_jitter` against the
harness's GT reference. The GT masks give 0.0 on every fixture except F05 (0.1678). "median"
= after the WP-03 3-frame temporal median.

| Fixture | backend | bottom-row jitter px | max step err px | steps > 1 px | feet anchor jitter | median: IoU / F | median: bottom-row jitter |
|---|---|---|---|---|---|---|---|
| F01 | sam2 | 0.0 | 0 | 0 | 0.0 | 0.8951 / 0.8970 | 0.7872 |
| F01 | colorkey | 0.0 | 0 | 0 | 0.0 | 0.9017 / 0.8980 | 0.7872 |
| F02 | sam2 | 0.0 | 0 | 0 | 0.0 | 0.9342 / 0.9417 | 0.8392 |
| F03 | sam2 | 9.2857 | 62 | 0.053 | 0.0 | 0.9015 / 0.9326 | 9.5614 |
| F03 | colorkey | 9.4496 | 61 | 0.118 | 0.0 | 0.9058 / 0.9222 | 9.8632 |
| F04 | sam2 | 0.0 | 0 | 0 | 0.0 | 0.8919 / 0.8991 | 0.8049 |
| F05 | sam2 | 0.2907 | 1 | 0 | 0.2907 | 0.8980 / 0.8910 | 0.9193 |
| F05 | colorkey | 0.0 | 0 | 0 | 0.1678 | 0.9027 / 0.8899 | 0.9038 |
| F06 | sam2 | 0.2374 | 1 | 0 | 0.0 | 0.8431 / 0.8169 | 0.9929 |
| F06 | colorkey | 14.2286 | 42 | 0.845 | 4.6515 | 0.5501 / 0.4338 | 4.3994 |
| F09 | sam2 | 2.2392 | 13 | 0.056 | 0.0 | 0.8891 / 0.8967 | 0.7316 |
| F09 | colorkey | 2.2139 | 11 | 0.085 | 0.5035 | 0.8640 / 0.8673 | 1.2671 |

On F01 sam2's bottom row moves exactly with GT's: jitter 0.0 px. The large F03 and F09
numbers come from a few frames, and colorkey has the same frames:
- F03 frames 57–68, where the figure re-emerges from behind the pillar (GT area 57–2776 px; the
  prediction lacks the leg sliver, IoU 0.71–0.93);
- F09 frames 37 (a foot lost, 13 px) and 41 (3 px), during the crossing.
On these frames the GT feet are hidden or the frames are isolated, so the transform's feet
anchors are unaffected (0.0). **The temporal median makes things worse on every fixture**: it
lags moving feet by a frame and lowers IoU by 0.04–0.08, so it stays off.

Other masks: F03 occluder (one click on the pillar, expanded) IoU 0.9853 with sam2 and 0.5398
with colorkey. F04 shadow (one click, not expanded) IoU **0.115** with sam2 and 0.5963 with
colorkey. Expanding the shadow click chose the floor (0.0127); that is why shadows are no
longer expanded.

### WP-03 synthetic clips

Machine: 4 CPU cores, 15 GB RAM, no GPU, Python 3.13. Clips: WP-03's synthetic clips
(`tests/segment_synth.py`, 640x360, H.264-encoded then decoded through `Project.create`, seed
0): `baseline` (48 frames, walk + soft shadow), `occluded` (64 frames, fully hidden behind a
pillar for 15 frames), `two_figures` (48 frames, a second figure crosses in front),
`thin_limbs` (48 frames, 3 px limbs, busy background). They were built before the WP-01
fixtures existed and are kept as extra cases (H.264 noise, which the fixture projects do not
have: their frames are lossless renders). Targets: IoU >= 0.92 (F01–F05, F09), IoU >= 0.85 and
boundary F >= 0.80 (F06). Boundary F is WP-12's `mask_boundary_f` (2 px tolerance); the sam2
rows were scored before the merge with WP-03's own boundary F, which matched it to within
0.007 on the colorkey rows.

Columns: median = 3-frame temporal median; FP px = predicted pixels on frames where the
character is fully hidden (must be 0); char s = backend time for the character masks; total s
= whole stage (character + shadow/occluder + post-processing + writing), from
`logs/segment.json`. colorkey uses one click on the torso (plus one negative click on the other
figure in `two_figures`); `+corrective` adds a negative click on the other figure and a
positive click on the head at frame 28, where they overlap.

| Backend | Seed | Clip | Median | IoU | Boundary F | FP px | char s | total s | Other masks (IoU) |
|---|---|---|---|---|---|---|---|---|---|
| colorkey | 0 | baseline | off | 0.9615 | 0.9571 | 0 | 1.006 | 2.992 | shadow 0.824 |
| colorkey | 0 | baseline | on | 0.9251 | 0.9025 | 0 | 0.984 | 3.147 | shadow 0.771 |
| colorkey | 0 | occluded | off | 0.9287 | 0.9564 | 0 | 1.248 | 2.756 | occluders/o1 0.924 |
| colorkey | 0 | occluded | on | 0.9083 | 0.9227 | 0 | 1.233 | 2.858 | occluders/o1 0.926 |
| colorkey | 0 | two_figures | off | 0.9323 | 0.9226 | 0 | 1.365 | 1.579 | - |
| colorkey | 0 | two_figures +corrective | off | 0.9342 | 0.9247 | 0 | 1.483 | 1.668 | - |
| colorkey | 0 | two_figures | on | 0.9020 | 0.8784 | 0 | 1.167 | 1.561 | - |
| colorkey | 0 | two_figures +corrective | on | 0.9050 | 0.8841 | 0 | 1.469 | 1.759 | - |
| colorkey | 0 | thin_limbs | off | 0.9093 | 0.9166 | 0 | 0.982 | 1.175 | - |
| colorkey | 0 | thin_limbs | on | 0.8542 | 0.7959 | 0 | 0.975 | 1.284 | - |
| colorkey | 1 | baseline | off | 0.9735 | 0.9925 | 0 | 0.98 | 2.756 | shadow 0.804 |
| colorkey | 1 | baseline | on | 0.9367 | 0.9324 | 0 | 0.987 | 3.037 | shadow 0.755 |
| colorkey | 1 | occluded | off | 0.9215 | 0.9507 | 0 | 1.19 | 2.362 | occluders/o1 0.907 |
| colorkey | 1 | occluded | on | 0.9014 | 0.9163 | 0 | 1.109 | 2.473 | occluders/o1 0.910 |
| colorkey | 1 | two_figures | off | 0.9330 | 0.9220 | 0 | 1.107 | 1.289 | - |
| colorkey | 1 | two_figures +corrective | off | 0.9349 | 0.9244 | 0 | 1.451 | 1.625 | - |
| colorkey | 1 | two_figures | on | 0.9023 | 0.8771 | 0 | 1.279 | 1.543 | - |
| colorkey | 1 | two_figures +corrective | on | 0.9053 | 0.8829 | 0 | 1.419 | 1.694 | - |
| colorkey | 1 | thin_limbs | off | 0.9339 | 0.9327 | 0 | 0.937 | 1.134 | - |
| colorkey | 1 | thin_limbs | on | 0.8775 | 0.8085 | 0 | 0.943 | 1.258 | - |
| sam2 | 0 | baseline | off | 0.9716 | 0.9970 | 0 | 290.013 | 568.209 | shadow 0.759 |
| sam2 | 0 | occluded | off | 0.9451 | 0.9938 | 0 | 140.5 | 265.399 | occluders/o1 0.151 |
| sam2 | 0 | two_figures | off | 0.9666 | 0.9911 | 0 | 89.089 | 89.518 | - |
| sam2 | 0 | two_figures +corrective | off | 0.9667 | 0.9925 | 0 | 112.826 | 113.273 | - |
| sam2 | 0 | thin_limbs | off | 0.9326 | 0.9814 | 0 | 88.084 | 88.644 | - |

sam2 rows (WP-03, before one-click expansion) use the whole-figure prompt and its own default settings (Hiera-Tiny, CPU, float32,
`download=False`). The occluder IoU of 0.151 with sam2 is real: one click on the pillar selects
a single stone course, not the pillar; an occluder needs several clicks (or a box prompt, not
implemented) with sam2. It still removed the pillar region it found from the character.

**colorkey** meets every target on both seeds with the median off (lowest margins: `occluded`
0.9215 on seed 1 against 0.92; `thin_limbs` 0.9093 / 0.9189 on seed 0 against 0.85 / 0.80).
It also cleared 0.92 on `occluded` for seeds 2 and 3 (0.9267, 0.9213) in a development run.
**The temporal median lowers IoU on every clip and seed** (by 0.02–0.06), because limbs move
several pixels per frame and the median erodes them; it is therefore off by default.
The corrective clicks change only frames 17–47 (owned by frame 28) and raise IoU slightly
(0.9323 to 0.9342); the remaining crossing error is the other figure's outline, which colorkey
cannot attribute.

**sam2** (Hiera-Tiny, CPU, float32): with one click on the torso it selected the arm (the click
landed on it) and tracked only the arm: baseline IoU **0.1286**, boundary F 0.0737 (416.958 s
for 48 frames). That is SAM's part/whole ambiguity, not a tracking failure. With the
whole-figure prompt (torso, head and, except `thin_limbs`, upper-leg clicks on the same frame)
it meets every target: baseline 0.9716, occluded 0.9451, two_figures 0.9666, thin_limbs
0.9326 IoU / 0.9814 boundary F. Here the corrective clicks barely matter (0.9666 to 0.9667):
SAM 2 had already separated the two figures. CPU speed (character pass, 640x360; the model always runs at 1024x1024; 4 cores): 6.0 s per
frame on `baseline`, the first clip of the run, and 1.8–2.2 s per frame on the other three
clips. The cause of the difference was not investigated (first-run warm-up is a guess, not a
measurement). Peak about 2 GB RAM. No GPU was available, so GPU numbers are not
reported.

## Known limitations

- **colorkey is fixture-only.** It needs flat fills, dark outlines and character colours that
  differ from the background. Background blobs in a palette colour that touch the character are
  absorbed (seen on the busy `thin_limbs` background).
- colorkey cannot tell whose outline a shared outline is: where another figure or an occluder
  touches the character, a 1–3 px band of the other's outline is often included. Occluder
  subtraction removes it for clicked occluders; for crossing figures it costs about 0.3 IoU on
  the 4–6 frames of overlap.
- colorkey re-acquires a character after full occlusion only once >= 40 px are visible, so the
  first sliver frames after reappearing are empty or partial (IoU 0.5–0.8 on 2–4 frames).
- colorkey shadow mode assumes a static camera (temporal-median background); with a pan it will
  fail. Shadow IoU 0.80–0.82 on the soft synthetic shadow at a 50% threshold.
- colorkey occluder mode needs one click per differently coloured part of the occluder.
- **sam2 one-click expansion assumes the character is the largest plausible thing under the
  click.** That holds on every fixture. It can fail when the character stands on, or is part
  of, a larger connected region under half the frame (a character on a small platform it
  merges with, a crowd). Then add clicks on the same frame: with two or more positive clicks
  nothing is expanded. Tuning knobs: `max_area_frac`, `max_border_frac`, `min_main_frac`. A
  close-up character covering more than half the frame is rejected, and the backend falls back
  to the model's own choice (usually a part) with a warning: raise `max_area_frac` or click
  several parts.
- **sam2's own shadow is weak** (`shadow_method="backend"`): one click on F04's soft shadow
  gives IoU 0.115; with a box below the feet 0.055 (it takes the floor). The stage's default
  for sam2 is therefore the photometric shadow (0.9904 on F04). That method needs a static
  background behind the shadow: frames with camera motion fall back to sam2's shadow (with a
  warning), and it is unmeasured on pans because no fixture has a shadow and a pan. It finds no
  shadow painted in its own colour (not a darkening of the floor); use `--shadow-method
  backend` there. A shadow standing still for most of the shot under a character that does not
  move leaves too few frames for the background (`min_samples` = 3): no photometric shadow on
  those pixels. Not run on real footage.
- **sam2 does not keep frames owned by an earlier prompt bit-identical** when a later prompted
  frame is added: on F09 (WP-03's corrective test run with sam2, clicks at frame 50) frames
  0–23 changed by 1–121 px, because the first run's backward pass from frame 26 ran after a
  longer forward pass and the model's memory differs. colorkey keeps them identical. The
  frames frame 50 owns changed (39–71); IoU there 0.9676 before, 0.9660 after; F09 overall
  0.9679 (passes). The corrective clicks there already agreed with the tracked mask (the other
  figure was not in it), so `correction="mask"` changed nothing: same numbers with "clicks".
- The photometric threshold (half the core darkness) is the same rule the fixtures use to make
  their hard GT shadow (coverage >= 0.5), which flatters the F04 number; on real footage the
  "right" edge of a soft shadow is a judgement call.
- sam2 on occlusion entry and exit: the frames where only a sliver of the character is visible
  (F03 57–68) score 0.71–0.93 and their bottom row is off by up to 62 px (colorkey: the same).
- sam2 on CPU is slow: 1.8–6.0 s per frame measured on 4 cores (a 10 s, 24 fps shot takes
  roughly 7–24 min).
  Use `--device cuda` where available. Not measured on a GPU.
- sam2 loads the whole shot into the model session at 1024x1024 float32 (12 MB per frame):
  a 60 s, 24 fps shot needs about 17 GB. Long shots should be split; not handled yet.
- sam2 occluders: one click on WP-03's synthetic pillar (stone courses) segmented one course
  only (IoU 0.151) before one-click expansion. With expansion, F03's pillar gives 0.985. The
  synthetic pillar was not re-run.
- sam2 shadow masks follow the clicked dark region; soft shadow edges are thresholded by the
  model, not by `shadow_threshold` (that parameter is colorkey only).
- colorkey fails F06 (IoU 0.5773, boundary F 0.5664; exempt per the WP-03 brief): thin limbs
  in clutter of the same colour family are not keyed.
- sam2 has been run on the WP-01 fixtures (one click, all frames; table above) and WP-03's
  synthetic clips, but **neither backend has been run on real footage**. The fixtures are
  flat-shaded, so they favour both backends.
- Corrective clicks placed while two figures overlap heavily make colorkey worse: on
  `two_figures` (seed 0, shot IoU 0.9323 without them) the clip's automatic click pair moved
  to frame 30, 32 or 34 gave 0.8676, 0.7867 and 0.8665; at frame 28 it gives 0.9342. The
  automatic positions may land on the other figure there, so part of this may be a bad click.
  Click where the figures are apart.
