"""LangGraph typed adapter: absent-tool honesty, state-graph execution, reference.

The deterministic tests run without LangGraph installed: they exercise
the missing-module path, the strict LangGraph probe JSON parser on
canned strings and the retained real file, the divergence-theorem
volume and triangle-area recomputation, the predeclared geometry
truth, and the adapter's run path behind a fake ``langgraph`` /
``langgraph.graph`` module whose StateGraph runs the adapter's real
nodes in edge order. The live test runs the adapter against the
real pinned LangGraph 1.2.25; it runs whenever the pinned package
is importable and skips (never fails) when it is absent -- LangGraph
is a core dependency locked at 1.2.7 in ``uv.lock``, while this probe
pins 1.2.25, so CI installs 1.2.7 and the live test skips there
(like Plotly's, which is not in any extra and skips in CI).
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.machinery
import importlib.util
import json
import sys
import types
from pathlib import Path
from typing import Any, TypedDict

import pytest

from textlayout.integrations import load_targets
from textlayout.integrations.inventory import (
    FOUND,
    MISSING,
    ToolProbeSpec,
    load_probe_specs,
    probe_target,
)
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult
from textlayout.solvers.langgraph_adapter import (
    BOX_AREA_UM2,
    BOX_BOUNDS_UM,
    BOX_BOUNDS_XYZ_UM,
    BOX_N_CELLS,
    BOX_N_POINTS,
    BOX_POINTS,
    BOX_TRIANGLES,
    BOX_VOLUME_UM3,
    COMPONENT_NAME,
    GATE_MAX_REL_BOX_ERROR,
    GATE_MAX_REL_REREAD_ERROR,
    INPUT_FILE,
    LANGGRAPH_CHECKPOINT_VERSION,
    LANGGRAPH_ENV_VAR,
    LANGGRAPH_PIN,
    LANGGRAPH_PREBUILT_VERSION,
    LANGGRAPH_SDIST_SHA256,
    LANGGRAPH_SDK_VERSION,
    LANGGRAPH_TARBALL_SHA256,
    LANGGRAPH_VERSION,
    LANGGRAPH_WHEEL_SHA256,
    LANGCHAIN_CORE_VERSION,
    NODE_TRACE,
    PROBE_FILE,
    PYDANTIC_VERSION,
    RUN_FILE,
    XXHASH_VERSION,
    LangGraphAdapter,
    assess_langgraph_run,
    default_input,
    discover_langgraph,
    gate_results,
    langgraph_available,
    langgraph_version,
    mesh_area_um2,
    mesh_bounds_um,
    mesh_sha,
    mesh_volume_um3,
    parse_langgraph_probe,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-05-065408"
RETAINED_RUN = EVIDENCE_DIR / "langgraph_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "langgraph_smoke_input.json"
RETAINED_PROBE = EVIDENCE_DIR / "LangGraphProbe.json"

REAL_PROBE_SHA256 = "70df1d8221e85c69dc552952f3cdffe216c076d67c2af37234d69bb0e5782ba1"
REAL_MESH_SHA256 = "d1ac795830612e3ef1ad8967bc0e2cbeca3a7cab12ef4ad88261241f068d26d4"
REAL_PROBE_BYTES = 452

#: The retained mesh's points and triangles, in file order.
EXPECTED_POINTS = list(BOX_POINTS)
EXPECTED_TRIANGLES = list(BOX_TRIANGLES)

#: Minimal LangGraphProbe JSON carrying a tetrahedron's numbers:
#: points (0,0,0), (60,0,0), (0,50,0), (0,0,10). Volume
#: |det|/6 = 5000.0 um^3; faces 1500 + 300 + 250 + 1550 =
#: 3600.0 um^2. The node trace is the predeclared order and the
#: mesh hash is recomputed from the tetrahedron's own mesh.
TETRA_POINTS = [(0.0, 0.0, 0.0), (60.0, 0.0, 0.0), (0.0, 50.0, 0.0), (0.0, 0.0, 10.0)]
TETRA_TRIANGLES = [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)]


def _tetra_probe_text() -> str:
    return json.dumps(
        {
            "schema": "textlayout.langgraph-probe.v1",
            "component_name": "LangGraphProbe",
            "langgraph_version": "1.2.25",
            "node_trace": ["measure", "validate", "record"],
            "volume_um3": 5000.0,
            "area_um2": 3600.0,
            "bounds_um": [0.0, 60.0, 0.0, 50.0, 0.0, 10.0],
            "n_points": 4,
            "n_cells": 4,
            "mesh_sha256": mesh_sha(TETRA_POINTS, TETRA_TRIANGLES),
            "gates_pass": True,
        },
        indent=2,
    )


def _neutralize_langgraph_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient LangGraph discovery surface for hermetic tests.

    LangGraph is discovered from ``TEXTLAYOUT_LANGGRAPH`` and from the
    importable ``langgraph`` package. Both are neutralized here; the
    hermetic tests below must not depend on a LangGraph install that
    happens to be installed on the machine running the suite.
    ``sys.modules["langgraph"] = None`` makes ``find_spec`` raise
    ``ModuleNotFoundError``, which discovery reports as absent.
    The ``langgraph.graph`` submodule is neutralized too, so no
    cached submodule can leak into the absent path.
    """

    monkeypatch.delenv(LANGGRAPH_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "langgraph", None)
    monkeypatch.setitem(sys.modules, "langgraph.graph", None)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``LangGraphAdapter.prepare``."""

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="LangGraphProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _retained_run_record() -> dict[str, Any]:
    """The retained ``langgraph_run.json`` record, freshly parsed."""

    return json.loads(RETAINED_RUN.read_text(encoding="utf-8"))


def _gate_kwargs(**overrides: Any) -> dict[str, Any]:
    """Keyword arguments for :func:`gate_results` on the real run."""

    kwargs: dict[str, Any] = {
        "langgraph_version": "1.2.25",
        "graph_volume_um3": BOX_VOLUME_UM3,
        "graph_area_um2": BOX_AREA_UM2,
        "graph_bounds_um": BOX_BOUNDS_XYZ_UM,
        "graph_n_points": BOX_N_POINTS,
        "graph_n_cells": BOX_N_CELLS,
        "graph_node_trace": NODE_TRACE,
        "reread_probe_volume_um3": BOX_VOLUME_UM3,
        "reread_probe_area_um2": BOX_AREA_UM2,
        "reread_probe_bounds_um": BOX_BOUNDS_XYZ_UM,
        "reread_probe_n_points": BOX_N_POINTS,
        "reread_probe_n_cells": BOX_N_CELLS,
        "reread_probe_node_trace": NODE_TRACE,
        "probe_bytes": REAL_PROBE_BYTES,
    }
    kwargs.update(overrides)
    return kwargs


# --- Fake LangGraph stack (deterministic, no real LangGraph) ------------------

#: Source of the fake ``langgraph`` package written on disk by
#: :func:`_fake_isolated_langgraph_package`. The fake mirrors the real
#: 1.2.25 semantics the adapter depends on: ``langgraph.graph`` exposes
#: ``StateGraph``, ``START`` and ``END``; the fake StateGraph runs the
#: adapter's real node callables in edge order from START, merging each
#: node's returned dict into the state, and ``invoke`` returns the final
#: state dict. When ``_WRONG`` is set, the returned final state carries
#: volume 1.0 while the probe file the record node wrote still holds the
#: correct number -- the re-read then disagrees with the graph numbers
#: and the gates fail. The fake package sets ``__version__`` so the
#: adapter's version read succeeds without distribution metadata; the
#: real LangGraph 1.2.25 ships as a namespace package with no
#: ``__version__`` attribute (the adapter reads it from metadata in
#: that case, and honours a present ``__version__`` for older/newer
#: releases and test fakes).
_FAKE_INIT_SRC = '''"""Fake isolated langgraph package."""

__version__ = "{version}"
'''

_FAKE_GRAPH_SRC = '''"""Fake langgraph.graph."""

from __future__ import annotations

START = "__start__"
END = "__end__"

_WRONG = {wrong!r}


class _Compiled:
    """Fake compiled graph: walks edges from START in order."""

    def __init__(self, nodes, edges):
        self._nodes = nodes
        self._edges = edges

    def invoke(self, state):
        current_state = dict(state)
        current = START
        seen = set()
        while True:
            nxt = [dst for (src, dst) in self._edges if src == current]
            if not nxt:
                break
            current = nxt[0]
            if current == END:
                break
            if current in seen:
                break
            seen.add(current)
            updates = self._nodes[current](current_state) or {}
            current_state.update(updates)
        if _WRONG:
            current_state["volume_um3"] = 1.0
        return current_state


class StateGraph:
    """Fake ``langgraph.graph.StateGraph`` running nodes in edge order."""

    def __init__(self, state_schema):
        _ = state_schema
        self._nodes = {}
        self._edges = []

    def add_node(self, name, fn):
        self._nodes[name] = fn

    def add_edge(self, src, dst):
        self._edges.append((src, dst))

    def compile(self):
        return _Compiled(self._nodes, self._edges)
'''


def _fake_isolated_langgraph_package(
    root: Path, *, version: str = "1.2.25", wrong: bool = False
) -> Path:
    """Write a fake isolated LangGraph package on disk under ``root``.

    The fake package implements ``langgraph.graph`` with a StateGraph
    that runs the adapter's real nodes in edge order. When ``wrong``
    is set, the returned final state reads volume 1.0 while the
    probe file still holds the correct number, so the adapter's
    re-read disagrees with its own graph numbers.
    """

    pkg_dir = root / "langgraph"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "__init__.py").write_text(
        _FAKE_INIT_SRC.replace("{version}", version), encoding="utf-8"
    )
    (pkg_dir / "graph.py").write_text(
        _FAKE_GRAPH_SRC.replace("{wrong!r}", repr(wrong)), encoding="utf-8"
    )
    return root


def _install_fake_langgraph(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, wrong: bool = False
) -> dict[str, types.ModuleType]:
    """Install fake ``langgraph`` / ``langgraph.graph``.

    The fake package is written on disk by
    :func:`_fake_isolated_langgraph_package` and then loaded into
    ``sys.modules`` from those files, so the fake can never drift
    apart from the on-disk package.
    """

    root = _fake_isolated_langgraph_package(tmp_path / "fake-langgraph", wrong=wrong)
    pkg_dir = root / "langgraph"
    # The adapter inserts the discovered location on sys.path; keep
    # that mutation test-local by snapshotting the list for
    # monkeypatch to restore. Without this, the on-disk stub package
    # would shadow the real LangGraph in later tests -- including the
    # live test, which must run the real 1.2.25.
    monkeypatch.setattr(sys, "path", list(sys.path))

    fake = types.ModuleType("langgraph")
    fake.__version__ = "1.2.25"
    fake.__spec__ = importlib.machinery.ModuleSpec(
        "langgraph", loader=None, origin=str(pkg_dir / "__init__.py")
    )
    fake.__path__ = [str(pkg_dir)]
    fake.__file__ = str(pkg_dir / "__init__.py")
    monkeypatch.setitem(sys.modules, "langgraph", fake)
    modules: dict[str, types.ModuleType] = {"langgraph": fake}
    spec = importlib.util.spec_from_file_location("langgraph.graph", pkg_dir / "graph.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "langgraph.graph", module)
    spec.loader.exec_module(module)
    modules["langgraph.graph"] = module
    return modules


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_langgraph_is_a_python_only_probe() -> None:
    spec = load_probe_specs()[97]
    assert spec.modules == ("langgraph",)
    assert spec.executables == ()
    assert spec.env_var is None
    assert spec.kind == "python"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 97)
    spec = ToolProbeSpec(target_id=97, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(LANGGRAPH_ENV_VAR, raising=False)
    _install_fake_langgraph(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 97)
    probe = probe_target(target, load_probe_specs()[97], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None and probe.path.endswith("__init__.py")


# --- Adapter shape and absent-module honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = LangGraphAdapter()
    assert adapter.name == "langgraph"
    for method in (
        "discover",
        "available",
        "prepare",
        "execute",
        "run",
        "parse",
        "verify",
        "to_evidence",
    ):
        assert callable(getattr(adapter, method))


def test_absent_langgraph_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_langgraph_discovery(monkeypatch)
    assert discover_langgraph() is None
    assert langgraph_version() is None
    assert langgraph_available() is False
    adapter = LangGraphAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "langgraph"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / INPUT_FILE).is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_langgraph_version"] == LANGGRAPH_VERSION
    assert evidence["wheel_sha256"] == LANGGRAPH_WHEEL_SHA256
    assert evidence["source_pin"] == LANGGRAPH_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_langgraph_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = LangGraphAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_langgraph_discovery(monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="langgraph", readiness_level=2, reason="no dir"
    )
    result = LangGraphAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


def test_discovery_handles_a_namespace_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LangGraph 1.2.25 ships with no top-level ``__init__.py``.

    Discovery must find a namespace package: a directory carrying
    the ``langgraph/graph`` subpackage counts as a package location
    even without a top-level ``__init__.py``, and ``find_spec``
    reports such a package with origin None and search locations.
    The version still comes from distribution metadata, which a
    bare namespace fake has none of, so availability stays False
    here -- discovery and version are separate checks.
    """

    root = tmp_path / "ns-root"
    pkg_dir = root / "langgraph"
    graph_dir = pkg_dir / "graph"
    graph_dir.mkdir(parents=True)
    (graph_dir / "__init__.py").write_text(
        "START = '__start__'\nEND = '__end__'\n", encoding="utf-8"
    )
    # The adapter's import below caches the namespace package in
    # sys.modules and mutates sys.path; keep both test-local so
    # later tests re-discover the real install.
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.delitem(sys.modules, "langgraph", raising=False)
    monkeypatch.delitem(sys.modules, "langgraph.graph", raising=False)
    monkeypatch.setenv(LANGGRAPH_ENV_VAR, str(root))
    assert discover_langgraph() == str(pkg_dir)
    assert langgraph_version() is None
    assert langgraph_available() is False


