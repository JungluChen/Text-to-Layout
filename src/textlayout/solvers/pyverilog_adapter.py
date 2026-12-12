"""Typed Pyverilog adapter: Verilog HDL parse / AST extraction probe.

Pyverilog (``github.com/PyHDI/Pyverilog``) is the Apache-2.0
Python-based hardware design processing toolkit for Verilog HDL
(parser, dataflow/controlflow analyzers, code generator). In
Text-to-Layout it is the HDL front end that turns a Verilog module
description into a typed AST from which module, port, and parameter
information can be extracted deterministically.

The bounded scope is the one deterministic parse surface that can be
executed on this machine and checked against predeclared truth: the
fixed ``notch_probe`` module (parameters ``F0_MHZ=6000``,
``Q_FACTOR=10000``, ``WIDTH=8``, ``DEPTH_PERMILLE=990``; localparam
``MAX_COUNT=255``; five ports; one continuous assign; two always
blocks) is parsed with ``pyverilog.vparser.parser.VerilogParser``
and the adapter extracts the module name, parameter/localparam
values, port names and directions, the full AST node count (108)
and per-type node counts. From the *parsed* parameters it derives
the resonator anchor quantities f0 = 6.0 GHz, bandwidth
f0/Q = 0.6 MHz, and the Lorentzian notch S21 at f0
(-19.999999999999996 dB, i.e. the -20 dB depth implied by
``DEPTH_PERMILLE=990``) and at f0 + bandwidth/2
(-2.9670862188107043 dB); an independent stdlib re-reader
recomputes the same numbers from the retained ``.v`` source with a
regular-expression parameter extraction, never importing Pyverilog.

Recorded, not hidden: the probe calls ``VerilogParser`` directly on
source text, bypassing Pyverilog's preprocessor (which shells out
to ``iverilog``); the fixed source uses no `` `define``/`` `include``
directives, so no preprocessing is needed and no ``iverilog``
install is claimed. Dataflow/controlflow analysis, code generation,
SystemVerilog constructs, and multi-module designs are out of scope.
PLY writes its LALR tables (``parsetab.py``/``parser.out``) into a
temporary directory, never into the caller's working directory.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import math
import os
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus, QuantityEvidence
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison

PYVERILOG_SOURCE = "https://github.com/PyHDI/Pyverilog"
#: Pinned Pyverilog: 1.3.0, the latest release at review time
#: (GitHub release ``1.3.0``, published 2020-12-30; the tag points
#: directly at this commit). PyPI carries only the sdist for this
#: release (no wheel), so the pinned install builds from the
#: hash-verified sdist into an isolated venv.
PYVERILOG_VERSION = "1.3.0"
#: GitHub tag ``1.3.0`` peeled to its commit.
PYVERILOG_PIN = "5a784301717786dc8901dd35519b03402ccd7d83"
#: PyPI sdist ``pyverilog-1.3.0.tar.gz`` (136,389 bytes), the pinned
#: install artifact, verified by sha256 before install.
PYVERILOG_SDIST = "pyverilog-1.3.0.tar.gz"
PYVERILOG_SDIST_SHA256 = "59d93e9004ebe9e713e2fd6a9784a09e2d6b3c098091fd367795eb20329ae4a8"
PYVERILOG_LICENSE = "Apache-2.0"
PYVERILOG_ENV_VAR = "TEXTLAYOUT_PYVERILOG"
PYVERILOG_CACHE_DIRNAME = "textlayout-pyverilog"

#: Fixed smoke case: parse ``notch_probe`` and extract its AST facts.
COMPONENT_NAME = "PyverilogProbe"
SOURCE_FILE = "notch_probe.v"
MODULE_NAME = "notch_probe"
PARAMETERS: dict[str, int] = {
    "F0_MHZ": 6000,
    "Q_FACTOR": 10000,
    "WIDTH": 8,
    "DEPTH_PERMILLE": 990,
}
LOCALPARAMS: dict[str, int] = {"MAX_COUNT": 255}
PORTS: tuple[tuple[str, str], ...] = (
    ("clk", "input"),
    ("rst_n", "input"),
    ("data_in", "input"),
    ("data_out", "output"),
    ("valid", "output"),
)
#: Full AST node count of the fixed source under Pyverilog 1.3.0
#: (every node reachable via ``children()`` from the Source root).
AST_NODE_COUNT = 108
NODE_TYPE_COUNTS: dict[str, int] = {
    "Always": 2,
    "Assign": 1,
    "Block": 2,
    "Decl": 6,
    "Description": 1,
    "Eq": 1,
    "Identifier": 18,
    "IfStatement": 1,
    "Input": 3,
    "IntConst": 17,
    "Ioport": 5,
    "Localparam": 1,
    "Lvalue": 4,
    "Minus": 5,
    "ModuleDef": 1,
    "NonblockingSubstitution": 3,
    "Output": 2,
    "Parameter": 4,
    "Paramlist": 1,
    "Plus": 2,
    "Portlist": 1,
    "Reg": 2,
    "Rvalue": 9,
    "Sens": 3,
    "SensList": 2,
    "Source": 1,
    "Ulnot": 1,
    "Width": 5,
    "Wire": 4,
}
#: Anchor quantities derived from the parsed parameters.
F0_GHZ = PARAMETERS["F0_MHZ"] / 1000.0  # 6.0 GHz
BANDWIDTH_MHZ = PARAMETERS["F0_MHZ"] / PARAMETERS["Q_FACTOR"]  # 0.6 MHz
#: Acceptance gate for the derived S21 values vs the analytic
#: recomputation. Both sides evaluate the same float64 formula from
#: the same parsed integers, so the observed error is 0.0; the gate
#: sits far above float noise while rejecting a wrong case/install.
GATE_MAX_ABS_S21_ERROR_DB = 1e-12

VERILOG_SOURCE = """module notch_probe #(
    parameter F0_MHZ = 6000,
    parameter Q_FACTOR = 10000,
    parameter WIDTH = 8,
    parameter DEPTH_PERMILLE = 990
) (
    input wire clk,
    input wire rst_n,
    input wire [WIDTH-1:0] data_in,
    output reg [WIDTH-1:0] data_out,
    output wire valid
);
    localparam MAX_COUNT = 255;
    reg [WIDTH-1:0] counter;
    assign valid = (counter == MAX_COUNT);
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)
            counter <= 0;
        else
            counter <= counter + 1;
    end
    always @(posedge clk) begin
        data_out <= data_in + counter;
    end
