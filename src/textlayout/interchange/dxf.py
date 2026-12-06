"""DXF interchange for the Geometry IR.

The supported subset is deliberately narrow and explicit: closed, straight-
segment ``LWPOLYLINE`` and legacy ``POLYLINE``/``VERTEX`` entities on named
layers. That is the polygon subset exchanged with HFSS, CST, COMSOL, ADS and
AutoCAD for planar layout. Arcs (non-zero bulge), splines, blocks, text and
other entity types are rejected with an honest error instead of being
silently approximated or dropped.

Coordinates in the Geometry IR are micrometres. Export writes
``$INSUNITS = 13`` (micrometres); import converts the declared DXF unit to
micrometres. A unitless file is interpreted using ``assume_unit`` (default
micrometres) and that assumption is recorded in the geometry metadata.
"""

from __future__ import annotations

import math
from pathlib import Path

from textlayout.models import Geometry, Polygon

# DXF $INSUNITS code -> (unit name, micrometres per unit).
_INSUNITS: dict[int, tuple[str, float]] = {
    1: ("in", 25_400.0),
    2: ("ft", 304_800.0),
    4: ("mm", 1_000.0),
    5: ("cm", 10_000.0),
    6: ("m", 1_000_000.0),
    8: ("uin", 0.0254),
    9: ("mil", 25.4),
    11: ("angstrom", 0.0001),
    12: ("nm", 0.001),
    13: ("um", 1.0),
}
_UNIT_TO_UM: dict[str, float] = {name: factor for name, factor in _INSUNITS.values()}
_UNIT_TO_UM.update({"micron": 1.0, "microns": 1.0, "µm": 1.0})
_INVALID_LAYER_CHARS = set('<>/\\":;?*|,=`')


def render_dxf(geometry: Geometry) -> str:
    """Render closed polygons as a deterministic ASCII DXF (R2000 subset)."""
    for layer in geometry.layers():
        _validate_layer_name(layer)
    lines: list[str] = []

    def pair(code: int, value: object) -> None:
        lines.append(str(code))
        lines.append(str(value))

    pair(0, "SECTION")
    pair(2, "HEADER")
    pair(9, "$ACADVER")
    pair(1, "AC1015")
    pair(9, "$INSUNITS")
    pair(70, 13)  # micrometres
    pair(0, "ENDSEC")

    pair(0, "SECTION")
    pair(2, "TABLES")
    pair(0, "TABLE")
    pair(2, "LAYER")
    pair(70, len(geometry.layers()))
    for layer in geometry.layers():
        pair(0, "LAYER")
        pair(100, "AcDbSymbolTableRecord")
        pair(100, "AcDbLayerTableRecord")
        pair(2, layer)
        pair(70, 0)
        pair(62, 7)
        pair(6, "Continuous")
    pair(0, "ENDTAB")
    pair(0, "ENDSEC")

    pair(0, "SECTION")
    pair(2, "ENTITIES")
    for polygon in geometry.polygons:
        points = _clean_points(polygon.points)
        pair(0, "LWPOLYLINE")
        pair(100, "AcDbEntity")
        pair(8, polygon.layer)
        pair(100, "AcDbPolyline")
        pair(90, len(points))
        pair(70, 1)  # closed
        for x, y in points:
            pair(10, repr(float(x)))
            pair(20, repr(float(y)))
    pair(0, "ENDSEC")
    pair(0, "EOF")
    return "\n".join(lines) + "\n"


def read_dxf(path: str | Path, *, assume_unit: str = "um") -> Geometry:
    """Read the supported DXF polygon subset into Geometry IR (micrometres)."""
    source = Path(path)
    return parse_dxf(
        source.read_text(encoding="utf-8", errors="strict"),
        name=source.stem,
        assume_unit=assume_unit,
    )


