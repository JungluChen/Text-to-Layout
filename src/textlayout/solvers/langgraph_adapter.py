"""Typed LangGraph adapter: state-graph probe (measure -> validate -> record).

LangGraph (``github.com/langchain-ai/langgraph``) is the MIT-licensed
Python library for building stateful, multi-actor applications as
state graphs. In Text-to-Layout it is the orchestration counterpart
of the mesh-measure probe (#091 PyVista), the mesh-I/O probe (#092
Meshio), the 3D pipeline probes (#093 Mayavi, #095 Plotly), and the
terminal-rendering probe (#096 Rich): the repository's own prompt
workflow (``src/textlayout/workflow/graph.py``) already runs on
LangGraph -- ParsePrompt -> ... -> GenerateReport, with LangGraph
owning sequencing only and deterministic Python owning all geometry
and evidence. This adapter drives LangGraph itself: a small
``langgraph.graph.StateGraph`` with three nodes -- ``measure``
computes the box's volume, area, bounds, and point/cell counts
from the mesh, ``validate`` judges those numbers against the
predeclared analytic truth, ``record`` writes the result as
``LangGraphProbe.json`` -- runs the fixed 60 x 50 x 10 um box
through the graph, and the file is re-read with a stdlib-only
JSON parser that anchors on the probe schema and the node trace
and parses the numbers back out.

The bounded scope is the one deterministic surface that can be
executed headless on this machine and checked against predeclared
truth with an independent re-read: one triangulated 60 x 50 x 10 um
box (8 points, 12 triangles), the graph's final-state numbers, and
the re-read numbers for volume, surface area, bounds, point count,
cell count, and node trace, recomputed by the divergence theorem
and triangle cross products. Every number is compared against the
analytic first-principles value (box 30000.0 um^3 / 8200.0 um^2)
with the gates stated below.

Four LangGraph behaviours are recorded, not hidden. First,
LangGraph computes no mesh volume or area itself: the ``measure``
node does stdlib mesh math on the probe box's own points and
triangles; LangGraph is exercised as the orchestrator whose state
threading carries the numbers through ``measure`` -> ``validate``
-> ``record`` in order, and whose final state and written file are
independently re-read. Second, LangGraph 1.2.25 ships as a namespace package: the wheel
carries no top-level ``langgraph/__init__.py`` (the subpackages do
have their own ``__init__.py`` files, and ``langgraph/graph`` is a
regular package), so the package defines no
``langgraph.__version__`` attribute and ``langgraph.__file__`` is
None. The adapter therefore reads the version from distribution
metadata (``importlib.metadata.version("langgraph")``), validates
that the distribution it read belongs to the installation
discovery selected -- a metadata version from another installation
is rejected, not trusted -- and treats a directory carrying the
``langgraph/graph`` subpackage as a package location even without
a top-level ``__init__.py``. Third, the graph is byte-deterministic
across runs: no LLM, no checkpointer, no randomness, and the
probe file is written with explicit LF bytes and a fixed key
order, so the repeat run reproduces the probe file byte-for-byte.
Fourth, LangGraph is a core dependency of the repository
(``langgraph>=0.2`` in ``pyproject.toml``) but is locked at 1.2.7
in ``uv.lock``, while this probe pins 1.2.25 -- so, like the
Plotly live test (which skips in CI), the LangGraph live test
runs only against the pinned install and skips (never fails) in
CI, where the lockfile installs 1.2.7; the isolated install in
the manifest is the reproducible on-demand install. No other
LangGraph surface (checkpointers, durable execution, the
LangGraph Platform / Server, interrupts, human-in-the-loop,
subgraphs, the prebuilt agent loop, streaming, or any
full-toolkit claim) is covered.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import math
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypedDict

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus, QuantityEvidence
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact

LANGGRAPH_SOURCE = "https://github.com/langchain-ai/langgraph"
#: Pinned LangGraph: 1.2.25, the latest release at review time
#: (GitHub release ``1.2.25``, published 2026-12-01; the tag
#: points directly at this commit). LangGraph is a core
#: dependency (``langgraph>=0.2``) but is locked at 1.2.7 in
#: ``uv.lock``, so the live test runs only against the pinned
#: install and skips in CI (see docs/integrations/langgraph.md).
LANGGRAPH_VERSION = "1.2.25"
#: GitHub tag ``1.2.25`` (tagged 2026-12-01) points directly at
#: this commit.
LANGGRAPH_PIN = "c8a9bdda08070810f3f138f7d8f86236adc9a3bd"
#: PyPI wheel ``langgraph-1.2.25-py3-none-any.whl`` (265,953
#: bytes), the pinned install artifact. LangGraph publishes a
#: universal wheel, so the wheel -- not the sdist -- is the
#: pinned artifact.
LANGGRAPH_WHEEL = "langgraph-1.2.25-py3-none-any.whl"
LANGGRAPH_WHEEL_SHA256 = "0a715309a4b379e5006f0bd0226f8c11cf7d8a18e09c5dbaed82d153d639965c"
#: PyPI sdist ``langgraph-1.2.25.tar.gz`` (812,396 bytes),
#: recorded for completeness.
LANGGRAPH_SDIST_SHA256 = "7bc29df1258c46fb4d55dcfa0f9fb5aae4753741569ba8843ac74c1d21e1b119"
#: Codeload tarball of the pinned tag (4,431,996 bytes),
#: recorded for completeness; the install uses the PyPI wheel,
#: not this tarball.
LANGGRAPH_TARBALL_SHA256 = "ab37a7431c61fe421a5cc7c27e2eb01d9244d2682efba545725f13f911523c64"
LANGGRAPH_LICENSE = "MIT"
#: Langchain-core resolved by pip for ``langgraph==1.2.25``:
#: 1.9.1, the latest release at install time. Recorded, not gated.
LANGCHAIN_CORE_VERSION = "1.9.1"
#: Langgraph-checkpoint resolved by pip: 4.3.2. Recorded, not gated.
LANGGRAPH_CHECKPOINT_VERSION = "4.3.2"
#: Langgraph-prebuilt resolved by pip: 1.1.3. Recorded, not gated.
LANGGRAPH_PREBUILT_VERSION = "1.1.3"
#: Langgraph-sdk resolved by pip: 0.4.14. Recorded, not gated.
LANGGRAPH_SDK_VERSION = "0.4.14"
#: Pydantic resolved by pip: 2.14.4. Recorded, not gated.
PYDANTIC_VERSION = "2.14.4"
#: Xxhash resolved by pip: 4.1.0. Recorded, not gated.
XXHASH_VERSION = "4.1.0"
LANGGRAPH_ENV_VAR = "TEXTLAYOUT_LANGGRAPH"
LANGGRAPH_CACHE_DIRNAME = "textlayout-langgraph"

#: Fixed smoke case: the box is the 60 x 50 x 10 um rectangular prism
#: (0, 0, 0)-(60, 50, 10), triangulated (12 triangles, 8 points).
COMPONENT_NAME = "LangGraphProbe"
PROBE_FILE = "LangGraphProbe.json"
RUN_FILE = "langgraph_run.json"
INPUT_FILE = "langgraph_smoke_input.json"
#: The graph's nodes, in edge order.
NODE_TRACE: tuple[str, str, str] = ("measure", "validate", "record")
BOX_POINTS: tuple[tuple[float, float, float], ...] = (
    (0.0, 0.0, 0.0),
    (60.0, 0.0, 0.0),
    (0.0, 50.0, 0.0),
    (60.0, 50.0, 0.0),
    (0.0, 0.0, 10.0),
    (60.0, 0.0, 10.0),
    (0.0, 50.0, 10.0),
    (60.0, 50.0, 10.0),
)
#: Outward-oriented triangles (signed volume is +30000.0 um^3).
BOX_TRIANGLES: tuple[tuple[int, int, int], ...] = (
    (0, 2, 1),
    (1, 2, 3),
    (4, 5, 6),
    (5, 7, 6),
    (0, 1, 4),
    (1, 5, 4),
    (2, 6, 3),
    (3, 6, 7),
    (0, 4, 2),
    (2, 4, 6),
    (1, 3, 5),
    (3, 7, 5),
)
BOX_BOUNDS_UM = (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
BOX_VOLUME_UM3 = 60.0 * 50.0 * 10.0
BOX_AREA_UM2 = 2.0 * (60.0 * 50.0 + 60.0 * 10.0 + 50.0 * 10.0)
BOX_BOUNDS_XYZ_UM = (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
BOX_N_POINTS = 8
BOX_N_CELLS = 12

#: Acceptance gates, set after the isolated 1.2.25 run on this
#: machine (see ``docs/integrations/langgraph.md``). Every probe
#: number is written at full float precision, so the re-read
#: volume and area are exact (observed errors 0.0). The 1e-9
#: gates sit far above float-printing precision while still
#: rejecting a wrong geometry, case, or install.
GATE_MAX_REL_BOX_ERROR = 1e-9
GATE_MAX_REL_REREAD_ERROR = 1e-9


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


class LangGraphInput(BaseModel):
    """Explicit inputs for the fixed state-graph smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    langgraph_version: str = Field(default=LANGGRAPH_VERSION, pattern=r"^1\.2\.25$")
    wheel_sha256: str = Field(default=LANGGRAPH_WHEEL_SHA256, min_length=64, max_length=64)
    git_pin: str = Field(default=LANGGRAPH_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    probe_file: str = Field(default=PROBE_FILE)
    node_trace: tuple[str, str, str] = Field(default=NODE_TRACE)
    box_points: tuple[tuple[float, float, float], ...] = Field(default=BOX_POINTS)
    box_triangles: tuple[tuple[int, int, int], ...] = Field(default=BOX_TRIANGLES)
    box_bounds_um: tuple[float, float, float, float, float, float] = Field(default=BOX_BOUNDS_UM)
    box_volume_um3: float = Field(default=BOX_VOLUME_UM3, gt=0)
    box_area_um2: float = Field(default=BOX_AREA_UM2, gt=0)
    box_bounds_xyz_um: tuple[float, float, float, float, float, float] = Field(
        default=BOX_BOUNDS_XYZ_UM
    )
    box_n_points: int = Field(default=BOX_N_POINTS, gt=0)
    box_n_cells: int = Field(default=BOX_N_CELLS, gt=0)
    command: str = Field(
        default=(
            "LangGraphProbe: triangulated Box (0,0,0)-(60,50,10); "
            "volume/area/bounds/n_points/n_cells; langgraph.graph.StateGraph "
            "measure -> validate -> record + 'LangGraphProbe.json' write; "
            "stdlib JSON re-read"
        )
    )


class LangGraphRunAssessment(BaseModel):
    """Strict reading of a ``langgraph_run.json`` produced by this adapter."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.langgraph-graph-run\.v1$",
    )
    graph_volume_um3: float = Field(gt=0)
    graph_area_um2: float = Field(gt=0)
    graph_bounds_um: tuple[float, float, float, float, float, float]
    graph_n_points: int = Field(gt=0)
    graph_n_cells: int = Field(gt=0)
    graph_node_trace: tuple[str, str, str]
    reread_probe_volume_um3: float = Field(gt=0)
    reread_probe_area_um2: float = Field(gt=0)
    reread_probe_bounds_um: tuple[float, float, float, float, float, float]
    reread_probe_n_points: int = Field(gt=0)
    reread_probe_n_cells: int = Field(gt=0)
    reread_probe_node_trace: tuple[str, str, str]
    probe_bytes: int = Field(gt=0)
    rel_graph_volume_error: float = Field(ge=0)
    rel_graph_area_error: float = Field(ge=0)
    rel_reread_probe_volume_error: float = Field(ge=0)
    rel_reread_probe_area_error: float = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> LangGraphInput:
    """The one predeclared smoke case, from the module-level truth."""

    return LangGraphInput()


# --- Shared mesh math (stdlib only) ------------------------------------------


def _cross(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def mesh_volume_um3(
    points: list[tuple[float, float, float]],
    triangles: list[tuple[int, int, int]],
) -> float:
    """Closed-mesh volume by the divergence theorem (math.fsum)."""

    terms = [_dot(points[i], _cross(points[j], points[k])) for (i, j, k) in triangles]
    return abs(math.fsum(terms)) / 6.0


def mesh_area_um2(
    points: list[tuple[float, float, float]],
    triangles: list[tuple[int, int, int]],
) -> float:
    """Surface area as the sum of triangle cross-product areas."""

    terms = []
    for i, j, k in triangles:
        cross = _cross(_sub(points[j], points[i]), _sub(points[k], points[i]))
        terms.append(0.5 * math.sqrt(_dot(cross, cross)))
    return math.fsum(terms)


def mesh_bounds_um(
    points: list[tuple[float, float, float]],
) -> tuple[float, float, float, float, float, float]:
    """Bounding box (xmin, xmax, ymin, ymax, zmin, zmax) over points."""

    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    zs = [p[2] for p in points]
    return (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))


def mesh_sha(
    points: list[tuple[float, float, float]],
    triangles: list[tuple[int, int, int]],
) -> str:
    """Canonical hash of the parsed mesh (writer order excluded)."""

    parts = [f"{x:g},{y:g},{z:g}" for (x, y, z) in sorted(points)]
    parts.extend(",".join(str(v) for v in sorted(tri)) for tri in sorted(triangles))
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


# --- LangGraph probe reading (stdlib only) -----------------------------------


#: The exact top-level keys a ``LangGraphProbe.json`` must carry.
PROBE_KEYS: tuple[str, ...] = (
    "schema",
    "component_name",
    "langgraph_version",
    "node_trace",
    "volume_um3",
    "area_um2",
    "bounds_um",
    "n_points",
    "n_cells",
    "mesh_sha256",
    "gates_pass",
)


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"langgraph probe {field} is not a number: {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"langgraph probe {field} is not finite: {value!r}")
    return number


def _count(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"langgraph probe {field} is not an integer: {value!r}")
    return int(value)


def parse_langgraph_probe(text: str) -> dict[str, Any]:
    """Parse a ``LangGraphProbe.json`` written by the record node.

    Key-driven, never a blind scan for numbers: the probe schema
    must read ``textlayout.langgraph-probe.v1``, the component
    name must read ``LangGraphProbe``, the node trace must read
    ``["measure", "validate", "record"]`` in order, the key set
    must match exactly, and every number must be finite. A file
    with a wrong schema, a missing or extra key, a wrong trace,
    a non-numeric value, or a non-hex mesh hash is a hard failure.
    """

    try:
        record = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"langgraph probe is not valid JSON: {exc}") from exc
    if not isinstance(record, dict):
        raise ValueError("langgraph probe is not a JSON object")
    keys = set(record)
    if keys != set(PROBE_KEYS):
        missing = [key for key in PROBE_KEYS if key not in keys]
        extra = sorted(keys - set(PROBE_KEYS))
        raise ValueError(f"langgraph probe keys mismatch: missing={missing} extra={extra}")
    if record["schema"] != "textlayout.langgraph-probe.v1":
        raise ValueError(f"langgraph probe schema is not the probe schema: {record['schema']!r}")
    if record["component_name"] != COMPONENT_NAME:
        raise ValueError(
            f"langgraph probe component is not {COMPONENT_NAME}: {record['component_name']!r}"
        )
    if record["langgraph_version"] != LANGGRAPH_VERSION:
        raise ValueError(
            "langgraph probe version is not the pinned "
            f"{LANGGRAPH_VERSION}: {record['langgraph_version']!r}"
        )
    trace = record["node_trace"]
    if not isinstance(trace, list) or [str(v) for v in trace] != list(NODE_TRACE):
        raise ValueError(f"langgraph probe node trace is not {list(NODE_TRACE)}: {trace!r}")
    volume = _finite_number(record["volume_um3"], "volume_um3")
    area = _finite_number(record["area_um2"], "area_um2")
    bounds_raw = record["bounds_um"]
    if not isinstance(bounds_raw, list) or len(bounds_raw) != 6:
        raise ValueError(f"langgraph probe bounds_um is not a 6-list: {bounds_raw!r}")
    bounds = tuple(_finite_number(v, "bounds_um") for v in bounds_raw)
    n_points = _count(record["n_points"], "n_points")
    n_cells = _count(record["n_cells"], "n_cells")
    mesh_hash = record["mesh_sha256"]
    if (
        not isinstance(mesh_hash, str)
        or len(mesh_hash) != 64
        or any(c not in "0123456789abcdef" for c in mesh_hash)
    ):
        raise ValueError(f"langgraph probe mesh_sha256 is not 64 hex: {mesh_hash!r}")
    gates_pass = record["gates_pass"]
    if gates_pass is not True:
        raise ValueError(f"langgraph probe gates_pass is not true: {gates_pass!r}")
    return {
        "volume_um3": volume,
        "area_um2": area,
        "bounds_um": bounds,
        "n_points": n_points,
        "n_cells": n_cells,
        "node_trace": tuple(str(v) for v in trace),
        "mesh_sha256": mesh_hash,
        "gates_pass": True,
    }


# --- Gates + assessment ------------------------------------------------------


def gate_results(
    *,
    langgraph_version: str,
    graph_volume_um3: float,
    graph_area_um2: float,
    graph_bounds_um: tuple[float, float, float, float, float, float],
    graph_n_points: int,
    graph_n_cells: int,
    graph_node_trace: tuple[str, ...],
    reread_probe_volume_um3: float,
    reread_probe_area_um2: float,
    reread_probe_bounds_um: tuple[float, float, float, float, float, float],
    reread_probe_n_points: int,
    reread_probe_n_cells: int,
    reread_probe_node_trace: tuple[str, ...],
    probe_bytes: int,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    return {
        "langgraph_version_is_1.2.25": langgraph_version == LANGGRAPH_VERSION,
        "graph_volume_within_1e-9": (
            rel_err(graph_volume_um3, BOX_VOLUME_UM3) <= GATE_MAX_REL_BOX_ERROR
        ),
        "graph_area_within_1e-9": (rel_err(graph_area_um2, BOX_AREA_UM2) <= GATE_MAX_REL_BOX_ERROR),
        "graph_bounds_exact": graph_bounds_um == BOX_BOUNDS_XYZ_UM,
        "graph_n_points_is_8": graph_n_points == BOX_N_POINTS,
        "graph_n_cells_is_12": graph_n_cells == BOX_N_CELLS,
        "graph_node_trace_is_measure_validate_record": (tuple(graph_node_trace) == NODE_TRACE),
        "reread_probe_volume_within_1e-9": (
            rel_err(reread_probe_volume_um3, BOX_VOLUME_UM3) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_probe_area_within_1e-9": (
            rel_err(reread_probe_area_um2, BOX_AREA_UM2) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_probe_bounds_exact": reread_probe_bounds_um == BOX_BOUNDS_XYZ_UM,
        "reread_probe_n_points_is_8": reread_probe_n_points == BOX_N_POINTS,
        "reread_probe_n_cells_is_12": reread_probe_n_cells == BOX_N_CELLS,
        "reread_probe_node_trace_matches": (tuple(reread_probe_node_trace) == NODE_TRACE),
        "reread_probe_matches_graph_volume_within_1e-9": (
            rel_err(reread_probe_volume_um3, graph_volume_um3) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_probe_matches_graph_area_within_1e-9": (
            rel_err(reread_probe_area_um2, graph_area_um2) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "probe_bytes_positive": probe_bytes > 0,
    }


def assess_langgraph_run(run: dict[str, Any]) -> LangGraphRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded mesh, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag. Volumes and
    areas are recomputed from the recorded mesh with the same
    stdlib functions the adapter used. The readback point/cell
    counts and the node trace are the exception to recomputation:
    they are claims about the graph run and the probe file, so
    the gates judge the *recorded* values and the consistency
    checks require them to match the recomputed mesh counts and
    the predeclared trace -- substituting the recomputed mesh
    counts into the gates would certify a record whose recorded
    readback counts fail.
    """

    try:
        mesh = run["mesh"]
        graph_numbers = run["graph"]
        results = run["results"]
        probe_file = run["probe"]
        points = [(float(p[0]), float(p[1]), float(p[2])) for p in mesh["points"]]
        triangles = [(int(t[0]), int(t[1]), int(t[2])) for t in mesh["triangles"]]
        reread_volume = mesh_volume_um3(points, triangles)
        reread_area = mesh_area_um2(points, triangles)
        reread_bounds = mesh_bounds_um(points)
        reread_sha = mesh_sha(points, triangles)
        consistency = {
            "recorded_reread_probe_volume_matches_recomputed": (
                rel_err(float(results["reread_probe_volume_um3"]), reread_volume)
                <= GATE_MAX_REL_REREAD_ERROR
            ),
            "recorded_reread_probe_area_matches_recomputed": (
                rel_err(float(results["reread_probe_area_um2"]), reread_area)
                <= GATE_MAX_REL_REREAD_ERROR
            ),
            "recorded_reread_probe_bounds_match_recomputed": (
                tuple(float(v) for v in results["reread_probe_bounds_um"]) == reread_bounds
            ),
            # The readback counts and node trace are claims about
            # the graph run, like the readback volumes above: they
            # must match the recomputed mesh counts and the
            # predeclared trace, and the gates below judge the
            # *recorded* values -- passing the recomputed mesh
            # counts to the gates instead would certify a record
            # whose recorded readback counts explicitly fail.
            "recorded_reread_probe_n_points_match_recomputed": (
                int(results["reread_probe_n_points"]) == len(points)
            ),
            "recorded_reread_probe_n_cells_match_recomputed": (
                int(results["reread_probe_n_cells"]) == len(triangles)
            ),
            "recorded_reread_probe_node_trace_matches_predeclared": (
                tuple(str(v) for v in results["reread_probe_node_trace"]) == NODE_TRACE
            ),
            "recorded_mesh_sha_matches_recomputed": (str(run["mesh_sha256"]) == reread_sha),
            "recorded_probe_mesh_sha_matches_recomputed": (
                str(run["probe_mesh_sha256"]) == reread_sha
            ),
            "recorded_mesh_counts_match_parsed": (
                int(mesh["n_points"]) == len(points) and int(mesh["n_cells"]) == len(triangles)
            ),
            "recorded_probe_sha_is_64_hex": (
                len(str(probe_file["sha256"])) == 64
                and all(c in "0123456789abcdef" for c in str(probe_file["sha256"]))
            ),
            "recorded_probe_bytes_positive": int(probe_file["bytes"]) > 0,
            "recorded_probe_schema_present": bool(results["reread_probe_schema_present"]) is True,
        }
        gates = gate_results(
            langgraph_version=str(run["langgraph_version"]),
            graph_volume_um3=float(graph_numbers["volume_um3"]),
            graph_area_um2=float(graph_numbers["area_um2"]),
            graph_bounds_um=_bounds_tuple(graph_numbers["bounds_um"]),
            graph_n_points=int(graph_numbers["n_points"]),
            graph_n_cells=int(graph_numbers["n_cells"]),
            graph_node_trace=tuple(str(v) for v in graph_numbers["node_trace"]),
            reread_probe_volume_um3=reread_volume,
            reread_probe_area_um2=reread_area,
            reread_probe_bounds_um=reread_bounds,
            reread_probe_n_points=int(results["reread_probe_n_points"]),
            reread_probe_n_cells=int(results["reread_probe_n_cells"]),
            reread_probe_node_trace=tuple(str(v) for v in results["reread_probe_node_trace"]),
            probe_bytes=int(probe_file["bytes"]),
        )
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and all(gates.values())
            and all(consistency.values())
        )
        return LangGraphRunAssessment(
            record_schema=run["schema"],
            graph_volume_um3=float(graph_numbers["volume_um3"]),
            graph_area_um2=float(graph_numbers["area_um2"]),
            graph_bounds_um=_bounds_tuple(graph_numbers["bounds_um"]),
            graph_n_points=int(graph_numbers["n_points"]),
            graph_n_cells=int(graph_numbers["n_cells"]),
            graph_node_trace=tuple(str(v) for v in graph_numbers["node_trace"]),
            reread_probe_volume_um3=reread_volume,
            reread_probe_area_um2=reread_area,
            reread_probe_bounds_um=reread_bounds,
            reread_probe_n_points=int(results["reread_probe_n_points"]),
            reread_probe_n_cells=int(results["reread_probe_n_cells"]),
            reread_probe_node_trace=tuple(str(v) for v in results["reread_probe_node_trace"]),
            probe_bytes=int(probe_file["bytes"]),
            rel_graph_volume_error=rel_err(float(graph_numbers["volume_um3"]), BOX_VOLUME_UM3),
            rel_graph_area_error=rel_err(float(graph_numbers["area_um2"]), BOX_AREA_UM2),
            rel_reread_probe_volume_error=rel_err(reread_volume, BOX_VOLUME_UM3),
            rel_reread_probe_area_error=rel_err(reread_area, BOX_AREA_UM2),
            return_code=int(results["return_code"]),
            solver_success=bool(results["solver_success"]),
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"langgraph run record is missing required fields: {exc}") from exc