# --- Exact reference (source-backed geometric comparison) --------------------


def test_exact_reference_matches_predeclared_values() -> None:
    assert BOX_N_POINTS == 8
    assert BOX_N_CELLS == 12
    assert BOX_VOLUME_UM3 == pytest.approx(30000.0)
    assert BOX_AREA_UM2 == pytest.approx(8200.0)
    assert BOX_BOUNDS_UM == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
    assert BOX_BOUNDS_XYZ_UM == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
    assert COMPONENT_NAME == "LangGraphProbe"
    assert PROBE_FILE == "LangGraphProbe.json"
    assert RUN_FILE == "langgraph_run.json"
    assert INPUT_FILE == "langgraph_smoke_input.json"
    assert NODE_TRACE == ("measure", "validate", "record")
    assert LANGGRAPH_VERSION == "1.2.25"
    assert LANGGRAPH_PIN == "c8a9bdda08070810f3f138f7d8f86236adc9a3bd"
    assert LANGGRAPH_WHEEL_SHA256 == (
        "0a715309a4b379e5006f0bd0226f8c11cf7d8a18e09c5dbaed82d153d639965c"
    )
    assert LANGGRAPH_SDIST_SHA256 == (
        "7bc29df1258c46fb4d55dcfa0f9fb5aae4753741569ba8843ac74c1d21e1b119"
    )
    assert LANGGRAPH_TARBALL_SHA256 == (
        "ab37a7431c61fe421a5cc7c27e2eb01d9244d2682efba545725f13f911523c64"
    )
    assert LANGCHAIN_CORE_VERSION == "1.9.1"
    assert LANGGRAPH_CHECKPOINT_VERSION == "4.3.2"
    assert LANGGRAPH_PREBUILT_VERSION == "1.1.3"
    assert LANGGRAPH_SDK_VERSION == "0.4.14"
    assert PYDANTIC_VERSION == "2.14.4"
    assert XXHASH_VERSION == "4.1.0"
    assert GATE_MAX_REL_BOX_ERROR == 1e-9
    assert GATE_MAX_REL_REREAD_ERROR == 1e-9
    assert mesh_volume_um3(list(BOX_POINTS), list(BOX_TRIANGLES)) == pytest.approx(30000.0)
    assert mesh_area_um2(list(BOX_POINTS), list(BOX_TRIANGLES)) == pytest.approx(8200.0)
    assert mesh_bounds_um(list(BOX_POINTS)) == BOX_BOUNDS_XYZ_UM
    assert mesh_sha(list(BOX_POINTS), list(BOX_TRIANGLES)) == REAL_MESH_SHA256


