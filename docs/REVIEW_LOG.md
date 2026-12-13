# Review log

Record of each work package review and merge into the integration branch. The project lead was away for the entries marked "reviewed by: planning agent"; those merges stand in for the human review step and should be spot-checked by the lead.

| Date | WP | Branch | Verdict | Reviewed by | Notes |
|---|---|---|---|---|---|
| 2026-12-13 | WP-00 | `claude/wp-00-scaffold` @ `4134d8b` | Merged | planning agent | Lint and 21 tests reproduced in a fresh venv. `types.py` matches ARCHITECTURE §5 verbatim. No torch; no model identifiers. Known gaps accepted: CI not yet observed running on GitHub; PRD §6.1 input limits (60 s, 1080p, PNG-dir input) not enforced — assigned to WP-07. Doc suggestions folded into ARCHITECTURE §2. |
| 2026-12-13 | WP-02 | `claude/wp-02-shots` @ `c431cff` | Merged | planning agent | Lint and 40 tests reproduced with `[shots]` extra. Histogram backend is own code with documented formula; adaptive threshold favours missed cuts over spurious ones per brief. Real-fixture checks (F08, F01–F07) owed to WP-07 via `tests/shots_helpers.check_shot_detection`. Doc suggestions folded into EVALUATION §4 and ARCHITECTURE §8. Note: worker reported its worktree started at the initial commit and rebased onto the integration branch itself; verified branch base is correct. |
| 2026-12-13 | WP-01 | `claude/wp-01-fixtures` @ `18e6185` | Merged | planning agent | Lint and 124 tests reproduced on the merged tree (WP-01 + WP-02); `cli.py` additive conflict resolved. Contact sheets for F03/F04 inspected: figure, shadow, occluder and GT background distinct. GT conventions (visible masks, anchor fields, confidence) recorded in EVALUATION §2. Open: `Project` helper for creating a project from a frame directory (handed to WP-07 with the PNG-dir input requirement). |
