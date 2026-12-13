"""Lift the character and its shadow off the source frames as RGBA layers.

`extract_layers` writes the cropped `layers/character` and `layers/shadow` (plus `index.json`)
through `Project.write_layers`. Alpha is the hard mask (0 or 255); the compositor feathers later
(ARCHITECTURE section 7). Colour is the source pixel under the mask and 0 elsewhere.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np

from thunkin.io.project import Project
from thunkin.types import Frame, Layer, Mask

log = logging.getLogger("thunkin.transform")


def make_layer(frame: Frame, mask: Mask) -> Layer:
    """Full-frame RGBA: source colour where the mask is set, fully transparent elsewhere."""
    on = mask > 0
    out = np.zeros(frame.shape[:2] + (4,), np.uint8)
    out[on, :3] = frame[on]
    out[on, 3] = 255
    return out


@dataclass
class Layers:
    character: dict[int, Layer]
    shadow: dict[int, Layer]
    masks: dict[int, Mask]  # the character masks the layers were cut with
    has_shadow: bool


def extract_layers(project: Project, shot: str, char: str) -> Layers:
    """Build and write the character and shadow layers for every frame of `shot`.

    Shadow masks are optional (ARCHITECTURE section 2); without them the shadow layers are
    written fully transparent so every frame still has every file. Returns the full-frame layers
    and the character masks for the transform step.
    """
    masks = project.read_masks(shot, char)
    has_shadow = project.masks_dir(shot, char, "shadow").is_dir()
    shadow_masks = project.read_masks(shot, char, kind="shadow") if has_shadow else None
    span = project.shot(shot)
    char_layers: dict[int, Layer] = {}
    shadow_layers: dict[int, Layer] = {}
    for i, frame in project.frames(span, cache_size=1).iter():
        char_layers[i] = make_layer(frame, masks[i])
        if shadow_masks is not None:
            shadow_layers[i] = make_layer(frame, shadow_masks[i])
        else:
            shadow_layers[i] = np.zeros(frame.shape[:2] + (4,), np.uint8)
    if not has_shadow:
        log.info("shot %s/%s: no shadow masks; shadow layers are transparent", shot, char)
    project.write_layers(shot, char, char_layers, kind="character")
    project.write_layers(shot, char, shadow_layers, kind="shadow")
    return Layers(char_layers, shadow_layers, masks, has_shadow)
