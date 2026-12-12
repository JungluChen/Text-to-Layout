"""Verilator typed adapter: absent-tool honesty, counter sequence.

Deterministic tests run without Verilator installed: probe spec,
manifest pins, strict sequence assessment (including tampered-output
rejection and the down-counter control), and the adapter run path
behind a stub ``verilator`` that writes a stub simulation binary.
The live test runs against the real pinned conda-forge Verilator
5.054 install; it runs only with TEXTLAYOUT_VERILATOR_LIVE=1 and
skips when the install is absent.
"""

from __future__ import annotations

import json
import os
import stat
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
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.verilator_adapter import (
    CLOCK_EDGES,
    EXPECTED_SEQUENCE,
    VERILATOR_ENV_VAR,
    VERILATOR_PACKAGE_SHA256,
    VERILATOR_VERSION,
    VerilatorAdapter,
    assess_verilator_run,
    default_input,
    discover_verilator,
    parse_sim_output,
    sequence_mismatches,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED = ROOT / "docs/progress/evidence/2026-12-12-041500"
CANONICAL_OUTPUT = "".join(f"COUNT {value}\n" for value in EXPECTED_SEQUENCE)


class _SpecKwargs(TypedDict):
    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="VerilatorProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _record(version: str = VERILATOR_VERSION, return_code: int = 0) -> dict:
    return {
        "verilator_version": version,
        "return_code": return_code,
        "sim_return_code": 0,
    }


def _stub_verilator(tmp_path: Path, version: str = VERILATOR_VERSION) -> Path:
    bindir = tmp_path / "textlayout-verilator" / "bin"
    bindir.mkdir(parents=True)
    stub = bindir / "verilator"
    stub.write_text(
        "#!/usr/bin/env python3\n"
        "import os, stat, sys\n"
        "from pathlib import Path\n"
        f"OUTPUT = {CANONICAL_OUTPUT!r}\n"
        "if '--version' in sys.argv:\n"
        f"    print('Verilator {version} 2026-11-01 rev stub')\n"
        "    raise SystemExit(0)\n"
        "obj = Path('obj_dir'); obj.mkdir(exist_ok=True)\n"
        "sim = obj / 'Vcounter'\n"
        "sim.write_text('#!/usr/bin/env python3\\nprint(' + repr(OUTPUT) + ', end=\"\")\\n')\n"
        "sim.chmod(sim.stat().st_mode | stat.S_IXUSR)\n"
        "print('stub verilator build')\n",
        encoding="utf-8",
    )
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    return stub


def test_probe_spec_for_verilator_is_an_executable_probe() -> None:
    spec = load_probe_specs()[65]
    assert spec.executables == ("verilator",)
    assert spec.env_var == VERILATOR_ENV_VAR
    assert spec.modules == ()


def test_manifest_pins_package_hash() -> None:
    manifest = json.loads(
        (ROOT / "docs/integrations/plugins/065-verilator.json").read_text(encoding="utf-8")
    )
    assert manifest["id"] == 65
    assert manifest["install"]["kind"] == "external-binary"
    assert manifest["install"]["pins"]["package_sha256"] == VERILATOR_PACKAGE_SHA256
    command = manifest["install"]["command"]
    assert "verilator=5.054=py312pl5321h9d6c286_0" in command
    assert VERILATOR_PACKAGE_SHA256 in command
    assert "apt-get" not in command
    assert manifest["smoke"]["expected"]["matching_samples"] == CLOCK_EDGES


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(VERILATOR_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    target = next(t for t in load_targets() if t.id == 65)
    probe = probe_target(target, load_probe_specs()[65], roots=[tmp_path])
    assert probe.status == MISSING


def test_probe_reports_found_with_stub_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = _stub_verilator(tmp_path)
    monkeypatch.setenv(VERILATOR_ENV_VAR, str(stub))
    target = next(t for t in load_targets() if t.id == 65)
    probe = probe_target(target, load_probe_specs()[65], roots=[tmp_path])
    assert probe.status == FOUND


def test_discover_accepts_prefix_directory_and_env_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = _stub_verilator(tmp_path)
    assert discover_verilator(str(stub.parent.parent)) == str(stub.resolve())
    monkeypatch.setenv(VERILATOR_ENV_VAR, str(stub))
    assert discover_verilator() == str(stub.resolve())
    assert discover_verilator(str(tmp_path / "nope")) is None


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = VerilatorAdapter()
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
    assert adapter.name == "verilator"


def test_absent_install_prepare_then_execute_is_skipped(tmp_path: Path) -> None:
    adapter = VerilatorAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, executable=str(tmp_path / "missing-verilator"))
    assert result.status == "skipped"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    assert adapter.to_evidence(result)["status"] == "SKIPPED_SOLVER_ABSENT"
    assert not adapter.verify(result)


def test_prepare_refuses_existing_directory(tmp_path: Path) -> None:
    out = tmp_path / "run"
    out.mkdir()
    assert VerilatorAdapter().prepare(**_spec_kwargs(), output_dir=out).status == "failed"


def test_execute_without_output_directory_is_failed() -> None:
    prepared = SimulationResult(
        status="prepared", solver="verilator", readiness_level=2, reason="x"
    )
    assert VerilatorAdapter().execute(prepared).status == "failed"


def test_default_input_is_the_predeclared_counter_case() -> None:
    inputs = default_input()
    assert inputs.clock_edges == 18
    assert inputs.expected_sequence == list(EXPECTED_SEQUENCE)


def test_parse_and_sequence_mismatches() -> None:
    assert parse_sim_output(CANONICAL_OUTPUT) == list(EXPECTED_SEQUENCE)
    assert sequence_mismatches(list(EXPECTED_SEQUENCE), EXPECTED_SEQUENCE) == 0
    assert sequence_mismatches([0, 1, 2], EXPECTED_SEQUENCE) > 0


def test_assessment_accepts_canonical_run(tmp_path: Path) -> None:
    output = tmp_path / "sim_output.txt"
    output.write_text(CANONICAL_OUTPUT, encoding="utf-8")
    assessment = assess_verilator_run(_record(), output)
    assert assessment.all_gates_pass
    assert assessment.matching_samples == 18
    assert assessment.control_mismatches == 15


def test_assessment_rejects_tampered_output(tmp_path: Path) -> None:
    output = tmp_path / "sim_output.txt"
    output.write_text(CANONICAL_OUTPUT.replace("COUNT 15", "COUNT 14"), encoding="utf-8")
    assessment = assess_verilator_run(_record(), output)
    assert not assessment.all_gates_pass
    assert assessment.mismatches == 1


def test_assessment_rejects_wrong_version_and_return_code(tmp_path: Path) -> None:
    output = tmp_path / "sim_output.txt"
    output.write_text(CANONICAL_OUTPUT, encoding="utf-8")
    assert not assess_verilator_run(_record(version="5.052"), output).all_gates_pass
    assert not assess_verilator_run(_record(return_code=1), output).all_gates_pass


@pytest.mark.skipif(os.name == "nt", reason="stub is a POSIX script")
def test_stub_execute_path_passes_gate(tmp_path: Path) -> None:
    stub = _stub_verilator(tmp_path)
    adapter = VerilatorAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    result = adapter.execute(prepared, executable=str(stub))
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["matching_samples"] == 18
    assert adapter.verify(result)
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assert adapter.parse(tmp_path / "run").all_gates_pass


@pytest.mark.skipif(os.name == "nt", reason="stub is a POSIX script")
def test_stub_wrong_version_is_skipped_not_executed(tmp_path: Path) -> None:
    stub = _stub_verilator(tmp_path, version="5.052")
    adapter = VerilatorAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    assert adapter.execute(prepared, executable=str(stub)).status == "skipped"


def test_verify_rejects_fabricated_pass_without_evidence() -> None:
    adapter = VerilatorAdapter()
    fabricated = SimulationResult(
        status="executed",
        solver="verilator",
        readiness_level=4,
        reason="fabricated",
        extracted_quantities={
            "all_gates_pass": True,
            "matching_samples": 18,
            "mismatches": 0,
            "sequence": list(EXPECTED_SEQUENCE),
            "samples_comparison": target_comparison(18.0, 18.0, 1.0, "samples"),
        },
        target_comparison=target_comparison(18.0, 18.0, 1.0, "samples"),
    )
    assert not adapter.verify(fabricated)


def test_retained_evidence_assesses_clean() -> None:
    assessment = VerilatorAdapter().parse(RETAINED)
    assert assessment.all_gates_pass
    assert assessment.sequence == list(EXPECTED_SEQUENCE)
    assert assessment.control_mismatches == 15


@pytest.mark.skipif(
    os.environ.get("TEXTLAYOUT_VERILATOR_LIVE") != "1",
    reason="live Verilator test requires TEXTLAYOUT_VERILATOR_LIVE=1",
)
def test_live_verilator_execute_path_passes_gate(tmp_path: Path) -> None:
    adapter = VerilatorAdapter()
    if not adapter.available():
        pytest.skip("pinned Verilator 5.054 install absent")
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["sequence"] == list(EXPECTED_SEQUENCE)
    assert adapter.verify(result)


@pytest.mark.skipif(os.name == "nt", reason="stub is a POSIX script")
def test_stub_execute_with_relative_output_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = _stub_verilator(tmp_path)
    monkeypatch.chdir(tmp_path)
    adapter = VerilatorAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=Path("out/probe"))
    result = adapter.execute(prepared, executable=str(stub))
    assert result.status == "executed", result.reason
    assert adapter.verify(result)
    output = tmp_path / "out/probe/sim_output.txt"
    output.write_text(
        output.read_text(encoding="utf-8").replace("COUNT 15", "COUNT 14"),
        encoding="utf-8",
    )
    assert not adapter.verify(result)
