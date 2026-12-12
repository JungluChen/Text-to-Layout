"""Outlines typed adapter: absent-tool honesty, constraint execution, anchors.

The deterministic tests run without Outlines installed: they exercise
the missing-install path, the strict run-record assessment against
the hand-predeclared candidate table, the adapter run path behind a
stub venv ``python`` that writes canonical constraint values, and the
probe spec. The stub is a POSIX script, so stub-execution tests skip
on Windows. The live test runs the adapter against the real pinned
Outlines 1.3.3 isolated install; it runs only with
TEXTLAYOUT_OUTLINES_LIVE=1 and skips (never fails) when absent. No
language model or API key is involved anywhere.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import TypedDict

import pytest

from textlayout.integrations import load_targets
from textlayout.integrations.inventory import (
    FOUND,
    MISSING,
    load_probe_specs,
    probe_target,
)
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult
from textlayout.solvers import outlines_adapter
from textlayout.solvers.outlines_adapter import (
    CANDIDATES,
    CONTROL_TEXT,
    MEAN_FREQUENCY_GHZ,
    OUTLINES_ENV_VAR,
    OUTLINES_VERSION,
    SCHEMA,
    VALID_TEXT,
    OutlinesAdapter,
    OutlinesInput,
    assess_outlines_control_run,
    assess_outlines_run,
    default_input,
    manual_schema_valid,
    read_outlines_constraint,
)

ROOT = Path(__file__).resolve().parents[2]

# The regex outlines_core 0.2.14 compiles from SCHEMA (measured in the
# retained evidence run); the stub replays it so the stdlib-re
# cross-check in assess_outlines_run is exercised deterministically.
CANONICAL_REGEX = (
    r'\{[ ]?"component"[ ]?:[ ]?("resonator"|"qubit")[ ]?,'
    r'[ ]?"frequency_ghz"[ ]?:[ ]?((-)?(0|[1-9][0-9]*))'
    r"(\.[0-9]+)?([eE][+-][0-9]+)?[ ]?\}"
)


def _canonical_values_payload(mode: str = "probe") -> dict:
    return {
        "schema": "textlayout.outlines-constraint.v1",
        "mode": mode,
        "regex": CANONICAL_REGEX,
        "candidates": [
            {"name": name, "text": text, "outlines_matches": accept}
            for name, text, accept, _valid in CANDIDATES
        ],
        "fsm": {
            "initial_state": 256,
            "final_states": [3776],
            "transitions_count": 64,
            "valid_text": VALID_TEXT,
            "valid_walk_ok": True,
            "valid_finished": True,
            "valid_final_state": 3776,
            "allowed_after_valid": [],
            "control_text": CONTROL_TEXT,
            "control_blocked": {"index": 15, "char": "a", "allowed_chars": ["q", "r"]},
            "control_finished": False,
        },
    }


def _canonical_run_record(mode: str = "probe", version: str = OUTLINES_VERSION) -> dict:
    return {
        "schema": "textlayout.outlines-run.v1",
        "mode": mode,
        "engine": "Outlines JsonSchema constraint + outlines_core FSM guide",
        "outlines_version": version,
        "outlines_core_version": "0.2.14",
        "truth": {
            "schema": SCHEMA,
            "valid_text": VALID_TEXT,
            "control_text": CONTROL_TEXT,
            "mean_frequency_ghz": MEAN_FREQUENCY_GHZ,
        },
        "values": {"file": "outlines_constraint.json", "bytes": 1, "sha256": "0" * 64},
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": 0.5,
            "match_runtime_seconds": 0.01,
            "fsm_runtime_seconds": 0.01,
        },
    }


def _neutralize_outlines_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(OUTLINES_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(outlines_adapter, "tool_cache_roots", lambda: [tmp_path])
    monkeypatch.setattr(outlines_adapter, "_current_interpreter_has_outlines", lambda: False)


def _stub_install(
    tmp_path: Path,
    *,
    values_payload: dict | None = None,
    version: str | None = None,
    failing: bool = False,
) -> Path:
    """A fake isolated install whose venv python writes canonical values."""

    prefix = tmp_path / "prefix"
    venv_bin = prefix / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    (prefix / "bin").mkdir()
    values = _canonical_values_payload() if values_payload is None else values_payload
    control = _canonical_values_payload(mode="control-antenna")
    record = _canonical_run_record(version=OUTLINES_VERSION if version is None else version)
    control_record = _canonical_run_record(mode="control-antenna")
    script = (
        f"#!{sys.executable}\n"
        '"""Stub Outlines venv python for adapter tests (never a real run)."""\n'
        "import json\n"
        "import sys\n"
        f"VALUES = {values!r}\n"
        f"CONTROL = {control!r}\n"
        f"RECORD = {record!r}\n"
        f"CONTROL_RECORD = {control_record!r}\n"
        "def _write(values, record, values_name, record_name):\n"
        "    with open(values_name, 'w', encoding='utf-8') as handle:\n"
        "        json.dump(values, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "    with open(record_name, 'w', encoding='utf-8') as handle:\n"
        "        json.dump(record, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "if __name__ == '__main__':\n"
        "    args = sys.argv[1:]\n"
        "    if args and args[0] == '-c':\n"
        f"        print('{OUTLINES_VERSION if version is None else version}')\n"
        "        raise SystemExit(0)\n"
        f"    if {failing!r}:\n"
        "        print('stub outlines: simulated failure', file=sys.stderr)\n"
        "        raise SystemExit(3)\n"
        "    if 'control-antenna' in args:\n"
        "        _write(CONTROL, CONTROL_RECORD, 'outlines_control_constraint.json',"
        " 'outlines_control_run.json')\n"
        "    else:\n"
        "        _write(VALUES, RECORD, 'outlines_constraint.json', 'outlines_run.json')\n"
        "    print('outlines probe: 4/10 candidates accepted')\n"
        "    raise SystemExit(0)\n"
    )
    stub_python = venv_bin / "python"
    stub_python.write_text(script, encoding="utf-8")
    stub_python.chmod(stub_python.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    launcher = prefix / "bin" / "outlines-smoke"
    launcher.write_text("#!/bin/sh\necho outlines 1.3.3\n", encoding="utf-8")
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return prefix


class _SpecKwargs(TypedDict):
    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="OutlinesProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- probe registration -------------------------------------------------------


def test_probe_spec_for_outlines_is_a_module_plus_launcher_probe() -> None:
    spec = load_probe_specs()[79]
    assert spec.modules == ("outlines",)
    assert spec.executables == ("outlines-smoke",)
    assert spec.env_var == OUTLINES_ENV_VAR
    assert spec.kind == "python+executable"
    assert spec.note is not None and "1.3.3" in spec.note


def test_manifest_install_verifies_universal_wheel() -> None:
    manifest = json.loads(
        (ROOT / "docs/integrations/plugins/079-outlines.json").read_text(encoding="utf-8")
    )
    command = manifest["install"]["command"]
    assert "outlines-1.3.3-py3-none-any.whl" in command
    assert "0e185dd5a0cfeb62e0268018972d3c22bb9b7d43db3dc1f39f3b754175a82c54" in command
    assert manifest["install"]["integrity"]["wheel_sha256"] == (
        "0e185dd5a0cfeb62e0268018972d3c22bb9b7d43db3dc1f39f3b754175a82c54"
    )
    assert manifest["license"] == "Apache-2.0"
    assert manifest["probe"]["modules"] == ["outlines"]


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_outlines_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 79)
    probe = probe_target(target, load_probe_specs()[79], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "python+executable"


@pytest.mark.skipif(os.name == "nt", reason="stub Outlines venv python is a POSIX script")
def test_probe_reports_found_with_stub_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_outlines_discovery(tmp_path, monkeypatch)
    prefix = _stub_install(tmp_path)
    monkeypatch.setenv(OUTLINES_ENV_VAR, str(prefix))
    target = next(t for t in load_targets() if t.id == 79)
    probe = probe_target(target, load_probe_specs()[79], roots=[tmp_path])
    assert probe.status == FOUND


# --- discovery ----------------------------------------------------------------


@pytest.mark.skipif(os.name == "nt", reason="stub Outlines venv python is a POSIX script")
def test_discover_accepts_prefix_launcher_and_venv_python(tmp_path: Path) -> None:
    prefix = _stub_install(tmp_path)
    adapter = OutlinesAdapter()
    assert adapter.discover(str(prefix)) == str(prefix)
    assert adapter.discover(str(prefix / "bin" / "outlines-smoke")) == str(prefix)
    assert adapter.discover(str(prefix / "venv" / "bin" / "python")) == str(prefix)
    assert adapter.available(str(prefix)) is True


def test_discover_rejects_unrecognized_executable_without_recursing(tmp_path: Path) -> None:
    other = tmp_path / "not-outlines"
    other.write_text("#!/bin/sh\n", encoding="utf-8")
    other.chmod(0o755)
    assert OutlinesAdapter().discover(str(other)) is None


@pytest.mark.skipif(os.name == "nt", reason="stub Outlines venv python is a POSIX script")
def test_discover_returns_absolute_prefix_for_relative_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prefix = _stub_install(tmp_path)
    monkeypatch.chdir(tmp_path)
    discovered = OutlinesAdapter().discover("prefix")
    assert discovered == str(prefix)
    assert Path(discovered).is_absolute()


# --- anchors ------------------------------------------------------------------


def test_candidate_table_anchors_are_hand_derived() -> None:
    accepted = [text for _n, text, accept, _v in CANDIDATES if accept]
    frequencies = [json.loads(text)["frequency_ghz"] for text in accepted]
    assert frequencies == [5.5, 4.25, 6.0, 5.0]
    assert sum(frequencies) / len(frequencies) == MEAN_FREQUENCY_GHZ == 5.1875
    # The enum value starts at index 15; only q/r may appear there.
    assert CONTROL_TEXT[15] == "a"
    assert CONTROL_TEXT[:15] == '{"component": "'


def test_manual_schema_valid_distinguishes_reordered_keys() -> None:
    for _name, text, _accept, schema_valid in CANDIDATES:
        assert manual_schema_valid(text) is schema_valid
    assert manual_schema_valid('{"component": "qubit", "frequency_ghz": true}') is False
    assert manual_schema_valid("not json") is False


def test_default_input_is_the_predeclared_case() -> None:
    inputs = default_input()
    assert inputs.schema_ == SCHEMA
    assert inputs.valid_text == VALID_TEXT
    assert inputs.control_text == CONTROL_TEXT
    with pytest.raises(ValueError):
        OutlinesInput(mean_frequency_ghz=5.0)


def test_driver_source_is_self_contained() -> None:
    source = outlines_adapter._driver_source()
    assert "import textlayout" not in source
    assert "from textlayout" not in source
    assert "from outlines.types import JsonSchema" in source
    assert "Guide" in source and "Index" in source


def test_repo_code_never_imports_outlines() -> None:
    """No repository module imports outlines at module level.

    The adapter's driver *string* imports it, but that string only
    ever runs under the isolated venv python; an AST walk of real
    import statements (not text lines) is the honest check.
    """

    import ast

    offenders = []
    for path in (ROOT / "src" / "textlayout").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            if any(name == "outlines" or name.startswith("outlines.") for name in names):
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert offenders == []


# --- assessment ---------------------------------------------------------------


def _write_values(tmp_path: Path, payload: dict, name: str = "outlines_constraint.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def test_assessment_accepts_canonical_run(tmp_path: Path) -> None:
    values_path = _write_values(tmp_path, _canonical_values_payload())
    assessment = assess_outlines_run(_canonical_run_record(), values_path)
    assert assessment.all_gates_pass is True
    assert assessment.outlines_mismatches == 0
    assert assessment.stdlib_regex_mismatches == 0
    assert assessment.manual_schema_mismatches == 0
    assert assessment.accepted_count == 4
    assert assessment.mean_frequency_ghz == 5.1875
    assert assessment.mean_abs_error_ghz == 0.0
    assert assessment.fsm_blocked_index == 15
    assert assessment.fsm_blocked_allowed == ("q", "r")


def test_assessment_rejects_flipped_verdict(tmp_path: Path) -> None:
    payload = _canonical_values_payload()
    payload["candidates"][4]["outlines_matches"] = True  # antenna accepted: wrong
    assessment = assess_outlines_run(_canonical_run_record(), _write_values(tmp_path, payload))
    assert assessment.outlines_mismatches == 1
    assert assessment.all_gates_pass is False


def test_assessment_rejects_wrong_regex(tmp_path: Path) -> None:
    payload = _canonical_values_payload()
    payload["regex"] = r".*"  # accepts everything: stdlib re-check must catch it
    assessment = assess_outlines_run(_canonical_run_record(), _write_values(tmp_path, payload))
    assert assessment.stdlib_regex_mismatches == 6
    assert assessment.all_gates_pass is False


def test_assessment_rejects_unblocked_control(tmp_path: Path) -> None:
    payload = _canonical_values_payload()
    payload["fsm"]["control_blocked"] = None
    payload["fsm"]["control_finished"] = True
    assessment = assess_outlines_run(_canonical_run_record(), _write_values(tmp_path, payload))
    assert assessment.fsm_ok is False
    assert assessment.all_gates_pass is False


def test_assessment_rejects_wrong_version_and_failed_run(tmp_path: Path) -> None:
    values_path = _write_values(tmp_path, _canonical_values_payload())
    wrong = assess_outlines_run(_canonical_run_record(version="1.3.2"), values_path)
    assert wrong.version_ok is False and wrong.all_gates_pass is False
    record = _canonical_run_record()
    record["results"]["return_code"] = 3
    record["results"]["solver_success"] = False
    failed = assess_outlines_run(record, values_path)
    assert failed.all_gates_pass is False


def test_values_validation_rejects_tampered_candidate_text(tmp_path: Path) -> None:
    payload = _canonical_values_payload()
    payload["candidates"][0]["text"] = '{"component": "resonator", "frequency_ghz": 9.9}'
    with pytest.raises(ValueError):
        read_outlines_constraint(_write_values(tmp_path, payload))


def test_control_assessment_requires_successful_run(tmp_path: Path) -> None:
    probe_path = _write_values(tmp_path, _canonical_values_payload())
    control_path = _write_values(
        tmp_path,
        _canonical_values_payload(mode="control-antenna"),
        name="outlines_control_constraint.json",
    )
    ok = assess_outlines_control_run(
        _canonical_run_record(mode="control-antenna"), control_path, probe_path
    )
    assert ok.control_detected is True
    record = _canonical_run_record(mode="control-antenna")
    record["results"]["solver_success"] = False
    record["results"]["return_code"] = 1
    bad = assess_outlines_control_run(record, control_path, probe_path)
    assert bad.control_detected is False


# --- adapter execution --------------------------------------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = OutlinesAdapter()
    assert adapter.name == "outlines"
    for method in (
        "discover",
        "available",
        "prepare",
        "execute",
        "run",
        "parse",
        "verify",
        "to_evidence",
    ):
        assert callable(getattr(adapter, method))


def test_absent_install_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_outlines_discovery(tmp_path, monkeypatch)
    adapter = OutlinesAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SKIPPED_SOLVER_ABSENT"


def test_prepare_refuses_existing_directory(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    result = OutlinesAdapter().prepare(**_spec_kwargs(), output_dir=out)
    assert result.status == "failed"


def test_execute_without_output_directory_is_failed() -> None:
    prepared = SimulationResult(status="prepared", solver="outlines", readiness_level=2, reason="x")
    assert OutlinesAdapter().execute(prepared).status == "failed"


@pytest.mark.skipif(os.name == "nt", reason="stub Outlines venv python is a POSIX script")
def test_stub_execute_passes_gates_and_verifies(tmp_path: Path) -> None:
    prefix = _stub_install(tmp_path)
    adapter = OutlinesAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    result = adapter.execute(prepared, executable=str(prefix))
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["mean_frequency_ghz"] == 5.1875
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity_evidence"]["error_percent"] == 0.0
    assessment = adapter.parse(Path(result.output_dir))
    assert assessment.all_gates_pass is True


@pytest.mark.skipif(os.name == "nt", reason="stub Outlines venv python is a POSIX script")
def test_stub_execute_gate_failure_withholds_comparison(tmp_path: Path) -> None:
    payload = _canonical_values_payload()
    payload["candidates"][0]["outlines_matches"] = False
    prefix = _stub_install(tmp_path, values_payload=payload)
    adapter = OutlinesAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    result = adapter.execute(prepared, executable=str(prefix))
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


@pytest.mark.skipif(os.name == "nt", reason="stub Outlines venv python is a POSIX script")
def test_stub_execute_process_failure_is_failed(tmp_path: Path) -> None:
    prefix = _stub_install(tmp_path, failing=True)
    adapter = OutlinesAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    result = adapter.execute(prepared, executable=str(prefix))
    assert result.status == "failed"


@pytest.mark.skipif(os.name == "nt", reason="stub Outlines venv python is a POSIX script")
def test_stub_control_run_is_detected(tmp_path: Path) -> None:
    prefix = _stub_install(tmp_path)
    adapter = OutlinesAdapter()
    out = tmp_path / "out"
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=out)
    result = adapter.execute(prepared, executable=str(prefix))
    assert result.status == "executed"
    python = outlines_adapter.outlines_python(str(prefix))
    assert python is not None
    subprocess.run(
        [python, "run_outlines_probe.py", "outlines_smoke_input.json", "control-antenna"],
        cwd=out,
        check=True,
        capture_output=True,
        text=True,
    )
    control = assess_outlines_control_run(
        json.loads((out / "outlines_control_run.json").read_text(encoding="utf-8")),
        out / "outlines_control_constraint.json",
        out / "outlines_constraint.json",
    )
    assert control.control_detected is True


# --- live ---------------------------------------------------------------------


def test_live_outlines_probe(tmp_path: Path) -> None:
    if os.environ.get("TEXTLAYOUT_OUTLINES_LIVE") != "1":
        pytest.skip("set TEXTLAYOUT_OUTLINES_LIVE=1 to run the real Outlines probe")
    adapter = OutlinesAdapter()
    if not adapter.available():
        pytest.skip("no pinned Outlines 1.3.3 install present")
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["mean_abs_error_ghz"] == 0.0
    assert adapter.verify(result) is True
