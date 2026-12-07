"""CAD editing document: layers, shapes, undo/redo, snap, measure.

The document is the *editing* model for the desktop CAD surface. It holds
no physics and makes no verification claim of its own: a document is
``Draft`` until :meth:`CadDocument.verify` runs the DRC checks
(:mod:`textlayout.cad.drc`) against a process profile and passes with no
edits since. Any mutation returns the document to ``Draft`` (Design.md
honesty states).

Shapes are immutable value objects; undo/redo keeps snapshots of the shape
list, which is cheap at CAD-editing scale and trivially correct. Export to
the deterministic Geometry IR (:meth:`CadDocument.to_geometry`) is the only
route from a drawing to the rest of the pipeline — nothing in Qt or in this
module generates solver input.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from textlayout.cad.drc import DrcContext, DrcReport, run_drc
from textlayout.cad.profiles import ProcessProfile, get_profile
from textlayout.models import Geometry, Polygon, Port
from textlayout.models.geometry import rectangle

CAD_DOCUMENT_SCHEMA = "textlayout.cad-document.v1"

CadState = Literal["Draft", "Verified"]


@dataclass(frozen=True, slots=True)
class CadLayer:
    """One drawing layer: visibility and locking are editing state only."""

    name: str
    visible: bool = True
    locked: bool = False
    color: str = "#075CB3"


@dataclass(frozen=True, slots=True)
class CadShape:
    """One drawn shape.

    ``kind`` selects the primitive; ``params`` carries its dimensions in um.
    ``points`` is the explicit vertex list for ``polygon`` shapes. Circles
    are stored exactly (centre + radius) and tessellated only on export, so
    a round trip never degrades them into a polygon.
    """

    shape_id: str
    kind: Literal["rect", "polygon", "circle", "cpw", "transmon"]
    layer: str
    params: Mapping[str, float] = field(default_factory=dict)
    points: tuple[tuple[float, float], ...] = ()

    def __post_init__(self) -> None:
        # A frozen dataclass with a mutable dict is not frozen: external
        # code could assign shape.params["x1"] = ... and change exported
        # geometry without invalidating verification, and the same dict
        # is shared by shallow undo snapshots. Wrap it read-only; edits
        # go through document methods that checkpoint and invalidate.
        object.__setattr__(self, "params", MappingProxyType(dict(self.params)))

    def to_polygons(self) -> list[Polygon]:
        """Lower this shape to Geometry-IR polygons (lengths in um)."""
        if self.kind == "rect":
            x0 = self.params["x0"]
            y0 = self.params["y0"]
            x1 = self.params["x1"]
            y1 = self.params["y1"]
            return [rectangle(self.layer, x0, y0, x1, y1)]
        if self.kind == "polygon":
            return [Polygon(layer=self.layer, points=self.points)]
        if self.kind == "circle":
            cx = self.params["cx"]
            cy = self.params["cy"]
            radius = self.params["r"]
            segments = 64
            pts = tuple(
                (
                    cx + radius * math.cos(2.0 * math.pi * i / segments),
                    cy + radius * math.sin(2.0 * math.pi * i / segments),
                )
                for i in range(segments)
            )
            return [Polygon(layer=self.layer, points=pts)]
        if self.kind == "cpw":
            # Centre strip plus two ground planes, axis-aligned along x.
            # x0..x1 is the line extent; cy is the centreline; w is the
            # centre-strip width; gap is the strip-to-ground clearance;
            # ground is the ground-plane half-width beyond the gap.
            x0 = self.params["x0"]
            x1 = self.params["x1"]
            cy = self.params["cy"]
            w = self.params["w"]
            gap = self.params["gap"]
            ground = self.params["ground"]
            return [
                rectangle(self.layer, x0, cy - w / 2.0, x1, cy + w / 2.0),
                rectangle(self.layer, x0, cy + w / 2.0 + gap, x1, cy + w / 2.0 + gap + ground),
                rectangle(self.layer, x0, cy - w / 2.0 - gap - ground, x1, cy - w / 2.0 - gap),
            ]
        if self.kind == "transmon":
            # Two capacitor pads separated by ``gap`` with a Josephson
            # junction rectangle centred in the gap. Pads are drawn on the
            # shape layer; the junction is drawn on the technology's
            # junction layer ``JJ`` (GENERIC_2METAL, gds_layer 3) so DRC
            # and mesh refinement can treat it separately — and so GDS
            # export, which rejects unknown layers, can write it.
            cx = self.params["cx"]
            cy = self.params["cy"]
            pad_w = self.params["pad_w"]
            pad_h = self.params["pad_h"]
            gap = self.params["gap"]
            jj_w = self.params["jj_w"]
            jj_h = self.params["jj_h"]
            left = rectangle(
                self.layer, cx - gap / 2.0 - pad_w, cy - pad_h / 2.0, cx - gap / 2.0, cy + pad_h / 2.0
            )
            right = rectangle(
                self.layer, cx + gap / 2.0, cy - pad_h / 2.0, cx + gap / 2.0 + pad_w, cy + pad_h / 2.0
            )
            junction = rectangle(
                "JJ", cx - jj_w / 2.0, cy - jj_h / 2.0, cx + jj_w / 2.0, cy + jj_h / 2.0
            )
            return [left, right, junction]
        raise ValueError(f"Unknown shape kind {self.kind!r}")


@dataclass(frozen=True, slots=True)
class CadPort:
    """A named port placed on the drawing (exported to the Geometry IR)."""

    name: str
    center: tuple[float, float]
    width_um: float
    orientation_deg: float
    layer: str


class CadDocument:
    """Mutable editing document with undo/redo and an honesty state."""

    def __init__(
        self,
        name: str,
        *,
        layers: list[CadLayer] | None = None,
        grid_um: float = 1.0,
    ) -> None:
        if grid_um <= 0:
            raise ValueError("grid_um must be positive")
        self.name = name
        self.grid_um = grid_um
        self.layers: list[CadLayer] = list(layers) if layers else [CadLayer("M1")]
        self.shapes: list[CadShape] = []
        self.ports: list[CadPort] = []
        self.state: CadState = "Draft"
        self._verified_profile: str | None = None
        self._undo_stack: list[list[CadShape]] = []
        self._redo_stack: list[list[CadShape]] = []
        self._next_id = 1

    # -- editing ---------------------------------------------------------
    def _checkpoint(self) -> None:
        self._undo_stack.append(list(self.shapes))
        self._redo_stack.clear()
        self.state = "Draft"
        self._verified_profile = None

    def _layer(self, name: str) -> CadLayer:
        for layer in self.layers:
            if layer.name == name:
                return layer
        raise KeyError(f"Layer {name!r} does not exist; have {[existing.name for existing in self.layers]}")

    def add_layer(self, layer: CadLayer) -> None:
        if any(existing.name == layer.name for existing in self.layers):
            raise ValueError(f"Layer {layer.name!r} already exists")
        self.layers.append(layer)
        self.state = "Draft"
        self._verified_profile = None

    def set_layer(self, name: str, *, visible: bool | None = None, locked: bool | None = None) -> None:
        layer = self._layer(name)
        new_visible = layer.visible if visible is None else visible
        new_locked = layer.locked if locked is None else locked
        if new_visible == layer.visible and new_locked == layer.locked:
            return
        updated = CadLayer(
            name=layer.name,
            visible=new_visible,
            locked=new_locked,
            color=layer.color,
        )
        self.layers = [updated if existing.name == name else existing for existing in self.layers]
        # Visibility changes what to_geometry() exports, so a previous
        # verification no longer describes the exported geometry.
        self.state = "Draft"
        self._verified_profile = None

    def snap(self, value: float) -> float:
        """Snap one coordinate to the grid (round-half-up on the grid)."""
        return round(value / self.grid_um) * self.grid_um

    def snap_point(self, point: tuple[float, float]) -> tuple[float, float]:
        return (self.snap(point[0]), self.snap(point[1]))

    def add_shape(
        self, kind: Literal["rect", "polygon", "circle", "cpw", "transmon"], layer: str, **params: float
    ) -> CadShape:
        if self._layer(layer).locked:
            raise ValueError(f"Layer {layer!r} is locked")
        if kind == "polygon":
            raise ValueError("Use add_polygon() for polygon shapes")
        shape_id = f"shape-{self._next_id}"
        self._next_id += 1
        shape = CadShape(shape_id=shape_id, kind=kind, layer=layer, params=dict(params), points=())
        self._checkpoint()
        self.shapes.append(shape)
        return shape

    def add_polygon(
        self, layer: str, points: list[tuple[float, float]], *, snap: bool = True
    ) -> CadShape:
        if self._layer(layer).locked:
            raise ValueError(f"Layer {layer!r} is locked")
        if len(points) < 3:
            raise ValueError("A polygon needs at least 3 vertices")
        snapped = [self.snap_point(p) for p in points] if snap else list(points)
        shape_id = f"shape-{self._next_id}"
        self._next_id += 1
        shape = CadShape(
            shape_id=shape_id, kind="polygon", layer=layer, points=tuple(snapped)
        )
        self._checkpoint()
        self.shapes.append(shape)
        return shape

    def _find(self, shape_id: str) -> CadShape:
        for shape in self.shapes:
            if shape.shape_id == shape_id:
                return shape
        raise KeyError(f"No shape {shape_id!r}")

    def move_shape(self, shape_id: str, dx: float, dy: float) -> CadShape:
        shape = self._find(shape_id)
        if self._layer(shape.layer).locked:
            raise ValueError(f"Layer {shape.layer!r} is locked")
        # Snap the committed translation to the grid: a canvas drag
        # reports raw mouse displacement, and an unsnapped move would
        # leave vertices off the configured grid (and dependent on view
        # scale / mouse pixels). Snapping the delta preserves the grid
        # alignment of an on-grid shape.
        dx, dy = self.snap(dx), self.snap(dy)
        self._checkpoint()
        moved = _shift_shape(shape, dx, dy)
        self.shapes = [moved if s.shape_id == shape_id else s for s in self.shapes]
        return moved

    def resize_shape(self, shape_id: str, *, scale: float, about: tuple[float, float] | None = None) -> CadShape:
        """Scale a shape about its centre (or ``about``) by ``scale`` (> 0)."""
        if scale <= 0:
            raise ValueError("scale must be positive")
        shape = self._find(shape_id)
        if self._layer(shape.layer).locked:
            raise ValueError(f"Layer {shape.layer!r} is locked")
        self._checkpoint()
        resized = _scale_shape(shape, scale, about)
        self.shapes = [resized if s.shape_id == shape_id else s for s in self.shapes]
        return resized

    def delete_shape(self, shape_id: str) -> None:
        shape = self._find(shape_id)
        if self._layer(shape.layer).locked:
            raise ValueError(f"Layer {shape.layer!r} is locked")
        self._checkpoint()
        self.shapes = [s for s in self.shapes if s.shape_id != shape_id]

    def add_port(self, port: CadPort) -> None:
        if any(p.name == port.name for p in self.ports):
            raise ValueError(f"Port {port.name!r} already exists")
        self.ports.append(port)
        self.state = "Draft"
        self._verified_profile = None

    # -- undo / redo ------------------------------------------------------
    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    def undo(self) -> bool:
        if not self._undo_stack:
            return False
        self._redo_stack.append(list(self.shapes))
        self.shapes = self._undo_stack.pop()
        self.state = "Draft"
        self._verified_profile = None
        return True

    def redo(self) -> bool:
        if not self._redo_stack:
            return False
        self._undo_stack.append(list(self.shapes))
        self.shapes = self._redo_stack.pop()
        self.state = "Draft"
        self._verified_profile = None
        return True

    # -- measure ----------------------------------------------------------
    def measure_distance(
        self, a: tuple[float, float], b: tuple[float, float]
    ) -> float:
        """Euclidean distance between two points, in um."""
        return math.hypot(b[0] - a[0], b[1] - a[1])

    def measure_shape(self, shape_id: str) -> dict[str, float]:
        """Bounding-box width/height/area of one shape, in um / um^2."""
        shape = self._find(shape_id)
        polys = shape.to_polygons()
        xs = [x for poly in polys for x, _y in poly.points]
        ys = [y for poly in polys for _x, y in poly.points]
        width = max(xs) - min(xs)
        height = max(ys) - min(ys)
        return {"width_um": width, "height_um": height, "bbox_area_um2": width * height}

    # -- verification state ------------------------------------------------
    def verify(self, profile: ProcessProfile, context: DrcContext | None = None) -> DrcReport:
        """Run DRC; a pass with no later edits marks the document Verified."""
        report = run_drc(self.to_geometry(), profile, context)
        if report.passed:
            self.state = "Verified"
            self._verified_profile = profile.profile_id
        else:
            self.state = "Draft"
            self._verified_profile = None
        return report

    @property
    def verified_profile(self) -> str | None:
        return self._verified_profile

    # -- export ------------------------------------------------------------
    def _layer_visible(self, name: str) -> bool:
        """Visibility of a layer; unregistered layers default to visible.

        Compound shapes emit polygons on layers other than the shape's
        own (a transmon's junction is on ``JJ``), so visibility must be
        judged per polygon, not per shape.
        """
        for layer in self.layers:
            if layer.name == name:
                return layer.visible
        return True

    def to_geometry(self) -> Geometry:
        polygons: list[Polygon] = []
        for shape in self.shapes:
            if not self._layer(shape.layer).visible:
                continue
            polygons.extend(
                poly for poly in shape.to_polygons() if self._layer_visible(poly.layer)
            )
        ports = tuple(
            Port(
                name=p.name,
                center=p.center,
                width=p.width_um,
                orientation=p.orientation_deg,
                layer=p.layer,
            )
            for p in self.ports
        )
        return Geometry(
            name=self.name,
            polygons=tuple(polygons),
            metadata={"cad_state": self.state, "schema": CAD_DOCUMENT_SCHEMA},
            ports=ports,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": CAD_DOCUMENT_SCHEMA,
            "name": self.name,
            "grid_um": self.grid_um,
            "state": self.state,
            "verified_profile": self._verified_profile,
            "layers": [
                {"name": existing.name, "visible": existing.visible, "locked": existing.locked, "color": existing.color}
                for existing in self.layers
            ],
            "shapes": [
                {
                    "shape_id": s.shape_id,
                    "kind": s.kind,
                    "layer": s.layer,
                    "params": dict(s.params),
                    "points": [list(p) for p in s.points],
                }
                for s in self.shapes
            ],
            "ports": [
                {
                    "name": p.name,
                    "center": list(p.center),
                    "width_um": p.width_um,
                    "orientation_deg": p.orientation_deg,
                    "layer": p.layer,
                }
                for p in self.ports
            ],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, sort_keys=True) + "\n"

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.to_json(), encoding="utf-8")
        return target

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CadDocument:
        if data.get("schema") != CAD_DOCUMENT_SCHEMA:
            raise ValueError(
                f"Unsupported CAD document schema {data.get('schema')!r}; expected {CAD_DOCUMENT_SCHEMA}"
            )
        doc = cls(
            str(data["name"]),
            layers=[CadLayer(**layer) for layer in data.get("layers", [])],
            grid_um=float(data.get("grid_um", 1.0)),
        )
        for raw in data.get("shapes", []):
            shape = CadShape(
                shape_id=str(raw["shape_id"]),
                kind=raw["kind"],
                layer=str(raw["layer"]),
                params={k: float(v) for k, v in raw.get("params", {}).items()},
                points=tuple((float(x), float(y)) for x, y in raw.get("points", [])),
            )
            doc.shapes.append(shape)
            number = int(shape.shape_id.removeprefix("shape-") or 0)
            doc._next_id = max(doc._next_id, number + 1)
        for raw in data.get("ports", []):
            doc.ports.append(
                CadPort(
                    name=str(raw["name"]),
                    center=(float(raw["center"][0]), float(raw["center"][1])),
                    width_um=float(raw["width_um"]),
                    orientation_deg=float(raw["orientation_deg"]),
                    layer=str(raw["layer"]),
                )
            )
        # A loaded document is Draft until re-verified in this session: the
        # file cannot prove the DRC run that produced its stored state.
        doc.state = "Draft"
        return doc

    @classmethod
    def load(cls, path: str | Path) -> CadDocument:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def _shift_shape(shape: CadShape, dx: float, dy: float) -> CadShape:
    params = dict(shape.params)
    if shape.kind == "rect":
        params["x0"] += dx
        params["y0"] += dy
        params["x1"] += dx
        params["y1"] += dy
    elif shape.kind == "circle":
        params["cx"] += dx
        params["cy"] += dy
    elif shape.kind == "cpw":
        params["x0"] += dx
        params["x1"] += dx
        params["cy"] += dy
    elif shape.kind == "transmon":
        params["cx"] += dx
        params["cy"] += dy
    points = tuple((x + dx, y + dy) for x, y in shape.points)
    return CadShape(
        shape_id=shape.shape_id, kind=shape.kind, layer=shape.layer, params=params, points=points
    )


def _scale_shape(
    shape: CadShape, scale: float, about: tuple[float, float] | None
) -> CadShape:
    polys = shape.to_polygons()
    xs = [x for poly in polys for x, _y in poly.points]
    ys = [y for poly in polys for _x, y in poly.points]
    cx, cy = about if about is not None else ((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0)

    def scale_point(p: tuple[float, float]) -> tuple[float, float]:
        return (cx + (p[0] - cx) * scale, cy + (p[1] - cy) * scale)

    params = dict(shape.params)
    if shape.kind == "rect":
        x0, y0 = scale_point((params["x0"], params["y0"]))
        x1, y1 = scale_point((params["x1"], params["y1"]))
        params.update({"x0": x0, "y0": y0, "x1": x1, "y1": y1})
    elif shape.kind == "circle":
        ncx, ncy = scale_point((params["cx"], params["cy"]))
        params.update({"cx": ncx, "cy": ncy, "r": params["r"] * scale})
    elif shape.kind == "cpw":
        x0, _ = scale_point((params["x0"], params["cy"]))
        x1, _ = scale_point((params["x1"], params["cy"]))
        _, ncy = scale_point((params["x0"], params["cy"]))
        params.update(
            {
                "x0": x0,
                "x1": x1,
                "cy": ncy,
                "w": params["w"] * scale,
                "gap": params["gap"] * scale,
                "ground": params["ground"] * scale,
            }
        )
    elif shape.kind == "transmon":
        ncx, ncy = scale_point((params["cx"], params["cy"]))
        params.update(
            {
                "cx": ncx,
                "cy": ncy,
                "pad_w": params["pad_w"] * scale,
                "pad_h": params["pad_h"] * scale,
                "gap": params["gap"] * scale,
                "jj_w": params["jj_w"] * scale,
                "jj_h": params["jj_h"] * scale,
            }
        )
    points = tuple(scale_point(p) for p in shape.points)
    return CadShape(
        shape_id=shape.shape_id, kind=shape.kind, layer=shape.layer, params=params, points=points
    )


__all__ = [
    "CAD_DOCUMENT_SCHEMA",
    "CadDocument",
    "CadLayer",
    "CadPort",
    "CadShape",
    "CadState",
    "get_profile",
]
