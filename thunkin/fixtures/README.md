# thunkin.fixtures

Synthetic clip generator with exact ground truth (WP-01). Pure numpy, Pillow and OpenCV; no
models, no downloads, no media from existing shows. Everything is deterministic from `--seed`.

```
thunkin fixtures generate --out fx/ [--only F01,F03] [--seed 0] [--jobs N]
python scripts/fixture_sheet.py --out reports/fixture_sheets      # contact sheets
```

In tests, use the session fixture `fixture_set` (tests/conftest.py): it generates all ten once and
returns a `FixtureSet` with `.project(id)`, `.project_dir(id)`, `.gt_dir(id)`, `.video(id)`.

## Output layout (per fixture, `<out>/F01_walk_static/`)

```
clip.mp4                                  lossy encode of the frames
project/                                  a valid project directory (created with Project.create)
  source/frames/%06d.png                  the LOSSLESS renders (replace the decoded mp4 frames)
  shots/s001/shot.json                    camera "unknown" (the true camera is in gt/shots.json)
  shots/s001/characters/c1/prompts.json   default clicks so stages run with no user input
  shots/s001/characters/c1/tracks/control_points.json   F10 only: user_placed seeds
gt/
  masks/character/%06d.png                visible character mask, 0/255, global frame index
  masks/shadow/%06d.png                   visible shadow (all zero unless the scene has one: F04)
  masks/occluders/<id>/%06d.png           F03 pillar (o1); F09 the second, nearer figure (o1)
  background/%06d.png                     scene with character and shadow hidden
  anchor.json  control_points.json  shots.json  prompts.json  meta.json
```

`fixtures.json` in the output root records seed and generation timings. Reader helpers:
`read_gt_masks`, `read_gt_background`, `read_gt_json` in `thunkin.fixtures.export`.

## Ground-truth definitions

- Masks are the hard mask from 2x supersampled coverage (more than 50 percent of a pixel).
  `character` is the **visible** character: pixels hidden behind an occluder are not set.
- `background` is the same scene rendered with the figure and its shadow hidden. Props, the F03
  pillar and the F09 second figure remain in it. Outside the figure, shadow and anti-aliased
  occluder edges, frame and background are bit-identical.
- `anchor.json`: `frames[i] = {x, y, grounded, contact_visible, lift_px}`. `y` is the ground
  contact row; when `contact_visible` it equals the lowest row of the character mask, and `x` is
  the section 6 raw anchor (mean x of the bottom 3 percent of the mask bbox). When the contact is
  hidden (F03 behind the pillar), cropped (F07, `y` > 359) or the figure is airborne (F05,
  `grounded` false; `y` is the ground row below the figure) `x` is the pelvis x.
- `control_points.json` follows `schemas/control_points.json`: `tracked[frame][name] =
  [x, y, confidence]`, confidence 1.0 if the point is inside the visible character mask, else 0.0
  (occluded or off-frame). Index coordinates: pixel centres at integer positions. `l_` / `r_` are
  the figure's image-left / image-right sides. `user_placed` is empty except in F10, where it holds
  the rounded ground-truth points at the click frame (also written into the project).
- `shots.json`: `cut_frames` are the first frame of each later shot; `shots[].camera` is the true
  camera. The project's `shot.json` files are pre-registered from this so prompts have a home;
  shot detection (WP-02) must not read them.

## The ten fixtures

| ID | Notes |
|---|---|
| F01 walk_static | 72 frames, figure walks left to right, static camera |
| F02 walk_pan | 72 frames, camera pans 5 px/frame (exact integer crop of a wide plate) |
| F03 occluded | 96 frames; a 150 px pillar hides the whole figure for 18 consecutive frames (39-56); walks in front of a table (part of the plate) |
| F04 shadow | soft elliptical shadow on a plank floor with strong texture |
| F05 jump | airborne for exactly 20 frames, peak 70 px |
| F06 thin_limbs | limbs 3 px wide in total (1 px outline); reed-like strokes of limb-like colour everywhere |
| F07 cut_off | floor at y = 402, below the 360 px frame: knees and feet are below the frame edge throughout |
| F08 two_shots | 48 frames of F01-style static, hard cut at frame 48 to 48 frames of F02-style pan |
| F09 two_figures | two figures cross; the nearer one (o1) is in front; prompts: positive on c1, negative on o1 |
| F10 proportions | identical pixels to F01, plus `user_placed` control-point seeds in the project |

## Known limitations

- The figure is a front-on stick-and-capsule cartoon with a scissoring walk; it is not a profile
  walk and not pretty. Feet skate slightly (travel speed is not tied to stride exactly).
- F10 is F01 re-exported, not a different scene (the planning table defines it that way).
- Hard masks use 2x supersampling, so anti-aliased edge pixels have only five coverage levels.
- Backgrounds are static painted plates with fixed grain; there is no temporal noise, parallax or
  lighting change. Real clips will be harder.
- The full set takes about 520 MB on disk (lossless PNGs, ground-truth background per frame).
- `manifest.json` source sha256 is that of `clip.mp4`, whose decoded frames differ slightly from
  the lossless `source/frames` (the generator checks PSNR >= 30 dB between them).
