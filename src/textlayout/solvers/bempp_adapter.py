"""Typed BEMPP adapter: isolated-sphere capacitance probe.

BEMPP-cl (``github.com/bempp/bempp-cl``, MIT) is a just-in-time
compiling boundary-element library for Laplace, Helmholtz, modified
Helmholtz, and Maxwell problems. The bounded scope is the one
hardware-free numeric surface it exposes that can be executed on this
machine and checked against an exact first-principles reference: a
single isolated conducting sphere of radius 1 m in air, whose
capacitance is exactly ``C = 4 * pi * eps_0 * R``. The adapter builds
BEMPP's own shipped unit-sphere grid (``regular_sphere`` refinement
level 4: 2048 triangular elements, no Gmsh needed), assembles the
Laplace single-layer operator on the piecewise-constant (``DP``, 0)
space, solves ``V phi = 1`` for the surface charge density with
strong-form GMRES (the mass-matrix preconditioner bempp recommends
for first-kind boundary operators), and integrates the density over
the sphere. Plain GMRES was the path of the first successful probe
(see ``docs/integrations/bempp.md``); the canonical run uses the
strong form, and its iteration count is recorded in the run record.
One normalisation fact matters: BEMPP's Laplace operators use the
``1/(4*pi*r)`` kernel with no ``eps_0`` factor, so the density for a
unit right-hand side integrates to ~``4*pi`` (the sphere area) and
the SI capacitance is ``C = eps_0 * integral``. The gate compares the
single value against the analytic capacitance.

Two BEMPP facts a reader must not re-discover:

1. **The import name is ``bempp_cl``, not ``bempp``.** The 0.4.x
   wheel installs the ``bempp_cl`` package (``bempp_cl.api``); the
   bare ``bempp`` name belongs to the legacy 3.x line and does not
   exist in this install. The catalog probe spec for id 19 originally
   said ``modules=("bempp",)``; it is corrected here to
   ``modules=("bempp_cl",)``.
2. **``bempp.api.shapes.sphere`` needs Gmsh, ``regular_sphere`` does
   not.** The ``sphere(r, h)`` helper generates its mesh through a
   Gmsh ``.geo`` string and raises ``RuntimeError: Gmsh is not
   found`` when no Gmsh binary is present. ``regular_sphere(level)``
   instead loads a bundled ``.npz`` grid (octahedron refined by
   subdivision, vertices on the unit sphere), so the smoke case uses
   it and Gmsh stays out of the install. The space identifier for
   piecewise constants is ``"DP"`` with degree 0 (``"P"`` only
   implements degree 1 and raises ``ValueError`` for degree 0).

BEMPP-cl ships no CLI, so -- like the BAG Framework item -- the
doctor probe looks for the ``bempp-smoke`` launcher the isolated
install drops into ``$PREFIX/bin``. BEMPP runs on the Numba CPU
backend here: no OpenCL platform is present on the verification
machine (no ``/etc/OpenCL/vendors``, no ``pyopencl``), so assembly
and the GMRES solve are CPU-only; that is recorded, not claimed
otherwise.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from textlayout.evidence.contract import EvidenceError, EvidenceStatus, QuantityEvidence
from textlayout.integrations.inventory import tool_cache_roots
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact, run_subprocess

BEMPP_SOURCE = "https://github.com/bempp/bempp-cl"
BEMPP_VERSION = "0.4.2"
#: ``main`` HEAD at review time (2025-11-17, "remove
#: build-requirements.txt (#234)"), verified via the GitHub API.
BEMPP_MAIN_COMMIT = "a1eaaef9f96b9dd3d7c56b076740e06852a6e1c0"
#: Release ``v0.4.2`` (published 2025-04-01); the tag commit, verified
#: via the GitHub API (``GET /repos/bempp/bempp-cl/commits/v0.4.2``).
BEMPP_TAG_COMMIT = "d4f23c4b77b4e86e0b2c9da42db39fea2995bb33"
#: PyPI wheel ``bempp_cl-0.4.2-py3-none-any.whl``, the pinned install
#: artifact (universal wheel, so the wheel -- not the sdist -- is the
#: pinned artifact).
BEMPP_WHEEL = "bempp_cl-0.4.2-py3-none-any.whl"
BEMPP_WHEEL_SHA256 = "4f1f862f6c735ce250dc48d977a4225e22bed26e418b7626de95d540c4f03c4b"
#: PyPI sdist ``bempp_cl-0.4.2.tar.gz``, recorded for completeness.
BEMPP_SDIST_SHA256 = "40527c4266980e78ec26ab3ab871fd5b4d6e69c16a4feccba285bf61c6fe81c3"
BEMPP_LICENSE = "MIT"
#: Resolved by pip for ``bempp-cl==0.4.2`` at install time.
NUMBA_VERSION = "0.68.1"
NUMPY_VERSION = "2.5.5"
SCIPY_VERSION = "1.18.1"
MESHIO_VERSION = "5.3.5"
BEMPP_ENV_VAR = "TEXTLAYOUT_BEMPP"
BEMPP_CACHE_DIRNAME = "textlayout-bempp"
BEMPP_SMOKE_LAUNCHER = "bempp-smoke"

#: Fixed smoke case: BEMPP's shipped unit sphere (``regular_sphere``),
#: refinement level 4, i.e. 8 * 4**4 = 2048 triangular elements. The
#: grid is the unit sphere, so the radius is fixed at 1 m; a different
#: radius is a validation error, not a silently rescaled case.
SPHERE_RADIUS_M = 1.0
SPHERE_REFINE_LEVEL = 4
SPHERE_ELEMENT_COUNT = 2048
#: GMRES tolerance for the ``V phi = 1`` solve.
GMRES_TOL = 1e-5

#: Vacuum permittivity, CODATA-2018 value in F/m. The isolated-sphere
#: capacitance ``C = 4 * pi * eps_0 * R`` is exact for a perfect sphere;
#: the faceted grid and the BEMPP discretisation are the only error
#: sources, which the gate below bounds.
EPSILON_0_F_PER_M = 8.8541878128e-12

#: Acceptance gate for the solver capacitance against the analytic
#: value. The 1% gate matches the FasterCap item's gate and sits well
#: above the observed discretisation error (see
#: ``docs/integrations/bempp.md``) while still rejecting a wrong grid,
#: operator, or install.
GATE_MAX_REL_CAP_ERROR = 0.01

_VERSION_RE = re.compile(r"(\d+\.\d+\.\d+)")

#: The driver script the adapter writes into the prepared output
#: directory. It runs under the isolated venv python (which has
#: ``bempp_cl``; the repo interpreter does not), reads the typed input
#: record next to it, and writes ``bempp_run.json``. It imports no
#: repository code.
DRIVER_SCRIPT = "run_bempp_sphere.py"
INPUT_RECORD = "bempp_smoke_input.json"
RUN_RECORD = "bempp_run.json"


def analytic_capacitance_f(radius_m: float = SPHERE_RADIUS_M) -> float:
    """Exact capacitance of an isolated conducting sphere, in farads."""

    return 4.0 * math.pi * EPSILON_0_F_PER_M * radius_m


def _driver_source() -> str:
    """Self-contained BEMPP sphere driver (runs in the isolated venv)."""

    return '''"""BEMPP isolated-sphere capacitance driver (generated by textlayout).

