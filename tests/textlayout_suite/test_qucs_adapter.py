"""Qucs-S typed adapter: absent-tool honesty, RC AC-sweep execution, reference.

The deterministic tests run without Qucs-S installed: they exercise
the missing-binary path, the strict dataset parser on canned solver
output, the exact RC transfer-function reference, and the adapter's run
path behind a stub qucsator that writes a canned dataset derived from
the exact values. The stub is a POSIX script, so the stub-execution
tests skip on Windows. The live test runs the adapter against the real
pinned qucsator 1.0.8; it runs only with TEXTLAYOUT_QUCS_LIVE=1 and
skips (never fails) when the binary is absent.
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
from textlayout.solvers.qucs_adapter import (
    FC_HZ,
    GATE_MAX_COMPLEX_ERR,
    GATE_MAX_KCL_ERR_A,
    GATE_MAX_MAG_ERR,
    GATE_MAX_PHASE_ERR_DEG,
    GATE_MAX_SOURCE_ERR,
    NPOINTS,
    QUCS_APPIMAGE_SHA256,
    QUCS_COMMIT,
    QUCS_ENV_VAR,
    QUCS_VERSION,
    QUCSATOR_VERSION,
    QucsAdapter,
    QucsInput,
    assess_qucs_run,
    check_point,
    default_input,
    discover_qucs,
    exact_fc_hz,
    exact_transfer,
    exact_transfer_at_fc,
    fc_grid_index,
    parse_qucs_complex,
    parse_qucs_dataset,
    qucs_available,
    qucs_netlist_text,
    transfer_errors,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-03-081858"
RETAINED_RUN = EVIDENCE_DIR / "qucs_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "qucs_smoke_input.json"
RETAINED_NETLIST = EVIDENCE_DIR / "qucs_rc_ac.net"
RETAINED_DATASET = EVIDENCE_DIR / "qucs_rc_ac.dat"


def _neutralize_qucs_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient Qucs-S discovery surface for hermetic tests.

    qucsator is discovered from ``TEXTLAYOUT_QUCS``, the repository
    ``.tools`` tree, PATH, and the ``$HOME/.cache/textlayout-qucs-s``
    install record. All four are neutralized here; the hermetic tests
    below must not depend on a Qucs-S install that happens to be
    installed on the machine running the suite.
    """

    monkeypatch.delenv(QUCS_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path))
    # ``discover_qucs`` also consults $HOME/.cache/textlayout-qucs-s;
    # point HOME at the empty tmp dir so a real install on the test machine
    # cannot leak into the hermetic tests (USERPROFILE covers Windows).
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``QucsAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="QucsProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _format_token(value: complex) -> str:
    """Format a complex value in the Qucs dataset ``real+jimag`` grammar."""

    if value.imag == 0.0:
        return f"{value.real:+.20e}"
    sign = "+j" if value.imag >= 0 else "-j"
    return f"{value.real:+.20e}{sign}{abs(value.imag):.20e}"


def _dataset_text(
    *,
    header: str = "<Qucs Dataset 1.0.8>",
    frequencies: list[float] | None = None,
    out_v: list[complex] | None = None,
    in_v: list[complex] | None = None,
    v1_i: list[complex] | None = None,
) -> str:
    """Build a 101-point Qucs dataset text from analytic values.

    Defaults are the exact RC transfer-function values on the ideal log
    grid, so the default text parses cleanly; callers mutate one piece
    to exercise a parser rejection.
    """

    freqs = frequencies if frequencies is not None else [
        1000.0 * 10 ** (3.0 * i / (NPOINTS - 1)) for i in range(NPOINTS)
    ]
    exact = [exact_transfer(f) for f in freqs]
    out = out_v if out_v is not None else exact
    inp = in_v if in_v is not None else [complex(1.0, 0.0)] * len(freqs)
    cur = v1_i if v1_i is not None else [
        -(a - b) / 1000.0 for a, b in zip(inp, out)
    ]

    def section(name: str, values: list[complex] | list[float]) -> str:
        body = "\n".join(
            f"  {_format_token(v) if isinstance(v, complex) else f'{v:+.20e}'}"
            for v in values
        )
        return f"<dep {name} acfrequency>\n{body}\n</dep>"

    freq_body = "\n".join(f"  {f:+.20e}" for f in freqs)
    return (
        f"{header}\n"
        f"<indep acfrequency {len(freqs)}>\n{freq_body}\n</indep>\n"
        f"{section('V1.i', cur)}\n"
        f"{section('out.v', out)}\n"
        f"{section('in.v', inp)}\n"
    )


