"""VisPy typed adapter: absent-tool honesty, headless geometry, reference.

The deterministic tests run without VisPy installed: they exercise
the missing-module path, the stdlib mesh area/volume/bounds
recomputation, the predeclared geometry truth, and the adapter's
run path behind a fake ``vispy`` module whose geometry builders
replay the retained real vertices and faces.  The live test runs
the adapter against the real pinned VisPy 0.17.0; it runs whenever
the pinned package is importable and skips (never fails) when it is
absent (VisPy is not a project extra, so CI skips it).  No canvas,
OpenGL context, or rendering is involved anywhere.
"""

from __future__ import annotations

import copy
import importlib.machinery
import json
import math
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
from textlayout.solvers.vispy_adapter import (
    BOX_AREA_UM2,
    BOX_BOUNDS_UM,
    BOX_N_FACES,
    BOX_N_VERTICES,
    SPHERE_AREA_UM2,
    SPHERE_BOUNDS_UM,
    SPHERE_N_FACES,
    SPHERE_N_VERTICES,
    SPHERE_VOLUME_UM3,
    TRANSFORM_EXPECTED_POINTS,
    VISPY_ENV_VAR,
    VISPY_PIN,
    VISPY_VERSION,
    VISPY_WHEEL_SHA256,
    VispyAdapter,
    VispyInput,
    assess_vispy_run,
    box_numbers,
    default_input,
    discover_vispy,
    gate_results,
    mesh_area_um2,
    mesh_bounds_um,
    mesh_volume_um3,
    sphere_numbers,
    transform_numbers,
    vispy_available,
    vispy_version,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-12-203919"
RETAINED_RUN = EVIDENCE_DIR / "vispy_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "vispy_smoke_input.json"

REAL_SPHERE_AREA_UM2 = 1250.3156673190447
REAL_SPHERE_VOLUME_UM3 = 4150.161779693685
REAL_SIGNED_REL_SPHERE_AREA_ERROR = -0.005030405604661503


class _SpecKwargs(TypedDict):
    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="VispyProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _neutralize_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(VISPY_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "vispy", None)


def _retained() -> dict[str, Any]:
    return json.loads(RETAINED_RUN.read_text(encoding="utf-8"))


# --- Fake vispy module (deterministic, no real VisPy) -----------------------


class _FakeMeshData:
    def __init__(self, vertices: Any, faces: Any) -> None:
        self._vertices = vertices
        self._faces = faces

    def get_vertices(self) -> Any:
        return self._vertices

    def get_faces(self) -> Any:
        return self._faces


class _FakeMatrixTransform:
    """Scale-then-translate, matching the recorded real mapping."""

    def __init__(self) -> None:
        self._scale = (1.0, 1.0, 1.0)
        self._translate = (0.0, 0.0, 0.0)

    def scale(self, scale: Any) -> None:
        self._scale = tuple(float(s) for s in scale)

    def translate(self, translate: Any) -> None:
        self._translate = tuple(float(t) for t in translate)

    def map(self, points: Any) -> list[list[float]]:
        return [
            [self._scale[axis] * float(point[axis]) + self._translate[axis] for axis in range(3)]
            + [1.0]
            for point in points
        ]


def _install_fake_vispy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, wrong: bool = False
) -> types.ModuleType:
    """Install a fake ``vispy`` replaying the retained real geometry."""

    numpy = pytest.importorskip("numpy")
    run = _retained()
    pkg_dir = tmp_path / "vispy"
    pkg_dir.mkdir(exist_ok=True)
    pkg_init = pkg_dir / "__init__.py"
    pkg_init.write_text('"""Fake vispy package."""\n', encoding="utf-8")
    monkeypatch.setattr(sys, "path", list(sys.path))

    def create_box(width: float, height: float, depth: float) -> Any:
        assert (width, height, depth) == (60.0, 50.0, 10.0)
        dtype = numpy.dtype([("position", "<f4", (3,)), ("normal", "<f4", (3,))])
        vertices = numpy.zeros(len(run["box"]["vertices"]), dtype=dtype)
        vertices["position"] = run["box"]["vertices"]
        vertices["normal"] = run["box"]["normals"]
        return (
            vertices,
            numpy.array(run["box"]["faces"]),
            numpy.array(run["box"]["outline_edges"]),
        )

    def create_sphere(rows: int, cols: int, radius: float, method: str) -> _FakeMeshData:
        assert (rows, cols, radius, method) == (20, 40, 10.0, "latitude")
        vertices = run["sphere"]["vertices"]
        if wrong:
            vertices = [[0.5 * component for component in point] for point in vertices]
        return _FakeMeshData(
            numpy.array(vertices, dtype="<f4"),
            numpy.array(run["sphere"]["faces"]),
        )

    fake = types.ModuleType("vispy")
    fake.__version__ = VISPY_VERSION
    fake.__spec__ = importlib.machinery.ModuleSpec("vispy", loader=None, origin=str(pkg_init))
    fake.__path__ = [str(pkg_dir)]
    geometry = types.ModuleType("vispy.geometry")
    geometry.create_box = create_box  # type: ignore[attr-defined]
    geometry.create_sphere = create_sphere  # type: ignore[attr-defined]
    transforms = types.ModuleType("vispy.visuals.transforms")
    transforms.MatrixTransform = _FakeMatrixTransform  # type: ignore[attr-defined]
    fake.geometry = geometry  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "vispy", fake)
    monkeypatch.setitem(sys.modules, "vispy.geometry", geometry)
    monkeypatch.setitem(sys.modules, "vispy.visuals.transforms", transforms)
    monkeypatch.delenv(VISPY_ENV_VAR, raising=False)
    return fake


