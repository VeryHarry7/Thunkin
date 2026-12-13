"""Render stage: edited shots from the composite, the rest from source, original audio muxed."""

import wave

import cv2
import numpy as np
from PIL import Image
from typer.testing import CliRunner

from thunkin.cli import app
from thunkin.io import ffmpeg
from thunkin.io.frames import frame_name
from thunkin.io.project import Project
from thunkin.render.render import render_edit, side_by_side
from thunkin.transform.run import scale_operation, write_edit
from thunkin.types import ShotSpan

W, H, N, FPS = 96, 64, 36, 24.0
SHOT = (10, 25)


def _tiny_project(tmp_path):
    """36 frames, 1.5 s, with a 1.5 s sine track; one shot (10..25) with a fake composite."""
    frames = tmp_path / "f"
    frames.mkdir()
    rng = np.random.default_rng(1)
    for i in range(N):
        img = np.zeros((H, W, 3), np.uint8)
        img[:] = (40 + 5 * i, 90, 200 - 4 * i)
        img[::8] = 255
        img += rng.integers(0, 3, img.shape, dtype=np.uint8)
        Image.fromarray(img).save(frames / frame_name(i))
    wav = tmp_path / "a.wav"
    t = np.arange(int(48000 * N / FPS)) / 48000
    pcm = (8000 * np.sin(2 * np.pi * 440 * t)).astype("<i2")
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(pcm.tobytes())
    clip = tmp_path / "clip.mp4"
    ffmpeg.encode(frames, clip, FPS, audio_path=wav)
    proj = Project.create(clip, tmp_path / "proj")
    proj.add_shot(ShotSpan("s001", *SHOT), characters=["c1"])
    write_edit(proj, "s001", "c1", "e001", [scale_operation(1.0)])
    span = proj.shot("s001")
    src = dict(proj.frames(span).iter())
    proj.write_frames(
        proj.composite_dir("s001", "c1", "e001"), span, {i: 255 - f for i, f in src.items()}
    )
    return clip, proj, src


def _audio_seconds(video, tmp_path):
    out = tmp_path / "audio_out.wav"
    ffmpeg.extract_audio(video, out)
    with wave.open(str(out)) as w:
        return w.getnframes() / w.getframerate()


def test_render_plays_with_audio_in_sync_and_provenance(tmp_path):
    clip, proj, src = _tiny_project(tmp_path)
    assert proj.audio_path is not None
    res = render_edit(proj, "e001")
    assert res.output == proj.output_path("e001") and res.compare is None
    assert res.edited_frames == 16 and res.total_frames == N
    info, orig = ffmpeg.probe(res.output), ffmpeg.probe(clip)
    assert info.has_audio and (info.width, info.height) == (W, H) and info.fps == FPS
    assert abs(info.duration_s - orig.duration_s) < 0.1
    assert abs(_audio_seconds(res.output, tmp_path) - N / FPS) < 0.1
    assert ffmpeg.read_metadata(res.output)["comment"] == ffmpeg.PROVENANCE_COMMENT
    # frames: edited shot shows the composite (inverted), the rest the source
    got = tmp_path / "got"
    assert ffmpeg.extract_frames(res.output, got) == N
    for i in (0, 9, 10, 17, 25, 26, 35):
        f = np.array(Image.open(got / frame_name(i)).convert("RGB")).astype(int)
        want = 255 - src[i] if SHOT[0] <= i <= SHOT[1] else None
        ref = want if want is not None else np.array(Image.open(proj.frame_path(i))).astype(int)
        assert np.abs(f - ref).mean() < 6, i


def test_render_compare_and_cli(tmp_path):
    clip, proj, _ = _tiny_project(tmp_path)
    r = CliRunner().invoke(app, ["render", str(proj.root), "--edit", "e001", "--compare"])
    assert r.exit_code == 0, r.output
    out, cmp_ = proj.output_path("e001"), proj.output_path("e001", compare=True)
    assert out.is_file() and cmp_.is_file()
    info = ffmpeg.probe(cmp_)
    assert (info.width, info.height) == (2 * W + 2, H)  # 2W + 1 px divider, padded to even
    assert info.has_audio and abs(info.duration_s - ffmpeg.probe(clip).duration_s) < 0.1
    assert ffmpeg.read_metadata(cmp_)["comment"] == ffmpeg.PROVENANCE_COMMENT
    assert not list(proj.output_dir.glob(".render_*"))  # temp frame directories are removed
    r = CliRunner().invoke(app, ["render", str(proj.root), "--edit", "e404"])
    assert r.exit_code == 1 and "e404" in r.output


def test_side_by_side_divider():
    a = np.zeros((H, W, 3), np.uint8)
    b = np.full((H, W, 3), 100, np.uint8)
    out = side_by_side(a, b)
    assert out.shape == (H, 2 * W + 1, 3)
    assert (out[:, W] == 255).all()  # 1 px divider
    assert (out[H - 4 :, :W] == 0).all() and (out[H - 4 :, W + 1 :] == 100).all()
    assert cv2.countNonZero(cv2.cvtColor(out[:20, :W], cv2.COLOR_RGB2GRAY)) > 0  # label drawn
