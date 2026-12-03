"""Independent Gmsh #039 verification (stdlib only).

No repository code is imported or executed: this script re-reads
the retained ``GmshProbe.msh`` and ``gmsh_run.json`` with its own
stdlib-only ASCII MSH 4.1 parser and compares the node count, the
tetrahedron / surface-triangle / edge-line / point element counts,
the volume summed over the tetrahedra, the surface area summed over
the surface triangles, and the bounds against the predeclared
smoke-case truth and against Gmsh's own in-memory node/element
data and the independent re-read in the run record. It writes
``gmsh-reference-comparison.json`` next to the inputs. Run with
system python3:

  python3 gmsh-verify.py <evidence-dir>

Smoke case (predeclared): the unit cube is the 1 x 1 x 1 um box
at the origin corner (bounds (0, 0, 0)-(1, 1, 1)), built with
Gmsh's OCC kernel and meshed in 3D at characteristic length
0.5 um. Analytic truth: volume 1*1*1 = 1.0 um^3, surface area
6*1*1 = 6.0 um^2. Observed on pinned gmsh 4.15.2 on Linux (five
byte-identical runs): 341 nodes, 1140 tetrahedra (MSH element
type 4), 540 surface triangles (type 2), 72 edge lines (type 1),
8 point elements (type 15); the ASCII MSH 4.1 file is 50,449
bytes, format line ``4.1 0 8``. The independent reader parses the
MSH file with no Gmsh code and recomputes volume from the
tetrahedra (determinant/6) and area from the triangles (cross
products).
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

EXPECTED_VOLUME_UM3 = 1.0
EXPECTED_AREA_UM2 = 6.0
EXPECTED_BOUNDS_UM = [0.0, 0.0, 0.0, 1.0, 1.0, 1.0]
EXPECTED_NODE_COUNT = 341
EXPECTED_TET_COUNT = 1140
EXPECTED_TRI_COUNT = 540
EXPECTED_LINE_COUNT = 72
EXPECTED_POINT_COUNT = 8
EXPECTED_MSH_BYTES = 50449
EXPECTED_MSH_FORMAT = "4.1 0 8"
GMSH_VERSION = "4.15.2"
GMSH_WHEEL_SHA256 = (
    "4076a948ce22625330d1413d4982e22b5c69fc2f0f7951f5df64c778cf54108c"
)
GMSH_TAG = "gmsh_4_15_2"
GMSH_PIN = "657c8e915f60405e6cad0c8ec7faf812bfff1a60"
GATE_MAX_REL_ERROR = 1e-9
GATE_COUNT = 17


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def parse_msh41(data: bytes):
    text = data.decode("ascii")
    lines = text.splitlines()
    index = 0

    def _next() -> str:
        nonlocal index
        if index >= len(lines):
            raise ValueError("MSH file ends unexpectedly")
        line = lines[index].strip()
        index += 1
        return line

    def _skip(name: str) -> None:
        nonlocal index
        end = f"$End{name}"
        while index < len(lines) and lines[index].strip() != end:
            index += 1
        if index >= len(lines):
            raise ValueError(f"MSH file is missing {end}")
        index += 1

    if _next() != "$MeshFormat":
        raise ValueError("MSH file does not start with $MeshFormat")
    format_line = _next()
    if format_line.split() != ["4.1", "0", "8"]:
        raise ValueError(f"unexpected MSH format line: {format_line!r}")
    if _next() != "$EndMeshFormat":
        raise ValueError("MSH file is missing $EndMeshFormat")
    nodes: dict[int, tuple[float, float, float]] = {}
    elements: list[tuple[int, tuple[int, ...]]] = []
    counts = {15: 1, 1: 2, 2: 3, 4: 4}
    while index < len(lines):
        line = _next()
        if not line:
            continue
        if line == "$Entities":
            _skip("Entities")
        elif line == "$PhysicalNames":
            _skip("PhysicalNames")
        elif line == "$Nodes":
            nblocks, ntotal, _nmin, _nmax = (int(v) for v in _next().split())
            for _ in range(nblocks):
                _dim, _tag, param, count = (int(v) for v in _next().split())
                if param != 0:
                    raise ValueError("parametric nodes out of scope")
                tags = [int(_next()) for _ in range(count)]
                for tag in tags:
                    x, y, z = (float(v) for v in _next().split())
                    nodes[tag] = (x, y, z)
            if _next() != "$EndNodes":
                raise ValueError("missing $EndNodes")
            if len(nodes) != ntotal:
                raise ValueError("node count mismatch")
        elif line == "$Elements":
            nblocks, ntotal, _nmin, _nmax = (int(v) for v in _next().split())
            for _ in range(nblocks):
                _dim, _tag, etype, count = (int(v) for v in _next().split())
                if etype not in counts:
                    raise ValueError(f"unknown element type {etype}")
                for _ in range(count):
                    values = [int(v) for v in _next().split()]
                    elements.append((etype, tuple(values[1:])))
            if _next() != "$EndElements":
                raise ValueError("missing $EndElements")
            if len(elements) != ntotal:
                raise ValueError("element count mismatch")
        elif line.startswith("$"):
            raise ValueError(f"unknown MSH section: {line!r}")
        else:
            raise ValueError(f"unexpected MSH content: {line!r}")
    return format_line, nodes, elements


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


def tet_volume(a, b, c, d) -> float:
    return abs(_dot(_sub(b, a), _cross(_sub(c, a), _sub(d, a)))) / 6.0


def tri_area(a, b, c) -> float:
    cr = _cross(_sub(b, a), _sub(c, a))
    return 0.5 * (_dot(cr, cr)) ** 0.5


def geometry_sha(nodes, elements) -> str:
    def _key(v):
        return f"{v[0]!r},{v[1]!r},{v[2]!r}"

    tets = sorted(
        ";".join(sorted(_key(nodes[t]) for t in tags))
        for etype, tags in elements
        if etype == 4
    )
    tris = sorted(
        ";".join(sorted(_key(nodes[t]) for t in tags))
        for etype, tags in elements
        if etype == 2
    )
    return hashlib.sha256(
        ("\n".join(tets) + "\n---\n" + "\n".join(tris)).encode()
    ).hexdigest()


def main() -> int:
    evidence = Path(sys.argv[1])
    msh_path = evidence / "GmshProbe.msh"
    run_path = evidence / "gmsh_run.json"
    msh_bytes = msh_path.read_bytes()
    run = json.loads(run_path.read_text(encoding="utf-8"))
    fmt, nodes, elements = parse_msh41(msh_bytes)
    tets = [tags for t, tags in elements if t == 4]
    tris = [tags for t, tags in elements if t == 2]
    lines = [tags for t, tags in elements if t == 1]
    points = [tags for t, tags in elements if t == 15]
    volume = sum(tet_volume(nodes[a], nodes[b], nodes[c], nodes[d]) for a, b, c, d in tets)
    area = sum(tri_area(nodes[a], nodes[b], nodes[c]) for a, b, c in tris)
    xs = [v[0] for v in nodes.values()]
    ys = [v[1] for v in nodes.values()]
    zs = [v[2] for v in nodes.values()]
    bounds = [min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)]
    msh_sha = hashlib.sha256(msh_bytes).hexdigest()
    geo_sha = geometry_sha(nodes, elements)
    api = run["api"]
    independent = run["independent"]
    results = run["results"]
    gate_results = run["gate_results"]
    record_elements = [
        (int(item[0]), tuple(int(t) for t in item[1]))
        for item in independent["elements"]
    ]

    def close(value, exact):
        return rel_err(float(value), float(exact)) <= GATE_MAX_REL_ERROR

    checks = {
        "msh_bytes_are_50449": len(msh_bytes) == EXPECTED_MSH_BYTES,
        "msh_format_is_4.1_ascii": fmt == EXPECTED_MSH_FORMAT,
        "msh_sha256_matches_run_record": msh_sha == run["msh_sha256"],
        "msh_bytes_match_run_record": len(msh_bytes) == run["msh_bytes"],
        "geometry_sha_matches_run_record": geo_sha == run["geometry_sha256"],
        "node_count_is_341": len(nodes) == EXPECTED_NODE_COUNT,
        "tet_count_is_1140": len(tets) == EXPECTED_TET_COUNT,
        "tri_count_is_540": len(tris) == EXPECTED_TRI_COUNT,
        "line_count_is_72": len(lines) == EXPECTED_LINE_COUNT,
        "point_count_is_8": len(points) == EXPECTED_POINT_COUNT,
        "record_elements_match_parsed_file": sorted(record_elements)
        == sorted(elements),
        "record_nodes_match_parsed_file": {
            int(k): tuple(float(v) for v in coords)
            for k, coords in independent["nodes_um"].items()
        }
        == nodes,
        "msh_volume_exact": close(volume, EXPECTED_VOLUME_UM3),
        "msh_area_exact": close(area, EXPECTED_AREA_UM2),
        "msh_bounds_exact": bounds == EXPECTED_BOUNDS_UM,
        "run_record_api_volume_is_1": close(api["volume_um3"], EXPECTED_VOLUME_UM3),
        "run_record_api_area_is_6": close(api["area_um2"], EXPECTED_AREA_UM2),
        "run_record_api_bounds_exact": api["bounds_um"] == EXPECTED_BOUNDS_UM,
        "run_record_api_counts_match_file": api["node_count"] == len(nodes)
        and api["tet_count"] == len(tets)
        and api["tri_count"] == len(tris),
        "run_record_api_volume_matches_independent": close(
            api["volume_um3"], volume
        ),
        "run_record_api_area_matches_independent": close(api["area_um2"], area),
        "run_record_independent_volume_matches_reread": close(
            independent["msh_volume_um3"], volume
        ),
        "run_record_independent_area_matches_reread": close(
            independent["msh_area_um2"], area
        ),
        "run_record_independent_bounds_match_reread": independent[
            "msh_bounds_um"
        ]
        == bounds,
        "run_record_independent_counts_match_file": independent["node_count"]
        == len(nodes)
        and independent["tet_count"] == len(tets)
        and independent["tri_count"] == len(tris)
        and independent["line_count"] == len(lines)
        and independent["point_count"] == len(points),
        "run_record_total_volume_is_1": close(
            results["volume_um3"], EXPECTED_VOLUME_UM3
        ),
        "run_record_all_gates_pass": run["all_gates_pass"] is True,
        "run_record_gate_count_is_17": len(gate_results) == GATE_COUNT,
        "run_record_all_gate_results_true": all(gate_results.values()),
        "run_record_gmsh_version_is_4.15.2": run["gmsh_version"]
        == GMSH_VERSION,
        "run_record_wheel_sha256_matches_pin": run["wheel_sha256"]
        == GMSH_WHEEL_SHA256,
        "run_record_git_tag_matches_pin": run["git_tag"] == GMSH_TAG,
        "run_record_git_pin_matches_tag": run["git_pin"] == GMSH_PIN,
        "run_record_upstream_version_is_4.15.2": run[
            "gmsh_upstream_version"
        ]
        == GMSH_VERSION,
        "run_record_upstream_pin_matches_tag": run["gmsh_upstream_pin"]
        == GMSH_PIN,
    }
    comparison = {
        "schema": "textlayout.gmsh-reference-comparison.v1",
        "msh_file": "GmshProbe.msh",
        "msh_sha256": msh_sha,
        "msh_bytes": len(msh_bytes),
        "msh_format": fmt,
        "geometry_sha256": geo_sha,
        "independent": {
            "msh_volume_um3": volume,
            "msh_area_um2": area,
            "msh_bounds_um": bounds,
            "node_count": len(nodes),
            "tet_count": len(tets),
            "tri_count": len(tris),
            "line_count": len(lines),
            "point_count": len(points),
        },
        "gmsh_report": {
            "volume_um3": float(api["volume_um3"]),
            "area_um2": float(api["area_um2"]),
            "bounds_um": api["bounds_um"],
            "node_count": int(api["node_count"]),
            "tet_count": int(api["tet_count"]),
            "tri_count": int(api["tri_count"]),
        },
        "predeclared": {
            "volume_um3": EXPECTED_VOLUME_UM3,
            "area_um2": EXPECTED_AREA_UM2,
            "bounds_um": EXPECTED_BOUNDS_UM,
            "node_count": EXPECTED_NODE_COUNT,
            "tet_count": EXPECTED_TET_COUNT,
            "tri_count": EXPECTED_TRI_COUNT,
            "line_count": EXPECTED_LINE_COUNT,
            "point_count": EXPECTED_POINT_COUNT,
            "msh_bytes": EXPECTED_MSH_BYTES,
            "msh_format": EXPECTED_MSH_FORMAT,
        },
        "tolerance": {
            "max_rel_error": GATE_MAX_REL_ERROR,
            "note": (
                "tetrahedra exactly tile the cube and surface "
                "triangles exactly tile its faces: the independent "
                "file re-read is exact (observed errors 0.0) and the "
                "in-memory API sums are within ~2e-15; the 1e-9 gate "
                "rejects a wrong geometry, case, or install"
            ),
        },
        "checks": checks,
        "all_checks_pass": all(checks.values()),
        "check_count": len(checks),
    }
    out = evidence / "gmsh-reference-comparison.json"
    out.write_text(json.dumps(comparison, indent=2) + "\n", encoding="utf-8")
    failed = [k for k, v in checks.items() if not v]
    print(f"gmsh-verify: {len(checks) - len(failed)}/{len(checks)} checks pass")
    if failed:
        print("FAILED: " + ", ".join(failed))
        return 1
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
