#!/usr/bin/env python3
"""Independent Meshio #092 verification (stdlib only).

No repository code is imported or executed: this script re-reads the
retained ``MeshioProbe.vtk`` and ``MeshioProbe.msh`` and
``meshio_run.json`` with its own stdlib-only parsers (a VTK legacy
``UNSTRUCTURED_GRID`` parser and a Gmsh 4.1 ``$Nodes`` / ``$Elements``
parser) and compares the recomputed volume, surface area, and bounds
against the predeclared smoke-case truth and against Meshio's own
reported numbers and its own re-reads of the written files in the run
record. It also checks the negative-control record (Meshio refusing
the #091 POLYDATA file and truncated files, all exit code 1). It
writes ``meshio-reference-comparison.json`` next to the inputs. Run
with system python3:

  python3 meshio-verify.py <evidence-dir>

Smoke case (predeclared): the triangulated 60 x 50 x 10 um box
(0, 0, 0)-(60, 50, 10) has volume 30000.0 um^3, surface area
8200.0 um^2, bounds (0, 0, 0, 60, 50, 10), 8 points, 12 triangles.
Both ASCII writers emit exact coordinates (VTK integers, Gmsh
%.16e), so the independent re-reads are exact. The POLYDATA negative
control is checked only for presence, exit code 1, and the "not
POLYDATA" message: Meshio 5.3.5's VTK reader accepts only
UNSTRUCTURED_GRID / STRUCTURED_POINTS / STRUCTURED_GRID /
RECTILINEAR_GRID, so Meshio-to-PyVista VTK interop is out of scope.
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


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def parse_vtk_unstructured(text: str) -> tuple[
    list[tuple[float, float, float]], list[tuple[int, int, int]]
]:
    """Minimal independent VTK legacy ASCII UNSTRUCTURED_GRID reader.

    Section-driven: header lines, then POINTS (counted floats), then
    CELLS in the VTK 5.1 OFFSETS/CONNECTIVITY form or the classic
    counted form, then CELL_TYPES (all 5 = VTK_TRIANGLE). Anything
    else is a hard failure.
    """

    lines = text.splitlines()
    assert lines[0].startswith("# vtk DataFile Version"), lines[0]
    assert lines[2].strip() == "ASCII", lines[2]
    assert lines[3].strip() == "DATASET UNSTRUCTURED_GRID", lines[3]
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
    assert take() == "CELLS"
    cells_a = int(take())
    cells_b = int(take())
    triangles: list[tuple[int, int, int]] = []
    if tokens[pos] == "OFFSETS":
        pos += 1
        assert take() in ("vtktypeint64", "int", "int64")
        offsets = [int(take()) for _ in range(cells_a)]
        assert offsets[0] == 0 and offsets[-1] == cells_b
        assert take() == "CONNECTIVITY"
        assert take() in ("vtktypeint64", "int", "int64")
        conn = [int(take()) for _ in range(cells_b)]
        for start, end in zip(offsets, offsets[1:]):
            cell = conn[start:end]
            assert len(cell) == 3, f"non-triangle cell: {cell}"
            triangles.append((cell[0], cell[1], cell[2]))
    else:
        used = 0
        for _ in range(cells_a):
            count = int(take())
            assert count == 3, f"non-triangle cell: {count}-gon"
            triangles.append((int(take()), int(take()), int(take())))
            used += 1 + count
        assert used == cells_b
    assert take() == "CELL_TYPES"
    n_types = int(take())
    assert n_types == len(triangles)
    for _ in range(n_types):
        assert int(take()) == 5, "non-triangle cell type"
    return points, triangles


def parse_gmsh41(text: str) -> tuple[
    list[tuple[float, float, float]], list[tuple[int, int, int]]
]:
    """Minimal independent Gmsh 4.1 ASCII reader ($Nodes/$Elements).

    Line-driven: ``$MeshFormat`` must read ``4.1 0 8``; ``$Nodes``
    entity blocks carry 1-based tags then coordinates; ``$Elements``
    entity blocks carry type-2 (3-node triangle) elements with
    1-based node tags. Other ``$Section`` blocks are skipped to
    their ``$End`` marker. Anything else is a hard failure.
    """

    lines = [line.strip() for line in text.splitlines()]
    assert lines[0] == "$MeshFormat", lines[0]
    fmt = lines[1].split()
    assert fmt[0] == "4.1" and fmt[1] == "0" and fmt[2] == "8", lines[1]
    assert lines[2] == "$EndMeshFormat", lines[2]
    pos = 3
    points_by_tag: dict[int, tuple[float, float, float]] = {}
    triangles: list[tuple[int, int, int]] = []
    seen_nodes = False
    seen_elements = False
    while pos < len(lines):
        line = lines[pos]
        pos += 1
        if line == "":
            continue
        assert line.startswith("$"), line
        if line == "$Nodes":
            seen_nodes = True
            header = lines[pos].split()
            pos += 1
            num_blocks, total_nodes = int(header[0]), int(header[1])
            read_nodes = 0
            for _ in range(num_blocks):
                block = lines[pos].split()
                pos += 1
                num_in_block = int(block[3])
                tags = [int(lines[pos + i]) for i in range(num_in_block)]
                pos += num_in_block
                for tag in tags:
                    fields = lines[pos].split()
                    pos += 1
                    assert len(fields) == 3, fields
                    assert tag not in points_by_tag, tag
                    points_by_tag[tag] = (
                        float(fields[0]),
                        float(fields[1]),
                        float(fields[2]),
                    )
                    read_nodes += 1
            assert read_nodes == total_nodes
            assert lines[pos] == "$EndNodes", lines[pos]
            pos += 1
        elif line == "$Elements":
            seen_elements = True
            header = lines[pos].split()
            pos += 1
            num_blocks, total_elements = int(header[0]), int(header[1])
            read_elements = 0
            for _ in range(num_blocks):
                block = lines[pos].split()
                pos += 1
                assert int(block[2]) == 2, f"non-triangle element type {block[2]}"
                num_in_block = int(block[3])
                for _ in range(num_in_block):
                    fields = lines[pos].split()
                    pos += 1
                    assert len(fields) == 4, fields
                    nodes = (int(fields[1]), int(fields[2]), int(fields[3]))
                    for tag in nodes:
                        assert tag in points_by_tag, tag
                    triangles.append(nodes)
                    read_elements += 1
            assert read_elements == total_elements
            assert lines[pos] == "$EndElements", lines[pos]
            pos += 1
        else:
            end_marker = "$End" + line[1:]
            while pos < len(lines) and lines[pos] != end_marker:
                pos += 1
            assert pos < len(lines), f"unterminated section {line}"
            pos += 1
    assert seen_nodes and seen_elements
    assert sorted(points_by_tag) == list(range(1, len(points_by_tag) + 1))
    points = [points_by_tag[tag] for tag in sorted(points_by_tag)]
    return points, [(a - 1, b - 1, c - 1) for (a, b, c) in triangles]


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


def main() -> int:
    evidence_dir = Path(sys.argv[1])
    vtk_path = evidence_dir / "MeshioProbe.vtk"
    msh_path = evidence_dir / "MeshioProbe.msh"
    run_path = evidence_dir / "meshio_run.json"
    controls_path = evidence_dir / "meshio-negative-controls.json"
    run = json.loads(run_path.read_text(encoding="utf-8"))
    controls = json.loads(controls_path.read_text(encoding="utf-8"))
    vtk_points, vtk_triangles = parse_vtk_unstructured(
        vtk_path.read_text(encoding="utf-8")
    )
    msh_points, msh_triangles = parse_gmsh41(msh_path.read_text(encoding="utf-8"))
    vtk_vol = volume(vtk_points, vtk_triangles)
    vtk_area = area(vtk_points, vtk_triangles)
    vtk_bnd = bounds(vtk_points)
    msh_vol = volume(msh_points, msh_triangles)
    msh_area = area(msh_points, msh_triangles)
    msh_bnd = bounds(msh_points)
    meshio = run["meshio"]
    poly = controls["polydata_negative_control"]
    checks: dict[str, bool] = {
        "vtk_sha256_matches_run_record": (
            hashlib.sha256(vtk_path.read_bytes()).hexdigest() == run["vtk_sha256"]
        ),
        "vtk_bytes_match_run_record": vtk_path.stat().st_size == run["vtk_bytes"],
        "vtk_mesh_n_points_is_8": len(vtk_points) == BOX_N_POINTS,
        "vtk_mesh_n_cells_is_12": len(vtk_triangles) == BOX_N_CELLS,
        "vtk_reread_volume_within_1e-9": rel_err(vtk_vol, BOX_VOLUME_UM3) <= 1e-9,
        "vtk_reread_area_within_1e-9": rel_err(vtk_area, BOX_AREA_UM2) <= 1e-9,
        "vtk_reread_bounds_exact": vtk_bnd == BOX_BOUNDS_UM,
        "vtk_reread_matches_meshio_volume_within_1e-9": (
            rel_err(vtk_vol, float(meshio["vtk_volume_um3"])) <= 1e-9
        ),
        "vtk_reread_matches_meshio_area_within_1e-9": (
            rel_err(vtk_area, float(meshio["vtk_area_um2"])) <= 1e-9
        ),
        "msh_sha256_matches_run_record": (
            hashlib.sha256(msh_path.read_bytes()).hexdigest() == run["msh_sha256"]
        ),
        "msh_bytes_match_run_record": msh_path.stat().st_size == run["msh_bytes"],
        "msh_mesh_n_points_is_8": len(msh_points) == BOX_N_POINTS,
        "msh_mesh_n_cells_is_12": len(msh_triangles) == BOX_N_CELLS,
        "msh_reread_volume_within_1e-9": rel_err(msh_vol, BOX_VOLUME_UM3) <= 1e-9,
        "msh_reread_area_within_1e-9": rel_err(msh_area, BOX_AREA_UM2) <= 1e-9,
        "msh_reread_bounds_exact": msh_bnd == BOX_BOUNDS_UM,
        "msh_reread_matches_meshio_volume_within_1e-9": (
            rel_err(msh_vol, float(meshio["msh_volume_um3"])) <= 1e-9
        ),
        "msh_reread_matches_meshio_area_within_1e-9": (
            rel_err(msh_area, float(meshio["msh_area_um2"])) <= 1e-9
        ),
        "vtk_and_msh_rereads_agree_volume": vtk_vol == msh_vol,
        "vtk_and_msh_rereads_agree_area": vtk_area == msh_area,
        "vtk_and_msh_mesh_sha_agree": run["mesh_sha256"] == run["msh_mesh_sha256"],
        "meshio_vtk_volume_within_1e-9": (
            rel_err(float(meshio["vtk_volume_um3"]), BOX_VOLUME_UM3) <= 1e-9
        ),
        "meshio_vtk_area_within_1e-9": (
            rel_err(float(meshio["vtk_area_um2"]), BOX_AREA_UM2) <= 1e-9
        ),
        "meshio_msh_volume_within_1e-9": (
            rel_err(float(meshio["msh_volume_um3"]), BOX_VOLUME_UM3) <= 1e-9
        ),
        "meshio_msh_area_within_1e-9": (
            rel_err(float(meshio["msh_area_um2"]), BOX_AREA_UM2) <= 1e-9
        ),
        "run_record_all_gates_pass": bool(run["all_gates_pass"]) is True,
        "run_record_gate_count_is_25": len(run["gate_results"]) == 25,
        "polydata_negative_control_return_code_is_1": (
            int(poly["return_code"]) == 1
        ),
        "polydata_negative_control_reports_not_polydata": (
            "not POLYDATA" in poly["stdout"]
        ),
        "truncated_vtk_control_return_code_is_1": (
            int(controls["truncated_vtk_control"]["return_code"]) == 1
        ),
        "truncated_msh_control_return_code_is_1": (
            int(controls["truncated_msh_control"]["return_code"]) == 1
        ),
    }
    comparison = {
        "schema": "textlayout.meshio-reference-comparison.v1",
        "vtk_file": "MeshioProbe.vtk",
        "vtk_sha256": hashlib.sha256(vtk_path.read_bytes()).hexdigest(),
        "vtk_bytes": vtk_path.stat().st_size,
        "msh_file": "MeshioProbe.msh",
        "msh_sha256": hashlib.sha256(msh_path.read_bytes()).hexdigest(),
        "msh_bytes": msh_path.stat().st_size,
        "independent_reread_vtk": {
            "volume_um3": vtk_vol,
            "area_um2": vtk_area,
            "bounds_um": list(vtk_bnd),
            "n_points": len(vtk_points),
            "n_cells": len(vtk_triangles),
        },
        "independent_reread_msh": {
            "volume_um3": msh_vol,
            "area_um2": msh_area,
            "bounds_um": list(msh_bnd),
            "n_points": len(msh_points),
            "n_cells": len(msh_triangles),
        },
        "analytic_truth": {
            "box_volume_um3": BOX_VOLUME_UM3,
            "box_area_um2": BOX_AREA_UM2,
            "box_bounds_um": list(BOX_BOUNDS_UM),
        },
        "meshio_reported": {
            "vtk_volume_um3": meshio["vtk_volume_um3"],
            "vtk_area_um2": meshio["vtk_area_um2"],
            "msh_volume_um3": meshio["msh_volume_um3"],
            "msh_area_um2": meshio["msh_area_um2"],
        },
        "errors": {
            "rel_vtk_volume_error": rel_err(
                float(meshio["vtk_volume_um3"]), BOX_VOLUME_UM3
            ),
            "rel_vtk_area_error": rel_err(
                float(meshio["vtk_area_um2"]), BOX_AREA_UM2
            ),
            "rel_msh_volume_error": rel_err(
                float(meshio["msh_volume_um3"]), BOX_VOLUME_UM3
            ),
            "rel_msh_area_error": rel_err(
                float(meshio["msh_area_um2"]), BOX_AREA_UM2
            ),
            "rel_reread_vtk_volume_error": rel_err(vtk_vol, BOX_VOLUME_UM3),
            "rel_reread_vtk_area_error": rel_err(vtk_area, BOX_AREA_UM2),
            "rel_reread_msh_volume_error": rel_err(msh_vol, BOX_VOLUME_UM3),
            "rel_reread_msh_area_error": rel_err(msh_area, BOX_AREA_UM2),
        },
        "polydata_negative_control": poly,
        "checks": checks,
        "all_checks_pass": all(checks.values()),
    }
    out = evidence_dir / "meshio-reference-comparison.json"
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
