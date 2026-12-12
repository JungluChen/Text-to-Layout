"""Multi-layer dielectric stacks for the openEMS geometry builder (F8).

The stack input is validated (eps_r >= 1, tan_delta >= 0, thickness > 0),
laid out bottom-to-top, and rendered into the Octave driver as one material
box per layer. Without a stack the driver renders exactly as before.
The Goppl anchor stack is Si 500 um (eps 11.6) + SiO2 0.55 um (eps 3.9).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from textlayout import build_default_workflow
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.adapters import OpenEMSAdapter
from textlayout.simulation.dielectric_stack import (
    DielectricLayer,
    render_stack_material_octave,
    stack_boxes,
    stack_total_thickness_um,
    validate_stack,
)
from textlayout.simulation.open_source import prepare_cpw_openems

#: Goppl 2008 two-layer stack: Si bulk + 550 nm thermal oxide (F5(d)/F8).
GOPPL_STACK = [
    DielectricLayer(epsilon_r=11.6, tan_delta=0.0, thickness_um=500.0),
    DielectricLayer(epsilon_r=3.9, tan_delta=0.0, thickness_um=0.55),
]


def _cpw_spec() -> LayoutSpec:
    return LayoutSpec(
        component="CPW",
        parameters={
            "length_um": 1000.0,
            "center_width_um": 10.0,
            "gap_um": 6.0,
            "ground_width_um": 100.0,
        },
        target={"frequency_ghz": 5.0},
    )


def _prepared(tmp_path: Path, **kwargs):
    spec = _cpw_spec()
    workflow = build_default_workflow()
    layout_res = workflow.run(spec, formats=())
    assert layout_res.report.passed
    tech = workflow.technology(spec.technology)
    out_dir = tmp_path / "openems_cpw"
    result = prepare_cpw_openems(spec, layout_res.geometry, tech, out_dir, **kwargs)
    driver = (out_dir / "openems_model.m").read_text(encoding="utf-8")
    model = json.loads((out_dir / "openems_model.json").read_text(encoding="utf-8"))
    return result, driver, model


class TestStackValidation:
    def test_empty_stack_rejected(self) -> None:
        with pytest.raises(ValueError, match="at least one layer"):
            validate_stack([])

    def test_epsilon_below_one_rejected(self) -> None:
        with pytest.raises(ValueError, match="epsilon_r"):
            DielectricLayer(epsilon_r=0.5, tan_delta=0.0, thickness_um=500.0)

    def test_negative_loss_rejected(self) -> None:
        with pytest.raises(ValueError, match="tan_delta"):
            DielectricLayer(epsilon_r=11.6, tan_delta=-0.01, thickness_um=500.0)

    def test_non_positive_thickness_rejected(self) -> None:
        with pytest.raises(ValueError, match="thickness_um"):
            DielectricLayer(epsilon_r=11.6, tan_delta=0.0, thickness_um=0.0)

    def test_goppl_stack_total_thickness(self) -> None:
        assert stack_total_thickness_um(GOPPL_STACK) == pytest.approx(500.55)

    def test_boxes_stack_bottom_to_top(self) -> None:
        boxes = stack_boxes(GOPPL_STACK, z_base_um=0.0)
        assert [box.name for box in boxes] == ["substrate_layer_1", "substrate_layer_2"]
        assert boxes[0].z_min_um == 0.0 and boxes[0].z_max_um == 500.0
        assert boxes[1].z_min_um == 500.0 and boxes[1].z_max_um == pytest.approx(500.55)
        assert boxes[0].epsilon_r == 11.6 and boxes[1].epsilon_r == 3.9

    def test_lossy_layer_renders_kappa_not_tand(self) -> None:
        # Codex PR #136: CSXCAD's material XML reader reads Epsilon, Mue,
        # Kappa, Sigma, Density -- not TanD -- so a lossy layer must carry
        # its loss as electric conductivity Kappa at an explicit reference
        # frequency: sigma = 2*pi*f*eps0*epsr*tan_delta.
        boxes = stack_boxes(
            [DielectricLayer(epsilon_r=3.9, tan_delta=0.001, thickness_um=0.55)],
            z_base_um=0.0,
        )
        lines = render_stack_material_octave(boxes, reference_frequency_hz=5.0e9)
        assert not any("TanD" in line for line in lines)
        kappa_lines = [line for line in lines if "'Kappa'" in line]
        assert len(kappa_lines) == 1
        value = float(kappa_lines[0].split("'Kappa',")[1].strip().rstrip(");"))
        assert value == pytest.approx(0.0010848, rel=1e-4)

    def test_lossless_layer_renders_no_kappa(self) -> None:
        lines = render_stack_material_octave(
            stack_boxes(GOPPL_STACK, z_base_um=0.0), reference_frequency_hz=5.0e9
        )
        assert not any("TanD" in line for line in lines)
        assert not any("Kappa" in line for line in lines)
        assert any("'Epsilon', 3.9" in line for line in lines)


class TestStackRendering:
    def test_no_stack_renders_single_layer_as_before(self, tmp_path: Path) -> None:
        _, driver, model = _prepared(tmp_path)
        assert model["dielectric_stack"] is None
        assert model["mesh_scale"] == 1.0
        assert "CSX = AddMaterial(CSX, 'substrate');" in driver
        assert "'Epsilon', 11.9" in driver  # default generic_2metal technology
        assert "substrate_layer_" not in driver

    def test_goppl_stack_renders_two_boxes(self, tmp_path: Path) -> None:
        _, driver, model = _prepared(tmp_path, dielectric_stack=GOPPL_STACK)
        assert model["dielectric_stack"] == [
            {"epsilon_r": 11.6, "tan_delta": 0.0, "thickness_um": 500.0},
            {"epsilon_r": 3.9, "tan_delta": 0.0, "thickness_um": 0.55},
        ]
        assert "CSX = AddMaterial(CSX, 'substrate_layer_1');" in driver
        assert "CSX = AddMaterial(CSX, 'substrate_layer_2');" in driver
        assert "'Epsilon', 11.6" in driver and "'Epsilon', 3.9" in driver
        # Si box spans z 0..500, oxide box z 500..500.55, metal at 500.55.
        assert "AddBox(CSX, 'substrate_layer_1', 0, [-500 -" in driver
        assert "500.55" in driver
        assert "CSX = AddMaterial(CSX, 'substrate');" not in driver

    def test_lossy_stack_renders_kappa_in_driver(self, tmp_path: Path) -> None:
        # Codex PR #136: the loss reaches the generated driver as Kappa
        # (at the spec's 5 GHz target), never as the unsupported TanD.
        stack = [DielectricLayer(epsilon_r=3.9, tan_delta=0.001, thickness_um=0.55)]
        _, driver, _ = _prepared(tmp_path, dielectric_stack=stack)
        assert "TanD" not in driver
        assert "'Kappa'" in driver
        assert "f_ref = 5000000000 Hz" in driver  # the spec's 5 GHz target

    def test_mesh_scale_refines_the_edge_resolution(self, tmp_path: Path) -> None:
        _, driver_1, model_1 = _prepared(tmp_path / "scale1", mesh_scale=1.0)
        _, driver_2, model_2 = _prepared(tmp_path / "scale2", mesh_scale=2.0)
        assert model_1["mesh_scale"] == 1.0 and model_2["mesh_scale"] == 2.0
        # Edge resolution for gap 6 / width 10 is 2 um at scale 1, 1 um at 2.
        assert "], 2, 1.3, 0);" in driver_1
        assert "], 1, 1.3, 0);" in driver_2

    def test_bad_mesh_scale_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="mesh_scale"):
            _prepared(tmp_path, mesh_scale=0.0)


class TestAdapterThreading:
    def test_adapter_passes_stack_and_scale_to_prepare(self, tmp_path: Path) -> None:
        spec = _cpw_spec()
        workflow = build_default_workflow()
        layout_res = workflow.run(spec, formats=())
        assert layout_res.report.passed
        tech = workflow.technology(spec.technology)
        adapter = OpenEMSAdapter(
            "CPW",
            dielectric_stack=tuple(GOPPL_STACK),
            mesh_scale=2.0,
        )
        out_dir = tmp_path / "openems_cpw"
        adapter.prepare(spec, layout_res.geometry, tech, out_dir)
        driver = (out_dir / "openems_model.m").read_text(encoding="utf-8")
        model = json.loads((out_dir / "openems_model.json").read_text(encoding="utf-8"))
        assert "substrate_layer_2" in driver
        assert model["mesh_scale"] == 2.0
        assert model["dielectric_stack"][1]["epsilon_r"] == 3.9

    def test_adapter_defaults_are_single_layer_scale_one(self) -> None:
        adapter = OpenEMSAdapter("CPW")
        assert adapter.dielectric_stack is None
        assert adapter.mesh_scale == 1.0
