"""KiCad typed adapter: absent-tool honesty, ERC/netlist execution, reference.

The deterministic tests run without KiCad installed: they exercise the
missing-install path, the strict run-record assessment, the adapter's
run path behind a stub ``kicad-cli`` that writes a canned ERC report
and KiCad netlist for the canonical driven RC low-pass, the
s-expression parser, the netlist validator, schematic authoring from
stub symbol libraries, and the probe spec. The stub is a POSIX script,
so the stub-execution tests skip on Windows. The live test runs the
adapter against the real pinned KiCad 10.0.8 system install; it runs
only with TEXTLAYOUT_KICAD_LIVE=1 and skips (never fails) when the
install is absent.
"""

from __future__ import annotations

import json
import math
import os
import stat
import sys
from pathlib import Path
from typing import TypedDict

import pytest

from textlayout.integrations import load_targets
from textlayout.integrations.inventory import (
    BROKEN,
    FOUND,
    MISSING,
    load_probe_specs,
    probe_target,
)
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers import kicad_adapter
from textlayout.solvers.kicad_adapter import (
    C_F,
    C_VALUE,
    EXPECTED_TOOL,
    FC_HZ,
    GATE_MAX_REL_FC_ERROR,
    KICAD_DEB_SHA256,
    KICAD_ENV_VAR,
    KICAD_TAG_COMMIT,
    KICAD_VERSION,
    R_OHM,
    R_VALUE,
    KicadAdapter,
    KicadInput,
    assess_kicad_control_run,
    assess_kicad_run,
    build_schematic_text,
    default_input,
    extract_rc_from_netlist,
    kicad_available,
    kicad_symbol_dir,
    kicad_version,
    normalize_netlist_text,
    parse_erc_report,
    parse_kicad_netlist,
    parse_sexp,
    parse_si_value,
    rc_corner_frequency,
    run_kicad_control,
    sym_lib_table_text,
    validate_kicad_netlist,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_DIR = ROOT / "docs/progress/evidence/2026-12-12-133112"
RETAINED_RUN = RETAINED_DIR / "kicad_run.json"
RETAINED_NETLIST = RETAINED_DIR / "rc_lowpass.net"
RETAINED_ERC = RETAINED_DIR / "rc_lowpass-erc.json"
RETAINED_CONTROL = RETAINED_DIR / "kicad_control_run.json"
RETAINED_CONTROL_ERC = RETAINED_DIR / "rc_lowpass_control-erc.json"


def _canonical_netlist_text(
    *,
    r_value: str = R_VALUE,
    c_value: str = C_VALUE,
    tool: str = EXPECTED_TOOL,
    version: str = "E",
    drop_out_node: bool = False,
) -> str:
    """A KiCad .net for the canonical driven RC low-pass (compact form).

    Structurally identical to what KiCad 10.0.8 writes for the smoke
    case (same components, values, Sim.Params field, nets, pin types,
    and tool string); whitespace and the title block are omitted
    because the repository parser does not depend on them.
    """

    out_node = '      (node (ref "R1") (pin "2") (pintype "passive"))' if not drop_out_node else ""
    lines = [
        "(export",
        f'  (version "{version}")',
        "  (design",
        '    (source "/work/rc_lowpass.kicad_sch")',
        '    (date "2026-12-12T13:31:12")',
        f'    (tool "{tool}")',
        "  )",
        "  (components",
        "    (comp",
        '      (ref "C1")',
        f'      (value "{c_value}")',
        '      (libsource (lib "Device") (part "C") (description "Unpolarized capacitor"))',
        '      (tstamps "79629c0a-af5a-5b87-82c4-dc2c49acecca")',
        "    )",
        "    (comp",
        '      (ref "R1")',
        f'      (value "{r_value}")',
        '      (libsource (lib "Device") (part "R") (description "Resistor"))',
        '      (tstamps "d6f1b0df-1c87-5452-9539-8265619d4545")',
        "    )",
        "    (comp",
        '      (ref "V1")',
        '      (value "VSIN")',
        "      (fields",
        '        (field (name "Sim.Params") "dc=0 ampl=1 f=1k ac=1")',
        "      )",
        '      (libsource (lib "Simulation_SPICE") (part "VSIN")'
        ' (description "Voltage source, sinusoidal"))',
        '      (tstamps "06b053a9-c044-5738-b3f4-63242f01b268")',
        "    )",
        "  )",
        "  (nets",
        "    (net",
        '      (code "1")',
        '      (name "/IN")',
        '      (node (ref "R1") (pin "1") (pintype "passive"))',
        '      (node (ref "V1") (pin "1") (pintype "passive"))',
        "    )",
        "    (net",
        '      (code "2")',
        '      (name "/OUT")',
        '      (node (ref "C1") (pin "1") (pintype "passive"))',
        out_node,
        "    )",
        "    (net",
        '      (code "3")',
        '      (name "GND")',
        '      (node (ref "C1") (pin "2") (pintype "passive"))',
        '      (node (ref "V1") (pin "2") (pintype "passive"))',
        "    )",
        "  )",
        ")",
    ]
    return "\n".join(line for line in lines if line) + "\n"


def _erc_report_text(*, errors: int = 0, warnings: int = 0) -> str:
    violations = [
        {"severity": "error", "type": "pin_not_connected", "description": "Pin not connected"}
        for _ in range(errors)
    ] + [
        {"severity": "warning", "type": "lib_symbol_issues", "description": "library missing"}
        for _ in range(warnings)
    ]
    return json.dumps(
        {
            "kicad_version": KICAD_VERSION,
            "date": "2026-12-12T13:31:12",
            "source": "rc_lowpass.kicad_sch",
            "sheets": [{"path": "/", "violations": violations}],
        }
    )


def _canonical_run_record() -> dict[str, object]:
    return {
        "schema": "textlayout.kicad-run.v1",
        "mode": "probe",
        "kicad_version": KICAD_VERSION,
        "truth": {"r_ohm": R_OHM, "c_f": C_F, "fc_hz": FC_HZ},
        "results": {"solver_success": True, "return_code": 0},
    }


_STUB_CLI = '''#!{python}
import json
import os
import sys

args = sys.argv[1:]
if args == ["--version"]:
    print(os.environ.get("STUB_KICAD_VERSION", "10.0.8"))
    raise SystemExit(0)
if os.environ.get("STUB_KICAD_FAIL"):
    print("stub kicad-cli failure", file=sys.stderr)
    raise SystemExit(3)
out = args[args.index("-o") + 1]
source = args[-1]
if args[:2] == ["sch", "erc"]:
    errors = int(os.environ.get("STUB_KICAD_ERC_ERRORS", "1" if "control" in source else "0"))
    warnings = int(os.environ.get("STUB_KICAD_ERC_WARNINGS", "0"))
    violations = [
        {{"severity": "error", "type": "pin_not_connected",
          "description": "Pin not connected"}} for _ in range(errors)
    ] + [
        {{"severity": "warning", "type": "lib_symbol_issues",
          "description": "library missing"}} for _ in range(warnings)
    ]
    report = {{
        "kicad_version": "10.0.8",
        "date": "2026-12-12T13:31:12",
        "source": source,
        "sheets": [{{"path": "/", "violations": violations}}],
    }}
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(report, handle)
    print(f"Found {{errors + warnings}} violations")
    print(f"Saved ERC Report to {{out}}")
    raise SystemExit(0)
if args[:3] == ["sch", "export", "netlist"]:
    netlist = {netlist!r}.replace('"1k"', '"' + os.environ.get("STUB_KICAD_R_VALUE", "1k") + '"')
    with open(out, "w", encoding="utf-8") as handle:
        handle.write(netlist)
    raise SystemExit(0)
print(f"unexpected stub args: {{args}}", file=sys.stderr)
raise SystemExit(2)
'''

_STUB_LIBRARIES = {
    "Device.kicad_sym": (
        '(kicad_symbol_lib (version 20241209) (generator "stub")\n'
        '  (symbol "R" (symbol "R_0_1"))\n'
        '  (symbol "C" (symbol "C_0_1"))\n'
        ")\n"
    ),
    "Simulation_SPICE.kicad_sym": (
        '(kicad_symbol_lib (version 20241209) (generator "stub")\n'
        '  (symbol "VSIN" (symbol "VSIN_0_1"))\n'
        ")\n"
    ),
    "power.kicad_sym": (
        '(kicad_symbol_lib (version 20241209) (generator "stub")\n'
        '  (symbol "GND" (symbol "GND_0_1"))\n'
        '  (symbol "PWR_FLAG" (symbol "PWR_FLAG_0_1"))\n'
        ")\n"
    ),
}


def _write_stub_install(tmp_path: Path) -> Path:
    """A stub KiCad prefix: bin/kicad-cli + share/kicad/symbols/*.kicad_sym."""

    prefix = tmp_path / "kicad-prefix"
    cli = prefix / "bin" / "kicad-cli"
    cli.parent.mkdir(parents=True)
    cli.write_text(
        _STUB_CLI.format(python=sys.executable, netlist=_canonical_netlist_text()),
        encoding="utf-8",
    )
    cli.chmod(cli.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    symbols = prefix / "share" / "kicad" / "symbols"
    symbols.mkdir(parents=True)
    for filename, text in _STUB_LIBRARIES.items():
        (symbols / filename).write_text(text, encoding="utf-8")
    return prefix


def _neutralize_kicad_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point every discovery route at an empty tree (no real install)."""

    monkeypatch.setenv(KICAD_ENV_VAR, str(tmp_path / "no-such-kicad-cli"))
    for env_var in ("KICAD10_SYMBOL_DIR", "KICAD9_SYMBOL_DIR", "KICAD_SYMBOL_DIR"):
        monkeypatch.delenv(env_var, raising=False)
    monkeypatch.setattr(kicad_adapter, "tool_cache_roots", lambda: [tmp_path])


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``KicadAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="KicadProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Probe registration -------------------------------------------------------


def test_probe_spec_for_kicad_is_an_executable_probe() -> None:
    spec = load_probe_specs()[59]
    assert spec.modules == ()
    assert spec.executables == ("kicad-cli", "kicad")
    assert spec.env_var == KICAD_ENV_VAR
    assert spec.kind == "executable"
    assert spec.note is not None and "kicad_adapter" in spec.note


def test_probe_reports_broken_for_unresolvable_env_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_kicad_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 59)
    probe = probe_target(target, load_probe_specs()[59], roots=[tmp_path])
    assert probe.status == BROKEN
    assert "does not resolve" in probe.detail


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_kicad_discovery(tmp_path, monkeypatch)
    monkeypatch.delenv(KICAD_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    target = next(t for t in load_targets() if t.id == 59)
    probe = probe_target(target, load_probe_specs()[59], roots=[tmp_path])
    assert probe.status == MISSING


def test_probe_reports_found_with_stub_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_kicad_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(KICAD_ENV_VAR, str(prefix / "bin" / "kicad-cli"))
    target = next(t for t in load_targets() if t.id == 59)
    probe = probe_target(target, load_probe_specs()[59], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None
    assert probe.path.replace("\\", "/").endswith("bin/kicad-cli")


def test_probe_found_after_real_install() -> None:
    """With the pinned install present the doctor reports FOUND."""

    if not kicad_available():
        pytest.skip("pinned KiCad 10.0.8 install not present")
    target = next(t for t in load_targets() if t.id == 59)
    probe = probe_target(target, load_probe_specs()[59])
    assert probe.status == FOUND
    assert probe.path is not None


# --- Adapter shape and absent-install honesty ---------------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = KicadAdapter()
    assert adapter.name == "kicad"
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


def test_repo_code_never_imports_kicad() -> None:
    """KiCad is GPL-3.0 and external-process only: no repo import of it."""

    adapter_path = Path(kicad_adapter.__file__)
    for line in adapter_path.read_text(encoding="utf-8").splitlines():
        assert not line.startswith(("import kicad", "from kicad", "import pcbnew")), (
            f"repo code must not import KiCad: {line!r}"
        )


def test_absent_install_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_kicad_discovery(tmp_path, monkeypatch)
    assert kicad_available() is False
    adapter = KicadAdapter()
    assert adapter.available() is False
    assert adapter.discover() is None
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.readiness_level == 2
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["quantity_evidence"] is None


def test_prepare_refuses_existing_directory(tmp_path: Path) -> None:
    adapter = KicadAdapter()
    existing = tmp_path / "probe-run"
    existing.mkdir()
    result = adapter.prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert "already exists" in result.reason


def test_execute_without_output_directory_is_failed() -> None:
    adapter = KicadAdapter()
    prepared = SimulationResult(
        status="prepared",
        solver="kicad",
        readiness_level=2,
        reason="no output directory",
    )
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- SI values, s-expressions, netlist validation -----------------------------


def test_rc_corner_frequency_matches_first_principles_value() -> None:
    assert rc_corner_frequency(R_OHM, C_F) == FC_HZ
    assert math.isclose(FC_HZ, 15915.494309189537, rel_tol=0, abs_tol=0)


def test_parse_si_value_accepts_k_and_n() -> None:
    assert parse_si_value("1k") == 1000.0
    assert parse_si_value("10n") == 1e-8
    assert parse_si_value("4.7k") == 4700.0


def test_parse_si_value_rejects_part_names() -> None:
    with pytest.raises(ValueError, match="not an SI value"):
        parse_si_value("VSIN")


def test_parse_sexp_handles_nested_lists_and_strings() -> None:
    assert parse_sexp('(export (version "E") (net (name "/IN")))') == [
        "export",
        ["version", "E"],
        ["net", ["name", "/IN"]],
    ]


def test_parse_sexp_rejects_unbalanced_parens() -> None:
    with pytest.raises(ValueError, match="unbalanced"):
        parse_sexp("(export (version \"E\")")


def test_default_input_is_the_predeclared_rc_case() -> None:
    inputs = default_input()
    assert inputs.kicad_version == KICAD_VERSION
    assert inputs.kicad_tag_commit == KICAD_TAG_COMMIT
    assert inputs.deb_sha256 == KICAD_DEB_SHA256
    assert inputs.r_ohm == R_OHM and inputs.c_f == C_F and inputs.fc_hz == FC_HZ
    assert inputs.gate_max_rel_fc_error == GATE_MAX_REL_FC_ERROR


def test_input_rejects_inconsistent_fc() -> None:
    with pytest.raises(ValueError, match="inconsistent"):
        KicadInput(fc_hz=12345.0)


def test_parser_reads_canonical_netlist() -> None:
    netlist = parse_kicad_netlist(_canonical_netlist_text())
    assert netlist.version == "E"
    assert netlist.tool == EXPECTED_TOOL
    assert {c.ref for c in netlist.components} == {"V1", "R1", "C1"}
    assert {n.name for n in netlist.nets} == {"/IN", "/OUT", "GND"}


def test_validation_accepts_canonical_netlist() -> None:
    validation = validate_kicad_netlist(parse_kicad_netlist(_canonical_netlist_text()))
    assert validation.valid


def test_validation_rejects_tampered_value() -> None:
    validation = validate_kicad_netlist(
        parse_kicad_netlist(_canonical_netlist_text(r_value="2k"))
    )
    assert not validation.components_ok
    assert not validation.valid


def test_validation_rejects_dropped_node() -> None:
    validation = validate_kicad_netlist(
        parse_kicad_netlist(_canonical_netlist_text(drop_out_node=True))
    )
    assert not validation.nets_ok
    assert not validation.valid


def test_validation_rejects_wrong_tool_string() -> None:
    validation = validate_kicad_netlist(
        parse_kicad_netlist(_canonical_netlist_text(tool="Eeschema 9.0.0"))
    )
    assert not validation.tool_ok
    assert not validation.valid


def test_extract_rc_recovers_known_values() -> None:
    netlist = parse_kicad_netlist(_canonical_netlist_text())
    assert extract_rc_from_netlist(netlist) == (1000.0, 1e-8)


def test_normalize_netlist_text_strips_date_source_and_tstamps() -> None:
    normalized = normalize_netlist_text(_canonical_netlist_text())
    assert '(date "X")' in normalized
    assert '(source "X")' in normalized
    assert '(tstamps "X")' in normalized
    assert "2026-12-12" not in normalized


def test_parse_erc_report_counts_severities() -> None:
    report = parse_erc_report(_erc_report_text(errors=1, warnings=2))
    assert report.kicad_version == KICAD_VERSION
    assert report.errors == 1
    assert report.warnings == 2
    assert report.violation_types == (
        "lib_symbol_issues",
        "lib_symbol_issues",
        "pin_not_connected",
    )


def test_parse_erc_report_rejects_malformed_json() -> None:
    with pytest.raises(ValueError, match="not valid JSON"):
        parse_erc_report("{not json")


# --- Schematic authoring --------------------------------------------------------


def test_build_schematic_text_embeds_symbols_and_is_deterministic(tmp_path: Path) -> None:
    prefix = _write_stub_install(tmp_path)
    symbol_dir = prefix / "share" / "kicad" / "symbols"
    text = build_schematic_text(symbol_dir)
    assert text == build_schematic_text(symbol_dir)
    for lib_id in ("Device:R", "Device:C", "Simulation_SPICE:VSIN", "power:GND", "power:PWR_FLAG"):
        assert f'(symbol "{lib_id}"' in text
        assert f'(lib_id "{lib_id}")' in text
    assert '(label "IN"' in text and '(label "OUT"' in text
    control = build_schematic_text(symbol_dir, connect_capacitor_ground=False)
    assert "#PWR02" not in control
    assert "#PWR02" in text


def test_sym_lib_table_names_the_three_libraries(tmp_path: Path) -> None:
    prefix = _write_stub_install(tmp_path)
    symbol_dir = prefix / "share" / "kicad" / "symbols"
    table = sym_lib_table_text(symbol_dir)
    for library in ("Device", "Simulation_SPICE", "power"):
        assert f'(name "{library}")' in table


# --- Run assessment -------------------------------------------------------------


def _write_assessment_files(
    tmp_path: Path, *, netlist_text: str | None = None, erc_text: str | None = None
) -> tuple[Path, Path]:
    netlist_path = tmp_path / "rc_lowpass.net"
    netlist_path.write_text(netlist_text or _canonical_netlist_text(), encoding="utf-8")
    erc_path = tmp_path / "rc_lowpass-erc.json"
    erc_path.write_text(erc_text or _erc_report_text(), encoding="utf-8")
    return netlist_path, erc_path


def test_assessment_accepts_canonical_run(tmp_path: Path) -> None:
    netlist_path, erc_path = _write_assessment_files(tmp_path)
    assessment = assess_kicad_run(_canonical_run_record(), netlist_path, erc_path)
    assert assessment.all_gates_pass
    assert assessment.fc_hz == FC_HZ
    assert assessment.fc_rel_error == 0.0
    assert assessment.erc_errors == 0 and assessment.erc_warnings == 0


def test_assessment_rejects_tampered_netlist(tmp_path: Path) -> None:
    netlist_path, erc_path = _write_assessment_files(
        tmp_path, netlist_text=_canonical_netlist_text(r_value="2k")
    )
    assessment = assess_kicad_run(_canonical_run_record(), netlist_path, erc_path)
    assert not assessment.all_gates_pass
    assert not assessment.netlist_valid


def test_assessment_rejects_erc_violation(tmp_path: Path) -> None:
    netlist_path, erc_path = _write_assessment_files(
        tmp_path, erc_text=_erc_report_text(warnings=1)
    )
    assessment = assess_kicad_run(_canonical_run_record(), netlist_path, erc_path)
    assert not assessment.all_gates_pass
    assert assessment.erc_warnings == 1


def test_assessment_rejects_tampered_truth(tmp_path: Path) -> None:
    netlist_path, erc_path = _write_assessment_files(tmp_path)
    record = _canonical_run_record()
    record["truth"] = {"r_ohm": 2000.0, "c_f": C_F, "fc_hz": FC_HZ / 2}
    assessment = assess_kicad_run(record, netlist_path, erc_path)
    assert not assessment.all_gates_pass


def test_control_assessment_detects_unconnected_pin(tmp_path: Path) -> None:
    erc_path = tmp_path / "control-erc.json"
    erc_path.write_text(_erc_report_text(errors=1), encoding="utf-8")
    record = {
        "schema": "textlayout.kicad-run.v1",
        "mode": "control-unconnected",
        "kicad_version": KICAD_VERSION,
    }
    assessment = assess_kicad_control_run(record, erc_path)
    assert assessment.control_detected
    assert assessment.erc_errors == 1


def test_control_assessment_rejects_clean_erc(tmp_path: Path) -> None:
    erc_path = tmp_path / "control-erc.json"
    erc_path.write_text(_erc_report_text(), encoding="utf-8")
    record = {
        "schema": "textlayout.kicad-run.v1",
        "mode": "control-unconnected",
        "kicad_version": KICAD_VERSION,
    }
    assessment = assess_kicad_control_run(record, erc_path)
    assert not assessment.control_detected


# --- Stub execution -------------------------------------------------------------

_STUB_SKIP = pytest.mark.skipif(
    os.name == "nt", reason="stub kicad-cli is a POSIX script"
)


@_STUB_SKIP
def test_stub_kicad_execute_path_passes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_kicad_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    cli = str(prefix / "bin" / "kicad-cli")
    assert kicad_version(cli) == KICAD_VERSION
    assert kicad_symbol_dir(cli) == prefix / "share" / "kicad" / "symbols"
    assert kicad_available(cli)
    adapter = KicadAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable=cli)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["fc_hz"] == FC_HZ
    assert result.physics_verified
    assert adapter.verify(result)
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assert adapter.parse(tmp_path / "probe-run").all_gates_pass


@_STUB_SKIP
def test_stub_kicad_control_run_detects_unconnected_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_kicad_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    cli = str(prefix / "bin" / "kicad-cli")
    record = run_kicad_control(tmp_path / "control", executable=cli)
    assert record["control_detected"] is True
    assessment = assess_kicad_control_run(
        record, tmp_path / "control" / "rc_lowpass_control-erc.json"
    )
    assert assessment.control_detected


@_STUB_SKIP
def test_stub_kicad_gate_failure_is_not_physics_verified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tampered R value must fail the gate and mint no verified claim."""

    _neutralize_kicad_discovery(tmp_path, monkeypatch)
    monkeypatch.setenv("STUB_KICAD_R_VALUE", "2k")
    prefix = _write_stub_install(tmp_path)
    cli = str(prefix / "bin" / "kicad-cli")
    adapter = KicadAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable=cli)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.target_comparison is None
    assert not result.physics_verified
    assert not adapter.verify(result)
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


@_STUB_SKIP
def test_stub_kicad_erc_warning_is_not_physics_verified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_kicad_discovery(tmp_path, monkeypatch)
    monkeypatch.setenv("STUB_KICAD_ERC_WARNINGS", "1")
    prefix = _write_stub_install(tmp_path)
    cli = str(prefix / "bin" / "kicad-cli")
    adapter = KicadAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable=cli)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["erc_warnings"] == 1
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.target_comparison is None
    assert not result.physics_verified


