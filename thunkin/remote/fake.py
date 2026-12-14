"""`fake` provider: runs the shared handler in a local subprocess. Used by every CI test.

It behaves like a remote provider in the ways that matter for the job layer: work happens in
another process, the payload crosses as ciphertext with the key passed out of band (the worker's
stdin), there is a queue delay, a run delay and a cost, and it can be told to fail, fail
transiently, hang or tamper with its result.

Its "provider storage" is `remote_root/<request_id>.<attempt>/` (default
`$THUNKIN_CACHE/remote-fake/`): `payload.sealed`, `result.sealed`, `status.json`, `worker.log`.
Tests scan that directory to prove it never holds plaintext frames, prompts or keys.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from thunkin.remote.job import RemoteJob
from thunkin.remote.provider import (
    RESULT_FILE,
    Estimate,
    JobHandle,
    JobStatus,
    RemoteJobFailed,
    SealedJob,
    task_estimate,
)

MODES = ("ok", "error", "transient", "hang", "tamper", "crash")


def default_root() -> Path:
    base = Path(os.environ.get("THUNKIN_CACHE", Path.home() / ".cache" / "thunkin"))
    return base / "remote-fake"


class FakeProvider:
    """Local subprocess provider.

    delay_s: artificial run time; startup_s: artificial queue time; usd_per_s: fake rate.
    mode: see `MODES`; with "transient", the first `fail_times` submissions fail transiently and
    later ones succeed.
    """

    name = "fake"

    def __init__(
        self,
        *,
        delay_s: float = 0.05,
        startup_s: float = 0.0,
        usd_per_s: float = 0.001,
        mode: str = "ok",
        fail_times: int = 1,
        remote_root: Path | None = None,
    ) -> None:
        if mode not in MODES:
            raise ValueError(f"fake provider mode must be one of {MODES}")
        self.delay_s, self.startup_s, self.usd_per_s = delay_s, startup_s, usd_per_s
        self.mode, self.fail_times = mode, fail_times
        self.remote_root = Path(remote_root) if remote_root is not None else default_root()
        self.submissions = 0
        self.cancelled: list[str] = []
        self._procs: dict[str, subprocess.Popen[bytes]] = {}

    # ---- Provider ----------------------------------------------------------------------------

    def estimate(self, job: RemoteJob) -> Estimate:
        secs, _ = task_estimate(job)
        secs += self.startup_s + self.delay_s
        return Estimate(secs, round(secs * self.usd_per_s, 6), f"fake: ${self.usd_per_s}/s")

    def submit(self, sealed: SealedJob) -> JobHandle:
        self.submissions += 1
        mode = self.mode
        if mode == "transient" and self.submissions > self.fail_times:
            mode = "ok"
        self.remote_root.mkdir(parents=True, exist_ok=True)
        job_dir = self.remote_root / f"{sealed.request_id}.{self.submissions}"
        job_dir.mkdir()
        (job_dir / "payload.sealed").write_bytes(sealed.sealed)  # ciphertext only
        log = (job_dir / "worker.log").open("wb")
        env = {k: v for k, v in os.environ.items() if not k.startswith("THUNKIN_FAKE_")}
        src_root = str(Path(__file__).resolve().parents[2])
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [src_root, env.get("PYTHONPATH")]))
        proc = subprocess.Popen(
            [
                sys.executable, "-m", "thunkin.remote.fake_worker", str(job_dir), mode,
                repr(self.delay_s), repr(self.startup_s),
            ],
            stdin=subprocess.PIPE, stdout=log, stderr=log, env=env,
        )  # fmt: skip
        log.close()
        assert proc.stdin is not None
        proc.stdin.write(sealed.key.reveal().hex().encode("ascii") + b"\n")
        proc.stdin.close()
        self._procs[str(job_dir)] = proc
        return JobHandle(self.name, sealed.request_id, {"dir": str(job_dir)})

    def _read_status(self, job_dir: Path) -> dict[str, Any]:
        try:
            return json.loads((job_dir / "status.json").read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"state": "queued"}

    def status(self, handle: JobHandle) -> JobStatus:
        job_dir = Path(handle.data["dir"])
        proc = self._procs.get(str(job_dir))
        st = self._read_status(job_dir)
        if (
            proc is not None
            and proc.poll() is not None
            and st.get("state")
            not in (
                "done",
                "failed",
            )
        ):
            st = self._read_status(job_dir)  # it may have written its last status just now
            if st.get("state") not in ("done", "failed"):
                return JobStatus(
                    "failed", message=f"worker exited ({proc.returncode})", transient=True
                )
        state = st.get("state", "queued")
        cost = None
        if state == "done":
            cost = round((st.get("queue_s", 0.0) + st.get("run_s", 0.0)) * self.usd_per_s, 6)
        return JobStatus(
            state,
            progress=st.get("progress"),
            message=st.get("message", ""),
            transient=bool(st.get("transient", False)),
            queue_s=st.get("queue_s"),
            cold_start_s=0.0 if state == "done" else None,
            run_s=st.get("run_s"),
            cost_usd=cost,
            cost_source="fake rate x worker timings" if cost is not None else "",
            extra={"device": st.get("device", "")},
        )

    def fetch(self, handle: JobHandle, dest_dir: Path) -> Path:
        src = Path(handle.data["dir"]) / "result.sealed"
        if not src.is_file():
            raise RemoteJobFailed("fake provider: no result to fetch")
        dest = Path(dest_dir) / RESULT_FILE
        shutil.copyfile(src, dest)
        return dest

    def cancel(self, handle: JobHandle) -> None:
        job_dir = Path(handle.data["dir"])
        proc = self._procs.get(str(job_dir))
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
        self.cancelled.append(handle.request_id)

    # ---- tests ----------------------------------------------------------------------------------

    @classmethod
    def in_tempdir(cls, **kwargs: Any) -> FakeProvider:
        return cls(remote_root=Path(tempfile.mkdtemp(prefix="thunkin-fake-")), **kwargs)
