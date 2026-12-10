# QuTiP acceptance work — checklist entry 048

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for QuTiP open-quantum-system evolution and
independent analytic readback only.** The supported operation is a run
of the pinned QuTiP 5.3.1 isolated install in which the real upstream
``mesolve`` integrates a one-qubit resonant Rabi oscillation, the
repository's own stdlib JSON reader reads the retained expectation
series back, the three expectations are recomputed against the exact
analytic Rabi solution, and the real upstream ``sesolve`` runs the
identical setup as a cross-check. No multi-qubit system, open-system
(collapse-operator) dynamics, optimal control, steady-state solve, or
full-toolkit claim is covered. This item plugs quantum-state evolution
into the repository's interchange flow: the repository simulates and
lays out superconducting circuits, and OpenQL (#047) compiles quantum
programs, but nothing in it evolves a quantum state under a
Hamiltonian — the Rabi oscillation is the elementary such evolution
and the natural first check of any state-evolution surface.

## Pinned source and scope

Upstream is `qutip/qutip` — QuTiP: The Quantum Toolbox in Python, a
framework for the dynamics of open quantum systems (master-equation
and Schrodinger-equation solvers, operators, states, measurement).
It is a PyPI package installed with pip from the pinned wheel; the
install pins the release, not `master`.

- Canonical upstream: `https://github.com/qutip/qutip`
- Default branch: `master`; pinned release `5.3.1` (published
  2026-08-04), tag `v5.3.1`, tag commit
  `c95e637e0e3f9c0d3279b5fbff2c150e0de6bf9a` (verified 2026-12-10 via
  GitHub API; the release is `QuTiP 5.3.1`). `master` HEAD at review
  time is `860df66600261d3fa6b9203cebd1ce341872bdc9` (the repository was
  last pushed 2026-12-10, the day of this review — an actively
  maintained project); the install pins the release, not `master`.
- Version: `5.3.1` (latest release at review time). The pinned install
  artifact is the PyPI wheel
  `qutip-5.3.1-cp312-cp312-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl`
  (28,856,297 bytes, sha256
  `63217730f61da7d410684f77f71498347f8afee22995fa7c93578d32b5623640`,
  downloaded and hash-verified against the PyPI record before install).
  The PyPI distribution is `qutip`; the importable module is `qutip`
  (`import qutip as qt`). The wheel is cp312-only, so the install
  recipe selects Python 3.12 explicitly and fails unless the
  interpreter reports 3.12, before creating the venv (the Codex P2
  lesson from #047).
- License: BSD-3-Clause (GitHub license field `BSD-3-Clause` and the
  `LICENSE.txt` text, `Copyright (c) 2011 to 2026 inclusive, QuTiP
  developers and contributors`). The PyPI `license` field is empty;
  the repository text governs and is quoted here. BSD-3-Clause is
  compatible with the repository's MIT license. No code is vendored;
  the tool is attributed here, in `external_tools/registry.toml` (and
  the generated `THIRD_PARTY_NOTICES.md`), and in
  `docs/integrations/plugins/048-qutip.json`.
- Resolved by pip for the pinned install at install time: numpy 2.5.5,
  scipy 1.18.1, packaging 26.4 (plus `qutip` 5.3.1 itself; pip 26.3.1,
  setuptools 84.2.1, wheel 0.48.0). The `graphics` extra (matplotlib)
  is deliberately NOT installed: the probe never plots, and qutip
  prints one `UserWarning: matplotlib not found: Graphics will not
  work.` to stderr on every import (see below).

## Relation to the repository's existing surfaces

This item does not invent the evolution surface. The repository already
contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 48,
  module-only (`modules=("qutip",)`). It is corrected here:
  `executables=("qutip-smoke",)`, `env_var="TEXTLAYOUT_QUTIP"`, plus
  a note recording the pinned release and the probe.
- The Rabi oscillation itself: no other item evolves a quantum state,
  so there is no prior Rabi surface to reuse or collide with. The
  analytic expectations in the adapter are new, stdlib-only code
  written for this probe; they are not a second copy of any existing
  simulator (the repository's simulators solve EM and circuit
  problems, not Schrodinger evolution). The OpenQL item (#047) is the
  nearest neighbour: it compiles a Bell-pair program to cQASM, while
  this item evolves a qubit under a Hamiltonian — compilation and
  evolution are complementary, not overlapping.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, the attribution-registry entry, an isolated install
actually performed from the pinned wheel, a real execution with the
upstream solvers plus a source-backed numerical comparison, and the
`completed.json` entry.

## Adapter

`src/textlayout/solvers/qutip_adapter.py::QutipAdapter` satisfies
`textlayout.solvers.base.SolverAdapter` (lazy discovery of the
isolated venv python; missing install returns
`SKIPPED_SOLVER_ABSENT`, never a pass). It mirrors the OpenQL
adapter's discovery shape: `discover_qutip` returns the install
prefix, `qutip_python` the venv interpreter, `qutip_version` the
`importlib.metadata` version of `qutip` in that venv. Probe:
inventory id 48 (`textlayout doctor` reports `MISSING` before
install, `FOUND` after; verified by the hermetic probe tests and by
the live probe test against the real install).

Fixed smoke case (predeclared): a resonant Rabi oscillation of one
qubit — Hamiltonian `H = (Omega/2) sigma_x` with `Omega = 2*pi`,
initial state `|0>`, `t in [0, 1]` at 101 points, expectation
operators `[sigmax, sigmay, sigmaz]`, solver tolerances `rtol=1e-10,
atol=1e-12`. The driver is a generated self-contained script
(`run_qutip_probe.py`, written by `prepare()` into the output
directory); it imports no repository code and runs under the isolated
venv python. It runs `mesolve` (no collapse operators) and `sesolve`
on the identical setup and writes `qutip_run.json` plus the two
expectation-series files. The adapter reads the retained series back
with its own stdlib JSON reader, validates the time grid (101 points,
`t[0] = 0`, `t[-1] = 1`, uniform 0.01 spacing within 1e-12), recomputes
the analytic expectations from the retained times, and judges the
gates.

Two anti-tamper rules, following the #098 h5py lesson:
`assess_qutip_run` recomputes the analytic expectations from the
retained series files themselves and never trusts the record's own
flags; `verify()` only returns true when the result also carries an
in-tolerance `<sz>` target comparison and a `QuantityEvidence` record
that the shared `evidence/` contract accepts — a hand-built result
with `all_gates_pass=True` but no extracted `<sz>` or no retained
solver outputs cannot mint `PHYSICS_VERIFIED`.

First-principles reference: the exact state is `|psi(t)> =
cos(Omega t/2)|0> - i sin(Omega t/2)|1>` (rotation about x from
`|0>`), so the exact expectations are `<sx> = 0`, `<sy> = -sin(Omega
t)`, `<sz> = cos(Omega t)`. Gates: every expectation of both solvers
within 1e-7 of the analytic value (303 values per solver), the two
solvers agreeing within 1e-7 of each other, `<sz>` at `t = 0.5`
exactly `cos(pi) = -1`. The pinned 5.3.1 install gives max absolute
error 3.0788941808044494e-10 for both solvers and a mesolve-vs-sesolve
difference of exactly 0.0. The error scales with the solver tolerance
as it should (rtol 1e-9 gives 3.9e-9, rtol 1e-12 gives 3.9e-12,
measured in scratch probes before the case was fixed), which is the
expected signature of a tolerance-limited integrator rather than a
modelling error.

Two QuTiP facts found while building the case, documented here so
the next reader does not re-discover them:

1. **In QuTiP 5.3.1 `e_ops`, `args` and `options` are keyword-only.**
   The signatures are `mesolve(H, rho0, tlist, c_ops=None, *,
   e_ops=None, args=None, options=None)` and `sesolve(H, psi0, tlist,
   *, e_ops=None, args=None, options=None)`; passing `e_ops`
   positionally raises `TypeError: mesolve() takes from 3 to 4
   positional arguments`.
2. **`qutip` imports fine without matplotlib, but warns.** Every
   import prints one `UserWarning: matplotlib not found: Graphics
   will not work.` to stderr. It is a warning, not an error; the
   probe never plots, so the warning is the expected signature on
   stderr and the driver returns 0.

## Evidence

- Install: `docs/progress/evidence/2026-12-10-193000/qutip-install.json`
  (isolated venv `$HOME/.cache/textlayout-qutip`, 518,691,718 bytes
  excl. the exploratory scratch directory; first attempt succeeded —
  no failure to record).
- Run: `docs/progress/evidence/2026-12-10-193000/qutip_run.json`
  (driver runtime 4.5312 s, mostly interpreter + qutip import;
  mesolve 0.0090 s, sesolve 0.0060 s; return code 0) plus the retained
  `qutip_expectations.json` (7,791 bytes, sha256
  `ba84ae6569065bf0...`) and `qutip_expectations_sesolve.json` (7,791
  bytes, sha256 `17492730717d8fd4...`; the two files differ only in
  their `solver` field — the expectation values are bit-identical),
  `qutip_smoke_input.json`, `run_qutip_probe.py`, and solver
  stdout/stderr.
- Control:
  `docs/progress/evidence/2026-12-10-193000/qutip_control_run.json`
  plus `qutip_control_expectations.json` (4,673 bytes, sha256
  `d2778e791bac31a...`; the no-drive program: `<sz> = 1`, `<sx> =
  <sy> = 0` exactly, max difference from the Rabi series 2.0 —
  detected).
- Reference comparison:
  `docs/progress/evidence/2026-12-10-193000/qutip-reference-comparison.json`
  (produced by the retained stdlib-only `qutip-verify.py`, no adapter
  import: mesolve/sesolve max abs errors 3.078894e-10, cross error
  0.0, `<sz>` at `t = 0.5` exactly -1.0, control detected).
- Platform run:
  `docs/progress/evidence/2026-12-10-193000/qutip-platform-run.json`
  (Linux, Ubuntu 24.04.5 LTS, x86_64, Python 3.12.3; macOS/Windows not
  run — remaining scope). A second mesolve run reproduces the
  expectation series exactly (JSON-identical, 7,791 bytes).
- Tests: `tests/textlayout_suite/test_qutip_adapter.py`
  (43 tests pass, 1 live test skipped without
  `TEXTLAYOUT_QUTIP_LIVE=1`; the live test passes against the real
  install). Tamper coverage: tampered series value, sesolve
  cross-check mismatch (opposing ±6e-8 shifts: each solver still
  within the analytic gate, the cross-check fails), wrong version,
  wrong options, wrong truth omega, wrong time grid, wrong
  expectation operators, non-uniform spacing, control with the Rabi
  series (must not detect), failing stub run, fabricated pass
  with/without retained outputs, `<sz>`-out-of-tolerance pass, `<sz>`
  flag trusted without extracted value, gate-failure-not-verified.

## Remaining scope

- Open-system dynamics (collapse operators, `mesolve` with decay /
  dephasing, `mcsolve` trajectories) and the Lindblad-vs-analytic
  comparison they would need.
- Multi-qubit systems (`tensor`, `qutip.Qobj` composites), entangled
  states, and partial traces.
- Time-dependent Hamiltonians (`QobjEvo`, `args`).
- Steady states (`steadystate`), propagators (`propagator`), and
  Floquet analysis.
- Optimal control (`qutip.control`) and quantum process tomography.
- The `qutip.qip` circuit/Gate layer (as distinct from OpenQL's
  compiler surface in #047).
- The graphics extra (matplotlib) and any plotting claim.
- macOS and Windows adapter execution.