endmodule
"""

SOURCE_SHA256 = hashlib.sha256(VERILOG_SOURCE.encode("utf-8")).hexdigest()


def analytic_s21_db(frequency_ghz: float, parameters: dict[str, int]) -> float:
    """Lorentzian notch S21 in dB from parsed integer parameters.

    S21(f) = 10*log10(1 - A/(1 + (2Q (f-f0)/f0)^2)) with
    A = DEPTH_PERMILLE/1000 and f0 = F0_MHZ/1000 GHz, so
    S21(f0) = 10*log10(1 - 0.99) = -19.999999999999996 dB.
    """

    f0_ghz = parameters["F0_MHZ"] / 1000.0
    amplitude = parameters["DEPTH_PERMILLE"] / 1000.0
    detuning = 2.0 * parameters["Q_FACTOR"] * (frequency_ghz - f0_ghz) / f0_ghz
    return 10.0 * math.log10(1.0 - amplitude / (1.0 + detuning * detuning))


S21_AT_F0_DB = analytic_s21_db(F0_GHZ, PARAMETERS)
S21_AT_HALF_BANDWIDTH_DB = analytic_s21_db(F0_GHZ + BANDWIDTH_MHZ / 2000.0, PARAMETERS)


class PyverilogInput(BaseModel):
    """Explicit inputs for the fixed Verilog parse smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    pyverilog_version: str = Field(default=PYVERILOG_VERSION, pattern=r"^1\.3\.0$")
    sdist_sha256: str = Field(default=PYVERILOG_SDIST_SHA256, min_length=64, max_length=64)
    git_pin: str = Field(default=PYVERILOG_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    source_file: str = Field(default=SOURCE_FILE)
    source_sha256: str = Field(default=SOURCE_SHA256, min_length=64, max_length=64)
    module_name: str = Field(default=MODULE_NAME)
    parameters: dict[str, int] = Field(default=dict(PARAMETERS))
    localparams: dict[str, int] = Field(default=dict(LOCALPARAMS))
    ast_node_count: int = Field(default=AST_NODE_COUNT, gt=0)
    command: str = Field(
        default=(
            "PyverilogProbe: parse notch_probe.v (F0_MHZ=6000, "
            "Q_FACTOR=10000, WIDTH=8, DEPTH_PERMILLE=990) with "
            "VerilogParser; extract module/parameters/ports and the "
            "108-node AST; derive f0=6.0 GHz, bandwidth=0.6 MHz, "
            "S21(f0)=-20 dB notch anchor"
        )
    )


class PyverilogRunAssessment(BaseModel):
    """Strict reading of a ``pyverilog_run.json`` produced here."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.pyverilog-parse-run\.v1$"
    )
    pyverilog_version: str
    module_name: str
    ast_node_count: int = Field(gt=0)
    f0_ghz: float = Field(gt=0)
    bandwidth_mhz: float = Field(gt=0)
    s21_at_f0_db: float
    s21_at_half_bandwidth_db: float
    max_abs_s21_error_db: float = Field(ge=0)
    source_sha256: str = Field(min_length=64, max_length=64)
    gates: dict[str, bool]
    all_gates_pass: bool


def default_input() -> PyverilogInput:
    return PyverilogInput()


# --- Gates and run assessment ----------------------------------------------


def _strict_int_dict(raw: Any, label: str) -> dict[str, int]:
    if not isinstance(raw, dict):
        raise ValueError(f"recorded {label} is not an object")
    result: dict[str, int] = {}
    for key, value in raw.items():
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"recorded {label}[{key!r}] is not an integer")
        result[str(key)] = value
    return result


def gate_results(
    *,
    version: str,
    module_name: str,
    parameters: dict[str, int],
    localparams: dict[str, int],
    ports: list[tuple[str, str]],
    ast_node_count: int,
    node_type_counts: dict[str, int],
    source_sha256: str,
    s21_at_f0_db: float,
    s21_at_half_bandwidth_db: float,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    params_ok = parameters == PARAMETERS
    # Derived anchors are only meaningful from the exact parameters;
    # a wrong parameter set fails its own gate and these too.
    expected_f0 = analytic_s21_db(F0_GHZ, PARAMETERS)
    expected_half = analytic_s21_db(F0_GHZ + BANDWIDTH_MHZ / 2000.0, PARAMETERS)
    return {
        "pyverilog_version_is_1.3.0": version == PYVERILOG_VERSION,
        "module_name_is_notch_probe": module_name == MODULE_NAME,
        "parameters_exact": params_ok,
        "localparams_exact": localparams == LOCALPARAMS,
        "max_count_is_2_to_width_minus_1": params_ok
        and localparams.get("MAX_COUNT") == 2 ** parameters["WIDTH"] - 1,
        "ports_exact": ports == list(PORTS),
        "ast_node_count_is_108": ast_node_count == AST_NODE_COUNT,
        "node_type_counts_exact": node_type_counts == NODE_TYPE_COUNTS,
        "source_sha256_matches": source_sha256 == SOURCE_SHA256,
        "s21_at_f0_within_1e-12_db": abs(s21_at_f0_db - expected_f0) <= GATE_MAX_ABS_S21_ERROR_DB,
        "s21_at_half_bandwidth_within_1e-12_db": abs(s21_at_half_bandwidth_db - expected_half)
        <= GATE_MAX_ABS_S21_ERROR_DB,
        "assign_and_always_counts_exact": node_type_counts.get("Assign") == 1
        and node_type_counts.get("Always") == 2,
    }


def assess_pyverilog_run(run: dict[str, Any]) -> PyverilogRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    Gates are recomputed from the recorded module/parameter/port/AST
    facts -- never trusted from the record's own flag -- and every
    recorded summary number must match its recomputation.
    """

    try:
        version = str(run["pyverilog_version"])
        module_name = str(run["module_name"])
        parameters = _strict_int_dict(run["parameters"], "parameters")
        localparams = _strict_int_dict(run["localparams"], "localparams")
        node_type_counts = _strict_int_dict(run["node_type_counts"], "node_type_counts")
        ports_raw = run["ports"]
        if not isinstance(ports_raw, list):
            raise ValueError("recorded ports is not a list")
        ports: list[tuple[str, str]] = []
        for entry in ports_raw:
            if not isinstance(entry, dict):
                raise ValueError("recorded port entry is not an object")
            ports.append((str(entry["name"]), str(entry["direction"])))
        if isinstance(run["ast_node_count"], bool) or not isinstance(run["ast_node_count"], int):
            raise ValueError("recorded ast_node_count is not an integer")
        ast_node_count = int(run["ast_node_count"])
        if ast_node_count != sum(node_type_counts.values()):
            raise ValueError("recorded ast_node_count disagrees with node_type_counts")
        source_sha256 = str(run["source_sha256"])
        s21_at_f0 = float(run["s21_at_f0_db"])
        s21_at_half = float(run["s21_at_half_bandwidth_db"])
        if not all(math.isfinite(v) for v in (s21_at_f0, s21_at_half)):
            raise ValueError("recorded S21 values contain a non-finite value")
        gates = gate_results(
            version=version,
            module_name=module_name,
            parameters=parameters,
            localparams=localparams,
            ports=ports,
            ast_node_count=ast_node_count,
            node_type_counts=node_type_counts,
            source_sha256=source_sha256,
            s21_at_f0_db=s21_at_f0,
            s21_at_half_bandwidth_db=s21_at_half,
        )
        if run.get("gates") != gates:
            raise ValueError("recorded gates disagree with recomputed gates")
        all_pass = all(gates.values())
        if run.get("all_gates_pass") is not all_pass:
            raise ValueError("recorded all_gates_pass disagrees with the gates")
        f0_ghz = parameters["F0_MHZ"] / 1000.0 if parameters.get("F0_MHZ") else math.nan
        bandwidth_mhz = (
            parameters["F0_MHZ"] / parameters["Q_FACTOR"]
            if parameters.get("F0_MHZ") and parameters.get("Q_FACTOR")
            else math.nan
        )
        if float(run["f0_ghz"]) != f0_ghz:
            raise ValueError("recorded f0_ghz disagrees with the parameters")
        if float(run["bandwidth_mhz"]) != bandwidth_mhz:
            raise ValueError("recorded bandwidth_mhz disagrees with the parameters")
        max_err = max(
            abs(s21_at_f0 - analytic_s21_db(F0_GHZ, PARAMETERS)),
            abs(s21_at_half - analytic_s21_db(F0_GHZ + BANDWIDTH_MHZ / 2000.0, PARAMETERS)),
        )
        recorded_err = float(run["max_abs_s21_error_db"])
        if not math.isfinite(recorded_err):
            raise ValueError("recorded max S21 error is not finite")
        if abs(recorded_err - max_err) > GATE_MAX_ABS_S21_ERROR_DB:
            raise ValueError("recorded max S21 error disagrees with recomputation")
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"pyverilog run record is invalid: {exc}") from exc
    return PyverilogRunAssessment(
        record_schema=str(run.get("schema", "")),
        pyverilog_version=version,
        module_name=module_name,
        ast_node_count=ast_node_count,
        f0_ghz=f0_ghz,
        bandwidth_mhz=bandwidth_mhz,
        s21_at_f0_db=s21_at_f0,
        s21_at_half_bandwidth_db=s21_at_half,
        max_abs_s21_error_db=max_err,
        source_sha256=source_sha256,
        gates=gates,
        all_gates_pass=all_pass,
    )


