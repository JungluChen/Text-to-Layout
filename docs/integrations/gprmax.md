# gprMax acceptance work — checklist entry 016

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the official A-scan reflection probe
only.** The supported operation is a run of the pinned gprMax 4.0.2
Python (PyPI `gprMax`, CPython 3.12) on the official gprMax tutorial
case "A-scan from a metal cylinder"
(`examples/gpr/basic/cylinder_Ascan_2D.in`): a single trace from a
perfect-electric-conductor cylinder (radius 10 mm, centre 90 mm below
the surface) buried in a dielectric half-space of relative
permittivity 6, driven by a 1.5 GHz Ricker Hertzian dipole, with the
receiver 40 mm from the source on the surface. The direct-wave Ez
peak must fall in the documented 0.5–1.5 ns window, the reflected
wavelet peak in the documented 1.8–2.6 ns window with opposite
polarity, and the direct-to-reflected peak-time difference must agree
with the first-principles propagation-time difference within 10%.
No B-scan, antenna model, dispersive-media, subgrid, GPU/MPI, or
full-toolkit claim is covered.

## Pinned source and scope

Upstream is `gprmax/gprMax` — the catalog `source_hint`
`gprMax/gprMax` is **correct** (verified 2026-12-03 via GitHub API:
the repository exists, is actively maintained, last push
2026-11-26). gprMax is the open-source finite-difference
time-domain (FDTD) solver for electromagnetic wave propagation,
originally for ground-penetrating radar and now a general-purpose
time-domain computational-electromagnetics platform (antennas,
microwave modelling, scattering, bioelectromagnetics). It is a
Python package with performance-critical Cython/OpenMP parts; the
supported distribution channel is PyPI (`gprMax`), which ships
pre-built manylinux wheels.

- Canonical upstream: `https://github.com/gprmax/gprMax`
- Tag: `v.4.0.2` ("Caol Ila", released 2026-11-24); pinned commit
  `947f5da2247ce5e78d2fe218b92a2413f890e9c8` (verified 2026-12-03 via
  GitHub API). The PyPI wheel
  `gprmax-4.0.2-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl`
  hashes to
  `fada3daa2143181535030e406feefebbac3d3ca80dfd296aa1644b119dcd6587`
  (verified via the PyPI JSON API). This is the newest upstream
  release as of 2026-12-03 (the release list starts at v.4.0.2,
  2026-11-24), so no newer version is remaining scope yet.
- Version: `4.0.2` (reported by `import gprMax;
  print(gprMax.__version__)` and by the isolated launcher
  `gprmax --version`).
- License: **GNU General Public License, version 3 or (at the user's
  option) any later version** (`GPL-3.0-or-later`). The repository
  `LICENSE` file is the GPL v3 text; the README states gprMax "is
  currently released under the GNU General Public License v3 or
  higher"; PyPI records `License: GPLv3+`. Compatibility verdict for
  **this integration pattern only**: the repository ships no gprMax
  code and never links it; the adapter invokes a user-installed
  isolated venv Python, and the manifest installs that environment
  from PyPI for local use only, which the license permits.
  Distributing gprMax itself (or a derivative work built on it)
  would engage the GPL copyleft terms; that restriction is recorded
  here and in the manifest, and no gprMax source, object, or binary
  is vendored into this repository.
- System requirements as shipped (upstream install documentation):
  PyPI `gprMax`; the CPU backend used here needs no MPI runtime, no
  GPU, and no CUDA/OpenCL. The verification machine provides a
  Python 3.12 venv; no apt install was needed for this install.

## Relation to the repository's existing gprMax surfaces

This item does not invent the gprMax integration. The repository
already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 16,
  `modules=("gprMax",)`, `executables=("gprmax",)`, kind
  `python+executable`. No `env_var` was registered, and no adapter,
  bridge, or solver surface for gprMax existed anywhere in the
  repository.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually built from the pinned PyPI
