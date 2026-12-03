"""clipper2 typed adapter: absent-tool honesty, boolean/offset execution, reference.

The deterministic tests run without pyclipper2 installed: they exercise
the missing-module path, the strict plain-text path parser on canned
strings and the retained real text file, the collinear normalisation,
the predeclared geometry truth, and the adapter's run path behind a
fake ``pyclipper2`` module whose writer emits the retained real text.
The live test runs the adapter against the real pinned pyclipper2
0.0.8 (Clipper2 1.5.4); it runs whenever the pinned package is
importable and skips (never fails) when it is absent (pyclipper2 is
not a core dependency, so CI skips it).
"""

from __future__ import annotations

import enum
import hashlib
import importlib.machinery
import json
import sys
import types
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
from textlayout.solvers.clipper2_adapter import (
    A_MAX_UM,
    A_MIN_UM,
    B_MAX_UM,
    B_MIN_UM,
    BUFFER_DISTANCE_UM,
    CLIPPER2_ENV_VAR,
    CLIPPER2_PIN,
    CLIPPER2_UPSTREAM_PIN,
    CLIPPER2_UPSTREAM_TAG,
    CLIPPER2_VERSION,
    C_POINTS_UM,
    COMPONENT_NAME,
    EXPECTED_AREA_BUFFER_UM2,
    EXPECTED_AREA_C_UM2,
    EXPECTED_AREA_DIFFERENCE_UM2,
    EXPECTED_AREA_INTERSECTION_UM2,
    EXPECTED_AREA_UNION_UM2,
    EXPECTED_AREA_XOR_PIECE_UM2,
    EXPECTED_AREA_XOR_UM2,
    EXPECTED_BBOX_BUFFER_UM,
    EXPECTED_BBOX_C_UM,
    EXPECTED_BBOX_DIFFERENCE_UM,
    EXPECTED_BBOX_INTERSECTION_UM,
    EXPECTED_BBOX_UNION_UM,
    EXPECTED_BUFFER_VERTICES,
    EXPECTED_C_VERTICES,
    EXPECTED_TOTAL_AREA_UM2,
    EXPECTED_UNION_RAW_RING_UM,
    EXPECTED_UNION_VERTICES,
    GATE_MAX_REL_AREA_ERROR,
    PYCLIPPER2_PIN,
    PYCLIPPER2_SDIST_SHA256,
    PYCLIPPER2_VERSION,
    SCALE_UNITS_PER_UM,
    TXT_FILE,
    Clipper2Adapter,
    Clipper2Input,
    assess_clipper2_run,
    bbox_um,
    clipper2_available,
    clipper2_engine_version,
    clipper2_version,
    default_input,
    discover_clipper2,
    gate_results,
    geometry_sha,
    normalize_ring,
    parse_probe_txt,
    polygon_area_um2,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-03-140706"
RETAINED_RUN = EVIDENCE_DIR / "clipper2_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "clipper2_smoke_input.json"
RETAINED_TXT = EVIDENCE_DIR / "Clipper2Probe.txt"

REAL_TXT_SHA256 = (
    "d1291d102a0d128633f6758bf783511d8edb202fd0335c640fabbc4f2b6f4d9c"
)
REAL_TXT_TEXT = (
    "UNION: 60,0 100,0 100,50 40,50 0,50 0,0\n"
    "C: 200,100 260,100 260,130 200,130\n"
    "BUFFER: 70,60 -10,60 -10,-10 70,-10\n"
)


def _neutralize_clipper2_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient pyclipper2 discovery surface for hermetic tests.

    pyclipper2 is discovered from ``TEXTLAYOUT_CLIPPER2`` and from the
    importable ``pyclipper2`` module. Both are neutralized here; the
    hermetic tests below must not depend on a pyclipper2 install that
    happens to be installed on the machine running the suite.
    ``sys.modules["pyclipper2"] = None`` makes ``find_spec`` raise
    ``ModuleNotFoundError``, which discovery reports as absent.
    """

    monkeypatch.delenv(CLIPPER2_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "pyclipper2", None)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``Clipper2Adapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="Clipper2Probe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(value)


# --- Fake pyclipper2 module (C4, deterministic, no real pyclipper2) ---------


def _install_fake_pyclipper2(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, wrong_area: bool = False
) -> types.ModuleType:
    """Install a fake ``pyclipper2`` module with real boolean semantics.

    The fake mirrors the real 0.0.8 semantics the adapter depends on:
    int64 ``Point64`` paths on a 1000 units/um grid; ``union`` /
    ``intersection`` / ``difference`` / ``xor_`` return the predeclared
    probe results for the A/B rectangles (the union ring keeps its
    collinear seam vertices, exactly like the real engine);
    ``inflate_paths`` with a mitre join returns the predeclared
    80 x 70 um rectangle; ``area`` is the exact shoelace area in
    square grid units (or 1 for every path when ``wrong_area`` is set,
    so the adapter's gates then fail on Clipper2's own reported
    areas); ``point_in_polygon`` ray-casts. The fake reports the
    pinned binding version and the exact areas/bounds of the real run.
    """

    so_path = tmp_path / "pyclipper2.cpython-312-x86_64-linux-gnu.so"
    so_path.write_bytes(b"fake pyclipper2 extension module")

    fake = types.ModuleType("pyclipper2")
    fake.__version__ = "0.0.8"
    fake.VERSION = "1.5.4"
    fake.__spec__ = importlib.machinery.ModuleSpec(
        "pyclipper2", loader=None, origin=str(so_path)
    )

    class _Point64:
        def __init__(self, x: int, y: int) -> None:
            self.x = int(x)
            self.y = int(y)

        def __repr__(self) -> str:
            return f"Point64(x={self.x}, y={self.y})"

    fake.Point64 = _Point64

    class _FillRule(enum.Enum):
        NON_ZERO = "NON_ZERO"
        EVEN_ODD = "EVEN_ODD"
        POSITIVE = "POSITIVE"
        NEGATIVE = "NEGATIVE"

    class _JoinType(enum.Enum):
        MITER = "MITER"
        SQUARE = "SQUARE"
        ROUND = "ROUND"
        BEVEL = "BEVEL"

    class _EndType(enum.Enum):
        POLYGON = "POLYGON"
        JOINED = "JOINED"
        BUTT = "BUTT"
        SQUARE = "SQUARE"
        ROUND = "ROUND"

    class _PointInPolygonResult(enum.Enum):
        IS_INSIDE = "IS_INSIDE"
        IS_OUTSIDE = "IS_OUTSIDE"
        IS_ON = "IS_ON"

    fake.FillRule = _FillRule
    fake.JoinType = _JoinType
    fake.EndType = _EndType
    fake.PointInPolygonResult = _PointInPolygonResult

    def _shoelace(path: Any) -> int:
        total = 0
        points = [(p.x, p.y) for p in path]
        for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]):
            total += x1 * y2 - x2 * y1
        return abs(total) // 2

    def _make_path(coords: Any) -> list[_Point64]:
        return [_Point64(int(x), int(y)) for (x, y) in coords]

    fake.make_path = _make_path

    def _area(path: Any) -> int:
        if wrong_area:
            return 1
        return _shoelace(path)

    fake.area = _area

    def _is_positive(path: Any) -> bool:
        points = [(p.x, p.y) for p in path]
        total = 0
        for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]):
            total += x1 * y2 - x2 * y1
        return total > 0

    fake.is_positive = _is_positive

    def _point_in_polygon(point: Any, path: Any) -> _PointInPolygonResult:
        points = [(p.x, p.y) for p in path]
        inside = False
        n = len(points)
        for i in range(n):
            x1, y1 = points[i]
            x2, y2 = points[(i + 1) % n]
            if (y1 > point.y) != (y2 > point.y):
                x_int = x1 + (point.y - y1) * (x2 - x1) / (y2 - y1)
                if point.x < x_int:
                    inside = not inside
        return (
            _PointInPolygonResult.IS_INSIDE
            if inside
            else _PointInPolygonResult.IS_OUTSIDE
        )

    fake.point_in_polygon = _point_in_polygon

    def _path_key(path: Any) -> frozenset[tuple[int, int]]:
        return frozenset((p.x, p.y) for p in path)

    def _union(subjects: Any, fill_rule: Any) -> Any:
        _ = fill_rule
        if len(subjects) == 2 and _path_key(subjects[0]) == _A_SET and _path_key(subjects[1]) == _B_SET:
            return [_make_path(_UNION_RING_INT)]
        raise ValueError("fake union only supports the A/B probe pair")

    def _intersection(subjects: Any, clips: Any, fill_rule: Any) -> Any:
        _ = fill_rule
        if _path_key(subjects[0]) == _A_SET and _path_key(clips[0]) == _B_SET:
            return [_make_path(_INTERSECTION_RING_INT)]
        raise ValueError("fake intersection only supports the A/B probe pair")

    def _difference(subjects: Any, clips: Any, fill_rule: Any) -> Any:
        _ = fill_rule
        if _path_key(subjects[0]) == _A_SET and _path_key(clips[0]) == _B_SET:
            return [_make_path(_DIFFERENCE_RING_INT)]
        raise ValueError("fake difference only supports the A/B probe pair")

    def _xor(subjects: Any, clips: Any, fill_rule: Any) -> Any:
        _ = fill_rule
        if _path_key(subjects[0]) == _A_SET and _path_key(clips[0]) == _B_SET:
            return [
                _make_path(_DIFFERENCE_RING_INT),
                _make_path(_XOR_RIGHT_RING_INT),
            ]
        raise ValueError("fake xor only supports the A/B probe pair")

    def _inflate_paths(
        paths: Any, delta: Any, join_type: Any, end_type: Any, **kwargs: Any
    ) -> Any:
        _ = kwargs
        if (
            len(paths) == 1
            and _path_key(paths[0]) == _A_SET
            and float(delta) == 10.0 * SCALE_UNITS_PER_UM
            and join_type is _JoinType.MITER
            and end_type is _EndType.POLYGON
        ):
            return [_make_path(_BUFFER_RING_INT)]
        raise ValueError("fake inflate_paths only supports the A probe rectangle")

    fake.union = _union
    fake.intersection = _intersection
    fake.difference = _difference
    fake.xor_ = _xor
    fake.inflate_paths = _inflate_paths

    class _ClipperOffset:
        def add_path(self, path: Any, *args: Any, **kwargs: Any) -> None:
            _ = (path, args, kwargs)

        def execute(self, delta: float, out: Any) -> None:
            _ = delta
            out.append(_make_path(_BUFFER_RING_INT))

    fake.ClipperOffset = _ClipperOffset
    monkeypatch.setitem(sys.modules, "pyclipper2", fake)
    return fake


_S = SCALE_UNITS_PER_UM
_A_SET = frozenset(
    {(0, 0), (60 * _S, 0), (60 * _S, 50 * _S), (0, 50 * _S)}
)
_B_SET = frozenset(
    {(40 * _S, 0), (100 * _S, 0), (100 * _S, 50 * _S), (40 * _S, 50 * _S)}
)
_UNION_RING_INT = [
    (60 * _S, 0),
    (100 * _S, 0),
    (100 * _S, 50 * _S),
    (40 * _S, 50 * _S),
    (0, 50 * _S),
    (0, 0),
]
_INTERSECTION_RING_INT = [
    (40 * _S, 0),
    (60 * _S, 0),
    (60 * _S, 50 * _S),
    (40 * _S, 50 * _S),
]
_DIFFERENCE_RING_INT = [
    (0, 0),
    (40 * _S, 0),
    (40 * _S, 50 * _S),
    (0, 50 * _S),
]
_XOR_RIGHT_RING_INT = [
    (60 * _S, 0),
    (100 * _S, 0),
    (100 * _S, 50 * _S),
    (60 * _S, 50 * _S),
]
_BUFFER_RING_INT = [
    (-10 * _S, -10 * _S),
    (70 * _S, -10 * _S),
    (70 * _S, 60 * _S),
    (-10 * _S, 60 * _S),
]


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_clipper2_is_a_python_only_probe() -> None:
    spec = load_probe_specs()[37]
    assert spec.modules == ("pyclipper2",)
    assert spec.executables == ()
    assert spec.env_var is None
    assert spec.kind == "python"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 37)
    spec = ToolProbeSpec(target_id=37, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(CLIPPER2_ENV_VAR, raising=False)
    _install_fake_pyclipper2(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 37)
    probe = probe_target(target, load_probe_specs()[37], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None and probe.path.endswith(".so")


# --- Adapter shape and absent-module honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = Clipper2Adapter()
    assert adapter.name == "clipper2"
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


def test_absent_clipper2_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_clipper2_discovery(monkeypatch)
    assert discover_clipper2() is None
    assert clipper2_version() is None
    assert clipper2_engine_version() is None
    assert clipper2_available() is False
    adapter = Clipper2Adapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "clipper2"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "clipper2_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_pyclipper2_version"] == PYCLIPPER2_VERSION
    assert evidence["required_clipper2_version"] == CLIPPER2_VERSION
    assert evidence["sdist_sha256"] == PYCLIPPER2_SDIST_SHA256
    assert evidence["source_pin"] == PYCLIPPER2_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_clipper2_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = Clipper2Adapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_clipper2_discovery(monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="clipper2", readiness_level=2, reason="no dir"
    )
    result = Clipper2Adapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact boolean/offset reference (C5, no pyclipper2 needed) ---------------


def test_exact_reference_matches_predeclared_values() -> None:
    assert SCALE_UNITS_PER_UM == 1000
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
    assert EXPECTED_AREA_XOR_UM2 == 4000.0
    assert EXPECTED_AREA_XOR_PIECE_UM2 == 2000.0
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
        (100.0, 0.0),
        (100.0, 50.0),
        (0.0, 50.0),
    }
    assert EXPECTED_UNION_RAW_RING_UM == (
        (60.0, 0.0),
        (100.0, 0.0),
        (100.0, 50.0),
        (40.0, 50.0),
        (0.0, 50.0),
        (0.0, 0.0),
    )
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
    assert 2 * 40.0 * 50.0 == EXPECTED_AREA_XOR_UM2
    assert 60.0 * 30.0 == EXPECTED_AREA_C_UM2
    assert 80.0 * 70.0 == EXPECTED_AREA_BUFFER_UM2
    assert PYCLIPPER2_VERSION == "0.0.8"
    assert CLIPPER2_VERSION == "1.5.4"
    assert PYCLIPPER2_PIN == "1bdedbec9051301ec97484d37965946421775530"
    assert CLIPPER2_PIN == "ef88ee97c0e759792e43a2b2d8072def6c9244e8"
    assert CLIPPER2_UPSTREAM_TAG == "Clipper2_2.0.1"
    assert CLIPPER2_UPSTREAM_PIN == "21ebba05db8894f0c7217ad35ea518080f324946"
    assert PYCLIPPER2_SDIST_SHA256 == (
        "bd0100e5179bc3c6d3c538c073d456468f611f75ba5228f3fd8bfb1d0aa98553"
    )
    assert default_input().pyclipper2_version == PYCLIPPER2_VERSION
    assert default_input().clipper2_version == CLIPPER2_VERSION
    assert default_input().sdist_sha256 == PYCLIPPER2_SDIST_SHA256
    assert default_input().git_pin == PYCLIPPER2_PIN
    assert default_input().clipper2_pin == CLIPPER2_PIN
    assert default_input().scale_units_per_um == SCALE_UNITS_PER_UM
    assert default_input().component_name == COMPONENT_NAME
    assert default_input().txt_file == TXT_FILE
    assert default_input().a_min_um == A_MIN_UM
    assert default_input().b_max_um == B_MAX_UM
    assert default_input().c_points_um == C_POINTS_UM
    assert default_input().buffer_distance_um == BUFFER_DISTANCE_UM


def test_retained_input_parses_as_default_input() -> None:
    parsed = Clipper2Input.model_validate_json(RETAINED_INPUT.read_bytes())
    assert parsed == default_input()
    assert RETAINED_INPUT.read_text(encoding="utf-8") == (
        default_input().model_dump_json(indent=2) + "\n"
    )


# --- Strict plain-text path reader (C4, no pyclipper2 needed) ----------------


def test_txt_parser_reads_retained_txt() -> None:
    text = RETAINED_TXT.read_text(encoding="utf-8")
    assert text == REAL_TXT_TEXT
    assert hashlib.sha256(RETAINED_TXT.read_bytes()).hexdigest() == REAL_TXT_SHA256
    parsed = parse_probe_txt(text)
    assert sorted(parsed) == ["BUFFER", "C", "UNION"]
    union_ring = parsed["UNION"]
    assert len(union_ring) == 6
    assert frozenset(normalize_ring(union_ring)) == EXPECTED_UNION_VERTICES
    assert polygon_area_um2(union_ring) == EXPECTED_AREA_UNION_UM2
    assert bbox_um([union_ring]) == EXPECTED_BBOX_UNION_UM
    c_ring = parsed["C"]
    assert frozenset(normalize_ring(c_ring)) == EXPECTED_C_VERTICES
    assert polygon_area_um2(c_ring) == EXPECTED_AREA_C_UM2
    assert bbox_um([c_ring]) == EXPECTED_BBOX_C_UM
    buffer_ring = parsed["BUFFER"]
    assert frozenset(normalize_ring(buffer_ring)) == EXPECTED_BUFFER_VERTICES
    assert polygon_area_um2(buffer_ring) == EXPECTED_AREA_BUFFER_UM2
    assert bbox_um([buffer_ring]) == EXPECTED_BBOX_BUFFER_UM
    assert geometry_sha(
        {"union": [union_ring], "c": [c_ring], "buffer": [buffer_ring]}
    ) == json.loads(RETAINED_RUN.read_text())["geometry_sha256"]


def test_txt_parser_rejects_unknown_label() -> None:
    with pytest.raises(ValueError, match="unexpected probe line"):
        parse_probe_txt("FOO: 0,0 10,0 10,10")


def test_txt_parser_rejects_too_few_points() -> None:
    with pytest.raises(ValueError, match="too few points"):
        parse_probe_txt("UNION: 0,0 10,0\nC: 0,0 10,0 10,10\nBUFFER: 0,0 10,0 10,10")


def test_txt_parser_rejects_duplicate_label() -> None:
    with pytest.raises(ValueError, match="duplicate probe line"):
        parse_probe_txt(
            "UNION: 0,0 10,0 10,10\nUNION: 0,0 10,0 10,10\n"
            "C: 0,0 10,0 10,10\nBUFFER: 0,0 10,0 10,10"
        )


def test_normalize_ring_drops_collinear_points() -> None:
    ring = [(60.0, 0.0), (100.0, 0.0), (100.0, 50.0), (40.0, 50.0), (0.0, 50.0), (0.0, 0.0)]
    # Both seam vertices are collinear middle points -- (60, 0) on the
    # bottom edge and (40, 50) on the top edge -- so both are dropped
    # and only the four corners remain.
    assert normalize_ring(ring) == [
        (100.0, 0.0),
        (100.0, 50.0),
        (0.0, 50.0),
        (0.0, 0.0),
    ]
    # A ring with no collinear points is unchanged.
    assert normalize_ring([(0.0, 0.0), (100.0, 0.0), (100.0, 50.0), (0.0, 50.0)]) == [
        (0.0, 0.0),
        (100.0, 0.0),
        (100.0, 50.0),
        (0.0, 50.0),
    ]


def test_gate_results_match_real_run() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    geometries = record["geometries"]
    gates = gate_results(
        pyclipper2_version=record["pyclipper2_version"],
        clipper2_version=record["clipper2_version"],
        union_area_um2=geometries["union"]["clipper2_area_um2"],
        union_bounds_um=tuple(geometries["union"]["clipper2_bounds_um"]),
        union_vertices=frozenset(
            tuple(p) for p in geometries["union"]["clipper2_vertices_um"]
        ),
        independent_union_area_um2=geometries["union"]["area_um2"],
        independent_union_vertices=frozenset(
            tuple(p) for p in geometries["union"]["vertices_um"]
        ),
        intersection_area_um2=geometries["intersection"]["clipper2_area_um2"],
        intersection_bounds_um=tuple(
            geometries["intersection"]["clipper2_bounds_um"]
        ),
        difference_area_um2=geometries["difference"]["clipper2_area_um2"],
        difference_bounds_um=tuple(
            geometries["difference"]["clipper2_bounds_um"]
        ),
        xor_area_um2=geometries["xor"]["clipper2_area_um2"],
        xor_path_count=geometries["xor"]["path_count"],
        xor_piece_areas_um2=list(geometries["xor"]["piece_areas_um2"]),
        c_area_um2=geometries["c"]["clipper2_area_um2"],
        c_bounds_um=tuple(geometries["c"]["clipper2_bounds_um"]),
        c_vertices=frozenset(tuple(p) for p in geometries["c"]["clipper2_vertices_um"]),
        independent_c_area_um2=geometries["c"]["area_um2"],
        independent_c_vertices=frozenset(
            tuple(p) for p in geometries["c"]["vertices_um"]
        ),
        buffer_area_um2=geometries["buffer"]["clipper2_area_um2"],
        buffer_bounds_um=tuple(geometries["buffer"]["clipper2_bounds_um"]),
        buffer_vertices=frozenset(
            tuple(p) for p in geometries["buffer"]["clipper2_vertices_um"]
        ),
        independent_buffer_area_um2=geometries["buffer"]["area_um2"],
        independent_buffer_vertices=frozenset(
            tuple(p) for p in geometries["buffer"]["vertices_um"]
        ),
        pip_inside=record["results"]["point_in_polygon_inside"],
        pip_outside=record["results"]["point_in_polygon_outside"],
        total_area_um2=record["results"]["total_area_um2"],
        txt_geometry_count=record["txt_geometry_count"],
        reread_union_area_um2=record["clipper2_reread"]["union"]["area_um2"],
        reread_union_bounds_um=tuple(
            record["clipper2_reread"]["union"]["bounds_um"]
        ),
        reread_union_vertices=frozenset(
            tuple(p) for p in record["clipper2_reread"]["union"]["vertices_um"]
        ),
        reread_c_area_um2=record["clipper2_reread"]["c"]["area_um2"],
        reread_buffer_area_um2=record["clipper2_reread"]["buffer"]["area_um2"],
        reread_buffer_vertices=frozenset(
            tuple(p) for p in record["clipper2_reread"]["buffer"]["vertices_um"]
        ),
    )
    assert len(gates) == 34
    assert all(gates.values())


# --- Fake-module execution path (C4, deterministic, no real pyclipper2) ------


def test_fake_clipper2_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(CLIPPER2_ENV_VAR, raising=False)
    _install_fake_pyclipper2(monkeypatch, tmp_path)
    assert clipper2_available() is True
    assert clipper2_version() == PYCLIPPER2_VERSION
    assert clipper2_engine_version() == CLIPPER2_VERSION
    assert discover_clipper2() is not None
    adapter = Clipper2Adapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["area_union_um2"] == 5000.0
    assert result.extracted_quantities["area_intersection_um2"] == 1000.0
    assert result.extracted_quantities["area_difference_um2"] == 2000.0
    assert result.extracted_quantities["area_xor_um2"] == 4000.0
    assert result.extracted_quantities["xor_path_count"] == 2
    assert result.extracted_quantities["area_c_um2"] == 1800.0
    assert result.extracted_quantities["area_buffer_um2"] == 5600.0
    assert result.extracted_quantities["total_area_um2"] == 6800.0
    assert result.extracted_quantities["rel_total_area_error"] == 0.0
    assert result.extracted_quantities["clipper2_union_area_um2"] == 5000.0
    assert result.extracted_quantities["clipper2_reread_union_area_um2"] == 5000.0
    assert result.extracted_quantities["clipper2_reread_buffer_area_um2"] == 5600.0
    assert result.extracted_quantities["union_bounds_um"] == [0.0, 0.0, 100.0, 50.0]
    assert result.extracted_quantities["buffer_bounds_um"] == [-10.0, -10.0, 70.0, 60.0]
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_pyclipper2_version"] == PYCLIPPER2_VERSION
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.area_union_um2 == 5000.0
    assert assessment.area_intersection_um2 == 1000.0
    assert assessment.area_difference_um2 == 2000.0
    assert assessment.area_xor_um2 == 4000.0
    assert assessment.xor_path_count == 2
    assert assessment.area_c_um2 == 1800.0
    assert assessment.area_buffer_um2 == 5600.0
    assert assessment.total_area_um2 == 6800.0
    assert assessment.clipper2_union_area_um2 == 5000.0
    assert assessment.clipper2_reread_union_area_um2 == 5000.0
    assert assessment.clipper2_reread_buffer_area_um2 == 5600.0
    assert assessment.bbox_union_um == EXPECTED_BBOX_UNION_UM
    assert assessment.bbox_buffer_um == EXPECTED_BBOX_BUFFER_UM
    assert assessment.clipper2_reread_union_bbox_um == EXPECTED_BBOX_UNION_UM
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    # A second build in the same process works: the fake has no
    # global-state guard, and the adapter builds fresh objects per run.
    prepared2 = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run-2")
    result2 = adapter.execute(prepared2)
    assert result2.status == "executed"
    assert result2.extracted_quantities["all_gates_pass"] is True


def test_fake_clipper2_wrong_area_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(CLIPPER2_ENV_VAR, raising=False)
    _install_fake_pyclipper2(monkeypatch, tmp_path, wrong_area=True)
    adapter = Clipper2Adapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.readiness_level == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = Clipper2Adapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.area_union_um2 == 5000.0
    assert assessment.area_intersection_um2 == 1000.0
    assert assessment.area_difference_um2 == 2000.0
    assert assessment.area_xor_um2 == 4000.0
    assert assessment.xor_path_count == 2
    assert assessment.area_c_um2 == 1800.0
    assert assessment.area_buffer_um2 == 5600.0
    assert assessment.total_area_um2 == 6800.0
    assert assessment.expected_total_area_um2 == 6800.0
    assert assessment.rel_total_area_error == 0.0
    assert assessment.rel_area_union_error == 0.0
    assert assessment.rel_area_intersection_error == 0.0
    assert assessment.rel_area_difference_error == 0.0
    assert assessment.rel_area_xor_error == 0.0
    assert assessment.rel_area_c_error == 0.0
    assert assessment.rel_area_buffer_error == 0.0
    assert assessment.bbox_union_um == EXPECTED_BBOX_UNION_UM
    assert assessment.bbox_buffer_um == EXPECTED_BBOX_BUFFER_UM
    assert assessment.clipper2_union_area_um2 == 5000.0
    assert assessment.clipper2_buffer_area_um2 == 5600.0
    assert assessment.clipper2_reread_union_area_um2 == 5000.0
    assert assessment.clipper2_reread_buffer_area_um2 == 5600.0
    assert assessment.clipper2_reread_union_bbox_um == EXPECTED_BBOX_UNION_UM
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_txt_matches_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert record["txt_sha256"] == REAL_TXT_SHA256
    assert record["txt_bytes"] == len(REAL_TXT_TEXT.encode())
    assert record["txt_geometry_count"] == 3
    assert record["geometries"]["union"]["area_um2"] == EXPECTED_AREA_UNION_UM2
    assert record["geometries"]["c"]["area_um2"] == EXPECTED_AREA_C_UM2
    assert record["geometries"]["buffer"]["area_um2"] == EXPECTED_AREA_BUFFER_UM2
    assert record["geometries"]["union"]["ring_um"] == [
        list(p)
        for p in parse_probe_txt(
            RETAINED_TXT.read_text(encoding="utf-8")
        )["UNION"]
    ]
    assert record["input_file_hashes"][TXT_FILE] == REAL_TXT_SHA256
    assert record["pyclipper2_version"] == "0.0.8"
    assert record["clipper2_version"] == "1.5.4"


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["geometries"]["union"]["ring_um"][2] = [99999, 50000]
    record["all_gates_pass"] = True
    assessment = assess_clipper2_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_recorded_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["geometries"]["union"]["area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_clipper2_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_clipper2_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["geometries"]["union"]["clipper2_area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_clipper2_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_clipper2_reread_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["clipper2_reread"]["union"]["area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_clipper2_run(record)
    assert assessment.all_gates_pass is False


# --- Live test (real pyclipper2; runs when the pinned package is present) ---


def test_live_clipper2_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned pyclipper2 0.0.8.

    pyclipper2 is NOT a core dependency (absent from pyproject.toml /
    uv.lock), so this skips in CI (never fails) and runs wherever the
    pinned isolated install is present.
    """

    if not clipper2_available():
        pytest.skip("pinned pyclipper2 0.0.8 (Clipper2 1.5.4) not importable")
    adapter = Clipper2Adapter()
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
