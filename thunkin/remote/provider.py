"""The `Provider` protocol and the types that cross it.

A provider only ever handles sealed bytes. The runner (`run_remote`) builds and seals the job
envelope, hands the provider a `SealedJob` (ciphertext, a random request id and the per-job key
the provider must pass to its handler inside the TLS request), and opens the sealed result the
provider fetches. Providers never see the task name, params, inputs or the content hash.

    estimate(job) -> Estimate          local only: no network, no upload
    submit(sealed) -> JobHandle
    status(handle) -> JobStatus        state: queued | running | done | failed (+ progress, message)
    fetch(handle, dest_dir) -> Path    writes the sealed result to dest_dir/RESULT_FILE
    cancel(handle) -> None
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from thunkin.errors import ThunkinError
from thunkin.remote.crypto import JobKey
from thunkin.remote.job import RemoteJob

State = Literal["queued", "running", "done", "failed"]
RESULT_FILE = "result.sealed"


class RemoteJobFailed(ThunkinError):
    """A remote job failed. `transient` failures may be retried by the runner."""

    def __init__(self, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.transient = transient


class RemoteTimeout(ThunkinError):
    """A remote job did not finish within `timeout_s`; it was cancelled."""


@dataclass(frozen=True)
class Estimate:
    seconds: float
    usd: float
    detail: str = ""  # how it was computed (rates, assumptions)


@dataclass
class SealedJob:
    request_id: str
    sealed: bytes = field(repr=False)
    key: JobKey = field(repr=False)
    gpu: bool = False

    def __repr__(self) -> str:
        return f"SealedJob(request_id={self.request_id!r}, bytes={len(self.sealed)})"


@dataclass
class JobHandle:
    provider: str
    request_id: str
    data: dict[str, Any] = field(default_factory=dict)  # provider-private, never persisted


@dataclass
class JobStatus:
    state: State
    progress: float | None = None  # 0..1 when known
    message: str = ""  # never contains payload content
    transient: bool = False  # for "failed": worth retrying
    queue_s: float | None = None  # provider-reported time waiting for a worker
    cold_start_s: float | None = None  # part of queue_s spent starting a container
    run_s: float | None = None  # provider-reported handler time
    cost_usd: float | None = None  # provider-reported or computed from provider timings
    cost_source: str = ""  # "provider", "computed from timings", ...
    extra: dict[str, Any] = field(default_factory=dict)  # non-content facts (device, sizes)


class Provider(Protocol):
    name: str

    def estimate(self, job: RemoteJob) -> Estimate: ...

    def submit(self, sealed: SealedJob) -> JobHandle: ...

    def status(self, handle: JobHandle) -> JobStatus: ...

    def fetch(self, handle: JobHandle, dest_dir: Path) -> Path: ...

    def cancel(self, handle: JobHandle) -> None: ...


def task_estimate(job: RemoteJob) -> tuple[float, bool]:
    """(estimated handler seconds, needs_gpu) from the task table."""
    from thunkin.remote.tasks import TASKS

    spec = TASKS.get(job.task)
    if spec is None:
        return 60.0 + 1.0 * job.units, True  # unknown task: be pessimistic
    return spec.est_startup_s + spec.est_s_per_unit * max(1, job.units), spec.needs_gpu
