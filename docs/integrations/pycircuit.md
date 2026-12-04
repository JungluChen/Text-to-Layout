# PyCircuit acceptance work — checklist entry 058

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the series-RC low-pass probe only.**
The supported operation is a run of the pinned PyCircuit master
commit (circuit analysis environment, Python 3.12, pinned
dependencies) on one fixed circuit: a series RC low-pass
(`R = 1 kOhm`, `C = 10 nF`, `RC = 10 us`,
`fc = 1/(2*pi*R*C) = 15915.494309189533 Hz`) built
**programmatically in Python** with PyCircuit's own API (no netlist
file is written by hand), driven by a 1 V AC source, swept log
100 Hz-1 MHz (41 points), plus the same circuit's unit-step response
(0.1 us step to 50 us, trapezoidal integration) sampled on the
solver's adaptive grid. The probe is **two PyCircuit-built circuits
of the one RC pair, run in sequence**: PyCircuit's AC analysis reads
the source's `vac` amplitude, while the transient reads its DC value
from a zero initial state, so one element cannot serve both analyses.
The AC transfer function is compared against the exact
`H(f) = 1/(1 + j*f/fc)` (`|H(f)| = 1/sqrt(1+(f/fc)^2)`,
`phase(f) = -atan(f/fc)`; at the grid point nearest `fc` the exact
magnitude is `0.7085869683561584` at the grid frequency
`15848.93192461114 Hz`) and the step response against the exact
`Vout(t) = 1 - exp(-t/(R*C))` at 10/20/30/40/50 us (read by
linear interpolation between the bracketing solver samples).
The results are read back **as NumPy arrays from polars waveforms**
(`res.v('net2').to_numpy()`, `res.v(node, gnd).to_numpy()` plus
`res.sweep_values` for the time axis), not parsed from a text
file -- that readback is the PyCircuit capability this item covers.
No JJ transient, no DC sweep, no noise, no distortion, no
sensitivity, no Monte Carlo, no Verilog-A/OSDI device, no
pole-zero or symbolic analysis, no netlist-file import, no GUI,
and no full-toolkit claim is covered.

## Pinned source and scope

