"""External tool registry and license-boundary gates."""

from __future__ import annotations

import importlib.util
import json
import math
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import textlayout.solvers.josephsoncircuits as josephsoncircuits

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from textlayout.solvers.josephsoncircuits import (  # noqa: E402
    execute_josephsoncircuits,
    parse_hb_result,
    prepare_harmonic_balance,
    prepare_jpa_netlist,
)

SCRIPTS = REPO_ROOT / "scripts" / "external"


def _load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    sys.path.insert(0, str(SCRIPTS))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(SCRIPTS))
    return module


COMMON = _load_script("_common")
NOTICES = _load_script("generate_notices")


def test_registry_entries_are_pinned_license_aware_and_locked():
    registry = COMMON.load_registry()
    problems = COMMON.validate_registry(registry)
    assert problems == []
    assert {tool["id"] for tool in registry.tools} == set(registry.locked)

    for tool in registry.tools:
        assert tool["pinned_commit"] != tool["pinned_ref"] or len(tool["pinned_commit"]) == 40
        assert len(tool["source_archive_sha256"]) == 64
        assert tool["source_archive_url"].endswith(f"{tool['pinned_commit']}.tar.gz")
        assert tool["redistribute_binaries"] is False
        if tool["spdx_license"].startswith("GPL"):
            assert "file exchange" in tool["integration_mode"]
            assert "process" in tool["integration_mode"]
        if tool["spdx_license"] == "NOASSERTION":
            assert tool["human_review_required"] is True


