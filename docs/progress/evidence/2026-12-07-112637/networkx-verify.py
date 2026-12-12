"""Re-read the retained #073 NetworkX evidence and regenerate the comparison.

Stdlib only: re-reads the retained ``networkx_graph.json`` with a
plain JSON parse, recomputes every quantity from first principles
(Dijkstra, BFS/Brandes betweenness, degree centrality, Kruskal MST,
connected components), re-judges the retained ``networkx_run.json``
against the gates, and writes
``networkx-reference-comparison.json``. It deliberately imports
nothing from ``textlayout`` and nothing from NetworkX -- the
evidence must regenerate in an environment where neither is
installed, so the fixed smoke case (5-node circuit connectivity
graph) and the gate logic are mirrored here from first principles.
If the smoke case ever changes, this script must change with it;
it validates the record against the pinned constants and fails
loudly otherwise.

Run from the repository root:

    python docs/progress/evidence/2026-12-07-112637/networkx-verify.py
"""

import hashlib
import heapq
import json
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parent

#: Fixed smoke case, mirrored from the adapter (see
#: ``src/textlayout/solvers/networkx_adapter.py``). Pinned: the
#: evidence in this directory is the record of this one case.
NODES = (
    ("drive_port", "port"),
    ("qubit", "transmon"),
    ("resonator", "readout_resonator"),
    ("readout_port", "port"),
    ("ground", "ground"),
)
EDGES = (
    ("drive_port", "qubit", 20),
    ("qubit", "resonator", 100),
    ("resonator", "readout_port", 50),
    ("qubit", "ground", 30),
    ("resonator", "ground", 40),
)
EXPECTED_COMPONENTS = [5]
EXPECTED_SHORTEST_DRIVE_QUBIT = ["drive_port", "qubit"]
EXPECTED_SHORTEST_DRIVE_QUBIT_MHZ = 20
EXPECTED_SHORTEST_DRIVE_READOUT = [
    "drive_port",
    "qubit",
    "ground",
    "resonator",
    "readout_port",
]
EXPECTED_SHORTEST_DRIVE_READOUT_MHZ = 140
EXPECTED_DEGREE = {
    "drive_port": 0.25,
    "qubit": 0.75,
    "resonator": 0.75,
    "readout_port": 0.25,
    "ground": 0.5,
}
EXPECTED_BETWEENNESS = {
    "drive_port": 0.0,
    "qubit": 0.5,
    "resonator": 0.5,
    "readout_port": 0.0,
    "ground": 0.0,
}
EXPECTED_MST_EDGES = [
    ["drive_port", "qubit", 20],
    ["ground", "qubit", 30],
    ["ground", "resonator", 40],
    ["readout_port", "resonator", 50],
]
EXPECTED_MST_TOTAL_MHZ = 140
RUN_SCHEMA = "textlayout.networkx-run.v1"


def _adjacency():
    adj = {name: {} for name, _ in NODES}
    for u, v, w in EDGES:
        adj[u][v] = w
        adj[v][u] = w
    return adj


def dijkstra(adj, source, target):
    """(path, length) by Dijkstra over integer MHz weights."""

    dist = {source: 0}
    prev = {}
    heap = [(0, source)]
    while heap:
        cost, node = heapq.heappop(heap)
        if cost != dist[node]:
            continue
        if node == target:
            break
        for nbr, w in adj[node].items():
            nxt = cost + w
            if nxt < dist.get(nbr, 1 << 62):
                dist[nbr] = nxt
                prev[nbr] = node
                heapq.heappush(heap, (nxt, nbr))
    path = [target]
    while path[-1] != source:
        path.append(prev[path[-1]])
    return list(reversed(path)), dist[target]


def components(adj):
    seen = set()
    sizes = []
    for start in adj:
        if start in seen:
            continue
        stack = [start]
        size = 0
        while stack:
            node = stack.pop()
            if node in seen:
                continue
            seen.add(node)
            size += 1
            stack.extend(adj[node])
        sizes.append(size)
    return sorted(sizes, reverse=True)


def degree_centrality(adj):
    n = len(adj)
    return {node: len(adj[node]) / (n - 1) for node in adj}


def betweenness_centrality(adj):
    """Brandes (unweighted, normalized), as NetworkX computes it."""

    nodes = list(adj)
    betweenness = {node: 0.0 for node in nodes}
    for source in nodes:
        stack = []
        pred = {node: [] for node in nodes}
        sigma = {node: 0.0 for node in nodes}
        sigma[source] = 1.0
        dist = {node: -1 for node in nodes}
        dist[source] = 0
        queue = [source]
        while queue:
            node = queue.pop(0)
            stack.append(node)
            for nbr in adj[node]:
                if dist[nbr] < 0:
                    queue.append(nbr)
                    dist[nbr] = dist[node] + 1
                if dist[nbr] == dist[node] + 1:
                    sigma[nbr] += sigma[node]
                    pred[nbr].append(node)
        delta = {node: 0.0 for node in nodes}
        while stack:
            node = stack.pop()
            for p in pred[node]:
                delta[p] += (sigma[p] / sigma[node]) * (1.0 + delta[node])
            if node != source:
                betweenness[node] += delta[node]
    n = len(nodes)
    scale = 2.0 / ((n - 1) * (n - 2)) if n > 2 else 0.0
    return {node: value * scale / 2.0 for node, value in betweenness.items()}


def kruskal_mst(adj):
    """(edge list, total) by Kruskal over integer MHz weights."""

    parent = {node: node for node in adj}

    def find(node):
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    edges = sorted(
        (w, min(u, v), max(u, v))
        for u, nbrs in adj.items()
        for v, w in nbrs.items()
        if u < v
    )
    taken = []
    total = 0
    for w, u, v in edges:
        ru, rv = find(u), find(v)
        if ru != rv:
            parent[ru] = rv
            taken.append([u, v, w])
            total += w
    return taken, total


