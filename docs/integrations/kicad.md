# KiCad acceptance work — checklist entry 059

KiCad is the open-source EDA suite for schematic capture and PCB
layout. Checklist entry 059 covers exactly one bounded, headless
surface: authoring a schematic file, checking it with
`kicad-cli sch erc`, exporting its netlist with
`kicad-cli sch export netlist`, and reading that netlist back with the
repository's own parser. KiCad is GPL-3.0, so it is driven as an
external process only — repository code never imports, links, or
vendors KiCad code, and no KiCad library content is vendored in the
source tree (the five symbol definitions the probe uses are extracted
from the installed symbol libraries at run time and embedded in the
generated schematic, exactly as the KiCad GUI does when it saves).

This item replaced the deleted #059 Qucs entry (2026-12-05; Qucs
duplicated #022 Qucs-S and its pinned upstream had no headless
simulator).

## Pinned source and scope

- Canonical upstream: <https://gitlab.com/kicad/code/kicad>. The
  catalog `source_hint` (`KiCad/kicad-source-mirror`) is KiCad's own
  GitHub mirror of that repository; source review is against the
  GitLab upstream, the mirror is used for API-verifiable pins.
- License: GPL-3.0 (GitHub mirror license field; KiCad code is
  GPL-3.0-or-later with the usual KiCad library exception — the
  symbol/footprint libraries are CC-BY-SA-4.0 with an exception
  permitting their use in designs; the retained evidence schematic
  embeds five library symbol definitions as any saved KiCad schematic
  does, attributed here and in `THIRD_PARTY_NOTICES.md`).
