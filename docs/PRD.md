# Thunkin — Product Requirements Document

Status: v1.1 — end goal revised to prompt-driven character regeneration (see §2 and DECISIONS D20–D22). Owner: project lead (human). Last revised 2026-12-13.

## 1. Problem

People who make or work with animation often want a version of an existing clip in which one character is different: bigger, smaller, differently proportioned, or redesigned. Today that means re-animating the shot by hand. Nothing lets a non-animator point at a character and say "make them 30% taller" and get a usable clip back.

## 2. Goals

**End goal:** a user uploads a clip, selects a character, types a change in plain language ("age this character by 30 years", "make them more muscular"), sees a preview of the changed character on one frame, approves it, and gets the whole clip back with the character regenerated to match, following the original motion, with the background and everything else untouched.

1. A user can select a character in an animated clip with a single click, and the tool lifts it cleanly: tracked mask, clean background plate, occluders kept in front. (Built in Phase 1; the size change below is the first edit that exercises it.)
2. A user can change the character's **size** (uniform scale) with plausible results. (Phase 1, built.)
3. A user can **regenerate the character from a prompt** — age, build, and similar changes to the character model — approving one preview frame before the change is applied to the whole shot. The result must follow the original motion and stay consistent across the shot. (Phase 3, the main goal.)
4. Generation runs on a **cloud GPU**; everything else runs locally on CPU. The remote backend sits behind the same backend interface as every other stage, so providers and models can be swapped.
5. The pipeline is **modular**: every stage is a swappable backend behind a fixed interface.
6. Non-generative stages **run on CPU**, so development and CI never need a GPU or spend money.

## 3. Non-goals (v1)

- Live-action video. Animation only (2D cel/anime, flat 2D, and 3D-rendered CG). Live-action may work by accident but is not tested or supported.
- Editing more than one character per job. One character per edit job; users run the tool twice for two characters.
- Fixing semantic interactions: eyelines, hand-to-hand contact, dialogue timing. The product documents this limitation instead of solving it.
- Audio. Passed through untouched.
- Real-time preview. Jobs are batch; a low-resolution preview mode is acceptable.
- A hosted multi-tenant web service. v1 is a local CLI + Python API. A thin web UI is a stretch goal and is specified separately in WP-13.
- Slider-based proportion editing. Dropped in favour of prompted regeneration (DECISIONS D20).
- Clothing recolor, accessories, character swap. Not in scope now; swap and outfit changes would reuse the Phase 3 regeneration step and may be added later.
- Combining several unrelated changes in one prompt is not required for v1; a prompt describes one change to one character.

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
| U7 | As a user, I type a change to the selected character ("age by 30 years", "make them more muscular") and see a preview of that change on one frame within a few minutes. | 3 |
| U8 | As a user, I can regenerate the preview with a revised prompt or a different seed until I'm happy, then approve it. | 3 |
| U9 | As a user, after approving the preview I get the whole shot (or every shot the character appears in) regenerated to match, following the original motion, with everything outside the character untouched. | 3 |
| U10 | As a user, I see an estimate of the cloud cost and time before a full-shot job starts, and results I've already paid for are reused if I re-run. | 3 |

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
- **Proportion warp**: dropped (DECISIONS D20).
- **Prompted regeneration** (Phase 3): a plain-language prompt produces a reference frame of the changed character; once approved, every frame's character layer is regenerated on a cloud GPU, conditioned on the reference (appearance) and on the original frame's motion (mask, line art and/or WP-09 skeleton). The output is an RGBA layer per frame, composited by the existing compositor. Silhouettes may change (an older character may stoop; a muscular one is wider); the plate already covers the original silhouette, so a smaller new silhouette reveals clean background, and a larger one simply covers more.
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

The tool is for **private use** by the project lead (not deployed publicly). Accordingly (DECISIONS D21):
- **Licensing stance:** documented as a tool for editing content the user has rights to (README, first-run message). Built.
- **Provenance:** output files carry a container-level "edited with thunkin" tag. Built.
- **Minimal prompt guard (required now):** the generative step refuses prompts that explicitly request sexual content or nudity. A small rule list, no classifier; it must not affect ordinary prompts such as aging or build changes.
- **Full safety layer (deferred):** the fuller prompt filter (sexualizing body edits, minors), the output classifier on generated frames, and refusal UX are deferred, and become a hard requirement **before the tool is shared with anyone else or deployed**. Tracked as WP-15.
- Cloud providers' own content policies apply to generation regardless.

## 10. Milestones

| Milestone | Definition |
|---|---|
| M0 — Foundation | WP-00, WP-01, WP-02, WP-12 merged. Done. |
| M1 — Lift and size change | WP-03, WP-03b, WP-04–WP-07 merged. End-to-end scale edit passes Phase 1 targets on fixtures, and median ≥ 3 on real clips **with the `sam2` backend** (D17). Proves selection, plate and compositing on real footage. |
| M2 — Remote generation works | WP-10 merged: a cloud GPU job round-trips character frames through the remote backend, with caching and cost reporting, verified with a real provider on a short clip. |
| M3 — Prompted regeneration | WP-11 merged: "age by N years" and "more muscular" produce an approved preview frame and a full regenerated shot on real clips. Quality rated by the lead; no hard target. |

## 11. Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Segmentation model fails on stylized characters (thin limbs, flat colors) | Medium | High | Corrective clicks (U4); test on fixtures with thin limbs; evaluate at least two segmentation backends in WP-03. |
| Clean plate looks wrong when the background is never revealed | High | Medium | Prefer multi-frame reconstruction; fall back to inpainting; show the user the plate before rendering. |
| Feet anchor is wrong when the character jumps or is cut off by the frame edge | High | Medium | Anchor modes + temporal smoothing + user-tracked anchor point. Document that jumping shots need the `point` anchor. |
| Point tracking loses control points under occlusion | Medium | Medium | Interpolate through short gaps; allow re-placement on any frame; fall back to the previous good frame. |
| Generative stages drift off-style | High | Medium | Low-strength passes restricted to the edited region; per-style adapters; honest quality reporting rather than a hard target. |
| Misuse for sexualized edits of minors | Low while private; high if shared | Severe | Minimal prompt guard now; full layer (WP-15) required before sharing or deployment (§9). |
| Face/identity drift when aging across frames | High | High | Approve one reference frame first; condition every frame on it; measure identity consistency and motion fidelity (WP-11). |
| Cloud GPU cost or provider lock-in | Medium | Medium | Provider-agnostic remote interface, result caching, per-job cost estimate and cap (WP-10). |
| Workers over-build generation before selection is solid | Medium | High | WP-11 needs M1; WP-10 may start earlier because it is infrastructure only. |

## 12. Open questions

Tracked in `DECISIONS.md` §Open. The planning phase does not block on any of them.
