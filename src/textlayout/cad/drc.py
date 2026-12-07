"""DRC-style checks for CAD geometry against a process profile.

Checks are pure functions of the Geometry IR plus a process profile and an
optional :class:`DrcContext` (patterning/deposition parameters, chip bounds).
They are *design-rule* checks in the DRC sense — minimum feature,
minimum clearance, and the geometrically checkable forbidden combinations
(F2, F3, F13 from ``profiles.py``) — not a foundry signoff and not a
KLayout run. KLayout DRC remains a separate, external-tool step
(``docs/klayout_drc.md``); this module never claims to replace it.

Clearance uses exact edge-to-edge polygon distance (segment-segment),
re-implemented here so the CAD layer does not depend on the verification
module's private helpers.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Literal

from textlayout.cad.profiles import FORBIDDEN_COMBOS, ProcessProfile
from textlayout.models import Geometry, Polygon

_EPS = 1e-9


@dataclass(frozen=True, slots=True)
class DrcContext:
    """Process context for the forbidden-combination checks (all optional).

    Values a user must supply from their lab recipe; absent values mean the
    corresponding check is skipped and reported as such, never assumed.
    """

    deposition: Literal["evaporation", "sputtering"] | None = None
    patterning: Literal["lift-off", "wet-etch", "dry-etch"] | None = None
    film_thickness_um: float | None = None
    resist_thickness_um: float | None = None
    chip_bounds_um: tuple[float, float, float, float] | None = None
    """(xmin, ymin, xmax, ymax) of the diced chip; enables the F13 keep-out."""


@dataclass(frozen=True, slots=True)
class DrcFinding:
    rule_id: str
    severity: Literal["error", "warning"]
    message: str
    value_um: float | None = None
    limit_um: float | None = None
    shape_ids: tuple[str, ...] = ()


@dataclass(slots=True)
class DrcReport:
    profile_id: str
    findings: list[DrcFinding] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    @property
    def errors(self) -> list[DrcFinding]:
        return [f for f in self.findings if f.severity == "error"]

    @property
    def warnings(self) -> list[DrcFinding]:
        return [f for f in self.findings if f.severity == "warning"]

    @property
    def passed(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": "textlayout.cad-drc.v1",
            "profile": self.profile_id,
            "passed": self.passed,
            "errors": len(self.errors),
            "warnings": len(self.warnings),
            "findings": [
                {
                    "rule": f.rule_id,
                    "severity": f.severity,
                    "message": f.message,
                    "value_um": f.value_um,
                    "limit_um": f.limit_um,
                    "shapes": list(f.shape_ids),
                }
                for f in self.findings
            ],
            "skipped": list(self.skipped),
        }


def _edges(points: tuple[tuple[float, float], ...]) -> Iterator[tuple[tuple[float, float], tuple[float, float]]]:
    for index, start in enumerate(points):
        yield start, points[(index + 1) % len(points)]


def _point_segment_distance(
    p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]
) -> float:
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    length_sq = dx * dx + dy * dy
    if length_sq <= _EPS:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length_sq))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _segments_intersect(
    a: tuple[float, float],
    b: tuple[float, float],
    c: tuple[float, float],
    d: tuple[float, float],
) -> bool:
    def cross(p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    def on_segment(p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]) -> bool:
        return (
            min(p[0], r[0]) - _EPS <= q[0] <= max(p[0], r[0]) + _EPS
            and min(p[1], r[1]) - _EPS <= q[1] <= max(p[1], r[1]) + _EPS
        )

    o1, o2, o3, o4 = cross(a, b, c), cross(a, b, d), cross(c, d, a), cross(c, d, b)
    if (o1 > _EPS and o2 < -_EPS or o1 < -_EPS and o2 > _EPS) and (
        o3 > _EPS and o4 < -_EPS or o3 < -_EPS and o4 > _EPS
    ):
        return True
    return (
        (abs(o1) <= _EPS and on_segment(a, c, b))
        or (abs(o2) <= _EPS and on_segment(a, d, b))
        or (abs(o3) <= _EPS and on_segment(c, a, d))
        or (abs(o4) <= _EPS and on_segment(c, b, d))
    )


def _point_in_polygon(point: tuple[float, float], polygon: tuple[tuple[float, float], ...]) -> bool:
    x, y = point
    inside = False
    for (x1, y1), (x2, y2) in _edges(polygon):
        if (y1 > y) != (y2 > y):
            intersection_x = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < intersection_x:
                inside = not inside
    return inside


def polygon_gap(a: Polygon, b: Polygon) -> float:
    """Exact edge-to-edge clearance between two simple polygons (um)."""
    edges_a = tuple(_edges(a.points))
    edges_b = tuple(_edges(b.points))
    if any(_segments_intersect(*ea, *eb) for ea in edges_a for eb in edges_b):
        return 0.0
    if _point_in_polygon(a.points[0], b.points) or _point_in_polygon(b.points[0], a.points):
        return 0.0
    return min(
        min(
            _point_segment_distance(p, c, d)
            for ea in edges_a
            for p in ea
            for c, d in edges_b
        ),
        min(
            _point_segment_distance(p, c, d)
            for eb in edges_b
            for p in eb
            for c, d in edges_a
        ),
    )


def polygon_min_width(poly: Polygon) -> float:
    """Narrowest local width of a polygon (um).

    Rotating-calipers style: for each edge, the extent of the polygon
    perpendicular to that edge; the minimum over edges. Exact for
    axis-aligned rectangles (the CAD primitives) and regular polygons
    (a 64-gon circle of radius 10 um measures ~19.98 um, its diameter),
    and it does not mistake tessellation chord length for width. It is
    still an approximation for non-convex shapes: a narrowing inside a
    concave notch may not be caught. It is labelled an approximation in
    the finding message, never a foundry measurement.
    """
    points = poly.points
    n = len(points)
    best = math.inf
    for i in range(n):
        ax, ay = points[i]
        bx, by = points[(i + 1) % n]
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        if length <= _EPS:
            continue
        # Unit normal to the edge; extent = max perpendicular distance.
        nx, ny = -dy / length, dx / length
        extent = max(abs((x - ax) * nx + (y - ay) * ny) for x, y in points)
        best = min(best, extent)
    if best is math.inf:
        return 0.0
    return best


def run_drc(
    geometry: Geometry, profile: ProcessProfile, context: DrcContext | None = None
) -> DrcReport:
    """Run the DRC-style checks; empty geometry fails (nothing to check)."""
    report = DrcReport(profile_id=profile.profile_id)
    ctx = context or DrcContext()
    if geometry.is_empty:
        report.findings.append(
            DrcFinding("empty_geometry", "error", "Geometry has no polygons; nothing to check.")
        )
        return report

    for index, poly in enumerate(geometry.polygons):
        width = polygon_min_width(poly)
        if width < profile.min_feature_um - _EPS:
            report.findings.append(
                DrcFinding(
                    "min_feature",
                    "error",
                    f"Polygon {index + 1} on {poly.layer!r} is {width:.3g} um wide "
                    f"(approx. narrowest width) < profile {profile.profile_id} minimum "
                    f"{profile.min_feature_um:g} um.",
                    value_um=width,
                    limit_um=profile.min_feature_um,
                    shape_ids=(f"polygon-{index + 1}",),
                )
            )

    by_layer: dict[str, list[tuple[int, Polygon]]] = {}
    for index, poly in enumerate(geometry.polygons):
        by_layer.setdefault(poly.layer, []).append((index, poly))
    for layer, members in by_layer.items():
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                idx_a, poly_a = members[i]
                idx_b, poly_b = members[j]
                gap = polygon_gap(poly_a, poly_b)
                if gap < profile.min_spacing_um - _EPS:
                    report.findings.append(
                        DrcFinding(
                            "min_clearance",
                            "error",
                            f"Clearance between polygons {idx_a + 1} and {idx_b + 1} on "
                            f"{layer!r} is {gap:.3g} um < profile {profile.profile_id} minimum "
                            f"{profile.min_spacing_um:g} um.",
                            value_um=gap,
                            limit_um=profile.min_spacing_um,
                            shape_ids=(f"polygon-{idx_a + 1}", f"polygon-{idx_b + 1}"),
                        )
                    )

    _check_forbidden_combos(geometry, profile, ctx, report)
    return report


def _check_forbidden_combos(
    geometry: Geometry, profile: ProcessProfile, ctx: DrcContext, report: DrcReport
) -> None:
    checkable = {c.check_key for c in FORBIDDEN_COMBOS if c.checkable}
    # F2: sputtered metal + lift-off with resist < 3x metal thickness.
    if "lift_off_resist_ratio" in checkable:
        if ctx.deposition == "sputtering" and ctx.patterning == "lift-off":
            if ctx.resist_thickness_um is not None and ctx.film_thickness_um is not None:
                if ctx.resist_thickness_um < 3.0 * ctx.film_thickness_um - _EPS:
                    report.findings.append(
                        DrcFinding(
                            "lift_off_resist_ratio",
                            "error",
                            "F2: sputtered metal + lift-off with resist "
                            f"{ctx.resist_thickness_um:g} um < 3x film {ctx.film_thickness_um:g} um; "
                            "sidewall coating will cause lift-off failure.",
                            value_um=ctx.resist_thickness_um,
                            limit_um=3.0 * ctx.film_thickness_um,
                        )
                    )
            else:
                report.skipped.append(
                    "F2 lift-off resist ratio: resist_thickness_um and/or film_thickness_um not supplied"
                )
        else:
            report.skipped.append("F2 lift-off resist ratio: not a sputtering + lift-off process")
    # F3: wet etch for features < ~2x film thickness.
    if "wet_etch_min_feature" in checkable:
        if ctx.patterning == "wet-etch":
            if ctx.film_thickness_um is not None:
                limit = 2.0 * ctx.film_thickness_um
                for index, poly in enumerate(geometry.polygons):
                    width = polygon_min_width(poly)
                    if width < limit - _EPS:
                        report.findings.append(
                            DrcFinding(
                                "wet_etch_min_feature",
                                "error",
                                f"F3: wet etch cannot resolve polygon {index + 1} "
                                f"({width:.3g} um < ~2x film {limit:g} um); isotropic undercut "
                                "removes the feature.",
                                value_um=width,
                                limit_um=limit,
                                shape_ids=(f"polygon-{index + 1}",),
                            )
                        )
            else:
                report.skipped.append("F3 wet-etch min feature: film_thickness_um not supplied")
        else:
            report.skipped.append("F3 wet-etch min feature: patterning is not wet-etch")
    # F13: devices within the dicing keep-out of the chip edge.
    if "dicing_keepout" in checkable:
        if ctx.chip_bounds_um is not None:
            xmin, ymin, xmax, ymax = ctx.chip_bounds_um
            keepout = profile.edge_keepout_um
            box = geometry.bbox()
            margins = (box.xmin - xmin, box.ymin - ymin, xmax - box.xmax, ymax - box.ymax)
            nearest = min(margins)
            if nearest < keepout - _EPS:
                report.findings.append(
                    DrcFinding(
                        "dicing_keepout",
                        "warning",
                        f"F13: geometry comes within {nearest:.3g} um of the chip edge "
                        f"(< {keepout:g} um keep-out); dicing damage / chipping risk.",
                        value_um=nearest,
                        limit_um=keepout,
                    )
                )
        else:
            report.skipped.append("F13 dicing keep-out: chip_bounds_um not supplied")


__all__ = [
    "DrcContext",
    "DrcFinding",
    "DrcReport",
    "polygon_gap",
    "polygon_min_width",
    "run_drc",
]
