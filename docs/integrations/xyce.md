# Xyce acceptance work — checklist entry 052

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the series-RC low-pass probe only.**
The supported operation is a run of the pinned Xyce 7.10.0 Linux
build (built from the pinned release-tag source) on one
fixed circuit: a series RC low-pass (`R = 1 kOhm`, `C = 10 nF`,
`RC = 10 us`, `fc = 1/(2*pi*R*C) = 15915.494309189533 Hz`) driven
by a 1 V AC source, swept `.ac dec 10 100 1e6` (41 points), plus
the same circuit's unit-step response (`.tran 0.1u 50u 0 0.1u`,
1 ps pulse edges) sampled on the solver grid. The probe is **two
netlists of the one circuit, run in sequence**: Xyce 7.10.0
cannot run the AC sweep and the transient in a single netlist --
`CircuitBlock::handleAnalysis`
(`src/IOInterfacePKG/N_IO_CircuitBlock.C`) takes the FIRST
analysis in the file as the single primary analysis and rejects
every `.PRINT` whose type does not match it, so one netlist with
`.ac` + `.print ac` and `.tran` + `.print tran` aborts with
"Analysis type AC and print type TRAN are inconsistent"
(verified against the pinned 7.10.0 build, both orderings).
The AC transfer function is compared against the exact
`H(f) = 1/(1 + j*f/fc)` (`|H(f)| = 1/sqrt(1+(f/fc)^2)`,
`phase(f) = -atan(f/fc)`; at the grid point nearest `fc` the exact
magnitude is `0.7085869683561582` at the true grid frequency
`15848.93192461115 Hz`, and `0.7085869689040202` at the printed
`15848.9319 Hz` -- the `.prn` file prints 8 digits, so the
adapter compares against the exact value at the printed
frequency) and the step response against the exact
`Vout(t) = 1 - exp(-t/(R*C))` at 10/20/30/40/50 us (read by
linear interpolation between the bracketing solver samples).
No JJ transient, no DC sweep, no noise, no distortion,
no sensitivity, no Monte Carlo, no Verilog-A/ADMS device, no
harmonic balance, no MPI-parallel run, no XDM netlist translation,
no shared-library embedding, no GUI, and no full-toolkit claim is
covered.

## Pinned source and scope

Upstream is Xyce, the open-source parallel SPICE-compatible
circuit simulator from Sandia National Laboratories — the catalog
`source_hint` (`sandia-labs/xyce`) is **wrong on the owner**:
the real repository is `Xyce/Xyce` on GitHub
(`Sandia-Labs/Xyce` returns 404); the canonical home is
`https://xyce.sandia.gov`. Pillar 6 (Analog / Mixed-Signal
SPICE). Xyce is therefore an independent upstream project in its
own right — not ngspice (#051, a Berkeley SPICE3f5 descendant),
not WRspice (#043, a different SPICE3 descendant with its own JJ
device model), and not JoSIM (#041) or PSCAN2 (#042) (JJ
transient engines): Xyce was written from scratch in C++ as a
parallel simulator (MPI) and is not a SPICE derivative. This
adapter drives Xyce's own AC and transient engine — the isolated
binary runs the two probe netlists in batch mode
(`Xyce <netlist>`), and the adapter parses the two `.prn` output
files it writes back with stdlib only. The exact numbers are the
point: AC worst |H| relative error 3.4891340303485084e-09 (at
125892.541 Hz), worst phase error 1.4800561887184926e-09 rad (at
19952.6231 Hz), nearest-fc magnitude 0.7085869686255901 vs exact
0.7085869689040202 (relative error 3.9293702679691176e-10); the
step-response worst relative error 1.7856251270730438e-06 (at
10 us), values 0.6321194300982045 / 0.8646654289964919 /
0.95021360845245 / 0.981684762532346 / 0.993262333 at
10/20/30/40/50 us. All gates pass (AC 1e-6 relative / 1e-6 rad,
transient 1e-3 relative). The repeat run (same binary, second
directory) reproduces both `.prn` files byte-for-byte. The AC
errors (~3e-9) sit at the `.prn` format's 8-digit print precision,
far above ngspice's ~5e-16 (ngspice raw files carry more digits)
but far below the 1e-6 gate; the transient error matches
ngspice's 1.78e-06 (both dominated by the 1 ps pulse-edge lag
and the interpolation).

- Canonical upstream: `https://github.com/Xyce/Xyce`
  (repository) and `https://xyce.sandia.gov` (home page,
  downloads, documentation). Source tarball:
  `https://xyce.sandia.gov/download/1812/?tmstv=1754595844`
  (`Xyce-7.10.0.tar.gz`).
