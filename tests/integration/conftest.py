import shutil

import pytest
from segment_synth import render, to_project

from thunkin.io.project import Project


@pytest.fixture(scope="session")
def synth_clips():
    """The four WP-03 synthetic clips, rendered once (seed 0)."""
    return {n: render(n) for n in ("baseline", "occluded", "two_figures", "thin_limbs")}


@pytest.fixture(scope="session")
def _synth_project_cache(synth_clips, tmp_path_factory):
    root = tmp_path_factory.mktemp("segment_projects")
    return {n: to_project(c, root / n).root for n, c in synth_clips.items()}


@pytest.fixture
def synth_project(_synth_project_cache, tmp_path):
    """Factory: a fresh copy of a synthetic clip's project (s001, c1, prompts written)."""

    def make(name: str) -> Project:
        dst = tmp_path / name
        shutil.copytree(_synth_project_cache[name], dst)
        return Project.open(dst)

    return make
