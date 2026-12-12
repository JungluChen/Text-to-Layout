"""Typed VisPy adapter: headless geometry and transform probe.

VisPy (``github.com/vispy/vispy``) is the BSD-3-Clause GPU
visualisation library.  In Text-to-Layout it is the interactive
rendering counterpart of the mesh-measure probe (#091 PyVista) and
the mesh-I/O probe (#092 Meshio): layout blocks are 3D solids whose
geometry a viewer must build, bound, and transform before any pixel
is drawn.

The bounded scope is the deterministic, display-free surface that
can be executed on this machine and checked against predeclared
truth: ``vispy.geometry.create_box`` builds one 60 x 50 x 10 um box
(24 vertices, 12 faces, surface area exactly 8200.0 um^2),
``vispy.geometry.create_sphere`` builds one latitude-method sphere
of radius 10 um (20 rows x 40 cols, 762 vertices, 1520 faces) whose
faceted area and volume sit below the analytic ``4*pi*r^2`` /
``4/3*pi*r^3`` by the known discretisation bias, and
``vispy.visuals.transforms.MatrixTransform`` maps three fixed points
through a scale-then-translate scene transform.  Every number is
recomputed from the recorded vertices and faces with stdlib math
(cross products and the divergence theorem), never trusted from the
tool or from the run record's own flags.

No canvas is created, no OpenGL context is opened, and nothing is
rendered: headless geometry/scene-graph computation is the whole
claim.  Interactive rendering, other visuals, other sphere methods,
and any full-toolkit claim are out of scope.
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
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus, QuantityEvidence
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison

VISPY_SOURCE = "https://github.com/vispy/vispy"
#: Pinned VisPy: 0.17.0, the latest release at review time (GitHub
#: release v0.17.0, published 2026-09-08; the tag points directly at
#: this commit).  VisPy is not a project extra, so the adapter's
#: exact-version gate means the live test runs wherever the pinned
#: isolated install is present and skips in CI.
VISPY_VERSION = "0.17.0"
#: GitHub tag ``v0.17.0`` peeled to its commit.
VISPY_PIN = "117b054598f4758b598f4b8f48feea48c11fe7b0"
#: PyPI wheel for CPython 3.12 / manylinux x86_64 (2,670,947 bytes),
#: the pinned install artifact on the evidence platform.
VISPY_WHEEL = (
    "vispy-0.17.0-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl"
)
VISPY_WHEEL_SHA256 = "9e8d65572d164a8ab690815feee9f7b6848fe5a3ce761a9082ad0580c398ff3f"
#: PyPI sdist ``vispy-0.17.0.tar.gz`` (5,527,987 bytes), recorded
#: for completeness.
VISPY_SDIST_SHA256 = "20c2b51c3fc6f2700a648ede8560376dabdc5d258184cef8f6a34b3b4c80e46f"
VISPY_LICENSE = "BSD-3-Clause"
#: NumPy resolved by pip for ``vispy==0.17.0``: 2.5.5.  Recorded,
#: not gated.
NUMPY_VERSION = "2.5.5"
VISPY_ENV_VAR = "TEXTLAYOUT_VISPY"
VISPY_CACHE_DIRNAME = "textlayout-vispy"

#: Fixed smoke case.  ``create_box(width=60, height=50, depth=10)``
#: maps width to x, depth to y, and height to z, centred on the
#: origin: bounds x (-30, 30), y (-5, 5), z (-25, 25).
COMPONENT_NAME = "VispyProbe"
BOX_WIDTH_UM = 60.0
BOX_HEIGHT_UM = 50.0
BOX_DEPTH_UM = 10.0
BOX_BOUNDS_UM = (-30.0, 30.0, -5.0, 5.0, -25.0, 25.0)
BOX_AREA_UM2 = 2.0 * (60.0 * 50.0 + 60.0 * 10.0 + 50.0 * 10.0)
BOX_N_VERTICES = 24
BOX_N_FACES = 12
BOX_N_OUTLINE_EDGES = 24

SPHERE_RADIUS_UM = 10.0
SPHERE_ROWS = 20
SPHERE_COLS = 40
SPHERE_BOUNDS_UM = (-10.0, 10.0, -10.0, 10.0, -10.0, 10.0)
SPHERE_AREA_UM2 = 4.0 * math.pi * SPHERE_RADIUS_UM**2
SPHERE_VOLUME_UM3 = 4.0 / 3.0 * math.pi * SPHERE_RADIUS_UM**3
SPHERE_N_VERTICES = 762
SPHERE_N_FACES = 1520

#: Scale-then-translate scene transform: p' = (2, 3, 4) * p + (1, 2, 3).
TRANSFORM_SCALE = (2.0, 3.0, 4.0)
TRANSFORM_TRANSLATE = (1.0, 2.0, 3.0)
TRANSFORM_INPUT_POINTS: tuple[tuple[float, float, float], ...] = (
    (0.0, 0.0, 0.0),
    (1.0, 1.0, 1.0),
    (-30.0, -5.0, -25.0),
)
TRANSFORM_EXPECTED_POINTS: tuple[tuple[float, float, float], ...] = (
    (1.0, 2.0, 3.0),
    (3.0, 5.0, 7.0),
    (-59.0, -13.0, -97.0),
)

#: Acceptance gates.  Box coordinates are small integers, exact in
#: float32, so the box area error is 0.0; the 1e-9 gate sits far
#: above float noise while rejecting a wrong geometry or install.
#: The faceted sphere underestimates the analytic area/volume by
#: construction (chords inside the sphere): the observed signed
#: errors are about -0.503% (area) and -0.922% (volume), so the
#: gates require the correct sign and a magnitude within 1% / 2% --
#: tight enough to reject a wrong radius, row/col count, or method.
GATE_MAX_REL_BOX_AREA_ERROR = 1e-9
GATE_MAX_REL_SPHERE_AREA_ERROR = 0.01
GATE_MAX_REL_SPHERE_VOLUME_ERROR = 0.02
GATE_MAX_REL_VERTEX_RADIUS_ERROR = 1e-6
GATE_MAX_TRANSFORM_ABS_ERROR = 1e-9

Point = tuple[float, float, float]
Face = tuple[int, int, int]


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


class VispyInput(BaseModel):
    """Explicit inputs for the fixed headless smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    vispy_version: str = Field(default=VISPY_VERSION, pattern=r"^0\.17\.0$")
    wheel_sha256: str = Field(default=VISPY_WHEEL_SHA256, min_length=64, max_length=64)
    git_pin: str = Field(default=VISPY_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    box_width_um: float = Field(default=BOX_WIDTH_UM, gt=0)
    box_height_um: float = Field(default=BOX_HEIGHT_UM, gt=0)
    box_depth_um: float = Field(default=BOX_DEPTH_UM, gt=0)
    box_bounds_um: tuple[float, float, float, float, float, float] = Field(default=BOX_BOUNDS_UM)
    box_area_um2: float = Field(default=BOX_AREA_UM2, gt=0)
    sphere_radius_um: float = Field(default=SPHERE_RADIUS_UM, gt=0)
    sphere_rows: int = Field(default=SPHERE_ROWS, gt=0)
    sphere_cols: int = Field(default=SPHERE_COLS, gt=0)
    transform_scale: tuple[float, float, float] = Field(default=TRANSFORM_SCALE)
    transform_translate: tuple[float, float, float] = Field(default=TRANSFORM_TRANSLATE)
    command: str = Field(
        default=(
            "VispyProbe: headless create_box(width=60,height=50,depth=10) "
            "area/bounds/normals; create_sphere(rows=20,cols=40,radius=10,"
            "method='latitude') area/volume/bounds/vertex-radii; "
            "MatrixTransform scale(2,3,4) then translate(1,2,3) on 3 points; "
            "no canvas, no OpenGL, no rendering"
        )
    )


class VispyRunAssessment(BaseModel):
    """Strict reading of a ``vispy_run.json`` produced by this adapter."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.vispy-geometry-run\.v1$",
    )
    vispy_version: str
    box_area_um2: float = Field(gt=0)
    box_bounds_um: tuple[float, float, float, float, float, float]
    box_n_vertices: int = Field(gt=0)
    box_n_faces: int = Field(gt=0)
    box_n_outline_edges: int = Field(ge=0)
    sphere_area_um2: float = Field(gt=0)
    sphere_volume_um3: float = Field(gt=0)
    sphere_bounds_um: tuple[float, float, float, float, float, float]
    sphere_n_vertices: int = Field(gt=0)
    sphere_n_faces: int = Field(gt=0)
    rel_box_area_error: float = Field(ge=0)
    signed_rel_sphere_area_error: float
    signed_rel_sphere_volume_error: float
    max_rel_vertex_radius_error: float = Field(ge=0)
    max_transform_abs_error: float = Field(ge=0)
    gates: dict[str, bool]
    all_gates_pass: bool


def default_input() -> VispyInput:
    return VispyInput()


# --- Independent stdlib geometry --------------------------------------------


def _cross(a: Point, b: Point) -> Point:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _sub(a: Point, b: Point) -> Point:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def mesh_area_um2(vertices: list[Point], faces: list[Face]) -> float:
    total = 0.0
    for a, b, c in faces:
        cx, cy, cz = _cross(_sub(vertices[b], vertices[a]), _sub(vertices[c], vertices[a]))
        total += 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz)
    return total


def mesh_volume_um3(vertices: list[Point], faces: list[Face]) -> float:
    """Signed volume by the divergence theorem: sum dot(a, cross(b, c)) / 6."""

    total = 0.0
    for a, b, c in faces:
        cx, cy, cz = _cross(vertices[b], vertices[c])
        va = vertices[a]
        total += va[0] * cx + va[1] * cy + va[2] * cz
    return total / 6.0


def mesh_bounds_um(
    vertices: list[Point],
) -> tuple[float, float, float, float, float, float]:
    xs = [p[0] for p in vertices]
    ys = [p[1] for p in vertices]
    zs = [p[2] for p in vertices]
    return (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))


def box_numbers(
    vertices: list[Point],
    faces: list[Face],
    normals: list[Point],
    outline_edges: list[tuple[int, int]],
) -> dict[str, Any]:
    return {
        "area_um2": mesh_area_um2(vertices, faces),
        "bounds_um": list(mesh_bounds_um(vertices)),
        "n_vertices": len(vertices),
        "n_faces": len(faces),
        "n_outline_edges": len(outline_edges),
        "vertices": [list(p) for p in vertices],
        "faces": [list(f) for f in faces],
        "normals": [list(p) for p in normals],
        "outline_edges": [list(e) for e in outline_edges],
    }


def sphere_numbers(vertices: list[Point], faces: list[Face]) -> dict[str, Any]:
    return {
        "area_um2": mesh_area_um2(vertices, faces),
        "volume_um3": mesh_volume_um3(vertices, faces),
        "bounds_um": list(mesh_bounds_um(vertices)),
        "n_vertices": len(vertices),
        "n_faces": len(faces),
        "max_rel_vertex_radius_error": max(
            rel_err(math.sqrt(p[0] ** 2 + p[1] ** 2 + p[2] ** 2), SPHERE_RADIUS_UM)
            for p in vertices
        ),
        "vertices": [list(p) for p in vertices],
        "faces": [list(f) for f in faces],
    }


def transform_numbers(mapped: list[Point]) -> dict[str, Any]:
    return {
        "input_points": [list(p) for p in TRANSFORM_INPUT_POINTS],
        "mapped_points": [list(p) for p in mapped],
        "max_abs_error": max(
            abs(mapped[i][axis] - TRANSFORM_EXPECTED_POINTS[i][axis])
            for i in range(len(mapped))
            for axis in range(3)
        ),
    }


# --- Gates and run assessment ------------------------------------------------


def gate_results(
    box: dict[str, Any],
    sphere: dict[str, Any],
    transform: dict[str, Any],
    version: str,
) -> dict[str, bool]:
    """Judge one run's recomputed numbers against every acceptance gate."""

    normals_axis_unit = all(
        sorted(abs(component) for component in normal) == [0.0, 0.0, 1.0]
        for normal in box["normals"]
    ) and len(box["normals"]) == int(box["n_vertices"])
    signed_area = float(sphere["area_um2"]) / SPHERE_AREA_UM2 - 1.0
    signed_volume = float(sphere["volume_um3"]) / SPHERE_VOLUME_UM3 - 1.0
    return {
        "vispy_version_is_0.17.0": version == VISPY_VERSION,
        "box_area_within_1e-9": rel_err(float(box["area_um2"]), BOX_AREA_UM2)
        <= GATE_MAX_REL_BOX_AREA_ERROR,
        "box_bounds_exact": tuple(box["bounds_um"]) == BOX_BOUNDS_UM,
        "box_n_vertices_is_24": int(box["n_vertices"]) == BOX_N_VERTICES,
        "box_n_faces_is_12": int(box["n_faces"]) == BOX_N_FACES,
        "box_n_outline_edges_is_24": int(box["n_outline_edges"]) == BOX_N_OUTLINE_EDGES,
        "box_normals_axis_aligned_unit": normals_axis_unit,
        "sphere_area_signed_error_within_1pct_below_analytic": (
            -GATE_MAX_REL_SPHERE_AREA_ERROR <= signed_area <= 0.0
        ),
        "sphere_volume_signed_error_within_2pct_below_analytic": (
            -GATE_MAX_REL_SPHERE_VOLUME_ERROR <= signed_volume <= 0.0
        ),
        "sphere_bounds_exact": tuple(sphere["bounds_um"]) == SPHERE_BOUNDS_UM,
        "sphere_n_vertices_is_762": int(sphere["n_vertices"]) == SPHERE_N_VERTICES,
        "sphere_n_faces_is_1520": int(sphere["n_faces"]) == SPHERE_N_FACES,
        "sphere_vertex_radii_within_1e-6": float(sphere["max_rel_vertex_radius_error"])
        <= GATE_MAX_REL_VERTEX_RADIUS_ERROR,
        "transform_points_within_1e-9": float(transform["max_abs_error"])
        <= GATE_MAX_TRANSFORM_ABS_ERROR,
    }


def _points_from_record(raw: Any) -> list[Point]:
    points: list[Point] = []
    for point in raw:
        coords = (float(point[0]), float(point[1]), float(point[2]))
        if len(point) != 3 or not all(math.isfinite(c) for c in coords):
            raise ValueError("recorded point must have 3 finite coordinates")
        points.append(coords)
    return points


def _faces_from_record(raw: Any, n_vertices: int) -> list[Face]:
    faces: list[Face] = []
    for face in raw:
        indices = (int(face[0]), int(face[1]), int(face[2]))
        if len(face) != 3 or not all(0 <= i < n_vertices for i in indices):
            raise ValueError("recorded face index out of range")
        faces.append(indices)
    return faces


def _check_recorded(entry: dict[str, Any], recomputed: dict[str, Any], keys: Any) -> None:
    for key in keys:
        # Reject non-finite recorded metrics explicitly: a NaN
        # comparison is silently false.
        if not math.isfinite(float(entry[key])):
            raise ValueError(f"{key} is not finite")
        if rel_err(float(entry[key]), float(recomputed[key])) > 1e-9:
            raise ValueError(f"{key} disagrees with its recorded geometry")


def assess_vispy_run(run: dict[str, Any]) -> VispyRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded vertices, faces,
    normals, and mapped points, never trusted from the record's own
    ``all_gates_pass`` flag, and every recorded number must match its
    recomputation, so a tampered record cannot pass by editing the
    flag or a headline number.
    """

    try:
        version = str(run["vispy_version"])
        box_entry = run["box"]
        box_vertices = _points_from_record(box_entry["vertices"])
        box_faces = _faces_from_record(box_entry["faces"], len(box_vertices))
        box_normals = _points_from_record(box_entry["normals"])
        outline = [(int(edge[0]), int(edge[1])) for edge in box_entry["outline_edges"]]
        if not all(0 <= i < len(box_vertices) for edge in outline for i in edge):
            raise ValueError("box outline edge index out of range")
        box = box_numbers(box_vertices, box_faces, box_normals, outline)
        _check_recorded(box_entry, box, ("area_um2",))
        if tuple(box_entry["bounds_um"]) != tuple(box["bounds_um"]):
            raise ValueError("box.bounds_um disagrees with its vertices")
        if int(box_entry["n_vertices"]) != len(box_vertices):
            raise ValueError("box.n_vertices disagrees with its vertices")
        if int(box_entry["n_faces"]) != len(box_faces):
            raise ValueError("box.n_faces disagrees with its faces")
        if int(box_entry["n_outline_edges"]) != len(outline):
            raise ValueError("box.n_outline_edges disagrees with its outline")

        sphere_entry = run["sphere"]
        sphere_vertices = _points_from_record(sphere_entry["vertices"])
        sphere_faces = _faces_from_record(sphere_entry["faces"], len(sphere_vertices))
        sphere = sphere_numbers(sphere_vertices, sphere_faces)
        _check_recorded(
            sphere_entry,
            sphere,
            ("area_um2", "volume_um3", "max_rel_vertex_radius_error"),
        )
        if tuple(sphere_entry["bounds_um"]) != tuple(sphere["bounds_um"]):
            raise ValueError("sphere.bounds_um disagrees with its vertices")
        if int(sphere_entry["n_vertices"]) != len(sphere_vertices):
            raise ValueError("sphere.n_vertices disagrees with its vertices")
        if int(sphere_entry["n_faces"]) != len(sphere_faces):
            raise ValueError("sphere.n_faces disagrees with its faces")

        transform_entry = run["transform"]
        if [list(p) for p in TRANSFORM_INPUT_POINTS] != [
            [float(c) for c in point] for point in transform_entry["input_points"]
        ]:
            raise ValueError("transform.input_points is not the fixed probe points")
        mapped = _points_from_record(transform_entry["mapped_points"])
        if len(mapped) != len(TRANSFORM_INPUT_POINTS):
            raise ValueError("transform.mapped_points has the wrong length")
        transform = transform_numbers(mapped)
        if not math.isfinite(float(transform_entry["max_abs_error"])):
            raise ValueError("transform.max_abs_error is not finite")
        if abs(float(transform_entry["max_abs_error"]) - transform["max_abs_error"]) > 1e-12:
            raise ValueError("transform.max_abs_error disagrees with its points")

        gates = gate_results(box, sphere, transform, version)
        if run.get("gates") != gates:
            raise ValueError("recorded gates disagree with recomputed gates")
        all_pass = all(gates.values())
        if run.get("all_gates_pass") is not all_pass:
            raise ValueError("recorded all_gates_pass disagrees with the gates")
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        raise ValueError(f"VisPy run record is invalid: {exc}") from exc
    return VispyRunAssessment(
        record_schema=str(run.get("schema", "")),
        vispy_version=version,
        box_area_um2=float(box["area_um2"]),
        box_bounds_um=mesh_bounds_um(box_vertices),
        box_n_vertices=len(box_vertices),
        box_n_faces=len(box_faces),
        box_n_outline_edges=len(outline),
        sphere_area_um2=float(sphere["area_um2"]),
        sphere_volume_um3=float(sphere["volume_um3"]),
        sphere_bounds_um=mesh_bounds_um(sphere_vertices),
        sphere_n_vertices=len(sphere_vertices),
        sphere_n_faces=len(sphere_faces),
        rel_box_area_error=rel_err(float(box["area_um2"]), BOX_AREA_UM2),
        signed_rel_sphere_area_error=float(sphere["area_um2"]) / SPHERE_AREA_UM2 - 1.0,
        signed_rel_sphere_volume_error=float(sphere["volume_um3"]) / SPHERE_VOLUME_UM3 - 1.0,
        max_rel_vertex_radius_error=float(sphere["max_rel_vertex_radius_error"]),
        max_transform_abs_error=float(transform["max_abs_error"]),
        gates=gates,
        all_gates_pass=all_pass,
    )


# --- Discovery (lazy import) --------------------------------------------------


def discover_vispy(explicit: str | None = None) -> str | None:
    """Return the installed ``vispy`` package location, or None.

    Order: explicit path, ``TEXTLAYOUT_VISPY``, then the importable
    ``vispy`` package.  Discovery never installs, downloads, creates
    a canvas, or executes any VisPy workload.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(VISPY_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "__init__.py":
            return str(candidate.parent)
        if candidate.is_dir():
            if (candidate / "vispy" / "__init__.py").is_file():
                return str(candidate / "vispy")
            if (candidate / "__init__.py").is_file():
                return str(candidate)
    try:
        spec = importlib.util.find_spec("vispy")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def _import_selected(module_name: str, explicit: str | None = None) -> Any | None:
    """Import ``module_name`` from the installation discovery selected."""

    location = discover_vispy(explicit)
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


def _import_vispy(explicit: str | None = None) -> Any | None:
    return _import_selected("vispy", explicit)


def vispy_version(explicit: str | None = None) -> str | None:
    """Installed VisPy version from the discovered installation.

    The module must be discoverable first: distribution metadata
    alone must not report a version for a module that discovery has
    neutralised.  ``vispy.__version__`` is cross-checked against the
    distribution metadata when both are available.
    """

    module = _import_vispy(explicit)
    if module is None:
        return None
    version = getattr(module, "__version__", None)
    if isinstance(version, str):
        return version
    try:
        return importlib.metadata.version("vispy")
    except importlib.metadata.PackageNotFoundError:
        return None


def vispy_available(explicit: str | None = None) -> bool:
    """True only when the pinned VisPy 0.17.0 is present."""

    if discover_vispy(explicit) is None:
        return False
    return vispy_version(explicit) == VISPY_VERSION


# --- Tool-output extraction ----------------------------------------------------


def _structured_field(array: Any, field: str) -> Any | None:
    """Return ``array[field]`` for a structured array, else None."""

    dtype = getattr(array, "dtype", None)
    names = getattr(dtype, "names", None)
    if names and field in names:
        return array[field]
    return None


def _points(array: Any) -> list[Point]:
    return [(float(p[0]), float(p[1]), float(p[2])) for p in array]


def _faces(array: Any) -> list[Face]:
    return [(int(f[0]), int(f[1]), int(f[2])) for f in array]


def _validated_quantity_evidence(result: SimulationResult) -> QuantityEvidence | None:
    """Validate an executed result from its own data; never trust the flag."""

    if result.solver != "vispy" or result.status != "executed":
        return None
    quantities = result.extracted_quantities
    if quantities.get("all_gates_pass") is not True:
        return None
    artifacts = result.artifacts
    run_path = artifacts.get("run")
    if not isinstance(run_path, str) or not run_path:
        return None
    try:
        run_bytes = Path(run_path).read_bytes()
        # The retained run record must hash to the claimed digest:
        # replacing it after execution must fail verification.
        if hashlib.sha256(run_bytes).hexdigest() != quantities.get("run_sha256"):
            return None
        if len(run_bytes) != quantities.get("run_bytes"):
            return None
        run_record = json.loads(run_bytes)
        if not isinstance(run_record, dict):
            return None
        assessment = assess_vispy_run(run_record)
        if not assessment.all_gates_pass:
            return None
        extracted = assessment.sphere_area_um2
        if quantities.get("sphere_area_um2") != extracted:
            return None
        if quantities.get("box_area_um2") != assessment.box_area_um2:
            return None
        return QuantityEvidence(
            quantity=(
                "vispy-probe latitude-sphere faceted area vs analytic "
                "4*pi*10^2 um^2 (headless geometry, no rendering)"
            ),
            target_value=SPHERE_AREA_UM2,
            target_unit="um^2",
            extracted_value=extracted,
            extracted_unit="um^2",
            error_percent=abs(assessment.signed_rel_sphere_area_error) * 100.0,
            tolerance_percent=GATE_MAX_REL_SPHERE_AREA_ERROR * 100.0,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"vispy {VISPY_VERSION}",
            parser="textlayout.solvers.vispy_adapter.VispyAdapter.parse",
            output_files=[run_path],
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class VispyAdapter:
    """Fixed-probe VisPy adapter satisfying ``SolverAdapter``."""

    name: str = "vispy"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_vispy(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return vispy_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed headless smoke-case input; nothing runs here."""

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="vispy",
                readiness_level=0,
                reason=f"VisPy probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="vispy",
                readiness_level=0,
                reason=f"VisPy probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        payload = out / "vispy_smoke_input.json"
        payload.write_text(default_input().model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="vispy",
            readiness_level=2,
            reason="VisPy headless geometry probe input prepared; no build run.",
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
        """Build the probe geometry with VisPy, headless, and compare.

        ``executable`` is accepted for protocol conformance only: this
        adapter executes in-process.  The installation executed is
        the one :func:`discover_vispy` selects (explicit path,
        ``TEXTLAYOUT_VISPY``, or the ambient package).  No canvas or
        OpenGL context is created.
        """

        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="vispy",
                readiness_level=prepared.readiness_level,
                reason="Prepared VisPy run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = VispyInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="vispy",
                readiness_level=prepared.readiness_level,
                reason=f"VisPy probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if inputs != default_input():
            return SimulationResult(
                status="failed",
                solver="vispy",
                readiness_level=prepared.readiness_level,
                reason="VisPy probe input is not the fixed smoke case.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="vispy",
                readiness_level=prepared.readiness_level,
                reason="VisPy 0.17.0 is not installed; returning SKIPPED_SOLVER_ABSENT.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        vispy_module = _import_vispy(executable)
        if vispy_module is None:
            return SimulationResult(
                status="skipped",
                solver="vispy",
                readiness_level=prepared.readiness_level,
                reason=(
                    "vispy is not importable (discovery selected no "
                    "installation); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            geometry_module = _import_selected("vispy.geometry", executable)
            transforms_module = _import_selected("vispy.visuals.transforms", executable)
            if geometry_module is None or transforms_module is None:
                raise ImportError("vispy.geometry / vispy.visuals.transforms not importable")
            box_vertices_raw, box_faces_raw, box_outline_raw = geometry_module.create_box(
                width=BOX_WIDTH_UM, height=BOX_HEIGHT_UM, depth=BOX_DEPTH_UM
            )
            positions = _structured_field(box_vertices_raw, "position")
            normals_raw = _structured_field(box_vertices_raw, "normal")
            if positions is None or normals_raw is None:
                raise ValueError("create_box vertices lack position/normal fields")
            box = box_numbers(
                _points(positions),
                _faces(box_faces_raw),
                _points(normals_raw),
                [(int(e[0]), int(e[1])) for e in box_outline_raw],
            )
            sphere_mesh = geometry_module.create_sphere(
                rows=SPHERE_ROWS,
                cols=SPHERE_COLS,
                radius=SPHERE_RADIUS_UM,
                method="latitude",
            )
            sphere = sphere_numbers(
                _points(sphere_mesh.get_vertices()),
                _faces(sphere_mesh.get_faces()),
            )
            transform_obj = transforms_module.MatrixTransform()
            transform_obj.scale(TRANSFORM_SCALE)
            transform_obj.translate(TRANSFORM_TRANSLATE)
            mapped_raw = transform_obj.map(
                [[p[0], p[1], p[2], 1.0] for p in TRANSFORM_INPUT_POINTS]
            )
            transform = transform_numbers(_points(mapped_raw))
        except Exception as exc:  # noqa: BLE001 - tool failure is a failed result
            return SimulationResult(
                status="failed",
                solver="vispy",
                readiness_level=prepared.readiness_level,
                reason=f"VisPy probe execution failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        gates = gate_results(box, sphere, transform, VISPY_VERSION)
        all_pass = all(gates.values())
        record: dict[str, Any] = {
            "schema": "textlayout.vispy-geometry-run.v1",
            "vispy_version": VISPY_VERSION,
            "command": inputs.command,
            "headless": True,
            "box": box,
            "sphere": sphere,
            "transform": transform,
            "gates": gates,
            "all_gates_pass": all_pass,
            "runtime_seconds": time.perf_counter() - started,
        }
        run_path = out / "vispy_run.json"
        run_bytes = (json.dumps(record, indent=2, sort_keys=True) + "\n").encode("utf-8")
        run_path.write_bytes(run_bytes)
        artifacts.update({"run": str(run_path)})
        quantities: dict[str, Any] = {
            "all_gates_pass": all_pass,
            "gate_count": len(gates),
            "run_bytes": len(run_bytes),
            "run_sha256": hashlib.sha256(run_bytes).hexdigest(),
            "box_area_um2": box["area_um2"],
            "box_bounds_um": box["bounds_um"],
            "box_n_vertices": box["n_vertices"],
            "box_n_faces": box["n_faces"],
            "box_n_outline_edges": box["n_outline_edges"],
            "rel_box_area_error": rel_err(float(box["area_um2"]), BOX_AREA_UM2),
            "sphere_area_um2": sphere["area_um2"],
            "sphere_volume_um3": sphere["volume_um3"],
            "sphere_bounds_um": sphere["bounds_um"],
            "sphere_n_vertices": sphere["n_vertices"],
            "sphere_n_faces": sphere["n_faces"],
            "signed_rel_sphere_area_error": float(sphere["area_um2"]) / SPHERE_AREA_UM2 - 1.0,
            "signed_rel_sphere_volume_error": float(sphere["volume_um3"]) / SPHERE_VOLUME_UM3 - 1.0,
            "max_rel_vertex_radius_error": sphere["max_rel_vertex_radius_error"],
            "max_transform_abs_error": transform["max_abs_error"],
        }
        return SimulationResult(
            status="executed",
            solver="vispy",
            readiness_level=4 if all_pass else 3,
            reason=(
                "VisPy headless geometry probe executed; all gates pass."
                if all_pass
                else "VisPy headless geometry probe executed; some gates fail."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                float(sphere["area_um2"]),
                SPHERE_AREA_UM2,
                GATE_MAX_REL_SPHERE_AREA_ERROR * 100.0,
                "vispy latitude-sphere faceted area vs analytic 4*pi*10^2 um^2",
            ),
            warnings=(
                "Fixed headless geometry/transform probe only; no canvas, "
                "OpenGL rendering, other visuals, or other sphere methods "
                "are in scope -- see docs/integrations/vispy.md.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"vispy {VISPY_VERSION}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> VispyRunAssessment:
        """Read a ``vispy_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "vispy_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"VisPy run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("VisPy run record is not a JSON object")
        return assess_vispy_run(record)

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
            "schema": "textlayout.vispy-adapter-evidence.v1",
            "solver": "vispy",
            "required_vispy_version": VISPY_VERSION,
            "vispy_version": VISPY_VERSION,
            "wheel_sha256": VISPY_WHEEL_SHA256,
            "source_pin": VISPY_PIN,
            "quantity": (
                "latitude-sphere faceted area vs the analytic 4*pi*10^2 um^2, "
                "with the exact box area/bounds/normals and the "
                "scale-then-translate transform points recomputed from the "
                "recorded vertices and faces; headless, no rendering"
            ),
            "gates": {
                "max_rel_box_area_error": GATE_MAX_REL_BOX_AREA_ERROR,
                "max_rel_sphere_area_error": GATE_MAX_REL_SPHERE_AREA_ERROR,
                "max_rel_sphere_volume_error": GATE_MAX_REL_SPHERE_VOLUME_ERROR,
                "max_rel_vertex_radius_error": GATE_MAX_REL_VERTEX_RADIUS_ERROR,
                "max_transform_abs_error": GATE_MAX_TRANSFORM_ABS_ERROR,
            },
            "quantity_evidence": quantity_evidence,
            "status": status,
        }
