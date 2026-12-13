# Thunkin — Decisions and open questions

Closed decisions are not reopened inside a work package. If you believe one is wrong, finish the package as specified and argue the case in the handoff report.

## Closed

### D1. Layer-based pipeline, not end-to-end video editing
Lift the character as a layer, edit the layer, composite back. Rejected alternative: feed the whole clip plus a prompt to a video editing model. Reason: the layer approach is deterministic for size and proportion edits, runs on CPU, preserves art style by construction, and leaves pixels outside the edit untouched. Generative models are added *inside* this pipeline (cleanup, redesign), not instead of it.

### D2. Project directory is the only state
No database, no job queue. Every stage reads and writes files under the project directory per `ARCHITECTURE.md` §2. Reason: debuggability, parallel development against an on-disk contract, and trivially re-runnable stages.

### D3. Frames stored as PNG sequences
Not a video stream, not a numpy memmap. Reason: random access, lossless, inspectable by eye, universal tooling. Disk cost (~1 GB per minute of 1080p) is accepted for v1.

### D4. Masks are hard (0/255); soft mattes are derived at composite time
Reason: one unambiguous representation for every stage; feathering is a compositor concern with one parameter.

### D5. Synthetic fixtures with ground truth are the test basis
Reason: no copyrighted media in the repo, and exact metrics for every stage through Phase 2. Real clips are used only for the qualitative gate and never committed.

### D6. Every stage has a CPU backend that runs in CI
Reason: the development environment has no GPU. GPU backends are additive and manually verified.

### D7. Scale anchors at the feet by default, with `centroid` and `point` modes
Reason: ground contact is what makes a size change read as real. Jumping and cut-off shots are handled by mode selection and documented, not by guessing.

### D8. Proportion edits are mesh warps driven by tracked control points, not pose estimation
Reason: human pose estimators are unreliable on stylized characters; a dozen user-placed points tracked through the shot is more robust and gives the user control. Warps preserve the art style because they move existing pixels.

### D9. Shadows are a separate selectable region transformed with the character
Reason: a resized character with an unchanged shadow is the most noticeable failure in early tests of this kind of tool; treating it explicitly is cheap.

### D10. Occluders are user-selected, not auto-detected, in v1
Reason: automatic depth ordering in 2D animation is unreliable; one click per occluder is an acceptable cost.

### D11. Generative stages are blocked until M1 is signed off
Reason: they are the highest-risk, highest-cost work, and they sit on top of the deterministic pipeline. Building them on an unproven base wastes GPU time and agent time.

### D12. Safety filters are part of the definition of done for any generative stage
Reason: see PRD §9. Not a follow-up.

### D13. Backends are registered in code, not discovered via plugins
Reason: smaller surface, simpler testing. Revisit if third parties want to add backends.

### D14. Specific model choices are made inside each work package, not here
The planning phase names candidate families (SAM-2-class video segmentation, CoTracker-class point tracking, flow- or diffusion-based video inpainting with a commercial-use license (note: ProPainter itself is non-commercial), masked video diffusion for cleanup) but models change quickly. Each worker surveys current options, picks one CPU-capable and one best-quality backend, and justifies the choice in the subpackage README with measured numbers on the fixtures. The lead may veto on license grounds: **only models with licenses permitting commercial use are acceptable**; note the license in the README.

## Open

### O1. Web UI framework (WP-13)
Candidates: a small FastAPI + vanilla JS app, or Gradio for speed. Decide at WP-13 start; default to whichever makes click-and-drag mask correction easiest.

### O2. Multi-character jobs
v1 is one character per edit. If users commonly edit two characters in one shot, the project directory already supports multiple `characters/<char_id>`; the compositor would need to apply edits in sequence. Not planned.

### O3. Line-weight normalization without a generative model
Phase 1 accepts thicker outlines on enlarged characters. A morphology-based approach (detect outline pixels by color, erode/dilate to a target width) may be good enough for flat-shaded 2D and would avoid a GPU dependency. Worth a spike after M1; owner TBD.

### O4. Handling dissolves and wipes in shot detection
Treated as one shot in v1. Revisit if real clips show it matters.

### O5. Resolution ceiling
1080p in v1. 4K would quadruple disk and segmentation time; revisit after M2 with measured numbers.

### O6. Licensing of chosen models
Each WP records the license of each backend. If a strong candidate has a non-commercial license, the worker records it as "evaluated, not shippable" and ships the best permissively licensed alternative.

### O7. Plate evaluation cannot see a ghost outline outside the hole
`plate_psnr` and `plate_temporal_flicker` are computed inside the hole, so a too-small `margin_px` that leaves anti-aliased outline pixels in the plate scores perfectly. WP-04 showed this at margin 0 on F01. Proposed fix: add a `plate_outside_hole_residual` metric (mean abs diff between plate and `gt/background` in a 4 px band outside the recorded hole; target ≤ 1.0 on F01/F06) to the harness. Owner: WP-07 or a small WP-12 follow-up. Until then, reviewers look at the plate contact sheets.

### O8. `anchor_jitter` measures mask-edge noise, not anchor steadiness
The harness reads the bottom row of the *output* mask, so with real (noisy) segmentation it measures mask-edge noise × scale factor. WP-05 measured 1.22–1.61 px on F01 ×1.4 with simulated 1 px mask noise, against a 0.5 px target, while its anchors were steady. Proposed fix (WP-12 follow-up, before WP-07's real-mask e2e run): the transform stage writes the anchors it used to `edits/<edit_id>/cache/anchors.json`, and the harness measures jitter on those when present. Decide before M1.

### O9. `point` anchor is a fixed, untracked point
It scales a travelling character's whole path about one spot (F05 ×2.0: 18.95 px contact error) and is wrong in pans. Proposed: an anchor mode that fixes only the ground row and lets x follow the feet. Candidate for WP-07 or a WP-05 follow-up.

### D15. Control-point tracking uses a skeleton-aware `articulated` backend, not plain Lucas-Kanade
WP-09 measured pyramidal LK at 48.8 px `track_error` on F10 (target 2.0): flat-coloured limbs swinging ~25 px/frame defeat per-point optical flow. The `articulated` backend (rigid parts with known pivots, exhaustive angle search) measured 1.13–1.93 px. LK stays registered as a baseline. CoTracker/CoTracker3 are excluded on license (CC BY-NC); the TAPIR family (Apache-2.0) is the candidate if a learned tracker is needed.

### O10. `articulated` assumes rigid, constant-length limbs
Real animation uses squash-and-stretch, foreshortening and smears; the fixtures do not. The tracker's behaviour on real footage is unmeasured and may be poor. Before M2, run it on the lead's real clips; if it fails, evaluate a TAPIR-family learned tracker (Apache-2.0, weights license and size to be confirmed). WP-08 must tolerate low-confidence points and should ask users to seed shoulders and knees, not only hips and ankles (hips+ankles alone measured 57.3 px).
