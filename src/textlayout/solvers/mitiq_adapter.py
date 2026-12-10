"""Mitiq typed adapter: zero-noise extrapolation of a one-qubit <Z>.

The upstream package is Mitiq, a toolkit for quantum error
mitigation (``unitaryfoundation/mitiq``), pinned at release 1.1.0
(tag ``v1.1.0``, tag commit
``66d9a6bbd4d727296eafce5aa1bbaacc7ebb132b``, published 2026-09-04;
``main`` HEAD at review time
``7165eb332a1d4fa36f1acd5c98bed2240ccbb7f2``). The install pins the
PyPI wheel ``mitiq-1.1.0-py3-none-any.whl`` (395,648 bytes, sha256
``353807dfec1ba96c2814d2e6e3b4d2456eb9b37e07facb856f7b5a8bc0d10305``);
core dependencies resolved by pip at install time are cirq-core
1.6.1, numpy 2.2.6, scipy 1.17.1, tabulate 0.10.0, matplotlib 3.11.2,
networkx 3.7, pandas 2.3.3, sympy 1.14.0, tqdm 4.70.1 and
typing_extensions 4.16.0. The wheel is pure Python (``py3-none-any``),
so unlike the QuTiP/pyGSTi wheels it is not cp312-only; the install
recipe still records the resolved Python 3.12.3.

LICENSE NOTE -- Mitiq is GPL-3.0 (GitHub license field ``GPL-3.0``,
the PyPI ``license`` field ``GPL v3.0``, and the ``LICENSE`` file at
the repo root), the first fully-GPL tool in this pipeline. The
standing rules are: no GPL code is vendored, and every tool used is
attributed. Mitiq is therefore used exactly like every other tool in
this pipeline -- installed in an isolated venv, invoked only as an
external process via subprocess and file exchange, never imported by
repository code, never redistributed -- which is also the boundary
the repository's own registry gate enforces for GPL tools
(``integration_mode`` must name an external process with file
exchange). It is attributed here, in ``external_tools/registry.toml``
(and the generated ``THIRD_PARTY_NOTICES.md``), and in
``docs/integrations/plugins/050-mitiq.json``. The GPL-3.0 license is
called out in the pull-request description for the merge decision.

The probe is zero-noise extrapolation (ZNE) of ``<Z>`` for a single
``X`` gate on one qubit (``|0>`` -> ``|1>``, so the exact ideal value
is ``<Z> = -1``). The executor is a deterministic Cirq density-matrix
simulation (no sampling): the expectation is ``Tr(rho Z)`` of the
final density matrix. The primary path is the real upstream
``zne.execute_with_zne`` with ``RichardsonFactory([1.0, 2.0, 3.0])``
and ``scale_noise=fold_all``; the cross-check is the identical setup
with ``LinearFactory``. On the noiseless executor both return ``-1``
(the primary with max absolute error 2.3e-16, the cross-check
agreeing to 2.0e-15; the gate is 1e-9). The mitigation check uses a
depolarizing-noise executor (``cirq.depolarize(p=0.05)`` applied by the
density-matrix simulator, still deterministic): the unmitigated value
is -0.9333333075046539 (error 6.667e-02) and the Linear-mitigated value
is -1.013530785838763 (error 1.353e-02, a 4.9x improvement; the gate
requires improvement plus a mitigated error of at most 0.02). The
identity-gate control (a single ``I`` gate, so the qubit stays in
``|0>`` and the exact value is ``<Z> = +1``) is detected because it
differs from the probe (max difference 2.0). Two identical probe runs
produce bit-identical values.

Three Mitiq facts found while building the case, documented here so
the next reader does not re-discover them:

1. In Mitiq 1.1.0 ``zne.scaling.fold_gates`` no longer exists; the
   deterministic folding is ``fold_all`` (and ``fold_global``). The
   default ``scale_noise`` is ``fold_gates_at_random``, which is
   non-deterministic unless seeded, so the probe passes ``fold_all``
   explicitly.
2. ``fold_all`` only realizes odd scale factors on these small
   circuits: it folds a gate ``G`` into ``G G^dagger G``, so scale
   factor 2 on a one-gate circuit returns the unfolded circuit (the
   achieved factors are 1 and 3, not 1 and 2). Richardson
   extrapolation therefore extrapolates from wrong abscissae and
   WORSENS the noisy value (error 1.87e-01 vs 6.67e-02 unmitigated at
   p=0.05); the Linear factory is robust to it and is the mitigation
   factory. The Richardson value is still the primary exact gate on
   the noiseless executor, where every scale factor returns -1.
3. A ``cirq.Circuit()`` with no gates has no qubits, so the
   density-matrix simulator returns a 1x1 density matrix and ``Tr(rho
   Z)`` fails; the control therefore uses a single identity gate
   (``cirq.I``), which keeps the qubit and leaves the state at ``|0>``.
   A single-point factory (``RichardsonFactory([1.0])``) is rejected
   by Mitiq (``ValueError: At least 2 scale factors are necessary``),
   so there is no no-extrapolation control through the factory.
4. Every ``execute_with_zne`` call on this one-gate circuit prints
   one ``UserWarning: The input circuit is very short. This may reduce
   the accuracy of noise scaling.`` (``mitiq/zne/inference.py:88``) to
   stderr -- four in the probe run, two in the control run. It is a
   warning, not an error; the values are still exact to 2.3e-15, and
   the warning is the expected signature on stderr.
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

MITIQ_VERSION = "1.1.0"
MITIQ_TAG = "v1.1.0"
MITIQ_TAG_COMMIT = "66d9a6bbd4d727296eafce5aa1bbaacc7ebb132b"
MITIQ_MAIN_COMMIT = "7165eb332a1d4fa36f1acd5c98bed2240ccbb7f2"
MITIQ_LICENSE = "GPL-3.0"
MITIQ_WHEEL = "mitiq-1.1.0-py3-none-any.whl"
MITIQ_WHEEL_SHA256 = "353807dfec1ba96c2814d2e6e3b4d2456eb9b37e07facb856f7b5a8bc0d10305"
MITIQ_WHEEL_URL = (
    "https://files.pythonhosted.org/packages/81/34/6a6d9255f55a5b56a649f06dccb3cd2f705af7cde1a1da78890e845751d9/"
    "mitiq-1.1.0-py3-none-any.whl"
)
MITIQ_WHEEL_SIZE_BYTES = 395648
MITIQ_ENV_VAR = "TEXTLAYOUT_MITIQ"
MITIQ_SMOKE_LAUNCHER = "mitiq-smoke"

# --- fixed smoke case: ZNE of <Z> for one X gate -----------------------------
CIRCUIT_GATES: tuple[str, ...] = ("X",)
CONTROL_GATES: tuple[str, ...] = ("I",)
IDEAL_Z = -1.0
CONTROL_Z = 1.0
NOISE_P = 0.05
SCALE_FACTORS: tuple[float, float, float] = (1.0, 2.0, 3.0)
GATE_MAX_ABS_Z_ERROR = 1e-9
GATE_MAX_ABS_CROSS_ERROR = 1e-9
GATE_MAX_MITIGATED_ERROR = 0.02
CONTROL_MIN_VALUES_DIFFERENCE = 1e-6

RUN_SCHEMA = "textlayout.mitiq-run.v1"
SERIES_SCHEMA = "textlayout.mitiq-zne.v1"
INPUT_SCHEMA = "textlayout.mitiq-input.v1"
EVIDENCE_SCHEMA = "textlayout.mitiq-adapter-evidence.v1"


def _driver_source() -> str:
    """Self-contained driver script run under the isolated venv python.

    It imports no repository code: it reads the input record, builds
    the one-qubit circuit (``X`` in probe mode, ``I`` in control
    mode), defines deterministic Cirq density-matrix executors
    (noiseless, and depolarizing noise at the declared ``noise_p``),
    runs the real upstream ``zne.execute_with_zne`` (Richardson
    primary, Linear cross-check, both with ``fold_all``), and writes
    the ZNE values plus the run record. Modes: ``probe`` (the ``X``
    circuit) and ``control-identity`` (the ``I`` circuit).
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


