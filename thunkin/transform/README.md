# thunkin.transform

Lifts the character (and its shadow) off the source frames and changes its size. Phase 1 supports
one operation, `scale`; the proportion warp (Phase 2) and redesign (Phase 4) will plug in as
further `LayerTransform` backends.

```
thunkin transform run <project> --shot s001 --char c1 --edit e001 --scale 1.4            # feet
thunkin transform run <project> --shot s001 --char c1 --edit e001 --scale 1.4 --replace \
    --anchor point --anchor-point 320,402                                                 # point
thunkin transform run <project> --shot s001 --char c1 --edit e002 --scale 1.4 --anchor ground   # ground
thunkin transform run <project> --shot s001 --char c1 --edit e003 --scale 1.4 \
    --anchor ground --ground-y 402                                                      # ground, feet cut off
thunkin transform run <project> --shot s001 --char c1 --edit e001                         # rerun edit.json
```

`--scale` creates `edits/<edit>/edit.json` (one `scale` operation; `backends.transform` =
`affine`). Without `--scale` the existing `edit.json` is run as it is. With `--scale` on an existing
edit you must add `--replace`. Any operation type other than `scale` is a hard error
(`ContractError`), including `proportions` and `redesign`, which the schema knows but this build
does not implement.

| Module | Contents |
|---|---|
| `layers.py` | `extract_layers(project, shot, char)`: cropped RGBA `layers/character` and `layers/shadow` + `index.json` (alpha = hard mask; source colour) |
| `anchor.py` | `feet`, `centroid`, `point`, `ground` anchors; balanced moving median; gap fill; bottom-edge clamp and warning |
| `scale.py` | `ScaleTransform` (registered as `transform`/`affine`), `scale_layer` |
| `run.py` | `run_transform`, `write_edit`, `read_edit`, `check_operations` |

Outputs: `layers/{character,shadow}` (cropped), `edits/<edit>/transformed/{character,shadow}`
(full-frame RGBA, every frame of the shot, fully transparent where the character is absent),
`edits/<edit>/cache/anchors.json` (`mode`, `anchors`: the smoothed anchors used, `{frame: [x, y] | null}` by global frame index, plus raw and smoothed per frame; not a contract; the eval harness measures `anchor_jitter` on it) and
`logs/transform.json` (timings, warnings, counts of clamped / interpolated / held / clipped frames;
for `ground` also `ground_row`, `ground_row_source`, `ground_row_follows_camera`,
`camera_analysis`). For `ground`, `anchors.json` also holds `ground_row`, `ground_row_source`
(`anchor_point` or `feet`), `ground_row_frames`, `ground_row_follows_camera` and `cut_off_frames`;
the other modes' files are unchanged.
Masks are read only through `Project.read_masks`; shadow masks are optional (without them the
shadow layers are transparent).

## Anchors: what stays put while the character changes size

Scaling always happens about one point per frame, the anchor. Everything else moves towards it
(smaller) or away from it (bigger).

- **`feet` (default).** The point where the character touches the ground: the lowest row of the
  character, at the middle of whatever is in the bottom 3 percent of its height. A resized
  character keeps standing on the same spot of the ground, which is what makes a size change read
  as real. Use it for walking, standing, sitting: anything with the feet on the ground and in view.
  During a jump the feet anchor follows the feet up, so the jump height in pixels stays as it was
  (the bigger character jumps exactly as high as the original did).
- **`centroid`.** The middle of the character's body. The character grows or shrinks around its
  middle. Use it for characters that do not stand on anything: flying, swimming, falling, or a
  head-and-shoulders shot.
- **`point`.** A fixed point you give in source pixels (`--anchor-point X,Y`), the same in every
  frame. Give a spot on the ground where the character stands; `Y` is the row the feet touch, and it
  may be below the frame (for a shot that cuts the feet off, estimate where the floor is). Use it when
  the feet are not a reliable reference: a jump on the spot (the bigger character then also jumps
  proportionally higher, like a scaled-up world), or feet cut off by the frame. Because the point is
  fixed, the character's whole path is scaled about it too: a character that walks across the shot
  walks `factor` times as far and can leave the frame. In this build the point does not follow a
  moving camera (that needs point tracking, WP-09); with a panning shot a warning is logged.
