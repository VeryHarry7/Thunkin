"""Tests for the synthetic fixture generator (WP-01). Uses the session-wide `fixture_set`."""

import json

import cv2
import numpy as np
import pytest
from PIL import Image
from typer.testing import CliRunner

from thunkin.cli import app
from thunkin.fixtures import scenes
from thunkin.fixtures.export import (
    parse_only,
    read_gt_background,
    read_gt_json,
    read_gt_masks,
)
from thunkin.fixtures.figure import CONTROL_POINT_NAMES, jump
from thunkin.io.project import Project

IDS = list(scenes.FIXTURES)
W, H = scenes.W, scenes.H


def _frame(fixture_set, fid: str, i: int) -> np.ndarray:
    proj = fixture_set.project(fid)
    with Image.open(proj.frame_path(i)) as im:
        return np.array(im.convert("RGB"))


def _anchor(fixture_set, fid: str) -> dict[int, dict]:
    doc = read_gt_json(fixture_set.gt_dir(fid), "anchor")
    return {int(k): v for k, v in doc["frames"].items()}


def _tracked(fixture_set, fid: str) -> dict[int, dict]:
    doc = read_gt_json(fixture_set.gt_dir(fid), "control_points")
    return {int(k): v for k, v in doc["tracked"].items()}


def _lowest_row(mask: np.ndarray) -> int | None:
    rows = np.flatnonzero(mask.any(axis=1))
    return int(rows[-1]) if len(rows) else None


# ---- generation and layout ---------------------------------------------------------------------
def test_total_generation_time(fixture_set):
    assert fixture_set.ids == IDS
    assert fixture_set.seconds < 60, f"generating all ten took {fixture_set.seconds:.1f} s"


@pytest.mark.parametrize("fid", IDS)
def test_project_directory_is_valid(fixture_set, fid):
    proj = Project.open(fixture_set.project_dir(fid))
    meta = read_gt_json(fixture_set.gt_dir(fid), "meta")
    assert (proj.width, proj.height, proj.fps) == (W, H, 24.0)
    assert proj.frame_count == meta["frame_count"]
    assert 48 <= proj.frame_count <= 96
    assert len(list(proj.frames_dir.glob("*.png"))) == proj.frame_count
    assert meta["min_clip_psnr_db"] >= 30.0
    assert fixture_set.video(fid).is_file()
    shots = read_gt_json(fixture_set.gt_dir(fid), "shots")["shots"]
    assert proj.shot_ids() == [s["shot_id"] for s in shots]
    for s in shots:
        span = proj.shot(s["shot_id"])
        assert (span.start_frame, span.end_frame) == (s["start_frame"], s["end_frame"])
        assert proj.shot_info(s["shot_id"])["characters"] == ["c1"]
        prompts = Project.read_doc("prompts", proj.prompts_path(s["shot_id"], "c1"))
        assert any(p["label"] == 1 for p in prompts["character"])
    assert (fixture_set.gt_dir(fid) / "anchor.json").is_file()


