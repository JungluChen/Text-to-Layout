"""Runner-failure vs physics-failure separation for Palace runs (fix F6).

Gap 1 runs 2-9 produced no frequencies for infrastructure reasons
(PRRTE/mpirun allocation failures, SIGTERM forwarding, runner-side
termination) and for ARPACK random-start variance (run 8 converged 11
GMRES systems in 1800 s where run 1 converged 18 at similar DoF). None of
those is a physics result, and none of them may be read as "Palace fails
at 1M DoF". This module classifies one Palace run, from the facts the
runner already retains, into exactly one outcome:

``CONVERGED``
    ``eig.csv`` exists and parses. The frequencies are real even when the
    process itself was killed afterwards (run 1: the 1800 s timeout fired
    in post-processing, after ``eig.csv`` was written with backward errors
    ~1e-11); that case is flagged ``eig_csv_partial`` rather than discarded.
``SOLVER_FAILED``
    Palace itself did not produce a parseable ``eig.csv``: timeout with no
    output, non-zero exit, or the harness RSS guard. The per-system timing
    log says how far the eigensolve got.
``INFRA_FAILED``
    The run died for a non-solver reason: mpirun/PRRTE/ORTE text in the
    logs, or the process died on a signal the harness did not send
    (runner-side termination, cf. Gap-1 run 6). A timeout kill the harness
    itself ordered is *not* infra -- it is ``SOLVER_FAILED``.

The per-system timing log counts the ``GMRES solver converged in N
iteration`` lines Palace prints once per converged linear system (verified
against the committed Goeppl Palace stdout files, which carry 19 such
lines per completed solve). With an ``expected_gmres_systems`` reference
-- the count a completed solve of the same structure needed, e.g. 18 for
S3 at 606k DoF in Gap-1 run 1 -- a timed-out run that converged fewer
than half the expected systems is labelled ``ARPACK_VARIANCE_SUSPECTED``:
the failure is consistent with an unlucky random start, and the harness
retries once with a different random seed (``-random_seed``, a PETSc
option the installed Palace binary accepts) before declaring a scaling
wall. Without an expected count the label is not assessed, and the record
says so instead of guessing.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

#: Schema of the ``run_outcome.json`` file written next to each Palace run.
RUN_OUTCOME_SCHEMA = "textlayout.palace-run-outcome.v1"

RunOutcome = Literal["CONVERGED", "SOLVER_FAILED", "INFRA_FAILED"]

#: Below this fraction of the expected GMRES systems converging in the
#: timeout, the failure is labelled ARPACK-variance-suspected (F6).
ARPACK_VARIANCE_FRACTION = 0.5

#: One line per converged linear system in Palace stdout (Goeppl stdout:
#: ``GMRES solver converged in 1 iteration (avg. reduction factor: ...)``).
_GMRES_CONVERGED_RE = re.compile(r"GMRES solver converged in (\d+) iterations?")

#: Defensive: no such line has been observed in-repo; counted if one appears.
_GMRES_NOT_CONVERGED_RE = re.compile(
    r"GMRES solver (?:did not converge|failed|diverged)", re.IGNORECASE
)

#: Log text that means the launcher / runner failed, not the solver.
#: From Gap-1 runs 2 and 4 (PRRTE alloc-error, "not enough slots") and the
#: mpirun-as-root guard. Lines the harness itself writes (``[textlayout]``)
#: are excluded before matching, so the harness's own timeout note -- which
#: names no launcher -- can never match.
_INFRA_PATTERNS = [
    re.compile(r"mpirun", re.IGNORECASE),
    re.compile(r"mpiexec", re.IGNORECASE),
    re.compile(r"\bPRRTE\b"),
    re.compile(r"\bprte\b", re.IGNORECASE),
    re.compile(r"\bORTE\b"),
    re.compile(r"not enough slots", re.IGNORECASE),
    re.compile(r"alloc-error", re.IGNORECASE),
    re.compile(r"no allocation", re.IGNORECASE),
]

#: A process killed by a signal the harness did not send. Python reports a
#: signal death as a negative return code; 143 is the shell spelling
#: (128 + SIGTERM) a launcher may report instead.
_UNEXPLAINED_SIGNAL_CODES = frozenset({-15, -9, 143})


@dataclass(frozen=True)
class GmresTiming:
    """How far the eigensolve's linear systems got, against wall time."""

    systems_converged: int = 0
    iterations_per_system: list[int] = field(default_factory=list)
    systems_not_converged: int = 0
    wall_seconds: float | None = None

    @property
    def mean_seconds_per_system(self) -> float | None:
        """Mean wall time per converged system; ``None`` when none converged."""
        if not self.systems_converged or self.wall_seconds is None:
            return None
        return self.wall_seconds / self.systems_converged

    def to_dict(self) -> dict[str, object]:
        return {
            "systems_converged": self.systems_converged,
            "iterations_per_system": list(self.iterations_per_system),
            "systems_not_converged": self.systems_not_converged,
            "wall_seconds": self.wall_seconds,
            "mean_seconds_per_system": self.mean_seconds_per_system,
        }


