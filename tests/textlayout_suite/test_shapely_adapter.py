"""shapely typed adapter: absent-tool honesty, boolean/buffer execution, reference.

The deterministic tests run without shapely installed: they exercise
the missing-module path, the strict WKT parser on canned strings and
the retained real WKT, the predeclared geometry truth, and the
adapter's run path behind a fake ``shapely`` module whose writer
emits the retained real WKT text. The live test runs the adapter
against the real pinned shapely 2.2.0; it runs whenever the pinned
package is importable and skips (never fails) when it is absent
(shapely is not a core dependency, so CI skips it).
"""

from __future__ import annotations

import hashlib
import importlib.machinery
import json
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
from textlayout.solvers.shapely_adapter import (
    A_MAX_UM,
    A_MIN_UM,
    B_MAX_UM,
    B_MIN_UM,
    BUFFER_DISTANCE_UM,
    C_POINTS_UM,
    COMPONENT_NAME,
    EXPECTED_AREA_BUFFER_UM2,
    EXPECTED_AREA_C_UM2,
    EXPECTED_AREA_DIFFERENCE_UM2,
    EXPECTED_AREA_INTERSECTION_UM2,
    EXPECTED_AREA_SYMDIFF_UM2,
    EXPECTED_AREA_UNION_UM2,
    EXPECTED_BBOX_BUFFER_UM,
    EXPECTED_BBOX_C_UM,
    EXPECTED_BBOX_DIFFERENCE_UM,
    EXPECTED_BBOX_INTERSECTION_UM,
    EXPECTED_BBOX_UNION_UM,
    EXPECTED_BUFFER_VERTICES,
    EXPECTED_C_VERTICES,
    EXPECTED_TOTAL_AREA_UM2,
    EXPECTED_UNION_VERTICES,
    GATE_MAX_REL_AREA_ERROR,
    SHAPELY_ENV_VAR,
    SHAPELY_PIN,
    SHAPELY_SDIST_SHA256,
    SHAPELY_VERSION,
    SHAPELY_WHEEL_SHA256,
    WKT_FILE,
    ShapelyAdapter,
    ShapelyInput,
    assess_shapely_run,
    bbox_um,
    default_input,
    discover_shapely,
    gate_results,
    geometry_sha,
    parse_wkt,
    polygon_area_um2,
    shapely_available,
    shapely_version,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-03-133537"
RETAINED_RUN = EVIDENCE_DIR / "shapely_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "shapely_smoke_input.json"
RETAINED_WKT = EVIDENCE_DIR / "ShapelyProbe.wkt"

REAL_WKT_SHA256 = (
    "cf8a57bd9710dd3e21f539cb2e393009b7a0f9c1fc3ac6e8c88854d3e86d2236"
)
REAL_WKT_TEXT = (
    "UNION: POLYGON ((60 50, 100 50, 100 0, 60 0, 40 0, 0 0, 0 50, 40 50, 60 50))\n"
    "C: POLYGON ((200 100, 260 100, 260 130, 200 130, 200 100))\n"
    "BUFFER: POLYGON ((70 -10, -10 -10, -10 60, 70 60, 70 -10))\n"
)


def _neutralize_shapely_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient shapely discovery surface for hermetic tests.

    shapely is discovered from ``TEXTLAYOUT_SHAPELY`` and from the
    importable ``shapely`` module. Both are neutralized here; the
    hermetic tests below must not depend on a shapely install that
    happens to be installed on the machine running the suite.
    ``sys.modules["shapely"] = None`` makes ``find_spec`` raise
    ``ModuleNotFoundError``, which discovery reports as absent.
    """

    monkeypatch.delenv(SHAPELY_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "shapely", None)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``ShapelyAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="ShapelyProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(value)


# --- Fake shapely module (C4, deterministic, no real shapely) ----------------


def _install_fake_shapely(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, wrong_area: bool = False
) -> types.ModuleType:
    """Install a fake ``shapely`` package with real boolean semantics.

    The fake mirrors the real 2.2.0 semantics the adapter depends
    on: ``shapely.geometry.box`` / ``Polygon`` build polygons whose
    ``area`` is the exact shoelace area (or 1.0 for every polygon
    when ``wrong_area`` is set, so the adapter's gates then fail on
    Shapely's own reported areas); ``union`` / ``intersection`` /
    ``difference`` / ``symmetric_difference`` return the predeclared
    probe results for the A/B rectangles; ``buffer`` with a mitre
    join returns the predeclared 80 x 70 um rectangle;
    ``shapely.ops.unary_union`` unions its inputs; ``to_wkt`` /
    ``from_wkt`` round-trip through WKT text parsed by the adapter's
    own stdlib parser. The fake reports the pinned version and the
    exact areas/bounds of the real run.
    """

    pkg = tmp_path / "fake_shapely_pkg"
    pkg.mkdir()
    init = pkg / "__init__.py"
    init.write_text('__version__ = "2.2.0"\n', encoding="utf-8")

    fake = types.ModuleType("shapely")
    fake.__version__ = "2.2.0"
    fake.__spec__ = importlib.machinery.ModuleSpec(
        "shapely", loader=None, origin=str(init)
    )
    fake.__path__ = [str(pkg)]
    fake.geos_version = (3, 14, 1)
    fake.geos_version_string = "3.14.1"

    def _shoelace(ring: list[tuple[float, float]]) -> float:
        total = Fraction(0)
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
            total += Fraction(x1) * Fraction(y2) - Fraction(x2) * Fraction(y1)
        return float(abs(total) / 2)

    class _FakeLinearRing:
        def __init__(self, points: list[tuple[float, float]]) -> None:
            self._points = list(points)

        @property
        def coords(self) -> list[tuple[float, float]]:
            closed = list(self._points)
            if closed and closed[0] != closed[-1]:
                closed.append(closed[0])
            return closed

    class _FakePolygon:
        """Stand-in for a shapely Polygon (exact shoelace area)."""

        def __init__(self, ring: list[tuple[float, float]]) -> None:
            self._ring = [(float(x), float(y)) for x, y in ring]

        @property
        def area(self) -> float:
            if wrong_area:
                return 1.0
            return _shoelace(self._ring)

        @property
        def bounds(self) -> tuple[float, float, float, float]:
            xs = [x for x, _y in self._ring]
            ys = [y for _x, y in self._ring]
            return (min(xs), min(ys), max(xs), max(ys))

        @property
        def is_valid(self) -> bool:
            return True

        @property
        def geom_type(self) -> str:
            return "Polygon"

        @property
        def exterior(self) -> _FakeLinearRing:
            return _FakeLinearRing(self._ring)

        def _key(self) -> frozenset[tuple[float, float]]:
            return frozenset(self._ring)

        def union(self, other: Any) -> Any:
            if self._key() == _A_SET and other._key() == _B_SET:
                return _FakePolygon(list(_UNION_RING))
            raise ValueError("fake union only supports the A/B probe pair")

        def intersection(self, other: Any) -> Any:
            if self._key() == _A_SET and other._key() == _B_SET:
                return _FakePolygon(list(_INTERSECTION_RING))
            raise ValueError("fake intersection only supports the A/B probe pair")

        def difference(self, other: Any) -> Any:
            if self._key() == _A_SET and other._key() == _B_SET:
                return _FakePolygon(list(_DIFFERENCE_RING))
            raise ValueError("fake difference only supports the A/B probe pair")

        def symmetric_difference(self, other: Any) -> Any:
            if self._key() == _A_SET and other._key() == _B_SET:
                return _FakeMultiPolygon(
                    [
                        _FakePolygon(list(_DIFFERENCE_RING)),
                        _FakePolygon(list(_SYMDIFF_RIGHT_RING)),
                    ]
                )
            raise ValueError("fake symdiff only supports the A/B probe pair")

        def buffer(self, distance: float, **kwargs: Any) -> Any:
            _ = kwargs
            if distance == 10.0 and self._key() == _A_SET:
                return _FakePolygon(list(_BUFFER_RING))
            raise ValueError("fake buffer only supports the A probe rectangle")

    class _FakeMultiPolygon:
        """Stand-in for a shapely MultiPolygon (the symmetric difference)."""

        def __init__(self, polygons: list[_FakePolygon]) -> None:
            self._polygons = list(polygons)

        @property
        def geoms(self) -> list[_FakePolygon]:
            return list(self._polygons)

        @property
        def area(self) -> float:
            if wrong_area:
                return 1.0
            return sum(p.area for p in self._polygons)

        @property
        def bounds(self) -> tuple[float, float, float, float]:
            xs = [x for p in self._polygons for x, _y in p._ring]
            ys = [y for p in self._polygons for _x, y in p._ring]
            return (min(xs), min(ys), max(xs), max(ys))

        @property
        def is_valid(self) -> bool:
            return True

        @property
        def geom_type(self) -> str:
            return "MultiPolygon"

    def _wkt_of(geometry: Any) -> str:
        if isinstance(geometry, _FakeMultiPolygon):
            inner = ", ".join(
                "(" + _ring_wkt(p._ring) + ")" for p in geometry._polygons
            )
            return f"MULTIPOLYGON ({inner})"
        return f"POLYGON ({_ring_wkt(geometry._ring)})"

    def _ring_wkt(ring: list[tuple[float, float]]) -> str:
        closed = list(ring)
        if closed and closed[0] != closed[-1]:
            closed.append(closed[0])
        return "(" + ", ".join(f"{_fmt(x)} {_fmt(y)}" for x, y in closed) + ")"

    def _to_wkt(geometry: Any, **kwargs: Any) -> str:
        _ = kwargs
        return _wkt_of(geometry)

    def _from_wkt(text: str) -> Any:
        rings = parse_wkt(text)
        return _FakePolygon(rings[0])

    geometry_module = types.ModuleType("shapely.geometry")

    def _box(minx: float, miny: float, maxx: float, maxy: float) -> _FakePolygon:
        return _FakePolygon([(minx, miny), (maxx, miny), (maxx, maxy), (minx, maxy)])

    def _polygon(coords: Any) -> _FakePolygon:
        return _FakePolygon([(float(x), float(y)) for x, y in coords])

    geometry_module.box = _box
    geometry_module.Polygon = _polygon
    fake.geometry = geometry_module

    ops_module = types.ModuleType("shapely.ops")

    def _unary_union(geometries: Any) -> Any:
        items = list(geometries)
        result = items[0]
        for other in items[1:]:
            result = result.union(other)
        return result

    ops_module.unary_union = _unary_union
    fake.ops = ops_module
    fake.to_wkt = _to_wkt
    fake.from_wkt = _from_wkt
    monkeypatch.setitem(sys.modules, "shapely", fake)
    monkeypatch.setitem(sys.modules, "shapely.geometry", geometry_module)
    monkeypatch.setitem(sys.modules, "shapely.ops", ops_module)
    return fake


_A_SET = frozenset({(0.0, 0.0), (60.0, 0.0), (60.0, 50.0), (0.0, 50.0)})
_B_SET = frozenset({(40.0, 0.0), (100.0, 0.0), (100.0, 50.0), (40.0, 50.0)})
_UNION_RING = [
    (0.0, 0.0),
    (40.0, 0.0),
    (60.0, 0.0),
    (100.0, 0.0),
    (100.0, 50.0),
    (60.0, 50.0),
    (40.0, 50.0),
    (0.0, 50.0),
]
_INTERSECTION_RING = [(40.0, 0.0), (60.0, 0.0), (60.0, 50.0), (40.0, 50.0)]
_DIFFERENCE_RING = [(0.0, 0.0), (40.0, 0.0), (40.0, 50.0), (0.0, 50.0)]
_SYMDIFF_RIGHT_RING = [(60.0, 0.0), (100.0, 0.0), (100.0, 50.0), (60.0, 50.0)]
_BUFFER_RING = [(-10.0, -10.0), (70.0, -10.0), (70.0, 60.0), (-10.0, 60.0)]


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_shapely_is_a_python_only_probe() -> None:
    spec = load_probe_specs()[36]
    assert spec.modules == ("shapely",)
    assert spec.executables == ()
    assert spec.env_var is None
    assert spec.kind == "python"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 36)
    spec = ToolProbeSpec(target_id=36, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(SHAPELY_ENV_VAR, raising=False)
    _install_fake_shapely(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 36)
    probe = probe_target(target, load_probe_specs()[36], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None and probe.path.endswith("__init__.py")


# --- Adapter shape and absent-module honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = ShapelyAdapter()
    assert adapter.name == "shapely"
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


def test_absent_shapely_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_shapely_discovery(monkeypatch)
    assert discover_shapely() is None
    assert shapely_version() is None
    assert shapely_available() is False
    adapter = ShapelyAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "shapely"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "shapely_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_shapely_version"] == SHAPELY_VERSION
    assert evidence["wheel_sha256"] == SHAPELY_WHEEL_SHA256
    assert evidence["source_pin"] == SHAPELY_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_shapely_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = ShapelyAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_shapely_discovery(monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="shapely", readiness_level=2, reason="no dir"
    )
    result = ShapelyAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact boolean/buffer reference (C5, no shapely needed) ------------------


def test_exact_reference_matches_predeclared_values() -> None:
    assert A_MIN_UM == (0.0, 0.0)
    assert A_MAX_UM == (60.0, 50.0)
    assert B_MIN_UM == (40.0, 0.0)
    assert B_MAX_UM == (100.0, 50.0)
    assert C_POINTS_UM == (
        (200.0, 100.0),
        (260.0, 100.0),
        (260.0, 130.0),
        (200.0, 130.0),
    )
    assert BUFFER_DISTANCE_UM == 10.0
    assert EXPECTED_AREA_UNION_UM2 == 5000.0
    assert EXPECTED_AREA_INTERSECTION_UM2 == 1000.0
    assert EXPECTED_AREA_DIFFERENCE_UM2 == 2000.0
    assert EXPECTED_AREA_SYMDIFF_UM2 == 4000.0
    assert EXPECTED_AREA_C_UM2 == 1800.0
    assert EXPECTED_AREA_BUFFER_UM2 == 5600.0
    assert EXPECTED_TOTAL_AREA_UM2 == 6800.0
    assert EXPECTED_BBOX_UNION_UM == (0.0, 0.0, 100.0, 50.0)
    assert EXPECTED_BBOX_INTERSECTION_UM == (40.0, 0.0, 60.0, 50.0)
    assert EXPECTED_BBOX_DIFFERENCE_UM == (0.0, 0.0, 40.0, 50.0)
    assert EXPECTED_BBOX_C_UM == (200.0, 100.0, 260.0, 130.0)
    assert EXPECTED_BBOX_BUFFER_UM == (-10.0, -10.0, 70.0, 60.0)
    assert EXPECTED_UNION_VERTICES == {
        (0.0, 0.0),
        (0.0, 50.0),
        (40.0, 0.0),
        (40.0, 50.0),
        (60.0, 0.0),
        (60.0, 50.0),
        (100.0, 0.0),
        (100.0, 50.0),
    }
    assert EXPECTED_C_VERTICES == {
        (200.0, 100.0),
        (260.0, 100.0),
        (260.0, 130.0),
        (200.0, 130.0),
    }
    assert EXPECTED_BUFFER_VERTICES == {
        (-10.0, -10.0),
        (70.0, -10.0),
        (70.0, 60.0),
        (-10.0, 60.0),
    }
    # First-principles check: union 100x50, overlap 20x50 counted once.
    assert 60.0 * 50.0 + 60.0 * 50.0 - 20.0 * 50.0 == EXPECTED_AREA_UNION_UM2
    assert 20.0 * 50.0 == EXPECTED_AREA_INTERSECTION_UM2
    assert 40.0 * 50.0 == EXPECTED_AREA_DIFFERENCE_UM2
    assert 2 * 40.0 * 50.0 == EXPECTED_AREA_SYMDIFF_UM2
    assert 60.0 * 30.0 == EXPECTED_AREA_C_UM2
    assert 80.0 * 70.0 == EXPECTED_AREA_BUFFER_UM2
    assert SHAPELY_VERSION == "2.2.0"
    assert SHAPELY_PIN == "229c71f7128713b37201f3c77336d32b52467454"
    assert SHAPELY_WHEEL_SHA256 == (
        "650a5f4d8a8e3c96982079d8c99b6ddbe6602bbd1e34c75c2b95dbc0d28ac997"
    )
    assert SHAPELY_SDIST_SHA256 == (
        "e8865e553d874a1ec4a032057ea81fca9def37b188cd8fb550af3b3480b3f88c"
    )
    assert default_input().shapely_version == SHAPELY_VERSION
    assert default_input().wheel_sha256 == SHAPELY_WHEEL_SHA256
    assert default_input().sdist_sha256 == SHAPELY_SDIST_SHA256
    assert default_input().git_pin == SHAPELY_PIN
    assert default_input().component_name == COMPONENT_NAME
    assert default_input().wkt_file == WKT_FILE
    assert default_input().a_min_um == A_MIN_UM
    assert default_input().b_max_um == B_MAX_UM
    assert default_input().c_points_um == C_POINTS_UM
    assert default_input().buffer_distance_um == BUFFER_DISTANCE_UM


def test_retained_input_parses_as_default_input() -> None:
    parsed = ShapelyInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert parsed == default_input()
    assert RETAINED_INPUT.read_text(encoding="utf-8") == (
        default_input().model_dump_json(indent=2) + "\n"
    )


# --- Strict WKT reader (C4, no shapely needed) -------------------------------


def test_wkt_parser_reads_retained_wkt() -> None:
    text = RETAINED_WKT.read_text(encoding="utf-8")
    assert text == REAL_WKT_TEXT
    assert hashlib.sha256(RETAINED_WKT.read_bytes()).hexdigest() == REAL_WKT_SHA256
    lines = text.strip().splitlines()
    assert len(lines) == 3
    labels = [line.partition(": ")[0] for line in lines]
    assert labels == ["UNION", "C", "BUFFER"]
    union_rings = parse_wkt(lines[0].partition(": ")[2])
    assert len(union_rings) == 1
    assert set(union_rings[0]) == set(EXPECTED_UNION_VERTICES)
    assert polygon_area_um2(union_rings[0]) == EXPECTED_AREA_UNION_UM2
    assert bbox_um(union_rings) == EXPECTED_BBOX_UNION_UM
    c_rings = parse_wkt(lines[1].partition(": ")[2])
    assert len(c_rings) == 1
    assert set(c_rings[0]) == set(EXPECTED_C_VERTICES)
    assert polygon_area_um2(c_rings[0]) == EXPECTED_AREA_C_UM2
    assert bbox_um(c_rings) == EXPECTED_BBOX_C_UM
    buffer_rings = parse_wkt(lines[2].partition(": ")[2])
    assert len(buffer_rings) == 1
    assert set(buffer_rings[0]) == set(EXPECTED_BUFFER_VERTICES)
    assert polygon_area_um2(buffer_rings[0]) == EXPECTED_AREA_BUFFER_UM2
    assert bbox_um(buffer_rings) == EXPECTED_BBOX_BUFFER_UM
    assert geometry_sha(
        {"union": union_rings, "c": c_rings, "buffer": buffer_rings}
    ) == json.loads(RETAINED_RUN.read_text())["geometry_sha256"]


def test_wkt_parser_reads_multipolygon() -> None:
    rings = parse_wkt(
        "MULTIPOLYGON (((0 0, 40 0, 40 50, 0 50, 0 0)), "
        "((60 0, 100 0, 100 50, 60 50, 60 0)))"
    )
    assert len(rings) == 2
    assert polygon_area_um2(rings[0]) == 2000.0
    assert polygon_area_um2(rings[1]) == 2000.0
    assert bbox_um(rings) == (0.0, 0.0, 100.0, 50.0)


def test_wkt_parser_rejects_non_wkt() -> None:
    with pytest.raises(ValueError, match="unsupported WKT"):
        parse_wkt("not a geometry at all")


def test_wkt_parser_rejects_open_ring() -> None:
    with pytest.raises(ValueError, match="does not close"):
        parse_wkt("POLYGON ((0 0, 0 50, 100 50, 100 0))")


def test_wkt_parser_rejects_unbalanced_parens() -> None:
    with pytest.raises(ValueError, match="unbalanced"):
        parse_wkt("MULTIPOLYGON (((0 0, 40 0, 40 50, 0 50, 0 0)), ((60 0, 100 0)")


def test_gate_results_match_real_run() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    geometries = record["geometries"]
    gates = gate_results(
        shapely_version=record["shapely_version"],
        union_geom_type=geometries["union"]["geom_type"],
        union_valid=geometries["union"]["is_valid"],
        union_area_um2=geometries["union"]["shapely_area_um2"],
        union_bounds_um=tuple(geometries["union"]["shapely_bounds_um"]),
        union_vertices=frozenset(
            tuple(p) for p in geometries["union"]["shapely_vertices_um"]
        ),
        independent_union_area_um2=geometries["union"]["area_um2"],
        independent_union_vertices=frozenset(
            tuple(p) for p in geometries["union"]["vertices_um"]
        ),
        intersection_area_um2=geometries["intersection"]["shapely_area_um2"],
        intersection_bounds_um=tuple(
            geometries["intersection"]["shapely_bounds_um"]
        ),
        difference_area_um2=geometries["difference"]["shapely_area_um2"],
        difference_bounds_um=tuple(geometries["difference"]["shapely_bounds_um"]),
        symdiff_area_um2=geometries["symdiff"]["shapely_area_um2"],
        symdiff_geom_type=geometries["symdiff"]["geom_type"],
        c_area_um2=geometries["c"]["shapely_area_um2"],
        c_bounds_um=tuple(geometries["c"]["shapely_bounds_um"]),
        c_vertices=frozenset(tuple(p) for p in geometries["c"]["shapely_vertices_um"]),
        independent_c_area_um2=geometries["c"]["area_um2"],
        independent_c_vertices=frozenset(
            tuple(p) for p in geometries["c"]["vertices_um"]
        ),
        buffer_geom_type=geometries["buffer"]["geom_type"],
        buffer_valid=geometries["buffer"]["is_valid"],
        buffer_area_um2=geometries["buffer"]["shapely_area_um2"],
        buffer_bounds_um=tuple(geometries["buffer"]["shapely_bounds_um"]),
        buffer_vertices=frozenset(
            tuple(p) for p in geometries["buffer"]["shapely_vertices_um"]
        ),
        independent_buffer_area_um2=geometries["buffer"]["area_um2"],
        independent_buffer_vertices=frozenset(
            tuple(p) for p in geometries["buffer"]["vertices_um"]
        ),
        unary_union_area_um2=geometries["unary_union"]["shapely_area_um2"],
        total_area_um2=record["results"]["total_area_um2"],
        wkt_geometry_count=record["wkt_geometry_count"],
        reread_union_area_um2=record["shapely_reread"]["union"]["area_um2"],
        reread_union_bounds_um=tuple(
            record["shapely_reread"]["union"]["bounds_um"]
        ),
        reread_union_vertices=frozenset(
            tuple(p) for p in record["shapely_reread"]["union"]["vertices_um"]
        ),
        reread_c_area_um2=record["shapely_reread"]["c"]["area_um2"],
        reread_buffer_area_um2=record["shapely_reread"]["buffer"]["area_um2"],
        reread_buffer_vertices=frozenset(
            tuple(p) for p in record["shapely_reread"]["buffer"]["vertices_um"]
        ),
    )
    assert len(gates) == 35
    assert all(gates.values())


# --- Fake-module execution path (C4, deterministic, no real shapely) -------


def test_fake_shapely_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(SHAPELY_ENV_VAR, raising=False)
    _install_fake_shapely(monkeypatch, tmp_path)
    assert shapely_available() is True
    assert shapely_version() == SHAPELY_VERSION
    assert discover_shapely() is not None
    adapter = ShapelyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["area_union_um2"] == 5000.0
    assert result.extracted_quantities["area_intersection_um2"] == 1000.0
    assert result.extracted_quantities["area_difference_um2"] == 2000.0
    assert result.extracted_quantities["area_symdiff_um2"] == 4000.0
    assert result.extracted_quantities["area_c_um2"] == 1800.0
    assert result.extracted_quantities["area_buffer_um2"] == 5600.0
    assert result.extracted_quantities["total_area_um2"] == 6800.0
    assert result.extracted_quantities["rel_total_area_error"] == 0.0
    assert result.extracted_quantities["shapely_union_area_um2"] == 5000.0
    assert result.extracted_quantities["shapely_reread_union_area_um2"] == 5000.0
    assert result.extracted_quantities["shapely_reread_buffer_area_um2"] == 5600.0
    assert result.extracted_quantities["union_bounds_um"] == [0.0, 0.0, 100.0, 50.0]
    assert result.extracted_quantities["buffer_bounds_um"] == [-10.0, -10.0, 70.0, 60.0]
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_shapely_version"] == SHAPELY_VERSION
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.area_union_um2 == 5000.0
    assert assessment.area_intersection_um2 == 1000.0
    assert assessment.area_difference_um2 == 2000.0
    assert assessment.area_symdiff_um2 == 4000.0
    assert assessment.area_c_um2 == 1800.0
    assert assessment.area_buffer_um2 == 5600.0
    assert assessment.total_area_um2 == 6800.0
    assert assessment.shapely_union_area_um2 == 5000.0
    assert assessment.shapely_reread_union_area_um2 == 5000.0
    assert assessment.shapely_reread_buffer_area_um2 == 5600.0
    assert assessment.bbox_union_um == EXPECTED_BBOX_UNION_UM
    assert assessment.bbox_buffer_um == EXPECTED_BBOX_BUFFER_UM
    assert assessment.shapely_reread_union_bbox_um == EXPECTED_BBOX_UNION_UM
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    # A second build in the same process works: the fake has no
    # global-state guard, and the adapter builds fresh objects per run.
    prepared2 = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run-2")
    result2 = adapter.execute(prepared2)
    assert result2.status == "executed"
    assert result2.extracted_quantities["all_gates_pass"] is True


def test_fake_shapely_wrong_area_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(SHAPELY_ENV_VAR, raising=False)
    _install_fake_shapely(monkeypatch, tmp_path, wrong_area=True)
    adapter = ShapelyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.readiness_level == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = ShapelyAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.area_union_um2 == 5000.0
    assert assessment.area_intersection_um2 == 1000.0
    assert assessment.area_difference_um2 == 2000.0
    assert assessment.area_symdiff_um2 == 4000.0
    assert assessment.area_c_um2 == 1800.0
    assert assessment.area_buffer_um2 == 5600.0
    assert assessment.total_area_um2 == 6800.0
    assert assessment.expected_total_area_um2 == 6800.0
    assert assessment.rel_total_area_error == 0.0
    assert assessment.rel_area_union_error == 0.0
    assert assessment.rel_area_intersection_error == 0.0
    assert assessment.rel_area_difference_error == 0.0
    assert assessment.rel_area_symdiff_error == 0.0
    assert assessment.rel_area_c_error == 0.0
    assert assessment.rel_area_buffer_error == 0.0
    assert assessment.bbox_union_um == EXPECTED_BBOX_UNION_UM
    assert assessment.bbox_buffer_um == EXPECTED_BBOX_BUFFER_UM
    assert assessment.shapely_union_area_um2 == 5000.0
    assert assessment.shapely_buffer_area_um2 == 5600.0
    assert assessment.shapely_reread_union_area_um2 == 5000.0
    assert assessment.shapely_reread_buffer_area_um2 == 5600.0
    assert assessment.shapely_reread_union_bbox_um == EXPECTED_BBOX_UNION_UM
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_wkt_matches_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert record["wkt_sha256"] == REAL_WKT_SHA256
    assert record["wkt_bytes"] == len(REAL_WKT_TEXT.encode())
    assert record["wkt_geometry_count"] == 3
    assert record["geometries"]["union"]["area_um2"] == EXPECTED_AREA_UNION_UM2
    assert record["geometries"]["c"]["area_um2"] == EXPECTED_AREA_C_UM2
    assert record["geometries"]["buffer"]["area_um2"] == EXPECTED_AREA_BUFFER_UM2
    assert record["geometries"]["union"]["ring_um"] == [
        list(p) for p in parse_wkt(
            RETAINED_WKT.read_text(encoding="utf-8").strip().splitlines()[0]
            .partition(": ")[2]
        )[0]
    ]
    assert record["input_file_hashes"][WKT_FILE] == REAL_WKT_SHA256
    assert record["geos_version"] == [3, 14, 1]


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["geometries"]["union"]["ring_um"][2] = [99999, 50000]
    record["all_gates_pass"] = True
    assessment = assess_shapely_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_recorded_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["geometries"]["union"]["area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_shapely_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_shapely_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["geometries"]["union"]["shapely_area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_shapely_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_shapely_reread_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["shapely_reread"]["union"]["area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_shapely_run(record)
    assert assessment.all_gates_pass is False


# --- Live test (real shapely; runs when the pinned package is present) ----


def test_live_shapely_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned shapely 2.2.0.

    shapely is NOT a core dependency (absent from pyproject.toml /
    uv.lock), so this skips in CI (never fails) and runs wherever the
    pinned isolated install is present.
    """

    if not shapely_available():
        pytest.skip("pinned shapely 2.2.0 not importable")
    adapter = ShapelyAdapter()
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
