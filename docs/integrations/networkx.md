# NetworkX acceptance work — checklist entry 073

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the circuit connectivity graph probe only.**
The supported operation is a run of the pinned NetworkX 3.7 over one
small, fixed quantum-circuit connectivity graph — a transmon qubit,
a readout resonator, drive and readout ports, and a ground node
(5 nodes, 5 weighted coupling edges) — computing connected
components, Dijkstra shortest paths, degree and betweenness
centrality, and a minimum spanning tree, and comparing every
computed quantity against hand-computed expectations. No directed
or multigraph types, no community detection, no drawing, no
generators, no isomorphism, no flow algorithms, and no
full-toolkit claim is covered.

## Pinned source and scope

Upstream is the GitHub project `networkx/networkx` — the catalog
`source_hint` for this item is `networkx/networkx`, confirmed by
this review. NetworkX is the Python package for creating and
manipulating graphs and networks; this probe exercises one graph
build, four graph algorithms, and the comparison. It is the
layout-preprocessing counterpart of the placement and routing
probes in pillar 8: a netlist is a graph, and the adapter drives
NetworkX itself over the fixed circuit graph.

- Canonical upstream: `https://github.com/networkx/networkx`
- Version: `3.7` (GitHub tag `networkx-3.7`, tagged 2026-09-21;
  the annotated tag `c7845e90bc0c5b9f470b9a3695256bdbf3b38bd6`
  points directly at commit
  `49ca2290b80c1389eb4d8d8e49dcba73f8fec016`). 3.7 is the latest
  release at review time (PyPI latest, 2026-12-07; the releases
  list shows no newer `networkx` release, so there is no
  pin-vs-latest gap). PyPI wheel
  `networkx-3.7-py3-none-any.whl` (2,142,205 bytes), SHA-256
  `e3fd2c13a7814cee3746340d8d7f8598a67f16a58bf47fb7f8793fab6efca1b0`
  — verified before install against the PyPI JSON API record.
  NetworkX is pure Python, so the universal wheel — not the
  sdist — is the pinned artifact. The sdist
  `networkx-3.7.tar.gz` (1,866,482 bytes), SHA-256
  `fd77a511bd90f39f3d016351345b52cf5319b813bdca01de3f755d3cca62e96a`,
  and the codeload tarball of the pinned tag (2,750,057 bytes),
  SHA-256
  `41b53397dd99965dce78feefe320b493b135ab883e18a8f93b14e8c1387e8a50`,
  are recorded for completeness. The installed package reports
  its version as `3.7` through its own `__version__` attribute,
  cross-checked against distribution metadata belonging to the
  same installation. NetworkX has no runtime dependencies; the
  pinned install resolves nothing else. NetworkX requires
  Python `>=3.12` (and `!=3.14.1`); the pinned install was built
  with system Python 3.12.3.
- License: **BSD-3-Clause** — the repository's `LICENSE.txt`
  first line reads "NetworkX is distributed with the 3-clause
  BSD license" (Copyright (c) 2004-2026, NetworkX Developers);
  the PyPI record `license_expression` is `BSD-3-Clause`.
  The GitHub API `license` field is `NOASSERTION`, so the
  verdict rests on the `LICENSE.txt` text itself and the PyPI
  record, both verified on 2026-12-07. BSD-3-Clause is a
  permissive license. Compatibility verdict for **this
  integration pattern only**: the repository ships no NetworkX
  code; the adapter imports the user-installed isolated
  package lazily, and the manifest installs that package from
  the pinned PyPI wheel for local use only. No NetworkX code is
  vendored anywhere.

## Isolated install

The pinned wheel, hash-verified, was installed into an
isolated Python 3.12 venv (`$HOME/.cache/textlayout-networkx`;
NetworkX has no runtime dependencies, so the freeze is the
pinned wheel alone). The install transcript is
`docs/progress/evidence/2026-12-07-112637/networkx-build.log`
and the freeze is
`docs/progress/evidence/2026-12-07-112637/networkx-install.json`.
The smoke run additionally installed the minimal import deps
for the adapter probe (pydantic, numpy, PyYAML, psutil,
klayout — see the build log freeze); those are probe
scaffolding, not part of the NetworkX install.
`textlayout doctor` reports the probe `MISSING` before the
install and `FOUND` (NetworkX 3.7, with path and version)
after it; the probe spec is `src/textlayout/integrations
/inventory.py` `_spec(73, modules=("networkx",))`, already
present before this item and unchanged by it.

## Execution and comparison

The adapter (`src/textlayout/solvers/networkx_adapter.py`)
builds the fixed 5-node graph, writes it as
`networkx_graph.json` (925 bytes, sha256
`0bbcf32a744ed3aaefbd64243464d8ebc93db72da0b62bf0b82241725a6f6978`),
re-reads it with a stdlib JSON parse, and compares the
NetworkX-computed quantities against hand-computed
expectations: one connected component of 5 nodes; shortest
path drive_port → qubit 20 MHz (direct edge); shortest path
drive_port → readout_port 140 MHz via qubit, ground, and
resonator — the ground route beats the 170 MHz
qubit–resonator route; degree centrality drive_port 0.25,
qubit 0.75, resonator 0.75, readout_port 0.25, ground 0.5;
betweenness centrality qubit 0.5, resonator 0.5, the rest 0.0;
minimum spanning tree total 140 MHz over the 20, 30, 40, and
50 MHz edges (the 100 MHz qubit–resonator edge is dropped — it
would close a cycle). Every quantity matches exactly; there
is no floating-point tolerance anywhere in the comparison.
All 7 gates pass. The repeat run reproduces the graph file
byte-for-byte (identical file sha256) and every number;
runtime 0.0999 s canonical, peak RSS 118.44 MB. The
reference comparison
(`docs/progress/evidence/2026-12-07-112637/
networkx-reference-comparison.json`) is regenerated by the
committed `networkx-verify.py`, which recomputes every
quantity from first principles with stdlib-only Dijkstra,
Brandes betweenness, degree centrality, Kruskal MST, and
connected components, and re-judges the retained run record.
Seven tampered-run negative controls (wrong schema, wrong
shortest path, wrong MST, wrong centrality, short file hash,
missing field, truncated JSON) are all rejected by the strict
run-record assessment; the record's own `all_gates_pass` flag
is never trusted — the gates are recomputed. Evidence:
`docs/progress/evidence/2026-12-07-112637/`
(`networkx_run.json`, `networkx_graph.json`,
`networkx_smoke_input.json`, `repeat-networkx_run.json`,
`networkx-install.json`, `networkx-platform-run.json`,
`networkx-reference-comparison.json`,
`networkx-negative-controls.json`, `networkx-verify.py`,
`networkx-build.log`).

## Remaining scope

- Directed graphs, multigraphs, and bipartite graphs.
- Community detection and other layout-preprocessing splits.
- Graph drawing and layout algorithms (spring, spectral, planar).
- Graph generators, isomorphism, and flow algorithms.
- Graphs other than the one fixed 5-node circuit graph.
- macOS and Windows adapter execution: only the deterministic
  fake-module tests run there -- the live tests skip in CI on
  every platform because the test job installs no extras, so
  the pinned NetworkX is absent; live execution evidence
  covers Linux only (isolated venv).
- A CI job that installs NetworkX from the manifest (the live
  tests skip in CI because the test job installs no extras).
