"""NetworkX typed adapter: absent-tool honesty, graph probe, reference.

The deterministic tests run without NetworkX installed: they exercise
the missing-module path, the hand-computed graph expectations, the
strict run-record assessment on canned and tampered records, and the
adapter's run path behind a fake ``networkx`` module whose ``Graph``
is backed by plain dicts and whose package directory is real on disk
under ``tmp_path`` (a placeholder path does not survive Windows path
normalisation). The live test runs the adapter against the real pinned
NetworkX 3.7; it runs whenever the pinned package is importable and
skips (never fails) when it is absent -- NetworkX is not a dependency
of the repository (absent from ``pyproject.toml``), and the CI test job
installs no extras, so the live test skips in CI and runs locally
where the pinned package is installed.
"""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
import sys
import types
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from textlayout.integrations import load_targets
from textlayout.integrations.inventory import (
    FOUND,
    MISSING,
    load_probe_specs,
    probe_target,
)
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult
from textlayout.solvers.networkx_adapter import (
    EDGES,
    EXPECTED_BETWEENNESS_CENTRALITY,
    EXPECTED_DEGREE_CENTRALITY,
    EXPECTED_MST_EDGES,
    EXPECTED_MST_TOTAL_MHZ,
    EXPECTED_SHORTEST_DRIVE_QUBIT,
    EXPECTED_SHORTEST_DRIVE_QUBIT_MHZ,
    EXPECTED_SHORTEST_DRIVE_READOUT,
    EXPECTED_SHORTEST_DRIVE_READOUT_MHZ,
    NETWORKX_PIN,
    NETWORKX_VERSION,
    NETWORKX_WHEEL_SHA256,
    NODES,
    NetworkxAdapter,
    NetworkxInput,
    assess_networkx_run,
    default_input,
    discover_networkx,
    gate_results,
    networkx_available,
    networkx_version,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-07-112637"
RETAINED_RUN = EVIDENCE_DIR / "networkx_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "networkx_smoke_input.json"
RETAINED_GRAPH = EVIDENCE_DIR / "networkx_graph.json"
RETAINED_REPEAT_RUN = EVIDENCE_DIR / "repeat-networkx_run.json"


def _spec_kwargs() -> dict[str, Any]:
    return {
        "spec": LayoutSpec(component="NetworkxProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _canned_run_record() -> dict[str, Any]:
    """A well-formed run record carrying the hand-computed truth."""

    return {
        "schema": "textlayout.networkx-run.v1",
        "networkx_version": NETWORKX_VERSION,
        "n_nodes": 5,
        "n_edges": 5,
        "components": [5],
        "shortest_drive_qubit_path": list(EXPECTED_SHORTEST_DRIVE_QUBIT),
        "shortest_drive_qubit_mhz": EXPECTED_SHORTEST_DRIVE_QUBIT_MHZ,
        "shortest_drive_readout_path": list(EXPECTED_SHORTEST_DRIVE_READOUT),
        "shortest_drive_readout_mhz": EXPECTED_SHORTEST_DRIVE_READOUT_MHZ,
        "degree_centrality": dict(EXPECTED_DEGREE_CENTRALITY),
        "betweenness_centrality": dict(EXPECTED_BETWEENNESS_CENTRALITY),
        "mst_edges": [list(e) for e in EXPECTED_MST_EDGES],
        "mst_total_mhz": EXPECTED_MST_TOTAL_MHZ,
        "graph_exact": True,
        "file_bytes": 1,
        "file_sha256": "a" * 64,
        "data_sha256": "b" * 64,
        "results": {"solver_success": True, "return_code": 0},
    }


# --- Hand-computed expectations (deterministic, no NetworkX) -----------------


def test_graph_has_five_nodes_five_edges() -> None:
    assert len(NODES) == 5
    assert len(EDGES) == 5
    assert {name for name, _ in NODES} == {
        "drive_port",
        "qubit",
        "resonator",
        "readout_port",
        "ground",
    }


def test_shortest_drive_readout_beats_direct_route() -> None:
    # Via ground: 20 + 30 + 40 + 50 = 140; via qubit-resonator: 170.
    assert EXPECTED_SHORTEST_DRIVE_READOUT_MHZ == 20 + 30 + 40 + 50
    assert EXPECTED_SHORTEST_DRIVE_READOUT_MHZ < 20 + 100 + 50
    assert list(EXPECTED_SHORTEST_DRIVE_READOUT) == [
        "drive_port",
        "qubit",
        "ground",
        "resonator",
        "readout_port",
    ]


def test_mst_drops_the_100_mhz_edge() -> None:
    assert EXPECTED_MST_TOTAL_MHZ == 20 + 30 + 40 + 50
    assert ("qubit", "resonator", 100) not in [tuple(e) for e in EXPECTED_MST_EDGES]
    assert len(EXPECTED_MST_EDGES) == 4


def test_centralities_are_exact_fractions() -> None:
    assert EXPECTED_DEGREE_CENTRALITY == {
        "drive_port": 0.25,
        "qubit": 0.75,
        "resonator": 0.75,
        "readout_port": 0.25,
        "ground": 0.5,
    }
    assert EXPECTED_BETWEENNESS_CENTRALITY == {
        "drive_port": 0.0,
        "qubit": 0.5,
        "resonator": 0.5,
        "readout_port": 0.0,
        "ground": 0.0,
    }


def test_default_input_validates() -> None:
    inputs = default_input()
    assert inputs.networkx_version == NETWORKX_VERSION
    assert inputs.wheel_sha256 == NETWORKX_WHEEL_SHA256
    assert inputs.git_pin == NETWORKX_PIN
    assert inputs.nodes == NODES
    assert inputs.edges == EDGES


def test_input_rejects_wrong_version() -> None:
    with pytest.raises(ValidationError):
        NetworkxInput(networkx_version="3.6")


def test_input_rejects_wrong_pin() -> None:
    with pytest.raises(ValidationError):
        NetworkxInput(git_pin="g" * 40)


# --- Run-record assessment (deterministic, no NetworkX) ----------------------


def test_assess_canned_run_passes() -> None:
    assessment = assess_networkx_run(_canned_run_record())
    assert assessment.all_gates_pass is True
    assert assessment.shortest_drive_readout_mhz == EXPECTED_SHORTEST_DRIVE_READOUT_MHZ
    assert assessment.mst_total_mhz == EXPECTED_MST_TOTAL_MHZ


def test_assess_rejects_wrong_schema() -> None:
    record = _canned_run_record()
    record["schema"] = "textlayout.networkx-run.v2"
    with pytest.raises(ValueError):
        assess_networkx_run(record)


def test_assess_rejects_wrong_shortest_path() -> None:
    record = _canned_run_record()
    record["shortest_drive_readout_mhz"] = 170
    with pytest.raises(ValueError):
        assess_networkx_run(record)


def test_assess_rejects_wrong_mst() -> None:
    record = _canned_run_record()
    record["mst_total_mhz"] = 240
    with pytest.raises(ValueError):
        assess_networkx_run(record)


def test_assess_rejects_wrong_centrality() -> None:
    record = _canned_run_record()
    record["betweenness_centrality"] = dict(EXPECTED_BETWEENNESS_CENTRALITY)
    record["betweenness_centrality"]["ground"] = 0.5
    with pytest.raises(ValueError):
        assess_networkx_run(record)


def test_assess_rejects_fractional_mst_weight() -> None:
    # int(20.9) == 20 would silently accept a corrupted MST edge.
    record = _canned_run_record()
    record["mst_edges"] = [list(e) for e in EXPECTED_MST_EDGES]
    record["mst_edges"][0][2] = 20.9
    with pytest.raises(ValueError):
        assess_networkx_run(record)


def test_assess_rejects_fractional_component_size() -> None:
    # int(5.9) == 5 would silently accept a corrupted component size.
    record = _canned_run_record()
    record["components"] = [5.9]
    with pytest.raises(ValueError):
        assess_networkx_run(record)


def test_assess_rejects_float_node_count() -> None:
    # 5.0 == 5, so equality alone would accept a non-integer count.
    record = _canned_run_record()
    record["n_nodes"] = 5.0
    with pytest.raises(ValueError):
        assess_networkx_run(record)


def test_assess_rejects_short_file_sha() -> None:
    record = _canned_run_record()
    record["file_sha256"] = "abcd"
    with pytest.raises(ValueError):
        assess_networkx_run(record)


def test_assess_rejects_missing_field() -> None:
    record = _canned_run_record()
    del record["file_sha256"]
    with pytest.raises(ValueError):
        assess_networkx_run(record)


def test_gate_results_cover_all_seven_gates() -> None:
    gates = gate_results(
        networkx_version=NETWORKX_VERSION,
        graph_exact=True,
        components_exact=True,
        shortest_paths_exact=True,
        degree_exact=True,
        betweenness_exact=True,
        mst_exact=True,
    )
    assert len(gates) == 7
    assert all(gates.values())


def test_gate_results_fail_on_wrong_version() -> None:
    gates = gate_results(
        networkx_version="3.6",
        graph_exact=True,
        components_exact=True,
        shortest_paths_exact=True,
        degree_exact=True,
        betweenness_exact=True,
        mst_exact=True,
    )
    assert gates["networkx_version_is_3.7"] is False


# --- Retained evidence files (deterministic JSON) ----------------------------


def test_retained_input_validates() -> None:
    inputs = NetworkxInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert inputs == default_input()


def test_retained_run_record_assesses_clean() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    assessment = assess_networkx_run(record)
    assert assessment.all_gates_pass is True
    assert assessment.shortest_drive_readout_mhz == EXPECTED_SHORTEST_DRIVE_READOUT_MHZ
    assert assessment.mst_total_mhz == EXPECTED_MST_TOTAL_MHZ
    assert assessment.file_sha256 == hashlib.sha256(RETAINED_GRAPH.read_bytes()).hexdigest()
    assert assessment.file_bytes == len(RETAINED_GRAPH.read_bytes())


def test_retained_repeat_run_matches_canonical() -> None:
    canonical = json.loads(RETAINED_RUN.read_bytes())
    repeat = json.loads(RETAINED_REPEAT_RUN.read_bytes())
    assert repeat["file_sha256"] == canonical["file_sha256"]
    assert repeat["data_sha256"] == canonical["data_sha256"]
    assert repeat["shortest_drive_readout_mhz"] == canonical["shortest_drive_readout_mhz"]
    assert repeat["mst_total_mhz"] == canonical["mst_total_mhz"]
    assert repeat["all_gates_pass"] is True


def test_retained_graph_file_matches_predeclared() -> None:
    record = json.loads(RETAINED_GRAPH.read_bytes())
    assert record["schema"] == "textlayout.networkx-graph.v1"
    assert [(n["name"], n["kind"]) for n in record["nodes"]] == list(NODES)
    assert sorted(
        (min(e["source"], e["target"]), max(e["source"], e["target"]), e["weight_mhz"])
        for e in record["edges"]
    ) == sorted((min(u, v), max(u, v), w) for u, v, w in EDGES)


def test_retained_reference_comparison() -> None:
    comparison = json.loads((EVIDENCE_DIR / "networkx-reference-comparison.json").read_bytes())
    assert comparison["reread_nodes_match_predeclared"] is True
    assert comparison["reread_edges_match_predeclared"] is True
    assert comparison["stdlib_shortest_drive_readout_mhz"] == EXPECTED_SHORTEST_DRIVE_READOUT_MHZ
    assert comparison["stdlib_mst_total_mhz"] == EXPECTED_MST_TOTAL_MHZ
    assert comparison["stdlib_degree_centrality_matches"] is True
    assert comparison["stdlib_betweenness_centrality_matches"] is True
    assert comparison["run_record_assessment_all_gates_pass"] is True
    assert comparison["file_sha256_matches_run_record"] is True


def test_retained_negative_controls_all_rejected() -> None:
    controls = json.loads((EVIDENCE_DIR / "networkx-negative-controls.json").read_bytes())[
        "controls"
    ]
    assert set(controls) == {
        "wrong_schema",
        "wrong_shortest_path",
        "wrong_mst",
        "wrong_centrality",
        "short_file_sha",
        "missing_field",
        "truncated_json",
    }
    assert all(entry["rejected"] is True for entry in controls.values())


# --- Probe registration ------------------------------------------------------


def test_probe_spec_registered_for_73() -> None:
    spec = load_probe_specs()[73]
    assert spec.modules == ("networkx",)
    assert spec.executables == ()
    assert spec.env_var is None


def test_probe_target_missing_when_networkx_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "networkx":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "networkx", None)
    target = next(t for t in load_targets() if t.id == 73)
    probe = probe_target(target, load_probe_specs()[73])
    assert probe.status == MISSING


# --- Absent-tool path (deterministic, no NetworkX) ---------------------------


def test_adapter_skips_when_networkx_absent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "networkx":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "networkx", None)
    monkeypatch.delenv("TEXTLAYOUT_NETWORKX", raising=False)
    assert discover_networkx() is None
    assert networkx_available() is False
    adapter = NetworkxAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "absent")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    assert adapter.to_evidence(result)["status"].name == "SKIPPED_SOLVER_ABSENT"


