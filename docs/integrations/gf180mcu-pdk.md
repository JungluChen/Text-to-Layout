# GF180MCU PDK — google/gf180mcu-pdk

Checklist #070 (Pillar 7, Physical Design, Routing & VLSI Signoff).
Adapter: `src/textlayout/solvers/gf180mcu_pdk_adapter.py`
(`Gf180mcuPdkAdapter`). Manifest:
`docs/integrations/plugins/070-gf180mcu-pdk.json`. Evidence:
`docs/progress/evidence/2026-12-12-122424/`.

This is the second, cross-process reference PDK next to #069
SkyWater SKY130: same cross-check shape, different process, cell
geometry, and file-format quirks (below).

## Source, license, version (reviewed 2026-12-12)

- Upstream: https://github.com/google/gf180mcu-pdk — the open-source
  GlobalFoundries GF180MCU 180 nm PDK. Default branch `main`, pinned
  commit `de3240d7529a6970437ac3344820aaae7839f215` (2023-05-31, the
  current `main` head at review time; the repo has not been pushed
  since 2023-05-31 but is not archived, and remains Google's
  canonical GF180MCU PDK repo — recorded as a reference process, not
  the primary PDK). Codeload tarball 33,303,486 bytes, sha256
  `e2501730175a16294af95a4a8882d7cc142a703f1da8e56110b69bcc46eea834`.
- License: **Apache-2.0** — the `LICENSE` file at the pinned tree is
  the Apache License 2.0 text and the GitHub license field reports
  `Apache-2.0`. Attribution is recorded in `THIRD_PARTY_NOTICES.md`
  (GF180MCU PDK section). No PDK data is redistributed by this repo:
  the data is downloaded into an isolated cache prefix at install
  time and only derived numbers/hashes are committed as evidence.
