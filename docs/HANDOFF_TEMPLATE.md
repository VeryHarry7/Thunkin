# Handoff report — WP-XX <title>

Use this as the PR description. Every section is required; write "none" rather than deleting a section.

## Status
One of: **complete** / **complete with gaps** / **blocked**. One sentence on why.

## What was built
Bullet list of deliverables from the brief, each marked done / partial / not done, with the file paths.

## Backends added
| Backend | Device | Weights size | License | Runs in CI? |
|---|---|---|---|---|

## Measured results
Paste the relevant rows of the eval report (`reports/<date>.md`). Numbers must come from a run, not an estimate. Link the contact sheets.

| Metric | Fixture(s) | Target | Measured | Pass |
|---|---|---|---|---|

Wall time per stage from `logs/<stage>.json`, with the machine spec (cores, RAM, GPU or none).

## Contract changes
Any change to `ARCHITECTURE.md` contracts or `Protocol` signatures, with the reason. "none" if none.

## Known gaps
Everything below target, skipped, flaky, or not run (and why). This section is where honesty lives; an empty one on a hard package is a red flag to reviewers.

## Decisions made inside the package
Model choice, parameters, trade-offs, and why. Anything a future worker would otherwise have to rediscover.

## Suggestions for the planning docs
Contract changes you'd propose, closed decisions you'd reopen (with evidence), open questions you can now answer.

## How to verify
Exact commands a reviewer runs to reproduce the measured results.

## Next package notes
Anything the packages that depend on this one need to know that isn't already in the contract.