def _write_stub_qucsator(path: Path, *, failing: bool = False) -> Path:
    """Write a stub qucsator binary for adapter tests.

    ``--version`` prints the pinned version; a ``-i net -o dat`` run
    writes a canned 101-point dataset whose transfer function sits just
    inside the adapter gates (exact analytic values scaled by
    1 + 5e-13) and prints the AC-solve notification line. A failing stub
    exits 3 without writing the dataset.
    """

    script = (
        # Use the running interpreter as the shebang: the hermetic tests
        # neutralize PATH (so no real qucsator can leak in), and
        # ``#!/usr/bin/env python3`` cannot resolve python3 under that
        # PATH, so the stub could never execute and qucs_available()
        # was always False in CI.
        f"#!{sys.executable}\n"
        '"""Stub qucsator for adapter tests (never a real solve)."""\n'
        "import math\n"
        "import sys\n"
        "\n"
        "if '--version' in sys.argv:\n"
        "    print('Qucsator 1.0.8')\n"
        "    raise SystemExit(0)\n"
        f"if {failing!r}:\n"
        "    print('stub qucsator: simulated failure', file=sys.stderr)\n"
        "    raise SystemExit(3)\n"
        "out_path = sys.argv[sys.argv.index('-o') + 1]\n"
        "R = 1000.0\n"
        "C = 10e-9\n"
        "freqs = [1000.0 * 10 ** (3.0 * i / 100.0) for i in range(101)]\n"
        "exact = [1.0 / complex(1.0, 2.0 * math.pi * f * R * C) for f in freqs]\n"
        "out_v = [h * (1.0 + 5e-13) for h in exact]\n"
        "in_v = [complex(1.0, 0.0)] * 101\n"
        "v1_i = [-(a - b) / R for a, b in zip(in_v, out_v)]\n"
        "def token(v):\n"
        "    if v.imag == 0.0:\n"
        "        return f'{v.real:+.20e}'\n"
        "    sign = '+j' if v.imag >= 0 else '-j'\n"
        "    return f'{v.real:+.20e}{sign}{abs(v.imag):.20e}'\n"
        "def section(name, values):\n"
        "    body = '\\n'.join('  ' + token(v) for v in values)\n"
        "    return f'<dep {name} acfrequency>\\n{body}\\n</dep>'\n"
        "freq_body = '\\n'.join(f'  {f:+.20e}' for f in freqs)\n"
        "text = (\n"
        "    '<Qucs Dataset 1.0.8>\\n'\n"
        "    f'<indep acfrequency 101>\\n{freq_body}\\n</indep>\\n'\n"
        "    f\"{section('V1.i', v1_i)}\\n\"\n"
        "    f\"{section('out.v', out_v)}\\n\"\n"
        "    f\"{section('in.v', in_v)}\\n\"\n"
        ")\n"
        "with open(out_path, 'w', encoding='utf-8') as fh:\n"
        "    fh.write(text)\n"
        "print('parsing netlist...')\n"
        "print('checking netlist...')\n"
        "print('NOTIFY: AC1: solving AC netlist')\n"
        "raise SystemExit(0)\n"
    )
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_qucs_is_an_executable_probe() -> None:
    spec = load_probe_specs()[22]
    assert spec.modules == ()
    assert spec.executables == ("qucs-s", "qucsator")
    assert spec.env_var == QUCS_ENV_VAR
    assert spec.kind == "executable"


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_qucs_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 22)
    probe = probe_target(target, load_probe_specs()[22], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "executable"
    assert "not located" in probe.detail


def test_probe_reports_found_with_stub_qucsator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_qucs_discovery(tmp_path, monkeypatch)
    stub = _write_stub_qucsator(tmp_path / "qucsator")
    monkeypatch.setenv(QUCS_ENV_VAR, str(stub))
    target = next(t for t in load_targets() if t.id == 22)
    probe = probe_target(target, load_probe_specs()[22], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path == str(stub)


# --- Adapter shape and absent-binary honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = QucsAdapter()
    assert adapter.name == "qucs"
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


def test_absent_qucsator_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_qucs_discovery(tmp_path, monkeypatch)
    assert discover_qucs() is None
    assert qucs_available() is False
    adapter = QucsAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "qucs"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "qucs_smoke_input.json").is_file()
    assert (tmp_path / "probe-run" / "qucs_rc_ac.net").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_qucs_version"] == QUCS_VERSION
    assert evidence["required_qucsator_version"] == QUCSATOR_VERSION
    assert evidence["source_pin"] == QUCS_COMMIT
    assert evidence["appimage_sha256"] == QUCS_APPIMAGE_SHA256


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_qucs_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = QucsAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_qucs_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="qucs", readiness_level=2, reason="no dir"
    )
    result = QucsAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact RC transfer-function reference (C5, no qucsator needed) -----------


