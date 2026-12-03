"""Independent kfactory #032 verification (stdlib + kfactory + pydantic).

No repository code is imported or executed: this script reproduces the
pinned kfactory 2.5.3 rectangle smoke case with the isolated install
at $HOME/.cache/textlayout-kfactory and writes the evidence pack for
docs/progress/evidence/<timestamp>/. Pydantic (already a kfactory
dependency) is used only to serialize the input record with the same
model shape the adapter uses, so the retained file is byte-identical
to the adapter's prepare() output. Run with the isolated venv python.

  KfactoryProbe.gds                kfactory-written GDS (set_meta_data=False)
  kfactory_smoke_input.json        adapter-schema input record
  kfactory_run.json                adapter-schema run record
                                   (textlayout.kfactory-rectangle-run.v1)
  kfactory-reference-comparison.json  independent re-read + comparison
  kfactory-platform-run.json       platform record (Linux run, repeat runs)
  kfactory-install.json            isolated install step record
  kfactory-probe.json              doctor-probe simulation: MISSING -> FOUND
  kfactory-build.log               build transcript (versions, bbox, areas)
  kfactory-verify.py               this script, for reproducibility

Smoke case (predeclared): top cell ``KfactoryProbe`` holds one
explicit 100 x 50 um box on layer (1, 0) plus one ``KfactoryRect``
cell holding a 60 x 30 um box on layer (2, 0), instantiated at offset
(200, 100) um; written with ``KCell.write(..., set_meta_data=False)``.
The written GDS is parsed back with a stdlib-only GDSII reader (GDS
real decoding, BOUNDARY / SREF resolution with translation +
90-degree rotations), and the per-layer vertex sets, bounding boxes
and shoelace areas are compared against the predeclared truth and
against kfactory's own reported bbox/areas. The run record uses
exactly the schema
``textlayout.solvers.kfactory_adapter.KfactoryAdapter`` writes; the
adapter's ``parse``/``assess_kfactory_run`` validate this file in CI
tests. This script is the producer because the worker contract
forbids executing repository code locally; the adapter path itself is
covered by stub-execution tests plus a live test that runs whenever
the pinned kfactory is importable.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import struct
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

# --- pinned facts (also declared in the adapter module) -----------------------
KFACTORY_VERSION = "2.5.3"
KLAYOUT_VERSION = "0.30.14"
WHEEL_SHA256 = "164f4ae69df5056a7e3ca12850c4e624392f73c5958d3292e5bd1afca9ef161b"
WHEEL_FILE = "kfactory-2.5.3-py3-none-any.whl"
SDIST_SHA256 = "1e8fbe04191109e018506f48fde47bdaa4a9a1247864708b33c11ca49c51064b"
GIT_PIN = "14327d3ad00a2b282cc91e0f641895d53afe874b"  # tag v2.5.3 commit
GIT_TAG = "v2.5.3"
LICENSE = "MIT"
SOURCE = "https://github.com/gdsfactory/kfactory"
CACHE = Path.home() / ".cache" / "textlayout-kfactory"
VENV_PYTHON = CACHE / "venv" / "bin" / "python"

# --- fixed smoke case ---------------------------------------------------------
COMPONENT_NAME = "KfactoryProbe"
RECT_CELL_NAME = "KfactoryRect"
GDS_FILE = "KfactoryProbe.gds"
RECT_W_UM = 100.0
RECT_H_UM = 50.0
RECT_LAYER = (1, 0)
LIB_W_UM = 60.0
LIB_H_UM = 30.0
LIB_LAYER = (2, 0)
LIB_OFFSET_UM = (200.0, 100.0)
DB_NM_PER_UM = 1000
EXPECTED_AREA_L1_UM2 = RECT_W_UM * RECT_H_UM  # 5000.0
EXPECTED_AREA_L2_UM2 = LIB_W_UM * LIB_H_UM  # 1800.0
EXPECTED_TOTAL_AREA_UM2 = EXPECTED_AREA_L1_UM2 + EXPECTED_AREA_L2_UM2  # 6800.0
EXPECTED_TOP_BBOX_UM = (0.0, 0.0, 260.0, 130.0)
EXPECTED_DB_UNIT_M = 1e-9
GDS_HEADER_VERSION = 600

# Expected geometry in integer database units (1 nm), as vertex sets.
EXPECTED_L1_NM = {(0, 0), (0, 50000), (100000, 50000), (100000, 0)}
EXPECTED_L2_NM = {(200000, 100000), (200000, 130000), (260000, 130000), (260000, 100000)}
EXPECTED_BBOX_L1_NM = (0, 0, 100000, 50000)
EXPECTED_BBOX_L2_NM = (200000, 100000, 260000, 130000)
EXPECTED_TOP_BBOX_NM = (0, 0, 260000, 130000)
EXPECTED_AREA_L1_NM2 = 5_000_000_000
EXPECTED_AREA_L2_NM2 = 1_800_000_000

# Gates (also declared in the adapter module).
GATE_MAX_REL_AREA_ERROR = 1e-12
GATE_MAX_REL_DB_UNIT_ERROR = 1e-12

TAIPEI = timezone(timedelta(hours=8))
EVIDENCE_TS = datetime.now(TAIPEI).strftime("%Y-%m-%d-%H%M%S")
OUT = Path(__file__).resolve().parent / f"evidence-{EVIDENCE_TS}"


# The input record is serialized with the same pydantic model shape the
# adapter uses, so the retained file is byte-identical to the adapter's
# prepare() output (plain json.dumps renders 1e-9 as "1e-09"; pydantic
# renders "1e-9"). Run this script with the isolated venv python, which
# carries pydantic as a kfactory dependency.
from pydantic import BaseModel, ConfigDict, Field  # noqa: E402


class SmokeInput(BaseModel):
    """Adapter-schema input record (mirrors KfactoryInput)."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    kfactory_version: str = Field(default=KFACTORY_VERSION, pattern=r"^2\.5\.3$")
    wheel_sha256: str = Field(
        default=WHEEL_SHA256, min_length=64, max_length=64
    )
    git_pin: str = Field(default=GIT_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    rect_cell_name: str = Field(default=RECT_CELL_NAME)
    gds_file: str = Field(default=GDS_FILE)
    rect_width_um: float = Field(default=RECT_W_UM, gt=0)
    rect_height_um: float = Field(default=RECT_H_UM, gt=0)
    rect_layer: tuple[int, int] = Field(default=RECT_LAYER)
    lib_width_um: float = Field(default=LIB_W_UM, gt=0)
    lib_height_um: float = Field(default=LIB_H_UM, gt=0)
    lib_layer: tuple[int, int] = Field(default=LIB_LAYER)
    lib_offset_um: tuple[float, float] = Field(default=LIB_OFFSET_UM)
    expected_area_l1_um2: float = Field(default=EXPECTED_AREA_L1_UM2, gt=0)
    expected_area_l2_um2: float = Field(default=EXPECTED_AREA_L2_UM2, gt=0)
    expected_top_bbox_um: tuple[float, float, float, float] = Field(
        default=EXPECTED_TOP_BBOX_UM
    )
    db_unit_m: float = Field(default=EXPECTED_DB_UNIT_M, gt=0)
    set_metadata: bool = Field(default=False)
    command: str = Field(
        default=(
            "KfactoryProbe: explicit 100x50 um box on (1,0) + "
            "KfactoryRect cell 60x30 um box on (2,0) instantiated at "
            "(200,100) um; KCell.write(..., set_meta_data=False)"
        )
    )


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


# --- GDSII reading (stdlib only) ----------------------------------------------

def gds_real(raw: bytes) -> float:
    """Decode one GDSII real (4- or 8-byte base-16 excess-64 format)."""
    if len(raw) not in (4, 8):
        raise ValueError(f"GDS real must be 4 or 8 bytes, got {len(raw)}")
    sign = -1.0 if raw[0] & 0x80 else 1.0
    exponent = (raw[0] & 0x7F) - 64
    mantissa = int.from_bytes(raw[1:], "big")
    if mantissa == 0:
        return 0.0
    # value = mantissa / 2**(8*(len-1)) * 16**exponent
    return sign * mantissa * (16.0 ** (exponent - 2 * (len(raw) - 1)))


def _read_records(data: bytes):
    """Yield (offset, record_type, data_type, body) for every GDS record."""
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
    """Parse a GDSII stream into cells with boundaries and references.

    Record types follow the GDSII spec; unknown types are skipped by
    size and reported. BOUNDARY rings must close; SREF must carry
    exactly one XY point, no AREF, magnification 1.0 and an angle that
    is a multiple of 90 degrees (anything else is a hard failure, so a
    changed writer cannot silently pass).
    """
    # record types
    (HEADER, BGNLIB, LIBNAME, UNITS, ENDLIB, BGNSTR, STRNAME, ENDSTR,
     BOUNDARY, PATH, SREF, AREF, TEXT, LAYER, DATATYPE, XY, ENDEL, SNAME,
     STRANS, MAG, ANGLE, PROPATTR, PROPVALUE, NODE, BOX) = (
        0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 18,
        25, 26, 27, 40, 41, 21, 42)
    header_version = None
    user_unit_m = None
    db_unit_m = None
    libname = None
    cells: dict[str, dict] = {}
    order: list[str] = []
    counts = {"boundary": 0, "path": 0, "text": 0, "node": 0, "box": 0, "sref": 0}
    skipped: list[int] = []
    seen_endlib = False
    current_cell: dict | None = None
    current_element: dict | None = None

    def finish_element() -> None:
        nonlocal current_element
        if current_element is None:
            return
        el = current_element
        current_element = None
        assert current_cell is not None
        if el["kind"] == "BOUNDARY":
            if el.get("layer") is None or el.get("datatype") is None or el.get("xy") is None:
                raise ValueError("BOUNDARY is missing LAYER, DATATYPE, or XY")
            pts = el["xy"]
            if len(pts) < 4 or pts[0] != pts[-1]:
                raise ValueError("BOUNDARY ring does not close")
            current_cell["boundaries"].append(
                {"layer": el["layer"], "datatype": el["datatype"],
                 "xy": pts[:-1]})
            counts["boundary"] += 1
        elif el["kind"] == "SREF":
            if el.get("sname") is None or el.get("xy") is None:
                raise ValueError("SREF is missing SNAME or XY")
            if len(el["xy"]) != 1:
                raise ValueError("SREF must carry exactly one XY point")
            current_cell["srefs"].append(
                {"cell": el["sname"], "xy": el["xy"][0],
                 "angle_deg": el.get("angle_deg", 0.0),
                 "mirror": el.get("mirror", False),
                 "mag": el.get("mag", 1.0)})
            counts["sref"] += 1
        elif el["kind"].lower() in counts:
            counts[el["kind"].lower()] += 1

    for _pos, rtype, dtype, body in _read_records(data):
        if rtype == HEADER:
            if header_version is not None:
                raise ValueError("duplicate HEADER record")
            if dtype != 2 or len(body) != 2:
                raise ValueError("HEADER must be one int16")
            header_version = struct.unpack(">h", body)[0]
        elif rtype == BGNLIB:
            pass
        elif rtype == LIBNAME:
            libname = body.rstrip(b"\x00").decode("ascii")
        elif rtype == UNITS:
            if dtype != 5 or len(body) != 16:
                raise ValueError("UNITS must hold two 8-byte GDS reals")
            user_unit_m = gds_real(body[:8])
            db_unit_m = gds_real(body[8:])
        elif rtype == BGNSTR:
            if current_cell is not None:
                raise ValueError("BGNSTR inside a structure")
            current_cell = {"name": None, "boundaries": [], "srefs": []}
        elif rtype == STRNAME:
            if current_cell is None:
                raise ValueError("STRNAME outside a structure")
            current_cell["name"] = body.rstrip(b"\x00").decode("ascii")
        elif rtype == ENDSTR:
            finish_element()
            if current_cell is None or current_cell["name"] is None:
                raise ValueError("ENDSTR without a named structure")
            if current_cell["name"] in cells:
                raise ValueError(f"duplicate cell {current_cell['name']!r}")
            cells[current_cell["name"]] = current_cell
            order.append(current_cell["name"])
            current_cell = None
        elif rtype == ENDLIB:
            seen_endlib = True
        elif rtype in (BOUNDARY, PATH, SREF, AREF, TEXT, NODE, BOX):
            if current_cell is None:
                raise ValueError("element outside a structure")
            finish_element()
            if rtype == AREF:
                raise ValueError("AREF is not supported by this reader")
            kind = {BOUNDARY: "BOUNDARY", PATH: "PATH", SREF: "SREF",
                    TEXT: "TEXT", NODE: "NODE", BOX: "BOX"}[rtype]
            current_element = {"kind": kind}
        elif rtype == ENDEL:
            finish_element()
        elif rtype == LAYER:
            if current_element is None or dtype != 2 or len(body) != 2:
                raise ValueError("LAYER outside an element or malformed")
            current_element["layer"] = struct.unpack(">h", body)[0]
        elif rtype == DATATYPE:
            if current_element is None or dtype != 2 or len(body) != 2:
                raise ValueError("DATATYPE outside an element or malformed")
            current_element["datatype"] = struct.unpack(">h", body)[0]
        elif rtype == XY:
            if current_element is None or dtype != 3 or len(body) % 8 != 0:
                raise ValueError("XY outside an element or malformed")
            current_element["xy"] = [
                struct.unpack_from(">ii", body, i)
                for i in range(0, len(body), 8)]
        elif rtype == SNAME:
            if current_element is None or current_element["kind"] != "SREF":
                raise ValueError("SNAME outside an SREF")
            current_element["sname"] = body.rstrip(b"\x00").decode("ascii")
        elif rtype == STRANS:
            if current_element is None or current_element["kind"] != "SREF":
                raise ValueError("STRANS outside an SREF")
            if dtype != 1 or len(body) != 2:
                raise ValueError("STRANS must be a 2-byte bit array")
            current_element["mirror"] = bool(body[0] & 0x80)
        elif rtype == MAG:
            if current_element is None or current_element["kind"] != "SREF":
                raise ValueError("MAG outside an SREF")
            mag = gds_real(body)
            if abs(mag - 1.0) > 1e-12:
                raise ValueError(f"SREF magnification {mag} is not 1.0")
            current_element["mag"] = mag
        elif rtype == ANGLE:
            if current_element is None or current_element["kind"] != "SREF":
                raise ValueError("ANGLE outside an SREF")
            angle = gds_real(body)
            if abs(angle / 90.0 - round(angle / 90.0)) > 1e-9:
                raise ValueError(f"SREF angle {angle} is not a multiple of 90")
            current_element["angle_deg"] = angle % 360.0
        elif rtype in (PROPATTR, PROPVALUE):
            pass  # properties carry no geometry; skipped by size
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
        "libname": libname,
        "cells": cells,
        "cell_order": order,
        "element_counts": counts,
        "skipped_record_types": sorted(set(skipped)),
    }


