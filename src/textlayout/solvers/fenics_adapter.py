"""Typed FEniCS adapter: sine Poisson probe on the unit square.

FEniCS is the open-source computing platform for solving partial
differential equations with the finite element method; DOLFINx
(``FEniCS/dolfinx``) is its C++/Python problem-solving environment.
The bounded scope is the one hardware-free numeric surface it exposes
that can be executed on this machine and checked against a
source-backed reference: the Poisson problem ``-Delta u =
2*pi^2*sin(pi*x)*sin(pi*y)`` with homogeneous Dirichlet boundary
conditions on the unit square (``1.0 x 1.0``), solved with continuous
Lagrange elements of degree 1 on a ``32 x 32`` triangular mesh
(2,048 cells, 1,089 vertices, 1,089 unknowns) with a serial LU solve
via PETSc. The structure follows the upstream DOLFINx demo
``python/demo/demo_poisson.py`` at ``v0.11.0``. The adapter runs the
pinned conda-forge DOLFINx Python on the probe script, reads the
``fenics_solution.json`` the script writes, cross-checks it against
the ``fenics:`` line the script prints, and compares the computed
centre value and L2 norm against the exact solution ``u =
sin(pi*x)*sin(pi*y)`` (centre value 1.0, L2 norm 0.5), recomputed here
from first principles. Electromagnetics, elasticity, fluids,
transient runs, MPI execution, and the rest of the toolkit are out
of scope.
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

FENICS_SOURCE = "https://github.com/FEniCS/dolfinx"
FENICS_VERSION = "0.11.0"
FENICS_TAG = "v0.11.0"
#: Lightweight tag ``v0.11.0`` (released 2026-06-09) points directly
#: at this commit; there is no annotated tag object to record.
FENICS_COMMIT = "8abf363ca545c5fe4fe1ed357f407d70dbfe8470"
#: Newest release tag as of 2026-12-03, a post-release of v0.11.0
#: (2026-06-10); conda-forge ships version 0.11.0, so v0.11.0 is the
#: pinned release and the post-release is noted, not used.
FENICS_POST_TAG = "v0.11.0.post0"
FENICS_POST_COMMIT = "fefdb2201b80a8f59527de2d461b9056906661d8"
FENICS_CONDA_BUILD = "py312h347f9e7_101"
FENICS_CONDA_SHA256 = (
    "8331441562bec57694122efc6f1218fb3cd96d31ef93ab3857a09d833cab8f00"
)
FENICS_LIBDOLFINX_BUILD = "py312hf02e3b9_101"
FENICS_ENV_VAR = "TEXTLAYOUT_FENICS"
FENICS_CACHE_DIRNAME = "textlayout-fenics"

#: Upstream ``python/demo/demo_poisson.py`` at ``v0.11.0`` (blob sha),
#: whose structure the probe script follows.
DEMO_POISSON_BLOB_SHA = "95c45b069cc490c1db5e2b36e3608a5e1ef500a7"

#: Fixed smoke case: the unit square, ``32 x 32`` triangles,
#: continuous Lagrange elements of degree 1.
NX = 32
NY = 32
EXPECTED_CELLS = 2048
EXPECTED_VERTICES = 1089
EXPECTED_DOFS = 1089

#: First-principles exact values for ``-Delta u =
#: 2*pi^2*sin(pi*x)*sin(pi*y)`` on the unit square with ``u = 0`` on
#: the boundary: the exact solution is ``u = sin(pi*x)*sin(pi*y)``.
#: The centre value is ``sin(pi/2)*sin(pi/2) = 1``; the L2 norm is
#: ``sqrt((int_0^1 sin^2(pi*x) dx)(int_0^1 sin^2(pi*y) dy)) =
#: sqrt(1/4) = 0.5``.
EXACT_CENTER_VALUE = 1.0
EXACT_L2_NORM = 0.5

#: Acceptance gates, set after the isolated 0.11.0 run on this
#: machine (see ``docs/integrations/fenics.md``); each gate sits well
#: above the observed error while still rejecting a wrong mesh, case
#: file, or install.
GATE_MAX_REL_CENTER_ERROR = 5e-3
GATE_MAX_REL_L2_ERROR = 5e-3
GATE_MAX_REL_L2_ERROR_NORM = 5e-3

_VERSION_RE = re.compile(r"(\d+\.\d+\.\d+)")
_FENICS_NAMES = ("fenicsx", "fenicsx.exe")
_STDOUT_RE = re.compile(
    r"fenics:,\s*(\d+),\s*(\d+),\s*(\d+),\s*"
    r"([0-9eE+\-.]+),\s*([0-9eE+\-.]+),\s*([0-9eE+\-.]+),\s*"
    r"([0-9eE+\-.]+),\s*([0-9eE+\-.]+)"
)


def exact_center_value() -> float:
    """Exact solution at the centre ``(0.5, 0.5)`` of the unit square."""

    return math.sin(math.pi * 0.5) * math.sin(math.pi * 0.5)


def exact_l2_norm() -> float:
    """Exact L2 norm of the solution over the unit square.

    ``||u||^2 = (int_0^1 sin^2(pi*x) dx) (int_0^1 sin^2(pi*y) dy)
    = (1/2)(1/2) = 1/4``, so ``||u|| = 0.5``.
    """

    return math.sqrt(0.5 * 0.5)


def poisson_script_text() -> str:
    """Return the ``poisson.py`` contents for the fixed smoke case.

    The structure follows the upstream DOLFINx demo
    ``python/demo/demo_poisson.py`` at ``v0.11.0`` (blob
    ``95c45b069cc490c1db5e2b36e3608a5e1ef500a7``): unit-square
    mesh, function space, Dirichlet boundary conditions located
    on the boundary facets, UFL variational problem, and
    ``dolfinx.fem.petsc.LinearProblem`` with a preonly/LU solver.
    The right-hand side and boundary data are changed to the
    sine case, whose exact solution ``u = sin(pi*x)*sin(pi*y)``
    has centre value 1.0 and L2 norm 0.5. The script writes
    ``fenics_solution.json`` in the working directory and prints
    one ``fenics:`` line per quantity, so the adapter can parse
    solver output without trusting printed text alone.
    """

    return (
        '"""Text-to-Layout FEniCS Poisson probe.\n'
        '\n'
        'Solves -Delta u = 2*pi^2*sin(pi*x)*sin(pi*y) with u = 0 on the boundary\n'
        'of the unit square, using DOLFINx 0.11.0 (continuous Lagrange elements\n'
        'of degree 1 on a 32 x 32 triangular mesh, serial LU solve via PETSc).\n'
        'The structure follows the upstream DOLFINx demo\n'
        '`python/demo/demo_poisson.py` at v0.11.0 (blob\n'
        '95c45b069cc490c1db5e2b36e3608a5e1ef500a7): unit-square mesh, function\n'
        'space, Dirichlet boundary conditions located on the boundary facets,\n'
        'UFL variational problem, `dolfinx.fem.petsc.LinearProblem` with a\n'
        'preonly/LU solver. The right-hand side and boundary data are changed\n'
        'to the sine case, whose exact solution u = sin(pi*x)*sin(pi*y) has\n'
        'centre value 1.0 and L2 norm 0.5. Writes fenics_solution.json in the\n'
        'working directory and prints one `fenics:` line per quantity.\n'
        '"""\n'
        '\n'
        'import json\n'
        'import math\n'
        'import time\n'
        '\n'
        'import numpy as np\n'
        'from mpi4py import MPI\n'
        'from petsc4py.PETSc import ScalarType\n'
        '\n'
        'import ufl\n'
        'from dolfinx import fem, geometry, mesh\n'
        'from dolfinx.fem.petsc import LinearProblem\n'
        '\n'
        'NX = 32\n'
        'NY = 32\n'
        'EXACT_CENTER_VALUE = 1.0\n'
        'EXACT_L2_NORM = 0.5\n'
        '\n'
        '\n'
        'def main():\n'
        '    started = time.perf_counter()\n'
        '    comm = MPI.COMM_WORLD\n'
        '    msh = mesh.create_unit_square(comm, NX, NY)\n'
        '    V = fem.functionspace(msh, ("Lagrange", 1))\n'
        '    tdim = msh.topology.dim\n'
        '    fdim = tdim - 1\n'
        '    facets = mesh.locate_entities_boundary(\n'
        '        msh, dim=fdim, marker=lambda x: np.full(x.shape[1], True, dtype=bool)\n'
        '    )\n'
        '    dofs = fem.locate_dofs_topological(V=V, entity_dim=fdim, entities=facets)\n'
        '    bc = fem.dirichletbc(value=ScalarType(0), dofs=dofs, V=V)\n'
        '    u = ufl.TrialFunction(V)\n'
        '    v = ufl.TestFunction(V)\n'
        '    x = ufl.SpatialCoordinate(msh)\n'
        '    f = 2 * math.pi**2 * ufl.sin(math.pi * x[0]) * ufl.sin(math.pi * x[1])\n'
        '    a = ufl.inner(ufl.grad(u), ufl.grad(v)) * ufl.dx\n'
        '    L = ufl.inner(f, v) * ufl.dx\n'
        '    problem = LinearProblem(\n'
        '        a,\n'
        '        L,\n'
        '        bcs=[bc],\n'
        '        petsc_options_prefix="textlayout_fenics_",\n'
        '        petsc_options={\n'
        '            "ksp_type": "preonly",\n'
        '            "pc_type": "lu",\n'
        '            "ksp_error_if_not_converged": True,\n'
        '        },\n'
        '    )\n'
        '    uh = problem.solve()\n'
        '    assert isinstance(uh, fem.Function)\n'
        '\n'
        '    u_ex = fem.Function(V)\n'
        '    u_ex.interpolate(lambda x: np.sin(np.pi * x[0]) * np.sin(np.pi * x[1]))\n'
        '\n'
        '    err_form = fem.form(ufl.inner(uh - u_ex, uh - u_ex) * ufl.dx)\n'
        '    l2_error = math.sqrt(comm.allreduce(fem.assemble_scalar(err_form), op=MPI.SUM))\n'
        '    norm_form = fem.form(ufl.inner(uh, uh) * ufl.dx)\n'
        '    l2_norm = math.sqrt(comm.allreduce(fem.assemble_scalar(norm_form), op=MPI.SUM))\n'
        '\n'
        '    points = np.array([[0.5, 0.5, 0.0]])\n'
        '    bb_tree = geometry.bb_tree(msh, tdim)\n'
        '    cell_candidates = geometry.compute_collisions_points(bb_tree, points)\n'
        '    colliding_cells = geometry.compute_colliding_cells(msh, cell_candidates, points)\n'
        '    cells = np.array([colliding_cells.links(0)[0]], dtype=np.int32)\n'
        '    center_value = float(uh.eval(points, cells)[0])\n'
        '\n'
        '    num_cells = int(msh.topology.index_map(tdim).size_global)\n'
        '    num_vertices = int(msh.topology.index_map(0).size_global)\n'
        '    num_dofs = int(V.dofmap.index_map.size_global)\n'
        '    runtime = time.perf_counter() - started\n'
        '\n'
        '    record = {\n'
        '        "schema": "textlayout.fenics-solution.v1",\n'
        '        "solver": "dolfinx",\n'
        '        "dolfinx_version": "0.11.0",\n'
        '        "case": "-Delta u = 2*pi^2*sin(pi*x)*sin(pi*y) on the unit square, "\n'
        '        "u = 0 on the boundary; CG1, 32 x 32 triangles, serial LU (PETSc)",\n'
        '        "mesh": {"nx": NX, "ny": NY, "cells": num_cells, "vertices": num_vertices},\n'
        '        "dofs": num_dofs,\n'
        '        "center_value": center_value,\n'
        '        "exact_center_value": EXACT_CENTER_VALUE,\n'
        '        "rel_center_error": abs(center_value - EXACT_CENTER_VALUE) / EXACT_CENTER_VALUE,\n'
        '        "l2_norm": l2_norm,\n'
        '        "exact_l2_norm": EXACT_L2_NORM,\n'
        '        "rel_l2_error": abs(l2_norm - EXACT_L2_NORM) / EXACT_L2_NORM,\n'
        '        "l2_error": l2_error,\n'
        '        "rel_l2_error_norm": l2_error / EXACT_L2_NORM,\n'
        '        "return_code": 0,\n'
        '        "solver_success": True,\n'
        '        "runtime_seconds": runtime,\n'
        '    }\n'
        '    with open("fenics_solution.json", "w", encoding="utf-8") as fh:\n'
        '        json.dump(record, fh, indent=2)\n'
        '        fh.write("\\n")\n'
        '    print(\n'
        '        "fenics:, {}, {}, {}, {}, {}, {}, {}, {}".format(\n'
        '            num_cells,\n'
        '            num_vertices,\n'
        '            num_dofs,\n'
        '            repr(center_value),\n'
        '            repr(l2_norm),\n'
        '            repr(l2_error),\n'
        '            repr(record["rel_center_error"]),\n'
        '            repr(record["rel_l2_error"]),\n'
        '        )\n'
        '    )\n'
        '\n'
        '\n'
        'if __name__ == "__main__":\n'
        '    main()\n'
    )