def test_exact_reference_matches_first_principles_values() -> None:
    assert exact_fc_hz() == pytest.approx(1.0 / (2 * math.pi * 1000.0 * 10e-9))
    assert FC_HZ == pytest.approx(15915.494309189537, rel=1e-15)
    assert exact_transfer(0.0) == pytest.approx(1.0)
    assert exact_transfer_at_fc() == pytest.approx(0.5 - 0.5j)
    assert abs(exact_transfer_at_fc()) == pytest.approx(1.0 / math.sqrt(2))
    assert default_input().qucs_commit == QUCS_COMMIT
    assert default_input().fc_hz == FC_HZ
    assert default_input().npoints == NPOINTS
    assert default_input().r_ohm == 1000.0
    assert default_input().c_f == 10e-9
    # Independent re-derivation: H(f) = 1/(1 + j*2*pi*f*R*C) from R, C alone.
    f = 1000.0
    h = 1.0 / complex(1.0, 2.0 * math.pi * f * 1000.0 * 10e-9)
    assert exact_transfer(f) == pytest.approx(h)
    assert abs(h) == pytest.approx(0.998031904503645, rel=1e-12)
    # At the corner frequency the reactances balance: |H| = 1/sqrt(2).
    assert abs(exact_transfer(FC_HZ)) == pytest.approx(1.0 / math.sqrt(2), rel=1e-12)


def test_qucs_netlist_text_follows_tutorial() -> None:
    text = qucs_netlist_text()
    assert 'Vac:V1 in gnd U="1 V" f="1 kHz"' in text
    assert 'R:R1 out in R="1 kOhm"' in text
    assert 'C:C1 out gnd C="10 nF"' in text
    assert '.AC:AC1 Type="log" Start="1 kHz" Stop="1 MHz" Points="101"' in text
    assert "qucs.sourceforge.net/docs/tutorial/textmode.pdf" in text


def test_qucs_netlist_text_matches_retained_evidence_input() -> None:
    assert RETAINED_NETLIST.read_text(encoding="utf-8") == qucs_netlist_text()


def test_retained_input_parses_as_default_input() -> None:
    assert QucsInput.model_validate_json(
        RETAINED_INPUT.read_bytes()
    ) == default_input()


# --- Strict dataset parser (C4, no qucsator needed) --------------------------


def test_complex_token_parser_reads_qucs_grammar() -> None:
    assert parse_qucs_complex("+9.96067682407172583225e-01-j6.25847782705716837448e-02") == (
        pytest.approx(complex(0.9960676824071726, -0.06258477827057168))
    )
    assert parse_qucs_complex("+1.00000000000000000000e+00") == pytest.approx(1.0)
    assert parse_qucs_complex("-3.932317592827365e-06-j6.258477827057168e-05") == (
        pytest.approx(complex(-3.932317592827365e-06, -6.258477827057168e-05))
    )
    with pytest.raises(ValueError, match="not numeric"):
        parse_qucs_complex("abc")
    with pytest.raises(ValueError, match="not numeric"):
        # Python complex() suffix grammar is not the Qucs infix grammar.
        parse_qucs_complex("1+2j")


