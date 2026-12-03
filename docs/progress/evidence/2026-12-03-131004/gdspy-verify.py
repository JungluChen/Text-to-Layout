"""Independent Gdspy #035 verification (stdlib only).

No repository code is imported or executed: this script re-reads the
retained ``GdspyProbe.gds`` and ``gdspy_run.json`` with its own
stdlib-only GDSII parser (GDS real decoding, BOUNDARY / SREF
resolution with translation + 90-degree rotations) and compares the
per-layer vertex sets, bounding boxes and shoelace areas against the
predeclared smoke-case truth and against Gdspy's own reported
bbox/total area and its own re-read of the written file in the
run record. It writes
``gdspy-reference-comparison.json`` next to the inputs. Run with
system python3:

  python3 gdspy-verify.py <evidence-dir>

Smoke case (predeclared): top cell ``GdspyProbe`` holds the boolean
OR union of two overlapping 60 x 50 um rectangles on layer (1, 0)
(the 100 x 50 um rectangle), one explicit 60 x 30 um polygon on
layer (2, 0) at (200, 100) um, and a ``GdspyRect`` cell holding a
40 x 20 um rectangle on layer (3, 0), referenced at origin (300, 0)
um; written with ``GdsLibrary.write_gds``. Gdspy's own reported
bbox/total area and its own re-read of the written file
(``GdsLibrary.read_gds``) are compared as second, independent
readings.
"""

from __future__ import annotations

import hashlib
import json
import struct
import sys
from pathlib import Path

EXPECTED_L1_NM = frozenset({(0, 0), (0, 50000), (100000, 50000), (100000, 0)})
EXPECTED_L2_NM = frozenset(
    {(200000, 100000), (200000, 130000), (260000, 130000), (260000, 100000)}
)
EXPECTED_L3_NM = frozenset(
    {(300000, 0), (300000, 20000), (340000, 20000), (340000, 0)}
)
EXPECTED_BBOX_L1_NM = (0, 0, 100000, 50000)
EXPECTED_BBOX_L2_NM = (200000, 100000, 260000, 130000)
EXPECTED_BBOX_L3_NM = (300000, 0, 340000, 20000)
EXPECTED_TOP_BBOX_NM = (0, 0, 340000, 130000)
EXPECTED_AREA_L1_UM2 = 5000.0
EXPECTED_AREA_L2_UM2 = 1800.0
EXPECTED_AREA_L3_UM2 = 800.0
EXPECTED_TOTAL_AREA_UM2 = 7600.0
EXPECTED_USER_UNIT_M = 1e-3
EXPECTED_DB_UNIT_M = 1e-9
GATE_MAX_REL_AREA_ERROR = 1e-12
GATE_MAX_REL_DB_UNIT_ERROR = 1e-12
GATE_MAX_REL_USER_UNIT_ERROR = 1e-12


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def gds_real(raw: bytes) -> float:
    if len(raw) not in (4, 8):
        raise ValueError(f"GDS real must be 4 or 8 bytes, got {len(raw)}")
    sign = -1.0 if raw[0] & 0x80 else 1.0
    exponent = (raw[0] & 0x7F) - 64
    mantissa = int.from_bytes(raw[1:], "big")
    if mantissa == 0:
        return 0.0
    return sign * mantissa * (16.0 ** (exponent - 2 * (len(raw) - 1)))


def _read_records(data: bytes):
    pos = 0
    while pos < len(data):
        if pos + 4 > len(data):
            raise ValueError(f"truncated GDS record header at offset {pos}")
        size, rtype, dtype = struct.unpack_from(">HBB", data, pos)
        if size < 4 or size % 2 != 0:
            raise ValueError(f"bad GDS record size {size} at offset {pos}")
        if pos + size > len(data):
            raise ValueError(f"truncated GDS record body at offset {pos}")
        yield pos, rtype, dtype, data[pos + 4: pos + size]
        pos += size


