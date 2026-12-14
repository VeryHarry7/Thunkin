# Thunkin user guide

Thunkin changes a character's size in an existing animated clip: it lifts the character off the
frames, rebuilds the background behind it, scales it about a stable anchor and puts everything
back. Use it only on video you have the rights to. It never downloads video or images.

The walkthrough uses a synthetic test clip (a stick figure walking left to right on a static
background, 640x360, 72 frames). Make it with:

```
thunkin fixtures generate --out fx --only F01     # fx/F01_walk_static/clip.mp4
```

## 1. One command

```
thunkin run fx/F01_walk_static/clip.mp4 walk --click 40:330:233 --scale 1.6 --backends segment=colorkey
```

- `--click FRAME:X:Y` is a click on the character. Frame numbers count from 0; X and Y are pixels
  from the top left of the full frame. Open any frame in an image viewer to read them (frames are
  in `walk/source/frames/` after the first run; `thunkin init clip.mp4 walk` makes them without
  running anything else). The click can be on any frame of the shot.
- `--scale 1.6` makes the character 60 percent bigger. The range is 0.25 to 3.0.
- The result is `walk/output/e001.mp4` (same size, frame rate and audio as the input) and
  `walk/output/e001_compare.mp4` (original on the left, edited on the right). Add `--no-compare`
  to skip the second video.

`thunkin run` first shows the licensing message once (it is recorded in `$THUNKIN_CACHE/first_run`,
default `~/.cache/thunkin/first_run`).

### Input rules

- MP4, MOV, WebM or anything ffmpeg decodes, or a directory of PNG frames plus `--fps 24`
  (frames are used in natural file-name order and renumbered).
- At most 60 seconds per job; longer clips are refused with the ffmpeg command to cut them.
- Frames larger than 1920x1080 (or 1080x1920) are downscaled with a warning; the output then has
  the downscaled size.

### Which segmentation backend runs

`thunkin run` uses `sam2` (SAM 2.1, Apache-2.0) when the `segment-ml` extra is installed
(`pip install 'thunkin[segment-ml]'`) and its weights are already in `$THUNKIN_CACHE/hf`. It does
not start a download by itself. Otherwise it falls back to `colorkey` and prints a warning:
`colorkey` needs no model but only works on the flat, synthetic test clips and is unreliable on
real footage. Choose explicitly with `--backends segment=sam2` (an unavailable backend is an
error, never a silent fallback) or `--backends segment=colorkey`. With `sam2`, one click usually
selects only the part you clicked on a flat-coloured figure: click two or three different parts
(head, body, legs) by repeating `--click`.

## 2. Re-running costs almost nothing

Everything is kept in the project directory (`walk/`). `thunkin run` records what each stage was
run with in `walk/logs/stage_state.json` and skips every stage whose inputs have not changed:

```
thunkin run fx/F01_walk_static/clip.mp4 walk --click 40:330:233 --scale 1.2 --backends segment=colorkey
```

This redoes only transform, composite and render. Segmentation and the clean plate are reused.
Use `--edit e002` to keep the earlier result next to a new one. `--force plate` re-runs the plate
and what depends on it; the stage names are `shots`, `segment`, `plate`, `transform`, `composite`
and `render`. `thunkin status walk` lists what is done, per shot, character and edit, with
timings.

`--preview` works at half size in a sibling project (`walk_preview`) so you can check clicks and
anchor before spending time at full size; the full-size project is not touched.

## 3. Several shots

A clip with cuts is split into shots (`s000`, `s001`, ...). A click belongs to the shot that
contains its frame, so one click per shot edits every shot (`--shot all`, the default). Shots
without a click are copied unchanged. `--shot s001` edits one shot and refuses clicks in others.

## 4. Fixing a bad mask

Check the mask first:

```
thunkin segment preview walk --shot s000 --out walk_mask.mp4
```

The character is red, the shadow blue, occluders yellow. Then add clicks and run again:

