"""ezdxf typed adapter: absent-tool honesty, DXF round-trip, reference.

The deterministic tests run without ezdxf installed: they exercise
the missing-module path, the predeclared geometry and shoelace
areas, the strict run-record assessment on canned and tampered
records, and the adapter's run path behind a fake ``ezdxf`` module
whose ``new``/``readfile`` are backed by minimal real DXF text on
disk (so the hand-rolled stdlib parser cross-check runs too) and
whose package directory is real on disk under ``tmp_path`` (a
placeholder path does not survive Windows path normalisation).
The live test runs the adapter against the real pinned ezdxf
1.4.5; it runs whenever the pinned package is importable and
skips (never fails) when it is absent -- ezdxf is an optional
on-demand install (see ``docs/integrations/plugins/086-ezdxf.json``),
and the CI test job installs no optional extras, so the live
test skips in CI and runs locally where the pinned package is
installed.
"""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
import sys
import types
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from textlayout.integrations import load_targets
from textlayout.integrations.inventory import (
    FOUND,
    MISSING,
    load_probe_specs,
    probe_target,
)
from textlayout.interchange.dxf import parse_dxf
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult
from textlayout.solvers.ezdxf_adapter import (
    DXF_VERSION,
    EZDXF_PIN,
    EZDXF_VERSION,
    EZDXF_WHEEL_SHA256,
    GAP_AREA_UM2,
    GAP_POLYGON,
    GATE_MAX_ABS_AREA_ERROR_UM2,
    GATE_MAX_ABS_MM_CONVERSION_ERROR_UM,
    METAL_AREA_UM2,
    METAL_POLYGON,
    POLYGONS_UM,
    TOTAL_AREA_UM2,
    EzdxfAdapter,
    EzdxfInput,
    analytic_areas,
    assess_ezdxf_run,
    default_input,
    discover_ezdxf,
    ezdxf_available,
    ezdxf_version,
    gate_results,
    shoelace_area,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-07-214508"
RETAINED_RUN = EVIDENCE_DIR / "ezdxf_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "ezdxf_smoke_input.json"
RETAINED_PROBE = EVIDENCE_DIR / "ezdxf_probe.dxf"
RETAINED_PROBE_MM = EVIDENCE_DIR / "ezdxf_probe_mm.dxf"
RETAINED_REPEAT_RUN = EVIDENCE_DIR / "repeat-ezdxf_run.json"

REAL_FILE_SHA256 = "c3802fd4ddd0282c9894838f1ab877026a7fb423a8b96e625035525b91444d6b"
REAL_FILE_BYTES = 36106
REAL_MM_SHA256 = "f433cdf1eaa449b5d3b42414516b7ae93bf76a3ca942d18f08a4c6df0c65f4e0"
REAL_MM_BYTES = 36097
REAL_MAX_MM_ERROR = 0.0
REAL_MAX_AREA_ERROR = 0.0


def _spec_kwargs() -> dict[str, Any]:
    return {
        "spec": LayoutSpec(component="EzdxfProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _canned_run_record() -> dict[str, Any]:
    """A well-formed run record carrying the predeclared truth."""

    return {
        "schema": "textlayout.ezdxf-run.v1",
        "ezdxf_version": EZDXF_VERSION,
        "dxf_version": DXF_VERSION,
        "polygons_um": {
            "metal": [list(p) for p in METAL_POLYGON],
            "gap": [list(p) for p in GAP_POLYGON],
        },
        "polygons_mm_raw": {
            "metal": [[x * 0.001, y * 0.001] for x, y in METAL_POLYGON],
            "gap": [[x * 0.001, y * 0.001] for x, y in GAP_POLYGON],
        },
        "polygons_mm_um": {
            "metal": [list(p) for p in METAL_POLYGON],
            "gap": [list(p) for p in GAP_POLYGON],
        },
        "areas_um2": {"metal": METAL_AREA_UM2, "gap": GAP_AREA_UM2},
        "total_area_um2": TOTAL_AREA_UM2,
        "vertices_exact_um": True,
        "parser_agrees": True,
        "file_bytes": 36107,
        "file_sha256": "a" * 64,
        "probe_mm_bytes": 36098,
        "probe_mm_sha256": "b" * 64,
        "results": {"solver_success": True, "return_code": 0},
    }


# --- Predeclared geometry (deterministic, no ezdxf) --------------------------


def test_shoelace_areas_are_predeclared() -> None:
    assert shoelace_area(METAL_POLYGON) == METAL_AREA_UM2 == 3000.0
    assert shoelace_area(GAP_POLYGON) == GAP_AREA_UM2 == 1200.0
    assert analytic_areas() == {"metal": 3000.0, "gap": 1200.0}
    assert METAL_AREA_UM2 + GAP_AREA_UM2 == TOTAL_AREA_UM2 == 4200.0


def test_polygons_are_closed_simple() -> None:
    for points in POLYGONS_UM.values():
        assert len(points) >= 3
        assert points[0] != points[-1]  # closure is the flag, not a repeated vertex
        assert len(set(points)) == len(points)


def test_default_input_validates() -> None:
    inputs = default_input()
    assert inputs.ezdxf_version == EZDXF_VERSION
    assert inputs.wheel_sha256 == EZDXF_WHEEL_SHA256
    assert inputs.git_pin == EZDXF_PIN
    assert inputs.total_area_um2 == TOTAL_AREA_UM2


def test_input_rejects_wrong_version() -> None:
    with pytest.raises(ValidationError):
        EzdxfInput(ezdxf_version="1.4.4")


def test_input_rejects_wrong_pin() -> None:
    with pytest.raises(ValidationError):
        EzdxfInput(git_pin="g" * 40)


def test_input_rejects_escaping_probe_file() -> None:
    # Same class as the Codex P2 on the Zarr adapter (PR #138):
    # the writer saves over the destination, so each probe file
    # must be one relative component under the prepared output
    # directory.
    for bad in ("/tmp/escape.dxf", "../escape.dxf", "sub/dir.dxf", "..", ""):
        with pytest.raises(ValidationError):
            EzdxfInput(probe_file=bad)
        with pytest.raises(ValidationError):
            EzdxfInput(probe_mm_file=bad)
    assert EzdxfInput(probe_file="ezdxf_probe.dxf").probe_file == "ezdxf_probe.dxf"


# --- Run-record assessment (deterministic, no ezdxf) --------------------------


def test_assess_canned_run_passes() -> None:
    assessment = assess_ezdxf_run(_canned_run_record())
    assert assessment.all_gates_pass is True
    assert assessment.total_area_um2 == TOTAL_AREA_UM2
    assert assessment.max_abs_mm_conversion_error_um == 0.0
    assert assessment.max_abs_area_error_um2 == 0.0
    assert assessment.vertices_exact_um is True
    assert assessment.parser_agrees is True


def test_assess_rejects_wrong_schema() -> None:
    record = _canned_run_record()
    record["schema"] = "textlayout.ezdxf-run.v2"
    with pytest.raises(ValueError):
        assess_ezdxf_run(record)


def test_assess_rejects_wrong_area() -> None:
    record = _canned_run_record()
    record["areas_um2"] = {"metal": 3001.0, "gap": GAP_AREA_UM2}
    with pytest.raises(ValueError):
        assess_ezdxf_run(record)


def test_assess_rejects_wrong_vertices() -> None:
    record = _canned_run_record()
    record["polygons_um"]["metal"][1][0] = 61.0
    with pytest.raises(ValueError):
        assess_ezdxf_run(record)


def test_assess_rejects_wrong_mm_conversion() -> None:
    record = _canned_run_record()
    record["polygons_mm_um"]["gap"][0][0] = 101.0
    with pytest.raises(ValueError):
        assess_ezdxf_run(record)


def test_assess_rejects_truncated_raw_mm_vertices() -> None:
    # Codex P2 (PR #137): zip used to silently drop the unmatched
    # converted vertices when the raw millimetre list was short.
    record = _canned_run_record()
    record["polygons_mm_raw"]["metal"] = record["polygons_mm_raw"]["metal"][:1]
    with pytest.raises(ValueError):
        assess_ezdxf_run(record)


def test_assess_rejects_truncated_converted_mm_vertices() -> None:
    record = _canned_run_record()
    record["polygons_mm_um"]["gap"] = record["polygons_mm_um"]["gap"][:2]
    with pytest.raises(ValueError):
        assess_ezdxf_run(record)


def test_assess_rejects_extra_raw_mm_vertices() -> None:
    record = _canned_run_record()
    record["polygons_mm_raw"]["metal"] = record["polygons_mm_raw"]["metal"] + [[0.0, 0.0]]
    with pytest.raises(ValueError):
        assess_ezdxf_run(record)


def test_assess_rejects_bad_mm_hash() -> None:
    record = _canned_run_record()
    record["probe_mm_sha256"] = "abcd"
    with pytest.raises(ValueError):
        assess_ezdxf_run(record)


def test_assess_rejects_non_positive_mm_bytes() -> None:
    record = _canned_run_record()
    record["probe_mm_bytes"] = 0
    with pytest.raises(ValueError):
        assess_ezdxf_run(record)


def test_assess_rejects_short_file_sha() -> None:
    record = _canned_run_record()
    record["file_sha256"] = "abcd"
    with pytest.raises(ValueError):
        assess_ezdxf_run(record)


def test_assess_rejects_missing_field() -> None:
    record = _canned_run_record()
    del record["file_sha256"]
    with pytest.raises(ValueError):
        assess_ezdxf_run(record)


def test_gate_results_cover_all_seven_gates() -> None:
    gates = gate_results(
        ezdxf_version=EZDXF_VERSION,
        vertices_exact_um=True,
        max_abs_mm_conversion_error_um=REAL_MAX_MM_ERROR,
        parser_agrees=True,
        max_abs_area_error_um2=REAL_MAX_AREA_ERROR,
        dxf_version_ok=True,
        file_bytes=REAL_FILE_BYTES,
    )
    assert len(gates) == 7
    assert all(gates.values())


def test_gate_results_fail_on_wrong_version() -> None:
    gates = gate_results(
        ezdxf_version="1.4.4",
        vertices_exact_um=True,
        max_abs_mm_conversion_error_um=0.0,
        parser_agrees=True,
        max_abs_area_error_um2=0.0,
        dxf_version_ok=True,
        file_bytes=36107,
    )
    assert gates["ezdxf_version_is_1.4.5"] is False


# --- Retained evidence files (deterministic; DXF re-read is stdlib-only) -----


def test_retained_input_validates() -> None:
    inputs = EzdxfInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert inputs == default_input()


def test_retained_run_record_assesses_clean() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    assessment = assess_ezdxf_run(record)
    assert assessment.all_gates_pass is True
    assert assessment.total_area_um2 == TOTAL_AREA_UM2
    assert assessment.max_abs_mm_conversion_error_um == REAL_MAX_MM_ERROR
    assert assessment.max_abs_area_error_um2 == REAL_MAX_AREA_ERROR
    assert assessment.file_sha256 == REAL_FILE_SHA256
    assert assessment.file_bytes == REAL_FILE_BYTES


def test_retained_repeat_run_matches_canonical_numbers() -> None:
    canonical = json.loads(RETAINED_RUN.read_bytes())
    repeat = json.loads(RETAINED_REPEAT_RUN.read_bytes())
    # ezdxf writes non-deterministic header content (GUIDs and
    # version timestamps), so the repeat file sha256 differs;
    # every number must still reproduce exactly.
    assert repeat["file_sha256"] != canonical["file_sha256"]
    assert repeat["polygons_um"] == canonical["polygons_um"]
    assert repeat["polygons_mm_um"] == canonical["polygons_mm_um"]
    assert repeat["total_area_um2"] == canonical["total_area_um2"]
    assert repeat["max_abs_mm_conversion_error_um"] == canonical["max_abs_mm_conversion_error_um"]
    assert repeat["max_abs_area_error_um2"] == canonical["max_abs_area_error_um2"]


def test_retained_probe_file_hash_and_size() -> None:
    data = RETAINED_PROBE.read_bytes()
    assert len(data) == REAL_FILE_BYTES
    assert hashlib.sha256(data).hexdigest() == REAL_FILE_SHA256
    mm_data = RETAINED_PROBE_MM.read_bytes()
    assert len(mm_data) == REAL_MM_BYTES
    assert hashlib.sha256(mm_data).hexdigest() == REAL_MM_SHA256


def test_retained_probe_reread_by_stdlib_parser() -> None:
    """The retained ezdxf-written files parse with the hand-rolled parser.

    No ezdxf needed: this is the independent re-read, and it runs
    in CI.
    """

    geometry = parse_dxf(RETAINED_PROBE.read_text(encoding="utf-8"))
    assert geometry.metadata["source_units"] == "um"
    by_layer = {p.layer: p.points for p in geometry.polygons}
    assert by_layer["metal"] == METAL_POLYGON
    assert by_layer["gap"] == GAP_POLYGON
    assert shoelace_area(by_layer["metal"]) == METAL_AREA_UM2
    assert shoelace_area(by_layer["gap"]) == GAP_AREA_UM2
    geometry_mm = parse_dxf(RETAINED_PROBE_MM.read_text(encoding="utf-8"))
    assert geometry_mm.metadata["source_units"] == "mm"
    by_layer_mm = {p.layer: p.points for p in geometry_mm.polygons}
    for layer, expected in POLYGONS_UM.items():
        assert len(by_layer_mm[layer]) == len(expected)
        for (ax, ay), (ex, ey) in zip(by_layer_mm[layer], expected):
            assert abs(ax - ex) <= GATE_MAX_ABS_MM_CONVERSION_ERROR_UM
            assert abs(ay - ey) <= GATE_MAX_ABS_MM_CONVERSION_ERROR_UM


def test_retained_reference_comparison() -> None:
    comparison = json.loads((EVIDENCE_DIR / "ezdxf-reference-comparison.json").read_bytes())
    assert comparison["reread_vertices_exact_um"] is True
    assert comparison["reread_mm_conversion_max_abs_error_um"] == REAL_MAX_MM_ERROR
    assert comparison["reread_total_area_um2"] == TOTAL_AREA_UM2
    assert comparison["parser_agrees"] is True
    assert comparison["run_record_assessment_all_gates_pass"] is True
    assert comparison["file_sha256_matches_run_record"] is True
    assert comparison["repeat_diff_only_guids_and_timestamps"] is True


def test_retained_negative_controls_all_rejected() -> None:
    controls = json.loads((EVIDENCE_DIR / "ezdxf-negative-controls.json").read_bytes())["controls"]
    assert set(controls) == {
        "wrong_schema",
        "wrong_area",
        "wrong_vertices",
        "wrong_mm_conversion",
        "short_file_sha",
        "missing_field",
        "truncated_json",
    }
    assert all(entry["rejected"] is True for entry in controls.values())


# --- Probe registration ------------------------------------------------------


def test_probe_spec_registered_for_86() -> None:
    spec = load_probe_specs()[86]
    assert spec.modules == ("ezdxf",)
    assert spec.executables == ()
    assert spec.env_var is None


def test_probe_target_missing_when_ezdxf_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "ezdxf":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "ezdxf", None)
    target = next(t for t in load_targets() if t.id == 86)
    probe = probe_target(target, load_probe_specs()[86])
    assert probe.status == MISSING


# --- Absent-tool path (deterministic, no ezdxf) -------------------------------


def test_adapter_skips_when_ezdxf_absent(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "ezdxf":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "ezdxf", None)
    monkeypatch.delenv("TEXTLAYOUT_EZDXF", raising=False)
    assert discover_ezdxf() is None
    assert ezdxf_available() is False
    adapter = EzdxfAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "absent")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    assert adapter.to_evidence(result)["status"].name == "SKIPPED_SOLVER_ABSENT"


# --- Fake-ezdxf execute path (deterministic, no real ezdxf) -------------------


class _FakeDxf:
    """Minimal ezdxf entity dxf-namespace stand-in."""

    def __init__(self, layer: str) -> None:
        self.layer = layer


class _FakeLWPolyline:
    """Minimal ezdxf LWPOLYLINE stand-in."""

    def __init__(self, points: list[tuple[float, float]], layer: str) -> None:
        self._points = [(float(x), float(y)) for x, y in points]
        self.dxf = _FakeDxf(layer)
        self.is_closed = True

    def dxftype(self) -> str:
        return "LWPOLYLINE"

    def get_points(self, fmt: str) -> list[tuple[float, float]]:
        assert fmt == "xy"
        return list(self._points)


class _FakeModelspace:
    """Minimal ezdxf modelspace stand-in."""

    def __init__(self) -> None:
        self._entities: list[_FakeLWPolyline] = []

    def add_lwpolyline(
        self,
        points: list[tuple[float, float]],
        close: bool = True,
        dxfattribs: dict[str, Any] | None = None,
    ) -> _FakeLWPolyline:
        del close
        layer = (dxfattribs or {}).get("layer", "0")
        entity = _FakeLWPolyline(points, layer)
        self._entities.append(entity)
        return entity

    def query(self, pattern: str) -> list[_FakeLWPolyline]:
        return [e for e in self._entities if e.dxftype() == pattern]

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(self._entities)

    def __len__(self) -> int:
        return len(self._entities)


class _FakeLayers:
    """Minimal ezdxf layers-table stand-in."""

    def __init__(self) -> None:
        self._names: set[str] = set()

    def add(self, name: str) -> None:
        self._names.add(name)


def _render_minimal_dxf(dxf_version: str, units: int, entities: list[_FakeLWPolyline]) -> str:
    """Minimal ASCII DXF text the hand-rolled parser accepts."""

    lines: list[str] = []

    def pair(code: int, value: object) -> None:
        lines.append(str(code))
        lines.append(str(value))

    pair(0, "SECTION")
    pair(2, "HEADER")
    pair(9, "$ACADVER")
    pair(1, dxf_version)
    pair(9, "$INSUNITS")
    pair(70, units)
    pair(0, "ENDSEC")
    pair(0, "SECTION")
    pair(2, "ENTITIES")
    for entity in entities:
        points = entity._points
        pair(0, "LWPOLYLINE")
        pair(100, "AcDbEntity")
        pair(8, entity.dxf.layer)
        pair(100, "AcDbPolyline")
        pair(90, len(points))
        pair(70, 1)
        for x, y in points:
            pair(10, repr(float(x)))
            pair(20, repr(float(y)))
    pair(0, "ENDSEC")
    pair(0, "EOF")
    return "\n".join(lines) + "\n"


def _parse_minimal_dxf(text: str) -> tuple[str, int, list[_FakeLWPolyline]]:
    """Read back the minimal DXF text written by the fake."""

    raw = [line.strip() for line in text.splitlines()]
    pairs = [(int(raw[i]), raw[i + 1]) for i in range(0, len(raw) - 1, 2)]
    dxf_version = "AC1024"
    units = 13
    entities: list[_FakeLWPolyline] = []
    index = 0
    while index < len(pairs):
        code, value = pairs[index]
        if code == 9 and value == "$ACADVER":
            dxf_version = pairs[index + 1][1]
        if code == 9 and value == "$INSUNITS":
            units = int(float(pairs[index + 1][1]))
        if code == 0 and value == "LWPOLYLINE":
            layer = "0"
            points: list[tuple[float, float]] = []
            pending_x: float | None = None
            index += 1
            while index < len(pairs) and pairs[index][0] != 0:
                entity_code, entity_value = pairs[index]
                if entity_code == 8:
                    layer = entity_value
                elif entity_code == 10:
                    pending_x = float(entity_value)
                elif entity_code == 20 and pending_x is not None:
                    points.append((pending_x, float(entity_value)))
                    pending_x = None
                index += 1
            entities.append(_FakeLWPolyline(points, layer))
            continue
        index += 1
    return dxf_version, units, entities


class _FakeDoc:
    """Minimal ezdxf document stand-in persisted as DXF text on disk."""

    def __init__(self, dxf_version: str = "AC1024") -> None:
        self.dxfversion = dxf_version
        self._units = 13
        self._msp = _FakeModelspace()
        self.layers = _FakeLayers()

    @property
    def units(self) -> int:
        return self._units

    @units.setter
    def units(self, value: Any) -> None:
        self._units = int(value)

    def modelspace(self) -> _FakeModelspace:
        return self._msp

    def saveas(self, path: str) -> None:
        Path(path).write_text(
            _render_minimal_dxf(self.dxfversion, self._units, list(self._msp)),
            encoding="utf-8",
        )


class _FakeInsertUnits:
    Millimeters = 4
    Microns = 13


def _install_fake_ezdxf(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Install a fake ``ezdxf`` backed by a real on-disk package directory.

    The fake package directory is written under ``tmp_path`` so the
    module origin is a real, platform-native path. The adapter's
    discovery/import path compares a module origin against the
    discovered parent with ``os.sep``; a placeholder POSIX path
    such as ``"/fake/ezdxf/__init__.py"`` does not survive Windows
    path normalisation. The ``sys.path`` snapshot keeps the
    adapter's path mutation test-local, as in the h5py fake.
    """

    pkg_dir = tmp_path / "fake-ezdxf" / "ezdxf"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    init_file = pkg_dir / "__init__.py"
    init_file.write_text(
        f'"""Fake ezdxf package (test-only)."""\n\n__version__ = "{EZDXF_VERSION}"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "path", list(sys.path))
    fake = types.ModuleType("ezdxf")
    fake.__file__ = str(init_file)
    fake.__spec__ = importlib.machinery.ModuleSpec("ezdxf", loader=None, origin=str(init_file))
    fake.__path__ = [str(pkg_dir)]
    fake.__version__ = EZDXF_VERSION
    fake.units = types.SimpleNamespace(InsertUnits=_FakeInsertUnits)
    fake.new = lambda version, setup=True: _FakeDoc(  # type: ignore[attr-defined]
        "AC1024" if version == "R2010" else version
    )
    fake.readfile = lambda path: _read_fake_doc(path)  # type: ignore[attr-defined]
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "ezdxf":
            return importlib.machinery.ModuleSpec("ezdxf", loader=None, origin=str(init_file))
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "ezdxf", fake)
    monkeypatch.delenv("TEXTLAYOUT_EZDXF", raising=False)


def _read_fake_doc(path: str) -> _FakeDoc:
    dxf_version, units, entities = _parse_minimal_dxf(Path(path).read_text(encoding="utf-8"))
    doc = _FakeDoc(dxf_version)
    doc._units = units
    for entity in entities:
        doc._msp.add_lwpolyline(list(entity._points), dxfattribs={"layer": entity.dxf.layer})
    return doc


def test_fake_ezdxf_execute_passes_gates(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _install_fake_ezdxf(monkeypatch, tmp_path)
    assert ezdxf_available() is True
    assert ezdxf_version() == EZDXF_VERSION
    adapter = EzdxfAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["total_area_um2"] == TOTAL_AREA_UM2
    assert result.extracted_quantities["vertices_exact_um"] is True
    assert result.extracted_quantities["parser_agrees"] is True
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
    assessment = adapter.parse(result.artifacts["run"])
    assert assessment.all_gates_pass is True


def test_fake_ezdxf_parse_rejects_tampered_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_fake_ezdxf(monkeypatch, tmp_path)
    adapter = EzdxfAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake2")
    result = adapter.execute(prepared)
    record = json.loads(Path(result.artifacts["run"]).read_bytes())
    record["areas_um2"] = {"metal": 3001.0, "gap": GAP_AREA_UM2}
    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError):
        adapter.parse(tampered)


def test_fake_execute_rejects_absolute_probe_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Same class as the Codex P2 on the Zarr adapter (PR #138): a
    # tampered input JSON pointing probe_file outside the prepared
    # output directory must fail before the writer runs, and must
    # not overwrite the destination.
    _install_fake_ezdxf(monkeypatch, tmp_path)
    sentinel = tmp_path / "outside.dxf"
    sentinel.write_text("do not overwrite", encoding="utf-8")
    adapter = EzdxfAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake3")
    input_path = Path(prepared.artifacts["input"])
    payload = json.loads(input_path.read_bytes())
    payload["probe_file"] = str(sentinel)
    input_path.write_bytes((json.dumps(payload, indent=2) + "\n").encode("utf-8"))
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert sentinel.read_text(encoding="utf-8") == "do not overwrite"


def test_fake_execute_rejects_existing_probe_destination(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Same class as the Codex P2 on the Zarr adapter (PR #138):
    # saveas must never overwrite an existing destination, even
    # inside the output directory.
    _install_fake_ezdxf(monkeypatch, tmp_path)
    out = tmp_path / "fake4"
    adapter = EzdxfAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=out)
    existing = out / "ezdxf_probe.dxf"
    existing.write_text("do not overwrite", encoding="utf-8")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert existing.read_text(encoding="utf-8") == "do not overwrite"


# --- Live tests (real pinned ezdxf 1.4.5; skip when absent) -------------------


@pytest.mark.skipif(not ezdxf_available(), reason="pinned ezdxf 1.4.5 not installed")
def test_live_execute_passes_gates(tmp_path: Path) -> None:
    assert ezdxf_version() == EZDXF_VERSION
    adapter = EzdxfAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 4
    quantities = result.extracted_quantities
    assert quantities["all_gates_pass"] is True
    assert quantities["total_area_um2"] == TOTAL_AREA_UM2
    assert quantities["max_abs_mm_conversion_error_um"] <= GATE_MAX_ABS_MM_CONVERSION_ERROR_UM
    assert quantities["max_abs_area_error_um2"] <= GATE_MAX_ABS_AREA_ERROR_UM2
    assert quantities["vertices_exact_um"] is True
    assert quantities["parser_agrees"] is True
    # ezdxf writes non-deterministic header content, so the live
    # file hash is not the retained hash and the live file size is
    # not the retained size either (the version-timestamp header
    # lines vary in length); the numbers must match.
    assert quantities["file_bytes"] > 0
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
    assert adapter.parse(result.artifacts["run"]).all_gates_pass is True
    assert adapter.parse(Path(result.artifacts["run"])).total_area_um2 == TOTAL_AREA_UM2


@pytest.mark.skipif(not ezdxf_available(), reason="pinned ezdxf 1.4.5 not installed")
def test_live_probe_target_found_with_version() -> None:
    target = next(t for t in load_targets() if t.id == 86)
    probe = probe_target(target, load_probe_specs()[86], import_modules=True)
    assert probe.status == FOUND
    assert probe.version == EZDXF_VERSION


@pytest.mark.skipif(not ezdxf_available(), reason="pinned ezdxf 1.4.5 not installed")
def test_live_verify_retained_result() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    result = SimulationResult(
        status="executed",
        solver="ezdxf",
        readiness_level=4,
        reason="retained #086 run",
        artifacts={
            "run": str(RETAINED_RUN),
            "probe": str(RETAINED_PROBE),
            "probe_mm": str(RETAINED_PROBE_MM),
        },
        extracted_quantities={
            "total_area_um2": record["total_area_um2"],
            "max_abs_mm_conversion_error_um": record["max_abs_mm_conversion_error_um"],
            "max_abs_area_error_um2": record["max_abs_area_error_um2"],
            "all_gates_pass": True,
            "file_sha256": record["file_sha256"],
            "file_bytes": record["file_bytes"],
        },
    )
    adapter = EzdxfAdapter()
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"


def _tampered_mm_result(tmp_path: Path, *, tamper) -> SimulationResult:
    """Copy the retained artifacts and tamper only the mm file.

    The copied run record's millimetre hash/bytes are updated to
    the tampered file, so only the tampered property itself can
    reject the result -- a stale hash would mask the real gate.
    """

    run_path = tmp_path / "ezdxf_run.json"
    probe_path = tmp_path / "ezdxf_probe.dxf"
    probe_mm_path = tmp_path / "ezdxf_probe_mm.dxf"
    record = json.loads(RETAINED_RUN.read_bytes())
    probe_path.write_bytes(RETAINED_PROBE.read_bytes())
    probe_mm_path.write_bytes(RETAINED_PROBE_MM.read_bytes())
    tamper(probe_mm_path)
    mm_data = probe_mm_path.read_bytes()
    record["probe_mm_bytes"] = len(mm_data)
    record["probe_mm_sha256"] = hashlib.sha256(mm_data).hexdigest()
    run_path.write_text(json.dumps(record))
    return SimulationResult(
        status="executed",
        solver="ezdxf",
        readiness_level=4,
        reason="tampered mm file",
        artifacts={
            "run": str(run_path),
            "probe": str(probe_path),
            "probe_mm": str(probe_mm_path),
        },
        extracted_quantities={
            "total_area_um2": record["total_area_um2"],
            "max_abs_mm_conversion_error_um": record["max_abs_mm_conversion_error_um"],
            "max_abs_area_error_um2": record["max_abs_area_error_um2"],
            "all_gates_pass": True,
            "file_sha256": record["file_sha256"],
            "file_bytes": record["file_bytes"],
        },
    )


@pytest.mark.skipif(not ezdxf_available(), reason="pinned ezdxf 1.4.5 not installed")
def test_live_verify_rejects_mm_file_with_wrong_dxf_version(tmp_path: Path) -> None:
    # Codex P2 (PR #137): verification used to check only the
    # millimetre file's units and converted coordinates, so a
    # version change from AC1024 to AC1015 still verified.
    def _downgrade(path: Path) -> None:
        text = path.read_text(encoding="utf-8")
        assert "AC1024" in text
        path.write_text(text.replace("AC1024", "AC1015", 1), encoding="utf-8")

    result = _tampered_mm_result(tmp_path, tamper=_downgrade)
    adapter = EzdxfAdapter()
    assert adapter.verify(result) is False


def _tampered_um_result(tmp_path: Path, *, tamper) -> SimulationResult:
    """Copy the retained artifacts and tamper only the um file.

    The copied run record's hash/bytes and the result quantities
    are updated to the tampered file, so only the tampered
    property itself can reject the result -- a stale hash would
    mask the real gate.
    """

    run_path = tmp_path / "ezdxf_run.json"
    probe_path = tmp_path / "ezdxf_probe.dxf"
    probe_mm_path = tmp_path / "ezdxf_probe_mm.dxf"
    record = json.loads(RETAINED_RUN.read_bytes())
    probe_path.write_bytes(RETAINED_PROBE.read_bytes())
    probe_mm_path.write_bytes(RETAINED_PROBE_MM.read_bytes())
    tamper(probe_path)
    um_data = probe_path.read_bytes()
    record["file_bytes"] = len(um_data)
    record["file_sha256"] = hashlib.sha256(um_data).hexdigest()
    run_path.write_text(json.dumps(record))
    return SimulationResult(
        status="executed",
        solver="ezdxf",
        readiness_level=4,
        reason="tampered um file",
        artifacts={
            "run": str(run_path),
            "probe": str(probe_path),
            "probe_mm": str(probe_mm_path),
        },
        extracted_quantities={
            "total_area_um2": record["total_area_um2"],
            "max_abs_mm_conversion_error_um": record["max_abs_mm_conversion_error_um"],
            "max_abs_area_error_um2": record["max_abs_area_error_um2"],
            "all_gates_pass": True,
            "file_sha256": record["file_sha256"],
            "file_bytes": record["file_bytes"],
        },
    )


@pytest.mark.skipif(not ezdxf_available(), reason="pinned ezdxf 1.4.5 not installed")
def test_live_verify_rejects_um_file_with_wrong_dxf_version(tmp_path: Path) -> None:
    # Codex P2 (PR #137, re-review): the micrometre re-read used
    # to check only structure and coordinates, so a downgrade to
    # AC1015 still verified.
    def _downgrade(path: Path) -> None:
        text = path.read_text(encoding="utf-8")
        assert "AC1024" in text
        path.write_text(text.replace("AC1024", "AC1015", 1), encoding="utf-8")

    result = _tampered_um_result(tmp_path, tamper=_downgrade)
    adapter = EzdxfAdapter()
    assert adapter.verify(result) is False


@pytest.mark.skipif(not ezdxf_available(), reason="pinned ezdxf 1.4.5 not installed")
def test_live_verify_rejects_um_file_with_wrong_units(tmp_path: Path) -> None:
    # Codex P2 (PR #137, re-review): changing $INSUNITS from 13
    # to 0 used to pass verification, because the independent
    # parser treats unitless files as micrometres by default.
    import ezdxf

    def _zero_units(path: Path) -> None:
        doc = ezdxf.readfile(str(path))
        doc.header["$INSUNITS"] = 0
        doc.saveas(str(path))

    result = _tampered_um_result(tmp_path, tamper=_zero_units)
    adapter = EzdxfAdapter()
    assert adapter.verify(result) is False


@pytest.mark.skipif(not ezdxf_available(), reason="pinned ezdxf 1.4.5 not installed")
def test_live_verify_rejects_mm_file_with_extra_entity(tmp_path: Path) -> None:
    # Codex P2 (PR #137): an unrelated extra entity in the
    # millimetre file used to pass verification.
    import ezdxf

    def _add_entity(path: Path) -> None:
        doc = ezdxf.readfile(str(path))
        doc.modelspace().add_circle((0, 0), radius=1, dxfattribs={"layer": "metal"})
        doc.saveas(str(path))

    result = _tampered_mm_result(tmp_path, tamper=_add_entity)
    adapter = EzdxfAdapter()
    assert adapter.verify(result) is False


@pytest.mark.skipif(not ezdxf_available(), reason="pinned ezdxf 1.4.5 not installed")
def test_live_verify_rejects_mm_file_with_stale_hash(tmp_path: Path) -> None:
    # The millimetre file's bytes/hash must match the run record.
    run_path = tmp_path / "ezdxf_run.json"
    probe_path = tmp_path / "ezdxf_probe.dxf"
    probe_mm_path = tmp_path / "ezdxf_probe_mm.dxf"
    record = json.loads(RETAINED_RUN.read_bytes())
    probe_path.write_bytes(RETAINED_PROBE.read_bytes())
    probe_mm_path.write_bytes(RETAINED_PROBE_MM.read_bytes())
    text = probe_mm_path.read_text(encoding="utf-8")
    probe_mm_path.write_text(text.replace("0.06", "0.061", 1), encoding="utf-8")
    run_path.write_text(json.dumps(record))
    result = SimulationResult(
        status="executed",
        solver="ezdxf",
        readiness_level=4,
        reason="mm file edited without updating the record",
        artifacts={
            "run": str(run_path),
            "probe": str(probe_path),
            "probe_mm": str(probe_mm_path),
        },
        extracted_quantities={
            "total_area_um2": record["total_area_um2"],
            "max_abs_mm_conversion_error_um": record["max_abs_mm_conversion_error_um"],
            "max_abs_area_error_um2": record["max_abs_area_error_um2"],
            "all_gates_pass": True,
            "file_sha256": record["file_sha256"],
            "file_bytes": record["file_bytes"],
        },
    )
    adapter = EzdxfAdapter()
    assert adapter.verify(result) is False
