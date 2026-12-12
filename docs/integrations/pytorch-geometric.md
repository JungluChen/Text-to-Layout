# PyTorch Geometric acceptance work — checklist entry 071

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for PyTorch Geometric GCNConv one-layer
message passing and independent hand-computed readback only.** The
supported operation is a run of the pinned PyTorch Geometric 2.8.1
isolated install in which a real upstream `GCNConv`
(`normalize=True`, `add_self_loops=True`, `cached=False`, float64,
fixed 2x2 weight and bias) aggregates fixed 2-D features over one
fixed 4-node circuit connectivity graph (undirected pairs 0-1, 1-2,
2-3, 0-2; eight directed edges); the repository's own stdlib reader
compares every retained output against the Kipf-Welling aggregation
`D^-1/2 (A + I) D^-1/2 X W^T + b`. Weights are fixed, not trained,
so the closed form is exact. No training, heterogeneous graphs,
other convolutions, GPU execution, or full-toolkit claim is
covered. This plugs graph-neural-network netlist representation
learning (the AI placement use case) into the repository's
interchange flow with a first-principles anchor.

Checklist #071 (Pillar 8, AI Placement, Spatial Routing & Design
Automation).

## Pinned source and scope

Upstream is `pyg-team/pytorch_geometric` — PyTorch Geometric, graph
deep learning on PyTorch. PyPI package, pinned release (not
`master`).

- Canonical upstream: `https://github.com/pyg-team/pytorch_geometric`
- Default branch: `master`; pinned release `2.8.1` (published
  2026-10-06), tag `2.8.1`, tag commit
  `6bc98104b5a3472176a2bec4187a65f9fc429213` (verified 2026-12-12
  via GitHub API). `master` HEAD at review time is
  `d1f2f8642387b6e0563d6aee227c39130746c738`; pin-vs-latest gap
  noted. Catalog `source_hint` for #071 names this upstream;
  confirmed.
- Pinned artifact: PyPI wheel
  `torch_geometric-2.8.1-py3-none-any.whl` (1,325,471 bytes, sha256
  `b628de243c0893f3435b6eca9a7bbc07f3219293ed27c974b8929aaae42e65d0`,
  downloaded `--no-deps` and hash-verified before install).
  `requires_python >=3.10`. CPU-only torch 2.15.0+cpu is installed
  first from the PyTorch CPU index; the default PyPI torch wheel
  would pull CUDA dependencies, and a plain
  `pip download torch_geometric` does not declare torch at all —
  hence the explicit CPU torch first and `--no-deps` for the
  pinned wheel.
- License: **MIT** (GitHub license field and LICENSE file;
  copyright PyG Team). No upstream code vendored; repository code
  never imports `torch_geometric`; attributed here, in
  `external_tools/registry.toml` (and generated
  `THIRD_PARTY_NOTICES.md`), and
  `docs/integrations/plugins/071-pytorch-geometric.json`.
- Resolved: torch 2.15.0+cpu, numpy 2.5.5, networkx 3.7, aiohttp
  3.14.5, fsspec 2026.9.0, psutil 7.2.2, xxhash 4.1.0 (plus
  torch_geometric 2.8.1; pip 26.3.1). Isolated install per the
  manifest (venv `$HOME/.cache/textlayout-pytorch-geometric`,
  `torch-geometric-smoke` launcher, disk-backed
  TMPDIR/PIP_CACHE_DIR).

## Relation to the repository's existing surfaces

- `inventory.py` probe spec id 71 was module-only
  (`modules=("torch_geometric",)`); corrected here with
  `executables=("torch-geometric-smoke",)`,
  `env_var="TEXTLAYOUT_TORCH_GEOMETRIC"`, and a pin/license note.
- The hand-computed aggregation truth is new stdlib-only code for
  this probe; the adapter follows the external-process pattern of
  the other torch-based integrations (repository code never imports
  the upstream package; only the generated driver under the
  isolated venv python does).

## Probe and comparison

Fixed case: features `[[1, 0.25], [0.5, 2], [-1, 1], [0.25,
-0.75]]`, directed edges `(0,1) (1,0) (1,2) (2,1) (2,3) (3,2)
(0,2) (2,0)`, weight `[[0.5, -0.25], [1.5, 0.75]]` (out x in),
bias `[0.125, -0.375]`, float64 CPU. Degrees with self-loops are
3/3/4/2, so the normalisation is genuinely exercised (not a
regular graph).

Results on Linux (Ubuntu 24.04.5 LTS, x86_64,
Python 3.12.3, torch 2.15.0+cpu): node 0 feature 0 =
-0.029006350946109705 (analytic -0.029006350946109705);
max abs error over all 8 retained outputs
4.44089e-16 against the 1e-9 gate. The
no-self-loops control matches its own analytic truth to
2.22045e-16 and differs from
the probe by 0.616357
(detected). Repeat run values are identical. Evidence:
`docs/progress/evidence/2026-12-12-083133/` (canonical, repeat, and control runs; install, platform,
and reference-comparison records; `torch-geometric-verify.py`
recomputes the aggregation with stdlib math only).

Recorded behaviours, not hidden:

1. Importing torch emits a `torch.jit.script` FutureWarning on
   stderr; retained verbatim in `torch_geometric.stderr.txt`.
2. `GCNConv` without the optional `pyg-lib`/`torch-scatter`
   extensions uses the pure-PyTorch message-passing path; that is
   the path exercised here, and no compiled extension is claimed.
3. The wheel declares no torch dependency, so the pinned CPU
   torch is part of the manifest recipe, and the adapter's run
   record carries `torch_version` and the assessment rejects any
   other torch build.

## Remaining scope

- Training / optimisation loops and learned embeddings
- Other convolutions (GAT, GraphSAGE, GIN) and pooling
- Heterogeneous, temporal, and dynamic graphs; dataset loaders
- Graphs other than the one fixed 4-node connectivity graph
- GPU / CUDA execution and compiled (torch.compile) execution
- macOS and Windows adapter execution: only the deterministic stub tests run there -- the live test is opt-in and the pinned install is absent in CI; live execution evidence covers Linux only (isolated venv)
