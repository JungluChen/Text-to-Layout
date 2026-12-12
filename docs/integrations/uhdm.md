# #085 UHDM — source, licence, and probe review

**Pillar 9:** Interoperability, Standards & Tool Bridges.
**Status:** integrated for the bounded probe below; see
`docs/integrations/completed.json` entry `85` and the evidence pack
`docs/progress/evidence/2026-12-12-163000/`.

## Upstream review (checked 2026-12-12 via the GitHub API)

- Repository: https://github.com/chipsalliance/UHDM
  (not archived, default branch `master`, Apache-2.0).
- Licence: **Apache-2.0**. UHDM is used only through **separate
  external processes** with file exchange: a small C++ probe
  compiled against the installed headers/library inside the probe
  output directory, plus the installed `uhdm-hier`/`uhdm-dump`
  tools. Nothing is linked into, vendored by, or redistributed
  with this repository. Attribution is in
  `THIRD_PARTY_NOTICES.md` (generated from
  `external_tools/registry.toml`).
- Version: `1.96` (upstream tag `v1.96`, commit
  `1712d24e31ba512b9ee27e5cb8316dd754f80778`, 2026-12-09;
  `uhdm-dump --version` prints `1.96`). It pairs with #084
  Surelog, which writes UHDM databases; this item covers the data
  model/serialization side with its own isolated prefix (discovery
  deliberately ignores the Surelog prefix, which also contains
  `uhdm-dump`).

## Install (on-demand, isolated, no apt)

The manifest `docs/integrations/plugins/085-uhdm.json` installs
the pinned conda-forge package with sha256-verified micromamba
2.10.0-0:

- `uhdm 1.96 hacd6ef6_0` (`.conda` 1,798,815 bytes, sha256
  `9c15d4e7…23d5`, verified against the conda-forge package
  metadata and the downloaded archive) plus the conda-forge C++
  compiler (`gxx_linux-64` 16.2.0), into
  `$HOME/.cache/textlayout-uhdm` only. No apt, no sudo, no system
  paths modified. Prefix 1,092,518,253 bytes (mostly the
  compiler); `bin/uhdm-dump` 476,536 bytes, sha256 `2cfe50fc…5c4`;
  `lib/libuhdm.so.1.96` 7,705,928 bytes, sha256 `60512f48…34c0`.
- A second-prefix repeat install
  (`$HOME/.cache/textlayout-uhdm-repeat`) was verified
  2026-12-12: version `1.96` with an identical `bin/uhdm-dump`
  sha256.

## Probe and independent anchor

Adapter: `src/textlayout/solvers/uhdm_adapter.py`
(`UhdmAdapter`, satisfying `SolverAdapter`; absence returns
`SKIPPED_SOLVER_ABSENT`). Doctor probe:
`_spec(85, executables=("uhdm-dump",), env_var="TEXTLAYOUT_UHDM")`
— `MISSING` before install, `FOUND` after. (The previous
placeholder spec probed a Python module `uhdm`, which the conda
package does not provide; the executable probe replaces it.)

Fixed case, mirroring the #084 design shape: design `work@top`,
top module `top` with `leaf` children `u_add1`/`u_add2`, each with
ports `a`/`b` (input) and `y` (output), constructed with the UHDM
Serializer API, saved to `probe.uhdm`, restored in a fresh process
and traversed through the VPI interface, and independently
re-read with `uhdm-hier`.

Hand count: 1 design, 2 child instances, **6 ports** (4 input,
2 output), **3 hierarchy instances**
(`top`, `top.u_add1`, `top.u_add2`). Build output, restored
traversal, and `uhdm-hier` all match exactly (integer counts,
zero tolerance). `probe.uhdm` is 1,899 bytes, sha256
`8e66a6a3…82e1`, reproduced byte-for-byte on rebuild.
Non-vacuity control: restoring the first 200 bytes of the file
fails with `RESTORE_FAILED` (Premature EOF) and exit 3;
tampered-output tests also reject.

Evidence pack: `docs/progress/evidence/2026-12-12-163000/`
(`run_uhdm_probe.py` regenerates it; `uhdm-verify.py` re-checks
the retained pack without UHDM).

## Platform

Verified on Linux x86_64 only. macOS/Windows were **not** run and
are in `remaining_scope`, together with elaboration of restored
designs, listeners/visitors, synthesis subset, Surelog-produced
databases beyond the paired shape, larger designs, and a CI
live-install job.
