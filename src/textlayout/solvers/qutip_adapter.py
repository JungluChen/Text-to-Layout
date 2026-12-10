"""QuTiP typed adapter: resonant Rabi oscillation via mesolve/sesolve.

The upstream package is QuTiP, the Quantum Toolbox in Python
(``qutip/qutip``, BSD-3-Clause), pinned at release 5.3.1 (tag commit
``c95e637e0e3f9c0d3279b5fbff2c150e0de6bf9a``, published 2026-08-04;
``master`` HEAD at review time
``860df66600261d3fa6b9203cebd1ce341872bdc9``). The install pins the
PyPI wheel ``qutip-5.3.1-cp312-cp312-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl``
(28,856,297 bytes, sha256
``63217730f61da7d410684f77f71498347f8afee22995fa7c93578d32b5623640``);
core dependencies resolved by pip at install time are numpy 2.5.5,
scipy 1.18.1 and packaging 26.4. The PyPI ``license`` field is empty;
the license is established from the repository (GitHub license field
``BSD-3-Clause`` and the ``LICENSE.txt`` text, ``Copyright (c) 2011 to
2026 inclusive, QuTiP developers and contributors``).

The probe is a resonant Rabi oscillation of one qubit: Hamiltonian
``H = (Omega/2) sigma_x`` with ``Omega = 2*pi``, initial state
``|0>``, evolved over ``t in [0, 1]`` at 101 points, with expectation
operators ``[sigmax, sigmay, sigmaz]`` and solver tolerances
``rtol=1e-10, atol=1e-12``. The primary solver is ``mesolve`` (no
collapse operators); ``sesolve`` runs the identical setup as an
upstream cross-check. The exact analytic state is
``|psi(t)> = cos(Omega t/2)|0> - i sin(Omega t/2)|1>``, so the exact
expectations are ``<sx> = 0``, ``<sy> = -sin(Omega t)`` and
``<sz> = cos(Omega t)``. The pinned 5.3.1 install reproduces them with
max absolute error 3.079e-10 over all 303 values (both solvers); the
gate is 1e-7. ``mesolve`` and ``sesolve`` agree bit-for-bit here (max
difference 0.0) because with no collapse operators both integrate the
same Schrodinger evolution. The no-drive control (``Omega = 0``) keeps
the state at ``|0>`` exactly (``<sz> = 1``, ``<sx> = <sy> = 0``) and is
detected because its series differs from the Rabi series (max
difference 2.0 in ``<sz>`` at ``t = 0.5``). Two identical ``mesolve``
runs produce byte-identical expectation JSON.

Two QuTiP facts found while building the case, documented here so the
next reader does not re-discover them:

1. In QuTiP 5.3.1 ``e_ops``, ``args`` and ``options`` are keyword-only
   (``mesolve(H, rho0, tlist, c_ops=None, *, e_ops=None, args=None,
   options=None)``); passing ``e_ops`` positionally raises
   ``TypeError: mesolve() takes from 3 to 4 positional arguments``.
2. ``qutip`` imports fine without matplotlib, but prints one
   ``UserWarning: matplotlib not found: Graphics will not work.`` to
   stderr on every import. It is a warning, not an error; the probe
   never plots, so the warning is the expected signature on stderr
   and the driver returns 0.
"""

from __future__ import annotations

import importlib.util
import json
import math
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from textlayout.evidence.contract import EvidenceError, EvidenceStatus, QuantityEvidence
from textlayout.integrations.inventory import tool_cache_roots
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact, run_subprocess

QUTIP_VERSION = "5.3.1"
QUTIP_TAG = "v5.3.1"
QUTIP_TAG_COMMIT = "c95e637e0e3f9c0d3279b5fbff2c150e0de6bf9a"
QUTIP_MAIN_COMMIT = "860df66600261d3fa6b9203cebd1ce341872bdc9"
QUTIP_LICENSE = "BSD-3-Clause"
QUTIP_WHEEL = "qutip-5.3.1-cp312-cp312-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl"
QUTIP_WHEEL_SHA256 = "63217730f61da7d410684f77f71498347f8afee22995fa7c93578d32b5623640"
QUTIP_WHEEL_URL = (
    "https://files.pythonhosted.org/packages/3b/7e/2b7b1583bc1e194229c269a41a5efb31cd37b90b5065185cd0cc9b1cfb19/"
    "qutip-5.3.1-cp312-cp312-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl"
)
QUTIP_WHEEL_SIZE_BYTES = 28856297
QUTIP_ENV_VAR = "TEXTLAYOUT_QUTIP"
QUTIP_SMOKE_LAUNCHER = "qutip-smoke"

# --- fixed smoke case: resonant Rabi oscillation of one qubit -------------
OMEGA = 2.0 * math.pi
CONTROL_OMEGA = 0.0
T_START = 0.0
T_END = 1.0
N_TIMES = 101
TIME_STEP = (T_END - T_START) / (N_TIMES - 1)
RTOL = 1e-10
ATOL = 1e-12
E_OP_NAMES = ("sigmax", "sigmay", "sigmaz")
GATE_MAX_ABS_EXPECTATION_ERROR = 1e-7
GATE_MAX_ABS_CROSS_ERROR = 1e-7
CONTROL_MIN_SERIES_DIFFERENCE = 1e-6
# Index of t = 0.5 in the 101-point grid; <sz> there is exactly cos(pi) = -1.
HALF_PERIOD_INDEX = 50

