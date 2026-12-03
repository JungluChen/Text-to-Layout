# scikit-rf acceptance work — checklist entry 021

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the upstream line/short S-parameter
probe only.** The supported operation is a run of the pinned
scikit-rf 2.3.0 Python on the probe script `skrf_probe.py`: a
matched quarter-wave line and a shorted eighth-wave line at 5 GHz
on a lossless 50-ohm TEM medium (gamma(f) = 1j\*2\*pi\*f/c), on a
1-10 GHz, 901-point grid, built with `skrf.media.DefinedGammaZ0`
plus `Media.line` / `Media.delay_short`. The adapter reads the
`skrf_solution.json` the script writes, cross-checks it against
the `skrf:` line the script prints and against an independent
stdlib re-read of the Touchstone files the script writes
(`line.s2p`, `dshort.s1p`), and compares the computed
S-parameters against the exact transmission-line values (matched
lambda/4 line: S11 = 0, S21 = -j; shorted lambda/8 line:
S11 = +j), recomputed from first principles. No calibration,
de-embedding, vector fitting, or full-toolkit claim is covered.

## Pinned source and scope

Upstream is `scikit-rf/scikit-rf` — the catalog `source_hint`
`scikit-rf/scikit-rf` is **correct** (verified 2026-12-03 via
GitHub API: the repository exists, is actively maintained, last
push 2026-12-02). scikit-rf is the open-source, BSD-licensed
Python package for RF/microwave engineering, covering network
(S-parameter) analysis, calibration, transmission-line media,
Touchstone I/O, circuit simulation, and vector fitting. The
supported distribution channel here is a pinned PyPI wheel
install into an isolated venv (see below for why the other
channels are not used).

- Canonical upstream: `https://github.com/scikit-rf/scikit-rf`
- Tag: `v2.3.0` (released 2026-12-01); the tag is lightweight, so
  it points directly at commit
  `2f5be6c417c571c25c98d7fb3490e36059af9cbe` (verified 2026-12-03
  via GitHub API). It is the newest release as of 2026-12-03.
- Version: `2.3.0` as pinned by the release tag and by the PyPI
  wheel `scikit_rf-2.3.0-py3-none-any.whl` (sha256
  `c94537ff37ed2e1070e632ef7520a7387645f2348b630845f6ff0647452ed4d7`,
  uploaded 2026-12-01T22:11:38Z, verified on download before
  install). `skrf.__version__` reports `2.3.0`; the resolved
  dependencies report numpy `2.5.5`, scipy `1.18.1`, pandas
  `3.1.2`. The sdist `scikit_rf-2.3.0.tar.gz` (sha256
  `3bae224a2eecfcae0bbc115dff1c99b569926d7ac6593aef96b6dd2ffcdbdcf5`)
  is recorded, not used.
- License: **BSD-3-Clause** (repository root `LICENSE.txt`
  carries the BSD 3-clause text; the PyPI classifier is
  `License :: OSI Approved :: BSD License`; the GitHub API
  reports `BSD-3-Clause`). Compatibility verdict for **this
  integration pattern only**: the repository ships no scikit-rf
  code and never imports it; the adapter invokes a
  user-installed isolated venv, and the manifest installs that
  environment from the pinned PyPI wheel for local use only,
  which the license permits. No scikit-rf source, object, or
  binary is vendored into this repository.
- Distribution channels checked (2026-12-03): PyPI carries the
  `2.3.0` wheel used here (requires Python `>=3.10`; the
  isolated venv uses the system Python `3.12.3`). conda-forge
  also ships scikit-rf, but a conda install is unnecessary for
  a pure-Python wheel and is not used. The repository's own
  `solvers` / `rf` / `all` extras already declare
  `scikit-rf>=1.0` as an optional extra; the pinned `2.3.0`
  satisfies that bound, and the manifest records the exact
  installed versions.

## Relation to the repository's existing scikit-rf surfaces

This item does not invent the scikit-rf integration. The
repository already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 21,
  `modules=("skrf",)`, kind `python`. No adapter, bridge, or
  solver surface for scikit-rf existed anywhere in the
  repository.
- `pyproject.toml`: optional extras `solvers`, `rf`, `all`, and
  `research` declare `scikit-rf>=1.0`; the mypy overrides list
  `skrf.*` as an optional untyped import.
- `src/textlayout/simulation/sparameters.py`: a stdlib
  Touchstone reader that prefers `skrf` when importable and
  otherwise falls back to a stdlib parser; the adapter does not
  use it for its re-read (the re-read is a fresh stdlib parse
  inside the adapter, so it stays independent of the solver).

