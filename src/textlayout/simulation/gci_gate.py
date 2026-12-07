"""The GCI gate for Palace frequency claims (fix F3).

A single mesh point is a number, not a bound on its own error. This module
is the gate that turns a mesh ladder into a claim: a frequency may be called
``PHYSICS_VERIFIED`` only when

1. at least three systematically refined levels exist (two points cannot
   distinguish monotonic from oscillatory convergence),
2. the observed order is established -- monotone behaviour in the asymptotic
   range, via :func:`textlayout.simulation.convergence_order.estimate_order`,
3. the Grid Convergence Index on the finest grid is below 0.5%, and
4. the reference value lies inside the GCI band around the finest value
   (the finest two points bracket the reference within that band).

The passing template is the TE101 cavity: +0.024% from the closed form with
GCI 0.034%. Until a study has a GCI -- Gap 1 has two executed points and
none -- its status stays ``REDUCED_SCALE_EXECUTED`` and no parity verdict
may be drawn from it.

The gate never invents a bound: a non-monotone or non-asymptotic sequence,
a GCI at or above the threshold, or a reference outside the band all yield
``UNCONVERGED``, and fewer than three levels yield ``INSUFFICIENT_LEVELS``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Literal

from textlayout.simulation.convergence_order import GridLevel, estimate_order

#: Roache GCI below which a Palace frequency may be called verified (F3).
GCI_THRESHOLD_PERCENT = 0.5

#: Minimum levels for a GCI: three points fit one power law; two cannot
#: separate monotonic from oscillatory behaviour.
MIN_LEVELS = 3

GCIGateVerdictValue = Literal["PHYSICS_VERIFIED", "UNCONVERGED", "INSUFFICIENT_LEVELS"]


@dataclass(frozen=True)
class GCIGateVerdict:
    """What the GCI gate says about one frequency, and why."""

    verdict: GCIGateVerdictValue
    #: Roache GCI on the finest grid, percent. ``None`` when no GCI exists.
    gci_percent: float | None = None
    observed_order: float | None = None
    extrapolated_ghz: float | None = None
    #: Whether the reference lies inside the finest value +/- the GCI band.
    #: ``None`` when no GCI band exists to test against.
    reference_within_gci_band: bool | None = None
    n_levels: int = 0
    notes: list[str] = field(default_factory=list)


def assess_gci_gate(
    levels: list[GridLevel],
    *,
    reference_ghz: float,
    expected_order: float | None = None,
    gci_threshold_percent: float = GCI_THRESHOLD_PERCENT,
) -> GCIGateVerdict:
    """Apply the F3 gate to a mesh ladder, finest level last.

    ``levels`` must come from one systematic refinement sequence of the same
    geometry (the TE101 template uses nested structured meshes; the SQDMetal
    harness uses proportionally refined unstructured meshes -- either way the
    levels must be strictly refined, coarsest first). ``reference_ghz`` is the
    closed-form or reference-run value the finest frequency is compared
    against. ``expected_order`` is the declared formal order of the
    discretisation (Nedelec order p gives eigenvalue error ~ h^(2p)); without
    it, or without a fourth level, the asymptotic range cannot be established
    and the gate does not pass.
    """
    if gci_threshold_percent <= 0:
        raise ValueError(
            f"gci_threshold_percent must be positive, got {gci_threshold_percent!r}"
        )
    if not math.isfinite(reference_ghz) or reference_ghz <= 0:
        raise ValueError(f"reference_ghz must be finite and positive, got {reference_ghz!r}")

    if len(levels) < MIN_LEVELS:
        return GCIGateVerdict(
            verdict="INSUFFICIENT_LEVELS",
            n_levels=len(levels),
            notes=[
                f"{len(levels)} mesh level(s); {MIN_LEVELS} are required for a GCI -- "
                "two points cannot distinguish monotonic from oscillatory convergence"
            ],
        )

    try:
        order = estimate_order(levels, expected_order=expected_order)
    except ValueError as exc:
        return GCIGateVerdict(
            verdict="UNCONVERGED",
            n_levels=len(levels),
            notes=[f"no order estimate is defined for this ladder: {exc}"],
        )

    notes = list(order.notes)
    if not order.converged:
        return GCIGateVerdict(
            verdict="UNCONVERGED",
            gci_percent=order.gci_percent,
            observed_order=order.observed_order,
            n_levels=len(levels),
            notes=notes,
        )

    gci = order.gci_percent
    if gci is None or gci >= gci_threshold_percent:
        notes.append(
            f"GCI {gci if gci is not None else 'undefined'}% is at or above the "
            f"{gci_threshold_percent}% gate"
        )
        return GCIGateVerdict(
            verdict="UNCONVERGED",
            gci_percent=gci,
            observed_order=order.observed_order,
            extrapolated_ghz=order.extrapolated_value,
            n_levels=len(levels),
            notes=notes,
        )

    finest = levels[-1].value
    band_ghz = gci / 100.0 * abs(finest)
    within = abs(finest - reference_ghz) <= band_ghz
    if not within:
        notes.append(
            f"reference {reference_ghz:.9f} GHz lies outside the GCI band around the "
            f"finest value {finest:.9f} GHz (+/- {band_ghz:.9f} GHz); the finest-two "
            "points do not bracket the reference within the band"
        )
        return GCIGateVerdict(
            verdict="UNCONVERGED",
            gci_percent=gci,
            observed_order=order.observed_order,
            extrapolated_ghz=order.extrapolated_value,
            reference_within_gci_band=False,
            n_levels=len(levels),
            notes=notes,
        )

    notes.append(
        f"GCI {gci:.6f}% < {gci_threshold_percent}% and the reference "
        f"{reference_ghz:.9f} GHz lies inside the GCI band around the finest value "
        f"{finest:.9f} GHz (+/- {band_ghz:.9f} GHz)"
    )
    return GCIGateVerdict(
        verdict="PHYSICS_VERIFIED",
        gci_percent=gci,
        observed_order=order.observed_order,
        extrapolated_ghz=order.extrapolated_value,
        reference_within_gci_band=True,
        n_levels=len(levels),
        notes=notes,
    )
