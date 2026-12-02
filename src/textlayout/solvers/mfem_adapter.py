"""Typed MFEM adapter: ex1 Poisson probe on the unit square.

MFEM is the lightweight, general, scalable C++ finite element library
from Lawrence Livermore National Laboratory (``mfem/mfem``), covering
scalar and vector finite element discretizations for diffusion,
electromagnetics, elasticity, and fluids. The bounded scope is the
one hardware-free numeric surface it exposes that can be executed on
this machine and checked against a source-backed reference: the
upstream ``examples/ex1`` Poisson problem (``-Delta u = 1`` with
homogeneous Dirichlet boundary conditions) on the upstream
``data/inline-quad.mesh`` unit square (``4 x 4`` quadrilaterals,
``1.0 x 1.0``). ``ex1`` uniformly refines that mesh to at most
50,000 elements (5 levels: 16,384 elements, 129 x 129 vertices,
16,641 true unknowns at order 1) and writes the solution as a
``sol.gf`` grid function next to the refined mesh. The adapter
re-reads those two files independently (stdlib only, no MFEM import)
and compares the computed centre value and the discrete L2 norm
against the exact solution of ``-Delta u = 1`` on the unit square,
recomputed here from first principles as a Fourier sine series.
Electromagnetics, elasticity, fluids, transient runs, MPI execution,
GPU backends, and the rest of the toolkit are out of scope.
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

MFEM_SOURCE = "https://github.com/mfem/mfem"
MFEM_RELEASE = "4.10"
MFEM_TAG = "v4.10"
MFEM_TAG_OBJECT_SHA = "16b0b814a3ba15a56c7a04e02d047188800cc0bf"
MFEM_COMMIT = "d964264cdb9a13e94a201b6c236c7721e0c8765f"
MFEM_VERSION = "4.10"
MFEM_ENV_VAR = "TEXTLAYOUT_MFEM"
MFEM_CACHE_DIRNAME = "textlayout-mfem"

#: Fixed smoke case: the upstream ``data/inline-quad.mesh`` at
#: ``v4.10``, verbatim: an inline 4 x 4 quadrilateral mesh on the
#: unit square, ``sx = 1.0``, ``sy = 1.0``.
INLINE_QUAD_MESH_BLOB_SHA = "692520ac53023a058fc983bacb6f92468394f95b"
INLINE_QUAD_MESH_SHA256 = (
    "fa0f248d1002d12aa1da2128d4d78e089800396275d9066b0ebaad88df112327"
)

#: Upstream ``examples/ex1.cpp`` at ``v4.10`` (blob sha
#: ``754372fb12cb2d441597679853edb5c8a06d3f15``): ``-Delta u = 1``
#: with homogeneous Dirichlet boundary conditions, order 1, uniform
#: refinement to at most 50,000 elements.
EX1_CPP_BLOB_SHA = "754372fb12cb2d441597679853edb5c8a06d3f15"

#: Refinement outcome of ``ex1`` on the 16-element inline-quad mesh
#: (``ref_levels = floor(log(50000/16)/log(2)/2) = 5``): 16,384
#: quadrilateral elements on a 129 x 129 vertex grid; the order-1 H1
#: space has 16,641 true dofs (one per vertex). MFEM's
#: ``FormLinearSystem`` keeps the full true size -- essential
#: boundary rows become identity rows -- so the linear system is
#: also 16,641.
EXPECTED_ELEMENTS = 16384
EXPECTED_VERTICES = 16641
EXPECTED_TRUE_DOFS = 16641

#: First-principles exact values for ``-Delta u = 1`` on the unit
#: square with ``u = 0`` on the boundary, from the Fourier sine
#: series (see :func:`exact_solution` and :func:`exact_l2_norm`).
#: The centre value and the L2 norm are evaluated with 400 odd modes
#: per direction. The 400-mode centre value is within ~3e-08 relative of
#: the infinite series (the 800-mode value differs by 2.4e-08 relative,
#: and the 200-mode value by 1.9e-07); the L2-norm tail is below 1e-12
#: relative (the 800-mode value differs by 3.4e-14). Either tail is far
#: below the 5e-3 acceptance gates.
EXACT_CENTER_VALUE = 0.07367135126666945
EXACT_L2_NORM = 0.04126148960856897

#: Acceptance gates for the adapter's own recomputation. Both sit
#: well above the expected discretization error of the order-1
#: solution on the 129 x 129 grid (``O(h^2)`` with ``h = 1/128``)
#: while still rejecting a wrong mesh, case file, or binary.
GATE_MAX_REL_CENTER_ERROR = 5e-3
GATE_MAX_REL_L2_ERROR = 5e-3

_MFEM_EX1_NAMES = ("ex1",)
_UNKNOWN_RE = re.compile(r"Number of finite element unknowns:\s*(\d+)")
_SYSTEM_SIZE_RE = re.compile(r"Size of linear system:\s*(\d+)")
_IDENTITY_MARKERS = ("Finite element order", "Mesh file to use")

_SERIES_MODES = 400


def exact_solution(x: float, y: float, n_modes: int = _SERIES_MODES) -> float:
    """Exact solution of ``-Delta u = 1`` on the unit square, ``u = 0`` on the boundary.

    Expanding the right-hand side in a sine series,
    ``1 = sum_{m,n odd} 16/(m n pi^2) sin(m pi x) sin(n pi y)``,
    gives ``u(x, y) = sum_{m,n odd} 16/(m n pi^4 (m^2+n^2))
    sin(m pi x) sin(n pi y)``.
    """

    total = 0.0
    for m in range(1, n_modes + 1, 2):
        sin_mx = math.sin(m * math.pi * x)
        for n in range(1, n_modes + 1, 2):
            total += (
                sin_mx
                * math.sin(n * math.pi * y)
                / (m * n * (m * m + n * n))
            )
    return 16.0 * total / math.pi**4


def exact_center_value(n_modes: int = _SERIES_MODES) -> float:
    """Exact solution at the centre ``(0.5, 0.5)`` of the unit square."""

    return exact_solution(0.5, 0.5, n_modes)


def exact_l2_norm(n_modes: int = _SERIES_MODES) -> float:
    """Exact L2 norm of the solution over the unit square.

    ``||u||^2 = (1/4) sum_{m,n odd} (16/(m n pi^2))^2 /
    (pi^4 (m^2+n^2)^2)`` because
    ``||sin(m pi x) sin(n pi y)||^2 = 1/4``.
    """

    total = 0.0
    for m in range(1, n_modes + 1, 2):
        for n in range(1, n_modes + 1, 2):
            total += 1.0 / (m * m * n * n * (m * m + n * n) ** 2)
    return math.sqrt(64.0 * total / math.pi**8)


def inline_quad_mesh_text() -> str:
    """Return the upstream ``data/inline-quad.mesh`` contents.

    Verbatim at ``v4.10`` (blob sha
    ``692520ac53023a058fc983bacb6f92468394f95b``): an inline 4 x 4
    quadrilateral mesh on the unit square (``sx = 1.0``,
    ``sy = 1.0``).
    """

    return (
        "MFEM INLINE mesh v1.0\n"
        "\n"
        "type = quad\n"
        "nx = 4\n"
        "ny = 4\n"
        "sx = 1.0\n"
        "sy = 1.0\n"
    )


class MfemInput(BaseModel):
    """Explicit inputs for the fixed ex1 smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    mfem_release: str = Field(default=MFEM_RELEASE, pattern=r"^4\.10$")
    mfem_tag: str = Field(default=MFEM_TAG, pattern=r"^v4\.10$")
    mfem_commit: str = Field(default=MFEM_COMMIT, min_length=40, max_length=40)
    mfem_version: str = Field(default=MFEM_VERSION, pattern=r"^4\.10$")
    mesh_sha256: str = Field(default=INLINE_QUAD_MESH_SHA256, min_length=64, max_length=64)
    exact_center_value: float = Field(default=exact_center_value(), gt=0)
    exact_l2_norm: float = Field(default=exact_l2_norm(), gt=0)
    expected_elements: int = Field(default=EXPECTED_ELEMENTS, gt=0)
    expected_vertices: int = Field(default=EXPECTED_VERTICES, gt=0)
    expected_true_dofs: int = Field(default=EXPECTED_TRUE_DOFS, gt=0)


