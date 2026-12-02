"""Sample-LC plugin: probe, manifest install, adapter execution, comparison.

The deterministic tests run without ``sample-lc`` installed: they exercise
the missing-tool path, the strict result-record parser on real script
output, and the adapter's execution path behind the installed sample tool.
The manifest's literal install command is executed verbatim on POSIX; on
Windows the same steps run through the Python install helper (the manifest
command is a POSIX ``sh`` recipe; the guide gives the PowerShell equivalent).

Every test is hermetic: discovery surfaces (``TEXTLAYOUT_SAMPLE_LC``,
``PATH``, ``XDG_CACHE_HOME``/``HOME``) are pointed at ``tmp_path``, so an
ambient ``sample-lc`` can neither rescue nor break the suite.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, TypedDict

import pytest

from textlayout.integrations.catalog import IntegrationTarget
from textlayout.integrations.inventory import (
    FOUND,
    MISSING,
    ToolProbeSpec,
    probe_target,
    tool_cache_roots,
)
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult
from textlayout.solvers.sample_lc_adapter import (
    GATE_F0_REL,
    SAMPLE_LC_ENV_VAR,
    SAMPLE_LC_VERSION,
    SampleLcAdapter,
    analytic_f0_hz,
    assess_sample_lc,
    discover_sample_lc,
    sample_lc_available,
)

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "docs/guidebook/plugin-development.md"
SCRIPT = ROOT / "docs/guidebook/examples/sample-lc/sample_lc.py"
MANIFEST_PATH = ROOT / "docs/guidebook/examples/sample-lc/sample-lc-plugin.json"


def _load_manifest() -> dict[str, Any]:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def _sample_spec() -> ToolProbeSpec:
    """The probe a real plugin would register; the sample cannot use the catalog.

    ``load_probe_specs()`` validates its specs against the 100 catalog ids,
    so a non-checklist example has no doctor slot. The sample therefore
    demonstrates the same :func:`probe_target` machinery with a synthetic
    target instead; a real plugin registers this spec in
    ``src/textlayout/integrations/inventory.py`` under its checklist id.
    """

    return ToolProbeSpec(target_id=0, executables=("sample-lc",), env_var=SAMPLE_LC_ENV_VAR)


def _sample_target() -> IntegrationTarget:
    return IntegrationTarget(id=0, pillar=1, name="sample-lc", source_hint=None)


def _neutralize_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient ``sample-lc`` discovery surface for hermetic tests."""

    monkeypatch.delenv(SAMPLE_LC_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    cache_home = tmp_path / "xdg-cache"
    cache_home.mkdir()
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache_home))


def _install_dir(home: Path) -> Path:
    return home / ".cache" / "textlayout-sample-lc" / "bin"


def _install_sample_lc(home: Path) -> Path:
    """Perform the manifest install steps in Python (all platforms).

    Copies the bundled script to ``$HOME/.cache/textlayout-sample-lc/bin/``,
    marks it executable, and returns its path. The POSIX test below runs the
    manifest's literal shell command and must produce a byte-identical file.
    """

    destination = _install_dir(home) / "sample-lc"
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SCRIPT, destination)
    os.chmod(destination, 0o755)
    return destination


