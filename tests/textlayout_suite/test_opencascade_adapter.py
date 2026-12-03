"""opencascade typed adapter: absent-tool honesty, box + fuse execution, reference.

The deterministic tests run without pythonocc-core installed: they
exercise the missing-module path, the predeclared analytic truth,
the triangulation sums on canned triangles and the retained real
triangulation, and the adapter's run path behind a fake ``OCC``
module whose geometry mirrors the real 8.0.1.2 semantics (the fake
returns the retained run record's numbers and writes the retained
real BRep bytes). The live test runs the adapter against the real
pinned pythonocc-core 8.0.1.2; it runs whenever the pinned package
is importable and skips (never fails) when it is absent or a
different version (pythonocc-core is a conda-only install --
``pythonocc-core=8.0.1.2`` from conda-forge, not in any pyproject
extra or ``uv.lock`` -- so the live test skips in every CI test job,
which installs from the lockfile; the isolated install is verified
in ``docs/progress/evidence/2026-12-03-153722/``).
"""

from __future__ import annotations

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
from textlayout.solvers.opencascade_adapter import (
    BOX_A_EXTENTS_UM,
    BOX_A_ORIGIN_UM,
    BOX_B_EXTENTS_UM,
    BOX_B_ORIGIN_UM,
    BOX_C_EXTENTS_UM,
    BOX_C_ORIGIN_UM,
    BREP_FILE,
    COMPONENT_NAME,
    EXPECTED_BOX_AREA_UM2,
    EXPECTED_BOX_BOUNDS_UM,
    EXPECTED_BOX_CENTRE_UM,
    EXPECTED_BOX_VOLUME_UM3,
    EXPECTED_BREP_BYTES,
    EXPECTED_FACE_COUNT,
    EXPECTED_FUSED_AREA_UM2,
    EXPECTED_FUSED_BOUNDS_UM,
    EXPECTED_FUSED_CENTRE_UM,
    EXPECTED_FUSED_VOLUME_UM3,
    EXPECTED_TRIANGLE_COUNT,
    GATE_MAX_BOUNDS_ABS_ERROR_UM,
    GATE_MAX_CENTRE_ABS_ERROR_UM,
    GATE_MAX_REL_ERROR,
    MESH_ANGULAR_DEFLECTION,
    MESH_LINEAR_DEFLECTION_UM,
    OCC_ENV_VAR,
    OCCT_CONDA_BUILD,
    OCCT_PIN,
    OCCT_TAG,
    OCCT_VERSION,
    PYTHONOCC_CONDA_BUILD,
    PYTHONOCC_PIN,
    PYTHONOCC_TAG,
    PYTHONOCC_VERSION,
    OpenCascadeAdapter,
    OpenCascadeInput,
    assess_opencascade_run,
    default_input,
    discover_opencascade,
    gate_results,
    opencascade_available,
    opencascade_version,
    signed_tet_volume_um3,
    tri_area_um2,
    triangulation_area_um2,
    triangulation_bounds_um,
    triangulation_vertex_count,
    triangulation_volume_um3,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-03-153722"
RETAINED_RUN = EVIDENCE_DIR / "opencascade_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "opencascade_smoke_input.json"
RETAINED_BREP = EVIDENCE_DIR / "OpenCascadeProbe.brep"

REAL_BREP_SHA256 = (
    "870df95f514cb5dd54494e357b0a71eaa6bb40a0e1874fd29a4713edfe001014"
)
REAL_BREP_BYTES = 8433


def _neutralize_occ_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient OCC discovery surface for hermetic tests.

    OCC is discovered from ``TEXTLAYOUT_OPENCASCADE`` and from the
    importable ``OCC`` module. Both are neutralized here; the
    hermetic tests below must not depend on an OCC install that
    happens to be installed on the machine running the suite.
    ``sys.modules["OCC"] = None`` makes ``find_spec`` raise
    ``ModuleNotFoundError``, which discovery reports as absent.
    """

    monkeypatch.delenv(OCC_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "OCC", None)
    monkeypatch.setitem(sys.modules, "OCC.Core", None)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``OpenCascadeAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="OpenCascadeProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(value)


# --- Fake OCC module (C4, deterministic, no real pythonocc-core) -------------


def _install_fake_occ(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, wrong_scale: bool = False
) -> types.ModuleType:
    """Install a fake ``OCC`` package with real 8.0.1.2 probe semantics.

    The fake mirrors the real 8.0.1.2 API surface the adapter
    depends on: ``OCC.Core.VERSION`` is ``"8.0.1.2"``;
    ``BRepPrimAPI_MakeBox`` builds boxes from two ``gp_Pnt`` corners;
    ``BRepAlgoAPI_Fuse`` fuses two boxes (``Build``/``IsDone``/
    ``Shape``); ``brepgprop.VolumeProperties``/``SurfaceProperties``
    report the retained run record's GProp numbers (scaled x8/x4
    with ``wrong_scale``, while the written BRep file and the
    triangulation stay real, so the gates then fail on the
    API-vs-triangulation disagreement); ``brepbndlib.Add`` reports
    the retained bounds (with the OCCT ~1e-7 tolerance enlargement);
    ``BRepMesh_IncrementalMesh`` is a no-op; ``TopExp_Explorer``
    yields the retained record's 14 faces and ``BRep_Tool``
    returns their triangulations; ``breptools.Write`` emits the
    retained real BRep bytes and ``Read`` re-fills a shape with the
    fused geometry. The fake reports the pinned version.
    """

    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    scale = 2.0 if wrong_scale else 1.0
    occ_dir = tmp_path / "OCC"
    occ_dir.mkdir(exist_ok=True)
    occ_init = occ_dir / "__init__.py"
    occ_init.write_bytes(b"# fake OCC package")

    fake = types.ModuleType("OCC")
    fake.__file__ = str(occ_init)
    fake.__path__ = [str(occ_dir)]
    fake.__spec__ = importlib.machinery.ModuleSpec(
        "OCC", loader=None, origin=str(occ_init)
    )
    fake.__version__ = None

    core = types.ModuleType("OCC.Core")
    core.VERSION = "8.0.1.2"

    class _Pnt:
        def __init__(self, x: float, y: float, z: float) -> None:
            self._xyz = (float(x), float(y), float(z))

        def X(self) -> float:
            return self._xyz[0]

        def Y(self) -> float:
            return self._xyz[1]

        def Z(self) -> float:
            return self._xyz[2]

        def Transformed(self, _trsf: Any) -> _Pnt:
            return self

    class _Trsf:
        pass

    class _Location:
        def Transformation(self) -> _Trsf:
            return _Trsf()

    class _Shape:
        """A fake TopoDS shape carrying its analytic geometry."""

        def __init__(
            self,
            kind: str = "empty",
            origin: tuple[float, float, float] = (0.0, 0.0, 0.0),
            extents: tuple[float, float, float] = (0.0, 0.0, 0.0),
            fused: tuple[_Shape, _Shape] | None = None,
        ) -> None:
            self._kind = kind
            self._origin = origin
            self._extents = extents
            self._fused = fused
            self._round_tripped = False

        def _box_numbers(self) -> tuple[float, float, tuple[float, float, float]]:
            ox, oy, oz = self._origin
            dx, dy, dz = self._extents
            volume = dx * dy * dz
            area = 2.0 * (dx * dy + dx * dz + dy * dz)
            centre = (ox + dx / 2.0, oy + dy / 2.0, oz + dz / 2.0)
            return volume, area, centre

        def _fused_numbers(
            self,
        ) -> tuple[float, float, tuple[float, float, float]]:
            assert self._fused is not None
            v1, _a1, c1 = self._fused[0]._box_numbers()
            v2, _a2, c2 = self._fused[1]._box_numbers()
            # Intersection box of the two operand boxes.
            lo = tuple(
                max(a, b)
                for a, b in zip(self._fused[0]._origin, self._fused[1]._origin)
            )
            hi = tuple(
                min(a + d, b + e)
                for (a, d), (b, e) in zip(
                    zip(self._fused[0]._origin, self._fused[0]._extents),
                    zip(self._fused[1]._origin, self._fused[1]._extents),
                )
            )
            dims = tuple(max(0.0, h - low) for low, h in zip(lo, hi))
            vi = dims[0] * dims[1] * dims[2]
            ci = tuple(low + d / 2.0 for low, d in zip(lo, dims))
            volume = v1 + v2 - vi
            centre = tuple(
                (v1 * x1 + v2 * x2 - vi * xi) / volume
                for x1, x2, xi in zip(c1, c2, ci)
            )
            # The union of these two boxes is itself a box.
            ulo = tuple(
                min(a, b)
                for a, b in zip(self._fused[0]._origin, self._fused[1]._origin)
            )
            uhi = tuple(
                max(a + d, b + e)
                for (a, d), (b, e) in zip(
                    zip(self._fused[0]._origin, self._fused[0]._extents),
                    zip(self._fused[1]._origin, self._fused[1]._extents),
                )
            )
            ud = tuple(h - low for low, h in zip(ulo, uhi))
            area = 2.0 * (ud[0] * ud[1] + ud[0] * ud[2] + ud[1] * ud[2])
            return volume, area, centre

        def numbers(self) -> tuple[float, float, tuple[float, float, float]]:
            if self._kind == "box":
                return self._box_numbers()
            if self._kind == "fused":
                return self._fused_numbers()
            raise ValueError(f"fake shape {self._kind!r} has no numbers")

        def bounds(self) -> tuple[float, float, float, float, float, float]:
            if self._kind == "box":
                ox, oy, oz = self._origin
                dx, dy, dz = self._extents
                lo = (ox, oy, oz)
                hi = (ox + dx, oy + dy, oz + dz)
            elif self._kind == "fused":
                ulo = tuple(
                    min(a, b)
                    for a, b in zip(
                        self._fused[0]._origin, self._fused[1]._origin
                    )
                )
                uhi = tuple(
                    max(a + d, b + e)
                    for (a, d), (b, e) in zip(
                        zip(self._fused[0]._origin, self._fused[0]._extents),
                        zip(self._fused[1]._origin, self._fused[1]._extents),
                    )
                )
                lo, hi = ulo, uhi
            else:
                raise ValueError(f"fake shape {self._kind!r} has no bounds")
            # Mirror the OCCT ~1e-7 tolerance enlargement, as recorded.
            return (
                lo[0] - 1e-07,
                lo[1] - 1e-07,
                lo[2] - 1e-07,
                hi[0] + 1e-07,
                hi[1] + 1e-07,
                hi[2] + 1e-07,
            )

    class _GProps:
        def __init__(self) -> None:
            self._mass = 0.0
            self._centre = (0.0, 0.0, 0.0)

        def Mass(self) -> float:
            return self._mass

        def CentreOfMass(self) -> _Pnt:
            return _Pnt(*self._centre)

    class _BndBox:
        def __init__(self) -> None:
            self._bounds = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)

        def Get(self) -> tuple[float, float, float, float, float, float]:
            return self._bounds

    class _BRepGProp:
        @staticmethod
        def VolumeProperties(shape: _Shape, props: _GProps) -> None:
            volume, _area, centre = shape.numbers()
            props._mass = volume
            props._centre = centre

        @staticmethod
        def SurfaceProperties(shape: _Shape, props: _GProps) -> None:
            _volume, area, centre = shape.numbers()
            props._mass = area
            props._centre = centre

    class _BRepBndLib:
        @staticmethod
        def Add(shape: _Shape, box: _BndBox) -> None:
            box._bounds = shape.bounds()

    class _BRepTools:
        @staticmethod
        def Write(shape: _Shape, path: str) -> bool:
            _ = shape
            Path(path).write_bytes(RETAINED_BREP.read_bytes())
            return True

        @staticmethod
        def Read(shape: _Shape, path: str, _builder: Any) -> bool:
            _ = path
            fused = record["fused"]
            shape._kind = "fused"
            shape._round_tripped = True
            shape._fused = (
                _Shape(
                    "box",
                    tuple(BOX_B_ORIGIN_UM),
                    tuple(v * scale for v in BOX_B_EXTENTS_UM),
                ),
                _Shape(
                    "box",
                    tuple(v * scale for v in BOX_C_ORIGIN_UM),
                    tuple(v * scale for v in BOX_C_EXTENTS_UM),
                ),
            )
            _ = fused
            return True

    class _BRepMesh:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            return None

    class _Face:
        def __init__(self, triangles: list[list[list[float]]]) -> None:
            self._triangles = triangles

    class _Triangle:
        def __init__(self, indices: tuple[int, int, int]) -> None:
            self._indices = indices

        def Get(self) -> tuple[int, int, int]:
            return self._indices

    class _Triangulation:
        def __init__(self, triangles: list[list[list[float]]]) -> None:
            vertices: list[tuple[float, float, float]] = []
            index: dict[tuple[float, float, float], int] = {}
            self._tris: list[_Triangle] = []
            for tri in triangles:
                ids = []
                for vertex in tri:
                    key = (
                        float(vertex[0]),
                        float(vertex[1]),
                        float(vertex[2]),
                    )
                    if key not in index:
                        index[key] = len(vertices) + 1
                        vertices.append(key)
                    ids.append(index[key])
                self._tris.append(_Triangle((ids[0], ids[1], ids[2])))
            self._vertices = vertices

        def NbTriangles(self) -> int:
            return len(self._tris)

        def NbNodes(self) -> int:
            return len(self._vertices)

        def Triangle(self, j: int) -> _Triangle:
            return self._tris[j - 1]

        def Node(self, i: int) -> _Pnt:
            return _Pnt(*self._vertices[i - 1])

    class _BRepTool:
        @staticmethod
        def Triangulation(face: _Face, _loc: Any) -> _Triangulation:
            return _Triangulation(face._triangles)

    class _Explorer:
        def __init__(self, _shape: Any, _kind: Any) -> None:
            self._faces = [
                _Face(face["triangles"])
                for face in record["triangulation"]["faces"]
            ]
            self._index = 0

        def More(self) -> bool:
            return self._index < len(self._faces)

        def Current(self) -> _Face:
            return self._faces[self._index]

        def Next(self) -> None:
            self._index += 1

    class _MakeBox:
        def __init__(self, p0: _Pnt, p1: _Pnt) -> None:
            self._p0 = p0
            self._p1 = p1

        def Shape(self) -> _Shape:
            # With wrong_scale the API-side coordinates are doubled
            # (like the gmsh fake), while the written BRep file and
            # the triangulation stay real, so the gates fail on the
            # API-vs-triangulation disagreement.
            origin = (
                self._p0.X() * scale,
                self._p0.Y() * scale,
                self._p0.Z() * scale,
            )
            extents = (
                (self._p1.X() - self._p0.X()) * scale,
                (self._p1.Y() - self._p0.Y()) * scale,
                (self._p1.Z() - self._p0.Z()) * scale,
            )
            return _Shape("box", origin, extents)

    class _Fuse:
        def __init__(self, s1: _Shape, s2: _Shape) -> None:
            self._s1 = s1
            self._s2 = s2

        def Build(self) -> None:
            return None

        def IsDone(self) -> bool:
            return True

        def Shape(self) -> _Shape:
            return _Shape("fused", fused=(self._s1, self._s2))

    def _module(name: str, **attrs: Any) -> types.ModuleType:
        mod = types.ModuleType(name)
        for key, value in attrs.items():
            setattr(mod, key, value)
        monkeypatch.setitem(sys.modules, name, mod)
        return mod

    _module("OCC.Core.gp", gp_Pnt=_Pnt)
    _module(
        "OCC.Core.BRepPrimAPI", BRepPrimAPI_MakeBox=_MakeBox
    )
    _module("OCC.Core.BRepAlgoAPI", BRepAlgoAPI_Fuse=_Fuse)
    _module("OCC.Core.BRepGProp", brepgprop=_BRepGProp)
    _module("OCC.Core.GProp", GProp_GProps=_GProps)
    _module("OCC.Core.Bnd", Bnd_Box=_BndBox)
    _module("OCC.Core.BRepBndLib", brepbndlib=_BRepBndLib)
    _module("OCC.Core.BRepTools", breptools=_BRepTools)
    _module(
        "OCC.Core.BRepMesh", BRepMesh_IncrementalMesh=_BRepMesh
    )
    _module("OCC.Core.TopExp", TopExp_Explorer=_Explorer)
    _module("OCC.Core.TopAbs", TopAbs_FACE=2)
    _module(
        "OCC.Core.BRep",
        BRep_Tool=_BRepTool,
        BRep_Builder=type("BRep_Builder", (), {}),
    )
    _module("OCC.Core.TopoDS", TopoDS_Shape=_Shape)
    _module("OCC.Core.TopLoc", TopLoc_Location=_Location)
    monkeypatch.setitem(sys.modules, "OCC.Core", core)
    monkeypatch.setitem(sys.modules, "OCC", fake)
    return fake


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_opencascade_is_a_python_probe() -> None:
    spec = load_probe_specs()[40]
    assert spec.modules == ("OCC",)
    assert spec.executables == ()
    assert spec.env_var == "TEXTLAYOUT_OPENCASCADE"
    assert spec.kind == "python"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 40)
    spec = ToolProbeSpec(target_id=40, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(OCC_ENV_VAR, raising=False)
    _install_fake_occ(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 40)
    # The default probe is locate-only (version None); the doctor
    # imports modules, which is what reads the version -- but
    # pythonocc-core defines no OCC.__version__ (verified: None),
    # so the probe version stays None even when imported. The
    # pinned version is read from OCC.Core.VERSION by the adapter.
    located = probe_target(target, load_probe_specs()[40], roots=[tmp_path])
    assert located.status == FOUND
    # Path-part check, not a "/"-joined suffix: on Windows the
    # probe path uses backslashes, so endswith("OCC/__init__.py")
    # is False there (failed CI windows 3.11/3.12 on PR #67).
    assert located.path is not None
    assert Path(located.path).parent.name == "OCC"
    assert Path(located.path).name == "__init__.py"
    assert located.version is None
    probe = probe_target(
        target, load_probe_specs()[40], import_modules=True, roots=[tmp_path]
    )
    assert probe.status == FOUND
    assert probe.path is not None
    assert Path(probe.path).parent.name == "OCC"
    assert Path(probe.path).name == "__init__.py"
    assert probe.version is None


# --- Adapter shape and absent-module honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = OpenCascadeAdapter()
    assert adapter.name == "opencascade"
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


def test_absent_opencascade_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_occ_discovery(monkeypatch)
    assert discover_opencascade() is None
    assert opencascade_version() is None
    assert opencascade_available() is False
    adapter = OpenCascadeAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "opencascade"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "opencascade_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_pythonocc_version"] == PYTHONOCC_VERSION
    assert evidence["pythonocc_conda_build"] == PYTHONOCC_CONDA_BUILD
    assert evidence["occt_conda_build"] == OCCT_CONDA_BUILD
    assert evidence["source_pin"] == PYTHONOCC_PIN
    assert evidence["occt_pin"] == OCCT_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_occ_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = OpenCascadeAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_occ_discovery(monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="opencascade", readiness_level=2, reason="no dir"
    )
    result = OpenCascadeAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact box + fuse reference (C5, no OCC needed) ---------------------------


def test_exact_reference_matches_predeclared_values() -> None:
    assert BOX_A_ORIGIN_UM == (0.0, 0.0, 0.0)
    assert BOX_A_EXTENTS_UM == (2.0, 3.0, 4.0)
    assert BOX_B_ORIGIN_UM == (0.0, 0.0, 0.0)
    assert BOX_B_EXTENTS_UM == (2.0, 2.0, 2.0)
    assert BOX_C_ORIGIN_UM == (1.0, 0.0, 0.0)
    assert BOX_C_EXTENTS_UM == (2.0, 2.0, 2.0)
    assert MESH_LINEAR_DEFLECTION_UM == 0.1
    assert MESH_ANGULAR_DEFLECTION == 0.2
    assert EXPECTED_BOX_VOLUME_UM3 == 24.0
    assert EXPECTED_BOX_AREA_UM2 == 52.0
    assert EXPECTED_BOX_CENTRE_UM == (1.0, 1.5, 2.0)
    assert EXPECTED_BOX_BOUNDS_UM == (0.0, 0.0, 0.0, 2.0, 3.0, 4.0)
    assert EXPECTED_FUSED_VOLUME_UM3 == 12.0
    assert EXPECTED_FUSED_AREA_UM2 == 32.0
    assert EXPECTED_FUSED_CENTRE_UM == (1.5, 1.0, 1.0)
    assert EXPECTED_FUSED_BOUNDS_UM == (0.0, 0.0, 0.0, 3.0, 2.0, 2.0)
    assert EXPECTED_FACE_COUNT == 14
    assert EXPECTED_TRIANGLE_COUNT == 28
    assert EXPECTED_BREP_BYTES == 8433
    # First-principles checks: box 2*3*4, area 2*(6+8+12);
    # fuse 8+8-4 overlap, area 2*(6+6+4) of the 3x2x2 union box;
    # faces 2 ends + 4 sides x 3 seam pieces; triangles 14 x 2.
    assert 2.0 * 3.0 * 4.0 == EXPECTED_BOX_VOLUME_UM3
    assert 2.0 * (2.0 * 3.0 + 2.0 * 4.0 + 3.0 * 4.0) == EXPECTED_BOX_AREA_UM2
    assert 8.0 + 8.0 - 4.0 == EXPECTED_FUSED_VOLUME_UM3
    assert 2.0 * (3.0 * 2.0 + 3.0 * 2.0 + 2.0 * 2.0) == EXPECTED_FUSED_AREA_UM2
    assert EXPECTED_FACE_COUNT == 2 + 4 * 3
    assert EXPECTED_TRIANGLE_COUNT == 14 * 2
    assert GATE_MAX_REL_ERROR == 1e-9
    assert GATE_MAX_CENTRE_ABS_ERROR_UM == 1e-9
    assert GATE_MAX_BOUNDS_ABS_ERROR_UM == 1e-6
    assert PYTHONOCC_VERSION == "8.0.1.2"
    assert PYTHONOCC_TAG == "8.0.1.2"
    assert PYTHONOCC_PIN == "6c0a2d8abd516b3142d19cb54bc278f6c264b4b0"
    assert OCCT_VERSION == "8.0.1"
    assert OCCT_TAG == "V8_0_1"
    assert OCCT_PIN == "b8f597c677811d1f9f4d8a97f5ae2825c0353a42"
    assert PYTHONOCC_CONDA_BUILD == "pythonocc-core-8.0.1.2-novtk_h7a2a5ce_1"
    assert OCCT_CONDA_BUILD == "occt-8.0.1-novtk_h6e372de_101"
    assert default_input().pythonocc_version == PYTHONOCC_VERSION
    assert default_input().occt_version == OCCT_VERSION
    assert default_input().pythonocc_pin == PYTHONOCC_PIN
    assert default_input().occt_pin == OCCT_PIN
    assert default_input().component_name == COMPONENT_NAME
    assert default_input().brep_file == BREP_FILE
    assert default_input().box_a_origin_um == BOX_A_ORIGIN_UM
    assert default_input().box_a_extents_um == BOX_A_EXTENTS_UM


def test_retained_input_parses_as_default_input() -> None:
    parsed = OpenCascadeInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert parsed == default_input()
    assert RETAINED_INPUT.read_text(encoding="utf-8") == (
        default_input().model_dump_json(indent=2) + "\n"
    )


# --- Triangulation sums from first principles (C4/C5, no OCC needed) --------


def test_triangulation_sums_from_first_principles() -> None:
    # One unit tetrahedron against the origin: det/6 = 1/6.
    assert signed_tet_volume_um3((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)) == pytest.approx(1.0 / 6.0)
    # One unit right triangle: area 0.5.
    assert tri_area_um2((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)) == 0.5
    # Hand-built 2x3x4 box: 6 faces x 2 triangles, outward oriented.
    box = _box_triangles((0.0, 0.0, 0.0), (2.0, 3.0, 4.0))
    assert len(box) == 12
    assert triangulation_volume_um3(box) == pytest.approx(24.0, rel=1e-12)
    assert triangulation_area_um2(box) == pytest.approx(52.0, rel=1e-12)
    assert triangulation_bounds_um(box) == (0.0, 0.0, 0.0, 2.0, 3.0, 4.0)
    assert triangulation_vertex_count(box) == 8
    # The retained fused triangulation: 28 triangles, exact 12/32.
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    retained = [
        [(float(v[0]), float(v[1]), float(v[2])) for v in tri]
        for face in record["triangulation"]["faces"]
        for tri in face["triangles"]
    ]
    retained_tris = [(a, b, c) for a, b, c in retained]
    assert len(retained_tris) == 28
    assert triangulation_volume_um3(retained_tris) == 12.0
    assert triangulation_area_um2(retained_tris) == 32.0
    assert triangulation_bounds_um(retained_tris) == (0.0, 0.0, 0.0, 3.0, 2.0, 2.0)
    assert triangulation_vertex_count(retained_tris) == 16


def _box_triangles(
    origin: tuple[float, float, float], extents: tuple[float, float, float]
) -> list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    """Outward-oriented triangulation of one axis-aligned box."""

    ox, oy, oz = origin
    dx, dy, dz = extents
    c = [
        (ox, oy, oz),
        (ox + dx, oy, oz),
        (ox + dx, oy + dy, oz),
        (ox, oy + dy, oz),
        (ox, oy, oz + dz),
        (ox + dx, oy, oz + dz),
        (ox + dx, oy + dy, oz + dz),
        (ox, oy + dy, oz + dz),
    ]
    # Each face as (a, b, c, d); triangles (a, b, c) and (a, c, d).
    # The winding is chosen per face so the normal points outward.
    faces = [
        (0, 3, 2, 1),  # z = oz (outward -z)
        (4, 5, 6, 7),  # z = oz+dz (outward +z)
        (0, 1, 5, 4),  # y = oy (outward -y)
        (3, 7, 6, 2),  # y = oy+dy (outward +y)
        (0, 4, 7, 3),  # x = ox (outward -x)
        (1, 2, 6, 5),  # x = ox+dx (outward +x)
    ]
    triangles = []
    for a, b, c2, d in faces:
        triangles.append((c[a], c[b], c[c2]))
        triangles.append((c[a], c[c2], c[d]))
    return triangles


def test_gate_results_match_real_run() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    box = record["box"]
    fused = record["fused"]
    triangulation = record["triangulation"]
    round_trip = record["round_trip"]
    gates = gate_results(
        pythonocc_version=record["pythonocc_version"],
        box_volume_um3=box["volume_um3"],
        box_area_um2=box["area_um2"],
        box_centre_um=tuple(box["centre_of_mass_um"]),
        box_bounds_um=tuple(box["bounds_um"]),
        fused_volume_um3=fused["volume_um3"],
        fused_area_um2=fused["area_um2"],
        fused_centre_um=tuple(fused["centre_of_mass_um"]),
        fused_bounds_um=tuple(fused["bounds_um"]),
        fuse_is_done=fused["fuse_is_done"],
        face_count=fused["face_count"],
        triangle_count=triangulation["triangle_count"],
        triangulation_volume=triangulation["volume_um3"],
        triangulation_area=triangulation["area_um2"],
        round_trip_volume_um3=round_trip["volume_um3"],
        round_trip_area_um2=round_trip["area_um2"],
        round_trip_bounds_um=tuple(round_trip["bounds_um"]),
        brep_bytes=record["brep_bytes"],
    )
    assert len(gates) == 18
    assert all(gates.values())


# --- Fake-module execution path (C4, deterministic, no real OCC) -------------


def test_fake_opencascade_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(OCC_ENV_VAR, raising=False)
    _install_fake_occ(monkeypatch, tmp_path)
    assert opencascade_available() is True
    assert opencascade_version() == PYTHONOCC_VERSION
    assert discover_opencascade() is not None
    adapter = OpenCascadeAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["box_volume_um3"] == pytest.approx(24.0, rel=1e-9)
    assert result.extracted_quantities["box_area_um2"] == 52.0
    assert result.extracted_quantities["fused_volume_um3"] == pytest.approx(12.0, rel=1e-9)
    assert result.extracted_quantities["fused_area_um2"] == 32.0
    assert result.extracted_quantities["face_count"] == 14
    assert result.extracted_quantities["triangle_count"] == 28
    assert result.extracted_quantities["vertex_count"] == 16
    assert result.extracted_quantities["triangulation_volume_um3"] == 12.0
    assert result.extracted_quantities["triangulation_area_um2"] == 32.0
    assert result.extracted_quantities["round_trip_volume_um3"] == pytest.approx(12.0, rel=1e-9)
    assert result.extracted_quantities["round_trip_area_um2"] == 32.0
    assert result.extracted_quantities["brep_bytes"] == 8433
    assert result.extracted_quantities["brep_sha256"] == REAL_BREP_SHA256
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_pythonocc_version"] == PYTHONOCC_VERSION
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.box_volume_um3 == pytest.approx(24.0, rel=1e-9)
    assert assessment.box_area_um2 == 52.0
    assert assessment.fused_volume_um3 == pytest.approx(12.0, rel=1e-9)
    assert assessment.fused_area_um2 == 32.0
    assert assessment.face_count == 14
    assert assessment.triangle_count == 28
    assert assessment.triangulation_volume_um3 == 12.0
    assert assessment.triangulation_area_um2 == 32.0
    assert assessment.round_trip_volume_um3 == pytest.approx(12.0, rel=1e-9)
    assert assessment.round_trip_area_um2 == 32.0
    assert assessment.brep_bytes == 8433
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    # A second build in the same process works: the adapter builds
    # fresh objects per run.
    prepared2 = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run-2")
    result2 = adapter.execute(prepared2)
    assert result2.status == "executed"
    assert result2.extracted_quantities["all_gates_pass"] is True


def test_fake_opencascade_wrong_scale_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(OCC_ENV_VAR, raising=False)
    _install_fake_occ(monkeypatch, tmp_path, wrong_scale=True)
    adapter = OpenCascadeAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.extracted_quantities["box_volume_um3"] == pytest.approx(192.0, rel=1e-9)
    assert result.extracted_quantities["box_area_um2"] == pytest.approx(208.0, rel=1e-9)
    assert result.extracted_quantities["fused_volume_um3"] == pytest.approx(96.0, rel=1e-9)
    assert result.extracted_quantities["fused_area_um2"] == pytest.approx(128.0, rel=1e-9)
    assert result.readiness_level == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = OpenCascadeAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.box_volume_um3 == pytest.approx(24.0, rel=1e-9)
    assert assessment.box_area_um2 == 52.0
    assert assessment.expected_box_volume_um3 == 24.0
    assert assessment.expected_box_area_um2 == 52.0
    assert assessment.rel_box_volume_error == pytest.approx(
        1.4802973661668753e-16, rel=1e-9
    )
    assert assessment.rel_box_area_error == 0.0
    assert assessment.fused_volume_um3 == pytest.approx(12.0, rel=1e-9)
    assert assessment.fused_area_um2 == 32.0
    assert assessment.expected_fused_volume_um3 == 12.0
    assert assessment.expected_fused_area_um2 == 32.0
    assert assessment.rel_fused_volume_error == pytest.approx(
        4.440892098500626e-16, rel=1e-9
    )
    assert assessment.rel_fused_area_error == 0.0
    assert assessment.face_count == 14
    assert assessment.triangle_count == 28
    assert assessment.triangulation_volume_um3 == 12.0
    assert assessment.triangulation_area_um2 == 32.0
    assert assessment.round_trip_volume_um3 == pytest.approx(12.0, rel=1e-9)
    assert assessment.round_trip_area_um2 == 32.0
    assert assessment.round_trip_bounds_um[0] == pytest.approx(-1e-07, abs=1e-9)
    assert assessment.fused_bounds_um[3] == pytest.approx(3.0000001, abs=1e-9)
    assert assessment.brep_bytes == 8433
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_brep_matches_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert record["brep_sha256"] == REAL_BREP_SHA256
    assert record["brep_bytes"] == len(RETAINED_BREP.read_bytes())
    assert record["brep_bytes"] == REAL_BREP_BYTES
    assert record["brep_file"] == BREP_FILE
    brep_text = RETAINED_BREP.read_bytes().decode("utf-8")
    assert brep_text.startswith("DBRep_DrawableShape")
    assert "CASCADE Topology V3, (c) Open Cascade" in brep_text
    assert record["fused"]["face_count"] == EXPECTED_FACE_COUNT
    assert record["triangulation"]["triangle_count"] == EXPECTED_TRIANGLE_COUNT
    assert record["triangulation"]["vertex_count"] == 16
    assert record["pythonocc_version"] == "8.0.1.2"
    assert record["occt_version"] == "8.0.1"
    assert record["input_file_hashes"][BREP_FILE] == REAL_BREP_SHA256
    retained_tris = [
        [(float(v[0]), float(v[1]), float(v[2])) for v in tri]
        for face in record["triangulation"]["faces"]
        for tri in face["triangles"]
    ]
    assert len(retained_tris) == 28
    assert triangulation_volume_um3(
        [(a, b, c) for a, b, c in retained_tris]
    ) == 12.0
    assert triangulation_area_um2(
        [(a, b, c) for a, b, c in retained_tris]
    ) == 32.0


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["triangulation"]["faces"][0]["triangles"][0][0] = [999.0, 999.0, 999.0]
    record["all_gates_pass"] = True
    assessment = assess_opencascade_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_recorded_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["triangulation"]["area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_opencascade_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_api_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["fused"]["area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_opencascade_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_api_volume() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["fused"]["volume_um3"] = 2.0
    record["all_gates_pass"] = True
    assessment = assess_opencascade_run(record)
    assert assessment.all_gates_pass is False


# --- Live test (real pythonocc-core; runs when the pinned package is present) --


def test_live_opencascade_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned pythonocc-core 8.0.1.2.

    pythonocc-core is a conda-only install (``pythonocc-core=8.0.1.2``
    from conda-forge, not in any pyproject extra or ``uv.lock``), so
    this executes only where the pinned package is importable. It
    skips (never fails) on a machine whose OCC is absent or a
    different version -- including every CI test job, which installs
    from the lockfile; the isolated install is verified in
    ``docs/progress/evidence/2026-12-03-153722/``.
    """

    if not opencascade_available():
        pytest.skip("pinned pythonocc-core 8.0.1.2 not importable")
    adapter = OpenCascadeAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["fused_volume_um3"] == pytest.approx(
        EXPECTED_FUSED_VOLUME_UM3, rel=GATE_MAX_REL_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "live-run")
    assert assessment.all_gates_pass is True