def parse_gds(data: bytes) -> dict:
    header = 0
    bgnlib = 1
    libname_rec = 2
    units = 3
    endlib = 4
    bgnstr = 5
    strname = 6
    endstr = 7
    boundary = 8
    path = 9
    sref = 10
    aref = 11
    text = 12
    layer = 13
    datatype = 14
    xy = 16
    endel = 17
    sname = 18
    node = 21
    # Record 25 is STRING (a TEXT field, skipped by size below).
    strans = 26
    mag = 27
    angle = 28
    propattr = 40
    propvalue = 41
    box = 42
    element_names = {boundary: "BOUNDARY", path: "PATH", sref: "SREF",
                     text: "TEXT", node: "NODE", box: "BOX"}
    header_version = None
    user_unit_m = None
    db_unit_m = None
    libname = None
    cells: dict[str, dict] = {}
    order: list[str] = []
    counts = {"boundary": 0, "path": 0, "text": 0, "node": 0, "box": 0, "sref": 0}
    skipped: list[int] = []
    seen_endlib = False
    current_cell = None
    current_element = None

    def finish_element() -> None:
        nonlocal current_element
        if current_element is None:
            return
        el = current_element
        current_element = None
        if current_cell is None:
            raise ValueError("element outside a structure")
        if el["kind"] == "BOUNDARY":
            if el.get("layer") is None or el.get("datatype") is None or el.get("xy") is None:
                raise ValueError("BOUNDARY is missing LAYER, DATATYPE, or XY")
            pts = el["xy"]
            if len(pts) < 4 or pts[0] != pts[-1]:
                raise ValueError("BOUNDARY ring does not close")
            current_cell["boundaries"].append(
                {"layer": el["layer"], "datatype": el["datatype"], "xy": tuple(pts[:-1])}
            )
            counts["boundary"] += 1
        elif el["kind"] == "SREF":
            if el.get("sname") is None or el.get("xy") is None:
                raise ValueError("SREF is missing SNAME or XY")
            if len(el["xy"]) != 1:
                raise ValueError("SREF must carry exactly one XY point")
            current_cell["srefs"].append(
                {"cell": el["sname"], "xy": el["xy"][0],
                 "angle_deg": el.get("angle_deg", 0.0),
                 "mirror": el.get("mirror", False), "mag": el.get("mag", 1.0)}
            )
            counts["sref"] += 1
        elif el["kind"].lower() in counts:
            counts[el["kind"].lower()] += 1

    for _pos, rtype, dtype, body in _read_records(data):
        if rtype == header:
            if header_version is not None:
                raise ValueError("duplicate HEADER record")
            if dtype != 2 or len(body) != 2:
                raise ValueError("HEADER must be one int16")
            header_version = struct.unpack(">h", body)[0]
        elif rtype == bgnlib:
            pass
        elif rtype == libname_rec:
            libname = body.rstrip(b"\x00").decode("ascii")
        elif rtype == units:
            if dtype != 5 or len(body) != 16:
                raise ValueError("UNITS must hold two 8-byte GDS reals")
            user_unit_m = gds_real(body[:8])
            db_unit_m = gds_real(body[8:])
        elif rtype == bgnstr:
            if current_cell is not None:
                raise ValueError("BGNSTR inside a structure")
            current_cell = {"name": None, "boundaries": [], "srefs": []}
        elif rtype == strname:
            if current_cell is None:
                raise ValueError("STRNAME outside a structure")
            current_cell["name"] = body.rstrip(b"\x00").decode("ascii")
        elif rtype == endstr:
            finish_element()
            if current_cell is None or current_cell["name"] is None:
                raise ValueError("ENDSTR without a named structure")
            if current_cell["name"] in cells:
                raise ValueError(f"duplicate cell {current_cell['name']!r}")
            cells[current_cell["name"]] = current_cell
            order.append(current_cell["name"])
            current_cell = None
        elif rtype == endlib:
            seen_endlib = True
        elif rtype in element_names:
            if current_cell is None:
                raise ValueError("element outside a structure")
            finish_element()
            current_element = {"kind": element_names[rtype]}
        elif rtype == aref:
            raise ValueError("AREF is not supported by this reader")
        elif rtype == endel:
            finish_element()
        elif rtype == layer:
            if current_element is None or dtype != 2 or len(body) != 2:
                raise ValueError("LAYER outside an element or malformed")
            current_element["layer"] = struct.unpack(">h", body)[0]
        elif rtype == datatype:
            if current_element is None or dtype != 2 or len(body) != 2:
                raise ValueError("DATATYPE outside an element or malformed")
            current_element["datatype"] = struct.unpack(">h", body)[0]
        elif rtype == xy:
            if current_element is None or dtype != 3 or len(body) % 8 != 0:
                raise ValueError("XY outside an element or malformed")
            current_element["xy"] = [
                struct.unpack_from(">ii", body, i) for i in range(0, len(body), 8)
            ]
        elif rtype == sname:
            if current_element is None or current_element["kind"] != "SREF":
                raise ValueError("SNAME outside an SREF")
            current_element["sname"] = body.rstrip(b"\x00").decode("ascii")
        elif rtype == strans:
            if current_element is None or current_element["kind"] != "SREF":
                raise ValueError("STRANS outside an SREF")
            if dtype != 1 or len(body) != 2:
                raise ValueError("STRANS must be a 2-byte bit array")
            current_element["mirror"] = bool(body[0] & 0x80)
        elif rtype == mag:
            if current_element is None or current_element["kind"] != "SREF":
                raise ValueError("MAG outside an SREF")
            value = gds_real(body)
            if abs(value - 1.0) > 1e-12:
                raise ValueError(f"SREF magnification {value} is not 1.0")
            current_element["mag"] = value
        elif rtype == angle:
            if current_element is None or current_element["kind"] != "SREF":
                raise ValueError("ANGLE outside an SREF")
            value = gds_real(body)
            if abs(value / 90.0 - round(value / 90.0)) > 1e-9:
                raise ValueError(f"SREF angle {value} is not a multiple of 90")
            current_element["angle_deg"] = value % 360.0
        elif rtype in (propattr, propvalue):
            pass
        else:
            skipped.append(rtype)
    if not seen_endlib:
        raise ValueError("GDS stream has no ENDLIB")
    if current_cell is not None:
        raise ValueError("GDS stream ends inside a structure")
    if header_version is None or user_unit_m is None or db_unit_m is None:
        raise ValueError("GDS stream is missing HEADER or UNITS")
    return {
        "header_version": header_version,
        "user_unit_m": user_unit_m,
        "db_unit_m": db_unit_m,
        "libname": libname if libname is not None else "",
        "cells": cells,
        "cell_order": order,
        "element_counts": counts,
        "skipped_record_types": sorted(set(skipped)),
    }


