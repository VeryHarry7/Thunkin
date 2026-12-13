"""WP-07 units: input rules (PRD 6.1), option parsing, first-run message, stage state."""

import subprocess

import pytest
from PIL import Image
from typer.testing import CliRunner

from thunkin.cli import app
from thunkin.errors import UserInputError
from thunkin.io import ffmpeg
from thunkin.io.project import Project, fit_size
from thunkin.pipeline import runner
from thunkin.pipeline.firstrun import first_run_marker, first_run_message_due
from thunkin.pipeline.state import StageState, token


def _lavfi(out, size, rate, seconds):
    cmd = [
        ffmpeg.ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", "-f", "lavfi", "-i",
        f"testsrc=size={size}:rate={rate}:duration={seconds}", "-pix_fmt", "yuv420p", str(out),
    ]  # fmt: skip
    subprocess.run(cmd, check=True, capture_output=True)
    return out


# ---- PRD 6.1 input rules -------------------------------------------------------------------


def test_clip_over_60_seconds_is_refused_before_decoding(tmp_path):
    clip = _lavfi(tmp_path / "long.mp4", "64x48", 2, 62)
    res = CliRunner().invoke(app, ["init", str(clip), str(tmp_path / "p")])
    assert res.exit_code == 1
    assert "62" in res.output and "up to 60 s" in res.output and "ffmpeg -i" in res.output
    assert not (tmp_path / "p").exists()


def test_clip_of_exactly_60_seconds_is_accepted(tmp_path):
    clip = _lavfi(tmp_path / "ok.mp4", "32x24", 2, 60)
    proj = Project.create(clip, tmp_path / "p")
    assert proj.frame_count == 120


def test_directory_of_frames_needs_fps_and_sorts_naturally(tiny_video, tmp_path):
    frames = tmp_path / "frames"
    frames.mkdir()
    for n, shade in ((2, 20), (10, 40), (1, 60)):  # natural order: 1, 2, 10
        Image.new("RGB", (32, 24), (shade, 0, 0)).save(frames / f"f{n}.png")
    res = CliRunner().invoke(app, ["init", str(frames), str(tmp_path / "p")])
    assert res.exit_code == 1 and "--fps" in res.output
    res = CliRunner().invoke(app, ["init", str(frames), str(tmp_path / "p"), "--fps", "12"])
    assert res.exit_code == 0, res.output
    proj = Project.open(tmp_path / "p")
    assert (proj.frame_count, proj.fps, proj.manifest["source"]["has_audio"]) == (3, 12.0, False)
    reds = [Image.open(proj.frame_path(i)).getpixel((0, 0))[0] for i in range(3)]
    assert reds == [60, 20, 40]


def test_directory_with_mixed_sizes_and_fps_for_video_are_errors(tiny_video, tmp_path):
    frames = tmp_path / "frames"
    frames.mkdir()
    Image.new("RGB", (32, 24)).save(frames / "a.png")
    Image.new("RGB", (30, 24)).save(frames / "b.png")
    with pytest.raises(UserInputError, match="same size"):
        Project.create(frames, tmp_path / "p", fps=24)
    with pytest.raises(UserInputError, match="only applies to a directory"):
        Project.create(tiny_video, tmp_path / "q", fps=24)
    (tmp_path / "empty").mkdir()
    with pytest.raises(UserInputError, match="no .png"):
        Project.create(tmp_path / "empty", tmp_path / "r", fps=24)


def test_fit_size():
    assert fit_size(1920, 1080) == (None, [])
    assert fit_size(640, 360) == (None, [])
    (size, warns) = fit_size(3840, 2160)
    assert size == (1920, 1080) and "downscaled to 1920x1080" in warns[0]
    (size, _) = fit_size(1100, 1960)  # portrait: long side limit 1920
    assert size[1] <= 1920 and size[0] <= 1080
    assert fit_size(1920, 1080, 0.5)[0] == (960, 540) and fit_size(1920, 1080, 0.5)[1] == []


def test_oversize_video_is_downscaled_with_a_warning(tmp_path):
    clip = _lavfi(tmp_path / "big.mp4", "2400x1350", 2, 1)
    res = CliRunner().invoke(app, ["init", str(clip), str(tmp_path / "p")])
    assert res.exit_code == 0, res.output
    assert "above the 1920x1080 limit" in res.output and "1920x1080 @" in res.output
    assert (Project.open(tmp_path / "p").width, Project.open(tmp_path / "p").height) == (1920, 1080)


def test_missing_ffmpeg_message(tiny_video, tmp_path, monkeypatch):
    import shutil
    import sys

    ffmpeg.ffmpeg_exe.cache_clear()
    monkeypatch.setattr(shutil, "which", lambda *_: None)
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", None)
    try:
        res = CliRunner().invoke(app, ["init", str(tiny_video), str(tmp_path / "p")])
    finally:
        ffmpeg.ffmpeg_exe.cache_clear()
    assert res.exit_code == 1 and "ffmpeg not found" in res.output and "apt install" in res.output


