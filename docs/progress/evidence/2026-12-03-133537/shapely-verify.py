"""Independent Shapely #036 verification (stdlib only).

No repository code is imported or executed: this script re-reads the
retained ``ShapelyProbe.wkt`` and ``shapely_run.json`` with its own
stdlib-only WKT parser (POLYGON / MULTIPOLYGON, ring closure) and
compares the per-geometry vertex sets, bounding boxes and shoelace
areas against the predeclared smoke-case truth and against Shapely's
own reported areas/bounds and its own WKT re-read of the written
file in the run record. It writes
``shapely-reference-comparison.json`` next to the inputs. Run with
system python3:

  python3 shapely-verify.py <evidence-dir>

Smoke case (predeclared): A is the 60 x 50 um rectangle (0, 0)-(60, 50);
B is the 60 x 50 um rectangle (40, 0)-(100, 50); C is the explicit
60 x 30 um polygon (200, 100)-(260, 130). The union of A and B is the
100 x 50 um rectangle (area 5000.0 um^2); the intersection is
(40, 0)-(60, 50) (1000.0 um^2); A minus B is (0, 0)-(40, 50)
(2000.0 um^2); the symmetric difference is the two 40 x 50 um side
pieces (4000.0 um^2); the mitre buffer of A by 10 um is the 80 x 70 um
rectangle (-10, -10)-(70, 60) (5600.0 um^2); C is 1800.0 um^2; the
union plus C is 6800.0 um^2. Shapely's own reported areas/bounds and
its own WKT re-read of the written file (``shapely.from_wkt``) are
compared as second, independent readings.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

EXPECTED_UNION_VERTICES = frozenset(
    {
        (0.0, 0.0),
        (0.0, 50.0),
        (40.0, 0.0),
        (40.0, 50.0),
        (60.0, 0.0),
        (60.0, 50.0),
        (100.0, 0.0),
        (100.0, 50.0),
    }
)
EXPECTED_C_VERTICES = frozenset(
    {(200.0, 100.0), (260.0, 100.0), (260.0, 130.0), (200.0, 130.0)}
)
EXPECTED_BUFFER_VERTICES = frozenset(
    {(-10.0, -10.0), (70.0, -10.0), (70.0, 60.0), (-10.0, 60.0)}
)
EXPECTED_AREA_UNION_UM2 = 5000.0
EXPECTED_AREA_INTERSECTION_UM2 = 1000.0
EXPECTED_AREA_DIFFERENCE_UM2 = 2000.0
EXPECTED_AREA_SYMDIFF_UM2 = 4000.0
EXPECTED_AREA_C_UM2 = 1800.0
EXPECTED_AREA_BUFFER_UM2 = 5600.0
EXPECTED_TOTAL_AREA_UM2 = 6800.0
EXPECTED_BBOX_UNION_UM = (0.0, 0.0, 100.0, 50.0)
EXPECTED_BBOX_INTERSECTION_UM = (40.0, 0.0, 60.0, 50.0)
EXPECTED_BBOX_DIFFERENCE_UM = (0.0, 0.0, 40.0, 50.0)
EXPECTED_BBOX_C_UM = (200.0, 100.0, 260.0, 130.0)
EXPECTED_BBOX_BUFFER_UM = (-10.0, -10.0, 70.0, 60.0)
GATE_MAX_REL_AREA_ERROR = 1e-12


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def _split_top_level(text: str) -> list[str]:
    if not (text.startswith("(") and text.endswith(")")):
        raise ValueError(f"malformed WKT group: {text[:40]!r}")
    inner = text[1:-1]
    parts: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(inner):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                raise ValueError("unbalanced parentheses in WKT")
        elif char == "," and depth == 0:
            parts.append(inner[start:index].strip())
            start = index + 1
    if depth != 0:
        raise ValueError("unbalanced parentheses in WKT")
    parts.append(inner[start:].strip())
    return [part for part in parts if part]


def _parse_polygon_rings(text: str) -> list[list[tuple[float, float]]]:
    rings: list[list[tuple[float, float]]] = []
    # ``text`` is the inside of the polygon's parentheses: one ring
    # group "(x y, ...)" or several "(...), (...)". Wrap it once so the
    # top-level split returns the ring groups, not the coordinates.
    for group in _split_top_level("(" + text + ")"):
        if not (group.startswith("(") and group.endswith(")")):
            raise ValueError(f"malformed WKT ring: {group[:40]!r}")
        points: list[tuple[float, float]] = []
        for pair in group[1:-1].split(","):
            fields = pair.strip().split()
            if len(fields) != 2:
                raise ValueError(f"malformed WKT coordinate: {pair!r}")
            points.append((float(fields[0]), float(fields[1])))
        if len(points) < 4 or points[0] != points[-1]:
            raise ValueError("WKT ring does not close")
        rings.append(points[:-1])
    return rings


def parse_wkt(text: str) -> list[list[tuple[float, float]]]:
    stripped = text.strip()
    polygons: list[str] = []
    if stripped.startswith("POLYGON"):
        polygons = [stripped[len("POLYGON"):].strip()]
    elif stripped.startswith("MULTIPOLYGON"):
        polygons = _split_top_level(stripped[len("MULTIPOLYGON"):].strip())
    else:
        raise ValueError(f"unsupported WKT geometry: {stripped[:40]!r}")
    rings: list[list[tuple[float, float]]] = []
    for polygon in polygons:
        if not (polygon.startswith("(") and polygon.endswith(")")):
            raise ValueError(f"malformed WKT polygon: {polygon[:40]!r}")
        rings.extend(_parse_polygon_rings(polygon[1:-1]))
    if not rings:
        raise ValueError("WKT geometry holds no rings")
    return rings


def polygon_area_um2(ring: list[tuple[float, float]]) -> float:
    total = 0.0
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def bbox_um(
    rings: list[list[tuple[float, float]]],
) -> tuple[float, float, float, float]:
    xs = [x for ring in rings for (x, _y) in ring]
    ys = [y for ring in rings for (_x, y) in ring]
    return (min(xs), min(ys), max(xs), max(ys))


def geometry_sha(
    geometries: dict[str, list[list[tuple[float, float]]]],
) -> str:
    parts = []
    for key in sorted(geometries):
        for ring in sorted(geometries[key]):
            parts.append(
                key + ":" + ",".join(f"{x:g},{y:g}" for x, y in sorted(ring))
            )
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def main() -> int:
    evidence = Path(sys.argv[1])
    wkt_path = evidence / "ShapelyProbe.wkt"
    run_path = evidence / "shapely_run.json"
    wkt_bytes = wkt_path.read_bytes()
    wkt_text = wkt_bytes.decode("utf-8")
    run = json.loads(run_path.read_text(encoding="utf-8"))
    lines = wkt_text.strip().splitlines()
    parsed: dict[str, list[list[tuple[float, float]]]] = {}
    for line in lines:
        label, _, wkt = line.partition(": ")
        parsed[label.lower()] = parse_wkt(wkt)
    union_rings = parsed["union"]
    c_rings = parsed["c"]
    buffer_rings = parsed["buffer"]
    union_area = polygon_area_um2(union_rings[0])
    c_area = polygon_area_um2(c_rings[0])
    buffer_area = polygon_area_um2(buffer_rings[0])
    total_area = union_area + c_area
    geometries = run["geometries"]
    reread = run["shapely_reread"]
    results = run["results"]
    checks = {
        "wkt_has_three_lines": len(lines) == 3,
        "wkt_labels_are_union_c_buffer": (
            [line.partition(": ")[0] for line in lines]
            == ["UNION", "C", "BUFFER"]
        ),
        "wkt_sha256_matches_run_record": (
            hashlib.sha256(wkt_bytes).hexdigest() == run["wkt_sha256"]
        ),
        "wkt_bytes_match_run_record": len(wkt_bytes) == run["wkt_bytes"],
        "geometry_sha_matches_run_record": (
            geometry_sha(parsed) == run["geometry_sha256"]
        ),
        "union_vertices_exact": (
            frozenset(p for ring in union_rings for p in ring)
            == EXPECTED_UNION_VERTICES
        ),
        "union_area_exact": union_area == EXPECTED_AREA_UNION_UM2,
        "union_bbox_exact": bbox_um(union_rings) == EXPECTED_BBOX_UNION_UM,
        "c_vertices_exact": (
            frozenset(p for ring in c_rings for p in ring) == EXPECTED_C_VERTICES
        ),
        "c_area_exact": c_area == EXPECTED_AREA_C_UM2,
        "c_bbox_exact": bbox_um(c_rings) == EXPECTED_BBOX_C_UM,
        "buffer_vertices_exact": (
            frozenset(p for ring in buffer_rings for p in ring)
            == EXPECTED_BUFFER_VERTICES
        ),
        "buffer_area_exact": buffer_area == EXPECTED_AREA_BUFFER_UM2,
        "buffer_bbox_exact": bbox_um(buffer_rings) == EXPECTED_BBOX_BUFFER_UM,
        "total_area_exact": total_area == EXPECTED_TOTAL_AREA_UM2,
        "run_record_union_area_matches_reread": (
            rel_err(float(geometries["union"]["area_um2"]), union_area)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "run_record_c_area_matches_reread": (
            rel_err(float(geometries["c"]["area_um2"]), c_area)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "run_record_buffer_area_matches_reread": (
            rel_err(float(geometries["buffer"]["area_um2"]), buffer_area)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "run_record_total_matches_reread": (
            rel_err(float(results["total_area_um2"]), total_area)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "run_record_union_ring_matches_reread": (
            geometries["union"]["ring_um"]
            == [list(p) for p in union_rings[0]]
        ),
        "run_record_c_ring_matches_reread": (
            geometries["c"]["ring_um"] == [list(p) for p in c_rings[0]]
        ),
        "run_record_buffer_ring_matches_reread": (
            geometries["buffer"]["ring_um"] == [list(p) for p in buffer_rings[0]]
        ),
        "shapely_union_area_agrees": (
            rel_err(float(geometries["union"]["shapely_area_um2"]), union_area)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "shapely_intersection_area_is_1000": (
            rel_err(
                float(geometries["intersection"]["shapely_area_um2"]),
                EXPECTED_AREA_INTERSECTION_UM2,
            )
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "shapely_intersection_bounds_exact": (
            tuple(geometries["intersection"]["shapely_bounds_um"])
            == EXPECTED_BBOX_INTERSECTION_UM
        ),
        "shapely_difference_area_is_2000": (
            rel_err(
                float(geometries["difference"]["shapely_area_um2"]),
                EXPECTED_AREA_DIFFERENCE_UM2,
            )
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "shapely_difference_bounds_exact": (
            tuple(geometries["difference"]["shapely_bounds_um"])
            == EXPECTED_BBOX_DIFFERENCE_UM
        ),
        "shapely_symdiff_area_is_4000": (
            rel_err(
                float(geometries["symdiff"]["shapely_area_um2"]),
                EXPECTED_AREA_SYMDIFF_UM2,
            )
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "shapely_symdiff_is_multipolygon": (
            geometries["symdiff"]["geom_type"] == "MultiPolygon"
        ),
        "shapely_c_area_agrees": (
            rel_err(float(geometries["c"]["shapely_area_um2"]), c_area)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "shapely_buffer_area_agrees": (
            rel_err(float(geometries["buffer"]["shapely_area_um2"]), buffer_area)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "shapely_reread_union_area_agrees": (
            rel_err(float(reread["union"]["area_um2"]), union_area)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "shapely_reread_union_bounds_exact": (
            tuple(reread["union"]["bounds_um"]) == EXPECTED_BBOX_UNION_UM
        ),
        "shapely_reread_union_vertices_exact": (
            frozenset(tuple(p) for p in reread["union"]["vertices_um"])
            == EXPECTED_UNION_VERTICES
        ),
        "shapely_reread_c_area_agrees": (
            rel_err(float(reread["c"]["area_um2"]), c_area)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "shapely_reread_buffer_area_agrees": (
            rel_err(float(reread["buffer"]["area_um2"]), buffer_area)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "shapely_reread_buffer_vertices_exact": (
            frozenset(tuple(p) for p in reread["buffer"]["vertices_um"])
            == EXPECTED_BUFFER_VERTICES
        ),
        "run_record_all_gates_pass": run["all_gates_pass"] is True,
        "run_record_gate_count_is_35": len(run["gate_results"]) == 35,
        "run_record_all_gate_results_true": all(run["gate_results"].values()),
        "run_record_version_is_2.2.0": run["shapely_version"] == "2.2.0",
        "run_record_wheel_sha256_matches_pin": (
            run["wheel_sha256"]
            == "650a5f4d8a8e3c96982079d8c99b6ddbe6602bbd1e34c75c2b95dbc0d28ac997"
        ),
        "run_record_git_pin_matches_tag": (
            run["git_pin"] == "229c71f7128713b37201f3c77336d32b52467454"
        ),
    }
    comparison = {
        "schema": "textlayout.shapely-reference-comparison.v1",
        "wkt_file": "ShapelyProbe.wkt",
        "wkt_sha256": hashlib.sha256(wkt_bytes).hexdigest(),
        "wkt_bytes": len(wkt_bytes),
        "geometry_sha256": geometry_sha(parsed),
        "independent": {
            "union_area_um2": union_area,
            "c_area_um2": c_area,
            "buffer_area_um2": buffer_area,
            "total_area_um2": total_area,
            "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
            "rel_total_area_error": rel_err(total_area, EXPECTED_TOTAL_AREA_UM2),
            "union_bbox_um": list(bbox_um(union_rings)),
            "c_bbox_um": list(bbox_um(c_rings)),
            "buffer_bbox_um": list(bbox_um(buffer_rings)),
        },
        "shapely_report": {
            "union_area_um2": geometries["union"]["shapely_area_um2"],
            "intersection_area_um2": geometries["intersection"][
                "shapely_area_um2"
            ],
            "difference_area_um2": geometries["difference"]["shapely_area_um2"],
            "symdiff_area_um2": geometries["symdiff"]["shapely_area_um2"],
            "c_area_um2": geometries["c"]["shapely_area_um2"],
            "buffer_area_um2": geometries["buffer"]["shapely_area_um2"],
        },
        "shapely_reread": {
            "union_area_um2": reread["union"]["area_um2"],
            "c_area_um2": reread["c"]["area_um2"],
            "buffer_area_um2": reread["buffer"]["area_um2"],
        },
        "checks": checks,
        "all_checks_pass": all(checks.values()),
    }
    (evidence / "shapely-reference-comparison.json").write_text(
        json.dumps(comparison, indent=2) + "\n", encoding="utf-8"
    )
    print(f"checks: {sum(checks.values())}/{len(checks)} pass")
    for name, ok in checks.items():
        if not ok:
            print(f"  FAIL: {name}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
