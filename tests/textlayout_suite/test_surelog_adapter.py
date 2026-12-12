"""Surelog typed adapter: absent-tool honesty, elaboration, source anchor.

Deterministic tests run without Surelog installed: probe spec,
manifest pins, strict log assessment (including tampered-log
rejection), and the adapter run path behind a stub ``surelog`` that
writes a canonical elaboration log and UHDM database.  The live
test runs against the real pinned Surelog 1.96 conda-forge install;
it runs only with TEXTLAYOUT_SURELOG_LIVE=1 and skips when the
install is absent.  Surelog is Apache-2.0 and is only ever an
external process here.
"""

from __future__ import annotations

import hashlib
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
from textlayout.solvers.surelog_adapter import (
    EXPECTED_INSTANCES,
    EXPECTED_LEAF_INSTANCES,
    SURELOG_ENV_VAR,
    SURELOG_PACKAGE_SHA256,
    SURELOG_VERSION,
    SurelogAdapter,
    assess_surelog_run,
    default_input,
    discover_surelog,
    expected_from_source,
    parse_elaboration_log,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED = ROOT / "docs/progress/evidence/2026-12-12-162100"

CANONICAL_LOG = """\
[INF:CP0303] probe.sv:2:1: Compile module "work@leaf".
[INF:CP0303] probe.sv:10:1: Compile module "work@top".
[NTE:EL0508] Nb Top level modules: 1.
[NTE:EL0509] Max instance depth: 2.
[NTE:EL0510] Nb instances: 3.
[NTE:EL0511] Nb leaf instances: 2.
[INF:UH0708] Writing UHDM DB: slpp_all/surelog.uhdm ...
[  FATAL] : 0
[ SYNTAX] : 0
[  ERROR] : 0
[WARNING] : 2
[   NOTE] : 5
"""

STUB_UHDM = b"stub-uhdm-database-bytes"


class _SpecKwargs(TypedDict):
    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="SurelogProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _record(uhdm: Path, version: str = SURELOG_VERSION, return_code: int = 0) -> dict:
    return {
        "surelog_version": version,
        "return_code": return_code,
        "uhdm_bytes": uhdm.stat().st_size,
        "uhdm_sha256": hashlib.sha256(uhdm.read_bytes()).hexdigest(),
    }


def _stub_surelog(tmp_path: Path, version: str = SURELOG_VERSION) -> Path:
    bindir = tmp_path / "textlayout-surelog" / "bin"
    bindir.mkdir(parents=True)
    stub = bindir / "surelog"
    stub.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"LOG = {CANONICAL_LOG!r}\n"
        f"UHDM = {STUB_UHDM!r}\n"
        "if '--version' in sys.argv:\n"
        f"    print('VERSION: {version}')\n"
        "    raise SystemExit(0)\n"
        "Path('slpp_all').mkdir(exist_ok=True)\n"
        "Path('slpp_all/surelog.uhdm').write_bytes(UHDM)\n"
        "Path('slpp_all/surelog.log').write_text(LOG)\n"
        "print(LOG)\n",
        encoding="utf-8",
    )
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    return stub


def test_probe_spec_for_surelog_is_an_executable_probe() -> None:
    spec = load_probe_specs()[84]
    assert spec.executables == ("surelog",)
    assert spec.env_var == SURELOG_ENV_VAR
    assert spec.modules == ()


