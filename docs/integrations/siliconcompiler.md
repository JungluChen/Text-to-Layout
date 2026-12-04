# SiliconCompiler — source / license / version review (#066)

- Catalog: id 66, pillar 7, name `SiliconCompiler`,
  `source_hint` `siliconcompiler/siliconcompiler` — **verified correct**.
- Upstream: `https://github.com/siliconcompiler/siliconcompiler`
  ("Modular hardware build system"), default branch `main`, not archived.
- License: **Apache-2.0**. The `LICENSE` file at the pinned tree is the
  Apache License Version 2.0 text (January 2004); the GitHub repository
  license field reports `Apache-2.0`. OSI-approved; no license flag.
- Pinned release: **v0.39.1** (published 2026-12-01), tag commit
  `8bab0064fc5f5790479b70b1ec8754f0bae6cdbd`.
  Main head at check time (2026-12-04): `9d586e495408a477873e4bd14bac94b639ecfc0e`
  ("Merge pull request #5723 from siliconcompiler/bot/bitwuzla-update",
  2026-12-03) — the pin is the latest *release*, two days behind main
  head; the pin-vs-latest gap is a release lag, not a stale pin.
- PyPI distribution: `siliconcompiler-0.39.1-py3-none-any.whl`,
  4,899,827 bytes, sha256
  `6858d752a5a9ed2e84ec8954a861a3a9d20a100c82ef69c6b727d774a8f300c7`
  (sdist sha256
  `084d2ce6a52d1d57ceed5295b4fddeb03d6b2c0999a8758fe963c5dde969e145`,
  4,267,849 bytes). Requires Python >= 3.10.
- PDK: open PDKs ship in the `lambdapdk` package (a declared
  `siliconcompiler` dependency, `lambdapdk>=0.2.22`; installed 0.2.24,
  wheel 73,267 bytes, sha256
  `e2d8231bb712eb71c4d08067562620357c498d3898cd47d4dd39d9147b5daff2`).
  The demo target `skywater130_demo` uses the Sky130 PDK (Google /
  SkyWater, Apache-2.0). PDK data is downloaded by lambdapdk on first
  flow use into `$PREFIX/sc-cache/dataroot` as
  `lambdapdk-v0.2.24-ae418d5b9b196ca4` (358 MB); it is not part of the
  install script (recorded in the evidence install record).
- External tools (native flow, per the upstream FAQ and quickstart —
  Docker is not available on this VM, so native is the only mode):
  Yosys, OpenROAD, OpenSTA, KLayout. Upstream's recommended tool
  versions live in `siliconcompiler/toolscripts/_tools.json` at the
  pinned tag: Yosys `v0.71` (`YosysHQ/yosys`), KLayout `0.30.14`,
  OpenROAD commit `d0bead11683ea526ab3b0771f1efd90ff1f39fd7`,
  OpenSTA commit `d5af9d0162f4fb07da818340c24aacbbc3a72a97`.
  - Yosys v0.71 is built from source into the isolated prefix with the
    upstream toolscript's own method (`cmake -DCMAKE_BUILD_TYPE=Release`,
    `make`, `make install`); commit
    `b4c586fd37d0ec61bb38fc1a85fd6a2fde48fcd1` ("Release version 0.71",
    2026-11-12); binary 42,624,184 bytes, sha256
    `c3eadd6862084872db5c1d9988161d533db11d4bf860bffb16dc9fa11a04c1bc`.
  - KLayout 0.30.14 is fetched as the official Ubuntu 24.04 .deb from
    klayout.org (66,241,260 bytes, sha256
    `7a9ce3a5001894dc6a4bd61057b7cf8f95e76152e0e754d2c4cf7fa8bcc4ddf0`)
    and extracted with `dpkg-deb -x` into the isolated prefix (no
    system install of the tool); Qt5 runtime libs via apt (host
    prerequisite). Verified with `klayout -zz -v` (plain `-v` does not
    load Qt and hides missing libs — an early silent apt failure was
    only caught this way).
  - OpenSTA 3.2.0 is built from source into the isolated prefix at the
    SC-pinned commit `d5af9d0162f4fb07da818340c24aacbbc3a72a97`
    (2026-11-30), with CUDD 3.0.0 built from source (commit
    `d47718fedea39fa2ef7d4907432b92b032a8ff72`); apt swig 4.2.0 and
    libeigen3-dev 3.4.0 instead of building swig. Binary 9,477,328
    bytes, sha256
    `89d0646da4e7bd12702f376298c672138073cef1b6b4d542d6dab6b9ba02ea50`.
    The #061 OpenSTA 2.6.0 is below SC's `>=3.0.1` floor, so a source
    build was required (no `novercheck` bypass).
  - OpenROAD `26Q4-3009-gd0bead1168` is extracted from the official
    `openroad/ubuntu24.04` image tag `26Q4-3009-gd0bead1168` (digest
    `sha256:0fa9738c19512e8bfa5e44e8c265c4b6f6cd4075ffb26bb3db343070796982fe`)
    via `docker create` + `docker cp` of `/OpenROAD/install` (no
    container is ever run — the VM cannot start containers). Binary
    159,450,296 bytes, sha256
    `402ceeb61aa2db6471617031aae9b51afbb3217a5f3ae7aa9d5ba60e0bc3e643`.
    This is exactly the commit SC 0.39.1 pins in its `_tools.json`.
    Two other OpenROAD builds were tried and FAILED SC 0.39.1's flow
    (both failures reproduced and traced to the exact command):
    the Dec-2024 `2.0-17598-ga008522d8` binary (the #061 install) fails
    pre-link `set_dont_use` ("no network has been linked" — that
    build's OpenSTA requires a linked design first, while SC calls
    `set_dont_use` in the preamble before linking); the newer
    `26Q4-3225-g04ca2d56bd3` image build fails
    `estimate_parasitics -global_routing` after detailed_route
    (EST-0021). Only the pinned build runs the flow end to end.
  - Magic and Netgen are also present from #063/#064 but are NOT part
    of this item's flow; signoff (DRC/LVS) is out of scope.
- Scope (this item only): SiliconCompiler's own end-to-end RTL-to-GDS
  orchestration — one fixed design (its shipped `heartbeat` demo, an
  8-bit counter generating a single-cycle pulse) through the
  `skywater130_demo` target's ASIC flow (Yosys synthesis → OpenROAD
  floorplan / place / CTS / route → KLayout GDS export), with the GDS
  re-read independently (gdspy) and compared against SiliconCompiler's
  own summary metrics and the routed DEF. This is distinct from #061
  (OpenROAD driven directly for floorplan+placement only, no synthesis,
  no GDS), #063 (Magic hand layout + DRC + extraction, no RTL flow),
  and #064 (Netgen LVS netlist comparison, no layout generation).
  No claim is made about any other flow (FPGA, simulation, signoff),
  target, PDK, or the full SiliconCompiler toolkit.

