#!/usr/bin/env python3
"""Independent Mayavi #093 verification (stdlib only).

No repository code is imported or executed: this script re-reads the
retained ``MayaviProbe.vtk`` and ``MayaviProbe.png`` and
``mayavi_run.json`` with its own stdlib-only parsers (a VTK legacy
``POLYDATA`` parser and a PNG IHDR parser) and compares the
recomputed volume, surface area, and bounds against the predeclared
smoke-case truth and against the Mayavi pipeline's own reported
numbers and TVTK's own re-read of the written file in the run
record. It also checks the negative-control record (the TVTK re-read
rejecting truncated and garbage files) and the repeat run record. It
writes ``mayavi-reference-comparison.json`` next to the inputs. Run
with system python3:

  python3 mayavi-verify.py <evidence-dir>

Smoke case (predeclared): the triangulated 60 x 50 x 10 um box
(0, 0, 0)-(60, 50, 10) has volume 30000.0 um^3, surface area
8200.0 um^2, bounds (0, 0, 0, 60, 50, 10), 8 points, 12 triangles.
The ASCII writer emits exact coordinates (VTK integers), so the
independent re-read is exact. The negative controls are checked for
presence, return code 0 (rejection), and the "no cells" / "no
points" messages: the VTK reader never raises on a bad file (a
truncated file re-reads as 8 points / 0 cells, a garbage file as
0 / 0), so the adapter's TVTK re-read rejects any count other than
8 / 12 with ValueError.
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


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def parse_vtk_polydata(text: str) -> tuple[
    list[tuple[float, float, float]], list[tuple[int, int, int]]
]:
    """Minimal independent VTK legacy ASCII POLYDATA reader.

    Section-driven: header lines, then POINTS (counted floats), then
    POLYGONS in the VTK 5.1 OFFSETS/CONNECTIVITY form or the classic
    counted form. Everything after POLYGONS (POINT_DATA, ...) is
    ignored. Anything else is a hard failure.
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
    polys_a = int(take())
    polys_b = int(take())
    triangles: list[tuple[int, int, int]] = []
    if tokens[pos] == "OFFSETS":
        pos += 1
        assert take() in ("vtktypeint64", "int", "int64")
        offsets = [int(take()) for _ in range(polys_a)]
        assert offsets[0] == 0 and offsets[-1] == polys_b
        assert all(b > a for a, b in zip(offsets, offsets[1:]))
        assert take() == "CONNECTIVITY"
        assert take() in ("vtktypeint64", "int", "int64")
        conn = [int(take()) for _ in range(polys_b)]
        for start, end in zip(offsets, offsets[1:]):
            cell = conn[start:end]
            assert len(cell) == 3, f"non-triangle cell: {cell}"
            triangles.append((cell[0], cell[1], cell[2]))
    else:
        used = 0
        for _ in range(polys_a):
            count = int(take())
            assert count == 3, f"non-triangle cell: {count}-gon"
            triangles.append((int(take()), int(take()), int(take())))
            used += 1 + count
        assert used == polys_b
    return points, triangles


def parse_png_ihdr(data: bytes) -> tuple[int, int, int, int]:
    """Minimal independent PNG header reader (magic + IHDR)."""

    assert len(data) >= 33, f"PNG too short: {len(data)}"
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "PNG magic missing"
    chunk_length = struct.unpack(">I", data[8:12])[0]
    assert data[12:16] == b"IHDR", data[12:16]
    assert chunk_length == 13, chunk_length
    width, height = struct.unpack(">II", data[16:24])
    return width, height, data[24], data[25]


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


