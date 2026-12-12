"""Runner-failure vs physics-failure separation (F6) for Palace runs.

The GMRES log format below is the observed one, verified against the
committed Goeppl Palace stdout files (``GMRES solver converged in 1
iteration (avg. reduction factor: ...)`` once per converged linear
system; 19 such lines per completed solve). The run-1/run-7/run-8 system
counts (18 / 3 / 11) are the recorded Gap-1 values from the parity
report. No Palace solve is run here: classification is exercised on
constructed logs and return codes.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from textlayout.solvers.palace.models import PalaceCapability
from textlayout.solvers.palace.run_outcome import (
    RUN_OUTCOME_SCHEMA,
    classify_run_outcome,
    parse_gmres_timing,
    write_run_outcome,
)
from textlayout.solvers.palace.runner import build_command


def _gmres_log(n_systems: int, *, iterations: int = 1) -> str:
    lines = ["Configuring SLEPc eigenvalue solver:", " Using random starting vector"]
    for _ in range(n_systems):
        lines.append("  Residual norms for GMRES solve")
        lines.append("  0 (restart 0) KSP residual norm 3.506704e-01")
        lines.append("  1 (restart 0) KSP residual norm 1.031297e-09")
        lines.append(
            f"GMRES solver converged in {iterations} iteration"
            f"{'s' if iterations != 1 else ''} (avg. reduction factor: 2.941e-09)"
        )
    return "\n".join(lines) + "\n"


class TestGmresTiming:
    def test_counts_one_line_per_converged_system(self) -> None:
        timing = parse_gmres_timing(_gmres_log(19), wall_seconds=1800.0)
        assert timing.systems_converged == 19
        assert timing.iterations_per_system == [1] * 19
        assert timing.systems_not_converged == 0
        assert timing.mean_seconds_per_system == pytest.approx(1800.0 / 19)

    def test_plural_iteration_lines_count(self) -> None:
        timing = parse_gmres_timing(_gmres_log(3, iterations=4))
        assert timing.systems_converged == 3
        assert timing.iterations_per_system == [4, 4, 4]

    def test_no_systems_means_no_mean(self) -> None:
        timing = parse_gmres_timing("no solver output yet\n", wall_seconds=1800.0)
        assert timing.systems_converged == 0
        assert timing.mean_seconds_per_system is None

    def test_a_run_that_never_reached_the_solver_logs_zero_systems(self) -> None:
        timing = parse_gmres_timing("mpirun has detected an attempt to run as root.\n")
        assert timing.systems_converged == 0


class TestConverged:
    def test_a_timeout_kill_after_eig_csv_is_still_converged(self) -> None:
        # Gap-1 run 1: the 1800 s timeout fired in post-processing, after
        # eig.csv was written with backward errors ~1e-11.
        outcome = classify_run_outcome(
            return_code=-15,
            timed_out=True,
            eig_csv_present=True,
            eig_csv_parseable=True,
            eig_modes=3,
            stdout_text=_gmres_log(18),
            wall_seconds=1800.0,
            expected_gmres_systems=18,
        )
        assert outcome.outcome == "CONVERGED"
        assert outcome.eig_csv_partial is True
        assert outcome.arpack_variance_suspected is False

    def test_a_clean_run_is_converged_and_not_partial(self) -> None:
        outcome = classify_run_outcome(
            return_code=0,
            eig_csv_present=True,
            eig_csv_parseable=True,
            eig_modes=3,
            stdout_text=_gmres_log(18),
            wall_seconds=900.0,
        )
        assert outcome.outcome == "CONVERGED"
        assert outcome.eig_csv_partial is False


class TestSolverFailed:
    def test_a_timeout_with_no_eig_csv_is_solver_failed(self) -> None:
        # Gap-1 run 9: 10 systems in 3600 s at 1.12M DoF, no eig.csv.
        outcome = classify_run_outcome(
            return_code=-15,
            timed_out=True,
            eig_csv_present=False,
            eig_csv_parseable=False,
            stdout_text=_gmres_log(10),
            wall_seconds=3600.0,
            expected_gmres_systems=18,
        )
        assert outcome.outcome == "SOLVER_FAILED"
        assert outcome.systems_fraction == pytest.approx(10 / 18)
        # 10/18 = 56% is above the 50% threshold: not ARPACK-suspected.
        assert outcome.arpack_variance_suspected is False
        assert outcome.retry_recommended is False

    def test_fewer_than_half_the_expected_systems_is_arpack_suspected(self) -> None:
        # Gap-1 run 7: only ~3 systems in 1800 s (4 procs, 635k DoF).
        outcome = classify_run_outcome(
            return_code=-15,
            timed_out=True,
            eig_csv_present=False,
            eig_csv_parseable=False,
            stdout_text=_gmres_log(3),
            wall_seconds=1800.0,
            expected_gmres_systems=18,
        )
        assert outcome.outcome == "SOLVER_FAILED"
        assert outcome.arpack_variance_suspected is True
        assert outcome.retry_recommended is True
        assert "ARPACK_VARIANCE_SUSPECTED" in outcome.reason

    def test_run_8_eleven_of_eighteen_is_not_suspected(self) -> None:
        # Run 8 (11 systems) is attributed to ARPACK variance in the parity
        # report, but 11/18 = 61% is above the F6 <50% threshold, so the
        # label does not fire. The threshold is the rule, not the narrative.
        outcome = classify_run_outcome(
            return_code=-15,
            timed_out=True,
            eig_csv_present=False,
            eig_csv_parseable=False,
            stdout_text=_gmres_log(11),
            wall_seconds=1800.0,
            expected_gmres_systems=18,
        )
        assert outcome.arpack_variance_suspected is False

    def test_without_an_expected_count_variance_is_not_assessed(self) -> None:
        outcome = classify_run_outcome(
            return_code=-15,
            timed_out=True,
            eig_csv_present=False,
            eig_csv_parseable=False,
            stdout_text=_gmres_log(3),
            wall_seconds=1800.0,
        )
        assert outcome.arpack_variance_suspected is False
        assert outcome.detail is not None and "not assessed" in outcome.detail

    def test_a_nonzero_exit_with_no_eig_csv_is_solver_failed(self) -> None:
        outcome = classify_run_outcome(
            return_code=1,
            eig_csv_present=False,
            eig_csv_parseable=False,
            stderr_text="palace: error: something failed\n",
        )
        assert outcome.outcome == "SOLVER_FAILED"
        assert "code 1" in outcome.reason

    def test_an_rss_guard_kill_is_solver_failed_not_infra(self) -> None:
        outcome = classify_run_outcome(
            return_code=-15,
            timed_out=False,
            resource_limit_terminated=True,
            termination_reason="RESOURCE_LIMIT_TERMINATED",
            eig_csv_present=False,
            eig_csv_parseable=False,
            stdout_text=_gmres_log(5),
            wall_seconds=600.0,
        )
        assert outcome.outcome == "SOLVER_FAILED"
        assert "RSS budget" in outcome.reason

    def test_a_clean_exit_with_no_eig_csv_is_solver_failed(self) -> None:
        outcome = classify_run_outcome(
            return_code=0, eig_csv_present=False, eig_csv_parseable=False
        )
        assert outcome.outcome == "SOLVER_FAILED"
        assert "exited 0 but wrote no parseable eig.csv" in outcome.reason

    def test_a_nonpositive_expected_count_is_a_caller_error(self) -> None:
        with pytest.raises(ValueError, match="expected_gmres_systems must be positive"):
            classify_run_outcome(return_code=0, expected_gmres_systems=0)


class TestInfraFailed:
    def test_prrte_alloc_error_is_infra(self) -> None:
        # Gap-1 run 2: system mpirun PRRTE alloc-error at -n 4, 0.05 s.
        outcome = classify_run_outcome(
            return_code=1,
            eig_csv_present=False,
            eig_csv_parseable=False,
            stderr_text=(
                "mpirun has detected an attempt to run as root.\n"
                "prte-rmaps: alloc-error at -n 4\n"
            ),
        )
        assert outcome.outcome == "INFRA_FAILED"
        assert "launcher/runner failure" in outcome.reason

    def test_not_enough_slots_is_infra(self) -> None:
        # Gap-1 run 4: PRRTE "not enough slots" for 4 on the runner.
        outcome = classify_run_outcome(
            return_code=1,
            eig_csv_present=False,
            eig_csv_parseable=False,
            stderr_text="not enough slots available in the system\n",
        )
        assert outcome.outcome == "INFRA_FAILED"

    def test_an_unexplained_sigterm_is_infra(self) -> None:
        # Gap-1 run 6: SIGTERM, exit 143, at 10m03s -- the harness did not
        # order it (timed_out is False, no termination reason recorded).
        outcome = classify_run_outcome(
            return_code=-15,
            timed_out=False,
            termination_reason=None,
            eig_csv_present=False,
            eig_csv_parseable=False,
            stdout_text=_gmres_log(2),
            wall_seconds=603.0,
        )
        assert outcome.outcome == "INFRA_FAILED"
        assert "runner-side termination" in outcome.reason

    def test_a_harness_ordered_timeout_kill_is_not_infra(self) -> None:
        # Same return code, but the harness ordered the kill on timeout:
        # that is a solver that was too slow, not runner failure.
        outcome = classify_run_outcome(
            return_code=-15,
            timed_out=True,
            termination_reason="TIMEOUT",
            eig_csv_present=False,
            eig_csv_parseable=False,
            stdout_text=_gmres_log(11),
            wall_seconds=1800.0,
        )
        assert outcome.outcome == "SOLVER_FAILED"

    def test_the_harness_own_timeout_note_never_matches_infra(self) -> None:
        outcome = classify_run_outcome(
            return_code=-15,
            timed_out=True,
            termination_reason="TIMEOUT",
            eig_csv_present=False,
            eig_csv_parseable=False,
            stderr_text="[textlayout] Palace exceeded its 1800s timeout and was killed.\n",
            wall_seconds=1800.0,
        )
        assert outcome.outcome == "SOLVER_FAILED"

    def test_a_cancelled_run_is_infra_not_solver(self) -> None:
        outcome = classify_run_outcome(
            return_code=-15,
            cancelled=True,
            termination_reason="USER_CANCELLED",
            eig_csv_present=False,
            eig_csv_parseable=False,
        )
        assert outcome.outcome == "INFRA_FAILED"


class TestRunOutcomeFile:
    def test_write_and_read_back(self, tmp_path: Path) -> None:
        outcome = classify_run_outcome(
            return_code=-15,
            timed_out=True,
            eig_csv_present=False,
            eig_csv_parseable=False,
            stdout_text=_gmres_log(3),
            wall_seconds=1800.0,
            expected_gmres_systems=18,
        )
        path = write_run_outcome(tmp_path / "run_outcome.json", outcome)
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["schema"] == RUN_OUTCOME_SCHEMA
        assert payload["outcome"] == "SOLVER_FAILED"
        assert payload["arpack_variance_suspected"] is True
        assert payload["gmres"]["systems_converged"] == 3
        assert payload["systems_fraction"] == pytest.approx(3 / 18)


class TestRetrySeedPassThrough:
    def test_random_seed_is_appended_after_the_config(self, tmp_path: Path) -> None:
        capability = PalaceCapability(
            executable="/opt/palace/bin/palace",
            mpi_launcher="/opt/openmpi/bin/mpirun",
        )
        config = tmp_path / "palace.json"
        config.write_text("{}", encoding="utf-8")
        assert build_command(
            capability, config, cwd=tmp_path, processes=1,
            extra_args=["-random_seed", "20261207"],
        ) == ["/opt/palace/bin/palace", "-serial", "palace.json", "-random_seed", "20261207"]
        assert build_command(
            capability, config, cwd=tmp_path, processes=4,
            extra_args=["-random_seed", "20261207"],
        ) == [
            "/opt/openmpi/bin/mpirun",
            "--oversubscribe",
            "-n",
            "4",
            "/opt/palace/bin/palace",
            "palace.json",
            "-random_seed",
            "20261207",
        ]

    def test_no_extra_args_changes_nothing(self, tmp_path: Path) -> None:
        capability = PalaceCapability(executable="/opt/palace/bin/palace")
        config = tmp_path / "palace.json"
        config.write_text("{}", encoding="utf-8")
        assert build_command(capability, config, cwd=tmp_path, processes=1) == [
            "/opt/palace/bin/palace",
            "-serial",
            "palace.json",
        ]

    def test_non_string_extra_args_are_rejected(self, tmp_path: Path) -> None:
        capability = PalaceCapability(executable="/opt/palace/bin/palace")
        config = tmp_path / "palace.json"
        config.write_text("{}", encoding="utf-8")
        with pytest.raises(ValueError, match="extra_args must all be strings"):
            build_command(capability, config, cwd=tmp_path, processes=1,
                          extra_args=["-random_seed", 7])  # type: ignore[list-item]
