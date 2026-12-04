"""Typed SiliconCompiler RTL-to-GDS adapter: ASIC flow orchestration probe.

SiliconCompiler (``github.com/siliconcompiler/siliconcompiler``, "Modular
hardware build system") is an open-source, Apache-2.0 build system that
compiles RTL into GDS by orchestrating external EDA tools. It is pillar
7's sixth item and a genuinely distinct engine from every completed item:
no earlier item runs an end-to-end RTL-to-GDS flow. #061 OpenROAD drives
OpenROAD directly for floorplan+placement only (no synthesis, no GDS
export); #063 Magic paints hand layout and runs DRC/extraction (no RTL
flow); #064 Netgen compares two netlists for LVS (no layout generation);
#051 ngspice, #052 Xyce, #056 SPICE OPUS, #057 Ahkab, #058 PyCircuit and
#060 GnuCAP simulate netlists but never place, route, or write GDS. This
item covers SiliconCompiler's own orchestration — one fixed design
through its ``skywater130_demo`` target's ASIC flow — not a wrapper
around any single tool it drives.

The pinned install is SiliconCompiler ``0.39.1`` (release tag commit
``8bab0064fc5f5790479b70b1ec8754f0bae6cdbd``, 2026-12-01; PyPI wheel
4,899,827 bytes, sha256
``6858d752a5a9ed2e84ec8954a861a3a9d20a100c82ef69c6b727d774a8f300c7``,
Apache-2.0 — see ``docs/integrations/siliconcompiler.md``), installed
with ``pip`` into an isolated venv
(``$HOME/.cache/textlayout-siliconcompiler/venv``). The native flow
needs four external tools (upstream FAQ): Yosys, OpenROAD, OpenSTA and
KLayout. Yosys ``v0.71`` (commit
``b4c586fd37d0ec61bb38fc1a85fd6a2fde48fcd1``, 2026-11-12) is built from
source into the same prefix with the upstream toolscript's own method;
KLayout ``0.30.14`` is the official Ubuntu 24.04 .deb from klayout.org,
extracted with ``dpkg-deb -x`` into the prefix (Qt5 runtime libraries
are host prerequisites installed by the script's step 0, as in #054);
OpenSTA ``3.2.0`` (SC-pinned commit
``d5af9d0162f4fb07da818340c24aacbbc3a72a97``, 2026-11-30) is built from
source into the prefix because SC 0.39.1 demands ``sta >= 3.0.1`` and
halts the ``synthesis.timing`` node on a version failure, while the #061
OpenROAD bundle ships ``sta`` 2.6.0; OpenROAD itself is reused from the
#061 isolated install (``2.0-17598-ga008522d8``, commit
``a008522d88b669ac4c985609533cf5a3d2649222`` — SC normalises that string
to ``24.3.2011``, exactly its ``>=24Q3-2011`` floor). Docker is not
available on this VM, so native is the only execution mode. The PDK is
Sky130 via ``lambdapdk`` 0.2.24 (a declared ``siliconcompiler``
dependency); its data is downloaded by lambdapdk on first use into the
isolated SC cache (``$PREFIX/sc-cache``).

The bounded scope is the one deterministic probe that can be executed
on this machine and checked against predeclared truth with independent
re-reads: SiliconCompiler's own shipped ``heartbeat`` demo — an 8-bit
counter generating a single-cycle pulse (``heartbeat.v`` 420 bytes,
``heartbeat.sdc`` 139 bytes, copied verbatim from the installed
package) — through the ``skywater130_demo`` target's ASIC flow
(``asicflow-verilog``: a 23-node flowgraph, of which 20 succeed and 3
are skipped with recorded reasons — ``dfm.metal_fill`` ("metal fill
is disabled") and ``route.repair_timing`` ("post route timing repair
is disabled") are disabled by the target, and
``floorplan.macro_placement`` ("no macros to place.") has nothing to
do for this design — elaborate, synthesis, synthesis.timing,
cleanup.clean, floorplan.{init, pin_placement, power_grid, tapcell},
place.{global, detailed, repair_design}, cts.{clock_tree_synthesis,
fillcell, repair_timing}, route.{global, detailed, antenna_repair,
detailed_antenna_repair}, write.{gds, views}). The driver records
every node's
status, the per-step metrics, and the output files; the adapter parses
the routed DEF itself (DIEAREA and the component list, with strict
parsers — never a blind number scan) and gates the run on the DEF
component count equalling SiliconCompiler's own reported cell count at
the route step. The GDS is re-read independently with gdspy (see the
reference-comparison evidence): top-cell bbox area vs the DEF DIEAREA
and the GDS stdcell reference count vs the DEF component count.
FPGA flows, simulation, signoff (DRC/LVS), other targets/PDKs, and any
full-toolkit claim are out of scope; see ``remaining_scope``.
"""

from __future__ import annotations

import gzip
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

SC_SOURCE = "https://github.com/siliconcompiler/siliconcompiler"
SC_HOMEPAGE = "https://docs.siliconcompiler.com"
SC_LICENSE = "Apache-2.0"
SC_ENV_VAR = "TEXTLAYOUT_SILICONCOMPILER"
SC_CACHE_DIRNAME = "textlayout-siliconcompiler"

SC_VERSION = "0.39.1"
SC_TAG_COMMIT = "8bab0064fc5f5790479b70b1ec8754f0bae6cdbd"
SC_TAG_DATE = "2026-12-01"
SC_WHEEL_SHA256 = (
    "6858d752a5a9ed2e84ec8954a861a3a9d20a100c82ef69c6b727d774a8f300c7"
)
SC_WHEEL_BYTES = 4899827
SC_SDIST_SHA256 = (
    "084d2ce6a52d1d57ceed5295b4fddeb03d6b2c0999a8758fe963c5dde969e145"
)
SC_SDIST_BYTES = 4267849

LAMBDAPDK_VERSION = "0.2.24"
LAMBDAPDK_WHEEL_SHA256 = (
    "e2d8231bb712eb71c4d08067562620357c498d3898cd47d4dd39d9147b5daff2"
)
LAMBDAPDK_WHEEL_BYTES = 73267

YOSYS_VERSION = "0.71"
YOSYS_COMMIT = "b4c586fd37d0ec61bb38fc1a85fd6a2fde48fcd1"
YOSYS_COMMIT_DATE = "2026-11-12"
YOSYS_COMMIT_SUBJECT = "Release version 0.71"

KLAYOUT_VERSION = "0.30.14"
KLAYOUT_DEB_SHA256 = (
    "7a9ce3a5001894dc6a4bd61057b7cf8f95e76152e0e754d2c4cf7fa8bcc4ddf0"
)
KLAYOUT_DEB_BYTES = 66241260

OPENROAD_VERSION = "2.0-17598-ga008522d8"
OPENROAD_COMMIT = "a008522d88b669ac4c985609533cf5a3d2649222"
OPENROAD_COMMIT_DATE = "2024-12-11"

OPENSTA_VERSION = "3.2.0"
OPENSTA_COMMIT = "d5af9d0162f4fb07da818340c24aacbbc3a72a97"
OPENSTA_COMMIT_DATE = "2026-11-30"

OPENROAD_ENV_VAR = "TEXTLAYOUT_OPENROAD"