def assess_run_record(run):
    """Re-judge a run record against the gates, from the record's numbers.

    Mirrors the adapter's strict assessment: the gates are
    recomputed from the recorded quantities, never trusted from the
    record's own ``all_gates_pass`` flag, so a tampered record
    cannot pass by editing the flag. Returns True when every gate
    passes; raises ValueError on any structural failure.
    """

    try:
        if run["schema"] != RUN_SCHEMA:
            raise ValueError(f"networkx run schema is not {RUN_SCHEMA}: {run['schema']!r}")
        if run["networkx_version"] != "3.7":
            raise ValueError("networkx run networkx_version is not 3.7")
        if run["n_nodes"] != 5 or run["n_edges"] != 5:
            raise ValueError("networkx run node/edge counts are not 5/5")
        if run["components"] != EXPECTED_COMPONENTS:
            raise ValueError("networkx run components are not [5]")
        if list(run["shortest_drive_qubit_path"]) != EXPECTED_SHORTEST_DRIVE_QUBIT:
            raise ValueError("networkx run shortest drive->qubit path is not the expected path")
        if run["shortest_drive_qubit_mhz"] != EXPECTED_SHORTEST_DRIVE_QUBIT_MHZ:
            raise ValueError("networkx run shortest drive->qubit length is not 20 MHz")
        if list(run["shortest_drive_readout_path"]) != EXPECTED_SHORTEST_DRIVE_READOUT:
            raise ValueError("networkx run shortest drive->readout path is not the expected path")
        if run["shortest_drive_readout_mhz"] != EXPECTED_SHORTEST_DRIVE_READOUT_MHZ:
            raise ValueError("networkx run shortest drive->readout length is not 140 MHz")
        if run["degree_centrality"] != EXPECTED_DEGREE:
            raise ValueError("networkx run degree centrality is not the hand-computed map")
        if run["betweenness_centrality"] != EXPECTED_BETWEENNESS:
            raise ValueError("networkx run betweenness centrality is not the hand-computed map")
        mst = sorted(
            [min(u, v), max(u, v), w] for u, v, w in (list(e) for e in run["mst_edges"])
        )
        if mst != EXPECTED_MST_EDGES:
            raise ValueError("networkx run MST edges are not the hand-computed set")
        if run["mst_total_mhz"] != EXPECTED_MST_TOTAL_MHZ:
            raise ValueError("networkx run MST total is not 140 MHz")
        if run["graph_exact"] is not True:
            raise ValueError("networkx run graph_exact is not true")
        file_bytes = run["file_bytes"]
        if isinstance(file_bytes, bool) or not isinstance(file_bytes, int):
            raise ValueError("networkx run file_bytes is not an integer")
        for label in ("file_sha256", "data_sha256"):
            digest = run[label]
            if (
                not isinstance(digest, str)
                or len(digest) != 64
                or any(c not in "0123456789abcdef" for c in digest)
            ):
                raise ValueError(f"networkx run {label} is not 64 hex")
        results = run["results"]
        if not isinstance(results, dict) or results.get("solver_success") is not True:
            raise ValueError("networkx run results solver_success is not true")
        return_code = results.get("return_code")
        if isinstance(return_code, bool) or not isinstance(return_code, int) or return_code != 0:
            raise ValueError("networkx run results return_code is not 0")
        return True
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"networkx run record is missing required fields: {exc}") from exc


def main():
    graph_path = EVIDENCE / "networkx_graph.json"
    run_path = EVIDENCE / "networkx_run.json"
    graph = json.loads(graph_path.read_bytes())
    nodes_match = [(n["name"], n["kind"]) for n in graph["nodes"]] == list(NODES)
    edges_match = sorted(
        (min(e["source"], e["target"]), max(e["source"], e["target"]), e["weight_mhz"])
        for e in graph["edges"]
    ) == sorted((min(u, v), max(u, v), w) for u, v, w in EDGES)
    adj = _adjacency()
    path_qubit, len_qubit = dijkstra(adj, "drive_port", "qubit")
    path_readout, len_readout = dijkstra(adj, "drive_port", "readout_port")
    mst_edges, mst_total = kruskal_mst(adj)
    run_record = json.loads(run_path.read_bytes())
    all_gates_pass = assess_run_record(run_record)
    comparison = {
        "schema": "textlayout.networkx-reference-comparison.v1",
        "reread_nodes_match_predeclared": nodes_match,
        "reread_edges_match_predeclared": edges_match,
        "stdlib_components": components(adj),
        "stdlib_shortest_drive_qubit_path": path_qubit,
        "stdlib_shortest_drive_qubit_mhz": len_qubit,
        "stdlib_shortest_drive_readout_path": path_readout,
        "stdlib_shortest_drive_readout_mhz": len_readout,
        "stdlib_degree_centrality_matches": degree_centrality(adj) == EXPECTED_DEGREE,
        "stdlib_betweenness_centrality_matches": (
            betweenness_centrality(adj) == EXPECTED_BETWEENNESS
        ),
        "stdlib_mst_edges": mst_edges,
        "stdlib_mst_total_mhz": mst_total,
        "run_record_assessment_all_gates_pass": all_gates_pass,
        "file_sha256_matches_run_record": hashlib.sha256(graph_path.read_bytes()).hexdigest()
        == run_record["file_sha256"],
    }
    (EVIDENCE / "networkx-reference-comparison.json").write_bytes(
        (json.dumps(comparison, indent=2) + "\n").encode("utf-8")
    )
    print(json.dumps(comparison, indent=2))


if __name__ == "__main__":
    main()
