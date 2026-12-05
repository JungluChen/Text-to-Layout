# h5py acceptance work — checklist entry 098

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the HDF5 round-trip probe only.**
The supported operation is a run of the pinned h5py 3.16.0
writing one small deterministic HDF5 file — a 21-point
resonator notch (frequencies 5.9–6.1 GHz in 0.01 GHz steps,
S21 in dB from the analytic Lorentzian notch with f0 = 6.0 GHz,
Q = 10000, depth −20 dB) under `/resonator`, with root and
group attributes — re-opened with a fresh handle and compared
against the same analytic formula recomputed from first
principles. The adapter compares every number against the
analytic truth (stored dB converted back to linear magnitude,
frequencies re-read bit-for-bit, structure and attributes
checked exactly). No chunking, no compression filters, no
parallel HDF5, no SWMR, no virtual datasets, no external
links, and no full-toolkit claim is covered.

## Pinned source and scope

Upstream is the GitHub project `h5py/h5py` — the catalog has
no `source_hint` for this item (null), so the upstream was
established by research, not confirmed against a hint: h5py
is the Python interface to HDF5, an independent upstream
project in its own right — not a wrapper around any other
item in this catalog. It is the data-exchange counterpart of
the mesh-I/O probe (#092 Meshio) and the visualisation probes
(#091 PyVista, #093 Mayavi, #095 Plotly): simulation and
measurement results leave the pipeline as HDF5 files, and this
adapter drives h5py itself — an `h5py.File` write of the notch
datasets and a fresh-handle re-read. h5py's own documentation
lists reading and writing HDF5 files from Python as its core
capability; this probe exercises one write, one independent
re-read, and the comparison.

- Canonical upstream: `https://github.com/h5py/h5py`
- Version: `3.16.0` (GitHub tag `3.16.0`, released 2026-03-06;
  the tag points directly at commit
  `b2f0347c4200333acd89b43733f1caa0c115162f`). 3.16.0 is the
  latest release at review time (PyPI latest, 2026-12-05; the
  releases list shows no newer `h5py` release). PyPI wheel
  `h5py-3.16.0-cp312-cp312-manylinux_2_28_x86_64.whl`
  (5,405,250 bytes), SHA-256
  `dfc21898ff025f1e8e67e194965a95a8d4754f452f83454538f98f8a3fcb207e`
  — verified before install against the PyPI JSON API record.
  h5py publishes per-version wheels, so the wheel — not the
  sdist — is the pinned artifact. The sdist
  `h5py-3.16.0.tar.gz` (446,526 bytes), SHA-256
  `a0dbaad796840ccaa67a4c144a0d0c8080073c34c76d5a6941d6818678ef2738`,
  and the codeload tarball of the pinned tag (467,561 bytes),
  SHA-256
  `9c3aa5e1fc0c33ae8501a17987af2f986c8ba3ade25da66c78738a5abefea133`,
  are recorded for completeness. The installed package reports
  its version as `3.16.0` through its own `__version__`
  attribute, cross-checked against distribution metadata
  belonging to the same installation. The wheel install
  resolves NumPy 2.5.5, the latest release at install time;
  the full freeze is recorded in
  `docs/progress/evidence/2026-12-05-103917/h5py-install.json`.
  h5py requires Python `>=3.10`; the pinned install was built
  with system Python 3.12.3. The wheel bundles HDF5 library
  2.0.0, as reported by the installed package
  (`h5py.version.hdf5_version`).
- License: **BSD-3-Clause** — the repository's `LICENSE` file
  is the BSD 3-Clause License (Copyright (c) 2008 Andrew
  Collette and contributors; the PyPI record
  `license_expression` is `BSD-3-Clause`), verified against
  the `LICENSE` file itself on 2026-12-05. BSD-3-Clause is a
  permissive license. Compatibility verdict for **this
  integration pattern only**: the repository ships no h5py
  code; the adapter imports the user-installed isolated
  package lazily, and the manifest installs that package from
  the pinned PyPI wheel for local use only. No h5py code is
  vendored anywhere.

## Isolated install

The pinned wheel, hash-verified, was installed into an
isolated Python 3.12 venv (`$HOME/.cache/textlayout-h5py`;
NumPy 2.5.5 resolved by pip). The install transcript is
`docs/progress/evidence/2026-12-05-103917/h5py-build.log`
and the freeze is
`docs/progress/evidence/2026-12-05-103917/h5py-install.json`.
`textlayout doctor` reports the probe `MISSING` before the
install and `FOUND` (h5py 3.16.0, with path and version)
after it; the probe spec is `src/textlayout/integrations
/inventory.py` `_spec(98, modules=("h5py",))`, already
present before this item and unchanged by it.

## Execution and comparison

The adapter (`src/textlayout/solvers/h5py_adapter.py`)
prepares the fixed smoke-case input, writes the probe file
(`h5py_probe.h5`, 8,528 bytes, sha256
`4792cea10b13499cd18f3e52e03333f05c7819a14e555263ae07f7478d4918b1`),
re-opens it with a fresh handle, and compares the re-read
numbers against the analytic Lorentzian: re-read frequencies
equal the predeclared grid bit-for-bit, the stored dB values
converted back to linear magnitude agree with the analytic
model to a worst relative error of 2.775557561562892e-16
(gate 1e-12), the notch minimum is −20.0 dB at index 10
(f0 = 6.0 GHz, gate 1e-9 dB), and the file structure
(groups, datasets, dtypes, shapes, attributes) is exact.
All 7 gates pass. The repeat run reproduces the probe file
byte-for-byte (identical file sha256) and every number;
runtime 0.010 s canonical, peak RSS 121.84 MB. The
reference comparison
(`docs/progress/evidence/2026-12-05-103917/
h5py-reference-comparison.json`) is regenerated by the
committed `h5py-verify.py`, which re-opens the retained probe
file and re-judges the retained run record. Six tampered-run
negative controls (wrong schema, wrong minimum, wrong
frequencies, short file hash, missing field, truncated JSON)
are all rejected by the strict run-record assessment; the
record's own `all_gates_pass` flag is never trusted — the
gates are recomputed. Evidence: `docs/progress/evidence/
2026-12-05-103917/` (`h5py_run.json`, `h5py_probe.h5`,
`h5py_smoke_input.json`, `repeat-h5py_run.json`,
`h5py-install.json`, `h5py-platform-run.json`,
`h5py-reference-comparison.json`,
`h5py-negative-controls.json`, `h5py-verify.py`,
`h5py-build.log`).

## Remaining scope

- Chunking, compression filters (gzip, szip, blosc), and
  resizable datasets.
- Parallel HDF5 (MPI) and SWMR mode.
- Virtual datasets and external links.
- Datasets other than the one 21-point notch.
- macOS and Windows adapter execution: only the deterministic
  fake-module tests run there -- the live tests skip in CI on
  every platform because the test job runs `uv sync --dev`
  with no optional extras, so the pinned h5py is absent;
  live execution evidence covers Linux only (isolated venv).
- A CI job that installs h5py from the manifest (the live
  tests skip in CI because the test job installs no extras).
