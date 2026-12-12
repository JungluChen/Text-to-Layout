"""Yosys typed adapter: absent-tool honesty, synthesis, truth table.

Deterministic tests run without Yosys installed: they exercise the
missing-install path, the strict netlist assessment (including a
tampered-netlist rejection and the subtraction control), the adapter
run path behind a stub ``yosys`` executable that writes a canonical
ripple-carry netlist, and the probe spec.  The live test runs against
the real pinned conda-forge Yosys 0.71 isolated install; it runs only
with TEXTLAYOUT_YOSYS_LIVE=1 and skips when the install is absent.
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
from textlayout.solvers.yosys_adapter import (
    TRUTH_ROWS,
    YOSYS_ENV_VAR,
    YOSYS_PACKAGE_SHA256,
    YOSYS_VERSION,
    YosysAdapter,
    assess_yosys_run,
    default_input,
    discover_yosys,
    evaluate_netlist,
    truth_table_mismatches,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED = ROOT / "docs/progress/evidence/2026-12-12-033000"


class _SpecKwargs(TypedDict):
    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="YosysProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _canonical_module() -> dict:
    """A hand-built ripple-carry adder netlist in Yosys JSON shape."""

    next_bit = 2
    cells: dict[str, dict] = {}

    def new_bit() -> int:
        nonlocal next_bit
        bit = next_bit
        next_bit += 1
        return bit

    a_bits = [new_bit() for _ in range(4)]
    b_bits = [new_bit() for _ in range(4)]
    s_bits: list[int] = []
    carry = 0  # constant zero net
    for index in range(4):
        axb = new_bit()
        cells[f"xor{index}"] = {
            "type": "$_XOR_",
            "connections": {"A": [a_bits[index]], "B": [b_bits[index]], "Y": [axb]},
        }
        s_bit = new_bit()
        cells[f"sum{index}"] = {
            "type": "$_XOR_",
            "connections": {"A": [axb], "B": [carry], "Y": [s_bit]},
        }
        s_bits.append(s_bit)
        ab = new_bit()
        cells[f"and{index}"] = {
            "type": "$_AND_",
            "connections": {"A": [a_bits[index]], "B": [b_bits[index]], "Y": [ab]},
        }
        caxb = new_bit()
        cells[f"cand{index}"] = {
            "type": "$_AND_",
            "connections": {"A": [axb], "B": [carry], "Y": [caxb]},
        }
        carry_out = new_bit()
        cells[f"or{index}"] = {
            "type": "$_OR_",
            "connections": {"A": [ab], "B": [caxb], "Y": [carry_out]},
        }
        carry = carry_out
    s_bits.append(carry)
    return {
        "ports": {
            "a": {"direction": "input", "bits": a_bits},
            "b": {"direction": "input", "bits": b_bits},
            "s": {"direction": "output", "bits": s_bits},
        },
        "cells": cells,
    }


def _write_netlist(path: Path, module: dict | None = None) -> Path:
    payload = {"modules": {"adder4": module or _canonical_module()}}
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _record(version: str = YOSYS_VERSION, return_code: int = 0) -> dict:
    return {"yosys_version": version, "return_code": return_code}


def _stub_yosys(tmp_path: Path, version: str = YOSYS_VERSION) -> Path:
    prefix = tmp_path / "textlayout-yosys"
    bindir = prefix / "bin"
    bindir.mkdir(parents=True)
    netlist = json.dumps({"modules": {"adder4": _canonical_module()}})
    stub = bindir / "yosys"
    stub.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"NETLIST = {netlist!r}\n"
        "if '-V' in sys.argv:\n"
        f"    print('Yosys {version}+ (git sha1 stub)')\n"
        "    raise SystemExit(0)\n"
        "Path('netlist.json').write_text(NETLIST)\n"
        "Path('netlist.v').write_text('module adder4; endmodule\\n')\n"
        "Path('yosys.log').write_text('stub log\\n')\n",
        encoding="utf-8",
    )
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    return stub


# --- Probe registration / manifest -------------------------------------------


def test_probe_spec_for_yosys_is_an_executable_probe() -> None:
    spec = load_probe_specs()[62]
    assert spec.executables == ("yosys",)
    assert spec.env_var == YOSYS_ENV_VAR
    assert spec.modules == ()


def test_manifest_pins_package_and_installer_hashes() -> None:
    manifest = json.loads(
        (ROOT / "docs/integrations/plugins/062-yosys.json").read_text(encoding="utf-8")
    )
    assert manifest["id"] == 62
    assert manifest["install"]["kind"] == "external-binary"
    assert manifest["install"]["pins"]["package_sha256"] == YOSYS_PACKAGE_SHA256
    command = manifest["install"]["command"]
    assert "yosys=0.71=py312h51a3fdd_2" in command
    assert YOSYS_PACKAGE_SHA256 in command
    assert "apt" not in command.replace("No apt", "").replace("no apt", "")
    assert manifest["smoke"]["expected"]["matching_rows"] == TRUTH_ROWS


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(YOSYS_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    target = next(t for t in load_targets() if t.id == 62)
    probe = probe_target(target, load_probe_specs()[62], roots=[tmp_path])
    assert probe.status == MISSING


def test_probe_reports_found_with_stub_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = _stub_yosys(tmp_path)
    monkeypatch.setenv(YOSYS_ENV_VAR, str(stub))
    target = next(t for t in load_targets() if t.id == 62)
    probe = probe_target(target, load_probe_specs()[62], roots=[tmp_path])
    assert probe.status == FOUND


def test_discover_accepts_prefix_directory_and_env_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = _stub_yosys(tmp_path)
    assert discover_yosys(str(stub.parent.parent)) == str(stub.resolve())
    monkeypatch.setenv(YOSYS_ENV_VAR, str(stub))
    assert discover_yosys() == str(stub.resolve())
    assert discover_yosys(str(tmp_path / "nope")) is None


# --- Adapter shape / absent-tool honesty -------------------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = YosysAdapter()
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
    assert adapter.name == "yosys"


def test_absent_install_prepare_then_execute_is_skipped(tmp_path: Path) -> None:
    adapter = YosysAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, executable=str(tmp_path / "missing-yosys"))
    assert result.status == "skipped"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    assert adapter.to_evidence(result)["status"] == "SKIPPED_SOLVER_ABSENT"
    assert not adapter.verify(result)


def test_prepare_refuses_existing_directory(tmp_path: Path) -> None:
    out = tmp_path / "run"
    out.mkdir()
    result = YosysAdapter().prepare(**_spec_kwargs(), output_dir=out)
    assert result.status == "failed"


def test_execute_without_output_directory_is_failed() -> None:
    prepared = SimulationResult(status="prepared", solver="yosys", readiness_level=2, reason="x")
    assert YosysAdapter().execute(prepared).status == "failed"


def test_default_input_is_the_predeclared_adder_case() -> None:
    inputs = default_input()
    assert inputs.top_module == "adder4"
    assert inputs.truth_rows == 256


# --- Netlist evaluation / assessment -----------------------------------------


def test_canonical_netlist_matches_integer_addition() -> None:
    module = _canonical_module()
    for a_value, b_value in ((0, 0), (1, 2), (15, 15), (9, 7), (15, 1)):
        assert evaluate_netlist(module, a_value, b_value) == a_value + b_value
    mismatches, _ = truth_table_mismatches(module, "add")
    assert mismatches == 0


def test_subtraction_control_mismatches() -> None:
    mismatches, _ = truth_table_mismatches(_canonical_module(), "sub")
    assert mismatches > 0


def test_assessment_accepts_canonical_run(tmp_path: Path) -> None:
    netlist = _write_netlist(tmp_path / "netlist.json")
    assessment = assess_yosys_run(_record(), netlist)
    assert assessment.all_gates_pass
    assert assessment.matching_rows == 256
    assert assessment.mismatches == 0
    assert assessment.control_mismatches > 0


def test_assessment_rejects_tampered_netlist(tmp_path: Path) -> None:
    module = _canonical_module()
    # Flip one sum XOR into an AND: the truth table must break.
    module["cells"]["sum0"]["type"] = "$_AND_"
    netlist = _write_netlist(tmp_path / "netlist.json", module)
    assessment = assess_yosys_run(_record(), netlist)
    assert not assessment.all_gates_pass
    assert assessment.mismatches > 0


def test_assessment_rejects_wrong_version_and_return_code(tmp_path: Path) -> None:
    netlist = _write_netlist(tmp_path / "netlist.json")
    assert not assess_yosys_run(_record(version="0.70"), netlist).all_gates_pass
    assert not assess_yosys_run(_record(return_code=1), netlist).all_gates_pass


def test_assessment_rejects_unknown_cell_type(tmp_path: Path) -> None:
    module = _canonical_module()
    module["cells"]["sum0"]["type"] = "$_DFF_P_"
    netlist = _write_netlist(tmp_path / "netlist.json", module)
    assessment = assess_yosys_run(_record(), netlist)
    assert not assessment.cell_types_ok
    assert not assessment.all_gates_pass


# --- Stub execution / verify --------------------------------------------------


@pytest.mark.skipif(os.name == "nt", reason="stub is a POSIX script")
def test_stub_execute_path_passes_gate(tmp_path: Path) -> None:
    stub = _stub_yosys(tmp_path)
    adapter = YosysAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    result = adapter.execute(prepared, executable=str(stub))
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["matching_rows"] == 256
    assert adapter.verify(result)
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assert adapter.parse(tmp_path / "run").all_gates_pass


@pytest.mark.skipif(os.name == "nt", reason="stub is a POSIX script")
def test_stub_wrong_version_is_skipped_not_executed(tmp_path: Path) -> None:
    stub = _stub_yosys(tmp_path, version="0.70")
    adapter = YosysAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    result = adapter.execute(prepared, executable=str(stub))
    assert result.status == "skipped"


def test_verify_rejects_fabricated_pass_without_evidence() -> None:
    adapter = YosysAdapter()
    fabricated = SimulationResult(
        status="executed",
        solver="yosys",
        readiness_level=4,
        reason="fabricated",
        extracted_quantities={
            "all_gates_pass": True,
            "matching_rows": 256,
            "mismatches": 0,
            "rows_comparison": target_comparison(256.0, 256.0, 0.1, "rows"),
        },
        target_comparison=target_comparison(256.0, 256.0, 0.1, "rows"),
    )
    assert not adapter.verify(fabricated)


# --- Retained evidence / live -------------------------------------------------


def test_retained_evidence_assesses_clean() -> None:
    assessment = YosysAdapter().parse(RETAINED)
    assert assessment.all_gates_pass
    assert assessment.matching_rows == 256
    assert assessment.mismatches == 0
    assert assessment.control_mismatches == 240
    assert assessment.cell_count == 26
    assert assessment.cell_counts == {"$_AND_": 10, "$_NOT_": 9, "$_XOR_": 7}


@pytest.mark.skipif(
    os.environ.get("TEXTLAYOUT_YOSYS_LIVE") != "1",
    reason="live Yosys test requires TEXTLAYOUT_YOSYS_LIVE=1",
)
def test_live_yosys_execute_path_passes_gate(tmp_path: Path) -> None:
    adapter = YosysAdapter()
    if not adapter.available():
        pytest.skip("pinned Yosys 0.71 install absent")
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["matching_rows"] == 256
    assert result.extracted_quantities["mismatches"] == 0
    assert adapter.verify(result)


@pytest.mark.skipif(os.name == "nt", reason="stub is a POSIX script")
def test_verify_reassesses_retained_netlist(tmp_path: Path) -> None:
    stub = _stub_yosys(tmp_path)
    adapter = YosysAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    result = adapter.execute(prepared, executable=str(stub))
    assert adapter.verify(result)
    netlist = tmp_path / "run" / "netlist.json"
    data = json.loads(netlist.read_text(encoding="utf-8"))
    data["modules"]["adder4"]["cells"]["sum0"]["type"] = "$_AND_"
    netlist.write_text(json.dumps(data), encoding="utf-8")
    assert not adapter.verify(result)
