# Thunkin — Architecture and contracts

The contracts in this document are binding for all work packages. A worker who needs to change one updates this file in the same PR and flags it in the handoff report.

## 1. Pipeline

```
                 ┌────────────┐
  input video ──►│  ingest    │──► project/source frames + manifest
                 └─────┬──────┘
                       ▼
                 ┌────────────┐
                 │  shots     │──► shot boundaries
                 └─────┬──────┘
                       ▼  (per shot, per character)
                 ┌────────────┐   user clicks (+/−), shadow clicks, occluder clicks
                 │  segment   │──► masks: character, shadow, occluders   (per frame)
                 └─────┬──────┘
                       ▼
                 ┌────────────┐
                 │  plate     │──► clean background plate                 (per frame)
                 └─────┬──────┘
                       ▼
                 ┌────────────┐   edit spec (scale / proportions / redesign)
                 │  transform │──► transformed character + shadow layers (per frame)
                 └─────┬──────┘
                       ▼
                 ┌────────────┐
                 │  composite │──► edited frames
                 └─────┬──────┘
                       ▼
                 ┌────────────┐   (Phase 3, optional)
                 │  cleanup   │──► edited frames, seams fixed
                 └─────┬──────┘
                       ▼
                 ┌────────────┐
                 │  render    │──► output video (+ comparison)
                 └────────────┘
```

Every stage is a pure function of the project directory: it reads what earlier stages wrote, writes its own outputs, and never modifies another stage's outputs. This is what lets stages be re-run independently and lets work packages be built in parallel against the on-disk contract.

## 2. Project directory (on-disk contract)

```
<project>/
  manifest.json                     # see §3
  source/
    frames/%06d.png                 # all frames, full resolution, RGB
    audio.wav                       # extracted audio, or absent
  shots/
    <shot_id>/                      # e.g. s001
      shot.json                     # {start_frame, end_frame, camera: "static"|"pan"|"other"}; detected ids start at s000
      characters/
        <char_id>/                  # e.g. c1
          prompts.json              # user clicks, see §3.3
          masks/
            character/%06d.png      # 8-bit, 0 or 255, frame-indexed by *global* frame number
            shadow/%06d.png         # optional
            occluders/<occ_id>/%06d.png
          tracks/
            control_points.json     # Phase 2, see §3.4
          layers/
            character/%06d.png      # RGBA, cropped; offset in layers/character/index.json
            shadow/%06d.png
          plate/%06d.png            # RGB clean plate, full frame (plate is per character because the hole is)
          edits/
            <edit_id>/
              edit.json             # see §3.5
              transformed/
                character/%06d.png  # RGBA, full-frame canvas (not cropped)
                shadow/%06d.png
              composite/%06d.png    # RGB, full frame
              cleanup/%06d.png      # Phase 3, RGB, full frame
  output/
    <edit_id>.mp4
    <edit_id>_compare.mp4
  logs/
```

Rules:
- Frame files are always named by the **global** frame index (zero-based, zero-padded to 6 digits), even inside a shot. No stage renumbers frames.
- Masks are single-channel 8-bit PNG, strictly 0 or 255. Soft mattes are stored separately as `*_alpha` directories if a stage produces them; the hard mask is always present.
- RGBA layers under `layers/` are cropped to the bounding box for storage; `index.json` holds `{frame: [x0, y0, w, h]}`. Layers under `transformed/` are full-frame canvases so the compositor does no bookkeeping.
- A stage that cannot produce a frame (e.g. character absent) writes an all-zero mask / fully transparent layer rather than skipping the file. Every frame of a shot always has every file. An empty cropped layer is stored as a 1×1 transparent PNG with the `index.json` entry `[0, 0, 1, 1]`.
- All reads and writes of contract paths go through `thunkin.io.project.Project` (path helpers, `write_masks`/`read_masks`, `write_layers`/`read_layer`, `write_frames`/`read_frames`, `write_doc`/`read_doc`, `add_shot`, `frames(shot_id) -> FrameSource`). Stages do not build contract paths by hand. `Project` validates shapes, dtypes and mask values on write and uses atomic directory replacement, so a crashed stage leaves the previous output intact.
- Stages may cache in `logs/` or a `cache/` subdirectory; nothing under `cache/` is a contract. Three optional cache outputs are read by the evaluation harness when present and should be written by the stages that own them: the plate stage writes its dilated hole as 0/255 masks in `characters/<char_id>/cache/holes/%06d.png` (otherwise the harness falls back to dilating the GT mask by 6 px and marks the row FALLBACK); the proportion-warp stage writes `edits/<edit_id>/cache/warp_eval.json` = `{"warped": {frame: {name: [x, y]}}, "targets": {...}}` to enable `warp_target_error`; the transform stage writes the smoothed anchors it used to `edits/<edit_id>/cache/anchors.json` = `{"mode": "feet" | "centroid" | "point" | "ground", "anchors": {frame: [x, y] | null}}` (global frame keys; extra debug keys allowed) and `anchor_jitter` is measured on them, with an output-mask FALLBACK row when absent.

