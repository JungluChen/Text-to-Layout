"""Typed ezdxf adapter: DXF round-trip probe (write -> re-read -> compare).

ezdxf (``github.com/mozman/ezdxf``) is the MIT-licensed Python
package for creating and manipulating DXF drawings. In
Text-to-Layout it is the DXF interchange counterpart of the
hand-rolled ASCII DXF R2000 subset in
``textlayout.interchange.dxf`` (PR #107,
``docs/commercial-format-interchange.md``): that subset is a
stdlib-only writer/parser for closed straight-segment
``LWPOLYLINE``/``POLYLINE`` polygons, and it does not import
ezdxf at all. This adapter drives the real ezdxf library
instead, and the two implementations cross-check each other:
the adapter writes two DXF files with ezdxf (one in
micrometres, one in millimetres), re-reads them with ezdxf,
and independently re-reads them with the hand-rolled parser,
which must agree exactly. That is the delta this item adds
over PR #107 -- a typed adapter, a pinned install, a doctor
probe, and a cross-validated round trip -- not a second copy
of the DXF subset.

The bounded scope is the one deterministic surface that can
be executed headless on this machine and checked against
predeclared truth with an independent re-read: two closed
polygons on two layers -- a 60 x 50 um rectangle on ``metal``
(area 3000 um^2) and an L-shaped hexagon on ``gap`` (area
1200 um^2), total 4200 um^2 -- written by ezdxf as DXF R2010
(``$ACADVER`` AC1024) with ``$INSUNITS`` 13 (micrometres)
and again with ``$INSUNITS`` 4 (millimetres, coordinates
scaled by 0.001), re-read with a fresh ``ezdxf.readfile``,
converted back to micrometres, and compared against the
predeclared vertices and the shoelace areas recomputed from
first principles.

Four ezdxf behaviours are recorded, not hidden. First, the
comparison is against the predeclared geometry, not against
ezdxf's own output: the re-read vertices are judged against
the fixed polygons, and the areas are recomputed with the
shoelace formula from the re-read vertices, so a wrong
writer, a wrong unit, or a corrupted file all fail the
gates. Second, the micrometre file round-trips exactly:
integer micrometre coordinates are float64-representable,
so the re-read vertices equal the predeclared vertices
bit-for-bit. Third, the millimetre file does not round-trip
exactly: 0.001-scale coordinates are not exactly
representable in float64, so the mm -> um conversion is
judged with an absolute gate of 1e-9 um, and the observed
error is recorded. Fourth, ezdxf writes non-deterministic
header content (two random GUID lines and two version
timestamp lines), so a repeat run reproduces every number
exactly while the file sha256 differs; the repeat gate
judges the numbers, and the file diff is classified line by
line. No other ezdxf surface (arcs, splines, blocks, text,
circles, 3-D entities, DXF versions other than R2010, the
``draw`` add-ons, or any full-toolkit claim) is covered.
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

from pydantic import BaseModel, ConfigDict, Field, field_validator

from textlayout.evidence.contract import EvidenceStatus, QuantityEvidence
from textlayout.interchange.dxf import parse_dxf
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact

EZDXF_SOURCE = "https://github.com/mozman/ezdxf"
#: Pinned ezdxf: 1.4.5, the latest stable release at review
#: time (GitHub tag ``v1.4.5``; a ``v1.4.6b0`` beta tag
#: exists but is not a stable release, so there is no
#: pin-vs-latest-stable gap).
EZDXF_VERSION = "1.4.5"
#: GitHub tag ``v1.4.5`` points directly at this commit.
EZDXF_PIN = "84ae31976940f99e6d5f4d3b2e9131da02b574fe"
#: PyPI wheel ``ezdxf-1.4.5-cp312-cp312-manylinux2014_x86_64
#: .manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl``
#: (6,190,473 bytes), the pinned install artifact on this
#: machine (CPython 3.12, x86_64). ezdxf publishes
#: per-version wheels, so the wheel -- not the sdist -- is
#: the pinned artifact.
EZDXF_WHEEL = (
    "ezdxf-1.4.5-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl"
)
EZDXF_WHEEL_SHA256 = "0b2b1bd330a4919433434585a363dc981e0d62833f3bde3582b40bedc0b31425"
#: PyPI sdist ``ezdxf-1.4.5.tar.gz`` (1,875,857 bytes),
#: recorded for completeness.
EZDXF_SDIST_SHA256 = "a6c3bbc1a65ce764d97c5beafe6ae693d8ed14c6cdae366b50e1974a79d4a00a"
#: Codeload tarball of the pinned tag (45,258,876 bytes),
#: recorded for completeness; the install uses the PyPI
#: wheel, not this tarball.
EZDXF_TARBALL_SHA256 = "c6bf3606dbcd99511047008a671f9889a6335cc664267c88637bc06ec113ecf1"
EZDXF_LICENSE = "MIT"
#: Dependencies resolved by pip for ``ezdxf==1.4.5``:
#: numpy 2.5.5, fonttools 4.69.1, pyparsing 3.3.3,
#: typing_extensions 4.16.0. Recorded, not gated.
NUMPY_VERSION = "2.5.5"
FONTTOOLS_VERSION = "4.69.1"
EZDXF_ENV_VAR = "TEXTLAYOUT_EZDXF"
EZDXF_CACHE_DIRNAME = "textlayout-ezdxf"

#: Fixed smoke case: two closed polygons, micrometres.
COMPONENT_NAME = "EzdxfProbe"
PROBE_FILE = "ezdxf_probe.dxf"
PROBE_MM_FILE = "ezdxf_probe_mm.dxf"
RUN_FILE = "ezdxf_run.json"
INPUT_FILE = "ezdxf_smoke_input.json"
PROBE_SCHEMA = "textlayout.ezdxf-probe.v1"
RUN_SCHEMA = "textlayout.ezdxf-run.v1"
DXF_VERSION = "AC1024"  # R2010, as written by ezdxf.new("R2010")
INSUNITS_UM = 13
INSUNITS_MM = 4
MM_TO_UM = 1000.0
METAL_POLYGON: tuple[tuple[float, float], ...] = (
    (0.0, 0.0),
    (60.0, 0.0),
    (60.0, 50.0),
    (0.0, 50.0),
)
GAP_POLYGON: tuple[tuple[float, float], ...] = (
    (100.0, 0.0),
    (140.0, 0.0),
    (140.0, 40.0),
    (120.0, 40.0),
    (120.0, 20.0),
    (100.0, 20.0),
)
POLYGONS_UM: dict[str, tuple[tuple[float, float], ...]] = {
    "metal": METAL_POLYGON,
    "gap": GAP_POLYGON,
}
METAL_AREA_UM2 = 3000.0
GAP_AREA_UM2 = 1200.0
TOTAL_AREA_UM2 = 4200.0

#: Acceptance gates, set after the isolated 1.4.5 run on this
#: machine (see ``docs/integrations/ezdxf.md``). The
#: micrometre file is judged exactly; the millimetre file is
#: judged at 1e-9 um because 0.001-scale coordinates are not
#: exactly representable in float64, so the mm -> um
#: conversion carries float error (observed worst 0.0 um on
#: this run -- the scaled values happen to round back
#: exactly -- but the gate stays at 1e-9 um so a wrong
#: conversion still fails by orders of magnitude).
GATE_MAX_ABS_MM_CONVERSION_ERROR_UM = 1e-9
GATE_MAX_ABS_AREA_ERROR_UM2 = 1e-9


def shoelace_area(points: tuple[tuple[float, float], ...]) -> float:
    """Polygon area in um^2 from the shoelace formula (first principles)."""

    total = 0.0
    for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]):
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def analytic_areas() -> dict[str, float]:
    """The predeclared per-layer areas, recomputed from the fixed polygons."""

    return {layer: shoelace_area(points) for layer, points in POLYGONS_UM.items()}


def _points_match(
    actual: list[tuple[float, float]],
    expected: tuple[tuple[float, float], ...],
    tolerance: float,
) -> bool:
    if len(actual) != len(expected):
        return False
    return all(
        abs(ax - ex) <= tolerance and abs(ay - ey) <= tolerance
        for (ax, ay), (ex, ey) in zip(actual, expected)
    )


class EzdxfInput(BaseModel):
    """Explicit inputs for the fixed DXF round-trip smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    ezdxf_version: str = Field(default=EZDXF_VERSION, pattern=r"^1\.4\.5$")
    wheel_sha256: str = Field(default=EZDXF_WHEEL_SHA256, min_length=64, max_length=64)
    git_pin: str = Field(default=EZDXF_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    probe_file: str = Field(default=PROBE_FILE)
    probe_mm_file: str = Field(default=PROBE_MM_FILE)

    @field_validator("probe_file", "probe_mm_file")
    @classmethod
    def _probe_file_is_single_component(cls, value: str) -> str:
        """Each probe file must be one relative path component.

        The writer saves over the destination, so an absolute path
        or a ``..`` traversal in a tampered input JSON must never
        reach the join: only a single child name under the prepared
        output directory is accepted.
        """

        candidate = Path(value)
        if (
            candidate.is_absolute()
            or value in ("", ".", "..")
            or candidate.name != value
            or "/" in value
            or "\\" in value
        ):
            raise ValueError(
                "ezdxf probe file must be a single relative path "
                f"component: {value!r}"
            )
        return value

    dxf_version: str = Field(default=DXF_VERSION)
    total_area_um2: float = Field(default=TOTAL_AREA_UM2, gt=0)
    command: str = Field(
        default=(
            "EzdxfProbe: 60x50 um rectangle on metal + L-shaped "
            "hexagon on gap (total 4200 um^2); ezdxf.new R2010 "
            "write of ezdxf_probe.dxf ($INSUNITS 13, um) and "
            "ezdxf_probe_mm.dxf ($INSUNITS 4, mm, coords x0.001); "
            "fresh ezdxf.readfile re-read of both; independent "
            "hand-rolled parse_dxf re-read of both; shoelace "
            "areas recomputed from the re-read vertices"
        )
    )


class EzdxfRunAssessment(BaseModel):
    """Strict reading of an ``ezdxf_run.json`` produced by this adapter."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.ezdxf-run\.v1$",
    )
    ezdxf_version: str = Field(pattern=r"^1\.4\.5$")
    dxf_version: str = Field(pattern=r"^AC1024$")
    total_area_um2: float = Field(gt=0)
    max_abs_mm_conversion_error_um: float = Field(ge=0)
    max_abs_area_error_um2: float = Field(ge=0)
    vertices_exact_um: bool
    parser_agrees: bool
    file_bytes: int = Field(gt=0)
    file_sha256: str = Field(min_length=64, max_length=64)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> EzdxfInput:
    """The one predeclared smoke case, from the module-level truth."""

    return EzdxfInput()


# --- Analytic comparison (stdlib only) --------------------------------------


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"ezdxf run {field} is not a number: {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"ezdxf run {field} is not finite: {value!r}")
    return number


def _count(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"ezdxf run {field} is not an integer: {value!r}")
    return int(value)


def _points(value: Any, field: str) -> list[tuple[float, float]]:
    if not isinstance(value, list) or not value:
        raise ValueError(f"ezdxf run {field} is not a non-empty list: {value!r}")
    points: list[tuple[float, float]] = []
    for pair in value:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError(f"ezdxf run {field} has a non-pair entry: {pair!r}")
        points.append((_finite_number(pair[0], field), _finite_number(pair[1], field)))
    return points


def gate_results(
    *,
    ezdxf_version: str,
    vertices_exact_um: bool,
    max_abs_mm_conversion_error_um: float,
    parser_agrees: bool,
    max_abs_area_error_um2: float,
    dxf_version_ok: bool,
    file_bytes: int,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    return {
        "ezdxf_version_is_1.4.5": ezdxf_version == EZDXF_VERSION,
        "um_vertices_exact": vertices_exact_um,
        "mm_conversion_within_1e-9_um": (
            max_abs_mm_conversion_error_um <= GATE_MAX_ABS_MM_CONVERSION_ERROR_UM
        ),
        "independent_parser_agrees": parser_agrees,
        "areas_within_1e-9_um2": max_abs_area_error_um2 <= GATE_MAX_ABS_AREA_ERROR_UM2,
        "dxf_version_R2010_units_headers": dxf_version_ok,
        "files_non_empty": file_bytes > 0,
    }


def assess_ezdxf_run(run: dict[str, Any]) -> EzdxfRunAssessment:
    """Validate a run record and judge it against the gates.

    The gates are recomputed here from the recorded polygons
    and areas, never trusted from the record's own
    ``all_gates_pass`` flag, so a tampered record cannot pass
    by editing the flag. The recorded areas are recomputed
    with the shoelace formula from the recorded vertices; the
    recorded millimetre conversion is re-derived from the
    recorded raw millimetre vertices; the recorded polygons
    must match the predeclared geometry.
    """

    try:
        schema = run["schema"]
        if schema != RUN_SCHEMA:
            raise ValueError(f"ezdxf run schema is not {RUN_SCHEMA}: {schema!r}")
        ezdxf_version = run["ezdxf_version"]
        if not isinstance(ezdxf_version, str):
            raise ValueError(f"ezdxf run ezdxf_version is not a string: {ezdxf_version!r}")
        dxf_version = run["dxf_version"]
        if dxf_version != DXF_VERSION:
            raise ValueError(f"ezdxf run dxf_version is not {DXF_VERSION}: {dxf_version!r}")
        polygons_um_raw = run["polygons_um"]
        polygons_mm_raw = run["polygons_mm_raw"]
        polygons_mm_um_raw = run["polygons_mm_um"]
        if not all(
            isinstance(v, dict) for v in (polygons_um_raw, polygons_mm_raw, polygons_mm_um_raw)
        ):
            raise ValueError("ezdxf run polygon maps are not objects")
        if sorted(polygons_um_raw) != ["gap", "metal"]:
            raise ValueError(
                f"ezdxf run polygons_um layers are not gap/metal: {sorted(polygons_um_raw)}"
            )
        if sorted(polygons_mm_raw) != ["gap", "metal"] or sorted(polygons_mm_um_raw) != [
            "gap",
            "metal",
        ]:
            raise ValueError("ezdxf run millimetre polygon layers are not gap/metal")
        polygons_um = {
            layer: _points(polygons_um_raw[layer], f"polygons_um.{layer}")
            for layer in ("gap", "metal")
        }
        polygons_mm_raw_points = {
            layer: _points(polygons_mm_raw[layer], f"polygons_mm_raw.{layer}")
            for layer in ("gap", "metal")
        }
        polygons_mm_um = {
            layer: _points(polygons_mm_um_raw[layer], f"polygons_mm_um.{layer}")
            for layer in ("gap", "metal")
        }
        vertices_exact_um = all(
            _points_match(polygons_um[layer], POLYGONS_UM[layer], 0.0) for layer in ("gap", "metal")
        )
        if not vertices_exact_um:
            raise ValueError("ezdxf run um polygons are not exactly the predeclared geometry")
        max_mm_error = 0.0
        for layer in ("gap", "metal"):
            # A truncated raw list must not slip through: zip would
            # silently drop the unmatched converted vertices, so the
            # counts must agree before any coordinate is compared.
            if len(polygons_mm_raw_points[layer]) != len(polygons_mm_um[layer]):
                raise ValueError(
                    f"ezdxf run millimetre polygon vertex counts on {layer} "
                    f"do not match: raw has "
                    f"{len(polygons_mm_raw_points[layer])} vertices, "
                    f"converted has {len(polygons_mm_um[layer])}"
                )
            for (rx, ry), (cx, cy) in zip(polygons_mm_raw_points[layer], polygons_mm_um[layer]):
                max_mm_error = max(
                    max_mm_error,
                    abs(cx - rx * MM_TO_UM),
                    abs(cy - ry * MM_TO_UM),
                )
            if not _points_match(
                polygons_mm_um[layer], POLYGONS_UM[layer], GATE_MAX_ABS_MM_CONVERSION_ERROR_UM
            ):
                raise ValueError(
                    f"ezdxf run millimetre polygons on {layer} do not convert to the "
                    "predeclared geometry within 1e-9 um"
                )
        areas_raw = run["areas_um2"]
        if not isinstance(areas_raw, dict) or sorted(areas_raw) != ["gap", "metal"]:
            raise ValueError("ezdxf run areas_um2 is not a gap/metal object")
        areas = {
            layer: _finite_number(areas_raw[layer], f"areas_um2.{layer}")
            for layer in ("gap", "metal")
        }
        max_area_error = 0.0
        total = 0.0
        for layer in ("gap", "metal"):
            recomputed = shoelace_area(tuple(polygons_um[layer]))
            if abs(recomputed - areas[layer]) > GATE_MAX_ABS_AREA_ERROR_UM2:
                raise ValueError(
                    f"ezdxf run area on {layer} {areas[layer]} is not the shoelace "
                    f"area {recomputed} of the recorded vertices"
                )
            expected = METAL_AREA_UM2 if layer == "metal" else GAP_AREA_UM2
            max_area_error = max(max_area_error, abs(areas[layer] - expected))
            total += areas[layer]
        total_recorded = _finite_number(run["total_area_um2"], "total_area_um2")
        if abs(total - total_recorded) > GATE_MAX_ABS_AREA_ERROR_UM2:
            raise ValueError("ezdxf run total_area_um2 is not the sum of the layer areas")
        if abs(total_recorded - TOTAL_AREA_UM2) > GATE_MAX_ABS_AREA_ERROR_UM2:
            raise ValueError(f"ezdxf run total_area_um2 {total_recorded} is not {TOTAL_AREA_UM2}")
        for flag in ("vertices_exact_um", "parser_agrees"):
            if run[flag] is not True:
                raise ValueError(f"ezdxf run {flag} is not true: {run[flag]!r}")
        file_bytes = _count(run["file_bytes"], "file_bytes")
        file_sha = run["file_sha256"]
        if (
            not isinstance(file_sha, str)
            or len(file_sha) != 64
            or any(c not in "0123456789abcdef" for c in file_sha)
        ):
            raise ValueError(f"ezdxf run file_sha256 is not 64 hex: {file_sha!r}")
        # The millimetre file's identity is claimed by the record
        # too: its hash must be well-formed and its byte count a
        # positive integer, so verification can hold the retained
        # millimetre file against the record instead of trusting it.
        probe_mm_bytes = _count(run["probe_mm_bytes"], "probe_mm_bytes")
        if probe_mm_bytes <= 0:
            raise ValueError(
                f"ezdxf run probe_mm_bytes is not positive: {probe_mm_bytes}"
            )
        probe_mm_sha = run["probe_mm_sha256"]
        if (
            not isinstance(probe_mm_sha, str)
            or len(probe_mm_sha) != 64
            or any(c not in "0123456789abcdef" for c in probe_mm_sha)
        ):
            raise ValueError(
                f"ezdxf run probe_mm_sha256 is not 64 hex: {probe_mm_sha!r}"
            )
        results = run["results"]
        if not isinstance(results, dict):
            raise ValueError("ezdxf run results is not an object")
        if results.get("solver_success") is not True:
            raise ValueError("ezdxf run results solver_success is not true")
        if _count(results.get("return_code"), "return_code") != 0:
            raise ValueError("ezdxf run results return_code is not 0")
        gates = gate_results(
            ezdxf_version=ezdxf_version,
            vertices_exact_um=True,
            max_abs_mm_conversion_error_um=max_mm_error,
            parser_agrees=True,
            max_abs_area_error_um2=max_area_error,
            dxf_version_ok=True,
            file_bytes=file_bytes,
        )
        all_pass = all(gates.values())
        return EzdxfRunAssessment(
            record_schema=schema,
            ezdxf_version=ezdxf_version,
            dxf_version=dxf_version,
            total_area_um2=total_recorded,
            max_abs_mm_conversion_error_um=max_mm_error,
            max_abs_area_error_um2=max_area_error,
            vertices_exact_um=True,
            parser_agrees=True,
            file_bytes=file_bytes,
            file_sha256=file_sha,
            return_code=0,
            solver_success=True,
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"ezdxf run record is missing required fields: {exc}") from exc


# --- Discovery + lazy import -------------------------------------------------


def _discovered_parent(explicit: str | None = None) -> Path | None:
    """Parent directory of the discovered ``ezdxf`` package, or None."""

    location = discover_ezdxf(explicit)
    if location is None:
        return None
    return Path(location).parent


def _import_selected(module_name: str, explicit: str | None = None) -> Any | None:
    """Import ``module_name`` from the installation discovery selected.

    The discovered location (explicit path, ``TEXTLAYOUT_EZDXF``,
    or the ambient package) is moved to the front of ``sys.path``
    first, so version checks and execution use the same
    installation discovery selected. When a *different* copy of
    the module is already loaded (its origin is not under the
    selected location), it -- and every cached submodule under
    it -- is evicted and re-imported from the selected one;
    selection means selection. When discovery is neutralised
    (``sys.modules`` holds ``None``), the import raises and None
    is returned.
    """

    parent = _discovered_parent(explicit)
    parent_str = str(parent) if parent is not None else None
    if parent_str is not None:
        while parent_str in sys.path:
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


def _import_ezdxf(explicit: str | None = None) -> Any | None:
    """Import ``ezdxf`` from the installation discovery selected."""

    return _import_selected("ezdxf", explicit)


def _metadata_version_for(parent: str | None) -> str | None:
    """Distribution version of ``ezdxf`` belonging to ``parent``.

    The metadata must belong to the installation discovery
    selected: a distribution whose dist-info directory is not
    under the selected parent is rejected, so a version from
    another installation can never stand in for the selected
    one. Used only as a cross-check on the module's own
    ``__version__`` (see :func:`ezdxf_version`).
    """

    try:
        dist = importlib.metadata.distribution("ezdxf")
    except importlib.metadata.PackageNotFoundError:
        return None
    if parent is not None:
        dist_path = getattr(dist, "_path", None)
        if dist_path is not None:
            dist_str = str(dist_path)
            if dist_str != parent and not dist_str.startswith(parent + os.sep):
                return None
    return dist.version


def ezdxf_version(explicit: str | None = None) -> str | None:
    """Installed ``ezdxf`` version from the discovered installation, or None.

    The version comes from the module's own ``__version__``
    attribute, read from the module discovery selected, and is
    cross-checked against distribution metadata belonging to
    the same installation when that metadata is available: a
    mismatch means the import and the metadata disagree about
    which installation is in use, and None is returned.
    """

    module = _import_ezdxf(explicit)
    if module is None:
        return None
    version = getattr(module, "__version__", None)
    if not isinstance(version, str):
        return None
    parent = _discovered_parent(explicit)
    parent_str = str(parent) if parent is not None else None
    metadata = _metadata_version_for(parent_str)
    if metadata is not None and metadata != version:
        return None
    return version


def discover_ezdxf(explicit: str | None = None) -> str | None:
    """Return the installed ``ezdxf`` package location, or None.

    Order: explicit path, ``TEXTLAYOUT_EZDXF``, then the
    importable ``ezdxf`` package. Discovery never installs,
    downloads, or executes any ezdxf workload beyond the
    version import.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(EZDXF_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "__init__.py":
            return str(candidate.parent)
        if candidate.is_dir():
            pkg = candidate / "ezdxf"
            if pkg.is_dir() and (pkg / "__init__.py").is_file():
                return str(pkg)
            if (candidate / "__init__.py").is_file():
                return str(candidate)
    try:
        spec = importlib.util.find_spec("ezdxf")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None:
        return None
    if spec.origin is not None:
        return str(Path(spec.origin).parent)
    locations = getattr(spec, "submodule_search_locations", None)
    if locations:
        return str(Path(next(iter(locations))))
    return None


def ezdxf_available(explicit: str | None = None) -> bool:
    """True only when the pinned ezdxf 1.4.5 is present."""

    if discover_ezdxf(explicit) is None:
        return False
    return ezdxf_version(explicit) == EZDXF_VERSION


def _distribution_version(name: str) -> str | None:
    """Installed distribution version, or None (informational only)."""

    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


# --- DXF probe write + independent re-read -----------------------------------


def _write_probe_file(ezdxf: Any, path: Path, *, units: Any, scale: float) -> None:
    """Write the fixed two-polygon probe file with ``ezdxf``.

    ``units`` is the ezdxf ``InsertUnits`` member for the file
    (Microns or Millimeters); coordinates are the predeclared
    micrometre vertices scaled by ``scale`` (1.0 or 0.001).
    """

    doc = ezdxf.new("R2010", setup=True)
    doc.units = units
    modelspace = doc.modelspace()
    for layer in ("metal", "gap"):
        doc.layers.add(layer)
    for layer, points in POLYGONS_UM.items():
        scaled = [(x * scale, y * scale) for x, y in points]
        modelspace.add_lwpolyline(scaled, close=True, dxfattribs={"layer": layer})
    doc.saveas(str(path))


def _reread_with_ezdxf(ezdxf: Any, path: Path) -> dict[str, Any]:
    """Re-open a probe file with a fresh ``ezdxf.readfile``.

    Returns the DXF version, the ``$INSUNITS`` code, the
    entity count, and the per-layer vertices as plain Python
    floats, plus a structural verdict. The read uses a fresh
    ``readfile`` open, not the document that wrote the file.
    """

    doc = ezdxf.readfile(str(path))
    modelspace = doc.modelspace()
    entities = list(modelspace)
    polygons: dict[str, list[tuple[float, float]]] = {}
    all_lwpolyline = True
    all_closed = True
    for entity in entities:
        if entity.dxftype() != "LWPOLYLINE":
            all_lwpolyline = False
            continue
        if not entity.is_closed:
            all_closed = False
        layer = str(entity.dxf.layer)
        polygons[layer] = [(float(x), float(y)) for x, y in entity.get_points("xy")]
    structure_exact = (
        len(entities) == 2
        and all_lwpolyline
        and all_closed
        and sorted(polygons) == ["gap", "metal"]
        and len(polygons["metal"]) == 4
        and len(polygons["gap"]) == 6
    )
    return {
        "structure_exact": bool(structure_exact),
        "dxf_version": str(doc.dxfversion),
        "units": int(doc.units),
        "entity_count": len(entities),
        "polygons": polygons,
    }


def _reread_with_parser(path: Path) -> dict[str, Any]:
    """Re-read a probe file with the hand-rolled stdlib parser.

    This is the independent re-read: ``textlayout.interchange
    .dxf.parse_dxf`` shares no code with ezdxf, so agreement
    between the two readers cross-validates the ezdxf-written
    file and the parser at once.
    """

    geometry = parse_dxf(path.read_text(encoding="utf-8", errors="strict"))
    polygons: dict[str, list[tuple[float, float]]] = {}
    for polygon in geometry.polygons:
        polygons[polygon.layer] = [(float(x), float(y)) for x, y in polygon.points]
    return {
        "polygons": polygons,
        "source_units": str(geometry.metadata.get("source_units", "")),
        "layers": list(geometry.layers()),
    }


# --- Evidence validation -----------------------------------------------------


def _validated_quantity_evidence(result: SimulationResult) -> QuantityEvidence | None:
    """Validate an executed result from its own data; never trust the cached flag.

    Returns the shared-contract :class:`QuantityEvidence` for
    the headline re-read total polygon area when -- and only
    when -- the result's own numbers pass *every* acceptance
    gate and the retained solver outputs exist, are non-empty,
    and re-validate by content: the retained run record is
    re-judged by :func:`assess_ezdxf_run` (which recomputes
    from the recorded polygons and areas and never trusts the
    flag), and the retained DXF files are re-opened with a
    fresh ezdxf ``readfile`` and with the hand-rolled parser,
    whose re-read vertices, areas, and hashes must match the
    claimed numbers. A result whose artifacts were deleted,
    replaced with unrelated content, or whose quantities were
    tampered with, or whose ``all_gates_pass`` flag was forged
    returns None: the flag alone can never mint
    ``PHYSICS_VERIFIED``. The contract model's own validator
    is the last word: it re-enforces file existence, finite
    values, and error within tolerance structurally.
    """

    if result.solver != "ezdxf" or result.status != "executed":
        return None
    quantities = result.extracted_quantities
    if quantities.get("all_gates_pass") is not True:
        return None
    total_area = quantities.get("total_area_um2")
    if isinstance(total_area, bool) or not isinstance(total_area, (int, float)):
        return None
    total_number = float(total_area)
    if not math.isfinite(total_number):
        return None
    if abs(total_number - TOTAL_AREA_UM2) > GATE_MAX_ABS_AREA_ERROR_UM2:
        return None
    artifacts = result.artifacts
    output_files: list[str] = []
    for key in ("run", "probe", "probe_mm"):
        path = artifacts.get(key)
        if not isinstance(path, str) or not path:
            return None
        output_files.append(path)
    try:
        run_record = json.loads(Path(output_files[0]).read_bytes())
        if not isinstance(run_record, dict):
            return None
        if not assess_ezdxf_run(run_record).all_gates_pass:
            return None
        probe_sha = quantities.get("file_sha256")
        probe_bytes = quantities.get("file_bytes")
        if not isinstance(probe_sha, str) or len(probe_sha) != 64:
            return None
        if not isinstance(probe_bytes, int) or isinstance(probe_bytes, bool):
            return None
        probe_data = Path(output_files[1]).read_bytes()
        if len(probe_data) != probe_bytes:
            return None
        if hashlib.sha256(probe_data).hexdigest() != probe_sha:
            return None
        ezdxf = _import_ezdxf()
        if ezdxf is None:
            return None
        reread = _reread_with_ezdxf(ezdxf, Path(output_files[1]))
        if reread.get("structure_exact") is not True:
            return None
        # The micrometre file's version and unit headers are gates
        # too: a retained file downgraded to AC1015 or with
        # $INSUNITS changed to 0 must not verify, even after its
        # checksum and byte count in the result are updated to
        # match. The independent parser does not validate $ACADVER
        # and treats unitless files as micrometres, so it cannot
        # catch either violation on its own.
        if reread.get("dxf_version") != DXF_VERSION:
            return None
        if reread.get("units") != INSUNITS_UM:
            return None
        reread_polygons = reread["polygons"]
        for layer in ("gap", "metal"):
            if not _points_match(reread_polygons[layer], POLYGONS_UM[layer], 0.0):
                return None
            if (
                abs(
                    shoelace_area(tuple(reread_polygons[layer]))
                    - (METAL_AREA_UM2 if layer == "metal" else GAP_AREA_UM2)
                )
                > GATE_MAX_ABS_AREA_ERROR_UM2
            ):
                return None
        # The millimetre file is revalidated as thoroughly as the
        # micrometre file: its bytes and hash must match the run
        # record (which assess_ezdxf_run has already judged, so the
        # claimed hash is well-formed), and its ezdxf re-read must
        # pass the same structural, version, and unit gates, and
        # its independent-parser re-read must agree. Checking only
        # units and converted coordinates would let a tampered
        # millimetre file (wrong DXF version, extra entity, swapped
        # content with the same polygons) pass as PHYSICS_VERIFIED.
        mm_data = Path(output_files[2]).read_bytes()
        mm_bytes = run_record.get("probe_mm_bytes")
        mm_sha = run_record.get("probe_mm_sha256")
        if (
            not isinstance(mm_bytes, int)
            or isinstance(mm_bytes, bool)
            or mm_bytes <= 0
        ):
            return None
        if (
            not isinstance(mm_sha, str)
            or len(mm_sha) != 64
            or any(c not in "0123456789abcdef" for c in mm_sha)
        ):
            return None
        if len(mm_data) != mm_bytes:
            return None
        if hashlib.sha256(mm_data).hexdigest() != mm_sha:
            return None
        reread_mm = _reread_with_ezdxf(ezdxf, Path(output_files[2]))
        if reread_mm.get("structure_exact") is not True:
            return None
        if reread_mm.get("dxf_version") != DXF_VERSION:
            return None
        if reread_mm.get("units") != INSUNITS_MM:
            return None
        for layer in ("gap", "metal"):
            converted = [(x * MM_TO_UM, y * MM_TO_UM) for x, y in reread_mm["polygons"][layer]]
            if not _points_match(
                converted, POLYGONS_UM[layer], GATE_MAX_ABS_MM_CONVERSION_ERROR_UM
            ):
                return None
        parser_mm = _reread_with_parser(Path(output_files[2]))
        if parser_mm.get("source_units") != "mm":
            return None
        # parse_dxf already converts the millimetre file to
        # micrometres (source_units "mm" -> x1000), so the parser
        # polygons compare directly against the predeclared
        # geometry with no further scaling.
        for layer in ("gap", "metal"):
            if not _points_match(
                parser_mm["polygons"][layer],
                POLYGONS_UM[layer],
                GATE_MAX_ABS_MM_CONVERSION_ERROR_UM,
            ):
                return None
        parser = _reread_with_parser(Path(output_files[1]))
        if parser.get("source_units") != "um":
            return None
        for layer in ("gap", "metal"):
            if not _points_match(parser["polygons"][layer], POLYGONS_UM[layer], 0.0):
                return None
        return QuantityEvidence(
            quantity="ezdxf DXF round-trip total polygon area vs predeclared 4200 um^2",
            target_value=TOTAL_AREA_UM2,
            target_unit="um^2",
            extracted_value=total_number,
            extracted_unit="um^2",
            error_percent=0.0,
            tolerance_percent=GATE_MAX_ABS_AREA_ERROR_UM2 / TOTAL_AREA_UM2 * 100.0,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"ezdxf {EZDXF_VERSION}",
            parser="textlayout.solvers.ezdxf_adapter.EzdxfAdapter.parse",
            output_files=output_files,
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class EzdxfAdapter:
    """Fixed-probe ezdxf adapter satisfying ``SolverAdapter``."""

    name: str = "ezdxf"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_ezdxf(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return ezdxf_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed DXF round-trip smoke-case input; no DXF is written here.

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
                solver="ezdxf",
                readiness_level=0,
                reason=f"ezdxf probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="ezdxf",
                readiness_level=0,
                reason=f"ezdxf probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / INPUT_FILE
        # Explicit LF bytes, not write_text: on Windows write_text
        # translates "\n" to "\r\n", which would change the file's
        # bytes (and any hash over them) across platforms.
        payload.write_bytes((inputs.model_dump_json(indent=2) + "\n").encode("utf-8"))
        return SimulationResult(
            status="prepared",
            solver="ezdxf",
            readiness_level=2,
            reason="ezdxf DXF round-trip probe input prepared; no file written.",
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
        """Write the probe DXF files and re-read them, then compare.

        ``executable`` is accepted for protocol conformance only: this
        adapter executes in-process (there is no separate solver
        binary; the langgraph module adapter follows the same
        convention). The installation executed is the one
        :func:`discover_ezdxf` selects (explicit path,
        ``TEXTLAYOUT_EZDXF``, or the ambient package), resolved
        through :func:`_import_ezdxf`, so an isolated install
        pointed at by the environment is actually the one that runs.
        """

        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="ezdxf",
                readiness_level=prepared.readiness_level,
                reason="Prepared ezdxf run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = EzdxfInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="ezdxf",
                readiness_level=prepared.readiness_level,
                reason=f"ezdxf probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="ezdxf",
                readiness_level=prepared.readiness_level,
                reason=("ezdxf 1.4.5 is not installed; returning SKIPPED_SOLVER_ABSENT."),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # Static imports would make mypy resolve the optional
        # ``ezdxf`` package, which is not installed in every CI
        # configuration; importlib keeps the discovery lazy and
        # the adapter type-checkable. The import resolves through
        # discovery, so the selected isolated installation is the
        # one that runs (see _import_ezdxf); it returns None
        # instead of raising when no installation is importable.
        ezdxf = _import_ezdxf()
        if ezdxf is None:
            return SimulationResult(
                status="skipped",
                solver="ezdxf",
                readiness_level=prepared.readiness_level,
                reason=(
                    "ezdxf is not importable (discovery selected no "
                    "installation); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            # Contain both probe files inside the prepared output
            # directory and refuse existing destinations before the
            # writer runs: saveas would overwrite whatever is
            # already there. The model validator already rejects
            # absolute paths and traversals, but execute() re-checks
            # the resolved paths so a hand-built input JSON cannot
            # bypass the model.
            out_resolved = out.resolve()
            probe_path = (out / inputs.probe_file).resolve()
            probe_mm_path = (out / inputs.probe_mm_file).resolve()
            for label, destination in (
                ("probe_file", probe_path),
                ("probe_mm_file", probe_mm_path),
            ):
                if not destination.is_relative_to(out_resolved):
                    return SimulationResult(
                        status="failed",
                        solver="ezdxf",
                        readiness_level=prepared.readiness_level,
                        reason=(
                            "ezdxf probe file escapes the prepared "
                            f"output directory: {label}="
                            f"{getattr(inputs, label)!r}"
                        ),
                        output_dir=out,
                        artifacts=artifacts,
                        warnings=prepared.warnings,
                    )
                if destination.exists():
                    return SimulationResult(
                        status="failed",
                        solver="ezdxf",
                        readiness_level=prepared.readiness_level,
                        reason=(
                            "ezdxf probe destination already exists: "
                            f"{destination}"
                        ),
                        output_dir=out,
                        artifacts=artifacts,
                        warnings=prepared.warnings,
                    )
            insert_units = ezdxf.units.InsertUnits
            _write_probe_file(ezdxf, probe_path, units=insert_units.Microns, scale=1.0)
            require_artifact(probe_path, "ezdxf probe file")
            _write_probe_file(ezdxf, probe_mm_path, units=insert_units.Millimeters, scale=0.001)
            require_artifact(probe_mm_path, "ezdxf millimetre probe file")
            probe_bytes = probe_path.read_bytes()
            probe_sha = hashlib.sha256(probe_bytes).hexdigest()
            probe_mm_bytes = probe_mm_path.read_bytes()
            probe_mm_sha = hashlib.sha256(probe_mm_bytes).hexdigest()
            # Independent re-reads: ezdxf with a fresh handle,
            # and the hand-rolled stdlib parser.
            reread = _reread_with_ezdxf(ezdxf, probe_path)
            if reread.get("structure_exact") is not True:
                raise ValueError("ezdxf probe file structure is not exact on re-read")
            reread_mm = _reread_with_ezdxf(ezdxf, probe_mm_path)
            if reread_mm.get("structure_exact") is not True:
                raise ValueError("ezdxf millimetre probe file structure is not exact on re-read")
            parser_um = _reread_with_parser(probe_path)
            parser_mm = _reread_with_parser(probe_mm_path)
            polygons_um: dict[str, list[tuple[float, float]]] = reread["polygons"]
            polygons_mm_raw: dict[str, list[tuple[float, float]]] = reread_mm["polygons"]
            polygons_mm_um = {
                layer: [(x * MM_TO_UM, y * MM_TO_UM) for x, y in points]
                for layer, points in polygons_mm_raw.items()
            }
            vertices_exact_um = all(
                _points_match(polygons_um[layer], POLYGONS_UM[layer], 0.0)
                for layer in ("gap", "metal")
            )
            max_mm_error = 0.0
            for layer in ("gap", "metal"):
                for (ax, ay), (ex, ey) in zip(polygons_mm_um[layer], POLYGONS_UM[layer]):
                    max_mm_error = max(max_mm_error, abs(ax - ex), abs(ay - ey))
            parser_agrees = all(
                _points_match(parser_um["polygons"][layer], POLYGONS_UM[layer], 0.0)
                and _points_match(
                    parser_mm["polygons"][layer],
                    POLYGONS_UM[layer],
                    GATE_MAX_ABS_MM_CONVERSION_ERROR_UM,
                )
                and parser_um["source_units"] == "um"
                and parser_mm["source_units"] == "mm"
                for layer in ("gap", "metal")
            )
            areas = {layer: shoelace_area(tuple(polygons_um[layer])) for layer in ("gap", "metal")}
            max_area_error = max(
                abs(areas["metal"] - METAL_AREA_UM2),
                abs(areas["gap"] - GAP_AREA_UM2),
            )
            total_area = areas["metal"] + areas["gap"]
            dxf_version_ok = (
                reread["dxf_version"] == DXF_VERSION
                and reread_mm["dxf_version"] == DXF_VERSION
                and reread["units"] == INSUNITS_UM
                and reread_mm["units"] == INSUNITS_MM
            )
            gates = gate_results(
                ezdxf_version=ezdxf_version() or "",
                vertices_exact_um=vertices_exact_um,
                max_abs_mm_conversion_error_um=max_mm_error,
                parser_agrees=parser_agrees,
                max_abs_area_error_um2=max_area_error,
                dxf_version_ok=dxf_version_ok,
                file_bytes=len(probe_bytes),
            )
            record: dict[str, Any] = {
                "schema": RUN_SCHEMA,
                "engine": (
                    "ezdxf 1.4.5 EzdxfProbe: 60x50 um rectangle on metal "
                    "+ L-shaped hexagon on gap (total 4200 um^2); "
                    "ezdxf.new R2010 write of ezdxf_probe.dxf "
                    "($INSUNITS 13, um) and ezdxf_probe_mm.dxf "
                    "($INSUNITS 4, mm, coords x0.001); fresh "
                    "ezdxf.readfile re-read of both; independent "
                    "hand-rolled parse_dxf re-read of both; shoelace "
                    "areas recomputed from the re-read vertices"
                ),
                "producer": "textlayout.solvers.ezdxf_adapter.EzdxfAdapter.execute",
                "ezdxf_version": EZDXF_VERSION,
                "numpy_version": _distribution_version("numpy"),
                "fonttools_version": _distribution_version("fonttools"),
                "wheel_sha256": EZDXF_WHEEL_SHA256,
                "git_pin": EZDXF_PIN,
                "component_name": inputs.component_name,
                "probe_file": inputs.probe_file,
                "probe_mm_file": inputs.probe_mm_file,
                "probe_sha256": probe_sha,
                "probe_bytes": len(probe_bytes),
                "probe_mm_sha256": probe_mm_sha,
                "probe_mm_bytes": len(probe_mm_bytes),
                "dxf_version": DXF_VERSION,
                "polygons_um": {
                    layer: [list(p) for p in polygons_um[layer]] for layer in ("gap", "metal")
                },
                "polygons_mm_raw": {
                    layer: [list(p) for p in polygons_mm_raw[layer]] for layer in ("gap", "metal")
                },
                "polygons_mm_um": {
                    layer: [list(p) for p in polygons_mm_um[layer]] for layer in ("gap", "metal")
                },
                "areas_um2": areas,
                "total_area_um2": total_area,
                "vertices_exact_um": vertices_exact_um,
                "max_abs_mm_conversion_error_um": max_mm_error,
                "parser_agrees": parser_agrees,
                "parser_um_source_units": parser_um["source_units"],
                "parser_mm_source_units": parser_mm["source_units"],
                "max_abs_area_error_um2": max_area_error,
                "file_bytes": len(probe_bytes),
                "file_sha256": probe_sha,
                "results": {
                    "total_area_um2": total_area,
                    "max_abs_mm_conversion_error_um": max_mm_error,
                    "max_abs_area_error_um2": max_area_error,
                    "return_code": 0,
                    "solver_success": True,
                    "runtime_seconds": time.perf_counter() - started,
                },
                "gates": {
                    "max_abs_mm_conversion_error_um": GATE_MAX_ABS_MM_CONVERSION_ERROR_UM,
                    "max_abs_area_error_um2": GATE_MAX_ABS_AREA_ERROR_UM2,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    INPUT_FILE: hashlib.sha256(Path(artifacts["input"]).read_bytes()).hexdigest(),
                },
                "output_file_hashes": {
                    inputs.probe_file: probe_sha,
                    inputs.probe_mm_file: probe_mm_sha,
                },
            }
            run_path = out / RUN_FILE
            # Explicit LF bytes, as for the input file above.
            run_path.write_bytes((json.dumps(record, indent=2) + "\n").encode("utf-8"))
            require_artifact(run_path, "ezdxf run record")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="ezdxf",
                readiness_level=prepared.readiness_level,
                reason=f"ezdxf DXF round-trip probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "total_area_um2": total_area,
            "metal_area_um2": areas["metal"],
            "gap_area_um2": areas["gap"],
            "max_abs_mm_conversion_error_um": max_mm_error,
            "max_abs_area_error_um2": max_area_error,
            "vertices_exact_um": vertices_exact_um,
            "parser_agrees": parser_agrees,
            "file_bytes": len(probe_bytes),
            "file_sha256": probe_sha,
            "probe_mm_bytes": len(probe_mm_bytes),
            "probe_mm_sha256": probe_mm_sha,
            "all_gates_pass": all_pass,
            "ezdxf_version": EZDXF_VERSION,
            "wheel_sha256": EZDXF_WHEEL_SHA256,
            "git_pin": EZDXF_PIN,
        }
        artifacts.update(
            {
                "run": str(out / RUN_FILE),
                "probe": str(out / inputs.probe_file),
                "probe_mm": str(out / inputs.probe_mm_file),
            }
        )
        return SimulationResult(
            status="executed",
            solver="ezdxf",
            readiness_level=4 if all_pass else 3,
            reason=(
                "ezdxf 1.4.5 DXF round-trip probe executed; "
                "independently re-read vertices, areas, units, and "
                "DXF version agree with the predeclared geometry "
                "within the gates."
                if all_pass
                else "ezdxf 1.4.5 DXF round-trip probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                total_area,
                TOTAL_AREA_UM2,
                GATE_MAX_ABS_AREA_ERROR_UM2 / TOTAL_AREA_UM2 * 100.0,
                "ezdxf DXF round-trip total polygon area vs predeclared 4200 um^2",
            ),
            warnings=(
                "Fixed DXF round-trip probe only; arcs, splines, "
                "blocks, text, circles, 3-D entities, DXF versions "
                "other than R2010, the draw add-ons, and any "
                "full-toolkit claim are out of scope -- see "
                "docs/integrations/ezdxf.md.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"ezdxf {EZDXF_VERSION}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> EzdxfRunAssessment:
        """Read an ``ezdxf_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"ezdxf run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("ezdxf run record is not a JSON object")
        return assess_ezdxf_run(record)

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result re-validates from its own data.

        The cached ``all_gates_pass`` flag is necessary but never
        sufficient: the numbers are recomputed against the
        predeclared geometry, and the retained run record and
        DXF files must exist and be non-empty (see
        :func:`_validated_quantity_evidence`).
        """

        return _validated_quantity_evidence(result) is not None

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the ezdxf 1.4.5 DXF round-trip
        probe (one 60x50 um rectangle on ``metal`` plus one
        L-shaped hexagon on ``gap``, total 4200 um^2) writes
        two R2010 DXF files whose independently re-read
        vertices, areas, units, and DXF version agree with the
        predeclared geometry within the stated gates. No arc,
        spline, block, text, circle, 3-D entity, other DXF
        version, draw add-on, or full-toolkit claim is implied.

        Promotion to ``PHYSICS_VERIFIED`` is routed through the
        shared evidence contract: the headline quantity is built as
        a :class:`QuantityEvidence` (whose validator enforces
        file existence, finite values, and error within tolerance)
        and the validated record is included as
        ``quantity_evidence``. An executed result that fails that
        validation is ``SIMULATION_INVALID``, however its cached
        ``all_gates_pass`` flag reads.
        """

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
            "schema": "textlayout.ezdxf-adapter-evidence.v1",
            "solver": "ezdxf",
            "required_ezdxf_version": EZDXF_VERSION,
            "ezdxf_version": EZDXF_VERSION,
            "numpy_version": NUMPY_VERSION,
            "fonttools_version": FONTTOOLS_VERSION,
            "wheel_sha256": EZDXF_WHEEL_SHA256,
            "source_pin": EZDXF_PIN,
            "quantity": "ezdxf DXF round-trip total polygon area vs the "
            "predeclared 4200 um^2, with per-layer vertices, areas, "
            "units, and DXF version independently re-read from both "
            "DXF files with a fresh ezdxf readfile and with the "
            "hand-rolled stdlib parser",
            "gates": {
                "max_abs_mm_conversion_error_um": GATE_MAX_ABS_MM_CONVERSION_ERROR_UM,
                "max_abs_area_error_um2": GATE_MAX_ABS_AREA_ERROR_UM2,
            },
            "quantity_evidence": quantity_evidence,
            "status": status,
        }


#: Re-exported for tests that build a probe file without the adapter.
__all__ = [
    "EZDXF_VERSION",
    "EZDXF_PIN",
    "EZDXF_WHEEL_SHA256",
    "EZDXF_SDIST_SHA256",
    "EZDXF_TARBALL_SHA256",
    "NUMPY_VERSION",
    "FONTTOOLS_VERSION",
    "COMPONENT_NAME",
    "PROBE_FILE",
    "PROBE_MM_FILE",
    "RUN_FILE",
    "INPUT_FILE",
    "DXF_VERSION",
    "POLYGONS_UM",
    "METAL_AREA_UM2",
    "GAP_AREA_UM2",
    "TOTAL_AREA_UM2",
    "GATE_MAX_ABS_MM_CONVERSION_ERROR_UM",
    "GATE_MAX_ABS_AREA_ERROR_UM2",
    "EzdxfInput",
    "EzdxfRunAssessment",
    "EzdxfAdapter",
    "analytic_areas",
    "assess_ezdxf_run",
    "default_input",
    "discover_ezdxf",
    "ezdxf_available",
    "ezdxf_version",
    "gate_results",
    "shoelace_area",
]
