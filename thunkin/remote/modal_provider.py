"""`modal` provider: jobs go to a Modal **Server** in the EU (DECISIONS D24).

The handler runs as a Modal Server (`modal_app.py`), not as a Function: Modal keeps Function
inputs and outputs for up to 7 days and stores large or spawned payloads in the US, while Server
request and response bodies are proxied to the container and never written to disk. On top of
that every body is sealed per job (crypto.py), so whatever Modal could store or log is
ciphertext. The container runs in compute region `eu`, requests are routed through `eu-west`.

Credentials, read from the environment only (never stored or logged):
- `MODAL_PROXY_TOKEN_ID`, `MODAL_PROXY_TOKEN_SECRET`: a Modal proxy token, sent as the
  `Modal-Key` / `Modal-Secret` headers on every request (Servers require it by default).
- The server URL: `THUNKIN_MODAL_URL`, or looked up with the `modal` client
  (`modal.Server.from_name(app, name).get_url()`, which needs the remote-modal extra and the
  account token `MODAL_TOKEN_ID` / `MODAL_TOKEN_SECRET` or `~/.modal.toml`).

How a job runs: `submit` starts one background request. A Server with no running container
answers 503 while one starts (Servers do not queue); those retries are the cold start, reported
separately. 429 means the container is busy (queue). The response body is the sealed result.
Servers have no retries or timeouts of their own; the runner provides both.

`cancel` stops waiting and drops the result, but cannot stop a job the container has already
started: it runs to the end (at most `MAX_JOB_S`, after which the handler process exits) and is
billed. Costs are computed from measured timings and the published per-second rates
(`modal_settings`), plus the idle scale-down window; they are estimates, not Modal's bill.
"""

from __future__ import annotations

import logging
import os
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from thunkin.errors import BackendUnavailable
from thunkin.remote import modal_settings as S
from thunkin.remote.handler import encode_request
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

log = logging.getLogger("thunkin.remote")

# post(url, body, headers, timeout_s) -> (status code, response headers, response body)
HttpPost = Callable[[str, bytes, dict[str, str], float], tuple[int, dict[str, str], bytes]]


def urllib_post(
    url: str, body: bytes, headers: dict[str, str], timeout: float
) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()) if exc.headers else {}, b""


def readiness(environ: Mapping[str, str] | None = None) -> str:
    """One line on whether the modal provider can be used here (no network)."""
    import importlib.util

    env = os.environ if environ is None else environ
    missing = []
    if not (env.get(S.ENV_PROXY_TOKEN_ID) and env.get(S.ENV_PROXY_TOKEN_SECRET)):
        missing.append(f"a proxy token ({S.ENV_PROXY_TOKEN_ID}, {S.ENV_PROXY_TOKEN_SECRET})")
    if not env.get(S.ENV_URL) and importlib.util.find_spec("modal") is None:
        missing.append(
            f"{S.ENV_URL} or the remote-modal extra (pip install 'thunkin[remote-modal]')"
        )
    region = f"compute {S.COMPUTE_REGION}, routing {S.ROUTING_REGION}, GPU {S.GPU}"
    if missing:
        return f"not ready: needs {' and '.join(missing)} ({region})"
    return f"configured ({region}); the server must be deployed (see thunkin/remote/README.md)"


