# Pyverilog acceptance work — checklist entry 083

**Document class: MANUAL_DOCUMENTATION.** This page records the source,
licence, and version review plus the executed probe for checklist item
083 (Pyverilog, pillar 9: Interoperability, Standards & Tool Bridges).
It is the `source_license_evidence` named in
`docs/integrations/completed.json`; the executed numbers live in the
evidence bundle under `docs/progress/evidence/2026-12-12-123934/`.

## Pinned source and scope

- Upstream: <https://github.com/PyHDI/Pyverilog> (the catalog
  `source_hint` `PyHDI/Pyverilog` is correct; the organisation was
  renamed and the old path redirects).
- Licence: Apache-2.0 (GitHub API `license.spdx_id`, the sdist
  `PKG-INFO` `License: Apache License 2.0`, and the bundled
  `LICENSE` file). Copyright holder: Shinya Takamaeda-Yamazaki and
  Contributors (2013–). Apache-2.0 is compatible with this MIT
  repository; no Pyverilog code is vendored either way.
- Pinned version: **1.3.0**, the latest release at review time
  (GitHub release `1.3.0`, published 2020-12-30; the tag points
  directly at commit `5a784301717786dc8901dd35519b03402ccd7d83`;
  upstream `develop` last pushed 2024-06-15 with no newer release).
  There is no pin-vs-latest gap.
- Install artifact: PyPI carries only the sdist for this release
  (no wheel): `pyverilog-1.3.0.tar.gz` (136,389 bytes, sha256
  `59d93e9004ebe9e713e2fd6a9784a09e2d6b3c098091fd367795eb20329ae4a8`),
  verified against PyPI metadata and the downloaded file. Runtime
  dependencies per the sdist metadata: `ply>=3.4`, `Jinja2>=2.10`
  (installed freeze: ply 3.11, Jinja2 3.1.6, MarkupSafe 3.0.4).
- Isolated install: pip into `$HOME/.cache/textlayout-pyverilog/venv`
  (TMPDIR under the same prefix; `/tmp` is a 512M tmpfs); pip builds
  the wheel locally from the hash-verified sdist. The freeze is in
  `docs/progress/evidence/2026-12-12-123934/pyverilog-install.json`.
  No system paths were modified and no Pyverilog code is vendored.
- Attribution: `external_tools/registry.toml` (id `pyverilog`) and
  the generated `THIRD_PARTY_NOTICES.md`.
- Probe registration: `src/textlayout/integrations/inventory.py`
  `_spec(83, modules=("pyverilog",))` — a python-only probe; doctor
  reports `MISSING` before install and `FOUND` after. The plugin
  manifest is `docs/integrations/plugins/083-pyverilog.json`.

Scope is one deterministic parse surface: the fixed `notch_probe`
module (parameters `F0_MHZ=6000`, `Q_FACTOR=10000`, `WIDTH=8`,
`DEPTH_PERMILLE=990`; localparam `MAX_COUNT=255`; ports `clk`,
`rst_n`, `data_in` in and `data_out`, `valid` out; one continuous
assign; two always blocks) is parsed with
`pyverilog.vparser.parser.VerilogParser`, and the adapter extracts
the module name, parameter/localparam values, port names and
directions, and the full AST census (108 nodes, exact per-type
counts). From the *parsed* parameters it derives the resonator
anchor f0 = 6.0 GHz, bandwidth f0/Q = 0.6 MHz, and the Lorentzian
notch S21 at f0 and at f0 + bandwidth/2; an independent stdlib
re-reader recomputes the same numbers from the retained `.v` source
with a regular-expression parameter extraction, never importing
Pyverilog.

## Facts found during this item

1. Pyverilog's high-level `parse()` entry point always runs its
   preprocessor, which shells out to `iverilog` (not installed
   here) even when the source has no directives. The probe
   therefore calls `VerilogParser` directly on source text; the
   fixed source uses no `` `define``/`` `include`` directives, so
   nothing is lost, and no `iverilog` install is claimed. The
   preprocessor path is in `remaining_scope`.
2. PLY writes its LALR tables (`parsetab.py`, ~217 KB, and
   `parser.out`, ~2.2 MB) into the parser's `outputdir`, defaulting
   to the caller's working directory, and warns about 183
   shift/reduce conflicts on first table generation. The adapter
   passes a temporary directory as `outputdir`, so a probe run
   never pollutes the working directory or the evidence bundle.
   Table generation is also why a parse takes ~1.4–1.7 s.
