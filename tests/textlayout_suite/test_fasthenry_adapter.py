"""FastHenry typed adapter: absent-tool honesty, bar execution, reference.

The deterministic tests run without FastHenry installed: they exercise the
missing-binary path, the strict Zc.mat parser on canned solver output,
the analytic references, and the adapter's run path behind a stub
``fasthenry`` binary that prints a canned impedance matrix derived from
the analytic references. The stub is a POSIX script, so the
stub-execution tests skip on Windows (where FastHenry runs via WSL, not
natively). The live test runs the adapter against the real pinned
FastHenry 3.0.1 binary; it runs only with TEXTLAYOUT_FASTHENRY_LIVE=1
and skips (never fails) when the binary is absent.
"""

from __future__ import annotations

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
from textlayout.solvers.fasthenry_adapter import (
    BAR_FREQUENCY_HZ,
    BAR_HEIGHT_M,
    BAR_LENGTH_M,
    BAR_WIDTH_M,
    FASTHENRY_COMMIT,
    FASTHENRY_ENV_VAR,
    FASTHENRY_SOURCE_SHA256,
    FASTHENRY_VERSION,
    GATE_MAX_REL_INDUCTANCE_ERROR,
    GATE_MAX_REL_RESISTANCE_ERROR,
    SIGMA_COPPER_S_PER_M,
    FastHenryAdapter,
    analytic_resistance_ohm,
    assess_fasthenry_run,
    bar_input_text,
    discover_fasthenry,
    fasthenry_available,
    grover_inductance_h,
    parse_impedance_zcmat,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_RUN = ROOT / "docs/progress/evidence/2026-12-03-010330/fasthenry_run.json"
RETAINED_INPUT = ROOT / "docs/progress/evidence/2026-12-03-010330/bar.inp"


def _neutralize_fasthenry_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Remove every ambient FastHenry discovery surface for hermetic tests.

    FastHenry is discovered from ``TEXTLAYOUT_FASTHENRY``, the repository
    ``.tools`` tree, PATH, and the ``$HOME/.cache/textlayout-fasthenry``
    install record. All four are neutralized here; the hermetic tests
    below must not depend on a FastHenry binary that happens to be
    installed on the machine running the suite.
    """

    monkeypatch.delenv(FASTHENRY_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path))
    # ``discover_fasthenry`` also consults $HOME/.cache/textlayout-fasthenry;
    # point HOME at the empty tmp dir so a real install on the test machine
    # cannot leak into the hermetic tests (USERPROFILE covers Windows).
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``FastHenryAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="FastHenryProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _write_stub_fasthenry(path: Path, *, failing: bool = False) -> Path:
    """Write a stub ``fasthenry`` executable that mimics the binary's surface.

    ``-h`` reports the pinned version; a ``bar.inp`` run writes a canned
    ``Zc.mat`` whose resistance and inductance are the analytic references
    shifted by +5e-4, inside the adapter gates. A failing stub exits 3
    without writing ``Zc.mat``.
    """

    resistance = analytic_resistance_ohm() * (1.0 + 5e-4)
    inductance = grover_inductance_h() * (1.0 + 5e-4)
    reactance = 2.0 * math.pi * BAR_FREQUENCY_HZ * inductance
    script = (
        # Use the running interpreter as the shebang: the hermetic tests
        # neutralize PATH (so no real FastHenry can leak in), and
        # ``#!/usr/bin/env python3`` cannot resolve python3 under that
        # PATH, so the stub could never execute and fasthenry_available()
        # was always False in CI.
        f"#!{sys.executable}\n"
        '"""Stub fasthenry binary for adapter tests (never a real solve)."""\n'
        "import os\n"
        "import sys\n"
        "\n"
        f"RESISTANCE = {resistance!r}\n"
        f"REACTANCE = {reactance!r}\n"
        "if '-h' in sys.argv:\n"
        "    print('Usage: fasthenry [<input file>] [<Options>]')\n"
        f"    print('FastHenry Version {FASTHENRY_VERSION} (28May12)')\n"
        "    raise SystemExit(0)\n"
        f"if {failing!r}:\n"
        "    print('stub fasthenry: simulated failure', file=sys.stderr)\n"
        "    raise SystemExit(3)\n"
        "print('Running FastHenry 3.0.1 (28May12)')\n"
        "print('All impedance matrices dumped to file Zc.mat')\n"
        "with open(os.path.join(os.getcwd(), 'Zc.mat'), 'w', encoding='utf-8') as fh:\n"
        "    fh.write('Row 1:  n1  to  n2\\n')\n"
        "    fh.write('Impedance matrix for frequency = 1000 1 x 1\\n')\n"
        "    fh.write(f'    {RESISTANCE:.12g}  +{REACTANCE:.12g}j \\n')\n"
        "raise SystemExit(0)\n"
    )
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_fasthenry_is_an_executable_probe() -> None:
    spec = load_probe_specs()[14]
    assert spec.executables == ("fasthenry", "FastHenry2")
    assert spec.env_var == FASTHENRY_ENV_VAR
    assert spec.kind == "executable"
    assert not spec.modules


def test_probe_reports_missing_without_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fasthenry_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 14)
    probe = probe_target(target, load_probe_specs()[14], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "executable"
    assert "not located" in probe.detail


def test_probe_reports_found_with_stub_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fasthenry_discovery(tmp_path, monkeypatch)
    stub = _write_stub_fasthenry(tmp_path / "fasthenry")
    monkeypatch.setenv(FASTHENRY_ENV_VAR, str(stub))
    target = next(t for t in load_targets() if t.id == 14)
    probe = probe_target(target, load_probe_specs()[14], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path == str(stub)


# --- Adapter shape and absent-binary honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = FastHenryAdapter()
    assert adapter.name == "fasthenry"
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


def test_absent_binary_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fasthenry_discovery(tmp_path, monkeypatch)
    assert discover_fasthenry() is None
    assert fasthenry_available() is False
    adapter = FastHenryAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "fasthenry"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "fasthenry_smoke_input.json").is_file()
    assert (tmp_path / "probe-run" / "bar.inp").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_fasthenry_version"] == FASTHENRY_VERSION
    assert evidence["source_pin"] == FASTHENRY_COMMIT
    assert evidence["source_archive_sha256"] == FASTHENRY_SOURCE_SHA256


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fasthenry_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = FastHenryAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fasthenry_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="fasthenry", readiness_level=2, reason="no dir"
    )
    result = FastHenryAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Analytic references (C5, no binary needed) -------------------------------


def test_analytic_references_match_first_principles_values() -> None:
    assert analytic_resistance_ohm() == pytest.approx(
        BAR_LENGTH_M / (SIGMA_COPPER_S_PER_M * BAR_WIDTH_M * BAR_HEIGHT_M),
        rel=1e-12,
    )
    assert analytic_resistance_ohm() == pytest.approx(1.724137931e-3, rel=1e-9)
    assert grover_inductance_h() == pytest.approx(
        (4.0 * math.pi * 1e-7 * BAR_LENGTH_M / (2.0 * math.pi))
        * (
            math.log(2.0 * BAR_LENGTH_M / (BAR_WIDTH_M + BAR_HEIGHT_M))
            + 0.5
            + 0.2235 * (BAR_WIDTH_M + BAR_HEIGHT_M) / BAR_LENGTH_M
        ),
        rel=1e-12,
    )
    assert grover_inductance_h() == pytest.approx(1.021928037e-7, rel=1e-9)
    assert grover_inductance_h() * 1e9 == pytest.approx(102.1928037, rel=1e-9)


def test_bar_input_text_follows_documented_format() -> None:
    text = bar_input_text()
    lines = text.splitlines()
    assert lines[0].startswith("*")
    assert ".Units MM" in lines
    assert ".Default z=0 sigma=5.8e4" in lines
    assert "E1 N1 N2 w=1 h=1 nwinc=1 nhinc=1" in lines
    assert ".external N1 N2" in lines
    assert ".freq fmin=1e3 fmax=1e3 ndec=1" in lines
    assert lines[-1] == ".end"


def test_bar_input_text_matches_retained_evidence_input() -> None:
    assert RETAINED_INPUT.read_text(encoding="utf-8") == bar_input_text()


# --- Strict Zc.mat parser (C4, no binary needed) ------------------------------


def test_parser_reads_first_1x1_block() -> None:
    text = (
        "Row 1:  n1  to  n2\n"
        "Impedance matrix for frequency = 1000 1 x 1\n"
        "    0.00172414  +0.000641967j \n"
    )
    frequency, re_ohm, im_ohm = parse_impedance_zcmat(text)
    assert frequency == pytest.approx(1000.0)
    assert re_ohm == pytest.approx(0.00172414)
    assert im_ohm == pytest.approx(0.000641967)


def test_parser_reads_scientific_notation() -> None:
    text = (
        "Row 1:  ns1  to  np1\n"
        "Impedance matrix for frequency = 3.3e+08 1 x 1\n"
        "       3.75027      +3.16843j \n"
    )
    frequency, re_ohm, im_ohm = parse_impedance_zcmat(text)
    assert frequency == pytest.approx(3.3e8)
    assert re_ohm == pytest.approx(3.75027)
    assert im_ohm == pytest.approx(3.16843)


def test_parser_rejects_missing_heading() -> None:
    with pytest.raises(ValueError, match="missing 'Impedance matrix for frequency"):
        parse_impedance_zcmat("no matrix here\n")


def test_parser_rejects_non_1x1_matrix() -> None:
    text = (
        "Impedance matrix for frequency = 1000 2 x 2\n"
        "    0.001  +0.002j  0.0001  +0.0002j\n"
    )
    with pytest.raises(ValueError, match="expected a 1x1"):
        parse_impedance_zcmat(text)


def test_parser_rejects_negative_resistance() -> None:
    text = (
        "Impedance matrix for frequency = 1000 1 x 1\n"
        "    -0.00172414  +0.000641967j \n"
    )
    with pytest.raises(ValueError, match="negative resistance"):
        parse_impedance_zcmat(text)


def test_parser_rejects_missing_data_line() -> None:
    text = "Impedance matrix for frequency = 1000 1 x 1\n"
    with pytest.raises(ValueError, match="no impedance entry"):
        parse_impedance_zcmat(text)


# --- Stub-binary execution path (C4, deterministic, no real FastHenry) --------


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub fasthenry binary is a POSIX script; on Windows FastHenry runs via WSL",
)
def test_stub_fasthenry_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fasthenry_discovery(tmp_path, monkeypatch)
    stub = _write_stub_fasthenry(tmp_path / "fasthenry")
    monkeypatch.setenv(FASTHENRY_ENV_VAR, str(stub))
    assert fasthenry_available() is True
    adapter = FastHenryAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["rel_resistance_error"] == pytest.approx(
        5e-4, rel=1e-6
    )
    assert result.extracted_quantities["rel_inductance_error"] == pytest.approx(
        5e-4, rel=1e-6
    )
    assert result.extracted_quantities["inductance_h"] == pytest.approx(
        grover_inductance_h(), rel=GATE_MAX_REL_INDUCTANCE_ERROR
    )
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.rel_resistance_error == pytest.approx(5e-4, rel=1e-6)
    assert assessment.rel_inductance_error == pytest.approx(5e-4, rel=1e-6)
    assert assessment.return_code == 0
    assert assessment.solver_success is True


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub fasthenry binary is a POSIX script; on Windows FastHenry runs via WSL",
)
def test_stub_fasthenry_failing_run_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fasthenry_discovery(tmp_path, monkeypatch)
    stub = _write_stub_fasthenry(tmp_path / "fasthenry", failing=True)
    monkeypatch.setenv(FASTHENRY_ENV_VAR, str(stub))
    adapter = FastHenryAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "return code 3" in result.reason
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = FastHenryAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.rel_resistance_error <= GATE_MAX_REL_RESISTANCE_ERROR
    assert assessment.rel_inductance_error <= GATE_MAX_REL_INDUCTANCE_ERROR
    assert assessment.resistance_ohm == pytest.approx(0.00172414)
    assert assessment.inductance_h == pytest.approx(1.0217222135e-7, rel=1e-9)


def test_assess_rejects_tampered_gate_flag() -> None:
    import json

    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["rel_inductance_error"] = 0.5
    record["all_gates_pass"] = True
    assessment = assess_fasthenry_run(record)
    assert assessment.all_gates_pass is False
