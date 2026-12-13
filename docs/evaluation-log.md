# Evaluation log (real-clip qualitative gate)

The lead rates every milestone on a local set of 5 to 8 real clips (own work or licensed). Clips
are listed here by SHA-256 prefix and a one-line description only; no media, titles or frames are
committed. Rating scale and gates: `docs/EVALUATION.md` section 5 (M1 and M2 need a median of at
least 3; M3 and M4 record the score with no target).

The automatic fixture metrics are separate: they come from `thunkin eval run` and are quoted in
each handoff.

## Clip set

Fill in once and keep stable, so scores are comparable between milestones.

| Clip | SHA-256 (first 12) | Description (no title) |
|---|---|---|
| A | `000000000000` | example row: 12 s, flat-shaded 2D, static camera, one character walking |

## Entry format

Copy this block for each evaluation session, newest entry first.

```
### <YYYY-MM-DD> <milestone, e.g. M1>

- Commit: <git sha, 12 chars>
- Machine: <CPU model, cores, RAM, GPU or none>
- Pipeline: <command line or backend names>

| Clip | SHA-256 (12) | Description | Edit parameters | Score (1-5) | Notes |
|---|---|---|---|---|---|
| A | 3fa9c01b77de | 12 s flat 2D, static camera | scale 1.4, anchor feet, feather 2 | 3 | slight halo on left arm |
| B | ... | ... | ... | ... | ... |

Median score: <n>   (gate: <3 or none>)
What limits the score: <one or two sentences>
```

## Entries

No real-clip evaluation has been run yet.