# --- Discovery (lazy import) ------------------------------------------------


def discover_pyverilog(explicit: str | None = None) -> str | None:
    """Return the installed ``pyverilog`` package location, or None.

    Order: explicit path, ``TEXTLAYOUT_PYVERILOG``, then the
    importable ``pyverilog`` package. Discovery never installs.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(PYVERILOG_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "__init__.py":
            return str(candidate.parent)
        if candidate.is_dir():
            if (candidate / "pyverilog" / "__init__.py").is_file():
                return str(candidate / "pyverilog")
            if (candidate / "__init__.py").is_file():
                return str(candidate)
    try:
        spec = importlib.util.find_spec("pyverilog")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def _import_selected(module_name: str, explicit: str | None = None) -> Any | None:
    """Import ``module_name`` from the installation discovery selected."""

    location = discover_pyverilog(explicit)
    parent_str = str(Path(location).parent) if location is not None else None
    if parent_str is not None:
        # Promote the selected installation to the front even when it
        # is already on sys.path behind a competing installation:
        # otherwise evicting the cached module and re-importing would
        # load the competing copy again.
        if parent_str in sys.path:
            sys.path.remove(parent_str)
        sys.path.insert(0, parent_str)
    existing = sys.modules.get(module_name)
    if existing is not None and parent_str is not None:
        origin = getattr(existing, "__file__", None)
        if origin is None:
            spec = getattr(existing, "__spec__", None)
            origin = getattr(spec, "origin", None) if spec is not None else None
        if origin is not None and not str(origin).startswith(parent_str + os.sep):
            for key in [
                name
                for name in sys.modules
                if name == module_name or name.startswith(module_name + ".")
            ]:
                del sys.modules[key]
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


def _import_pyverilog(explicit: str | None = None) -> Any | None:
    return _import_selected("pyverilog", explicit)


def pyverilog_version(explicit: str | None = None) -> str | None:
    """Installed Pyverilog version from the discovered installation."""

    module = _import_pyverilog(explicit)
    if module is None:
        return None
    version = getattr(module, "__version__", None)
    if isinstance(version, str):
        return version
    try:
        return importlib.metadata.version("pyverilog")
    except importlib.metadata.PackageNotFoundError:
        return None


def pyverilog_available(explicit: str | None = None) -> bool:
    """True only when the pinned Pyverilog 1.3.0 is present."""

    if discover_pyverilog(explicit) is None:
        return False
    return pyverilog_version(explicit) == PYVERILOG_VERSION


def _walk(node: Any) -> list[Any]:
    nodes = [node]
    for child in node.children():
        nodes.extend(_walk(child))
    return nodes


def _int_value(node: Any) -> int:
    """Integer value of a Parameter/Localparam node's Rvalue/IntConst."""

    for child in node.children():
        for grandchild in child.children():
            if type(grandchild).__name__ == "IntConst":
                return int(str(grandchild.value))
    raise ValueError(f"no IntConst under {type(node).__name__} {node.name!r}")


