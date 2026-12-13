# Thunkin — Product Requirements Document

Status: v1.0, planning phase complete. Owner: project lead (human). Last revised 2026-12-13.

## 1. Problem

People who make or work with animation often want a version of an existing clip in which one character is different: bigger, smaller, differently proportioned, or redesigned. Today that means re-animating the shot by hand. Nothing lets a non-animator point at a character and say "make them 30% taller" and get a usable clip back.

## 2. Goals

1. A user can select a character in an animated clip with a single click and change its **size** (uniform scale) with the result looking plausible: the character stands on the ground, the background behind it is intact, and objects that were in front of it remain in front.
2. A user can change the character's **proportions** (leg length, torso length, head size, shoulder width, limb thickness) with sliders, keeping the original art style and motion.
3. A user can **redesign** the character's body (body type, gender presentation) from a prompt or reference image, with the result following the original motion and staying consistent across the shot. (Phase 4; quality target lower than goals 1–2.)
4. The pipeline is **modular**: every stage (segmentation, inpainting, transform, cleanup) is a swappable backend behind a fixed interface, so models can be replaced as better ones appear without rewriting the rest.
5. Phases 0–2 **run on CPU** for short clips, so development, CI and the core product do not depend on a GPU.

## 3. Non-goals (v1)

- Live-action video. Animation only (2D cel/anime, flat 2D, and 3D-rendered CG). Live-action may work by accident but is not tested or supported.
- Editing more than one character per job. One character per edit job; users run the tool twice for two characters.
- Fixing semantic interactions: eyelines, hand-to-hand contact, dialogue timing. The product documents this limitation instead of solving it.
- Audio. Passed through untouched.
- Real-time preview. Jobs are batch; a low-resolution preview mode is acceptable.
- A hosted multi-tenant web service. v1 is a local CLI + Python API. A thin web UI is a stretch goal and is specified separately in WP-13.
- Clothing recolor, accessories, character swap. Out of scope for this PRD (covered by the earlier feasibility discussion; may be added later on the same pipeline).

## 4. Users

- **Primary:** independent animators and small studios editing *their own* work: producing variants, fixing a proportion decision late, localization changes.
- **Secondary:** fan creators and hobbyists editing clips for private use.
- **Not targeted:** anyone redistributing edited copyrighted material at scale. See §9.

## 5. User stories

| ID | Story | Phase |
|---|---|---|
| U1 | As a user, I give the tool a video file and it tells me how many shots it found and lets me pick a shot. | 1 |
| U2 | As a user, I click a character once in a frame and the tool shows me the tracked mask over the whole shot so I can confirm it got the right thing. | 1 |
| U3 | As a user, I set a scale factor (e.g. 0.6 or 1.4) and get back the shot with the character resized, standing on the ground, with the background intact. | 1 |
| U4 | As a user, I can add a second click to include the character's shadow, or exclude a part that was wrongly included. | 1 |
| U5 | As a user, I can mark an object that passes in front of the character so it stays in front after the edit. | 1 |
| U6 | As a user, I can apply the same edit to every shot the character appears in by clicking the character once per shot. | 1 |
| U7 | As a user, I place a handful of control points (head, shoulders, hips, knees, feet) on one frame, the tool tracks them, and I adjust proportion sliders. | 2 |
| U8 | As a user, I can preview the edit at low resolution before rendering the full clip. | 2 |
| U9 | As a user, I can run a cleanup pass that fixes line weight and seams without changing anything outside the edited area. | 3 |
| U10 | As a user, I describe or show a redesigned body, approve a redesigned keyframe, and get the whole shot regenerated to match. | 4 |

## 6. Functional requirements

### 6.1 Input
- Accepts MP4/MOV/WebM (anything ffmpeg can decode). Also accepts a directory of PNG frames plus a frame rate.
- Resolution up to 1920×1080 in v1. Larger inputs are downscaled with a warning (not refused).
- Clip length: up to 60 seconds per job in v1. Longer inputs are refused with a message explaining the limit.

### 6.2 Shot detection
- Splits the input at hard cuts. Dissolves and wipes may be treated as a single shot; this is acceptable in v1.
- The user can override shot boundaries by passing an explicit list.

### 6.3 Character selection and tracking
- Selection is by positive/negative point clicks on a single frame of a shot (any frame, not only the first).
- The mask is propagated forward and backward across the whole shot.
- The user can add corrective clicks on any other frame; the tool re-propagates from there.
- Shadow is selectable as a separate "attached" region that is transformed with the character.
- Foreground occluders are selectable as separate "occluder" regions that are re-layered on top after the edit.

### 6.4 Clean plate
- The region under the character (dilated by a configurable margin) is filled from other frames where possible and inpainted where not.
- For static and panning shots the fill must be visibly seamless. For shots where the background is never revealed, a plausible inpaint is acceptable.

### 6.5 Transforms
- **Scale** (Phase 1): uniform factor in [0.25, 3.0]. Anchor modes: `feet` (default; the lowest point of the mask, smoothed over time), `centroid`, `point` (user-supplied, tracked). The anchor is temporally smoothed so the character does not jitter.
- **Proportion warp** (Phase 2): sliders for leg length, torso length, head size, shoulder width, arm length, limb thickness, each in a documented range, applied as a smooth mesh warp driven by tracked control points.
- **Redesign** (Phase 4): regeneration of the character layer from an approved reference keyframe, guided by the original motion.
- All transforms operate on the character layer only and must leave pixels outside the composited region bit-identical to the input.

