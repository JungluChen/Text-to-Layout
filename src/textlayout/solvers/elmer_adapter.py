"""Typed Elmer FEM adapter: AnalyticalTest Poisson probe.

Elmer FEM is the open-source multiphysics finite-element suite from
CSC -- IT Center for Science (``ElmerCSC/elmerfem``), covering fluid
dynamics, structural mechanics, electromagnetics, heat transfer, and
acoustics. The bounded scope is the one hardware-free numeric surface
it exposes that can be executed on this machine and checked against a
source-backed reference: the upstream ``fem/tests/AnalyticalTest``
case at ``release-26.2.1`` -- a steady-state 1D heat equation (Poisson
equation) on a unit beam (``1.0 x 0.1``, 100 x 2 linear elements) with
unit heat source, unit conductivity, and ``T = 0`` at both ends. The
analytic solution is the parabola ``T(x) = 0.5 * x * (1 - x)`` (peak
``0.125`` at ``x = 0.5``), and ElmerSolver itself compares the computed
solution against that analytic solution and against the pinned
reference norm ``9.083405E-02`` -- the exact discrete RMS of the
analytic parabola over the mesh nodes -- writing ``TEST.PASSED`` with
``1`` when both comparisons pass. The adapter gates on the solver's
own comparison (its ``PASSED`` lines and ``TEST.PASSED``) and on an
independent recomputation of the analytic RMS from first principles.
Electrostatics, magnetostatics, structural mechanics, fluid dynamics,
transient runs, MPI execution, ElmerGUI, and the rest of the toolkit
are out of scope.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.simulation.runners import find_executable
from textlayout.solvers.base import require_artifact, run_subprocess

ELMER_SOURCE = "https://github.com/ElmerCSC/elmerfem"
ELMER_RELEASE = "26.2.1"
ELMER_TAG = "release-26.2.1"
ELMER_TAG_OBJECT_SHA = "38fbce9fa264cb4b6f740cc045f1e8fbb876e06e"
ELMER_COMMIT = "a19504ac53ec222e3355e182b08f2ff280c2203a"
ELMER_VERSION = "26.2"
ELMER_ENV_VAR = "TEXTLAYOUT_ELMER"
ELMER_CACHE_DIRNAME = "textlayout-elmer"

#: Fixed smoke case: the upstream ``fem/tests/AnalyticalTest`` inputs
#: at ``release-26.2.1``, verbatim. ``beam.grd`` is the structured
#: ElmerGrid input (unit beam, 100 x 2 linear elements); ``case.sif``
#: is the steady-state HeatEq case; ``ELMERSOLVER_STARTINFO`` names
#: the case file for a bare ``ElmerSolver`` invocation.
BEAM_GRD_BLOB_SHA = "7938b2cfa5a681082f5f926ef5a93bd6dd15701d"
BEAM_GRD_SHA256 = "e1cc08c382b62ce1c9f7b6c945fac8d3eba63d2c5aa1e4d217658f50ee05d1f6"
CASE_SIF_BLOB_SHA = "3ea22a163d5ca37e51c0fff1bf9134f4d25bd0c3"
CASE_SIF_SHA256 = "c9dc85324e60e6ae29f99bede087edf0795750ca131ce324cae0ff955a8847cf"
BEAM_DIVISIONS_X = 100

#: Upstream ``Reference Norm`` for the AnalyticalTest case (the exact
#: discrete RMS of the analytic parabola over the mesh nodes; see
#: :func:`analytic_rms_nodes`). ElmerSolver compares the computed
#: solution norm against it with its default relative tolerance
#: ``1e-5``.
REFERENCE_NORM = 9.083405e-02

#: Acceptance gates for the adapter's own recomputation. Both sit an
#: order of magnitude above ElmerSolver's own default tolerance
#: (``1e-5``) while still rejecting a wrong mesh, case file, or binary.
GATE_MAX_REL_NORM_ERROR = 1e-4
GATE_MAX_REL_SOLUTION_RMS_ERROR = 1e-4
EXPECTED_TEST_COUNT = 1

_ELMER_SOLVER_NAMES = ("ElmerSolver",)
_ELMER_GRID_NAMES = ("ElmerGrid",)
_VERSION_RE = re.compile(r"Version:\s*([0-9]+\.[0-9]+(?:\.[0-9]+)?)")
_NORM_LINE_RE = re.compile(
    r"Solver\s+(\d+)\s+PASSED:\s+Norm\s*=\s*([-+0-9.Ee]+)\s+RefNorm\s*=\s*([-+0-9.Ee]+)"
)
_FAILED_NORM_LINE_RE = re.compile(
    r"Solver\s+(\d+)\s+FAILED:\s+Norm\s*=\s*([-+0-9.Ee]+)\s+RefNorm\s*=\s*([-+0-9.Ee]+)"
)
_SOLUTION_LINE_RE = re.compile(
    r"Solver\s+(\d+)\s+PASSED:\s+Solution\s*=\s*([-+0-9.Ee]+)\s+RefSolution\s*=\s*([-+0-9.Ee]+)"
)
_FAILED_SOLUTION_LINE_RE = re.compile(
    r"Solver\s+(\d+)\s+FAILED:\s+Solution\s*=\s*([-+0-9.Ee]+)\s+RefSolution\s*=\s*([-+0-9.Ee]+)"
)
_REL_NORM_ERROR_RE = re.compile(r"Relative Error to reference norm:\s*([-+0-9.Ee]+)")
_PASSED_ALL_RE = re.compile(r"PASSED all\s+(\d+)\s+tests!")


def analytic_temperature(x: float) -> float:
    """Analytic solution ``T(x) = 0.5 * x * (1 - x)`` of ``-T'' = 1``.

    The case is the steady heat equation with unit heat source, unit
    conductivity, and ``T = 0`` at ``x = 0`` and ``x = 1``.
    """

    return 0.5 * x * (1.0 - x)


def analytic_max_temperature() -> float:
    """Peak of the analytic parabola, at ``x = 0.5``."""

    return analytic_temperature(0.5)


def analytic_rms_continuous() -> float:
    """Continuous RMS of the analytic parabola over ``[0, 1]``.

    ``sqrt(integral_0^1 (0.5*x*(1-x))^2 dx) = sqrt(1/120)``.
    """

    return math.sqrt(1.0 / 120.0)


def analytic_rms_nodes(n_divisions: int = BEAM_DIVISIONS_X) -> float:
    """Discrete RMS of the analytic parabola over the mesh nodes.

    The beam mesh has ``n_divisions + 1`` nodes along ``x`` (the
    solution is independent of ``y``, so the y-rows do not change the
    RMS). This is the exact value ElmerSolver's ``Reference Norm``
    (``9.083405E-02``) is pinned to, to the eight digits the case
    file records.
    """

    total = sum(
        analytic_temperature(i / n_divisions) ** 2 for i in range(n_divisions + 1)
    )
    return math.sqrt(total / (n_divisions + 1))


def beam_grd_text() -> str:
    """Return the upstream ``fem/tests/AnalyticalTest/beam.grd`` contents.

    Verbatim at ``release-26.2.1`` (blob sha
    ``7938b2cfa5a681082f5f926ef5a93bd6dd15701d``): structured 2D grid,
    unit beam ``1.0 x 0.1``, 100 x 2 linear quadrilateral elements.
    """

    return (
        '#####  ElmerGrid input file for structured grid generation  ######\nVersion = 210903\nCo'
        'ordinate System = Cartesian 2D\nSubcell Divisions in 2D = 1 1\nSubcell Sizes 1 = 1 \nSub'
        'cell Sizes 2 = 0.1\nMaterial Structure in 2D\n  1\nEnd\nMaterials Interval = 1 1\nBounda'
        'ry Definitions\n# type     out      int     \n  1       -1        1        1       \n  2'
        '       -2        1        1       \n  3       -3        1        1       \n  4       -4 '
        '       1        1       \nEnd\nNumbering = Horizontal\nElement Degree = 1\nElement Inner'
        'nodes = False\nTriangles = False\nElement Ratios 1 = 1 \nElement Ratios 2 = 1 \nElement '
        'Divisions 1 = 100\nElement Divisions 2 = 2\n'
    )


def case_sif_text() -> str:
    """Return the upstream ``fem/tests/AnalyticalTest/case.sif`` contents.

    Verbatim at ``release-26.2.1`` (blob sha
    ``3ea22a163d5ca37e51c0fff1bf9134f4d25bd0c3``): steady-state HeatEq,
    unit heat source, unit conductivity, ``T = 0`` at the left and
    right boundaries, with the solver's own ``Reference Norm`` and
    ``Reference Solution`` comparison against the analytic parabola.
    """

    return (
        '! This test case tests the ability to compare to analytical solution\n! using the "Refer'
        'ence Solution" keyword. Here the analytical solution\n! is a parabel from a 1D heat equa'
        'tion. \n!\n! P.R. 17.3.2015\n\nHeader\n  CHECK KEYWORDS Warn\n  Mesh DB "." "beam"\n  In'
        'clude Path ""\n  Results Directory ""\nEnd\n\nSimulation\n  Max Output Level = 5\n  Coor'
        'dinate System = "Cartesian"\n  Coordinate Mapping(3) = 1 2 3\n  Simulation Type = "Stead'
        'y State"\n  Steady State Max Iterations = 1\n  Output Intervals = 1\n\n! Post File = "ca'
        'se.vtu"\nEnd\n\nConstants\n  Gravity(4) = 0 -1 0 9.82\n  Stefan Boltzmann = 5.67e-08\nEn'
        'd\n\nBody 1\n  Name = "Body1"\n\n  Body Force = 1\n  Equation = 1\n  Material = 1\nEnd\n'
        '\nEquation 1\n  Name = "Equation1"\n  Active Solvers(1) = 1\nEnd\n\nSolver 1\n  Equation'
        ' = "HeatEq"\n  Variable = "Temperature"\n  Procedure = "HeatSolve" "HeatSolver"\n  Linea'
        'r System Solver = "Direct"\nEnd\n\n\nMaterial 1\n  Name = "Material1"\n  Density = 1.0\n'
        '  Heat Conductivity = 1.0\nEnd\n\nBody Force 1\n  Name = "BodyForce1"\n  Heat Source = 1'
        '.0\nEnd\n\nBoundary Condition 1\n  Name = "Bottom"\n  Target Boundaries(1) = 1\nEnd\n\nB'
        'oundary Condition 2\n  Name = "Right"\n  Target Boundaries(1) = 2\n  Temperature = Real '
        '0\nEnd\n\nBoundary Condition 3\n  Name = "Top"\n  Target Boundaries(1) = 3\nEnd\n\nBound'
        'ary Condition 4\n  Name = "Left"\n  Target Boundaries(1) = 4\n  Temperature = Real 0\nEn'
        'd\n\nSolver 1\n! Compare to the previously computed norm\n  Reference Norm = Real 9.0834'
        '05E-02\n\n! Compare to given analytical solution using L2 norm\n  Reference Solution = V'
        'ariable "Coordinate 1" \n    Real MATC "0.5*tx*(1-tx)"\nEnd \n\n!End Of File\n'
    )


def startinfo_text() -> str:
    """Return the upstream ``ELMERSOLVER_STARTINFO`` contents."""

    return "case.sif\n"


class ElmerInput(BaseModel):
    """Explicit inputs for the fixed AnalyticalTest smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    elmer_release: str = Field(default=ELMER_RELEASE, pattern=r"^26\.2\.1$")
    elmer_tag: str = Field(default=ELMER_TAG, pattern=r"^release-26\.2\.1$")
    elmer_commit: str = Field(default=ELMER_COMMIT, min_length=40, max_length=40)
    elmer_version: str = Field(default=ELMER_VERSION, pattern=r"^26\.2$")
    beam_grd_sha256: str = Field(default=BEAM_GRD_SHA256, min_length=64, max_length=64)
    case_sif_sha256: str = Field(default=CASE_SIF_SHA256, min_length=64, max_length=64)
    reference_norm: float = Field(default=REFERENCE_NORM, gt=0)
    analytic_rms_nodes: float = Field(default=analytic_rms_nodes(), gt=0)
    analytic_rms_continuous: float = Field(default=analytic_rms_continuous(), gt=0)
    analytic_max_temperature: float = Field(default=analytic_max_temperature(), gt=0)


