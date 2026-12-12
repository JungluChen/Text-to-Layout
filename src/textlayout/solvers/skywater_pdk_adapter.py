"""Typed adapter for the SkyWater SKY130 PDK (checklist #069).

Upstream: ``google/skywater-pdk`` (Apache-2.0), the open-source 130 nm
PDK.  The superproject is a submodule shell: the actual cell data lives
in per-library repositories pinned as gitlinks.  This adapter covers
one bounded, predeclared slice of that data -- the ``sky130_fd_sc_hd``
high-density standard-cell library at the gitlink recorded by the
pinned superproject commit (``libraries/sky130_fd_sc_hd/latest`` and
``v0.0.2`` both point at the same commit) -- and nothing else.  No
upstream code is executed; the PDK is data, parsed here with the
standard library only.

Probe case: four drive-strength-1 cells (``inv_1``, ``nand2_1``,
``and2_1``, ``dfxtp_1``) are read from three independent upstream
views of the same cells and cross-checked against each other:

* the per-cell LEF macro (``SIZE``, ``SITE``, ``PIN``/``USE`` and the
  signal-pin ``RECT`` geometry),
* the per-cell Liberty JSON at the tt/25 C/1.80 V corner (``area``,
  ``pin,*`` signal pins, ``pg_pin,*`` power/ground pins),
* the technology LEF (``unithd`` site size and the routing-layer
  ``WIDTH``/``PITCH`` rules).

Anchors (all recomputed, none trusted from a summary flag): LEF
``width * height`` must equal the Liberty ``area``; LEF signal pins
must equal the Liberty signal pins; LEF power/ground pins must be a
subset of the Liberty ``pg_pin`` set; every cell height must equal
the ``unithd`` site height and every width an integer multiple of
the site width; signal-pin rectangles must lie inside the macro
bounds; routing-layer pitch must exceed width and match the recorded
table; and every parsed file must hash to its pinned sha256.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from textlayout.evidence import EvidenceError, EvidenceStatus, QuantityEvidence
from textlayout.integrations.inventory import tool_cache_roots
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison

PDK_NAME = "skywater-pdk"
UPSTREAM_REPO = "google/skywater-pdk"
UPSTREAM_COMMIT = "7198cf647113f56041e02abf3eb623692820c5e1"
UPSTREAM_COMMIT_DATE = "2023-05-29"
SUPERPROJECT_TARBALL_BYTES = 2462950
SUPERPROJECT_TARBALL_SHA256 = "82fa372bd6a526821e8f031ddcd04eee24b68e7efc011d01dac4e91828389270"
LIBRARY_REPO = "google/skywater-pdk-libs-sky130_fd_sc_hd"
LIBRARY_COMMIT = "ac7fb61f06e6470b94e8afdf7c25268f62fbd7b1"
LIBRARY_TARBALL_BYTES = 81763296
LIBRARY_TARBALL_SHA256 = "c613384ff89ea065c0d91e31db223471d7d70e546f6972c3b96f2abb8e7a8faf"
CACHE_DIRNAME = "textlayout-skywater-pdk"
PDK_ENV_VAR = "TEXTLAYOUT_SKYWATER_PDK"
LAUNCHER_NAME = "skywater-pdk-smoke"
INPUT_FILE = "skywater_pdk_input.json"
RUN_RECORD_FILE = "skywater_pdk_run.json"
RUN_RECORD_SCHEMA = "textlayout.skywater-pdk-probe-run.v1"
CORNER = "tt_025C_1v80"
TECH_LEF = "tech/sky130_fd_sc_hd.tlef"

#: The four predeclared probe cells: (cell directory, macro name).
CELLS: tuple[tuple[str, str], ...] = (
    ("inv", "sky130_fd_sc_hd__inv_1"),
    ("nand2", "sky130_fd_sc_hd__nand2_1"),
    ("and2", "sky130_fd_sc_hd__and2_1"),
    ("dfxtp", "sky130_fd_sc_hd__dfxtp_1"),
)

#: Pinned sha256 of every file the probe parses, relative to the
#: extracted library root (``$PREFIX/pdk``).
FILE_SHA256: dict[str, str] = {
    "tech/sky130_fd_sc_hd.tlef": (
        "c8351e320a3d89640a1aae4cc0991d41646553362007fb45f40d3882d3b1688f"
    ),
    "cells/inv/sky130_fd_sc_hd__inv_1.lef": (
        "271694f8d1223b72fd14af21c5666b28649c39083d60e9525b208a7fa3cef5ea"
    ),
    "cells/inv/sky130_fd_sc_hd__inv_1__tt_025C_1v80.lib.json": (
        "2ebd0770e6de56dd67ce2c46c3d242be923778492c2ab814dfd3741445f8f86d"
    ),
    "cells/nand2/sky130_fd_sc_hd__nand2_1.lef": (
        "f3b99f7946a7e667aa21041a989c0c7b46dfa25596f80b9cea56edfb60363e0e"
    ),
    "cells/nand2/sky130_fd_sc_hd__nand2_1__tt_025C_1v80.lib.json": (
        "711e6d445b53abceb2cf126022d6cc4892fc670cb49bbf3ee1bd9319b18dd632"
    ),
    "cells/and2/sky130_fd_sc_hd__and2_1.lef": (
        "4f82ff0260110fd38c0b5b0647a363cfcb38b564935360b5b670a5079a909847"
    ),
    "cells/and2/sky130_fd_sc_hd__and2_1__tt_025C_1v80.lib.json": (
        "1d05a8f751e2fb1030ac056989936f1c4b1e73c4cd7e43060433e64383773e03"
    ),
    "cells/dfxtp/sky130_fd_sc_hd__dfxtp_1.lef": (
        "fc7b01be5e30691de4455f55cec6bb5cd7d954af0be4553198580b74c17db529"
    ),
    "cells/dfxtp/sky130_fd_sc_hd__dfxtp_1__tt_025C_1v80.lib.json": (
        "6f7793786ce917e03b70c2420e6ca202f42a361f9d453739f71fba44832e1b7f"
    ),
}

#: Recorded truth from the pinned files (see module docstring).
EXPECTED_SITE_UM: tuple[float, float] = (0.46, 2.72)
EXPECTED_CELLS: dict[str, dict[str, Any]] = {
    "sky130_fd_sc_hd__inv_1": {
        "size_um": [1.38, 2.72],
        "liberty_area_um2": 3.7536,
        "signal_pins": ["A", "Y"],
        "site_units": 3,
    },
    "sky130_fd_sc_hd__nand2_1": {
        "size_um": [1.38, 2.72],
        "liberty_area_um2": 3.7536,
        "signal_pins": ["A", "B", "Y"],
        "site_units": 3,
    },
    "sky130_fd_sc_hd__and2_1": {
        "size_um": [2.3, 2.72],
        "liberty_area_um2": 6.256,
        "signal_pins": ["A", "B", "X"],
        "site_units": 5,
    },
    "sky130_fd_sc_hd__dfxtp_1": {
        "size_um": [7.36, 2.72],
        "liberty_area_um2": 20.0192,
        "signal_pins": ["CLK", "D", "Q"],
        "site_units": 16,
    },
}
#: Routing layers: name -> (width um, pitch um).  ``li1`` pitch is the
#: x-pitch of its ``PITCH 0.46 0.34`` pair.
EXPECTED_ROUTING: dict[str, tuple[float, float]] = {
    "li1": (0.17, 0.46),
    "met1": (0.14, 0.34),
    "met2": (0.14, 0.46),
    "met3": (0.3, 0.68),
    "met4": (0.3, 0.92),
    "met5": (1.6, 3.4),
}
AREA_REL_TOL = 1e-9


def rel_err(value: float, exact: float) -> float:
    return (value - exact) / exact


# --- Parsers (stdlib only; no upstream code is executed) --------------------


@dataclass(frozen=True, slots=True)
class LefMacro:
    name: str
    width_um: float
    height_um: float
    site: str
    signal_pins: tuple[str, ...]
    power_pins: tuple[str, ...]
    signal_rects_inside: bool

    @property
    def area_um2(self) -> float:
        return self.width_um * self.height_um


def parse_lef_macro(text: str) -> LefMacro:
    """Parse one LEF macro: SIZE, SITE, pins by USE, signal RECT bounds."""
    macro = re.search(r"^MACRO\s+(\S+)", text, re.MULTILINE)
    size = re.search(r"SIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;", text)
    site = re.search(r"^\s*SITE\s+(\S+)\s*;", text, re.MULTILINE)
    if macro is None or size is None or site is None:
        raise ValueError("LEF macro lacks MACRO/SIZE/SITE")
    width, height = float(size.group(1)), float(size.group(2))
    signal: list[str] = []
    power: list[str] = []
    rects_inside = True
    for pin in re.finditer(
        r"^\s*PIN\s+(\S+)\s*$(.*?)^\s*END\s+\1\s*$",
        text,
        re.MULTILINE | re.DOTALL,
    ):
        name, body = pin.group(1), pin.group(2)
        use = re.search(r"USE\s+(\S+)\s*;", body)
        if use is None:
            continue
        # USE CLOCK (dfxtp CLK) is a signal-class pin in Liberty.
        if use.group(1) in ("SIGNAL", "CLOCK"):
            signal.append(name)
            for rect in re.finditer(
                r"RECT\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s*;",
                body,
            ):
                x0, y0, x1, y1 = (float(v) for v in rect.groups())
                if not (0.0 <= x0 < x1 <= width and 0.0 <= y0 < y1 <= height):
                    rects_inside = False
        elif use.group(1) in ("POWER", "GROUND"):
            power.append(name)
    if not signal:
        raise ValueError("LEF macro has no SIGNAL pins")
    return LefMacro(
        name=macro.group(1),
        width_um=width,
        height_um=height,
        site=site.group(1),
        signal_pins=tuple(sorted(signal)),
        power_pins=tuple(sorted(power)),
        signal_rects_inside=rects_inside,
    )


def parse_tech_lef(text: str) -> tuple[tuple[float, float], dict[str, tuple[float, float]]]:
    """Parse the ``unithd`` site size and routing WIDTH/PITCH rules."""
    site = re.search(
        r"^SITE\s+unithd\s*$(.*?)^END\s+unithd\s*$",
        text,
        re.MULTILINE | re.DOTALL,
    )
    if site is None:
        raise ValueError("tech LEF has no unithd site")
    size = re.search(r"SIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;", site.group(1))
    if size is None:
        raise ValueError("unithd site has no SIZE")
    routing: dict[str, tuple[float, float]] = {}
    for layer in re.finditer(
        r"^LAYER\s+(\S+)\s*$(.*?)^END\s+\1\s*$",
        text,
        re.MULTILINE | re.DOTALL,
    ):
        name, body = layer.group(1), layer.group(2)
        if not re.search(r"TYPE\s+ROUTING\s*;", body):
            continue
        width = re.search(r"^\s*WIDTH\s+([\d.]+)\s*;", body, re.MULTILINE)
        pitch = re.search(r"^\s*PITCH\s+([\d.]+)(?:\s+[\d.]+)?\s*;", body, re.MULTILINE)
        if width is None or pitch is None:
            raise ValueError(f"routing layer {name} lacks WIDTH/PITCH")
        routing[name] = (float(width.group(1)), float(pitch.group(1)))
    if not routing:
        raise ValueError("tech LEF has no routing layers")
    return (float(size.group(1)), float(size.group(2))), routing


def parse_liberty_json(text: str) -> tuple[float, tuple[str, ...], tuple[str, ...]]:
    """Parse one Liberty-JSON cell: area, signal pins, pg pins."""
    data = json.loads(text)
    if not isinstance(data, dict) or "area" not in data:
        raise ValueError("Liberty JSON cell has no area")
    signal = tuple(sorted(k[len("pin,") :] for k in data if k.startswith("pin,")))
    pg = tuple(sorted(k[len("pg_pin,") :] for k in data if k.startswith("pg_pin,")))
    if not signal or not pg:
        raise ValueError("Liberty JSON cell lacks pin/pg_pin entries")
    return float(data["area"]), signal, pg


# --- Discovery ---------------------------------------------------------------


def _locate_launcher(explicit: str | None = None) -> str | None:
    if explicit:
        candidate = Path(explicit).expanduser()
        if candidate.is_file():
            return str(candidate)
        return shutil.which(explicit)
    env = os.environ.get(PDK_ENV_VAR)
    if env:
        candidate = Path(env).expanduser()
        if candidate.is_file():
            return str(candidate)
        return shutil.which(env)
    resolved = shutil.which(LAUNCHER_NAME)
    if resolved:
        return resolved
    for root in tool_cache_roots():
        candidate = root / "bin" / LAUNCHER_NAME
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def discover_pdk(explicit: str | None = None) -> str | None:
    return _locate_launcher(explicit)


def pdk_library_dir(explicit: str | None = None) -> Path | None:
    launcher = _locate_launcher(explicit)
    if launcher is None:
        return None
    library = Path(launcher).resolve().parents[1] / "pdk"
    if (library / TECH_LEF).is_file():
        return library
    return None


def pdk_available(explicit: str | None = None) -> bool:
    return pdk_library_dir(explicit) is not None


# --- Typed input / assessment -------------------------------------------------


class SkyWaterPdkInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    upstream_commit: str = Field(default=UPSTREAM_COMMIT, min_length=40, max_length=40)
    library_commit: str = Field(default=LIBRARY_COMMIT, min_length=40, max_length=40)
    corner: str = Field(default=CORNER, pattern=r"^tt_025C_1v80$")
    cells: list[str] = Field(default=[name for _d, name in CELLS])
    area_rel_tol: float = Field(default=AREA_REL_TOL, gt=0)


def default_input() -> SkyWaterPdkInput:
    return SkyWaterPdkInput()


def gate_results_for(
    cells: dict[str, dict[str, Any]],
    site_um: list[float],
    routing: dict[str, list[float]],
    file_sha256: dict[str, str],
) -> dict[str, bool]:
    """Recompute every gate from the measured numbers (never trusted)."""
    gates: dict[str, bool] = {}
    gates["file_hashes_match_pinned"] = file_sha256 == FILE_SHA256
    gates["site_matches_recorded"] = list(site_um) == list(EXPECTED_SITE_UM)
    gates["routing_rules_match_recorded"] = routing == {
        name: list(rule) for name, rule in EXPECTED_ROUTING.items()
    }
    gates["routing_pitch_exceeds_width"] = bool(routing) and all(
        math.isfinite(width) and math.isfinite(pitch) and pitch > width
        for width, pitch in routing.values()
    )
    area_ok = pins_ok = power_ok = grid_ok = rects_ok = recorded_ok = True
    if set(cells) != set(EXPECTED_CELLS):
        area_ok = pins_ok = power_ok = grid_ok = rects_ok = recorded_ok = False
    for name, expected in EXPECTED_CELLS.items():
        cell = cells.get(name)
        if cell is None:
            continue
        lef_area = float(cell["lef_area_um2"])
        liberty_area = float(cell["liberty_area_um2"])
        # NaN comparisons are all false, so finiteness is gated
        # explicitly: a non-finite measurement can never pass.
        if (
            not math.isfinite(lef_area)
            or not math.isfinite(liberty_area)
            or abs(rel_err(lef_area, liberty_area)) > AREA_REL_TOL
        ):
            area_ok = False
        if list(cell["lef_signal_pins"]) != list(cell["liberty_signal_pins"]):
            pins_ok = False
        if not set(cell["lef_power_pins"]) <= set(cell["liberty_pg_pins"]):
            power_ok = False
        width, height = (float(v) for v in cell["size_um"])
        units = width / site_um[0] if site_um and site_um[0] else 0.0
        if (
            not math.isfinite(width)
            or not math.isfinite(height)
            or not all(math.isfinite(v) for v in site_um)
            or height != site_um[1]
            or abs(units - round(units)) > 1e-9
        ):
            grid_ok = False
        if cell["signal_rects_inside"] is not True:
            rects_ok = False
        if (
            list(cell["size_um"]) != list(expected["size_um"])
            or liberty_area != float(expected["liberty_area_um2"])
            or list(cell["lef_signal_pins"]) != list(expected["signal_pins"])
            or int(round(units)) != int(expected["site_units"])
            or cell["site"] != "unithd"
        ):
            recorded_ok = False
    gates["lef_area_matches_liberty_area"] = area_ok
    gates["signal_pins_match_liberty"] = pins_ok
    gates["power_pins_subset_of_pg_pins"] = power_ok
    gates["cells_on_unithd_site_grid"] = grid_ok
    gates["signal_pin_rects_inside_macro"] = rects_ok
    gates["cells_match_recorded"] = recorded_ok
    return gates


class SkyWaterPdkRunAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.skywater-pdk-probe-run\.v1$"
    )
    upstream_commit: str = Field(min_length=40, max_length=40)
    library_commit: str = Field(min_length=40, max_length=40)
    cells: dict[str, dict[str, Any]]
    site_um: list[float]
    routing: dict[str, list[float]]
    file_sha256: dict[str, str]
    gate_results: dict[str, bool]
    all_gates_pass: bool


def assess_skywater_pdk_run(run: dict[str, Any]) -> SkyWaterPdkRunAssessment:
    """Validate a run record and recompute its gates from its numbers."""
    try:
        results = run["results"]
        raw = SkyWaterPdkRunAssessment.model_validate(
            {
                "schema": run["schema"],
                "upstream_commit": run["upstream_commit"],
                "library_commit": run["library_commit"],
                "cells": dict(results["cells"]),
                "site_um": [float(v) for v in results["site_um"]],
                "routing": {k: [float(v) for v in rule] for k, rule in results["routing"].items()},
                "file_sha256": dict(results["file_sha256"]),
                "gate_results": dict(run["gate_results"]),
                "all_gates_pass": bool(run["all_gates_pass"]),
            }
        )
    except (KeyError, TypeError, ValueError, ValidationError) as exc:
        raise ValueError(f"skywater-pdk run record is invalid: {exc}") from exc
    if raw.upstream_commit != UPSTREAM_COMMIT or raw.library_commit != LIBRARY_COMMIT:
        raise ValueError("skywater-pdk run record pins different commits")
    try:
        recomputed = gate_results_for(raw.cells, raw.site_um, raw.routing, raw.file_sha256)
    except (KeyError, TypeError, ValueError, IndexError, ZeroDivisionError) as exc:
        # A structurally corrupted nested record (missing keys, wrong
        # types) is an invalid record, not a crash: normalize to the
        # same ValueError every other assess failure raises.
        raise ValueError(f"run record gates do not recompute: {exc}") from exc
    if raw.gate_results != recomputed:
        raise ValueError("skywater-pdk run record gates do not recompute")
    if raw.all_gates_pass is not all(recomputed.values()):
        raise ValueError("skywater-pdk run record all_gates_pass disagrees")
    return raw


# --- Adapter ------------------------------------------------------------------


class SkyWaterPdkAdapter:
    """Typed adapter for the pinned SKY130 ``sky130_fd_sc_hd`` data slice."""

    name = PDK_NAME

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_pdk(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return pdk_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except (FileExistsError, OSError) as exc:
            return SimulationResult(
                status="failed",
                solver=PDK_NAME,
                readiness_level=0,
                reason=f"skywater-pdk probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        payload = out / INPUT_FILE
        payload.write_text(default_input().model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver=PDK_NAME,
            readiness_level=2,
            reason="skywater-pdk cell-data probe input prepared; no run yet.",
            output_dir=out,
            artifacts={"input": str(payload)},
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
        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver=PDK_NAME,
                readiness_level=prepared.readiness_level,
                reason="Prepared skywater-pdk run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir).resolve()
        artifacts = dict(prepared.artifacts)
        input_path = Path(artifacts.get("input", out / INPUT_FILE))
        if not input_path.is_file():
            input_path = out / INPUT_FILE
        try:
            inputs = SkyWaterPdkInput.model_validate_json(input_path.read_bytes())
        except (OSError, ValueError, ValidationError) as exc:
            return SimulationResult(
                status="failed",
                solver=PDK_NAME,
                readiness_level=prepared.readiness_level,
                reason=f"skywater-pdk probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if (
            inputs.upstream_commit != UPSTREAM_COMMIT
            or inputs.library_commit != LIBRARY_COMMIT
            or inputs.cells != [name for _d, name in CELLS]
        ):
            return SimulationResult(
                status="failed",
                solver=PDK_NAME,
                readiness_level=prepared.readiness_level,
                reason="skywater-pdk probe input does not match the pinned case.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        artifacts["input"] = str(input_path.resolve())
        library = pdk_library_dir(executable)
        launcher = discover_pdk(executable)
        if library is None or launcher is None:
            return SimulationResult(
                status="skipped",
                solver=PDK_NAME,
                readiness_level=prepared.readiness_level,
                reason=(
                    "skywater-pdk data not installed: "
                    f"{PDK_ENV_VAR} / {LAUNCHER_NAME} not found; install per "
                    "docs/integrations/plugins/069-skywater-pdk.json"
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            file_sha256 = {
                rel: hashlib.sha256((library / rel).read_bytes()).hexdigest() for rel in FILE_SHA256
            }
            site, routing_map = parse_tech_lef(
                (library / TECH_LEF).read_text(encoding="utf-8", errors="replace")
            )
            cells: dict[str, dict[str, Any]] = {}
            for directory, name in CELLS:
                lef_rel = f"cells/{directory}/{name}.lef"
                lib_rel = f"cells/{directory}/{name}__{CORNER}.lib.json"
                macro = parse_lef_macro(
                    (library / lef_rel).read_text(encoding="utf-8", errors="replace")
                )
                if macro.name != name:
                    raise ValueError(f"LEF macro name {macro.name} != {name}")
                area, signal, pg = parse_liberty_json(
                    (library / lib_rel).read_text(encoding="utf-8")
                )
                cells[name] = {
                    "size_um": [macro.width_um, macro.height_um],
                    "site": macro.site,
                    "lef_area_um2": macro.area_um2,
                    "liberty_area_um2": area,
                    "area_rel_err": rel_err(macro.area_um2, area),
                    "lef_signal_pins": list(macro.signal_pins),
                    "liberty_signal_pins": list(signal),
                    "lef_power_pins": list(macro.power_pins),
                    "liberty_pg_pins": list(pg),
                    "signal_rects_inside": macro.signal_rects_inside,
                }
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver=PDK_NAME,
                readiness_level=prepared.readiness_level,
                reason=f"skywater-pdk data unreadable: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        routing = {name: list(rule) for name, rule in sorted(routing_map.items())}
        gates = gate_results_for(cells, list(site), routing, file_sha256)
        all_gates_pass = all(gates.values())
        runtime_seconds = time.perf_counter() - started
        lef_total = math.fsum(float(c["lef_area_um2"]) for c in cells.values())
        liberty_total = math.fsum(float(c["liberty_area_um2"]) for c in cells.values())
        worst_area_rel_err = max(abs(float(c["area_rel_err"])) for c in cells.values())
        record: dict[str, Any] = {
            "schema": RUN_RECORD_SCHEMA,
            "upstream_commit": inputs.upstream_commit,
            "library_commit": inputs.library_commit,
            "corner": inputs.corner,
            "library_dir": str(library),
            "launcher": str(launcher),
            "results": {
                "cells": cells,
                "site_um": list(site),
                "routing": routing,
                "file_sha256": file_sha256,
                "lef_total_area_um2": lef_total,
                "liberty_total_area_um2": liberty_total,
                "worst_area_rel_err": worst_area_rel_err,
            },
            "gate_results": gates,
            "all_gates_pass": all_gates_pass,
            "runtime_seconds": runtime_seconds,
        }
        record_path = out / RUN_RECORD_FILE
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        artifacts["run_record"] = str(record_path)
        comparison = target_comparison(
            lef_total,
            liberty_total,
            AREA_REL_TOL * 100.0,
            "sum of LEF SIZE areas vs sum of Liberty areas (4 cells, um^2)",
        )
        # The result-level comparison feeds physics_verified, so it
        # must not pass on area alone when another gate (e.g. the
        # pinned file hashes) failed.
        if comparison is not None and not all_gates_pass:
            comparison = {**comparison, "within_tolerance": False}
        return SimulationResult(
            status="executed",
            solver=PDK_NAME,
            readiness_level=4,
            reason=(
                "skywater-pdk probe executed: 4 sky130_fd_sc_hd cells, "
                f"LEF total {lef_total} um^2 vs Liberty {liberty_total} um^2, "
                f"all_gates_pass={all_gates_pass}."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities={
                "lef_total_area_um2": lef_total,
                "liberty_total_area_um2": liberty_total,
                "worst_area_rel_err": worst_area_rel_err,
                "all_gates_pass": all_gates_pass,
                "site_um": list(site),
                "routing_layers": sorted(routing),
            },
            target_comparison=comparison,
            warnings=(),
            command=(str(launcher),),
            return_code=0,
            runtime_seconds=runtime_seconds,
            solver_version=f"sky130_fd_sc_hd@{LIBRARY_COMMIT[:12]}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> SkyWaterPdkRunAssessment:
        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"skywater-pdk run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise TypeError("skywater-pdk run record is not a JSON object")
        return assess_skywater_pdk_run(record)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        quantities = result.extracted_quantities
        extracted = quantities.get("lef_total_area_um2")
        target = quantities.get("liberty_total_area_um2")
        target_value = float(target) if isinstance(target, (int, float)) else 0.0
        if isinstance(extracted, (int, float)) and math.isfinite(float(extracted)) and target_value:
            error_pct: float | None = rel_err(float(extracted), target_value) * 100.0
        else:
            error_pct = None
        return QuantityEvidence(
            quantity=(
                "sum of LEF SIZE areas of inv_1/nand2_1/and2_1/dfxtp_1 vs "
                "sum of their Liberty tt_025C_1v80 areas"
            ),
            target_value=target_value,
            target_unit="um^2",
            extracted_value=(float(extracted) if isinstance(extracted, (int, float)) else None),
            extracted_unit="um^2",
            error_percent=error_pct,
            tolerance_percent=AREA_REL_TOL * 100.0,
            status=status,
            solver=f"skywater-pdk sky130_fd_sc_hd@{LIBRARY_COMMIT[:12]} (stdlib LEF/Liberty-JSON parse)",
            command=" ".join(result.command) if result.command else None,
            input_files=([result.artifacts["input"]] if "input" in result.artifacts else []),
            output_files=(
                [result.artifacts["run_record"]] if "run_record" in result.artifacts else []
            ),
            parser="textlayout.solvers.skywater_pdk_adapter.SkyWaterPdkAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        if result.solver != PDK_NAME or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        # Reassess the retained run record on disk: a record corrupted
        # after execution must un-verify the result, not ride on the
        # in-memory summary flag.
        record_path = result.artifacts.get("run_record")
        if not record_path:
            return False
        try:
            assessment = self.parse(Path(record_path))
        except (TypeError, ValueError):
            return False
        if not assessment.all_gates_pass:
            return False
        try:
            self._quantity_evidence(result, EvidenceStatus.PHYSICS_VERIFIED)
        except (EvidenceError, ValidationError):
            return False
        return True

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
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
            "schema": "textlayout.skywater-pdk-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": PDK_NAME,
            "upstream_commit": UPSTREAM_COMMIT,
            "library_commit": LIBRARY_COMMIT,
            "source_pin": LIBRARY_COMMIT,
            "quantity": (
                "LEF SIZE area vs Liberty area, signal/power pin sets, "
                "unithd site grid and tech-LEF routing WIDTH/PITCH for "
                "inv_1/nand2_1/and2_1/dfxtp_1"
            ),
            "gates": {"area_rel_tol": AREA_REL_TOL},
            "status": status.value,
            "parser": "textlayout.solvers.skywater_pdk_adapter.SkyWaterPdkAdapter.parse",
            "result": result.to_dict(),
        }
