"""Remote layer transforms: `LayerTransform` backends whose heavy step runs through `run_remote`.

A remote transform works on a whole shot at once (one job per shot amortises upload and cold
start), so besides the per-frame `apply` of the protocol it offers

    apply_shot(layers, shadows, context, *, logs_dir) -> {frame: (layer, shadow)}

which `thunkin.transform.run.run_transform` calls when a backend has it. It packs the cropped
character (and shadow) layers, runs one `RemoteJob`, and unpacks the returned crops onto
full-frame canvases. Only crops leave the machine; see `payload.py`.

`remote_identity` (task `identity_layer`) returns the character unchanged and must reproduce the
local `affine` transform at factor 1.0 bit for bit; it exists to prove the round trip
(pack -> submit -> fetch -> unpack -> composite -> render) end to end. WP-11's regeneration
transform follows the same shape with its own task and operation type.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import numpy as np

from thunkin import registry
from thunkin.errors import ContractError, UserInputError
from thunkin.remote.config import RemoteConfig
from thunkin.remote.job import RemoteJob
from thunkin.remote.payload import pack_layers, unpack_layers
from thunkin.remote.runner import RemoteResult, run_remote
from thunkin.transform.scale import ScaleTransform
from thunkin.types import Layer, TransformContext

log = logging.getLogger("thunkin.remote")


class RemoteShotTransform:
    """Base for remote transforms. Constructor kwargs choose the provider and limits; when
    omitted they come from `RemoteConfig` (config file, environment)."""

    remote = True
    task = ""
    model_ref = "none"

    def __init__(
        self,
        *,
        provider: Any = None,
        max_usd: float | None = None,
        timeout_s: float | None = None,
        poll_s: float | None = None,
        cache: Any = None,
        **_: Any,
    ) -> None:
        self._provider_arg = provider
        self._max_usd = max_usd
        self._timeout_s, self._poll_s, self._cache = timeout_s, poll_s, cache
        self.last_result: RemoteResult | None = None

    def _provider(self, cfg: RemoteConfig) -> Any:
        from thunkin.remote import get_provider

        p = self._provider_arg
        if p is None or isinstance(p, str):
            name = p or cfg.provider
            if not name:
                raise UserInputError(
                    "no remote provider chosen: pass --remote-provider (fake or modal) or set "
                    "THUNKIN_REMOTE_PROVIDER or 'remote.provider' in the config file"
                )
            return get_provider(name, **cfg.provider_kwargs(name))
        return p

    def job_params(self, context: TransformContext) -> dict[str, Any]:
        return {}

    def run_job(
        self,
        layers: dict[int, Layer],
        shadows: dict[int, Layer] | None,
        context: TransformContext,
        *,
        logs_dir: Path | None = None,
    ) -> dict[str, dict[int, np.ndarray]]:
        cfg = RemoteConfig.load(
            provider=self._provider_arg if isinstance(self._provider_arg, str) else None,
            max_usd=self._max_usd,
        )
        provider = self._provider(cfg)
        frames = sorted(layers)
        archive = pack_layers(layers, shadows)
        job = RemoteJob(
            task=self.task,
            model_ref=self.model_ref,
            inputs={"layers": archive},
            params=self.job_params(context),
            seed=0,
            units=len(frames),
        )
        res = run_remote(
            job,
            provider,
            max_usd=cfg.max_usd,
            poll_s=self._poll_s if self._poll_s is not None else cfg.poll_s,
            timeout_s=self._timeout_s if self._timeout_s is not None else cfg.timeout_s,
            retries=cfg.retries,
            cache=self._cache,
            logs_dir=logs_dir,
        )
        self.last_result = res
        return unpack_layers(
            res.output("layers").read_bytes(),
            width=context.width,
            height=context.height,
            frames=frames,
        )

    def stats(self) -> dict[str, Any]:
        r = self.last_result
        if r is None:
            return {}
        return {
            "remote": {
                "provider": r.provider,
                "job_hash": r.hash,
                "cached": r.cached,
                "attempts": r.attempts,
                "timings": r.timings,
                "estimate_usd": r.estimate_usd,
                "cost_usd": r.cost_usd,
            }
        }


@registry.register("transform", "remote_identity")
class RemoteIdentityTransform(RemoteShotTransform, ScaleTransform):
    """Sends the shot's character crops through the remote `identity_layer` task and returns
    them unchanged. Takes a `scale` operation with factor 1.0 (anchors are still computed and
    recorded, exactly as `affine` does)."""

    name = "remote_identity"
    task = "identity_layer"

    def __init__(self, *, camera_dy: dict[int, float] | None = None, **kwargs: Any) -> None:
        ScaleTransform.__init__(self, camera_dy=camera_dy)
        RemoteShotTransform.__init__(self, **kwargs)

    def _check_factor(self, context: TransformContext) -> None:
        self.check_params(context.params)
        if float(context.params["factor"]) != 1.0:
            raise UserInputError(
                "the remote_identity transform returns the character unchanged; use --scale 1.0 "
                f"with it (got {context.params['factor']:g})"
            )

    def apply(
        self, frame_index: int, layer: Layer, shadow: Layer | None, context: TransformContext
    ) -> tuple[Layer, Layer | None]:
        raise ContractError(
            "remote_identity runs a whole shot per remote job; call apply_shot (run_transform "
            "does this)"
        )

    def apply_shot(
        self,
        layers: dict[int, Layer],
        shadows: dict[int, Layer] | None,
        context: TransformContext,
        *,
        logs_dir: Path | None = None,
    ) -> dict[int, tuple[Layer, Layer | None]]:
        self._check_factor(context)
        self.anchors(context)  # recorded in anchors.json like affine's
        out = self.run_job(layers, shadows, context, logs_dir=logs_dir)
        return {
            f: (out["character"][f], None if shadows is None else out["shadow"][f])
            for f in sorted(layers)
        }