@dataclass(frozen=True, slots=True)
class ElmerComparison:
    """ElmerSolver's own reference comparison, parsed from its stdout."""

    norm: float
    ref_norm: float
    rel_norm_error: float
    solution_rms: float
    ref_solution_rms: float
    tests_passed_count: int


class ElmerRunAssessment(BaseModel):
    """Strict reading of an ``elmer_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.elmer-analyticaltest-run\.v1$",
    )
    norm: float = Field(gt=0)
    reference_norm: float = Field(gt=0)
    rel_norm_error: float = Field(ge=0)
    rel_solution_rms_error: float = Field(ge=0)
    solution_rms: float = Field(gt=0)
    ref_solution_rms: float = Field(gt=0)
    analytic_rms_nodes: float = Field(gt=0)
    test_passed: bool
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> ElmerInput:
    """The one predeclared smoke case, from the module-level truth."""

    return ElmerInput()


def parse_elmer_stdout(text: str) -> ElmerComparison:
    """Parse ElmerSolver's reference-comparison lines from its stdout.

    ElmerSolver's ``CompareToReferenceSolution`` prints, for solver 1,
    ``Solver 1 PASSED: Norm = ... RefNorm = ...`` and
    ``Relative Error to reference norm: ...`` for the norm comparison,
    ``Solver 1 PASSED: Solution = ... RefSolution = ...`` for the
    analytic-solution comparison, and ``PASSED all 1 tests!`` at
    finalize. A ``FAILED`` line for either comparison, or any missing
    line, is a hard parser failure, never a number.
    """

    norm_match = _NORM_LINE_RE.search(text)
    failed_norm = _FAILED_NORM_LINE_RE.search(text)
    if failed_norm is not None:
        raise ValueError(
            "ElmerSolver FAILED the reference-norm comparison: "
            f"Norm = {failed_norm.group(2)}, RefNorm = {failed_norm.group(3)}"
        )
    if norm_match is None:
        raise ValueError("ElmerSolver stdout has no reference-norm PASSED line")
    solution_match = _SOLUTION_LINE_RE.search(text)
    failed_solution = _FAILED_SOLUTION_LINE_RE.search(text)
    if failed_solution is not None:
        raise ValueError(
            "ElmerSolver FAILED the reference-solution comparison: "
            f"Solution = {failed_solution.group(2)}, "
            f"RefSolution = {failed_solution.group(3)}"
        )
    if solution_match is None:
        raise ValueError("ElmerSolver stdout has no reference-solution PASSED line")
    error_match = _REL_NORM_ERROR_RE.search(text)
    if error_match is None:
        raise ValueError("ElmerSolver stdout has no relative-norm-error line")
    passed_match = _PASSED_ALL_RE.search(text)
    if passed_match is None:
        raise ValueError("ElmerSolver stdout has no 'PASSED all N tests!' line")
    norm = float(norm_match.group(2))
    ref_norm = float(norm_match.group(3))
    solution_rms = float(solution_match.group(2))
    ref_solution_rms = float(solution_match.group(3))
    rel_error = float(error_match.group(1))
    tests_passed = int(passed_match.group(1))
    for value in (norm, ref_norm, solution_rms, ref_solution_rms, rel_error):
        if not math.isfinite(value):
            raise ValueError("non-finite value in ElmerSolver reference comparison")
    if norm <= 0 or ref_norm <= 0 or solution_rms <= 0 or ref_solution_rms <= 0:
        raise ValueError("non-positive value in ElmerSolver reference comparison")
    if rel_error < 0:
        raise ValueError("negative relative error in ElmerSolver reference comparison")
    return ElmerComparison(
        norm=norm,
        ref_norm=ref_norm,
        rel_norm_error=rel_error,
        solution_rms=solution_rms,
        ref_solution_rms=ref_solution_rms,
        tests_passed_count=tests_passed,
    )


def parse_test_passed(path: Path) -> bool:
    """Read ElmerSolver's ``TEST.PASSED`` file (``1`` on pass, ``0`` on fail)."""

    try:
        content = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ValueError(f"ElmerSolver TEST.PASSED is missing or unreadable: {exc}") from exc
    if content not in ("0", "1"):
        raise ValueError(f"ElmerSolver TEST.PASSED has unexpected content: {content!r}")
    return content == "1"


