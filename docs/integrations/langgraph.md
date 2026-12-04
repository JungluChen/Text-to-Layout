# LangGraph acceptance work — checklist entry 097

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the state-graph probe only.**
The supported operation is a run of the pinned LangGraph 1.2.25
executing one small deterministic state graph over a triangulated
60 x 50 x 10 um box (8 points, 12 triangles) — a
`langgraph.graph.StateGraph` with three nodes, `measure` computing
the box's volume, surface area, bounds, and point/cell counts,
`validate` judging those numbers against the predeclared analytic
truth, and `record` writing the result as `LangGraphProbe.json`
— run with `compile()` and no checkpointer, whose final state and
written file are re-read with a stdlib-only JSON parser (probe
schema, `LangGraphProbe` component name, `measure` -> `validate`
-> `record` node trace, exact key set) — with volume, surface
area, bounds, point count, and cell count recomputed by the
divergence theorem and triangle cross products. The adapter
compares every number against the analytic first-principles value
(box 30000.0 um^3 / 8200.0 um^2). No checkpointer, no durable
execution, no LangGraph Platform / Server, no interrupt, no
human-in-the-loop, no subgraph, no prebuilt agent loop, no
streaming, and no full-toolkit claim is covered.

## Pinned source and scope

Upstream is the GitHub project `langchain-ai/langgraph` — the catalog
`source_hint` for this item is `langchain-ai/langgraph`, and the
upstream was confirmed against that hint, not taken on trust:
LangGraph is the open-source Python library for building stateful,
multi-actor applications as state graphs, and it is an independent
upstream project in its own right — not a wrapper around any other
item in this catalog. It is the orchestration counterpart of the
mesh-measure probe (#091 PyVista), the mesh-I/O probe (#092 Meshio),
the 3D pipeline probes (#093 Mayavi, #095 Plotly), and the
terminal-rendering probe (#096 Rich); the repository's own prompt
workflow (`src/textlayout/workflow/graph.py`) already runs on
LangGraph, and this adapter drives LangGraph itself — a
`StateGraph` runs the three nodes in edge order, and the written
probe file is independently re-read. LangGraph's own documentation
lists state graphs, nodes, edges, and compiled invocation among its
core capabilities; this probe exercises one three-node graph, its
compiled invocation, and the independent re-read.

- Canonical upstream: `https://github.com/langchain-ai/langgraph`
- Version: `1.2.25` (GitHub tag `1.2.25`, released 2026-12-01;
  the tag points directly at commit
  `c8a9bdda08070810f3f138f7d8f86236adc9a3bd`). 1.2.25 is the
  latest release at review time (PyPI latest, 2026-12-05; the
  releases list shows no newer `langgraph` release — the
  `cli==0.4.45` release beside it belongs to the langgraph-cli
  package, not langgraph). PyPI wheel
  `langgraph-1.2.25-py3-none-any.whl` (265,953 bytes), SHA-256
  `0a715309a4b379e5006f0bd0226f8c11cf7d8a18e09c5dbaed82d153d639965c`
  — verified before install against the PyPI JSON API record.
  LangGraph publishes a universal wheel, so the wheel — not the
  sdist — is the pinned artifact. The sdist
  `langgraph-1.2.25.tar.gz` (812,396 bytes), SHA-256
  `7bc29df1258c46fb4d55dcfa0f9fb5aae4753741569ba8843ac74c1d21e1b119`,
  and the codeload tarball of the pinned tag (4,431,996
  bytes), SHA-256
  `ab37a7431c61fe421a5cc7c27e2eb01d9244d2682efba545725f13f911523c64`,
  are recorded for completeness. The installed package reports
  its version as `1.2.25` through distribution metadata (see
  below). The wheel install resolves langchain-core 1.9.1,
  langgraph-checkpoint 4.3.2, langgraph-prebuilt 1.1.3,
  langgraph-sdk 0.4.14, langsmith 0.16.8, pydantic 2.14.4,
  xxhash 4.1.0, orjson 3.13.0, and ormsgpack 1.13.1; the full
  freeze is recorded in
  `docs/progress/evidence/2026-12-05-065408/langgraph-install.json`.
  LangGraph requires Python `>=3.10`; the pinned install was built
  with system Python 3.12.3.
- License: **MIT** — the repository's `LICENSE` file is the MIT
  License (Copyright (c) 2024 LangChain, Inc.; the PyPI record
  `license_expression` is `MIT`), verified against the `LICENSE`
  file itself on 2026-12-05. MIT is a permissive license.
  Compatibility verdict for **this integration pattern only**:
  the repository ships no LangGraph code; the adapter imports the
  user-installed isolated package lazily, and the manifest
  installs that package from the pinned PyPI wheel for local
  use only, which the license permits. No LangGraph source, object,
  or binary is vendored into this repository.
- Distribution channels checked (2026-12-05): PyPI (`langgraph`,
  universal wheel plus the sdist, hashes above) is the pinned
  channel. There is no conda channel used, per the isolation
  contract (an isolated venv, not a conda environment).

## Relation to the repository's existing LangGraph surfaces

This item does not invent the LangGraph integration. The repository
already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 97,
  `modules=("langgraph",)`, kind `python` (no `executables`, no
  `env_var`). No adapter, bridge, or solver surface for LangGraph
  existed anywhere in the repository outside the workflow itself.
- `pyproject.toml` / `uv.lock`: LangGraph is declared as a **core
  dependency** (`langgraph>=0.2`) and **locked at 1.2.7 in
  `uv.lock`** (wheel and sdist hashes match the PyPI record
  exactly) — while this probe pins 1.2.25, so the live test
  **skips in CI** from the lockfile (`uv sync --frozen --dev
  --all-extras` installs 1.2.7), like the Plotly live test, which
  skips in CI because Plotly is in no extra and is not locked.
  This item deliberately does **not** change the dependency or
  the lockfile: LangGraph was already there.
- `src/textlayout/workflow/graph.py`: the prompt workflow runs on
  LangGraph (`langgraph.graph.StateGraph`, `START`, `END`) with
  sixteen traced nodes and a bounded retune loop; LangGraph owns
  sequencing only and deterministic Python owns all geometry and
  evidence. That is the product's use of LangGraph — this item is
  the first adapter that drives LangGraph itself as a probed
  integration, with its own pinned version, gates, and evidence.
- `pyproject.toml` `[tool.mypy.overrides]`: no LangGraph entry is
  needed — the adapter imports LangGraph only through `importlib`
  (lazy), never statically, so mypy never resolves the optional
  package version.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually built from the pinned
wheel, a real headless execution with the source-backed geometric
comparison and the JSON re-read, and the `completed.json` entry.
The probe spec is unchanged: `inventory.py` is not touched by
this item. One probe subtlety is recorded, not hidden: LangGraph
ships no executable of its own that this probe uses, so the probe
is module-only and its `FOUND` status comes from the importable
`langgraph` module alone — and on this machine the system
python3 ships **no** LangGraph package, so the module probe reports
`MISSING` before the isolated install and `FOUND` after (the
clean baseline, unlike Plotly, whose Ubuntu dist-package
reported `FOUND` at 5.15.0 before its isolated install).

## Four facts found during this item

**LangGraph computes no mesh volume or area itself.** The
"graph reported" numbers are stdlib mesh math applied to the
probe box's own points and triangles inside the `measure` node;
LangGraph is exercised as the orchestrator whose state threading
carries the numbers through `measure` -> `validate` -> `record`
in order. The verification value is that LangGraph accepts the
three nodes and their edges, runs them in order with no LLM, no
checkpointer, and no randomness, and returns a final state whose
numbers re-parse from the written probe file to the identical
scalars (452 bytes, sha256
`70df1d8221e85c69dc552952f3cdffe216c076d67c2af37234d69bb0e5782ba1`).
This is stated in the adapter docstring and in the evidence, not
hidden behind a "LangGraph measured" claim.

**LangGraph 1.2.25 ships as a namespace package and defines no
`__version__` attribute.** The wheel carries no top-level
`langgraph/__init__.py` (verified in the wheel's file list: 84
files, subpackages such as `langgraph/graph` and
`langgraph/pregel` have their own `__init__.py`, and there is a
`langgraph/version.py` module but no package initializer), so the
imported package has `__file__ is None` and `__path__` pointing
at the site-packages directory. The adapter therefore reads the
version from distribution metadata
(`importlib.metadata.version("langgraph")`) and validates that
the distribution belongs to the installation discovery selected
— a metadata version from another installation is rejected. A
`__version__` attribute is still honoured when present
(older/newer releases, and the test fakes), because it is read
from the module discovery selected. Discovery itself had to be
taught the namespace shape: a directory carrying the
`langgraph/graph` subpackage counts as a package location even
without a top-level `__init__.py`, and `find_spec` reports such
a package with origin None and search locations. The shared
doctor probe already handles this (`inventory.py` treats origin
None as FOUND with path None); the adapter's discovery now does
too, and a dedicated test covers the namespace discovery path.
The module must be discoverable first: distribution metadata
alone must not report a version for a module that discovery has
neutralised.

**The graph is byte-deterministic and writes nothing to
stdout.** `StateGraph` with three plain node callables, compiled
with no checkpointer and invoked once, produces a probe file
with a fixed key order and explicit LF bytes, so the repeat run
reproduces the probe file byte-for-byte (verified by the repeat
run: `LangGraphProbe.json` bytes identical, sha256
`70df1d8221e85c69dc552952f3cdffe216c076d67c2af37234d69bb0e5782ba1`).
Nothing is written to the real stdout. The adapter writes the
probe file (and the JSON run record and input) with explicit LF
bytes (`write_bytes`), not `write_text`: on Windows
`write_text` translates `\n` to `\r\n`, which would change the
artifact to a different byte count with a different SHA-256 and
break the live test's fixed hash assertions there.

**The negative controls are recorded in the run evidence**
(`langgraph-negative-controls.json`): a truncated probe file is
not valid JSON, a garbage probe file is not valid JSON, a
wrong-component probe file names another component, and a
missing-field probe file is missing the `n_cells` key — the
stdlib parser rejects all four with `ValueError`, verified by
a subprocess in the smoke harness and by the live test.

**Verification binds the probe file to the run by identity,
not only by scalars.** The first Codex review of PR #96 found
that `verify()` checked the retained probe file's hash only
against the in-memory quantities and never compared the probe
file's own `mesh_sha256` with the run's mesh hash, so a
valid-schema probe with the expected scalars but a different
mesh, filed under updated hashes, would still verify and emit
`PHYSICS_VERIFIED`. The fix (second commit on the PR) cross-checks
both identities before constructing `QuantityEvidence`: the
probe file's sha256 and byte count must match the *retained run
record's* probe entry, and the probe file's `mesh_sha256` must
equal the hash recomputed from the retained run record's
recorded mesh, the mesh hash the run recorded at re-read time,
and the mesh hash the in-memory quantities claim. Two regression
tests cover the attack end to end (a replaced probe with a
different mesh hash under consistently re-registered file
hashes, and a forged probe hash in the retained record alone);
both fail verification and report `SIMULATION_INVALID`.
