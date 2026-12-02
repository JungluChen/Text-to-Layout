## Summary

<!-- One topic only. What does this PR change, and why? Link the tracking issue: Fixes #<n>. -->

Fixes #

## Small-PR checklist

- [ ] Single topic: this PR does one thing (no drive-by refactors, no unrelated fixes).
- [ ] Size: target < 500 lines changed (code + tests, excluding generated files). If larger, explain why it cannot be split.
- [ ] Reproduce-before-edit: for a bug fix, I followed `AGENTS.md`'s reproduce-before-edit policy and pasted the reproduction command and its before/after output in the linked issue.
- [ ] Tests: new/changed behaviour has a test, or I explain in the issue why it cannot be tested.
- [ ] Evidence: if this PR touches showcase evidence, status files, or README claims, the affected `--check` gates pass and generated files were regenerated with their generator (not hand-edited).
- [ ] No legacy drift: I did not change frozen `src/text_to_gds/` unless the linked issue explains why it is unavoidable.

## CI

<!-- Merge requires ci.yml `test` + `quality-gates` green on this PR. Do not merge on a red CI. -->

- [ ] `ci.yml` — `test` job green
- [ ] `ci.yml` — `quality-gates` job green
- [ ] CI is green (author merges on green CI; no second reviewer — solo project)

## Notes for the reviewer

<!-- Anything the reviewer should check first: risky areas, known limitations, follow-up issues. -->
