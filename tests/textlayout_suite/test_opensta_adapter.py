"""OpenSTA typed adapter: absent-tool honesty, timing, hand-calc anchor.

Deterministic tests run without OpenSTA installed: probe spec,
manifest pins, strict report assessment (including tampered-report
rejection), and the adapter run path behind a stub ``sta`` that
writes a canonical timing report.  The live test runs against the
real pinned OpenSTA 3.2.0 source build; it runs only with
TEXTLAYOUT_OPENSTA_LIVE=1 and skips when the install is absent.
OpenSTA is GPL-3.0 and is only ever an external process here.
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
from textlayout.solvers.opensta_adapter import (
    EXPECTED_ARRIVAL_NS,
    EXPECTED_SLACK_NS,
    OPENSTA_ENV_VAR,
    OPENSTA_TARBALL_SHA256,
    OPENSTA_VERSION,
    OpenStaAdapter,
    assess_opensta_run,
    default_input,
    discover_opensta,
    parse_timing_report,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED = ROOT / "docs/progress/evidence/2026-12-12-034500"

CANONICAL_REPORT = """\
Startpoint: d (input port clocked by clk)
Endpoint: q (output port clocked by clk)
Path Group: clk
Path Type: max

    Delay      Time   Description
-------------------------------------------------------------
   0.0000    0.0000 v input external delay
   0.0000    0.0000 v d (in)
   0.1200    0.1200 v u1/Y (BUF1)
   0.1200    0.2400 v u2/Y (BUF1)
   0.0000    0.2400 v q (out)
             0.2400   data arrival time

   1.0000    1.0000   max_delay
             1.0000   data required time
-------------------------------------------------------------
             1.0000   data required time
            -0.2400   data arrival time
-------------------------------------------------------------
             0.7600   slack (MET)