def _run_script(tmp_path: Path, *, inductance_nh: float = 2.0, capacitance_pf: float = 0.352) -> Path:
    """Run the bundled script directly and return the result JSON path."""

    result = tmp_path / "sample_lc_result.json"
    sweep = tmp_path / "sample_lc_sweep.csv"
    completed = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--inductance-nh",
            repr(inductance_nh),
            "--capacitance-pf",
            repr(capacitance_pf),
            "--output",
            str(result),
            "--sweep",
            str(sweep),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return result


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``SampleLcAdapter.prepare`` (TypedDict so ``**`` unpacking type-checks under strict mypy)."""

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="SampleLcProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- Probe (PLUGIN_CONTRACT C2, via the real probe machinery) -----------------


def test_sample_probe_spec_is_an_executable_probe() -> None:
    spec = _sample_spec()
    assert spec.executables == ("sample-lc",)
    assert spec.env_var == SAMPLE_LC_ENV_VAR
    assert spec.kind == "executable"
    assert not spec.modules


def test_probe_reports_missing_without_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    probe = probe_target(_sample_target(), _sample_spec(), roots=tool_cache_roots())
    assert probe.status == MISSING
    assert probe.kind == "executable"
    assert "not located" in probe.detail


def test_probe_reports_found_with_tool_in_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    cache_home = Path(os.environ["XDG_CACHE_HOME"])
    cache_root = cache_home / "textlayout-sample-lc" / "bin"
    cache_root.mkdir(parents=True)
    destination = cache_root / "sample-lc"
    shutil.copyfile(SCRIPT, destination)
    os.chmod(destination, 0o755)
    probe = probe_target(_sample_target(), _sample_spec(), roots=tool_cache_roots())
    assert probe.status == FOUND
    assert probe.path == str(destination)
    assert discover_sample_lc() == str(destination)
    assert sample_lc_available() is True


def test_probe_reports_found_via_env_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    installed = _install_sample_lc(tmp_path / "home")
    monkeypatch.setenv(SAMPLE_LC_ENV_VAR, str(installed))
    probe = probe_target(_sample_target(), _sample_spec(), roots=tool_cache_roots())
    assert probe.status == FOUND
    assert probe.path == str(installed)


# --- Adapter shape and absent-tool honesty (C1) -------------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = SampleLcAdapter()
    assert adapter.name == "sample-lc"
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


def test_absent_tool_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    assert discover_sample_lc() is None
    assert sample_lc_available() is False
    adapter = SampleLcAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "sample-lc"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "sample_lc_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_sample_lc_version"] == SAMPLE_LC_VERSION
    assert evidence["worked_example"] is True


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = SampleLcAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="sample-lc", readiness_level=2, reason="no dir"
    )
    result = SampleLcAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Manifest (C3/C7) ----------------------------------------------------------


def test_manifest_matches_the_plugin_contract_shape() -> None:
    manifest = _load_manifest()
    assert manifest["schema"] == "textlayout.integration-plugin.v1"
    assert manifest["name"] == "sample-lc"
    install = manifest["install"]
    assert install["kind"] == "external-binary"
    assert "docs/guidebook/examples/sample-lc/sample_lc.py" in install["command"]
    assert "$HOME/.cache/textlayout-sample-lc/bin/sample-lc" in install["command"]
    assert "chmod +x" in install["command"]
    assert install["pins"] == {}
    assert install["integrity"]["script_sha256"] == _sha256(SCRIPT)
    probe = manifest["probe"]
    assert probe["executables"] == ["sample-lc"]
    assert probe["env_var"] == SAMPLE_LC_ENV_VAR
    smoke = manifest["smoke"]
    assert smoke["gates"]["f0_rel"] == GATE_F0_REL
    assert smoke["expected_results"]["f0_rel_error"] == pytest.approx(0.0, abs=1e-12)
    assert smoke["expected_results"]["extracted_f0_hz"] == pytest.approx(
        analytic_f0_hz(2.0, 0.352), rel=GATE_F0_REL
    )
    assert manifest["scope"]
    assert manifest["remaining_scope"]
    assert manifest["worked_example"] is True


def test_manifest_install_command_runs_verbatim_on_posix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name != "posix":
        pytest.skip("the manifest install command is a POSIX sh recipe")
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "HOME": str(home)}
    env.pop("XDG_CACHE_HOME", None)
    env.pop(SAMPLE_LC_ENV_VAR, None)
    command = str(_load_manifest()["install"]["command"])
    completed = subprocess.run(
        command, shell=True, cwd=ROOT, env=env, capture_output=True, text=True, timeout=60
    )
    assert completed.returncode == 0, completed.stderr
    assert "sample-lc 0.1.0" in completed.stdout
    installed = _install_dir(home) / "sample-lc"
    assert installed.is_file()
    assert _sha256(installed) == _sha256(SCRIPT)


# --- Execution, comparison, evidence (C4/C5) ----------------------------------


def test_execute_with_installed_tool_compares_within_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    _install_sample_lc(home)
    monkeypatch.setenv("HOME", str(home))
    # XDG_CACHE_HOME is the cross-platform redirect: on Windows,
    # Path.home() ignores a redirected HOME (it reads USERPROFILE), so
    # pointing HOME at tmp_path alone leaves discovery looking at the real
    # profile. tool_cache_roots() prefers XDG_CACHE_HOME everywhere.
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / ".cache"))
    monkeypatch.delenv(SAMPLE_LC_ENV_VAR, raising=False)
    adapter = SampleLcAdapter()
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["extracted_f0_hz"] == pytest.approx(
        analytic_f0_hz(2.0, 0.352), rel=GATE_F0_REL
    )
    assert abs(result.extracted_quantities["f0_rel_error"]) <= GATE_F0_REL
    assert result.return_code == 0
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert result.readiness_level == 4
    assert result.evidence_stage == "compared"
    assert (tmp_path / "probe-run" / "sample_lc_result.json").is_file()
    assert (tmp_path / "probe-run" / "sample_lc_sweep.csv").is_file()
    assert (tmp_path / "probe-run" / "sample_lc.stdout.txt").is_file()
    assert (tmp_path / "probe-run" / "sample_lc.stderr.txt").is_file()
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    # Deliberate ceiling: a passing gate proves the plumbing, not device physics.
    assert evidence["status"] == "SIMULATION_EXECUTED"
    assert evidence["worked_example"] is True
    assert "PHYSICS_VERIFIED" not in str(evidence["status"])
    reparsed = adapter.parse(tmp_path / "probe-run" / "sample_lc_result.json")
    assert reparsed.all_gates_pass is True


def test_execute_with_relative_output_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: a relative output_dir must not break the subprocess paths.

    ``run_subprocess`` runs with cwd=out, so the adapter hands the script
    absolute --output/--sweep paths; a relative output_dir used to make the
    script resolve them against out/ and fail with a missing file.
    """

    home = tmp_path / "home"
    _install_sample_lc(home)
    monkeypatch.setenv("HOME", str(home))
    # See test_execute_with_installed_tool_compares_within_gate: XDG_CACHE_HOME
    # is the cross-platform redirect; a redirected HOME alone is ignored by
    # Path.home() on Windows.
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / ".cache"))
    monkeypatch.delenv(SAMPLE_LC_ENV_VAR, raising=False)
    monkeypatch.chdir(tmp_path)
    adapter = SampleLcAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir="probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert (tmp_path / "probe-run" / "sample_lc_result.json").is_file()