@pytest.mark.parametrize("fid", IDS)
def test_source_frames_are_lossless_renders(fixture_set, fid):
    fx = scenes.build(fid, 0)
    for i in (0, len(fx.frames) // 2, len(fx.frames) - 1):
        assert np.array_equal(_frame(fixture_set, fid, i), fx.frames[i].rgb)


def test_manifest_frame_count_matches_encoded_clip(fixture_set):
    proj = fixture_set.project("F03")
    assert proj.frame_count == 96
    assert proj.manifest["source"]["has_audio"] is False


# ---- masks ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("fid", IDS)
def test_gt_masks_are_binary_and_disjoint(fixture_set, fid):
    gt = fixture_set.gt_dir(fid)
    n = read_gt_json(gt, "meta")["frame_count"]
    char = read_gt_masks(gt, "character")
    shadow = read_gt_masks(gt, "shadow")
    occ = {k: read_gt_masks(gt, "occluders", k) for k in read_gt_json(gt, "meta")["occluder_ids"]}
    assert sorted(char) == sorted(shadow) == list(range(n))
    for i in range(n):
        layers = [char[i], shadow[i], *(m[i] for m in occ.values())]
        for m in layers:
            assert m.dtype == np.uint8 and m.shape == (H, W)
            assert set(np.unique(m)) <= {0, 255}
        assert not ((char[i] > 0) & (shadow[i] > 0)).any()
        for m in occ.values():
            assert not ((char[i] > 0) & (m[i] > 0)).any()
            assert not ((shadow[i] > 0) & (m[i] > 0)).any()


@pytest.mark.parametrize("fid", IDS)
def test_background_has_no_figure_pixels(fixture_set, fid):
    gt = fixture_set.gt_dir(fid)
    bg = read_gt_background(gt)
    char = read_gt_masks(gt, "character")
    shadow = read_gt_masks(gt, "shadow")
    hidden = scenes.build(fid, 0, hide_character=True)
    kernel = np.ones((7, 7), np.uint8)
    occ_ids = read_gt_json(gt, "meta")["occluder_ids"]
    occ = {k: read_gt_masks(gt, "occluders", k) for k in occ_ids}
    for i in range(0, len(bg), 4):
        frame = _frame(fixture_set, fid, i)
        # the GT background is exactly the scene rendered with the figure hidden
        assert np.array_equal(bg[i], hidden.frames[i].rgb)
        # away from the figure and its shadow the frame IS the background
        near = cv2.dilate((char[i] > 0).astype(np.uint8), kernel) > 0
        # the shadow is soft: it darkens the floor well beyond its 50 percent contour
        near |= cv2.dilate((shadow[i] > 0).astype(np.uint8), np.ones((31, 31), np.uint8)) > 0
        for m in occ.values():  # anti-aliased occluder edges can show the figure behind them
            o = (m[i] > 0).astype(np.uint8)
            near |= (cv2.dilate(o, kernel) > 0) & ~(cv2.erode(o, kernel) > 0)
        assert np.array_equal(frame[~near], bg[i][~near])
        # where the mask is set the background differs from the frame
        inside = char[i] > 0
        if inside.any():
            changed = (frame[inside] != bg[i][inside]).any(axis=1)
            assert changed.mean() > 0.9


def test_background_static_and_panning(fixture_set):
    bg = read_gt_background(fixture_set.gt_dir("F01"))
    assert all(np.array_equal(bg[0], bg[i]) for i in bg)
    pan = read_gt_background(fixture_set.gt_dir("F02"))
    for i in range(len(pan) - 1):  # the camera moves exactly 5 px per frame
        assert np.array_equal(pan[i + 1][:, :-5], pan[i][:, 5:])


# ---- anchor and control points -------------------------------------------------------------------
@pytest.mark.parametrize("fid", [f for f in IDS if f != "F07"])
def test_anchor_y_is_lowest_mask_row_in_grounded_frames(fixture_set, fid):
    gt = fixture_set.gt_dir(fid)
    char = read_gt_masks(gt, "character")
    anchor = _anchor(fixture_set, fid)
    grounded = [i for i, a in anchor.items() if a["grounded"]]
    assert grounded
    visible = 0
    for i in grounded:
        low = _lowest_row(char[i])
        a = anchor[i]
        assert a["contact_visible"] == (low == a["y"])
        if a["contact_visible"]:
            visible += 1
            assert a["y"] == low
            rows = np.flatnonzero(char[i].any(axis=1))
            band = max(1, int(round(0.03 * (rows[-1] - rows[0] + 1))))
            xs = np.nonzero(char[i][rows[-1] - band + 1 : rows[-1] + 1])[1]
            assert a["x"] == pytest.approx(xs.mean(), abs=0.01)  # ARCHITECTURE section 6
    # fixtures without occluders: contact is visible in every grounded frame
    if fid not in ("F03", "F09"):
        assert visible == len(grounded)
    else:
        assert visible >= 0.5 * len(grounded)


def test_f07_anchor_below_frame_and_mask_touches_edge(fixture_set):
    gt = fixture_set.gt_dir("F07")
    char = read_gt_masks(gt, "character")
    anchor = _anchor(fixture_set, "F07")
    for i, a in anchor.items():
        assert a["grounded"] and not a["contact_visible"]
        assert a["y"] > H - 1
        assert (char[i][-1] > 0).any()  # cut off by the bottom edge
    cps = _tracked(fixture_set, "F07")
    for i in cps:
        for name in ("l_ankle", "r_ankle"):
            x, y, conf = cps[i][name]
            assert y > H - 1 and conf == 0.0


@pytest.mark.parametrize("fid", IDS)
def test_control_points_lie_inside_character_mask(fixture_set, fid):
    gt = fixture_set.gt_dir(fid)
    char = read_gt_masks(gt, "character")
    cps = _tracked(fixture_set, fid)
    assert list(read_gt_json(gt, "control_points")["names"]) == CONTROL_POINT_NAMES
    visible = total = 0
    for i, pts in cps.items():
        assert list(pts) == CONTROL_POINT_NAMES
        for x, y, conf in pts.values():
            total += 1
            if conf > 0:
                visible += 1
                assert char[i][int(round(y)), int(round(x))] == 255
            else:
                inside = (
                    0 <= round(x) < W
                    and 0 <= round(y) < H
                    and char[i][int(round(y)), int(round(x))]
                )
                assert not inside
    if fid in ("F01", "F02", "F04", "F05", "F06", "F08", "F10"):
        assert visible == total  # nothing hides or crops the figure: all 12 points are inside
    assert visible > 0


def test_f10_ships_user_placed_seeds_in_the_project(fixture_set):
    proj = fixture_set.project("F10")
    doc = Project.read_doc("control_points", proj.control_points_path("s001", "c1"))
    assert doc["tracked"] == {}
    ((frame, pts),) = doc["user_placed"].items()
    assert set(pts) == set(CONTROL_POINT_NAMES)
    truth = _tracked(fixture_set, "F10")[int(frame)]
    for name, (x, y) in pts.items():
        assert abs(x - truth[name][0]) <= 0.5 and abs(y - truth[name][1]) <= 0.5


# ---- scene specific ----------------------------------------------------------------------------
def test_f08_has_exactly_one_cut(fixture_set):
    shots = read_gt_json(fixture_set.gt_dir("F08"), "shots")
    assert shots["cut_frames"] == [48]
    assert [(s["start_frame"], s["end_frame"], s["camera"]) for s in shots["shots"]] == [
        (0, 47, "static"),
        (48, 95, "pan"),
    ]
    frames = [_frame(fixture_set, "F08", i).astype(np.int16) for i in range(96)]
    diffs = [float(np.abs(frames[i + 1] - frames[i]).mean()) for i in range(95)]
    cuts = [i + 1 for i, d in enumerate(diffs) if d > 20.0]
    assert cuts == [48]
    assert max(d for i, d in enumerate(diffs) if i != 47) < 8.0


def test_f03_pillar_hides_whole_figure_for_at_least_eight_frames(fixture_set):
    gt = fixture_set.gt_dir("F03")
    char = read_gt_masks(gt, "character")
    pillar = read_gt_masks(gt, "occluders", "o1")
    empty = [i for i in sorted(char) if not char[i].any()]
    assert len(empty) >= 8
    assert empty == list(range(empty[0], empty[-1] + 1))  # one contiguous run
    assert char[0].any() and char[max(char)].any()
    assert all(np.array_equal(pillar[0], pillar[i]) for i in pillar)
    assert pillar[0].any()
    # the table lies behind the walking figure (it is part of the plate, covered by the figure)
    bg = read_gt_background(gt)[95]
    assert not np.array_equal(bg, _frame(fixture_set, "F03", 95))


def test_f04_shadow_overlaps_floor_texture(fixture_set):
    gt = fixture_set.gt_dir("F04")
    shadow = read_gt_masks(gt, "shadow")
    bg = read_gt_background(gt)
    for i in (0, 30, 71):
        m = shadow[i] > 0
        assert m.sum() > 300
        gray = bg[i].astype(np.float32).mean(axis=2)
        detail = gray - cv2.GaussianBlur(gray, (0, 0), 4)
        assert detail[m].std() > 2.0  # the floor under the shadow is textured
        frame = _frame(fixture_set, "F04", i).astype(np.float32)
        assert frame[m].mean() < 0.85 * bg[i].astype(np.float32)[m].mean()  # shadow darkens it


def test_f05_jump_is_airborne_for_20_frames_and_high(fixture_set):
    anchor = _anchor(fixture_set, "F05")
    air = [i for i, a in anchor.items() if not a["grounded"]]
    assert len(air) == 20 and air == list(range(air[0], air[-1] + 1))
    assert max(anchor[i]["lift_px"] for i in air) >= 60
    char = read_gt_masks(fixture_set.gt_dir("F05"), "character")
    bottoms = {i: _lowest_row(char[i]) for i in char}
    grounded_row = bottoms[0]
    assert max(grounded_row - bottoms[i] for i in air) >= 40  # naive bottom anchor moves >= 40 px
    assert all(anchor[i]["y"] == anchor[0]["y"] for i in air)  # true ground contact stays put
    assert jump(0.5).lift == pytest.approx(70.0)


def test_f06_limbs_are_thin_and_background_is_busy(fixture_set):
    def thickness(fid: str) -> float:
        char = read_gt_masks(fixture_set.gt_dir(fid), "character")
        vals = []
        for i in (10, 30, 50):
            m = (char[i] > 0).astype(np.uint8)
            ys = np.flatnonzero(m.any(axis=1))
            cut = ys[0] + int(0.62 * (ys[-1] - ys[0]))  # lower body only: legs and feet
            m[:cut] = 0
            dist = cv2.distanceTransform(m, cv2.DIST_L2, 3)
            vals.append(dist[dist > 0].mean())  # mean distance to the outline: ~ half the width
        return float(np.mean(vals))

    assert thickness("F06") <= 1.6  # 3 px wide limbs
    assert thickness("F01") >= 2.8
    limb = np.array([76, 86, 138], np.float32)

    def similar(fid: str) -> float:
        bg = read_gt_background(fixture_set.gt_dir(fid))[30].astype(np.float32)
        return float((np.linalg.norm(bg - limb, axis=2) < 45).mean())

    assert similar("F06") > 0.2 and similar("F01") < 0.05


def test_f09_two_figures_cross_and_prompts_separate_them(fixture_set):
    gt = fixture_set.gt_dir("F09")
    char = read_gt_masks(gt, "character")
    other = read_gt_masks(gt, "occluders", "o1")

    def cx(m: np.ndarray) -> float:
        return float(np.nonzero(m)[1].mean())

    assert cx(char[0]) < cx(other[0]) and cx(char[71]) > cx(other[71])  # they swap sides
    assert any((char[i] > 0).any() and (other[i] > 0).any() for i in char)
    prompts = read_gt_json(gt, "prompts")["s001"]
    pos = [p for p in prompts["character"] if p["label"] == 1]
    neg = [p for p in prompts["character"] if p["label"] == 0]
    assert pos and neg
    for p in pos:
        assert char[p["frame"]][p["y"], p["x"]] == 255
    for p in neg:
        assert other[p["frame"]][p["y"], p["x"]] == 255
        assert char[p["frame"]][p["y"], p["x"]] == 0
    assert "occluders" not in prompts


@pytest.mark.parametrize("fid", IDS)
def test_default_prompts_click_the_right_things(fixture_set, fid):
    gt = fixture_set.gt_dir(fid)
    char = read_gt_masks(gt, "character")
    proj = fixture_set.project(fid)
    for shot_id in proj.shot_ids():
        doc = Project.read_doc("prompts", proj.prompts_path(shot_id, "c1"))
        span = proj.shot(shot_id)
        for p in (q for q in doc["character"] if q["label"] == 1):
            assert span.start_frame <= p["frame"] <= span.end_frame
            assert char[p["frame"]][p["y"], p["x"]] == 255
        if fid == "F04":
            shadow = read_gt_masks(gt, "shadow")
            p = doc["shadow"][0]
            assert shadow[p["frame"]][p["y"], p["x"]] == 255
        else:
            assert "shadow" not in doc
        if fid == "F03":
            occ = read_gt_masks(gt, "occluders", "o1")
            p = doc["occluders"]["o1"][0]
            assert occ[p["frame"]][p["y"], p["x"]] == 255
    if fid == "F08":
        assert len(proj.shot_ids()) == 2


# ---- determinism, CLI ----------------------------------------------------------------------------
def test_fixtures_are_deterministic_from_the_seed():
    a, b = scenes.build("F01", 0), scenes.build("F01", 0)
    assert all(np.array_equal(x.rgb, y.rgb) for x, y in zip(a.frames, b.frames, strict=True))
    c = scenes.build("F01", 1)
    assert not np.array_equal(a.frames[0].background_rgb, c.frames[0].background_rgb)


def test_f10_is_f01_scene(fixture_set):
    a, b = scenes.build("F01", 0), scenes.build("F10", 0)
    assert all(np.array_equal(x.rgb, y.rgb) for x, y in zip(a.frames, b.frames, strict=True))


def test_parse_only():
    assert parse_only(None) == IDS
    assert parse_only("F03, walk_pan,f01") == ["F01", "F02", "F03"]
    with pytest.raises(Exception, match="unknown fixture"):
        parse_only("F99")


def test_cli_generate(tmp_path):
    out = tmp_path / "fx"
    res = CliRunner().invoke(app, ["fixtures", "generate", "--out", str(out), "--only", "F01"])
    assert res.exit_code == 0, res.output
    assert (out / "F01_walk_static" / "project" / "manifest.json").is_file()
    assert not (out / "F02_walk_pan").exists()
    bad = CliRunner().invoke(app, ["fixtures", "generate", "--out", str(out), "--only", "nope"])
    assert bad.exit_code == 1
    meta = json.loads((out / "F01_walk_static" / "gt" / "meta.json").read_text())
    assert meta["seed"] == 0
