"""WP-10: the Modal adapter with the Modal client and HTTP mocked (no network, no `modal`).

Also runs the real container handler (`thunkin.remote.server`) on 127.0.0.1 and drives it with
the adapter, which exercises the exact wire path without any external network.
"""

import importlib
import sys
import threading
import types

import numpy as np
import pytest
from remote_helpers import PROMPT, H, W, make_layers, secret_markers

from thunkin.errors import BackendUnavailable
from thunkin.remote import modal_settings as S
from thunkin.remote.crypto import SealError, open_sealed
from thunkin.remote.handler import decode_request, handle_sealed
from thunkin.remote.job import RemoteJob, unpack_job
from thunkin.remote.modal_provider import ModalProvider, readiness
from thunkin.remote.payload import pack_layers, unpack_layers
from thunkin.remote.provider import RemoteJobFailed
from thunkin.remote.runner import run_remote

TOKEN = {S.ENV_PROXY_TOKEN_ID: "wk-test", S.ENV_PROXY_TOKEN_SECRET: "ws-test"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("THUNKIN_CACHE", str(tmp_path / "cache"))
    return tmp_path


def job():
    char, shad = make_layers(shadow=True)
    return (
        RemoteJob(
            "identity_layer", "none", {"layers": pack_layers(char, shad), "prompt": PROMPT},
            params={"prompt": PROMPT}, units=len(char),
        ),
        char,
    )  # fmt: skip


class FakeServer:
    """Stands in for Modal's proxy + our container: answers `cold` 503s, then runs the real
    handler in process. Records everything that 'went over the wire'."""

    def __init__(self, cold=0, codes=()):
        self.cold, self.codes = cold, list(codes)
        self.requests = []

    def __call__(self, url, body, headers, timeout):
        self.requests.append((url, body, dict(headers)))
        if self.cold > 0:
            self.cold -= 1
            return 503, {}, b""
        if self.codes:
            return self.codes.pop(0), {}, b""
        key, rid, sealed = decode_request(body)
        out, info = handle_sealed(sealed, key, rid)
        return 200, {"X-Thunkin-Handler-S": str(info["run_s"]), "X-Thunkin-Device": "TestGPU"}, out


def provider(server, **kw):
    kw.setdefault("url", "https://thunkin-test.example.invalid")
    kw.setdefault("environ", TOKEN)
    return ModalProvider(http_post=server, retry_wait_s=0.01, **kw)


def run(j, prov, env, **kw):
    return run_remote(j, prov, max_usd=5.0, poll_s=0.01, timeout_s=30, logs_dir=env / "logs", **kw)


def test_importing_the_adapter_does_not_import_modal():
    assert "modal" not in sys.modules
    importlib.reload(importlib.import_module("thunkin.remote.modal_provider"))
    assert "modal" not in sys.modules


def test_round_trip_only_ciphertext_on_the_wire_and_cold_start_reported(env):
    j, char = job()
    srv = FakeServer(cold=3)
    res = run(j, provider(srv), env)
    out = unpack_layers(res.output("layers").read_bytes(), width=W, height=H)
    assert all(np.array_equal(out["character"][f], char[f]) for f in char)
    assert len(srv.requests) == 4
    url, body, headers = srv.requests[-1]
    assert url == "https://thunkin-test.example.invalid/v1/jobs"
    assert headers["Modal-Key"] == "wk-test" and headers["Modal-Secret"] == "ws-test"
    key, rid, sealed = decode_request(body)
    # the body is magic | key | request id | ciphertext; nothing else is in clear
    assert body.endswith(sealed) and len(body) == len(sealed) + 6 + 32 + 1 + len(rid)
    markers = secret_markers(key.reveal())
    assert [m for m in markers[:5] if m in sealed] == []
    for v in headers.values():
        assert key.reveal() not in v.encode() and key.reveal().hex() not in v
    assert "identity_layer" not in str(headers) and PROMPT not in str(headers)
    assert unpack_job(open_sealed(key, sealed, direction="job", request_id=rid)).task == (
        "identity_layer"
    )
    t = res.timings
    assert t["cold_start_s"] is not None and t["cold_start_s"] > 0
    assert t["queue_s"] >= t["cold_start_s"] and t["run_s"] is not None
    # the device comes from the sealed (authenticated) result, not the cleartext header
    assert res.cost_usd > 0 and res.entry.meta["device"] == "cpu"
    assert "not a bill" in res.entry.meta["cost_source"]


def test_tampered_response_fails_closed(env):
    j, _ = job()
    srv = FakeServer()

    def tamper(url, body, headers, timeout):
        code, h, out = srv(url, body, headers, timeout)
        return code, h, out[:-1] + bytes([out[-1] ^ 1])

    with pytest.raises(RemoteJobFailed, match="failed authentication"):
        run(j, provider(tamper), env)


def test_http_errors_map_to_transient_or_permanent(env):
    j, _ = job()
    srv = FakeServer(codes=[500, 502])
    res = run(j, provider(srv), env, retries=2)
    assert res.attempts == 3
    srv = FakeServer(codes=[401])
    with pytest.raises(RemoteJobFailed, match="proxy token was refused") as ei:
        run(RemoteJob("echo_bytes", "none", {"a": b"1"}), provider(srv), env, retries=3)
    assert not ei.value.transient and len(srv.requests) == 1
    srv = FakeServer(codes=[400])
    with pytest.raises(RemoteJobFailed, match="rejected the request"):
        run(RemoteJob("echo_bytes", "none", {"a": b"2"}), provider(srv), env)


def test_no_container_within_the_cold_start_limit_is_transient(env):
    j, _ = job()
    srv = FakeServer(cold=10**6)
    with pytest.raises(RemoteJobFailed, match="no container ready"):
        run(j, provider(srv, cold_start_max_s=0.05), env, retries=0)


def test_cancel_drops_the_result():
    srv = FakeServer(cold=10**6)
    from thunkin.remote.crypto import JobKey, seal
    from thunkin.remote.job import pack_job
    from thunkin.remote.provider import SealedJob

    k, rid = JobKey.generate(), "abcdefgh12345678"
    p = provider(srv)
    sealed = seal(k, pack_job(RemoteJob("echo_bytes", "none")), direction="job", request_id=rid)
    h = p.submit(SealedJob(rid, sealed, k))
    p.cancel(h)
    st = p.status(h)
    assert st.state == "failed" and "cancelled" in st.message
    h.data["st"]["thread"].join(5)
    assert not h.data["st"]["thread"].is_alive()


def test_credentials_and_url_rules(monkeypatch):
    p = ModalProvider(url="https://x.example.invalid", environ={})
    with pytest.raises(BackendUnavailable, match=S.ENV_PROXY_TOKEN_ID):
        p._auth_headers()
    with pytest.raises(BackendUnavailable, match="non-HTTPS"):
        ModalProvider(url="http://x.example.invalid", environ=TOKEN).server_url()
    # without a URL the deployed server is looked up with the (mocked) modal client
    calls = []

    class Srv:
        @staticmethod
        def from_name(app, name):
            calls.append((app, name))
            return types.SimpleNamespace(get_url=lambda: "https://looked-up.example.invalid/")

    fake_modal = types.SimpleNamespace(Server=Srv)
    p = ModalProvider(environ=TOKEN, modal_module=fake_modal)
    assert p.server_url() == "https://looked-up.example.invalid"
    assert calls == [(S.APP_NAME, S.SERVER_NAME)]
    assert "not ready" in readiness({})
    assert "configured" in readiness({**TOKEN, S.ENV_URL: "https://x"})


def test_estimate_uses_eu_region_pricing():
    j, _ = job()
    est = ModalProvider(environ={}).estimate(j)
    rate = (
        S.GPU_USD_PER_S[S.GPU]
        + S.CPU_USD_PER_CORE_S * S.CPU_CORES
        + S.MEMORY_USD_PER_GIB_S * S.MEMORY_MIB / 1024
    ) * 1.15
    assert est.usd == pytest.approx(est.seconds * rate, rel=1e-4)
    assert "x1.15" in est.detail and "assumed" in est.detail


# ---- the deployment definition, with `modal` mocked ---------------------------------------------


class _Recorder:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def method(*a, **kw):
            self.calls.append((name, a, kw))
            return self

        return method


def test_modal_app_pins_eu_regions_and_uses_a_server(monkeypatch):
    server_kwargs = {}
    image = _Recorder()

    class App:
        def __init__(self, name):
            self.name = name

        def server(self, **kw):
            server_kwargs.update(kw)
            return lambda cls: cls

        def function(self, *a, **kw):  # pragma: no cover - must not be used
            raise AssertionError("the handler must not be a Modal Function")

    fake = types.ModuleType("modal")
    fake.App = App
    fake.Image = types.SimpleNamespace(debian_slim=lambda **kw: image)
    fake.enter = lambda **kw: lambda f: f
    fake.exit = lambda **kw: lambda f: f
    monkeypatch.setitem(sys.modules, "modal", fake)
    sys.modules.pop("thunkin.remote.modal_app", None)
    mod = importlib.import_module("thunkin.remote.modal_app")
    try:
        assert mod.app.name == S.APP_NAME
        assert server_kwargs["compute_region"] == "eu"
        assert server_kwargs["routing_region"] == "eu-west"
        assert server_kwargs["unauthenticated"] is False
        assert server_kwargs["gpu"] == S.GPU and server_kwargs["port"] == S.PORT
        assert server_kwargs["max_concurrency"] == 1 and server_kwargs["max_containers"] >= 1
        assert server_kwargs["name"] == S.SERVER_NAME
        names = [c[0] for c in image.calls]
        assert names == ["uv_pip_install", "env", "add_local_python_source"]
        assert "cryptography>=42" in image.calls[0][1]
        assert image.calls[2][1] == ("thunkin",)
    finally:
        sys.modules.pop("thunkin.remote.modal_app", None)


# ---- the real handler process on loopback -------------------------------------------------


def test_adapter_against_the_real_handler_on_loopback(env):
    from thunkin.remote.server import make_server

    srv = make_server("127.0.0.1", 0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        p = ModalProvider(url=url, environ=TOKEN, allow_insecure_localhost=True)
        j, char = job()
        res = run(j, p, env)
        out = unpack_layers(res.output("layers").read_bytes(), width=W, height=H)
        assert all(np.array_equal(out["character"][f], char[f]) for f in char)
        assert res.timings["run_s"] is not None
        # a garbage or tampered body is refused without detail
        import urllib.request

        req = urllib.request.Request(url + "/v1/jobs", data=b"THKRQ1" + b"\0" * 60, method="POST")
        with pytest.raises(urllib.error.HTTPError) as ei:
            urllib.request.urlopen(req, timeout=10)
        assert ei.value.code == 400 and ei.value.read() == b"request rejected"
        with urllib.request.urlopen(url + "/healthz", timeout=10) as r:
            assert r.read() == b"ok"
    finally:
        srv.shutdown()
        srv.server_close()


def test_wrong_key_on_the_wire_is_rejected():
    from thunkin.remote.crypto import JobKey, seal
    from thunkin.remote.handler import encode_request
    from thunkin.remote.job import pack_job

    k, rid = JobKey.generate(), "abcdefgh12345678"
    sealed = seal(k, pack_job(RemoteJob("echo_bytes", "none")), direction="job", request_id=rid)
    key2, rid2, s2 = decode_request(encode_request(JobKey.generate(), rid, sealed))
    with pytest.raises(SealError):
        handle_sealed(s2, key2, rid2)
