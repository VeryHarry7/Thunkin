# thunkin.composite

Puts the transformed character back on the clean plate, restores occluders on top, and feathers
the edges without halos (WP-06). The video is assembled by `thunkin.render` (see its README).

```
thunkin composite run <project> --shot s001 --char c1 --edit e001 [--feather-px 1] [--shadow-darkness 0.4]
thunkin render <project> --edit e001 [--compare]
```

`composite run` needs the plate (`thunkin plate build`) and the transformed layers
(`thunkin transform run`) and writes `edits/<edit>/composite/%06d.png` for every frame of the shot
plus `logs/composite.json` (timings, the feather and shadow darkness used, the occluders applied).

## Layering

```
  plate (clean, RGB)                      shots/<s>/characters/<c>/plate/
     |
     |  x (1 - a_shadow * darkness)       transformed/shadow      MULTIPLIED, colour ignored
     v
  + shadow
     |
     |  over, matte a_char                transformed/character   feathered alpha
     v
  + character
     |
     |  out[occ] = SOURCE[occ]            masks/occluders/<id>    in user order, hard copy
     v
  composite frame (RGB)                   edits/<edit>/composite/
```

The compositor (`compositor.py`) is a pure function of full-frame RGBA layers. It does not know
how a layer was made, so the Phase 2 mesh warp and Phase 4 regenerated layers go through it
unchanged.

### Matte (`feather_alpha`)

1. hard mask = layer alpha > 127;
2. blur it with a Gaussian of sigma `feather_px` (edit.json `composite.feather_px`, default 2;
   `--feather-px` overrides; 0 = hard edges);
3. set alpha to 1 everywhere inside the hard mask eroded by `ceil(feather_px)` px, so the interior
   is never translucent (ARCHITECTURE section 7);
4. alpha is never below 0.5 on a hard-mask pixel (our addition: stops 1-3 px limbs from fading);
5. alpha is 0 wherever neither the layer's own alpha nor the plate's recorded hole
   (`cache/holes/`) is set. This is what keeps pixels the pipeline treats as untouched
   bit-identical to the source (`untouched_identity`). Without the hole cache the feather is
   bounded by the layer alpha alone and its outer half disappears (a warning is logged).

Colour: a layer's colour outside its hard mask is undefined (usually black), so blending it into
the feather band would draw a dark ring. Outside the hard mask the compositor uses the Gaussian
average of the colours inside it (`extend_colour`); the character's own pixels are never touched.

### Shadow

`out = out * (1 - a * darkness)` on the plate, with `a` the feathered shadow matte. Darkness is
estimated once per shot: `1 - sum(luma(source)) / sum(luma(plate))` over pixels in the original
shadow mask and not in the character mask, pooled over all frames, clipped to [0, 0.95]. With no
shadow mask (or under 50 usable pixels) it is 0.35 and a warning is logged. `--shadow-darkness`
overrides it (a per-edit `edit.json` field can follow; the schema does not have one yet).

### Occluders

Every `masks/occluders/<id>` is copied from the **source** frame over the result, in the order of
`prompts.json["occluders"]`, then any remaining directories by name. They are therefore
bit-identical to the source (`occluder_integrity` 1.0 on F03).

## Known limitations

- **Occluder edges.** Occluders keep their original anti-aliased edges against whatever was behind
  them originally. Hard occluder masks also miss the partly covered edge pixels, which stay
  plate-coloured. With a character much bigger than the original behind an occluder, the edge
  mixes the old and new background: a thin line along the occluder boundary.
- **Identity is not exact at the mask boundary.** Masks are hard (more than 50 percent coverage),
  so anti-aliased outline pixels just outside the mask belong to the plate, not the layer. A
  factor 1.0 composite therefore equals the source to within 1 grey level everywhere in the hole
  except in a band of about 2 px around the mask boundary, where it differs by up to 78 grey
  levels on F01 (hard edges) and 83 with a 1 px feather. A soft matte from segmentation would
  remove this.
- **Eyelines and contact.** A resized character keeps its pose: where it looks, what it touches
  or holds, and what it casts a shadow on are not adjusted. Contact with other characters or
  props is not re-solved.
- **Line weight.** Scaled outlines scale with the character (thicker when enlarged); the
  compositor does not renormalise them. See transform README and DECISIONS O3.
- Shadow darkness is one scalar per shot (luminance only): coloured or gradient shadows are
  approximated by a uniform multiply; a shadow that grows into a texture shows the plate's
  texture, not the original's.
- Feather is isotropic and fixed in pixels: on 640x360 frames 1 px is advisable, 2 px gets soft.
- All frames of a shot are held in memory (plate, layers, source, outputs).
