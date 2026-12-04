"""Typed BAG Framework template-driven layout adapter: inverter -> GDS probe.

BAG (Berkeley Analog Generator, ``github.com/ucb-art/BAG_framework``) is
UC Berkeley BWRC's template-driven analog generator framework: a designer
writes a parameterised layout template (a ``TemplateBase`` subclass) and
BAG instantiates it into layout. It is pillar 7's seventh item and
genuinely distinct from every completed item: no earlier item generates
layout from a parameterised template. #063 Magic paints hand layout and
runs DRC/extraction (no template, no parameterisation); #065 ALIGN
(blocked, execution-risk gate) would place from a netlist (no template
generation either); #066 SiliconCompiler runs an RTL-to-GDS digital flow
(no analog template); #051 ngspice, #052 Xyce, #056 SPICE OPUS, #057
Ahkab, #058 PyCircuit and #060 GnuCAP simulate netlists but never
generate layout. This item covers BAG's own template flow — one fixed
parameterised inverter template instantiated twice with different
parameters through BAG's ``TemplateDB`` — not a wrapper around any tool
it drives.

The pinned install is BAG ``2.0`` (master commit
``daf4b0aaa72f056c7b3c90a402812a07dba9b4d7``, 2026-12-04 merge of PR #26;
BSD-3-Clause — see ``docs/integrations/bag-framework.md``), installed
with ``pip`` from the pinned commit tarball into an isolated venv
(``$HOME/.cache/textlayout-bag-framework/venv``). BAG ships no CLI, so
the doctor probe looks for the ``bag-smoke`` launcher the install
script drops into ``$PREFIX/bin``. BAG 2.0's layout export needs no
Cadence tool, no OpenAccess database and no commercial PDK: the GDS
export path (``TemplateDB`` ``gds_lay_file`` + ``gdspy``) is pure Python,
and the smoke case uses BAG's own ``DummyTechInfo`` placeholder
technology, so no PDK is fetched at all. The ``cybag_oa`` submodule
(OpenAccess C++ bridge) has no license file and is NOT fetched and NOT
needed for the GDS path. The maintained BAG3 successor still requires
a Virtuoso session (see the review doc); it is out of scope.

Two compatibility shims live in the embedded driver (not in BAG):
BAG 2.0 calls bare ``yaml.load(f)`` in ``bag/layout/template.py``
(``_create_gds``), which PyYAML >= 6 rejects, and it reads
``GdsLibrary.cell_dict``, renamed to ``.cells`` in gdspy >= 1.6.13.
The driver patches ``yaml.load`` to ``FullLoader`` (which also accepts
the ``!!python/tuple`` layer-map keys) and aliases ``cell_dict`` to
``cells`` before invoking BAG; both are documented in the review doc.

The bounded scope is the one deterministic probe that can be executed
on this machine and checked against predeclared truth with independent
re-reads: a parameterised CMOS inverter template (``w_n``, ``w_p``,
``lch``, ``nf``) instantiated as ``inv_x1`` (nf=2) and ``inv_x2``
(nf=4) through ``BagProject.make_template_db`` +
``TemplateDB.batch_layout`` into one GDS library. The driver re-reads
the GDS independently with ``gdspy`` (no BAG code); the adapter
recomputes the expected geometry from the parameters with pure integer
nanometre arithmetic and gates the run on exact rect-by-rect equality
(every rectangle, cell bbox and cell area, in integer nm), the four pin
labels, and the parameterisation scaling (width +1200 nm, +10 rects
from nf=2 to nf=4). Schematic generation, simulation, LVS/DRC,
PDK-backed MOS primitives, other templates, and any full-toolkit claim
are out of scope; see ``remaining_scope``.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from textlayout.evidence.contract import (
    EvidenceError,
    EvidenceStatus,
    QuantityEvidence,
)
from textlayout.integrations.inventory import tool_cache_roots
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact, run_subprocess

BAG_SOURCE = "https://github.com/ucb-art/BAG_framework"
BAG_LICENSE = "BSD-3-Clause"
BAG_ENV_VAR = "TEXTLAYOUT_BAG_FRAMEWORK"
BAG_CACHE_DIRNAME = "textlayout-bag-framework"

BAG_VERSION = "2.0"
BAG_COMMIT = "daf4b0aaa72f056c7b3c90a402812a07dba9b4d7"
BAG_COMMIT_DATE = "2022-12-04"
BAG_COMMIT_SUBJECT = "Merge pull request #26 from ucb-art/cell_cache_fix"
BAG_TARBALL_SHA256 = "752228274e193dada586be05f1ebf6bf03dd69e66ca3be373025d34853cbe588"
BAG_TARBALL_BYTES = 824847
SETUPTOOLS_VERSION = "80.9.0"
GDSPY_VERSION = "1.6.13"

# (layer, purpose) -> (GDS layer, datatype), from gds_layers.yaml.
LAYER_MAP: dict[tuple[str, str], tuple[int, int]] = {
    ("ndiff", "drawing"): (1, 0),
    ("pdiff", "drawing"): (2, 0),
    ("nwell", "drawing"): (3, 0),
    ("poly", "drawing"): (4, 0),
    ("metal1", "drawing"): (5, 0),
    ("contact", "drawing"): (6, 0),
    ("metal1", "pin"): (5, 1),
    ("poly", "pin"): (4, 1),
}

# The two fixed smoke cases: (cell name, template parameters).
CASES: tuple[tuple[str, dict[str, Any]], ...] = (
    ("inv_x1", {"w_n": 0.5, "w_p": 1.0, "lch": 0.18, "nf": 2}),
    ("inv_x2", {"w_n": 1.0, "w_p": 2.0, "lch": 0.18, "nf": 4}),
)
EXPECTED_LABELS: tuple[str, ...] = ("IN", "OUT", "VDD", "VSS")

INPUT_FILE = "bag_framework_smoke_input.json"
DRIVER_FILE = "bag_smoke.py"
BAG_CONFIG_FILE = "bag_config.yaml"
TECH_CONFIG_FILE = "tech_config.yaml"
GDS_LAYERS_FILE = "gds_layers.yaml"
DRIVER_RECORD_FILE = "bag_gds_read.json"
RUN_RECORD_FILE = "bag_run.json"
GDS_FILE = "bag_smoke_lib.gds"
# Exact integer-nm equality is the gate; the evidence tolerance only has
# to be positive (QuantityEvidence requires tolerance_percent > 0).
AREA_TOLERANCE_PCT = 1e-6

DRIVER_SCRIPT = '#!/usr/bin/env python3\n"""BAG 2.0 smoke driver: parameterized inverter template -> GDS via TemplateDB.\n\nRuns the real BAG template flow (BagProject -> TemplateDB -> TemplateBase\nsubclass -> GDS export) with no Cadence tool, no OpenAccess database and no\ncommercial PDK: the GDS export path (TemplateDB gds_lay_file + gdspy) is\npure Python, and the technology is BAG\'s own DummyTechInfo placeholder.\n\nGeometry spec (layout units are um; BAG resolution is 0.001 um = 1 nm, so\nevery coordinate below is an exact integer number of nanometres):\n  pitch p = lch + 0.42; total width W = nf * p\n  ndiff  (0, 0, W, h_n)            h_n = 0.4 + 0.2 * w_n\n  pdiff  (0, 2.0, W, 2.0 + h_p)    h_p = 0.4 + 0.2 * w_p\n  nwell  (-0.3, 1.7, W + 0.3, 2.3 + h_p)\n  poly[i] (i*p + 0.21, 0, i*p + 0.21 + lch, 2.0 + h_p)\n  VSS rail metal1 (0, -0.5, W, -0.1)\n  VDD rail metal1 (0, 2.1 + h_p, W, 2.5 + h_p)\n  OUT strap metal1 (W/2 - 0.2, 0, W/2 + 0.2, 2.0 + h_p)\n  contacts (per finger, per device): src/drn 0.12 x 0.2 rects on \'contact\'\n  pins: VDD/VSS/OUT on metal1, IN on poly (pin rects + labels in GDS)\n\nPyYAML >= 6 compatibility shim: BAG 2.0 calls bare yaml.load(f) in\nbag/layout/template.py (_create_gds) and the layer file needs\n!!python/tuple keys, which only FullLoader/Loader accept. The shim only\naffects this process and is documented in docs/integrations/bag-framework.md.\n"""\nfrom __future__ import annotations\n\nimport functools\nimport hashlib\nimport json\nimport os\nimport resource\nimport sys\nimport time\n\nimport yaml\n\nyaml.load = functools.partial(yaml.load, Loader=yaml.FullLoader)  # noqa: E402\n\nimport gdspy  # noqa: E402\n\n# gdspy >= 1.6.13 renamed GdsLibrary.cell_dict to .cells; BAG 2.0 still reads\n# .cell_dict in _create_gds. Alias it (same dict object, no behaviour change).\nif not hasattr(gdspy.GdsLibrary, "cell_dict"):\n    gdspy.GdsLibrary.cell_dict = property(lambda self: self.cells)  # noqa: E402\n\nfrom bag import BagProject  # noqa: E402\nfrom bag.interface.simulator import SimAccess  # noqa: E402\nfrom bag.layout.template import TemplateBase  # noqa: E402\nfrom bag.layout.util import BBox  # noqa: E402\n\nHERE = os.path.dirname(os.path.abspath(__file__))\n\n\nclass NoOpSimAccess(SimAccess):\n    """Minimal SimAccess: BAG\'s layout-only path never simulates.\n\n    BagProject requires a simulation class; the GDS smoke case performs no\n    simulation, so every method is a no-op.\n    """\n\n    def format_parameter_value(self, param_config, precision=6):\n        return ""\n\n    async def async_run_simulation(self, tb_lib, tb_cell, outputs, precision=6,\n                                   sim_tag=None):\n        return ""\n\n    async def async_load_results(self, lib, cell, hist_name, outputs, precision=6):\n        return ""\n\n\nclass InvTemplate(TemplateBase):\n    """Parameterized CMOS inverter layout template (abstract layers)."""\n\n    @classmethod\n    def get_params_info(cls):\n        return {\n            "w_n": "NMOS width in um.",\n            "w_p": "PMOS width in um.",\n            "lch": "Channel length in um.",\n            "nf": "Number of fingers.",\n        }\n\n    def get_layout_basename(self):\n        return "inv"\n\n    def draw_layout(self):\n        res = self.grid.resolution\n        w_n = float(self.params["w_n"])\n        w_p = float(self.params["w_p"])\n        lch = float(self.params["lch"])\n        nf = int(self.params["nf"])\n\n        p = lch + 0.42\n        w_tot = nf * p\n        h_n = 0.4 + 0.2 * w_n\n        h_p = 0.4 + 0.2 * w_p\n        y_p_top = 2.0 + h_p\n\n        def box(xl, yb, xr, yt):\n            return BBox(xl, yb, xr, yt, res)\n\n        self.add_rect("ndiff", box(0, 0, w_tot, h_n))\n        self.add_rect("pdiff", box(0, 2.0, w_tot, y_p_top))\n        self.add_rect("nwell", box(-0.3, 1.7, w_tot + 0.3, y_p_top + 0.3))\n        for i in range(nf):\n            x0 = i * p + 0.21\n            self.add_rect("poly", box(x0, 0, x0 + lch, y_p_top))\n            for y0 in (0.0, 2.0):\n                self.add_rect("contact", box(i * p + 0.045, y0 + 0.2,\n                                             i * p + 0.165, y0 + 0.4))\n                xd = i * p + 0.21 + lch + 0.045\n                self.add_rect("contact", box(xd, y0 + 0.2, xd + 0.12, y0 + 0.4))\n        self.add_rect("metal1", box(0, -0.5, w_tot, -0.1))\n        self.add_rect("metal1", box(0, y_p_top + 0.1, w_tot, y_p_top + 0.5))\n        self.add_rect("metal1", box(w_tot / 2 - 0.2, 0, w_tot / 2 + 0.2, y_p_top))\n\n        self.add_pin_primitive("VSS", "metal1", box(0, -0.5, w_tot, -0.1))\n        self.add_pin_primitive("VDD", "metal1",\n                               box(0, y_p_top + 0.1, w_tot, y_p_top + 0.5))\n        self.add_pin_primitive("IN", "poly", box(0.21, 0, w_tot - 0.21, y_p_top))\n        self.add_pin_primitive("OUT", "metal1",\n                               box(w_tot / 2 - 0.2, 0, w_tot / 2 + 0.2, y_p_top))\n\n\nCASES = [\n    ("inv_x1", {"w_n": 0.5, "w_p": 1.0, "lch": 0.18, "nf": 2}),\n    ("inv_x2", {"w_n": 1.0, "w_p": 2.0, "lch": 0.18, "nf": 4}),\n]\n\n\ndef read_gds(path):\n    """Independently re-read the GDS with gdspy (no BAG code involved)."""\n    import gdspy\n\n    lib = gdspy.GdsLibrary()\n    lib.read_gds(path)\n    cells = {}\n    for name, cell in lib.cell_dict.items():\n        rects = []\n        for (layer, datatype), polys in cell.get_polygons(by_spec=True).items():\n            for points in polys:\n                xs = [pt[0] for pt in points]\n                ys = [pt[1] for pt in points]\n                rects.append({\n                    "layer": int(layer),\n                    "datatype": int(datatype),\n                    "bbox_um": [min(xs), min(ys), max(xs), max(ys)],\n                    "bbox_nm": [int(round(min(xs) * 1000)), int(round(min(ys) * 1000)),\n                                int(round(max(xs) * 1000)), int(round(max(ys) * 1000))],\n                })\n        rects.sort(key=lambda r: (r["layer"], r["datatype"], r["bbox_nm"]))\n        labels = sorted({lbl.text for lbl in cell.get_labels()})\n        cells[name] = {"rects": rects, "labels": labels,\n                       "n_rects": len(rects)}\n    return cells\n\n\ndef main():\n    out_dir = os.path.abspath(sys.argv[1] if len(sys.argv) > 1\n                              else os.path.join(HERE, "out"))\n    os.makedirs(out_dir, exist_ok=True)\n    os.makedirs(os.path.join(HERE, "gen_libs"), exist_ok=True)\n    os.environ["BAG_WORK_DIR"] = HERE\n    os.environ["BAG_TEMP_DIR"] = os.path.join(HERE, "tmp")\n    os.makedirs(os.environ["BAG_TEMP_DIR"], exist_ok=True)\n\n    started = time.time()\n    import importlib.metadata\n\n    bag_version = importlib.metadata.version("bag")\n    import gdspy\n\n    prj = BagProject(bag_config_path=os.path.join(HERE, "bag_config.yaml"))\n    grid_specs = {"layers": [5], "spaces": [0.1], "widths": [0.1], "bot_dir": "x"}\n    tdb = prj.make_template_db("bag_smoke_lib", grid_specs, use_cybagoa=False,\n                               gds_lay_file=os.path.join(HERE, "gds_layers.yaml"))\n    templates = []\n    for name, params in CASES:\n        templates.append(tdb.new_template(lib_name="bag_smoke_lib", temp_name=name,\n                                          params=params, temp_cls=InvTemplate))\n    os.chdir(out_dir)\n    tdb.batch_layout(prj, templates, [name for name, _ in CASES])\n    gds_path = os.path.join(out_dir, "bag_smoke_lib.gds")\n\n    gds_bytes = os.path.getsize(gds_path)\n    with open(gds_path, "rb") as f:\n        gds_sha256 = hashlib.sha256(f.read()).hexdigest()\n    cells = read_gds(gds_path)\n    peak_rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0\n\n    record = {\n        "tool": "BAG Framework",\n        "bag_version": bag_version,\n        "gdspy_version": gdspy.__version__,\n        "cases": [{"cell": name, "params": params} for name, params in CASES],\n        "gds_file": "bag_smoke_lib.gds",\n        "gds_bytes": gds_bytes,\n        "gds_sha256": gds_sha256,\n        "cells": cells,\n        "runtime_seconds": round(time.time() - started, 3),\n        "peak_rss_mb": round(peak_rss_mb, 1),\n    }\n    with open(os.path.join(out_dir, "bag_gds_read.json"), "w") as f:\n        json.dump(record, f, indent=2, sort_keys=True)\n    print(json.dumps({"gds_bytes": gds_bytes, "gds_sha256": gds_sha256,\n                      "cells": {k: v["n_rects"] for k, v in cells.items()},\n                      "peak_rss_mb": round(peak_rss_mb, 1)}, indent=2))\n    return 0\n\n\nif __name__ == "__main__":\n    raise SystemExit(main())\n'
BAG_CONFIG_YAML = '# Minimal BAG configuration for the layout-only GDS smoke case.\n# No BAG server (no port_file), no Virtuoso database, no simulation:\n# the layout path only needs a TechInfo (DummyTechInfo via tech_config.yaml\n# without a \'class\' key) and a no-op SimAccess (bag_smoke.NoOpSimAccess).\nsocket:\n  host: "localhost"\n  # Required key: BagProject deletes it unconditionally. The file does not\n  # exist, so _get_port_number only prints a warning and no server is used.\n  port_file: "BAG_server_port.txt"\ndatabase:\n  default_lib_path: "${BAG_WORK_DIR}/gen_libs"\n  schematic:\n    exclude_libraries: []\nsimulation:\n  class: "bag_smoke.NoOpSimAccess"\ntech_config_path: "${BAG_WORK_DIR}/tech_config.yaml"\nlib_defs: "bag_libs.def"\nnew_lib_path: "BagModules"\n'
TECH_CONFIG_YAML = "# Minimal tech config for the BAG GDS smoke case.\n# No 'class' key -> bag/core.py create_tech_info() falls back to DummyTechInfo,\n# BAG's own placeholder TechInfo (resolution 0.001 um, layout unit 1e-6 m).\ntech_name: bag_smoke_dummy\n"
GDS_LAYERS_YAML = "# GDS layer/purpose mapping for the BAG smoke case.\n# Keys are (layer, purpose) tuples: BAG's _create_gds looks up\n# lay_map[tuple(rect['layer'])] and lay_map[pin.layer], so the keys must be\n# real tuples -- written here with !!python/tuple tags and loaded with\n# yaml.FullLoader by the driver's PyYAML>=6 shim (see bag_smoke.py).\nlayer_map:\n  ? !!python/tuple [ndiff, drawing]\n  : [1, 0]\n  ? !!python/tuple [pdiff, drawing]\n  : [2, 0]\n  ? !!python/tuple [nwell, drawing]\n  : [3, 0]\n  ? !!python/tuple [poly, drawing]\n  : [4, 0]\n  ? !!python/tuple [metal1, drawing]\n  : [5, 0]\n  ? !!python/tuple [contact, drawing]\n  : [6, 0]\n  ? !!python/tuple [metal1, pin]\n  : [5, 1]\n  ? !!python/tuple [poly, pin]\n  : [4, 1]\nvia_info: {}\n"


