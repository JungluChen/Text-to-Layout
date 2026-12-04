"""Mayavi typed adapter: absent-tool honesty, visualization execution, reference.

The deterministic tests run without Mayavi installed: they exercise
the missing-module path, the strict VTK legacy POLYDATA and PNG IHDR
parsers on canned strings and the retained real files, the
divergence-theorem volume and triangle-area recomputation, the
predeclared geometry truth, and the adapter's run path behind fake
``mayavi`` / ``mayavi.mlab`` / ``tvtk.api`` / ``vtk`` modules whose
writer emits the retained real VTK text and whose screenshot writer
emits the retained real PNG bytes. The live test runs the adapter
against the real pinned Mayavi 4.9.0; it runs whenever the pinned
package is importable (the pinned isolated install) and skips (never
fails) when it is absent -- Mayavi is not an optional extra in
``pyproject.toml`` and is not locked in ``uv.lock``, so CI does not
install it.
"""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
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
from textlayout.solvers.mayavi_adapter import (
    BOX_AREA_UM2,
    BOX_BOUNDS_UM,
    BOX_BOUNDS_XYZ_UM,
    BOX_N_CELLS,
    BOX_N_POINTS,
    BOX_POINTS,
    BOX_TRIANGLES,
    BOX_VOLUME_UM3,
    COMPONENT_NAME,
    ENVISAGE_VERSION,
    GATE_MAX_REL_BOX_ERROR,
    GATE_MAX_REL_REREAD_ERROR,
    MAYAVI_ENV_VAR,
    MAYAVI_PIN,
    MAYAVI_SDIST_SHA256,
    MAYAVI_TARBALL_SHA256,
    MAYAVI_VERSION,
    MAYAVI_WHEEL_SHA256,
    NUMPY_VERSION,
    PNG_FILE,
    PNG_HEIGHT,
    PNG_WIDTH,
    PYFACE_VERSION,
    TRAITS_VERSION,
    TRAITSUI_VERSION,
    VTK_FILE,
    VTK_WHEEL_SHA256,
    MayaviAdapter,
    MayaviInput,
    assess_mayavi_run,
    default_input,
    discover_mayavi,
    gate_results,
    mayavi_available,
    mayavi_version,
    mesh_area_um2,
    mesh_bounds_um,
    mesh_sha,
    mesh_volume_um3,
    parse_png_ihdr,
    parse_vtk_polydata_ascii,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-05-035141"
RETAINED_RUN = EVIDENCE_DIR / "mayavi_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "mayavi_smoke_input.json"
RETAINED_VTK = EVIDENCE_DIR / "MayaviProbe.vtk"
RETAINED_PNG = EVIDENCE_DIR / "MayaviProbe.png"

REAL_VTK_SHA256 = "d19ca15ad9c2c9bde73feeefd40a74c8f5ff06151a5ca94eb46c10736b57666e"
REAL_PNG_SHA256 = "ddcc72b179dc3d9d907b24748a64d24ae6cf23f1bca52fa45bf69fa6ad6dd125"
REAL_MESH_SHA256 = "d1ac795830612e3ef1ad8967bc0e2cbeca3a7cab12ef4ad88261241f068d26d4"

#: The retained mesh's points and triangles, in file order.
EXPECTED_POINTS = list(BOX_POINTS)
EXPECTED_TRIANGLES = list(BOX_TRIANGLES)

#: Classic-form POLYDATA tetrahedron: (0,0,0), (60,0,0), (0,50,0), (0,0,10).
#: Volume |det|/6 = 5000.0 um^3; faces 1500 + 300 + 250 + 1550 = 3600.0 um^2.
TETRA_VTK_TEXT = (
    "# vtk DataFile Version 5.1\n"
    "vtk output\n"
    "ASCII\n"
    "DATASET POLYDATA\n"
    "POINTS 4 double\n"
    "0 0 0 60 0 0 0 50 0 0 0 10\n"
    "POLYGONS 4 16\n"
    "3 0 2 1 3 0 1 3 3 0 3 2 3 1 2 3\n"
)

#: Minimal 1x1 RGB PNG header (magic + IHDR + IEND), for parser tests.
_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\x0dIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00"
    b"\x90wS\xde\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _neutralize_mayavi_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient Mayavi discovery surface for hermetic tests.

    Mayavi is discovered from ``TEXTLAYOUT_MAYAVI`` and from the
    importable ``mayavi`` module. Both are neutralized here; the
    hermetic tests below must not depend on a Mayavi install that
    happens to be installed on the machine running the suite.
    ``sys.modules["mayavi"] = None`` makes ``find_spec`` raise
    ``ModuleNotFoundError``, which discovery reports as absent.
    """

    monkeypatch.delenv(MAYAVI_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "mayavi", None)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``MayaviAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="MayaviProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Fake Mayavi stack (C4, deterministic, no real Mayavi) -------------------


class _FakeArray:
    """An object exposing ``to_array()`` like a TVTK data array."""

    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def to_array(self) -> list[Any]:
        return [
            list(row) if isinstance(row, (list, tuple)) else row for row in self._rows
        ]


class _FakeDataset:
    """A TVTK PolyData with the predeclared probe points and triangles."""

    def __init__(
        self,
        points: list[list[float]],
        triangles: list[list[int]],
    ) -> None:
        self.points = _FakeArray(points)
        flat: list[int] = []
        for tri in triangles:
            flat.extend([3, tri[0], tri[1], tri[2]])
        self.polys = _FakeArray(flat)


def _fake_box_dataset(*, wrong: bool = False) -> _FakeDataset:
    points = [[float(v) for v in p] for p in BOX_POINTS]
    if wrong:
        # Halve the box in x: volume 15000.0 um^3, not 30000.0.
        points[1][0] = 30.0
        points[3][0] = 30.0
        points[5][0] = 30.0
        points[7][0] = 30.0
    return _FakeDataset(points, [list(t) for t in BOX_TRIANGLES])


class _FakeMlabSource:
    def __init__(self, dataset: _FakeDataset) -> None:
        self.dataset = dataset


class _FakeSurface:
    def __init__(self, dataset: _FakeDataset) -> None:
        self.mlab_source = _FakeMlabSource(dataset)


class _FakeOptions:
    offscreen: bool = False


class _FakeWriter:
    """A vtkPolyDataWriter that emits the retained real VTK text."""

    def __init__(self) -> None:
        self._file_name: str | None = None

    def SetFileName(self, name: str) -> None:
        self._file_name = name

    def SetInputData(self, data: Any) -> None:
        _ = data

    def SetFileTypeToASCII(self) -> None:
        pass

    def Write(self) -> None:
        assert self._file_name is not None
        Path(self._file_name).write_text(
            RETAINED_VTK.read_text(encoding="utf-8"), encoding="utf-8"
        )


class _FakeReader:
    """A vtkPolyDataReader that returns the predeclared box dataset."""

    def __init__(self, *, wrong: bool = False) -> None:
        self._wrong = wrong

    def SetFileName(self, name: str) -> None:
        _ = name

    def Update(self) -> None:
        pass

    def GetOutput(self) -> _FakeDataset:
        return _fake_box_dataset(wrong=self._wrong)


def _install_fake_mayavi(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, wrong: bool = False
) -> dict[str, types.ModuleType]:
    """Install fake ``mayavi`` / ``mayavi.mlab`` / ``tvtk.api`` / ``vtk`` modules.

    The fakes mirror the real 4.9.0 semantics the adapter depends on:
    ``mlab.triangular_mesh`` builds a surface whose
    ``mlab_source.dataset`` is the probe box; the VTK writer emits the
    retained real ASCII POLYDATA text; the VTK reader returns the
    predeclared box mesh (or the halved box when ``wrong``);
    ``mlab.savefig`` emits the retained real PNG bytes. The fake
    reports the pinned Mayavi 4.9.0 version.
    """

    pkg_dir = tmp_path / "mayavi"
    pkg_dir.mkdir(exist_ok=True)
    pkg_init = pkg_dir / "__init__.py"
    pkg_init.write_text('"""Fake mayavi package."""\n', encoding="utf-8")
    # The adapter inserts the discovered location on sys.path; keep
    # that mutation test-local by snapshotting the list for
    # monkeypatch to restore. Without this, the on-disk stub package
    # (docstring only) would shadow the real Mayavi in later tests --
    # including the live test, which must run the real 4.9.0.
    monkeypatch.setattr(sys, "path", list(sys.path))

    fake = types.ModuleType("mayavi")
    fake.__version__ = "4.9.0"
    fake.__spec__ = importlib.machinery.ModuleSpec(
        "mayavi", loader=None, origin=str(pkg_init)
    )
    fake.__path__ = [str(pkg_dir)]

    fake_mlab = types.ModuleType("mayavi.mlab")
    fake_mlab.options = _FakeOptions()

    def _triangular_mesh(*args: Any, **kwargs: Any) -> _FakeSurface:
        _ = (args, kwargs)
        return _FakeSurface(_fake_box_dataset(wrong=wrong))

    def _savefig(filename: Any, size: Any = None) -> None:
        _ = size
        Path(filename).write_bytes(RETAINED_PNG.read_bytes())

    def _close(*args: Any, **kwargs: Any) -> None:
        _ = (args, kwargs)

    fake_mlab.triangular_mesh = _triangular_mesh
    fake_mlab.savefig = _savefig
    fake_mlab.close = _close

    fake_tvtk = types.ModuleType("tvtk")
    fake_tvtk_api = types.ModuleType("tvtk.api")

    class _FakeTvtk:
        @staticmethod
        def to_vtk(dataset: Any) -> Any:
            return dataset

        @staticmethod
        def to_tvtk(dataset: Any) -> Any:
            return dataset

    fake_tvtk_api.tvtk = _FakeTvtk()

    fake_vtk = types.ModuleType("vtk")
    fake_vtk.vtkPolyDataWriter = _FakeWriter
    fake_vtk.vtkPolyDataReader = lambda: _FakeReader(wrong=wrong)  # noqa: E731

    monkeypatch.setitem(sys.modules, "mayavi", fake)
    monkeypatch.setitem(sys.modules, "mayavi.mlab", fake_mlab)
    monkeypatch.setitem(sys.modules, "tvtk", fake_tvtk)
    monkeypatch.setitem(sys.modules, "tvtk.api", fake_tvtk_api)
    monkeypatch.setitem(sys.modules, "vtk", fake_vtk)
    return {
        "mayavi": fake,
        "mayavi.mlab": fake_mlab,
        "tvtk": fake_tvtk,
        "tvtk.api": fake_tvtk_api,
        "vtk": fake_vtk,
    }


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_mayavi_is_a_python_only_probe() -> None:
    spec = load_probe_specs()[93]
    assert spec.modules == ("mayavi",)
    assert spec.executables == ()
    assert spec.env_var is None
    assert spec.kind == "python"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 93)
    spec = ToolProbeSpec(target_id=93, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(MAYAVI_ENV_VAR, raising=False)
    _install_fake_mayavi(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 93)
    probe = probe_target(target, load_probe_specs()[93], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None and probe.path.endswith("__init__.py")


# --- Adapter shape and absent-module honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = MayaviAdapter()
    assert adapter.name == "mayavi"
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


def test_absent_mayavi_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mayavi_discovery(monkeypatch)
    assert discover_mayavi() is None
    assert mayavi_version() is None
    assert mayavi_available() is False
    adapter = MayaviAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "mayavi"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "mayavi_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_mayavi_version"] == MAYAVI_VERSION
    assert evidence["wheel_sha256"] == MAYAVI_WHEEL_SHA256
    assert evidence["source_pin"] == MAYAVI_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mayavi_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = MayaviAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mayavi_discovery(monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="mayavi", readiness_level=2, reason="no dir"
    )
    result = MayaviAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


def test_execute_with_failing_writer_is_failed_not_a_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A VTK writer that raises must fail gracefully, not crash."""

    monkeypatch.delenv(MAYAVI_ENV_VAR, raising=False)
    fakes = _install_fake_mayavi(monkeypatch, tmp_path)
    writer_cls = fakes["vtk"].vtkPolyDataWriter

    def _write_raises(self: Any) -> None:
        raise RuntimeError("fake writer exploded")

    monkeypatch.setattr(writer_cls, "Write", _write_raises)
    adapter = MayaviAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "mayavi visualization probe failed" in result.reason
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


# --- Exact mesh reference (C5, no Mayavi needed) -----------------------------


def test_exact_reference_matches_predeclared_values() -> None:
    assert BOX_POINTS == (
        (0.0, 0.0, 0.0),
        (60.0, 0.0, 0.0),
        (0.0, 50.0, 0.0),
        (60.0, 50.0, 0.0),
        (0.0, 0.0, 10.0),
        (60.0, 0.0, 10.0),
        (0.0, 50.0, 10.0),
        (60.0, 50.0, 10.0),
    )
    assert BOX_TRIANGLES == (
        (0, 2, 1),
        (1, 2, 3),
        (4, 5, 6),
        (5, 7, 6),
        (0, 1, 4),
        (1, 5, 4),
        (2, 6, 3),
        (3, 6, 7),
        (0, 4, 2),
        (2, 4, 6),
        (1, 3, 5),
        (3, 7, 5),
    )
    assert BOX_VOLUME_UM3 == 30000.0
    assert BOX_AREA_UM2 == 8200.0
    assert BOX_BOUNDS_UM == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
    assert BOX_BOUNDS_XYZ_UM == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
    assert BOX_N_POINTS == 8
    assert BOX_N_CELLS == 12
    assert MAYAVI_WHEEL_SHA256 == (
        "8de928cc7714d452aae4eac03e1246fb75d1ee1ec17fd51aa643fcfd521f016b"
    )
    assert MAYAVI_SDIST_SHA256 == (
        "d12cfb362a658b0d99f088184abb6dca805d8accc437bd5e8131c221987783de"
    )
    assert MAYAVI_TARBALL_SHA256 == (
        "65403a4554df960b6751856a1ac39b247032573bc2454af219f97dd485254635"
    )
    assert VTK_WHEEL_SHA256 == (
        "2a68d4c3fe9bc710cb27f59f32a1ed3aba6e1993a1f35fa9b8e0096f3e7c48b5"
    )
    points: list[tuple[float, float, float]] = [tuple(p) for p in EXPECTED_POINTS]
    triangles: list[tuple[int, int, int]] = [tuple(t) for t in EXPECTED_TRIANGLES]
    assert mesh_volume_um3(points, triangles) == BOX_VOLUME_UM3
    assert mesh_area_um2(points, triangles) == BOX_AREA_UM2
    assert mesh_bounds_um(points) == BOX_BOUNDS_XYZ_UM
    assert mesh_sha(points, triangles) == REAL_MESH_SHA256


def test_retained_input_parses_as_default_input() -> None:
    assert RETAINED_INPUT.is_file()
    parsed = MayaviInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert parsed == default_input()
    assert parsed.mayavi_version == MAYAVI_VERSION
    assert parsed.wheel_sha256 == MAYAVI_WHEEL_SHA256
    assert parsed.git_pin == MAYAVI_PIN
    assert parsed.component_name == COMPONENT_NAME
    assert parsed.vtk_file == VTK_FILE
    assert parsed.png_file == PNG_FILE
    assert parsed.png_width == PNG_WIDTH
    assert parsed.png_height == PNG_HEIGHT


# --- Strict parsing of the retained real files (C4/C5) -----------------------


def test_vtk_parser_reads_retained_vtk() -> None:
    assert RETAINED_VTK.is_file()
    assert hashlib.sha256(RETAINED_VTK.read_bytes()).hexdigest() == REAL_VTK_SHA256
    assert RETAINED_VTK.stat().st_size == 395
    parsed = parse_vtk_polydata_ascii(RETAINED_VTK.read_text(encoding="utf-8"))
    assert [tuple(p) for p in parsed["points"]] == EXPECTED_POINTS
    assert [tuple(t) for t in parsed["triangles"]] == EXPECTED_TRIANGLES
    assert mesh_volume_um3(parsed["points"], parsed["triangles"]) == BOX_VOLUME_UM3
    assert mesh_area_um2(parsed["points"], parsed["triangles"]) == BOX_AREA_UM2
    assert mesh_bounds_um(parsed["points"]) == BOX_BOUNDS_XYZ_UM
    assert mesh_sha(parsed["points"], parsed["triangles"]) == REAL_MESH_SHA256


def test_vtk_parser_reads_classic_form_tetrahedron() -> None:
    parsed = parse_vtk_polydata_ascii(TETRA_VTK_TEXT)
    assert len(parsed["points"]) == 4
    assert len(parsed["triangles"]) == 4
    assert mesh_volume_um3(parsed["points"], parsed["triangles"]) == pytest.approx(
        5000.0, rel=1e-12
    )
    assert mesh_area_um2(parsed["points"], parsed["triangles"]) == pytest.approx(
        3600.0, rel=1e-12
    )


def test_vtk_parser_rejects_binary() -> None:
    with pytest.raises(ValueError, match="not ASCII"):
        parse_vtk_polydata_ascii(
            "# vtk DataFile Version 5.1\ntitle\nBINARY\nDATASET POLYDATA\n"
        )


def test_vtk_parser_rejects_unstructured_grid() -> None:
    with pytest.raises(ValueError, match="not POLYDATA"):
        parse_vtk_polydata_ascii(
            "# vtk DataFile Version 5.1\ntitle\nASCII\nDATASET UNSTRUCTURED_GRID\n"
        )


def test_vtk_parser_rejects_non_triangle() -> None:
    text = TETRA_VTK_TEXT.replace("3 0 2 1", "4 0 2 1 3", 1).replace(
        "POLYGONS 4 16", "POLYGONS 4 17"
    )
    with pytest.raises(ValueError, match="4-gon"):
        parse_vtk_polydata_ascii(text)


def test_vtk_parser_rejects_out_of_range_index() -> None:
    text = TETRA_VTK_TEXT.replace("3 0 2 1", "3 0 2 9", 1)
    with pytest.raises(ValueError, match="out of range"):
        parse_vtk_polydata_ascii(text)


def test_vtk_parser_rejects_truncated_points() -> None:
    text = TETRA_VTK_TEXT.replace("0 0 0 60 0 0 0 50 0 0 0 10", "0 0 0 60 0 0")
    with pytest.raises(ValueError):
        parse_vtk_polydata_ascii(text)


def test_vtk_parser_rejects_bad_offsets() -> None:
    text = RETAINED_VTK.read_text(encoding="utf-8").replace(
        "27 30 33 36", "27 30 29 36", 1
    )
    with pytest.raises(ValueError, match="strictly increasing"):
        parse_vtk_polydata_ascii(text)


def test_png_parser_reads_retained_png() -> None:
    assert RETAINED_PNG.is_file()
    assert hashlib.sha256(RETAINED_PNG.read_bytes()).hexdigest() == REAL_PNG_SHA256
    assert RETAINED_PNG.stat().st_size == 6559
    header = parse_png_ihdr(RETAINED_PNG.read_bytes())
    assert header["width"] == PNG_WIDTH
    assert header["height"] == PNG_HEIGHT
    assert header["bit_depth"] == 8
    assert header["color_type"] == 2


def test_png_parser_reads_tiny_png() -> None:
    header = parse_png_ihdr(_TINY_PNG)
    assert header == {"width": 1, "height": 1, "bit_depth": 8, "color_type": 2}


def test_png_parser_rejects_garbage() -> None:
    with pytest.raises(ValueError, match="magic"):
        parse_png_ihdr(b"this is not a png file, it is just text........")


def test_png_parser_rejects_short() -> None:
    with pytest.raises(ValueError, match="too short"):
        parse_png_ihdr(b"\x89PNG\r\n\x1a\n")


def test_png_parser_rejects_non_ihdr_first_chunk() -> None:
    bad = bytearray(_TINY_PNG)
    bad[12:16] = b"IDAT"
    with pytest.raises(ValueError, match="not IHDR"):
        parse_png_ihdr(bytes(bad))


# --- Gates -------------------------------------------------------------------


def test_gate_results_match_real_run() -> None:
    run = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    gates = gate_results(
        mayavi_version=run["mayavi_version"],
        mayavi_volume_um3=run["mayavi"]["volume_um3"],
        mayavi_area_um2=run["mayavi"]["area_um2"],
        mayavi_bounds_um=tuple(run["mayavi"]["bounds_um"]),
        mayavi_n_points=run["mayavi"]["n_points"],
        mayavi_n_cells=run["mayavi"]["n_cells"],
        tvtk_volume_um3=run["tvtk"]["volume_um3"],
        tvtk_area_um2=run["tvtk"]["area_um2"],
        tvtk_bounds_um=tuple(run["tvtk"]["bounds_um"]),
        tvtk_n_points=run["tvtk"]["n_points"],
        tvtk_n_cells=run["tvtk"]["n_cells"],
        reread_vtk_volume_um3=run["results"]["reread_vtk_volume_um3"],
        reread_vtk_area_um2=run["results"]["reread_vtk_area_um2"],
        reread_vtk_bounds_um=tuple(run["results"]["reread_vtk_bounds_um"]),
        reread_vtk_n_points=run["results"]["reread_vtk_n_points"],
        reread_vtk_n_cells=run["results"]["reread_vtk_n_cells"],
        png_width=run["png"]["width"],
        png_height=run["png"]["height"],
        png_bytes=run["png"]["bytes"],
    )
    assert len(gates) == 22
    assert all(gates.values())
    assert gates == run["gate_results"]


# --- Fake-module execution (C4, deterministic, no real Mayavi) --------------


def test_fake_mayavi_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(MAYAVI_ENV_VAR, raising=False)
    _install_fake_mayavi(monkeypatch, tmp_path)
    assert mayavi_available() is True
    assert mayavi_version() == MAYAVI_VERSION
    assert discover_mayavi() is not None
    adapter = MayaviAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["mayavi_volume_um3"] == BOX_VOLUME_UM3
    assert result.extracted_quantities["mayavi_area_um2"] == BOX_AREA_UM2
    assert result.extracted_quantities["mayavi_bounds_um"] == [
        0.0,
        60.0,
        0.0,
        50.0,
        0.0,
        10.0,
    ]
    assert result.extracted_quantities["mayavi_n_points"] == BOX_N_POINTS
    assert result.extracted_quantities["mayavi_n_cells"] == BOX_N_CELLS
    assert result.extracted_quantities["tvtk_volume_um3"] == BOX_VOLUME_UM3
    assert result.extracted_quantities["tvtk_area_um2"] == BOX_AREA_UM2
    assert result.extracted_quantities["reread_vtk_volume_um3"] == BOX_VOLUME_UM3
    assert result.extracted_quantities["reread_vtk_area_um2"] == BOX_AREA_UM2
    assert result.extracted_quantities["png_width"] == PNG_WIDTH
    assert result.extracted_quantities["png_height"] == PNG_HEIGHT
    assert result.extracted_quantities["png_bytes"] == 6559
    assert result.extracted_quantities["png_sha256"] == REAL_PNG_SHA256
    assert result.extracted_quantities["rel_mayavi_volume_error"] == 0.0
    assert result.extracted_quantities["rel_reread_vtk_volume_error"] == 0.0
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_mayavi_version"] == MAYAVI_VERSION
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.mayavi_volume_um3 == BOX_VOLUME_UM3
    assert assessment.mayavi_area_um2 == BOX_AREA_UM2
    assert assessment.mayavi_n_points == BOX_N_POINTS
    assert assessment.mayavi_n_cells == BOX_N_CELLS
    assert assessment.reread_vtk_volume_um3 == BOX_VOLUME_UM3
    assert assessment.png_width == PNG_WIDTH
    assert assessment.png_height == PNG_HEIGHT
    assert assessment.png_bytes == 6559
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    # A second build in the same process works: the fake has no
    # global-state guard, and the adapter builds fresh objects per run.
    prepared2 = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run-2")
    result2 = adapter.execute(prepared2)
    assert result2.status == "executed"
    assert result2.extracted_quantities["all_gates_pass"] is True


def test_fake_mayavi_wrong_volume_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(MAYAVI_ENV_VAR, raising=False)
    _install_fake_mayavi(monkeypatch, tmp_path, wrong=True)
    adapter = MayaviAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.extracted_quantities["mayavi_volume_um3"] == pytest.approx(
        15000.0, rel=1e-12
    )
    assert result.readiness_level == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = MayaviAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.mayavi_volume_um3 == BOX_VOLUME_UM3
    assert assessment.mayavi_area_um2 == BOX_AREA_UM2
    assert assessment.mayavi_bounds_um == BOX_BOUNDS_XYZ_UM
    assert assessment.mayavi_n_points == BOX_N_POINTS
    assert assessment.mayavi_n_cells == BOX_N_CELLS
    assert assessment.tvtk_volume_um3 == BOX_VOLUME_UM3
    assert assessment.tvtk_area_um2 == BOX_AREA_UM2
    assert assessment.tvtk_bounds_um == BOX_BOUNDS_XYZ_UM
    assert assessment.reread_vtk_volume_um3 == BOX_VOLUME_UM3
    assert assessment.reread_vtk_area_um2 == BOX_AREA_UM2
    assert assessment.reread_vtk_bounds_um == BOX_BOUNDS_XYZ_UM
    assert assessment.png_width == PNG_WIDTH
    assert assessment.png_height == PNG_HEIGHT
    assert assessment.png_bytes == 6559
    assert assessment.rel_mayavi_volume_error == 0.0
    assert assessment.rel_mayavi_area_error == 0.0
    assert assessment.rel_tvtk_volume_error == 0.0
    assert assessment.rel_tvtk_area_error == 0.0
    assert assessment.rel_reread_vtk_volume_error == 0.0
    assert assessment.rel_reread_vtk_area_error == 0.0
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_files_match_run_record() -> None:
    run = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert run["mayavi_version"] == MAYAVI_VERSION
    assert run["vtk_version"] == "9.7.2"
    assert run["numpy_version"] == NUMPY_VERSION
    assert run["traits_version"] == TRAITS_VERSION
    assert run["traitsui_version"] == TRAITSUI_VERSION
    assert run["pyface_version"] == PYFACE_VERSION
    assert run["envisage_version"] == ENVISAGE_VERSION
    assert run["wheel_sha256"] == MAYAVI_WHEEL_SHA256
    assert run["vtk_wheel_sha256"] == VTK_WHEEL_SHA256
    assert run["git_pin"] == MAYAVI_PIN
    assert run["vtk_sha256"] == REAL_VTK_SHA256
    assert run["vtk_bytes"] == RETAINED_VTK.stat().st_size
    assert run["png_sha256"] == REAL_PNG_SHA256
    assert run["png_bytes"] == RETAINED_PNG.stat().st_size
    assert run["mesh_sha256"] == REAL_MESH_SHA256
    assert run["input_file_hashes"]["mayavi_smoke_input.json"] == (
        hashlib.sha256(RETAINED_INPUT.read_bytes()).hexdigest()
    )
    assert run["output_file_hashes"][VTK_FILE] == REAL_VTK_SHA256
    assert run["output_file_hashes"][PNG_FILE] == REAL_PNG_SHA256
    parsed = parse_vtk_polydata_ascii(RETAINED_VTK.read_text(encoding="utf-8"))
    assert mesh_volume_um3(parsed["points"], parsed["triangles"]) == pytest.approx(
        run["results"]["reread_vtk_volume_um3"], rel=1e-12
    )
    assert mesh_area_um2(parsed["points"], parsed["triangles"]) == pytest.approx(
        run["results"]["reread_vtk_area_um2"], rel=1e-12
    )
    assert mesh_bounds_um(parsed["points"]) == tuple(
        run["results"]["reread_vtk_bounds_um"]
    )
    assert mesh_sha(parsed["points"], parsed["triangles"]) == run["mesh_sha256"]
    header = parse_png_ihdr(RETAINED_PNG.read_bytes())
    assert header["width"] == run["png"]["width"]
    assert header["height"] == run["png"]["height"]
    assert hashlib.sha256(RETAINED_PNG.read_bytes()).hexdigest() == run["png_sha256"]


def test_assess_rejects_tampered_gate_flag() -> None:
    run = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    run["mesh"]["points"][0] = [99999.0, 50000.0, 0.0]
    run["all_gates_pass"] = True
    assert assess_mayavi_run(run).all_gates_pass is False


def test_assess_rejects_tampered_recorded_volume() -> None:
    run = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    run["mayavi"]["volume_um3"] = 1.0
    run["all_gates_pass"] = True
    assert assess_mayavi_run(run).all_gates_pass is False


def test_assess_rejects_tampered_reread_volume() -> None:
    run = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    run["results"]["reread_vtk_volume_um3"] = 1.0
    run["all_gates_pass"] = True
    assert assess_mayavi_run(run).all_gates_pass is False


def test_assess_rejects_tampered_mesh() -> None:
    run = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    run["mesh"]["points"][0] = [99999.0, 50000.0, 0.0]
    run["all_gates_pass"] = True
    assert assess_mayavi_run(run).all_gates_pass is False


def test_assess_rejects_tampered_png_width() -> None:
    run = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    run["png"]["width"] = 320
    run["all_gates_pass"] = True
    assert assess_mayavi_run(run).all_gates_pass is False


# --- Live execution (C4, real Mayavi 4.9.0 when present) ----------------------


def test_live_mayavi_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned Mayavi 4.9.0.

    Mayavi is not an optional extra in ``pyproject.toml`` and is not
    locked in ``uv.lock``, so this runs wherever the pinned isolated
    install is present and skips (never fails) when Mayavi is absent
    -- including CI.
    """

    if not mayavi_available():
        pytest.skip("pinned Mayavi 4.9.0 not importable")
    adapter = MayaviAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["mayavi_volume_um3"] == pytest.approx(
        BOX_VOLUME_UM3, rel=GATE_MAX_REL_BOX_ERROR
    )
    assert result.extracted_quantities["tvtk_volume_um3"] == pytest.approx(
        BOX_VOLUME_UM3, rel=GATE_MAX_REL_BOX_ERROR
    )
    assert result.extracted_quantities["reread_vtk_volume_um3"] == pytest.approx(
        BOX_VOLUME_UM3, rel=GATE_MAX_REL_REREAD_ERROR
    )
    assert result.extracted_quantities["png_width"] == PNG_WIDTH
    assert result.extracted_quantities["png_height"] == PNG_HEIGHT
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "live-run")
    assert assessment.all_gates_pass is True


def test_live_mayavi_rejects_truncated_and_garbage_vtk(
    tmp_path: Path,
) -> None:
    """The TVTK re-read rejects truncated and garbage files.

    The VTK reader never raises on a bad file: a truncated file
    re-reads as 8 points / 0 cells and a garbage file as 0 points /
    0 cells, so the adapter's re-read raises ValueError for both.
    """

    if not mayavi_available():
        pytest.skip("pinned Mayavi 4.9.0 not importable")
    import importlib as _importlib

    from textlayout.solvers.mayavi_adapter import _read_tvtk_mesh

    vtk_module = _importlib.import_module("vtk")
    tvtk_api = _importlib.import_module("tvtk.api")
    vtk_bytes = RETAINED_VTK.read_bytes()
    trunc_path = tmp_path / "trunc.vtk"
    trunc_path.write_bytes(vtk_bytes[: len(vtk_bytes) // 2])
    with pytest.raises(ValueError, match="no cells"):
        _read_tvtk_mesh(vtk_module, tvtk_api, trunc_path)
    garbage_path = tmp_path / "garbage.vtk"
    garbage_path.write_bytes(b"this is not a vtk file\n")
    with pytest.raises(ValueError, match="no points"):
        _read_tvtk_mesh(vtk_module, tvtk_api, garbage_path)


# --- P1: verify/to_evidence must not trust the cached flag --------------------


def _fake_execute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[MayaviAdapter, Any]:
    """Run the fake-module probe once and return (adapter, executed result)."""

    monkeypatch.delenv(MAYAVI_ENV_VAR, raising=False)
    _install_fake_mayavi(monkeypatch, tmp_path)
    adapter = MayaviAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    return adapter, result


def _tampered_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[MayaviAdapter, Any]:
    """An executed result whose run record / VTK / PNG still verify."""

    adapter, result = _fake_execute(tmp_path, monkeypatch)
    assert adapter.verify(result) is True
    return adapter, result


def test_verify_rejects_deleted_vtk_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _tampered_result(tmp_path, monkeypatch)
    Path(result.artifacts["vtk"]).unlink()
    assert adapter.verify(result) is False


def test_verify_rejects_deleted_png_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _tampered_result(tmp_path, monkeypatch)
    Path(result.artifacts["png"]).unlink()
    assert adapter.verify(result) is False


def test_verify_rejects_deleted_run_record_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _tampered_result(tmp_path, monkeypatch)
    Path(result.artifacts["run"]).unlink()
    assert adapter.verify(result) is False


def test_verify_rejects_tampered_volume_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _tampered_result(tmp_path, monkeypatch)
    result.extracted_quantities["mayavi_volume_um3"] = 1.0
    assert adapter.verify(result) is False


def test_verify_rejects_nonfinite_volume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _tampered_result(tmp_path, monkeypatch)
    result.extracted_quantities["mayavi_volume_um3"] = float("inf")
    assert adapter.verify(result) is False


def test_verify_rejects_tampered_bounds_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _tampered_result(tmp_path, monkeypatch)
    result.extracted_quantities["mayavi_bounds_um"] = [0.0, 1.0, 0.0, 50.0, 0.0, 10.0]
    assert adapter.verify(result) is False


def test_verify_rejects_tampered_counts_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _tampered_result(tmp_path, monkeypatch)
    result.extracted_quantities["mayavi_n_points"] = 7
    assert adapter.verify(result) is False


def test_verify_rejects_replaced_vtk_content_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _tampered_result(tmp_path, monkeypatch)
    Path(result.artifacts["vtk"]).write_text(TETRA_VTK_TEXT, encoding="utf-8")
    assert adapter.verify(result) is False


def test_verify_rejects_garbage_vtk_content_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _tampered_result(tmp_path, monkeypatch)
    Path(result.artifacts["vtk"]).write_text("not a vtk file\n", encoding="utf-8")
    assert adapter.verify(result) is False


def test_verify_rejects_replaced_png_content_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _tampered_result(tmp_path, monkeypatch)
    Path(result.artifacts["png"]).write_bytes(_TINY_PNG)
    assert adapter.verify(result) is False


def test_verify_rejects_tampered_run_record_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _tampered_result(tmp_path, monkeypatch)
    run_path = Path(result.artifacts["run"])
    record = json.loads(run_path.read_text(encoding="utf-8"))
    record["mesh"]["points"][0] = [99999.0, 50000.0, 0.0]
    run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    assert adapter.verify(result) is False


def test_verify_rejects_result_without_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _tampered_result(tmp_path, monkeypatch)
    result.artifacts.clear()
    assert adapter.verify(result) is False


def test_to_evidence_includes_validated_quantity_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _fake_execute(tmp_path, monkeypatch)
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    quantity = evidence["quantity_evidence"]
    assert quantity is not None
    assert quantity["status"] == "PHYSICS_VERIFIED"
    assert quantity["target_value"] == BOX_VOLUME_UM3
    assert quantity["extracted_value"] == BOX_VOLUME_UM3
    assert quantity["error_percent"] == 0.0
    assert quantity["output_files"] == [
        result.artifacts["run"],
        result.artifacts["vtk"],
        result.artifacts["png"],
    ]


# --- P2: discovery must select the installation that runs --------------------


def _clean_mayavi_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop any ambient/in-memory mayavi so discovery decides alone.

    The submodules go too: a cached ``mayavi.mlab`` from the real
    install would otherwise satisfy a later import from a different
    package.
    """

    for key in [
        name
        for name in sys.modules
        if name == "mayavi"
        or name.startswith("mayavi.")
        or name == "tvtk"
        or name.startswith("tvtk.")
        or name == "vtk"
    ]:
        monkeypatch.delitem(sys.modules, key, raising=False)
    monkeypatch.delenv(MAYAVI_ENV_VAR, raising=False)
    # The adapter inserts the discovered location on sys.path; keep that
    # mutation test-local by snapshotting the list for monkeypatch to restore.
    monkeypatch.setattr(sys, "path", list(sys.path))


def _write_minimal_isolated_install(tmp_path: Path) -> Path:
    """A minimal on-disk mayavi install (version only)."""

    root = tmp_path / "isolated"
    (root / "mayavi").mkdir(parents=True)
    (root / "mayavi" / "__init__.py").write_text(
        '"""Minimal isolated mayavi."""\n__version__ = "4.9.0"\n',
        encoding="utf-8",
    )
    return root


def test_discovered_isolated_install_is_used_for_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Absence portion: neutralise discovery (sys.modules holds None)
    # so an ambient Mayavi install in the suite interpreter cannot
    # satisfy these assertions -- that is precisely the
    # optional-dependency environment the live probe is meant for.
    _neutralize_mayavi_discovery(monkeypatch)
    assert mayavi_version() is None
    assert discover_mayavi() is None
    assert mayavi_available() is False
    # Presence portion: drop the neutralising entries and point at
    # the minimal on-disk install.
    monkeypatch.delitem(sys.modules, "mayavi", raising=False)
    root = _write_minimal_isolated_install(tmp_path)
    monkeypatch.setenv(MAYAVI_ENV_VAR, str(root))
    assert discover_mayavi() == str(root / "mayavi")
    assert mayavi_version() == "4.9.0"
    assert mayavi_available() is True


#: Self-contained fake mayavi stack, written to disk for the P2
#: execute test. Same predeclared probe numbers, same ASCII VTK text
#: and PNG bytes as the retained real files. Kept as source text
#: (rather than reusing the in-memory fake) because the point of the
#: test is a real on-disk package discovered through TEXTLAYOUT_MAYAVI.
#: ``__VTK_TEXT__`` / ``__PNG_BYTES__`` / ``__POINTS__`` /
#: ``__TRIANGLES__`` are replaced with ``repr()`` of the retained
#: files and the predeclared geometry.
_ISOLATED_MAYAVI_MLAB = '''
"""Isolated fake mayavi.mlab (P2 discovery test)."""

from pathlib import Path

PNG_BYTES = __PNG_BYTES__
POINTS = __POINTS__
TRIANGLES = __TRIANGLES__


class _Options:
    offscreen = False


options = _Options()


class _Array:
    def __init__(self, rows):
        self._rows = rows

    def to_array(self):
        return [
            list(row) if isinstance(row, (list, tuple)) else row
            for row in self._rows
        ]


class _Dataset:
    def __init__(self, points, triangles):
        self.points = _Array(points)
        flat = []
        for tri in triangles:
            flat.extend([3, tri[0], tri[1], tri[2]])
        self.polys = _Array(flat)


class _Source:
    def __init__(self, dataset):
        self.dataset = dataset


class _Surface:
    def __init__(self, dataset):
        self.mlab_source = _Source(dataset)


def triangular_mesh(xs, ys, zs, triangles, color=None):
    points = [[float(x), float(y), float(z)] for x, y, z in zip(xs, ys, zs)]
    return _Surface(_Dataset(points, [list(t) for t in triangles]))


def savefig(filename, size=None):
    Path(filename).write_bytes(PNG_BYTES)


def close(*args, **kwargs):
    pass
'''

_ISOLATED_TVTK_API = '''
"""Isolated fake tvtk.api (P2 discovery test)."""


class _Tvtk:
    @staticmethod
    def to_vtk(dataset):
        return dataset

    @staticmethod
    def to_tvtk(dataset):
        return dataset


tvtk = _Tvtk()
'''

_ISOLATED_VTK_INIT = '''
"""Isolated fake vtk (P2 discovery test)."""

from pathlib import Path

VTK_TEXT = __VTK_TEXT__
POINTS = __POINTS__
TRIANGLES = __TRIANGLES__


class _Array:
    def __init__(self, rows):
        self._rows = rows

    def to_array(self):
        return [
            list(row) if isinstance(row, (list, tuple)) else row
            for row in self._rows
        ]


class _Dataset:
    def __init__(self, points, triangles):
        self.points = _Array(points)
        flat = []
        for tri in triangles:
            flat.extend([3, tri[0], tri[1], tri[2]])
        self.polys = _Array(flat)


class vtkPolyDataWriter:
    def __init__(self):
        self._file_name = None

    def SetFileName(self, name):
        self._file_name = name

    def SetInputData(self, data):
        pass

    def SetFileTypeToASCII(self):
        pass

    def Write(self):
        Path(self._file_name).write_text(VTK_TEXT, encoding="utf-8")


class vtkPolyDataReader:
    def __init__(self):
        pass

    def SetFileName(self, name):
        pass

    def Update(self):
        pass

    def GetOutput(self):
        return _Dataset(
            [[float(v) for v in p] for p in POINTS],
            [list(t) for t in TRIANGLES],
        )
'''


def test_execute_uses_discovered_isolated_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clean_mayavi_modules(monkeypatch)
    root = tmp_path / "isolated"
    (root / "mayavi").mkdir(parents=True)
    (root / "mayavi" / "__init__.py").write_text(
        '"""Isolated fake mayavi."""\n__version__ = "4.9.0"\n',
        encoding="utf-8",
    )
    (root / "mayavi" / "mlab.py").write_text(
        _ISOLATED_MAYAVI_MLAB.replace("__PNG_BYTES__", repr(RETAINED_PNG.read_bytes()))
        .replace("__POINTS__", repr([list(p) for p in BOX_POINTS]))
        .replace("__TRIANGLES__", repr([list(t) for t in BOX_TRIANGLES])),
        encoding="utf-8",
    )
    (root / "tvtk").mkdir(parents=True)
    (root / "tvtk" / "__init__.py").write_text(
        '"""Isolated fake tvtk."""\n', encoding="utf-8"
    )
    (root / "tvtk" / "api.py").write_text(_ISOLATED_TVTK_API, encoding="utf-8")
    (root / "vtk").mkdir(parents=True)
    (root / "vtk" / "__init__.py").write_text(
        _ISOLATED_VTK_INIT.replace(
            "__VTK_TEXT__", repr(RETAINED_VTK.read_text(encoding="utf-8"))
        )
        .replace("__POINTS__", repr([list(p) for p in BOX_POINTS]))
        .replace("__TRIANGLES__", repr([list(t) for t in BOX_TRIANGLES])),
        encoding="utf-8",
    )
    monkeypatch.setenv(MAYAVI_ENV_VAR, str(root))
    try:
        adapter = MayaviAdapter()
        prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
        result = adapter.execute(prepared)
        assert result.status == "executed"
        assert result.extracted_quantities["all_gates_pass"] is True
        assert adapter.verify(result) is True
        assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
        # The module that ran is the isolated on-disk package.
        assert sys.modules["mayavi"].__file__ == str(root / "mayavi" / "__init__.py")
    finally:
        # The adapter imports the isolated packages into sys.modules;
        # drop them so later tests (and the live test) decide alone.
        for key in [
            name
            for name in sys.modules
            if name == "mayavi"
            or name.startswith("mayavi.")
            or name == "tvtk"
            or name.startswith("tvtk.")
            or name == "vtk"
        ]:
            sys.modules.pop(key, None)


def test_switching_installations_evicts_cached_submodules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Codex review round 1 on #092: deleting only ``mayavi`` left
    # ``mayavi.*`` cached, so the selected package's initializer
    # could reuse the previous installation's helpers while reporting
    # the selected package's version.
    _clean_mayavi_modules(monkeypatch)
    first = tmp_path / "first"
    (first / "mayavi").mkdir(parents=True)
    (first / "mayavi" / "__init__.py").write_text(
        '"""First mayavi."""\nfrom ._helpers import MARKER\n__version__ = "4.9.0"\n',
        encoding="utf-8",
    )
    (first / "mayavi" / "_helpers.py").write_text(
        '"""First helpers."""\nMARKER = "first"\n', encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(first))
    import mayavi  # noqa: PLC0415 - the import under test

    import mayavi._helpers  # noqa: F401,PLC0415 - populates the submodule cache

    assert mayavi._helpers.MARKER == "first"  # noqa: SLF001
    second = _write_minimal_isolated_install(tmp_path / "second")
    monkeypatch.setenv(MAYAVI_ENV_VAR, str(second))
    try:
        assert mayavi_version() == "4.9.0"
        assert sys.modules["mayavi"].__file__ == str(second / "mayavi" / "__init__.py")
        # The first installation's submodule must not survive the switch.
        assert "mayavi._helpers" not in sys.modules
    finally:
        for key in [
            name
            for name in sys.modules
            if name == "mayavi" or name.startswith("mayavi.")
        ]:
            sys.modules.pop(key, None)


def test_selected_installation_wins_sys_path_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Codex review on #093: inserting the selected parent only when
    # absent left the existing precedence unchanged, so with
    # installation A ahead of B on sys.path, mayavi_version(str(B))
    # imported A and reported the wrong version. The fix moves the
    # selected parent to the front.
    _clean_mayavi_modules(monkeypatch)
    older = tmp_path / "older"
    (older / "mayavi").mkdir(parents=True)
    (older / "mayavi" / "__init__.py").write_text(
        '"""Older mayavi."""\n__version__ = "4.8.0"\n', encoding="utf-8"
    )
    newer = tmp_path / "newer"
    (newer / "mayavi").mkdir(parents=True)
    (newer / "mayavi" / "__init__.py").write_text(
        '"""Newer mayavi."""\n__version__ = "4.9.0"\n', encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(newer))
    monkeypatch.syspath_prepend(str(older))
    try:
        assert mayavi_version(str(newer)) == "4.9.0"
        assert sys.modules["mayavi"].__file__ == str(newer / "mayavi" / "__init__.py")
        assert sys.path[0] == str(newer)
    finally:
        for key in [
            name
            for name in sys.modules
            if name == "mayavi" or name.startswith("mayavi.")
        ]:
            sys.modules.pop(key, None)
