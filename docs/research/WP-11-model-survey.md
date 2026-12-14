# WP-11 model survey: prompted character regeneration for animation

Research only. No model was downloaded or run. Every licence, size and speed claim below is from the source linked in §9, read on 2026-12-14. Claims marked **unverified** are from secondary sources, extrapolated, or could not be confirmed. Costs are estimates from Modal's list prices in `thunkin/remote/modal_settings.py` (EU region, ×1.15), not measurements.

Scope: the two remote steps in WP-11. (A) **Preview**: edit one keyframe crop from a prompt. (B) **Propagation**: regenerate the character in every frame from the approved keyframe while following the original motion. The output is an RGBA character layer that the WP-06 compositor puts over the plate. Only crops, masks, the WP-09 skeleton, the reference and the prompt leave the machine (D22, D24).

---

## 1. Summary and ranked recommendation

### Primary pipeline

| Step | Model | Licence (code / weights) | GPU | Est. cost |
|---|---|---|---|---|
| Preview | **Qwen-Image-Edit-2511**, optionally with the Lightning 4/8-step LoRA. Inputs: the crop on a flat key colour plus a keypoint map drawn from the WP-09 skeleton (multi-image input). | Apache-2.0 / Apache-2.0 | H100 80 GB (bf16). L40S 48 GB only with FP8 or offload. | ≈ $0.30–0.60 per batch of 4 candidates, mostly cold start |
| Preview A/B | **FireRed-Image-Edit-1.1**, the same `QwenImageEditPlusPipeline` class, so it is a drop-in weight swap | Apache-2.0 / Apache-2.0 | same | same |
| Propagation | **Wan2.2-Animate-14B** in *animation* mode. Inputs: the approved keyframe (on the key colour) as the reference image; a pose video drawn from the WP-09 skeleton, filled in by ViTPose where needed; face crops taken from the original frames for expression. Clips run in 77-frame segments with 1–5 overlap frames, all in one job. | Apache-2.0 / Apache-2.0 | H100 80 GB | ≈ **$0.45–0.60 per 5 s shot** (≈ $0.35–0.45 if the shot is animated on twos and only unique drawings are generated); ≈ $0.90 per 10 s shot |
| Propagation A/B | **Wan-Animate-2 (Wan2.2-Animate-2-14B, Distilled)**. It reads the driving video directly, with no pose extraction: the driving video is the original character crop on the key colour. 10 steps, no CFG. | Apache-2.0 / Apache-2.0 | H100 or H200 (single-GPU setup **unverified**) | ≈ $0.25–0.40 per 5 s shot (**unverified**, extrapolated) |
| Matte | The model generates on a flat key colour. We chroma-key that, then refine the edge with sam2 (already in Thunkin), and add BiRefNet if edges are poor. | Apache-2.0 / MIT | same container | ≈ 0 |

**Main risk: cartoon motion conditioning.** Wan-Animate is trained on human video and is driven by a 2D body skeleton plus face crops. On off-model cartoon proportions, squash-and-stretch and smears, the skeleton may be wrong or missing. The WP-09 skeleton has no elbows and no face points. The failure would be limbs that do not move in step, and mouth shapes that are lost in dialogue. Wan-Animate-2 removes the skeleton but adds the opposite risk: it may copy the *original* silhouette from the driving video and so cancel out build or age changes. Neither model has published anime or flat-colour results (§3.2). This is why checkpoint B starts with an A/B between the two (§6).

Secondary risks:
- **Timing on twos and threes.** Video models produce smooth motion at 16–30 fps. If they interpolate over held drawings, the result stops looking like the source animation.
- **Line wobble and colour drift** in flat regions, because the VAE does not preserve exact palettes.

### Fallback pipeline

Same preview. Propagation uses **Wan2.1-VACE-14B** or **Wan2.2-VACE-Fun-A14B** (Apache-2.0, VideoX-Fun / ComfyUI). Inputs:
- the approved keyframe as the reference image, and also as a *known frame* at its own index (VACE temporal mask);
- a control video combining the pose skeleton with a dilated original mask (layout) or soft line art (scribble), with control strength set per edit type.

GPU: H100 (≈ 64 GB of weights for the A14B MoE pair, so A100-80GB or H100). Cost ≈ $0.60–0.90 per 5 s shot at 81-frame chunks (estimate).
- Advantage: more explicit control (mask, scribble, keyframe pinning) and a mature toolchain.
- Main risk: weaker identity and face fidelity than Animate (no face adapter), and more identity drift across chunks.

