# SymPy acceptance work — checklist entry 029

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the transmon Duffing derivation probe only.**
The supported operation is a run of the pinned SymPy 1.14.0
deriving the transmon Duffing approximation symbolically —
the perturbative levels
`E_m = sqrt(8 EJ EC)(m + 1/2) - EC (6 m^2 + 6 m + 3) / 12`
differentiated into `f01 = E_1 - E_0`,
`f12 = E_2 - E_1` and `alpha = f12 - f01`, each identity
verified exactly with `simplify` against its closed form
(`sqrt(8 EJ EC) - EC`, `sqrt(8 EJ EC) - 2 EC`, `-EC`),
the closed forms compiled with `lambdify` and evaluated at
the repo's known anchor (`EJ = 30 GHz`, `EC = 0.35 GHz`) —
and compared against the exact charge-basis
diagonalization anchor from theory chapter 03
(`f01 = 8.8002 GHz`, `alpha = -386.7 MHz`). The adapter
compares every number against that anchor (the lambdified
values are also checked against the same closed forms
evaluated directly from first principles with the standard
library, and the derived expression strings must equal the
pinned strings). No solver, printing, code generation,
matrix, series, or full-toolkit claim is covered.

## Pinned source and scope

Upstream is the GitHub project `sympy/sympy` — the catalog
`source_hint` for this item is `sympy/sympy`, confirmed
against the real upstream (the hint is correct). SymPy is
the Python library for symbolic mathematics, an independent
upstream project in its own right — not a wrapper around any
other item in this catalog. It is the symbolic-derivation
counterpart of the numeric circuit probes: theory formulas
for circuits and resonators are derived symbolically first
and only then turned into numbers. SymPy's own documentation
lists symbolic manipulation as its core capability; this
probe exercises one derivation, one simplification, one
`lambdify` compilation, and the comparison.

- Canonical upstream: `https://github.com/sympy/sympy`
- Version: `1.14.0` (GitHub release tag `1.14.0`,
  published 2025-04-27; the tag points directly at commit
  `fe935ceb303891d1f8bea4c03b19fd9ec9464b02`). 1.14.0 is the
  latest stable release at review time (PyPI latest,
  2026-12-07; the releases list shows only 1.15.0rc1-rc3
  newer, all prereleases, so there is no pin-vs-latest gap
  for stable releases). The annotated tag `sympy-1.14.0`
  (tag object `2f9c274d2021b5a43de627f703d3a8f8955a1038`)
  targets commit
  `16fa855354eb7bcabd3fe10993841e03b1382692`. PyPI wheel
  `sympy-1.14.0-py3-none-any.whl` (6,299,353 bytes),
  SHA-256
  `e091cc3e99d2141a0ba2847328f5479b05d94a6635cb96148ccb3f34671bd8f5`
  — verified before install against the PyPI JSON API record.
  SymPy publishes one universal wheel per version, so the
  wheel — not the sdist — is the pinned artifact. The sdist
  `sympy-1.14.0.tar.gz` (7,793,921 bytes), SHA-256
  `d3d3fe8df1e5a0b42f0e7bdf50541697dbe7d23746e894990c030e2b05e72517`,
  is recorded for completeness. The installed package reports
  its version as `1.14.0` through its own `__version__`
  attribute, cross-checked against distribution metadata
  belonging to the same installation. The wheel install
  resolves mpmath 1.3.0, the latest release at install time;
  the full freeze is recorded in
  `docs/progress/evidence/2026-12-07-113554/sympy-install.json`.
  SymPy requires Python `>=3.9`; the pinned install was built
  with system Python 3.12.3. SymPy is not in
  `pyproject.toml`; it arrives only as a transitive
  dependency of scqubits (pinned 1.14.0 in `uv.lock`), which
  is why the manifest install is kind `pip-pinned` and the
  live tests skip when the pinned package is absent.
- License: **BSD** — the repository's `LICENSE` file is the
  BSD-style licence (Copyright (c) 2006-2023 SymPy
  Development Team; the PyPI record `license` is `BSD`),
  verified against the `LICENSE` file itself on 2026-12-07.
  Note: the GitHub API `license` field is `NOASSERTION`
  for this repository. BSD is a permissive license.
  Compatibility verdict for **this integration pattern
  only**: the repository ships no SymPy code; the adapter
  imports the user-installed isolated package lazily, and
  the manifest installs that package from the pinned PyPI
  wheel for local use only. No SymPy code is vendored
  anywhere.

