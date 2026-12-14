"""`run_remote`: the only way a stage runs work on a provider.

    cache hit?  -> return it (never resubmitted)
    estimate    -> refuse with UserInputError above max_usd
    seal        -> fresh per-job key, random request id, AES-GCM (crypto.py)
    submit, poll with backoff (queue / cold start / run reported separately)
    transient failure -> resubmit, at most `retries` times
    timeout or Ctrl-C -> cancel, raise
    fetch       -> open the sealed result in memory -> outputs into a staging dir -> atomic move
    log         -> logs/remote.json entry keyed by the job hash (no content, no keys)

Stages build a `RemoteJob` and call this; they never call a provider directly.
"""

from __future__ import annotations

import logging
import os
import secrets
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from thunkin.errors import UserInputError
from thunkin.io.stagelog import update_stage_log
from thunkin.remote.cache import CacheEntry, ResultCache
from thunkin.remote.crypto import JobKey, SealError, open_sealed, seal
from thunkin.remote.job import EnvelopeError, RemoteJob, pack_job, unpack_result
from thunkin.remote.provider import (
    RESULT_FILE,
    JobStatus,
    Provider,
    RemoteJobFailed,
    RemoteTimeout,
    SealedJob,
    task_estimate,
)

log = logging.getLogger("thunkin.remote")


@dataclass
class RemoteResult:
    hash: str
    entry: CacheEntry
    cached: bool
    provider: str
    timings: dict[str, Any] = field(default_factory=dict)
    cost_usd: float | None = None
    estimate_usd: float | None = None
    attempts: int = 0

    @property
    def outputs_dir(self) -> Path:
        return self.entry.outputs_dir

    def output(self, name: str) -> Path:
        return self.entry.output(name)


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _log_entry(logs_dir: Path | None, h: str, record: dict[str, Any]) -> None:
    if logs_dir is None:
        return
    latest = {
        "backend": record.get("provider", ""),
        "params": {"task": record.get("task"), "job_hash": h},
        "timings_s": {"total_s": record.get("timings", {}).get("wall_s", 0.0)},
        "warnings": record.get("warnings", []),
    }
    update_stage_log(logs_dir, "remote", h, record, latest=latest)


