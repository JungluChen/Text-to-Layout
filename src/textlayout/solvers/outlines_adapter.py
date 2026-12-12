"""Outlines typed adapter: JSON-schema-constrained layout-DSL generation.

The upstream package is Outlines (``dottxt-ai/outlines``), a library
for structured text generation that constrains a language model's
output to a JSON schema, regex, or grammar, pinned at release 1.3.3
(tag ``1.3.3``, tag commit
``3d251f8d758a01cfee4ddc99646886845dbd8c6d``; ``main`` HEAD at review
time ``38a453c85ec108ab2e4e90c0323b94bebc386f06``). The install pins
the PyPI wheel ``outlines-1.3.3-py3-none-any.whl`` (114,733 bytes,
sha256
``0e185dd5a0cfeb62e0268018972d3c22bb9b7d43db3dc1f39f3b754175a82c54``);
core dependencies resolved by pip at install time include
outlines_core 0.2.14, pydantic 2.14.4, jsonschema 4.26.0, genson
1.4.0, cloudpickle 3.1.3, diskcache 5.6.3 and pillow 13.0.0 (full
freeze in the evidence install record). Outlines is Apache-2.0
(GitHub license field, PyPI ``license`` field, and the ``LICENSE``
file at the repo root agree); no Outlines code is vendored, the
repository never imports it, and it is invoked only as an external
process with file exchange, attributed in
``external_tools/registry.toml`` (and the generated
``THIRD_PARTY_NOTICES.md``), ``docs/integrations/plugins/079-outlines.json``
and ``docs/integrations/outlines.md``.

Scope, stated plainly: NO language model is run and no API key is
used. The probe exercises the constraint machinery that structured
generation relies on, in the isolated venv:

1. ``outlines.types.JsonSchema`` over a fixed layout-DSL fragment
   schema (``component`` in {``resonator``, ``qubit``},
   ``frequency_ghz`` a JSON number, no extra fields) -- its
   ``matches()`` verdict on ten predeclared candidate strings.
2. ``outlines_core.json_schema.build_regex_from_schema`` -- the
   regex the schema compiles to.
3. ``outlines_core`` ``Index``/``Guide`` -- the finite-state guide a
   constrained decoder consults token by token, built over a
   single-character vocabulary (printable ASCII, ids 1..95, EOS id
   0). The guide is walked along one valid DSL string (it must
   finish in a final state) and along an invalid ``antenna`` string
   (it must block the offending character).

The independently recomputed anchors (never trusted from the run
record's own flags): the expected accept/reject table is predeclared
by hand in this module; the retained regex is re-checked with the
stdlib ``re`` engine against the same table; every candidate is
re-validated by a hand-written stdlib JSON/schema check; and the
mean ``frequency_ghz`` of the four accepted candidates
(5.5, 4.25, 6.0, 5.0 GHz -- all exact binary fractions) is exactly
5.1875 GHz, recomputed from the retained candidate texts. The FSM
anchor is also hand-derived: in ``{"component": "antenna", ...}``
the enum value starts at index 15, where only ``q`` (qubit) or
``r`` (resonator) may follow, so ``a`` must be blocked there with
allowed set exactly {``q``, ``r``}.

One honest constraint property the probe records rather than hides:
the schema-compiled regex enforces the schema's property order, so
a reordered-keys candidate is schema-valid JSON yet regex-rejected,
and the number pattern requires an explicit exponent sign
(``5e+0`` accepted, ``5e0`` rejected).
That is how Outlines constrained decoding behaves (the decoder
emits fields in schema order); the candidate table labels it
accordingly instead of claiming schema equivalence.

Not exercised: any LLM backend (OpenAI/Anthropic/vLLM/Transformers/
llama.cpp/...), token healing, CFG/grammar constraints, choice or
regex output types, caching, or generation quality. No claim about
model output is made anywhere in this integration.
"""

from __future__ import annotations

import importlib.util
import json
import math
import os
import re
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

OUTLINES_VERSION = "1.3.3"
OUTLINES_TAG = "1.3.3"
OUTLINES_TAG_COMMIT = "3d251f8d758a01cfee4ddc99646886845dbd8c6d"
OUTLINES_MAIN_COMMIT = "38a453c85ec108ab2e4e90c0323b94bebc386f06"
OUTLINES_LICENSE = "Apache-2.0"
OUTLINES_WHEEL = "outlines-1.3.3-py3-none-any.whl"
OUTLINES_WHEEL_SHA256 = "0e185dd5a0cfeb62e0268018972d3c22bb9b7d43db3dc1f39f3b754175a82c54"
OUTLINES_WHEEL_URL = (
    "https://files.pythonhosted.org/packages/2b/2d/"
    "54727dcaa15ceb8279e0bcd9c06eb6f30e1b0147004359bf5a78f12cd85e/"
    "outlines-1.3.3-py3-none-any.whl"
)
OUTLINES_WHEEL_SIZE_BYTES = 114733
OUTLINES_ENV_VAR = "TEXTLAYOUT_OUTLINES"
OUTLINES_SMOKE_LAUNCHER = "outlines-smoke"

