"""numpy-stl typed adapter: absent-tool honesty, STL execution, reference.

The deterministic tests run without numpy-stl installed: they exercise
the missing-module path, the strict stdlib binary/ASCII STL parsers on
canned strings and the retained real files, the divergence-theorem
volume and triangle-area recomputation, the predeclared geometry
truth, and the adapter's run path behind a fake ``stl`` module whose
writer emits the retained real STL bytes. The live test runs the
adapter against the real pinned numpy-stl 4.1.4; it runs whenever the
pinned package is importable and skips (never fails) when it is
absent (numpy-stl is not a project extra, so CI skips it).
"""

from __future__ import annotations

import copy
import hashlib
import importlib.machinery
import json
import struct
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
from textlayout.solvers.numpy_stl_adapter import (
    ASCII_FILE,
    BINARY_FILE,
    BINARY_STL_BYTES,
    BOX_AREA_UM2,
    BOX_BOUNDS_UM,
    BOX_N_TRIANGLES,
    BOX_POINTS,
    BOX_TRIANGLES,
    BOX_VOLUME_UM3,
    NUMPY_STL_ENV_VAR,
    NUMPY_STL_PIN,
    NUMPY_STL_VERSION,
    NUMPY_STL_WHEEL_SHA256,
    NumpyStlAdapter,
    NumpyStlInput,
    assess_numpy_stl_run,
    box_triangles_xyz,
    default_input,
    discover_numpy_stl,
    gate_results,
    numpy_stl_available,
    numpy_stl_version,
    parse_ascii_stl,
    parse_binary_stl,
    triangles_area_um2,
    triangles_bounds_um,
    triangles_numbers,
    triangles_volume_um3,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-12-112832"
RETAINED_RUN = EVIDENCE_DIR / "numpy_stl_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "numpy_stl_smoke_input.json"
RETAINED_BINARY = EVIDENCE_DIR / BINARY_FILE
RETAINED_ASCII = EVIDENCE_DIR / ASCII_FILE

REAL_BINARY_SHA256 = "eecf6137375069f9ea3bbf34f6d3cef1b1cb28e5b9f98162ca80785f4b42d7db"
REAL_ASCII_SHA256 = "f9dfe5c1494d1a4fb4522fb4929737cf7b870a79d5b49bea042fcba245653236"


class _SpecKwargs(TypedDict):
    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="NumpyStlProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _neutralize_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(NUMPY_STL_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "stl", None)


# --- Fake stl module (deterministic, no real numpy-stl) --------------------


class _FakeMesh:
    """An stl.mesh.Mesh holding the probe triangles (or a halved box)."""

    dtype = None  # replaced below with a real structured dtype

    def __init__(self, data: Any = None, *, wrong: bool = False) -> None:
        self._wrong = wrong
        triangles = [list(map(list, tri)) for tri in box_triangles_xyz()]
        if wrong:
            for tri in triangles:
                for vertex in tri:
                    if vertex[0] == 60.0:
                        vertex[0] = 30.0
        self.vectors = triangles
        self.areas = [
            [a]
            for a in (
                1500.0,
                1500.0,
                1500.0,
                1500.0,
                300.0,
                300.0,
                300.0,
                300.0,
                250.0,
                250.0,
                250.0,
                250.0,
            )
        ]

    def update_normals(self) -> None:
        return None

    def get_mass_properties(self) -> tuple[float, None, None]:
        return (15000.0 if self._wrong else 30000.0, None, None)

    def save(self, filename: str, mode: Any = None) -> None:
        if mode == 2:  # Mode.BINARY
            Path(filename).write_bytes(RETAINED_BINARY.read_bytes())
        elif mode == 1:  # Mode.ASCII
            Path(filename).write_bytes(RETAINED_ASCII.read_bytes())
        else:
            raise ValueError(f"fake save mode: {mode}")

    @classmethod
    def from_file(cls, filename: str) -> "_FakeMesh":
        return cls(wrong=_FakeMesh.wrong_next)

    wrong_next = False


def _install_fake_stl(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, wrong: bool = False
) -> types.ModuleType:
    """Install a fake ``stl`` module with real probe semantics."""

    numpy = pytest.importorskip("numpy")
    _FakeMesh.dtype = numpy.dtype(
        [("normals", "<f4", (3,)), ("vectors", "<f4", (3, 3)), ("attr", "<u2", (1,))]
    )
    _FakeMesh.wrong_next = wrong
    pkg_dir = tmp_path / "stl"
    pkg_dir.mkdir(exist_ok=True)
    pkg_init = pkg_dir / "__init__.py"
    pkg_init.write_text('"""Fake stl package."""\n', encoding="utf-8")
    monkeypatch.setattr(sys, "path", list(sys.path))

    fake = types.ModuleType("stl")
    fake.__version__ = NUMPY_STL_VERSION
    fake.__spec__ = importlib.machinery.ModuleSpec("stl", loader=None, origin=str(pkg_init))
    fake.__path__ = [str(pkg_dir)]
    mesh_ns = types.SimpleNamespace(Mesh=_FakeMesh)
    fake.mesh = mesh_ns
    fake.Mode = types.SimpleNamespace(ASCII=1, BINARY=2)
    monkeypatch.setitem(sys.modules, "stl", fake)
    monkeypatch.delenv(NUMPY_STL_ENV_VAR, raising=False)
    return fake


# --- Probe registration -----------------------------------------------------


def test_probe_spec_for_numpy_stl_is_a_python_only_probe() -> None:
    spec = load_probe_specs()[87]
    assert spec.modules == ("stl",)
    assert spec.executables == ()
    assert spec.env_var is None
    assert spec.kind == "python"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 87)
    spec = ToolProbeSpec(target_id=87, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING
    assert probe.kind == "python"


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_stl(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 87)
    probe = probe_target(target, load_probe_specs()[87], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None and probe.path.endswith("__init__.py")


# --- Adapter shape and absent-module honesty --------------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = NumpyStlAdapter()
    assert adapter.name == "numpy-stl"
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


def test_absent_numpy_stl_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(monkeypatch)
    assert discover_numpy_stl() is None
    assert numpy_stl_version() is None
    assert numpy_stl_available() is False
    adapter = NumpyStlAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "numpy-stl"
    assert prepared.readiness_level == 2
    assert (tmp_path / "probe-run" / "numpy_stl_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_numpy_stl_version"] == NUMPY_STL_VERSION
    assert evidence["wheel_sha256"] == NUMPY_STL_WHEEL_SHA256
    assert evidence["source_pin"] == NUMPY_STL_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = NumpyStlAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _neutralize_discovery(monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="numpy-stl", readiness_level=2, reason="no dir"
    )
    result = NumpyStlAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


def test_execute_rejects_tampered_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_stl(monkeypatch, tmp_path)
    adapter = NumpyStlAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    payload = json.loads(Path(prepared.artifacts["input"]).read_text())
    payload["box_volume_um3"] = 1.0
    Path(prepared.artifacts["input"]).write_text(json.dumps(payload))
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "not the fixed smoke case" in result.reason


# --- Exact geometry reference (no numpy-stl needed) -------------------------


def test_exact_reference_matches_predeclared_values() -> None:
    triangles = list(box_triangles_xyz())
    assert len(triangles) == BOX_N_TRIANGLES == 12
    assert triangles_volume_um3(triangles) == BOX_VOLUME_UM3 == 30000.0
    assert triangles_area_um2(triangles) == BOX_AREA_UM2 == 8200.0
    assert triangles_bounds_um(triangles) == BOX_BOUNDS_UM
    assert BINARY_STL_BYTES == 684
    assert len(BOX_POINTS) == 8 and len(BOX_TRIANGLES) == 12


def test_retained_input_parses_as_default_input() -> None:
    retained = NumpyStlInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert retained == default_input()


def test_binary_parser_reads_retained_stl() -> None:
    data = RETAINED_BINARY.read_bytes()
    assert hashlib.sha256(data).hexdigest() == REAL_BINARY_SHA256
    assert len(data) == BINARY_STL_BYTES
    triangles = parse_binary_stl(data)
    assert triangles_volume_um3(triangles) == 30000.0
    assert triangles_area_um2(triangles) == 8200.0
    assert triangles_bounds_um(triangles) == BOX_BOUNDS_UM


def test_ascii_parser_reads_retained_stl() -> None:
    data = RETAINED_ASCII.read_bytes()
    assert hashlib.sha256(data).hexdigest() == REAL_ASCII_SHA256
    triangles = parse_ascii_stl(data.decode("utf-8"))
    assert triangles_volume_um3(triangles) == 30000.0
    assert triangles_area_um2(triangles) == 8200.0


def test_binary_parser_reads_classic_tetrahedron() -> None:
    # (0,0,0), (60,0,0), (0,50,0), (0,0,10): volume 5000, area 3600.
    faces = [
        ((0, 0, 0), (0, 50, 0), (60, 0, 0)),
        ((0, 0, 0), (60, 0, 0), (0, 0, 10)),
        ((0, 0, 0), (0, 0, 10), (0, 50, 0)),
        ((60, 0, 0), (0, 50, 0), (0, 0, 10)),
    ]
    data = b"\0" * 80 + struct.pack("<I", len(faces))
    for tri in faces:
        data += struct.pack("<12fH", 0, 0, 0, *[float(v) for p in tri for v in p], 0)
    triangles = parse_binary_stl(data)
    assert triangles_volume_um3(triangles) == 5000.0
    assert triangles_area_um2(triangles) == 3600.0


def test_binary_parser_rejects_truncated_and_ascii() -> None:
    with pytest.raises(ValueError):
        parse_binary_stl(RETAINED_BINARY.read_bytes()[:200])
    with pytest.raises(ValueError):
        parse_binary_stl(RETAINED_ASCII.read_bytes())


def test_ascii_parser_rejects_binary_and_truncated() -> None:
    with pytest.raises(ValueError):
        parse_ascii_stl(RETAINED_BINARY.read_bytes().decode("utf-8", "replace"))
    with pytest.raises(ValueError):
        parse_ascii_stl("solid x\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\n")


def test_gate_results_match_real_run() -> None:
    run = json.loads(RETAINED_RUN.read_text())
    numbers = {
        label: triangles_numbers(
            [
                tuple(tuple(float(v) for v in p) for p in tri)  # type: ignore[misc]
                for tri in run[label]["triangles"]
            ]
        )
        for label in ("binary", "ascii", "reread_binary", "reread_ascii")
    }
    gates = gate_results(numbers, NUMPY_STL_VERSION)
    assert len(gates) == 21
    assert all(gates.values())
    assert gates == run["gates"]


# --- Fake-module execute path ------------------------------------------------


def test_fake_stl_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_stl(monkeypatch, tmp_path)
    adapter = NumpyStlAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["binary_volume_um3"] == 30000.0
    assert result.extracted_quantities["binary_area_um2"] == 8200.0
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity_evidence"]["extracted_value"] == 30000.0


def test_fake_stl_wrong_volume_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_stl(monkeypatch, tmp_path, wrong=True)
    adapter = NumpyStlAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is False
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Retained evidence and tamper controls -----------------------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = NumpyStlAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.binary_volume_um3 == 30000.0
    assert assessment.ascii_area_um2 == 8200.0
    assert assessment.rel_binary_volume_error == 0.0
    assert len(assessment.gates) == 21


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(all_gates_pass=False),
        lambda r: r["binary"].update(volume_um3=1.0),
        lambda r: r["binary"].update(volume_um3="NaN"),
        lambda r: r["ascii"].update(area_um2="Infinity"),
        lambda r: r["reread_ascii"]["triangles"][0].__setitem__(0, [999.0, 0.0, 0.0]),
        lambda r: r.update(numpy_stl_version="0.0.0"),
        lambda r: (
            r["gates"].update(binary_volume_within_1e_9=False)
            if "binary_volume_within_1e_9" in r["gates"]
            else r["gates"].__setitem__(next(iter(r["gates"])), False)
        ),
    ],
)
def test_assess_rejects_tampered_record(mutate: Any) -> None:
    run = json.loads(RETAINED_RUN.read_text())
    mutate(run)
    with pytest.raises(ValueError):
        assess_numpy_stl_run(run)