def _candidate_solver(candidate: Path) -> str | None:
    """Resolve a discovery candidate to an ElmerSolver binary, or None.

    A file named ``ElmerSolver`` is used as-is; a directory resolves
    to its ``bin/ElmerSolver``.
    """

    if candidate.is_dir():
        binary = candidate / "bin" / "ElmerSolver"
        if binary.is_file() and os.access(binary, os.X_OK):
            return str(binary)
        return None
    if not candidate.is_file():
        return None
    if candidate.name == "ElmerSolver":
        return str(candidate)
    return None


def discover_elmer_solver(explicit: str | None = None) -> str | None:
    """Return the discovered ElmerSolver binary path, or None.

    Order: explicit path, ``TEXTLAYOUT_ELMER``, the ``ElmerSolver``
    binary on PATH and in the repository ``.tools`` tree (via
    ``textlayout.simulation.runners``), then the isolated install at
    ``$HOME/.cache/textlayout-elmer/install/bin/ElmerSolver``.
    Discovery never installs, downloads, or executes any Elmer
    workload beyond the ``--version`` probe.
    """

    for raw in (explicit, os.environ.get(ELMER_ENV_VAR)):
        if raw:
            found = _candidate_solver(Path(raw).expanduser())
            if found is not None:
                return found
    cli = find_executable(_ELMER_SOLVER_NAMES)
    if cli is not None:
        return cli
    cache_binary = (
        Path.home() / ".cache" / ELMER_CACHE_DIRNAME / "install" / "bin" / "ElmerSolver"
    )
    if cache_binary.is_file() and os.access(cache_binary, os.X_OK):
        return str(cache_binary)
    return None