def _write_values(filename, mode, circuit, values, noise_p, scale_factors):
    payload = {
        "schema": "textlayout.mitiq-zne.v1",
        "mode": mode,
        "circuit": list(circuit),
        "values": values,
        "noise_p": noise_p,
        "scale_factors": list(scale_factors),
    }
    with open(filename, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\\n")
    return payload


def main() -> int:
    started = time.perf_counter()
    input_path = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "probe"
    if mode not in ("probe", "control-identity"):
        raise ValueError(f"unknown driver mode: {mode!r}")
    with open(input_path, encoding="utf-8") as handle:
        inputs = json.load(handle)
    import numpy as np
    import cirq
    import mitiq
    from mitiq import zne

    z_matrix = np.array([[1.0, 0.0], [0.0, -1.0]])
    qubit = cirq.LineQubit.range(1)[0]
    gate = cirq.X(qubit) if mode == "probe" else cirq.I(qubit)
    circuit = cirq.Circuit(gate)
    circuit_gates = inputs["circuit_gates"] if mode == "probe" else inputs["control_gates"]

    def make_executor(noise_p):
        def executor(circ):
            if noise_p is None:
                sim = cirq.DensityMatrixSimulator()
            else:
                sim = cirq.DensityMatrixSimulator(
                    noise=cirq.ConstantQubitNoiseModel(cirq.depolarize(noise_p))
                )
            rho = sim.simulate(circ).final_density_matrix
            return float(np.real(np.trace(rho @ z_matrix)))

        return executor

    noise_p = inputs["noise_p"]
    scale_factors = inputs["scale_factors"]
    noiseless = make_executor(None)
    noisy = make_executor(noise_p)
    t0 = time.perf_counter()
    unmitigated_noiseless = noiseless(circuit)
    richardson_noiseless = float(
        zne.execute_with_zne(
            circuit,
            noiseless,
            factory=zne.RichardsonFactory(list(scale_factors)),
            scale_noise=zne.scaling.fold_all,
        )
    )
    linear_noiseless = float(
        zne.execute_with_zne(
            circuit,
            noiseless,
            factory=zne.LinearFactory(list(scale_factors)),
            scale_noise=zne.scaling.fold_all,
        )
    )
    zne_runtime = time.perf_counter() - t0
    values = {
        "unmitigated_noiseless": unmitigated_noiseless,
        "richardson_noiseless": richardson_noiseless,
        "linear_noiseless": linear_noiseless,
    }
    if mode == "probe":
        t0 = time.perf_counter()
        unmitigated_noisy = noisy(circuit)
        linear_noisy = float(
            zne.execute_with_zne(
                circuit,
                noisy,
                factory=zne.LinearFactory(list(scale_factors)),
                scale_noise=zne.scaling.fold_all,
            )
        )
        richardson_noisy = float(
            zne.execute_with_zne(
                circuit,
                noisy,
                factory=zne.RichardsonFactory(list(scale_factors)),
                scale_noise=zne.scaling.fold_all,
            )
        )
        noisy_runtime = time.perf_counter() - t0
        values.update(
            {
                "unmitigated_noisy": unmitigated_noisy,
                "linear_noisy": linear_noisy,
                "richardson_noisy": richardson_noisy,
            }
        )
    else:
        noisy_runtime = 0.0
    _write_values(
        inputs["values_file"] if mode == "probe" else inputs["control_values_file"],
        mode,
        circuit_gates,
        values,
        noise_p,
        scale_factors,
    )
    record = {
        "schema": "textlayout.mitiq-run.v1",
        "mode": mode,
        "engine": (
            "Mitiq ZNE (Richardson primary, Linear cross-check, fold_all) of <Z> for one X gate"
            if mode == "probe"
            else "Mitiq ZNE of <Z> for the identity-gate control"
        ),
        "mitiq_version": mitiq.__version__,
        "circuit": {
            "gates": circuit_gates,
            "ideal_z": inputs["ideal_z"] if mode == "probe" else inputs["control_z"],
        },
        "truth": {
            "circuit_gates": inputs["circuit_gates"],
            "control_gates": inputs["control_gates"],
            "ideal_z": inputs["ideal_z"],
            "control_z": inputs["control_z"],
            "noise_p": noise_p,
            "scale_factors": list(scale_factors),
        },
        "values": _sha_record(
            inputs["values_file"] if mode == "probe" else inputs["control_values_file"]
        ),
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": time.perf_counter() - started,
            "zne_runtime_seconds": zne_runtime,
            "noisy_runtime_seconds": noisy_runtime,
        },
        "gates": {"max_abs_z_error": float(inputs["gate_max_abs_z_error"])},
    }
    if mode == "probe":
        record["results"]["runtime_seconds"] = time.perf_counter() - started
        print(
            f"mitiq probe: ZNE <Z> X gate, Richardson {richardson_noiseless:.15f}, "
            f"Linear {linear_noiseless:.15f}, noisy Linear {linear_noisy:.15f}"
        )
    else:
        print(
            f"mitiq control (identity): <Z> Richardson {richardson_noiseless:.15f}, "
            f"Linear {linear_noiseless:.15f}"
        )
    record_name = inputs["run_record"] if mode == "probe" else inputs["control_run_record"]
    with open(record_name, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""


DRIVER_SCRIPT = "run_mitiq_probe.py"
INPUT_RECORD = "mitiq_smoke_input.json"
RUN_RECORD = "mitiq_run.json"
VALUES_FILE = "mitiq_zne.json"
CONTROL_RUN_RECORD = "mitiq_control_run.json"
CONTROL_VALUES_FILE = "mitiq_control_zne.json"


@dataclass(frozen=True, slots=True)
class MitiqZneValues:
    """One retained ZNE values record: the circuit + its expectation values."""

    mode: str
    circuit: tuple[str, ...]
    values: dict[str, float]
    noise_p: float
    scale_factors: tuple[float, ...]


# --- typed input -------------------------------------------------------------


class MitiqInput(BaseModel):
    """Fixed one-X-gate ZNE inputs, written by ``prepare()``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_schema: str = Field(default=INPUT_SCHEMA)
    circuit_gates: tuple[str, ...] = Field(default=CIRCUIT_GATES)
    control_gates: tuple[str, ...] = Field(default=CONTROL_GATES)
    ideal_z: float = Field(default=IDEAL_Z)
    control_z: float = Field(default=CONTROL_Z)
    noise_p: float = Field(default=NOISE_P, gt=0.0, lt=1.0)
    scale_factors: tuple[float, float, float] = Field(default=SCALE_FACTORS)
    gate_max_abs_z_error: float = Field(default=GATE_MAX_ABS_Z_ERROR, gt=0.0)
    gate_max_abs_cross_error: float = Field(default=GATE_MAX_ABS_CROSS_ERROR, gt=0.0)
    gate_max_mitigated_error: float = Field(default=GATE_MAX_MITIGATED_ERROR, gt=0.0)
    driver_script: str = Field(default=DRIVER_SCRIPT, min_length=1)
    input_record: str = Field(default=INPUT_RECORD, min_length=1)
    run_record: str = Field(default=RUN_RECORD, min_length=1)
    values_file: str = Field(default=VALUES_FILE, min_length=1)
    control_run_record: str = Field(default=CONTROL_RUN_RECORD, min_length=1)
    control_values_file: str = Field(default=CONTROL_VALUES_FILE, min_length=1)

    @model_validator(mode="after")
    def _model_consistent(self) -> "MitiqInput":
        if self.circuit_gates != CIRCUIT_GATES:
            raise ValueError("circuit_gates must be the predeclared ('X',) circuit")
        if self.control_gates != CONTROL_GATES:
            raise ValueError("control_gates must be the predeclared ('I',) circuit")
        if self.ideal_z != IDEAL_Z or self.control_z != CONTROL_Z:
            raise ValueError("ideal_z must be -1 and control_z must be +1")
        if self.scale_factors != SCALE_FACTORS:
            raise ValueError("scale_factors must be (1.0, 2.0, 3.0)")
        return self


def default_input() -> MitiqInput:
    """The predeclared one-X-gate ZNE smoke case."""

    return MitiqInput()


# --- retained-values validation ----------------------------------------------


def _values_from_json(data: Any, path: Path) -> MitiqZneValues:
    """Parse and validate one retained ZNE values file.

    The mode must be ``probe`` or ``control-identity``, the circuit
    the predeclared ``X`` (probe) or ``I`` (control) gate, and every
    value a finite float. The probe record must carry all six values
    (three noiseless, three noisy); the control record the three
    noiseless values. Raises ``ValueError`` on anything else.
    """

    if not isinstance(data, dict):
        raise ValueError(f"Mitiq ZNE file is not a JSON object: {path}")
    if data.get("schema") != SERIES_SCHEMA:
        raise ValueError(f"Mitiq ZNE file has the wrong schema: {path}")
    mode = data.get("mode")
    if mode not in ("probe", "control-identity"):
        raise ValueError(f"Mitiq ZNE file has an unknown mode: {path}")
    raw_circuit = data.get("circuit")
    if not isinstance(raw_circuit, list) or any(not isinstance(name, str) for name in raw_circuit):
        raise ValueError(f"Mitiq ZNE file has a bad circuit: {path}")
    circuit = tuple(raw_circuit)
    expected_circuit = CIRCUIT_GATES if mode == "probe" else CONTROL_GATES
    if circuit != expected_circuit:
        raise ValueError(f"Mitiq ZNE file has the wrong circuit for mode {mode}: {path}")
    noise_p = data.get("noise_p")
    if not isinstance(noise_p, (int, float)) or not math.isfinite(float(noise_p)):
        raise ValueError(f"Mitiq ZNE file has a non-finite noise_p: {path}")
    if float(noise_p) != NOISE_P:
        raise ValueError(f"Mitiq ZNE file has the wrong noise_p: {path}")
    raw_factors = data.get("scale_factors")
    if not isinstance(raw_factors, list) or tuple(float(f) for f in raw_factors) != SCALE_FACTORS:
        raise ValueError(f"Mitiq ZNE file has the wrong scale factors: {path}")
    raw_values = data.get("values")
    if not isinstance(raw_values, dict):
        raise ValueError(f"Mitiq ZNE file has non-object values: {path}")
    required = (
        {
            "unmitigated_noiseless",
            "richardson_noiseless",
            "linear_noiseless",
            "unmitigated_noisy",
            "linear_noisy",
            "richardson_noisy",
        }
        if mode == "probe"
        else {"unmitigated_noiseless", "richardson_noiseless", "linear_noiseless"}
    )
    if set(raw_values.keys()) != required:
        raise ValueError(f"Mitiq ZNE file has the wrong values for mode {mode}: {path}")
    values: dict[str, float] = {}
    for name, value in raw_values.items():
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"Mitiq ZNE file has a non-finite value {name}: {path}")
        values[str(name)] = number
    return MitiqZneValues(
        mode=str(mode),
        circuit=circuit,
        values=values,
        noise_p=float(noise_p),
        scale_factors=tuple(float(f) for f in raw_factors),
    )


def read_mitiq_zne(path: str | Path) -> MitiqZneValues:
    """Read one retained ZNE values file, validating it."""

    try:
        data = json.loads(Path(path).read_bytes())
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"Mitiq ZNE file is missing or invalid: {exc}") from exc
    return _values_from_json(data, Path(path))


# --- assessment --------------------------------------------------------------


class MitiqRunAssessment(BaseModel):
    """Judgement of one probe run, recomputed from the retained values."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record_schema: str
    version_ok: bool
    model_ok: bool
    richardson_max_abs_error: float
    linear_max_abs_error: float
    cross_max_abs_error: float
    unmitigated_noisy_error: float
    mitigated_noisy_error: float
    mitigation_improves: bool
    richardson_noiseless: float
    zne_runtime_seconds: float
    noisy_runtime_seconds: float
    return_code: int
    solver_success: bool
    all_gates_pass: bool


class MitiqControlAssessment(BaseModel):
    """Judgement of one identity-gate control run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record_schema: str
    control_matches_identity_truth: bool
    values_differ_from_probe: bool
    max_abs_difference_from_probe: float
    max_abs_error_vs_identity_truth: float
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
        raise ValueError(f"Mitiq run record is missing required fields: {exc}") from exc
    if not isinstance(truth, dict):
        raise ValueError("Mitiq run record has non-object truth")
    return schema, return_code, solver_success, truth


def assess_mitiq_run(
    run: dict[str, Any],
    values_path: str | Path,
) -> MitiqRunAssessment:
    """Validate a probe run: the values are recomputed against the exact
    ``<Z> = -1`` truth, never trusted from the record's own flags.
    """

    schema, return_code, solver_success, truth = _record_fields(run)
    try:
        version = str(run["mitiq_version"])
        circuit = run["circuit"]
        zne_runtime = float(run["results"]["zne_runtime_seconds"])
        noisy_runtime = float(run["results"]["noisy_runtime_seconds"])
        truth_gates = tuple(str(name) for name in truth["circuit_gates"])
        truth_control_gates = tuple(str(name) for name in truth["control_gates"])
        truth_ideal_z = float(truth["ideal_z"])
        truth_control_z = float(truth["control_z"])
        truth_noise_p = float(truth["noise_p"])
        truth_factors = tuple(float(f) for f in truth["scale_factors"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Mitiq run record is missing required fields: {exc}") from exc
    if not isinstance(circuit, dict):
        raise ValueError("Mitiq run record has non-object circuit")
    record = read_mitiq_zne(values_path)
    version_ok = version == MITIQ_VERSION
    model_ok = (
        truth_gates == CIRCUIT_GATES
        and truth_control_gates == CONTROL_GATES
        and truth_ideal_z == IDEAL_Z
        and truth_control_z == CONTROL_Z
        and truth_noise_p == NOISE_P
        and truth_factors == SCALE_FACTORS
        and str(circuit.get("gates")) == str(list(CIRCUIT_GATES))
        and record.mode == "probe"
        and record.circuit == CIRCUIT_GATES
    )
    values = record.values
    richardson_error = abs(values["richardson_noiseless"] - IDEAL_Z)
    linear_error = abs(values["linear_noiseless"] - IDEAL_Z)
    cross_error = abs(values["richardson_noiseless"] - values["linear_noiseless"])
    unmitigated_error = abs(values["unmitigated_noisy"] - IDEAL_Z)
    mitigated_error = abs(values["linear_noisy"] - IDEAL_Z)
    improves = mitigated_error < unmitigated_error
    all_pass = (
        solver_success
        and return_code == 0
        and version_ok
        and model_ok
        and richardson_error <= GATE_MAX_ABS_Z_ERROR
        and linear_error <= GATE_MAX_ABS_Z_ERROR
        and cross_error <= GATE_MAX_ABS_CROSS_ERROR
        and improves
        and mitigated_error <= GATE_MAX_MITIGATED_ERROR
    )
    return MitiqRunAssessment(
        record_schema=schema,
        version_ok=version_ok,
        model_ok=model_ok,
        richardson_max_abs_error=richardson_error,
        linear_max_abs_error=linear_error,
        cross_max_abs_error=cross_error,
        unmitigated_noisy_error=unmitigated_error,
        mitigated_noisy_error=mitigated_error,
        mitigation_improves=improves,
        richardson_noiseless=values["richardson_noiseless"],
        zne_runtime_seconds=zne_runtime,
        noisy_runtime_seconds=noisy_runtime,
        return_code=return_code,
        solver_success=solver_success,
        all_gates_pass=all_pass,
    )


def assess_mitiq_control_run(
    run: dict[str, Any],
    control_values_path: str | Path,
    probe_values_path: str | Path,
) -> MitiqControlAssessment:
    """Validate an identity-gate control run: the fault must be detected.

    The control program replaces the ``X`` gate with ``I``, so its
    values must match the constant identity truth ``<Z> = +1`` and
    must differ from the probe values (``<Z>`` is -1 at the probe's
    noiseless entries while the control stays at +1). The control
    passes when both differences are detected -- and only when the run
    itself succeeded (``return_code == 0`` and ``solver_success``):
    a failed run with identity-valued retained outputs must not
    satisfy the negative-control gate.
    """

    schema, return_code, solver_success, truth = _record_fields(run)
    try:
        truth_gates = tuple(str(name) for name in truth["circuit_gates"])
        truth_control_gates = tuple(str(name) for name in truth["control_gates"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Mitiq control run record is missing required fields: {exc}") from exc
    control = read_mitiq_zne(control_values_path)
    probe = read_mitiq_zne(probe_values_path)
    error_vs_truth = max(abs(value - CONTROL_Z) for value in control.values.values())
    difference = max(
        abs(control.values[name] - probe.values[name])
        for name in (
            "unmitigated_noiseless",
            "richardson_noiseless",
            "linear_noiseless",
        )
    )
    matches_truth = (
        truth_gates == CIRCUIT_GATES
        and truth_control_gates == CONTROL_GATES
        and control.mode == "control-identity"
        and control.circuit == CONTROL_GATES
        and error_vs_truth <= GATE_MAX_ABS_Z_ERROR
    )
    differs = difference >= CONTROL_MIN_VALUES_DIFFERENCE
    return MitiqControlAssessment(
        record_schema=schema,
        control_matches_identity_truth=matches_truth,
        values_differ_from_probe=differs,
        max_abs_difference_from_probe=difference,
        max_abs_error_vs_identity_truth=error_vs_truth,
        return_code=return_code,
        solver_success=solver_success,
        control_detected=matches_truth and differs and solver_success and return_code == 0,
    )


# --- discovery ---------------------------------------------------------------


def _prefix_from_mitiq_smoke(launcher: Path) -> Path | None:
    """Prefix of a ``mitiq-smoke`` launcher (``<prefix>/bin/mitiq-smoke``)."""

    try:
        resolved = launcher.resolve(strict=False)
    except (OSError, RuntimeError):
        return None
    if resolved.name != MITIQ_SMOKE_LAUNCHER or resolved.parent.name != "bin":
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
    other basename is not a Mitiq install; it is rejected directly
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
        if resolved.name == MITIQ_SMOKE_LAUNCHER:
            prefix = _prefix_from_mitiq_smoke(resolved)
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


def _locate_mitiq(explicit: str | None = None) -> Path | None:
    """Locate the isolated Mitiq prefix without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_MITIQ`` (a prefix directory, the
    ``mitiq-smoke`` launcher or the venv ``python``, or a ``PATH``
    name), ``mitiq-smoke`` on ``PATH``, then the repository ``.tools``
    tree and every ``$HOME/.cache/textlayout-*`` directory. The path is made
    absolute WITHOUT resolving symlinks.
    """

    for value in (
        explicit,
        os.environ.get(MITIQ_ENV_VAR) if explicit is None else None,
    ):
        prefix = _locate_prefix_from_value(value)
        if prefix is not None:
            return prefix
        if value:
            return None
    resolved = shutil.which(MITIQ_SMOKE_LAUNCHER)
    if resolved:
        prefix = _prefix_from_mitiq_smoke(Path(resolved))
        if prefix is not None:
            return prefix
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for candidate in sorted(root.glob(f"bin/{MITIQ_SMOKE_LAUNCHER}")):
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    prefix = _prefix_from_mitiq_smoke(candidate)
                    if prefix is not None:
                        return prefix
            except OSError:
                continue
    return None


def discover_mitiq(explicit: str | None = None) -> str | None:
    """Return the discovered isolated Mitiq install prefix, or None.

    Discovery never installs, downloads, or executes a solver workload.
    """

    try:
        prefix = _locate_mitiq(explicit)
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


def _current_interpreter_has_mitiq() -> bool:
    """True when ``mitiq`` is importable in the running interpreter.

    A module-level helper (rather than an inline ``find_spec`` call) so
    tests can neutralize the in-process fallback without patching
    ``importlib`` globally. ``find_spec`` never executes the package
    ``__init__``, so this is safe.
    """

    return importlib.util.find_spec("mitiq") is not None


def mitiq_python(explicit: str | None = None) -> str | None:
    """Path of the venv python that can run the upstream probe, or None.

    Prefers the isolated install; falls back to the current interpreter
    when ``mitiq`` is importable there (a developer install).
    """

    prefix = _locate_mitiq(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return str(python)
    if _current_interpreter_has_mitiq():
        return sys.executable
    return None


def mitiq_version(explicit: str | None = None) -> str | None:
    """Version string of the discovered Mitiq install, or None."""

    prefix = _locate_mitiq(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return _venv_package_version(python, "mitiq")
    if _current_interpreter_has_mitiq():
        try:
            import importlib.metadata

            return importlib.metadata.version("mitiq")
        except Exception:
            return None
    return None


def mitiq_available(explicit: str | None = None) -> bool:
    """True only when the pinned Mitiq 1.1.0 install is discoverable."""

    if mitiq_python(explicit) is None:
        return False
    return mitiq_version(explicit) == MITIQ_VERSION


# --- adapter -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MitiqAdapter:
    """Fixed-probe Mitiq adapter satisfying ``SolverAdapter``."""

    name: str = "mitiq"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_mitiq(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return mitiq_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed one-X-gate ZNE inputs; no solve is run here.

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
                solver="mitiq",
                readiness_level=0,
                reason=f"Mitiq probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="mitiq",
                readiness_level=0,
                reason=f"Mitiq probe preparation failed: {exc}",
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
            solver="mitiq",
            readiness_level=2,
            reason="Mitiq ZNE probe inputs prepared; no solve run.",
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
        """Run the pinned upstream Mitiq probe and read back its ZNE values."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="mitiq",
                readiness_level=prepared.readiness_level,
                reason="Prepared Mitiq run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = MitiqInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="mitiq",
                readiness_level=prepared.readiness_level,
                reason=f"Mitiq probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="mitiq",
                readiness_level=prepared.readiness_level,
                reason=("Mitiq 1.1.0 is not installed; returning SKIPPED_SOLVER_ABSENT."),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            python = mitiq_python(executable)
            if python is None:
                raise ValueError("Mitiq 1.1.0 python disappeared after availability check")
            command = [python, inputs.driver_script, inputs.input_record]
            execution = run_subprocess(
                command,
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="mitiq",
            )
            if execution.returncode != 0:
                raise ValueError(f"Mitiq probe run failed with return code {execution.returncode}")
            run_path = out / inputs.run_record
            values_path = out / inputs.values_file
            record = json.loads(run_path.read_bytes())
            assessment = assess_mitiq_run(record, values_path)
            all_pass = assessment.all_gates_pass
            require_artifact(run_path, "Mitiq run record")
            require_artifact(values_path, "Mitiq ZNE values")
            require_artifact(execution.stdout_path, "Mitiq stdout")
            require_artifact(execution.stderr_path, "Mitiq stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="mitiq",
                readiness_level=prepared.readiness_level,
                reason=f"Mitiq probe run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # The <Z> comparison is the truthful record of the read-back
        # ZNE value, and it stays in extracted_quantities. The
        # result-level comparison is a different thing: the shared
        # ``SimulationResult.physics_verified`` property treats a passing
        # top-level comparison as a physics-verified claim, so a run
        # rejected by any other gate (version, model, ZNE, cross-check,
        # mitigation) must not carry one -- otherwise
        # ``result.to_dict()`` would report ``physics_verified: true``
        # for a run ``verify()`` rejects.
        z_comparison = target_comparison(
            assessment.richardson_noiseless,
            IDEAL_Z,
            GATE_MAX_ABS_Z_ERROR * 100.0,
            "ZNE <Z> for one X gate vs -1",
        )
        quantities: dict[str, Any] = {
            "richardson_max_abs_error": assessment.richardson_max_abs_error,
            "linear_max_abs_error": assessment.linear_max_abs_error,
            "cross_max_abs_error": assessment.cross_max_abs_error,
            "unmitigated_noisy_error": assessment.unmitigated_noisy_error,
            "mitigated_noisy_error": assessment.mitigated_noisy_error,
            "mitigation_improves": assessment.mitigation_improves,
            "richardson_noiseless": assessment.richardson_noiseless,
            "model_ok": assessment.model_ok,
            "version_ok": assessment.version_ok,
            "z_comparison": z_comparison,
            "all_gates_pass": all_pass,
            "mitiq_version": record["mitiq_version"],
            "mitiq_tag_commit": MITIQ_TAG_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / inputs.run_record),
                "values": str(values_path),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="mitiq",
            readiness_level=4 if all_pass else 3,
            reason=(
                "Mitiq 1.1.0 ZNE <Z> for one X gate reproduces the exact "
                "-1 within the gate, with the Linear cross-check agreeing "
                "and the noisy value mitigated toward -1."
                if all_pass
                else "Mitiq 1.1.0 probe executed; the version/model/ZNE/cross-check/mitigation gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            # Withheld on a rejected run: see the note above. A passing
            # <Z> comparison must not mint physics_verified when
            # another gate failed.
            target_comparison=(
                target_comparison(
                    assessment.richardson_noiseless,
                    IDEAL_Z,
                    GATE_MAX_ABS_Z_ERROR * 100.0,
                    "ZNE <Z> for one X gate",
                )
                if all_pass
                else None
            ),
            warnings=(
                "Fixed one-X-gate ZNE probe only; not a GST fit, "
                "multi-qubit, open-system, optimal-control, or "
                "full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"Mitiq {record['mitiq_version']}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> MitiqRunAssessment:
        """Read a ``mitiq_run.json`` and its ZNE values, judging the gates."""

        path = Path(output)
        directory = path if path.is_dir() else path.parent
        run_path = directory / RUN_RECORD
        try:
            record = json.loads(run_path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"Mitiq run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("Mitiq run record is not a JSON object")
        return assess_mitiq_run(record, directory / VALUES_FILE)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        """Build the shared-contract record for ZNE <Z> for one X gate.

        The error is recomputed from the extracted and model values,
        never copied from a caller-supplied pass flag, and the contract
        itself rejects a PHYSICS_VERIFIED claim that lacks a solver, a
        parser, an extracted value, or existing non-empty solver outputs.
        """

        quantities = result.extracted_quantities
        extracted = quantities.get("richardson_noiseless")
        target = IDEAL_Z
        if isinstance(extracted, (int, float)) and math.isfinite(extracted) and target != 0:
            error_pct: float | None = (
                abs(float(extracted) - float(target)) / abs(float(target)) * 100.0
            )
        else:
            error_pct = None
        return QuantityEvidence(
            quantity="ZNE <Z> for one X gate vs -1 (pi flip)",
            target_value=float(target),
            target_unit="dimensionless",
            extracted_value=(float(extracted) if isinstance(extracted, (int, float)) else None),
            extracted_unit="dimensionless",
            analytical_value=float(target),
            analytical_model=(
                "X flips |0> to |1>, so <Z> = -1 in the Z basis; "
                "zero-noise extrapolation of the noiseless executor "
                "returns that exact value"
            ),
            error_percent=error_pct,
            tolerance_percent=GATE_MAX_ABS_Z_ERROR * 100.0,
            status=status,
            solver=result.solver_version or "Mitiq 1.1.0",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [result.artifacts[key] for key in ("input", "driver") if key in result.artifacts]
            ),
            output_files=(
                [
                    result.artifacts[key]
                    for key in ("run", "values", "stdout", "stderr")
                    if key in result.artifacts
                ]
            ),
            parser="textlayout.solvers.mitiq_adapter.MitiqAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        A hand-built ``SimulationResult`` with ``all_gates_pass=True``
        but no extracted <Z>, no in-tolerance target comparisons, or
        no retained solver outputs must not verify: the shared
        evidence contract is the only place the PHYSICS_VERIFIED claim
        can be minted. The <Z> gate is recomputed here from the
        extracted ``richardson_noiseless`` against ``-1`` -- a supplied
        ``z_comparison`` flag saying ``within_tolerance`` is never
        trusted on its own.
        """

        if result.solver != "mitiq" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        z_value = result.extracted_quantities.get("richardson_noiseless")
        if (
            not isinstance(z_value, (int, float))
            or not math.isfinite(z_value)
            or abs(float(z_value) - IDEAL_Z) > GATE_MAX_ABS_Z_ERROR
        ):
            return False
        z_comparison = result.extracted_quantities.get("z_comparison")
        if not isinstance(z_comparison, dict) or z_comparison.get("within_tolerance") is not True:
            return False
        try:
            self._quantity_evidence(result, EvidenceStatus.PHYSICS_VERIFIED)
        except (EvidenceError, ValidationError):
            return False
        return True

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the <Z> of the one-X-gate circuit
        extrapolated by the upstream Mitiq 1.1.0 ZNE (Richardson
        primary, Linear cross-check on the identical setup) agrees with
        the exact ``-1`` within the stated gate, and the noisy value is
        mitigated toward -1. No GST fit, multi-qubit, open-system,
        optimal-control, or full-toolkit claim is implied.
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
            "solver": "mitiq",
            "required_mitiq_version": MITIQ_VERSION,
            "source_pin": MITIQ_TAG_COMMIT,
            "source_main_commit": MITIQ_MAIN_COMMIT,
            "wheel_sha256": MITIQ_WHEEL_SHA256,
            "quantity": "ZNE <Z> for one X gate vs -1 (pi flip)",
            "gates": {
                "max_abs_z_error": GATE_MAX_ABS_Z_ERROR,
                "max_abs_cross_error": GATE_MAX_ABS_CROSS_ERROR,
                "max_mitigated_error": GATE_MAX_MITIGATED_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.mitiq_adapter.MitiqAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "CIRCUIT_GATES",
    "CONTROL_GATES",
    "CONTROL_RUN_RECORD",
    "CONTROL_VALUES_FILE",
    "DRIVER_SCRIPT",
    "EVIDENCE_SCHEMA",
    "GATE_MAX_ABS_CROSS_ERROR",
    "GATE_MAX_ABS_Z_ERROR",
    "GATE_MAX_MITIGATED_ERROR",
    "IDEAL_Z",
    "CONTROL_Z",
    "INPUT_RECORD",
    "INPUT_SCHEMA",
    "MITIQ_ENV_VAR",
    "MITIQ_LICENSE",
    "MITIQ_MAIN_COMMIT",
    "MITIQ_SMOKE_LAUNCHER",
    "MITIQ_TAG",
    "MITIQ_TAG_COMMIT",
    "MITIQ_VERSION",
    "MITIQ_WHEEL",
    "MITIQ_WHEEL_SHA256",
    "MITIQ_WHEEL_SIZE_BYTES",
    "MITIQ_WHEEL_URL",
    "NOISE_P",
    "RUN_RECORD",
    "RUN_SCHEMA",
    "SCALE_FACTORS",
    "SERIES_SCHEMA",
    "VALUES_FILE",
    "MitiqAdapter",
    "MitiqControlAssessment",
    "MitiqInput",
    "MitiqRunAssessment",
    "MitiqZneValues",
    "assess_mitiq_control_run",
    "assess_mitiq_run",
    "default_input",
    "discover_mitiq",
    "mitiq_available",
    "mitiq_python",
    "mitiq_version",
    "read_mitiq_zne",
]