def test_parser_reads_valid_dataset(tmp_path: Path) -> None:
    dataset = parse_qucs_dataset(_dataset_path(_dataset_text(), tmp_path))
    assert dataset.dataset_version == "1.0.8"
    assert len(dataset.frequencies) == NPOINTS
    assert dataset.frequencies[0] == pytest.approx(1000.0, rel=1e-12)
    assert dataset.frequencies[-1] == pytest.approx(1e6, rel=1e-12)
    assert dataset.out_v[0] == pytest.approx(exact_transfer(1000.0))
    errors = transfer_errors(dataset)
    assert errors["max_complex_err"] <= GATE_MAX_COMPLEX_ERR
    assert errors["max_mag_err"] <= GATE_MAX_MAG_ERR
    assert errors["max_phase_err_deg"] <= GATE_MAX_PHASE_ERR_DEG
    assert errors["max_source_err"] <= GATE_MAX_SOURCE_ERR
    assert errors["max_kcl_err_a"] <= GATE_MAX_KCL_ERR_A
    assert fc_grid_index(dataset) == 40
    point = check_point(dataset, fc_grid_index(dataset))
    assert point.h_sim_mag == pytest.approx(0.7085869683561588, rel=1e-12)


def _dataset_path(text: str, tmp_path: Path) -> Path:
    path = tmp_path / "qucs_probe.dat"
    path.write_text(text, encoding="utf-8")
    return path


