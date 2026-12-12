"""pyGSTi typed adapter: one-qubit gate-sequence probabilities via smq1Q_XY.

The upstream package is pyGSTi, Gate Set Tomography in Python
(``sandialabs/pyGSTi``, Apache-2.0), pinned at release 0.10.2 (tag
``v0.10.2``, tag commit ``6822f1435eda0a875cf7e96068e3d48f4bc3cfcc``,
published 2026-07-30; ``master`` HEAD at review time is the same
commit, so there is no pin-vs-latest gap). The install pins the PyPI
wheel ``pygsti-0.10.2-cp312-cp312-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl``
(24,329,899 bytes, sha256
``1859447350f2e0f774014575418cb504e6a591b996f68934fe9f84b37dbd802c``);
core dependencies resolved by pip at install time are numpy 2.5.5,
scipy 1.18.1, stim 1.16.0, plotly 7.2.0, pandas 3.1.2, matplotlib
3.11.2, networkx 3.7, typing_extensions 4.16.0 and tqdm 4.70.1. The
PyPI ``license`` field is empty; the license is established from the
repository (GitHub license field ``Apache-2.0`` and the ``LICENSE``
file at the repo root, plus a ``NOTICE`` file).

The probe is a six-circuit ladder on the ``smq1Q_XY`` target model
(one qubit, pi/2 X and Y gates ``Gxpi2``/``Gypi2``, preparation
``rho0 = |0>``, POVM ``Mdefault`` in the Z basis), evaluated with the
real upstream ``model.probabilities()`` (forward simulator, exact
probabilities -- no sampling, no GST fitting):

- ``()`` -> (1, 0): the empty circuit leaves ``|0>``.
- ``Gxpi2`` -> (0.5, 0.5): a pi/2 rotation about X.
- ``Gxpi2, Gxpi2`` -> (0, 1): a pi rotation about X flips ``|0>`` to ``|1>``.
- ``Gxpi2 x3`` -> (0.5, 0.5): a 3pi/2 rotation about X.
- ``Gypi2`` -> (0.5, 0.5): a pi/2 rotation about Y.
- ``Gxpi2, Gypi2`` -> (0.5, 0.5): pi/2 about X then pi/2 about Y.

The exact analytic probabilities are recomputed independently in
this adapter from the documented 2x2 unitaries ``Rx(pi/2)`` and
``Ry(pi/2)`` applied to ``|0>`` with the Born rule (stdlib complex
arithmetic only). The pinned 0.10.2 install reproduces them with max
absolute error 2.3e-16 over all 12 probabilities; the gate is 1e-9.
A second upstream path -- manual density-matrix propagation with the
model's own superoperators (``to_dense()`` Pauli-transfer matrices),
preparation vector and POVM effect vectors -- agrees with the forward
simulator to within the same gate. The no-gates control (every gate
label removed, so every circuit is empty) stays at ``(1, 0)`` and is
detected because it differs from the probe ladder (max difference 1.0
at the two-gate entry). Two identical probe runs produce byte-identical
probability JSON.

Three pyGSTi facts found while building the case, documented here so
the next reader does not re-discover them:

1. The modelpack's operations are labelled ``Gxpi2`` and ``Gypi2``
   with a qubit index: circuits need ``("Gxpi2", 0)`` tuples (or the
   ``"Gxpi2:0"`` string form). A bare ``"Gxpi2"`` label raises
   ``KeyError: Cannot create operator for label `Gxpi2` from
   factories. Maybe you forgot the args?``.
2. ``model["Gxpi2"]`` raises ``KeyError`` -- operations are keyed by
   ``Label(('Gxpi2', 0))``, so the cross-check reads them through
   ``model.operations[Label(("Gxpi2", 0))]`` (same for the ``rho0``
   preparation and the ``Mdefault`` POVM).
3. ``probabilities()`` returns unclipped doubles: the empty circuit
   reports ``P(0) = 1.0000000000000002`` (2.2e-16 above 1), so series
   validation allows a 1e-9 overshoot instead of requiring ``p <= 1``.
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

PYGSTI_VERSION = "0.10.2"
PYGSTI_TAG = "v0.10.2"
PYGSTI_TAG_COMMIT = "6822f1435eda0a875cf7e96068e3d48f4bc3cfcc"
PYGSTI_MAIN_COMMIT = "6822f1435eda0a875cf7e96068e3d48f4bc3cfcc"
PYGSTI_LICENSE = "Apache-2.0"
PYGSTI_WHEEL = "pygsti-0.10.2-cp312-cp312-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl"
PYGSTI_WHEEL_SHA256 = "1859447350f2e0f774014575418cb504e6a591b996f68934fe9f84b37dbd802c"
PYGSTI_WHEEL_URL = (
    "https://files.pythonhosted.org/packages/94/df/8c8234056c4ce71275b1e9223cf9f3df1eab1cf042aeeefc0f56f883798a/"
    "pygsti-0.10.2-cp312-cp312-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl"
)
PYGSTI_WHEEL_SIZE_BYTES = 24329899
PYGSTI_ENV_VAR = "TEXTLAYOUT_PYGSTI"
PYGSTI_SMOKE_LAUNCHER = "pygsti-smoke"

# --- fixed smoke case: six-circuit Gxpi2/Gypi2 ladder on smq1Q_XY ---------
MODELPACK = "smq1Q_XY"
LADDER: tuple[tuple[str, ...], ...] = (
    (),
    ("Gxpi2",),
    ("Gxpi2", "Gxpi2"),
    ("Gxpi2", "Gxpi2", "Gxpi2"),
    ("Gypi2",),
    ("Gxpi2", "Gypi2"),
)
GATE_NAMES = ("Gxpi2", "Gypi2")
GATE_MAX_ABS_PROBABILITY_ERROR = 1e-9
GATE_MAX_ABS_CROSS_ERROR = 1e-9
CONTROL_MIN_PROBABILITIES_DIFFERENCE = 1e-6
# Index of the two-gate entry; P(1) there is exactly 1 (pi flip).
TWO_GATE_INDEX = 2

RUN_SCHEMA = "textlayout.pygsti-run.v1"
SERIES_SCHEMA = "textlayout.pygsti-probabilities.v1"
INPUT_SCHEMA = "textlayout.pygsti-input.v1"
EVIDENCE_SCHEMA = "textlayout.pygsti-adapter-evidence.v1"


def _driver_source() -> str:
    """Self-contained driver script run under the isolated venv python.

    It imports no repository code: it reads the input record, builds
    the real upstream pyGSTi ``smq1Q_XY`` target model, evaluates the
    fixed six-circuit ladder with ``model.probabilities()`` (primary)
    and again by manual density-matrix propagation with the model's
    own superoperators (cross-check), and writes the probability
    series plus the run record. Modes: ``probe`` (the ladder as
    declared) and ``control-no-gates`` (every gate label removed, so
    every circuit is empty).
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