def discover_elmer_grid(
    explicit: str | None = None, *, solver: str | None = None
) -> str | None:
    """Return the discovered ElmerGrid binary path, or None.

    Order: the ``bin/`` sibling of the discovered ElmerSolver, the
    ``ElmerGrid`` binary on PATH and in the repository ``.tools``
    tree, then the isolated install at
    ``$HOME/.cache/textlayout-elmer/install/bin/ElmerGrid``.
    """

    if explicit:
        candidate = Path(explicit).expanduser()
        if candidate.is_file() and candidate.name == "ElmerGrid":
            return str(candidate)
        if candidate.is_dir():
            binary = candidate / "bin" / "ElmerGrid"
            if binary.is_file() and os.access(binary, os.X_OK):
                return str(binary)
    solver_path = solver or discover_elmer_solver()
    if solver_path:
        sibling = Path(solver_path).parent / "ElmerGrid"
        if sibling.is_file() and os.access(sibling, os.X_OK):
            return str(sibling)
    cli = find_executable(_ELMER_GRID_NAMES)
    if cli is not None:
        return cli
    cache_binary = (
        Path.home() / ".cache" / ELMER_CACHE_DIRNAME / "install" / "bin" / "ElmerGrid"
    )
    if cache_binary.is_file() and os.access(cache_binary, os.X_OK):
        return str(cache_binary)
    return None


