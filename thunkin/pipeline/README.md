# thunkin.pipeline

End-to-end orchestration (WP-07): `thunkin run`, `thunkin status`, the first-run message.

```
thunkin run <video-or-png-dir> <project> --click F:X:Y --scale 1.4 [--anchor feet|centroid|point:F:X:Y|ground|ground:Y]
            [--shot all|s000] [--shadow-click F:X:Y] [--occluder-click o1:F:X:Y] [--exclude-click F:X:Y]
            [--backends segment=colorkey,plate=median+telea] [--preview] [--force STAGE] [--no-compare]
thunkin status <project>
```

`run` calls each stage through its own entry point (`detect_shots`, `run_segment`, `build_plate`,
`run_transform`, `run_composite`, `render_edit`) and decides only which of them have to run.

## Re-run semantics (`state.py`, `runner.py`)

`logs/stage_state.json` has, per stage instance (`segment:s000/c1`, `plate:s000/c1`,
`transform:s000/c1/e001`, `composite:...`, `render:e001`), a **token**: a hash of the stage's
parameters and the tokens of the stages it reads.

| Stage | Token covers |
|---|---|
| shots | source SHA-256, backend, min shot length, override |
| segment | source SHA-256, shot span, the clicks (`prompts.json`), backend, device, post-processing |
| plate | segment token, backend, margin |
| transform | segment token, the scale operation (factor, anchor, point, smoothing), backend |
| composite | plate token, transform token, feather |
| render | composite tokens, compare flag, audio present |

A stage is skipped when its stored token equals the current one and its output frames are
complete on disk. So `--scale` or `--anchor` changes re-run transform, composite and render only;
changed clicks re-run segment and everything after it. `--force STAGE` re-runs that stage and its
dependants. The file's `history` lists, for every `run`, which stage instances were executed and
which skipped (tests read this, not timings). Stages run by hand (no entry) are re-run once by
`run`; `status` still shows them as done, with a note.

## Input rules (`thunkin/io/project.py`)

Clips over 60 s are refused before decoding; frames above 1920x1080 are downscaled with a
warning (the output keeps the downscaled size); a directory of PNGs needs `--fps`
(`Project.create_from_frames`). `--preview` builds `<project>_preview` at half size and scales
click and anchor coordinates to it.

## Known limitations

- Shot ids from detection start at `s000` (WP-02), not `s001` as in some documents.
- `run` handles one character (`c1`) per shot and one edit id per run.
- The `point` anchor is fixed and untracked (DECISIONS O9); with `--shot all` the same point is
  used in every shot.
- With `--force shots` all shot data is deleted (the stage's own safeguard).
- Output keeps the working (possibly downscaled) resolution, not the original's.