# --- Fake-NetworkX execute path (deterministic, no real NetworkX) ------------


class _FakeGraph:
    """Minimal NetworkX Graph stand-in backed by plain dicts."""

    def __init__(self) -> None:
        self._nodes: dict[str, dict[str, Any]] = {}
        self._adj: dict[str, dict[str, dict[str, Any]]] = {}

    def add_node(self, name: str, **attrs: Any) -> None:
        self._nodes[name] = dict(attrs)
        self._adj.setdefault(name, {})

    def add_edge(self, u: str, v: str, **attrs: Any) -> None:
        self._adj.setdefault(u, {})[v] = dict(attrs)
        self._adj.setdefault(v, {})[u] = dict(attrs)
        self._nodes.setdefault(u, {})
        self._nodes.setdefault(v, {})

    @property
    def nodes(self) -> list[str]:
        return list(self._nodes)

    def edges(self, data: bool = False) -> list[Any]:
        seen: set[tuple[str, str]] = set()
        out: list[Any] = []
        for u, nbrs in self._adj.items():
            for v, attrs in nbrs.items():
                key = (min(u, v), max(u, v))
                if key in seen:
                    continue
                seen.add(key)
                out.append((u, v, attrs) if data else (u, v))
        return out

    def number_of_nodes(self) -> int:
        return len(self._nodes)

    def number_of_edges(self) -> int:
        return len(self.edges())


