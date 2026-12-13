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
a wrong part rather than starting from nothing. (sam2: clicks added to an already-tracked
frame, as in the SAM 2 demo. colorkey: the propagated mask minus regions under negative clicks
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
0.18–0.67. sam2 was not run on the fixtures (see below).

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

sam2 rows use the whole-figure prompt and its own default settings (Hiera-Tiny, CPU, float32,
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
- **sam2 needs more than one click on stylised figures.** A single click on a flat part (arm,
  torso) is ambiguous and SAM selects the part. The CLI help and this README tell users to click
  two or three distinct parts (head, torso, legs).
- sam2 on CPU is slow: 1.8–6.0 s per frame measured on 4 cores (a 10 s, 24 fps shot takes
  roughly 7–24 min).
  Use `--device cuda` where available. Not measured on a GPU.
- sam2 loads the whole shot into the model session at 1024x1024 float32 (12 MB per frame):
  a 60 s, 24 fps shot needs about 17 GB. Long shots should be split; not handled yet.
- sam2 with a single click on an occluder made of several fills (pillar with stone courses)
  segmented one course only (occluder IoU 0.151). Occluders need several clicks with sam2.
- sam2 shadow masks follow the clicked dark region; soft shadow edges are thresholded by the
  model, not by `shadow_threshold` (that parameter is colorkey only).
- colorkey fails F06 (IoU 0.5773, boundary F 0.5664; exempt per the WP-03 brief): thin limbs
  in clutter of the same colour family are not keyed.
- sam2 has not been run on the WP-01 fixtures (CPU time, about 2–6 s per frame); its numbers
  are on WP-03's synthetic clips only. Neither backend has been run on real footage.
- Corrective clicks placed while two figures overlap heavily make colorkey worse: on
  `two_figures` (seed 0, shot IoU 0.9323 without them) the clip's automatic click pair moved
  to frame 30, 32 or 34 gave 0.8676, 0.7867 and 0.8665; at frame 28 it gives 0.9342. The
  automatic positions may land on the other figure there, so part of this may be a bad click.
  Click where the figures are apart.
