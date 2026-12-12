"""DSPy typed adapter: signature parsing + Evaluate over a layout-DSL fragment.

The upstream package is DSPy (``stanfordnlp/dspy``), a framework for
programming language-model pipelines as typed signatures and modules
and optimizing them against a metric, pinned at release 3.5.0 (tag
``3.5.0``, annotated tag object
``c1c498fae08a331fd2057c1d68869d7ca2f94056`` dereferencing to commit
``4e9db7a83e71e4c36315a2402ae7ffd0c6493404``; ``main`` HEAD at review
time ``3e030d7e2f8d385a94226b0b34db4ffbf2e1cef6``). The install pins
the PyPI wheel ``dspy-3.5.0-py3-none-any.whl`` (1,188,661 bytes,
sha256
``4e7b7eb62058b614f8debcbd907aa4252b539fccd555b077068b050141ab6fdd``);
core dependencies resolved by pip at install time are recorded in the
evidence install record. DSPy is MIT (GitHub license field, PyPI
``license`` field, and the ``LICENSE`` file at the repo root agree);
no DSPy code is vendored, the repository never imports it, and it is
invoked only as an external process with file exchange, attributed in
``external_tools/registry.toml`` (and the generated
``THIRD_PARTY_NOTICES.md``), ``docs/integrations/plugins/080-dspy.json``
and ``docs/integrations/dspy.md``.

Scope, stated plainly: NO language model is run and no API key is
used. The probe exercises the deterministic machinery a DSPy layout
pipeline relies on, in the isolated venv, with DSPy's own
``DummyLM`` (a canned-answer fake LM shipped by upstream for tests):

1. A typed ``dspy.Signature`` (input ``description``; outputs
   ``component`` and ``frequency_ghz: float``) driven through
   ``dspy.Predict`` -- DSPy formats the prompt, feeds it to the
   ``DummyLM``, and parses the canned completion back into typed
   fields (the frequency string becomes a ``float``).
2. ``dspy.Evaluate`` over four predeclared layout-DSL examples with
   an exact-match metric (component equal and frequency exactly
   equal), single-threaded so the canned answers line up in order.

The independently recomputed anchors (never trusted from the run
record's own flags): the expected component/frequency table is
predeclared by hand in this module; the retained predictions are
re-judged against it (mismatch count), the Evaluate score is
recomputed as ``100 * exact_matches / 4``, and the mean parsed
``frequency_ghz`` (5.25, 4.75, 6.5, 5.0 GHz -- all exact binary
fractions) is exactly 5.375 GHz, recomputed from the retained
predictions. The negative control feeds the same pipeline canned
``antenna`` / 9.0 GHz answers for every example: Evaluate must score
exactly 0.0 with 4 mismatches, proving the metric and parser do not
rubber-stamp whatever the LM returns.

Not exercised: any real LM backend or API key, prompt/program
optimization (BootstrapFewShot, MIPRO, GEPA, ...), retrieval, agents
or tools, assertions, streaming, or generation quality. No claim
about model output is made anywhere in this integration; the
``DummyLM`` answers are fixtures, and what is verified is DSPy's
signature formatting/parsing and evaluation machinery around them.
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

DSPY_VERSION = "3.5.0"
DSPY_TAG = "3.5.0"
DSPY_TAG_COMMIT = "4e9db7a83e71e4c36315a2402ae7ffd0c6493404"
DSPY_MAIN_COMMIT = "3e030d7e2f8d385a94226b0b34db4ffbf2e1cef6"
DSPY_LICENSE = "MIT"
DSPY_WHEEL = "dspy-3.5.0-py3-none-any.whl"
DSPY_WHEEL_SHA256 = "4e7b7eb62058b614f8debcbd907aa4252b539fccd555b077068b050141ab6fdd"
DSPY_WHEEL_URL = (
    "https://files.pythonhosted.org/packages/67/ab/"
    "0104d0ffed26493858758f378777747bb8e205b339443dbc6f7a636e0d48/"
    "dspy-3.5.0-py3-none-any.whl"
)
DSPY_WHEEL_SIZE_BYTES = 1188661
DSPY_ENV_VAR = "TEXTLAYOUT_DSPY"
DSPY_SMOKE_LAUNCHER = "dspy-smoke"

# --- fixed smoke case: signature extraction over layout-DSL examples --------
# (name, description, expected component, expected frequency_ghz)
CASES: tuple[tuple[str, str, str, float], ...] = (
    (
        "resonator-5.25",
        "A coplanar-waveguide resonator with resonance at 5.25 GHz.",
        "resonator",
        5.25,
    ),
    (
        "qubit-4.75",
        "A transmon qubit with transition frequency 4.75 GHz.",
        "qubit",
        4.75,
    ),
    (
        "resonator-6.5",
        "A readout resonator tuned to 6.5 GHz.",
        "resonator",
        6.5,
    ),
    (
        "qubit-5.0",
        "A flux-tunable qubit parked at 5.0 GHz.",
        "qubit",
        5.0,
    ),
)
# Canned DummyLM answers for the probe: the exact expected fields, as
# strings, so DSPy's typed parsing (str -> float) is exercised.
PROBE_ANSWERS: tuple[dict[str, str], ...] = tuple(
    {"component": component, "frequency_ghz": repr(frequency)}
    for _name, _description, component, frequency in CASES
)
# Negative control: every canned answer is wrong on both fields.
CONTROL_ANSWERS: tuple[dict[str, str], ...] = tuple(
    {"component": "antenna", "frequency_ghz": "9.0"} for _case in CASES
)
EXPECTED_INPUT_FIELDS: tuple[str, ...] = ("description",)
EXPECTED_OUTPUT_FIELDS: tuple[str, ...] = ("component", "frequency_ghz")
EXPECTED_FREQUENCIES_GHZ: tuple[float, ...] = tuple(case[3] for case in CASES)
MEAN_FREQUENCY_GHZ = 5.375  # exact: (5.25 + 4.75 + 6.5 + 5.0) / 4
EXPECTED_SCORE = 100.0
CONTROL_EXPECTED_SCORE = 0.0
GATE_MAX_ABS_MEAN_ERROR_GHZ = 1e-12

RUN_SCHEMA = "textlayout.dspy-run.v1"
VALUES_SCHEMA = "textlayout.dspy-predictions.v1"
INPUT_SCHEMA = "textlayout.dspy-input.v1"
EVIDENCE_SCHEMA = "textlayout.dspy-adapter-evidence.v1"


def _driver_source() -> str:
    """Self-contained driver script run under the isolated venv python.

    It imports no repository code and no language model: it builds
    the typed ``Signature``, configures DSPy's canned-answer
    ``DummyLM`` with the predeclared answers (probe) or the wrong
    ``antenna`` answers (control), runs ``dspy.Evaluate`` with an
    exact-match metric over the four examples, and writes the parsed
    predictions plus the run record. Modes: ``probe`` and
    ``control-antenna``.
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


