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

Revised 2026-12-13: the end goal is prompt-driven character regeneration (PRD §2, DECISIONS D20–D22).

| Phase | Outcome | Where it runs |
|---|---|---|
| 0 | Repo scaffold, synthetic fixture clips, evaluation harness | CPU (done) |
| 1 | Select a character, lift it cleanly, change its size, composite back, end to end via CLI | CPU (built; M1 needs real-clip sign-off with sam2) |
| 2 | Remote GPU execution layer: provider-agnostic jobs, caching, cost cap | Cloud GPU for jobs, CPU for everything else |
| 3 | Prompted regeneration: "age by 30 years" / "more muscular" → approve a preview frame → whole shot regenerated | Cloud GPU |

Proportion sliders were dropped. The full safety layer is deferred until before the tool is shared (WP-15); a minimal prompt guard ships with Phase 3.
