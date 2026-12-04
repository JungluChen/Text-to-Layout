# Ahkab acceptance work — checklist entry 057

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the series-RC low-pass probe only.**
The supported operation is a run of the pinned Ahkab 0.18 (pure-Python
SPICE-like simulator, Python 3.11, era dependencies) on one fixed
circuit: a series RC low-pass (`R = 1 kOhm`, `C = 10 nF`, `RC = 10 us`,
`fc = 1/(2*pi*R*C) = 15915.494309189533 Hz`) built **programmatically
in Python** with Ahkab's own API (no netlist file is written by hand),
driven by a 1 V AC source, swept log 100 Hz-1 MHz (41 points), plus
the same circuit's unit-step response (0.1 us step to 50 us) sampled
on the solver's adaptive grid. The probe is **two Ahkab-built
circuits of the one RC pair, run in sequence**: Ahkab's AC analysis
reads the source's `ac_value`, while the transient reads its time
`function`, so one element cannot serve both analyses. The AC
transfer function is compared against the exact
`H(f) = 1/(1 + j*f/fc)` (`|H(f)| = 1/sqrt(1+(f/fc)^2)`,
`phase(f) = -atan(f/fc)`; at the grid point nearest `fc` the exact
magnitude is `0.708586968356158` at the grid frequency
`15848.931924611159 Hz`) and the step response against the exact
`Vout(t) = 1 - exp(-t/(R*C))` at 10/20/30/40/50 us (read by
linear interpolation between the bracketing solver samples).
The results are read back **in-process as NumPy arrays**
(`ac_result["Vout"]`, `tran_result["Vout"]`), not parsed from a
text file -- that readback is the Ahkab capability this item
covers. No JJ transient, no DC sweep, no noise, no distortion,
no sensitivity, no Monte Carlo, no Verilog-A/OSDI device, no
pole-zero or symbolic analysis, no netlist-file import, no GUI,
and no full-toolkit claim is covered.

## Pinned source and scope

Upstream is Ahkab, the pure-Python SPICE-like electronic circuit
simulator -- the catalog `source_hint` is `null` (no hint to
confirm or correct). Pillar 6 (Analog / Mixed-Signal SPICE).
Ahkab is therefore an independent upstream project in its own
right -- not ngspice (#051, the engine itself), not Xyce (#052, a
different engine), not PySpice (#053, the programmatic layer over
the ngspice shared library): it is a from-scratch pure-Python
SPICE engine with its own AC / transient / OP / DC / pole-zero /
symbolic solvers. This adapter drives Ahkab's own capability --
`ahkab.Circuit` + `ahkab.new_ac` / `ahkab.new_tran` + `ahkab.run`,
with the results read back as NumPy arrays -- on a series-RC
low-pass probe. The exact numbers are the point: AC worst |H|
relative error 9.99964753607001e-10 (at 100 Hz), worst phase error
4.4999615145258076e-10 rad (at 15848.931924611159 Hz), nearest-fc
magnitude 0.7085869679650988 vs exact 0.708586968356158 (relative
error 5.518859399029739e-10); the step-response worst relative
error 2.400350007048547e-06 (at 10 us), values
0.6321190415179698 / 0.8646652858765869 / 0.9502135553048476 /
0.9816847425620538 / 0.9932623325592936 at 10/20/30/40/50 us
(relative errors 2.400350007048547e-06 / 6.581894561489426e-07 /
6.563504776921723e-07 / 3.885676528813004e-07 /
1.9717941835414e-07). All gates pass (AC 1e-6 relative / 1e-6 rad,
transient 1e-3 relative). The repeat run (same install, second
directory) reproduces the results JSON byte-for-byte (31,727 bytes,
sha256 `8ae803fd1401a36495e33b0b1ef18be51ba595c68edd1896b5f8e3407a8ccd90`).
28/28 independent re-read checks pass. Ahkab's AC errors (~1e-9)
sit three orders above ngspice's float64 noise (~5e-16): Ahkab's
own linear solver, not a round-trip artefact, sets its noise floor.

- Canonical upstream: `https://github.com/ahkab/ahkab`
  (repository; homepage `https://ahkab.readthedocs.io/`).
  Default branch `master`, HEAD
  `1e8939194b689909b8184ce7eba478b485ff9e3a` (2019-03-21,
  "bump .travis.yml"), last push 2024-04-23, not archived or
  disabled. The repository is unmaintained: no release since
  0.18 (2015-07-12), no master commit since 2019-03-21.
