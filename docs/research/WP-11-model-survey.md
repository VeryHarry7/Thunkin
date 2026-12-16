# WP-11 model survey: prompted character regeneration for animation

> **Reviewer note (2026-12-16):** spot-checked SCAIL-2 (weights MIT per its model card, code Apache-2.0 per a mirror), NoobAI-XL (FAIPL-1.0-SD), and the Tencent Hunyuan territory clause (excludes the EU, UK and South Korea, and covers displaying outputs there). Illustrious-XL's licence is reported inconsistently: this survey says CreativeML OpenRAIL-M, while some sources say FAIPL-1.0-SD. Check the specific checkpoint's licence file. Either is acceptable under D26, and the copyleft terms apply to distributing models, not outputs.

Research only. No model was downloaded or run. Every licence, size and speed claim below is from the source linked in §9, read on 2026-12-14; the anime update for D26 (§1, §3.4–§3.8, §4–§7) was read on 2026-12-16. Claims marked **unverified** are from secondary sources, extrapolated, or could not be confirmed. Costs are estimates from Modal's list prices in `thunkin/remote/modal_settings.py` (EU region, ×1.15), not measurements.

Scope: the two remote steps in WP-11. (A) **Preview**: edit one keyframe crop from a prompt. (B) **Propagation**: regenerate the character in every frame from the approved keyframe while following the original motion. The output is an RGBA character layer that the WP-06 compositor puts over the plate. Only crops, masks, the WP-09 skeleton, the reference and the prompt leave the machine (D22, D24).

---

## 1. Summary and ranked recommendation

**Revised 2026-12-16 for D26.** The target style is anime (2D, at most 3D CG anime-style). Non-commercial and revenue-capped licences are now acceptable. Territory-restricted licences are kept in consideration. Identity must come from images, in three levels: **L1** the approved keyframe, **L2** a generated character sheet (several angles and expressions), **L3** a small character LoRA trained on that sheet. The pre-D26 ranking (Qwen-Edit + Wan2.2-Animate, VACE as the fallback) is kept as an A/B arm in the benchmark (§6). New material is in §3.4–§3.8.

### Primary pipeline (anime)

| Step | Model | Identity level | Licence (code / weights) | Where, GPU | Est. cost |
|---|---|---|---|---|---|
| Caption (once per edit) | **WD EVA02-Large tagger v3** on the original keyframe crop gives booru tags. They feed the anime refine prompt directly and are templated into the natural-language caption that the video model needs (§3.8). | — | Apache-2.0 / Apache-2.0 | **local CPU** (≈ 1–3 s per image, **unverified** estimate) | 0 |
| Preview edit | **Qwen-Image-Edit-2511** (+ Lightning LoRA). Inputs: the crop on a key colour plus a keypoint map, as before. | — | Apache-2.0 / Apache-2.0 | H100 | ≈ $0.26–0.53 per batch of 4 |
| Anime refine pass (new) | **NoobAI-XL 1.1** (A/B: **Illustrious-XL v2.0**) img2img at denoise ≈ 0.3–0.45. Control: an anime line-art ControlNet extracted from the *edited* image. Prompt: the WD tags of the original plus the tags of the edit. It pulls the DiT editor's output back to anime line weight and cel colour without changing the design. | — | NoobAI: FAIPL-1.0-SD; Illustrious: CreativeML OpenRAIL-M; lineart ControlNet: FAIPL-1.0-SD | same container, ≈ 10–12 GB | + ≈ $0.02–0.05 |
| Character sheet (L2) | **Qwen-Image-Edit-2511 + the Multiple-Angles LoRA** (fal, Apache-2.0), run from the approved keyframe: 6 views plus 4 expressions, each refined as above. A/B: **Index-AniSora V3.2** 360° rotation from the front view (anime-trained), with frames picked from the orbit. | L2 | Apache-2.0 throughout | H100 | ≈ $0.40–1.00 per sheet, once per edit |
| Propagation | **SCAIL-2** (Z.ai, Jun 2026, 14B, Wan2.1-based). Use *pose-driven* mode for build or age edits, so the silhouette is free to change, and *end-to-end* mode (the original crop on the key colour as the driving video) for outfit and colour edits. Reference: the approved keyframe (L1). With a sheet (L2), use the sheet view closest to the shot's orientation, or its experimental zero-shot multi-reference. | L1, then L2 | Apache-2.0 / MIT | H100 | ≈ $0.84 per 5 s shot at 20 steps with CFG; ≈ $0.58 if on twos; up to ≈ $1.37 at 40 steps (**unverified** extrapolation, §9) |
| Propagation A/B | **Wan2.2-Animate-14B** (L1 only: one reference image, no text, LoRAs not recommended) and **Wan-Animate-2 Distilled** (L1; needs a caption). Both are kept from the pre-D26 ranking. | L1 | Apache-2.0 / Apache-2.0 | H100 | $0.45–0.60 / $0.25–0.40 |
| Matte | Key colour, then sam2 edge refinement. Unchanged (§3.3). | — | Apache-2.0 / MIT | same | ≈ 0 |

**Why SCAIL-2 moves ahead of Wan-Animate for anime.** It is the only open character-animation model with any published anime evidence on the *driving* side. SCAIL (v1) trains on 2D and 3D animation, MMD and Live2D footage. Its paper shows "thin-limb anime characters" and "reverse driving", where an anime character's motion drives another figure. SCAIL-2 adds an end-to-end mode with no skeleton, so it does not depend on a human pose detector working on anime proportions, and the WP-09 elbow and face gap (O13) matters less. It has both pose-driven and end-to-end modes, an experimental multi-reference input, and native ComfyUI support.
- This evidence is **author-selected figures, not an anime benchmark**. SCAIL-2 itself publishes no anime evaluation.
- Its cost and VRAM are **unverified**: the README gives no figures.

**Fallback pipeline: Wan2.1-VACE-14B** (or Wan2.2-VACE-Fun-A14B), Apache-2.0. It is the only open model with all of these at once:
- several reference images, so the L2 sheet views can be passed as `src_ref_images`;
- pose, layout-mask or scribble control;
- the approved keyframe pinned as a known frame;
- Wan2.1-T2V-14B LoRAs: an L3 character LoRA, plus anime style LoRAs such as `wan-flat-color-v2` (Apache-2.0).

Cost: ≈ $0.60–0.90 per 5 s shot, plus ≈ $1–3.50 once per character design if L3 is used (§3.6). It needs the caption (§3.8), because VACE leans on text more than Animate does.

**Recolour-only edits** ("red coat", silhouette kept): **BasicPBC** (CVPR 2024; S-Lab licence, non-commercial, now admissible). It paint-bucket-colours the *original* line art from the approved keyframe, so flat colours are exact and nothing flickers. It needs clean line art with closed regions (its `trappedball` mode handles gaps). EbSynth (ReEzSynth, MIT) stays as the CPU fallback.

**Which identity level?**
- Start at **L1** for every candidate.
- **L2** costs ≈ $0.40–1.00 once per edit and helps only models that take more than one reference (VACE, SCAIL-2 experimental, Phantom, HY-OmniWeaving, LTX "Ingredients"). For the single-reference animators, L2 means choosing the best view as the reference.
- **L3** costs ≈ $0.80–3.50 and 10–35 min on an H100 for a Wan 14B LoRA, or ≈ 10 min for an SDXL LoRA (**unverified** estimates). That is minutes to tens of minutes, not seconds, so it is practical **once per character design**, cached and reused across shots, not per preview iteration. Wan2.2-Animate advises against Wan2.2 LoRAs, so L3 applies to the VACE fallback and to the refine pass.

**Estimated total per edit:**
- first 5 s shot of a new edit: preview ≈ $0.26–0.53, plus sheet ≈ $0.41–1.04 (L2 only), plus propagation ≈ $0.58–0.84, so **≈ $1.25–2.41** (≈ $0.84–1.37 with L1 only);
- each further shot with the same edit: **≈ $0.58–0.84**.

Preview, sheet and propagation are separate jobs, so each stays under the $2 per-job cap (D26).

**Runs locally on CPU:** tagging, caption templating, key-colour choice, line-art extraction for ControlNet and BasicPBC inputs, held-drawing detection and re-holding, chroma key and palette re-flattening, the metrics, and compositing. Optionally a small VLM caption (Qwen3-VL-2B/4B, Apache-2.0; CPU speed **unverified**).

**Territory-restricted models (D26).**
- **HY-OmniWeaving** (Tencent, Apr 2026, built on HunyuanVideo-1.5) is the closest functional match: it edits a source video from a text prompt plus 1–4 reference images. But it shows no anime results, so it is not "clearly better".
- Its licence (Tencent HY Community) forbids anyone to "use, reproduce, modify, distribute, or display the Tencent HY Works, **Output** or results … outside the Territory", and the Territory excludes the EU, UK and South Korea. **Moving the GPU step out of the EU does not fix this if the lead views or uses the output in the EU or UK.**
- MiniMax-H3 and H3-Image also exclude the **USA**, where Modal is based and where its non-EU regions are. They forbid using outputs to improve other models, so an L3 LoRA trained on an H3-made sheet would breach the licence. H3-Image is also 33B, plus a 66.7 GB encoder.
- Recommendation: keep both families listed but out of the benchmark, unless the lead confirms they are based outside the EU, UK and South Korea (§7, Q2).

### Top risks (anime)

1. **Shape edits and motion.** End-to-end drivers (SCAIL-2 end-to-end, Wan-Animate-2) may copy the original silhouette and so cancel out "more muscular". Pose-driven modes need a pose on anime frames, where human-trained detectors may fail. This is why the benchmark tests both modes (§6).
2. **Anime line and colour through a video VAE.** Wan-family VAEs are not palette-exact. The refine pass fixes the *keyframe* only. Re-flattening every frame is the planned mitigation, and a per-frame SDXL refine would add flicker. No open video model publishes line or palette fidelity.
3. **Timing on twos and threes** (unchanged): generate the unique drawings, then re-hold them.
4. **Identity at angles the keyframe does not show.** A single keyframe gives no back or side view. L2 is the fix, but sheet views are generated, so a wrong sheet bakes in a wrong design. The user should approve the sheet, not only the keyframe (§7).
5. **Unverified cost and VRAM** for SCAIL-2 and Wan-Animate-2 on a single H100, and H100 availability in Modal's `eu` region (still **unverified**).

### Watch list (benchmark if the primary fails)