def _fake_connected_components(graph: _FakeGraph) -> list[set[str]]:
    seen: set[str] = set()
    components: list[set[str]] = []
    for start in graph.nodes:
        if start in seen:
            continue
        stack = [start]
        component: set[str] = set()
        while stack:
            node = stack.pop()
            if node in seen:
                continue
            seen.add(node)
            component.add(node)
            stack.extend(graph._adj[node])
        components.append(component)
    return components


def _fake_dijkstra(graph: _FakeGraph, source: str, target: str) -> tuple[list[str], int]:
    import heapq

    dist: dict[str, int] = {source: 0}
    prev: dict[str, str] = {}
    heap: list[tuple[int, str]] = [(0, source)]
    while heap:
        cost, node = heapq.heappop(heap)
        if cost != dist[node]:
            continue
        if node == target:
            break
        for nbr, attrs in graph._adj[node].items():
            nxt = cost + int(attrs["weight"])
            if nxt < dist.get(nbr, 1 << 62):
                dist[nbr] = nxt
                prev[nbr] = node
                heapq.heappush(heap, (nxt, nbr))
    path = [target]
    while path[-1] != source:
        path.append(prev[path[-1]])
    return list(reversed(path)), dist[target]


def _fake_shortest_path(graph: _FakeGraph, source: str, target: str, weight: str) -> list[str]:
    del weight
    return _fake_dijkstra(graph, source, target)[0]


