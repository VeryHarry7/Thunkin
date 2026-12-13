import json
import shutil

import numpy as np
import pytest
from typer.testing import CliRunner

from thunkin import registry
from thunkin.cli import app
from thunkin.errors import BackendUnavailable, ContractError, UserInputError
from thunkin.io import DirFrameSource, Project, atomic_dir, ffmpeg, validate
from thunkin.types import ShotSpan

W, H, N = 64, 48, 24


@pytest.fixture()
def project(tiny_video, tmp_path):
    return Project.create(tiny_video, tmp_path / "proj")


def test_create_layout_and_manifest(project):
    root = project.root
    assert (root / "manifest.json").is_file()
    assert (root / "source" / "frames" / "000000.png").is_file()
    assert (root / "source" / "frames" / f"{N - 1:06d}.png").is_file()
    assert not (root / "source" / "frames" / f"{N:06d}.png").exists()
    for sub in ("shots", "output", "logs"):
        assert (root / sub).is_dir()
    src = project.manifest["source"]
    assert (src["width"], src["height"], src["frame_count"]) == (W, H, N)
    assert src["fps"] == pytest.approx(24.0)
    assert len(src["sha256"]) == 64
    assert src["has_audio"] is False
    assert project.audio_path is None
    assert project.manifest["created_by"].startswith("thunkin ")
    validate("manifest", json.loads((root / "manifest.json").read_text()))


def test_create_refuses_nonempty_dir(tiny_video, tmp_path):
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "x").write_text("hi")
    with pytest.raises(UserInputError):
        Project.create(tiny_video, tmp_path / "p")


def test_reopen_and_shots(project):
    project.add_shot(ShotSpan("s001", 0, 11), camera="static", characters=["c1"])
    project.add_shot(ShotSpan("s002", 12, 23))
    again = Project.open(project.root)
    assert again.shot_ids() == ["s001", "s002"]
    assert again.shot("s002") == ShotSpan("s002", 12, 23)
    assert again.shot_info("s001")["camera"] == "static"
    with pytest.raises(UserInputError):
        again.add_shot(ShotSpan("s003", 20, 99))


def test_frame_source(project):
    project.add_shot(ShotSpan("s002", 12, 23))
    fs = project.frames("s002")
    assert isinstance(fs, DirFrameSource)
    assert len(fs) == 12
    assert fs.frame_range() == ShotSpan("s002", 12, 23)
    f = fs.get(12)
    assert f.shape == (H, W, 3) and f.dtype == np.uint8
    assert not f.flags.writeable
    assert fs.get(12) is f  # cached
    assert [i for i, _ in fs.iter()] == list(range(12, 24))
    with pytest.raises(IndexError):
        fs.get(11)


def _masks(span):
    out = {}
    for i in range(span.start_frame, span.end_frame + 1):
        m = np.zeros((H, W), np.uint8)
        m[i % H : i % H + 5, 10:20] = 255
        out[i] = m
    return out


def test_mask_round_trip(project):
    span = ShotSpan("s001", 0, 11)
    project.add_shot(span)
    masks = _masks(span)
    project.write_masks("s001", "c1", masks)
    project.write_masks("s001", "c1", masks, kind="occluders", occ_id="o1")
    back = project.read_masks("s001", "c1")
    assert set(back) == set(masks)
    assert all(np.array_equal(back[i], masks[i]) for i in masks)
    occ = project.read_masks("s001", "c1", kind="occluders", occ_id="o1")
    assert np.array_equal(occ[3], masks[3])


def test_mask_validation(project):
    span = ShotSpan("s001", 0, 2)
    project.add_shot(span)
    good = _masks(span)
    with pytest.raises(ContractError):  # missing frame
        project.write_masks("s001", "c1", {0: good[0], 1: good[1]})
    bad = dict(good)
    bad[1] = bad[1].copy()
    bad[1][0, 0] = 7
    with pytest.raises(ContractError):  # not 0/255
        project.write_masks("s001", "c1", bad)
    assert not project.masks_dir("s001", "c1").exists()


def test_layer_round_trip_cropped(project):
    span = ShotSpan("s001", 0, 3)
    project.add_shot(span)
    rng = np.random.default_rng(1)
    layers = {}
    for i in range(4):
        lay = np.zeros((H, W, 4), np.uint8)
        if i != 2:  # frame 2 is empty
            lay[10 + i : 30, 5 : 20 + i, :3] = rng.integers(0, 256, (20 - i, 15 + i, 3))
            lay[10 + i : 30, 5 : 20 + i, 3] = 255
        layers[i] = lay
    project.write_layers("s001", "c1", layers)
    ldir = project.layers_dir("s001", "c1")
    index = json.loads((ldir / "index.json").read_text())
    assert index["0"] == [5, 10, 15, 20]
    assert index["2"] == [0, 0, 1, 1]
    for i in range(4):
        assert np.array_equal(project.read_layer("s001", "c1", i), layers[i])
    assert (ldir / "000002.png").is_file()
    assert set(project.read_layers("s001", "c1")) == {0, 1, 2, 3}


