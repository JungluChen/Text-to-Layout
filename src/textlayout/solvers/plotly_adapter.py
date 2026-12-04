"""Typed Plotly adapter: 3D visualization pipeline probe (box + figure files).

Plotly (``github.com/plotly/plotly.py``) is the MIT-licensed Python
library for interactive data visualization, built on a JSON figure
specification rendered by the plotly.js front end. In Text-to-Layout
it is the visualization counterpart of the mesh-measure probe (#091
PyVista), the mesh-I/O probe (#092 Meshio), and the 3D pipeline probe
(#093 Mayavi): a layout block is a 3D solid, and this adapter drives
Plotly itself -- ``plotly.graph_objects.Mesh3d`` builds the figure
from the triangulated box, the figure's own trace arrays are
measured, the figure is written as a Plotly figure JSON file
(``PlotlyProbe.json``) and as a self-describing HTML file
(``PlotlyProbe.html``, ``include_plotlyjs=False``), and both files
are re-read with stdlib-only parsers (``json`` for the JSON file, a
brace-matching extractor anchored on the ``Plotly.newPlot(`` call
for the HTML file).

The bounded scope is the one deterministic surface that can be
executed headless on this machine and checked against predeclared
truth with independent re-reads: one triangulated 60 x 50 x 10 um
box (8 points, 12 triangles), the Plotly figure's own trace numbers,
the JSON re-read numbers, and the HTML re-read numbers for volume,
surface area, bounds, point count, and cell count, recomputed by
the divergence theorem and triangle cross products. Every number
is compared against the analytic first-principles value (box
30000.0 um^3 / 8200.0 um^2) with the gates stated below.

Four Plotly behaviours are recorded, not hidden. First, Plotly
computes no mesh volume or area itself: the "plotly reported"
numbers are stdlib mesh math applied to the figure's own Mesh3d
trace arrays (``x`` / ``y`` / ``z`` / ``i`` / ``j`` / ``k``); the
verification value is that Plotly accepts the mesh and serializes
it losslessly to two formats, both of which re-parse to the
identical mesh. Second, ``fig.write_html`` defaults the ``<div>``
id to a random UUID, so the adapter pins ``div_id="PlotlyProbe"``;
with the id pinned, both the JSON and the HTML files are
byte-deterministic across runs (verified by the repeat run). Third,
``include_plotlyjs=False`` embeds the full figure JSON in the HTML
but no plotly.js library (and no CDN ``<script>`` tag either), so
the file renders only where plotly.js is provided separately; the
re-read verifies the embedded JSON payload, not the rendering.
Fourth, the figure JSON round-trip is exact: Plotly serializes
floats with repr, so the parsed coordinates are the same doubles
and the independent re-read volume and area are exact (observed
errors 0.0). No other Plotly surface (other trace types, subplots,
animations, widgets, Dash, the ``plotly.express`` interface,
``plotly.io`` templates beyond the default, static-image export
via Kaleido, or any JavaScript) and no full-toolkit claim is
covered.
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
from textlayout.solvers.base import require_artifact

PLOTLY_SOURCE = "https://github.com/plotly/plotly.py"
#: Pinned Plotly: 7.2.0, the latest release at review time (GitHub
#: release v7.2.0, published 2026-11-24; the tag points directly at
#: this commit). Plotly is not an optional extra in ``pyproject.toml``
#: and is not locked in ``uv.lock`` (see docs/integrations/plotly.md
#: for why), so the adapter's exact-version gate means the live test
#: runs wherever the pinned isolated install is present and skips
#: (never fails) in CI.
PLOTLY_VERSION = "7.2.0"
#: GitHub tag ``v7.2.0`` (tagged 2026-11-24) points directly at this
#: commit (lightweight tag).
PLOTLY_PIN = "38ff53b046da39a623f49b943c0f9d5de6f78cf1"
#: PyPI wheel ``plotly-7.2.0-py3-none-any.whl`` (9,702,562 bytes), the
#: pinned install artifact. Plotly publishes a universal wheel, so
#: the wheel -- not the sdist -- is the pinned artifact.
PLOTLY_WHEEL = "plotly-7.2.0-py3-none-any.whl"
PLOTLY_WHEEL_SHA256 = "51ed86a5e71b0abfe4df9679a1da0564f9e7e93d5dc7cb35d433256b2cfce854"
#: PyPI sdist ``plotly-7.2.0.tar.gz`` (6,699,266 bytes), recorded for
#: completeness.
PLOTLY_SDIST_SHA256 = "0c8299da0556ba9bf18d157f23982d189b627492a6c3cafba9d010b1b6ccb746"
#: Codeload tarball of the pinned tag (9,953,469 bytes), recorded for
#: completeness; the install uses the PyPI wheel, not this tarball.
PLOTLY_TARBALL_SHA256 = "fef9c2b7b64d6f53344553a22433ca2e277d9e4e9311770aaaaba8fac45efc58"
PLOTLY_LICENSE = "MIT"
#: Narwhals resolved by pip for ``plotly==7.2.0``: 2.30.0, the latest
#: release at install time. Recorded, not gated.
NARWHALS_VERSION = "2.30.0"
#: Packaging resolved by pip for ``plotly==7.2.0``: 26.4, the latest
#: release at install time. Recorded, not gated.
PACKAGING_VERSION = "26.4"
PLOTLY_ENV_VAR = "TEXTLAYOUT_PLOTLY"
PLOTLY_CACHE_DIRNAME = "textlayout-plotly"

#: Fixed smoke case: the box is the 60 x 50 x 10 um rectangular prism
#: (0, 0, 0)-(60, 50, 10), triangulated (12 triangles, 8 points).
COMPONENT_NAME = "PlotlyProbe"
JSON_FILE = "PlotlyProbe.json"
HTML_FILE = "PlotlyProbe.html"
HTML_DIV_ID = "PlotlyProbe"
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
BOX_BOUNDS_XYZ_UM = (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
BOX_N_POINTS = 8
BOX_N_CELLS = 12

#: Acceptance gates, set after the isolated 7.2.0 run on this machine
#: (see ``docs/integrations/plotly.md``). Every box coordinate is an
#: integer, so the JSON round-trip is exact and the independent
#: re-read volume and area are exact (observed errors 0.0). The 1e-9
#: gates sit far above float-printing precision while still rejecting
#: a wrong geometry, case, or install.
GATE_MAX_REL_BOX_ERROR = 1e-9
GATE_MAX_REL_REREAD_ERROR = 1e-9


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


class PlotlyInput(BaseModel):
    """Explicit inputs for the fixed visualization smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    plotly_version: str = Field(default=PLOTLY_VERSION, pattern=r"^7\.2\.0$")
    wheel_sha256: str = Field(default=PLOTLY_WHEEL_SHA256, min_length=64, max_length=64)
    git_pin: str = Field(default=PLOTLY_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    json_file: str = Field(default=JSON_FILE)
    html_file: str = Field(default=HTML_FILE)
    html_div_id: str = Field(default=HTML_DIV_ID)
    box_points: tuple[tuple[float, float, float], ...] = Field(default=BOX_POINTS)
    box_triangles: tuple[tuple[int, int, int], ...] = Field(default=BOX_TRIANGLES)
    box_bounds_um: tuple[float, float, float, float, float, float] = Field(default=BOX_BOUNDS_UM)
    box_volume_um3: float = Field(default=BOX_VOLUME_UM3, gt=0)
    box_area_um2: float = Field(default=BOX_AREA_UM2, gt=0)
    box_bounds_xyz_um: tuple[float, float, float, float, float, float] = Field(
        default=BOX_BOUNDS_XYZ_UM
    )
    box_n_points: int = Field(default=BOX_N_POINTS, gt=0)
    box_n_cells: int = Field(default=BOX_N_CELLS, gt=0)
    command: str = Field(
        default=(
            "PlotlyProbe: triangulated Box (0,0,0)-(60,50,10); "
            "volume/area/bounds/n_points/n_cells; go.Mesh3d figure + "
            "Plotly figure JSON 'PlotlyProbe.json' write + HTML "
            "'PlotlyProbe.html' (include_plotlyjs=False, div_id "
            "'PlotlyProbe') write; stdlib JSON re-read + stdlib HTML "
            "figure-data re-read"
        )
    )


class PlotlyRunAssessment(BaseModel):
    """Strict reading of a ``plotly_run.json`` produced by this adapter."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.plotly-viz-run\.v1$",
    )
    plotly_volume_um3: float = Field(gt=0)
    plotly_area_um2: float = Field(gt=0)
    plotly_bounds_um: tuple[float, float, float, float, float, float]
    plotly_n_points: int = Field(gt=0)
    plotly_n_cells: int = Field(gt=0)
    reread_json_volume_um3: float = Field(gt=0)
    reread_json_area_um2: float = Field(gt=0)
    reread_json_bounds_um: tuple[float, float, float, float, float, float]
    reread_json_n_points: int = Field(gt=0)
    reread_json_n_cells: int = Field(gt=0)
    reread_html_volume_um3: float = Field(gt=0)
    reread_html_area_um2: float = Field(gt=0)
    reread_html_bounds_um: tuple[float, float, float, float, float, float]
    reread_html_n_points: int = Field(gt=0)
    reread_html_n_cells: int = Field(gt=0)
    json_bytes: int = Field(gt=0)
    html_bytes: int = Field(gt=0)
    rel_plotly_volume_error: float = Field(ge=0)
    rel_plotly_area_error: float = Field(ge=0)
    rel_reread_json_volume_error: float = Field(ge=0)
    rel_reread_json_area_error: float = Field(ge=0)
    rel_reread_html_volume_error: float = Field(ge=0)
    rel_reread_html_area_error: float = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> PlotlyInput:
    """The one predeclared smoke case, from the module-level truth."""

    return PlotlyInput()


# --- Shared mesh math (stdlib only) ------------------------------------------


def _cross(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def mesh_volume_um3(
    points: list[tuple[float, float, float]],
    triangles: list[tuple[int, int, int]],
) -> float:
    """Closed-mesh volume by the divergence theorem (math.fsum)."""

    terms = [_dot(points[i], _cross(points[j], points[k])) for (i, j, k) in triangles]
    return abs(math.fsum(terms)) / 6.0


def mesh_area_um2(
    points: list[tuple[float, float, float]],
    triangles: list[tuple[int, int, int]],
) -> float:
    """Surface area as the sum of triangle cross-product areas."""

    terms = []
    for i, j, k in triangles:
        cross = _cross(_sub(points[j], points[i]), _sub(points[k], points[i]))
        terms.append(0.5 * math.sqrt(_dot(cross, cross)))
    return math.fsum(terms)


def mesh_bounds_um(
    points: list[tuple[float, float, float]],
) -> tuple[float, float, float, float, float, float]:
    """Bounding box (xmin, xmax, ymin, ymax, zmin, zmax) over points."""

    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    zs = [p[2] for p in points]
    return (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))


def mesh_sha(
    points: list[tuple[float, float, float]],
    triangles: list[tuple[int, int, int]],
) -> str:
    """Canonical hash of the parsed mesh (writer order excluded)."""

    parts = [f"{x:g},{y:g},{z:g}" for (x, y, z) in sorted(points)]
    parts.extend(",".join(str(v) for v in sorted(tri)) for tri in sorted(triangles))
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


# --- Plotly figure reading (stdlib only) -------------------------------------


def _mesh_from_trace(trace: Any) -> dict[str, Any]:
    """Points and triangles from one Plotly ``mesh3d`` trace dict.

    The trace must carry ``x`` / ``y`` / ``z`` coordinate lists of
    equal length and ``i`` / ``j`` / ``k`` index lists of equal
    length; every index must be in range and every cell a triangle
    (by construction of the ``i`` / ``j`` / ``k`` triples). Anything
    else is a hard failure, so a changed writer cannot silently pass.
    """

    if not isinstance(trace, dict):
        raise ValueError(f"plotly trace is not an object: {type(trace).__name__}")
    if trace.get("type") != "mesh3d":
        raise ValueError(f"plotly trace is not mesh3d: {trace.get('type')!r}")
    coords: list[list[float]] = []
    for key in ("x", "y", "z"):
        values = trace.get(key)
        if not isinstance(values, list) or not values:
            raise ValueError(f"plotly mesh3d trace has no {key} list")
        numbers: list[float] = []
        for value in values:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"plotly mesh3d {key} is not numeric: {value!r}")
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(f"plotly mesh3d {key} is not finite: {value!r}")
            numbers.append(number)
        coords.append(numbers)
    n_points = len(coords[0])
    if len(coords[1]) != n_points or len(coords[2]) != n_points:
        raise ValueError(
            "plotly mesh3d coordinate lists have unequal lengths: "
            f"{len(coords[0])} / {len(coords[1])} / {len(coords[2])}"
        )
    indices: list[list[int]] = []
    for key in ("i", "j", "k"):
        values = trace.get(key)
        if not isinstance(values, list) or not values:
            raise ValueError(f"plotly mesh3d trace has no {key} list")
        index_values: list[int] = []
        for value in values:
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"plotly mesh3d {key} is not an integer: {value!r}")
            index_values.append(value)
        indices.append(index_values)
    n_cells = len(indices[0])
    if len(indices[1]) != n_cells or len(indices[2]) != n_cells:
        raise ValueError(
            "plotly mesh3d index lists have unequal lengths: "
            f"{len(indices[0])} / {len(indices[1])} / {len(indices[2])}"
        )
    points = [(coords[0][n], coords[1][n], coords[2][n]) for n in range(n_points)]
    triangles: list[tuple[int, int, int]] = []
    for cell in range(n_cells):
        tri = (indices[0][cell], indices[1][cell], indices[2][cell])
        for index in tri:
            if index < 0 or index >= n_points:
                raise ValueError(f"plotly mesh index out of range: {index}")
        triangles.append(tri)
    return {"points": points, "triangles": triangles}


def _mesh_from_data(data: Any) -> dict[str, Any]:
    """Points and triangles from a Plotly figure ``data`` list.

    The first ``mesh3d`` trace is the probe mesh; a figure with no
    mesh3d trace is a hard failure.
    """

    if not isinstance(data, list) or not data:
        raise ValueError("plotly figure has no data list")
    for trace in data:
        if isinstance(trace, dict) and trace.get("type") == "mesh3d":
            return _mesh_from_trace(trace)
    raise ValueError("plotly figure has no mesh3d trace")


def parse_plotly_figure_json(text: str) -> dict[str, Any]:
    """Parse a Plotly figure JSON file (``fig.write_json`` output).

    The document must be a JSON object with a ``data`` list holding
    one ``mesh3d`` trace; the trace's ``x`` / ``y`` / ``z`` / ``i`` /
    ``j`` / ``k`` arrays yield the mesh. A truncated file raises
    ``json.JSONDecodeError`` (a ``ValueError``); a document of the
    wrong shape raises ``ValueError`` here.
    """

    document = json.loads(text)
    if not isinstance(document, dict):
        raise ValueError("plotly figure JSON is not an object")
    return _mesh_from_data(document.get("data"))


def _matching_bracket(text: str, start: int) -> int:
    """Index of the ``]`` matching the ``[`` at ``text[start]``.

    The scan respects JSON strings and backslash escapes, so a ``]``
    inside a string cannot close the array early. Unbalanced input
    is a hard failure.
    """

    depth = 0
    in_string = False
    escaped = False
    for pos in range(start, len(text)):
        char = text[pos]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                return pos
    raise ValueError("plotly HTML figure data array is not closed")


def _read_quoted_string(text: str, start: int) -> tuple[str, int]:
    """Read one JSON string starting at ``text[start] == '"'``.

    Returns the decoded string and the index just past its closing
    quote. Backslash escapes are decoded with ``json.loads`` on the
    raw slice, so the string is read exactly as JSON reads it.
    """

    if start >= len(text) or text[start] != '"':
        raise ValueError(f"expected a quoted string at offset {start}")
    pos = start + 1
    while pos < len(text):
        char = text[pos]
        if char == "\\":
            pos += 2
            continue
        if char == '"':
            return json.loads(text[start : pos + 1]), pos + 1
        pos += 1
    raise ValueError("unterminated string in plotly HTML")


def extract_plotly_html_figure_data(html: str) -> list[Any]:
    """Extract the figure ``data`` array from a Plotly HTML file.

    Section-driven, never a blind scan for numbers: the extraction
    anchors on the ``Plotly.newPlot(`` call, reads its first
    argument (the ``<div>`` id, which must be the probe's
    ``PlotlyProbe``), then brace-matches the data array that follows
    and parses it with ``json.loads``. A file without the call, with
    a different div id, or with an unparseable array is a hard
    failure.
    """

    marker = "Plotly.newPlot("
    call = html.find(marker)
    if call < 0:
        raise ValueError("plotly HTML has no Plotly.newPlot( call")
    pos = call + len(marker)
    while pos < len(html) and html[pos] in " \t\r\n":
        pos += 1
    div_id, pos = _read_quoted_string(html, pos)
    if div_id != HTML_DIV_ID:
        raise ValueError(f"plotly HTML div id is not {HTML_DIV_ID!r}: {div_id!r}")
    while pos < len(html) and html[pos] in " \t\r\n,":
        pos += 1
    if pos >= len(html) or html[pos] != "[":
        raise ValueError("plotly HTML has no figure data array after the div id")
    end = _matching_bracket(html, pos)
    data = json.loads(html[pos : end + 1])
    if not isinstance(data, list):
        raise ValueError("plotly HTML figure data is not a list")
    return data


def parse_plotly_html_figure(html: str) -> dict[str, Any]:
    """Parse a Plotly HTML file (``fig.write_html`` output).

    The figure ``data`` array is extracted from the
    ``Plotly.newPlot(`` call and the ``mesh3d`` trace in it yields
    the mesh, exactly as for the JSON file.
    """

    return _mesh_from_data(extract_plotly_html_figure_data(html))


# --- Gates + assessment ------------------------------------------------------


def gate_results(
    *,
    plotly_version: str,
    plotly_volume_um3: float,
    plotly_area_um2: float,
    plotly_bounds_um: tuple[float, float, float, float, float, float],
    plotly_n_points: int,
    plotly_n_cells: int,
    reread_json_volume_um3: float,
    reread_json_area_um2: float,
    reread_json_bounds_um: tuple[float, float, float, float, float, float],
    reread_json_n_points: int,
    reread_json_n_cells: int,
    reread_html_volume_um3: float,
    reread_html_area_um2: float,
    reread_html_bounds_um: tuple[float, float, float, float, float, float],
    reread_html_n_points: int,
    reread_html_n_cells: int,
    json_mesh_sha: str,
    html_mesh_sha: str,
    json_bytes: int,
    html_bytes: int,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    return {
        "plotly_version_is_7.2.0": plotly_version == PLOTLY_VERSION,
        "plotly_volume_within_1e-9": (
            rel_err(plotly_volume_um3, BOX_VOLUME_UM3) <= GATE_MAX_REL_BOX_ERROR
        ),
        "plotly_area_within_1e-9": (
            rel_err(plotly_area_um2, BOX_AREA_UM2) <= GATE_MAX_REL_BOX_ERROR
        ),
        "plotly_bounds_exact": plotly_bounds_um == BOX_BOUNDS_XYZ_UM,
        "plotly_n_points_is_8": plotly_n_points == BOX_N_POINTS,
        "plotly_n_cells_is_12": plotly_n_cells == BOX_N_CELLS,
        "reread_json_volume_within_1e-9": (
            rel_err(reread_json_volume_um3, BOX_VOLUME_UM3) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_json_area_within_1e-9": (
            rel_err(reread_json_area_um2, BOX_AREA_UM2) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_json_bounds_exact": reread_json_bounds_um == BOX_BOUNDS_XYZ_UM,
        "reread_json_n_points_is_8": reread_json_n_points == BOX_N_POINTS,
        "reread_json_n_cells_is_12": reread_json_n_cells == BOX_N_CELLS,
        "reread_json_matches_plotly_volume_within_1e-9": (
            rel_err(reread_json_volume_um3, plotly_volume_um3) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_json_matches_plotly_area_within_1e-9": (
            rel_err(reread_json_area_um2, plotly_area_um2) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_html_volume_within_1e-9": (
            rel_err(reread_html_volume_um3, BOX_VOLUME_UM3) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_html_area_within_1e-9": (
            rel_err(reread_html_area_um2, BOX_AREA_UM2) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_html_bounds_exact": reread_html_bounds_um == BOX_BOUNDS_XYZ_UM,
        "reread_html_n_points_is_8": reread_html_n_points == BOX_N_POINTS,
        "reread_html_n_cells_is_12": reread_html_n_cells == BOX_N_CELLS,
        "reread_html_matches_plotly_volume_within_1e-9": (
            rel_err(reread_html_volume_um3, plotly_volume_um3) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_html_matches_plotly_area_within_1e-9": (
            rel_err(reread_html_area_um2, plotly_area_um2) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_html_mesh_matches_json_mesh": json_mesh_sha == html_mesh_sha,
        "json_bytes_positive": json_bytes > 0,
        "html_bytes_positive": html_bytes > 0,
    }


def assess_plotly_run(run: dict[str, Any]) -> PlotlyRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded mesh, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag. Volumes and
    areas are recomputed from the recorded mesh with the same
    stdlib functions the adapter used.
    """

    try:
        mesh = run["mesh"]
        plotly_numbers = run["plotly"]
        results = run["results"]
        json_file = run["json"]
        html_file = run["html"]
        points = [(float(p[0]), float(p[1]), float(p[2])) for p in mesh["points"]]
        triangles = [(int(t[0]), int(t[1]), int(t[2])) for t in mesh["triangles"]]
        reread_volume = mesh_volume_um3(points, triangles)
        reread_area = mesh_area_um2(points, triangles)
        reread_bounds = mesh_bounds_um(points)
        reread_sha = mesh_sha(points, triangles)
        consistency = {
            "recorded_reread_json_volume_matches_recomputed": (
                rel_err(float(results["reread_json_volume_um3"]), reread_volume)
                <= GATE_MAX_REL_REREAD_ERROR
            ),
            "recorded_reread_json_area_matches_recomputed": (
                rel_err(float(results["reread_json_area_um2"]), reread_area)
                <= GATE_MAX_REL_REREAD_ERROR
            ),
            "recorded_reread_json_bounds_match_recomputed": (
                tuple(float(v) for v in results["reread_json_bounds_um"]) == reread_bounds
            ),
            "recorded_reread_html_volume_matches_recomputed": (
                rel_err(float(results["reread_html_volume_um3"]), reread_volume)
                <= GATE_MAX_REL_REREAD_ERROR
            ),
            "recorded_reread_html_area_matches_recomputed": (
                rel_err(float(results["reread_html_area_um2"]), reread_area)
                <= GATE_MAX_REL_REREAD_ERROR
            ),
            "recorded_reread_html_bounds_match_recomputed": (
                tuple(float(v) for v in results["reread_html_bounds_um"]) == reread_bounds
            ),
            "recorded_mesh_sha_matches_recomputed": (str(run["mesh_sha256"]) == reread_sha),
            "recorded_json_mesh_sha_matches_recomputed": (
                str(run["json_mesh_sha256"]) == reread_sha
            ),
            "recorded_html_mesh_sha_matches_recomputed": (
                str(run["html_mesh_sha256"]) == reread_sha
            ),
            "recorded_mesh_counts_match_parsed": (
                int(mesh["n_points"]) == len(points) and int(mesh["n_cells"]) == len(triangles)
            ),
            "recorded_json_sha_is_64_hex": (
                len(str(json_file["sha256"])) == 64
                and all(c in "0123456789abcdef" for c in str(json_file["sha256"]))
            ),
            "recorded_html_sha_is_64_hex": (
                len(str(html_file["sha256"])) == 64
                and all(c in "0123456789abcdef" for c in str(html_file["sha256"]))
            ),
            "recorded_json_bytes_positive": int(json_file["bytes"]) > 0,
            "recorded_html_bytes_positive": int(html_file["bytes"]) > 0,
        }
        gates = gate_results(
            plotly_version=str(run["plotly_version"]),
            plotly_volume_um3=float(plotly_numbers["volume_um3"]),
            plotly_area_um2=float(plotly_numbers["area_um2"]),
            plotly_bounds_um=_bounds_tuple(plotly_numbers["bounds_um"]),
            plotly_n_points=int(plotly_numbers["n_points"]),
            plotly_n_cells=int(plotly_numbers["n_cells"]),
            reread_json_volume_um3=reread_volume,
            reread_json_area_um2=reread_area,
            reread_json_bounds_um=reread_bounds,
            reread_json_n_points=len(points),
            reread_json_n_cells=len(triangles),
            reread_html_volume_um3=reread_volume,
            reread_html_area_um2=reread_area,
            reread_html_bounds_um=reread_bounds,
            reread_html_n_points=len(points),
            reread_html_n_cells=len(triangles),
            json_mesh_sha=str(run["json_mesh_sha256"]),
            html_mesh_sha=str(run["html_mesh_sha256"]),
            json_bytes=int(json_file["bytes"]),
            html_bytes=int(html_file["bytes"]),
        )
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and all(gates.values())
            and all(consistency.values())
        )
        return PlotlyRunAssessment(
            record_schema=run["schema"],
            plotly_volume_um3=float(plotly_numbers["volume_um3"]),
            plotly_area_um2=float(plotly_numbers["area_um2"]),
            plotly_bounds_um=_bounds_tuple(plotly_numbers["bounds_um"]),
            plotly_n_points=int(plotly_numbers["n_points"]),
            plotly_n_cells=int(plotly_numbers["n_cells"]),
            reread_json_volume_um3=reread_volume,
            reread_json_area_um2=reread_area,
            reread_json_bounds_um=reread_bounds,
            reread_json_n_points=len(points),
            reread_json_n_cells=len(triangles),
            reread_html_volume_um3=reread_volume,
            reread_html_area_um2=reread_area,
            reread_html_bounds_um=reread_bounds,
            reread_html_n_points=len(points),
            reread_html_n_cells=len(triangles),
            json_bytes=int(json_file["bytes"]),
            html_bytes=int(html_file["bytes"]),
            rel_plotly_volume_error=rel_err(float(plotly_numbers["volume_um3"]), BOX_VOLUME_UM3),
            rel_plotly_area_error=rel_err(float(plotly_numbers["area_um2"]), BOX_AREA_UM2),
            rel_reread_json_volume_error=rel_err(reread_volume, BOX_VOLUME_UM3),
            rel_reread_json_area_error=rel_err(reread_area, BOX_AREA_UM2),
            rel_reread_html_volume_error=rel_err(reread_volume, BOX_VOLUME_UM3),
            rel_reread_html_area_error=rel_err(reread_area, BOX_AREA_UM2),
            return_code=int(results["return_code"]),
            solver_success=bool(results["solver_success"]),
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"plotly run record is missing required fields: {exc}") from exc


def _bounds_tuple(bounds: Any) -> tuple[float, float, float, float, float, float]:
    if isinstance(bounds, (list, tuple)) and len(bounds) == 6:
        return (
            float(bounds[0]),
            float(bounds[1]),
            float(bounds[2]),
            float(bounds[3]),
            float(bounds[4]),
            float(bounds[5]),
        )
    raise ValueError(f"bounds are not a 6-tuple: {bounds!r}")


# --- Discovery + lazy import -------------------------------------------------


def _discovered_parent(explicit: str | None = None) -> Path | None:
    """Parent directory of the discovered ``plotly`` package, or None."""

    location = discover_plotly(explicit)
    if location is None:
        return None
    return Path(location).parent


def _import_selected(module_name: str, explicit: str | None = None) -> Any | None:
    """Import ``module_name`` from the installation discovery selected.

    The discovered location (explicit path, ``TEXTLAYOUT_PLOTLY``,
    or the ambient package) is moved to the front of ``sys.path``
    first, so version checks and execution use the same installation
    discovery selected -- merely inserting it when absent is not
    enough: when the selected parent is already on ``sys.path``
    behind another Plotly installation, the existing precedence
    would win and the wrong installation would be imported. When a
    *different* copy of the module is already loaded (its origin is
    not under the selected location), it -- and every cached
    submodule under it -- is evicted and re-imported from the
    selected one; selection means selection. When discovery is
    neutralised (``sys.modules`` holds ``None``), the import raises
    and None is returned.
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
            # Evict the cached module *and* its submodules: deleting
            # only ``plotly`` leaves ``plotly.*`` cached, so the
            # selected package's initializer would reuse the previous
            # installation's helpers while reporting the selected
            # package's version.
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


def _import_plotly(explicit: str | None = None) -> Any | None:
    """Import ``plotly`` from the installation discovery selected."""

    return _import_selected("plotly", explicit)


def plotly_version(explicit: str | None = None) -> str | None:
    """Installed ``plotly`` version from the discovered installation, or None.

    Plotly exposes ``__version__`` (``7.2.0``, read from distribution
    metadata), which is authoritative for the importable module; the
    distribution metadata is the fallback. The module must be
    discoverable first: distribution metadata alone must not report
    a version for a module that discovery has neutralised.
    """

    module = _import_plotly(explicit)
    if module is None:
        return None
    version = getattr(module, "__version__", None)
    if isinstance(version, str):
        return version
    try:
        return importlib.metadata.version("plotly")
    except importlib.metadata.PackageNotFoundError:
        return None


def discover_plotly(explicit: str | None = None) -> str | None:
    """Return the installed ``plotly`` package location, or None.

    Order: explicit path, ``TEXTLAYOUT_PLOTLY``, then the importable
    ``plotly`` package. Discovery never installs, downloads, or
    executes any Plotly workload beyond the version import.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(PLOTLY_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "__init__.py":
            return str(candidate.parent)
        if candidate.is_dir():
            if (candidate / "plotly" / "__init__.py").is_file():
                return str(candidate / "plotly")
            if (candidate / "__init__.py").is_file():
                return str(candidate)
    try:
        spec = importlib.util.find_spec("plotly")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def plotly_available(explicit: str | None = None) -> bool:
    """True only when the pinned Plotly 7.2.0 is present."""

    if discover_plotly(explicit) is None:
        return False
    return plotly_version(explicit) == PLOTLY_VERSION


def _distribution_version(name: str) -> str | None:
    """Installed distribution version, or None (informational only)."""

    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _trace_numbers(trace: Any) -> dict[str, Any]:
    """Volume/area/bounds/counts from a Plotly Mesh3d trace (stdlib math).

    ``trace`` is a ``plotly.graph_objects.Mesh3d`` (or a fake with
    the same shape): ``x`` / ``y`` / ``z`` yield the coordinates and
    ``i`` / ``j`` / ``k`` the triangle indices. Every cell must be
    a triangle.
    """

    try:
        xs = [float(v) for v in trace.x]
        ys = [float(v) for v in trace.y]
        zs = [float(v) for v in trace.z]
        index_i = [int(v) for v in trace.i]
        index_j = [int(v) for v in trace.j]
        index_k = [int(v) for v in trace.k]
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError(f"plotly trace has no mesh arrays: {exc}") from exc
    if not (len(xs) == len(ys) == len(zs)) or not xs:
        raise ValueError("plotly trace coordinate lists are empty or unequal")
    if not (len(index_i) == len(index_j) == len(index_k)) or not index_i:
        raise ValueError("plotly trace index lists are empty or unequal")
    points = [(xs[n], ys[n], zs[n]) for n in range(len(xs))]
    triangles: list[tuple[int, int, int]] = []
    for cell in range(len(index_i)):
        tri = (index_i[cell], index_j[cell], index_k[cell])
        for index in tri:
            if index < 0 or index >= len(points):
                raise ValueError(f"plotly mesh index out of range: {index}")
        triangles.append(tri)
    return {
        "volume_um3": mesh_volume_um3(points, triangles),
        "area_um2": mesh_area_um2(points, triangles),
        "bounds_um": list(mesh_bounds_um(points)),
        "n_points": len(points),
        "n_cells": len(triangles),
        "points": points,
        "triangles": triangles,
    }


# --- Evidence validation -----------------------------------------------------


def _validated_quantity_evidence(result: SimulationResult) -> QuantityEvidence | None:
    """Validate an executed result from its own data; never trust the cached flag.

    Returns the shared-contract :class:`QuantityEvidence` for the
    headline Plotly-figure triangulated-box volume when -- and only
    when -- the result's own numbers, recomputed against the analytic
    constants, pass *every* acceptance gate (volumes, areas, bounds,
    and point / cell counts for the Plotly figure, JSON re-read, and
    HTML re-read, plus the JSON/HTML mesh agreement) and the retained
    solver outputs exist, are non-empty, and re-validate by content:
    the retained run record is re-judged by :func:`assess_plotly_run`
    (which recomputes from the recorded mesh and never trusts the
    flag), the retained JSON file is re-parsed with the stdlib JSON
    parser and the retained HTML file with the stdlib HTML
    figure-data extractor, and their recomputed numbers must match
    the claimed numbers. A result whose artifacts were deleted,
    replaced with unrelated content, or whose quantities were
    tampered with, or whose ``all_gates_pass`` flag was forged
    returns None: the flag alone can never mint
    ``PHYSICS_VERIFIED``. The contract model's own validator is the
    last word: it re-enforces file existence, finite values, and
    error within tolerance structurally.
    """

    if result.solver != "plotly" or result.status != "executed":
        return None
    quantities = result.extracted_quantities
    if quantities.get("all_gates_pass") is not True:
        return None
    required = (
        "plotly_volume_um3",
        "plotly_area_um2",
        "reread_json_volume_um3",
        "reread_json_area_um2",
        "reread_html_volume_um3",
        "reread_html_area_um2",
    )
    values: dict[str, float] = {}
    for key in required:
        value = quantities.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        number = float(value)
        if not math.isfinite(number):
            return None
        values[key] = number
    # Recompute every gated error from the extracted numbers; the
    # stored ``rel_*`` fields are never trusted on their own.
    if rel_err(values["plotly_volume_um3"], BOX_VOLUME_UM3) > GATE_MAX_REL_BOX_ERROR:
        return None
    if rel_err(values["plotly_area_um2"], BOX_AREA_UM2) > GATE_MAX_REL_BOX_ERROR:
        return None
    if rel_err(values["reread_json_volume_um3"], BOX_VOLUME_UM3) > GATE_MAX_REL_REREAD_ERROR:
        return None
    if rel_err(values["reread_json_area_um2"], BOX_AREA_UM2) > GATE_MAX_REL_REREAD_ERROR:
        return None
    if rel_err(values["reread_html_volume_um3"], BOX_VOLUME_UM3) > GATE_MAX_REL_REREAD_ERROR:
        return None
    if rel_err(values["reread_html_area_um2"], BOX_AREA_UM2) > GATE_MAX_REL_REREAD_ERROR:
        return None
    # Bounds and counts are acceptance gates too: a result whose
    # bounds moved or whose mesh lost a point must not verify even
    # when its volumes and areas still read correctly.
    try:
        for key in (
            "plotly_bounds_um",
            "reread_json_bounds_um",
            "reread_html_bounds_um",
        ):
            if _bounds_tuple(quantities.get(key)) != BOX_BOUNDS_XYZ_UM:
                return None
        for key in (
            "plotly_n_points",
            "plotly_n_cells",
            "reread_json_n_points",
            "reread_json_n_cells",
            "reread_html_n_points",
            "reread_html_n_cells",
        ):
            count = quantities.get(key)
            if isinstance(count, bool) or not isinstance(count, int):
                return None
            expected = BOX_N_POINTS if "n_points" in key else BOX_N_CELLS
            if count != expected:
                return None
        json_bytes = quantities.get("json_bytes")
        html_bytes = quantities.get("html_bytes")
        json_sha = quantities.get("json_sha256")
        html_sha = quantities.get("html_sha256")
        json_mesh_sha = quantities.get("json_mesh_sha256")
        html_mesh_sha = quantities.get("html_mesh_sha256")
        if not isinstance(json_bytes, int) or isinstance(json_bytes, bool):
            return None
        if json_bytes <= 0:
            return None
        if not isinstance(html_bytes, int) or isinstance(html_bytes, bool):
            return None
        if html_bytes <= 0:
            return None
        if not isinstance(json_sha, str) or len(json_sha) != 64:
            return None
        if not isinstance(html_sha, str) or len(html_sha) != 64:
            return None
        if json_mesh_sha != html_mesh_sha:
            return None
    except (TypeError, ValueError):
        return None
    artifacts = result.artifacts
    output_files: list[str] = []
    for key in ("run", "json", "html"):
        path = artifacts.get(key)
        if not isinstance(path, str) or not path:
            return None
        output_files.append(path)
    try:
        # The retained run record must re-judge clean from its own
        # recorded mesh, and the retained JSON and HTML files must
        # re-parse to the claimed numbers and hashes: replacing a
        # file with unrelated (even valid, non-empty) content must
        # fail verification.
        run_record = json.loads(Path(output_files[0]).read_bytes())
        if not isinstance(run_record, dict):
            return None
        if not assess_plotly_run(run_record).all_gates_pass:
            return None
        json_parsed = parse_plotly_figure_json(Path(output_files[1]).read_text(encoding="utf-8"))
        json_points = json_parsed["points"]
        json_triangles = json_parsed["triangles"]
        if len(json_points) != BOX_N_POINTS or len(json_triangles) != BOX_N_CELLS:
            return None
        if mesh_bounds_um(json_points) != BOX_BOUNDS_XYZ_UM:
            return None
        if (
            rel_err(mesh_volume_um3(json_points, json_triangles), values["plotly_volume_um3"])
            > GATE_MAX_REL_REREAD_ERROR
        ):
            return None
        if (
            rel_err(mesh_area_um2(json_points, json_triangles), values["plotly_area_um2"])
            > GATE_MAX_REL_REREAD_ERROR
        ):
            return None
        if mesh_sha(json_points, json_triangles) != str(run_record.get("mesh_sha256")):
            return None
        if mesh_sha(json_points, json_triangles) != json_mesh_sha:
            return None
        html_parsed = parse_plotly_html_figure(Path(output_files[2]).read_text(encoding="utf-8"))
        html_points = html_parsed["points"]
        html_triangles = html_parsed["triangles"]
        if len(html_points) != BOX_N_POINTS or len(html_triangles) != BOX_N_CELLS:
            return None
        if mesh_bounds_um(html_points) != BOX_BOUNDS_XYZ_UM:
            return None
        if mesh_sha(html_points, html_triangles) != str(run_record.get("mesh_sha256")):
            return None
        if mesh_sha(html_points, html_triangles) != html_mesh_sha:
            return None
        json_bytes_data = Path(output_files[1]).read_bytes()
        html_bytes_data = Path(output_files[2]).read_bytes()
        if len(json_bytes_data) != json_bytes:
            return None
        if len(html_bytes_data) != html_bytes:
            return None
        if hashlib.sha256(json_bytes_data).hexdigest() != json_sha:
            return None
        if hashlib.sha256(html_bytes_data).hexdigest() != html_sha:
            return None
        return QuantityEvidence(
            quantity="plotly-figure triangulated-box volume vs predeclared 30000.0 um^3",
            target_value=BOX_VOLUME_UM3,
            target_unit="um^3",
            extracted_value=values["plotly_volume_um3"],
            extracted_unit="um^3",
            error_percent=rel_err(values["plotly_volume_um3"], BOX_VOLUME_UM3) * 100.0,
            tolerance_percent=GATE_MAX_REL_BOX_ERROR * 100.0,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"plotly {PLOTLY_VERSION}",
            parser="textlayout.solvers.plotly_adapter.PlotlyAdapter.parse",
            output_files=output_files,
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class PlotlyAdapter:
    """Fixed-probe Plotly adapter satisfying ``SolverAdapter``."""

    name: str = "plotly"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_plotly(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return plotly_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed visualization smoke-case input; no build is run here.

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
                solver="plotly",
                readiness_level=0,
                reason=f"plotly probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="plotly",
                readiness_level=0,
                reason=f"plotly probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / "plotly_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="plotly",
            readiness_level=2,
            reason="plotly visualization probe input prepared; no build run.",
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
        """Build the probe mesh with the Plotly figure, write, re-read, compare.

        ``executable`` is accepted for protocol conformance only: this
        adapter executes in-process (there is no separate solver
        binary; the clipper2 module adapter follows the same
        convention). The installation executed is the one
        :func:`discover_plotly` selects (explicit path,
        ``TEXTLAYOUT_PLOTLY``, or the ambient package), resolved
        through :func:`_import_plotly`, so an isolated install
        pointed at by the environment is actually the one that runs.
        """

        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="plotly",
                readiness_level=prepared.readiness_level,
                reason="Prepared plotly run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = PlotlyInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="plotly",
                readiness_level=prepared.readiness_level,
                reason=f"plotly probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="plotly",
                readiness_level=prepared.readiness_level,
                reason=("Plotly 7.2.0 is not installed; returning SKIPPED_SOLVER_ABSENT."),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # Static imports would make mypy resolve the optional
        # ``plotly`` package, which is not installed in every CI
        # configuration (it is no optional extra); importlib keeps
        # the discovery lazy and the adapter type-checkable. The
        # import resolves through discovery, so the selected
        # isolated installation is the one that runs (see
        # _import_plotly); it returns None instead of raising when
        # no installation is importable.
        plotly_module = _import_plotly()
        if plotly_module is None:
            return SimulationResult(
                status="skipped",
                solver="plotly",
                readiness_level=prepared.readiness_level,
                reason=(
                    "plotly is not importable (discovery selected no "
                    "installation); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        try:
            graph_objects = importlib.import_module("plotly.graph_objects")
        except ImportError as exc:
            return SimulationResult(
                status="skipped",
                solver="plotly",
                readiness_level=prepared.readiness_level,
                reason=(
                    "plotly.graph_objects is not importable "
                    f"({type(exc).__name__}); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            xs = [p[0] for p in inputs.box_points]
            ys = [p[1] for p in inputs.box_points]
            zs = [p[2] for p in inputs.box_points]
            index_i = [t[0] for t in inputs.box_triangles]
            index_j = [t[1] for t in inputs.box_triangles]
            index_k = [t[2] for t in inputs.box_triangles]
            figure = graph_objects.Figure(
                data=[
                    graph_objects.Mesh3d(
                        x=xs,
                        y=ys,
                        z=zs,
                        i=index_i,
                        j=index_j,
                        k=index_k,
                        color="rgb(51, 128, 204)",
                        opacity=0.9,
                    )
                ]
            )
            figure.update_layout(title=inputs.component_name)
            plotly_numbers = _trace_numbers(figure.data[0])
            # The div id is pinned: write_html defaults it to a
            # random UUID, which would make repeat HTML bytes differ.
            # With the id pinned, both files are byte-deterministic.
            json_path = out / inputs.json_file
            figure.write_json(str(json_path))
            require_artifact(json_path, "plotly probe figure (JSON)")
            html_path = out / inputs.html_file
            figure.write_html(
                str(html_path),
                include_plotlyjs=False,
                div_id=inputs.html_div_id,
            )
            require_artifact(html_path, "plotly probe figure (HTML)")
            json_bytes = json_path.read_bytes()
            json_text = json_bytes.decode("utf-8")
            json_sha = hashlib.sha256(json_bytes).hexdigest()
            html_bytes = html_path.read_bytes()
            html_text = html_bytes.decode("utf-8")
            html_sha = hashlib.sha256(html_bytes).hexdigest()
            # Independent stdlib re-reads of the files just written.
            json_parsed = parse_plotly_figure_json(json_text)
            json_points = json_parsed["points"]
            json_triangles = json_parsed["triangles"]
            reread_json_volume = mesh_volume_um3(json_points, json_triangles)
            reread_json_area = mesh_area_um2(json_points, json_triangles)
            reread_json_bounds = mesh_bounds_um(json_points)
            json_mesh_sha = mesh_sha(json_points, json_triangles)
            html_parsed = parse_plotly_html_figure(html_text)
            html_points = html_parsed["points"]
            html_triangles = html_parsed["triangles"]
            reread_html_volume = mesh_volume_um3(html_points, html_triangles)
            reread_html_area = mesh_area_um2(html_points, html_triangles)
            reread_html_bounds = mesh_bounds_um(html_points)
            html_mesh_sha = mesh_sha(html_points, html_triangles)
            gates = gate_results(
                plotly_version=plotly_version() or "",
                plotly_volume_um3=float(plotly_numbers["volume_um3"]),
                plotly_area_um2=float(plotly_numbers["area_um2"]),
                plotly_bounds_um=_bounds_tuple(plotly_numbers["bounds_um"]),
                plotly_n_points=int(plotly_numbers["n_points"]),
                plotly_n_cells=int(plotly_numbers["n_cells"]),
                reread_json_volume_um3=reread_json_volume,
                reread_json_area_um2=reread_json_area,
                reread_json_bounds_um=reread_json_bounds,
                reread_json_n_points=len(json_points),
                reread_json_n_cells=len(json_triangles),
                reread_html_volume_um3=reread_html_volume,
                reread_html_area_um2=reread_html_area,
                reread_html_bounds_um=reread_html_bounds,
                reread_html_n_points=len(html_points),
                reread_html_n_cells=len(html_triangles),
                json_mesh_sha=json_mesh_sha,
                html_mesh_sha=html_mesh_sha,
                json_bytes=len(json_bytes),
                html_bytes=len(html_bytes),
            )
            record: dict[str, Any] = {
                "schema": "textlayout.plotly-viz-run.v1",
                "engine": (
                    "Plotly 7.2.0 PlotlyProbe: triangulated Box "
                    "(0,0,0)-(60,50,10); volume/area/bounds/n_points/n_cells; "
                    "go.Mesh3d figure + Plotly figure JSON 'PlotlyProbe.json' "
                    "write + HTML 'PlotlyProbe.html' (include_plotlyjs=False, "
                    "div_id 'PlotlyProbe') write; stdlib JSON re-read + "
                    "stdlib HTML figure-data re-read"
                ),
                "producer": ("textlayout.solvers.plotly_adapter.PlotlyAdapter.execute"),
                "plotly_version": PLOTLY_VERSION,
                "narwhals_version": _distribution_version("narwhals"),
                "packaging_version": _distribution_version("packaging"),
                "wheel_sha256": PLOTLY_WHEEL_SHA256,
                "git_pin": PLOTLY_PIN,
                "component_name": inputs.component_name,
                "json_file": inputs.json_file,
                "json_sha256": json_sha,
                "json_bytes": len(json_bytes),
                "html_file": inputs.html_file,
                "html_sha256": html_sha,
                "html_bytes": len(html_bytes),
                "html_div_id": inputs.html_div_id,
                "json": {
                    "bytes": len(json_bytes),
                    "sha256": json_sha,
                },
                "html": {
                    "bytes": len(html_bytes),
                    "sha256": html_sha,
                    "div_id": inputs.html_div_id,
                },
                "mesh": {
                    "n_points": len(json_points),
                    "n_cells": len(json_triangles),
                    "points": [list(p) for p in json_points],
                    "triangles": [list(t) for t in json_triangles],
                },
                "mesh_sha256": json_mesh_sha,
                "json_mesh_sha256": json_mesh_sha,
                "html_mesh_sha256": html_mesh_sha,
                "plotly": {
                    "volume_um3": float(plotly_numbers["volume_um3"]),
                    "area_um2": float(plotly_numbers["area_um2"]),
                    "bounds_um": list(plotly_numbers["bounds_um"]),
                    "n_points": int(plotly_numbers["n_points"]),
                    "n_cells": int(plotly_numbers["n_cells"]),
                },
                "reread_json": {
                    "volume_um3": reread_json_volume,
                    "area_um2": reread_json_area,
                    "bounds_um": list(reread_json_bounds),
                    "n_points": len(json_points),
                    "n_cells": len(json_triangles),
                },
                "reread_html": {
                    "volume_um3": reread_html_volume,
                    "area_um2": reread_html_area,
                    "bounds_um": list(reread_html_bounds),
                    "n_points": len(html_points),
                    "n_cells": len(html_triangles),
                },
                "results": {
                    "plotly_volume_um3": float(plotly_numbers["volume_um3"]),
                    "plotly_area_um2": float(plotly_numbers["area_um2"]),
                    "plotly_bounds_um": list(plotly_numbers["bounds_um"]),
                    "plotly_n_points": int(plotly_numbers["n_points"]),
                    "plotly_n_cells": int(plotly_numbers["n_cells"]),
                    "reread_json_volume_um3": reread_json_volume,
                    "reread_json_area_um2": reread_json_area,
                    "reread_json_bounds_um": list(reread_json_bounds),
                    "reread_json_n_points": len(json_points),
                    "reread_json_n_cells": len(json_triangles),
                    "reread_html_volume_um3": reread_html_volume,
                    "reread_html_area_um2": reread_html_area,
                    "reread_html_bounds_um": list(reread_html_bounds),
                    "reread_html_n_points": len(html_points),
                    "reread_html_n_cells": len(html_triangles),
                    "json_bytes": len(json_bytes),
                    "json_sha256": json_sha,
                    "html_bytes": len(html_bytes),
                    "html_sha256": html_sha,
                    "json_mesh_sha256": json_mesh_sha,
                    "html_mesh_sha256": html_mesh_sha,
                    "rel_plotly_volume_error": rel_err(
                        float(plotly_numbers["volume_um3"]), BOX_VOLUME_UM3
                    ),
                    "rel_plotly_area_error": rel_err(
                        float(plotly_numbers["area_um2"]), BOX_AREA_UM2
                    ),
                    "rel_reread_json_volume_error": rel_err(reread_json_volume, BOX_VOLUME_UM3),
                    "rel_reread_json_area_error": rel_err(reread_json_area, BOX_AREA_UM2),
                    "rel_reread_html_volume_error": rel_err(reread_html_volume, BOX_VOLUME_UM3),
                    "rel_reread_html_area_error": rel_err(reread_html_area, BOX_AREA_UM2),
                    "return_code": 0,
                    "solver_success": True,
                    "runtime_seconds": time.perf_counter() - started,
                },
                "gates": {
                    "max_rel_box_error": GATE_MAX_REL_BOX_ERROR,
                    "max_rel_reread_error": GATE_MAX_REL_REREAD_ERROR,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    "plotly_smoke_input.json": hashlib.sha256(
                        Path(artifacts["input"]).read_bytes()
                    ).hexdigest(),
                },
                "output_file_hashes": {
                    inputs.json_file: json_sha,
                    inputs.html_file: html_sha,
                },
            }
            run_path = out / "plotly_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "plotly run record")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="plotly",
                readiness_level=prepared.readiness_level,
                reason=f"plotly visualization probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "plotly_volume_um3": float(plotly_numbers["volume_um3"]),
            "plotly_area_um2": float(plotly_numbers["area_um2"]),
            "plotly_bounds_um": list(plotly_numbers["bounds_um"]),
            "plotly_n_points": int(plotly_numbers["n_points"]),
            "plotly_n_cells": int(plotly_numbers["n_cells"]),
            "reread_json_volume_um3": reread_json_volume,
            "reread_json_area_um2": reread_json_area,
            "reread_json_bounds_um": list(reread_json_bounds),
            "reread_json_n_points": len(json_points),
            "reread_json_n_cells": len(json_triangles),
            "reread_html_volume_um3": reread_html_volume,
            "reread_html_area_um2": reread_html_area,
            "reread_html_bounds_um": list(reread_html_bounds),
            "reread_html_n_points": len(html_points),
            "reread_html_n_cells": len(html_triangles),
            "json_bytes": len(json_bytes),
            "json_sha256": json_sha,
            "html_bytes": len(html_bytes),
            "html_sha256": html_sha,
            "json_mesh_sha256": json_mesh_sha,
            "html_mesh_sha256": html_mesh_sha,
            "rel_plotly_volume_error": rel_err(float(plotly_numbers["volume_um3"]), BOX_VOLUME_UM3),
            "rel_plotly_area_error": rel_err(float(plotly_numbers["area_um2"]), BOX_AREA_UM2),
            "rel_reread_json_volume_error": rel_err(reread_json_volume, BOX_VOLUME_UM3),
            "rel_reread_json_area_error": rel_err(reread_json_area, BOX_AREA_UM2),
            "rel_reread_html_volume_error": rel_err(reread_html_volume, BOX_VOLUME_UM3),
            "rel_reread_html_area_error": rel_err(reread_html_area, BOX_AREA_UM2),
            "all_gates_pass": all_pass,
            "plotly_version": PLOTLY_VERSION,
            "wheel_sha256": PLOTLY_WHEEL_SHA256,
            "git_pin": PLOTLY_PIN,
        }
        artifacts.update(
            {
                "run": str(out / "plotly_run.json"),
                "json": str(out / inputs.json_file),
                "html": str(out / inputs.html_file),
            }
        )
        return SimulationResult(
            status="executed",
            solver="plotly",
            readiness_level=4 if all_pass else 3,
            reason=(
                "Plotly 7.2.0 visualization probe executed; independently "
                "re-read volumes, areas, and bounds agree with the "
                "predeclared geometry within the gates, and with the "
                "Plotly figure's own trace numbers; the JSON and HTML "
                "serializations re-parse to the identical mesh."
                if all_pass
                else "Plotly 7.2.0 visualization probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                float(plotly_numbers["volume_um3"]),
                BOX_VOLUME_UM3,
                GATE_MAX_REL_BOX_ERROR * 100.0,
                "plotly-figure triangulated-box volume vs predeclared 30000.0 um^3",
            ),
            warnings=(
                "Fixed visualization probe only; other trace types, "
                "subplots, animations, widgets, Dash, plotly.express, "
                "templates beyond the default, and static-image export "
                "via Kaleido are out of scope -- see "
                "docs/integrations/plotly.md.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"plotly {PLOTLY_VERSION}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> PlotlyRunAssessment:
        """Read a ``plotly_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "plotly_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"plotly run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("plotly run record is not a JSON object")
        return assess_plotly_run(record)

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result re-validates from its own data.

        The cached ``all_gates_pass`` flag is necessary but never
        sufficient: the numbers are recomputed against the analytic
        constants, and the retained run record, JSON file, and HTML
        file must exist and be non-empty (see
        :func:`_validated_quantity_evidence`).
        """

        return _validated_quantity_evidence(result) is not None

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the Plotly 7.2.0 visualization probe
        (one triangulated 60 x 50 x 10 um box) builds the box through
        the ``go.Mesh3d`` figure, writes a Plotly figure JSON file
        and an HTML file whose independently re-read volumes, areas,
        and bounds agree with the predeclared geometry and with the
        Plotly figure's own trace numbers within the stated gates,
        and whose meshes agree with each other. No other-trace-type,
        subplot, animation, widget, Dash, plotly.express, template,
        static-image-export, or full-toolkit claim is implied.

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
            "schema": "textlayout.plotly-adapter-evidence.v1",
            "solver": "plotly",
            "required_plotly_version": PLOTLY_VERSION,
            "plotly_version": PLOTLY_VERSION,
            "wheel_sha256": PLOTLY_WHEEL_SHA256,
            "source_pin": PLOTLY_PIN,
            "quantity": "plotly-figure triangulated-box volume vs the "
            "predeclared 30000.0 um^3, with per-read volume, area, bounds, "
            "point/cell counts independently re-read from the Plotly figure "
            "JSON file and from the HTML file, plus the Plotly figure's own "
            "trace numbers and the JSON/HTML mesh agreement",
            "gates": {
                "max_rel_box_error": GATE_MAX_REL_BOX_ERROR,
                "max_rel_reread_error": GATE_MAX_REL_REREAD_ERROR,
            },
            "quantity_evidence": quantity_evidence,
            "status": status,
        }