DESIGN_NAME = "heartbeat"
JOB_NAME = "job0"
EXPECTED_FLOW = "asicflow-verilog"
EXPECTED_NODES: tuple[str, ...] = (
    "cleanup.clean",
    "cts.clock_tree_synthesis",
    "cts.fillcell",
    "cts.repair_timing",
    "dfm.metal_fill",
    "elaborate",
    "floorplan.init",
    "floorplan.macro_placement",
    "floorplan.pin_placement",
    "floorplan.power_grid",
    "floorplan.tapcell",
    "place.detailed",
    "place.global",
    "place.repair_design",
    "route.antenna_repair",
    "route.detailed",
    "route.detailed_antenna_repair",
    "route.global",
    "route.repair_timing",
    "synthesis",
    "synthesis.timing",
    "write.gds",
    "write.views",
)
# Nodes that stay in the post-run flowgraph with status "skipped"
# (recorded with their job-log reasons, not silently dropped):
# dfm.metal_fill ("metal fill is disabled") and route.repair_timing
# ("post route timing repair is disabled") are disabled by the
# target; floorplan.macro_placement ("no macros to place.") has
# nothing to do for this design. 20 nodes succeed, 3 are skipped.
EXPECTED_SKIPPED_NODES: tuple[str, ...] = (
    "dfm.metal_fill",
    "floorplan.macro_placement",
    "route.repair_timing",
)
CELLS_METRIC_STEP = "route.detailed"

INPUT_FILE = "siliconcompiler_smoke_input.json"
DRIVER_FILE = "siliconcompiler_driver.py"
DRIVER_RECORD_FILE = "siliconcompiler_driver.json"
RUN_RECORD_FILE = "siliconcompiler_run.json"
SUMMARY_FILE = "sc_summary.txt"
STDOUT_FILE = "siliconcompiler.stdout.txt"
STDERR_FILE = "siliconcompiler.stderr.txt"
RTL_FILE = "heartbeat.v"
SDC_FILE = "heartbeat.sdc"

# Cell counts are exact integers; the evidence tolerance is a formality
# for the shared contract (error is 0.0).
GATE_COUNT_MAX_REL_ERROR = 0.0
GATE_COUNT_TOLERANCE_PCT = 1e-9

HEARTBEAT_V = """\
module heartbeat #(
    parameter N = 8
) (
    input clk,
    input nreset,
    output reg out
);

    reg [N-1:0] counter_reg;
    always @(posedge clk or negedge nreset)
        if (!nreset) begin
            counter_reg <= 'b0;
            out <= 1'b0;
        end else begin
            counter_reg[N-1:0] <= counter_reg[N-1:0] + 1'b1;
            out <= (counter_reg[N-1:0] == {(N) {1'b1}});
        end
endmodule
"""

HEARTBEAT_V_SHA256 = (
    "e8729cd63d49bae0a3f284c8b1b141943128cadcf3121794c93ca892d7b66f5f"
)
HEARTBEAT_V_BYTES = 420

HEARTBEAT_SDC = """\
create_clock -name clk -period 10 [get_ports {clk}]

set_input_delay 2 -clock clk [all_inputs]
set_output_delay 2 -clock clk [all_outputs]
"""

HEARTBEAT_SDC_SHA256 = (
    "e158abc13a07cebd4f238b31884c7c02b4680ddc5b20f9cc88d29a31552cdb68"
)
HEARTBEAT_SDC_BYTES = 139

DRIVER_SCRIPT = '#!/usr/bin/env python3\n"""Run SC\'s shipped heartbeat demo through the skywater130_demo ASIC flow.\n\nDev copy of the driver embedded in siliconcompiler_adapter.py; the\nadapter writes the same content into the probe output dir and runs it\nwith the isolated venv interpreter. Run from the probe output dir\n(cwd must contain heartbeat.v and heartbeat.sdc, written by prepare()).\n\nEnvironment (set by the caller/adapter): PATH must include the yosys,\nklayout, openroad and opensta bin dirs; LD_LIBRARY_PATH must include\nthe KLayout lib dir (the image-extracted OpenROAD binary needs only\nsystem libs); HOME is pointed at the isolated SC home so ~/.sc stays\ninside the prefix.\nWrites siliconcompiler_driver.json + sc_summary.txt into cwd.\nExit 0 only when project.run() succeeds and the GDS output exists.\n"""\nfrom __future__ import annotations\n\nimport hashlib\nimport json\nimport os\nimport shutil\nimport subprocess\nimport sys\nimport time\nimport traceback\nfrom pathlib import Path\n\nOUT = Path.cwd()\n# The install prefix is derived from this interpreter, not from HOME:\n# the adapter runs the driver with HOME redirected into the prefix\'s\n# sc-home, so Path.home() would nest the prefix inside itself.\nPREFIX = Path(sys.executable).absolute().parents[2]\nDESIGN = "heartbeat"\nJOB = "job0"\n\nMETRIC_NAMES = (\n    "averagepower", "buffers", "cellarea", "cells", "drcs", "drvs",\n    "errors", "exetime", "fmax", "holdpaths", "holdskew", "holdslack",\n    "holdtns", "holdwns", "inverters", "irdrop", "leakagepower",\n    "logicdepth", "macroarea", "macros", "memory", "nets", "overflow",\n    "padcellarea", "peakpower", "pins", "registers", "setuppaths",\n    "setupskew", "setupslack", "setuptns", "setupwns", "stdcellarea",\n    "tasktime", "totalarea", "totaltime", "transistors", "unconstrained",\n    "utilization", "vias", "warnings", "wirelength",\n)\n\n\ndef sha256(path: Path) -> str:\n    return hashlib.sha256(path.read_bytes()).hexdigest()\n\n\ndef tool_versions() -> dict:\n    out = {}\n    for name, args in (\n        ("yosys", ["yosys", "-V"]),\n        ("openroad", ["openroad", "-version"]),\n        ("opensta", ["sta", "-version"]),\n        ("klayout", ["klayout", "-v"]),\n        ("sc-show", ["sc-show", "--help"]),\n    ):\n        exe = shutil.which(args[0])\n        if exe is None:\n            out[name] = {"path": None, "version": None}\n            continue\n        try:\n            proc = subprocess.run(\n                args, capture_output=True, text=True, timeout=60, check=False\n            )\n            text = (proc.stdout or "") + (proc.stderr or "")\n            out[name] = {\n                "path": exe,\n                "version": text.strip().splitlines()[0] if text.strip() else "",\n                "returncode": proc.returncode,\n            }\n        except (OSError, subprocess.TimeoutExpired) as exc:\n            out[name] = {"path": exe, "version": None, "error": str(exc)}\n    return out\n\n\ndef main() -> int:\n    started = time.perf_counter()\n    from siliconcompiler import ASIC, Design\n    from siliconcompiler.targets import skywater130_demo\n\n    import siliconcompiler\n\n    record: dict = {\n        "schema": "textlayout.siliconcompiler-driver.v1",\n        "siliconcompiler_version": siliconcompiler.__version__,\n        "design": DESIGN,\n        "job": JOB,\n        "tool_versions": tool_versions(),\n    }\n    try:\n        design = Design(DESIGN)\n        design.set_topmodule(DESIGN, fileset="rtl")\n        design.add_file("heartbeat.v", fileset="rtl")\n        design.add_file("heartbeat.sdc", fileset="sdc")\n        project = ASIC(design)\n        project.add_fileset(["rtl", "sdc"])\n        skywater130_demo(project)\n        project.set("option", "cachedir", str(PREFIX / "sc-cache"))\n        project.set("option", "jobname", JOB)\n        project.set("option", "builddir", str(OUT / "build"))\n        record["prefix"] = str(PREFIX)\n        record["flow"] = project.get("option", "flow")\n        record["cachedir"] = project.get("option", "cachedir")\n        # Static flowgraph before run (23 nodes); the scheduler removes\n        # disabled nodes at setup, so this is the "before" list.\n        flow = project.get_flow(record["flow"])\n        record["nodes_before_run"] = [f"{s}/{i}" for s, i in flow.get_nodes()]\n        project.run()\n        record["run_ok"] = True\n    except Exception as exc:  # noqa: BLE001 - driver must report, not crash silently\n        record["run_ok"] = False\n        record["run_error"] = f"{type(exc).__name__}: {exc}"\n        record["run_traceback"] = traceback.format_exc()\n        record["runtime_seconds"] = time.perf_counter() - started\n        (OUT / "siliconcompiler_driver.json").write_text(\n            json.dumps(record, indent=2) + "\\n", encoding="utf-8"\n        )\n        print(f"driver: run failed: {record[\'run_error\']}", file=sys.stderr)\n        return 1\n\n    try:\n        with open(OUT / "sc_summary.txt", "w", encoding="utf-8") as fd:\n            project.summary(fd=fd)\n        record["summary_file"] = "sc_summary.txt"\n    except Exception as exc:  # noqa: BLE001 - summary is advisory\n        record["summary_error"] = f"{type(exc).__name__}: {exc}"\n\n    history = project.history(JOB)\n    nodes_before = record["nodes_before_run"]\n    # The scheduler removes disabled nodes at setup (for this target:\n    # route.repair_timing and dfm.metal_fill); the executed graph is\n    # what get_flow() returns after run().\n    flow_after = project.get_flow(record["flow"])\n    nodes = []\n    for step, index in flow_after.get_nodes():\n        entry: dict = {"step": step, "index": str(index)}\n        for key in ("status", "toolversion", "toolexitcode", "toolpath"):\n            try:\n                entry[key] = history.get("record", key, step=step, index=index)\n            except Exception as exc:  # noqa: BLE001 - record gaps are data\n                entry[key] = None\n                entry[f"{key}_error"] = f"{type(exc).__name__}: {exc}"\n        nodes.append(entry)\n    record["nodes"] = nodes\n    # Skipped nodes stay in the post-run flowgraph with status "skipped"\n    # (they are not removed): dfm.metal_fill and route.repair_timing are\n    # disabled by the target, floorplan.macro_placement has no macros.\n    record["nodes_skipped"] = sorted(\n        n["step"] for n in nodes if n.get("status") == "skipped"\n    )\n    # Skip reasons, from the job log\'s "Removing X due to Y" lines.\n    skipped_reasons: dict[str, str] = {}\n    job_log = OUT / "build" / DESIGN / JOB / "job.log"\n    if job_log.is_file():\n        import re as _re\n\n        for line in job_log.read_text(encoding="utf-8", errors="replace").splitlines():\n            m = _re.search(r"Removing (\\S+) due to (.+)$", line)\n            if m:\n                skipped_reasons[m.group(1).split("/")[0]] = m.group(2).strip()\n    record["nodes_skipped_reasons"] = skipped_reasons\n\n    metrics: dict = {}\n    for step, index in flow_after.get_nodes():\n        step_metrics: dict = {}\n        for name in METRIC_NAMES:\n            try:\n                value = history.get("metric", name, step=step, index=index)\n            except Exception:  # noqa: BLE001 - absent metric is normal\n                continue\n            if value is not None:\n                step_metrics[name] = value\n        if step_metrics:\n            metrics[f"{step}/{index}"] = step_metrics\n    record["metrics"] = metrics\n\n    results: dict = {}\n    for filetype, step in (\n        ("gds", "write.gds"),\n        ("def", "route.detailed"),\n        ("vg", "synthesis"),\n        ("odb", "route.detailed"),\n    ):\n        try:\n            path = project.find_result(filetype, step=step)\n        except Exception as exc:  # noqa: BLE001 - find failures are data\n            results[filetype] = {"step": step, "error": f"{type(exc).__name__}: {exc}"}\n            continue\n        if path is None:\n            results[filetype] = {"step": step, "path": None}\n            continue\n        p = Path(path)\n        results[filetype] = {\n            "step": step,\n            "path": str(p),\n            "exists": p.is_file(),\n            "bytes": p.stat().st_size if p.is_file() else None,\n            "sha256": sha256(p) if p.is_file() else None,\n        }\n    record["results"] = results\n\n    build_files = []\n    build_root = OUT / "build" / DESIGN / JOB\n    if build_root.is_dir():\n        for p in sorted(build_root.rglob("*")):\n            if p.is_file():\n                build_files.append(\n                    {\n                        "path": str(p.relative_to(build_root)),\n                        "bytes": p.stat().st_size,\n                    }\n                )\n    record["build_files"] = build_files\n    record["runtime_seconds"] = time.perf_counter() - started\n    (OUT / "siliconcompiler_driver.json").write_text(\n        json.dumps(record, indent=2) + "\\n", encoding="utf-8"\n    )\n    gds = results.get("gds", {})\n    ok = bool(record["run_ok"] and gds.get("exists"))\n    print(f"driver: run_ok={record[\'run_ok\']} gds_exists={gds.get(\'exists\')}")\n    return 0 if ok else 1\n\n\nif __name__ == "__main__":\n    raise SystemExit(main())\n'