def mesh_sha(points, triangles) -> str:
    parts = [f"{x:g},{y:g},{z:g}" for (x, y, z) in sorted(points)]
    parts.extend(
        ",".join(str(v) for v in sorted(tri)) for tri in sorted(triangles)
    )
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def main() -> int:
    evidence_dir = Path(sys.argv[1])
    vtk_path = evidence_dir / "MayaviProbe.vtk"
    png_path = evidence_dir / "MayaviProbe.png"
    run_path = evidence_dir / "mayavi_run.json"
    repeat_path = evidence_dir / "repeat-mayavi_run.json"
    controls_path = evidence_dir / "mayavi-negative-controls.json"
    run = json.loads(run_path.read_text(encoding="utf-8"))
    repeat = json.loads(repeat_path.read_text(encoding="utf-8"))
    controls = json.loads(controls_path.read_text(encoding="utf-8"))
    vtk_points, vtk_triangles = parse_vtk_polydata(
        vtk_path.read_text(encoding="utf-8")
    )
    png_bytes = png_path.read_bytes()
    png_width, png_height, png_bit_depth, png_color_type = parse_png_ihdr(png_bytes)
    vtk_vol = volume(vtk_points, vtk_triangles)
    vtk_area = area(vtk_points, vtk_triangles)
    vtk_bnd = bounds(vtk_points)
    vtk_sha = mesh_sha(vtk_points, vtk_triangles)
    mayavi = run["mayavi"]
    tvtk = run["tvtk"]
    trunc = controls["truncated_vtk_control"]
    garbage = controls["garbage_vtk_control"]
    checks: dict[str, bool] = {
        "vtk_sha256_matches_run_record": (
            hashlib.sha256(vtk_path.read_bytes()).hexdigest() == run["vtk_sha256"]
        ),
        "vtk_bytes_match_run_record": vtk_path.stat().st_size == run["vtk_bytes"],
        "vtk_mesh_n_points_is_8": len(vtk_points) == BOX_N_POINTS,
        "vtk_mesh_n_cells_is_12": len(vtk_triangles) == BOX_N_CELLS,
        "vtk_mesh_sha_matches_run_record": vtk_sha == run["mesh_sha256"],
        "vtk_reread_volume_within_1e-9": rel_err(vtk_vol, BOX_VOLUME_UM3) <= 1e-9,
        "vtk_reread_area_within_1e-9": rel_err(vtk_area, BOX_AREA_UM2) <= 1e-9,
        "vtk_reread_bounds_exact": vtk_bnd == BOX_BOUNDS_UM,
        "vtk_reread_matches_mayavi_volume_within_1e-9": (
            rel_err(vtk_vol, float(mayavi["volume_um3"])) <= 1e-9
        ),
        "vtk_reread_matches_mayavi_area_within_1e-9": (
            rel_err(vtk_area, float(mayavi["area_um2"])) <= 1e-9
        ),
        "vtk_reread_matches_tvtk_volume_within_1e-9": (
            rel_err(vtk_vol, float(tvtk["volume_um3"])) <= 1e-9
        ),
        "vtk_reread_matches_tvtk_area_within_1e-9": (
            rel_err(vtk_area, float(tvtk["area_um2"])) <= 1e-9
        ),
        "mayavi_volume_within_1e-9": (
            rel_err(float(mayavi["volume_um3"]), BOX_VOLUME_UM3) <= 1e-9
        ),
        "mayavi_area_within_1e-9": (
            rel_err(float(mayavi["area_um2"]), BOX_AREA_UM2) <= 1e-9
        ),
        "tvtk_volume_within_1e-9": (
            rel_err(float(tvtk["volume_um3"]), BOX_VOLUME_UM3) <= 1e-9
        ),
        "tvtk_area_within_1e-9": (
            rel_err(float(tvtk["area_um2"]), BOX_AREA_UM2) <= 1e-9
        ),
        "png_sha256_matches_run_record": (
            hashlib.sha256(png_bytes).hexdigest() == run["png_sha256"]
        ),
        "png_bytes_match_run_record": len(png_bytes) == run["png_bytes"],
        "png_is_640x480": png_width == 640 and png_height == 480,
        "png_header_matches_run_record": (
            png_width == run["png"]["width"]
            and png_height == run["png"]["height"]
        ),
        "run_record_all_gates_pass": bool(run["all_gates_pass"]) is True,
        "run_record_gate_count_is_22": len(run["gate_results"]) == 22,
        "repeat_run_all_gates_pass": bool(repeat["all_gates_pass"]) is True,
        "repeat_vtk_sha_matches_canonical": (
            repeat["vtk_sha256"] == run["vtk_sha256"]
        ),
        "repeat_png_sha_matches_canonical": (
            repeat["png_sha256"] == run["png_sha256"]
        ),
        "repeat_numbers_match_canonical": (
            repeat["results"]["mayavi_volume_um3"]
            == run["results"]["mayavi_volume_um3"]
            and repeat["results"]["tvtk_volume_um3"]
            == run["results"]["tvtk_volume_um3"]
            and repeat["results"]["reread_vtk_volume_um3"]
            == run["results"]["reread_vtk_volume_um3"]
        ),
        "truncated_vtk_control_rejected": (
            int(trunc["return_code"]) == 0 and "no cells" in trunc["stdout"]
        ),
        "garbage_vtk_control_rejected": (
            int(garbage["return_code"]) == 0 and "no points" in garbage["stdout"]
        ),
    }
    comparison = {
        "schema": "textlayout.mayavi-reference-comparison.v1",
        "vtk_file": "MayaviProbe.vtk",
        "vtk_sha256": hashlib.sha256(vtk_path.read_bytes()).hexdigest(),
        "vtk_bytes": vtk_path.stat().st_size,
        "png_file": "MayaviProbe.png",
        "png_sha256": hashlib.sha256(png_bytes).hexdigest(),
        "png_bytes": len(png_bytes),
        "png_width": png_width,
        "png_height": png_height,
        "png_bit_depth": png_bit_depth,
        "png_color_type": png_color_type,
        "independent_reread_vtk": {
            "volume_um3": vtk_vol,
            "area_um2": vtk_area,
            "bounds_um": list(vtk_bnd),
            "n_points": len(vtk_points),
            "n_cells": len(vtk_triangles),
            "mesh_sha256": vtk_sha,
        },
        "analytic_truth": {
            "box_volume_um3": BOX_VOLUME_UM3,
            "box_area_um2": BOX_AREA_UM2,
            "box_bounds_um": list(BOX_BOUNDS_UM),
        },
        "mayavi_reported": {
            "volume_um3": mayavi["volume_um3"],
            "area_um2": mayavi["area_um2"],
            "bounds_um": mayavi["bounds_um"],
            "n_points": mayavi["n_points"],
            "n_cells": mayavi["n_cells"],
        },
        "tvtk_reported": {
            "volume_um3": tvtk["volume_um3"],
            "area_um2": tvtk["area_um2"],
            "bounds_um": tvtk["bounds_um"],
            "n_points": tvtk["n_points"],
            "n_cells": tvtk["n_cells"],
        },
        "errors": {
            "rel_mayavi_volume_error": rel_err(
                float(mayavi["volume_um3"]), BOX_VOLUME_UM3
            ),
            "rel_mayavi_area_error": rel_err(
                float(mayavi["area_um2"]), BOX_AREA_UM2
            ),
            "rel_tvtk_volume_error": rel_err(
                float(tvtk["volume_um3"]), BOX_VOLUME_UM3
            ),
            "rel_tvtk_area_error": rel_err(
                float(tvtk["area_um2"]), BOX_AREA_UM2
            ),
            "rel_reread_vtk_volume_error": rel_err(vtk_vol, BOX_VOLUME_UM3),
            "rel_reread_vtk_area_error": rel_err(vtk_area, BOX_AREA_UM2),
        },
        "truncated_vtk_control": trunc,
        "garbage_vtk_control": garbage,
        "checks": checks,
        "all_checks_pass": all(checks.values()),
    }
    out = evidence_dir / "mayavi-reference-comparison.json"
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