Runs under the isolated bempp-cl venv python: builds BEMPP's shipped
unit-sphere grid (regular_sphere, refinement level 4), assembles the
Laplace single-layer operator on the piecewise-constant space, solves
V phi = 1 with GMRES, and integrates the density: for unit potential
the total charge is the capacitance. Reads the typed input record
given as argv[1] and writes bempp_run.json next to it. No repository
code is imported.
"""

import json
import math
import sys
import time

import numpy as np


def main() -> int:
    started = time.perf_counter()
    input_path = sys.argv[1]
    with open(input_path, encoding="utf-8") as handle:
        inputs = json.load(handle)
    radius_m = float(inputs["sphere_radius_m"])
    refine_level = int(inputs["refine_level"])
    gmres_tol = float(inputs["gmres_tol"])
    if radius_m != 1.0:
        raise ValueError(
            "bempp regular_sphere is the unit sphere; radius_m must be 1.0, "
            f"got {radius_m}"
        )
    import bempp_cl.api as bempp

    grid = bempp.shapes.regular_sphere(refine_level)
    element_count = int(grid.number_of_elements)
    print(f"bempp grid: {element_count} elements, {time.perf_counter() - started:.1f}s", flush=True)
    space = bempp.function_space(grid, "DP", 0)
    dof_count = int(space.global_dof_count)
    assembled_at = time.perf_counter()
    slp = bempp.operators.boundary.laplace.single_layer(space, space, space)
    assembly_seconds = time.perf_counter() - assembled_at
    print(f"bempp SLP assembled: {assembly_seconds:.1f}s", flush=True)
    rhs = bempp.GridFunction(space, coefficients=np.ones(dof_count))
    solved_at = time.perf_counter()
    sol, gmres_info, gmres_iterations = bempp.linalg.gmres(
        slp, rhs, tol=gmres_tol, use_strong_form=True, return_iteration_count=True
    )
    solve_seconds = time.perf_counter() - solved_at
    print(
        f"bempp GMRES: info={gmres_info}, iterations={gmres_iterations}, "
        f"{solve_seconds:.1f}s",
        flush=True,
    )
    if int(gmres_info) != 0:
        raise RuntimeError(f"BEMPP GMRES did not converge: info={gmres_info}")
    # BEMPP's Laplace operators use the 1/(4*pi*r) kernel with no
    # epsilon_0 factor: the density for unit right-hand side integrates
    # to ~4*pi (the sphere area), and the SI capacitance is
    # C = eps_0 * integral. Solving with RHS 1.0 in BEMPP units is the
    # unit-potential problem up to that factor.
    charge_integral = float(np.asarray(sol.integrate()).ravel()[0])
    charge = float(inputs["epsilon_0_f_per_m"]) * charge_integral
    if not math.isfinite(charge) or charge <= 0:
        raise ValueError(f"BEMPP sphere charge is not a positive finite number: {charge}")
    analytic_f = 4.0 * math.pi * float(inputs["epsilon_0_f_per_m"]) * radius_m
    rel_error = abs(charge - analytic_f) / analytic_f
    record = {
        "schema": "textlayout.bempp-sphere-run.v1",
        "engine": (
            "bempp-cl regular_sphere(refine_level) + Laplace single-layer "
            "(DP, 0) + gmres (isolated unit sphere)"
        ),
        "bempp_version": str(bempp.__version__),
        "bempp_module": "bempp_cl",
        "truth": {
            "sphere_radius_m": radius_m,
            "refine_level": refine_level,
            "element_count": element_count,
            "dof_count": dof_count,
            "epsilon_0_f_per_m": float(inputs["epsilon_0_f_per_m"]),
            "analytic_capacitance_f": analytic_f,
        },
        "solver_options": {"gmres_tol": gmres_tol},
        "results": {
            "capacitance_f": charge,
            "capacitance_pf": charge * 1e12,
            "charge_integral_bempp_units": charge_integral,
            "analytic_capacitance_f": analytic_f,
            "analytic_capacitance_pf": analytic_f * 1e12,
            "rel_cap_error": rel_error,
            "gmres_info": int(gmres_info),
            "gmres_iterations": int(gmres_iterations),
            "assembly_seconds": assembly_seconds,
            "solve_seconds": solve_seconds,
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": time.perf_counter() - started,
        },
        "gates": {"max_rel_cap_error": float(inputs["gate_max_rel_cap_error"])},
        "gate_results": {
            "rel_cap_error": rel_error <= float(inputs["gate_max_rel_cap_error"]),
            "solver_success": True,
        },
        "all_gates_pass": rel_error <= float(inputs["gate_max_rel_cap_error"]),
    }
    with open("bempp_run.json", "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\\n")
    print(
        f"bempp sphere: C = {charge:.6e} F "
        f"({charge * 1e12:.6f} pF), analytic {analytic_f:.6e} F, "
        f"rel err {rel_error:.6e}, elements {element_count}, "
        f"gmres iterations {gmres_iterations}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


class SphereInput(BaseModel):
    """Explicit inputs for the fixed isolated-sphere smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    bempp_version: str = Field(default=BEMPP_VERSION, pattern=r"^0\.4\.2$")
    bempp_main_commit: str = Field(default=BEMPP_MAIN_COMMIT, min_length=40, max_length=40)
    bempp_tag_commit: str = Field(default=BEMPP_TAG_COMMIT, min_length=40, max_length=40)
    wheel_sha256: str = Field(default=BEMPP_WHEEL_SHA256, min_length=64, max_length=64)
    input_record: str = Field(default=INPUT_RECORD)
    driver_script: str = Field(default=DRIVER_SCRIPT)
    run_record: str = Field(default=RUN_RECORD)
    sphere_radius_m: float = Field(default=SPHERE_RADIUS_M, gt=0)
    refine_level: int = Field(default=SPHERE_REFINE_LEVEL, ge=0, le=9)
    element_count: int = Field(default=SPHERE_ELEMENT_COUNT, gt=0)
    gmres_tol: float = Field(default=GMRES_TOL, gt=0)
    gate_max_rel_cap_error: float = Field(default=GATE_MAX_REL_CAP_ERROR, gt=0)
    epsilon_0_f_per_m: float = Field(default=EPSILON_0_F_PER_M, gt=0)
    analytic_capacitance_f: float = Field(default=analytic_capacitance_f(), gt=0)

    @model_validator(mode="after")
    def _unit_sphere_only(self) -> "SphereInput":
        if self.sphere_radius_m != 1.0:
            raise ValueError("bempp regular_sphere is the unit sphere; sphere_radius_m must be 1.0")
        if self.element_count != 8 * 4**self.refine_level:
            raise ValueError(
                "element_count must equal 8 * 4**refine_level for bempp regular_sphere"
            )
        return self