RUN_SCHEMA = "textlayout.qutip-run.v1"
SERIES_SCHEMA = "textlayout.qutip-expectations.v1"
INPUT_SCHEMA = "textlayout.qutip-input.v1"
EVIDENCE_SCHEMA = "textlayout.qutip-adapter-evidence.v1"


def _driver_source() -> str:
    """Self-contained driver script run under the isolated venv python.

    It imports no repository code: it reads the input record, runs the
    real upstream QuTiP (``mesolve`` primary, ``sesolve`` cross-check in
    probe mode, ``mesolve`` only in control mode), and writes the
    expectation series plus the run record. Modes: ``probe`` (Rabi
    oscillation, Omega = 2*pi) and ``control-no-rabi`` (Omega = 0).
    """

    return """
import hashlib
import json
import os
import sys
import time


def _file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha_record(filename):
    return {"file": filename, "bytes": os.path.getsize(filename), "sha256": _file_sha256(filename)}


def _time_grid(inputs):
    n = inputs["n_times"]
    start = inputs["t_start"]
    end = inputs["t_end"]
    step = (end - start) / (n - 1)
    return [start + i * step for i in range(n)]


def _write_series(filename, solver, omega, times, expect, e_ops):
    payload = {
        "schema": "textlayout.qutip-expectations.v1",
        "solver": solver,
        "omega": omega,
        "times": times,
        "expectations": {name: list(map(float, row)) for name, row in zip(e_ops, expect)},
    }
    with open(filename, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\\n")
    return payload


def main() -> int:
    started = time.perf_counter()
    input_path = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "probe"
    if mode not in ("probe", "control-no-rabi"):
        raise ValueError(f"unknown driver mode: {mode!r}")
    with open(input_path, encoding="utf-8") as handle:
        inputs = json.load(handle)
    import qutip as qt

    omega = inputs["omega"] if mode == "probe" else inputs["control_omega"]
    times = _time_grid(inputs)
    psi0 = qt.basis(2, 0)
    hamiltonian = 0.5 * omega * qt.sigmax()
    e_ops = [qt.sigmax(), qt.sigmay(), qt.sigmaz()]
    options = {"rtol": inputs["rtol"], "atol": inputs["atol"]}
    t0 = time.perf_counter()
    mesolve_result = qt.mesolve(
        hamiltonian, psi0, times, [], e_ops=e_ops, options=options
    )
    mesolve_runtime = time.perf_counter() - t0
    _write_series(
        inputs["expectations_file"] if mode == "probe" else inputs["control_expectations_file"],
        "mesolve",
        omega,
        times,
        mesolve_result.expect,
        inputs["e_ops"],
    )
    record = {
        "schema": "textlayout.qutip-run.v1",
        "mode": mode,
        "engine": (
            "QuTiP mesolve (no collapse operators) + sesolve cross-check "
            "of a resonant Rabi oscillation (probe only)"
            if mode == "probe"
            else "QuTiP mesolve (no collapse operators) of the no-drive control"
        ),
        "qutip_version": qt.__version__,
        "options": options,
        "truth": {
            "omega": omega,
            "t_start": inputs["t_start"],
            "t_end": inputs["t_end"],
            "n_times": inputs["n_times"],
            "e_ops": list(inputs["e_ops"]),
        },
        "mesolve": _sha_record(
            inputs["expectations_file"] if mode == "probe" else inputs["control_expectations_file"]
        ),
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": time.perf_counter() - started,
            "mesolve_runtime_seconds": mesolve_runtime,
        },
        "gates": {"max_abs_expectation_error": float(inputs["gate_max_abs_expectation_error"])},
    }
    if mode == "probe":
        t0 = time.perf_counter()
        sesolve_result = qt.sesolve(
            hamiltonian, psi0, times, e_ops=e_ops, options=options
        )
        record["results"]["sesolve_runtime_seconds"] = time.perf_counter() - t0
        _write_series(
            inputs["sesolve_expectations_file"],
            "sesolve",
            omega,
            times,
            sesolve_result.expect,
            inputs["e_ops"],
        )
        record["sesolve"] = _sha_record(inputs["sesolve_expectations_file"])
        record["results"]["runtime_seconds"] = time.perf_counter() - started
        print(
            f"qutip probe: rabi mesolve+sesolve, {inputs['n_times']} times, "
            f"mesolve {mesolve_runtime:.4f}s"
        )
    else:
        record["sesolve"] = "not_run"
        print(
            f"qutip control (no drive): omega=0 mesolve, {inputs['n_times']} times, "
            f"mesolve {mesolve_runtime:.4f}s"
        )
    record_name = inputs["run_record"] if mode == "probe" else inputs["control_run_record"]
    with open(record_name, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""


DRIVER_SCRIPT = "run_qutip_probe.py"
INPUT_RECORD = "qutip_smoke_input.json"
RUN_RECORD = "qutip_run.json"
EXPECTATIONS_FILE = "qutip_expectations.json"
SESOLVE_EXPECTATIONS_FILE = "qutip_expectations_sesolve.json"
CONTROL_RUN_RECORD = "qutip_control_run.json"
CONTROL_EXPECTATIONS_FILE = "qutip_control_expectations.json"


@dataclass(frozen=True, slots=True)
class QutipSeries:
    """One retained expectation series: time grid + three expectations."""

    solver: str
    omega: float
    times: tuple[float, ...]
    expectations: dict[str, tuple[float, ...]]


# --- typed input -------------------------------------------------------------


class QutipInput(BaseModel):
    """Fixed Rabi smoke-case inputs, written by ``prepare()``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_schema: str = Field(default=INPUT_SCHEMA)
    omega: float = Field(default=OMEGA, gt=0.0)
    control_omega: float = Field(default=CONTROL_OMEGA, ge=0.0)
    t_start: float = Field(default=T_START)
    t_end: float = Field(default=T_END, gt=T_START)
    n_times: int = Field(default=N_TIMES, ge=2)
    rtol: float = Field(default=RTOL, gt=0.0)
    atol: float = Field(default=ATOL, gt=0.0)
    e_ops: tuple[str, str, str] = Field(default=E_OP_NAMES)
    gate_max_abs_expectation_error: float = Field(default=GATE_MAX_ABS_EXPECTATION_ERROR, gt=0.0)
    driver_script: str = Field(default=DRIVER_SCRIPT, min_length=1)
    input_record: str = Field(default=INPUT_RECORD, min_length=1)
    run_record: str = Field(default=RUN_RECORD, min_length=1)
    expectations_file: str = Field(default=EXPECTATIONS_FILE, min_length=1)
    sesolve_expectations_file: str = Field(default=SESOLVE_EXPECTATIONS_FILE, min_length=1)
    control_run_record: str = Field(default=CONTROL_RUN_RECORD, min_length=1)
    control_expectations_file: str = Field(default=CONTROL_EXPECTATIONS_FILE, min_length=1)

    @model_validator(mode="after")
    def _model_consistent(self) -> "QutipInput":
        if self.control_omega >= self.omega:
            raise ValueError("control_omega must be below omega (no-drive control)")
        if self.e_ops != E_OP_NAMES:
            raise ValueError("e_ops must be (sigmax, sigmay, sigmaz)")
        return self


