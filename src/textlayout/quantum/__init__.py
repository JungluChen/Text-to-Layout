"""Quantum circuit analysis on top of solver outputs.

:mod:`textlayout.quantum.epr` quantises linear eigenmodes with the
energy-participation-ratio method and persists ``quantum_analysis.json``.
Optional ``scqubits``/``pyEPR`` cross-checks are imported lazily.
:mod:`textlayout.quantum.theory` holds closed-form analytic calculators
(JPA gain, conversion cooperativity, SQUID flux modulation, squeezing /
Caves noise budget) with explicit validity gates.
"""

from textlayout.quantum.epr import (
    QUANTUM_ANALYSIS_SCHEMA,
    JunctionModel,
    ModeEnergy,
    QuantumAnalysis,
    ScqubitsCrossCheck,
    analyze_palace_output,
    embed_in_report,
    epr_from_participations,
    modes_from_palace_output,
    render_quantum_summary,
    write_quantum_analysis,
)
from textlayout.quantum.pipeline import (
    FieldToQubitPipelineResult,
    geometry_from_gds,
    run_field_to_qubit_pipeline,
)
from textlayout.quantum.theory import (
    ConversionResult,
    JpaGainResult,
    SqueezingNoiseResult,
    SquidFluxResult,
    TheoryResult,
    ab_phase_rad,
    conversion_efficiency,
    flux_quantum_wb,
    jpa_gain,
    phase_from_flux_ratio,
    squeezing_noise_budget,
    squid_flux_modulation,
)

__all__ = [
    "ConversionResult",
    "FieldToQubitPipelineResult",
    "JpaGainResult",
    "QUANTUM_ANALYSIS_SCHEMA",
    "JunctionModel",
    "ModeEnergy",
    "QuantumAnalysis",
    "ScqubitsCrossCheck",
    "SqueezingNoiseResult",
    "SquidFluxResult",
    "TheoryResult",
    "ab_phase_rad",
    "analyze_palace_output",
    "conversion_efficiency",
    "embed_in_report",
    "epr_from_participations",
    "flux_quantum_wb",
    "geometry_from_gds",
    "jpa_gain",
    "modes_from_palace_output",
    "phase_from_flux_ratio",
    "render_quantum_summary",
    "run_field_to_qubit_pipeline",
    "squeezing_noise_budget",
    "squid_flux_modulation",
    "write_quantum_analysis",
]