@_STUB_SKIP
def test_stub_kicad_failing_run_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_kicad_discovery(tmp_path, monkeypatch)
    monkeypatch.setenv("STUB_KICAD_FAIL", "1")
    prefix = _write_stub_install(tmp_path)
    cli = str(prefix / "bin" / "kicad-cli")
    adapter = KicadAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable=cli)
    assert result.status == "failed"
    assert not result.physics_verified


@_STUB_SKIP
def test_stub_kicad_wrong_version_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_kicad_discovery(tmp_path, monkeypatch)
    monkeypatch.setenv("STUB_KICAD_VERSION", "9.0.8")
    prefix = _write_stub_install(tmp_path)
    cli = str(prefix / "bin" / "kicad-cli")
    assert not kicad_available(cli)
    adapter = KicadAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable=cli)
    assert result.status == "skipped"


# --- verify() honesty -----------------------------------------------------------


def _fabricated_pass(tmp_path: Path, *, fc_hz: float = FC_HZ) -> SimulationResult:
    run_file = tmp_path / "kicad_run.json"
    run_file.write_text("{}", encoding="utf-8")
    comparison = target_comparison(
        fc_hz, FC_HZ, GATE_MAX_REL_FC_ERROR * 100.0, "series-RC low-pass corner frequency"
    )
    return SimulationResult(
        status="executed",
        solver="kicad",
        readiness_level=4,
        reason="fabricated",
        output_dir=tmp_path,
        artifacts={
            "input": str(run_file),
            "schematic": str(run_file),
            "run": str(run_file),
            "erc": str(run_file),
            "netlist": str(run_file),
            "erc_stdout": str(run_file),
            "netlist_stdout": str(run_file),
        },
        extracted_quantities={
            "fc_hz": fc_hz,
            "all_gates_pass": True,
            "fc_comparison": comparison,
        },
        target_comparison=comparison,
        command=("kicad-cli", "sch", "export", "netlist"),
        return_code=0,
        solver_version="KiCad 10.0.8",
    )