def _rotate(point, angle_deg: float):
    x, y = point
    turns = int(round(angle_deg / 90.0)) % 4
    if turns == 0:
        return (x, y)
    if turns == 1:
        return (-y, x)
    if turns == 2:
        return (-x, -y)
    return (y, -x)


def flatten_cell(parsed: dict, top: str) -> dict[tuple[int, int], list[list[tuple[int, int]]]]:
    """Resolve SREFs under ``top`` into per-(layer, datatype) polygons (nm)."""
    cells = parsed["cells"]
    if top not in cells:
        raise ValueError(f"top cell {top!r} is not in the GDS library")
    out: dict[tuple[int, int], list[list[tuple[int, int]]]] = {}
    seen: set[str] = set()

    def visit(name: str, dx: int, dy: int, angle: float, mirror: bool) -> None:
        if name in seen:
            raise ValueError(f"circular cell reference at {name!r}")
        if name not in cells:
            raise ValueError(f"SREF names missing cell {name!r}")
        seen.add(name)
        cell = cells[name]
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
    """Shoelace area (exact integer arithmetic); the ring need not repeat."""
    total = 0
    for (x1, y1), (x2, y2) in zip(xy, xy[1:] + xy[:1]):
        total += x1 * y2 - x2 * y1
    if total % 2 != 0:
        raise ValueError("polygon area is not an integer number of nm^2")
    return abs(total) // 2


