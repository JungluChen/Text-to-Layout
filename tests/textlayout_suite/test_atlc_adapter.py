"""ATLC typed adapter: absent-tool honesty, coaxial execution, reference.

The deterministic tests run without ATLC installed: they exercise the
missing-binary path, the strict stdout / generator / bitmap parsers on
canned solver output, the exact coaxial reference, and the adapter's run
path behind stub ``atlc`` / ``create_bmp_for_circ_in_circ`` binaries that
write a canned bitmap and a canned result line derived from the exact
values. The stubs are POSIX scripts, so the stub-execution tests skip on
Windows. The live test runs the adapter against the real pinned ATLC
4.6.1; it runs only with TEXTLAYOUT_ATLC_LIVE=1 and skips (never fails)
when the binary is absent.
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
    FOUND,
    MISSING,
    load_probe_specs,
    probe_target,
)
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult
from textlayout.solvers.atlc_adapter import (
    ATLC_ENV_VAR,
    ATLC_TARBALL_SHA256,
    ATLC_VERSION,
    BITMAP_FILE,
    C_LIGHT_M_PER_S,
    D_INNER,
    D_OUTER,
    ER,
    ETA0_OHM,
    GATE_MAX_REL_CONSISTENCY_ERROR,
    GATE_MAX_REL_THEORY_ERROR,
    GATE_MAX_REL_ZO_ERROR,
    AtlcAdapter,
    AtlcInput,
    assess_atlc_run,
    atlc_available,
    atlc_version,
    check_point,
    default_input,
    discover_atlc,
    discover_generator,
    exact_c_pf_per_m,
    exact_l_nh_per_m,
    exact_zo_ohm,
    gate_results,
    parse_atlc_stdout,
    parse_coax_bitmap,
    parse_generator_theoretical_zo,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-03-091900"
RETAINED_RUN = EVIDENCE_DIR / "atlc_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "atlc_smoke_input.json"
RETAINED_BITMAP = EVIDENCE_DIR / "coaxial_1.bmp"
RETAINED_STDOUT = EVIDENCE_DIR / "atlc.stdout.txt"

REAL_ATLC_LINE = (
    "coaxial_1.bmp 2 Er=  1.00 Zo=  67.390 Ohms C=   49.5 pF/m "
    "L=  224.8 nH/m v= 2.998e+08 m/s v_f= 1.000 VERSION= 4.6.1\n"
)
REAL_THEORY_LINE = "Zo is theoretically 67.389153 Ohms\n"
REAL_BITMAP_SHA256 = (
    "1d255170b934e2eddb7a5548a4d188b6032027c58c13941c34cd7154994e6a8e"
)


def _neutralize_atlc_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient ATLC discovery surface for hermetic tests.

    atlc is discovered from ``TEXTLAYOUT_ATLC``, the repository
    ``.tools`` tree, PATH, and the ``$HOME/.cache/textlayout-atlc``
    install record. All four are neutralized here; the hermetic tests
    below must not depend on an ATLC install that happens to be
    installed on the machine running the suite.
    """

    monkeypatch.delenv(ATLC_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path))
    # ``discover_atlc`` also consults $HOME/.cache/textlayout-atlc;
    # point HOME at the empty tmp dir so a real install on the test machine
    # cannot leak into the hermetic tests (USERPROFILE covers Windows).
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``AtlcAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="AtlcProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _write_stub_atlc(path: Path, *, failing: bool = False) -> Path:
    """Write a stub ``atlc`` binary for adapter tests.

    With no arguments it prints the usage header with the pinned
    version on stderr and exits 8 (as the real binary does); with the
    smoke-case arguments it prints the canned result line derived from
    the real 4.6.1 run. A failing stub exits 3 without printing a result.
    """

    script = (
        f"#!{sys.executable}\n"
        '"""Stub atlc binary for adapter tests (never a real solve)."""\n'
        "import sys\n"
        "\n"
        "if len(sys.argv) == 1:\n"
        "    print('atlc 4.6.1: options are:', file=sys.stderr)\n"
        "    raise SystemExit(8)\n"
        f"if {failing!r}:\n"
        "    print('stub atlc: simulated failure', file=sys.stderr)\n"
        "    raise SystemExit(3)\n"
        f"print({REAL_ATLC_LINE!r}, end='')\n"
        "raise SystemExit(0)\n"
    )
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _write_stub_generator(path: Path) -> Path:
    """Write a stub ``create_bmp_for_circ_in_circ`` for adapter tests.

    Draws the fixed coaxial case as a 410 x 410 24-bit BMP with the
    same geometry the real generator draws (inner diameter 130 px,
    outer diameter 400 px, 0.03 units per pixel) and prints the
    theoretical Zo line on stdout. The pixel rule is the
    centre-distance rule (pixel centre within the radius); it
    reproduces the real bitmap's diameters to within half a pixel.
    """

    script = (
        f"#!{sys.executable}\n"
        '"""Stub create_bmp_for_circ_in_circ for adapter tests."""\n'
        "import struct\n"
        "import sys\n"
        "\n"
        "OUTFILE = sys.argv[-1]\n"
        "W = H = 410\n"
        "ROW = ((W * 3 + 3) // 4) * 4\n"
        "PIXELS = bytearray()\n"
        "for y in range(H - 1, -1, -1):\n"
        "    row = bytearray()\n"
        "    for x in range(W):\n"
        "        d2 = (x - 205) ** 2 + (y - 204.5) ** 2\n"
        "        if d2 <= 65 ** 2:\n"
        "            row += bytes((0, 0, 255))\n"
        "        elif d2 <= 200 ** 2:\n"
        "            row += bytes((255, 255, 255))\n"
        "        else:\n"
        "            row += bytes((0, 255, 0))\n"
        "    row += b'\\x00' * (ROW - W * 3)\n"
        "    PIXELS += row\n"
        "header = struct.pack('<2sIHHI', b'BM', 54 + len(PIXELS), 0, 0, 54)\n"
        "header += struct.pack('<IiiHHIIiiII', 40, W, H, 1, 24, 0, len(PIXELS), 0, 0, 0, 0)\n"
        "with open(OUTFILE, 'wb') as fh:\n"
        "    fh.write(header)\n"
        "    fh.write(PIXELS)\n"
        f"print({REAL_THEORY_LINE!r}, end='')\n"
        "raise SystemExit(0)\n"
    )
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_atlc_is_an_executable_probe() -> None:
    spec = load_probe_specs()[30]
    assert spec.executables == ("atlc",)
    assert spec.modules == ()
    assert spec.env_var == ATLC_ENV_VAR
    assert spec.kind == "executable"


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_atlc_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 30)
    probe = probe_target(target, load_probe_specs()[30], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "executable"
    assert "not located" in probe.detail


def test_probe_reports_found_with_stub_atlc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_atlc_discovery(tmp_path, monkeypatch)
    stub = _write_stub_atlc(tmp_path / "atlc")
    monkeypatch.setenv(ATLC_ENV_VAR, str(stub))
    target = next(t for t in load_targets() if t.id == 30)
    probe = probe_target(target, load_probe_specs()[30], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path == str(stub)


# --- Adapter shape and absent-binary honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = AtlcAdapter()
    assert adapter.name == "atlc"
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


def test_absent_atlc_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_atlc_discovery(tmp_path, monkeypatch)
    assert discover_atlc() is None
    assert discover_generator() is None
    assert atlc_version() is None
    assert atlc_available() is False
    adapter = AtlcAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "atlc"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "atlc_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_atlc_version"] == ATLC_VERSION
    assert evidence["tarball_sha256"] == ATLC_TARBALL_SHA256


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_atlc_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = AtlcAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_atlc_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="atlc", readiness_level=2, reason="no dir"
    )
    result = AtlcAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact coaxial reference (C5, no ATLC needed) ----------------------------


