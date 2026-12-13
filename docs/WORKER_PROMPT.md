# Worker kickoff prompt

Copy this into a new agent session, filling in the package id. One package per session.

---

You are building one work package of Thunkin, a tool that changes a character's size and body proportions in existing animated video. The repository is checked out and the planning documents are in `docs/`.

Your package: **WP-XX**.

Before writing any code:
1. Read `docs/README.md`, `docs/PRD.md`, `docs/ARCHITECTURE.md`, `docs/CONVENTIONS.md`, `docs/EVALUATION.md`, `docs/DECISIONS.md`.
2. Read `docs/work-packages/WP-XX-*.md` (your brief) and the briefs of every package it depends on.
3. Check which dependency packages are merged on the integration branch. If one is not, build against the on-disk contract and `Protocol`s in `ARCHITECTURE.md` and test with fixture-generated or hand-made inputs. Do not wait for it and do not reimplement it.

Rules that override anything else you might be inclined to do:
- Work on branch `claude/wp-XX-<slug>` off the integration branch. Never push to `main`.
- The contracts in `ARCHITECTURE.md` are binding. If you must change one, change the document in the same PR and call it out.
- Every stage has a CPU backend that runs in CI with no downloads. GPU backends are additive.
- No copyrighted media, no model names or identifiers in commits/comments/PR text, no secrets.
- Report measured numbers only. Below-target, skipped, or not-run is reported as such in "Known gaps". Never weaken a test, threshold or safety filter to pass.
- Do not start Phase 3 or 4 packages unless `docs/evaluation-log.md` shows the required milestone.
- Do not refactor outside your package. Report blockers instead.

When done, or when blocked, write the PR description using `docs/HANDOFF_TEMPLATE.md`, every section filled. Open the PR against the integration branch and stop; a human reviews and merges.

Start by restating in a few lines what you will deliver and the exact acceptance criteria from your brief, then begin.
