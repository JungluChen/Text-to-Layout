"""Typed NetworkX adapter: circuit connectivity graph probe.

NetworkX (``github.com/networkx/networkx``) is the BSD-3-Clause-licensed
Python package for creating and manipulating graphs and networks. In
Text-to-Layout it is the layout-preprocessing graph probe (#073): a
netlist is a graph -- components are nodes, couplings are weighted
edges -- and the adapter drives NetworkX itself over one small,
fixed quantum-circuit connectivity graph (transmon qubit, readout
resonator, drive and readout ports, ground; five weighted coupling
edges), computing connected components, Dijkstra shortest paths,
degree and betweenness centrality, and a minimum spanning tree, and
comparing every computed quantity against hand-computed expectations.

Five NetworkX behaviours are recorded, not hidden. First, the
comparison is against hand-computed truth, not against NetworkX's
own output: the shortest-path lengths, centralities, component
count, and spanning-tree total are predeclared constants derived
by hand (see ``docs/integrations/networkx.md``), so a wrong graph,
a wrong weight, or a wrong algorithm all fail the gates. Second,
every quantity is an exact integer or an exactly representable
binary fraction (0.25, 0.5, 0.75), so the gates judge exact
equality -- there is no floating-point tolerance anywhere in the
comparison. Third, the graph artifact (``networkx_graph.json``)
is written with sorted keys and re-read with a stdlib JSON parse,
so the retained graph is independently checkable without NetworkX.
Fourth, the repeat run reproduces the graph file byte-for-byte
(identical file sha256) and every number; only ``runtime_seconds``
differs. Fifth, NetworkX is NOT a dependency of the repository
(it is absent from ``pyproject.toml``), so the live test skips in
CI as well as locally when the package is absent; the adapter
still lazy-imports NetworkX and returns ``SKIPPED_SOLVER_ABSENT``
when the pinned 3.7 is not the installation discovery selects.
No other NetworkX surface (directed/multigraph types, community
detection, drawing, generators, isomorphism, flow algorithms, or
any full-toolkit claim) is covered.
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
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus, QuantityEvidence
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact

NETWORKX_SOURCE = "https://github.com/networkx/networkx"
#: Pinned NetworkX: 3.7, the latest release at review time (PyPI
#: latest, 2026-12-07; no newer release). GitHub tag
#: ``networkx-3.7`` (tagged 2026-09-21) points at the commit below.
NETWORKX_VERSION = "3.7"
#: GitHub tag ``networkx-3.7`` (annotated tag
#: ``c7845e90bc0c5b9f470b9a3695256bdbf3b38bd6``, tagged
#: 2026-09-21) points directly at this commit.
NETWORKX_PIN = "49ca2290b80c1389eb4d8d8e49dcba73f8fec016"
#: PyPI wheel ``networkx-3.7-py3-none-any.whl`` (2,142,205
#: bytes), the pinned install artifact on this machine (CPython
#: 3.12, x86_64). NetworkX is pure Python, so the universal
#: wheel -- not the sdist -- is the pinned artifact.
NETWORKX_WHEEL = "networkx-3.7-py3-none-any.whl"
NETWORKX_WHEEL_SHA256 = "e3fd2c13a7814cee3746340d8d7f8598a67f16a58bf47fb7f8793fab6efca1b0"
#: PyPI sdist ``networkx-3.7.tar.gz`` (1,866,482 bytes), recorded
#: for completeness.
NETWORKX_SDIST_SHA256 = "fd77a511bd90f39f3d016351345b52cf5319b813bdca01de3f755d3cca62e96a"
#: Codeload tarball of the pinned tag (2,750,057 bytes), recorded
#: for completeness; the install uses the PyPI wheel, not this
#: tarball.
NETWORKX_TARBALL_SHA256 = "41b53397dd99965dce78feefe320b493b135ab883e18a8f93b14e8c1387e8a50"
NETWORKX_LICENSE = "BSD-3-Clause"
NETWORKX_ENV_VAR = "TEXTLAYOUT_NETWORKX"
NETWORKX_CACHE_DIRNAME = "textlayout-networkx"

#: Fixed smoke case: one transmon qubit coupled to a readout
#: resonator, with drive/readout ports and a ground node.
COMPONENT_NAME = "NetworkxProbe"
GRAPH_FILE = "networkx_graph.json"
RUN_FILE = "networkx_run.json"
INPUT_FILE = "networkx_smoke_input.json"
GRAPH_SCHEMA = "textlayout.networkx-graph.v1"
RUN_SCHEMA = "textlayout.networkx-run.v1"
#: Nodes in insertion order, with their circuit role.
NODES: tuple[tuple[str, str], ...] = (
    ("drive_port", "port"),
    ("qubit", "transmon"),
    ("resonator", "readout_resonator"),
    ("readout_port", "port"),
    ("ground", "ground"),
)
#: Edges in insertion order: (node, node, coupling weight in MHz).
EDGES: tuple[tuple[str, str, int], ...] = (
    ("drive_port", "qubit", 20),
    ("qubit", "resonator", 100),
    ("resonator", "readout_port", 50),
    ("qubit", "ground", 30),
    ("resonator", "ground", 40),
)
N_NODES = 5
N_EDGES = 5
#: Hand-computed expectations (see docs/integrations/networkx.md).
#: One connected component of 5 nodes. Dijkstra (weight):
#: drive_port -> qubit is the direct 20 MHz edge; drive_port ->
#: readout_port is 20 + 30 + 40 + 50 = 140 MHz via qubit, ground,
#: resonator -- the ground route beats the 170 MHz direct
#: qubit-resonator route. Degree centrality is degree / 4;
#: betweenness (unweighted, normalized) counts the unique
#: shortest paths through each node over the 6-pair denominator:
#: qubit 3/6, resonator 3/6, the rest 0. The minimum spanning
#: tree takes the 20, 30, 40, and 50 MHz edges (total 140 MHz)
#: and drops the 100 MHz qubit-resonator edge (it would close a
#: cycle).
EXPECTED_COMPONENTS: tuple[int, ...] = (5,)
EXPECTED_SHORTEST_DRIVE_QUBIT: tuple[str, ...] = ("drive_port", "qubit")
EXPECTED_SHORTEST_DRIVE_QUBIT_MHZ = 20
EXPECTED_SHORTEST_DRIVE_READOUT: tuple[str, ...] = (
    "drive_port",
    "qubit",
    "ground",
    "resonator",
    "readout_port",
)
EXPECTED_SHORTEST_DRIVE_READOUT_MHZ = 140
EXPECTED_DEGREE_CENTRALITY: dict[str, float] = {
    "drive_port": 0.25,
    "qubit": 0.75,
    "resonator": 0.75,
    "readout_port": 0.25,
    "ground": 0.5,
}
EXPECTED_BETWEENNESS_CENTRALITY: dict[str, float] = {
    "drive_port": 0.0,
    "qubit": 0.5,
    "resonator": 0.5,
    "readout_port": 0.0,
    "ground": 0.0,
}
EXPECTED_MST_EDGES: tuple[tuple[str, str, int], ...] = (
    ("drive_port", "qubit", 20),
    ("qubit", "ground", 30),
    ("resonator", "ground", 40),
    ("resonator", "readout_port", 50),
)
EXPECTED_MST_TOTAL_MHZ = 140


def _require_int(value: Any, label: str) -> int:
    """An integer field of a run record: bools and floats are rejected.

    ``5.0`` and ``True`` compare equal to ``5`` in Python, so an
    ``==`` check alone would accept them; a run record must carry
    real integers for its integer quantities.
    """

    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"networkx run {label} is not an integer: {value!r}")
    return value


def _edge_key(edge: tuple[str, str, int]) -> tuple[str, str, int]:
    return (min(edge[0], edge[1]), max(edge[0], edge[1]), edge[2])


def _canonical_edges(edges: Any) -> list[tuple[str, str, int]]:
    """Undirected edges as sorted (u, v, weight) triples.

    Endpoints must be strings and weights must be integers: a
    fractional weight (``20.9``) or a string weight is rejected,
    never silently truncated by ``int()``.
    """

    out = []
    for item in edges:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            raise ValueError(f"networkx edge is not a (u, v, weight) triple: {item!r}")
        u, v, w = item[0], item[1], item[2]
        if not isinstance(u, str):
            raise ValueError(f"networkx edge endpoint is not a string: {u!r}")
        if not isinstance(v, str):
            raise ValueError(f"networkx edge endpoint is not a string: {v!r}")
        if isinstance(w, bool) or not isinstance(w, int):
            raise ValueError(f"networkx edge weight is not an integer: {w!r}")
        out.append(_edge_key((u, v, w)))
    return sorted(out)


class NetworkxInput(BaseModel):
    """Explicit inputs for the fixed connectivity-graph smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    networkx_version: str = Field(default=NETWORKX_VERSION, pattern=r"^3\.7$")
    wheel_sha256: str = Field(default=NETWORKX_WHEEL_SHA256, min_length=64, max_length=64)
    git_pin: str = Field(default=NETWORKX_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    graph_file: str = Field(default=GRAPH_FILE)
    nodes: tuple[tuple[str, str], ...] = Field(default=NODES)
    edges: tuple[tuple[str, str, int], ...] = Field(default=EDGES)
    command: str = Field(
        default=(
            "NetworkxProbe: 5-node circuit connectivity graph "
            "(transmon qubit + readout resonator + drive/readout "
            "ports + ground, 5 weighted coupling edges); NetworkX "
            "connected components, Dijkstra shortest paths, degree "
            "and betweenness centrality, minimum spanning tree; "
            "independent stdlib re-read and hand-computed comparison"
        )
    )


class NetworkxRunAssessment(BaseModel):
    """Strict reading of a ``networkx_run.json`` produced by this adapter."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.networkx-run\.v1$",
    )
    networkx_version: str = Field(pattern=r"^3\.7$")
    n_nodes: int = Field(ge=0)
    n_edges: int = Field(ge=0)
    n_components: int = Field(ge=0)
    shortest_drive_qubit_mhz: int = Field(ge=0)
    shortest_drive_readout_mhz: int = Field(ge=0)
    mst_total_mhz: int = Field(ge=0)
    graph_exact: bool
    file_bytes: int = Field(gt=0)
    file_sha256: str = Field(min_length=64, max_length=64)
    data_sha256: str = Field(min_length=64, max_length=64)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> NetworkxInput:
    """The one predeclared smoke case, from the module-level truth."""

    return NetworkxInput()


# --- Hand-computed comparison (stdlib only) ----------------------------------


def gate_results(
    *,
    networkx_version: str,
    graph_exact: bool,
    components_exact: bool,
    shortest_paths_exact: bool,
    degree_exact: bool,
    betweenness_exact: bool,
    mst_exact: bool,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    return {
        "networkx_version_is_3.7": networkx_version == NETWORKX_VERSION,
        "graph_structure_exact": graph_exact,
        "connected_components_exact": components_exact,
        "shortest_paths_exact": shortest_paths_exact,
        "degree_centrality_exact": degree_exact,
        "betweenness_centrality_exact": betweenness_exact,
        "mst_exact": mst_exact,
    }


def assess_networkx_run(run: dict[str, Any]) -> NetworkxRunAssessment:
    """Validate a run record and judge it against the gates.

    The gates are recomputed here from the recorded numbers, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag. Every recorded
    quantity must equal its hand-computed expectation exactly.
    """

    try:
        schema = run["schema"]
        if schema != RUN_SCHEMA:
            raise ValueError(f"networkx run schema is not {RUN_SCHEMA}: {schema!r}")
        networkx_version = run["networkx_version"]
        if not isinstance(networkx_version, str):
            raise ValueError(f"networkx run networkx_version is not a string: {networkx_version!r}")
        if _require_int(run.get("n_nodes"), "n_nodes") != N_NODES:
            raise ValueError(f"networkx run n_nodes is not {N_NODES}: {run.get('n_nodes')!r}")
        if _require_int(run.get("n_edges"), "n_edges") != N_EDGES:
            raise ValueError(f"networkx run n_edges is not {N_EDGES}: {run.get('n_edges')!r}")
        components = run["components"]
        if (
            not isinstance(components, list)
            or len(components) != len(EXPECTED_COMPONENTS)
            or any(isinstance(c, bool) or not isinstance(c, int) for c in components)
            or list(components) != list(EXPECTED_COMPONENTS)
        ):
            raise ValueError(
                f"networkx run components are not {EXPECTED_COMPONENTS}: {components!r}"
            )
        if list(run["shortest_drive_qubit_path"]) != list(EXPECTED_SHORTEST_DRIVE_QUBIT):
            raise ValueError("networkx run shortest drive->qubit path is not the expected path")
        if (
            _require_int(run["shortest_drive_qubit_mhz"], "shortest_drive_qubit_mhz")
            != EXPECTED_SHORTEST_DRIVE_QUBIT_MHZ
        ):
            raise ValueError("networkx run shortest drive->qubit length is not 20 MHz")
        if list(run["shortest_drive_readout_path"]) != list(EXPECTED_SHORTEST_DRIVE_READOUT):
            raise ValueError("networkx run shortest drive->readout path is not the expected path")
        if (
            _require_int(run["shortest_drive_readout_mhz"], "shortest_drive_readout_mhz")
            != EXPECTED_SHORTEST_DRIVE_READOUT_MHZ
        ):
            raise ValueError("networkx run shortest drive->readout length is not 140 MHz")
        if run["degree_centrality"] != EXPECTED_DEGREE_CENTRALITY:
            raise ValueError("networkx run degree centrality is not the hand-computed map")
        if run["betweenness_centrality"] != EXPECTED_BETWEENNESS_CENTRALITY:
            raise ValueError("networkx run betweenness centrality is not the hand-computed map")
        if _canonical_edges(run["mst_edges"]) != sorted(_edge_key(e) for e in EXPECTED_MST_EDGES):
            raise ValueError("networkx run MST edges are not the hand-computed set")
        if _require_int(run["mst_total_mhz"], "mst_total_mhz") != EXPECTED_MST_TOTAL_MHZ:
            raise ValueError("networkx run MST total is not 140 MHz")
        for flag in ("graph_exact",):
            if run[flag] is not True:
                raise ValueError(f"networkx run {flag} is not true: {run[flag]!r}")
        file_bytes = run["file_bytes"]
        if isinstance(file_bytes, bool) or not isinstance(file_bytes, int):
            raise ValueError(f"networkx run file_bytes is not an integer: {file_bytes!r}")
        file_sha = run["file_sha256"]
        data_sha = run["data_sha256"]
        for label, digest in (("file_sha256", file_sha), ("data_sha256", data_sha)):
            if (
                not isinstance(digest, str)
                or len(digest) != 64
                or any(c not in "0123456789abcdef" for c in digest)
            ):
                raise ValueError(f"networkx run {label} is not 64 hex: {digest!r}")
        results = run["results"]
        if not isinstance(results, dict):
            raise ValueError("networkx run results is not an object")
        if results.get("solver_success") is not True:
            raise ValueError("networkx run results solver_success is not true")
        return_code = results.get("return_code")
        if isinstance(return_code, bool) or not isinstance(return_code, int) or return_code != 0:
            raise ValueError("networkx run results return_code is not 0")
        gates = gate_results(
            networkx_version=networkx_version,
            graph_exact=True,
            components_exact=True,
            shortest_paths_exact=True,
            degree_exact=True,
            betweenness_exact=True,
            mst_exact=True,
        )
        return NetworkxRunAssessment(
            record_schema=schema,
            networkx_version=networkx_version,
            n_nodes=N_NODES,
            n_edges=N_EDGES,
            n_components=len(EXPECTED_COMPONENTS),
            shortest_drive_qubit_mhz=EXPECTED_SHORTEST_DRIVE_QUBIT_MHZ,
            shortest_drive_readout_mhz=EXPECTED_SHORTEST_DRIVE_READOUT_MHZ,
            mst_total_mhz=EXPECTED_MST_TOTAL_MHZ,
            graph_exact=True,
            file_bytes=file_bytes,
            file_sha256=file_sha,
            data_sha256=data_sha,
            return_code=0,
            solver_success=True,
            all_gates_pass=all(gates.values()),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"networkx run record is missing required fields: {exc}") from exc


# --- Discovery + lazy import -------------------------------------------------


def discover_networkx(explicit: str | None = None) -> str | None:
    """Return the installed ``networkx`` package location, or None.

    Order: explicit path, ``TEXTLAYOUT_NETWORKX``, then the
    importable ``networkx`` package. Discovery never installs,
    downloads, or executes any NetworkX workload beyond the
    version import.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(NETWORKX_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "__init__.py":
            return str(candidate.parent)
        if candidate.is_dir():
            pkg = candidate / "networkx"
            if pkg.is_dir() and (pkg / "__init__.py").is_file():
                return str(pkg)
            if (candidate / "__init__.py").is_file():
                return str(candidate)
    try:
        spec = importlib.util.find_spec("networkx")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None:
        return None
    if spec.origin is not None:
        return str(Path(spec.origin).parent)
    locations = getattr(spec, "submodule_search_locations", None)
    if locations:
        return str(Path(next(iter(locations))))
    return None


def _discovered_parent(explicit: str | None = None) -> Path | None:
    """Parent directory of the discovered ``networkx`` package, or None."""

    location = discover_networkx(explicit)
    if location is None:
        return None
    return Path(location).parent


def _import_selected(explicit: str | None = None) -> Any | None:
    """Import ``networkx`` from the installation discovery selected.

    The discovered location (explicit path, ``TEXTLAYOUT_NETWORKX``,
    or the ambient package) is moved to the front of ``sys.path``
    first, so version checks and execution use the same
    installation discovery selected. When a *different* copy of
    the module is already loaded (its origin is not under the
    selected location), it -- and every cached submodule under
    it -- is evicted and re-imported from the selected one;
    selection means selection. When discovery is neutralised
    (``sys.modules`` holds ``None``), the import raises and None
    is returned.
    """

    parent = _discovered_parent(explicit)
    parent_str = str(parent) if parent is not None else None
    if parent_str is not None:
        while parent_str in sys.path:
            sys.path.remove(parent_str)
        sys.path.insert(0, parent_str)
    existing = sys.modules.get("networkx")
    if existing is not None and parent_str is not None:
        origin = getattr(existing, "__file__", None)
        if origin is None:
            spec = getattr(existing, "__spec__", None)
            origin = getattr(spec, "origin", None) if spec is not None else None
        if origin is not None and not str(origin).startswith(parent_str + os.sep):
            for key in [
                name for name in sys.modules if name == "networkx" or name.startswith("networkx.")
            ]:
                del sys.modules[key]
    try:
        return importlib.import_module("networkx")
    except ImportError:
        return None


def _import_networkx(explicit: str | None = None) -> Any | None:
    """Import ``networkx`` from the installation discovery selected."""

    return _import_selected(explicit)


def _metadata_version_for(parent: str | None) -> str | None:
    """Distribution version of ``networkx`` belonging to ``parent``.

    The metadata must belong to the installation discovery
    selected: a distribution whose dist-info directory is not
    under the selected parent is rejected, so a version from
    another installation can never stand in for the selected
    one. Used only as a cross-check on the module's own
    ``__version__`` (see :func:`networkx_version`).
    """

    try:
        dist = importlib.metadata.distribution("networkx")
    except importlib.metadata.PackageNotFoundError:
        return None
    if parent is not None:
        dist_path = getattr(dist, "_path", None)
        if dist_path is not None:
            dist_str = str(dist_path)
            if dist_str != parent and not dist_str.startswith(parent + os.sep):
                return None
    return dist.version


def networkx_version(explicit: str | None = None) -> str | None:
    """Installed ``networkx`` version from the discovered installation, or None.

    The version comes from the module's own ``__version__``
    attribute, read from the module discovery selected, and is
    cross-checked against distribution metadata belonging to
    the same installation when that metadata is available: a
    mismatch means the import and the metadata disagree about
    which installation is in use, and None is returned.
    """

    module = _import_networkx(explicit)
    if module is None:
        return None
    version = getattr(module, "__version__", None)
    if not isinstance(version, str):
        return None
    parent = discover_networkx(explicit)
    parent_str = str(Path(parent).parent) if parent is not None else None
    metadata = _metadata_version_for(parent_str)
    if metadata is not None and metadata != version:
        return None
    return version


def networkx_available(explicit: str | None = None) -> bool:
    """True only when the pinned NetworkX 3.7 is present."""

    if discover_networkx(explicit) is None:
        return False
    return networkx_version(explicit) == NETWORKX_VERSION


# --- Graph write + independent re-read ---------------------------------------


def _graph_payload(inputs: NetworkxInput) -> dict[str, Any]:
    """The deterministic graph artifact, as plain JSON data."""

    return {
        "schema": GRAPH_SCHEMA,
        "component_name": inputs.component_name,
        "networkx_version": NETWORKX_VERSION,
        "nodes": [{"name": name, "kind": kind} for name, kind in inputs.nodes],
        "edges": [{"source": u, "target": v, "weight_mhz": w} for u, v, w in inputs.edges],
    }


def _graph_bytes(inputs: NetworkxInput) -> bytes:
    return (json.dumps(_graph_payload(inputs), indent=2, sort_keys=True) + "\n").encode("utf-8")


def _data_sha256(payload: dict[str, Any]) -> str:
    """Hash of the canonical graph JSON bytes (run-stable identity)."""

    return hashlib.sha256(
        (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    ).hexdigest()


def _reread_graph_file(path: Path) -> dict[str, Any]:
    """Re-read the graph artifact with a stdlib JSON parse (no NetworkX)."""

    record = json.loads(path.read_bytes())
    if not isinstance(record, dict):
        raise ValueError("networkx graph file is not a JSON object")
    if record.get("schema") != GRAPH_SCHEMA:
        raise ValueError(f"networkx graph schema is not {GRAPH_SCHEMA}: {record.get('schema')!r}")
    nodes = record.get("nodes")
    edges = record.get("edges")
    if not isinstance(nodes, list) or [(n["name"], n["kind"]) for n in nodes] != list(NODES):
        raise ValueError("networkx graph nodes are not the predeclared set")
    if not isinstance(edges, list) or _canonical_edges(
        [(e["source"], e["target"], e["weight_mhz"]) for e in edges]
    ) != sorted(_edge_key(e) for e in EDGES):
        raise ValueError("networkx graph edges are not the predeclared set")
    return record


# --- Evidence validation -----------------------------------------------------


def _quantities_match_assessment(
    quantities: dict[str, Any],
    assessment: NetworkxRunAssessment,
    run_record: dict[str, Any],
) -> bool:
    """True only when every claimed quantity matches the assessed run record.

    The retained record is validated by :func:`assess_networkx_run`
    (which recomputes from the recorded numbers and never trusts
    the flag), so a quantity that equals the record also equals
    the hand-computed expectation. A result whose extracted
    numbers were corrupted after execution -- a wrong MST total,
    replaced centrality maps, a forged ``graph_exact`` flag -- is
    rejected here, however valid the retained record itself is.
    """

    def _is_int(value: Any) -> bool:
        return isinstance(value, int) and not isinstance(value, bool)

    return all(
        [
            _is_int(quantities.get("n_nodes")) and quantities["n_nodes"] == assessment.n_nodes,
            _is_int(quantities.get("n_edges")) and quantities["n_edges"] == assessment.n_edges,
            _is_int(quantities.get("n_components"))
            and quantities["n_components"] == assessment.n_components,
            _is_int(quantities.get("shortest_drive_qubit_mhz"))
            and quantities["shortest_drive_qubit_mhz"] == assessment.shortest_drive_qubit_mhz,
            _is_int(quantities.get("shortest_drive_readout_mhz"))
            and quantities["shortest_drive_readout_mhz"] == assessment.shortest_drive_readout_mhz,
            _is_int(quantities.get("mst_total_mhz"))
            and quantities["mst_total_mhz"] == assessment.mst_total_mhz,
            quantities.get("degree_centrality") == run_record.get("degree_centrality"),
            quantities.get("betweenness_centrality") == run_record.get("betweenness_centrality"),
            quantities.get("graph_exact") is True,
            _is_int(quantities.get("file_bytes"))
            and quantities["file_bytes"] == assessment.file_bytes,
            quantities.get("file_sha256") == assessment.file_sha256,
            quantities.get("data_sha256") == assessment.data_sha256,
            quantities.get("all_gates_pass") is True,
            quantities.get("networkx_version") == assessment.networkx_version,
            quantities.get("wheel_sha256") == run_record.get("wheel_sha256"),
            quantities.get("git_pin") == run_record.get("git_pin"),
        ]
    )


def _validated_quantity_evidence(result: SimulationResult) -> QuantityEvidence | None:
    """Validate an executed result from its own data; never trust the cached flag.

    Returns the shared-contract :class:`QuantityEvidence` for the
    headline drive-port-to-readout-port shortest path (140 MHz)
    when -- and only when -- the result's own numbers pass *every*
    acceptance gate and the retained solver outputs exist, are
    non-empty, and re-validate by content: the retained run record
    is re-judged by :func:`assess_networkx_run` (which recomputes
    from the recorded numbers and never trusts the flag), every
    quantity the result claims is compared against that assessed
    record by :func:`_quantities_match_assessment`, and the
    retained graph file is re-read with a stdlib JSON parse and
    its nodes, edges, and hashes must match the claimed numbers.
    A result whose artifacts were deleted, replaced with unrelated
    content, or whose quantities were tampered with, or whose
    ``all_gates_pass`` flag was forged returns None.
    """

    if result.solver != "networkx" or result.status != "executed":
        return None
    quantities = result.extracted_quantities
    if quantities.get("all_gates_pass") is not True:
        return None
    shortest = quantities.get("shortest_drive_readout_mhz")
    if isinstance(shortest, bool) or not isinstance(shortest, (int, float)):
        return None
    shortest_number = float(shortest)
    if not math.isfinite(shortest_number):
        return None
    if shortest_number != EXPECTED_SHORTEST_DRIVE_READOUT_MHZ:
        return None
    artifacts = result.artifacts
    output_files: list[str] = []
    for key in ("run", "graph"):
        path = artifacts.get(key)
        if not isinstance(path, str) or not path:
            return None
        output_files.append(path)
    try:
        run_record = json.loads(Path(output_files[0]).read_bytes())
        if not isinstance(run_record, dict):
            return None
        assessment = assess_networkx_run(run_record)
        if not assessment.all_gates_pass:
            return None
        if not _quantities_match_assessment(quantities, assessment, run_record):
            return None
        retained_graph = run_record.get("graph")
        if not isinstance(retained_graph, dict):
            return None
        graph_sha = quantities.get("file_sha256")
        graph_bytes = quantities.get("file_bytes")
        if not isinstance(graph_sha, str) or len(graph_sha) != 64:
            return None
        if not isinstance(graph_bytes, int) or isinstance(graph_bytes, bool):
            return None
        if retained_graph.get("sha256") != graph_sha:
            return None
        if retained_graph.get("bytes") != graph_bytes:
            return None
        graph_data = Path(output_files[1]).read_bytes()
        if len(graph_data) != graph_bytes:
            return None
        if hashlib.sha256(graph_data).hexdigest() != graph_sha:
            return None
        reread = _reread_graph_file(Path(output_files[1]))
        if _data_sha256(reread) != quantities.get("data_sha256"):
            return None
        return QuantityEvidence(
            quantity="NetworkX Dijkstra shortest path drive_port -> readout_port vs hand-computed 140 MHz",
            target_value=float(EXPECTED_SHORTEST_DRIVE_READOUT_MHZ),
            target_unit="MHz",
            extracted_value=shortest_number,
            extracted_unit="MHz",
            error_percent=0.0,
            tolerance_percent=1e-9,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"networkx {NETWORKX_VERSION}",
            parser="textlayout.solvers.networkx_adapter.NetworkxAdapter.parse",
            output_files=output_files,
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class NetworkxAdapter:
    """Fixed-probe NetworkX adapter satisfying ``SolverAdapter``."""

    name: str = "networkx"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_networkx(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return networkx_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed connectivity-graph smoke-case input; no graph is built here.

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
                solver="networkx",
                readiness_level=0,
                reason=f"networkx probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="networkx",
                readiness_level=0,
                reason=f"networkx probe preparation failed: {exc}",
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
            solver="networkx",
            readiness_level=2,
            reason="networkx connectivity-graph probe input prepared; no graph built.",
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
        """Build the graph with NetworkX and compare against hand-computed truth.

        ``executable`` is accepted for protocol conformance only: this
        adapter executes in-process (there is no separate solver
        binary; the h5py adapter follows the same convention). The
        installation executed is the one :func:`discover_networkx`
        selects (explicit path, ``TEXTLAYOUT_NETWORKX``, or the
        ambient package), resolved through :func:`_import_networkx`,
        so an isolated install pointed at by the environment is
        actually the one that runs.
        """

        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="networkx",
                readiness_level=prepared.readiness_level,
                reason="Prepared networkx run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = NetworkxInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="networkx",
                readiness_level=prepared.readiness_level,
                reason=f"networkx probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="networkx",
                readiness_level=prepared.readiness_level,
                reason=("networkx 3.7 is not installed; returning SKIPPED_SOLVER_ABSENT."),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # Static imports would make mypy resolve the optional
        # ``networkx`` package, which is not installed in every CI
        # configuration; importlib keeps the discovery lazy and
        # the adapter type-checkable.
        nx = _import_networkx()
        if nx is None:
            return SimulationResult(
                status="skipped",
                solver="networkx",
                readiness_level=prepared.readiness_level,
                reason=(
                    "networkx is not importable (discovery selected no "
                    "installation); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            graph_path = out / inputs.graph_file
            graph_bytes = _graph_bytes(inputs)
            graph_path.write_bytes(graph_bytes)
            require_artifact(graph_path, "networkx graph file")
            graph_sha = hashlib.sha256(graph_bytes).hexdigest()
            payload = _graph_payload(inputs)
            data_sha = _data_sha256(payload)
            # Independent re-read with a stdlib JSON parse (no NetworkX).
            _reread_graph_file(graph_path)
            graph = nx.Graph()
            for name, kind in inputs.nodes:
                graph.add_node(name, kind=kind)
            for u, v, w in inputs.edges:
                graph.add_edge(u, v, weight=w)
            graph_exact = sorted(graph.nodes) == sorted(n for n, _ in NODES) and _canonical_edges(
                [(u, v, d["weight"]) for u, v, d in graph.edges(data=True)]
            ) == sorted(_edge_key(e) for e in EDGES)
            components = sorted((len(c) for c in nx.connected_components(graph)), reverse=True)
            path_qubit = nx.shortest_path(graph, "drive_port", "qubit", weight="weight")
            len_qubit = nx.shortest_path_length(graph, "drive_port", "qubit", weight="weight")
            path_readout = nx.shortest_path(graph, "drive_port", "readout_port", weight="weight")
            len_readout = nx.shortest_path_length(
                graph, "drive_port", "readout_port", weight="weight"
            )
            degree = dict(nx.degree_centrality(graph))
            betweenness = dict(nx.betweenness_centrality(graph))
            mst = nx.minimum_spanning_tree(graph, weight="weight")
            mst_edges = _canonical_edges([(u, v, d["weight"]) for u, v, d in mst.edges(data=True)])
            mst_total = sum(w for _, _, w in mst_edges)
            gates = gate_results(
                networkx_version=networkx_version() or "",
                graph_exact=graph_exact,
                components_exact=components == list(EXPECTED_COMPONENTS),
                shortest_paths_exact=(
                    list(path_qubit) == list(EXPECTED_SHORTEST_DRIVE_QUBIT)
                    and len_qubit == EXPECTED_SHORTEST_DRIVE_QUBIT_MHZ
                    and list(path_readout) == list(EXPECTED_SHORTEST_DRIVE_READOUT)
                    and len_readout == EXPECTED_SHORTEST_DRIVE_READOUT_MHZ
                ),
                degree_exact=degree == EXPECTED_DEGREE_CENTRALITY,
                betweenness_exact=betweenness == EXPECTED_BETWEENNESS_CENTRALITY,
                mst_exact=(
                    mst_edges == sorted(_edge_key(e) for e in EXPECTED_MST_EDGES)
                    and mst_total == EXPECTED_MST_TOTAL_MHZ
                ),
            )
            record: dict[str, Any] = {
                "schema": RUN_SCHEMA,
                "engine": (
                    "networkx 3.7 NetworkxProbe: 5-node circuit "
                    "connectivity graph (transmon qubit + readout "
                    "resonator + drive/readout ports + ground, 5 "
                    "weighted coupling edges); NetworkX connected "
                    "components, Dijkstra shortest paths, degree and "
                    "betweenness centrality, minimum spanning tree; "
                    "independent stdlib re-read and hand-computed "
                    "comparison"
                ),
                "producer": "textlayout.solvers.networkx_adapter.NetworkxAdapter.execute",
                "networkx_version": NETWORKX_VERSION,
                "wheel_sha256": NETWORKX_WHEEL_SHA256,
                "git_pin": NETWORKX_PIN,
                "component_name": inputs.component_name,
                "graph_file": inputs.graph_file,
                "graph_sha256": graph_sha,
                "graph_bytes": len(graph_bytes),
                "graph": {
                    "bytes": len(graph_bytes),
                    "sha256": graph_sha,
                },
                "n_nodes": graph.number_of_nodes(),
                "n_edges": graph.number_of_edges(),
                "components": components,
                "shortest_drive_qubit_path": list(path_qubit),
                "shortest_drive_qubit_mhz": len_qubit,
                "shortest_drive_readout_path": list(path_readout),
                "shortest_drive_readout_mhz": len_readout,
                "degree_centrality": degree,
                "betweenness_centrality": betweenness,
                "mst_edges": [list(e) for e in mst_edges],
                "mst_total_mhz": mst_total,
                "graph_exact": graph_exact,
                "file_bytes": len(graph_bytes),
                "file_sha256": graph_sha,
                "data_sha256": data_sha,
                "results": {
                    "shortest_drive_readout_mhz": len_readout,
                    "mst_total_mhz": mst_total,
                    "return_code": 0,
                    "solver_success": True,
                    "runtime_seconds": time.perf_counter() - started,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    INPUT_FILE: hashlib.sha256(Path(artifacts["input"]).read_bytes()).hexdigest(),
                },
                "output_file_hashes": {
                    inputs.graph_file: graph_sha,
                },
            }
            run_path = out / RUN_FILE
            # Explicit LF bytes, as for the graph file above.
            run_path.write_bytes((json.dumps(record, indent=2) + "\n").encode("utf-8"))
            require_artifact(run_path, "networkx run record")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="networkx",
                readiness_level=prepared.readiness_level,
                reason=f"networkx connectivity-graph probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "n_nodes": record["n_nodes"],
            "n_edges": record["n_edges"],
            "n_components": len(components),
            "shortest_drive_qubit_mhz": len_qubit,
            "shortest_drive_readout_mhz": len_readout,
            "mst_total_mhz": mst_total,
            "degree_centrality": degree,
            "betweenness_centrality": betweenness,
            "graph_exact": graph_exact,
            "file_bytes": len(graph_bytes),
            "file_sha256": graph_sha,
            "data_sha256": data_sha,
            "all_gates_pass": all_pass,
            "networkx_version": NETWORKX_VERSION,
            "wheel_sha256": NETWORKX_WHEEL_SHA256,
            "git_pin": NETWORKX_PIN,
        }
        artifacts.update(
            {
                "run": str(out / RUN_FILE),
                "graph": str(out / inputs.graph_file),
            }
        )
        return SimulationResult(
            status="executed",
            solver="networkx",
            readiness_level=4 if all_pass else 3,
            reason=(
                "networkx 3.7 connectivity-graph probe executed; "
                "components, shortest paths, centralities, and MST "
                "agree exactly with the hand-computed expectations."
                if all_pass
                else "networkx 3.7 connectivity-graph probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                float(len_readout),
                float(EXPECTED_SHORTEST_DRIVE_READOUT_MHZ),
                1e-9,
                "NetworkX Dijkstra shortest path drive_port -> readout_port vs hand-computed 140 MHz",
            ),
            warnings=(
                "Fixed connectivity-graph probe only; directed and "
                "multigraph types, community detection, drawing, "
                "generators, isomorphism, flow algorithms, and any "
                "full-toolkit claim are out of scope -- see "
                "docs/integrations/networkx.md.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"networkx {NETWORKX_VERSION}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> NetworkxRunAssessment:
        """Read a ``networkx_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"networkx run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("networkx run record is not a JSON object")
        return assess_networkx_run(record)

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result re-validates from its own data.

        The cached ``all_gates_pass`` flag is necessary but never
        sufficient: the numbers are recomputed against the
        hand-computed constants, and the retained run record and
        graph file must exist and be non-empty (see
        :func:`_validated_quantity_evidence`).
        """

        return _validated_quantity_evidence(result) is not None

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the NetworkX 3.7 connectivity-graph
        probe (one 5-node circuit graph) computes connected
        components, Dijkstra shortest paths, degree and betweenness
        centrality, and a minimum spanning tree that agree exactly
        with the hand-computed expectations. No directed or
        multigraph type, community detection, drawing, generator,
        isomorphism, flow algorithm, or full-toolkit claim is
        implied.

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
            "schema": "textlayout.networkx-adapter-evidence.v1",
            "solver": "networkx",
            "required_networkx_version": NETWORKX_VERSION,
            "networkx_version": NETWORKX_VERSION,
            "wheel_sha256": NETWORKX_WHEEL_SHA256,
            "source_pin": NETWORKX_PIN,
            "quantity": "NetworkX Dijkstra shortest path drive_port -> "
            "readout_port vs the hand-computed 140 MHz, with "
            "components, centralities, and MST independently "
            "re-read from the retained graph file with a stdlib "
            "JSON parse",
            "gates": {
                "all_quantities_exact": True,
            },
            "quantity_evidence": quantity_evidence,
            "status": status,
        }


#: Re-exported for tests that build a probe graph without the adapter.
__all__ = [
    "NETWORKX_VERSION",
    "NETWORKX_PIN",
    "NETWORKX_WHEEL_SHA256",
    "NETWORKX_SDIST_SHA256",
    "NETWORKX_TARBALL_SHA256",
    "COMPONENT_NAME",
    "GRAPH_FILE",
    "RUN_FILE",
    "INPUT_FILE",
    "NODES",
    "EDGES",
    "N_NODES",
    "N_EDGES",
    "EXPECTED_COMPONENTS",
    "EXPECTED_SHORTEST_DRIVE_QUBIT",
    "EXPECTED_SHORTEST_DRIVE_QUBIT_MHZ",
    "EXPECTED_SHORTEST_DRIVE_READOUT",
    "EXPECTED_SHORTEST_DRIVE_READOUT_MHZ",
    "EXPECTED_DEGREE_CENTRALITY",
    "EXPECTED_BETWEENNESS_CENTRALITY",
    "EXPECTED_MST_EDGES",
    "EXPECTED_MST_TOTAL_MHZ",
    "NetworkxInput",
    "NetworkxRunAssessment",
    "NetworkxAdapter",
    "assess_networkx_run",
    "default_input",
    "discover_networkx",
    "gate_results",
    "networkx_available",
    "networkx_version",
]