def _fake_shortest_path_length(graph: _FakeGraph, source: str, target: str, weight: str) -> int:
    del weight
    return _fake_dijkstra(graph, source, target)[1]


def _fake_degree_centrality(graph: _FakeGraph) -> dict[str, float]:
    n = graph.number_of_nodes()
    return {node: len(graph._adj[node]) / (n - 1) for node in graph.nodes}


def _fake_betweenness_centrality(graph: _FakeGraph) -> dict[str, float]:
    # Brandes (unweighted, normalized), mirroring NetworkX exactly.
    nodes = list(graph.nodes)
    betweenness = {node: 0.0 for node in nodes}
    for source in nodes:
        stack: list[str] = []
        pred: dict[str, list[str]] = {node: [] for node in nodes}
        sigma: dict[str, float] = {node: 0.0 for node in nodes}
        sigma[source] = 1.0
        dist: dict[str, int] = {node: -1 for node in nodes}
        dist[source] = 0
        queue = [source]
        while queue:
            node = queue.pop(0)
            stack.append(node)
            for nbr in graph._adj[node]:
                if dist[nbr] < 0:
                    queue.append(nbr)
                    dist[nbr] = dist[node] + 1
                if dist[nbr] == dist[node] + 1:
                    sigma[nbr] += sigma[node]
                    pred[nbr].append(node)
        delta: dict[str, float] = {node: 0.0 for node in nodes}
        while stack:
            node = stack.pop()
            for p in pred[node]:
                delta[p] += (sigma[p] / sigma[node]) * (1.0 + delta[node])
            if node != source:
                betweenness[node] += delta[node]
    n = len(nodes)
    scale = 2.0 / ((n - 1) * (n - 2)) if n > 2 else 0.0
    return {node: value * scale / 2.0 for node, value in betweenness.items()}