def test_retained_input_parses_as_default_input() -> None:
    data = json.loads(RETAINED_INPUT.read_text(encoding="utf-8"))
    assert data == default_input().model_dump(mode="json")


def test_probe_parser_reads_retained_probe() -> None:
    parsed = parse_langgraph_probe(RETAINED_PROBE.read_text(encoding="utf-8"))
    assert parsed["volume_um3"] == pytest.approx(BOX_VOLUME_UM3)
    assert parsed["area_um2"] == pytest.approx(BOX_AREA_UM2)
    assert tuple(parsed["bounds_um"]) == BOX_BOUNDS_XYZ_UM
    assert parsed["n_points"] == BOX_N_POINTS
    assert parsed["n_cells"] == BOX_N_CELLS
    assert tuple(parsed["node_trace"]) == NODE_TRACE
    assert parsed["mesh_sha256"] == REAL_MESH_SHA256
    assert parsed["gates_pass"] is True


def test_probe_parser_reads_tetrahedron_probe() -> None:
    parsed = parse_langgraph_probe(_tetra_probe_text())
    assert parsed["volume_um3"] == pytest.approx(5000.0)
    assert parsed["area_um2"] == pytest.approx(3600.0)
    assert tuple(parsed["bounds_um"]) == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
    assert parsed["n_points"] == 4
    assert parsed["n_cells"] == 4
    assert tuple(parsed["node_trace"]) == NODE_TRACE