class FenicsInput(BaseModel):
    """Explicit inputs for the fixed sine Poisson smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    fenics_version: str = Field(default=FENICS_VERSION, pattern=r"^0\.11\.0$")
    fenics_commit: str = Field(default=FENICS_COMMIT, min_length=40, max_length=40)
    conda_build: str = Field(default=FENICS_CONDA_BUILD)
    conda_sha256: str = Field(default=FENICS_CONDA_SHA256, min_length=64, max_length=64)
    input_file: str = Field(default="poisson.py")
    nx: int = Field(default=NX, gt=0)
    ny: int = Field(default=NY, gt=0)
    exact_center_value: float = Field(default=exact_center_value(), gt=0)
    exact_l2_norm: float = Field(default=exact_l2_norm(), gt=0)
    expected_cells: int = Field(default=EXPECTED_CELLS, gt=0)
    expected_vertices: int = Field(default=EXPECTED_VERTICES, gt=0)
    expected_dofs: int = Field(default=EXPECTED_DOFS, gt=0)


@dataclass(frozen=True, slots=True)
class FenicsSolution:
    """Strict reading of a ``fenics_solution.json`` the probe writes."""

    cells: int
    vertices: int
    dofs: int
    center_value: float
    exact_center_value: float
    rel_center_error: float
    l2_norm: float
    exact_l2_norm: float
    rel_l2_error: float
    l2_error: float
    rel_l2_error_norm: float
    runtime_seconds: float


@dataclass(frozen=True, slots=True)
class FenicsStdout:
    """Values from the probe's printed ``fenics:`` line."""

    cells: int
    vertices: int
    dofs: int
    center_value: float
    l2_norm: float
    l2_error: float
    rel_center_error: float
    rel_l2_error: float