def _fake_minimum_spanning_tree(graph: _FakeGraph, weight: str) -> _FakeGraph:
    parent: dict[str, str] = {}

    def find(node: str) -> str:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for node in graph.nodes:
        parent[node] = node
    tree = _FakeGraph()
    for node in graph.nodes:
        tree.add_node(node)
    edges = sorted(
        (attrs[weight], u, v)
        for u, nbrs in graph._adj.items()
        for v, attrs in nbrs.items()
        if u < v
    )
    for w, u, v in edges:
        ru, rv = find(u), find(v)
        if ru != rv:
            parent[ru] = rv
            tree.add_edge(u, v, weight=w)
    return tree


def _install_fake_networkx(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Install a fake ``networkx`` backed by a real on-disk package directory.

    The fake package directory is written under ``tmp_path`` so the
    module origin is a real, platform-native path. The adapter's
    discovery/import path compares a module origin against the
    discovered parent with ``os.sep``; a placeholder POSIX path
    such as ``"/fake/networkx/__init__.py"`` does not survive
    Windows path normalisation. The ``sys.path`` snapshot keeps the
    adapter's path mutation test-local, as in the h5py fake.
    """

    pkg_dir = tmp_path / "fake-networkx" / "networkx"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    init_file = pkg_dir / "__init__.py"
    init_file.write_text(
        f'"""Fake networkx package (test-only)."""\n\n__version__ = "{NETWORKX_VERSION}"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "path", list(sys.path))
    fake = types.ModuleType("networkx")
    fake.__file__ = str(init_file)
    fake.__spec__ = importlib.machinery.ModuleSpec("networkx", loader=None, origin=str(init_file))
    fake.__path__ = [str(pkg_dir)]
    fake.__version__ = NETWORKX_VERSION
    fake.Graph = _FakeGraph  # type: ignore[attr-defined]
    fake.connected_components = _fake_connected_components  # type: ignore[attr-defined]
    fake.shortest_path = _fake_shortest_path  # type: ignore[attr-defined]
    fake.shortest_path_length = _fake_shortest_path_length  # type: ignore[attr-defined]
    fake.degree_centrality = _fake_degree_centrality  # type: ignore[attr-defined]
    fake.betweenness_centrality = _fake_betweenness_centrality  # type: ignore[attr-defined]
    fake.minimum_spanning_tree = _fake_minimum_spanning_tree  # type: ignore[attr-defined]
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "networkx":
            return importlib.machinery.ModuleSpec("networkx", loader=None, origin=str(init_file))
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "networkx", fake)
    monkeypatch.delenv("TEXTLAYOUT_NETWORKX", raising=False)


def test_fake_networkx_execute_passes_gates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_fake_networkx(monkeypatch, tmp_path)
    assert networkx_available() is True
    assert networkx_version() == NETWORKX_VERSION
    adapter = NetworkxAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert (
        result.extracted_quantities["shortest_drive_readout_mhz"]
        == EXPECTED_SHORTEST_DRIVE_READOUT_MHZ
    )
    assert result.extracted_quantities["mst_total_mhz"] == EXPECTED_MST_TOTAL_MHZ
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
    assessment = adapter.parse(result.artifacts["run"])
    assert assessment.all_gates_pass is True


def test_fake_networkx_parse_rejects_tampered_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_fake_networkx(monkeypatch, tmp_path)
    adapter = NetworkxAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake2")
    result = adapter.execute(prepared)
    record = json.loads(Path(result.artifacts["run"]).read_bytes())
    record["mst_total_mhz"] = 240
    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError):
        adapter.parse(tampered)


def test_fake_networkx_verify_rejects_tampered_extracted_quantities(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The retained run record stays valid; only the quantities the
    # result itself claims are corrupted. verify() must still fail:
    # validating the record does not validate the exposed numbers.
    _install_fake_networkx(monkeypatch, tmp_path)
    adapter = NetworkxAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake3")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True
    tampered_quantities = dict(result.extracted_quantities)
    tampered_quantities["mst_total_mhz"] = 999
    tampered_quantities["degree_centrality"] = {"drive_port": 0.0}
    tampered_quantities["betweenness_centrality"] = {"qubit": 0.0}
    tampered_quantities["graph_exact"] = False
    tampered = SimulationResult(
        status="executed",
        solver="networkx",
        readiness_level=4,
        reason="tampered extracted quantities",
        output_dir=result.output_dir,
        artifacts=dict(result.artifacts),
        extracted_quantities=tampered_quantities,
    )
    assert adapter.verify(tampered) is False
    assert adapter.to_evidence(tampered)["status"].name == "SIMULATION_INVALID"


def test_import_selects_explicit_installation_over_cached_module(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A cached ambient 3.6 must not shadow a selected 3.7 install.

    The ambient package is already in ``sys.modules`` when the
    3.7 installation is selected by explicit path: without
    eviction, ``import_module`` would return the cached 3.6 and
    the adapter would wrongly report ``SKIPPED_SOLVER_ABSENT``.
    The selected parent also starts at the back of ``sys.path``,
    so the test covers the move-to-front as well.
    """
    ambient_dir = tmp_path / "ambient" / "networkx"
    ambient_dir.mkdir(parents=True, exist_ok=True)
    ambient_init = ambient_dir / "__init__.py"
    ambient_init.write_text(
        '"""Ambient networkx 3.6.1 (test-only)."""\n\n__version__ = "3.6.1"\n',
        encoding="utf-8",
    )
    ambient = types.ModuleType("networkx")
    ambient.__file__ = str(ambient_init)
    ambient.__spec__ = importlib.machinery.ModuleSpec(
        "networkx", loader=None, origin=str(ambient_init)
    )
    ambient.__path__ = [str(ambient_dir)]
    ambient.__version__ = "3.6.1"
    selected_dir = tmp_path / "selected" / "networkx"
    selected_dir.mkdir(parents=True, exist_ok=True)
    selected_init = selected_dir / "__init__.py"
    selected_init.write_text(
        f'"""Selected networkx {NETWORKX_VERSION} (test-only)."""\n\n'
        f'__version__ = "{NETWORKX_VERSION}"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "path", [*sys.path, str(selected_dir.parent)])
    monkeypatch.setitem(sys.modules, "networkx", ambient)
    monkeypatch.delenv("TEXTLAYOUT_NETWORKX", raising=False)
    assert networkx_version(explicit=str(selected_dir)) == NETWORKX_VERSION
    assert networkx_available(explicit=str(selected_dir)) is True
    assert sys.path[0] == str(selected_dir.parent)
    assert sys.modules["networkx"].__file__ == str(selected_init)


# --- Live tests (real pinned NetworkX 3.7; skip when absent) -----------------


@pytest.mark.skipif(not networkx_available(), reason="pinned networkx 3.7 not installed")
def test_live_execute_passes_gates(tmp_path: Path) -> None:
    assert networkx_version() == NETWORKX_VERSION
    adapter = NetworkxAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 4
    quantities = result.extracted_quantities
    assert quantities["all_gates_pass"] is True
    assert quantities["shortest_drive_readout_mhz"] == EXPECTED_SHORTEST_DRIVE_READOUT_MHZ
    assert quantities["shortest_drive_qubit_mhz"] == EXPECTED_SHORTEST_DRIVE_QUBIT_MHZ
    assert quantities["mst_total_mhz"] == EXPECTED_MST_TOTAL_MHZ
    assert quantities["degree_centrality"] == EXPECTED_DEGREE_CENTRALITY
    assert quantities["betweenness_centrality"] == EXPECTED_BETWEENNESS_CENTRALITY
    assert quantities["graph_exact"] is True
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
    assert adapter.parse(result.artifacts["run"]).all_gates_pass is True
    assert (
        adapter.parse(Path(result.artifacts["run"])).shortest_drive_readout_mhz
        == EXPECTED_SHORTEST_DRIVE_READOUT_MHZ
    )


@pytest.mark.skipif(not networkx_available(), reason="pinned networkx 3.7 not installed")
def test_live_probe_target_found_with_version() -> None:
    target = next(t for t in load_targets() if t.id == 73)
    probe = probe_target(target, load_probe_specs()[73], import_modules=True)
    assert probe.status == FOUND
    assert probe.version == NETWORKX_VERSION


@pytest.mark.skipif(not networkx_available(), reason="pinned networkx 3.7 not installed")
def test_live_verify_retained_result() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    result = SimulationResult(
        status="executed",
        solver="networkx",
        readiness_level=4,
        reason="retained #073 run",
        artifacts={"run": str(RETAINED_RUN), "graph": str(RETAINED_GRAPH)},
        # The full claimed-quantity set execute() produced: verify()
        # cross-checks every one of these against the retained run.
        extracted_quantities={
            "n_nodes": record["n_nodes"],
            "n_edges": record["n_edges"],
            "n_components": len(record["components"]),
            "shortest_drive_qubit_mhz": record["shortest_drive_qubit_mhz"],
            "shortest_drive_readout_mhz": record["shortest_drive_readout_mhz"],
            "mst_total_mhz": record["mst_total_mhz"],
            "degree_centrality": record["degree_centrality"],
            "betweenness_centrality": record["betweenness_centrality"],
            "graph_exact": record["graph_exact"],
            "file_bytes": record["file_bytes"],
            "file_sha256": record["file_sha256"],
            "data_sha256": record["data_sha256"],
            "all_gates_pass": True,
            "networkx_version": record["networkx_version"],
            "wheel_sha256": record["wheel_sha256"],
            "git_pin": record["git_pin"],
        },
    )
    adapter = NetworkxAdapter()
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
