"""Participation-based mode identification (F4): JJ participation, not order.

The observed Gap-1 S3 case is the passing anchor: the resonator is mode 2
at mesh scale 14 and mode 3 at scale 10, because a near-degenerate third
mode crosses it between scales. The |p| values below are the recorded
ones -- scale 10 verbatim from the harness test
(``test_mode_ordering_by_jj_participation``), scale 14 as the parity
report records them (|p| qubit ~0.992, resonator ~0.0025); the third
mode's scale-14 |p| (2.1e-06) is synthetic, same magnitude as its recorded
scale-10 value, and labelled as such. Failing anchors are synthetic: a
signature drifting by > 0.05, and two signatures swapping |p| ranking.
"""

from __future__ import annotations

import pytest

from textlayout.simulation.mode_tracking import (
    ModeCrossingUnresolved,
    check_participation_tracking,
    require_participation_tracking,
)
from textlayout.solvers.palace.benchmark_sqdmetal import order_modes_by_participation

#: Gap-1 S3, frequency-sorted |p| per mesh scale (recorded values; see the
#: module docstring for what is synthetic).
S3_SCALE_14 = [0.992, 0.0025, 2.1e-06]  # resonator is mode 2 (index 1)
#: Scale 10 verbatim from Gap-1 run 47662403195 (signed EPR values, as parsed).
S3_SCALE_10 = [-0.9925089534013, 2.097780206788e-06, 0.002482516339245]
#: Frequencies at scale 10, frequency-sorted (same run).
S3_SCALE_10_FREQS = [6.015454931569, 9.105195383472, 9.192219797149]
#: Frequencies at scale 14 (parity report): qubit, resonator.
S3_SCALE_14_FREQS = [5.917179, 8.885496]


class TestS3CrossingIsResolvedByParticipation:
    def test_the_resonator_is_tracked_across_the_crossing(self) -> None:
        tracking = check_participation_tracking([S3_SCALE_14, S3_SCALE_10])
        assert tracking.resolved is True
        assert tracking.reason is None
        # Identity order is the coarsest level's: [qubit, resonator, third].
        # The resonator moved from frequency-order index 1 to index 2.
        assert tracking.tracked_indices == [[0, 1, 2], [0, 2, 1]]
        assert tracking.max_drift < 0.05
        assert tracking.min_crossing_separation is None

    def test_sorted_order_would_have_taken_the_wrong_mode(self) -> None:
        """The naive read at scale 10 takes the third mode for the resonator."""
        tracking = check_participation_tracking([S3_SCALE_14, S3_SCALE_10])
        resonator_index_at_10 = tracking.tracked_indices[1][1]
        assert resonator_index_at_10 == 2
        assert S3_SCALE_10_FREQS[resonator_index_at_10] == pytest.approx(9.192219797149)
        assert S3_SCALE_10_FREQS[1] == pytest.approx(9.105195383472)  # the third mode

    def test_participation_ordering_agrees_with_the_tracking(self) -> None:
        freqs, parts = order_modes_by_participation(S3_SCALE_10_FREQS, S3_SCALE_10)
        assert freqs == pytest.approx([6.015454931569, 9.192219797149, 9.105195383472])
        assert parts is not None and abs(parts[1]) == pytest.approx(0.002482516339245)

    def test_closeness_without_a_swap_is_not_a_crossing(self) -> None:
        # The resonator (|p| ~0.0025) and the third mode (|p| ~2e-6) are
        # within 0.01 at every scale, yet their ranking never swaps, so
        # they stay identifiable. Proximity alone must not abort.
        tracking = check_participation_tracking(
            [[0.992, 0.0025, 2.1e-06], [0.991, 0.0024, 2.0e-06]]
        )
        assert tracking.resolved is True


