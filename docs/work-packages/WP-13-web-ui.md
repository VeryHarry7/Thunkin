# WP-13 — Local web UI (stretch)

Phase 2+ · Effort L · Risk Low · GPU no · Depends on: WP-07 (M1) · Unblocks: nothing

## Goal
A local, single-user web UI over the Python API so a non-technical user can: load a clip, see shots, click a character (and shadow, occluders), confirm the mask overlay, set scale and proportion sliders, preview at low resolution, and render.

## Read first
`DECISIONS.md` O1; PRD user stories U1–U8.

## Deliverables
1. Backend: FastAPI (or Gradio — decide and record in `DECISIONS.md`) exposing the stages as endpoints that operate on a project directory; long stages run in a background thread with a progress endpoint. No auth, binds to localhost only; say so on startup.
2. Frontend: frame scrubber; click-to-add positive/negative points with a live mask overlay (re-run segmentation on change, debounce); shadow/occluder modes; control-point placement for Phase 2 with draggable points; sliders bound to `edit.json`; preview and render buttons; side-by-side player.
3. `thunkin ui <project>` launches it.
4. Smoke tests with Playwright against a fixture project: load, click, see a mask, set scale, render preview. Keep it under 2 minutes in CI.
5. README with screenshots from a fixture project (no real clips).

## Notes
- Mask correction UX is the whole point. Spend the time on fast feedback after a click, not on styling.
- Everything the UI does must be reproducible from the CLI with the same project directory; the UI writes the same files.
