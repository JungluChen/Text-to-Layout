"""DSPy typed adapter: absent-tool honesty, signature execution, anchors.

The deterministic tests run without DSPy installed: they exercise
the missing-install path, the strict run-record assessment against
the hand-predeclared case table, the adapter run path behind a stub
venv ``python`` that writes canonical predictions, and the probe
spec. The stub is a POSIX script, so stub-execution tests skip on
Windows. The live test runs the adapter against the real pinned
DSPy 3.5.0 isolated install; it runs only with
TEXTLAYOUT_DSPY_LIVE=1 and skips (never fails) when absent. No
language model or API key is involved anywhere (DummyLM canned
answers only).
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
from textlayout.solvers import dspy_adapter
from textlayout.solvers.dspy_adapter import (
    CASES,
    CONTROL_ANSWERS,
    DSPY_ENV_VAR,
    DSPY_VERSION,
    MEAN_FREQUENCY_GHZ,
    PROBE_ANSWERS,
    DspyAdapter,
    DspyInput,
    assess_dspy_control_run,
    assess_dspy_run,
    default_input,
    read_dspy_predictions,
)

ROOT = Path(__file__).resolve().parents[2]


def _canonical_values_payload(mode: str = "probe") -> dict:
    if mode == "probe":
        predictions = [
            {
                "name": name,
                "description": description,
                "component": component,
                "frequency_ghz": frequency,
                "frequency_type": "float",
                "score": 1.0,
            }
            for name, description, component, frequency in CASES
        ]
        score = 100.0
    else:
        predictions = [
            {
                "name": name,
                "description": description,
                "component": "antenna",
                "frequency_ghz": 9.0,
                "frequency_type": "float",
                "score": 0.0,
            }
            for name, description, _component, _frequency in CASES
        ]
        score = 0.0
    return {
        "schema": "textlayout.dspy-predictions.v1",
        "mode": mode,
        "input_fields": ["description"],
        "output_fields": ["component", "frequency_ghz"],
        "predictions": predictions,
        "evaluate_score": score,
    }


def _canonical_run_record(mode: str = "probe", version: str = DSPY_VERSION) -> dict:
    return {
        "schema": "textlayout.dspy-run.v1",
        "mode": mode,
        "engine": "DSPy Signature + Predict + Evaluate over DummyLM",
        "dspy_version": version,
        "truth": {
            "cases": [
                {
                    "name": name,
                    "description": description,
                    "component": component,
                    "frequency_ghz": frequency,
                }
                for name, description, component, frequency in CASES
            ],
            "mean_frequency_ghz": MEAN_FREQUENCY_GHZ,
            "expected_score": 100.0,
        },
        "values": {"file": "dspy_predictions.json", "bytes": 1, "sha256": "0" * 64},
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": 0.5,
            "evaluate_runtime_seconds": 0.01,
        },
    }


def _neutralize_dspy_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(DSPY_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(dspy_adapter, "tool_cache_roots", lambda: [tmp_path])
    monkeypatch.setattr(dspy_adapter, "_current_interpreter_has_dspy", lambda: False)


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
    record = _canonical_run_record(version=DSPY_VERSION if version is None else version)
    control_record = _canonical_run_record(mode="control-antenna")
    script = (
        f"#!{sys.executable}\n"
        '"""Stub DSPy venv python for adapter tests (never a real run)."""\n'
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
        f"        print('{DSPY_VERSION if version is None else version}')\n"
        "        raise SystemExit(0)\n"
        f"    if {failing!r}:\n"
        "        print('stub dspy: simulated failure', file=sys.stderr)\n"
        "        raise SystemExit(3)\n"
        "    if 'control-antenna' in args:\n"
        "        _write(CONTROL, CONTROL_RECORD, 'dspy_control_predictions.json',"
        " 'dspy_control_run.json')\n"
        "    else:\n"
        "        _write(VALUES, RECORD, 'dspy_predictions.json', 'dspy_run.json')\n"
        "    print('dspy probe: evaluate_score=100.0')\n"
        "    raise SystemExit(0)\n"
    )
    stub_python = venv_bin / "python"
    stub_python.write_text(script, encoding="utf-8")
    stub_python.chmod(stub_python.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    launcher = prefix / "bin" / "dspy-smoke"
    launcher.write_text("#!/bin/sh\necho dspy 3.5.0\n", encoding="utf-8")
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return prefix


class _SpecKwargs(TypedDict):
    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="DspyProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- probe registration -------------------------------------------------------


def test_probe_spec_for_dspy_is_a_module_plus_launcher_probe() -> None:
    spec = load_probe_specs()[80]
    assert spec.modules == ("dspy",)
    assert spec.executables == ("dspy-smoke",)
    assert spec.env_var == DSPY_ENV_VAR
    assert spec.kind == "python+executable"
    assert spec.note is not None and "3.5.0" in spec.note


def test_manifest_install_verifies_universal_wheel() -> None:
    manifest = json.loads(
        (ROOT / "docs/integrations/plugins/080-dspy.json").read_text(encoding="utf-8")
    )
    command = manifest["install"]["command"]
    assert "dspy-3.5.0-py3-none-any.whl" in command
    assert "4e7b7eb62058b614f8debcbd907aa4252b539fccd555b077068b050141ab6fdd" in command
    assert manifest["install"]["integrity"]["wheel_sha256"] == (
        "4e7b7eb62058b614f8debcbd907aa4252b539fccd555b077068b050141ab6fdd"
    )
    assert manifest["license"] == "MIT"
    assert manifest["probe"]["modules"] == ["dspy"]


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_dspy_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 80)
    probe = probe_target(target, load_probe_specs()[80], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "python+executable"


@pytest.mark.skipif(os.name == "nt", reason="stub DSPy venv python is a POSIX script")
def test_probe_reports_found_with_stub_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_dspy_discovery(tmp_path, monkeypatch)
    prefix = _stub_install(tmp_path)
    monkeypatch.setenv(DSPY_ENV_VAR, str(prefix))
    target = next(t for t in load_targets() if t.id == 80)
    probe = probe_target(target, load_probe_specs()[80], roots=[tmp_path])
    assert probe.status == FOUND


# --- discovery ----------------------------------------------------------------


@pytest.mark.skipif(os.name == "nt", reason="stub DSPy venv python is a POSIX script")
def test_discover_accepts_prefix_launcher_and_venv_python(tmp_path: Path) -> None:
    prefix = _stub_install(tmp_path)
    adapter = DspyAdapter()
    assert adapter.discover(str(prefix)) == str(prefix)
    assert adapter.discover(str(prefix / "bin" / "dspy-smoke")) == str(prefix)
    assert adapter.discover(str(prefix / "venv" / "bin" / "python")) == str(prefix)
    assert adapter.available(str(prefix)) is True


def test_discover_rejects_unrecognized_executable_without_recursing(tmp_path: Path) -> None:
    other = tmp_path / "not-dspy"
    other.write_text("#!/bin/sh\n", encoding="utf-8")
    other.chmod(0o755)
    assert DspyAdapter().discover(str(other)) is None


@pytest.mark.skipif(os.name == "nt", reason="stub DSPy venv python is a POSIX script")
def test_discover_returns_absolute_prefix_for_relative_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prefix = _stub_install(tmp_path)
    monkeypatch.chdir(tmp_path)
    discovered = DspyAdapter().discover("prefix")
    assert discovered == str(prefix)
    assert Path(discovered).is_absolute()


# --- anchors ------------------------------------------------------------------


def test_case_table_anchors_are_hand_derived() -> None:
    frequencies = [frequency for _n, _d, _c, frequency in CASES]
    assert frequencies == [5.25, 4.75, 6.5, 5.0]
    assert sum(frequencies) / len(frequencies) == MEAN_FREQUENCY_GHZ == 5.375
    assert [answer["component"] for answer in PROBE_ANSWERS] == [
        component for _n, _d, component, _f in CASES
    ]
    assert all(answer["component"] == "antenna" for answer in CONTROL_ANSWERS)


def test_default_input_is_the_predeclared_case() -> None:
    inputs = default_input()
    assert inputs.mean_frequency_ghz == MEAN_FREQUENCY_GHZ
    assert inputs.expected_score == 100.0
    with pytest.raises(ValueError):
        DspyInput(mean_frequency_ghz=5.0)
    with pytest.raises(ValueError):
        DspyInput(expected_score=99.0)


def test_driver_source_is_self_contained() -> None:
    source = dspy_adapter._driver_source()
    assert "import textlayout" not in source
    assert "from textlayout" not in source
    assert "from dspy.utils.dummies import DummyLM" in source
    assert "dspy.Evaluate" in source and "dspy.Predict" in source


def test_repo_code_never_imports_dspy() -> None:
    """No repository module imports dspy at module level.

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
            if any(name == "dspy" or name.startswith("dspy.") for name in names):
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert offenders == []