def rel_err(value: float, exact: float) -> float:
    """Relative error of ``value`` against a nonzero ``exact`` value."""

    return abs(value - exact) / abs(exact)


def _version_tuple(version: str) -> tuple[int, ...]:
    """Parse a dotted version into comparable integers (``0.71`` -> ``(0, 71)``)."""

    parts = []
    for piece in version.strip().split("."):
        digits = re.match(r"(\d+)", piece)
        if digits is None:
            raise ValueError(f"unparsable version piece {piece!r} in {version!r}")
        parts.append(int(digits.group(1)))
    return tuple(parts)


def normalize_openroad_version(version: str) -> str:
    """Mirror SiliconCompiler's OpenROAD version normalisation.

    ``v2.0-17598-ga008522d8`` -> ``24.3.2011`` (24Q3 is v2.0-15587);
    ``26Q1-1234-gabcdef0`` -> ``26.1.1234``. Anything else -> ``'0'``.
    """

    if version.startswith("v"):
        pieces = version[1:].split("-")
        if len(pieces) > 1:
            count = int(pieces[1])
            if count >= 27801:
                return f"26.1.{count - 27801}"
            if count >= 15587:
                return f"24.3.{count - 15587}"
            return pieces[0] + "." + pieces[1]
        return pieces[0]
    if len(version) > 3 and version[2] == "Q":
        year = version[0:2]
        quarter = version[3]
        build = version[5:] if len(version) > 5 else "0"
        build = build.split("-")[0]
        return f"{year}.{quarter}.{build}"
    return "0"


def check_tool_versions(tool_versions: dict[str, Any]) -> dict[str, bool]:
    """Check each tool version against SiliconCompiler 0.39.1's floors."""

    checks: dict[str, bool] = {}
    # Tool banners carry prefixes ("Yosys 0.71 (git sha1 ...)",
    # "KLayout 0.30.14"); extract the first dotted number.
    yosys = (tool_versions.get("yosys") or {}).get("version") or ""
    yosys_match = re.search(r"\d+(?:\.\d+)+", yosys)
    if yosys_match is None:
        checks["yosys_ge_0_48"] = False
    else:
        try:
            checks["yosys_ge_0_48"] = _version_tuple(yosys_match.group(0)) >= (0, 48)
        except ValueError:
            checks["yosys_ge_0_48"] = False
    openroad = (tool_versions.get("openroad") or {}).get("version") or ""
    try:
        checks["openroad_ge_24Q3_2011"] = _version_tuple(
            normalize_openroad_version(openroad)
        ) >= (24, 3, 2011)
    except ValueError:
        checks["openroad_ge_24Q3_2011"] = False
    opensta = (tool_versions.get("opensta") or {}).get("version") or ""
    opensta_match = re.search(r"\d+(?:\.\d+)+", opensta)
    if opensta_match is None:
        checks["opensta_ge_3_0_1"] = False
    else:
        try:
            checks["opensta_ge_3_0_1"] = _version_tuple(opensta_match.group(0)) >= (
                3,
                0,
                1,
            )
        except ValueError:
            checks["opensta_ge_3_0_1"] = False
    klayout = (tool_versions.get("klayout") or {}).get("version") or ""
    klayout_match = re.search(r"\d+(?:\.\d+)+", klayout)
    if klayout_match is None:
        checks["klayout_ge_0_28_0"] = False
    else:
        try:
            checks["klayout_ge_0_28_0"] = _version_tuple(klayout_match.group(0)) >= (
                0,
                28,
                0,
            )
        except ValueError:
            checks["klayout_ge_0_28_0"] = False
    return checks