- Part of the character is missing: add `--click` on that part.
- The mask includes something else (the floor, another figure): `--exclude-click FRAME:X:Y` on it.
- The mask goes wrong from some frame on: add a click on a later frame. Each frame follows the
  clicks on the nearest clicked frame.
- The character's shadow should resize with it: `--shadow-click FRAME:X:Y` on the shadow.
- Something passes in front of the character (a pillar, a table): `--occluder-click o1:FRAME:X:Y`.
  It stays in front after the edit.

When `thunkin run` gets click flags it uses exactly those clicks for the shot (it tells you if it
replaces clicks saved earlier with `thunkin segment add-click`). Without click flags it uses the
saved ones, so `thunkin segment add-click walk --shot s000 --frame 60 --x 200 --y 180 --label 0`
followed by `thunkin run clip.mp4 walk --scale 1.6` also works. A faint outline left behind in
the clean background means the mask misses the character's outline: raise `--margin-px`
(default 6).

## 5. Anchors: what stays put when the character grows

- `feet` (default): the lowest point of the mask, smoothed over time, stays on the ground. Use it
  for anything walking or standing on a floor with the feet in view. During a jump the feet
  anchor follows the feet up, so the bigger character jumps exactly as high (in pixels) as the
  original.
- `ground`: the character stays on one ground row, but is free to walk, run and jump along it.
  Use it for characters that travel across the shot, and for medium shots where the feet are
  below the frame. Thunkin works out the row from the frames where the feet are visible; when the
  feet are never visible, give it yourself as `ground:Y`, where Y is the row the feet would touch,
  even if it is below the frame (for example `--anchor ground:402` in a 360-pixel-high clip).
  Without it Thunkin stops and asks rather than guessing. In a jump the bigger character jumps
  proportionally higher (1.4 times as big, 1.4 times as high), as if the whole world were scaled.
  If the camera tilts and the plate stage measured it, the row moves with the scene; otherwise
  Thunkin warns for panning shots.
- `centroid`: the middle of the body stays put. For flying or swimming characters.
- `point:FRAME:X:Y`: a fixed spot (for example the ground under a character who jumps on the
  spot). The point is fixed in the frame; it does not follow a panning camera or a character who
  travels, so use it only for characters that stay roughly in place.

Which one: feet in view and on the ground, `feet`. Walking across the shot, jumping, or feet cut
off by the frame, `ground` (with `ground:Y` if the feet are never in view). Not standing on
anything, `centroid`. `feet` is wrong when the feet are outside the frame; Thunkin warns when it
detects that.

If the enlarged character shivers, raise `--smoothing-frames`. If the enlarged character would
leave the frame it is clipped there, and Thunkin warns.

## 6. Step by step

Each stage has its own command and works on the same project directory, so you can stop after
any of them: `thunkin init`, `shots detect`, `segment add-click` / `segment run` /
`segment preview`, `plate build` / `plate preview`, `transform run`, `composite run`,
`render`. `thunkin --help` and each command's `--help` explain the options.

## 7. When something goes wrong

| Message | What to do |
|---|---|
| `the clip is 75.3 s long; Thunkin handles up to 60 s per job` | cut the clip (the message shows the ffmpeg command) |
| `click (700, 50) ... is outside the 640x360 frame` | use pixel coordinates of the full frame |
| `click on frame 99: the clip has frames 0 to 71` | frame numbers count from 0 |
| `ffmpeg not found` | install ffmpeg or `pip install imageio-ffmpeg` |
| `was made from a different input` | use a new project directory for a different clip |
| `sam2 is not available ... Falling back to the colorkey backend` | install the extra and fetch the weights, or accept colorkey on synthetic clips |
| `anchor 'ground': the character's feet are cut off by the bottom frame edge in every frame` | give the floor row: `--anchor ground:Y` (`run`) or `--ground-y Y` (`transform run`) |
| `shot s000 already has downstream data` | `--force shots` deletes the old shots and what was built on them |
