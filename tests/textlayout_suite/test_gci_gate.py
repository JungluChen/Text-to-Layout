"""The GCI gate (F3): a Palace frequency is verified only on a converged ladder.

Passing anchor: the TE101 cavity ladder, read verbatim from the committed
``eig_N6/N12/N24.csv`` files (h in mm, f in GHz). Failing anchors: a
two-point ladder (no GCI exists), a ladder whose GCI is at/above 0.5%, and
a ladder whose reference lies outside the GCI band. The Gap-1 S3 case --
two executed points, no GCI -- must stay REDUCED_SCALE_EXECUTED.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from textlayout.evidence.canonical import load_canonical
from textlayout.simulation.convergence_order import GridLevel
from textlayout.simulation.gci_gate import assess_gci_gate
from textlayout.solvers.palace.benchmark_sqdmetal import _compare, load_spec

ROOT = Path(__file__).resolve().parents[2]
SPEC_DIR = ROOT / "benchmarks" / "papers" / "SQDMetal_2025"

#: TE101 ladder, verbatim from examples/solver_benchmarks/palace_cavity_te101:
#: N=6/12/24, h = 5.88848 / 2.94424 / 1.47212 mm, fundamental mode only.
TE101_LADDER = [
    GridLevel(characteristic_length=5.88848, value=6.021133625145),
    GridLevel(characteristic_length=2.94424, value=6.005732649802),
    GridLevel(characteristic_length=1.47212, value=6.001456051043),
]


def _gate_problems_module():
    spec = importlib.util.spec_from_file_location(
        "build_palace_benchmark_evidence",
        ROOT / "scripts" / "build_palace_benchmark_evidence.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestTe101PassingAnchor:
    def test_the_te101_ladder_passes_the_gate(self) -> None:
        gate = assess_gci_gate(TE101_LADDER, reference_ghz=6.0, expected_order=2.0)
        assert gate.verdict == "PHYSICS_VERIFIED"
        assert gate.gci_percent == pytest.approx(0.034243, abs=1e-6)
        assert gate.observed_order == pytest.approx(1.848486, abs=1e-6)
        assert gate.reference_within_gci_band is True
        assert gate.extrapolated_ghz == pytest.approx(5.999811977, abs=1e-6)
        assert gate.n_levels == 3

    def test_the_stored_te101_record_claims_verified_and_passes(self) -> None:
        record = load_canonical(
            ROOT / "examples" / "solver_benchmarks" / "palace_cavity_te101"
            / "evidence" / "frequency_canonical.json"
        )
        assert record.status.value == "PHYSICS_VERIFIED"
        gate = assess_gci_gate(TE101_LADDER, reference_ghz=6.0, expected_order=2.0)
        assert gate.verdict == "PHYSICS_VERIFIED"
        assert any("GCI gate (F3): PHYSICS_VERIFIED" in note for note in
                   (record.convergence.notes if record.convergence else []))


class TestInsufficientLevels:
    def test_two_points_have_no_gci(self) -> None:
        # Gap 1's exact situation: two executed S3 points, no third.
        gate = assess_gci_gate(TE101_LADDER[:2], reference_ghz=6.0, expected_order=2.0)
        assert gate.verdict == "INSUFFICIENT_LEVELS"
        assert gate.gci_percent is None
        assert gate.n_levels == 2

    def test_one_point_has_no_gci(self) -> None:
        gate = assess_gci_gate(TE101_LADDER[:1], reference_ghz=6.0, expected_order=2.0)
        assert gate.verdict == "INSUFFICIENT_LEVELS"


class TestUnconvergedAnchors:
    def test_a_gci_at_or_above_half_a_percent_fails(self) -> None:
        # Uniform ratio 2, observed order exactly 2, but the finest change
        # is large: GCI 0.519% -- the gate is the threshold, not the order.
        ladder = [
            GridLevel(characteristic_length=4.0, value=6.40),
            GridLevel(characteristic_length=2.0, value=6.10),
            GridLevel(characteristic_length=1.0, value=6.025),
        ]
        gate = assess_gci_gate(ladder, reference_ghz=6.0, expected_order=2.0)
        assert gate.verdict == "UNCONVERGED"
        assert gate.gci_percent is not None and gate.gci_percent >= 0.5
        assert gate.observed_order == pytest.approx(2.0, abs=1e-9)

    def test_an_oscillatory_sequence_fails(self) -> None:
        ladder = [
            GridLevel(characteristic_length=4.0, value=6.02),
            GridLevel(characteristic_length=2.0, value=6.06),
            GridLevel(characteristic_length=1.0, value=6.03),
        ]
        gate = assess_gci_gate(ladder, reference_ghz=6.0, expected_order=2.0)
        assert gate.verdict == "UNCONVERGED"
        assert gate.gci_percent is None or gate.gci_percent >= 0.5

    def test_a_reference_outside_the_gci_band_fails(self) -> None:
        # Same passing ladder, wrong reference: 6.1 GHz is far outside the
        # +/-0.0021 GHz GCI band around 6.001456 GHz.
        gate = assess_gci_gate(TE101_LADDER, reference_ghz=6.1, expected_order=2.0)
        assert gate.verdict == "UNCONVERGED"
        assert gate.reference_within_gci_band is False
        assert gate.gci_percent == pytest.approx(0.034243, abs=1e-6)

    def test_a_non_refined_ladder_is_unconverged_not_a_crash(self) -> None:
        ladder = [
            GridLevel(characteristic_length=2.0, value=6.01),
            GridLevel(characteristic_length=2.0, value=6.005),
            GridLevel(characteristic_length=1.0, value=6.001),
        ]
        gate = assess_gci_gate(ladder, reference_ghz=6.0, expected_order=2.0)
        assert gate.verdict == "UNCONVERGED"

    def test_bad_inputs_are_caller_errors(self) -> None:
        with pytest.raises(ValueError, match="gci_threshold_percent must be positive"):
            assess_gci_gate(TE101_LADDER, reference_ghz=6.0, gci_threshold_percent=0.0)
        with pytest.raises(ValueError, match="reference_ghz must be finite"):
            assess_gci_gate(TE101_LADDER, reference_ghz=-6.0)


class TestGateCheckOnStoredRecords:
    def test_a_verified_claim_with_a_failing_gate_is_a_problem(self) -> None:
        module = _gate_problems_module()
        record = load_canonical(
            ROOT / "examples" / "solver_benchmarks" / "palace_cavity_te101"
            / "evidence" / "frequency_canonical.json"
        )
        path = (
            ROOT / "examples" / "solver_benchmarks" / "palace_cavity_te101"
            / "evidence" / "frequency_canonical.json"
        )
        failing = assess_gci_gate(TE101_LADDER, reference_ghz=6.1, expected_order=2.0)
        problems = module._gate_problems({path: record}, {path: failing})
        assert len(problems) == 1
        assert "PHYSICS_VERIFIED" in problems[0] and "UNCONVERGED" in problems[0]

    def test_a_verified_claim_with_no_gate_assessment_is_a_problem(self) -> None:
        module = _gate_problems_module()
        record = load_canonical(
            ROOT / "examples" / "solver_benchmarks" / "palace_cavity_te101"
            / "evidence" / "frequency_canonical.json"
        )
        path = (
            ROOT / "examples" / "solver_benchmarks" / "palace_cavity_te101"
            / "evidence" / "frequency_canonical.json"
        )
        problems = module._gate_problems({path: record}, {})
        assert len(problems) == 1
        assert "no GCI gate assessment" in problems[0]

    def test_a_passing_gate_is_not_a_problem(self) -> None:
        module = _gate_problems_module()
        record = load_canonical(
            ROOT / "examples" / "solver_benchmarks" / "palace_cavity_te101"
            / "evidence" / "frequency_canonical.json"
        )
        path = (
            ROOT / "examples" / "solver_benchmarks" / "palace_cavity_te101"
            / "evidence" / "frequency_canonical.json"
        )
        passing = assess_gci_gate(TE101_LADDER, reference_ghz=6.0, expected_order=2.0)
        assert module._gate_problems({path: record}, {path: passing}) == []


def _s3_results(points: list[dict]) -> dict:
    return {
        "s3_transmon_resonator": {
            "geometry_notes": [],
            "points": points,
            "capacitance": None,
            "mesh_generated": True,
        }
    }


def _point(scale: float, freqs: list[float], dof: int) -> dict:
    return {
        "mesh_scale": scale,
        "status": "EXECUTED",
        "frequencies_ghz": freqs,
        "dof": dof,
        "dof_estimate": dof,
    }


class TestGap1ComparisonGate:
    def test_gap1_two_points_have_no_gci(self) -> None:
        # Recorded Gap-1 run 1 values (parity report): scale 14 (606,088
        # DoF) and scale 10 (878,480 DoF). Two points, no GCI: the verdict
        # stays "not parity" and the status stays REDUCED_SCALE_EXECUTED.
        spec, expected = load_spec(SPEC_DIR)
        results = _s3_results(
            [
                _point(14.0, [5.917179, 8.885496], 606088),
                _point(10.0, [6.015455, 9.192220], 878480),
            ]
        )
        comparison = _compare(results, expected, spec, solver_order=2)
        assert len(comparison["eigenmode"]) == 2
        for entry in comparison["eigenmode"]:
            assert entry["gci_gate"]["verdict"] == "INSUFFICIENT_LEVELS"
            assert entry["gci_gate"]["n_levels"] == 2
        assert comparison["replicated"] is False

    def test_a_three_point_converged_ladder_passes_through_compare(self) -> None:
        # Synthetic p=4 ladder to the paper values (6.225 / 9.507 GHz):
        # f = f_ref - 0.001 * m^4 with m = h/7 um, scales 14/7/3.5.
        # The fixture proves the gate *can* pass through _compare; the
        # frequencies themselves are constructed, not measured.
        spec, expected = load_spec(SPEC_DIR)
        results = _s3_results(
            [
                _point(14.0, [5.969, 9.251], 600000),
                _point(7.0, [6.209, 9.491], 1200000),
                _point(3.5, [6.224, 9.506], 2400000),
            ]
        )
        comparison = _compare(results, expected, spec, solver_order=2)
        for entry in comparison["eigenmode"]:
            assert entry["gci_gate"]["verdict"] == "PHYSICS_VERIFIED"
            assert entry["gci_gate"]["gci_percent"] is not None
            assert entry["gci_gate"]["gci_percent"] < 0.5
            assert entry["gci_gate"]["reference_within_gci_band"] is True

    def test_an_unresolved_crossing_point_is_excluded_from_the_fit(self) -> None:
        spec, expected = load_spec(SPEC_DIR)
        results = _s3_results(
            [
                _point(14.0, [5.917179, 8.885496], 606088),
                {
                    **_point(10.0, [6.015455, 9.192220], 878480),
                    "mode_tracking": "MODE_CROSSING_UNRESOLVED",
                    "mode_tracking_reason": "MODE_CROSSING_UNRESOLVED: synthetic",
                },
            ]
        )
        comparison = _compare(results, expected, spec, solver_order=2)
        # Only the first point is usable: single-point entries, no fit.
        for entry in comparison["eigenmode"]:
            assert "extrapolated_ghz" not in entry
            assert entry.get("single_point_ghz") is not None

    def test_an_insufficient_levels_gate_blocks_replication(self) -> None:
        # Codex PR #136: one in-tolerance, high-DoF S3 point plus an
        # in-tolerance Nb anchor must NOT publish REPLICATED while every
        # GCI gate reports INSUFFICIENT_LEVELS.
        spec, expected = load_spec(SPEC_DIR)
        results = {
            **_s3_results([_point(14.0, [6.225, 9.507], 10_000_000)]),
            **_nb_results([_point(14.0, [6.529], 1_000_000)]),
        }
        comparison = _compare(results, expected, spec, solver_order=2)
        assert all(
            entry["within_0p5_percent"]
            for entry in comparison["eigenmode"] + comparison["nb_anchor"]
        )
        for entry in comparison["eigenmode"] + comparison["nb_anchor"]:
            assert entry["gci_gate"]["verdict"] == "INSUFFICIENT_LEVELS"
        assert comparison["replicated"] is False

    def test_passing_gates_allow_replication(self) -> None:
        # Same in-tolerance shape, but every GCI gate passes, so REPLICATED
        # is allowed. Synthetic p=4 ladders: f = f_ref - 0.0001 * (h/7)^4
        # with h = 2 * mesh_scale, so the errors run 256:16:1 and the
        # observed order is 4; the DoFs grow x8 per halved mesh (3D), so
        # the DoF^(-1/3) fit extrapolates within 0.5% of the paper values.
        # The frequencies themselves are constructed, not measured.
        spec, expected = load_spec(SPEC_DIR)
        results = {
            **_s3_results(
                [
                    _point(14.0, [6.1994, 9.4814], 600_000),
                    _point(7.0, [6.2234, 9.5054], 4_800_000),
                    _point(3.5, [6.2249, 9.5069], 38_400_000),
                ]
            ),
            **_nb_results(
                [
                    _point(14.0, [6.5034], 600_000),
                    _point(7.0, [6.5274], 4_800_000),
                    _point(3.5, [6.5289], 38_400_000),
                ]
            ),
        }
        comparison = _compare(results, expected, spec, solver_order=2)
        for entry in comparison["eigenmode"] + comparison["nb_anchor"]:
            assert entry["gci_gate"]["verdict"] == "PHYSICS_VERIFIED"
        assert comparison["replicated"] is True


def _nb_results(points: list[dict]) -> dict:
    return {
        "nb1": {
            "geometry_notes": [],
            "points": points,
            "capacitance": None,
            "mesh_generated": True,
        }
    }