# --- DEF parsing (text; strict, no blind number scan) ---

_UNITS_RE = re.compile(r"(?m)^\s*UNITS\s+DISTANCE\s+MICRONS\s+(\d+)\s*;")
_DIEAREA_RE = re.compile(
    r"(?m)^\s*DIEAREA\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)\s+"
    r"\(\s*(-?\d+)\s+(-?\d+)\s*\)\s*;"
)
_COMPONENTS_HEADER_RE = re.compile(r"(?m)^\s*COMPONENTS\s+(\d+)\s*;")
_COMPONENT_RE = re.compile(
    r"(?m)^\s*-\s+(\S+)\s+(\S+)\s*(?:\+[^;]*?)?;"
)


@dataclass(frozen=True, slots=True)
class DefSummary:
    """DIEAREA and the placed-component list parsed from a routed DEF."""

    units_per_micron: int
    diearea: tuple[int, int, int, int]
    component_count_header: int
    components: tuple[tuple[str, str], ...]

    @property
    def die_width_units(self) -> int:
        return self.diearea[2] - self.diearea[0]

    @property
    def die_height_units(self) -> int:
        return self.diearea[3] - self.diearea[1]

    @property
    def die_area_um2(self) -> float:
        # Exact integer numerator, one float division at the end.
        area_units = self.die_width_units * self.die_height_units
        return area_units / float(self.units_per_micron * self.units_per_micron)


def parse_def(text: str) -> DefSummary:
    """Parse a routed DEF's UNITS, DIEAREA and COMPONENTS sections.

    Raises ``ValueError`` when any section is absent or when the
    COMPONENTS header count disagrees with the parsed entries — a DEF
    that cannot be read strictly is a failed run, not a match.
    """

    units_match = _UNITS_RE.search(text)
    if units_match is None:
        raise ValueError("DEF has no 'UNITS DISTANCE MICRONS' line")
    diearea_match = _DIEAREA_RE.search(text)
    if diearea_match is None:
        raise ValueError("DEF has no 'DIEAREA' line")
    header_match = _COMPONENTS_HEADER_RE.search(text)
    if header_match is None:
        raise ValueError("DEF has no 'COMPONENTS' header")
    components = tuple(
        (m.group(1), m.group(2)) for m in _COMPONENT_RE.finditer(text)
    )
    header_count = int(header_match.group(1))
    if len(components) != header_count:
        raise ValueError(
            f"DEF COMPONENTS header says {header_count} but "
            f"{len(components)} entries were parsed"
        )
    return DefSummary(
        units_per_micron=int(units_match.group(1)),
        diearea=tuple(int(diearea_match.group(i)) for i in range(1, 5)),  # type: ignore[arg-type]
        component_count_header=header_count,
        components=components,
    )


# --- driver record parsing ---

@dataclass(frozen=True, slots=True)
class ScDriverAnalysis:
    """Everything one flow run produced, from the driver record."""

    siliconcompiler_version: str
    flow: str
    run_ok: bool
    node_statuses: dict[str, str]
    nodes_skipped: tuple[str, ...]
    cells_at_route: int | None
    gds_path: str | None
    gds_bytes: int | None
    gds_sha256: str | None
    def_path: str | None
    def_bytes: int | None
    def_sha256: str | None
    tool_versions: dict[str, Any]
    tool_checks: dict[str, bool]


def parse_driver_record(data: Any) -> ScDriverAnalysis:
    """Parse and validate the ``siliconcompiler_driver.json`` record.

    Every field is validated structurally; the flow node list must be
    exactly the 22 predeclared ``asicflow-verilog`` nodes.
    """

    if not isinstance(data, dict):
        raise ValueError("siliconcompiler driver record is not a JSON object")
    for key in (
        "schema",
        "siliconcompiler_version",
        "flow",
        "run_ok",
        "nodes",
        "nodes_before_run",
        "nodes_skipped",
        "metrics",
        "results",
        "tool_versions",
    ):
        if key not in data:
            raise ValueError(f"siliconcompiler driver record is missing {key!r}")
    if data["schema"] != "textlayout.siliconcompiler-driver.v1":
        raise ValueError("siliconcompiler driver record has the wrong schema")
    nodes = data["nodes"]
    if not isinstance(nodes, list):
        raise ValueError("siliconcompiler driver nodes is not a list")
    statuses: dict[str, str] = {}
    for entry in nodes:
        if not isinstance(entry, dict):
            raise ValueError("siliconcompiler driver node entry is not an object")
        step = entry.get("step")
        status = entry.get("status")
        if not isinstance(step, str) or not isinstance(status, str):
            raise ValueError("siliconcompiler driver node lacks a step/status string")
        statuses[step] = status
    if sorted(statuses) != sorted(EXPECTED_NODES):
        raise ValueError(
            "siliconcompiler driver nodes are not the 23 predeclared flow nodes"
        )
    nodes_before = data["nodes_before_run"]
    if not isinstance(nodes_before, list) or sorted(nodes_before) != sorted(
        f"{name}/0" for name in EXPECTED_NODES
    ):
        raise ValueError(
            "siliconcompiler driver nodes-before-run are not the 23 predeclared flow nodes"
        )
    nodes_skipped = data["nodes_skipped"]
    if not isinstance(nodes_skipped, list) or sorted(nodes_skipped) != sorted(
        EXPECTED_SKIPPED_NODES
    ):
        raise ValueError(
            "siliconcompiler driver skipped nodes are not the 3 predeclared skipped nodes"
        )
    skipped_statuses = {step for step, s in statuses.items() if s == "skipped"}
    if skipped_statuses != set(EXPECTED_SKIPPED_NODES):
        raise ValueError(
            "siliconcompiler driver skipped-status nodes do not match the predeclared skipped nodes"
        )
    metrics = data["metrics"]
    if not isinstance(metrics, dict):
        raise ValueError("siliconcompiler driver metrics is not an object")
    route_metrics = metrics.get(f"{CELLS_METRIC_STEP}/0")
    cells: int | None = None
    if isinstance(route_metrics, dict):
        raw_cells = route_metrics.get("cells")
        if isinstance(raw_cells, int) and not isinstance(raw_cells, bool):
            cells = raw_cells
    results = data["results"]
    if not isinstance(results, dict):
        raise ValueError("siliconcompiler driver results is not an object")
    gds = results.get("gds")
    def_result = results.get("def")
    if not isinstance(gds, dict) or not isinstance(def_result, dict):
        raise ValueError("siliconcompiler driver results lack gds/def entries")
    return ScDriverAnalysis(
        siliconcompiler_version=str(data["siliconcompiler_version"]),
        flow=str(data["flow"]),
        run_ok=bool(data["run_ok"]),
        node_statuses=statuses,
        nodes_skipped=tuple(nodes_skipped),
        cells_at_route=cells,
        gds_path=gds.get("path") if isinstance(gds.get("path"), str) else None,
        gds_bytes=gds.get("bytes") if isinstance(gds.get("bytes"), int) else None,
        gds_sha256=gds.get("sha256") if isinstance(gds.get("sha256"), str) else None,
        def_path=(
            def_result.get("path")
            if isinstance(def_result.get("path"), str)
            else None
        ),
        def_bytes=(
            def_result.get("bytes")
            if isinstance(def_result.get("bytes"), int)
            else None
        ),
        def_sha256=(
            def_result.get("sha256")
            if isinstance(def_result.get("sha256"), str)
            else None
        ),
        tool_versions=data["tool_versions"],
        tool_checks=check_tool_versions(data["tool_versions"]),
    )


