# Contributing

Text-to-Layout is an open-source local EDA toolkit. The supported product
path is the `textlayout` package; see [ARCHITECTURE.md](ARCHITECTURE.md)
for the naming (repository Text-to-Layout, distribution `text-to-gds`,
product package `textlayout`). Contributions should keep the
agent workflow local-first, reproducible, and explicit about process
assumptions.

## Development Setup

```powershell
py -3 -m pip install --user uv
py -3 -m uv sync
```

## Checks

Run these before opening a pull request:

```powershell
py -3 -m uv run python -m compileall src scripts examples
py -3 -m uv run pytest
py -3 -m uv run ruff check .
py -3 -m uv run mypy src/textlayout
```

Validate installable skill and plugin outputs (legacy `text-to-gds`
skills/plugin surface — see `AGENTS.md` "Frozen legacy") after changing
`src/`, `skills/`, `examples/`, `drc/`, or plugin metadata:

```powershell
py -3 scripts\bundle_plugin.py
py -3 <path-to-codex-skills>\.system\plugin-creator\scripts\validate_plugin.py plugins\text-to-gds
py -3 <path-to-codex-skills>\.system\skill-creator\scripts\quick_validate.py skills\text-to-gds
py -3 <path-to-codex-skills>\.system\skill-creator\scripts\quick_validate.py plugins\text-to-gds\skills\text-to-gds
```

`<path-to-codex-skills>` is your local Codex/Claude skills root (for example
`%USERPROFILE%\.codex\skills` on Windows or `~/.codex/skills` on Linux/macOS),
not a path inside this repository.

## Small pull requests

This is a single-maintainer project, so keep every pull request small and
reviewable. The PR template (`.github/PULL_REQUEST_TEMPLATE.md`) encodes
these rules; the summary below is the human-readable version.

- **One topic per PR.** No drive-by refactors, no unrelated fixes bundled in.
- **Target < 500 lines changed** (code + tests, excluding generated files).
  If a change cannot be split below that, explain why in the PR description.
- **No second reviewer required.** This is a solo project: the author may
  merge once CI is green (see below). There is no second reviewer and no
  CODEOWNERS.
- **CI must be green before merge:** `ci.yml` `test` and `quality-gates`
  jobs on the PR. Do not merge on a red CI.
- **Link the tracking issue** with `Fixes #<n>` and follow the
  reproduce-before-edit policy in `AGENTS.md` for bug fixes.
- **Evidence, not hand edits:** if a PR touches showcase evidence, status
  files, or README claims, regenerate the affected files with their
  generator (never hand-edit `PROJECT_STATUS.md` or README `GENERATED`
  blocks) and make sure the relevant `--check` gates pass.
- **Draft PRs are not mergeable.** Open a draft while work is in progress;
  mark it ready only when the checklist above is complete.

## Contribution Guidelines

Product-path contributions target `src/textlayout` (see `AGENTS.md`).
The MCP-server surface (`src/text_to_gds`, `text-to-gds-*` skills) is
frozen — see `AGENTS.md` "Frozen legacy" — and the bullet below marked
legacy applies only to it.

## Single maintainer (bus-factor note)

This repository currently has one maintainer. As recorded in issue #6
(2026-12-02): the most recent 20 commits were all by one author, the
only pull request in the repository's history (#1, 2026-06-29) was merged
one minute after creation with no review record, and there has been no
second reviewer. There is currently **no backup maintainer and no
designated second reviewer**.

What that means in practice:

- If the maintainer is unavailable, there is nobody with both the access
  and the context to review and merge pull requests, cut a release, or
  answer a security report. Work can continue on forks and branches, but
  nothing can land on `main` and no release can be published until the
  maintainer returns or explicitly hands over access.
- A period of maintainer absence does not transfer any permission by
  itself: GitHub repository ownership, PyPI project ownership (see
  `docs/release-0.3.1-checklist.md`), and any signing keys stay with the
  maintainer until they delegate them.
- If you are contributing while the maintainer is away, keep pull requests
  small (see "Small pull requests" in the PR template), self-contained,
  and green on CI, so they are reviewable whenever the maintainer returns.
  Do not self-merge.

Decided 2026-12-02: this stays a solo project — there is no second
reviewer and no CODEOWNERS, and the author merges on green CI (see "Small
pull requests" above). Naming a backup maintainer remains an open option
(issue #6), but no backup exists today; do not assume one does.

- Keep generated `.gds`, DRC reports, sidecars, and simulation JSON under
  `workspace/artifacts/`.
- Prefer registered PCells over raw polygons in agent-facing workflows.
- Put raw geometry generation inside reviewed PCell implementations.
- Keep layer tuples, material assumptions, critical current density, and DRC
  thresholds explicit.
- Do not claim a real foundry DRC or simulator run unless that adapter actually
  executed.
- Update tests when changing MCP tool return schemas (legacy
  `src/text_to_gds` surface only), PCell parameters, or
  simulation formulas.

## Useful Contribution Areas

- Process-specific layer maps.
- Real KLayout `.drc` decks.
- Additional superconducting PCells.
- JosephsonCircuits.jl, JoSIM, WRSPICE, or EM extraction adapters.
- Visual review tools for generated GDS and semantic sidecars.