def test_manifest_pins_package_and_apache_external_process() -> None:
    manifest = json.loads(
        (ROOT / "docs/integrations/plugins/084-surelog.json").read_text(encoding="utf-8")
    )
    assert manifest["id"] == 84
    assert manifest["license"] == "Apache-2.0"
    assert manifest["install"]["kind"] == "external-binary"
    assert manifest["install"]["pins"]["package_sha256"] == SURELOG_PACKAGE_SHA256
    command = manifest["install"]["command"]
    assert SURELOG_PACKAGE_SHA256 in command
    assert "apt-get" not in command and "sudo" not in command.replace("no sudo", "")
    assert manifest["smoke"]["expected"]["instances"] == EXPECTED_INSTANCES


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(SURELOG_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    target = next(t for t in load_targets() if t.id == 84)
    probe = probe_target(target, load_probe_specs()[84], roots=[tmp_path])
    assert probe.status == MISSING


def test_probe_reports_found_with_stub_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = _stub_surelog(tmp_path)
    monkeypatch.setenv(SURELOG_ENV_VAR, str(stub))
    target = next(t for t in load_targets() if t.id == 84)
    probe = probe_target(target, load_probe_specs()[84], roots=[tmp_path])
    assert probe.status == FOUND


def test_discover_accepts_prefix_directory_and_env_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = _stub_surelog(tmp_path)
    assert discover_surelog(str(stub.parent.parent)) == str(stub.resolve())
    monkeypatch.setenv(SURELOG_ENV_VAR, str(stub))
    assert discover_surelog() == str(stub.resolve())
    assert discover_surelog(str(tmp_path / "nope")) is None


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = SurelogAdapter()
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
    assert adapter.name == "surelog"


def test_absent_install_prepare_then_execute_is_skipped(tmp_path: Path) -> None:
    adapter = SurelogAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, executable=str(tmp_path / "missing-surelog"))
    assert result.status == "skipped"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    assert adapter.to_evidence(result)["status"] == "SKIPPED_SOLVER_ABSENT"
    assert not adapter.verify(result)


def test_prepare_refuses_existing_directory(tmp_path: Path) -> None:
    out = tmp_path / "run"
    out.mkdir()
    assert SurelogAdapter().prepare(**_spec_kwargs(), output_dir=out).status == "failed"


def test_execute_without_output_directory_is_failed() -> None:
    prepared = SimulationResult(status="prepared", solver="surelog", readiness_level=2, reason="x")
    assert SurelogAdapter().execute(prepared).status == "failed"


def test_default_input_is_the_predeclared_elaboration_case() -> None:
    inputs = default_input()
    assert inputs.expected_instances == 3
    assert inputs.expected_leaf_instances == 2
    assert inputs.expected_max_depth == 2


def test_expected_from_source_recounts_the_design() -> None:
    expected = expected_from_source()
    assert expected["compiled_modules"] == ["leaf", "top"]
    assert expected["instances"] == EXPECTED_INSTANCES
    assert expected["leaf_instances"] == EXPECTED_LEAF_INSTANCES
    assert expected["leaf_instance_names"] == ["u_add1", "u_add2"]


def test_parse_elaboration_log_extracts_counts() -> None:
    parsed = parse_elaboration_log(CANONICAL_LOG)
    assert parsed["compiled_modules"] == ["leaf", "top"]
    assert parsed["top_modules"] == 1
    assert parsed["instances"] == EXPECTED_INSTANCES
    assert parsed["leaf_instances"] == EXPECTED_LEAF_INSTANCES
    assert parsed["max_depth"] == 2
    assert parsed["errors"] == 0
    assert parsed["writes_uhdm"] is True


def test_assessment_accepts_canonical_run(tmp_path: Path) -> None:
    uhdm = tmp_path / "surelog.uhdm"
    uhdm.write_bytes(STUB_UHDM)
    assessment = assess_surelog_run(_record(uhdm), CANONICAL_LOG, uhdm)
    assert assessment.all_gates_pass
    assert assessment.uhdm_sha256_ok


def test_assessment_rejects_tampered_log_and_uhdm(tmp_path: Path) -> None:
    uhdm = tmp_path / "surelog.uhdm"
    uhdm.write_bytes(STUB_UHDM)
    record = _record(uhdm)
    tampered = CANONICAL_LOG.replace("Nb instances: 3", "Nb instances: 4")
    assert not assess_surelog_run(record, tampered, uhdm).all_gates_pass
    uhdm.write_bytes(b"different-bytes")
    assert not assess_surelog_run(record, CANONICAL_LOG, uhdm).all_gates_pass