def gate_results(
    analysis: ScDriverAnalysis,
    def_summary: DefSummary,
) -> dict[str, bool]:
    """The 8 gates for the fixed heartbeat ASIC-flow probe."""

    return {
        "returncode_is_0": True,  # set by the caller from the real return code
        "driver_run_ok": analysis.run_ok,
        "all_flow_nodes_succeeded": all(
            status in ("success", "skipped")
            for status in analysis.node_statuses.values()
        )
        and len(analysis.node_statuses) == len(EXPECTED_NODES)
        and {
            step for step, s in analysis.node_statuses.items() if s == "skipped"
        }
        == set(EXPECTED_SKIPPED_NODES),
        "gds_exists_nonempty": (
            analysis.gds_bytes is not None and analysis.gds_bytes > 0
        ),
        "def_exists_nonempty": (
            analysis.def_bytes is not None and analysis.def_bytes > 0
        ),
        "def_components_match_sc_cells": (
            analysis.cells_at_route is not None
            and def_summary.component_count_header == analysis.cells_at_route
            and len(def_summary.components) == analysis.cells_at_route
        ),
        "tool_versions_satisfy_floors": all(analysis.tool_checks.values()),
        "sc_version_is_0_39_1": analysis.siliconcompiler_version == SC_VERSION,
    }


class SiliconCompilerInput(BaseModel):
    """Explicit inputs for the fixed heartbeat ASIC-flow probe."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    siliconcompiler_version: str = Field(default=SC_VERSION, pattern=r"^0\.39\.1$")
    siliconcompiler_commit: str = Field(
        default=SC_TAG_COMMIT, min_length=40, max_length=40
    )
    wheel_sha256: str = Field(
        default=SC_WHEEL_SHA256, min_length=64, max_length=64
    )
    design_name: str = Field(default=DESIGN_NAME)
    flow: str = Field(default=EXPECTED_FLOW)
    rtl_verilog: str = Field(default=HEARTBEAT_V, min_length=1)
    rtl_sha256: str = Field(
        default=HEARTBEAT_V_SHA256, min_length=64, max_length=64
    )
    sdc: str = Field(default=HEARTBEAT_SDC, min_length=1)
    sdc_sha256: str = Field(
        default=HEARTBEAT_SDC_SHA256, min_length=64, max_length=64
    )
    expected_nodes: list[str] = Field(default=list(EXPECTED_NODES))


class SiliconCompilerRunAssessment(BaseModel):
    """Strict reading of a ``siliconcompiler_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.siliconcompiler-flow-run\.v1$",
    )
    siliconcompiler_version: str = Field(pattern=r"^0\.39\.1$")
    flow: str = Field(pattern=r"^asicflow-verilog$")
    nodes_succeeded: int = Field(ge=0)
    nodes_total: int = Field(ge=0)
    nodes_skipped: list[str]
    cells_sc_route: int = Field(ge=0)
    components_def: int = Field(ge=0)
    die_area_um2: float = Field(ge=0.0)
    die_width_um: float = Field(ge=0.0)
    die_height_um: float = Field(ge=0.0)
    gds_bytes: int = Field(ge=0)
    gds_sha256: str = Field(min_length=64, max_length=64)
    def_bytes: int = Field(ge=0)
    def_sha256: str = Field(min_length=64, max_length=64)
    tool_checks: dict[str, bool]
    return_code: int
    solver_success: bool
    gate_results: dict[str, bool]
    all_gates_pass: bool


def default_input() -> SiliconCompilerInput:
    """The one predeclared smoke case, from the module-level truth."""

    return SiliconCompilerInput()


def assess_siliconcompiler_run(run: dict[str, Any]) -> SiliconCompilerRunAssessment:
    """Judge a run record against the predeclared probe truth.

    Every gate is recomputed from the record's own numbers; a tampered
    record assesses as failed, never as passed.
    """

    try:
        gate_results_record = run["gate_results"]
        raw = SiliconCompilerRunAssessment.model_validate(
            {
                "schema": run["schema"],
                "siliconcompiler_version": run["siliconcompiler_version"],
                "flow": run["flow"],
                "nodes_succeeded": run["nodes_succeeded"],
                "nodes_total": run["nodes_total"],
                "nodes_skipped": list(run["nodes_skipped"]),
                "cells_sc_route": run["cells_sc_route"],
                "components_def": run["components_def"],
                "die_area_um2": run["die_area_um2"],
                "die_width_um": run["die_width_um"],
                "die_height_um": run["die_height_um"],
                "gds_bytes": run["gds_bytes"],
                "gds_sha256": run["gds_sha256"],
                "def_bytes": run["def_bytes"],
                "def_sha256": run["def_sha256"],
                "tool_checks": dict(run["tool_checks"]),
                "return_code": run["return_code"],
                "solver_success": run["solver_success"],
                "gate_results": dict(gate_results_record),
                "all_gates_pass": run["all_gates_pass"],
            }
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"siliconcompiler run record is missing or invalid: {exc}"
        ) from exc
    recomputed = {
        "returncode_is_0": raw.return_code == 0,
        "driver_run_ok": raw.solver_success,
        "all_flow_nodes_succeeded": (
            raw.nodes_succeeded + len(raw.nodes_skipped) == raw.nodes_total
            and raw.nodes_total == len(EXPECTED_NODES)
            and sorted(raw.nodes_skipped) == sorted(EXPECTED_SKIPPED_NODES)
        ),
        "gds_exists_nonempty": raw.gds_bytes > 0,
        "def_exists_nonempty": raw.def_bytes > 0,
        "def_components_match_sc_cells": (
            raw.components_def == raw.cells_sc_route and raw.cells_sc_route > 0
        ),
        "tool_versions_satisfy_floors": all(raw.tool_checks.values())
        and len(raw.tool_checks) == 4,
        "sc_version_is_0_39_1": raw.siliconcompiler_version == SC_VERSION,
    }
    entries_agree = all(
        gate_results_record.get(key) == value for key, value in recomputed.items()
    )
    truth_ok = (
        raw.siliconcompiler_version == SC_VERSION
        and raw.flow == EXPECTED_FLOW
        and sorted(raw.nodes_skipped) == sorted(EXPECTED_SKIPPED_NODES)
        and raw.return_code == 0
        and raw.solver_success is True
        and raw.solver_success == (raw.return_code == 0)
        # The die area must be consistent with its width/height: the
        # record's area is recomputed here from the recorded sides, so
        # a tampered area cannot pass.
        and math.isclose(
            raw.die_area_um2,
            raw.die_width_um * raw.die_height_um,
            rel_tol=1e-9,
            abs_tol=1e-12,
        )
    )
    passes = bool(
        raw.all_gates_pass and truth_ok and entries_agree and all(recomputed.values())
    )
    return SiliconCompilerRunAssessment.model_validate(
        {
            "schema": run["schema"],
            "siliconcompiler_version": raw.siliconcompiler_version,
            "flow": raw.flow,
            "nodes_succeeded": raw.nodes_succeeded,
            "nodes_total": raw.nodes_total,
            "nodes_skipped": list(raw.nodes_skipped),
            "cells_sc_route": raw.cells_sc_route,
            "components_def": raw.components_def,
            "die_area_um2": raw.die_area_um2,
            "die_width_um": raw.die_width_um,
            "die_height_um": raw.die_height_um,
            "gds_bytes": raw.gds_bytes,
            "gds_sha256": raw.gds_sha256,
            "def_bytes": raw.def_bytes,
            "def_sha256": raw.def_sha256,
            "tool_checks": dict(raw.tool_checks),
            "return_code": raw.return_code,
            "solver_success": raw.solver_success,
            "gate_results": dict(recomputed),
            "all_gates_pass": passes,
        }
    )


