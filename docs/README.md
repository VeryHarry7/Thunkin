# Thunkin planning documents

Thunkin is a tool that lets a user change a character in an existing animated video: make them bigger or smaller, change their proportions, and (later) redesign their body. These documents are the output of the planning phase and are the source of truth for the agents that build the system.

## Reading order

Every worker reads these, in this order, before starting a work package:

1. `PRD.md` — what we are building, for whom, and what "done" means at the product level.
2. `ARCHITECTURE.md` — the pipeline, module boundaries, data contracts and interfaces. **Contracts in this file are binding.** Change them only by updating the document in the same PR and calling the change out in the handoff report.
3. `CONVENTIONS.md` — repo layout, tooling, testing, branching and the rules every worker follows.
4. `WORK_BREAKDOWN.md` — the work packages, their dependencies, and the order they can be built in.
5. `EVALUATION.md` — how quality is measured, the fixture clips, and the metrics each stage is held to.
6. `DECISIONS.md` — decisions already made (with reasons) and open questions. Do not re-litigate a closed decision inside a work package; raise it in the handoff report instead.
7. `work-packages/WP-XX-*.md` — the brief for your assigned package. Read only yours plus the packages you depend on.
8. `HANDOFF_TEMPLATE.md` — the report every worker files when a package is complete or blocked.

## One-paragraph summary of the plan

The video is split into shots. In each shot the user clicks the character once; a video segmentation model tracks the character's mask (and shadow) through the shot. The character is lifted off as an RGBA layer, the hole it leaves is filled to make a clean background plate, the layer is transformed (scaled around the ground contact point, or warped with proportion sliders driven by tracked control points), and the result is composited back under any foreground objects. An optional low-strength generative cleanup pass fixes seams and line weight. Full body redesign (regenerating the character from an approved reference keyframe) is the last phase and is built on the same pipeline.

## Phases

| Phase | Outcome | Generative models needed? |
|---|---|---|
| 0 | Repo scaffold, synthetic fixture clips, evaluation harness | No |
| 1 | Uniform size change on single-shot clips, end to end, via CLI | No (segmentation + inpainting only) |
| 2 | Proportion sliders (leg length, head size, shoulder width, ...) via point tracking + mesh warp | No |
| 3 | Generative cleanup pass over the edited region | Yes |
| 4 | Full body redesign from an approved reference keyframe | Yes, heavy |

Phases 0–2 ship a usable product with no generative video model and can be developed and tested on CPU. Phases 3–4 require a GPU.