class FenicsRunAssessment(BaseModel):
    """Strict reading of a ``fenics_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.fenics-poisson-run\.v1$",
    )
    center_value: float = Field(gt=0)
    exact_center_value: float = Field(gt=0)
    rel_center_error: float = Field(ge=0)
    l2_norm: float = Field(gt=0)
    exact_l2_norm: float = Field(gt=0)
    rel_l2_error: float = Field(ge=0)
    l2_error: float = Field(ge=0)
    rel_l2_error_norm: float = Field(ge=0)
    cells: int = Field(gt=0)
    vertices: int = Field(gt=0)
    dofs: int = Field(gt=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> FenicsInput:
    """The one predeclared smoke case, from the module-level truth."""

    return FenicsInput()


def parse_solution_record(record: dict[str, Any]) -> FenicsSolution:
    """Parse and strictly validate a ``fenics_solution.json`` record.

    The schema, solver, version, mesh sizes, and both relative errors
    are re-derived here, never trusted from the record alone; a
    missing field, a wrong value, or a non-finite number is a hard
    parser failure, never a number.
    """

    if not isinstance(record, dict):
        raise ValueError("FEniCS solution record is not a JSON object")
    if record.get("schema") != "textlayout.fenics-solution.v1":
        raise ValueError(
            f"unexpected FEniCS solution schema: {record.get('schema')!r}"
        )
    if record.get("solver") != "dolfinx":
        raise ValueError(f"unexpected FEniCS solution solver: {record.get('solver')!r}")
    if record.get("dolfinx_version") != FENICS_VERSION:
        raise ValueError(
            "unexpected FEniCS solution version: "
            f"{record.get('dolfinx_version')!r}"
        )
    try:
        mesh_record = record["mesh"]
        cells = int(mesh_record["cells"])
        vertices = int(mesh_record["vertices"])
        dofs = int(record["dofs"])
        center = float(record["center_value"])
        exact_center = float(record["exact_center_value"])
        rel_center = float(record["rel_center_error"])
        l2 = float(record["l2_norm"])
        exact_l2 = float(record["exact_l2_norm"])
        rel_l2 = float(record["rel_l2_error"])
        l2_error = float(record["l2_error"])
        rel_l2_norm = float(record["rel_l2_error_norm"])
        runtime = float(record["runtime_seconds"])
        return_code = int(record["return_code"])
        solver_success = bool(record["solver_success"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"FEniCS solution record is missing required fields: {exc}") from exc
    if cells != EXPECTED_CELLS:
        raise ValueError(f"FEniCS solution cells are {cells}, expected {EXPECTED_CELLS}")
    if vertices != EXPECTED_VERTICES:
        raise ValueError(
            f"FEniCS solution vertices are {vertices}, expected {EXPECTED_VERTICES}"
        )
    if dofs != EXPECTED_DOFS:
        raise ValueError(f"FEniCS solution dofs are {dofs}, expected {EXPECTED_DOFS}")
    if exact_center != EXACT_CENTER_VALUE or exact_l2 != EXACT_L2_NORM:
        raise ValueError("FEniCS solution exact values do not match the sine case")
    for name, value in (
        ("center_value", center),
        ("l2_norm", l2),
        ("l2_error", l2_error),
        ("runtime_seconds", runtime),
    ):
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"FEniCS solution {name} is not a non-negative finite number")
    if center <= 0 or l2 <= 0:
        raise ValueError("FEniCS solution centre value and L2 norm must be positive")
    recomputed_rel_center = abs(center - exact_center) / exact_center
    recomputed_rel_l2 = abs(l2 - exact_l2) / exact_l2
    recomputed_rel_l2_norm = l2_error / exact_l2
    if abs(recomputed_rel_center - rel_center) > 1e-12:
        raise ValueError("FEniCS solution rel_center_error does not match its inputs")
    if abs(recomputed_rel_l2 - rel_l2) > 1e-12:
        raise ValueError("FEniCS solution rel_l2_error does not match its inputs")
    if abs(recomputed_rel_l2_norm - rel_l2_norm) > 1e-12:
        raise ValueError("FEniCS solution rel_l2_error_norm does not match its inputs")
    if return_code != 0 or not solver_success:
        raise ValueError("FEniCS solution record reports a failed solve")
    return FenicsSolution(
        cells=cells,
        vertices=vertices,
        dofs=dofs,
        center_value=center,
        exact_center_value=exact_center,
        rel_center_error=rel_center,
        l2_norm=l2,
        exact_l2_norm=exact_l2,
        rel_l2_error=rel_l2,
        l2_error=l2_error,
        rel_l2_error_norm=rel_l2_norm,
        runtime_seconds=runtime,
    )


def parse_fenics_stdout(text: str) -> FenicsStdout:
    """Parse the probe's printed ``fenics:`` line.

    The line carries the same eight numbers as ``fenics_solution.json``;
    the adapter cross-checks the two against each other. A missing
    line is a hard parser failure, never a number.
    """

    match = _STDOUT_RE.search(text)
    if match is None:
        raise ValueError("FEniCS stdout has no 'fenics:' line")
    return FenicsStdout(
        cells=int(match.group(1)),
        vertices=int(match.group(2)),
        dofs=int(match.group(3)),
        center_value=float(match.group(4)),
        l2_norm=float(match.group(5)),
        l2_error=float(match.group(6)),
        rel_center_error=float(match.group(7)),
        rel_l2_error=float(match.group(8)),
    )


def assess_fenics_run(run: dict[str, Any]) -> FenicsRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded numbers, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag.
    """

    try:
        results = run["results"]
        center = float(results["center_value"])
        exact_center = float(results["exact_center_value"])
        rel_center = abs(center - exact_center) / exact_center
        l2 = float(results["l2_norm"])
        exact_l2 = float(results["exact_l2_norm"])
        rel_l2 = abs(l2 - exact_l2) / exact_l2
        l2_error = float(results["l2_error"])
        rel_l2_norm = l2_error / exact_l2
        recomputed_rel_center = float(results["rel_center_error"])
        recomputed_rel_l2 = float(results["rel_l2_error"])
        recomputed_rel_l2_norm = float(results["rel_l2_error_norm"])
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and int(results["cells"]) == EXPECTED_CELLS
            and int(results["vertices"]) == EXPECTED_VERTICES
            and int(results["dofs"]) == EXPECTED_DOFS
            and abs(recomputed_rel_center - rel_center) <= 1e-9
            and abs(recomputed_rel_l2 - rel_l2) <= 1e-9
            and abs(recomputed_rel_l2_norm - rel_l2_norm) <= 1e-9
            and rel_center <= GATE_MAX_REL_CENTER_ERROR
            and rel_l2 <= GATE_MAX_REL_L2_ERROR
            and rel_l2_norm <= GATE_MAX_REL_L2_ERROR_NORM
        )
        return FenicsRunAssessment(
            record_schema=run["schema"],
            center_value=center,
            exact_center_value=exact_center,
            rel_center_error=rel_center,
            l2_norm=l2,
            exact_l2_norm=exact_l2,
            rel_l2_error=rel_l2,
            l2_error=l2_error,
            rel_l2_error_norm=rel_l2_norm,
            cells=int(results["cells"]),
            vertices=int(results["vertices"]),
            dofs=int(results["dofs"]),
            return_code=int(results["return_code"]),
            solver_success=bool(results["solver_success"]),
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"FEniCS run record is missing required fields: {exc}") from exc


