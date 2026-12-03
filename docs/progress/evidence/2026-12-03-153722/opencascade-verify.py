"""Independent verification of the retained OpenCASCADE probe run.

Stdlib only. Re-reads ``OpenCascadeProbe.brep`` and
``opencascade_run.json`` (plus the repeat run), re-derives the
triangulation volume/area from the recorded triangles with its own
math, and checks every number against the predeclared analytic
truth. Writes ``opencascade-reference-comparison.json``. Run from
this directory: ``python3 opencascade-verify.py``.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUN = HERE / "opencascade_run.json"
REPEAT = HERE / "opencascade_run_repeat.json"
BREP = HERE / "OpenCascadeProbe.brep"
INPUT = HERE / "opencascade_smoke_input.json"

EXPECTED_BOX_VOLUME = 24.0
EXPECTED_BOX_AREA = 52.0
EXPECTED_FUSED_VOLUME = 12.0
EXPECTED_FUSED_AREA = 32.0
EXPECTED_BOX_BOUNDS = (0.0, 0.0, 0.0, 2.0, 3.0, 4.0)
EXPECTED_FUSED_BOUNDS = (0.0, 0.0, 0.0, 3.0, 2.0, 2.0)
MAX_REL_ERROR = 1e-9
MAX_BOUNDS_ABS_ERROR = 1e-6


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def tri_volume(a, b, c):
    return dot(a, cross(b, c)) / 6.0


def tri_area(a, b, c):
    cr = cross(sub(b, a), sub(c, a))
    return 0.5 * math.sqrt(dot(cr, cr))


def main() -> None:
    record = json.loads(RUN.read_text(encoding="utf-8"))
    repeat = json.loads(REPEAT.read_text(encoding="utf-8"))
    brep_bytes = BREP.read_bytes()
    brep_sha = hashlib.sha256(brep_bytes).hexdigest()
    brep_text = brep_bytes.decode("utf-8", errors="replace")
    inputs = json.loads(INPUT.read_text(encoding="utf-8"))

    triangles = []
    for face in record["triangulation"]["faces"]:
        for tri in face["triangles"]:
            triangles.append([tuple(float(v) for v in p) for p in tri])
    recomputed_volume = math.fsum(
        tri_volume(a, b, c) for a, b, c in triangles
    )
    recomputed_area = math.fsum(tri_area(a, b, c) for a, b, c in triangles)
    xs = [v[0] for tri in triangles for v in tri]
    ys = [v[1] for tri in triangles for v in tri]
    zs = [v[2] for tri in triangles for v in tri]
    recomputed_bounds = (
        min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)
    )
    vertex_count = len({v for tri in triangles for v in tri})

    checks: dict[str, bool] = {
        "record_schema_is_opencascade_probe_run_v1": (
            record["schema"] == "textlayout.opencascade-probe-run.v1"
        ),
        "record_pythonocc_version_is_8.0.1.2": (
            record["pythonocc_version"] == "8.0.1.2"
        ),
        "record_occt_version_is_8.0.1": record["occt_version"] == "8.0.1",
        "record_pythonocc_pin_is_40_hex": (
            record["pythonocc_pin"]
            == "6c0a2d8abd516b3142d19cb54bc278f6c264b4b0"
        ),
        "record_occt_pin_is_40_hex": (
            record["occt_pin"]
            == "b8f597c677811d1f9f4d8a97f5ae2825c0353a42"
        ),
        "brep_bytes_are_8433": len(brep_bytes) == 8433,
        "brep_sha256_matches_run_record": (
            brep_sha == record["brep_sha256"]
        ),
        "brep_bytes_match_run_record": (
            len(brep_bytes) == record["brep_bytes"]
        ),
        "brep_header_is_cascade_topology_v3": (
            brep_text.startswith("DBRep_DrawableShape")
            and "CASCADE Topology V3, (c) Open Cascade" in brep_text
        ),
        "face_count_is_14": record["fused"]["face_count"] == 14,
        "triangle_count_is_28": (
            record["triangulation"]["triangle_count"] == 28
        ),
        "triangle_list_has_28": len(triangles) == 28,
        "vertex_count_is_16": vertex_count == 16,
        "record_vertex_count_matches_recomputed": (
            record["triangulation"]["vertex_count"] == vertex_count
        ),
        "triangulation_volume_exact": recomputed_volume == 12.0,
        "triangulation_area_exact": recomputed_area == 32.0,
        "triangulation_bounds_exact": (
            recomputed_bounds == EXPECTED_FUSED_BOUNDS
        ),
        "record_triangulation_volume_matches_recomputed": (
            record["triangulation"]["volume_um3"] == recomputed_volume
        ),
        "record_triangulation_area_matches_recomputed": (
            record["triangulation"]["area_um2"] == recomputed_area
        ),
        "record_triangulation_bounds_match_recomputed": (
            tuple(record["triangulation"]["bounds_um"])
            == recomputed_bounds
        ),
        "run_record_box_volume_is_24": (
            rel_err(record["box"]["volume_um3"], EXPECTED_BOX_VOLUME)
            <= MAX_REL_ERROR
        ),
        "run_record_box_area_is_52": (
            rel_err(record["box"]["area_um2"], EXPECTED_BOX_AREA)
            <= MAX_REL_ERROR
        ),
        "run_record_box_bounds_within_1e-6": (
            max(
                abs(v - e)
                for v, e in zip(
                    record["box"]["bounds_um"], EXPECTED_BOX_BOUNDS
                )
            )
            <= MAX_BOUNDS_ABS_ERROR
        ),
        "run_record_fused_volume_is_12": (
            rel_err(record["fused"]["volume_um3"], EXPECTED_FUSED_VOLUME)
            <= MAX_REL_ERROR
        ),
        "run_record_fused_area_is_32": (
            rel_err(record["fused"]["area_um2"], EXPECTED_FUSED_AREA)
            <= MAX_REL_ERROR
        ),
        "run_record_fused_bounds_within_1e-6": (
            max(
                abs(v - e)
                for v, e in zip(
                    record["fused"]["bounds_um"], EXPECTED_FUSED_BOUNDS
                )
            )
            <= MAX_BOUNDS_ABS_ERROR
        ),
        "run_record_round_trip_volume_is_12": (
            rel_err(
                record["round_trip"]["volume_um3"], EXPECTED_FUSED_VOLUME
            )
            <= MAX_REL_ERROR
        ),
        "run_record_round_trip_area_is_32": (
            rel_err(
                record["round_trip"]["area_um2"], EXPECTED_FUSED_AREA
            )
            <= MAX_REL_ERROR
        ),
        "run_record_all_gates_pass": record["all_gates_pass"] is True,
        "run_record_gate_count_is_18": len(record["gate_results"]) == 18,
        "run_record_all_gate_results_true": all(
            record["gate_results"].values()
        ),
        "input_pythonocc_version_is_8.0.1.2": (
            inputs["pythonocc_version"] == "8.0.1.2"
        ),
        "input_occt_version_is_8.0.1": inputs["occt_version"] == "8.0.1",
        "input_box_is_2x3x4_at_origin": (
            inputs["box_a_origin_um"] == [0.0, 0.0, 0.0]
            and inputs["box_a_extents_um"] == [2.0, 3.0, 4.0]
        ),
        "input_fuse_boxes_are_2x2x2": (
            inputs["box_b_extents_um"] == [2.0, 2.0, 2.0]
            and inputs["box_c_origin_um"] == [1.0, 0.0, 0.0]
            and inputs["box_c_extents_um"] == [2.0, 2.0, 2.0]
        ),
        "repeat_run_all_gates_pass": repeat["all_gates_pass"] is True,
        "repeat_run_brep_sha_matches": (
            repeat["brep_sha256"] == brep_sha
        ),
        "repeat_run_brep_bytes_match": repeat["brep_bytes"] == 8433,
        "repeat_run_fused_volume_matches": (
            repeat["fused"]["volume_um3"]
            == record["fused"]["volume_um3"]
        ),
        "repeat_run_fused_area_matches": (
            repeat["fused"]["area_um2"] == record["fused"]["area_um2"]
        ),
    }
    comparison = {
        "schema": "textlayout.opencascade-reference-comparison.v1",
        "brep_file": "OpenCascadeProbe.brep",
        "brep_sha256": brep_sha,
        "brep_bytes": len(brep_bytes),
        "independent": {
            "triangulation_volume_um3": recomputed_volume,
            "triangulation_area_um2": recomputed_area,
            "triangulation_bounds_um": list(recomputed_bounds),
            "triangle_count": len(triangles),
            "vertex_count": vertex_count,
            "face_count": len(record["triangulation"]["faces"]),
        },
        "occt_report": {
            "box_volume_um3": record["box"]["volume_um3"],
            "box_area_um2": record["box"]["area_um2"],
            "box_bounds_um": record["box"]["bounds_um"],
            "fused_volume_um3": record["fused"]["volume_um3"],
            "fused_area_um2": record["fused"]["area_um2"],
            "fused_bounds_um": record["fused"]["bounds_um"],
            "round_trip_volume_um3": record["round_trip"]["volume_um3"],
            "round_trip_area_um2": record["round_trip"]["area_um2"],
            "face_count": record["fused"]["face_count"],
        },
        "predeclared": {
            "box_volume_um3": EXPECTED_BOX_VOLUME,
            "box_area_um2": EXPECTED_BOX_AREA,
            "box_bounds_um": list(EXPECTED_BOX_BOUNDS),
            "fused_volume_um3": EXPECTED_FUSED_VOLUME,
            "fused_area_um2": EXPECTED_FUSED_AREA,
            "fused_bounds_um": list(EXPECTED_FUSED_BOUNDS),
            "face_count": 14,
            "triangle_count": 28,
            "vertex_count": 16,
            "brep_bytes": 8433,
        },
        "tolerance": {
            "max_rel_error": MAX_REL_ERROR,
            "max_bounds_abs_error_um": MAX_BOUNDS_ABS_ERROR,
            "note": (
                "all faces are planar, so the triangulation is exact "
                "(observed errors 0.0) and the GProp sums are exact "
                "up to ~4.4e-16 relative; the 1e-9 gates reject a "
                "wrong geometry, case, or install. OCCT bounding "
                "boxes carry the kernel tolerance enlargement "
                "(about 1e-7 um), so bounds are gated at 1e-6 um "
                "absolute, not exact."
            ),
        },
        "checks": checks,
        "all_checks_pass": all(checks.values()),
        "check_count": len(checks),
    }
    out = HERE / "opencascade-reference-comparison.json"
    out.write_text(json.dumps(comparison, indent=1) + "\n", encoding="utf-8")
    print(f"{sum(checks.values())}/{len(checks)} checks pass")
    for name, passed in checks.items():
        if not passed:
            print(f"FAIL: {name}")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
