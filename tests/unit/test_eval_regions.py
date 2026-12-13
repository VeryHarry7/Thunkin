import numpy as np

from thunkin.eval.regions import composite_region, hard_mask, hole_mask


def test_hole_mask_dilates_character_and_shadow_union():
    ch = np.zeros((40, 40), np.uint8)
    ch[10, 10] = 255
    sh = np.zeros_like(ch)
    sh[30, 30] = 255
    hole = hole_mask(ch, sh, margin_px=3)
    assert hole[10, 13] and not hole[10, 14]  # radius 3 reaches 3 px away, not 4
    assert hole[30, 27] and not hole[30, 26]
    assert hole_mask(ch, None, margin_px=0).sum() == 1


def test_composite_region_is_hole_union_layer_alpha():
    hole = np.zeros((6, 6), bool)
    hole[0, 0] = True
    char = np.zeros((6, 6, 4), np.uint8)
    char[1, 1, 3] = 1  # any non-zero alpha counts
    shadow = np.zeros((6, 6, 4), np.uint8)
    shadow[2, 2, 3] = 255
    region = composite_region(hole, char, shadow, None)
    assert region.sum() == 3 and region[0, 0] and region[1, 1] and region[2, 2]
    assert composite_region(hole).sum() == 1


def test_hard_mask_threshold():
    layer = np.zeros((1, 3, 4), np.uint8)
    layer[0, :, 3] = [127, 128, 255]
    assert hard_mask(layer).tolist() == [[0, 255, 255]]
