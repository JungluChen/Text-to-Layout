# Mitiq acceptance work — checklist entry 050

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for Mitiq zero-noise extrapolation and
independent analytic readback only.** The supported operation is a run
of the pinned Mitiq 1.1.0 isolated install in which the real upstream
`zne.execute_with_zne` extrapolates `<Z>` for a single X gate on one
qubit (ideal value -1) with `RichardsonFactory([1.0, 2.0, 3.0])` as the
primary and `LinearFactory` as the cross-check, both with `fold_all`,
on a deterministic Cirq density-matrix executor; the repository's own
stdlib JSON reader reads the retained ZNE values back and compares
them against the exact -1; and the same setup under a depolarizing
noise model (p=0.05) checks that the Linear mitigation moves the noisy
value toward -1. No other mitigation technique (probabilistic error
cancellation, Clifford data regression, dynamical decoupling,
readout-error mitigation), multi-qubit circuit, open-system dynamics,
optimal control, steady-state solve, or full-toolkit claim is covered.
This item plugs error-mitigation evaluation into the repository's
interchange flow: the repository simulates and lays out
superconducting circuits, OpenQL (#047) compiles quantum programs,
QuTiP (#048) evolves a quantum state under a Hamiltonian, and pyGSTi
(#049) evaluates the outcome probabilities of a gate sequence on a
calibrated gate-set model — but nothing in it mitigates the error of a
noisy expectation value, which is the elementary check of any
error-mitigation surface.

## Pinned source and scope

Upstream is `unitaryfoundation/mitiq` — Mitiq, a toolkit for applying
error mitigation techniques on most quantum computers (zero-noise
extrapolation, probabilistic error cancellation, Clifford data
regression, dynamical decoupling, readout-error mitigation). It is a
PyPI package installed with pip from the pinned wheel; the install
pins the release, not `main`.

- Canonical upstream: `https://github.com/unitaryfoundation/mitiq`
- Default branch: `main`; pinned release `1.1.0` (published
  2026-09-04), tag `v1.1.0`, tag commit
  `66d9a6bbd4d727296eafce5aa1bbaacc7ebb132b` (verified 2026-12-10 via
  GitHub API). `main` HEAD at review time is
  `7165eb332a1d4fa36f1acd5c98bed2240ccbb7f2` (2026-12-09), so there is a
  pin-vs-latest gap of one day of commits; the install pins the
  release, not `main`.
- Version: `1.1.0` (latest release at review time). The pinned install
  artifact is the PyPI wheel
  `mitiq-1.1.0-py3-none-any.whl` (395,648 bytes, sha256
  `353807dfec1ba96c2814d2e6e3b4d2456eb9b37e07facb856f7b5a8bc0d10305`,
  downloaded and hash-verified against the PyPI record before install).
  The PyPI distribution is `mitiq`; the importable module is `mitiq`
  (`import mitiq`). The wheel is pure Python (`py3-none-any`), not
  cp312-only, so the install recipe selects Python 3.12 when present
  (3.11 as fallback) and validates the interpreter against
  `requires_python` (>=3.11,<3.13) before creating the venv (the Codex
  P2 lesson from #047, applied from the start).
- License: **GPL-3.0** (GitHub license field `GPL-3.0`, PyPI `license`
  field `GPL v3.0`, and the `LICENSE` file at the repo root containing
  the FSF GPL-3.0 text). This is the first fully-GPL tool in the
  integration pipeline. Treatment per the standing rules (no GPL code
  vendored; attribution for every tool): the tool is invoked only as
  an external process from an isolated venv (subprocess + file
  exchange), the repository never imports `mitiq` (the adapter's
  `_driver_source` string is the only place the import appears, and it
  runs under the isolated venv python), nothing is redistributed, and
  the license is attributed here, in
  `external_tools/registry.toml` (and the generated
  `THIRD_PARTY_NOTICES.md`), and in
  `docs/integrations/plugins/050-mitiq.json`. The `LICENSE` file is
  the plain FSF GPL-3.0 text with no separate code copyright line; the
  copyright holder recorded in the registry is Unitary Foundation, per
  the package metadata (`Author-email: Unitary Foundation
  <info@unitary.foundation>`). The GPL-3.0 license is called out
  prominently in the PR description so the merge decision is informed.
- Resolved by pip for the pinned install at install time: cirq-core
  1.6.1, numpy 2.2.6, scipy 1.17.1, matplotlib 3.11.2, networkx 3.7,
  pandas 2.3.3, tabulate 0.10.0, sympy 1.14.0, tqdm 4.70.1,
  typing_extensions 4.16.0 (plus `mitiq` 1.1.0 itself; pip 26.3.1,
  setuptools 84.2.1, wheel 0.48.0). The install is the isolated pip
  install per `docs/integrations/plugins/050-mitiq.json` (venv
  `$HOME/.cache/textlayout-mitiq`, 735,764,204 bytes after the probe
  runs; `mitiq-smoke` probe launcher; first attempt succeeded).

## Relation to the repository's existing surfaces

This item does not invent the error-mitigation surface. The repository
already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 50,
  module-only (`modules=("mitiq",)`). It is corrected here:
  `executables=("mitiq-smoke",)`, `env_var="TEXTLAYOUT_MITIQ"`, plus
  a note recording the pinned release and the GPL-3.0 license.
- The ZNE probe itself: no other item mitigates a noisy expectation
  value, so there is no prior ZNE surface to reuse or collide with.
  The analytic truth in the adapter is new, stdlib-only code written
  for this probe (an X gate flips `|0>` to `|1>`, so `<Z> = -1`; the
  identity leaves `|0>`, so `<Z> = +1`); it is not a second copy of
  any existing simulator. The pyGSTi item (#049) is the nearest
  neighbour: it evaluates the outcome probabilities of a gate sequence
  on a calibrated gate-set model, while this item extrapolates a noisy
  expectation value toward its noiseless limit — gate-set evaluation
  and error mitigation are complementary, not overlapping.

## Probe

The probe is zero-noise extrapolation of `<Z>` for a single X gate on
one qubit (`|0>` -> `|1>`, exact ideal `<Z> = -1`), using a
deterministic Cirq density-matrix simulator executor (`Tr(rho Z)`, no
sampling). Primary: `zne.execute_with_zne` with
`RichardsonFactory([1.0, 2.0, 3.0])` and `scale_noise=zne.scaling.fold_all`;
cross-check: the identical setup with `LinearFactory`. A depolarizing
noise executor (`cirq.depolarize(p=0.05)` via
`DensityMatrixSimulator(noise=...)`, still deterministic) checks the
mitigation: the unmitigated noisy value is -0.9333333075046539 (error
6.667e-02) and the Linear-mitigated value is -1.013530785838763
(error 1.353e-02, a 4.9x improvement; gate requires improvement plus
mitigated error <= 0.02). The Richardson-mitigated noisy value is
-0.8130370900034894 (error 1.87e-01 — worse, not gated; see upstream
fact 2 for why).

Measured on Linux (Ubuntu 24.04.5 LTS, x86_64, Python 3.12.3), return
code 0: driver runtime 5.7621365509994575 s (ZNE 0.0235 s, noisy
0.0361 s; the bulk is importing mitiq, cirq, and numpy). Noiseless
Richardson -0.9999999999999977 (max abs error 2.3314683517128287e-15),
noiseless Linear -0.9999999999999997 (max abs error
3.3306690738754696e-16), cross difference 1.9984014443252818e-15 (1e-9
gates). The identity-gate control (single `cirq.I`, so the qubit stays
in `|0>`, exact `<Z> = +1`) is detected: unmitigated 1.0 exactly,
Richardson 0.9999999999999977, Linear 0.9999999999999997, max
difference from the probe 2.0. Two identical probe runs reproduce the
retained ZNE values exactly (JSON-identical; the run record differs
only in the runtime floats). Evidence in
`docs/progress/evidence/2026-12-10-205100/` (run record, control
record, independent stdlib re-read `mitiq-verify.py` with all gates
passing and the control detected, install + platform-run records,
retained ZNE values). macOS/Windows not run.

## Upstream facts found while building the case

1. In 1.1.0 `zne.scaling.fold_gates` no longer exists; the
   deterministic folding is `fold_all` (and `fold_global`); the
   default `scale_noise` is `fold_gates_at_random`, which is
   non-deterministic unless seeded, so the probe passes `fold_all`
   explicitly (`execute_with_zne` signature: `(circuit, executor,
   observable=None, *, factory=None, scale_noise=fold_gates_at_random,
   num_to_average=1)`).
2. `fold_all` only realizes odd scale factors on these small circuits:
   it folds a gate G into G G-dagger G, so scale factor 2 on a
   one-gate circuit returns the unfolded circuit (achieved factors are
   1 and 3, not 1 and 2) — Richardson extrapolation therefore
   extrapolates from wrong abscissae and WORSENS the noisy value,
   while the Linear factory is robust to it and is the mitigation
   factory; Richardson is still the primary exact gate on the noiseless
   executor, where every scale factor returns -1.
3. A `cirq.Circuit()` with no gates has no qubits, so the
   density-matrix simulator returns a 1x1 density matrix and `Tr(rho
   Z)` fails with a matmul dimension error; the control therefore uses
   a single identity gate (`cirq.I`), which keeps the qubit and leaves
   the state at `|0>`; a single-point factory
   (`RichardsonFactory([1.0])`) is rejected by Mitiq (`ValueError: At
   least 2 scale factors are necessary`), so there is no
   no-extrapolation control through the factory.
4. Every `execute_with_zne` call on this one-gate circuit prints one
   `UserWarning: The input circuit is very short. This may reduce the
   accuracy of noise scaling.` (`mitiq/zne/inference.py:88`) to stderr
   — four in the probe run, two in the control run. It is a warning,
   not an error; the values are still exact to 2.3e-15, and the warning
   is the expected signature on stderr.

## Remaining scope

- Zero-noise extrapolation with other factories (ExpFactory,
  PolyFactory, AdaExpFactory) and other folding methods (fold_global,
  fold_gates_at_random with a fixed seed).
- Other error-mitigation techniques in Mitiq (probabilistic error
  cancellation, Clifford data regression, dynamical decoupling,
  readout-error mitigation).
- Multi-qubit circuits and larger depths.
- Other noise models and scale-factor sets.
- The mitiq benchmarks, calibration, and executor integrations
  (Qiskit, Braket, PennyLane).
- Report generation and plotting.
- macOS and Windows adapter execution.
