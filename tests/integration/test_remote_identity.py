"""WP-10: the identity round trip through `thunkin run` reproduces the local composite exactly.

F04 (character plus shadow) is run once with the local `affine` transform at scale 1.0 (edit
e001) and once with `remote_identity` on the fake provider (edit e002), in the same project, so
segmentation and plate are shared. Pack -> seal -> submit -> fetch -> open -> unpack ->
composite -> render must give bit-identical transformed layers and composites. A third run
shows the cache: nothing is resubmitted.
"""

import json

import numpy as np
from PIL import Image
from remote_helpers import scan, secret_markers
from typer.testing import CliRunner

from thunkin.cli import app
from thunkin.fixtures.export import read_gt_json
from thunkin.io.project import Project
from thunkin.pipeline.state import StageState


def clicks(gt_dir):
    args = []
    for doc in read_gt_json(gt_dir, "prompts").values():
        for p in doc["character"]:
            flag = "--click" if p["label"] else "--exclude-click"
            args += [flag, f"{p['frame']}:{p['x']}:{p['y']}"]
        for p in doc.get("shadow", []):
            args += ["--shadow-click", f"{p['frame']}:{p['x']}:{p['y']}"]
    return args


def run(clip, proj, *args):
    res = CliRunner().invoke(
        app,
        ["run", str(clip), str(proj), "--backends", "segment=colorkey", "--scale", "1.0",
         "--feather-px", "1", "--no-compare", *args],
        catch_exceptions=False,
    )  # fmt: skip
    assert res.exit_code == 0, res.output
    return res


def frames(directory):
    return {p.name: np.array(Image.open(p)) for p in sorted(directory.glob("*.png"))}


def test_remote_identity_reproduces_the_local_composite_bit_for_bit(
    fixture_set, tmp_path, monkeypatch
):
    monkeypatch.setenv("THUNKIN_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("THUNKIN_CONFIG", str(tmp_path / "no-config.json"))
    clip, gt = fixture_set.video("F04"), fixture_set.gt_dir("F04")
    proj_dir = tmp_path / "p"
    args = clicks(gt)
    run(clip, proj_dir, *args, "--edit", "e001")
    run(
        clip, proj_dir, *args, "--edit", "e002", "--backends",
        "segment=colorkey,transform=remote_identity", "--remote-provider", "fake",
        "--max-usd", "0.5",
    )  # fmt: skip
    proj = Project.open(proj_dir)
    executed = StageState(proj).last_run()["executed"]
    assert not any(s.startswith(("segment", "plate")) for s in executed)
    sid = proj.shot_ids()[0]
    assert proj.masks_dir(sid, "c1", "shadow").is_dir()

    for kind in ("character", "shadow"):
        a = frames(proj.transformed_dir(sid, "c1", "e001", kind))
        b = frames(proj.transformed_dir(sid, "c1", "e002", kind))
        assert a.keys() == b.keys() and len(a) > 0
        assert all(np.array_equal(a[k], b[k]) for k in a), kind
    shadow_px = sum(int(v[..., 3].astype(bool).sum()) for v in a.values())
    assert shadow_px > 0  # the shadow kind really went through the round trip
    ca = frames(proj.composite_dir(sid, "c1", "e001"))
    cb = frames(proj.composite_dir(sid, "c1", "e002"))
    assert ca.keys() == cb.keys() and all(np.array_equal(ca[k], cb[k]) for k in ca)
    assert proj.output_path("e002").is_file()

    log = json.loads((proj.logs_dir / "transform.json").read_text())
    remote = log["remote"]
    assert log["backend"] == "remote_identity" and remote["provider"] == "fake"
    assert not remote["cached"] and remote["timings"]["upload_bytes"] > 0
    h = remote["job_hash"]
    assert json.loads((proj.logs_dir / "remote.json").read_text())["entries"][h]["cached"] is False
    # only crops went out: the upload is far smaller than the shot's full frames as PNG
    n = len(ca)
    full_png = sum(p.stat().st_size for p in sorted(proj.frames_dir.glob("*.png"))[:n])
    assert remote["timings"]["upload_bytes"] < full_png / 3
    # nothing on the provider side or in the logs and cache metadata is plaintext image data
    markers = secret_markers()
    assert scan([tmp_path / "cache" / "remote-fake"], markers) == []
    assert scan([proj.logs_dir, tmp_path / "cache" / "remote" / h / "job.json"], markers) == []

    # same edit again with --force transform: the job is served from the cache
    run(
        clip, proj_dir, *args, "--edit", "e002", "--backends",
        "segment=colorkey,transform=remote_identity", "--remote-provider", "fake",
        "--force", "transform",
    )  # fmt: skip
    log = json.loads((proj.logs_dir / "transform.json").read_text())
    assert log["remote"]["cached"] and log["remote"]["job_hash"] == h
    submitted = list((tmp_path / "cache" / "remote-fake").iterdir())
    assert len(submitted) == 1  # one submission in total


def test_remote_identity_refuses_a_scale_and_a_missing_provider(fixture_set, tmp_path, monkeypatch):
    monkeypatch.setenv("THUNKIN_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("THUNKIN_CONFIG", str(tmp_path / "no-config.json"))
    monkeypatch.delenv("THUNKIN_REMOTE_PROVIDER", raising=False)
    clip, gt = fixture_set.video("F01"), fixture_set.gt_dir("F01")
    base = ["run", str(clip), str(tmp_path / "p"), "--feather-px", "1", "--no-compare", *clicks(gt)]
    be = ["--backends", "segment=colorkey,transform=remote_identity"]
    res = CliRunner().invoke(app, [*base, *be, "--scale", "1.4", "--remote-provider", "fake"])
    assert res.exit_code == 1 and "--scale 1.0" in res.output
    res = CliRunner().invoke(app, [*base, *be, "--scale", "1.0"])
    assert res.exit_code == 1 and "no remote provider chosen" in res.output
    assert not (tmp_path / "cache" / "remote-fake").exists()