## Isolated install

The pinned wheel, hash-verified, was installed into an
isolated Python 3.12 venv (`$HOME/.cache/textlayout-sympy`;
mpmath 1.3.0 resolved by pip). The install transcript is
`docs/progress/evidence/2026-12-07-113554/sympy-build.log`
and the freeze is
`docs/progress/evidence/2026-12-07-113554/sympy-install.json`.
`textlayout doctor` reports the probe `MISSING` before the
install and `FOUND` (SymPy 1.14.0, with path and version)
after it; the probe spec is `src/textlayout/integrations
/inventory.py` `_spec(29, modules=("sympy",))`, already
present before this item and unchanged by it.

## Execution and comparison

The adapter (`src/textlayout/solvers/sympy_adapter.py`)
derives the Duffing closed forms with SymPy 1.14.0
(`f01 = 2*sqrt(2)*sqrt(EC)*sqrt(EJ) - EC`,
`f12 = 2*sqrt(2)*sqrt(EC)*sqrt(EJ) - 2*EC`,
`alpha = -EC`), verifies each identity exactly with
`simplify` (zero remainder against the closed form),
evaluates them with `lambdify` at EJ 30 GHz / EC 0.35 GHz,
and compares against the exact charge-basis anchor: the
lambdified `f01` is 8.81515138991168 GHz against the anchor
8.8002 GHz (relative error 0.0016989829676234368, gate 0.5%),
the lambdified `alpha` is -0.35 GHz against the anchor
-0.3867 GHz (relative error 0.0949056115852082, gate 12%),
and the lambdified values agree with the closed forms
evaluated directly from first principles with the standard
library to a worst relative error of 0.0 (gate 1e-12). The
two anchor gates judge the Duffing approximation itself:
it is a first-order perturbative result, so its `f01` sits
0.17% above the exact anchor and its `alpha` 9.49% above
it — both inside their stated gates, which still reject a
wrong formula (`alpha = -2 EC` would err by 81%,
`alpha = 0` by 100%). All 7 gates pass. The repeat run
reproduces the derivation record (892 bytes, sha256
`edf65d6767aabd712ad1ba1c843edd477027404d32248128abc818fadf56fd1c`)
and the run record byte-for-byte (identical file sha256
values); runtime 4.495 s canonical, peak RSS 66.00 MB. The
reference comparison
(`docs/progress/evidence/2026-12-07-113554/
sympy-reference-comparison.json`) is regenerated by the
committed `sympy-verify.py`, which re-reads the retained
derivation and run records and re-judges them from first
principles with the standard library only. Six tampered-run
negative controls (wrong schema, wrong f01, wrong EJ, short
derivation hash, missing field, truncated JSON) are all
rejected by the strict run-record assessment; the record's
own `all_gates_pass` flag is never trusted — the gates are
recomputed. Evidence: `docs/progress/evidence/
2026-12-07-113554/` (`sympy_run.json`,
`sympy_derivation.json`, `sympy_smoke_input.json`,
`repeat-sympy_run.json`, `repeat-sympy_derivation.json`,
`sympy-install.json`, `sympy-platform-run.json`,
`sympy-reference-comparison.json`,
`sympy-negative-controls.json`, `sympy-verify.py`,
`sympy-build.log`).

## Remaining scope

- SymPy solvers (equation solving, ODE/PDE, Diophantine).
- Printing and code generation (LaTeX, C/Fortran, LLVM).
- Matrices, linear algebra, and series expansion.
- Derivations other than the one transmon Duffing probe.
- macOS and Windows adapter execution: only the deterministic
  fake-module tests run there -- the live tests run in CI on
  every platform where the pinned SymPy 1.14.0 is installed
  (it arrives as a transitive dependency of scqubits, pinned
  1.14.0 in `uv.lock`); live execution evidence covers Linux
  only (isolated venv).
- A CI job that installs SymPy from the manifest (the live
  tests currently run in CI only because scqubits pulls SymPy
  in as a transitive dependency).
