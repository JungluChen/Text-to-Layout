"""Typed adapter for the GlobalFoundries GF180MCU PDK (checklist #070).

Upstream: ``google/gf180mcu-pdk`` (Apache-2.0), the open-source
180 nm MCU PDK.  The superproject is a submodule shell: the actual
cell data lives in per-library repositories pinned as gitlinks.
This adapter covers one bounded, predeclared slice -- the
``gf180mcu_fd_sc_mcu7t5v0`` 7-track 5 V standard-cell library at
the gitlink recorded by the pinned superproject commit -- and
nothing else.  No upstream code is executed; the PDK is data,
parsed here with the standard library only.  It is the second,
cross-process reference PDK next to #069 SkyWater SKY130.

Probe case: four drive-strength-1 cells (``inv_1``, ``nand2_1``,
``and2_1``, ``dffq_1``) are read from three independent upstream
views of the same cells and cross-checked against each other:

* the per-cell LEF macro (``SIZE``, ``SITE``, ``PIN``/``USE`` and
  the signal-pin ``POLYGON`` geometry; signal pins carry no ``USE``
  in this library, the clock pin carries ``USE clock``),
* the per-cell Liberty JSON at the tt/25 C/5.00 V corner (nested
  ``cell <name>`` object with string ``area``, ``pin <name>`` and
  ``pg_pin <name>`` entries),
* the 5LM_1TM_9K technology LEF (``GF018hv5v_mcu_sc7`` site size
  and the Metal1-Metal5 ``WIDTH``/``PITCH`` routing rules).

Anchors (all recomputed, none trusted from a summary flag): LEF
``width * height`` must equal the Liberty ``area``; LEF signal pins
must equal the Liberty signal pins; LEF power/ground pins must be
a subset of the Liberty ``pg_pin`` set; every cell height must
equal the site height and every width an integer multiple of the
site width; signal-pin polygons must lie inside the macro bounds;
routing-layer pitch must exceed width and match the recorded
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

PDK_NAME = "gf180mcu-pdk"
UPSTREAM_REPO = "google/gf180mcu-pdk"
UPSTREAM_COMMIT = "de3240d7529a6970437ac3344820aaae7839f215"
UPSTREAM_COMMIT_DATE = "2023-05-31"
SUPERPROJECT_TARBALL_BYTES = 33303486
SUPERPROJECT_TARBALL_SHA256 = "e2501730175a16294af95a4a8882d7cc142a703f1da8e56110b69bcc46eea834"
LIBRARY_REPO = "google/globalfoundries-pdk-libs-gf180mcu_fd_sc_mcu7t5v0"
LIBRARY_COMMIT = "43beb45e4d323a76239de436db2df6732e9a689b"
LIBRARY_TARBALL_BYTES = 130143548
LIBRARY_TARBALL_SHA256 = "0a758dfbc4d27537ac5b81ec7eda3de2e14f4b6a0154b47386412542caae3741"
CACHE_DIRNAME = "textlayout-gf180mcu-pdk"
PDK_ENV_VAR = "TEXTLAYOUT_GF180MCU_PDK"
LAUNCHER_NAME = "gf180mcu-pdk-smoke"
INPUT_FILE = "gf180mcu_pdk_input.json"
RUN_RECORD_FILE = "gf180mcu_pdk_run.json"
RUN_RECORD_SCHEMA = "textlayout.gf180mcu-pdk-probe-run.v1"
CORNER = "tt_025C_5v00"
TECH_LEF = "tech/gf180mcu_5LM_1TM_9K_7t_tech.lef"

#: The four predeclared probe cells: (cell directory, macro name).
CELLS: tuple[tuple[str, str], ...] = (
    ("inv", "gf180mcu_fd_sc_mcu7t5v0__inv_1"),
    ("nand2", "gf180mcu_fd_sc_mcu7t5v0__nand2_1"),
    ("and2", "gf180mcu_fd_sc_mcu7t5v0__and2_1"),
    ("dffq", "gf180mcu_fd_sc_mcu7t5v0__dffq_1"),
)

#: Pinned sha256 of every file the probe parses, relative to the
#: extracted library root (``$PREFIX/pdk``).
FILE_SHA256: dict[str, str] = {
    "tech/gf180mcu_5LM_1TM_9K_7t_tech.lef": (
        "32cd69d62bafa86d3c749af26b96f87f87dc328a7513e7179aec484207a6b6b4"
    ),
    "cells/inv/gf180mcu_fd_sc_mcu7t5v0__inv_1.lef": (
        "41a3e71f823e0a496f2b58ff48eeddf650d9982148d23654d75dc830a203a779"
    ),
    "cells/inv/gf180mcu_fd_sc_mcu7t5v0__inv_1__tt_025C_5v00.lib.json": (
        "08f9c7928faf70aa6a6667cc9d804879ce97cdf585dca570a1d6d965dabf44f8"
    ),
    "cells/nand2/gf180mcu_fd_sc_mcu7t5v0__nand2_1.lef": (
        "c2366c7e887ec35e7ce371c90ae1a6f29d4822ddc101c946419f5bb8b1708c5b"
    ),
    "cells/nand2/gf180mcu_fd_sc_mcu7t5v0__nand2_1__tt_025C_5v00.lib.json": (
        "d45a5eb72c6a2a52b69abd50b3b2fe92a3a40b33d477852757a7330aa6088ac9"
    ),
    "cells/and2/gf180mcu_fd_sc_mcu7t5v0__and2_1.lef": (
        "445688c61b9e1dcd5ab75f5c612ab108918e093123d76e42d33cc90ac52796ca"
    ),
    "cells/and2/gf180mcu_fd_sc_mcu7t5v0__and2_1__tt_025C_5v00.lib.json": (
        "e11a6b4ed2cab45bee9e3b9e9fdab26ff1fac0e5a329d976ba8b69c074ed1dc8"
    ),
    "cells/dffq/gf180mcu_fd_sc_mcu7t5v0__dffq_1.lef": (
        "a15e9ef105e9d2b3c65682bcb2f57343ef7c63adaac40487991b5cd2e9f893ec"
    ),
    "cells/dffq/gf180mcu_fd_sc_mcu7t5v0__dffq_1__tt_025C_5v00.lib.json": (
        "b8da706a00d335df51aa5f0793013e83522c0c6371d264ecc470a4a903c902f5"
    ),
}

#: Recorded truth from the pinned files (see module docstring).
EXPECTED_SITE_UM: tuple[float, float] = (0.56, 3.92)
EXPECTED_CELLS: dict[str, dict[str, Any]] = {
    "gf180mcu_fd_sc_mcu7t5v0__inv_1": {
        "size_um": [2.24, 3.92],
        "liberty_area_um2": 8.7808,
        "signal_pins": ["I", "ZN"],
        "site_units": 4,
    },
    "gf180mcu_fd_sc_mcu7t5v0__nand2_1": {
        "size_um": [2.8, 3.92],
        "liberty_area_um2": 10.976,
        "signal_pins": ["A1", "A2", "ZN"],
        "site_units": 5,
    },
    "gf180mcu_fd_sc_mcu7t5v0__and2_1": {
        "size_um": [4.48, 3.92],
        "liberty_area_um2": 17.5616,
        "signal_pins": ["A1", "A2", "Z"],
        "site_units": 8,
    },
    "gf180mcu_fd_sc_mcu7t5v0__dffq_1": {
        "size_um": [16.24, 3.92],
        "liberty_area_um2": 63.6608,
        "signal_pins": ["CLK", "D", "Q"],
        "site_units": 29,
    },
}
#: Routing layers: name -> (width um, pitch um), 5LM_1TM_9K stack.
EXPECTED_ROUTING: dict[str, tuple[float, float]] = {
    "Metal1": (0.23, 0.56),
    "Metal2": (0.28, 0.56),
    "Metal3": (0.28, 0.56),
    "Metal4": (0.28, 0.56),
    "Metal5": (0.44, 0.9),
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
    signal_polygons_inside: bool

    @property
    def area_um2(self) -> float:
        return self.width_um * self.height_um


def parse_lef_macro(text: str) -> LefMacro:
    """Parse one LEF macro: SIZE, SITE, pins by USE, signal POLYGON bounds."""
    macro = re.search(r"^MACRO\s+(\S+)", text, re.MULTILINE)
    size = re.search(r"SIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;", text)
    site = re.search(r"^\s*SITE\s+(\S+)\s*;", text, re.MULTILINE)
    if macro is None or size is None or site is None:
        raise ValueError("LEF macro lacks MACRO/SIZE/SITE")
    width, height = float(size.group(1)), float(size.group(2))
    signal: list[str] = []
    power: list[str] = []
    polygons_inside = True
    for pin in re.finditer(
        r"^\s*PIN\s+(\S+)\s*$(.*?)^\s*END\s+\1\s*$",
        text,
        re.MULTILINE | re.DOTALL,
    ):
        name, body = pin.group(1), pin.group(2)
        use_match = re.search(r"USE\s+(\S+)\s*;", body)
        # This library declares no USE on signal pins, ``USE clock``
        # on the clock pin, and lowercase power/ground on VDD/VSS.
        use = use_match.group(1).lower() if use_match else "signal"
        if use in ("power", "ground"):
            power.append(name)
            continue
        signal.append(name)
        for polygon in re.finditer(r"POLYGON\s+([\d.\s-]+);", body):
            coords = [float(v) for v in polygon.group(1).split()]
            xs, ys = coords[0::2], coords[1::2]
            if not xs or not (
                0.0 <= min(xs) and max(xs) <= width and 0.0 <= min(ys) and max(ys) <= height
            ):
                polygons_inside = False
    if not signal:
        raise ValueError("LEF macro has no signal pins")
    return LefMacro(
        name=macro.group(1),
        width_um=width,
        height_um=height,
        site=site.group(1),
        signal_pins=tuple(sorted(signal)),
        power_pins=tuple(sorted(power)),
        signal_polygons_inside=polygons_inside,
    )


def parse_tech_lef(text: str) -> tuple[tuple[float, float], dict[str, tuple[float, float]]]:
    """Parse the ``GF018hv5v_mcu_sc7`` site size and routing WIDTH/PITCH rules."""
    site = re.search(
        r"^SITE\s+GF018hv5v_mcu_sc7\s*$(.*?)^END\s+GF018hv5v_mcu_sc7\s*$",
        text,
        re.MULTILINE | re.DOTALL,
    )
    if site is None:
        raise ValueError("tech LEF has no GF018hv5v_mcu_sc7 site")
    size = re.search(r"SIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;", site.group(1))
    if size is None:
        raise ValueError("GF018hv5v_mcu_sc7 site has no SIZE")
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
    """Parse one Liberty-JSON cell: area, signal pins, pg pins.

    This library nests everything under a single ``cell <name>``
    object with string values and ``pin <name>`` / ``pg_pin <name>``
    keys (unlike the flat SkyWater layout).
    """
    data = json.loads(text)
    if not isinstance(data, dict) or len(data) != 1:
        raise ValueError("Liberty JSON does not hold exactly one cell")
    ((cell_key, cell),) = data.items()
    if not cell_key.startswith("cell ") or not isinstance(cell, dict):
        raise ValueError("Liberty JSON cell object is malformed")
    if "area" not in cell:
        raise ValueError("Liberty JSON cell has no area")
    signal = tuple(sorted(k[len("pin ") :] for k in cell if k.startswith("pin ")))
    pg = tuple(sorted(k[len("pg_pin ") :] for k in cell if k.startswith("pg_pin ")))
    if not signal or not pg:
        raise ValueError("Liberty JSON cell lacks pin/pg_pin entries")
    return float(cell["area"]), signal, pg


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


class Gf180mcuPdkInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    upstream_commit: str = Field(default=UPSTREAM_COMMIT, min_length=40, max_length=40)
    library_commit: str = Field(default=LIBRARY_COMMIT, min_length=40, max_length=40)
    corner: str = Field(default=CORNER, pattern=r"^tt_025C_5v00$")
    cells: list[str] = Field(default=[name for _d, name in CELLS])
    area_rel_tol: float = Field(default=AREA_REL_TOL, gt=0)


def default_input() -> Gf180mcuPdkInput:
    return Gf180mcuPdkInput()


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
    area_ok = pins_ok = power_ok = grid_ok = polygons_ok = recorded_ok = True
    if set(cells) != set(EXPECTED_CELLS):
        area_ok = pins_ok = power_ok = grid_ok = polygons_ok = recorded_ok = False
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
        if cell["signal_polygons_inside"] is not True:
            polygons_ok = False
        if (
            list(cell["size_um"]) != list(expected["size_um"])
            or liberty_area != float(expected["liberty_area_um2"])
            or list(cell["lef_signal_pins"]) != list(expected["signal_pins"])
            or int(round(units)) != int(expected["site_units"])
            or cell["site"] != "GF018hv5v_mcu_sc7"
        ):
            recorded_ok = False
    gates["lef_area_matches_liberty_area"] = area_ok
    gates["signal_pins_match_liberty"] = pins_ok
    gates["power_pins_subset_of_pg_pins"] = power_ok
    gates["cells_on_site_grid"] = grid_ok
    gates["signal_pin_polygons_inside_macro"] = polygons_ok
    gates["cells_match_recorded"] = recorded_ok
    return gates


class Gf180mcuPdkRunAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.gf180mcu-pdk-probe-run\.v1$"
    )
    upstream_commit: str = Field(min_length=40, max_length=40)
    library_commit: str = Field(min_length=40, max_length=40)
    cells: dict[str, dict[str, Any]]
    site_um: list[float]
    routing: dict[str, list[float]]
    file_sha256: dict[str, str]
    gate_results: dict[str, bool]
    all_gates_pass: bool


def assess_gf180mcu_pdk_run(run: dict[str, Any]) -> Gf180mcuPdkRunAssessment:
    """Validate a run record and recompute its gates from its numbers."""
    try:
        results = run["results"]
        raw = Gf180mcuPdkRunAssessment.model_validate(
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
        raise ValueError(f"gf180mcu-pdk run record is invalid: {exc}") from exc
    if raw.upstream_commit != UPSTREAM_COMMIT or raw.library_commit != LIBRARY_COMMIT:
        raise ValueError("gf180mcu-pdk run record pins different commits")
    try:
        recomputed = gate_results_for(raw.cells, raw.site_um, raw.routing, raw.file_sha256)
    except (KeyError, TypeError, ValueError, IndexError, ZeroDivisionError) as exc:
        # A structurally corrupted nested record (missing keys, wrong
        # types) is an invalid record, not a crash: normalize to the
        # same ValueError every other assess failure raises.
        raise ValueError(f"run record gates do not recompute: {exc}") from exc
    if raw.gate_results != recomputed:
        raise ValueError("gf180mcu-pdk run record gates do not recompute")
    if raw.all_gates_pass is not all(recomputed.values()):
        raise ValueError("gf180mcu-pdk run record all_gates_pass disagrees")
    return raw


# --- Adapter ------------------------------------------------------------------


class Gf180mcuPdkAdapter:
    """Typed adapter for the pinned SKY130 ``gf180mcu_fd_sc_mcu7t5v0`` data slice."""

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
                reason=f"gf180mcu-pdk probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        payload = out / INPUT_FILE
        payload.write_text(default_input().model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver=PDK_NAME,
            readiness_level=2,
            reason="gf180mcu-pdk cell-data probe input prepared; no run yet.",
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
                reason="Prepared gf180mcu-pdk run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir).resolve()
        artifacts = dict(prepared.artifacts)
        input_path = Path(artifacts.get("input", out / INPUT_FILE))
        if not input_path.is_file():
            input_path = out / INPUT_FILE
        try:
            inputs = Gf180mcuPdkInput.model_validate_json(input_path.read_bytes())
        except (OSError, ValueError, ValidationError) as exc:
            return SimulationResult(
                status="failed",
                solver=PDK_NAME,
                readiness_level=prepared.readiness_level,
                reason=f"gf180mcu-pdk probe input is missing or invalid: {exc}",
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
                reason="gf180mcu-pdk probe input does not match the pinned case.",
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
                    "gf180mcu-pdk data not installed: "
                    f"{PDK_ENV_VAR} / {LAUNCHER_NAME} not found; install per "
                    "docs/integrations/plugins/070-gf180mcu-pdk.json"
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
                    "signal_polygons_inside": macro.signal_polygons_inside,
                }
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver=PDK_NAME,
                readiness_level=prepared.readiness_level,
                reason=f"gf180mcu-pdk data unreadable: {exc}",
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
                "gf180mcu-pdk probe executed: 4 gf180mcu_fd_sc_mcu7t5v0 cells, "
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
            solver_version=f"gf180mcu_fd_sc_mcu7t5v0@{LIBRARY_COMMIT[:12]}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> Gf180mcuPdkRunAssessment:
        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"gf180mcu-pdk run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise TypeError("gf180mcu-pdk run record is not a JSON object")
        return assess_gf180mcu_pdk_run(record)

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
                "sum of LEF SIZE areas of inv_1/nand2_1/and2_1/dffq_1 vs "
                "sum of their Liberty tt_025C_5v00 areas"
            ),
            target_value=target_value,
            target_unit="um^2",
            extracted_value=(float(extracted) if isinstance(extracted, (int, float)) else None),
            extracted_unit="um^2",
            error_percent=error_pct,
            tolerance_percent=AREA_REL_TOL * 100.0,
            status=status,
            solver=f"gf180mcu-pdk gf180mcu_fd_sc_mcu7t5v0@{LIBRARY_COMMIT[:12]} (stdlib LEF/Liberty-JSON parse)",
            command=" ".join(result.command) if result.command else None,
            input_files=([result.artifacts["input"]] if "input" in result.artifacts else []),
            output_files=(
                [result.artifacts["run_record"]] if "run_record" in result.artifacts else []
            ),
            parser="textlayout.solvers.gf180mcu_pdk_adapter.Gf180mcuPdkAdapter.parse",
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
            "schema": "textlayout.gf180mcu-pdk-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": PDK_NAME,
            "upstream_commit": UPSTREAM_COMMIT,
            "library_commit": LIBRARY_COMMIT,
            "source_pin": LIBRARY_COMMIT,
            "quantity": (
                "LEF SIZE area vs Liberty area, signal/power pin sets, "
                "GF018hv5v_mcu_sc7 site grid and tech-LEF routing WIDTH/PITCH for "
                "inv_1/nand2_1/and2_1/dffq_1"
            ),
            "gates": {"area_rel_tol": AREA_REL_TOL},
            "status": status.value,
            "parser": "textlayout.solvers.gf180mcu_pdk_adapter.Gf180mcuPdkAdapter.parse",
            "result": result.to_dict(),
        }