def _bounds_tuple(bounds: Any) -> tuple[float, float, float, float, float, float]:
    if isinstance(bounds, (list, tuple)) and len(bounds) == 6:
        return (
            float(bounds[0]),
            float(bounds[1]),
            float(bounds[2]),
            float(bounds[3]),
            float(bounds[4]),
            float(bounds[5]),
        )
    raise ValueError(f"bounds are not a 6-tuple: {bounds!r}")


# --- Discovery + lazy import -------------------------------------------------


def _discovered_parent(explicit: str | None = None) -> Path | None:
    """Parent directory of the discovered ``langgraph`` package, or None."""

    location = discover_langgraph(explicit)
    if location is None:
        return None
    return Path(location).parent


def _import_selected(module_name: str, explicit: str | None = None) -> Any | None:
    """Import ``module_name`` from the installation discovery selected.

    The discovered location (explicit path, ``TEXTLAYOUT_LANGGRAPH``,
    or the ambient package) is moved to the front of ``sys.path``
    first, so version checks and execution use the same installation
    discovery selected -- merely inserting it when absent is not
    enough: when the selected parent is already on ``sys.path``
    behind another LangGraph installation, the existing precedence
    would win and the wrong installation would be imported. When a
    *different* copy of the module is already loaded (its origin is
    not under the selected location), it -- and every cached
    submodule under it -- is evicted and re-imported from the
    selected one; selection means selection. When discovery is
    neutralised (``sys.modules`` holds ``None``), the import raises
    and None is returned.
    """

    parent = _discovered_parent(explicit)
    parent_str = str(parent) if parent is not None else None
    if parent_str is not None:
        while parent_str in sys.path:
            sys.path.remove(parent_str)
        sys.path.insert(0, parent_str)
    existing = sys.modules.get(module_name)
    if existing is not None and parent_str is not None:
        origin = getattr(existing, "__file__", None)
        if origin is None:
            spec = getattr(existing, "__spec__", None)
            origin = getattr(spec, "origin", None) if spec is not None else None
        if origin is None:
            # Namespace package (langgraph 1.2.25 ships no
            # top-level __init__.py): the search path carries the
            # location instead of __file__ / __spec__.origin.
            path = getattr(existing, "__path__", None)
            if path is not None:
                origin = next(iter(path), None)
        if origin is not None and not str(origin).startswith(parent_str + os.sep):
            # Evict the cached module *and* its submodules: deleting
            # only ``langgraph`` leaves ``langgraph.*`` cached, so the
            # selected package's initializer would reuse the previous
            # installation's helpers while reporting the selected
            # package's version.
            for key in [
                name
                for name in sys.modules
                if name == module_name or name.startswith(module_name + ".")
            ]:
                del sys.modules[key]
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


