# Qiskit Dynamics acceptance work — checklist entry 010

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the Qiskit Dynamics two-level Rabi-oscillation
solve only.** The supported operation is a fixed detuned-drive evolution of
`|0>` over one generalized Rabi period with `qiskit_dynamics.Solver`, with
the excited-state population `P1(t)` compared against the analytic
two-level formula plus a state-norm check. No Lindblad/dissipative
evolution, pulse schedule, JAX backend, or full-toolkit claim is covered.

## Pinned source and scope

Upstream is `qiskit-community/qiskit-dynamics` — the catalog
`source_hint` is correct (verified 2026-12-02 via GitHub API). Qiskit
Dynamics is an open-source Qiskit package for building, transforming,
and solving time-dependent quantum systems, with NumPy as the default
array backend and JAX as an optional backend. It is a dynamics solver,
not a layout or EM solver; the adapter scope below is the one
hardware-free numeric surface it exposes that can be executed and
checked against a source-anchored reference.

**Upstream maintenance status (material to this scope): the repository
states "This repo is no longer being actively maintained", and 0.6.0
(2025-10-07) is its final release.** The adapter pins that final
release; no future upstream maintenance is expected or relied on, and
the remaining scope below does not assume any.

- Canonical upstream: `https://github.com/qiskit-community/qiskit-dynamics`
- Default branch: `main`; pinned tag `0.6.0`, commit
  `e121943a50822f3f8cbd04e6d601a17b61b31a42` ("fixing setupools to
  setuptools", 2025-10-07; verified 2026-12-02 via GitHub API).
- Version: `0.6.0` (PyPI `qiskit-dynamics==0.6.0`, latest release,
  published 2025-10-07). Install doc prescribes `pip install
  qiskit-dynamics`.
- License: Apache License 2.0, Copyright 2017 IBM and its contributors
  (`LICENSE.txt`). Apache-2.0 is compatible. JOSS paper DOI
  `10.21105/joss.05853`. 117 stars / 65 forks (2026-12-02).
- Requirements as shipped (PyPI `requires_dist`): `numpy>=1.17`,
  `scipy>=1.4`, `matplotlib>=3.0`, `qiskit<=1.3`, `multiset>=3.0.1`,
  `sympy>=1.12`, `arraylias`; `jax`/`jaxlib` only under the `[jax]`
  extra, which is not installed here. The working install (below) is a
  single pinned `pip install qiskit-dynamics==0.6.0`, which resolves
  `qiskit 1.3.0`.

## Adapter

`src/textlayout/solvers/qiskit_dynamics_adapter.py::QiskitDynamicsAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy import; missing
package returns `SKIPPED_SOLVER_ABSENT`, never a pass). Probe:
`src/textlayout/integrations/inventory.py` id 10,
`modules=("qiskit_dynamics",)`, `env_var="TEXTLAYOUT_QISKIT_DYNAMICS"`,
kind `python` (`textlayout doctor` reports `MISSING` before install,
`FOUND` after; verified by the equivalent `importlib.util.find_spec`
check in the install record and by CI tests).

Fixed smoke case (predeclared; time in us, angular frequencies in
rad/us): two-level Hamiltonian `H = (Delta/2) sigma_z + (Omega/2)
sigma_x` with Omega `2*pi*1.0`, Delta `2*pi*0.5`; initial state `|0>`;
201 points over one generalized Rabi period `T_R = 2*pi/Omega_R`,
`Omega_R = sqrt(Omega^2 + Delta^2)` = 7.024814731040727 rad/us,
`T_R` = 0.8944271909999159 us; solver tolerances rtol 1e-10, atol
1e-12. The adapter evolves with `Solver(static_hamiltonian=H)` and
gates the solver `P1(t)` against the analytic two-level formula
`P1(t) = (Omega^2/Omega_R^2) * sin^2(Omega_R*t/2)`: max absolute error
<= 1e-6, RMS error <= 1e-7, max state-norm error <= 1e-6, solver success.
A P1-maximum cross-check compares the solver peak against the analytic
peak `Omega^2/Omega_R^2` = 0.8 (tolerance 1.25e-4 percent, via the shared
`target_comparison`).

One upstream API note found while building the case, documented here so
the next reader does not re-discover it: `HamiltonianModel` takes
`static_operator=`, not `static_hamiltonian=` — the latter keyword
belongs to `Solver` itself. The adapter constructs the `Solver`
directly with `static_hamiltonian=H`.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-qiskit-dynamics/venv`,
Python 3.12.3, Ubuntu 24.04.5 LTS x86_64; full command list and freeze
in `docs/progress/evidence/2026-12-02-162912/qiskit-dynamics-install.json`):

