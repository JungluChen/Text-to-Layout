"""Independent stdlib re-read of the retained numpy-stl evidence.

Parses the binary and ASCII STL files from scratch (no numpy-stl, no
textlayout imports), recomputes volume/area/bounds by the divergence
theorem, and checks them against the analytic box truth and against
the retained run record. Exit code 0 only when every check passes.
"""

import hashlib
import json
import math
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
VOL, AREA, BOUNDS = 30000.0, 8200.0, [0.0, 60.0, 0.0, 50.0, 0.0, 10.0]


def numbers(tris):
    vol = (
        sum(
            a[0] * (b[1] * c[2] - b[2] * c[1])
            - a[1] * (b[0] * c[2] - b[2] * c[0])
            + a[2] * (b[0] * c[1] - b[1] * c[0])
            for a, b, c in tris
        )
        / 6.0
    )
    area = 0.0
    for a, b, c in tris:
        u = [b[i] - a[i] for i in range(3)]
        v = [c[i] - a[i] for i in range(3)]
        w = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
        area += 0.5 * math.sqrt(sum(x * x for x in w))
    pts = [p for t in tris for p in t]
    bounds = [
        min(p[0] for p in pts),
        max(p[0] for p in pts),
        min(p[1] for p in pts),
        max(p[1] for p in pts),
        min(p[2] for p in pts),
        max(p[2] for p in pts),
    ]
    return {"volume_um3": vol, "area_um2": area, "bounds_um": bounds, "n_triangles": len(tris)}


def parse_binary(data):
    (count,) = struct.unpack_from("<I", data, 80)
    assert len(data) == 84 + 50 * count, "binary STL size mismatch"
    tris = []
    for i in range(count):
        f = struct.unpack_from("<12fH", data, 84 + 50 * i)
        tris.append(((f[3], f[4], f[5]), (f[6], f[7], f[8]), (f[9], f[10], f[11])))
    return tris


def parse_ascii(text):
    verts = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 4 and parts[0] == "vertex":
            verts.append(tuple(float(x) for x in parts[1:]))
    assert len(verts) % 3 == 0 and verts, "ASCII STL vertex count"
    return [tuple(verts[i : i + 3]) for i in range(0, len(verts), 3)]


def main():
    run = json.loads((HERE / "numpy_stl_run.json").read_text())
    checks = {}
    out = {"schema": "textlayout.numpy-stl-reference-comparison.v1"}
    for label, fname, parser in (
        ("binary", "NumpyStlProbe.stl", parse_binary),
        ("ascii", "NumpyStlProbe-ascii.stl", None),
    ):
        data = (HERE / fname).read_bytes()
        tris = parser(data) if parser else parse_ascii(data.decode())
        got = numbers(tris)
        out[f"independent_reread_{label}"] = got
        out[f"{label}_file"] = fname
        out[f"{label}_bytes"] = len(data)
        out[f"{label}_sha256"] = hashlib.sha256(data).hexdigest()
        checks[f"{label}_sha256_matches_run_record"] = (
            out[f"{label}_sha256"] == run[f"{label}_sha256"]
        )
        checks[f"{label}_bytes_match_run_record"] = len(data) == run[f"{label}_bytes"]
        checks[f"{label}_volume_exact"] = got["volume_um3"] == VOL
        checks[f"{label}_area_exact"] = got["area_um2"] == AREA
        checks[f"{label}_bounds_exact"] = got["bounds_um"] == BOUNDS
        checks[f"{label}_n_triangles_is_12"] = got["n_triangles"] == 12
        checks[f"{label}_matches_numpy_stl_volume"] = got["volume_um3"] == run[label]["volume_um3"]
        checks[f"{label}_matches_numpy_stl_area"] = got["area_um2"] == run[label]["area_um2"]
    out["analytic_truth"] = {"box_volume_um3": VOL, "box_area_um2": AREA, "box_bounds_um": BOUNDS}
    out["numpy_stl_reported"] = {k: run[k]["volume_um3"] for k in ("binary", "ascii")}
    checks["run_record_all_gates_pass"] = run["all_gates_pass"] is True
    checks["run_record_gate_count_is_21"] = len(run["gates"]) == 21 and all(run["gates"].values())
    out["checks"] = checks
    out["all_checks_pass"] = all(checks.values())
    print(json.dumps(out, indent=2, sort_keys=True))
    return 0 if out["all_checks_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