def _import_langgraph(explicit: str | None = None) -> Any | None:
    """Import ``langgraph`` from the installation discovery selected."""

    return _import_selected("langgraph", explicit)


def _metadata_version_for(parent: str | None) -> str | None:
    """Distribution version of ``langgraph`` belonging to ``parent``.

    LangGraph 1.2.25 ships as a namespace package (no top-level
    ``__init__.py``), so it defines no ``langgraph.__version__``
    attribute and the version comes from distribution metadata.
    The metadata must belong to the installation discovery
    selected: a distribution whose dist-info directory is not
    under the selected parent is rejected, so a version from
    another installation can never stand in for the selected one.
    """

    try:
        dist = importlib.metadata.distribution("langgraph")
    except importlib.metadata.PackageNotFoundError:
        return None
    if parent is not None:
        dist_path = getattr(dist, "_path", None)
        if dist_path is not None:
            dist_str = str(dist_path)
            if dist_str != parent and not dist_str.startswith(parent + os.sep):
                return None
    return dist.version


def langgraph_version(explicit: str | None = None) -> str | None:
    """Installed ``langgraph`` version from the discovered installation, or None.

    LangGraph exposes no ``__version__`` attribute in 1.2.25 (it
    ships as a namespace package with no top-level ``__init__.py``),
    so the distribution metadata is the version source, validated
    against the discovered installation (see
    :func:`_metadata_version_for`). A ``__version__`` attribute is
    still honoured when present (older/newer releases, and the
    test fakes), because it is read from the module discovery
    selected. The module must be discoverable first: distribution
    metadata alone must not report a version for a module that
    discovery has neutralised.
    """

    module = _import_langgraph(explicit)
    if module is None:
        return None
    version = getattr(module, "__version__", None)
    if isinstance(version, str):
        return version
    parent = _discovered_parent(explicit)
    parent_str = str(parent) if parent is not None else None
    return _metadata_version_for(parent_str)


