"""WP-10: `thunkin remote ...` commands and the remote config."""

import json

import pytest
from remote_helpers import make_layers
from typer.testing import CliRunner

from thunkin.cli import app
from thunkin.errors import UserInputError
from thunkin.remote.config import DEFAULT_MAX_USD, RemoteConfig
from thunkin.remote.payload import pack_layers


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("THUNKIN_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("THUNKIN_CONFIG", str(tmp_path / "config.json"))
    for k in ("THUNKIN_REMOTE_PROVIDER", "THUNKIN_MAX_USD", "MODAL_PROXY_TOKEN_ID"):
        monkeypatch.delenv(k, raising=False)
    char, shad = make_layers(shadow=True)
    (tmp_path / "layers.zip").write_bytes(pack_layers(char, shad))
    spec = {
        "task": "identity_layer",
        "model_ref": "none",
        "inputs": {"layers": {"path": "layers.zip"}},
        "units": len(char),
    }
    (tmp_path / "job.json").write_text(json.dumps(spec))
    return tmp_path


def cli(*args, code=0):
    res = CliRunner().invoke(app, list(args), catch_exceptions=False)
    assert res.exit_code == code, res.output
    return res.output


def test_providers_lists_both_without_network(env):
    out = cli("remote", "providers")
    assert "fake" in out and "modal" in out and "eu-west" in out and "not ready" in out
    assert f"${DEFAULT_MAX_USD:.2f}" in out


def test_estimate_run_status_and_cache(env):
    out = cli("remote", "estimate", str(env / "job.json"), "--provider", "fake")
    h = out.split()[1]
    assert len(h) == 64 and "within the limit" in out
    out = cli("remote", "estimate", str(env / "job.json"), "--provider", "fake", "--max-usd", "0")
    assert "OVER THE LIMIT" in out
    cli("remote", "status", h, code=1)
    out = cli("remote", "run", str(env / "job.json"), "--provider", "fake")
    assert f"job {h} done" in out and "upload_bytes" in out
    out = cli("remote", "run", str(env / "job.json"), "--provider", "fake")
    assert "cached, not resubmitted" in out
    out = cli("remote", "status", h)
    assert "done (cached)" in out and "provider fake" in out
    assert h in cli("remote", "cache", "list")
    assert "already in the cache" in cli(
        "remote", "estimate", str(env / "job.json"), "--provider", "fake"
    )
    assert "removed 1" in cli("remote", "cache", "clear", h, "--yes")
    assert "no cached results" in cli("remote", "cache", "list")


def test_run_refuses_over_the_cap_and_without_provider(env):
    out = CliRunner().invoke(
        app, ["remote", "run", str(env / "job.json"), "--provider", "fake", "--max-usd", "0"]
    )
    assert out.exit_code == 1 and "limit" in out.output
    out = CliRunner().invoke(app, ["remote", "run", str(env / "job.json")])
    assert out.exit_code == 1 and "--provider" in out.output


def test_config_file_env_and_flags(env, monkeypatch):
    (env / "config.json").write_text(json.dumps({"remote": {"provider": "fake", "max_usd": 0.5}}))
    cfg = RemoteConfig.load()
    assert cfg.provider == "fake" and cfg.max_usd == 0.5
    monkeypatch.setenv("THUNKIN_MAX_USD", "0.75")
    assert RemoteConfig.load().max_usd == 0.75
    assert RemoteConfig.load(max_usd=3).max_usd == 3
    with pytest.raises(UserInputError):
        RemoteConfig.load(max_usd=-1)
    monkeypatch.setenv("THUNKIN_REMOTE_PROVIDER", "modal")
    assert RemoteConfig.load().provider == "modal"
