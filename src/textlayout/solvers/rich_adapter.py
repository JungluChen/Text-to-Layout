"""Typed Rich adapter: terminal-rendering probe (table + panel, text re-read).

Rich (``github.com/Textualize/rich``) is the MIT-licensed Python
library for rich text and beautiful formatting in the terminal. In
Text-to-Layout it is the terminal-rendering counterpart of the
mesh-measure probe (#091 PyVista), the mesh-I/O probe (#092
Meshio), the 3D pipeline probe (#093 Mayavi), and the figure probe
(#095 Plotly): a layout block is a 3D solid, and this adapter
drives Rich itself -- ``rich.table.Table`` renders the box's
measured quantities as a table and ``rich.panel.Panel`` renders
the component summary, the rendered text is captured with a
recorded ``rich.console.Console`` (fixed width, no color) and
written as ``RichProbe.txt``, and the file is re-read with a
stdlib-only parser that anchors on the table title and the row
labels and parses the numbers back out of the rendered rows.

The bounded scope is the one deterministic surface that can be
executed headless on this machine and checked against predeclared
truth with an independent re-read: one triangulated 60 x 50 x 10 um
box (8 points, 12 triangles), the table's rendered numbers, and
the text re-read numbers for volume, surface area, bounds, point
count, and cell count, recomputed by the divergence theorem and
triangle cross products. Every number is compared against the
analytic first-principles value (box 30000.0 um^3 / 8200.0 um^2)
with the gates stated below.

Four Rich behaviours are recorded, not hidden. First, Rich
computes no mesh volume or area itself: the "rich reported"
numbers are stdlib mesh math applied to the fixed box mesh; the
verification value is that Rich renders the quantities into a
table and a panel whose text re-parses to the identical numbers.
Second, Rich 15.0.0 defines no ``rich.__version__`` attribute
(the installed 15.0.0 ``__init__.py`` has no such name), so the
adapter reads the version from distribution metadata
(``importlib.metadata.version("rich")``) and validates that the
distribution it read belongs to the installation discovery
selected -- a metadata version from another installation is
rejected, not trusted. Third, the render is byte-deterministic
across runs: the console is created with a fixed width of 80, no
color system, and a ``StringIO`` file (so nothing is written to
the real stdout), and the repeat run reproduces the text file
byte-for-byte. Fourth, Rich is already in the repository's
``viz`` optional extra and is locked in ``uv.lock`` at 15.0.0,
so -- unlike the Plotly live test, which skips in CI -- the Rich
live test runs in CI from the lockfile (``uv sync --frozen --dev
--all-extras``); the isolated install in the manifest is the
reproducible on-demand install. No other Rich surface (other
renderables, Markdown, syntax highlighting, progress bars, live
displays, prompts, logging handlers, the ``rich.print`` global
console, Jupyter integration, or any full-toolkit claim) is
covered.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import importlib.util
import io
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

RICH_SOURCE = "https://github.com/Textualize/rich"
#: Pinned Rich: 15.0.0, the latest release at review time (GitHub
#: release v15.0.0, published 2026-04-12; the tag points directly at
#: this commit). Rich is in the ``viz`` optional extra in
#: ``pyproject.toml`` and is locked in ``uv.lock`` at 15.0.0, so the
#: live test runs in CI from the lockfile; the isolated install is
#: the reproducible on-demand install (see docs/integrations/rich.md).
RICH_VERSION = "15.0.0"
#: GitHub tag ``v15.0.0`` (tagged 2026-04-12) points directly at this
#: commit (annotated tag).
RICH_PIN = "6ac483cbea39cab124dfd3483bba70ffafb71050"
#: PyPI wheel ``rich-15.0.0-py3-none-any.whl`` (310,654 bytes), the
#: pinned install artifact. Rich publishes a universal wheel, so
#: the wheel -- not the sdist -- is the pinned artifact.
RICH_WHEEL = "rich-15.0.0-py3-none-any.whl"
RICH_WHEEL_SHA256 = "33bd4ef74232fb73fe9279a257718407f169c09b78a87ad3d296f548e27de0bb"
#: PyPI sdist ``rich-15.0.0.tar.gz`` (230,680 bytes), recorded for
#: completeness.
RICH_SDIST_SHA256 = "edd07a4824c6b40189fb7ac9bc4c52536e9780fbbfbddf6f1e2502c31b068c36"
#: Codeload tarball of the pinned tag (15,088,001 bytes), recorded for
#: completeness; the install uses the PyPI wheel, not this tarball.
RICH_TARBALL_SHA256 = "5e79a8738b4e4e552291253c69e32c695de38f24400b137b119d54385234526a"
RICH_LICENSE = "MIT"
#: Markdown-it-py resolved by pip for ``rich==15.0.0``: 4.3.0, the
#: latest release at install time. Recorded, not gated.
MARKDOWN_IT_VERSION = "4.3.0"
#: Pygments resolved by pip for ``rich==15.0.0``: 2.21.0, the latest
#: release at install time. Recorded, not gated.
PYGMENTS_VERSION = "2.21.0"
#: Mdurl resolved by pip for ``rich==15.0.0``: 0.1.2, the latest
#: release at install time. Recorded, not gated.
MDURL_VERSION = "0.1.2"
RICH_ENV_VAR = "TEXTLAYOUT_RICH"
RICH_CACHE_DIRNAME = "textlayout-rich"

#: Fixed smoke case: the box is the 60 x 50 x 10 um rectangular prism
#: (0, 0, 0)-(60, 50, 10), triangulated (12 triangles, 8 points).
COMPONENT_NAME = "RichProbe"
TEXT_FILE = "RichProbe.txt"
CONSOLE_WIDTH = 80
PANEL_SUMMARY = "Box (0, 0, 0)–(60, 50, 10) µm; 8 points, 12 triangles"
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
#: Row labels of the rendered table, in render order.
TABLE_LABELS: tuple[str, ...] = (
    "Volume (µm³)",
    "Area (µm²)",
    "Bounds (µm)",
    "Points",
    "Cells",
)

#: Acceptance gates, set after the isolated 15.0.0 run on this machine
#: (see ``docs/integrations/rich.md``). Every rendered number is
#: formatted to one decimal, so the re-read volume and area are exact
#: (observed errors 0.0). The 1e-9 gates sit far above float-printing
#: precision while still rejecting a wrong geometry, case, or install.
GATE_MAX_REL_BOX_ERROR = 1e-9
GATE_MAX_REL_REREAD_ERROR = 1e-9


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


class RichInput(BaseModel):
    """Explicit inputs for the fixed terminal-rendering smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    rich_version: str = Field(default=RICH_VERSION, pattern=r"^15\.0\.0$")
    wheel_sha256: str = Field(default=RICH_WHEEL_SHA256, min_length=64, max_length=64)
    git_pin: str = Field(default=RICH_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    text_file: str = Field(default=TEXT_FILE)
    console_width: int = Field(default=CONSOLE_WIDTH, gt=0)
    panel_summary: str = Field(default=PANEL_SUMMARY)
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
            "RichProbe: triangulated Box (0,0,0)-(60,50,10); "
            "volume/area/bounds/n_points/n_cells; rich.table.Table "
            "+ rich.panel.Panel render (Console width 80, no color) "
            "+ 'RichProbe.txt' write; stdlib text re-read"
        )
    )


