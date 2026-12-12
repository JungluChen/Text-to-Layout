# #062 Yosys — source, licence, and probe review

**Pillar 7:** Physical Design, Routing & VLSI Signoff.
**Status:** integrated for the bounded probe below; see
`docs/integrations/completed.json` entry `62` and the evidence pack
`docs/progress/evidence/2026-12-12-033000/`.

## Upstream review (checked 2026-12-12 via the GitHub API)

- Repository: https://github.com/YosysHQ/yosys (not archived, default
  branch `main`).
- Licence: **ISC** (GitHub licence field and the upstream `COPYING`
  file agree). The conda-forge package metadata lists the bundled
  components' licences as `ISC AND MIT AND BSD-2-Clause AND
  BSD-3-Clause AND Zlib AND bzip2-1.0.6 AND LicenseRef-ABC AND
  LicenseRef-Public-Domain`; attribution is recorded in
  `THIRD_PARTY_NOTICES.md` (generated from
  `external_tools/registry.toml`). Yosys is invoked only as an
  external process; no source or binary is vendored, linked, or
  redistributed.
- Pinned release: **v0.71**, published 2026-11-12, annotated tag
  object `3d96f11b75d8cb521128f55ae9baf6f945837b02` pointing at tag
  commit `b4c586fd37d0ec61bb38fc1a85fd6a2fde48fcd1`.
- Note: #066 SiliconCompiler previously *drove* a source-built Yosys
  0.71 (that exact tag commit) as one stage of its flow. That item
  covers SiliconCompiler; this item is the typed Yosys adapter with
  its own synthesis probe, and it uses a different, reproducible
  install (below) rather than the SiliconCompiler prefix. The
  adapter's discovery deliberately ignores other tools' cache
  prefixes so a neighbouring install cannot silently satisfy it.

## Install (on-demand, isolated, no apt)

The manifest `docs/integrations/plugins/062-yosys.json` carries the
full install script. Summary:

- micromamba 2.10.0-0 (official `mamba-org/micromamba-releases`
  linux-64 binary, 19,028,608 bytes) is downloaded to
  `$HOME/.cache/textlayout-tools/bin/` and sha256-verified against
  the release digest
  `701f39c06f8e6a670a0e186c8479b9e5c0502a2f0cda6cef65d83bdd2875e8bd`.
- It creates `$HOME/.cache/textlayout-yosys` from conda-forge with
  the exact pin `yosys=0.71=py312h51a3fdd_2`. The package archive
  `yosys-0.71-py312h51a3fdd_2.conda` (23,905,382 bytes, sha256
  `54f9e7007c813eea0d1e3086d1d75b3a23e003d66b7f63a8a7a7fe9d8bf77c13`)
  is verified by micromamba during the transaction; the script
  re-checks the sha256 recorded in
  `conda-meta/yosys-0.71-py312h51a3fdd_2.json` afterwards.
- No apt, no sudo, no system paths modified. Prefix size
  430,615,664 bytes; `bin/yosys` is 34,491,912 bytes, sha256
  `56a668de0456e3b9a633e666e29879f9680575d22be73c9d24a3fe40c95b8c26`.
- The binary reports `Yosys 0.71+ (git sha1 f99e90aa6-dirty, ...)`
  with a conda-forge feedstock suffix. That build identity is **not**
  the upstream v0.71 tag commit; both identities are recorded in the
  evidence and never conflated. The adapter gates on the reported
  version `0.71`, not on the build hash.
- Repeatability: the manifest script was re-run into
  `$HOME/.cache/textlayout-yosys-repeat`. Same version output;
  binary bytes differ (conda prefix relinking, repeat sha256
  `0d879cbbdb2468240e73e92179780fb127b62f95a054b192fe1acd7414bb21c8`);
  the probe `netlist.json` is byte-identical
  (sha256 `05b40af7474479baaf5e33e03c2f0ff0be54b8d244ccfd1039f2104aeda60c58`).

## Probe and independent anchor

Adapter: `src/textlayout/solvers/yosys_adapter.py`
(`YosysAdapter`, satisfying `SolverAdapter`; core imports never touch
Yosys, absence returns `SKIPPED_SOLVER_ABSENT`). Doctor probe:
`_spec(62, executables=("yosys",), env_var="TEXTLAYOUT_YOSYS")` in
`src/textlayout/integrations/inventory.py` — `MISSING` before
install, `FOUND` after.

Fixed case: 4-bit adder RTL (`assign s = a + b;`, 5-bit sum),
`synth -top adder4 -flatten`, `abc -g AND,XOR`, `opt_clean`,
`write_json netlist.json`, `write_verilog -noattr netlist.v`.

Independent readback (stdlib evaluator in the adapter, not Yosys
stdout): the JSON netlist has 26 cells (`$_AND_` 10, `$_NOT_` 9,
`$_XOR_` 7) and is simulated over **all 256** input combinations.
Every row equals the integer sum `a + b`: **256/256 matching,
0 mismatches, error 0%** (gate: zero mismatches; evidence tolerance
0.1% is below one row, so only a perfect table passes).
Non-vacuity control: the same netlist evaluated against subtraction
(`a - b` mod 32) mismatches on **240/256** rows, and the test suite
tampers with a netlist cell to show the assessment rejects it.

Evidence pack: `docs/progress/evidence/2026-12-12-033000/`
(`run_yosys_probe.py` regenerates it from the pinned install;
`yosys-verify.py` re-checks the retained pack without Yosys).

## Platform

Verified on Linux x86_64 only (kernel 7.0.0-56-generic, Python
3.12.3). macOS and Windows were **not** run and are listed in
`remaining_scope`, together with sequential logic, technology
mapping, formal verification, SystemVerilog/VHDL frontends, and a CI
job that installs Yosys from the manifest (the live test currently
skips in CI).

Registry note: `external_tools/registry.toml` records the upstream
source archive (`archive/b4c586fd….tar.gz`, 3,810,222 bytes, sha256
`ed9e4778250a2946f7e1c198d36ad9c41a384dea67094eaeb0e3ed98e09b4997`)
as the pinned source identity; the installed artifact is the
conda-forge package above, whose hash is pinned in the manifest and
evidence. The registry test requires the archive URL to end with
`<pinned_commit>.tar.gz`.
