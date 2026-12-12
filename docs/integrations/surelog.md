# #084 Surelog — source, licence, and probe review

**Pillar 9:** Interoperability, Standards & Tool Bridges.
**Status:** integrated for the bounded probe below; see
`docs/integrations/completed.json` entry `84` and the evidence pack
`docs/progress/evidence/2026-12-12-162100/`.

## Upstream review (checked 2026-12-12 via the GitHub API)

- Repository: https://github.com/chipsalliance/Surelog
  (not archived, default branch `master`, Apache-2.0).
- Licence: **Apache-2.0**. Surelog is invoked as a **separate
  external process** with file exchange (SystemVerilog in, UHDM
  database and elaboration log out); it is never linked into,
  vendored by, or redistributed with this repository. Attribution
  is in `THIRD_PARTY_NOTICES.md` (generated from
  `external_tools/registry.toml`).
- Version: `1.96` (upstream tag `v1.96`, commit
  `448c7fe960c56dc5293d9428a9b384e214f61bac`, 2026-12-09;
  `surelog --version` prints `VERSION: 1.96`). It pairs with #085
  UHDM, which reads the database Surelog writes; the conda package
  depends on the matching UHDM 1.96 build.

## Install (on-demand, isolated, no apt)

The manifest `docs/integrations/plugins/084-surelog.json` installs
the pinned conda-forge package with sha256-verified micromamba
2.10.0-0:

- `surelog 1.96 py312he23b093_0` (`.conda` 8,310,981 bytes, sha256
  `a49caf35…41e4`, verified against the conda-forge package
  metadata and the downloaded archive) plus `uhdm 1.96
  hacd6ef6_0` (sha256 `9c15d4e7…23d5`) and Python 3.12, into
  `$HOME/.cache/textlayout-surelog` only. No apt, no sudo, no
  system paths modified. Prefix 282,082,112 bytes;
  `bin/surelog` 57,224 bytes, sha256 `4ecedab3…f5f5`.
- A second-prefix repeat install
  (`$HOME/.cache/textlayout-surelog-repeat`) was verified
  2026-12-12: `VERSION: 1.96` with an identical `bin/surelog`
  sha256.

## Probe and independent anchor

Adapter: `src/textlayout/solvers/surelog_adapter.py`
(`SurelogAdapter`, satisfying `SolverAdapter`; absence returns
`SKIPPED_SOLVER_ABSENT`). Doctor probe:
`_spec(84, executables=("surelog",), env_var="TEXTLAYOUT_SURELOG")`
— `MISSING` before install, `FOUND` after.

Fixed case: a `leaf` adder module (parameterised `WIDTH=4`)
instantiated twice (`u_add1`, `u_add2`) under `top`, elaborated
with `surelog -parse -elabuhdm -top top probe.sv`.

Source count (independent of Surelog, recomputed from the source
text by `expected_from_source`): 2 module definitions, 1 top-level
module, **3 instances** (top + two leaves), **2 leaf instances**,
maximum depth **2**, zero error diagnostics. Surelog reports
exactly those numbers (`Nb instances: 3`, `Nb leaf instances: 2`,
`Max instance depth: 2`, `[ FATAL] : 0`, `[ SYNTAX] : 0`,
`[ ERROR] : 0`) and writes the UHDM database (20,584 bytes in the
evidence pack, sha256 `020cac23…6eb`; the hash embeds the source
path, so it is re-read and checked against the run record rather
than gated as a constant). Counts are exact integers — the
tolerance is zero. Non-vacuity control: a missing-comma design
exits 3 with `[ SYNTAX] : 3` and writes no UHDM database;
tampered-log tests also reject.

Evidence pack: `docs/progress/evidence/2026-12-12-162100/`
(`run_surelog_probe.py` regenerates it; `surelog-verify.py`
re-checks the retained pack without Surelog).

## Platform

Verified on Linux x86_64 only. macOS/Windows were **not** run and
are in `remaining_scope`, together with macros/packages/classes,
assertions/coverage, separate compilation, larger designs, and a
CI live-install job.