class RichRunAssessment(BaseModel):
    """Strict reading of a ``rich_run.json`` produced by this adapter."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.rich-viz-run\.v1$",
    )
    rich_volume_um3: float = Field(gt=0)
    rich_area_um2: float = Field(gt=0)
    rich_bounds_um: tuple[float, float, float, float, float, float]
    rich_n_points: int = Field(gt=0)
    rich_n_cells: int = Field(gt=0)
    reread_text_volume_um3: float = Field(gt=0)
    reread_text_area_um2: float = Field(gt=0)
    reread_text_bounds_um: tuple[float, float, float, float, float, float]
    reread_text_n_points: int = Field(gt=0)
    reread_text_n_cells: int = Field(gt=0)
    text_bytes: int = Field(gt=0)
    text_lines: int = Field(gt=0)
    rel_rich_volume_error: float = Field(ge=0)
    rel_rich_area_error: float = Field(ge=0)
    rel_reread_text_volume_error: float = Field(ge=0)
    rel_reread_text_area_error: float = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> RichInput:
    """The one predeclared smoke case, from the module-level truth."""

    return RichInput()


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


# --- Rich text reading (stdlib only) -----------------------------------------


def _parse_bounds_cell(cell: str) -> tuple[float, float, float, float, float, float]:
    """Parse a bounds cell ``(0.0, 60.0, 0.0, 50.0, 0.0, 10.0)``."""

    text = cell.strip()
    if not (text.startswith("(") and text.endswith(")")):
        raise ValueError(f"rich table bounds cell is not parenthesised: {cell!r}")
    parts = [part.strip() for part in text[1:-1].split(",")]
    if len(parts) != 6:
        raise ValueError(f"rich table bounds cell has {len(parts)} numbers, not 6: {cell!r}")
    try:
        values = tuple(float(part) for part in parts)
    except ValueError as exc:
        raise ValueError(f"rich table bounds cell is not numeric: {cell!r}") from exc
    if not all(math.isfinite(value) for value in values):
        raise ValueError(f"rich table bounds cell is not finite: {cell!r}")
    return (values[0], values[1], values[2], values[3], values[4], values[5])


def parse_rich_text(text: str) -> dict[str, Any]:
    """Parse a ``RichProbe.txt`` render (``Console.export_text`` output).

    Section-driven, never a blind scan for numbers: the table title
    line must read ``RichProbe`` on its own, the table rows are
    found by splitting on the ``│`` cell separators and matching
    the first cell against the five predeclared row labels, and
    the panel is found by its summary line. A file with no title,
    a missing or extra row, a non-numeric value, or a missing panel
    summary is a hard failure.
    """

    lines = text.splitlines()
    if not lines:
        raise ValueError("rich text is empty")
    title_present = any(line.strip() == COMPONENT_NAME for line in lines)
    if not title_present:
        raise ValueError("rich text has no RichProbe table title line")
    rows: dict[str, str] = {}
    for line in lines:
        if "│" not in line:
            continue
        cells = [cell.strip() for cell in line.split("│")]
        # cells[0] is "" (before the first separator); cells[1] is
        # the label column, cells[2] the value column.
        if len(cells) < 3:
            continue
        label, value = cells[1], cells[2]
        if label in TABLE_LABELS:
            if label in rows:
                raise ValueError(f"rich text repeats table row: {label!r}")
            rows[label] = value
    if len(rows) != len(TABLE_LABELS):
        missing = [label for label in TABLE_LABELS if label not in rows]
        raise ValueError(f"rich text is missing table rows: {missing}")
    if "Quantity" in rows or "Value" in rows:
        raise ValueError("rich text table header parsed as a data row")
    try:
        volume = float(rows["Volume (µm³)"])
        area = float(rows["Area (µm²)"])
        n_points = int(rows["Points"])
        n_cells = int(rows["Cells"])
    except ValueError as exc:
        raise ValueError(f"rich table value is not numeric: {exc}") from exc
    if not math.isfinite(volume) or not math.isfinite(area):
        raise ValueError("rich table volume/area is not finite")
    bounds = _parse_bounds_cell(rows["Bounds (µm)"])
    panel_present = any(PANEL_SUMMARY in line for line in lines)
    if not panel_present:
        raise ValueError("rich text has no RichProbe panel summary line")
    return {
        "volume_um3": volume,
        "area_um2": area,
        "bounds_um": bounds,
        "n_points": n_points,
        "n_cells": n_cells,
        "title_present": title_present,
        "panel_present": panel_present,
        "panel_summary_present": panel_present,
        "row_count": len(rows),
    }


# --- Gates + assessment ------------------------------------------------------


def gate_results(
    *,
    rich_version: str,
    rich_volume_um3: float,
    rich_area_um2: float,
    rich_bounds_um: tuple[float, float, float, float, float, float],
    rich_n_points: int,
    rich_n_cells: int,
    reread_text_volume_um3: float,
    reread_text_area_um2: float,
    reread_text_bounds_um: tuple[float, float, float, float, float, float],
    reread_text_n_points: int,
    reread_text_n_cells: int,
    reread_text_title_present: bool,
    reread_text_panel_present: bool,
    reread_text_panel_summary_present: bool,
    reread_text_row_count: int,
    text_bytes: int,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    return {
        "rich_version_is_15.0.0": rich_version == RICH_VERSION,
        "rich_volume_within_1e-9": (
            rel_err(rich_volume_um3, BOX_VOLUME_UM3) <= GATE_MAX_REL_BOX_ERROR
        ),
        "rich_area_within_1e-9": (rel_err(rich_area_um2, BOX_AREA_UM2) <= GATE_MAX_REL_BOX_ERROR),
        "rich_bounds_exact": rich_bounds_um == BOX_BOUNDS_XYZ_UM,
        "rich_n_points_is_8": rich_n_points == BOX_N_POINTS,
        "rich_n_cells_is_12": rich_n_cells == BOX_N_CELLS,
        "reread_text_volume_within_1e-9": (
            rel_err(reread_text_volume_um3, BOX_VOLUME_UM3) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_text_area_within_1e-9": (
            rel_err(reread_text_area_um2, BOX_AREA_UM2) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_text_bounds_exact": reread_text_bounds_um == BOX_BOUNDS_XYZ_UM,
        "reread_text_n_points_is_8": reread_text_n_points == BOX_N_POINTS,
        "reread_text_n_cells_is_12": reread_text_n_cells == BOX_N_CELLS,
        "reread_text_matches_rich_volume_within_1e-9": (
            rel_err(reread_text_volume_um3, rich_volume_um3) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_text_matches_rich_area_within_1e-9": (
            rel_err(reread_text_area_um2, rich_area_um2) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_text_title_is_RichProbe": reread_text_title_present,
        "reread_text_panel_present": reread_text_panel_present,
        "reread_text_panel_summary_matches": reread_text_panel_summary_present,
        "reread_text_row_count_is_5": reread_text_row_count == len(TABLE_LABELS),
        "text_bytes_positive": text_bytes > 0,
    }


def assess_rich_run(run: dict[str, Any]) -> RichRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded mesh, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag. Volumes and
    areas are recomputed from the recorded mesh with the same
    stdlib functions the adapter used. The readback point/cell
    counts are the exception to recomputation: they are claims
    about the text, so the gates judge the *recorded* values and
    the consistency checks require them to match the recomputed
    mesh counts -- substituting the mesh counts into the gates
    would certify a record whose recorded readback counts fail.
    """

    try:
        mesh = run["mesh"]
        rich_numbers = run["rich"]
        results = run["results"]
        text_file = run["text"]
        points = [(float(p[0]), float(p[1]), float(p[2])) for p in mesh["points"]]
        triangles = [(int(t[0]), int(t[1]), int(t[2])) for t in mesh["triangles"]]
        reread_volume = mesh_volume_um3(points, triangles)
        reread_area = mesh_area_um2(points, triangles)
        reread_bounds = mesh_bounds_um(points)
        reread_sha = mesh_sha(points, triangles)
        consistency = {
            "recorded_reread_text_volume_matches_recomputed": (
                rel_err(float(results["reread_text_volume_um3"]), reread_volume)
                <= GATE_MAX_REL_REREAD_ERROR
            ),
            "recorded_reread_text_area_matches_recomputed": (
                rel_err(float(results["reread_text_area_um2"]), reread_area)
                <= GATE_MAX_REL_REREAD_ERROR
            ),
            "recorded_reread_text_bounds_match_recomputed": (
                tuple(float(v) for v in results["reread_text_bounds_um"]) == reread_bounds
            ),
            # The readback counts are claims about the text, like the
            # readback volumes above: they must match the recomputed
            # mesh counts, and the gates below judge the *recorded*
            # values -- passing the recomputed mesh counts to the
            # text gates instead would certify a record whose
            # recorded readback counts explicitly fail.
            "recorded_reread_text_n_points_match_recomputed": (
                int(results["reread_text_n_points"]) == len(points)
            ),
            "recorded_reread_text_n_cells_match_recomputed": (
                int(results["reread_text_n_cells"]) == len(triangles)
            ),
            "recorded_mesh_sha_matches_recomputed": (str(run["mesh_sha256"]) == reread_sha),
            "recorded_text_mesh_sha_matches_recomputed": (
                str(run["text_mesh_sha256"]) == reread_sha
            ),
            "recorded_mesh_counts_match_parsed": (
                int(mesh["n_points"]) == len(points) and int(mesh["n_cells"]) == len(triangles)
            ),
            "recorded_text_sha_is_64_hex": (
                len(str(text_file["sha256"])) == 64
                and all(c in "0123456789abcdef" for c in str(text_file["sha256"]))
            ),
            "recorded_text_bytes_positive": int(text_file["bytes"]) > 0,
            "recorded_text_lines_positive": int(text_file["lines"]) > 0,
            "recorded_title_present": bool(results["reread_text_title_present"]) is True,
            "recorded_panel_present": bool(results["reread_text_panel_present"]) is True,
        }
        gates = gate_results(
            rich_version=str(run["rich_version"]),
            rich_volume_um3=float(rich_numbers["volume_um3"]),
            rich_area_um2=float(rich_numbers["area_um2"]),
            rich_bounds_um=_bounds_tuple(rich_numbers["bounds_um"]),
            rich_n_points=int(rich_numbers["n_points"]),
            rich_n_cells=int(rich_numbers["n_cells"]),
            reread_text_volume_um3=reread_volume,
            reread_text_area_um2=reread_area,
            reread_text_bounds_um=reread_bounds,
            reread_text_n_points=int(results["reread_text_n_points"]),
            reread_text_n_cells=int(results["reread_text_n_cells"]),
            reread_text_title_present=bool(results["reread_text_title_present"]),
            reread_text_panel_present=bool(results["reread_text_panel_present"]),
            reread_text_panel_summary_present=bool(results["reread_text_panel_summary_present"]),
            reread_text_row_count=int(results["reread_text_row_count"]),
            text_bytes=int(text_file["bytes"]),
        )
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and all(gates.values())
            and all(consistency.values())
        )
        return RichRunAssessment(
            record_schema=run["schema"],
            rich_volume_um3=float(rich_numbers["volume_um3"]),
            rich_area_um2=float(rich_numbers["area_um2"]),
            rich_bounds_um=_bounds_tuple(rich_numbers["bounds_um"]),
            rich_n_points=int(rich_numbers["n_points"]),
            rich_n_cells=int(rich_numbers["n_cells"]),
            reread_text_volume_um3=reread_volume,
            reread_text_area_um2=reread_area,
            reread_text_bounds_um=reread_bounds,
            reread_text_n_points=len(points),
            reread_text_n_cells=len(triangles),
            text_bytes=int(text_file["bytes"]),
            text_lines=int(text_file["lines"]),
            rel_rich_volume_error=rel_err(float(rich_numbers["volume_um3"]), BOX_VOLUME_UM3),
            rel_rich_area_error=rel_err(float(rich_numbers["area_um2"]), BOX_AREA_UM2),
            rel_reread_text_volume_error=rel_err(reread_volume, BOX_VOLUME_UM3),
            rel_reread_text_area_error=rel_err(reread_area, BOX_AREA_UM2),
            return_code=int(results["return_code"]),
            solver_success=bool(results["solver_success"]),
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"rich run record is missing required fields: {exc}") from exc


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
    """Parent directory of the discovered ``rich`` package, or None."""

    location = discover_rich(explicit)
    if location is None:
        return None
    return Path(location).parent


