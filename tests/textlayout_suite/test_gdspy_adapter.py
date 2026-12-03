"""gdspy typed adapter: absent-tool honesty, boolean execution, reference.

The deterministic tests run without gdspy installed: they exercise
the missing-module path, the strict GDSII parser on canned bytes and
the retained real GDS, the predeclared geometry truth, and the
adapter's run path behind a fake ``gdspy`` module whose writer
emits the retained real GDS bytes. The live test runs the adapter
against the real pinned gdspy 1.6.13; it runs whenever the pinned
package is importable and skips (never fails) when it is absent
(gdspy is not a core dependency, so CI skips it).
"""

from __future__ import annotations

import hashlib
import importlib.machinery
import json
import shutil
import struct
import sys
import types
from fractions import Fraction
from pathlib import Path
from typing import Any, TypedDict

import pytest

from textlayout.integrations import load_targets
from textlayout.integrations.inventory import (
    FOUND,
    MISSING,
    ToolProbeSpec,
    load_probe_specs,
    probe_target,
)
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult
from textlayout.solvers.gdspy_adapter import (
    BOOL_A_MAX_UM,
    BOOL_A_MIN_UM,
    BOOL_B_MAX_UM,
    BOOL_B_MIN_UM,
    BOOL_LAYER,
    COMPONENT_NAME,
    EXPECTED_AREA_L1_NM2,
    EXPECTED_AREA_L1_UM2,
    EXPECTED_AREA_L2_NM2,
    EXPECTED_AREA_L2_UM2,
    EXPECTED_AREA_L3_NM2,
    EXPECTED_AREA_L3_UM2,
    EXPECTED_BBOX_L1_NM,
    EXPECTED_BBOX_L2_NM,
    EXPECTED_BBOX_L3_NM,
    EXPECTED_DB_UNIT_M,
    EXPECTED_L1_NM,
    EXPECTED_L2_NM,
    EXPECTED_L3_NM,
    EXPECTED_TOP_BBOX_NM,
    EXPECTED_TOP_BBOX_UM,
    EXPECTED_TOTAL_AREA_UM2,
    EXPECTED_USER_UNIT_M,
    GATE_MAX_REL_AREA_ERROR,
    GDSPY_ENV_VAR,
    GDSPY_PIN,
    GDSPY_SDIST_SHA256,
    GDSPY_VERSION,
    GDS_FILE,
    GDS_HEADER_VERSION,
    POLY_LAYER,
    RECT_CELL_NAME,
    REF_LAYER,
    GdspyAdapter,
    GdspyInput,
    assess_gdspy_run,
    bbox_nm,
    default_input,
    discover_gdspy,
    flatten_cell,
    gate_results,
    gds_real,
    gdspy_available,
    gdspy_version,
    geometry_sha,
    parse_gds,
    polygon_area_nm2,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-03-131004"
RETAINED_RUN = EVIDENCE_DIR / "gdspy_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "gdspy_smoke_input.json"
RETAINED_GDS = EVIDENCE_DIR / "GdspyProbe.gds"

REAL_GDS_SHA256 = (
    "14422592f8f6e9d5ab0b75a97c22106d28137594087e6167d6e07a4d2148a1cd"
)


def _neutralize_gdspy_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient gdspy discovery surface for hermetic tests.

    gdspy is discovered from ``TEXTLAYOUT_GDSPY`` and from the
    importable ``gdspy`` module. Both are neutralized here; the
    hermetic tests below must not depend on a gdspy install that
    happens to be installed on the machine running the suite.
    ``sys.modules["gdspy"] = None`` makes ``find_spec`` raise
    ``ModuleNotFoundError``, which discovery reports as absent.
    """

    monkeypatch.delenv(GDSPY_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "gdspy", None)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``GdspyAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="GdspyProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _encode_gds_real(value: float) -> bytes:
    """Encode one float as an 8-byte GDSII real (inverse of ``gds_real``)."""

    if value == 0:
        return b"\x00" * 8
    sign = 0x80 if value < 0 else 0
    mantissa: Fraction = Fraction(abs(value)) * 16**14
    exponent = 64
    while mantissa >= 2**56:
        mantissa /= 16
        exponent += 1
    while mantissa < 2**52:
        mantissa *= 16
        exponent -= 1
    assert mantissa.denominator == 1
    return bytes([sign | (exponent & 0x7F)]) + int(mantissa).to_bytes(7, "big")


def _record(rtype: int, dtype: int, body: bytes) -> bytes:
    return struct.pack(">HBB", 4 + len(body), rtype, dtype) + body


def _ascii_record(rtype: int, text: str) -> bytes:
    body = text.encode("ascii")
    if len(body) % 2 != 0:
        body += b"\x00"
    return _record(rtype, 6, body)


def _int16_record(rtype: int, value: int) -> bytes:
    return _record(rtype, 2, struct.pack(">h", value))


def _build_minimal_gds(
    *,
    boundary_xy: list[tuple[int, int]],
    layer: int = 1,
    datatype: int = 0,
    sref: tuple[str, tuple[int, int], float] | None = None,
    cell_name: str = "GdspyProbe",
    top_layer: int | None = None,
) -> bytes:
    """Build a minimal two-cell GDS: one boundary cell plus the top cell.

    The top cell holds an optional SREF (cell name, translation, angle
    in degrees) and one BOUNDARY; the referenced cell holds one
    BOUNDARY. UNITS are the retained file's 0.001 / 1e-9 pair (the
    pair gdspy's writer emits). When an SREF is present the top-cell
    boundary uses ``top_layer`` (default 1) so it does not collide
    with the referenced cell's layer.
    """

    out = b""
    out += _int16_record(0, 600)  # HEADER
    out += _record(1, 2, b"\x00" * 24)  # BGNLIB
    out += _ascii_record(2, "LIB")  # LIBNAME
    out += _record(3, 5, _encode_gds_real(0.001) + _encode_gds_real(1e-9))  # UNITS
    if sref is not None:
        ref_name, _ref_xy, _ref_angle = sref
        out += _record(5, 2, b"\x00" * 24)  # BGNSTR
        out += _ascii_record(6, ref_name)  # STRNAME
        out += _record(8, 0, b"")  # BOUNDARY
        out += _int16_record(13, layer)  # LAYER
        out += _int16_record(14, datatype)  # DATATYPE
        out += _record(16, 3, b"".join(struct.pack(">ii", x, y) for x, y in boundary_xy))  # XY
        out += _record(17, 0, b"")  # ENDEL
        out += _record(7, 0, b"")  # ENDSTR
    out += _record(5, 2, b"\x00" * 24)  # BGNSTR
    out += _ascii_record(6, cell_name)  # STRNAME
    if sref is not None:
        ref_name, ref_xy, ref_angle = sref
        out += _record(10, 0, b"")  # SREF
        out += _ascii_record(18, ref_name)  # SNAME
        if ref_angle:
            out += _record(28, 5, _encode_gds_real(ref_angle))  # ANGLE
        out += _record(16, 3, struct.pack(">ii", *ref_xy))  # XY
        out += _record(17, 0, b"")  # ENDEL
    out += _record(8, 0, b"")  # BOUNDARY
    out += _int16_record(13, top_layer if top_layer is not None else layer)  # LAYER
    out += _int16_record(14, datatype)  # DATATYPE
    out += _record(16, 3, b"".join(struct.pack(">ii", x, y) for x, y in boundary_xy))  # XY
    out += _record(17, 0, b"")  # ENDEL
    out += _record(7, 0, b"")  # ENDSTR
    out += _record(4, 0, b"")  # ENDLIB
    return out


class _FakeBbox:
    """Stand-in for the numpy array ``Cell.get_bounding_box`` returns."""

    def __init__(self, bbox: list[list[float]]) -> None:
        self._bbox = bbox

    def tolist(self) -> list[list[float]]:
        return [list(row) for row in self._bbox]


def _install_fake_gdspy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, wrong_area: bool = False
) -> types.ModuleType:
    """Install a fake ``gdspy`` package whose writer emits the real GDS.

    The fake mirrors the real 1.6.13 semantics the adapter depends
    on: ``GdsLibrary.new_cell`` registers the cell in the library
    and in the module-global ``current_library`` and refuses a name
    already present there (so a second build in the same process
    only works because the adapter makes its fresh library
    current); ``Polygon.area()`` is a shoelace area over the given
    points (or 1.0 for every polygon when ``wrong_area`` is set, so
    the adapter's gates then fail on Gdspy's own reported areas);
    ``Cell.get_polygons(by_spec=True)`` returns the flattened
    predeclared geometry; ``GdsLibrary.write_gds`` emits the
    retained real GDS bytes verbatim; ``read_gds`` populates the
    canned cells. The fake reports the pinned version and the exact
    bbox/total area of the real run.
    """

    pkg = tmp_path / "fake_gdspy_pkg"
    pkg.mkdir()
    init = pkg / "__init__.py"
    init.write_text('__version__ = "1.6.13"\n', encoding="utf-8")

    fake = types.ModuleType("gdspy")
    fake.__version__ = "1.6.13"
    fake.__spec__ = importlib.machinery.ModuleSpec(
        "gdspy", loader=None, origin=str(init)
    )
    fake.__path__ = [str(pkg)]

    class _FakePolygon:
        """Stand-in for ``gdspy.Polygon`` (shoelace area)."""

        def __init__(
            self, points: Any, layer: int = 0, datatype: int = 0
        ) -> None:
            self.points = [list(point) for point in points]
            self.layer = layer
            self.datatype = datatype

        def area(self) -> float:
            if wrong_area:
                return 1.0
            total = 0.0
            pts = self.points
            for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
                total += x1 * y2 - x2 * y1
            return abs(total) / 2.0

    class _FakeRectangle:
        """Stand-in for ``gdspy.Rectangle`` (boolean operand)."""

        def __init__(
            self,
            point1: Any,
            point2: Any,
            layer: int = 0,
            datatype: int = 0,
        ) -> None:
            self.point1 = point1
            self.point2 = point2
            self.layer = layer
            self.datatype = datatype

    class _FakePolygonSet:
        """Stand-in for the ``gdspy.boolean`` result."""

        def __init__(self, polygons: Any) -> None:
            self.polygons = polygons

    class _FakeCellReference:
        """Stand-in for ``gdspy.CellReference``."""

        def __init__(
            self,
            ref_cell: Any,
            origin: Any = (0, 0),
            rotation: Any = None,
            magnification: Any = None,
            x_reflection: bool = False,
        ) -> None:
            self.ref_cell = ref_cell
            self.origin = origin
            self.rotation = rotation
            self.magnification = magnification
            self.x_reflection = x_reflection

    class _FakeCell:
        """Stand-in for ``gdspy.Cell`` (canned probe geometry)."""

        def __init__(self, name: str, *, top: bool = False) -> None:
            self.name = name
            self._top = top

        def add(self, _obj: Any) -> None:
            return None

        def get_polygons(
            self, by_spec: bool = False, depth: Any = None
        ) -> dict[Any, Any]:
            _ = (by_spec, depth)
            if self._top:
                return {
                    (1, 0): [[[0, 0], [100, 0], [100, 50], [0, 50]]],
                    (2, 0): [[[200, 100], [260, 100], [260, 130], [200, 130]]],
                    (3, 0): [[[300, 0], [300, 20], [340, 20], [340, 0]]],
                }
            return {(3, 0): [[[0, 0], [0, 20], [40, 20], [40, 0]]]}

        def get_bounding_box(self) -> _FakeBbox:
            return _FakeBbox([[0.0, 0.0], [340.0, 130.0]])

        @property
        def references(self) -> list[_FakeCellReference]:
            if not self._top:
                return []
            return [
                _FakeCellReference(
                    _FakeCell("GdspyRect"), origin=(300.0, 0.0)
                )
            ]

    class _FakeGdsLibrary:
        """Stand-in for ``gdspy.GdsLibrary``."""

        def __init__(
            self,
            name: str = "library",
            unit: float = 1e-6,
            precision: float = 1e-9,
            **kwargs: Any,
        ) -> None:
            _ = kwargs
            self.name = name
            self.unit = unit
            self.precision = precision
            self.cells: dict[str, _FakeCell] = {}

        def new_cell(self, name: str) -> _FakeCell:
            current = fake.current_library
            if name in current.cells:
                raise ValueError(
                    f"[GDSPY] Cell named {name} already present in library."
                )
            cell = _FakeCell(name, top=(name == "GdspyProbe"))
            self.cells[name] = cell
            if current is not self:
                current.cells[name] = cell
            return cell

        def write_gds(self, filename: Any) -> None:
            # The fake writer emits the retained real GDS bytes
            # verbatim; the library contents do not change the
            # emitted bytes.
            shutil.copyfile(RETAINED_GDS, filename)

        def read_gds(self, filename: Any) -> None:
            _ = filename
            sub = _FakeCell("GdspyRect")
            top = _FakeCell("GdspyProbe", top=True)
            self.cells = {"GdspyRect": sub, "GdspyProbe": top}
            current = fake.current_library
            if current is not self:
                current.cells.update(self.cells)

    def _boolean(
        operand1: Any,
        operand2: Any,
        operation: str,
        precision: float = 0.001,
        max_points: int = 199,
        layer: int = 0,
        datatype: int = 0,
    ) -> _FakePolygonSet:
        _ = (operand1, operand2, operation, precision, max_points, layer, datatype)
        return _FakePolygonSet([[[0, 0], [100, 0], [100, 50], [0, 50]]])

    fake.Polygon = _FakePolygon
    fake.Rectangle = _FakeRectangle
    fake.CellReference = _FakeCellReference
    fake.GdsLibrary = _FakeGdsLibrary
    fake.boolean = _boolean
    fake.current_library = _FakeGdsLibrary()
    monkeypatch.setitem(sys.modules, "gdspy", fake)
    return fake


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_gdspy_is_a_python_only_probe() -> None:
    spec = load_probe_specs()[35]
    assert spec.modules == ("gdspy",)
    assert spec.executables == ()
    assert spec.env_var is None
    assert spec.kind == "python"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 35)
    spec = ToolProbeSpec(target_id=35, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(GDSPY_ENV_VAR, raising=False)
    _install_fake_gdspy(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 35)
    probe = probe_target(target, load_probe_specs()[35], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None and probe.path.endswith("__init__.py")


# --- Adapter shape and absent-module honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = GdspyAdapter()
    assert adapter.name == "gdspy"
    for method in (
        "discover",
        "available",
        "prepare",
        "execute",
        "run",
        "parse",
        "verify",
        "to_evidence",
    ):
        assert callable(getattr(adapter, method))


def test_absent_gdspy_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gdspy_discovery(monkeypatch)
    assert discover_gdspy() is None
    assert gdspy_version() is None
    assert gdspy_available() is False
    adapter = GdspyAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "gdspy"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "gdspy_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_gdspy_version"] == GDSPY_VERSION
    assert evidence["sdist_sha256"] == GDSPY_SDIST_SHA256
    assert evidence["source_pin"] == GDSPY_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gdspy_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = GdspyAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gdspy_discovery(monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="gdspy", readiness_level=2, reason="no dir"
    )
    result = GdspyAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact boolean reference (C5, no gdspy needed) --------------------


def test_exact_reference_matches_predeclared_values() -> None:
    assert BOOL_A_MIN_UM == (0.0, 0.0)
    assert BOOL_A_MAX_UM == (60.0, 50.0)
    assert BOOL_B_MIN_UM == (40.0, 0.0)
    assert BOOL_B_MAX_UM == (100.0, 50.0)
    assert BOOL_LAYER == (1, 0)
    assert POLY_LAYER == (2, 0)
    assert REF_LAYER == (3, 0)
    assert EXPECTED_AREA_L1_UM2 == 5000.0
    assert EXPECTED_AREA_L2_UM2 == 1800.0
    assert EXPECTED_AREA_L3_UM2 == 800.0
    assert EXPECTED_TOTAL_AREA_UM2 == 7600.0
    assert EXPECTED_AREA_L1_NM2 == 5_000_000_000
    assert EXPECTED_AREA_L2_NM2 == 1_800_000_000
    assert EXPECTED_AREA_L3_NM2 == 800_000_000
    assert EXPECTED_TOP_BBOX_UM == (0.0, 0.0, 340.0, 130.0)
    assert EXPECTED_TOP_BBOX_NM == (0, 0, 340000, 130000)
    assert EXPECTED_BBOX_L1_NM == (0, 0, 100000, 50000)
    assert EXPECTED_BBOX_L2_NM == (200000, 100000, 260000, 130000)
    assert EXPECTED_BBOX_L3_NM == (300000, 0, 340000, 20000)
    assert EXPECTED_USER_UNIT_M == 1e-3
    assert EXPECTED_DB_UNIT_M == 1e-9
    assert GDSPY_VERSION == "1.6.13"
    assert GDSPY_PIN == "5234778068e8d85dde955056517dd5f95379b6d4"
    assert GDSPY_SDIST_SHA256 == (
        "38c61a7267f90767d90b8fcdda96c7a629df26e06f7153084c773f3d6363f4f0"
    )
    assert default_input().gdspy_version == GDSPY_VERSION
    assert default_input().sdist_sha256 == GDSPY_SDIST_SHA256
    assert default_input().git_pin == GDSPY_PIN
    assert default_input().component_name == COMPONENT_NAME
    assert default_input().gds_file == GDS_FILE
    assert default_input().bool_a_min_um == BOOL_A_MIN_UM
    assert default_input().bool_b_max_um == BOOL_B_MAX_UM
    assert default_input().rect_cell_name == RECT_CELL_NAME
    assert default_input().user_unit_m == EXPECTED_USER_UNIT_M
    assert default_input().db_unit_m == EXPECTED_DB_UNIT_M


def test_retained_input_parses_as_default_input() -> None:
    parsed = GdspyInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert parsed == default_input()
    assert RETAINED_INPUT.read_text(encoding="utf-8") == (
        default_input().model_dump_json(indent=2) + "\n"
    )


# --- Strict GDSII reader (C4, no gdspy needed) ---------------------------


def test_gds_real_decodes_known_values() -> None:
    assert gds_real(bytes.fromhex("3e4189374bc6a7f0")) == 0.001
    assert gds_real(bytes.fromhex("3944b82fa09b5a54")) == 1e-9
    assert gds_real(bytes.fromhex("425a000000000000")) == 90.0
    assert gds_real(b"\x00" * 8) == 0.0
    with pytest.raises(ValueError, match="4 or 8 bytes"):
        gds_real(b"\x00" * 7)


def test_gds_real_encoder_round_trips() -> None:
    for value in (0.001, 1e-9, 90.0, 180.0, 270.0, 1.0):
        assert gds_real(_encode_gds_real(value)) == value


def test_parser_reads_retained_gds() -> None:
    data = RETAINED_GDS.read_bytes()
    assert len(data) == 388
    assert hashlib.sha256(data).hexdigest() == REAL_GDS_SHA256
    library = parse_gds(data)
    assert library.header_version == GDS_HEADER_VERSION
    assert library.user_unit_m == 0.001
    assert library.db_unit_m == 1e-9
    assert library.libname == "library"
    assert library.cell_order == ("GdspyRect", "GdspyProbe")
    assert library.count("boundary") == 3
    assert library.count("sref") == 1
    assert library.count("path") == 0
    assert library.count("text") == 0
    assert library.skipped_record_types == ()
    top = library.cell(COMPONENT_NAME)
    assert len(top.boundaries) == 2
    assert len(top.srefs) == 1
    assert top.srefs[0].cell == "GdspyRect"
    assert top.srefs[0].xy == (300000, 0)
    assert top.srefs[0].angle_deg == 0.0
    assert top.srefs[0].mirror is False
    layers = flatten_cell(library, COMPONENT_NAME)
    assert set(layers[(1, 0)][0]) == set(EXPECTED_L1_NM)
    assert set(layers[(2, 0)][0]) == set(EXPECTED_L2_NM)
    assert set(layers[(3, 0)][0]) == set(EXPECTED_L3_NM)
    assert polygon_area_nm2(layers[(1, 0)][0]) == EXPECTED_AREA_L1_NM2
    assert polygon_area_nm2(layers[(2, 0)][0]) == EXPECTED_AREA_L2_NM2
    assert polygon_area_nm2(layers[(3, 0)][0]) == EXPECTED_AREA_L3_NM2
    assert bbox_nm(layers[(1, 0)]) == EXPECTED_BBOX_L1_NM
    assert bbox_nm(layers[(2, 0)]) == EXPECTED_BBOX_L2_NM
    assert bbox_nm(layers[(3, 0)]) == EXPECTED_BBOX_L3_NM
    assert bbox_nm([p for v in layers.values() for p in v]) == EXPECTED_TOP_BBOX_NM
    assert geometry_sha(layers) == json.loads(RETAINED_RUN.read_text())["geometry_sha256"]


def test_parser_resolves_sref_rotation() -> None:
    ring = [(0, 0), (0, 30000), (60000, 30000), (60000, 0), (0, 0)]
    data = _build_minimal_gds(
        boundary_xy=ring, layer=2,
        sref=("rect", (200000, 100000), 90.0),
        top_layer=1,
    )
    library = parse_gds(data)
    assert library.db_unit_m == 1e-9
    layers = flatten_cell(library, "GdspyProbe")
    # 90-degree rotation of the 60x30 cell about the origin, then
    # translation by (200000, 100000): x in [170000, 200000],
    # y in [100000, 160000].
    placed = layers[(2, 0)][0]
    assert set(placed) == {
        (200000, 100000), (170000, 100000), (170000, 160000), (200000, 160000),
    }
    assert bbox_nm(layers[(2, 0)]) == (170000, 100000, 200000, 160000)
    assert polygon_area_nm2(placed) == EXPECTED_AREA_L2_NM2


def test_parser_rejects_non_gds() -> None:
    with pytest.raises(ValueError, match="bad GDS record size|truncated"):
        parse_gds(b"not a GDS file at all, just text")


def test_parser_rejects_truncated_stream() -> None:
    with pytest.raises(ValueError, match="truncated"):
        parse_gds(RETAINED_GDS.read_bytes()[:100])


def test_parser_rejects_open_ring() -> None:
    ring = [(0, 0), (0, 50000), (100000, 50000), (100000, 0)]  # no closure
    with pytest.raises(ValueError, match="does not close"):
        parse_gds(_build_minimal_gds(boundary_xy=ring))


def test_parser_rejects_missing_endlib() -> None:
    data = _build_minimal_gds(
        boundary_xy=[(0, 0), (0, 50000), (100000, 50000), (100000, 0), (0, 0)]
    )
    with pytest.raises(ValueError, match="no ENDLIB"):
        parse_gds(data[:-4])


def test_gate_results_match_real_run() -> None:
    library = parse_gds(RETAINED_GDS.read_bytes())
    layers = flatten_cell(library, COMPONENT_NAME)
    top = library.cell(COMPONENT_NAME)
    gates = gate_results(
        header_version=library.header_version,
        user_unit_m=library.user_unit_m,
        db_unit_m=library.db_unit_m,
        cell_names=list(library.cell_order),
        top_sref_cells=[ref.cell for ref in top.srefs],
        referenced_cells_have_no_srefs=all(
            len(library.cell(ref.cell).srefs) == 0 for ref in top.srefs
        ),
        element_counts=dict(library.element_counts),
        skipped_record_types=list(library.skipped_record_types),
        layers=layers,
        gdspy_bbox_um=(0.0, 0.0, 340.0, 130.0),
        gdspy_area_um2=7600.0,
        gdspy_reread_bbox_um=(0.0, 0.0, 340.0, 130.0),
        gdspy_reread_area_um2=7600.0,
    )
    assert len(gates) == 29
    assert all(gates.values())


# --- Fake-module execution path (C4, deterministic, no real gdspy) -------


def test_fake_gdspy_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(GDSPY_ENV_VAR, raising=False)
    _install_fake_gdspy(monkeypatch, tmp_path)
    assert gdspy_available() is True
    assert gdspy_version() == GDSPY_VERSION
    assert discover_gdspy() is not None
    adapter = GdspyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["total_area_um2"] == 7600.0
    assert result.extracted_quantities["area_l1_um2"] == 5000.0
    assert result.extracted_quantities["area_l2_um2"] == 1800.0
    assert result.extracted_quantities["area_l3_um2"] == 800.0
    assert result.extracted_quantities["rel_total_area_error"] == 0.0
    assert result.extracted_quantities["gdspy_area_um2"] == 7600.0
    assert result.extracted_quantities["gdspy_reread_area_um2"] == 7600.0
    assert result.extracted_quantities["gdspy_bbox_um"] == [0.0, 0.0, 340.0, 130.0]
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_gdspy_version"] == GDSPY_VERSION
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.total_area_um2 == 7600.0
    assert assessment.area_l3_um2 == 800.0
    assert assessment.gdspy_area_um2 == 7600.0
    assert assessment.gdspy_reread_area_um2 == 7600.0
    assert assessment.gdspy_bbox_um == EXPECTED_TOP_BBOX_UM
    assert assessment.gdspy_reread_bbox_um == EXPECTED_TOP_BBOX_UM
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    assert assessment.top_bbox_nm == EXPECTED_TOP_BBOX_NM
    # The fake writer emits the retained real GDS bytes verbatim.
    assert (tmp_path / "probe-run" / GDS_FILE).read_bytes() == RETAINED_GDS.read_bytes()
    # A second build in the same process works: the adapter makes its
    # fresh library current, so the fake's duplicate-name guard does
    # not fire on the probe cell names.
    prepared2 = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run-2")
    result2 = adapter.execute(prepared2)
    assert result2.status == "executed"
    assert result2.extracted_quantities["all_gates_pass"] is True


def test_fake_gdspy_wrong_area_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(GDSPY_ENV_VAR, raising=False)
    _install_fake_gdspy(monkeypatch, tmp_path, wrong_area=True)
    adapter = GdspyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.readiness_level == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = GdspyAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.area_l1_um2 == 5000.0
    assert assessment.area_l2_um2 == 1800.0
    assert assessment.area_l3_um2 == 800.0
    assert assessment.total_area_um2 == 7600.0
    assert assessment.expected_total_area_um2 == 7600.0
    assert assessment.rel_total_area_error == 0.0
    assert assessment.rel_area_l1_error == 0.0
    assert assessment.rel_area_l2_error == 0.0
    assert assessment.rel_area_l3_error == 0.0
    assert assessment.rel_db_unit_error == 0.0
    assert assessment.rel_user_unit_error == 0.0
    assert assessment.top_bbox_nm == EXPECTED_TOP_BBOX_NM
    assert assessment.gdspy_bbox_um == EXPECTED_TOP_BBOX_UM
    assert assessment.gdspy_area_um2 == 7600.0
    assert assessment.gdspy_reread_area_um2 == 7600.0
    assert assessment.gdspy_reread_bbox_um == EXPECTED_TOP_BBOX_UM
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_gds_matches_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    library = parse_gds(RETAINED_GDS.read_bytes())
    layers = flatten_cell(library, COMPONENT_NAME)
    assert record["gds_sha256"] == REAL_GDS_SHA256
    assert record["gds_bytes"] == 388
    assert record["layers"]["1/0"]["area_nm2"] == EXPECTED_AREA_L1_NM2
    assert record["layers"]["2/0"]["area_nm2"] == EXPECTED_AREA_L2_NM2
    assert record["layers"]["3/0"]["area_nm2"] == EXPECTED_AREA_L3_NM2
    assert record["layers"]["1/0"]["ring_nm"] == [
        list(p) for p in layers[(1, 0)][0]
    ]
    assert record["layers"]["2/0"]["ring_nm"] == [
        list(p) for p in layers[(2, 0)][0]
    ]
    assert record["layers"]["3/0"]["ring_nm"] == [
        list(p) for p in layers[(3, 0)][0]
    ]
    assert record["input_file_hashes"][GDS_FILE] == REAL_GDS_SHA256
    assert geometry_sha(layers) == record["geometry_sha256"]


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["layers"]["1/0"]["ring_nm"][2] = [99999, 50000]
    record["all_gates_pass"] = True
    assessment = assess_gdspy_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_recorded_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["layers"]["1/0"]["area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_gdspy_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gdspy_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gdspy_report"]["area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_gdspy_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gdspy_reread_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gdspy_reread"]["area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_gdspy_run(record)
    assert assessment.all_gates_pass is False


# --- Live test (real gdspy; runs when the pinned package is present) ----


def test_live_gdspy_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned gdspy 1.6.13.

    gdspy is NOT a core dependency (absent from pyproject.toml /
    uv.lock), so this skips in CI (never fails) and runs wherever the
    pinned isolated install is present.
    """

    if not gdspy_available():
        pytest.skip("pinned gdspy 1.6.13 not importable")
    adapter = GdspyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["total_area_um2"] == pytest.approx(
        EXPECTED_TOTAL_AREA_UM2, rel=GATE_MAX_REL_AREA_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "live-run")
    assert assessment.all_gates_pass is True
