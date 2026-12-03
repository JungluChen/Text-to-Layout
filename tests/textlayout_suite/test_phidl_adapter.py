"""phidl typed adapter: absent-tool honesty, rectangle execution, reference.

The deterministic tests run without phidl installed: they exercise
the missing-module path, the strict GDSII parser on canned bytes and
the retained real GDS, the predeclared geometry truth, and the
adapter's run path behind a fake ``phidl`` module whose writer
emits the retained real GDS bytes. The live test runs the adapter
against the real pinned phidl 1.7.2; it runs whenever the pinned
package is importable and skips (never fails) when it is absent
(phidl is not a core dependency, so CI skips it).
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
from textlayout.solvers.phidl_adapter import (
    COMPONENT_NAME,
    EXPECTED_AREA_L1_NM2,
    EXPECTED_AREA_L1_UM2,
    EXPECTED_AREA_L2_NM2,
    EXPECTED_AREA_L2_UM2,
    EXPECTED_BBOX_L1_NM,
    EXPECTED_BBOX_L2_NM,
    EXPECTED_DB_UNIT_M,
    EXPECTED_L1_NM,
    EXPECTED_L2_NM,
    EXPECTED_TOP_BBOX_NM,
    EXPECTED_TOP_BBOX_UM,
    EXPECTED_TOTAL_AREA_UM2,
    GATE_MAX_REL_AREA_ERROR,
    GDSPY_VERSION,
    PHIDL_ENV_VAR,
    PHIDL_PIN,
    PHIDL_SDIST_SHA256,
    PHIDL_VERSION,
    GDS_FILE,
    GDS_HEADER_VERSION,
    RECT_CELL_NAME,
    PhidlAdapter,
    PhidlInput,
    assess_phidl_run,
    bbox_nm,
    default_input,
    discover_phidl,
    flatten_cell,
    gate_results,
    gds_real,
    phidl_available,
    phidl_version,
    geometry_sha,
    parse_gds,
    polygon_area_nm2,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-03-122705"
RETAINED_RUN = EVIDENCE_DIR / "phidl_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "phidl_smoke_input.json"
RETAINED_GDS = EVIDENCE_DIR / "PhidlProbe.gds"

REAL_GDS_SHA256 = (
    "a47edcb4deea9f663f1c725b72aa5dc3048ae6b8579e459e40bd0d3f6ed2092b"
)


def _neutralize_phidl_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient phidl discovery surface for hermetic tests.

    phidl is discovered from ``TEXTLAYOUT_PHIDL`` and from the
    importable ``phidl`` module. Both are neutralized here; the
    hermetic tests below must not depend on a phidl install that
    happens to be installed on the machine running the suite.
    ``sys.modules["phidl"] = None`` makes ``find_spec`` raise
    ``ModuleNotFoundError``, which discovery reports as absent.
    """

    monkeypatch.delenv(PHIDL_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "phidl", None)
    monkeypatch.setitem(sys.modules, "phidl.geometry", None)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``PhidlAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="PhidlProbe", parameters={}),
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
    cell_name: str = "PhidlProbe",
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
    """Stand-in for the numpy array ``Device.bbox`` returns."""

    def __init__(self, bbox: list[list[float]]) -> None:
        self._bbox = bbox

    def tolist(self) -> list[list[float]]:
        return [list(row) for row in self._bbox]


class _FakeRef:
    """Stand-in for ``DeviceReference`` (``add_ref`` result)."""

    def move(self, _offset: Any) -> None:
        return None


class _FakeDevice:
    """Stand-in for ``phidl.Device`` (never a real build)."""

    def __init__(self, name: str = "PhidlProbe", area_total: float = 6800.0) -> None:
        self.name = name
        self._area_total = area_total

    def add_polygon(self, _points: Any, layer: Any = None) -> None:
        return None

    def add_ref(self, _device: Any) -> _FakeRef:
        return _FakeRef()

    @property
    def bbox(self) -> _FakeBbox:
        return _FakeBbox([[0.0, 0.0], [260.0, 130.0]])

    def area(self) -> float:
        return self._area_total

    def write_gds(self, filename: Any, cellname: str | None = None) -> None:
        # The fake writer emits the retained real GDS bytes verbatim;
        # the cellname is accepted (as the real API accepts it) and
        # does not change the emitted bytes.
        shutil.copyfile(RETAINED_GDS, filename)