@dataclass(frozen=True, slots=True)
class Ex1Stdout:
    """Sizes ``ex1`` prints for the refined problem."""

    unknowns: int
    linear_system_size: int


@dataclass(frozen=True, slots=True)
class MfemMesh:
    """Independently parsed ``refined.mesh`` (MFEM mesh v1.0)."""

    vertices: tuple[tuple[float, float], ...]
    elements: tuple[tuple[int, int, int, int], ...]


@dataclass(frozen=True, slots=True)
class MfemSolution:
    """Independently parsed ``sol.gf`` grid function values."""

    values: tuple[float, ...]
    collection: str


class MfemRunAssessment(BaseModel):
    """Strict reading of an ``mfem_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.mfem-ex1-run\.v1$",
    )
    center_value: float = Field(gt=0)
    exact_center_value: float = Field(gt=0)
    rel_center_error: float = Field(ge=0)
    l2_norm: float = Field(gt=0)
    exact_l2_norm: float = Field(gt=0)
    rel_l2_error: float = Field(ge=0)
    elements: int = Field(gt=0)
    vertices: int = Field(gt=0)
    true_dofs: int = Field(gt=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> MfemInput:
    """The one predeclared smoke case, from the module-level truth."""

    return MfemInput()


def parse_ex1_stdout(text: str) -> Ex1Stdout:
    """Parse the problem sizes ``ex1`` prints to stdout.

    ``ex1`` prints ``Number of finite element unknowns: N`` and
    ``Size of linear system: M``. Both lines are required; a missing
    line is a hard parser failure, never a number.
    """

    unknowns_match = _UNKNOWN_RE.search(text)
    if unknowns_match is None:
        raise ValueError("ex1 stdout has no 'Number of finite element unknowns' line")
    size_match = _SYSTEM_SIZE_RE.search(text)
    if size_match is None:
        raise ValueError("ex1 stdout has no 'Size of linear system' line")
    return Ex1Stdout(
        unknowns=int(unknowns_match.group(1)),
        linear_system_size=int(size_match.group(1)),
    )


def parse_mfem_mesh(path: Path) -> MfemMesh:
    """Parse an MFEM mesh v1.0 file (``refined.mesh``) with stdlib only.

    Reads the ``elements`` section (attribute, geometry type, and
    four vertex indices per quadrilateral -- the geometry type must
    be ``3`` for ``SQUARE``) and the ``vertices`` section (``x y``
    per vertex). The ``boundary`` section and any ``nodes`` section
    are skipped. A missing section, a non-quadrilateral element, or
    an out-of-range vertex index is a hard parser failure.
    """

    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ValueError(f"MFEM mesh file is missing or unreadable: {exc}") from exc
    if not lines or lines[0].strip() != "MFEM mesh v1.0":
        raise ValueError("MFEM mesh file does not start with 'MFEM mesh v1.0'")
    # Section keyword -> index of the line holding it.
    sections: dict[str, int] = {}
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped in ("dimension", "elements", "boundary", "vertices", "nodes"):
            sections.setdefault(stripped, index)
    for required in ("dimension", "elements", "vertices"):
        if required not in sections:
            raise ValueError(f"MFEM mesh file has no '{required}' section")
    cursor = sections["dimension"] + 1
    while cursor < len(lines) and not lines[cursor].strip():
        cursor += 1
    if cursor >= len(lines) or lines[cursor].strip() != "2":
        raise ValueError("MFEM mesh file is not a 2D mesh")
    cursor = sections["elements"] + 1
    while cursor < len(lines) and not lines[cursor].strip():
        cursor += 1
    if cursor >= len(lines):
        raise ValueError("MFEM mesh 'elements' section has no count")
    try:
        element_count = int(lines[cursor].strip())
    except ValueError as exc:
        raise ValueError("MFEM mesh 'elements' count is not an integer") from exc
    elements: list[tuple[int, int, int, int]] = []
    cursor += 1
    while len(elements) < element_count and cursor < len(lines):
        stripped = lines[cursor].strip()
        cursor += 1
        if not stripped:
            continue
        parts = stripped.split()
        if len(parts) != 6:
            raise ValueError(
                "MFEM mesh element line does not have attribute + geometry "
                f"+ 4 vertices: {stripped!r}"
            )
        if parts[1] != "3":
            raise ValueError(
                f"MFEM mesh element geometry is {parts[1]!r}, expected '3' (SQUARE)"
            )
        try:
            indices = tuple(int(part) for part in parts[2:])
        except ValueError as exc:
            raise ValueError(
                f"MFEM mesh element line has non-integer indices: {stripped!r}"
            ) from exc
        elements.append((indices[0], indices[1], indices[2], indices[3]))
    if len(elements) != element_count:
        raise ValueError(
            f"MFEM mesh 'elements' section has {len(elements)} elements, expected {element_count}"
        )
    cursor = sections["vertices"] + 1
    while cursor < len(lines) and not lines[cursor].strip():
        cursor += 1
    if cursor >= len(lines):
        raise ValueError("MFEM mesh 'vertices' section has no count")
    try:
        vertex_count = int(lines[cursor].strip())
    except ValueError as exc:
        raise ValueError("MFEM mesh 'vertices' count is not an integer") from exc
    cursor += 1
    while cursor < len(lines) and not lines[cursor].strip():
        cursor += 1
    if cursor >= len(lines) or lines[cursor].strip() != "2":
        raise ValueError("MFEM mesh vertices are not 2D")
    vertices: list[tuple[float, float]] = []
    cursor += 1
    while len(vertices) < vertex_count and cursor < len(lines):
        stripped = lines[cursor].strip()
        cursor += 1
        if not stripped:
            continue
        parts = stripped.split()
        if len(parts) != 2:
            raise ValueError(f"MFEM mesh vertex line is not 'x y': {stripped!r}")
        try:
            vertices.append((float(parts[0]), float(parts[1])))
        except ValueError as exc:
            raise ValueError(f"MFEM mesh vertex line is not numeric: {stripped!r}") from exc
    if len(vertices) != vertex_count:
        raise ValueError(
            f"MFEM mesh 'vertices' section has {len(vertices)} vertices, "
            f"expected {vertex_count}"
        )
    for element in elements:
        for index in element:
            if index < 0 or index >= vertex_count:
                raise ValueError(f"MFEM mesh element references vertex {index} out of range")
    return MfemMesh(vertices=tuple(vertices), elements=tuple(elements))


def parse_mfem_gridfunction(path: Path) -> MfemSolution:
    """Parse an MFEM ``sol.gf`` grid function file with stdlib only.

    The header must name an order-1 H1 collection on a 2D mesh
    (``H1_2D_P1``); the values follow one per line. The count is
    checked by the caller against the mesh vertex count.
    """

    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ValueError(f"MFEM grid function file is missing or unreadable: {exc}") from exc
    if not lines or lines[0].strip() != "FiniteElementSpace":
        raise ValueError("MFEM grid function does not start with 'FiniteElementSpace'")
    collection = ""
    values_start = None
    for index, line in enumerate(lines[1:], start=1):
        stripped = line.strip()
        if stripped.startswith("FiniteElementCollection:"):
            collection = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("Ordering:"):
            values_start = index + 1
            break
    if not collection:
        raise ValueError("MFEM grid function has no FiniteElementCollection line")
    if collection != "H1_2D_P1":
        raise ValueError(f"MFEM grid function collection is {collection!r}, expected 'H1_2D_P1'")
    if values_start is None:
        raise ValueError("MFEM grid function has no Ordering line")
    values: list[float] = []
    for line in lines[values_start:]:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            values.append(float(stripped))
        except ValueError as exc:
            raise ValueError(f"MFEM grid function value is not numeric: {stripped!r}") from exc
    if not values:
        raise ValueError("MFEM grid function has no values")
    return MfemSolution(values=tuple(values), collection=collection)


def solution_center_value(mesh: MfemMesh, solution: MfemSolution) -> float:
    """Value of the grid function at the centre vertex ``(0.5, 0.5)``.

    For the order-1 H1 space the grid-function dofs are the mesh
    vertices in order, so the value at a vertex is its entry in the
    value list. A missing centre vertex is a hard failure.
    """

    if len(solution.values) != len(mesh.vertices):
        raise ValueError(
            f"grid function has {len(solution.values)} values for "
            f"{len(mesh.vertices)} mesh vertices"
        )
    for index, (x, y) in enumerate(mesh.vertices):
        if abs(x - 0.5) < 1e-12 and abs(y - 0.5) < 1e-12:
            return solution.values[index]
    raise ValueError("MFEM mesh has no vertex at (0.5, 0.5)")


def _quad_area(corners: tuple[tuple[float, float], ...]) -> float:
    """Area of a quadrilateral from its corner coordinates (shoelace)."""

    total = 0.0
    for i in range(4):
        x1, y1 = corners[i]
        x2, y2 = corners[(i + 1) % 4]
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def discrete_l2_norm(mesh: MfemMesh, solution: MfemSolution) -> float:
    """Discrete L2 norm of the grid function (composite trapezoid rule).

    Each quadrilateral contributes ``area / 4 * sum(u_i^2)`` over its
    four corner values; the square root of the sum over all elements
    is the norm. This is the trapezoid rule on the refined grid, so
    it agrees with the exact L2 norm to ``O(h^2)``.
    """

    if len(solution.values) != len(mesh.vertices):
        raise ValueError(
            f"grid function has {len(solution.values)} values for "
            f"{len(mesh.vertices)} mesh vertices"
        )
    total = 0.0
    for element in mesh.elements:
        corners = tuple(mesh.vertices[index] for index in element)
        area = _quad_area(corners)
        total += area / 4.0 * sum(solution.values[index] ** 2 for index in element)
    if total < 0.0 or not math.isfinite(total):
        raise ValueError("discrete L2 norm accumulation is not finite")
    return math.sqrt(total)


def assess_mfem_run(run: dict[str, Any]) -> MfemRunAssessment:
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
        recomputed_rel_center = float(results["rel_center_error"])
        recomputed_rel_l2 = float(results["rel_l2_error"])
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and int(results["elements"]) == EXPECTED_ELEMENTS
            and int(results["vertices"]) == EXPECTED_VERTICES
            and int(results["true_dofs"]) == EXPECTED_TRUE_DOFS
            and abs(recomputed_rel_center - rel_center) <= 1e-9
            and abs(recomputed_rel_l2 - rel_l2) <= 1e-9
            and rel_center <= GATE_MAX_REL_CENTER_ERROR
            and rel_l2 <= GATE_MAX_REL_L2_ERROR
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"MFEM run record is missing required fields: {exc}") from exc
    return MfemRunAssessment(
        record_schema=run["schema"],
        center_value=center,
        exact_center_value=exact_center,
        rel_center_error=rel_center,
        l2_norm=l2,
        exact_l2_norm=exact_l2,
        rel_l2_error=rel_l2,
        elements=int(results["elements"]),
        vertices=int(results["vertices"]),
        true_dofs=int(results["true_dofs"]),
        return_code=int(results["return_code"]),
        solver_success=bool(results["solver_success"]),
        all_gates_pass=all_pass,
    )


def _candidate_ex1(candidate: Path) -> str | None:
    """Resolve a discovery candidate to an ``ex1`` binary, or None.

    A file named ``ex1`` is used as-is; a directory resolves to its
    ``ex1`` or ``bin/ex1``.
    """

    if candidate.is_dir():
        for sub in ("ex1", "bin/ex1"):
            binary = candidate / sub
            if binary.is_file() and os.access(binary, os.X_OK):
                return str(binary)
        return None
    if not candidate.is_file():
        return None
    if candidate.name == "ex1":
        return str(candidate)
    return None


def discover_mfem_ex1(explicit: str | None = None) -> str | None:
    """Return the discovered MFEM ``ex1`` binary path, or None.

    Order: explicit path, ``TEXTLAYOUT_MFEM``, the ``ex1`` binary on
    PATH and in the repository ``.tools`` tree (via
    ``textlayout.simulation.runners``), then the isolated install at
    ``$HOME/.cache/textlayout-mfem/install/bin/ex1`` and the
    in-source build at
    ``$HOME/.cache/textlayout-mfem/src/examples/ex1``. Discovery
    never installs, downloads, or executes any MFEM workload beyond
    the ``-h`` identity probe.
    """

    for raw in (explicit, os.environ.get(MFEM_ENV_VAR)):
        if raw:
            found = _candidate_ex1(Path(raw).expanduser())
            if found is not None:
                return found
    cli = find_executable(_MFEM_EX1_NAMES)
    if cli is not None:
        return cli
    for candidate in (
        Path.home() / ".cache" / MFEM_CACHE_DIRNAME / "install" / "bin" / "ex1",
        Path.home() / ".cache" / MFEM_CACHE_DIRNAME / "src" / "examples" / "ex1",
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def mfem_ex1_identity(explicit: str | None = None) -> bool:
    """True when the discovered binary answers as MFEM's ``ex1``.

    ``ex1`` has no ``--version`` flag; the identity probe runs
    ``ex1 -h`` and requires the usage text to name the example's own
    options (``Finite element order``, ``Mesh file to use``).
    """

    binary = discover_mfem_ex1(explicit)
    if binary is None:
        return False
    try:
        completed = subprocess.run(
            [binary, "-h"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    text = completed.stdout + "\n" + completed.stderr
    return all(marker in text for marker in _IDENTITY_MARKERS)


def mfem_available(explicit: str | None = None) -> bool:
    """True only when MFEM's ``ex1`` is discoverable and identifies itself."""

    if discover_mfem_ex1(explicit) is None:
        return False
    return mfem_ex1_identity(explicit)