- Version: **Xyce 7.10.0**, released 2025-07-21 (GitHub release
  `Release-7.10.0`, tag commit
  `f18ab3816fcab005f510d429898f1067d0420d36`). The codeload
  tarball of that tag is 26,494,374 bytes, sha256
  `b5a883196f0a2b3972fd13c541fecf04735bfabc7d124d7c7e17de707204f4e2`.
  There is **no pin-vs-latest gap**: 7.10.0 is the upstream
  latest release (GitHub releases list, 2025-07-21; master has
  moved on toward 7.11/8.0 but no newer release is tagged).
  The Sandia download endpoint was tried first and is
  **unreliable from this VM**: three `curl` attempts each
  downloaded ~21.2 MB and then closed the transfer early
  (`curl: (18) transfer closed with outstanding read data
  remaining`; `gzip -t` fails with `unexpected end of file`),
  so the release tarball from Sandia could not be verified;
  the GitHub codeload tarball of the identical release tag is
  the verified pin, and its sha256 above is recorded in the
  manifest. No prebuilt Linux binary exists in the GitHub
  release (only `Release_Notes_7.10.pdf`); the Sandia site
  lists binary installers for Windows, macOS and Red Hat
  Linux for the latest release but exposes no direct Linux
  binary link on the downloads page, so the install form
  chosen is **build from pinned source**, recorded here as
  the reason. There is no `apt`/`conda-forge` Xyce package
  (conda-forge lookup: `"xyce" could not be found`; the PyPI
  `xyce` 7.4.0 package is a 2.3 kB placeholder pointing at
  Xyce-PyMi, not a simulator).
- License: **GPL-3.0-or-later**. The repository's `COPYING`
  is the GNU General Public License version 3 text; the
  GitHub repository license field reports `GPL-3.0`; the
  Sandia downloads page states "Xyce is released under the
  GNU Public License, Version 3"; the source-code page states
  "This program is free software: you can redistribute it
  and/or modify it under the terms of the GNU General Public
  License as published by the Free Software Foundation,
  either version 3 of the License, or (at your option) any
  later version"; the same GPL-3.0-or-later header is in
  `src/UtilityPKG/N_UTL_Version.C`. The Trilinos solver
  library it is built against is BSD-3-Clause, and the
  SuiteSparse AMD component is BSD-3-Clause; both are
  recorded in the manifest. The adapter keeps Xyce external:
  it never links Xyce code, never vendors it, and only
  invokes the user-installed binary as a subprocess with a
  netlist file, so the GPL copyleft reaches the Xyce program
  itself and does not reach the MIT-licensed Text-to-Layout
  core. `docs/simulators/licenses.md` gained an Xyce row
  (GPL-3.0-or-later; build from pinned source into an
  isolated prefix automatically).