def parse_dxf(text: str, *, name: str = "dxf_import", assume_unit: str = "um") -> Geometry:
    """Parse DXF text; unsupported entities raise ``ValueError``."""
    if assume_unit not in _UNIT_TO_UM:
        raise ValueError(f"unknown assume_unit {assume_unit!r}; supported: {sorted(_UNIT_TO_UM)}")
    pairs = _group_pairs(text)
    unit_name, factor = _declared_unit(pairs, assume_unit)
    polygons: list[Polygon] = []
    unsupported: list[str] = []
    in_entities = False
    index = 0
    while index < len(pairs):
        code, value = pairs[index]
        if code == 0 and value == "SECTION":
            section = _next_value(pairs, index + 1, 2)
            in_entities = section == "ENTITIES"
            index += 1
            continue
        if code == 0 and value == "ENDSEC":
            in_entities = False
            index += 1
            continue
        if not in_entities or code != 0:
            index += 1
            continue
        entity, index = _entity_pairs(pairs, index)
        if value == "LWPOLYLINE":
            polygons.append(_lwpolyline(entity, factor))
        elif value == "POLYLINE":
            polygon, index = _legacy_polyline(pairs, entity, index, factor)
            polygons.append(polygon)
        elif value not in {"VERTEX", "SEQEND"}:
            unsupported.append(value)
    if unsupported:
        kinds = ", ".join(sorted(set(unsupported)))
        raise ValueError(
            f"unsupported DXF entity type(s): {kinds}; only closed straight-segment "
            "LWPOLYLINE/POLYLINE polygons are supported"
        )
    if not polygons:
        raise ValueError("DXF contains no supported closed polygons")
    return Geometry(
        name=name,
        polygons=tuple(polygons),
        metadata={
            "source_format": "dxf",
            "source_units": unit_name,
            "units": "um",
        },
    )


def _validate_layer_name(layer: str) -> None:
    if not layer or any(char in _INVALID_LAYER_CHARS for char in layer):
        raise ValueError(f"layer name {layer!r} cannot be represented in DXF")


def _clean_points(points: tuple[tuple[float, float], ...]) -> tuple[tuple[float, float], ...]:
    cleaned = list(points)
    if len(cleaned) > 1 and cleaned[0] == cleaned[-1]:
        cleaned.pop()
    if len(cleaned) < 3:
        raise ValueError("DXF polygon needs at least 3 distinct vertices")
    if not all(math.isfinite(x) and math.isfinite(y) for x, y in cleaned):
        raise ValueError("DXF polygon coordinates must be finite")
    return tuple(cleaned)


def _group_pairs(text: str) -> list[tuple[int, str]]:
    lines = [line.strip() for line in text.splitlines()]
    if len(lines) % 2:
        raise ValueError("malformed DXF: group codes and values must come in pairs")
    pairs: list[tuple[int, str]] = []
    for index in range(0, len(lines), 2):
        try:
            code = int(lines[index])
        except ValueError as exc:
            raise ValueError(f"malformed DXF group code {lines[index]!r}") from exc
        pairs.append((code, lines[index + 1]))
    return pairs


def _next_value(pairs: list[tuple[int, str]], start: int, code: int) -> str | None:
    for pair_code, value in pairs[start : start + 4]:
        if pair_code == code:
            return value
    return None


def _declared_unit(pairs: list[tuple[int, str]], assume_unit: str) -> tuple[str, float]:
    for index, (code, value) in enumerate(pairs):
        if code == 9 and value == "$INSUNITS":
            for next_code, next_value in pairs[index + 1 : index + 4]:
                if next_code == 70:
                    insunits = int(float(next_value))
                    if insunits == 0:
                        return assume_unit, _UNIT_TO_UM[assume_unit]
                    if insunits not in _INSUNITS:
                        raise ValueError(f"unsupported DXF $INSUNITS code {insunits}")
                    return _INSUNITS[insunits]
    return assume_unit, _UNIT_TO_UM[assume_unit]


