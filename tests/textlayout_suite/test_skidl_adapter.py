"""SKiDL typed adapter: absent-tool honesty, netlist execution, reference.

The deterministic tests run without SKiDL installed: they exercise the
missing-install path, the strict run-record assessment, the adapter's
run path behind a stub venv ``python`` that writes a canned KiCad
netlist for the canonical driven RC low-pass plus ``skidl_run.json``,
the s-expression parser, the netlist validator, and the probe spec.
The stub is a POSIX script, so the stub-execution tests skip on
Windows. The live test runs the adapter against the real pinned SKiDL
3.0.0 isolated install; it runs only with TEXTLAYOUT_SKIDL_LIVE=1 and
skips (never fails) when the install is absent.
"""

from __future__ import annotations

import json
import math
import os
import stat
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
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers import skidl_adapter
from textlayout.solvers.skidl_adapter import (
    C_F,
    C_VALUE,
    EXPECTED_ROUNDTRIP_LINES,
    FC_HZ,
    GATE_MAX_REL_FC_ERROR,
    R_OHM,
    R_VALUE,
    SKIDL_ENV_VAR,
    SKIDL_MAIN_COMMIT,
    SKIDL_SDIST_SHA256,
    SKIDL_TAG_COMMIT,
    SKIDL_VERSION,
    SkidlAdapter,
    SkidlInput,
    assess_skidl_control_run,
    assess_skidl_run,
    default_input,
    extract_rc_from_netlist,
    normalize_netlist_text,
    parse_kicad_netlist,
    parse_sexp,
    parse_si_value,
    rc_corner_frequency,
    skidl_available,
    skidl_python,
    skidl_version,
    validate_skidl_netlist,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_DIR = ROOT / "docs/progress/evidence/2026-12-10-132939"
RETAINED_RUN = RETAINED_DIR / "skidl_run.json"
RETAINED_NETLIST = RETAINED_DIR / "rc_lowpass.net"
RETAINED_ROUNDTRIP = RETAINED_DIR / "skidl_roundtrip.py"
RETAINED_CONTROL = RETAINED_DIR / "skidl_control_run.json"


def _canonical_netlist_text(
    *,
    r_value: str = R_VALUE,
    c_value: str = C_VALUE,
    tool: str = "SKiDL (3.0.0)",
    version: str = "D",
    drop_out_node: bool = False,
) -> str:
    """A KiCad .net for the canonical driven RC low-pass (compact form).

    Structurally identical to what upstream SKiDL 3.0.0 writes for the
    smoke case (same components, values, footprints, tags, nets, and
    tool string); whitespace and the title block are omitted because
    the repository parser does not depend on them.
    """

    out_nodes = '      (node (ref "R1") (pin "2") (pintype "PASSIVE"))' if not drop_out_node else ""
    lines = [
        "(export",
        f'  (version "{version}")',
        "  (design",
        '    (source "run_skidl_probe.py")',
        '    (date "12/10/2026 05:26 AM")',
        f'    (tool "{tool}")',
        "  )",
        "  (components",
        "    (comp",
        '      (ref "C1")',
        f'      (value "{c_value}")',
        '      (description "")',
        '      (footprint "Capacitor_SMD:C_0603_1608Metric")',
        "      (fields",
        '        (field (name "SKiDL Tag") "C1")',
        '        (field (name "SKiDL Line") "run_skidl_probe.py:9")',
        "      )",
        '      (libsource (lib "NO_LIB") (part "C"))',
        "    )",
        "    (comp",
        '      (ref "R1")',
        f'      (value "{r_value}")',
        '      (description "")',
        '      (footprint "Resistor_SMD:R_0603_1608Metric")',
        "      (fields",
        '        (field (name "SKiDL Tag") "R1")',
        '        (field (name "SKiDL Line") "run_skidl_probe.py:8")',
        "      )",
        '      (libsource (lib "NO_LIB") (part "R"))',
        "    )",
        "    (comp",
        '      (ref "V1")',
        '      (value "AC 1")',
        '      (description "")',
        '      (footprint "Simulation_SPICE:VSIN")',
        "      (fields",
        '        (field (name "SKiDL Tag") "V1")',
        '        (field (name "SKiDL Line") "run_skidl_probe.py:7")',
        "      )",
        '      (libsource (lib "NO_LIB") (part "VSIN"))',
        "    )",
        "  )",
        "  (nets",
        '    (net (code 1) (name "GND")',
        '      (node (ref "C1") (pin "2") (pintype "PASSIVE"))',
        '      (node (ref "V1") (pin "2") (pintype "PASSIVE"))',
        "    )",
        '    (net (code 2) (name "IN")',
        '      (node (ref "R1") (pin "1") (pintype "PASSIVE"))',
        '      (node (ref "V1") (pin "1") (pintype "PASSIVE"))',
        "    )",
        '    (net (code 3) (name "OUT")',
        '      (node (ref "C1") (pin "1") (pintype "PASSIVE"))',
        out_nodes,
        "    )",
        "  )",
        ")",
    ]
    return "\n".join(line for line in lines if line) + "\n"


def _canonical_roundtrip_text() -> str:
    """The upstream reverse-converter output for the canonical netlist."""

    return (
        "# -*- coding: utf-8 -*-\n"
        "from skidl import *\n"
        "\n"
        "@subcircuit\n"
        "def top():\n"
        "    # Local nets\n"
        "    GND = Net('GND')\n"
        "    IN = Net('IN')\n"
        "    OUT = Net('OUT')\n"
        "\n"
        "    # Components\n"
        "    C1 = Part('NO_LIB', 'C', value='10n', "
        "footprint='Capacitor_SMD:C_0603_1608Metric', ref='C1')\n"
        "    R1 = Part('NO_LIB', 'R', value='1k', "
        "footprint='Resistor_SMD:R_0603_1608Metric', ref='R1')\n"
        "    V1 = Part('NO_LIB', 'VSIN', value='AC 1', "
        "footprint='Simulation_SPICE:VSIN', ref='V1')\n"
        "\n"
        "\n"
        "    # Connections\n"
        "    GND += C1['2'], V1['2']\n"
        "    IN += R1['1'], V1['1']\n"
        "    OUT += C1['1'], R1['2']\n"
        "    return\n"
    )


def _canonical_run_record(*, truth_r: float = R_OHM, truth_c: float = C_F) -> dict:
    """A run record matching the canonical probe (stub or retained)."""

    return {
        "schema": "textlayout.skidl-run.v1",
        "mode": "probe",
        "engine": "stub skidl",
        "skidl_version": SKIDL_VERSION,
        "truth": {
            "r_ohm": truth_r,
            "c_f": truth_c,
            "fc_hz": FC_HZ,
            "r_value": R_VALUE,
            "c_value": C_VALUE,
            "vsin_value": "AC 1",
        },
        "import_counts": {"warnings": 6, "bare_warnings": 5, "errors": 0, "bare_errors": 0},
        "erc": {"errors": 0, "warnings": 0, "bare_errors": 0, "bare_warnings": 0},
        "generation": {"errors": 0, "warnings": 0, "bare_errors": 0, "bare_warnings": 1},
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": 0.02,
            "netlist_file": "rc_lowpass.net",
            "roundtrip_file": "skidl_roundtrip.py",
        },
        "gates": {"max_rel_fc_error": GATE_MAX_REL_FC_ERROR},
    }