### 6.6 Compositing
- Layer order: clean plate → transformed shadow → transformed character → occluders.
- Edge handling: soft matte with a 1–3 px feather; no visible halo on flat-colored backgrounds.
- Line weight: in Phase 1, enlarged characters may have thicker lines (documented limitation). Phase 3 addresses it.

### 6.7 Output
- Same container, resolution, frame rate and audio as the input. Edited frames replace originals; untouched shots are copied losslessly where the container allows, otherwise re-encoded at high quality.
- A side-by-side comparison render is available with a flag.
- An intermediate project directory is kept so a job can be re-run with different parameters without redoing segmentation or the clean plate.

### 6.8 Interfaces
- **CLI** (`thunkin`): one command per stage plus an end-to-end command. Every stage reads and writes the project directory described in `ARCHITECTURE.md`, so stages can be re-run independently.
- **Python API**: the same stages as importable functions and `Protocol` classes for backends.
- **Web UI** (stretch, WP-13): a local single-page app for clicking characters and dragging sliders, calling the Python API.

## 7. Quality requirements

Quantitative targets are defined in `EVALUATION.md` against the synthetic fixture set and a small real-clip set. Summary:

| Stage | Metric | Target (Phase 1 exit) |
|---|---|---|
| Segmentation | mean per-frame IoU vs ground truth on fixtures | ≥ 0.92 |
| Clean plate | PSNR vs ground-truth background in the filled region (static-camera fixtures) | ≥ 32 dB |
| Scale accuracy | measured bbox-height ratio vs requested factor | within ±3% |
| Temporal stability | anchor-point jitter (std of frame-to-frame anchor delta minus original motion) | ≤ 0.5 px |
| Non-destructiveness | pixels outside the composite region vs input | bit-identical |
| Speed (CPU, 8 cores) | 10 s 720p clip, Phase 1 pipeline, CPU backends | ≤ 10 min |

Qualitative gate: a human reviewer watches each real-clip result at full speed and rates it on the 1–5 scale in `EVALUATION.md`; Phase 1 exit requires a median of ≥ 3 ("usable with minor artifacts") across the real-clip set.

## 8. Constraints

- Development environment has no GPU. Every stage must have at least one backend that runs on CPU and completes the fixture test suite in under 15 minutes total. GPU backends are tested manually on a GPU machine and marked as such.
- Python 3.11+. Dependencies must be pip-installable; model weights are downloaded on first use to a cache directory, never committed.
- No copyrighted clips in the repository. Tests use synthetic fixtures (WP-01). Real-clip evaluation uses clips the project lead supplies locally and that are listed only by hash.

## 9. Legal, safety and policy requirements

- **Licensing stance:** the tool is positioned and documented as a tool for editing content the user has rights to. The README and CLI first-run message state this. The tool does not download content from the internet.
- **Minors and sexual content:** body-change tools will be used to attempt sexualized edits, including of characters who are children. Phases 3–4 (generative) must include: a prompt filter that refuses sexual content and refuses body edits that sexualize, and an output classifier on the generated character layer. Phases 1–2 do not generate new content and need no filter, but the proportion slider ranges are bounded (see WP-08) and documented as a deliberate choice.
- **Provenance:** output files carry a metadata tag (container-level) marking them as edited by Thunkin. Stripping it is not prevented; it is a good-faith signal.
- These requirements are not optional and are part of the Phase 3 definition of done.

## 10. Milestones

| Milestone | Definition |
|---|---|
| M0 — Foundation | WP-00, WP-01, WP-02 merged. `thunkin` installs, fixtures generate, eval harness runs and reports. |
| M1 — Size change | WP-03 through WP-07 merged. End-to-end scale edit passes Phase 1 targets on fixtures and median ≥ 3 on real clips. |
| M2 — Proportions | WP-08, WP-09 merged. Proportion sliders work on fixtures and on at least two real clips. |
| M3 — Cleanup | WP-10 merged with a GPU backend and the safety filters from §9. |
| M4 — Redesign | WP-11 merged. Redesign works on fixtures; real-clip quality documented honestly, no target. |

## 11. Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Segmentation model fails on stylized characters (thin limbs, flat colors) | Medium | High | Corrective clicks (U4); test on fixtures with thin limbs; evaluate at least two segmentation backends in WP-03. |
| Clean plate looks wrong when the background is never revealed | High | Medium | Prefer multi-frame reconstruction; fall back to inpainting; show the user the plate before rendering. |
| Feet anchor is wrong when the character jumps or is cut off by the frame edge | High | Medium | Anchor modes + temporal smoothing + user-tracked anchor point. Document that jumping shots need the `point` anchor. |
| Point tracking loses control points under occlusion | Medium | Medium | Interpolate through short gaps; allow re-placement on any frame; fall back to the previous good frame. |
| Generative stages drift off-style | High | Medium | Low-strength passes restricted to the edited region; per-style adapters; honest quality reporting rather than a hard target. |
| Misuse for sexualized edits of minors | Certain to be attempted | Severe | §9 filters as a hard requirement for any generative stage. |
| Workers over-build Phase 4 before Phase 1 is solid | Medium | High | Dependency graph in `WORK_BREAKDOWN.md`; Phase 3–4 packages are blocked until M1 is signed off. |

## 12. Open questions

Tracked in `DECISIONS.md` §Open. The planning phase does not block on any of them.