## Install verification

- Isolated prefix `$HOME/.cache/textlayout-siliconcompiler`,
  3,547,158,876 bytes (sum of file sizes); install script
  `install_siliconcompiler.sh` (in the evidence pack) reproduces it
  from scratch, stage by stage, resumable via `.done-*` markers
  (verified: a clean re-run skips all six stages).
- Tool versions as run (from the driver record):
  siliconcompiler 0.39.1, lambdapdk 0.2.24, yosys 0.71,
  openroad 26Q4-3009-gd0bead1168, opensta 3.2.0, klayout 0.30.14 —
  all satisfy SC 0.39.1's floors (yosys >=0.48, openroad >=24Q3-2011,
  opensta >=3.0.1, klayout >=0.28.0).
- Probe: the pre-existing spec listed executable `sc`, which does not
  exist in SiliconCompiler 0.39.1 (the old `sc` CLI was removed; the
  flow runs through the Python API and the console scripts are
  `sc-show` / `sc-install` / `sc-config` / `sc-issue`). The spec is
  corrected to executables `("sc-show", "sc-install", "sc-config")` +
  env var `TEXTLAYOUT_SILICONCOMPILER`; doctor reports MISSING before
  install and FOUND after (verified by `run_probe_inventory.py`).

## Execution verification

- Flow: `asicflow-verilog`, 23 nodes — 20 succeed, 3 skipped with
  recorded reasons (`dfm.metal_fill` "metal fill is disabled",
  `route.repair_timing` "post route timing repair is disabled" —
  both disabled by the target; `floorplan.macro_placement`
  "no macros to place."). Canonical run 311.3 s, repeat run 314.0 s.
- Metrics at `route.detailed/0` (SC summary, third source agrees):
  cells 95, cellarea 350.336 µm², stdcellarea 350.336 µm², nets 33,
  buffers 4, inverters 3, registers 9, drcs 0, drvs 0, errors 0,
  fmax 215.397 MHz, setupwns 0.0, holdwns 0.0, utilization 51.852%.
  Die area 914.4576 µm² (30.24 × 30.24 µm, DIEAREA (0, 0, 30240, 30240)
  at 1000 units/µm).
- Artifacts: `heartbeat.gds.gz` 8,128 bytes, `heartbeat.def.gz`
  5,438 bytes (SC writes gzipped outputs); `heartbeat.vg` 5,712 bytes.
- Independent re-read (18/18 checks pass): the DEF re-parsed with an
  independent parser gives 95 components (header == parsed) and die
  area 914.4576 µm²; gdspy re-reads the GDS as top cell `heartbeat`,
  24 library cells, 319 top references — 95 of them standard-cell
  references whose master-name multiset equals the DEF component
  masters exactly — bbox 30.24 × 30.24 µm, area 914.4576 µm² at
  rel_tol 1e-9. SC summary cells at route.detailed: 95.
- All 8 adapter gates pass; local adapter harness 35/35 checks pass
  (live runs, 5 tamper variants fail assessment, absent-tool path
  returns `SKIPPED_SOLVER_ABSENT`).
- Repeat run reproduces every number: cells 95, components 95, die
  area 914.4576 µm², DEF bytes identical; GDS geometry byte-identical
  after zeroing the BGNLIB/BGNSTR timestamp records (the raw .gds.gz
  bytes differ only in those timestamps and the gzip wrapper).
  Note: the first repeat attempt was killed by SC's memory watchdog
  (`TaskOutOfMemoryError` at 97.1% system memory — a transient
  environment spike, not a tool failure; the GDS had already been
  written); the rerun passed.
- Controls: broken-RTL control fails as expected; garbage-input
  control fails as expected.