def discover_langgraph(explicit: str | None = None) -> str | None:
    """Return the installed ``langgraph`` package location, or None.

    Order: explicit path, ``TEXTLAYOUT_LANGGRAPH``, then the
    importable ``langgraph`` package. Discovery never installs,
    downloads, or executes any LangGraph workload beyond the
    version import.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(LANGGRAPH_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "__init__.py":
            return str(candidate.parent)
        if candidate.is_dir():
            pkg = candidate / "langgraph"
            # LangGraph 1.2.25 ships as a namespace package (no
            # top-level __init__.py), so a directory carrying the
            # langgraph/graph subpackage counts as a package
            # location even without one.
            if pkg.is_dir() and (
                (pkg / "__init__.py").is_file() or (pkg / "graph" / "__init__.py").is_file()
            ):
                return str(pkg)
            if (candidate / "__init__.py").is_file():
                return str(candidate)
    try:
        spec = importlib.util.find_spec("langgraph")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None:
        return None
    if spec.origin is not None:
        return str(Path(spec.origin).parent)
    # Namespace package: origin is None, so the search locations
    # carry the package directory instead.
    locations = getattr(spec, "submodule_search_locations", None)
    if locations:
        return str(Path(next(iter(locations))))
    return None


def langgraph_available(explicit: str | None = None) -> bool:
    """True only when the pinned LangGraph 1.2.25 is present."""

    if discover_langgraph(explicit) is None:
        return False
    return langgraph_version(explicit) == LANGGRAPH_VERSION


def _distribution_version(name: str) -> str | None:
    """Installed distribution version, or None (informational only)."""

    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


# --- Graph nodes (stdlib mesh math; LangGraph owns sequencing) --------------


class LangGraphProbeState(TypedDict, total=False):
    """State threaded through the probe graph's three nodes."""

    points: list[list[float]]
    triangles: list[list[int]]
    volume_um3: float
    area_um2: float
    bounds_um: list[float]
    n_points: int
    n_cells: int
    node_trace: list[str]
    gates_pass: bool
    probe_file: str
    probe_sha256: str
    probe_bytes: int


