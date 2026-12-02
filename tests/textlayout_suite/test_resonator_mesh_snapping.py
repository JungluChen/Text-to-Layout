"""Resonator (non-CPW) openEMS MeshSnappingGuard.

Regression test for the committed 05_quarter_wave_resonator_6ghz failure:
both lumped ports failed to snap ("Lumped Element snapping failed!
Dimension is: 0"), injected zero energy for the whole run, and the S2P
came out 401/401 NaN. The CPW path already had a MeshSnappingGuard; the
resonator path did not. These tests pin the guard on the resonator path.

The old-geometry numbers come from the committed run's own artifacts
(see DIAGNOSIS.md in the archived example): YLines near the ports were
``... 4909.0633, 4929.0206, 4948.9779 ...`` — no Y line inside the port
interval [4932.4652, 4938.4652] — and the port box was zero-volume
(P1 == P2 in x and z).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from textlayout.generators.resonator import QuarterWaveResonatorGenerator
from textlayout.models import LayerInfo, Technology
from textlayout.schemas.dsl import LayoutSpec, QuarterWaveResonatorSpec
from textlayout.simulation.mesh_snapping import (
    MeshSnappingGuard,
    PortTerminal,
    snap_mesh_lines,
)
from textlayout.simulation.open_source import (
    _render_openems_octave,
    _resonator_mesh_snapping,
    prepare_resonator_openems,
)

#: Port interval of the committed 05 run (feedline y + w/2 .. + w/2 + gap).
OLD_PORT_LOW_UM = 4932.4652
OLD_PORT_HIGH_UM = 4938.4652

#: Coarse Y mesh lines from the committed openems_run/model.xml near the
#: ports: no line falls inside the port interval.
OLD_COARSE_Y_LINES = [
    4866.4652,
    4889.0633,
    4909.0633,
    4929.0206,
    4948.9779,
    4968.9779,
    4988.4652,
]

#: The 05 showcase spec, verbatim from examples/showcase/05.../layout.json.
RESONATOR_05_SPEC = LayoutSpec(
    component="QuarterWaveResonator",
    technology="generic_2metal",
    target={"frequency_ghz": 6.0},
    parameters={
        "center_width_um": 10.0,
        "gap_um": 6.0,
        "length_um": 4918.4652,
        "coupling_gap_um": 4.0,
    },
    origin=[0.0, 0.0],
)

SILICON = Technology(
    name="generic_2metal",
    layers={"M1": LayerInfo("M1", 1)},
    substrate_epsilon_r=11.9,
)


def _resonator_05_geometry():
    params = QuarterWaveResonatorSpec.model_validate(
        RESONATOR_05_SPEC.parameters
    )
    return QuarterWaveResonatorGenerator().generate(params, SILICON, (0.0, 0.0))


def test_old_05_port_geometry_fails_pre_guard_check() -> None:
    """The committed 05 mesh has NO line inside the port interval.

    This is the failure the guard must detect: before snapping, the port
    gap spans zero distinct Yee lines, so the zero-volume lumped port
    cannot snap and the run injects no energy.
    """
    guard = MeshSnappingGuard(min_distinct_lines=3)
    assert not guard.verify_gap_span(
        OLD_COARSE_Y_LINES, OLD_PORT_LOW_UM, OLD_PORT_HIGH_UM
    )
    assert [
        y for y in OLD_COARSE_Y_LINES if OLD_PORT_LOW_UM <= y <= OLD_PORT_HIGH_UM
    ] == []


def test_guard_repairs_old_05_port_geometry() -> None:
    """After the guard, the same old mesh spans >= 3 lines in the gap."""
    mesh = {"y": list(OLD_COARSE_Y_LINES)}
    result = snap_mesh_lines(
        mesh,
        [
            PortTerminal(
                port_index=1,
                terminal_low=OLD_PORT_LOW_UM,
                terminal_high=OLD_PORT_HIGH_UM,
                axis="y",
            )
        ],
        min_distinct_lines=3,
    )
    assert result.diagnostics[0].distinct_lines_before == 0
    assert result.diagnostics[0].lines_inserted > 0
    assert result.passed is True
    assert result.diagnostics[0].distinct_lines_after >= 3
    assert len([y for y in mesh["y"] if OLD_PORT_LOW_UM <= y <= OLD_PORT_HIGH_UM]) >= 3


def test_zero_volume_port_gap_is_rejected() -> None:
    """A port whose terminals coincide (zero gap) can never snap."""
    result = snap_mesh_lines(
        {"y": [0.0, 5.0, 10.0]},
        [PortTerminal(port_index=1, terminal_low=5.0, terminal_high=5.0, axis="y")],
        min_distinct_lines=3,
    )
    assert result.passed is False
    assert result.diagnostics[0].lines_inserted == 0
    assert "zero" in result.diagnostics[0].detail


def test_resonator_guard_passes_on_05_geometry() -> None:
    """On the 05 geometry the fine port anchors already span >= 3 lines."""
    geometry = _resonator_05_geometry()
    # Sanity: the generator really puts the ports where DIAGNOSIS.md says.
    assert geometry.ports[0].center == (-250.0, 4927.4652)
    assert geometry.ports[1].center == (250.0, 4927.4652)
    fine_x, fine_y, result = _resonator_mesh_snapping(RESONATOR_05_SPEC, geometry)
    assert result.passed is True
    assert result.diagnostics[0].distinct_lines_before >= 3
    assert result.diagnostics[0].lines_inserted == 0
    # The guard's lines are the ones the renderer must use verbatim.
    assert OLD_PORT_LOW_UM in fine_y and OLD_PORT_HIGH_UM in fine_y
    assert -250.0 in fine_x and 250.0 in fine_x


def test_prepare_resonator_openems_records_mesh_snapping(tmp_path: Path) -> None:
    """prepare_resonator_openems writes a mesh_snapping record, like the CPW path."""
    geometry = _resonator_05_geometry()
    out_dir = tmp_path / "openems_resonator"
    result = prepare_resonator_openems(RESONATOR_05_SPEC, geometry, SILICON, out_dir)
    assert result.status == "input_files_prepared"

    config = json.loads((out_dir / "openems_model.json").read_text(encoding="utf-8"))
    assert config["mesh_snapping"]["passed"] is True
    assert config["mesh_snapping"]["min_distinct_lines"] == 3
    diag = config["mesh_snapping"]["diagnostics"]
    assert len(diag) == 2  # one lumped port per feedline end
    assert all(d["distinct_lines_after"] >= 3 for d in diag)
    assert all(d["passed"] for d in diag)

    driver = (out_dir / "openems_model.m").read_text(encoding="utf-8")
    # The rendered mesh carries the guard lines through the port interval.
    assert "4932.4652" in driver
    assert "4938.4652" in driver
    assert "AddLumpedPort" in driver


def test_resonator_renderer_raises_on_collapsed_port() -> None:
    """A zero-gap lumped port must fail loudly at render time, not in openEMS."""
    geometry = _resonator_05_geometry()
    collapsed_spec = LayoutSpec(
        component="QuarterWaveResonator",
        technology="generic_2metal",
        target={"frequency_ghz": 6.0},
        parameters={
            "center_width_um": 10.0,
            "gap_um": 0.0,  # terminals coincide -> zero-volume port
            "length_um": 4918.4652,
            "coupling_gap_um": 4.0,
        },
        origin=[0.0, 0.0],
    )
    with pytest.raises(ValueError, match="MeshSnappingGuard rejected"):
        _render_openems_octave(collapsed_spec, geometry, SILICON)