wheel, a real execution with a source-backed numeric comparison,
and the `completed.json` entry. This item also registers
`env_var="TEXTLAYOUT_GPRMAX"` on probe spec 16 (it names the
gprMax-capable Python, or the `gprmax` launcher, used by the
adapter's discovery) and records that the PyPI wheel ships no
`gprmax` CLI executable — the isolated install adds a thin launcher
for it (see below).

## Adapter

`src/textlayout/solvers/gprmax_adapter.py::GprMaxAdapter` satisfies
`textlayout.solvers.base.SolverAdapter` (lazy discovery; missing
gprMax returns `SKIPPED_SOLVER_ABSENT`, never a pass). It discovers
the gprMax-capable Python from `TEXTLAYOUT_GPRMAX` (a file named
`python`/`python3` is used as-is; a file named `gprmax`/`gprMax`
resolves to the sibling `bin/python` of the same prefix; a directory
resolves to its `bin/python`), then the `gprmax` CLI on PATH / `.tools`
(same sibling rule, via `textlayout.simulation.runners.find_executable`),
then `$HOME/.cache/textlayout-gprmax/env/bin/python`. Version is read
from `import gprMax; print(gprMax.__version__)` (`4.0.2`). Probe:
inventory id 16 (`textlayout doctor` reports `MISSING` before
install, `FOUND` after; verified by the equivalent
`find_spec` / `shutil.which` / cache-glob check in the install
record and by CI tests). The adapter never imports gprMax itself:
it runs the discovered Python as `python -m gprMax` and reads the
solver-owned `.h5` output through a small extraction script run by
that same Python (which bundles h5py as a gprMax dependency), so the
repository environment needs no h5py.

Fixed smoke case (predeclared): the official gprMax tutorial input
`examples/gpr/basic/cylinder_Ascan_2D.in` at `v.4.0.2` (blob sha
`76f3cabb738538bc5f242d6f1d252c40209abaac`), with only the auxiliary
`#geometry_view` visualisation line omitted — the physics input is
otherwise verbatim: TM mode, domain 0.240 x 0.210 m, dx 2 mm, time
window 3 ns, half-space material `eps_r = 6`, Ricker waveform
1.5 GHz, Hertzian dipole source at (0.100, 0.170) m, receiver at
(0.140, 0.170) m, PEC cylinder centre (0.120, 0.080) m, radius
0.010 m. The adapter writes that input deterministically as
`cylinder_Ascan_2D.in`, runs the discovered Python on it, extracts
the receiver Ez trace from `cylinder_Ascan_2D.h5` (`/rxs/rx1/Ez`,
637 samples, `dt = 4.717308673499368e-12` s) into
`gprmax_trace.json`, and finds the direct and reflected peaks as the
largest `|Ez|` samples in the documented windows.

First-principles reference: in a lossless dielectric the phase
velocity is `v = c / sqrt(eps_r) = 122389758.47 m/s` for `eps_r = 6`.
The direct ground-wave travel time over the 0.040 m source-receiver
separation is `0.32682473189945005 ns`; the two-way travel time to
the cylinder centre over `2 * sqrt(0.02^2 + 0.09^2) = 0.184 m` is
`1.506587572744904 ns` — the tutorial text itself gives this as
`0.180 / (c / sqrt(6))`, about 1.5 ns. Both peaks carry the same
Ricker-wavelet delay, so the delay cancels in the peak-time
difference: the analytic difference is `1.179762840845454 ns`.
Gates: direct peak in [0.5, 1.5) ns, reflected peak in [1.8, 2.6)
ns, opposite polarity, reflected amplitude at least 10% of the
direct amplitude, relative peak-time-difference error <= 10%
(`GATE_MAX_REL_PEAK_TIME_DIFFERENCE_ERROR = 0.10`). The isolated
4.0.2 install on this machine gives a 5.63% error, so the gate sits
~1.8x above the observed error while still rejecting a wrong
geometry, permittivity, or source.

Two install notes found while building the case, documented here so
the next reader does not re-discover them:

1. **The PyPI wheel ships no `gprmax` CLI.** There is no
   `env/bin/gprmax` in the installed prefix (verified: no file
   named `gprmax`/`gprMax` under `env/bin`). The isolated install
   adds a thin `env/bin/gprmax` launcher (documented in the manifest
   and the install record): with `--version` it prints the gprMax
   version via the environment Python; otherwise it execs the
   environment Python as `python -m gprMax`. The launcher is what
   the inventory probe locates via the `$HOME/.cache/textlayout-*`
   glob (`*/bin/gprmax`), and what the adapter's CLI-based discovery
   resolves to the sibling `bin/python`.
2. **gprMax writes its banner and progress to stdout; stderr is
   empty on a successful run.** The retained `gprmax.stderr.txt`
   carries the `[textlayout] solver emitted no stderr output.`
   marker, as in the FastHenry evidence.

Two runtime notes:

3. **The trace record, not stdout, is the parsed evidence.** The
   solver prints progress and a model summary to stdout; the adapter
   parses `gprmax_trace.json` (extracted from the solver-owned
   `.h5` by the gprMax Python itself) and the independent re-read
   cross-checks it against the run record.
4. **gprMax corroborates the analytic velocity itself.** Its run log
   reports `[main_grid] continuum phase velocity 1.2239e+08 m/s` in
   the half-space — the analytic `c / sqrt(6)` — and a lossless
   numerical-dispersion estimate of -0.76% at the limiting frequency
   (4.32623 GHz), consistent with the 5.6% residual being dominated
   by the wavelet-delay mismatch between the direct ground wave
   (apparent delay 0.79 ns) and the PEC-reflected wavelet (apparent
   delay 0.72 ns), not by a geometry or permittivity error.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-gprmax/{env,work}`,
Ubuntu 24.04.5 LTS x86_64, system Python 3.12.3; full command list
in `docs/integrations/plugins/016-gprmax.json`, step record in
`docs/progress/evidence/2026-12-03-015256/gprmax-install.json`):

- `python3 -m venv $HOME/.cache/textlayout-gprmax/env`; env pip
  upgraded 24.0 → 26.3.
- `env/bin/pip install 'gprMax==4.0.2'` (exit 0; environment 510M).
  Pinned packages include NumPy 2.5.5, SciPy 1.18.1, h5py 3.16.0,
  matplotlib 3.11.2, Cython 3.3.2.
- Installed Python `env/bin/python` (Python 3.12.3, sha256
  `e50d468e8b0adfb05733f5b87b3cff34829c4a8c1aea50c865aa8bdfe4bb150f`).
- Launcher `env/bin/gprmax` (sha256
  `da982b0e87318a6c1e6032530483ec01307b10a2f654313d020de0850a14f664`).
- `gprmax --version` prints `4.0.2` (exit 0); `python -c "import
  gprMax; print(gprMax.__version__)"` prints `4.0.2`.

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-015256/`):

- `gprmax_run.json`: `all_gates_pass: true`; direct peak
  `Ez = -1209.7994384765625` at `1.113284846945851 ns` (docs window
  0.5–1.5 ns); reflected peak `Ez = +497.277099609375` at
  `2.226569693891702 ns` (docs window 1.8–2.6 ns); opposite polarity;
  reflected/direct amplitude ratio `0.4110409409972699`; observed
  peak-time difference `1.113284846945851 ns` vs analytic
  `1.179762840845454 ns`, relative error `0.056348608040547206`
  (5.63%); return code 0; runtime 7.39 s; 637 samples.
- Repeat determinism: the A-scan case was run 4 times at the pinned
  4.0.2 install (initial probe, two evidence builds, one repeat
  run); every run produced the bit-identical Ez trace (sha256
  `b26d08e99d5d42045986d938b5296b2657d3b3b4bc1742dd228df1cf73c4d077`)
  and the bit-identical `.h5` output (sha256
  `9cef1bb74ec7dd2a70ec8fa80573e03c6ce5748d4a3fd6020e1212c0c987249f`).
- `gprmax-reference-comparison.json`: independent stdlib-only
  re-read of the retained `gprmax_trace.json` reproduces the
  run-record peaks and relative error exactly, re-derives the
  analytic difference from first principles, and confirms both peaks
  sit in the windows the tutorial documentation states.
- Trace anatomy (from the retained trace, for the next reader): the
  earlier local extrema are the air direct wave (+400.94 at
  0.8491 ns: 0.1334 ns air travel + ~0.72 ns wavelet delay) and the
  direct-wave trailing Ricker lobe (+916.76 at 1.3680 ns); the
  reflected wavelet's leading and trailing lobes are -187.82 at
  1.9718 ns and -358.21 at 2.4624 ns around the +497.28 peak.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (GPL-3.0-or-later, distribution restriction recorded and scoped to
  external-environment invocation; 4.0.2, commit `947f5da2...`,
  PyPI wheel hash verified; the catalog `source_hint` was correct
  and is confirmed here — upstream is `gprmax/gprMax`; the
  wheel-ships-no-CLI fact is recorded), typed adapter with lazy
  discovery and absent-tool honesty, isolated install reproduced
  from the manifest (including the `gprmax` launcher, since the PyPI
  wheel ships no CLI), real A-scan execution with the documented
  windows and the analytic peak-time-difference gate passing,
  independent re-read, Linux platform run with bit-identical
  repeats. Source/license, execution, reference and platform
  records are retained in completed.json. Entry 016 covers only the
  official A-scan reflection probe.
- Remaining scope: B-scan traces; antenna models (wire dipole,
  GSSI/MALA-like); dispersive and heterogeneous materials; subgrids;
  GPU (CUDA/OpenCL/Metal) and MPI execution; 3D models; eigenmode
  ports and S-parameters; macOS and Windows adapter execution.
