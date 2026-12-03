"""Independent Clipper2 #037 verification (stdlib only).

No repository code is imported or executed: this script re-reads the
retained ``Clipper2Probe.txt`` and ``clipper2_run.json`` with its own
stdlib-only plain-text path parser and compares the per-geometry
vertex sets, bounding boxes and shoelace areas against the
predeclared smoke-case truth and against Clipper2's own reported
areas/bounds and its own area re-read of the written file in the run
record. It writes ``clipper2-reference-comparison.json`` next to the
inputs. Run with system python3:

  python3 clipper2-verify.py <evidence-dir> [<shapely-run-record>]

Smoke case (predeclared): A is the 60 x 50 um rectangle (0, 0)-(60, 50);
B is the 60 x 50 um rectangle (40, 0)-(100, 50); C is the explicit
60 x 30 um polygon (200, 100)-(260, 130), all on a 1000 units/um
integer grid. The union of A and B is the 100 x 50 um rectangle
(area 5000.0 um^2); the intersection is (40, 0)-(60, 50) (1000.0 um^2);
A minus B is (0, 0)-(40, 50) (2000.0 um^2); the symmetric difference
is the two 40 x 50 um side pieces (4000.0 um^2, two 2000.0 um^2
paths); the mitre offset of A by 10 um is the 80 x 70 um rectangle
(-10, -10)-(70, 60) (5600.0 um^2); C is 1800.0 um^2; the union plus C
is 6800.0 um^2. Clipper2's own reported areas/bounds and its own
area re-read of the written file (``pyclipper2.area`` on paths
rebuilt from the file) are compared as second, independent readings.
When a Shapely #036 run record is passed, its areas are compared as
a third, cross-engine reading: the same smoke geometry was already
executed with Shapely 2.2.0 in #036
(docs/progress/evidence/2026-12-03-133537/shapely_run.json), and
Clipper2 must agree with it exactly.

Clipper2 keeps collinear vertices on straight edges (its union ring
has six vertices, not four), so vertex-set comparison drops
exactly-collinear middle points first; the normalisation is applied
identically to every side of every comparison.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

EXPECTED_UNION_VERTICES = frozenset(
    {(0.0, 0.0), (100.0, 0.0), (100.0, 50.0), (0.0, 50.0)}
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
EXPECTED_AREA_XOR_UM2 = 4000.0
EXPECTED_AREA_XOR_PIECE_UM2 = 2000.0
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


def parse_probe_txt(text: str) -> dict[str, list[tuple[float, float]]]:
    parsed: dict[str, list[tuple[float, float]]] = {}
    for line in text.strip().splitlines():
        label, sep, rest = line.partition(": ")
        if not sep or label not in ("UNION", "C", "BUFFER"):
            raise ValueError(f"unexpected probe line: {line!r}")
        if label in parsed:
            raise ValueError(f"duplicate probe line: {label}")
        points: list[tuple[float, float]] = []
        for pair in rest.split():
            fields = pair.split(",")
            if len(fields) != 2:
                raise ValueError(f"malformed probe coordinate: {pair!r}")
            points.append((float(fields[0]), float(fields[1])))
        if len(points) < 3:
            raise ValueError(f"probe ring has too few points: {label}")
        parsed[label] = points
    if sorted(parsed) != ["BUFFER", "C", "UNION"]:
        raise ValueError(f"probe file holds unexpected geometries: {sorted(parsed)}")
    return parsed


def normalize_ring(ring: list[tuple[float, float]]) -> list[tuple[float, float]]:
    if len(ring) <= 3:
        return list(ring)
    kept: list[tuple[float, float]] = []
    n = len(ring)
    for i, point in enumerate(ring):
        prev_point = ring[(i - 1) % n]
        next_point = ring[(i + 1) % n]
        cross = (
            (point[0] - prev_point[0]) * (next_point[1] - prev_point[1])
            - (point[1] - prev_point[1]) * (next_point[0] - prev_point[0])
        )
        between = (
            min(prev_point[0], next_point[0]) <= point[0]
            <= max(prev_point[0], next_point[0])
            and min(prev_point[1], next_point[1]) <= point[1]
            <= max(prev_point[1], next_point[1])
        )
        if cross == 0.0 and between:
            continue
        kept.append(point)
    return kept if len(kept) >= 3 else list(ring)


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
    txt_path = evidence / "Clipper2Probe.txt"
    run_path = evidence / "clipper2_run.json"
    txt_bytes = txt_path.read_bytes()
    txt_text = txt_bytes.decode("utf-8")
    run = json.loads(run_path.read_text(encoding="utf-8"))
    lines = txt_text.strip().splitlines()
    parsed = parse_probe_txt(txt_text)
    parsed_lower = {k.lower(): [v] for k, v in parsed.items()}
    union_rings = parsed_lower["union"]
    c_rings = parsed_lower["c"]
    buffer_rings = parsed_lower["buffer"]
    union_area = polygon_area_um2(union_rings[0])
    c_area = polygon_area_um2(c_rings[0])
    buffer_area = polygon_area_um2(buffer_rings[0])
    total_area = union_area + c_area
    geometries = run["geometries"]
    reread = run["clipper2_reread"]
    results = run["results"]
    shapely_ref: dict[str, float] | None = None
    if len(sys.argv) > 2:
        shapely_run = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        shapely_ref = {
            "union_area_um2": float(
                shapely_run["geometries"]["union"]["shapely_area_um2"]
            ),
            "intersection_area_um2": float(
                shapely_run["geometries"]["intersection"]["shapely_area_um2"]
            ),
            "difference_area_um2": float(
                shapely_run["geometries"]["difference"]["shapely_area_um2"]
            ),
            "symdiff_area_um2": float(
                shapely_run["geometries"]["symdiff"]["shapely_area_um2"]
            ),
            "c_area_um2": float(
                shapely_run["geometries"]["c"]["shapely_area_um2"]
            ),
            "buffer_area_um2": float(
                shapely_run["geometries"]["buffer"]["shapely_area_um2"]
            ),
            "total_area_um2": float(
                shapely_run["results"]["total_area_um2"]
            ),
        }
    checks = {
        "txt_has_three_lines": len(lines) == 3,
        "txt_labels_are_union_c_buffer": (
            [line.partition(": ")[0] for line in lines]
            == ["UNION", "C", "BUFFER"]
        ),
        "txt_sha256_matches_run_record": (
            hashlib.sha256(txt_bytes).hexdigest() == run["txt_sha256"]
        ),
        "txt_bytes_match_run_record": len(txt_bytes) == run["txt_bytes"],
        "geometry_sha_matches_run_record": (
            geometry_sha(parsed_lower) == run["geometry_sha256"]
        ),
        "union_raw_ring_has_six_vertices": len(union_rings[0]) == 6,
        "union_vertices_exact_after_normalisation": (
            frozenset(normalize_ring(union_rings[0])) == EXPECTED_UNION_VERTICES
        ),
        "union_area_exact": union_area == EXPECTED_AREA_UNION_UM2,
        "union_bbox_exact": bbox_um(union_rings) == EXPECTED_BBOX_UNION_UM,
        "c_vertices_exact": (
            frozenset(normalize_ring(c_rings[0])) == EXPECTED_C_VERTICES
        ),
        "c_area_exact": c_area == EXPECTED_AREA_C_UM2,
        "c_bbox_exact": bbox_um(c_rings) == EXPECTED_BBOX_C_UM,
        "buffer_vertices_exact": (
            frozenset(normalize_ring(buffer_rings[0])) == EXPECTED_BUFFER_VERTICES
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
        "clipper2_union_area_agrees": (
            rel_err(float(geometries["union"]["clipper2_area_um2"]), union_area)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "clipper2_intersection_area_is_1000": (
            rel_err(
                float(geometries["intersection"]["clipper2_area_um2"]),
                EXPECTED_AREA_INTERSECTION_UM2,
            )
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "clipper2_intersection_bounds_exact": (
            tuple(geometries["intersection"]["clipper2_bounds_um"])
            == EXPECTED_BBOX_INTERSECTION_UM
        ),
        "clipper2_difference_area_is_2000": (
            rel_err(
                float(geometries["difference"]["clipper2_area_um2"]),
                EXPECTED_AREA_DIFFERENCE_UM2,
            )
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "clipper2_difference_bounds_exact": (
            tuple(geometries["difference"]["clipper2_bounds_um"])
            == EXPECTED_BBOX_DIFFERENCE_UM
        ),
        "clipper2_xor_area_is_4000": (
            rel_err(
                float(geometries["xor"]["clipper2_area_um2"]),
                EXPECTED_AREA_XOR_UM2,
            )
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "clipper2_xor_is_two_paths": int(geometries["xor"]["path_count"]) == 2,
        "clipper2_xor_pieces_are_2000_each": (
            sorted(float(v) for v in geometries["xor"]["piece_areas_um2"])
            == [EXPECTED_AREA_XOR_PIECE_UM2] * 2
        ),
        "clipper2_c_area_agrees": (
            rel_err(float(geometries["c"]["clipper2_area_um2"]), c_area)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "clipper2_buffer_area_agrees": (
            rel_err(float(geometries["buffer"]["clipper2_area_um2"]), buffer_area)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "clipper2_reread_union_area_agrees": (
            rel_err(float(reread["union"]["area_um2"]), union_area)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "clipper2_reread_union_bounds_exact": (
            tuple(reread["union"]["bounds_um"]) == EXPECTED_BBOX_UNION_UM
        ),
        "clipper2_reread_union_vertices_exact": (
            frozenset(tuple(p) for p in reread["union"]["vertices_um"])
            == EXPECTED_UNION_VERTICES
        ),
        "clipper2_reread_c_area_agrees": (
            rel_err(float(reread["c"]["area_um2"]), c_area)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "clipper2_reread_buffer_area_agrees": (
            rel_err(float(reread["buffer"]["area_um2"]), buffer_area)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "clipper2_reread_buffer_vertices_exact": (
            frozenset(tuple(p) for p in reread["buffer"]["vertices_um"])
            == EXPECTED_BUFFER_VERTICES
        ),
        "point_in_polygon_inside_is_inside": (
            results["point_in_polygon_inside"] == "IS_INSIDE"
        ),
        "point_in_polygon_outside_is_outside": (
            results["point_in_polygon_outside"] == "IS_OUTSIDE"
        ),
        "run_record_all_gates_pass": run["all_gates_pass"] is True,
        "run_record_gate_count_is_34": len(run["gate_results"]) == 34,
        "run_record_all_gate_results_true": all(run["gate_results"].values()),
        "run_record_pyclipper2_version_is_0.0.8": (
            run["pyclipper2_version"] == "0.0.8"
        ),
        "run_record_clipper2_engine_is_1.5.4": run["clipper2_version"] == "1.5.4",
        "run_record_sdist_sha256_matches_pin": (
            run["sdist_sha256"]
            == "bd0100e5179bc3c6d3c538c073d456468f611f75ba5228f3fd8bfb1d0aa98553"
        ),
        "run_record_git_pin_matches_tag": (
            run["git_pin"] == "1bdedbec9051301ec97484d37965946421775530"
        ),
    }
    if shapely_ref is not None:
        checks.update(
            {
                "shapely_reference_union_agrees": (
                    rel_err(shapely_ref["union_area_um2"], union_area)
                    <= GATE_MAX_REL_AREA_ERROR
                ),
                "shapely_reference_intersection_agrees": (
                    rel_err(shapely_ref["intersection_area_um2"], EXPECTED_AREA_INTERSECTION_UM2)
                    <= GATE_MAX_REL_AREA_ERROR
                ),
                "shapely_reference_difference_agrees": (
                    rel_err(shapely_ref["difference_area_um2"], EXPECTED_AREA_DIFFERENCE_UM2)
                    <= GATE_MAX_REL_AREA_ERROR
                ),
                "shapely_reference_symdiff_agrees_with_xor": (
                    rel_err(shapely_ref["symdiff_area_um2"], EXPECTED_AREA_XOR_UM2)
                    <= GATE_MAX_REL_AREA_ERROR
                ),
                "shapely_reference_c_agrees": (
                    rel_err(shapely_ref["c_area_um2"], c_area)
                    <= GATE_MAX_REL_AREA_ERROR
                ),
                "shapely_reference_buffer_agrees": (
                    rel_err(shapely_ref["buffer_area_um2"], buffer_area)
                    <= GATE_MAX_REL_AREA_ERROR
                ),
                "shapely_reference_total_agrees": (
                    rel_err(shapely_ref["total_area_um2"], total_area)
                    <= GATE_MAX_REL_AREA_ERROR
                ),
            }
        )
    comparison = {
        "schema": "textlayout.clipper2-reference-comparison.v1",
        "txt_file": "Clipper2Probe.txt",
        "txt_sha256": hashlib.sha256(txt_bytes).hexdigest(),
        "txt_bytes": len(txt_bytes),
        "geometry_sha256": geometry_sha(parsed_lower),
        "independent": {
            "union_area_um2": union_area,
            "c_area_um2": c_area,
            "buffer_area_um2": buffer_area,
            "total_area_um2": total_area,
            "union_vertices_um": sorted(
                [list(p) for p in set(normalize_ring(union_rings[0]))]
            ),
            "union_bounds_um": list(bbox_um(union_rings)),
            "c_bounds_um": list(bbox_um(c_rings)),
            "buffer_bounds_um": list(bbox_um(buffer_rings)),
        },
        "clipper2_report": {
            "union_area_um2": float(geometries["union"]["clipper2_area_um2"]),
            "intersection_area_um2": float(
                geometries["intersection"]["clipper2_area_um2"]
            ),
            "difference_area_um2": float(
                geometries["difference"]["clipper2_area_um2"]
            ),
            "xor_area_um2": float(geometries["xor"]["clipper2_area_um2"]),
            "xor_path_count": int(geometries["xor"]["path_count"]),
            "xor_piece_areas_um2": [
                float(v) for v in geometries["xor"]["piece_areas_um2"]
            ],
            "c_area_um2": float(geometries["c"]["clipper2_area_um2"]),
            "buffer_area_um2": float(geometries["buffer"]["clipper2_area_um2"]),
        },
        "clipper2_reread": dict(reread),
        "shapely_reference": shapely_ref,
        "shapely_reference_source": (
            "docs/progress/evidence/2026-12-03-133537/shapely_run.json "
            "(#036 Shapely 2.2.0, same smoke geometry); "
            "symmetric_difference there is the xor here"
            if shapely_ref is not None
            else None
        ),
        "predeclared": {
            "union_area_um2": EXPECTED_AREA_UNION_UM2,
            "intersection_area_um2": EXPECTED_AREA_INTERSECTION_UM2,
            "difference_area_um2": EXPECTED_AREA_DIFFERENCE_UM2,
            "xor_area_um2": EXPECTED_AREA_XOR_UM2,
            "c_area_um2": EXPECTED_AREA_C_UM2,
            "buffer_area_um2": EXPECTED_AREA_BUFFER_UM2,
            "total_area_um2": EXPECTED_TOTAL_AREA_UM2,
        },
        "tolerance": {
            "max_rel_area_error": GATE_MAX_REL_AREA_ERROR,
            "note": "integer grid: every area is exact (rel error 0.0); "
            "the 1e-12 gate rejects a wrong geometry, case, or install",
        },
        "checks": checks,
        "all_checks_pass": all(checks.values()),
        "check_count": len(checks),
    }
    out_path = evidence / "clipper2-reference-comparison.json"
    out_path.write_text(json.dumps(comparison, indent=2) + "\n", encoding="utf-8")
    print(f"checks: {sum(checks.values())}/{len(checks)} pass")
    for name, ok in checks.items():
        if not ok:
            print(f"FAIL: {name}")
    print(f"all_checks_pass={comparison['all_checks_pass']}")
    print(f"union={union_area} intersection={EXPECTED_AREA_INTERSECTION_UM2} "
          f"difference={EXPECTED_AREA_DIFFERENCE_UM2} xor={EXPECTED_AREA_XOR_UM2} "
          f"c={c_area} buffer={buffer_area} total={total_area}")
    return 0 if comparison["all_checks_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
