# Thunkin — Evaluation

Quality is measured, not asserted. This document defines the fixture set, the metrics, and the targets each stage must hit. WP-12 implements the harness; every stage's integration test calls it.

## 1. Why synthetic fixtures

Real animation is copyrighted and has no ground truth. Synthetic clips give us: exact masks, the true background behind the character, the true ground contact point, and known control-point positions. Every stage up to and including Phase 2 can be measured exactly against them. Real clips are used only for the qualitative gate (§5).

## 2. Fixture set (produced by WP-01)

All fixtures are 640×360, 24 fps, 48–96 frames, rendered procedurally with a flat-shaded, outlined cartoon figure (head, torso, two arms, two legs, as polygons/circles with a 2 px dark outline) on a painted-looking background. Each fixture ships with ground truth: `gt/masks/character`, `gt/masks/shadow`, `gt/background` (the plate with no character), `gt/anchor.json` (true ground contact per frame), `gt/control_points.json`.

| ID | Scene | Tests |
|---|---|---|
| F01 `walk_static` | Figure walks left to right, static camera, detailed background | baseline for everything |
| F02 `walk_pan` | Same, camera pans with the figure | plate reconstruction with motion |
| F03 `occluded` | Figure walks behind a pillar, then in front of a table | occluder re-layering, mask through occlusion |
| F04 `shadow` | Figure with a soft drop shadow on a textured floor | shadow selection and transform |
| F05 `jump` | Figure jumps; feet leave the ground for 20 frames | anchor modes, smoothing |
| F06 `thin_limbs` | Figure with 3 px limbs and a busy background | segmentation robustness |
| F07 `cut_off` | Figure's feet are below the frame edge throughout | anchor clamping, warnings |
| F08 `two_shots` | F01 followed by a hard cut to F02 | shot detection, per-shot prompts |
| F09 `two_figures` | Two figures cross paths | selection of one, not both; negative clicks |
| F10 `proportions` | F01 with control points exported per frame | Phase 2 warp and tracking |

Fixtures are deterministic given a seed. Regenerating all ten takes under a minute on CPU (measured: 18.5 s with 4 processes, 41 s serial; ~520 MB on disk).

Note: end-to-end runs decode the lossy `clip.mp4`, so `plate_psnr` there is about 39–40 dB; the 100 dB (cap) figures in the stage tests hold only on the lossless fixture frames.

Ground-truth conventions (full detail in `thunkin/fixtures/README.md`):
- Layout per fixture: `<out>/F01_walk_static/{clip.mp4, project/, gt/}`. `project/` is a valid project directory with lossless `source/frames`, pre-registered shots (camera `unknown`) and default `prompts.json`; `gt/` holds `masks/{character,shadow,occluders/<id>}`, `background/`, `anchor.json`, `control_points.json`, `shots.json`, `meta.json`, all by global frame index.
- **Character masks are visible masks**, not amodal: during full occlusion (F03) the GT mask is zero and `mask_iou` skips those frames (empty GT). Occluders (F03 pillar, F09 second figure) remain in `gt/background`; the plate hole is character ∪ shadow only.
- `anchor.json` entries carry `x, y, grounded, contact_visible, lift_px`. `ground_contact_error` is evaluated only where `grounded` is true.
- Control-point confidence is 1.0 only inside the visible mask; `track_error` is evaluated only where GT confidence is 1.0.
- Shot-detection tests must build a project from `clip.mp4` with `thunkin init`, not use the pre-registered fixture project.

## 3. Metrics

Implemented in `thunkin.eval.metrics`. All take numpy arrays; all are documented with their formula in the docstring.

