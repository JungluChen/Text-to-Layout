"""Report honesty: a report must never claim a solver executed unless one did.

Regression test for the 05_quarter_wave_resonator_6ghz report.md
contradiction: the "What is verified" section claimed
"Geometry-level resonance_frequency output was parsed from an executed
solver" while the committed S2P was 401/401 NaN and no value had been
extracted (the 3.0 GHz figure was the sweep edge returned by an argmin
over all-NaN magnitudes, since withdrawn). The generator fix gates that
claim — and the "Solver executed: yes" line — on solver-backed evidence
status plus a finite extracted value, not on the mere presence of a value.
"""

from __future__ import annotations

from pathlib import Path

from scripts.generate_showcase_examples import EXAMPLES
from textlayout.evidence import EvidenceStatus, QuantityEvidence
from textlayout.generators.resonator import QuarterWaveResonatorGenerator
from textlayout.models import LayerInfo, Technology
from textlayout.prompt import DesignIntent
from textlayout.research.models import ResearchReport
from textlayout.schemas.dsl import LayoutSpec, QuarterWaveResonatorSpec
from textlayout.verification.report import VerificationReport
from textlayout.workflows.from_text import (
    _has_solver_backed_extraction,
    render_jpa_report,
)
from textlayout.workflows.generate import GenerateResult

EXECUTED_CLAIM = "output was parsed from an executed solver"

SILICON = Technology(
    name="generic_2metal",
    layers={"M1": LayerInfo("M1", 1)},
    substrate_epsilon_r=11.9,
)


def _resonator_result() -> GenerateResult:
    spec = LayoutSpec(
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
    params = QuarterWaveResonatorSpec.model_validate(spec.parameters)
    geometry = QuarterWaveResonatorGenerator().generate(params, SILICON, (0.0, 0.0))
    return GenerateResult(
        spec=spec,
        geometry=geometry,
        report=VerificationReport(component="QuarterWaveResonator"),
        research=ResearchReport(
            component="QuarterWaveResonator",
            model_name="quarter-wave CPW hanger (Simons/Pozar initial model)",
            analytical_estimates={"target_frequency_ghz": 6.0},
        ),
    )


def _render(evidence: QuantityEvidence) -> str:
    intent = DesignIntent(
        prompt="Create a 6 GHz quarter-wave resonator on silicon.",
        component="QuarterWaveResonator",
        target={"frequency_ghz": 6.0},
    )
    result = _resonator_result()
    return render_jpa_report(
        intent,
        result.spec,
        result,
        None,
        evidence,
        {},
        {},
        jpa_sizing=None,
        physics_verified=False,
    )


def test_invalid_simulation_never_claims_executed_solver() -> None:
    """The 05 case: SIMULATION_INVALID evidence must not produce the claim."""
    evidence = QuantityEvidence(
        quantity="resonance_frequency",
        target_value=6.0,
        target_unit="GHz",
        analytical_value=6.0,
        analytical_model="Quarter-wave CPW hanger (Simons/Pozar initial model)",
        solver="openEMS",
        status=EvidenceStatus.SIMULATION_INVALID,
    )
    assert not _has_solver_backed_extraction(evidence)
    report = _render(evidence)
    assert EXECUTED_CLAIM not in report
    assert "- Solver executed: **no**" in report
    assert "no solver result exists" in report


def test_input_prepared_never_claims_executed_solver() -> None:
    evidence = QuantityEvidence(
        quantity="resonance_frequency",
        target_value=6.0,
        target_unit="GHz",
        analytical_value=6.0,
        status=EvidenceStatus.SIMULATION_INPUT_PREPARED,
    )
    assert not _has_solver_backed_extraction(evidence)
    assert EXECUTED_CLAIM not in _render(evidence)


def test_executed_simulation_may_claim_executed_solver(tmp_path: Path) -> None:
    """A genuinely executed run with a finite extracted value keeps the claim."""
    s2p = tmp_path / "openems_result.s2p"
    s2p.write_text("# Hz S RI R 50\n6e9 0.01 0.0 0.9 0.0 0.9 0.0 0.01 0.0\n", encoding="utf-8")
    evidence = QuantityEvidence(
        quantity="resonance_frequency",
        target_value=6.0,
        target_unit="GHz",
        extracted_value=5.97,
        extracted_unit="GHz",
        analytical_value=6.0,
        solver="openEMS",
        parser="textlayout.simulation.runners.extract_resonance_from_touchstone",
        output_files=[str(s2p)],
        status=EvidenceStatus.SIMULATION_EXECUTED,
    )
    assert _has_solver_backed_extraction(evidence)
    report = _render(evidence)
    assert EXECUTED_CLAIM in report
    assert "- Solver executed: **yes**" in report


def test_non_finite_extracted_value_never_claims_executed_solver() -> None:
    """NaN can never be an executed extraction, even if it slips past a caller."""
    evidence = QuantityEvidence.model_construct(
        quantity="resonance_frequency",
        status=EvidenceStatus.SIMULATION_EXECUTED,
        extracted_value=float("nan"),
    )
    assert not _has_solver_backed_extraction(evidence)


def test_02_limitation_no_longer_claims_no_solver_ran() -> None:
    """02 executed openEMS (canonical evidence: PHYSICS_VERIFIED, Z0 49.71 ohm)."""
    example = next(e for e in EXAMPLES if e.id == "02_cpw_50ohm")
    assert "no EM solver was executed" not in example.limitation
    assert "executed" in example.limitation
    assert "49.71" in example.limitation
    assert "fabrication-ready" in example.limitation
