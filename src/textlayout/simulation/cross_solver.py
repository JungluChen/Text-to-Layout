"""Cross-solver agreement check for promotable frequencies (fixes F5/F8).

Two solvers that disagree on the same stack and geometry cannot both be
right, and neither may be quoted until the disagreement is resolved. The
check is symmetric -- the disagreement is measured against the mean of the
two values, so neither solver is privileged -- and loud: a disagreement
above the threshold marks *both* results ``CROSS_SOLVER_MISMATCH`` and
neither is promotable.

The recorded Goppl anchor: openEMS 5.1895 GHz vs Palace 4.2677 GHz on the
same single-layer Si stack disagree by ~19.5% against their mean, far above
the 1% threshold, so the check must flag them. The two solvers agreeing
with each other is necessary but not sufficient -- they must also agree with
measurement (F5/F8 pass criterion: within 2% of 5.8491 GHz) before either
is quoted as the device frequency.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Literal

#: Maximum relative disagreement between two solvers on the same
#: stack+geometry before both are held (F8 loud check), in percent.
CROSS_SOLVER_THRESHOLD_PERCENT = 1.0

CrossSolverVerdictValue = Literal["AGREE", "CROSS_SOLVER_MISMATCH"]


@dataclass(frozen=True)
class CrossSolverVerdict:
    """What the cross-solver check says about two frequencies, and why."""

    verdict: CrossSolverVerdictValue
    #: |a - b| / mean(a, b), in percent. Symmetric: neither solver is the reference.
    disagreement_pct: float
    threshold_pct: float = CROSS_SOLVER_THRESHOLD_PERCENT
    solver_a: str = "openEMS"
    solver_b: str = "Palace"
    notes: list[str] = field(default_factory=list)

    @property
    def promotable(self) -> bool:
        """Whether either result may be promoted while this verdict stands."""
        return self.verdict == "AGREE"


def check_cross_solver_agreement(
    value_a_ghz: float,
    value_b_ghz: float,
    *,
    solver_a: str = "openEMS",
    solver_b: str = "Palace",
    threshold_pct: float = CROSS_SOLVER_THRESHOLD_PERCENT,
) -> CrossSolverVerdict:
    """Compare two solvers' frequencies for the same stack and geometry.

    ``value_a_ghz`` / ``value_b_ghz`` are the two solvers' f0 in GHz.
    Disagreement is ``|a - b| / mean(a, b)``; at or below ``threshold_pct``
    the solvers agree, above it both are marked ``CROSS_SOLVER_MISMATCH``.
    """
    if threshold_pct <= 0:
        raise ValueError(f"threshold_pct must be positive, got {threshold_pct!r}")
    for name, value in (("value_a_ghz", value_a_ghz), ("value_b_ghz", value_b_ghz)):
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be finite and positive, got {value!r}")

    mean = (value_a_ghz + value_b_ghz) / 2.0
    disagreement = abs(value_a_ghz - value_b_ghz) / mean * 100.0
    if disagreement <= threshold_pct:
        return CrossSolverVerdict(
            verdict="AGREE",
            disagreement_pct=disagreement,
            threshold_pct=threshold_pct,
            solver_a=solver_a,
            solver_b=solver_b,
            notes=[
                f"{solver_a} {value_a_ghz:.9f} GHz and {solver_b} {value_b_ghz:.9f} GHz "
                f"disagree by {disagreement:.4f}% (threshold {threshold_pct}%)"
            ],
        )
    return CrossSolverVerdict(
        verdict="CROSS_SOLVER_MISMATCH",
        disagreement_pct=disagreement,
        threshold_pct=threshold_pct,
        solver_a=solver_a,
        solver_b=solver_b,
        notes=[
            f"{solver_a} {value_a_ghz:.9f} GHz and {solver_b} {value_b_ghz:.9f} GHz "
            f"disagree by {disagreement:.4f}% (threshold {threshold_pct}%) on the same "
            "stack+geometry: both results are held and neither is promotable until "
            "the disagreement is resolved"
        ],
    )