# --- fixed smoke case: schema-constrained layout-DSL fragment ----------------
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "component": {"type": "string", "enum": ["resonator", "qubit"]},
        "frequency_ghz": {"type": "number"},
    },
    "required": ["component", "frequency_ghz"],
    "additionalProperties": False,
}
# (name, candidate text, expected regex/JsonSchema accept, schema-valid JSON)
CANDIDATES: tuple[tuple[str, str, bool, bool], ...] = (
    ("valid-resonator", '{"component": "resonator", "frequency_ghz": 5.5}', True, True),
    ("valid-qubit-compact", '{"component":"qubit","frequency_ghz":4.25}', True, True),
    ("valid-spaced", '{ "component" : "resonator" , "frequency_ghz" : 6.0 }', True, True),
    ("valid-exponent", '{"component": "qubit", "frequency_ghz": 5e+0}', True, True),
    ("invalid-enum", '{"component": "antenna", "frequency_ghz": 5.5}', False, False),
    ("invalid-missing-field", '{"component": "resonator"}', False, False),
    (
        "invalid-extra-field",
        '{"component": "resonator", "frequency_ghz": 5.5, "power_dbm": -120}',
        False,
        False,
    ),
    (
        "invalid-string-frequency",
        '{"component": "resonator", "frequency_ghz": "5.5"}',
        False,
        False,
    ),
    (
        "invalid-trailing-comma",
        '{"component": "resonator", "frequency_ghz": 5.5,}',
        False,
        False,
    ),
    # Schema-valid JSON, but the schema-compiled regex enforces the
    # schema's property order, so constrained decoding rejects it.
    ("reordered-keys", '{"frequency_ghz": 5.5, "component": "resonator"}', False, True),
)
VALID_TEXT = CANDIDATES[0][1]
CONTROL_TEXT = CANDIDATES[4][1]
# Hand-derived: the enum value starts at index 15 of CONTROL_TEXT;
# only 'q' (qubit) or 'r' (resonator) may appear there.
CONTROL_BLOCKED_INDEX = 15
CONTROL_BLOCKED_CHAR = "a"
CONTROL_ALLOWED_CHARS: tuple[str, ...] = ("q", "r")
ACCEPTED_FREQUENCIES_GHZ: tuple[float, ...] = (5.5, 4.25, 6.0, 5.0)
MEAN_FREQUENCY_GHZ = 5.1875  # exact: (5.5 + 4.25 + 6.0 + 5.0) / 4
GATE_MAX_ABS_MEAN_ERROR_GHZ = 1e-12

RUN_SCHEMA = "textlayout.outlines-run.v1"
VALUES_SCHEMA = "textlayout.outlines-constraint.v1"
INPUT_SCHEMA = "textlayout.outlines-input.v1"
EVIDENCE_SCHEMA = "textlayout.outlines-adapter-evidence.v1"