# ---- first-run message -----------------------------------------------------------------------


def test_first_run_message_shown_once(tiny_video, tmp_path, monkeypatch):
    monkeypatch.setenv("THUNKIN_CACHE", str(tmp_path / "cache"))
    assert not first_run_marker().exists()
    first = CliRunner().invoke(app, ["init", str(tiny_video), str(tmp_path / "p1")])
    assert "rights to" in first.output and "never downloads" in first.output
    assert first_run_marker() == tmp_path / "cache" / "first_run" and first_run_marker().is_file()
    second = CliRunner().invoke(app, ["init", str(tiny_video), str(tmp_path / "p2")])
    assert "rights to" not in second.output and second.exit_code == 0
    assert first_run_message_due() is None


# ---- option parsing --------------------------------------------------------------------------


def test_click_and_anchor_parsing():
    p = runner.parse_click("36:410:300")
    assert (p.frame, p.x, p.y, p.label) == (36, 410, 300, 1)
    assert runner.parse_occluder_click("o1:40:200:650")[0] == "o1"
    assert runner.parse_anchor("feet") == ("feet", None)
    assert runner.parse_anchor("point:12:300:402") == ("point", [300.0, 402.0])
    assert runner.parse_backends("segment=colorkey,plate=median+telea") == {
        "segment": "colorkey",
        "plate": "median+telea",
    }
    for bad in ("36:410", "a:b:c", "36:410:300:1"):
        with pytest.raises(UserInputError, match="FRAME:X:Y"):
            runner.parse_click(bad)
    with pytest.raises(UserInputError, match="point:FRAME:X:Y"):
        runner.parse_anchor("middle")
    with pytest.raises(UserInputError, match="--backends"):
        runner.parse_backends("segmentation=x")


def test_segment_backend_default_falls_back_with_warning(monkeypatch):
    name, warns = runner.resolve_segment_backend("colorkey")
    assert (name, warns) == ("colorkey", [])
    monkeypatch.setattr(runner.importlib.util, "find_spec", lambda n: None)
    name, warns = runner.resolve_segment_backend(None)
    assert name == "colorkey" and "sam2 is not available" in warns[0]
    assert "segment-ml" in warns[0] and "unreliable on real footage" in warns[0]


def test_user_mistakes_are_clear_errors(tiny_video, tmp_path):
    base = ["run", str(tiny_video), str(tmp_path / "p"), "--backends", "segment=colorkey"]
    cases = [
        (["--scale", "9", "--click", "1:5:5"], "between 0.25 and 3"),
        (["--scale", "1.4", "--click", "1:5:5", "--force", "nope"], "--force must be"),
        (["--scale", "1.4", "--click", "1:500:5"], "outside the 64x48 frame"),
        (["--scale", "1.4", "--click", "99:5:5"], "frames 0 to 23"),
        (["--scale", "1.4"], "no clicks"),
        (["--scale", "1.4", "--click", "1:5"], "FRAME:X:Y"),
        (["--scale", "1.4", "--exclude-click", "1:5:5"], "no --click on the character itself"),
    ]
    for extra, msg in cases:
        res = CliRunner().invoke(app, [*base, *extra])
        assert res.exit_code == 1 and msg in res.output, (extra, res.output)
    res = CliRunner().invoke(app, ["run", str(tmp_path / "nope.mp4"), str(tmp_path / "q"),
                                   "--scale", "1.4", "--click", "1:5:5"])  # fmt: skip
    assert res.exit_code == 1 and "input not found" in res.output
    res = CliRunner().invoke(app, ["status", str(tmp_path / "nowhere")])
    assert res.exit_code == 1 and "not found" in res.output


# ---- stage state -----------------------------------------------------------------------------


def test_stage_state_roundtrip(tiny_video, tmp_path):
    proj = Project.create(tiny_video, tmp_path / "p")
    st = StageState(proj)
    st.begin_run({"scale": 1.4})
    t = token("segment", {"a": 1}, [1, 2])
    assert token("segment", {"a": 1}, [1, 2]) == t != token("segment", {"a": 2}, [1, 2])
    st.record("segment:s000/c1", t, 1.5, ["w"])
    st.note("segment:s000/c1", True)
    st.save()
    again = StageState(proj)
    assert again.is_current("segment:s000/c1", t) and not again.is_current("segment:s000/c1", "x")
    assert again.get("segment:s000/c1")["runs"] == 1
    again.record("segment:s000/c1", t, 1.0, [])
    assert again.get("segment:s000/c1")["runs"] == 2
    assert again.last_run()["executed"] == ["segment:s000/c1"]
    (proj.logs_dir / "stage_state.json").write_text("{not json")
    assert StageState(proj).get("segment:s000/c1") is None  # a damaged file means: re-run