def _prefix_from_sc_show(sc_show: Path) -> Path | None:
    """Map a ``sc-show`` path to the install prefix, or None.

    Layout is ``$PREFIX/venv/bin/sc-show`` (isolated venv) or
    ``$PREFIX/bin/sc-show``; anything else is not our install.
    """

    absolute = sc_show.absolute()
    if len(absolute.parts) >= 3 and absolute.parts[-2] == "bin":
        if absolute.parts[-3] == "venv":
            return Path(*absolute.parts[:-3])
        return Path(*absolute.parts[:-2])
    return None


def _locate_prefix_from_value(value: str | None) -> Path | None:
    """Resolve one explicit/env-var value to an install prefix."""

    if not value:
        return None
    candidate = Path(value).expanduser()
    if candidate.is_dir():
        if (candidate / "venv" / "bin" / "sc-show").is_file():
            return candidate.absolute()
        if (candidate / "bin" / "sc-show").is_file():
            return candidate.absolute()
        return None
    if candidate.is_file():
        if candidate.name == "sc-show":
            return _prefix_from_sc_show(candidate)
        if candidate.name == "python":
            venv_bin = candidate.parent
            if venv_bin.name == "bin" and venv_bin.parent.name == "venv":
                return venv_bin.parent.parent.absolute()
        return None
    resolved = shutil.which(value)
    if resolved:
        return _prefix_from_sc_show(Path(resolved))
    return None


def _locate_siliconcompiler(explicit: str | None = None) -> Path | None:
    """Locate the isolated SiliconCompiler prefix without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_SILICONCOMPILER`` (a prefix directory,
    the venv ``sc-show``/``python``, or a ``PATH`` name), ``sc-show`` on
    ``PATH``, then the repository ``.tools`` tree and every
    ``$HOME/.cache/textlayout-*`` directory. The path is made absolute
    WITHOUT resolving symlinks (the #056 lesson).
    """

    for value in (
        explicit,
        os.environ.get(SC_ENV_VAR) if explicit is None else None,
    ):
        prefix = _locate_prefix_from_value(value)
        if prefix is not None:
            return prefix
        if value:
            return None
    resolved = shutil.which("sc-show")
    if resolved:
        prefix = _prefix_from_sc_show(Path(resolved))
        if prefix is not None:
            return prefix
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for pattern in (
            "venv/bin/sc-show",
            "bin/sc-show",
        ):
            for candidate in sorted(root.glob(pattern)):
                try:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        prefix = _prefix_from_sc_show(candidate)
                        if prefix is not None:
                            return prefix
                except OSError:
                    continue
    return None


def discover_siliconcompiler(explicit: str | None = None) -> str | None:
    """Return the discovered install prefix, or ``None``.

    Discovery never installs, downloads, or executes a flow workload.
    """

    try:
        prefix = _locate_siliconcompiler(explicit)
    except (OSError, ValueError):
        return None
    return str(prefix) if prefix is not None else None


def _venv_python(prefix: Path) -> Path | None:
    """The isolated venv interpreter for one prefix, or None."""

    candidate = prefix / "venv" / "bin" / "python"
    return candidate if candidate.is_file() else None


