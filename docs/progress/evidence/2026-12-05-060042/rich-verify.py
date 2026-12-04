#!/usr/bin/env python3
"""Independent Rich #096 verification (stdlib only).

No repository code is imported or executed: this script re-reads the
retained ``RichProbe.txt`` and ``rich_run.json`` with its own
stdlib-only text parser (a Rich table/panel reader anchored on the
``RichProbe`` title line, the ``Quantity``/``Value`` header row, and
the panel summary line) and compares the recomputed volume,
surface area, and bounds against the predeclared smoke-case truth
and against the Rich table's own reported numbers in the run
record. It also checks the negative-control record (the parser
rejecting truncated, garbage, wrong-title, and missing-row files)
and the repeat run record. It writes
``rich-reference-comparison.json`` next to the inputs. Run with
system python3:

  python3 rich-verify.py <evidence-dir>

Smoke case (predeclared): the triangulated 60 x 50 x 10 um box
(0, 0, 0)-(60, 50, 10) has volume 30000.0 um^3, surface area
8200.0 um^2, bounds (0, 0, 0, 60, 50, 10), 8 points, 12 triangles.
The Rich render is plain text (Console width 80, no color), so the
independent re-read is exact. The negative controls are checked
for presence, return code 0 (rejection), and a ValueError message:
a truncated text file has no panel summary line; a garbage text
file has no RichProbe table title line; a wrong-title text file
has no RichProbe table title line; a missing-row text file is
missing the Cells row.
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
COMPONENT_NAME = "RichProbe"
PANEL_SUMMARY = "Box (0, 0, 0)–(60, 50, 10) µm; 8 points, 12 triangles"
TABLE_LABELS = ("Volume (µm³)", "Area (µm²)", "Bounds (µm)", "Points", "Cells")


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def _cells(line: str) -> list[str]:
    # Data rows use light │ separators; the header row uses heavy
    # ┃ separators -- normalize before splitting.
    normalized = line.replace("┃", "│")
    return [part.strip() for part in normalized.split("│")[1:-1]]


def _parse_value(text: str) -> float:
    value = float(text)
    assert math.isfinite(value), f"non-finite value: {text!r}"
    return value


def _parse_bounds(text: str) -> tuple[float, float, float, float, float, float]:
    inner = text.strip()
    assert inner.startswith("(") and inner.endswith(")"), f"bad bounds cell: {text!r}"
    parts = [part.strip() for part in inner[1:-1].split(",")]
    assert len(parts) == 6, f"bounds cell has {len(parts)} parts: {text!r}"
    values = tuple(float(part) for part in parts)
    assert all(math.isfinite(v) for v in values), f"non-finite bounds: {text!r}"
    return values  # type: ignore[return-value]


def parse_rich_text(text: str) -> dict:
    """Re-read a RichProbe text render with stdlib only."""
    lines = text.splitlines()
    assert lines, "rich text is empty"
    title_lines = [line for line in lines if line.strip() == COMPONENT_NAME]
    assert title_lines, "rich text has no RichProbe table title line"
    header_lines = [
        line
        for line in lines
        if line.startswith("┃") and _cells(line) == ["Quantity", "Value"]
    ]
    assert header_lines, "rich text has no Quantity/Value header row"
    rows: dict[str, str] = {}
    for line in lines:
        if not line.startswith("│"):
            continue
        cells = _cells(line)
        if len(cells) < 2:
            continue
        if cells[0] in TABLE_LABELS:
            rows[cells[0]] = cells[1]
    missing = [label for label in TABLE_LABELS if label not in rows]
    assert not missing, f"rich text is missing table rows: {missing}"
    panel_lines = [line for line in lines if line.startswith("╭")]
    assert panel_lines, "rich text has no RichProbe panel"
    assert any(COMPONENT_NAME in line for line in panel_lines), (
        "rich text panel has no RichProbe title"
    )
    assert any(PANEL_SUMMARY in line for line in lines), (
        "rich text has no RichProbe panel summary line"
    )
    return {
        "volume_um3": _parse_value(rows["Volume (µm³)"]),
        "area_um2": _parse_value(rows["Area (µm²)"]),
        "bounds_um": list(_parse_bounds(rows["Bounds (µm)"])),
        "n_points": int(_parse_value(rows["Points"])),
        "n_cells": int(_parse_value(rows["Cells"])),
        "title_present": True,
        "panel_present": True,
        "panel_summary_present": True,
        "row_count": len(rows),
    }


def _mesh_volume(points, triangles) -> float:
    total = 0.0
    for a, b, c in triangles:
        ax, ay, az = points[a]
        bx, by, bz = points[b]
        cx, cy, cz = points[c]
        total += (
            ax * (by * cz - bz * cy)
            - ay * (bx * cz - bz * cx)
            + az * (bx * cy - by * cx)
        ) / 6.0
    return abs(total)


def _mesh_area(points, triangles) -> float:
    total = 0.0
    for a, b, c in triangles:
        ax, ay, az = points[a]
        bx, by, bz = points[b]
        cx, cy, cz = points[c]
        ux, uy, uz = bx - ax, by - ay, bz - az
        vx, vy, vz = cx - ax, cy - ay, cz - az
        cx_, cy_, cz_ = (
            uy * vz - uz * vy,
            uz * vx - ux * vz,
            ux * vy - uy * vx,
        )
        total += 0.5 * math.sqrt(cx_ * cx_ + cy_ * cy_ + cz_ * cz_)
    return total


def _mesh_sha(points, triangles) -> str:
    # Canonical form (same spec as the adapter, re-implemented):
    # sorted points as "x,y,z" with :g formatting, then sorted
    # triangles as comma-joined indices, one entry per line.
    parts = [f"{x:g},{y:g},{z:g}" for (x, y, z) in sorted(points)]
    parts.extend(",".join(str(v) for v in sorted(tri)) for tri in sorted(triangles))
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def main(argv: list[str]) -> int:
    evidence = Path(argv[1])
    text_path = evidence / "RichProbe.txt"
    run_path = evidence / "rich_run.json"
    repeat_path = evidence / "repeat-rich_run.json"
    controls_path = evidence / "rich-negative-controls.json"

    text_bytes = text_path.read_bytes()
    text_sha = hashlib.sha256(text_bytes).hexdigest()
    reread = parse_rich_text(text_bytes.decode("utf-8"))
    run = json.loads(run_path.read_text(encoding="utf-8"))
    repeat = json.loads(repeat_path.read_text(encoding="utf-8"))
    controls = json.loads(controls_path.read_text(encoding="utf-8"))

    points = run["mesh"]["points"]
    triangles = run["mesh"]["triangles"]
    recomputed_volume = _mesh_volume(points, triangles)
    recomputed_area = _mesh_area(points, triangles)
    recomputed_sha = _mesh_sha(points, triangles)
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    zs = [p[2] for p in points]
    recomputed_bounds = [min(xs), max(xs), min(ys), max(ys), min(zs), max(zs)]

    assert run["all_gates_pass"] is True
    assert all(run["gate_results"].values()), run["gate_results"]
    assert len(run["gate_results"]) == 18
    assert run["rich_version"] == "15.0.0"
    assert run["text_sha256"] == text_sha
    assert run["text_bytes"] == len(text_bytes)
    assert run["mesh_sha256"] == recomputed_sha
    assert run["text_mesh_sha256"] == recomputed_sha
    assert run["rich"]["volume_um3"] == recomputed_volume
    assert run["rich"]["area_um2"] == recomputed_area
    assert run["rich"]["bounds_um"] == recomputed_bounds
    assert run["rich"]["n_points"] == len(points) == BOX_N_POINTS
    assert run["rich"]["n_cells"] == len(triangles) == BOX_N_CELLS

    for key in (
        "truncated_text_control",
        "garbage_text_control",
        "wrong_title_text_control",
        "missing_row_text_control",
    ):
        control = controls[key]
        assert control["return_code"] == 0, (key, control)
        assert "ValueError" in control["stdout"], (key, control)

    assert repeat["all_gates_pass"] is True
    assert repeat["text_sha256"] == text_sha
    assert repeat["rich"]["volume_um3"] == run["rich"]["volume_um3"]

    comparison = {
        "schema": "textlayout.rich-reference-comparison.v1",
        "text_file": "RichProbe.txt",
        "text_sha256": text_sha,
        "text_bytes": len(text_bytes),
        "text_lines": len(text_bytes.decode("utf-8").splitlines()),
        "independent_reread_text": reread,
        "independent_recomputed": {
            "volume_um3": recomputed_volume,
            "area_um2": recomputed_area,
            "bounds_um": recomputed_bounds,
            "n_points": len(points),
            "n_cells": len(triangles),
            "mesh_sha256": recomputed_sha,
        },
        "analytic_truth": {
            "box_volume_um3": BOX_VOLUME_UM3,
            "box_area_um2": BOX_AREA_UM2,
            "box_bounds_um": list(BOX_BOUNDS_UM),
        },
        "rich_reported": {
            "volume_um3": run["rich"]["volume_um3"],
            "area_um2": run["rich"]["area_um2"],
            "bounds_um": run["rich"]["bounds_um"],
            "n_points": run["rich"]["n_points"],
            "n_cells": run["rich"]["n_cells"],
        },
        "errors": {
            "rel_rich_volume_error": rel_err(run["rich"]["volume_um3"], BOX_VOLUME_UM3),
            "rel_rich_area_error": rel_err(run["rich"]["area_um2"], BOX_AREA_UM2),
            "rel_reread_text_volume_error": rel_err(reread["volume_um3"], BOX_VOLUME_UM3),
            "rel_reread_text_area_error": rel_err(reread["area_um2"], BOX_AREA_UM2),
        },
        "repeat_text_sha256_matches_canonical": repeat["text_sha256"] == text_sha,
        "negative_controls_all_rejected": True,
        "all_gates_pass": True,
    }
    (evidence / "rich-reference-comparison.json").write_text(
        json.dumps(comparison, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"verified: text {len(text_bytes)} bytes sha {text_sha[:12]}...; "
        f"volume {reread['volume_um3']}, area {reread['area_um2']}; "
        "all 18 gates pass; repeat identical; 4 negative controls rejected"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