Cheap fallback for recolour-only edits ("red coat", where the silhouette does not change): per-keyframe Qwen-Image-Edit plus **EbSynth-style keyframe propagation** (ReEzSynth, MIT). Near-zero GPU cost, but it fails on any change of shape.

### Watch list (benchmark if the primary fails)

These are newer and less proven, but match our flow closely:
- **JoyAI-Video-Edit 1.1** (Apache-2.0, 16B, Aug–Nov 2026). Instruction and reference-image video editing that propagates an edited keyframe; it explicitly does reference-guided character replacement. About 28 GB peak at 480p.
- **Loxi-Edit** (Apache-2.0, Wan2.1-1.3B based, Dec 2026 preview). Reference-guided character replacement that names anime characters explicitly.
- **LTX-2.3 / 2.5** (LTX-2 community licence: free under $10M annual revenue). Keyframe conditioning plus pose, depth or canny IC-LoRAs, and an Alpha-Gen IC-LoRA that outputs mattes. Faster than Wan, but its licence is less permissive.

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
| Prompt text | yes | all; Wan-Animate-2 also needs an appearance caption (see §7, Q5) |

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
| *Evaluated, not shippable:* **Qwen-Image-2.1** (Sep 2026) | 7B unified generation and editing, **native RGBA**, masks, up to 10 references: on paper the best fit for our layer output | — | **Qwen Research Licence: non-commercial only** | 7B | diffusers |
| *Evaluated, not shippable:* **FLUX.1 Kontext [dev]**, **FLUX.2 [dev]**, **FLUX.2 klein 9B** | Strong instruction editors | — | FLUX non-commercial licence | 12–32B | mature |

Line art and flat colour: none of the open instruction editors publishes line-weight or palette fidelity. The usual failure modes of DiT editors on cel art are anti-aliased or "painted" shading creeping into flat fills, line thickness changing, and slight hue drift. Our own measurements in §6 must decide this. Mitigations to test:
1. Ask for "keep flat cel shading and the same outline weight" in the prompt.
2. Pass the original line art as a second image.
3. Re-flatten after generation (palette quantisation to the reference palette): a local, deterministic step.

### 3.2 Propagation to the whole shot