def _rotate(point, angle_deg):
    x, y = point
    turns = int(round(angle_deg / 90.0)) % 4
    if turns == 0:
        return (x, y)
    if turns == 1:
        return (-y, x)
    if turns == 2:
        return (-x, -y)
    return (y, -x)


def flatten_cell(library: dict, top: str) -> dict:
    if top not in library["cells"]:
        raise ValueError(f"top cell {top!r} is not in the GDS library")
    out: dict = {}
    seen: set = set()

    def visit(name, dx, dy, angle, mirror):
        if name in seen:
            raise ValueError(f"circular cell reference at {name!r}")
        cell = library["cells"][name]
        seen.add(name)
        for b in cell["boundaries"]:
            placed = []
            for (x, y) in b["xy"]:
                if mirror:
                    x, y = x, -y
                x, y = _rotate((x, y), angle)
                placed.append((x + dx, y + dy))
            out.setdefault((b["layer"], b["datatype"]), []).append(placed)
        for ref in cell["srefs"]:
            rx, ry = ref["xy"]
            if mirror:
                rx, ry = rx, -ry
            rx, ry = _rotate((rx, ry), angle)
            visit(ref["cell"], dx + rx, dy + ry,
                  (angle + ref["angle_deg"]) % 360.0, mirror ^ ref["mirror"])
        seen.discard(name)

    visit(top, 0, 0, 0.0, False)
    return out


