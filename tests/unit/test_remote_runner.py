"""WP-10: run_remote with the fake provider: cache, cost cap, retry, timeout, cancel, privacy."""

import json
import logging

import numpy as np
import pytest
from remote_helpers import PROMPT, H, W, make_layers, scan, secret_markers

from thunkin.errors import UserInputError
from thunkin.remote.cache import ResultCache
from thunkin.remote.crypto import JobKey
from thunkin.remote.fake import FakeProvider
from thunkin.remote.job import RemoteJob
from thunkin.remote.payload import pack_layers, unpack_layers
from thunkin.remote.provider import RemoteJobFailed, RemoteTimeout
from thunkin.remote.runner import run_remote


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("THUNKIN_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("THUNKIN_CONFIG", raising=False)
    return tmp_path


def identity_job(seed=0, prompt=PROMPT):
    char, shad = make_layers(shadow=True)
    data = pack_layers(char, shad)
    # the prompt rides along as a JSON input and a param, as a regeneration job's would
    return (
        RemoteJob(
            "identity_layer", "none", {"layers": data, "prompt": prompt},
            params={"prompt": prompt}, seed=seed, units=len(char),
        ),
        char,
        shad,
    )  # fmt: skip


class KeySpy:
    """Wraps a provider and remembers every key it was handed (to scan for it later)."""

    def __init__(self, inner, *, swap_key=False):
        self.inner, self.name, self.keys, self.swap_key = inner, inner.name, [], swap_key

    def estimate(self, job):
        return self.inner.estimate(job)

    def submit(self, sealed):
        self.keys.append(sealed.key.reveal())
        if self.swap_key:
            sealed.key = JobKey.generate()
        return self.inner.submit(sealed)

    def status(self, h):
        return self.inner.status(h)

    def fetch(self, h, d):
        return self.inner.fetch(h, d)

    def cancel(self, h):
        return self.inner.cancel(h)


def run(job, prov, env, **kw):
    kw.setdefault("max_usd", 1.0)
    kw.setdefault("poll_s", 0.02)
    kw.setdefault("timeout_s", 60)
    return run_remote(job, prov, logs_dir=env / "logs", **kw)


def test_identity_round_trip_cache_and_logs(env):
    job, char, shad = identity_job()
    prov = FakeProvider(remote_root=env / "remote", delay_s=0.05, startup_s=0.05)
    seen = []
    res = run(job, prov, env, on_progress=lambda st: seen.append(st.state))
    assert not res.cached and prov.submissions == 1 and res.attempts == 1
    assert "running" in seen and seen[-1] == "done"
    out = unpack_layers(res.output("layers").read_bytes(), width=W, height=H)
    for f in char:
        assert np.array_equal(out["character"][f], char[f])
        assert np.array_equal(out["shadow"][f], shad[f])
    t = res.timings
    assert t["queue_s"] >= 0.04 and t["run_s"] >= 0.04 and t["upload_bytes"] > 0
    assert res.cost_usd is not None and res.cost_usd > 0
    entry = ResultCache().get(res.hash)
    assert entry is not None and entry.path.parent == env / "cache" / "remote"
    assert entry.meta["provider"] == "fake" and entry.meta["param_names"] == ["prompt"]
    log = json.loads((env / "logs" / "remote.json").read_text())
    assert log["entries"][res.hash]["cached"] is False
    # a cache hit is never resubmitted and costs nothing
    again = run(job, prov, env)
    assert again.cached and prov.submissions == 1 and again.cost_usd == 0.0
    assert json.loads((env / "logs" / "remote.json").read_text())["entries"][res.hash]["cached"]
    # a different seed is a different job
    run(identity_job(seed=1)[0], prov, env)
    assert prov.submissions == 2


def test_cost_cap_refuses_before_anything_is_sent(env):
    job, *_ = identity_job()
    prov = FakeProvider(remote_root=env / "remote", usd_per_s=10.0)
    with pytest.raises(UserInputError, match="above the \\$0.10 limit"):
        run(job, prov, env, max_usd=0.10)
    assert prov.submissions == 0 and not (env / "remote").exists()
    assert ResultCache().entries() == []


def test_transient_failures_are_retried_then_succeed(env):
    job, *_ = identity_job()
    prov = FakeProvider(remote_root=env / "remote", mode="transient", fail_times=2)
    res = run(job, prov, env, retries=2)
    assert prov.submissions == 3 and res.attempts == 3
    assert len(ResultCache().get(res.hash).meta["warnings"]) == 2


def test_retries_are_bounded(env):
    job, *_ = identity_job()
    prov = FakeProvider(remote_root=env / "remote", mode="transient", fail_times=99)
    with pytest.raises(RemoteJobFailed) as ei:
        run(job, prov, env, retries=1)
    assert prov.submissions == 2 and ei.value.transient
    assert ResultCache().entries() == []


def test_permanent_failure_is_not_retried(env):
    job, *_ = identity_job()
    prov = FakeProvider(remote_root=env / "remote", mode="error")
    with pytest.raises(RemoteJobFailed, match="simulated"):
        run(job, prov, env, retries=3)
    assert prov.submissions == 1


def test_crashed_worker_counts_as_transient(env):
    job, *_ = identity_job()
    prov = FakeProvider(remote_root=env / "remote", mode="crash")
    with pytest.raises(RemoteJobFailed, match="exited"):
        run(job, prov, env, retries=1)
    assert prov.submissions == 2


def test_timeout_cancels(env):
    job, *_ = identity_job()
    prov = FakeProvider(remote_root=env / "remote", mode="hang")
    with pytest.raises(RemoteTimeout):
        run(job, prov, env, timeout_s=0.5)
    assert len(prov.cancelled) == 1
    assert all(p.poll() is not None for p in prov._procs.values())  # worker killed
    assert ResultCache().entries() == []
    assert not list((env / "cache" / "remote" / "inflight").glob("*.json"))


def test_ctrl_c_cancels_and_propagates(env):
    job, *_ = identity_job()
    prov = FakeProvider(remote_root=env / "remote", mode="hang")

    def interrupt(st):
        if st.state == "running":
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run(job, prov, env, on_progress=interrupt)
    assert len(prov.cancelled) == 1
    assert all(p.poll() is not None for p in prov._procs.values())
    assert ResultCache().entries() == []


def test_tampered_result_fails_closed_and_is_not_cached(env):
    job, *_ = identity_job()
    prov = FakeProvider(remote_root=env / "remote", mode="tamper")
    with pytest.raises(RemoteJobFailed, match="failed authentication"):
        run(job, prov, env)
    assert ResultCache().entries() == []
    assert not [p for p in (env / "cache" / "remote").iterdir() if p.name.startswith(".")]


def test_wrong_key_at_the_handler_fails_closed(env):
    job, *_ = identity_job()
    spy = KeySpy(FakeProvider(remote_root=env / "remote"), swap_key=True)
    with pytest.raises(RemoteJobFailed, match="payload rejected"):
        run(job, spy, env, retries=2)
    assert spy.inner.submissions == 1  # an auth failure is not retried
    assert not list((env / "remote").rglob("result.sealed"))


def test_nothing_on_the_provider_side_in_cache_metadata_or_logs_is_plaintext(env, caplog):
    caplog.set_level(logging.DEBUG)
    job, *_ = identity_job()
    spy = KeySpy(FakeProvider(remote_root=env / "remote", delay_s=0.02))
    res = run(job, spy, env)
    run(job, spy, env)  # and a cache hit
    assert len(spy.keys) == 1
    markers = secret_markers(spy.keys[0])
    remote_files = list((env / "remote").rglob("*"))
    assert any(p.name == "payload.sealed" for p in remote_files)
    assert any(p.name == "result.sealed" for p in remote_files)
    assert scan([env / "remote"], markers) == []
    assert scan([res.entry.path / "job.json", env / "logs"], markers) == []
    assert not list((env / "cache" / "remote").glob("**/*.sealed"))  # ciphertext not kept
    text = caplog.text.encode()
    assert [m for m in markers if m in text] == []
    # the key never reached the worker through argv or the environment
    for p in spy.inner._procs.values():
        assert all(spy.keys[0].hex() not in str(a) for a in p.args)
    # and the plaintext really is in the job: the scan would have found it
    from thunkin.remote.job import pack_job

    assert any(m in pack_job(job) for m in markers)