def _driver_source() -> str:
    """Self-contained driver script run under the isolated venv python.

    It imports no repository code and no language model: it builds
    the ``JsonSchema`` constraint and the ``outlines_core`` FSM guide
    for the fixed layout-DSL fragment schema, evaluates the
    predeclared candidates, walks the guide along the valid string
    (probe) or the invalid ``antenna`` string (control), and writes
    the constraint values plus the run record. Modes: ``probe`` and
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

    from outlines.types import JsonSchema
    from outlines_core import Guide, Index, Vocabulary
    from outlines_core.json_schema import build_regex_from_schema

    schema = inputs["schema"]
    constraint = JsonSchema(schema)
    regex = build_regex_from_schema(json.dumps(schema))
    t0 = time.perf_counter()
    candidates = []
    for entry in inputs["candidates"]:
        candidates.append(
            {
                "name": entry["name"],
                "text": entry["text"],
                "outlines_matches": bool(constraint.matches(entry["text"])),
            }
        )
    match_runtime = time.perf_counter() - t0

    # Single-character vocabulary over printable ASCII; EOS id 0.
    chars = [chr(i) for i in range(32, 127)]
    vocabulary = Vocabulary(0, {char: [i + 1] for i, char in enumerate(chars)})
    index = Index(regex, vocabulary)

    def token_id(char):
        return chars.index(char) + 1

    def allowed_chars(guide):
        return sorted(chars[token - 1] for token in guide.get_tokens() if token > 0)

    t0 = time.perf_counter()
    guide = Guide(index)
    initial_state = int(index.get_initial_state())
    valid_text = inputs["valid_text"]
    valid_walk_ok = True
    for char in valid_text:
        if token_id(char) not in guide.get_tokens():
            valid_walk_ok = False
            break
        guide.advance(token_id(char))
    fsm = {
        "initial_state": initial_state,
        "final_states": sorted(int(state) for state in index.get_final_states()),
        "transitions_count": len(index.get_transitions()),
        "valid_text": valid_text,
        "valid_walk_ok": valid_walk_ok,
        "valid_finished": bool(guide.is_finished()),
        "valid_final_state": int(guide.get_state()),
        "allowed_after_valid": allowed_chars(guide),
    }
    control_guide = Guide(index)
    control_text = inputs["control_text"]
    blocked = None
    for position, char in enumerate(control_text):
        if token_id(char) not in control_guide.get_tokens():
            blocked = {
                "index": position,
                "char": char,
                "allowed_chars": allowed_chars(control_guide),
            }
            break
        control_guide.advance(token_id(char))
    fsm["control_text"] = control_text
    fsm["control_blocked"] = blocked
    fsm["control_finished"] = bool(control_guide.is_finished())
    fsm_runtime = time.perf_counter() - t0

    values = {
        "schema": "textlayout.outlines-constraint.v1",
        "mode": mode,
        "regex": regex,
        "candidates": candidates,
        "fsm": fsm,
    }
    values_name = inputs["values_file"] if mode == "probe" else inputs["control_values_file"]
    with open(values_name, "w", encoding="utf-8") as handle:
        json.dump(values, handle, indent=2)
        handle.write("\\n")
    record = {
        "schema": "textlayout.outlines-run.v1",
        "mode": mode,
        "engine": (
            "Outlines JsonSchema constraint + outlines_core FSM guide "
            "over a layout-DSL fragment schema (no language model)"
        ),
        "outlines_version": importlib.metadata.version("outlines"),
        "outlines_core_version": importlib.metadata.version("outlines_core"),
        "truth": {
            "schema": schema,
            "valid_text": valid_text,
            "control_text": control_text,
            "mean_frequency_ghz": inputs["mean_frequency_ghz"],
        },
        "values": _sha_record(values_name),
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": time.perf_counter() - started,
            "match_runtime_seconds": match_runtime,
            "fsm_runtime_seconds": fsm_runtime,
        },
    }
    record_name = inputs["run_record"] if mode == "probe" else inputs["control_run_record"]
    with open(record_name, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\\n")
    accepted = sum(1 for entry in candidates if entry["outlines_matches"])
    print(
        f"outlines {mode}: {accepted}/{len(candidates)} candidates accepted, "
        f"valid_finished={fsm['valid_finished']}, control_blocked={blocked}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""


DRIVER_SCRIPT = "run_outlines_probe.py"
INPUT_RECORD = "outlines_smoke_input.json"
RUN_RECORD = "outlines_run.json"
VALUES_FILE = "outlines_constraint.json"
CONTROL_RUN_RECORD = "outlines_control_run.json"
CONTROL_VALUES_FILE = "outlines_control_constraint.json"


@dataclass(frozen=True, slots=True)
class OutlinesConstraintValues:
    """One retained constraint record: regex, candidate verdicts, FSM walk."""

    mode: str
    regex: str
    candidates: tuple[dict[str, Any], ...]
    fsm: dict[str, Any]


# --- typed input -------------------------------------------------------------


class OutlinesInput(BaseModel):
    """Fixed layout-DSL constraint inputs, written by ``prepare()``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_schema: str = Field(default=INPUT_SCHEMA)
    schema_: dict[str, Any] = Field(
        default_factory=lambda: json.loads(json.dumps(SCHEMA)), alias="schema"
    )
    candidates: tuple[dict[str, Any], ...] = Field(
        default_factory=lambda: tuple(
            {"name": name, "text": text} for name, text, _accept, _valid in CANDIDATES
        )
    )
    valid_text: str = Field(default=VALID_TEXT)
    control_text: str = Field(default=CONTROL_TEXT)
    mean_frequency_ghz: float = Field(default=MEAN_FREQUENCY_GHZ)
    driver_script: str = Field(default=DRIVER_SCRIPT, min_length=1)
    input_record: str = Field(default=INPUT_RECORD, min_length=1)
    run_record: str = Field(default=RUN_RECORD, min_length=1)
    values_file: str = Field(default=VALUES_FILE, min_length=1)
    control_run_record: str = Field(default=CONTROL_RUN_RECORD, min_length=1)
    control_values_file: str = Field(default=CONTROL_VALUES_FILE, min_length=1)

    @model_validator(mode="after")
    def _model_consistent(self) -> "OutlinesInput":
        if self.schema_ != SCHEMA:
            raise ValueError("schema must be the predeclared layout-DSL fragment schema")
        expected = tuple({"name": name, "text": text} for name, text, _accept, _valid in CANDIDATES)
        if tuple(dict(entry) for entry in self.candidates) != expected:
            raise ValueError("candidates must be the predeclared candidate table")
        if self.valid_text != VALID_TEXT or self.control_text != CONTROL_TEXT:
            raise ValueError("valid/control texts must be the predeclared strings")
        if self.mean_frequency_ghz != MEAN_FREQUENCY_GHZ:
            raise ValueError("mean_frequency_ghz must be the exact 5.1875 GHz anchor")
        return self