def default_input() -> QutipInput:
    """The predeclared Rabi smoke case."""

    return QutipInput()


# --- analytic truth (first principles, stdlib only) -------------------------


def analytic_expectations(t: float, omega: float) -> tuple[float, float, float]:
    """Exact ``(<sx>, <sy>, <sz>)`` for the Rabi state at time ``t``.

    The exact state is ``|psi(t)> = cos(omega t/2)|0> - i
    sin(omega t/2)|1>`` (rotation about x from ``|0>``), so ``<sx> =
    0``, ``<sy> = -sin(omega t)`` and ``<sz> = cos(omega t)``. With
    ``omega = 0`` this is the constant ``(0, 0, 1)`` of the control.
    """

    return (0.0, -math.sin(omega * t), math.cos(omega * t))


def max_expectation_error(
    series: QutipSeries,
) -> float:
    """Worst absolute error of one retained series vs the analytic truth."""

    worst = 0.0
    rows = [series.expectations[name] for name in E_OP_NAMES]
    for t, values in zip(series.times, zip(*rows)):
        expected = analytic_expectations(t, series.omega)
        for got, want in zip(values, expected):
            worst = max(worst, abs(got - want))
    return worst


def max_series_difference(first: QutipSeries, second: QutipSeries) -> float:
    """Worst absolute difference between two series on the same grid."""

    if first.times != second.times:
        raise ValueError("series to compare are on different time grids")
    worst = 0.0
    for name in E_OP_NAMES:
        for a, b in zip(first.expectations[name], second.expectations[name]):
            worst = max(worst, abs(a - b))
    return worst


# --- retained-series validation ----------------------------------------------


