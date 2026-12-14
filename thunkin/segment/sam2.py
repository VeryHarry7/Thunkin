"""sam2: promptable video segmentation with SAM 2.1 (Meta), run through Hugging Face transformers.

License: SAM 2.1 code and checkpoints are Apache-2.0 (commercial use permitted); the
transformers port is Apache-2.0. Weights are downloaded on first use into
$THUNKIN_CACHE/hf (default ~/.cache/thunkin/hf) at a pinned revision and their SHA256 is checked.

Needs the `segment-ml` extra (torch, transformers). Runs on CPU (slowly) or on a GPU with
`device="cuda"`; a requested device that is not present raises BackendUnavailable.

Multiple prompted frames follow the merge rule in `propagation.py`: every frame takes the mask
propagated from its nearest prompted frame. One model session holds the whole shot. For each
prompted frame in time order, tracking is first carried forward to it from the previous
prompted frame (when there is one), so its clicks refine an already-tracked mask, as in the
SAM 2 interactive demo: a corrective negative click alone then removes a wrong part instead of
starting from nothing. Then the session steps forward and backward from that frame over the
frames it owns, with the model's memory of every prompted frame available throughout.

One-click expansion (`one_click`): a single positive click on a flat-shaded figure is
ambiguous, and SAM 2 on its own keeps the clicked part (WP-03 measured IoU 0.13 from one torso
click). On the FIRST prompted frame, when it carries exactly one positive click, the backend
asks the image model for its three candidate masks and keeps the largest plausible one
(`expand.py`), then starts the video session from it:
- "mask" (default): the chosen candidate is the session's mask prompt on that frame;
- "box": the click (and any negative clicks) plus the candidate's padded bounding box;
- "off": the clicks alone, as in WP-03.
Several positive clicks, every later (corrective) prompted frame, and shadow clicks
(`target="shadow"`) are passed as clicks unchanged: a shadow lies on a larger surface, and the
largest plausible candidate for a shadow click on F04 was the floor (shadow IoU 0.013).
The choice is kept in `last_expansion` for the stage log.

Corrective clicks (`correction`): on a later prompted frame the tracked mask already exists.
SAM 2 alone barely acts on a lone negative click there when the clicked part belongs to the
tracked object (WP-03c: a negative click on the head changed 14-63 px and left the head,
whether the session started from the expanded mask or from the click). With
`correction="mask"` (default) every click that disagrees with the tracked mask is resolved to
the part under it (the smallest image-model candidate containing it, `expand.correct_mask`):
a negative click removes that part, a positive click outside the mask adds it, and the frame
is re-prompted with the corrected mask. `"clicks"` passes the clicks to the model unchanged.
The applied corrections are kept in `last_corrections`.

Prompts and masks are in full-resolution pixel coordinates: the processor rescales the clicks
to the model's 1024x1024 input and the masks back to the frame size.
"""

import hashlib
import logging
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from thunkin import registry
from thunkin.errors import BackendUnavailable
from thunkin.segment.expand import (
    Plausibility,
    box_from_mask,
    choose_candidate,
    correct_mask,
    part_under_click,
    wants_expansion,
)
from thunkin.segment.propagation import plan
from thunkin.types import FrameSource, Mask, PointPrompt

log = logging.getLogger("thunkin.segment")

# Pinned upstream checkpoints (Hugging Face repo, revision, SHA256 of model.safetensors).
MODELS: dict[str, dict[str, Any]] = {
    "tiny": {
        "repo": "facebook/sam2.1-hiera-tiny",
        "revision": "de431c4043854a71d8101e17995dfe596bf101a5",
        "sha256": "48c14467e5cf9e51870511feb72c89688e82dd74523142c0538b663e193ac2a7",
        "size_mb": 156,
    },
    "small": {
        "repo": "facebook/sam2.1-hiera-small",
        "revision": "ee5bba1d82bb8749febdf90f45e84b687142ba03",
        "sha256": "0a4067b11ce1e23d5229203f11c718a823060d15a4b23fa2372a7d4b77cbbc60",
        "size_mb": 184,
    },
}
_FILES = [
    "config.json",
    "model.safetensors",
    "preprocessor_config.json",
    "processor_config.json",
    "video_preprocessor_config.json",
]
INSTALL_HINT = "install the ML extra: pip install 'thunkin[segment-ml]'"


