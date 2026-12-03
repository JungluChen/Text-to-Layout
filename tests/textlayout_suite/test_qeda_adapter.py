"""QEDA typed adapter: absent-tool honesty, fixed-probe execution, reference.

The deterministic tests run without QEDA installed: they exercise the
missing-runtime path, the strict parsers on retained real QEDA output bytes,
and the adapter's subprocess path behind a stub ``node`` that reproduces those
retained outputs. The live test installs the real qeda 0.4.1 runtime in an
isolated temporary directory and runs the adapter against it; it skips (never
fails) when Node.js/npm or the npm registry is unavailable.
"""

from __future__ import annotations

import json
import os
import shutil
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
from textlayout.solvers.qeda_adapter import (
    QEDA_VERSION,
    QedaAdapter,
    discover_qeda_runtime,
    qeda_available,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_RUN = ROOT / "docs/progress/evidence/2026-10-26-102228/run-1"
RETAINED_FOOTPRINT = (
    RETAINED_RUN / "kicad/probe.pretty/Resistor_PROBERESISTOR.kicad_mod"
)
RETAINED_SYMBOL = RETAINED_RUN / "kicad/probe.lib"
RETAINED_LOCK = ROOT / "docs/progress/evidence/2026-10-22-220849/runtime-lock.json"
EXPECTED_FOOTPRINT_SHA256 = (
    "311077e2c4a7e744b4dbbe64096a92bfce5f2eebe0087fa86b77c7f9650996ef"
)


def _neutralize_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient QEDA discovery surface for hermetic absent tests."""
    monkeypatch.delenv("TEXTLAYOUT_QEDA", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path / "tools"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``QedaAdapter.prepare`` (TypedDict so ``**`` unpacking type-checks under strict mypy)."""

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="QEDAProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_qeda_is_an_executable_probe() -> None:
    spec = load_probe_specs()[8]
    assert spec.executables == ("qeda",)
    assert spec.env_var == "TEXTLAYOUT_QEDA"
    assert spec.kind == "executable"
    assert not spec.modules


def test_probe_reports_missing_without_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 8)
    probe = probe_target(target, load_probe_specs()[8], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "executable"
    assert "not located" in probe.detail


def test_probe_reports_found_under_cache_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    cache = tmp_path / "textlayout-qeda" / "node_modules" / ".bin"
    cache.mkdir(parents=True)
    binary = cache / "qeda"
    binary.write_text("#!/bin/sh\n", encoding="ascii")
    binary.chmod(0o755)
    target = next(t for t in load_targets() if t.id == 8)
    probe = probe_target(
        target, load_probe_specs()[8], roots=[tmp_path / "textlayout-qeda"]
    )
    assert probe.status == FOUND
    assert probe.path == str(binary)


def test_probe_env_var_pointing_nowhere_is_broken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TEXTLAYOUT_QEDA", str(tmp_path / "definitely-missing"))
    target = next(t for t in load_targets() if t.id == 8)
    probe = probe_target(target, load_probe_specs()[8], roots=[tmp_path])
    assert probe.status == "BROKEN"
    assert "TEXTLAYOUT_QEDA" in probe.detail


# --- Adapter shape and absent-runtime honesty (C1) ---------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = QedaAdapter()
    assert adapter.name == "qeda"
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


def test_absent_runtime_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    assert discover_qeda_runtime() is None
    assert qeda_available() is False
    adapter = QedaAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "qeda"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "library" / "probe.yaml").is_file()
    assert (tmp_path / "probe-run" / "generate.cjs").is_file()
    manifest = json.loads((tmp_path / "probe-run" / "preparation.json").read_bytes())
    assert manifest["runtime_identity_status"] == "NOT_VERIFIED"
    assert manifest["execution_status"] == "NOT_EXECUTED"
    assert manifest["reference_status"] == "NOT_EVALUATED"
    assert manifest["required_qeda_version"] == QEDA_VERSION
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_qeda_version"] == QEDA_VERSION


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = QedaAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="qeda", readiness_level=2, reason="no dir"
    )
    result = QedaAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Strict parsing of retained real QEDA output (C4/C5) ----------------------


