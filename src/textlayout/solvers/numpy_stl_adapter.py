"""Typed numpy-stl adapter: STL triangle-mesh I/O probe (binary + ASCII).

numpy-stl (``github.com/WoLpH/numpy-stl``) is the BSD-3-Clause Python
library for reading and writing STL triangle meshes on top of NumPy.
In Text-to-Layout it is the STL counterpart of the mesh-I/O probe
(#092 Meshio) and the mesh-measure probe (#091 PyVista): a layout
block is a 3D solid, and this adapter drives numpy-stl itself --
``stl.mesh.Mesh`` builds the mesh, ``Mesh.save`` writes it as binary
STL and as ASCII STL, and ``Mesh.from_file`` reads both files back.

The bounded scope is the one deterministic mesh surface that can be
executed on this machine and checked against predeclared truth with
independent re-reads: one triangulated 60 x 50 x 10 um box
(12 triangles), written as binary ``NumpyStlProbe.stl`` and ASCII
``NumpyStlProbe-ascii.stl``, re-read by numpy-stl itself (its
``get_mass_properties`` volume and its per-facet ``areas``) and by two
stdlib-only parsers (a binary STL parser and an ASCII STL parser --
both structure-driven, never blind number scanning), with volume,
surface area, and bounds recomputed by the divergence theorem and
triangle cross products. Every number is compared against the
analytic first-principles value (box 30000.0 um^3 / 8200.0 um^2)
with the gates stated below.

Two numpy-stl behaviours are recorded, not hidden. First, the
``stl`` package exposes no ``__version__`` attribute, so the version
gate reads the ``numpy-stl`` distribution metadata of the selected
installation. Second, STL stores vertices as float32, so the binary
re-read is exact only because every box coordinate is a small
integer; the ASCII writer prints Python floats, which round-trips
these coordinates exactly as well. No other geometry, no attribute
bytes / colour extensions, no ``Mesh.from_file`` on third-party
files, and no full-toolkit claim is covered.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import math
import os
import struct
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

NUMPY_STL_SOURCE = "https://github.com/WoLpH/numpy-stl"
#: Pinned numpy-stl: 4.1.4, the latest release at review time
#: (GitHub release v4.1.4, published 2026-11-13; the tag points
#: directly at this commit). numpy-stl is not a project extra, so
#: the adapter's exact-version gate means the live test runs
#: wherever the pinned isolated install is present and skips in CI.
NUMPY_STL_VERSION = "4.1.4"
#: GitHub tag ``v4.1.4`` peeled to its commit.
NUMPY_STL_PIN = "3f64e7729d6f9e8ed75f2d789278ab975d80a4bf"
#: PyPI wheel ``numpy_stl-4.1.4-py3-none-any.whl`` (37,660 bytes),
#: the pinned install artifact (universal wheel).
NUMPY_STL_WHEEL = "numpy_stl-4.1.4-py3-none-any.whl"
NUMPY_STL_WHEEL_SHA256 = "b54aa2792ed70a52440c0be0167a4cf6bca67e4d2b5f69de73f796bfaaece640"
#: PyPI sdist ``numpy_stl-4.1.4.tar.gz`` (35,933 bytes), recorded
#: for completeness.
NUMPY_STL_SDIST_SHA256 = "d3985564c49a40e1ab7f07f8f85ee8ef8bef906f762f20cef377f1cdf6895d36"
NUMPY_STL_LICENSE = "BSD-3-Clause"
#: NumPy resolved by pip for ``numpy-stl==4.1.4``: 2.5.5, the latest
#: release at install time. Recorded, not gated.
NUMPY_VERSION = "2.5.5"
NUMPY_STL_ENV_VAR = "TEXTLAYOUT_NUMPY_STL"
NUMPY_STL_CACHE_DIRNAME = "textlayout-numpy-stl"

#: Fixed smoke case: the box is the 60 x 50 x 10 um rectangular prism
#: (0, 0, 0)-(60, 50, 10), triangulated (12 triangles, 8 corners).
COMPONENT_NAME = "NumpyStlProbe"
BINARY_FILE = "NumpyStlProbe.stl"
ASCII_FILE = "NumpyStlProbe-ascii.stl"
BOX_POINTS: tuple[tuple[float, float, float], ...] = (
    (0.0, 0.0, 0.0),
    (60.0, 0.0, 0.0),
    (0.0, 50.0, 0.0),
    (60.0, 50.0, 0.0),
    (0.0, 0.0, 10.0),
    (60.0, 0.0, 10.0),
    (0.0, 50.0, 10.0),
    (60.0, 50.0, 10.0),
)
#: Outward-oriented triangles (signed volume is +30000.0 um^3).
BOX_TRIANGLES: tuple[tuple[int, int, int], ...] = (
    (0, 2, 1),
    (1, 2, 3),
    (4, 5, 6),
    (5, 7, 6),
    (0, 1, 4),
    (1, 5, 4),
    (2, 6, 3),
    (3, 6, 7),
    (0, 4, 2),
    (2, 4, 6),
    (1, 3, 5),
    (3, 7, 5),
)
BOX_BOUNDS_UM = (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
BOX_VOLUME_UM3 = 60.0 * 50.0 * 10.0
BOX_AREA_UM2 = 2.0 * (60.0 * 50.0 + 60.0 * 10.0 + 50.0 * 10.0)
BOX_N_TRIANGLES = 12
#: Binary STL: 80-byte header + uint32 count + 50 bytes per facet.
BINARY_STL_BYTES = 80 + 4 + 50 * BOX_N_TRIANGLES

#: Acceptance gates. Every box coordinate is a small integer, exact
#: in float32 (binary STL) and in the ASCII writer's float printing,
#: so the observed errors are 0.0; the 1e-9 gates sit far above
#: float-printing noise while still rejecting a wrong geometry,
#: case, or install.
GATE_MAX_REL_BOX_ERROR = 1e-9
GATE_MAX_REL_REREAD_ERROR = 1e-9

Triangle = tuple[
    tuple[float, float, float],
    tuple[float, float, float],
    tuple[float, float, float],
]


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def box_triangles_xyz() -> tuple[Triangle, ...]:
    """The probe box as 12 coordinate triangles, in file order."""

    return tuple((BOX_POINTS[a], BOX_POINTS[b], BOX_POINTS[c]) for a, b, c in BOX_TRIANGLES)


class NumpyStlInput(BaseModel):
    """Explicit inputs for the fixed STL smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    numpy_stl_version: str = Field(default=NUMPY_STL_VERSION, pattern=r"^4\.1\.4$")
    wheel_sha256: str = Field(default=NUMPY_STL_WHEEL_SHA256, min_length=64, max_length=64)
    git_pin: str = Field(default=NUMPY_STL_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    binary_file: str = Field(default=BINARY_FILE)
    ascii_file: str = Field(default=ASCII_FILE)
    box_points: tuple[tuple[float, float, float], ...] = Field(default=BOX_POINTS)
    box_triangles: tuple[tuple[int, int, int], ...] = Field(default=BOX_TRIANGLES)
    box_bounds_um: tuple[float, float, float, float, float, float] = Field(default=BOX_BOUNDS_UM)
    box_volume_um3: float = Field(default=BOX_VOLUME_UM3, gt=0)
    box_area_um2: float = Field(default=BOX_AREA_UM2, gt=0)
    box_n_triangles: int = Field(default=BOX_N_TRIANGLES, gt=0)
    command: str = Field(
        default=(
            "NumpyStlProbe: triangulated Box (0,0,0)-(60,50,10); "
            "volume/area/bounds/n_triangles; binary 'NumpyStlProbe.stl' + "
            "ASCII 'NumpyStlProbe-ascii.stl' write; numpy-stl re-read + "
            "stdlib binary-STL re-read + stdlib ASCII-STL re-read"
        )
    )


class NumpyStlRunAssessment(BaseModel):
    """Strict reading of a ``numpy_stl_run.json`` produced by this adapter."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.numpy-stl-mesh-run\.v1$",
    )
    numpy_stl_version: str
    binary_volume_um3: float = Field(gt=0)
    binary_area_um2: float = Field(gt=0)
    binary_bounds_um: tuple[float, float, float, float, float, float]
    binary_n_triangles: int = Field(gt=0)
    ascii_volume_um3: float = Field(gt=0)
    ascii_area_um2: float = Field(gt=0)
    ascii_bounds_um: tuple[float, float, float, float, float, float]
    ascii_n_triangles: int = Field(gt=0)
    reread_binary_volume_um3: float = Field(gt=0)
    reread_binary_area_um2: float = Field(gt=0)
    reread_binary_bounds_um: tuple[float, float, float, float, float, float]
    reread_binary_n_triangles: int = Field(gt=0)
    reread_ascii_volume_um3: float = Field(gt=0)
    reread_ascii_area_um2: float = Field(gt=0)
    reread_ascii_bounds_um: tuple[float, float, float, float, float, float]
    reread_ascii_n_triangles: int = Field(gt=0)
    rel_binary_volume_error: float = Field(ge=0)
    rel_binary_area_error: float = Field(ge=0)
    rel_ascii_volume_error: float = Field(ge=0)
    rel_ascii_area_error: float = Field(ge=0)
    rel_reread_binary_volume_error: float = Field(ge=0)
    rel_reread_binary_area_error: float = Field(ge=0)
    rel_reread_ascii_volume_error: float = Field(ge=0)
    rel_reread_ascii_area_error: float = Field(ge=0)
    gates: dict[str, bool]
    all_gates_pass: bool


def default_input() -> NumpyStlInput:
    return NumpyStlInput()


# --- Independent stdlib geometry (divergence theorem + cross products) ----


def _cross(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _sub(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def triangles_volume_um3(triangles: list[Triangle]) -> float:
    """Signed volume by the divergence theorem: sum dot(a, cross(b, c)) / 6."""

    total = 0.0
    for a, b, c in triangles:
        cx, cy, cz = _cross(b, c)
        total += a[0] * cx + a[1] * cy + a[2] * cz
    return total / 6.0


def triangles_area_um2(triangles: list[Triangle]) -> float:
    total = 0.0
    for a, b, c in triangles:
        cx, cy, cz = _cross(_sub(b, a), _sub(c, a))
        total += 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz)
    return total


def triangles_bounds_um(
    triangles: list[Triangle],
) -> tuple[float, float, float, float, float, float]:
    xs = [p[0] for tri in triangles for p in tri]
    ys = [p[1] for tri in triangles for p in tri]
    zs = [p[2] for tri in triangles for p in tri]
    return (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))


def triangles_numbers(triangles: list[Triangle]) -> dict[str, Any]:
    return {
        "volume_um3": triangles_volume_um3(triangles),
        "area_um2": triangles_area_um2(triangles),
        "bounds_um": list(triangles_bounds_um(triangles)),
        "n_triangles": len(triangles),
        "triangles": [[list(p) for p in tri] for tri in triangles],
    }


# --- Independent stdlib STL parsers ----------------------------------------


def parse_binary_stl(data: bytes) -> list[Triangle]:
    """Parse binary STL strictly: header, count, 50-byte facet records."""

    if len(data) < 84:
        raise ValueError(f"binary STL too short: {len(data)} bytes")
    if data[:5].lower() == b"solid" and b"facet" in data[:512].lower():
        raise ValueError("ASCII STL passed to the binary parser")
    (count,) = struct.unpack_from("<I", data, 80)
    expected = 84 + 50 * count
    if len(data) != expected:
        raise ValueError(f"binary STL size {len(data)} != 84 + 50*{count} = {expected}")
    triangles: list[Triangle] = []
    offset = 84
    for _ in range(count):
        fields = struct.unpack_from("<12fH", data, offset)
        offset += 50
        # fields[0:3] is the facet normal; vertices follow.
        tri: Triangle = (
            (fields[3], fields[4], fields[5]),
            (fields[6], fields[7], fields[8]),
            (fields[9], fields[10], fields[11]),
        )
        triangles.append(tri)
    return triangles


def parse_ascii_stl(text: str) -> list[Triangle]:
    """Parse ASCII STL strictly, line by line (solid/facet/loop/vertex)."""

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or not lines[0].startswith("solid"):
        raise ValueError("ASCII STL must start with 'solid'")
    if not lines[-1].startswith("endsolid"):
        raise ValueError("ASCII STL must end with 'endsolid'")
    triangles: list[Triangle] = []
    index = 1
    while index < len(lines) - 1:
        if not lines[index].startswith("facet normal"):
            raise ValueError(f"expected 'facet normal', got {lines[index]!r}")
        index += 1
        if index >= len(lines) or lines[index] != "outer loop":
            raise ValueError("expected 'outer loop'")
        index += 1
        vertices: list[tuple[float, float, float]] = []
        for _ in range(3):
            if index >= len(lines):
                raise ValueError("truncated ASCII STL facet")
            parts = lines[index].split()
            if len(parts) != 4 or parts[0] != "vertex":
                raise ValueError(f"expected 'vertex x y z', got {lines[index]!r}")
            vertices.append((float(parts[1]), float(parts[2]), float(parts[3])))
            index += 1
        if index >= len(lines) or lines[index] != "endloop":
            raise ValueError("expected 'endloop'")
        index += 1
        if index >= len(lines) or lines[index] != "endfacet":
            raise ValueError("expected 'endfacet'")
        index += 1
        triangles.append((vertices[0], vertices[1], vertices[2]))
    if not triangles:
        raise ValueError("ASCII STL contains no facets")
    return triangles


# --- Gates and run assessment ----------------------------------------------


def gate_results(numbers: dict[str, dict[str, Any]], version: str) -> dict[str, bool]:
    """Judge one run's four number sets against every acceptance gate."""

    gates: dict[str, bool] = {"numpy_stl_version_is_4.1.4": version == NUMPY_STL_VERSION}
    for label in ("binary", "ascii", "reread_binary", "reread_ascii"):
        entry = numbers[label]
        gate = GATE_MAX_REL_BOX_ERROR if label in ("binary", "ascii") else GATE_MAX_REL_REREAD_ERROR
        gates[f"{label}_volume_within_1e-9"] = (
            rel_err(float(entry["volume_um3"]), BOX_VOLUME_UM3) <= gate
        )
        gates[f"{label}_area_within_1e-9"] = rel_err(float(entry["area_um2"]), BOX_AREA_UM2) <= gate
        gates[f"{label}_bounds_exact"] = tuple(entry["bounds_um"]) == BOX_BOUNDS_UM
        gates[f"{label}_n_triangles_is_12"] = int(entry["n_triangles"]) == BOX_N_TRIANGLES
    for label in ("binary", "ascii"):
        gates[f"reread_{label}_matches_numpy_stl_volume_within_1e-9"] = (
            rel_err(
                float(numbers[f"reread_{label}"]["volume_um3"]),
                float(numbers[label]["volume_um3"]),
            )
            <= GATE_MAX_REL_REREAD_ERROR
        )
        gates[f"reread_{label}_matches_numpy_stl_area_within_1e-9"] = (
            rel_err(
                float(numbers[f"reread_{label}"]["area_um2"]),
                float(numbers[label]["area_um2"]),
            )
            <= GATE_MAX_REL_REREAD_ERROR
        )
    return gates


def _triangles_from_record(raw: Any) -> list[Triangle]:
    triangles: list[Triangle] = []
    for tri in raw:
        vertices = [(float(p[0]), float(p[1]), float(p[2])) for p in tri]
        if len(vertices) != 3:
            raise ValueError("recorded triangle must have 3 vertices")
        triangles.append((vertices[0], vertices[1], vertices[2]))
    return triangles


def assess_numpy_stl_run(run: dict[str, Any]) -> NumpyStlRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded triangles, never
    trusted from the record's own ``all_gates_pass`` flag, and every
    recorded number must match its recomputation, so a tampered
    record cannot pass by editing the flag or a headline number.
    """

    try:
        version = str(run["numpy_stl_version"])
        numbers: dict[str, dict[str, Any]] = {}
        for label in ("binary", "ascii", "reread_binary", "reread_ascii"):
            entry = run[label]
            triangles = _triangles_from_record(entry["triangles"])
            if not all(
                math.isfinite(coord) for tri in triangles for point in tri for coord in point
            ):
                raise ValueError(f"{label}.triangles contains a non-finite coordinate")
            recomputed = triangles_numbers(triangles)
            for key in ("volume_um3", "area_um2"):
                # Reject non-finite recorded metrics explicitly: a NaN
                # comparison is silently false (Codex P2).
                if not math.isfinite(float(entry[key])):
                    raise ValueError(f"{label}.{key} is not finite")
                if rel_err(float(entry[key]), float(recomputed[key])) > 1e-9:
                    raise ValueError(f"{label}.{key} disagrees with its triangles")
            if tuple(entry["bounds_um"]) != tuple(recomputed["bounds_um"]):
                raise ValueError(f"{label}.bounds_um disagrees with its triangles")
            if int(entry["n_triangles"]) != len(triangles):
                raise ValueError(f"{label}.n_triangles disagrees with its triangles")
            numbers[label] = recomputed
        gates = gate_results(numbers, version)
        if run.get("gates") != gates:
            raise ValueError("recorded gates disagree with recomputed gates")
        all_pass = all(gates.values())
        if run.get("all_gates_pass") is not all_pass:
            raise ValueError("recorded all_gates_pass disagrees with the gates")
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        raise ValueError(f"numpy-stl run record is invalid: {exc}") from exc
    return NumpyStlRunAssessment(
        record_schema=str(run.get("schema", "")),
        numpy_stl_version=version,
        binary_volume_um3=float(numbers["binary"]["volume_um3"]),
        binary_area_um2=float(numbers["binary"]["area_um2"]),
        binary_bounds_um=triangles_bounds_um(_triangles_from_record(run["binary"]["triangles"])),
        binary_n_triangles=int(numbers["binary"]["n_triangles"]),
        ascii_volume_um3=float(numbers["ascii"]["volume_um3"]),
        ascii_area_um2=float(numbers["ascii"]["area_um2"]),
        ascii_bounds_um=triangles_bounds_um(_triangles_from_record(run["ascii"]["triangles"])),
        ascii_n_triangles=int(numbers["ascii"]["n_triangles"]),
        reread_binary_volume_um3=float(numbers["reread_binary"]["volume_um3"]),
        reread_binary_area_um2=float(numbers["reread_binary"]["area_um2"]),
        reread_binary_bounds_um=triangles_bounds_um(
            _triangles_from_record(run["reread_binary"]["triangles"])
        ),
        reread_binary_n_triangles=int(numbers["reread_binary"]["n_triangles"]),
        reread_ascii_volume_um3=float(numbers["reread_ascii"]["volume_um3"]),
        reread_ascii_area_um2=float(numbers["reread_ascii"]["area_um2"]),
        reread_ascii_bounds_um=triangles_bounds_um(
            _triangles_from_record(run["reread_ascii"]["triangles"])
        ),
        reread_ascii_n_triangles=int(numbers["reread_ascii"]["n_triangles"]),
        rel_binary_volume_error=rel_err(float(numbers["binary"]["volume_um3"]), BOX_VOLUME_UM3),
        rel_binary_area_error=rel_err(float(numbers["binary"]["area_um2"]), BOX_AREA_UM2),
        rel_ascii_volume_error=rel_err(float(numbers["ascii"]["volume_um3"]), BOX_VOLUME_UM3),
        rel_ascii_area_error=rel_err(float(numbers["ascii"]["area_um2"]), BOX_AREA_UM2),
        rel_reread_binary_volume_error=rel_err(
            float(numbers["reread_binary"]["volume_um3"]), BOX_VOLUME_UM3
        ),
        rel_reread_binary_area_error=rel_err(
            float(numbers["reread_binary"]["area_um2"]), BOX_AREA_UM2
        ),
        rel_reread_ascii_volume_error=rel_err(
            float(numbers["reread_ascii"]["volume_um3"]), BOX_VOLUME_UM3
        ),
        rel_reread_ascii_area_error=rel_err(
            float(numbers["reread_ascii"]["area_um2"]), BOX_AREA_UM2
        ),
        gates=gates,
        all_gates_pass=all_pass,
    )


# --- Discovery (lazy import) ------------------------------------------------


def discover_numpy_stl(explicit: str | None = None) -> str | None:
    """Return the installed ``stl`` package location, or None.

    Order: explicit path, ``TEXTLAYOUT_NUMPY_STL``, then the
    importable ``stl`` package. Discovery never installs, downloads,
    or executes any numpy-stl workload.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(NUMPY_STL_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "__init__.py":
            return str(candidate.parent)
        if candidate.is_dir():
            if (candidate / "stl" / "__init__.py").is_file():
                return str(candidate / "stl")
            if (candidate / "__init__.py").is_file():
                return str(candidate)
    try:
        spec = importlib.util.find_spec("stl")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def _import_selected(module_name: str, explicit: str | None = None) -> Any | None:
    """Import ``module_name`` from the installation discovery selected."""

    location = discover_numpy_stl(explicit)
    parent_str = str(Path(location).parent) if location is not None else None
    if parent_str is not None:
        # Promote the selected installation to the front even when it
        # is already on sys.path behind a competing installation
        # (Codex P2): otherwise evicting the cached module and
        # re-importing would load the competing copy again.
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


def _import_stl(explicit: str | None = None) -> Any | None:
    return _import_selected("stl", explicit)


def numpy_stl_version(explicit: str | None = None) -> str | None:
    """Installed numpy-stl version from the discovered installation.

    The ``stl`` package has no ``__version__``; the distribution
    metadata is authoritative. The module must be discoverable
    first: metadata alone must not report a version for a module
    that discovery has neutralised.
    """

    module = _import_stl(explicit)
    if module is None:
        return None
    version = getattr(module, "__version__", None)
    if isinstance(version, str):
        return version
    try:
        return importlib.metadata.version("numpy-stl")
    except importlib.metadata.PackageNotFoundError:
        return None


def numpy_stl_available(explicit: str | None = None) -> bool:
    """True only when the pinned numpy-stl 4.1.4 is present."""

    if discover_numpy_stl(explicit) is None:
        return False
    return numpy_stl_version(explicit) == NUMPY_STL_VERSION


def _mesh_triangles(mesh_obj: Any) -> list[Triangle]:
    """Coordinate triangles from a numpy-stl Mesh (``vectors`` array)."""

    triangles: list[Triangle] = []
    for tri in mesh_obj.vectors:
        vertices = [(float(p[0]), float(p[1]), float(p[2])) for p in tri]
        if len(vertices) != 3:
            raise ValueError("numpy-stl facet must have 3 vertices")
        triangles.append((vertices[0], vertices[1], vertices[2]))
    return triangles


def _tool_numbers(mesh_obj: Any) -> dict[str, Any]:
    """numpy-stl's own volume/area plus stdlib bounds/counts/triangles.

    Volume comes from ``get_mass_properties`` and area from summing
    the per-facet ``areas`` -- both computed by numpy-stl itself --
    while bounds, counts, and the recorded triangles are read from
    its ``vectors`` array.
    """

    triangles = _mesh_triangles(mesh_obj)
    volume = float(mesh_obj.get_mass_properties()[0])
    # numpy-stl's ``areas`` is an (n, 1) array; flatten one level.
    area = 0.0
    for row in mesh_obj.areas:
        if isinstance(row, (int, float)):
            area += float(row)
        else:
            area += sum(float(a) for a in row)
    return {
        "volume_um3": volume,
        "area_um2": area,
        "bounds_um": list(triangles_bounds_um(triangles)),
        "n_triangles": len(triangles),
        "triangles": [[list(p) for p in tri] for tri in triangles],
    }


def _validated_quantity_evidence(result: SimulationResult) -> QuantityEvidence | None:
    """Validate an executed result from its own data; never trust the flag."""

    if result.solver != "numpy-stl" or result.status != "executed":
        return None
    quantities = result.extracted_quantities
    if quantities.get("all_gates_pass") is not True:
        return None
    artifacts = result.artifacts
    output_files: list[str] = []
    for key in ("run", "binary", "ascii"):
        path = artifacts.get(key)
        if not isinstance(path, str) or not path:
            return None
        output_files.append(path)
    try:
        run_record = json.loads(Path(output_files[0]).read_bytes())
        if not isinstance(run_record, dict):
            return None
        assessment = assess_numpy_stl_run(run_record)
        if not assessment.all_gates_pass:
            return None
        # The retained STL files must re-parse (stdlib) to the claimed
        # numbers and hash to the claimed digests: replacing a file
        # with unrelated content must fail verification.
        binary_bytes = Path(output_files[1]).read_bytes()
        ascii_bytes = Path(output_files[2]).read_bytes()
        if hashlib.sha256(binary_bytes).hexdigest() != quantities.get("binary_sha256"):
            return None
        if hashlib.sha256(ascii_bytes).hexdigest() != quantities.get("ascii_sha256"):
            return None
        if len(binary_bytes) != quantities.get("binary_bytes"):
            return None
        if len(ascii_bytes) != quantities.get("ascii_bytes"):
            return None
        for triangles, volume, area in (
            (
                parse_binary_stl(binary_bytes),
                assessment.reread_binary_volume_um3,
                assessment.reread_binary_area_um2,
            ),
            (
                parse_ascii_stl(ascii_bytes.decode("utf-8")),
                assessment.reread_ascii_volume_um3,
                assessment.reread_ascii_area_um2,
            ),
        ):
            if len(triangles) != BOX_N_TRIANGLES:
                return None
            # Reject non-finite artifact coordinates explicitly: NaN
            # volume/area comparisons are silently false (Codex P2).
            if not all(
                math.isfinite(coord) for tri in triangles for point in tri for coord in point
            ):
                return None
            if triangles_bounds_um(triangles) != BOX_BOUNDS_UM:
                return None
            if rel_err(triangles_volume_um3(triangles), volume) > GATE_MAX_REL_REREAD_ERROR:
                return None
            if rel_err(triangles_area_um2(triangles), area) > GATE_MAX_REL_REREAD_ERROR:
                return None
        extracted = assessment.binary_volume_um3
        if quantities.get("binary_volume_um3") != extracted:
            return None
        return QuantityEvidence(
            quantity="stl-probe triangulated-box volume vs predeclared 30000.0 um^3",
            target_value=BOX_VOLUME_UM3,
            target_unit="um^3",
            extracted_value=extracted,
            extracted_unit="um^3",
            error_percent=rel_err(extracted, BOX_VOLUME_UM3) * 100.0,
            tolerance_percent=GATE_MAX_REL_BOX_ERROR * 100.0,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"numpy-stl {NUMPY_STL_VERSION}",
            parser="textlayout.solvers.numpy_stl_adapter.NumpyStlAdapter.parse",
            output_files=output_files,
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class NumpyStlAdapter:
    """Fixed-probe numpy-stl adapter satisfying ``SolverAdapter``."""

    name: str = "numpy-stl"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_numpy_stl(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return numpy_stl_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed STL smoke-case input; no build is run here."""

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="numpy-stl",
                readiness_level=0,
                reason=f"numpy-stl probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="numpy-stl",
                readiness_level=0,
                reason=f"numpy-stl probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        payload = out / "numpy_stl_smoke_input.json"
        payload.write_text(default_input().model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="numpy-stl",
            readiness_level=2,
            reason="numpy-stl STL probe input prepared; no build run.",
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
        """Build the probe mesh with numpy-stl, write, re-read, compare.

        ``executable`` is accepted for protocol conformance only: this
        adapter executes in-process. The installation executed is the
        one :func:`discover_numpy_stl` selects (explicit path,
        ``TEXTLAYOUT_NUMPY_STL``, or the ambient package).
        """

        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="numpy-stl",
                readiness_level=prepared.readiness_level,
                reason="Prepared numpy-stl run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = NumpyStlInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="numpy-stl",
                readiness_level=prepared.readiness_level,
                reason=f"numpy-stl probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if inputs != default_input():
            return SimulationResult(
                status="failed",
                solver="numpy-stl",
                readiness_level=prepared.readiness_level,
                reason="numpy-stl probe input is not the fixed smoke case.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="numpy-stl",
                readiness_level=prepared.readiness_level,
                reason=("numpy-stl 4.1.4 is not installed; returning SKIPPED_SOLVER_ABSENT."),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        stl_module = _import_stl(executable)
        if stl_module is None:
            return SimulationResult(
                status="skipped",
                solver="numpy-stl",
                readiness_level=prepared.readiness_level,
                reason=(
                    "stl is not importable (discovery selected no "
                    "installation); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            numpy_module = importlib.import_module("numpy")
            mesh_module = stl_module.mesh
            data = numpy_module.zeros(len(BOX_TRIANGLES), dtype=mesh_module.Mesh.dtype)
            for index, tri in enumerate(box_triangles_xyz()):
                data["vectors"][index] = [list(p) for p in tri]
            probe = mesh_module.Mesh(data)
            probe.update_normals()
            binary_path = out / inputs.binary_file
            ascii_path = out / inputs.ascii_file
            probe.save(str(binary_path), mode=stl_module.Mode.BINARY)
            probe.save(str(ascii_path), mode=stl_module.Mode.ASCII)
            binary_mesh = mesh_module.Mesh.from_file(str(binary_path))
            ascii_mesh = mesh_module.Mesh.from_file(str(ascii_path))
            binary_bytes = binary_path.read_bytes()
            ascii_bytes = ascii_path.read_bytes()
            numbers = {
                "binary": _tool_numbers(binary_mesh),
                "ascii": _tool_numbers(ascii_mesh),
                "reread_binary": triangles_numbers(parse_binary_stl(binary_bytes)),
                "reread_ascii": triangles_numbers(parse_ascii_stl(ascii_bytes.decode("utf-8"))),
            }
        except Exception as exc:  # noqa: BLE001 - tool failure is a failed result
            return SimulationResult(
                status="failed",
                solver="numpy-stl",
                readiness_level=prepared.readiness_level,
                reason=f"numpy-stl probe execution failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        gates = gate_results(numbers, NUMPY_STL_VERSION)
        all_pass = all(gates.values())
        record: dict[str, Any] = {
            "schema": "textlayout.numpy-stl-mesh-run.v1",
            "numpy_stl_version": NUMPY_STL_VERSION,
            "command": inputs.command,
            **numbers,
            "binary_file": inputs.binary_file,
            "binary_bytes": len(binary_bytes),
            "binary_sha256": hashlib.sha256(binary_bytes).hexdigest(),
            "ascii_file": inputs.ascii_file,
            "ascii_bytes": len(ascii_bytes),
            "ascii_sha256": hashlib.sha256(ascii_bytes).hexdigest(),
            "gates": gates,
            "all_gates_pass": all_pass,
            "runtime_seconds": time.perf_counter() - started,
        }
        run_path = out / "numpy_stl_run.json"
        run_path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        artifacts.update(
            {"run": str(run_path), "binary": str(binary_path), "ascii": str(ascii_path)}
        )
        quantities: dict[str, Any] = {
            "all_gates_pass": all_pass,
            "gate_count": len(gates),
            "binary_bytes": len(binary_bytes),
            "binary_sha256": record["binary_sha256"],
            "ascii_bytes": len(ascii_bytes),
            "ascii_sha256": record["ascii_sha256"],
        }
        for label in ("binary", "ascii", "reread_binary", "reread_ascii"):
            quantities[f"{label}_volume_um3"] = numbers[label]["volume_um3"]
            quantities[f"{label}_area_um2"] = numbers[label]["area_um2"]
            quantities[f"{label}_bounds_um"] = numbers[label]["bounds_um"]
            quantities[f"{label}_n_triangles"] = numbers[label]["n_triangles"]
            quantities[f"rel_{label}_volume_error"] = rel_err(
                float(numbers[label]["volume_um3"]), BOX_VOLUME_UM3
            )
            quantities[f"rel_{label}_area_error"] = rel_err(
                float(numbers[label]["area_um2"]), BOX_AREA_UM2
            )
        return SimulationResult(
            status="executed",
            solver="numpy-stl",
            readiness_level=4 if all_pass else 3,
            reason=(
                "numpy-stl STL probe executed; all gates pass."
                if all_pass
                else "numpy-stl STL probe executed; some gates fail."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                float(numbers["binary"]["volume_um3"]),
                BOX_VOLUME_UM3,
                GATE_MAX_REL_BOX_ERROR * 100.0,
                "numpy-stl binary-STL triangulated-box volume vs predeclared 30000.0 um^3",
            ),
            warnings=(
                "Fixed STL probe only; other geometries, attribute/colour "
                "extensions, and third-party STL files are out of scope -- "
                "see docs/integrations/numpy-stl.md.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"numpy-stl {NUMPY_STL_VERSION}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> NumpyStlRunAssessment:
        """Read a ``numpy_stl_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "numpy_stl_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"numpy-stl run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("numpy-stl run record is not a JSON object")
        return assess_numpy_stl_run(record)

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
            "schema": "textlayout.numpy-stl-adapter-evidence.v1",
            "solver": "numpy-stl",
            "required_numpy_stl_version": NUMPY_STL_VERSION,
            "numpy_stl_version": NUMPY_STL_VERSION,
            "wheel_sha256": NUMPY_STL_WHEEL_SHA256,
            "source_pin": NUMPY_STL_PIN,
            "quantity": "stl-probe triangulated-box volume vs the predeclared "
            "30000.0 um^3, with per-format volume, area, bounds, and "
            "triangle counts independently re-read from the binary and "
            "ASCII STL files, plus numpy-stl's own reported numbers",
            "gates": {
                "max_rel_box_error": GATE_MAX_REL_BOX_ERROR,
                "max_rel_reread_error": GATE_MAX_REL_REREAD_ERROR,
            },
            "quantity_evidence": quantity_evidence,
            "status": status,
        }