def test_full_layer_round_trip(project):
    span = ShotSpan("s001", 0, 2)
    project.add_shot(span)
    rng = np.random.default_rng(2)
    layers = {i: rng.integers(0, 256, (H, W, 4), dtype=np.uint8) for i in range(3)}
    layers[1][:] = 0  # absent character: fully transparent canvas, file still written
    project.write_full_layers("s001", "c1", "e001", layers, kind="shadow")
    d = project.transformed_dir("s001", "c1", "e001", "shadow")
    assert sorted(p.name for p in d.iterdir()) == ["000000.png", "000001.png", "000002.png"]
    back = project.read_full_layers("s001", "c1", "e001", kind="shadow")
    assert all(np.array_equal(back[i], layers[i]) for i in range(3))
    with pytest.raises(ContractError, match="must cover every frame"):
        project.write_full_layers("s001", "c1", "e001", {0: layers[0]})
    with pytest.raises(ContractError, match="expected uint8"):
        project.write_full_layers(
            "s001", "c1", "e002", {i: np.zeros((H, W, 3), np.uint8) for i in range(3)}
        )
    assert not project.transformed_dir("s001", "c1", "e002").exists()
    (d / "000002.png").unlink()
    with pytest.raises(ContractError, match="missing transformed layer"):
        project.read_full_layers("s001", "c1", "e001", kind="shadow")


def test_frames_round_trip(project):
    span = ShotSpan("s001", 0, 1)
    project.add_shot(span)
    frames = {i: np.full((H, W, 3), 10 * i + 1, np.uint8) for i in (0, 1)}
    project.write_frames(project.plate_dir("s001", "c1"), span, frames)
    back = project.read_frames(project.plate_dir("s001", "c1"), span)
    assert all(np.array_equal(back[i], frames[i]) for i in frames)


def test_atomic_dir_leaves_nothing_on_failure(tmp_path):
    final = tmp_path / "out" / "masks"
    with pytest.raises(RuntimeError), atomic_dir(final) as tmp:
        (tmp / "000000.png").write_bytes(b"partial")
        raise RuntimeError("stage crashed")
    assert not final.exists()
    assert list(final.parent.iterdir()) == []  # no temp sibling left either


