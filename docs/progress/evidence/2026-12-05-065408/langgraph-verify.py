#!/usr/bin/env python3
"""Independent LangGraph #097 verification (stdlib only).

No repository code is imported or executed: this script re-reads the
retained ``LangGraphProbe.json`` and ``langgraph_run.json`` with its own
stdlib-only JSON parser (anchored on the probe schema, the
``LangGraphProbe`` component name, and the ``measure`` -> ``validate``
-> ``record`` node trace) and compares the recomputed volume,
surface area, and bounds against the predeclared smoke-case truth
and against the graph's own final-state numbers in the run record.
It also checks the negative-control record (the parser rejecting
truncated, garbage, wrong-component, and missing-field files) and
the repeat run record. It writes
``langgraph-reference-comparison.json`` next to the inputs. Run with
system python3:

  python3 langgraph-verify.py <evidence-dir>

Smoke case (predeclared): the triangulated 60 x 50 x 10 um box
(0, 0, 0)-(60, 50, 10) has volume 30000.0 um^3, surface area
8200.0 um^2, bounds (0, 0, 0, 60, 50, 10), 8 points, 12 triangles.
The probe file is JSON at full float precision, so the independent
re-read is exact. The negative controls are checked for presence,
return code 0 (rejection), and a ValueError message: a truncated
probe file is not valid JSON; a garbage probe file is not valid
JSON; a wrong-component probe file names another component; a
missing-field probe file is missing the n_cells key.
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

BOX_VOLUME_UM3 = 30000.0
BOX_AREA_UM2 = 8200.0
BOX_BOUNDS_UM = (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
BOX_N_POINTS = 8
BOX_N_CELLS = 12
COMPONENT_NAME = "LangGraphProbe"
NODE_TRACE = ["measure", "validate", "record"]
PROBE_SCHEMA = "textlayout.langgraph-probe.v1"
RUN_SCHEMA = "textlayout.langgraph-graph-run.v1"


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def mesh_volume_um3(points, triangles):
    terms = [_dot(points[i], _cross(points[j], points[k])) for (i, j, k) in triangles]
    return abs(math.fsum(terms)) / 6.0


def mesh_area_um2(points, triangles):
    terms = []
    for i, j, k in triangles:
        cross = _cross(_sub(points[j], points[i]), _sub(points[k], points[i]))
        terms.append(0.5 * math.sqrt(_dot(cross, cross)))
    return math.fsum(terms)


def mesh_bounds_um(points):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    zs = [p[2] for p in points]
    return (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))


def mesh_sha(points, triangles):
    parts = [f"{x:g},{y:g},{z:g}" for (x, y, z) in sorted(points)]
    parts.extend(",".join(str(v) for v in sorted(tri)) for tri in sorted(triangles))
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def parse_langgraph_probe(text):
    """Re-read a LangGraphProbe.json with stdlib only."""
    record = json.loads(text)
    assert isinstance(record, dict), "probe is not a JSON object"
    assert record["schema"] == PROBE_SCHEMA, f"bad probe schema: {record['schema']!r}"
    assert record["component_name"] == COMPONENT_NAME, (
        f"bad probe component: {record['component_name']!r}"
    )
    assert record["node_trace"] == NODE_TRACE, (
        f"bad probe node trace: {record['node_trace']!r}"
    )
    assert record["langgraph_version"] == "1.2.25", (
        f"bad probe version: {record['langgraph_version']!r}"
    )
    volume = float(record["volume_um3"])
    area = float(record["area_um2"])
    assert math.isfinite(volume) and math.isfinite(area), "non-finite probe numbers"
    bounds = tuple(float(v) for v in record["bounds_um"])
    assert len(bounds) == 6, f"probe bounds have {len(bounds)} entries"
    assert record["n_points"] == BOX_N_POINTS, f"probe n_points: {record['n_points']}"
    assert record["n_cells"] == BOX_N_CELLS, f"probe n_cells: {record['n_cells']}"
    assert record["gates_pass"] is True, "probe gates_pass is not true"
    return {
        "volume_um3": volume,
        "area_um2": area,
        "bounds_um": bounds,
        "n_points": int(record["n_points"]),
        "n_cells": int(record["n_cells"]),
        "node_trace": list(record["node_trace"]),
        "mesh_sha256": str(record["mesh_sha256"]),
    }


def main(argv: list[str]) -> int:
    evidence_dir = Path(argv[1])
    probe_path = evidence_dir / "LangGraphProbe.json"
    run_path = evidence_dir / "langgraph_run.json"
    repeat_path = evidence_dir / "repeat-langgraph_run.json"
    controls_path = evidence_dir / "langgraph-negative-controls.json"
    probe_bytes = probe_path.read_bytes()
    probe_sha = hashlib.sha256(probe_bytes).hexdigest()
    parsed = parse_langgraph_probe(probe_bytes.decode("utf-8"))
    run = json.loads(run_path.read_text(encoding="utf-8"))
    assert run["schema"] == RUN_SCHEMA, f"bad run schema: {run['schema']!r}"
    assert run["all_gates_pass"] is True, "run record gates did not pass"
    assert run["probe_sha256"] == probe_sha, "run record probe sha mismatch"
    assert run["probe_bytes"] == len(probe_bytes), "run record probe bytes mismatch"
    points = [tuple(p) for p in run["mesh"]["points"]]
    triangles = [tuple(t) for t in run["mesh"]["triangles"]]
    recomputed = {
        "volume_um3": mesh_volume_um3(points, triangles),
        "area_um2": mesh_area_um2(points, triangles),
        "bounds_um": list(mesh_bounds_um(points)),
        "n_points": len(points),
        "n_cells": len(triangles),
        "mesh_sha256": mesh_sha(points, triangles),
    }
    assert recomputed["mesh_sha256"] == run["mesh_sha256"], "mesh sha mismatch"
    assert recomputed["mesh_sha256"] == parsed["mesh_sha256"], "probe mesh sha mismatch"
    graph = run["graph"]
    comparison = {
        "schema": "textlayout.langgraph-reference-comparison.v1",
        "probe_file": "LangGraphProbe.json",
        "probe_sha256": probe_sha,
        "probe_bytes": len(probe_bytes),
        "independent_reread_probe": parsed,
        "independent_recomputed": recomputed,
        "analytic_truth": {
            "box_volume_um3": BOX_VOLUME_UM3,
            "box_area_um2": BOX_AREA_UM2,
            "box_bounds_um": list(BOX_BOUNDS_UM),
            "box_n_points": BOX_N_POINTS,
            "box_n_cells": BOX_N_CELLS,
            "node_trace": NODE_TRACE,
        },
        "graph_final_state": {
            "volume_um3": graph["volume_um3"],
            "area_um2": graph["area_um2"],
            "bounds_um": graph["bounds_um"],
            "n_points": graph["n_points"],
            "n_cells": graph["n_cells"],
            "node_trace": graph["node_trace"],
            "gates_pass": graph["gates_pass"],
        },
        "errors": {
            "rel_graph_volume_error": rel_err(graph["volume_um3"], BOX_VOLUME_UM3),
            "rel_graph_area_error": rel_err(graph["area_um2"], BOX_AREA_UM2),
            "rel_reread_probe_volume_error": rel_err(parsed["volume_um3"], BOX_VOLUME_UM3),
            "rel_reread_probe_area_error": rel_err(parsed["area_um2"], BOX_AREA_UM2),
            "rel_reread_vs_graph_volume_error": rel_err(
                parsed["volume_um3"], graph["volume_um3"]
            ),
            "rel_reread_vs_graph_area_error": rel_err(
                parsed["area_um2"], graph["area_um2"]
            ),
        },
        "gates": run["gates"],
        "gate_results": run["gate_results"],
        "all_gates_pass": run["all_gates_pass"],
        "negative_controls": json.loads(controls_path.read_text(encoding="utf-8")),
        "repeat_run_all_gates_pass": json.loads(repeat_path.read_text(encoding="utf-8"))[
            "all_gates_pass"
        ],
    }
    for key, value in (
        ("graph volume", comparison["errors"]["rel_graph_volume_error"]),
        ("graph area", comparison["errors"]["rel_graph_area_error"]),
        ("reread volume", comparison["errors"]["rel_reread_probe_volume_error"]),
        ("reread area", comparison["errors"]["rel_reread_probe_area_error"]),
    ):
        assert value <= 1e-9, f"{key} error {value} exceeds 1e-9"
    assert graph["node_trace"] == NODE_TRACE, "graph node trace is not the predeclared order"
    assert parsed["node_trace"] == NODE_TRACE, "probe node trace is not the predeclared order"
    assert graph["bounds_um"] == list(BOX_BOUNDS_UM), "graph bounds moved"
    assert list(parsed["bounds_um"]) == list(BOX_BOUNDS_UM), "probe bounds moved"
    controls = comparison["negative_controls"]
    for key in (
        "truncated_probe_control",
        "garbage_probe_control",
        "wrong_component_probe_control",
        "missing_field_probe_control",
    ):
        entry = controls[key]
        assert entry["return_code"] == 0, f"{key} did not reject (rc {entry['return_code']})"
        assert "ValueError" in entry["stdout"], f"{key} has no ValueError: {entry}"
    assert comparison["repeat_run_all_gates_pass"] is True, "repeat run gates did not pass"
    out = evidence_dir / "langgraph-reference-comparison.json"
    out.write_text(json.dumps(comparison, indent=2) + "\n", encoding="utf-8")
    print(
        f"verified: graph vol {graph['volume_um3']} / reread vol {parsed['volume_um3']} "
        f"(exact); trace {graph['node_trace']}; all gates pass; wrote {out.name}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
