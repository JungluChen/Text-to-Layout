# pycqed acceptance work — checklist entry 009

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the PycQED hanger-resonator S21 fit only.**
The supported operation is a synthetic complex-S21 fit with PycQED's own
hanger model (`pycqed.analysis.fitting_models.hanger_func_complex_SI`,
`residual_complex_fcn` / `hanger_func_complex_SI_pars`) via lmfit, with the
recovered f0/Q/Qe compared against predeclared truth plus a
first-principles dip-depth check. No measurement control, instrument
driver, qubit-object, or full-toolkit claim is covered.

## Pinned source and scope

Upstream is `DiCarloLab-Delft/PycQED_py3` — note the catalog
`source_hint` (`DiCarloLab-Delft/PycQED`) does **not** exist (GitHub API
returns 404 for it); the real repository is `PycQED_py3`. PycQED is a
Python-based measurement environment for circuit-QED experiments by the
DiCarlo group at QuTech, Delft University of Technology, built on top of
QCoDeS, and "not intended as a stand-alone package" (README). It is a
measurement/control framework, not a layout or EM solver; the adapter
scope below is the one hardware-free numeric surface it exposes that can
be executed and checked against a source-anchored reference.

- Canonical upstream: `https://github.com/DiCarloLab-Delft/PycQED_py3`
- Default branch: `develop`; pinned commit
  `dcf05e699608ea434ddd727fe538ce7cfd9ece68` (merge PR #736, 2025-07-31;
  `master` is at the same commit; verified 2026-12-02 via GitHub API).
- Version: `0.3.0` (`pycqed/version.py`); latest release tag `v0.3`
  ("Third public release", prerelease, 2021-11-18). No PyPI distribution;
  the install doc prescribes clone + `python setup.py develop`.
- License: MIT, Copyright (c) 2016 DiCarlo lab-QuTech-Delft University of
  Technology (`LICENSE` file; the README's `LICENSE.md` link is broken —
  the file is named `LICENSE` with no extension). MIT is compatible.
  Zenodo DOI `10.5281/zenodo.3574563`. 76 stars / 46 forks (2026-12-02).
- Requirements as shipped (`requirements.txt`) are stale and partly
  uninstallable on modern Python: `numpy==1.21`, `qcodes==0.42.1`,
  `qutip==4.7.3`, `pygsti==0.9.6`, `zhinst==21.8.20515`, `pythonnet`,
  `PyQt5`, `pyqtgraph<=0.12.4`, `scikit-learn` 0.23.1-era pins. The
  working install (below) is a documented minimal modern subset, not the
  shipped requirements file.

## Adapter

`src/textlayout/solvers/pycqed_adapter.py::PycqedAdapter` satisfies
`textlayout.solvers.base.SolverAdapter` (lazy import; missing package or
missing fit dependency returns `SKIPPED_SOLVER_ABSENT`, never a pass).
Probe: `src/textlayout/integrations/inventory.py` id 9,
`modules=("pycqed",)`, `env_var="TEXTLAYOUT_PYCQED"`, kind `python`
(`textlayout doctor` reports `MISSING` before install, `FOUND` after;
verified by the equivalent `importlib.util.find_spec` check in the
install record and by CI tests).

Fixed smoke case (predeclared, SI units): hanger truth f0 6.5 GHz,
Q 8000, Qe 15000, A 1.0, theta 0.05 rad, phi_v 0, phi_0 0, slope 1.0;
401 sweep points over f0 +/- 4 MHz; seeded noise (seed 20261202,
sigma 0.002 on I/Q). The adapter generates the synthetic S21 with
PycQED's model, fits it back with PycQED's residual via lmfit
`leastsq`, and gates the recovery: f0 relative error <= 1e-4, Q <= 2%,
Qe <= 5%, dip-depth absolute error <= 0.005, stacked RMS residual
<= 0.005.

Two upstream quirks found while building the case, both documented here
so the next reader does not re-discover them:

- `hanger_func_complex_SI_Guess` is unusable with
  `hanger_func_complex_SI_pars`: it returns f0 in GHz
  (`value: f0*1e-9`, bounds in GHz) while `_pars` passes `pars['f0']`
  straight into the SI model, which expects Hz; its own docstring says
  "This is complete garbage". The adapter uses explicit initial guesses
  instead (f0 from the dip minimum, Q 5000, Qe 10000).