def test_verify_rejects_fabricated_pass_without_backing_evidence(tmp_path: Path) -> None:
    adapter = KicadAdapter()
    result = SimulationResult(
        status="executed",
        solver="kicad",
        readiness_level=4,
        reason="fabricated",
        extracted_quantities={"all_gates_pass": True},
    )
    assert not adapter.verify(result)


def test_verify_rejects_pass_with_fc_out_of_tolerance(tmp_path: Path) -> None:
    adapter = KicadAdapter()
    result = _fabricated_pass(tmp_path, fc_hz=FC_HZ * 1.01)
    assert not adapter.verify(result)


def test_verify_recomputes_fc_gate_instead_of_trusting_the_flag(tmp_path: Path) -> None:
    adapter = KicadAdapter()
    result = _fabricated_pass(tmp_path)
    # Corrupt the extracted fc after the comparisons were minted: the
    # flags still say within_tolerance, but verify() must recompute.
    result.extracted_quantities["fc_hz"] = FC_HZ * 2
    assert not adapter.verify(result)


# --- Retained evidence (the committed live run) ---------------------------------


def test_retained_evidence_assesses_clean() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assessment = assess_kicad_run(record, RETAINED_NETLIST, RETAINED_ERC)
    assert assessment.all_gates_pass
    assert assessment.fc_hz == FC_HZ
    assert assessment.fc_rel_error == 0.0
    assert assessment.erc_errors == 0
    assert assessment.erc_warnings == 0