def _neutralize_skidl_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient SKiDL discovery surface for hermetic tests.

    SKiDL is discovered from ``TEXTLAYOUT_SKIDL``, the ``skidl-smoke``
    launcher on ``PATH``/``.tools``/``$HOME/.cache/textlayout-*``, and
    the in-process ``skidl`` import fallback. All are neutralized here;
    the hermetic tests below must not depend on a SKiDL install that
    happens to be present on the machine running the suite.
    """

    monkeypatch.delenv(SKIDL_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path))
    # ``_locate_skidl`` also consults $HOME/.cache/textlayout-*;
    # point HOME at the empty tmp dir so a real install on the test
    # machine cannot leak into the hermetic tests (USERPROFILE covers
    # Windows).
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(skidl_adapter, "_current_interpreter_has_skidl", lambda: False)


def _write_stub_install(
    tmp_path: Path,
    *,
    failing: bool = False,
    truth_r: float | None = None,
    erc: dict[str, int] | None = None,
) -> Path:
    """Write a stub isolated SKiDL install under ``tmp_path/prefix``.

    Layout mirrors the real install: ``prefix/venv/bin/python`` (a script
    that answers the ``importlib.metadata`` version probe with ``3.0.0``
    and, when invoked on the driver, writes the canned KiCad netlist for
    the canonical driven RC low-pass plus the reverse-converter code and
    ``skidl_run.json``) and ``prefix/bin/skidl-smoke``. Returns the
    prefix path; point ``TEXTLAYOUT_SKIDL`` at it. ``truth_r`` overrides
    the R recorded in the run record's truth (default: the canonical
    value); use it to drive invalid-truth paths through ``execute()``.
    ``erc`` overrides the ERC counts in the run record; use it to drive
    a gate failure while the read-back fc stays in tolerance.
    """

    prefix = tmp_path / "prefix"
    venv_bin = prefix / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    (prefix / "bin").mkdir()
    recorded_r = R_OHM if truth_r is None else truth_r
    netlist_text = _canonical_netlist_text()
    roundtrip_text = _canonical_roundtrip_text()
    record = _canonical_run_record(truth_r=recorded_r)
    if erc is not None:
        record["erc"] = erc
    script = (
        # Use the running interpreter as the shebang: the hermetic tests
        # neutralize PATH (so no real SKiDL can leak in), and
        # ``#!/usr/bin/env python3`` cannot resolve python3 under that
        # PATH.
        f"#!{sys.executable}\n"
        '"""Stub SKiDL venv python for adapter tests (never a real solve)."""\n'
        "import json\n"
        "import sys\n"
        "\n"
        f"NETLIST = {netlist_text!r}\n"
        f"ROUNDTRIP = {roundtrip_text!r}\n"
        f"RECORD = {record!r}\n"
        "\n"
        "\n"
        "def _write_probe():\n"
        "    with open('rc_lowpass.net', 'w', encoding='utf-8') as handle:\n"
        "        handle.write(NETLIST)\n"
        "    with open('skidl_roundtrip.py', 'w', encoding='utf-8') as handle:\n"
        "        handle.write(ROUNDTRIP)\n"
        "    with open('skidl_run.json', 'w', encoding='utf-8') as handle:\n"
        "        json.dump(RECORD, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "\n"
        "\n"
        "def _write_control():\n"
        "    control = dict(RECORD)\n"
        "    control['mode'] = 'control-unconnected'\n"
        "    control['erc'] = {'errors': 0, 'warnings': 2, 'bare_errors': 0, 'bare_warnings': 0}\n"
        "    with open('skidl_control_run.json', 'w', encoding='utf-8') as handle:\n"
        "        json.dump(control, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "\n"
        "\n"
        "if __name__ == '__main__':\n"
        "    args = sys.argv[1:]\n"
        "    if args and args[0] == '-c':\n"
        f"        print('{SKIDL_VERSION}')\n"
        "        raise SystemExit(0)\n"
        f"    if {failing!r}:\n"
        "        print('stub skidl: simulated failure', file=sys.stderr)\n"
        "        raise SystemExit(3)\n"
        "    if 'control-unconnected' in args:\n"
        "        _write_control()\n"
        "    else:\n"
        "        _write_probe()\n"
        "    print('skidl probe: R = 1000.0 ohm, C = 1e-08 F, fc = 15915.494309189537 Hz')\n"
        "    raise SystemExit(0)\n"
    )
    stub_python = venv_bin / "python"
    stub_python.write_text(script, encoding="utf-8")
    stub_python.chmod(stub_python.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    launcher = prefix / "bin" / "skidl-smoke"
    launcher.write_text(
        "#!/bin/sh\n"
        f"exec {stub_python} -c "
        '"import importlib.metadata; '
        "print(importlib.metadata.version('skidl'))\"\n",
        encoding="utf-8",
    )
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return prefix


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``SkidlAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="SkidlProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def _assert_launcher_path(path: str) -> None:
    """Assert ``path`` is a SKiDL probe launcher on either platform.

    POSIX installs use ``$PREFIX/bin/skidl-smoke``; a Windows install
    uses ``$PREFIX\\Scripts\\skidl-smoke.exe``. The stub test also
    produces the POSIX layout with Windows separators on a Windows
    runner, so separators are normalized before the suffix check. A
    bare ``endswith("bin/skidl-smoke")`` fails both Windows forms.
    """

    normalized = path.replace("\\", "/")
    assert normalized.endswith(("bin/skidl-smoke", "Scripts/skidl-smoke.exe")), (
        f"expected a skidl-smoke launcher path, got {path!r}"
    )


@pytest.mark.parametrize(
    "path",
    [
        "/home/runner/prefix/bin/skidl-smoke",
        r"C:\Users\runner\prefix\bin\skidl-smoke",
        r"C:\Users\runner\.cache\textlayout-skidl\Scripts\skidl-smoke.exe",
    ],
)
def test_launcher_path_accepts_both_platform_layouts(path: str) -> None:
    _assert_launcher_path(path)


def test_launcher_path_rejects_other_executables() -> None:
    with pytest.raises(AssertionError):
        _assert_launcher_path("/home/runner/prefix/bin/other-tool")


def test_probe_spec_for_skidl_is_a_module_plus_launcher_probe() -> None:
    spec = load_probe_specs()[45]
    assert spec.modules == ("skidl",)
    assert spec.executables == ("skidl-smoke",)
    assert spec.env_var == SKIDL_ENV_VAR
    assert spec.kind == "python+executable"
    assert spec.note is not None and "tool=SKIDL" in spec.note


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_skidl_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 45)
    probe = probe_target(target, load_probe_specs()[45], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "python+executable"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_stub_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_skidl_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    # The doctor probe resolves TEXTLAYOUT_SKIDL as a file or PATH
    # name (pre-existing inventory behaviour), so point it at the
    # launcher; the adapter itself also accepts the prefix directory.
    monkeypatch.setenv(SKIDL_ENV_VAR, str(prefix / "bin" / "skidl-smoke"))
    target = next(t for t in load_targets() if t.id == 45)
    probe = probe_target(target, load_probe_specs()[45], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None
    _assert_launcher_path(probe.path)


def test_probe_found_after_real_install() -> None:
    """With the pinned install present the doctor reports FOUND."""

    if not skidl_available():
        pytest.skip("pinned SKiDL 3.0.0 install not present")
    target = next(t for t in load_targets() if t.id == 45)
    probe = probe_target(target, load_probe_specs()[45])
    assert probe.status == FOUND
    assert probe.path is not None


# --- Adapter shape and absent-install honesty (C1) ---------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = SkidlAdapter()
    assert adapter.name == "skidl"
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


def test_repo_code_never_imports_skidl() -> None:
    """The adapter must never ``import skidl``: only the generated
    driver, running under the isolated venv python, touches the
    upstream package. (The driver source is an embedded string; its
    indented ``from skidl import ...`` lines are not repo imports.)
    """

    assert "skidl" not in sys.modules
    adapter_path = Path(skidl_adapter.__file__)
    for line in adapter_path.read_text(encoding="utf-8").splitlines():
        assert not line.startswith(("import skidl", "from skidl")), (
            f"repo code must not import skidl: {line!r}"
        )


def test_absent_install_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_skidl_discovery(tmp_path, monkeypatch)
    assert skidl_available() is False
    adapter = SkidlAdapter()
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
    adapter = SkidlAdapter()
    existing = tmp_path / "probe-run"
    existing.mkdir()
    result = adapter.prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert "already exists" in result.reason


def test_execute_without_output_directory_is_failed() -> None:
    adapter = SkidlAdapter()
    prepared = SimulationResult(
        status="prepared",
        solver="skidl",
        readiness_level=2,
        reason="no output directory",
    )
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- SI values, s-expressions, netlist validation ----------------------------


def test_rc_corner_frequency_matches_first_principles_value() -> None:
    assert rc_corner_frequency(R_OHM, C_F) == FC_HZ
    assert rc_corner_frequency(1000.0, 10e-9) == pytest.approx(15915.494309189537)


def test_parse_si_value_accepts_k_and_n() -> None:
    assert parse_si_value("1k") == 1000.0
    assert parse_si_value("10n") == 10e-9
    assert parse_si_value("2.2u") == pytest.approx(2.2e-6)
    assert parse_si_value("47") == 47.0
    assert parse_si_value("1M") == 1e6


def test_parse_si_value_rejects_source_values() -> None:
    for bad in ("AC 1", "", "1x", "k", "-1k", "1kk"):
        with pytest.raises(ValueError):
            parse_si_value(bad)


def test_parse_sexp_handles_nested_lists_and_strings() -> None:
    parsed = parse_sexp('(export (version "D") (design (tool "SKiDL (3.0.0)")))')
    assert parsed == ["export", ["version", "D"], ["design", ["tool", "SKiDL (3.0.0)"]]]


def test_parse_sexp_rejects_unbalanced_parens() -> None:
    with pytest.raises(ValueError):
        parse_sexp('(export (version "D")')
    with pytest.raises(ValueError):
        parse_sexp("(export))")
    with pytest.raises(ValueError):
        parse_sexp("")


def test_default_input_is_the_predeclared_rc_case() -> None:
    inputs = default_input()
    assert inputs.r_ohm == R_OHM
    assert inputs.c_f == C_F
    assert inputs.fc_hz == FC_HZ
    assert inputs.r_value == R_VALUE
    assert inputs.c_value == C_VALUE
    assert inputs.skidl_version == SKIDL_VERSION
    assert inputs.skidl_tag_commit == SKIDL_TAG_COMMIT
    assert inputs.skidl_main_commit == SKIDL_MAIN_COMMIT
    assert inputs.sdist_sha256 == SKIDL_SDIST_SHA256


def test_input_rejects_inconsistent_fc() -> None:
    with pytest.raises(ValueError):
        SkidlInput(fc_hz=16000.0)
    with pytest.raises(ValueError):
        SkidlInput(r_value="2k")
    with pytest.raises(ValueError):
        SkidlInput(c_value="22n")


def test_driver_source_is_self_contained() -> None:
    from textlayout.solvers.skidl_adapter import _driver_source

    source = _driver_source()
    assert "from skidl import" in source
    assert "generate_netlist" in source
    assert "netlist_to_skidl" in source
    assert "ERC()" in source
    assert "control-unconnected" in source
    assert "import textlayout" not in source
    assert "from textlayout" not in source
    assert "skidl_run.json" in source


def test_parser_reads_canonical_netlist() -> None:
    netlist = parse_kicad_netlist(_canonical_netlist_text())
    assert netlist.version == "D"
    assert netlist.tool == "SKiDL (3.0.0)"
    assert netlist.source == "run_skidl_probe.py"
    assert {component.ref for component in netlist.components} == {"V1", "R1", "C1"}
    by_ref = {component.ref: component for component in netlist.components}
    assert by_ref["R1"].part == "R"
    assert by_ref["R1"].value == "1k"
    assert by_ref["R1"].footprint == "Resistor_SMD:R_0603_1608Metric"
    assert by_ref["R1"].tag == "R1"
    assert by_ref["C1"].part == "C"
    assert by_ref["C1"].value == "10n"
    assert by_ref["V1"].part == "VSIN"
    assert by_ref["V1"].value == "AC 1"
    assert {net.name for net in netlist.nets} == {"IN", "OUT", "GND"}
    by_name = {net.name: net for net in netlist.nets}
    assert {(ref, pin) for ref, pin, _ in by_name["IN"].nodes} == {("V1", "1"), ("R1", "1")}
    assert {(ref, pin) for ref, pin, _ in by_name["OUT"].nodes} == {("R1", "2"), ("C1", "1")}
    assert {(ref, pin) for ref, pin, _ in by_name["GND"].nodes} == {("V1", "2"), ("C1", "2")}


def test_validation_accepts_canonical_netlist() -> None:
    netlist = parse_kicad_netlist(_canonical_netlist_text())
    validation = validate_skidl_netlist(netlist)
    assert validation.valid is True
    assert validation.components_ok is True
    assert validation.nets_ok is True
    assert validation.tags_ok is True
    assert validation.tool_ok is True
    assert validation.version_ok is True


def test_validation_rejects_tampered_value() -> None:
    netlist = parse_kicad_netlist(_canonical_netlist_text(r_value="2k"))
    assert validate_skidl_netlist(netlist).valid is False
    assert validate_skidl_netlist(netlist).components_ok is False


def test_validation_rejects_dropped_node() -> None:
    netlist = parse_kicad_netlist(_canonical_netlist_text(drop_out_node=True))
    validation = validate_skidl_netlist(netlist)
    assert validation.valid is False
    assert validation.nets_ok is False


def test_validation_rejects_wrong_tool_string() -> None:
    netlist = parse_kicad_netlist(_canonical_netlist_text(tool="SKiDL (2.3.0)"))
    validation = validate_skidl_netlist(netlist)
    assert validation.valid is False
    assert validation.tool_ok is False


def test_extract_rc_recovers_known_values() -> None:
    netlist = parse_kicad_netlist(_canonical_netlist_text())
    r_ohm, c_f = extract_rc_from_netlist(netlist)
    assert r_ohm == R_OHM
    assert c_f == C_F
    assert rc_corner_frequency(r_ohm, c_f) == FC_HZ


def test_normalize_netlist_text_strips_date_and_tstamps() -> None:
    text = '(date "12/10/2026 05:26 AM") (tstamps "a72863bf-54a9-572d-9e4d-5ff225d2e858")'
    assert normalize_netlist_text(text) == '(date "X") (tstamps "X")'
    assert normalize_netlist_text('(tstamps "/")') == '(tstamps "/")'


def test_assessment_accepts_canonical_run(tmp_path: Path) -> None:
    netlist_path = tmp_path / "rc_lowpass.net"
    netlist_path.write_text(_canonical_netlist_text(), encoding="utf-8")
    roundtrip_path = tmp_path / "skidl_roundtrip.py"
    roundtrip_path.write_text(_canonical_roundtrip_text(), encoding="utf-8")
    assessment = assess_skidl_run(_canonical_run_record(), netlist_path, roundtrip_path)
    assert assessment.all_gates_pass is True
    assert assessment.fc_hz == FC_HZ
    assert assessment.fc_rel_error == 0.0
    assert assessment.r_ohm == R_OHM
    assert assessment.c_f == C_F
    assert assessment.erc_errors == 0
    assert assessment.erc_warnings == 0
    assert assessment.gen_errors == 0
    assert assessment.netlist_valid is True
    assert assessment.cross_check_ok is True


def test_assessment_rejects_tampered_netlist(tmp_path: Path) -> None:
    netlist_path = tmp_path / "rc_lowpass.net"
    netlist_path.write_text(_canonical_netlist_text(r_value="2k"), encoding="utf-8")
    roundtrip_path = tmp_path / "skidl_roundtrip.py"
    roundtrip_path.write_text(_canonical_roundtrip_text(), encoding="utf-8")
    assessment = assess_skidl_run(_canonical_run_record(), netlist_path, roundtrip_path)
    assert assessment.all_gates_pass is False
    assert assessment.netlist_valid is False
    assert assessment.r_ohm == 2000.0
    assert assessment.fc_rel_error == pytest.approx(0.5)


def test_assessment_rejects_tampered_truth(tmp_path: Path) -> None:
    netlist_path = tmp_path / "rc_lowpass.net"
    netlist_path.write_text(_canonical_netlist_text(), encoding="utf-8")
    roundtrip_path = tmp_path / "skidl_roundtrip.py"
    roundtrip_path.write_text(_canonical_roundtrip_text(), encoding="utf-8")
    assessment = assess_skidl_run(
        _canonical_run_record(truth_r=2000.0), netlist_path, roundtrip_path
    )
    assert assessment.all_gates_pass is False


def test_assessment_rejects_missing_roundtrip_line(tmp_path: Path) -> None:
    netlist_path = tmp_path / "rc_lowpass.net"
    netlist_path.write_text(_canonical_netlist_text(), encoding="utf-8")
    roundtrip_path = tmp_path / "skidl_roundtrip.py"
    roundtrip_path.write_text("from skidl import *\n", encoding="utf-8")
    assessment = assess_skidl_run(_canonical_run_record(), netlist_path, roundtrip_path)
    assert assessment.all_gates_pass is False
    assert assessment.cross_check_ok is False


def test_control_assessment_detects_unconnected_pin() -> None:
    record = _canonical_run_record()
    record["mode"] = "control-unconnected"
    record["erc"] = {"errors": 0, "warnings": 2, "bare_errors": 0, "bare_warnings": 0}
    assessment = assess_skidl_control_run(record)
    assert assessment.control_detected is True
    assert assessment.erc_warnings == 2
    assert assessment.erc_errors == 0


def test_control_assessment_rejects_clean_erc() -> None:
    record = _canonical_run_record()
    record["mode"] = "control-unconnected"
    record["erc"] = {"errors": 0, "warnings": 0, "bare_errors": 0, "bare_warnings": 0}
    assessment = assess_skidl_control_run(record)
    assert assessment.control_detected is False


# --- Stub-install execution path (C4, deterministic, no real install) ---------


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub SKiDL venv python is a POSIX script",
)
def test_stub_skidl_execute_path_passes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_skidl_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(SKIDL_ENV_VAR, str(prefix))
    assert skidl_available() is True
    assert skidl_version() == SKIDL_VERSION
    adapter = SkidlAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["fc_hz"] == FC_HZ
    assert result.extracted_quantities["fc_rel_error"] == 0.0
    assert result.extracted_quantities["r_ohm"] == R_OHM
    assert result.extracted_quantities["c_f"] == C_F
    assert result.extracted_quantities["erc_errors"] == 0
    assert result.extracted_quantities["erc_warnings"] == 0
    assert result.extracted_quantities["gen_errors"] == 0
    assert result.extracted_quantities["netlist_valid"] is True
    assert result.extracted_quantities["cross_check_ok"] is True
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert result.extracted_quantities["fc_comparison"]["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    quantity_evidence = evidence["quantity_evidence"]
    assert quantity_evidence is not None
    assert quantity_evidence["status"] == "PHYSICS_VERIFIED"
    assert quantity_evidence["extracted_value"] == FC_HZ
    assert quantity_evidence["error_percent"] == 0.0
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.fc_hz == FC_HZ
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    assert assessment.netlist_valid is True


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub SKiDL venv python is a POSIX script",
)
def test_stub_skidl_control_run_detects_unconnected_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_skidl_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(SKIDL_ENV_VAR, str(prefix))
    python = skidl_python()
    assert python is not None
    prepared = SkidlAdapter().prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.output_dir is not None
    completed = subprocess.run(
        [python, "run_skidl_probe.py", "skidl_smoke_input.json", "control-unconnected"],
        cwd=prepared.output_dir,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0
    control_path = Path(prepared.output_dir) / "skidl_control_run.json"
    record = json.loads(control_path.read_bytes())
    assessment = assess_skidl_control_run(record)
    assert assessment.control_detected is True
    assert assessment.erc_warnings == 2


def test_verify_rejects_fabricated_pass_without_backing_evidence() -> None:
    """An executed result carrying all_gates_pass=True but no extracted
    fc, no target comparisons, and no retained solver outputs must not
    verify -- the shared evidence contract is the only place
    PHYSICS_VERIFIED can be minted.
    """

    adapter = SkidlAdapter()
    fabricated = SimulationResult(
        status="executed",
        solver="skidl",
        readiness_level=4,
        reason="fabricated pass",
        extracted_quantities={"all_gates_pass": True},
    )
    assert fabricated.physics_verified is False
    assert adapter.verify(fabricated) is False
    evidence = adapter.to_evidence(fabricated)
    assert evidence["status"] == "SIMULATION_INVALID"
    assert evidence["quantity_evidence"] is None


def test_verify_rejects_pass_without_retained_outputs(tmp_path: Path) -> None:
    """Same gate, second leg: in-tolerance comparisons with extracted
    fc are still not verifiable when the solver outputs they cite do
    not exist on disk.
    """

    adapter = SkidlAdapter()
    fabricated = SimulationResult(
        status="executed",
        solver="skidl",
        readiness_level=4,
        reason="fabricated pass with comparisons",
        output_dir=tmp_path,
        extracted_quantities={
            "all_gates_pass": True,
            "fc_hz": FC_HZ,
            "fc_comparison": target_comparison(FC_HZ, FC_HZ, 1e-7, "fc"),
        },
        target_comparison=target_comparison(FC_HZ, FC_HZ, 1e-7, "fc"),
    )
    assert adapter.verify(fabricated) is False


def test_verify_rejects_pass_with_fc_out_of_tolerance() -> None:
    adapter = SkidlAdapter()
    fabricated = SimulationResult(
        status="executed",
        solver="skidl",
        readiness_level=4,
        reason="fabricated pass with wrong fc",
        extracted_quantities={
            "all_gates_pass": True,
            "fc_hz": 2.0 * FC_HZ,
            "fc_comparison": target_comparison(2.0 * FC_HZ, FC_HZ, 1e-7, "fc"),
        },
        target_comparison=target_comparison(2.0 * FC_HZ, FC_HZ, 1e-7, "fc"),
    )
    assert adapter.verify(fabricated) is False


def test_verify_recomputes_fc_gate_instead_of_trusting_the_flag() -> None:
    """A result whose ``fc_comparison`` flag says in-tolerance but whose
    extracted fc is out of tolerance must not verify: the fc gate is
    recomputed from the extracted value, never trusted from the flag.
    """

    adapter = SkidlAdapter()
    fabricated = SimulationResult(
        status="executed",
        solver="skidl",
        readiness_level=4,
        reason="lying fc_comparison flag",
        extracted_quantities={
            "all_gates_pass": True,
            "fc_hz": 2.0 * FC_HZ,
            "fc_comparison": {"within_tolerance": True},
        },
        target_comparison=target_comparison(FC_HZ, FC_HZ, 1e-7, "fc"),
    )
    assert adapter.verify(fabricated) is False


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub SKiDL venv python is a POSIX script",
)
def test_stub_skidl_gate_failure_is_not_physics_verified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex P2 regression: fc in tolerance but an ERC gate failed must
    not report physics verification anywhere -- not on the result, not
    in ``to_dict()``, and not via ``verify()`` -- while the fc-only
    comparison stays truthfully recorded in extracted quantities.
    """

    _neutralize_skidl_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(
        tmp_path,
        erc={"errors": 1, "warnings": 0, "bare_errors": 0, "bare_warnings": 0},
    )
    monkeypatch.setenv(SKIDL_ENV_VAR, str(prefix))
    adapter = SkidlAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.extracted_quantities["erc_errors"] == 1
    # The read-back R/C still recover fc exactly: only the ERC gate failed.
    assert result.extracted_quantities["fc_hz"] == FC_HZ
    assert result.extracted_quantities["fc_rel_error"] == 0.0
    assert result.extracted_quantities["fc_comparison"]["within_tolerance"] is True
    # ... but no physics-verified claim may be minted for a rejected run.
    assert result.physics_verified is False
    assert result.target_comparison is None
    assert result.to_dict()["physics_verified"] is False
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SIMULATION_INVALID"
    assert evidence["result"]["physics_verified"] is False


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub SKiDL venv python is a POSIX script",
)
def test_stub_skidl_failing_run_is_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _neutralize_skidl_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path, failing=True)
    monkeypatch.setenv(SKIDL_ENV_VAR, str(prefix))
    adapter = SkidlAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "return code 3" in result.reason


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub SKiDL venv python is a POSIX script",
)
def test_stub_skidl_tampered_truth_fails_gate_not_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_skidl_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path, truth_r=2000.0)
    monkeypatch.setenv(SKIDL_ENV_VAR, str(prefix))
    adapter = SkidlAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SIMULATION_INVALID"