| Candidate | What it does / inputs | Animation fit (evidence) | Code / weights licence | VRAM, speed (5 s shot ≈ 120 frames at ≈ 512×768 crop) | Clip length / chunking | Maturity | Known failure modes |
|---|---|---|---|---|---|---|---|
| **Wan2.2-Animate-14B** (Sep 2025) | Reference image + per-frame pose video (ViTPose whole-body) + face crops (Face Adapter). Modes: *animation* (reference moved by the driving motion) and *replacement* (into the original scene with SAM2 mask + Relighting LoRA). | The paper claims skeletons "generalise better to non-humanoid characters" than SMPL and lists cross-style transfer, but shows **no anime or flat-colour results**. Community anime results not found (**unverified**). | Apache-2.0 (Wan2.2) / Apache-2.0. **Preprocessor trap:** its bundled person detector is YOLOv10m (THU-MIG/yolov10, **AGPL-3.0**). Replace it with our own mask bbox. ViTPose code is Apache-2.0. | Single-GPU with `--offload_model`. No official Animate timing. Extrapolated from the official Wan2.2-A14B single-GPU table (40 steps + CFG, 480p, 81 frames: 5.4 min on H100, 13.1 min on A100, 41 GB peak): ≈ 4 s per DiT pass. Animate default 20 steps, no CFG ≈ 1.5–2 min per 77-frame segment on H100 (**unverified**). | 77 frames per segment; next segment conditioned on the last 1 or 5 frames of the previous one (paper §3) | Official code; ComfyUI native (Mix/Move workflows); diffusers pipeline; Kijai wrapper | Body-shape mismatch "may cause deformation" (paper limitation); 2D-skeleton ambiguity; missing keypoints. The README says LoRAs trained on Wan2.2 are not recommended for Animate, so distillation LoRAs are a risk. |
| **Wan-Animate-2 (Wan2.2-Animate-2-14B, Base and Distilled)** (Aug 2026) | Reference image + **raw driving video** (no pose extractor) + text; viewpoint control. A Lite real-time variant is described but its weights are not listed. | Demo reference is an illustrated cat character; no anime evaluation. No replacement mode documented (character animation only). | Apache-2.0 / Apache-2.0 | Repo defaults are tuned for 8×A800 at 720p; 480p tested on 2×A800. **Single-GPU feasibility unverified.** The Distilled model runs 10 steps without CFG (≈ 4–8× fewer DiT passes than Animate v1 with CFG). | not documented (**unverified**) | diffusers `WanAnimate2Pipeline` (PR #14412). The HF card says ComfyUI is done; the GitHub README still lists ComfyUI as to-do. Contradictory. | Possible shape and appearance leakage from the driving video (our hypothesis, untested); needs an LLM-written caption in its own format |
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

---

## 4. Comparison table (short form)

| Candidate | Stage | Code licence | Weights licence | Shippable later? | VRAM | Speed (est.) | Animation fit | Conditioning we can supply |
|---|---|---|---|---|---|---|---|---|
| Qwen-Image-Edit-2511 | preview | Apache-2.0 | Apache-2.0 | yes | ~57 GB bf16 / ~30 GB fp8 | s–tens of s per image | unproven, LoRAs exist | crop, keypoint map, line art (as images) |
| FireRed-Image-Edit-1.1 | preview | Apache-2.0 | Apache-2.0 | yes | ~30 GB (vendor) | ~4.5 s (vendor) | unproven | same |
| FLUX.3 image klein | preview | — (gated) | FLUX Kommunity (<$5M) | conditional | ≥8 GB | ~7 s on RTX 5090 | unproven | crop, multi-ref, boxes |
| FLUX.2 klein 4B | preview | Apache-2.0 | Apache-2.0 | yes | small | fast | unproven | crop, refs |
| HiDream-O1-Image | preview | MIT | MIT | yes | 8B | unverified | unproven | crop, skeleton, layout |
| Anime SDXL + ControlNet | preview (inpaint) | various | OpenRAIL / FAIPL | check per model | ~12 GB | fast | strong | line art, pose, mask |
| Qwen-Image-2.1 | preview | — | Qwen Research (NC) | **no** | 7B | — | unproven | crop, masks, RGBA |
| Wan2.2-Animate-14B | propagation | Apache-2.0 | Apache-2.0 (detector AGPL: replace) | yes | ~41 GB+ | ~1.5–2 min / 77 fr on H100 | unproven, human-trained | ref, skeleton, face crops |
| Wan-Animate-2 14B | propagation | Apache-2.0 | Apache-2.0 | yes | unverified on 1 GPU | 10-step distilled | unproven | ref, original crop video |
| Wan VACE 14B / VACE-Fun A14B | propagation | Apache-2.0 | Apache-2.0 | yes | ~41–64 GB | ~1.5–3 min / 81 fr | general | ref, pinned keyframe, pose, mask, scribble, gray |
| AniSora V3.x | propagation (base) | Apache-2.0 | Apache-2.0 | yes | 14B | fast (8 steps) | **strong (anime-trained)** | keyframes only (released) |
| ToonComposer | propagation (hybrid) | MIT | MIT | yes | ~57 GB | unverified | cartoon-specific | colour keyframe, sketches |
| LTX-2.3/2.5 + IC-LoRA | propagation | Apache-2.0 / LTX-2 CL | LTX-2.x CL (<$10M) | conditional | 22B, quantisable | fast | general | keyframe, pose/depth/canny, alpha |
| JoyAI-Video-Edit 1.1 | propagation | Apache-2.0 | Apache-2.0 | yes | ~28 GB at 480p | real-time class | unknown | crop video, ref, prompt |
| Loxi-Edit | propagation | Apache-2.0 | Apache-2.0 | yes | 1.3B | real-time (4 GPUs) | claimed | crop video, ref |
| EbSynth (ReEzSynth) | propagation (recolour) | MIT | — | yes | small | fast | good for recolour only | keyframe, original crops |

---

## 5. Excluded (with reasons)

| Model | Reason |
|---|---|
| **HunyuanVideo 1.5** and other Tencent Hunyuan-licensed models (HunyuanCustom, HunyuanImage 3) | Licence "does not apply in the European Union, United Kingdom and South Korea". Our compute is pinned to the EU (D24). |
| **MiniMax-H3**, **MiniMax-H3-Image**, H3 Fun ControlNet | Licence excludes the EU, UK, South Korea **and USA**; also needs a Qwen3-VL-32B encoder plus a hosted "Context-IR" step |
| **Qwen-Image-2.1** (and its Fun ControlNet) | Qwen Research Licence, non-commercial: evaluated, not shippable |
| **FLUX.1 Kontext [dev], FLUX.2 [dev], FLUX.2 klein 9B** | FLUX non-commercial licence: evaluated, not shippable |
| **MangaNinja** | Code CC BY-NC 4.0 (an HF mirror says Apache-2.0: conflicting, so treated as NC) |
| **BasicPBC** (paint-bucket colorisation), **FRESCO**, **Rerender-A-Video** | S-Lab licence, non-commercial |
| **AniDoc** | Depends on CoTracker2 (CC BY-NC) and SVD; 14-frame windows |
| **InfiniteYou** | CC BY-NC 4.0 (and photoreal faces) |
| **LVCD** | No code licence; SVD base; needs new-design line art |
| **ToonCrafter** | 16 frames at 512×320, weights licence unclear, superseded |
| **Animate Anyone family, StableAnimator, MimicMotion, Champ** | Trained for realistic humans and superseded by Wan-Animate (licences not checked in depth) |
| **Kiwi-Edit** | Weights carry no licence tag on HF (**unverified**); revisit if clarified |
| **CoTracker / CoTracker3** for any preprocessing | CC BY-NC (already excluded in D15) |
| **YOLOv10** (Wan-Animate's bundled detector) | AGPL-3.0: replace with our own mask bbox |

---

## 6. Benchmark plan for WP-11's first checkpoint

Goal: choose between Qwen-Edit-2511 and FireRed-1.1 for the preview, and between Wan2.2-Animate-14B, Wan-Animate-2 and VACE for propagation, before building checkpoint B in full. This is a spike: a throw-away Modal task per candidate behind the existing `RemoteJob` interface, H100, one job per shot.

### Clips

| ID | Clip | Why |
|---|---|---|
| S1 | F10 (walk, control points) upscaled ×3 (figure crop ≈ 300–500 px) | exact motion ground truth; no face, so motion only |
| S2 | F03 (occlusion) | partial visibility, re-emergence |
| R1 | Lead's real clip: **dialogue close-up**, 2D cel, 3–5 s | faces, mouth shapes, held drawings |
| R2 | Lead's real clip: **full-body walk or run**, 2D cel, 5–10 s | limb motion, on twos/threes, smears |
| R3 | Lead's real clip: **stylised 3D CG**, 3–5 s | shading, perspective |
| R4 (optional) | Fast action with squash-and-stretch | worst case for skeletons |

Real clips stay local and are listed only by SHA256, as EVALUATION §5 requires.

### Edits

1. "age this character by 30 years" (identity plus face; the acceptance edit)
2. "make this character more muscular" (silhouette change; the acceptance edit)
3. "change her/his outfit to a red coat" (recolour plus a partial shape change; tests line and colour fidelity)
4. "replace him/her with a small robot" (species and silhouette change; stress test; motion is judged by trajectory only)

Matrix: 4 edits × (S1 + R1 + R2 + R3) × 3 propagation candidates = 48 runs. At ≈ $0.5 each that is ≈ $25, plus previews ≈ $5. Seeds are fixed and every run is cached by WP-10 hashes.

### Automatic measures (per run)

- **Motion fidelity**:
  - Re-track the WP-09 skeleton on the output layer, seeded from the original seeds. Report px error per joint, normalised by character height. For edits 1–3 only.
  - Centroid and bbox trajectory error and the correlation of per-frame motion with the original (all edits).
  - Silhouette IoU with the original mask for edit 3 (should stay high), and a "foot contact" check where visible.
- **Temporal stability**: mean frame-to-frame change inside the character region, divided by the same value for the original (≈ 1.0 is ideal; > 1.3 means added flicker). Also *flat-region flicker*: per-colour-region mean ΔE frame to frame.
- **Timing**: fraction of the source's held frames (on twos and threes) that are also held in the output (after dedupe and re-hold, should be 1.0); report it before that step too.
- **Identity consistency**: DINOv2 (Apache-2.0) cosine similarity of each frame's crop to the approved reference. Report the median, the 5th percentile, and the slope over time (drift).
- **Line and colour fidelity**:
  - Palette ΔE: k-means palette of the output against the reference palette.
  - Count of distinct colours in flat regions (posterisation loss).
  - Line-width histogram of extracted outlines against the reference.
  - Boundary F of the keyed matte against the original mask (edit 3).
- **Untouched outside** `untouched_identity` = 1.0 (compositor invariant).
- **Cost and time**: queue, cold start, run, $ per 5 s, from `logs/remote.json`.

### Human rating

The lead watches each output at full speed, side by side with the source, blind to which model made it, in random order. Rate 1–5 on:
- (a) did the requested change happen;
- (b) same character across the shot;
- (c) moves like the original (timing, acting, lip sync);
- (d) flicker, line wobble and colour stability;
- (e) the overall EVALUATION §5 score.

Also give one binary "would I keep this".

### Stop/go

- **Go** with a propagation candidate if, on R1–R3 for edits 1 and 2:
  - median (c) ≥ 4 and median (b) ≥ 3 and median (a) ≥ 3 and median (d) ≥ 3;
  - on S1, normalised joint error ≤ 5% of character height (≈ 2× WP-09's own error);
  - ≤ $1.00 per 5 s shot and ≤ 15 min wall time.
- **Pick** the candidate with the higher (c) score, then (b), then cost.
- **Conditional go** if only edit 3 passes: ship recolour and outfit first, using the EbSynth or VACE strong-control path, and keep working on build and age.
- **Stop and escalate** if no candidate reaches median (c) ≥ 3 on R1–R3. Next steps would then be: a per-style LoRA on Wan-Animate or AniSora (training is out of WP-11 scope), the watch-list models (JoyAI, Loxi-Edit, LTX-2.5), or restricting the product to edits that keep the silhouette.
- **Preview go**: at least one of the 4 candidates is rated "usable" for ≥ 3 of the 4 edits on R1–R3, with line and colour metrics no worse than the reference re-encoded through the model's VAE.

---

## 7. Open questions for the project lead

1. **Future licence bar.** Apache and MIT cover the whole primary and fallback pipeline. Are revenue-capped licences acceptable as options: LTX-2.x (<$10M), FLUX Kommunity (<$5M), SVD Community (<$1M)? Or should they be treated as "evaluated, not shippable"?
2. **Where you are based.** Tencent Hunyuan and MiniMax licences exclude the EU and UK. This survey assumes they are excluded, because compute is in the EU anyway.
3. **GPU tier and job cap.** H100 is cheaper *per shot* than A100 for 14B video models (≈ 2.4× faster at ≈ 1.45× the price). Is H100 in the `eu` region acceptable? (Availability in the EU is **unverified**.) A 10 s shot on the base Animate model may reach ≈ $1–1.5 with retries. Is the $2 default cap kept?
4. **Elbows and face points.** Should the WP-09 seed UX ask for elbows? Alternatively, we could run ViTPose locally or remotely on the original crops and merge it with WP-09.
5. **Captioning.** Wan-Animate-2 expects an LLM-written appearance caption. Is a small local VLM acceptable (an extra download), or do we template the caption from the prompt? No hosted LLM, per D24.
6. **Edits that change shape and occluders.** A larger character may now overlap occluders differently. Is re-layering with the old occluder masks acceptable for v1?
7. **Real clips.** Can you supply R1–R3 (dialogue close-up, full-body walk, 3D CG) for the spike?

## 8. Suggested changes to the WP-11 brief

- **Checkpoint A, item 4:** name Qwen-Image-Edit-2511 and FireRed-1.1 as the A/B. Generate on a flat key colour chosen locally. Pass the WP-09 keypoint map and the original crop as extra images. Add a local palette re-flatten step.
- **Add a "timing" step to checkpoint B:** detect held drawings (on twos and threes) in the source, generate only unique drawings, and re-hold them. This keeps the animation's timing and roughly halves the cost. Wan models are trained at 16 fps, so frame-rate handling must be explicit.
- **Checkpoint B, item 6:** begin with a 3-way A/B spike (§6) before building `RegenerateTransform`. Choose the conditioning strength per edit type (§2).
- **Chunking vs. WP-10 caching:** Animate and VACE condition each chunk on the *output* of the previous one. Run all chunks of a shot sequentially in one job, or make each chunk's hash include the previous chunk's output hash. WP-10's "each chunk its own hash" works only with the second option.
- **Licence gate for preprocessors:** the brief should require checking the licences of *bundled* preprocessing models (YOLOv10 is AGPL; CoTracker is NC), not only the main model.
- **Per-task GPU and image:** `modal_settings.GPU` is global (L4). WP-11 needs a per-task GPU (H100) and weights in a Modal Volume. Measure cold start: 14B weights are ≈ 30–65 GB, so cold start may well exceed the 60 s assumption.
- **Item 10, motion fidelity:** state that the joint-error metric applies only when the skeleton topology is kept (not for "robot"). Use trajectory and centroid measures otherwise. Identity embedder: DINOv2 (Apache-2.0).
- **Item 7, matte:** prefer key colour plus sam2 over per-frame segmentation from scratch. Note the LTX Alpha-Gen IC-LoRA and Qwen-Image-2.1 RGBA as non-default options.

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
