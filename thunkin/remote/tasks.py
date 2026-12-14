"""Remote tasks: the functions a provider's handler may run, by name.

The same table is used by the fake provider's worker and by the real container's handler, so a
task behaves the same in CI and on the GPU. A task receives the opened job (inputs in memory)
and returns `(outputs, meta)`; it must not log or print its inputs, params or outputs. `meta`
holds only non-content facts (device name, counts, timings).

`version` is part of every job's content hash: bump it whenever a task's output for the same
inputs changes, so cached results from the old code are not reused.

Estimates (`est_startup_s`, `est_s_per_unit`) are planning numbers for the cost cap, not
measurements; providers add their own cold-start and pricing on top.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np

from thunkin.remote.job import UnpackedJob
from thunkin.remote.payload import pack_crops, read_layers_archive

TaskFn = Callable[[UnpackedJob], tuple[dict[str, bytes], dict[str, Any]]]


class TaskError(Exception):
    """A task refused its input. The message must not quote input content."""


@dataclass(frozen=True)
class TaskSpec:
    name: str
    fn: TaskFn
    version: str
    needs_gpu: bool
    est_startup_s: float
    est_s_per_unit: float
    description: str


def _identity_layer(job: UnpackedJob) -> tuple[dict[str, bytes], dict[str, Any]]:
    """Return the input crops unchanged (decoded and re-encoded losslessly)."""
    if "layers" not in job.inputs:
        raise TaskError("identity_layer needs a 'layers' input")
    meta, crops, _ = read_layers_archive(job.inputs["layers"])
    out = pack_crops(crops, width=meta["width"], height=meta["height"])
    return {"layers": out}, {"frames": len(meta["frames"]), "device": "cpu"}


def _resize_rgba(crop: np.ndarray, factor: int, device: str) -> np.ndarray:
    """Premultiplied bicubic upscale by an integer factor (torch on `device`, else Pillow)."""
    h, w = crop.shape[:2]
    if device == "pillow":
        from PIL import Image

        pm = crop.astype(np.float32)
        pm[..., :3] *= pm[..., 3:4] / 255.0
        chans = [
            np.array(
                Image.fromarray(pm[..., c], "F").resize((w * factor, h * factor), Image.BICUBIC)
            )
            for c in range(4)
        ]
        up = np.stack(chans, axis=-1)
    else:
        import torch

        t = torch.from_numpy(crop.astype(np.float32)).to(device).permute(2, 0, 1)[None]
        t[:, :3] *= t[:, 3:4] / 255.0
        t = torch.nn.functional.interpolate(t, scale_factor=factor, mode="bicubic")
        up = t[0].permute(1, 2, 0).cpu().numpy()
    a = np.clip(up[..., 3], 0, 255)
    rgb = np.zeros(up.shape[:2] + (3,), np.float32)
    ok = a > 0.5
    rgb[ok] = up[..., :3][ok] * (255.0 / a[ok][:, None])
    out = np.zeros(up.shape[:2] + (4,), np.uint8)
    out[..., :3] = np.rint(np.clip(rgb, 0, 255)).astype(np.uint8)
    out[..., 3] = np.rint(a).astype(np.uint8)
    out[~ok] = 0
    return out


def _upscale2x(job: UnpackedJob) -> tuple[dict[str, bytes], dict[str, Any]]:
    """A trivial GPU task: bicubic 2x upscale of every crop on CUDA.

    params: {"require_gpu": true} (default). With require_gpu false and no CUDA it runs with
    Pillow on the CPU (tests only); it never silently leaves the GPU when one was required.
    """
    if "layers" not in job.inputs:
        raise TaskError("upscale2x needs a 'layers' input")
    require_gpu = bool(job.params.get("require_gpu", True))
    device, device_name = "pillow", "cpu"
    try:
        import torch

        if torch.cuda.is_available():
            device, device_name = "cuda", torch.cuda.get_device_name(0)
    except ImportError:
        pass
    if require_gpu and device != "cuda":
        raise TaskError("upscale2x requires a CUDA GPU and none is available")
    meta, crops, _ = read_layers_archive(job.inputs["layers"])
    out_crops: dict[str, dict[int, tuple[np.ndarray, list[int]]]] = {}
    for kind, per in crops.items():
        out_crops[kind] = {}
        for f, (crop, box) in per.items():
            up = _resize_rgba(crop, 2, device)
            out_crops[kind][f] = (up, [box[0] * 2, box[1] * 2, box[2] * 2, box[3] * 2])
    packed = pack_crops(out_crops, width=meta["width"] * 2, height=meta["height"] * 2)
    return {"layers": packed}, {"frames": len(meta["frames"]), "device": device_name}


def _echo_bytes(job: UnpackedJob) -> tuple[dict[str, bytes], dict[str, Any]]:
    """Test task: returns every bytes input unchanged under the same name."""
    outs = {n: v for n, v in job.inputs.items() if isinstance(v, bytes)}
    return outs, {"inputs": len(outs)}


TASKS: dict[str, TaskSpec] = {
    spec.name: spec
    for spec in (
        TaskSpec(
            "identity_layer", _identity_layer, "1", False, 0.0, 0.01,
            "Returns the character crops unchanged (round-trip check).",
        ),
        TaskSpec(
            "upscale2x", _upscale2x, "1", True, 20.0, 0.05,
            "Bicubic 2x upscale of every crop on the GPU (trivial GPU check).",
        ),
        TaskSpec(
            "echo_bytes", _echo_bytes, "1", False, 0.0, 0.0,
            "Returns its bytes inputs unchanged (tests).",
        ),
    )
}  # fmt: skip


def run_task(job: UnpackedJob) -> tuple[dict[str, bytes], dict[str, Any]]:
    spec = TASKS.get(job.task)
    if spec is None:
        raise TaskError(f"unknown task {job.task!r}")
    if job.task_version != spec.version:
        raise TaskError(
            f"task {job.task!r} version mismatch: client {job.task_version}, "
            f"handler {spec.version}; redeploy the handler"
        )
    return spec.fn(job)