def parse_gmres_timing(stdout_text: str, *, wall_seconds: float | None = None) -> GmresTiming:
    """Count converged GMRES systems in Palace stdout.

    Palace prints one ``GMRES solver converged in N iteration`` line per
    converged linear system; the iteration counts are retained per system
    so a slow system is visible, not just the total.
    """
    iterations = [int(match) for match in _GMRES_CONVERGED_RE.findall(stdout_text)]
    return GmresTiming(
        systems_converged=len(iterations),
        iterations_per_system=iterations,
        systems_not_converged=len(_GMRES_NOT_CONVERGED_RE.findall(stdout_text)),
        wall_seconds=wall_seconds,
    )


def _infra_evidence(stdout_text: str, stderr_text: str) -> str | None:
    """The first launcher/runner failure marker found, or ``None``."""
    for stream_name, text in (("stdout", stdout_text), ("stderr", stderr_text)):
        for line in text.splitlines():
            if line.startswith("[textlayout]"):
                continue
            for pattern in _INFRA_PATTERNS:
                if pattern.search(line):
                    return f"{stream_name}: {pattern.pattern!r} in {line.strip()[:160]!r}"
    return None


@dataclass(frozen=True)
class RunOutcomeRecord:
    """One classified Palace run, JSON-serialisable for ``run_outcome.json``."""

    outcome: RunOutcome
    reason: str
    return_code: int | None = None
    timed_out: bool = False
    cancelled: bool = False
    resource_limit_terminated: bool = False
    termination_reason: str | None = None
    eig_csv_present: bool = False
    eig_csv_parseable: bool = False
    #: ``eig.csv`` parsed but the process exited non-zero / timed out
    #: afterwards (killed in post-processing): the frequencies are real.
    eig_csv_partial: bool = False
    eig_modes: int | None = None
    gmres: GmresTiming = field(default_factory=GmresTiming)
    expected_gmres_systems: int | None = None
    systems_fraction: float | None = None
    arpack_variance_suspected: bool = False
    retry_recommended: bool = False
    detail: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": RUN_OUTCOME_SCHEMA,
            "outcome": self.outcome,
            "reason": self.reason,
            "return_code": self.return_code,
            "timed_out": self.timed_out,
            "cancelled": self.cancelled,
            "resource_limit_terminated": self.resource_limit_terminated,
            "termination_reason": self.termination_reason,
            "eig_csv_present": self.eig_csv_present,
            "eig_csv_parseable": self.eig_csv_parseable,
            "eig_csv_partial": self.eig_csv_partial,
            "eig_modes": self.eig_modes,
            "gmres": self.gmres.to_dict(),
            "expected_gmres_systems": self.expected_gmres_systems,
            "systems_fraction": self.systems_fraction,
            "arpack_variance_suspected": self.arpack_variance_suspected,
            "retry_recommended": self.retry_recommended,
            "detail": self.detail,
        }


