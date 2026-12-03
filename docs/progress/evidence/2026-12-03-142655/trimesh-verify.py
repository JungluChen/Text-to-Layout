"""Independent Trimesh #038 verification (stdlib only).

No repository code is imported or executed: this script re-reads the
retained ``TrimeshProbe.stl`` and ``trimesh_run.json`` with its own
stdlib-only binary-STL parser and compares the per-mesh volumes,
surface areas, watertightness, winding, Euler numbers, vertex/face
counts, bounds, and centres of mass against the predeclared
smoke-case truth and against Trimesh's own reported volume/area and
its own load re-read of the written file in the run record. It writes
``trimesh-reference-comparison.json`` next to the inputs. Run with
system python3:

  python3 trimesh-verify.py <evidence-dir>

Smoke case (predeclared): the box is the 2 x 3 x 4 um rectangular box
centred on the origin (bounds (-1, -1.5, -2)-(1, 1.5, 2)); the cube
is the 1 x 1 x 1 um unit cube centred on the origin (bounds
(-0.5, -0.5, -0.5)-(0.5, 0.5, 0.5)). Analytic truth: box volume
2*3*4 = 24.0 um^3, box area 2*(6+8+12) = 52.0 um^2; cube volume
1.0 um^3, cube area 6.0 um^2; total volume 25.0 um^3. Both meshes
have 8 vertices, 12 triangular faces, Euler number 2, are watertight
with consistent winding, and have centre of mass at the origin. The
box is exported as binary STL: 84-byte header + 12 triangles of 50
bytes = 684 bytes. The independent reader parses the binary STL with
``struct`` and recomputes volume by the divergence theorem and area
from triangle cross products, never trusting the stored normals.
"""

from __future__ import annotations

import hashlib
import json
import struct
import sys
from pathlib import Path

EXPECTED_VOLUME_BOX_UM3 = 24.0
EXPECTED_AREA_BOX_UM2 = 52.0
EXPECTED_VOLUME_CUBE_UM3 = 1.0
EXPECTED_AREA_CUBE_UM2 = 6.0
EXPECTED_TOTAL_VOLUME_UM3 = 25.0
EXPECTED_BOUNDS_BOX_UM = [-1.0, -1.5, -2.0, 1.0, 1.5, 2.0]
EXPECTED_BOUNDS_CUBE_UM = [-0.5, -0.5, -0.5, 0.5, 0.5, 0.5]
EXPECTED_VERTEX_COUNT = 8
EXPECTED_FACE_COUNT = 12
EXPECTED_EULER_NUMBER = 2
EXPECTED_STL_TRIANGLE_COUNT = 12
EXPECTED_STL_BYTES = 684
EXPECTED_CENTER_MASS_UM = [0.0, 0.0, 0.0]
EXPECTED_BOX_VERTICES = {
    (-1.0, -1.5, -2.0),
    (-1.0, -1.5, 2.0),
    (-1.0, 1.5, -2.0),
    (-1.0, 1.5, 2.0),
    (1.0, -1.5, -2.0),
    (1.0, -1.5, 2.0),
    (1.0, 1.5, -2.0),
    (1.0, 1.5, 2.0),
}
EXPECTED_CUBE_VERTICES = {
    (-0.5, -0.5, -0.5),
    (-0.5, -0.5, 0.5),
    (-0.5, 0.5, -0.5),
    (-0.5, 0.5, 0.5),
    (0.5, -0.5, -0.5),
    (0.5, -0.5, 0.5),
    (0.5, 0.5, -0.5),
    (0.5, 0.5, 0.5),
}
TRIMESH_VERSION = "4.12.2"
TRIMESH_WHEEL_SHA256 = (
    "b5b5afa63c5272345f2858f7676bc8c217dc8a89f4fadf6193fe10a81b5ff2aa"
)
TRIMESH_SDIST_SHA256 = (
    "c8ca31571ac00b112e4e160e66a2d4c3491df321f056bd33806be0485d1af9d9"
)
TRIMESH_PIN = "c2f5a3b5b3260c670641cb2bf3804b117f3ffa97"
TRIMESH_UPSTREAM_VERSION = "5.2.2"
TRIMESH_UPSTREAM_PIN = "28802bd988de46663ed599de475f72f3315f5d7c"
GATE_MAX_REL_ERROR = 1e-9


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def parse_stl_binary(data: bytes):
    if len(data) < 84:
        raise ValueError(f"STL file too short: {len(data)} bytes")
    (count,) = struct.unpack_from("<I", data, 80)
    if len(data) != 84 + 50 * count:
        raise ValueError(
            f"STL byte length {len(data)} != binary layout for {count} triangles"
        )
    triangles = []
    offset = 84
    for _ in range(count):
        values = struct.unpack_from("<12fH", data, offset)
        offset += 50
        triangles.append(
            (
                (float(values[3]), float(values[4]), float(values[5])),
                (float(values[6]), float(values[7]), float(values[8])),
                (float(values[9]), float(values[10]), float(values[11])),
            )
        )
    return triangles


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


