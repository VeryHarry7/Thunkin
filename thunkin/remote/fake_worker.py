"""The fake provider's "remote side": one subprocess per job (stdlib + handler only).

    python -m thunkin.remote.fake_worker JOB_DIR MODE DELAY_S STARTUP_S

The per-job key arrives on stdin (hex, one line), the way the real handler receives it inside
the TLS request; it is never in argv, the environment or a file. JOB_DIR plays the provider's
storage: it holds only `payload.sealed`, `result.sealed` and `status.json` (states and timings).
Nothing is printed. MODE: ok | error | transient | hang | tamper | crash.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path


def _status(job_dir: Path, **fields: object) -> None:
    tmp = job_dir / f".status.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(fields), encoding="utf-8")
    os.replace(tmp, job_dir / "status.json")


def main(argv: list[str]) -> int:
    job_dir = Path(argv[0])
    mode, delay_s, startup_s = argv[1], float(argv[2]), float(argv[3])
    key_hex = sys.stdin.readline().strip()
    t0 = time.monotonic()
    _status(job_dir, state="queued")
    time.sleep(startup_s)
    queue_s = time.monotonic() - t0
    t_run = time.monotonic()
    _status(job_dir, state="running", progress=0.0, queue_s=queue_s)
    if mode == "hang":
        while True:
            time.sleep(3600)
    if mode == "transient":
        _status(job_dir, state="failed", transient=True, message="worker lost (simulated)")
        return 75
    if mode == "error":
        _status(job_dir, state="failed", transient=False, message="task failed (simulated)")
        return 1
    if mode == "crash":
        return 3  # exits without a final status, like a killed container

    from thunkin.remote.crypto import JobKey, SealError
    from thunkin.remote.handler import handle_sealed

    try:
        key = JobKey(bytes.fromhex(key_hex))
    except ValueError:
        _status(job_dir, state="failed", transient=False, message="no usable key in the request")
        return 2
    del key_hex
    request_id = job_dir.name.split(".")[0]
    try:
        sealed_out, info = handle_sealed(
            (job_dir / "payload.sealed").read_bytes(), key, request_id
        )
    except SealError:
        _status(job_dir, state="failed", transient=False, message="payload rejected (auth)")
        return 2
    steps = 4
    for k in range(steps):
        time.sleep(delay_s / steps)
        _status(job_dir, state="running", progress=(k + 1) / steps, queue_s=queue_s)
    if mode == "tamper":
        sealed_out = sealed_out[:-1] + bytes([sealed_out[-1] ^ 1])
    tmp = job_dir / ".result.tmp"
    tmp.write_bytes(sealed_out)
    os.replace(tmp, job_dir / "result.sealed")
    run_s = time.monotonic() - t_run
    _status(
        job_dir, state="done", progress=1.0, queue_s=queue_s, run_s=run_s,
        handler_s=info["run_s"], device=info["device"],
    )  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