def test_parse_retained_sweep_is_independently_readable(tmp_path: Path) -> None:
    result_path = _run_script(tmp_path)
    sweep_path = tmp_path / "sample_lc_sweep.csv"
    with sweep_path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 201
    frequencies = [float(row["f_hz"]) for row in rows]
    magnitudes = [float(row["abs_z_ohm"]) for row in rows]
    assert frequencies == sorted(frequencies)
    dip_index = magnitudes.index(min(magnitudes))
    assert magnitudes[dip_index] < 1.0  # the resonance dip is present
    assert frequencies[dip_index] == pytest.approx(
        analytic_f0_hz(2.0, 0.352), rel=0.002
    )
    record = json.loads(result_path.read_bytes())
    assert record["frequency_hz"] == pytest.approx(frequencies[dip_index], rel=0.002)


def test_parse_tampered_result_is_a_mismatch_not_a_pass(tmp_path: Path) -> None:
    result_path = _run_script(tmp_path)
    record = json.loads(result_path.read_bytes())
    record["frequency_hz"] = analytic_f0_hz(2.0, 0.352) * 1.10
    tampered = tmp_path / "sample_lc_result.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    assessment = assess_sample_lc(json.loads(tampered.read_bytes()))
    assert assessment.all_gates_pass is False
    assert abs(assessment.f0_rel_error) == pytest.approx(0.10)


def test_parse_truncated_output_raises(tmp_path: Path) -> None:
    result_path = _run_script(tmp_path)
    truncated = tmp_path / "sample_lc_result.json"
    truncated.write_bytes(result_path.read_bytes()[:100])
    with pytest.raises(ValueError):
        SampleLcAdapter().parse(truncated)


def test_version_probe_reports_the_pinned_version() -> None:
    completed = subprocess.run(
        [sys.executable, str(SCRIPT), "--version"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0
    assert completed.stdout.strip() == f"sample-lc {SAMPLE_LC_VERSION}"


def test_guide_documents_the_sample() -> None:
    text = " ".join(GUIDE.read_text(encoding="utf-8").split())
    assert "Document class: MANUAL_DOCUMENTATION" in text
    assert "sample-lc" in text
    assert "SKIPPED_SOLVER_ABSENT" in text
    assert "sample-lc-plugin.json" in text
    assert "SIMULATION_EXECUTED" in text
    assert "not one of the 100 checklist items" in text
