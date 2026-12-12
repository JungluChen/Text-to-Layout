"""The openEMS GCI gate (F7): promotion needs a >=3-point mesh ladder.

Passing anchors: the TE101 ladder as an f0 ladder (GCI 0.034%) and a
synthetic Z0 ladder (GCI 0.125% < 1%). Failing anchors: a one-point
"ladder" (no GCI exists), a ladder whose GCI is at/above threshold, and an
executed in-tolerance result with no ladder assessed at all -- the
single-mesh case, which F7 refuses to promote.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from textlayout.simulation import SimulationResult
from textlayout.simulation.convergence_order import GridLevel
from textlayout.simulation.openems_evidence import (
    classify,
    write_openems_evidence,
)
from textlayout.simulation.openems_gci_gate import (
    GCI_F0_THRESHOLD_PERCENT,
    GCI_Z0_THRESHOLD_PERCENT,
    assess_openems_gci_gate,
    promotion_allowed,
    single_mesh_note,
)

#: TE101 ladder, verbatim from examples/solver_benchmarks/palace_cavity_te101.
TE101_LADDER = [
    GridLevel(characteristic_length=5.88848, value=6.021133625145),
    GridLevel(characteristic_length=2.94424, value=6.005732649802),
    GridLevel(characteristic_length=1.47212, value=6.001456051043),
]

#: Synthetic Z0 ladder (uniform ratio 2, observed order exactly 2):
#: 50.8 / 50.2 / 50.05 ohm at h = 4 / 2 / 1 um, reference 50.04 ohm.
Z0_LADDER = [
    GridLevel(characteristic_length=4.0, value=50.8),
    GridLevel(characteristic_length=2.0, value=50.2),
    GridLevel(characteristic_length=1.0, value=50.05),
]


def _executed(within: bool, extracted: float, target: float = 50.0) -> SimulationResult:
    return SimulationResult(
        status="executed",
        solver="openEMS+scikit-rf",
        readiness_level=4 if within else 3,
        reason="Extracted characteristic_impedance_ohm from solver-owned result.",
        extracted_quantities={"characteristic_impedance_ohm": extracted},
        target_comparison={
            "quantity": "characteristic_impedance_ohm",
            "extracted": extracted,
            "target": target,
            "error_pct": (extracted - target) / target * 100.0,
            "tolerance_pct": 5.0,
            "within_tolerance": within,
        },
        solver_version="openEMS via Octave frontend",
        runtime_seconds=1000.0,
    )


class TestGateThresholds:
    def test_f0_threshold_is_half_a_percent(self) -> None:
        assert GCI_F0_THRESHOLD_PERCENT == 0.5

    def test_z0_threshold_is_one_percent(self) -> None:
        assert GCI_Z0_THRESHOLD_PERCENT == 1.0

    def test_single_mesh_note_names_the_threshold(self) -> None:
        assert "0.5%" in single_mesh_note("f0")
        assert "1.0%" in single_mesh_note("Z0")
        assert "single-mesh, no GCI" in single_mesh_note("f0")


class TestPassingLadders:
    def test_te101_ladder_passes_as_an_f0_ladder(self) -> None:
        gate = assess_openems_gci_gate(
            TE101_LADDER, quantity="f0", reference=6.0, expected_order=2.0
        )
        assert gate.verdict == "PHYSICS_VERIFIED"
        assert gate.gci_percent == pytest.approx(0.034243, abs=1e-6)
        assert gate.reference_within_gci_band is True
        assert promotion_allowed(gate) is True

    def test_synthetic_z0_ladder_passes(self) -> None:
        gate = assess_openems_gci_gate(
            Z0_LADDER, quantity="Z0", reference=50.04, expected_order=2.0
        )
        assert gate.verdict == "PHYSICS_VERIFIED"
        assert gate.gci_percent == pytest.approx(0.124875, abs=1e-6)
        assert gate.observed_order == pytest.approx(2.0, abs=1e-9)
        assert gate.reference_within_gci_band is True
        assert promotion_allowed(gate) is True


class TestRefusedPromotion:
    def test_one_point_has_no_gci(self) -> None:
        gate = assess_openems_gci_gate(TE101_LADDER[:1], quantity="f0", reference=6.0)
        assert gate.verdict == "INSUFFICIENT_LEVELS"
        assert gate.gci_percent is None
        assert promotion_allowed(gate) is False
        assert promotion_allowed(None) is False

    def test_two_points_have_no_gci(self) -> None:
        gate = assess_openems_gci_gate(TE101_LADDER[:2], quantity="f0", reference=6.0)
        assert gate.verdict == "INSUFFICIENT_LEVELS"

    def test_a_gci_at_or_above_threshold_fails(self) -> None:
        # Uniform ratio 2, observed order exactly 2, finest change large:
        # GCI 0.519% -- the gate is the threshold, not the order.
        ladder = [
            GridLevel(characteristic_length=4.0, value=6.40),
            GridLevel(characteristic_length=2.0, value=6.10),
            GridLevel(characteristic_length=1.0, value=6.025),
        ]
        gate = assess_openems_gci_gate(ladder, quantity="f0", reference=6.0, expected_order=2.0)
        assert gate.verdict == "UNCONVERGED"
        assert gate.gci_percent is not None and gate.gci_percent >= 0.5
        assert promotion_allowed(gate) is False

    def test_a_z0_ladder_above_one_percent_fails(self) -> None:
        # Same shape as the passing Z0 ladder, larger movement: eps21 = 1.5
        # ohm at f1 = 50.5 ohm, observed order exactly 2, GCI 1.238% --
        # above the Z0 threshold (but it would pass the f0 one, which is
        # why the thresholds are per quantity).
        ladder = [
            GridLevel(characteristic_length=4.0, value=58.0),
            GridLevel(characteristic_length=2.0, value=52.0),
            GridLevel(characteristic_length=1.0, value=50.5),
        ]
        gate = assess_openems_gci_gate(ladder, quantity="Z0", reference=50.04, expected_order=2.0)
        assert gate.verdict == "UNCONVERGED"
        assert gate.gci_percent == pytest.approx(1.237624, abs=1e-6)


class TestClassifyGate:
    def test_in_tolerance_without_a_gate_stays_executed(self) -> None:
        # The F7 single-mesh case: executed and within tolerance, but no
        # ladder was assessed, so promotion is refused.
        label, reason = classify(_executed(True, 49.9))
        assert label == "SIMULATION_EXECUTED"
        assert "single-mesh, no GCI" in reason

    def test_in_tolerance_with_a_passing_gate_is_verified(self) -> None:
        gate = assess_openems_gci_gate(
            Z0_LADDER, quantity="Z0", reference=50.04, expected_order=2.0
        )
        label, _ = classify(_executed(True, 49.9), mesh_ladder_gate=gate)
        assert label == "PHYSICS_VERIFIED"

    def test_in_tolerance_with_a_failing_gate_stays_executed(self) -> None:
        ladder = [
            GridLevel(characteristic_length=4.0, value=6.40),
            GridLevel(characteristic_length=2.0, value=6.10),
            GridLevel(characteristic_length=1.0, value=6.025),
        ]
        gate = assess_openems_gci_gate(ladder, quantity="f0", reference=6.0, expected_order=2.0)
        label, reason = classify(_executed(True, 49.9), mesh_ladder_gate=gate)
        assert label == "SIMULATION_EXECUTED"
        assert "UNCONVERGED" in reason

    def test_off_target_with_a_passing_gate_stays_executed(self) -> None:
        gate = assess_openems_gci_gate(
            Z0_LADDER, quantity="Z0", reference=50.04, expected_order=2.0
        )
        label, _ = classify(_executed(False, 30.0), mesh_ladder_gate=gate)
        assert label == "SIMULATION_EXECUTED"


class TestEvidenceReportGate:
    def test_report_without_a_ladder_records_not_assessed(self, tmp_path: Path) -> None:
        import json

        files = write_openems_evidence(
            _executed(True, 49.9),
            tmp_path,
            device_type="CPW feedline",
            target_value=50.0,
            target_unit="ohm",
            stem="cpw_openems_report",
        )
        report = json.loads(Path(files["json"]).read_text(encoding="utf-8"))
        assert report["status"] == "SIMULATION_EXECUTED"
        assert report["mesh_ladder_gate"]["assessed"] is False
        assert report["mesh_ladder_gate"]["verdict"] == "NOT_ASSESSED"
        assert "single-mesh, no GCI" in report["mesh_ladder_gate"]["notes"][0]
        markdown = Path(files["markdown"]).read_text(encoding="utf-8")
        assert "Mesh ladder (F7)" in markdown

    def test_report_with_a_passing_ladder_is_verified(self, tmp_path: Path) -> None:
        import json

        files = write_openems_evidence(
            _executed(True, 49.9),
            tmp_path,
            device_type="CPW feedline",
            target_value=50.0,
            target_unit="ohm",
            stem="cpw_openems_report",
            mesh_ladder=Z0_LADDER,
            mesh_quantity="Z0",
            mesh_reference=50.04,
        )
        report = json.loads(Path(files["json"]).read_text(encoding="utf-8"))
        assert report["status"] == "PHYSICS_VERIFIED"
        assert report["mesh_ladder_gate"]["verdict"] == "PHYSICS_VERIFIED"
        assert report["mesh_ladder_gate"]["gci_percent"] == pytest.approx(0.124875, abs=1e-6)
        assert "known_issue" not in report

    def test_report_with_a_failing_ladder_stays_executed(self, tmp_path: Path) -> None:
        import json

        ladder = [
            GridLevel(characteristic_length=4.0, value=6.40),
            GridLevel(characteristic_length=2.0, value=6.10),
            GridLevel(characteristic_length=1.0, value=6.025),
        ]
        files = write_openems_evidence(
            _executed(True, 49.9),
            tmp_path,
            device_type="CPW feedline",
            target_value=50.0,
            target_unit="ohm",
            stem="cpw_openems_report",
            mesh_ladder=ladder,
            mesh_quantity="f0",
            mesh_reference=6.0,
        )
        report = json.loads(Path(files["json"]).read_text(encoding="utf-8"))
        assert report["status"] == "SIMULATION_EXECUTED"
        assert report["mesh_ladder_gate"]["verdict"] == "UNCONVERGED"
        assert "known_issue" in report
