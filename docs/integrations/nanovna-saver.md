# NanoVNA-Saver acceptance work — checklist entry 026

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for NanoVNA-Saver dialect validation and
measured-sweep resonator extraction only.** The supported operation is a
run of the pinned NanoVNA-Saver 0.7.3 isolated install in which the real
upstream `NanoVNASaver.Touchstone.save()` writes a synthetic series-RLC
shunt resonator (known f0/Q) as Saver-dialect `.s1p`/`.s2p` files, the
repository's own Touchstone reader reads them back, the adapter validates
the exact Saver dialect, and f0/Q are extracted from the `.s1p` S11 dip
and compared against the known model values, cross-checked by the `.s2p`
S21 notch minimum and S11 peak. No hardware NanoVNA connection,
calibration, filter analysis, GUI use, or full-toolkit claim is covered.
This item plugs measured VNA data into the repository's measurement flow,
which otherwise loads JSON/CSV records only — no VNA sweep ingestion
existed before it.

## Pinned source and scope

Upstream is `NanoVNA-Saver/nanovna-saver` — a multiplatform GUI to save
Touchstone files from a NanoVNA, sweep spans in segments, and display /
analyze the data. It is a Python package installed with pip from git
(no PyPI release); the install pins the release tag, not `main`.

- Canonical upstream: `https://github.com/NanoVNA-Saver/nanovna-saver`
- Default branch: `main`; pinned release `v0.7.3` (published 2025-02-24),
  tag commit `e2785672755e6b42e0a65ad61bd9994f8a3aa764` (verified
  2026-12-10 via GitHub API; the tag message is `Fix/sweep band
  selection (#806)`). `main` HEAD at review time is
  `3445a0ab86161f9c886c9d6f215eb57cab9b6f45` (2026-04-18, "Fix empty str
  check."); the install pins the release, not `main`.
- Version: `0.7.3` (latest release at review time). The pinned install
  artifact is the wheel pip builds from the tag,
  `nanovnasaver-0.7.3-py3-none-any.whl` (sha256
  `1e2b6838b6b932ac34ab76255c10e74bf89806f5c79756bb9a7d2571a0f238e6`).
- License: GPL-3.0-or-later (`pyproject.toml`
  `license = {text = "GPL-3.0-or-later"}`, file `licenses/LICENSE.txt`,
  GPL header on every source file). Copyleft: external-tool / data-format
  interop only; no GPL code is vendored into the MIT repository and the
  tool is attributed here. Same treatment as KLayout/Gmsh.
- Resolved by pip for the pinned install at install time: PySide6 6.12.1
  (Essentials/Addons/WebEngine/Pdf), numpy 2.5.5, scipy 1.18.1, pyserial
  3.5, setuptools-scm 10.3.4 (plus packaging 26.4, shiboken6 6.12.1,
  vcs-versioning 2.6.0).

## Relation to the repository's existing surfaces

This item does not invent the Touchstone surface. The repository already
contains, prior to this item:

- `src/textlayout/interchange/touchstone.py` (PR #107, merged 2026-12-06):
  `read_touchstone` / `parse_touchstone` / `write_touchstone`, validated
  for finiteness, strictly increasing frequencies, 1/2-port, RI/MA/DB,
  rejecting Touchstone 2.x. **No second Touchstone parser is written
  here.** #026 builds on top of that reader.
- `src/textlayout/integrations/inventory.py`: probe spec id 26,
  `modules=("NanoVNASaver",)`, `executables=("NanoVNASaver",)`, no
  `env_var`, no note. That spec was **incomplete** and is corrected here:
  `executables=("NanoVNASaver", "nanovna-saver-smoke")`,
  `env_var="TEXTLAYOUT_NANOVNA_SAVER"`, plus a note recording the
  `__init__`-pulls-Qt fact (see below).
- `src/textlayout/measurement/loaders.py`: loads JSON/CSV measurement
  records only — no VNA sweep ingestion exists; that is the gap #026
  fills.

What was missing, and what this item supplies: the source/license review
(this document), the typed `SolverAdapter`, the plugin manifest, an
isolated install actually performed from the pinned tag, a real execution
with the upstream writer plus a source-backed numerical comparison, and
the `completed.json` entry.

## Adapter

`src/textlayout/solvers/nanovna_saver_adapter.py::NanovnaSaverAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy discovery of the
isolated venv python; missing install returns `SKIPPED_SOLVER_ABSENT`,
never a pass). It mirrors the BEMPP adapter's discovery shape:
`discover_nanovna_saver` returns the install prefix,
`nanovna_saver_python` the venv interpreter, `nanovna_saver_version` the
`importlib.metadata` version in that venv. Probe: inventory id 26
(`textlayout doctor` reports `MISSING` before install, `FOUND` after;
verified by the hermetic probe tests and by the live probe test against
the real install).

Fixed smoke case (predeclared): a series-RLC shunt resonator, f0 = 5.0
GHz, Q = 100, R = Z0 = 50 ohm (matched at resonance, so the one-port S11 dip
reaches zero), L = 1.5915494309189535e-07 H, C = 6.366197723675814e-15 F,
401 points over 4.5–5.5 GHz (2.5 MHz steps; f0 is on-grid). The driver
is a generated self-contained script (`run_nanovna_saver_sweep.py`,
written by `prepare()` into the output directory); it imports no
repository code and runs under the isolated venv python. It computes
the shunt S-parameters from the model (`Y = 1/(R + j(ωL − 1/ωC))`)
with the one-port and two-port reflections kept separate (Codex review,
PR #140, P2): `.s1p` S11 = `(Z − Z0)/(Z + Z0)` (dip), `.s2p`
S11 = `−Y·Z0/(2 + Y·Z0)` (peak of 1/3 at resonance — port 2 terminates
in Z0) and S21 = `2/(2 + Y·Z0)` (notch of 2/3 at resonance), S12/S22
identically zero — and writes them with the real upstream writer:
`.s1p` via `save(1)`, `.s2p` via `save(4)`.

Two anti-tamper rules, following the #098 h5py lesson:
`assess_nanovna_saver_run` recomputes f0/Q from the files themselves
(read through the repository reader, dialect-validated, extracted from
the S11 dip) and never trusts the record's own flags, and `verify()`
only returns true when the result also carries in-tolerance f0 and Q
target comparisons and a `QuantityEvidence` record that the shared
`evidence/` contract accepts — a hand-built result with
`all_gates_pass=True` but no extracted f0/Q or no retained solver
outputs cannot mint `PHYSICS_VERIFIED`.

First-principles reference: for a series RLC, `L = Q·R/ω0` and
`C = 1/(ω0²·L)`; the extraction is exact, not an approximation — f0 is
the frequency of minimum |S11|; `Z = Z0(1 + S11)/(1 − S11)` recovers the
DUT impedance; `R = Re(Z(f0))`; the frequencies where `Im(Z) = ±R` are
the half-power (−3 dB power) frequencies of the series branch, for
which `Δf = R/(2πL)` exactly, so `Q = f0/Δf` recovers the model Q.
Gates: |f0 − 5.0 GHz|/5.0 GHz ≤ 0.5% and |Q − 100|/100 ≤ 5%. The pinned
0.7.3 install extracts f0 exactly (rel error 0.0, on-grid) and
Q = 100.00000060922623 (rel error 6.09e-9, linear-interpolation error
only), so both gates sit orders of magnitude above the observed error
while still rejecting a wrong model, writer, or extraction. The S21
notch minimum (2-port cross-check) also sits exactly at 5.0 GHz
(|S21|min = 2/3, −3.52 dB), as does the two-port S11 peak
(|S11|max = 1/3, −9.54 dB).

Six NanoVNA-Saver facts found while building the case, documented here
so the next reader does not re-discover them:

1. **Importing any `NanoVNASaver.*` submodule pulls the Qt GUI.**
   `src/NanoVNASaver/__init__.py` is `from .NanoVNASaver import
   NanoVNASaver`, and that module imports `PySide6.QtWidgets` at top
   level. Repository code therefore never imports `NanoVNASaver` (a
   test asserts no such import line exists in the adapter module and
   that the name is absent from `sys.modules` after importing it).
2. **On this headless machine PySide6 cannot even be imported**
   (`ImportError: libEGL.so.1` — no system EGL libraries), so a plain
   `from NanoVNASaver.Touchstone import Touchstone` fails here even
   though `Touchstone.py` itself needs only stdlib + scipy + `.RFTools`.
   The driver loads the upstream `Touchstone` submodule through the
   package path without executing `__init__.py` (a synthetic package
   module whose `__path__` points at the installed package directory,
   located via `find_spec`); the same upstream module files run, only
   the GUI package init is skipped. The Touchstone-only import takes
   ~2.2 s (scipy import dominates).
3. **Upstream `Touchstone._loads` silently re-sorts non-ascending
   frequencies** (only a warning is logged; verified by probe: a
   descending file comes back sorted). The adapter does not inherit
   that leniency: the repository reader rejects non-monotonic
   frequencies, and the adapter path asserts the same rejection.
4. **The build needs Qt tools at build time.** The in-tree
   `setuptools_wrapper` backend runs `src/tools/ui_compile`, which
   shells out to `python -m src.tools.ui_compile` and then to
   `pyside6-uic`/`pyside6-rcc`. The first install attempt (isolated pip
   build) failed on both counts: no `python` on PATH and no PySide6 in
   the build env. The working install pre-installs the build deps into
   the venv, prepends the venv `bin` to PATH, and installs with
   `--no-build-isolation` from the pinned git tag.
5. **The writer dialect is fixed and exact.** `saves(nr_params)` writes
   exactly `# HZ S RI R 50` then `freq re im` rows (freq as integer Hz;
   2-port order S11, S21, S12, S22) — verified by probe against the
   installed 0.7.3. The dialect validator requires exactly those
   option-line tokens, in order, and identically zero S12/S22 in
   `.s2p`.
6. **The one-port and two-port S11 of a shunt element differ.**
   Codex review (PR #140, P2) caught the first version of this item
   pairing the one-port S11 (`(Z − Z0)/(Z + Z0)`, 0 at resonance) with
   the two-port S21 in the `.s2p`. For the inline shunt, port 2
   terminates in Z0, so the DUT sees Z0 in parallel and the two-port
   S11 is `−Y·Z0/(2 + Y·Z0)` — a peak of 1/3 at resonance, not a dip.
   The driver now writes the two models separately and the adapter
   extracts f0/Q only from the `.s1p` dip, cross-checking the `.s2p`
   by its S21 notch minimum and its S11 peak. A second P2 in the same
   review caught `verify()` trusting the stored `f0_comparison` flag:
   the f0 gate is now recomputed from the extracted `f0_hz`.

## Evidence

- Install: `docs/progress/evidence/2026-12-10-124417/nanovna-saver-install.json`
  (isolated venv `$HOME/.cache/textlayout-nanovna-saver`, 1.2 GB incl.
  pip cache; first-attempt build failure recorded).
- Run: `docs/progress/evidence/2026-12-10-124417/nanovna_saver_run.json`
  (driver runtime 2.86 s; return code 0) plus the retained
  `resonator.s1p` / `resonator.s2p` (401 points each, header
  `# HZ S RI R 50`), `nanovna_saver_smoke_input.json`,
  `run_nanovna_saver_sweep.py`, and solver stdout/stderr.
- Reference comparison:
  `docs/progress/evidence/2026-12-10-124417/nanovna-saver-reference-comparison.json`
  (stdlib-only re-read of the retained files, no adapter import:
  f0 = 5.0 GHz, Q = 100.00000060922623, R = 50.0 ohm,
  S21 notch f0 = 5.0 GHz, two-port S11 peak f0 = 5.0 GHz with
  |S11|max exactly 1/3, S12/S22 all zero).
- Platform run:
  `docs/progress/evidence/2026-12-10-124417/nanovna-saver-platform-run.json`
  (Linux, Ubuntu 24.04.5 LTS, x86_64, Python 3.12.3; macOS/Windows not
  run — remaining scope).
- Tests: `tests/textlayout_suite/test_nanovna_saver_adapter.py`
  (43 tests pass, 1 live test skipped without
  `TEXTLAYOUT_NANOVNA_SAVER_LIVE=1`; the live test passes against the
  real install). Tamper coverage: altered truth, Q = 50 resonator sweep,
  non-finite S11, non-monotonic frequencies, wrong column count,
  non-zero S12, MA-format file, fabricated pass with/without retained
  outputs, f0-out-of-tolerance pass, f0 flag trusted without extracted
  f0 (Codex P2), two-port S11 peak vs dip extraction, failing stub run.

## Remaining scope

- Hardware NanoVNA connection and live sweeps (pyserial device).
- Calibration (SOLT) application to measured sweeps.
- Filter analysis (LP/HP/BP/BS) from measured data.
- Touchstone 2.x files.
- Sweep-segment stitching for >101-point spans.
- GUI entry point (needs a display; out of scope in CI).
- macOS and Windows adapter execution.