def test_exact_reference_matches_first_principles_values() -> None:
    assert exact_zo_ohm() == pytest.approx(67.38915325912009, rel=1e-12)
    assert exact_c_pf_per_m() == pytest.approx(49.49818759911642, rel=1e-12)
    assert exact_l_nh_per_m() == pytest.approx(224.78601933047992, rel=1e-12)
    assert ETA0_OHM == pytest.approx(376.73031346177066, rel=1e-12)
    assert ETA0_OHM == pytest.approx(4.0 * math.pi * 1e-7 * C_LIGHT_M_PER_S, rel=1e-15)
    assert default_input().exact_zo_ohm == pytest.approx(67.38915325912009, rel=1e-12)
    assert default_input().atlc_version == ATLC_VERSION
    assert default_input().tarball_sha256 == ATLC_TARBALL_SHA256
    assert default_input().outer_diameter == D_OUTER
    assert default_input().inner_diameter == D_INNER
    assert default_input().er == ER
    # The man page's documented exact value 67.4358 is 60*ln(D/d), the
    # textbook approximation eta0/(2*pi) ~= 60; it differs from the
    # first-principles exact value by the 60-vs-59.9585 ratio, 0.069%.
    assert 60.0 * math.log(D_OUTER / D_INNER) == pytest.approx(67.4358, rel=1e-4)
    assert abs(
        60.0 * math.log(D_OUTER / D_INNER) - exact_zo_ohm()
    ) / exact_zo_ohm() == pytest.approx(6.922855944559173e-04, rel=1e-9)
    # sqrt(L/C) of the exact values reproduces the exact Zo, and the
    # exact C and L are mutually consistent through eta0 and eps0.
    assert math.sqrt(
        exact_l_nh_per_m() * 1e-9 / (exact_c_pf_per_m() * 1e-12)
    ) == pytest.approx(exact_zo_ohm(), rel=1e-9)


