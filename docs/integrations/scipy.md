# SciPy acceptance work — checklist entry 028

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the sparse-solve + notch-fit probe only.**
The supported operation is a run of the pinned SciPy 1.18.1
doing two deterministic computations: (1) a sparse tridiagonal
solve with `scipy.sparse.linalg.spsolve` on an 8x8 system
(the 1-D Poisson stencil, 2 on the diagonal, -1 on the
off-diagonals) whose exact solution is known analytically
(x_i = i + 1); and (2) a `scipy.optimize.least_squares` fit
of f0/Q/depth to the same 21-point Lorentzian notch used by
the #098 h5py probe (frequencies 5.9–6.1 GHz in 0.01 GHz
steps, f0 = 6.0 GHz, Q = 10000, depth −20 dB), compared
against the analytic truth. The adapter compares every number
against analytic truth (the sparse right-hand side is built
from the exact solution with stdlib arithmetic; the notch data
are the analytic Lorentzian). No signal processing, no
interpolation, no integration, no statistics, no eigenvalue
solvers, and no full-toolkit claim is covered.

## Pinned source and scope

Upstream is the GitHub project `scipy/scipy` — the catalog
`source_hint` for this item is `scipy/scipy`, confirmed by
this review. SciPy is the scientific-computing library
underneath the solver stack: sparse linear systems (the 1-D
Poisson / tridiagonal systems behind our solvers) and
least-squares fitting (S-parameter / resonator frequency
extraction). This probe exercises one sparse solve and one
notch fit, each compared against first-principles truth.

- Canonical upstream: `https://github.com/scipy/scipy`
- Version: `1.18.1` (GitHub tag `v1.18.1`, an annotated tag
  object `c2df8ace0d9859f090e79058b2bd2ffc584f19e6` tagged
  2026-08-21 pointing at commit
  `e4e854eaa8f18d807cd3496028e257e36caa93cc`; release
  published 2026-08-21). 1.18.1 is the latest release at
  review time (PyPI latest, 2026-12-07; the releases list
  shows no newer `scipy` release) — no pin-vs-latest gap.
  PyPI wheel
  `scipy-1.18.1-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl`
  (35,344,199 bytes), SHA-256
  `f55fa87b6c612ecd6b058f167c53231b1d14e412efe361d3d6e38b3631c73218`
  — verified before install against the PyPI JSON API record.
  SciPy publishes per-version wheels, so the wheel — not the
  sdist — is the pinned artifact. The sdist
  `scipy-1.18.1.tar.gz` (30,781,235 bytes), SHA-256
  `52c4b7422442aba924d03ad4019852b08a92e64ea187b933135687bfe2747307`,
  and the codeload tarball of the pinned tag (24,933,429 bytes),
  SHA-256
  `dc0bd51a213c2e26e93f6182105d55aa3e065dde9a84db8e4044afbc5103c50b`,
  are recorded for completeness. The installed package reports
  its version as `1.18.1` through its own `__version__`
  attribute, cross-checked against distribution metadata
  belonging to the same installation. The wheel install
  resolves NumPy 2.5.5, the latest release at install time;
  the full freeze is recorded in
  `docs/progress/evidence/2026-12-07-120207/scipy-install.json`.
  SciPy requires Python `>=3.12`; the pinned install was built
  with system Python 3.12.3.
- License: **BSD-3-Clause** — the repository's `LICENSE` file
  is the BSD 3-Clause License (the GitHub license API reports
  SPDX `BSD-3-Clause`; the PyPI record carries the full BSD
  3-Clause license text), verified against the `LICENSE` file
  itself on 2026-12-07. BSD-3-Clause is a permissive license.
  Compatibility verdict for **this integration pattern only**:
  the repository ships no SciPy code; the adapter imports the
  user-installed isolated package lazily, and the manifest
  installs that package from the pinned PyPI wheel for local
  use only. No SciPy code is vendored anywhere. SciPy is
  already a core dependency (`scipy>=1.12` in
  `pyproject.toml`, pinned 1.17.1 in `uv.lock`); this item
  does not touch `pyproject.toml` — the manifest documents
  the reproducible isolated install of the pinned 1.18.1.