def polygon_area_nm2(xy) -> int:
    total = 0
    for (x1, y1), (x2, y2) in zip(xy, xy[1:] + xy[:1]):
        total += x1 * y2 - x2 * y1
    if total % 2 != 0:
        raise ValueError("polygon area is not an integer number of nm^2")
    return abs(total) // 2


def bbox_nm(polys):
    xs = [x for poly in polys for (x, _y) in poly]
    ys = [y for poly in polys for (_x, y) in poly]
    return (min(xs), min(ys), max(xs), max(ys))


def geometry_sha(layers) -> str:
    parts = []
    for key in sorted(layers):
        for poly in sorted(layers[key]):
            parts.append(f"{key[0]}/{key[1]}:" + ",".join(f"{x},{y}" for x, y in poly))
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def main() -> int:
    evidence_dir = Path(sys.argv[1])
    gds_path = evidence_dir / "GdspyProbe.gds"
    run_path = evidence_dir / "gdspy_run.json"
    data = gds_path.read_bytes()
    run = json.loads(run_path.read_text(encoding="utf-8"))
    library = parse_gds(data)
    layers = flatten_cell(library, "GdspyProbe")
    l1 = layers.get((1, 0), [])
    l2 = layers.get((2, 0), [])
    l3 = layers.get((3, 0), [])
    area_l1 = sum(polygon_area_nm2(p) for p in l1) / 1e6
    area_l2 = sum(polygon_area_nm2(p) for p in l2) / 1e6
    area_l3 = sum(polygon_area_nm2(p) for p in l3) / 1e6
    total = area_l1 + area_l2 + area_l3
    all_polys = [p for v in layers.values() for p in v]
    checks = {
        "header_is_600": library["header_version"] == 600,
        "user_unit_within_1e-12_of_1mm": rel_err(library["user_unit_m"], EXPECTED_USER_UNIT_M) <= GATE_MAX_REL_USER_UNIT_ERROR,
        "db_unit_within_1e-12_of_1nm": rel_err(library["db_unit_m"], EXPECTED_DB_UNIT_M) <= GATE_MAX_REL_DB_UNIT_ERROR,
        "exactly_two_cells": len(library["cell_order"]) == 2,
        "cell_order_matches_run_record": list(library["cell_order"]) == list(run["cell_order"]),
        "top_cell_name_is_GdspyProbe": "GdspyProbe" in library["cell_order"],
        "referenced_cell_name_is_GdspyRect": "GdspyRect" in library["cell_order"],
        "layer_1_vertices_exact": len(l1) == 1 and set(l1[0]) == EXPECTED_L1_NM,
        "layer_1_bbox_exact": len(l1) == 1 and bbox_nm(l1) == EXPECTED_BBOX_L1_NM,
        "layer_1_area_within_1e-12": rel_err(area_l1, EXPECTED_AREA_L1_UM2) <= GATE_MAX_REL_AREA_ERROR,
        "layer_2_vertices_exact": len(l2) == 1 and set(l2[0]) == EXPECTED_L2_NM,
        "layer_2_bbox_exact": len(l2) == 1 and bbox_nm(l2) == EXPECTED_BBOX_L2_NM,
        "layer_2_area_within_1e-12": rel_err(area_l2, EXPECTED_AREA_L2_UM2) <= GATE_MAX_REL_AREA_ERROR,
        "layer_3_vertices_exact": len(l3) == 1 and set(l3[0]) == EXPECTED_L3_NM,
        "layer_3_bbox_exact": len(l3) == 1 and bbox_nm(l3) == EXPECTED_BBOX_L3_NM,
        "layer_3_area_within_1e-12": rel_err(area_l3, EXPECTED_AREA_L3_UM2) <= GATE_MAX_REL_AREA_ERROR,
        "top_bbox_exact": bool(all_polys) and bbox_nm(all_polys) == EXPECTED_TOP_BBOX_NM,
        "total_area_within_1e-12": rel_err(total, EXPECTED_TOTAL_AREA_UM2) <= GATE_MAX_REL_AREA_ERROR,
        "recorded_area_l1_matches_reread": rel_err(float(run["layers"]["1/0"]["area_um2"]), area_l1) <= GATE_MAX_REL_AREA_ERROR,
        "recorded_area_l2_matches_reread": rel_err(float(run["layers"]["2/0"]["area_um2"]), area_l2) <= GATE_MAX_REL_AREA_ERROR,
        "recorded_area_l3_matches_reread": rel_err(float(run["layers"]["3/0"]["area_um2"]), area_l3) <= GATE_MAX_REL_AREA_ERROR,
        "recorded_total_matches_reread": rel_err(float(run["results"]["total_area_um2"]), total) <= GATE_MAX_REL_AREA_ERROR,
        "recorded_geometry_sha_matches_reread": geometry_sha(layers) == run["geometry_sha256"],
        "recorded_gds_sha_matches_file": hashlib.sha256(data).hexdigest() == run["gds_sha256"],
        "recorded_gds_bytes_match_file": len(data) == run["gds_bytes"],
        "gdspy_bbox_matches_reread": list(run["gdspy_report"]["bbox_um"]) == [0.0, 0.0, 340.0, 130.0],
        "gdspy_area_matches_reread_total": rel_err(float(run["gdspy_report"]["area_um2"]), total) <= GATE_MAX_REL_AREA_ERROR,
        "gdspy_area_matches_expected_total": rel_err(float(run["gdspy_report"]["area_um2"]), EXPECTED_TOTAL_AREA_UM2) <= GATE_MAX_REL_AREA_ERROR,
        "gdspy_reread_bbox_matches_expected": list(run["gdspy_reread"]["bbox_um"]) == [0.0, 0.0, 340.0, 130.0],
        "gdspy_reread_area_matches_reread_total": rel_err(float(run["gdspy_reread"]["area_um2"]), total) <= GATE_MAX_REL_AREA_ERROR,
        "gdspy_reread_area_matches_expected_total": rel_err(float(run["gdspy_reread"]["area_um2"]), EXPECTED_TOTAL_AREA_UM2) <= GATE_MAX_REL_AREA_ERROR,
        "no_skipped_record_types": library["skipped_record_types"] == [],
        "no_path_text_node_box_elements": all(library["element_counts"].get(k, 0) == 0 for k in ("path", "text", "node", "box")),
        "run_record_all_gates_pass": run["all_gates_pass"] is True,
    }
    comparison = {
        "schema": "textlayout.gdspy-reference-comparison.v1",
        "method": "independent stdlib-only re-read of the retained GdspyProbe.gds and gdspy_run.json; expected vertex sets, bounding boxes and areas are the predeclared smoke-case truth; Gdspy's own reported bbox/total area and its own re-read of the written file are compared as second, independent readings; no repository code was executed",
        "truth": {
            "bool_a_um": [[0.0, 0.0], [60.0, 50.0]],
            "bool_b_um": [[40.0, 0.0], [100.0, 50.0]],
            "bool_operation": "or",
            "bool_layer": [1, 0],
            "poly_points_um": [[200.0, 100.0], [260.0, 100.0], [260.0, 130.0], [200.0, 130.0]],
            "poly_layer": [2, 0],
            "ref_w_um": 40.0,
            "ref_h_um": 20.0,
            "ref_layer": [3, 0],
            "ref_offset_um": [300.0, 0.0],
            "expected_area_l1_um2": EXPECTED_AREA_L1_UM2,
            "expected_area_l2_um2": EXPECTED_AREA_L2_UM2,
            "expected_area_l3_um2": EXPECTED_AREA_L3_UM2,
            "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
            "expected_top_bbox_um": [0.0, 0.0, 340.0, 130.0],
            "expected_vertices_l1_nm": [list(p) for p in sorted(EXPECTED_L1_NM)],
            "expected_vertices_l2_nm": [list(p) for p in sorted(EXPECTED_L2_NM)],
            "expected_vertices_l3_nm": [list(p) for p in sorted(EXPECTED_L3_NM)],
            "expected_user_unit_m": EXPECTED_USER_UNIT_M,
            "expected_db_unit_m": EXPECTED_DB_UNIT_M,
        },
        "reread": {
            "gds_sha256": hashlib.sha256(data).hexdigest(),
            "gds_bytes": len(data),
            "header_version": library["header_version"],
            "user_unit_m": library["user_unit_m"],
            "db_unit_m": library["db_unit_m"],
            "libname": library["libname"],
            "cell_order": list(library["cell_order"]),
            "element_counts": dict(library["element_counts"]),
            "skipped_record_types": list(library["skipped_record_types"]),
            "layer_1_vertices_nm": sorted([list(p) for p in l1[0]]) if l1 else [],
            "layer_1_ring_nm": [list(p) for p in l1[0]] if l1 else [],
            "layer_1_bbox_nm": list(bbox_nm(l1)) if l1 else None,
            "layer_1_area_um2": area_l1,
            "layer_2_vertices_nm": sorted([list(p) for p in l2[0]]) if l2 else [],
            "layer_2_ring_nm": [list(p) for p in l2[0]] if l2 else [],
            "layer_2_bbox_nm": list(bbox_nm(l2)) if l2 else None,
            "layer_2_area_um2": area_l2,
            "layer_3_vertices_nm": sorted([list(p) for p in l3[0]]) if l3 else [],
            "layer_3_ring_nm": [list(p) for p in l3[0]] if l3 else [],
            "layer_3_bbox_nm": list(bbox_nm(l3)) if l3 else None,
            "layer_3_area_um2": area_l3,
            "top_bbox_nm": list(bbox_nm(all_polys)),
            "total_area_um2": total,
            "geometry_sha256": geometry_sha(layers),
        },
        "run_record": {
            "gds_sha256": run["gds_sha256"],
            "gds_bytes": run["gds_bytes"],
            "geometry_sha256": run["geometry_sha256"],
            "area_l1_um2": run["results"]["area_l1_um2"],
            "area_l2_um2": run["results"]["area_l2_um2"],
            "area_l3_um2": run["results"]["area_l3_um2"],
            "total_area_um2": run["results"]["total_area_um2"],
            "rel_total_area_error": run["results"]["rel_total_area_error"],
            "gdspy_bbox_um": run["gdspy_report"]["bbox_um"],
            "gdspy_area_um2": run["gdspy_report"]["area_um2"],
            "gdspy_reread_bbox_um": run["gdspy_reread"]["bbox_um"],
            "gdspy_reread_area_um2": run["gdspy_reread"]["area_um2"],
            "all_gates_pass": run["all_gates_pass"],
        },
        "checks": checks,
        "all_checks_pass": all(checks.values()),
    }
    out = evidence_dir / "gdspy-reference-comparison.json"
    out.write_text(json.dumps(comparison, indent=2) + "\n", encoding="utf-8")
    print(f"checks: {sum(checks.values())}/{len(checks)} pass")
    for name, ok in checks.items():
        if not ok:
            print(f"FAIL {name}")
    print(f"wrote {out}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
