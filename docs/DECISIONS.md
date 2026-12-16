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

### D8. Proportion edits are mesh warps driven by tracked control points, not pose estimation (superseded by D20: sliders dropped)
Reason: human pose estimators are unreliable on stylized characters; a dozen user-placed points tracked through the shot is more robust and gives the user control. Warps preserve the art style because they move existing pixels.

### D9. Shadows are a separate selectable region transformed with the character
Reason: a resized character with an unchanged shadow is the most noticeable failure in early tests of this kind of tool; treating it explicitly is cheap.

### D10. Occluders are user-selected, not auto-detected, in v1
Reason: automatic depth ordering in 2D animation is unreliable; one click per occluder is an acceptable cost.

### D11. Generative stages are blocked until M1 is signed off (amended by D22: the remote-execution infrastructure, WP-10, may start before M1)
Reason: they are the highest-risk, highest-cost work, and they sit on top of the deterministic pipeline. Building them on an unproven base wastes GPU time and agent time.

### D12. Safety filters are part of the definition of done for any generative stage (superseded by D21)
Reason: see PRD §9. Not a follow-up.

### D13. Backends are registered in code, not discovered via plugins
Reason: smaller surface, simpler testing. Revisit if third parties want to add backends.

### D14. Specific model choices are made inside each work package, not here
The planning phase names candidate families (SAM-2-class video segmentation, CoTracker-class point tracking, flow- or diffusion-based video inpainting with a commercial-use license (note: ProPainter itself is non-commercial), masked video diffusion for cleanup) but models change quickly. Each worker surveys current options, picks one CPU-capable and one best-quality backend, and justifies the choice in the subpackage README with measured numbers on the fixtures. The lead may veto on license grounds: **only models with licenses permitting commercial use are acceptable**; note the license in the README.

### D16. `anchor_jitter` is measured on the anchors the transform stage recorded
The transform stage writes the smoothed anchors it scaled about to `shots/<s>/characters/<c>/edits/<edit_id>/cache/anchors.json` (`{"mode", "anchors": {"<frame>": [x, y] | null}}`, global frame keys, plus the raw/smoothed per-frame detail already there; not a contract). When present, the harness measures `anchor_jitter` on the y of those anchors against the unchanged GT reference (`anchor.y − lift_px` where contact is visible) and notes "anchors: recorded by transform stage"; otherwise it keeps the output-mask computation and marks the row "FALLBACK (output mask)". The metric formula and the 0.5 px target are unchanged. Reason: the old reading measured mask-edge noise × scale factor, not anchor steadiness (WP-05: 1.22-1.61 px with steady anchors). Measured (F01, x1.4, seeded +-1 px mask noise, per frame erode / dilate / leave 1/3 each, default 7-frame median): 0.459 px on recorded anchors vs 1.579 px by the mask fallback. With the harsher model (every frame eroded or dilated), 0.787 px recorded (above 0.5) vs 2.143 px fallback: a 7-frame median cannot fully absorb +-1 px steps on every frame, so extreme segmentation noise still needs WP-03 mask stability or a longer `smoothing_frames`. Noiseless GT masks: F01 and F05 rows pass on recorded anchors.

### D18. `plate_outside_hole_residual` closes the ghost-outline blind spot (was O7)
`plate_psnr` and `plate_temporal_flicker` look only inside the hole, so a too-small `margin_px` that leaves anti-aliased outline pixels in the plate scored perfectly (WP-04). `plate_outside_hole_residual` (mean abs RGB difference, 0-255, between plate and `gt/background` in a 4 px band outside the recorded hole) is now reported under stage `plate`, target ≤ 1.0 on F01 and F06. Measured on the lossless fixture frames with GT masks: F01 at `margin_px` 0 gives 3.989 while `plate_psnr` stays 100.0 (the ghost is invisible to it); F01 at the default margin 6 gives 0.0. F06 at margin 0 gives 1.827 and at margin 6 gives 0.0. End to end the plate is built from the lossy `clip.mp4`, where the same row reads 2.26 on F01 (compression error against a lossless GT, like the 39 dB `plate_psnr`); the end-to-end F01 test therefore skips this row and the target applies to stage tests on lossless frames.

### D19. `occluder_spill` closes the occluder-spill blind spot (was O11)
`occluder_integrity` scores only pixels inside the GT occluder, so a predicted occluder that spreads onto the house wall passed it (WP-07, F03). `occluder_spill` (predicted-occluder pixels outside the GT occluder dilated 3 px, divided by frame area, mean over frames) is now reported under stage `segment` for each occluder present in both prediction and GT, target ≤ 0.001 on F03. GT as output scores 0.0; a synthetic 40x120 px rectangle beside the pillar in every frame scores 0.0208 and fails. `colorkey` with F03's default prompts measures 0.1077 (10.8 percent of the frame) and fails the target; that case is a strict xfail (`test_colorkey_f03_occluder_spill`), colorkey was not tuned, and the real answer is the `sam2` backend of D17. The F03 end-to-end test skips this row for the same reason.