# --- Retained evidence (the committed live run) --------------------------------


def test_retained_evidence_assesses_clean() -> None:
    if not RETAINED_RUN.is_file():
        pytest.skip("retained SKiDL evidence not present")
    assessment = SkidlAdapter().parse(RETAINED_DIR)
    assert assessment.all_gates_pass is True
    assert assessment.fc_hz == pytest.approx(FC_HZ, rel=1e-9)
    assert assessment.fc_rel_error <= GATE_MAX_REL_FC_ERROR
    assert assessment.erc_errors == 0
    assert assessment.erc_warnings == 0
    assert assessment.gen_errors == 0
    assert assessment.netlist_valid is True
    assert assessment.cross_check_ok is True


def test_retained_control_run_detects_fault() -> None:
    if not RETAINED_CONTROL.is_file():
        pytest.skip("retained SKiDL control evidence not present")
    record = json.loads(RETAINED_CONTROL.read_bytes())
    assessment = assess_skidl_control_run(record)
    assert assessment.control_detected is True
    assert assessment.erc_warnings >= 1
    assert assessment.erc_errors == 0


def test_retained_netlist_roundtrips_through_parser() -> None:
    if not RETAINED_NETLIST.is_file():
        pytest.skip("retained SKiDL evidence not present")
    text = RETAINED_NETLIST.read_text(encoding="utf-8")
    netlist = parse_kicad_netlist(text)
    assert validate_skidl_netlist(netlist).valid is True
    r_ohm, c_f = extract_rc_from_netlist(netlist)
    assert r_ohm == R_OHM
    assert c_f == C_F
    assert rc_corner_frequency(r_ohm, c_f) == pytest.approx(FC_HZ, rel=1e-9)
    roundtrip = RETAINED_ROUNDTRIP.read_text(encoding="utf-8")
    for line in EXPECTED_ROUNDTRIP_LINES:
        assert line in roundtrip


