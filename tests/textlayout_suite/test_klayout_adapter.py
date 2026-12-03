"""klayout typed adapter: absent-tool honesty, rectangle execution, reference.

The deterministic tests run without klayout installed: they exercise
the missing-module path, the strict GDSII parser on canned bytes and
the retained real GDS, the predeclared geometry truth, and the
adapter's run path behind a fake ``klayout`` module whose writer
emits the retained real GDS bytes. The live test runs the adapter
against the real pinned klayout 0.30.9; it runs whenever the pinned
package is importable (it is a core dependency, pinned to 0.30.9 in
uv.lock) and skips (never fails) when it is absent.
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
from textlayout.solvers.klayout_adapter import (
    COMPONENT_NAME,
    DRC_FAIL_MIN_WIDTH_L1_UM,
    DRC_FAIL_MIN_WIDTH_L2_UM,
    DRC_PASS_MIN_WIDTH_UM,
    EXPECTED_AREA_L1_NM2,
    EXPECTED_AREA_L1_UM2,
    EXPECTED_AREA_L2_NM2,
    EXPECTED_AREA_L2_UM2,
    EXPECTED_BBOX_L1_NM,
    EXPECTED_BBOX_L2_NM,
    EXPECTED_DB_UNIT_M,
    EXPECTED_DRC_FAIL_VIOLATIONS,
    EXPECTED_DRC_PASS_VIOLATIONS,
    EXPECTED_L1_NM,
    EXPECTED_L2_NM,
    EXPECTED_TOP_BBOX_NM,
    EXPECTED_TOP_BBOX_UM,
    EXPECTED_TOTAL_AREA_UM2,
    GATE_MAX_REL_AREA_ERROR,
    KLAYOUT_ENV_VAR,
    KLAYOUT_PIN,
    KLAYOUT_VERSION,
    KLAYOUT_WHEEL_SHA256,
    GDS_FILE,
    GDS_HEADER_VERSION,
    RECT_CELL_NAME,
    KlayoutAdapter,
    KlayoutInput,
    assess_klayout_run,
    bbox_nm,
    default_input,
    discover_klayout,
    flatten_cell,
    gate_results,
    gds_real,
    klayout_available,
    klayout_version,
    geometry_sha,
    parse_gds,
    polygon_area_nm2,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-03-120304"
RETAINED_RUN = EVIDENCE_DIR / "klayout_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "klayout_smoke_input.json"
RETAINED_GDS = EVIDENCE_DIR / "KlayoutProbe.gds"

REAL_GDS_SHA256 = (
    "dcc759ed141be88779c93eedc1608b2b70456d75303e265551b8c9a6eb4d6270"
)


def _neutralize_klayout_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient klayout discovery surface for hermetic tests.

    klayout is discovered from ``TEXTLAYOUT_KLAYOUT`` and from the
    importable ``klayout`` module. Both are neutralized here; the
    hermetic tests below must not depend on a klayout install that
    happens to be installed on the machine running the suite.
    ``sys.modules["klayout"] = None`` makes ``find_spec`` raise
    ``ModuleNotFoundError``, which discovery reports as absent.
    """

    monkeypatch.delenv(KLAYOUT_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "klayout", None)
    monkeypatch.setitem(sys.modules, "klayout.db", None)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``KlayoutAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="KlayoutProbe", parameters={}),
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
    cell_name: str = "KlayoutProbe",
    top_layer: int | None = None,
) -> bytes:
    """Build a minimal two-cell GDS: one boundary cell plus the top cell.

    The top cell holds an optional SREF (cell name, translation, angle
    in degrees) and one BOUNDARY; the referenced cell holds one
    BOUNDARY. UNITS are the retained file's 0.001 / 1e-9 pair. When an
    SREF is present the top-cell boundary uses ``top_layer`` (default
    1) so it does not collide with the referenced cell's layer.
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
            out += _record(27, 5, _encode_gds_real(ref_angle))  # ANGLE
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


class _FakeBox:
    """Stand-in for kdb.Box (integer dbu bbox)."""

    def __init__(self, left: int, bottom: int, right: int, top: int) -> None:
        self.left = left
        self.bottom = bottom
        self.right = right
        self.top = top


class _FakeShapes:
    def insert(self, _shape: Any) -> None:
        return None


class _FakeCell:
    """Minimal stand-in for klayout.db.Cell (never a real build)."""

    def __init__(self, name: str, area_l1: float = 5000.0) -> None:
        self.name = name
        self._area_l1 = area_l1

    def shapes(self, _layer: Any) -> _FakeShapes:
        return _FakeShapes()

    def insert(self, _inst: Any) -> None:
        return None

    def cell_index(self) -> int:
        return 1

    def bbox(self, layer: Any = None) -> _FakeBox:
        if layer == 0:
            # Layer (1, 0): 100 um wide, 50 um high at the true area;
            # a wrong area narrows the box (width = area / 50 um).
            width_nm = int(self._area_l1 / 50.0 * 1000)
            return _FakeBox(0, 0, width_nm, 50000)
        if layer == 1:
            return _FakeBox(200000, 100000, 260000, 130000)
        return _FakeBox(0, 0, 260000, 130000)

    def begin_shapes_rec(self, layer: Any) -> Any:
        # The fake Region reads the layer's minimum shape width from
        # this handle: layer 0 is the (1, 0) box, layer 1 the (2, 0) box.
        if layer == 0:
            return ("region", min(int(self._area_l1 / 50.0 * 1000), 50000))
        return ("region", 30000)


class _FakeEdgePairs:
    def __init__(self, count: int) -> None:
        self._count = count

    def count(self) -> int:
        return self._count

    def __len__(self) -> int:
        return self._count

    def is_empty(self) -> bool:
        return self._count == 0


class _FakeRegion:
    """Stand-in for klayout.db.Region with a real width rule.

    ``width_check(d)`` reports 0 violations when the rule is at most
    the layer's minimum shape width and exactly 1 otherwise -- the
    same discriminating behaviour the real Region shows on the probe
    geometry (50 um wide on (1, 0), 30 um wide on (2, 0)).
    """

    def __init__(self, handle: Any) -> None:
        self._min_width_nm = int(handle[1])

    def width_check(self, min_width_nm: int) -> _FakeEdgePairs:
        return _FakeEdgePairs(0 if min_width_nm <= self._min_width_nm else 1)


class _FakeLayout:
    """Stand-in for klayout.db.Layout (never a real build)."""

    def __init__(self, area_l1: float = 5000.0) -> None:
        self.dbu = 0.001
        self._area_l1 = area_l1
        self._cells: dict[str, _FakeCell] = {}

    def layer(self, layer: int, datatype: int) -> int:
        return 0 if (layer, datatype) == (1, 0) else 1

    def create_cell(self, name: str) -> _FakeCell:
        cell = _FakeCell(name, area_l1=self._area_l1)
        self._cells[name] = cell
        return cell

    def write(self, filename: Any) -> None:
        shutil.copyfile(RETAINED_GDS, filename)


class _FakeKDB:
    """Stand-in for the klayout.db module used by the adapter."""

    def __init__(self, area_l1: float = 5000.0) -> None:
        self._area_l1 = area_l1

    def Layout(self) -> _FakeLayout:
        return _FakeLayout(area_l1=self._area_l1)

    @staticmethod
    def Box(x1: int, y1: int, x2: int, y2: int) -> tuple[int, int, int, int]:
        return (x1, y1, x2, y2)

    @staticmethod
    def Trans(rot: int, mirrx: bool, x: int, y: int) -> Any:
        return ("Trans", rot, mirrx, x, y)

    @staticmethod
    def CellInstArray(cell: Any, trans: Any) -> Any:
        return ("CellInstArray", cell, trans)

    def Region(self, handle: Any) -> _FakeRegion:
        return _FakeRegion(handle)


def _install_fake_klayout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, area_l1: float = 5000.0
) -> types.ModuleType:
    """Install a fake ``klayout`` package whose writer emits the real GDS.

    The fake reports the pinned version and the exact bbox/areas of the
    real run (or a wrong layer-1 area, when ``area_l1`` is overridden --
    the layer-1 bbox then spans only ``area_l1`` um^2 and the fake
    Region's minimum width shrinks with it, so the adapter's gates
    fail on the klayout-reported area and on the DRC pass rule), so the
    adapter's execute/parse/compare path is exercised deterministically
    without the real library.
    """

    pkg = tmp_path / "fake_klayout_pkg"
    pkg.mkdir()
    init = pkg / "__init__.py"
    init.write_text('__version__ = "0.30.9"\n', encoding="utf-8")
    db_dir = pkg / "db"
    db_dir.mkdir()
    db_init = db_dir / "__init__.py"
    db_init.write_text("", encoding="utf-8")

    fake_db = types.ModuleType("klayout.db")
    fake_db.__spec__ = importlib.machinery.ModuleSpec(
        "klayout.db", loader=None, origin=str(db_init)
    )
    for name in ("Layout", "Box", "Trans", "CellInstArray", "Region"):
        setattr(fake_db, name, getattr(_FakeKDB(area_l1), name))

    fake = types.ModuleType("klayout")
    fake.__version__ = "0.30.9"
    fake.__spec__ = importlib.machinery.ModuleSpec(
        "klayout", loader=None, origin=str(init)
    )
    fake.__path__ = [str(pkg)]
    fake.db = fake_db
    monkeypatch.setitem(sys.modules, "klayout", fake)
    monkeypatch.setitem(sys.modules, "klayout.db", fake_db)
    return fake


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_klayout_is_a_python_plus_executable_probe() -> None:
    spec = load_probe_specs()[33]
    assert spec.modules == ("klayout.db",)
    assert spec.executables == ("klayout", "klayout_app")
    assert spec.env_var is None
    assert spec.kind == "python+executable"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 33)
    spec = ToolProbeSpec(target_id=33, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(KLAYOUT_ENV_VAR, raising=False)
    _install_fake_klayout(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 33)
    probe = probe_target(target, load_probe_specs()[33], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None and probe.path.endswith("__init__.py")


# --- Adapter shape and absent-module honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = KlayoutAdapter()
    assert adapter.name == "klayout"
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


def test_absent_klayout_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_klayout_discovery(monkeypatch)
    assert discover_klayout() is None
    assert klayout_version() is None
    assert klayout_available() is False
    adapter = KlayoutAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "klayout"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "klayout_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_klayout_version"] == KLAYOUT_VERSION
    assert evidence["wheel_sha256"] == KLAYOUT_WHEEL_SHA256
    assert evidence["source_pin"] == KLAYOUT_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_klayout_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = KlayoutAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_klayout_discovery(monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="klayout", readiness_level=2, reason="no dir"
    )
    result = KlayoutAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact rectangle reference (C5, no klayout needed) --------------------


def test_exact_reference_matches_predeclared_values() -> None:
    assert EXPECTED_AREA_L1_UM2 == 5000.0
    assert EXPECTED_AREA_L2_UM2 == 1800.0
    assert EXPECTED_TOTAL_AREA_UM2 == 6800.0
    assert EXPECTED_AREA_L1_NM2 == 5_000_000_000
    assert EXPECTED_AREA_L2_NM2 == 1_800_000_000
    assert EXPECTED_TOP_BBOX_UM == (0.0, 0.0, 260.0, 130.0)
    assert EXPECTED_TOP_BBOX_NM == (0, 0, 260000, 130000)
    assert EXPECTED_BBOX_L1_NM == (0, 0, 100000, 50000)
    assert EXPECTED_BBOX_L2_NM == (200000, 100000, 260000, 130000)
    assert EXPECTED_DB_UNIT_M == 1e-9
    assert KLAYOUT_VERSION == "0.30.9"
    assert KLAYOUT_PIN == "6270877110ef808dd442fd2244164cec06a7b10e"
    assert DRC_PASS_MIN_WIDTH_UM == 10.0
    assert DRC_FAIL_MIN_WIDTH_L1_UM == 60.0
    assert DRC_FAIL_MIN_WIDTH_L2_UM == 40.0
    assert EXPECTED_DRC_PASS_VIOLATIONS == 0
    assert EXPECTED_DRC_FAIL_VIOLATIONS == 1
    assert default_input().klayout_version == KLAYOUT_VERSION
    assert default_input().wheel_sha256 == KLAYOUT_WHEEL_SHA256
    assert default_input().git_pin == KLAYOUT_PIN
    assert default_input().component_name == COMPONENT_NAME
    assert default_input().gds_file == GDS_FILE
    assert default_input().rect_width_um == 100.0
    assert default_input().rect_height_um == 50.0
    assert default_input().lib_offset_um == (200.0, 100.0)
    assert default_input().db_unit_m == 1e-9
    assert default_input().drc_pass_min_width_um == 10.0
    assert default_input().drc_fail_min_width_l1_um == 60.0
    assert default_input().drc_fail_min_width_l2_um == 40.0
    assert default_input().rect_cell_name == RECT_CELL_NAME


def test_retained_input_parses_as_default_input() -> None:
    parsed = KlayoutInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert parsed == default_input()
    assert RETAINED_INPUT.read_text(encoding="utf-8") == (
        default_input().model_dump_json(indent=2) + "\n"
    )


# --- Strict GDSII reader (C4, no klayout needed) ---------------------------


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
    assert len(data) == 326
    assert hashlib.sha256(data).hexdigest() == REAL_GDS_SHA256
    library = parse_gds(data)
    assert library.header_version == GDS_HEADER_VERSION
    assert library.db_unit_m == 1e-9
    assert library.user_unit_m == 0.001
    assert library.libname == "LIB"
    assert library.cell_order == ("KlayoutRect", "KlayoutProbe")
    assert library.count("boundary") == 2
    assert library.count("sref") == 1
    assert library.count("path") == 0
    assert library.count("text") == 0
    assert library.skipped_record_types == ()
    top = library.cell(COMPONENT_NAME)
    assert len(top.boundaries) == 1
    assert len(top.srefs) == 1
    assert top.srefs[0].cell == "KlayoutRect"
    assert top.srefs[0].xy == (200000, 100000)
    assert top.srefs[0].angle_deg == 0.0
    assert top.srefs[0].mirror is False
    layers = flatten_cell(library, COMPONENT_NAME)
    assert set(layers[(1, 0)][0]) == set(EXPECTED_L1_NM)
    assert set(layers[(2, 0)][0]) == set(EXPECTED_L2_NM)
    assert polygon_area_nm2(layers[(1, 0)][0]) == EXPECTED_AREA_L1_NM2
    assert polygon_area_nm2(layers[(2, 0)][0]) == EXPECTED_AREA_L2_NM2
    assert bbox_nm(layers[(1, 0)]) == EXPECTED_BBOX_L1_NM
    assert bbox_nm(layers[(2, 0)]) == EXPECTED_BBOX_L2_NM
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
    layers = flatten_cell(library, "KlayoutProbe")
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
        db_unit_m=library.db_unit_m,
        cell_names=list(library.cell_order),
        top_sref_cells=[ref.cell for ref in top.srefs],
        referenced_cells_have_no_srefs=all(
            len(library.cell(ref.cell).srefs) == 0 for ref in top.srefs
        ),
        element_counts=dict(library.element_counts),
        skipped_record_types=list(library.skipped_record_types),
        layers=layers,
        kl_bbox_um=(0.0, 0.0, 260.0, 130.0),
        kl_area_l1_um2=5000.0,
        kl_area_l2_um2=1800.0,
        drc_pass_violations_l1=0,
        drc_pass_violations_l2=0,
        drc_fail_violations_l1=1,
        drc_fail_violations_l2=1,
    )
    assert len(gates) == 26
    assert all(gates.values())


# --- Fake-module execution path (C4, deterministic, no real klayout) -------


def test_fake_klayout_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(KLAYOUT_ENV_VAR, raising=False)
    _install_fake_klayout(monkeypatch, tmp_path)
    assert klayout_available() is True
    assert klayout_version() == KLAYOUT_VERSION
    assert discover_klayout() is not None
    adapter = KlayoutAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["total_area_um2"] == 6800.0
    assert result.extracted_quantities["area_l1_um2"] == 5000.0
    assert result.extracted_quantities["area_l2_um2"] == 1800.0
    assert result.extracted_quantities["rel_total_area_error"] == 0.0
    assert result.extracted_quantities["drc_pass_violations_l1"] == 0
    assert result.extracted_quantities["drc_pass_violations_l2"] == 0
    assert result.extracted_quantities["drc_fail_violations_l1"] == 1
    assert result.extracted_quantities["drc_fail_violations_l2"] == 1
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_klayout_version"] == KLAYOUT_VERSION
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.total_area_um2 == 6800.0
    assert assessment.drc_pass_violations_l1 == 0
    assert assessment.drc_pass_violations_l2 == 0
    assert assessment.drc_fail_violations_l1 == 1
    assert assessment.drc_fail_violations_l2 == 1
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    assert assessment.top_bbox_nm == EXPECTED_TOP_BBOX_NM
    # The fake writer emits the retained real GDS bytes verbatim.
    assert (tmp_path / "probe-run" / GDS_FILE).read_bytes() == RETAINED_GDS.read_bytes()


def test_fake_klayout_wrong_area_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(KLAYOUT_ENV_VAR, raising=False)
    _install_fake_klayout(monkeypatch, tmp_path, area_l1=1.0)
    adapter = KlayoutAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.readiness_level == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = KlayoutAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.area_l1_um2 == 5000.0
    assert assessment.area_l2_um2 == 1800.0
    assert assessment.total_area_um2 == 6800.0
    assert assessment.expected_total_area_um2 == 6800.0
    assert assessment.rel_total_area_error == 0.0
    assert assessment.rel_area_l1_error == 0.0
    assert assessment.rel_area_l2_error == 0.0
    assert assessment.rel_db_unit_error == 0.0
    assert assessment.top_bbox_nm == EXPECTED_TOP_BBOX_NM
    assert assessment.klayout_bbox_um == EXPECTED_TOP_BBOX_UM
    assert assessment.drc_pass_violations_l1 == 0
    assert assessment.drc_pass_violations_l2 == 0
    assert assessment.drc_fail_violations_l1 == 1
    assert assessment.drc_fail_violations_l2 == 1
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_gds_matches_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    library = parse_gds(RETAINED_GDS.read_bytes())
    layers = flatten_cell(library, COMPONENT_NAME)
    assert record["gds_sha256"] == REAL_GDS_SHA256
    assert record["gds_bytes"] == 326
    assert record["layers"]["1/0"]["area_nm2"] == EXPECTED_AREA_L1_NM2
    assert record["layers"]["2/0"]["area_nm2"] == EXPECTED_AREA_L2_NM2
    assert record["layers"]["1/0"]["ring_nm"] == [
        list(p) for p in layers[(1, 0)][0]
    ]
    assert record["layers"]["2/0"]["ring_nm"] == [
        list(p) for p in layers[(2, 0)][0]
    ]
    assert record["input_file_hashes"][GDS_FILE] == REAL_GDS_SHA256
    assert geometry_sha(layers) == record["geometry_sha256"]


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["layers"]["1/0"]["ring_nm"][2] = [99999, 50000]
    record["all_gates_pass"] = True
    assessment = assess_klayout_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_recorded_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["layers"]["1/0"]["area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_klayout_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_drc_count() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["drc"]["fail_violations_l1"] = 0
    record["all_gates_pass"] = True
    assessment = assess_klayout_run(record)
    assert assessment.all_gates_pass is False


# --- Live test (real klayout; runs when the pinned package is present) ----


def test_live_klayout_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned klayout 0.30.9.

    klayout is a core dependency pinned to 0.30.9 in uv.lock, so this
    runs in CI on every matrix job and skips (never fails) only when
    the pinned package is absent.
    """

    if not klayout_available():
        pytest.skip("pinned klayout 0.30.9 not importable")
    adapter = KlayoutAdapter()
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
