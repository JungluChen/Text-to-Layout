# Zarr acceptance work — checklist entry 099

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the Zarr v3 round-trip probe only.**
The supported operation is a run of the pinned zarr 3.4.2
writing one 21-point Lorentzian notch (frequencies 5.9–6.1 GHz
in 0.01 GHz steps, f0 6.0 GHz, Q 10000, depth -20 dB) as
chunked `(7,)` arrays plus one 64x64 standing-wave field
snapshot chunked `(16, 16)`, all compressed with zstd level 3,
into a single Zarr v3 store; the store is re-opened with a
fresh handle and compared against the analytic formula and
the analytic field recomputed from first principles. No Zarr
v2 stores, no other codecs, no sharding, no consolidated
metadata, no remote stores, and no full-toolkit claim is
covered.

No Zarr support existed in main before this item — no `zarr`
import exists anywhere in `src/` before this item, and there
is no earlier Zarr interchange to duplicate. What #099 adds,
and only this:

- A typed adapter (`src/textlayout/solvers/zarr_adapter.py`)
  satisfying `SolverAdapter`, driving the real zarr library
  with lazy import; the core works when zarr is absent
  (`SKIPPED_SOLVER_ABSENT`).
- A pinned, hash-verified, isolated install of zarr 3.4.2
  (`$HOME/.cache/textlayout-zarr`) with the manifest at
  `docs/integrations/plugins/099-zarr.json`; the doctor
  probe `_spec(99, modules=("zarr",))` was already present
  and is unchanged by this item — it reports `MISSING`
  before the install and `FOUND` (zarr 3.4.2, with path and
  version) after it.
- A chunked, compressed round trip: zarr writes, zarr
  re-reads with a fresh handle, and the analytic notch and
  field are recomputed from first principles and compared.
  This cross-checks the zarr writer against the analytic
  truth, and proves chunking and compression round-trip
  exactly rather than merely storing bytes.
