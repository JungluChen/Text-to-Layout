"""SQDMetal Tier-1 benchmark replication harness (Palace 0.17).

Replicates the four-structure mesh-convergence benchmark of Sommers et al.,
arXiv:2511.01220 (SQDMetal), plus the Nb CPW regression anchor of its Table III,
using the project's own Palace 0.17 toolchain:

* S1 single lambda/2 CPW resonator (10 GHz, 6.012 mm),
* S2 CPW resonator capacitively coupled to a feedline (7.089 GHz, 8.475 mm),
* S3 transmon + CPW resonator (linearised f_qubit / f_res, LJ = 11 nH),
* S4 two capacitively coupled transmons (LJ = 13 / 9 nH),
* Nb lambda/4 CPW resonators vs measurement (Table III, 6.529-6.931 GHz).

Honesty contract (see ``docs/benchmarks/sqdmetal-tier1-replication.md``):

* Every geometry, material and boundary value comes from
  ``benchmarks/papers/SQDMetal_2025/paper_parameters.yaml``. Values the paper
  does not state are listed there under ``assumptions`` and are recorded in
  every run manifest; they are never presented as paper values.
* The paper's converged runs used DoF ~4e7-1.5e8 on HPC hardware. No machine
  available to this project can reach that scale, so a run here is labelled
  ``REDUCED_SCALE_EXECUTED`` and reports a DoF^(-1/3) extrapolation with its
  uncertainty. It is never labelled a replication of the paper's converged
  numbers. ``REPLICATED`` requires the achieved DoF to be within 10x of the
  paper's converged DoF *and* the extrapolated frequencies to be inside the
  Tier-1 tolerances (f0 <= 0.5%, C <= 0.5%).
* The paper's own numbers (Tables I-III) are the reference. They are never
  presented as this project's results; the project's numbers live in
  ``comparison.json`` next to them.
* Nothing is synthesised: every frequency is parsed from Palace-owned output
  (``postpro/eig.csv``) and every capacitance from
  ``postpro/terminal-Cm.csv``.

Output layout (all under one ``--out`` directory)::

    spec.json               the frozen spec actually used (with sha)
    comparison.json         per-structure convergence points, extrapolations,
                            and comparisons against Tables I-III
    report.md               human-readable summary
    manifest.json           sha256 of every output file
    <structure>/mesh-<scale>/     Gmsh mesh + Palace configs
    <structure>/eigen-<scale>/    Palace eigenmode run (stdout/stderr/eig.csv)
    <structure>/electro-<scale>/  Palace electrostatic run (S3 only)
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from textlayout.fem import (
    EigenmodeSolve,
    FEMModel,
    LocalRefinement,
    LumpedPort,
    Material,
    MeshControl,
    MeshRegion,
    Surface,
    Volume,
)
from textlayout.simulation.convergence_order import GridLevel
from textlayout.simulation.gci_gate import assess_gci_gate
from textlayout.simulation.mode_tracking import check_participation_tracking
from textlayout.solvers.palace.capability import detect_palace
from textlayout.solvers.palace.config import (
    build_eigenmode_config,
    write_config,
    write_json,
)
from textlayout.solvers.palace.models import PalaceCapability, PalaceOutputError
from textlayout.solvers.palace.parser import parse_eigenmodes
from textlayout.solvers.palace.run_outcome import (
    RunOutcomeRecord,
    classify_run_outcome,
    write_run_outcome,
)
from textlayout.solvers.palace.runner import run_palace
from textlayout.verification.first_principles import cpw_eps_eff, cpw_z0

ROOT = Path(__file__).resolve().parents[4]
SPEC_DIR = ROOT / "benchmarks" / "papers" / "SQDMetal_2025"
SPEED_OF_LIGHT_PAPER_M_PER_S = 3.0e8
"""The paper's evident c convention: it reproduces the stated 6.012 mm exactly."""

# Physical-group attributes. Metal electrodes are separated (never merged) so
# the electrostatic run can address each terminal; the eigenmode config puts
# all of them under PEC. Package attributes live in a separate range (21-22)
# so they can never collide with the metal electrode attributes (10-13).
ATTR_SUBSTRATE = 1
ATTR_VACUUM = 2
ATTR_METAL_SIGNAL = 10
ATTR_METAL_LOWER_PAD = 11
ATTR_METAL_READOUT = 12
ATTR_METAL_GROUND = 13
ATTR_PACKAGE_WALLS = 21
ATTR_PACKAGE_LID = 22
ATTR_PORT_BASE = 40


class SqdmetalSpecError(ValueError):
    """The benchmark spec is missing, malformed, or internally inconsistent."""


class Rect(BaseModel):
    """Axis-aligned rectangle in micrometres (x0 < x1, y0 < y1)."""

    model_config = ConfigDict(frozen=True)

    x0: float
    y0: float
    x1: float
    y1: float

    def area(self) -> float:
        return max(0.0, self.x1 - self.x0) * max(0.0, self.y1 - self.y0)

    def expanded(self, margin: float) -> Rect:
        return Rect(
            x0=self.x0 - margin,
            y0=self.y0 - margin,
            x1=self.x1 + margin,
            y1=self.y1 + margin,
        )

    def as_polygon(self) -> list[tuple[float, float]]:
        return [
            (self.x0, self.y0),
            (self.x1, self.y0),
            (self.x1, self.y1),
            (self.x0, self.y1),
        ]


def subtract_rect(base: Rect, cut: Rect) -> list[Rect]:
    """Return ``base`` minus ``cut`` as up to four axis-aligned rectangles."""
    ix0, iy0 = max(base.x0, cut.x0), max(base.y0, cut.y0)
    ix1, iy1 = min(base.x1, cut.x1), min(base.y1, cut.y1)
    if ix0 >= ix1 or iy0 >= iy1:
        return [base]
    out: list[Rect] = []
    if base.y0 < iy0:
        out.append(Rect(x0=base.x0, y0=base.y0, x1=base.x1, y1=iy0))
    if iy1 < base.y1:
        out.append(Rect(x0=base.x0, y0=iy1, x1=base.x1, y1=base.y1))
    if base.x0 < ix0:
        out.append(Rect(x0=base.x0, y0=iy0, x1=ix0, y1=iy1))
    if ix1 < base.x1:
        out.append(Rect(x0=ix1, y0=iy0, x1=base.x1, y1=iy1))
    return [r for r in out if r.area() > 0.0]


def subtract_rects(base: Rect, cuts: list[Rect]) -> list[Rect]:
    """Subtract several rectangles from ``base`` (order-independent result)."""
    pieces = [base]
    for cut in cuts:
        nxt: list[Rect] = []
        for piece in pieces:
            nxt.extend(subtract_rect(piece, cut))
        pieces = nxt
    return pieces


def serpentine_arms(
    total_length_um: float,
    chip_width_um: float,
    chip_height_um: float,
    *,
    margin_um: float = 300.0,
    pitch_um: float = 150.0,
    strip_width_um: float = 10.0,
) -> tuple[list[Rect], float, float]:
    """Lay a serpentine strip of ``total_length_um`` centreline on the chip.

    Arms run along +x; U-turns alternate ends. Returns (arm rectangles,
    first-arm centreline y, pitch). The strip starts at the top arm, so a
    feedline placed above it couples to that arm.
    """
    usable_w = chip_width_um - 2.0 * margin_um
    usable_h = chip_height_um - 2.0 * margin_um
    if usable_w <= 0 or usable_h <= 0:
        raise SqdmetalSpecError("chip too small for the serpentine margins")
    arm_len = usable_w
    arms = max(1, int(math.ceil((total_length_um + pitch_um) / (arm_len + pitch_um))))
    while True:
        arm_len = (total_length_um - (arms - 1) * pitch_um) / arms
        height_needed = (arms - 1) * pitch_um + strip_width_um
        if arm_len <= usable_w and height_needed <= usable_h:
            break
        arms += 1
        if arms > 64:
            raise SqdmetalSpecError("serpentine does not fit on the chip")
    top_y = usable_h / 2.0 - strip_width_um / 2.0
    x0 = -arm_len / 2.0
    x1 = arm_len / 2.0
    rects: list[Rect] = []
    for i in range(arms):
        y = top_y - i * pitch_um
        rects.append(
            Rect(x0=x0, y0=y - strip_width_um / 2.0, x1=x1, y1=y + strip_width_um / 2.0)
        )
        if i + 1 < arms:
            # U-turn bar at the alternating end, spanning to the next arm.
            if i % 2 == 0:
                bx0, bx1 = x1 - strip_width_um, x1
            else:
                bx0, bx1 = x0, x0 + strip_width_um
            rects.append(
                Rect(
                    x0=bx0,
                    y0=y - pitch_um - strip_width_um / 2.0,
                    x1=bx1,
                    y1=y + strip_width_um / 2.0,
                )
            )
    return rects, top_y, pitch_um


Point = tuple[float, float]


def _unit(dx: float, dy: float) -> Point:
    norm = math.hypot(dx, dy)
    if norm == 0.0:
        raise SqdmetalSpecError("zero-length path segment")
    return (dx / norm, dy / norm)


def fillet_centerline(
    points: list[Point], radius_um: float, resolution: int = 12
) -> list[Point]:
    """Fillet a centreline exactly as Qiskit Metal's mpl renderer does.

    Mirrors ``QMplRenderer.fillet_path``/``_calc_fillet`` (arc of
    ``resolution`` points per corner, tangent distance
    ``radius / tan(angle/2)``) and ``bad_fillet_idxs``: a corner is left
    sharp when an adjacent segment is shorter than ``2 * radius`` (the
    first/last corner only needs ``radius`` on the end segment).
    """
    if radius_um <= 0.0 or len(points) <= 2:
        return list(points)
    seg = [math.dist(a, b) for a, b in zip(points, points[1:])]
    out: list[Point] = [points[0]]
    for i in range(1, len(points) - 1):
        corner = points[i]
        need_prev = radius_um if i == 1 else 2.0 * radius_um
        need_next = radius_um if i == len(points) - 2 else 2.0 * radius_um
        if seg[i - 1] < need_prev or seg[i] < need_next:
            out.append(corner)
            continue
        sc = _unit(points[i - 1][0] - corner[0], points[i - 1][1] - corner[1])
        ec = _unit(points[i + 1][0] - corner[0], points[i + 1][1] - corner[1])
        dot = max(-1.0, min(1.0, sc[0] * ec[0] + sc[1] * ec[1]))
        angle = math.acos(dot)
        if angle < 1e-6 or math.pi - angle < 1e-6:
            out.append(corner)
            continue
        if radius_um / math.tan(angle / 2.0) > min(seg[i - 1], seg[i]):
            out.append(corner)
            continue
        bisector = _unit(sc[0] + ec[0], sc[1] + ec[1])
        dist_center = radius_um / math.sin(angle / 2.0)
        center = (
            corner[0] + bisector[0] * dist_center,
            corner[1] + bisector[1] * dist_center,
        )
        # Tangent points, then arc points from the incoming to outgoing side.
        tangent_in = (
            corner[0] + sc[0] * radius_um / math.tan(angle / 2.0),
            corner[1] + sc[1] * radius_um / math.tan(angle / 2.0),
        )
        tangent_out = (
            corner[0] + ec[0] * radius_um / math.tan(angle / 2.0),
            corner[1] + ec[1] * radius_um / math.tan(angle / 2.0),
        )
        a0 = math.atan2(tangent_in[1] - center[1], tangent_in[0] - center[0])
        a1 = math.atan2(tangent_out[1] - center[1], tangent_out[0] - center[0])
        sweep = (a1 - a0 + math.pi) % (2.0 * math.pi) - math.pi
        for k in range(resolution):
            theta = a0 + sweep * k / (resolution - 1)
            out.append(
                (
                    center[0] + radius_um * math.cos(theta),
                    center[1] + radius_um * math.sin(theta),
                )
            )
    out.append(points[-1])
    return out


def buffer_path_polygon(points: list[Point], width_um: float) -> list[Point]:
    """Buffer a centreline to a polygon: flat caps, mitre joins.

    This is the shapely ``buffer(width/2, cap_style=flat,
    join_style=mitre)`` Qiskit Metal/SQDMetal apply to path qgeometry,
    reproduced in pure Python (mitre limit 5, shapely's default).
    """
    half = width_um / 2.0
    normals: list[Point] = []
    for a, b in zip(points, points[1:]):
        ux, uy = _unit(b[0] - a[0], b[1] - a[1])
        normals.append((-uy, ux))
    left: list[Point] = []
    right: list[Point] = []
    for i, point in enumerate(points):
        if i == 0:
            offsets = [normals[0]]
        elif i == len(points) - 1:
            offsets = [normals[-1]]
        else:
            n1, n2 = normals[i - 1], normals[i]
            denom = 1.0 + n1[0] * n2[0] + n1[1] * n2[1]
            if denom < 0.08:  # mitre limit 5: fall back to bevel points
                offsets = [n1, n2]
            else:
                offsets = [((n1[0] + n2[0]) / denom, (n1[1] + n2[1]) / denom)]
        for nx, ny in offsets:
            left.append((point[0] + half * nx, point[1] + half * ny))
            right.append((point[0] - half * nx, point[1] - half * ny))
    return _repair_ring(left + right[::-1])


def _ring_area(ring: list[Point]) -> float:
    return abs(
        sum(
            a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1])
        )
    ) / 2.0