class ModalProvider:
    name = "modal"

    def __init__(
        self,
        *,
        url: str | None = None,
        app_name: str = S.APP_NAME,
        server_name: str = S.SERVER_NAME,
        gpu: str = S.GPU,
        cold_start_max_s: float = 600.0,
        request_timeout_s: float = S.MAX_JOB_S + 120.0,
        retry_wait_s: float = 2.0,
        http_post: HttpPost | None = None,
        modal_module: Any = None,
        environ: Mapping[str, str] | None = None,
        allow_insecure_localhost: bool = False,
    ) -> None:
        if gpu not in S.GPU_USD_PER_S:
            raise BackendUnavailable(f"no price known for GPU {gpu!r}; add it to modal_settings")
        self._env = os.environ if environ is None else environ
        self._url = url or self._env.get(S.ENV_URL) or None
        self.app_name, self.server_name, self.gpu = app_name, server_name, gpu
        self.cold_start_max_s, self.request_timeout_s = cold_start_max_s, request_timeout_s
        self.retry_wait_s = retry_wait_s
        self._post = http_post or urllib_post
        self._modal = modal_module
        self._insecure_ok = allow_insecure_localhost

    # ---- configuration ---------------------------------------------------------------------

    def _auth_headers(self) -> dict[str, str]:
        tid = self._env.get(S.ENV_PROXY_TOKEN_ID)
        sec = self._env.get(S.ENV_PROXY_TOKEN_SECRET)
        if not tid or not sec:
            raise BackendUnavailable(
                f"the modal provider needs a Modal proxy token in {S.ENV_PROXY_TOKEN_ID} and "
                f"{S.ENV_PROXY_TOKEN_SECRET} (from the environment's credential store)"
            )
        return {"Modal-Key": tid, "Modal-Secret": sec}

    def server_url(self) -> str:
        if self._url is None:
            mod = self._modal
            if mod is None:
                try:
                    import modal as mod  # type: ignore[import-not-found,no-redef]
                except ImportError:
                    raise BackendUnavailable(
                        f"set {S.ENV_URL} to the deployed server's URL, or install the "
                        "remote-modal extra (pip install 'thunkin[remote-modal]') so it can be "
                        "looked up"
                    ) from None
            try:
                self._url = str(mod.Server.from_name(self.app_name, self.server_name).get_url())
            except Exception as exc:  # noqa: BLE001  (any client error: say what to do)
                raise BackendUnavailable(
                    f"could not find the Modal server {self.app_name}/{self.server_name} "
                    f"({type(exc).__name__}); deploy it first (see thunkin/remote/README.md)"
                ) from None
        url = self._url.rstrip("/")
        local = url.startswith(("http://127.0.0.1", "http://localhost"))
        if not url.startswith("https://") and not (local and self._insecure_ok):
            raise BackendUnavailable("refusing a non-HTTPS server URL for the modal provider")
        return url

    # ---- Provider ----------------------------------------------------------------------------

    def estimate(self, job: RemoteJob) -> Estimate:
        task_s, _ = task_estimate(job)
        secs = S.COLD_START_ESTIMATE_S + task_s + S.SCALEDOWN_WINDOW_S
        rate = S.usd_per_s(self.gpu)
        return Estimate(
            secs,
            round(secs * rate, 6),
            f"{self.gpu} in {S.COMPUTE_REGION} at ${rate:.6f}/s incl. x{S.REGION_MULTIPLIER} "
            f"region, cold start {S.COLD_START_ESTIMATE_S:.0f} s (assumed) + task "
            f"{task_s:.0f} s + idle {S.SCALEDOWN_WINDOW_S} s",
        )

    def submit(self, sealed: SealedJob) -> JobHandle:
        url = self.server_url() + "/v1/jobs"
        headers = {
            **self._auth_headers(),
            "Content-Type": "application/octet-stream",
            "Modal-Routing-Affinity-Key": sealed.request_id,
        }
        body = encode_request(sealed.key, sealed.request_id, sealed.sealed)
        st: dict[str, Any] = {
            "state": "queued",
            "t0": time.monotonic(),
            "cold_start_s": 0.0,
            "busy_s": 0.0,
            "cancel": threading.Event(),
            "upload_bytes": len(body),
        }
        t = threading.Thread(target=self._run_request, args=(url, body, headers, st), daemon=True)
        st["thread"] = t
        t.start()
        return JobHandle(self.name, sealed.request_id, {"st": st})

    def _run_request(
        self, url: str, body: bytes, headers: dict[str, str], st: dict[str, Any]
    ) -> None:
        cancel: threading.Event = st["cancel"]
        try:
            while not cancel.is_set():
                st["state"] = "running"
                t_req = time.monotonic()
                try:
                    code, rh, data = self._post(url, body, headers, self.request_timeout_s)
                except (urllib.error.URLError, OSError, TimeoutError) as exc:
                    self._fail(st, f"connection failed ({type(exc).__name__})", transient=True)
                    return
                elapsed = time.monotonic() - t_req
                if code in (503, 429):
                    key = "cold_start_s" if code == 503 else "busy_s"
                    st["state"] = "queued"
                    st[key] += elapsed + self.retry_wait_s
                    if time.monotonic() - st["t0"] > self.cold_start_max_s:
                        self._fail(
                            st,
                            f"no container ready after {self.cold_start_max_s:.0f} s (HTTP {code})",
                            transient=True,
                        )
                        return
                    cancel.wait(self.retry_wait_s)
                    continue
                if code == 200:
                    rh = {k.lower(): v for k, v in rh.items()}
                    st.update(
                        result=data,
                        request_s=elapsed,
                        handler_s=_float(rh.get("x-thunkin-handler-s")),
                        device=rh.get("x-thunkin-device", ""),
                        download_bytes=len(data),
                        state="done",
                    )
                    return
                if code in (401, 403):
                    self._fail(st, f"the proxy token was refused (HTTP {code})", transient=False)
                elif code in (400, 404, 411, 413):
                    self._fail(st, f"the server rejected the request (HTTP {code})", False)
                else:
                    self._fail(st, f"server error (HTTP {code})", transient=True)
                return
        finally:
            del body
            log.debug("modal request finished: %s", st.get("state"))

    @staticmethod
    def _fail(st: dict[str, Any], message: str, transient: bool) -> None:
        st.update(state="failed", message=message, transient=transient)

    def status(self, handle: JobHandle) -> JobStatus:
        st = handle.data["st"]
        state = st["state"]
        queue_s = st["cold_start_s"] + st["busy_s"]
        if state != "done":
            return JobStatus(
                state,
                message=st.get("message", "starting a container" if state == "queued" else ""),
                transient=bool(st.get("transient", False)),
                queue_s=queue_s,
                cold_start_s=st["cold_start_s"],
            )
        handler_s = st.get("handler_s")
        request_s = st["request_s"]
        # billed container time: cold start + the request + the idle window before scale-down
        billed_s = st["cold_start_s"] + request_s + S.SCALEDOWN_WINDOW_S
        return JobStatus(
            "done",
            progress=1.0,
            queue_s=queue_s,
            cold_start_s=st["cold_start_s"],
            run_s=handler_s if handler_s is not None else request_s,
            cost_usd=round(billed_s * S.usd_per_s(self.gpu), 6),
            cost_source=(
                "computed: (cold start + request + idle window) x published rate; not a bill"
            ),
            extra={
                "device": st.get("device", ""),
                "request_s": round(request_s, 4),
                "transfer_s": None if handler_s is None else round(request_s - handler_s, 4),
                "upload_bytes": st["upload_bytes"],
                "download_bytes": st.get("download_bytes"),
            },
        )

    def fetch(self, handle: JobHandle, dest_dir: Path) -> Path:
        st = handle.data["st"]
        if st["state"] != "done" or "result" not in st:
            raise RemoteJobFailed("modal provider: no result to fetch")
        dest = Path(dest_dir) / RESULT_FILE
        dest.write_bytes(st.pop("result"))  # sealed bytes; the provider keeps no copy
        return dest

    def cancel(self, handle: JobHandle) -> None:
        st = handle.data["st"]
        st["cancel"].set()
        st.pop("result", None)
        if st["state"] not in ("done", "failed"):
            self._fail(st, "cancelled by the client", transient=False)


def _float(v: str | None) -> float | None:
    try:
        return None if v is None else float(v)
    except ValueError:
        return None