- zarr stays manifest-only: it is deliberately NOT added to
  any `pyproject.toml` extra. zarr 3.4.2 requires `numpy>=2`
  (and numcodecs 0.17.1 requires `numpy>=2.0`), so adding it
  to the `viz` extra would pull numpy 2.5.5 into the locked
  environment on Python >=3.12, where `mypy --strict` fails
  on pre-existing palace files (`overlap.py`,
  `mode_classification.py`) that pass under the project's
  pinned numpy 1.26.4. Until the project migrates to numpy 2,
  zarr is installed on demand from the manifest
  (`docs/integrations/plugins/099-zarr.json`), exactly like
  ezdxf (#086); the adapter's lazy import and the doctor
  probe make the manifest install the reproducible path.

## Pinned source and scope

Upstream is the GitHub project `zarr-developers/zarr-python` —
the catalog `source_hint` is null, so there is no hint to
confirm or correct. zarr is the Python implementation of
chunked, compressed, N-dimensional arrays, an independent
upstream project in its own right — not a wrapper around any
other item in this catalog. It is the array-store counterpart
of the h5py (#098) and pyarrow (#081) probes: simulation
series and field snapshots leave the pipeline as chunked
compressed arrays, and this adapter drives zarr itself — a
Zarr v3 group write of the notch arrays and the field
snapshot, plus a fresh-handle re-read and analytic
re-comparison. zarr's own documentation lists chunked,
compressed N-dimensional arrays as its core capability; this
probe exercises one write, one fresh-handle re-read, and the
comparison.

- Canonical upstream: `https://github.com/zarr-developers/zarr-python`
- Version: `3.4.2` (GitHub tag `v3.4.2`, released 2026-10-27;
  the release commit is
  `a2f2415c86f7d35212ae8c0d5dc5e4a22a6c6191`). 3.4.2 is the
  latest stable release at review time (PyPI latest,
  2026-12-07), so there is no pin-vs-latest gap. PyPI wheel
  `zarr-3.4.2-py3-none-any.whl` (pure-Python wheel, no
  platform tag), SHA-256
  `a21530a931ac3123b4a4aa17146d11eb9ace227733650d5efbebbbfe38053428`
  — verified before install against the PyPI JSON API record
  and re-verified against a fresh PyPI download while writing
  the install record. zarr publishes per-version wheels, so
  the wheel — not the sdist — is the pinned artifact. The
  wheel install resolves numcodecs 0.17.1, numpy 2.5.5,
  donfig 0.8.1.post1, google-crc32c 1.9.1, msgspec 0.23.0,
  packaging 26.4, and typing_extensions 4.16.0 (the full
  freeze is recorded in
  `docs/progress/evidence/2026-12-07-130246/zarr-install.json`).
- License: **MIT** — the repository's `LICENSE` file is the
  MIT License; the GitHub license field reports MIT, and the
  installed distribution metadata reports
  `License-Expression: MIT`. MIT is a permissive license.
- The installed package reports its version as `3.4.2`
  through its own `__version__` attribute, cross-checked
  against distribution metadata belonging to the same
  installation.

## Execution and comparison

The adapter (`src/textlayout/solvers/zarr_adapter.py`)
prepares the fixed smoke-case input, writes the Zarr v3 store
(`zarr_probe.zarr`, 24,795 bytes, sha256
`bfaf0a66fb6e14c1174546af6e9c9a35dc8c1475b923adf38c3ddb4ebfa7aa0a`),
re-opens it with a fresh handle, and compares the re-read
numbers against the analytic formula: the frequencies match
bit-for-bit, the stored dB back to linear magnitude has worst
relative error 2.775557561562892e-16 (gate 1e-12), the notch
minimum is -20.0 dB at index 10 (gate 1e-9 dB), the store
structure is exact, and the re-read matches the written
values. The 64x64 field snapshot matches the analytic field
with max absolute difference 0.0 on the Linux canonical run
(gate 1e-12; the gate allows the 1-ULP platform-libm
difference -- 1.11e-16 observed on Windows CI -- between the
recorded snapshot and the formula recomputed on the assessing
machine; zstd itself is lossless, so the round-trip is exact).
Evidence verification (`verify()` / `to_evidence()`) applies
the same 1e-12 field gate and 1e-9 dB gate to the re-read store,
so a valid store verified on a different platform than the
recording one is not reported invalid for a 1-ULP libm
difference. The snapshot is stored as 16 chunks of
`(16, 16)` with zstd level 3: 22,078 compressed bytes against
32,768 raw bytes (compression ratio 0.67376708984375, below
1.0). The notch arrays are 3 chunks each. All 10 gates pass.
The repeat run reproduces the store byte-for-byte (identical
store sha256). Runtime 4.63 s canonical; peak RSS was not
recorded by this probe, so no RSS figure is claimed. The
reference comparison
(`docs/progress/evidence/2026-12-07-130246/
zarr-reference-comparison.json`) is regenerated by the
committed `zarr-verify.py`, which re-opens the retained store
with a fresh handle, recomputes the analytic notch and field,
and re-judges the retained run record. Seven tampered-run
negative controls (wrong schema, wrong minimum, wrong
frequencies, wrong field, short store hash, missing field,
truncated JSON) are all rejected by the strict run-record
assessment; the record's own `all_gates_pass` flag is never
trusted — the gates are recomputed. Evidence:
`docs/progress/evidence/2026-12-07-130246/` (`zarr_run.json`,
`zarr_probe.zarr`, `zarr_smoke_input.json`,
`zarr_store_manifest.json`, `repeat-zarr_run.json`,
`zarr-install.json`, `zarr-platform-run.json`,
`zarr-reference-comparison.json`,
`zarr-negative-controls.json`, `zarr-verify.py`).

## Remaining scope

- Zarr v2 stores and the v2/v3 format differences
- Other codecs (gzip, Blosc, and the rest of numcodecs) and
  other compression levels
- Sharding, consolidated metadata, and dimension separators
  other than the probed defaults
- Remote stores (S3, HTTP, FSSpec) and concurrent / parallel
  writes
- Datasets other than the one 21-point notch and the one
  64x64 field snapshot
- macOS and Windows adapter execution: only the deterministic
  fake-module tests run there — the live tests skip in CI on
  every platform because the test job runs `uv sync --dev`
  with no optional extras, so the pinned zarr is absent; live
  execution evidence covers Linux only (isolated venv)
- A CI job that installs zarr from the manifest (the live
  tests skip in CI because the test job installs no extras)
