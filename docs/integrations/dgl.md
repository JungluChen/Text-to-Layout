# DGL acceptance work — checklist entry 072

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for DGL GraphConv one-layer message
passing and independent hand-computed readback only.** The
supported operation is a run of the pinned DGL 2.3.0 isolated
install in which a real upstream `GraphConv` (`norm="both"`,
float64, fixed 2x2 weight and bias) aggregates fixed 2-D features
over one fixed 4-node circuit connectivity graph (undirected pairs
0-1, 1-2, 2-3, 0-2; eight directed edges, self-loops added); the
repository's own stdlib reader compares every retained output
against the symmetric-normalised aggregation
`D^-1/2 (A + I) D^-1/2 X W^T + b`. Weights are fixed, not
trained, so the closed form is exact. No training, heterogeneous
graphs, other convolutions, GPU execution, or full-toolkit claim
is covered. This plugs graph-deep-learning netlist modelling (the
AI placement use case) into the repository's interchange flow with
a first-principles anchor.

Checklist #072 (Pillar 8, AI Placement, Spatial Routing & Design
Automation).

## Pinned source and scope

Upstream is `dmlc/dgl` — DGL, deep learning on graphs. Pinned
release (not `master`), installed from conda-forge because no
installable Linux wheel exists (see below).

- Canonical upstream: `https://github.com/dmlc/dgl`
- Default branch: `master` (last pushed 2025-07-31, HEAD
  `3d16000b4170fa741ed9e9667f22ba84d3493026` — maintenance cadence
  is low, as the brief flagged); pinned release `2.3.0`
  (published 2024-06-28), tag `v2.3.0`, tag commit
  `4aa02d855c2bc83a6e91034a737c90b7b87eff97` (verified 2026-12-12
  via GitHub API). Catalog `source_hint` for #072 names this
  upstream; confirmed.
- Pin-vs-latest gap, with evidence: upstream's latest release is
  2.4.0 (2024-09-03), but PyPI `dgl` stops at 2.2.1 with
  Windows-only wheels, and the official `data.dgl.ai` wheel-index
  paths (`wheels/torch-2.4/cpu/repo.html` and the 2.3/2.2/2.1/2.0
  variants) return 404 over HTTP and empty replies over HTTPS
  (verified 2026-12-12). conda-forge's latest DGL is 2.3.0, so
  2.3.0 is the newest genuinely installable release on this
  platform.
- Pinned artifact: conda-forge package
  `dgl-2.3.0-py312h0c974e3_0.conda` (4,626,127 bytes, sha256
  `3ff32d08675a31cfab8ba6e4398c78163cab4b786c55619fa252a2214ba6ece7`,
  CPU build for Python 3.12), installed into an isolated conda
  env by micromamba 2.10.0 (binary sha256
  `701f39c06f8e6a670a0e186c8479b9e5c0502a2f0cda6cef65d83bdd2875e8bd`,
  verified against the upstream `.sha256` file). CPU pytorch
  2.3.1 (`cpu_mkl` build) and torchdata 0.7.1 are pinned in the
  same recipe; no apt, no CUDA.
- License: **Apache-2.0** (GitHub license field and LICENSE
  file; copyright DGL contributors). No upstream code vendored;
  repository code never imports `dgl`; attributed here, in
  `external_tools/registry.toml` (and generated
  `THIRD_PARTY_NOTICES.md`), and
  `docs/integrations/plugins/072-dgl.json`.
- Resolved: python 3.12.15, pytorch 2.3.1 CPU, torchdata 0.7.1,
  numpy 1.26.4, scipy 1.17.1, networkx 3.7, metis 5.1.1, plus
  tensorflow 2.17.0 CPU pulled only as a conda-forge `dgl`
  dependency and never imported (`DGLBACKEND=pytorch`). Isolated
  install per the manifest (env `$HOME/.cache/textlayout-dgl/env`,
  `dgl-smoke` launcher, disk-backed TMPDIR/MAMBA_ROOT_PREFIX).

## Relation to the repository's existing surfaces

- `inventory.py` probe spec id 72 was module-only
  (`modules=("dgl",)`); corrected here with
  `executables=("dgl-smoke",)`, `env_var="TEXTLAYOUT_DGL"`, and a
  pin/license note.
- The hand-computed aggregation truth is the same stdlib-only
  anchor as the PyTorch Geometric probe (#071), so the two graph
  libraries cross-check each other on the identical fixed case:
  both give node 0 feature 0 = -0.029006350946109705.

## Probe and comparison

Fixed case: features `[[1, 0.25], [0.5, 2], [-1, 1], [0.25,
-0.75]]`, directed edges `(0,1) (1,0) (1,2) (2,1) (2,3) (3,2)
(0,2) (2,0)` plus self-loops, weight `[[0.5, -0.25], [1.5,
0.75]]` (out x in; transposed into GraphConv's in x out layout),
bias `[0.125, -0.375]`, float64 CPU. Degrees with self-loops are
3/3/4/2, so the normalisation is genuinely exercised.

Results on Linux (Ubuntu 24.04.5 LTS, x86_64,
Python 3.12.15 conda, torch 2.3.1.post100): node 0 feature 0 =
-0.029006350946109705 (analytic -0.029006350946109705);
max abs error over all 8 retained outputs
6.66134e-16 against the 1e-9 gate. The
no-self-loops control matches its own analytic truth to
1.11022e-16 and differs from
the probe by 0.616357
(detected). Repeat run values are identical. Evidence:
`docs/progress/evidence/2026-12-12-083625/` (canonical, repeat, and control runs; install, platform,
and reference-comparison records; `dgl-verify.py` recomputes the
aggregation with stdlib math only).

Recorded behaviours, not hidden:

1. The conda solver first picked torchdata 0.11.0, which removed
   `torchdata.datapipes` and breaks `import dgl` (GraphBolt);
   the manifest pins torchdata 0.7.1. This was install attempt 2.
2. Extracting the conda package into a pip venv does not work:
   the conda build links the C++11-ABI libtorch, while pip torch
   2.3.1+cpu is pre-C++11-ABI, so GraphBolt fails to load. The
   isolated conda env is the supported route.
3. The run record carries `torch_version` and the assessment
   rejects any other torch build.

## Remaining scope

- Training / optimisation loops and learned embeddings
- Other convolutions (GAT, GraphSAGE, GIN) and pooling
- Heterogeneous, temporal, and dynamic graphs; dataset loaders and GraphBolt sampling
- Graphs other than the one fixed 4-node connectivity graph
- GPU / CUDA execution (the pinned build is CPU-only)
- DGL 2.4.0: no installable Linux wheel exists for this platform (PyPI stops at 2.2.1 Windows-only; data.dgl.ai wheel index paths 404 as of 2026-12-12) and conda-forge stops at 2.3.0; revisit if upstream publishes wheels again
- macOS and Windows adapter execution: only the deterministic stub tests run there -- the live test is opt-in and the pinned install is absent in CI; live execution evidence covers Linux only (isolated conda env)
