# #082 OpenSTA — source, licence, and probe review

**Pillar 9:** Interoperability, Standards & Tool Bridges.
**Status:** integrated for the bounded probe below; see
`docs/integrations/completed.json` entry `82` and the evidence pack
`docs/progress/evidence/2026-12-12-034500/`.

## Upstream review (checked 2026-12-12 via the GitHub API)

- Repository: https://github.com/The-OpenROAD-Project/OpenSTA
  (not archived, default branch `master`, head at check time
  `e58fa374ef29a4abe9ac9f4f297631fa100abf5b`, 2026-12-11).
- Licence: **GPL-3.0** (copyleft). OpenSTA is therefore only ever
  invoked as a **separate external process** with file exchange
  (liberty/Verilog/Tcl in, timing report out); it is never linked
  into, vendored by, or redistributed with this repository.
  Attribution is in `THIRD_PARTY_NOTICES.md` (generated from
  `external_tools/registry.toml`).
- Version: `3.2.0` (`project(STA VERSION 3.2.0)` in CMakeLists;
  `sta -version` prints `3.2.0`). The latest GitHub *release* is the
  old v2.2.0 (2020) with no binary assets.
- Note: #066 SiliconCompiler previously *drove* a source-built
  OpenSTA 3.2.0 (commit `d5af9d01…`) as one flow stage. That item
  covers SiliconCompiler; this item is the typed OpenSTA adapter
  with its own timing probe and its own isolated prefix. Discovery
  deliberately ignores other tools' cache prefixes.

## Install (on-demand, isolated, no apt)

No prebuilt release binary and no conda-forge/litex-hub `opensta`
package exist (checked 2026-12-12), so the manifest
`docs/integrations/plugins/082-opensta.json` source-builds the
pinned commit. Summary:

- micromamba 2.10.0-0 (sha256-verified against the release digest)
  creates `$HOME/.cache/textlayout-opensta` with conda-forge build
  tools: cmake 3.31.11, swig 4.5.1, bison 3.8.2, flex 2.6.4,
  eigen 5.0.1, zlib 1.3.2.
- CUDD (pinned commit `d47718fe…`, tarball 1,171,755 bytes, sha256
  `a2ca2f8f…c44`) and Tcl 8.6.16 (tag `core-8-6-16`, tarball
  8,104,802 bytes, sha256 `5fbdd07f…a5a`; conda-forge tcl is 9.x
  runtime-only without headers) are built into the same prefix from
  sha256-verified tarballs.
- OpenSTA source archive `archive/e58fa374….tar.gz` (95,749,451
  bytes, sha256 `d7164807…c2`, verified before extraction) is built
  with CMake (`-DBUILD_TESTS=OFF`, explicit Tcl library/header in
  the prefix) and installed into the prefix only. No apt, no sudo,
  no system paths modified. Prefix 371,327,257 bytes;
  `bin/sta` 10,459,272 bytes, sha256 `af7a3c4f…e45`. The loader
  resolves the system `libtcl8.6.so` at runtime on this VM (no
  rpath is set); recorded as-is in the install evidence.
- Honest install note: the first full manifest-script run built
  `sta` successfully but its `cmake --install` step errored
  (`ke: command not found`); the identical `cmake --install`
  command was then run manually to completion, and re-running the
  script exits cleanly via the already-installed check. A
  second-prefix repeat build (~25 min) was not run and is listed
  in `remaining_scope`.

## Probe and independent anchor

Adapter: `src/textlayout/solvers/opensta_adapter.py`
(`OpenStaAdapter`, satisfying `SolverAdapter`; absence returns
`SKIPPED_SOLVER_ABSENT`). Doctor probe:
`_spec(82, executables=("sta",), env_var="TEXTLAYOUT_OPENSTA")` —
`MISSING` before install, `FOUND` after.

Fixed case: liberty `BUF1` with **flat** NLDM tables
(cell_rise 0.10 ns, cell_fall 0.12 ns at every slew/load point, so
interpolation cannot change the delay), two buffers in series,
1.0 ns clock, zero input/output delay, `set_max_delay 1.0`.

Hand calculation: worst (fall) arrival `2 × 0.12 = 0.24 ns`;
slack `1.0 − 0.24 = 0.76 ns`. OpenSTA reports stage delays
0.1200 + 0.1200 ns, **arrival 0.2400 ns, slack 0.7600 ns (MET)**,
`sta::worst_slack` 0.75999997 ns — error 0 ns against the hand
calculation (gate 0.001 ns). Non-vacuity control:
`set_max_delay 0.20` reports **−0.0400 ns slack (VIOLATED)**,
exactly `0.20 − 0.24`; tampered-report tests also reject.

Evidence pack: `docs/progress/evidence/2026-12-12-034500/`
(`run_opensta_probe.py` regenerates it; `opensta-verify.py`
re-checks the retained pack without OpenSTA).

## Platform

Verified on Linux x86_64 only. macOS/Windows were **not** run and
are in `remaining_scope`, together with sequential timing,
SPEF/SDF, multi-corner/power, real PDK libraries, a second-prefix
repeat build, and a CI live-install job.
