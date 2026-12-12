# pyGSTi acceptance work — checklist entry 049

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for pyGSTi gate-sequence probabilities and
independent analytic readback only.** The supported operation is a run
of the pinned pyGSTi 0.10.2 isolated install in which the real upstream
``smq1Q_XY`` target model evaluates a six-circuit ladder of pi/2 X and
Y gates with ``model.probabilities()``, the repository's own stdlib
JSON reader reads the retained probability series back, the twelve
probabilities are recomputed against the exact analytic values from
the documented 2x2 unitaries, and manual density-matrix propagation
with the model's own superoperators runs the identical setup as a
cross-check. No gate-set-tomography fitting, multi-qubit system,
open-system dynamics, optimal control, steady-state solve, or
full-toolkit claim is covered. This item plugs gate-sequence
probability evaluation into the repository's interchange flow: the
repository simulates and lays out superconducting circuits, OpenQL
(#047) compiles quantum programs, and QuTiP (#048) evolves a quantum
state under a Hamiltonian — but nothing in it evaluates the outcome
probabilities of a gate sequence on a calibrated gate-set model, which
is the elementary check of any gate-characterisation surface.

## Pinned source and scope

Upstream is `sandialabs/pyGSTi` — pyGSTi, a Python implementation of
Gate Set Tomography (gate-set models, circuit probabilities, GST
fitting, gauge optimization). It is a PyPI package installed with pip
from the pinned wheel; the install pins the release, not `master`.

- Canonical upstream: `https://github.com/sandialabs/pyGSTi`
- Default branch: `master`; pinned release `0.10.2` (published
  2026-07-30), tag `v0.10.2`, tag commit
  `6822f1435eda0a875cf7e96068e3d48f4bc3cfcc` (verified 2026-12-10 via
  GitHub API; the release is `v0.10.2 : bugfixes and optimizer
  enhancement`). `master` HEAD at review time is the same commit, so
  there is no pin-vs-latest gap; the install pins the release, not
  `master`.
- Version: `0.10.2` (latest release at review time). The pinned install
  artifact is the PyPI wheel
  `pygsti-0.10.2-cp312-cp312-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl`
  (24,329,899 bytes, sha256
  `1859447350f2e0f774014575418cb504e6a591b996f68934fe9f84b37dbd802c`,
  downloaded and hash-verified against the PyPI record before install).
  The PyPI distribution is `pygsti`; the importable module is `pygsti`
  (`import pygsti`). The wheel is cp312-only, so the install recipe
  selects Python 3.12 explicitly and fails unless the interpreter
  reports 3.12, before creating the venv (the Codex P2 lesson from
  #047, applied from the start).
- License: Apache-2.0 (GitHub license field `Apache-2.0` and the
  `LICENSE` file at the repo root, plus a `NOTICE` file). The PyPI
  `license` field is empty; the repository text governs and is quoted
  here. Apache-2.0 is compatible with the repository's MIT license. No
  code is vendored; the tool is attributed here, in
  `external_tools/registry.toml` (and the generated
  `THIRD_PARTY_NOTICES.md`), and in
  `docs/integrations/plugins/049-pygsti.json`.
- Resolved by pip for the pinned install at install time: numpy 2.5.5,
  scipy 1.18.1, stim 1.16.0, plotly 7.2.0, pandas 3.1.2, matplotlib
  3.11.2, networkx 3.7, typing_extensions 4.16.0, tqdm 4.70.1 (plus
  `pygsti` 0.10.2 itself; pip 26.3.1, setuptools 84.2.1, wheel 0.48.0).
  The install is the isolated pip install per
  `docs/integrations/plugins/049-pygsti.json` (venv
  `$HOME/.cache/textlayout-pygsti`, 884,066,945 bytes after the probe
  runs; `pygsti-smoke` probe launcher; first attempt succeeded).

## Relation to the repository's existing surfaces

This item does not invent the probability-evaluation surface. The
repository already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 49,
  module-only (`modules=("pygsti",)`). It is corrected here:
  `executables=("pygsti-smoke",)`, `env_var="TEXTLAYOUT_PYGSTI"`, plus
  a note recording the pinned release and the probe.
- The gate-sequence ladder itself: no other item evaluates gate
  probabilities, so there is no prior ladder surface to reuse or
  collide with. The analytic probabilities in the adapter are new,
  stdlib-only code written for this probe (2x2 unitary matrices
  applied to `|0>` with the Born rule); they are not a second copy of
  any existing simulator (the repository's simulators solve EM and
  circuit problems, not gate-set probabilities). The QuTiP item (#048)
  is the nearest neighbour: it evolves a qubit under a Hamiltonian,
  while this item evaluates the outcome probabilities of a gate
  sequence on a calibrated gate-set model — evolution and gate-set
  evaluation are complementary, not overlapping.

## Probe

The probe is a six-circuit ladder on the `smq1Q_XY` target model (one
qubit, pi/2 X and Y gates `Gxpi2`/`Gypi2`, preparation `rho0 = |0>`,
POVM `Mdefault` in the Z basis), evaluated with the real upstream
`model.probabilities()` (forward simulator; exact probabilities, no
sampling, no GST fitting):

- `()` -> (1, 0): the empty circuit leaves `|0>`.
- `Gxpi2` -> (0.5, 0.5): a pi/2 rotation about X.
- `Gxpi2, Gxpi2` -> (0, 1): a pi rotation about X flips `|0>` to `|1>`.
- `Gxpi2 x3` -> (0.5, 0.5): a 3pi/2 rotation about X.
- `Gypi2` -> (0.5, 0.5): a pi/2 rotation about Y.
- `Gxpi2, Gypi2` -> (0.5, 0.5): pi/2 about X then pi/2 about Y.

The exact analytic probabilities are recomputed independently in the
adapter from the documented 2x2 unitaries `Rx(pi/2)` and `Ry(pi/2)`
applied to `|0>` with the Born rule (stdlib complex arithmetic only).
The pinned 0.10.2 install reproduces them with max absolute error
2.220446049250313e-16 over all 12 probabilities (1e-9 gate). A second
upstream path — manual density-matrix propagation with the model's own
superoperators (`to_dense()` Pauli-transfer matrices), preparation
vector and POVM effect vectors — agrees with the forward simulator to
4.266421588589642e-17 (1e-9 gate). The no-gates control (every gate
label removed, so every circuit is empty) stays at `(1, 0)` and is
detected because it differs from the probe ladder (max difference
1.0000000000000002 at the two-gate entry). Two identical probe runs
reproduce the retained probability series exactly (JSON-identical).

Measured on Linux (Ubuntu 24.04.5 LTS, x86_64, Python 3.12.3), return
code 0: driver runtime 3.5000408059995607 s (model build 0.0156 s,
probabilities 0.0066 s, cross-check 0.0002 s; the bulk is importing
pygsti and numpy). The probe emits no stderr output. Evidence in
`docs/progress/evidence/2026-12-10-200000/` (run record, control
record, independent stdlib re-read `pygsti-verify.py` with all gates
passing and the control detected, install + platform-run records,
retained probability series). macOS/Windows not run.

## Upstream facts found while building the case

1. The modelpack's operations are labelled `Gxpi2` and `Gypi2` with a
   qubit index: circuits need `("Gxpi2", 0)` tuples (or the
   `"Gxpi2:0"` string form). A bare `"Gxpi2"` label raises `KeyError:
   Cannot create operator for label 'Gxpi2' from factories. Maybe you
   forgot the args?`.
2. `model["Gxpi2"]` raises `KeyError` — operations are keyed by
   `Label(('Gxpi2', 0))`, so the cross-check reads them through
   `model.operations[Label(("Gxpi2", 0))]` (same for the `rho0`
   preparation and the `Mdefault` POVM).
3. `probabilities()` returns unclipped doubles: the empty circuit
   reports `P(0) = 1.0000000000000002` (2.2e-16 above 1), so series
   validation allows a 1e-9 overshoot instead of requiring `p <= 1`.

## Remaining scope

- Gate set tomography fitting itself (long-sequence GST, model
  estimation, gauge optimization, confidence regions).
- Multi-qubit systems (2+ qubit modelpacks, crosstalk, multi-qubit
  gates).
- Time-dependent and non-Markovian models.
- Process tomography beyond the `smq1Q_XY` target model.
- The ibmq/qiskit, stim-circuit, html-reports, and other extras.
- Report generation (HTML/PDF reports, plotting).
- macOS and Windows adapter execution.