def _import_selected(module_name: str, explicit: str | None = None) -> Any | None:
    """Import ``module_name`` from the installation discovery selected.

    The discovered location (explicit path, ``TEXTLAYOUT_RICH``,
    or the ambient package) is moved to the front of ``sys.path``
    first, so version checks and execution use the same installation
    discovery selected -- merely inserting it when absent is not
    enough: when the selected parent is already on ``sys.path``
    behind another Rich installation, the existing precedence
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
            # only ``rich`` leaves ``rich.*`` cached, so the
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


def _import_rich(explicit: str | None = None) -> Any | None:
    """Import ``rich`` from the installation discovery selected."""

    return _import_selected("rich", explicit)


def _metadata_version_for(parent: str | None) -> str | None:
    """Distribution version of ``rich`` belonging to ``parent``.

    Rich 15.0.0 defines no ``rich.__version__`` attribute, so the
    version comes from distribution metadata. The metadata must
    belong to the installation discovery selected: a distribution
    whose dist-info directory is not under the selected parent is
    rejected, so a version from another installation can never
    stand in for the selected one.
    """

    try:
        dist = importlib.metadata.distribution("rich")
    except importlib.metadata.PackageNotFoundError:
        return None
    if parent is not None:
        dist_path = getattr(dist, "_path", None)
        if dist_path is not None:
            dist_str = str(dist_path)
            if dist_str != parent and not dist_str.startswith(parent + os.sep):
                return None
    return dist.version


def rich_version(explicit: str | None = None) -> str | None:
    """Installed ``rich`` version from the discovered installation, or None.

    Rich exposes no ``__version__`` attribute in 15.0.0, so the
    distribution metadata is the version source, validated against
    the discovered installation (see
    :func:`_metadata_version_for`). A ``__version__`` attribute is
    still honoured when present (older/newer releases, and the
    test fakes), because it is read from the module discovery
    selected. The module must be discoverable first: distribution
    metadata alone must not report a version for a module that
    discovery has neutralised.
    """

    module = _import_rich(explicit)
    if module is None:
        return None
    version = getattr(module, "__version__", None)
    if isinstance(version, str):
        return version
    parent = _discovered_parent(explicit)
    parent_str = str(parent) if parent is not None else None
    return _metadata_version_for(parent_str)


def discover_rich(explicit: str | None = None) -> str | None:
    """Return the installed ``rich`` package location, or None.

    Order: explicit path, ``TEXTLAYOUT_RICH``, then the importable
    ``rich`` package. Discovery never installs, downloads, or
    executes any Rich workload beyond the version import.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(RICH_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "__init__.py":
            return str(candidate.parent)
        if candidate.is_dir():
            if (candidate / "rich" / "__init__.py").is_file():
                return str(candidate / "rich")
            if (candidate / "__init__.py").is_file():
                return str(candidate)
    try:
        spec = importlib.util.find_spec("rich")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def rich_available(explicit: str | None = None) -> bool:
    """True only when the pinned Rich 15.0.0 is present."""

    if discover_rich(explicit) is None:
        return False
    return rich_version(explicit) == RICH_VERSION


def _distribution_version(name: str) -> str | None:
    """Installed distribution version, or None (informational only)."""

    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _table_numbers(
    points: list[tuple[float, float, float]],
    triangles: list[tuple[int, int, int]],
) -> dict[str, Any]:
    """Volume/area/bounds/counts for the fixed box mesh (stdlib math).

    These are the numbers the adapter renders into the Rich table:
    Rich itself computes no mesh volume or area, so the mesh math
    is done here and Rich is exercised as the renderer whose text
    output is independently re-read.
    """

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
    headline Rich-rendered table volume when -- and only when --
    the result's own numbers, recomputed against the analytic
    constants, pass *every* acceptance gate (volumes, areas, bounds,
    and point / cell counts for the Rich render and the text
    re-read, plus the title, panel, and row-count checks) and the
    retained solver outputs exist, are non-empty, and re-validate
    by content: the retained run record is re-judged by
    :func:`assess_rich_run` (which recomputes from the recorded
    mesh and never trusts the flag), and the retained text file is
    re-parsed with the stdlib text parser and its recomputed
    numbers must match the claimed numbers. A result whose
    artifacts were deleted, replaced with unrelated content, or
    whose quantities were tampered with, or whose
    ``all_gates_pass`` flag was forged returns None: the flag alone
    can never mint ``PHYSICS_VERIFIED``. The contract model's own
    validator is the last word: it re-enforces file existence,
    finite values, and error within tolerance structurally.
    """

    if result.solver != "rich" or result.status != "executed":
        return None
    quantities = result.extracted_quantities
    if quantities.get("all_gates_pass") is not True:
        return None
    required = (
        "rich_volume_um3",
        "rich_area_um2",
        "reread_text_volume_um3",
        "reread_text_area_um2",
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
    if rel_err(values["rich_volume_um3"], BOX_VOLUME_UM3) > GATE_MAX_REL_BOX_ERROR:
        return None
    if rel_err(values["rich_area_um2"], BOX_AREA_UM2) > GATE_MAX_REL_BOX_ERROR:
        return None
    if rel_err(values["reread_text_volume_um3"], BOX_VOLUME_UM3) > GATE_MAX_REL_REREAD_ERROR:
        return None
    if rel_err(values["reread_text_area_um2"], BOX_AREA_UM2) > GATE_MAX_REL_REREAD_ERROR:
        return None
    # Bounds and counts are acceptance gates too: a result whose
    # bounds moved or whose mesh lost a point must not verify even
    # when its volumes and areas still read correctly.
    try:
        for key in (
            "rich_bounds_um",
            "reread_text_bounds_um",
        ):
            if _bounds_tuple(quantities.get(key)) != BOX_BOUNDS_XYZ_UM:
                return None
        for key in (
            "rich_n_points",
            "rich_n_cells",
            "reread_text_n_points",
            "reread_text_n_cells",
        ):
            count = quantities.get(key)
            if isinstance(count, bool) or not isinstance(count, int):
                return None
            expected = BOX_N_POINTS if "n_points" in key else BOX_N_CELLS
            if count != expected:
                return None
        text_bytes = quantities.get("text_bytes")
        text_lines = quantities.get("text_lines")
        text_sha = quantities.get("text_sha256")
        text_mesh_sha = quantities.get("text_mesh_sha256")
        if not isinstance(text_bytes, int) or isinstance(text_bytes, bool):
            return None
        if text_bytes <= 0:
            return None
        if not isinstance(text_lines, int) or isinstance(text_lines, bool):
            return None
        if text_lines <= 0:
            return None
        if not isinstance(text_sha, str) or len(text_sha) != 64:
            return None
        if not isinstance(text_mesh_sha, str) or len(text_mesh_sha) != 64:
            return None
    except (TypeError, ValueError):
        return None
    artifacts = result.artifacts
    output_files: list[str] = []
    for key in ("run", "text"):
        path = artifacts.get(key)
        if not isinstance(path, str) or not path:
            return None
        output_files.append(path)
    try:
        # The retained run record must re-judge clean from its own
        # recorded mesh, and the retained text file must re-parse
        # to the claimed numbers and hashes: replacing a file with
        # unrelated (even valid, non-empty) content must fail
        # verification.
        run_record = json.loads(Path(output_files[0]).read_bytes())
        if not isinstance(run_record, dict):
            return None
        if not assess_rich_run(run_record).all_gates_pass:
            return None
        text_data = Path(output_files[1]).read_bytes()
        parsed = parse_rich_text(text_data.decode("utf-8"))
        if len(parsed) == 0:
            return None
        if (
            rel_err(float(parsed["volume_um3"]), values["rich_volume_um3"])
            > GATE_MAX_REL_REREAD_ERROR
        ):
            return None
        if rel_err(float(parsed["area_um2"]), values["rich_area_um2"]) > GATE_MAX_REL_REREAD_ERROR:
            return None
        if _bounds_tuple(parsed["bounds_um"]) != BOX_BOUNDS_XYZ_UM:
            return None
        if int(parsed["n_points"]) != BOX_N_POINTS:
            return None
        if int(parsed["n_cells"]) != BOX_N_CELLS:
            return None
        if len(text_data) != text_bytes:
            return None
        if hashlib.sha256(text_data).hexdigest() != text_sha:
            return None
        return QuantityEvidence(
            quantity="rich-rendered table volume vs predeclared 30000.0 um^3",
            target_value=BOX_VOLUME_UM3,
            target_unit="um^3",
            extracted_value=values["rich_volume_um3"],
            extracted_unit="um^3",
            error_percent=rel_err(values["rich_volume_um3"], BOX_VOLUME_UM3) * 100.0,
            tolerance_percent=GATE_MAX_REL_BOX_ERROR * 100.0,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"rich {RICH_VERSION}",
            parser="textlayout.solvers.rich_adapter.RichAdapter.parse",
            output_files=output_files,
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class RichAdapter:
    """Fixed-probe Rich adapter satisfying ``SolverAdapter``."""

    name: str = "rich"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_rich(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return rich_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed terminal-rendering smoke-case input; no build is run here.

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
                solver="rich",
                readiness_level=0,
                reason=f"rich probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="rich",
                readiness_level=0,
                reason=f"rich probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / "rich_smoke_input.json"
        # Explicit LF bytes, not write_text: on Windows write_text
        # translates "\n" to "\r\n", which would change the file's
        # bytes (and any hash over them) across platforms.
        payload.write_bytes((inputs.model_dump_json(indent=2) + "\n").encode("utf-8"))
        return SimulationResult(
            status="prepared",
            solver="rich",
            readiness_level=2,
            reason="rich terminal-rendering probe input prepared; no build run.",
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
        """Render the probe table and panel with Rich, write, re-read, compare.

        ``executable`` is accepted for protocol conformance only: this
        adapter executes in-process (there is no separate solver
        binary; the clipper2 module adapter follows the same
        convention). The installation executed is the one
        :func:`discover_rich` selects (explicit path,
        ``TEXTLAYOUT_RICH``, or the ambient package), resolved
        through :func:`_import_rich`, so an isolated install
        pointed at by the environment is actually the one that runs.
        """

        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="rich",
                readiness_level=prepared.readiness_level,
                reason="Prepared rich run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = RichInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="rich",
                readiness_level=prepared.readiness_level,
                reason=f"rich probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="rich",
                readiness_level=prepared.readiness_level,
                reason=("Rich 15.0.0 is not installed; returning SKIPPED_SOLVER_ABSENT."),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # Static imports would make mypy resolve the optional
        # ``rich`` package, which is not installed in every CI
        # configuration (it is an optional extra, installed by CI
        # via --all-extras); importlib keeps the discovery lazy
        # and the adapter type-checkable. The import resolves
        # through discovery, so the selected isolated installation
        # is the one that runs (see _import_rich); it returns None
        # instead of raising when no installation is importable.
        rich_module = _import_rich()
        if rich_module is None:
            return SimulationResult(
                status="skipped",
                solver="rich",
                readiness_level=prepared.readiness_level,
                reason=(
                    "rich is not importable (discovery selected no "
                    "installation); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        try:
            console_module = _import_selected("rich.console")
            table_module = _import_selected("rich.table")
            panel_module = _import_selected("rich.panel")
            if console_module is None or table_module is None or panel_module is None:
                raise ImportError("rich.console / rich.table / rich.panel is not importable")
            console_cls = console_module.Console
            table_cls = table_module.Table
            panel_cls = panel_module.Panel
        except ImportError as exc:
            return SimulationResult(
                status="skipped",
                solver="rich",
                readiness_level=prepared.readiness_level,
                reason=(
                    "rich console/table/panel is not importable "
                    f"({type(exc).__name__}); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            points: list[tuple[float, float, float]] = [
                (float(p[0]), float(p[1]), float(p[2])) for p in inputs.box_points
            ]
            triangles: list[tuple[int, int, int]] = [
                (int(t[0]), int(t[1]), int(t[2])) for t in inputs.box_triangles
            ]
            rich_numbers = _table_numbers(points, triangles)
            # Fixed width, no color, StringIO file: nothing is
            # written to the real stdout and the render is
            # byte-deterministic across runs. legacy_windows is
            # pinned off: on Windows Rich's legacy mode substitutes
            # ASCII box characters (┌─┬─┐) for the heavy/rounded ones
            # (┏━┳━┓, ╭─╮), so an unpinned render would differ from
            # the canonical artifact on Windows.
            buffer = io.StringIO()
            console = console_cls(
                record=True,
                width=inputs.console_width,
                color_system=None,
                file=buffer,
                legacy_windows=False,
            )
            table = table_cls(title=inputs.component_name, show_header=True, header_style="bold")
            table.add_column("Quantity")
            table.add_column("Value")
            table.add_row("Volume (µm³)", f"{rich_numbers['volume_um3']:.1f}")
            table.add_row("Area (µm²)", f"{rich_numbers['area_um2']:.1f}")
            bounds_text = "(" + ", ".join(f"{v:.1f}" for v in rich_numbers["bounds_um"]) + ")"
            table.add_row("Bounds (µm)", bounds_text)
            table.add_row("Points", str(rich_numbers["n_points"]))
            table.add_row("Cells", str(rich_numbers["n_cells"]))
            panel = panel_cls(inputs.panel_summary, title=inputs.component_name)
            console.print(table)
            console.print(panel)
            text = console.export_text()
            text_path = out / inputs.text_file
            # Explicit LF bytes, not write_text: on Windows
            # write_text translates "\n" to "\r\n", so the canonical
            # render would become 1444 bytes with a different SHA-256
            # and the live test's fixed hash/byte assertions would
            # fail there. The render itself is LF-only on every
            # platform; the write must not re-encode it.
            text_path.write_bytes(text.encode("utf-8"))
            require_artifact(text_path, "rich probe rendered text")
            text_bytes = text_path.read_bytes()
            text_sha = hashlib.sha256(text_bytes).hexdigest()
            text_lines = len(text.splitlines())
            # Independent stdlib re-read of the file just written.
            parsed = parse_rich_text(text)
            reread_text_volume = float(parsed["volume_um3"])
            reread_text_area = float(parsed["area_um2"])
            reread_text_bounds = _bounds_tuple(parsed["bounds_um"])
            mesh_sha_value = mesh_sha(points, triangles)
            gates = gate_results(
                rich_version=rich_version() or "",
                rich_volume_um3=float(rich_numbers["volume_um3"]),
                rich_area_um2=float(rich_numbers["area_um2"]),
                rich_bounds_um=_bounds_tuple(rich_numbers["bounds_um"]),
                rich_n_points=int(rich_numbers["n_points"]),
                rich_n_cells=int(rich_numbers["n_cells"]),
                reread_text_volume_um3=reread_text_volume,
                reread_text_area_um2=reread_text_area,
                reread_text_bounds_um=reread_text_bounds,
                reread_text_n_points=int(parsed["n_points"]),
                reread_text_n_cells=int(parsed["n_cells"]),
                reread_text_title_present=bool(parsed["title_present"]),
                reread_text_panel_present=bool(parsed["panel_present"]),
                reread_text_panel_summary_present=bool(parsed["panel_summary_present"]),
                reread_text_row_count=int(parsed["row_count"]),
                text_bytes=len(text_bytes),
            )
            record: dict[str, Any] = {
                "schema": "textlayout.rich-viz-run.v1",
                "engine": (
                    "Rich 15.0.0 RichProbe: triangulated Box "
                    "(0,0,0)-(60,50,10); volume/area/bounds/n_points/n_cells; "
                    "rich.table.Table + rich.panel.Panel render "
                    "(Console width 80, no color) + 'RichProbe.txt' "
                    "write; stdlib text re-read"
                ),
                "producer": ("textlayout.solvers.rich_adapter.RichAdapter.execute"),
                "rich_version": RICH_VERSION,
                "markdown_it_version": _distribution_version("markdown-it-py"),
                "pygments_version": _distribution_version("pygments"),
                "mdurl_version": _distribution_version("mdurl"),
                "wheel_sha256": RICH_WHEEL_SHA256,
                "git_pin": RICH_PIN,
                "component_name": inputs.component_name,
                "text_file": inputs.text_file,
                "text_sha256": text_sha,
                "text_bytes": len(text_bytes),
                "text_lines": text_lines,
                "console_width": inputs.console_width,
                "panel_summary": inputs.panel_summary,
                "text": {
                    "bytes": len(text_bytes),
                    "sha256": text_sha,
                    "lines": text_lines,
                },
                "mesh": {
                    "n_points": len(points),
                    "n_cells": len(triangles),
                    "points": [list(p) for p in points],
                    "triangles": [list(t) for t in triangles],
                },
                "mesh_sha256": mesh_sha_value,
                "text_mesh_sha256": mesh_sha_value,
                "rich": {
                    "volume_um3": float(rich_numbers["volume_um3"]),
                    "area_um2": float(rich_numbers["area_um2"]),
                    "bounds_um": list(rich_numbers["bounds_um"]),
                    "n_points": int(rich_numbers["n_points"]),
                    "n_cells": int(rich_numbers["n_cells"]),
                },
                "reread_text": {
                    "volume_um3": reread_text_volume,
                    "area_um2": reread_text_area,
                    "bounds_um": list(reread_text_bounds),
                    "n_points": int(parsed["n_points"]),
                    "n_cells": int(parsed["n_cells"]),
                    "title_present": bool(parsed["title_present"]),
                    "panel_present": bool(parsed["panel_present"]),
                    "panel_summary_present": bool(parsed["panel_summary_present"]),
                    "row_count": int(parsed["row_count"]),
                },
                "results": {
                    "rich_volume_um3": float(rich_numbers["volume_um3"]),
                    "rich_area_um2": float(rich_numbers["area_um2"]),
                    "rich_bounds_um": list(rich_numbers["bounds_um"]),
                    "rich_n_points": int(rich_numbers["n_points"]),
                    "rich_n_cells": int(rich_numbers["n_cells"]),
                    "reread_text_volume_um3": reread_text_volume,
                    "reread_text_area_um2": reread_text_area,
                    "reread_text_bounds_um": list(reread_text_bounds),
                    "reread_text_n_points": int(parsed["n_points"]),
                    "reread_text_n_cells": int(parsed["n_cells"]),
                    "reread_text_title_present": bool(parsed["title_present"]),
                    "reread_text_panel_present": bool(parsed["panel_present"]),
                    "reread_text_panel_summary_present": bool(parsed["panel_summary_present"]),
                    "reread_text_row_count": int(parsed["row_count"]),
                    "text_bytes": len(text_bytes),
                    "text_lines": text_lines,
                    "text_sha256": text_sha,
                    "text_mesh_sha256": mesh_sha_value,
                    "rel_rich_volume_error": rel_err(
                        float(rich_numbers["volume_um3"]), BOX_VOLUME_UM3
                    ),
                    "rel_rich_area_error": rel_err(float(rich_numbers["area_um2"]), BOX_AREA_UM2),
                    "rel_reread_text_volume_error": rel_err(reread_text_volume, BOX_VOLUME_UM3),
                    "rel_reread_text_area_error": rel_err(reread_text_area, BOX_AREA_UM2),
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
                    "rich_smoke_input.json": hashlib.sha256(
                        Path(artifacts["input"]).read_bytes()
                    ).hexdigest(),
                },
                "output_file_hashes": {
                    inputs.text_file: text_sha,
                },
            }
            run_path = out / "rich_run.json"
            # Explicit LF bytes, as for the text file above.
            run_path.write_bytes((json.dumps(record, indent=2) + "\n").encode("utf-8"))
            require_artifact(run_path, "rich run record")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="rich",
                readiness_level=prepared.readiness_level,
                reason=f"rich terminal-rendering probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "rich_volume_um3": float(rich_numbers["volume_um3"]),
            "rich_area_um2": float(rich_numbers["area_um2"]),
            "rich_bounds_um": list(rich_numbers["bounds_um"]),
            "rich_n_points": int(rich_numbers["n_points"]),
            "rich_n_cells": int(rich_numbers["n_cells"]),
            "reread_text_volume_um3": reread_text_volume,
            "reread_text_area_um2": reread_text_area,
            "reread_text_bounds_um": list(reread_text_bounds),
            "reread_text_n_points": int(parsed["n_points"]),
            "reread_text_n_cells": int(parsed["n_cells"]),
            "reread_text_title_present": bool(parsed["title_present"]),
            "reread_text_panel_present": bool(parsed["panel_present"]),
            "reread_text_panel_summary_present": bool(parsed["panel_summary_present"]),
            "reread_text_row_count": int(parsed["row_count"]),
            "text_bytes": len(text_bytes),
            "text_lines": text_lines,
            "text_sha256": text_sha,
            "text_mesh_sha256": mesh_sha_value,
            "rel_rich_volume_error": rel_err(float(rich_numbers["volume_um3"]), BOX_VOLUME_UM3),
            "rel_rich_area_error": rel_err(float(rich_numbers["area_um2"]), BOX_AREA_UM2),
            "rel_reread_text_volume_error": rel_err(reread_text_volume, BOX_VOLUME_UM3),
            "rel_reread_text_area_error": rel_err(reread_text_area, BOX_AREA_UM2),
            "all_gates_pass": all_pass,
            "rich_version": RICH_VERSION,
            "wheel_sha256": RICH_WHEEL_SHA256,
            "git_pin": RICH_PIN,
        }
        artifacts.update(
            {
                "run": str(out / "rich_run.json"),
                "text": str(out / inputs.text_file),
            }
        )
        return SimulationResult(
            status="executed",
            solver="rich",
            readiness_level=4 if all_pass else 3,
            reason=(
                "Rich 15.0.0 terminal-rendering probe executed; "
                "independently re-read volumes, areas, and bounds agree "
                "with the predeclared geometry within the gates, and "
                "with the Rich table's own rendered numbers; the text "
                "file re-parses to the identical scalars."
                if all_pass
                else "Rich 15.0.0 terminal-rendering probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                float(rich_numbers["volume_um3"]),
                BOX_VOLUME_UM3,
                GATE_MAX_REL_BOX_ERROR * 100.0,
                "rich-rendered table volume vs predeclared 30000.0 um^3",
            ),
            warnings=(
                "Fixed terminal-rendering probe only; other renderables, "
                "Markdown, syntax highlighting, progress bars, live "
                "displays, prompts, logging handlers, the rich.print "
                "global console, and Jupyter integration are out of "
                "scope -- see docs/integrations/rich.md.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"rich {RICH_VERSION}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> RichRunAssessment:
        """Read a ``rich_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "rich_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"rich run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("rich run record is not a JSON object")
        return assess_rich_run(record)

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result re-validates from its own data.

        The cached ``all_gates_pass`` flag is necessary but never
        sufficient: the numbers are recomputed against the analytic
        constants, and the retained run record and text file must
        exist and be non-empty (see
        :func:`_validated_quantity_evidence`).
        """

        return _validated_quantity_evidence(result) is not None

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the Rich 15.0.0 terminal-rendering
        probe (one triangulated 60 x 50 x 10 um box) renders the
        box's quantities into a Rich table and a Rich panel whose
        independently re-read volumes, areas, and bounds agree with
        the predeclared geometry and with the table's own rendered
        numbers within the stated gates. No other-renderable,
        Markdown, syntax-highlighting, progress-bar, live-display,
        prompt, logging-handler, rich.print, Jupyter, or
        full-toolkit claim is implied.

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
            "schema": "textlayout.rich-adapter-evidence.v1",
            "solver": "rich",
            "required_rich_version": RICH_VERSION,
            "rich_version": RICH_VERSION,
            "wheel_sha256": RICH_WHEEL_SHA256,
            "source_pin": RICH_PIN,
            "quantity": "rich-rendered table volume vs the "
            "predeclared 30000.0 um^3, with per-read volume, area, bounds, "
            "point/cell counts independently re-read from the Rich "
            "rendered text file, plus the table's own rendered numbers "
            "and the title/panel/row-count checks",
            "gates": {
                "max_rel_box_error": GATE_MAX_REL_BOX_ERROR,
                "max_rel_reread_error": GATE_MAX_REL_REREAD_ERROR,
            },
            "quantity_evidence": quantity_evidence,
            "status": status,
        }