class _FakeGeometry:
    """Stand-in for the ``phidl.geometry`` module."""

    def __init__(self, area_total: float = 6800.0) -> None:
        self._area_total = area_total

    def rectangle(self, size: Any = None, layer: Any = None) -> _FakeDevice:
        # ``pg.rectangle`` returns a Device named "rectangle"; the
        # adapter renames it to PhidlRect.
        return _FakeDevice(name="rectangle", area_total=self._area_total)


def _install_fake_phidl(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, area_total: float = 6800.0
) -> types.ModuleType:
    """Install a fake ``phidl`` package whose writer emits the real GDS.

    The fake reports the pinned version and the exact bbox/total area
    of the real run (or a wrong total area, when ``area_total`` is
    overridden -- the adapter's gates then fail on PHIDL's own
    reported area), so the adapter's execute/parse/compare path is
    exercised deterministically without the real library.
    """

    pkg = tmp_path / "fake_phidl_pkg"
    pkg.mkdir()
    init = pkg / "__init__.py"
    init.write_text('__version__ = "1.7.2"\n', encoding="utf-8")
    geo_dir = pkg / "geometry"
    geo_dir.mkdir()
    geo_init = geo_dir / "__init__.py"
    geo_init.write_text("", encoding="utf-8")

    fake_geo = types.ModuleType("phidl.geometry")
    fake_geo.__spec__ = importlib.machinery.ModuleSpec(
        "phidl.geometry", loader=None, origin=str(geo_init)
    )
    fake_geo.rectangle = _FakeGeometry(area_total).rectangle

    fake = types.ModuleType("phidl")
    fake.__version__ = "1.7.2"
    fake.__spec__ = importlib.machinery.ModuleSpec(
        "phidl", loader=None, origin=str(init)
    )
    fake.__path__ = [str(pkg)]
    fake.geometry = fake_geo

    class _AreaDevice(_FakeDevice):
        """Top Device carrying the requested total area."""

        def __init__(self, name: str = "PhidlProbe") -> None:
            super().__init__(name, area_total=area_total)

    fake.Device = _AreaDevice
    monkeypatch.setitem(sys.modules, "phidl", fake)
    monkeypatch.setitem(sys.modules, "phidl.geometry", fake_geo)
    return fake


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_phidl_is_a_python_only_probe() -> None:
    spec = load_probe_specs()[34]
    assert spec.modules == ("phidl",)
    assert spec.executables == ()
    assert spec.env_var is None
    assert spec.kind == "python"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 34)
    spec = ToolProbeSpec(target_id=34, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(PHIDL_ENV_VAR, raising=False)
    _install_fake_phidl(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 34)
    probe = probe_target(target, load_probe_specs()[34], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None and probe.path.endswith("__init__.py")


# --- Adapter shape and absent-module honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = PhidlAdapter()
    assert adapter.name == "phidl"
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


def test_absent_phidl_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_phidl_discovery(monkeypatch)
    assert discover_phidl() is None
    assert phidl_version() is None
    assert phidl_available() is False
    adapter = PhidlAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "phidl"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "phidl_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_phidl_version"] == PHIDL_VERSION
    assert evidence["sdist_sha256"] == PHIDL_SDIST_SHA256
    assert evidence["source_pin"] == PHIDL_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_phidl_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = PhidlAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_phidl_discovery(monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="phidl", readiness_level=2, reason="no dir"
    )
    result = PhidlAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact rectangle reference (C5, no phidl needed) --------------------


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
    assert PHIDL_VERSION == "1.7.2"
    assert PHIDL_PIN == "88a66073823c0d3c27790ef644990c2322c8c323"
    assert PHIDL_SDIST_SHA256 == "9cda9fdf52035b11b27ab58e165bd627ebabe8f5f4d1c6764861830c36cf7896"
    assert GDSPY_VERSION == "1.6.13"
    assert default_input().phidl_version == PHIDL_VERSION
    assert default_input().sdist_sha256 == PHIDL_SDIST_SHA256
    assert default_input().git_pin == PHIDL_PIN
    assert default_input().component_name == COMPONENT_NAME
    assert default_input().gds_file == GDS_FILE
    assert default_input().rect_width_um == 100.0
    assert default_input().rect_height_um == 50.0
    assert default_input().lib_offset_um == (200.0, 100.0)
    assert default_input().db_unit_m == 1e-9
    assert default_input().sdist_sha256 == PHIDL_SDIST_SHA256
    assert default_input().rect_cell_name == RECT_CELL_NAME


def test_retained_input_parses_as_default_input() -> None:
    parsed = PhidlInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert parsed == default_input()
    assert RETAINED_INPUT.read_text(encoding="utf-8") == (
        default_input().model_dump_json(indent=2) + "\n"
    )


# --- Strict GDSII reader (C4, no phidl needed) ---------------------------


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
    assert len(data) == 342
    assert hashlib.sha256(data).hexdigest() == REAL_GDS_SHA256
    library = parse_gds(data)
    assert library.header_version == GDS_HEADER_VERSION
    assert library.db_unit_m == 1e-9
    assert library.user_unit_m == 0.001
    assert library.libname == "library"
    assert library.cell_order == ("PhidlProbe", "PhidlRect")
    assert library.count("boundary") == 2
    assert library.count("sref") == 1
    assert library.count("path") == 0
    assert library.count("text") == 0
    assert library.skipped_record_types == ()
    top = library.cell(COMPONENT_NAME)
    assert len(top.boundaries) == 1
    assert len(top.srefs) == 1
    assert top.srefs[0].cell == "PhidlRect"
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
    layers = flatten_cell(library, "PhidlProbe")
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
        phidl_bbox_um=(0.0, 0.0, 260.0, 130.0),
        phidl_area_um2=6800.0,
    )
    assert len(gates) == 21
    assert all(gates.values())