- **One-to-All Animation 14B** (Apache-2.0, Nov 2025): alignment-free animation, built for reference and driver proportion mismatch. It adds a 1,000-image cartoon and anime dataset and reports metrics on a cartoon test set (author's own).
- **LTX-2.5 + "Ingredients" IC-LoRA** (LTX-2.x Community Licence, free under $10M revenue): conditions on *one composite reference sheet*, which is L2 in a single image. Its examples are 3D and Pixar-style, not anime, and it is not known whether it stacks with a pose IC-LoRA.
- **JoyAI-Video-Edit 1.1** and **Loxi-Edit** (Apache-2.0): unchanged from the first survey. Loxi-Edit *claims* anime references.
- **Index-AniSora-AnyMask** (Oct 2025): anime-trained image-to-video with spatial and temporal masks. It does not take a driving signal from our original, so it fits only as a sheet or in-between tool.
- **AnimeAdapter** (May 2026): a single-reference anime appearance adapter for Stable Diffusion. The code is "to be released upon acceptance".

---

## 2. What conditioning we have, and who can use it

| Signal (already produced locally) | Leaves the machine today? | Used by |
|---|---|---|
| Original character crop per frame (RGBA, alpha bbox) | yes | Wan-Animate-2 (as the driving video); VACE (gray/scribble/depth derived from it); Qwen-Edit (preview input); EbSynth (guide) |
| Hard mask per frame | yes, on request | VACE (temporal and spatial masks, layout); Wan-Animate replacement mode (environment mask); matte refinement |
| WP-09 skeleton (head_top, chin, shoulders, hips, knees, ankles, wrists; confidence per point) | yes, on request | Wan2.2-Animate (rendered as a pose video); VACE and Wan-Fun Control (pose); Qwen-Edit-2509/2511 (keypoint map input); LTX pose IC-LoRA. **Gap:** no elbows, hands or face keypoints. Wan-Animate's own preprocessing uses ViTPose whole-body keypoints. |
| Line art of the crop (derivable from the crop by a local edge or line extractor) | derived | VACE scribble; ToonComposer (sketch keyframes); AniSora V3 line-art guidance (demo only, not released, §3.2); LTX canny. Too strong for shape-changing edits: it locks in the *old* silhouette. |
| Approved keyframe (reference.png) | yes | every propagation candidate (reference image or pinned frame) |
| Clean plate | **no** (D24 rule) | Only Wan-Animate *replacement* mode needs the environment. We do not need it: we generate on a key colour and composite locally. Keep the plate local. |
| Prompt text | yes | all; its weight varies by model (§3.8). Wan2.2-Animate ignores it; Wan-Animate-2, SCAIL-2 and VACE need a caption |
| WD tagger tags of the original crop (local CPU, added for D26) | yes, as text | anime refine pass (native prompt format); caption template for SCAIL-2, VACE and Wan-Animate-2 |
| Character sheet, L2 (≈ 10 generated views and expressions, approved by the user) | yes | VACE (several `src_ref_images`), SCAIL-2 (experimental multi-reference), LTX Ingredients (one composite image); best-view selection (done locally) for single-reference models |
| Character LoRA, L3 (trained remotely on the sheet) | stays remote, cached | VACE and the refine pass. Not Wan2.2-Animate (its README advises against Wan2.2 LoRAs). |

**Design consequence: match control strength to the edit type.**
- Recolour or outfit edits: strong control (line art or gray plus mask).
- Build and age edits: pose plus a *dilated* mask only, so the silhouette is free to change.
- Species swap ("small robot"): pose only, or a coarse layout box.

VACE and Wan-Fun expose this directly (`control_context_scale`, choice of condition). Animate has only the skeleton and face crops, which suits build and age edits.

---

## 3. Candidates

### 3.1 Keyframe edit (preview)

| Model | What it does / conditioning | Animation fit (evidence) | Code / weights licence | VRAM, speed (our sizes ≈ 512–1024 px) | Maturity |
|---|---|---|---|---|---|
| **Qwen-Image-Edit-2511** (Alibaba, Dec 2025) | Instruction edit with 1–3 input images. 2509 added native ControlNet-style inputs (keypoint, edge, depth maps as extra images); 2511 is described as continuing that line with "improved character consistency, mitigate image drift". Integrated LoRAs. | No official anime evaluation. There are community anime and flat-cel LoRAs for 2511 (qualitative only). Holding line weight and flat colour has **not been shown**: it must be measured. | Apache-2.0 (QwenLM/Qwen-Image) / Apache-2.0 (HF) | 20B MMDiT plus a Qwen2.5-VL-7B encoder: ≈ 57 GB in bf16 (**unverified**, from parameter counts), so H100 or A100-80. FP8 or GGUF fits an L40S. ~40 steps with CFG takes tens of seconds per image (**unverified**). Lightning LoRA (Apache-2.0): 4–8 steps. | diffusers `QwenImageEditPlusPipeline`, ComfyUI native, large LoRA ecosystem |
| **FireRed-Image-Edit-1.1** (Xiaohongshu, Mar 2026) | Qwen-Image-Edit-architecture fine-tune. Claims open-source SOTA on GEdit (7.94 vs 7.88 for 2511) and "SOTA identity consistency". | None anime-specific. Its showcases are photos and portraits. | Apache-2.0 / Apache-2.0 | Claims "4.5 s with 30 GB VRAM" with their distillation and quantisation stack (vendor claim, **unverified**) | diffusers (same pipeline), ComfyUI repo, LoRA zoo |
| **FLUX.3 image klein** (BFL, Oct 2026) | 5.6B; text-to-image, editing, multi-reference, bounding-box placement | No anime evidence found | "FLUX Kommunity" licence: free commercial use under **$5M annual revenue** (per VentureBeat; licence text gated, **unverified** detail) | Runs in ≥ 8 GB; 7.2 s per 1024² edit on an RTX 5090 at INT8 with 16 steps (vendor figures) | diffusers; gated download |
| **FLUX.2 klein 4B** (BFL, Jan 2026) | Small distilled model with reference editing | No anime evidence | Apache-2.0 / Apache-2.0 | small (4B); fits L4 | diffusers, ComfyUI |
| **HiDream-O1-Image** (May 2026) | 8B pixel-space unified model: instruction editing, subject personalisation; skeleton and layout conditioning on its IP pipeline | No anime evidence. The default prompt agent uses Gemma-4-31B (extra weights and licence; can be switched off, **unverified**). | MIT / MIT | 8B; **unverified** speed | transformers-based, own scripts; young |
| **Step1X-Edit v1.x**, **OmniGen2**, **BAGEL**, **LongCat-Image-Edit**, **HiDream-E1.1** | Older instruction editors (2025) | Outscored by the above on GEdit (vendor tables) | All Apache-2.0 or MIT (HF cards) | 7–20B | maintained to varying degrees; kept as fallbacks only |
| **Qwen-Image-Layered** (Dec 2025) | Decomposes an image into RGBA layers | Useful to get alpha for the preview without keying | Apache-2.0 | **unverified** | diffusers |
| **Anime SDXL family** (Illustrious-XL, NoobAI-XL, Animagine-XL 4) + ControlNet lineart/openpose + IP-Adapter | Strong anime priors with explicit line-art control: best at *keeping* line weight. But there is no instruction following: an edit means writing a full prompt and inpainting. | Very strong anime style (community standard) | Illustrious: CreativeML OpenRAIL-M; Animagine 4: OpenRAIL++-M; NoobAI: FAIPL-1.0-SD (use restrictions; derivatives must stay open: **check before shipping**) | ≈ 10–12 GB, a few seconds per image on an L4 | very mature (ComfyUI, diffusers) |
| *Re-admitted (D26):* **Qwen-Image-2.1** (Sep 2026) | 7B unified generation and editing, **native RGBA**, masks, up to 10 references: on paper the best fit for our layer output | — | **Qwen Research Licence: non-commercial only** | 7B | diffusers |
| *Re-admitted (D26):* **FLUX.1 Kontext [dev]**, **FLUX.2 [dev]**, **FLUX.2 klein 9B** | Strong instruction editors | — | FLUX non-commercial licence | 12–32B | mature |

Line art and flat colour: none of the open instruction editors publishes line-weight or palette fidelity. The usual failure modes of DiT editors on cel art are anti-aliased or "painted" shading creeping into flat fills, line thickness changing, and slight hue drift. Our own measurements in §6 must decide this. Mitigations to test:
1. Ask for "keep flat cel shading and the same outline weight" in the prompt.
2. Pass the original line art as a second image.
3. Re-flatten after generation (palette quantisation to the reference palette): a local, deterministic step.

### 3.2 Propagation to the whole shot

| Candidate | What it does / inputs | Animation fit (evidence) | Code / weights licence | VRAM, speed (5 s shot ≈ 120 frames at ≈ 512×768 crop) | Clip length / chunking | Maturity | Known failure modes |
|---|---|---|---|---|---|---|---|
| **Wan2.2-Animate-14B** (Sep 2025) | Reference image + per-frame pose video (ViTPose whole-body) + face crops (Face Adapter). Modes: *animation* (reference moved by the driving motion) and *replacement* (into the original scene with SAM2 mask + Relighting LoRA). | The paper claims skeletons "generalise better to non-humanoid characters" than SMPL and lists cross-style transfer, but shows **no anime or flat-colour results**. Community anime results not found (**unverified**). | Apache-2.0 (Wan2.2) / Apache-2.0. **Preprocessor trap:** its bundled person detector is YOLOv10m (THU-MIG/yolov10, **AGPL-3.0**). Replace it with our own mask bbox. ViTPose code is Apache-2.0. | Single-GPU with `--offload_model`. No official Animate timing. Extrapolated from the official Wan2.2-A14B single-GPU table (40 steps + CFG, 480p, 81 frames: 5.4 min on H100, 13.1 min on A100, 41 GB peak): ≈ 4 s per DiT pass. Animate default 20 steps, no CFG ≈ 1.5–2 min per 77-frame segment on H100 (**unverified**). | 77 frames per segment; next segment conditioned on the last 1 or 5 frames of the previous one (paper §3) | Official code; ComfyUI native (Mix/Move workflows); diffusers pipeline; Kijai wrapper | Body-shape mismatch "may cause deformation" (paper limitation); 2D-skeleton ambiguity; missing keypoints. The README says LoRAs trained on Wan2.2 are not recommended for Animate, so distillation LoRAs are a risk. |
| **Wan-Animate-2 (Wan2.2-Animate-2-14B, Base and Distilled)** (Aug 2026) | Reference image + **raw driving video** (no pose extractor) + text; viewpoint control. A Lite real-time variant is described but its weights are not listed. | Demo reference is an illustrated cat character; no anime evaluation. No replacement mode documented (character animation only). | Apache-2.0 / Apache-2.0 | Repo defaults are tuned for 8×A800 at 720p; 480p tested on 2×A800. **Single-GPU feasibility unverified.** The Distilled model runs 10 steps without CFG (≈ 4–8× fewer DiT passes than Animate v1 with CFG). | not documented (**unverified**) | diffusers `WanAnimate2Pipeline` (PR #14412). The HF card says ComfyUI is done; the GitHub README still lists ComfyUI as to-do. Contradictory. | Possible shape and appearance leakage from the driving video (our hypothesis, untested); needs an LLM-written caption in its own format |
| **SCAIL-2** (Z.ai, Jun 2026; added for D26) | Reference image(s) + driving video, *end-to-end* (latent visual information concatenated in context, no skeleton) or *pose-driven*; animation and replacement modes; SAM3 masks select the character | SCAIL v1 data includes 2D/3D animation, MMD and Live2D; v1 paper shows anime characters and anime-as-driver (§3.7). SCAIL-2: no anime evaluation | Apache-2.0 (zai-org/SCAIL-2) / MIT (HF) | 14B (Wan2.1). VRAM and timing **not published**; a "VRAM-friendly version" exists. 512p or 704p ("pose-driven performs better at 704p"). | 81-frame training clips; ComfyUI defaults: 81-frame segments, 5 overlap frames | ComfyUI native (Comfy-Org/SCAIL-2), GGUF builds, MLX port | Same silhouette-leakage risk as Animate-2 in end-to-end mode; multi-reference "not optimized" |
| **One-to-All Animation 14B** (Nov 2025) | Reference image + pose; alignment-free (handles reference and driver proportion mismatch) | Cartoon and anime reference set with author metrics (§3.7) | Apache-2.0 (code and weights) | 14B (Wan-based); **unverified** | — | research code; Kijai pose-scaling node | 2D pose from the driver |
| **HY-OmniWeaving** (Tencent, Apr 2026; added for D26) | Text + image(s) + source video to edited video; reference-to-video; 1–4 reference images; keyframes | No anime evidence | Tencent HY Community: **excludes the EU, UK and South Korea, including use or display of outputs** | HunyuanVideo-1.5 base (8.3B per secondary sources); example config uses 8 GPUs, CPU offload on by default | — | official scripts | territory |
| **Wan2.1-VACE-14B / Wan2.2-VACE-Fun-A14B** | All-in-one: reference-to-video, control video (pose, depth, scribble, gray, layout, flow), masked V2V, any frame pinned through the temporal mask; combinable | General model. AniSora shows Wan bases handle anime well when fine-tuned; VACE itself has no anime evaluation. | Apache-2.0 (ali-vilab/VACE, VideoX-Fun) / Apache-2.0 | 14B (2.1) or 2×14B MoE (2.2, 64 GB on disk). ≈ 41 GB peak at 480p (from the base Wan table). ≈ 1.5–3 min per 81-frame chunk on H100 at 20–40 steps (**unverified**). | 81 frames (trained at 16 fps); chunk with overlap and pin the last frames of the previous chunk | Mature: ComfyUI native, Kijai wrapper, VideoX-Fun, diffusers (2.1) | Reference identity weaker than in Animate; chunk-to-chunk drift; control too strong locks the old silhouette |
| **Wan2.2-Fun-A14B-Control** | Reference image + control video (canny, depth, pose, MLSD, trajectory) | as VACE | Apache-2.0 / Apache-2.0 | as VACE | 81 frames, 16 fps | VideoX-Fun, ComfyUI | as VACE |
| **Index-AniSora V3.x** (Bilibili) | Wan2.1/2.2 I2V fine-tuned on >10M anime clips; arbitrary-frame (first/mid/last) guidance. The README *demos* line-art-guided "video style transfer" from edited first/last frames and pose/depth/line-art guidance, but the released scripts only cover arbitrary-frame I2V and 360° rotation. | **Best anime prior of any open video model** (IJCAI'25; anime benchmark) | Apache-2.0 / Apache-2.0 | 14B; "5 s 360p in 8 s" (multi-GPU, vendor); 8-step V3.2 | 81 frames at 16 fps | research code; ComfyUI via Wan loaders (**unverified**) | Keyframe-only control does not follow our original motion. Useful as a base for a future anime LoRA, or if the guided variant is released. |
| **ToonComposer** (Tencent ARC, ICLR 2026) | Colour keyframe + sparse sketch keyframes + motion masks → in-betweened and coloured cartoon video | Built for cartoons (inbetweening plus colorisation) | MIT / MIT (built on Wan2.1-I2V-14B, Apache) | **≈ 57 GB for 61 frames at 480p** (README); H100 or A100-80 | user-set; 61-frame example | research code (last update Aug 2025); no ComfyUI | Needs per-frame or keyframe *sketches of the new design*, which we do not have. Motion comes from sketches and inbetweening, not from our original. |
| **LTX-2.3 / LTX-2.5 (22B) + IC-LoRAs** (Lightricks, 2026) | Keyframe conditioning at any frame; IC-LoRAs for pose, depth and canny (official for LTX-2 19B; a third-party union LoRA exists); official IC-LoRAs for colorisation and **Alpha-Gen (matting)** on 2.5 | General; no anime evaluation | Code: Apache-2.0 (LTX-2 repo) and the LTX-2 community licence (ComfyUI-LTXVideo). Weights: **LTX-2.x Community Licence: free commercial use under $10M annual revenue**, paid above. | 22B; quantised variants for consumer GPUs (**unverified**); fast | up to ~20 s per generation (**unverified**) | ComfyUI official, diffusers (2.3) | Control is weaker on identity; no reference-image adapter (the keyframe acts as the reference) |
| **JoyAI-Video-Edit 1.1** (JD, Aug–Nov 2026) | Streaming instruction *and* reference-image video editing; v1.1 "improved reference-image-guided character replacement while preserving source motion"; the paper describes editing a keyframe and propagating it | General; no anime evidence | Apache-2.0 / Apache-2.0. Condition encoder MiMo-VL is MIT; the optional prompt enhancer Qwen3.6-27B can be disabled (`JOYOMNI_PE_BACKEND=none`). | 16B; 720p ~46.5 GB steady; 480p ≈ 28 GB peak; real-time on an RTX 5090 at 840×480 | streaming, unbounded length (bounded KV state) | new; own deployment stack | unknown; whole-frame editor, so we would feed it the crop on a key colour |
| **Loxi-Edit** (Soul AI Lab, Dec 2026, "V1.0 Preview") | Real-time reference-guided character replacement; claims realistic, **anime** and animal references | Claimed (project page) | Apache-2.0 / Apache-2.0 (Wan2.1-T2V-1.3B base) | 1.3B, 4 steps; benchmarked on 4× RTX PRO 6000 | streaming | preview; heavy custom kernels (SageAttention, vLLM, lightx2v) | unknown |
| **LVCD** (SIGGRAPH Asia 2024) | Reference-based line-art *video* colorisation; sequential sampling for long videos | Built for anime | Code: **no licence file** in the repo (all rights reserved by default). Weights need SVD: Stability Community Licence (free under $1M revenue). | SVD-class, ~24 GB | long via overlapped blending | 2024, unmaintained | Needs line art of the new design per frame |
| **AniDoc** (CVPR 2025) | Line-art video colorisation from a reference character, 14-frame windows | Built for anime | Code: Apache-2.0 badge; weights MIT. But it needs SVD (Stability Community Licence) and **CoTracker2 (CC BY-NC)**. | ≈ 14 GB | 14 frames (works to ~72 per README) | 2024–25 | Needs line art of the new design |
| **ToonCrafter** (2024) | Cartoon in-betweening between two keyframes | anime | Apache-2.0 code; weights' licence not stated (**unverified**; README: "research exploration") | ~24 GB, 16 frames at 512×320 | 16 frames | stale | too short, too low resolution |
| **EbSynth-style propagation** (ReEzSynth, MIT) | Patch-based propagation of a stylised keyframe along guide frames (the original crops) | Traditional tool for cel recolouring | MIT (ReEzSynth). The original ebsynth repository was not checked (**unverified**). | CPU/GPU, seconds per frame (**unverified**) | any; multiple keyframes blended | community | breaks on any change of shape or disocclusion |
| **TokenFlow** (MIT), **FRESCO** / **Rerender-A-Video** (S-Lab NC) | Per-frame SD editing with attention or flow consistency | dated (SD1.5 era) | TokenFlow MIT; FRESCO and Rerender **non-commercial** | — | — | stale | flicker; quality behind video DiTs |

On the hybrid suggested in the brief (regenerate line art per frame from the warped skeleton, then colourise from the reference): no open model generates *new-design line art* from a skeleton. That is the hard problem itself, and the colourisers (LVCD, AniDoc, ToonComposer) all assume the line art already exists. The only practical way to make it happen is the multi-keyframe route:
1. Edit 3–6 keyframes with the preview model, conditioning each on the approved reference.
2. Extract their line art.
3. Let ToonComposer in-between with motion masks.

This keeps line art crisp but follows the original motion only at the keyframes. Record it as an experiment, not a pipeline.

### 3.3 Matte

Generate on a flat key colour that is not in the reference's palette (computed locally from the reference). Chroma-key it, then refine the edge with sam2 (Apache-2.0, already a backend). Alternatives: BiRefNet (MIT) per frame; the LTX-2.5 Alpha-Gen IC-LoRA (LTX licence); Qwen-Image-2.1 native RGBA (non-commercial). Measure boundary F against the original mask on non-shape edits (brief item 7).

### 3.4 Anime image models for the preview and keyframe edit (added for D26)

None of these models publishes an identity-retention measurement for "edit an existing anime character". The identity columns below are **expectations from how each model works, not measurements**, and §6 must measure them. Licences are from the Hugging Face model cards, read on 2026-12-16 (§9).

#### Anime base models (text-to-image; edits go through img2img or inpaint)

| Model | Arch / size | How an edit of an existing frame is done | Expected identity retention: older / more muscular / new outfit / different character | Licence | VRAM | Maturity |
|---|---|---|---|---|---|---|
| **NoobAI-XL 1.1 (eps) / V-pred 1.0** (Laxhar, Nov–Dec 2024) | SDXL U-Net, 2.6B, booru-tag prompts | Inpaint inside a dilated character mask, with an anime line-art ControlNet (`noob-sdxl-controlnet-lineart_anime`), an OpenPose ControlNet, or the NoobAI inpainting ControlNet. Appearance carried over by `Noob_ipadapter` or reference-only attention. Denoise sets how much changes. | **Outfit: good.** Mask the clothes and keep line art outside them, and the face is untouched. **Older: fair.** Head inpaint with age tags; anime identity lives in hair, eyes and palette, which age tags also change. **Muscular: fair to poor.** Line-art control must be dropped on the body (pose plus dilated mask), so the body is redrawn from tags. **Different character: good** (text-to-image plus OpenPose). Edits are written as *tags*, not instructions. | FAIPL-1.0-SD: a copyleft "SD variant". Derivatives, including LoRAs, must use the same licence, and network users of a *modified* model must be offered its source. Outputs are not covered. NoobAI ControlNets: FAIPL. `Noob_ipadapter`: OpenRAIL-M. NoobAI inpaint ControlNet (Wenaka): Apache-2.0. | ≈ 8–12 GB; seconds per image | Very mature (ComfyUI, diffusers, kohya); the largest anime ControlNet and LoRA ecosystem |
| **Illustrious-XL v2.0** (OnomaAI, Apr 2025; v1.0/1.1 earlier) | SDXL, 2.6B | As NoobAI. Illustrious OpenPose and soft-edge ControlNets exist (community; licences untagged). | As NoobAI. | CreativeML OpenRAIL-M (use restrictions only) | ≈ 8–12 GB | Very mature. OnomaAI's later models (an "Illustrious Z" is mentioned by secondary sources) are **not on Hugging Face** (**unverified**). |
| **Animagine XL 4.0** (Cagliostro, Jan 2025) | SDXL | As above | As above | OpenRAIL++-M | ≈ 8–12 GB | Mature |
| **Anima** (CircleStone Labs, base released 2026; 2.49M downloads) | ≈ 2B DiT derived from Cosmos-Predict2-2B; Qwen3-0.6B text encoder; Qwen-Image VAE; tags and natural language. Turbo variant: 8–12 steps. | Text-to-image only on the card; no inpaint or edit pipeline documented. Community controls: `Anima-LLLite-Regional-Controlnet` (Apache-2.0) and `Anima-ControlNet-VACE-Canny` (CircleStone NC). | Probably the best current anime prior (the newest training data, cutoff Sep 2025), but the editing tools are immature. Best suited to a **different character**, or to making the sheet from tags plus a LoRA. | **CircleStone Labs Non-Commercial License + NVIDIA Open Model License.** Outputs may be used commercially. | Not stated (2B, so probably under 12 GB; **unverified**) | Young (2026); LoRA training documented (rank 32, LR ≈ 2e-5, LLM adapter frozen) |
| **Neta Lumina / NetaYume Lumina** (2025) | Lumina-Image-2.0, 2.6B | Text-to-image; limited control ecosystem | As Anima | Apache-2.0 | ≈ 10–14 GB (**unverified**) | Moderate |
| **Illustrious-Lumina v0.03** (OnomaAI, Apr 2025) | Lumina-2 based, 2B | Early preview | — | Apache-2.0 | — | Preview only; not recommended |

#### Instruction editors (re-admitted or new under D26), with anime add-ons

| Model | Edit mode | Anime fit (evidence) | Multi-reference | Licence | VRAM / speed | Maturity |
|---|---|---|---|---|---|---|
| **Qwen-Image-Edit-2511** (still the primary) | Instruction edit with 1–3 images; keypoint and edge maps as extra images | No official anime evaluation. Anime LoRAs: `Qwen-Image-Edit-2511-Anime` (Apache-2.0) and `Qwen-Image-Edit-2509-Photo-to-Anime` (MIT). These are *style-conversion* LoRAs that turn photos into anime. They do not help keep an anime identity, and could restyle the character, so use them only if the edit drifts toward realism. | 1–3 images; the Multiple-Angles LoRA re-renders the same character from a chosen azimuth, elevation and zoom (§3.5) | Apache-2.0 | §3.1 | Mature |
| **Qwen-Image-2.1** (Sep 2026; **re-admitted**) | Unified generation and editing; masks; **native RGBA** | No anime claim (the card shows portraits, typography and products) | **Up to 10 reference images**; identity "preserved for people and products" (card) | Qwen Research Licence (non-commercial) | 7B, BF16, 40 steps; no timing given | diffusers |
| **FLUX.2 [dev]** (Nov 2025; **re-admitted**) | Text-to-image plus single- and multi-reference editing "with no need for finetuning" for character references | No anime evidence | Multi-reference (no maximum stated on the card) | FLUX Non-Commercial Licence. The card's "outputs for commercial purposes" line contradicts its licence section: read the full text if plans change. | 32B; 4-bit fits an RTX 4090 (card) | Mature |
| **FLUX.1 Kontext [dev]** (May 2025; **re-admitted**) | Instruction edit, single image | Community anime LoRAs exist, e.g. "Anime-Image-Purifier" (Apache-2.0) and a grey-to-colour anime LoRA (licence untagged). All qualitative. | 1 | FLUX.1 [dev] Non-Commercial | 12B; ≈ 24 GB | Mature |
| **FLUX.2 klein 9B** (Jan 2026; **re-admitted**) | Small distilled editor | No anime evidence | yes | FLUX Non-Commercial | 9B | diffusers |
| **Ideogram 4.6 dev** (new, Dec 2026) | Unified text-to-image and edit: "changes what you ask for and keeps the rest"; 12 steps, no CFG | No anime claim. The card claims "subject, style, and character consistency" from reference images (mascot demo). | "One or more" images within a 20,480 reference-token budget | Ideogram 4.6 Non-Commercial; commercial use allowed under US$1M annual revenue. Offering it as a hosted service needs a separate agreement. Code Apache-2.0. | 9.3B; fp8 or nf4 fits 24 GB | Brand new; ComfyUI and GGUF builds already exist |
| **FireRed-Image-Edit-1.1** | As in §3.1 | Photos and portraits only | As Qwen | Apache-2.0 | §3.1 | §3.1 |
| **MiniMax-H3-Image** (Nov 2026) | Unified text-to-image and edit, 6 steps, up to 16 references | Illustration styles shown; no anime claim | up to 16 | MiniMax-H3-Image Community Licence: **excludes the EU, UK, South Korea and USA, including use or display of outputs** | 33.1B DiT plus a 66.7 GB text encoder; listed for H200-class GPUs | New; prompt enhancement via a hosted MiniMax API |
| **HunyuanImage-3.0-Instruct** | Instruction edit | — | — | Tencent Hunyuan Community: excludes the EU, UK and South Korea | very large (MoE, 80B class; **unverified**) | — |

**Recommendation for the preview.**
- **Keep Qwen-Image-Edit-2511 as the editor.** Instruction following is what turns "older" and "more muscular" into a picture, and the anime SDXL models cannot do that from one sentence.
- **Add the anime refine pass** (NoobAI-XL or Illustrious-XL with line-art ControlNet, low denoise, WD tags). Measure whether it improves the line and colour metrics without changing the identity (DINOv2 and CCIP, §6).
- **A/B arms:** Qwen-Image-2.1 (multi-reference, RGBA), Ideogram 4.6 dev, and FLUX.2 [dev].
- **Different character:** NoobAI or Anima text-to-image with an OpenPose ControlNet from the original pose. This beats an instruction editor on style.

Licence note: a character LoRA trained on NoobAI-XL is a FAIPL derivative. That is fine for private use. If Thunkin were ever offered to others over a network, the LoRA and its "source" would have to be offered too.

### 3.5 Character sheets (L2) and multi-reference video models

**Making the sheet from one approved image.** Every route below is generated, so the user must approve the sheet (§7).

| Route | How | Evidence | Licence |
|---|---|---|---|
| **Qwen-Image-Edit-2511 + Multiple-Angles LoRA** (fal, Jan 2026) | One call per view, with azimuth, elevation and zoom as parameters; the approved keyframe is input 1. ComfyUI ships a template for it. Expressions: plain instruction edits ("same character, angry, mouth open"), with the keyframe as reference. | Popular (114k downloads); no anime-specific evaluation found | Apache-2.0 (LoRA and base) |
| **"Character Turnaround Sheet" LoRA** for Qwen-Edit 2511/2509 (Civitai) | Turns one 600×1080 input into a 2600–3000×1080 sheet in one image | Its author notes that on 2511 "the output characters are always narrower than they should be": bad for a "more muscular" edit | Civitai listing; licence **not checked** |
| **Index-AniSora V3.2, character 3D / 360°** (Sep 2025) | Image-to-video orbit from a front-facing illustration; pick frames as sheet views | The only **anime-trained** multi-view route. Shown in demos; quality on *edited* designs untested. Expressions not covered. | Apache-2.0 (V3 per README) |
| **Qwen-Image-2.1 / FLUX.2 [dev] / Ideogram 4.6 dev** multi-reference | Generate each view or expression with the approved keyframe (and earlier views) as references | No anime evidence | NC / NC / NC under $1M |
| 3D-reconstruction routes (CharacterGen, StdGEN, RCM) | Single image to a 3D anime mesh in A-pose, then render views | Canonical A-pose output and no expressions; RCM code "to be released" | various; not pursued |

Sheet contents, proposed: front, ¾ left, side left, ¾ right, back, plus one close-up face; expressions neutral, smile, angry or shout, and mouth open (dialogue). Run each through the anime refine pass. Total ≈ 10 images.

**Which video models take more than one reference image, and how:**

| Model | References | How they are passed | Motion from our original? | Licence |
|---|---|---|---|---|
| **Wan2.1-VACE-14B / Wan2.2-VACE-Fun** | Several (`--src_ref_images` takes a list; no maximum documented) | Reference images go in front of the latent sequence, combined with `src_video` (control) and `src_mask` | **Yes** (pose, layout, scribble, mask) | Apache-2.0 |
| **SCAIL-2** | 1 officially; "zero-shot multi-reference … not optimized", quality may drop (README) | Extra reference latents in context | **Yes** (pose-driven or end-to-end) | Apache-2.0 / MIT |
| **Phantom-Wan 1.3B/14B** | Up to 4 | Subject-to-video from references plus text | **No** control video (combining it with VACE is community practice, **unverified**) | Apache-2.0 |
| **MV-S2V** (SIGGRAPH 2026, Wan2.1-14B) | Several views of one subject | Subject-to-video | No | Licence not tagged on HF (**unverified**) |
| **LTX-2.5 "Ingredients" IC-LoRA** | One **composite sheet image** (characters, props, location), looped as a static video; clips of at least 121 frames | IC-LoRA | Only with another IC-LoRA (stacking **unverified**) | LTX-2.x Community (free under $10M) |
| **HY-OmniWeaving** (Apr 2026) | 1–4 images (compositional), plus "text-image-video-to-video" editing | MLLM + MMDiT | **Yes** (source video edited) | Tencent HY Community: **EU, UK and South Korea excluded, outputs included** |
| **Wan2.2-Animate-14B**, **Wan-Animate-2**, **SCAIL (v1)**, **One-to-All** | 1 | — | yes | Apache-2.0 / MIT |

So L2 reaches the video step in two ways:
1. directly, in VACE (and experimentally in SCAIL-2, Phantom, OmniWeaving, LTX Ingredients);
2. indirectly, by picking per shot the sheet view whose orientation best matches the shot's first frame, and using it as the single reference for Animate or SCAIL-2. This choice runs locally on CPU, by DINOv2 or CCIP similarity of each view to the original first-frame crop.

### 3.6 Character LoRA training on the sheet (L3)

| Target | Images | Steps (community defaults) | Time and cost on an H100 (`eu`, $5.96/h) | Per edit practical? | Sources |
|---|---|---|---|---|---|
| **NoobAI / Illustrious SDXL LoRA** (refine pass and sheet) | 10–20 sheet images (5–100+ is the community range) | ≈ 500–1500 | ≈ 6–15 min including load, so ≈ $0.6–1.5 (**unverified** estimate; no H100 timing published) | Borderline yes: minutes, if the sheet is approved first | kohya or ai-toolkit community guides |
| **Qwen-Image(-Edit) LoRA** | 10–30 | ≈ 1000 | ≈ 20–40 min (**unverified**). Price proxy: fal's Qwen-Image trainer at $0.002 per step is ≈ $2 per 1000 steps. | No, as a per-edit step | fal trainer pricing |
| **Wan2.1-T2V-14B LoRA** (usable by VACE, and by SCAIL or SCAIL-2 since both are Wan2.1-based; compatibility **unverified**) | 10–30 images, image-only is supported (musubi-tuner and ai-toolkit) | 500–2000 (the ai-toolkit example uses 2000; "500–4000 is a good range") | Civitai: "~1–3 min per 100 steps", so 2000 steps take 20–60 min (GPU unstated). At 500 steps on an H100: ≈ 8–20 min plus 3–5 min load, so **≈ $0.8–2.5**. 1000+ steps: ≈ $2–6. | No for per-preview; **yes once per character design** if shots reuse it | Civitai orchestration docs; ai-toolkit example config; musubi-tuner guidance (12 GB+ for image-only training) |
| **Wan2.2-Animate-14B** | — | — | — | **No**: the README says "we do not recommend using LoRA models trained on Wan2.2" for Animate | Wan2.2 README |
| **Wan-Animate-2** | — | — | — | LoRA support not documented | HF card |
| **Anima** | 10–30 | rank 32, LR ≈ 2e-5, LLM adapter frozen (card) | small model, so probably minutes (**unverified**) | yes (NC licence) | Anima card |

Conclusion:
- L3 is **not** a per-edit "minutes" step for the 14B video models. It is a once-per-character-design cost of ≈ $1–3 and ≈ 10–35 min, cacheable by the sheet hash in WP-10.
- An SDXL LoRA for the refine pass is close to the minutes target.
- Recommend L3 only if L2 fails the identity stop/go (§6). Train it as a separate job with its own cap, and show the time estimate in the UI.

### 3.7 Anime video evidence: demonstrated vs. claimed

| Model or method | What is shown | Status |
|---|---|---|
| **Index-AniSora V2/V3.x** (Bilibili; Apache-2.0) | Anime image-to-video, arbitrary-frame guidance and 360° character rotation; a benchmark of 948 anime clips; more than 10M training clips (IJCAI'25) | **Demonstrated** for keyframe-driven anime I2V. Pose, line-art and style-transfer guidance: demos only, release status unclear. **AnyMask** (spatial and temporal masks) weights were released on 2025-10-31 with no write-up. |
| **SCAIL (v1)**, Dec 2025 | Training data includes 2D and 3D animation, MMD and Live2D. The appendix shows "thin-limb anime characters" and anime-as-driver ("reverse driving"). Studio-Bench includes 2D animated characters. | **Demonstrated in the authors' figures**; no third-party anime test found |
| **SCAIL-2**, Jun 2026 | SOTA claims on general animation; the README's multi-reference example prompt is an anime character | **Claimed** |
| **One-to-All Animation** (Apache-2.0) | Built a 1,000-image cartoon and anime set and reports PSNR, SSIM, FID and FVD on "Cartoon". The reference is the cartoon; the driver is human video. | **Demonstrated (author metrics)** for anime *references*; anime *drivers* untested |
| **Wan2.2-Animate-14B** | No anime in the paper. Community: proportion mismatch is "a common issue"; workarounds are Kijai's OneToAll pose-scaling node and a "human_video → SCAIL → WanAnimate" hybrid. | Anime driver **not demonstrated** |
| **Wan-Animate-2** | Results include "cartoon characters, robots, and animals"; synthetic training data includes "anthropomorphic cartoon animals" | Cartoon references **shown**; anime drivers **not** |
| **VACE** | A community blog says pose-plus-reference works on "anime, stylized and 3D characters" | **Claimed**, one blog |
| **Wan anime and flat-colour LoRAs** | `wan-flat-color-v2` (Apache-2.0, Wan2.1-T2V-14B; triggers "flat color, no lineart"). A Reddit comment says line-art animation "needs the full unquantized model". | Qualitative or anecdotal |
| **LTX-2.5** | Ingredients examples are 3D, Pixar-like and live-action. The Colorization IC-LoRA is greyscale-to-colour driven by *text*, not a reference: **not** a line-art colouriser. | No anime evidence |
| **Loxi-Edit** | Claims anime references for character replacement | **Claimed** |
| **HY-OmniWeaving** | Video editing (style transfer, object replacement); no anime | Not anime-tested; territory-excluded |
| **Re-admitted anime methods (D26):** BasicPBC (S-Lab NC), MangaNinja (CC BY-NC), AniDoc (needs CoTracker2, CC BY-NC) | Line-art colourisation from a coloured reference. BasicPBC works on segments (exact flat fills, keyframe-based); MangaNinja is per image; AniDoc works in 14-frame windows. | Demonstrated on the authors' anime data. Useful **only for recolour edits**, where the original line art stays valid. |
| **LVCD** | Line-art video colourisation | Still excluded: the code has no licence at all (all rights reserved), which is not "non-commercial" |
| **Diffutoon-2** (Nov 2026), **AnimeAdapter** (May 2026) | Real-to-toon shading; an SD anime appearance adapter | No code released yet |

**Bottom line:** no open model has published a result of *regenerating a changed design in existing anime footage while following the original motion*. SCAIL (v1) has the most relevant evidence; AniSora has the strongest anime prior but no motion-transfer input. Everything for our exact task must be measured (§6).

### 3.8 Text descriptions and a booru tagger

**Role of the text prompt when a reference image is given:**

| Model | Role of the text |
|---|---|
| Wan2.2-Animate-14B | **Essentially none.** The config hard-codes the prompt "视频中的人在做动作" ("the person in the video is doing an action"), and the inference commands take no prompt. Identity comes only from the reference image and face crops. |
| Wan-Animate-2 | **Required.** An LLM-written caption of the reference's *appearance and background* (not actions). The reference and latent branches have separate cross-attention prompts, and viewpoint is controlled by text. A wrong caption may fight the image (**unverified**). |
| SCAIL-2 | **Significant.** The prompt should describe the output video. The model is trained on long, detailed prompts, and short or empty prompts "usually give weaker results". |
| VACE | **Significant.** Text is the main semantic signal; the references give appearance and the control video gives layout. |
| LTX Ingredients | The prompt names the elements on the sheet. |
| Qwen-Edit and other editors | The instruction *is* the edit. |
| NoobAI / Illustrious / Anima | Booru tags: the native prompt format. |

**WD tagger on CPU: yes, it is sensible.**
- It runs once per edit, on the approved keyframe or the original crop. Speed does not matter.
- Its tags are the native vocabulary of the anime refine models, and they give a factual, image-derived caption skeleton (hair colour, eye colour, clothing items) for Wan-Animate-2, SCAIL-2 and VACE. That supports D26's "identity from images": the text is *derived from* the approved image rather than typed.

Candidates:
- **WD EVA02-Large v3**: 315M parameters, ONNX, Apache-2.0. The most accurate of the WD v3 family.
- **WD SwinV2 v3**: 98M parameters, Apache-2.0. Faster.
- **PixAI tagger v0.9**: Apache-2.0.
- Camie tagger v2 is GPL-3.0: avoid, to keep the code base free of copyleft.

CPU speed on the Ryzen 7 7700X: no published v3 CPU benchmark was found. From model size, expect ≈ 1–3 s per image for EVA02-L at 448 px and ≈ 0.2–0.5 s for SwinV2 with onnxruntime (**unverified estimate**).

**Caption template**, local: `"{1girl/1boy}, {hair}, {eyes}, {outfit tags}, {edit tags}; anime style, flat cel shading, clean line art"`, converted to a sentence for the video models. A small local VLM (Qwen3-VL-2B or 4B Instruct, Apache-2.0) can write the natural-language caption on CPU instead (tens of seconds, **unverified**). The tags must exclude content that the prompt guard (D21) refuses.

---

## 4. Comparison table (short form)

"Allowed (D26)" means admissible under D26: non-commercial and revenue-capped licences are allowed; territory-excluded ones are kept in consideration but not by default.

| Candidate | Stage | Code licence | Weights licence | Allowed (D26)? | VRAM | Speed (est.) | Anime fit | Identity levels it can use | Conditioning we can supply |
|---|---|---|---|---|---|---|---|---|---|
| Qwen-Image-Edit-2511 | preview, sheet | Apache-2.0 | Apache-2.0 | yes | ~57 GB bf16 / ~30 GB fp8 | s to tens of s per image | unproven; anime LoRAs are style converters | L1 (1–3 images), L3 | crop, keypoint map, line art (as images) |
| NoobAI-XL / Illustrious-XL + line-art ControlNet | refine pass, sheet, "different character" | various | FAIPL-1.0-SD / OpenRAIL-M | yes | ~8–12 GB | seconds | **strong (anime-native)** | IP-Adapter (L1), L3 (fast SDXL LoRA) | line art, pose, mask, booru tags |
| Anima | sheet, "different character" | — | CircleStone NC + NVIDIA OML | yes (NC) | 2B | fast (Turbo 8–12 steps) | strong (newest anime prior) | L3 | tags, LLLite control |
| Qwen-Image-2.1 | preview A/B, sheet | — | Qwen Research (NC) | yes (NC) | 7B | 40 steps | unproven | L1, **L2 (≤ 10 refs)** | crop, masks, RGBA |
| FLUX.2 [dev] | preview A/B, sheet | — | FLUX NC | yes (NC) | 32B | — | unproven | L1, L2 | crop, multi-ref |
| Ideogram 4.6 dev | preview A/B, sheet | Apache-2.0 | Ideogram NC (< $1M) | yes | 9.3B; 24 GB in fp8 | 12 steps, no CFG | unproven | L1, L2 | crop, multi-ref |
| FireRed-Image-Edit-1.1 | preview A/B | Apache-2.0 | Apache-2.0 | yes | ~30 GB (vendor) | ~4.5 s (vendor) | unproven | L1 | as Qwen |
| FLUX.3 image klein | preview | — (gated) | FLUX Kommunity (< $5M) | yes | ≥ 8 GB | ~7 s on RTX 5090 | unproven | L1, L2 | crop, multi-ref, boxes |
| MiniMax-H3-Image | preview | — | MiniMax H3 (excludes EU/UK/KR/**US**) | territory: no | 33B + 67 GB encoder | 6 steps | unproven | L2 (≤ 16 refs) | — |
| **SCAIL-2** | propagation (**primary**) | Apache-2.0 | MIT | yes | 14B; unverified | ~$0.58–1.37 per 5 s (unverified) | best evidence (v1 paper) | L1; L2 experimental | ref, crop video or pose |
| Wan2.2-Animate-14B | propagation A/B | Apache-2.0 | Apache-2.0 (detector AGPL: replace) | yes | ~41 GB+ | ~1.5–2 min / 77 frames on H100 | unproven; human-trained | L1 only | ref, skeleton, face crops |
| Wan-Animate-2 14B | propagation A/B | Apache-2.0 | Apache-2.0 | yes | unverified on 1 GPU | 10-step distilled | cartoon refs shown | L1 | ref, original crop video, caption |
| Wan VACE 14B / VACE-Fun A14B | propagation (**fallback**) | Apache-2.0 | Apache-2.0 | yes | ~41–64 GB | ~1.5–3 min / 81 frames | general; anime claimed by one blog | **L1, L2, L3** | refs, pinned keyframe, pose, mask, scribble, gray |
| One-to-All 14B | propagation (watch) | Apache-2.0 | Apache-2.0 | yes | 14B | unverified | cartoon refs measured | L1 | ref, pose |
| AniSora V3.x / AnyMask | sheet (360°), base | Apache-2.0 | Apache-2.0 | yes | 14B | fast (8 steps) | **strong (anime-trained)** | L1 | keyframes, masks |
| ToonComposer | propagation (hybrid) | MIT | MIT | yes | ~57 GB | unverified | cartoon-specific | L1 | colour keyframe, sketches |
| LTX-2.5 + IC-LoRAs (Ingredients) | propagation (watch) | Apache-2.0 / LTX-2 CL | LTX-2.x CL (< $10M) | yes | 22B, quantisable | fast | none shown | **L2 as one composite sheet** | keyframe, sheet, pose/depth/canny, alpha |
| HY-OmniWeaving | propagation | — | Tencent HY (excludes EU/UK/KR, outputs too) | territory: no | multi-GPU example | — | none shown | L2 (1–4 refs) | source video, refs, text |
| JoyAI-Video-Edit 1.1 | propagation (watch) | Apache-2.0 | Apache-2.0 | yes | ~28 GB at 480p | real-time class | unknown | L1 | crop video, ref, prompt |
| Loxi-Edit | propagation (watch) | Apache-2.0 | Apache-2.0 | yes | 1.3B | real-time (4 GPUs) | claimed | L1 | crop video, ref |
| BasicPBC | recolour only | S-Lab (NC) | S-Lab (NC) | yes (NC) | GPU; 2K may OOM at 16 GB | fast (**unverified**) | anime-native | keyframe colours | original line art + keyframe |
| EbSynth (ReEzSynth) | recolour fallback | MIT | — | yes | small | fast | good for recolour only | keyframe | keyframe, original crops |
| WD EVA02-L / SwinV2 tagger v3 | caption (local CPU) | Apache-2.0 | Apache-2.0 | yes | CPU | ~0.2–3 s per image (unverified) | anime-native | — | — |

---

## 5. Excluded and re-admitted (updated for D26)

**Re-admitted by D26** (non-commercial or revenue-capped; licence recorded so a change of plans can be checked):

| Model | Licence | Where it now fits |
|---|---|---|
| Qwen-Image-2.1 | Qwen Research Licence (NC) | preview and sheet A/B (multi-reference, RGBA) |
| FLUX.1 Kontext [dev], FLUX.2 [dev], FLUX.2 klein 9B | FLUX NC | preview and sheet A/B |
| Ideogram 4.6 dev (new) | Ideogram 4.6 NC; commercial under $1M; no hosted service | preview and sheet A/B |
| Anima | CircleStone NC + NVIDIA Open Model Licence | sheet, "different character" |
| NoobAI-XL and its ControlNets | FAIPL-1.0-SD (copyleft for derivatives) | refine pass |
| LTX-2.x | LTX-2.x Community (< $10M) | watch list |
| MangaNinja | CC BY-NC 4.0 (code) | recolour experiments |
| BasicPBC | S-Lab License 1.0 (NC) | recolour path |
| AniDoc | Apache code / MIT weights; needs CoTracker2 (CC BY-NC) and SVD (Stability Community, < $1M) | recolour experiments |
| FRESCO, Rerender-A-Video | S-Lab (NC) | still not recommended (SD1.5 era, superseded) |
| InfiniteYou | CC BY-NC 4.0 | still not useful (photoreal faces) |
| CoTracker / CoTracker3 | CC BY-NC | allowed under D26, but D15's decision for WP-09 stands |

**Kept in consideration but not benchmarked by default (territory):**

| Model | Licence clause | Trade-off of hosting outside the EU |
|---|---|---|
| HY-OmniWeaving, HunyuanVideo 1.5, HunyuanCustom, HunyuanImage 3 | Tencent (HY / Hunyuan) Community: "does not apply in the European Union, United Kingdom and South Korea". §5(c) also bars use or *display* of "Output or results" outside the Territory. | Moving the GPU step to a non-EU Modal region does not help if the lead (or any user) views or uses the output in the EU, UK or South Korea. If the lead is outside those territories: we lose D24's EU data residency for that step (client-side encryption still protects anything stored), and the licence notice and use-policy terms must be followed. No anime evidence, so not "clearly better" today. |
| MiniMax-H3 (video), MiniMax-H3-Image | Excludes the EU, UK, South Korea **and the USA**; bars use or display of outputs outside the territory; bars using outputs to improve other models | Modal is a US company and its non-EU regions include the US, so a compliant host would also need a non-US region (and possibly a non-US provider). An L3 LoRA trained on an H3-made sheet would breach the "improve other models" clause. Too large (33B plus a 67 GB encoder) and depends on a hosted enhancer. Not recommended. |

**Still excluded:**

| Model | Reason |
|---|---|
| LVCD | No licence file at all (all rights reserved), which is not a non-commercial grant; SVD base; needs new-design line art |
| ToonCrafter | 16 frames at 512×320; weights licence unclear; superseded |
| Animate Anyone family, StableAnimator, MimicMotion, Champ | Realistic humans; superseded by Wan-Animate and SCAIL |
| Kiwi-Edit | No licence tag on the weights (**unverified**) |
| YOLOv10 (Wan-Animate's bundled detector) | AGPL-3.0: replace with our own mask bbox (copyleft in our code path, not a licence-class issue) |
| Camie tagger v2 | GPL-3.0; WD v3 and PixAI taggers are Apache-2.0 |
| Diffutoon-2, AnimeAdapter | No code or weights released |

---

## 6. Benchmark plan for WP-11's first checkpoint (anime, three identity levels)

Goal: choose (a) the preview stack (Qwen-Edit-2511 with or without the anime refine pass; A/B against Qwen-Image-2.1, Ideogram 4.6 dev and FLUX.2 [dev]), (b) the propagation model (SCAIL-2 pose-driven, SCAIL-2 end-to-end, Wan2.2-Animate-14B, VACE), and (c) **how far up L1 → L2 → L3 v1 must go**. This is a spike: a throw-away Modal task per candidate behind `RemoteJob`, H100, one job per shot.

### Clips (all anime, per D26)

| ID | Clip | Why |
|---|---|---|
| S1 | F10 (walk, control points) upscaled ×3, re-rendered with flat cel colours and black outlines | exact motion ground truth |
| S2 | F03 (occlusion) | partial visibility |
| A1 | Lead's clip: **2D anime dialogue close-up**, 3–5 s | face identity, mouth shapes, held drawings, hair highlights |
| A2 | Lead's clip: **2D anime full-body action** (walk, run or fight), on twos or threes, 5–10 s | limb motion, smears, anime proportions (pose detectors) |
| A3 | Lead's clip: **3D CG anime-style (cel-shaded)**, 3–5 s | the D26 upper bound; perspective, rotation that shows unseen sides (where L2 should help) |
| A4 | Lead's clip: **2D anime with a turn** (the character turns from ¾ to profile or back) | the strongest L2 test: angles not in the keyframe |
| A5 (optional) | Fast action with squash-and-stretch | worst case |

Real clips stay local and are listed only by SHA256 (EVALUATION §5). Only crops, masks, skeleton, references and prompts leave the machine.

### Edits

1. "age this character by 30 years"
2. "make this character more muscular"
3. "change the outfit to a red coat" (recolour plus a partial shape change; also run through BasicPBC as the recolour baseline)
4. "replace with a different character: a small robot" (motion by trajectory only)

### Matrix (staged to keep the cost down)

- **Stage 1, preview (≈ $5):** 4 edits × A1–A4 × 4 editors, with and without the refine pass. Choose the preview stack. Approve one keyframe per edit and clip.
- **Stage 2, L1 propagation (≈ $40):** 4 edits × (S1 + A1–A4) × 4 propagation arms (SCAIL-2 pose, SCAIL-2 end-to-end, Animate-14B, VACE) = 80 runs at ≈ $0.5 each.
- **Stage 3, L2 (≈ $15):** for the best two arms only, on A1, A3 and A4, edits 1–3. Generate the sheet (≈ $0.5–1 per edit and clip) and re-run: VACE with the sheet as multiple references; SCAIL-2 with experimental multi-reference *and* with best-view selection; Animate with best-view selection.
- **Stage 4, L3 (≈ $10):** only if Stage 3 fails the identity gate. Train one Wan2.1-14B LoRA (500 steps) and one NoobAI LoRA per design, for 2 designs; re-run VACE (and SCAIL-2 if its LoRA loading works) on A1, A3 and A4.
- Total ≈ $70 (estimate). Seeds fixed; every run cached by WP-10 hashes.

### Automatic measures (per run)

As in the first survey (motion fidelity, temporal stability, timing, line and colour fidelity, untouched outside, cost and time), plus:
- **Anime identity:** CCIP (deepghs; an anime character-similarity model; `imgutils` code MIT, weights OpenRAIL) alongside DINOv2 (Apache-2.0). Score each output frame against the approved keyframe *and* the closest sheet view (L2/L3). Report the median, the 5th percentile and the slope over time.
- **Angle-split identity:** report identity separately for frames whose orientation differs from the keyframe's by more than ≈ 45° (estimated from the WP-09 skeleton's shoulder and hip widths, or by nearest sheet view). This is where L2 and L3 must earn their cost.
- **Pose-detector sanity:** fraction of frames where a ViTPose or DWPose detection on the *original* anime crops agrees with WP-09's points within 5% of character height (it decides whether pose-driven modes are viable; feeds O13).
- **Palette exactness:** fraction of flat-region pixels within ΔE 2 of the reference palette, before and after local re-flattening.
- **Caption sensitivity:** for SCAIL-2 and VACE on A1, the tag-templated caption against an empty prompt against a deliberately wrong hair colour, to measure how much text can override the image.

### Human rating

As before (blind, random order, 1–5 on: change happened, same character, moves like the original, flicker and line stability, overall), plus one question: **(f) "Is this the same character as the approved sheet from every angle?"** (L2 and L3 runs).

### Stop/go

- **Preview go:** at least one of 4 candidates is "usable" for at least 3 of 4 edits on A1–A4, *and* the refine pass does not lower CCIP to the original by more than 0.05 while improving palette exactness. Otherwise ship without the refine pass.
- **Propagation go at L1:** on A1–A3 for edits 1 and 2, median (c) ≥ 4, (b) ≥ 3, (a) ≥ 3 and (d) ≥ 3; S1 joint error ≤ 5% of height; ≤ $1.00 per 5 s and ≤ 15 min.
- **Go to L2** if L1 passes motion but fails identity: median (b) < 4 on A3 or A4, *or* CCIP 5th percentile on off-angle frames is below the on-angle median by more than 0.10. **L2 is adopted** if it raises (b) and (f) by at least 1 point median on A3 and A4 for ≤ $1 extra per edit.
- **Go to L3** only if L2 still fails (b) ≥ 4 on A3 and A4. **L3 is adopted** only if it lifts (b) by at least 1 point, costs ≤ $3 per design and trains in ≤ 20 min (otherwise it becomes an opt-in "high consistency" mode).
- **Pick** the propagation arm with the highest (c), then (b), then cost. If SCAIL-2 end-to-end wins on edits 3 and 4 but pose-driven wins on edits 1 and 2, ship both modes, chosen by the intent parser (§2 control-strength rule).
- **Conditional go:** if only edit 3 passes, ship recolour and outfit first (BasicPBC or VACE strong control).
- **Stop and escalate** if no arm reaches median (c) ≥ 3 on A1–A3. Next steps: a per-style anime LoRA on the VACE base, the watch list (One-to-All, LTX Ingredients, JoyAI, Loxi-Edit), or, if the lead is outside the excluded territories, a single HY-OmniWeaving trial.

---

## 7. Open questions for the project lead

Answered by D26 (2026-12-16): the licence bar (Q1), the GPU tier and cap (Q3, H100 and $2), occluders (Q6, re-layer with the original masks), and elbows and face points (Q4, deferred: O13).

Still open:
1. **Where are you (and any users) based?** The Tencent HY and MiniMax licences forbid *using or displaying outputs* in the EU and UK (MiniMax also the US), so hosting the step outside the EU does not help if you watch the result in the EU or UK. If you are inside those territories, those models stay excluded whatever their quality.
2. **Captioning.** Is a templated caption from the WD tagger (local CPU, Apache-2.0) enough, or do you want a small local VLM caption as well (Qwen3-VL-2B or 4B, Apache-2.0, a few GB download, slower on CPU)? Both stay local; no hosted LLM (D24).
3. **Sheet approval UX.** With L2, a generated sheet defines the character from every angle. Should the user approve the sheet (≈ 10 images) as well as the keyframe? This survey recommends yes: one extra click, and it stops a wrong back view from spreading to every shot.
4. **L3 cost and time.** A Wan 14B character LoRA is ≈ $1–3 and ≈ 10–35 min per character design (estimate). Is that acceptable as an opt-in "high consistency" step, cached across shots, if the benchmark shows it is needed? It needs a per-task cap above the default only if it is billed with propagation. As a separate job it fits under $2 at 500 steps.
5. **Real clips.** Can you supply A1–A4 (2D anime dialogue, 2D anime action on twos, 3D CG anime, a 2D turn), each 3–10 s?
6. **Different character.** Is "replace with a different character" in v1 scope? It changes the preview tool (text-to-image with pose on an anime model, not an instruction edit) and identity is then "the new design", which makes L2 more important.

## 8. Suggested changes to the WP-11 brief

The first-survey suggestions below still stand unless the D26 additions at the end of this list supersede them.

- **Checkpoint A, item 4:** name Qwen-Image-Edit-2511 and FireRed-1.1 as the A/B. Generate on a flat key colour chosen locally. Pass the WP-09 keypoint map and the original crop as extra images. Add a local palette re-flatten step.
- **Add a "timing" step to checkpoint B:** detect held drawings (on twos and threes) in the source, generate only unique drawings, and re-hold them. This keeps the animation's timing and roughly halves the cost. Wan models are trained at 16 fps, so frame-rate handling must be explicit.
- **Checkpoint B, item 6:** begin with a 3-way A/B spike (§6) before building `RegenerateTransform`. Choose the conditioning strength per edit type (§2).
- **Chunking vs. WP-10 caching:** Animate and VACE condition each chunk on the *output* of the previous one. Run all chunks of a shot sequentially in one job, or make each chunk's hash include the previous chunk's output hash. WP-10's "each chunk its own hash" works only with the second option.
- **Licence gate for preprocessors:** the brief should require checking the licences of *bundled* preprocessing models (YOLOv10 is AGPL; CoTracker is NC), not only the main model.
- **Per-task GPU and image:** `modal_settings.GPU` is global (L4). WP-11 needs a per-task GPU (H100) and weights in a Modal Volume. Measure cold start: 14B weights are ≈ 30–65 GB, so cold start may well exceed the 60 s assumption.
- **Item 10, motion fidelity:** state that the joint-error metric applies only when the skeleton topology is kept (not for "robot"). Use trajectory and centroid measures otherwise. Identity embedder: DINOv2 (Apache-2.0).
- **Item 7, matte:** prefer key colour plus sam2 over per-frame segmentation from scratch. Note the LTX Alpha-Gen IC-LoRA and Qwen-Image-2.1 RGBA as non-default options.
- **Added for D26 (anime):**
  - **Checkpoint A, item 4:** keep Qwen-Image-Edit-2511 as the editor, and add an optional **anime refine pass** (NoobAI-XL or Illustrious-XL, line-art ControlNet, low denoise, WD tags). Drop the "commercial-use-compatible licences" wording (superseded by D26). Still record every licence.
  - **New item between A and B: character sheet (L2).** `thunkin regenerate sheet <project> --edit e001` makes about 10 views and expressions from the approved keyframe. The user approves it, and it is stored as `edits/<id>/sheet/*.png` with the hashes in `edit.json`.
  - **Local tagging step:** WD tagger v3 (ONNX, CPU, Apache-2.0) on the original crop. Its tags go into `edit.json` and are templated into the caption. This is an optional dependency; the weights are downloaded on first use.
  - **Checkpoint B, item 6:** begin with the four-arm spike (§6): SCAIL-2 pose-driven and end-to-end, Wan2.2-Animate-14B, VACE. Pick the reference per shot from the sheet by orientation (local, CCIP or DINOv2).
  - **L3 (optional):** a separate remote job type, `train_lora`, with its own cap and a cache key equal to the sheet hash. The brief's "don't train any here" note should become: "train only if the benchmark's L2 gate fails (§6)".
  - **Item 10:** add CCIP (anime identity) next to DINOv2, and angle-split identity.

---

## 9. Sources

Licences and model cards (Hugging Face API `cardData.license` read 2026-12-14, plus licence files):
- Qwen-Image-Edit-2511: https://huggingface.co/Qwen/Qwen-Image-Edit-2511 · code licence https://github.com/QwenLM/Qwen-Image/blob/main/LICENSE
- Qwen-Image-Edit-2509 (keypoint and edge inputs): https://huggingface.co/Qwen/Qwen-Image-Edit-2509
- Qwen-Image-Edit-2511 Lightning (Apache-2.0): https://huggingface.co/lightx2v/Qwen-Image-Edit-2511-Lightning
- Qwen-Image-Layered (Apache-2.0): https://huggingface.co/Qwen/Qwen-Image-Layered
- Qwen-Image-2.1 and the Qwen Research Licence (non-commercial): https://huggingface.co/Qwen/Qwen-Image-2.1 · https://huggingface.co/Qwen/Qwen-Image-2.1/blob/main/LICENSE
- FireRed-Image-Edit-1.1: https://huggingface.co/FireRedTeam/FireRed-Image-Edit-1.1 · https://github.com/FireRedTeam/FireRed-Image-Edit (Apache-2.0; GEdit 7.943 vs 7.877)
- FLUX.3 image klein (FLUX Kommunity licence, <$5M): https://huggingface.co/black-forest-labs/flux-3-image-klein · https://venturebeat.com/technology/black-forest-labs-opens-flux-3-image-klein-weights-with-free-commercial-use-limited-to-smaller-businesses
- FLUX.2 klein 4B (Apache-2.0): https://huggingface.co/black-forest-labs/FLUX.2-klein-4B · FLUX.2 klein 9B / FLUX.2 dev / FLUX.1 Kontext dev (non-commercial): https://huggingface.co/black-forest-labs/FLUX.2-klein-9B · https://huggingface.co/black-forest-labs/FLUX.2-dev · https://huggingface.co/black-forest-labs/FLUX.1-Kontext-dev
- HiDream-O1-Image (MIT): https://huggingface.co/HiDream-ai/HiDream-O1-Image
- Step1X-Edit, OmniGen2, BAGEL, LongCat-Image-Edit, HiDream-E1.1 (Apache-2.0 or MIT per HF card): https://huggingface.co/stepfun-ai/Step1X-Edit · https://huggingface.co/OmniGen2/OmniGen2 · https://huggingface.co/ByteDance-Seed/BAGEL-7B-MoT · https://huggingface.co/meituan-longcat/LongCat-Image-Edit · https://huggingface.co/HiDream-ai/HiDream-E1-1
- Illustrious-XL v2.0 (CreativeML OpenRAIL-M), Animagine XL 4.0 (OpenRAIL++), NoobAI-XL 1.1 (FAIPL-1.0-SD): https://huggingface.co/OnomaAIResearch/Illustrious-XL-v2.0 · https://huggingface.co/cagliostrolab/animagine-xl-4.0 · https://huggingface.co/Laxhar/noobai-XL-1.1
- Wan2.2-Animate-14B: https://huggingface.co/Wan-AI/Wan2.2-Animate-14B · https://github.com/Wan-Video/Wan2.2 (Apache-2.0) · paper https://arxiv.org/abs/2509.14055 (77-frame segments, 1/5-frame temporal guidance, limitations) · bundled detector `process_checkpoint/det/yolov10m.onnx` · YOLOv10 AGPL-3.0: https://github.com/THU-MIG/yolov10/blob/main/LICENSE · ViTPose Apache-2.0: https://github.com/ViTAE-Transformer/ViTPose/blob/main/LICENSE
- Wan-Animate-2: https://huggingface.co/Wan-AI/Wan2.2-Animate-2-14B · https://huggingface.co/Wan-AI/Wan2.2-Animate-2-14B-Distilled-Diffusers · https://github.com/Wan-Video/Wan-Animate-2 · https://arxiv.org/abs/2608.06009 · https://humanaigc.github.io/wan-animate-2
- Wan2.2 single-GPU timing (T2V-A14B: 480p 5.4 min on H100 / 13.1 min on A100, 41.3 GB peak), as summarised by RunPod from the official table: https://www.runpod.io/articles/guides/comfyui-wan-2-2 (the official table is an image in the Wan2.2 README)
- Wan2.2 Lightning (Apache-2.0; 4-step timings): https://huggingface.co/lightx2v/Wan2.2-Lightning
- VACE: https://github.com/ali-vilab/VACE (Apache-2.0; 81×720×1280 for 14B) · https://huggingface.co/Wan-AI/Wan2.1-VACE-14B · Wan2.2-VACE-Fun-A14B and Fun-Control (Apache-2.0; 64 GB; 81 frames at 16 fps): https://huggingface.co/alibaba-pai/Wan2.2-VACE-Fun-A14B · https://huggingface.co/alibaba-pai/Wan2.2-Fun-A14B-Control · https://github.com/aigc-apps/VideoX-Fun
- Index-AniSora (Apache-2.0; V3 features; 81 frames at 16 fps): https://huggingface.co/IndexTeam/Index-anisora · https://github.com/bilibili/Index-anisora · https://github.com/bilibili/Index-anisora/blob/main/anisoraV3/README.md
- ToonComposer (MIT; ~57 GB for 61 frames at 480p): https://huggingface.co/TencentARC/ToonComposer · https://github.com/TencentARC/ToonComposer · https://arxiv.org/abs/2508.10881
- LTX-2.x Community Licence (<$10M revenue): https://github.com/Lightricks/LTX-2/blob/main/LICENSE-2_x · https://huggingface.co/Lightricks/LTX-2.5 · https://huggingface.co/Lightricks/LTX-2.3 · Colorization and Alpha-Gen IC-LoRAs: https://huggingface.co/Lightricks/LTX-2.5-22b-IC-LoRA-Colorization · https://huggingface.co/Lightricks/LTX-2.5-22b-IC-LoRA-Alpha-Gen · pose/depth/canny IC-LoRA (LTX-2 19B): https://huggingface.co/Lightricks/LTX-2-19b-IC-LoRA-Canny-Control
- JoyAI-Video-Edit (Apache-2.0; VRAM figures from DEPLOYMENT.md): https://huggingface.co/jdopensource/JoyAI-Video-Edit · https://github.com/jd-opensource/JoyAI-Video-Edit/blob/main/DEPLOYMENT.md · https://arxiv.org/abs/2608.03974 · MiMo-VL (MIT): https://huggingface.co/XiaomiMiMo/MiMo-VL-7B-RL
- Loxi-Edit (Apache-2.0): https://huggingface.co/Soul-AILab/Loxi-Edit · https://arxiv.org/abs/2612.12697
- Kiwi-Edit (no licence tag): https://huggingface.co/linyq/kiwi-edit-5b-instruct-reference-diffusers
- LVCD (no licence file; SVD base): https://github.com/luckyhzt/LVCD · https://arxiv.org/abs/2409.12960 · SVD licence: https://huggingface.co/stabilityai/stable-video-diffusion-img2vid-xt
- AniDoc (Apache badge, MIT weights, needs CoTracker2 + SVD; ~14 GB): https://github.com/yihao-meng/AniDoc · https://huggingface.co/Yhmeng1106/anidoc
- ToonCrafter (Apache-2.0 code; 16 frames at 512×320, ~24 GB): https://github.com/ToonCrafter/ToonCrafter
- MangaNinja (CC BY-NC 4.0 code): https://github.com/ali-vilab/MangaNinjia/blob/main/LICENSE · conflicting HF mirror: https://huggingface.co/Johanan0528/MangaNinjia
- BasicPBC, FRESCO, Rerender-A-Video (S-Lab non-commercial): https://github.com/ykdai/BasicPBC · https://github.com/SingleZombie/FRESCO · https://github.com/williamyang1991/Rerender_A_Video
- TokenFlow (MIT): https://github.com/omerbt/TokenFlow · ReEzSynth (MIT): https://github.com/FuouM/ReEzSynth
- HunyuanVideo 1.5 territory clause: https://github.com/Tencent-Hunyuan/HunyuanVideo-1.5/blob/main/LICENSE
- MiniMax-H3 licence (excludes EU, UK, KR, US): https://huggingface.co/MiniMaxAI/MiniMax-H3 · https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE
- InfiniteYou (CC BY-NC 4.0): https://huggingface.co/ByteDance/InfiniteYou
- sam2 (Apache-2.0): https://github.com/facebookresearch/sam2 · BiRefNet (MIT): https://huggingface.co/ZhengPeng7/BiRefNet · DINOv2 (Apache-2.0): https://huggingface.co/facebook/dinov2-base
- Modal prices: `thunkin/remote/modal_settings.py` (read 2026-12-14), DECISIONS D24.

### Sources added on 2026-12-16 (D26 anime update)

Hugging Face licence fields were read via the HF API (`cardData.license` / `license_name`) on 2026-12-16 unless noted otherwise.
- Anima (CircleStone NC + NVIDIA Open Model Licence; ≈ 2B, Cosmos-Predict2 base, Qwen3-0.6B encoder, Qwen-Image VAE, LoRA tips): https://huggingface.co/circlestone-labs/Anima · Anima-2.9B (CircleStone NC): https://huggingface.co/Gazingstars123/Anima-2.9B · LLLite Regional ControlNet (Apache-2.0): https://huggingface.co/Sen-sou/Anima-LLLite-Regional-Controlnet · VACE-Canny ControlNet (CircleStone NC): https://huggingface.co/khanghy1000/Anima-ControlNet-VACE-Canny · secondary (release dates, licence summary): https://ai.miraheze.org/wiki/Anima · https://aiofm.info/en/compare/illustrious-vs-noobai-xl
- NoobAI-XL 1.1 and V-pred 1.0 (FAIPL-1.0-SD): https://huggingface.co/Laxhar/noobai-XL-1.1 · https://huggingface.co/Laxhar/noobai-XL-Vpred-1.0 · FAIPL-1.0-SD text: https://freedevproject.org/faipl-1.0-sd/ · line-art ControlNet (FAIPL): https://huggingface.co/Eugeoter/noob-sdxl-controlnet-lineart_anime · inpainting ControlNet (Apache-2.0): https://huggingface.co/Wenaka/NoobAI_XL_Inpainting_ControlNet_Full · Acly inpainting (FAIPL): https://huggingface.co/Acly/NoobAI-Inpainting · Noob IP-Adapter (OpenRAIL-M): https://huggingface.co/kataragi/Noob_ipadapter · OpenPose ControlNet (no licence tag): https://huggingface.co/r3gm/controlnet-noobai-openpose-sdxl-fp16
- Illustrious-XL v2.0 (CreativeML OpenRAIL-M) and Illustrious-Lumina v0.03 (Apache-2.0): https://huggingface.co/OnomaAIResearch/Illustrious-XL-v2.0 · https://huggingface.co/OnomaAIResearch/Illustrious-Lumina-v0.03 · Illustrious OpenPose ControlNet (no licence tag): https://huggingface.co/deepsea001/controlnet-openpose-illustrious-xl · secondary on "Illustrious Z": https://kenerateai.com/blogs/what-is-illustrious-xl
- Animagine XL 4.0 (OpenRAIL++): https://huggingface.co/cagliostrolab/animagine-xl-4.0
- Neta Lumina and NetaYume Lumina (Apache-2.0): https://huggingface.co/neta-art/Neta-Lumina · https://huggingface.co/duongve/NetaYume-Lumina-Image-2.0
- Qwen-Image-Edit anime LoRAs: https://huggingface.co/prithivMLmods/Qwen-Image-Edit-2511-Anime (Apache-2.0) · https://huggingface.co/autoweeb/Qwen-Image-Edit-2509-Photo-to-Anime (MIT)
- Multiple-Angles LoRA (Apache-2.0): https://huggingface.co/fal/Qwen-Image-Edit-2511-Multiple-Angles-LoRA · https://huggingface.co/dx8152/Qwen-Edit-2509-Multiple-angles · ComfyUI template: https://docs.comfy.org/tutorials/image/qwen/qwen-image-edit-2511 · Character Turnaround Sheet LoRA (narrow-output note): https://civitai.com/models/2149265/character-turnaround-sheet-qwen-image-edit-25112509
- Qwen-Image-2.1 (up to 10 references, RGBA, masks; Qwen Research): https://huggingface.co/Qwen/Qwen-Image-2.1
- FLUX.2 [dev] (32B, multi-reference; FLUX NC): https://huggingface.co/black-forest-labs/FLUX.2-dev · FLUX.1 Kontext [dev] anime LoRA (Apache-2.0): https://huggingface.co/SakikoLab/Anime-Image-Purifier-Kontext-LoRA-v2 · https://huggingface.co/svjack/Kontext_Gray_Anime_Character_Colorize_lora
- Ideogram 4.6 dev (9.3B, 12 steps, NC with < US$1M commercial carve-out, multi-reference): https://huggingface.co/ideogram-ai/Ideogram-4.6-dev · https://ideogram.ai/models/4.6-dev/
- MiniMax-H3-Image (33.1B, up to 16 references, 66.7 GB encoder; territory clause in LICENSE lines 10 and 42): https://huggingface.co/MiniMaxAI/MiniMax-H3-Image · https://huggingface.co/MiniMaxAI/MiniMax-H3-Image/blob/main/LICENSE · MiniMax-H3 (video; excludes EU/UK/KR/US; no use of outputs to improve other models): https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE
- HY-OmniWeaving (1–4 references, text-image-video-to-video; Tencent HY Community, territory and Output clause §5(c)): https://huggingface.co/tencent/HY-OmniWeaving · https://huggingface.co/tencent/HY-OmniWeaving/blob/main/License.txt · same Output clause in HunyuanVideo-1.5: https://github.com/Tencent-Hunyuan/HunyuanVideo-1.5/blob/main/LICENSE · HunyuanVideo-1.5 size (8.3B, secondary): https://studio.aifilms.ai/blog/tencent-hunyuanvideo-1-5-lightweight-video-generation
- SCAIL-2 (end-to-end and pose-driven modes, replacement, zero-shot multi-reference "not optimized", prompt guidance, 512p/704p): https://huggingface.co/zai-org/SCAIL-2 (MIT) · https://github.com/zai-org/SCAIL-2 (Apache-2.0) · https://arxiv.org/abs/2606.10804 · ComfyUI: https://docs.comfy.org/tutorials/video/zai/scail2 · https://huggingface.co/Comfy-Org/SCAIL-2
- SCAIL v1 (anime and stylised training data, thin-limb anime results, reverse driving; Appendix): https://arxiv.org/html/2512.05905v1 · https://huggingface.co/zai-org/SCAIL-Preview (MIT) · https://github.com/zai-org/SCAIL (Apache-2.0)
- One-to-All Animation (cartoon dataset and metrics): https://arxiv.org/html/2511.22940v1 · https://github.com/ssj9596/One-to-All-Animation (Apache-2.0) · https://huggingface.co/MochunniaN1/One-to-All-14b (Apache-2.0)
- Wan-Animate-2 (single reference; caption required; cartoon characters; 4-GPU real-time Lite): https://huggingface.co/Wan-AI/Wan2.2-Animate-2-14B · https://arxiv.org/html/2608.06009 · ComfyUI package: https://huggingface.co/Comfy-Org/Wan-Animate-2 · https://docs.comfy.org/tutorials/video/wan/wan-animate-2
- Wan2.2-Animate fixed prompt (`animate_14B.prompt`): https://github.com/Wan-Video/Wan2.2/blob/main/wan/configs/wan_animate_14B.py · LoRA warning: https://github.com/Wan-Video/Wan2.2/blob/main/README.md · community proportion-mismatch workarounds: https://wanx-troopers.github.io/wan-animates.html
- Wan model list (no open Wan 2.5+ weights under Wan-AI on HF as of 2026-12-16): https://huggingface.co/Wan-AI · secondary claims of an open Wan 2.7 not confirmed: https://studiolist.co/guides/wan-2-7-multi-shot-character-consistency/
- VACE multi-reference (`--src_ref_images`): https://github.com/ali-vilab/VACE · community anime claim: https://neurocanvas-web.pages.dev/blog/consistent-character-posing-comfyui/
- Phantom (up to 4 references, Apache-2.0): https://github.com/Phantom-video/Phantom · MV-S2V: https://github.com/Szy-Young/MV-S2V · https://huggingface.co/youngsong305/MV-S2V · Kaleido: https://arxiv.org/pdf/2510.18573
- LTX-2.5 Ingredients IC-LoRA (one composite sheet, ≥ 121 frames, 3D/Pixar examples): https://huggingface.co/Lightricks/LTX-2.5-22b-IC-LoRA-Ingredients · Colorization IC-LoRA (greyscale to colour by text): https://huggingface.co/Lightricks/LTX-2.5-22b-IC-LoRA-Colorization
- Index-AniSora releases (V3.2 on Wan2.2, 8 steps; AnyMask 2025-10-31; 12 GB V3.1 build): https://github.com/bilibili/Index-anisora · benchmark: https://arxiv.org/html/2412.10255v5
- Wan flat-colour LoRA (Apache-2.0): https://huggingface.co/motimalu/wan-flat-color-v2 · anecdotal comment on line-art animation: https://redlib.ssps.io/r/StableDiffusion/comments/1jalber/anime_with_wan_i2v_comparison_of_prompt_formats
- BasicPBC (S-Lab License 1.0; reference keyframe colouring; `trappedball`): https://github.com/ykdai/BasicPBC
- Diffutoon-2 (no code): https://arxiv.org/abs/2611.30945 · AnimeAdapter (code "upon acceptance"): https://arxiv.org/abs/2605.20237 · CharacterGen: https://arxiv.org/abs/2402.17214 · RCM: https://arxiv.org/html/2601.05722
- LoRA training: Wan LoRA "~1–3 min per 100 steps": https://developer.civitai.com/orchestration/recipes/training-wan · ai-toolkit Wan2.2 14B example (2000 steps, "500–4000"): https://huggingface.co/spaces/sub314xxl/ai-toolkit/blob/main/config/examples/train_lora_wan22_14b_24gb.yaml · musubi-tuner VRAM guidance and dataset size: https://huggingface.co/datasets/John6666/forum1/blob/e2772d17729a88bbc2d7379c6220c46b85ef5a31/wan22_lora_training.md · fal Qwen-Image trainer ($0.002 per step): https://fal.ai/models/fal-ai/qwen-image-trainer/llms.txt
- Taggers: WD EVA02-Large v3 (Apache-2.0, 315M): https://huggingface.co/SmilingWolf/wd-eva02-large-tagger-v3 · WD SwinV2 v3 (Apache-2.0): https://huggingface.co/SmilingWolf/wd-swinv2-tagger-v3 · WD ViT v3 (Apache-2.0): https://huggingface.co/SmilingWolf/wd-vit-tagger-v3 · PixAI tagger v0.9 (Apache-2.0): https://huggingface.co/pixai-labs/pixai-tagger-v0.9 · Camie tagger v2 (GPL-3.0): https://huggingface.co/Camais03/camie-tagger-v2 · Qwen3-VL-2B/4B Instruct (Apache-2.0): https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct · https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct
- CCIP anime character similarity (weights OpenRAIL; `imgutils` MIT): https://huggingface.co/deepghs/ccip · https://github.com/deepghs/imgutils

### Cost arithmetic (estimates, not measurements)

The rate per container is (GPU + 8 cores × $0.0000131 + 64 GiB × $0.00000222) × 1.15. For the preview container, 4 cores and 32 GiB:

| GPU | 8 cores / 64 GiB | 4 cores / 32 GiB |
|---|---|---|
| H100 | $0.001655/s ($5.96/h) | $5.45/h |
| A100-80GB | $4.11/h | $3.60/h |
| L40S | $3.31/h | $2.80/h |
| H200 | $6.76/h | $6.25/h |

**Propagation, Wan2.2-Animate-14B on H100, 5 s shot (120 frames, ≈ 480p-class crop):**
- 2 segments × (20 steps × ~4 s per DiT pass + ~20 s encode/decode) ≈ 200 s.
- Cold start and weight load ≈ 120 s (assumed), plus 30 s idle.
- Total ≈ 350 s × $0.001655 ≈ **$0.58**.
- On twos (1 segment): ≈ 250 s ≈ $0.41.
- The same shot on A100-80GB: ≈ 630 s ≈ $0.72.
- The "~4 s per DiT pass" figure is derived from the official T2V-A14B single-GPU time (5.4 min for 40 steps × 2 CFG passes, 81 frames, 480p, H100). It is **unverified for Animate**.

**Preview, 4 candidates, Qwen-Image-Edit-2511 on H100:**
- 40 steps with CFG: ≈ 4 × 50 s + 150 s ≈ 350 s ≈ $0.53.
- With the Lightning LoRA: ≈ 175 s ≈ $0.26.
- Cold start dominates; keeping a container warm between preview iterations (U8) changes this. The minimum `scaledown_window` is unverified (WP-10).

**Added 2026-12-16 (D26), same rates:**
- **SCAIL-2, 5 s shot, H100.** No published timing. Assume Wan2.1-14B cost per DiT pass ≈ the A14B figure (≈ 4 s at 480p, 81 frames).
  - 20 steps × 2 (CFG) = 40 passes ≈ 160 s per segment; 2 segments plus ≈ 40 s encode/decode plus 150 s cold start and idle ≈ 510 s ≈ **$0.84**.
  - At 40 steps: ≈ 830 s ≈ $1.37.
  - On twos (1 segment, 20 steps): ≈ 350 s ≈ $0.58.
  - With a distillation LoRA (4–8 steps, no CFG; compatibility **unverified**): ≈ $0.35.
  - All **unverified**; 704p, which the README says is better for pose-driven mode, costs ≈ 2× more.
- **Character sheet (L2), 10 images, Qwen-Edit-2511 + Lightning + NoobAI refine, preview container ($5.45/h = $0.001514/s):** 10 × ≈ 6 s + 10 × ≈ 3 s + ≈ 180 s cold start (two models) ≈ 270 s ≈ **$0.41**. Without Lightning (≈ 50 s per image): ≈ 690 s ≈ $1.04.
- **L3 Wan2.1-14B LoRA, 500 steps at 512 px, H100 ($5.96/h):** 5–15 min of training (Civitai's 1–3 min per 100 steps), plus 3–5 min load and caching ≈ 8–20 min ≈ **$0.80–2.00**. At 1000 steps: ≈ $1.50–3.50.
- **L3 SDXL (NoobAI) LoRA, ≈ 1000 steps:** ≈ 6–15 min ≈ $0.60–1.50 (**unverified** estimate).
- **Per edit, first shot:** preview $0.26–0.53, plus sheet $0.41–1.04 (L2), plus propagation $0.58–0.84 ≈ **$1.25–2.41**; with L1 only ≈ $0.84–1.37. Each further shot ≈ $0.58–0.84.
