"""NanoVNA-Saver typed adapter: absent-tool honesty, sweep execution, reference.

The deterministic tests run without NanoVNA-Saver installed: they exercise
the missing-install path, the strict run-record assessment, the adapter's
run path behind a stub venv ``python`` that writes canned Saver-dialect
.s1p/.s2p sweeps derived from the analytic series-RLC model, the dialect
validator, the resonator extraction, and the probe spec. The stub is a
POSIX script, so the stub-execution tests skip on Windows. The live test
runs the adapter against the real pinned NanoVNA-Saver 0.7.3 isolated
install; it runs only with TEXTLAYOUT_NANOVNA_SAVER_LIVE=1 and skips
(never fails) when the install is absent.
"""

from __future__ import annotations

import json
import math
import os
import shutil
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
from textlayout.interchange.touchstone import parse_touchstone, read_touchstone
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers import nanovna_saver_adapter
from textlayout.solvers.nanovna_saver_adapter import (
    F0_HZ,
    GATE_MAX_REL_F0_ERROR,
    GATE_MAX_REL_Q_ERROR,
    NANOVNA_SAVER_ENV_VAR,
    NANOVNA_SAVER_MAIN_COMMIT,
    NANOVNA_SAVER_TAG_COMMIT,
    NANOVNA_SAVER_VERSION,
    NANOVNA_SAVER_WHEEL_SHA256,
    POINT_COUNT,
    Q_TRUE,
    R_OHM,
    Z0_OHM,
    NanovnaSaverAdapter,
    NanovnaSaverInput,
    assess_nanovna_saver_run,
    default_input,
    discover_nanovna_saver,
    extract_resonator,
    extract_two_port_cross_check,
    nanovna_saver_available,
    nanovna_saver_python,
    nanovna_saver_version,
    series_rlc_l_c,
    validate_saver_dialect,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_DIR = ROOT / "docs/progress/evidence/2026-12-10-124417"
RETAINED_RUN = RETAINED_DIR / "nanovna_saver_run.json"
RETAINED_S1P = RETAINED_DIR / "resonator.s1p"
RETAINED_S2P = RETAINED_DIR / "resonator.s2p"


def _model_s11(freq_hz: float, q: float = Q_TRUE) -> complex:
    """Series-RLC shunt S11 at one frequency (stdlib first principles)."""

    inductance_h, capacitance_f = series_rlc_l_c(F0_HZ, q, R_OHM)
    omega = 2.0 * math.pi * freq_hz
    impedance = complex(R_OHM, omega * inductance_h - 1.0 / (omega * capacitance_f))
    return (impedance - Z0_OHM) / (impedance + Z0_OHM)


def _model_s21(freq_hz: float, q: float = Q_TRUE) -> complex:
    """Series-RLC shunt S21 at one frequency (stdlib first principles)."""

    inductance_h, capacitance_f = series_rlc_l_c(F0_HZ, q, R_OHM)
    omega = 2.0 * math.pi * freq_hz
    admittance = 1.0 / complex(
        R_OHM, omega * inductance_h - 1.0 / (omega * capacitance_f)
    )
    return 2.0 / (2.0 + admittance * Z0_OHM)


def _saver_s1p_text() -> str:
    """A Saver-dialect .s1p for the canonical model (401 points)."""

    lines = ["# HZ S RI R 50"]
    for index in range(POINT_COUNT):
        freq = 4_500_000_000 + index * 2_500_000
        value = _model_s11(float(freq))
        lines.append(f"{freq} {value.real!r} {value.imag!r}")
    return "\n".join(lines) + "\n"


def _model_s11_two_port(freq_hz: float, q: float = Q_TRUE) -> complex:
    """Inline-shunt two-port S11: -Y*Z0/(2 + Y*Z0) — a peak, not a dip.

    Port 2 terminates in Z0, so the DUT sees Z0 in parallel; at resonance
    this is -1/3, not 0. Pairing the one-port S11 with the two-port S21
    would describe no real circuit (Codex review, PR #140, P2).
    """

    inductance_h, capacitance_f = series_rlc_l_c(F0_HZ, q, R_OHM)
    omega = 2.0 * math.pi * freq_hz
    admittance = 1.0 / complex(
        R_OHM, omega * inductance_h - 1.0 / (omega * capacitance_f)
    )
    return -admittance * Z0_OHM / (2.0 + admittance * Z0_OHM)


def _saver_s2p_text() -> str:
    """A Saver-dialect .s2p for the canonical model (S12/S22 zero)."""

    lines = ["# HZ S RI R 50"]
    for index in range(POINT_COUNT):
        freq = 4_500_000_000 + index * 2_500_000
        s11 = _model_s11_two_port(float(freq))
        s21 = _model_s21(float(freq))
        lines.append(
            f"{freq} {s11.real!r} {s11.imag!r} {s21.real!r} {s21.imag!r} "
            "0.0 0.0 0.0 0.0"
        )
    return "\n".join(lines) + "\n"


def _neutralize_nanovna_saver_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Remove every ambient NanoVNA-Saver discovery surface for hermetic tests.

    NanoVNA-Saver is discovered from ``TEXTLAYOUT_NANOVNA_SAVER``, the
    ``nanovna-saver-smoke`` launcher on ``PATH``/``.tools``/
    ``$HOME/.cache/textlayout-*``, and the in-process ``NanoVNASaver``
    import fallback. All are neutralized here; the hermetic tests below
    must not depend on a NanoVNA-Saver install that happens to be present
    on the machine running the suite.
    """

    monkeypatch.delenv(NANOVNA_SAVER_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path))
    # ``_locate_nanovna_saver`` also consults $HOME/.cache/textlayout-*;
    # point HOME at the empty tmp dir so a real install on the test
    # machine cannot leak into the hermetic tests (USERPROFILE covers
    # Windows).
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(
        nanovna_saver_adapter, "_current_interpreter_has_nanovna_saver", lambda: False
    )


def _write_stub_install(
    tmp_path: Path, *, failing: bool = False, truth_q: float | None = None
) -> Path:
    """Write a stub isolated NanoVNA-Saver install under ``tmp_path/prefix``.

    Layout mirrors the real install: ``prefix/venv/bin/python`` (a script
    that answers the ``importlib.metadata`` version probe with ``0.7.3``
    and, when invoked on the driver, writes canned Saver-dialect
    ``resonator.s1p``/``resonator.s2p`` sweeps for the canonical
    series-RLC model plus ``nanovna_saver_run.json``) and
    ``prefix/bin/nanovna-saver-smoke``. Returns the prefix path; point
    ``TEXTLAYOUT_NANOVNA_SAVER`` at it. ``truth_q`` overrides the Q
    recorded in the run record's truth (default: the canonical value);
    use it to drive invalid-truth paths through ``execute()``.
    """

    prefix = tmp_path / "prefix"
    venv_bin = prefix / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    (prefix / "bin").mkdir()
    recorded_q = Q_TRUE if truth_q is None else truth_q
    script = (
        # Use the running interpreter as the shebang: the hermetic tests
        # neutralize PATH (so no real NanoVNA-Saver can leak in), and
        # ``#!/usr/bin/env python3`` cannot resolve python3 under that
        # PATH.
        f"#!{sys.executable}\n"
        '"""Stub NanoVNA-Saver venv python for adapter tests (never a real solve)."""\n'
        "import json\n"
        "import math\n"
        "import sys\n"
        "\n"
        f"F0 = {F0_HZ!r}\n"
        f"Q = {Q_TRUE!r}\n"
        f"RECORDED_Q = {recorded_q!r}\n"
        f"R = {R_OHM!r}\n"
        f"Z0 = {Z0_OHM!r}\n"
        "L = Q * R / (2.0 * math.pi * F0)\n"
        "C = 1.0 / ((2.0 * math.pi * F0) ** 2 * L)\n"
        "\n"
        "\n"
        "def _s(freq):\n"
        "    w = 2.0 * math.pi * freq\n"
        "    y = 1.0 / complex(R, w * L - 1.0 / (w * C))\n"
        "    g11_1port = (1.0 - y * Z0) / (1.0 + y * Z0)\n"
        "    g11_2port = -y * Z0 / (2.0 + y * Z0)\n"
        "    g21 = 2.0 / (2.0 + y * Z0)\n"
        "    return g11_1port, g11_2port, g21\n"
        "\n"
        "\n"
        "def _write_sweeps():\n"
        "    s1p = ['# HZ S RI R 50']\n"
        "    s2p = ['# HZ S RI R 50']\n"
        "    for index in range(401):\n"
        "        freq = 4500000000 + index * 2500000\n"
        "        g11_1port, g11_2port, g21 = _s(float(freq))\n"
        "        s1p.append(f'{freq} {g11_1port.real!r} {g11_1port.imag!r}')\n"
        "        s2p.append(\n"
        "            f'{freq} {g11_2port.real!r} {g11_2port.imag!r} {g21.real!r} {g21.imag!r} '\n"
        "            '0.0 0.0 0.0 0.0'\n"
        "        )\n"
        "    with open('resonator.s1p', 'w', encoding='utf-8') as handle:\n"
        "        handle.write('\\n'.join(s1p) + '\\n')\n"
        "    with open('resonator.s2p', 'w', encoding='utf-8') as handle:\n"
        "        handle.write('\\n'.join(s2p) + '\\n')\n"
        "    record = {\n"
        "        'schema': 'textlayout.nanovna-saver-run.v1',"
        "        'engine': 'stub nanovna-saver',"
        f"        'nanovna_saver_version': '{NANOVNA_SAVER_VERSION}',"
        "        'truth': {"
        "            'f0_hz': F0,"
        "            'q_true': RECORDED_Q,"
        "            'r_ohm': R,"
        "            'z0_ohm': Z0,"
        "            'inductance_h': L,"
        "            'capacitance_f': C,"
        "            'freq_start_hz': 4500000000,"
        "            'freq_stop_hz': 5500000000,"
        "            'point_count': 401,"
        "        },"
        "        'results': {"
        "            's1p_file': 'resonator.s1p',"
        "            's2p_file': 'resonator.s2p',"
        "            's1p_header': '# HZ S RI R 50',"
        "            's2p_header': '# HZ S RI R 50',"
        "            'point_count': 401,"
        "            'return_code': 0,"
        "            'solver_success': True,"
        "            'runtime_seconds': 0.02,"
        "        },"
        "        'gates': {'max_rel_f0_error': 0.005, 'max_rel_q_error': 0.05},"
        "    }\n"
        "    with open('nanovna_saver_run.json', 'w', encoding='utf-8') as handle:\n"
        "        json.dump(record, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "\n"
        "\n"
        "if __name__ == '__main__':\n"
        "    args = sys.argv[1:]\n"
        "    if args and args[0] == '-c':\n"
        f"        print('{NANOVNA_SAVER_VERSION}')\n"
        "        raise SystemExit(0)\n"
        f"    if {failing!r}:\n"
        "        print('stub nanovna-saver: simulated failure', file=sys.stderr)\n"
        "        raise SystemExit(3)\n"
        "    _write_sweeps()\n"
        "    print(f'nanovna-saver sweep: f0 = {F0:.6e} Hz, Q = {Q}, 401 points')\n"
        "    raise SystemExit(0)\n"
    )
    stub_python = venv_bin / "python"
    stub_python.write_text(script, encoding="utf-8")
    stub_python.chmod(stub_python.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    launcher = prefix / "bin" / "nanovna-saver-smoke"
    launcher.write_text(
        "#!/bin/sh\n"
        f"exec {stub_python} -c "
        "\"import importlib.metadata; "
        "print(importlib.metadata.version('NanoVNASaver'))\"\n",
        encoding="utf-8",
    )
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return prefix


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``NanovnaSaverAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="NanovnaSaverProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def _assert_launcher_path(path: str) -> None:
    """Assert ``path`` is a NanoVNA-Saver probe launcher on either platform.

    POSIX installs use ``$PREFIX/bin/nanovna-saver-smoke``; a Windows
    install uses ``$PREFIX\\Scripts\\nanovna-saver-smoke.exe``. The stub
    test also produces the POSIX layout with Windows separators on a
    Windows runner, so separators are normalized before the suffix
    check. A bare ``endswith("bin/nanovna-saver-smoke")`` fails both
    Windows forms.
    """

    normalized = path.replace("\\", "/")
    assert normalized.endswith(
        ("bin/nanovna-saver-smoke", "Scripts/nanovna-saver-smoke.exe")
    ), f"expected a nanovna-saver-smoke launcher path, got {path!r}"


@pytest.mark.parametrize(
    "path",
    [
        "/home/runner/prefix/bin/nanovna-saver-smoke",
        r"C:\Users\runner\prefix\bin\nanovna-saver-smoke",
        r"C:\Users\runner\.cache\textlayout-nanovna-saver\Scripts\nanovna-saver-smoke.exe",
    ],
)
def test_launcher_path_accepts_both_platform_layouts(path: str) -> None:
    _assert_launcher_path(path)


def test_launcher_path_rejects_other_executables() -> None:
    with pytest.raises(AssertionError):
        _assert_launcher_path("/home/runner/prefix/bin/other-tool")


def test_probe_spec_for_nanovna_saver_is_a_module_plus_launcher_probe() -> None:
    spec = load_probe_specs()[26]
    assert spec.modules == ("NanoVNASaver",)
    assert spec.executables == ("NanoVNASaver", "nanovna-saver-smoke")
    assert spec.env_var == NANOVNA_SAVER_ENV_VAR
    assert spec.kind == "python+executable"
    assert spec.note is not None and "PySide6" in spec.note


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_nanovna_saver_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 26)
    probe = probe_target(target, load_probe_specs()[26], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "python+executable"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_stub_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_nanovna_saver_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    # The doctor probe resolves TEXTLAYOUT_NANOVNA_SAVER as a file or PATH
    # name (pre-existing inventory behaviour), so point it at the
    # launcher; the adapter itself also accepts the prefix directory.
    monkeypatch.setenv(NANOVNA_SAVER_ENV_VAR, str(prefix / "bin" / "nanovna-saver-smoke"))
    target = next(t for t in load_targets() if t.id == 26)
    probe = probe_target(target, load_probe_specs()[26], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None
    _assert_launcher_path(probe.path)


def test_probe_found_after_real_install() -> None:
    """With the pinned install present the doctor reports FOUND."""

    if not nanovna_saver_available():
        pytest.skip("pinned NanoVNA-Saver 0.7.3 install not present")
    target = next(t for t in load_targets() if t.id == 26)
    probe = probe_target(target, load_probe_specs()[26])
    assert probe.status == FOUND
    assert probe.path is not None


# --- Adapter shape and absent-install honesty (C1) ---------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = NanovnaSaverAdapter()
    assert adapter.name == "nanovna-saver"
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


def test_repo_code_never_imports_nanovna_saver() -> None:
    """The adapter must never ``import NanoVNASaver``: the package
    ``__init__`` pulls the PySide6 Qt GUI (which cannot even be imported
    on this headless machine). Only the generated driver, running under
    the isolated venv python, touches the upstream package."""

    assert "NanoVNASaver" not in sys.modules
    adapter_path = Path(nanovna_saver_adapter.__file__)
    for line in adapter_path.read_text(encoding="utf-8").splitlines():
        assert not line.startswith(("import NanoVNASaver", "from NanoVNASaver")), (
            f"repo code must not import NanoVNASaver: {line!r}"
        )


def test_absent_install_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_nanovna_saver_discovery(tmp_path, monkeypatch)
    assert discover_nanovna_saver() is None
    assert nanovna_saver_python() is None
    assert nanovna_saver_version() is None
    assert nanovna_saver_available() is False
    adapter = NanovnaSaverAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "nanovna-saver"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "nanovna_saver_smoke_input.json").is_file()
    assert (tmp_path / "probe-run" / "run_nanovna_saver_sweep.py").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_nanovna_saver_version"] == NANOVNA_SAVER_VERSION
    assert evidence["source_pin"] == NANOVNA_SAVER_TAG_COMMIT
    assert evidence["wheel_sha256"] == NANOVNA_SAVER_WHEEL_SHA256


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_nanovna_saver_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = NanovnaSaverAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_nanovna_saver_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="nanovna-saver", readiness_level=2, reason="no dir"
    )
    result = NanovnaSaverAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Analytic reference and input sanity (C5, no install needed) -------------


def test_series_rlc_l_c_matches_first_principles_values() -> None:
    inductance_h, capacitance_f = series_rlc_l_c(F0_HZ, Q_TRUE, R_OHM)
    assert inductance_h == pytest.approx(1.5915494309189535e-07, rel=1e-12)
    assert capacitance_f == pytest.approx(6.366197723675813e-15, rel=1e-12)
    # omega0 * L = Q * R and omega0**2 * L * C = 1 by construction.
    omega0 = 2.0 * math.pi * F0_HZ
    assert omega0 * inductance_h == pytest.approx(Q_TRUE * R_OHM, rel=1e-12)
    assert omega0**2 * inductance_h * capacitance_f == pytest.approx(1.0, rel=1e-12)


def test_default_input_is_the_predeclared_resonator_case() -> None:
    inputs = default_input()
    assert inputs.f0_hz == F0_HZ == 5.0e9
    assert inputs.q_true == Q_TRUE == 100.0
    assert inputs.r_ohm == R_OHM == 50.0
    assert inputs.z0_ohm == Z0_OHM == 50.0
    assert inputs.freq_start_hz == 4_500_000_000
    assert inputs.freq_stop_hz == 5_500_000_000
    assert inputs.point_count == POINT_COUNT == 401
    assert inputs.nanovna_saver_version == NANOVNA_SAVER_VERSION
    assert inputs.nanovna_saver_main_commit == NANOVNA_SAVER_MAIN_COMMIT
    assert inputs.nanovna_saver_tag_commit == NANOVNA_SAVER_TAG_COMMIT


def test_input_rejects_inconsistent_inductance() -> None:
    payload = default_input().model_dump()
    payload["inductance_h"] *= 2.0
    with pytest.raises(ValueError, match="inductance_h is inconsistent"):
        NanovnaSaverInput.model_validate(payload)


def test_driver_source_is_self_contained() -> None:
    from textlayout.solvers.nanovna_saver_adapter import _driver_source

    source = _driver_source()
    assert "Touchstone" in source
    assert "save(1)" in source
    assert "save(4)" in source
    assert "resonator.s1p" in source
    assert "resonator.s2p" in source
    assert "import textlayout" not in source
    assert "from textlayout" not in source
    assert "nanovna_saver_run.json" in source
    # The driver loads the upstream module without the Qt package init.
    assert "find_spec" in source
    assert "__init__" in source


# --- Extraction and dialect validation (no install needed) -------------------


def test_extraction_recovers_known_f0_and_q() -> None:
    network = parse_touchstone(_saver_s1p_text(), port_count=1)
    extraction = extract_resonator(network)
    assert extraction.f0_hz == F0_HZ
    assert extraction.q == pytest.approx(Q_TRUE, rel=1e-6)
    assert extraction.r_ohm == pytest.approx(R_OHM, rel=1e-9)
    assert extraction.s21_notch_f0_hz is None


def test_two_port_cross_check_reports_notch_and_peak_at_f0() -> None:
    network = parse_touchstone(_saver_s2p_text(), port_count=2)
    cross_check = extract_two_port_cross_check(network)
    assert cross_check.s21_notch_f0_hz == F0_HZ
    assert cross_check.s11_peak_f0_hz == F0_HZ


def test_two_port_cross_check_rejects_one_port() -> None:
    network = parse_touchstone(_saver_s1p_text(), port_count=1)
    with pytest.raises(ValueError, match="2-port network"):
        extract_two_port_cross_check(network)


def test_extraction_rejects_two_port_s11_peak() -> None:
    """The inline-shunt two-port S11 peaks at resonance instead of
    dipping, so the dip extraction does not apply to the .s2p sweep."""

    network = parse_touchstone(_saver_s2p_text(), port_count=2)
    with pytest.raises(ValueError, match="sweep edge"):
        extract_resonator(network)


def test_dialect_accepts_saver_files() -> None:
    s1p_text = _saver_s1p_text()
    assert validate_saver_dialect(s1p_text, parse_touchstone(s1p_text, port_count=1)).valid
    s2p_text = _saver_s2p_text()
    assert validate_saver_dialect(s2p_text, parse_touchstone(s2p_text, port_count=2)).valid


def test_dialect_rejects_ma_format() -> None:
    """MA/DB files are accepted by the reader but rejected by the dialect
    validator: Saver writes RI only."""

    text = _saver_s1p_text().replace("# HZ S RI R 50", "# HZ S MA R 50", 1)
    network = parse_touchstone(text, port_count=1)
    dialect = validate_saver_dialect(text, network)
    assert dialect.option_line_ok is False
    assert dialect.valid is False


def test_dialect_rejects_nonzero_s12_s22() -> None:
    """A .s2p claiming Saver origin with non-zero S12/S22 is inconsistent
    with its claimed provenance (a NanoVNA has no port-2 source)."""

    lines = _saver_s2p_text().splitlines()
    lines[1] = lines[1].replace("0.0 0.0 0.0 0.0", "0.1 0.0 0.0 0.0", 1)
    text = "\n".join(lines) + "\n"
    network = parse_touchstone(text, port_count=2)
    dialect = validate_saver_dialect(text, network)
    assert dialect.s12_zero is False
    assert dialect.s22_zero is True
    assert dialect.valid is False


def test_extraction_rejects_dip_at_sweep_edge() -> None:
    # Truncate the sweep so the dip sits at the last sample.
    lines = _saver_s1p_text().splitlines()
    truncated = "\n".join(lines[:201]) + "\n"
    network = parse_touchstone(truncated, port_count=1)
    with pytest.raises(ValueError, match="sweep edge"):
        extract_resonator(network)


# --- Stub-install execution path (C4, deterministic, no real install) ---------


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub NanoVNA-Saver venv python is a POSIX script",
)
def test_stub_nanovna_saver_execute_path_passes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_nanovna_saver_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(NANOVNA_SAVER_ENV_VAR, str(prefix))
    assert nanovna_saver_available() is True
    assert nanovna_saver_version() == NANOVNA_SAVER_VERSION
    adapter = NanovnaSaverAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["f0_hz"] == F0_HZ
    assert result.extracted_quantities["q"] == pytest.approx(Q_TRUE, rel=1e-6)
    assert result.extracted_quantities["q_rel_error"] == pytest.approx(6.09e-9, rel=1e-2)
    assert result.extracted_quantities["f0_rel_error"] == 0.0
    assert result.extracted_quantities["s21_notch_f0_hz"] == F0_HZ
    assert result.extracted_quantities["s11_peak_f0_hz"] == F0_HZ
    assert result.extracted_quantities["dialect_valid"] is True
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert result.extracted_quantities["f0_comparison"]["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    quantity_evidence = evidence["quantity_evidence"]
    assert quantity_evidence is not None
    assert quantity_evidence["status"] == "PHYSICS_VERIFIED"
    assert quantity_evidence["extracted_value"] == pytest.approx(Q_TRUE, rel=1e-6)
    assert quantity_evidence["error_percent"] == pytest.approx(6.09e-7, rel=1e-2)
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.f0_hz == F0_HZ
    assert assessment.q == pytest.approx(Q_TRUE, rel=1e-6)
    assert assessment.s21_notch_f0_hz == F0_HZ
    assert assessment.s11_peak_f0_hz == F0_HZ
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    assert assessment.dialect_valid is True


def test_verify_rejects_fabricated_pass_without_backing_evidence() -> None:
    """An executed result carrying all_gates_pass=True but no extracted
    Q/f0, no target comparisons, and no retained solver outputs must not
    verify -- the shared evidence contract is the only place
    PHYSICS_VERIFIED can be minted."""

    adapter = NanovnaSaverAdapter()
    fabricated = SimulationResult(
        status="executed",
        solver="nanovna-saver",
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
    f0/Q are still not verifiable when the solver outputs they cite do
    not exist on disk."""

    adapter = NanovnaSaverAdapter()
    fabricated = SimulationResult(
        status="executed",
        solver="nanovna-saver",
        readiness_level=4,
        reason="fabricated pass with comparisons",
        extracted_quantities={
            "all_gates_pass": True,
            "f0_hz": F0_HZ,
            "q": Q_TRUE,
            "f0_rel_error": 0.0,
            "q_rel_error": 0.0,
            "f0_comparison": target_comparison(
                F0_HZ, F0_HZ, GATE_MAX_REL_F0_ERROR * 100.0, "series-RLC f0"
            ),
        },
        target_comparison=target_comparison(
            Q_TRUE, Q_TRUE, GATE_MAX_REL_Q_ERROR * 100.0, "series-RLC Q"
        ),
        artifacts={"run": str(tmp_path / "missing-nanovna_saver_run.json")},
    )
    assert fabricated.physics_verified is True
    assert adapter.verify(fabricated) is False
    assert adapter.to_evidence(fabricated)["status"] == "SIMULATION_INVALID"


def test_verify_rejects_pass_with_f0_out_of_tolerance() -> None:
    """The f0 comparison is a second, independent gate: a Q pass with an
    f0 miss must not verify."""

    adapter = NanovnaSaverAdapter()
    fabricated = SimulationResult(
        status="executed",
        solver="nanovna-saver",
        readiness_level=4,
        reason="fabricated pass with f0 miss",
        extracted_quantities={
            "all_gates_pass": True,
            "f0_hz": F0_HZ * 1.02,
            "q": Q_TRUE,
            "f0_rel_error": 0.02,
            "q_rel_error": 0.0,
            "f0_comparison": target_comparison(
                F0_HZ * 1.02, F0_HZ, GATE_MAX_REL_F0_ERROR * 100.0, "series-RLC f0"
            ),
        },
        target_comparison=target_comparison(
            Q_TRUE, Q_TRUE, GATE_MAX_REL_Q_ERROR * 100.0, "series-RLC Q"
        ),
    )
    assert adapter.verify(fabricated) is False


def test_verify_recomputes_f0_gate_instead_of_trusting_the_flag() -> None:
    """Codex review (PR #140, P2): a result whose stored f0_comparison
    flag says within_tolerance but whose extracted f0_hz is 1 Hz (or
    absent) must not verify — the f0 gate is recomputed from f0_hz."""

    adapter = NanovnaSaverAdapter()
    for bad_f0 in (1.0, None):
        fabricated = SimulationResult(
            status="executed",
            solver="nanovna-saver",
            readiness_level=4,
            reason="fabricated pass with lying f0 flag",
            extracted_quantities={
                "all_gates_pass": True,
                "f0_hz": bad_f0,
                "q": Q_TRUE,
                "f0_rel_error": 0.0,
                "q_rel_error": 0.0,
                "f0_comparison": target_comparison(
                    F0_HZ, F0_HZ, GATE_MAX_REL_F0_ERROR * 100.0, "series-RLC f0"
                ),
            },
            target_comparison=target_comparison(
                Q_TRUE, Q_TRUE, GATE_MAX_REL_Q_ERROR * 100.0, "series-RLC Q"
            ),
        )
        assert adapter.verify(fabricated) is False


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub NanoVNA-Saver venv python is a POSIX script",
)
def test_stub_nanovna_saver_failing_run_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_nanovna_saver_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path, failing=True)
    monkeypatch.setenv(NANOVNA_SAVER_ENV_VAR, str(prefix))
    adapter = NanovnaSaverAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "return code 3" in result.reason
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub NanoVNA-Saver venv python is a POSIX script",
)
def test_stub_nanovna_saver_tampered_truth_fails_gate_not_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run record whose truth Q was altered must come back as an
    executed result with the gate failed, not raise out of execute()."""

    _neutralize_nanovna_saver_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path, truth_q=90.0)
    monkeypatch.setenv(NANOVNA_SAVER_ENV_VAR, str(prefix))
    adapter = NanovnaSaverAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) ------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = NanovnaSaverAdapter().parse(RETAINED_DIR)
    assert assessment.all_gates_pass is True
    assert assessment.f0_hz == F0_HZ
    assert assessment.f0_rel_error == 0.0
    assert assessment.q == pytest.approx(Q_TRUE, rel=1e-6)
    assert assessment.q_rel_error == pytest.approx(6.09e-9, rel=1e-2)
    assert assessment.s21_notch_f0_hz == F0_HZ
    assert assessment.s11_peak_f0_hz == F0_HZ
    assert assessment.dialect_valid is True
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def _copy_retained_run(tmp_path: Path) -> Path:
    """Copy the retained run record + sweeps into a scratch dir for tampering."""

    for name in ("nanovna_saver_run.json", "resonator.s1p", "resonator.s2p"):
        shutil.copy(RETAINED_DIR / name, tmp_path / name)
    return tmp_path


def test_parse_tampered_truth_is_a_mismatch_not_a_pass(tmp_path: Path) -> None:
    directory = _copy_retained_run(tmp_path)
    record = json.loads((directory / "nanovna_saver_run.json").read_text())
    record["truth"]["f0_hz"] *= 1.01
    (directory / "nanovna_saver_run.json").write_text(json.dumps(record), encoding="utf-8")
    assessment = NanovnaSaverAdapter().parse(directory)
    assert assessment.all_gates_pass is False
    # The assessment reports the recomputed error, not the tampered truth.
    assert assessment.f0_rel_error == pytest.approx(0.0099, rel=1e-2)


def test_parse_wrong_resonator_sweep_fails_gate(tmp_path: Path) -> None:
    """A sweep of a different resonator (Q = 50, truth still Q = 100)
    extracts Q ~ 50: the assessment recomputes from the file and the
    gate fails."""

    directory = _copy_retained_run(tmp_path)
    s1p_lines = ["# HZ S RI R 50"]
    s2p_lines = ["# HZ S RI R 50"]
    for index in range(POINT_COUNT):
        freq = 4_500_000_000 + index * 2_500_000
        s11 = _model_s11(float(freq), q=50.0)
        s11_2port = _model_s11_two_port(float(freq), q=50.0)
        s21 = _model_s21(float(freq), q=50.0)
        s1p_lines.append(f"{freq} {s11.real!r} {s11.imag!r}")
        s2p_lines.append(
            f"{freq} {s11_2port.real!r} {s11_2port.imag!r} {s21.real!r} {s21.imag!r} "
            "0.0 0.0 0.0 0.0"
        )
    (directory / "resonator.s1p").write_text("\n".join(s1p_lines) + "\n", encoding="utf-8")
    (directory / "resonator.s2p").write_text("\n".join(s2p_lines) + "\n", encoding="utf-8")
    assessment = NanovnaSaverAdapter().parse(directory)
    assert assessment.all_gates_pass is False
    assert assessment.f0_hz == F0_HZ
    assert assessment.q == pytest.approx(50.0, rel=1e-6)
    assert assessment.q_rel_error == pytest.approx(0.5, rel=1e-6)


def test_parse_nonfinite_s11_is_rejected(tmp_path: Path) -> None:
    directory = _copy_retained_run(tmp_path)
    lines = (directory / "resonator.s1p").read_text().splitlines()
    fields = lines[100].split()
    lines[100] = f"{fields[0]} nan {fields[2]}"
    (directory / "resonator.s1p").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing or invalid"):
        NanovnaSaverAdapter().parse(directory)


def test_parse_nonmonotonic_frequencies_is_rejected(tmp_path: Path) -> None:
    """Upstream _loads would silently re-sort this; our path rejects it."""

    directory = _copy_retained_run(tmp_path)
    lines = (directory / "resonator.s1p").read_text().splitlines()
    lines[100], lines[101] = lines[101], lines[100]
    (directory / "resonator.s1p").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing or invalid"):
        NanovnaSaverAdapter().parse(directory)


def test_parse_wrong_column_count_is_rejected(tmp_path: Path) -> None:
    directory = _copy_retained_run(tmp_path)
    lines = (directory / "resonator.s1p").read_text().splitlines()
    fields = lines[100].split()
    lines[100] = " ".join(fields[:2])
    (directory / "resonator.s1p").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing or invalid"):
        NanovnaSaverAdapter().parse(directory)


def test_parse_nonzero_s12_in_s2p_fails_dialect(tmp_path: Path) -> None:
    directory = _copy_retained_run(tmp_path)
    lines = (directory / "resonator.s2p").read_text().splitlines()
    fields = lines[100].split()
    fields[5] = "0.1"
    lines[100] = " ".join(fields)
    (directory / "resonator.s2p").write_text("\n".join(lines) + "\n", encoding="utf-8")
    assessment = NanovnaSaverAdapter().parse(directory)
    assert assessment.dialect_valid is False
    assert assessment.all_gates_pass is False


def test_parse_truncated_output_raises(tmp_path: Path) -> None:
    truncated = tmp_path / "nanovna_saver_run.json"
    truncated.write_bytes(RETAINED_RUN.read_bytes()[:100])
    with pytest.raises(ValueError):
        NanovnaSaverAdapter().parse(truncated)


def test_parse_missing_sweep_files_raises(tmp_path: Path) -> None:
    (tmp_path / "nanovna_saver_run.json").write_bytes(RETAINED_RUN.read_bytes())
    with pytest.raises(ValueError, match="missing or invalid"):
        NanovnaSaverAdapter().parse(tmp_path)


def test_assess_rejects_nonpositive_truth() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    record["truth"]["q_true"] = 0.0
    with pytest.raises(ValueError, match="Q is not positive finite"):
        assess_nanovna_saver_run(record, RETAINED_S1P, RETAINED_S2P)


def test_read_touchstone_rejects_nonmonotonic_directly() -> None:
    lines = RETAINED_S1P.read_text().splitlines()
    lines[100], lines[101] = lines[101], lines[100]
    with pytest.raises(ValueError, match="strictly increasing"):
        parse_touchstone("\n".join(lines) + "\n", port_count=1)
    # And the retained file itself parses cleanly.
    network = read_touchstone(RETAINED_S1P)
    assert network.port_count == 1
    assert len(network.frequencies_hz) == POINT_COUNT


# --- Live test (real install; opt-in only) ------------------------------------


def test_live_nanovna_saver_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the adapter against the real pinned NanoVNA-Saver 0.7.3, when present.

    Runs only with TEXTLAYOUT_NANOVNA_SAVER_LIVE=1; skips (never fails)
    when the install is absent.
    """

    if os.environ.get("TEXTLAYOUT_NANOVNA_SAVER_LIVE") != "1":
        pytest.skip("live NanoVNA-Saver test needs TEXTLAYOUT_NANOVNA_SAVER_LIVE=1")
    if not nanovna_saver_available():
        pytest.skip("pinned NanoVNA-Saver 0.7.3 install not discovered")
    adapter = NanovnaSaverAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["f0_hz"] == F0_HZ
    assert result.extracted_quantities["q"] == pytest.approx(Q_TRUE, rel=1e-6)
    assert result.extracted_quantities["s21_notch_f0_hz"] == F0_HZ
    assert result.extracted_quantities["s11_peak_f0_hz"] == F0_HZ
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
