"""Photometric shadow (thunkin/segment/shadow.py) on small synthetic clips; numpy only."""

import cv2
import numpy as np
import pytest

from thunkin.segment.shadow import (
    ShadowParams,
    estimate_background,
    filter_by_darkening,
    photometric_shadow,
)
from thunkin.types import PointPrompt

H, W, N = 96, 160, 12


def _floor(seed: int = 0) -> np.ndarray:
    """A textured, coloured floor: random planks of different brown-green tones plus noise."""
    rng = np.random.default_rng(seed)
    img = np.zeros((H, W, 3), np.float32)
    for y0 in range(0, H, 8):
        img[y0 : y0 + 8] = rng.uniform(60, 220, 3)
    img += rng.normal(0, 12, (H, W, 3))
    return np.clip(img, 0, 255).astype(np.float32)


def _clip(
    *, shadow: str = "multiply", dark: float = 0.5, pan: bool = False
) -> tuple[dict, dict, dict]:
    """(frames, character masks, GT shadow masks) for a box figure walking right.

    shadow: "multiply" (soft, the floor scaled by 1 - a * dark), "painted" (a flat blue-grey
    shape in its own colour), or "none"."""
    floor = _floor()
    frames, chars, gts = {}, {}, {}
    for t in range(N):
        x = 20 + 9 * t
        bg = np.roll(floor, 3 * t, axis=1) if pan else floor
        a = np.zeros((H, W), np.float32)
        cv2.ellipse(a, (x + 10, 70), (18, 5), 0, 0, 360, 1.0, -1, cv2.LINE_AA)
        a = cv2.GaussianBlur(a, (0, 0), 1.5)
        char = np.zeros((H, W), bool)
        char[30:70, x : x + 12] = True
        img = bg.copy()
        if shadow == "multiply":
            img = img * (1.0 - dark * a)[..., None]
        elif shadow == "painted":
            img[a >= 0.5] = (70, 80, 140)
        img[char] = (230, 40, 40)
        frames[t] = np.clip(img, 0, 255).astype(np.uint8)
        chars[t] = np.where(char, 255, 0).astype(np.uint8)
        gt = (a >= 0.5) & ~char if shadow != "none" else np.zeros((H, W), bool)
        gts[t] = np.where(gt, 255, 0).astype(np.uint8)
    return frames, chars, gts


def _iou(pred: dict, gt: dict) -> float:
    s = []
    for t in gt:
        p, g = pred[t] > 0, gt[t] > 0
        if (p | g).any():
            s.append(np.count_nonzero(p & g) / np.count_nonzero(p | g))
    return float(np.mean(s))


def _contract(masks: dict) -> None:
    assert sorted(masks) == list(range(N))
    for m in masks.values():
        assert m.dtype == np.uint8 and m.shape == (H, W) and np.isin(m, (0, 255)).all()


@pytest.mark.parametrize("dark", [0.3, 0.5, 0.7])
def test_soft_multiplicative_shadow_is_found_at_half_darkness(dark):
    frames, chars, gt = _clip(dark=dark)
    masks, rec = photometric_shadow(frames, chars, [PointPrompt(5, 75, 70, 1)])
    _contract(masks)
    assert _iou(masks, gt) > 0.9, rec
    assert rec["frames_with_shadow"] == N and rec["frames_without_static_background"] == 0
    assert rec["core_ratio_median"] == pytest.approx(1 - dark, abs=0.08)
    assert not any((masks[t] > 0)[chars[t] > 0].any() for t in masks)  # never on the character


def test_no_shadow_gives_empty_masks():
    frames, chars, _ = _clip(shadow="none")
    masks, rec = photometric_shadow(frames, chars, [PointPrompt(5, 75, 72, 1)])
    _contract(masks)
    assert rec["frames_with_shadow"] == 0


def test_painted_shadow_in_its_own_colour_is_not_guessed():
    """A blue-grey shape over a warm floor is not a darkening: nothing rather than a wrong mask."""
    frames, chars, _ = _clip(shadow="painted")
    masks, rec = photometric_shadow(frames, chars)
    assert rec["frames_with_shadow"] == 0


def test_moving_camera_frames_are_flagged_not_guessed():
    frames, chars, _ = _clip(pan=True)
    masks, rec = photometric_shadow(frames, chars)
    assert rec["frames_without_static_background"] >= N - 2
    assert len(rec["moving_frames"]) == rec["frames_without_static_background"]
    assert all(not masks[t].any() for t in rec["moving_frames"])


def test_negative_click_removes_its_component():
    frames, chars, gt = _clip()
    neg = [PointPrompt(t, 20 + 9 * t + 10, 70, 0) for t in range(N)]
    masks, _ = photometric_shadow(frames, chars, neg)
    assert not any(masks[t].any() for t in range(N))


def test_background_ignores_the_character_and_its_shadow():
    frames, chars, _ = _clip()
    bg, valid, diffs = estimate_background(frames, chars, ShadowParams())
    floor = _floor()
    assert valid.mean() > 0.95
    err = np.abs(bg - np.clip(floor, 0, 255).astype(np.uint8))[valid].mean()
    assert err < 1.0
    assert max(diffs.values()) < 1.0


def test_filter_keeps_only_the_darkened_part_of_a_proposal():
    """A proposal that spills onto the floor (the shadow plus a floor slab) is cut back."""
    frames, chars, gt = _clip()
    proposal = {}
    for t in range(N):
        m = gt[t].copy()
        m[74:90, :] = 255  # undarkened floor below the shadow
        proposal[t] = m
    masks, _ = filter_by_darkening(proposal, frames, chars)
    _contract(masks)
    assert _iou(proposal, gt) < 0.5 < 0.85 < _iou(masks, gt)