def _python_from_candidate(candidate: Path) -> str | None:
    """Resolve a discovery candidate to a FEniCS-capable Python, or None.

    A file named ``python``/``python3`` is used as-is; a file named
    ``fenicsx`` resolves to the sibling ``bin/python`` of the same
    prefix; a directory resolves to its ``bin/python``.
    """

    if candidate.is_dir():
        for name in ("python", "python3"):
            python = candidate / "bin" / name
            if python.is_file() and os.access(python, os.X_OK):
                return str(python)
        return None
    if not candidate.is_file():
        return None
    if candidate.name in ("python", "python3"):
        return str(candidate)
    if candidate.name in _FENICS_NAMES:
        return _python_from_candidate(candidate.parent.parent)
    return None


def discover_fenics(explicit: str | None = None) -> str | None:
    """Return the discovered FEniCS-capable Python interpreter, or None.

    Order: explicit path, ``TEXTLAYOUT_FENICS``, the ``fenicsx``
    launcher on PATH and in the repository ``.tools`` tree (via
    ``textlayout.simulation.runners``; the interpreter is the sibling
    ``bin/python`` of the same prefix), then the isolated install at
    ``$HOME/.cache/textlayout-fenics/env/bin/python``. Discovery never
    installs, downloads, or executes any FEniCS workload beyond the
    ``import dolfinx`` version probe.
    """

    for raw in (explicit, os.environ.get(FENICS_ENV_VAR)):
        if raw:
            found = _python_from_candidate(Path(raw).expanduser())
            if found is not None:
                return found
    cli = find_executable(_FENICS_NAMES)
    if cli is not None:
        found = _python_from_candidate(Path(cli))
        if found is not None:
            return found
    cache_python = (
        Path.home() / ".cache" / FENICS_CACHE_DIRNAME / "env" / "bin" / "python"
    )
    if cache_python.is_file() and os.access(cache_python, os.X_OK):
        return str(cache_python)
    return None


