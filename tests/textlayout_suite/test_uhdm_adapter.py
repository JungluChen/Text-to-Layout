"""UHDM typed adapter: absent-tool honesty, design tree, hand-count anchor.

Deterministic tests run without UHDM installed: probe spec,
manifest pins, strict output assessment (including tampered-output
rejection), and the adapter run path behind a stub prefix
(``uhdm-dump``/``uhdm-hier``/compiler) that writes canonical probe
output.  The live test runs against the real pinned UHDM 1.96
conda-forge install; it runs only with TEXTLAYOUT_UHDM_LIVE=1 and
skips when the install is absent.  UHDM is Apache-2.0 and is only
ever used through external processes here.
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
from textlayout.solvers.uhdm_adapter import (
    EXPECTED_CHILDREN,
    EXPECTED_INSTANCES,
    UHDM_ENV_VAR,
    UHDM_PACKAGE_SHA256,
    UHDM_VERSION,
    UhdmAdapter,
    assess_uhdm_run,
    default_input,
    discover_uhdm,
    parse_hier_output,
    parse_probe_output,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED = ROOT / "docs/progress/evidence/2026-12-12-163000"

CANONICAL_TREE = """\
DESIGN work@top
TOP top work@top
CHILD u_add1 leaf
PORT u_add1.a dir=1
PORT u_add1.b dir=1
PORT u_add1.y dir=2
CHILD u_add2 leaf
PORT u_add2.a dir=1
PORT u_add2.b dir=1
PORT u_add2.y dir=2
"""
CANONICAL_BUILD = CANONICAL_TREE + "SAVED probe.uhdm\n"
CANONICAL_READ = CANONICAL_TREE + "RESTORED 1\n"
CANONICAL_HIER = """\
Design name: work@top
Instance tree:
top
top.u_add1
top.u_add2
"""
STUB_UHDM = b"stub-uhdm-database-bytes"


class _SpecKwargs(TypedDict):
    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="UhdmProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _record(uhdm: Path, version: str = UHDM_VERSION, return_code: int = 0) -> dict:
    return {
        "uhdm_version": version,
        "return_code": return_code,
        "uhdm_bytes": uhdm.stat().st_size,
        "uhdm_sha256": hashlib.sha256(uhdm.read_bytes()).hexdigest(),
    }


def _write_exe(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _stub_prefix(tmp_path: Path, version: str = UHDM_VERSION) -> Path:
    bindir = tmp_path / "textlayout-uhdm" / "bin"
    dump = _write_exe(
        bindir / "uhdm-dump",
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "if '--version' in sys.argv:\n"
        f"    print('{version}', file=sys.stderr)\n",
    )
    _write_exe(
        bindir / "uhdm-hier",
        f"#!/usr/bin/env python3\nprint({CANONICAL_HIER!r}, end='')\n",
    )
    # Stub compiler: writes a stub probe binary that prints the
    # canonical build/read output and the stub UHDM database.
    probe_script = (
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"BUILD = {CANONICAL_BUILD!r}\n"
        f"READ = {CANONICAL_READ!r}\n"
        f"UHDM = {STUB_UHDM!r}\n"
        "if sys.argv[1] == 'build':\n"
        "    Path(sys.argv[2]).write_bytes(UHDM)\n"
        "    print(BUILD, end='')\n"
        "else:\n"
        "    print(READ, end='')\n"
    )
    _write_exe(
        bindir / "x86_64-conda-linux-gnu-g++",
        "#!/usr/bin/env python3\n"
        "import stat, sys\n"
        "from pathlib import Path\n"
        f"PROBE = {probe_script!r}\n"
        "out = Path(sys.argv[sys.argv.index('-o') + 1])\n"
        "out.write_text(PROBE)\n"
        "out.chmod(out.stat().st_mode | stat.S_IXUSR)\n",
    )
    return dump


def test_probe_spec_for_uhdm_is_an_executable_probe() -> None:
    spec = load_probe_specs()[85]
    assert spec.executables == ("uhdm-dump",)
    assert spec.env_var == UHDM_ENV_VAR
    assert spec.modules == ()


def test_manifest_pins_package_and_apache_external_process() -> None:
    manifest = json.loads(
        (ROOT / "docs/integrations/plugins/085-uhdm.json").read_text(encoding="utf-8")
    )
    assert manifest["id"] == 85
    assert manifest["license"] == "Apache-2.0"
    assert manifest["install"]["kind"] == "external-binary"
    assert manifest["install"]["pins"]["package_sha256"] == UHDM_PACKAGE_SHA256
    command = manifest["install"]["command"]
    assert UHDM_PACKAGE_SHA256 in command
    assert "apt-get" not in command and "sudo" not in command.replace("no sudo", "")
    assert manifest["smoke"]["expected"]["instances"] == EXPECTED_INSTANCES


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(UHDM_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    target = next(t for t in load_targets() if t.id == 85)
    probe = probe_target(target, load_probe_specs()[85], roots=[tmp_path])
    assert probe.status == MISSING


def test_probe_reports_found_with_stub_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = _stub_prefix(tmp_path)
    monkeypatch.setenv(UHDM_ENV_VAR, str(stub))
    target = next(t for t in load_targets() if t.id == 85)
    probe = probe_target(target, load_probe_specs()[85], roots=[tmp_path])
    assert probe.status == FOUND


def test_discover_accepts_prefix_directory_and_env_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = _stub_prefix(tmp_path)
    assert discover_uhdm(str(stub.parent.parent)) == str(stub.resolve())
    monkeypatch.setenv(UHDM_ENV_VAR, str(stub))
    assert discover_uhdm() == str(stub.resolve())
    assert discover_uhdm(str(tmp_path / "nope")) is None


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = UhdmAdapter()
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
    assert adapter.name == "uhdm"


def test_absent_install_prepare_then_execute_is_skipped(tmp_path: Path) -> None:
    adapter = UhdmAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, executable=str(tmp_path / "missing-uhdm-dump"))
    assert result.status == "skipped"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    assert adapter.to_evidence(result)["status"] == "SKIPPED_SOLVER_ABSENT"
    assert not adapter.verify(result)


def test_prepare_refuses_existing_directory(tmp_path: Path) -> None:
    out = tmp_path / "run"
    out.mkdir()
    assert UhdmAdapter().prepare(**_spec_kwargs(), output_dir=out).status == "failed"


def test_execute_without_output_directory_is_failed() -> None:
    prepared = SimulationResult(status="prepared", solver="uhdm", readiness_level=2, reason="x")
    assert UhdmAdapter().execute(prepared).status == "failed"


def test_default_input_is_the_predeclared_design_tree() -> None:
    inputs = default_input()
    assert inputs.expected_instances == 3
    assert inputs.expected_ports == 6
    assert inputs.children == EXPECTED_CHILDREN


def test_parse_probe_output_extracts_tree() -> None:
    parsed = parse_probe_output(CANONICAL_READ)
    assert parsed["designs"] == ["work@top"]
    assert parsed["children"] == list(EXPECTED_CHILDREN)
    assert parsed["child_defs"] == ["leaf", "leaf"]
    assert len(parsed["ports"]) == 6
    assert parsed["restored"] == 1
    assert parsed["restore_failed"] is False


def test_parse_hier_output_extracts_instances() -> None:
    parsed = parse_hier_output(CANONICAL_HIER)
    assert parsed["design"] == "work@top"
    assert parsed["hierarchy"] == ["top", "top.u_add1", "top.u_add2"]
    assert parsed["instances"] == EXPECTED_INSTANCES


def test_assessment_accepts_canonical_run(tmp_path: Path) -> None:
    uhdm = tmp_path / "probe.uhdm"
    uhdm.write_bytes(STUB_UHDM)
    assessment = assess_uhdm_run(
        _record(uhdm), CANONICAL_BUILD, CANONICAL_READ, CANONICAL_HIER, uhdm
    )
    assert assessment.all_gates_pass
    assert assessment.ports == 6
    assert assessment.input_ports == 4
    assert assessment.output_ports == 2


def test_assessment_rejects_tampered_output_and_uhdm(tmp_path: Path) -> None:
    uhdm = tmp_path / "probe.uhdm"
    uhdm.write_bytes(STUB_UHDM)
    record = _record(uhdm)
    tampered = CANONICAL_READ.replace("u_add2", "u_add3")
    assert not assess_uhdm_run(
        record, CANONICAL_BUILD, tampered, CANONICAL_HIER, uhdm
    ).all_gates_pass
    short_hier = CANONICAL_HIER.replace("top.u_add2\n", "")
    assert not assess_uhdm_run(
        record, CANONICAL_BUILD, CANONICAL_READ, short_hier, uhdm
    ).all_gates_pass
    uhdm.write_bytes(b"different-bytes")
    assert not assess_uhdm_run(
        record, CANONICAL_BUILD, CANONICAL_READ, CANONICAL_HIER, uhdm
    ).all_gates_pass


def test_assessment_rejects_restore_failure_and_wrong_version(tmp_path: Path) -> None:
    uhdm = tmp_path / "probe.uhdm"
    uhdm.write_bytes(STUB_UHDM)
    failed = "RESTORE_FAILED Premature EOF\n"
    assert not assess_uhdm_run(
        _record(uhdm), CANONICAL_BUILD, failed, CANONICAL_HIER, uhdm
    ).all_gates_pass
    assert not assess_uhdm_run(
        _record(uhdm, version="1.95"), CANONICAL_BUILD, CANONICAL_READ, CANONICAL_HIER, uhdm
    ).all_gates_pass
    assert not assess_uhdm_run(
        _record(uhdm, return_code=3), CANONICAL_BUILD, CANONICAL_READ, CANONICAL_HIER, uhdm
    ).all_gates_pass


@pytest.mark.skipif(os.name == "nt", reason="stub is a POSIX script")
def test_stub_execute_path_passes_gate(tmp_path: Path) -> None:
    stub = _stub_prefix(tmp_path)
    adapter = UhdmAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    result = adapter.execute(prepared, executable=str(stub))
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["instances"] == EXPECTED_INSTANCES
    assert adapter.verify(result)
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assert adapter.parse(tmp_path / "run").all_gates_pass


@pytest.mark.skipif(os.name == "nt", reason="stub is a POSIX script")
@pytest.mark.skipif(os.name == "nt", reason="stub is a POSIX script")
def test_stub_execute_with_relative_output_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = _stub_prefix(tmp_path)
    monkeypatch.chdir(tmp_path)
    adapter = UhdmAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=Path("out/run"))
    result = adapter.execute(prepared, executable=str(stub))
    assert result.status == "executed", result.reason
    assert adapter.verify(result)


def test_stub_wrong_version_is_skipped_not_executed(tmp_path: Path) -> None:
    stub = _stub_prefix(tmp_path, version="1.95")
    adapter = UhdmAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    assert adapter.execute(prepared, executable=str(stub)).status == "skipped"


def test_verify_rejects_fabricated_pass_without_evidence() -> None:
    adapter = UhdmAdapter()
    fabricated = SimulationResult(
        status="executed",
        solver="uhdm",
        readiness_level=4,
        reason="fabricated",
        extracted_quantities={
            "all_gates_pass": True,
            "instances": EXPECTED_INSTANCES,
            "children": list(EXPECTED_CHILDREN),
            "ports": 6,
            "instances_comparison": target_comparison(3.0, 3.0, 1.0, "instances"),
        },
        target_comparison=target_comparison(3.0, 3.0, 1.0, "instances"),
    )
    assert not adapter.verify(fabricated)


def test_retained_evidence_assesses_clean() -> None:
    assessment = UhdmAdapter().parse(RETAINED)
    assert assessment.all_gates_pass
    assert assessment.instances == EXPECTED_INSTANCES
    assert assessment.children == list(EXPECTED_CHILDREN)
    assert assessment.ports == 6


@pytest.mark.skipif(
    os.environ.get("TEXTLAYOUT_UHDM_LIVE") != "1",
    reason="live UHDM test requires TEXTLAYOUT_UHDM_LIVE=1",
)
def test_live_uhdm_execute_path_passes_gate(tmp_path: Path) -> None:
    adapter = UhdmAdapter()
    if not adapter.available():
        pytest.skip("pinned UHDM 1.96 install absent")
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["instances"] == EXPECTED_INSTANCES
    assert result.extracted_quantities["ports"] == 6
    assert adapter.verify(result)


@pytest.mark.skipif(os.name == "nt", reason="stub is a POSIX script")
def test_verify_reassesses_retained_output(tmp_path: Path) -> None:
    stub = _stub_prefix(tmp_path)
    adapter = UhdmAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    result = adapter.execute(prepared, executable=str(stub))
    assert adapter.verify(result)
    hier = tmp_path / "run" / "uhdm-hier.stdout.txt"
    hier.write_text(
        hier.read_text(encoding="utf-8").replace("top.u_add2", "top.u_add3"),
        encoding="utf-8",
    )
    assert not adapter.verify(result)