def default_input() -> OutlinesInput:
    """The predeclared layout-DSL constraint smoke case."""

    return OutlinesInput()


def _input_payload(inputs: OutlinesInput) -> dict[str, Any]:
    """JSON payload for the driver (``schema`` key, not the alias-safe field)."""

    return {
        "input_schema": inputs.input_schema,
        "schema": inputs.schema_,
        "candidates": [dict(entry) for entry in inputs.candidates],
        "valid_text": inputs.valid_text,
        "control_text": inputs.control_text,
        "mean_frequency_ghz": inputs.mean_frequency_ghz,
        "driver_script": inputs.driver_script,
        "input_record": inputs.input_record,
        "run_record": inputs.run_record,
        "values_file": inputs.values_file,
        "control_run_record": inputs.control_run_record,
        "control_values_file": inputs.control_values_file,
    }


# --- retained-values validation ----------------------------------------------


def _values_from_json(data: Any, path: Path) -> OutlinesConstraintValues:
    """Parse and validate one retained constraint values file."""

    if not isinstance(data, dict):
        raise ValueError(f"Outlines constraint file is not a JSON object: {path}")
    if data.get("schema") != VALUES_SCHEMA:
        raise ValueError(f"Outlines constraint file has the wrong schema: {path}")
    mode = data.get("mode")
    if mode not in ("probe", "control-antenna"):
        raise ValueError(f"Outlines constraint file has an unknown mode: {path}")
    regex = data.get("regex")
    if not isinstance(regex, str) or not regex:
        raise ValueError(f"Outlines constraint file has a bad regex: {path}")
    raw_candidates = data.get("candidates")
    if not isinstance(raw_candidates, list) or len(raw_candidates) != len(CANDIDATES):
        raise ValueError(f"Outlines constraint file has the wrong candidates: {path}")
    candidates: list[dict[str, Any]] = []
    for entry, (name, text, _accept, _valid) in zip(raw_candidates, CANDIDATES, strict=True):
        if not isinstance(entry, dict):
            raise ValueError(f"Outlines candidate is not an object: {path}")
        if entry.get("name") != name or entry.get("text") != text:
            raise ValueError(f"Outlines candidate {name} text mismatch: {path}")
        if not isinstance(entry.get("outlines_matches"), bool):
            raise ValueError(f"Outlines candidate {name} verdict is not a bool: {path}")
        candidates.append(dict(entry))
    fsm = data.get("fsm")
    if not isinstance(fsm, dict):
        raise ValueError(f"Outlines constraint file has non-object fsm: {path}")
    return OutlinesConstraintValues(
        mode=str(mode), regex=regex, candidates=tuple(candidates), fsm=dict(fsm)
    )


def read_outlines_constraint(path: str | Path) -> OutlinesConstraintValues:
    """Read one retained constraint values file, validating it."""

    try:
        data = json.loads(Path(path).read_bytes())
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"Outlines constraint file is missing or invalid: {exc}") from exc
    return _values_from_json(data, Path(path))


def manual_schema_valid(text: str) -> bool:
    """Hand-written stdlib check of the fragment schema (independent anchor).

    Exactly the keys {component, frequency_ghz}, component in the
    enum, frequency a finite JSON number (bool excluded). Property
    order is irrelevant here -- unlike the compiled regex.
    """

    try:
        parsed = json.loads(text)
    except ValueError:
        return False
    if not isinstance(parsed, dict) or set(parsed) != {"component", "frequency_ghz"}:
        return False
    if parsed["component"] not in ("resonator", "qubit"):
        return False
    frequency = parsed["frequency_ghz"]
    return (
        isinstance(frequency, (int, float))
        and not isinstance(frequency, bool)
        and math.isfinite(float(frequency))
    )


# --- assessment --------------------------------------------------------------


