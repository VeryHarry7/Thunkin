# Thunkin — Work breakdown

Each work package (WP) is sized to be completed by one agent in one focused session and reviewed as one PR. Briefs are in `work-packages/`.

## Dependency graph

```
WP-00 scaffold
  ├── WP-01 fixtures ──────────────┐
  │     └── WP-12 eval harness     │
  ├── WP-02 shots                  │
  ├── WP-03 segmentation ◄─────────┤  (tests need fixtures)
  │     └── WP-04 clean plate      │
  │           └── WP-05 scale transform
  │                 └── WP-06 composite + render
  │                       └── WP-07 CLI + end-to-end            ══► M1
  │                             ├── WP-09 point tracking ◄── (fixtures)
  │                             │     └── WP-08 proportion warp ══► M2
  │                             ├── WP-10 cleanup pass + safety   ══► M3   (blocked until M1)
  │                             │     └── WP-11 redesign          ══► M4   (blocked until M3)
  │                             └── WP-13 web UI (stretch)
```

## Parallelism plan

| Wave | Packages that can run concurrently | Precondition |
|---|---|---|
| 1 | WP-00 | none |
| 2 | WP-01, WP-02, WP-03 (against contract, using hand-made masks until WP-01 lands) | WP-00 merged |
| 3 | WP-04, WP-12, WP-09 | WP-01 + WP-03 merged |
| 4 | WP-05, WP-06 (WP-06 can start against contract with WP-05's fixture outputs) | WP-04 merged |
| 5 | WP-07 | WP-05, WP-06 merged |
| 6 | WP-08, WP-13 | WP-07 merged (M1) |
| 7 | WP-10 | M1 signed off by lead; GPU machine available |
| 8 | WP-11 | M3 signed off |

Wave 2 is the big parallel opportunity: three agents at once. WP-03 is the riskiest package and should get the strongest agent.

## Package summary

| WP | Title | Phase | Est. effort | Risk | Needs GPU |
|---|---|---|---|---|---|
| 00 | Repo scaffold, package skeleton, I/O layer, schemas, CI | 0 | M | Low | No |
| 01 | Synthetic fixture generator (with ground truth) | 0 | M | Low | No |
| 02 | Shot detection | 1 | S | Low | No |
| 03 | Character segmentation + tracking (click prompts, shadow, occluders) | 1 | L | **High** | Optional |
| 03b | Real segmentation backend from one click; measured on fixtures (blocks M1) | 1 | M | **High** | Optional |
| 04 | Clean plate (multi-frame reconstruction + inpainting fallback) | 1 | L | Medium | Optional |
| 05 | Scale transform with anchor modes and temporal smoothing | 1 | M | Medium | No |
| 06 | Compositor, feathering, occluder re-layering, render + provenance | 1 | M | Low | No |
| 07 | CLI, end-to-end `run`, project re-run semantics, Phase 1 real-clip evaluation | 1 | M | Low | No |
| 08 | Proportion warp (mesh warp from control points, slider semantics) | 2 | L | Medium | No |
| 09 | Control-point tracking | 2 | M | Medium | Optional |
| 10 | Generative cleanup pass + safety filters | 3 | L | High | **Yes** |
| 11 | Redesign from approved keyframe | 4 | XL | **Very high** | **Yes** |
| 12 | Evaluation harness, metrics, report generation | 0 | M | Low | No |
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
