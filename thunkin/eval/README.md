# thunkin.eval

Metrics, targets, the evaluation runner, reports and contact sheets (WP-12). Pure numpy, OpenCV,
Pillow and PyYAML; it never imports torch.

| Module | Contents |
|---|---|
| `metrics.py` | every metric of docs/EVALUATION.md section 3, formula in each docstring |
| `regions.py` | `hole_mask` (dilated character+shadow) and `composite_region` (hole OR transformed-layer alpha): the single definition used by every identity check |
| `targets.yaml`, `targets.py` | the section 4 table as data; a test checks it against the document |
| `runner.py` | `evaluate(project_dir, gt_dir, stages=[...]) -> Report`, `assert_targets(report, stage)`, Markdown rendering |
| `sheets.py` | contact sheets: source / mask / plate / composite for three frames |
| `selftest.py` | `install_gt_outputs`: copy ground truth in as if a perfect pipeline produced it |

## Use

```
thunkin fixtures generate --out fx
thunkin eval run --fixtures fx --out reports/2026-01-01.md      # or --fixtures all
thunkin eval sheet --fixtures fx --out reports/sheets
thunkin eval run --fixtures fx --gt-as-outputs                  # harness self-check
```

In a stage integration test:

```python
from thunkin.eval import evaluate, assert_targets
report = evaluate(project_dir, gt_dir, stages=["segment"])
assert_targets(report, "segment")        # raises with a table of failing rows
```

Row statuses: `pass`, `fail`, `error` (outputs exist but could not be evaluated), `not run`
(outputs missing) and `info` (measured, no target). `assert_targets` fails on `not run` unless
`allow_not_run=True`, so a test that forgot to produce outputs cannot pass vacuously.

## Conventions the runner expects from stages

- Outputs are the ARCHITECTURE section 2 paths; `thunkin.io.project.Project` supplies them.
- A stage counts as having run if its output directory exists. The shots stage additionally needs
  `logs/shots.json`, because fixture projects ship with pre-registered shots that are not a
  detection result.
- `plate_psnr` and the composite region use the hole the plate stage recorded as 0/255 masks in
  `shots/<s>/characters/<c>/cache/holes/%06d.png` (already dilated). Without it the runner dilates
  the GT character-plus-shadow mask by 6 px; each such row says "FALLBACK" in its detail column.
- Output `transformed/` layers are full-frame RGBA; the figure's hard mask is alpha > 127.
- A scale edit is recognised by an `edit.json` with a `scale` operation; its factor selects the
  `factors` rows of the scale targets. An edit that also has a `proportions` operation is reported
  under both the composite and the warp stage.
- `warp_target_error` reads `edits/<id>/cache/warp_eval.json`:
  `{"warped": {frame: {name: [x, y]}}, "targets": {frame: {name: [x, y]}}}` (proposed; not in
  ARCHITECTURE).

## Metric interpretation choices

- `anchor_jitter` is measured on the y of the smoothed anchors the transform stage recorded in
  `edits/<edit>/cache/anchors.json` (row detail "anchors: recorded by transform stage"); if the
  file is missing it falls back to the lowest row of the output mask and the row says
  "FALLBACK (output mask)" (DECISIONS D16). The reference is the GT feet row,
  `round(anchor.y - lift_px)` where the feet are visible, which equals the lowest GT mask row.
  In airborne frames (F05) `anchor.json` holds the ground row below the figure, which a
  feet-anchored transform correctly does not reproduce. For recorded `"mode": "ground"` anchors
  the reference is `anchor.y` (the GT ground row) wherever the character is visible (D23).
- `ground_contact_error` for feet below the frame (F07): when no grounded frame shows the
  contact, the output's feet row is inferred from its top row and the factor,
  `top_out - 1 + f * (anchor.y - top_src + 1)`; frames whose output touches the top edge are
  skipped and the row says "feet cut off" (D23).
- `untouched_identity` is pooled over pixels and uses a per-frame region, not one union over all
  frames: a frame may differ from the source only where its own hole or layers are.
- `occluder_integrity` equals the fraction of GT occluder pixels bit-identical to the source,
  which is the IoU of the occluder in output and source.
- `plate_outside_hole_residual` is measured in the ring `dilate(hole, 4) AND NOT hole` of the
  recorded hole (plate-stage row, same FALLBACK note as the other plate rows). A ghost outline
  left by `margin_px` 0 gives 3.989 on F01 against 0.0 at margin 6. From the lossy `clip.mp4`
  (end to end) it reads about 2.3 on F01 from compression alone, so only lossless stage tests
  assert the 1.0 target.
- `occluder_spill` is reported in the segment stage for each occluder id in the GT `meta.json`
  whose predicted masks exist (`masks/occluders/<id>`); a missing prediction is "not run". It is
  independent of `occluder_integrity`: the GT-dilated allowance is 3 px, and frames with an empty
  GT occluder count every predicted pixel as spill. `colorkey` on F03 measures 0.1077 (target
  0.001), a strict xfail pointing to DECISIONS D17/D19.
- `plate_psnr` is the mean of per-frame PSNRs, capped at 100 dB for identical pixels.

## Known limitations

- Fixtures are the only input; there is no mode for real clips (no ground truth).
- `wall_time_s` is reported per stage log as information; the 600 s pipeline target needs a
  10 s 720p clip and is listed as "n/a" in reports.
- No check of `cleanup/` outputs yet (Phase 3).
- GT masks are visible masks: segmentation of an occluded character is not scored.
- Scale accuracy is measured on the alpha > 127 mask, so heavy feathering shifts the bbox by up
  to a pixel at each end.
- Loading a whole fixture takes about 4 s and a few hundred MB per fixture (frames are held as
  dicts); the CLI evaluates fixtures one at a time.
