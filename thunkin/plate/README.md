# thunkin.plate

Clean background plate (WP-04): every frame of a shot with the character and its shadow removed.
Reconstruction from other frames comes first; only pixels that no frame ever showed are
inpainted. Pure numpy and OpenCV, CPU only, no weights, no downloads.

```
thunkin plate build <project> --shot s001 --char c1 [--backend median+telea] [--margin-px 6]
thunkin plate preview <project> --shot s001 --char c1 --out plate.mp4 [--compare]
```

## What the stage does (`run.build_plate`)

1. Reads `masks/character` and, if the directory exists, `masks/shadow` through
   `Project.read_masks` (works unchanged with WP-03 masks; tests use the fixtures' GT masks).
2. Hole = `dilate(character ∪ shadow, margin_px)` with a disk of radius `margin_px`
   (`holes.py`). Occluder masks are not part of the hole.
3. Camera analysis (`camera.py`): per-frame global translation estimated on non-hole pixels only
   (phase correlation init, masked Lucas-Kanade sub-pixel refinement, each frame matched to a
   keyframe so error does not accumulate). Classification: `static` (all offsets within 0.5 px),
   `pan` (a translation explains the background: median aligned residual <= 6 grey levels),
   `other` (anything else). Written to `shot.json` (`camera`) via `Project.write_doc`.
4. Runs the backend, checks the contract (every frame, uint8 HxWx3, bit-identical outside the
   hole; violation raises `ContractError`), writes `plate/%06d.png` via `Project.write_frames`.
5. Cache (ARCHITECTURE section 2): `shots/<shot>/characters/<char>/cache/holes/%06d.png` (the
   dilated hole as 0/255 masks; the eval harness reads it, `run.read_holes`) and
   `shots/<shot>/characters/<char>/cache/camera.json` (offsets, residuals, keyframes;
   `run.read_camera`). Log: `logs/plate.json` (`StageLog`), including
   `stats.reconstructed_px` / `stats.inpainted_px` and any warnings.

Offsets convention: `frame_t(x, y) == mosaic(x + dx_t, y + dy_t)`, first frame `(0, 0)`; a
camera panning right 5 px/frame has `dx_t = 5 t`.

## Backends (`BACKENDS`, `thunkin.plate.get(name, **kwargs)`)

| Backend | What it does | Device | Weights | License |
|---|---|---|---|---|
| `median+telea` (default) | `static` → `median`, `pan` → `aligned_median`, `other` → per-frame Telea with a warning; never-seen pixels → Telea | CPU | none | project |
| `median` | masked temporal median assuming a locked-off camera; Telea fills never-seen pixels once on the median plate (same fill in every frame) | CPU | none | project |
| `aligned_median` | frames placed on a mosaic at their offsets, masked median, Telea on never-seen mosaic pixels, cropped back per frame | CPU | none | project |
| `telea` | OpenCV `INPAINT_TELEA` per frame, no temporal information: the floor | CPU | none | OpenCV (Apache-2.0) |

Shared constructor kwargs: `camera` (a `CameraAnalysis`; the runner passes its own so analysis
runs once), `inpaint_radius` (5). Median backends also take `fallback` (`"telea"`) and `snap_px`
(0.05: offset components within 0.05 px of an integer are snapped so integer pans are copied
bit-exactly; fractional offsets are resampled bicubically, with the valid mask shrunk 2 px so no
hole pixel leaks into the median).

The median ignores hole pixels per frame (uint16 sort with a sentinel, then the median of the
valid count), it never averages them in.

## Measured results

Machine: 4 cores, 15 GB RAM, no GPU, Python 3.13, OpenCV 5.1.0. Other jobs shared the machine
(load average 4 to 9), so times are upper bounds. GT masks stand in for segmentation, and
`margin_px` is 6. Produced by `python scripts/plate_eval.py --fixtures <fx>`; times are the build
only (in memory, no PNG I/O).

Each cell reads `PSNR / pooled PSNR / flicker`:
- `PSNR` and `flicker` are the canonical `thunkin.eval.metrics` values (WP-12). PSNR is the mean
  of per-frame PSNRs inside the dilated hole, capped at 100 dB when the plate is exact. Flicker is
  measured over pixels inside the hole in both consecutive frames, minus the GT's own change.
- `pooled PSNR` pools the MSE over all hole pixels of all frames before taking the log (`inf`
  when exact). It is shown because it does not let a few exact frames hide errors in others.

| Fixture | Shot | Camera | `median+telea` | `median` | `aligned_median` | `telea` |
|---|---|---|---|---|---|---|
| F01 walk_static | s001 | static | **100 / inf / 0.000** | 100 / inf / 0.000 | 100 / inf / 0.000 | 28.97 / 28.76 / 3.385 |
| F02 walk_pan | s001 | pan | **100 / inf / 0.000** | 27.21 / 26.88 / -4.781 | 100 / inf / 0.000 | 28.92 / 28.86 / -1.380 |
| F03 occluded | s001 | static | 100 / inf / 0.000 | 100 / inf / 0.000 | 100 / inf / 0.000 | 22.72 / 21.75 / 5.179 |
| F04 shadow | s001 | static | **100 / inf / 0.000** | 100 / inf / 0.000 | 100 / inf / 0.000 | 26.28 / 26.12 / 4.092 |
| F05 jump | s001 | static | 100 / inf / 0.000 | 100 / inf / 0.000 | 100 / inf / 0.000 | 25.60 / 24.18 / 4.921 |
| F06 thin_limbs | s001 | static | 100 / inf / 0.000 | 100 / inf / 0.000 | 100 / inf / 0.000 | 21.68 / 21.58 / 10.557 |
| F07 cut_off | s001 | static | 100 / inf / 0.000 | 100 / inf / 0.000 | 100 / inf / 0.000 | 30.37 / 30.29 / 2.875 |
| F08 two_shots | s001 | static | 100 / inf / 0.000 | 100 / inf / 0.000 | 100 / inf / 0.000 | 27.64 / 27.52 / 3.661 |
| F08 two_shots | s002 | pan | 100 / inf / 0.000 | 27.60 / 27.48 / -4.680 | 100 / inf / 0.000 | 29.05 / 28.93 / -1.348 |
| F09 two_figures | s001 | static | 90.17 / 29.26 / -1.392 | 90.17 / 29.26 / -1.392 | 59.60 / 29.24 / -1.214 | 26.17 / 24.09 / 3.998 |

Targets (EVALUATION section 4) are PSNR >= 32 dB on F01/F04, >= 28 dB on F02, and flicker <= 1.0
on F01/F02. The default meets all of them through the harness: `tests/integration/test_plate.py`
runs `evaluate(..., stages=["plate"])` and `assert_targets`, and every row says
"hole: recorded by plate stage".

Build time with the default backend is 0.3 to 0.6 s per 48 to 72 frame 640x360 shot; `telea` takes
0.7 to 1.3 s. Through the CLI on F02 (72 frames), `logs/plate.json` recorded read 0.55 s, camera
1.04 s, build 0.60 s, check 0.39 s, write 4.54 s (PNG encoding in `Project.write_frames`), total
7.15 s.

Why so many `inf`: the fixtures' backgrounds are static paintings with pixel-exact ground truth
and the figure walks across the frame, so every hole pixel is uncovered in some frame and the
masked median returns the exact value. On the pans the estimated offsets are within 0.0034 px of
the true 5 px/frame (`camera.json`), so the integer path is exact. Disabling the snap
(`snap_px=0`) still gave `inf` on F02 because OpenCV's warp quantises positions to 1/32 px.

Notes on the rows:
- `median` on a pan is wrong by design (it assumes a static camera): 27.21 dB. The default picks
  `aligned_median` there.
- F04: the hole uses the shadow's 50 percent contour, so the soft penumbra beyond the 6 px margin
  stays in the source pixels: on average 244.5 px per frame differ from GT outside the hole, by
  at most 2 grey levels, and at margin 8 none do. This is invisible, but it is still there. A
  flicker measured over the union of consecutive holes (the earlier local definition) saw it as
  0.019; the canonical definition, over pixels in both holes, gives 0.000.
- F09 (90.17 dB canonical, 29.26 dB pooled): the nearer second figure (occluder `o1`) is part of
  the GT background, and where it crosses c1's hole the median removes it (it moves) while the GT keeps it. Those pixels are
  1.2 % of the hole; excluding them the pooled PSNR is 45.98 dB. The per-frame mean barely sees
  this because most frames are exact (100 dB cap). The compositor re-layers occluders
  from the source on top (ARCHITECTURE section 7), so this does not reach the output.

Sub-pixel pans (synthetic clips from `tests/plate_helpers.py`, 320x180, 24 frames, bicubically
resampled wide plate; F02 itself is integer):

| Camera speed | Offset error (max) | `median+telea` (sub-pixel) | `aligned_median`, offsets rounded to integers |
|---|---|---|---|
| 2.5 px/frame | 0.0034 px | 51.73 / 51.03 dB / -0.033 | 43.97 / 40.06 dB / -0.064 |
| 2.3 px/frame | 0.0495 px | 47.60 / 47.02 dB / -0.049 | 43.54 / 40.49 dB / -0.078 |
| -1.7 px/frame | 0.0751 px | 47.02 / 46.24 dB / -0.225 | 43.80 / 40.79 dB / -0.213 |

Cells read canonical PSNR / pooled PSNR / flicker. Integer alignment plateaus around 44 dB
canonical (40 dB pooled), not the 28 dB the brief guessed; this texture is gentler than real line
art. Sub-pixel alignment adds 4 to 8 dB canonical (6 to 11 dB pooled). `tests/unit` asserts at
least 45 dB and at least a 5 dB gain at 2.5 px/frame (canonical).

Synthetic 1 %/frame zoom: classified `other`. The default falls back to per-frame Telea
(25.76 / 24.47 dB / 4.956), while a plain median would have scored better (30.39 / 28.65 dB /
-1.709) on this small zoom. See limitations.

## When the background is never revealed

Reconstruction only works for pixels the character uncovers at some point. If the figure barely
moves (an F07-style framing with a standing character, a short hold, a character that turns on the
spot), part of the hole is never seen and must be invented. The default then uses OpenCV Telea,
which propagates the surrounding colours inward: flat fills look fine, texture and lines do not.
It does not continue lines or invent structure, so a fence, a horizon line or a floor pattern
behind the character becomes a soft, figure-shaped smudge. Measured on F01 cut to its first N
frames (the figure moves about 4.6 px/frame):

| Frames | Never-revealed share of hole | PSNR whole hole (pooled) | PSNR never-revealed pixels only (pooled) |
|---|---|---|---|
| all 72 | 0.0 % | inf | n/a |
| 8 | 15.2 % | 38.53 dB | 30.35 dB |
| 4 | 60.6 % | 32.96 dB | 30.57 dB |
| 2 | 82.9 % | 31.39 dB | 30.57 dB |

On F01's soft grass and sky, Telea's around 30.5 dB is not bad, but these fixtures are kind to it
(no outlines behind the figure). See `docs/handoffs/WP-04-sheets/F01_walk_static_first4_median_telea.png`:
the plate reads as plausible grass at thumbnail size, and the error map shows the whole body.
On real line-art backgrounds expect a visible smear. The stage warns (in `logs/plate.json` and
on the CLI) when more than 5 % of hole pixels were inpainted, and reports `inpainted_px`. Because
the inpainting is done once on the median plate / mosaic, the invented region at least does not
flicker. The fix is a learned inpainter for exactly that residual (below), or keeping the edit
small enough that the original silhouette stays covered.

## Learned inpainting backends: survey (not implemented in this session)

The brief's optional flow- or diffusion-based backend was not built: this machine has no GPU,
and no option was both commercially licensed and runnable without downloading weights. Licenses
as published upstream (checked December 2026; re-check before adopting):

| Candidate | Kind | License | Usable? | CPU feasibility at 640x360 |
|---|---|---|---|---|
| ProPainter | flow + transformer video inpainting | NTU S-Lab License 1.0 (non-commercial) | **no** (D14) | slow but possible; not tried |
| DiffuEraser | diffusion video inpainting | Apache-2.0 code, but uses ProPainter as its prior and Stable-Diffusion-class weights | no as shipped (ProPainter prior); GPU-class | not feasible on 4 CPU cores |
| E2FGVI | flow-guided video inpainting | not confirmed in this session | unknown | not tried |
| LaMa (big-lama) | single-image inpainting (Fourier convolutions) | Apache-2.0 | yes | ONNX export in the OpenCV model zoo (needs OpenCV >= 5.0, which this environment has) runs with `cv2.dnn` and no torch |

Recommendation: add `median+lama`, which uses LaMa as the fallback for the never-seen residual
on the median plate or mosaic. It is the residual that needs help, and LaMa is per-image, so
temporal stability comes from inpainting the mosaic once. It needs a pinned-SHA256 download into
`$THUNKIN_CACHE`, a `plate-ml` extra only if it needs more than OpenCV, and tests that skip when
the weights are absent. No numbers exist for it, because it was not run.

## Known limitations

- Hole = character ∪ shadow only. Moving occluders (F09's second figure) inside the hole are
  removed by the median; harmless after compositing, but it lowers the plate PSNR.
- Camera model is pure 2-D translation. Zoom, rotation, parallax, handheld roll and lighting
  changes classify as `other`, and the default then falls back to per-frame Telea (flickery,
  smeared). A homography-aligned median would handle zooms and is the next step.
- `other` is decided by thresholds (0.5 px static, 6 grey levels residual) tuned on fixtures
  and synthetic clips only, not on real footage.
- Soft shadows: only the shadow mask (and margin) is removed; any penumbra outside it stays.
- The median needs the background to be visible in at least one frame and, for a robust value,
  in more frames than it is contaminated. A background that changes over the shot (animated
  water, flicker) is averaged into one static plate.
- Memory: all frames of the shot are held in memory (T x H x W x 3 bytes; a 240-frame 720p shot is
  about 660 MB) and the median works in stripes of about 64 MB.
- PSNR inside the hole cannot see a ghost outline left outside the hole. With `margin_px` 0 on F01,
  pooled PSNR stays `inf` but the union-of-holes flicker rose to 1.347, because 223 anti-aliased outline pixels per frame
  stay in the plate. Margin >= 1 removes them on F01 and F06. Check the contact sheets, not only
  the PSNR.
