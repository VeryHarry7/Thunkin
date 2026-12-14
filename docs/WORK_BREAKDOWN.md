# Thunkin — Work breakdown

Each work package (WP) is sized to be completed by one agent in one focused session and reviewed as one PR. Briefs are in `work-packages/`.

## Dependency graph

Revised 2026-12-13 for the prompted-regeneration goal (DECISIONS D20–D22). Status in brackets.

```
WP-00 scaffold [merged]
  ├── WP-01 fixtures [merged] ── WP-12 eval harness [merged] ── WP-12b [merged], WP-12c [merged]
  ├── WP-02 shots [merged]
  ├── WP-03 segmentation [merged] ── WP-03b one-click sam2 [merged] ── WP-03c shadow + corrections [in progress]
  │     └── WP-04 clean plate [merged]
  │           └── WP-05 scale [merged] ── WP-05b ground anchor [in progress]
  │                 └── WP-06 composite + render [merged]
  │                       └── WP-07 CLI + end-to-end [merged]          ══► M1 (needs the lead's real-clip rating)
  ├── WP-09 point tracking [merged] ─────────────┐ (skeleton = motion conditioning)
  ├── WP-10 remote GPU execution layer ──────────┤ (may start now; infrastructure only)  ══► M2
  │                                              └── WP-11 prompted regeneration          ══► M3 (needs M1 + M2)
  ├── WP-13 web UI (stretch, after M3)
  └── WP-15 full safety layer (deferred; required before sharing or deployment)

Dropped: WP-08 proportion warp (D20). Deferred: generative cleanup pass (was part of WP-10); revisit after M3 if line weight or seams need it.
```

## Parallelism plan (from here)

| Wave | Packages | Precondition |
|---|---|---|
| done | WP-03b, WP-12c (merged 2026-12-13) | — |
| now | WP-03c, WP-05b (M1 quality: sam2 shadows and corrective clicks; `ground` anchor, O9) | none |
| on hold | WP-10 (lead's call, 2026-12-13: finish Phase 1 stages first; provider not yet chosen) | lead resumes it |
| next | WP-10 real-provider adapter | lead picks a provider (DECISIONS O12) and adds its key via the environment's credential store |
| then | WP-11 | M1 signed off (real clips, sam2) and M2 |
| later | WP-13, WP-15 | M3 |

## Package summary

| WP | Title | Phase | Est. effort | Risk | Needs GPU |
|---|---|---|---|---|---|
| 00 | Repo scaffold, package skeleton, I/O layer, schemas, CI | 0 | M | Low | No |
| 01 | Synthetic fixture generator (with ground truth) | 0 | M | Low | No |
| 02 | Shot detection | 1 | S | Low | No |
| 03 | Character segmentation + tracking (click prompts, shadow, occluders) | 1 | L | **High** | Optional |
| 03b | Real segmentation backend from one click; measured on fixtures (blocks M1) | 1 | M | **High** | Optional |
| 03c | Shadow selection for `sam2`, shadow metric, corrective clicks after one-click start | 1 | M | Medium | Optional |
| 04 | Clean plate (multi-frame reconstruction + inpainting fallback) | 1 | L | Medium | Optional |
| 05 | Scale transform with anchor modes and temporal smoothing | 1 | M | Medium | No |
| 05b | `ground` anchor for travelling, jumping and cut-off characters (closes O9) | 1 | S–M | Low | No |
| 06 | Compositor, feathering, occluder re-layering, render + provenance | 1 | M | Low | No |
| 07 | CLI, end-to-end `run`, project re-run semantics, Phase 1 real-clip evaluation | 1 | M | Low | No |
| 08 | ~~Proportion warp~~ — dropped (D20) | — | — | — | — |
| 09 | Control-point tracking | 2 | M | Medium | Optional |
| 10 | Remote GPU execution layer (provider-agnostic jobs, caching, cost cap, fake provider) | 3 | M | Medium | Remote only |
| 11 | Prompted character regeneration (preview frame → approve → whole shot) | 3 | XL | **Very high** | Remote |
| 12 | Evaluation harness, metrics, report generation | 0 | M | Low | No |
| 15 | Full safety layer (prompt filter, output classifier, refusal UX) — deferred, required before sharing | — | M | Medium | Remote |
| 13 | Local web UI (stretch) | 2+ | L | Low | No |

Effort: S ≈ half a session, M ≈ one session, L ≈ one long session or two, XL ≈ several sessions with checkpoints.

## Definition of done (every package)

1. All items in the brief's "Deliverables" exist.
2. `make test` passes on CPU within the time budget; the package's integration test asserts its `EVALUATION.md` targets.
3. Contract tests pass for every backend added.
4. Subpackage `README.md` written, including "Known limitations".
5. `ARCHITECTURE.md` updated if any contract changed, with the change called out in the handoff.
6. Handoff report filed per `HANDOFF_TEMPLATE.md` as the PR description.
7. No copyrighted media, no model identifiers, no secrets in the diff.

## Milestone sign-off

The lead signs off a milestone by running the end-to-end command on the real-clip set (kept locally, never committed) and recording the ratings in `docs/evaluation-log.md` (created by WP-12). Packages blocked on a milestone do not start until that entry exists.