# --- Probe registration -----------------------------------------------------


def test_probe_spec_for_vispy_is_a_python_only_probe() -> None:
    spec = load_probe_specs()[94]
    assert spec.modules == ("vispy",)
    assert spec.executables == ()
    assert spec.env_var is None
    assert spec.kind == "python"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 94)
    spec = ToolProbeSpec(target_id=94, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING
    assert probe.kind == "python"


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_vispy(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 94)
    probe = probe_target(target, load_probe_specs()[94], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None and probe.path.endswith("__init__.py")


# --- Adapter shape and absent-module honesty --------------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = VispyAdapter()
    assert adapter.name == "vispy"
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


def test_absent_vispy_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(monkeypatch)
    assert discover_vispy() is None
    assert vispy_version() is None
    assert vispy_available() is False
    adapter = VispyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "vispy"
    assert prepared.readiness_level == 2
    assert (tmp_path / "probe-run" / "vispy_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_vispy_version"] == VISPY_VERSION
    assert evidence["wheel_sha256"] == VISPY_WHEEL_SHA256
    assert evidence["source_pin"] == VISPY_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = VispyAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _neutralize_discovery(monkeypatch)
    orphan = SimulationResult(status="prepared", solver="vispy", readiness_level=2, reason="no dir")
    result = VispyAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


def test_execute_rejects_tampered_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_vispy(monkeypatch, tmp_path)
    adapter = VispyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    payload = json.loads(Path(prepared.artifacts["input"]).read_text(encoding="utf-8"))
    payload["sphere_radius_um"] = 1.0
    Path(prepared.artifacts["input"]).write_text(json.dumps(payload), encoding="utf-8")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "not the fixed smoke case" in result.reason


# --- Exact geometry reference (no VisPy needed) ------------------------------


def test_exact_reference_matches_predeclared_values() -> None:
    assert BOX_AREA_UM2 == 8200.0
    assert BOX_BOUNDS_UM == (-30.0, 30.0, -5.0, 5.0, -25.0, 25.0)
    assert BOX_N_VERTICES == 24 and BOX_N_FACES == 12
    assert SPHERE_AREA_UM2 == pytest.approx(4.0 * math.pi * 100.0)
    assert SPHERE_VOLUME_UM3 == pytest.approx(4.0 / 3.0 * math.pi * 1000.0)
    assert SPHERE_BOUNDS_UM == (-10.0, 10.0, -10.0, 10.0, -10.0, 10.0)
    assert SPHERE_N_VERTICES == 762 and SPHERE_N_FACES == 1520
    assert TRANSFORM_EXPECTED_POINTS == (
        (1.0, 2.0, 3.0),
        (3.0, 5.0, 7.0),
        (-59.0, -13.0, -97.0),
    )


def test_retained_input_parses_as_default_input() -> None:
    retained = VispyInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert retained == default_input()


def test_mesh_math_on_classic_tetrahedron() -> None:
    # (0,0,0), (60,0,0), (0,50,0), (0,0,10): volume 5000, area 3600.
    vertices = [(0.0, 0.0, 0.0), (60.0, 0.0, 0.0), (0.0, 50.0, 0.0), (0.0, 0.0, 10.0)]
    faces = [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)]
    assert mesh_volume_um3(vertices, faces) == pytest.approx(5000.0)
    assert mesh_area_um2(vertices, faces) == pytest.approx(3600.0)
    assert mesh_bounds_um(vertices) == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)