- Version: **Ahkab 0.18**, released 2015-07-12 (PyPI; the GitHub
  tag `v0.18` is commit
  `e6314347519d97b06fd68d1fbdb9c3348009a4c2`, "Bump version to
  0.18"). There is **no pin-vs-latest gap**: 0.18 is the upstream
  latest release and the latest tag, and the untagged master HEAD
  above is unreleased. The PyPI sdist `ahkab-0.18.tar.gz` is
  163,005 bytes, sha256
  `69625db9c5c8c4e20f16e6c0afe15b34cfce85c80a41049feda30891dcdbffe5`
  (not yanked); there is no wheel. `requires_python` is unset on
  PyPI; the sdist `setup.py` asks `numpy>1.7.0, scipy>=0.14.0,
  sympy>=0.7.6, tabulate>=0.7.3` -- those bare lower bounds would
  resolve to incompatible modern releases, so the install pins
  the era set below. The install form chosen is **the pinned
  PyPI sdist, hash-verified, into an isolated Python 3.11 venv**,
  recorded here as the reason.
- License: **GPL-2.0**. The repository's `COPYING` file is the GNU
  General Public License version 2 text (June 1991); the GitHub
  repository license field reports `GPL-2.0`; the PyPI page
  reports GPL and the classifier `License :: OSI Approved :: GNU
  General Public License (GPL)`; every source file carries the
  GPL-2.0 header. GPL-2.0 is OSI-approved, so no freeware flag
  applies (unlike #056 SPICE OPUS). The adapter keeps Ahkab
  external: it never imports Ahkab, never vendors it, and only
  invokes the user-installed interpreter as a subprocess with a
  driver script, so the GPL copyleft reaches the Ahkab program
  itself and does not reach the MIT-licensed Text-to-Layout core.
  `docs/simulators/licenses.md` gained an Ahkab row (GPL-2.0;
  pinned sdist into an isolated venv automatically).
- Python-version scope, recorded not hidden: Ahkab 0.18 runs
  unmodified **only on Python 3.11 with era dependencies**.
  Three independent incompatibilities were verified, not assumed:
  (1) `import ahkab` on Python 3.12 fails with
  `ModuleNotFoundError: No module named 'imp'` (`ahkab/transient.py`
  and `ahkab/netlist_parser.py` import the stdlib `imp` module,
  removed in 3.12); (2) with a minimal `imp` shim the AC analysis
  fails on `scipy.signal.bartlett` (removed from the `scipy.signal`
  top level in SciPy >= 1.13; present in 1.12.0); (3) with
  SciPy 1.12.0 the AC analysis fails on `np.complex` (removed in
  NumPy >= 1.24). The install therefore pins Python 3.11.11
  (python-build-standalone 20241219 tarball, 29,967,957 bytes,
  sha256
  `579aa5409eb2d10df075baa9b4d53fef52a6e3f8b991907a54a25525f1f1151c`,
  used when no system python3.11 exists) and the era set
  `numpy==1.23.5 scipy==1.12.0 sympy==1.14.0 tabulate==0.10.0`
  (plus sympy's transitive `mpmath==1.3.0`). No Ahkab source was
  patched. The adapter requires the discovered Python to be 3.11
  and Ahkab to be 0.18, and refuses anything else with a reason
  naming the requirement. Python 3.12+ support is remaining
  scope (it would need upstream fixes or compatibility shims).
  The install prefix is `$HOME/.cache/textlayout-ahkab`
  (standalone Python under `py311/`, venv under `venv/`,
  downloads under `src/`). The venv's pip freeze:
  `ahkab @ file://.../ahkab-0.18.tar.gz#sha256=69625d...`,
  `mpmath==1.3.0`, `numpy==1.23.5`, `scipy==1.12.0`,
  `sympy==1.14.0`, `tabulate==0.10.0`. The venv python is
  `venv/bin/python`, sha256
  `dcf91674cb5da75ac7b72bba86b82d8d6d15020367aafca3aa35702139bb552c`.
- Probe spec: the existing spec `modules=("ahkab",)` is **correct
  and kept**: the module name is `ahkab`; adding an executables
  entry would be wrong (the `ahkab` console script is not the
  probe surface the adapter uses). The spec gained only the
  install note pointing at `docs/integrations/plugins/057-ahkab.json`.
  The doctor probe is `MISSING` before the install (system
  Python 3.12.3, `find_spec("ahkab")` finds nothing) and `FOUND`
  after it (isolated venv Python 3.11.11, path
  `.../site-packages/ahkab/__init__.py`, version 0.18). The
  MISSING/FOUND outcomes were recorded by running the same
  `importlib.util.find_spec` check the inventory module performs,
  in each interpreter (the full doctor run is covered by the
  adapter tests in CI).
- Version probe: Ahkab has a console script but no `--version`
  flag, so the version is read by running the isolated
  interpreter with
  `import sys; print(sys.version_info[0]);
  print(sys.version_info[1]); import ahkab;
  print(ahkab.__version__)` and requiring `3`, `11`, `0.18`
  (`ahkab.__version__` is the string `"0.18"`). The adapter's
  discovery accepts an explicit python file, a
  `TEXTLAYOUT_AHKAB` install-prefix directory (resolved to
  `venv/bin/python`), a bare PATH name, or a scan of the isolated
  cache roots; the current interpreter is deliberately **not** a
  discovery surface (hermeticity). The driver takes the input
  JSON and the results JSON path as its two arguments.
- Two Ahkab 0.18 behaviours are recorded, not hidden: both
  analyses warn `has x0 set to op, unavailable. Using 'None'.`
  with the default `x0="op"`, so the driver passes `x0=None`
  explicitly (verified bit-identical to the default on the
  transient -- same 509 time points, same voltages, max
  difference 0.0); and Ahkab prints `W: Matplotlib not found.`
  on import (matplotlib is an optional plotting extra) plus a
  locale warning when `LANG` is unset -- both on stderr, both
  harmless, both retained in the solver logs.
- Two floating-point notes, recorded here: the adapter's
  `CUTOFF_HZ = 1.0/(2.0*math.pi*(1000.0*10e-9))` is
  15915.494309189533 (canonical, matching #051/#052/#053/#056),
  and the evidence re-read uses the same operation order, so the
  AC numbers agree exactly. The transient interpolation has the
  same 1-ulp ordering sensitivity (the re-read interpolates
  `v0 + (v1-v0)*frac`, the adapter `v0*(1-frac) + v1*frac`); the
  evidence checks therefore compare transient target values with
  a 1e-12 relative tolerance, not bit equality (as in #053).
  The transient grid itself is adaptive: it starts at 5 ns, not
  0, and ends 0.043 us past 50 us, so the coverage gate allows
  one 0.1 us step of slack at each end (rather than #053's exact
  0.0/50 us endpoints).
- One adapter lesson, recorded here: `Path(python).resolve()`
  resolves the venv python symlink to the standalone
  interpreter's real path, so the adapter uses
  `Path.absolute()` (not `resolve()`) for the python path in
  `execute()` (as in #053/#056).

## Output format (as produced by the pinned install)

Ahkab runs in-process and returns NumPy arrays; the driver writes
one JSON results file (31,727 bytes, schema
`textlayout.ahkab-probe-results.v1`):

- `ahkab_probe_results.json`: `ac` block with `frequency_hz`
  (41 points, 100 Hz-1 MHz, log sweep; last grid point
  `1000000.0000000024 Hz`), `out_re` / `out_im` (complex
  `V(out)`), and `tran` block with `time_s` (509 points, 0-50 us,
  adaptive grid, first point `5.000500050005e-09 s`, last
  `5.004271898405282e-05 s`) and `out_v` (`V(out)`); plus
  `ahkab_version` ("0.18") and `python_version` ("3.11.11").
  The adapter's run record (`ahkab_run.json`, schema
  `textlayout.ahkab-probe-run.v1`) carries the results sha256,
  the input/driver/output file hashes, the venv python sha256,
  and the 7 gate results.

## Cross-checks

- ngspice #051 (same series-RC circuit, same exact truth):
  a fresh run with the pinned ngspice 47 binary under
  `$HOME/.cache/textlayout-ngspice` on the identical circuit
  reproduces #051's verified numbers exactly: AC worst |H|
  relative error 5.235987824221713e-16, nearest-fc magnitude
  0.7085869683561582 vs exact 0.7085869683561582 (relative error
  0.0) at f = 15848.93192461115 Hz, transient worst relative
  error 1.7845418765477088e-06 (529 points). Ahkab's numbers are
  its own run, compared here as a cross-check, not as a source:
  AC worst |H| relative error 9.99964753607001e-10 (vs ngspice's
  5.2e-16 -- Ahkab's own solver noise floor is ~1e-9, three
  orders above float64 noise), nearest-fc magnitude
  0.7085869679650988 (vs ngspice's 0.7085869683561582; the two
  agree to 5.5e-10 relative, each within its own error vs the
  exact 0.708586968356158), transient worst relative error
  2.400350007048547e-06 (vs ngspice's 1.7845418765477088e-06,
  same order). The AC grid frequencies differ in the last digits
  (Ahkab 15848.931924611159 Hz vs ngspice 15848.93192461115 Hz)
  because the two sweepers compute the log grid differently.
- No JJ transient: Ahkab has no native Josephson-junction device
  model (the JJ RSJ transient is already covered by JoSIM #041,
  PSCAN2 #042 and WRspice #043); this item covers the pure-Python
  SPICE engine itself, in its AC + transient form. The OP / DC /
  pole-zero / symbolic analyses Ahkab also offers are not
  exercised (remaining scope).