class OutlinesRunAssessment(BaseModel):
    """Judgement of one probe run, recomputed from the retained values."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record_schema: str
    version_ok: bool
    model_ok: bool
    outlines_mismatches: int
    stdlib_regex_mismatches: int
    manual_schema_mismatches: int
    accepted_count: int
    mean_frequency_ghz: float
    mean_abs_error_ghz: float
    fsm_valid_finished: bool
    fsm_blocked_index: int | None
    fsm_blocked_allowed: tuple[str, ...]
    fsm_ok: bool
    return_code: int
    solver_success: bool
    all_gates_pass: bool


class OutlinesControlAssessment(BaseModel):
    """Judgement of one antenna-enum control run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record_schema: str
    control_blocked_at_anchor: bool
    control_not_finished: bool
    probe_valid_finished: bool
    blocked_index: int | None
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
        raise ValueError(f"Outlines run record is missing required fields: {exc}") from exc
    if not isinstance(truth, dict):
        raise ValueError("Outlines run record has non-object truth")
    return schema, return_code, solver_success, truth


def _fsm_blocked(fsm: dict[str, Any]) -> tuple[int | None, str | None, tuple[str, ...]]:
    blocked = fsm.get("control_blocked")
    if not isinstance(blocked, dict):
        return None, None, ()
    index = blocked.get("index")
    char = blocked.get("char")
    allowed = blocked.get("allowed_chars")
    return (
        int(index) if isinstance(index, int) else None,
        str(char) if isinstance(char, str) else None,
        tuple(str(item) for item in allowed) if isinstance(allowed, list) else (),
    )


