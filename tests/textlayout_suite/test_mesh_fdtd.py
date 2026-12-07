"""MeshSpec -> openEMS FDTD grid: the setting must reach the simulation.

Covers the translation (presets / exact cell sizes / rejection of
anisotropic specs), the openEMS preparation with and without a spec
(without: legacy grid, byte-identical to the pre-MeshSpec driver; with:
the spec's cell in the driver's fine region and recorded in
``openems_model.json``), and the adapter passthrough.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from textlayout import build_default_workflow
from textlayout.mesh import MeshSpec, cpw_fdtd_defaults, fdtd_grid_from_spec
from textlayout.mesh.classification import MeshThresholds, classify
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.adapters import OpenEMSAdapter
from textlayout.simulation.open_source import (
    _mesh_fdtd_grid,
    prepare_cpw_openems,
    prepare_resonator_openems,
)

# 02 CPW: width 10 um, gap 6 um, length 1000 um -> edge rule 2 um,
# coarse default 40 um, air default 300 um.
CPW_SPEC = LayoutSpec(
    component="CPW",
    parameters={
        "length_um": 1000.0,
        "center_width_um": 10.0,
        "gap_um": 6.0,
        "ground_width_um": 50.0,
    },
    target={"frequency_ghz": 6.0},
)


def _cpw_geometry():
    workflow = build_default_workflow()
    result = workflow.run(CPW_SPEC, formats=())
    assert result.report.passed
    return result.geometry, workflow.technology(CPW_SPEC.technology)


def _resonator_spec() -> LayoutSpec:
    root = Path(__file__).resolve().parents[2]
    data = json.loads(
        (root / "examples" / "benchmarks" / "04_quarter_wave_resonator" / "layout.json").read_text(
            encoding="utf-8"
        )
    )
    return LayoutSpec.model_validate(data)


def _resonator_geometry():
    spec = _resonator_spec()
    workflow = build_default_workflow()
    result = workflow.run(spec, formats=())
    assert result.report.passed
    return spec, result.geometry, workflow.technology(spec.technology)


def _fine_spec() -> MeshSpec:
    return MeshSpec.from_preset("fine", frequency_ghz=6.0, smallest_feature_um=6.0)


# -- translation -----------------------------------------------------------


def test_fdtd_grid_presets_derive_cells() -> None:
    edge_rule, coarse_default, air_default = cpw_fdtd_defaults(10.0, 6.0, 1000.0)
    assert (edge_rule, coarse_default, air_default) == (2.0, 40.0, 300.0)
    cases = {"coarse": 6.0, "medium": 2.0, "fine": 1.2}
    for preset, cell in cases.items():
        spec = MeshSpec.from_preset(
            preset,
            frequency_ghz=6.0,
            smallest_feature_um=6.0,  # type: ignore[arg-type]
        )
        assert spec.cell_size_um == pytest.approx(cell)
        grid = fdtd_grid_from_spec(
            spec,
            coarse_default_um=coarse_default,
            air_default_um=air_default,
            edge_rule_um=edge_rule,
        )
        assert grid.fine_um == pytest.approx(cell)
        assert grid.coarse_um == pytest.approx(40.0)
        assert grid.air_um == pytest.approx(300.0)
        if preset == "coarse":
            # 6 um is coarser than the 2 um edge rule: warned, not repaired.
            assert any("coarser than the geometry edge rule" in w for w in grid.warnings)
        else:
            assert grid.warnings == ()


def test_fdtd_grid_exact_cell_is_adopted() -> None:
    spec = MeshSpec(preset="custom", cell_size_um=3.5, frequency_ghz=6.0, smallest_feature_um=6.0)
    grid = fdtd_grid_from_spec(spec, coarse_default_um=40.0, air_default_um=300.0, edge_rule_um=2.0)
    assert grid.fine_um == 3.5
    assert grid.coarse_um == 40.0
    assert grid.air_um == 300.0
    assert any("coarser than the geometry edge rule" in w for w in grid.warnings)


def test_fdtd_grid_coarse_spec_coarsens_every_region() -> None:
    spec = MeshSpec(preset="custom", cell_size_um=500.0, frequency_ghz=6.0, smallest_feature_um=6.0)
    grid = fdtd_grid_from_spec(spec, coarse_default_um=40.0, air_default_um=300.0, edge_rule_um=2.0)
    assert (grid.fine_um, grid.coarse_um, grid.air_um) == (500.0, 500.0, 500.0)
    assert classify(spec, MeshThresholds()).label == "coarse"


def test_fdtd_grid_rejects_anisotropic_spec() -> None:
    spec = MeshSpec(
        preset="custom",
        cell_size_um=50.0,
        cell_size_x_um=100.0,
        frequency_ghz=6.0,
        smallest_feature_um=6.0,
    )
    with pytest.raises(ValueError, match="Anisotropic mesh"):
        fdtd_grid_from_spec(spec, coarse_default_um=40.0, air_default_um=300.0)


def test_fdtd_grid_warns_below_half_micron() -> None:
    spec = MeshSpec(preset="custom", cell_size_um=0.1, frequency_ghz=6.0, smallest_feature_um=6.0)
    grid = fdtd_grid_from_spec(spec, coarse_default_um=40.0, air_default_um=300.0, edge_rule_um=2.0)
    assert grid.fine_um == 0.1
    assert any("below 0.5 um" in w for w in grid.warnings)


def test_fdtd_grid_unsupported_component_raises() -> None:
    idc = LayoutSpec(component="IDC", parameters={"capacitance_pf": 0.6})
    with pytest.raises(ValueError, match="cannot drive an FDTD grid"):
        _mesh_fdtd_grid(idc, _fine_spec())


# -- openEMS preparation -----------------------------------------------------


def test_prepare_cpw_without_mesh_keeps_legacy_grid(tmp_path: Path) -> None:
    geometry, tech = _cpw_geometry()
    out = tmp_path / "nomesh"
    result = prepare_cpw_openems(CPW_SPEC, geometry, tech, out)
    assert result.status == "input_files_prepared"
    driver = (out / "openems_model.m").read_text(encoding="utf-8")
    # Legacy geometry-derived grid, unchanged from the pre-MeshSpec driver.
    assert "mesh.x = SmoothMeshLines([-500 0 500], 40, 1.4, 0);" in driver
    assert (
        "mesh.y = SmoothMeshLines([4.33333333 6.33333333 9.66666667 11.6666667], 2, 1.3, 0);"
        in driver
    )
    assert "mesh.z = SmoothMeshLines([482 500 518], 2, 1.3, 0);" in driver
    model = json.loads((out / "openems_model.json").read_text(encoding="utf-8"))
    assert "mesh" not in model


def test_prepare_cpw_with_mesh_adopts_spec(tmp_path: Path) -> None:
    geometry, tech = _cpw_geometry()
    out = tmp_path / "fine"
    result = prepare_cpw_openems(CPW_SPEC, geometry, tech, out, mesh=_fine_spec())
    assert result.status == "input_files_prepared"
    driver = (out / "openems_model.m").read_text(encoding="utf-8")
    # The fine preset cell (1.2 um) governs the fine region; coarse/air
    # regions keep their defaults.
    assert "mesh.y = SmoothMeshLines([4.6 5.8 10.2 11.4], 1.2, 1.3, 0);" in driver
    assert "mesh.z = SmoothMeshLines([482 500 518], 1.2, 1.3, 0);" in driver
    assert "mesh.x = SmoothMeshLines([-500 0 500], 40, 1.4, 0);" in driver
    assert "mesh.x = SmoothMeshLines([-2500 mesh.x 2500], 300, 1.4, 0);" in driver
    model = json.loads((out / "openems_model.json").read_text(encoding="utf-8"))
    mesh_block = model["mesh"]
    assert mesh_block["spec"]["cell_size_um"] == 1.2
    assert mesh_block["spec"]["preset"] == "fine"
    assert mesh_block["fdtd_grid_um"]["fine_um"] == 1.2
    assert mesh_block["fdtd_grid_um"]["coarse_um"] == 40.0
    assert mesh_block["fdtd_grid_um"]["air_um"] == 300.0
    assert mesh_block["classification"]["label"] == "medium"  # no GCI: capped


def test_prepare_cpw_with_coarse_mesh_warns_and_adopts(tmp_path: Path) -> None:
    geometry, tech = _cpw_geometry()
    spec = MeshSpec(preset="custom", cell_size_um=50.0, frequency_ghz=6.0, smallest_feature_um=6.0)
    out = tmp_path / "coarse"
    result = prepare_cpw_openems(CPW_SPEC, geometry, tech, out, mesh=spec)
    assert result.status == "input_files_prepared"
    driver = (out / "openems_model.m").read_text(encoding="utf-8")
    assert (
        "mesh.y = SmoothMeshLines([-11.6666667 38.3333333 -22.3333333 27.6666667], 50, 1.3, 0);"
        in driver
    )
    assert "mesh.x = SmoothMeshLines([-500 0 500], 50, 1.4, 0);" in driver
    assert any("classification is coarse" in w for w in result.warnings)
    model = json.loads((out / "openems_model.json").read_text(encoding="utf-8"))
    assert model["mesh"]["classification"]["label"] == "coarse"


def test_prepare_resonator_with_mesh_adopts_spec(tmp_path: Path) -> None:
    spec, geometry, tech = _resonator_geometry()
    out = tmp_path / "resonator"
    result = prepare_resonator_openems(spec, geometry, tech, out, mesh=_fine_spec())
    assert result.status == "input_files_prepared"
    driver = (out / "openems_model.m").read_text(encoding="utf-8")
    assert "mesh.z = SmoothMeshLines([-18 0 18], 1.2, 1.3, 0);" in driver
    model = json.loads((out / "openems_model.json").read_text(encoding="utf-8"))
    assert model["mesh"]["fdtd_grid_um"]["fine_um"] == 1.2
    assert model["mesh"]["fdtd_grid_um"]["coarse_um"] == 20.0


def test_prepare_resonator_without_mesh_keeps_legacy_grid(tmp_path: Path) -> None:
    spec, geometry, tech = _resonator_geometry()
    out = tmp_path / "resonator-legacy"
    result = prepare_resonator_openems(spec, geometry, tech, out)
    assert result.status == "input_files_prepared"
    driver = (out / "openems_model.m").read_text(encoding="utf-8")
    assert "mesh.z = SmoothMeshLines([-18 0 18], 2, 1.3, 0);" in driver
    model = json.loads((out / "openems_model.json").read_text(encoding="utf-8"))
    assert "mesh" not in model


def test_openems_adapter_passes_mesh_spec(tmp_path: Path) -> None:
    geometry, tech = _cpw_geometry()
    adapter = OpenEMSAdapter("CPW", mesh_spec=_fine_spec())
    out = tmp_path / "adapter"
    result = adapter.prepare(CPW_SPEC, geometry, tech, out)
    assert result.status == "input_files_prepared"
    driver = (out / "openems_model.m").read_text(encoding="utf-8")
    assert "1.2, 1.3, 0" in driver

    plain = OpenEMSAdapter("CPW")
    out2 = tmp_path / "adapter-plain"
    plain.prepare(CPW_SPEC, geometry, tech, out2)
    legacy = (out2 / "openems_model.m").read_text(encoding="utf-8")
    assert (
        "mesh.y = SmoothMeshLines([4.33333333 6.33333333 9.66666667 11.6666667], 2, 1.3, 0);"
        in legacy
    )
