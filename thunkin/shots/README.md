# thunkin.shots

Shot boundary detection (Protocol: `ShotDetector`). A cut between frames `k-1` and `k` means the
new shot starts at `k`; `end_frame` is inclusive. Shot ids are `s000`, `s001`, ... in time order.

```
thunkin shots detect <project> [--backend histogram|pyscenedetect] [--min-shot-frames 12]
                               [--override 0,96,200] [--force]
```

Writes `shots/<id>/shot.json` (`camera: "unknown"`, no characters), updates `manifest.shots`, and
writes `logs/shots.json` (backend, parameters, timings, warnings, resulting shots). `--override`
gives the shot start frames explicitly (frame 0 is implied) and skips detection. Re-running replaces
the previous shots; if a shot already has downstream data (characters, masks, ...) the command
refuses unless `--force` is passed.

## Backends

| Name | Dependency | Notes |
|---|---|---|
| `histogram` | none (numpy, opencv) | HSV histogram distance with adaptive threshold; runs in CI. Formula in `histogram.py`. |
| `pyscenedetect` | `pip install "thunkin[shots]"` | Wraps PySceneDetect `ContentDetector` (threshold 27). Raises `BackendUnavailable` if missing. |

Both enforce `--min-shot-frames`: when cuts are closer than that, or too near either end of the
clip, the strongest is kept and the rest dropped. Tuning favours missed cuts over spurious cuts.

## Known limitations

- Dissolves, fades and wipes are not detected; the clip stays one shot (DECISIONS O4). Override
  manually with `--override`.
- `histogram` suppresses a one-to-three-frame flash (spike in, spike out) as not a cut. A flash
  that lasts longer than `flash_lookahead` (3) frames, or a real cut that returns to the previous
  look within 3 frames, is mishandled.
- A hard cut between two scenes with almost identical colour statistics and layout is missed. A
  cut whose colour change is smaller than `abs_floor` (0.30) is missed.
- An occluder or camera move that changes most of the frame's colour in one frame looks like a
  cut. Fixture-like content (occluder covering about 40% of the frame) does not trigger it.
- Cuts closer than `--min-shot-frames` to each other or to the clip ends are dropped.
- Camera type is always `"unknown"`; classifying static/pan is not part of this stage.