"""


class _SpecKwargs(TypedDict):
    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="OpenStaProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _record(version: str = OPENSTA_VERSION, return_code: int = 0) -> dict:
    return {"opensta_version": version, "return_code": return_code}


def _stub_sta(tmp_path: Path, version: str = OPENSTA_VERSION) -> Path:
    bindir = tmp_path / "textlayout-opensta" / "bin"
    bindir.mkdir(parents=True)
    stub = bindir / "sta"
    stub.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"REPORT = {CANONICAL_REPORT!r}\n"
        "if '-version' in sys.argv:\n"
        f"    print('{version}')\n"
        "    raise SystemExit(0)\n"
        "Path('timing_report.txt').write_text(REPORT)\n"
        "print('WORST_SLACK_NS 0.76')\n",
        encoding="utf-8",
    )
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    return stub


def test_probe_spec_for_opensta_is_an_executable_probe() -> None:
    spec = load_probe_specs()[82]
    assert spec.executables == ("sta",)
    assert spec.env_var == OPENSTA_ENV_VAR
    assert spec.modules == ()


def test_manifest_pins_tarball_and_gpl_external_process() -> None:
    manifest = json.loads(
        (ROOT / "docs/integrations/plugins/082-opensta.json").read_text(encoding="utf-8")
    )
    assert manifest["id"] == 82
    assert manifest["license"] == "GPL-3.0"
    assert manifest["install"]["kind"] == "external-binary"
    assert manifest["install"]["pins"]["tarball_sha256"] == OPENSTA_TARBALL_SHA256
    command = manifest["install"]["command"]
    assert OPENSTA_TARBALL_SHA256 in command
    assert "apt-get" not in command and "sudo" not in command.replace("no sudo", "")
    assert manifest["smoke"]["expected"]["slack_ns"] == EXPECTED_SLACK_NS


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(OPENSTA_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    target = next(t for t in load_targets() if t.id == 82)
    probe = probe_target(target, load_probe_specs()[82], roots=[tmp_path])
    assert probe.status == MISSING


def test_probe_reports_found_with_stub_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = _stub_sta(tmp_path)
    monkeypatch.setenv(OPENSTA_ENV_VAR, str(stub))
    target = next(t for t in load_targets() if t.id == 82)
    probe = probe_target(target, load_probe_specs()[82], roots=[tmp_path])
    assert probe.status == FOUND


def test_discover_accepts_prefix_directory_and_env_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = _stub_sta(tmp_path)
    assert discover_opensta(str(stub.parent.parent)) == str(stub.resolve())
    monkeypatch.setenv(OPENSTA_ENV_VAR, str(stub))
    assert discover_opensta() == str(stub.resolve())
    assert discover_opensta(str(tmp_path / "nope")) is None


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = OpenStaAdapter()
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
    assert adapter.name == "opensta"


def test_absent_install_prepare_then_execute_is_skipped(tmp_path: Path) -> None:
    adapter = OpenStaAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, executable=str(tmp_path / "missing-sta"))
    assert result.status == "skipped"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    assert adapter.to_evidence(result)["status"] == "SKIPPED_SOLVER_ABSENT"
    assert not adapter.verify(result)


def test_prepare_refuses_existing_directory(tmp_path: Path) -> None:
    out = tmp_path / "run"
    out.mkdir()
    assert OpenStaAdapter().prepare(**_spec_kwargs(), output_dir=out).status == "failed"


def test_execute_without_output_directory_is_failed() -> None:
    prepared = SimulationResult(status="prepared", solver="opensta", readiness_level=2, reason="x")
    assert OpenStaAdapter().execute(prepared).status == "failed"


def test_default_input_is_the_predeclared_timing_case() -> None:
    inputs = default_input()
    assert inputs.expected_arrival_ns == 0.24
    assert inputs.expected_slack_ns == 0.76


def test_parse_timing_report_extracts_hand_calc_numbers() -> None:
    parsed = parse_timing_report(CANONICAL_REPORT)
    assert parsed["arrival_ns"] == EXPECTED_ARRIVAL_NS
    assert parsed["slack_ns"] == EXPECTED_SLACK_NS
    assert parsed["slack_status"] == "MET"
    assert parsed["stage_delays_ns"] == [0.12, 0.12]


def test_assessment_accepts_canonical_run(tmp_path: Path) -> None:
    report = tmp_path / "timing_report.txt"
    report.write_text(CANONICAL_REPORT, encoding="utf-8")
    assessment = assess_opensta_run(_record(), report, "WORST_SLACK_NS 0.76\n")
    assert assessment.all_gates_pass
    assert assessment.arrival_abs_error_ns == 0.0
    assert assessment.slack_abs_error_ns == 0.0


def test_assessment_rejects_tampered_report(tmp_path: Path) -> None:
    report = tmp_path / "timing_report.txt"
    report.write_text(
        CANONICAL_REPORT.replace("0.7600   slack", "0.6600   slack"), encoding="utf-8"
    )
    assessment = assess_opensta_run(_record(), report, "WORST_SLACK_NS 0.76\n")
    assert not assessment.all_gates_pass


def test_assessment_rejects_violated_and_wrong_version(tmp_path: Path) -> None:
    report = tmp_path / "timing_report.txt"
    report.write_text(CANONICAL_REPORT.replace("slack (MET)", "slack (VIOLATED)"), encoding="utf-8")
    assert not assess_opensta_run(_record(), report, "WORST_SLACK_NS 0.76\n").all_gates_pass
    report.write_text(CANONICAL_REPORT, encoding="utf-8")
    assert not assess_opensta_run(
        _record(version="3.1.0"), report, "WORST_SLACK_NS 0.76\n"
    ).all_gates_pass
    assert not assess_opensta_run(
        _record(return_code=1), report, "WORST_SLACK_NS 0.76\n"
    ).all_gates_pass


@pytest.mark.skipif(os.name == "nt", reason="stub is a POSIX script")
def test_stub_execute_path_passes_gate(tmp_path: Path) -> None:
    stub = _stub_sta(tmp_path)
    adapter = OpenStaAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    result = adapter.execute(prepared, executable=str(stub))
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["slack_ns"] == EXPECTED_SLACK_NS
    assert adapter.verify(result)
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assert adapter.parse(tmp_path / "run").all_gates_pass


@pytest.mark.skipif(os.name == "nt", reason="stub is a POSIX script")
def test_stub_wrong_version_is_skipped_not_executed(tmp_path: Path) -> None:
    stub = _stub_sta(tmp_path, version="3.1.0")
    adapter = OpenStaAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    assert adapter.execute(prepared, executable=str(stub)).status == "skipped"


def test_verify_rejects_fabricated_pass_without_evidence() -> None:
    adapter = OpenStaAdapter()
    fabricated = SimulationResult(
        status="executed",
        solver="opensta",
        readiness_level=4,
        reason="fabricated",
        extracted_quantities={
            "all_gates_pass": True,
            "slack_ns": EXPECTED_SLACK_NS,
            "arrival_ns": EXPECTED_ARRIVAL_NS,
            "slack_comparison": target_comparison(0.76, 0.76, 0.2, "slack"),
        },
        target_comparison=target_comparison(0.76, 0.76, 0.2, "slack"),
    )
    assert not adapter.verify(fabricated)


def test_retained_evidence_assesses_clean() -> None:
    assessment = OpenStaAdapter().parse(RETAINED)
    assert assessment.all_gates_pass
    assert assessment.arrival_ns == EXPECTED_ARRIVAL_NS
    assert assessment.slack_ns == EXPECTED_SLACK_NS
    assert assessment.stage_delays_ns == [0.12, 0.12]


@pytest.mark.skipif(
    os.environ.get("TEXTLAYOUT_OPENSTA_LIVE") != "1",
    reason="live OpenSTA test requires TEXTLAYOUT_OPENSTA_LIVE=1",
)
def test_live_opensta_execute_path_passes_gate(tmp_path: Path) -> None:
    adapter = OpenStaAdapter()
    if not adapter.available():
        pytest.skip("pinned OpenSTA 3.2.0 install absent")
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["arrival_ns"] == EXPECTED_ARRIVAL_NS
    assert result.extracted_quantities["slack_ns"] == EXPECTED_SLACK_NS
    assert adapter.verify(result)


@pytest.mark.skipif(os.name == "nt", reason="stub is a POSIX script")
def test_verify_reassesses_retained_report(tmp_path: Path) -> None:
    stub = _stub_sta(tmp_path)
    adapter = OpenStaAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    result = adapter.execute(prepared, executable=str(stub))
    assert adapter.verify(result)
    report = tmp_path / "run" / "timing_report.txt"
    report.write_text(
        report.read_text(encoding="utf-8").replace("0.7600   slack", "0.6600   slack"),
        encoding="utf-8",
    )
    assert not adapter.verify(result)