## Isolated install

The pinned wheel, hash-verified, was installed into an
isolated Python 3.12 venv (`$HOME/.cache/textlayout-scipy`;
NumPy 2.5.5 resolved by pip). The install transcript is
`docs/progress/evidence/2026-12-07-120207/scipy-build.log`
and the freeze is
`docs/progress/evidence/2026-12-07-120207/scipy-install.json`.
`textlayout doctor` reports the probe `MISSING` before the
install and `FOUND` (SciPy 1.18.1, with path and version)
after it; the probe spec is `src/textlayout/integrations
/inventory.py` `_spec(28, modules=("scipy",))`, already
present before this item and unchanged by it.

## Execution and comparison

The adapter (`src/textlayout/solvers/scipy_adapter.py`)
runs the sparse solve (solved vector against the exact
solution x_i = i + 1: worst absolute error
1.7763568394002505e-15, gate 1e-12; residual
||A x − b||_inf 8.881784197001252e-16, gate 1e-12) and the
notch fit (`least_squares`, `x_scale="jac"`, start f0
5.999 GHz, Q 9000, depth −19 dB; 247 function evaluations,
final cost 4.240963212576034e-37): fitted f0 exactly 6.0 GHz
(gate 1e-9 GHz), fitted Q 10000.000000000166 (relative error
1.66e-14, gate 1e-9), fitted depth −20.000000000000004 dB
(absolute error 3.55e-15 dB, gate 1e-9). The recorded fit
residual is exactly 0.0 dB (gate 1e-9 dB): the stdlib
re-evaluation of the fitted model rounds to the analytic
doubles at all 21 grid points (the optimizer's own internal
max residual was 7.1e-15 dB). The notch is 0.0003 GHz wide
against a 0.01 GHz grid step, so the fit only converges from
a close start with Jacobian column scaling — a far start
(f0 5.98, Q 8000, depth −15, no scaling) diverges to the
bounds, and the gates judge the fitted numbers, not the
optimizer's exit flag. All 7 gates pass. The repeat run
reproduces every recorded number exactly (the run JSON
differs only in its `runtime_seconds` field, which the
repeat comparison excludes); runtime 17.06 s canonical,
peak RSS 150.17 MB. The reference comparison
(`docs/progress/evidence/2026-12-07-120207/
scipy-reference-comparison.json`) is regenerated by the
committed `scipy-verify.py`, which re-judges the retained
run record from first principles with stdlib only. Seven
tampered-run negative controls (wrong schema, wrong
solution, wrong right-hand side, wrong fit, inconsistent
fitted S21, missing field, truncated JSON) are all rejected
by the strict run-record assessment; the record's own
`all_gates_pass` flag is never trusted — a failing gate
raises instead of returning a passing assessment. Evidence:
`docs/progress/evidence/2026-12-07-120207/` (`scipy_run.json`,
`scipy_smoke_input.json`, `repeat-scipy_run.json`,
`scipy-install.json`, `scipy-platform-run.json`,
`scipy-reference-comparison.json`,
`scipy-negative-controls.json`, `scipy-verify.py`,
`scipy-build.log`).

## Remaining scope

- Signal processing (`scipy.signal`), interpolation,
  integration, and statistics.
- Eigenvalue solvers (`scipy.sparse.linalg.eigsh` and
  friends) and iterative sparse solvers beyond the one
  direct `spsolve` call.
- Sparse systems other than the one fixed 8x8 tridiagonal
  solve, and notch fits other than the one 21-point case.
- macOS and Windows adapter execution: only the deterministic
  fake-module tests run there -- the live tests skip in CI on
  every platform because the CI install pins SciPy 1.17.1 in
  `uv.lock`, not the pinned 1.18.1; live execution evidence
  covers Linux only (isolated venv).
- A CI job that installs SciPy 1.18.1 from the manifest (the
  live tests skip in CI because the test job installs the
  locked 1.17.1).