def run_remote(
    job: RemoteJob,
    provider: Provider,
    *,
    max_usd: float,
    poll_s: float = 1.0,
    timeout_s: float = 1800.0,
    on_progress: Callable[[JobStatus], None] | None = None,
    retries: int = 2,
    backoff_max_s: float = 15.0,
    cache: ResultCache | None = None,
    logs_dir: Path | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> RemoteResult:
    """Run `job` on `provider` (or return its cached result). See the module docstring."""
    cache = cache or ResultCache()
    h = job.content_hash()
    t_wall = clock()
    hit = cache.get(h)
    if hit is not None:
        log.info("remote job %s: cached result (task %s), not resubmitted", h[:12], job.task)
        _log_entry(
            logs_dir,
            h,
            {
                "provider": hit.meta.get("provider", ""),
                "task": job.task,
                "job_hash": h,
                "cached": True,
                "timings": {"wall_s": round(clock() - t_wall, 4)},
                "cost_usd": 0.0,
                "original_cost_usd": hit.meta.get("cost_usd"),
            },
        )
        return RemoteResult(h, hit, True, str(hit.meta.get("provider", "")), cost_usd=0.0)

    est = provider.estimate(job)
    if est.usd > max_usd:
        raise UserInputError(
            f"remote job {job.task} is estimated at ${est.usd:.2f} ({est.seconds:.0f} s on "
            f"{provider.name}), above the ${max_usd:.2f} limit; raise --max-usd if that is "
            "intended"
        )
    if timeout_s <= 0 or poll_s <= 0 or retries < 0:
        raise UserInputError("timeout_s and poll_s must be positive and retries >= 0")

    key = JobKey.generate()
    request_id = secrets.token_hex(16)
    plaintext = pack_job(job)
    payload_bytes = len(plaintext)
    t0 = clock()
    sealed = seal(key, plaintext, direction="job", request_id=request_id)
    del plaintext
    seal_s = clock() - t0
    _, needs_gpu = task_estimate(job)

    attempts = 0
    warnings: list[str] = []
    final: JobStatus | None = None
    t_submit = clock()
    queue_s_client: float | None = None
    handle = None
    try:
        while True:
            attempts += 1
            handle = provider.submit(SealedJob(request_id, sealed, key, gpu=needs_gpu))
            cache.set_inflight(
                h,
                {
                    "provider": provider.name,
                    "request_id": request_id,
                    "task": job.task,
                    "state": "queued",
                    "attempt": attempts,
                    "submitted_at": _now(),
                    "pid": os.getpid(),
                },
            )
            t_attempt = clock()
            delay = poll_s
            st = provider.status(handle)
            while st.state in ("queued", "running"):
                if st.state == "running" and queue_s_client is None:
                    queue_s_client = clock() - t_attempt
                if on_progress is not None:
                    on_progress(st)
                if clock() - t_submit > timeout_s:
                    provider.cancel(handle)
                    raise RemoteTimeout(
                        f"remote job {job.task} on {provider.name} did not finish within "
                        f"{timeout_s:.0f} s; it was cancelled"
                    )
                sleep(delay)
                delay = min(delay * 1.5, backoff_max_s)
                st = provider.status(handle)
            if on_progress is not None:
                on_progress(st)
            if st.state == "done":
                final = st
                break
            # failed
            if st.transient and attempts <= retries:
                warnings.append(
                    f"attempt {attempts} failed transiently ({st.message}); retrying"
                )
                log.warning("remote job %s: %s", h[:12], warnings[-1])
                sleep(min(poll_s * 2**attempts, backoff_max_s))
                continue
            raise RemoteJobFailed(
                f"remote job {job.task} failed on {provider.name} after {attempts} attempt(s): "
                f"{st.message}",
                transient=st.transient,
            )
    except KeyboardInterrupt:
        if handle is not None:
            provider.cancel(handle)
        cache.clear_inflight(h)
        raise
    except BaseException:
        cache.clear_inflight(h)
        raise

    assert final is not None and handle is not None
    # fetch, open, unpack into a staging directory, then move into the cache atomically
    staging = cache.staging_dir(h)
    try:
        t_fetch = clock()
        sealed_path = provider.fetch(handle, staging)
        if sealed_path != staging / RESULT_FILE:
            raise RemoteJobFailed(f"provider {provider.name} fetched to an unexpected path")
        blob = sealed_path.read_bytes()
        sealed_path.unlink()
        fetch_s = clock() - t_fetch
        try:
            result = unpack_result(
                open_sealed(key, blob, direction="result", request_id=request_id)
            )
        except SealError as exc:
            raise RemoteJobFailed(f"result rejected: {exc}") from None
        except EnvelopeError as exc:
            raise RemoteJobFailed(f"result rejected: {exc}") from None
        if not result.ok:
            raise RemoteJobFailed(f"remote job {job.task} failed in the handler: {result.error}")
        out_dir = staging / "outputs"
        out_dir.mkdir()
        for name, data in result.outputs.items():
            (out_dir / name).write_bytes(data)
        wall_s = clock() - t_wall
        timings = {
            "wall_s": round(wall_s, 4),
            "seal_s": round(seal_s, 4),
            "queue_s": _round(final.queue_s if final.queue_s is not None else queue_s_client),
            "cold_start_s": _round(final.cold_start_s),
            "run_s": _round(final.run_s if final.run_s is not None else result.meta.get("run_s")),
            "fetch_s": round(fetch_s, 4),
            "upload_bytes": len(sealed),
            "download_bytes": len(blob),
            "payload_plain_bytes": payload_bytes,
        }
        meta = {
            "schema": 1,
            "job_hash": h,
            "task": job.task,
            "task_version": job.task_version(),
            "model_ref": job.model_ref,
            "seed": job.seed,
            "param_names": sorted(job.params),
            "input_names": sorted(job.inputs),
            "outputs": sorted(result.outputs),
            "provider": provider.name,
            "attempts": attempts,
            "finished_at": _now(),
            "timings": timings,
            "estimate": {"seconds": est.seconds, "usd": est.usd, "detail": est.detail},
            "cost_usd": final.cost_usd,
            "cost_source": final.cost_source,
            "device": str(result.meta.get("device", final.extra.get("device", ""))),
            "warnings": warnings,
        }
        entry = cache.commit(h, staging, meta)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        cache.clear_inflight(h)
        raise
    cache.clear_inflight(h)
    if final.cost_usd is not None and final.cost_usd > max_usd:
        warnings.append(
            f"reported cost ${final.cost_usd:.2f} is above the ${max_usd:.2f} limit "
            f"(estimate was ${est.usd:.2f})"
        )
    _log_entry(
        logs_dir,
        h,
        {
            "provider": provider.name,
            "task": job.task,
            "job_hash": h,
            "cached": False,
            "attempts": attempts,
            "timings": timings,
            "estimate_usd": est.usd,
            "cost_usd": final.cost_usd,
            "cost_source": final.cost_source,
            "warnings": warnings,
        },
    )
    log.info(
        "remote job %s (%s) on %s: wall %.1f s, queue %s s, run %s s, cost %s",
        h[:12], job.task, provider.name, timings["wall_s"], timings["queue_s"],
        timings["run_s"], final.cost_usd,
    )  # fmt: skip
    return RemoteResult(
        h, entry, False, provider.name, timings, final.cost_usd, est.usd, attempts
    )


def _round(v: Any) -> float | None:
    return None if v is None else round(float(v), 4)
