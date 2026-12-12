"""The GCI gate for openEMS claims (fix F7).

Mirrors the Palace gate (F3, :mod:`textlayout.simulation.gci_gate`) without
duplicating its math: a mesh ladder is assessed by exactly the same
Richardson/GCI procedure, only the promotion thresholds differ -- GCI < 0.5%
for a frequency, GCI < 1% for an impedance. The thresholds are per quantity
because a Z0 extraction carries the port-calibration error on top of the
mesh error, while an f0 is a pure eigenvalue of the discretised domain.

Until a ladder exists, an openEMS number stays ``SIMULATION_EXECUTED``:
the +0.0054% ring-down f0 and the -0.575% Z0 are single-mesh points whose
error bars are unknown, not zero. A one-point "ladder" is refused promotion
by the same verdict the F3 gate returns for fewer than three levels
(``INSUFFICIENT_LEVELS``), never by inventing a bound.
"""

from __future__ import annotations

from typing import Literal

from textlayout.simulation.convergence_order import GridLevel
from textlayout.simulation.gci_gate import GCIGateVerdict as GCIGateVerdict
from textlayout.simulation.gci_gate import assess_gci_gate

#: GCI below which an openEMS frequency may be called verified (F7).
GCI_F0_THRESHOLD_PERCENT = 0.5

#: GCI below which an openEMS impedance may be called verified (F7).
GCI_Z0_THRESHOLD_PERCENT = 1.0

#: Minimum levels for a GCI: three points fit one power law; two cannot
#: separate monotonic from oscillatory behaviour.
MIN_LEVELS = 3

OpenEMSQuantity = Literal["f0", "Z0"]

GCI_THRESHOLDS_PERCENT: dict[OpenEMSQuantity, float] = {
    "f0": GCI_F0_THRESHOLD_PERCENT,
    "Z0": GCI_Z0_THRESHOLD_PERCENT,
}


def gci_threshold_percent(quantity: OpenEMSQuantity) -> float:
    """The F7 GCI threshold for one quantity, in percent."""
    return GCI_THRESHOLDS_PERCENT[quantity]


def single_mesh_note(quantity: OpenEMSQuantity) -> str:
    """The standard reason a single-mesh openEMS number is not promotable."""
    return (
        "single-mesh, no GCI -- F7 requires a >=3-point mesh ladder with "
        f"GCI < {GCI_THRESHOLDS_PERCENT[quantity]}% for {quantity} before "
        "promotion to PHYSICS_VERIFIED"
    )


def assess_openems_gci_gate(
    levels: list[GridLevel],
    *,
    quantity: OpenEMSQuantity,
    reference: float,
    expected_order: float | None = None,
) -> GCIGateVerdict:
    """Apply the F7 gate to an openEMS mesh ladder, finest level last.

    ``levels`` are (characteristic mesh spacing, extracted value) pairs from
    one systematic refinement sequence of the same geometry; ``quantity``
    selects the threshold (``"f0"`` in GHz, ``"Z0"`` in ohm); ``reference``
    is the design target or analytic value the finest value is compared
    against. The Richardson/GCI math is :func:`assess_gci_gate` (F3) -- this
    function only supplies the openEMS thresholds.
    """
    gate = assess_gci_gate(
        levels,
        reference_ghz=reference,
        expected_order=expected_order,
        gci_threshold_percent=GCI_THRESHOLDS_PERCENT[quantity],
    )
    if quantity == "Z0":
        # The F3 gate's notes are written for frequencies; a Z0 ladder's
        # values are ohms, so relabel the unit (math untouched).
        return GCIGateVerdict(
            verdict=gate.verdict,
            gci_percent=gate.gci_percent,
            observed_order=gate.observed_order,
            extrapolated_ghz=gate.extrapolated_ghz,
            reference_within_gci_band=gate.reference_within_gci_band,
            n_levels=gate.n_levels,
            notes=[note.replace(" GHz", " ohm") for note in gate.notes],
        )
    return gate


def promotion_allowed(gate: GCIGateVerdict | None) -> bool:
    """Whether a gate verdict permits promotion to ``PHYSICS_VERIFIED``.

    ``None`` means no ladder was assessed at all -- a single-mesh result,
    which is never promotable under F7.
    """
    return gate is not None and gate.verdict == "PHYSICS_VERIFIED"
