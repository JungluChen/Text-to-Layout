# Netgen acceptance work — checklist entry 064

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the inverter LVS probe only.** The
supported operation is a run of the pinned Netgen build (`1.5.334`,
source commit `676cca3747e60f730557f7037675ec7909770a9e`, 2026-11-24)
on one fixed CMOS inverter cell (`inv`) written as two identical
SPICE netlists — one PMOS (M1, W=2u L=0.5u) and one NMOS (M2, W=1u
L=0.5u) between `in`/`out`/`vdd`/`gnd` — compared in batch mode
with `netgen -batch lvs "inv_a.spice inv" "inv_b.spice inv" nosetup
comp_match.out -json`. The stdout, the comp log and the comp JSON are
re-read with stdlib-only parsers and compared against the predeclared
truth: 2 devices and 4 nets in both circuits, classes pmos 1 / nmos
1, pins out/in/vdd/gnd, no bad nets or bad elements, verdict
"Circuits match uniquely.". No hierarchical LVS, no property
comparison, no Verilog netlists, no GUI, and no full-toolkit claim is
covered.

## Pinned source and scope

Upstream is Netgen, Open Circuit Design's complete LVS tool for
comparing SPICE or Verilog netlists — pillar 7 (physical design &
signoff; the fourth pillar-7 item, after #061 OpenROAD, #062
OpenLane and #063 Magic). This item covers a genuinely independent
capability no completed item runs: it compares two netlists and
reports whether they are the same circuit and, if not, exactly where
they differ. It does not repeat any earlier probe: #063 Magic
*extracts* a netlist from painted layout but never compares two
netlists; #061 OpenROAD *places* a digital netlist and writes a DEF
but never runs LVS; #051 ngspice, #052 Xyce, #056 SPICE OPUS, #057
Ahkab, #058 PyCircuit and #060 GnuCAP *simulate* a netlist but never
compare two of them. #062 OpenLane will *drive* Netgen as one of its
stages; this item covers Netgen's own binary and its own batch `lvs`
command, not a wrapper around it.

- Canonical upstream: `https://github.com/RTimothyEdwards/netgen`
  (default branch `master`, not archived, latest commit at check time
  `676cca3747e60f730557f7037675ec7909770a9e`, 2026-11-24 — the pinned
  commit **is** the master head, so there is no pin-vs-latest gap).
  The catalog `source_hint` for this target was
  `RTimothyEdwards/netgen`, verified correct. The project home is
  `https://opencircuitdesign.com/netgen/`.
- Version: **Netgen `1.5.334`**, built from source commit
  **`676cca3747e60f730557f7037675ec7909770a9e`** (2026-11-24,
  "Claude Opus 5.5 updated the built-in verilog parser to more
  correctly deal with bit bundles passed to an instance in a pin
  connection."), from the commit tarball
  (`https://api.github.com/repos/RTimothyEdwards/netgen/tarball/676cca3747e60f730557f7037675ec7909770a9e`,
  596,219 bytes, sha256
  `4e10bfc983d3307cb08c54c4dbaab4d020da6b380dc92977501a14bfded53cae`,
  verified on the downloaded bytes). `netgen -batch` with no command
  prints `Netgen 1.5.334 compiled on ...`. The installed wrapper
  `bin/netgen` is 2,340 bytes, sha256
  `90261df7d1cfd6c1bd179743f2ae2ba4b644aa2f6832734c06373bfc18f606b2`;
  the engine `lib/netgen/tcl/tclnetgen.so` is 1,320,072 bytes, sha256
  `403444539a832306c7c01c739d7454c43eabff4fbdca69eb07dbecbd7cd7dfd5`;
  the wish stand-in `lib/netgen/tcl/netgenexec` is 20,000 bytes,
  sha256 `9c6d0367e053b4df3445a31d2ef9f13ef0343e57d8722ec793808658f84ab4a9`.
- Build procedure (upstream `README` autoconf build, adapted to an
  isolated prefix, verbatim in the manifest): the tarball is fetched
  from the GitHub API tarball endpoint — the codeload endpoint returns
  404 through this VM's proxy — and sha256-verified before extraction.
  The build is a plain autoconf build (`./configure
  --prefix=$PREFIX; make; make install`) into `$PREFIX` only (default
  `$HOME/.cache/textlayout-netgen`): no apt, no sudo, no system
  paths, no `/tmp` (this VM's `/tmp` is a 512 MB tmpfs). The smoke
  test runs headless with `netgen -batch lvs ...` and needs no X
  server (`-batch` implies noconsole mode and exits after the
  command). Host prerequisites are checked by the script's step 0
  (curl, sha256sum, tar, gcc, make, m4, tclsh, plus tcl.h /
  tclConfig.sh); no installer is attempted. The install was verified
  end-to-end twice: a fresh install into a test prefix
  (`$HOME/.cache/textlayout-netgen-test`, exit 0, 1,670,224 bytes)
  and the canonical install with the default prefix (exit 0,
  1,670,183 bytes). The repeat build's binaries differ in bytes only
  because the longer prefix path is baked into them; a rebuild into
  the same prefix reproduces the canonical hashes byte-for-byte.
- License: **GPL-1.0-or-later** — verified from the upstream tree:
  every source file carries the header "This program is free
  software; you can redistribute it and/or modify it under the terms
  of the GNU General Public License as published by the Free Software
  Foundation (any version)", and the shipped `Copying` file is the
  GPL version 1 text (February 1989). The GitHub license field
  reports NOASSERTION — a detection failure, since the tree has no
  file named `LICENSE` (the #055 Xschem precedent: the license file
  governs, not the GitHub field). This is an OSI-approved
  open-source licence — no #056-style freeware flag is needed.
  Compatibility verdict for **this integration pattern only**,
  following the #014 FastHenry2 / #039 Gmsh / #040 OpenCASCADE /
  #042 PSCAN2 / #043 WRspice / #060 GnuCAP analyses: the repository
  ships no Netgen code; the adapter only writes SPICE inputs,
  invokes the user-installed binary as a subprocess, and parses the
  log/JSON it writes; and the manifest installs the upstream commit
  tarball from the upstream channel for local use only. The licence
  imposes no duty on this pattern (a subprocess boundary, no shared
  address space, no header inclusion, no distribution of Netgen
  code); anyone who later redistributes Netgen itself must retain
  the license.
  `docs/simulators/licenses.md` gains a Netgen row with this item.
- The pre-existing inventory probe spec for this target was checked
  and is **incomplete** (the #037/#040/#041/#042/#044/#052/#054/#055/
  #056/#060/#061/#063 class of error): it was a bare
  `executables=("netgen",)` entry with no install note. The
  executables and env var (`TEXTLAYOUT_NETGEN`) were already
  correct; it is corrected by adding the install note naming the
  manifest and the adapter. See the probe section below.

## Relation to the repository's existing surfaces

The repository already has related surfaces, and this item touches
none of their code:

- `src/textlayout/solvers/magic_adapter.py` (#063),
  `src/textlayout/solvers/openroad_adapter.py` (#061) and the SPICE
  adapters (`ngspice_adapter.py` #051, `xyce_adapter.py` #052,
  `spice_opus_adapter.py` #056, `ahkab_adapter.py` #057,
  `pycircuit_adapter.py` #058, `gnucap_adapter.py` #060) — typed
  adapters for layout-adjacent and simulation tools. Netgen is none
  of those: Magic extracts a netlist, OpenROAD places one, and the
  SPICE adapters simulate one — none of them compares two netlists
  for LVS. Netgen's adapter parses netgen's own stdout, comp log
  and comp JSON with stdlib-only parsers, not a simulation output.
- There is no `src/textlayout/simulation/netgen.py` and no
  `scripts/install_netgen.py` detection script; the manifest
  (`docs/integrations/plugins/064-netgen.json`) is the install record
  for this item.

## Five facts found during this item

1. **Netgen returns exit code 0 even on a mismatch.** The
   missing-NMOS control exits 0 while reporting "Netlists do not
   match." — so the adapter never trusts the exit code alone; the
   verdict is always parsed from the output, and a run with no
   verdict at all (e.g. an unreadable netlist) is a failed run.
2. **The comp log is a two-column table, not the stdout
   sentences.** Stdout says "Circuit 1 contains 2 devices, Circuit
   2 contains 2 devices."; the log says "Number of devices: 2 |
   Number of devices: 2" (with a `**Mismatch**` suffix on a
   mismatch) and "Netlists match uniquely." / "Netlists do not
   match." — so the log gets its own strict parser, and the log
   gate cross-checks the stdout counts.
3. **Device properties are NOT compared by default.** A W=2u vs
   W=3u PMOS still reports "Circuits match uniquely." — property
   comparison is opt-in via a setup file's `property` commands, so
   the probe deliberately claims topology-plus-class LVS only
   (`nosetup`), and property comparison is in `remaining_scope`.
4. **The mismatch localises precisely, in JSON.** Deleting the NMOS
   yields `badelements: [[["nmos:2", [...]]], [["(no matching
   instance)", ...]]]` and `badnets` naming out/in/gnd on the
   circuit-1 side (each missing its nmos fanout), with gnd having
   "(no matching net)" on the circuit-2 side; the log agrees
   ("Instance: nmos:2 | (no matching instance)", "Net: gnd | (no
   matching net)"). The JSON is parsed structurally, never by
   scanning for bare numbers, so a name such as `nmos:2` is never
   mistaken for a count.
5. **The tree ships a stale checked-in Makefile.** A bare `make`
   in the extracted tree reports "Nothing to be done" without
   configuring anything, so the install script runs `./configure`
   unconditionally (a Makefile alone does not mean the tree is
   configured). The codeload tarball endpoint is unusable from this
   VM (404 through the proxy); the API tarball endpoint works and
   its bytes verify against the recorded sha256.

## Adapter

`src/textlayout/solvers/netgen_adapter.py` implements the
`SolverAdapter` protocol. `prepare` writes the fixed input set
(`inv_a.spice`, `inv_b.spice` and its typed input record
`netgen_smoke_input.json`); `execute` discovers the pinned binary
(`TEXTLAYOUT_NETGEN` — an explicit path, a `PATH` name, or an
install-prefix directory — then `netgen` on `PATH`, then the
repository `.tools` tree and every `$HOME/.cache/textlayout-*`
directory), verifies the version with the `-batch` probe (expecting
`1.5.334`), runs `[netgen, "-batch", "lvs", "inv_a.spice inv",
"inv_b.spice inv", "nosetup", "comp_match.out", "-json"]` through
the shared `run_subprocess` helper (stdout/stderr retained; the comp
log and comp JSON it writes are the parse inputs), parses all three
with stdlib only (stdout: count lines + verdict + `LVS Done.`
marker; log: two-column table rows; JSON: structural walk of device
[class, count] pairs, nets, pins, bad-net / bad-element nested
lists), and writes the run record (`netgen_run.json`). Missing
binary returns `SKIPPED_SOLVER_ABSENT`, never a fake pass. The
assessment (`assess_netgen_run`) recomputes every gate from the
recorded quantities (stdout/log/JSON counts, class maps, pin lists,
bad-net / bad-element counts) and requires the recorded gate flags
to agree, so a tampered count, class map, pin list, log count, or
gate flag assesses as failed. Verification itself is routed through
the shared evidence contract
(`textlayout.evidence.contract.QuantityEvidence`): `verify()`
promotes a run to `PHYSICS_VERIFIED` only when the contract
accepts a record carrying a finite extracted device count, an
in-tolerance target comparison, and existing non-empty solver
output on disk — a hand-built result carrying only
`all_gates_pass: true`, or a run whose comp JSON was deleted
afterwards, does not verify. `execute()` also removes any stale
stdout/stderr, comp log, comp JSON, and run record before launching,
so a re-run never re-promotes the previous run's output; resolves
the output directory and the executable to absolute paths without
resolving symlinks (the #056 lesson) before launching (a relative
output directory, a bare `netgen` name on `PATH`, or an
install-prefix directory all resolve correctly); and hashes the
resolved executable path plus the engine files under its prefix
(wrapper, `netgenexec`, `tclnetgen.so`).

## Execute and inspect

Primary run (2026-12-04, Linux, isolated install): exit code 0,
runtime 0.034 s, stdout 1,042 bytes, sha256
`e73d6d81a4d709b9036c3ed5d9058a6515ec1b629e0319b55fd9a4619aff0c6a`,
comp log 1,412 bytes, sha256
`a4457513b4b364a15649c64a8d363b7c61f4559cac01d739da5c3e49e2f056ad`,
comp JSON 438 bytes, sha256
`a4e99ada466ed144c3d839dc2220bbd72a312808c87791c8b5575b0dd24a8fd4`,
stderr 56 bytes (netgen's "No setup file specified. Continuing
without a setup." notice). LVS: 2 devices and 4 nets in both
circuits, classes pmos 1 / nmos 1, pins out/in/vdd/gnd, no bad nets
or bad elements, verdict "Circuits match uniquely.". All 8 gates
pass (return code 0; stdout verdict + `LVS Done.`; stdout counts
2/2 devices, 4/4 nets; log counts match stdout; JSON counts match
stdout; JSON classes pmos 1 / nmos 1; JSON pins out/in/vdd/gnd;
JSON no bad nets or bad elements). A repeat run from the
repeat-prefix binary reproduces every number; the comp log and comp
JSON are byte-identical, and the stdout differs only in netgen's
own build-timestamp line ("Netgen 1.5.334 compiled on ..."),
because the two prefixes were built minutes apart. The retained
stdout/log/JSON were independently re-read from disk (fresh
standalone parsers, 17 checks, all pass) and agree with the run
record and with the predeclared truth within the gates.

Three comparisons were made, and their status is stated explicitly.
**Predeclared first-principles truth:** the device/net counts,
classes and pins are first principles from the fixed inverter
netlist (two MOSFET lines; four subcircuit ports). **Netgen's own
verdict and a non-vacuous control:** the match verdict is compared
against netgen's own stdout and log lines for two byte-identical
files, and the gates are proved non-vacuous by a control run (the
NMOS deleted: "Netlists do not match.", 2 vs 1 devices, 4 vs 3
nets, unmatched instance `nmos:2`, gnd with no matching net).
**Garbage-input control:** an unreadable circuit 2 ("Cannot find
cell inv in file inv_b.spice", no verdict, no comp output) makes
the adapter report failed, never a match. There is no second-engine
cross-check: no other completed item compares two netlists, so
there is nothing independent to cross against; the independent
stdout/log/JSON re-read is the second measurement.

## Probe

`textlayout doctor` before install: `MISSING` ("not located on
PATH, .tools, or $HOME/.cache/textlayout-*"), reproduced through
the shared probe machinery under a neutralized environment (no
`netgen` on `PATH`, no `TEXTLAYOUT_NETGEN`, clean cache roots:
discovery returns `None`, version `None`, available `False`).
After install: `FOUND` (executable
`/home/hatch/.cache/textlayout-netgen/bin/netgen`; the probe's
`version` field is `None` by design — it records a version only
for importable Python modules, and Netgen is an external binary;
the pinned version is read from the binary's `-batch` probe by
the adapter's `netgen_version()` / `netgen_available()`). The probe
spec was checked against the real install (executables and env var
correct; install note missing) and corrected. Verified in
`docs/progress/evidence/2026-12-04-063551/netgen-probe.json`.

## Acceptance record and remaining scope

- Scope: inverter LVS probe only, pinned Netgen `1.5.334` (source
  commit `676cca3747e60f730557f7037675ec7909770a9e`, tarball 596,219
  bytes, sha256
  `4e10bfc983d3307cb08c54c4dbaab4d020da6b380dc92977501a14bfded53cae`,
  GPL-1.0-or-later) built from source into an isolated prefix
  (`$HOME/.cache/textlayout-netgen`, autoconf build, no system
  install) run headless (`netgen -batch lvs ... nosetup ...
  -json`) on the fixed `inv` cell (1 PMOS + 1 NMOS, ports
  in/out/vdd/gnd); stdout/log/JSON re-read independently: 2 devices
  and 4 nets in both circuits, classes pmos 1 / nmos 1, pins
  out/in/vdd/gnd, no bad nets or bad elements, verdict "Circuits
  match uniquely." (control: NMOS deleted fails with 2 vs 1
  devices, 4 vs 3 nets, unmatched instance `nmos:2`, gnd with no
  matching net); all 8 gates pass; repeat run reproduces every
  number (comp log/JSON byte-identical; stdout differs only in the
  build-timestamp line); no hierarchical LVS, property comparison,
  Verilog, GUI, or full-toolkit claim. On Linux (Ubuntu 24.04.5 LTS,
  kernel 7.0.0-44-generic, x86_64, 4 CPUs, system Python 3.12.3;
  isolated install under `$HOME/.cache/textlayout-netgen`, repeat
  install into a second prefix with the same commit).
- Evidence: `docs/progress/evidence/2026-12-04-063551/`
  (`netgen_run.json`, `netgen_run_repeat.json`,
  `netgen-reference-comparison.json`, `netgen-platform-run.json`,
  `netgen-probe.json`, `netgen-install.json`,
  `netgen-independent-reread.json`, `netgen-mismatch-control.json`,
  `netgen-garbage-control.json`, `netgen_smoke_input.json`,
  `netgen_smoke_case.json`, `inv_a.spice`, `inv_b.spice`,
  `inv_bad.spice`, `install_netgen.sh`, `install_netgen.log`,
  `install_netgen_repeat.log`, `netgen.stdout.txt`,
  `netgen_repeat.stdout.txt`, `netgen.stderr.txt`,
  `netgen_repeat.stderr.txt`, `comp_match.out`, `comp_match.json`,
  `comp_match_repeat.out`, `comp_match_repeat.json`, `comp_bad.out`,
  `comp_bad.json`).
- Remaining scope:
  - Device-property comparison via a setup file (only
    topology-plus-class LVS with `nosetup` is covered; W/L are not
    compared by default)
  - Hierarchical LVS and subcircuit equivalence (`equate classes`)
  - Verilog netlists (only SPICE is covered)
  - The Netgen GUI (batch mode only here)
  - Windows adapter execution (no upstream build verified)
  - macOS adapter execution (no upstream build verified)
  - A CI job that installs Netgen from the manifest so the live test
    executes in CI (it currently skips in every CI job, which
    installs from the lockfile)
