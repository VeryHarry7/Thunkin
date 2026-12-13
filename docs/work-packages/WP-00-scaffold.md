# WP-00 — Repo scaffold, I/O layer, schemas, CI

Phase 0 · Effort M · Risk Low · GPU no · Depends on: nothing · Unblocks: everything

## Goal
Make the repository a working Python project with the package skeleton, the project-directory I/O layer that every other package depends on, JSON schemas, the `Protocol`s, and CI. After this package, another agent can `pip install -e ".[dev]"`, create a project directory from a video, and read frames through `FrameSource`.

## Read first
`ARCHITECTURE.md` §2–§5 (all of it is your contract), `CONVENTIONS.md`.

## Deliverables
1. `pyproject.toml` with `[project]`, `[project.optional-dependencies] dev` (pytest, ruff, numpy, opencv-python-headless, pillow, imageio-ffmpeg or a thin ffmpeg wrapper, jsonschema, typer) and an empty `gpu` extra. Ruff config. `Makefile` with `test`, `lint`, `format`.
2. `thunkin/types.py` with every type and `Protocol` from `ARCHITECTURE.md` §5, verbatim.
3. `thunkin/errors.py`: `ThunkinError`, `ContractError`, `BackendUnavailable`, `UserInputError`.
4. `thunkin/schemas/*.json` for `manifest`, `shot`, `prompts`, `control_points`, `edit` (§3), and `thunkin/io/schema.py` with `validate(name, obj)`.
5. `thunkin/io/project.py`: `Project` class — `create(video_path, project_dir)` (extracts frames and audio via ffmpeg, writes manifest with sha256, width, height, fps, frame_count), `open(project_dir)`, `shot(shot_id)`, `frames(shot) -> FrameSource`, path helpers for every contract path in §2, `write_masks(...)`, `read_masks(...)`, `write_layer(...)`/`read_layer(...)` handling the cropped-with-index.json format, and an atomic-write helper (temp sibling dir + rename) for stage outputs.
6. `thunkin/io/ffmpeg.py`: the only module that shells out. `probe`, `extract_frames`, `extract_audio`, `encode(frames_dir, out_path, fps, audio_path, metadata: dict)`. Must write a container-level metadata tag `comment=edited with thunkin` (used by WP-06 provenance).
7. `thunkin/io/frames.py`: `DirFrameSource` implementing `FrameSource` over `source/frames` with LRU caching, read-only.
8. Backend registry helper `thunkin/registry.py`: `register(stage, name)` decorator and `get(stage, name, **kwargs)`; raises `BackendUnavailable` with the backend's own message if construction fails for device reasons.
9. `thunkin/cli.py` skeleton: `thunkin init <video> <project>` working; other subcommands registered as stubs that print "not implemented in this build" and exit 2.
10. Empty subpackages with `README.md` stubs: `shots`, `segment`, `plate`, `track`, `transform`, `composite`, `cleanup`, `safety`, `render`, `eval`, `fixtures`.
11. `tests/unit/test_project_io.py`: create a project from a tiny generated video (write 24 random-ish frames with Pillow, encode with ffmpeg), reopen it, round-trip masks and layers, verify atomic write leaves no partial dir on failure, verify schema validation rejects a bad manifest.
12. CI: GitHub Actions workflow running `make lint` and `make test` on Ubuntu with ffmpeg installed.
13. Top-level `README.md` rewritten: what Thunkin is, the licensing stance from PRD §9 (one paragraph, plain words), install, `thunkin init` usage, link to `docs/`.

## Acceptance
- `pip install -e ".[dev]" && make lint && make test` passes in a clean checkout with ffmpeg present.
- `thunkin init sample.mp4 proj/` produces the §2 layout with a valid manifest.
- `python -c "from thunkin.types import Segmenter, PlateBuilder, LayerTransform"` works.

## Notes and traps
- Frame naming is zero-based, 6-digit, global. Get this right once; everyone else depends on it.
- Don't pull in torch here. The `dev` extra must install in under 2 minutes.
- Pick one ffmpeg access path (bundled binary via `imageio-ffmpeg`, or system `ffmpeg`) and make `probe()` fail with a readable message if it's missing.
- The atomic-write helper is small but critical: stages that crash mid-way must not leave contract directories half-filled.