- **`ground`.** A fixed ground row; the character is free to move along it. The anchor's `y` is the
  row the feet stand on and stays the same in every frame; its `x` follows the character (the
  middle of the feet, or of the lowest visible part of the body when the feet are cut off), steadied
  like `feet`. Use it for characters that walk or run across the shot, for jumps, and with
  `--ground-y` for shots that cut the feet off. The row is `--ground-y Y` when you give it
  (`anchor_point[1]` in `edit.json`; `anchor_point[0]` is not used and the CLI writes 0); otherwise
  it is measured: the median lowest row over the frames where the feet are visible (the character
  does not touch the bottom frame edge) and on the ground (within 2 percent of the character's
  height, at least 2 px, of the 90th percentile of those rows, so mid-jump frames are left out). If
  the feet are cut off in every frame and no row is given, the run stops and asks for `--ground-y`;
  it does not guess. During a jump the anchor stays on the ground row, so **the jump height grows
  with the factor** (a 1.4x character jumps 1.4x as high), unlike `feet`, which keeps the original
  jump height in pixels. Camera: if the plate stage measured a vertical camera motion (its
  `cache/camera.json`, camera `pan`, vertical range at least 1 px), the row is a fixed row in the
  scene and moves with the camera (a given `--ground-y` is read in the shot's first frame). If the
  shot is marked `pan` or `other` and there is no camera analysis, or the camera is `other` (not a
  plain translation), a warning says the row may be wrong. A horizontal-only pan needs nothing.

Steadying: the `feet` and `centroid` anchors (and the `ground` anchor's x) are smoothed over `smoothing_frames` frames (default 7)
so the resized character does not shiver when the mask boundary flickers. Frames where the
character is missing are skipped; gaps of up to 12 frames are bridged by a straight line between
the anchors either side, and longer gaps (or missing frames at the shot start/end) hold the nearest
anchor. If the resized character still shivers, raise `--smoothing-frames`; `1` turns smoothing off.

Feet cut off by the frame: when the character touches the bottom edge of the frame, its true feet
are not visible. The `feet` anchor then uses the bottom edge of the frame, and one warning per shot
says so and recommends `point`. With a bigger factor the character will appear to stand too high
(by about `(factor - 1) x` the distance from the frame edge to the real floor; for F07 at 1.4 that is
about 17 px).

Clipping: a character enlarged past the frame edge is cut off at the edge, never moved back in; a
warning counts the frames where that happens.

## Precise semantics (ARCHITECTURE section 6)

- Raw feet anchor: `x` = mean x of mask pixels in the bottom `max(1, round(0.03 * bbox height))`
  rows, `y` = lowest mask row (identical to the fixtures' GT definition). Centroid: mean x, mean y.
- Smoothing: centered moving median of x and y separately, over `smoothing_frames`, ignoring frames
  with no mask. The window is kept balanced: it uses the same number of valid frames before and
  after the frame (the nearest ones inside the window). At the shot edges and next to a missing
  frame it therefore shrinks symmetrically rather than becoming one-sided, because a one-sided
  median drags a moving anchor (a walking character's x) behind the character. Measured on F01
  with window 7: a one-sided median puts frame 71's anchor x at 547.2 against the raw 567.5
  (20.3 px behind; 1.7 px at frame 0); the balanced window gives the raw value at both. The cost: the first and last `(smoothing_frames - 1) / 2`
  frames of a shot are smoothed less (frame 0 not at all). An even window acts like the next lower
  odd one.
- Gaps: linear interpolation across `None` gaps of at most 12 frames; beyond that (and before the
  first / after the last anchor) the nearest value is held.
- Pivot: pixel centres are on integers. For `feet`, `point` and `ground` the scale is centred on the bottom
  *edge* of the anchor row, `(x, y + 0.5)`, so the lowest row of the character stays the lowest row
  at every factor; centring on the pixel centre instead puts the feet one row low at factor 2.0
  (F01 `ground_contact_error` 1.0 px instead of 0.0). For `centroid` the pivot is the anchor itself.
- `T = translate(p) . scale(f) . translate(-p)` in source coordinates, drawn on a full-frame canvas.
  The shadow layer uses the same `T`, so it stays attached to the feet.

## Resampling

Premultiplied alpha throughout (no dark fringes from transparent pixels).

- Enlarging (f > 1): `cv2.warpAffine` with Lanczos (8x8) straight from the cropped layer to the
  full-frame canvas. Colour is recovered by dividing by the unclipped alpha, so Lanczos overshoot
  does not brighten flat fills next to the edge (it did, by up to 53 grey levels, before that fix).
- Reducing (f < 1): `cv2.resize` with area averaging (anti-aliased), then the residual affine
  (scale `f / achieved ratio`, about 1, plus the sub-pixel placement) with a bilinear warp.
  `warpAffine` itself has no area mode.
- f = 1: returned unchanged (bit-exact).
- Deterministic: identical inputs give byte-identical PNGs (tested).

Line-art-friendly upscaling was not added. OpenCV's `dnn_superres` models need the contrib build
(`opencv-contrib-python`) and separately downloaded weights, and they are trained on photographs,
not flat-shaded line art. So the enlargement is plain Lanczos. Round-trip check on three F01 frames
(scale up, scale back down, PSNR inside the eroded mask): Lanczos 26.47 dB at 1.4 and 26.05 dB at
2.0; bicubic 27.19 / 25.88 dB; bilinear 24.23 / 24.14 dB. Lanczos and bicubic are within 0.7 dB of
each other; bilinear is clearly worse.

## Backends

| Name | Operation | Device | Weights | License |
|---|---|---|---|---|
| `affine` | `scale` | CPU (OpenCV) | none | n/a (OpenCV: Apache-2.0) |

Measured on the fixtures (GT masks standing in for segmentation; 4-core machine): one 72-frame
640x360 shot takes about 2.2 s to 3.4 s for layers, anchors, warp and writing.

## Known limitations

- **Line weight scales with the character.** Geometrically, the 2 px outline of the fixtures
  becomes 2.8 px at 1.4, 4 px at 2.0 and 1 px at 0.5 (visible in the F01 contact images). Next to unscaled characters drawn with the original line
  weight this is visible. Fixing it needs either a morphology pass (DECISIONS O3) or the Phase 3
  generative cleanup.
- Enlarged line art is interpolated, not redrawn: edges are smooth but softer than a native
  drawing at that size.
- `ground` measured on the fixtures (GT masks, `pytest -s tests/integration/test_transform_ground.py`):
  F05 at 1.4 and 2.0: `ground_contact_error` 0.0 / 0.0 px, `anchor_jitter` 0.0 / 0.0 px;
  F07 at 1.4 with `--ground-y 402`: `ground_contact_error` 0.219 px (feet clamped with `feet`:
  17.14 px), `scale_accuracy` 0.00166 (feet 0.00149); F01 at 1.4 without a row: identical to `feet`
  (anchors within 0.5 px, every harness row equal). The y jitter of `ground` is zero by
  construction (a constant row); what it can get wrong is the row itself. With `ground` the jump is
  scaled, so on F05 at 2.0 the figure leaves the top of the frame in 19 frames and
  `scale_accuracy` (no target on F05) is 0.061 against 0.016 with `feet`.
- `ground` is one row per shot: a character that walks towards or away from the camera (the floor
  row changes with depth), stairs, slopes and a character standing on a table then the floor are
  not handled. Use separate shots or `feet`.
- `ground` follows a tilting camera only when the plate stage measured it as a pan (a translation).
  Zooms and rotations (`other`) are not followed; a warning says so.
- `point` is a fixed point in the frame: no tracking (WP-09), so it is only right for a locked-off
  camera, and the character's path is scaled about it (see above). On F05 at 2.0 with the take-off
  point, the walking figure is pushed partly out of the frame on both sides and the measured
  `ground_contact_error` is 18.95 px (0.0 px at 1.4).
- Mask noise is not removed by anchor smoothing. The anchor becomes steady, but the layer's own
  boundary flicker is scaled by the factor. With 1 px random erode/dilate noise on F01 at 1.4, the
  harness's `anchor_jitter` (measured on the output's bottom row) is 1.22 px with smoothing 1 and
  1.61 px with smoothing 7.
- At the first and last `(smoothing_frames - 1) / 2` frames of a shot the anchor is smoothed less
  (see above).
- Only one `scale` operation per edit; several are rejected (combine the factors).
- All layers of a shot are held in memory (about 0.9 MB per frame at 640x360 RGBA, times four
  layer sets); long 1080p shots will need streaming.
- The character's horizontal stride is not scaled with `feet`: an enlarged walking character
  covers the same ground per step as the original, so its feet slide slightly relative to the
  ground (the anchor x follows the original feet).