### D20. Prompted regeneration replaces proportion sliders
The end goal is prompt-driven changes to the character model ("age by 30 years", "more muscular"). WP-08 (proportion warp) is dropped. WP-09's point tracking stays: its per-frame skeleton is a motion-conditioning input for regeneration. Scale (WP-05) stays as a cheap, deterministic edit.

### D21. Safety layer deferred for private use; minimal prompt guard kept
The tool is private. The full filter layer (prompt filter for sexualizing edits and minors, output classifier, refusal UX) is deferred to WP-15 and is required before the tool is shared or deployed. The generative step keeps one small rule-based guard that refuses explicitly sexual or nudity prompts; it must not affect ordinary prompts. Provenance tagging (already built) stays.

### D22. Generation runs on a cloud GPU behind a remote backend
Only the generative step runs remotely. It receives the cropped character frames, the approved reference frame, and motion conditioning (masks, skeleton from WP-09), and returns RGBA character frames. The remote layer (WP-10) is provider-agnostic: submit / status / fetch / cancel, content-addressed caching so identical requests are never paid for twice, a per-job cost estimate and cap, and a fake local provider so CI never needs a GPU or credentials. Credentials come from the environment's credential store, never the repo. The provider is chosen by the lead (D24: Modal).

### D23. A `ground` anchor for travelling, jumping and cut-off characters (was O9)
`anchor: "ground"` fixes only the ground row and lets x follow the character (the feet x when the feet are visible, else the lowest visible band of the body), smoothed as in ARCHITECTURE §6. The row is `anchor_point[1]` when given (CLI `--ground-y Y`, `run --anchor ground:Y`; `anchor_point[0]` is unused), otherwise the median feet row over frames where the feet are visible and on the ground; with the feet cut off in every frame and no row given the stage refuses (`UserInputError`) rather than guess. The row moves with a vertical camera motion when the plate stage measured one, otherwise a pan warns as `point` does. In a jump the anchor stays on the row, so the jump height scales with the factor (unlike `feet`). Reason: `point` scaled a travelling character's whole path about one spot (F05 x2.0: 18.95 px contact error) and `feet` clamps cut-off feet (F07 x1.4: 17.14 px). Measured with GT masks (WP-05b): F05 x1.4 / x2.0 `ground_contact_error` 0.0 / 0.0 px, `anchor_jitter` 0.0 / 0.0; F07 x1.4 with the floor row given 0.219 px; F01 x1.4 identical to `feet`. Harness: for cut-off feet `ground_contact_error` infers the output's feet row from its top row and the factor (where it used to be not applicable), and `anchor_jitter` on recorded `ground` anchors uses the GT ground row as reference (EVALUATION §3). `point` stays for jumps on the spot; tracking it is still WP-09's.

## Open

