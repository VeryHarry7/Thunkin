import json

import pytest
from shots_helpers import (
    ListFrameSource,
    check_shot_detection,
    scene_a,
    scene_b,
    single_scene_fast_motion,
    single_scene_occlusion,
    two_shot_clip,
)
from typer.testing import CliRunner

from thunkin import shots
from thunkin.cli import app
from thunkin.errors import BackendUnavailable
from thunkin.io import ffmpeg
from thunkin.io.project import Project


def _backends():
    yield "histogram"
    try:
        import scenedetect  # noqa: F401
    except ImportError:
        yield pytest.param(
            "pyscenedetect",
            marks=pytest.mark.skip(
                reason='PySceneDetect not installed: pip install "thunkin[shots]"'
            ),
        )
    else:
        yield "pyscenedetect"


@pytest.fixture(params=list(_backends()))
def detector(request):
    return shots.get(request.param)


def test_two_shots_cut_found(detector):
    clip, cuts = two_shot_clip(48, 96)
    spans, f1 = check_shot_detection(detector, ListFrameSource(clip), cuts)
    assert f1 == 1.0
    assert [(s.shot_id, s.start_frame, s.end_frame) for s in spans] == [
        ("s000", 0, 47),
        ("s001", 48, 95),
    ]


@pytest.mark.parametrize("make", [single_scene_fast_motion, single_scene_occlusion])
def test_single_scene_has_no_false_cuts(detector, make):
    spans, _ = check_shot_detection(detector, ListFrameSource(make()), [])
    assert len(spans) == 1


def test_min_shot_frames_suppresses_close_cuts(detector):
    clip = scene_a(30) + two_shot_clip(6, 40)[0][6:] + scene_a(30)  # B burst of 34 then A
    src = ListFrameSource(clip)
    assert len(detector.detect(src, min_shot_frames=12)) == 3
    assert len(detector.detect(src, min_shot_frames=40)) == 1


def test_histogram_ignores_single_frame_flash():
    flash = scene_a(40)
    flash[20] = flash[20] * 0 + 255
    spans = shots.get("histogram").detect(ListFrameSource(flash), min_shot_frames=4)
    assert len(spans) == 1


def test_histogram_misses_dissolve_documented():
    a, b = scene_a(30), scene_b(30)
    mix = [((1 - i / 29) * a[i] + (i / 29) * b[i]).astype("uint8") for i in range(30)]
    spans = shots.get("histogram").detect(ListFrameSource(a + mix + b), min_shot_frames=12)
    assert len(spans) == 1, "dissolves are documented as one shot (DECISIONS O4)"


def test_pyscenedetect_unavailable_message(monkeypatch):
    import builtins

    real = builtins.__import__

    def fake(name, *a, **k):
        if name.startswith("scenedetect"):
            raise ImportError(name)
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake)
    with pytest.raises(BackendUnavailable, match=r"thunkin\[shots\]"):
        shots.get("pyscenedetect")


def _make_project(tmp_path, clip, fps=24):
    frames = tmp_path / "frames"
    frames.mkdir()
    from PIL import Image

    for i, f in enumerate(clip):
        Image.fromarray(f).save(frames / f"{i:06d}.png")
    video = tmp_path / "clip.mp4"
    ffmpeg.encode(frames, video, fps)
    return Project.create(video, tmp_path / "proj")


def test_cli_detect_writes_shots_and_log(tmp_path):
    clip, cuts = two_shot_clip(48, 96)
    proj = _make_project(tmp_path, clip)
    res = CliRunner().invoke(app, ["shots", "detect", str(proj.root)])
    assert res.exit_code == 0, res.output
    reopened = Project.open(proj.root)
    assert reopened.shot_ids() == ["s000", "s001"]
    assert reopened.shot_info("s001") == {
        "shot_id": "s001",
        "start_frame": 48,
        "end_frame": 95,
        "camera": "unknown",
        "characters": [],
    }
    log = json.loads((proj.root / "logs" / "shots.json").read_text())
    assert log["backend"] == "histogram"
    assert log["params"]["min_shot_frames"] == 12
    assert "detect_s" in log["timings_s"] and isinstance(log["warnings"], list)


def test_cli_override_and_redetect(tmp_path):
    clip, _ = two_shot_clip(48, 96)
    proj = _make_project(tmp_path, clip)
    run = CliRunner().invoke
    assert run(app, ["shots", "detect", str(proj.root), "--override", "0,30,70"]).exit_code == 0
    p = Project.open(proj.root)
    assert [(p.shot(s).start_frame, p.shot(s).end_frame) for s in p.shot_ids()] == [
        (0, 29),
        (30, 69),
        (70, 95),
    ]
    assert json.loads((proj.root / "logs" / "shots.json").read_text())["backend"] == "override"
    # re-detecting replaces the override shots (no stale s002)
    assert run(app, ["shots", "detect", str(proj.root)]).exit_code == 0
    assert Project.open(proj.root).shot_ids() == ["s000", "s001"]
    assert not (proj.root / "shots" / "s002").exists()


def test_cli_refuses_to_orphan_downstream_data(tmp_path):
    clip, _ = two_shot_clip(48, 96)
    proj = _make_project(tmp_path, clip)
    run = CliRunner().invoke
    run(app, ["shots", "detect", str(proj.root)])
    (proj.root / "shots" / "s000" / "characters").mkdir()
    res = run(app, ["shots", "detect", str(proj.root)])
    assert res.exit_code == 1 and "downstream" in res.output
    assert run(app, ["shots", "detect", str(proj.root), "--force"]).exit_code == 0


def test_cli_bad_override(tmp_path):
    clip, _ = two_shot_clip(48, 96)
    proj = _make_project(tmp_path, clip)
    res = CliRunner().invoke(app, ["shots", "detect", str(proj.root), "--override", "0,500"])
    assert res.exit_code == 1 and "outside the clip" in res.output