def cache_dir() -> Path:
    return Path(os.environ.get("THUNKIN_CACHE", Path.home() / ".cache" / "thunkin")) / "hf"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def weights_path(variant: str = "tiny", *, download: bool = False) -> Path:
    """Local snapshot directory of a pinned checkpoint, verified by SHA256.

    With `download=False` nothing is fetched; BackendUnavailable is raised if the weights are
    not cached. Tests use this to skip cleanly.
    """
    if variant not in MODELS:
        raise BackendUnavailable(f"unknown sam2 variant '{variant}'; known: {sorted(MODELS)}")
    spec = MODELS[variant]
    try:
        from huggingface_hub import snapshot_download
    except ImportError as exc:
        raise BackendUnavailable(f"sam2 needs huggingface_hub; {INSTALL_HINT}") from exc
    try:
        path = Path(
            snapshot_download(
                spec["repo"],
                revision=spec["revision"],
                cache_dir=str(cache_dir()),
                allow_patterns=_FILES,
                local_files_only=not download,
            )
        )
    except Exception as exc:  # noqa: BLE001  (hub raises several unrelated types)
        how = "download failed" if download else "weights are not in the cache"
        raise BackendUnavailable(
            f"sam2 '{variant}' {how} ({spec['repo']}@{spec['revision'][:8]}, "
            f"~{spec['size_mb']} MB, into {cache_dir()}): {exc}"
        ) from exc
    weights = path / "model.safetensors"
    if not weights.is_file():
        raise BackendUnavailable(f"sam2 '{variant}': {weights} is missing")
    digest = _sha256(weights)
    if digest != spec["sha256"]:
        raise BackendUnavailable(
            f"sam2 '{variant}': SHA256 mismatch for {weights} (got {digest}, pinned "
            f"{spec['sha256']}); delete it and download again"
        )
    return path


ONE_CLICK_MODES = ("mask", "box", "off")
CORRECTION_MODES = ("mask", "clicks")