# --- assessment ---------------------------------------------------------------


def _write_values(tmp_path: Path, payload: dict, name: str = "dspy_predictions.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def test_assessment_accepts_canonical_run(tmp_path: Path) -> None:
    values_path = _write_values(tmp_path, _canonical_values_payload())
    assessment = assess_dspy_run(_canonical_run_record(), values_path)
    assert assessment.all_gates_pass is True
    assert assessment.mismatches == 0
    assert assessment.evaluate_score == 100.0
    assert assessment.recomputed_score == 100.0
    assert assessment.mean_frequency_ghz == 5.375
    assert assessment.mean_abs_error_ghz == 0.0
    assert assessment.signature_fields_ok is True
    assert assessment.typed_parse_ok is True


def test_assessment_rejects_wrong_prediction(tmp_path: Path) -> None:
    payload = _canonical_values_payload()
    payload["predictions"][0]["component"] = "antenna"
    assessment = assess_dspy_run(_canonical_run_record(), _write_values(tmp_path, payload))
    assert assessment.mismatches == 1
    assert assessment.recomputed_score == 75.0
    assert assessment.all_gates_pass is False


def test_assessment_rejects_inflated_evaluate_score(tmp_path: Path) -> None:
    payload = _canonical_values_payload()
    payload["predictions"][0]["component"] = "antenna"
    payload["predictions"][0]["score"] = 0.0
    # Retained score still claims 100.0; the recomputation must catch it.
    assessment = assess_dspy_run(_canonical_run_record(), _write_values(tmp_path, payload))
    assert assessment.evaluate_score == 100.0
    assert assessment.recomputed_score == 75.0
    assert assessment.score_ok is False
    assert assessment.all_gates_pass is False


def test_assessment_rejects_untyped_frequency(tmp_path: Path) -> None:
    payload = _canonical_values_payload()
    payload["predictions"][0]["frequency_type"] = "str"
    assessment = assess_dspy_run(_canonical_run_record(), _write_values(tmp_path, payload))
    assert assessment.typed_parse_ok is False
    assert assessment.all_gates_pass is False


def test_assessment_rejects_wrong_version_and_failed_run(tmp_path: Path) -> None:
    values_path = _write_values(tmp_path, _canonical_values_payload())
    wrong = assess_dspy_run(_canonical_run_record(version="3.4.1"), values_path)
    assert wrong.version_ok is False and wrong.all_gates_pass is False
    record = _canonical_run_record()
    record["results"]["return_code"] = 3
    record["results"]["solver_success"] = False
    failed = assess_dspy_run(record, values_path)
    assert failed.all_gates_pass is False


def test_values_validation_rejects_tampered_description(tmp_path: Path) -> None:
    payload = _canonical_values_payload()
    payload["predictions"][0]["description"] = "A different description entirely."
    with pytest.raises(ValueError):
        read_dspy_predictions(_write_values(tmp_path, payload))


def test_control_assessment_requires_successful_run(tmp_path: Path) -> None:
    probe_path = _write_values(tmp_path, _canonical_values_payload())
    control_path = _write_values(
        tmp_path,
        _canonical_values_payload(mode="control-antenna"),
        name="dspy_control_predictions.json",
    )
    ok = assess_dspy_control_run(
        _canonical_run_record(mode="control-antenna"), control_path, probe_path
    )
    assert ok.control_detected is True
    assert ok.evaluate_score == 0.0
    assert ok.mismatches == 4
    record = _canonical_run_record(mode="control-antenna")
    record["results"]["solver_success"] = False
    record["results"]["return_code"] = 1
    bad = assess_dspy_control_run(record, control_path, probe_path)
    assert bad.control_detected is False


def test_control_assessment_rejects_rubber_stamped_control(tmp_path: Path) -> None:
    probe_path = _write_values(tmp_path, _canonical_values_payload())
    # Control values that (wrongly) contain the right answers.
    control_path = _write_values(
        tmp_path,
        _canonical_values_payload(mode="probe"),
        name="dspy_control_predictions.json",
    )
    assessment = assess_dspy_control_run(
        _canonical_run_record(mode="control-antenna"), control_path, probe_path
    )
    assert assessment.control_detected is False


# --- adapter execution --------------------------------------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = DspyAdapter()
    assert adapter.name == "dspy"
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
    _neutralize_dspy_discovery(tmp_path, monkeypatch)
    adapter = DspyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SKIPPED_SOLVER_ABSENT"


def test_prepare_refuses_existing_directory(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    result = DspyAdapter().prepare(**_spec_kwargs(), output_dir=out)
    assert result.status == "failed"


def test_execute_without_output_directory_is_failed() -> None:
    prepared = SimulationResult(status="prepared", solver="dspy", readiness_level=2, reason="x")
    assert DspyAdapter().execute(prepared).status == "failed"


@pytest.mark.skipif(os.name == "nt", reason="stub DSPy venv python is a POSIX script")
def test_stub_execute_passes_gates_and_verifies(tmp_path: Path) -> None:
    prefix = _stub_install(tmp_path)
    adapter = DspyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    result = adapter.execute(prepared, executable=str(prefix))
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["mean_frequency_ghz"] == 5.375
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity_evidence"]["error_percent"] == 0.0
    assessment = adapter.parse(Path(result.output_dir))
    assert assessment.all_gates_pass is True


@pytest.mark.skipif(os.name == "nt", reason="stub DSPy venv python is a POSIX script")
def test_stub_execute_gate_failure_withholds_comparison(tmp_path: Path) -> None:
    payload = _canonical_values_payload()
    payload["predictions"][0]["component"] = "antenna"
    prefix = _stub_install(tmp_path, values_payload=payload)
    adapter = DspyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    result = adapter.execute(prepared, executable=str(prefix))
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


@pytest.mark.skipif(os.name == "nt", reason="stub DSPy venv python is a POSIX script")
def test_stub_execute_process_failure_is_failed(tmp_path: Path) -> None:
    prefix = _stub_install(tmp_path, failing=True)
    adapter = DspyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    result = adapter.execute(prepared, executable=str(prefix))
    assert result.status == "failed"


@pytest.mark.skipif(os.name == "nt", reason="stub DSPy venv python is a POSIX script")
def test_stub_control_run_is_detected(tmp_path: Path) -> None:
    prefix = _stub_install(tmp_path)
    adapter = DspyAdapter()
    out = tmp_path / "out"
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=out)
    result = adapter.execute(prepared, executable=str(prefix))
    assert result.status == "executed"
    python = dspy_adapter.dspy_python(str(prefix))
    assert python is not None
    subprocess.run(
        [python, "run_dspy_probe.py", "dspy_smoke_input.json", "control-antenna"],
        cwd=out,
        check=True,
        capture_output=True,
        text=True,
    )
    control = assess_dspy_control_run(
        json.loads((out / "dspy_control_run.json").read_text(encoding="utf-8")),
        out / "dspy_control_predictions.json",
        out / "dspy_predictions.json",
    )
    assert control.control_detected is True


# --- live ---------------------------------------------------------------------


def test_live_dspy_probe(tmp_path: Path) -> None:
    if os.environ.get("TEXTLAYOUT_DSPY_LIVE") != "1":
        pytest.skip("set TEXTLAYOUT_DSPY_LIVE=1 to run the real DSPy probe")
    adapter = DspyAdapter()
    if not adapter.available():
        pytest.skip("no pinned DSPy 3.5.0 install present")
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["mean_abs_error_ghz"] == 0.0
    assert result.extracted_quantities["evaluate_score"] == 100.0
    assert adapter.verify(result) is True