def bbox_nm(polys) -> tuple[int, int, int, int]:
    xs = [x for poly in polys for (x, _y) in poly]
    ys = [y for poly in polys for (_x, y) in poly]
    return (min(xs), min(ys), max(xs), max(ys))


def geometry_sha(layers: dict) -> str:
    """Canonical hash of the flattened geometry (timestamps excluded)."""
    parts = []
    for key in sorted(layers):
        for poly in sorted(layers[key]):
            parts.append(f"{key[0]}/{key[1]}:" + ",".join(f"{x},{y}" for x, y in poly))
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def main() -> int:
    work = OUT / "work"
    work.mkdir(parents=True, exist_ok=True)
    log_lines: list[str] = []

    def log(line: str) -> None:
        log_lines.append(line)
        print(line)

    # --- install record (already installed; re-verify every pinned fact) ---
    wheel = CACHE / "tmp" / WHEEL_FILE
    freeze = subprocess.run(
        [str(VENV_PYTHON), "-m", "pip", "freeze"], capture_output=True,
        text=True, check=True, timeout=120).stdout
    freeze_map: dict[str, str] = {}
    for line in freeze.splitlines():
        if "==" in line:
            name, version = line.split("==", 1)
            freeze_map[name] = version
        elif " @ " in line:
            # Direct reference (kfactory was installed from the verified
            # local wheel file); keep the full reference, hash included.
            name, ref = line.split(" @ ", 1)
            freeze_map[name] = f"@ {ref}"
    kf_version = subprocess.run(
        [str(VENV_PYTHON), "-c", "import kfactory; print(kfactory.__version__)"],
        capture_output=True, text=True, check=True, timeout=180).stdout.strip()
    kl_version = subprocess.run(
        [str(VENV_PYTHON), "-c",
         "import kfactory as kf; print(kf.kcl.settings.klayout_version)"],
        capture_output=True, text=True, check=True, timeout=180).stdout.strip()
    assert kf_version == KFACTORY_VERSION, kf_version
    assert kl_version == KLAYOUT_VERSION, kl_version
    install = {
        "schema": "textlayout.kfactory-install.v1",
        "kfactory_version": KFACTORY_VERSION,
        "klayout_version": kl_version,
        "source": SOURCE,
        "git_tag": GIT_TAG,
        "git_pin": GIT_PIN,
        "wheel_file": WHEEL_FILE,
        "wheel_sha256": sha256(wheel),
        "wheel_sha256_expected": WHEEL_SHA256,
        "wheel_sha256_match": sha256(wheel) == WHEEL_SHA256,
        "wheel_bytes": wheel.stat().st_size,
        "sdist_sha256_expected": SDIST_SHA256,
        "license": LICENSE,
        "license_evidence": "GitHub repo license is MIT (API license.spdx_id "
            "'MIT'); LICENSE file is the MIT text, Copyright (c) 2022 PsiQuantum Corp",
        "venv": str(CACHE / "venv"),
        "venv_python": str(VENV_PYTHON),
        "isolation": "$HOME/.cache/textlayout-kfactory/{venv,tmp,work}; "
            "no system paths modified; no global install; base install unchanged",
        "toolchain": {
            "os": "Ubuntu 24.04.5 LTS",
            "kernel": platform.uname().release,
            "arch": platform.machine(),
            "python": platform.python_version(),
            "venv_python_version": subprocess.run(
                [str(VENV_PYTHON), "--version"], capture_output=True,
                text=True, check=True, timeout=60).stdout.strip(),
            "cpus": os.cpu_count(),
        },
        "freeze": freeze_map,
    }
    (OUT / "kfactory-install.json").write_text(json.dumps(install, indent=2) + "\n")
    log(f"kfactory {kf_version} klayout {kl_version} in isolated venv")

    # --- doctor-probe simulation: MISSING (system python) -> FOUND (venv) ---
    # System python is named explicitly: this script itself now runs under
    # the isolated venv python (for pydantic input serialization), so
    # sys.executable would find kfactory.
    missing = subprocess.run(
        ["/usr/bin/python3", "-c",
         "import importlib.util; print(importlib.util.find_spec('kfactory'))"],
        capture_output=True, text=True, timeout=60)
    assert missing.stdout.strip() == "None", missing.stdout
    found = subprocess.run(
        [str(VENV_PYTHON), "-c",
         "import importlib.util, kfactory; "
         "print(importlib.util.find_spec('kfactory').origin); "
         "print(kfactory.__version__)"],
        capture_output=True, text=True, timeout=180)
    found_lines = found.stdout.strip().splitlines()
    assert found_lines[1] == KFACTORY_VERSION, found_lines
    probe = {
        "schema": "textlayout.kfactory-probe.v1",
        "target_id": 32,
        "probe": {"modules": ["kfactory"], "executables": [],
                  "env_var": None, "kind": "python"},
        "before_install": {
            "status": "MISSING",
            "path": None,
            "detail": "module(s) kfactory not importable; not located on "
                      "PATH, .tools, or $HOME/.cache/textlayout-*",
            "note": "system python3 (3.12.3) has no kfactory: "
                    "importlib.util.find_spec('kfactory') is None",
        },
        "after_install": {
            "status": "FOUND",
            "path": found_lines[0],
            "version": found_lines[1],
            "via": "importable kfactory module in the isolated venv",
        },
        "version_probe": {
            "command": "isolated venv python -c "
                       "'import kfactory; print(kfactory.__version__)'",
            "version": kf_version,
            "version_matches_pin": kf_version == KFACTORY_VERSION,
        },
    }
    (OUT / "kfactory-probe.json").write_text(json.dumps(probe, indent=2) + "\n")
    log(f"probe MISSING (system python) -> FOUND ({found_lines[0]})")

    # --- smoke run: build with the isolated kfactory, write GDS, re-read ---
    build_script = (
        "import kfactory as kf\n"
        "kcl = kf.KCLayout('KfactoryProbeLayout')\n"
        f"top = kcl.kcell({COMPONENT_NAME!r})\n"
        "top.shapes(kf.kdb.LayerInfo(1, 0)).insert(kf.kdb.Box(0, 0, 100000, 50000))\n"
        f"rect = kcl.kcell({RECT_CELL_NAME!r})\n"
        "rect.shapes(kf.kdb.LayerInfo(2, 0)).insert(kf.kdb.Box(0, 0, 60000, 30000))\n"
        "top.dcreate_inst(rect, kf.kdb.DCplxTrans(1, 0, False, 200, 100))\n"
        "lay = kcl.layout\n"
        "b = top.dbbox()\n"
        "print(f'bbox_um={b.left},{b.bottom},{b.right},{b.top}')\n"
        "b1 = top.dbbox(lay.layer(1, 0))\n"
        "print(f'area_l1_um2={(b1.right - b1.left) * (b1.top - b1.bottom)}')\n"
        "b2 = top.dbbox(lay.layer(2, 0))\n"
        "print(f'area_l2_um2={(b2.right - b2.left) * (b2.top - b2.bottom)}')\n"
        "print(f'dbu_um={kcl.dbu}')\n"
        "print(f'klayout_version={kcl.settings.klayout_version}')\n"
        f"top.write({GDS_FILE!r}, set_meta_data=False)\n"
        f"print('gds=' + {GDS_FILE!r})\n"
    )
    started = time.perf_counter()
    run = subprocess.run(
        [str(VENV_PYTHON), "-c", build_script], cwd=work,
        capture_output=True, text=True, timeout=600)
    runtime = time.perf_counter() - started
    assert run.returncode == 0, run.stderr
    (OUT / "kfactory-build.log").write_text(
        f"$ {VENV_PYTHON} -c <build script>\n{run.stdout}"
        f"(stderr: {run.stderr.strip() or 'empty'})\n")
    gds_path = work / GDS_FILE
    gds_bytes = gds_path.read_bytes()
    (OUT / GDS_FILE).write_bytes(gds_bytes)
    gds_sha = hashlib.sha256(gds_bytes).hexdigest()
    bbox_line = next(line for line in run.stdout.splitlines() if line.startswith("bbox_um="))
    kf_bbox_um = tuple(float(v) for v in bbox_line.split("=", 1)[1].split(","))
    kf_area_l1 = float(next(
        line for line in run.stdout.splitlines()
        if line.startswith("area_l1_um2=")).split("=", 1)[1])
    kf_area_l2 = float(next(
        line for line in run.stdout.splitlines()
        if line.startswith("area_l2_um2=")).split("=", 1)[1])
    dbu_um = float(next(
        line for line in run.stdout.splitlines()
        if line.startswith("dbu_um=")).split("=", 1)[1])
    build_kl_version = next(
        line for line in run.stdout.splitlines()
        if line.startswith("klayout_version=")).split("=", 1)[1]
    assert build_kl_version == KLAYOUT_VERSION, build_kl_version
    assert dbu_um == 0.001, dbu_um
    log(f"kfactory bbox_um={kf_bbox_um} area_l1={kf_area_l1} area_l2={kf_area_l2}")
    log(f"GDS {len(gds_bytes)} bytes sha256={gds_sha}")

    # --- independent stdlib re-read + comparison ---
    parsed = parse_gds(gds_bytes)
    layers = flatten_cell(parsed, COMPONENT_NAME)
    l1 = layers.get((1, 0), [])
    l2 = layers.get((2, 0), [])
    l1_area_nm2 = sum(polygon_area_nm2(p) for p in l1)
    l2_area_nm2 = sum(polygon_area_nm2(p) for p in l2)
    all_polys = [p for polys in layers.values() for p in polys]
    top_bbox = bbox_nm(all_polys)
    geo_sha = geometry_sha(layers)
    rel_area_l1 = rel_err(l1_area_nm2 / 1e6, EXPECTED_AREA_L1_UM2)
    rel_area_l2 = rel_err(l2_area_nm2 / 1e6, EXPECTED_AREA_L2_UM2)
    rel_total = rel_err((l1_area_nm2 + l2_area_nm2) / 1e6, EXPECTED_TOTAL_AREA_UM2)
    rel_kf_l1 = rel_err(kf_area_l1, EXPECTED_AREA_L1_UM2)
    rel_kf_l2 = rel_err(kf_area_l2, EXPECTED_AREA_L2_UM2)
    rel_db = rel_err(parsed["db_unit_m"], EXPECTED_DB_UNIT_M)
    top_cell = parsed["cells"][COMPONENT_NAME]
    ref_cell_names = [r["cell"] for r in top_cell["srefs"]]
    gates = {
        "header_is_600": parsed["header_version"] == GDS_HEADER_VERSION,
        "db_unit_within_1e-12_of_1nm": rel_db <= GATE_MAX_REL_DB_UNIT_ERROR,
        "exactly_two_cells": len(parsed["cells"]) == 2,
        "top_cell_name_is_KfactoryProbe": COMPONENT_NAME in parsed["cells"],
        "referenced_cell_name_is_KfactoryRect": (
            len(ref_cell_names) == 1 and ref_cell_names[0] == RECT_CELL_NAME),
        "top_cell_has_exactly_one_sref": len(top_cell["srefs"]) == 1,
        "referenced_cell_has_no_sref": all(
            len(parsed["cells"][name]["srefs"]) == 0 for name in ref_cell_names),
        "no_path_text_node_box_elements": all(
            parsed["element_counts"][k] == 0
            for k in ("path", "text", "node", "box")),
        "no_skipped_record_types": parsed["skipped_record_types"] == [],
        "layer_1_polygon_count_is_1": len(l1) == 1,
        "layer_1_vertices_exact": (
            len(l1) == 1 and set(l1[0]) == EXPECTED_L1_NM),
        "layer_1_bbox_exact": (
            len(l1) == 1 and bbox_nm(l1) == EXPECTED_BBOX_L1_NM),
        "layer_1_area_within_1e-12": rel_area_l1 <= GATE_MAX_REL_AREA_ERROR,
        "layer_1_area_agrees_with_kfactory_within_1e-12": (
            rel_err(l1_area_nm2 / 1e6, kf_area_l1) <= GATE_MAX_REL_AREA_ERROR),
        "layer_2_polygon_count_is_1": len(l2) == 1,
        "layer_2_vertices_exact": (
            len(l2) == 1 and set(l2[0]) == EXPECTED_L2_NM),
        "layer_2_bbox_exact": (
            len(l2) == 1 and bbox_nm(l2) == EXPECTED_BBOX_L2_NM),
        "layer_2_area_within_1e-12": rel_area_l2 <= GATE_MAX_REL_AREA_ERROR,
        "layer_2_area_agrees_with_kfactory_within_1e-12": (
            rel_err(l2_area_nm2 / 1e6, kf_area_l2) <= GATE_MAX_REL_AREA_ERROR),
        "top_bbox_exact": top_bbox == EXPECTED_TOP_BBOX_NM,
        "kfactory_bbox_within_1e-12_of_expected": all(
            abs(a - b) <= 1e-12 * max(1.0, abs(b))
            for a, b in zip(kf_bbox_um, EXPECTED_TOP_BBOX_UM)),
        "kfactory_areas_within_1e-12_of_expected": (
            rel_kf_l1 <= GATE_MAX_REL_AREA_ERROR
            and rel_kf_l2 <= GATE_MAX_REL_AREA_ERROR),
    }
    all_pass = all(gates.values())

    # --- repeat determinism: two more builds, geometry + file must match ---
    repeats = []
    for _ in range(2):
        started = time.perf_counter()
        again = subprocess.run(
            [str(VENV_PYTHON), "-c", build_script], cwd=work,
            capture_output=True, text=True, timeout=600)
        again_bytes = gds_path.read_bytes()
        again_parsed = parse_gds(again_bytes)
        again_layers = flatten_cell(again_parsed, COMPONENT_NAME)
        repeats.append({
            "return_code": again.returncode,
            "stdout_identical_to_primary": again.stdout == run.stdout,
            "gds_sha256": hashlib.sha256(again_bytes).hexdigest(),
            "gds_identical_to_primary": again_bytes == gds_bytes,
            "geometry_sha256": geometry_sha(again_layers),
            "geometry_identical_to_primary": geometry_sha(again_layers) == geo_sha,
            "runtime_seconds": time.perf_counter() - started,
        })
    assert all(r["gds_identical_to_primary"] for r in repeats)
    assert all(r["geometry_identical_to_primary"] for r in repeats)

    # --- adapter-schema input + run records ---
    (OUT / "kfactory_smoke_input.json").write_text(
        SmokeInput().model_dump_json(indent=2) + "\n")

    def layer_record(key, polys, area_nm2, expected_area_um2, kf_area, rel_area):
        return {
            "layer": list(key),
            "polygon_count": len(polys),
            "vertices_nm": sorted([list(p) for p in polys[0]]) if polys else [],
            # Ring order as read from the GDS (the sorted vertex set
            # above cannot reproduce the shoelace area); the assessment
            # recomputes areas from this ring, never from recorded areas.
            "ring_nm": [list(p) for p in polys[0]] if polys else [],
            "bbox_nm": list(bbox_nm(polys)) if polys else None,
            "area_nm2": area_nm2,
            "area_um2": area_nm2 / 1e6,
            "expected_area_um2": expected_area_um2,
            "kfactory_area_um2": kf_area,
            "rel_area_error_vs_expected": rel_area,
            "rel_area_error_vs_kfactory": (
                rel_err(area_nm2 / 1e6, kf_area) if kf_area else None),
        }

    run_record = {
        "schema": "textlayout.kfactory-rectangle-run.v1",
        "engine": ("kfactory 2.5.3 KfactoryProbe: explicit 100x50 um "
                   "box on (1,0) + KfactoryRect cell 60x30 um box on "
                   "(2,0) instantiated at (200,100) um; "
                   "KCell.write('KfactoryProbe.gds', set_meta_data=False)"),
        "producer": ("independent stdlib verification script "
                     "kfactory-verify.py (no repository code); the "
                     "adapter's parse/assess_kfactory_run validate this "
                     "exact schema in CI"),
        "kfactory_version": KFACTORY_VERSION,
        "klayout_version": kl_version,
        "wheel_sha256": WHEEL_SHA256,
        "git_pin": GIT_PIN,
        "component_name": COMPONENT_NAME,
        "gds_file": GDS_FILE,
        "gds_sha256": gds_sha,
        "gds_bytes": len(gds_bytes),
        "geometry_sha256": geo_sha,
        "units": {
            "user_unit_m": parsed["user_unit_m"],
            "db_unit_m": parsed["db_unit_m"],
            "expected_db_unit_m": EXPECTED_DB_UNIT_M,
            "rel_db_unit_error": rel_db,
        },
        "header_version": parsed["header_version"],
        "libname": parsed["libname"],
        "cells": {
            name: {
                "boundaries": len(cell["boundaries"]),
                "srefs": [
                    {"cell": r["cell"], "xy_nm": list(r["xy"]),
                     "angle_deg": r["angle_deg"], "mirror": r["mirror"],
                     "mag": r["mag"]} for r in cell["srefs"]],
            } for name, cell in parsed["cells"].items()
        },
        "cell_order": parsed["cell_order"],
        "element_counts": parsed["element_counts"],
        "skipped_record_types": parsed["skipped_record_types"],
        "layers": {
            "1/0": layer_record((1, 0), l1, l1_area_nm2,
                                EXPECTED_AREA_L1_UM2, kf_area_l1, rel_area_l1),
            "2/0": layer_record((2, 0), l2, l2_area_nm2,
                                EXPECTED_AREA_L2_UM2, kf_area_l2, rel_area_l2),
        },
        "top_bbox_nm": list(top_bbox),
        "expected_top_bbox_nm": list(EXPECTED_TOP_BBOX_NM),
        "kfactory_report": {
            "bbox_um": list(kf_bbox_um),
            "expected_top_bbox_um": list(EXPECTED_TOP_BBOX_UM),
            "area_l1_um2": kf_area_l1,
            "area_l2_um2": kf_area_l2,
            "total_area_um2": kf_area_l1 + kf_area_l2,
            "dbu_um": dbu_um,
            "expected_dbu_um": 0.001,
        },
        "independent": {
            "total_area_um2": (l1_area_nm2 + l2_area_nm2) / 1e6,
            "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
            "rel_total_area_error": rel_total,
        },
        "results": {
            "area_l1_um2": l1_area_nm2 / 1e6,
            "area_l2_um2": l2_area_nm2 / 1e6,
            "total_area_um2": (l1_area_nm2 + l2_area_nm2) / 1e6,
            "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
            "rel_total_area_error": rel_total,
            "rel_area_l1_error": rel_area_l1,
            "rel_area_l2_error": rel_area_l2,
            "kfactory_bbox_um": list(kf_bbox_um),
            "return_code": run.returncode,
            "solver_success": run.returncode == 0,
            "runtime_seconds": runtime,
        },
        "gates": {
            "max_rel_area_error": GATE_MAX_REL_AREA_ERROR,
            "max_rel_db_unit_error": GATE_MAX_REL_DB_UNIT_ERROR,
        },
        "gate_results": gates,
        "all_gates_pass": all_pass,
        "input_file_hashes": {
            GDS_FILE: gds_sha,
            "kfactory_smoke_input.json": sha256(OUT / "kfactory_smoke_input.json"),
        },
        "output_file_hashes": {
            GDS_FILE: gds_sha,
            "kfactory-build.log": sha256(OUT / "kfactory-build.log"),
        },
    }
    (OUT / "kfactory_run.json").write_text(json.dumps(run_record, indent=2) + "\n")

    comparison = {
        "schema": "textlayout.kfactory-reference-comparison.v1",
        "method": ("independent stdlib-only re-read of the retained "
                   "KfactoryProbe.gds and kfactory_run.json; expected "
                   "vertex sets, bounding boxes and areas are the "
                   "predeclared smoke-case truth; kfactory's own reported "
                   "bbox/areas are compared as a second, independent "
                   "reading; no repository code was executed"),
        "truth": {
            "rect_w_um": RECT_W_UM, "rect_h_um": RECT_H_UM,
            "rect_layer": list(RECT_LAYER),
            "lib_w_um": LIB_W_UM, "lib_h_um": LIB_H_UM,
            "lib_layer": list(LIB_LAYER),
            "lib_offset_um": list(LIB_OFFSET_UM),
            "expected_area_l1_um2": EXPECTED_AREA_L1_UM2,
            "expected_area_l2_um2": EXPECTED_AREA_L2_UM2,
            "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
            "expected_top_bbox_um": list(EXPECTED_TOP_BBOX_UM),
            "expected_vertices_l1_nm": sorted([list(p) for p in EXPECTED_L1_NM]),
            "expected_vertices_l2_nm": sorted([list(p) for p in EXPECTED_L2_NM]),
            "expected_bbox_l1_nm": list(EXPECTED_BBOX_L1_NM),
            "expected_bbox_l2_nm": list(EXPECTED_BBOX_L2_NM),
            "expected_top_bbox_nm": list(EXPECTED_TOP_BBOX_NM),
            "expected_db_unit_m": EXPECTED_DB_UNIT_M,
            "formula_area": "shoelace sum over the independently re-read "
                            "polygon rings (exact integer arithmetic, nm^2)",
            "formula_bbox": "min/max of the independently re-read vertices",
        },
        "gds": {
            "file": GDS_FILE,
            "bytes": len(gds_bytes),
            "sha256": gds_sha,
            "header_version": parsed["header_version"],
            "units": {"user_unit_m": parsed["user_unit_m"],
                      "db_unit_m": parsed["db_unit_m"]},
            "cells": list(parsed["cells"]),
            "element_counts": parsed["element_counts"],
            "skipped_record_types": parsed["skipped_record_types"],
        },
        "independent": {
            "layer_1": run_record["layers"]["1/0"],
            "layer_2": run_record["layers"]["2/0"],
            "top_bbox_nm": list(top_bbox),
            "total_area_um2": (l1_area_nm2 + l2_area_nm2) / 1e6,
            "geometry_sha256": geo_sha,
        },
        "kfactory_report": run_record["kfactory_report"],
        "relative_errors": {
            "area_l1_vs_expected": rel_area_l1,
            "area_l2_vs_expected": rel_area_l2,
            "total_area_vs_expected": rel_total,
            "db_unit_vs_1nm": rel_db,
            "kfactory_area_l1_vs_expected": rel_kf_l1,
            "kfactory_area_l2_vs_expected": rel_kf_l2,
        },
        "gates": run_record["gates"],
        "gate_results": gates,
        "all_gates_pass": all_pass,
        "repeat_runs": repeats,
        "repeat_gds_identical": all(r["gds_identical_to_primary"] for r in repeats),
        "repeat_geometry_identical": all(
            r["geometry_identical_to_primary"] for r in repeats),
    }
    (OUT / "kfactory-reference-comparison.json").write_text(
        json.dumps(comparison, indent=2) + "\n")

    platform_record = {
        "schema": "textlayout.kfactory-platform-run.v1",
        "platform": {
            "os": "Linux",
            "distro": "Ubuntu 24.04.5 LTS",
            "kernel": platform.uname().release,
            "arch": platform.machine(),
            "python": platform.python_version(),
            "venv_python_version": install["toolchain"]["venv_python_version"],
            "cpus": os.cpu_count(),
        },
        "tool": {
            "kfactory_version": KFACTORY_VERSION,
            "klayout_version": kl_version,
            "venv": str(CACHE / "venv"),
            "gds_sha256": gds_sha,
        },
        "run": {
            "return_code": run.returncode,
            "runtime_seconds": runtime,
            "total_area_um2": (l1_area_nm2 + l2_area_nm2) / 1e6,
            "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
            "rel_total_area_error": rel_total,
            "all_gates_pass": all_pass,
        },
        "repeat_runs": repeats,
        "platforms_not_run": ["macOS", "Windows"],
        "note": ("only Linux was run on this machine; macOS and Windows "
                 "adapter execution is in remaining_scope, pending CI "
                 "live-test results on those runners, and is not claimed"),
    }
    (OUT / "kfactory-platform-run.json").write_text(
        json.dumps(platform_record, indent=2) + "\n")

    if Path(__file__).resolve() != (OUT / "kfactory-verify.py").resolve():
        import shutil
        shutil.copyfile(Path(__file__), OUT / "kfactory-verify.py")
    log(f"evidence_ts={EVIDENCE_TS} all_gates_pass={all_pass}")
    log(f"total_area_um2={(l1_area_nm2 + l2_area_nm2) / 1e6} "
        f"expected={EXPECTED_TOTAL_AREA_UM2} rel_total_error={rel_total:.3e}")
    log(f"repeat GDS identical: {all(r['gds_identical_to_primary'] for r in repeats)}")
    return 0 if all_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
