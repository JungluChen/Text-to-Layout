#!/usr/bin/env python3
"""Independent stdlib re-read of the retained VisPy probe record.

Recomputes box/sphere area, sphere volume, bounds, vertex radii,
and transform errors from the recorded vertices and faces in
``vispy_run.json`` (same directory) and checks them against the
analytic values and the recorded gates.  No textlayout or vispy
imports: this is the independent re-reader for checklist item 094.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def area(vertices, faces):
    total = 0.0
    for a, b, c in faces:
        cx, cy, cz = cross(sub(vertices[b], vertices[a]), sub(vertices[c], vertices[a]))
        total += 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz)
    return total


def volume(vertices, faces):
    total = 0.0
    for a, b, c in faces:
        cx, cy, cz = cross(vertices[b], vertices[c])
        va = vertices[a]
        total += va[0] * cx + va[1] * cy + va[2] * cz
    return total / 6.0


def bounds(vertices):
    return [
        min(p[axis] for p in vertices) if index % 2 == 0 else max(p[axis] for p in vertices)
        for index, axis in enumerate((0, 0, 1, 1, 2, 2))
    ]


def main() -> int:
    run = json.loads((HERE / "vispy_run.json").read_text(encoding="utf-8"))
    assert run["schema"] == "textlayout.vispy-geometry-run.v1"
    assert run["vispy_version"] == "0.17.0"
    assert run["headless"] is True

    box_area = area(run["box"]["vertices"], run["box"]["faces"])
    assert box_area == 8200.0, box_area
    assert bounds(run["box"]["vertices"]) == [-30.0, 30.0, -5.0, 5.0, -25.0, 25.0]
    assert len(run["box"]["vertices"]) == 24
    assert len(run["box"]["faces"]) == 12
    assert len(run["box"]["outline_edges"]) == 24
    for normal in run["box"]["normals"]:
        assert sorted(abs(c) for c in normal) == [0.0, 0.0, 1.0]

    sphere_area = area(run["sphere"]["vertices"], run["sphere"]["faces"])
    sphere_volume = volume(run["sphere"]["vertices"], run["sphere"]["faces"])
    signed_area = sphere_area / (4.0 * math.pi * 100.0) - 1.0
    signed_volume = sphere_volume / (4.0 / 3.0 * math.pi * 1000.0) - 1.0
    assert -0.01 <= signed_area <= 0.0, signed_area
    assert -0.02 <= signed_volume <= 0.0, signed_volume
    assert bounds(run["sphere"]["vertices"]) == [-10.0, 10.0, -10.0, 10.0, -10.0, 10.0]
    assert len(run["sphere"]["vertices"]) == 762
    assert len(run["sphere"]["faces"]) == 1520
    max_radius_error = max(
        abs(math.sqrt(sum(c * c for c in p)) / 10.0 - 1.0) for p in run["sphere"]["vertices"]
    )
    assert max_radius_error <= 1e-6, max_radius_error

    expected = [[1.0, 2.0, 3.0], [3.0, 5.0, 7.0], [-59.0, -13.0, -97.0]]
    assert run["transform"]["mapped_points"] == expected

    assert run["all_gates_pass"] is True
    assert all(run["gates"].values()) and len(run["gates"]) == 14
    print(
        "vispy-verify: PASS "
        f"box_area={box_area} sphere_area={sphere_area} "
        f"signed_rel_sphere_area_error={signed_area} "
        f"signed_rel_sphere_volume_error={signed_volume} "
        f"max_rel_vertex_radius_error={max_radius_error}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