def elmer_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered ElmerSolver, or None.

    ``ElmerSolver --version`` prints ``Version: 26.2-... (Rev: ...)``.
    """

    solver = discover_elmer_solver(explicit)
    if solver is None:
        return None
    try:
        completed = subprocess.run(
            [solver, "--version"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _VERSION_RE.search(completed.stdout + "\n" + completed.stderr)
    return match.group(1) if match else None


def elmer_available(explicit: str | None = None) -> bool:
    """True only when the pinned Elmer 26.2 ElmerSolver is discoverable."""

    if discover_elmer_solver(explicit) is None:
        return False
    return elmer_version(explicit) == ELMER_VERSION


def assess_elmer_run(run: dict[str, Any]) -> ElmerRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded numbers, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag.
    """

    try:
        results = run["results"]
        norm = float(results["norm"])
        ref_norm = float(results["reference_norm"])
        rel_error = float(results["rel_norm_error"])
        solution_rms = float(results["solution_rms"])
        ref_solution_rms = float(results["ref_solution_rms"])
        analytic_rms = float(results["analytic_rms_nodes"])
        recomputed_rel = abs(norm - ref_norm) / ref_norm
        rel_solution_error = abs(solution_rms - ref_solution_rms) / ref_solution_rms
        rel_ref_solution_error = abs(ref_solution_rms - analytic_rms) / analytic_rms
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and bool(results["test_passed"])
            and int(results["tests_passed_count"]) == EXPECTED_TEST_COUNT
            and rel_error <= GATE_MAX_REL_NORM_ERROR
            and abs(recomputed_rel - rel_error) <= 1e-9
            and rel_solution_error <= GATE_MAX_REL_SOLUTION_RMS_ERROR
            and rel_ref_solution_error <= GATE_MAX_REL_SOLUTION_RMS_ERROR
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Elmer run record is missing required fields: {exc}") from exc
    return ElmerRunAssessment(
        record_schema=run["schema"],
        norm=norm,
        reference_norm=ref_norm,
        rel_norm_error=rel_error,
        rel_solution_rms_error=rel_solution_error,
        solution_rms=solution_rms,
        ref_solution_rms=ref_solution_rms,
        analytic_rms_nodes=analytic_rms,
        test_passed=bool(results["test_passed"]),
        return_code=int(results["return_code"]),
        solver_success=bool(results["solver_success"]),
        all_gates_pass=all_pass,
    )


