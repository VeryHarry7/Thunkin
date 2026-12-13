import json

import numpy as np
import pytest

from thunkin.errors import BackendUnavailable, UserInputError
from thunkin.io.stagelog import read_stage_log, update_stage_log
from thunkin.segment import BACKENDS, get
from thunkin.segment.postprocess import (
    PostProcess,
    fill_small_holes,
    postprocess,
    remove_small_components,
    temporal_median3,
)
from thunkin.segment.prompts import Prompts, parse_kind
from thunkin.segment.propagation import owner, plan
from thunkin.types import PointPrompt, ShotSpan

SPAN = ShotSpan("s001", 0, 95)


def P(frame, label=1, x=5, y=5):
    return PointPrompt(frame, x, y, label)


def test_merge_rule_nearest_prompted_frame_ties_to_earlier():
    runs = plan(SPAN, [P(12), P(12, 0), P(60, 0)])
    assert [(r.prompt_frame, r.first, r.last) for r in runs] == [(12, 0, 36), (60, 37, 95)]
    assert owner(36, [12, 60]) == 12 and owner(37, [12, 60]) == 60
    covered = [t for r in runs for t in [r.prompt_frame, *r.forward(), *r.backward()]]
    assert sorted(covered) == list(range(96))  # every frame exactly once
    assert list(runs[0].backward())[:2] == [11, 10]
    assert list(runs[1].forward())[-1] == 95


def test_plan_three_frames_and_shot_offset():
    span = ShotSpan("s002", 100, 150)
    runs = plan(span, [P(140), P(100), P(121)])
    assert [(r.prompt_frame, r.first, r.last) for r in runs] == [
        (100, 100, 110),
        (121, 111, 130),
        (140, 131, 150),
    ]


@pytest.mark.parametrize(
    "prompts",
    [[], [P(10, 0)], [P(96)], [P(-1)]],
)
def test_plan_rejects_bad_prompts(prompts):
    with pytest.raises(UserInputError):
        plan(SPAN, prompts)


def test_fill_small_holes_and_border():
    m = np.zeros((30, 30), np.uint8)
    m[5:25, 5:25] = 255
    m[10:12, 10:12] = 0  # 4 px hole: filled
    m[14:22, 14:22] = 0  # 64 px hole: kept with limit 50
    out = fill_small_holes(m, 50)
    assert out[10, 10] == 255 and out[15, 15] == 0
    edge = np.zeros((30, 30), np.uint8)
    edge[:, 5:] = 255
    edge[0:3, 10:12] = 0  # touches the border: not a hole
    assert fill_small_holes(edge, 50)[0, 10] == 0


def test_remove_small_components_keeps_largest():
    m = np.zeros((30, 30), np.uint8)
    m[0:3, 0:3] = 255  # 9 px
    m[10:20, 10:20] = 255  # 100 px
    m[25:30, 25:30] = 255  # 25 px
    out = remove_small_components(m, 20)
    assert out[1, 1] == 0 and out[15, 15] == 255 and out[27, 27] == 255
    tiny = np.zeros((30, 30), np.uint8)
    tiny[0:2, 0:2] = 255  # the only component survives even below the limit
    assert remove_small_components(tiny, 20)[0, 0] == 255


def test_temporal_median_removes_one_frame_flicker_and_keeps_ends():
    on = np.full((4, 4), 255, np.uint8)
    off = np.zeros((4, 4), np.uint8)
    masks = {0: off, 1: on, 2: off, 3: on, 4: on}
    out = temporal_median3(masks)
    assert not out[1].any()  # isolated frame removed
    assert out[0] is masks[0] and out[4] is masks[4]
    assert out[3].all()
    pp = postprocess(masks, PostProcess(temporal_median=True, min_component_px=0))
    assert not pp[1].any() and pp[3].all()


def test_parse_kind_and_prompts_roundtrip():
    assert parse_kind("character") == ("character", None)
    assert parse_kind("occluder:o1") == ("occluders", "o1")
    for bad in ("occluder:", "occluders:o1", "hair", "occluder:a/b"):
        with pytest.raises(UserInputError):
            parse_kind(bad)
    doc = {"character": [{"frame": 1, "x": 2, "y": 3, "label": 1}], "occluders": {"o1": []}}
    assert Prompts.from_doc(doc).to_doc() == doc


def test_stage_log_merges_entries(tmp_path):
    update_stage_log(tmp_path, "segment", "s001/c1", {"a": 1})
    update_stage_log(tmp_path, "segment", "s002/c1", {"b": 2})
    update_stage_log(tmp_path, "segment", "s001/c1", {"a": 3})
    doc = read_stage_log(tmp_path, "segment")
    assert doc["entries"] == {"s001/c1": {"a": 3}, "s002/c1": {"b": 2}}
    (tmp_path / "segment.json").write_text("{broken")
    assert read_stage_log(tmp_path, "segment")["entries"] == {}
    update_stage_log(tmp_path, "segment", "k", {})
    assert json.loads((tmp_path / "segment.json").read_text())["stage"] == "segment"


def test_colorkey_registered_cpu_only():
    assert "colorkey" in BACKENDS
    assert get("colorkey").name == "colorkey"
    with pytest.raises(BackendUnavailable):
        get("colorkey", device="cuda")
    with pytest.raises(ValueError):
        get("colorkey", target="hair")
