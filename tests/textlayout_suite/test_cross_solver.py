"""Cross-solver loud disagreement (F8): two solvers that disagree by >1%
on the same stack+geometry are both held and neither is promotable.

Recorded anchor: openEMS 5.1895 GHz vs Palace 4.2677 GHz on single-layer Si
disagree by ~19.5% against their mean -- the check must flag them.
"""

from __future__ import annotations

import pytest

from textlayout.simulation.cross_solver import (
    CROSS_SOLVER_THRESHOLD_PERCENT,
    check_cross_solver_agreement,
)


class TestRecordedGopplMismatch:
    def test_openems_vs_palace_single_layer_is_a_mismatch(self) -> None:
        verdict = check_cross_solver_agreement(5.1895, 4.2677)
        assert verdict.verdict == "CROSS_SOLVER_MISMATCH"
        assert verdict.disagreement_pct == pytest.approx(19.49, abs=0.01)
        assert verdict.promotable is False
        assert verdict.solver_a == "openEMS" and verdict.solver_b == "Palace"

    def test_threshold_is_one_percent(self) -> None:
        assert CROSS_SOLVER_THRESHOLD_PERCENT == 1.0


class TestAgreement:
    def test_nearly_identical_values_agree(self) -> None:
        verdict = check_cross_solver_agreement(5.1895, 5.19)
        assert verdict.verdict == "AGREE"
        assert verdict.disagreement_pct == pytest.approx(0.0096, abs=1e-3)
        assert verdict.promotable is True

    def test_disagreement_at_exactly_the_threshold_agrees(self) -> None:
        # |a-b|/mean(a,b) == 1%: b = a * 1.005/0.995.
        verdict = check_cross_solver_agreement(100.0, 100.0 * 1.005 / 0.995)
        assert verdict.disagreement_pct == pytest.approx(1.0, abs=1e-9)
        assert verdict.verdict == "AGREE"

    def test_disagreement_just_above_the_threshold_mismatches(self) -> None:
        verdict = check_cross_solver_agreement(100.0, 102.0)
        assert verdict.disagreement_pct == pytest.approx(1.980198, abs=1e-6)
        assert verdict.verdict == "CROSS_SOLVER_MISMATCH"
        assert verdict.promotable is False

    def test_the_check_is_symmetric(self) -> None:
        forward = check_cross_solver_agreement(5.1895, 4.2677)
        reverse = check_cross_solver_agreement(4.2677, 5.1895)
        assert forward.disagreement_pct == reverse.disagreement_pct
        assert forward.verdict == reverse.verdict


class TestBadInputs:
    def test_non_positive_values_rejected(self) -> None:
        with pytest.raises(ValueError, match="must be finite and positive"):
            check_cross_solver_agreement(0.0, 5.0)
        with pytest.raises(ValueError, match="must be finite and positive"):
            check_cross_solver_agreement(5.0, -1.0)

    def test_non_positive_threshold_rejected(self) -> None:
        with pytest.raises(ValueError, match="threshold_pct must be positive"):
            check_cross_solver_agreement(5.0, 5.0, threshold_pct=0.0)