class BemppRunAssessment(BaseModel):
    """Strict reading of a ``bempp_run.json`` produced by this adapter."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.bempp-sphere-run\.v1$"
    )
    capacitance_f: float = Field(gt=0)
    analytic_capacitance_f: float = Field(gt=0)
    rel_cap_error: float = Field(ge=0)
    gmres_info: int
    gmres_iterations: int = Field(ge=0)
    element_count: int = Field(gt=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> SphereInput:
    """The one predeclared smoke case, from the module-level truth."""

    return SphereInput()


def _prefix_from_bempp_smoke(launcher: Path) -> Path | None:
    """Map a ``bempp-smoke`` path to the install prefix, or None.

    Layout is ``$PREFIX/bin/bempp-smoke`` (the install script's
    launcher); anything else is not our install.
    """

    absolute = launcher.absolute()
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
            candidate / "bin" / BEMPP_SMOKE_LAUNCHER
        ).is_file():
            return candidate.absolute()
        return None
    if candidate.is_file():
        if candidate.name == BEMPP_SMOKE_LAUNCHER:
            return _prefix_from_bempp_smoke(candidate)
        if candidate.name == "python":
            venv_bin = candidate.parent
            if venv_bin.name == "bin" and venv_bin.parent.name == "venv":
                return venv_bin.parent.parent.absolute()
        return None
    resolved = shutil.which(value)
    if resolved:
        return _prefix_from_bempp_smoke(Path(resolved))
    return None


def _locate_bempp(explicit: str | None = None) -> Path | None:
    """Locate the isolated BEMPP prefix without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_BEMPP`` (a prefix directory, the
    ``bempp-smoke`` launcher or the venv ``python``, or a ``PATH``
    name), ``bempp-smoke`` on ``PATH``, then the repository ``.tools``
    tree and every ``$HOME/.cache/textlayout-*`` directory. The path
    is made absolute WITHOUT resolving symlinks.
    """

    for value in (
        explicit,
        os.environ.get(BEMPP_ENV_VAR) if explicit is None else None,
    ):
        prefix = _locate_prefix_from_value(value)
        if prefix is not None:
            return prefix
        if value:
            return None
    resolved = shutil.which(BEMPP_SMOKE_LAUNCHER)
    if resolved:
        prefix = _prefix_from_bempp_smoke(Path(resolved))
        if prefix is not None:
            return prefix
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for candidate in sorted(root.glob(f"bin/{BEMPP_SMOKE_LAUNCHER}")):
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    prefix = _prefix_from_bempp_smoke(candidate)
                    if prefix is not None:
                        return prefix
            except OSError:
                continue
    return None


def discover_bempp(explicit: str | None = None) -> str | None:
    """Return the discovered isolated BEMPP install prefix, or None.

    Discovery never installs, downloads, or executes a solver workload.
    """

    try:
        prefix = _locate_bempp(explicit)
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


def _current_interpreter_has_bempp() -> bool:
    """True when ``bempp_cl`` is importable in the running interpreter.

    A module-level helper (rather than an inline ``find_spec`` call) so
    tests can neutralize the in-process fallback without patching
    ``importlib`` globally.
    """

    return importlib.util.find_spec("bempp_cl") is not None


def bempp_python(explicit: str | None = None) -> str | None:
    """Path of the venv python that can run ``bempp_cl``, or None.

    Prefers the isolated install; falls back to the current interpreter
    when ``bempp_cl`` is importable there (a developer install).
    """

    prefix = _locate_bempp(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return str(python)
    if _current_interpreter_has_bempp():
        return sys.executable
    return None


def bempp_version(explicit: str | None = None) -> str | None:
    """Version string of the discovered BEMPP-cl install, or None."""

    prefix = _locate_bempp(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return _venv_package_version(python, "bempp-cl")
    if _current_interpreter_has_bempp():
        try:
            import importlib.metadata

            return importlib.metadata.version("bempp-cl")
        except Exception:
            return None
    return None


def bempp_available(explicit: str | None = None) -> bool:
    """True only when the pinned BEMPP-cl 0.4.2 install is discoverable."""

    if bempp_python(explicit) is None:
        return False
    return bempp_version(explicit) == BEMPP_VERSION


def assess_bempp_run(run: dict[str, Any]) -> BemppRunAssessment:
    """Validate a run record and judge it against the acceptance gate.

    The gate is recomputed here from the recorded capacitance and the
    canonical analytic value, never trusted from the record's own
    ``rel_cap_error`` or ``all_gates_pass`` flags: a record whose
    capacitance was doubled while its error field was left unchanged
    must fail (its true error is ~99.6%), and a record whose analytic
    reference was altered must fail too. The assessment therefore
    reports the recomputed error, not the recorded one.
    """

    try:
        results = run["results"]
        truth = run["truth"]
        capacitance = float(results["capacitance_f"])
        analytic = float(results["analytic_capacitance_f"])
        recorded_rel_error = float(results["rel_cap_error"])
        solver_success = bool(results["solver_success"])
        return_code = int(results["return_code"])
        gmres_info = int(results["gmres_info"])
        gmres_iterations = int(results["gmres_iterations"])
        element_count = int(truth["element_count"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"BEMPP run record is missing required fields: {exc}") from exc
    if not math.isfinite(capacitance) or capacitance <= 0:
        raise ValueError("BEMPP run record capacitance is not positive finite")
    if not math.isfinite(analytic) or analytic <= 0:
        raise ValueError("BEMPP run record analytic reference is not positive finite")
    canonical_analytic = analytic_capacitance_f()
    analytic_matches = abs(analytic - canonical_analytic) <= 1e-12 * canonical_analytic
    recomputed_rel_error = abs(capacitance - analytic) / analytic
    error_consistent = abs(recomputed_rel_error - recorded_rel_error) <= 1e-12
    all_pass = (
        solver_success
        and return_code == 0
        and gmres_info == 0
        and analytic_matches
        and error_consistent
        and recomputed_rel_error <= GATE_MAX_REL_CAP_ERROR
        and capacitance > 0
    )
    return BemppRunAssessment(
        record_schema=run["schema"],
        capacitance_f=capacitance,
        analytic_capacitance_f=analytic,
        rel_cap_error=recomputed_rel_error,
        gmres_info=gmres_info,
        gmres_iterations=gmres_iterations,
        element_count=element_count,
        return_code=return_code,
        solver_success=solver_success,
        all_gates_pass=all_pass,
    )


@dataclass(frozen=True, slots=True)
class BemppAdapter:
    """Fixed-probe BEMPP adapter satisfying ``SolverAdapter``."""

    name: str = "bempp"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_bempp(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return bempp_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed sphere smoke-case inputs; no solve is run here.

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
                solver="bempp",
                readiness_level=0,
                reason=f"BEMPP probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="bempp",
                readiness_level=0,
                reason=f"BEMPP probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / inputs.input_record
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        driver = out / inputs.driver_script
        driver.write_text(_driver_source(), encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="bempp",
            readiness_level=2,
            reason="BEMPP sphere probe inputs prepared; no solve run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "driver": str(driver),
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
        # 1800 s, not the protocol's 600 s: a cold BEMPP process pays
        # ~2 min of Numba JIT warm-up before assembly, and the GMRES
        # solve is slow under load (see docs/integrations/bempp.md).
        timeout_seconds: int = 1800,
    ) -> SimulationResult:
        """Run the pinned BEMPP-cl on the sphere and compare to analytic."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="bempp",
                readiness_level=prepared.readiness_level,
                reason="Prepared BEMPP run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = SphereInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="bempp",
                readiness_level=prepared.readiness_level,
                reason=f"BEMPP probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="bempp",
                readiness_level=prepared.readiness_level,
                reason=("BEMPP-cl 0.4.2 is not installed; returning SKIPPED_SOLVER_ABSENT."),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            python = bempp_python(executable)
            if python is None:
                raise ValueError("BEMPP-cl 0.4.2 python disappeared after availability check")
            command = [python, inputs.driver_script, inputs.input_record]
            execution = run_subprocess(
                command,
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="bempp",
            )
            if execution.returncode != 0:
                raise ValueError(f"BEMPP sphere run failed with return code {execution.returncode}")
            run_path = out / inputs.run_record
            record = json.loads(run_path.read_bytes())
            assessment = assess_bempp_run(record)
            capacitance_f = assessment.capacitance_f
            analytic_f = assessment.analytic_capacitance_f
            rel_error = assessment.rel_cap_error
            all_pass = assessment.all_gates_pass
            require_artifact(run_path, "BEMPP run record")
            require_artifact(execution.stdout_path, "BEMPP stdout")
            require_artifact(execution.stderr_path, "BEMPP stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="bempp",
                readiness_level=prepared.readiness_level,
                reason=f"BEMPP sphere run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        quantities: dict[str, Any] = {
            "capacitance_f": capacitance_f,
            "capacitance_pf": capacitance_f * 1e12,
            "analytic_capacitance_f": analytic_f,
            "analytic_capacitance_pf": analytic_f * 1e12,
            "rel_cap_error": rel_error,
            "gmres_info": assessment.gmres_info,
            "gmres_iterations": assessment.gmres_iterations,
            "element_count": assessment.element_count,
            "all_gates_pass": all_pass,
            "bempp_version": record["bempp_version"],
            "bempp_tag_commit": BEMPP_TAG_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / inputs.run_record),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="bempp",
            readiness_level=4 if all_pass else 3,
            reason=(
                "BEMPP-cl 0.4.2 sphere capacitance agrees with the analytic "
                "isolated-sphere value within the gate."
                if all_pass
                else "BEMPP-cl 0.4.2 sphere run executed; the capacitance gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                capacitance_f,
                analytic_f,
                GATE_MAX_REL_CAP_ERROR * 100.0,
                "isolated-sphere capacitance",
            ),
            warnings=(
                "Fixed isolated-sphere capacitance probe only; not a "
                "Helmholtz/Maxwell, dielectric-interface, or full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"BEMPP-cl {record['bempp_version']}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 1800,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> BemppRunAssessment:
        """Read a ``bempp_run.json`` and judge it against the gate."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"BEMPP run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("BEMPP run record is not a JSON object")
        return assess_bempp_run(record)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        """Build the shared-contract record for the extracted capacitance.

        The error is recomputed from the extracted and analytic values,
        never copied from a caller-supplied pass flag, and the contract
        itself rejects a PHYSICS_VERIFIED claim that lacks a solver, a
        parser, an extracted value, or existing non-empty solver outputs.
        """

        quantities = result.extracted_quantities
        extracted = quantities.get("capacitance_f")
        target = quantities.get("analytic_capacitance_f")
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
            quantity=("isolated-sphere capacitance vs analytic 4*pi*eps_0*R"),
            target_value=(float(target) if isinstance(target, (int, float)) else None),
            target_unit="F",
            extracted_value=(float(extracted) if isinstance(extracted, (int, float)) else None),
            extracted_unit="F",
            analytical_value=(float(target) if isinstance(target, (int, float)) else None),
            analytical_model="isolated conducting sphere, C = 4*pi*eps_0*R (R = 1 m)",
            error_percent=error_pct,
            tolerance_percent=GATE_MAX_REL_CAP_ERROR * 100.0,
            status=status,
            solver=result.solver_version or "BEMPP-cl 0.4.2",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [result.artifacts[key] for key in ("input", "driver") if key in result.artifacts]
            ),
            output_files=(
                [
                    result.artifacts[key]
                    for key in ("run", "stdout", "stderr")
                    if key in result.artifacts
                ]
            ),
            parser="textlayout.solvers.bempp_adapter.BemppAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        A hand-built ``SimulationResult`` with ``all_gates_pass=True``
        but no extracted capacitance, no in-tolerance target comparison,
        or no retained solver outputs must not verify: the shared
        evidence contract is the only place the PHYSICS_VERIFIED claim
        can be minted.
        """

        if result.solver != "bempp" or result.status != "executed":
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
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the isolated-sphere capacitance from
        BEMPP-cl 0.4.2 agrees with the exact analytic value ``4 * pi *
        eps_0 * R`` within the stated gate. No Helmholtz/Maxwell,
        dielectric-interface, or full-toolkit claim is implied.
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
            quantity_evidence = self._quantity_evidence(result, status).model_dump(mode="json")
        return {
            "schema": "textlayout.bempp-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "bempp",
            "required_bempp_version": BEMPP_VERSION,
            "source_pin": BEMPP_TAG_COMMIT,
            "source_main_commit": BEMPP_MAIN_COMMIT,
            "wheel_sha256": BEMPP_WHEEL_SHA256,
            "quantity": "isolated-sphere capacitance vs analytic 4*pi*eps_0*R",
            "gates": {"max_rel_cap_error": GATE_MAX_REL_CAP_ERROR},
            "status": status.value,
            "parser": "textlayout.solvers.bempp_adapter.BemppAdapter.parse",
            "result": result.to_dict(),
        }


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


__all__ = [
    "BEMPP_CACHE_DIRNAME",
    "BEMPP_ENV_VAR",
    "BEMPP_LICENSE",
    "BEMPP_MAIN_COMMIT",
    "BEMPP_SDIST_SHA256",
    "BEMPP_SMOKE_LAUNCHER",
    "BEMPP_SOURCE",
    "BEMPP_TAG_COMMIT",
    "BEMPP_VERSION",
    "BEMPP_WHEEL",
    "BEMPP_WHEEL_SHA256",
    "EPSILON_0_F_PER_M",
    "GATE_MAX_REL_CAP_ERROR",
    "GMRES_TOL",
    "MESHIO_VERSION",
    "NUMBA_VERSION",
    "NUMPY_VERSION",
    "SCIPY_VERSION",
    "SPHERE_ELEMENT_COUNT",
    "SPHERE_RADIUS_M",
    "SPHERE_REFINE_LEVEL",
    "BemppAdapter",
    "BemppRunAssessment",
    "SphereInput",
    "analytic_capacitance_f",
    "assess_bempp_run",
    "bempp_available",
    "bempp_python",
    "bempp_version",
    "default_input",
    "discover_bempp",
]