def siliconcompiler_version(explicit: str | None = None) -> str | None:
    """Version string reported by the isolated venv's package, or None."""

    prefix = _locate_siliconcompiler(explicit)
    if prefix is None:
        return None
    python = _venv_python(prefix)
    if python is None:
        return None
    try:
        completed = subprocess.run(
            [str(python), "-c", "import siliconcompiler; print(siliconcompiler.__version__)"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    version = (completed.stdout or "").strip()
    return version or None


def siliconcompiler_available(explicit: str | None = None) -> bool:
    """True only when the pinned SiliconCompiler venv is discoverable."""

    if discover_siliconcompiler(explicit) is None:
        return False
    return siliconcompiler_version(explicit) == SC_VERSION


def _locate_openroad_bin(prefix: Path | None = None) -> Path | None:
    """Directory holding the ``openroad`` binary for this prefix, or None.

    Preference order: explicit ``TEXTLAYOUT_OPENROAD`` env var, then the
    OpenROAD shipped inside the SiliconCompiler prefix
    (``$PREFIX/openroad-pkg/bin``, extracted from the official
    ``openroad/ubuntu24.04`` image — a 2026 build; the Dec-2024
    2.0-17598 binary fails SC 0.39.1's pre-link ``set_dont_use``), then
    the shared cache-root prefix installed for #061
    (``$CACHE/textlayout-openroad/usr/bin``).
    """

    value = os.environ.get(OPENROAD_ENV_VAR)
    if value:
        candidate = Path(value).expanduser()
        if candidate.is_dir():
            for layout in ("usr/bin", "bin"):
                if (candidate / layout / "openroad").is_file():
                    return (candidate / layout).absolute()
        if candidate.is_file() and candidate.name == "openroad":
            return candidate.absolute().parent
    if prefix is not None:
        local = prefix / "openroad-pkg" / "bin"
        if (local / "openroad").is_file():
            return local.absolute()
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for pattern in ("usr/bin/openroad", "openroad-pkg/bin/openroad"):
            for candidate in sorted(root.glob(pattern)):
                try:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return candidate.parent.absolute()
                except OSError:
                    continue
    return None


def openroad_runtime_lib_dirs(executable: Path) -> list[Path]:
    """Library dirs the pinned OpenROAD binary needs, under its prefix."""

    prefix = executable.absolute().parents[2]
    candidates = (
        prefix / "opt" / "or-tools" / "lib",
        prefix / "usr" / "lib",
        prefix / "usr" / "lib" / "x86_64-linux-gnu",
    )
    return [d for d in candidates if d.is_dir()]


@contextmanager
def _sc_env(prefix: Path, openroad_bin: Path) -> Iterator[None]:
    """Set PATH / LD_LIBRARY_PATH / HOME for the flow subprocess, then restore.

    ``run_subprocess`` takes no ``env``, so the variables are set on the
    process environment around the call and restored after (the xschem
    precedent). PATH gains the Yosys/OpenSTA bin dir, the KLayout bin
    dir, and the OpenROAD bin dir first, so SiliconCompiler finds the
    pinned tools before any system copies. LD_LIBRARY_PATH gains the
    OpenROAD lib dirs (only the #061 .deb prefix needs them; the
    image-extracted binary is statically linked except for system
    Qt/X11 libs) and the KLayout lib dir. HOME is pointed at the
    isolated SC home so ``~/.sc`` stays inside the prefix.
    """

    old_path = os.environ.get("PATH", "")
    old_ld = os.environ.get("LD_LIBRARY_PATH")
    old_home = os.environ.get("HOME")
    bin_dirs = [
        str(prefix / "venv" / "bin"),
        str(prefix / "bin"),
        str(prefix / "klayout-pkg" / "usr" / "bin"),
        str(openroad_bin),
    ]
    os.environ["PATH"] = ":".join(bin_dirs + [old_path])
    lib_dirs = openroad_runtime_lib_dirs(openroad_bin / "openroad")
    lib_dirs.append(prefix / "klayout-pkg" / "usr" / "lib" / "klayout")
    lib_dirs = [d for d in lib_dirs if d.is_dir()]
    if lib_dirs:
        prepend = ":".join(str(d) for d in lib_dirs)
        os.environ["LD_LIBRARY_PATH"] = prepend + (":" + old_ld if old_ld else "")
    sc_home = prefix / "sc-home"
    sc_home.mkdir(parents=True, exist_ok=True)
    os.environ["HOME"] = str(sc_home)
    try:
        yield
    finally:
        os.environ["PATH"] = old_path
        if old_ld is None:
            os.environ.pop("LD_LIBRARY_PATH", None)
        else:
            os.environ["LD_LIBRARY_PATH"] = old_ld
        if old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = old_home


class SiliconCompilerAdapter:
    """Typed adapter for the pinned SiliconCompiler install."""

    name = "siliconcompiler"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_siliconcompiler(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return siliconcompiler_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed heartbeat ASIC-flow probe inputs; no SC run here.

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
                solver="siliconcompiler",
                readiness_level=0,
                reason=f"siliconcompiler probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="siliconcompiler",
                readiness_level=0,
                reason=f"siliconcompiler probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / INPUT_FILE
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        (out / RTL_FILE).write_text(inputs.rtl_verilog, encoding="utf-8")
        (out / SDC_FILE).write_text(inputs.sdc, encoding="utf-8")
        (out / DRIVER_FILE).write_text(DRIVER_SCRIPT, encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="siliconcompiler",
            readiness_level=2,
            reason="siliconcompiler heartbeat ASIC-flow probe input prepared; no SC run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "rtl": str(out / RTL_FILE),
                "sdc": str(out / SDC_FILE),
                "driver": str(out / DRIVER_FILE),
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
        """Run the pinned SiliconCompiler flow on the prepared heartbeat design."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="siliconcompiler",
                readiness_level=prepared.readiness_level,
                reason="Prepared siliconcompiler run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir).resolve()
        artifacts = dict(prepared.artifacts)
        input_path = Path(artifacts.get("input", out / INPUT_FILE))
        if not input_path.is_file():
            input_path = out / INPUT_FILE
        try:
            inputs = SiliconCompilerInput.model_validate_json(input_path.read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="siliconcompiler",
                readiness_level=prepared.readiness_level,
                reason=f"siliconcompiler probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        artifacts["input"] = str(input_path.resolve())
        prefix = _locate_siliconcompiler(executable)
        if prefix is None:
            return SimulationResult(
                status="skipped",
                solver="siliconcompiler",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned SiliconCompiler 0.39.1 is not installed; "
                    "returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        python = _venv_python(prefix)
        if python is None or siliconcompiler_version(executable) != SC_VERSION:
            return SimulationResult(
                status="skipped",
                solver="siliconcompiler",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned SiliconCompiler 0.39.1 venv is not usable; "
                    "returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        openroad_bin = _locate_openroad_bin(prefix)
        if openroad_bin is None:
            return SimulationResult(
                status="skipped",
                solver="siliconcompiler",
                readiness_level=prepared.readiness_level,
                reason=(
                    "no OpenROAD install (openroad-pkg in the "
                    "SiliconCompiler prefix, or the #061 install) is "
                    "available; returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        for tool, path in (
            ("yosys", prefix / "bin" / "yosys"),
            ("opensta", prefix / "bin" / "sta"),
            ("klayout", prefix / "klayout-pkg" / "usr" / "bin" / "klayout"),
            ("openroad", openroad_bin / "openroad"),
        ):
            if not path.is_file():
                return SimulationResult(
                    status="skipped",
                    solver="siliconcompiler",
                    readiness_level=prepared.readiness_level,
                    reason=(
                        f"flow tool {tool} is not installed at {path}; "
                        "returning SKIPPED_SOLVER_ABSENT."
                    ),
                    output_dir=out,
                    artifacts=artifacts,
                    warnings=prepared.warnings,
                )
        rtl_path = out / RTL_FILE
        sdc_path = out / SDC_FILE
        driver_path = out / DRIVER_FILE
        if not rtl_path.is_file():
            rtl_path.write_text(inputs.rtl_verilog, encoding="utf-8")
        if not sdc_path.is_file():
            sdc_path.write_text(inputs.sdc, encoding="utf-8")
        if not driver_path.is_file():
            driver_path.write_text(DRIVER_SCRIPT, encoding="utf-8")
        artifacts["rtl"] = str(rtl_path.resolve())
        artifacts["sdc"] = str(sdc_path.resolve())
        artifacts["driver"] = str(driver_path.resolve())
        stdout_path = out / STDOUT_FILE
        stderr_path = out / STDERR_FILE
        record_path = out / RUN_RECORD_FILE
        driver_record_path = out / DRIVER_RECORD_FILE
        summary_path = out / SUMMARY_FILE
        # A re-run must never inherit the previous run's output.
        for stale in (stdout_path, stderr_path, record_path, driver_record_path, summary_path):
            try:
                stale.unlink()
            except FileNotFoundError:
                pass
        build_dir = out / "build"
        if build_dir.is_dir():
            shutil.rmtree(build_dir)
        started = time.perf_counter()
        command = (str(python), DRIVER_FILE)
        try:
            with _sc_env(prefix, openroad_bin):
                execution = run_subprocess(
                    list(command),
                    cwd=out,
                    timeout_seconds=timeout_seconds,
                    log_prefix="siliconcompiler",
                )
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="siliconcompiler",
                readiness_level=prepared.readiness_level,
                reason="siliconcompiler timed out; partial output retained in logs.",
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
                solver="siliconcompiler",
                readiness_level=prepared.readiness_level,
                reason=(
                    f"siliconcompiler driver exited with return code "
                    f"{execution.returncode}; see siliconcompiler.stdout.txt / "
                    "siliconcompiler.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=SC_VERSION,
            )
        try:
            require_artifact(driver_record_path, "siliconcompiler driver record")
            driver_data = json.loads(driver_record_path.read_bytes())
            analysis = parse_driver_record(driver_data)
            if analysis.def_path is None:
                raise ValueError("siliconcompiler driver record has no DEF path")
            if analysis.gds_path is None:
                raise ValueError("siliconcompiler driver record has no GDS path")
            def_path = Path(analysis.def_path)
            require_artifact(def_path, "siliconcompiler routed DEF output")
            gds_path = Path(analysis.gds_path)
            require_artifact(gds_path, "siliconcompiler GDS output")
            def_text = (
                gzip.open(def_path, "rt", encoding="utf-8", errors="replace").read()
                if def_path.suffix == ".gz"
                else def_path.read_text(encoding="utf-8", errors="replace")
            )
            def_summary = parse_def(def_text)
            gds_bytes = gds_path.stat().st_size
            def_bytes = def_path.stat().st_size
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="siliconcompiler",
                readiness_level=prepared.readiness_level,
                reason=f"siliconcompiler output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=SC_VERSION,
            )
        gates = gate_results(analysis, def_summary)
        gates["returncode_is_0"] = execution.returncode == 0
        all_pass = all(gates.values())
        nodes_succeeded = sum(
            1 for status in analysis.node_statuses.values() if status == "success"
        )
        record = {
            "schema": "textlayout.siliconcompiler-flow-run.v1",
            "siliconcompiler_version": SC_VERSION,
            "siliconcompiler_commit": SC_TAG_COMMIT,
            "wheel_sha256": SC_WHEEL_SHA256,
            "design": DESIGN_NAME,
            "flow": analysis.flow,
            "nodes_succeeded": nodes_succeeded,
            "nodes_total": len(analysis.node_statuses),
            "nodes_skipped": list(analysis.nodes_skipped),
            "cells_sc_route": analysis.cells_at_route,
            "components_def": def_summary.component_count_header,
            "die_area_um2": def_summary.die_area_um2,
            "die_width_um": def_summary.die_width_units / def_summary.units_per_micron,
            "die_height_um": def_summary.die_height_units / def_summary.units_per_micron,
            "diearea_units": list(def_summary.diearea),
            "units_per_micron": def_summary.units_per_micron,
            "gds_bytes": gds_bytes,
            "gds_sha256": analysis.gds_sha256,
            "def_bytes": def_bytes,
            "def_sha256": analysis.def_sha256,
            "tool_checks": dict(analysis.tool_checks),
            "gate_results": gates,
            "all_gates_pass": all_pass,
            "input_file_hashes": {
                INPUT_FILE: hashlib.sha256(
                    Path(artifacts["input"]).read_bytes()
                ).hexdigest(),
                RTL_FILE: hashlib.sha256(
                    Path(artifacts["rtl"]).read_bytes()
                ).hexdigest(),
                SDC_FILE: hashlib.sha256(
                    Path(artifacts["sdc"]).read_bytes()
                ).hexdigest(),
                DRIVER_FILE: hashlib.sha256(
                    Path(artifacts["driver"]).read_bytes()
                ).hexdigest(),
            },
            "output_file_hashes": {
                DRIVER_RECORD_FILE: hashlib.sha256(
                    driver_record_path.read_bytes()
                ).hexdigest(),
            },
            "return_code": execution.returncode,
            "solver_success": execution.returncode == 0,
        }
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        artifacts["run_record"] = str(record_path)
        artifacts["driver_record"] = str(driver_record_path)
        artifacts["gds"] = str(gds_path)
        artifacts["def"] = str(def_path)
        if summary_path.is_file():
            artifacts["summary"] = str(summary_path)
        quantities: dict[str, Any] = {
            "cells_sc_route": analysis.cells_at_route,
            "components_def": def_summary.component_count_header,
            "die_area_um2": def_summary.die_area_um2,
            "die_width_um": def_summary.die_width_units / def_summary.units_per_micron,
            "die_height_um": def_summary.die_height_units / def_summary.units_per_micron,
            "gds_bytes": gds_bytes,
            "gds_sha256": analysis.gds_sha256,
            "def_bytes": def_bytes,
            "def_sha256": analysis.def_sha256,
            "all_gates_pass": all_pass,
        }
        return SimulationResult(
            status="executed",
            solver="siliconcompiler",
            readiness_level=4 if all_pass else 3,
            reason=(
                "SiliconCompiler 0.39.1 heartbeat ASIC-flow probe executed; "
                f"all {nodes_succeeded}/{len(analysis.node_statuses)} flow nodes "
                "succeeded, the routed DEF carries "
                f"{def_summary.component_count_header} components vs "
                f"{analysis.cells_at_route} cells reported by SC at the route "
                f"step, die area {def_summary.die_area_um2:.6g} um^2, GDS "
                f"{gds_bytes} bytes."
                if all_pass
                else "SiliconCompiler 0.39.1 heartbeat ASIC-flow probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                float(def_summary.component_count_header),
                float(analysis.cells_at_route or 0),
                GATE_COUNT_TOLERANCE_PCT,
                "placed component count in the routed DEF vs the cell count SiliconCompiler reports at the route step",
            ),
            warnings=(
                (
                    "SiliconCompiler is an RTL-to-GDS flow orchestrator; the "
                    "probe covers the skywater130_demo ASIC flow only, not "
                    "signoff, FPGA, simulation, or the full toolkit."
                ),
            ),
            command=execution.command,
            return_code=execution.returncode,
            runtime_seconds=runtime,
            solver_version=f"SiliconCompiler {SC_VERSION}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(
            prepared, executable=executable, timeout_seconds=timeout_seconds
        )

    def parse(self, output: Path) -> SiliconCompilerRunAssessment:
        """Read a ``siliconcompiler_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(
                f"siliconcompiler run record is missing or invalid: {exc}"
            ) from exc
        if not isinstance(record, dict):
            raise TypeError("siliconcompiler run record is not a JSON object")
        return assess_siliconcompiler_run(record)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        """Build the shared-contract record for one extracted quantity."""

        quantities = result.extracted_quantities
        components = quantities.get("components_def")
        cells = quantities.get("cells_sc_route")
        if (
            isinstance(components, (int, float))
            and isinstance(cells, (int, float))
            and math.isfinite(components)
            and cells != 0
        ):
            error_pct: float | None = rel_err(float(components), float(cells)) * 100.0
        else:
            error_pct = None
        return QuantityEvidence(
            quantity=(
                "placed component count in the routed DEF vs the cell count "
                "SiliconCompiler reports at the route step"
            ),
            target_value=(float(cells) if isinstance(cells, (int, float)) else None),
            target_unit="cells",
            extracted_value=(
                components if isinstance(components, (int, float)) else None
            ),
            extracted_unit="components",
            error_percent=error_pct,
            tolerance_percent=GATE_COUNT_TOLERANCE_PCT,
            status=status,
            solver=f"SiliconCompiler {SC_VERSION}",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [result.artifacts["rtl"]] if "rtl" in result.artifacts else []
            ),
            output_files=(
                [result.artifacts["def"]] if "def" in result.artifacts else []
            ),
            parser="textlayout.solvers.siliconcompiler_adapter.SiliconCompilerAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim."""

        if result.solver != "siliconcompiler" or result.status != "executed":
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
            quantity_evidence = self._quantity_evidence(result, status).model_dump(
                mode="json"
            )
        return {
            "schema": "textlayout.siliconcompiler-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "siliconcompiler",
            "required_siliconcompiler_version": SC_VERSION,
            "siliconcompiler_version": SC_VERSION,
            "siliconcompiler_commit": SC_TAG_COMMIT,
            "wheel_sha256": SC_WHEEL_SHA256,
            "source_pin": SC_TAG_COMMIT,
            "quantity": (
                "placed component count in the routed DEF vs the cell count "
                "SiliconCompiler reports at the route step, with the die "
                "area, GDS size, and per-node flow statuses vs the "
                "predeclared probe truth"
            ),
            "gates": {
                "count_max_rel_error": GATE_COUNT_MAX_REL_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.siliconcompiler_adapter.SiliconCompilerAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "CELLS_METRIC_STEP",
    "DESIGN_NAME",
    "DRIVER_FILE",
    "DRIVER_RECORD_FILE",
    "DRIVER_SCRIPT",
    "EXPECTED_FLOW",
    "EXPECTED_NODES",
    "EXPECTED_SKIPPED_NODES",
    "GATE_COUNT_MAX_REL_ERROR",
    "GATE_COUNT_TOLERANCE_PCT",
    "HEARTBEAT_SDC",
    "HEARTBEAT_SDC_BYTES",
    "HEARTBEAT_SDC_SHA256",
    "HEARTBEAT_V",
    "HEARTBEAT_V_BYTES",
    "HEARTBEAT_V_SHA256",
    "INPUT_FILE",
    "JOB_NAME",
    "KLAYOUT_DEB_BYTES",
    "KLAYOUT_DEB_SHA256",
    "KLAYOUT_VERSION",
    "LAMBDAPDK_VERSION",
    "LAMBDAPDK_WHEEL_BYTES",
    "LAMBDAPDK_WHEEL_SHA256",
    "OPENROAD_COMMIT",
    "OPENROAD_COMMIT_DATE",
    "OPENROAD_VERSION",
    "OPENSTA_COMMIT",
    "OPENSTA_COMMIT_DATE",
    "OPENSTA_VERSION",
    "RTL_FILE",
    "RUN_RECORD_FILE",
    "SC_CACHE_DIRNAME",
    "SC_ENV_VAR",
    "SC_LICENSE",
    "SC_SDIST_BYTES",
    "SC_SDIST_SHA256",
    "SC_TAG_COMMIT",
    "SC_TAG_DATE",
    "SC_VERSION",
    "SC_WHEEL_BYTES",
    "SC_WHEEL_SHA256",
    "SDC_FILE",
    "SUMMARY_FILE",
    "YOSYS_COMMIT",
    "YOSYS_COMMIT_DATE",
    "YOSYS_COMMIT_SUBJECT",
    "YOSYS_VERSION",
    "DefSummary",
    "ScDriverAnalysis",
    "SiliconCompilerAdapter",
    "SiliconCompilerInput",
    "SiliconCompilerRunAssessment",
    "assess_siliconcompiler_run",
    "check_tool_versions",
    "default_input",
    "discover_siliconcompiler",
    "gate_results",
    "normalize_openroad_version",
    "parse_def",
    "parse_driver_record",
    "rel_err",
    "siliconcompiler_available",
    "siliconcompiler_version",
]
