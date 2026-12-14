"""The provider-side handler, shared by the fake provider's worker and the GPU container.

`handle_sealed` opens the sealed job in memory, runs the task, packs the result and seals it with
the same per-job key before returning. Task errors are sealed inside the result too (their text
may mention input content), so the only plaintext that ever leaves the handler is the sealed
result and a few timing numbers. Nothing here logs payloads, params or keys.

Request wire format (the HTTP body sent to the container over TLS; never stored):

    WIRE_MAGIC (6 bytes, b"THKRQ1") | key (32 bytes) | len(request_id) (1 byte) |
    request_id (ASCII) | sealed job

The key travels only inside this body; the container keeps it in memory for the request.
"""

from __future__ import annotations

import re
import time
from typing import Any

from thunkin.remote.crypto import KEY_BYTES, JobKey, SealError, open_sealed, seal
from thunkin.remote.job import EnvelopeError, pack_result, unpack_job
from thunkin.remote.payload import PayloadError
from thunkin.remote.tasks import TaskError, run_task

WIRE_MAGIC = b"THKRQ1"
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


class WireError(ValueError):
    """A request body is malformed. The message never contains body bytes."""


def encode_request(key: JobKey, request_id: str, sealed: bytes) -> bytes:
    if not REQUEST_ID_RE.match(request_id):
        raise WireError("bad request id")
    rid = request_id.encode("ascii")
    return WIRE_MAGIC + key.reveal() + bytes([len(rid)]) + rid + sealed


def decode_request(body: bytes) -> tuple[JobKey, str, bytes]:
    n = len(WIRE_MAGIC)
    if len(body) < n + KEY_BYTES + 1 or not body.startswith(WIRE_MAGIC):
        raise WireError("not a Thunkin job request")
    key = JobKey(body[n : n + KEY_BYTES])
    rlen = body[n + KEY_BYTES]
    start = n + KEY_BYTES + 1
    try:
        rid = body[start : start + rlen].decode("ascii")
    except UnicodeDecodeError:
        raise WireError("bad request id") from None
    if not REQUEST_ID_RE.match(rid):
        raise WireError("bad request id")
    return key, rid, body[start + rlen :]


def handle_sealed(sealed: bytes, key: JobKey, request_id: str) -> tuple[bytes, dict[str, Any]]:
    """Open, run, seal. Raises `SealError` (fail closed) when the job does not authenticate;
    every other failure is returned as a sealed error result. Returns (sealed result, info)
    where info holds only timings and the device name."""
    plaintext = open_sealed(key, sealed, direction="job", request_id=request_id)
    t0 = time.perf_counter()
    meta: dict[str, Any] = {}
    try:
        job = unpack_job(plaintext)
        del plaintext
        outputs, meta = run_task(job)
        meta = {**meta, "run_s": round(time.perf_counter() - t0, 4)}
        result = pack_result(outputs, meta=meta)
    except (TaskError, EnvelopeError, PayloadError) as exc:
        result = pack_result({}, ok=False, error=str(exc))
    except Exception as exc:  # noqa: BLE001  (sealed back to the client, never logged here)
        result = pack_result({}, ok=False, error=f"handler error: {type(exc).__name__}: {exc}")
    run_s = round(time.perf_counter() - t0, 4)
    out = seal(key, result, direction="result", request_id=request_id)
    return out, {"run_s": run_s, "device": str(meta.get("device", ""))[:64]}


__all__ = [
    "SealError",
    "WireError",
    "decode_request",
    "encode_request",
    "handle_sealed",
]
