# PySpice acceptance work — checklist entry 053

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the series-RC low-pass probe only.**
The supported operation is a run of the pinned PySpice 1.5
(Python interface to the ngspice 47 shared library, built from the
pinned ngspice source) on one fixed circuit: a series RC low-pass
(`R = 1 kOhm`, `C = 10 nF`, `RC = 10 us`,
`fc = 1/(2*pi*R*C) = 15915.494309189533 Hz`) built
**programmatically in Python** (no netlist file is written by
hand), driven by a 1 V AC source, swept `dec 10 100 Hz-1 MHz`
(41 points), plus the same circuit's unit-step response
(0.1 us step to 50 us, 1 ps pulse edges) sampled on the solver
grid. The probe is **two PySpice-built circuits of the one RC
pair, run in sequence**: PySpice 1.5's `PulseVoltageSource`
emits only `DC <offset> PULSE(...)` -- no AC clause -- so one
element cannot serve both analyses, while
`SinusoidalVoltageSource` emits
`DC 0 AC 1 SIN(0V 1V 50Hz 0s 0Hz)` and serves the AC sweep
(verified against the installed PySpice 1.5 source). The AC
transfer function is compared against the exact
`H(f) = 1/(1 + j*f/fc)` (`|H(f)| = 1/sqrt(1+(f/fc)^2)`,
`phase(f) = -atan(f/fc)`; at the grid point nearest `fc` the exact
magnitude is `0.7085869683561583` at the true grid frequency
`15848.931924611148 Hz`) and the step response against the exact
`Vout(t) = 1 - exp(-t/(R*C))` at 10/20/30/40/50 us (read by
linear interpolation between the bracketing solver samples).
The results are read back **in-process as NumPy arrays**
(`analysis['out']`, `analysis.frequency`, `analysis.time`),
not parsed from a text file -- that readback is the PySpice
capability this item covers. No JJ transient, no DC sweep,
no noise, no distortion, no sensitivity, no Monte Carlo,
no Xyce-backend run, no netlist-file import, no GUI, and no
full-toolkit claim is covered.

## Pinned source and scope

Upstream is PySpice, the Python interface to the Ngspice / Xyce
simulators -- the catalog `source_hint`
(`FabriceSalvaire/PySpice`) is **stale on the owner**: the
repository moved to `PySpice-org/PySpice` on GitHub
(`FabriceSalvaire/PySpice` redirects there; the GitHub API
returns `full_name: PySpice-org/PySpice`). Pillar 6 (Analog /
Mixed-Signal SPICE). PySpice is therefore an independent
upstream project in its own right -- not ngspice (#051, the
engine itself) and not Xyce (#052, a different engine): it is
the programmatic layer that builds circuits in Python, runs
them in-process through a simulator shared library, and returns
structured results. This adapter drives PySpice's own
capability -- `Circuit` + `CircuitSimulator` on the
`ngspice-shared` factory, with the results read back as NumPy
arrays -- on a series-RC low-pass probe. The exact numbers are
the point: AC worst |H| relative error 3.490658549481141e-16
(at 199526.23149688827 Hz), worst phase error
2.220446049250313e-16 rad, nearest-fc magnitude
0.7085869683561582 vs exact 0.7085869683561583 (relative error
1.56681264855992e-16); the step-response worst relative error
1.7845418765477088e-06 (at 10 us), values
0.6321194307829494 / 0.8646654295882972 / 0.9502136087603049 /
0.9816847628426915 / 0.9932623325592936 at 10/20/30/40/50 us.
All gates pass (AC 1e-6 relative / 1e-6 rad, transient 1e-3
relative). The repeat run (same install, second directory)
reproduces the results JSON byte-for-byte (32,900 bytes,
sha256 `384316c6d1c1389a7a6ee80d3ca80b1d4a357cd732240be23f17d124334cd0bb`).
The AC errors (~3e-16) sit at float64 noise, as in ngspice
#051; the transient error matches ngspice's 1.78e-06 (both
dominated by the 1 ps pulse-edge lag and the interpolation).

- Canonical upstream: `https://github.com/PySpice-org/PySpice`
  (repository; `https://github.com/FabriceSalvaire/PySpice`
  redirects there). No GitHub releases (the latest-release API
  returns 404); the master branch HEAD is
  `fe08718d5a1a9af94576b5aef1fa81910f09b037` (2024-01-26,
  "readme"), last push 2026-09-03, default branch `master`,
  not archived or disabled.
