# pyarrow acceptance work — checklist entry 081

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the Arrow/Parquet round-trip probe only.**
The supported operation is a run of the pinned pyarrow 26.0.1
writing one small deterministic Parquet file — a 21-point
resonator notch (frequencies 5.9–6.1 GHz in 0.01 GHz steps,
S21 in dB from the analytic Lorentzian notch with f0 = 6.0 GHz,
Q = 10000, depth −20 dB) as the `frequencies_ghz` + `s21_db`
float64 columns of an Arrow table whose schema carries the
probe metadata — re-opened with a fresh `read_table` call and
compared against the same analytic formula recomputed from
first principles. The adapter compares every number against
the analytic truth (stored dB converted back to linear
magnitude, frequencies re-read bit-for-bit, structure and
schema metadata checked exactly). No Arrow IPC / Feather,
datasets, compute kernels, CSV/JSON readers, Flight, or
full-toolkit claim is covered.

## Pinned source and scope

Upstream is the GitHub project `apache/arrow` — the catalog
`source_hint` for this item is `apache/arrow`, verified
correct: pyarrow is the Python implementation of Apache
Arrow, the same upstream repository. It is the data-exchange
counterpart of the HDF5 probe (#098 h5py): layout
measurement and simulation data — S-parameter sweeps,
resonator ringdown series, measurement tables — leave the
pipeline as typed, cross-language columnar tables, and this
adapter drives pyarrow itself — a `pyarrow.parquet`
`write_table` of the notch table and a fresh `read_table`
re-read. pyarrow's own documentation lists reading and
writing Parquet files from Python as a core capability;
this probe exercises one write, one independent re-read,
and the comparison.

- Canonical upstream: `https://github.com/apache/arrow`
- Version: `26.0.1` (GitHub release `apache-arrow-26.0.1`,
  published 2026-11-03; the annotated tag object
  `051ac1edd1d2dcaa2d5dddabdda6986f91093785` points at
  commit `dff77c5d4dced6be5209a6299b7cebe6131125e3`).
  26.0.1 is the latest release at review time (PyPI latest,
  2026-12-07; the releases list shows no newer release), so
  there is no pin-vs-latest gap. PyPI wheel
  `pyarrow-26.0.1-cp312-cp312-manylinux_2_28_x86_64.whl`
  (55,043,763 bytes), SHA-256
  `c718bf97a92a6dea97fd1062c3b9f9e2e83cb9cc926e752289fa4ffff41738f9`
  — verified before install against the PyPI JSON API record.
  pyarrow publishes per-version wheels, so the wheel — not the
  sdist — is the pinned artifact. The sdist
  `pyarrow-26.0.1.tar.gz` (1,237,985 bytes), SHA-256
  `93affcbd8a343e98dc19e9ec8fe17271ebf8fe98102d8b7454175074409f8b72`,
  is recorded for completeness. The installed package reports
  its version as `26.0.1` through its own `__version__`
  attribute, cross-checked against distribution metadata
  belonging to the same installation. pyarrow requires Python
  `>=3.11`; the pinned install was built with system Python
  3.12.3. The wheel is self-contained (no mandatory runtime
  dependencies); the NumPy 2.5.5 in the smoke venv came from
  the repository editable install, not from pyarrow. The
  wheel bundles Arrow C++ library 26.0.1, as reported by the
  installed package (`pyarrow.cpp_version`); the Parquet
  writer reports format version `2.6` and
  `created_by` `parquet-cpp-arrow version 26.0.1`.
- License: **Apache-2.0** — the repository's `LICENSE.txt`
  at the pinned tree is the Apache License, Version 2.0
  (January 2004); the PyPI record `license_expression` is
  `Apache-2.0` and the GitHub license field reports
  `Apache-2.0`, verified against the `LICENSE.txt` file
  itself at the pinned commit on 2026-12-07. Apache-2.0 is a
  permissive license. Compatibility verdict for **this
  integration pattern only**: the repository ships no pyarrow
  code; the adapter imports the user-installed isolated
  package lazily, and the manifest installs that package from
  the pinned PyPI wheel for local use only. No pyarrow code
  is vendored anywhere.

## Isolated install

The pinned wheel, hash-verified, was installed into an
isolated Python 3.12 venv (`$HOME/.cache/textlayout-pyarrow`;
no dependencies resolved by pip for the wheel itself). The
install transcript is
`docs/progress/evidence/2026-12-07-120628/pyarrow-build.log`
and the freeze is
`docs/progress/evidence/2026-12-07-120628/pyarrow-install.json`.
`textlayout doctor` reports the probe `MISSING` before the
install and `FOUND` (pyarrow 26.0.1, with path and version)
after it; the probe spec is `src/textlayout/integrations
/inventory.py` `_spec(81, modules=("pyarrow",))`, already
present before this item and unchanged by it.

## Execution and comparison

The adapter (`src/textlayout/solvers/pyarrow_adapter.py`)
prepares the fixed smoke-case input, writes the probe file
(`pyarrow_probe.parquet`, 1,694 bytes, sha256
`280fccc9af38b26e6aa921d44cdd3a7c9db35f28483206b71216a0ad35d6b9bd`),
re-opens it with a fresh `read_table` call, and compares the
re-read numbers against the analytic Lorentzian: re-read
frequencies equal the predeclared grid bit-for-bit, the
stored dB values converted back to linear magnitude agree
with the analytic model to a worst relative error of
2.775557561562892e-16 (gate 1e-12), the notch minimum is
−20.0 dB at index 10 (f0 = 6.0 GHz, gate 1e-9 dB), and the
file structure (column names, float64 dtypes, row count,
schema metadata) is exact. All 7 gates pass. The repeat run
reproduces the probe file byte-for-byte (identical file
sha256) and every number; runtime 15.109 s canonical — the
first import of the `pyarrow.parquet` C++ extension
dominates (repeat run 0.057 s) — peak RSS 145.43 MB. The
reference comparison
(`docs/progress/evidence/2026-12-07-120628/
pyarrow-reference-comparison.json`) is regenerated by the
committed `pyarrow-verify.py`, which re-opens the retained
probe file and re-judges the retained run record. Six
tampered-run negative controls (wrong schema, wrong minimum,
wrong frequencies, short file hash, missing field, truncated
JSON) are all rejected by the strict run-record assessment;
the record's own `all_gates_pass` flag is never trusted —
the gates are recomputed. Evidence: `docs/progress/evidence/
2026-12-07-120628/` (`pyarrow_run.json`,
`pyarrow_probe.parquet`, `pyarrow_smoke_input.json`,
`repeat-pyarrow_run.json`, `pyarrow-install.json`,
`pyarrow-platform-run.json`,
`pyarrow-reference-comparison.json`,
`pyarrow-negative-controls.json`, `pyarrow-verify.py`,
`pyarrow-build.log`).

Implementation note: `import pyarrow` alone does not bind
the `parquet` submodule — `pyarrow.parquet` is lazy, and
attribute access on the top-level package raises
`AttributeError` until it is imported explicitly. The
adapter therefore imports `pyarrow.parquet` with
`importlib.import_module` from the installation discovery
selected (see `_import_pyarrow_parquet`); the first such
import is what dominates the canonical runtime above.

## Remaining scope

- Arrow IPC / Feather, datasets, compute kernels, CSV/JSON
  readers, and Flight.
- Datasets other than the one 21-point notch.
- macOS and Windows adapter execution: only the deterministic
  fake-module tests run there -- the live tests skip in CI on
  every platform because the test job runs `uv sync --dev`
  with no optional extras, so the pinned pyarrow is absent;
  live execution evidence covers Linux only (isolated venv).
- A CI job that installs pyarrow from the manifest (the live
  tests skip in CI because the test job installs no extras).