def fenics_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered FEniCS Python, or None."""

    python = discover_fenics(explicit)
    if python is None:
        return None
    try:
        completed = subprocess.run(
            [python, "-c", "import dolfinx; print(dolfinx.__version__)"],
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


def fenics_available(explicit: str | None = None) -> bool:
    """True only when the pinned FEniCS 0.11.0 Python is discoverable."""

    if discover_fenics(explicit) is None:
        return False
    return fenics_version(explicit) == FENICS_VERSION


@dataclass(frozen=True, slots=True)
class FenicsAdapter:
    """Fixed-probe FEniCS adapter satisfying ``SolverAdapter``."""

    name: str = "fenics"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_fenics(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return fenics_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed sine Poisson smoke-case input; no solve is run here.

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
                solver="fenics",
                readiness_level=0,
                reason=f"FEniCS probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="fenics",
                readiness_level=0,
                reason=f"FEniCS probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        (out / inputs.input_file).write_text(
            poisson_script_text(), encoding="utf-8"
        )
        payload = out / "fenics_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="fenics",
            readiness_level=2,
            reason="FEniCS sine Poisson probe input prepared; no solve run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "input_file": str(out / inputs.input_file),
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
        """Run the pinned FEniCS Python on the probe and compare to theory."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="fenics",
                readiness_level=prepared.readiness_level,
                reason="Prepared FEniCS run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = FenicsInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="fenics",
                readiness_level=prepared.readiness_level,
                reason=f"FEniCS probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="fenics",
                readiness_level=prepared.readiness_level,
                reason=(
                    "FEniCS 0.11.0 is not installed; returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            python_path = self.discover(executable)
            if python_path is None:
                raise ValueError(
                    "FEniCS 0.11.0 Python disappeared after availability check"
                )
            command = [python_path, inputs.input_file]
            execution = run_subprocess(
                command,
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="fenics",
            )
            if execution.returncode != 0:
                raise ValueError(
                    f"FEniCS Poisson run failed with return code "
                    f"{execution.returncode}"
                )
            solution_path = out / "fenics_solution.json"
            require_artifact(solution_path, "FEniCS solution record")
            solution = parse_solution_record(
                json.loads(solution_path.read_text(encoding="utf-8"))
            )
            stdout_values = parse_fenics_stdout(execution.stdout)
            for name, from_json, from_stdout in (
                ("cells", solution.cells, stdout_values.cells),
                ("vertices", solution.vertices, stdout_values.vertices),
                ("dofs", solution.dofs, stdout_values.dofs),
            ):
                if from_json != from_stdout:
                    raise ValueError(
                        f"FEniCS stdout {name} ({from_stdout}) disagrees with "
                        f"fenics_solution.json ({from_json})"
                    )
            for name, json_value, stdout_value in (
                ("center_value", solution.center_value, stdout_values.center_value),
                ("l2_norm", solution.l2_norm, stdout_values.l2_norm),
                ("l2_error", solution.l2_error, stdout_values.l2_error),
                (
                    "rel_center_error",
                    solution.rel_center_error,
                    stdout_values.rel_center_error,
                ),
                ("rel_l2_error", solution.rel_l2_error, stdout_values.rel_l2_error),
            ):
                if abs(json_value - stdout_value) > 1e-12:
                    raise ValueError(
                        f"FEniCS stdout {name} ({stdout_value}) disagrees with "
                        f"fenics_solution.json ({json_value})"
                    )
            exact_center = inputs.exact_center_value
            exact_l2 = inputs.exact_l2_norm
            gates = {
                "cells": solution.cells == EXPECTED_CELLS,
                "vertices": solution.vertices == EXPECTED_VERTICES,
                "dofs": solution.dofs == EXPECTED_DOFS,
                "rel_center_error": (
                    solution.rel_center_error <= GATE_MAX_REL_CENTER_ERROR
                ),
                "rel_l2_error": solution.rel_l2_error <= GATE_MAX_REL_L2_ERROR,
                "rel_l2_error_norm": (
                    solution.rel_l2_error_norm <= GATE_MAX_REL_L2_ERROR_NORM
                ),
                "solver_success": execution.returncode == 0,
            }
            record = {
                "schema": "textlayout.fenics-poisson-run.v1",
                "engine": (
                    "dolfinx poisson.py (Poisson -Delta u = "
                    "2*pi^2*sin(pi*x)*sin(pi*y) on the unit square, u = 0 on "
                    "the boundary; CG1, 32 x 32 triangles, serial LU via PETSc)"
                ),
                "fenics_version": fenics_version(executable),
                "fenics_tag": FENICS_TAG,
                "fenics_commit": FENICS_COMMIT,
                "fenics_conda_build": FENICS_CONDA_BUILD,
                "fenics_conda_sha256": FENICS_CONDA_SHA256,
                "fenics_python": python_path,
                "fenics_python_sha256": _file_sha256(Path(python_path)),
                "truth": {
                    "nx": inputs.nx,
                    "ny": inputs.ny,
                    "exact_center_value": exact_center,
                    "exact_l2_norm": exact_l2,
                    "exact_solution": "u(x, y) = sin(pi*x)*sin(pi*y) for "
                    "-Delta u = 2*pi^2*sin(pi*x)*sin(pi*y), u = 0 on the "
                    "boundary; centre 1.0, L2 norm 0.5",
                    "mesh": "create_unit_square: unit square 1.0 x 1.0, "
                    "32 x 32 triangles",
                    "expected_cells": EXPECTED_CELLS,
                    "expected_vertices": EXPECTED_VERTICES,
                    "expected_dofs": EXPECTED_DOFS,
                },
                "solver_options": {
                    "command": "python poisson.py",
                    "demo": (
                        "upstream python/demo/demo_poisson.py at v0.11.0 "
                        f"(blob {DEMO_POISSON_BLOB_SHA})"
                    ),
                    "timeout_seconds": timeout_seconds,
                },
                "results": {
                    "center_value": solution.center_value,
                    "exact_center_value": exact_center,
                    "rel_center_error": solution.rel_center_error,
                    "l2_norm": solution.l2_norm,
                    "exact_l2_norm": exact_l2,
                    "rel_l2_error": solution.rel_l2_error,
                    "l2_error": solution.l2_error,
                    "rel_l2_error_norm": solution.rel_l2_error_norm,
                    "cells": solution.cells,
                    "vertices": solution.vertices,
                    "dofs": solution.dofs,
                    "return_code": execution.returncode,
                    "solver_success": execution.returncode == 0,
                    "runtime_seconds": execution.runtime_seconds,
                },
                "gates": {
                    "max_rel_center_error": GATE_MAX_REL_CENTER_ERROR,
                    "max_rel_l2_error": GATE_MAX_REL_L2_ERROR,
                    "max_rel_l2_error_norm": GATE_MAX_REL_L2_ERROR_NORM,
                    "expected_cells": EXPECTED_CELLS,
                    "expected_vertices": EXPECTED_VERTICES,
                    "expected_dofs": EXPECTED_DOFS,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    inputs.input_file: _file_sha256(out / inputs.input_file),
                },
                "output_file_hashes": {
                    "fenics_solution.json": _file_sha256(solution_path),
                },
            }
            run_path = out / "fenics_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "FEniCS run record")
            require_artifact(execution.stdout_path, "FEniCS stdout")
            require_artifact(execution.stderr_path, "FEniCS stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="fenics",
                readiness_level=prepared.readiness_level,
                reason=f"FEniCS Poisson run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "center_value": solution.center_value,
            "exact_center_value": exact_center,
            "rel_center_error": solution.rel_center_error,
            "l2_norm": solution.l2_norm,
            "exact_l2_norm": exact_l2,
            "rel_l2_error": solution.rel_l2_error,
            "l2_error": solution.l2_error,
            "rel_l2_error_norm": solution.rel_l2_error_norm,
            "cells": solution.cells,
            "vertices": solution.vertices,
            "dofs": solution.dofs,
            "all_gates_pass": all_pass,
            "fenics_version": record["fenics_version"],
            "fenics_commit": FENICS_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / "fenics_run.json"),
                "solution": str(out / "fenics_solution.json"),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="fenics",
            readiness_level=4 if all_pass else 3,
            reason=(
                "FEniCS 0.11.0 Poisson run executed; the centre value and "
                "L2 norm agree with the exact sin(pi*x)*sin(pi*y) solution "
                "within the gates."
                if all_pass
                else "FEniCS 0.11.0 Poisson run executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                solution.center_value,
                exact_center,
                GATE_MAX_REL_CENTER_ERROR * 100.0,
                "Poisson centre value vs exact sin(pi*x)*sin(pi*y) solution",
            ),
            warnings=(
                "Fixed sine Poisson probe only; not an electromagnetics, "
                "elasticity, fluids, transient, MPI, or full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"FEniCS {record['fenics_version']}",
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

    def parse(self, output: Path) -> FenicsRunAssessment:
        """Read a ``fenics_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "fenics_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"FEniCS run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("FEniCS run record is not a JSON object")
        return assess_fenics_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "fenics"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the DOLFINx 0.11.0 sine Poisson probe
        (``-Delta u = 2*pi^2*sin(pi*x)*sin(pi*y)`` on the unit square,
        ``u = 0`` on the boundary) solves to a centre value and L2
        norm that agree with the exact ``sin(pi*x)*sin(pi*y)``
        solution within the stated gates. No electromagnetics,
        elasticity, fluids, transient, MPI, or full-toolkit claim is
        implied.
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
            "schema": "textlayout.fenics-adapter-evidence.v1",
            "solver": "fenics",
            "required_fenics_version": FENICS_VERSION,
            "source_pin": FENICS_COMMIT,
            "conda_build": FENICS_CONDA_BUILD,
            "conda_sha256": FENICS_CONDA_SHA256,
            "quantity": "sine Poisson centre value and L2 norm vs the "
            "exact sin(pi*x)*sin(pi*y) solution on the unit square",
            "gates": {
                "max_rel_center_error": GATE_MAX_REL_CENTER_ERROR,
                "max_rel_l2_error": GATE_MAX_REL_L2_ERROR,
                "max_rel_l2_error_norm": GATE_MAX_REL_L2_ERROR_NORM,
                "expected_cells": EXPECTED_CELLS,
                "expected_vertices": EXPECTED_VERTICES,
                "expected_dofs": EXPECTED_DOFS,
            },
            "status": status.value,
            "parser": "textlayout.solvers.fenics_adapter.FenicsAdapter.parse",
            "result": result.to_dict(),
        }


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


__all__ = [
    "DEMO_POISSON_BLOB_SHA",
    "EXACT_CENTER_VALUE",
    "EXACT_L2_NORM",
    "EXPECTED_CELLS",
    "EXPECTED_DOFS",
    "EXPECTED_VERTICES",
    "FENICS_CACHE_DIRNAME",
    "FENICS_COMMIT",
    "FENICS_CONDA_BUILD",
    "FENICS_CONDA_SHA256",
    "FENICS_ENV_VAR",
    "FENICS_LIBDOLFINX_BUILD",
    "FENICS_POST_COMMIT",
    "FENICS_POST_TAG",
    "FENICS_SOURCE",
    "FENICS_TAG",
    "FENICS_VERSION",
    "GATE_MAX_REL_CENTER_ERROR",
    "GATE_MAX_REL_L2_ERROR",
    "GATE_MAX_REL_L2_ERROR_NORM",
    "NX",
    "NY",
    "FenicsAdapter",
    "FenicsInput",
    "FenicsRunAssessment",
    "FenicsSolution",
    "FenicsStdout",
    "assess_fenics_run",
    "default_input",
    "discover_fenics",
    "exact_center_value",
    "exact_l2_norm",
    "fenics_available",
    "fenics_version",
    "parse_fenics_stdout",
    "parse_solution_record",
    "poisson_script_text",
]