What was missing, and what this item supplies: the
source/license review (this document), the corrected probe spec
(a module-only probe can never report `FOUND` for an isolated
venv install under a different interpreter, so the spec gains
the thin `skrf` launcher executable and
`env_var="TEXTLAYOUT_SCIKIT_RF"`, kind `python+executable`),
the typed `SolverAdapter`, the plugin manifest, an isolated
install actually built from the pinned PyPI wheel, a real
execution with a source-backed numeric comparison, and the
`completed.json` entry.

## Adapter

`src/textlayout/solvers/skrf_adapter.py::SkrfAdapter` satisfies
`textlayout.solvers.base.SolverAdapter` (lazy discovery; missing
scikit-rf returns `SKIPPED_SOLVER_ABSENT`, never a pass). It
discovers the scikit-rf-capable Python from
`TEXTLAYOUT_SCIKIT_RF` (a file named `python`/`python3` is used
as-is; a file named `skrf` resolves to the sibling `bin/python`
(POSIX) or `Scripts/python.exe` (Windows); a directory resolves
to its `bin/python` / `Scripts/python.exe`), then the `skrf`
launcher on PATH / `.tools` (via
`textlayout.simulation.runners.find_executable`), then the
isolated install at
`$HOME/.cache/textlayout-scikit-rf/venv/bin/python`. Identity is
checked by running that Python with `import skrf;
print(skrf.__version__)` (which must report `2.3.0`). Probe:
inventory id 21 (`textlayout doctor` reports `MISSING` before
install, `FOUND` after; verified by the equivalent
`importlib.util.find_spec` / cache-glob check in the install
record and by CI tests). The adapter never imports scikit-rf
itself: it runs the probe script as a subprocess of the
discovered Python and independently re-reads the solver-owned
`skrf_solution.json` (stdlib only) plus the Touchstone files
`line.s2p` and `dshort.s1p` (a fresh stdlib magnitude/angle
parse, not the repository's `sparameters` module).

Fixed smoke case (predeclared): a lossless 50-ohm TEM medium
defined directly by gamma(f) = 1j\*2\*pi\*f/c and Z0 = 50 ohm
(`DefinedGammaZ0`), on a 1-10 GHz, 901-point grid. The probe
builds a matched quarter-wave line (length c/(4\*5 GHz) =
0.0149896229 m) and a shorted eighth-wave line (length
c/(8\*5 GHz) = 0.00749481145 m) at 5 GHz (grid index 400), using
the `Media.line` / `Media.delay_short` calls demonstrated in
the upstream tutorial `doc/source/tutorials/Media.ipynb` at
`v2.3.0` (blob
`60cc36dcc58cd2ad1bac3105995f2cd658bc891d`). The script writes
`skrf_solution.json` (S-parameters, magnitudes, phases,
band-wide maxima, runtime), the Touchstone files `line.s2p`
and `dshort.s1p` (magnitude/angle, full float precision), and
prints one `skrf:` line with the same seven numbers; the
adapter parses all three and requires agreement (complex
values within `1e-12`, Touchstone magnitudes/phases within
`1e-9`).

First-principles reference: at f0 = 5 GHz the quarter-wave line
has beta\*l = (2\*pi\*f0/c)\*(c/(4\*f0)) = pi/2, so a matched
line has S11 = 0 and S21 = exp(-j\*beta\*l) = exp(-j\*pi/2) =
-j (magnitude 1, phase -90 deg). The shorted eighth-wave line
has beta\*l = pi/4, so S11 = -exp(-2j\*beta\*l) =
-exp(-j\*pi/2) = +j (magnitude 1, phase +90 deg). Gates:
|S11| within `1e-9` of 0, |S21| within `1e-9` of 1, S21 phase
within `1e-6` deg of -90, shorted-stub |S11| within `1e-9` of
1, shorted-stub S11 phase within `1e-6` deg of +90, and the
band-wide maxima within the same magnitude gates
(`GATE_MAX_S11_MAG = GATE_MAX_S21_MAG_ERROR =
GATE_MAX_SHORT_S11_MAG_ERROR = 1e-9`,
`GATE_MAX_S21_PHASE_ERROR_DEG =
GATE_MAX_SHORT_S11_PHASE_ERROR_DEG = 1e-6`). The gates sit well
above the observed floating-point error (order `1e-16`) while
still rejecting a wrong length, medium, or install.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-scikit-rf/{venv,tmp,work}`,
Ubuntu 24.04.5 LTS x86_64, system Python 3.12.3; full command list
in `docs/integrations/plugins/021-scikit-rf.json`, step record in
`docs/progress/evidence/2026-12-03-062041/skrf-install.json`):

- `python3 -m venv $HOME/.cache/textlayout-scikit-rf/venv`
  (exit 0; system Python 3.12.3, pip 24.0).
- `pip download scikit-rf==2.3.0 --no-deps` (exit 0; wheel
  `scikit_rf-2.3.0-py3-none-any.whl`, 724,246 bytes, sha256
  `c94537ff37ed2e1070e632ef7520a7387645f2348b630845f6ff0647452ed4d7`,
  verified before install).
- `pip install` the verified wheel (exit 0; resolved numpy
  `2.5.5`, scipy `1.18.1`, pandas `3.1.2`, typing-extensions
  `4.16.0`, python-dateutil `4.0.0`, tzdata `2026.6`; env 309M).
- Thin launcher `$HOME/.cache/textlayout-scikit-rf/venv/bin/skrf`
  added in the isolated prefix only (scikit-rf 2.3.0 ships no
  `skrf` CLI executable; its `data-grabber`/`multiline-trl`
  console scripts need the optional plot/visa extras and are
  GUI apps, so no `skrf` binary exists upstream; the launcher
  delegates to the pinned environment Python). `skrf --version`
  prints `2.3.0`.
- Installed Python sha256
  `e50d468e8b0adfb05733f5b87b3cff34829c4a8c1aea50c865aa8bdfe4bb150f`;
  launcher sha256
  `3b6f800fac59722c865ea5d9de3d6545742e14259c3c7b59163aa5340eb23fca`.

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-062041/`):

