# Thunkin

Thunkin changes a character's size and body proportions in an existing animated video. You click the character once, pick a scale or proportion change, and get the shot back with the character edited, standing on the ground, with the background filled in behind it.

It works by lifting the character off the frame as a layer, filling the hole it leaves, transforming the layer, and compositing it back. Phases 0 to 2 (size and proportion edits) run on CPU. Generative cleanup and redesign come later and need a GPU.

**Status:** Phase 1 works end to end on CPU: `thunkin run clip.mp4 project --click 36:410:300 --scale 1.4` (see `docs/USER_GUIDE.md`). Proportion tracking (`thunkin track`) exists; `thunkin cleanup` is not implemented in this build and exits with status 2. The remote GPU job layer (`thunkin remote ...`, `thunkin/remote/README.md`) is built and tested with a local fake provider; its Modal adapter (EU-pinned, per-job encryption) has not yet been run against Modal. Thunkin is for editing content you have the rights to.

## Use it only on content you have rights to

Thunkin is a tool for editing content you own or are licensed to edit, such as your own animation or work you are commissioned to change. It does not download anything from the internet, and it is not meant for redistributing edited copyrighted material. Edited videos carry a metadata tag saying they were edited with Thunkin.

## Install

Needs Python 3.11 or newer. A system `ffmpeg` is used if present; otherwise the bundled one from `imageio-ffmpeg` is used.

```
pip install -e ".[dev]"
```

## Usage

```
thunkin init my_clip.mp4 my_project/
```

This creates the project directory (frames, audio and a manifest). See `docs/ARCHITECTURE.md` for the layout.

## Development

```
make lint
make test
```

The plan, contracts and work packages are in [`docs/`](docs/README.md).
