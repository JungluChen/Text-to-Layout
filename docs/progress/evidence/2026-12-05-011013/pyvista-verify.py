#!/usr/bin/env python3
"""Independent PyVista #091 verification (stdlib only).

No repository code is imported or executed: this script re-reads the
retained ``PyVistaProbe.vtk`` and ``pyvista_run.json`` with its own
stdlib-only VTK legacy parser and compares the recomputed volume,
surface area, and bounds against the predeclared smoke-case truth and
against PyVista's own reported numbers and its own re-read of the
written file in the run record. It also checks the retained
screenshot's PNG dimensions from the IHDR chunk. It writes
``pyvista-reference-comparison.json`` next to the inputs. Run with
system python3:

  python3 pyvista-verify.py <evidence-dir>

Smoke case (predeclared): the triangulated 60 x 50 x 10 um box
(0, 0, 0)-(60, 50, 10) has volume 30000.0 um^3, surface area
8200.0 um^2, bounds (0, 0, 0, 60, 50, 10), 8 points, 12 triangles;
the radius-10 um sphere (theta/phi resolution 60) has analytic volume
4/3*pi*10^3 um^3 and analytic area 4*pi*10^2 um^2, with the
triangulated mesh expected within 1%. The ASCII VTK file carries only
integer coordinates, so the independent re-read is exact. The boolean
negative control is checked only for presence and for a real
discrepancy (union relative error above 5%): VTK 9.7.2's boolean
filter returns wrong volumes for overlapping boxes, so booleans are
excluded from the adapter's scope.
"""

from __future__ import annotations

import hashlib
import json
import math
import struct
import sys
from pathlib import Path

BOX_VOLUME_UM3 = 30000.0
BOX_AREA_UM2 = 8200.0
BOX_BOUNDS_UM = (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
BOX_N_POINTS = 8
BOX_N_CELLS = 12
SPHERE_VOLUME_UM3 = 4.0 / 3.0 * math.pi * 10.0**3
SPHERE_AREA_UM2 = 4.0 * math.pi * 10.0**2
SCREENSHOT_WIDTH = 640
SCREENSHOT_HEIGHT = 480


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def parse_vtk(text: str) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    """Minimal independent VTK legacy ASCII POLYDATA reader.

    Section-driven: header lines, then POINTS (counted floats), then
    POLYGONS in the VTK 5.1 OFFSETS/CONNECTIVITY form or the classic
    counted form. Anything else is a hard failure.
    """

    lines = text.splitlines()
    assert lines[0].startswith("# vtk DataFile Version"), lines[0]
    assert lines[2].strip() == "ASCII", lines[2]
    assert lines[3].strip() == "DATASET POLYDATA", lines[3]
    tokens = "\n".join(lines[4:]).split()
    pos = 0

    def take() -> str:
        nonlocal pos
        token = tokens[pos]
        pos += 1
        return token

    assert take() == "POINTS"
    n_points = int(take())
    assert take() in ("float", "double")
    points = [
        (float(take()), float(take()), float(take())) for _ in range(n_points)
    ]
    assert take() == "POLYGONS"
    poly_a = int(take())
    poly_b = int(take())
    triangles: list[tuple[int, int, int]] = []
    if tokens[pos] == "OFFSETS":
        pos += 1
        assert take() in ("vtktypeint64", "int", "int64")
        offsets = [int(take()) for _ in range(poly_a)]
        assert offsets[0] == 0 and offsets[-1] == poly_b
        assert take() == "CONNECTIVITY"
        assert take() in ("vtktypeint64", "int", "int64")
        conn = [int(take()) for _ in range(poly_b)]
        for start, end in zip(offsets, offsets[1:]):
            cell = conn[start:end]
            assert len(cell) == 3, f"non-triangle cell: {cell}"
            triangles.append((cell[0], cell[1], cell[2]))
    else:
        used = 0
        for _ in range(poly_a):
            count = int(take())
            assert count == 3, f"non-triangle cell: {count}-gon"
            triangles.append((int(take()), int(take()), int(take())))
            used += 1 + count
        assert used == poly_b
    return points, triangles


def volume(points, triangles) -> float:
    terms = []
    for (i, j, k) in triangles:
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = points[i], points[j], points[k]
        terms.append(ax * (by * cz - bz * cy) + ay * (bz * cx - bx * cz) + az * (bx * cy - by * cx))
    return abs(math.fsum(terms)) / 6.0


def area(points, triangles) -> float:
    terms = []
    for (i, j, k) in triangles:
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = points[i], points[j], points[k]
        ux, uy, uz = bx - ax, by - ay, bz - az
        vx, vy, vz = cx - ax, cy - ay, cz - az
        cx_, cy_, cz_ = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        terms.append(0.5 * math.sqrt(cx_ * cx_ + cy_ * cy_ + cz_ * cz_))
    return math.fsum(terms)


def bounds(points) -> tuple[float, float, float, float, float, float]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    zs = [p[2] for p in points]
    return (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))


