# FasterCap acceptance work — checklist entry 013

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the isolated-sphere capacitance probe
only.** The supported operation is a run of the pinned FasterCap 6.0.7
headless binary on a deterministically generated unit-sphere mesh
(R = 1 m, air, 1280 triangular panels from a depth-3 subdivided
icosahedron), with the single diagonal capacitance parsed from the last
capacitance matrix on stdout and compared against the exact analytic
isolated-sphere value `C = 4 * pi * eps_0 * R`. No IDC extraction,
dielectric-interface extraction, mutual-capacitance extraction, or
full-toolkit claim is covered.

## Pinned source and scope

Upstream is `ediloren/FasterCap` — the catalog `source_hint`
`FastFieldSolvers/FasterCap` is **not** a GitHub repository (verified
2026-12-03 via GitHub API: `FastFieldSolvers/FasterCap` returns 404).
The sources are hosted under the author's personal account
`ediloren`, as linked from the official download page
(`https://www.fastfieldsolvers.com/dwnld02.htm`, "FasterCap Source
Code"). FasterCap is a three- and two-dimensional capacitance
extraction program (multipole-accelerated boundary-element solver) by
FastFieldSolvers S.R.L. It is a compiled C++ solver, not a Python
package: there is no PyPI distribution, and it is installed from source
with CMake (headless Linux build) or from the vendor's binary
distribution.

- Canonical upstream: `https://github.com/ediloren/FasterCap`
- Default branch: `master`; pinned commit
  `b42179a8fdd25ab42fe45527282b4a738d7e7f87` (verified 2026-12-03 via
  GitHub API; the commit-archive tarball
  `https://codeload.github.com/ediloren/FasterCap/tar.gz/b42179a8fdd25ab42fe45527282b4a738d7e7f87`
  hashes to
  `fe64f2cff785194274861ec4a0bd8e67c4decd3cd7cef672c56ebb7cb3169ae4`).
  No tags exist; the version comes from `History.txt` and
  `FasterCapGlobal.h` (`FCG_HEADER_VERSION`, "FasterCap version 6.0.7").
- Version: `6.0.7` (2019-07-29, last upstream push 2019-10-25). The
  project is in maintenance state: no upstream commit since 2019. The
  6.0.7 binary distribution for Linux (CentOS 6.5 / Kubuntu 16.04) was
  not used — it predates the current toolchain by seven years — the
  source build below is the reproducible path.
- License: LGPL 2.1 (`LICENCE.txt`; GitHub reports `LGPL-2.1`).
  LGPL-2.1 is compatible. The solver is invoked as an external binary,
  never linked into the repository, so no LGPL source-disclosure
  obligation attaches to the repository itself.
- Required companion libraries (same author, same license, same
  layout — both directories must sit next to the FasterCap tree, as the
  CMakeLists requires):
  - `ediloren/Geometry`, master commit
    `de03ffebfd5013b96102bd60f71c8fe8b73870e2`, LGPL-2.1, archive sha256
    `b6c595dad7cb6b21f0414554d312569b85bbb39750fa542fe41ee2fa277272da`.
  - `ediloren/LinAlgebra`, master commit
    `627132d70bfd7eadd727f930286938a5a01d9914`, LGPL-2.1, archive sha256
    `4065e6dca5f3b948d9e9fbf9890450db37c6ed733e1156b4dba9bf72b4281bd6`.
- System requirements as shipped (upstream README, "Linux 64 bits
  headless"): CMake 3.5.1+, GCC 4.8.1+, wxWidgets (wxGTK) 3.0.2+.
  The headless build still links the wxWidgets **base** library.
  The verification machine provides CMake 3.28.3, g++ 13.3.0, and the
  already-present zlib1g-dev / libexpat1-dev / libpcre2-dev headers;
  no apt install was needed for this build.

## Relation to the repository's existing FasterCap surfaces

This item does not invent the FasterCap integration. The repository
already contains, prior to this item:

- `src/textlayout/simulation/fastercap.py`: IDC preparation
  (`prepare_idc_fastercap`, FastCap-compatible Q-panel list files with
  an effective-medium model) and guarded execution (`run_fastercap`,
  `-b -a0.01`, capacitance-matrix parsing with Maxwell-sign validation,
  version capture via `-bv`). That surface has never executed against a
  real FasterCap binary in this repository's evidence: its tests use a
  fake solver.
- `src/textlayout/doctor.py`: the `FasterCap/FastCap` doctor check
  (section "Extraction", capabilities "IDC electrostatics" and
  "capacitance matrix"), driven by the same `_find_solver` /
  `_capture_solver_version` helpers.
- `src/textlayout/integrations/inventory.py`: probe spec id 13,
  `executables=("FasterCap", "fastercap", "FastCap")`,
  `env_var="TEXTLAYOUT_FASTERCAP"`, kind `executable`.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin manifest,
an isolated install actually built from the pinned sources, a real
execution with a source-backed numeric comparison, and the
`completed.json` entry. The IDC surface is pre-existing and keeps its
own evidence; it was not re-executed here.

## Adapter

`src/textlayout/solvers/fastercap_adapter.py::FasterCapAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy binary
discovery; missing binary returns `SKIPPED_SOLVER_ABSENT`, never a
pass). It reuses `textlayout.simulation.fastercap._find_solver` and
`_capture_solver_version` for discovery and version capture, and adds
a `$HOME/.cache/textlayout-fastercap/install/bin` fallback mirroring
the Palace adapter's cache lookup. Probe: inventory id 13
(`textlayout doctor` reports `MISSING` before install, `FOUND` after;
verified by the equivalent `shutil.which` / `TEXTLAYOUT_FASTERCAP`
check in the install record and by CI tests).

Fixed smoke case (predeclared): an isolated conducting sphere, radius
1 m, in air (relative permittivity 1.0). The adapter generates the mesh
deterministically — a depth-3 subdivided icosahedron, 1280 triangular
panels, every vertex exactly on the unit sphere, watertight (1920 edges,
each shared by exactly two triangles) — and writes the
two input files the FasterCap 3D input-file documentation specifies
(`sphere.lst`: `C sphere.txt 1.0 0 0 0`; `sphere.txt`: `T sphere ...`
lines). The adapter runs `FasterCap -b -a0.01 sphere.lst` and parses
the **last** capacitance matrix on stdout (automatic refinement prints
one matrix per pass; only the last is converged, and early passes can
be numerically invalid — the parser also rejects any matrix violating
the Maxwell sign convention).

First-principles reference: the capacitance of an isolated conducting
sphere is exactly `C = 4 * pi * eps_0 * R` with
`eps_0 = 8.8541878128e-12` F/m (CODATA-2018), i.e.
`1.1126500554478704e-10` F = `111.26500554478704` pF for R = 1 m.
Gate: relative error <= 1% (`GATE_MAX_REL_CAP_ERROR = 0.01`). The
isolated 6.0.7 build converges to a relative error of 2.8e-3, so the
gate sits ~3.6x above the observed error while still rejecting a wrong
mesh, input file, or binary.

Two build notes found while building the case, documented here so the
next reader does not re-discover them:

1. **No true version flag in the headless build.** In the headless
   build, `main()` calls the console entry with `bOption = '\0'`, so
   `-bv` (and `-b?`) never take the version-only path: `-bv` is
   consumed as the `-b` console option and the run aborts on the
   missing input file (exit 74). The run prologue still prints
   `Running FasterCap version 6.0.7` as stdout line 1, which is what
   the repo's `_capture_solver_version` reads (it ignores the exit
   code) and what the adapter's version regex parses. The version
   probe therefore works, but only via that banner.
2. **wxWidgets version/static mismatch.** The pinned CMakeLists
   passes `--version=3.0 --static=no` to `wx-config`, which fails
   when only wx 3.2 is installed ("No config found to match") and
   when only a static wx build exists. The isolated tree carries a
   one-line build adaptation (`--version=3.2 --static=yes`); solver
   sources are untouched. Ubuntu 24.04 ships no separate
   `libwxbase-dev` package (base dev rides in `libwxgtk3.2-dev` with
   the whole GTK tree), so wxWidgets 3.2.4 was built base-only and
   static from the official release tarball into the isolated prefix
   instead. FasterCap's CMakeLists also defines **no install rule**,
   so the built binary is copied into the install prefix by hand.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-fastercap/{src,build,install,wx,wx-build}`,
Ubuntu 24.04.5 LTS x86_64, Python 3.12.3; full command list in
`docs/integrations/plugins/013-fastercap.json`, step record in
`docs/progress/evidence/2026-12-03-000237/fastercap-install.json`):

- Pinned source archives (sha256 verified, see the manifest):
  FasterCap 6.0.7, Geometry, LinAlgebra, plus wxWidgets 3.2.4
  (sha256 `0640e1ab716db5af2ecb7389dbef6138d7679261fbff730d23845ba838ca133e`).
- wxWidgets 3.2.4 base-only static build (`configure --disable-gui
  --disable-shared --prefix=.../wx`, `make -j4`, `make install`).
- FasterCap CMake headless build, Release, `-j4`, ~72 s. Installed
  binary `install/bin/FasterCap` (sha256
  `fc85a4fd94b1b31192f7541c4138eb9d9693153ed45a11b0041806b50f5c3b50`,
  identical to `build/FasterCap` — it is a plain copy).
- `FasterCap -bv` stdout line 1: `Running FasterCap version 6.0.7`
  (exit 74, see note 1 above).
- Solver stderr on a successful run contains only the known-harmless
  wxWidgets asserts the upstream README warns about for headless runs
  (`platinfo.cpp` `InitForCurrentPlatform`, `stdpbase.cpp` `Get()`
  "create wxApp before calling this"). Return code is 0 and the
  results are unaffected.

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-000237/`):

- `fastercap_run.json`: `all_gates_pass: true`; capacitance
  `1.10954e-10` F = `110.954` pF (analytic `1.1126500554478704e-10` F,
  relative error `0.002795178441453986`); return code 0; runtime
  2.92 s (second run 3.18 s; a third repeat run 3.06–3.10 s).
- Iteration history (retained `fastercap.stdout.txt`): three
  refinement passes — #0: 1280 panels, 9.17897e-11 F; #1: 1780 panels,
  1.1092e-10 F (Frobenius 0.172472); #2: 4880 panels, 1.10954e-10 F
  (Frobenius 0.000300386 < 0.01, stop).
- The 0.28% shortfall is the known faceting bias, not a solver error:
  the input mesh is a flat-faceted polyhedron inscribed in the unit
  sphere, and auto-refinement subdivides flat panels without snapping
  to the sphere, so the converged value is the polyhedron's
  capacitance. A preliminary depth-2 run gave 1.09965e-10 F (1.17%
  low); depth 3 gives 1.10954e-10 F (0.28% low) — converging toward
  the analytic value from below as the polyhedron approaches the
  sphere, as expected. The 1% gate bounds this bias with ~3.6x margin.
- Repeat determinism: three runs total, capacitance identical
  (1.10954e-10 F) in all three; stdout differs between repeats only
  in wall-clock timing lines and the "Number of potential estimates"
  counter.
- `fastercap-reference-comparison.json`: independent stdlib-only
  re-read of the retained stdout reproduces the run-record
  capacitance exactly, and recomputes the analytic value and the
  relative error from first principles.
- Second, independent source-anchored check: the documented
  two-cubes example from the FasterCap user guide (two 1 m cubes,
  2 m apart, air), run with the same binary (`-b -a0.01`, 1.07 s).
  Iteration #0 and #1 agree with the guide's printed values to the
  printed precision (guide: 6.49181e-011, 8.02789e-011, Frobenius
  0.199681); the converged iteration #4 matrix
  (8.26755e-11, -2.7381e-11; -2.738e-11, 8.26794e-11) agrees with the
  guide's 5.0.2 values (8.26757e-011, -2.73819e-011; -2.73807e-011,
  8.26804e-011) to <= 3.3e-5 relative on every element. The 6.0.7
  build reproduces the documented example iteration by iteration.
  Inputs and stdout retained as `cubes.lst`, `cube.txt`,
  `cubes.stdout.txt` in the same evidence directory.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (LGPL-2.1, 6.0.7, commit `b42179a8...`, source-archive hashes
  verified; the catalog `source_hint` was wrong and is corrected
  here — upstream is `ediloren/FasterCap`, not
  `FastFieldSolvers/FasterCap`), typed adapter with lazy binary
  discovery and absent-tool honesty, isolated install reproduced from
  the manifest (including the wxWidgets base-only build and the
  one-line CMake adaptation), real isolated-sphere execution with the
  gate passing, first-principles analytic comparison plus the
  documented two-cubes cross-check, independent re-read, Linux
  platform run with identical-capacitance repeats. Source/license,
  execution, reference and platform records are retained in
  completed.json. Entry 013 covers only the isolated-sphere
  capacitance probe.
- Remaining scope: IDC effective-medium extraction under the new
  adapter (the `textlayout.simulation.fastercap` surface is
  pre-existing and keeps its own evidence; it was not re-executed
  here); dielectric-interface (D-statement) extraction; two-conductor
  mutual-capacitance extraction under the new adapter;
  measured-device comparison; macOS and Windows adapter execution.