def test_parser_rejects_wrong_header(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unexpected Qucs dataset header"):
        parse_qucs_dataset(_dataset_path(_dataset_text(header="<Qucs Dataset 9.9>"), tmp_path))


def test_parser_rejects_wrong_count(tmp_path: Path) -> None:
    freqs = [1000.0 * 10 ** (3.0 * i / 99.0) for i in range(100)]
    with pytest.raises(ValueError, match="expected 101"):
        parse_qucs_dataset(_dataset_path(_dataset_text(frequencies=freqs), tmp_path))


def test_parser_rejects_bad_token(tmp_path: Path) -> None:
    text = _dataset_text()
    text = text.replace("+1.00000000000000000000e+00", "abc", 1)
    with pytest.raises(ValueError, match="not numeric"):
        parse_qucs_dataset(_dataset_path(text, tmp_path))


def test_parser_rejects_off_grid_frequency(tmp_path: Path) -> None:
    freqs = [1000.0 * 10 ** (3.0 * i / 100.0) for i in range(NPOINTS)]
    freqs[50] *= 1.01
    with pytest.raises(ValueError, match="off the log sweep"):
        parse_qucs_dataset(_dataset_path(_dataset_text(frequencies=freqs), tmp_path))


def test_parser_rejects_missing_dep(tmp_path: Path) -> None:
    text = _dataset_text()
    start = text.index("<dep V1.i acfrequency>")
    end = text.index("</dep>", start) + len("</dep>\n")
    text = text[:start] + text[end:]
    with pytest.raises(ValueError, match="has no dep V1.i"):
        parse_qucs_dataset(_dataset_path(text, tmp_path))


def test_parser_reads_retained_dataset() -> None:
    dataset = parse_qucs_dataset(RETAINED_DATASET)
    assert len(dataset.frequencies) == NPOINTS
    assert dataset.frequencies[0] == 1000.0
    assert dataset.frequencies[-1] == pytest.approx(1e6, rel=1e-12)
    assert fc_grid_index(dataset) == 40
    errors = transfer_errors(dataset)
    assert errors["max_complex_err"] == pytest.approx(
        1.5700924586837752e-16, rel=1e-6
    )
    assert errors["max_mag_err"] == pytest.approx(1.1102230246251565e-16, rel=1e-6)
    assert errors["max_phase_err_deg"] == pytest.approx(
        1.4210854715202004e-14, rel=1e-6
    )
    assert errors["max_source_err"] == 0.0
    assert errors["max_kcl_err_a"] == pytest.approx(
        2.168404344971009e-19, rel=1e-6
    )


# --- Stub-qucsator execution path (C4, deterministic, no real Qucs-S) --------


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub qucsator is a POSIX script; on Windows Qucs-S runs via the installer",
)
def test_stub_qucs_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_qucs_discovery(tmp_path, monkeypatch)
    stub = _write_stub_qucsator(tmp_path / "qucsator")
    monkeypatch.setenv(QUCS_ENV_VAR, str(stub))
    assert qucs_available() is True
    adapter = QucsAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["max_complex_err"] == pytest.approx(
        5e-13, rel=1e-2
    )
    assert result.extracted_quantities["h_fc_mag"] == pytest.approx(
        0.7085869683561588, rel=1e-9
    )
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.max_complex_err == pytest.approx(5e-13, rel=1e-2)
    assert assessment.return_code == 0
    assert assessment.solver_success is True


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub qucsator is a POSIX script; on Windows Qucs-S runs via the installer",
)
def test_stub_qucs_failing_run_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_qucs_discovery(tmp_path, monkeypatch)
    stub = _write_stub_qucsator(tmp_path / "qucsator", failing=True)
    monkeypatch.setenv(QUCS_ENV_VAR, str(stub))
    adapter = QucsAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "return code 3" in result.reason
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = QucsAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.max_complex_err <= GATE_MAX_COMPLEX_ERR
    assert assessment.max_mag_err <= GATE_MAX_MAG_ERR
    assert assessment.max_phase_err_deg <= GATE_MAX_PHASE_ERR_DEG
    assert assessment.max_source_err <= GATE_MAX_SOURCE_ERR
    assert assessment.max_kcl_err_a <= GATE_MAX_KCL_ERR_A
    assert assessment.max_complex_err == pytest.approx(
        1.5700924586837752e-16, rel=1e-6
    )
    assert assessment.h_fc_mag == pytest.approx(0.7085869683561588, rel=1e-12)
    assert assessment.h_fc_exact_mag == pytest.approx(0.7085869683561586, rel=1e-12)


def test_parse_retained_dataset_matches_run_record() -> None:
    dataset = parse_qucs_dataset(RETAINED_DATASET)
    errors = transfer_errors(dataset)
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert errors["max_complex_err"] == pytest.approx(
        record["results"]["max_complex_err"], rel=1e-12
    )
    assert errors["max_mag_err"] == pytest.approx(
        record["results"]["max_mag_err"], rel=1e-12
    )
    assert errors["max_phase_err_deg"] == pytest.approx(
        record["results"]["max_phase_err_deg"], rel=1e-12
    )
    assert errors["max_source_err"] == pytest.approx(
        record["results"]["max_source_err"], rel=1e-12
    )
    assert errors["max_kcl_err_a"] == pytest.approx(
        record["results"]["max_kcl_err_a"], rel=1e-12
    )


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["max_complex_err"] = 0.5
    record["all_gates_pass"] = True
    assessment = assess_qucs_run(record)
    assert assessment.all_gates_pass is False


# --- Live test (real qucsator; opt-in only) ----------------------------------


def test_live_qucs_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the adapter against the real pinned qucsator 1.0.8, when present.

    Runs only with TEXTLAYOUT_QUCS_LIVE=1; skips (never fails) when
    the binary is absent.
    """

    if os.environ.get("TEXTLAYOUT_QUCS_LIVE") != "1":
        pytest.skip("live Qucs-S test needs TEXTLAYOUT_QUCS_LIVE=1")
    if not qucs_available():
        pytest.skip("pinned qucsator 1.0.8 binary not discovered")
    adapter = QucsAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["max_complex_err"] == pytest.approx(
        1.5700924586837752e-16, rel=1e-6
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