### D24. Remote GPU on Modal, pinned to the EU, with client-side encryption (was O12)
Lead's choice, 2026-12-14: Modal (serverless, our own container and open-licence weights; no third-party model API sees footage). Privacy design, from Modal's own docs as read on 2026-12-14:
- Pin container region `eu` (EEA, broad: 1.15x price) and routing region `eu-west` (Dublin). Narrow regions cost 1.75x and are not needed.
- Modal **Functions** keep inputs and outputs for up to 7 days, and store payloads over 2 MiB and all spawned/async payloads in the United States whatever the region. Modal **Servers** are zero-retention (payloads proxied, never written to disk); Modal "Web Functions" are Functions and keep inputs and outputs for 7 days like the rest. So: run the GPU handler as a Modal Server (`@app.server`), not any kind of Function. (Modal's "Endpoints" are its managed model-serving product, not used.)
- **Client-side encryption regardless:** the client encrypts each job payload with a fresh per-job key (authenticated encryption); the key travels only in the TLS request body to the Server, is held in memory and never logged or stored; outputs are encrypted with the same key before they leave the container. Anything Modal stores or logs is ciphertext.
- No frame data, prompts or keys in logs (Modal keeps app logs 1 day on Starter, in the US). Model weights live in an image or volume (public weights; US storage acceptable).
- Modal is a US company, so pinning to the EU limits where data sits but not which law can reach the company; client-side encryption is what protects stored data. Plaintext exists only in container memory during a job. The key travels in the same request as the ciphertext, so encryption protects what Modal stores or logs, not a request intercepted inside Modal's proxy.
- API token goes in the environment's credential store, never in the repo.

### D25. `shadow_iou` guards the shadow; sam2 runs use the photometric shadow
`shadow_iou` (shadow-mask IoU over frames where the prediction or GT is non-empty, so an invented shadow scores 0) is reported under stage `segment`, target ≥ 0.60 on F04 (provisional; colorkey's 0.5963 was the reference and is now a strict xfail, colorkey not tuned). GT as output scores 1.0; GT plus an equal floor patch beside it scores about 0.5 and fails. SAM 2's own shadow from the default click measured 0.115 on F04 (box below the feet 0.055, SAM proposal filtered by a darkening test 0.181), so the segment stage's `shadow_method="auto"` uses a model-free photometric shadow for sam2 (pixels near the feet that are a near-uniform darkening of a temporal-median background, hardened at half the core darkness): 0.9904 on F04 on sam2's character masks, no shadow on F01 with a click on bare floor. It needs a static background (frames without one fall back to sam2's shadow) and finds no shadow painted in its own colour (use `--shadow-method backend`). No stage was added and no contract changed: the method runs inside the segment stage from the source frames and the character masks (WP-03c).

### D26. WP-11 scope answers from the lead (2026-12-16)
- **Style target is anime** (2D anime, at most 3D CG anime-style); not realism, not Western flat cartoon in particular. Model choice and benchmarks are judged on anime footage.
- **Licences:** the project will not be monetised. Revenue-capped and non-commercial licences are both acceptable (confirmed 2026-12-16). Record each model's licence anyway, so a later change of plans can be checked. This supersedes the "evaluated, not shippable" rule of O6/D14 for this project.
- **Territory-restricted licences** that exclude the EU/UK (Tencent Hunyuan, MiniMax): not the default, because compute runs in the EU (D24), but keep them in consideration. If one is clearly better, the lead is open to hosting that step outside the EU; report the trade-off instead of discarding it.
- **GPU tier:** H100 in Modal's `eu` region where available; per-task GPU setting needed (WP-10's is global). Default per-job cap stays $2 until real costs are measured.
- **Occluders after a shape change:** v1 re-layers with the original occluder masks.
- **Local hardware:** the lead's machine (Ryzen 7 7700X, Radeon RX 6750 XT 12 GB) runs the CPU stages and small helpers only (e.g. a tagger on CPU). Intensive GPU work goes to the cloud. No local-GPU provider is planned.
- **Identity comes from images, not text.** The new design is fixed in images first: the preview edits the original character's own frame, and every generated frame is conditioned on the approved image(s). Text descriptions are supplementary. Planned levels: (1) the single approved keyframe as reference; (2) a generated character sheet of the new design (several angles and expressions, made from the approved keyframe) as multi-image reference; (3) optionally, a small character LoRA trained on that sheet for the strongest consistency. WP-11's benchmark decides how far up these levels v1 must go.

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

### D15. Control-point tracking uses a skeleton-aware `articulated` backend, not plain Lucas-Kanade
WP-09 measured pyramidal LK at 48.8 px `track_error` on F10 (target 2.0): flat-coloured limbs swinging ~25 px/frame defeat per-point optical flow. The `articulated` backend (rigid parts with known pivots, exhaustive angle search) measured 1.13–1.93 px. LK stays registered as a baseline. CoTracker/CoTracker3 are excluded on license (CC BY-NC); the TAPIR family (Apache-2.0) is the candidate if a learned tracker is needed.

### O10. `articulated` assumes rigid, constant-length limbs
Real animation uses squash-and-stretch, foreshortening and smears; the fixtures do not. The tracker's behaviour on real footage is unmeasured and may be poor. Before M2, run it on the lead's real clips; if it fails, evaluate a TAPIR-family learned tracker (Apache-2.0, weights license and size to be confirmed). WP-08 must tolerate low-confidence points and should ask users to seed shoulders and knees, not only hips and ankles (hips+ankles alone measured 57.3 px).

### O13. Elbow and face points for pose conditioning
The WP-11 survey's pose-driven video models expect elbows and face points; WP-09's skeleton has neither, and human-trained pose detectors may fail on anime proportions. Options: ask the user to seed elbows (and face points) in the selection step, or run a pose detector on the original crops and merge it with WP-09. Lead's call (2026-12-16): revisit after the first WP-11 benchmark results, only if pose drift shows up.

### D17. M1 is signed off with the `sam2` backend, not `colorkey`
`colorkey` is a fixture/CI backend tuned to flat synthetic figures; WP-07 confirmed visible failures with it even on the fixtures (O11). The real-clip M1 evaluation runs with `--backends segment=sam2` after WP-03b lands. A median ≥ 3 obtained with `colorkey` does not count.

