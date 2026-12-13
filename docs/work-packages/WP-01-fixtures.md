# WP-01 — Synthetic fixture generator with ground truth

Phase 0 · Effort M · Risk Low · GPU no · Depends on: WP-00 · Unblocks: WP-03, WP-04, WP-05, WP-06, WP-08, WP-09, WP-12

## Goal
Produce the ten fixture clips in `EVALUATION.md` §2 procedurally, each with exact ground truth, so every later stage can be tested without any copyrighted media. This package decides whether the rest of the project can be measured; take the ground-truth exports seriously.

## Read first
`EVALUATION.md` §1–§2, `ARCHITECTURE.md` §2 (fixtures are written as project directories plus a `gt/` sibling).

## Deliverables
1. `thunkin/fixtures/figure.py`: a parametric 2D cartoon figure — head (circle), torso (rounded rect), upper/lower arms and legs (capsules), feet — defined by a small skeleton of named joints matching the control-point names in `ARCHITECTURE.md` §3.4. Flat fill colors, 2 px dark outline, optional soft drop shadow (elliptical, blurred, multiplied onto the floor). A `walk_cycle(t)` and `jump(t)` pose function.
2. `thunkin/fixtures/background.py`: procedurally "painted" backgrounds — gradient sky, textured ground, a few rectangles/ellipses as props with slight noise so inpainting is non-trivial. Deterministic from a seed. Must support horizontal panning by rendering a wider plate and cropping.
3. `thunkin/fixtures/scenes.py`: one function per fixture F01–F10, each returning per-frame `(rgb, char_mask, shadow_mask, background_rgb, anchor_xy, control_points, occluder_masks)`.
4. `thunkin/fixtures/export.py`: writes each fixture as a complete project directory (via `Project.create` from a rendered MP4 **and** also writes `source/frames` directly so frames are lossless, then verifies they match), plus `gt/` containing `masks/character`, `masks/shadow`, `masks/occluders/<id>`, `background/%06d.png`, `anchor.json`, `control_points.json`, `shots.json` (cut frames), and default `prompts.json` files (sensible positive click on the torso at a middle frame, negative click on the second figure in F09, shadow click in F04, occluder clicks in F03) so stages can run with no user input.
5. CLI: `thunkin fixtures generate --out <dir> [--only F01,F03] [--seed 0]`.
6. `tests/unit/test_fixtures.py`: every fixture generates; masks are 0/255; `background` has no figure pixels where the mask is set (compare to a render with the figure hidden); anchor y equals the lowest mask row in grounded frames; control points lie inside the character mask; F08 has exactly one cut at the recorded frame; total generation time < 60 s.
7. A pytest session fixture `fixture_set(tmp_path_factory)` in `tests/conftest.py` that generates all ten once per test session for other packages to use.
8. Contact sheet script `scripts/fixture_sheet.py` rendering one PNG per fixture with four sample frames and their GT masks, so reviewers can eyeball them.

## Acceptance
- All tests pass; `thunkin fixtures generate` produces ten valid project directories.
- Contact sheets look like simple but recognisable cartoon shots. A human can tell the figure, shadow, and occluder apart.

## Notes and traps
- Render with anti-aliasing (supersample 2× and downsample) so outlines look like real animation and masks have real edge cases. Derive the hard GT mask from the supersampled coverage > 50%.
- The F06 thin-limb figure needs 3 px limbs *at output resolution* and a background with similar-colored detail behind it; otherwise it doesn't test anything.
- In F03, the pillar occludes the *whole* figure for ≥ 8 frames so trackers must survive a full occlusion.
- In F05, the jump must be high enough that a naive bottom-of-mask anchor would move by ≥ 40 px.
- The shadow in F04 must overlap floor texture so that scaling the character without scaling the shadow is visibly wrong.
- Don't make the figures cute at the expense of the tests. Simple and correct beats pretty.