3. `10*log10(1 - 0.99)` is −19.999999999999996, not −20.0, in
   float64. The S21 gate is therefore "within 1e-12 dB of the
   analytic value" (observed error exactly 0.0, because both sides
   evaluate the same float64 formula from the same parsed
   integers), and the −20 dB depth is stated as the nominal value.
4. PyPI has no wheel for pyverilog 1.3.0, so the pinned install
   builds from the sdist; the sdist sha256 is the integrity anchor
   recorded in the manifest, registry, and lock file.
5. The shared evidence contract requires a positive tolerance, so
   the exact-integer f0 evidence states tolerance 1e-9 % with error
   exactly 0.

## Adapter

`src/textlayout/solvers/pyverilog_adapter.py` implements the
`SolverAdapter` protocol with lazy import: importing the adapter
never imports `pyverilog`, and the core works with the plugin absent
(`SKIPPED_SOLVER_ABSENT`). Discovery order is explicit path,
`TEXTLAYOUT_PYVERILOG`, then the importable `pyverilog` package; the
selected installation is the one that executes.

`execute` parses the fixed source, extracts the AST facts, derives
the anchor quantities from the parsed parameters, and judges 12
gates (version, module name, exact parameters/localparams,
`MAX_COUNT == 2**WIDTH - 1`, exact ports, 108-node count, exact
node-type census, source sha256, both S21 anchors within 1e-12 dB,
assign/always counts). The run record (`pyverilog_run.json`) carries
every extracted fact, so `assess_pyverilog_run` recomputes all gates
and rejects a tampered flag, parameter, count, or S21 value.
`verify` additionally re-reads the retained Verilog source and
checks its sha256 and exact text, so a deleted or replaced source
cannot mint `PHYSICS_VERIFIED`.

## Executed evidence (2026-12-12, Linux x86_64, Python 3.12.3)

Evidence bundle: `docs/progress/evidence/2026-12-12-123934/`
(canonical + repeat run records, retained Verilog source, smoke
input, install record, reference comparison, platform record,
negative controls, stdout/stderr summaries, the probe runner, and
the independent `pyverilog-verify.py` re-reader).

- AST: **108 nodes**, exact per-type census (18 Identifier,
  17 IntConst, 9 Rvalue, 6 Decl, 5 Ioport, 5 Width, 5 Minus,
  4 Parameter, 4 Wire, 4 Lvalue, 3 Input, 3 Sens, 3
  NonblockingSubstitution, 2 Output, 2 Reg, 2 Always, 2 SensList,
  2 Block, 2 Plus, and 1 each of Source, Description, ModuleDef,
  Paramlist, Portlist, Localparam, Assign, Eq, IfStatement, Ulnot).
- Parameters exact: F0_MHZ=6000, Q_FACTOR=10000, WIDTH=8,
  DEPTH_PERMILLE=990; MAX_COUNT=255 = 2^8 − 1; five ports exact.
- Anchor: f0 = **6.0 GHz**, bandwidth = **0.6 MHz**,
  S21(f0) = **−19.999999999999996 dB**,
  S21(f0 + bandwidth/2) = **−2.9670862188107043 dB**; max abs error
  vs the analytic recomputation **exactly 0.0 dB**.
- Retained source 632 bytes, sha256
  `91c9e8980a957cf8eb479cf380079083b431645e51176e6225cf2f0b9444011a`;
  all 12 gates pass; repeat run reproduces every number exactly.
- Runtime 1.66 s canonical (adapter execute, dominated by PLY LALR
  table generation), peak RSS 47.85 MB for the harness process.
- Seven negative controls rejected: tampered gate flag, tampered
  F0_MHZ parameter, tampered AST node count, tampered node-type
  count, tampered S21 value, tampered source sha256, truncated
  source.
- Independent re-read (`pyverilog-verify.py`, stdlib only): all
  15 checks pass.

Platforms actually run: Linux (Ubuntu 24.04.5 LTS, x86_64) only.
macOS and Windows adapter execution is in `remaining_scope`, not
claimed.

## Remaining scope

- The iverilog-backed preprocessor (`` `define``/`` `include``/
  `` `ifdef`` expansion via `pyverilog.vparser.preprocessor`) and
  any iverilog install.
- Dataflow and controlflow analysis (`pyverilog.dataflow` /
  `pyverilog.controlflow`) and AST/dataflow code generation.
- SystemVerilog constructs, multi-module designs,
  hierarchy/instantiation, and generate blocks beyond the fixed
  single-module source.
- Verilog sources beyond the fixed `notch_probe` module (other
  parameter/port shapes, signed/real types, UDPs, specify blocks).
- macOS and Windows adapter execution.
- A CI job that installs Pyverilog 1.3.0 from the manifest (the
  live test skips in CI because the test job installs no extras).