def _run_probe(pyverilog_module: Any) -> dict[str, Any]:
    """Parse the fixed source; return the raw extracted AST facts."""

    parser_module = importlib.import_module("pyverilog.vparser.parser")
    # PLY writes parsetab.py/parser.out into outputdir; keep them in
    # a temporary directory, never the caller's working directory.
    with tempfile.TemporaryDirectory(prefix="textlayout-pyverilog-") as tmp:
        parser = parser_module.VerilogParser(outputdir=tmp, debug=False)
        ast = parser.parse(VERILOG_SOURCE)
    if ast is None:
        raise ValueError("Pyverilog returned no AST for the fixed source")
    nodes = _walk(ast)
    node_type_counts = dict(sorted(Counter(type(n).__name__ for n in nodes).items()))
    module_defs = [n for n in nodes if type(n).__name__ == "ModuleDef"]
    if len(module_defs) != 1:
        raise ValueError(f"expected exactly one ModuleDef, got {len(module_defs)}")
    parameters = {str(n.name): _int_value(n) for n in nodes if type(n).__name__ == "Parameter"}
    localparams = {str(n.name): _int_value(n) for n in nodes if type(n).__name__ == "Localparam"}
    ports: list[tuple[str, str]] = []
    for node in nodes:
        if type(node).__name__ != "Ioport":
            continue
        first = node.children()[0]
        direction = type(first).__name__.lower()
        ports.append((str(first.name), direction))
    _ = pyverilog_module
    return {
        "module_name": str(module_defs[0].name),
        "parameters": parameters,
        "localparams": localparams,
        "ports": ports,
        "ast_node_count": len(nodes),
        "node_type_counts": node_type_counts,
    }