- Initial guesses must be nonzero for theta/phi_v/phi_0: with all three
  at exactly 0, `leastsq` stalls at the initial point (nfev 15, no
  movement) because zero-valued parameters get zero finite-difference
  steps. Verified 2026-12-02; the adapter seeds theta 0.01, phi_v 1e-9,
  phi_0 0.01.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-pycqed/venv`, Python 3.12.3,
Ubuntu 24.04.5 LTS x86_64; full command list and freeze in
`docs/progress/evidence/2026-12-02-154807/pycqed-install.json`):

- `pycqed @ git+https://github.com/DiCarloLab-Delft/PycQED_py3.git@dcf05e69...`
  `--no-deps` (wheel sha256
  `7f8c85d9f5be38f6a05ea73ea32a8e4d33ebde4b8cafc6691fa76da742af6237`).
- Minimal subset actually needed for the import chain plus the fit:
  `numpy==1.26.4`, `scipy==1.11.4`, `Cython==3.0.12`,
  `qutip==4.7.3` (built from source, ~9 min; wheel sha256
  `10244efe630736d40af4f00a0efc1ab4d08a148717010aa11f6d9b0f31f24402`),
  `lmfit==1.3.4`, `matplotlib==3.11.2`, `h5py==3.16.0`,
  `pandas==3.0.6`, `hsluv==5.0.5`, `qcodes==0.63.0`,
  `qcodes_loop==0.2.3`, `PyQt5==5.15.11`, `PyQt5-Qt5==5.15.19`,
  `pyqtgraph==0.14.0`, `astunparse==1.6.3`, plus the transitive deps
  skipped by `--no-deps` (`jsonschema`, `uncertainties`,
  `xarray==2025.3.1`, `colorama`, `Pillow`, `pyparsing`,
  `python-dateutil`, `cycler`, `kiwisolver`, `fonttools`,
  `contourpy==1.3.1`, `packaging`, `PyQt5-sip==12.20.1`, `asteval`,
  `dill`). `numpy==1.26.4` had to be pinned in every step: unpinned
  installs upgraded it to 2.5.5 twice.
- Why this archaeology was needed (each failure observed, not assumed):
  modern deps alone fail at `import pycqed.analysis.fitting_models` with
  `ModuleNotFoundError: No module named 'qutip.metrics'`
  (`analysis_toolbox.py` line 12; QuTiP 5 moved metrics to
  `qutip.core.metrics`). No released qutip 4.x wheel exists for Python
  3.12, so 4.7.3 was built from source. Then: `import imp` removed in
  3.12 breaks Cython 0.29.x `pyximport` (fixed by Cython 3.0.12 at
  runtime; qutip warns the version is unsupported but works);
  scipy 1.17 removed `scipy.special.sph_harm` and 1.14/1.13 removed
  `scipy.array` (1.11.4 is the newest scipy keeping both names qutip
  4.7.3 needs).

Smoke fit, 2026-12-02 15:47 CST (evidence in
`docs/progress/evidence/2026-12-02-154807/`):

- `pycqed_fit.json`: `all_gates_pass: true`; fitted f0
  6500000145.895619 Hz (rel err 2.24e-08), Ql 8011.80 (rel err
  0.00148), Qe 15011.16 (rel err 0.000744), theta 0.04927 (truth 0.05),
  A 0.99980; RMS residual 0.00200; reduced chi2 4.05e-06; nfev 55.
  A second run produced byte-identical `pycqed_fit.json` and
  `pycqed_s21.csv`.
- First-principles dip-depth check: at f = f0 the slope correction is 1
  and the propagation-delay factor has unit modulus, so
  `|S21(f0)| = A * |1 - (Q/Qe) * exp(i*theta)|`. Analytic truth
  0.46809276, analytic from fitted 0.46757074, absolute error
  -0.000522 (gate 0.005).
- `pycqed-reference-comparison.json`: independent plain-NumPy
  re-implementation of the documented hanger formula (no pycqed import),
  evaluated at the fitted parameters against the stored sweep: RMS
  (stacked real/imag, same definition as the fit) 0.0020032024096584477,
  exactly equal to the claimed fit RMS; max |delta| 0.00656; all gates
  pass. (An earlier draft compared complex-modulus RMS, which differs
  by sqrt(2); the comparison now uses the fit's own definition.)

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review (MIT,
  0.3.0, commit `dcf05e69...`), typed adapter with lazy import and
  absent-tool honesty, isolated install reproduced from the manifest,
  real hanger-fit execution with all gates passing, source-anchored
  first-principles dip-depth comparison, independent re-read, Linux
  platform run with byte-identical repeat. Source/license, execution,
  reference and platform records are retained in completed.json. Entry
  009 covers only the hanger-resonator S21 fit.
- Remaining scope: measurement control, instrument drivers and the qubit
  object (need QCoDeS instruments and physical hardware); the full
  PycQED toolkit beyond the hanger fit (resonator analysis classes,
  tomography, GST); macOS and Windows platform runs; any measured-device
  comparison.