# --- Fake-module execution path (C4, deterministic, no real phidl) -------


def test_fake_phidl_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(PHIDL_ENV_VAR, raising=False)
    _install_fake_phidl(monkeypatch, tmp_path)
    assert phidl_available() is True
    assert phidl_version() == PHIDL_VERSION
    assert discover_phidl() is not None
    adapter = PhidlAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["total_area_um2"] == 6800.0
    assert result.extracted_quantities["area_l1_um2"] == 5000.0
    assert result.extracted_quantities["area_l2_um2"] == 1800.0
    assert result.extracted_quantities["rel_total_area_error"] == 0.0
    assert result.extracted_quantities["phidl_area_um2"] == 6800.0
    assert result.extracted_quantities["phidl_bbox_um"] == [0.0, 0.0, 260.0, 130.0]
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_phidl_version"] == PHIDL_VERSION
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.total_area_um2 == 6800.0
    assert assessment.phidl_area_um2 == 6800.0
    assert assessment.phidl_bbox_um == EXPECTED_TOP_BBOX_UM
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    assert assessment.top_bbox_nm == EXPECTED_TOP_BBOX_NM
    # The fake writer emits the retained real GDS bytes verbatim.
    assert (tmp_path / "probe-run" / GDS_FILE).read_bytes() == RETAINED_GDS.read_bytes()


def test_fake_phidl_wrong_area_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(PHIDL_ENV_VAR, raising=False)
    _install_fake_phidl(monkeypatch, tmp_path, area_total=1.0)
    adapter = PhidlAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.readiness_level == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = PhidlAdapter().parse(RETAINED_RUN)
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
    assert assessment.phidl_bbox_um == EXPECTED_TOP_BBOX_UM
    assert assessment.phidl_area_um2 == 6800.0
    assert assessment.phidl_bbox_um == EXPECTED_TOP_BBOX_UM
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_gds_matches_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    library = parse_gds(RETAINED_GDS.read_bytes())
    layers = flatten_cell(library, COMPONENT_NAME)
    assert record["gds_sha256"] == REAL_GDS_SHA256
    assert record["gds_bytes"] == 342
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
    assessment = assess_phidl_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_recorded_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["layers"]["1/0"]["area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_phidl_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_phidl_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["phidl_report"]["area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_phidl_run(record)
    assert assessment.all_gates_pass is False


# --- Live test (real phidl; runs when the pinned package is present) ----


def test_live_phidl_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned phidl 1.7.2.

    phidl is NOT a core dependency (absent from pyproject.toml /
    uv.lock), so this skips in CI (never fails) and runs wherever the
    pinned isolated install is present.
    """

    if not phidl_available():
        pytest.skip("pinned phidl 1.7.2 not importable")
    adapter = PhidlAdapter()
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
