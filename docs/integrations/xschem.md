# Xschem acceptance work — checklist entry 055

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the series-RC schematic-to-SPICE-netlist
probe only.** The supported operation is a run of the pinned xschem
3.4.7 (a schematic-capture editor) on one fixed schematic, a series
RC low-pass (`R = 1 kOhm`, `C = 10 nF`, `RC = 10 us`,
`fc = 1/(2*pi*R*C) = 15915.494309189533 Hz`), netlisted by xschem
itself in headless no-X mode (`xschem -x -n -s -q`: no X server, no
Xvfb, no GUI automation) and loaded by the pinned ngspice 47 (#051)
for an AC sweep (`.ac dec 10 100 1e6`, 41 points) and a unit-step
response (`.tran 0.1u 50u 0 0.1u`). The generated netlist is checked
line by line for schematic-to-netlist fidelity (the `v1`/`r1`/`c1`
device lines must carry exactly the drawn nodes and values, with no
unresolved `@@` placeholders and no unnamed `#net` nets), and the
sweeps are compared against the exact first-principles transfer
function `|H(f)| = 1/sqrt(1+(f/fc)^2)`, `phase(f) = -atan(f/fc)` and
step response `Vout(t) = 1 - exp(-t/RC)`. The primary quantity is the
AC magnitude at the grid point nearest `fc` against its exact value.
No hierarchical schematic, symbol creation, Verilog/VHDL netlist,
tEDAx export, PDF/PNG/SVG schematic export, interactive simulation,
waveform viewing, GUI, or full-toolkit claim is covered.

## Pinned source and scope

Upstream is xschem, the open-source schematic editor — the catalog
`source_hint` (`StefanSchippers/xschem`) is **correct on the owner**
(verified live via the GitHub API: `StefanSchippers/xschem`,
"A schematic editor for VLSI/Asic/Analog custom designs, netlist
backends for VHDL, Spice and Verilog", default branch `master`,
523 stars, last push 2026-12-03). Pillar 6 (Analog / Mixed-Signal
SPICE). Xschem is therefore an independent upstream project in its
own right — not ngspice (#051, a simulator engine), not Xyce (#052,
a different engine), not PySpice (#053, the Python layer that drives
a simulator), and not OpenVAF (#054, the Verilog-A compiler): it is
the **schematic editor** that turns a drawn schematic into the SPICE
netlist a simulator loads. This adapter drives xschem's own
capability — schematic capture and SPICE netlisting — on the
series-RC probe above, and uses ngspice only to **load** the
generated netlist and read back the AC/transient sweeps. The exact
numbers are the point: AC worst `|H|` relative error
5.235987824221713e-16 and worst phase absolute error
2.220446049250313e-16 rad over 41 points; nearest-fc `|H|` =
0.7085869683561582 vs exact 0.7085869683561582 (relative error 0.0)
at `f = 15848.93192461115 Hz`; transient worst relative error
1.7845418765477088e-06 over 529 points at the 10/20/30/40/50 us
targets; all 13 gates pass. The repeat run (same install, second
directory) reproduces the results JSON byte-for-byte (1,016 bytes,
sha256
`3345806e9eaac85393d5001629ca61cc962c2df411a590b0efac4430ea725f72`)
and the raw files except their `Date:`/`Title:` lines, the netlist
except its `sch_path` comment. The generated netlist is
`v1 in 0 dc 0 ac 1 pulse(0 1 0 1p 1p 1 2)` /
`r1 in out 1k m=1` / `c1 out 0 10n m=1` (477 bytes, sha256
`da2d70840269eec21981415d68a8ccff4222d2f2c1de3efeb914572511927c87`).
30/30 independent re-read checks pass. The `**.subckt` /
`**.ends` lines in the generated netlist are comments: xschem
comments out the subcircuit wrapper when `top_is_subckt` is false
(the default), so the deck is a flat top-level netlist.

- Canonical upstream: `https://github.com/StefanSchippers/xschem`
- Mirror: `https://codeberg.org/stef_xschem/xschem/` (the README
  states all xschem repositories are exact mirrors).
- License: **GPL-2.0-or-later** (the bundled `LICENSE` file,
  19,595 bytes, sha `0a59697e0f021d0c08522fb5c9259411b405657d`, is
  the GPLv2 text under a header granting "either version 2 of the
  License, or (at your option) any later version", copyright
  (C) 1998-2021 Stefan Frederik Schippers; the bundled `scconfig/`
  helper is LGPL-2-or-later per its own header). Note the GitHub
  repository license field reports `NOASSERTION` and the
  `/license` endpoint reports `spdx_id: null` — a detection quirk,
  not a different licence; the file header and text agree on
  GPL-2.0-or-later. The adapter never imports, links, or vendors
  xschem: it invokes the external `xschem` binary as a subprocess,
  so the copyleft reaches xschem itself and not the MIT-licensed
  core. See `docs/simulators/licenses.md`.
- Pinned release: **3.4.7** (tag 3.4.7, 2025-05-14, the latest tag;
  tag commit `92dd8fe5f4d5c1057489710d8a22f18fdc9d7ed0`).
  Tag tarball (codeload, no release asset exists):
  `xschem-3.4.7.tar.gz`, 14,790,892 bytes, sha256
  `8f6c7165c38f528b6cbae8f9fae72cde3b765652df90597011a5f7b5e7fdb273`.
  Upstream publishes **no SHA256SUMS file**, so the pin is the tag
  plus the observed tarball sha256.
- Installed binary: `xschem`, 1,071,744 bytes, sha256
  `dc98f74163cbce4ca516cd3aef62ceb130e40386e1e7dac8b6f8b01e4bbc6d81`.
  `xschem -x -v` prints `XSCHEM V3.4.7` (plus the copyright
  banner) and exits 0 — the version string is parsed from it and
  the sha256 is a second identity check.
- Untagged `master` tip at audit time: `d319e03f1ad56d98e1d4d61c42a822f25c6224be`
  (2026-12-03) is newer but unreleased — the pin is the 3.4.7 tag,
  and the gap is recorded here.
- Headless execution: xschem's own `-x` (`--no_x`, "Don't use X
  (only command mode)") plus `-n` (netlist), `-s` (SPICE),
  `-q` (quit after doing things) runs the netlist with no X
  server and no `DISPLAY`; no Xvfb is needed and no GUI
  automation is claimed. The adapter pins the symbol library to
  the discovered install prefix
  (`$PREFIX/share/xschem/xschem_library`) via `XSCHEM_LIBRARY_PATH`
  so a stray user `~/.xschem/xschemrc` cannot redirect the probe.
- Host build prerequisites (generic system build libraries,
  installed by the install script's step 0, not the tool itself):
  `tcl-dev`, `tk-dev`, `libxpm-dev`, `bison`, `flex`,
  `libxrender-dev` (plus pre-existing `libx11-dev`,
  `libcairo2-dev`). This VM loses apt-installed packages on a
  runtime restart (observed 2026-12-03), so step 0 checks on
  every run. Note: `apt-get update` in step 0 stalled for over
  5 minutes on this VM while archive.ubuntu.com answered in
  ~1 s, so the script treats the update as best-effort and
  installs from the existing lists.

## Scope and non-scope

Covered: one fixed series-RC schematic, xschem headless SPICE
netlisting, line-by-line netlist fidelity gates, ngspice 47 load
with AC + transient comparison against exact first-principles
values. Not covered: hierarchical schematics, symbol creation,
Verilog/VHDL/tEDAx netlists, schematic export (PDF/PNG/SVG),
interactive simulation, waveform viewing, any GUI interaction,
Windows (xschem is Unix-only; no Windows build exists) or macOS
execution, or a CI job that installs xschem from the manifest
(it currently skips in every CI job, which installs from the
lockfile).
