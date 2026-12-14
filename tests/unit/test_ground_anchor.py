"""Unit tests for the ``ground`` anchor on synthetic mask sequences: travel, jump, cut-off feet,
a tilting camera, and that the other modes' output is unchanged."""

import numpy as np
import pytest

from thunkin.errors import UserInputError
from thunkin.pipeline.runner import parse_anchor
from thunkin.transform.anchor import compute_anchors, ground_row
from thunkin.transform.scale import scale_layer

W, H = 200, 120
FLOOR = 100  # the row the feet stand on


def body(x: float, feet_row: int, h: int = 60, w: int = 12) -> np.ndarray:
    """A w x h rectangle 'character' whose lowest row is `feet_row` (may be below the frame)."""
    m = np.zeros((H, W), np.uint8)
    x0 = int(round(x))
    top, bottom = feet_row - h + 1, min(feet_row, H - 1)
    if top <= bottom:
        m[max(top, 0) : bottom + 1, x0 : x0 + w] = 255
    return m


def walk(n: int = 30, speed: float = 3.0, lift=None, floor: int = FLOOR) -> dict:
    lift = lift or {}
    return {t: body(10 + speed * t, floor - lift.get(t, 0)) for t in range(n)}


def test_travelling_character_row_fixed_x_follows():
    masks = walk()
    tr = compute_anchors(masks, mode="ground")
    assert tr.mode == "ground" and tr.warnings == []
    assert {a[1] for a in tr.anchors.values()} == {float(FLOOR)}
    # x follows the feet (rectangle centre: x0 + 5.5) exactly: linear motion passes the median
    assert all(tr.anchors[t][0] == pytest.approx(10 + 3 * t + 5.5) for t in masks)
    assert tr.pivot(5) == (tr.anchors[5][0], FLOOR + 0.5)
    doc = tr.to_json()
    assert doc["mode"] == "ground" and doc["ground_row"] == FLOOR
    assert doc["ground_row_source"] == "feet" and doc["ground_row_frames"] == 30


def test_jump_keeps_the_ground_row_while_feet_keeps_the_feet():
    lift = {t: int(30 * np.sin(np.pi * (t - 9) / 11)) for t in range(10, 20)}
    masks = walk(lift=lift)
    ground = compute_anchors(masks, mode="ground")
    assert {a[1] for a in ground.anchors.values()} == {float(FLOOR)}
    assert ground.to_json()["ground_row_frames"] == 20  # the airborne frames are left out
    feet = compute_anchors(masks, mode="feet", smoothing_frames=1)
    assert feet.anchors[15][1] == FLOOR - lift[15]  # feet follows the jump
    # scaled about the ground row, the airborne feet rise by factor * lift (jump scales)
    f = 1.5
    layer = np.zeros((H, W, 4), np.uint8)
    layer[..., 3] = masks[15]
    out = scale_layer(layer, f, ground.pivot(15), W, H)
    low = int(np.flatnonzero((out[..., 3] > 127).any(axis=1))[-1])
    assert low == pytest.approx(FLOOR - f * lift[15], abs=1.0)


def test_cut_off_feet_need_a_row_and_use_the_given_one():
    below = 140  # the feet stand below the 120-row frame
    masks = walk(floor=below)
    assert all(m[H - 1].any() for m in masks.values())
    with pytest.raises(UserInputError, match="--ground-y"):
        compute_anchors(masks, mode="ground", shot_id="s001")
    tr = compute_anchors(masks, mode="ground", anchor_point=[0.0, below])
    assert {a[1] for a in tr.anchors.values()} == {float(below)}
    # x is the centre of the lowest visible band of the body
    assert tr.anchors[4][0] == pytest.approx(10 + 12 + 5.5)
    assert tr.clamped_frames == [] and tr.warnings == []
    assert tr.to_json()["ground_row_source"] == "anchor_point"
    assert len(tr.to_json()["cut_off_frames"]) == 30
    # anchor_point x is ignored; a non-finite row is refused
    assert compute_anchors(masks, mode="ground", anchor_point=[999.0, below]).anchors == tr.anchors
    with pytest.raises(UserInputError):
        compute_anchors(masks, mode="ground", anchor_point=[0.0, float("nan")])


def test_partly_cut_off_measures_the_row_where_feet_are_visible():
    masks = walk()
    for t in range(20, 30):  # the character walks down out of the frame
        masks[t] = body(10 + 3 * t, 140)
    tr = compute_anchors(masks, mode="ground")
    assert {a[1] for a in tr.anchors.values()} == {float(FLOOR)}
    assert len(tr.warnings) == 1 and "10 of 30 frames" in tr.warnings[0]


def test_given_row_that_disagrees_with_the_visible_feet_warns():
    tr = compute_anchors(walk(), mode="ground", anchor_point=[0, FLOOR - 20])
    assert any("visible feet stand on row 100" in w for w in tr.warnings)
    assert not compute_anchors(walk(), mode="ground", anchor_point=[0, FLOOR + 1]).warnings


def test_tilting_camera_moves_the_row_with_the_scene():
    # the camera tilts: frame t shows the scene shifted by dy_t = 0.5 t, so the floor (scene row
    # 100 in frame 0) is at row 100 - 0.5 t in frame t
    dy = {t: 0.5 * t for t in range(30)}
    masks = {t: body(10 + 3 * t, int(round(FLOOR - dy[t]))) for t in range(30)}
    tr = compute_anchors(masks, mode="ground", camera_dy=dy)
    for t in masks:
        assert tr.anchors[t][1] == pytest.approx(FLOOR - dy[t], abs=0.5)
    assert tr.to_json()["ground_row_follows_camera"] is True
    given = compute_anchors(masks, mode="ground", anchor_point=[0, FLOOR], camera_dy=dy)
    assert given.anchors[20][1] == pytest.approx(FLOOR - 10.0)
    # without the camera motion the row is fixed in the frame
    fixed = compute_anchors(masks, mode="ground")
    assert len({a[1] for a in fixed.anchors.values()}) == 1


def test_empty_masks_and_gaps():
    empty = {t: np.zeros((H, W), np.uint8) for t in range(5)}
    tr = compute_anchors(empty, mode="ground")
    assert all(a is None for a in tr.anchors.values())
    assert "empty in every frame" in tr.warnings[0]
    masks = walk()
    for t in range(12, 15):
        masks[t] = np.zeros((H, W), np.uint8)
    tr = compute_anchors(masks, mode="ground")
    assert tr.interpolated_frames == [12, 13, 14]
    assert tr.anchors[13] == (pytest.approx(10 + 3 * 13 + 5.5), float(FLOOR))


def test_ground_row_ignores_airborne_frames():
    rows = [100.0] * 12 + [70.0, 60.0, 55.0, 60.0, 70.0] + [101.0, 100.0]
    assert ground_row(rows, 2.0) == (100.0, 14)


def test_other_modes_do_not_gain_ground_keys():
    masks = walk()
    for mode, pt in (("feet", None), ("centroid", None), ("point", [50.0, 100.0])):
        doc = compute_anchors(masks, mode=mode, anchor_point=pt).to_json()
        assert not {k for k in doc if k.startswith(("ground", "cut_off"))}


def test_parse_anchor_ground():
    assert parse_anchor("ground") == ("ground", None)
    assert parse_anchor("ground:402") == ("ground", [0.0, 402.0])
    with pytest.raises(UserInputError):
        parse_anchor("ground:x")
    assert parse_anchor("feet") == ("feet", None)