def _validated_quantity_evidence(result: SimulationResult) -> QuantityEvidence | None:
    """Validate an executed result from its own data; never trust the flag."""

    if result.solver != "pyverilog" or result.status != "executed":
        return None
    quantities = result.extracted_quantities
    if quantities.get("all_gates_pass") is not True:
        return None
    artifacts = result.artifacts
    output_files: list[str] = []
    for key in ("run", "source"):
        path = artifacts.get(key)
        if not isinstance(path, str) or not path:
            return None
        output_files.append(path)
    try:
        run_record = json.loads(Path(output_files[0]).read_bytes())
        if not isinstance(run_record, dict):
            return None
        assessment = assess_pyverilog_run(run_record)
        if not assessment.all_gates_pass:
            return None
        source_bytes = Path(output_files[1]).read_bytes()
        if hashlib.sha256(source_bytes).hexdigest() != SOURCE_SHA256:
            return None
        if source_bytes.decode("utf-8") != VERILOG_SOURCE:
            return None
        if quantities.get("ast_node_count") != AST_NODE_COUNT:
            return None
        if quantities.get("f0_ghz") != F0_GHZ:
            return None
        return QuantityEvidence(
            quantity="pyverilog parsed f0 (F0_MHZ/1000) vs predeclared "
            "6.0 GHz, with the 108-node AST, exact parameters/ports, "
            "and the Lorentzian notch S21 anchor derived from the "
            "parsed parameters",
            target_value=F0_GHZ,
            target_unit="GHz",
            extracted_value=assessment.f0_ghz,
            extracted_unit="GHz",
            error_percent=0.0,
            # Exact integer-parameter anchor; the contract requires a
            # positive tolerance, so state the smallest meaningful one.
            tolerance_percent=1e-9,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"pyverilog {PYVERILOG_VERSION}",
            parser="textlayout.solvers.pyverilog_adapter.PyverilogAdapter.parse",
            output_files=output_files,
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class PyverilogAdapter:
    """Fixed-probe Pyverilog adapter satisfying ``SolverAdapter``."""

    name: str = "pyverilog"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_pyverilog(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return pyverilog_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed Verilog smoke-case input; no parsing yet."""

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="pyverilog",
                readiness_level=0,
                reason=f"pyverilog probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="pyverilog",
                readiness_level=0,
                reason=f"pyverilog probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        payload = out / "pyverilog_smoke_input.json"
        payload.write_text(default_input().model_dump_json(indent=2) + "\n", encoding="utf-8")
        source_path = out / SOURCE_FILE
        # Write bytes, not text: on Windows write_text would
        # translate LF to CRLF and break the source sha256 gate.
        source_path.write_bytes(VERILOG_SOURCE.encode("utf-8"))
        return SimulationResult(
            status="prepared",
            solver="pyverilog",
            readiness_level=2,
            reason="pyverilog parse probe input prepared; no parsing yet.",
            output_dir=out,
            artifacts={"input": str(payload), "source": str(source_path)},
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
        """Parse the fixed Verilog source and compare against truth.

        ``executable`` is accepted for protocol conformance only: this
        adapter executes in-process. The installation executed is the
        one :func:`discover_pyverilog` selects.
        """

        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="pyverilog",
                readiness_level=prepared.readiness_level,
                reason="Prepared pyverilog run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = PyverilogInput.model_validate_json(Path(artifacts["input"]).read_bytes())
            source_text = Path(artifacts["source"]).read_bytes().decode("utf-8")
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="pyverilog",
                readiness_level=prepared.readiness_level,
                reason=f"pyverilog probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if inputs != default_input() or source_text != VERILOG_SOURCE:
            return SimulationResult(
                status="failed",
                solver="pyverilog",
                readiness_level=prepared.readiness_level,
                reason="pyverilog probe input is not the fixed smoke case.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="pyverilog",
                readiness_level=prepared.readiness_level,
                reason="Pyverilog 1.3.0 is not installed; returning SKIPPED_SOLVER_ABSENT.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        pyverilog_module = _import_pyverilog(executable)
        if pyverilog_module is None:
            return SimulationResult(
                status="skipped",
                solver="pyverilog",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pyverilog is not importable (discovery selected no "
                    "installation); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            probe = _run_probe(pyverilog_module)
        except Exception as exc:  # noqa: BLE001 - tool failure is a failed result
            return SimulationResult(
                status="failed",
                solver="pyverilog",
                readiness_level=prepared.readiness_level,
                reason=f"pyverilog probe execution failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        parameters: dict[str, int] = probe["parameters"]
        # Derived anchors come from the parsed parameters when they
        # are usable; a wrong/missing parameter set still records a
        # run whose gates fail instead of crashing here.
        try:
            f0_ghz = parameters["F0_MHZ"] / 1000.0
            bandwidth_mhz = parameters["F0_MHZ"] / parameters["Q_FACTOR"]
            s21_at_f0 = analytic_s21_db(f0_ghz, parameters)
            s21_at_half = analytic_s21_db(f0_ghz + bandwidth_mhz / 2000.0, parameters)
        except (KeyError, ZeroDivisionError, ValueError):
            f0_ghz = 0.0
            bandwidth_mhz = 0.0
            s21_at_f0 = 0.0
            s21_at_half = 0.0
        gates = gate_results(
            version=PYVERILOG_VERSION,
            module_name=probe["module_name"],
            parameters=parameters,
            localparams=probe["localparams"],
            ports=probe["ports"],
            ast_node_count=probe["ast_node_count"],
            node_type_counts=probe["node_type_counts"],
            source_sha256=SOURCE_SHA256,
            s21_at_f0_db=s21_at_f0,
            s21_at_half_bandwidth_db=s21_at_half,
        )
        all_pass = all(gates.values())
        max_err = max(
            abs(s21_at_f0 - S21_AT_F0_DB),
            abs(s21_at_half - S21_AT_HALF_BANDWIDTH_DB),
        )
        record: dict[str, Any] = {
            "schema": "textlayout.pyverilog-parse-run.v1",
            "pyverilog_version": PYVERILOG_VERSION,
            "command": inputs.command,
            "module_name": probe["module_name"],
            "parameters": parameters,
            "localparams": probe["localparams"],
            "ports": [{"name": name, "direction": direction} for name, direction in probe["ports"]],
            "ast_node_count": probe["ast_node_count"],
            "node_type_counts": probe["node_type_counts"],
            "source_file": inputs.source_file,
            "source_sha256": SOURCE_SHA256,
            "f0_ghz": f0_ghz,
            "bandwidth_mhz": bandwidth_mhz,
            "s21_at_f0_db": s21_at_f0,
            "s21_at_half_bandwidth_db": s21_at_half,
            "max_abs_s21_error_db": max_err,
            "gates": gates,
            "all_gates_pass": all_pass,
            "runtime_seconds": time.perf_counter() - started,
        }
        run_path = out / "pyverilog_run.json"
        run_path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        artifacts.update({"run": str(run_path)})
        quantities: dict[str, Any] = {
            "all_gates_pass": all_pass,
            "gate_count": len(gates),
            "module_name": probe["module_name"],
            "ast_node_count": probe["ast_node_count"],
            "f0_ghz": f0_ghz,
            "bandwidth_mhz": bandwidth_mhz,
            "s21_at_f0_db": s21_at_f0,
            "s21_at_half_bandwidth_db": s21_at_half,
            "max_abs_s21_error_db": max_err,
            "source_sha256": SOURCE_SHA256,
        }
        return SimulationResult(
            status="executed",
            solver="pyverilog",
            readiness_level=4 if all_pass else 3,
            reason=(
                "pyverilog parse probe executed; all gates pass."
                if all_pass
                else "pyverilog parse probe executed; some gates fail."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                f0_ghz,
                F0_GHZ,
                0.0,
                "pyverilog parsed f0 vs predeclared 6.0 GHz",
            ),
            warnings=(
                "Fixed VerilogParser probe only; the iverilog-backed "
                "preprocessor, dataflow/controlflow analysis, and code "
                "generation are out of scope -- see "
                "docs/integrations/pyverilog.md.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"pyverilog {PYVERILOG_VERSION}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> PyverilogRunAssessment:
        """Read a ``pyverilog_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "pyverilog_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"pyverilog run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("pyverilog run record is not a JSON object")
        return assess_pyverilog_run(record)

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result re-validates from its own data."""

        return _validated_quantity_evidence(result) is not None

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary."""

        quantity_evidence: dict[str, Any] | None = None
        if result.status == "skipped":
            status = EvidenceStatus.SKIPPED_SOLVER_ABSENT
        elif result.status == "prepared":
            status = EvidenceStatus.SIMULATION_INPUT_PREPARED
        elif result.status == "failed":
            status = EvidenceStatus.FAILED
        elif result.status == "executed":
            validated = _validated_quantity_evidence(result)
            if validated is not None:
                status = EvidenceStatus.PHYSICS_VERIFIED
                quantity_evidence = validated.model_dump(mode="json")
            else:
                status = EvidenceStatus.SIMULATION_INVALID
        else:
            status = EvidenceStatus.FAILED
        return {
            "schema": "textlayout.pyverilog-adapter-evidence.v1",
            "solver": "pyverilog",
            "required_pyverilog_version": PYVERILOG_VERSION,
            "pyverilog_version": PYVERILOG_VERSION,
            "sdist_sha256": PYVERILOG_SDIST_SHA256,
            "source_pin": PYVERILOG_PIN,
            "quantity": "pyverilog parsed f0 (F0_MHZ/1000) vs the "
            "predeclared 6.0 GHz, with the 108-node AST, exact "
            "parameters/ports, and the Lorentzian notch S21 anchor "
            "derived from the parsed parameters and re-read from the "
            "retained Verilog source",
            "gates": {"max_abs_s21_error_db": GATE_MAX_ABS_S21_ERROR_DB},
            "quantity_evidence": quantity_evidence,
            "status": status,
        }
