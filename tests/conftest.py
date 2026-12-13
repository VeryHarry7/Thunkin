import numpy as np
import pytest
from PIL import Image

from thunkin.io import ffmpeg

W, H, N, FPS = 64, 48, 24, 24.0


@pytest.fixture(scope="session")
def tiny_video(tmp_path_factory):
    """A 24-frame 64x48 video of seeded noise over a moving gradient, plus a silent audio track."""
    root = tmp_path_factory.mktemp("tinyvideo")
    frames = root / "frames"
    frames.mkdir()
    rng = np.random.default_rng(0)
    xs = np.linspace(0, 255, W, dtype=np.uint8)
    for i in range(N):
        base = np.tile(np.roll(xs, i * 2)[None, :, None], (H, 1, 3))
        noise = rng.integers(0, 40, size=(H, W, 3), dtype=np.uint8)
        Image.fromarray(base // 2 + noise).save(frames / f"{i:06d}.png")
    out = root / "sample.mp4"
    ffmpeg.encode(frames, out, FPS)
    return out


@pytest.fixture(scope="session")
def fixture_set(tmp_path_factory):
    """All ten synthetic fixtures (F01-F10), generated once per test session.

    Returns a `thunkin.fixtures.export.FixtureSet`: `.project(id)`, `.project_dir(id)`,
    `.gt_dir(id)`, `.seconds`.
    """
    from thunkin.fixtures.export import generate

    return generate(tmp_path_factory.mktemp("fixtures"))