def test_retained_input_parses_as_default_input() -> None:
    parsed = AtlcInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert parsed == default_input()
    assert RETAINED_INPUT.read_text(encoding="utf-8") == (
        default_input().model_dump_json(indent=2) + "\n"
    )


# --- Strict parsers (C4, no ATLC needed) -------------------------------------


def test_parser_reads_real_stdout_line() -> None:
    output = parse_atlc_stdout(REAL_ATLC_LINE)
    assert output.bitmap_file == BITMAP_FILE
    assert output.er == 1.0
    assert output.zo_ohm == 67.39
    assert output.c_pf_per_m == 49.5
    assert output.l_nh_per_m == 224.8
    assert output.v_m_per_s == 2.998e8
    assert output.v_f == 1.0
    assert output.version == ATLC_VERSION


def test_parser_reads_retained_stdout() -> None:
    assert parse_atlc_stdout(RETAINED_STDOUT.read_text(encoding="utf-8")).zo_ohm == 67.39


def test_parser_rejects_wrong_version() -> None:
    with pytest.raises(ValueError, match="version is 4.2.2"):
        parse_atlc_stdout(REAL_ATLC_LINE.replace("VERSION= 4.6.1", "VERSION= 4.2.2"))


def test_parser_rejects_two_lines() -> None:
    with pytest.raises(ValueError, match="exactly one result line"):
        parse_atlc_stdout(REAL_ATLC_LINE + REAL_ATLC_LINE)


def test_parser_rejects_wrong_er() -> None:
    with pytest.raises(ValueError, match="Er is 2.1"):
        parse_atlc_stdout(REAL_ATLC_LINE.replace("Er=  1.00", "Er=  2.10"))


def test_generator_theory_parser_reads_real_line() -> None:
    assert parse_generator_theoretical_zo(REAL_THEORY_LINE) == 67.389153
    assert parse_generator_theoretical_zo(
        "DD=12.000000 dd=3.900000 hh=0.000000 x=1.700962\n"
        "D=400 d=130 h=0 x=1.700962\n"
        "Zo is theoretically 67.389153 Ohms\n"
    ) == 67.389153


def test_generator_theory_parser_rejects_missing_line() -> None:
    with pytest.raises(ValueError, match="no theoretical Zo"):
        parse_generator_theoretical_zo("nothing here\n")


def test_bitmap_parser_reads_retained_bitmap() -> None:
    geometry = parse_coax_bitmap(RETAINED_BITMAP)
    assert geometry.width_px == 410
    assert geometry.height_px == 410
    assert geometry.bits_per_pixel == 24
    assert geometry.distinct_colours == 3
    assert geometry.red_live_px == 13273
    assert geometry.green_ground_px == 42491
    assert geometry.white_vacuum_px == 112336
    assert geometry.inner_diameter_px == pytest.approx(130.00, abs=0.05)
    assert geometry.outer_diameter_px == pytest.approx(399.91, abs=0.05)
    assert geometry.sha256 == REAL_BITMAP_SHA256
    assert geometry.file_size_bytes == 505174
    assert geometry.data_offset == 54
    assert geometry.header_size == 40
    assert geometry.planes == 1


def test_bitmap_parser_rejects_non_bmp(tmp_path: Path) -> None:
    bad = tmp_path / "bad.bmp"
    bad.write_bytes(b"not a bitmap at all")
    with pytest.raises(ValueError, match="not a BMP"):
        parse_coax_bitmap(bad)