def test_notices_are_generated_from_registry():
    expected = NOTICES.render_notices()
    actual = (REPO_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert actual == expected


def test_pinned_josim_v27_uses_its_upstream_mit_license_and_product_adapter():
    registry = COMMON.load_registry()
    josim = next(tool for tool in registry.tools if tool["id"] == "josim")

    assert josim["pinned_ref"] == "v2.7"
    assert josim["spdx_license"] == "MIT"
    assert "GPL" not in josim["integration_mode"]
    assert josim["adapter_module"] == "textlayout.simulation.josim"


def test_external_check_cli_writes_reports():
    completed = subprocess.run(
        [sys.executable, str(SCRIPTS / "check.py"), "--check-notices"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    for name in (
        "toolchain_report.json",
        "license_report.json",
        "benchmark_report.json",
        "sbom.spdx.json",
    ):
        assert (REPO_ROOT / "out" / "toolchain" / name).is_file()


def test_josephsoncircuits_missing_runtime_is_skipped_not_executed(tmp_path):
    prepared = prepare_jpa_netlist(
        {
            "schema": "textlayout.josephsoncircuits-netlist.v1",
            "capacitances_f": [1e-12],
            "inductances_h": [1e-9],
            "junctions": [{"critical_current_a": 1e-6}],
        },
        tmp_path,
    )
    result = execute_josephsoncircuits(prepared, executable="definitely-not-julia")
    assert result.status == "skipped"
    assert result.solver_executed is False
    assert result.physics_verified is False
    assert "SKIPPED_SOLVER_ABSENT" in result.reason


def test_josephsoncircuits_prepared_marker_cannot_be_promoted_to_executed(tmp_path, monkeypatch):
    prepared = prepare_jpa_netlist(
        {
            "schema": "textlayout.josephsoncircuits-netlist.v1",
            "capacitances_f": [1e-12],
            "inductances_h": [1e-9],
            "junctions": [{"critical_current_a": 1e-6}],
        },
        tmp_path,
    )

    def fake_process(command, *, cwd, timeout_seconds, log_prefix):
        del timeout_seconds, log_prefix
        result = cwd / josephsoncircuits.RESULT_FILE
        result.write_text(
            json.dumps(
                {
                    "status": "INPUT_FILES_PREPARED",
                    "solver": "JosephsonCircuits.jl",
                    "reason": "netlist prepared; nonlinear solve not executed by this driver",
                }
            ),
            encoding="utf-8",
        )
        stdout = cwd / "solver.stdout.txt"
        stderr = cwd / "solver.stderr.txt"
        stdout.write_text("driver ran\n", encoding="utf-8")
        stderr.write_text("", encoding="utf-8")
        return SimpleNamespace(
            command=tuple(command),
            returncode=0,
            runtime_seconds=0.01,
            stdout_path=stdout,
            stderr_path=stderr,
        )

    monkeypatch.setattr(josephsoncircuits, "discover_julia", lambda explicit: "/fake/julia")
    monkeypatch.setattr(josephsoncircuits, "run_subprocess", fake_process)

    result = execute_josephsoncircuits(prepared, executable="/fake/julia")

    assert result.status == "failed"
    assert result.solver_executed is False
    assert "nonlinear solve" in result.reason


def _minimal_hb_spec() -> dict:
    """One-frequency JPA spec for driver/parse gate tests (no Julia)."""
    return {
        "schema": josephsoncircuits.HB_SCHEMA,
        "circuit": [
            {"name": "P1", "node1": "1", "node2": "0", "value": 1},
            {"name": "R1", "node1": "1", "node2": "0", "value": 50.0},
            {"name": "C1", "node1": "1", "node2": "2", "value": 100.0e-15},
            {"name": "Lj1", "node1": "2", "node2": "0", "value": 1000.0e-12},
            {"name": "C2", "node1": "2", "node2": "0", "value": 1000.0e-15},
        ],
        "frequencies_hz": [4.75e9],
        "pump_frequencies_hz": [4.75001e9],
        "sources": [{"mode": [1], "port": 1, "current_a": 0.00565e-6}],
        "n_pump_harmonics": [16],
        "n_modulation_harmonics": [8],
        "s_parameters": [
            {
                "output_mode": [0],
                "output_port": 1,
                "input_mode": [0],
                "input_port": 1,
                "label": "S11",
            }
        ],
    }


def _solver_executed_result(**overrides) -> dict:
    doc = {
        "status": "SOLVER_EXECUTED",
        "solver_executed": True,
        "solver": "JosephsonCircuits.jl",
        "solver_version": "0.5.4",
        "hbsolve_completed": True,
        "ftol": 1e-12,
        "max_iterations": 1000,
        "max_cm_error": 1e-9,
        "frequencies_hz": [4.75e9],
        "s_parameters": {
            "S11": {"real": [0.1], "imag": [0.2], "db": [13.3]},
        },
    }
    doc.update(overrides)
    return doc


def test_josephsoncircuits_relative_paths_resolve_absolute(
    tmp_path, monkeypatch
):
    # Codex P2 (PR #135): a relative project override or install prefix
    # was validated against the caller's cwd but returned relative, so
    # execute() -- which launches Julia with cwd=the run output dir --
    # resolved it against the wrong directory.
    monkeypatch.chdir(tmp_path)
    project = tmp_path / "custom" / "project"
    project.mkdir(parents=True)
    (project / "Project.toml").write_text("[deps]\n", encoding="utf-8")
    resolved = josephsoncircuits.resolve_julia_project("custom/project")
    assert resolved == project
    assert resolved.is_absolute()
    monkeypatch.setenv("TEXTLAYOUT_JOSEPHSONCIRCUITS_PROJECT", "custom/project")
    assert josephsoncircuits.resolve_julia_project() == project
    assert josephsoncircuits.resolve_install_prefix("custom") == tmp_path / "custom"


def test_josephsoncircuits_execute_uses_absolute_project_for_relative_override(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    project = tmp_path / "custom" / "project"
    project.mkdir(parents=True)
    (project / "Project.toml").write_text("[deps]\n", encoding="utf-8")
    monkeypatch.setenv("TEXTLAYOUT_JOSEPHSONCIRCUITS_PROJECT", "custom/project")
    monkeypatch.delenv("TEXTLAYOUT_JOSEPHSONCIRCUITS", raising=False)
    prepared = prepare_harmonic_balance(_minimal_hb_spec(), tmp_path / "run")
    monkeypatch.setattr(
        josephsoncircuits, "discover_julia", lambda explicit: "julia"
    )
    captured: list = []

    def capturing_process(command, *, cwd, timeout_seconds, log_prefix):
        captured.append(list(command))
        return _fake_hb_process("")(command, cwd=cwd, timeout_seconds=timeout_seconds, log_prefix=log_prefix)

    monkeypatch.setattr(josephsoncircuits, "run_subprocess", capturing_process)
    result = execute_josephsoncircuits(prepared)
    assert result.status == "executed", result.reason
    assert len(captured) == 1
    assert f"--project={project}" in captured[0]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda spec: spec.__setitem__("frequencies_hz", [math.nan]),
        lambda spec: spec.__setitem__("frequencies_hz", [math.inf]),
        lambda spec: spec.__setitem__("pump_frequencies_hz", [math.nan]),
        lambda spec: spec.__setitem__("pump_frequencies_hz", [math.inf]),
        lambda spec: spec["sources"][0].__setitem__("current_a", math.nan),
        lambda spec: spec["sources"][0].__setitem__("current_a", math.inf),
    ],
)
def test_josephsoncircuits_rejects_nonfinite_inputs(tmp_path, mutate):
    # Codex P2 (PR #135): NaN/Inf frequencies and pump currents passed
    # validation (NaN <= 0 is False; currents had no finiteness check),
    # so non-standard NaN/Infinity tokens reached the Julia driver.
    spec = _minimal_hb_spec()
    mutate(spec)
    with pytest.raises(ValueError, match="finite"):
        prepare_harmonic_balance(spec, tmp_path)


def test_josephsoncircuits_evidence_script_points_at_repo_root():
    # Codex P2 (PR #135): the evidence script's HERE is its own
    # directory, so the repo root is parents[3], not parents[4] (which
    # is the directory containing the repo, whose src/ does not exist).
    script = (
        Path(josephsoncircuits.__file__).resolve().parents[3]
        / "docs"
        / "progress"
        / "evidence"
        / "2026-12-07-120000"
        / "josephsoncircuits-verify.py"
    )
    assert script.is_file()
    assert "REPO = HERE.parents[3]" in script.read_text(encoding="utf-8")
    repo = script.parent.parents[3]
    assert (repo / "src" / "textlayout").is_dir()


def _load_evidence_script():
    script = (
        Path(josephsoncircuits.__file__).resolve().parents[3]
        / "docs"
        / "progress"
        / "evidence"
        / "2026-12-07-120000"
        / "josephsoncircuits-verify.py"
    )
    spec = importlib.util.spec_from_file_location(
        "josephsoncircuits_verify_test", script
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["josephsoncircuits_verify_test"] = module
    spec.loader.exec_module(module)
    return module


def test_josephsoncircuits_manifest_version_reads_real_manifest():
    # Codex P2 (PR #135): the old regex required version immediately
    # after the [[deps.<name>]] header, but a real manifest lists deps /
    # git-tree-sha1 / uuid first -- both versions in the committed
    # install record were null. Parse the local pinned manifest and a
    # synthetic one with shuffled field order.
    verify = _load_evidence_script()
    manifest = Path.home() / ".cache" / "textlayout-josephsoncircuits" / "project" / "Manifest.toml"
    if not manifest.is_file():
        pytest.skip("pinned isolated install absent")
    text = manifest.read_text(encoding="utf-8")
    assert verify._manifest_version(text, "JosephsonCircuits") == "0.5.4"
    assert verify._manifest_version(text, "JSON3") is not None
    synthetic = (
        '[[deps.JSON3]]\n'
        'uuid = "0f8b85d8-7281-11e9-16c2-39a750bddbf1"\n'
        'deps = ["Dates", "Mmap"]\n'
        'git-tree-sha1 = "34a52631602d7233eb1dca1a358ae82b656f9f2a"\n'
        'version = "1.14.4"\n'
        '\n[[deps.Missing]]\nversion = "9.9.9"\n'
    )
    assert verify._manifest_version(synthetic, "JSON3") == "1.14.4"
    assert verify._manifest_version(synthetic, "NoSuchPackage") is None
    assert verify._manifest_version("not toml [[", "JSON3") is None


def test_josephsoncircuits_driver_floors_zero_magnitude_db(tmp_path):
    # Codex P2 (PR #135): an exactly-zero S-parameter has magnitude
    # -Inf dB, which is not JSON-safe; the driver must clamp |S|^2 at
    # the documented floor while real/imag keep the exact zero.
    prepared = prepare_harmonic_balance(_minimal_hb_spec(), tmp_path)
    text = Path(prepared.artifacts["driver"]).read_text(encoding="utf-8")
    assert "__HB_DB_FLOOR_MAG2__" not in text
    assert "max(abs2(v), 1e-30)" in text
    # A zero S-parameter at the floor parses and keeps the exact zero.
    doc = _solver_executed_result()
    doc["s_parameters"]["S11"] = {"real": [0.0], "imag": [0.0], "db": [-300.0]}
    zero = tmp_path / "zero.json"
    zero.write_text(json.dumps(doc), encoding="utf-8")
    quantities = parse_hb_result(zero)
    assert quantities["s_parameters"]["S11"]["real"] == [0.0]
    assert quantities["s_parameters"]["S11"]["imag"] == [0.0]
    assert quantities["s_parameters_db"]["S11"] == [-300.0]


def test_josephsoncircuits_driver_records_cm_error_not_solverinfo(tmp_path):
    # The package exposes no SolverInfo object (v0.5.4 source); the driver
    # must evidence convergence with the commutation relation instead.
    prepared = prepare_harmonic_balance(_minimal_hb_spec(), tmp_path)
    text = Path(prepared.artifacts["driver"]).read_text(encoding="utf-8")
    assert "ftol = 1e-12" in text
    assert "iterations = 1000" in text
    assert "max_cm_error" in text
    assert "solverinfo" not in text
    assert "initial_residual" not in text


def test_josephsoncircuits_parse_gates_new_result_document(tmp_path):
    good = tmp_path / "good.json"
    good.write_text(json.dumps(_solver_executed_result()), encoding="utf-8")
    quantities = parse_hb_result(good)
    assert quantities["solver_version"] == "0.5.4"
    assert quantities["max_cm_error"] == 1e-9
    assert quantities["ftol"] == 1e-12
    assert quantities["max_iterations"] == 1000
    # Convergence is a run-level claim (stderr check in execute), not a
    # document field, so parse must not mint it.
    assert "converged" not in quantities
    # Old-style document (residuals, no hbsolve_completed / max_cm_error).
    old = tmp_path / "old.json"
    old.write_text(
        json.dumps(
            {
                "status": "SOLVER_EXECUTED",
                "solver_executed": True,
                "solver_version": "0.5.4",
                "converged": True,
                "initial_residual": 1.0,
                "final_residual": 1e-9,
                "frequencies_hz": [4.75e9],
                "s_parameters": {"S11": {"real": [0.1], "imag": [0.2], "db": [13.3]}},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="hbsolve did not complete"):
        parse_hb_result(old)
    for bad_doc, match in [
        (_solver_executed_result(ftol=1e-8), "ftol"),
        (_solver_executed_result(max_cm_error=None), "commutation"),
        (_solver_executed_result(solver_version="0.5.3"), "version"),
        # Codex P2 (PR #135): a finite but huge commutation error is not
        # evidence of a self-consistent solve.
        (_solver_executed_result(max_cm_error=1e6), "commutation"),
    ]:
        bad = tmp_path / "bad.json"
        bad.write_text(json.dumps(bad_doc), encoding="utf-8")
        with pytest.raises(ValueError, match=match):
            parse_hb_result(bad)
    # At the documented bound the result is still accepted.
    edge = tmp_path / "edge.json"
    edge.write_text(
        json.dumps(_solver_executed_result(max_cm_error=josephsoncircuits.MAX_CM_ERROR)),
        encoding="utf-8",
    )
    assert parse_hb_result(edge)["max_cm_error"] == josephsoncircuits.MAX_CM_ERROR


def test_josephsoncircuits_phase_crossing_locates_wrap(tmp_path):
    # Codex P2 (PR #135): the unpumped resonance is the +/-180 deg
    # reflection-phase crossing, not the |S11| magnitude minimum (which
    # is floating-point roundoff for a lossless resonator). Synthetic
    # phase that decreases through -180 deg at 4.795 GHz.
    import math as _math

    freqs = [f * 1e9 for f in [4.5 + 0.001 * i for i in range(501)]]
    real, imag = [], []
    for f in freqs:
        unwrapped = -180.0 - 1000.0 * (f / 1e9 - 4.795)
        wrapped = ((unwrapped + 180.0) % 360.0) - 180.0
        rad = _math.radians(wrapped)
        real.append(_math.cos(rad))
        imag.append(_math.sin(rad))
    crossings = josephsoncircuits.reflection_phase_crossing_ghz(freqs, real, imag)
    assert len(crossings) == 1
    assert abs(crossings[0] - 4.795) < 0.001
    # No wrap: no crossing. Mismatched inputs: ValueError.
    flat_real = [1.0] * len(freqs)
    flat_imag = [0.0] * len(freqs)
    assert josephsoncircuits.reflection_phase_crossing_ghz(freqs, flat_real, flat_imag) == []
    with pytest.raises(ValueError, match="equal-length"):
        josephsoncircuits.reflection_phase_crossing_ghz(freqs, real, imag[:-1])


def test_josephsoncircuits_prefix_resolves_binary_path(tmp_path, monkeypatch):
    # Codex P2 (PR #135): TEXTLAYOUT_JOSEPHSONCIRCUITS naming the binary
    # <prefix>/julia-1.10.10/bin/julia must resolve to <prefix>, not to
    # <prefix>/julia-1.10.10 (which broke executable/project/depot
    # discovery unless another Julia was on PATH).
    prefix = tmp_path / "textlayout-josephsoncircuits"
    binary = prefix / "julia-1.10.10" / "bin" / "julia"
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("TEXTLAYOUT_JOSEPHSONCIRCUITS", str(binary))
    assert josephsoncircuits.resolve_install_prefix() == prefix
    assert josephsoncircuits.resolve_install_prefix(str(binary)) == prefix
    # A directory path still resolves to itself.
    assert josephsoncircuits.resolve_install_prefix(str(prefix)) == prefix


def _fake_hb_process(stderr_text: str):
    def fake_process(command, *, cwd, timeout_seconds, log_prefix):
        del command, timeout_seconds, log_prefix
        result = cwd / josephsoncircuits.HB_RESULT_FILE
        result.write_text(json.dumps(_solver_executed_result()), encoding="utf-8")
        stdout = cwd / "solver.stdout.txt"
        stderr = cwd / "solver.stderr.txt"
        stdout.write_text("JosephsonCircuits.jl harmonic balance done\n", encoding="utf-8")
        stderr.write_text(stderr_text, encoding="utf-8")
        return SimpleNamespace(
            command=("julia", "run_josephsoncircuits_hb.jl"),
            returncode=0,
            runtime_seconds=0.01,
            stdout_path=stdout,
            stderr_path=stderr,
        )

    return fake_process


def test_josephsoncircuits_execute_uses_project_of_selected_executable(
    tmp_path, monkeypatch
):
    # Codex P2 (PR #135): run(executable=<custom-prefix>/julia-*/bin/julia)
    # must launch Julia with <custom-prefix>/project, not the legacy
    # checkout project -- while the depot already came from the custom
    # prefix. The legacy project exists on purpose so a wrong resolution
    # would pick it up.
    custom = tmp_path / "custom-prefix"
    binary = custom / "julia-1.10.10" / "bin" / "julia"
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\n", encoding="utf-8")
    (custom / "project").mkdir()
    (custom / "project" / "Project.toml").write_text("[deps]\n", encoding="utf-8")
    (custom / "depot").mkdir()
    legacy = tmp_path / "external_tools" / "julia" / "JosephsonCircuits"
    legacy.mkdir(parents=True)
    (legacy / "Project.toml").write_text("[deps]\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TEXTLAYOUT_JOSEPHSONCIRCUITS_PROJECT", raising=False)
    monkeypatch.delenv("TEXTLAYOUT_JOSEPHSONCIRCUITS", raising=False)
    assert josephsoncircuits.resolve_julia_project(executable=str(binary)) == (
        custom / "project"
    )
    prepared = prepare_harmonic_balance(_minimal_hb_spec(), tmp_path / "run")
    monkeypatch.setattr(
        josephsoncircuits, "discover_julia", lambda explicit: str(binary)
    )
    captured: list = []

    def capturing_process(command, *, cwd, timeout_seconds, log_prefix):
        captured.append(list(command))
        return _fake_hb_process("")(command, cwd=cwd, timeout_seconds=timeout_seconds, log_prefix=log_prefix)

    monkeypatch.setattr(josephsoncircuits, "run_subprocess", capturing_process)
    result = execute_josephsoncircuits(prepared, executable=str(binary))
    assert result.status == "executed", result.reason
    assert len(captured) == 1
    assert f"--project={custom / 'project'}" in captured[0]
    assert str(legacy) not in " ".join(captured[0])


def test_josephsoncircuits_explicit_project_override_wins(
    tmp_path, monkeypatch
):
    # An explicit project override still beats the executable-derived one.
    custom = tmp_path / "custom-prefix"
    binary = custom / "julia-1.10.10" / "bin" / "julia"
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\n", encoding="utf-8")
    (custom / "project").mkdir()
    (custom / "project" / "Project.toml").write_text("[deps]\n", encoding="utf-8")
    other = tmp_path / "other-project"
    other.mkdir()
    (other / "Project.toml").write_text("[deps]\n", encoding="utf-8")
    assert josephsoncircuits.resolve_julia_project(
        str(other), executable=str(binary)
    ) == other
    prepared = prepare_harmonic_balance(_minimal_hb_spec(), tmp_path)
    monkeypatch.setattr(josephsoncircuits, "discover_julia", lambda explicit: "/fake/julia")
    monkeypatch.setattr(
        josephsoncircuits,
        "run_subprocess",
        _fake_hb_process(
            "┌ Warning: Solver did not converge after maximum iterations of 1000.\n"
            "norm(F)/norm(x): 1.0e-3\n"
        ),
    )
    result = execute_josephsoncircuits(prepared, executable="/fake/julia")
    assert result.status == "failed"
    assert result.solver_executed is False
    assert "did not converge" in result.reason


def test_josephsoncircuits_clean_stderr_run_reports_converged(tmp_path, monkeypatch):
    prepared = prepare_harmonic_balance(_minimal_hb_spec(), tmp_path)
    monkeypatch.setattr(josephsoncircuits, "discover_julia", lambda explicit: "/fake/julia")
    monkeypatch.setattr(josephsoncircuits, "run_subprocess", _fake_hb_process(""))
    adapter = josephsoncircuits.JosephsonCircuitsAdapter()
    result = adapter.run(prepared, timeout_seconds=60)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["converged"] is True
    assert result.extracted_quantities["max_cm_error"] == 1e-9
    assert adapter.verify(result) is True
