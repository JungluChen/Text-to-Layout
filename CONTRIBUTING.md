# Contributing

Text-to-GDS is an open-source local EDA toolkit. Contributions should keep the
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

Validate installable skill and plugin outputs after changing `src/`, `skills/`,
`examples/`, `drc/`, or plugin metadata:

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
- **At least one reviewer** who is not the author must approve before merge.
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

- Keep generated `.gds`, DRC reports, sidecars, and simulation JSON under
  `workspace/artifacts/`.
- Prefer registered PCells over raw polygons in agent-facing workflows.
- Put raw geometry generation inside reviewed PCell implementations.
- Keep layer tuples, material assumptions, critical current density, and DRC
  thresholds explicit.
- Do not claim a real foundry DRC or simulator run unless that adapter actually
  executed.
- Update tests when changing MCP tool return schemas, PCell parameters, or
  simulation formulas.

## Useful Contribution Areas

- Process-specific layer maps.
- Real KLayout `.drc` decks.
- Additional superconducting PCells.
- JosephsonCircuits.jl, JoSIM, WRSPICE, or EM extraction adapters.
- Visual review tools for generated GDS and semantic sidecars.
