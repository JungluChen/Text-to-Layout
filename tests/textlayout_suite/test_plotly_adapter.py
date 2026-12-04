"""Plotly typed adapter: absent-tool honesty, visualization execution, reference.

The deterministic tests run without Plotly installed: they exercise
the missing-module path, the strict Plotly figure-JSON and HTML
figure-data parsers on canned strings and the retained real files,
the divergence-theorem volume and triangle-area recomputation, the
predeclared geometry truth, and the adapter's run path behind fake
``plotly`` / ``plotly.graph_objects`` modules whose figure writers
emit the retained real JSON and HTML bytes. The live test runs the
adapter against the real pinned Plotly 7.2.0; it runs whenever the
pinned package is importable (the pinned isolated install) and
skips (never fails) when it is absent -- Plotly is not an optional
extra in ``pyproject.toml`` and is not locked in ``uv.lock``, so CI
does not install it.
"""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
import sys
import types
from dataclasses import replace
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
from textlayout.solvers.plotly_adapter import (
    BOX_AREA_UM2,
    BOX_BOUNDS_UM,
    BOX_BOUNDS_XYZ_UM,
    BOX_N_CELLS,
    BOX_N_POINTS,
    BOX_POINTS,
    BOX_TRIANGLES,
    BOX_VOLUME_UM3,
    COMPONENT_NAME,
    GATE_MAX_REL_BOX_ERROR,
    GATE_MAX_REL_REREAD_ERROR,
    HTML_DIV_ID,
    HTML_FILE,
    JSON_FILE,
    NARWHALS_VERSION,
    PACKAGING_VERSION,
    PLOTLY_ENV_VAR,
    PLOTLY_PIN,
    PLOTLY_SDIST_SHA256,
    PLOTLY_TARBALL_SHA256,
    PLOTLY_VERSION,
    PLOTLY_WHEEL_SHA256,
    PlotlyAdapter,
    assess_plotly_run,
    default_input,
    discover_plotly,
    extract_plotly_html_figure_data,
    gate_results,
    mesh_area_um2,
    mesh_bounds_um,
    mesh_sha,
    mesh_volume_um3,
    parse_plotly_figure_json,
    parse_plotly_html_figure,
    plotly_available,
    plotly_version,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-05-050837"
RETAINED_RUN = EVIDENCE_DIR / "plotly_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "plotly_smoke_input.json"
RETAINED_JSON = EVIDENCE_DIR / "PlotlyProbe.json"
RETAINED_HTML = EVIDENCE_DIR / "PlotlyProbe.html"

REAL_JSON_SHA256 = "5ad83e66247dcc3320ef13ef09dbe1a15c517873c4f1b15acb90a0ab0a72cdb1"
REAL_HTML_SHA256 = "0fd382c122666aa916b260ff82159ee94de7e36aeedefe364ea201f6080a87f3"
REAL_MESH_SHA256 = "d1ac795830612e3ef1ad8967bc0e2cbeca3a7cab12ef4ad88261241f068d26d4"

#: The retained mesh's points and triangles, in file order.
EXPECTED_POINTS = list(BOX_POINTS)
EXPECTED_TRIANGLES = list(BOX_TRIANGLES)

#: Minimal figure JSON with a mesh3d tetrahedron: (0,0,0), (60,0,0),
#: (0,50,0), (0,0,10). Volume |det|/6 = 5000.0 um^3; faces
#: 1500 + 300 + 250 + 1550 = 3600.0 um^2.
TETRA_FIGURE_JSON = (
    '{"data": [{"type": "mesh3d", "x": [0, 60, 0, 0], '
    '"y": [0, 0, 50, 0], "z": [0, 0, 0, 10], '
    '"i": [0, 0, 0, 1], "j": [2, 1, 3, 2], "k": [1, 3, 2, 3]}], '
    '"layout": {}}'
)

#: Minimal HTML carrying a mesh3d tetrahedron figure in a
#: Plotly.newPlot( call (same tetrahedron as TETRA_FIGURE_JSON).
_TETRA_HTML = (
    "<html><head><title>probe</title></head><body>"
    '<div id="PlotlyProbe"></div><script>'
    'Plotly.newPlot("PlotlyProbe", '
    '[{"type": "mesh3d", "x": [0, 60, 0, 0], "y": [0, 0, 50, 0], '
    '"z": [0, 0, 0, 10], "i": [0, 0, 0, 1], "j": [2, 1, 3, 2], '
    '"k": [1, 3, 2, 3]}], {}, {"responsive": true})'
    "</script></body></html>"
)


def _neutralize_plotly_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient Plotly discovery surface for hermetic tests.

    Plotly is discovered from ``TEXTLAYOUT_PLOTLY`` and from the
    importable ``plotly`` module. Both are neutralized here; the
    hermetic tests below must not depend on a Plotly install that
    happens to be installed on the machine running the suite.
    ``sys.modules["plotly"] = None`` makes ``find_spec`` raise
    ``ModuleNotFoundError``, which discovery reports as absent.
    """

    monkeypatch.delenv(PLOTLY_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "plotly", None)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``PlotlyAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="PlotlyProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _retained_run_record() -> dict[str, Any]:
    """The retained ``plotly_run.json`` record, freshly parsed."""

    return json.loads(RETAINED_RUN.read_text(encoding="utf-8"))


def _gate_kwargs(**overrides: Any) -> dict[str, Any]:
    """Keyword arguments for :func:`gate_results` on the real run."""

    kwargs: dict[str, Any] = {
        "plotly_version": "7.2.0",
        "plotly_volume_um3": BOX_VOLUME_UM3,
        "plotly_area_um2": BOX_AREA_UM2,
        "plotly_bounds_um": BOX_BOUNDS_XYZ_UM,
        "plotly_n_points": BOX_N_POINTS,
        "plotly_n_cells": BOX_N_CELLS,
        "reread_json_volume_um3": BOX_VOLUME_UM3,
        "reread_json_area_um2": BOX_AREA_UM2,
        "reread_json_bounds_um": BOX_BOUNDS_XYZ_UM,
        "reread_json_n_points": BOX_N_POINTS,
        "reread_json_n_cells": BOX_N_CELLS,
        "reread_html_volume_um3": BOX_VOLUME_UM3,
        "reread_html_area_um2": BOX_AREA_UM2,
        "reread_html_bounds_um": BOX_BOUNDS_XYZ_UM,
        "reread_html_n_points": BOX_N_POINTS,
        "reread_html_n_cells": BOX_N_CELLS,
        "json_mesh_sha": REAL_MESH_SHA256,
        "html_mesh_sha": REAL_MESH_SHA256,
        "json_bytes": 6839,
        "html_bytes": 7506,
    }
    kwargs.update(overrides)
    return kwargs


# --- Fake Plotly stack (C4, deterministic, no real Plotly) -------------------


class _FakeMesh3d:
    """A ``plotly.graph_objects.Mesh3d`` holding the probe box arrays."""

    def __init__(
        self,
        x: Any = None,
        y: Any = None,
        z: Any = None,
        i: Any = None,
        j: Any = None,
        k: Any = None,
        color: Any = None,
        opacity: Any = None,
        *,
        wrong: bool = False,
    ) -> None:
        _ = (color, opacity)
        xs = [float(v) for v in x] if x is not None else []
        if wrong:
            # Halve the box in x: volume 15000.0 um^3, not 30000.0.
            xs = [v * 0.5 if v else v for v in xs]
        self.x = xs
        self.y = [float(v) for v in y] if y is not None else []
        self.z = [float(v) for v in z] if z is not None else []
        self.i = [int(v) for v in i] if i is not None else []
        self.j = [int(v) for v in j] if j is not None else []
        self.k = [int(v) for v in k] if k is not None else []
        self.type = "mesh3d"


class _FakeFigure:
    """A ``plotly.graph_objects.Figure`` writing the retained real files."""

    def __init__(self, data: Any = None) -> None:
        self.data = list(data) if data is not None else []
        self._title: str | None = None

    def update_layout(self, title: Any = None, **kwargs: Any) -> None:
        _ = kwargs
        self._title = title

    def write_json(self, path: Any, **kwargs: Any) -> None:
        _ = kwargs
        Path(path).write_bytes(RETAINED_JSON.read_bytes())

    def write_html(self, path: Any, **kwargs: Any) -> None:
        _ = kwargs
        Path(path).write_bytes(RETAINED_HTML.read_bytes())


def _install_fake_plotly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, wrong: bool = False
) -> dict[str, types.ModuleType]:
    """Install fake ``plotly`` / ``plotly.graph_objects`` modules.

    The fakes mirror the real 7.2.0 semantics the adapter depends
    on: ``go.Mesh3d`` holds the probe box arrays (or the halved box
    when ``wrong``); ``go.Figure`` holds the traces and its
    ``write_json`` / ``write_html`` emit the retained real JSON and
    HTML bytes. The fake reports the pinned Plotly 7.2.0 version.
    """

    pkg_dir = tmp_path / "plotly"
    pkg_dir.mkdir(exist_ok=True)
    pkg_init = pkg_dir / "__init__.py"
    pkg_init.write_text('"""Fake plotly package."""\n', encoding="utf-8")
    # The adapter inserts the discovered location on sys.path; keep
    # that mutation test-local by snapshotting the list for
    # monkeypatch to restore. Without this, the on-disk stub package
    # (docstring only) would shadow the real Plotly in later tests --
    # including the live test, which must run the real 7.2.0.
    monkeypatch.setattr(sys, "path", list(sys.path))

    fake = types.ModuleType("plotly")
    fake.__version__ = "7.2.0"
    fake.__spec__ = importlib.machinery.ModuleSpec("plotly", loader=None, origin=str(pkg_init))
    fake.__path__ = [str(pkg_dir)]

    fake_go = types.ModuleType("plotly.graph_objects")

    def _mesh3d(*args: Any, **kwargs: Any) -> _FakeMesh3d:
        _ = args
        return _FakeMesh3d(*args, **kwargs, wrong=wrong)

    fake_go.Mesh3d = _mesh3d
    fake_go.Figure = _FakeFigure

    monkeypatch.setitem(sys.modules, "plotly", fake)
    monkeypatch.setitem(sys.modules, "plotly.graph_objects", fake_go)
    return {"plotly": fake, "plotly.graph_objects": fake_go}


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_plotly_is_a_python_only_probe() -> None:
    spec = load_probe_specs()[95]
    assert spec.modules == ("plotly",)
    assert spec.executables == ()
    assert spec.env_var is None
    assert spec.kind == "python"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 95)
    spec = ToolProbeSpec(target_id=95, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(PLOTLY_ENV_VAR, raising=False)
    _install_fake_plotly(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 95)
    probe = probe_target(target, load_probe_specs()[95], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None and probe.path.endswith("__init__.py")


# --- Adapter shape and absent-module honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = PlotlyAdapter()
    assert adapter.name == "plotly"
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


def test_absent_plotly_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_plotly_discovery(monkeypatch)
    assert discover_plotly() is None
    assert plotly_version() is None
    assert plotly_available() is False
    adapter = PlotlyAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "plotly"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "plotly_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_plotly_version"] == PLOTLY_VERSION
    assert evidence["wheel_sha256"] == PLOTLY_WHEEL_SHA256
    assert evidence["source_pin"] == PLOTLY_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_plotly_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = PlotlyAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_plotly_discovery(monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="plotly", readiness_level=2, reason="no dir"
    )
    result = PlotlyAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


def test_execute_with_failing_writer_is_failed_not_a_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A figure writer that raises must fail gracefully, not crash."""

    monkeypatch.delenv(PLOTLY_ENV_VAR, raising=False)
    fakes = _install_fake_plotly(monkeypatch, tmp_path)
    figure_cls = fakes["plotly.graph_objects"].Figure

    def _write_json_raises(self: Any, *args: Any, **kwargs: Any) -> None:
        _ = (args, kwargs)
        raise RuntimeError("fake writer exploded")

    monkeypatch.setattr(figure_cls, "write_json", _write_json_raises)
    adapter = PlotlyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "plotly visualization probe failed" in result.reason
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


# --- Exact reference (source-backed geometric comparison) --------------------


def test_exact_reference_matches_predeclared_values() -> None:
    assert BOX_N_POINTS == 8
    assert BOX_N_CELLS == 12
    assert BOX_VOLUME_UM3 == pytest.approx(30000.0)
    assert BOX_AREA_UM2 == pytest.approx(8200.0)
    assert BOX_BOUNDS_UM == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
    assert BOX_BOUNDS_XYZ_UM == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
    assert COMPONENT_NAME == "PlotlyProbe"
    assert PLOTLY_VERSION == "7.2.0"
    assert PLOTLY_PIN == "38ff53b046da39a623f49b943c0f9d5de6f78cf1"
    assert PLOTLY_WHEEL_SHA256 == (
        "51ed86a5e71b0abfe4df9679a1da0564f9e7e93d5dc7cb35d433256b2cfce854"
    )
    assert PLOTLY_SDIST_SHA256 == (
        "0c8299da0556ba9bf18d157f23982d189b627492a6c3cafba9d010b1b6ccb746"
    )
    assert PLOTLY_TARBALL_SHA256 == (
        "fef9c2b7b64d6f53344553a22433ca2e277d9e4e9311770aaaaba8fac45efc58"
    )
    assert NARWHALS_VERSION == "2.30.0"
    assert PACKAGING_VERSION == "26.4"
    assert JSON_FILE == "PlotlyProbe.json"
    assert HTML_FILE == "PlotlyProbe.html"
    assert HTML_DIV_ID == "PlotlyProbe"
    assert GATE_MAX_REL_BOX_ERROR == 1e-9
    assert GATE_MAX_REL_REREAD_ERROR == 1e-9
    assert mesh_volume_um3(list(BOX_POINTS), list(BOX_TRIANGLES)) == pytest.approx(30000.0)
    assert mesh_area_um2(list(BOX_POINTS), list(BOX_TRIANGLES)) == pytest.approx(8200.0)
    assert mesh_bounds_um(list(BOX_POINTS)) == BOX_BOUNDS_XYZ_UM
    assert mesh_sha(list(BOX_POINTS), list(BOX_TRIANGLES)) == REAL_MESH_SHA256


def test_retained_input_parses_as_default_input() -> None:
    data = json.loads(RETAINED_INPUT.read_text(encoding="utf-8"))
    assert data == default_input().model_dump(mode="json")


def test_json_parser_reads_retained_json() -> None:
    parsed = parse_plotly_figure_json(RETAINED_JSON.read_text(encoding="utf-8"))
    points = parsed["points"]
    triangles = parsed["triangles"]
    assert len(points) == BOX_N_POINTS
    assert len(triangles) == BOX_N_CELLS
    assert points == EXPECTED_POINTS
    assert triangles == EXPECTED_TRIANGLES
    assert mesh_volume_um3(points, triangles) == pytest.approx(BOX_VOLUME_UM3)
    assert mesh_area_um2(points, triangles) == pytest.approx(BOX_AREA_UM2)
    assert mesh_sha(points, triangles) == REAL_MESH_SHA256


def test_json_parser_reads_tetrahedron_figure() -> None:
    parsed = parse_plotly_figure_json(TETRA_FIGURE_JSON)
    points = parsed["points"]
    triangles = parsed["triangles"]
    assert len(points) == 4
    assert len(triangles) == 4
    assert mesh_volume_um3(points, triangles) == pytest.approx(5000.0)
    assert mesh_area_um2(points, triangles) == pytest.approx(3600.0)


def test_json_parser_rejects_garbage() -> None:
    with pytest.raises(ValueError, match="Expecting value"):
        parse_plotly_figure_json("hello")


def test_json_parser_rejects_truncated() -> None:
    with pytest.raises(ValueError):
        parse_plotly_figure_json(TETRA_FIGURE_JSON[:60])


def test_json_parser_rejects_no_mesh3d() -> None:
    with pytest.raises(ValueError, match="no mesh3d trace"):
        parse_plotly_figure_json('{"data": [{"type": "scatter3d"}]}')


def test_json_parser_rejects_out_of_range_index() -> None:
    broken = TETRA_FIGURE_JSON.replace('"i": [0, 0, 0, 1]', '"i": [0, 0, 0, 9]')
    with pytest.raises(ValueError, match="out of range"):
        parse_plotly_figure_json(broken)


def test_json_parser_rejects_inconsistent_lengths() -> None:
    broken = TETRA_FIGURE_JSON.replace('"j": [2, 1, 3, 2]', '"j": [2, 1, 3]')
    with pytest.raises(ValueError, match="unequal lengths"):
        parse_plotly_figure_json(broken)


def test_json_parser_rejects_non_finite_values() -> None:
    broken = TETRA_FIGURE_JSON.replace('"x": [0, 60, 0, 0]', '"x": [0, 60, 0, 1e999]')
    with pytest.raises(ValueError, match="not finite"):
        parse_plotly_figure_json(broken)


def test_html_parser_reads_retained_html() -> None:
    parsed = parse_plotly_html_figure(RETAINED_HTML.read_text(encoding="utf-8"))
    points = parsed["points"]
    triangles = parsed["triangles"]
    assert points == EXPECTED_POINTS
    assert triangles == EXPECTED_TRIANGLES
    assert mesh_volume_um3(points, triangles) == pytest.approx(BOX_VOLUME_UM3)
    assert mesh_sha(points, triangles) == REAL_MESH_SHA256


def test_html_parser_reads_tetrahedron_html() -> None:
    parsed = parse_plotly_html_figure(_TETRA_HTML)
    points = parsed["points"]
    triangles = parsed["triangles"]
    assert mesh_volume_um3(points, triangles) == pytest.approx(5000.0)
    assert mesh_area_um2(points, triangles) == pytest.approx(3600.0)


def test_html_parser_rejects_garbage() -> None:
    with pytest.raises(ValueError, match="no Plotly.newPlot"):
        parse_plotly_html_figure("<html><body>no plotly here</body></html>")


def test_html_parser_rejects_truncated() -> None:
    truncated = _TETRA_HTML[: _TETRA_HTML.index("Plotly.newPlot(") + 120]
    with pytest.raises(ValueError, match="figure data array is not closed"):
        parse_plotly_html_figure(truncated)


def test_html_parser_rejects_wrong_div_id() -> None:
    wrong = _TETRA_HTML.replace('Plotly.newPlot("PlotlyProbe"', 'Plotly.newPlot("OtherDiv"')
    with pytest.raises(ValueError, match="div id is not"):
        parse_plotly_html_figure(wrong)


def test_html_extractor_returns_data_list() -> None:
    data = extract_plotly_html_figure_data(_TETRA_HTML)
    assert isinstance(data, list)
    assert len(data) == 1
    assert data[0]["type"] == "mesh3d"
    assert data[0]["x"] == [0, 60, 0, 0]


# --- Gates (REAL_GATES) ------------------------------------------------------


def test_gate_results_match_real_run() -> None:
    gates = gate_results(**_gate_kwargs())
    assert len(gates) == 23
    assert all(gates.values())


def test_gate_results_reject_a_wrong_volume() -> None:
    gates = gate_results(**_gate_kwargs(plotly_volume_um3=15000.0))
    assert len(gates) == 23
    assert gates["plotly_volume_within_1e-9"] is False


# --- Fake-module execution (C4) ----------------------------------------------


def test_fake_plotly_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(PLOTLY_ENV_VAR, raising=False)
    _install_fake_plotly(monkeypatch, tmp_path)
    adapter = PlotlyAdapter()
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 4
    quantities = result.extracted_quantities
    assert quantities["plotly_volume_um3"] == pytest.approx(30000.0)
    assert quantities["plotly_area_um2"] == pytest.approx(8200.0)
    assert quantities["plotly_n_points"] == 8
    assert quantities["plotly_n_cells"] == 12
    assert quantities["reread_json_volume_um3"] == pytest.approx(30000.0)
    assert quantities["reread_html_volume_um3"] == pytest.approx(30000.0)
    assert quantities["json_mesh_sha256"] == REAL_MESH_SHA256
    assert quantities["html_mesh_sha256"] == REAL_MESH_SHA256
    assert quantities["json_sha256"] == REAL_JSON_SHA256
    assert quantities["html_sha256"] == REAL_HTML_SHA256
    assert quantities["json_bytes"] == 6839
    assert quantities["html_bytes"] == 7506
    assert quantities["plotly_version"] == "7.2.0"
    assert quantities["all_gates_pass"] is True
    assert result.target_comparison is not None
    assert result.target_comparison["extracted"] == pytest.approx(30000.0)
    assert result.target_comparison["target"] == pytest.approx(30000.0)
    assert result.target_comparison["error_pct"] == pytest.approx(0.0)
    assert result.target_comparison["tolerance_pct"] == pytest.approx(1e-7)
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assert result.artifacts["run"] == str(tmp_path / "probe-run" / "plotly_run.json")
    assert Path(result.artifacts["run"]).is_file()
    assert Path(result.artifacts["json"]).is_file()
    assert Path(result.artifacts["html"]).is_file()


def test_fake_plotly_wrong_volume_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(PLOTLY_ENV_VAR, raising=False)
    _install_fake_plotly(monkeypatch, tmp_path, wrong=True)
    adapter = PlotlyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 3
    assert result.extracted_quantities["plotly_volume_um3"] == pytest.approx(15000.0)
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is False
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_parse_retained_run_matches_truth() -> None:
    assessment = PlotlyAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.plotly_volume_um3 == pytest.approx(30000.0)
    assert assessment.plotly_area_um2 == pytest.approx(8200.0)
    assert assessment.plotly_n_points == 8
    assert assessment.plotly_n_cells == 12
    assert assessment.reread_json_volume_um3 == pytest.approx(30000.0)
    assert assessment.reread_html_volume_um3 == pytest.approx(30000.0)
    assert assessment.json_bytes == 6839
    assert assessment.html_bytes == 7506
    assert assessment.rel_plotly_volume_error == pytest.approx(0.0)
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_files_match_run_record() -> None:
    assessment = PlotlyAdapter().parse(RETAINED_RUN)
    assert assessment.json_bytes == RETAINED_JSON.stat().st_size
    assert assessment.html_bytes == RETAINED_HTML.stat().st_size
    assert hashlib.sha256(RETAINED_JSON.read_bytes()).hexdigest() == REAL_JSON_SHA256
    assert hashlib.sha256(RETAINED_HTML.read_bytes()).hexdigest() == REAL_HTML_SHA256


def test_assess_ignores_the_record_flag() -> None:
    """The record's own ``all_gates_pass`` flag is recomputed, not trusted."""

    record = _retained_run_record()
    record["all_gates_pass"] = False
    assert assess_plotly_run(record).all_gates_pass is True


def test_assess_rejects_tampered_plotly_volume() -> None:
    record = _retained_run_record()
    record["plotly"]["volume_um3"] = 25000.0
    assert assess_plotly_run(record).all_gates_pass is False


def test_assess_rejects_tampered_reread_volume() -> None:
    record = _retained_run_record()
    record["results"]["reread_json_volume_um3"] = 25000.0
    assert assess_plotly_run(record).all_gates_pass is False


def test_assess_rejects_tampered_mesh() -> None:
    record = _retained_run_record()
    record["mesh"]["points"][0] = [1.0, 0.0, 0.0]
    assert assess_plotly_run(record).all_gates_pass is False


def test_assess_rejects_tampered_mesh_sha() -> None:
    record = _retained_run_record()
    record["mesh_sha256"] = "0" * 64
    assert assess_plotly_run(record).all_gates_pass is False


def test_assess_rejects_tampered_html_mesh_sha() -> None:
    record = _retained_run_record()
    record["html_mesh_sha256"] = "0" * 64
    assert assess_plotly_run(record).all_gates_pass is False


def test_assess_rejects_missing_fields() -> None:
    with pytest.raises(ValueError, match="missing required fields"):
        assess_plotly_run({})


# --- Live execution (requires real Plotly 7.2.0) ------------------------------


@pytest.mark.skipif(
    not plotly_available(),
    reason="Plotly 7.2.0 is not available (live test runs only against the pinned install)",
)
def test_live_plotly_run(tmp_path: Path) -> None:
    adapter = PlotlyAdapter()
    assert adapter.available() is True
    assert plotly_version() == "7.2.0"
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 4
    quantities = result.extracted_quantities
    assert quantities["plotly_volume_um3"] == pytest.approx(30000.0)
    assert quantities["plotly_area_um2"] == pytest.approx(8200.0)
    assert quantities["plotly_n_points"] == 8
    assert quantities["plotly_n_cells"] == 12
    assert quantities["reread_json_volume_um3"] == pytest.approx(30000.0)
    assert quantities["reread_html_volume_um3"] == pytest.approx(30000.0)
    assert quantities["json_mesh_sha256"] == REAL_MESH_SHA256
    assert quantities["html_mesh_sha256"] == REAL_MESH_SHA256
    assert quantities["json_sha256"] == REAL_JSON_SHA256
    assert quantities["html_sha256"] == REAL_HTML_SHA256
    assert quantities["json_bytes"] == 6839
    assert quantities["html_bytes"] == 7506
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    # The live run reproduces the retained bytes exactly.
    assert (
        hashlib.sha256((tmp_path / "probe-run" / "PlotlyProbe.json").read_bytes()).hexdigest()
        == REAL_JSON_SHA256
    )
    assert (
        hashlib.sha256((tmp_path / "probe-run" / "PlotlyProbe.html").read_bytes()).hexdigest()
        == REAL_HTML_SHA256
    )


def test_parsers_reject_truncated_and_garbage() -> None:
    # The parsers need no Plotly install; they reject bad input
    # deterministically wherever they run.
    with pytest.raises(ValueError):
        parse_plotly_figure_json(TETRA_FIGURE_JSON[:60])
    with pytest.raises(ValueError):
        parse_plotly_html_figure("<html><body>no plotly here</body></html>")


# --- P1: verify() honesty -----------------------------------------------------


def _executed_fake_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimulationResult:
    """A genuine executed result from the fake Plotly stack, in ``tmp_path``."""

    monkeypatch.delenv(PLOTLY_ENV_VAR, raising=False)
    _install_fake_plotly(monkeypatch, tmp_path)
    adapter = PlotlyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert adapter.verify(result) is True
    return result


def _evidence_for_plotly(result: SimulationResult) -> dict[str, Any]:
    return PlotlyAdapter().to_evidence(result)


def test_p1_verify_detects_deleted_json_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    Path(result.artifacts["json"]).unlink()
    assert _evidence_for_plotly(result)["status"] == "SIMULATION_INVALID"


def test_p1_verify_detects_deleted_html_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    Path(result.artifacts["html"]).unlink()
    assert _evidence_for_plotly(result)["status"] == "SIMULATION_INVALID"


def test_p1_verify_detects_deleted_run_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    Path(result.artifacts["run"]).unlink()
    assert _evidence_for_plotly(result)["status"] == "SIMULATION_INVALID"


def test_p1_verify_detects_tampered_volume(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    tampered = replace(
        result,
        extracted_quantities={
            **result.extracted_quantities,
            "plotly_volume_um3": 25000.0,
        },
    )
    assert _evidence_for_plotly(tampered)["status"] == "SIMULATION_INVALID"


def test_p1_verify_detects_nonfinite_volume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    tampered = replace(
        result,
        extracted_quantities={
            **result.extracted_quantities,
            "plotly_volume_um3": float("nan"),
        },
    )
    assert _evidence_for_plotly(tampered)["status"] == "SIMULATION_INVALID"


def test_p1_verify_detects_tampered_bounds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    tampered = replace(
        result,
        extracted_quantities={
            **result.extracted_quantities,
            "plotly_bounds_um": [0.0, 70.0, 0.0, 50.0, 0.0, 10.0],
        },
    )
    assert _evidence_for_plotly(tampered)["status"] == "SIMULATION_INVALID"


def test_p1_verify_detects_tampered_counts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    tampered = replace(
        result,
        extracted_quantities={
            **result.extracted_quantities,
            "plotly_n_points": 7,
        },
    )
    assert _evidence_for_plotly(tampered)["status"] == "SIMULATION_INVALID"


def test_p1_verify_detects_replaced_json_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    Path(result.artifacts["json"]).write_bytes(TETRA_FIGURE_JSON.encode("utf-8"))
    assert _evidence_for_plotly(result)["status"] == "SIMULATION_INVALID"


def test_p1_verify_detects_garbage_json_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    Path(result.artifacts["json"]).write_text("garbage", encoding="utf-8")
    assert _evidence_for_plotly(result)["status"] == "SIMULATION_INVALID"


def test_p1_verify_detects_replaced_html_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    Path(result.artifacts["html"]).write_text(_TETRA_HTML, encoding="utf-8")
    assert _evidence_for_plotly(result)["status"] == "SIMULATION_INVALID"


def test_p1_verify_detects_tampered_run_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    run_path = Path(result.artifacts["run"])
    record = json.loads(run_path.read_text(encoding="utf-8"))
    record["results"]["reread_json_volume_um3"] = 25000.0
    run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    assert _evidence_for_plotly(result)["status"] == "SIMULATION_INVALID"


def test_p1_verify_rejects_result_without_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    artifacts = {
        "run": result.artifacts["run"],
        "json": result.artifacts["json"],
    }
    without_html = replace(result, artifacts=artifacts)
    assert _evidence_for_plotly(without_html)["status"] == "SIMULATION_INVALID"


def test_p1_to_evidence_includes_validated_quantity_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _executed_fake_result(tmp_path, monkeypatch)
    evidence = _evidence_for_plotly(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    quantity = evidence["quantity_evidence"]
    assert quantity is not None
    assert quantity["status"] == "PHYSICS_VERIFIED"
    assert quantity["extracted_value"] == pytest.approx(30000.0)
    assert quantity["target_value"] == pytest.approx(30000.0)
    assert quantity["error_percent"] == pytest.approx(0.0)
    assert quantity["tolerance_percent"] == pytest.approx(1e-7)
    assert quantity["solver"] == "plotly 7.2.0"
    assert quantity["parser"] == "textlayout.solvers.plotly_adapter.PlotlyAdapter.parse"
    assert len(quantity["output_files"]) == 3


# --- P2: discovery precedence and cached-submodule eviction -------------------


def _fake_isolated_plotly_package(
    root: Path, *, version: str = "7.2.0", wrong: bool = False
) -> Path:
    """Write a fake isolated Plotly package on disk under ``root``.

    The fake package implements ``plotly.graph_objects`` with a
    ``Mesh3d`` that holds the probe box arrays and a ``Figure`` whose
    ``write_json`` / ``write_html`` emit the retained real JSON and
    HTML bytes. When ``wrong`` is set, the mesh's x coordinates are
    halved, so the adapter's Plotly-derived volume is 15000.0 um^3
    while the emitted JSON and HTML still describe the correct box.
    """

    pkg_dir = root / "plotly"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "__init__.py").write_text(
        f'"""Fake isolated plotly package."""\n\n__version__ = "{version}"\n',
        encoding="utf-8",
    )
    json_bytes = repr(RETAINED_JSON.read_bytes())
    html_bytes = repr(RETAINED_HTML.read_bytes())
    points = repr(EXPECTED_POINTS)
    triangles = repr(EXPECTED_TRIANGLES)
    (pkg_dir / "graph_objects.py").write_text(
        f"""\"\"\"Fake plotly.graph_objects backed by the retained real files.\"\"\"

from __future__ import annotations

from pathlib import Path

_JSON_BYTES = {json_bytes}
_HTML_BYTES = {html_bytes}
_POINTS = {points}
_TRIANGLES = {triangles}
_WRONG = {wrong!r}


class Mesh3d:
    \"\"\"Fake ``plotly.graph_objects.Mesh3d`` holding the probe box.\"\"\"

    def __init__(self, x=None, y=None, z=None, i=None, j=None, k=None,
                 color=None, opacity=None):
        _ = (color, opacity)
        xs = [float(v) for v in x] if x is not None else []
        if _WRONG:
            xs = [v * 0.5 if v else v for v in xs]
        self.x = xs
        self.y = [float(v) for v in y] if y is not None else []
        self.z = [float(v) for v in z] if z is not None else []
        self.i = [int(v) for v in i] if i is not None else []
        self.j = [int(v) for v in j] if j is not None else []
        self.k = [int(v) for v in k] if k is not None else []
        self.type = "mesh3d"


class Figure:
    \"\"\"Fake ``plotly.graph_objects.Figure`` writing retained files.\"\"\"

    def __init__(self, data=None):
        self.data = list(data) if data is not None else []

    def update_layout(self, title=None, **kwargs):
        _ = kwargs
        self._title = title

    def write_json(self, path, **kwargs):
        _ = kwargs
        Path(path).write_bytes(_JSON_BYTES)

    def write_html(self, path, **kwargs):
        _ = kwargs
        Path(path).write_bytes(_HTML_BYTES)
""",
        encoding="utf-8",
    )
    return root


def test_discovered_isolated_install_is_used_for_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TEXTLAYOUT_PLOTLY points discovery at the isolated install."""

    root = _fake_isolated_plotly_package(tmp_path / "isolated")
    monkeypatch.setenv(PLOTLY_ENV_VAR, str(root))
    assert plotly_version() == "7.2.0"
    assert plotly_available() is True


def test_execute_uses_discovered_isolated_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _fake_isolated_plotly_package(tmp_path / "isolated")
    monkeypatch.setenv(PLOTLY_ENV_VAR, str(root))
    adapter = PlotlyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 4
    assert result.extracted_quantities["plotly_volume_um3"] == pytest.approx(30000.0)
    assert result.extracted_quantities["plotly_version"] == "7.2.0"
    assert adapter.verify(result) is True


def test_switching_installations_evicts_cached_submodules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Switching TEXTLAYOUT_PLOTLY from one install to another changes
    the Plotly implementation actually used -- cached ``plotly`` /
    ``plotly.graph_objects`` submodules are evicted instead of
    re-using the stale import."""

    good = _fake_isolated_plotly_package(tmp_path / "good")
    wrong = _fake_isolated_plotly_package(tmp_path / "wrong", wrong=True)
    adapter = PlotlyAdapter()

    monkeypatch.setenv(PLOTLY_ENV_VAR, str(good))
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "good-run")
    good_result = adapter.execute(prepared)
    assert good_result.extracted_quantities["plotly_volume_um3"] == pytest.approx(30000.0)

    monkeypatch.setenv(PLOTLY_ENV_VAR, str(wrong))
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "wrong-run")
    wrong_result = adapter.execute(prepared)
    assert wrong_result.extracted_quantities["plotly_volume_um3"] == pytest.approx(15000.0)
    assert adapter.verify(wrong_result) is False


def test_selected_installation_wins_sys_path_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A shadowing ``plotly`` earlier on ``sys.path`` must not override
    the isolated install the user selected with TEXTLAYOUT_PLOTLY."""

    shadow = tmp_path / "shadow"
    shadow_plotly = shadow / "plotly"
    shadow_plotly.mkdir(parents=True)
    (shadow_plotly / "__init__.py").write_text('__version__ = "0.0.1"\n', encoding="utf-8")
    (shadow_plotly / "graph_objects.py").write_text(
        "raise ImportError('shadow graph_objects must not be imported')\n",
        encoding="utf-8",
    )
    root = _fake_isolated_plotly_package(tmp_path / "isolated")
    monkeypatch.setenv(PLOTLY_ENV_VAR, str(root))
    monkeypatch.syspath_prepend(str(shadow))
    assert plotly_version() == "7.2.0"
    assert plotly_available() is True
    adapter = PlotlyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["plotly_volume_um3"] == pytest.approx(30000.0)