- Build procedure (upstream `INSTALL.md` at the 7.10.0 tag,
  adapted to an isolated prefix, verbatim in the manifest):
  build SuiteSparse 7.10.1 AMD only (`suitesparse_config`
  + `amd`, static) into `$PREFIX/deps`; build Trilinos 14.4
  serial from the Xyce tree's `cmake/trilinos/trilinos-base.cmake`
  into `$PREFIX/deps/trilinos`; build Xyce 7.10.0 serial
  (`-D Trilinos_ROOT=$PREFIX/deps/trilinos`) into `$PREFIX`.
  Trilinos 14.4 is the minimum Xyce 7.10 accepts
  ("Versions after 14.4 have not been rigorously tested with
  Xyce" at the 7.10 tag); the 14.4 branch is frozen at commit
  `975307431d60d0859ebaa27c9169cbb1d4287513` (2023-08-01),
  branch zip 231,528,416 bytes, sha256
  `ab3d0d1cc73be4bc3c92c6a991b66ada89fcd6a59663c47c079592b497c3d1f3`.
  SuiteSparse 7.10.1 tag `v7.10.1`, commit
  `31572b33461e17eb3836c8cda9b1e5920ab1dfa0`, tarball
  87,776,029 bytes, sha256
  `9e2974e22dba26a3cffe269731339ae8e01365cfe921b06be6359902bd05862c`
  (Ubuntu 24.04 ships SuiteSparse 7.6.1, below Xyce's 7.8.3
  minimum, so it is built from source; only AMD is needed).
  Serial only: no MPI (parallel Xyce is remaining scope);
  no FFTW, so Harmonic Balance is disabled (remaining
  scope); plugin support defaults OFF, so no ADMS build is
  needed. **No Xyce, Trilinos or SuiteSparse source was patched.**
  One build-procedure fix was needed, and it follows upstream's
  own prescribed method instead of a patch: the stock SuiteSparse
  build produces a separate `libsuitesparseconfig.a` that
  `libamd.a` depends on (`SuiteSparse_malloc`/`SuiteSparse_free`),
  but Trilinos records only `libamd.a` in its AMD TPL config, so
  the static Xyce link failed with 36 undefined references
  (a known upstream issue -- Xyce 7.10.0 `cmake/tps.cmake` says
  "when building static libraries you have to explicitly set this
  dependency", with the suggested fix commented out). The script
  therefore rebuilds AMD with Xyce's own
  `cmake/trilinos/AMD/CMakeLists.txt`, which compiles
  `SuiteSparse_config.c` INTO `libamd.a`, so the archive is
  self-contained (verified: every undefined `SuiteSparse_*`
  symbol in the archive is also defined in it). The install
  prefix is `$HOME/.cache/textlayout-xyce`. Installed binary
  `bin/Xyce`: 75,520,216 bytes, sha256
  `07b9af33be00dd36d53876781e3e99c3b837bf4dda634bde4f98344b298cd45b`;
  it links only system libraries (`ldd` shows liblapack, libblas,
  libstdc++, libm, libgcc_s, libc, libgfortran, libopenblas from
  `/lib/x86_64-linux-gnu`) and no `$PREFIX/deps` library.
  Repeat install into `$HOME/.cache/textlayout-xyce-repeat`
  (second full build from the same pins, finished 2026-12-03
  21:12 UTC): binary 75,524,312 bytes, sha256
  `2dda6f1b14e5a18929db3c9e7964a1be3f9ec5441f91c3699da58b783c926207`
  (4,096 bytes larger than the primary build -- same size class,
  different Build ID, as in #051); a run with the repeat-prefix
  binary reproduces both `.prn` files byte-for-byte and all
  comparison numbers exactly. The build itself survived two
  runtime restarts of this VM (2026-12-03 ~15:50 and ~17:55 UTC):
  each restart killed the build (at Trilinos 48% and 99%) and
  wiped the apt-installed toolchain (gfortran, bison, flex,
  libblas-dev, liblapack-dev), which the cell's os-intent replay
  restored; the install script installs any missing host
  prerequisites itself (step 0) and resumes cleanly from the
  partial build directories, so no work was lost. (A third
  restart, ~19:38 UTC, killed the repeat-prefix build at
  Trilinos 67%; it resumed the same way.)
- Probe spec: the existing spec
  `executables=("Xyce", "xyce")` is **wrong** and is corrected
  by this item to `("Xyce", "Xyce.exe")`: the installed binary
  is `bin/Xyce` (CMake target `add_executable(Xyce Xyce.C)`);
  upstream ships no lowercase `xyce` binary on any platform,
  while the Windows installer ships `Xyce.exe` (mirroring the
  ngspice spec `("ngspice", "ngspice.exe")`). The doctor probe
  is `MISSING` before the install and `FOUND` after it.
- Version probe: Xyce has no `--version` flag (verified by
  searching the 7.10.0 source: no `-h`/`--help`/`-version`
  handling in `src/Xyce.C` or `src/CircuitPKG/N_CIR_Xyce.C`).
  The version is read from the banner every run prints:
  `***** This is version Xyce Release 7.10.0-opensource`
  (`src/UtilityPKG/N_UTL_Version.C`,
  `Version::getFullVersionString`; `-opensource` is the
  open-source build variant). The adapter probes it by
  running the binary on a trivial DC netlist and matching
  `Release 7.10.0` in the banner.

## Output format (as produced by the pinned build)

Xyce writes one `.prn` file per `.PRINT` statement, named after
the netlist file: `.PRINT AC` writes `<netlist>.FD.prn`
(frequency domain) and a plain `.PRINT TRAN` writes
`<netlist>.prn` -- `.TD.prn` is only the default extension for
`AC_IC` prints (`src/IOInterfacePKG/N_IO_OutputMgr.C`:
`freq_print_parameters` default extension `.FD.prn`;
`ac_ic_print_parameters` default extension `.TD.prn`). Observed
in the real run (and the adapter parser is written against these
observed files, not assumed):

- `XyceProbe-ac.cir.FD.prn` (2,547 bytes): header
  `Index FREQ Re(V(OUT)) Im(V(OUT))`, 41 data rows
  (`index freq re im`, 8-digit `%.8e` values), footer
  `End of Xyce(TM) Simulation`. The complex value is expanded
  into `Re(...)` / `Im(...)` columns, not two `V(OUT)` columns.
- `XyceProbe-tran.cir.prn` (22,287 bytes): header
  `Index TIME V(OUT)`, 529 data rows (`index time v(out)`),
  footer `End of Xyce(TM) Simulation`. The transient grid is
  adaptive, not the uniform 0.1 us grid: 528 successful steps
  over 0-50 us (dense near the 1 ps pulse edge, ~0.1 us spacing
  near the target times), so the target values are read by
  linear interpolation between bracketing samples.

## Cross-checks

- ngspice #051 (same series-RC circuit, same exact truth):
  AC worst |H| relative error 5.235987824221713e-16,
  transient worst relative error 1.7845418765477088e-06.
  Xyce's numbers are its own run, compared here as a
  cross-check, not as a source: AC worst |H| relative error
  3.4891340303485084e-09, transient worst relative error
  1.7856251270730438e-06. The AC gap is the `.prn` format's
  8-digit print precision (ngspice raw files carry more digits);
  the transient errors agree to 3 significant figures.
- No JJ transient: Xyce has no native Josephson-junction
  device model (the JJ RSJ transient is already covered by
  JoSIM #041, PSCAN2 #042 and WRspice #043); this item covers
  the general-purpose parallel SPICE engine itself, in its
  serial build.