## 3. JSON schemas

All JSON is UTF-8, keys in `snake_case`. Schemas live in `thunkin/schemas/*.json` (JSON Schema draft 2020-12) and are validated on read and write by `thunkin.io`.

### 3.1 `manifest.json`
```json
{
  "schema_version": 1,
  "source": {"path": "original.mp4", "sha256": "...", "width": 1280, "height": 720, "fps": 24.0, "frame_count": 240, "has_audio": true},
  "created_by": "thunkin 0.1.0",
  "shots": ["s001", "s002"],
  "notes": ""
}
```

### 3.2 `shot.json`
```json
{"shot_id": "s001", "start_frame": 0, "end_frame": 95, "camera": "static", "characters": ["c1"]}
```
`end_frame` is inclusive. `camera` is set by the plate stage's analysis and may be `"unknown"` before that.

### 3.3 `prompts.json` (user selection)
```json
{
  "character": [{"frame": 12, "x": 410, "y": 300, "label": 1}, {"frame": 12, "x": 390, "y": 520, "label": 0}],
  "shadow":    [{"frame": 12, "x": 430, "y": 610, "label": 1}],
  "occluders": {"o1": [{"frame": 40, "x": 200, "y": 650, "label": 1}]}
}
```
`label` 1 = positive, 0 = negative. Coordinates are full-resolution pixel coordinates. Prompts on multiple frames are allowed; the segmenter must use all of them.

### 3.4 `control_points.json` (Phase 2)
```json
{
  "names": ["head_top", "chin", "l_shoulder", "r_shoulder", "l_hip", "r_hip", "l_knee", "r_knee", "l_ankle", "r_ankle", "l_wrist", "r_wrist"],
  "user_placed": {"12": {"head_top": [400, 180], "...": "..."}},
  "tracked": {"0": {"head_top": [398, 182, 1.0]}, "1": {"...": "..."}}
}
```
`tracked[frame][name]` is `[x, y, confidence]`; confidence 0.0 means "not visible / interpolated". `user_placed` can hold several frames; the tracker treats each as a hard constraint.

### 3.5 `edit.json`
```json
{
  "edit_id": "e001",
  "character": "c1",
  "operations": [
    {"type": "scale", "factor": 1.4, "anchor": "feet", "anchor_point": null, "smoothing_frames": 7},
    {"type": "proportions", "leg_length": 1.2, "torso_length": 1.0, "head_size": 0.9, "shoulder_width": 1.1, "arm_length": 1.0, "limb_thickness": 1.0},
    {"type": "redesign", "reference_frame": 12, "reference_image": "edits/e001/reference.png", "prompt": "...", "strength": 0.6}
  ],
  "composite": {"feather_px": 2, "apply_cleanup": false},
  "backends": {"segment": "sam2", "plate": "median+telea", "transform": "affine", "cleanup": null}
}
```
Operations are applied in order. Phase 1 supports only `scale`; unknown operation types are a hard error, not ignored.

`scale.anchor` is one of `"feet"` (default), `"centroid"`, `"point"`, `"ground"` (§6). `anchor_point` is `[x, y]` in source pixels for `point` (required); for `ground` it is optional, only `anchor_point[1]` (the ground row) is used and writers put 0 in `anchor_point[0]`; `null` means "measure the ground row". Added by WP-05b; the other modes are unchanged.

## 4. Python package layout