def main() -> int:
    started = time.perf_counter()
    input_path = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "probe"
    if mode not in ("probe", "control-antenna"):
        raise ValueError(f"unknown driver mode: {mode!r}")
    with open(input_path, encoding="utf-8") as handle:
        inputs = json.load(handle)
    import importlib.metadata

    import dspy
    from dspy.utils.dummies import DummyLM

    class LayoutExtraction(dspy.Signature):
        \"\"\"Extract the component kind and frequency from a layout description.\"\"\"

        description: str = dspy.InputField()
        component: str = dspy.OutputField()
        frequency_ghz: float = dspy.OutputField()

    answers = inputs["answers"] if mode == "probe" else inputs["control_answers"]
    dspy.configure(lm=DummyLM([dict(answer) for answer in answers]))
    program = dspy.Predict(LayoutExtraction)
    devset = [
        dspy.Example(
            description=case["description"],
            component=case["component"],
            frequency_ghz=case["frequency_ghz"],
        ).with_inputs("description")
        for case in inputs["cases"]
    ]

    def exact_match(example, prediction, trace=None):
        return float(
            prediction.component == example.component
            and float(prediction.frequency_ghz) == float(example.frequency_ghz)
        )

    t0 = time.perf_counter()
    evaluate = dspy.Evaluate(
        devset=devset, metric=exact_match, num_threads=1, display_progress=False
    )
    result = evaluate(program)
    evaluate_runtime = time.perf_counter() - t0
    predictions = []
    for case, (_example, prediction, score) in zip(inputs["cases"], result.results):
        predictions.append(
            {
                "name": case["name"],
                "description": case["description"],
                "component": str(prediction.component),
                "frequency_ghz": float(prediction.frequency_ghz),
                "frequency_type": type(prediction.frequency_ghz).__name__,
                "score": float(score),
            }
        )
    values = {
        "schema": "textlayout.dspy-predictions.v1",
        "mode": mode,
        "input_fields": list(LayoutExtraction.input_fields),
        "output_fields": list(LayoutExtraction.output_fields),
        "predictions": predictions,
        "evaluate_score": float(result.score),
    }
    values_name = inputs["values_file"] if mode == "probe" else inputs["control_values_file"]
    with open(values_name, "w", encoding="utf-8") as handle:
        json.dump(values, handle, indent=2)
        handle.write("\\n")
    record = {
        "schema": "textlayout.dspy-run.v1",
        "mode": mode,
        "engine": (
            "DSPy Signature + Predict + Evaluate over DummyLM canned "
            "answers (no language model)"
        ),
        "dspy_version": importlib.metadata.version("dspy"),
        "truth": {
            "cases": inputs["cases"],
            "mean_frequency_ghz": inputs["mean_frequency_ghz"],
            "expected_score": inputs["expected_score"],
        },
        "values": _sha_record(values_name),
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": time.perf_counter() - started,
            "evaluate_runtime_seconds": evaluate_runtime,
        },
    }
    record_name = inputs["run_record"] if mode == "probe" else inputs["control_run_record"]
    with open(record_name, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\\n")
    print(
        f"dspy {mode}: evaluate_score={float(result.score)}, "
        f"predictions={[(p['component'], p['frequency_ghz']) for p in predictions]}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""


DRIVER_SCRIPT = "run_dspy_probe.py"
INPUT_RECORD = "dspy_smoke_input.json"
RUN_RECORD = "dspy_run.json"
VALUES_FILE = "dspy_predictions.json"
CONTROL_RUN_RECORD = "dspy_control_run.json"
CONTROL_VALUES_FILE = "dspy_control_predictions.json"


@dataclass(frozen=True, slots=True)
class DspyPredictionValues:
    """One retained predictions record: signature fields, parsed outputs."""

    mode: str
    input_fields: tuple[str, ...]
    output_fields: tuple[str, ...]
    predictions: tuple[dict[str, Any], ...]
    evaluate_score: float


# --- typed input -------------------------------------------------------------


def _cases_payload() -> tuple[dict[str, Any], ...]:
    return tuple(
        {
            "name": name,
            "description": description,
            "component": component,
            "frequency_ghz": frequency,
        }
        for name, description, component, frequency in CASES
    )


class DspyInput(BaseModel):
    """Fixed signature-extraction probe inputs, written by ``prepare()``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_schema: str = Field(default=INPUT_SCHEMA)
    cases: tuple[dict[str, Any], ...] = Field(default_factory=_cases_payload)
    answers: tuple[dict[str, str], ...] = Field(
        default_factory=lambda: tuple(dict(answer) for answer in PROBE_ANSWERS)
    )
    control_answers: tuple[dict[str, str], ...] = Field(
        default_factory=lambda: tuple(dict(answer) for answer in CONTROL_ANSWERS)
    )
    mean_frequency_ghz: float = Field(default=MEAN_FREQUENCY_GHZ)
    expected_score: float = Field(default=EXPECTED_SCORE)
    driver_script: str = Field(default=DRIVER_SCRIPT, min_length=1)
    input_record: str = Field(default=INPUT_RECORD, min_length=1)
    run_record: str = Field(default=RUN_RECORD, min_length=1)
    values_file: str = Field(default=VALUES_FILE, min_length=1)
    control_run_record: str = Field(default=CONTROL_RUN_RECORD, min_length=1)
    control_values_file: str = Field(default=CONTROL_VALUES_FILE, min_length=1)

    @model_validator(mode="after")
    def _model_consistent(self) -> "DspyInput":
        if tuple(dict(case) for case in self.cases) != _cases_payload():
            raise ValueError("cases must be the predeclared case table")
        if tuple(dict(answer) for answer in self.answers) != PROBE_ANSWERS:
            raise ValueError("answers must be the predeclared canned answers")
        if tuple(dict(answer) for answer in self.control_answers) != CONTROL_ANSWERS:
            raise ValueError("control_answers must be the predeclared antenna answers")
        if self.mean_frequency_ghz != MEAN_FREQUENCY_GHZ:
            raise ValueError("mean_frequency_ghz must be the exact 5.375 GHz anchor")
        if self.expected_score != EXPECTED_SCORE:
            raise ValueError("expected_score must be the exact 100.0 anchor")
        return self


def default_input() -> DspyInput:
    """The predeclared signature-extraction smoke case."""

    return DspyInput()


def _input_payload(inputs: DspyInput) -> dict[str, Any]:
    """JSON payload for the driver."""

    return {
        "input_schema": inputs.input_schema,
        "cases": [dict(case) for case in inputs.cases],
        "answers": [dict(answer) for answer in inputs.answers],
        "control_answers": [dict(answer) for answer in inputs.control_answers],
        "mean_frequency_ghz": inputs.mean_frequency_ghz,
        "expected_score": inputs.expected_score,
        "driver_script": inputs.driver_script,
        "input_record": inputs.input_record,
        "run_record": inputs.run_record,
        "values_file": inputs.values_file,
        "control_run_record": inputs.control_run_record,
        "control_values_file": inputs.control_values_file,
    }


# --- retained-values validation ----------------------------------------------


def _values_from_json(data: Any, path: Path) -> DspyPredictionValues:
    """Parse and validate one retained predictions values file."""

    if not isinstance(data, dict):
        raise ValueError(f"DSPy predictions file is not a JSON object: {path}")
    if data.get("schema") != VALUES_SCHEMA:
        raise ValueError(f"DSPy predictions file has the wrong schema: {path}")
    mode = data.get("mode")
    if mode not in ("probe", "control-antenna"):
        raise ValueError(f"DSPy predictions file has an unknown mode: {path}")
    input_fields = data.get("input_fields")
    output_fields = data.get("output_fields")
    if not isinstance(input_fields, list) or not all(
        isinstance(field, str) for field in input_fields
    ):
        raise ValueError(f"DSPy predictions file has bad input_fields: {path}")
    if not isinstance(output_fields, list) or not all(
        isinstance(field, str) for field in output_fields
    ):
        raise ValueError(f"DSPy predictions file has bad output_fields: {path}")
    raw_predictions = data.get("predictions")
    if not isinstance(raw_predictions, list) or len(raw_predictions) != len(CASES):
        raise ValueError(f"DSPy predictions file has the wrong predictions: {path}")
    predictions: list[dict[str, Any]] = []
    for entry, (name, description, _component, _frequency) in zip(
        raw_predictions, CASES, strict=True
    ):
        if not isinstance(entry, dict):
            raise ValueError(f"DSPy prediction is not an object: {path}")
        if entry.get("name") != name or entry.get("description") != description:
            raise ValueError(f"DSPy prediction {name} description mismatch: {path}")
        if not isinstance(entry.get("component"), str):
            raise ValueError(
                f"DSPy prediction {name} component is not a string: {path}"
            )
        frequency = entry.get("frequency_ghz")
        if (
            not isinstance(frequency, (int, float))
            or isinstance(frequency, bool)
            or not math.isfinite(float(frequency))
        ):
            raise ValueError(f"DSPy prediction {name} frequency is not finite: {path}")
        score = entry.get("score")
        if not isinstance(score, (int, float)) or isinstance(score, bool):
            raise ValueError(f"DSPy prediction {name} score is not a number: {path}")
        predictions.append(dict(entry))
    evaluate_score = data.get("evaluate_score")
    if (
        not isinstance(evaluate_score, (int, float))
        or isinstance(evaluate_score, bool)
        or not math.isfinite(float(evaluate_score))
    ):
        raise ValueError(f"DSPy predictions file has a bad evaluate_score: {path}")
    return DspyPredictionValues(
        mode=str(mode),
        input_fields=tuple(input_fields),
        output_fields=tuple(output_fields),
        predictions=tuple(predictions),
        evaluate_score=float(evaluate_score),
    )


def read_dspy_predictions(path: str | Path) -> DspyPredictionValues:
    """Read one retained predictions values file, validating it."""

    try:
        data = json.loads(Path(path).read_bytes())
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"DSPy predictions file is missing or invalid: {exc}") from exc
    return _values_from_json(data, Path(path))


def _judge_predictions(
    predictions: tuple[dict[str, Any], ...],
) -> tuple[int, float, float]:
    """Re-judge retained predictions against the predeclared table.

    Returns (mismatches, recomputed Evaluate score, mean frequency).
    A prediction matches only when both fields are exactly right; the
    score is recomputed from the predictions, never copied from the
    retained ``evaluate_score``.
    """

    mismatches = 0
    frequencies: list[float] = []
    for entry, (_name, _description, component, frequency) in zip(
        predictions, CASES, strict=True
    ):
        parsed_frequency = float(entry["frequency_ghz"])
        frequencies.append(parsed_frequency)
        if entry["component"] != component or parsed_frequency != frequency:
            mismatches += 1
    exact = len(CASES) - mismatches
    score = 100.0 * exact / len(CASES)
    mean_frequency = sum(frequencies) / len(frequencies)
    return mismatches, score, mean_frequency


# --- assessment --------------------------------------------------------------


class DspyRunAssessment(BaseModel):
    """Judgement of one probe run, recomputed from the retained values."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record_schema: str
    version_ok: bool
    model_ok: bool
    signature_fields_ok: bool
    typed_parse_ok: bool
    mismatches: int
    evaluate_score: float
    recomputed_score: float
    score_ok: bool
    mean_frequency_ghz: float
    mean_abs_error_ghz: float
    return_code: int
    solver_success: bool
    all_gates_pass: bool


class DspyControlAssessment(BaseModel):
    """Judgement of one antenna-answers control run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record_schema: str
    control_score_zero: bool
    control_all_mismatch: bool
    probe_score_full: bool
    mismatches: int
    evaluate_score: float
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
        raise ValueError(f"DSPy run record is missing required fields: {exc}") from exc
    if not isinstance(truth, dict):
        raise ValueError("DSPy run record has non-object truth")
    return schema, return_code, solver_success, truth


def assess_dspy_run(
    run: dict[str, Any],
    values_path: str | Path,
) -> DspyRunAssessment:
    """Validate a probe run against the hand-predeclared anchors.

    The retained predictions must match the predeclared table on both
    fields, DSPy's retained Evaluate score must equal the score
    recomputed from those predictions (and the exact 100.0 anchor),
    the signature field lists must be the declared ones, every parsed
    frequency must have arrived as a ``float``, and the mean parsed
    frequency must hit the exact 5.375 GHz anchor.
    """

    schema, return_code, solver_success, truth = _record_fields(run)
    try:
        version = str(run["dspy_version"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"DSPy run record is missing required fields: {exc}") from exc
    record = read_dspy_predictions(values_path)
    version_ok = version == DSPY_VERSION
    model_ok = (
        truth.get("cases") == [dict(case) for case in _cases_payload()]
        and float(truth.get("mean_frequency_ghz", float("nan"))) == MEAN_FREQUENCY_GHZ
        and float(truth.get("expected_score", float("nan"))) == EXPECTED_SCORE
        and record.mode == "probe"
    )
    signature_fields_ok = (
        record.input_fields == EXPECTED_INPUT_FIELDS
        and record.output_fields == EXPECTED_OUTPUT_FIELDS
    )
    typed_parse_ok = all(
        entry.get("frequency_type") == "float" for entry in record.predictions
    )
    mismatches, recomputed_score, mean_frequency = _judge_predictions(
        record.predictions
    )
    mean_error = abs(mean_frequency - MEAN_FREQUENCY_GHZ)
    score_ok = (
        record.evaluate_score == EXPECTED_SCORE
        and recomputed_score == EXPECTED_SCORE
        and all(float(entry["score"]) == 1.0 for entry in record.predictions)
    )
    all_pass = (
        solver_success
        and return_code == 0
        and version_ok
        and model_ok
        and signature_fields_ok
        and typed_parse_ok
        and mismatches == 0
        and score_ok
        and mean_error <= GATE_MAX_ABS_MEAN_ERROR_GHZ
    )
    return DspyRunAssessment(
        record_schema=schema,
        version_ok=version_ok,
        model_ok=model_ok,
        signature_fields_ok=signature_fields_ok,
        typed_parse_ok=typed_parse_ok,
        mismatches=mismatches,
        evaluate_score=record.evaluate_score,
        recomputed_score=recomputed_score,
        score_ok=score_ok,
        mean_frequency_ghz=mean_frequency,
        mean_abs_error_ghz=mean_error,
        return_code=return_code,
        solver_success=solver_success,
        all_gates_pass=all_pass,
    )


def assess_dspy_control_run(
    run: dict[str, Any],
    control_values_path: str | Path,
    probe_values_path: str | Path,
) -> DspyControlAssessment:
    """Validate the antenna control: Evaluate must score it exactly 0.0.

    The control passes only when the run itself succeeded
    (``return_code == 0`` and ``solver_success``), every control
    prediction mismatches the predeclared table with a recomputed and
    retained score of exactly 0.0, and the probe predictions score
    the full 100.0 -- a failed run with plausible retained outputs
    must not satisfy the gate.
    """

    schema, return_code, solver_success, _truth = _record_fields(run)
    control = read_dspy_predictions(control_values_path)
    probe = read_dspy_predictions(probe_values_path)
    mismatches, recomputed_score, _mean = _judge_predictions(control.predictions)
    _probe_mismatches, probe_score, _probe_mean = _judge_predictions(probe.predictions)
    score_zero = (
        control.mode == "control-antenna"
        and control.evaluate_score == CONTROL_EXPECTED_SCORE
        and recomputed_score == CONTROL_EXPECTED_SCORE
        and all(float(entry["score"]) == 0.0 for entry in control.predictions)
    )
    all_mismatch = mismatches == len(CASES) and all(
        entry["component"] == "antenna" for entry in control.predictions
    )
    probe_full = probe.mode == "probe" and probe_score == EXPECTED_SCORE
    return DspyControlAssessment(
        record_schema=schema,
        control_score_zero=score_zero,
        control_all_mismatch=all_mismatch,
        probe_score_full=probe_full,
        mismatches=mismatches,
        evaluate_score=control.evaluate_score,
        return_code=return_code,
        solver_success=solver_success,
        control_detected=(
            score_zero
            and all_mismatch
            and probe_full
            and solver_success
            and return_code == 0
        ),
    )


# --- discovery ---------------------------------------------------------------


def _prefix_from_dspy_smoke(launcher: Path) -> Path | None:
    """Prefix of a ``dspy-smoke`` launcher (``<prefix>/bin/dspy-smoke``)."""

    try:
        resolved = launcher.resolve(strict=False)
    except (OSError, RuntimeError):
        return None
    if resolved.name != DSPY_SMOKE_LAUNCHER or resolved.parent.name != "bin":
        return None
    prefix = resolved.parent.parent
    venv_python = prefix / "venv" / "bin" / "python"
    return prefix if venv_python.is_file() else None


def _locate_prefix_from_value(value: str | None) -> Path | None:
    """Prefix from an explicit value: directory, launcher, venv python, PATH name.

    The validated prefix is returned absolute (lexically normalized,
    interpreter symlinks never resolved): a relative prefix would
    pass the version probe from the caller's working directory but
    fail in ``execute()``, which invokes the interpreter with
    ``cwd=out``. An existing executable with any other basename is
    rejected directly instead of recursing through ``shutil.which``.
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
        if resolved.name == DSPY_SMOKE_LAUNCHER:
            prefix = _prefix_from_dspy_smoke(resolved)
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


def _locate_dspy(explicit: str | None = None) -> Path | None:
    """Locate the isolated DSPy prefix without executing a workload.

    Order: an explicit path, ``TEXTLAYOUT_DSPY`` (prefix directory,
    ``dspy-smoke`` launcher, venv ``python``, or a ``PATH`` name),
    ``dspy-smoke`` on ``PATH``, then the repository ``.tools`` tree
    and every ``$HOME/.cache/textlayout-*`` directory.
    """

    for value in (
        explicit,
        os.environ.get(DSPY_ENV_VAR) if explicit is None else None,
    ):
        prefix = _locate_prefix_from_value(value)
        if prefix is not None:
            return prefix
        if value:
            return None
    resolved = shutil.which(DSPY_SMOKE_LAUNCHER)
    if resolved:
        prefix = _prefix_from_dspy_smoke(Path(resolved))
        if prefix is not None:
            return prefix
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for candidate in sorted(root.glob(f"bin/{DSPY_SMOKE_LAUNCHER}")):
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    prefix = _prefix_from_dspy_smoke(candidate)
                    if prefix is not None:
                        return prefix
            except OSError:
                continue
    return None


def discover_dspy(explicit: str | None = None) -> str | None:
    """Return the discovered isolated DSPy install prefix, or None.

    Discovery never installs, downloads, or executes a solver workload.
    """

    try:
        prefix = _locate_dspy(explicit)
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


def _current_interpreter_has_dspy() -> bool:
    """True when ``dspy`` is importable in the running interpreter.

    A module-level helper so tests can neutralize the in-process
    fallback without patching ``importlib`` globally. ``find_spec``
    never executes the package ``__init__``.
    """

    return importlib.util.find_spec("dspy") is not None


def dspy_python(explicit: str | None = None) -> str | None:
    """Path of the venv python that can run the upstream probe, or None."""

    prefix = _locate_dspy(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return str(python)
    if _current_interpreter_has_dspy():
        return sys.executable
    return None


def dspy_version(explicit: str | None = None) -> str | None:
    """Version string of the discovered DSPy install, or None."""

    prefix = _locate_dspy(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return _venv_package_version(python, "dspy")
    if _current_interpreter_has_dspy():
        try:
            import importlib.metadata

            return importlib.metadata.version("dspy")
        except Exception:
            return None
    return None


def dspy_available(explicit: str | None = None) -> bool:
    """True only when the pinned DSPy 3.5.0 install is discoverable."""

    if dspy_python(explicit) is None:
        return False
    return dspy_version(explicit) == DSPY_VERSION


# --- adapter -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DspyAdapter:
    """Fixed-probe DSPy adapter satisfying ``SolverAdapter``."""

    name: str = "dspy"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_dspy(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return dspy_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed signature-probe inputs; no solve is run here.

        ``spec``/``geometry``/``technology`` are accepted for protocol
        conformance only. ``output_dir`` must not exist yet.
        """

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="dspy",
                readiness_level=0,
                reason=f"DSPy probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="dspy",
                readiness_level=0,
                reason=f"DSPy probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / inputs.input_record
        payload.write_text(
            json.dumps(_input_payload(inputs), indent=2) + "\n", encoding="utf-8"
        )
        driver = out / inputs.driver_script
        driver.write_text(_driver_source(), encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="dspy",
            readiness_level=2,
            reason="DSPy signature probe inputs prepared; no solve run.",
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
        """Run the pinned upstream DSPy probe and read back its predictions."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="dspy",
                readiness_level=prepared.readiness_level,
                reason="Prepared DSPy run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            raw_input = json.loads(Path(artifacts["input"]).read_bytes())
            inputs = DspyInput.model_validate(raw_input)
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="dspy",
                readiness_level=prepared.readiness_level,
                reason=f"DSPy probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="dspy",
                readiness_level=prepared.readiness_level,
                reason="DSPy 3.5.0 is not installed; returning SKIPPED_SOLVER_ABSENT.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            python = dspy_python(executable)
            if python is None:
                raise ValueError(
                    "DSPy 3.5.0 python disappeared after availability check"
                )
            command = [python, inputs.driver_script, inputs.input_record]
            execution = run_subprocess(
                command,
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="dspy",
            )
            if execution.returncode != 0:
                raise ValueError(
                    f"DSPy probe run failed with return code {execution.returncode}"
                )
            run_path = out / inputs.run_record
            values_path = out / inputs.values_file
            record = json.loads(run_path.read_bytes())
            assessment = assess_dspy_run(record, values_path)
            all_pass = assessment.all_gates_pass
            require_artifact(run_path, "DSPy run record")
            require_artifact(values_path, "DSPy predictions")
            require_artifact(execution.stdout_path, "DSPy stdout")
            require_artifact(execution.stderr_path, "DSPy stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="dspy",
                readiness_level=prepared.readiness_level,
                reason=f"DSPy probe run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # The mean-frequency comparison stays in extracted_quantities;
        # the result-level comparison is withheld on a rejected run so
        # a passing mean cannot mint physics_verified when another
        # gate (version, parsing, score) failed.
        mean_comparison = target_comparison(
            assessment.mean_frequency_ghz,
            MEAN_FREQUENCY_GHZ,
            GATE_MAX_ABS_MEAN_ERROR_GHZ / MEAN_FREQUENCY_GHZ * 100.0,
            "mean parsed frequency_ghz vs exact 5.375 GHz",
        )
        quantities: dict[str, Any] = {
            "mismatches": assessment.mismatches,
            "evaluate_score": assessment.evaluate_score,
            "recomputed_score": assessment.recomputed_score,
            "score_ok": assessment.score_ok,
            "signature_fields_ok": assessment.signature_fields_ok,
            "typed_parse_ok": assessment.typed_parse_ok,
            "mean_frequency_ghz": assessment.mean_frequency_ghz,
            "mean_abs_error_ghz": assessment.mean_abs_error_ghz,
            "model_ok": assessment.model_ok,
            "version_ok": assessment.version_ok,
            "mean_comparison": mean_comparison,
            "all_gates_pass": all_pass,
            "dspy_version": record["dspy_version"],
            "dspy_tag_commit": DSPY_TAG_COMMIT,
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
            solver="dspy",
            readiness_level=4 if all_pass else 3,
            reason=(
                "DSPy 3.5.0 Signature/Predict/Evaluate over DummyLM "
                "reproduces the predeclared case table exactly "
                "(score 100.0, recomputed 100.0); mean parsed "
                "frequency is exactly 5.375 GHz."
                if all_pass
                else "DSPy 3.5.0 probe executed; the version/model/parse/score gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=(
                target_comparison(
                    assessment.mean_frequency_ghz,
                    MEAN_FREQUENCY_GHZ,
                    GATE_MAX_ABS_MEAN_ERROR_GHZ / MEAN_FREQUENCY_GHZ * 100.0,
                    "mean parsed frequency_ghz",
                )
                if all_pass
                else None
            ),
            warnings=(
                "Fixed layout-DSL signature probe only; DummyLM canned "
                "answers, no language model, optimizer, or "
                "generation-quality claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"DSPy {record['dspy_version']}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(
            prepared, executable=executable, timeout_seconds=timeout_seconds
        )

    def parse(self, output: Path) -> DspyRunAssessment:
        """Read a ``dspy_run.json`` and its predictions, judging gates."""

        path = Path(output)
        directory = path if path.is_dir() else path.parent
        run_path = directory / RUN_RECORD
        try:
            record = json.loads(run_path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"DSPy run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("DSPy run record is not a JSON object")
        return assess_dspy_run(record, directory / VALUES_FILE)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        """Build the shared-contract record for the mean parsed frequency.

        The error is recomputed from the extracted and anchor values,
        never copied from a caller-supplied pass flag.
        """

        quantities = result.extracted_quantities
        extracted = quantities.get("mean_frequency_ghz")
        if isinstance(extracted, (int, float)) and math.isfinite(extracted):
            error_pct: float | None = (
                abs(float(extracted) - MEAN_FREQUENCY_GHZ) / MEAN_FREQUENCY_GHZ * 100.0
            )
        else:
            error_pct = None
        return QuantityEvidence(
            quantity="mean frequency_ghz parsed by the DSPy signature probe",
            target_value=MEAN_FREQUENCY_GHZ,
            target_unit="GHz",
            extracted_value=(
                float(extracted) if isinstance(extracted, (int, float)) else None
            ),
            extracted_unit="GHz",
            analytical_value=MEAN_FREQUENCY_GHZ,
            analytical_model=(
                "the four predeclared cases carry 5.25, 4.75, 6.5 and "
                "5.0 GHz (exact binary fractions), so their mean is "
                "exactly 5.375 GHz; the values reach the adapter only "
                "after DSPy's Signature formatting, DummyLM canned "
                "completion, typed float parsing, and Evaluate "
                "exact-match scoring (100.0, recomputed from the "
                "retained predictions)"
            ),
            error_percent=error_pct,
            tolerance_percent=GATE_MAX_ABS_MEAN_ERROR_GHZ / MEAN_FREQUENCY_GHZ * 100.0,
            status=status,
            solver=result.solver_version or "DSPy 3.5.0",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [
                    result.artifacts[key]
                    for key in ("input", "driver")
                    if key in result.artifacts
                ]
            ),
            output_files=(
                [
                    result.artifacts[key]
                    for key in ("run", "values", "stdout", "stderr")
                    if key in result.artifacts
                ]
            ),
            parser="textlayout.solvers.dspy_adapter.DspyAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        The mean and score gates are recomputed here from the
        extracted quantities against the exact anchors; supplied
        comparison flags are never trusted on their own.
        """

        if result.solver != "dspy" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        mean_value = result.extracted_quantities.get("mean_frequency_ghz")
        if (
            not isinstance(mean_value, (int, float))
            or not math.isfinite(mean_value)
            or abs(float(mean_value) - MEAN_FREQUENCY_GHZ) > GATE_MAX_ABS_MEAN_ERROR_GHZ
        ):
            return False
        if result.extracted_quantities.get("evaluate_score") != EXPECTED_SCORE:
            return False
        if result.extracted_quantities.get("recomputed_score") != EXPECTED_SCORE:
            return False
        if result.extracted_quantities.get("mismatches") != 0:
            return False
        mean_comparison = result.extracted_quantities.get("mean_comparison")
        if (
            not isinstance(mean_comparison, dict)
            or mean_comparison.get("within_tolerance") is not True
        ):
            return False
        try:
            self._quantity_evidence(result, EvidenceStatus.PHYSICS_VERIFIED)
        except (EvidenceError, ValidationError):
            return False
        return True

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: DSPy 3.5.0 signature parsing and
        Evaluate reproduce the predeclared case table over DummyLM
        canned answers, with the exact 5.375 GHz mean anchor. No
        language model or generation claim is implied.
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
            quantity_evidence = self._quantity_evidence(result, status).model_dump(
                mode="json"
            )
        return {
            "schema": EVIDENCE_SCHEMA,
            "quantity_evidence": quantity_evidence,
            "solver": "dspy",
            "required_dspy_version": DSPY_VERSION,
            "source_pin": DSPY_TAG_COMMIT,
            "source_main_commit": DSPY_MAIN_COMMIT,
            "wheel_sha256": DSPY_WHEEL_SHA256,
            "quantity": "mean frequency_ghz parsed by the DSPy signature probe",
            "gates": {
                "max_abs_mean_error_ghz": GATE_MAX_ABS_MEAN_ERROR_GHZ,
                "prediction_mismatches": 0,
                "evaluate_score": EXPECTED_SCORE,
                "control_evaluate_score": CONTROL_EXPECTED_SCORE,
            },
            "status": status.value,
            "parser": "textlayout.solvers.dspy_adapter.DspyAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "CASES",
    "CONTROL_ANSWERS",
    "CONTROL_EXPECTED_SCORE",
    "CONTROL_RUN_RECORD",
    "CONTROL_VALUES_FILE",
    "DRIVER_SCRIPT",
    "DSPY_ENV_VAR",
    "DSPY_LICENSE",
    "DSPY_MAIN_COMMIT",
    "DSPY_SMOKE_LAUNCHER",
    "DSPY_TAG",
    "DSPY_TAG_COMMIT",
    "DSPY_VERSION",
    "DSPY_WHEEL",
    "DSPY_WHEEL_SHA256",
    "DSPY_WHEEL_SIZE_BYTES",
    "DSPY_WHEEL_URL",
    "EVIDENCE_SCHEMA",
    "EXPECTED_FREQUENCIES_GHZ",
    "EXPECTED_INPUT_FIELDS",
    "EXPECTED_OUTPUT_FIELDS",
    "EXPECTED_SCORE",
    "GATE_MAX_ABS_MEAN_ERROR_GHZ",
    "INPUT_RECORD",
    "INPUT_SCHEMA",
    "MEAN_FREQUENCY_GHZ",
    "PROBE_ANSWERS",
    "RUN_RECORD",
    "RUN_SCHEMA",
    "VALUES_FILE",
    "VALUES_SCHEMA",
    "DspyAdapter",
    "DspyControlAssessment",
    "DspyInput",
    "DspyPredictionValues",
    "DspyRunAssessment",
    "assess_dspy_control_run",
    "assess_dspy_run",
    "default_input",
    "discover_dspy",
    "dspy_available",
    "dspy_python",
    "dspy_version",
    "read_dspy_predictions",
]