@registry.register("segment", "sam2")
class Sam2Segmenter:
    """SAM 2.1 video segmenter (see module docstring).

    device:      "cpu", "cuda", "cuda:N" or "mps". Never falls back silently.
    variant:     "tiny" (default, fastest on CPU) or "small".
    download:    fetch the pinned weights if they are not cached (never in tests).
    threshold:   mask logit threshold (0.0 = probability 0.5).
    target:      "object", "occluder" or "shadow" (interface parity with colorkey). SAM 2
                 segments them the same way, except that shadows are never expanded.
    one_click:   "mask" (default), "box" or "off": how a lone positive click on the first
                 prompted frame is expanded to the whole character (module docstring).
    max_area_frac, max_border_frac, min_main_frac: plausibility limits for the expansion
                 candidates (`expand.Plausibility`).
    correction:  "mask" (default) or "clicks": how clicks on a later prompted frame are applied
                 (module docstring).
    """

    name = "sam2"

    def __init__(
        self,
        *,
        device: str = "cpu",
        variant: str = "tiny",
        download: bool = True,
        threshold: float = 0.0,
        target: str = "object",
        dtype: str = "float32",
        one_click: str = "mask",
        max_area_frac: float = 0.5,
        max_border_frac: float = 0.25,
        min_main_frac: float = 0.9,
        correction: str = "mask",
    ) -> None:
        try:
            import torch
            from transformers import Sam2Model, Sam2Processor, Sam2VideoModel, Sam2VideoProcessor
        except ImportError as exc:
            raise BackendUnavailable(f"sam2 needs torch and transformers; {INSTALL_HINT}") from exc
        if device.startswith("cuda") and not torch.cuda.is_available():
            raise BackendUnavailable(f"sam2: device '{device}' requested but CUDA is not available")
        if device == "mps" and not torch.backends.mps.is_available():
            raise BackendUnavailable("sam2: device 'mps' requested but MPS is not available")
        if target not in ("object", "occluder", "shadow"):
            raise ValueError(f"target must be 'object', 'occluder' or 'shadow', got {target!r}")
        if one_click not in ONE_CLICK_MODES:
            raise ValueError(f"one_click must be one of {ONE_CLICK_MODES}, got {one_click!r}")
        if correction not in CORRECTION_MODES:
            raise ValueError(f"correction must be one of {CORRECTION_MODES}, got {correction!r}")
        self.one_click = one_click
        self.correction = correction
        self.last_corrections: list[dict[str, Any]] = []
        self.limits = Plausibility(max_area_frac, max_border_frac, min_main_frac)
        self.last_expansion: dict[str, Any] | None = None
        self.device = device
        self.variant = variant
        self.threshold = threshold
        self.target = target
        self.dtype_name = dtype
        self._torch = torch
        self._dtype = getattr(torch, dtype)
        path = weights_path(variant, download=download)
        self.version = f"{MODELS[variant]['repo']}@{MODELS[variant]['revision'][:12]}"
        self._processor = Sam2VideoProcessor.from_pretrained(path)
        self._model = Sam2VideoModel.from_pretrained(path).to(device, dtype=self._dtype).eval()
        self._image_model: Any = None
        if (one_click != "off" or correction == "mask") and target != "shadow":
            # same checkpoint, image head: 3 candidates (expansion and corrective parts)
            self._image_processor = Sam2Processor.from_pretrained(path)
            self._image_model = Sam2Model.from_pretrained(path).to(device, dtype=self._dtype).eval()

    def params(self) -> dict:
        return {
            "variant": self.variant,
            "model": self.version,
            "threshold": self.threshold,
            "target": self.target,
            "dtype": self.dtype_name,
            "one_click": self.one_click,
            "correction": self.correction,
            **self.limits.as_dict(),
        }

    def candidates(
        self, frame: np.ndarray, clicks: Sequence[PointPrompt]
    ) -> tuple[list[np.ndarray], list[float]]:
        """The image model's three candidate masks (bool, full resolution) and their predicted
        IoU scores for the clicks on one frame."""
        torch = self._torch
        proc = self._image_processor
        inputs = proc(
            images=frame,
            input_points=[[[[float(c.x), float(c.y)] for c in clicks]]],
            input_labels=[[[int(c.label) for c in clicks]]],
            return_tensors="pt",
        ).to(self.device)
        if "pixel_values" in inputs:
            inputs["pixel_values"] = inputs["pixel_values"].to(self._dtype)
        with torch.inference_mode():
            res = self._image_model(**inputs, multimask_output=True)
        ms = proc.post_process_masks(
            res.pred_masks.float().cpu(),
            inputs["original_sizes"].cpu(),
            mask_threshold=self.threshold,
        )[0][0]
        masks = [np.asarray(m.numpy(), dtype=bool) for m in ms]
        scores = [float(v) for v in res.iou_scores[0, 0].float().cpu().numpy()]
        return masks, scores

    def expand(self, frame: np.ndarray, clicks: Sequence[PointPrompt]) -> np.ndarray | None:
        """The chosen whole-character candidate for a one-click frame, or None when expansion
        is off or does not apply. Records the decision in `last_expansion`."""
        if self.one_click == "off" or self.target == "shadow" or not wants_expansion(clicks):
            return None
        masks, scores = self.candidates(frame, clicks)
        idx, infos, found = choose_candidate(masks, scores, clicks, self.limits)
        self.last_expansion = {
            "frame": clicks[0].frame,
            "mode": self.one_click,
            "chosen": idx,
            "plausible_found": found,
            "candidates": [
                {"area_px": c.area_px, "score": round(c.score, 4), "reasons": list(c.reasons)}
                for c in infos
            ],
        }
        if not found:
            log.warning("sam2 one-click expansion: no plausible candidate, keeping the model's")
        log.info("sam2 one-click expansion: %s", self.last_expansion)
        return masks[idx]

    def correct(
        self, frame: np.ndarray, tracked: Mask, clicks: Sequence[PointPrompt]
    ) -> np.ndarray | None:
        """The tracked mask on a correction frame with its clicks applied as parts
        (`expand.correct_mask`), or None when no click disagrees with the mask (the clicks are
        then passed to the model as they are)."""
        if self._image_model is None:
            return None
        h, w = tracked.shape
        m = tracked > 0
        disagree = [
            c
            for c in clicks
            if bool(m[min(max(c.y, 0), h - 1), min(max(c.x, 0), w - 1)]) != c.label
        ]
        if not disagree:
            return None
        parts = []
        for c in disagree:  # each click alone, as a positive click: what part is under it?
            cands, _ = self.candidates(frame, [PointPrompt(c.frame, c.x, c.y, 1)])
            parts.append(part_under_click(cands, min(max(c.x, 0), w - 1), min(max(c.y, 0), h - 1)))
        fixed = correct_mask(tracked, disagree, parts)
        self.last_corrections.append(
            {
                "frame": clicks[0].frame,
                "clicks": [[c.x, c.y, c.label] for c in disagree],
                "part_px": [0 if q is None else int(q.sum()) for q in parts],
                "area_before": int(m.sum()),
                "area_after": int(fixed.sum()),
            }
        )
        log.info("sam2 corrective clicks applied as a mask: %s", self.last_corrections[-1])
        return fixed if fixed.any() else None

    def segment(
        self,
        frames: FrameSource,
        prompts: Sequence[PointPrompt],
        *,
        boxes: dict[int, list[float]] | None = None,
    ) -> dict[int, Mask]:
        """A 0/255 mask for every frame of `frames`, keyed by global frame index.

        `boxes` (optional, not part of the Segmenter protocol): {prompted frame: [x0, y0, x1,
        y1]} in full-resolution pixels, given to the model with that frame's clicks. The segment
        stage uses it for the shadow (`shadow_method="box"`). A box replaces the one-click
        expansion on its frame."""
        torch = self._torch
        self.last_expansion = None
        self.last_corrections = []
        span = frames.frame_range()
        runs = plan(span, prompts)
        start = span.start_frame
        video = [np.asarray(f) for _, f in frames.iter()]
        h, w = video[0].shape[:2]
        with torch.inference_mode():
            session = self._processor.init_video_session(
                video=video, inference_device=self.device, dtype=self._dtype
            )
            out: dict[int, Mask] = {}

            def step(t: int, reverse: bool = False) -> Mask:
                res = self._model(inference_session=session, frame_idx=t - start, reverse=reverse)
                m = self._processor.post_process_masks(
                    [res.pred_masks], original_sizes=[[h, w]], mask_threshold=self.threshold
                )[0]
                return np.where(m[0, 0].cpu().numpy(), 255, 0).astype(np.uint8)

            tracked_to: int | None = None  # last frame the forward tracking has reached
            for run in runs:
                p = run.prompt_frame
                carried: Mask | None = None
                if tracked_to is not None:
                    for t in range(tracked_to + 1, p + 1):  # carry tracking up to p
                        carried = step(t)
                pts = [[[float(c.x), float(c.y)] for c in run.prompts]]
                labels = [[int(c.label) for c in run.prompts]]
                box = (boxes or {}).get(p)
                chosen = (
                    None
                    if tracked_to is not None or box is not None
                    else self.expand(video[p - start], run.prompts)
                )
                inputs: dict[str, Any] = {
                    "obj_ids": 1,
                    "input_points": [pts],
                    "input_labels": [labels],
                }
                if chosen is not None and self.one_click == "mask":
                    inputs = {"obj_ids": [1], "input_masks": [chosen]}
                elif chosen is not None and self.one_click == "box":
                    inputs["input_boxes"] = [[box_from_mask(chosen)]]
                elif box is not None:
                    inputs["input_boxes"] = [[[float(v) for v in box]]]
                if carried is not None and box is None and self.correction == "mask":
                    fixed = self.correct(video[p - start], carried, run.prompts)
                    if fixed is not None:
                        inputs = {"obj_ids": [1], "input_masks": [fixed]}
                self._processor.add_inputs_to_inference_session(
                    inference_session=session, frame_idx=p - start, **inputs
                )
                out[p] = step(p)
                for t in run.forward():
                    out[t] = step(t)
                for t in run.backward():
                    out[t] = step(t, reverse=True)
                tracked_to = max(run.last, p)
        missing = set(range(span.start_frame, span.end_frame + 1)) - set(out)
        if missing:  # plan() covers every frame; this guards the contract
            raise AssertionError(f"sam2 left frames without masks: {sorted(missing)[:5]}")
        return {t: out[t] for t in sorted(out)}