```
thunkin/
  __init__.py
  cli.py                 # typer/argparse CLI, one subcommand per stage + `run`
  io/                    # project dir, manifest, frame reading/writing, ffmpeg wrappers, schema validation
  shots/                 # shot detection; Protocol: ShotDetector
  segment/               # Protocol: Segmenter; backends: sam2, colorkey (fixtures/CI), …
  plate/                 # Protocol: PlateBuilder; backends: median (static cam), flow_fill, propainter, telea (fallback)
  track/                 # Protocol: PointTracker; backends: cotracker, lucas_kanade (CPU fallback)
  transform/             # Protocol: LayerTransform; impls: scale (affine), proportions (mesh warp), redesign (Phase 4)
  composite/             # compositor, feathering, layer ordering
  cleanup/               # Protocol: Cleaner; backends: none, diffusion (Phase 3)
  safety/                # prompt filter + output classifier (Phase 3)
  render/                # frames → video, comparison render, provenance metadata
  remote/                # remote GPU jobs: RemoteJob, Provider protocol, run_remote, cache, sealing (§10)
  eval/                  # metrics and harness (see EVALUATION.md)
  fixtures/              # synthetic clip generator (WP-01)
  schemas/               # JSON schemas
tests/
  unit/
  integration/           # runs full stages on fixtures; CPU only
  gpu/                   # skipped unless THUNKIN_GPU_TESTS=1
```

## 5. Interfaces (binding)

Types used below, defined in `thunkin/types.py`:

```python
import numpy as np
from dataclasses import dataclass
from typing import Protocol, Iterator, Sequence

Frame = np.ndarray          # HxWx3 uint8 RGB
Mask  = np.ndarray          # HxW uint8, values 0 or 255
Layer = np.ndarray          # HxWx4 uint8 RGBA, full-frame canvas

@dataclass(frozen=True)
class PointPrompt:
    frame: int; x: int; y: int; label: int   # label 1 positive, 0 negative

@dataclass(frozen=True)
class ShotSpan:
    shot_id: str; start_frame: int; end_frame: int   # inclusive

class FrameSource(Protocol):
    """Random-access, read-only view of a shot's frames by global index."""
    def __len__(self) -> int: ...
    def frame_range(self) -> ShotSpan: ...
    def get(self, frame_index: int) -> Frame: ...
    def iter(self) -> Iterator[tuple[int, Frame]]: ...
```

```python
class ShotDetector(Protocol):
    def detect(self, frames: FrameSource, *, min_shot_frames: int = 12) -> list[ShotSpan]: ...

class Segmenter(Protocol):
    name: str
    def segment(self, frames: FrameSource, prompts: Sequence[PointPrompt]) -> dict[int, Mask]:
        """Returns a mask for EVERY frame in `frames`, keyed by global index. Absent character → zero mask."""

class PlateBuilder(Protocol):
    name: str
    def build(self, frames: FrameSource, holes: dict[int, Mask], *, margin_px: int = 6) -> dict[int, Frame]:
        """Fills `holes` (already dilated by the caller by margin_px). Returns full frames. Pixels outside the hole are returned unchanged."""

class PointTracker(Protocol):
    name: str
    def track(self, frames: FrameSource, seeds: dict[int, dict[str, tuple[float, float]]],
              mask: dict[int, Mask] | None = None) -> dict[int, dict[str, tuple[float, float, float]]]:
        """seeds[frame][name] = (x, y). Returns [x, y, confidence] for every frame and every name."""

class LayerTransform(Protocol):
    name: str
    def apply(self, frame_index: int, layer: Layer, shadow: Layer | None, context: "TransformContext") -> tuple[Layer, Layer | None]:
        """Returns full-frame RGBA layers. Must be deterministic given identical inputs."""

@dataclass
class TransformContext:
    shot: ShotSpan
    masks: dict[int, Mask]                 # original character masks for the whole shot (for anchors/smoothing)
    tracks: dict | None                    # control_points.json content, Phase 2
    params: dict                           # the operation dict from edit.json
    width: int; height: int

class Cleaner(Protocol):
    name: str
    def clean(self, frames: dict[int, Frame], region: dict[int, Mask], *, strength: float) -> dict[int, Frame]:
        """Pixels outside `region` must be returned unchanged."""
```

