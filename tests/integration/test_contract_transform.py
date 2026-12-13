"""Contract test for the transform stage (ARCHITECTURE sections 2, 3.5 and 5)."""

import json

import numpy as np
import pytest
from transform_helpers import project_with_gt_masks, run_scale

from thunkin.errors import ContractError
from thunkin.io.atomic import atomic_write_json
from thunkin.io.frames import frame_name
from thunkin.transform.run import run_transform, scale_operation, write_edit


def test_contract_every_frame_full_frame_rgba_deterministic(fixture_set, tmp_path):
    """F03: 18 frames fully hidden behind the pillar (empty mask, gap > 12 frames -> held)."""
    proj = project_with_gt_masks(fixture_set, "F03", tmp_path / "proj")
    res = run_scale(proj, "e001", 1.3)
    span = proj.shot("s001")
    frames = range(span.start_frame, span.end_frame + 1)
    masks = proj.read_masks("s001", "c1")
    empty = [t for t in frames if not masks[t].any()]
    assert len(empty) >= 13 and res.stats["held_frames"] >= 13
    assert any("held" in w for w in res.warnings)
    for kind in ("character", "shadow"):
        d = proj.transformed_dir("s001", "c1", "e001", kind)
        assert sorted(p.name for p in d.iterdir()) == [frame_name(t) for t in frames]
        layers = proj.read_full_layers("s001", "c1", "e001", kind=kind)
        for t, lay in layers.items():
            assert lay.dtype == np.uint8 and lay.shape == (proj.height, proj.width, 4)
            if kind == "character" and t in empty:
                assert not lay.any()  # absent character: fully transparent
        # cropped source layers with index.json
        index = json.loads((proj.layers_dir("s001", "c1", kind) / "index.json").read_text())
        assert set(index) == {str(t) for t in frames}
    index = json.loads((proj.layers_dir("s001", "c1") / "index.json").read_text())
    assert index[str(empty[0])] == [0, 0, 1, 1]
    lay = proj.read_layer("s001", "c1", 0)
    assert np.array_equal(lay[..., 3], masks[0])  # hard alpha, colour from the source
    src = proj.frames("s001").get(0)
    assert np.array_equal(lay[masks[0] > 0, :3], src[masks[0] > 0])
    assert (proj.edit_dir("s001", "c1", "e001") / "cache" / "anchors.json").is_file()
    # deterministic: the same edit again gives byte-identical files
    d = proj.transformed_dir("s001", "c1", "e001")
    before = {p.relative_to(d): p.read_bytes() for p in d.rglob("*.png")}
    run_transform(proj, "s001", "c1", "e001")
    after = {p.relative_to(d): p.read_bytes() for p in d.rglob("*.png")}
    assert before == after


def test_unknown_operations_are_hard_errors(fixture_set, tmp_path):
    proj = project_with_gt_masks(fixture_set, "F01", tmp_path / "proj")
    path = proj.edit_json_path("s001", "c1", "e002")
    write_edit(proj, "s001", "c1", "e002", [{"type": "proportions", "leg_length": 1.2}])
    with pytest.raises(ContractError, match="not supported"):
        run_transform(proj, "s001", "c1", "e002")
    doc = json.loads(path.read_text())
    doc["operations"] = [{**scale_operation(1.2), "type": "teleport"}]
    atomic_write_json(path, doc)
    with pytest.raises(ContractError):
        run_transform(proj, "s001", "c1", "e002")
    assert not proj.transformed_dir("s001", "c1", "e002").exists()
    assert not (proj.logs_dir / "transform.json").exists()