def test_parse_retained_output_matches_reference() -> None:
    assessment = QedaAdapter().parse(RETAINED_FOOTPRINT)
    assert assessment.pad_reference_matches is True
    assert assessment.max_absolute_error_mm == 0.0
    assert assessment.absolute_tolerance_mm == 1e-6
    assert assessment.reference_id == "qeda-custom-two-pad-2026-10-23"
    assert assessment.module_sha256 == EXPECTED_FOOTPRINT_SHA256
    assert len(assessment.comparisons) == 8
    assert all(c.within_tolerance for c in assessment.comparisons)


def test_parse_shifted_pad_is_a_mismatch_not_a_pass() -> None:
    shifted = RETAINED_FOOTPRINT.read_bytes().replace(
        b"(at -1.500 0.000)", b"(at -1.400 0.000)", 1
    )
    from textlayout.external.qeda_reference import assess_probe_pad_reference

    assessment = assess_probe_pad_reference(shifted)
    assert assessment.pad_reference_matches is False
    assert assessment.max_absolute_error_mm == 0.1


def test_parse_truncated_output_raises(tmp_path: Path) -> None:
    truncated = tmp_path / "broken.kicad_mod"
    truncated.write_bytes(RETAINED_FOOTPRINT.read_bytes()[:100])
    with pytest.raises(ValueError):
        QedaAdapter().parse(truncated)


# --- Subprocess path behind a stub node (C4 mechanics) ------------------------


def _fake_node(tmp_path: Path) -> str:
    """Platform-native stub ``node`` that reproduces retained QEDA outputs."""
    fixtures = RETAINED_RUN
    if sys.platform == "win32":
        path = tmp_path / "node.bat"
        path.write_text(
            "@echo off\n"
            "mkdir kicad\\probe.pretty 2>nul\n"
            "mkdir kicad\\probe.3dshapes 2>nul\n"
            f'copy /Y "{fixtures}\\kicad\\probe.lib" kicad\\probe.lib >nul\n'
            f'copy /Y "{fixtures}\\kicad\\probe.dcm" kicad\\probe.dcm >nul\n'
            f'copy /Y "{fixtures}\\kicad\\probe.pretty\\Resistor_PROBERESISTOR.kicad_mod" '
            "kicad\\probe.pretty\\Resistor_PROBERESISTOR.kicad_mod >nul\n"
            f'copy /Y "{fixtures}\\kicad\\probe.3dshapes\\Resistor_PROBERESISTOR.wrl" '
            "kicad\\probe.3dshapes\\Resistor_PROBERESISTOR.wrl >nul\n",
            encoding="ascii",
        )
    else:
        path = tmp_path / "node"
        path.write_text(
            "#!/bin/sh\nset -eu\n"
            # Absolute coreutils paths: _neutralize_discovery() nukes PATH
            # (so adapter.available() stays False), and a bare `mkdir`/`cp`
            # under `set -eu` would die with exit 127. /bin exists on
            # ubuntu-latest and macos-15 (/bin is a symlink to /usr/bin).
            "/bin/mkdir -p kicad/probe.pretty kicad/probe.3dshapes\n"
            f'/bin/cp "{fixtures}/kicad/probe.lib" kicad/probe.lib\n'
            f'/bin/cp "{fixtures}/kicad/probe.dcm" kicad/probe.dcm\n'
            f'/bin/cp "{fixtures}/kicad/probe.pretty/Resistor_PROBERESISTOR.kicad_mod" '
            "kicad/probe.pretty/Resistor_PROBERESISTOR.kicad_mod\n"
            f'/bin/cp "{fixtures}/kicad/probe.3dshapes/Resistor_PROBERESISTOR.wrl" '
            "kicad/probe.3dshapes/Resistor_PROBERESISTOR.wrl\n",
            encoding="ascii",
        )
        os.chmod(path, 0o755)
    return str(path)