def _entity_pairs(pairs: list[tuple[int, str]], start: int) -> tuple[list[tuple[int, str]], int]:
    index = start + 1
    while index < len(pairs) and pairs[index][0] != 0:
        index += 1
    return pairs[start + 1 : index], index


def _layer(entity: list[tuple[int, str]]) -> str:
    for code, value in entity:
        if code == 8:
            _validate_layer_name(value)
            return value
    return "0"


def _reject_width_or_extrusion(entity: list[tuple[int, str]], kind: str) -> None:
    extrusion = {210: 0.0, 220: 0.0, 230: 1.0}
    for code, value in entity:
        if code in {40, 41, 43} and float(value) != 0.0:
            raise ValueError(f"DXF {kind} width is not supported")
        if code == 38 and float(value) != 0.0:
            raise ValueError(f"DXF {kind} elevation is not supported")
        if code in extrusion:
            extrusion[code] = float(value)
    if extrusion != {210: 0.0, 220: 0.0, 230: 1.0}:
        raise ValueError(f"DXF {kind} non-default extrusion direction is not supported")


def _lwpolyline(entity: list[tuple[int, str]], factor: float) -> Polygon:
    _reject_width_or_extrusion(entity, "LWPOLYLINE")
    flags = 0
    points: list[tuple[float, float]] = []
    pending_x: float | None = None
    for code, value in entity:
        if code == 70:
            flags = int(float(value))
        elif code == 42 and float(value) != 0.0:
            raise ValueError("DXF LWPOLYLINE bulge (arc segment) is not supported")
        elif code in {40, 41} and float(value) != 0.0:
            raise ValueError("DXF LWPOLYLINE vertex width is not supported")
        elif code == 10:
            pending_x = float(value) * factor
        elif code == 20 and pending_x is not None:
            points.append((pending_x, float(value) * factor))
            pending_x = None
    if not flags & 1:
        raise ValueError("DXF LWPOLYLINE is not closed; only closed polygons are supported")
    return Polygon(layer=_layer(entity), points=_clean_points(tuple(points)))


def _legacy_polyline(
    pairs: list[tuple[int, str]],
    entity: list[tuple[int, str]],
    index: int,
    factor: float,
) -> tuple[Polygon, int]:
    _reject_width_or_extrusion(entity, "POLYLINE")
    flags = next((int(float(v)) for c, v in entity if c == 70), 0)
    if not flags & 1:
        raise ValueError("DXF POLYLINE is not closed; only closed polygons are supported")
    if flags & ~1:
        raise ValueError(
            "DXF POLYLINE mode flags are not supported; only plain closed 2-D polylines "
            "are supported"
        )
    points: list[tuple[float, float]] = []
    while index < len(pairs):
        code, value = pairs[index]
        if code != 0:
            index += 1
            continue
        if value == "SEQEND":
            _, index = _entity_pairs(pairs, index)
            break
        if value != "VERTEX":
            raise ValueError(f"unsupported DXF entity inside POLYLINE: {value}")
        vertex, index = _entity_pairs(pairs, index)
        _reject_width_or_extrusion(vertex, "POLYLINE VERTEX")
        if any(c == 30 and float(v) != 0.0 for c, v in vertex):
            raise ValueError("DXF POLYLINE VERTEX Z coordinate is not supported")
        if any(c == 70 and int(float(v)) != 0 for c, v in vertex):
            raise ValueError("DXF POLYLINE VERTEX mode flags are not supported")
        coords = {c: float(v) * factor for c, v in vertex if c in {10, 20}}
        if 10 not in coords or 20 not in coords:
            raise ValueError("DXF VERTEX is missing X/Y coordinates")
        if any(c == 42 and float(v) != 0.0 for c, v in vertex):
            raise ValueError("DXF POLYLINE bulge (arc segment) is not supported")
        points.append((coords[10], coords[20]))
    return Polygon(layer=_layer(entity), points=_clean_points(tuple(points))), index