- Structure: the superproject is a submodule shell. This integration
  installs one library: `gf180mcu_fd_sc_mcu7t5v0` (7-track, 5 V
  standard cells) from
  https://github.com/google/globalfoundries-pdk-libs-gf180mcu_fd_sc_mcu7t5v0
  at the gitlink the pinned superproject records for
  `libraries/gf180mcu_fd_sc_mcu7t5v0/latest`,
  `43beb45e4d323a76239de436db2df6732e9a689b`. Library tarball
  130,143,548 bytes, sha256
  `0a758dfbc4d27537ac5b81ec7eda3de2e14f4b6a0154b47386412542caae3741`;
  its `LICENSE` is likewise Apache-2.0 ("Copyright 2022
  GlobalFoundries PDK Authors" in the LEF headers).
- Catalog `source_hint` for #070 names this upstream; confirmed.

## Install (isolated, on demand)

Manifest command (also retained as `install_gf180mcu_pdk.sh` in the
evidence directory) downloads both pinned tarballs into
`$HOME/.cache/textlayout-gf180mcu-pdk/src/`, sha256-verifies both,
extracts only the probe slice (`LICENSE`, `README.rst`, `AUTHORS`,
`tech/gf180mcu_5LM_1TM_9K_7t_tech.lef`, and four cells' LEF + tt
Liberty JSON) into `$HOME/.cache/textlayout-gf180mcu-pdk/pdk/`, and
creates the `bin/gf180mcu-pdk-smoke` probe launcher (stdlib Python;
verifies the 9 pinned file hashes). No apt, no pip, no system
paths, and no upstream code is executed at any stage. Prefix size
at evidence time: 163,769,755 bytes (both full tarballs retained).

Doctor probe: executable `gf180mcu-pdk-smoke`, env var
`TEXTLAYOUT_GF180MCU_PDK` — `MISSING` before install, `FOUND` after.

## Smoke case (fixed, predeclared)

Four drive-strength-1 cells — `inv_1`, `nand2_1`, `and2_1`,
`dffq_1` — parsed with the standard library only from three
independent upstream views and cross-checked:

| cell | LEF SIZE (µm) | LEF area (µm²) | Liberty area (µm²) | signal pins | site units |
|---|---|---|---|---|---|
| `gf180mcu_fd_sc_mcu7t5v0__inv_1` | 2.24 × 3.92 | 8.7808 | 8.7808 | I, ZN | 4 |
| `gf180mcu_fd_sc_mcu7t5v0__nand2_1` | 2.80 × 3.92 | 10.976 | 10.976 | A1, A2, ZN | 5 |
| `gf180mcu_fd_sc_mcu7t5v0__and2_1` | 4.48 × 3.92 | 17.5616 | 17.5616 | A1, A2, Z | 8 |
| `gf180mcu_fd_sc_mcu7t5v0__dffq_1` | 16.24 × 3.92 | 63.6608 | 63.6608 | CLK, D, Q | 29 |

Liberty view: per-cell `__tt_025C_5v00.lib.json`, nested under a
single `cell <name>` object with string values and `pin <name>` /
`pg_pin <name>` keys (unlike the flat SkyWater layout). Tech-LEF
view (5LM_1TM_9K stack): `GF018hv5v_mcu_sc7` site 0.56 × 3.92 µm
and routing WIDTH/PITCH (µm) Metal1 0.23/0.56, Metal2 0.28/0.56,
Metal3 0.28/0.56, Metal4 0.28/0.56, Metal5 0.44/0.9.

Format quirks handled explicitly: signal pins carry **no** `USE`
in this library (the clock pin carries `USE clock`; VDD/VSS carry
lowercase `USE power`/`ground`), and pin geometry is `POLYGON`,
not `RECT`.

10 gates, all recomputed from the measured numbers (a tampered run
record assesses as failed): the 9 parsed files hash to their pinned
sha256; site and routing table match the recorded truth; routing
pitch exceeds width on every layer; LEF `width × height` equals the
Liberty `area` per cell (tolerance 1e-9 relative; observed worst
relative error 2.02e-16 — totals 100.9792 µm² in both views); LEF
signal pins equal Liberty signal pins; LEF power pins {VDD, VSS}
equal the Liberty `pg_pin` set; every cell height equals the site
height and every width is an integer number of site units;
signal-pin POLYGONs lie inside the macro bounds.

### Observed run (2026-12-12, Linux x86_64, Python 3.12.3)

- Canonical and repeat runs both `executed`, `all_gates_pass=true`,
  evidence status `PHYSICS_VERIFIED`; the repeat reproduces every
  number (results and gates identical).
- Runtime 0.008 s canonical / 0.007 s repeat (adapter-measured);
  peak RSS 31.29 MB canonical, 142.27 MB repeat (as measured;
  repeat-process RSS on this shared VM is noisy).
- Independent readback: a separate line-oriented stdlib re-parse of
  the LEF/tech-LEF/Liberty files (no adapter code imported) passes
  26/26 checks (`gf180mcu-pdk-reference-comparison.json`).

## Scope

The `gf180mcu_fd_sc_mcu7t5v0` cell-data cross-check above only: LEF
vs Liberty-JSON vs tech-LEF consistency for four cells at one
corner and one metal stack, plus the pinned-download/install/probe
machinery. This is a data integration — the PDK is not a tool and
nothing upstream is executed.

## Remaining scope

- Platforms other than Linux (macOS / Windows) were not run.
- Only the `gf180mcu_fd_sc_mcu7t5v0` slice is extracted and parsed;
  the other GF180MCU libraries (fd_pr, fd_io, sc_mcu9t5v0,
  fd_bd_sram, fd_ip_sram) are pinned by the superproject gitlinks
  but not installed or checked.
- Only 4 cells at drive strength 1, one Liberty corner
  (tt_025C_5v00) and one metal stack (5LM_1TM_9K) are cross-checked.
- GDS, SPICE/CDL, Verilog and timing-table views are not parsed; no
  DRC/LVS deck, extraction, place-and-route or signoff run is
  claimed.
- A CI job that installs the PDK slice from the manifest so the live
  test executes in CI (it currently skips in every CI job, which
  installs from the lockfile).
