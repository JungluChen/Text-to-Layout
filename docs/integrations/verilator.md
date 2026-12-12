# #065 Verilator — source, licence, and probe review

**Pillar 7:** Physical Design, Routing & VLSI Signoff.
**Status:** integrated for the bounded probe below; see
`docs/integrations/completed.json` entry `65` and the evidence pack
`docs/progress/evidence/2026-12-12-041500/`.

## Upstream review (checked 2026-12-12 via the GitHub API)

- Repository: https://github.com/verilator/verilator (not archived,
  default branch `master`).
- Licence: GitHub reports `NOASSERTION`; the upstream `LICENSE`
  file is the **LGPL-3.0** text, and the conda-forge package
  metadata records **`LGPL-3.0-only OR Artistic-2.0`**. The registry
  records `LGPL-3.0-only` (the stricter, governing text in the
  tree). Verilator is only ever invoked as an external process; the
  generated C++ model is compiled and run inside the probe output
  directory only and is not committed. Attribution is in
  `THIRD_PARTY_NOTICES.md`.
- Pinned release: **v5.054**, tag object
  `76d93f464fe9e24e4e407dcb565d95c7f71a82a9` pointing at tag commit
  `bbb60a403932a9f695cb6ff001ceb73de6ad9234`. Registry source
  archive: `archive/bbb60a40….tar.gz` (7,704,757 bytes, sha256
  `8c55fcaa…ec6`, verified by download); the installed artifact is
  the conda-forge package below, pinned in the manifest/evidence.

## Install (on-demand, isolated, no apt)

The manifest `docs/integrations/plugins/065-verilator.json` carries
the full script. Summary:

- micromamba 2.10.0-0 (sha256-verified against the release digest)
  creates `$HOME/.cache/textlayout-verilator` from conda-forge with
  `verilator=5.054=py312pl5321h9d6c286_0` (archive 6,547,066 bytes,
  sha256 `b821929b…a6a6`, verified by micromamba and re-checked in
  `conda-meta`) plus `gxx_linux-64`/`gcc_linux-64` 16.2.0, which
  Verilator's generated makefile invokes by name
  (`x86_64-conda-linux-gnu-c++`); the adapter puts the prefix
  `bin/` first on `PATH` for the build.
- No apt, no sudo, no system paths. Prefix 1,274,810,632 bytes
  (mostly the conda compilers); `bin/verilator_bin` 20,612,344
  bytes, sha256 `97ea9179…bc4`. The binary reports
  `Verilator 5.054 2026-11-01 rev conda-forge build`.
- Repeatability: the script was re-run into
  `$HOME/.cache/textlayout-verilator-repeat` — same version,
  package sha256 verified, binary bytes differ (conda prefix
  relinking, repeat sha256 `3af610ac…233`).

## Probe and independent anchor

Adapter: `src/textlayout/solvers/verilator_adapter.py`
(`VerilatorAdapter`, satisfying `SolverAdapter`; absence returns
`SKIPPED_SOLVER_ABSENT`). Doctor probe:
`_spec(65, executables=("verilator",), env_var="TEXTLAYOUT_VERILATOR")`
— `MISSING` before install, `FOUND` after.

Fixed case: 4-bit synchronous-reset counter, `--cc --exe --build`,
fixed C++ harness driving a reset edge plus 17 increment edges
(18 total). Expected sequence is exact: `0,1,…,15,0,1`
(wrap-around included). Simulation output re-read independently:
**18/18 samples match, 0 mismatches, error 0%**. Non-vacuity
control: against a down-counter sequence the same output
mismatches on **15/18** samples; tampered-output tests also reject.

Evidence pack: `docs/progress/evidence/2026-12-12-041500/`
(`run_verilator_probe.py` regenerates it; `verilator-verify.py`
re-checks the retained pack without Verilator).

## Platform

Verified on Linux x86_64 only. macOS/Windows were **not** run and
are in `remaining_scope`, together with timing simulation, tracing,
coverage, SystemVerilog classes/UVM/DPI, and a CI live-install job.
