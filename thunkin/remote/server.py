"""The HTTP handler process that runs inside the GPU container (stdlib only).

    python -m thunkin.remote.server --port 8000 [--host 0.0.0.0]

    GET  /healthz      200 "ok"
    POST /v1/jobs      body: the wire request (handler.encode_request); response 200: the sealed
                       result (application/octet-stream) with X-Thunkin-Handler-S and
                       X-Thunkin-Device headers. 400 if the request is malformed or does not
                       authenticate (no detail), 413 if too large, 429 if a job is already
                       running in this container.

One job at a time per container. Bodies, keys and results live in memory only and are never
written to disk or logged; the only log lines are a status code and a duration. A watchdog ends
the process if one job runs longer than THUNKIN_MAX_JOB_S, because Modal Servers have no
request timeout of their own and an idle-looking GPU container would otherwise keep costing.
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from thunkin.remote.crypto import SealError
from thunkin.remote.handler import WireError, decode_request, handle_sealed
from thunkin.remote.modal_settings import MAX_BODY_BYTES, MAX_JOB_S

_busy = threading.Lock()


def _say(msg: str) -> None:
    sys.stderr.write(msg + "\n")
    sys.stderr.flush()


class JobHandler(BaseHTTPRequestHandler):
    server_version = "thunkin-remote"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass  # the default logs request lines; we log only status and duration ourselves

    def _send(self, code: int, body: bytes, headers: dict[str, str] | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path in ("/", "/healthz"):
            self._send(200, b"ok")
        else:
            self._send(404, b"not found")

    def do_POST(self) -> None:  # noqa: N802
        t0 = time.monotonic()
        if self.path != "/v1/jobs":
            self._send(404, b"not found")
            return
        try:
            n = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            n = -1
        if n < 0:
            self._send(411, b"length required")
            return
        if n > MAX_BODY_BYTES:
            self._send(413, b"request too large")
            self.close_connection = True
            return
        if not _busy.acquire(blocking=False):
            self._send(429, b"busy")
            self.close_connection = True
            return
        watchdog = threading.Timer(float(os.environ.get("THUNKIN_MAX_JOB_S", MAX_JOB_S)), _expire)
        watchdog.daemon = True
        watchdog.start()
        try:
            body = self.rfile.read(n)
            try:
                key, request_id, sealed = decode_request(body)
                del body
                result, info = handle_sealed(sealed, key, request_id)
                del sealed, key
            except (WireError, SealError):
                self._send(400, b"request rejected")
                _say(f"job rejected (400) after {time.monotonic() - t0:.2f} s")
                return
            self._send(
                200,
                result,
                {
                    "X-Thunkin-Handler-S": f"{info['run_s']:.4f}",
                    "X-Thunkin-Device": info["device"] or "cpu",
                },
            )
            _say(f"job done (200) in {time.monotonic() - t0:.2f} s")
        finally:
            watchdog.cancel()
            _busy.release()


def _expire() -> None:
    _say("a job exceeded THUNKIN_MAX_JOB_S; exiting so the container stops")
    os._exit(70)


def make_server(host: str, port: int) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer((host, port), JobHandler)
    srv.daemon_threads = True
    return srv


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args(argv)
    srv = make_server(a.host, a.port)
    _say(f"thunkin remote handler listening on {a.host}:{a.port}")
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