def test_probe_parser_rejects_garbage() -> None:
    with pytest.raises(ValueError, match="not valid JSON"):
        parse_langgraph_probe("this is not a langgraph probe\n")


def test_probe_parser_rejects_truncated() -> None:
    text = RETAINED_PROBE.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="not valid JSON"):
        parse_langgraph_probe(text[: len(text) // 2])


def test_probe_parser_rejects_wrong_component() -> None:
    wrong = RETAINED_PROBE.read_text(encoding="utf-8").replace("LangGraphProbe", "OtherProbe")
    with pytest.raises(ValueError, match="component is not"):
        parse_langgraph_probe(wrong)


def test_probe_parser_rejects_missing_field() -> None:
    record = json.loads(RETAINED_PROBE.read_text(encoding="utf-8"))
    del record["n_cells"]
    with pytest.raises(ValueError, match="keys mismatch"):
        parse_langgraph_probe(json.dumps(record))


def test_probe_parser_rejects_wrong_trace() -> None:
    record = json.loads(RETAINED_PROBE.read_text(encoding="utf-8"))
    record["node_trace"] = ["measure", "record", "validate"]
    with pytest.raises(ValueError, match="node trace"):
        parse_langgraph_probe(json.dumps(record))


def test_probe_parser_rejects_wrong_version() -> None:
    record = json.loads(RETAINED_PROBE.read_text(encoding="utf-8"))
    record["langgraph_version"] = "1.2.24"
    with pytest.raises(ValueError, match="version is not"):
        parse_langgraph_probe(json.dumps(record))


def test_probe_parser_rejects_wrong_schema() -> None:
    record = json.loads(RETAINED_PROBE.read_text(encoding="utf-8"))
    record["schema"] = "textlayout.other.v1"
    with pytest.raises(ValueError, match="schema is not"):
        parse_langgraph_probe(json.dumps(record))


def test_probe_parser_rejects_failed_gates() -> None:
    record = json.loads(RETAINED_PROBE.read_text(encoding="utf-8"))
    record["gates_pass"] = False
    with pytest.raises(ValueError, match="gates_pass is not true"):
        parse_langgraph_probe(json.dumps(record))


def test_probe_parser_rejects_non_finite_values() -> None:
    text = RETAINED_PROBE.read_text(encoding="utf-8").replace("30000.0", "NaN")
    with pytest.raises(ValueError, match="not finite"):
        parse_langgraph_probe(text)


def test_probe_parser_rejects_extra_key() -> None:
    record = json.loads(RETAINED_PROBE.read_text(encoding="utf-8"))
    record["surprise"] = 1
    with pytest.raises(ValueError, match="keys mismatch"):
        parse_langgraph_probe(json.dumps(record))


# --- Gates -------------------------------------------------------------------


def test_gate_results_match_real_run() -> None:
    gates = gate_results(**_gate_kwargs())
    assert len(gates) == 16
    assert all(gates.values())


def test_gate_results_reject_a_wrong_volume() -> None:
    gates = gate_results(**_gate_kwargs(graph_volume_um3=15000.0))
    assert len(gates) == 16
    assert gates["graph_volume_within_1e-9"] is False


def test_gate_results_reject_a_wrong_reread_volume() -> None:
    gates = gate_results(**_gate_kwargs(reread_probe_volume_um3=1.0))
    assert gates["reread_probe_volume_within_1e-9"] is False
    assert gates["reread_probe_matches_graph_volume_within_1e-9"] is False


def test_gate_results_reject_a_wrong_trace() -> None:
    gates = gate_results(**_gate_kwargs(graph_node_trace=("measure", "record", "validate")))
    assert gates["graph_node_trace_is_measure_validate_record"] is False
    gates = gate_results(**_gate_kwargs(reread_probe_node_trace=("measure", "record", "validate")))
    assert gates["reread_probe_node_trace_matches"] is False


# --- Fake-module execution ---------------------------------------------------


def test_fake_langgraph_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(LANGGRAPH_ENV_VAR, raising=False)
    _install_fake_langgraph(monkeypatch, tmp_path)
    adapter = LangGraphAdapter()
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 4
    quantities = result.extracted_quantities
    assert quantities["graph_volume_um3"] == pytest.approx(30000.0)
    assert quantities["graph_area_um2"] == pytest.approx(8200.0)
    assert quantities["graph_n_points"] == 8
    assert quantities["graph_n_cells"] == 12
    assert quantities["graph_node_trace"] == ["measure", "validate", "record"]
    assert quantities["graph_gates_pass"] is True
    assert quantities["reread_probe_volume_um3"] == pytest.approx(30000.0)
    assert quantities["reread_probe_area_um2"] == pytest.approx(8200.0)
    assert quantities["reread_probe_node_trace"] == ["measure", "validate", "record"]
    assert quantities["probe_mesh_sha256"] == REAL_MESH_SHA256
    assert quantities["probe_bytes"] > 0
    assert quantities["langgraph_version"] == "1.2.25"
    assert quantities["all_gates_pass"] is True
    assert result.target_comparison is not None
    assert result.target_comparison["extracted"] == pytest.approx(30000.0)
    assert result.target_comparison["target"] == pytest.approx(30000.0)
    assert result.target_comparison["error_pct"] == pytest.approx(0.0)
    assert result.target_comparison["tolerance_pct"] == pytest.approx(1e-7)
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assert result.artifacts["run"] == str(tmp_path / "probe-run" / RUN_FILE)
    assert Path(result.artifacts["run"]).is_file()
    assert Path(result.artifacts["probe"]).is_file()
    # The fake-written probe re-parses to the same numbers.
    probe_bytes = (tmp_path / "probe-run" / PROBE_FILE).read_bytes()
    assert quantities["probe_bytes"] == len(probe_bytes)
    assert quantities["probe_sha256"] == hashlib.sha256(probe_bytes).hexdigest()
    # Explicit LF bytes on every platform: Path.write_text would
    # translate "\n" to "\r\n" on Windows and change the artifact.
    assert b"\r" not in probe_bytes
    assert parse_langgraph_probe(probe_bytes.decode("utf-8"))["volume_um3"] == pytest.approx(
        30000.0
    )


def test_fake_langgraph_wrong_volume_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(LANGGRAPH_ENV_VAR, raising=False)
    _install_fake_langgraph(monkeypatch, tmp_path, wrong=True)
    adapter = LangGraphAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 3
    assert result.extracted_quantities["graph_volume_um3"] == pytest.approx(1.0)
    assert result.extracted_quantities["reread_probe_volume_um3"] == pytest.approx(30000.0)
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is False
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_verify_rejects_replaced_probe_with_different_mesh_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A valid-schema probe with the expected scalars but a
    different mesh hash must not verify, even when its file hash
    and byte count are re-registered consistently (Codex review
    on PR #96: the parsed mesh hash was never compared with the
    run's recomputed mesh hash)."""

    monkeypatch.delenv(LANGGRAPH_ENV_VAR, raising=False)
    _install_fake_langgraph(monkeypatch, tmp_path)
    adapter = LangGraphAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True

    probe_path = tmp_path / "probe-run" / PROBE_FILE
    probe = json.loads(probe_path.read_text(encoding="utf-8"))
    probe["mesh_sha256"] = "0" * 64
    probe_bytes = json.dumps(probe, indent=2).encode("utf-8") + b"\n"
    probe_path.write_bytes(probe_bytes)
    new_sha = hashlib.sha256(probe_bytes).hexdigest()

    # Re-register the replacement consistently: the retained run
    # record's probe entry and the in-memory quantities both name
    # the new file's hash and byte count.
    run_path = tmp_path / "probe-run" / RUN_FILE
    record = json.loads(run_path.read_text(encoding="utf-8"))
    record["probe_sha256"] = new_sha
    record["probe_bytes"] = len(probe_bytes)
    record["probe"]["sha256"] = new_sha
    record["probe"]["bytes"] = len(probe_bytes)
    record["results"]["probe_sha256"] = new_sha
    record["results"]["probe_bytes"] = len(probe_bytes)
    run_path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    result.extracted_quantities["probe_sha256"] = new_sha
    result.extracted_quantities["probe_bytes"] = len(probe_bytes)

    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_verify_rejects_probe_hash_mismatch_with_retained_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The probe file's hash must match the retained run record's
    probe entry, not only the in-memory quantities (Codex review
    on PR #96): forging the record's probe hash alone must fail
    verification even when the probe file and the in-memory
    quantities still agree."""

    monkeypatch.delenv(LANGGRAPH_ENV_VAR, raising=False)
    _install_fake_langgraph(monkeypatch, tmp_path)
    adapter = LangGraphAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True

    run_path = tmp_path / "probe-run" / RUN_FILE
    record = json.loads(run_path.read_text(encoding="utf-8"))
    record["probe"]["sha256"] = "f" * 64
    run_path.write_text(json.dumps(record, indent=2), encoding="utf-8")

    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_parse_retained_run_matches_truth() -> None:
    assessment = LangGraphAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.graph_volume_um3 == pytest.approx(30000.0)
    assert assessment.graph_area_um2 == pytest.approx(8200.0)
    assert assessment.graph_n_points == 8
    assert assessment.graph_n_cells == 12
    assert assessment.graph_node_trace == NODE_TRACE
    assert assessment.reread_probe_volume_um3 == pytest.approx(30000.0)
    assert assessment.reread_probe_area_um2 == pytest.approx(8200.0)
    assert assessment.reread_probe_node_trace == NODE_TRACE
    assert assessment.probe_bytes == REAL_PROBE_BYTES
    assert assessment.rel_graph_volume_error == pytest.approx(0.0)
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_files_match_run_record() -> None:
    assessment = LangGraphAdapter().parse(RETAINED_RUN)
    assert assessment.probe_bytes == RETAINED_PROBE.stat().st_size
    assert hashlib.sha256(RETAINED_PROBE.read_bytes()).hexdigest() == REAL_PROBE_SHA256


def test_assess_ignores_the_record_flag() -> None:
    """The record's own ``all_gates_pass`` flag is recomputed, not trusted."""

    record = _retained_run_record()
    record["all_gates_pass"] = False
    assert assess_langgraph_run(record).all_gates_pass is True


def test_assess_rejects_tampered_graph_volume() -> None:
    record = _retained_run_record()
    record["graph"]["volume_um3"] = 25000.0
    assert assess_langgraph_run(record).all_gates_pass is False


def test_assess_rejects_tampered_reread_volume() -> None:
    record = _retained_run_record()
    record["results"]["reread_probe_volume_um3"] = 25000.0
    assert assess_langgraph_run(record).all_gates_pass is False


def test_assess_rejects_tampered_reread_counts() -> None:
    """The readback counts are judged as recorded, not substituted.

    Changing the recorded readback point/cell counts (in both the
    ``results`` block and the ``reread_probe`` block) must fail the
    assessment: the gates judge the recorded values, and the
    consistency checks require them to match the recomputed mesh
    counts. Passing the mesh counts to the probe gates instead
    would certify this record.
    """

    record = _retained_run_record()
    record["results"]["reread_probe_n_points"] = 1
    record["results"]["reread_probe_n_cells"] = 1
    record["reread_probe"]["n_points"] = 1
    record["reread_probe"]["n_cells"] = 1
    assert assess_langgraph_run(record).all_gates_pass is False

    record = _retained_run_record()
    record["results"]["reread_probe_n_points"] = 1
    assert assess_langgraph_run(record).all_gates_pass is False


def test_assess_rejects_tampered_node_trace() -> None:
    record = _retained_run_record()
    record["results"]["reread_probe_node_trace"] = ["measure", "record", "validate"]
    record["reread_probe"]["node_trace"] = ["measure", "record", "validate"]
    assert assess_langgraph_run(record).all_gates_pass is False

    record = _retained_run_record()
    record["graph"]["node_trace"] = ["measure", "record", "validate"]
    assert assess_langgraph_run(record).all_gates_pass is False


def test_assess_rejects_tampered_mesh() -> None:
    record = _retained_run_record()
    record["mesh"]["points"][0] = [1.0, 0.0, 0.0]
    assert assess_langgraph_run(record).all_gates_pass is False


def test_assess_rejects_tampered_mesh_sha() -> None:
    record = _retained_run_record()
    record["mesh_sha256"] = "0" * 64
    assert assess_langgraph_run(record).all_gates_pass is False


def test_assess_rejects_tampered_probe_mesh_sha() -> None:
    record = _retained_run_record()
    record["probe_mesh_sha256"] = "0" * 64
    assert assess_langgraph_run(record).all_gates_pass is False


def test_assess_rejects_missing_fields() -> None:
    with pytest.raises(ValueError, match="missing required fields"):
        assess_langgraph_run({})


# --- Live execution (requires real LangGraph 1.2.25) -------------------------


@pytest.mark.skipif(
    not langgraph_available(),
    reason="LangGraph 1.2.25 is not available (live test runs only against the pinned install)",
)
def test_live_langgraph_run(tmp_path: Path) -> None:
    adapter = LangGraphAdapter()
    assert adapter.available() is True
    assert langgraph_version() == "1.2.25"
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 4
    quantities = result.extracted_quantities
    assert quantities["graph_volume_um3"] == pytest.approx(30000.0)
    assert quantities["graph_area_um2"] == pytest.approx(8200.0)
    assert quantities["graph_n_points"] == 8
    assert quantities["graph_n_cells"] == 12
    assert quantities["graph_node_trace"] == ["measure", "validate", "record"]
    assert quantities["reread_probe_volume_um3"] == pytest.approx(30000.0)
    assert quantities["reread_probe_area_um2"] == pytest.approx(8200.0)
    assert quantities["probe_mesh_sha256"] == REAL_MESH_SHA256
    assert quantities["probe_sha256"] == REAL_PROBE_SHA256
    assert quantities["probe_bytes"] == REAL_PROBE_BYTES
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
