# AGENTS.md — Text-to-Layout

**Document class: MANUAL_DOCUMENTATION.** This file defines repository agent
rules; current execution evidence lives in [PROJECT_STATUS.md](PROJECT_STATUS.md)
and generated [platform reports](docs/platforms/).

**Version:** 2.2
**Updated:** 2026-12-06

> Version 2.0 (2026-06-24) described the frozen legacy package
> `src/text_to_gds` (SOP-0..SOP-11) as if it were the product. That was
> stale: the supported product path is **`src/textlayout`**, as defined in
> [ARCHITECTURE.md](ARCHITECTURE.md). This revision describes only the
> product path; the legacy material is reduced to the short frozen note
> below (see issue #7).

Local-first EDA harness for superconducting quantum GDS layout. The product
path is deterministic Python — no LLM API calls, no fake data, and no network
calls except the explicitly user-requested, opt-out GitHub Releases update
check (prompt/link only; no telemetry and no silent download or install).
All verdicts are reproducible functions of inputs.

## Naming

Three names, one project (see [ARCHITECTURE.md](ARCHITECTURE.md)): the
repository is **Text-to-Layout**, the Python distribution on PyPI-style
installs is **`text-to-gds`** (historical), and the supported product package
is **`textlayout`**. `text_to_gds` is the frozen legacy package kept only as
the MCP-server surface.

## Mandatory reproduce-before-edit policy

Before changing any tracked file in response to a failure or unexpected result,
read and follow [the canonical diagnostic policy](docs/development/reproduce_before_edit.md).
The required sequence is:

`REPRODUCE → RERUN UNCHANGED → DIAGNOSE → EDIT → RERUN ORIGINAL COMMAND → RERUN AGAIN → REGRESSION`.

If the unchanged runs disagree, stop editing and investigate nondeterminism or
environment differences first. This policy is mandatory, not advisory.

## Codex review gate

**Hard rule (user, 2026-12-07, no exceptions):** a PR must wait for a
Codex review and confirm it has no problems before merging. A rebase,
conflict resolution, or regeneration after the last Codex review
invalidates that review — a fresh review is required before merge. This
extends the standing rule (user, 2026-12-03) to address Codex findings
and iterate until the review is clean; the rebase-invalidation clause
and the no-exceptions wording are the 2026-12-07 addition.

---

## Development Commands

```bash
py -3 -m uv sync                              # core install
py -3 -m uv sync --extra research             # all optional backends
uv run pytest                                  # full suite
uv run ruff check .                            # lint
uv run mypy src/textlayout                     # strict typing (product package)
uv run python scripts/validate_readme_claims.py  # README claim gate
uv run python scripts/check_external_tools.py # backend status
uv run python examples/zero_to_one_demos.py all
textlayout doctor                              # environment + solver health
textlayout prompt "Create a 0.6 pF IDC on silicon at 6 GHz with 2 um min gap" --out out/demo
python scripts/generate_showcase_examples.py --force   # regenerate examples/showcase
```

The `textlayout prompt` path runs a LangGraph pipeline (see
`src/textlayout/workflow/`): ParsePrompt → ValidateIntent → BuildLayoutDSL →
OptimizeParameters → GenerateGeometry → ExportArtifacts → KLayoutReadback →
GeometryVerification → PrepareFasterCap → RunFasterCapIfAvailable →
ParseSolverResult → CompareTarget (bounded retune loop) → RunCircuitChecks →
GenerateReport → UpdateShowcaseMetadata. Every run writes
`workflow_trace.json` and `klayout_readback.json`. LangGraph owns
orchestration only; deterministic Python owns all geometry and evidence.

## FasterCap (WSL on Windows) Guide

FasterCap is built and executed as a Linux ELF binary. Since the LangGraph
workflow upgrade, `textlayout` auto-detects the WSL ELF build from Windows and
invokes it through `wsl` with `/mnt/c/...` path translation — no manual WSL
session is needed for the product path. The manual WSL venv flow below remains
valid for debugging the solver directly.

Checklist:

- Verify the solver is a real ELF executable (not an object file): `file .tools/FasterCap/bin/FasterCap` must not report `relocatable`.
- Verify it runs: `./.tools/FasterCap/bin/FasterCap -bv` (FasterCap does not accept `--help`; use `-bv` or `-b?`).
- Do not mark FasterCap as `ready` in `.tools/simulators.json` unless the executable exists and a version/help probe runs successfully.
- Do not copy build artifacts using broad find patterns that can match `.o` files.

Local build patch:

- The repository applies a local-only patch to `.tools/FasterCap/CMakeLists.txt` with markers `# TEXTLAYOUT LOCAL PATCH BEGIN/END`.
- A backup is kept at `.tools/FasterCap/CMakeLists.txt.textlayout.bak`.

WSL IDC run (requires a WSL Python venv):

```bash
cd /mnt/c/Users/<you>/Desktop/Layout/text-to-gds
python3 -m venv .wsl-venv
source .wsl-venv/bin/activate
python -m pip install -U pip
pip install pydantic numpy pyyaml pillow matplotlib trimesh
PYTHONPATH=src python simulation/idc_fastercap/run_fastercap.py examples/benchmarks/01_idc_0p6pf/layout.json --out /tmp/fastercap_work --executable /mnt/c/Users/<you>/Desktop/Layout/text-to-gds/.tools/FasterCap/bin/FasterCap
```

---

## Project Layout (product path: `src/textlayout`)

```
prompt (natural language)
  │  prompt.py — deterministic parser, no LLM, no API key
  ▼
DesignIntent (typed, pydantic v2)
  │  schemas/dsl/ — the Layout DSL firewall (extra="forbid", gt=0 bounds)
  ▼
LayoutSpec
  │  generators/ + geometry/engine.py — deterministic polygons, AI-free
  ▼
Geometry IR (frozen dataclasses, µm floats)
  │  exporters/ — GDS (gdsfactory + canonicalize), SVG, PNG, JSON
  ▼
output.gds
  │  verification/ — exact polygon-clearance DRC, drawn min-width check,
  │                  independent KLayout readback of the file on disk
  ▼
verification.json + klayout_readback.json
  │  simulation/ — FasterCap / FastHenry / openEMS / JoSIM adapters;
  │               honest status vocabulary, retained solver stdout/stderr
  ▼
simulation.json
  │  evidence/ — THE evidence contract: a false full-physics-signoff record
  │               is structurally unconstructible
  ▼
report.md
```

Orchestration: `workflow/` wires these stages into a LangGraph graph
(ParsePrompt → … → GenerateReport) with a bounded solver-in-the-loop retune
cycle (`MAX_SOLVER_ITERATIONS = 5`, no-progress detection in `should_retune`).
LangGraph owns sequencing only; deterministic Python owns all geometry and
evidence.

Three invariants (see [ARCHITECTURE.md](ARCHITECTURE.md)):

1. **The DSL is the AI firewall.** Anything above `schemas/dsl` may be driven
   by an agent; everything below is deterministic.
2. **`evidence/` is the only place a physics claim can be minted.**
3. **Failed verification never exports.**

Other product-path modules: `cli.py` / `doctor.py` (CLI and environment
health), `pdk/` (typed foundry-PDK schema; shipped PDKs are illustrative
only — see `docs/pdk_abstraction.md`), `measurement/` (simulation-vs-
measurement residuals), `epr/` (energy-participation-ratio; analytical-only
by default), `yield_model/`, `chip_lattice/`, `signoff.py`,
`knowledge/pdks/` (shipped PDK YAML files).

```bash
tests/textlayout_suite/   # product-path test suite
scripts/validate_readme_claims.py   # README claim gate (also in CI)
scripts/check_namespace_boundary.py --check  # product/legacy boundary gate
scripts/generate_project_status.py --check   # status-file freshness gate
scripts/build_canonical_evidence.py --check # canonical evidence gate
scripts/audit_evidence_consistency.py       # cross-artifact consistency gate
```

## Frozen legacy: `src/text_to_gds` (severe bugs only)

The legacy package `src/text_to_gds` — the MCP server, the SOP-0..SOP-11
agent descriptions, the `text-to-gds-*` skills, and the legacy tests
(`tests/test_sop_qa.py`, `tests/test_signoff_contract.py`, and siblings)
— is **frozen**. It is kept only as the MCP-server surface. No new
features, no new agents, no behaviour changes. Changes are limited to
severe bugs (security issues, or a break that stops the MCP server from
starting at all), and any such change must be a minimal fix with a
regression test.

Do not add new documentation describing the legacy package as the product.
Its historical architecture is preserved, for reference only, in
[docs/legacy/ARCHITECTURE_text_to_gds.md](docs/legacy/ARCHITECTURE_text_to_gds.md).
Do not consult the SOP-0..SOP-11 descriptions there as instructions for
current work; the product path above supersedes them.

## Operating Model

- All layout, DRC, and simulation stays local. No cloud backends. The sole
  network exception is the opt-out GitHub Releases update check described
  above; it sends no project/account data and never installs anything.
- Artifacts land under `workspace/artifacts/` unless overridden.
- Prefer registered PCells over raw polygons.
- Fab/process data must be named inputs or documented defaults.
- `evidence/` is where a physics claim is minted; GDS is geometry evidence only.

## Development Rules

- `uv` for dependency management.
- Public tools return typed, JSON-serializable dicts.
- `.tools/` is gitignored; binaries discovered by `tool_discovery.py`.
- Do not commit `.venv/`, caches, or large artifacts.
- Do not create module files that shadow PyPI distribution names.

## Pull requests

Small-PR rules live in [CONTRIBUTING.md](CONTRIBUTING.md#small-pull-requests)
and in the PR template (`.github/PULL_REQUEST_TEMPLATE.md`): one topic per
PR, target < 500 lines changed (excluding generated files), no second
reviewer is required (solo project — the author merges once CI is green
and a Codex review is clean; see "Codex review gate" above),
and `ci.yml` `test` + `quality-gates` green before merge.
Draft PRs are not mergeable. Note: the legacy `src/text_to_gds` MCP server is
frozen (see "Frozen legacy" above); the supported product path is
`src/textlayout` — see [ARCHITECTURE.md](ARCHITECTURE.md). Do not rewrite
the frozen-legacy note in a PR that is about something else; file a
documentation-drift issue instead.