def test_verify_rejects_deleted_binary_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_stl(monkeypatch, tmp_path)
    adapter = NumpyStlAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True
    Path(result.artifacts["binary"]).unlink()
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_verify_rejects_replaced_ascii_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_stl(monkeypatch, tmp_path)
    adapter = NumpyStlAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    Path(result.artifacts["ascii"]).write_text("solid fake\nendsolid fake\n")
    assert adapter.verify(result) is False


def test_assess_rejects_wrong_schema() -> None:
    run = json.loads(RETAINED_RUN.read_text())
    run = copy.deepcopy(run)
    run["schema"] = "textlayout.other.v1"
    with pytest.raises(ValueError):
        assess_numpy_stl_run(run)


# --- Live pinned numpy-stl ----------------------------------------------------


def test_live_numpy_stl_run(tmp_path: Path) -> None:
    if not numpy_stl_available():
        pytest.skip("pinned numpy-stl 4.1.4 not installed")
    adapter = NumpyStlAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["binary_volume_um3"] == 30000.0
    assert result.extracted_quantities["ascii_sha256"] == REAL_ASCII_SHA256
    assert adapter.verify(result) is True


def test_selected_installation_is_promoted_on_sys_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex P2: switching selections must import the selected copy.

    Two fake installations with different versions; selecting B, then
    A, then B again must report B/A/B -- the selected parent is
    promoted to the front of sys.path even when already present
    behind the competing installation.
    """

    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.delitem(sys.modules, "stl", raising=False)
    roots = []
    for label, version in (("a", "0.0.1"), ("b", NUMPY_STL_VERSION)):
        root = tmp_path / label
        package = root / "stl"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
        roots.append(root)
    # Competing installation A sits ahead of B on sys.path.
    sys.path.insert(0, str(roots[1]))
    sys.path.insert(0, str(roots[0]))
    try:
        assert numpy_stl_version(str(roots[1])) == NUMPY_STL_VERSION
        assert numpy_stl_version(str(roots[0])) == "0.0.1"
        assert numpy_stl_version(str(roots[1])) == NUMPY_STL_VERSION
    finally:
        sys.modules.pop("stl", None)