class TestThreeLevelCrossingComposition:
    def test_a_frequency_crossing_stays_resolved_at_the_third_level(self) -> None:
        # Codex PR #136: three levels, a frequency-order crossing between
        # levels 1 and 2, zero participation drift at level 3. The third
        # level must be compared in coarsest-level identity order, not in
        # the previous level's frequency-slot order.
        tracking = check_participation_tracking(
            [[0.992, 0.0025, 2.1e-06], [0.992, 2.1e-06, 0.0025], [0.992, 2.1e-06, 0.0025]]
        )
        assert tracking.resolved is True
        assert tracking.reason is None
        assert tracking.tracked_indices == [[0, 1, 2], [0, 2, 1], [0, 2, 1]]
        assert tracking.max_drift == pytest.approx(0.0)
        assert tracking.min_crossing_separation is None


class TestLoudAbortConditions:
    def test_a_signature_drifting_by_more_than_0p05_aborts(self) -> None:
        tracking = check_participation_tracking([[0.992, 0.0025], [0.93, 0.0025]])
        assert tracking.resolved is False
        assert tracking.reason is not None
        assert "MODE_CROSSING_UNRESOLVED" in tracking.reason
        assert tracking.max_drift == pytest.approx(0.062)

    def test_a_drift_equal_to_the_threshold_does_not_abort(self) -> None:
        # Dyadic values so the drift is exactly the threshold (0.05 itself
        # is not representable in binary; 0.75 - 0.50 == 0.25 exactly).
        tracking = check_participation_tracking(
            [[0.75, 0.25], [0.50, 0.25]], drift_threshold=0.25
        )
        assert tracking.resolved is True

    def test_two_signatures_swapping_ranking_abort(self) -> None:
        # Genuine |p| crossing: mode A 0.500 -> 0.495, mode B 0.490 -> 0.505.
        # The best |p| assignment (smallest drift) keeps each mode in its
        # frequency slot, and that assignment has the ranking swap; the
        # closest sampled separation (0.01) is within the ambiguity window.
        tracking = check_participation_tracking([[0.500, 0.490], [0.495, 0.505]])
        assert tracking.resolved is False
        assert tracking.reason is not None
        assert "MODE_CROSSING_UNRESOLVED" in tracking.reason
        assert tracking.min_crossing_separation == pytest.approx(0.01)
        assert tracking.max_drift == pytest.approx(0.015)

    def test_a_frequency_crossing_with_stable_signatures_resolves(self) -> None:
        # Slots swap contents but each signature is stable: mode A keeps
        # |p| = 0.50, mode B keeps |p| = 0.40. This is the S3 shape -- a
        # frequency crossing, not a |p| crossing -- and it resolves.
        tracking = check_participation_tracking([[0.50, 0.40], [0.40, 0.50]])
        assert tracking.resolved is True
        assert tracking.tracked_indices == [[0, 1], [1, 0]]
        assert tracking.min_crossing_separation is None

    def test_require_raises_instead_of_returning(self) -> None:
        with pytest.raises(ModeCrossingUnresolved, match="MODE_CROSSING_UNRESOLVED"):
            require_participation_tracking([[0.500, 0.490], [0.495, 0.505]])
        with pytest.raises(ModeCrossingUnresolved, match="MODE_CROSSING_UNRESOLVED"):
            require_participation_tracking([[0.992, 0.0025], [0.93, 0.0025]])

    def test_require_passes_the_s3_case(self) -> None:
        tracking = require_participation_tracking([S3_SCALE_14, S3_SCALE_10])
        assert tracking.resolved is True


class TestInputValidation:
    def test_at_least_two_scales_are_required(self) -> None:
        with pytest.raises(ValueError, match="at least two mesh scales"):
            check_participation_tracking([[0.992, 0.0025]])

    def test_the_mode_count_must_match_across_scales(self) -> None:
        with pytest.raises(ValueError, match="same mode count"):
            check_participation_tracking([[0.992, 0.0025], [0.992]])

    def test_a_non_finite_participation_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="must be finite"):
            check_participation_tracking([[0.992, float("nan")], [0.992, 0.0025]])

    def test_thresholds_must_be_positive(self) -> None:
        with pytest.raises(ValueError, match="drift_threshold must be positive"):
            check_participation_tracking(
                [[0.992, 0.0025], [0.991, 0.0025]], drift_threshold=0.0
            )
