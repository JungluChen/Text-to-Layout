#!/usr/bin/env python3
"""Independent Plotly #095 verification (stdlib only).

No repository code is imported or executed: this script re-reads the
retained ``PlotlyProbe.json`` and ``PlotlyProbe.html`` and
``plotly_run.json`` with its own stdlib-only parsers (a Plotly
figure-JSON reader and an HTML figure-data extractor anchored on the
``Plotly.newPlot(`` call) and compares the recomputed volume,
surface area, and bounds against the predeclared smoke-case truth
and against the Plotly figure's own reported numbers in the run
record. It also checks the negative-control record (the parsers
rejecting truncated and garbage files) and the repeat run record. It
writes ``plotly-reference-comparison.json`` next to the inputs. Run
with system python3:

  python3 plotly-verify.py <evidence-dir>

Smoke case (predeclared): the triangulated 60 x 50 x 10 um box
(0, 0, 0)-(60, 50, 10) has volume 30000.0 um^3, surface area
8200.0 um^2, bounds (0, 0, 0, 60, 50, 10), 8 points, 12 triangles.
The JSON round-trip is exact (Plotly serializes floats with repr),
so the independent re-read is exact. The negative controls are
checked for presence, return code 0 (rejection), and a ValueError
message: a truncated JSON file fails ``json.loads``; a garbage JSON
file fails ``json.loads``; a truncated HTML file leaves the figure
data array unclosed; a garbage HTML file has no ``Plotly.newPlot(``
call.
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
HTML_DIV_ID = "PlotlyProbe"


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def _mesh_from_trace(trace):
    assert isinstance(trace, dict), "trace is not an object"
    assert trace.get("type") == "mesh3d", trace.get("type")
    coords = []
    for key in ("x", "y", "z"):
        values = trace.get(key)
        assert isinstance(values, list) and values, f"no {key} list"
        coords.append([float(v) for v in values])
    assert len(coords[0]) == len(coords[1]) == len(coords[2])
    indices = []
    for key in ("i", "j", "k"):
        values = trace.get(key)
        assert isinstance(values, list) and values, f"no {key} list"
        indices.append([int(v) for v in values])
    assert len(indices[0]) == len(indices[1]) == len(indices[2])
    points = [
        (coords[0][n], coords[1][n], coords[2][n]) for n in range(len(coords[0]))
    ]
    triangles = []
    for cell in range(len(indices[0])):
        tri = (indices[0][cell], indices[1][cell], indices[2][cell])
        for index in tri:
            assert 0 <= index < len(points), f"index out of range: {index}"
        triangles.append(tri)
    return points, triangles


def _mesh_from_data(data):
    assert isinstance(data, list) and data, "no data list"
    for trace in data:
        if isinstance(trace, dict) and trace.get("type") == "mesh3d":
            return _mesh_from_trace(trace)
    raise AssertionError("no mesh3d trace")


def parse_figure_json(text):
    document = json.loads(text)
    assert isinstance(document, dict), "figure JSON is not an object"
    return _mesh_from_data(document.get("data"))


def _matching_bracket(text, start):
    depth = 0
    in_string = False
    escaped = False
    for pos in range(start, len(text)):
        char = text[pos]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                return pos
    raise AssertionError("figure data array is not closed")


def _read_quoted_string(text, start):
    assert text[start] == '"', f"expected a quoted string at {start}"
    pos = start + 1
    while pos < len(text):
        char = text[pos]
        if char == "\\":
            pos += 2
            continue
        if char == '"':
            return json.loads(text[start : pos + 1]), pos + 1
        pos += 1
    raise AssertionError("unterminated string")


def parse_html_figure(html):
    marker = "Plotly.newPlot("
    call = html.find(marker)
    assert call >= 0, "no Plotly.newPlot( call"
    pos = call + len(marker)
    while pos < len(html) and html[pos] in " \t\r\n":
        pos += 1
    div_id, pos = _read_quoted_string(html, pos)
    assert div_id == HTML_DIV_ID, div_id
    while pos < len(html) and html[pos] in " \t\r\n,":
        pos += 1
    assert pos < len(html) and html[pos] == "[", "no figure data array"
    end = _matching_bracket(html, pos)
    data = json.loads(html[pos : end + 1])
    assert isinstance(data, list), "figure data is not a list"
    return _mesh_from_data(data)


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
    json_path = evidence_dir / "PlotlyProbe.json"
    html_path = evidence_dir / "PlotlyProbe.html"
    run_path = evidence_dir / "plotly_run.json"
    repeat_path = evidence_dir / "repeat-plotly_run.json"
    controls_path = evidence_dir / "plotly-negative-controls.json"
    run = json.loads(run_path.read_text(encoding="utf-8"))
    repeat = json.loads(repeat_path.read_text(encoding="utf-8"))
    controls = json.loads(controls_path.read_text(encoding="utf-8"))
    json_text = json_path.read_text(encoding="utf-8")
    html_text = html_path.read_text(encoding="utf-8")
    json_points, json_triangles = parse_figure_json(json_text)
    html_points, html_triangles = parse_html_figure(html_text)
    json_vol = volume(json_points, json_triangles)
    json_area = area(json_points, json_triangles)
    json_bnd = bounds(json_points)
    json_sha = mesh_sha(json_points, json_triangles)
    html_vol = volume(html_points, html_triangles)
    html_area = area(html_points, html_triangles)
    html_bnd = bounds(html_points)
    html_sha = mesh_sha(html_points, html_triangles)
    plotly = run["plotly"]
    trunc_j = controls["truncated_json_control"]
    garbage_j = controls["garbage_json_control"]
    trunc_h = controls["truncated_html_control"]
    garbage_h = controls["garbage_html_control"]
    checks: dict[str, bool] = {
        "json_sha256_matches_run_record": (
            hashlib.sha256(json_path.read_bytes()).hexdigest() == run["json_sha256"]
        ),
        "json_bytes_match_run_record": json_path.stat().st_size == run["json_bytes"],
        "json_mesh_n_points_is_8": len(json_points) == BOX_N_POINTS,
        "json_mesh_n_cells_is_12": len(json_triangles) == BOX_N_CELLS,
        "json_mesh_sha_matches_run_record": json_sha == run["mesh_sha256"],
        "json_reread_volume_within_1e-9": rel_err(json_vol, BOX_VOLUME_UM3) <= 1e-9,
        "json_reread_area_within_1e-9": rel_err(json_area, BOX_AREA_UM2) <= 1e-9,
        "json_reread_bounds_exact": json_bnd == BOX_BOUNDS_UM,
        "json_reread_matches_plotly_volume_within_1e-9": (
            rel_err(json_vol, float(plotly["volume_um3"])) <= 1e-9
        ),
        "json_reread_matches_plotly_area_within_1e-9": (
            rel_err(json_area, float(plotly["area_um2"])) <= 1e-9
        ),
        "html_sha256_matches_run_record": (
            hashlib.sha256(html_path.read_bytes()).hexdigest() == run["html_sha256"]
        ),
        "html_bytes_match_run_record": html_path.stat().st_size == run["html_bytes"],
        "html_div_id_is_PlotlyProbe": 'id="PlotlyProbe"' in html_text,
        "html_mesh_n_points_is_8": len(html_points) == BOX_N_POINTS,
        "html_mesh_n_cells_is_12": len(html_triangles) == BOX_N_CELLS,
        "html_mesh_sha_matches_run_record": html_sha == run["mesh_sha256"],
        "html_mesh_sha_matches_json_mesh_sha": html_sha == json_sha,
        "html_reread_volume_within_1e-9": rel_err(html_vol, BOX_VOLUME_UM3) <= 1e-9,
        "html_reread_area_within_1e-9": rel_err(html_area, BOX_AREA_UM2) <= 1e-9,
        "html_reread_bounds_exact": html_bnd == BOX_BOUNDS_UM,
        "html_reread_matches_plotly_volume_within_1e-9": (
            rel_err(html_vol, float(plotly["volume_um3"])) <= 1e-9
        ),
        "html_reread_matches_plotly_area_within_1e-9": (
            rel_err(html_area, float(plotly["area_um2"])) <= 1e-9
        ),
        "plotly_volume_within_1e-9": (
            rel_err(float(plotly["volume_um3"]), BOX_VOLUME_UM3) <= 1e-9
        ),
        "plotly_area_within_1e-9": (
            rel_err(float(plotly["area_um2"]), BOX_AREA_UM2) <= 1e-9
        ),
        "run_record_all_gates_pass": bool(run["all_gates_pass"]) is True,
        "run_record_gate_count_is_23": len(run["gate_results"]) == 23,
        "repeat_run_all_gates_pass": bool(repeat["all_gates_pass"]) is True,
        "repeat_json_sha_matches_canonical": (
            repeat["json_sha256"] == run["json_sha256"]
        ),
        "repeat_html_sha_matches_canonical": (
            repeat["html_sha256"] == run["html_sha256"]
        ),
        "repeat_numbers_match_canonical": (
            repeat["results"]["plotly_volume_um3"]
            == run["results"]["plotly_volume_um3"]
            and repeat["results"]["reread_json_volume_um3"]
            == run["results"]["reread_json_volume_um3"]
            and repeat["results"]["reread_html_volume_um3"]
            == run["results"]["reread_html_volume_um3"]
        ),
        "truncated_json_control_rejected": (
            int(trunc_j["return_code"]) == 0 and "ValueError" in trunc_j["stdout"]
        ),
        "garbage_json_control_rejected": (
            int(garbage_j["return_code"]) == 0 and "ValueError" in garbage_j["stdout"]
        ),
        "truncated_html_control_rejected": (
            int(trunc_h["return_code"]) == 0 and "ValueError" in trunc_h["stdout"]
        ),
        "garbage_html_control_rejected": (
            int(garbage_h["return_code"]) == 0 and "ValueError" in garbage_h["stdout"]
        ),
    }
    comparison = {
        "schema": "textlayout.plotly-reference-comparison.v1",
        "json_file": "PlotlyProbe.json",
        "json_sha256": hashlib.sha256(json_path.read_bytes()).hexdigest(),
        "json_bytes": json_path.stat().st_size,
        "html_file": "PlotlyProbe.html",
        "html_sha256": hashlib.sha256(html_path.read_bytes()).hexdigest(),
        "html_bytes": html_path.stat().st_size,
        "html_div_id": HTML_DIV_ID,
        "independent_reread_json": {
            "volume_um3": json_vol,
            "area_um2": json_area,
            "bounds_um": list(json_bnd),
            "n_points": len(json_points),
            "n_cells": len(json_triangles),
            "mesh_sha256": json_sha,
        },
        "independent_reread_html": {
            "volume_um3": html_vol,
            "area_um2": html_area,
            "bounds_um": list(html_bnd),
            "n_points": len(html_points),
            "n_cells": len(html_triangles),
            "mesh_sha256": html_sha,
        },
        "analytic_truth": {
            "box_volume_um3": BOX_VOLUME_UM3,
            "box_area_um2": BOX_AREA_UM2,
            "box_bounds_um": list(BOX_BOUNDS_UM),
        },
        "plotly_reported": {
            "volume_um3": plotly["volume_um3"],
            "area_um2": plotly["area_um2"],
            "bounds_um": plotly["bounds_um"],
            "n_points": plotly["n_points"],
            "n_cells": plotly["n_cells"],
        },
        "errors": {
            "rel_plotly_volume_error": rel_err(
                float(plotly["volume_um3"]), BOX_VOLUME_UM3
            ),
            "rel_plotly_area_error": rel_err(
                float(plotly["area_um2"]), BOX_AREA_UM2
            ),
            "rel_reread_json_volume_error": rel_err(json_vol, BOX_VOLUME_UM3),
            "rel_reread_json_area_error": rel_err(json_area, BOX_AREA_UM2),
            "rel_reread_html_volume_error": rel_err(html_vol, BOX_VOLUME_UM3),
            "rel_reread_html_area_error": rel_err(html_area, BOX_AREA_UM2),
        },
        "truncated_json_control": trunc_j,
        "garbage_json_control": garbage_j,
        "truncated_html_control": trunc_h,
        "garbage_html_control": garbage_h,
        "checks": checks,
        "all_checks_pass": all(checks.values()),
    }
    out = evidence_dir / "plotly-reference-comparison.json"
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
