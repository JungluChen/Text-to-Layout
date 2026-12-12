# SkyWater PDK — google/skywater-pdk

Checklist #069 (Pillar 7, Physical Design, Routing & VLSI Signoff).
Adapter: `src/textlayout/solvers/skywater_pdk_adapter.py`
(`SkyWaterPdkAdapter`). Manifest:
`docs/integrations/plugins/069-skywater-pdk.json`. Evidence:
`docs/progress/evidence/2026-12-12-121059/`.

## Source, license, version (reviewed 2026-12-12)

- Upstream: https://github.com/google/skywater-pdk — the open-source
  SkyWater SKY130 130 nm PDK. Default branch `main`, pinned commit
  `7198cf647113f56041e02abf3eb623692820c5e1` (2023-05-29, the current
  `main` head at review time; no pin-vs-latest gap). Codeload tarball
  2,462,950 bytes, sha256
  `82fa372bd6a526821e8f031ddcd04eee24b68e7efc011d01dac4e91828389270`.
- License: **Apache-2.0** — the `LICENSE` file at the pinned tree is
  the Apache License 2.0 text and the GitHub license field reports
  `Apache-2.0`. Attribution is recorded in `THIRD_PARTY_NOTICES.md`
  (SkyWater PDK section). No PDK data is redistributed by this repo:
  the data is downloaded into an isolated cache prefix at install
  time and only derived numbers/hashes are committed as evidence.
- Structure: the superproject is a submodule shell. The cell data
  lives in per-library repositories pinned as gitlinks
  (`.gitmodules` + tree gitlinks). This integration installs one
  library: `sky130_fd_sc_hd` (high-density standard cells) from
  https://github.com/google/skywater-pdk-libs-sky130_fd_sc_hd at the
  gitlink the pinned superproject records for
  `libraries/sky130_fd_sc_hd/latest` — the same commit as `v0.0.2` —
  `ac7fb61f06e6470b94e8afdf7c25268f62fbd7b1`. Library tarball
  81,763,296 bytes, sha256
  `c613384ff89ea065c0d91e31db223471d7d70e546f6972c3b96f2abb8e7a8faf`;
  its `LICENSE` is likewise Apache-2.0 ("Copyright 2020 The SkyWater
  PDK Authors" in the LEF headers).
- Catalog `source_hint` for #069 names this upstream; confirmed.

## Install (isolated, on demand)

Manifest command (also retained as `install_skywater_pdk.sh` in the
evidence directory) downloads both pinned tarballs into
`$HOME/.cache/textlayout-skywater-pdk/src/`, sha256-verifies both,
extracts only the probe slice (`LICENSE`, `README.rst`,
`tech/sky130_fd_sc_hd.tlef`, and four cells' LEF + tt Liberty JSON)
into `$HOME/.cache/textlayout-skywater-pdk/pdk/`, and creates the
`bin/skywater-pdk-smoke` probe launcher (stdlib Python; verifies the
9 pinned file hashes). No apt, no pip, no system paths, and no
upstream code is executed at any stage. Prefix size at evidence
time: 84,390,300 bytes (both full tarballs retained).

Doctor probe: executable `skywater-pdk-smoke`, env var
`TEXTLAYOUT_SKYWATER_PDK` — `MISSING` before install, `FOUND` after.

## Smoke case (fixed, predeclared)

Four drive-strength-1 cells — `inv_1`, `nand2_1`, `and2_1`,
`dfxtp_1` — parsed with the standard library only from three
independent upstream views and cross-checked:

| cell | LEF SIZE (µm) | LEF area (µm²) | Liberty area (µm²) | signal pins | site units |
|---|---|---|---|---|---|
| `sky130_fd_sc_hd__inv_1` | 1.38 × 2.72 | 3.7536 | 3.7536 | A, Y | 3 |
| `sky130_fd_sc_hd__nand2_1` | 1.38 × 2.72 | 3.7536 | 3.7536 | A, B, Y | 3 |
| `sky130_fd_sc_hd__and2_1` | 2.30 × 2.72 | 6.256 | 6.256 | A, B, X | 5 |
| `sky130_fd_sc_hd__dfxtp_1` | 7.36 × 2.72 | 20.0192 | 20.0192 | CLK, D, Q | 16 |

Liberty view: per-cell `__tt_025C_1v80.lib.json` (`area`, `pin,*`,
`pg_pin,*`). Tech-LEF view: `unithd` site 0.46 × 2.72 µm and routing
WIDTH/PITCH (µm) li1 0.17/0.46, met1 0.14/0.34, met2 0.14/0.46,
met3 0.3/0.68, met4 0.3/0.92, met5 1.6/3.4.

10 gates, all recomputed from the measured numbers (a tampered run
record assesses as failed): the 9 parsed files hash to their pinned
sha256; site and routing table match the recorded truth; routing
pitch exceeds width on every layer; LEF `width × height` equals the
Liberty `area` per cell (tolerance 1e-9 relative; observed worst
relative error **0.0** — the totals agree exactly at 33.7824 µm² in
both views); LEF signal pins equal Liberty signal pins (`USE CLOCK`
counts as signal-class, which is how `dfxtp`'s CLK pin is declared);
LEF power pins {VGND, VPWR} are a subset of the Liberty `pg_pin` set
{VGND, VNB, VPB, VPWR}; every cell height equals the site height and
every width is an integer number of site units; signal-pin RECTs lie
inside the macro bounds.

### Observed run (2026-12-12, Linux x86_64, Python 3.12.3)

- Canonical and repeat runs both `executed`, `all_gates_pass=true`,
  evidence status `PHYSICS_VERIFIED`; the repeat reproduces every
  number (results and gates identical).
- Runtime 0.011 s canonical / 0.006 s repeat (adapter-measured);
  peak RSS 31.00 MB canonical, 59.29 MB repeat.
- Independent readback: a separate line-oriented stdlib re-parse of
  the LEF/tech-LEF/Liberty files (no adapter code imported) passes
  27/27 checks (`skywater-pdk-reference-comparison.json`).

## Scope

The `sky130_fd_sc_hd` cell-data cross-check above only: LEF vs
Liberty-JSON vs tech-LEF consistency for four cells at one corner,
plus the pinned-download/install/probe machinery. This is a data
integration — the PDK is not a tool and nothing upstream is executed.

## Remaining scope

- Platforms other than Linux (macOS / Windows) were not run.
- Only the `sky130_fd_sc_hd` slice is extracted and parsed; the other
  sky130 libraries (fd_pr, fd_io, sc_hs/ms/ls/lp/hdll/hvl, reram) are
  pinned by the superproject gitlinks but not installed or checked.
- Only 4 cells at drive strength 1 and one Liberty corner
  (tt_025C_1v80) are cross-checked.
- GDS, SPICE/CDL, Verilog, timing-table and antenna views are not
  parsed; no DRC/LVS deck, extraction, place-and-route or signoff
  run is claimed.
- A CI job that installs the PDK slice from the manifest so the live
  test executes in CI (it currently skips in every CI job, which
  installs from the lockfile).
