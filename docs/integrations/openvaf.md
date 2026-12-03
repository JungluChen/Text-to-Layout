# OpenVAF acceptance work — checklist entry 054

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the two-compact-model Verilog-A
compile-and-load probe only.** The supported operation is a run
of the pinned OpenVAF-reloaded v24.0.2mob (a Verilog-A compiler)
on two fixed Verilog-A compact models, compiled to OSDI 0.4
shared libraries and loaded by the pinned ngspice 47 (#051's
engine) for a DC sweep: a linear resistor `resva`
(`I(p,n) <+ V(p,n)/r`, `r = 1000` ohm, DC 0–5 V in 0.5 V steps,
11 points) and a Shockley diode `diodeva`
(`I <+ is*(exp(V/(n*vt))-1)`, `is = 1e-14` A, `n = 1`,
`vt = \`P_K * $temperature / \`P_Q` from the bundled
`constants.vams`, DC 0–0.7 V in 0.05 V steps, 15 points, with
tightened ngspice tolerances). The resistor currents are compared
against the exact Ohm's law `I = V/R` and the diode currents
against the Shockley equation with the thermal voltage the
compiled model itself uses (NIST1998 `vt =
0.025864952917090102` V at `T = 300.15` K; see the constants
finding below). The primary quantity is the resistor `|I|` at
2.5 V against the exact 2.5 mA. No BSIM/PSP/HICUM or other CMC
compact model, no AC/transient/noise analysis, no behavioural
Verilog-AMS model, no OSDI 0.5 model, no Xyce load, and no
full-toolkit claim is covered.

## Pinned source and scope

