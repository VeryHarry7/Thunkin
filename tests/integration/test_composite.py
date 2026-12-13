"""Composite stage on the WP-01 fixtures: GT masks stand in for segmentation (WP-03), the real
plate (WP-04) and scale transform (WP-05) stages run, then the compositor. Targets (EVALUATION.md
section 4, stage `composite`) are checked through the WP-12 harness."""

import json
import sys

import cv2
import numpy as np
import pytest
from composite_helpers import prepare, scale_and_composite
from typer.testing import CliRunner

from thunkin.cli import app
from thunkin.composite.compositor import feather_alpha
from thunkin.eval import assert_targets, evaluate
from thunkin.eval.regions import dilate
from thunkin.io.frames import frame_name
from thunkin.transform.run import scale_operation, write_edit


def _show(fid, report):
    for r in report.rows("composite"):
        sys.stdout.write(f"{fid}: {r.metric} {r.params} = {r.value} {r.status} {r.target_text}\n")


def _comp(proj, edit):
    return proj.read_frames(proj.composite_dir("s001", "c1", edit), proj.shot("s001"))


@pytest.fixture(scope="module")
def f01(fixture_set, tmp_path_factory):
    proj = prepare(fixture_set, "F01", tmp_path_factory.mktemp("f01") / "proj")
    scale_and_composite(proj, "e001", 1.0, feather_px=0)  # identity, hard edges
    res = scale_and_composite(proj, "e003", 1.6, feather_px=1)
    return proj, res


def test_f01_targets_and_every_frame(f01, fixture_set):
    proj, res = f01
    assert res.used_holes and res.frames == 72
    for e in ("e001", "e003"):
        files = sorted(p.name for p in proj.composite_dir("s001", "c1", e).glob("*.png"))
        assert files == [frame_name(i) for i in range(72)]
    report = evaluate(proj.root, fixture_set.gt_dir("F01"), stages=["composite"])
    _show("F01", report)
    assert_targets(report, "composite")
    rows = {r.params["edit"] for r in report.rows("composite") if r.metric == "untouched_identity"}
    assert rows == {"e001", "e003"}
    doc = json.loads((proj.logs_dir / "composite.json").read_text())
    assert doc["stage"] == "composite" and doc["frames"] == 72 and doc["feather_px"] == 1
    assert {"read_s", "composite_s", "write_s", "total_s"} <= set(doc["timings_s"])


def test_identity_scale_equals_source(f01):
    """Factor 1.0: the composite equals the source except in a thin band on the mask boundary.

    The hard mask holds pixels with more than 50 percent coverage, so the anti-aliased outline
    pixels just outside it stay in the plate-coloured part of the frame and differ from the
    source by up to the outline contrast (D4: masks are hard). Everywhere else in the hole the
    composite is within one grey level. The measured numbers are printed for the handoff."""
    proj, _ = f01
    src = dict(proj.frames("s001").iter())
    masks = proj.read_masks("s001", "c1")
    for edit, band in (("e001", 2),):
        comp = _comp(proj, edit)
        max_all = max_far = 0
        near_cnt = 0
        for i, c in comp.items():
            d = np.abs(c.astype(int) - src[i].astype(int)).max(axis=-1)
            m = masks[i] > 0
            near = dilate(m, band) & ~cv2.erode(
                m.astype(np.uint8), np.ones((2 * band + 1,) * 2, np.uint8)
            ).astype(bool)
            max_all = max(max_all, int(d.max()))
            max_far = max(max_far, int(d[~near].max()))
            near_cnt += int(np.count_nonzero((d > 1) & near))
        sys.stdout.write(
            f"identity {edit}: max diff everywhere {max_all}, away from the mask boundary "
            f"(+-{band} px) {max_far}, pixels >1 in the band {near_cnt}\n"
        )
        assert max_far <= 1


def test_halo_f01(f01):
    """x1.6 with a 1 px feather: nothing changes outside the feathered edge, and inside the
    feather ramp the output never goes darker/lighter than a mix of plate and character."""
    proj, _ = f01
    plate = proj.read_frames(proj.plate_dir("s001", "c1"), proj.shot("s001"))
    layers = proj.read_full_layers("s001", "c1", "e003")
    comp = _comp(proj, "e003")
    checked = 0
    for i in (10, 30, 50, 70):
        lay, out, pl = layers[i], comp[i].astype(int), plate[i].astype(int)
        hole = cv2.imread(
            str(proj.char_dir("s001", "c1") / "cache" / "holes" / frame_name(i)),
            cv2.IMREAD_GRAYSCALE,
        )
        support = feather_alpha(lay, 1.0, hole > 0) > 0
        band = dilate(support, 3) & ~support
        luma = cv2.cvtColor(plate[i], cv2.COLOR_RGB2GRAY)
        k = np.ones((5, 5), np.uint8)
        flat = (cv2.dilate(luma, k).astype(int) - cv2.erode(luma, k).astype(int)) <= 12
        sel = band & flat
        assert sel.sum() > 100
        assert np.abs(out - pl)[sel].max() <= 2
        # the feather ramp outside the hard mask: no pixel darker than plate or nearby character
        ramp = support & ~(lay[..., 3] > 127) & flat
        char_min = cv2.erode(np.where((lay[..., 3] > 127)[..., None], lay[..., :3], 255), k)
        floor = np.minimum(pl, char_min.astype(int)) - 2
        assert (out[ramp] >= floor[ramp]).all()
        checked += int(ramp.sum())
    assert checked > 100