def um_to_nm(value: float) -> int:
    """Exact integer nm for the decimal um values used in the spec."""

    return int(round(value * 1000))


def expected_rects(params: dict[str, Any]) -> list[dict[str, Any]]:
    """Expected rect multiset for one inverter cell, in integer nm.

    Pure integer arithmetic from the template parameters; mirrors the
    geometry spec in the driver docstring (never reads BAG output).
    Returns rects sorted by (layer, datatype, bbox), each a dict with
    ``layer``, ``datatype`` and ``bbox_nm`` ([xl, yb, xr, yt], nm).
    """

    w_n = float(params["w_n"])
    w_p = float(params["w_p"])
    lch = float(params["lch"])
    nf = int(params["nf"])
    pitch = um_to_nm(lch) + 420
    w_tot = nf * pitch
    h_n = 400 + um_to_nm(w_n) // 5
    h_p = 400 + um_to_nm(w_p) // 5
    y_p_top = 2000 + h_p
    rects: list[dict[str, Any]] = []

    def add(layer: tuple[str, str], xl: int, yb: int, xr: int, yt: int) -> None:
        lay, datatype = LAYER_MAP[layer]
        rects.append({"layer": lay, "datatype": datatype, "bbox_nm": [xl, yb, xr, yt]})

    add(("ndiff", "drawing"), 0, 0, w_tot, h_n)
    add(("pdiff", "drawing"), 0, 2000, w_tot, y_p_top)
    add(("nwell", "drawing"), -300, 1700, w_tot + 300, y_p_top + 300)
    for i in range(nf):
        x0 = i * pitch + 210
        add(("poly", "drawing"), x0, 0, x0 + um_to_nm(lch), y_p_top)
        for y0 in (0, 2000):
            add(("contact", "drawing"), i * pitch + 45, y0 + 200, i * pitch + 165, y0 + 400)
            xd = i * pitch + 210 + um_to_nm(lch) + 45
            add(("contact", "drawing"), xd, y0 + 200, xd + 120, y0 + 400)
    add(("metal1", "drawing"), 0, -500, w_tot, -100)
    add(("metal1", "drawing"), 0, y_p_top + 100, w_tot, y_p_top + 500)
    add(("metal1", "drawing"), w_tot // 2 - 200, 0, w_tot // 2 + 200, y_p_top)
    # Pin rects (BagLayout.add_pin draws them on the (layer, 'pin') purpose).
    add(("metal1", "pin"), 0, -500, w_tot, -100)
    add(("metal1", "pin"), 0, y_p_top + 100, w_tot, y_p_top + 500)
    add(("poly", "pin"), 210, 0, w_tot - 210, y_p_top)
    add(("metal1", "pin"), w_tot // 2 - 200, 0, w_tot // 2 + 200, y_p_top)
    rects.sort(key=lambda r: (r["layer"], r["datatype"], r["bbox_nm"]))
    return rects


def expected_bbox(params: dict[str, Any]) -> list[int]:
    """Expected cell bbox [xl, yb, xr, yt] in integer nm."""

    lch = float(params["lch"])
    w_p = float(params["w_p"])
    nf = int(params["nf"])
    w_tot = nf * (um_to_nm(lch) + 420)
    h_p = 400 + um_to_nm(w_p) // 5
    return [-300, -500, w_tot + 300, 2000 + h_p + 500]


def expected_area_um2(params: dict[str, Any]) -> float:
    """Expected cell area in um^2, from the integer-nm bbox."""

    bbox = expected_bbox(params)
    return (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]) / 1e6


@dataclass(frozen=True, slots=True)
class BagCellRead:
    """One cell as independently re-read from the GDS by the driver."""

    n_rects: int
    labels: tuple[str, ...]
    rects: tuple[dict[str, Any], ...]
    bbox_nm: tuple[int, int, int, int]
    area_um2: float


@dataclass(frozen=True, slots=True)
class BagDriverAnalysis:
    """Strict reading of a ``bag_gds_read.json`` produced by the driver."""

    bag_version: str
    gdspy_version: str
    gds_bytes: int
    gds_sha256: str
    cells: dict[str, BagCellRead]
    runtime_seconds: float
    peak_rss_mb: float


def _rect_key(rect: dict[str, Any]) -> tuple[int, int, tuple[int, ...]]:
    return (
        int(rect["layer"]),
        int(rect["datatype"]),
        tuple(int(v) for v in rect["bbox_nm"]),
    )


def parse_driver_record(data: Any) -> BagDriverAnalysis:
    """Parse and validate the driver's GDS re-read record."""

    if not isinstance(data, dict):
        raise ValueError("bag driver record is not a JSON object")
    try:
        bag_version = str(data["bag_version"])
        gdspy_version = str(data["gdspy_version"])
        gds_bytes = int(data["gds_bytes"])
        gds_sha256 = str(data["gds_sha256"])
        raw_cells = data["cells"]
        runtime_seconds = float(data["runtime_seconds"])
        peak_rss_mb = float(data["peak_rss_mb"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"bag driver record is missing fields: {exc}") from exc
    if not isinstance(raw_cells, dict) or not raw_cells:
        raise ValueError("bag driver record has no cells")
    if len(gds_sha256) != 64 or not re.fullmatch(r"[0-9a-f]{64}", gds_sha256):
        raise ValueError("bag driver record has a malformed gds sha256")
    cells: dict[str, BagCellRead] = {}
    for name, raw in raw_cells.items():
        if not isinstance(raw, dict):
            raise ValueError(f"bag driver record cell {name!r} is not an object")
        try:
            raw_rects = raw["rects"]
            labels = tuple(str(v) for v in raw["labels"])
            n_rects = int(raw["n_rects"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"bag driver record cell {name!r} is malformed: {exc}") from exc
        if not isinstance(raw_rects, list):
            raise ValueError(f"bag driver record cell {name!r} has no rect list")
        rects: list[dict[str, Any]] = []
        for rect in raw_rects:
            if not isinstance(rect, dict):
                raise ValueError(f"bag driver record cell {name!r} has a bad rect")
            try:
                bbox = [int(v) for v in rect["bbox_nm"]]
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(
                    f"bag driver record cell {name!r} has a bad rect bbox: {exc}"
                ) from exc
            if len(bbox) != 4:
                raise ValueError(f"bag driver record cell {name!r} has a bad rect bbox")
            try:
                rects.append(
                    {
                        "layer": int(rect["layer"]),
                        "datatype": int(rect["datatype"]),
                        "bbox_nm": bbox,
                    }
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"bag driver record cell {name!r} has a bad rect: {exc}") from exc
        rects.sort(key=lambda r: (r["layer"], r["datatype"], r["bbox_nm"]))
        if len(rects) != n_rects:
            raise ValueError(
                f"bag driver record cell {name!r} rect count mismatch: "
                f"listed {n_rects}, parsed {len(rects)}"
            )
        xs = [r["bbox_nm"][0] for r in rects]
        ys = [r["bbox_nm"][1] for r in rects]
        xe = [r["bbox_nm"][2] for r in rects]
        ye = [r["bbox_nm"][3] for r in rects]
        bbox_nm = (min(xs), min(ys), max(xe), max(ye))
        area_um2 = (bbox_nm[2] - bbox_nm[0]) * (bbox_nm[3] - bbox_nm[1]) / 1e6
        cells[str(name)] = BagCellRead(
            n_rects=n_rects,
            labels=labels,
            rects=tuple(rects),
            bbox_nm=bbox_nm,
            area_um2=area_um2,
        )
    return BagDriverAnalysis(
        bag_version=bag_version,
        gdspy_version=gdspy_version,
        gds_bytes=gds_bytes,
        gds_sha256=gds_sha256,
        cells=cells,
        runtime_seconds=runtime_seconds,
        peak_rss_mb=peak_rss_mb,
    )


def gate_results(analysis: BagDriverAnalysis) -> dict[str, bool]:
    """The 13 gates for the fixed two-cell inverter GDS probe."""

    gates: dict[str, bool] = {
        "returncode_is_0": True,  # set by the caller from the real return code
        "driver_run_ok": (
            analysis.bag_version == BAG_VERSION and analysis.gdspy_version == GDSPY_VERSION
        ),
        "gds_exists_nonempty": analysis.gds_bytes > 0,
        "bag_version_is_2_0": analysis.bag_version == BAG_VERSION,
    }
    for cell_name, params in CASES:
        cell = analysis.cells.get(cell_name)
        exp_rects = expected_rects(dict(params))
        exp_bbox = expected_bbox(dict(params))
        exp_area = expected_area_um2(dict(params))
        prefix = cell_name
        if cell is None:
            gates[f"{prefix}_rects_exact"] = False
            gates[f"{prefix}_bbox_exact"] = False
            gates[f"{prefix}_area_exact"] = False
            gates[f"{prefix}_labels"] = False
            continue
        got_rects = [
            {"layer": r["layer"], "datatype": r["datatype"], "bbox_nm": r["bbox_nm"]}
            for r in cell.rects
        ]
        gates[f"{prefix}_rects_exact"] = got_rects == exp_rects
        gates[f"{prefix}_bbox_exact"] = list(cell.bbox_nm) == exp_bbox
        gates[f"{prefix}_area_exact"] = math.isclose(
            cell.area_um2, exp_area, rel_tol=1e-9, abs_tol=1e-12
        )
        gates[f"{prefix}_labels"] = list(cell.labels) == list(EXPECTED_LABELS)
    first = analysis.cells.get(CASES[0][0])
    second = analysis.cells.get(CASES[1][0])
    if first is None or second is None:
        gates["parameterization_scales_with_nf"] = False
    else:
        gates["parameterization_scales_with_nf"] = (second.bbox_nm[2] - second.bbox_nm[0]) - (
            first.bbox_nm[2] - first.bbox_nm[0]
        ) == 1200 and second.n_rects - first.n_rects == 10
    return gates


class BagCaseParams(BaseModel):
    """Template parameters for one fixed smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    w_n: float = Field(gt=0)
    w_p: float = Field(gt=0)
    lch: float = Field(gt=0)
    nf: int = Field(ge=1)


class BagCase(BaseModel):
    """One fixed smoke case: cell name + template parameters."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    cell: str = Field(min_length=1)
    params: BagCaseParams


class BagFrameworkInput(BaseModel):
    """Explicit inputs for the fixed two-cell inverter GDS probe."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    bag_version: str = Field(default=BAG_VERSION, pattern=r"^2\.0$")
    bag_commit: str = Field(default=BAG_COMMIT, min_length=40, max_length=40)
    tarball_sha256: str = Field(default=BAG_TARBALL_SHA256, min_length=64, max_length=64)
    gdspy_version: str = Field(default=GDSPY_VERSION, pattern=r"^1\.6\.13$")
    setuptools_version: str = Field(default=SETUPTOOLS_VERSION, pattern=r"^80\.9\.0$")
    cases: list[BagCase] = Field(
        default=[BagCase(cell=name, params=BagCaseParams(**params)) for name, params in CASES]
    )


class BagRect(BaseModel):
    """One GDS rectangle as recorded in the run record."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    layer: int = Field(ge=0)
    datatype: int = Field(ge=0)
    bbox_nm: list[int] = Field(min_length=4, max_length=4)


class BagCellAssessment(BaseModel):
    """One cell's recorded GDS geometry, as assessed."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    n_rects: int = Field(ge=0)
    bbox_nm: list[int] = Field(min_length=4, max_length=4)
    area_um2: float = Field(ge=0.0)
    labels: list[str]
    rects: list[BagRect]


class BagFrameworkRunAssessment(BaseModel):
    """Strict reading of a ``bag_run.json`` produced by this adapter."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.bag-framework-run\.v1$",
    )
    bag_version: str = Field(pattern=r"^2\.0$")
    gdspy_version: str = Field(pattern=r"^1\.6\.13$")
    cases: list[BagCase]
    cells: dict[str, BagCellAssessment]
    gds_bytes: int = Field(ge=0)
    gds_sha256: str = Field(min_length=64, max_length=64)
    return_code: int
    solver_success: bool
    gate_results: dict[str, bool]
    all_gates_pass: bool


def default_input() -> BagFrameworkInput:
    """The one predeclared smoke case, from the module-level truth."""

    return BagFrameworkInput()


def assess_bag_framework_run(run: dict[str, Any]) -> BagFrameworkRunAssessment:
    """Judge a run record against the predeclared probe truth.

    Every gate is recomputed from the record's own numbers; a tampered
    record assesses as failed, never as passed. The recorded rects are
    compared against the integer-nm geometry recomputed from the
    recorded case parameters, and the recorded bbox/area are recomputed
    from the recorded rects, so a tampered number cannot pass.
    """

    try:
        gate_results_record = run["gate_results"]
        raw = BagFrameworkRunAssessment.model_validate(
            {
                "schema": run["schema"],
                "bag_version": run["bag_version"],
                "gdspy_version": run["gdspy_version"],
                "cases": run["cases"],
                "cells": run["cells"],
                "gds_bytes": run["gds_bytes"],
                "gds_sha256": run["gds_sha256"],
                "return_code": run["return_code"],
                "solver_success": run["solver_success"],
                "gate_results": dict(gate_results_record),
                "all_gates_pass": run["all_gates_pass"],
            }
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"bag run record is missing or invalid: {exc}") from exc
    recomputed: dict[str, bool] = {
        "returncode_is_0": raw.return_code == 0,
        "driver_run_ok": (raw.bag_version == BAG_VERSION and raw.gdspy_version == GDSPY_VERSION),
        "gds_exists_nonempty": raw.gds_bytes > 0,
        "bag_version_is_2_0": raw.bag_version == BAG_VERSION,
    }
    cases = {case.cell: case.params for case in raw.cases}
    for cell_name, params in CASES:
        recorded = raw.cells.get(cell_name)
        exp_rects = expected_rects(
            {
                "w_n": params["w_n"],
                "w_p": params["w_p"],
                "lch": params["lch"],
                "nf": params["nf"],
            }
        )
        exp_bbox = expected_bbox(dict(params))
        exp_area = expected_area_um2(dict(params))
        if recorded is None:
            recomputed[f"{cell_name}_rects_exact"] = False
            recomputed[f"{cell_name}_bbox_exact"] = False
            recomputed[f"{cell_name}_area_exact"] = False
            recomputed[f"{cell_name}_labels"] = False
            continue
        got_rects = [
            {"layer": r.layer, "datatype": r.datatype, "bbox_nm": r.bbox_nm} for r in recorded.rects
        ]
        got_rects.sort(key=lambda r: (r["layer"], r["datatype"], r["bbox_nm"]))
        recomputed[f"{cell_name}_rects_exact"] = got_rects == exp_rects
        # Recompute the bbox from the recorded rects (not from the record).
        xs = [r.bbox_nm[0] for r in recorded.rects]
        ys = [r.bbox_nm[1] for r in recorded.rects]
        xe = [r.bbox_nm[2] for r in recorded.rects]
        ye = [r.bbox_nm[3] for r in recorded.rects]
        bbox_from_rects = [min(xs), min(ys), max(xe), max(ye)]
        recomputed[f"{cell_name}_bbox_exact"] = (
            bbox_from_rects == exp_bbox and recorded.bbox_nm == exp_bbox
        )
        area_from_rects = (
            (bbox_from_rects[2] - bbox_from_rects[0])
            * (bbox_from_rects[3] - bbox_from_rects[1])
            / 1e6
        )
        recomputed[f"{cell_name}_area_exact"] = math.isclose(
            area_from_rects, exp_area, rel_tol=1e-9, abs_tol=1e-12
        ) and math.isclose(recorded.area_um2, exp_area, rel_tol=1e-9, abs_tol=1e-12)
        recomputed[f"{cell_name}_labels"] = recorded.labels == list(EXPECTED_LABELS)
    first = raw.cells.get(CASES[0][0])
    second = raw.cells.get(CASES[1][0])
    if first is None or second is None:
        recomputed["parameterization_scales_with_nf"] = False
    else:
        recomputed["parameterization_scales_with_nf"] = (second.bbox_nm[2] - second.bbox_nm[0]) - (
            first.bbox_nm[2] - first.bbox_nm[0]
        ) == 1200 and second.n_rects - first.n_rects == 10
    entries_agree = all(gate_results_record.get(key) == value for key, value in recomputed.items())
    truth_ok = (
        raw.bag_version == BAG_VERSION
        and raw.gdspy_version == GDSPY_VERSION
        and raw.return_code == 0
        and raw.solver_success is True
        and raw.solver_success == (raw.return_code == 0)
        and {case.cell for case in raw.cases} == {name for name, _ in CASES}
        and set(raw.cells) == {name for name, _ in CASES}
        and cases == {name: BagCaseParams(**params) for name, params in CASES}
    )
    passes = bool(raw.all_gates_pass and truth_ok and entries_agree and all(recomputed.values()))
    return BagFrameworkRunAssessment.model_validate(
        {
            "schema": run["schema"],
            "bag_version": raw.bag_version,
            "gdspy_version": raw.gdspy_version,
            "cases": [case.model_dump() for case in raw.cases],
            "cells": {name: cell.model_dump() for name, cell in raw.cells.items()},
            "gds_bytes": raw.gds_bytes,
            "gds_sha256": raw.gds_sha256,
            "return_code": raw.return_code,
            "solver_success": raw.solver_success,
            "gate_results": dict(recomputed),
            "all_gates_pass": passes,
        }
    )


def _prefix_from_bag_smoke(bag_smoke: Path) -> Path | None:
    """Map a ``bag-smoke`` path to the install prefix, or None.

    Layout is ``$PREFIX/bin/bag-smoke`` (the install script's launcher);
    anything else is not our install.
    """

    absolute = bag_smoke.absolute()
    if len(absolute.parts) >= 2 and absolute.parts[-2] == "bin":
        return Path(*absolute.parts[:-2])
    return None


def _locate_prefix_from_value(value: str | None) -> Path | None:
    """Resolve one explicit/env-var value to an install prefix."""

    if not value:
        return None
    candidate = Path(value).expanduser()
    if candidate.is_dir():
        if (candidate / "venv" / "bin" / "python").is_file() and (
            candidate / "bin" / "bag-smoke"
        ).is_file():
            return candidate.absolute()
        return None
    if candidate.is_file():
        if candidate.name == "bag-smoke":
            return _prefix_from_bag_smoke(candidate)
        if candidate.name == "python":
            venv_bin = candidate.parent
            if venv_bin.name == "bin" and venv_bin.parent.name == "venv":
                return venv_bin.parent.parent.absolute()
        return None
    resolved = shutil.which(value)
    if resolved:
        return _prefix_from_bag_smoke(Path(resolved))
    return None


def _locate_bag_framework(explicit: str | None = None) -> Path | None:
    """Locate the isolated BAG Framework prefix without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_BAG_FRAMEWORK`` (a prefix directory,
    the ``bag-smoke`` launcher or the venv ``python``, or a ``PATH``
    name), ``bag-smoke`` on ``PATH``, then the repository ``.tools``
    tree and every ``$HOME/.cache/textlayout-*`` directory. The path is
    made absolute WITHOUT resolving symlinks (the #056 lesson).
    """

    for value in (
        explicit,
        os.environ.get(BAG_ENV_VAR) if explicit is None else None,
    ):
        prefix = _locate_prefix_from_value(value)
        if prefix is not None:
            return prefix
        if value:
            return None
    resolved = shutil.which("bag-smoke")
    if resolved:
        prefix = _prefix_from_bag_smoke(Path(resolved))
        if prefix is not None:
            return prefix
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for candidate in sorted(root.glob("bin/bag-smoke")):
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    prefix = _prefix_from_bag_smoke(candidate)
                    if prefix is not None:
                        return prefix
            except OSError:
                continue
    return None


def discover_bag_framework(explicit: str | None = None) -> str | None:
    """Return the discovered install prefix, or ``None``.

    Discovery never installs, downloads, or executes a generator workload.
    """

    try:
        prefix = _locate_bag_framework(explicit)
    except (OSError, ValueError):
        return None
    return str(prefix) if prefix is not None else None


def _venv_python(prefix: Path) -> Path | None:
    """The isolated venv interpreter for one prefix, or None."""

    candidate = prefix / "venv" / "bin" / "python"
    return candidate if candidate.is_file() else None


def _venv_package_version(python: Path, package: str) -> str | None:
    """Version of ``package`` in the venv, via importlib.metadata, or None."""

    try:
        completed = subprocess.run(
            [
                str(python),
                "-c",
                f"import importlib.metadata; print(importlib.metadata.version({package!r}))",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    version = (completed.stdout or "").strip()
    return version or None


def bag_framework_version(explicit: str | None = None) -> str | None:
    """Version string reported by the isolated venv's package, or None."""

    prefix = _locate_bag_framework(explicit)
    if prefix is None:
        return None
    python = _venv_python(prefix)
    if python is None:
        return None
    return _venv_package_version(python, "bag")


def bag_framework_available(explicit: str | None = None) -> bool:
    """True only when the pinned BAG Framework venv is discoverable."""

    if discover_bag_framework(explicit) is None:
        return False
    return bag_framework_version(explicit) == BAG_VERSION


@contextmanager
def _bag_env(prefix: Path) -> Iterator[None]:
    """Point HOME at the isolated prefix home for the driver, then restore.

    BAG writes its temp dirs under ``BAG_TEMP_DIR`` (set by the driver to
    the probe output dir) and its ``gen_libs`` under ``BAG_WORK_DIR``
    (also the probe output dir); HOME is redirected so nothing lands in
    the user's real home. ``run_subprocess`` takes no ``env``, so the
    variable is set on the process environment around the call and
    restored after (the xschem precedent).
    """

    old_home = os.environ.get("HOME")
    bag_home = prefix / "bag-home"
    bag_home.mkdir(parents=True, exist_ok=True)
    os.environ["HOME"] = str(bag_home)
    try:
        yield
    finally:
        if old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = old_home


class BagFrameworkAdapter:
    """Typed adapter for the pinned BAG Framework install."""

    name = "bag_framework"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_bag_framework(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return bag_framework_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed two-cell inverter GDS probe inputs; no BAG run here.

        ``spec``/``geometry``/``technology`` are accepted for protocol
        conformance only: the bounded scope is one fixed probe, so they do
        not alter the prepared inputs. ``output_dir`` must not exist yet;
        the preparation contract never reuses an existing directory.
        """

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="bag_framework",
                readiness_level=0,
                reason=f"bag probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="bag_framework",
                readiness_level=0,
                reason=f"bag probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / INPUT_FILE
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        (out / DRIVER_FILE).write_text(DRIVER_SCRIPT, encoding="utf-8")
        (out / BAG_CONFIG_FILE).write_text(BAG_CONFIG_YAML, encoding="utf-8")
        (out / TECH_CONFIG_FILE).write_text(TECH_CONFIG_YAML, encoding="utf-8")
        (out / GDS_LAYERS_FILE).write_text(GDS_LAYERS_YAML, encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="bag_framework",
            readiness_level=2,
            reason="bag inverter GDS probe input prepared; no BAG run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "driver": str(out / DRIVER_FILE),
                "bag_config": str(out / BAG_CONFIG_FILE),
                "tech_config": str(out / TECH_CONFIG_FILE),
                "gds_layers": str(out / GDS_LAYERS_FILE),
            },
            warnings=(
                "Prepared inputs are not solver evidence.",
                "Runtime identity is NOT_VERIFIED until execution.",
            ),
        )

    def execute(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        """Run the pinned BAG Framework template probe on the prepared inputs."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="bag_framework",
                readiness_level=prepared.readiness_level,
                reason="Prepared bag run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir).resolve()
        artifacts = dict(prepared.artifacts)
        input_path = Path(artifacts.get("input", out / INPUT_FILE))
        if not input_path.is_file():
            input_path = out / INPUT_FILE
        try:
            BagFrameworkInput.model_validate_json(input_path.read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="bag_framework",
                readiness_level=prepared.readiness_level,
                reason=f"bag probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        artifacts["input"] = str(input_path.resolve())
        prefix = _locate_bag_framework(executable)
        if prefix is None:
            return SimulationResult(
                status="skipped",
                solver="bag_framework",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned BAG Framework 2.0 is not installed; returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        python = _venv_python(prefix)
        if python is None or bag_framework_version(executable) != BAG_VERSION:
            return SimulationResult(
                status="skipped",
                solver="bag_framework",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned BAG Framework 2.0 venv is not usable; returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        gdspy_version = _venv_package_version(python, "gdspy")
        if gdspy_version != GDSPY_VERSION:
            return SimulationResult(
                status="skipped",
                solver="bag_framework",
                readiness_level=prepared.readiness_level,
                reason=(
                    f"pinned gdspy {GDSPY_VERSION} is not installed in the BAG "
                    f"venv (found {gdspy_version!r}); "
                    "returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        driver_path = out / DRIVER_FILE
        if not driver_path.is_file():
            driver_path.write_text(DRIVER_SCRIPT, encoding="utf-8")
        for name in (BAG_CONFIG_FILE, TECH_CONFIG_FILE, GDS_LAYERS_FILE):
            if not (out / name).is_file():
                (out / name).write_text(
                    {
                        BAG_CONFIG_FILE: BAG_CONFIG_YAML,
                        TECH_CONFIG_FILE: TECH_CONFIG_YAML,
                        GDS_LAYERS_FILE: GDS_LAYERS_YAML,
                    }[name],
                    encoding="utf-8",
                )
        artifacts["driver"] = str(driver_path.resolve())
        artifacts["bag_config"] = str((out / BAG_CONFIG_FILE).resolve())
        artifacts["tech_config"] = str((out / TECH_CONFIG_FILE).resolve())
        artifacts["gds_layers"] = str((out / GDS_LAYERS_FILE).resolve())
        stdout_path = out / "bag_framework.stdout.txt"
        stderr_path = out / "bag_framework.stderr.txt"
        record_path = out / RUN_RECORD_FILE
        driver_record_path = out / DRIVER_RECORD_FILE
        gds_path = out / GDS_FILE
        # A re-run must never inherit the previous run's output.
        for stale in (stdout_path, stderr_path, record_path, driver_record_path):
            try:
                stale.unlink()
            except FileNotFoundError:
                pass
        if gds_path.is_file():
            gds_path.unlink()
        started = time.perf_counter()
        command = (str(python), DRIVER_FILE, ".")
        try:
            with _bag_env(prefix):
                execution = run_subprocess(
                    list(command),
                    cwd=out,
                    timeout_seconds=timeout_seconds,
                    log_prefix="bag_framework",
                )
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="bag_framework",
                readiness_level=prepared.readiness_level,
                reason="bag timed out; partial output retained in logs.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=command,
            )
        runtime = time.perf_counter() - started
        artifacts["stdout"] = str(execution.stdout_path)
        artifacts["stderr"] = str(execution.stderr_path)
        if execution.returncode != 0:
            return SimulationResult(
                status="failed",
                solver="bag_framework",
                readiness_level=prepared.readiness_level,
                reason=(
                    "bag driver exited with return code "
                    f"{execution.returncode}; see bag_framework.stdout.txt / "
                    "bag_framework.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=BAG_VERSION,
            )
        try:
            require_artifact(driver_record_path, "bag driver record")
            driver_data = json.loads(driver_record_path.read_bytes())
            analysis = parse_driver_record(driver_data)
            require_artifact(gds_path, "bag GDS output")
            gds_bytes = gds_path.stat().st_size
            if gds_bytes != analysis.gds_bytes:
                raise ValueError(
                    "bag GDS byte size disagrees with the driver record: "
                    f"{gds_bytes} vs {analysis.gds_bytes}"
                )
            gds_sha256 = hashlib.sha256(gds_path.read_bytes()).hexdigest()
            if gds_sha256 != analysis.gds_sha256:
                raise ValueError("bag GDS sha256 disagrees with the driver record")
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="bag_framework",
                readiness_level=prepared.readiness_level,
                reason=f"bag output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=BAG_VERSION,
            )
        gates = gate_results(analysis)
        gates["returncode_is_0"] = execution.returncode == 0
        all_pass = all(gates.values())
        first_params = dict(CASES[0][1])
        first_cell = analysis.cells[CASES[0][0]]
        record = {
            "schema": "textlayout.bag-framework-run.v1",
            "bag_version": analysis.bag_version,
            "gdspy_version": analysis.gdspy_version,
            "cases": [{"cell": name, "params": dict(params)} for name, params in CASES],
            "cells": {
                name: {
                    "n_rects": cell.n_rects,
                    "bbox_nm": list(cell.bbox_nm),
                    "area_um2": cell.area_um2,
                    "labels": list(cell.labels),
                    "rects": [
                        {
                            "layer": r["layer"],
                            "datatype": r["datatype"],
                            "bbox_nm": list(r["bbox_nm"]),
                        }
                        for r in cell.rects
                    ],
                }
                for name, cell in analysis.cells.items()
            },
            "gds_bytes": gds_bytes,
            "gds_sha256": gds_sha256,
            "return_code": execution.returncode,
            "solver_success": execution.returncode == 0,
            "gate_results": gates,
            "all_gates_pass": all_pass,
        }
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        artifacts["run_record"] = str(record_path)
        artifacts["driver_record"] = str(driver_record_path)
        artifacts["gds"] = str(gds_path)
        quantities: dict[str, Any] = {
            "inv_x1_area_um2": first_cell.area_um2,
            "inv_x1_area_expected_um2": expected_area_um2(first_params),
            "inv_x1_n_rects": first_cell.n_rects,
            "inv_x2_n_rects": analysis.cells[CASES[1][0]].n_rects,
            "inv_x2_area_um2": analysis.cells[CASES[1][0]].area_um2,
            "gds_bytes": gds_bytes,
            "gds_sha256": gds_sha256,
            "peak_rss_mb": analysis.peak_rss_mb,
            "all_gates_pass": all_pass,
        }
        return SimulationResult(
            status="executed",
            solver="bag_framework",
            readiness_level=4 if all_pass else 3,
            reason=(
                "BAG Framework 2.0 inverter template probe executed; "
                f"inv_x1 {first_cell.n_rects} rects, area "
                f"{first_cell.area_um2:.6g} um^2, inv_x2 "
                f"{analysis.cells[CASES[1][0]].n_rects} rects, area "
                f"{analysis.cells[CASES[1][0]].area_um2:.6g} um^2, GDS "
                f"{gds_bytes} bytes."
                if all_pass
                else "BAG Framework 2.0 inverter template probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                float(first_cell.area_um2),
                float(expected_area_um2(first_params)),
                AREA_TOLERANCE_PCT,
                "inv_x1 cell area from the independently re-read GDS vs the hand-computed template geometry",
            ),
            warnings=(
                (
                    "BAG Framework is a template-driven analog generator; "
                    "the probe covers the two-cell inverter GDS probe only, "
                    "not schematic generation, simulation, LVS/DRC, "
                    "PDK-backed MOS primitives, or the full toolkit."
                ),
            ),
            command=execution.command,
            return_code=execution.returncode,
            runtime_seconds=runtime,
            solver_version=f"BAG Framework {BAG_VERSION}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> BagFrameworkRunAssessment:
        """Read a ``bag_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"bag run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise TypeError("bag run record is not a JSON object")
        return assess_bag_framework_run(record)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        """Build the shared-contract record for one extracted quantity."""

        quantities = result.extracted_quantities
        extracted = quantities.get("inv_x1_area_um2")
        target = quantities.get("inv_x1_area_expected_um2")
        if (
            isinstance(extracted, (int, float))
            and isinstance(target, (int, float))
            and math.isfinite(extracted)
            and target != 0
        ):
            error_pct: float | None = abs(float(extracted) - float(target)) / float(target) * 100.0
        else:
            error_pct = None
        return QuantityEvidence(
            quantity=(
                "inv_x1 cell area from the independently re-read GDS vs the "
                "hand-computed template geometry"
            ),
            target_value=(float(target) if isinstance(target, (int, float)) else None),
            target_unit="um^2",
            extracted_value=(float(extracted) if isinstance(extracted, (int, float)) else None),
            extracted_unit="um^2",
            error_percent=error_pct,
            tolerance_percent=AREA_TOLERANCE_PCT,
            status=status,
            solver=f"BAG Framework {BAG_VERSION}",
            command=" ".join(result.command) if result.command else None,
            input_files=([result.artifacts["driver"]] if "driver" in result.artifacts else []),
            output_files=([result.artifacts["gds"]] if "gds" in result.artifacts else []),
            parser="textlayout.solvers.bag_framework_adapter.BagFrameworkAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim."""

        if result.solver != "bag_framework" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        try:
            self._quantity_evidence(result, EvidenceStatus.PHYSICS_VERIFIED)
        except (EvidenceError, ValidationError):
            return False
        return True

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary."""

        if result.status == "skipped":
            status = EvidenceStatus.SKIPPED_SOLVER_ABSENT
        elif result.status == "prepared":
            status = EvidenceStatus.SIMULATION_INPUT_PREPARED
        elif result.status == "failed":
            status = EvidenceStatus.FAILED
        elif self.verify(result):
            status = EvidenceStatus.PHYSICS_VERIFIED
        elif result.status == "executed":
            status = EvidenceStatus.SIMULATION_INVALID
        else:
            status = EvidenceStatus.FAILED
        quantity_evidence = None
        if status is EvidenceStatus.PHYSICS_VERIFIED:
            quantity_evidence = self._quantity_evidence(result, status).model_dump(mode="json")
        return {
            "schema": "textlayout.bag-framework-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "bag_framework",
            "required_bag_version": BAG_VERSION,
            "bag_version": BAG_VERSION,
            "bag_commit": BAG_COMMIT,
            "tarball_sha256": BAG_TARBALL_SHA256,
            "source_pin": BAG_COMMIT,
            "quantity": (
                "inv_x1 cell area from the independently re-read GDS vs the "
                "hand-computed template geometry, with the per-cell rect "
                "multisets, bboxes, labels and parameterisation scaling vs "
                "the predeclared probe truth"
            ),
            "gates": {
                "area_max_rel_error_pct": AREA_TOLERANCE_PCT,
            },
            "status": status.value,
            "parser": "textlayout.solvers.bag_framework_adapter.BagFrameworkAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "AREA_TOLERANCE_PCT",
    "BAG_CACHE_DIRNAME",
    "BAG_COMMIT",
    "BAG_COMMIT_DATE",
    "BAG_COMMIT_SUBJECT",
    "BAG_CONFIG_FILE",
    "BAG_CONFIG_YAML",
    "BAG_ENV_VAR",
    "BAG_LICENSE",
    "BAG_SOURCE",
    "BAG_TARBALL_BYTES",
    "BAG_TARBALL_SHA256",
    "BAG_VERSION",
    "CASES",
    "DRIVER_FILE",
    "DRIVER_RECORD_FILE",
    "DRIVER_SCRIPT",
    "EXPECTED_LABELS",
    "GDS_FILE",
    "GDS_LAYERS_FILE",
    "GDS_LAYERS_YAML",
    "GDSPY_VERSION",
    "INPUT_FILE",
    "LAYER_MAP",
    "RUN_RECORD_FILE",
    "SETUPTOOLS_VERSION",
    "TECH_CONFIG_FILE",
    "TECH_CONFIG_YAML",
    "BagCase",
    "BagCaseParams",
    "BagCellAssessment",
    "BagCellRead",
    "BagDriverAnalysis",
    "BagFrameworkAdapter",
    "BagFrameworkInput",
    "BagFrameworkRunAssessment",
    "BagRect",
    "assess_bag_framework_run",
    "bag_framework_available",
    "bag_framework_version",
    "default_input",
    "discover_bag_framework",
    "expected_area_um2",
    "expected_bbox",
    "expected_rects",
    "gate_results",
    "parse_driver_record",
    "um_to_nm",
]