Upstream is OpenVAF, the open-source Verilog-A compiler — the
catalog `source_hint` (`pascogroup/OpenVAF`) is **wrong on the
owner**: the GitHub API returns 404 for `pascogroup/OpenVAF`.
The maintained upstream is the community revival
`OpenVAF/OpenVAF-Reloaded` ("OpenVAF revived by community",
default branch `mob`, last push 2026-12-02). The original
upstream `pascalkuthe/OpenVAF` stopped development in December
2023 (last push 2024-08-20); its binary was named `openvaf`,
while the revived binary is `openvaf-r`. Pillar 6 (Analog /
Mixed-Signal SPICE). OpenVAF is therefore an independent
upstream project in its own right — not ngspice (#051, a
simulator engine), not Xyce (#052, a different engine), and not
PySpice (#053, the Python layer that drives a simulator): it is
the **compiler** that turns Verilog-A source into an OSDI
shared library a simulator can load. This adapter drives
OpenVAF's own capability — compile a `.va` file to a `.osdi`
file — on the two-model probe above, and uses ngspice only to
**load** the compiled models and read back the DC sweeps. The
exact numbers are the point: resistor worst relative error
1.927470528863119e-16 (at 4.5 V), `|I|` at 2.5 V = 0.0025 A
exactly against the exact 0.0025 A (relative error 0.0); diode
worst relative error 2.1415834156123917e-15 (at 0.7 V), values
2.4855573291413817e-06 / 0.00011871580548069877 /
0.0056701337166291665 A at 0.5/0.6/0.7 V against the NIST1998
Shockley exacts 2.485557329141381e-06 / 0.00011871580548069885 /
0.005670133716629154 A (relative errors 3.4078189922374563e-16 /
6.849565026927545e-16 / 2.1415834156123917e-15). All 6 gates pass
at 1e-6 relative. The repeat run (same install, second
directory) reproduces the results JSON byte-for-byte (2,029
bytes, sha256
`b31542a1f6d88b992177d2b546fc3ee81c6ec39693942bb388863c21f24e9214`)
and both `.osdi` files byte-for-byte; the two raw files differ
only in their `Date:` header line. The errors sit at float64
noise, as in ngspice #051.

- Canonical upstream: `https://github.com/OpenVAF/OpenVAF-Reloaded`
- Original upstream: `https://github.com/pascalkuthe/OpenVAF`
  (development stopped December 2023; binary `openvaf`).
- License: **GPL-3.0** (the bundled `LICENSE` file, 35,068
  bytes, is the GPLv3 text; the GitHub repository license field
  reports GPL-3.0; the README states GPL-3.0). Note the
  `copyright/` directory also holds an MIT licence for
  rustc-derived code (`LICENSE_MIT`); the compiler binary
  itself is GPL-3.0. (The GitHub `/license` endpoint oddly
  reports `spdx_id: null` for this repository — a detection
  quirk, not a different licence; the file text and the
  repository field agree on GPL-3.0.) The adapter never
  imports, links, or vendors OpenVAF: it invokes the external
  `openvaf-r` binary as a subprocess, so the copyleft reaches
  OpenVAF itself and not the MIT-licensed core. See
  `docs/simulators/licenses.md`.
- Pinned release: **v24.0.2mob** (published 2026-08-25; the
  latest release — the only other release is v24.0.1mob,
  2026-06-29; there is no v24.0.3mob). Tag commit
  `fdf2522b70f42793f64b1c72f0195c96dea0cc19`. The untagged
  `mob` tip `de3a3905fcbe591dc413b42909b1010cb68b40ec`
  (2026-12-02) is newer but unreleased — the pin is the
  release, and the gap is recorded here.
- Release tarball:
  `openvaf-r-v24.0.2mob-linux-x86_64.tar.gz`, 26,226,644 bytes,
  sha256
  `b12b7b1726d103e18c2588c3a1f91f8475cf03df8a3bde14d919797d221e3110`.
  Upstream publishes **no SHA256SUMS file** (the URL returns
  404), so the pin is the tag + the observed tarball sha256.
- Installed binary: `openvaf-r`, 110,161,208 bytes, sha256
  `ca1037be094cbfecb1249a1f220c9c390bc265015dd177ec27800ed365d6ef3a`.
  `openvaf-r --version` prints `OpenVAF-reloaded unknown` and
  exits 0 — there is no version string to probe, so the
  **sha256 is the binary's identity** and the adapter verifies
  it on every run. (Older binaries are also mirrored at
  `https://fides.fe.uni-lj.si/openvaf/download/`; the GitHub
  release tarball was used instead.)
- Install: the manifest
  `docs/integrations/plugins/054-openvaf.json` carries the
  verbatim install script (`install_openvaf.sh`, also in the
  evidence pack), which downloads the pinned tarball into the
  isolated prefix `$HOME/.cache/textlayout-openvaf/` and checks
  the binary sha256. Host prerequisite, installed by the
  script's step 0 and re-checked on every run: `libLLVM.so.18.1`
  (`libllvm18` 1:18.1.3-1ubuntu1 on Ubuntu 24.04.5 LTS; the VM
  had only libLLVM 17 and 20.1). The script re-runs idempotently
  (tarball OK, binary OK, `--version` OK) and uses
  `tar --no-same-owner` (the unprivileged user namespace
  rejects chown otherwise).
- Probe: the existing spec in
  `src/textlayout/integrations/inventory.py` line 187 was
  **wrong** — `executables=("openvaf",)` — and reported MISSING
  even with the install present, because no OpenVAF release
  ships an executable named `openvaf` (the original binary was
  `openvaf`; the revived binary is `openvaf-r`). Corrected to
  `executables=("openvaf-r", "openvaf-r.exe")`,
  `env_var="TEXTLAYOUT_OPENVAF"`, note pointing at
  `docs/integrations/plugins/054-openvaf.json`. Doctor probe:
  MISSING before install, FOUND after, at
  `$HOME/.cache/textlayout-openvaf/bin/openvaf-r`.
- OSDI version: **0.4** — read directly from the produced
  `.osdi` during investigation (`OSDI_VERSION_MAJOR=0`,
  `MINOR=4`, `NUM_DESCRIPTORS=1`, `DESCRIPTOR_SIZE=360`). The
  upstream README table says ngspice 43 → 0.3, ngspice ≥44 →
  0.3 & 0.4, ngspice ≥48 → 0.3–0.5, so ngspice 47 accepts it.
  The adapter itself never dlopens a `.osdi` file (that would
  execute solver code); it proves the version indirectly
  through the successful `pre_osdi` load in ngspice 47. The
  ngspice netlists use the documented OSDI rules: `pre_osdi
  ./<model>.osdi` inside `.control`, instance names starting
  with `N` (`Nres`, `Ndio`), and `.model` names exactly the
  Verilog-A module names (`resva`, `diodeva` — avoiding
  built-in name clashes).
- Compiled outputs: `resva.osdi` 26,200 bytes, sha256
  `15e0160eed63a5ae2f06119de8692dc9256a8a7ed69266a50b39c69d6c746442`;
  `diodeva.osdi` 26,304 bytes, sha256
  `002c2c59163743c061f2049e99ac80112a68d6c859f6e52fdaab23dff1998995`.
  Compile takes ~0.47 s the first time (~0.12 s later) for the
  resistor and ~0.29 s for the diode.

## The NIST1998 thermal-voltage finding

The diode gate is judged against the Shockley equation with the
thermal voltage the compiled model itself uses, and that value
is **not** the exact-SI one. OpenVAF's bundled
`constants.vams` states it uses "NIST1998 values as in LRM 2.2
- 2.3 for backwards-compatibility": `P_K = 1.3806503e-23`,
`P_Q = 1.602176462e-19`, so at `T = 300.15` K (ngspice TEMP
27 C) `vt = 0.025864952917090102` V, against the exact-SI
`0.025864925786328753` V. The fitted vt from the run equals the
NIST1998 value to all 15 printed digits. Judged against the
exact-SI vt instead, the diode currents differ by up to
2.8387747128918626e-05 (at 0.7 V, growing linearly with V) —
an explained difference, recorded in
`openvaf-reference-comparison.json` as an explained difference
rather than a failure. The diode model requires **both**
`` `include "constants.vams" `` and
`` `include "disciplines.vams" `` — the first attempt without
`constants.vams` failed to compile (macro `` `P_K `` not
declared, exit code 65).

## The default-tolerance caveat

With ngspice's default `abstol=1e-12` A (no `.options` line),
the two lowest-current diode points (V = 0.05/0.10 V, currents
below 1e-12 A) deviate by up to 67% — a solver absolute-
tolerance effect, not a model error. The smoke netlist therefore
sets `.options abstol=1e-15 vntol=1e-9 reltol=1e-9 gmin=1e-15`
inside `.control` after `pre_osdi`; with those tolerances the
worst diode error is 2.14e-15. (ngspice reports source currents
with a negative sign, `i(V1) = -V/R`; the comparison uses the
magnitude.)

## Output format (as produced by the pinned install)

- `openvaf_smoke_input.json` (schema
  `textlayout.openvaf-probe-input.v1`): the probe case
  (resistor R, diode Is/n, sweep grids, targets, gates).
- `openvaf_probe_results.json` (schema
  `textlayout.openvaf-probe-results.v1`, 2,029 bytes, sha256
  `b31542a1f6d88b992177d2b546fc3ee81c6ec39693942bb388863c21f24e9214`):
  the two DC traces (`res` 11 points, `diode` 15 points),
  openvaf/ngspice versions, and the `.osdi`/source sha256s.
- `openvaf_run.json` (schema
  `textlayout.openvaf-probe-run.v1`): the run record — engine
  description, the four commands, input/output file hashes,
  point counts, gate thresholds, gate results, and
  `all_gates_pass`.
- `resva.osdi` / `diodeva.osdi`, `resva_dc.raw` (567 bytes,
  sha256
  `86ca897132680792d3affd7dba98beaf6f7b36ebf41b11630bf6fbd0c8cc26ff`)
  / `diodeva_dc.raw` (675 bytes, sha256
  `a30eeb4848f7e68949a57bb856122185d6f7d44bed857b752355e8ffae144d84`),
  the eight compile/run logs, the install script and log, and
  the independent re-read report
  (`openvaf-independent-reread.json`, 25 checks, all pass).
  The raw files are ngspice binary raw: ASCII header to
  `Binary:\n`, then little-endian float64 triples (sweep, node,
  source current; variables `v(v-sweep)`, `v(in)`, `i(v1)`),
  re-read from scratch with stdlib `struct` only.

## Cross-checks

The ngspice 47 load step is #051's engine, not this item's
claim: the resistor DC sweep is the same Ohm's-law truth #051's
RC probe uses for its own AC/transient checks, and the numbers
here (worst 1.9e-16) sit at the same float64 noise as #051's.
The OpenVAF claim is the compilation step itself — Verilog-A
source in, OSDI 0.4 shared library out — which no earlier item
covers. #052 Xyce and #053 PySpice do not compile Verilog-A
either; Xyce's Verilog-A support is via ADMS, a different
compiler, and is not covered here.