def _elmer_env_overrides(solver: str) -> dict[str, str]:
    """``ELMER_HOME``/``ELMER_LIB`` for an isolated Elmer install.

    Upstream's own test harness runs ElmerSolver with
    ``ELMER_HOME=<build>/fem/src`` and
    ``ELMER_LIB=<build>/fem/src/modules``; an installed Elmer lays
    its solver modules out under ``<prefix>/share/elmersolver``. The
    overrides are set only when those directories exist under the
    discovered solver's prefix and the variables are not already set.
    """

    prefix = Path(solver).resolve().parent.parent
    home = prefix / "share" / "elmersolver"
    overrides: dict[str, str] = {}
    if home.is_dir() and "ELMER_HOME" not in os.environ:
        overrides["ELMER_HOME"] = str(home)
    lib = home / "lib"
    if lib.is_dir() and "ELMER_LIB" not in os.environ:
        overrides["ELMER_LIB"] = str(lib)
    return overrides


@dataclass(frozen=True, slots=True)
class ElmerAdapter:
    """Fixed-probe Elmer FEM adapter satisfying ``SolverAdapter``."""

    name: str = "elmer"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_elmer_solver(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return elmer_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed AnalyticalTest smoke-case inputs; no solve is run here.

        ``spec``/``geometry``/``technology`` are accepted for protocol
        conformance only: the bounded scope is one fixed probe, so they
        do not alter the prepared inputs. ``output_dir`` must not exist
        yet; the preparation contract never reuses an existing directory.
        """

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="elmer",
                readiness_level=0,
                reason=f"Elmer probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="elmer",
                readiness_level=0,
                reason=f"Elmer probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        (out / "beam.grd").write_text(beam_grd_text(), encoding="utf-8")
        (out / "case.sif").write_text(case_sif_text(), encoding="utf-8")
        (out / "ELMERSOLVER_STARTINFO").write_text(startinfo_text(), encoding="utf-8")
        payload = out / "elmer_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="elmer",
            readiness_level=2,
            reason="Elmer AnalyticalTest probe inputs prepared; no solve run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "mesh_input": str(out / "beam.grd"),
                "case": str(out / "case.sif"),
                "startinfo": str(out / "ELMERSOLVER_STARTINFO"),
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
        """Run ElmerGrid + ElmerSolver on the probe and compare to theory."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="elmer",
                readiness_level=prepared.readiness_level,
                reason="Prepared Elmer run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = ElmerInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="elmer",
                readiness_level=prepared.readiness_level,
                reason=f"Elmer probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="elmer",
                readiness_level=prepared.readiness_level,
                reason=(
                    "Elmer 26.2 is not installed; returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            solver = self.discover(executable)
            if solver is None:
                raise ValueError("Elmer 26.2 ElmerSolver disappeared after availability check")
            grid = discover_elmer_grid(solver=solver)
            if grid is None:
                raise ValueError(
                    "Elmer 26.2 ElmerSolver was found but no ElmerGrid binary "
                    "was discovered alongside it"
                )
            if hashlib.sha256((out / "beam.grd").read_bytes()).hexdigest() != (
                inputs.beam_grd_sha256
            ):
                raise ValueError("staged beam.grd hash does not match the pinned input")
            if hashlib.sha256((out / "case.sif").read_bytes()).hexdigest() != (
                inputs.case_sif_sha256
            ):
                raise ValueError("staged case.sif hash does not match the pinned input")
            grid_execution = run_subprocess(
                [grid, "1", "2", "beam"],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="elmergrid",
            )
            if grid_execution.returncode != 0:
                raise ValueError(
                    "ElmerGrid mesh generation failed with return code "
                    f"{grid_execution.returncode}"
                )
            mesh_header = out / "beam" / "mesh.header"
            require_artifact(mesh_header, "ElmerGrid mesh header")
            overrides = _elmer_env_overrides(solver)
            saved_env = {key: os.environ.get(key) for key in overrides}
            try:
                os.environ.update(overrides)
                execution = run_subprocess(
                    [solver],
                    cwd=out,
                    timeout_seconds=timeout_seconds,
                    log_prefix="elmer",
                )
            finally:
                for key, value in saved_env.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
            if execution.returncode != 0:
                raise ValueError(
                    f"ElmerSolver AnalyticalTest run failed with return code "
                    f"{execution.returncode}"
                )
            test_passed_path = out / "TEST.PASSED"
            require_artifact(test_passed_path, "ElmerSolver TEST.PASSED")
            test_passed = parse_test_passed(test_passed_path)
            comparison = parse_elmer_stdout(execution.stdout)
            analytic_rms = inputs.analytic_rms_nodes
            rel_solution_error = (
                abs(comparison.solution_rms - comparison.ref_solution_rms)
                / comparison.ref_solution_rms
            )
            rel_ref_solution_error = (
                abs(comparison.ref_solution_rms - analytic_rms) / analytic_rms
            )
            gates = {
                "test_passed_file": test_passed,
                "tests_passed_count": (
                    comparison.tests_passed_count == EXPECTED_TEST_COUNT
                ),
                "rel_norm_error": (
                    comparison.rel_norm_error <= GATE_MAX_REL_NORM_ERROR
                ),
                "rel_solution_rms_error": (
                    rel_solution_error <= GATE_MAX_REL_SOLUTION_RMS_ERROR
                ),
                "ref_solution_rms_matches_first_principles": (
                    rel_ref_solution_error <= GATE_MAX_REL_SOLUTION_RMS_ERROR
                ),
                "solver_success": execution.returncode == 0,
            }
            record = {
                "schema": "textlayout.elmer-analyticaltest-run.v1",
                "engine": (
                    "ElmerSolver on upstream fem/tests/AnalyticalTest "
                    "(1D heat equation on a unit beam, T(x) = 0.5*x*(1-x))"
                ),
                "elmer_release": ELMER_RELEASE,
                "elmer_tag": ELMER_TAG,
                "elmer_commit": ELMER_COMMIT,
                "elmer_version": elmer_version(executable),
                "elmer_solver": solver,
                "elmer_solver_sha256": hashlib.sha256(
                    Path(solver).read_bytes()
                ).hexdigest(),
                "elmer_grid": grid,
                "elmer_grid_sha256": hashlib.sha256(
                    Path(grid).read_bytes()
                ).hexdigest(),
                "truth": {
                    "reference_norm": inputs.reference_norm,
                    "analytic_rms_nodes": analytic_rms,
                    "analytic_rms_continuous": inputs.analytic_rms_continuous,
                    "analytic_max_temperature": inputs.analytic_max_temperature,
                    "analytic_solution": "T(x) = 0.5*x*(1-x) for -T'' = 1, "
                    "T(0) = T(1) = 0; peak 0.125 at x = 0.5",
                    "mesh": "beam.grd: unit beam 1.0 x 0.1, 100 x 2 linear elements",
                    "expected_test_count": EXPECTED_TEST_COUNT,
                },
                "solver_options": {
                    "mesh_command": "ElmerGrid 1 2 beam",
                    "solver_command": "ElmerSolver (reads ELMERSOLVER_STARTINFO -> case.sif)",
                    "timeout_seconds": timeout_seconds,
                },
                "results": {
                    "norm": comparison.norm,
                    "reference_norm": comparison.ref_norm,
                    "rel_norm_error": comparison.rel_norm_error,
                    "solution_rms": comparison.solution_rms,
                    "ref_solution_rms": comparison.ref_solution_rms,
                    "analytic_rms_nodes": analytic_rms,
                    "rel_solution_rms_error": rel_solution_error,
                    "rel_ref_solution_rms_error": rel_ref_solution_error,
                    "tests_passed_count": comparison.tests_passed_count,
                    "test_passed": test_passed,
                    "return_code": execution.returncode,
                    "grid_return_code": grid_execution.returncode,
                    "solver_success": execution.returncode == 0,
                    "runtime_seconds": execution.runtime_seconds,
                    "grid_runtime_seconds": grid_execution.runtime_seconds,
                },
                "gates": {
                    "max_rel_norm_error": GATE_MAX_REL_NORM_ERROR,
                    "max_rel_solution_rms_error": GATE_MAX_REL_SOLUTION_RMS_ERROR,
                    "expected_test_count": EXPECTED_TEST_COUNT,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    "beam.grd": hashlib.sha256(
                        (out / "beam.grd").read_bytes()
                    ).hexdigest(),
                    "case.sif": hashlib.sha256(
                        (out / "case.sif").read_bytes()
                    ).hexdigest(),
                },
                "output_file_hashes": {
                    "TEST.PASSED": hashlib.sha256(
                        test_passed_path.read_bytes()
                    ).hexdigest(),
                    "beam/mesh.header": hashlib.sha256(
                        mesh_header.read_bytes()
                    ).hexdigest(),
                },
            }
            run_path = out / "elmer_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "Elmer run record")
            require_artifact(execution.stdout_path, "ElmerSolver stdout")
            require_artifact(execution.stderr_path, "ElmerSolver stderr")
            require_artifact(grid_execution.stdout_path, "ElmerGrid stdout")
            require_artifact(grid_execution.stderr_path, "ElmerGrid stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="elmer",
                readiness_level=prepared.readiness_level,
                reason=f"Elmer AnalyticalTest run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "norm": comparison.norm,
            "reference_norm": comparison.ref_norm,
            "rel_norm_error": comparison.rel_norm_error,
            "solution_rms": comparison.solution_rms,
            "ref_solution_rms": comparison.ref_solution_rms,
            "analytic_rms_nodes": analytic_rms,
            "rel_solution_rms_error": rel_solution_error,
            "rel_ref_solution_rms_error": rel_ref_solution_error,
            "tests_passed_count": comparison.tests_passed_count,
            "test_passed": test_passed,
            "all_gates_pass": all_pass,
            "elmer_version": record["elmer_version"],
            "elmer_commit": ELMER_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / "elmer_run.json"),
                "test_passed": str(out / "TEST.PASSED"),
                "mesh_header": str(out / "beam" / "mesh.header"),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
                "grid_stdout": str(grid_execution.stdout_path),
                "grid_stderr": str(grid_execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="elmer",
            readiness_level=4 if all_pass else 3,
            reason=(
                "Elmer 26.2 AnalyticalTest run executed; the solver's own "
                "reference-norm and analytic-solution comparisons pass and "
                "agree with the first-principles RMS within the gates."
                if all_pass
                else "Elmer 26.2 AnalyticalTest run executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                comparison.norm,
                inputs.reference_norm,
                GATE_MAX_REL_NORM_ERROR * 100.0,
                "temperature solution norm vs upstream reference norm",
            ),
            warnings=(
                "Fixed AnalyticalTest Poisson probe only; not an "
                "electrostatics, magnetostatics, structural-mechanics, "
                "fluid-dynamics, transient, MPI, or full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"Elmer {record['elmer_version']}",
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

    def parse(self, output: Path) -> ElmerRunAssessment:
        """Read an ``elmer_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "elmer_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"Elmer run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("Elmer run record is not a JSON object")
        return assess_elmer_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "elmer"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: Elmer 26.2 solves the upstream
        AnalyticalTest 1D heat equation on the unit beam, and
        ElmerSolver's own comparison reports the computed solution
        norm against the pinned reference norm and the computed
        solution RMS against the analytic parabola
        ``T(x) = 0.5*x*(1-x)`` within the stated gates, with
        ``TEST.PASSED`` written as ``1``. No electrostatics,
        magnetostatics, structural-mechanics, fluid-dynamics,
        transient, MPI, or full-toolkit claim is implied.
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
        return {
            "schema": "textlayout.elmer-adapter-evidence.v1",
            "solver": "elmer",
            "required_elmer_version": ELMER_VERSION,
            "required_elmer_release": ELMER_RELEASE,
            "source_pin": ELMER_COMMIT,
            "tag_object_sha": ELMER_TAG_OBJECT_SHA,
            "quantity": "AnalyticalTest temperature solution norm and "
            "solution RMS vs the analytic parabola T(x) = 0.5*x*(1-x)",
            "gates": {
                "max_rel_norm_error": GATE_MAX_REL_NORM_ERROR,
                "max_rel_solution_rms_error": GATE_MAX_REL_SOLUTION_RMS_ERROR,
                "expected_test_count": EXPECTED_TEST_COUNT,
            },
            "status": status.value,
            "parser": "textlayout.solvers.elmer_adapter.ElmerAdapter.parse",
            "result": result.to_dict(),
        }


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


__all__ = [
    "BEAM_DIVISIONS_X",
    "BEAM_GRD_BLOB_SHA",
    "BEAM_GRD_SHA256",
    "CASE_SIF_BLOB_SHA",
    "CASE_SIF_SHA256",
    "ELMER_CACHE_DIRNAME",
    "ELMER_COMMIT",
    "ELMER_ENV_VAR",
    "ELMER_RELEASE",
    "ELMER_SOURCE",
    "ELMER_TAG",
    "ELMER_TAG_OBJECT_SHA",
    "ELMER_VERSION",
    "EXPECTED_TEST_COUNT",
    "GATE_MAX_REL_NORM_ERROR",
    "GATE_MAX_REL_SOLUTION_RMS_ERROR",
    "REFERENCE_NORM",
    "ElmerAdapter",
    "ElmerComparison",
    "ElmerInput",
    "ElmerRunAssessment",
    "analytic_max_temperature",
    "analytic_rms_continuous",
    "analytic_rms_nodes",
    "analytic_temperature",
    "assess_elmer_run",
    "beam_grd_text",
    "case_sif_text",
    "default_input",
    "discover_elmer_grid",
    "discover_elmer_solver",
    "elmer_available",
    "elmer_version",
    "parse_elmer_stdout",
    "parse_test_passed",
    "startinfo_text",
]
