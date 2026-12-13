# Thunkin

Thunkin changes a character's size and body proportions in an existing animated video. You click the character once, pick a scale or proportion change, and get the shot back with the character edited, standing on the ground, with the background filled in behind it.

It works by lifting the character off the frame as a layer, filling the hole it leaves, transforming the layer, and compositing it back. Phases 0 to 2 (size and proportion edits) run on CPU. Generative cleanup and redesign come later and need a GPU.

**Status:** early scaffold. Only `thunkin init` works today; the other subcommands print "not implemented in this build" and exit with status 2.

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