def classify_run_outcome(
    *,
    return_code: int | None,
    timed_out: bool = False,
    cancelled: bool = False,
    resource_limit_terminated: bool = False,
    termination_reason: str | None = None,
    eig_csv_present: bool = False,
    eig_csv_parseable: bool = False,
    eig_modes: int | None = None,
    stdout_text: str = "",
    stderr_text: str = "",
    wall_seconds: float | None = None,
    expected_gmres_systems: int | None = None,
) -> RunOutcomeRecord:
    """Classify one Palace run as converged, solver-failed, or infra-failed.

    ``expected_gmres_systems`` is the GMRES-system count a completed solve
    of the same structure needed; when supplied, a timed-out run that
    converged fewer than half of them is labelled
    ``ARPACK_VARIANCE_SUSPECTED`` with a retry recommended. When it is
    ``None`` the label is not assessed.
    """
    if expected_gmres_systems is not None and expected_gmres_systems <= 0:
        raise ValueError(
            f"expected_gmres_systems must be positive, got {expected_gmres_systems!r}"
        )
    timing = parse_gmres_timing(stdout_text, wall_seconds=wall_seconds)
    fraction = (
        timing.systems_converged / expected_gmres_systems
        if expected_gmres_systems is not None
        else None
    )

    if eig_csv_parseable:
        partial = return_code != 0 or timed_out
        return RunOutcomeRecord(
            outcome="CONVERGED",
            reason=(
                f"eig.csv parsed ({eig_modes} modes)"
                if eig_modes is not None
                else "eig.csv parsed"
            ),
            return_code=return_code,
            timed_out=timed_out,
            cancelled=cancelled,
            resource_limit_terminated=resource_limit_terminated,
            termination_reason=termination_reason,
            eig_csv_present=eig_csv_present,
            eig_csv_parseable=True,
            eig_csv_partial=partial,
            eig_modes=eig_modes,
            gmres=timing,
            expected_gmres_systems=expected_gmres_systems,
            systems_fraction=fraction,
            detail=(
                "process exited non-zero / timed out after eig.csv was written "
                "(killed in post-processing); the frequencies are real"
                if partial
                else None
            ),
        )

    infra = _infra_evidence(stdout_text, stderr_text)
    if infra is not None:
        return RunOutcomeRecord(
            outcome="INFRA_FAILED",
            reason=f"launcher/runner failure: {infra}",
            return_code=return_code,
            timed_out=timed_out,
            cancelled=cancelled,
            resource_limit_terminated=resource_limit_terminated,
            termination_reason=termination_reason,
            eig_csv_present=eig_csv_present,
            eig_csv_parseable=False,
            gmres=timing,
            expected_gmres_systems=expected_gmres_systems,
            systems_fraction=fraction,
            detail="no parseable eig.csv; the solver never got a fair run",
        )

    if cancelled:
        return RunOutcomeRecord(
            outcome="INFRA_FAILED",
            reason="run cancelled (not a solver outcome)",
            return_code=return_code,
            timed_out=timed_out,
            cancelled=True,
            resource_limit_terminated=resource_limit_terminated,
            termination_reason=termination_reason,
            eig_csv_present=eig_csv_present,
            eig_csv_parseable=False,
            gmres=timing,
            expected_gmres_systems=expected_gmres_systems,
            systems_fraction=fraction,
        )

    if (
        return_code in _UNEXPLAINED_SIGNAL_CODES
        and not timed_out
        and termination_reason is None
    ):
        return RunOutcomeRecord(
            outcome="INFRA_FAILED",
            reason=(
                f"process died on signal (return code {return_code}) the harness "
                "did not send: runner-side termination, cf. Gap-1 run 6"
            ),
            return_code=return_code,
            timed_out=timed_out,
            cancelled=cancelled,
            resource_limit_terminated=resource_limit_terminated,
            termination_reason=termination_reason,
            eig_csv_present=eig_csv_present,
            eig_csv_parseable=False,
            gmres=timing,
            expected_gmres_systems=expected_gmres_systems,
            systems_fraction=fraction,
            detail="no parseable eig.csv; the solver never got a fair run",
        )

    if timed_out:
        reason = (
            f"Palace exceeded its timeout with no parseable eig.csv "
            f"({timing.systems_converged} GMRES systems converged)"
        )
    elif resource_limit_terminated:
        reason = (
            "Palace exceeded its process-group RSS budget and was terminated "
            "with no parseable eig.csv"
        )
    elif return_code not in (0, None):
        reason = f"Palace exited with code {return_code} and no parseable eig.csv"
    else:
        reason = "Palace exited 0 but wrote no parseable eig.csv"

    variance_suspected = bool(
        timed_out
        and fraction is not None
        and fraction < ARPACK_VARIANCE_FRACTION
    )
    if variance_suspected:
        reason += (
            f"; only {timing.systems_converged}/{expected_gmres_systems} expected "
            "GMRES systems converged in the timeout: ARPACK_VARIANCE_SUSPECTED -- "
            "retry once with a different random seed before declaring a scaling wall"
        )
    return RunOutcomeRecord(
        outcome="SOLVER_FAILED",
        reason=reason,
        return_code=return_code,
        timed_out=timed_out,
        cancelled=cancelled,
        resource_limit_terminated=resource_limit_terminated,
        termination_reason=termination_reason,
        eig_csv_present=eig_csv_present,
        eig_csv_parseable=False,
        gmres=timing,
        expected_gmres_systems=expected_gmres_systems,
        systems_fraction=fraction,
        arpack_variance_suspected=variance_suspected,
        retry_recommended=variance_suspected,
        detail=(
            "no expected GMRES-system count was supplied, so ARPACK variance "
            "was not assessed"
            if expected_gmres_systems is None
            else None
        ),
    )


def write_run_outcome(path: str | Path, record: RunOutcomeRecord) -> Path:
    """Write ``run_outcome.json`` next to the Palace run it classifies."""
    target = Path(path)
    target.write_text(json.dumps(record.to_dict(), indent=2) + "\n", encoding="utf-8")
    return target