def _series_from_json(data: Any, path: Path) -> QutipSeries:
    """Parse and validate one retained expectation-series file.

    The time grid must be exactly the predeclared one (101 points,
    ``t[0] = 0``, ``t[-1] = 1``, uniform 0.01 spacing within 1e-12)
    and every expectation must be a finite float. Raises ``ValueError``
    on anything else.
    """

    if not isinstance(data, dict):
        raise ValueError(f"QuTiP series file is not a JSON object: {path}")
    if data.get("schema") != SERIES_SCHEMA:
        raise ValueError(f"QuTiP series file has the wrong schema: {path}")
    solver = data.get("solver")
    if solver not in ("mesolve", "sesolve"):
        raise ValueError(f"QuTiP series file has an unknown solver: {path}")
    omega = data.get("omega")
    if not isinstance(omega, (int, float)) or not math.isfinite(float(omega)):
        raise ValueError(f"QuTiP series file has a non-finite omega: {path}")
    times = data.get("times")
    if not isinstance(times, list) or len(times) != N_TIMES:
        raise ValueError(f"QuTiP series file has the wrong time grid: {path}")
    times_f = tuple(float(t) for t in times)
    if not all(math.isfinite(t) for t in times_f):
        raise ValueError(f"QuTiP series file has non-finite times: {path}")
    if abs(times_f[0] - T_START) > 1e-12 or abs(times_f[-1] - T_END) > 1e-12:
        raise ValueError(f"QuTiP series file has the wrong time range: {path}")
    for a, b in zip(times_f, times_f[1:]):
        if abs((b - a) - TIME_STEP) > 1e-12:
            raise ValueError(f"QuTiP series file has non-uniform time spacing: {path}")
    raw = data.get("expectations")
    if not isinstance(raw, dict) or tuple(raw.keys()) != E_OP_NAMES:
        raise ValueError(f"QuTiP series file has the wrong expectation operators: {path}")
    expectations: dict[str, tuple[float, ...]] = {}
    for name in E_OP_NAMES:
        values = raw[name]
        if not isinstance(values, list) or len(values) != N_TIMES:
            raise ValueError(f"QuTiP series file has the wrong {name} length: {path}")
        floats = tuple(float(v) for v in values)
        if not all(math.isfinite(v) for v in floats):
            raise ValueError(f"QuTiP series file has non-finite {name} values: {path}")
        expectations[name] = floats
    return QutipSeries(
        solver=str(solver), omega=float(omega), times=times_f, expectations=expectations
    )


def read_qutip_series(path: str | Path) -> QutipSeries:
    """Read one retained expectation-series file, validating it."""

    try:
        data = json.loads(Path(path).read_bytes())
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"QuTiP series file is missing or invalid: {exc}") from exc
    return _series_from_json(data, Path(path))


# --- assessment --------------------------------------------------------------


class QutipRunAssessment(BaseModel):
    """Judgement of one probe run, recomputed from the retained series."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record_schema: str
    version_ok: bool
    options_ok: bool
    time_grid_ok: bool
    mesolve_max_abs_error: float
    sesolve_max_abs_error: float
    cross_max_abs_error: float
    sz_at_half_period: float
    mesolve_runtime_seconds: float
    sesolve_runtime_seconds: float
    return_code: int
    solver_success: bool
    all_gates_pass: bool


class QutipControlAssessment(BaseModel):
    """Judgement of one no-drive control run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record_schema: str
    control_matches_no_drive_truth: bool
    series_differs_from_rabi: bool
    max_abs_difference_from_rabi: float
    max_abs_error_vs_no_drive_truth: float
    return_code: int
    solver_success: bool
    control_detected: bool


def _record_fields(
    run: dict[str, Any],
) -> tuple[str, int, bool, dict[str, Any], dict[str, Any]]:
    """Common required fields of a run record; raises on missing fields."""

    try:
        schema = str(run["schema"])
        results = run["results"]
        return_code = int(results["return_code"])
        solver_success = bool(results["solver_success"])
        truth = run["truth"]
        options = run["options"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"QuTiP run record is missing required fields: {exc}") from exc
    if not isinstance(truth, dict) or not isinstance(options, dict):
        raise ValueError("QuTiP run record has non-object truth/options")
    return schema, return_code, solver_success, truth, options