def _repair_ring(ring: list[Point]) -> list[Point]:
    """Remove self-intersection loops from a buffered-path ring.

    A hairpin end (the S3 route folds back over its own strip at
    OpenToGround) makes the offset ring self-intersect once; shapely's
    buffer union boundary is the larger of the two loops formed at the
    intersection. Splice there and keep the larger loop, repeating a
    bounded number of times.
    """
    for _ in range(8):
        n = len(ring)
        found: tuple[int, int, Point] | None = None
        for i in range(n):
            a, b = ring[i], ring[(i + 1) % n]
            for j in range(i + 2, n):
                if i == 0 and j == n - 1:
                    continue
                c, d = ring[j], ring[(j + 1) % n]
                denom = (b[0] - a[0]) * (d[1] - c[1]) - (b[1] - a[1]) * (d[0] - c[0])
                if denom == 0.0:
                    continue
                t = ((c[0] - a[0]) * (d[1] - c[1]) - (c[1] - a[1]) * (d[0] - c[0])) / denom
                u = ((c[0] - a[0]) * (b[1] - a[1]) - (c[1] - a[1]) * (b[0] - a[0])) / denom
                if 0.0 < t < 1.0 and 0.0 < u < 1.0:
                    found = (i, j, (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
                    break
            if found:
                break
        if found is None:
            return ring
        i, j, point = found
        loop_a = [point, *ring[i + 1 : j + 1]]
        loop_b = [point, *ring[j + 1 :], *ring[: i + 1]]
        ring = loop_a if _ring_area(loop_a) >= _ring_area(loop_b) else loop_b
    return ring


def centerline_length_um(points: list[Point], fillet_um: float) -> float:
    """QRoute length: segment sum minus (2 - pi/2) * fillet per corner."""
    raw = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
    corners = max(0, len(points) - 2)
    return raw - corners * (2.0 - math.pi / 2.0) * fillet_um


def route_meander_centerline(
    *,
    start_pin: Point,
    end_pin: Point,
    total_length_um: float,
    fillet_um: float,
    lead_start_um: float,
    spacing_um: float = 200.0,
) -> list[Point]:
    """Reconstruct Qiskit Metal ``RouteMeander`` for the S3 pin pair.

    Both pins face along x (start pin normal +x at the transmon readout
    connection pad, OpenToGround normal -x); the end lead is the QRoute
    minimum ``trace_width / 2 = 5 um``. Implements ``connect_meandered``
    (snap, spacing 200 um, asymmetry 0, first wiggle sideways/+y) plus
    ``adjust_length`` widening, which is the path the SQDMetal notebook
    draws. Raises if the pin geometry is not the documented S3 one, rather
    than silently approximating a general route.
    """
    trace_half = 5.0
    head_tip = (start_pin[0] + lead_start_um, start_pin[1])
    tail_tip = (end_pin[0] - trace_half, end_pin[1])
    direct = abs(tail_tip[0] - head_tip[0])
    meander_number = int(math.floor(direct / spacing_um))
    if meander_number < 1 or meander_number % 2 != 0:
        raise SqdmetalSpecError(
            f"RouteMeander reconstruction expects an even wiggle count, got {meander_number}"
        )
    length_segment = total_length_um - (lead_start_um + trace_half)
    length_perp = max(0.0, (length_segment - direct) / (meander_number * 2.0))
    roots = [
        (head_tip[0] + spacing_um * i, head_tip[1])
        for i in range(meander_number + 1)
    ]
    top = [(x, y + length_perp) for x, y in roots]
    bot = [(x, y - length_perp) for x, y in roots]
    # connect_meandered point ordering for first_meander_sideways=True.
    pts: list[Point] = []
    for pair in range(meander_number // 2):
        pts.extend([top[2 * pair], top[2 * pair + 1], bot[2 * pair + 1], bot[2 * pair + 2]])
    pts.append((tail_tip[0], roots[-1][1]))  # snap: last root x = end x
    full = [start_pin, head_tip, *pts, tail_tip, end_pin]
    # adjust_length: distribute the length slack sideways over the wiggle
    # points (top points +y, bottom points -y; the snapped root is fixed).
    delta = total_length_um - centerline_length_um(full, fillet_um)
    n_shifted = len(pts) - 1
    shift = delta / n_shifted
    adjusted = [
        (x, y + (shift if i % 4 in (0, 1) else -shift)) if i < n_shifted else (x, y)
        for i, (x, y) in enumerate(pts)
    ]
    return [start_pin, head_tip, *adjusted, tail_tip, end_pin]


class MetalFace(BaseModel):
    """One metal polygon with its role and Palace physical-group attribute."""

    model_config = ConfigDict(frozen=True)

    role: str
    attribute: int
    polygon: list[tuple[float, float]]


class PortFace(BaseModel):
    """One lumped-port rectangle bridging a gap in the metal."""

    model_config = ConfigDict(frozen=True)

    name: str
    attribute: int
    rect: Rect
    direction: Literal["+X", "-X", "+Y", "-Y"]
    resistance_ohm: float | None = None
    inductance_nh: float | None = None
    capacitance_ff: float | None = None


class StructureGeometry(BaseModel):
    """The deterministic 2-D metal layout of one benchmark structure.

    ``cuts`` are ground-plane subtract polygons (Qiskit Metal ``subtract``
    qgeometry): the mesher fragments them against the metal/port faces and
    drops the pieces that lie in a cut and in no metal/port face, which is
    exactly ``ground = chip - cuts`` without a polygon-boolean dependency.
    ``box`` is the PEC air-box footprint; when unset it is the chip expanded
    by 10% of its size on each side (SQDMetal's x/y proportion 0.1).
    ``measurements`` carries auditable geometry quantities (route length,
    pocket size, ...) for tests and run manifests.
    """

    model_config = ConfigDict(frozen=True)

    structure_id: str
    chip: Rect
    substrate_thickness_um: float
    metal: list[MetalFace]
    ports: list[PortFace] = Field(default_factory=list)
    electrodes: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    box: Rect | None = None
    cuts: list[list[tuple[float, float]]] = Field(default_factory=list)
    measurements: dict[str, float] = Field(default_factory=dict)


def _ground_faces(chip: Rect, slot_rects: list[Rect]) -> list[MetalFace]:
    pieces = subtract_rects(chip, slot_rects)
    return [
        MetalFace(
            role="ground", attribute=ATTR_METAL_GROUND, polygon=piece.as_polygon()
        )
        for piece in pieces
    ]


def _slot_around(rects: list[Rect], gap_um: float) -> list[Rect]:
    return [r.expanded(gap_um) for r in rects]


def build_s1_geometry(spec: dict[str, Any]) -> StructureGeometry:
    s = spec["parameters"]["structures"]["s1_single_cpw"]
    w, h = (float(v) for v in s["chip_size_um"])
    chip = Rect(x0=-w / 2, y0=-h / 2, x1=w / 2, y1=h / 2)
    arms, _, _ = serpentine_arms(
        float(s["resonator_length_um"]),
        w,
        h,
        strip_width_um=float(s["cpw_center_width_um"]),
    )
    metal = [
        MetalFace(role="resonator", attribute=ATTR_METAL_SIGNAL, polygon=r.as_polygon())
        for r in arms
    ]
    metal.extend(_ground_faces(chip, _slot_around(arms, float(s["cpw_gap_um"]))))
    return StructureGeometry(
        structure_id="s1_single_cpw",
        chip=chip,
        substrate_thickness_um=float(s["substrate_thickness_um"]),
        metal=metal,
        notes=[
            "Meander path is the harness's deterministic serpentine (90 um fillet "
            "approximated by sharp U-turns); centreline length is exact per the paper.",
            "Chip size 4.8 x 2.4 mm from the SQDMetal Res example notebook (assumption).",
        ],
    )


def build_s2_geometry(spec: dict[str, Any]) -> StructureGeometry:
    s = spec["parameters"]["structures"]["s2_cpw_feedline"]
    w, h = (float(v) for v in s["chip_size_um"])
    chip = Rect(x0=-w / 2, y0=-h / 2, x1=w / 2, y1=h / 2)
    gap = float(s["cpw_gap_um"])
    width = float(s["cpw_center_width_um"])
    feed_y = h / 2 - 300.0
    # The feedline stops 20 um short of each chip edge; the lumped-port
    # rectangles fill those gaps exactly (edge-to-edge, no area overlap with
    # the strip or the ground plane), so no face carries two attributes.
    feed = Rect(
        x0=-w / 2 + 120.0,
        y0=feed_y - width / 2,
        x1=w / 2 - 120.0,
        y1=feed_y + width / 2,
    )
    arms, top_y, _ = serpentine_arms(
        float(s["resonator_length_um"]), w, h, strip_width_um=width
    )
    # Shift the meander so its top arm couples to the feedline across the gap.
    shift = (feed_y - width / 2 - gap - width / 2) - top_y
    arms = [Rect(x0=r.x0, y0=r.y0 + shift, x1=r.x1, y1=r.y1 + shift) for r in arms]
    metal = [
        MetalFace(
            role="feedline", attribute=ATTR_METAL_SIGNAL, polygon=feed.as_polygon()
        )
    ]
    metal.extend(
        MetalFace(
            role="resonator", attribute=ATTR_METAL_READOUT, polygon=r.as_polygon()
        )
        for r in arms
    )
    ports = [
        PortFace(
            name="feedline_in",
            attribute=ATTR_PORT_BASE,
            rect=Rect(
                x0=feed.x0 - 20.0,
                y0=feed_y - width / 2 - gap,
                x1=feed.x0,
                y1=feed_y + width / 2 + gap,
            ),
            direction="+X",
            resistance_ohm=50.0,
        ),
        PortFace(
            name="feedline_out",
            attribute=ATTR_PORT_BASE + 1,
            rect=Rect(
                x0=feed.x1,
                y0=feed_y - width / 2 - gap,
                x1=feed.x1 + 20.0,
                y1=feed_y + width / 2 + gap,
            ),
            direction="+X",
            resistance_ohm=50.0,
        ),
    ]
    slots = _slot_around([feed, *arms], gap)
    # The ground tiling also excludes the port rectangles.
    slots.extend([p.rect for p in ports])
    metal.extend(_ground_faces(chip, slots))
    return StructureGeometry(
        structure_id="s2_cpw_feedline",
        chip=chip,
        substrate_thickness_um=float(s["substrate_thickness_um"]),
        metal=metal,
        ports=ports,
        notes=[
            "Coupling gap 6 um is an assumption (paper does not state it).",
            "Feedline is straight; the paper's feedline is a pathfinder route between launchpads.",
        ],
    )


def _transmon_pocket(
    center_x: float, center_y: float, spec_t: dict[str, Any]
) -> tuple[list[MetalFace], Rect, PortFace, str]:
    """Build one TransmonPocket: two pads inside a pocket cutout in the ground.

    Returns (pad faces, pocket rect, JJ port face, pocket role note).
    """
    pad_w = float(spec_t["pad_width_um"])
    pocket_h = float(spec_t["pocket_height_um"])
    jj_gap = 20.0
    edge = 15.0
    side_clearance = 20.0
    pad_h = (pocket_h - jj_gap - 2.0 * edge) / 2.0
    pocket = Rect(
        x0=center_x - pad_w / 2,
        y0=center_y - pocket_h / 2,
        x1=center_x + pad_w / 2,
        y1=center_y + pocket_h / 2,
    )
    upper = Rect(
        x0=pocket.x0 + side_clearance,
        y0=center_y + jj_gap / 2,
        x1=pocket.x1 - side_clearance,
        y1=center_y + jj_gap / 2 + pad_h,
    )
    lower = Rect(
        x0=pocket.x0 + side_clearance,
        y0=center_y - jj_gap / 2 - pad_h,
        x1=pocket.x1 - side_clearance,
        y1=center_y - jj_gap / 2,
    )
    port = PortFace(
        name="jj",
        attribute=ATTR_PORT_BASE,
        rect=Rect(
            x0=center_x - 15.0,
            y0=center_y - jj_gap / 2,
            x1=center_x + 15.0,
            y1=center_y + jj_gap / 2,
        ),
        direction="+Y",
        inductance_nh=float(spec_t["josephson_inductance_nh"]),
        capacitance_ff=float(spec_t["junction_capacitance_ff"]),
    )
    faces = [
        MetalFace(
            role="pad_upper", attribute=ATTR_METAL_SIGNAL, polygon=upper.as_polygon()
        ),
        MetalFace(
            role="pad_lower", attribute=ATTR_METAL_LOWER_PAD, polygon=lower.as_polygon()
        ),
    ]
    return (
        faces,
        pocket,
        port,
        (
            f"pocket {pad_w:g} x {pocket_h:g} um, JJ gap {jj_gap:g} um, "
            f"pad height {pad_h:g} um (Qiskit Metal TransmonPocket convention)"
        ),
    )


def build_s3_geometry_legacy_approx(spec: dict[str, Any]) -> StructureGeometry:
    """Pre-Gap-1 S3 approximation, kept only as a labelled variant.

    Serpentine below an approximated pocket across an assumed 6 um gap,
    chip centred at the origin. This is NOT the notebook device; it exists
    so old reduced-scale results remain reproducible and diffable.
    """
    s = spec["parameters"]["structures"]["s3_transmon_resonator"]
    w, h = (float(v) for v in s["chip_size_um"])
    chip = Rect(x0=-w / 2, y0=-h / 2, x1=w / 2, y1=h / 2)
    gap = float(s["cpw_gap_um"])
    width = float(s["cpw_center_width_um"])
    faces, pocket, jj, note = _transmon_pocket(0.0, 0.0, s["transmon"])
    arms, top_y, _ = serpentine_arms(
        float(s["resonator_length_um"]), w, h, strip_width_um=width
    )
    shift = (pocket.y0 - gap - width / 2) - top_y
    arms = [Rect(x0=r.x0, y0=r.y0 + shift, x1=r.x1, y1=r.y1 + shift) for r in arms]
    metal = list(faces)
    metal.extend(
        MetalFace(
            role="resonator", attribute=ATTR_METAL_READOUT, polygon=r.as_polygon()
        )
        for r in arms
    )
    slot_rects = [pocket, *_slot_around(arms, gap)]
    metal.extend(_ground_faces(chip, slot_rects))
    return StructureGeometry(
        structure_id="s3_transmon_resonator_legacy_approx",
        chip=chip,
        substrate_thickness_um=float(s["substrate_thickness_um"]),
        metal=metal,
        ports=[jj],
        electrodes=["u", "b", "r", "g"],
        notes=[
            "LEGACY APPROXIMATION (not the notebook device): " + note,
            "Readout meander starts below the pocket across a 6 um coupling gap (assumption).",
        ],
    )


def build_s3_geometry(spec: dict[str, Any]) -> StructureGeometry:
    """Exact SQDMetal benchmark-3 device from the public notebook.

    Source: sqdlab/SQDMetal ``Palace_Eigenmode_Transmon_Res.ipynb`` plus
    Qiskit Metal component defaults (values frozen in the spec): chip
    2.8 x 2.0 mm centred at (0.5, 0.1) mm, size_z = -750 um;
    TransmonPocket at the origin with pad_width 425 um / pocket_height
    650 um overridden and every other default kept (pad_height 90 um,
    pad_gap 30 um, pocket_width 650 um, inductor_width 20 um, readout
    connection pad 200 um wide at loc_W=loc_H=+1 with the default
    pad_gap/pad_height/shift/extent/rise); OpenToGround at (1.75 mm, 0);
    RouteMeander 6 mm, fillet 90 um, lead start straight 100 um, spacing
    200 um, CPW 10/6 um (design-variable defaults). Ground is the chip
    minus the subtract qgeometry (pocket, connection-wire slot, route
    slot, OpenToGround box), passed to the mesher as ``cuts``.
    """
    s = spec["parameters"]["structures"]["s3_transmon_resonator"]
    t = s["transmon"]
    cp = t["connection_pad"]
    w, h = (float(v) for v in s["chip_size_um"])
    cx, cy = (float(v) for v in s["chip_center_um"])
    chip = Rect(x0=cx - w / 2, y0=cy - h / 2, x1=cx + w / 2, y1=cy + h / 2)
    # SQDMetal air box: x/y proportion 0.1 of chip size on each side,
    # z-top 1.0 x substrate thickness, z-bottom 0 (substrate on PEC floor).
    box = Rect(
        x0=chip.x0 - 0.1 * w,
        y0=chip.y0 - 0.1 * h,
        x1=chip.x1 + 0.1 * w,
        y1=chip.y1 + 0.1 * h,
    )
    width = float(s["cpw_center_width_um"])
    gap = float(s["cpw_gap_um"])
    pad_w = float(t["pad_width_um"])
    pad_h = float(t["pad_height_um"])
    pad_gap = float(t["pad_gap_um"])
    pocket_w = float(t["pocket_width_um"])
    pocket_h = float(t["pocket_height_um"])
    pad_top = Rect(
        x0=-pad_w / 2, y0=pad_gap / 2, x1=pad_w / 2, y1=pad_gap / 2 + pad_h
    )
    pad_bot = Rect(
        x0=-pad_w / 2, y0=-pad_gap / 2 - pad_h, x1=pad_w / 2, y1=-pad_gap / 2
    )
    pocket = Rect(
        x0=-pocket_w / 2, y0=-pocket_h / 2, x1=pocket_w / 2, y1=pocket_h / 2
    )
    # Readout connection pad (loc_W = loc_H = +1): rectangle centred at
    # (-pad_width/2, pad_height/2) locally, translated by
    # (pad_width_transmon/2, pad_height + pad_gap/2 + cp pad_gap).
    cp_w = float(cp["pad_width_um"])
    cp_h = float(cp["pad_height_um"])
    cp_cx = -cp_w / 2 + pad_w / 2
    cp_cy = cp_h / 2 + pad_h + pad_gap / 2 + float(cp["pad_gap_um"])
    connector_pad = Rect(
        x0=cp_cx - cp_w / 2, y0=cp_cy - cp_h / 2, x1=cp_cx + cp_w / 2, y1=cp_cy + cp_h / 2
    )
    # Connector wire centreline (TransmonPocket.make_connection_pad WKT,
    # translated by the same offset); pin = last segment, normal +x.
    wire_local: list[Point] = [
        (0.0, float(cp["pad_cpw_shift_um"]) + width / 2),
        (float(cp["pad_cpw_extent_um"]), float(cp["pad_cpw_shift_um"]) + width / 2),
        (
            (pocket_w - pad_w) / 2 - float(cp["pocket_extent_um"]),
            float(cp["pad_cpw_shift_um"]) + width / 2 + float(cp["pocket_rise_um"]),
        ),
        (
            (pocket_w - pad_w) / 2 + float(cp["cpw_extend_um"]),
            float(cp["pad_cpw_shift_um"]) + width / 2 + float(cp["pocket_rise_um"]),
        ),
    ]
    wire = [(x + pad_w / 2, y + pad_h + pad_gap / 2 + float(cp["pad_gap_um"])) for x, y in wire_local]
    start_pin = wire[-1]
    otg_x, otg_y = (float(v) for v in s["open_to_ground_um"])
    end_pin = (otg_x, otg_y)
    fillet = float(s["meander_fillet_um"])
    centerline = route_meander_centerline(
        start_pin=start_pin,
        end_pin=end_pin,
        total_length_um=float(s["resonator_length_um"]),
        fillet_um=fillet,
        lead_start_um=float(s["meander_lead_start_um"]),
        spacing_um=float(s["meander_spacing_um"]),
    )
    route_length = centerline_length_um(centerline, fillet)
    filleted = fillet_centerline(centerline, fillet, resolution=12)
    otg_cut = Rect(
        x0=otg_x,
        y0=otg_y - (width / 2 + gap),
        x1=otg_x + float(s["open_to_ground_termination_gap_um"]),
        y1=otg_y + (width / 2 + gap),
    )
    jj = PortFace(
        name="jj",
        attribute=ATTR_PORT_BASE,
        rect=Rect(
            x0=-float(t["inductor_width_um"]) / 2,
            y0=-pad_gap / 2,
            x1=float(t["inductor_width_um"]) / 2,
            y1=pad_gap / 2,
        ),
        direction="+Y",
        inductance_nh=float(t["josephson_inductance_nh"]),
        capacitance_ff=float(t["junction_capacitance_ff"]),
    )
    metal = [
        MetalFace(role="pad_upper", attribute=ATTR_METAL_SIGNAL, polygon=pad_top.as_polygon()),
        MetalFace(role="pad_lower", attribute=ATTR_METAL_LOWER_PAD, polygon=pad_bot.as_polygon()),
        MetalFace(
            role="readout_connector_pad",
            attribute=ATTR_METAL_READOUT,
            polygon=connector_pad.as_polygon(),
        ),
        MetalFace(
            role="readout_connector_wire",
            attribute=ATTR_METAL_READOUT,
            polygon=buffer_path_polygon(wire, width),
        ),
        MetalFace(
            role="resonator",
            attribute=ATTR_METAL_READOUT,
            polygon=buffer_path_polygon(filleted, width),
        ),
        # Ground plane: whole chip; the mesher subtracts `cuts` by
        # fragment classification (metal/port pieces win over cuts).
        MetalFace(role="ground", attribute=ATTR_METAL_GROUND, polygon=chip.as_polygon()),
    ]
    cuts = [
        pocket.as_polygon(),
        buffer_path_polygon(wire, width + 2 * gap),
        buffer_path_polygon(filleted, width + 2 * gap),
        otg_cut.as_polygon(),
    ]
    return StructureGeometry(
        structure_id="s3_transmon_resonator",
        chip=chip,
        substrate_thickness_um=float(s["substrate_thickness_um"]),
        metal=metal,
        ports=[jj],
        electrodes=["u", "b", "r", "g"],
        box=box,
        cuts=cuts,
        measurements={
            "chip_x0_um": chip.x0,
            "chip_x1_um": chip.x1,
            "chip_y0_um": chip.y0,
            "chip_y1_um": chip.y1,
            "box_x0_um": box.x0,
            "box_x1_um": box.x1,
            "box_y0_um": box.y0,
            "box_y1_um": box.y1,
            "pad_width_um": pad_w,
            "pad_height_um": pad_h,
            "pad_gap_um": pad_gap,
            "pocket_width_um": pocket_w,
            "pocket_height_um": pocket_h,
            "connector_pad_x0_um": connector_pad.x0,
            "connector_pad_x1_um": connector_pad.x1,
            "connector_pad_y0_um": connector_pad.y0,
            "connector_pad_y1_um": connector_pad.y1,
            "readout_pin_x_um": start_pin[0],
            "readout_pin_y_um": start_pin[1],
            "open_to_ground_x_um": otg_x,
            "route_length_um": route_length,
            "route_top_y_um": max(y for _, y in centerline),
            "route_bottom_y_um": min(y for _, y in centerline),
        },
        notes=[
            "Exact notebook geometry: chip 2.8 x 2.0 mm centred at (0.5, 0.1) mm, "
            "substrate 750 um (DesignPlanar size_z default, not overridden).",
            "TransmonPocket defaults kept except pad_width 425 um, pocket_height "
            "650 um, readout connection pad 200 um: pads 425 x 90 um, pad_gap 30 um, "
            "pocket 650 x 650 um, JJ port 20 x 30 um, LJ = 11 nH, CJ = 0.",
            "RouteMeander 6 mm from the readout connection-pad pin (425, 195) um to "
            "OpenToGround (1750, 0) um, fillet 90 um (12 pts/quarter), lead start "
            "100 um, spacing 200 um, CPW 10/6 um; ground = chip minus subtract "
            "qgeometry (pocket, wire/route slots, OpenToGround box).",
            "Air box proportions x/y 0.1, z-top 1.0 x substrate, z-bottom 0 "
            "(SQDMetal defaults); substrate footprint is the chip, not the box.",
        ],
    )


def build_s4_geometry(spec: dict[str, Any]) -> StructureGeometry:
    s = spec["parameters"]["structures"]["s4_two_transmons"]
    w, h = (float(v) for v in s["chip_size_um"])
    chip = Rect(x0=-w / 2, y0=-h / 2, x1=w / 2, y1=h / 2)
    pocket_gap = float(s["pocket_gap_um"])
    pad_w = float(s["transmon_left"]["pad_width_um"])
    cx = pad_w / 2 + pocket_gap / 2
    metal: list[MetalFace] = []
    pockets: list[Rect] = []
    ports: list[PortFace] = []
    for side, key, lj in (
        ("left", "transmon_left", 13.0),
        ("right", "transmon_right", 9.0),
    ):
        faces, pocket, jj, _ = _transmon_pocket(
            -cx if side == "left" else cx, 0.0, s[key]
        )
        jj = PortFace(
            name=f"jj_{side}",
            attribute=ATTR_PORT_BASE + (0 if side == "left" else 1),
            rect=jj.rect,
            direction=jj.direction,
            inductance_nh=lj,
            capacitance_ff=0.0,
        )
        metal.extend(faces)
        pockets.append(pocket)
        ports.append(jj)
    metal.extend(_ground_faces(chip, pockets))
    return StructureGeometry(
        structure_id="s4_two_transmons",
        chip=chip,
        substrate_thickness_um=float(s["substrate_thickness_um"]),
        metal=metal,
        ports=ports,
        notes=[
            "Pocket gap 100 um and chip 2.8 x 2.0 mm are assumptions (paper does not state them).",
            "No readout resonator: the two pockets couple directly across the pocket gap.",
        ],
    )


def build_nb_geometry(spec: dict[str, Any], resonator_id: str) -> StructureGeometry:
    s = spec["parameters"]["structures"]["nb_cpw_anchor"]
    res = next(r for r in s["resonators"] if r["id"] == resonator_id)
    width = float(s["cpw_center_width_um"])
    gap = float(s["cpw_gap_um"])
    length = float(res["length_um"])
    w = length + 2 * 400.0
    h = 2400.0
    chip = Rect(x0=-w / 2, y0=-h / 2, x1=w / 2, y1=h / 2)
    # Straight lambda/4 strip along y. The bottom end shorts to the ground
    # plane: the strip stops 100 um short of its full length and a separate
    # ground-attribute tab bridges that 100 um (same attribute as the ground
    # tiling it overlaps, so no face carries two attributes).
    strip = Rect(x0=-width / 2, y0=-length / 2 + 100.0, x1=width / 2, y1=length / 2)
    tab = Rect(
        x0=-width / 2, y0=-length / 2 - 50.0, x1=width / 2, y1=-length / 2 + 100.0
    )
    slot = Rect(
        x0=-width / 2 - gap,
        y0=-length / 2 + 100.0,
        x1=width / 2 + gap,
        y1=length / 2 + gap,
    )
    metal = [
        MetalFace(
            role="resonator", attribute=ATTR_METAL_SIGNAL, polygon=strip.as_polygon()
        ),
        MetalFace(
            role="short_tab", attribute=ATTR_METAL_GROUND, polygon=tab.as_polygon()
        ),
    ]
    metal.extend(_ground_faces(chip, [slot]))
    return StructureGeometry(
        structure_id=resonator_id,
        chip=chip,
        substrate_thickness_um=float(s["substrate_thickness_um"]),
        metal=metal,
        notes=[
            f"Length {length:.1f} um RECOVERED from the paper's simulated frequency "
            f"{res['simulated_ghz']} GHz via Eq. (1) (c = 3e8 m/s, eps_eff = 6.225).",
            "Substrate thickness 500 um is an assumption (paper does not state it).",
        ],
    )


GEOMETRY_BUILDERS = {
    "s1_single_cpw": build_s1_geometry,
    "s2_cpw_feedline": build_s2_geometry,
    "s3_transmon_resonator": build_s3_geometry,
    "s4_two_transmons": build_s4_geometry,
}


def load_spec(spec_dir: str | Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Load the frozen spec and expected results (both JSON syntax)."""
    root = Path(spec_dir)
    params_path = root / "paper_parameters.yaml"
    expected_path = root / "expected_results.json"
    if not params_path.is_file() or not expected_path.is_file():
        raise SqdmetalSpecError(f"spec files missing under {root}")
    try:
        spec = json.loads(params_path.read_text(encoding="utf-8"))
        expected = json.loads(expected_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SqdmetalSpecError(f"spec files must be JSON syntax: {exc}") from exc
    if spec.get("paper_id") != "SQDMetal_2025" or spec.get("model") != "sqdmetal_tier1":
        raise SqdmetalSpecError("unexpected paper_id/model in the SQDMetal spec")
    return spec, expected


def analytic_checks(spec: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    """First-principles cross-checks of the spec that need no solver.

    Returns a dict of named checks with computed/expected values and a pass flag.
    """
    eps_r = float(spec["parameters"]["materials"]["substrate_permittivity"])
    eps_eff = cpw_eps_eff(eps_r)
    z0, _ = cpw_z0(10.0, 6.0, eps_r)
    checks: dict[str, Any] = {}
    checks["eps_eff"] = {
        "computed": eps_eff,
        "expected": float(expected["analytic"]["eps_eff"]),
        "passed": abs(eps_eff - float(expected["analytic"]["eps_eff"])) < 1e-9,
    }
    c = SPEED_OF_LIGHT_PAPER_M_PER_S
    l10 = c / (2 * 10e9 * math.sqrt(eps_eff)) * 1e3
    checks["half_wave_10ghz_mm"] = {
        "computed": l10,
        "expected": float(expected["analytic"]["half_wave_length_10ghz_mm"]),
        "passed": abs(l10 - float(expected["analytic"]["half_wave_length_10ghz_mm"]))
        / 10.0
        < 0.002,
        "convention": "c = 3e8 m/s (paper)",
    }
    l7 = c / (2 * 7.089e9 * math.sqrt(eps_eff)) * 1e3
    checks["half_wave_7p089ghz_mm"] = {
        "computed": l7,
        "expected": float(expected["analytic"]["half_wave_length_7p089ghz_mm"]),
        "passed": abs(l7 - float(expected["analytic"]["half_wave_length_7p089ghz_mm"]))
        / 8.475
        < 0.002,
        "convention": "c = 3e8 m/s (paper)",
    }
    checks["cpw_z0_10_6_ohm"] = {
        "computed": z0,
        "expected": float(expected["analytic"]["cpw_z0_10_6_um_eps_11_45_ohm"]),
        "passed": abs(z0 - 50.0) / 50.0 <= 0.02,
        "note": "10/6 um is ~50 ohm; at eps_r = 11.45 the AGM value is 50.94 ohm.",
    }
    # Recompute the paper's stated percentage differences from the 3-decimal
    # table values; allow 0.02 percentage points for table rounding (the
    # worst case is Nb resonator 3: recomputed 0.178% vs stated 0.19%).
    worst = 0.0
    for row in expected["eigenmode_table_i"]["rows"]:
        p = float(row["palace_amr_o2_ghz"])
        for key, stated in (
            ("comsol_ghz", "palace_amr_o2_vs_comsol_percent"),
            ("ansys_ghz", "palace_amr_o2_vs_hfss_percent"),
        ):
            recomputed = abs(p - float(row[key])) / float(row[key]) * 100.0
            worst = max(worst, abs(recomputed - float(row[stated])))
    for row in expected["capacitance_table_ii"]["rows"]:
        p = float(row["palace_amr_o2_ff"])
        for key, stated in (
            ("comsol_ff", "comsol_vs_palace_percent"),
            ("ansys_q3d_ff", "ansys_q3d_vs_palace_percent"),
        ):
            recomputed = abs(float(row[key]) - p) / p * 100.0
            worst = max(worst, abs(recomputed - float(row[stated])))
    for row in expected["nb_table_iii"]["rows"]:
        recomputed = (
            abs(float(row["simulated_ghz"]) - float(row["measured_ghz"]))
            / float(row["measured_ghz"])
            * 100.0
        )
        worst = max(worst, abs(recomputed - float(row["difference_percent"])))
    checks["table_percent_recomputation"] = {
        "worst_deviation_percentage_points": worst,
        "passed": worst <= 0.02,
        "note": "Tables I-III are quoted to 3 decimals; recomputation noise up to 0.02 pp is expected.",
    }
    return checks


# ---------------------------------------------------------------------------
# Meshing (Gmsh, lazy import: prepare-only runs work without gmsh)
# ---------------------------------------------------------------------------


class MeshResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: str
    runtime_seconds: float
    element_count: int
    minimum_quality: float
    mean_quality: float
    dof_estimate: int


def _nedelec_dofs_per_tet(order: int) -> int:
    # First-kind Nedelec dofs per tetrahedron: p(p+2)(p+3)/2.
    return order * (order + 2) * (order + 3) // 2


def mesh_structure(
    geometry: StructureGeometry,
    model: FEMModel,
    output_path: str | Path,
    *,
    solver_order: int = 2,
) -> MeshResult:
    """Build the tetrahedral mesh for one structure with Gmsh (OCC kernel).

    Boxes follow the paper/SQDMetal: the substrate (chip footprint only,
    not the box footprint) sits on the floor of a PEC box whose lateral
    margin is 10% of the chip size on each side and whose lid is one
    substrate thickness above the chip. Ground subtract polygons
    (``geometry.cuts``) are fragmented against the metal/port faces; a
    resulting piece is classified by fragment-mapping membership with
    priority port > non-ground metal > ground, and pieces in a cut but in
    no metal/port face are dropped (dielectric gap).
    """
    try:
        import gmsh
    except (ImportError, OSError) as exc:
        raise RuntimeError(
            "gmsh Python bindings are required for the Palace mesh "
            f"(import failed: {exc})"
        ) from exc

    target = Path(output_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    chip = geometry.chip
    t = geometry.substrate_thickness_um
    box = geometry.box or Rect(
        x0=chip.x0 - 0.1 * (chip.x1 - chip.x0),
        y0=chip.y0 - 0.1 * (chip.y1 - chip.y0),
        x1=chip.x1 + 0.1 * (chip.x1 - chip.x0),
        y1=chip.y1 + 0.1 * (chip.y1 - chip.y0),
    )
    sizes = {item.target: item.characteristic_length for item in model.mesh.refinements}
    edge_size = sizes.get("cpw_conductor_edges", 2.0)
    growth = {
        item.target: item.growth_distance for item in model.mesh.refinements
    }
    edge_distance = growth.get("cpw_conductor_edges", 60.0)
    bulk_size = model.mesh.characteristic_length

    started = time.perf_counter()
    process_path = os.environ.get("PATH")
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("General.NumThreads", 1)
        gmsh.option.setNumber("Mesh.MaxNumThreads3D", 1)
        gmsh.option.setNumber("Mesh.RandomFactor", 0)
        gmsh.option.setNumber("Mesh.MshFileVersion", 2.2)
        gmsh.option.setNumber("Mesh.Binary", 0)
        gmsh.model.add(model.name)
        occ = gmsh.model.occ
        # Substrate is the chip footprint; vacuum fills the rest of the box
        # (upper slab plus the lower side tiles around the chip).
        substrate = occ.addBox(chip.x0, chip.y0, -t, chip.x1 - chip.x0, chip.y1 - chip.y0, t)
        vacuum_upper = occ.addBox(box.x0, box.y0, 0.0, box.x1 - box.x0, box.y1 - box.y0, t)
        volume_inputs = [(3, substrate), (3, vacuum_upper)]
        volume_attributes = [ATTR_SUBSTRATE, ATTR_VACUUM]
        for tile in subtract_rects(box, [chip]):
            tag = occ.addBox(tile.x0, tile.y0, -t, tile.x1 - tile.x0, tile.y1 - tile.y0, t)
            volume_inputs.append((3, tag))
            volume_attributes.append(ATTR_VACUUM)

        def _surface(polygon: list[tuple[float, float]]) -> tuple[int, int]:
            cleaned: list[tuple[float, float]] = []
            for point in polygon:
                if not cleaned or math.dist(point, cleaned[-1]) > 1e-9:
                    cleaned.append(point)
            if len(cleaned) > 1 and math.dist(cleaned[0], cleaned[-1]) <= 1e-9:
                cleaned.pop()
            points = [occ.addPoint(x, y, 0.0) for x, y in cleaned]
            wire = occ.addWire(
                [
                    occ.addLine(points[i], points[(i + 1) % len(points)])
                    for i in range(len(points))
                ]
            )
            return (2, occ.addPlaneSurface([wire]))

        metal_inputs = [_surface(face.polygon) for face in geometry.metal]
        metal_attributes = [face.attribute for face in geometry.metal]
        port_inputs = [_surface(port.rect.as_polygon()) for port in geometry.ports]
        port_attributes = [port.attribute for port in geometry.ports]
        cut_inputs = [_surface(cut) for cut in geometry.cuts]

        _, mapping = occ.fragment(
            volume_inputs,
            metal_inputs + port_inputs + cut_inputs,
            removeObject=True,
            removeTool=True,
        )
        occ.synchronize()

        def _faces_of(mapped: list[tuple[int, int]]) -> set[int]:
            return {tag for dim, tag in mapped if dim == 2}

        # Classify each fragmented z=0 piece by which inputs it came from.
        # Priority: port > non-ground metal > ground; cut-only pieces are
        # dielectric gaps and get no physical group.
        n_vol = len(volume_inputs)
        metal_piece_attrs: dict[int, set[int]] = {}
        for attr, mapped in zip(
            metal_attributes, mapping[n_vol : n_vol + len(metal_inputs)]
        ):
            for tag in _faces_of(mapped):
                metal_piece_attrs.setdefault(tag, set()).add(attr)
        port_piece_attrs: dict[int, set[int]] = {}
        for attr, mapped in zip(
            port_attributes,
            mapping[n_vol + len(metal_inputs) : n_vol + len(metal_inputs) + len(port_inputs)],
        ):
            for tag in _faces_of(mapped):
                port_piece_attrs.setdefault(tag, set()).add(attr)
        metal_surfaces: dict[int, list[int]] = {}
        for tag, attrs in metal_piece_attrs.items():
            if tag in port_piece_attrs:
                continue
            non_ground = attrs - {ATTR_METAL_GROUND}
            chosen = min(non_ground) if non_ground else ATTR_METAL_GROUND
            # A ground piece inside a cut is a dielectric gap: it is in the
            # ground face and a cut, but in no non-ground metal face. Such
            # pieces are exactly the ground-only pieces when cuts exist and
            # the piece also appears in a cut mapping (checked below).
            metal_surfaces.setdefault(chosen, []).append(tag)
        if cut_inputs:
            cut_pieces: set[int] = set()
            for mapped in mapping[n_vol + len(metal_inputs) + len(port_inputs) :]:
                cut_pieces |= _faces_of(mapped)
            ground_tags = metal_surfaces.get(ATTR_METAL_GROUND, [])
            metal_surfaces[ATTR_METAL_GROUND] = [
                tag for tag in ground_tags if tag not in cut_pieces
            ]
        port_surfaces: dict[int, list[int]] = {}
        for tag, attrs in port_piece_attrs.items():
            port_surfaces.setdefault(min(attrs), []).append(tag)
        metal_surfaces = {a: sorted(set(v)) for a, v in metal_surfaces.items() if v}
        port_surfaces = {a: sorted(set(v)) for a, v in port_surfaces.items() if v}
        if not metal_surfaces:
            raise RuntimeError("Gmsh projection produced no metal surfaces")
        for attr, tags in port_surfaces.items():
            if not tags:
                raise RuntimeError(
                    f"Gmsh projection produced no faces for port attribute {attr}"
                )

        volume_tags = sorted(tag for dim, tag in gmsh.model.getEntities(3) if dim == 3)
        volume_groups: dict[int, list[int]] = {ATTR_SUBSTRATE: [], ATTR_VACUUM: []}
        for attribute, mapped in zip(volume_attributes, mapping[: len(volume_inputs)]):
            volume_groups[attribute].extend(tag for dim, tag in mapped if dim == 3)
        volume_groups = {a: sorted(set(v)) for a, v in volume_groups.items()}

        boundary_counts: dict[int, int] = {}
        for tag in volume_tags:
            for dim, surface in gmsh.model.getBoundary([(3, tag)], oriented=False):
                if dim == 2:
                    boundary_counts[surface] = boundary_counts.get(surface, 0) + 1
        all_metal = {tag for tags in metal_surfaces.values() for tag in tags}
        all_ports = {tag for tags in port_surfaces.values() for tag in tags}
        package: list[int] = []
        lid: list[int] = []
        tol = 1e-6
        for surface, count in sorted(boundary_counts.items()):
            if surface in all_metal or surface in all_ports:
                continue
            bbox = gmsh.model.getBoundingBox(2, surface)
            on_z0 = abs(bbox[2]) < tol and abs(bbox[5]) < tol
            if on_z0 and count >= 2:
                # Substrate/vacuum interface face: internal, not a package
                # boundary; the mesh does not refine it (see the note at the
                # conductor-edge threshold below).
                continue
            elif count == 1 and abs(bbox[5] - t) < tol:
                lid.append(surface)
            elif count == 1:
                package.append(surface)

        physical: list[tuple[int, int, list[int], str]] = [
            (3, ATTR_SUBSTRATE, volume_groups[ATTR_SUBSTRATE], "substrate"),
            (3, ATTR_VACUUM, volume_groups[ATTR_VACUUM], "vacuum"),
            *(
                (2, attr, tags, f"metal_{attr}")
                for attr, tags in sorted(metal_surfaces.items())
            ),
            *(
                (2, attr, tags, f"port_{attr}")
                for attr, tags in sorted(port_surfaces.items())
            ),
            (2, ATTR_PACKAGE_WALLS, package, "package_walls"),
            (2, ATTR_PACKAGE_LID, lid, "lid"),
        ]
        for dimension, attribute, tags, name in physical:
            if not tags:
                raise RuntimeError(f"Gmsh projection produced no entities for {name}")
            gmsh.model.addPhysicalGroup(dimension, tags, attribute)
            gmsh.model.setPhysicalName(dimension, attribute, name)

        # Refine around non-ground conductor edges only: the CPW gap sits
        # between a signal edge and the facing ground edge, so the signal
        # threshold (distance >= gap) already covers it, while ground-only
        # edges (pocket boundary, chip perimeter, slot far side) would
        # double the refined tube volume for no field accuracy.
        # Gap-1 test 3c (ch. 23 §4.6) challenges exactly that claim: when
        # the FEM model declares the test-3c refinements, the ground
        # edges get their own tube (same size/distance as the signal
        # tube) and ALL metal edges get a fine gap tube (size =
        # gap_local_refine_um). Both are off by default, so every
        # existing ladder is unchanged.
        signal_surfaces = {
            tag
            for attr, tags in metal_surfaces.items()
            if attr != ATTR_METAL_GROUND
            for tag in tags
        }
        ground_surfaces = set(metal_surfaces.get(ATTR_METAL_GROUND, []))
        metal_curves = sorted(
            {
                tag
                for surface in signal_surfaces or all_metal
                for dim, tag in gmsh.model.getBoundary([(2, surface)], oriented=False)
                if dim == 1
            }
        )
        ground_curves = sorted(
            {
                tag
                for surface in ground_surfaces
                for dim, tag in gmsh.model.getBoundary([(2, surface)], oriented=False)
                if dim == 1
            }
        )
        all_metal_curves = sorted(
            {
                tag
                for surface in all_metal
                for dim, tag in gmsh.model.getBoundary([(2, surface)], oriented=False)
                if dim == 1
            }
        )
        fields: list[int] = []

        def threshold(
            *,
            curves: list[int] | None = None,
            surfaces: list[int] | None = None,
            size: float,
            distance: float,
        ) -> None:
            if not curves and not surfaces:
                return
            distance_field = gmsh.model.mesh.field.add("Distance")
            if curves:
                gmsh.model.mesh.field.setNumbers(distance_field, "CurvesList", curves)
            if surfaces:
                gmsh.model.mesh.field.setNumbers(
                    distance_field, "SurfacesList", surfaces
                )
            field = gmsh.model.mesh.field.add("Threshold")
            gmsh.model.mesh.field.setNumber(field, "InField", distance_field)
            gmsh.model.mesh.field.setNumber(field, "SizeMin", size)
            gmsh.model.mesh.field.setNumber(field, "SizeMax", bulk_size)
            gmsh.model.mesh.field.setNumber(
                field, "DistMin", min(max(size * 2.0, 1.0), distance * 0.8)
            )
            gmsh.model.mesh.field.setNumber(field, "DistMax", distance)
            fields.append(field)

        # ONLY the conductor-edge threshold by default. Measured on S1 (2026-12-02):
        # uniform bulk 1,289 tets; + this threshold 44,767 tets at scale 6;
        # the full field set (gap boxes + interface + transition thresholds)
        # produced 1,025,618 tets / 20.5M DoF at the same scale -- 10x over
        # the 2M DoF cap -- so the extra fields are dropped. The trade-off is
        # documented in the benchmark doc: the gap is resolved only to
        # edge_size and the substrate/vacuum interface is bulk-sized away
        # from the metal. A surface threshold on all metal would refine a
        # slab around the full-chip ground plane at gap size (millions of
        # elements); the ground plane gets the edge threshold instead.
        # The test-3c thresholds below are the explicit exception: they
        # are declared in the FEM model only when the run opts in, and
        # their cost is measured (DoF estimate) before any solve.
        threshold(curves=metal_curves, size=edge_size, distance=edge_distance)
        ground_size = sizes.get("ground_conductor_edges")
        if ground_size is not None:
            threshold(
                curves=ground_curves,
                size=ground_size,
                distance=growth.get("ground_conductor_edges", edge_distance),
            )
        gap_size = sizes.get("gap_local_refinement")
        if gap_size is not None:
            threshold(
                curves=all_metal_curves,
                size=gap_size,
                distance=growth.get("gap_local_refinement", 4.0 * gap_size),
            )
        if fields:
            minimum = gmsh.model.mesh.field.add("Min")
            gmsh.model.mesh.field.setNumbers(minimum, "FieldsList", fields)
            gmsh.model.mesh.field.setAsBackgroundMesh(minimum)

        # The global minimum must admit the finest requested threshold:
        # MeshSizeMin = edge_size silently clamps a 2 um gap field to
        # 20 um (Gap-1 test-3c measurement: gap 2/3/4 um meshes came out
        # byte-identical to the ground-tube-only mesh until this was
        # lowered). Defaults to edge_size, so existing ladders are
        # unchanged.
        mesh_size_min = edge_size
        gap_size_applied = sizes.get("gap_local_refinement")
        if gap_size_applied is not None:
            mesh_size_min = min(mesh_size_min, gap_size_applied)
        gmsh.option.setNumber("Mesh.MeshSizeMin", mesh_size_min)
        gmsh.option.setNumber("Mesh.MeshSizeMax", bulk_size)
        gmsh.option.setNumber("Mesh.Algorithm3D", 10)
        gmsh.model.mesh.generate(3)
        types, element_tags, _ = gmsh.model.mesh.getElements(3)
        tetra_tags: list[int] = []
        for element_type, tags in zip(types, element_tags):
            name = gmsh.model.mesh.getElementProperties(element_type)[0].lower()
            if "tetra" in name:
                tetra_tags.extend(int(tag) for tag in tags)
        if not tetra_tags:
            raise RuntimeError("Gmsh generated no tetrahedra")
        qualities = list(gmsh.model.mesh.getElementQualities(tetra_tags, "minSICN"))
        if not qualities:
            raise RuntimeError("Gmsh returned no tetrahedron quality metrics")
        gmsh.write(str(target))
        return MeshResult(
            path=str(target),
            runtime_seconds=time.perf_counter() - started,
            element_count=len(tetra_tags),
            minimum_quality=float(min(qualities)),
            mean_quality=float(sum(qualities) / len(qualities)),
            dof_estimate=len(tetra_tags) * _nedelec_dofs_per_tet(solver_order),
        )
    finally:
        try:
            gmsh.finalize()
        finally:
            if process_path is None:
                os.environ.pop("PATH", None)
            else:
                os.environ["PATH"] = process_path


# ---------------------------------------------------------------------------
# FEM model and Palace configs
# ---------------------------------------------------------------------------


def structure_fem_model(
    geometry: StructureGeometry,
    spec: dict[str, Any],
    *,
    mesh_scale: float,
    solver_order: int,
    mode_count: int,
    target_ghz: float,
    gap_local_refine_um: float | None = None,
    include_ground_edges: bool = False,
) -> FEMModel:
    """Project one structure's geometry into the typed FEM IR.

    ``gap_local_refine_um`` / ``include_ground_edges`` are the Gap-1
    test-3c local-refinement switches (ch. 23 §4.6): at fixed global
    ``mesh_scale`` they add a fine threshold on the gap edges (size =
    ``gap_local_refine_um``, tube radius 4x that size so the whole 6 um
    CPW gap lies inside the refined tube) and re-include the ground
    conductor edges in the edge tube (reverting commit 94eea57's
    signal-only restriction for this run). Both default off, so every
    existing ladder is unchanged.
    """
    if mesh_scale <= 0:
        raise ValueError("mesh_scale must be positive")
    if gap_local_refine_um is not None and gap_local_refine_um <= 0:
        raise ValueError("gap_local_refine_um must be positive")
    eps_r = float(spec["parameters"]["materials"]["substrate_permittivity"])
    bulk = 200.0 * mesh_scale
    refinements = [
        LocalRefinement(
            target="cpw_conductor_edges",
            characteristic_length=2.0 * mesh_scale,
            # Threshold distance scales with the ladder (floor 24 um so
            # the 6 um CPW gap stays inside the refined tube at fine
            # scales); a fixed 60 um tube made fine meshes explode.
            growth_distance=max(24.0, 8.0 * mesh_scale),
        ),
        LocalRefinement(
            target="cpw_gaps",
            characteristic_length=1.5 * mesh_scale,
            growth_distance=80.0,
        ),
        LocalRefinement(
            target="substrate_vacuum_interface",
            characteristic_length=8.0 * mesh_scale,
            growth_distance=160.0,
        ),
        LocalRefinement(
            target="metal_substrate_interface",
            characteristic_length=8.0 * mesh_scale,
            growth_distance=80.0,
        ),
        LocalRefinement(
            target="metal_air_interface",
            characteristic_length=8.0 * mesh_scale,
            growth_distance=80.0,
        ),
        LocalRefinement(
            target="mesh_transition_buffer",
            characteristic_length=30.0 * mesh_scale,
            growth_distance=300.0,
        ),
    ]
    if include_ground_edges:
        refinements.append(
            LocalRefinement(
                target="ground_conductor_edges",
                characteristic_length=2.0 * mesh_scale,
                growth_distance=max(24.0, 8.0 * mesh_scale),
            )
        )
    if gap_local_refine_um is not None:
        refinements.append(
            LocalRefinement(
                target="gap_local_refinement",
                characteristic_length=gap_local_refine_um,
                growth_distance=4.0 * gap_local_refine_um,
            )
        )
    mesh = MeshControl(
        characteristic_length=bulk,
        min_element_quality=0.01,
        refinements=refinements,
    )
    metal_attrs = sorted({face.attribute for face in geometry.metal})
    role_by_attr = {face.attribute: face.role for face in geometry.metal}
    surfaces = [
        Surface(
            name=f"metal_{role_by_attr[a]}",
            attribute=a,
            kind="pec",
            role="superconducting_metal",
        )
        for a in metal_attrs
    ]
    surfaces.append(
        Surface(
            name="package_walls",
            attribute=ATTR_PACKAGE_WALLS,
            kind="pec",
            role="package_wall",
        )
    )
    surfaces.append(
        Surface(name="lid", attribute=ATTR_PACKAGE_LID, kind="pec", role="lid")
    )
    lumped = [
        LumpedPort(
            name=port.name,
            index=i + 1,
            attribute=port.attribute,
            impedance_ohm=port.resistance_ohm if port.resistance_ohm else 50.0,
            direction=port.direction,
        )
        for i, port in enumerate(geometry.ports)
    ]
    mesh_regions = [
        MeshRegion(name="cpw_conductor_edges", kind="conductor_edge", dimension=1),
        MeshRegion(name="cpw_gaps", kind="cpw_gap", dimension=2),
        MeshRegion(
            name="substrate_vacuum_interface",
            kind="dielectric_interface",
            dimension=2,
        ),
        MeshRegion(
            name="metal_substrate_interface",
            kind="dielectric_interface",
            dimension=2,
        ),
        MeshRegion(
            name="metal_air_interface", kind="dielectric_interface", dimension=2
        ),
        MeshRegion(name="mesh_transition_buffer", kind="custom", dimension=3),
    ]
    if include_ground_edges:
        mesh_regions.append(
            MeshRegion(name="ground_conductor_edges", kind="conductor_edge", dimension=1)
        )
    if gap_local_refine_um is not None:
        mesh_regions.append(
            MeshRegion(name="gap_local_refinement", kind="conductor_edge", dimension=1)
        )
    return FEMModel(
        name=f"sqdmetal_{geometry.structure_id}_scale_{mesh_scale:g}",
        length_unit_m=1e-6,
        materials=[
            Material(name="silicon", permittivity=eps_r, loss_tangent=0.0),
            Material(name="vacuum", permittivity=1.0),
        ],
        volumes=[
            Volume(
                name="substrate",
                attribute=ATTR_SUBSTRATE,
                material="silicon",
                role="substrate",
                postprocess_energy=True,
            ),
            Volume(
                name="vacuum",
                attribute=ATTR_VACUUM,
                material="vacuum",
                role="vacuum",
                postprocess_energy=True,
            ),
        ],
        surfaces=surfaces,
        lumped_ports=lumped,
        mesh_regions=mesh_regions,
        mesh=mesh,
        eigenmode=EigenmodeSolve(
            mode_count=mode_count,
            target_frequency_ghz=target_ghz,
            tolerance=1e-8,
            element_order=solver_order,
            linear_tolerance=1e-8,
            linear_max_iterations=200,
        ),
    )


def build_structure_eigenmode_config(
    model: FEMModel,
    geometry: StructureGeometry,
    *,
    mesh_filename: str,
    output_dir: str,
) -> dict[str, Any]:
    """Eigenmode config, with JJ lumped ports carrying L (and C when given).

    ``FEMModel.to_palace_eigenmode_config`` only knows a resistive port, so
    the resistive entry is replaced for inductive (JJ) ports: Palace
    LumpedPort entries take optional ``R``/``L``/``C`` in SI units
    (https://awslabs.github.io/palace/v0.16.0/config/boundaries/). The
    paper omits the junction capacitance (CJ = 0), so no ``C`` is emitted
    unless the caller sets one.
    """
    config = build_eigenmode_config(
        model, mesh_filename=mesh_filename, output_dir=output_dir, activate_ports=True
    )
    # SQDMetal's eigenmode config uses a SuperLU direct linear solver
    # (FGMRES), but on a 4-vCPU GitHub runner it did not finish a
    # ~600k-DoF solve in 1800 s (Gap-1 run 47695577742: first solve hit
    # the timeout; SuperLU is viable on SQDMetal's 105-CPU HPC, not
    # here). The harness default AMG preconditioner (``Default``) did
    # converge the eigenvalues within 1800 s at 606k DoF in run
    # 47662403195, so it is kept. Field output is disabled (Save = 0,
    # no Paraview/grid-function): the notebook saves 3 solutions for
    # EPR/visualisation, which Gap 1 does not use and which cost ~92 s
    # CPU + memory per solve.
    config["Solver"]["Eigenmode"]["Save"] = 0
    config["Problem"]["OutputFormats"] = {"GridFunction": False, "Paraview": False}
    entries = config.get("Boundaries", {}).get("LumpedPort", [])
    for entry, port in zip(entries, geometry.ports):
        if port.inductance_nh is not None:
            entry.pop("R", None)
            entry["L"] = port.inductance_nh * 1e-9
            if port.capacitance_ff:
                entry["C"] = port.capacitance_ff * 1e-15
    return config


# Electrode attributes for the S3 electrostatic run (Table II electrodes).
ELECTRODE_ATTRIBUTES = {
    "u": ATTR_METAL_SIGNAL,
    "b": ATTR_METAL_LOWER_PAD,
    "r": ATTR_METAL_READOUT,
    "g": ATTR_METAL_GROUND,
}


def build_electrostatic_config(
    *,
    mesh_filename: str,
    output_dir: str,
    solver_order: int,
    terminals: list[str],
) -> dict[str, Any]:
    """Electrostatic config following the Palace spheres example and SQDMetal.

    Terminals are the Table II electrodes; the package walls and lid are the
    zero-voltage ground. Capacitances are read from ``postpro/terminal-Cm.csv``
    (mutual) with fallback to ``postpro/terminal-C.csv`` (Maxwell).
    """
    terminal_entries = [
        {"Index": i + 1, "Attributes": [ELECTRODE_ATTRIBUTES[name]]}
        for i, name in enumerate(terminals)
    ]
    return {
        "Problem": {"Type": "Electrostatic", "Verbose": 2, "Output": output_dir},
        "Model": {"Mesh": mesh_filename, "L0": 1e-6},
        "Domains": {
            "Materials": [
                {"Attributes": [ATTR_VACUUM], "Permeability": 1.0, "Permittivity": 1.0},
                {
                    "Attributes": [ATTR_SUBSTRATE],
                    "Permeability": 1.0,
                    "Permittivity": 11.45,
                },
            ]
        },
        "Boundaries": {
            "Ground": {"Attributes": [ATTR_PACKAGE_WALLS, ATTR_PACKAGE_LID]},
            "Terminal": terminal_entries,
            "Postprocessing": {
                "SurfaceFlux": [
                    {
                        "Index": i + 1,
                        "Attributes": [ELECTRODE_ATTRIBUTES[name]],
                        "Type": "Electric",
                    }
                    for i, name in enumerate(terminals)
                ]
            },
        },
        "Solver": {
            "Order": solver_order,
            "Electrostatic": {"Save": len(terminal_entries)},
            "Linear": {
                "Type": "BoomerAMG",
                "KSPType": "CG",
                "Tol": 1e-8,
                "MaxIts": 200,
            },
        },
    }


# ---------------------------------------------------------------------------
# Palace output parsing
# ---------------------------------------------------------------------------

_DOF_RE = re.compile(r"ND \(p = \d+\):\s+([\d,]+)")
_DOF_FALLBACK_RE = re.compile(r"global unknowns = ([\d,]+)")


def parse_palace_dof(stdout_text: str) -> int | None:
    """Extract the assembled ND DoF from a Palace log, if present.

    Palace prints ``H1 (p = 2): ..., ND (p = 2): 606088, RT ...``; the ND
    count is the eigenmode DoF. (The multigrid ``Level 0 (p = 1)`` line is
    the coarse level, not the DoF.)
    """
    match = _DOF_RE.search(stdout_text) or _DOF_FALLBACK_RE.search(stdout_text)
    if match is None:
        return None
    return int(match.group(1).replace(",", ""))


def parse_capacitance_matrix(postpro_dir: Path) -> dict[tuple[int, int], float] | None:
    """Read the mutual capacitance matrix (F) from Palace electrostatic output."""
    for filename in ("terminal-Cm.csv", "terminal-C.csv"):
        path = postpro_dir / filename
        if not path.is_file():
            continue
        rows: dict[tuple[int, int], float] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            cells = [c.strip() for c in line.split(",") if c.strip()]
            if len(cells) < 2:
                continue
            try:
                i = int(float(cells[0]))
            except ValueError:
                continue  # header row
            for j, cell in enumerate(cells[1:], start=1):
                try:
                    rows[(i, j)] = float(cell)
                except ValueError:
                    continue
        return rows or None
    return None


def fit_extrapolation(points: list[tuple[int, float]]) -> dict[str, Any] | None:
    """Least-squares fit of value vs m = DoF^(-1/3); returns the m -> 0 limit.

    Pure-Python closed form for a straight line; no numpy dependency.
    """
    if len(points) < 2:
        return None
    xs = [dof ** (-1.0 / 3.0) for dof, _ in points]
    ys = [value for _, value in points]
    n = float(len(points))
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 0:
        return None
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    intercept = my - slope * mx
    ss_tot = sum((y - my) ** 2 for y in ys)
    ss_res = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 1.0
    return {
        "extrapolated": intercept,
        "slope": slope,
        "r_squared": r2,
        "n_points": len(points),
        "last_change_percent": abs(ys[-1] - ys[-2]) / abs(ys[-2]) * 100.0
        if len(ys) >= 2 and ys[-2]
        else None,
    }


def parse_port_participations(postpro_dir: Path) -> list[float] | None:
    """JJ lumped-port energy participations per mode from ``port-EPR.csv``.

    Single-port structures only (S3); returns None otherwise. The qubit
    mode has |p| ~ 0.992 and the resonator mode |p| ~ 0.0028 (paper EPR
    example), while a third mode crossing near the resonator has
    |p| ~ 1e-4 — sorted frequency order alone misidentifies f_res when
    the two cross between mesh scales (observed in Gap-1 run
    47662403195: resonator is mode 2 at scale 14, mode 3 at scale 10).
    """
    path = postpro_dir / "port-EPR.csv"
    if not path.is_file():
        return None
    rows = [
        [cell.strip() for cell in line.split(",") if cell.strip()]
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    rows = [row for row in rows if row]
    if len(rows) < 2 or len(rows[0]) != 2:
        return None
    values: list[float] = []
    for row in rows[1:]:
        try:
            values.append(float(row[1]))
        except (ValueError, IndexError):
            return None
    return values or None


def order_modes_by_participation(
    frequencies_ghz: list[float], participations: list[float] | None
) -> tuple[list[float], list[float] | None]:
    """Order modes [qubit, resonator, rest...] by JJ participation.

    Without participations (or a length mismatch) frequencies are sorted
    ascending, the previous behaviour.
    """
    if participations is None or len(participations) != len(frequencies_ghz):
        return sorted(frequencies_ghz), participations
    order = sorted(
        range(len(frequencies_ghz)),
        key=lambda i: abs(participations[i]),
        reverse=True,
    )
    return (
        [frequencies_ghz[i] for i in order],
        [participations[i] for i in order],
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# Run orchestration
# ---------------------------------------------------------------------------


class SqdmetalTier1Result(BaseModel):
    model_config = ConfigDict(frozen=True)

    result_schema: str = "textlayout.sqdmetal-tier1-result.v1"
    status: str
    spec_sha256: str
    expected_sha256: str
    analytic_checks: dict[str, Any]
    palace: dict[str, Any]
    structures: dict[str, Any]
    notes: list[str] = Field(default_factory=list)


def _run_eigenmode_attempt(
    capability: PalaceCapability,
    run_dir: Path,
    *,
    timeout_seconds: float,
    processes: int,
    max_rss_gib: float,
    expected_gmres_systems: int | None = None,
    extra_args: list[str] | None = None,
) -> dict[str, Any]:
    """One Palace eigenmode solve in ``run_dir`` (F6), classified on return.

    ``run_dir`` must already hold ``palace.json`` (and the mesh). Runs Palace,
    writes ``run_outcome.json`` next to the logs, and parses ``eig.csv`` when
    present. The returned dict carries the run, the classification, the
    parsed modes (``None`` when no parseable ``eig.csv`` exists), the
    frequency-ordered JJ participations (``None`` when ``port-EPR.csv`` is
    absent), and the DoF parsed from stdout. It never raises for a failed
    solve: a failed solve is a classified outcome, not an exception.

    A rerun in the same output directory must not inherit the previous
    attempt's post-processing output: a failed Palace invocation that
    writes nothing would otherwise be classified CONVERGED on stale
    frequencies (and participations) from a different mesh/configuration
    (Codex PR #136). The ``postpro`` directory is therefore removed up
    front; anything present afterwards was written by this attempt.
    ``palace.stdout.txt``/``palace.stderr.txt`` are truncated by
    ``run_palace`` itself, and ``run_outcome.json`` is overwritten below.
    """
    postpro_dir = run_dir / "postpro"
    if postpro_dir.is_dir():
        shutil.rmtree(postpro_dir)
    elif postpro_dir.exists():
        postpro_dir.unlink()
    run = run_palace(
        capability,
        run_dir / "palace.json",
        cwd=run_dir,
        timeout_seconds=timeout_seconds,
        processes=processes,
        max_rss_bytes=int(max_rss_gib * 1024**3),
        extra_args=extra_args,
    )
    stdout_text = (run_dir / "palace.stdout.txt").read_text(encoding="utf-8", errors="replace")
    stderr_text = (run_dir / "palace.stderr.txt").read_text(encoding="utf-8", errors="replace")
    eig_csv = run_dir / "postpro" / "eig.csv"
    modes: list[Any] | None = None
    parse_reason: str | None = None
    if eig_csv.is_file():
        try:
            modes = parse_eigenmodes(eig_csv)
        except PalaceOutputError as exc:
            parse_reason = str(exc)
    outcome: RunOutcomeRecord = classify_run_outcome(
        return_code=run.return_code,
        timed_out=run.timed_out,
        cancelled=run.cancelled,
        resource_limit_terminated=run.resource_limit_terminated,
        termination_reason=run.termination_reason,
        eig_csv_present=eig_csv.is_file(),
        eig_csv_parseable=modes is not None,
        eig_modes=len(modes) if modes is not None else None,
        stdout_text=stdout_text,
        stderr_text=stderr_text,
        wall_seconds=run.runtime_seconds,
        expected_gmres_systems=expected_gmres_systems,
    )
    write_run_outcome(run_dir / "run_outcome.json", outcome)
    return {
        "run": run,
        "outcome": outcome,
        "dof": parse_palace_dof(stdout_text),
        "return_code": run.return_code,
        "runtime_seconds": run.runtime_seconds,
        "modes": modes,
        "parse_reason": parse_reason,
        "participations": parse_port_participations(run_dir / "postpro"),
    }


def _palace_dry_run(
    capability: PalaceCapability, config_path: Path, cwd: Path
) -> tuple[bool, str]:
    if capability.executable is None:
        return False, "no Palace executable"
    try:
        completed = subprocess.run(
            [capability.executable, "--dry-run", config_path.name],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=300,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"dry-run failed to launch: {exc}"
    tail = (completed.stdout + completed.stderr)[-2000:]
    return completed.returncode == 0, tail


def _structure_targets(
    spec: dict[str, Any], structure_id: str
) -> tuple[int, float, list[float]]:
    s = spec["parameters"]["structures"][structure_id]
    if structure_id == "s3_transmon_resonator":
        targets = [float(v) for v in s["target_frequencies_ghz"]]
        # Notebook solver settings: starting_freq 5.5 GHz, 3 modes; the
        # first two sorted modes are f_qubit/f_res (EPR uses modes [1, 2]).
        return int(s["modes"]), float(s.get("starting_frequency_ghz", targets[0])), targets
    if structure_id == "s4_two_transmons":
        targets = [float(v) for v in s["target_frequencies_ghz"]]
        return int(s["modes"]), targets[0], targets
    if structure_id.startswith("nb"):
        res = next(
            r
            for r in spec["parameters"]["structures"]["nb_cpw_anchor"]["resonators"]
            if r["id"] == structure_id
        )
        return 1, float(res["simulated_ghz"]), [float(res["simulated_ghz"])]
    return (
        int(s["modes"]),
        float(s["target_frequency_ghz"]),
        [float(s["target_frequency_ghz"])],
    )


def run_sqdmetal_tier1(
    out_dir: str | Path,
    *,
    spec_dir: str | Path | None = None,
    structures: tuple[str, ...] = (
        "s1_single_cpw",
        "s2_cpw_feedline",
        "s3_transmon_resonator",
        "s4_two_transmons",
        "nb_cpw_anchor",
    ),
    mesh_scales: tuple[float, ...] = (14.0, 12.0, 10.0),
    solver_order: int = 2,
    refinement_levels: tuple[int, ...] = (0,),
    processes: int = 1,
    timeout_seconds: float = 1800.0,
    max_dofs: int = 2_000_000,
    max_rss_gib: float = 12.0,
    prepare_only: bool = False,
    expected_gmres_systems: int | None = None,
    arpack_retry_seed: int = 20261207,
    gap_local_refine_um: float | None = None,
    include_ground_edges: bool = False,
) -> SqdmetalTier1Result:
    """Run the SQDMetal Tier-1 replication (or prepare its inputs).

    With ``prepare_only`` (or when no Palace binary is present) the harness
    writes meshes and Palace configs plus analytic predictions and stops
    with status ``PREPARED_SOLVER_ABSENT``; nothing is claimed to have run.

    ``expected_gmres_systems`` is the GMRES-system count a completed solve
    of the same structure needed (F6; e.g. 18 for S3 at 606k DoF in Gap-1
    run 1). When supplied, a timed-out run converging fewer than half of
    them is retried once with ``-random_seed <arpack_retry_seed>`` before
    the point is failed as a scaling wall. When ``None`` the ARPACK-variance
    label is not assessed.

    ``gap_local_refine_um`` / ``include_ground_edges`` are the Gap-1
    test-3c switches (ch. 23 §4.6), passed through to
    :func:`structure_fem_model`; both default off.
    """
    root = Path(out_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    spec_root = Path(spec_dir) if spec_dir is not None else SPEC_DIR
    spec, expected = load_spec(spec_root)
    spec_sha = _sha256(spec_root / "paper_parameters.yaml")
    expected_sha = _sha256(spec_root / "expected_results.json")
    write_json(spec, root / "spec.json")
    checks = analytic_checks(spec, expected)
    if not all(check["passed"] for check in checks.values()):
        failed = [name for name, check in checks.items() if not check["passed"]]
        raise SqdmetalSpecError(f"analytic pre-checks failed: {failed}")

    capability = detect_palace()
    palace_info: dict[str, Any] = {
        "available": capability.available,
        "executable": capability.executable,
        "version": capability.version,
        "executable_sha256": capability.executable_sha256,
        "unavailable_reason": capability.unavailable_reason,
    }
    can_run = capability.available and not prepare_only
    notes = [
        "Paper converged DoF ~4e7-1.5e8 (HPC); this harness caps DoF at "
        f"{max_dofs} and labels every run below that REDUCED_SCALE.",
        "c = 3e8 m/s is the paper's length convention (see spec assumptions).",
    ]
    if prepare_only:
        notes.append("prepare_only: configs written, no Palace solve attempted.")
    elif not capability.available:
        notes.append("Palace not found: configs written, no Palace solve attempted.")
    if gap_local_refine_um is not None or include_ground_edges:
        notes.append(
            "Gap-1 test 3c (ch. 23 §4.6): local gap refinement "
            f"h_gap={gap_local_refine_um} um, "
            f"ground edges in the edge tube: {include_ground_edges}; "
            "fixed global mesh scale, single-code comparison point."
        )

    structure_ids: list[str] = []
    for item in structures:
        if item == "nb_cpw_anchor":
            structure_ids.extend(
                r["id"]
                for r in spec["parameters"]["structures"]["nb_cpw_anchor"]["resonators"]
            )
        else:
            structure_ids.append(item)

    results: dict[str, Any] = {}
    any_solved = False
    for structure_id in structure_ids:
        if structure_id.startswith("nb"):
            geometry = build_nb_geometry(spec, structure_id)
        else:
            geometry = GEOMETRY_BUILDERS[structure_id](spec)
        mode_count, target_ghz, _ = _structure_targets(spec, structure_id)
        sdir = root / structure_id
        sdir.mkdir(parents=True, exist_ok=True)
        write_json(geometry.model_dump(mode="json"), sdir / "geometry.json")
        points: list[dict[str, Any]] = []
        mesh_generated = False
        # F4: the previous EXECUTED point's frequency-ordered JJ
        # participations, for the participation-tracking check. Failed
        # scales are skipped: the check compares the two most recent
        # successful scales.
        previous_participations: list[float] | None = None
        for scale in mesh_scales:
            model = structure_fem_model(
                geometry,
                spec,
                mesh_scale=scale,
                solver_order=solver_order,
                mode_count=mode_count,
                target_ghz=target_ghz,
                gap_local_refine_um=gap_local_refine_um,
                include_ground_edges=include_ground_edges,
            )
            mdir = sdir / f"mesh-{scale:g}"
            mdir.mkdir(parents=True, exist_ok=True)
            write_json(model.model_dump(mode="json"), mdir / "fem_model.json")
            # The config only names the mesh file, so it is written before
            # meshing: prepare-only stays useful on machines without Gmsh.
            eigen_config = build_structure_eigenmode_config(
                model, geometry, mesh_filename="mesh.msh", output_dir="postpro"
            )
            for level in refinement_levels:
                if level:
                    eigen_config["Model"]["Refinement"] = level
            write_config(eigen_config, mdir / "palace_eigenmode.json")
            point: dict[str, Any] = {
                "mesh_scale": scale,
                "refinement_levels": list(refinement_levels),
                "config_sha256": _sha256(mdir / "palace_eigenmode.json"),
            }
            try:
                mesh = mesh_structure(
                    geometry, model, mdir / "mesh.msh", solver_order=solver_order
                )
            except RuntimeError as exc:
                point["status"] = "MESH_FAILED"
                point["reason"] = str(exc)
                points.append(point)
                continue
            mesh_generated = True
            point["element_count"] = mesh.element_count
            point["mesh_min_quality"] = mesh.minimum_quality
            point["mesh_mean_quality"] = mesh.mean_quality
            point["dof_estimate"] = mesh.dof_estimate
            if mesh.dof_estimate > max_dofs:
                point["status"] = "SKIPPED_DOF_CAP"
                point["max_dofs"] = max_dofs
                # The mesh file (tens of MB) is useless above the cap and
                # finer scales only get bigger, so delete it and stop the
                # ladder here; the measured DoF is the evidence.
                (mdir / "mesh.msh").unlink(missing_ok=True)
                point["mesh_file"] = None
                point["ladder_stopped"] = True
                points.append(point)
                break
            if not can_run:
                point["status"] = "PREPARED"
                points.append(point)
                continue
            ok, dry_tail = _palace_dry_run(
                capability, mdir / "palace_eigenmode.json", mdir
            )
            point["dry_run_passed"] = ok
            if not ok:
                point["status"] = "DRY_RUN_FAILED"
                point["dry_run_tail"] = dry_tail
                points.append(point)
                continue
            run_dir = sdir / f"eigen-{scale:g}"
            run_dir.mkdir(parents=True, exist_ok=True)
            (run_dir / "mesh.msh").write_bytes((mdir / "mesh.msh").read_bytes())
            (run_dir / "palace.json").write_text(
                json.dumps(eigen_config, indent=2) + "\n", encoding="utf-8"
            )
            # F6: one classified attempt; an ARPACK-variance-suspected
            # timeout gets exactly one retry with a different random seed
            # before the point is failed as a scaling wall.
            attempt = _run_eigenmode_attempt(
                capability,
                run_dir,
                timeout_seconds=timeout_seconds,
                processes=processes,
                max_rss_gib=max_rss_gib,
                expected_gmres_systems=expected_gmres_systems,
            )
            point["dof"] = attempt["dof"]
            point["return_code"] = attempt["return_code"]
            point["runtime_seconds"] = attempt["runtime_seconds"]
            point["run_outcome"] = attempt["outcome"].to_dict()
            if attempt["outcome"].arpack_variance_suspected:
                retry_dir = sdir / f"eigen-{scale:g}-retry1"
                retry_dir.mkdir(parents=True, exist_ok=True)
                (retry_dir / "mesh.msh").write_bytes((mdir / "mesh.msh").read_bytes())
                (retry_dir / "palace.json").write_text(
                    json.dumps(eigen_config, indent=2) + "\n", encoding="utf-8"
                )
                retry = _run_eigenmode_attempt(
                    capability,
                    retry_dir,
                    timeout_seconds=timeout_seconds,
                    processes=processes,
                    max_rss_gib=max_rss_gib,
                    expected_gmres_systems=expected_gmres_systems,
                    extra_args=["-random_seed", str(arpack_retry_seed)],
                )
                point["arpack_retry"] = {
                    "seed": arpack_retry_seed,
                    "run_dir": retry_dir.name,
                    "run_outcome": retry["outcome"].to_dict(),
                }
                if retry["outcome"].outcome == "CONVERGED":
                    attempt = retry
                else:
                    # The retry failed too: this is a scaling wall, not an
                    # unlucky random start (F6).
                    point["scaling_wall_suspected"] = True
            modes = attempt["modes"]
            if modes is None:
                # No parseable eig.csv: solver-failed, infra-failed, or an
                # eig.csv Palace wrote but the parser rejects. The outcome
                # record in the point says which.
                point["status"] = (
                    "PARSE_FAILED" if attempt["parse_reason"] is not None else "PALACE_FAILED"
                )
                if attempt["parse_reason"] is not None:
                    point["reason"] = attempt["parse_reason"]
                points.append(point)
                continue
            freqs, parts = order_modes_by_participation(
                [mode.frequency_ghz for mode in modes],
                attempt["participations"],
            )
            point["status"] = "EXECUTED"
            point["frequencies_ghz"] = freqs
            if parts is not None:
                point["jj_participations"] = parts
            # The solve executed even if the F4 check below refuses its mode
            # identification and aborts the ladder.
            any_solved = True
            if attempt["outcome"].eig_csv_partial:
                # Timeout kill in post-processing after eig.csv was written
                # (Gap-1 run 1): the frequencies are real, flagged partial.
                point["eig_csv_partial"] = True
            if attempt["participations"] is not None:
                # F4: frequency-ordered |p|, kept alongside the
                # participation-ordered frequencies above, so the crossing
                # check has its input and the record is auditable.
                frequency_ordered = [abs(p) for p in attempt["participations"]]
                point["jj_participations_by_frequency"] = frequency_ordered
                if previous_participations is not None:
                    try:
                        tracking = check_participation_tracking(
                            [previous_participations, frequency_ordered]
                        )
                    except ValueError as exc:
                        tracking = None
                        point["participation_tracking"] = {
                            "assessed": False,
                            "reason": str(exc),
                        }
                    if tracking is not None:
                        point["participation_tracking"] = {
                            "assessed": True,
                            "resolved": tracking.resolved,
                            "reason": tracking.reason,
                            "tracked_indices": tracking.tracked_indices,
                            "max_drift": tracking.max_drift,
                            "min_crossing_separation": tracking.min_crossing_separation,
                            "notes": tracking.notes,
                        }
                        if not tracking.resolved:
                            # Abort the ladder, loudly: finer scales would
                            # be identified by the same broken signature.
                            # The point stays EXECUTED (its frequencies are
                            # real) but its mode identification is refused.
                            point["mode_tracking"] = "MODE_CROSSING_UNRESOLVED"
                            point["mode_tracking_reason"] = tracking.reason
                            points.append(point)
                            break
                previous_participations = frequency_ordered
            points.append(point)
        # Electrostatic capacitance for S3 (terminals u/b/r/g) at the finest
        # executed mesh scale.
        capacitance: dict[str, Any] | None = None
        if structure_id == "s3_transmon_resonator":
            executed = [p for p in points if p.get("status") == "EXECUTED"]
            prepared = [p for p in points if p.get("status") == "PREPARED"]
            candidates = executed or prepared
            chosen = candidates[-1] if candidates else None
            if chosen is not None:
                scale = chosen["mesh_scale"]
                cdir = sdir / f"electro-{scale:g}"
                cdir.mkdir(parents=True, exist_ok=True)
                electro_config = build_electrostatic_config(
                    mesh_filename="mesh.msh",
                    output_dir="postpro",
                    solver_order=solver_order,
                    terminals=["u", "b", "r", "g"],
                )
                write_config(electro_config, cdir / "palace_electrostatic.json")
                mesh_path = sdir / f"mesh-{scale:g}" / "mesh.msh"
                if mesh_path.is_file():
                    (cdir / "mesh.msh").write_bytes(mesh_path.read_bytes())
                capacitance = {"mesh_scale": scale, "status": "PREPARED"}
                if not mesh_path.is_file():
                    capacitance["status"] = "PREPARED_NO_MESH"
                if can_run and chosen.get("status") == "EXECUTED":
                    ok, dry_tail = _palace_dry_run(
                        capability, cdir / "palace_electrostatic.json", cdir
                    )
                    capacitance["dry_run_passed"] = ok
                    if ok:
                        run = run_palace(
                            capability,
                            cdir / "palace_electrostatic.json",
                            cwd=cdir,
                            timeout_seconds=timeout_seconds,
                            processes=processes,
                            max_rss_bytes=int(max_rss_gib * 1024**3),
                        )
                        capacitance["return_code"] = run.return_code
                        capacitance["runtime_seconds"] = run.runtime_seconds
                        matrix = parse_capacitance_matrix(cdir / "postpro")
                        if matrix is None:
                            capacitance["status"] = "CAPACITANCE_UNPARSED"
                        else:
                            labels = {"u": 1, "b": 2, "r": 3, "g": 4}
                            values = {}
                            for name, (a, b) in {
                                "Cub": ("u", "b"),
                                "Cur": ("u", "r"),
                                "Cbr": ("b", "r"),
                                "Cug": ("u", "g"),
                                "Cbg": ("b", "g"),
                            }.items():
                                key = (labels[a], labels[b])
                                if key in matrix:
                                    values[name] = abs(matrix[key]) * 1e15
                            capacitance["status"] = "EXECUTED"
                            capacitance["mutual_ff"] = values
                            any_solved = True
                    else:
                        capacitance["status"] = "DRY_RUN_FAILED"
                        capacitance["dry_run_tail"] = dry_tail
        results[structure_id] = {
            "geometry_notes": geometry.notes,
            "points": points,
            "capacitance": capacitance,
            "mesh_generated": mesh_generated,
        }

    comparison = _compare(results, expected, spec, solver_order=solver_order)
    replicated = comparison["replicated"]
    if not can_run:
        status = "PREPARED_SOLVER_ABSENT"
    elif not any_solved:
        status = "FAILED"
    elif replicated:
        status = "REPLICATED"
    else:
        status = "REDUCED_SCALE_EXECUTED"
    result = SqdmetalTier1Result(
        status=status,
        spec_sha256=spec_sha,
        expected_sha256=expected_sha,
        analytic_checks=checks,
        palace=palace_info,
        structures=results,
        notes=notes,
    )
    payload = result.model_dump(mode="json")
    payload["comparison"] = comparison
    write_json(payload, root / "comparison.json")
    (root / "report.md").write_text(
        _render_report(result, comparison, spec), encoding="utf-8"
    )
    manifest = {
        "schema": "textlayout.sqdmetal-tier1-manifest.v1",
        "status": status,
        "files": {
            str(p.relative_to(root)): _sha256(p)
            for p in sorted(root.rglob("*"))
            if p.is_file() and p.name not in {"manifest.json"}
        },
    }
    write_json(manifest, root / "manifest.json")
    return result


def _gci_gate_for_mode(
    executed: list[dict[str, Any]],
    mode_index: int,
    reference_ghz: float,
    solver_order: int,
) -> dict[str, Any]:
    """F3 GCI gate for one mode over the executed ladder points.

    The characteristic length is the conductor-edge refinement
    (``2.0 * mesh_scale`` um, see :func:`structure_fem_model`); only the
    ratios between levels enter the order estimate, so the bulk length
    (``200 * mesh_scale``) would give the same order and GCI. The formal
    order is 2p for Nedelec order p (eigenvalue error ~ h^(2p)).
    """
    levels = sorted(
        (
            GridLevel(
                characteristic_length=2.0 * float(p["mesh_scale"]),
                value=p["frequencies_ghz"][mode_index],
            )
            for p in executed
            if len(p.get("frequencies_ghz", [])) > mode_index
        ),
        key=lambda level: level.characteristic_length,
        reverse=True,
    )
    gate = assess_gci_gate(
        levels, reference_ghz=reference_ghz, expected_order=2.0 * solver_order
    )
    return {
        "verdict": gate.verdict,
        "gci_percent": gate.gci_percent,
        "observed_order": gate.observed_order,
        "extrapolated_ghz": gate.extrapolated_ghz,
        "reference_within_gci_band": gate.reference_within_gci_band,
        "n_levels": gate.n_levels,
        "notes": gate.notes,
    }


def _compare(
    results: dict[str, Any],
    expected: dict[str, Any],
    spec: dict[str, Any],
    *,
    solver_order: int = 2,
) -> dict[str, Any]:
    """Compare executed/extrapolated values against Tables I-III.

    Every eigenmode entry also carries its F3 GCI gate verdict: the gate
    needs three executed points, a converged observed order, GCI < 0.5%,
    and the reference inside the GCI band. Until Gap 1 has a GCI its
    verdict is ``INSUFFICIENT_LEVELS``/``UNCONVERGED`` and the parity
    verdict stays "not parity". Points whose mode identification was
    refused (F4 ``MODE_CROSSING_UNRESOLVED``) are real solves but are
    excluded from every fit: their mode alignment across scales is
    untrustworthy.
    """
    eigen_rows = expected["eigenmode_table_i"]["rows"]
    cap_rows = expected["capacitance_table_ii"]["rows"]
    nb_rows = {row["id"]: row for row in expected["nb_table_iii"]["rows"]}
    paper_dof = {
        "s1_single_cpw": 69301924,
        "s2_cpw_feedline": 96313892,
        "s3_transmon_resonator": 95143250,
        "s4_two_transmons": 62522530,
    }
    out: dict[str, Any] = {
        "eigenmode": [],
        "capacitance": [],
        "nb_anchor": [],
        "replicated": False,
    }
    all_within = True
    all_dof_close = True
    for structure_id, record in results.items():
        executed = [
            p
            for p in record["points"]
            if p.get("status") == "EXECUTED"
            and p.get("mode_tracking") != "MODE_CROSSING_UNRESOLVED"
        ]
        if structure_id.startswith("nb"):
            row = nb_rows[structure_id]
            entry: dict[str, Any] = {
                "id": structure_id,
                "measured_ghz": row["measured_ghz"],
                "paper_simulated_ghz": row["simulated_ghz"],
                "paper_difference_percent": row["difference_percent"],
            }
            if executed:
                freqs = executed[-1]["frequencies_ghz"]
                dof = executed[-1].get("dof") or executed[-1]["dof_estimate"]
                sim = freqs[0] if freqs else None
                entry["simulated_ghz"] = sim
                if sim is not None:
                    entry["vs_measured_percent"] = (
                        (sim - row["measured_ghz"]) / row["measured_ghz"] * 100.0
                    )
                    entry["within_0p5_percent"] = (
                        abs(entry["vs_measured_percent"]) <= 0.5
                    )
                    all_within = all_within and entry["within_0p5_percent"]
                entry["max_dof"] = dof
                entry["gci_gate"] = _gci_gate_for_mode(
                    executed, 0, row["measured_ghz"], solver_order
                )
            out["nb_anchor"].append(entry)
            continue
        table_rows = [r for r in eigen_rows if r["structure"] == structure_id]
        max_dof = (
            max((p.get("dof") or p["dof_estimate"]) for p in executed)
            if executed
            else 0
        )
        if max_dof < paper_dof.get(structure_id, 0) // 10:
            all_dof_close = False
        for mode_index, row in enumerate(table_rows):
            entry = {
                "structure": structure_id,
                "mode": row["mode"],
                "paper_palace_ghz": row["palace_amr_o2_ghz"],
                "paper_hfss_ghz": row["ansys_ghz"],
                "paper_comsol_ghz": row["comsol_ghz"],
                "paper_dof": row["palace_amr_o2_dof"],
                "max_dof": max_dof,
            }
            fit_points = [
                ((p.get("dof") or p["dof_estimate"]), p["frequencies_ghz"][mode_index])
                for p in executed
                if len(p.get("frequencies_ghz", [])) > mode_index
            ]
            # F3: the GCI gate on the same ladder. Until this passes, no
            # parity verdict may be drawn from the entry -- its status stays
            # REDUCED_SCALE_EXECUTED and the verdict stays "not parity".
            entry["gci_gate"] = _gci_gate_for_mode(
                executed, mode_index, row["palace_amr_o2_ghz"], solver_order
            )
            fit = fit_extrapolation(fit_points) if len(fit_points) >= 2 else None
            if fit is not None:
                entry["extrapolated_ghz"] = fit["extrapolated"]
                entry["extrapolation_r_squared"] = fit["r_squared"]
                entry["extrapolation_n_points"] = fit["n_points"]
                diff = (
                    (fit["extrapolated"] - row["palace_amr_o2_ghz"])
                    / row["palace_amr_o2_ghz"]
                    * 100.0
                )
                entry["extrapolated_vs_paper_palace_percent"] = diff
                entry["within_0p5_percent"] = abs(diff) <= 0.5
                all_within = all_within and entry["within_0p5_percent"]
            elif len(fit_points) == 1:
                entry["single_point_ghz"] = fit_points[0][1]
                diff = (
                    (fit_points[0][1] - row["palace_amr_o2_ghz"])
                    / row["palace_amr_o2_ghz"]
                    * 100.0
                )
                entry["single_point_vs_paper_palace_percent"] = diff
                entry["within_0p5_percent"] = abs(diff) <= 0.5
                all_within = all_within and entry["within_0p5_percent"]
            out["eigenmode"].append(entry)
        cap = record.get("capacitance") or {}
        if cap.get("status") == "EXECUTED":
            for cap_row in cap_rows:
                name = cap_row["name"]
                value = cap.get("mutual_ff", {}).get(name)
                centry: dict[str, Any] = {
                    "name": name,
                    "paper_palace_ff": cap_row["palace_amr_o2_ff"],
                    "paper_q3d_ff": cap_row["ansys_q3d_ff"],
                    "paper_comsol_ff": cap_row["comsol_ff"],
                    "simulated_ff": value,
                }
                if value is not None:
                    diff = (
                        (value - cap_row["palace_amr_o2_ff"])
                        / cap_row["palace_amr_o2_ff"]
                        * 100.0
                    )
                    centry["vs_paper_palace_percent"] = diff
                    centry["within_0p5_percent"] = abs(diff) <= 0.5
                    all_within = all_within and centry["within_0p5_percent"]
                out["capacitance"].append(centry)
    # F3: a GCI gate that has not passed blocks REPLICATED, however good
    # the point values look -- a single in-tolerance point is not a
    # converged replication (Codex PR #136). Every compared entry carries
    # a gate; an entry without executed points carries none and is not
    # counted, but at least one gate must exist and pass.
    gci_gates = [
        entry["gci_gate"]
        for entry in out["eigenmode"] + out["nb_anchor"]
        if "gci_gate" in entry
    ]
    all_gci_pass = bool(gci_gates) and all(
        gate.get("verdict") == "PHYSICS_VERIFIED" for gate in gci_gates
    )
    out["replicated"] = bool(
        all_within and all_dof_close and out["eigenmode"] and out["nb_anchor"] and all_gci_pass
    )
    return out


def _render_report(
    result: SqdmetalTier1Result, comparison: dict[str, Any], spec: dict[str, Any]
) -> str:
    lines = [
        "# SQDMetal Tier-1 replication (Palace 0.17)",
        "",
        f"Status: **{result.status}**",
        "",
        "Reference: Sommers et al., arXiv:2511.01220v2 (SQDMetal preprint). The paper's own "
        "numbers are the reference; nothing below presents them as this project's results.",
        "",
        f"Palace available: {result.palace['available']}"
        + (
            f" (version {result.palace['version']})"
            if result.palace.get("version")
            else ""
        )
        + (
            f"; {result.palace['unavailable_reason']}"
            if result.palace.get("unavailable_reason")
            else ""
        ),
        "",
        "## Analytic pre-checks (no solver needed)",
        "",
    ]
    for name, check in result.analytic_checks.items():
        lines.append(
            f"- {name}: {'PASS' if check['passed'] else 'FAIL'} (computed {check.get('computed')})"
        )
    lines += ["", "## Eigenmode comparison (extrapolated vs paper Table I)", ""]
    for entry in comparison["eigenmode"]:
        extra = entry.get("extrapolated_ghz")
        gate = entry.get("gci_gate") or {}
        gate_text = ""
        if gate:
            gate_text = f" GCI gate: {gate.get('verdict')}"
            if gate.get("gci_percent") is not None:
                gate_text += f" (GCI {gate['gci_percent']:.4f}%)"
            if gate.get("verdict") != "PHYSICS_VERIFIED":
                gate_text += "; no parity verdict may be drawn until the gate passes"
        if extra is not None:
            lines.append(
                f"- {entry['structure']} {entry['mode']}: extrapolated {extra:.4f} GHz vs paper "
                f"Palace {entry['paper_palace_ghz']:.3f} GHz "
                f"({entry['extrapolated_vs_paper_palace_percent']:+.3f}%; "
                f"R²={entry['extrapolation_r_squared']:.4f}, n={entry['extrapolation_n_points']}, "
                f"max DoF {entry['max_dof']} vs paper {entry['paper_dof']}).{gate_text}"
            )
        elif entry.get("single_point_ghz") is not None:
            lines.append(
                f"- {entry['structure']} {entry['mode']}: single point "
                f"{entry['single_point_ghz']:.4f} GHz vs paper Palace "
                f"{entry['paper_palace_ghz']:.3f} GHz "
                f"({entry['single_point_vs_paper_palace_percent']:+.3f}%; max DoF {entry['max_dof']}).{gate_text}"
            )
        else:
            lines.append(
                f"- {entry['structure']} {entry['mode']}: NOT EXECUTED "
                f"(paper Palace {entry['paper_palace_ghz']:.3f} GHz, DoF {entry['paper_dof']}).{gate_text}"
            )
    lines += ["", "## Capacitance comparison (vs paper Table II)", ""]
    for entry in comparison["capacitance"]:
        if entry.get("simulated_ff") is not None:
            lines.append(
                f"- {entry['name']}: {entry['simulated_ff']:.3f} fF vs paper Palace "
                f"{entry['paper_palace_ff']:.3f} fF ({entry['vs_paper_palace_percent']:+.3f}%)"
            )
        else:
            lines.append(
                f"- {entry['name']}: NOT EXECUTED (paper Palace {entry['paper_palace_ff']:.3f} fF)"
            )
    if not comparison["capacitance"]:
        lines.append("- No capacitance values executed.")
    lines += ["", "## Nb CPW regression anchor (vs paper Table III, measurement)", ""]
    for entry in comparison["nb_anchor"]:
        if entry.get("simulated_ghz") is not None:
            lines.append(
                f"- {entry['id']}: simulated {entry['simulated_ghz']:.4f} GHz vs measured "
                f"{entry['measured_ghz']:.3f} GHz ({entry['vs_measured_percent']:+.3f}%; "
                f"paper achieved {entry['paper_difference_percent']:.2f}%)"
            )
        else:
            lines.append(
                f"- {entry['id']}: NOT EXECUTED (paper sim {entry['paper_simulated_ghz']:.3f} GHz, "
                f"measured {entry['measured_ghz']:.3f} GHz)"
            )
    lines += ["", "## Run outcomes (F6: runner vs solver failures)", ""]
    any_outcome = False
    for structure_id, record in result.structures.items():
        for point in record.get("points", []):
            outcome = point.get("run_outcome")
            if outcome is None:
                continue
            any_outcome = True
            gmres = outcome.get("gmres", {})
            text = (
                f"- {structure_id} scale {point.get('mesh_scale')}: "
                f"{point.get('status')} / {outcome.get('outcome')} "
                f"({outcome.get('reason')}); "
                f"GMRES {gmres.get('systems_converged')} systems converged in "
                f"{gmres.get('wall_seconds') if gmres.get('wall_seconds') is not None else '?'} s"
            )
            if outcome.get("arpack_variance_suspected"):
                retry = point.get("arpack_retry") or {}
                retry_outcome = retry.get("run_outcome") or {}
                text += (
                    f"; ARPACK_VARIANCE_SUSPECTED, retried once with seed "
                    f"{retry.get('seed')} -> {retry_outcome.get('outcome')}"
                )
                if point.get("scaling_wall_suspected"):
                    text += " (scaling wall suspected: the retry failed too)"
            if point.get("mode_tracking") == "MODE_CROSSING_UNRESOLVED":
                text += f"; {point.get('mode_tracking_reason')}"
            lines.append(text)
    if not any_outcome:
        lines.append("- No Palace eigenmode runs were attempted in this invocation.")
    lines += ["", "## Notes", ""]
    lines.extend(f"- {note}" for note in result.notes)
    for structure_id, record in result.structures.items():
        for note in record.get("geometry_notes", []):
            lines.append(f"- {structure_id}: {note}")
    lines.append("")
    return "\n".join(lines)