def test_gate_results_match_real_run() -> None:
    run = _retained()
    box = box_numbers(
        [tuple(p) for p in run["box"]["vertices"]],
        [tuple(f) for f in run["box"]["faces"]],
        [tuple(p) for p in run["box"]["normals"]],
        [tuple(e) for e in run["box"]["outline_edges"]],
    )
    sphere = sphere_numbers(
        [tuple(p) for p in run["sphere"]["vertices"]],
        [tuple(f) for f in run["sphere"]["faces"]],
    )
    transform = transform_numbers([tuple(p) for p in run["transform"]["mapped_points"]])
    gates = gate_results(box, sphere, transform, VISPY_VERSION)
    assert len(gates) == 14
    assert all(gates.values())
    assert gates == run["gates"]


# --- Fake-module execute path ------------------------------------------------


def test_fake_vispy_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_vispy(monkeypatch, tmp_path)
    adapter = VispyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["box_area_um2"] == 8200.0
    assert result.extracted_quantities["sphere_area_um2"] == pytest.approx(
        REAL_SPHERE_AREA_UM2, rel=1e-6
    )
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity_evidence"]["extracted_value"] == pytest.approx(
        REAL_SPHERE_AREA_UM2, rel=1e-6
    )


def test_fake_vispy_wrong_sphere_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_vispy(monkeypatch, tmp_path, wrong=True)
    adapter = VispyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is False
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Retained evidence and tamper controls -----------------------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = VispyAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.box_area_um2 == 8200.0
    assert assessment.rel_box_area_error == 0.0
    assert assessment.sphere_area_um2 == REAL_SPHERE_AREA_UM2
    assert assessment.sphere_volume_um3 == REAL_SPHERE_VOLUME_UM3
    assert assessment.signed_rel_sphere_area_error == pytest.approx(
        REAL_SIGNED_REL_SPHERE_AREA_ERROR
    )
    assert assessment.max_transform_abs_error == 0.0
    assert len(assessment.gates) == 14


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(all_gates_pass=False),
        lambda r: r["sphere"].update(area_um2=1.0),
        lambda r: r["sphere"].update(area_um2="NaN"),
        lambda r: r["box"].update(area_um2="Infinity"),
        lambda r: r["box"]["vertices"].__setitem__(0, [999.0, 0.0, 0.0]),
        lambda r: r["transform"]["mapped_points"].__setitem__(0, [9.0, 9.0, 9.0]),
        lambda r: r.update(vispy_version="0.0.0"),
        lambda r: r["gates"].__setitem__(next(iter(r["gates"])), False),
    ],
)
def test_assess_rejects_tampered_record(mutate: Any) -> None:
    run = _retained()
    mutate(run)
    with pytest.raises(ValueError):
        assess_vispy_run(run)


def test_verify_rejects_deleted_run_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_vispy(monkeypatch, tmp_path)
    adapter = VispyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True
    Path(result.artifacts["run"]).unlink()
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_verify_rejects_replaced_run_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_vispy(monkeypatch, tmp_path)
    adapter = VispyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    Path(result.artifacts["run"]).write_text('{"schema": "fake"}\n', encoding="utf-8")
    assert adapter.verify(result) is False


def test_assess_rejects_wrong_schema() -> None:
    run = copy.deepcopy(_retained())
    run["schema"] = "textlayout.other.v1"
    with pytest.raises(ValueError):
        assess_vispy_run(run)


# --- Live pinned VisPy --------------------------------------------------------


def test_live_vispy_run(tmp_path: Path) -> None:
    if not vispy_available():
        pytest.skip("pinned VisPy 0.17.0 not installed")
    adapter = VispyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["box_area_um2"] == 8200.0
    assert result.extracted_quantities["sphere_area_um2"] == REAL_SPHERE_AREA_UM2
    assert result.extracted_quantities["signed_rel_sphere_area_error"] == pytest.approx(
        REAL_SIGNED_REL_SPHERE_AREA_ERROR
    )
    assert adapter.verify(result) is True


def test_selected_installation_is_promoted_on_sys_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Switching selections must import the selected copy.

    Two fake installations with different versions; selecting B, then
    A, then B again must report B/A/B -- the selected parent is
    promoted to the front of sys.path even when already present
    behind the competing installation.
    """

    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.delitem(sys.modules, "vispy", raising=False)
    roots = []
    for label, version in (("a", "0.0.1"), ("b", VISPY_VERSION)):
        root = tmp_path / label
        package = root / "vispy"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
        roots.append(root)
    # Competing installation A sits ahead of B on sys.path.
    sys.path.insert(0, str(roots[1]))
    sys.path.insert(0, str(roots[0]))
    try:
        assert vispy_version(str(roots[1])) == VISPY_VERSION
        assert vispy_version(str(roots[0])) == "0.0.1"
        assert vispy_version(str(roots[1])) == VISPY_VERSION
    finally:
        sys.modules.pop("vispy", None)