def test_assessment_rejects_truncated_log_without_error_count(tmp_path: Path) -> None:
    uhdm = tmp_path / "surelog.uhdm"
    uhdm.write_bytes(STUB_UHDM)
    truncated = CANONICAL_LOG.split("[  ERROR]")[0]
    assert "[  ERROR]" not in truncated
    assert not assess_surelog_run(_record(uhdm), truncated, uhdm).all_gates_pass


def test_assessment_rejects_errors_and_wrong_version(tmp_path: Path) -> None:
    uhdm = tmp_path / "surelog.uhdm"
    uhdm.write_bytes(STUB_UHDM)
    errored = CANONICAL_LOG.replace("[ SYNTAX] : 0", "[ SYNTAX] : 3")
    assert not assess_surelog_run(_record(uhdm), errored, uhdm).all_gates_pass
    assert not assess_surelog_run(_record(uhdm, version="1.95"), CANONICAL_LOG, uhdm).all_gates_pass
    assert not assess_surelog_run(_record(uhdm, return_code=3), CANONICAL_LOG, uhdm).all_gates_pass


@pytest.mark.skipif(os.name == "nt", reason="stub is a POSIX script")
def test_stub_execute_path_passes_gate(tmp_path: Path) -> None:
    stub = _stub_surelog(tmp_path)
    adapter = SurelogAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    result = adapter.execute(prepared, executable=str(stub))
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["instances"] == EXPECTED_INSTANCES
    assert adapter.verify(result)
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assert adapter.parse(tmp_path / "run").all_gates_pass


@pytest.mark.skipif(os.name == "nt", reason="stub is a POSIX script")
def test_stub_wrong_version_is_skipped_not_executed(tmp_path: Path) -> None:
    stub = _stub_surelog(tmp_path, version="1.95")
    adapter = SurelogAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    assert adapter.execute(prepared, executable=str(stub)).status == "skipped"


def test_verify_rejects_fabricated_pass_without_evidence() -> None:
    adapter = SurelogAdapter()
    fabricated = SimulationResult(
        status="executed",
        solver="surelog",
        readiness_level=4,
        reason="fabricated",
        extracted_quantities={
            "all_gates_pass": True,
            "instances": EXPECTED_INSTANCES,
            "leaf_instances": EXPECTED_LEAF_INSTANCES,
            "errors": 0,
            "instances_comparison": target_comparison(3.0, 3.0, 1.0, "instances"),
        },
        target_comparison=target_comparison(3.0, 3.0, 1.0, "instances"),
    )
    assert not adapter.verify(fabricated)


def test_retained_evidence_assesses_clean() -> None:
    assessment = SurelogAdapter().parse(RETAINED)
    assert assessment.all_gates_pass
    assert assessment.instances == EXPECTED_INSTANCES
    assert assessment.leaf_instances == EXPECTED_LEAF_INSTANCES
    assert assessment.compiled_modules == ["leaf", "top"]


@pytest.mark.skipif(
    os.environ.get("TEXTLAYOUT_SURELOG_LIVE") != "1",
    reason="live Surelog test requires TEXTLAYOUT_SURELOG_LIVE=1",
)
def test_live_surelog_execute_path_passes_gate(tmp_path: Path) -> None:
    adapter = SurelogAdapter()
    if not adapter.available():
        pytest.skip("pinned Surelog 1.96 install absent")
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["instances"] == EXPECTED_INSTANCES
    assert result.extracted_quantities["errors"] == 0
    assert adapter.verify(result)


@pytest.mark.skipif(os.name == "nt", reason="stub is a POSIX script")
def test_verify_reassesses_retained_log(tmp_path: Path) -> None:
    stub = _stub_surelog(tmp_path)
    adapter = SurelogAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    result = adapter.execute(prepared, executable=str(stub))
    assert adapter.verify(result)
    stdout = tmp_path / "run" / "surelog.stdout.txt"
    stdout.write_text(
        stdout.read_text(encoding="utf-8").replace("Nb instances: 3", "Nb instances: 4"),
        encoding="utf-8",
    )
    assert not adapter.verify(result)