Upstream is PyCircuit, the Python circuit analysis environment --
the catalog `source_hint` is `null` (no hint to confirm or
correct), so the upstream was identified from the name plus pillar
6 (Analog / Mixed-Signal SPICE) plus the description "Circuit
analysis environment for Python". Pillar 6. PyCircuit is therefore
an independent upstream project in its own right -- not ngspice
(#051, the engine itself), not Xyce (#052, a different engine),
not PySpice (#053, the programmatic layer over the ngspice shared
library), not OpenVAF (#054, a Verilog-A compiler), not Xschem
(#055, a schematic editor), not SPICE OPUS (#056, a console
engine), not Ahkab (#057, a from-scratch pure-Python SPICE
engine): it is a circuit design and simulation environment with
its own numeric/symbolic AC / DC / transient / noise /
small-signal solvers and post-processing. This adapter drives
PyCircuit's own capability -- `SubCircuit` + `VS`/`R`/`C` +
`AC(...).solve(freqs=...)` / `Transient(..., method="trap").solve(...)`,
with the results read back as NumPy arrays -- on a series-RC
low-pass probe. The exact numbers are the point: AC worst |H|
relative error 4.1413383601839826e-16 (at 316227.7660168379 Hz),
worst phase error 2.220446049250313e-16 rad (at
31622.776601683792 Hz), nearest-fc magnitude
0.7085869683561584 vs exact 0.7085869683561584 (relative error
0.0); the step-response worst relative error
2.4673954166321508e-05 (at 10 us), values
0.6321049619148615 / 0.8646601068335519 / 0.950211650644587 /
0.9816840424981864 / 0.9932619980536099 at 10/20/30/40/50 us
(relative errors 2.4673954166321508e-05 / 5.331465186372472e-06 /
1.3481057838632523e-06 / 3.2455755840251474e-07 /
5.532004814761529e-08). All gates pass (AC 1e-6 relative /
1e-6 rad, transient 1e-3 relative). The repeat run (same
install, second directory) reproduces the results JSON
byte-for-byte (31,454 bytes, sha256
`83d884c9d02166c7ca13f25bcc0b436d277775abed5de5dbe95ba9068f9821b4`).
28/28 independent re-read checks pass. PyCircuit's AC errors
(~4e-16) sit at the float64 noise floor, like ngspice's.

- Canonical upstream: `https://github.com/henjo/pycircuit`
  (repository; homepage `https://henjo.github.io/pycircuit/`,
  docs hosted on GitHub Pages). Default branch `master`, HEAD
  `478ff7035ccd659ec60f9f97add9a68208c51c50` (2026-10-04,
  "Merge pull request #19 from henjo/polars-waveform"),
  created 2008-11-21, 62 stars, 16 forks, last push
  2026-12-03 -- actively maintained, not archived or disabled.
  There are **no tags and no releases** upstream, so the pin is
  the master commit itself, fetched as the codeload tarball
  (339,036 bytes, sha256
  `383d9bf0bfdae5f3283e32665e2021075398afcabadab3bf1ceafee8000fb5aa`).
  There is **no PyPI release of this project**: PyPI
  `pycircuit` 0.0.1 (July 2017) is David Craven's unrelated
  circuit description library (devices/packages/footprints/PCB,
  ISC license), not this analysis environment -- installing
  `pip install pycircuit` would install the wrong project, so
  the install uses the pinned commit tarball, never the PyPI
  name. The distribution version of the pinned install is the
  placeholder `"0.0"` (pyproject `version = "0.0"`); there is
  no `pycircuit.__version__` attribute.
- Namesake check (why `henjo/pycircuit` is the item, not a
  look-alike): `orestesmas/pycirkuit` is a GUI/CLI front-end for
  Circuit Macros (schematic *drawing*, not analysis);
  `pycircuit-new` on PyPI is a 2025 single-file MNA toy
  simulator by a different author; `PTO-ISA/pyCircuit` is a
  Python-first hardware construction toolkit with MLIR
  compilation (BSD-3-Clause, different project, different
  description); `dvc94ch/pycircuit` is a fork of `henjo/pycircuit`
  (deprecated in favour of electron-lang.org, last push 2022),
  not upstream. Only `henjo/pycircuit` carries the exact
  description "Circuit analysis environment for Python" with a
  maintained AC/DC/transient analysis implementation.
- Version: **pinned master commit
  `478ff7035ccd659ec60f9f97add9a68208c51c50`** (2026-10-04).
  There is **no pin-vs-latest gap**: the pin IS the master HEAD
  at audit time (the last push, 2026-12-03, did not move the
  commit -- the commit list's first entry is the pinned commit;
  no newer commit exists). The install form chosen is **the
  pinned codeload tarball, hash- and size-verified, into an
  isolated Python 3.12 venv**, recorded here as the reason.
- License: **BSD-3-Clause**. The repository's `LICENSE` file is
  the 3-clause BSD text ("Copyright (c) 2008 Pycircuit
  Development Team"); the GitHub repository license field
  reports `NOASSERTION` -- a detection failure, not an absent
  license (the same pattern as #055 Xschem, where the license
  field reported NOASSERTION while the LICENSE file governed).
  BSD-3-Clause is OSI-approved, so no freeware flag applies
  (unlike #056 SPICE OPUS). The adapter keeps PyCircuit
  external: it never imports PyCircuit, never vendors it, and
  only invokes the user-installed interpreter as a subprocess
  with a driver script. `docs/simulators/licenses.md` gained a
  PyCircuit row (BSD-3-Clause; pinned commit tarball into an
  isolated venv automatically).
- Python-version scope, recorded not hidden: PyCircuit
  requires Python >= 3.11 (pyproject `requires-python`).
  The pinned install was verified on system Python 3.12.3
  with the dependency versions resolved for the pinned commit
  on 2026-12-04 (`numpy==2.5.5 scipy==1.18.1 sympy==1.14.0
  jax==0.12.1 pydot==4.0.1 polars-waveform[pandas]==0.1.0
  pytest-xdist==3.8.0`, plus transitive `jaxlib==0.12.1
  pandas==3.1.2 polars==2.2.0 mpmath==1.3.0`). No PyCircuit
  source was patched. The adapter accepts a discovered Python
  of 3.11 or 3.12 and requires the installed source to be the
  pinned commit (see the version probe below). The install
  prefix is `$HOME/.cache/textlayout-pycircuit-058` (venv
  under `venv/`, downloads under `src/`). The venv's pip
  freeze: `pycircuit @ file://.../pycircuit-478ff70....tar.gz
  #sha256=383d9bf0...`, `jax==0.12.1`, `jaxlib==0.12.1`,
  `mpmath==1.3.0`, `numpy==2.5.5`, `pandas==3.1.2`,
  `polars==2.2.0`, `polars-waveform==0.1.0`, `pydot==4.0.1`,
  `pytest==9.2.0`, `pytest-xdist==3.8.0`, `scipy==1.18.1`,
  `sympy==1.14.0` (plus pip's own transitive set). The venv
  python is `venv/bin/python`, sha256
  `e50d468e8b0adfb05733f5b87b3cff34829c4a8c1aea50c865aa8bdfe4bb150f`
  (a symlink to the system python3.12 binary; the hash is of
  its content).
- Probe spec: the existing spec `modules=("pycircuit",)` is
  **correct and kept**: the module name is `pycircuit`;
  adding an executables entry would be wrong (PyCircuit has
  no CLI entry point that the adapter uses). The spec gained
  only the install note pointing at
  `docs/integrations/plugins/058-pycircuit.json`. The doctor
  probe is `MISSING` before the install (system Python 3.12.3,
  `find_spec("pycircuit")` finds nothing) and `FOUND` after it
  (isolated venv Python 3.12.3, path
  `.../site-packages/pycircuit/__init__.py`). The MISSING/FOUND
  outcomes were recorded by running the same
  `importlib.util.find_spec` check the inventory module
  performs, in each interpreter (the full doctor run is covered
  by the adapter tests in CI). Note: the doctor probe's version
  is `null` after install -- PyCircuit has no `__version__`
  attribute, and `_module_version` reads only that attribute;
  `importlib.metadata` reports the placeholder `"0.0"`. The
  version is advisory only; the adapter's own version probe
  verifies the source pin instead.
- Version probe: PyCircuit has no console script and no
  `--version` flag, so the version is read by running the
  isolated interpreter with
  `import sys, json, importlib.metadata as m;
  print(sys.version_info[0]); print(sys.version_info[1]);
  print(m.version('pycircuit'));
  print(m.distribution('pycircuit').read_text('direct_url.json') or '');
  import pycircuit`
  and requiring `3`, `11` or `12`, `"0.0"`, and a
  `direct_url.json` whose `archive_info.hash` equals the
  pinned tarball hash (`sha256=383d9bf0...`, as pip records for
  a local-file install) or whose `vcs_info.commit_id` equals
  the pinned commit (as pip records for a git install). A bare
  `"0.0"` from any other source is refused. The adapter's
  discovery accepts an explicit python file, a
  `TEXTLAYOUT_PYCIRCUIT` install-prefix directory (resolved to
  `venv/bin/python`), a bare PATH name, or a scan of the
  isolated cache roots; the current interpreter is deliberately
  **not** a discovery surface (hermeticity). The driver takes
  the input JSON and the results JSON path as its two
  arguments.
- One PyCircuit behaviour is recorded, not hidden: its
  transient solver's default backward-Euler integration
  (`method="euler"`) carries a first-order discretisation error
  on this probe (worst relative error 2.515e-03 at 10 us on the
  0.1 us grid), so the driver selects PyCircuit's documented
  trapezoidal integration (`method="trap"`, a parameter of its
  `Transient` analysis, not a patch); the trapezoidal run's
  worst relative error is 2.467e-05 (gear2 gives 1.538e-05 on
  the same probe, also measured, not used). The transient grid
  is adaptive: it starts at 0.1 us, not 0, and ends at
  4.9999999999999996e-05 s (one ulp short of 50 us), so the
  coverage gate allows one 0.1 us step of slack at each end
  (rather than #053's exact 0.0/50 us endpoints).
- Two floating-point notes, recorded here: the adapter's
  `CUTOFF_HZ = 1.0/(2.0*math.pi*(1000.0*10e-9))` is
  15915.494309189533 (canonical, matching #051/#052/#053/#056/
  #057), and the evidence re-read uses the same operation
  order, so the AC numbers agree exactly. The transient
  interpolation has the same 1-ulp ordering sensitivity (the
  re-read interpolates `v0 + (v1-v0)*frac`, the adapter
  `v0*(1-frac) + v1*frac`); the evidence checks therefore
  compare transient target values with a 1e-12 relative
  tolerance, not bit equality (as in #053/#057).
- One adapter lesson, recorded here: `Path(python).resolve()`
  resolves the venv python symlink to the system interpreter's
  real path, so the adapter uses `Path.absolute()` (not
  `resolve()`) for the python path in `execute()` (as in
  #053/#056/#057).

## Output format (as produced by the pinned install)

PyCircuit runs in-process and returns polars waveforms; the
driver writes one JSON results file (31,454 bytes, schema
`textlayout.pycircuit-probe-results.v1`):

- `pycircuit_probe_results.json`: `ac` block with
  `frequency_hz` (41 points, 100 Hz-1 MHz, log sweep; last grid
  point `1000000.0 Hz`), `out_re` / `out_im` (complex `V(out)`),
  and `tran` block with `time_s` (504 points, 0-50 us, adaptive
  grid, first point `1e-07 s`, last `4.9999999999999996e-05 s`)
  and `out_v` (`V(out)`); plus `pycircuit_commit`
  (`478ff7035ccd659ec60f9f97add9a68208c51c50`),
  `pycircuit_version` ("0.0") and `python_version` ("3.12.3").
  The adapter's run record (`pycircuit_run.json`, schema
  `textlayout.pycircuit-probe-run.v1`) carries the results
  sha256, the input/driver/output file hashes, the venv python
  sha256, and the 7 gate results.

## Cross-checks

- ngspice #051 (same series-RC circuit, same exact truth):
  a fresh run with the pinned ngspice 47 binary under
  `$HOME/.cache/textlayout-ngspice` on the identical circuit
  reproduces #051's verified numbers exactly: AC worst |H|
  relative error 5.235987824221713e-16, nearest-fc magnitude
  0.7085869683561582 vs exact 0.7085869683561582 (relative error
  0.0) at f = 15848.93192461115 Hz, transient worst relative
  error 1.7845418765477088e-06 (529 points). PyCircuit's
  numbers are its own run, compared here as a cross-check, not
  as a source: AC worst |H| relative error
  4.1413383601839826e-16 (vs ngspice's 5.2e-16 -- both at the
  float64 noise floor), nearest-fc magnitude
  0.7085869683561584 (vs ngspice's 0.7085869683561582; the two
  agree to 3.1336252971198404e-16 relative, each within its own
  error vs the exact 0.7085869683561584 / 0.7085869683561582),
  transient worst relative error 2.4673954166321508e-05 (vs
  ngspice's 1.7845418765477088e-06 -- PyCircuit's trapezoidal
  integration error dominates, as documented above). The AC
  grid frequencies differ in the last digits (PyCircuit
  15848.93192461114 Hz vs ngspice 15848.93192461115 Hz)
  because the two sweepers compute the log grid differently.
- No JJ transient: PyCircuit has no native Josephson-junction
  device model (the JJ RSJ transient is already covered by
  JoSIM #041, PSCAN2 #042 and WRspice #043); this item covers
  the Python circuit analysis environment itself, in its AC +
  transient form. The OP / DC / pole-zero / symbolic / noise
  analyses PyCircuit also offers are not exercised (remaining
  scope).