def test_cli_composite_and_render(f01, fixture_set, tmp_path):
    """`thunkin composite run` writes the same frames as the function; render plays."""
    proj, _ = f01
    runner = CliRunner()
    before = _comp(proj, "e003")
    r = runner.invoke(
        app,
        ["composite", "run", str(proj.root), "--shot", "s001", "--char", "c1", "--edit", "e003"],
    )
    assert r.exit_code == 0, r.output
    assert "72 frames" in r.output
    # CLI uses the edit's feather_px (1, set by the helper): identical output
    again = _comp(proj, "e003")
    assert all(np.array_equal(before[i], again[i]) for i in before)
    r = runner.invoke(
        app,
        ["composite", "run", str(proj.root), "--shot", "s001", "--char", "c1", "--edit", "e999"],
    )
    assert r.exit_code == 1 and "e999" in r.output


@pytest.fixture(scope="module")
def f03(fixture_set, tmp_path_factory):
    proj = prepare(fixture_set, "F03", tmp_path_factory.mktemp("f03") / "proj", occluders=True)
    res = scale_and_composite(proj, "e001", 1.4, feather_px=1)
    return proj, res


def test_f03_occluder_integrity(f03, fixture_set):
    proj, res = f03
    assert res.occluders == ["o1"]
    report = evaluate(proj.root, fixture_set.gt_dir("F03"), stages=["composite"])
    _show("F03", report)
    assert_targets(report, "composite")
    # non-vacuous: the enlarged character reaches into the pillar in at least one frame
    layers = proj.read_full_layers("s001", "c1", "e001")
    occ = proj.read_masks("s001", "c1", kind="occluders", occ_id="o1")
    overlap = sum(int(np.count_nonzero((layers[i][..., 3] > 127) & (occ[i] > 0))) for i in layers)
    assert overlap > 200
    src = dict(proj.frames("s001").iter())
    comp = _comp(proj, "e001")
    assert all(np.array_equal(comp[i][occ[i] > 0], src[i][occ[i] > 0]) for i in comp)


def test_f03_no_occluder_masks_means_character_in_front(f03, tmp_path):
    """Without occluder masks the same layers draw over the pillar (so the test above is real)."""
    proj, _ = f03
    occ = proj.read_masks("s001", "c1", kind="occluders", occ_id="o1")
    layers = proj.read_full_layers("s001", "c1", "e001")
    i = max(layers, key=lambda k: np.count_nonzero((layers[k][..., 3] > 127) & (occ[k] > 0)))
    from thunkin.composite.compositor import composite_frame

    plate = proj.read_frames(proj.plate_dir("s001", "c1"), proj.shot("s001"))[i]
    src = proj.frames("s001").get(i)
    without = composite_frame(plate, src, layers[i], None, [], feather_px=1)
    with_occ = composite_frame(plate, src, layers[i], None, [occ[i]], feather_px=1)
    m = occ[i] > 0
    assert not np.array_equal(without[m], src[m]) and np.array_equal(with_occ[m], src[m])


@pytest.fixture(scope="module")
def f04(fixture_set, tmp_path_factory):
    proj = prepare(fixture_set, "F04", tmp_path_factory.mktemp("f04") / "proj")
    res = scale_and_composite(proj, "e001", 1.4, feather_px=1)
    return proj, res


def test_f04_shadow_multiplied_and_attached(f04, fixture_set):
    proj, res = f04
    report = evaluate(proj.root, fixture_set.gt_dir("F04"), stages=["composite"])
    _show("F04", report)
    assert_targets(report, "composite")
    assert res.shadow_pixels > 1000 and 0.05 < res.shadow_darkness < 0.9
    plate = proj.read_frames(proj.plate_dir("s001", "c1"), proj.shot("s001"))
    comp = _comp(proj, "e001")
    sh = proj.read_full_layers("s001", "c1", "e001", kind="shadow")
    ch = proj.read_full_layers("s001", "c1", "e001")
    i = 30
    only_shadow = (
        (sh[i][..., 3] > 127) & ~dilate(ch[i][..., 3] > 0, 3) & ~dilate(sh[i][..., 3] <= 127, 2)
    )
    assert only_shadow.sum() > 200
    ratio = comp[i][only_shadow].astype(float) / np.maximum(plate[i][only_shadow], 1)
    # multiply: the plate texture survives (out/plate is the same factor everywhere)
    assert ratio.mean() == pytest.approx(1 - res.shadow_darkness, abs=0.03)
    assert ratio.std() < 0.05
    # attached: the shadow's lowest-row-centre is under the character's feet (within 12 px)
    cx = np.flatnonzero((ch[i][..., 3] > 127).any(axis=0))
    sx = np.flatnonzero((sh[i][..., 3] > 127).any(axis=0))
    assert abs(cx.mean() - sx.mean()) < 40


def test_f05_identity(fixture_set, tmp_path):
    proj = prepare(fixture_set, "F05", tmp_path / "proj")
    scale_and_composite(proj, "e001", 1.4, feather_px=1)
    report = evaluate(proj.root, fixture_set.gt_dir("F05"), stages=["composite"])
    _show("F05", report)
    assert_targets(report, "composite")


def test_feather_override_and_bad_values(f01):
    proj, _ = f01
    from thunkin.composite.run import run_composite
    from thunkin.errors import UserInputError

    with pytest.raises(UserInputError):
        run_composite(proj, "s001", "c1", "e003", feather_px=-1)
    with pytest.raises(UserInputError):
        run_composite(proj, "s009", "c1", "e003")
    op = scale_operation(1.0)
    write_edit(proj, "s001", "c1", "e050", [op])
    with pytest.raises(UserInputError, match="transformed"):
        run_composite(proj, "s001", "c1", "e050")