- `qiskit-dynamics==0.6.0` (wheel sha256
  `e76e8a97258a00fd50a62f64b0ccbc4ecd4429762a7402eada8afeb85e5b4ca7`),
  resolving to `qiskit==1.3.0`, `numpy==2.5.5`, `scipy==1.18.1`,
  `matplotlib==3.11.2`, `sympy==1.14.0`, `multiset==3.2.0`,
  `arraylias==0.1.1`, plus their transitive deps (`rustworkx`,
  `symengine`, `stevedore`, `dill`, `pillow`, `fonttools`, `kiwisolver`,
  `contourpy`, `cycler`, `pyparsing`, `python-dateutil`, `packaging`,
  `mpmath`, `tzdata`, `typing-extensions`). One pinned pip install;
  no build-from-source step was needed.
- Default solver tolerances are not tight enough for the gates: with
  the `Solver` defaults the max `|P1 - analytic|` is 2.19e-4 (verified
  2026-12-02 in the isolated venv). The adapter therefore passes
  rtol 1e-10 / atol 1e-12, which brings the max error to 2.05e-10.

Smoke run, 2026-12-02 16:29 CST (evidence in
`docs/progress/evidence/2026-12-02-162912/`):

- `qiskit_dynamics_run.json`: `all_gates_pass: true`; max P1
  0.8000000000999009 (analytic 0.8, abs error 9.99e-11), P1 at the
  midpoint (T_R/2) 0.8000000000999009, max abs P1 error
  2.0478319040506676e-10, RMS P1 error 6.314715782524954e-11, max norm
  error 3.7584757528463797e-10; solver success, status 0, nfev 182.
- A second run produced byte-identical `qiskit_dynamics_run.json` and
  `qiskit_dynamics_p1.csv` (diff: no output; the persisted record
  carries no wall-clock field, so repeats are byte-identical).
- `qiskit-dynamics-reference-comparison.json`: independent plain-NumPy
  re-implementation of the documented two-level Rabi formula (no
  qiskit_dynamics import), evaluated against the stored solver P1
  column: stored analytic column matches the recomputation exactly,
  max abs delta 2.0478319040506676e-10 and RMS delta
  6.314715782524954e-11, exactly equal to the claimed run errors;
  P1-max cross-check agrees; all gates pass.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review (Apache-2.0,
  0.6.0 final release, commit `e121943a...`, unmaintained status
  recorded), typed adapter with lazy import and absent-tool honesty,
  isolated install reproduced from the manifest, real Rabi evolution
  with all gates passing, source-anchored first-principles analytic
  comparison, independent re-read, Linux platform run with
  byte-identical repeat. Source/license, execution, reference and
  platform records are retained in completed.json. Entry 010 covers
  only the two-level Rabi-oscillation solve.
- Remaining scope: Lindblad/dissipative evolution (needs dissipator
  models and decoherence parameters); pulse schedules and
  `DynamicsBackend` (needs Qiskit Pulse schedules); the JAX backend
  (optional extra, not installed or tested); multi-level / coupled
  systems and rotating-frame transformations; macOS and Windows
  platform runs; any measured-device comparison. No upstream
  maintenance is expected for any of these (0.6.0 is the final
  release).
