# thunkin.render

Assembles the finished video: edited shots from the composite, every other frame from the source,
the original audio muxed in, provenance tag set (WP-06).

```
thunkin render <project> --edit e001               # output/e001.mp4
thunkin render <project> --edit e001 --compare     # also output/e001_compare.mp4
```

- A shot is "edited" if `shots/<s>/characters/<c>/edits/<edit>/composite/` exists. Every frame of
  the clip is then taken from the composite (edited shots) or `source/frames/` (all others);
  frames are linked, not copied, into a temporary directory that is removed afterwards.
- `--compare` writes `left | right` = original | edited, separated by a 1 px white divider, with
  the captions "original" and "edited" in the top corners; the video is 2 x width + 1 px wide
  (padded to even).
- Audio is `source/audio.wav` when present (extracted by `thunkin init`); both videos carry it.
- Provenance: `io.ffmpeg.encode` sets the container tag `comment=edited with thunkin` on both
  files (check with `ffmpeg -i out.mp4`; `thunkin.io.ffmpeg.read_metadata`). It is a good-faith
  signal; nothing prevents stripping it.
- `logs/render.json` records timings, the edited shots and frame counts.

## Encoding choice

One H.264 encode (libx264, CRF 14, yuv420p, AAC audio, `-shortest`) of all frames at the project
fps and size. The brief allows CRF 16 or a stream copy for untouched shots; neither was used:

- CRF 14 is the wrapper's existing default (higher quality than 16), so no change to `io`.
- `-c:v copy` of untouched shots would need cutting the original bitstream on GOP boundaries and
  concatenating streams whose parameters must match exactly; the project only keeps decoded PNG
  frames, and a boundary inside a GOP forces a re-encode anyway. A single encode keeps timing and
  audio sync trivially correct. Untouched shots are therefore re-encoded once, at high quality,
  not bit-copied. (The composite itself is bit-identical to the source outside the edit; only the
  codec step is lossy.)
- Odd sizes are padded to even dimensions by the wrapper (yuv420p needs it).

## Known limitations

- A second encode of already-lossy input: untouched shots lose a little quality (CRF 14).
- Only one character per edit id per shot is supported (several is an error).
- Frames outside every registered shot are taken from the source.
- Audio is the extracted WAV re-encoded to AAC; sync is by container timing and was verified by
  comparing audio and video durations (`tests/integration/test_render.py`).
