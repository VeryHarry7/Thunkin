"""Contract test for every plate backend (CONVENTIONS section 5, ARCHITECTURE section 5).

Every frame present, uint8 HxWx3, and pixels outside the dilated hole bit-identical to the source.
"""

import numpy as np
import pytest
from plate_helpers import DictFrameSource, project_with_gt_masks

from thunkin import plate
from thunkin.fixtures.export import read_gt_masks
from thunkin.plate.holes import build_holes
from thunkin.plate.run import build_plate, read_holes


@pytest.fixture(scope="module")
def fixture_frames(fixture_set):
    out = {}
    for fid in ("F01", "F02", "F04"):
        proj = fixture_set.project(fid)
        span = proj.shot("s001")
        r = range(span.start_frame, span.end_frame + 1)
        frames = dict(proj.frames(span, cache_size=len(r)).iter())
        gt = fixture_set.gt_dir(fid)
        holes = build_holes(read_gt_masks(gt, "character"), read_gt_masks(gt, "shadow"))
        out[fid] = (frames, holes)
    return out


@pytest.mark.parametrize("fid", ["F01", "F02", "F04"])
@pytest.mark.parametrize("backend", sorted(plate.BACKENDS))
def test_backend_contract(fixture_frames, fid, backend):
    frames, holes = fixture_frames[fid]
    out = plate.get(backend).build(DictFrameSource(frames), holes, margin_px=6)
    assert sorted(out) == sorted(frames)
    for i, f in frames.items():
        p = out[i]
        assert p.dtype == np.uint8 and p.shape == f.shape
        outside = holes[i] == 0
        assert np.array_equal(p[outside], f[outside]), f"frame {i}: outside-hole pixels changed"


def test_stage_output_bit_identical_outside_hole(fixture_set, tmp_path):
    """The written plate files (not just the in-memory result) keep every outside pixel."""
    proj = project_with_gt_masks(fixture_set, "F04", tmp_path / "proj")
    build_plate(proj, "s001", "c1")
    span = proj.shot("s001")
    plates = proj.read_frames(proj.plate_dir("s001", "c1"), span)
    holes = read_holes(proj, "s001", "c1")
    assert sorted(plates) == list(range(span.start_frame, span.end_frame + 1))
    assert sorted(holes) == sorted(plates)
    for i, f in proj.frames(span).iter():
        assert set(np.unique(holes[i])) <= {0, 255}
        assert np.array_equal(plates[i][holes[i] == 0], f[holes[i] == 0])