- `skrf_run.json`: `all_gates_pass: true`; return code 0;
  runtime 1.52 s (subprocess wall time; the solver's internal
  timer reads 0.34 s, the rest is interpreter and import time);
  matched lambda/4 line at 5 GHz: S11 magnitude `0.0` vs exact
  `0`; S21 magnitude `1.0` vs exact `1.0`, phase `-90.0` deg vs
  exact `-90.0` deg; shorted lambda/8 line at 5 GHz: S11
  magnitude `1.0` vs exact `1.0`, phase `90.00000000000001`
  deg vs exact `90.0` deg; band-wide maxima: max |S11| `0.0`,
  max |S21| magnitude error `2.220446049250313e-16`, max short
  |S11| magnitude error `3.3306690738754696e-16`.
- `skrf-reference-comparison.json`: independent stdlib-only
  re-read of the retained `skrf.stdout.txt`,
  `skrf_solution.json`, `line.s2p`, and `dshort.s1p`
  reproduces the run record's numbers exactly, re-derives the
  exact S-parameters from first principles (beta\*l = pi/2 and
  pi/4 from c and f0 alone), and confirms the gates pass.
- Repeat determinism: the line/short case was run 4 times at
  the pinned 2.3.0 install (the primary run plus 3 repeats);
  every run produced the identical parsed numbers.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (BSD-3-Clause; 2.3.0, tag `v2.3.0`, commit
  `2f5be6c4...`; the catalog `source_hint` was correct and is
  confirmed here — upstream is `scikit-rf/scikit-rf`),
  corrected probe spec (`skrf` launcher executable,
  `TEXTLAYOUT_SCIKIT_RF`), typed adapter with lazy discovery
  and absent-tool honesty, isolated install reproduced from
  the manifest (pinned PyPI wheel into
  `$HOME/.cache/textlayout-scikit-rf`), real line/short
  execution with the first-principles exact-value comparison
  passing, independent Touchstone re-read, Linux platform run
  with repeat runs. Source/license, execution, reference and
  platform records are retained in completed.json. Entry 021
  covers only the upstream line/short probe.
- Remaining scope: calibration (SOLT/TRL/multiline-RL and the
  calibration kit classes); de-embedding; vector fitting and
  rational approximation; Touchstone I/O beyond the line/short
  re-read (multiport, noise, mixed-mode); circuit simulation
  (`skrf.circuit`) and network cascading beyond the probe;
  media beyond `DefinedGammaZ0` (coaxial, microstrip, CPW,
  rectangular waveguide); the GUI applications
  (`data-grabber`, `multiline-trl`); macOS and Windows adapter
  execution.
