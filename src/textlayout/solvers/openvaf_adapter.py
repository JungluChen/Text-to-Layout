"""Typed OpenVAF adapter: Verilog-A compile to OSDI + ngspice DC probe.

OpenVAF (``github.com/OpenVAF/OpenVAF-Reloaded``, the maintained
OpenVAF-reloaded fork of Pascal Kuthe's original
``github.com/pascalkuthe/OpenVAF``; the catalog ``source_hint``
``pascogroup/OpenVAF`` does not exist -- the GitHub API returns 404
for it) is a Verilog-A compiler, not a simulator: it compiles a
Verilog-A compact model into a shared library (``.osdi``) exposing
the Open Simulation Device Interface (OSDI), which a simulator such
as ngspice loads at run time. That compilation step is this item's
own capability, and it is what the probe exercises -- the ngspice
runs below only *load* the compiled models; the SPICE engine itself
is #051, and the Python programmatic layer over it is #053. The two
items therefore do not duplicate each other: #051 covers the native
batch engine on hand-written netlists, #053 covers building circuits
in Python, and this item covers compiling Verilog-A source into a
loadable device model.

The bounded scope is the one deterministic probe that can be
executed on this machine and checked against predeclared truth
with an independent re-read: two tiny Verilog-A compact models
compiled with the pinned OpenVAF-reloaded release, each loaded
into the pinned ngspice 47 batch binary (#051's isolated install)
for a DC sweep:

* ``resva`` -- a linear resistor (``I(p, n) <+ V(p, n) / r``,
  ``r = 1000 ohm``), DC sweep 0-5 V in 0.5 V steps (11 points).
  The predeclared truth is Ohm's law, ``I = V/R``; at 2.5 V the
  exact current is 2.5 mA.
* ``diodeva`` -- a Shockley diode (``I <+ is*(exp(V/(n*vt)) - 1)``,
  ``is = 1e-14 A``, ``n = 1``), DC sweep 0-0.7 V in 0.05 V steps
  (15 points) under tightened ngspice tolerances
  (``abstol=1e-15 vntol=1e-9 reltol=1e-9 gmin=1e-15``; with
  ngspice's default ``abstol=1e-12 A`` the two lowest-current
  points sit below the solver's absolute tolerance and deviate
  by up to 67% -- a solver tolerance, not a model error: the
  tight run reproduces the truth to 2.1e-15). The predeclared
  truth is the Shockley equation with the thermal voltage the
  compiled model itself uses: OpenVAF's bundled
  ``constants.vams`` selects the NIST1998 constants for
  backwards compatibility (``P_K = 1.3806503e-23``,
  ``P_Q = 1.602176462e-19``), so ``vt = P_K*T/P_Q`` at
  ``T = 300.15 K`` (27 C) is ``0.025864952917090102 V`` -- not the
  exact-SI ``0.025864925786328753 V``. The 2.8e-5 relative offset
  against SI constants is exactly that constants choice
  (verified: the fitted ``vt`` from the run equals the NIST1998
  value to all 15 printed digits), so the diode gate is judged
  against the NIST1998 Shockley values, and the SI comparison is
  recorded in the evidence as an explained difference, not a
  failure.

The compiled libraries expose OSDI 0.4 (``OSDI_VERSION_MAJOR=0``,
``OSDI_VERSION_MINOR=4``, one descriptor each -- read directly
from the produced ``.osdi`` files during the investigation; the
adapter itself does not dlopen solver output, it proves the
version indirectly: ngspice 47 accepts OSDI 0.3/0.4 and a
successful ``pre_osdi`` load bounds the version to those). The
ngspice netlists use the documented OSDI rules: ``pre_osdi`` in
``.control`` (load before parsing), instance names starting with
``N``, and ``.model`` naming the exact Verilog-A module name.

The adapter never imports or links OpenVAF: it invokes the
isolated ``openvaf-r`` binary and the isolated ngspice 47 binary
as subprocesses, parses the binary ngspice raw files with stdlib
only, and gates the numbers. Core works with OpenVAF absent:
``prepare()`` succeeds and ``execute()`` returns
``SKIPPED_SOLVER_ABSENT``.

Two OpenVAF-reloaded behaviours are recorded, not hidden: this
release build reports its own version as ``unknown``
(``openvaf-r --version`` prints ``OpenVAF-reloaded unknown``),
so the binary's identity is its sha256 pin, not a version
string; and the release carries no upstream ``SHA256SUMS`` file
(the URL returns 404), so the tarball pin is the release tag
plus the tarball sha256 observed on first download.

No BSIM/PSP/HICUM compact model, no AC/transient/noise analysis,
no Verilog-AMS behavioural model, no OSDI 0.5 model, no Xyce or
other simulator load, no GUI, and no full-toolkit claim is
covered.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import time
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
from textlayout.solvers.base import (
    require_artifact,
    run_subprocess,
)

OPENVAF_SOURCE = "https://github.com/OpenVAF/OpenVAF-Reloaded"
OPENVAF_ORIGINAL_SOURCE = "https://github.com/pascalkuthe/OpenVAF"
OPENVAF_HOMEPAGE = "https://openvaf.semimod.de"
#: Pinned release: OpenVAF-reloaded v24.0.2mob (2026-08-25), the
#: latest GitHub release (the only newer activity is the untagged
#: ``mob`` branch tip ``de3a3905fcbe591dc413b42909b1010cb68b40ec``,
#: 2026-12-02, which is unreleased, so the registry release is
#: pinned, not the tip). Tag commit
#: ``fdf2522b70f42793f64b1c72f0195c96dea0cc19``.
OPENVAF_VERSION = "v24.0.2mob"
OPENVAF_TAG_COMMIT = "fdf2522b70f42793f64b1c72f0195c96dea0cc19"
OPENVAF_MOB_TIP_COMMIT = "de3a3905fcbe591dc413b42909b1010cb68b40ec"
OPENVAF_TARBALL_SHA256 = "b12b7b1726d103e18c2588c3a1f91f8475cf03df8a3bde14d919797d221e3110"
OPENVAF_TARBALL_BYTES = 26226644
OPENVAF_BINARY_SHA256 = "ca1037be094cbfecb1249a1f220c9c390bc265015dd177ec27800ed365d6ef3a"
OPENVAF_BINARY_BYTES = 110161208
OPENVAF_LICENSE = "GPL-3.0"
OPENVAF_BINARY_NAME = "openvaf-r"
OPENVAF_ENV_VAR = "TEXTLAYOUT_OPENVAF"
OPENVAF_CACHE_DIRNAME = "textlayout-openvaf"
#: The Linux release binary is dynamically linked against
#: libLLVM.so.18.1 (upstream README: "the libllvm18 package on
#: Debian and Ubuntu"); the install script installs it when missing.
OPENVAF_LLVM_RUNTIME = "libLLVM.so.18.1"
#: The compiled models expose OSDI 0.4 (read directly from the
#: produced .osdi files; ngspice >=44 supports OSDI 0.3 & 0.4).
OSDI_VERSION_MAJOR = 0
OSDI_VERSION_MINOR = 4
#: ngspice 47 (#051) loads the compiled models: same pinned
#: SourceForge tarball, same isolated install, binary sha256 below.
NGSPICE_VERSION = "47"
NGSPICE_TARBALL_SHA256 = "894e649651f1838a14095e5a5439e7d3aa63e87ede14d283173fda4fcdef675f"
NGSPICE_BINARY_SHA256 = "df0aa47f493a4118ab36de21ac42d0d526e6b5ac93be524f0101598ed28f158a"
NGSPICE_ENV_VAR = "TEXTLAYOUT_NGSPICE"
NGSPICE_CACHE_DIRNAME = "textlayout-ngspice"

#: Fixed smoke case: the OpenVAF probe (``OpenVAFProbe``) -- two
#: Verilog-A compact models, each compiled to .osdi and DC-swept in
#: ngspice 47.
COMPONENT_NAME = "OpenVAFProbe"
INPUT_FILE = "openvaf_smoke_input.json"
RESVA_FILE = "resva.va"
DIODEVA_FILE = "diodeva.va"
RESVA_NETLIST_FILE = "resva_dc.cir"
DIODEVA_NETLIST_FILE = "diodeva_dc.cir"
RESVA_OSDI_FILE = "resva.osdi"
DIODEVA_OSDI_FILE = "diodeva.osdi"
RESVA_RAW_FILE = "resva_dc.raw"
DIODEVA_RAW_FILE = "diodeva_dc.raw"
RESULTS_FILE = "openvaf_probe_results.json"
RUN_RECORD_FILE = "openvaf_run.json"
RESISTANCE_OHM = 1000.0
RES_DC_START_V = 0.0
RES_DC_STOP_V = 5.0
RES_DC_STEP_V = 0.5
EXPECTED_RES_POINT_COUNT = 11
RES_TARGET_V = 2.5
DIODE_IS_A = 1e-14
DIODE_N = 1.0
#: Thermal voltage the compiled model itself uses: OpenVAF's bundled
#: constants.vams selects NIST1998 (LRM 2.2-2.3 backwards
#: compatibility): P_K = 1.3806503e-23, P_Q = 1.602176462e-19, at
#: T = 300.15 K (ngspice TEMP 27 C). vt = P_K*T/P_Q.
DIODE_P_K = 1.3806503e-23
DIODE_P_Q = 1.602176462e-19
DIODE_TEMP_K = 300.15
DIODE_VT_V = DIODE_P_K * DIODE_TEMP_K / DIODE_P_Q
#: Exact-SI thermal voltage, for the explained-difference record only
#: (the model does NOT use these constants).
DIODE_VT_SI_V = 0.025864925786328753
DIODE_DC_START_V = 0.0
DIODE_DC_STOP_V = 0.7
DIODE_DC_STEP_V = 0.05
EXPECTED_DIODE_POINT_COUNT = 15
DIODE_TARGET_TIMES_V = (0.5, 0.6, 0.7)
#: Gates: 1e-6 relative on both DC sweeps. The gates sit far above
#: the observed errors while still rejecting a wrong model, case,
#: or install (observed errors are recorded in the evidence pack
#: once the pinned install has run).
GATE_RES_MAX_REL_ERROR = 1e-6
GATE_DIODE_MAX_REL_ERROR = 1e-6
GATE_RES_TOLERANCE_PCT = GATE_RES_MAX_REL_ERROR * 100.0
GATE_DIODE_TOLERANCE_PCT = GATE_DIODE_MAX_REL_ERROR * 100.0
#: A selected sample must sit on its requested target voltage within
#: this tolerance before the target gates may pass. Float grid noise
#: is ~1e-16 V and a wrong grid point is >=0.01 V away, so 1e-9 V
#: separates "the sweep grid represents the target" from "the
#: nearest sample is a different voltage whose current would be
#: mislabelled as the target current" (PR #77 Codex review).
TARGET_VOLTAGE_TOLERANCE_V = 1e-9

#: The resistor Verilog-A compact model (compiled by openvaf-r).
RESVA_SOURCE = """`include "disciplines.vams"

module resva(p, n);
    inout p, n;
    electrical p, n;
    parameter real r = 1000.0 from (0:inf);
    analog begin
        I(p, n) <+ V(p, n) / r;
    end
endmodule
"""

#: The diode Verilog-A compact model (compiled by openvaf-r).
#: `P_K / `P_Q come from the bundled constants.vams (NIST1998).
DIODEVA_SOURCE = """`include "constants.vams"
`include "disciplines.vams"

module diodeva(a, c);
    inout a, c;
    electrical a, c;
    parameter real is = 1e-14 from (0:inf);
    parameter real n = 1.0 from (0:inf);
    branch (a, c) br;
    real vt;
    analog begin
        vt = `P_K * $temperature / `P_Q;
        I(br) <+ is * (exp(V(br) / (n * vt)) - 1.0);
    end
endmodule
"""

#: ngspice netlist loading the compiled resistor OSDI model.
RESVA_NETLIST = """* OpenVAF resva DC probe: OSDI resistor, R = 1 kOhm
V1 in 0 DC 1.0
.model rmodel resva r=1000
Nres in 0 rmodel
.control
pre_osdi ./resva.osdi
dc V1 0 5 0.5
write resva_dc.raw v(in) i(V1)
.endc
.end
"""

#: ngspice netlist loading the compiled diode OSDI model.
#: Tightened tolerances: with ngspice's default abstol=1e-12 A the
#: two lowest-current points (V = 0.05/0.10 V, I < 1e-12 A) sit
#: below the solver's absolute tolerance and deviate by up to 67%;
#: abstol=1e-15 makes the whole sweep exact to 2.1e-15.
DIODEVA_NETLIST = """* OpenVAF diodeva DC probe: Shockley diode, Is = 1e-14 A, n = 1
V1 in 0 DC 1.0
.model dmodel diodeva is=1e-14 n=1.0
Ndio in 0 dmodel
.control
pre_osdi ./diodeva.osdi
.options abstol=1e-15 vntol=1e-9 reltol=1e-9 gmin=1e-15
dc V1 0 0.7 0.05
write diodeva_dc.raw v(in) i(V1)
.endc
.end
"""


def rel_err(value: float, exact: float) -> float:
    """Relative error of ``value`` against ``exact`` (0 when both are 0)."""

    if exact == 0.0:
        return 0.0 if value == 0.0 else math.inf
    return abs(value - exact) / abs(exact)


def _fmt(value: float) -> str:
    """Shortest stable rendering used in failure messages."""

    return f"{value:.6g}"


def res_current_exact(voltage_v: float) -> float:
    """Exact Ohm's-law current ``V/R`` of the resistor probe."""

    return voltage_v / RESISTANCE_OHM


def diode_current_exact(voltage_v: float) -> float:
    """Exact Shockley current with the model's NIST1998 thermal voltage."""

    return DIODE_IS_A * (math.exp(voltage_v / (DIODE_N * DIODE_VT_V)) - 1.0)


class OpenVAFInput(BaseModel):
    """Explicit inputs for the fixed two-model DC smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    openvaf_version: str = Field(default=OPENVAF_VERSION, pattern=r"^v24\.0\.2mob$")
    tarball_sha256: str = Field(
        default=OPENVAF_TARBALL_SHA256, min_length=64, max_length=64
    )
    binary_sha256: str = Field(
        default=OPENVAF_BINARY_SHA256, min_length=64, max_length=64
    )
    ngspice_version: str = Field(default=NGSPICE_VERSION, pattern=r"^47$")
    ngspice_binary_sha256: str = Field(
        default=NGSPICE_BINARY_SHA256, min_length=64, max_length=64
    )
    component_name: str = Field(default=COMPONENT_NAME)
    resistance_ohm: float = Field(default=RESISTANCE_OHM, gt=0)
    res_dc_start_v: float = Field(default=RES_DC_START_V)
    res_dc_stop_v: float = Field(default=RES_DC_STOP_V, gt=0)
    res_dc_step_v: float = Field(default=RES_DC_STEP_V, gt=0)
    expected_res_point_count: int = Field(default=EXPECTED_RES_POINT_COUNT, gt=0)
    res_target_v: float = Field(default=RES_TARGET_V, gt=0)
    diode_is_a: float = Field(default=DIODE_IS_A, gt=0)
    diode_n: float = Field(default=DIODE_N, gt=0)
    diode_p_k: float = Field(default=DIODE_P_K, gt=0)
    diode_p_q: float = Field(default=DIODE_P_Q, gt=0)
    diode_temp_k: float = Field(default=DIODE_TEMP_K, gt=0)
    diode_vt_v: float = Field(default=DIODE_VT_V, gt=0)
    diode_dc_start_v: float = Field(default=DIODE_DC_START_V)
    diode_dc_stop_v: float = Field(default=DIODE_DC_STOP_V, gt=0)
    diode_dc_step_v: float = Field(default=DIODE_DC_STEP_V, gt=0)
    expected_diode_point_count: int = Field(default=EXPECTED_DIODE_POINT_COUNT, gt=0)
    diode_target_voltages_v: tuple[float, ...] = Field(default=DIODE_TARGET_TIMES_V)


class OpenVAFProbeResults(BaseModel):
    """Strict reading of an ``openvaf_probe_results.json`` document."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.openvaf-probe-results\.v1$",
    )
    openvaf_version: str = Field(pattern=r"^v24\.0\.2mob$")
    ngspice_version: str = Field(pattern=r"^47$")
    resva_osdi_sha256: str = Field(min_length=64, max_length=64)
    diodeva_osdi_sha256: str = Field(min_length=64, max_length=64)
    resva_source_sha256: str = Field(min_length=64, max_length=64)
    diodeva_source_sha256: str = Field(min_length=64, max_length=64)
    res_sweep_v: list[float] = Field(min_length=1)
    res_current_a: list[float] = Field(min_length=1)
    res_node_v: list[float] = Field(min_length=1)
    diode_sweep_v: list[float] = Field(min_length=1)
    diode_current_a: list[float] = Field(min_length=1)
    diode_node_v: list[float] = Field(min_length=1)


class OpenVAFRunAssessment(BaseModel):
    """Strict reading of an ``openvaf_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.openvaf-probe-run\.v1$"
    )
    openvaf_version: str = Field(pattern=r"^v24\.0\.2mob$")
    ngspice_version: str = Field(pattern=r"^47$")
    res_point_count: int = Field(ge=0)
    res_worst_rel_error: float = Field(ge=0)
    res_current_at_target_a: float = Field(ge=0)
    res_current_at_target_exact_a: float = Field(gt=0)
    res_target_rel_error: float = Field(ge=0)
    # Actual sweep voltage of the resistor sample selected as the
    # 2.5 V target (the record's ``res_target_voltage_v``).
    res_target_voltage_v: float
    diode_point_count: int = Field(ge=0)
    diode_worst_rel_error: float = Field(ge=0)
    diode_target_values_a: list[float] = Field(min_length=1)
    diode_target_exact_a: list[float] = Field(min_length=1)
    diode_target_rel_errors: list[float] = Field(min_length=1)
    # Actual sweep voltages of the samples selected as the diode
    # targets, when the record carries them (records produced before
    # the PR #77 Codex follow-up do not; see assess_openvaf_run).
    diode_sample_voltages_v: list[float] | None = None
    resva_osdi_sha256: str = Field(min_length=64, max_length=64)
    diodeva_osdi_sha256: str = Field(min_length=64, max_length=64)
    res_raw_sha256: str = Field(min_length=64, max_length=64)
    diode_raw_sha256: str = Field(min_length=64, max_length=64)
    results_sha256: str = Field(min_length=64, max_length=64)
    results_bytes: int = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> OpenVAFInput:
    """The one predeclared smoke case, from the module-level truth."""

    return OpenVAFInput()


@dataclass(frozen=True, slots=True)
class OpenVAFDcTrace:
    """A DC sweep (sweep voltage, node voltage, source current) read back."""

    sweep_v: tuple[float, ...]
    node_v: tuple[float, ...]
    current_a: tuple[float, ...]

    @property
    def sample_count(self) -> int:
        return len(self.sweep_v)


@dataclass(frozen=True, slots=True)
class OpenVAFResAnalysis:
    """Resistor DC sweep quantities compared against Ohm's law."""

    sample_count: int
    worst_rel_error: float
    worst_rel_error_voltage_v: float
    target_voltage_v: float
    target_current_a: float
    target_exact_a: float
    target_rel_error: float


@dataclass(frozen=True, slots=True)
class OpenVAFDiodeAnalysis:
    """Diode DC sweep quantities compared against the Shockley equation."""

    sample_count: int
    worst_rel_error: float
    worst_rel_error_voltage_v: float
    target_voltages_v: tuple[float, ...]
    # Actual sweep voltages of the samples selected as the targets:
    # the target values are currents at these voltages, so they may
    # only be reported as the target currents when each sample sits
    # on its target (see the voltage-match gate in gate_results).
    sample_voltages_v: tuple[float, ...]
    target_values_a: tuple[float, ...]
    target_exact_a: tuple[float, ...]
    target_rel_errors: tuple[float, ...]
    worst_target_rel_error: float


@dataclass(frozen=True, slots=True)
class OpenVAFAnalysis:
    """The combined resistor + diode analysis of one OpenVAFProbe run."""

    res: OpenVAFResAnalysis
    diode: OpenVAFDiodeAnalysis


def parse_ngspice_raw_dc(data: bytes) -> OpenVAFDcTrace:
    """Parse one ngspice binary raw DC file (sweep, node, source current).

    The file is an ASCII header up to ``Binary:`` followed by
    little-endian float64 values, ``No. Variables`` per point. Raises
    ``ValueError`` on a non-binary file, a wrong variable count or
    names, a non-finite value, a non-increasing sweep, or a node
    voltage that does not match the sweep (the voltage source forces
    the node, so any mismatch means the wrong file was read).
    """

    marker = b"Binary:\n"
    idx = data.find(marker)
    if idx < 0:
        raise ValueError("ngspice raw file has no Binary: section")
    try:
        header = data[:idx].decode("ascii")
    except UnicodeDecodeError as exc:
        raise ValueError(f"ngspice raw header is not ASCII: {exc}") from exc
    nvars: int | None = None
    npoints: int | None = None
    flags: str | None = None
    var_names: list[str] = []
    in_variables = False
    for line in header.splitlines():
        stripped = line.strip()
        if stripped.startswith("No. Variables:"):
            nvars = int(stripped.split(":", 1)[1].strip())
        elif stripped.startswith("No. Points:"):
            npoints = int(stripped.split(":", 1)[1].strip())
        elif stripped.startswith("Flags:"):
            flags = stripped.split(":", 1)[1].strip()
        elif stripped == "Variables:":
            in_variables = True
        elif in_variables:
            parts = stripped.split()
            if len(parts) >= 2:
                var_names.append(parts[1])
    if nvars != 3:
        raise ValueError(f"ngspice raw file has {nvars} variables, expected 3")
    if flags != "real":
        raise ValueError(f"ngspice raw file flags are {flags!r}, expected 'real'")
    if var_names != ["v(v-sweep)", "v(in)", "i(v1)"]:
        raise ValueError(f"ngspice raw file variables are {var_names!r}")
    if npoints is None or npoints < 1:
        raise ValueError("ngspice raw file has no point count")
    body = data[idx + len(marker):]
    if len(body) < npoints * nvars * 8:
        raise ValueError("ngspice raw file binary section is truncated")
    values = struct.unpack(f"<{npoints * nvars}d", body[: npoints * nvars * 8])
    sweep = tuple(values[i * 3] for i in range(npoints))
    node = tuple(values[i * 3 + 1] for i in range(npoints))
    # ngspice reports the source current entering the positive
    # terminal; the resistor/diode current leaves the node, so the
    # comparison uses the magnitude.
    current = tuple(abs(values[i * 3 + 2]) for i in range(npoints))
    for label, series in (
        ("sweep voltage", sweep),
        ("node voltage", node),
        ("source current", current),
    ):
        if not all(math.isfinite(value) for value in series):
            raise ValueError(f"ngspice raw {label} series has a non-finite value")
    if any(sweep[i + 1] <= sweep[i] for i in range(len(sweep) - 1)):
        raise ValueError("ngspice raw sweep voltage is not strictly increasing")
    for v_sweep, v_node in zip(sweep, node):
        if abs(v_node - v_sweep) > 1e-9:
            raise ValueError(
                f"ngspice raw node voltage {v_node} does not match "
                f"sweep voltage {v_sweep}"
            )
    return OpenVAFDcTrace(sweep_v=sweep, node_v=node, current_a=current)


def parse_openvaf_results(data: bytes) -> tuple[OpenVAFDcTrace, OpenVAFDcTrace]:
    """Parse and strictly validate a probe results JSON document.

    Raises ``ValueError`` on a non-JSON document, a wrong schema or
    version, mismatched series lengths, a non-finite value, or a
    non-increasing sweep coordinate. The traces are returned
    unmodified; gating happens in :func:`analyse_res` /
    :func:`analyse_diode` / :func:`gate_results`.
    """

    try:
        raw = json.loads(data)
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"openvaf results are not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("openvaf results are not a JSON object")
    try:
        results = OpenVAFProbeResults.model_validate(
            {
                "schema": raw.get("schema"),
                "openvaf_version": raw.get("openvaf_version"),
                "ngspice_version": raw.get("ngspice_version"),
                "resva_osdi_sha256": raw.get("resva_osdi_sha256"),
                "diodeva_osdi_sha256": raw.get("diodeva_osdi_sha256"),
                "resva_source_sha256": raw.get("resva_source_sha256"),
                "diodeva_source_sha256": raw.get("diodeva_source_sha256"),
                "res_sweep_v": (raw.get("res") or {}).get("sweep_v"),
                "res_current_a": (raw.get("res") or {}).get("current_a"),
                "res_node_v": (raw.get("res") or {}).get("node_v"),
                "diode_sweep_v": (raw.get("diode") or {}).get("sweep_v"),
                "diode_current_a": (raw.get("diode") or {}).get("current_a"),
                "diode_node_v": (raw.get("diode") or {}).get("node_v"),
            }
        )
    except (TypeError, ValueError, ValidationError) as exc:
        raise ValueError(f"openvaf results are missing or invalid: {exc}") from exc
    if results.ngspice_version != NGSPICE_VERSION:
        raise ValueError(
            f"openvaf results report ngspice {results.ngspice_version}, "
            f"expected {NGSPICE_VERSION}"
        )
    if not (
        len(results.res_sweep_v)
        == len(results.res_current_a)
        == len(results.res_node_v)
    ):
        raise ValueError("openvaf resistor series have mismatched lengths")
    if not (
        len(results.diode_sweep_v)
        == len(results.diode_current_a)
        == len(results.diode_node_v)
    ):
        raise ValueError("openvaf diode series have mismatched lengths")
    for label, series in (
        ("resistor sweep", results.res_sweep_v),
        ("resistor current", results.res_current_a),
        ("resistor node", results.res_node_v),
        ("diode sweep", results.diode_sweep_v),
        ("diode current", results.diode_current_a),
        ("diode node", results.diode_node_v),
    ):
        if not all(math.isfinite(value) for value in series):
            raise ValueError(f"openvaf {label} series has a non-finite value")
    for label, sweep in (
        ("resistor", results.res_sweep_v),
        ("diode", results.diode_sweep_v),
    ):
        if any(sweep[i + 1] <= sweep[i] for i in range(len(sweep) - 1)):
            raise ValueError(f"openvaf {label} sweep is not strictly increasing")
    return (
        OpenVAFDcTrace(
            sweep_v=tuple(results.res_sweep_v),
            node_v=tuple(results.res_node_v),
            current_a=tuple(results.res_current_a),
        ),
        OpenVAFDcTrace(
            sweep_v=tuple(results.diode_sweep_v),
            node_v=tuple(results.diode_node_v),
            current_a=tuple(results.diode_current_a),
        ),
    )


def analyse_res(trace: OpenVAFDcTrace) -> OpenVAFResAnalysis:
    """Compare a resistor DC sweep against Ohm's law ``I = V/R``."""

    worst = 0.0
    worst_v = trace.sweep_v[0]
    for voltage, current in zip(trace.sweep_v, trace.current_a):
        err = rel_err(current, res_current_exact(voltage))
        if err > worst:
            worst, worst_v = err, voltage
    target_idx = min(
        range(trace.sample_count),
        key=lambda i: abs(trace.sweep_v[i] - RES_TARGET_V),
    )
    target_v = trace.sweep_v[target_idx]
    target_i = trace.current_a[target_idx]
    # The exact current is the truth at the selected sample's actual
    # voltage; the voltage-match gate (see gate_results) is what
    # requires that sample to sit on the requested target before the
    # gates may pass (PR #77 Codex review).
    target_exact = res_current_exact(target_v)
    return OpenVAFResAnalysis(
        sample_count=trace.sample_count,
        worst_rel_error=worst,
        worst_rel_error_voltage_v=worst_v,
        target_voltage_v=target_v,
        target_current_a=target_i,
        target_exact_a=target_exact,
        target_rel_error=rel_err(target_i, target_exact),
    )


def analyse_diode(trace: OpenVAFDcTrace) -> OpenVAFDiodeAnalysis:
    """Compare a diode DC sweep against the Shockley equation."""

    worst = 0.0
    worst_v = trace.sweep_v[0]
    for voltage, current in zip(trace.sweep_v, trace.current_a):
        err = rel_err(current, diode_current_exact(voltage))
        if err > worst:
            worst, worst_v = err, voltage
    values: list[float] = []
    samples: list[float] = []
    exacts: list[float] = []
    errors: list[float] = []
    for target_v in DIODE_TARGET_TIMES_V:
        idx = min(
            range(trace.sample_count),
            key=lambda i: abs(trace.sweep_v[i] - target_v),
        )
        got = trace.current_a[idx]
        samples.append(trace.sweep_v[idx])
        # The exact current is the truth at the selected sample's
        # actual voltage; the sample voltages are recorded alongside
        # so the voltage-match gate (see gate_results) can require
        # each sample to sit on its requested target before the gates
        # may pass (PR #77 Codex review).
        exact = diode_current_exact(trace.sweep_v[idx])
        values.append(got)
        exacts.append(exact)
        errors.append(rel_err(got, exact))
    return OpenVAFDiodeAnalysis(
        sample_count=trace.sample_count,
        worst_rel_error=worst,
        worst_rel_error_voltage_v=worst_v,
        target_voltages_v=DIODE_TARGET_TIMES_V,
        sample_voltages_v=tuple(samples),
        target_values_a=tuple(values),
        target_exact_a=tuple(exacts),
        target_rel_errors=tuple(errors),
        worst_target_rel_error=max(errors),
    )


def analyse_traces(res: OpenVAFDcTrace, diode: OpenVAFDcTrace) -> OpenVAFAnalysis:
    """Analyse one resistor trace and one diode trace together."""

    return OpenVAFAnalysis(res=analyse_res(res), diode=analyse_diode(diode))


def gate_results(analysis: OpenVAFAnalysis) -> dict[str, bool]:
    """Judge the resistor + diode analysis against the predeclared gates."""

    res = analysis.res
    diode = analysis.diode
    return {
        "res_point_count_is_11": res.sample_count == EXPECTED_RES_POINT_COUNT,
        "res_current_within_1e-6": res.worst_rel_error <= GATE_RES_MAX_REL_ERROR,
        "res_current_at_2p5v_within_1e-6": (
            res.target_rel_error <= GATE_RES_MAX_REL_ERROR
        ),
        # The target currents are only the 2.5 V / 0.5-0.7 V currents
        # when the selected samples sit on those voltages: a sweep
        # grid that misses a target must fail here, not pass with
        # another voltage's current mislabelled as the target's
        # (PR #77 Codex review).
        "res_target_voltage_is_2p5v": (
            abs(res.target_voltage_v - RES_TARGET_V) <= TARGET_VOLTAGE_TOLERANCE_V
        ),
        "diode_point_count_is_15": diode.sample_count == EXPECTED_DIODE_POINT_COUNT,
        "diode_current_within_1e-6": diode.worst_rel_error <= GATE_DIODE_MAX_REL_ERROR,
        "diode_target_currents_within_1e-6": (
            diode.worst_target_rel_error <= GATE_DIODE_MAX_REL_ERROR
        ),
        "diode_target_voltages_match": all(
            abs(sample - target) <= TARGET_VOLTAGE_TOLERANCE_V
            for sample, target in zip(diode.sample_voltages_v, diode.target_voltages_v)
        ),
    }


def assess_openvaf_run(run: dict[str, Any]) -> OpenVAFRunAssessment:
    """Validate a run record and recompute its gates from its numbers.

    The recorded ``all_gates_pass`` flag, the ``gate_results``
    entries, and the recorded relative errors are never trusted on
    their own: the relative errors are recomputed from the recorded
    quantities against the predeclared Ohm / Shockley truth, the
    gates are recomputed from those, and the assessment's
    ``all_gates_pass`` is true only when the recomputation passes,
    the recorded flag is true, and the recorded gate entries agree.
    A tampered record therefore assesses as failed, never as passed.
    A structurally missing or mistyped record raises ``ValueError``.
    """

    try:
        results = run["results"]
        gate_results_record = run["gate_results"]
        raw = OpenVAFRunAssessment.model_validate(
            {
                "schema": run["schema"],
                "openvaf_version": run["openvaf_version"],
                "ngspice_version": run["ngspice_version"],
                "res_point_count": run["res_point_count"],
                "res_worst_rel_error": results["res_worst_rel_error"],
                "res_current_at_target_a": results["res_current_at_target_a"],
                "res_current_at_target_exact_a": results[
                    "res_current_at_target_exact_a"
                ],
                "res_target_rel_error": results["res_target_rel_error"],
                "res_target_voltage_v": results["res_target_voltage_v"],
                "diode_point_count": run["diode_point_count"],
                "diode_worst_rel_error": results["diode_worst_rel_error"],
                "diode_target_values_a": results["diode_target_values_a"],
                "diode_target_exact_a": results["diode_target_exact_a"],
                "diode_target_rel_errors": results["diode_target_rel_errors"],
                "diode_sample_voltages_v": results.get("diode_sample_voltages_v"),
                "resva_osdi_sha256": run["resva_osdi_sha256"],
                "diodeva_osdi_sha256": run["diodeva_osdi_sha256"],
                "res_raw_sha256": run["res_raw_sha256"],
                "diode_raw_sha256": run["diode_raw_sha256"],
                "results_sha256": run["results_sha256"],
                "results_bytes": run["results_bytes"],
                "return_code": results["return_code"],
                "solver_success": results["solver_success"],
                "all_gates_pass": run["all_gates_pass"],
            }
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"openvaf run record is missing or invalid: {exc}") from exc
    recomputed_rel = {
        "res_target_rel_error": rel_err(
            raw.res_current_at_target_a, raw.res_current_at_target_exact_a
        ),
    }

    # The worst-error figures cannot be recomputed from the record
    # alone (the record stores only the maxima, not the sweeps), so
    # they are carried as recorded -- but the gates that depend on
    # them are only trusted together with the recomputable target
    # checks and the recorded gate entries.
    # The recorded diode exacts were computed at the sweep-grid
    # voltages (0.7000000000000001, not the literal 0.7), so they
    # agree with the literal-target recomputation only to a few ulps:
    # compare with a 1e-12 relative tolerance, not bit equality.
    # The resistor target (2.5 V on a 0.5 V grid) is exact in binary,
    # but the same tolerance is used for uniformity.
    def _close(got: float, want: float) -> bool:
        return abs(got - want) <= 1e-12 * max(abs(want), 1e-300)

    diode_exacts_ok = all(
        _close(exact, diode_current_exact(voltage))
        for exact, voltage in zip(raw.diode_target_exact_a, DIODE_TARGET_TIMES_V)
    )
    if raw.diode_sample_voltages_v is not None:
        diode_voltages_match = len(raw.diode_sample_voltages_v) == len(
            DIODE_TARGET_TIMES_V
        ) and all(
            abs(sample - target) <= TARGET_VOLTAGE_TOLERANCE_V
            for sample, target in zip(raw.diode_sample_voltages_v, DIODE_TARGET_TIMES_V)
        )
    else:
        # Pre-fix records carry no sample voltages. The exacts check
        # is the equivalent guard for them: those exacts were
        # computed at the sample voltages, so they match the
        # literal-target exacts only when the samples sit on the
        # targets (a 0.01 V offset already shifts the current ~47%).
        diode_voltages_match = diode_exacts_ok
    recomputed_gates = {
        "res_point_count_is_11": raw.res_point_count == EXPECTED_RES_POINT_COUNT,
        "res_current_within_1e-6": raw.res_worst_rel_error <= GATE_RES_MAX_REL_ERROR,
        "res_current_at_2p5v_within_1e-6": (
            recomputed_rel["res_target_rel_error"] <= GATE_RES_MAX_REL_ERROR
        ),
        "res_target_voltage_is_2p5v": (
            abs(raw.res_target_voltage_v - RES_TARGET_V) <= TARGET_VOLTAGE_TOLERANCE_V
        ),
        "diode_point_count_is_15": (
            raw.diode_point_count == EXPECTED_DIODE_POINT_COUNT
        ),
        "diode_current_within_1e-6": (
            raw.diode_worst_rel_error <= GATE_DIODE_MAX_REL_ERROR
        ),
        "diode_target_currents_within_1e-6": all(
            rel_err(got, exact) <= GATE_DIODE_MAX_REL_ERROR
            for got, exact in zip(
                raw.diode_target_values_a, raw.diode_target_exact_a
            )
        ),
        "diode_target_voltages_match": diode_voltages_match,
    }
    # A recorded entry must agree with the recomputation when it is
    # present. Entries added after a record was produced (the
    # voltage-match gates, new in the PR #77 Codex follow-up) are
    # legitimately absent from older records, so absence is not
    # disagreement -- the recomputed gates govern the verdict either
    # way, so a missing entry can never mint a pass on its own.
    entries_agree = all(
        gate_results_record.get(key, value) == value
        for key, value in recomputed_gates.items()
    )
    truth_ok = (
        raw.openvaf_version == OPENVAF_VERSION
        and raw.ngspice_version == NGSPICE_VERSION
        and _close(
            raw.res_current_at_target_exact_a, res_current_exact(RES_TARGET_V)
        )
        and diode_exacts_ok
        and raw.return_code == 0
        and raw.solver_success is True
    )
    passes = bool(
        raw.all_gates_pass and truth_ok and entries_agree and all(recomputed_gates.values())
    )
    return OpenVAFRunAssessment.model_validate(
        {
            "schema": run["schema"],
            "openvaf_version": raw.openvaf_version,
            "ngspice_version": raw.ngspice_version,
            "res_point_count": raw.res_point_count,
            "res_worst_rel_error": raw.res_worst_rel_error,
            "res_current_at_target_a": raw.res_current_at_target_a,
            "res_current_at_target_exact_a": raw.res_current_at_target_exact_a,
            "res_target_rel_error": recomputed_rel["res_target_rel_error"],
            "res_target_voltage_v": raw.res_target_voltage_v,
            "diode_point_count": raw.diode_point_count,
            "diode_worst_rel_error": raw.diode_worst_rel_error,
            "diode_target_values_a": raw.diode_target_values_a,
            "diode_target_exact_a": raw.diode_target_exact_a,
            "diode_target_rel_errors": [
                rel_err(got, exact)
                for got, exact in zip(
                    raw.diode_target_values_a, raw.diode_target_exact_a
                )
            ],
            "diode_sample_voltages_v": raw.diode_sample_voltages_v,
            "resva_osdi_sha256": raw.resva_osdi_sha256,
            "diodeva_osdi_sha256": raw.diodeva_osdi_sha256,
            "res_raw_sha256": raw.res_raw_sha256,
            "diode_raw_sha256": raw.diode_raw_sha256,
            "results_sha256": raw.results_sha256,
            "results_bytes": raw.results_bytes,
            "return_code": raw.return_code,
            "solver_success": raw.solver_success,
            "all_gates_pass": passes,
        }
    )


def _resolve_prefix_dir(value: str) -> Path | None:
    """Resolve an OpenVAF install prefix directory to its binary.

    A prefix lays out as ``$PREFIX/bin/openvaf-r``; a bare
    ``bin/openvaf-r`` inside the directory is also accepted.
    """

    candidate = Path(value).expanduser()
    if not candidate.is_dir():
        return None
    for sub in (
        "bin/openvaf-r",
        "bin/openvaf-r.exe",
        "openvaf-r",
        "openvaf-r.exe",
    ):
        sub_candidate = candidate / sub
        if sub_candidate.is_file() and os.access(sub_candidate, os.X_OK):
            return sub_candidate
    return None


def _locate_openvaf(explicit: str | None = None) -> str | None:
    """Locate the ``openvaf-r`` executable without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path (a binary, an install-prefix directory, or a
    ``PATH`` name), ``TEXTLAYOUT_OPENVAF`` (same forms), ``openvaf-r``
    on ``PATH``, then the repository ``.tools`` tree and every
    ``$HOME/.cache/textlayout-*`` directory. The current interpreter
    is not a discovery surface. Returns the path string, or ``None``
    when nothing is located.
    """

    for value in (explicit, os.environ.get(OPENVAF_ENV_VAR) if explicit is None else None):
        if not value:
            continue
        candidate = Path(value).expanduser()
        if candidate.is_file():
            return str(candidate)
        resolved_prefix = _resolve_prefix_dir(value)
        if resolved_prefix is not None:
            return str(resolved_prefix)
        resolved = shutil.which(value)
        if resolved:
            return resolved
        return None
    for name in (OPENVAF_BINARY_NAME, OPENVAF_BINARY_NAME + ".exe"):
        resolved = shutil.which(name)
        if resolved:
            return resolved
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for pattern in (
            OPENVAF_BINARY_NAME,
            f"*/{OPENVAF_BINARY_NAME}",
            f"*/bin/{OPENVAF_BINARY_NAME}",
            f"*/*/{OPENVAF_BINARY_NAME}",
            OPENVAF_BINARY_NAME + ".exe",
            f"*/{OPENVAF_BINARY_NAME}.exe",
            f"*/bin/{OPENVAF_BINARY_NAME}.exe",
            f"*/*/{OPENVAF_BINARY_NAME}.exe",
        ):
            for candidate in sorted(root.glob(pattern)):
                try:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return str(candidate)
                except OSError:
                    continue
    return None


def discover_openvaf(explicit: str | None = None) -> str | None:
    """Return the discovered ``openvaf-r`` path, or ``None``.

    Discovery never installs, downloads, or executes an OpenVAF workload.
    """

    try:
        return _locate_openvaf(explicit)
    except (OSError, ValueError):
        return None


def openvaf_binary_matches_pin(path: str) -> bool:
    """True only when the binary at ``path`` has the pinned sha256.

    This release build reports its own version as ``unknown``
    (``openvaf-r --version`` prints ``OpenVAF-reloaded unknown``),
    so the sha256 pin is the binary's identity check.
    """

    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest() == OPENVAF_BINARY_SHA256
    except OSError:
        return False


def openvaf_runs(explicit: str | None = None) -> bool:
    """True when the discovered binary runs ``--version`` with exit 0."""

    binary = discover_openvaf(explicit)
    if binary is None:
        return False
    try:
        completed = subprocess.run(
            [binary, "--version"],
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def openvaf_available(explicit: str | None = None) -> bool:
    """True only when the pinned openvaf-r and ngspice 47 are discoverable."""

    binary = discover_openvaf(explicit)
    if binary is None or not openvaf_binary_matches_pin(binary):
        return False
    return ngspice_available()


_NGSPICE_VERSION_RE = re.compile(rb"ngspice-(\d+)")


def _locate_ngspice(explicit: str | None = None) -> str | None:
    """Locate the ``ngspice`` executable (the #051 install) without a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path (a binary, an install-prefix directory, or a
    ``PATH`` name), ``TEXTLAYOUT_NGSPICE`` (same forms), ``ngspice``
    on ``PATH``, then the repository ``.tools`` tree and every
    ``$HOME/.cache/textlayout-*`` directory.
    """

    for value in (explicit, os.environ.get(NGSPICE_ENV_VAR) if explicit is None else None):
        if not value:
            continue
        candidate = Path(value).expanduser()
        if candidate.is_file():
            return str(candidate)
        if candidate.is_dir():
            for sub in (
                "bin/ngspice",
                "bin/ngspice.exe",
                "ngspice",
                "ngspice.exe",
            ):
                sub_candidate = candidate / sub
                if sub_candidate.is_file() and os.access(sub_candidate, os.X_OK):
                    return str(sub_candidate)
            return None
        resolved = shutil.which(value)
        if resolved:
            return resolved
        return None
    resolved = shutil.which("ngspice")
    if resolved:
        return resolved
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for pattern in (
            "ngspice",
            "*/ngspice",
            "*/bin/ngspice",
            "*/*/ngspice",
        ):
            for candidate in sorted(root.glob(pattern)):
                try:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return str(candidate)
                except OSError:
                    continue
    return None


def discover_ngspice(explicit: str | None = None) -> str | None:
    """Return the discovered ``ngspice`` path, or ``None``."""

    try:
        return _locate_ngspice(explicit)
    except (OSError, ValueError):
        return None


def ngspice_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered binary (``--version``), or None.

    The banner reads ``ngspice-47 : Circuit level simulation program``
    (``--version`` prints the banner and exits 0); the version is the
    ``47`` part.
    """

    executable = discover_ngspice(explicit)
    if executable is None:
        return None
    try:
        completed = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _NGSPICE_VERSION_RE.search((completed.stdout or b"") + (completed.stderr or b""))
    if match is None:
        return None
    return match.group(1).decode("ascii")


def ngspice_available(explicit: str | None = None) -> bool:
    """True only when the pinned ngspice 47 binary is discoverable."""

    if discover_ngspice(explicit) is None:
        return False
    return ngspice_version(explicit) == NGSPICE_VERSION


class OpenVAFAdapter:
    """Typed adapter for pinned OpenVAF-reloaded v24.0.2mob + ngspice 47."""

    name = "openvaf"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_openvaf(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return openvaf_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed two-model DC smoke-case inputs; no OpenVAF run here.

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
                solver="openvaf",
                readiness_level=0,
                reason=f"openvaf probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="openvaf",
                readiness_level=0,
                reason=f"openvaf probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / INPUT_FILE
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        resva_path = out / RESVA_FILE
        resva_path.write_text(RESVA_SOURCE, encoding="utf-8")
        diodeva_path = out / DIODEVA_FILE
        diodeva_path.write_text(DIODEVA_SOURCE, encoding="utf-8")
        res_netlist_path = out / RESVA_NETLIST_FILE
        res_netlist_path.write_text(RESVA_NETLIST, encoding="utf-8")
        diode_netlist_path = out / DIODEVA_NETLIST_FILE
        diode_netlist_path.write_text(DIODEVA_NETLIST, encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="openvaf",
            readiness_level=2,
            reason="openvaf two-model DC probe input prepared; no openvaf run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "resva": str(resva_path),
                "diodeva": str(diodeva_path),
                "resva_netlist": str(res_netlist_path),
                "diodeva_netlist": str(diode_netlist_path),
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
        """Compile both Verilog-A models and DC-sweep them in ngspice 47."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="openvaf",
                readiness_level=prepared.readiness_level,
                reason="Prepared openvaf run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        # Resolve the output directory: prepare() may have been given a
        # relative path, and every path the child processes see must be
        # anchored at it (a relative path would otherwise be resolved
        # against a child's working directory, which IS the output
        # directory, but the .osdi references in the netlists are
        # relative to it too -- resolve once, absolutely, here).
        out = Path(prepared.output_dir).resolve()
        artifacts = dict(prepared.artifacts)
        input_path = Path(artifacts.get("input", out / INPUT_FILE))
        if not input_path.is_file():
            input_path = out / INPUT_FILE
        try:
            # Validate only: the run is driven by the retained input
            # file, not by a re-parsed model.
            OpenVAFInput.model_validate_json(input_path.read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="openvaf",
                readiness_level=prepared.readiness_level,
                reason=f"openvaf probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        artifacts["input"] = str(input_path.resolve())
        input_path = input_path.resolve()
        for key, filename, source in (
            ("resva", RESVA_FILE, RESVA_SOURCE),
            ("diodeva", DIODEVA_FILE, DIODEVA_SOURCE),
            ("resva_netlist", RESVA_NETLIST_FILE, RESVA_NETLIST),
            ("diodeva_netlist", DIODEVA_NETLIST_FILE, DIODEVA_NETLIST),
        ):
            file_path = Path(artifacts.get(key, out / filename))
            if not file_path.is_file():
                file_path = out / filename
                file_path.write_text(source, encoding="utf-8")
            artifacts[key] = str(file_path.resolve())
        # Resolve the openvaf-r binary once and use that resolved path
        # for probing, execution, and hashing: a bare PATH name or an
        # install-prefix directory must never reach the hash step.
        openvaf = discover_openvaf(executable)
        if openvaf is not None:
            openvaf = str(Path(openvaf).absolute())
        ngspice = discover_ngspice()
        if ngspice is not None:
            ngspice = str(Path(ngspice).absolute())
        if (
            openvaf is None
            or not openvaf_binary_matches_pin(openvaf)
            or ngspice is None
            or ngspice_version(ngspice) != NGSPICE_VERSION
        ):
            return SimulationResult(
                status="skipped",
                solver="openvaf",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned openvaf-r v24.0.2mob with its ngspice 47 "
                    "loader is not installed; returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        res_osdi_path = out / RESVA_OSDI_FILE
        diode_osdi_path = out / DIODEVA_OSDI_FILE
        res_raw_path = out / RESVA_RAW_FILE
        diode_raw_path = out / DIODEVA_RAW_FILE
        results_path = out / RESULTS_FILE
        record_path = out / RUN_RECORD_FILE
        # A re-run must never inherit the previous run's output: remove
        # any stale compiled models, raw files, results JSON and run
        # record before launching, so a zero-exit launch that writes
        # nothing is reported as failed instead of re-promoting the
        # old traces.
        for stale in (
            res_osdi_path,
            diode_osdi_path,
            res_raw_path,
            diode_raw_path,
            results_path,
            record_path,
        ):
            try:
                stale.unlink()
            except FileNotFoundError:
                pass
        started = time.perf_counter()
        commands: list[tuple[str, ...]] = []
        try:
            res_compile = run_subprocess(
                [openvaf, str(out / RESVA_FILE), "-o", str(res_osdi_path)],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="openvaf-resva",
            )
            commands.append(res_compile.command)
            diode_compile = run_subprocess(
                [openvaf, str(out / DIODEVA_FILE), "-o", str(diode_osdi_path)],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="openvaf-diodeva",
            )
            commands.append(diode_compile.command)
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="openvaf",
                readiness_level=prepared.readiness_level,
                reason=(
                    "openvaf compile step timed out; partial output "
                    "retained in openvaf logs."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=tuple(commands[0]) if commands else (),
            )
        if res_compile.returncode != 0 or diode_compile.returncode != 0:
            failed = (
                "resva"
                if res_compile.returncode != 0
                else "diodeva"
            )
            code = (
                res_compile.returncode
                if res_compile.returncode != 0
                else diode_compile.returncode
            )
            return SimulationResult(
                status="failed",
                solver="openvaf",
                readiness_level=prepared.readiness_level,
                reason=(
                    f"openvaf compile of {failed} exited with return code "
                    f"{code}; see openvaf-{failed}.stdout.txt / "
                    f"openvaf-{failed}.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=res_compile.command
                if res_compile.returncode != 0
                else diode_compile.command,
                return_code=code,
                runtime_seconds=time.perf_counter() - started,
                solver_version=f"openvaf-r {OPENVAF_VERSION}",
            )
        artifacts["openvaf_resva_stdout"] = str(res_compile.stdout_path)
        artifacts["openvaf_resva_stderr"] = str(res_compile.stderr_path)
        artifacts["openvaf_diodeva_stdout"] = str(diode_compile.stdout_path)
        artifacts["openvaf_diodeva_stderr"] = str(diode_compile.stderr_path)
        try:
            require_artifact(res_osdi_path, "resva OSDI shared library")
            require_artifact(diode_osdi_path, "diodeva OSDI shared library")
            res_osdi_bytes = res_osdi_path.read_bytes()
            diode_osdi_bytes = diode_osdi_path.read_bytes()
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="openvaf",
                readiness_level=prepared.readiness_level,
                reason=f"openvaf compiled output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=diode_compile.command,
                return_code=0,
                runtime_seconds=time.perf_counter() - started,
                solver_version=f"openvaf-r {OPENVAF_VERSION}",
            )
        try:
            res_sim = run_subprocess(
                [ngspice, "-b", str(out / RESVA_NETLIST_FILE)],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="ngspice-resva",
            )
            commands.append(res_sim.command)
            diode_sim = run_subprocess(
                [ngspice, "-b", str(out / DIODEVA_NETLIST_FILE)],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="ngspice-diodeva",
            )
            commands.append(diode_sim.command)
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="openvaf",
                readiness_level=prepared.readiness_level,
                reason=(
                    "ngspice DC sweep timed out; partial output retained "
                    "in ngspice logs."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=tuple(commands[-1]) if commands else (),
            )
        runtime = time.perf_counter() - started
        artifacts["ngspice_resva_stdout"] = str(res_sim.stdout_path)
        artifacts["ngspice_resva_stderr"] = str(res_sim.stderr_path)
        artifacts["ngspice_diodeva_stdout"] = str(diode_sim.stdout_path)
        artifacts["ngspice_diodeva_stderr"] = str(diode_sim.stderr_path)
        artifacts["resva_osdi"] = str(res_osdi_path)
        artifacts["diodeva_osdi"] = str(diode_osdi_path)
        return_code = res_sim.returncode or diode_sim.returncode
        if return_code != 0:
            failed = "resva" if res_sim.returncode != 0 else "diodeva"
            code = res_sim.returncode if res_sim.returncode != 0 else diode_sim.returncode
            return SimulationResult(
                status="failed",
                solver="openvaf",
                readiness_level=prepared.readiness_level,
                reason=(
                    f"ngspice DC sweep of {failed} exited with return code "
                    f"{code}; see ngspice-{failed}.stdout.txt / "
                    f"ngspice-{failed}.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=res_sim.command
                if res_sim.returncode != 0
                else diode_sim.command,
                return_code=code,
                runtime_seconds=runtime,
                solver_version=f"openvaf-r {OPENVAF_VERSION}",
            )
        try:
            require_artifact(res_raw_path, "resva DC raw file")
            require_artifact(diode_raw_path, "diodeva DC raw file")
            res_raw_bytes = res_raw_path.read_bytes()
            diode_raw_bytes = diode_raw_path.read_bytes()
            res_trace = parse_ngspice_raw_dc(res_raw_bytes)
            diode_trace = parse_ngspice_raw_dc(diode_raw_bytes)
            analysis = analyse_traces(res_trace, diode_trace)
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="openvaf",
                readiness_level=prepared.readiness_level,
                reason=f"openvaf output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=diode_sim.command,
                return_code=return_code,
                runtime_seconds=runtime,
                solver_version=f"openvaf-r {OPENVAF_VERSION}",
            )
        gates = gate_results(analysis)
        all_pass = all(gates.values())
        res = analysis.res
        diode = analysis.diode
        openvaf_sha256 = hashlib.sha256(Path(openvaf).read_bytes()).hexdigest()
        ngspice_sha256 = hashlib.sha256(Path(ngspice).read_bytes()).hexdigest()
        res_osdi_sha256 = hashlib.sha256(res_osdi_bytes).hexdigest()
        diode_osdi_sha256 = hashlib.sha256(diode_osdi_bytes).hexdigest()
        # Hash the ACTUAL files passed to the subprocesses -- the
        # retained .va/.cir files in the output directory, which may
        # have been edited after preparation -- never the
        # module-level templates: recording template hashes for
        # edited inputs breaks provenance and reproducibility, and
        # conflicts with the reproducible-input verdict invariant
        # (PR #77 Codex review). These are the exact paths the
        # compile and simulate commands above were given.
        resva_source_sha256 = hashlib.sha256((out / RESVA_FILE).read_bytes()).hexdigest()
        diodeva_source_sha256 = hashlib.sha256((out / DIODEVA_FILE).read_bytes()).hexdigest()
        res_netlist_sha256 = hashlib.sha256((out / RESVA_NETLIST_FILE).read_bytes()).hexdigest()
        diode_netlist_sha256 = hashlib.sha256((out / DIODEVA_NETLIST_FILE).read_bytes()).hexdigest()
        results_doc = {
            "schema": "textlayout.openvaf-probe-results.v1",
            "openvaf_version": OPENVAF_VERSION,
            "ngspice_version": NGSPICE_VERSION,
            "resva_osdi_sha256": res_osdi_sha256,
            "diodeva_osdi_sha256": diode_osdi_sha256,
            "resva_source_sha256": resva_source_sha256,
            "diodeva_source_sha256": diodeva_source_sha256,
            "res": {
                "sweep_v": list(res_trace.sweep_v),
                "node_v": list(res_trace.node_v),
                "current_a": list(res_trace.current_a),
            },
            "diode": {
                "sweep_v": list(diode_trace.sweep_v),
                "node_v": list(diode_trace.node_v),
                "current_a": list(diode_trace.current_a),
            },
        }
        results_bytes = (json.dumps(results_doc, indent=2) + "\n").encode("utf-8")
        results_path.write_bytes(results_bytes)
        record = {
            "schema": "textlayout.openvaf-probe-run.v1",
            "engine": (
                f"openvaf-r {OPENVAF_VERSION} OpenVAFProbe: two Verilog-A "
                "compact models compiled to OSDI 0.4 shared libraries and "
                "DC-swept in ngspice 47 -- resva linear resistor "
                "(R 1 kOhm, I = V/R, DC 0-5 V in 0.5 V steps, 11 points) "
                "and diodeva Shockley diode (Is 1e-14 A, n 1, DC 0-0.7 V "
                "in 0.05 V steps, 15 points, tightened ngspice "
                "tolerances); resistor currents compared against Ohm's "
                "law, diode currents against the Shockley equation with "
                "the NIST1998 thermal voltage vt = 0.025864952917090102 V "
                "the compiled model itself uses"
            ),
            "producer": "textlayout.solvers.openvaf_adapter.OpenVAFAdapter.execute",
            "openvaf_version": OPENVAF_VERSION,
            "openvaf_tag_commit": OPENVAF_TAG_COMMIT,
            "openvaf_tarball_sha256": OPENVAF_TARBALL_SHA256,
            "openvaf_binary_sha256": openvaf_sha256,
            "openvaf_binary": openvaf,
            "ngspice_version": NGSPICE_VERSION,
            "ngspice_binary_sha256": ngspice_sha256,
            "ngspice_binary": ngspice,
            "component_name": COMPONENT_NAME,
            "resva_file": RESVA_FILE,
            "diodeva_file": DIODEVA_FILE,
            "resva_netlist_file": RESVA_NETLIST_FILE,
            "diodeva_netlist_file": DIODEVA_NETLIST_FILE,
            "resva_osdi_file": RESVA_OSDI_FILE,
            "diodeva_osdi_file": DIODEVA_OSDI_FILE,
            "resva_osdi_sha256": res_osdi_sha256,
            "diodeva_osdi_sha256": diode_osdi_sha256,
            "resva_osdi_bytes": len(res_osdi_bytes),
            "diodeva_osdi_bytes": len(diode_osdi_bytes),
            "osdi_version_major": OSDI_VERSION_MAJOR,
            "osdi_version_minor": OSDI_VERSION_MINOR,
            "res_raw_sha256": hashlib.sha256(res_raw_bytes).hexdigest(),
            "diode_raw_sha256": hashlib.sha256(diode_raw_bytes).hexdigest(),
            "res_raw_bytes": len(res_raw_bytes),
            "diode_raw_bytes": len(diode_raw_bytes),
            "command": [list(command) for command in commands],
            "results_sha256": hashlib.sha256(results_bytes).hexdigest(),
            "results_bytes": len(results_bytes),
            "res_point_count": res.sample_count,
            "diode_point_count": diode.sample_count,
            "results": {
                "res_worst_rel_error": res.worst_rel_error,
                "res_worst_rel_error_voltage_v": res.worst_rel_error_voltage_v,
                "res_current_at_target_a": res.target_current_a,
                "res_current_at_target_exact_a": res.target_exact_a,
                "res_target_rel_error": res.target_rel_error,
                "res_target_voltage_v": res.target_voltage_v,
                "diode_worst_rel_error": diode.worst_rel_error,
                "diode_worst_rel_error_voltage_v": diode.worst_rel_error_voltage_v,
                "diode_target_voltages_v": list(diode.target_voltages_v),
                "diode_sample_voltages_v": list(diode.sample_voltages_v),
                "diode_target_values_a": list(diode.target_values_a),
                "diode_target_exact_a": list(diode.target_exact_a),
                "diode_target_rel_errors": list(diode.target_rel_errors),
                "diode_worst_target_rel_error": diode.worst_target_rel_error,
                "return_code": return_code,
                "solver_success": return_code == 0,
                "runtime_seconds": runtime,
            },
            "gates": {
                "res_max_rel_error": GATE_RES_MAX_REL_ERROR,
                "diode_max_rel_error": GATE_DIODE_MAX_REL_ERROR,
                "note": (
                    "the gates sit far above the observed errors on the "
                    "pinned v24.0.2mob / ngspice 47 install on Linux "
                    "while still rejecting a wrong model, case, or "
                    "install; the observed errors are recorded in the "
                    "evidence pack."
                ),
            },
            "gate_results": gates,
            "all_gates_pass": all_pass,
            "input_file_hashes": {
                INPUT_FILE: hashlib.sha256(
                    Path(artifacts["input"]).read_bytes()
                ).hexdigest(),
                RESVA_FILE: resva_source_sha256,
                DIODEVA_FILE: diodeva_source_sha256,
                RESVA_NETLIST_FILE: res_netlist_sha256,
                DIODEVA_NETLIST_FILE: diode_netlist_sha256,
            },
            "output_file_hashes": {
                RESULTS_FILE: hashlib.sha256(results_bytes).hexdigest(),
                RESVA_OSDI_FILE: res_osdi_sha256,
                DIODEVA_OSDI_FILE: diode_osdi_sha256,
                RESVA_RAW_FILE: hashlib.sha256(res_raw_bytes).hexdigest(),
                DIODEVA_RAW_FILE: hashlib.sha256(diode_raw_bytes).hexdigest(),
            },
        }
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        artifacts["run_record"] = str(record_path)
        artifacts["output_results"] = str(results_path)
        artifacts["res_raw"] = str(res_raw_path)
        artifacts["diode_raw"] = str(diode_raw_path)
        quantities: dict[str, Any] = {
            "res_point_count": res.sample_count,
            "res_worst_rel_error": res.worst_rel_error,
            "res_worst_rel_error_voltage_v": res.worst_rel_error_voltage_v,
            "res_current_at_target_a": res.target_current_a,
            "res_current_at_target_exact_a": res.target_exact_a,
            "res_target_rel_error": res.target_rel_error,
            "res_target_voltage_v": res.target_voltage_v,
            "diode_point_count": diode.sample_count,
            "diode_worst_rel_error": diode.worst_rel_error,
            "diode_worst_rel_error_voltage_v": diode.worst_rel_error_voltage_v,
            "diode_target_voltages_v": list(diode.target_voltages_v),
            "diode_sample_voltages_v": list(diode.sample_voltages_v),
            "diode_target_values_a": list(diode.target_values_a),
            "diode_target_exact_a": list(diode.target_exact_a),
            "diode_target_rel_errors": list(diode.target_rel_errors),
            "diode_worst_target_rel_error": diode.worst_target_rel_error,
            "resva_osdi_sha256": res_osdi_sha256,
            "diodeva_osdi_sha256": diode_osdi_sha256,
            "res_raw_sha256": hashlib.sha256(res_raw_bytes).hexdigest(),
            "diode_raw_sha256": hashlib.sha256(diode_raw_bytes).hexdigest(),
            "results_sha256": hashlib.sha256(results_bytes).hexdigest(),
            "results_bytes": len(results_bytes),
            "return_code": return_code,
            "all_gates_pass": all_pass,
        }
        return SimulationResult(
            status="executed",
            solver="openvaf",
            readiness_level=4 if all_pass else 3,
            reason=(
                "openvaf-r v24.0.2mob two-model DC probe executed; the "
                "compiled OSDI resistor and diode currents agree with "
                "the predeclared Ohm's-law and Shockley values within "
                "the gates."
                if all_pass
                else "openvaf-r v24.0.2mob two-model DC probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                res.target_current_a,
                res.target_exact_a,
                GATE_RES_TOLERANCE_PCT,
                "|I| of the OpenVAF-compiled OSDI resistor at V=2.5 V vs exact V/R = 2.5 mA",
            ),
            warnings=(
                (
                    "Fixed two-model DC probe only; not a BSIM/PSP/HICUM "
                    "compact model, AC/transient/noise analysis, "
                    "Verilog-AMS behavioural model, OSDI 0.5 model, Xyce "
                    "load, GUI, or full-toolkit claim."
                ),
            ),
            command=tuple(commands[-1]) if commands else (),
            return_code=return_code,
            runtime_seconds=runtime,
            solver_version=f"openvaf-r {OPENVAF_VERSION}",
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

    def parse(self, output: Path) -> OpenVAFRunAssessment:
        """Read an ``openvaf_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"openvaf run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise TypeError("openvaf run record is not a JSON object")
        return assess_openvaf_run(record)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        """Build the shared-contract record for one extracted quantity.

        The contract's validator enforces what a bare
        ``all_gates_pass`` flag cannot: a verified claim needs a named
        solver and parser, a finite extracted value, a computed
        in-tolerance error, and existing non-empty solver output files
        on disk.
        """

        quantities = result.extracted_quantities
        current = quantities.get("res_current_at_target_a")
        exact = quantities.get("res_current_at_target_exact_a")
        # Recompute the error from the extracted value itself: the
        # target comparison is a stale record of the run, so trusting
        # its error_pct would let a tampered current stay verified.
        if (
            isinstance(current, (int, float))
            and isinstance(exact, (int, float))
            and math.isfinite(current)
            and math.isfinite(exact)
            and exact != 0
        ):
            error_pct: float | None = rel_err(float(current), float(exact)) * 100.0
        else:
            error_pct = None
        return QuantityEvidence(
            quantity=(
                "|I| of the OpenVAF-compiled OSDI resistor at V=2.5 V "
                "vs the exact V/R = 2.5 mA"
            ),
            target_value=(float(exact) if isinstance(exact, (int, float)) else None),
            target_unit="A",
            extracted_value=(current if isinstance(current, (int, float)) else None),
            extracted_unit="A",
            error_percent=error_pct,
            tolerance_percent=GATE_RES_TOLERANCE_PCT,
            status=status,
            solver=f"openvaf-r {OPENVAF_VERSION}",
            command=" ".join(result.command) if result.command else None,
            input_files=[
                result.artifacts[key]
                for key in ("input", "resva", "diodeva")
                if key in result.artifacts
            ],
            output_files=(
                [result.artifacts["output_results"]]
                if "output_results" in result.artifacts
                else []
            ),
            parser="textlayout.solvers.openvaf_adapter.OpenVAFAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        The mutable ``all_gates_pass`` summary flag is never trusted on
        its own: verification also requires an in-tolerance target
        comparison and a ``QuantityEvidence`` that the shared evidence
        contract accepts -- which in turn requires a finite extracted
        current and existing non-empty solver output on disk. Deleting
        the results JSON after execution therefore un-verifies the run.
        """

        if result.solver != "openvaf" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        try:
            self._quantity_evidence(result, EvidenceStatus.PHYSICS_VERIFIED)
        except (EvidenceError, ValidationError):
            # Pydantic wraps the validator's EvidenceError in a
            # ValidationError; either one means the contract refuses
            # the claim, so the result is not verified.
            return False
        return True

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the pinned OpenVAF-reloaded v24.0.2mob
        compiles two Verilog-A compact models (a 1 kOhm resistor and
        a Shockley diode, Is 1e-14 A, n 1) to OSDI 0.4 shared
        libraries, which ngspice 47 loads and DC-sweeps; the
        resistor currents agree with Ohm's law and the diode
        currents with the Shockley equation (NIST1998 thermal
        voltage) within the stated gates. No BSIM/PSP/HICUM compact
        model, AC/transient/noise analysis, Verilog-AMS behavioural
        model, OSDI 0.5 model, Xyce load, GUI, or full-toolkit claim
        is implied.
        """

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
            "schema": "textlayout.openvaf-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "openvaf",
            "required_openvaf_version": OPENVAF_VERSION,
            "openvaf_version": OPENVAF_VERSION,
            "openvaf_tarball_sha256": OPENVAF_TARBALL_SHA256,
            "openvaf_binary_sha256": OPENVAF_BINARY_SHA256,
            "ngspice_version": NGSPICE_VERSION,
            "ngspice_binary_sha256": NGSPICE_BINARY_SHA256,
            "source_pin": OPENVAF_TARBALL_SHA256,
            "quantity": (
                "|I| of the OpenVAF-compiled OSDI resistor at V=2.5 V "
                "vs the exact V/R = 2.5 mA, with the diode DC sweep vs "
                "the Shockley equation (NIST1998 vt)"
            ),
            "gates": {
                "res_max_rel_error": GATE_RES_MAX_REL_ERROR,
                "diode_max_rel_error": GATE_DIODE_MAX_REL_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.openvaf_adapter.OpenVAFAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "COMPONENT_NAME",
    "DIODEVA_FILE",
    "DIODEVA_NETLIST",
    "DIODEVA_NETLIST_FILE",
    "DIODEVA_OSDI_FILE",
    "DIODEVA_RAW_FILE",
    "DIODEVA_SOURCE",
    "DIODE_DC_START_V",
    "DIODE_DC_STEP_V",
    "DIODE_DC_STOP_V",
    "DIODE_IS_A",
    "DIODE_N",
    "DIODE_P_K",
    "DIODE_P_Q",
    "DIODE_TARGET_TIMES_V",
    "DIODE_TEMP_K",
    "DIODE_VT_SI_V",
    "DIODE_VT_V",
    "TARGET_VOLTAGE_TOLERANCE_V",
    "EXPECTED_DIODE_POINT_COUNT",
    "EXPECTED_RES_POINT_COUNT",
    "GATE_DIODE_MAX_REL_ERROR",
    "GATE_DIODE_TOLERANCE_PCT",
    "GATE_RES_MAX_REL_ERROR",
    "GATE_RES_TOLERANCE_PCT",
    "INPUT_FILE",
    "NGSPICE_BINARY_SHA256",
    "NGSPICE_CACHE_DIRNAME",
    "NGSPICE_ENV_VAR",
    "NGSPICE_TARBALL_SHA256",
    "NGSPICE_VERSION",
    "OPENVAF_BINARY_BYTES",
    "OPENVAF_BINARY_NAME",
    "OPENVAF_BINARY_SHA256",
    "OPENVAF_CACHE_DIRNAME",
    "OPENVAF_ENV_VAR",
    "OPENVAF_LICENSE",
    "OPENVAF_LLVM_RUNTIME",
    "OPENVAF_MOB_TIP_COMMIT",
    "OPENVAF_ORIGINAL_SOURCE",
    "OPENVAF_SOURCE",
    "OPENVAF_TAG_COMMIT",
    "OPENVAF_TARBALL_BYTES",
    "OPENVAF_TARBALL_SHA256",
    "OPENVAF_VERSION",
    "OSDI_VERSION_MAJOR",
    "OSDI_VERSION_MINOR",
    "RESISTANCE_OHM",
    "RESVA_FILE",
    "RESVA_NETLIST",
    "RESVA_NETLIST_FILE",
    "RESVA_OSDI_FILE",
    "RESVA_RAW_FILE",
    "RESVA_SOURCE",
    "RES_DC_START_V",
    "RES_DC_STEP_V",
    "RES_DC_STOP_V",
    "RES_TARGET_V",
    "RESULTS_FILE",
    "RUN_RECORD_FILE",
    "OpenVAFAdapter",
    "OpenVAFAnalysis",
    "OpenVAFDcTrace",
    "OpenVAFDiodeAnalysis",
    "OpenVAFInput",
    "OpenVAFProbeResults",
    "OpenVAFResAnalysis",
    "OpenVAFRunAssessment",
    "analyse_diode",
    "analyse_res",
    "analyse_traces",
    "assess_openvaf_run",
    "default_input",
    "diode_current_exact",
    "discover_ngspice",
    "discover_openvaf",
    "gate_results",
    "ngspice_available",
    "ngspice_version",
    "openvaf_available",
    "openvaf_binary_matches_pin",
    "openvaf_runs",
    "parse_ngspice_raw_dc",
    "parse_openvaf_results",
    "rel_err",
    "res_current_exact",
]