def assess_outlines_run(
    run: dict[str, Any],
    values_path: str | Path,
) -> OutlinesRunAssessment:
    """Validate a probe run against the hand-predeclared anchors.

    The Outlines verdicts, the retained regex (via stdlib ``re``),
    and the hand-written schema check must all agree with the
    predeclared candidate table; the mean accepted frequency is
    recomputed from the candidate texts; the FSM walk must finish
    the valid string and block the control at the hand-derived
    index with the hand-derived allowed set.
    """

    schema, return_code, solver_success, truth = _record_fields(run)
    try:
        version = str(run["outlines_version"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Outlines run record is missing required fields: {exc}") from exc
    record = read_outlines_constraint(values_path)
    version_ok = version == OUTLINES_VERSION
    model_ok = (
        truth.get("schema") == SCHEMA
        and truth.get("valid_text") == VALID_TEXT
        and truth.get("control_text") == CONTROL_TEXT
        and float(truth.get("mean_frequency_ghz", float("nan"))) == MEAN_FREQUENCY_GHZ
        and record.mode == "probe"
    )
    outlines_mismatches = 0
    stdlib_regex_mismatches = 0
    manual_schema_mismatches = 0
    accepted_frequencies: list[float] = []
    compiled = re.compile(record.regex)
    for entry, (_name, text, expected_accept, expected_valid) in zip(
        record.candidates, CANDIDATES, strict=True
    ):
        if entry["outlines_matches"] is not expected_accept:
            outlines_mismatches += 1
        if bool(compiled.fullmatch(text)) is not expected_accept:
            stdlib_regex_mismatches += 1
        if manual_schema_valid(text) is not expected_valid:
            manual_schema_mismatches += 1
        if expected_accept:
            accepted_frequencies.append(float(json.loads(text)["frequency_ghz"]))
    mean_frequency = sum(accepted_frequencies) / len(accepted_frequencies)
    mean_error = abs(mean_frequency - MEAN_FREQUENCY_GHZ)
    fsm = record.fsm
    blocked_index, blocked_char, blocked_allowed = _fsm_blocked(fsm)
    fsm_valid_finished = fsm.get("valid_walk_ok") is True and fsm.get("valid_finished") is True
    fsm_ok = (
        fsm_valid_finished
        and fsm.get("valid_text") == VALID_TEXT
        and fsm.get("control_text") == CONTROL_TEXT
        and fsm.get("control_finished") is False
        and blocked_index == CONTROL_BLOCKED_INDEX
        and blocked_char == CONTROL_BLOCKED_CHAR
        and blocked_allowed == CONTROL_ALLOWED_CHARS
        and isinstance(fsm.get("transitions_count"), int)
        and int(fsm["transitions_count"]) > 0
    )
    all_pass = (
        solver_success
        and return_code == 0
        and version_ok
        and model_ok
        and outlines_mismatches == 0
        and stdlib_regex_mismatches == 0
        and manual_schema_mismatches == 0
        and tuple(accepted_frequencies) == ACCEPTED_FREQUENCIES_GHZ
        and mean_error <= GATE_MAX_ABS_MEAN_ERROR_GHZ
        and fsm_ok
    )
    return OutlinesRunAssessment(
        record_schema=schema,
        version_ok=version_ok,
        model_ok=model_ok,
        outlines_mismatches=outlines_mismatches,
        stdlib_regex_mismatches=stdlib_regex_mismatches,
        manual_schema_mismatches=manual_schema_mismatches,
        accepted_count=sum(1 for entry in record.candidates if entry["outlines_matches"]),
        mean_frequency_ghz=mean_frequency,
        mean_abs_error_ghz=mean_error,
        fsm_valid_finished=fsm_valid_finished,
        fsm_blocked_index=blocked_index,
        fsm_blocked_allowed=blocked_allowed,
        fsm_ok=fsm_ok,
        return_code=return_code,
        solver_success=solver_success,
        all_gates_pass=all_pass,
    )


def assess_outlines_control_run(
    run: dict[str, Any],
    control_values_path: str | Path,
    probe_values_path: str | Path,
) -> OutlinesControlAssessment:
    """Validate the antenna control: the FSM must block it at the anchor.

    The control passes only when the run itself succeeded
    (``return_code == 0`` and ``solver_success``), the control string
    is blocked at the hand-derived index/allowed set and never
    finishes, and the probe's valid string did finish -- a failed
    run with plausible retained outputs must not satisfy the gate.
    """

    schema, return_code, solver_success, _truth = _record_fields(run)
    control = read_outlines_constraint(control_values_path)
    probe = read_outlines_constraint(probe_values_path)
    blocked_index, blocked_char, blocked_allowed = _fsm_blocked(control.fsm)
    blocked_at_anchor = (
        control.mode == "control-antenna"
        and blocked_index == CONTROL_BLOCKED_INDEX
        and blocked_char == CONTROL_BLOCKED_CHAR
        and blocked_allowed == CONTROL_ALLOWED_CHARS
    )
    not_finished = control.fsm.get("control_finished") is False
    probe_finished = probe.fsm.get("valid_finished") is True
    return OutlinesControlAssessment(
        record_schema=schema,
        control_blocked_at_anchor=blocked_at_anchor,
        control_not_finished=not_finished,
        probe_valid_finished=probe_finished,
        blocked_index=blocked_index,
        return_code=return_code,
        solver_success=solver_success,
        control_detected=(
            blocked_at_anchor
            and not_finished
            and probe_finished
            and solver_success
            and return_code == 0
        ),
    )


# --- discovery ---------------------------------------------------------------


def _prefix_from_outlines_smoke(launcher: Path) -> Path | None:
    """Prefix of an ``outlines-smoke`` launcher (``<prefix>/bin/outlines-smoke``)."""

    try:
        resolved = launcher.resolve(strict=False)
    except (OSError, RuntimeError):
        return None
    if resolved.name != OUTLINES_SMOKE_LAUNCHER or resolved.parent.name != "bin":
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
        if resolved.name == OUTLINES_SMOKE_LAUNCHER:
            prefix = _prefix_from_outlines_smoke(resolved)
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


def _locate_outlines(explicit: str | None = None) -> Path | None:
    """Locate the isolated Outlines prefix without executing a workload.

    Order: an explicit path, ``TEXTLAYOUT_OUTLINES`` (prefix
    directory, ``outlines-smoke`` launcher, venv ``python``, or a
    ``PATH`` name), ``outlines-smoke`` on ``PATH``, then the
    repository ``.tools`` tree and every ``$HOME/.cache/textlayout-*``
    directory.
    """

    for value in (
        explicit,
        os.environ.get(OUTLINES_ENV_VAR) if explicit is None else None,
    ):
        prefix = _locate_prefix_from_value(value)
        if prefix is not None:
            return prefix
        if value:
            return None
    resolved = shutil.which(OUTLINES_SMOKE_LAUNCHER)
    if resolved:
        prefix = _prefix_from_outlines_smoke(Path(resolved))
        if prefix is not None:
            return prefix
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for candidate in sorted(root.glob(f"bin/{OUTLINES_SMOKE_LAUNCHER}")):
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    prefix = _prefix_from_outlines_smoke(candidate)
                    if prefix is not None:
                        return prefix
            except OSError:
                continue
    return None


def discover_outlines(explicit: str | None = None) -> str | None:
    """Return the discovered isolated Outlines install prefix, or None.

    Discovery never installs, downloads, or executes a solver workload.
    """

    try:
        prefix = _locate_outlines(explicit)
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


def _current_interpreter_has_outlines() -> bool:
    """True when ``outlines`` is importable in the running interpreter.

    A module-level helper so tests can neutralize the in-process
    fallback without patching ``importlib`` globally. ``find_spec``
    never executes the package ``__init__``.
    """

    return importlib.util.find_spec("outlines") is not None


def outlines_python(explicit: str | None = None) -> str | None:
    """Path of the venv python that can run the upstream probe, or None."""

    prefix = _locate_outlines(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return str(python)
    if _current_interpreter_has_outlines():
        return sys.executable
    return None


def outlines_version(explicit: str | None = None) -> str | None:
    """Version string of the discovered Outlines install, or None."""

    prefix = _locate_outlines(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return _venv_package_version(python, "outlines")
    if _current_interpreter_has_outlines():
        try:
            import importlib.metadata

            return importlib.metadata.version("outlines")
        except Exception:
            return None
    return None


def outlines_available(explicit: str | None = None) -> bool:
    """True only when the pinned Outlines 1.3.3 install is discoverable."""

    if outlines_python(explicit) is None:
        return False
    return outlines_version(explicit) == OUTLINES_VERSION


# --- adapter -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OutlinesAdapter:
    """Fixed-probe Outlines adapter satisfying ``SolverAdapter``."""

    name: str = "outlines"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_outlines(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return outlines_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed constraint-probe inputs; no solve is run here.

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
                solver="outlines",
                readiness_level=0,
                reason=f"Outlines probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="outlines",
                readiness_level=0,
                reason=f"Outlines probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / inputs.input_record
        payload.write_text(json.dumps(_input_payload(inputs), indent=2) + "\n", encoding="utf-8")
        driver = out / inputs.driver_script
        driver.write_text(_driver_source(), encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="outlines",
            readiness_level=2,
            reason="Outlines constraint probe inputs prepared; no solve run.",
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
        """Run the pinned upstream Outlines probe and read back its verdicts."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="outlines",
                readiness_level=prepared.readiness_level,
                reason="Prepared Outlines run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            raw_input = json.loads(Path(artifacts["input"]).read_bytes())
            inputs = OutlinesInput.model_validate(raw_input)
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="outlines",
                readiness_level=prepared.readiness_level,
                reason=f"Outlines probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="outlines",
                readiness_level=prepared.readiness_level,
                reason="Outlines 1.3.3 is not installed; returning SKIPPED_SOLVER_ABSENT.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            python = outlines_python(executable)
            if python is None:
                raise ValueError("Outlines 1.3.3 python disappeared after availability check")
            command = [python, inputs.driver_script, inputs.input_record]
            execution = run_subprocess(
                command,
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="outlines",
            )
            if execution.returncode != 0:
                raise ValueError(
                    f"Outlines probe run failed with return code {execution.returncode}"
                )
            run_path = out / inputs.run_record
            values_path = out / inputs.values_file
            record = json.loads(run_path.read_bytes())
            assessment = assess_outlines_run(record, values_path)
            all_pass = assessment.all_gates_pass
            require_artifact(run_path, "Outlines run record")
            require_artifact(values_path, "Outlines constraint values")
            require_artifact(execution.stdout_path, "Outlines stdout")
            require_artifact(execution.stderr_path, "Outlines stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="outlines",
                readiness_level=prepared.readiness_level,
                reason=f"Outlines probe run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # The mean-frequency comparison stays in extracted_quantities;
        # the result-level comparison is withheld on a rejected run so
        # a passing mean cannot mint physics_verified when another
        # gate (version, verdicts, FSM) failed.
        mean_comparison = target_comparison(
            assessment.mean_frequency_ghz,
            MEAN_FREQUENCY_GHZ,
            GATE_MAX_ABS_MEAN_ERROR_GHZ / MEAN_FREQUENCY_GHZ * 100.0,
            "mean accepted frequency_ghz vs exact 5.1875 GHz",
        )
        quantities: dict[str, Any] = {
            "outlines_mismatches": assessment.outlines_mismatches,
            "stdlib_regex_mismatches": assessment.stdlib_regex_mismatches,
            "manual_schema_mismatches": assessment.manual_schema_mismatches,
            "accepted_count": assessment.accepted_count,
            "mean_frequency_ghz": assessment.mean_frequency_ghz,
            "mean_abs_error_ghz": assessment.mean_abs_error_ghz,
            "fsm_valid_finished": assessment.fsm_valid_finished,
            "fsm_blocked_index": assessment.fsm_blocked_index,
            "fsm_blocked_allowed": list(assessment.fsm_blocked_allowed),
            "fsm_ok": assessment.fsm_ok,
            "model_ok": assessment.model_ok,
            "version_ok": assessment.version_ok,
            "mean_comparison": mean_comparison,
            "all_gates_pass": all_pass,
            "outlines_version": record["outlines_version"],
            "outlines_tag_commit": OUTLINES_TAG_COMMIT,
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
            solver="outlines",
            readiness_level=4 if all_pass else 3,
            reason=(
                "Outlines 1.3.3 JsonSchema constraint and FSM guide agree "
                "with the predeclared candidate table, the stdlib regex "
                "re-check, and the hand-written schema check; mean "
                "accepted frequency is exactly 5.1875 GHz."
                if all_pass
                else "Outlines 1.3.3 probe executed; the version/model/verdict/FSM gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=(
                target_comparison(
                    assessment.mean_frequency_ghz,
                    MEAN_FREQUENCY_GHZ,
                    GATE_MAX_ABS_MEAN_ERROR_GHZ / MEAN_FREQUENCY_GHZ * 100.0,
                    "mean accepted frequency_ghz",
                )
                if all_pass
                else None
            ),
            warnings=(
                "Fixed layout-DSL constraint probe only; no language "
                "model, backend, grammar, or generation-quality claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"Outlines {record['outlines_version']}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> OutlinesRunAssessment:
        """Read an ``outlines_run.json`` and its constraint values, judging gates."""

        path = Path(output)
        directory = path if path.is_dir() else path.parent
        run_path = directory / RUN_RECORD
        try:
            record = json.loads(run_path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"Outlines run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("Outlines run record is not a JSON object")
        return assess_outlines_run(record, directory / VALUES_FILE)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        """Build the shared-contract record for the mean accepted frequency.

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
            quantity="mean frequency_ghz of schema-accepted layout-DSL candidates",
            target_value=MEAN_FREQUENCY_GHZ,
            target_unit="GHz",
            extracted_value=(float(extracted) if isinstance(extracted, (int, float)) else None),
            extracted_unit="GHz",
            analytical_value=MEAN_FREQUENCY_GHZ,
            analytical_model=(
                "the four predeclared accepted candidates carry "
                "5.5, 4.25, 6.0 and 5.0 GHz (exact binary fractions), "
                "so their mean is exactly 5.1875 GHz; acceptance is "
                "judged by the Outlines JsonSchema constraint and "
                "cross-checked with stdlib re and a hand-written "
                "schema validation"
            ),
            error_percent=error_pct,
            tolerance_percent=GATE_MAX_ABS_MEAN_ERROR_GHZ / MEAN_FREQUENCY_GHZ * 100.0,
            status=status,
            solver=result.solver_version or "Outlines 1.3.3",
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
            parser="textlayout.solvers.outlines_adapter.OutlinesAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        The mean gate is recomputed here from the extracted
        ``mean_frequency_ghz`` against the exact anchor; supplied
        comparison flags are never trusted on their own.
        """

        if result.solver != "outlines" or result.status != "executed":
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

        The claim is explicit: the Outlines 1.3.3 JsonSchema
        constraint and outlines_core FSM guide reproduce the
        predeclared accept/reject table for the layout-DSL fragment
        schema, with the exact 5.1875 GHz mean anchor. No language
        model or generation claim is implied.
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
            "solver": "outlines",
            "required_outlines_version": OUTLINES_VERSION,
            "source_pin": OUTLINES_TAG_COMMIT,
            "source_main_commit": OUTLINES_MAIN_COMMIT,
            "wheel_sha256": OUTLINES_WHEEL_SHA256,
            "quantity": "mean frequency_ghz of schema-accepted layout-DSL candidates",
            "gates": {
                "max_abs_mean_error_ghz": GATE_MAX_ABS_MEAN_ERROR_GHZ,
                "candidate_mismatches": 0,
                "fsm_blocked_index": CONTROL_BLOCKED_INDEX,
            },
            "status": status.value,
            "parser": "textlayout.solvers.outlines_adapter.OutlinesAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "ACCEPTED_FREQUENCIES_GHZ",
    "CANDIDATES",
    "CONTROL_ALLOWED_CHARS",
    "CONTROL_BLOCKED_CHAR",
    "CONTROL_BLOCKED_INDEX",
    "CONTROL_RUN_RECORD",
    "CONTROL_TEXT",
    "CONTROL_VALUES_FILE",
    "DRIVER_SCRIPT",
    "EVIDENCE_SCHEMA",
    "GATE_MAX_ABS_MEAN_ERROR_GHZ",
    "INPUT_RECORD",
    "INPUT_SCHEMA",
    "MEAN_FREQUENCY_GHZ",
    "OUTLINES_ENV_VAR",
    "OUTLINES_LICENSE",
    "OUTLINES_MAIN_COMMIT",
    "OUTLINES_SMOKE_LAUNCHER",
    "OUTLINES_TAG",
    "OUTLINES_TAG_COMMIT",
    "OUTLINES_VERSION",
    "OUTLINES_WHEEL",
    "OUTLINES_WHEEL_SHA256",
    "OUTLINES_WHEEL_SIZE_BYTES",
    "OUTLINES_WHEEL_URL",
    "RUN_RECORD",
    "RUN_SCHEMA",
    "SCHEMA",
    "VALID_TEXT",
    "VALUES_FILE",
    "VALUES_SCHEMA",
    "OutlinesAdapter",
    "OutlinesConstraintValues",
    "OutlinesControlAssessment",
    "OutlinesInput",
    "OutlinesRunAssessment",
    "assess_outlines_control_run",
    "assess_outlines_run",
    "default_input",
    "discover_outlines",
    "manual_schema_valid",
    "outlines_available",
    "outlines_python",
    "outlines_version",
    "read_outlines_constraint",
]