- Pinned version: **KiCad 10.0.8**, tag `10.0.8`, tag commit
  `e432beac2668303194ba2040274f9e5efe773fc0` (verified via the GitHub
  mirror API, 2026-12-12; the tag commit message is "Tag stable
  version 10.0.8.", dated 2026-10-29). A newer stable point release,
  `10.0.9` (tag commit `dbb37d93a26b6d60541c95be4c5ef2bf992c1ab3`,
  2026-12-12), exists upstream, so the pin has an honest
  pin-vs-latest gap: 10.0.8 is what is installed and verified here.
- Install: Ubuntu 24.04 system packages `10.0.8~ubuntu24.04.1`
  (`kicad`, `kicad-libraries`, `kicad-footprints`, `kicad-symbols`,
  `kicad-templates`) from the KiCad team's `kicad-10.0-releases`
  Launchpad PPA. The five `.deb` files were downloaded directly from
  the PPA pool (no PPA added to apt sources), SHA256-verified against
  the PPA `Packages` index, and installed as system packages; the
  exact procedure, hashes, and sizes are recorded in
  `docs/integrations/plugins/059-kicad.json`. The main package is
  `kicad_10.0.8~ubuntu24.04.1_amd64.deb`, 48,034,236 bytes, sha256
  `38721bf8c584e9191e4f2738a4a7204f0062e4cc2c47e17c7614384d55b87e48`.
  `kicad-cli --version` prints `10.0.8`; the installed
  `/usr/bin/kicad-cli` sha256 is
  `a2625a7d5c3fc5be5e892927d0c0580ff1583f7afff32fc6e0f615bd316a7481`.
- One packaging wrinkle, recorded honestly: this VM's `libpoppler134`
  is platform-patched (`24.02.0-1ubuntu9.11+hatch3`), which blocked
  the stock `libpoppler-glib8t64` package's exact-version pin. The
  real Ubuntu `libpoppler-glib8t64` `.deb` was repackaged with only
  that pin relaxed (`=` → `>=`) and its version bumped to
  `24.02.0-1ubuntu9.11+repack1`, and installed alongside. No platform
  packages were downgraded and apt state is consistent. On a stock
  Ubuntu 24.04 this step is unnecessary.
- Scope: `kicad-cli` schematic ERC + netlist export probe only (see
  Adapter). No GUI, PCB layout, footprint assignment, SPICE
  simulation, or full-toolkit claim. Linux only; macOS and Windows
  are remaining scope.

## Relation to the repository's existing surfaces

The probe circuit is the same driven series-RC low-pass the ngspice
(#051), xschem (#055), and SKiDL (#045) items use, so the read-back
corner frequency compares directly across items:
`fc = 1/(2*pi*R*C) = 15915.494309189537 Hz` for `R = 1 kOhm`,
`C = 10 nF` (the Python-computed value; the #051/#055 text value
`15915.494309189533 Hz` differs by 1 ulp from the `1e-8` vs `10e-9`
spelling of C).

SKiDL (#045) writes a KiCad-format netlist from Python without KiCad
installed; xschem (#055) is the alternative schematic-capture tool
netlisting to SPICE. This item covers KiCad itself: its schematic
data model (`.kicad_sch` s-expressions with embedded symbols), its
ERC, and its netlist writer. The writers differ in observable ways,
and the validator pins the KiCad-native spellings: netlist
`(version "E")` (SKiDL writes `"D"`), tool string
`Eeschema 10.0.8-10.0.8~ubuntu24.04.1`, sheet-local net names with a
leading slash (`/IN`, `/OUT`; the power net stays `GND`), and
lowercase pin types (`passive`, where SKiDL writes `PASSIVE`).

## Adapter

`src/textlayout/solvers/kicad_adapter.py` implements the
`SolverAdapter` protocol (`discover`/`available`/`prepare`/`execute`/
`run`/`parse`/`verify`/`to_evidence`) for one fixed probe. Discovery
accepts an explicit path, `TEXTLAYOUT_KICAD` (the `kicad-cli` binary,
the sibling `kicad` binary, an install prefix, or a `PATH` name),
`kicad-cli` on `PATH`, then the repository `.tools` tree and
`$HOME/.cache/textlayout-*` prefixes. `available()` is true only when
`kicad-cli --version` reports exactly 10.0.8 **and** the symbol
libraries are found (`KICAD10_SYMBOL_DIR`/`KICAD9_SYMBOL_DIR`/
`KICAD_SYMBOL_DIR`, `share/kicad/symbols` relative to the install
prefix, or the standard Linux system locations). A missing or
wrong-version install yields `SKIPPED_SOLVER_ABSENT`, never a
fabricated pass.

`prepare` writes the typed input record (`kicad_smoke_input.json`).
`execute` then:

1. Authors `rc_lowpass.kicad_sch`: VSIN (AC 1 V, `Sim.Params`
   `dc=0 ampl=1 f=1k ac=1`) drives `IN`, R1 (`Device:R`, `1k`) wires
   `IN → OUT`, C1 (`Device:C`, `10n`) wires `OUT → GND`, with
   `power:GND` symbols and a `power:PWR_FLAG` on the GND net. The
   five symbol definitions are extracted verbatim from the installed
   libraries and embedded in `(lib_symbols ...)`; identifiers are
   fixed UUIDv5 values, so the schematic is byte-deterministic for a
   given installed library. A minimal `rc_lowpass.kicad_pro`, a
   project `sym-lib-table` naming the three libraries, and an empty
   `fp-lib-table` are written next to it.
2. Runs `kicad-cli sch erc --format json --severity-all`, retaining
   stdout/stderr and the JSON report. The gate is 0 errors and
   0 warnings.
3. Runs `kicad-cli sch export netlist --format kicadsexpr` and reads
   the netlist back with the repository's stdlib s-expression parser:
   components exactly V1/R1/C1 with the predeclared library/part/value
   (V1 also carrying the predeclared `Sim.Params` field), nets exactly
   `/IN`/`/OUT`/`GND` with the predeclared pin membership, and `fc`
   recomputed from the read-back R/C values within 1e-9 relative of
   the exact value (observed rel error 0.0).
4. Writes `kicad_run.json` and re-judges it through
   `assess_kicad_run`, which recomputes the ERC counts and `fc` from
   the retained files rather than trusting the record's flags.

A run rejected by any gate carries no top-level target comparison, so
the shared `physics_verified` property cannot mint a verified claim
from it; the fc-only comparison stays recorded in
`extracted_quantities` (SKiDL #045 precedent).

The ERC control (`run_kicad_control`) authors the same schematic with
C1 pin 2 left unconnected. KiCad ERC catches it as 1 error
(`pin_not_connected`), 0 warnings — proving the ERC gate can fail.

Two upstream facts the adapter encodes, measured on 10.0.8:

- A schematic with an empty `(lib_symbols ...)` block does not
  resolve pin geometry from the symbol libraries: ERC reports every
  pin unconnected and the netlist carries unnamed `Net-(R1-Pad??)`
  nets. Embedding the symbol definitions is required, which is why
  the adapter extracts them from the installed libraries at run time.
- Without a `.kicad_pro` and a project `sym-lib-table`, ERC adds one
  `lib_symbol_issues` warning per placed symbol ("The current
  configuration does not include the symbol library ..."). With both
  files present the probe schematic is ERC-clean (0 violations).
  `kicad-cli` also drops a `.kicad_prl` local-settings sidecar next
  to the project; it is not retained as evidence.

The doctor probe spec (checklist 59 in
`src/textlayout/integrations/inventory.py`) is an executable probe for
`kicad-cli`/`kicad` with env var `TEXTLAYOUT_KICAD`, matching the
plugin manifest.

## Evidence

Retained run: `docs/progress/evidence/2026-12-12-133112/`, generated
by `run_kicad_probe.py` in that directory (probe run, repeat run,
ERC control, independent stdlib re-read) on Linux (Ubuntu 24.04.5
LTS, x86_64, Python 3.12.3):

- `kicad_run.json` — run record: ERC 0 errors / 0 warnings, read-back
  R = 1000.0 ohm, C = 1e-08 F, fc = 15915.494309189537 Hz,
  fc rel error 0.0, netlist valid, all gates pass.
- `rc_lowpass.kicad_sch` (17,681 bytes, sha256
  `3f03fa11e3e0eb9a17d8fa20e3b380234089e123cdf4bad481bde35203666ce0`),
  `rc_lowpass.kicad_pro`, `sym-lib-table`, `fp-lib-table` — the
  authored project.
- `rc_lowpass-erc.json` — ERC report (`kicad_version` 10.0.8, zero
  violations); `kicad-erc.stdout.txt` records "Found 0 violations".
- `rc_lowpass.net` (6,429 bytes) — the exported netlist, version
  `E`, tool `Eeschema 10.0.8-10.0.8~ubuntu24.04.1`, nets `/IN`,
  `/OUT`, `GND`.
- `rc_lowpass_control.kicad_sch`, `rc_lowpass_control-erc.json`,
  `kicad_control_run.json` — the control: ERC 1 error
  (`pin_not_connected`), 0 warnings, fault detected.
- `kicad-repeat-check.json` — repeat run: schematic byte-identical;
  netlist identical after normalizing the `(date ...)`, absolute
  `(source ...)` path, and `(tstamps ...)` UUIDs; ERC report
  identical after removing `date`/`source`.
- `kicad-reference-comparison.json` — independent stdlib re-read of
  the retained netlist/ERC files (parser defined in
  `run_kicad_probe.py`, no adapter import): components, values, nets,
  fc, and ERC counts all match the predeclared truth.
- `kicad-install.json` — measured binary identity, the five `.deb`
  pins verified at install time, the install route, and the
  libpoppler repack wrinkle.
- `kicad-platform-run.json` — platform record: Linux only, macOS and
  Windows explicitly not run.

Tests: `tests/textlayout_suite/test_kicad_adapter.py` (47
deterministic tests + 1 opt-in live test gated on
`TEXTLAYOUT_KICAD_LIVE=1`). The deterministic tests run without KiCad
installed, behind a stub `kicad-cli` and stub symbol libraries; they
cover discovery, absent-install honesty, schematic authoring,
parsing/validation, assessment tamper rejection, gate-failure
non-verification, the ERC control, and the retained evidence.

## Remaining scope

- PCB layout and DRC (`kicad-cli pcb`) through the adapter.
- Footprint assignment and footprint libraries (the probe schematic
  assigns no footprints).
- SPICE netlist export (`--format spice`) and an ngspice cross-check
  of the same RC low-pass AC response.
- Hierarchical schematics, buses, and multi-sheet designs (only a
  flat single-sheet schematic is covered).
- Schematic/PCB export formats (PDF, SVG, Gerber, BOM) through the
  adapter.
- GUI entry points (need a display; out of scope in CI).
- macOS and Windows adapter execution (only Linux system packages
  were verified; symbol-library discovery does not guess those
  layouts).
- A CI job that installs KiCad 10.0.8 from the manifest so the live
  test executes in CI (it currently skips in every CI job).