Optional per-shot hook (added by WP-10): a `LayerTransform` may also define `apply_shot(layers: dict[int, Layer], shadows: dict[int, Layer] | None, context, *, logs_dir) -> dict[int, tuple[Layer, Layer | None]]`. The transform stage then calls it once for the whole shot instead of `apply` per frame (remote backends send one job per shot). Outputs follow the same rules as `apply`. Backends without it are unaffected.

Backend registration: each subpackage exposes `BACKENDS: dict[str, type]` and `get(name: str, **kwargs)`. The CLI's `--segment-backend` etc. map straight onto these names. A backend that needs a GPU raises `thunkin.errors.BackendUnavailable` with a clear message when the GPU is missing; it never silently falls back.

## 6. Anchor and scale semantics (Phase 1, precise)

For `scale` with `anchor: feet`:
1. For each frame, `raw_anchor = (mean x of mask pixels in the bottom 3% of the mask's bbox height, max y of mask)`. Zero mask → `None`.
2. Smooth `raw_anchor` over time with a centered moving median of `smoothing_frames`, ignoring `None`; interpolate linearly across `None` gaps ≤ 12 frames; beyond that, hold the last value.
3. The layer is scaled about the smoothed anchor: `T = translate(anchor) · scale(f) · translate(−anchor)`.
4. The shadow layer uses the same `T`.
5. If the mask touches the bottom frame edge in a frame (cut off by framing), the anchor's y is clamped to the frame bottom and a warning is logged per shot; the user is advised to use `anchor: point`.

For `scale` with `anchor: centroid`, the anchor is the mean (x, y) of the mask pixels, smoothed and gap-filled as in step 2; the pivot is the anchor itself. For `anchor: point`, the anchor is `anchor_point` in every frame (a fixed point in the frame, feet convention: y is the row the feet stand on).

