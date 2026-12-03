"""gmsh typed adapter: absent-tool honesty, unit-cube mesh execution, reference.

The deterministic tests run without gmsh installed: they exercise
the missing-module path, the strict ASCII MSH 4.1 parser on canned
bytes and the retained real MSH file, the predeclared analytic
truth, and the adapter's run path behind a fake ``gmsh`` module
whose writer emits the retained real MSH bytes. The live test runs
the adapter against the real pinned gmsh 4.15.2; it runs whenever
the pinned package is importable and skips (never fails) when it
is absent or a different version (gmsh is an extra -- ``gmsh>=4.11``
in the ``fem``/``mesh`` extras, pinned to 4.15.2 in ``uv.lock`` --
so the live test skips in the main CI test job, which runs
``uv sync --dev`` without extras; the CI all-extras job installs
gmsh 4.15.2 from the lockfile and ``scripts/check_python_packages.py``
already imports it there).
"""

from __future__ import annotations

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
from textlayout.solvers.gmsh_adapter import (
    BOX_EXTENTS_UM,
    BOX_ORIGIN_UM,
    CHARACTERISTIC_LENGTH_MAX_UM,
    COMPONENT_NAME,
    EXPECTED_AREA_UM2,
    EXPECTED_BOUNDS_UM,
    EXPECTED_LINE_COUNT,
    EXPECTED_MSH_BYTES,
    EXPECTED_MSH_FORMAT,
    EXPECTED_NODE_COUNT,
    EXPECTED_POINT_COUNT,
    EXPECTED_TET_COUNT,
    EXPECTED_TRI_COUNT,
    EXPECTED_VOLUME_UM3,
    GATE_MAX_REL_ERROR,
    GMSH_ENV_VAR,
    GMSH_PIN,
    GMSH_TAG,
    GMSH_UPSTREAM_PIN,
    GMSH_UPSTREAM_TAG,
    GMSH_UPSTREAM_VERSION,
    GMSH_VERSION,
    GMSH_WHEEL_SHA256,
    MSH_FILE,
    MSH_FILE_VERSION,
    GmshAdapter,
    GmshInput,
    assess_gmsh_run,
    default_input,
    discover_gmsh,
    gate_results,
    gmsh_available,
    gmsh_version,
    mesh_area_um2,
    mesh_bounds_um,
    mesh_element_count,
    mesh_geometry_sha,
    mesh_volume_um3,
    parse_msh41,
    tet_volume_um3,
    tri_area_um2,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-03-145440"
RETAINED_RUN = EVIDENCE_DIR / "gmsh_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "gmsh_smoke_input.json"
RETAINED_MSH = EVIDENCE_DIR / "GmshProbe.msh"

REAL_MSH_SHA256 = (
    "a2df4c06d69e5ab77a2a3466a12303595d38444f058ad9d41a47b41b276df1f1"
)
REAL_GEOMETRY_SHA256 = (
    "716eacee474d5b08367d613533d66a114e2ccf4ff23622cb7fd8c17a22c69407"
)


def _neutralize_gmsh_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient gmsh discovery surface for hermetic tests.

    gmsh is discovered from ``TEXTLAYOUT_GMSH`` and from the
    importable ``gmsh`` module. Both are neutralized here; the
    hermetic tests below must not depend on a gmsh install that
    happens to be installed on the machine running the suite.
    ``sys.modules["gmsh"] = None`` makes ``find_spec`` raise
    ``ModuleNotFoundError``, which discovery reports as absent.
    """

    monkeypatch.delenv(GMSH_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "gmsh", None)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``GmshAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="GmshProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(value)


# --- Fake gmsh module (C4, deterministic, no real gmsh) ----------------------


def _install_fake_gmsh(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, wrong_scale: bool = False
) -> types.ModuleType:
    """Install a fake ``gmsh`` module with real unit-cube mesh semantics.

    The fake mirrors the real 4.15.2 semantics the adapter depends
    on: ``initialize``/``finalize`` bracket a run (a second run in
    the same process works); ``model.occ.addBox`` / ``synchronize``
    / ``mesh.generate`` accept the probe calls; ``model.mesh.getNodes``
    returns the retained MSH file's 341 nodes (tags sorted, flat
    coordinates); ``model.mesh.getElements(3)`` returns the single
    type-4 tetrahedron block (1140 tets) and ``getElements(2)`` the
    single type-2 triangle block (540 tris); ``write`` emits the
    retained real MSH bytes. With ``wrong_scale`` the API-side
    coordinates are doubled, so Gmsh's own reported volume is 8x
    and its area 4x while the written file stays real, and the
    adapter's gates then fail on the API-vs-file disagreement. The
    fake reports the pinned version.
    """

    retained = parse_msh41(RETAINED_MSH.read_bytes())
    tags_sorted = sorted(retained.nodes)
    scale = 2.0 if wrong_scale else 1.0
    coords = [
        value * scale
        for tag in tags_sorted
        for value in retained.nodes[tag]
    ]
    tets = [tags for etype, tags in retained.elements if etype == 4]
    tris = [tags for etype, tags in retained.elements if etype == 2]
    flat_tets = [tag for tet in tets for tag in tet]
    flat_tris = [tag for tri in tris for tag in tri]

    gmsh_py = tmp_path / "gmsh.py"
    gmsh_py.write_bytes(b"# fake gmsh module")

    fake = types.ModuleType("gmsh")
    fake.__version__ = "4.15.2"
    fake.__file__ = str(gmsh_py)
    fake.__spec__ = importlib.machinery.ModuleSpec(
        "gmsh", loader=None, origin=str(gmsh_py)
    )

    class _Option:
        @staticmethod
        def setNumber(name: str, value: float) -> None:
            _ = (name, value)

    class _Occ:
        @staticmethod
        def addBox(x: float, y: float, z: float, dx: float, dy: float, dz: float) -> int:
            _ = (x, y, z, dx, dy, dz)
            return 1

        @staticmethod
        def synchronize() -> None:
            return None

    class _Mesh:
        @staticmethod
        def generate(dim: int) -> None:
            _ = dim

        @staticmethod
        def getNodes() -> tuple[list[int], list[float], list[float]]:
            return (list(tags_sorted), list(coords), [])

        @staticmethod
        def getElements(dim: int) -> tuple[list[int], list[list[int]], list[list[int]]]:
            if dim == 3:
                return ([4], [list(range(1, len(tets) + 1))], [list(flat_tets)])
            if dim == 2:
                return ([2], [list(range(1, len(tris) + 1))], [list(flat_tris)])
            return ([], [], [])

    class _Model:
        def __init__(self) -> None:
            self.occ = _Occ()
            self.mesh = _Mesh()

        @staticmethod
        def add(name: str) -> None:
            _ = name

    fake.option = _Option()
    fake.model = _Model()

    def _initialize(*args: Any, **kwargs: Any) -> None:
        _ = (args, kwargs)

    def _finalize() -> None:
        return None

    def _write(path: str) -> None:
        Path(path).write_bytes(RETAINED_MSH.read_bytes())

    fake.initialize = _initialize
    fake.finalize = _finalize
    fake.write = _write
    monkeypatch.setitem(sys.modules, "gmsh", fake)
    return fake


def _make_msh(
    nodes: dict[int, tuple[float, float, float]],
    elements: list[tuple[int, list[int]]],
    *,
    format_line: str = "4.1 0 8",
) -> bytes:
    """Build a minimal ASCII MSH 4.1 file (test helper)."""

    out = [
        "$MeshFormat",
        format_line,
        "$EndMeshFormat",
        "$Entities",
        "0 0 0 0",
        "$EndEntities",
        "$Nodes",
        f"1 {len(nodes)} {min(nodes)} {max(nodes)}",
        "3 1 0 " + str(len(nodes)),
    ]
    out += [str(tag) for tag in sorted(nodes)]
    out += [
        f"{nodes[tag][0]!r} {nodes[tag][1]!r} {nodes[tag][2]!r}"
        for tag in sorted(nodes)
    ]
    out.append("$EndNodes")
    by_type: dict[int, list[list[int]]] = {}
    for etype, tags in elements:
        by_type.setdefault(etype, []).append(tags)
    blocks = 0
    for etype in sorted(by_type):
        dim = {15: 0, 1: 1, 2: 2, 4: 3}[etype]
        blocks += 1
        _ = dim
    out += ["$Elements", f"{blocks} {len(elements)} 1 {len(elements)}"]
    tag = 0
    for etype in sorted(by_type):
        dim = {15: 0, 1: 1, 2: 2, 4: 3}[etype]
        group = by_type[etype]
        out.append(f"{dim} 1 {etype} {len(group)}")
        for tags in group:
            tag += 1
            out.append(str(tag) + " " + " ".join(str(t) for t in tags))
    out.append("$EndElements")
    return ("\n".join(out) + "\n").encode()


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_gmsh_is_a_python_plus_executable_probe() -> None:
    spec = load_probe_specs()[39]
    assert spec.modules == ("gmsh",)
    assert spec.executables == ("gmsh", "gmsh.exe")
    assert spec.env_var == "TEXTLAYOUT_GMSH"
    assert spec.kind == "python+executable"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 39)
    spec = ToolProbeSpec(target_id=39, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(GMSH_ENV_VAR, raising=False)
    _install_fake_gmsh(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 39)
    # The default probe is locate-only (version None); the doctor
    # imports modules, which is what reads the version.
    located = probe_target(target, load_probe_specs()[39], roots=[tmp_path])
    assert located.status == FOUND
    assert located.path is not None and located.path.endswith("gmsh.py")
    assert located.version is None
    probe = probe_target(
        target, load_probe_specs()[39], import_modules=True, roots=[tmp_path]
    )
    assert probe.status == FOUND
    assert probe.path is not None and probe.path.endswith("gmsh.py")
    assert probe.version == "4.15.2"


# --- Adapter shape and absent-module honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = GmshAdapter()
    assert adapter.name == "gmsh"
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


def test_absent_gmsh_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gmsh_discovery(monkeypatch)
    assert discover_gmsh() is None
    assert gmsh_version() is None
    assert gmsh_available() is False
    adapter = GmshAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "gmsh"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "gmsh_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_gmsh_version"] == GMSH_VERSION
    assert evidence["wheel_sha256"] == GMSH_WHEEL_SHA256
    assert evidence["source_pin"] == GMSH_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gmsh_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = GmshAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gmsh_discovery(monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="gmsh", readiness_level=2, reason="no dir"
    )
    result = GmshAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact unit-cube reference (C5, no gmsh needed) ---------------------------


def test_exact_reference_matches_predeclared_values() -> None:
    assert BOX_ORIGIN_UM == (0.0, 0.0, 0.0)
    assert BOX_EXTENTS_UM == (1.0, 1.0, 1.0)
    assert CHARACTERISTIC_LENGTH_MAX_UM == 0.5
    assert MSH_FILE_VERSION == "4.1"
    assert EXPECTED_VOLUME_UM3 == 1.0
    assert EXPECTED_AREA_UM2 == 6.0
    assert EXPECTED_BOUNDS_UM == (0.0, 0.0, 0.0, 1.0, 1.0, 1.0)
    assert EXPECTED_NODE_COUNT == 341
    assert EXPECTED_TET_COUNT == 1140
    assert EXPECTED_TRI_COUNT == 540
    assert EXPECTED_LINE_COUNT == 72
    assert EXPECTED_POINT_COUNT == 8
    assert EXPECTED_MSH_BYTES == 50449
    assert EXPECTED_MSH_FORMAT == "4.1 0 8"
    # First-principles check: cube 1*1*1, area 6*1*1.
    assert 1.0 * 1.0 * 1.0 == EXPECTED_VOLUME_UM3
    assert 6.0 * 1.0 * 1.0 == EXPECTED_AREA_UM2
    # Node breakdown from the retained MSH $Nodes blocks: 8 corner
    # nodes + 12 edges x 5 interior nodes + 6 faces x 34 nodes +
    # 69 volume nodes = 341.
    assert EXPECTED_NODE_COUNT == 8 + 12 * 5 + 6 * 34 + 69
    assert GMSH_VERSION == "4.15.2"
    assert GMSH_TAG == "gmsh_4_15_2"
    assert GMSH_PIN == "657c8e915f60405e6cad0c8ec7faf812bfff1a60"
    assert GMSH_UPSTREAM_VERSION == "4.15.2"
    assert GMSH_UPSTREAM_TAG == "gmsh_4_15_2"
    assert GMSH_UPSTREAM_PIN == "657c8e915f60405e6cad0c8ec7faf812bfff1a60"
    assert GMSH_WHEEL_SHA256 == (
        "4076a948ce22625330d1413d4982e22b5c69fc2f0f7951f5df64c778cf54108c"
    )
    assert default_input().gmsh_version == GMSH_VERSION
    assert default_input().wheel_sha256 == GMSH_WHEEL_SHA256
    assert default_input().git_tag == GMSH_TAG
    assert default_input().git_pin == GMSH_PIN
    assert default_input().component_name == COMPONENT_NAME
    assert default_input().msh_file == MSH_FILE
    assert default_input().box_origin_um == BOX_ORIGIN_UM
    assert default_input().box_extents_um == BOX_EXTENTS_UM
    assert default_input().characteristic_length_max_um == (
        CHARACTERISTIC_LENGTH_MAX_UM
    )


def test_retained_input_parses_as_default_input() -> None:
    parsed = GmshInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert parsed == default_input()
    assert RETAINED_INPUT.read_text(encoding="utf-8") == (
        default_input().model_dump_json(indent=2) + "\n"
    )


# --- Strict ASCII MSH 4.1 reader (C4, no gmsh needed) -------------------------


def test_msh_parser_reads_retained_msh() -> None:
    data = RETAINED_MSH.read_bytes()
    assert len(data) == EXPECTED_MSH_BYTES
    assert hashlib.sha256(data).hexdigest() == REAL_MSH_SHA256
    mesh = parse_msh41(data)
    assert mesh.format_line == EXPECTED_MSH_FORMAT
    assert len(mesh.nodes) == EXPECTED_NODE_COUNT
    assert mesh_element_count(mesh, 4) == EXPECTED_TET_COUNT
    assert mesh_element_count(mesh, 2) == EXPECTED_TRI_COUNT
    assert mesh_element_count(mesh, 1) == EXPECTED_LINE_COUNT
    assert mesh_element_count(mesh, 15) == EXPECTED_POINT_COUNT
    assert mesh_volume_um3(mesh) == EXPECTED_VOLUME_UM3
    assert mesh_area_um2(mesh) == EXPECTED_AREA_UM2
    assert mesh_bounds_um(mesh) == EXPECTED_BOUNDS_UM
    assert mesh_geometry_sha(mesh) == REAL_GEOMETRY_SHA256
    assert mesh_geometry_sha(mesh) == json.loads(
        RETAINED_RUN.read_text()
    )["geometry_sha256"]


def test_msh_parser_rejects_non_ascii() -> None:
    with pytest.raises(ValueError, match="not ASCII"):
        parse_msh41(b"\xff\xfe$MeshFormat\n")


def test_msh_parser_rejects_wrong_version() -> None:
    data = _make_msh(
        {1: (0.0, 0.0, 0.0)},
        [(15, [1])],
        format_line="4.0 0 8",
    )
    with pytest.raises(ValueError, match="version must be 4.1"):
        parse_msh41(data)


def test_msh_parser_rejects_binary() -> None:
    data = _make_msh(
        {1: (0.0, 0.0, 0.0)},
        [(15, [1])],
        format_line="4.1 1 8",
    )
    with pytest.raises(ValueError, match="binary"):
        parse_msh41(data)


def test_msh_parser_rejects_short_file() -> None:
    with pytest.raises(ValueError, match="ends unexpectedly"):
        parse_msh41(b"$MeshFormat\n")
    with pytest.raises(ValueError, match="does not start"):
        parse_msh41(b"not a mesh file\n")


def test_msh_parser_rejects_truncated_nodes() -> None:
    data = _make_msh(
        {1: (0.0, 0.0, 0.0), 2: (1.0, 0.0, 0.0)},
        [(1, [1, 2])],
    )
    truncated = data[: data.index(b"$EndNodes")]
    with pytest.raises(ValueError, match="ends unexpectedly"):
        parse_msh41(truncated)


def test_msh_parser_rejects_unknown_element_type() -> None:
    text = _make_msh(
        {1: (0.0, 0.0, 0.0), 2: (1.0, 0.0, 0.0)},
        [(1, [1, 2])],
    ).decode()
    mutated = text.replace(
        "1 1 1 1\n1 1 1 1\n1 1 2", "1 1 1 1\n1 1 5 1\n1 1 2"
    )
    with pytest.raises(ValueError, match="out of scope"):
        parse_msh41(mutated.encode())


def test_msh_parser_rejects_unknown_node_reference() -> None:
    text = _make_msh(
        {1: (0.0, 0.0, 0.0), 2: (1.0, 0.0, 0.0)},
        [(1, [1, 2])],
    ).decode()
    mutated = text.replace("1 1 2\n", "1 1 99\n")
    with pytest.raises(ValueError, match="unknown node"):
        parse_msh41(mutated.encode())


def test_msh_parser_rejects_unknown_section() -> None:
    text = _make_msh(
        {1: (0.0, 0.0, 0.0)},
        [(15, [1])],
    ).decode()
    mutated = text.replace(
        "$EndNodes", "$EndNodes\n$Foo\n1\n$EndFoo", 1
    )
    with pytest.raises(ValueError, match="unknown section"):
        parse_msh41(mutated.encode())


def test_msh_parser_rejects_parametric_nodes() -> None:
    text = _make_msh(
        {1: (0.0, 0.0, 0.0)},
        [(15, [1])],
    ).decode()
    mutated = text.replace("3 1 0 1", "3 1 1 1")
    with pytest.raises(ValueError, match="parametric"):
        parse_msh41(mutated.encode())


def test_msh_volume_and_area_from_first_principles() -> None:
    # A tetrahedron with vertices at the origin and the three unit
    # points: volume 1/6, surface area 0.5 + 0.5 + 0.5 + sqrt(3)/2.
    nodes = {
        1: (0.0, 0.0, 0.0),
        2: (1.0, 0.0, 0.0),
        3: (0.0, 1.0, 0.0),
        4: (0.0, 0.0, 1.0),
    }
    tet = [(4, [1, 2, 3, 4])]
    faces = [(2, [1, 3, 2]), (2, [1, 2, 4]), (2, [1, 4, 3]), (2, [2, 3, 4])]
    mesh = parse_msh41(_make_msh(nodes, tet + faces))
    assert tet_volume_um3(nodes[1], nodes[2], nodes[3], nodes[4]) == pytest.approx(
        1.0 / 6.0, rel=1e-12
    )
    assert mesh_volume_um3(mesh) == pytest.approx(1.0 / 6.0, rel=1e-12)
    assert mesh_area_um2(mesh) == pytest.approx(
        1.5 + (3.0**0.5) / 2.0, rel=1e-12
    )
    assert mesh_bounds_um(mesh) == (0.0, 0.0, 0.0, 1.0, 1.0, 1.0)
    # One right triangle in the z=0 plane: area 0.5, zero volume.
    tri = parse_msh41(
        _make_msh(
            {1: (0.0, 0.0, 0.0), 2: (1.0, 0.0, 0.0), 3: (0.0, 1.0, 0.0)},
            [(2, [1, 2, 3])],
        )
    )
    assert tri_area_um2((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)) == 0.5
    assert mesh_area_um2(tri) == 0.5
    assert mesh_volume_um3(tri) == 0.0
    assert mesh_bounds_um(tri) == (0.0, 0.0, 0.0, 1.0, 1.0, 0.0)


def test_gate_results_match_real_run() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    api = record["api"]
    independent = record["independent"]
    gates = gate_results(
        gmsh_version=record["gmsh_version"],
        node_count=api["node_count"],
        tet_count=api["tet_count"],
        tri_count=api["tri_count"],
        line_count=independent["line_count"],
        point_count=independent["point_count"],
        msh_bytes=record["msh_bytes"],
        msh_format=record["msh_format"],
        api_volume_um3=api["volume_um3"],
        api_area_um2=api["area_um2"],
        api_bounds_um=tuple(api["bounds_um"]),
        independent_volume_um3=independent["msh_volume_um3"],
        independent_area_um2=independent["msh_area_um2"],
        independent_bounds_um=tuple(independent["msh_bounds_um"]),
        total_volume_um3=record["results"]["volume_um3"],
    )
    assert len(gates) == 17
    assert all(gates.values())


# --- Fake-module execution path (C4, deterministic, no real gmsh) -------------


def test_fake_gmsh_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(GMSH_ENV_VAR, raising=False)
    _install_fake_gmsh(monkeypatch, tmp_path)
    assert gmsh_available() is True
    assert gmsh_version() == GMSH_VERSION
    assert discover_gmsh() is not None
    adapter = GmshAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["volume_um3"] == 1.0
    assert result.extracted_quantities["area_um2"] == 6.0
    assert result.extracted_quantities["node_count"] == 341
    assert result.extracted_quantities["tet_count"] == 1140
    assert result.extracted_quantities["tri_count"] == 540
    assert result.extracted_quantities["line_count"] == 72
    assert result.extracted_quantities["point_count"] == 8
    assert result.extracted_quantities["msh_bytes"] == 50449
    assert result.extracted_quantities["msh_format"] == "4.1 0 8"
    assert result.extracted_quantities["rel_volume_error"] == 0.0
    assert result.extracted_quantities["rel_area_error"] == 0.0
    assert result.extracted_quantities["gmsh_volume_um3"] == 1.0
    assert result.extracted_quantities["gmsh_area_um2"] == 6.0
    assert result.extracted_quantities["independent_msh_volume_um3"] == 1.0
    assert result.extracted_quantities["independent_msh_area_um2"] == 6.0
    assert result.extracted_quantities["bounds_um"] == [0.0, 0.0, 0.0, 1.0, 1.0, 1.0]
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_gmsh_version"] == GMSH_VERSION
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.volume_um3 == 1.0
    assert assessment.area_um2 == 6.0
    assert assessment.node_count == 341
    assert assessment.tet_count == 1140
    assert assessment.tri_count == 540
    assert assessment.independent_msh_volume_um3 == 1.0
    assert assessment.independent_msh_area_um2 == 6.0
    assert assessment.msh_bytes == 50449
    assert assessment.msh_format == "4.1 0 8"
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    # A second build in the same process works: the fake's
    # initialize/finalize bracket each run, and the adapter builds
    # fresh objects per run.
    prepared2 = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run-2")
    result2 = adapter.execute(prepared2)
    assert result2.status == "executed"
    assert result2.extracted_quantities["all_gates_pass"] is True


def test_fake_gmsh_wrong_scale_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(GMSH_ENV_VAR, raising=False)
    _install_fake_gmsh(monkeypatch, tmp_path, wrong_scale=True)
    adapter = GmshAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.extracted_quantities["volume_um3"] == 8.0
    assert result.extracted_quantities["area_um2"] == 24.0
    assert result.readiness_level == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = GmshAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.volume_um3 == 1.0
    assert assessment.area_um2 == 6.0
    assert assessment.expected_volume_um3 == 1.0
    assert assessment.expected_area_um2 == 6.0
    assert assessment.rel_volume_error == 0.0
    assert assessment.rel_area_error == 0.0
    assert assessment.node_count == 341
    assert assessment.tet_count == 1140
    assert assessment.tri_count == 540
    assert assessment.line_count == 72
    assert assessment.point_count == 8
    assert assessment.bounds_um == EXPECTED_BOUNDS_UM
    assert assessment.gmsh_volume_um3 == 1.0
    assert assessment.gmsh_area_um2 == 6.0
    assert assessment.independent_msh_volume_um3 == 1.0
    assert assessment.independent_msh_area_um2 == 6.0
    assert assessment.independent_msh_bounds_um == EXPECTED_BOUNDS_UM
    assert assessment.msh_bytes == 50449
    assert assessment.msh_format == "4.1 0 8"
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_msh_matches_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert record["msh_sha256"] == REAL_MSH_SHA256
    assert record["msh_bytes"] == len(RETAINED_MSH.read_bytes())
    assert record["msh_format"] == "4.1 0 8"
    assert record["api"]["node_count"] == EXPECTED_NODE_COUNT
    assert record["api"]["tet_count"] == EXPECTED_TET_COUNT
    assert record["api"]["tri_count"] == EXPECTED_TRI_COUNT
    assert record["independent"]["line_count"] == EXPECTED_LINE_COUNT
    assert record["independent"]["point_count"] == EXPECTED_POINT_COUNT
    assert record["geometry_sha256"] == REAL_GEOMETRY_SHA256
    assert record["gmsh_version"] == "4.15.2"
    assert record["input_file_hashes"][MSH_FILE] == REAL_MSH_SHA256
    parsed = parse_msh41(RETAINED_MSH.read_bytes())
    record_elements = [
        (int(item[0]), tuple(int(t) for t in item[1]))
        for item in record["independent"]["elements"]
    ]
    assert record_elements == list(parsed.elements)
    record_nodes = {
        int(tag): tuple(float(v) for v in coords)
        for tag, coords in record["independent"]["nodes_um"].items()
    }
    assert record_nodes == parsed.nodes
    record_api_nodes = {
        int(tag): tuple(float(v) for v in coords)
        for tag, coords in record["api"]["nodes_um"].items()
    }
    # The API nodes are full float64 from Gmsh's memory; the file
    # nodes are the same coordinates rounded by the MSH writer to
    # 16 significant digits, so they agree to ~1e-15, not exactly.
    assert set(record_api_nodes) == set(parsed.nodes)
    for tag, coords in record_api_nodes.items():
        for got, want in zip(coords, parsed.nodes[tag]):
            assert abs(got - want) <= 1e-15


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["independent"]["nodes_um"]["1"] = [999.0, 999.0, 999.0]
    record["all_gates_pass"] = True
    assessment = assess_gmsh_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_recorded_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["independent"]["msh_area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_gmsh_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_api_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["api"]["area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_gmsh_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_api_volume() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["api"]["volume_um3"] = 2.0
    record["all_gates_pass"] = True
    assessment = assess_gmsh_run(record)
    assert assessment.all_gates_pass is False


# --- Live test (real gmsh; runs when the pinned package is present) ----------


def test_live_gmsh_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned gmsh 4.15.2.

    gmsh is an extra (``gmsh>=4.11`` in the ``fem``/``mesh``
    extras, pinned to 4.15.2 in ``uv.lock``), so this executes only
    where the pinned package is importable. It skips (never fails)
    on a machine whose gmsh is absent or a different version --
    including the main CI test job, which runs ``uv sync --dev``
    without extras; the CI all-extras job installs gmsh 4.15.2
    from the lockfile and ``scripts/check_python_packages.py``
    already imports it there.
    """

    if not gmsh_available():
        pytest.skip("pinned gmsh 4.15.2 not importable")
    adapter = GmshAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["volume_um3"] == pytest.approx(
        EXPECTED_VOLUME_UM3, rel=GATE_MAX_REL_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "live-run")
    assert assessment.all_gates_pass is True