| Metric | Definition | Used for |
|---|---|---|
| `mask_iou` | mean over frames of \|A∩B\| / \|A∪B\| for non-empty GT masks | segmentation |
| `mask_boundary_f` | boundary F-measure at 2 px tolerance, mean over frames | segmentation (thin limbs) |
| `plate_psnr` | PSNR between produced plate and `gt/background`, computed *only inside the dilated hole* | clean plate |
| `plate_temporal_flicker` | mean over frames of mean abs diff between consecutive plate frames inside the hole, minus the same for `gt/background` | clean plate |
| `plate_outside_hole_residual` | mean abs RGB difference (0–255) between plate and `gt/background` in a 4 px band just outside the recorded hole, mean over frames with a non-empty hole; catches outline pixels left in the plate by a too-small margin (DECISIONS D18) | clean plate |
| `scale_accuracy` | \|measured bbox height ratio − requested factor\| / requested factor, mean over frames with non-empty masks | scale |
| `anchor_jitter` | std over frames of (anchor_t − anchor_{t−1}) − (gt_anchor_t − gt_anchor_{t−1}), on the anchor row y; the GT reference is the visible feet row (`anchor.y − lift_px`), so a feet-anchored transform is not penalised in airborne frames. Measured on the anchors the transform stage recorded (`edits/<edit_id>/cache/anchors.json`) when present, else on the output mask's lowest row, and the row is then marked FALLBACK (D16). When the recorded anchors are a `ground` anchor (`"mode": "ground"`), the reference is the GT ground row (`anchor.y`) in every frame where the character is visible, because that anchor stays on the ground row by design, also mid-jump and with the feet below the frame (D23) | scale, smoothing |
| `ground_contact_error` | mean \|transformed bottom-y − gt_anchor_y\| in px, frames where the figure is grounded and the contact is visible. If no such frame exists because the feet are below the frame (F07), the output's feet row is inferred instead from its top row and the factor, `top_out − 1 + f · (gt_anchor_y − top_src + 1)`, over grounded frames with the character visible and the output not touching the top edge; the row's detail then says "feet cut off" (D23). Before this the row was "not applicable" | scale |
| `shadow_iou` | mean over frames of \|A∩B\| / \|A∪B\| for the shadow mask, over frames where the prediction *or* the GT shadow is non-empty (both empty: skipped). Unlike `mask_iou`, a shadow predicted where GT has none scores 0 on that frame. Not applicable when both are empty everywhere (every fixture but F04) | segmentation (shadow) |
| `occluder_spill` | per frame, predicted-occluder pixels outside the GT occluder dilated 3 px, divided by frame area; mean over frames. Reported for each occluder present in both prediction and GT (DECISIONS D19) | segmentation (occluders) |
| `untouched_identity` | fraction of pixels outside the composite region (per frame: that frame's dilated hole ∪ its transformed layers' alpha > 0) that are bit-identical to the source; must be 1.0. A proportions edit is reported under both the composite and warp rows | composite, cleanup |
| `occluder_integrity` | IoU of occluder pixels in output vs source frame, must be ≥ 0.999 | composite |
| `track_error` | mean Euclidean px error of tracked vs GT control points, frames where GT visible | tracking |
| `warp_target_error` | mean px distance between warped control points and their slider-derived targets | proportion warp |
| `shot_boundary_f1` | F1 of detected vs GT cut frames with ±1 frame tolerance | shots |
| `wall_time_s` | from `logs/<stage>.json` | all |

## 4. Targets

Numbers are Phase 1/2 exit targets on the fixture set using CPU backends unless noted. Integration tests assert these; a failing number fails the test.

| Stage | Metric | Fixtures | Target |
|---|---|---|---|
| shots | `shot_boundary_f1` | F08 | 1.0 |
| shots | `shot_boundary_f1` (no false cuts: expected cut set is empty) | F01–F07 | 1.0 |
| segment | `mask_iou` | F01–F05, F09 | ≥ 0.92 |
| segment | `mask_iou` | F06 | ≥ 0.85 |
| segment | `mask_boundary_f` | F06 | ≥ 0.80 |
| segment | `shadow_iou` (provisional) | F04 | ≥ 0.60 |
| segment | `occluder_spill` | F03 | ≤ 0.001 |
| plate | `plate_psnr` | F01, F04 (static) | ≥ 32 dB |
| plate | `plate_psnr` | F02 (pan) | ≥ 28 dB |
| plate | `plate_temporal_flicker` | F01, F02 | ≤ 1.0 |
| plate | `plate_outside_hole_residual` | F01, F06 | ≤ 1.0 |
| scale | `scale_accuracy` | F01, factors 0.5 / 1.4 / 2.0 | ≤ 0.03 |
| scale | `anchor_jitter` | F01, F05 | ≤ 0.5 px |
| scale | `ground_contact_error` | F01, F04 | ≤ 1.5 px |
| composite | `untouched_identity` | all | 1.0 |
| composite | `occluder_integrity` | F03 | ≥ 0.999 |
| track | `track_error` | F10 | ≤ 2.0 px |
| warp | `warp_target_error` | F10 | ≤ 1.5 px |
| warp | `untouched_identity` | F10 | 1.0 |
| pipeline | `wall_time_s`, 10 s 720p clip, CPU, 8 cores | — | ≤ 600 s |

GPU backends are measured on the same fixtures and reported in the handoff; they have no hard target in CI because CI has no GPU, but they must not be worse than the CPU backend they replace.

## 5. Qualitative gate on real clips

The lead keeps a local set of 5–8 real clips (own work or licensed; listed in `docs/evaluation-log.md` by SHA256 and description only). For each milestone, the lead runs the pipeline and rates every output at full speed:

| Score | Meaning |
|---|---|
| 5 | Indistinguishable from an intentional edit |
| 4 | Minor artifacts noticed only on a second viewing |
| 3 | Usable with minor artifacts (slight halo, line weight, small plate seam) |
| 2 | Obvious artifacts; the edit reads but would not ship |
| 1 | Broken (character floats, plate visibly wrong, tracking lost) |

M1 requires median ≥ 3. M2 requires median ≥ 3 for proportion edits. M3/M4 record the score with no target; the handoff explains what limits it.

## 6. Reports

`thunkin eval run --fixtures all --out reports/<date>.md` produces a Markdown table of every metric vs target with pass/fail, plus contact sheets (`reports/<date>/*.png`) showing source / mask / plate / composite for three sample frames per fixture. Handoffs link the report; reviewers look at the contact sheets, not only the numbers.