def _fake_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A declared qeda 0.4.1 package dir (fixture, not a real QEDA install)."""
    package = tmp_path / "runtime" / "node_modules" / "qeda"
    package.mkdir(parents=True)
    package.joinpath("package.json").write_text(
        json.dumps({"name": "qeda", "version": QEDA_VERSION}, indent=2) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("TEXTLAYOUT_QEDA", str(tmp_path / "runtime"))
    return tmp_path / "runtime"


def test_execute_with_stub_node_assesses_retained_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    _fake_runtime(tmp_path, monkeypatch)
    adapter = QedaAdapter()
    assert adapter.available() is False  # stub runtime has no node on the test PATH
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, executable=_fake_node(tmp_path))
    assert result.status == "executed"
    assert result.solver_version == f"qeda {QEDA_VERSION}"
    assert result.extracted_quantities["pad_reference_matches"] is True
    assert result.extracted_quantities["max_absolute_error_mm"] == 0.0
    assert result.extracted_quantities["symbol_pin_mapping"] == {"L": 1, "R": 2}
    assert result.extracted_quantities["module_sha256"] == EXPECTED_FOOTPRINT_SHA256
    assert result.return_code == 0
    assert (tmp_path / "probe-run" / "qeda.stdout.txt").is_file()
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity"].startswith("two-pin pad geometry")
    assert result.readiness_level == 4
    # The pad comparison is an absolute-error gate (1e-6 mm), not a relative
    # target comparison, so target_comparison stays unset and the derived
    # evidence stage is "parsed"; the comparison itself is recorded in
    # extracted_quantities and to_evidence().
    assert result.evidence_stage == "parsed"


def test_execute_with_failing_stub_node_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    _fake_runtime(tmp_path, monkeypatch)
    adapter = QedaAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    if sys.platform == "win32":
        failing = tmp_path / "node.bat"
        failing.write_text("@echo off\nexit /b 3\n", encoding="ascii")
    else:
        failing = tmp_path / "node"
        failing.write_text("#!/bin/sh\nexit 3\n", encoding="ascii")
        os.chmod(failing, 0o755)
    result = adapter.execute(prepared, executable=str(failing))
    assert result.status == "failed"
    assert result.return_code == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


# --- Live execution against the real qeda 0.4.1 runtime (C3/C4/C5) -----------


@pytest.mark.skipif(
    shutil.which("node") is None or shutil.which("npm") is None,
    reason="Node.js/npm not installed",
)
def test_live_adapter_execution_with_real_qeda(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Install qeda 0.4.1 isolated from the retained lock, then run the adapter.

    Skips (never fails) when the npm registry is unreachable, so a network
    outage cannot turn an optional-tool test red.
    """
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (runtime / "package.json").write_text(
        '{\n  "name": "runtime",\n  "dependencies": {\n    "qeda": "0.4.1"\n  }\n}\n',
        encoding="utf-8",
    )
    shutil.copy(RETAINED_LOCK, runtime / "package-lock.json")
    # On Windows the `npm` spawn needs %ComSpec% to launch npm.cmd; when the
    # launcher cannot be found CPython raises OSError (FileNotFoundError)
    # instead of returning a nonzero exit code. Per this test's contract
    # (skip, never fail, when the live tool can't run), treat an
    # un-spawnable npm the same as an unreachable registry.
    try:
        install = subprocess.run(
            [
                "npm",
                "ci",
                "--ignore-scripts",
                "--no-audit",
                "--no-fund",
                "--cache",
                str(tmp_path / "npm-cache"),
                "--prefix",
                str(runtime),
            ],
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
    except OSError as exc:
        pytest.skip(f"npm could not be spawned; live tool unavailable: {exc}")
    if install.returncode != 0:
        pytest.skip(f"npm ci failed; registry unavailable? {install.stderr[-500:]}")
    monkeypatch.setenv("TEXTLAYOUT_QEDA", str(runtime))
    adapter = QedaAdapter()
    assert adapter.available() is True
    assert adapter.discover() == str(runtime)
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=120)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["pad_reference_matches"] is True
    assert result.extracted_quantities["max_absolute_error_mm"] == 0.0
    assert result.extracted_quantities["symbol_pin_mapping"] == {"L": 1, "R": 2}
    assert result.extracted_quantities["module_sha256"] == EXPECTED_FOOTPRINT_SHA256
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