def stl_volume(triangles) -> float:
    total = 0.0
    for a, b, c in triangles:
        total += _dot(a, _cross(b, c)) / 6.0
    return abs(total)


def stl_area(triangles) -> float:
    total = 0.0
    for a, b, c in triangles:
        cross = _cross(_sub(b, a), _sub(c, a))
        total += 0.5 * (cross[0] ** 2 + cross[1] ** 2 + cross[2] ** 2) ** 0.5
    return total


def stl_bounds(triangles):
    xs = [v[0] for tri in triangles for v in tri]
    ys = [v[1] for tri in triangles for v in tri]
    zs = [v[2] for tri in triangles for v in tri]
    return [min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)]


def geometry_sha(triangles) -> str:
    parts = []
    for tri in sorted(triangles):
        parts.append(";".join(f"{x!r},{y!r},{z!r}" for (x, y, z) in sorted(tri)))
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def main() -> int:
    evidence = Path(sys.argv[1])
    stl_path = evidence / "TrimeshProbe.stl"
    run_path = evidence / "trimesh_run.json"
    stl_bytes = stl_path.read_bytes()
    run = json.loads(run_path.read_text(encoding="utf-8"))
    triangles = parse_stl_binary(stl_bytes)
    volume = stl_volume(triangles)
    area = stl_area(triangles)
    bounds = stl_bounds(triangles)
    vertices = {v for tri in triangles for v in tri}
    stl_sha = hashlib.sha256(stl_bytes).hexdigest()
    geo_sha = geometry_sha(triangles)
    box = run["geometries"]["box"]
    cube = run["geometries"]["cube"]
    reread = run["trimesh_reread"]
    results = run["results"]
    gate_results = run["gate_results"]
    record_triangles = [
        (
            (float(tri[0][0]), float(tri[0][1]), float(tri[0][2])),
            (float(tri[1][0]), float(tri[1][1]), float(tri[1][2])),
            (float(tri[2][0]), float(tri[2][1]), float(tri[2][2])),
        )
        for tri in run["stl_triangles_um"]
    ]

    def close(value, exact):
        return rel_err(value, exact) <= GATE_MAX_REL_ERROR

    checks = {
        "stl_bytes_are_684": len(stl_bytes) == EXPECTED_STL_BYTES,
        "stl_triangle_count_is_12": len(triangles) == EXPECTED_STL_TRIANGLE_COUNT,
        "stl_sha256_matches_run_record": stl_sha == run["stl_sha256"],
        "stl_bytes_match_run_record": len(stl_bytes) == run["stl_bytes"],
        "geometry_sha_matches_run_record": geo_sha == run["geometry_sha256"],
        "record_triangles_match_parsed": sorted(
            [sorted(tri) for tri in record_triangles]
        )
        == sorted([sorted(tri) for tri in triangles]),
        "stl_vertices_exact": vertices == EXPECTED_BOX_VERTICES,
        "stl_volume_exact": close(volume, EXPECTED_VOLUME_BOX_UM3),
        "stl_area_exact": close(area, EXPECTED_AREA_BOX_UM2),
        "stl_bounds_exact": bounds == EXPECTED_BOUNDS_BOX_UM,
        "total_volume_exact": close(
            float(results["total_volume_um3"]), EXPECTED_TOTAL_VOLUME_UM3
        ),
        "run_record_box_volume_is_24": close(
            float(box["trimesh_volume_um3"]), EXPECTED_VOLUME_BOX_UM3
        ),
        "run_record_box_area_is_52": close(
            float(box["trimesh_area_um2"]), EXPECTED_AREA_BOX_UM2
        ),
        "run_record_box_bounds_exact": box["trimesh_bounds_um"]
        == EXPECTED_BOUNDS_BOX_UM,
        "run_record_box_vertices_exact": {
            tuple(p) for p in box["trimesh_vertices_um"]
        }
        == EXPECTED_BOX_VERTICES,
        "run_record_box_watertight": box["is_watertight"] is True,
        "run_record_box_winding_consistent": box["is_winding_consistent"] is True,
        "run_record_box_is_volume": box["is_volume"] is True,
        "run_record_box_euler_is_2": box["euler_number"] == EXPECTED_EULER_NUMBER,
        "run_record_box_vertex_count_is_8": box["vertex_count"]
        == EXPECTED_VERTEX_COUNT,
        "run_record_box_face_count_is_12": box["face_count"]
        == EXPECTED_FACE_COUNT,
        "run_record_box_center_mass_is_origin": box["center_mass_um"]
        == EXPECTED_CENTER_MASS_UM,
        "run_record_cube_volume_is_1": close(
            float(cube["trimesh_volume_um3"]), EXPECTED_VOLUME_CUBE_UM3
        ),
        "run_record_cube_area_is_6": close(
            float(cube["trimesh_area_um2"]), EXPECTED_AREA_CUBE_UM2
        ),
        "run_record_cube_bounds_exact": cube["trimesh_bounds_um"]
        == EXPECTED_BOUNDS_CUBE_UM,
        "run_record_cube_vertices_exact": {
            tuple(p) for p in cube["trimesh_vertices_um"]
        }
        == EXPECTED_CUBE_VERTICES,
        "run_record_cube_watertight": cube["is_watertight"] is True,
        "run_record_cube_winding_consistent": cube["is_winding_consistent"]
        is True,
        "run_record_cube_is_volume": cube["is_volume"] is True,
        "run_record_cube_euler_is_2": cube["euler_number"]
        == EXPECTED_EULER_NUMBER,
        "run_record_cube_vertex_count_is_8": cube["vertex_count"]
        == EXPECTED_VERTEX_COUNT,
        "run_record_cube_face_count_is_12": cube["face_count"]
        == EXPECTED_FACE_COUNT,
        "run_record_cube_center_mass_is_origin": cube["center_mass_um"]
        == EXPECTED_CENTER_MASS_UM,
        "run_record_independent_volume_matches_reread": close(
            float(run["independent"]["stl_volume_um3"]), volume
        ),
        "run_record_independent_area_matches_reread": close(
            float(run["independent"]["stl_area_um2"]), area
        ),
        "run_record_independent_bounds_match_reread": run["independent"][
            "stl_bounds_um"
        ]
        == bounds,
        "trimesh_reread_volume_is_24": close(
            float(reread["volume_um3"]), EXPECTED_VOLUME_BOX_UM3
        ),
        "trimesh_reread_area_is_52": close(
            float(reread["area_um2"]), EXPECTED_AREA_BOX_UM2
        ),
        "trimesh_reread_watertight": reread["is_watertight"] is True,
        "trimesh_reread_triangle_count_is_12": reread["triangle_count"]
        == EXPECTED_STL_TRIANGLE_COUNT,
        "trimesh_reread_bounds_exact": reread["bounds_um"]
        == EXPECTED_BOUNDS_BOX_UM,
        "run_record_all_gates_pass": run["all_gates_pass"] is True,
        "run_record_gate_count_is_31": len(gate_results) == 31,
        "run_record_all_gate_results_true": all(gate_results.values()),
        "run_record_trimesh_version_is_4.12.2": run["trimesh_version"]
        == TRIMESH_VERSION,
        "run_record_wheel_sha256_matches_pin": run["wheel_sha256"]
        == TRIMESH_WHEEL_SHA256,
        "run_record_sdist_sha256_matches_pin": run["sdist_sha256"]
        == TRIMESH_SDIST_SHA256,
        "run_record_git_pin_matches_tag": run["git_pin"] == TRIMESH_PIN,
        "run_record_upstream_version_is_5.2.2": run["trimesh_upstream_version"]
        == TRIMESH_UPSTREAM_VERSION,
        "run_record_upstream_pin_matches_tag": run["trimesh_upstream_pin"]
        == TRIMESH_UPSTREAM_PIN,
    }
    comparison = {
        "schema": "textlayout.trimesh-reference-comparison.v1",
        "stl_file": "TrimeshProbe.stl",
        "stl_sha256": stl_sha,
        "stl_bytes": len(stl_bytes),
        "stl_triangle_count": len(triangles),
        "geometry_sha256": geo_sha,
        "independent": {
            "stl_volume_um3": volume,
            "stl_area_um2": area,
            "stl_bounds_um": bounds,
            "stl_vertices_um": sorted([list(p) for p in vertices]),
            "total_volume_um3": float(results["total_volume_um3"]),
        },
        "trimesh_report": {
            "box_volume_um3": float(box["trimesh_volume_um3"]),
            "box_area_um2": float(box["trimesh_area_um2"]),
            "cube_volume_um3": float(cube["trimesh_volume_um3"]),
            "cube_area_um2": float(cube["trimesh_area_um2"]),
            "total_volume_um3": float(results["total_volume_um3"]),
        },
        "trimesh_reread": {
            "volume_um3": float(reread["volume_um3"]),
            "area_um2": float(reread["area_um2"]),
            "bounds_um": reread["bounds_um"],
            "is_watertight": reread["is_watertight"],
            "triangle_count": reread["triangle_count"],
        },
        "predeclared": {
            "box_volume_um3": EXPECTED_VOLUME_BOX_UM3,
            "box_area_um2": EXPECTED_AREA_BOX_UM2,
            "cube_volume_um3": EXPECTED_VOLUME_CUBE_UM3,
            "cube_area_um2": EXPECTED_AREA_CUBE_UM2,
            "total_volume_um3": EXPECTED_TOTAL_VOLUME_UM3,
            "box_bounds_um": EXPECTED_BOUNDS_BOX_UM,
            "cube_bounds_um": EXPECTED_BOUNDS_CUBE_UM,
        },
        "tolerance": {
            "max_rel_error": GATE_MAX_REL_ERROR,
            "note": (
                "exact binary coordinates and exact analytic values: "
                "every observed error is 0.0; the 1e-9 gate rejects a "
                "wrong geometry, case, or install"
            ),
        },
        "checks": checks,
        "all_checks_pass": all(checks.values()),
        "check_count": len(checks),
    }
    out = evidence / "trimesh-reference-comparison.json"
    out.write_text(json.dumps(comparison, indent=2) + "\n", encoding="utf-8")
    failed = [k for k, v in checks.items() if not v]
    print(f"trimesh-verify: {len(checks) - len(failed)}/{len(checks)} checks pass")
    if failed:
        print("FAILED: " + ", ".join(failed))
        return 1
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