def _state_points(state: dict[str, Any]) -> list[tuple[float, float, float]]:
    return [(float(p[0]), float(p[1]), float(p[2])) for p in state.get("points", [])]


def _state_triangles(state: dict[str, Any]) -> list[tuple[int, int, int]]:
    return [(int(t[0]), int(t[1]), int(t[2])) for t in state.get("triangles", [])]


def _trace(state: dict[str, Any]) -> list[str]:
    return [str(v) for v in state.get("node_trace", []) or []]


def _measure_node(state: dict[str, Any]) -> dict[str, Any]:
    """Compute the box's volume, area, bounds, and counts (stdlib math)."""

    points = _state_points(state)
    triangles = _state_triangles(state)
    return {
        "volume_um3": mesh_volume_um3(points, triangles),
        "area_um2": mesh_area_um2(points, triangles),
        "bounds_um": list(mesh_bounds_um(points)),
        "n_points": len(points),
        "n_cells": len(triangles),
        "node_trace": _trace(state) + ["measure"],
    }


def _validate_node(state: dict[str, Any]) -> dict[str, Any]:
    """Judge the measured numbers against the analytic truth."""

    volume_ok = (
        rel_err(float(state.get("volume_um3", 0.0)), BOX_VOLUME_UM3) <= GATE_MAX_REL_BOX_ERROR
    )
    area_ok = rel_err(float(state.get("area_um2", 0.0)), BOX_AREA_UM2) <= GATE_MAX_REL_BOX_ERROR
    bounds_ok = tuple(float(v) for v in state.get("bounds_um", [])) == BOX_BOUNDS_XYZ_UM
    counts_ok = (
        int(state.get("n_points", 0)) == BOX_N_POINTS
        and int(state.get("n_cells", 0)) == BOX_N_CELLS
    )
    return {
        "gates_pass": bool(volume_ok and area_ok and bounds_ok and counts_ok),
        "node_trace": _trace(state) + ["validate"],
    }