def test_atomic_dir_keeps_old_output_on_failure(tmp_path):
    final = tmp_path / "plate"
    with atomic_dir(final) as tmp:
        (tmp / "a.txt").write_text("v1")
    with pytest.raises(RuntimeError), atomic_dir(final) as tmp:
        (tmp / "a.txt").write_text("v2-partial")
        raise RuntimeError("boom")
    assert (final / "a.txt").read_text() == "v1"
    with atomic_dir(final) as tmp:
        (tmp / "b.txt").write_text("v3")
    assert sorted(p.name for p in final.iterdir()) == ["b.txt"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["plate"]


def test_failed_create_leaves_no_project(tmp_path):
    bad = tmp_path / "not_a_video.mp4"
    bad.write_bytes(b"garbage")
    with pytest.raises(UserInputError):
        Project.create(bad, tmp_path / "proj")
    assert list(tmp_path.glob("proj*")) == []
    assert [p.name for p in tmp_path.iterdir()] == ["not_a_video.mp4"]


def test_bad_manifest_rejected(project):
    good = json.loads(project.manifest_path.read_text())
    for mutate in (
        lambda m: m.pop("source"),
        lambda m: m.__setitem__("schema_version", 2),
        lambda m: m["source"].__setitem__("sha256", "xyz"),
        lambda m: m["source"].__setitem__("frame_count", 0),
        lambda m: m.__setitem__("extra", 1),
    ):
        bad = json.loads(json.dumps(good))
        mutate(bad)
        with pytest.raises(ContractError):
            validate("manifest", bad)
    bad = json.loads(json.dumps(good))
    del bad["source"]["fps"]
    project.manifest_path.write_text(json.dumps(bad))
    with pytest.raises(ContractError, match="manifest.json"):
        Project.open(project.root)


def test_schemas_accept_architecture_examples():
    validate(
        "shot",
        {
            "shot_id": "s001",
            "start_frame": 0,
            "end_frame": 95,
            "camera": "static",
            "characters": ["c1"],
        },
    )
    validate(
        "prompts",
        {
            "character": [{"frame": 12, "x": 410, "y": 300, "label": 1}],
            "shadow": [{"frame": 12, "x": 430, "y": 610, "label": 1}],
            "occluders": {"o1": [{"frame": 40, "x": 200, "y": 650, "label": 1}]},
        },
    )
    validate(
        "control_points",
        {
            "names": ["head_top", "chin"],
            "user_placed": {"12": {"head_top": [400, 180]}},
            "tracked": {"0": {"head_top": [398, 182, 1.0]}},
        },
    )
    edit = {
        "edit_id": "e001",
        "character": "c1",
        "operations": [
            {
                "type": "scale",
                "factor": 1.4,
                "anchor": "feet",
                "anchor_point": None,
                "smoothing_frames": 7,
            }
        ],
        "composite": {"feather_px": 2, "apply_cleanup": False},
        "backends": {
            "segment": "sam2",
            "plate": "median+propainter",
            "transform": "affine",
            "cleanup": None,
        },
    }
    validate("edit", edit)
    edit["operations"][0]["type"] = "teleport"
    with pytest.raises(ContractError):
        validate("edit", edit)  # unknown operation types are a hard error
    with pytest.raises(ContractError):
        validate("prompts", {"character": [{"frame": 0, "x": 1, "y": 1, "label": 2}]})
    with pytest.raises(ContractError):
        validate(
            "control_points", {"names": ["a"], "user_placed": {}, "tracked": {"0": {"a": [1, 2]}}}
        )


def test_encode_writes_provenance_tag(tiny_video):
    assert ffmpeg.read_metadata(tiny_video).get("comment") == "edited with thunkin"


def test_probe_errors_are_readable(tmp_path, monkeypatch):
    with pytest.raises(UserInputError, match="not found"):
        ffmpeg.probe(tmp_path / "nope.mp4")
    monkeypatch.setattr(
        ffmpeg,
        "ffmpeg_exe",
        lambda: (_ for _ in ()).throw(BackendUnavailable("ffmpeg not found. Install it")),
    )
    f = tmp_path / "x.mp4"
    f.write_bytes(b"x")
    with pytest.raises(BackendUnavailable, match="ffmpeg not found"):
        ffmpeg.probe(f)


def test_registry():
    @registry.register("segment", "dummy_for_test")
    class Dummy:
        name = "dummy_for_test"

        def __init__(self, device: str = "cpu") -> None:
            if device == "cuda":
                raise BackendUnavailable("no GPU on this machine")

    from thunkin import segment

    assert segment.BACKENDS["dummy_for_test"] is Dummy
    assert isinstance(segment.get("dummy_for_test"), Dummy)
    with pytest.raises(BackendUnavailable, match="no GPU"):
        segment.get("dummy_for_test", device="cuda")
    with pytest.raises(UserInputError, match="available"):
        registry.get("segment", "missing")
    with pytest.raises(UserInputError):
        registry.get("bogus", "x")
    del segment.BACKENDS["dummy_for_test"]


def test_types_importable():
    from thunkin.types import (  # noqa: F401
        Cleaner,
        FrameSource,
        LayerTransform,
        PlateBuilder,
        PointTracker,
        Segmenter,
        ShotDetector,
    )


def test_cli_init_and_stubs(tiny_video, tmp_path):
    runner = CliRunner()
    res = runner.invoke(app, ["init", str(tiny_video), str(tmp_path / "proj")])
    assert res.exit_code == 0, res.output
    assert "24 frames" in res.output
    assert Project.open(tmp_path / "proj").frame_count == N
    again = runner.invoke(app, ["init", str(tiny_video), str(tmp_path / "proj")])
    assert again.exit_code == 1 and "not empty" in again.output
    for cmd in (
        "segment",
        "track",
        "transform",
        "composite",
        "cleanup",
        "render",
        "run",
    ):
        res = runner.invoke(app, [cmd])
        assert res.exit_code == 2, cmd
        assert "not implemented in this build" in res.output


def test_system_ffmpeg_or_bundled_resolves():
    exe = ffmpeg.ffmpeg_exe()
    assert shutil.which(exe) or exe


def test_audio_is_extracted(tmp_path):
    import wave

    from PIL import Image

    frames = tmp_path / "f"
    frames.mkdir()
    for i in range(12):
        Image.new("RGB", (32, 32), (i * 10, 0, 0)).save(frames / f"{i:06d}.png")
    wav = tmp_path / "a.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x10" * 8000)
    video = tmp_path / "av.mp4"
    ffmpeg.encode(frames, video, 24.0, audio_path=wav)
    proj = Project.create(video, tmp_path / "proj")
    assert proj.manifest["source"]["has_audio"] is True
    assert proj.audio_path is not None and proj.audio_path.stat().st_size > 0


def test_bundled_ffmpeg_fallback(tiny_video, monkeypatch):
    ffmpeg.ffmpeg_exe.cache_clear()
    monkeypatch.setattr(ffmpeg.shutil, "which", lambda _name: None)
    try:
        exe = ffmpeg.ffmpeg_exe()
        assert "imageio_ffmpeg" in exe
        assert ffmpeg.probe(tiny_video).width == W
    finally:
        ffmpeg.ffmpeg_exe.cache_clear()
