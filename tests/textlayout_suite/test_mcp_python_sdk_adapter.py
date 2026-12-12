"""MCP Python SDK typed adapter: absent-tool honesty, tool call, reference.

The deterministic tests run without the pinned SDK installed: they
exercise the missing-install path, the strict run-record assessment,
the adapter's run path behind a stub venv ``python`` that writes a
canned ``mcp_run.json`` for the canonical RC low-pass tool call, and
the probe spec. The stub is a POSIX script, so the stub-execution
tests skip on Windows. The live test runs the adapter against the
real pinned mcp 2.3.0 isolated install; it runs only with
TEXTLAYOUT_MCP_PYTHON_SDK_LIVE=1 and skips (never fails) when the
install is absent.

Note the repository core dependency is mcp 1.27.2, so the ``mcp``
module is importable in the test environment even without the pinned
isolated install; the hermetic tests neutralize the adapter's
in-process fallback and the doctor probe's module lookup explicitly.
"""

from __future__ import annotations

import ast
import copy
import dataclasses
import json
import math
import os
import stat
import sys
from pathlib import Path
from typing import Any, TypedDict

import pytest

from textlayout.integrations import inventory, load_targets
from textlayout.integrations.inventory import (
    FOUND,
    MISSING,
    load_probe_specs,
    probe_target,
)
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers import mcp_python_sdk_adapter
from textlayout.solvers.mcp_python_sdk_adapter import (
    C_F,
    FC_HZ,
    GATE_MAX_REL_FC_ERROR,
    MAGNITUDE_AT_FC,
    MCP_ENV_VAR,
    MCP_MAIN_COMMIT,
    MCP_TAG_COMMIT,
    MCP_VERSION,
    MCP_WHEEL_SHA256,
    PHASE_AT_FC_RAD,
    PROTOCOL_VERSION,
    R_OHM,
    McpInput,
    McpPythonSdkAdapter,
    assess_mcp_control_run,
    assess_mcp_run,
    default_input,
    mcp_available,
    rc_corner_frequency,
    rc_magnitude,
    rc_phase_rad,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_DIR = ROOT / "docs/progress/evidence/2026-12-12-032804"
RETAINED_RUN = RETAINED_DIR / "mcp_run.json"
RETAINED_CONTROL = RETAINED_DIR / "mcp_control_run.json"


def _canonical_run_record(
    *,
    truth_r: float = R_OHM,
    magnitude: float | None = None,
    drop_output_field: bool = False,
) -> dict[str, Any]:
    """A run record matching the canonical probe (stub or retained)."""

    fc = FC_HZ
    mag_fc = rc_magnitude(fc, fc) if magnitude is None else magnitude
    output_properties: dict[str, Any] = {
        "fc_hz": {"title": "Fc Hz", "type": "number"},
        "magnitude": {"title": "Magnitude", "type": "number"},
        "phase_rad": {"title": "Phase Rad", "type": "number"},
    }
    if drop_output_field:
        del output_properties["phase_rad"]
    calls = []
    for label, f_hz in (("at_fc", fc), ("at_10fc", 10.0 * fc)):
        structured = {
            "fc_hz": fc,
            "magnitude": mag_fc if label == "at_fc" else rc_magnitude(f_hz, fc),
            "phase_rad": rc_phase_rad(f_hz, fc),
        }
        calls.append(
            {
                "label": label,
                "arguments": {"r_ohm": R_OHM, "c_f": C_F, "f_hz": f_hz},
                "is_error": False,
                "structured_content": structured,
                "text_content": json.dumps(structured, indent=2),
            }
        )
    return {
        "schema": "textlayout.mcp-run.v1",
        "mode": "probe",
        "engine": "stub mcp",
        "mcp_version": MCP_VERSION,
        "protocol_version": PROTOCOL_VERSION,
        "server_name": "textlayout-rc-probe",
        "server_version": "",
        "truth": {
            "r_ohm": truth_r,
            "c_f": C_F,
            "fc_hz": fc,
            "tool_name": "rc_lowpass",
            "server_name": "textlayout-rc-probe",
            "protocol_version": PROTOCOL_VERSION,
        },
        "tools": [
            {
                "name": "rc_lowpass",
                "description": "Series RC low-pass: fc, |H(f)|, phase(f).",
                "input_schema": {
                    "properties": {
                        "r_ohm": {"title": "R Ohm", "type": "number"},
                        "c_f": {"title": "C F", "type": "number"},
                        "f_hz": {"title": "F Hz", "type": "number"},
                    },
                    "required": ["r_ohm", "c_f", "f_hz"],
                    "title": "rc_lowpassArguments",
                    "type": "object",
                },
                "output_schema": {
                    "properties": output_properties,
                    "required": ["fc_hz", "magnitude", "phase_rad"],
                    "title": "RcResult",
                    "type": "object",
                },
            }
        ],
        "calls": calls,
        "results": {"return_code": 0, "solver_success": True, "runtime_seconds": 0.02},
        "gates": {
            "max_rel_fc_error": GATE_MAX_REL_FC_ERROR,
            "max_abs_magnitude_error": 1e-12,
            "max_abs_phase_error": 1e-12,
        },
    }


def _canonical_control_record(*, is_error: bool = True) -> dict[str, Any]:
    record = _canonical_run_record()
    record["mode"] = "control-invalid-argument"
    record["calls"] = [
        {
            "label": "control_invalid",
            "arguments": {"r_ohm": "not-a-number", "c_f": C_F, "f_hz": FC_HZ},
            "is_error": is_error,
            "structured_content": None,
            "text_content": (
                "Error executing tool rc_lowpass: 1 validation error for "
                "rc_lowpassArguments\nr_ohm\n  Input should be a valid number"
                if is_error
                else '{"fc_hz": 15915.494309189537}'
            ),
        }
    ]
    return record


def _neutralize_mcp_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient MCP discovery surface for hermetic tests."""

    monkeypatch.delenv(MCP_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(mcp_python_sdk_adapter, "_current_interpreter_has_mcp", lambda: False)


def _write_stub_install(
    tmp_path: Path,
    *,
    failing: bool = False,
    truth_r: float | None = None,
    magnitude: float | None = None,
) -> Path:
    """Write a stub isolated MCP SDK install under ``tmp_path/prefix``."""

    prefix = tmp_path / "prefix"
    venv_bin = prefix / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    (prefix / "bin").mkdir()
    record = _canonical_run_record(
        truth_r=R_OHM if truth_r is None else truth_r, magnitude=magnitude
    )
    control = _canonical_control_record()
    script = (
        f"#!{sys.executable}\n"
        '"""Stub MCP venv python for adapter tests (never a real call)."""\n'
        "import json\n"
        "import sys\n"
        "\n"
        f"RECORD = {record!r}\n"
        f"CONTROL = {control!r}\n"
        "\n"
        "if __name__ == '__main__':\n"
        "    args = sys.argv[1:]\n"
        "    if args and args[0] == '-c':\n"
        f"        print('{MCP_VERSION}')\n"
        "        raise SystemExit(0)\n"
        f"    if {failing!r}:\n"
        "        print('stub mcp: simulated failure', file=sys.stderr)\n"
        "        raise SystemExit(3)\n"
        "    if 'control-invalid-argument' in args:\n"
        "        name, payload = 'mcp_control_run.json', CONTROL\n"
        "    else:\n"
        "        name, payload = 'mcp_run.json', RECORD\n"
        "    with open(name, 'w', encoding='utf-8') as handle:\n"
        "        json.dump(payload, handle, indent=2, sort_keys=True)\n"
        "        handle.write('\\n')\n"
        "    print('mcp probe: protocol 2025-11-25 fc = 15915.494309189537 Hz')\n"
        "    raise SystemExit(0)\n"
    )
    stub_python = venv_bin / "python"
    stub_python.write_text(script, encoding="utf-8")
    stub_python.chmod(stub_python.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    launcher = prefix / "bin" / "mcp-python-sdk-smoke"
    launcher.write_text(
        "#!/bin/sh\n"
        f"exec {stub_python} -c "
        '"import importlib.metadata; '
        "print(importlib.metadata.version('mcp'))\"\n",
        encoding="utf-8",
    )
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return prefix


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``McpPythonSdkAdapter.prepare``."""

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="McpProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Probe registration -------------------------------------------------------


def test_probe_spec_for_mcp_is_a_module_plus_launcher_probe() -> None:
    spec = load_probe_specs()[88]
    assert spec.modules == ("mcp",)
    assert spec.executables == ("mcp-python-sdk-smoke",)
    assert spec.env_var == MCP_ENV_VAR
    assert spec.kind == "python+executable"
    assert spec.note is not None and "1.27.2" in spec.note


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mcp_discovery(tmp_path, monkeypatch)
    # The core dependency makes `mcp` importable in the test env; the
    # pinned-install probe must still report MISSING without the
    # isolated launcher, so neutralize the module lookup explicitly.
    monkeypatch.setattr(inventory, "_probe_modules", lambda modules, *, import_modules, env_var=None: None)
    target = next(t for t in load_targets() if t.id == 88)
    probe = probe_target(target, load_probe_specs()[88], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "python+executable"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_stub_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mcp_discovery(tmp_path, monkeypatch)
    monkeypatch.setattr(inventory, "_probe_modules", lambda modules, *, import_modules, env_var=None: None)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(MCP_ENV_VAR, str(prefix / "bin" / "mcp-python-sdk-smoke"))
    target = next(t for t in load_targets() if t.id == 88)
    probe = probe_target(target, load_probe_specs()[88], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None
    assert probe.path.replace("\\", "/").endswith("bin/mcp-python-sdk-smoke")


def test_probe_found_after_real_install() -> None:
    """With the pinned install present the doctor reports FOUND."""

    if not mcp_available():
        pytest.skip("pinned MCP SDK 2.3.0 install not present")
    target = next(t for t in load_targets() if t.id == 88)
    probe = probe_target(target, load_probe_specs()[88])
    assert probe.status == FOUND
    assert probe.path is not None


# --- Adapter shape and absent-install honesty ---------------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = McpPythonSdkAdapter()
    assert adapter.name == "mcp-python-sdk"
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


def test_repo_adapter_never_imports_mcp() -> None:
    """Only the generated driver/server, running under the isolated venv
    python, touch the upstream package. The check walks the adapter's
    AST imports, so the embedded driver/server string literals (which
    do import ``mcp``) are not mistaken for repository imports."""

    adapter_path = Path(mcp_python_sdk_adapter.__file__)
    tree = ast.parse(adapter_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(not alias.name.startswith("mcp") for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith("mcp")


def test_absent_install_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mcp_discovery(tmp_path, monkeypatch)
    adapter = McpPythonSdkAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SKIPPED_SOLVER_ABSENT"


def test_prepare_refuses_existing_directory(tmp_path: Path) -> None:
    adapter = McpPythonSdkAdapter()
    (tmp_path / "out").mkdir()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    assert prepared.status == "failed"


def test_execute_without_output_directory_is_failed() -> None:
    adapter = McpPythonSdkAdapter()
    result = adapter.execute(
        SimulationResult(
            status="prepared", solver="mcp-python-sdk", readiness_level=2, reason="test"
        )
    )
    assert result.status == "failed"


def test_explicit_missing_install_does_not_fall_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A named-but-absent install must not silently use another SDK."""

    _neutralize_mcp_discovery(tmp_path, monkeypatch)
    monkeypatch.setattr(mcp_python_sdk_adapter, "_current_interpreter_has_mcp", lambda: True)
    assert mcp_python_sdk_adapter.mcp_python(str(tmp_path / "nope")) is None
    assert mcp_available(str(tmp_path / "nope")) is False


# --- Analytic reference and input model ---------------------------------------


def test_analytic_rc_values_match_first_principles() -> None:
    assert rc_corner_frequency(R_OHM, C_F) == FC_HZ
    assert abs(rc_magnitude(FC_HZ, FC_HZ) - 1.0 / math.sqrt(2.0)) <= 1.1e-16
    assert rc_phase_rad(FC_HZ, FC_HZ) == -math.pi / 4.0
    assert abs(rc_magnitude(10.0 * FC_HZ, FC_HZ) - 1.0 / math.sqrt(101.0)) <= 1.1e-16
    assert MAGNITUDE_AT_FC == 1.0 / math.sqrt(2.0)
    assert PHASE_AT_FC_RAD == -math.pi / 4.0


def test_default_input_is_the_predeclared_case() -> None:
    inputs = default_input()
    assert inputs.mcp_version == MCP_VERSION
    assert inputs.mcp_tag_commit == MCP_TAG_COMMIT
    assert inputs.mcp_main_commit == MCP_MAIN_COMMIT
    assert inputs.wheel_sha256 == MCP_WHEEL_SHA256
    assert inputs.protocol_version == PROTOCOL_VERSION
    assert inputs.r_ohm == R_OHM and inputs.c_f == C_F and inputs.fc_hz == FC_HZ


def test_input_rejects_inconsistent_fc() -> None:
    with pytest.raises(ValueError, match="inconsistent"):
        McpInput(fc_hz=FC_HZ * 2.0)


def test_driver_and_server_sources_are_self_contained() -> None:
    driver = mcp_python_sdk_adapter._driver_source()
    server = mcp_python_sdk_adapter._server_source()
    assert "ClientSession" in driver and "stdio_client" in driver
    assert "MCPServer" in server and "rc_lowpass" in server
    assert "import textlayout" not in driver and "from textlayout" not in driver
    assert "import textlayout" not in server and "from textlayout" not in server


# --- Run-record assessment -----------------------------------------------------


def test_assessment_accepts_canonical_run() -> None:
    assessment = assess_mcp_run(_canonical_run_record())
    assert assessment.all_gates_pass is True
    assert assessment.fc_hz == FC_HZ
    assert assessment.fc_rel_error == 0.0
    assert assessment.magnitude_error == 0.0
    assert assessment.phase_error == 0.0
    assert assessment.tool_schema_ok is True
    assert assessment.text_matches_structured is True
    assert assessment.protocol_version == PROTOCOL_VERSION


def test_assessment_rejects_tampered_magnitude() -> None:
    assessment = assess_mcp_run(_canonical_run_record(magnitude=0.5))
    assert assessment.all_gates_pass is False
    assert assessment.magnitude_error > 0.2


def test_assessment_rejects_tampered_truth() -> None:
    assessment = assess_mcp_run(_canonical_run_record(truth_r=2000.0))
    assert assessment.all_gates_pass is False


def test_assessment_rejects_schema_drift() -> None:
    assessment = assess_mcp_run(_canonical_run_record(drop_output_field=True))
    assert assessment.tool_schema_ok is False
    assert assessment.all_gates_pass is False


def test_assessment_rejects_text_mismatch() -> None:
    record = _canonical_run_record()
    record["calls"][0]["text_content"] = '{"fc_hz": 1.0}'
    assessment = assess_mcp_run(record)
    assert assessment.text_matches_structured is False
    assert assessment.all_gates_pass is False


def test_assessment_rejects_missing_fields() -> None:
    with pytest.raises(ValueError, match="missing required fields"):
        assess_mcp_run({"schema": "textlayout.mcp-run.v1"})


def test_control_assessment_detects_invalid_argument() -> None:
    assessment = assess_mcp_control_run(_canonical_control_record())
    assert assessment.control_detected is True
    assert assessment.call_is_error is True


def test_control_assessment_rejects_accepted_invalid_argument() -> None:
    assessment = assess_mcp_control_run(_canonical_control_record(is_error=False))
    assert assessment.control_detected is False


# --- Stub execution path -------------------------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="stub install is a POSIX script")
def test_stub_mcp_execute_path_passes_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _neutralize_mcp_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(MCP_ENV_VAR, str(prefix))
    adapter = McpPythonSdkAdapter()
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 4
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["fc_hz"] == FC_HZ
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity_evidence"]["error_percent"] == 0.0
    parsed = adapter.parse(tmp_path / "out")
    assert parsed.all_gates_pass is True


@pytest.mark.skipif(sys.platform == "win32", reason="stub install is a POSIX script")
def test_stub_mcp_gate_failure_is_not_physics_verified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """fc in tolerance but magnitude wrong: no verified claim may mint."""

    _neutralize_mcp_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path, magnitude=0.5)
    monkeypatch.setenv(MCP_ENV_VAR, str(prefix))
    adapter = McpPythonSdkAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 3
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


@pytest.mark.skipif(sys.platform == "win32", reason="stub install is a POSIX script")
def test_stub_mcp_failing_run_is_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _neutralize_mcp_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path, failing=True)
    monkeypatch.setenv(MCP_ENV_VAR, str(prefix))
    adapter = McpPythonSdkAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert adapter.verify(result) is False


@pytest.mark.skipif(sys.platform == "win32", reason="stub install is a POSIX script")
def test_stub_mcp_tampered_truth_fails_gate_not_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mcp_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path, truth_r=2000.0)
    monkeypatch.setenv(MCP_ENV_VAR, str(prefix))
    adapter = McpPythonSdkAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert adapter.verify(result) is False


# --- verify() honesty -----------------------------------------------------------


def _verified_shaped_result(tmp_path: Path, **overrides: Any) -> SimulationResult:
    run = tmp_path / "mcp_run.json"
    run.write_text("{}\n", encoding="utf-8")
    quantities: dict[str, Any] = {
        "fc_hz": FC_HZ,
        "magnitude_at_fc": rc_magnitude(FC_HZ, FC_HZ),
        "phase_at_fc_rad": PHASE_AT_FC_RAD,
        "magnitude_at_10fc": rc_magnitude(10.0 * FC_HZ, FC_HZ),
        "phase_at_10fc_rad": rc_phase_rad(10.0 * FC_HZ, FC_HZ),
        "magnitude_10fc_error": 0.0,
        "phase_10fc_error": 0.0,
        "tool_schema_ok": True,
        "text_matches_structured": True,
        "protocol_version": PROTOCOL_VERSION,
        "fc_comparison": target_comparison(FC_HZ, FC_HZ, 1e-10, "fc"),
        "all_gates_pass": True,
    }
    quantities.update(overrides.pop("extracted_quantities", {}))
    return SimulationResult(
        status="executed",
        solver="mcp-python-sdk",
        readiness_level=4,
        reason="verified-shaped test result",
        output_dir=tmp_path,
        artifacts={"run": str(run), "stdout": str(run), "stderr": str(run)},
        extracted_quantities=quantities,
        target_comparison=target_comparison(FC_HZ, FC_HZ, 1e-10, "fc"),
        solver_version=f"MCP Python SDK {MCP_VERSION}",
        **overrides,
    )


def test_verify_rejects_fabricated_pass_without_backing_evidence(tmp_path: Path) -> None:
    adapter = McpPythonSdkAdapter()
    result = SimulationResult(
        status="executed",
        solver="mcp-python-sdk",
        readiness_level=4,
        reason="fabricated",
        extracted_quantities={"all_gates_pass": True},
    )
    assert adapter.verify(result) is False


def test_verify_rejects_pass_without_retained_outputs(tmp_path: Path) -> None:
    adapter = McpPythonSdkAdapter()
    result = _verified_shaped_result(tmp_path)
    result = dataclasses.replace(result, artifacts={})
    assert adapter.verify(result) is False


def test_verify_recomputes_gates_instead_of_trusting_flags(tmp_path: Path) -> None:
    adapter = McpPythonSdkAdapter()
    assert adapter.verify(_verified_shaped_result(tmp_path)) is True
    bad_fc = _verified_shaped_result(tmp_path, extracted_quantities={"fc_hz": FC_HZ * 1.1})
    assert adapter.verify(bad_fc) is False
    bad_mag = _verified_shaped_result(tmp_path, extracted_quantities={"magnitude_at_fc": 0.5})
    assert adapter.verify(bad_mag) is False
    bad_phase = _verified_shaped_result(tmp_path, extracted_quantities={"phase_at_fc_rad": -0.1})
    assert adapter.verify(bad_phase) is False
    bad_schema = _verified_shaped_result(tmp_path, extracted_quantities={"tool_schema_ok": False})
    assert adapter.verify(bad_schema) is False


# --- Retained evidence ----------------------------------------------------------


def test_retained_evidence_assesses_clean() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    assessment = assess_mcp_run(record)
    assert assessment.all_gates_pass is True
    assert assessment.fc_hz == FC_HZ
    assert assessment.fc_rel_error == 0.0
    assert record["mcp_version"] == MCP_VERSION
    assert record["protocol_version"] == PROTOCOL_VERSION


def test_retained_control_run_detects_fault() -> None:
    record = json.loads(RETAINED_CONTROL.read_bytes())
    assessment = assess_mcp_control_run(record)
    assert assessment.control_detected is True


def test_retained_record_is_not_mutated_by_assessment() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    snapshot = copy.deepcopy(record)
    assess_mcp_run(record)
    assert record == snapshot


# --- Live execution -------------------------------------------------------------


def test_live_mcp_execute_path_passes_gate(tmp_path: Path) -> None:
    if os.environ.get("TEXTLAYOUT_MCP_PYTHON_SDK_LIVE") != "1":
        pytest.skip("set TEXTLAYOUT_MCP_PYTHON_SDK_LIVE=1 for the live probe")
    if not mcp_available():
        pytest.skip("pinned MCP SDK 2.3.0 install not present")
    adapter = McpPythonSdkAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    result = adapter.execute(prepared, timeout_seconds=300)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True