def _make_record_node(out: Path) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Build the ``record`` node: write ``LangGraphProbe.json``.

    The probe file is written with explicit LF bytes and a fixed
    key order (no timestamps, no runtime), so the repeat run
    reproduces it byte-for-byte.
    """

    def _record_node(state: dict[str, Any]) -> dict[str, Any]:
        points = _state_points(state)
        triangles = _state_triangles(state)
        trace = _trace(state) + ["record"]
        probe: dict[str, Any] = {
            "schema": "textlayout.langgraph-probe.v1",
            "component_name": COMPONENT_NAME,
            "langgraph_version": LANGGRAPH_VERSION,
            "node_trace": trace,
            "volume_um3": float(state.get("volume_um3", 0.0)),
            "area_um2": float(state.get("area_um2", 0.0)),
            "bounds_um": [float(v) for v in state.get("bounds_um", [])],
            "n_points": int(state.get("n_points", 0)),
            "n_cells": int(state.get("n_cells", 0)),
            "mesh_sha256": mesh_sha(points, triangles),
            "gates_pass": bool(state.get("gates_pass", False)),
        }
        probe_path = out / PROBE_FILE
        probe_path.write_bytes((json.dumps(probe, indent=2) + "\n").encode("utf-8"))
        probe_bytes = probe_path.read_bytes()
        return {
            "node_trace": trace,
            "probe_file": PROBE_FILE,
            "probe_sha256": hashlib.sha256(probe_bytes).hexdigest(),
            "probe_bytes": len(probe_bytes),
        }

    return _record_node


def _build_graph(graph_module: Any, out: Path) -> Any:
    """Compile the ``measure -> validate -> record`` state graph."""

    graph = graph_module.StateGraph(LangGraphProbeState)
    graph.add_node("measure", _measure_node)
    graph.add_node("validate", _validate_node)
    graph.add_node("record", _make_record_node(out))
    graph.add_edge(graph_module.START, "measure")
    graph.add_edge("measure", "validate")
    graph.add_edge("validate", "record")
    graph.add_edge("record", graph_module.END)
    return graph.compile()


# --- Evidence validation -----------------------------------------------------


def _validated_quantity_evidence(result: SimulationResult) -> QuantityEvidence | None:
    """Validate an executed result from its own data; never trust the cached flag.

    Returns the shared-contract :class:`QuantityEvidence` for the
    headline graph-computed volume when -- and only when -- the
    result's own numbers, recomputed against the analytic
    constants, pass *every* acceptance gate (volumes, areas,
    bounds, and point / cell counts for the graph run and the
    probe re-read, plus the node-trace checks) and the retained
    solver outputs exist, are non-empty, and re-validate by
    content: the retained run record is re-judged by
    :func:`assess_langgraph_run` (which recomputes from the
    recorded mesh and never trusts the flag), and the retained
    probe file is re-parsed with the stdlib JSON parser and its
    recomputed numbers must match the claimed numbers. The
    probe file is additionally bound to the run by identity,
    not only by scalars: its sha256 and byte count must match
    the *retained run record's* probe entry (not only the
    in-memory quantities), and its own ``mesh_sha256`` must
    equal the hash recomputed from the retained run record's
    recorded mesh and the mesh hash the run recorded at
    re-read time -- so a valid-schema probe with the expected
    scalars but a different mesh, filed under updated hashes,
    still cannot verify. A result whose artifacts were deleted,
    replaced with unrelated content, or whose quantities were
    tampered with, or whose ``all_gates_pass`` flag was forged
    returns None: the flag alone can never mint
    ``PHYSICS_VERIFIED``. The contract model's own validator
    is the last word: it re-enforces file existence, finite
    values, and error within tolerance structurally.
    """

    if result.solver != "langgraph" or result.status != "executed":
        return None
    quantities = result.extracted_quantities
    if quantities.get("all_gates_pass") is not True:
        return None
    required = (
        "graph_volume_um3",
        "graph_area_um2",
        "reread_probe_volume_um3",
        "reread_probe_area_um2",
    )
    values: dict[str, float] = {}
    for key in required:
        value = quantities.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        number = float(value)
        if not math.isfinite(number):
            return None
        values[key] = number
    # Recompute every gated error from the extracted numbers; the
    # stored ``rel_*`` fields are never trusted on their own.
    if rel_err(values["graph_volume_um3"], BOX_VOLUME_UM3) > GATE_MAX_REL_BOX_ERROR:
        return None
    if rel_err(values["graph_area_um2"], BOX_AREA_UM2) > GATE_MAX_REL_BOX_ERROR:
        return None
    if rel_err(values["reread_probe_volume_um3"], BOX_VOLUME_UM3) > GATE_MAX_REL_REREAD_ERROR:
        return None
    if rel_err(values["reread_probe_area_um2"], BOX_AREA_UM2) > GATE_MAX_REL_REREAD_ERROR:
        return None
    # Bounds, counts, and the node trace are acceptance gates too:
    # a result whose bounds moved, whose mesh lost a point, or
    # whose graph ran its nodes out of order must not verify even
    # when its volumes and areas still read correctly.
    try:
        for key in (
            "graph_bounds_um",
            "reread_probe_bounds_um",
        ):
            if _bounds_tuple(quantities.get(key)) != BOX_BOUNDS_XYZ_UM:
                return None
        for key in (
            "graph_n_points",
            "graph_n_cells",
            "reread_probe_n_points",
            "reread_probe_n_cells",
        ):
            count = quantities.get(key)
            if isinstance(count, bool) or not isinstance(count, int):
                return None
            expected = BOX_N_POINTS if "n_points" in key else BOX_N_CELLS
            if count != expected:
                return None
        for key in ("graph_node_trace", "reread_probe_node_trace"):
            trace = quantities.get(key)
            if not isinstance(trace, list) or [str(v) for v in trace] != list(NODE_TRACE):
                return None
        probe_bytes = quantities.get("probe_bytes")
        probe_sha = quantities.get("probe_sha256")
        probe_mesh_sha = quantities.get("probe_mesh_sha256")
        if not isinstance(probe_bytes, int) or isinstance(probe_bytes, bool):
            return None
        if probe_bytes <= 0:
            return None
        if not isinstance(probe_sha, str) or len(probe_sha) != 64:
            return None
        if not isinstance(probe_mesh_sha, str) or len(probe_mesh_sha) != 64:
            return None
    except (TypeError, ValueError):
        return None
    artifacts = result.artifacts
    output_files: list[str] = []
    for key in ("run", "probe"):
        path = artifacts.get(key)
        if not isinstance(path, str) or not path:
            return None
        output_files.append(path)
    try:
        # The retained run record must re-judge clean from its own
        # recorded mesh, and the retained probe file must re-parse
        # to the claimed numbers and hashes: replacing a file with
        # unrelated (even valid, non-empty) content must fail
        # verification.
        run_record = json.loads(Path(output_files[0]).read_bytes())
        if not isinstance(run_record, dict):
            return None
        if not assess_langgraph_run(run_record).all_gates_pass:
            return None
        # Cross-check the probe file's identity against the RETAINED
        # run record, not only against the in-memory quantities: a
        # result whose artifacts were replaced after execute() must
        # not verify on stale numbers.
        retained_probe = run_record.get("probe")
        if not isinstance(retained_probe, dict):
            return None
        if retained_probe.get("sha256") != probe_sha:
            return None
        if retained_probe.get("bytes") != probe_bytes:
            return None
        probe_data = Path(output_files[1]).read_bytes()
        parsed = parse_langgraph_probe(probe_data.decode("utf-8"))
        if len(parsed) == 0:
            return None
        if (
            rel_err(float(parsed["volume_um3"]), values["graph_volume_um3"])
            > GATE_MAX_REL_REREAD_ERROR
        ):
            return None
        if rel_err(float(parsed["area_um2"]), values["graph_area_um2"]) > GATE_MAX_REL_REREAD_ERROR:
            return None
        if _bounds_tuple(parsed["bounds_um"]) != BOX_BOUNDS_XYZ_UM:
            return None
        if int(parsed["n_points"]) != BOX_N_POINTS:
            return None
        if int(parsed["n_cells"]) != BOX_N_CELLS:
            return None
        if tuple(str(v) for v in parsed["node_trace"]) != NODE_TRACE:
            return None
        # Bind the retained probe to the run's mesh: the probe
        # file's own mesh hash must equal the hash recomputed
        # from the retained run record's recorded mesh, the mesh
        # hash the run recorded at re-read time, and the mesh
        # hash the in-memory quantities claim. A valid-schema
        # probe with the expected scalars but a different mesh
        # hash is a different probe and must not verify.
        recorded_mesh = run_record.get("mesh")
        if not isinstance(recorded_mesh, dict):
            return None
        mesh_points = [(float(p[0]), float(p[1]), float(p[2])) for p in recorded_mesh["points"]]
        mesh_triangles = [(int(t[0]), int(t[1]), int(t[2])) for t in recorded_mesh["triangles"]]
        recomputed_mesh_sha = mesh_sha(mesh_points, mesh_triangles)
        if str(parsed["mesh_sha256"]) != recomputed_mesh_sha:
            return None
        reread_probe = run_record.get("reread_probe")
        if not isinstance(reread_probe, dict):
            return None
        if str(reread_probe.get("mesh_sha256")) != recomputed_mesh_sha:
            return None
        if str(parsed["mesh_sha256"]) != probe_mesh_sha:
            return None
        if len(probe_data) != probe_bytes:
            return None
        if hashlib.sha256(probe_data).hexdigest() != probe_sha:
            return None
        return QuantityEvidence(
            quantity="langgraph state-graph volume vs predeclared 30000.0 um^3",
            target_value=BOX_VOLUME_UM3,
            target_unit="um^3",
            extracted_value=values["graph_volume_um3"],
            extracted_unit="um^3",
            error_percent=rel_err(values["graph_volume_um3"], BOX_VOLUME_UM3) * 100.0,
            tolerance_percent=GATE_MAX_REL_BOX_ERROR * 100.0,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"langgraph {LANGGRAPH_VERSION}",
            parser="textlayout.solvers.langgraph_adapter.LangGraphAdapter.parse",
            output_files=output_files,
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class LangGraphAdapter:
    """Fixed-probe LangGraph adapter satisfying ``SolverAdapter``."""

    name: str = "langgraph"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_langgraph(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return langgraph_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed state-graph smoke-case input; no build is run here.

        ``spec``/``geometry``/``technology`` are accepted for protocol
        conformance only: the bounded scope is one fixed probe, so they do
        not alter the prepared inputs. ``output_dir`` must not exist yet;
        the preparation contract never reuses an existing directory.
        """

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="langgraph",
                readiness_level=0,
                reason=f"langgraph probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="langgraph",
                readiness_level=0,
                reason=f"langgraph probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / INPUT_FILE
        # Explicit LF bytes, not write_text: on Windows write_text
        # translates "\n" to "\r\n", which would change the file's
        # bytes (and any hash over them) across platforms.
        payload.write_bytes((inputs.model_dump_json(indent=2) + "\n").encode("utf-8"))
        return SimulationResult(
            status="prepared",
            solver="langgraph",
            readiness_level=2,
            reason="langgraph state-graph probe input prepared; no build run.",
            output_dir=out,
            artifacts={"input": str(payload)},
            warnings=(
                "Prepared inputs are not solver evidence.",
                "Runtime identity is NOT_VERIFIED until execution.",
            ),
        )

    def execute(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        """Run the probe graph and re-read its probe file, then compare.

        ``executable`` is accepted for protocol conformance only: this
        adapter executes in-process (there is no separate solver
        binary; the clipper2 module adapter follows the same
        convention). The installation executed is the one
        :func:`discover_langgraph` selects (explicit path,
        ``TEXTLAYOUT_LANGGRAPH``, or the ambient package), resolved
        through :func:`_import_langgraph`, so an isolated install
        pointed at by the environment is actually the one that runs.
        """

        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="langgraph",
                readiness_level=prepared.readiness_level,
                reason="Prepared langgraph run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = LangGraphInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="langgraph",
                readiness_level=prepared.readiness_level,
                reason=f"langgraph probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="langgraph",
                readiness_level=prepared.readiness_level,
                reason=("LangGraph 1.2.25 is not installed; returning SKIPPED_SOLVER_ABSENT."),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # Static imports would make mypy resolve the optional
        # ``langgraph`` package, which is not installed in every CI
        # configuration (the lockfile pins 1.2.7, not the probe's
        # 1.2.25); importlib keeps the discovery lazy and the
        # adapter type-checkable. The import resolves through
        # discovery, so the selected isolated installation is the
        # one that runs (see _import_langgraph); it returns None
        # instead of raising when no installation is importable.
        graph_module = _import_selected("langgraph.graph")
        if graph_module is None:
            return SimulationResult(
                status="skipped",
                solver="langgraph",
                readiness_level=prepared.readiness_level,
                reason=(
                    "langgraph.graph is not importable (discovery "
                    "selected no installation); returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            points: list[tuple[float, float, float]] = [
                (float(p[0]), float(p[1]), float(p[2])) for p in inputs.box_points
            ]
            triangles: list[tuple[int, int, int]] = [
                (int(t[0]), int(t[1]), int(t[2])) for t in inputs.box_triangles
            ]
            # No LLM, no checkpointer, no randomness: the compiled
            # graph runs measure -> validate -> record in edge
            # order and returns the final state.
            compiled = _build_graph(graph_module, out)
            final_state = compiled.invoke(
                {
                    "points": [list(p) for p in points],
                    "triangles": [list(t) for t in triangles],
                    "node_trace": [],
                }
            )
            if not isinstance(final_state, dict):
                raise RuntimeError(
                    f"langgraph invoke returned {type(final_state).__name__}, not a state dict"
                )
            graph_volume = float(final_state["volume_um3"])
            graph_area = float(final_state["area_um2"])
            graph_bounds = _bounds_tuple(final_state["bounds_um"])
            graph_n_points = int(final_state["n_points"])
            graph_n_cells = int(final_state["n_cells"])
            graph_trace = tuple(str(v) for v in final_state["node_trace"])
            graph_gates_pass = bool(final_state["gates_pass"])
            probe_path = out / inputs.probe_file
            require_artifact(probe_path, "langgraph probe file")
            probe_bytes = probe_path.read_bytes()
            probe_sha = hashlib.sha256(probe_bytes).hexdigest()
            # Independent stdlib re-read of the file just written.
            parsed = parse_langgraph_probe(probe_bytes.decode("utf-8"))
            reread_probe_volume = float(parsed["volume_um3"])
            reread_probe_area = float(parsed["area_um2"])
            reread_probe_bounds = _bounds_tuple(parsed["bounds_um"])
            mesh_sha_value = mesh_sha(points, triangles)
            gates = gate_results(
                langgraph_version=langgraph_version() or "",
                graph_volume_um3=graph_volume,
                graph_area_um2=graph_area,
                graph_bounds_um=graph_bounds,
                graph_n_points=graph_n_points,
                graph_n_cells=graph_n_cells,
                graph_node_trace=graph_trace,
                reread_probe_volume_um3=reread_probe_volume,
                reread_probe_area_um2=reread_probe_area,
                reread_probe_bounds_um=reread_probe_bounds,
                reread_probe_n_points=int(parsed["n_points"]),
                reread_probe_n_cells=int(parsed["n_cells"]),
                reread_probe_node_trace=tuple(str(v) for v in parsed["node_trace"]),
                probe_bytes=len(probe_bytes),
            )
            record: dict[str, Any] = {
                "schema": "textlayout.langgraph-graph-run.v1",
                "engine": (
                    "LangGraph 1.2.25 LangGraphProbe: triangulated Box "
                    "(0,0,0)-(60,50,10); volume/area/bounds/n_points/n_cells; "
                    "langgraph.graph.StateGraph measure -> validate -> record "
                    "+ 'LangGraphProbe.json' write; stdlib JSON re-read"
                ),
                "producer": ("textlayout.solvers.langgraph_adapter.LangGraphAdapter.execute"),
                "langgraph_version": LANGGRAPH_VERSION,
                "langchain_core_version": _distribution_version("langchain-core"),
                "langgraph_checkpoint_version": _distribution_version("langgraph-checkpoint"),
                "langgraph_prebuilt_version": _distribution_version("langgraph-prebuilt"),
                "langgraph_sdk_version": _distribution_version("langgraph-sdk"),
                "pydantic_version": _distribution_version("pydantic"),
                "xxhash_version": _distribution_version("xxhash"),
                "wheel_sha256": LANGGRAPH_WHEEL_SHA256,
                "git_pin": LANGGRAPH_PIN,
                "component_name": inputs.component_name,
                "probe_file": inputs.probe_file,
                "probe_sha256": probe_sha,
                "probe_bytes": len(probe_bytes),
                "probe": {
                    "bytes": len(probe_bytes),
                    "sha256": probe_sha,
                },
                "mesh": {
                    "n_points": len(points),
                    "n_cells": len(triangles),
                    "points": [list(p) for p in points],
                    "triangles": [list(t) for t in triangles],
                },
                "mesh_sha256": mesh_sha_value,
                "probe_mesh_sha256": mesh_sha_value,
                "graph": {
                    "volume_um3": graph_volume,
                    "area_um2": graph_area,
                    "bounds_um": list(graph_bounds),
                    "n_points": graph_n_points,
                    "n_cells": graph_n_cells,
                    "node_trace": list(graph_trace),
                    "gates_pass": graph_gates_pass,
                },
                "reread_probe": {
                    "volume_um3": reread_probe_volume,
                    "area_um2": reread_probe_area,
                    "bounds_um": list(reread_probe_bounds),
                    "n_points": int(parsed["n_points"]),
                    "n_cells": int(parsed["n_cells"]),
                    "node_trace": [str(v) for v in parsed["node_trace"]],
                    "mesh_sha256": str(parsed["mesh_sha256"]),
                },
                "results": {
                    "graph_volume_um3": graph_volume,
                    "graph_area_um2": graph_area,
                    "graph_bounds_um": list(graph_bounds),
                    "graph_n_points": graph_n_points,
                    "graph_n_cells": graph_n_cells,
                    "graph_node_trace": list(graph_trace),
                    "graph_gates_pass": graph_gates_pass,
                    "reread_probe_volume_um3": reread_probe_volume,
                    "reread_probe_area_um2": reread_probe_area,
                    "reread_probe_bounds_um": list(reread_probe_bounds),
                    "reread_probe_n_points": int(parsed["n_points"]),
                    "reread_probe_n_cells": int(parsed["n_cells"]),
                    "reread_probe_node_trace": [str(v) for v in parsed["node_trace"]],
                    "reread_probe_schema_present": True,
                    "probe_bytes": len(probe_bytes),
                    "probe_sha256": probe_sha,
                    "probe_mesh_sha256": mesh_sha_value,
                    "rel_graph_volume_error": rel_err(graph_volume, BOX_VOLUME_UM3),
                    "rel_graph_area_error": rel_err(graph_area, BOX_AREA_UM2),
                    "rel_reread_probe_volume_error": rel_err(reread_probe_volume, BOX_VOLUME_UM3),
                    "rel_reread_probe_area_error": rel_err(reread_probe_area, BOX_AREA_UM2),
                    "return_code": 0,
                    "solver_success": True,
                    "runtime_seconds": time.perf_counter() - started,
                },
                "gates": {
                    "max_rel_box_error": GATE_MAX_REL_BOX_ERROR,
                    "max_rel_reread_error": GATE_MAX_REL_REREAD_ERROR,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    INPUT_FILE: hashlib.sha256(Path(artifacts["input"]).read_bytes()).hexdigest(),
                },
                "output_file_hashes": {
                    inputs.probe_file: probe_sha,
                },
            }
            run_path = out / RUN_FILE
            # Explicit LF bytes, as for the probe file above.
            run_path.write_bytes((json.dumps(record, indent=2) + "\n").encode("utf-8"))
            require_artifact(run_path, "langgraph run record")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="langgraph",
                readiness_level=prepared.readiness_level,
                reason=f"langgraph state-graph probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "graph_volume_um3": graph_volume,
            "graph_area_um2": graph_area,
            "graph_bounds_um": list(graph_bounds),
            "graph_n_points": graph_n_points,
            "graph_n_cells": graph_n_cells,
            "graph_node_trace": list(graph_trace),
            "graph_gates_pass": graph_gates_pass,
            "reread_probe_volume_um3": reread_probe_volume,
            "reread_probe_area_um2": reread_probe_area,
            "reread_probe_bounds_um": list(reread_probe_bounds),
            "reread_probe_n_points": int(parsed["n_points"]),
            "reread_probe_n_cells": int(parsed["n_cells"]),
            "reread_probe_node_trace": [str(v) for v in parsed["node_trace"]],
            "probe_bytes": len(probe_bytes),
            "probe_sha256": probe_sha,
            "probe_mesh_sha256": mesh_sha_value,
            "rel_graph_volume_error": rel_err(graph_volume, BOX_VOLUME_UM3),
            "rel_graph_area_error": rel_err(graph_area, BOX_AREA_UM2),
            "rel_reread_probe_volume_error": rel_err(reread_probe_volume, BOX_VOLUME_UM3),
            "rel_reread_probe_area_error": rel_err(reread_probe_area, BOX_AREA_UM2),
            "all_gates_pass": all_pass,
            "langgraph_version": LANGGRAPH_VERSION,
            "wheel_sha256": LANGGRAPH_WHEEL_SHA256,
            "git_pin": LANGGRAPH_PIN,
        }
        artifacts.update(
            {
                "run": str(out / RUN_FILE),
                "probe": str(out / inputs.probe_file),
            }
        )
        return SimulationResult(
            status="executed",
            solver="langgraph",
            readiness_level=4 if all_pass else 3,
            reason=(
                "LangGraph 1.2.25 state-graph probe executed; "
                "independently re-read volumes, areas, and bounds agree "
                "with the predeclared geometry within the gates, and "
                "with the graph's own final-state numbers; the probe "
                "file re-parses to the identical scalars and node trace."
                if all_pass
                else "LangGraph 1.2.25 state-graph probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                graph_volume,
                BOX_VOLUME_UM3,
                GATE_MAX_REL_BOX_ERROR * 100.0,
                "langgraph state-graph volume vs predeclared 30000.0 um^3",
            ),
            warnings=(
                "Fixed state-graph probe only; checkpointers, durable "
                "execution, the LangGraph Platform / Server, interrupts, "
                "human-in-the-loop, subgraphs, the prebuilt agent loop, "
                "streaming, and any full-toolkit claim are out of scope "
                "-- see docs/integrations/langgraph.md.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"langgraph {LANGGRAPH_VERSION}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> LangGraphRunAssessment:
        """Read a ``langgraph_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"langgraph run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("langgraph run record is not a JSON object")
        return assess_langgraph_run(record)

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result re-validates from its own data.

        The cached ``all_gates_pass`` flag is necessary but never
        sufficient: the numbers are recomputed against the analytic
        constants, and the retained run record and probe file must
        exist and be non-empty (see
        :func:`_validated_quantity_evidence`).
        """

        return _validated_quantity_evidence(result) is not None

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the LangGraph 1.2.25 state-graph
        probe (one triangulated 60 x 50 x 10 um box) threads the
        box's quantities through ``measure`` -> ``validate`` ->
        ``record`` and writes a probe file whose independently
        re-read volumes, areas, and bounds agree with the
        predeclared geometry and with the graph's own final-state
        numbers within the stated gates. No checkpointer, durable
        execution, LangGraph Platform / Server, interrupt,
        human-in-the-loop, subgraph, prebuilt agent loop,
        streaming, or full-toolkit claim is implied.

        Promotion to ``PHYSICS_VERIFIED`` is routed through the
        shared evidence contract: the headline quantity is built as
        a :class:`QuantityEvidence` (whose validator enforces
        file existence, finite values, and error within tolerance)
        and the validated record is included as
        ``quantity_evidence``. An executed result that fails that
        validation is ``SIMULATION_INVALID``, however its cached
        ``all_gates_pass`` flag reads.
        """

        quantity_evidence: dict[str, Any] | None = None
        if result.status == "skipped":
            status = EvidenceStatus.SKIPPED_SOLVER_ABSENT
        elif result.status == "prepared":
            status = EvidenceStatus.SIMULATION_INPUT_PREPARED
        elif result.status == "failed":
            status = EvidenceStatus.FAILED
        elif result.status == "executed":
            validated = _validated_quantity_evidence(result)
            if validated is not None:
                status = EvidenceStatus.PHYSICS_VERIFIED
                quantity_evidence = validated.model_dump(mode="json")
            else:
                status = EvidenceStatus.SIMULATION_INVALID
        else:
            status = EvidenceStatus.FAILED
        return {
            "schema": "textlayout.langgraph-adapter-evidence.v1",
            "solver": "langgraph",
            "required_langgraph_version": LANGGRAPH_VERSION,
            "langgraph_version": LANGGRAPH_VERSION,
            "wheel_sha256": LANGGRAPH_WHEEL_SHA256,
            "source_pin": LANGGRAPH_PIN,
            "quantity": "langgraph state-graph volume vs the "
            "predeclared 30000.0 um^3, with per-read volume, area, bounds, "
            "point/cell counts, and node trace independently re-read from the "
            "LangGraph probe file, plus the graph's own final-state numbers "
            "and the node-trace checks",
            "gates": {
                "max_rel_box_error": GATE_MAX_REL_BOX_ERROR,
                "max_rel_reread_error": GATE_MAX_REL_REREAD_ERROR,
            },
            "quantity_evidence": quantity_evidence,
            "status": status,
        }