- Version: **PySpice 1.5**, released 2021-05-15 (PyPI; conda-forge
  agrees 1.5 is the latest). There is **no pin-vs-latest gap**:
  1.5 is the upstream latest release, and the untagged master
  HEAD above is unreleased. The wheel
  `PySpice-1.5-py2.py3-none-any.whl` is 137,800 bytes, sha256
  `a7512163136a6af5911ba280dc97f70224ed5acfcd5647edbafca9e2053d229c`;
  the sdist `PySpice-1.5.tar.gz` is sha256
  `d28448accad98959e0f5932af8736e90a1f3f9ff965121c6881d24cdfca23d22`.
  `requires_python >=3.6`; `requires_dist`: PyYAML >=5.3,
  cffi >=1.14, matplotlib >=3.2, numpy >=1.18, ply >=3.11,
  scipy >=1.4, requests >=2.23. The install form chosen is
  **the pinned PyPI wheel into an isolated venv** (the wheel
  is pure Python; no build from source is needed for PySpice
  itself), recorded here as the reason.
- License: **GPL-3.0**. The repository's `LICENSE.txt` is the
  GNU General Public License version 3 text; the GitHub
  repository license field reports `GPL-3.0`; the PyPI page
  reports GPLv3. The adapter keeps PySpice external: it never
  imports PySpice, never vendors it, and only invokes the
  user-installed interpreter as a subprocess with a driver
  script, so the GPL copyleft reaches the PySpice program
  itself and does not reach the MIT-licensed Text-to-Layout
  core. `docs/simulators/licenses.md` gained a PySpice row
  (GPL-3.0; pinned wheel into an isolated venv automatically).
  The ngspice backend it drives is BSD-3-Clause (#051).
- Backend build (ngspice 47 shared library, same pinned
  tarball as #051, verbatim in the manifest): ngspice 47
  source tarball 13,105,136 bytes, sha256
  `894e649651f1838a14095e5a5439e7d3aa63e87ede14d283173fda4fcdef675f`.
  Two build-procedure lessons, both recorded here so the next
  rebuild does not repeat them: (1) ngspice 47's configure
  does **not** recognise `--with-ngspice-shared`
  (`configure: WARNING: unrecognized options:
  --with-ngspice-shared`); the correct option is
  **`--with-ngshared`** ("Compiles ngspice as shared library
  (dll)"), without which no `.so` is built at all (only the
  binary + share install); (2) extracting the tarball in this
  VM's unprivileged user namespace fails with "Cannot change
  ownership to uid 1000, gid 1000: Operation not permitted"
  unless `tar --no-same-owner` is used. The install prefix is
  `$HOME/.cache/textlayout-pyspice` (534 MB total: source/build
  tree 184 MB, installed ngspice 18 MB, venv 331 MB).
  Installed `libngspice.so -> libngspice.so.0.0.16`,
  9,373,840 bytes, sha256
  `64b91b738d1904cec8c033320ed5bdd1b5295605ad3d738e60daa1e7ba390bcb`;
  the ngspice binary is 47 with banner
  `ngspice-47: Circuit level simulation program` (+ KLU),
  sha256
  `1b968ed78b2f9bf1d9848fab0b25ba090da2b1de7a8692b7030326606959db4e`.
  The venv's pip list: PySpice 1.5, numpy 2.5.5, scipy 1.18.1,
  matplotlib 3.11.2, cffi 2.1.1, ply 3.11, PyYAML 6.0.4,
  requests 2.34.2. The build survived one runtime restart of
  this VM (~22:10 UTC, 2026-12-03): the restart killed the
  build and the install script resumed cleanly from the
  partial build directory (it installs any missing host
  prerequisites itself, step 0, and is resumable).
  **No PySpice or ngspice source was patched.**
- Probe spec: the existing spec
  `modules=("PySpice",)` is **correct and unchanged**: the
  module name is `PySpice`; adding an executables entry would
  be wrong (a ngspice executable entry would report PySpice
  FOUND on a machine with only #051's ngspice). The doctor
  probe is `MISSING` before the install and `FOUND` after it
  (version 1.5, path
  `.../site-packages/PySpice/__init__.py`).
- Version probe: PySpice has no CLI, so the version is read
  by running the isolated interpreter with
  `import PySpice; print(PySpice.__version__)` and matching
  `1.5`. The adapter's discovery accepts an explicit python
  file, a `TEXTLAYOUT_PYSPICE` install-prefix directory
  (resolved to `venv/bin/python`), a bare PATH name, or a
  scan of the isolated cache roots; the current interpreter
  is deliberately **not** a discovery surface (hermeticity --
  a `pip install -e ".[spice]"` install is used by pointing
  `TEXTLAYOUT_PYSPICE` at that interpreter). The driver sets
  `NGSPICE_LIBRARY_PATH` / `SPICE_LIB_DIR` itself before
  importing PySpice, because `NgSpiceShared.setup_platform()`
  reads `NGSPICE_LIBRARY_PATH` at import time.
- PySpice 1.5 logs `Unsupported Ngspice version 47` on every
  run (its version table tops out below 47; it falls back to
  the `last` table) -- harmless, recorded here; the run
  succeeds and the numbers above are unaffected.
- One adapter lesson, recorded here: `Path(python).resolve()`
  resolves the venv python symlink to `/usr/bin/python3.12`,
  so the version probe ran the system interpreter (no
  PySpice) and reported a spurious SKIPPED; the adapter
  therefore uses `Path.absolute()` (not `resolve()`) for the
  python and library paths in `execute()`.
- One floating-point note, recorded here: the adapter's
  `CUTOFF_HZ = 1.0/(2.0*math.pi*(1000.0*10e-9))` is
  15915.494309189533 (canonical, matching #051/#052), while
  the standalone smoke script's `1/(2*math.pi*1000.0*10e-9)`
  is 15915.494309189537 (1 ulp different, operation
  ordering). The adapter therefore reports AC worst
  3.490658549481141e-16 and nearest-fc exact
  0.7085869683561583, while the standalone re-analysis
  reports 4.36038776718024e-16 and 0.7085869683561582; both
  pass the gates by 9 orders of magnitude, and the evidence
  re-read uses the adapter's operation order. The transient
  interpolation has the same 1-ulp ordering sensitivity
  (the re-read interpolates `v0 + (v1-v0)*frac`, the adapter
  `v0*(1-frac) + v1*frac`); the evidence checks therefore
  compare transient target values with a 1e-12 relative
  tolerance, not bit equality.

## Output format (as produced by the pinned install)

PySpice runs in-process and returns NumPy arrays; the driver
writes one JSON results file (32,900 bytes, schema
`textlayout.pyspice-probe-results.v1`):

- `pyspice_probe_results.json`: `ac` block with
  `frequency_hz` (41 points, 100 Hz-1 MHz, dec 10),
  `out_re` / `out_im` (complex `V(out)`), and `tran` block
  with `time_s` (529 points, 0-50 us, 0.1 us step) and
  `out_v` (`V(out)`); plus `pyspice_version` ("1.5"),
  `ngspice_version` (47), the two generated netlists and
  their sha256, and the `libngspice` path. The generated
  netlists are: AC
  `.title PySpiceProbe\nVinput inp 0 DC 0V AC 1V SIN(0V 1.0V 50Hz 0s 0Hz)\nR1 inp out 1.0kOhm\nC1 out 0 10.0nF\n`
  and transient
  `.title PySpiceProbe\nVinput inp 0 DC 0V PULSE(0V 1.0V 0s 1.0ps 1.0ps 1.0s 2.0s)\nR1 inp out 1.0kOhm\nC1 out 0 10.0nF\n`
  (the input node is named `inp`, not `in`, because PySpice
  warns "Node name 'in' is a Python keyword").
  The adapter's run record (`pyspice_run.json`, schema
  `textlayout.pyspice-probe-run.v1`) carries the results
  sha256, the input/driver/output file hashes, the
  `libngspice` sha256, both netlist sha256, and the 7 gate
  results.

## Cross-checks

- ngspice #051 (same series-RC circuit, same exact truth):
  AC worst |H| relative error 5.235987824221713e-16,
  nearest-fc magnitude 0.7085869683561582 vs exact
  0.7085869683561582 (relative error 0.0), transient worst
  relative error 1.7845418765477088e-06. PySpice's numbers
  are its own run, compared here as a cross-check, not as a
  source: AC worst |H| relative error 3.490658549481141e-16,
  nearest-fc magnitude 0.7085869683561582 (identical to all
  16 digits), transient worst relative error
  1.7845418765477088e-06 (identical). The AC worst differs
  by ~2e-16 (float64 noise; #051's ASCII raw round-trip vs
  PySpice's in-memory doubles); the transient errors agree
  exactly.
- No JJ transient: PySpice drives ngspice, which has no
  native Josephson-junction device model (the JJ RSJ
  transient is already covered by JoSIM #041, PSCAN2 #042
  and WRspice #043); this item covers the Python
  programmatic interface itself, in its ngspice-shared
  form. The Xyce backend (`CircuitSimulator` factory's
  `xyce` variant) is not exercised (remaining scope).