@dataclass(frozen=True, slots=True)
class MfemAdapter:
    """Fixed-probe MFEM adapter satisfying ``SolverAdapter``."""

    name: str = "mfem"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_mfem_ex1(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return mfem_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed ex1 smoke-case inputs; no solve is run here.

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
                solver="mfem",
                readiness_level=0,
                reason=f"MFEM probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="mfem",
                readiness_level=0,
                reason=f"MFEM probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        (out / "inline-quad.mesh").write_text(inline_quad_mesh_text(), encoding="utf-8")
        payload = out / "mfem_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="mfem",
            readiness_level=2,
            reason="MFEM ex1 probe inputs prepared; no solve run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "mesh_input": str(out / "inline-quad.mesh"),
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
        """Run ``ex1`` on the probe and compare to theory."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="mfem",
                readiness_level=prepared.readiness_level,
                reason="Prepared MFEM run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = MfemInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="mfem",
                readiness_level=prepared.readiness_level,
                reason=f"MFEM probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="mfem",
                readiness_level=prepared.readiness_level,
                reason="MFEM ex1 is not installed; returning SKIPPED_SOLVER_ABSENT.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            binary = self.discover(executable)
            if binary is None:
                raise ValueError("MFEM ex1 disappeared after availability check")
            if hashlib.sha256((out / "inline-quad.mesh").read_bytes()).hexdigest() != (
                inputs.mesh_sha256
            ):
                raise ValueError("staged inline-quad.mesh hash does not match the pinned input")
            execution = run_subprocess(
                [binary, "-m", "inline-quad.mesh", "-o", "1", "-no-vis"],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="mfem",
            )
            if execution.returncode != 0:
                raise ValueError(
                    f"MFEM ex1 run failed with return code {execution.returncode}"
                )
            refined_mesh_path = out / "refined.mesh"
            solution_path = out / "sol.gf"
            require_artifact(refined_mesh_path, "MFEM refined mesh")
            require_artifact(solution_path, "MFEM solution grid function")
            sizes = parse_ex1_stdout(execution.stdout)
            mesh = parse_mfem_mesh(refined_mesh_path)
            solution = parse_mfem_gridfunction(solution_path)
            center = solution_center_value(mesh, solution)
            l2 = discrete_l2_norm(mesh, solution)
            exact_center = inputs.exact_center_value
            exact_l2 = inputs.exact_l2_norm
            rel_center_error = abs(center - exact_center) / exact_center
            rel_l2_error = abs(l2 - exact_l2) / exact_l2
            gates = {
                "elements": len(mesh.elements) == EXPECTED_ELEMENTS,
                "vertices": len(mesh.vertices) == EXPECTED_VERTICES,
                "true_dofs": sizes.unknowns == EXPECTED_TRUE_DOFS,
                "linear_system_size": sizes.linear_system_size == EXPECTED_TRUE_DOFS,
                "rel_center_error": rel_center_error <= GATE_MAX_REL_CENTER_ERROR,
                "rel_l2_error": rel_l2_error <= GATE_MAX_REL_L2_ERROR,
                "solver_success": execution.returncode == 0,
            }
            record = {
                "schema": "textlayout.mfem-ex1-run.v1",
                "engine": (
                    "MFEM ex1 on upstream data/inline-quad.mesh "
                    "(Poisson -Delta u = 1 on the unit square, u = 0 on the boundary)"
                ),
                "mfem_release": MFEM_RELEASE,
                "mfem_tag": MFEM_TAG,
                "mfem_commit": MFEM_COMMIT,
                "mfem_version": MFEM_VERSION,
                "mfem_ex1": binary,
                "mfem_ex1_sha256": hashlib.sha256(Path(binary).read_bytes()).hexdigest(),
                "truth": {
                    "exact_center_value": exact_center,
                    "exact_l2_norm": exact_l2,
                    "exact_solution": "u(x, y) = sum_{m,n odd} 16/(m n pi^4 (m^2+n^2)) "
                    "sin(m pi x) sin(n pi y) for -Delta u = 1, u = 0 on the boundary; "
                    "centre 0.07367135126666945, L2 norm 0.04126148960856897",
                    "mesh": "inline-quad.mesh: unit square 1.0 x 1.0, 4 x 4 quadrilaterals",
                    "expected_elements": EXPECTED_ELEMENTS,
                    "expected_vertices": EXPECTED_VERTICES,
                    "expected_true_dofs": EXPECTED_TRUE_DOFS,
                },
                "solver_options": {
                    "command": "ex1 -m inline-quad.mesh -o 1 -no-vis",
                    "timeout_seconds": timeout_seconds,
                },
                "results": {
                    "center_value": center,
                    "exact_center_value": exact_center,
                    "rel_center_error": rel_center_error,
                    "l2_norm": l2,
                    "exact_l2_norm": exact_l2,
                    "rel_l2_error": rel_l2_error,
                    "elements": len(mesh.elements),
                    "vertices": len(mesh.vertices),
                    "true_dofs": sizes.unknowns,
                    "linear_system_size": sizes.linear_system_size,
                    "return_code": execution.returncode,
                    "solver_success": execution.returncode == 0,
                    "runtime_seconds": execution.runtime_seconds,
                },
                "gates": {
                    "max_rel_center_error": GATE_MAX_REL_CENTER_ERROR,
                    "max_rel_l2_error": GATE_MAX_REL_L2_ERROR,
                    "expected_elements": EXPECTED_ELEMENTS,
                    "expected_vertices": EXPECTED_VERTICES,
                    "expected_true_dofs": EXPECTED_TRUE_DOFS,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    "inline-quad.mesh": hashlib.sha256(
                        (out / "inline-quad.mesh").read_bytes()
                    ).hexdigest(),
                },
                "output_file_hashes": {
                    "refined.mesh": hashlib.sha256(refined_mesh_path.read_bytes()).hexdigest(),
                    "sol.gf": hashlib.sha256(solution_path.read_bytes()).hexdigest(),
                },
            }
            run_path = out / "mfem_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "MFEM run record")
            require_artifact(execution.stdout_path, "MFEM ex1 stdout")
            require_artifact(execution.stderr_path, "MFEM ex1 stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="mfem",
                readiness_level=prepared.readiness_level,
                reason=f"MFEM ex1 run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "center_value": center,
            "exact_center_value": exact_center,
            "rel_center_error": rel_center_error,
            "l2_norm": l2,
            "exact_l2_norm": exact_l2,
            "rel_l2_error": rel_l2_error,
            "elements": len(mesh.elements),
            "vertices": len(mesh.vertices),
            "true_dofs": sizes.unknowns,
            "linear_system_size": sizes.linear_system_size,
            "all_gates_pass": all_pass,
            "mfem_version": MFEM_VERSION,
            "mfem_commit": MFEM_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / "mfem_run.json"),
                "refined_mesh": str(out / "refined.mesh"),
                "solution": str(out / "sol.gf"),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="mfem",
            readiness_level=4 if all_pass else 3,
            reason=(
                "MFEM 4.10 ex1 run executed; the centre value and "
                "discrete L2 norm agree with the first-principles "
                "Fourier-series exact solution within the gates."
                if all_pass
                else "MFEM 4.10 ex1 run executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                center,
                exact_center,
                GATE_MAX_REL_CENTER_ERROR * 100.0,
                "ex1 centre value vs first-principles exact solution",
            ),
            warnings=(
                "Fixed ex1 Poisson probe only; not an electromagnetics, "
                "elasticity, fluids, transient, MPI, GPU, or full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"MFEM {MFEM_VERSION}",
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

    def parse(self, output: Path) -> MfemRunAssessment:
        """Read an ``mfem_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "mfem_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"MFEM run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("MFEM run record is not a JSON object")
        return assess_mfem_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "mfem"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: MFEM 4.10 ``ex1`` solves the upstream
        Poisson problem ``-Delta u = 1`` on the unit square, and the
        independently re-read ``sol.gf`` centre value and discrete L2
        norm agree with the first-principles Fourier-series exact
        solution within the stated gates. No electromagnetics,
        elasticity, fluids, transient, MPI, GPU, or full-toolkit
        claim is implied.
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
            "schema": "textlayout.mfem-adapter-evidence.v1",
            "solver": "mfem",
            "required_mfem_version": MFEM_VERSION,
            "required_mfem_release": MFEM_RELEASE,
            "source_pin": MFEM_COMMIT,
            "tag_object_sha": MFEM_TAG_OBJECT_SHA,
            "quantity": "ex1 Poisson centre value and discrete L2 norm vs "
            "the Fourier-series exact solution of -Delta u = 1 on the unit square",
            "gates": {
                "max_rel_center_error": GATE_MAX_REL_CENTER_ERROR,
                "max_rel_l2_error": GATE_MAX_REL_L2_ERROR,
                "expected_elements": EXPECTED_ELEMENTS,
                "expected_vertices": EXPECTED_VERTICES,
                "expected_true_dofs": EXPECTED_TRUE_DOFS,
            },
            "status": status.value,
            "parser": "textlayout.solvers.mfem_adapter.MfemAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "EX1_CPP_BLOB_SHA",
    "EXACT_CENTER_VALUE",
    "EXACT_L2_NORM",
    "EXPECTED_ELEMENTS",
    "EXPECTED_TRUE_DOFS",
    "EXPECTED_VERTICES",
    "GATE_MAX_REL_CENTER_ERROR",
    "GATE_MAX_REL_L2_ERROR",
    "INLINE_QUAD_MESH_BLOB_SHA",
    "INLINE_QUAD_MESH_SHA256",
    "MFEM_CACHE_DIRNAME",
    "MFEM_COMMIT",
    "MFEM_ENV_VAR",
    "MFEM_RELEASE",
    "MFEM_SOURCE",
    "MFEM_TAG",
    "MFEM_TAG_OBJECT_SHA",
    "MFEM_VERSION",
    "Ex1Stdout",
    "MfemAdapter",
    "MfemInput",
    "MfemMesh",
    "MfemRunAssessment",
    "MfemSolution",
    "assess_mfem_run",
    "default_input",
    "discrete_l2_norm",
    "discover_mfem_ex1",
    "exact_center_value",
    "exact_l2_norm",
    "exact_solution",
    "inline_quad_mesh_text",
    "mfem_available",
    "mfem_ex1_identity",
    "parse_ex1_stdout",
    "parse_mfem_gridfunction",
    "parse_mfem_mesh",
    "solution_center_value",
]