def _write_probabilities(filename, solver, circuits, probabilities):
    payload = {
        "schema": "textlayout.pygsti-probabilities.v1",
        "solver": solver,
        "circuits": [list(gates) for gates in circuits],
        "probabilities": probabilities,
    }
    with open(filename, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\\n")
    return payload


def main() -> int:
    started = time.perf_counter()
    input_path = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "probe"
    if mode not in ("probe", "control-no-gates"):
        raise ValueError(f"unknown driver mode: {mode!r}")
    with open(input_path, encoding="utf-8") as handle:
        inputs = json.load(handle)
    import numpy as np
    import pygsti
    from pygsti.baseobjs import Label
    from pygsti.modelpacks import smq1Q_XY

    t0 = time.perf_counter()
    model = smq1Q_XY.target_model()
    model_runtime = time.perf_counter() - t0
    circuits = [list(gates) for gates in inputs["circuits"]]
    if mode == "control-no-gates":
        circuits = [[] for _ in circuits]
    labels = [[(name, 0) for name in gates] for gates in circuits]
    t0 = time.perf_counter()
    probabilities = []
    for gates in labels:
        circuit = pygsti.circuits.Circuit(tuple(gates))
        probs = model.probabilities(circuit)
        probabilities.append({"0": float(probs[("0",)]), "1": float(probs[("1",)])})
    probabilities_runtime = time.perf_counter() - t0
    t0 = time.perf_counter()
    superops = {
        "Gxpi2": np.asarray(model.operations[Label(("Gxpi2", 0))].to_dense()),
        "Gypi2": np.asarray(model.operations[Label(("Gypi2", 0))].to_dense()),
    }
    rho0 = np.asarray(model.preps[Label("rho0")].to_dense())
    povm = model.povms[Label("Mdefault")]
    effect0 = np.asarray(povm["0"].to_dense())
    effect1 = np.asarray(povm["1"].to_dense())
    crosscheck = []
    for gates in circuits:
        vec = rho0.copy()
        for name in gates:
            vec = superops[name] @ vec
        crosscheck.append({"0": float(effect0 @ vec), "1": float(effect1 @ vec)})
    crosscheck_runtime = time.perf_counter() - t0
    _write_probabilities(
        inputs["probabilities_file"] if mode == "probe" else inputs["control_probabilities_file"],
        "probabilities",
        circuits,
        probabilities,
    )
    if mode == "probe":
        _write_probabilities(inputs["crosscheck_file"], "superoperator", circuits, crosscheck)
    record = {
        "schema": "textlayout.pygsti-run.v1",
        "mode": mode,
        "engine": (
            "pyGSTi smq1Q_XY target-model probabilities + superoperator cross-check"
            if mode == "probe"
            else "pyGSTi smq1Q_XY target-model probabilities of the no-gates control"
        ),
        "pygsti_version": pygsti.__version__,
        "model": {
            "modelpack": "smq1Q_XY",
            "type": type(model).__name__,
            "operations": ["Gxpi2", "Gypi2"],
            "preparation": "rho0",
            "povm": "Mdefault",
        },
        "truth": {
            "circuits": inputs["circuits"],
            "modelpack": "smq1Q_XY",
        },
        "probabilities": _sha_record(
            inputs["probabilities_file"]
            if mode == "probe"
            else inputs["control_probabilities_file"]
        ),
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": time.perf_counter() - started,
            "model_runtime_seconds": model_runtime,
            "probabilities_runtime_seconds": probabilities_runtime,
            "crosscheck_runtime_seconds": crosscheck_runtime,
        },
        "gates": {"max_abs_probability_error": float(inputs["gate_max_abs_probability_error"])},
    }
    if mode == "probe":
        record["crosscheck"] = _sha_record(inputs["crosscheck_file"])
        record["results"]["runtime_seconds"] = time.perf_counter() - started
        print(
            f"pygsti probe: smq1Q_XY ladder {len(circuits)} circuits, "
            f"probabilities {probabilities_runtime:.4f}s"
        )
    else:
        record["crosscheck"] = "not_run"
        print(
            f"pygsti control (no gates): {len(circuits)} empty circuits, "
            f"probabilities {probabilities_runtime:.4f}s"
        )
    record_name = inputs["run_record"] if mode == "probe" else inputs["control_run_record"]
    with open(record_name, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""


DRIVER_SCRIPT = "run_pygsti_probe.py"
INPUT_RECORD = "pygsti_smoke_input.json"
RUN_RECORD = "pygsti_run.json"
PROBABILITIES_FILE = "pygsti_probabilities.json"
CROSSCHECK_FILE = "pygsti_crosscheck.json"
CONTROL_RUN_RECORD = "pygsti_control_run.json"
CONTROL_PROBABILITIES_FILE = "pygsti_control_probabilities.json"


@dataclass(frozen=True, slots=True)
class PygstiProbabilities:
    """One retained probability series: the ladder + six (P(0), P(1)) pairs."""

    solver: str
    circuits: tuple[tuple[str, ...], ...]
    probabilities: tuple[tuple[float, float], ...]


# --- typed input -------------------------------------------------------------


class PygstiInput(BaseModel):
    """Fixed six-circuit ladder inputs, written by ``prepare()``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_schema: str = Field(default=INPUT_SCHEMA)
    modelpack: str = Field(default=MODELPACK)
    circuits: tuple[tuple[str, ...], ...] = Field(default=LADDER)
    gate_max_abs_probability_error: float = Field(default=GATE_MAX_ABS_PROBABILITY_ERROR, gt=0.0)
    gate_max_abs_cross_error: float = Field(default=GATE_MAX_ABS_CROSS_ERROR, gt=0.0)
    driver_script: str = Field(default=DRIVER_SCRIPT, min_length=1)
    input_record: str = Field(default=INPUT_RECORD, min_length=1)
    run_record: str = Field(default=RUN_RECORD, min_length=1)
    probabilities_file: str = Field(default=PROBABILITIES_FILE, min_length=1)
    crosscheck_file: str = Field(default=CROSSCHECK_FILE, min_length=1)
    control_run_record: str = Field(default=CONTROL_RUN_RECORD, min_length=1)
    control_probabilities_file: str = Field(default=CONTROL_PROBABILITIES_FILE, min_length=1)

    @model_validator(mode="after")
    def _model_consistent(self) -> "PygstiInput":
        if self.modelpack != MODELPACK:
            raise ValueError("modelpack must be smq1Q_XY")
        if self.circuits != LADDER:
            raise ValueError("circuits must be the predeclared six-circuit ladder")
        return self


def default_input() -> PygstiInput:
    """The predeclared six-circuit ladder smoke case."""

    return PygstiInput()


# --- analytic truth (first principles, stdlib only) -------------------------


def _rx_half_pi() -> tuple[tuple[complex, complex], tuple[complex, complex]]:
    """``Rx(pi/2) = exp(-i pi X / 4)`` as a 2x2 complex matrix."""

    c = math.cos(math.pi / 4)
    s = math.sin(math.pi / 4)
    return ((complex(c), complex(0.0, -s)), (complex(0.0, -s), complex(c)))


def _ry_half_pi() -> tuple[tuple[complex, complex], tuple[complex, complex]]:
    """``Ry(pi/2) = exp(-i pi Y / 4)`` as a 2x2 complex matrix."""

    c = math.cos(math.pi / 4)
    s = math.sin(math.pi / 4)
    return ((complex(c), complex(-s)), (complex(s), complex(c)))


_GATE_UNITARIES: dict[str, tuple[tuple[complex, complex], tuple[complex, complex]]] = {
    "Gxpi2": _rx_half_pi(),
    "Gypi2": _ry_half_pi(),
}


def analytic_probabilities(gates: tuple[str, ...]) -> tuple[float, float]:
    """Exact ``(P(0), P(1))`` for ``|0>`` under the gate sequence.

    Each gate applies its documented 2x2 unitary in circuit order
    (first gate first), then the Born rule in the Z basis. The empty
    circuit is ``(1, 0)``; ``Gxpi2, Gxpi2`` is a pi rotation about X,
    so ``|0>`` flips to ``|1>`` and the pair is ``(0, 1)``.
    """

    psi = (complex(1.0), complex(0.0))
    for name in gates:
        unitary = _GATE_UNITARIES[name]
        psi = (
            unitary[0][0] * psi[0] + unitary[0][1] * psi[1],
            unitary[1][0] * psi[0] + unitary[1][1] * psi[1],
        )
    return (abs(psi[0]) ** 2, abs(psi[1]) ** 2)


def max_probability_error(series: PygstiProbabilities) -> float:
    """Worst absolute error of one retained series vs the analytic truth."""

    worst = 0.0
    for gates, (p0, p1) in zip(series.circuits, series.probabilities):
        want0, want1 = analytic_probabilities(gates)
        worst = max(worst, abs(p0 - want0), abs(p1 - want1))
    return worst


def max_probabilities_difference(first: PygstiProbabilities, second: PygstiProbabilities) -> float:
    """Worst absolute difference between two series, position by position.

    The two series share the six ladder positions; the caller checks
    the circuit labels separately (the no-gates control is all-empty
    where the probe has gates, so the comparison is positional by
    design). Raises only when the lengths differ.
    """

    if len(first.probabilities) != len(second.probabilities):
        raise ValueError("probability series to compare have different lengths")
    worst = 0.0
    for (a0, a1), (b0, b1) in zip(first.probabilities, second.probabilities):
        worst = max(worst, abs(a0 - b0), abs(a1 - b1))
    return worst


# --- retained-series validation ----------------------------------------------


def _probabilities_from_json(data: Any, path: Path) -> PygstiProbabilities:
    """Parse and validate one retained probability-series file.

    The ladder must be exactly the predeclared six circuits (or the
    all-empty control ladder), every gate a known ``Gxpi2``/``Gypi2``
    label, and every probability a finite float within 1e-9 of [0, 1]
    (the upstream forward simulator reports unclipped doubles -- the
    empty circuit reads 1.0000000000000002) with each pair summing to
    1 within 1e-9. Raises ``ValueError`` on anything else.
    """

    if not isinstance(data, dict):
        raise ValueError(f"pyGSTi probabilities file is not a JSON object: {path}")
    if data.get("schema") != SERIES_SCHEMA:
        raise ValueError(f"pyGSTi probabilities file has the wrong schema: {path}")
    solver = data.get("solver")
    if solver not in ("probabilities", "superoperator"):
        raise ValueError(f"pyGSTi probabilities file has an unknown solver: {path}")
    raw_circuits = data.get("circuits")
    if not isinstance(raw_circuits, list) or len(raw_circuits) != len(LADDER):
        raise ValueError(f"pyGSTi probabilities file has the wrong ladder: {path}")
    circuits: list[tuple[str, ...]] = []
    for gates in raw_circuits:
        if not isinstance(gates, list) or any(
            not isinstance(name, str) or name not in GATE_NAMES for name in gates
        ):
            raise ValueError(f"pyGSTi probabilities file has an unknown gate label: {path}")
        circuits.append(tuple(gates))
    raw = data.get("probabilities")
    if not isinstance(raw, list) or len(raw) != len(LADDER):
        raise ValueError(f"pyGSTi probabilities file has the wrong probability count: {path}")
    probabilities: list[tuple[float, float]] = []
    for entry in raw:
        if not isinstance(entry, dict) or set(entry.keys()) != {"0", "1"}:
            raise ValueError(f"pyGSTi probabilities file has the wrong outcomes: {path}")
        p0 = float(entry["0"])
        p1 = float(entry["1"])
        if not (math.isfinite(p0) and math.isfinite(p1)):
            raise ValueError(f"pyGSTi probabilities file has non-finite values: {path}")
        if not (-1e-9 <= p0 <= 1.0 + 1e-9 and -1e-9 <= p1 <= 1.0 + 1e-9):
            raise ValueError(f"pyGSTi probabilities file has out-of-range values: {path}")
        if abs((p0 + p1) - 1.0) > 1e-9:
            raise ValueError(f"pyGSTi probabilities file has a pair not summing to 1: {path}")
        probabilities.append((p0, p1))
    return PygstiProbabilities(
        solver=str(solver),
        circuits=tuple(circuits),
        probabilities=tuple(probabilities),
    )


def read_pygsti_probabilities(path: str | Path) -> PygstiProbabilities:
    """Read one retained probability-series file, validating it."""

    try:
        data = json.loads(Path(path).read_bytes())
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"pyGSTi probabilities file is missing or invalid: {exc}") from exc
    return _probabilities_from_json(data, Path(path))


# --- assessment --------------------------------------------------------------


class PygstiRunAssessment(BaseModel):
    """Judgement of one probe run, recomputed from the retained series."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record_schema: str
    version_ok: bool
    model_ok: bool
    ladder_ok: bool
    primary_max_abs_error: float
    cross_max_abs_error: float
    p1_after_two_gx: float
    model_runtime_seconds: float
    probabilities_runtime_seconds: float
    crosscheck_runtime_seconds: float
    return_code: int
    solver_success: bool
    all_gates_pass: bool


class PygstiControlAssessment(BaseModel):
    """Judgement of one no-gates control run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record_schema: str
    control_matches_no_gates_truth: bool
    series_differs_from_probe: bool
    max_abs_difference_from_probe: float
    max_abs_error_vs_no_gates_truth: float
    return_code: int
    solver_success: bool
    control_detected: bool


def _record_fields(run: dict[str, Any]) -> tuple[str, int, bool, dict[str, Any]]:
    """Common required fields of a run record; raises on missing fields."""

    try:
        schema = str(run["schema"])
        results = run["results"]
        return_code = int(results["return_code"])
        solver_success = bool(results["solver_success"])
        truth = run["truth"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"pyGSTi run record is missing required fields: {exc}") from exc
    if not isinstance(truth, dict):
        raise ValueError("pyGSTi run record has non-object truth")
    return schema, return_code, solver_success, truth


def assess_pygsti_run(
    run: dict[str, Any],
    probabilities_path: str | Path,
    crosscheck_path: str | Path,
) -> PygstiRunAssessment:
    """Validate a probe run: the series are recomputed against the exact
    analytic probabilities, never trusted from the record's own flags.
    """

    schema, return_code, solver_success, truth = _record_fields(run)
    try:
        version = str(run["pygsti_version"])
        model = run["model"]
        model_runtime = float(run["results"]["model_runtime_seconds"])
        probabilities_runtime = float(run["results"]["probabilities_runtime_seconds"])
        crosscheck_runtime = float(run["results"]["crosscheck_runtime_seconds"])
        truth_circuits = tuple(tuple(str(name) for name in gates) for gates in truth["circuits"])
        truth_modelpack = str(truth["modelpack"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"pyGSTi run record is missing required fields: {exc}") from exc
    if not isinstance(model, dict):
        raise ValueError("pyGSTi run record has non-object model")
    primary = read_pygsti_probabilities(probabilities_path)
    crosscheck = read_pygsti_probabilities(crosscheck_path)
    version_ok = version == PYGSTI_VERSION
    model_ok = (
        truth_modelpack == MODELPACK
        and str(model.get("modelpack")) == MODELPACK
        and str(model.get("type")) == "ExplicitOpModel"
        and truth_circuits == LADDER
    )
    ladder_ok = (
        primary.circuits == LADDER
        and crosscheck.circuits == LADDER
        and primary.solver == "probabilities"
        and crosscheck.solver == "superoperator"
    )
    primary_error = max_probability_error(primary)
    cross_error = max_probabilities_difference(primary, crosscheck)
    p1_two_gx = primary.probabilities[TWO_GATE_INDEX][1]
    all_pass = (
        solver_success
        and return_code == 0
        and version_ok
        and model_ok
        and ladder_ok
        and primary_error <= GATE_MAX_ABS_PROBABILITY_ERROR
        and cross_error <= GATE_MAX_ABS_CROSS_ERROR
    )
    return PygstiRunAssessment(
        record_schema=schema,
        version_ok=version_ok,
        model_ok=model_ok,
        ladder_ok=ladder_ok,
        primary_max_abs_error=primary_error,
        cross_max_abs_error=cross_error,
        p1_after_two_gx=p1_two_gx,
        model_runtime_seconds=model_runtime,
        probabilities_runtime_seconds=probabilities_runtime,
        crosscheck_runtime_seconds=crosscheck_runtime,
        return_code=return_code,
        solver_success=solver_success,
        all_gates_pass=all_pass,
    )


def assess_pygsti_control_run(
    run: dict[str, Any],
    control_series_path: str | Path,
    probe_series_path: str | Path,
) -> PygstiControlAssessment:
    """Validate a no-gates control run: the fault must be detected.

    The control program removes every gate label, so its series must
    match the constant no-gates truth ``(P(0), P(1)) = (1, 0)`` on all
    six circuits and must differ from the probe ladder (``P(1)`` reaches
    1 at the two-gate entry while the control stays at 0). The control
    passes when both differences are detected.
    """

    schema, return_code, solver_success, truth = _record_fields(run)
    try:
        truth_circuits = tuple(tuple(str(name) for name in gates) for gates in truth["circuits"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"pyGSTi control run record is missing required fields: {exc}") from exc
    control = read_pygsti_probabilities(control_series_path)
    probe = read_pygsti_probabilities(probe_series_path)
    empty_ladder = tuple(() for _ in LADDER)
    # Each control circuit is empty, so its analytic truth is (1, 0)
    # everywhere; the error is computed against its own (empty) gates.
    error_vs_truth = max_probability_error(control)
    # Positional by design: the control is all-empty where the probe
    # has gates, so the series differ in circuits but share positions.
    difference = max_probabilities_difference(control, probe)
    matches_truth = (
        truth_circuits == LADDER
        and control.circuits == empty_ladder
        and error_vs_truth <= GATE_MAX_ABS_PROBABILITY_ERROR
    )
    differs = difference >= CONTROL_MIN_PROBABILITIES_DIFFERENCE
    return PygstiControlAssessment(
        record_schema=schema,
        control_matches_no_gates_truth=matches_truth,
        series_differs_from_probe=differs,
        max_abs_difference_from_probe=difference,
        max_abs_error_vs_no_gates_truth=error_vs_truth,
        return_code=return_code,
        solver_success=solver_success,
        control_detected=matches_truth and differs,
    )


# --- discovery ---------------------------------------------------------------


def _prefix_from_pygsti_smoke(launcher: Path) -> Path | None:
    """Prefix of a ``pygsti-smoke`` launcher (``<prefix>/bin/pygsti-smoke``)."""

    try:
        resolved = launcher.resolve(strict=False)
    except (OSError, RuntimeError):
        return None
    if resolved.name != PYGSTI_SMOKE_LAUNCHER or resolved.parent.name != "bin":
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
    other basename is not a pyGSTi install; it is rejected directly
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
        if resolved.name == PYGSTI_SMOKE_LAUNCHER:
            prefix = _prefix_from_pygsti_smoke(resolved)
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


def _locate_pygsti(explicit: str | None = None) -> Path | None:
    """Locate the isolated pyGSTi prefix without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_PYGSTI`` (a prefix directory, the
    ``pygsti-smoke`` launcher or the venv ``python``, or a ``PATH``
    name), ``pygsti-smoke`` on ``PATH``, then the repository ``.tools``
    tree and every ``$HOME/.cache/textlayout-*`` directory. The path is made
    absolute WITHOUT resolving symlinks.
    """

    for value in (
        explicit,
        os.environ.get(PYGSTI_ENV_VAR) if explicit is None else None,
    ):
        prefix = _locate_prefix_from_value(value)
        if prefix is not None:
            return prefix
        if value:
            return None
    resolved = shutil.which(PYGSTI_SMOKE_LAUNCHER)
    if resolved:
        prefix = _prefix_from_pygsti_smoke(Path(resolved))
        if prefix is not None:
            return prefix
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for candidate in sorted(root.glob(f"bin/{PYGSTI_SMOKE_LAUNCHER}")):
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    prefix = _prefix_from_pygsti_smoke(candidate)
                    if prefix is not None:
                        return prefix
            except OSError:
                continue
    return None


def discover_pygsti(explicit: str | None = None) -> str | None:
    """Return the discovered isolated pyGSTi install prefix, or None.

    Discovery never installs, downloads, or executes a solver workload.
    """

    try:
        prefix = _locate_pygsti(explicit)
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


def _current_interpreter_has_pygsti() -> bool:
    """True when ``pygsti`` is importable in the running interpreter.

    A module-level helper (rather than an inline ``find_spec`` call) so
    tests can neutralize the in-process fallback without patching
    ``importlib`` globally. ``find_spec`` never executes the package
    ``__init__``, so this is safe.
    """

    return importlib.util.find_spec("pygsti") is not None


def pygsti_python(explicit: str | None = None) -> str | None:
    """Path of the venv python that can run the upstream probe, or None.

    Prefers the isolated install; falls back to the current interpreter
    when ``pygsti`` is importable there (a developer install).
    """

    prefix = _locate_pygsti(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return str(python)
    if _current_interpreter_has_pygsti():
        return sys.executable
    return None


def pygsti_version(explicit: str | None = None) -> str | None:
    """Version string of the discovered pyGSTi install, or None."""

    prefix = _locate_pygsti(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return _venv_package_version(python, "pygsti")
    if _current_interpreter_has_pygsti():
        try:
            import importlib.metadata

            return importlib.metadata.version("pygsti")
        except Exception:
            return None
    return None


def pygsti_available(explicit: str | None = None) -> bool:
    """True only when the pinned pyGSTi 0.10.2 install is discoverable."""

    if pygsti_python(explicit) is None:
        return False
    return pygsti_version(explicit) == PYGSTI_VERSION


# --- adapter -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PygstiAdapter:
    """Fixed-probe pyGSTi adapter satisfying ``SolverAdapter``."""

    name: str = "pygsti"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_pygsti(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return pygsti_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed six-circuit ladder inputs; no solve is run here.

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
                solver="pygsti",
                readiness_level=0,
                reason=f"pyGSTi probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="pygsti",
                readiness_level=0,
                reason=f"pyGSTi probe preparation failed: {exc}",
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
            solver="pygsti",
            readiness_level=2,
            reason="pyGSTi ladder probe inputs prepared; no solve run.",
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
        """Run the pinned upstream pyGSTi probe and read back its probabilities."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="pygsti",
                readiness_level=prepared.readiness_level,
                reason="Prepared pyGSTi run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = PygstiInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="pygsti",
                readiness_level=prepared.readiness_level,
                reason=f"pyGSTi probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="pygsti",
                readiness_level=prepared.readiness_level,
                reason=("pyGSTi 0.10.2 is not installed; returning SKIPPED_SOLVER_ABSENT."),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            python = pygsti_python(executable)
            if python is None:
                raise ValueError("pyGSTi 0.10.2 python disappeared after availability check")
            command = [python, inputs.driver_script, inputs.input_record]
            execution = run_subprocess(
                command,
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="pygsti",
            )
            if execution.returncode != 0:
                raise ValueError(f"pyGSTi probe run failed with return code {execution.returncode}")
            run_path = out / inputs.run_record
            probabilities_path = out / inputs.probabilities_file
            crosscheck_path = out / inputs.crosscheck_file
            record = json.loads(run_path.read_bytes())
            assessment = assess_pygsti_run(record, probabilities_path, crosscheck_path)
            all_pass = assessment.all_gates_pass
            require_artifact(run_path, "pyGSTi run record")
            require_artifact(probabilities_path, "pyGSTi probability series")
            require_artifact(crosscheck_path, "pyGSTi superoperator cross-check series")
            require_artifact(execution.stdout_path, "pyGSTi stdout")
            require_artifact(execution.stderr_path, "pyGSTi stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="pygsti",
                readiness_level=prepared.readiness_level,
                reason=f"pyGSTi probe run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # The P(1) comparison is the truthful record of the read-back
        # pi flip, and it stays in extracted_quantities. The
        # result-level comparison is a different thing: the shared
        # ``SimulationResult.physics_verified`` property treats a passing
        # top-level comparison as a physics-verified claim, so a run
        # rejected by any other gate (version, model, ladder,
        # probabilities, cross-check) must not carry one -- otherwise
        # ``result.to_dict()`` would report ``physics_verified: true``
        # for a run ``verify()`` rejects.
        p1_comparison = target_comparison(
            assessment.p1_after_two_gx,
            1.0,
            GATE_MAX_ABS_PROBABILITY_ERROR * 100.0,
            "P(1) after Gxpi2 x2 vs 1",
        )
        quantities: dict[str, Any] = {
            "primary_max_abs_error": assessment.primary_max_abs_error,
            "cross_max_abs_error": assessment.cross_max_abs_error,
            "p1_after_two_gx": assessment.p1_after_two_gx,
            "ladder_ok": assessment.ladder_ok,
            "model_ok": assessment.model_ok,
            "version_ok": assessment.version_ok,
            "p1_comparison": p1_comparison,
            "all_gates_pass": all_pass,
            "pygsti_version": record["pygsti_version"],
            "pygsti_tag_commit": PYGSTI_TAG_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / inputs.run_record),
                "probabilities": str(probabilities_path),
                "crosscheck": str(crosscheck_path),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="pygsti",
            readiness_level=4 if all_pass else 3,
            reason=(
                "pyGSTi 0.10.2 smq1Q_XY ladder probabilities reproduce "
                "the exact analytic probabilities within the gate, with "
                "the superoperator cross-check agreeing."
                if all_pass
                else "pyGSTi 0.10.2 probe executed; the version/model/ladder/probability/cross-check gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            # Withheld on a rejected run: see the note above. A passing
            # P(1) comparison must not mint physics_verified when
            # another gate failed.
            target_comparison=(
                target_comparison(
                    assessment.p1_after_two_gx,
                    1.0,
                    GATE_MAX_ABS_PROBABILITY_ERROR * 100.0,
                    "P(1) after Gxpi2 x2",
                )
                if all_pass
                else None
            ),
            warnings=(
                "Fixed six-circuit smq1Q_XY ladder probe only; not a "
                "GST fit, multi-qubit, open-system, optimal-control, or "
                "full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"pyGSTi {record['pygsti_version']}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> PygstiRunAssessment:
        """Read a ``pygsti_run.json`` and its probability series, judging the gates."""

        path = Path(output)
        directory = path if path.is_dir() else path.parent
        run_path = directory / RUN_RECORD
        try:
            record = json.loads(run_path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"pyGSTi run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("pyGSTi run record is not a JSON object")
        return assess_pygsti_run(
            record, directory / PROBABILITIES_FILE, directory / CROSSCHECK_FILE
        )

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        """Build the shared-contract record for P(1) after Gxpi2 x2.

        The error is recomputed from the extracted and model values,
        never copied from a caller-supplied pass flag, and the contract
        itself rejects a PHYSICS_VERIFIED claim that lacks a solver, a
        parser, an extracted value, or existing non-empty solver outputs.
        """

        quantities = result.extracted_quantities
        extracted = quantities.get("p1_after_two_gx")
        target = 1.0
        if isinstance(extracted, (int, float)) and math.isfinite(extracted) and target != 0:
            error_pct: float | None = (
                abs(float(extracted) - float(target)) / abs(float(target)) * 100.0
            )
        else:
            error_pct = None
        return QuantityEvidence(
            quantity="P(1) after Gxpi2 x2 vs 1 (pi flip)",
            target_value=float(target),
            target_unit="dimensionless",
            extracted_value=(float(extracted) if isinstance(extracted, (int, float)) else None),
            extracted_unit="dimensionless",
            analytical_value=float(target),
            analytical_model=(
                "Gxpi2 is a pi/2 rotation about X; two of them are a pi "
                "rotation, Rx(pi) = -i X, so |0> flips to -i|1> and "
                "P(1) = 1 in the Z basis"
            ),
            error_percent=error_pct,
            tolerance_percent=GATE_MAX_ABS_PROBABILITY_ERROR * 100.0,
            status=status,
            solver=result.solver_version or "pyGSTi 0.10.2",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [result.artifacts[key] for key in ("input", "driver") if key in result.artifacts]
            ),
            output_files=(
                [
                    result.artifacts[key]
                    for key in ("run", "probabilities", "crosscheck", "stdout", "stderr")
                    if key in result.artifacts
                ]
            ),
            parser="textlayout.solvers.pygsti_adapter.PygstiAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        A hand-built ``SimulationResult`` with ``all_gates_pass=True``
        but no extracted P(1), no in-tolerance target comparisons, or
        no retained solver outputs must not verify: the shared
        evidence contract is the only place the PHYSICS_VERIFIED claim
        can be minted. The P(1) gate is recomputed here from the
        extracted ``p1_after_two_gx`` against ``1`` -- a supplied
        ``p1_comparison`` flag saying ``within_tolerance`` is never
        trusted on its own.
        """

        if result.solver != "pygsti" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        p1_value = result.extracted_quantities.get("p1_after_two_gx")
        if (
            not isinstance(p1_value, (int, float))
            or not math.isfinite(p1_value)
            or abs(float(p1_value) - 1.0) > GATE_MAX_ABS_PROBABILITY_ERROR
        ):
            return False
        p1_comparison = result.extracted_quantities.get("p1_comparison")
        if not isinstance(p1_comparison, dict) or p1_comparison.get("within_tolerance") is not True:
            return False
        try:
            self._quantity_evidence(result, EvidenceStatus.PHYSICS_VERIFIED)
        except (EvidenceError, ValidationError):
            return False
        return True

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the P(1) of the two-gate Gxpi2 circuit
        evaluated by the upstream pyGSTi 0.10.2 smq1Q_XY target model
        (cross-checked by manual superoperator propagation on the
        identical setup) agrees with the exact ``1`` (pi flip) within
        the stated gate, and all 12 probabilities agree with the
        analytic truth within the gate. No GST fit, multi-qubit,
        open-system, optimal-control, or full-toolkit claim is implied.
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
            "solver": "pygsti",
            "required_pygsti_version": PYGSTI_VERSION,
            "source_pin": PYGSTI_TAG_COMMIT,
            "source_main_commit": PYGSTI_MAIN_COMMIT,
            "wheel_sha256": PYGSTI_WHEEL_SHA256,
            "quantity": "P(1) after Gxpi2 x2 vs 1 (pi flip)",
            "gates": {
                "max_abs_probability_error": GATE_MAX_ABS_PROBABILITY_ERROR,
                "max_abs_cross_error": GATE_MAX_ABS_CROSS_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.pygsti_adapter.PygstiAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "CONTROL_PROBABILITIES_FILE",
    "CONTROL_RUN_RECORD",
    "CROSSCHECK_FILE",
    "DRIVER_SCRIPT",
    "EVIDENCE_SCHEMA",
    "GATE_MAX_ABS_CROSS_ERROR",
    "GATE_MAX_ABS_PROBABILITY_ERROR",
    "GATE_NAMES",
    "INPUT_RECORD",
    "INPUT_SCHEMA",
    "LADDER",
    "MODELPACK",
    "PROBABILITIES_FILE",
    "PYGSTI_ENV_VAR",
    "PYGSTI_LICENSE",
    "PYGSTI_MAIN_COMMIT",
    "PYGSTI_SMOKE_LAUNCHER",
    "PYGSTI_TAG",
    "PYGSTI_TAG_COMMIT",
    "PYGSTI_VERSION",
    "PYGSTI_WHEEL",
    "PYGSTI_WHEEL_SHA256",
    "PYGSTI_WHEEL_SIZE_BYTES",
    "PYGSTI_WHEEL_URL",
    "RUN_RECORD",
    "RUN_SCHEMA",
    "SERIES_SCHEMA",
    "TWO_GATE_INDEX",
    "PygstiAdapter",
    "PygstiControlAssessment",
    "PygstiInput",
    "PygstiProbabilities",
    "PygstiRunAssessment",
    "analytic_probabilities",
    "assess_pygsti_control_run",
    "assess_pygsti_run",
    "default_input",
    "discover_pygsti",
    "max_probabilities_difference",
    "max_probability_error",
    "pygsti_available",
    "pygsti_python",
    "pygsti_version",
    "read_pygsti_probabilities",
]