def test_retained_control_run_detects_fault() -> None:
    record = json.loads(RETAINED_CONTROL.read_text(encoding="utf-8"))
    assessment = assess_kicad_control_run(record, RETAINED_CONTROL_ERC)
    assert assessment.control_detected
    assert assessment.erc_errors == 1
    assert assessment.erc_warnings == 0


def test_retained_netlist_roundtrips_through_parser() -> None:
    netlist = parse_kicad_netlist(RETAINED_NETLIST.read_text(encoding="utf-8"))
    assert validate_kicad_netlist(netlist).valid
    assert extract_rc_from_netlist(netlist) == (R_OHM, C_F)


def test_retained_repeat_check_is_deterministic() -> None:
    repeat = json.loads((RETAINED_DIR / "kicad-repeat-check.json").read_text(encoding="utf-8"))
    assert repeat["schematic_byte_identical"] is True
    assert repeat["netlist_identical_after_normalizing_date_source_tstamps"] is True
    assert repeat["erc_identical_after_removing_date_source"] is True


# --- Live run (opt-in) ------------------------------------------------------------


@pytest.mark.skipif(
    os.environ.get("TEXTLAYOUT_KICAD_LIVE") != "1",
    reason="live KiCad run is opt-in via TEXTLAYOUT_KICAD_LIVE=1",
)
def test_live_kicad_execute_path_passes_gate(tmp_path: Path) -> None:
    if not kicad_available():
        pytest.skip("pinned KiCad 10.0.8 install not present")
    adapter = KicadAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["fc_hz"] == FC_HZ
    assert result.extracted_quantities["erc_errors"] == 0
    assert result.extracted_quantities["erc_warnings"] == 0
    assert adapter.verify(result)