For `scale` with `anchor: ground` (WP-05b):
1. Ground row `G`: `anchor_point[1]` when given; otherwise the median of the raw feet rows (step 1 above) over the frames where the feet are visible (the mask does not touch the bottom frame edge) and on the ground (feet row within max(2 px, 2% of the median mask bbox height) of the 90th percentile of those rows). If no frame has visible feet and no row is given, the stage raises `UserInputError` asking for the row; it never guesses.
2. Per frame, `x` = the raw feet x of step 1 (the mean x of the bottom 3% of the mask's bbox: the feet when visible, the lowest visible band of the body when cut off), smoothed and gap-filled exactly as in step 2 for `feet`; `y = G` in every frame. No bottom-edge clamp applies.
3. Camera: if the plate stage's camera analysis (`characters/<char_id>/cache/camera.json`, a non-contract cache) classifies the shot as `pan` with a vertical offset range ≥ 1 px, `G` is a scene row: it is read (or measured) relative to the shot's first frame and in frame t is `G − (dy_t − dy_first)`. If the shot is `pan`/`other` without a camera analysis, or `other`, a warning is logged and `G` stays fixed in the frame.
4. The pivot is the bottom edge of the anchor row, `(x, y + 0.5)`, as for `feet` and `point`; steps 3–4 above apply unchanged. During a jump the anchor stays on `G`, so the jump height scales with the factor.
5. `cache/anchors.json` records `"mode": "ground"` and the per-frame `[x, G_t]`.

Shrinking does not reveal new ground contact problems; enlarging past the frame edge is allowed (the layer is clipped).

## 7. Compositing order and matte

```
out = plate
out = over(out, transformed_shadow)      # shadow is multiplied, not alpha-blended: out = out * (1 - a*shadow_darkness) in shadow region
out = over(out, transformed_character)   # feathered alpha
for occ in occluders (in user order): out = over(out, original_frame masked by occ)
```
Feather: alpha is the hard mask blurred with a Gaussian of `feather_px`, then clamped so no pixel *inside* the eroded hard mask is below 255. This avoids halos on flat backgrounds.

Pixels where `plate == original` and no layer touches must be bit-identical to the original frame. The compositor asserts this on fixtures.

## 8. Error handling

- Stages validate their inputs against the schemas and the directory rules on entry and fail fast with a message naming the file.
- Partial outputs are written to a temporary sibling directory and moved into place on success, so a crashed stage never leaves a half-written contract directory.
- Every stage writes `logs/<stage>.json` via `thunkin.io.stagelog.StageLog`: `{stage, backend, params, timings: {<step>_s, total_s}, warnings: [...], ...stage-specific}`. Handoff reports quote these numbers rather than estimates.

## 9. What is deliberately not in the architecture

- No database, no job queue, no service layer. A project directory is the state.
- No GPU abstraction beyond "backend raises `BackendUnavailable`". Device selection is a backend constructor argument.
- No plugin discovery via entry points. Backends are registered in code; adding one is a PR.

## 10. Remote execution (WP-10, DECISIONS D22, D24)

Only a generative or GPU step runs remotely; everything else stays local. A stage never calls a provider: it builds a `RemoteJob` and calls `thunkin.remote.runner.run_remote(job, provider, *, max_usd, poll_s, timeout_s, on_progress, ...)`.

```python
@dataclass(frozen=True)
class RemoteJob:
    task: str; model_ref: str
    inputs: dict[str, Path | bytes | Any]    # file bytes, raw bytes, or a JSON value
    params: dict; seed: int = 0
    units: int = 1                           # frames, for estimates only (not hashed)
    def content_hash(self) -> str: ...       # SHA-256: task + task version, model_ref, params, seed, every input's bytes

class Provider(Protocol):
    name: str
    def estimate(self, job: RemoteJob) -> Estimate: ...          # {seconds, usd, detail}; local, no network
    def submit(self, sealed: SealedJob) -> JobHandle: ...        # ciphertext + random request id + per-job key
    def status(self, handle: JobHandle) -> JobStatus: ...        # queued|running|done|failed, progress, message,
                                                                 # transient, queue_s, cold_start_s, run_s, cost_usd
    def fetch(self, handle: JobHandle, dest_dir: Path) -> Path: ...   # writes dest_dir/result.sealed
    def cancel(self, handle: JobHandle) -> None: ...
```

Rules:
- Every payload and result is sealed with a fresh per-job key (AES-256-GCM, `thunkin.remote.crypto`); providers handle ciphertext only and never see the task, params, inputs or content hash. The key travels only inside the encrypted request (TLS body, or the fake worker's stdin) and is never logged or stored. A wrong key or any changed byte fails closed (`SealError`); nothing is returned or cached.
- Only what a task needs leaves the machine: character (and shadow) crops cut to their alpha bounding box, and, when the task asks, mask crops, the WP-09 skeleton for those frames, a reference image and prompt text. Never full frames or plates unless a task explicitly needs them.
- No frame data, params values (prompts), keys or request bodies in any log, in cache metadata or on the provider side.
- Paths (not project contracts; outside the project directory): result cache `$THUNKIN_CACHE/remote/<hash>/{outputs/<name>, job.json}`, in-flight records `$THUNKIN_CACHE/remote/inflight/<hash>.json`, fake provider storage `$THUNKIN_CACHE/remote-fake/`. A job whose hash is cached is never resubmitted.
- Each remote job appends an entry keyed by its hash to `logs/remote.json` (`update_stage_log` format): provider, task, cached, attempts, timings (`queue_s`, `cold_start_s`, `run_s`, `wall_s`, `upload_bytes`, `download_bytes`), estimate and cost with its source. A remote transform also writes a `remote` block into `logs/transform.json`.
- Layer payload format `thunkin-layers/1` (deterministic zip): `meta.json`, `index.json` (`{kind: {frame: [x0, y0, w, h]}}`), `character/%06d.png`, `shadow/%06d.png` (only when the shot has a shadow), optional `mask/%06d.png` and `control_points.json`. Results use the same format; boxes may differ from the input and are clipped to the frame on unpacking.
- Settings: `--remote-provider` and `--max-usd` (default $2 per job) on `thunkin run`; config file `$THUNKIN_CONFIG` or `~/.config/thunkin/config.json` (`{"remote": {...}}`); `THUNKIN_REMOTE_PROVIDER`, `THUNKIN_MAX_USD`. Credentials only from the environment.
- Modal (D24): the handler is a Modal Server (`thunkin/remote/modal_app.py`), compute region `eu`, routing region `eu-west`, proxy-token authentication on; never a Function carrying frame payloads.