def test_check_point_matches_real_run() -> None:
    output = parse_atlc_stdout(REAL_ATLC_LINE)
    point = check_point(output, 67.389153)
    assert point.rel_zo_error == pytest.approx(1.2564943154159261e-05, rel=1e-9)
    assert point.rel_sqrt_lc_error <= GATE_MAX_REL_CONSISTENCY_ERROR
    assert point.rel_v_error <= GATE_MAX_REL_CONSISTENCY_ERROR
    assert point.rel_c_error <= GATE_MAX_REL_CONSISTENCY_ERROR
    assert point.rel_l_error <= GATE_MAX_REL_CONSISTENCY_ERROR
    geometry = parse_coax_bitmap(RETAINED_BITMAP)
    gates = gate_results(point, 67.389153, geometry)
    assert all(gates.values())


# --- Stub-binary execution path (C4, deterministic, no real ATLC) -------------


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub ATLC binaries are POSIX scripts; on Windows ATLC runs via WSL",
)
def test_stub_atlc_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_atlc_discovery(tmp_path, monkeypatch)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    _write_stub_atlc(bindir / "atlc")
    _write_stub_generator(bindir / "create_bmp_for_circ_in_circ")
    monkeypatch.setenv(ATLC_ENV_VAR, str(bindir / "atlc"))
    assert atlc_available() is True
    assert atlc_version() == ATLC_VERSION
    assert discover_generator(str(bindir / "atlc")) == str(
        bindir / "create_bmp_for_circ_in_circ"
    )
    adapter = AtlcAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["zo_ohm"] == 67.39
    assert result.extracted_quantities["rel_zo_error"] == pytest.approx(
        1.2564943154159261e-05, rel=1e-9
    )
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.zo_ohm == 67.39
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    # The stub bitmap satisfies the same geometry gates as the real one.
    assert assessment.inner_diameter_px == pytest.approx(130.0, abs=0.5)
    assert assessment.outer_diameter_px == pytest.approx(400.0, abs=0.5)


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub ATLC binaries are POSIX scripts; on Windows ATLC runs via WSL",
)
def test_stub_atlc_failing_run_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_atlc_discovery(tmp_path, monkeypatch)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    _write_stub_atlc(bindir / "atlc", failing=True)
    _write_stub_generator(bindir / "create_bmp_for_circ_in_circ")
    monkeypatch.setenv(ATLC_ENV_VAR, str(bindir / "atlc"))
    adapter = AtlcAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "return code 3" in result.reason
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = AtlcAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.zo_ohm == 67.39
    assert assessment.exact_zo_ohm == pytest.approx(67.38915325912009, rel=1e-12)
    assert assessment.rel_zo_error == pytest.approx(1.2564943154159261e-05, rel=1e-9)
    assert assessment.rel_zo_error <= GATE_MAX_REL_ZO_ERROR
    assert assessment.rel_sqrt_lc_error <= GATE_MAX_REL_CONSISTENCY_ERROR
    assert assessment.rel_v_error <= GATE_MAX_REL_CONSISTENCY_ERROR
    assert assessment.rel_theory_error <= GATE_MAX_REL_THEORY_ERROR
    assert assessment.inner_diameter_px == pytest.approx(130.00, abs=0.05)
    assert assessment.outer_diameter_px == pytest.approx(399.91, abs=0.05)


def test_parse_retained_bitmap_matches_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    geometry = parse_coax_bitmap(RETAINED_BITMAP)
    assert geometry.sha256 == record["bitmap"]["sha256"]
    assert geometry.inner_diameter_px == pytest.approx(
        record["bitmap"]["inner_diameter_px"], rel=1e-12
    )
    assert geometry.outer_diameter_px == pytest.approx(
        record["bitmap"]["outer_diameter_px"], rel=1e-12
    )
    assert record["input_file_hashes"][BITMAP_FILE] == REAL_BITMAP_SHA256


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["rel_zo_error"] = 0.5
    record["all_gates_pass"] = True
    assessment = assess_atlc_run(record)
    assert assessment.all_gates_pass is False


# --- Live test (real ATLC; opt-in only) --------------------------------------


def test_live_atlc_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the adapter against the real pinned ATLC 4.6.1, when present.

    Runs only with TEXTLAYOUT_ATLC_LIVE=1; skips (never fails) when
    the binary is absent.
    """

    if os.environ.get("TEXTLAYOUT_ATLC_LIVE") != "1":
        pytest.skip("live ATLC test needs TEXTLAYOUT_ATLC_LIVE=1")
    if not atlc_available():
        pytest.skip("pinned ATLC 4.6.1 binary not discovered")
    adapter = AtlcAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["zo_ohm"] == pytest.approx(
        exact_zo_ohm(), rel=GATE_MAX_REL_ZO_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