# --- Live run (real pinned install; opt-in, never fails when absent) ----------


@pytest.mark.skipif(
    os.environ.get("TEXTLAYOUT_SKIDL_LIVE") != "1",
    reason="live SKiDL run is opt-in via TEXTLAYOUT_SKIDL_LIVE=1",
)
def test_live_skidl_execute_path_passes_gate(tmp_path: Path) -> None:
    if not skidl_available():
        pytest.skip("pinned SKiDL 3.0.0 install not present")
    adapter = SkidlAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["fc_hz"] == pytest.approx(FC_HZ, rel=1e-9)
    assert result.extracted_quantities["fc_rel_error"] <= GATE_MAX_REL_FC_ERROR
    assert result.extracted_quantities["erc_errors"] == 0
    assert result.extracted_quantities["erc_warnings"] == 0
    assert adapter.verify(result) is True
    # The ERC control run, in the same directory via the real driver.
    assert prepared.output_dir is not None
    python = skidl_python()
    assert python is not None
    completed = subprocess.run(
        [python, "run_skidl_probe.py", "skidl_smoke_input.json", "control-unconnected"],
        cwd=prepared.output_dir,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert completed.returncode == 0
    control_path = Path(prepared.output_dir) / "skidl_control_run.json"
    control = assess_skidl_control_run(json.loads(control_path.read_bytes()))
    assert control.control_detected is True
    # Repeat determinism: a second driver run produces the same netlist
    # after normalizing the date line and the UUID tstamps.
    netlist_path = Path(prepared.output_dir) / "rc_lowpass.net"
    first = normalize_netlist_text(netlist_path.read_text(encoding="utf-8"))
    completed = subprocess.run(
        [python, "run_skidl_probe.py", "skidl_smoke_input.json"],
        cwd=prepared.output_dir,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert completed.returncode == 0
    second = normalize_netlist_text(netlist_path.read_text(encoding="utf-8"))
    assert first == second
    assert math.isfinite(result.extracted_quantities["fc_hz"])
