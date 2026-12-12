"""Stable Baselines3 typed adapter: absent-tool honesty, execution, reference.

Deterministic tests run without Stable Baselines3 installed: missing-install
path, strict record assessment, adapter run path behind a stub venv
``python`` writing the analytic values plus the run record, analytic
truth, values validation, and the probe spec. The stub is POSIX, so
stub-execution tests skip on Windows. The live test runs the real
pinned Stable Baselines3 2.9.2 isolated install only with
TEXTLAYOUT_STABLE_BASELINES3_LIVE=1 and skips when absent.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from pathlib import Path
from typing import TypedDict

import pytest

from textlayout.integrations import load_targets
from textlayout.integrations.inventory import FOUND, MISSING, load_probe_specs, probe_target
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult
from textlayout.solvers import stable_baselines3_adapter
from textlayout.solvers.stable_baselines3_adapter import (
    CONTROL_MODE,
    EXPECTED_TRUTH,
    GATE_MAX_ABS_ERROR,
    STABLE_BASELINES3_ENV_VAR,
    STABLE_BASELINES3_VERSION,
    StableBaselines3Adapter,
    StableBaselines3Input,
    analytic_values,
    assess_stable_baselines3_control_run,
    assess_stable_baselines3_run,
    default_input,
    read_stable_baselines3_values,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_DIR = ROOT / "docs/progress/evidence/2026-12-12-040741"
RETAINED_RUN = RETAINED_DIR / "stable_baselines3_run.json"
RETAINED_VALUES = RETAINED_DIR / "stable_baselines3_values.json"
RETAINED_CONTROL = RETAINED_DIR / "stable_baselines3_control_run.json"
RETAINED_CONTROL_VALUES = RETAINED_DIR / "stable_baselines3_control_values.json"


def _values_payload(mode: str = "probe", values: dict[str, float] | None = None) -> dict:
    return {
        "schema": "textlayout.stable-baselines3-values.v1",
        "mode": mode,
        "values": analytic_values(mode) if values is None else values,
    }


def _run_record(
    mode: str, values_name: str, payload: dict, *, version: str = STABLE_BASELINES3_VERSION
) -> dict:
    blob = (json.dumps(payload, indent=2) + "\n").encode()
    return {
        "schema": "textlayout.stable-baselines3-run.v1",
        "mode": mode,
        "engine": "stub",
        "stable_baselines3_version": version,
        "truth": EXPECTED_TRUTH,
        "values": {
            "file": values_name,
            "bytes": len(blob),
            "sha256": hashlib.sha256(blob).hexdigest(),
        },
        "results": {"return_code": 0, "solver_success": True, "runtime_seconds": 1.0},
        "gates": {"max_abs_error": GATE_MAX_ABS_ERROR},
    }


def _write_values(
    tmp_path: Path, mode: str = "probe", values: dict[str, float] | None = None
) -> Path:
    name = (
        "stable_baselines3_values.json"
        if mode == "probe"
        else "stable_baselines3_control_values.json"
    )
    path = tmp_path / name
    # write_bytes: text mode would translate to CRLF on Windows and
    # break the SHA-256 record the assessment verifies.
    path.write_bytes((json.dumps(_values_payload(mode, values), indent=2) + "\n").encode())
    return path


class _SpecKwargs(TypedDict):
    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="StableBaselines3Probe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _neutralize(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(STABLE_BASELINES3_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(
        stable_baselines3_adapter, "_current_interpreter_has_stable_baselines3", lambda: False
    )


def _write_stub_install(tmp_path: Path, *, failing: bool = False, tamper: bool = False) -> Path:
    prefix = tmp_path / "prefix"
    venv_bin = prefix / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    (prefix / "bin").mkdir()
    probe_values = analytic_values("probe")
    if tamper:
        probe_values = dict(probe_values)
        key = sorted(probe_values)[0]
        probe_values[key] = probe_values[key] + 1.0
    script = (
        f"#!{sys.executable}\n"
        '"""Stub venv python for adapter tests (never a real solve)."""\n'
        "import hashlib, json, sys\n"
        f"PROBE = {_values_payload('probe', probe_values)!r}\n"
        f"CONTROL = {_values_payload(CONTROL_MODE)!r}\n"
        f"TRUTH = {EXPECTED_TRUTH!r}\n"
        "def write(mode, payload, values_name, record_name):\n"
        "    blob = (json.dumps(payload, indent=2) + chr(10)).encode()\n"
        "    open(values_name, 'wb').write(blob)\n"
        "    record = {'schema': 'textlayout.stable-baselines3-run.v1', 'mode': mode,"
        " 'engine': 'stub', 'stable_baselines3_version': '2.9.2', 'truth': TRUTH,"
        " 'values': {'file': values_name, 'bytes': len(blob),"
        " 'sha256': hashlib.sha256(blob).hexdigest()},"
        " 'results': {'return_code': 0, 'solver_success': True, 'runtime_seconds': 1.0},"
        " 'gates': {'max_abs_error': GATE_MAX_ABS_ERROR_PLACEHOLDER}}\n"
        "    open(record_name, 'w').write(json.dumps(record, indent=2) + chr(10))\n"
        "args = sys.argv[1:]\n"
        "if args and args[0] == '-c':\n"
        "    print('2.9.2'); raise SystemExit(0)\n"
        f"if {failing!r}:\n"
        "    print('stub failure', file=sys.stderr); raise SystemExit(3)\n"
        f"if {CONTROL_MODE!r} in args:\n"
        f"    write({CONTROL_MODE!r}, CONTROL,"
        " 'stable_baselines3_control_values.json', 'stable_baselines3_control_run.json')\n"
        "else:\n"
        "    write('probe', PROBE, 'stable_baselines3_values.json', 'stable_baselines3_run.json')\n"
        "print('stub probe')\n"
    ).replace("GATE_MAX_ABS_ERROR_PLACEHOLDER", repr(GATE_MAX_ABS_ERROR))
    stub_python = venv_bin / "python"
    stub_python.write_text(script, encoding="utf-8")
    stub_python.chmod(stub_python.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    launcher = prefix / "bin" / "stable-baselines3-smoke"
    launcher.write_text(
        "#!/bin/sh\n"
        f"exec {stub_python} -c "
        "'\"import importlib.metadata; "
        "print(importlib.metadata.version('stable-baselines3'))\\\"\\n",
        encoding="utf-8",
    )
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return prefix


def test_probe_spec_is_module_plus_launcher() -> None:
    spec = load_probe_specs()[78]
    assert spec.modules == ("stable_baselines3",)
    assert spec.executables == ("stable-baselines3-smoke",)
    assert spec.env_var == STABLE_BASELINES3_ENV_VAR
    assert spec.kind == "python+executable"
    assert spec.note is not None and "2.9.2" in spec.note


def test_manifest_pins_wheel_and_python() -> None:
    manifest = json.loads(
        (ROOT / "docs/integrations/plugins/078-stable-baselines3.json").read_text(encoding="utf-8")
    )
    command = manifest["install"]["command"]
    assert "stable_baselines3-2.9.2-py3-none-any.whl" in command
    assert "0b7db1789bea31d43b3e9be4f88abf639549b587f2bf2a2461ee9d3d77c68e96" in command
    assert (
        manifest["install"]["integrity"]["wheel_sha256"]
        == "0b7db1789bea31d43b3e9be4f88abf639549b587f2bf2a2461ee9d3d77c68e96"
    )
    assert manifest["probe"] == {
        "env_var": STABLE_BASELINES3_ENV_VAR,
        "executables": ["stable-baselines3-smoke"],
        "modules": ["stable_baselines3"],
    }


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 78)
    probe = probe_target(target, load_probe_specs()[78], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "python+executable"


@pytest.mark.skipif(os.name == "nt", reason="stub venv python is a POSIX script")
def test_probe_reports_found_with_stub_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(STABLE_BASELINES3_ENV_VAR, str(prefix))
    target = next(t for t in load_targets() if t.id == 78)
    probe = probe_target(target, load_probe_specs()[78], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.detail.replace("\\", "/").endswith("bin/stable-baselines3-smoke")


@pytest.mark.skipif(os.name == "nt", reason="stub venv python is a POSIX script")
def test_discover_accepts_venv_python_and_rejects_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    discover = stable_baselines3_adapter.discover_stable_baselines3
    assert discover(explicit=str(prefix / "venv" / "bin" / "python")) == str(prefix)
    other = prefix / "venv" / "bin" / "activate"
    other.write_text("#!/bin/sh\n", encoding="utf-8")
    other.chmod(other.stat().st_mode | stat.S_IXUSR)
    assert discover(explicit=str(other)) is None
    monkeypatch.chdir(tmp_path)
    found = discover(explicit="prefix/venv/bin/python")
    assert found == str(prefix) and Path(found).is_absolute()


def test_adapter_shape_and_no_repo_import() -> None:
    import ast

    adapter = StableBaselines3Adapter()
    assert adapter.name == "stable_baselines3"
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
    tree = ast.parse(
        (ROOT / "src/textlayout/solvers/stable_baselines3_adapter.py").read_text(encoding="utf-8")
    )
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(not a.name.startswith("stable_baselines3") for a in node.names)
        if isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith("stable_baselines3")
    assert "import stable_baselines3" in stable_baselines3_adapter._driver_source()


def test_absent_install_is_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _neutralize(tmp_path, monkeypatch)
    adapter = StableBaselines3Adapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["quantity_evidence"] is None


def test_prepare_refuses_existing_and_execute_needs_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize(tmp_path, monkeypatch)
    out = tmp_path / "run"
    out.mkdir()
    assert StableBaselines3Adapter().prepare(**_spec_kwargs(), output_dir=out).status == "failed"
    bare = SimulationResult(
        status="prepared", solver="stable_baselines3", readiness_level=2, reason="stub"
    )
    result = StableBaselines3Adapter().execute(bare)
    assert result.status == "failed" and "no output directory" in result.reason


def test_input_is_fixed_case() -> None:
    assert default_input().truth == EXPECTED_TRUTH
    with pytest.raises(ValueError):
        StableBaselines3Input(truth={"tampered": True})
    with pytest.raises(ValueError):
        StableBaselines3Input(gate_max_abs_error=1.0)


def test_values_validation_rejects_bad_payloads(tmp_path: Path) -> None:
    path = _write_values(tmp_path)
    assert read_stable_baselines3_values(path).mode == "probe"
    payload = _values_payload()
    payload["values"] = dict(payload["values"])
    del payload["values"][sorted(payload["values"])[0]]
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="wrong value keys"):
        read_stable_baselines3_values(path)
    payload = _values_payload()
    payload["mode"] = "nope"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="unknown mode"):
        read_stable_baselines3_values(path)
    payload = _values_payload()
    payload["values"] = {k: True for k in payload["values"]}
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="bad value"):
        read_stable_baselines3_values(path)


def test_assessment_accepts_canonical_and_rejects_tamper(tmp_path: Path) -> None:
    path = _write_values(tmp_path)
    record = _run_record("probe", path.name, _values_payload())
    assessment = assess_stable_baselines3_run(record, path)
    assert assessment.all_gates_pass and assessment.max_abs_error == 0.0
    bad = _run_record("probe", path.name, _values_payload(), version="0.0.0")
    assert assess_stable_baselines3_run(bad, path).all_gates_pass is False
    failed = _run_record("probe", path.name, _values_payload())
    failed["results"] = {"return_code": 1, "solver_success": False, "runtime_seconds": 1.0}
    assert assess_stable_baselines3_run(failed, path).all_gates_pass is False
    wrong_truth = _run_record("probe", path.name, _values_payload())
    wrong_truth["truth"] = {"tampered": True}
    assert assess_stable_baselines3_run(wrong_truth, path).model_ok is False
    tampered = analytic_values("probe")
    key = sorted(tampered)[0]
    tampered[key] += 1.0
    tpath = _write_values(tmp_path, values=tampered)
    trecord = _run_record("probe", tpath.name, _values_payload(values=tampered))
    assert assess_stable_baselines3_run(trecord, tpath).all_gates_pass is False
    # A record whose SHA does not match the retained file is rejected.
    stale = _run_record("probe", path.name, _values_payload())
    stale["values"]["sha256"] = "0" * 64
    assert assess_stable_baselines3_run(stale, path).model_ok is False


def test_control_assessment_detects_and_rejects_failed(tmp_path: Path) -> None:
    probe = _write_values(tmp_path)
    control = _write_values(tmp_path, mode=CONTROL_MODE)
    record = _run_record(CONTROL_MODE, control.name, _values_payload(CONTROL_MODE))
    assessment = assess_stable_baselines3_control_run(record, control, probe)
    assert assessment.control_detected
    assert assessment.max_abs_difference_from_probe > 0.0
    failed = _run_record(CONTROL_MODE, control.name, _values_payload(CONTROL_MODE))
    failed["results"] = {"return_code": 1, "solver_success": False, "runtime_seconds": 1.0}
    assert assess_stable_baselines3_control_run(failed, control, probe).control_detected is False
    clean = _run_record(CONTROL_MODE, probe.name, _values_payload())
    assert assess_stable_baselines3_control_run(clean, probe, probe).control_detected is False


@pytest.mark.skipif(os.name == "nt", reason="stub venv python is a POSIX script")
def test_stub_execute_passes_and_tamper_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(STABLE_BASELINES3_ENV_VAR, str(prefix))
    adapter = StableBaselines3Adapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assert adapter.parse(tmp_path / "run").all_gates_pass is True


@pytest.mark.skipif(os.name == "nt", reason="stub venv python is a POSIX script")
def test_stub_tampered_values_not_verified(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _neutralize(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path, tamper=True)
    monkeypatch.setenv(STABLE_BASELINES3_ENV_VAR, str(prefix))
    adapter = StableBaselines3Adapter()
    result = adapter.execute(adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run"))
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.target_comparison is None
    assert result.physics_verified is False
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


@pytest.mark.skipif(os.name == "nt", reason="stub venv python is a POSIX script")
def test_stub_failing_run_is_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _neutralize(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path, failing=True)
    monkeypatch.setenv(STABLE_BASELINES3_ENV_VAR, str(prefix))
    adapter = StableBaselines3Adapter()
    result = adapter.execute(adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run"))
    assert result.status == "failed"
    assert adapter.to_evidence(result)["status"] == "FAILED"


def test_verify_rejects_fabricated_pass(tmp_path: Path) -> None:
    adapter = StableBaselines3Adapter()
    fabricated = SimulationResult(
        status="executed",
        solver="stable_baselines3",
        readiness_level=4,
        reason="fabricated",
        output_dir=tmp_path,
        extracted_quantities={"all_gates_pass": True},
        solver_version="Stable Baselines3 2.9.2",
    )
    assert adapter.verify(fabricated) is False


def test_retained_evidence_assesses_clean() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assessment = assess_stable_baselines3_run(record, RETAINED_VALUES)
    assert assessment.all_gates_pass
    assert assessment.max_abs_error <= GATE_MAX_ABS_ERROR
    control = json.loads(RETAINED_CONTROL.read_text(encoding="utf-8"))
    assert assess_stable_baselines3_control_run(
        control, RETAINED_CONTROL_VALUES, RETAINED_VALUES
    ).control_detected


@pytest.mark.skipif(
    os.environ.get("TEXTLAYOUT_STABLE_BASELINES3_LIVE") != "1",
    reason="live Stable Baselines3 run is opt-in",
)
def test_live_execute_passes_gate(tmp_path: Path) -> None:
    adapter = StableBaselines3Adapter()
    if not adapter.available():
        pytest.skip("no pinned Stable Baselines3 install present")
    result = adapter.execute(adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run"))
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True