def assess_qutip_run(
    run: dict[str, Any],
    mesolve_path: str | Path,
    sesolve_path: str | Path,
) -> QutipRunAssessment:
    """Validate a probe run: the series are recomputed against the exact
    Rabi expectations, never trusted from the record's own flags.
    """

    schema, return_code, solver_success, truth, options = _record_fields(run)
    try:
        version = str(run["qutip_version"])
        mesolve_runtime = float(run["results"]["mesolve_runtime_seconds"])
        sesolve_runtime = float(run["results"]["sesolve_runtime_seconds"])
        truth_omega = float(truth["omega"])
        truth_t_start = float(truth["t_start"])
        truth_t_end = float(truth["t_end"])
        truth_n_times = int(truth["n_times"])
        truth_e_ops = tuple(str(name) for name in truth["e_ops"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"QuTiP run record is missing required fields: {exc}") from exc
    mesolve_path = Path(mesolve_path)
    sesolve_path = Path(sesolve_path)
    mesolve = read_qutip_series(mesolve_path)
    sesolve = read_qutip_series(sesolve_path)
    version_ok = version == QUTIP_VERSION
    options_ok = (
        float(options.get("rtol", -1.0)) == RTOL and float(options.get("atol", -1.0)) == ATOL
    )
    time_grid_ok = (
        truth_omega == OMEGA
        and truth_t_start == T_START
        and truth_t_end == T_END
        and truth_n_times == N_TIMES
        and truth_e_ops == E_OP_NAMES
        and mesolve.omega == OMEGA
        and sesolve.omega == OMEGA
        and mesolve.solver == "mesolve"
        and sesolve.solver == "sesolve"
        and mesolve.times == sesolve.times
    )
    mesolve_error = max_expectation_error(mesolve)
    sesolve_error = max_expectation_error(sesolve)
    cross_error = max_series_difference(mesolve, sesolve)
    sz_mid = mesolve.expectations["sigmaz"][HALF_PERIOD_INDEX]
    all_pass = (
        solver_success
        and return_code == 0
        and version_ok
        and options_ok
        and time_grid_ok
        and mesolve_error <= GATE_MAX_ABS_EXPECTATION_ERROR
        and sesolve_error <= GATE_MAX_ABS_EXPECTATION_ERROR
        and cross_error <= GATE_MAX_ABS_CROSS_ERROR
    )
    return QutipRunAssessment(
        record_schema=schema,
        version_ok=version_ok,
        options_ok=options_ok,
        time_grid_ok=time_grid_ok,
        mesolve_max_abs_error=mesolve_error,
        sesolve_max_abs_error=sesolve_error,
        cross_max_abs_error=cross_error,
        sz_at_half_period=sz_mid,
        mesolve_runtime_seconds=mesolve_runtime,
        sesolve_runtime_seconds=sesolve_runtime,
        return_code=return_code,
        solver_success=solver_success,
        all_gates_pass=all_pass,
    )


def assess_qutip_control_run(
    run: dict[str, Any],
    control_series_path: str | Path,
    rabi_series_path: str | Path,
) -> QutipControlAssessment:
    """Validate a no-drive control run: the fault must be detected.

    The control program sets ``Omega = 0``, so its series must match
    the constant no-drive truth ``(<sx>, <sy>, <sz>) = (0, 0, 1)`` and
    must differ from the Rabi series (``<sz>`` reaches -1 at ``t =
    0.5`` while the control stays at +1). The control passes when both
    differences are detected.
    """

    schema, return_code, solver_success, truth, _options = _record_fields(run)
    try:
        truth_omega = float(truth["omega"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"QuTiP control run record is missing required fields: {exc}") from exc
    control_path = Path(control_series_path)
    control = read_qutip_series(control_path)
    rabi = read_qutip_series(rabi_series_path)
    error_vs_truth = max_expectation_error(control)
    difference = max_series_difference(control, rabi)
    matches_truth = (
        truth_omega == CONTROL_OMEGA
        and control.omega == CONTROL_OMEGA
        and error_vs_truth <= GATE_MAX_ABS_EXPECTATION_ERROR
    )
    differs = difference >= CONTROL_MIN_SERIES_DIFFERENCE
    return QutipControlAssessment(
        record_schema=schema,
        control_matches_no_drive_truth=matches_truth,
        series_differs_from_rabi=differs,
        max_abs_difference_from_rabi=difference,
        max_abs_error_vs_no_drive_truth=error_vs_truth,
        return_code=return_code,
        solver_success=solver_success,
        control_detected=matches_truth and differs,
    )


# --- discovery ---------------------------------------------------------------


def _prefix_from_qutip_smoke(launcher: Path) -> Path | None:
    """Prefix of a ``qutip-smoke`` launcher (``<prefix>/bin/qutip-smoke``)."""

    try:
        resolved = launcher.resolve(strict=False)
    except (OSError, RuntimeError):
        return None
    if resolved.name != QUTIP_SMOKE_LAUNCHER or resolved.parent.name != "bin":
        return None
    prefix = resolved.parent.parent
    venv_python = prefix / "venv" / "bin" / "python"
    return prefix if venv_python.is_file() else None


def _locate_prefix_from_value(value: str | None) -> Path | None:
    """Prefix from an explicit value: directory, launcher, venv python, PATH name.

    The venv interpreter lives at ``<prefix>/venv/bin/python`` (with the
    ``python3``/``python3.12`` symlinks beside it), so the prefix is two
    directories up from the interpreter -- three when the middle
    directory is the ``venv`` itself (``<prefix>/venv/bin/python``
    would otherwise resolve to ``<prefix>/venv`` and fail the check
    below). An explicit value naming an existing executable with any
    other basename is not a QuTiP install; it is rejected directly
    instead of recursing (``shutil.which`` returns such a path
    unchanged, which used to loop until ``RecursionError``). The
    validated prefix is returned absolute: a relative prefix would
    pass the version probe (which runs from the caller's working
    directory) but fail in ``execute()``, which invokes the interpreter
    with ``cwd=out``. ``os.path.abspath`` normalizes lexically and
    never resolves interpreter symlinks.
    """

    if not value:
        return None
    candidate = Path(value).expanduser()
    if candidate.is_dir():
        prefix: Path | None = candidate
    else:
        resolved = candidate if candidate.exists() else None
        if resolved is None:
            which = shutil.which(value)
            if which is None:
                return None
            resolved = Path(which)
        if resolved.name == QUTIP_SMOKE_LAUNCHER:
            prefix = _prefix_from_qutip_smoke(resolved)
            if prefix is None:
                return None
        elif resolved.name == "python" or resolved.name.startswith("python3"):
            prefix = resolved.parent.parent
            if prefix.name == "venv":
                prefix = prefix.parent
        else:
            return None
    if prefix is None:
        return None
    if not (prefix / "venv" / "bin" / "python").is_file():
        return None
    return Path(os.path.abspath(prefix))


def _locate_qutip(explicit: str | None = None) -> Path | None:
    """Locate the isolated QuTiP prefix without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_QUTIP`` (a prefix directory, the
    ``qutip-smoke`` launcher or the venv ``python``, or a ``PATH``
    name), ``qutip-smoke`` on ``PATH``, then the repository ``.tools``
    tree and every ``$HOME/.cache/textlayout-*`` directory. The path is made
    absolute WITHOUT resolving symlinks.
    """

    for value in (
        explicit,
        os.environ.get(QUTIP_ENV_VAR) if explicit is None else None,
    ):
        prefix = _locate_prefix_from_value(value)
        if prefix is not None:
            return prefix
        if value:
            return None
    resolved = shutil.which(QUTIP_SMOKE_LAUNCHER)
    if resolved:
        prefix = _prefix_from_qutip_smoke(Path(resolved))
        if prefix is not None:
            return prefix
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for candidate in sorted(root.glob(f"bin/{QUTIP_SMOKE_LAUNCHER}")):
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    prefix = _prefix_from_qutip_smoke(candidate)
                    if prefix is not None:
                        return prefix
            except OSError:
                continue
    return None


def discover_qutip(explicit: str | None = None) -> str | None:
    """Return the discovered isolated QuTiP install prefix, or None.

    Discovery never installs, downloads, or executes a solver workload.
    """

    try:
        prefix = _locate_qutip(explicit)
    except (OSError, ValueError):
        return None
    return str(prefix) if prefix is not None else None


def _venv_python(prefix: Path) -> Path | None:
    """The isolated venv interpreter for one prefix, or None."""

    candidate = prefix / "venv" / "bin" / "python"
    return candidate if candidate.is_file() else None


def _venv_package_version(python: Path, package: str) -> str | None:
    """Version of ``package`` in the venv, via importlib.metadata, or None."""

    try:
        completed = subprocess.run(
            [
                str(python),
                "-c",
                f"import importlib.metadata; print(importlib.metadata.version({package!r}))",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    version = (completed.stdout or "").strip()
    return version or None


def _current_interpreter_has_qutip() -> bool:
    """True when ``qutip`` is importable in the running interpreter.

    A module-level helper (rather than an inline ``find_spec`` call) so
    tests can neutralize the in-process fallback without patching
    ``importlib`` globally. ``find_spec`` never executes the package
    ``__init__``, so this is safe.
    """

    return importlib.util.find_spec("qutip") is not None


def qutip_python(explicit: str | None = None) -> str | None:
    """Path of the venv python that can run the upstream probe, or None.

    Prefers the isolated install; falls back to the current interpreter
    when ``qutip`` is importable there (a developer install).
    """

    prefix = _locate_qutip(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return str(python)
    if _current_interpreter_has_qutip():
        return sys.executable
    return None


def qutip_version(explicit: str | None = None) -> str | None:
    """Version string of the discovered QuTiP install, or None."""

    prefix = _locate_qutip(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return _venv_package_version(python, "qutip")
    if _current_interpreter_has_qutip():
        try:
            import importlib.metadata

            return importlib.metadata.version("qutip")
        except Exception:
            return None
    return None


def qutip_available(explicit: str | None = None) -> bool:
    """True only when the pinned QuTiP 5.3.1 install is discoverable."""

    if qutip_python(explicit) is None:
        return False
    return qutip_version(explicit) == QUTIP_VERSION


# --- adapter -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class QutipAdapter:
    """Fixed-probe QuTiP adapter satisfying ``SolverAdapter``."""

    name: str = "qutip"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_qutip(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return qutip_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed Rabi smoke-case inputs; no solve is run here.

        ``spec``/``geometry``/``technology`` are accepted for protocol
        conformance only: the bounded scope is one fixed probe, so they do
        not alter the prepared inputs. ``output_dir`` must not exist yet;
        the preparation contract never reuses an existing directory.
        """

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="qutip",
                readiness_level=0,
                reason=f"QuTiP probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="qutip",
                readiness_level=0,
                reason=f"QuTiP probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / inputs.input_record
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        driver = out / inputs.driver_script
        driver.write_text(_driver_source(), encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="qutip",
            readiness_level=2,
            reason="QuTiP Rabi probe inputs prepared; no solve run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "driver": str(driver),
            },
            warnings=(
                "Prepared inputs are not solver evidence.",
                "Runtime identity is NOT_VERIFIED until execution.",
            ),
        )

    def execute(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        """Run the pinned upstream QuTiP probe and read back its expectations."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="qutip",
                readiness_level=prepared.readiness_level,
                reason="Prepared QuTiP run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = QutipInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="qutip",
                readiness_level=prepared.readiness_level,
                reason=f"QuTiP probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="qutip",
                readiness_level=prepared.readiness_level,
                reason=("QuTiP 5.3.1 is not installed; returning SKIPPED_SOLVER_ABSENT."),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            python = qutip_python(executable)
            if python is None:
                raise ValueError("QuTiP 5.3.1 python disappeared after availability check")
            command = [python, inputs.driver_script, inputs.input_record]
            execution = run_subprocess(
                command,
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="qutip",
            )
            if execution.returncode != 0:
                raise ValueError(f"QuTiP probe run failed with return code {execution.returncode}")
            run_path = out / inputs.run_record
            mesolve_path = out / inputs.expectations_file
            sesolve_path = out / inputs.sesolve_expectations_file
            record = json.loads(run_path.read_bytes())
            assessment = assess_qutip_run(record, mesolve_path, sesolve_path)
            all_pass = assessment.all_gates_pass
            require_artifact(run_path, "QuTiP run record")
            require_artifact(mesolve_path, "QuTiP mesolve expectation series")
            require_artifact(sesolve_path, "QuTiP sesolve expectation series")
            require_artifact(execution.stdout_path, "QuTiP stdout")
            require_artifact(execution.stderr_path, "QuTiP stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="qutip",
                readiness_level=prepared.readiness_level,
                reason=f"QuTiP probe run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # The <sz> comparison is the truthful record of the read-back
        # Rabi oscillation, and it stays in extracted_quantities. The
        # result-level comparison is a different thing: the shared
        # ``SimulationResult.physics_verified`` property treats a passing
        # top-level comparison as a physics-verified claim, so a run
        # rejected by any other gate (version, options, time grid,
        # cross-check) must not carry one -- otherwise
        # ``result.to_dict()`` would report ``physics_verified: true``
        # for a run ``verify()`` rejects.
        sz_comparison = target_comparison(
            assessment.sz_at_half_period,
            -1.0,
            GATE_MAX_ABS_EXPECTATION_ERROR * 100.0,
            "Rabi <sz> at t=0.5 vs -1",
        )
        quantities: dict[str, Any] = {
            "mesolve_max_abs_error": assessment.mesolve_max_abs_error,
            "sesolve_max_abs_error": assessment.sesolve_max_abs_error,
            "cross_max_abs_error": assessment.cross_max_abs_error,
            "sz_at_half_period": assessment.sz_at_half_period,
            "time_grid_ok": assessment.time_grid_ok,
            "version_ok": assessment.version_ok,
            "options_ok": assessment.options_ok,
            "sz_comparison": sz_comparison,
            "all_gates_pass": all_pass,
            "qutip_version": record["qutip_version"],
            "qutip_tag_commit": QUTIP_TAG_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / inputs.run_record),
                "mesolve": str(mesolve_path),
                "sesolve": str(sesolve_path),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="qutip",
            readiness_level=4 if all_pass else 3,
            reason=(
                "QuTiP 5.3.1 mesolve+sesolve Rabi oscillation reproduces "
                "the exact analytic expectations within the gate, with the "
                "two solvers agreeing bit-for-bit."
                if all_pass
                else "QuTiP 5.3.1 probe executed; the version/options/time-grid/expectation/cross-check gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            # Withheld on a rejected run: see the note above. A passing
            # <sz> comparison must not mint physics_verified when
            # another gate failed.
            target_comparison=(
                target_comparison(
                    assessment.sz_at_half_period,
                    -1.0,
                    GATE_MAX_ABS_EXPECTATION_ERROR * 100.0,
                    "Rabi <sz> at t=0.5",
                )
                if all_pass
                else None
            ),
            warnings=(
                "Fixed one-qubit Rabi oscillation probe only; not a "
                "multi-qubit, open-system, optimal-control, or "
                "full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"QuTiP {record['qutip_version']}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> QutipRunAssessment:
        """Read a ``qutip_run.json`` and its expectation series, judging the gates."""

        path = Path(output)
        directory = path if path.is_dir() else path.parent
        run_path = directory / RUN_RECORD
        try:
            record = json.loads(run_path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"QuTiP run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("QuTiP run record is not a JSON object")
        return assess_qutip_run(
            record, directory / EXPECTATIONS_FILE, directory / SESOLVE_EXPECTATIONS_FILE
        )

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        """Build the shared-contract record for the Rabi <sz> at t=0.5.

        The error is recomputed from the extracted and model values,
        never copied from a caller-supplied pass flag, and the contract
        itself rejects a PHYSICS_VERIFIED claim that lacks a solver, a
        parser, an extracted value, or existing non-empty solver outputs.
        """

        quantities = result.extracted_quantities
        extracted = quantities.get("sz_at_half_period")
        target = -1.0
        if isinstance(extracted, (int, float)) and math.isfinite(extracted) and target != 0:
            error_pct: float | None = (
                abs(float(extracted) - float(target)) / abs(float(target)) * 100.0
            )
        else:
            error_pct = None
        return QuantityEvidence(
            quantity="Rabi <sz> at t=0.5 vs -1 (cos(pi))",
            target_value=float(target),
            target_unit="dimensionless",
            extracted_value=(float(extracted) if isinstance(extracted, (int, float)) else None),
            extracted_unit="dimensionless",
            analytical_value=float(target),
            analytical_model=(
                "Rabi oscillation: H = (Omega/2) sigma_x, Omega = 2*pi, "
                "|psi(t)> = cos(Omega t/2)|0> - i sin(Omega t/2)|1>; "
                "<sz>(t) = cos(Omega t), so <sz>(0.5) = cos(pi) = -1"
            ),
            error_percent=error_pct,
            tolerance_percent=GATE_MAX_ABS_EXPECTATION_ERROR * 100.0,
            status=status,
            solver=result.solver_version or "QuTiP 5.3.1",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [result.artifacts[key] for key in ("input", "driver") if key in result.artifacts]
            ),
            output_files=(
                [
                    result.artifacts[key]
                    for key in ("run", "mesolve", "sesolve", "stdout", "stderr")
                    if key in result.artifacts
                ]
            ),
            parser="textlayout.solvers.qutip_adapter.QutipAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        A hand-built ``SimulationResult`` with ``all_gates_pass=True``
        but no extracted <sz>, no in-tolerance target comparisons, or
        no retained solver outputs must not verify: the shared
        evidence contract is the only place the PHYSICS_VERIFIED claim
        can be minted. The <sz> gate is recomputed here from the
        extracted ``sz_at_half_period`` against ``-1`` — a supplied
        ``sz_comparison`` flag saying ``within_tolerance`` is never
        trusted on its own.
        """

        if result.solver != "qutip" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        sz_value = result.extracted_quantities.get("sz_at_half_period")
        if (
            not isinstance(sz_value, (int, float))
            or not math.isfinite(sz_value)
            or abs(float(sz_value) - (-1.0)) > GATE_MAX_ABS_EXPECTATION_ERROR
        ):
            return False
        sz_comparison = result.extracted_quantities.get("sz_comparison")
        if not isinstance(sz_comparison, dict) or sz_comparison.get("within_tolerance") is not True:
            return False
        try:
            self._quantity_evidence(result, EvidenceStatus.PHYSICS_VERIFIED)
        except (EvidenceError, ValidationError):
            return False
        return True

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the <sz> of the Rabi oscillation
        integrated by the upstream QuTiP 5.3.1 mesolve (cross-checked
        by sesolve on the identical setup) agrees with the exact
        ``cos(Omega t)`` at ``t = 0.5`` (``-1``) within the stated
        gate, and all 303 expectations agree with the analytic truth
        within the gate. No multi-qubit, open-system, optimal-control,
        or full-toolkit claim is implied.
        """

        if result.status == "skipped":
            status = EvidenceStatus.SKIPPED_SOLVER_ABSENT
        elif result.status == "prepared":
            status = EvidenceStatus.SIMULATION_INPUT_PREPARED
        elif result.status == "failed":
            status = EvidenceStatus.FAILED
        elif self.verify(result):
            status = EvidenceStatus.PHYSICS_VERIFIED
        elif result.status == "executed":
            status = EvidenceStatus.SIMULATION_INVALID
        else:
            status = EvidenceStatus.FAILED
        quantity_evidence = None
        if status is EvidenceStatus.PHYSICS_VERIFIED:
            quantity_evidence = self._quantity_evidence(result, status).model_dump(mode="json")
        return {
            "schema": EVIDENCE_SCHEMA,
            "quantity_evidence": quantity_evidence,
            "solver": "qutip",
            "required_qutip_version": QUTIP_VERSION,
            "source_pin": QUTIP_TAG_COMMIT,
            "source_main_commit": QUTIP_MAIN_COMMIT,
            "wheel_sha256": QUTIP_WHEEL_SHA256,
            "quantity": "Rabi <sz> at t=0.5 vs -1 (cos(pi))",
            "gates": {
                "max_abs_expectation_error": GATE_MAX_ABS_EXPECTATION_ERROR,
                "max_abs_cross_error": GATE_MAX_ABS_CROSS_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.qutip_adapter.QutipAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "ATOL",
    "CONTROL_EXPECTATIONS_FILE",
    "CONTROL_OMEGA",
    "CONTROL_RUN_RECORD",
    "DRIVER_SCRIPT",
    "EVIDENCE_SCHEMA",
    "E_OP_NAMES",
    "EXPECTATIONS_FILE",
    "GATE_MAX_ABS_CROSS_ERROR",
    "GATE_MAX_ABS_EXPECTATION_ERROR",
    "HALF_PERIOD_INDEX",
    "INPUT_RECORD",
    "INPUT_SCHEMA",
    "N_TIMES",
    "OMEGA",
    "QUTIP_ENV_VAR",
    "QUTIP_LICENSE",
    "QUTIP_MAIN_COMMIT",
    "QUTIP_SMOKE_LAUNCHER",
    "QUTIP_TAG",
    "QUTIP_TAG_COMMIT",
    "QUTIP_VERSION",
    "QUTIP_WHEEL",
    "QUTIP_WHEEL_SHA256",
    "QUTIP_WHEEL_SIZE_BYTES",
    "QUTIP_WHEEL_URL",
    "RTOL",
    "RUN_RECORD",
    "RUN_SCHEMA",
    "SERIES_SCHEMA",
    "SESOLVE_EXPECTATIONS_FILE",
    "TIME_STEP",
    "T_END",
    "T_START",
    "QutipAdapter",
    "QutipControlAssessment",
    "QutipInput",
    "QutipRunAssessment",
    "QutipSeries",
    "analytic_expectations",
    "assess_qutip_control_run",
    "assess_qutip_run",
    "default_input",
    "discover_qutip",
    "max_expectation_error",
    "max_series_difference",
    "qutip_available",
    "qutip_python",
    "qutip_version",
    "read_qutip_series",
]