def png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG file"
    length, chunk = struct.unpack(">I4s", data[8:16])
    assert chunk == b"IHDR" and length == 13, "no IHDR chunk first"
    width, height = struct.unpack(">II", data[16:24])
    return (width, height)


def main() -> int:
    evidence_dir = Path(sys.argv[1])
    vtk_path = evidence_dir / "PyVistaProbe.vtk"
    run_path = evidence_dir / "pyvista_run.json"
    png_path = evidence_dir / "PyVistaProbe.png"
    vtk_text = vtk_path.read_text(encoding="utf-8")
    run = json.loads(run_path.read_text(encoding="utf-8"))
    points, triangles = parse_vtk(vtk_text)
    vol = volume(points, triangles)
    ar = area(points, triangles)
    bnd = bounds(points)
    png_w, png_h = png_size(png_path.read_bytes())
    box = run["geometries"]["box"]
    sphere = run["geometries"]["sphere"]
    reread = run["pyvista_reread"]
    control = run["boolean_negative_control"]
    checks: dict[str, bool] = {
        "vtk_sha256_matches_run_record": (
            hashlib.sha256(vtk_path.read_bytes()).hexdigest() == run["vtk_sha256"]
        ),
        "vtk_bytes_match_run_record": vtk_path.stat().st_size == run["vtk_bytes"],
        "mesh_n_points_is_8": len(points) == BOX_N_POINTS,
        "mesh_n_cells_is_12": len(triangles) == BOX_N_CELLS,
        "reread_volume_within_1e-9": rel_err(vol, BOX_VOLUME_UM3) <= 1e-9,
        "reread_area_within_1e-9": rel_err(ar, BOX_AREA_UM2) <= 1e-9,
        "reread_bounds_exact": bnd == BOX_BOUNDS_UM,
        "reread_matches_pyvista_volume_within_1e-9": (
            rel_err(vol, float(box["pyvista_volume_um3"])) <= 1e-9
        ),
        "reread_matches_pyvista_area_within_1e-9": (
            rel_err(ar, float(box["pyvista_area_um2"])) <= 1e-9
        ),
        "pyvista_box_volume_within_1e-9": (
            rel_err(float(box["pyvista_volume_um3"]), BOX_VOLUME_UM3) <= 1e-9
        ),
        "pyvista_box_area_within_1e-9": (
            rel_err(float(box["pyvista_area_um2"]), BOX_AREA_UM2) <= 1e-9
        ),
        "pyvista_box_bounds_exact": (
            tuple(float(v) for v in box["pyvista_bounds_um"]) == BOX_BOUNDS_UM
        ),
        "sphere_volume_within_1e-2": (
            rel_err(float(sphere["pyvista_volume_um3"]), SPHERE_VOLUME_UM3) <= 1e-2
        ),
        "sphere_area_within_1e-2": (
            rel_err(float(sphere["pyvista_area_um2"]), SPHERE_AREA_UM2) <= 1e-2
        ),
        "pyvista_reread_volume_within_1e-9": (
            rel_err(float(reread["volume_um3"]), BOX_VOLUME_UM3) <= 1e-9
        ),
        "pyvista_reread_area_within_1e-9": (
            rel_err(float(reread["area_um2"]), BOX_AREA_UM2) <= 1e-9
        ),
        "pyvista_reread_matches_stdlib_volume_within_1e-9": (
            rel_err(float(reread["volume_um3"]), vol) <= 1e-9
        ),
        "screenshot_is_640x480": (
            png_w == SCREENSHOT_WIDTH and png_h == SCREENSHOT_HEIGHT
        ),
        "screenshot_sha256_matches_run_record": (
            hashlib.sha256(png_path.read_bytes()).hexdigest()
            == run["screenshot_sha256"]
        ),
        "boolean_control_pair1_recorded_with_real_discrepancy": (
            float(control["pair1"]["union_rel_volume_error"]) > 0.05
        ),
        "boolean_control_pair2_intersection_wrong_bounds_recorded": (
            list(control["pair2"]["operations"]["intersection"]["bounds_um"])
            == [40.0, 60.0, 10.0, 50.0, 5.0, 15.0]
        ),
        "run_record_all_gates_pass": bool(run["all_gates_pass"]) is True,
    }
    comparison = {
        "schema": "textlayout.pyvista-reference-comparison.v1",
        "vtk_file": "PyVistaProbe.vtk",
        "vtk_sha256": hashlib.sha256(vtk_path.read_bytes()).hexdigest(),
        "vtk_bytes": vtk_path.stat().st_size,
        "independent_reread": {
            "volume_um3": vol,
            "area_um2": ar,
            "bounds_um": list(bnd),
            "n_points": len(points),
            "n_cells": len(triangles),
        },
        "analytic_truth": {
            "box_volume_um3": BOX_VOLUME_UM3,
            "box_area_um2": BOX_AREA_UM2,
            "box_bounds_um": list(BOX_BOUNDS_UM),
            "sphere_volume_um3": SPHERE_VOLUME_UM3,
            "sphere_area_um2": SPHERE_AREA_UM2,
        },
        "pyvista_reported": {
            "box_volume_um3": box["pyvista_volume_um3"],
            "box_area_um2": box["pyvista_area_um2"],
            "sphere_volume_um3": sphere["pyvista_volume_um3"],
            "sphere_area_um2": sphere["pyvista_area_um2"],
        },
        "errors": {
            "rel_box_volume_error": rel_err(
                float(box["pyvista_volume_um3"]), BOX_VOLUME_UM3
            ),
            "rel_box_area_error": rel_err(
                float(box["pyvista_area_um2"]), BOX_AREA_UM2
            ),
            "rel_sphere_volume_error": rel_err(
                float(sphere["pyvista_volume_um3"]), SPHERE_VOLUME_UM3
            ),
            "rel_sphere_area_error": rel_err(
                float(sphere["pyvista_area_um2"]), SPHERE_AREA_UM2
            ),
            "rel_reread_volume_error": rel_err(vol, BOX_VOLUME_UM3),
            "rel_reread_area_error": rel_err(ar, BOX_AREA_UM2),
        },
        "screenshot": {
            "file": "PyVistaProbe.png",
            "width": png_w,
            "height": png_h,
            "bytes": png_path.stat().st_size,
            "sha256": hashlib.sha256(png_path.read_bytes()).hexdigest(),
        },
        "boolean_negative_control": control,
        "checks": checks,
        "all_checks_pass": all(checks.values()),
    }
    out = evidence_dir / "pyvista-reference-comparison.json"
    out.write_text(json.dumps(comparison, indent=2) + "\n", encoding="utf-8")
    failed = [k for k, v in checks.items() if not v]
    print(f"{len(checks) - len(failed)}/{len(checks)} independent checks pass")
    if failed:
        print("FAILED:", ", ".join(failed))
        return 1
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
