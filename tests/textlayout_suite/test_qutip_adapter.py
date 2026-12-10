"""QuTiP typed adapter: absent-tool honesty, Rabi execution, reference.

The deterministic tests run without QuTiP installed: they exercise the
missing-install path, the strict run-record assessment, the adapter's
run path behind a stub venv ``python`` that writes canned analytic
expectation series plus ``qutip_run.json``, the analytic Rabi
expectations, the series validation, and the probe spec. The stub is
a POSIX script, so the stub-execution tests skip on Windows. The live
test runs the adapter against the real pinned QuTiP 5.3.1 isolated
install; it runs only with TEXTLAYOUT_QUTIP_LIVE=1 and skips (never
fails) when the install is absent.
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
from textlayout.solvers import qutip_adapter
from textlayout.solvers.qutip_adapter import (
    ATOL,
    CONTROL_OMEGA,
    E_OP_NAMES,
    GATE_MAX_ABS_CROSS_ERROR,
    GATE_MAX_ABS_EXPECTATION_ERROR,
    HALF_PERIOD_INDEX,
    N_TIMES,
    OMEGA,
    QUTIP_ENV_VAR,
    QUTIP_VERSION,
    RTOL,
    T_END,
    T_START,
    QutipAdapter,
    QutipInput,
    QutipSeries,
    analytic_expectations,
    assess_qutip_control_run,
    assess_qutip_run,
    default_input,
    max_expectation_error,
    max_series_difference,
    read_qutip_series,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_DIR = ROOT / "docs/progress/evidence/2026-12-10-193000"
RETAINED_RUN = RETAINED_DIR / "qutip_run.json"
RETAINED_MESOLVE = RETAINED_DIR / "qutip_expectations.json"
RETAINED_SESOLVE = RETAINED_DIR / "qutip_expectations_sesolve.json"
RETAINED_CONTROL = RETAINED_DIR / "qutip_control_run.json"
RETAINED_CONTROL_SERIES = RETAINED_DIR / "qutip_control_expectations.json"


def _canonical_times() -> list[float]:
    """The predeclared 101-point grid, t in [0, 1] at 0.01 spacing."""

    return [T_START + i * (T_END - T_START) / (N_TIMES - 1) for i in range(N_TIMES)]


def _canonical_expectations(omega: float = OMEGA) -> dict[str, list[float]]:
    """Exact analytic expectations on the canonical grid.

    ``<sx> = 0``, ``<sy> = -sin(omega t)``, ``<sz> = cos(omega t)``;
    with ``omega = 0`` this is the constant ``(0, 0, 1)`` control.
    """

    times = _canonical_times()
    return {
        "sigmax": [0.0 for _ in times],
        "sigmay": [-math.sin(omega * t) for t in times],
        "sigmaz": [math.cos(omega * t) for t in times],
    }


def _canonical_series_payload(solver: str, omega: float = OMEGA) -> dict:
    """One canonical expectation-series payload (mesolve or sesolve)."""

    return {
        "schema": "textlayout.qutip-expectations.v1",
        "solver": solver,
        "omega": omega,
        "times": _canonical_times(),
        "expectations": _canonical_expectations(omega),
    }


def _canonical_run_record(*, version: str = QUTIP_VERSION) -> dict:
    """A run record matching the canonical probe (stub or retained)."""

    return {
        "schema": "textlayout.qutip-run.v1",
        "mode": "probe",
        "engine": "stub qutip",
        "qutip_version": version,
        "options": {"rtol": RTOL, "atol": ATOL},
        "truth": {
            "omega": OMEGA,
            "t_start": T_START,
            "t_end": T_END,
            "n_times": N_TIMES,
            "e_ops": list(E_OP_NAMES),
        },
        "mesolve": {"file": "qutip_expectations.json", "bytes": 0, "sha256": "stub"},
        "sesolve": {
            "file": "qutip_expectations_sesolve.json",
            "bytes": 0,
            "sha256": "stub",
        },
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": 0.02,
            "mesolve_runtime_seconds": 0.014,
            "sesolve_runtime_seconds": 0.01,
        },
        "gates": {"max_abs_expectation_error": GATE_MAX_ABS_EXPECTATION_ERROR},
    }


def _canonical_control_record() -> dict:
    """A control run record matching the canonical no-drive control."""

    record = _canonical_run_record()
    record["mode"] = "control-no-rabi"
    record["engine"] = "stub qutip control"
    record["truth"] = {
        "omega": CONTROL_OMEGA,
        "t_start": T_START,
        "t_end": T_END,
        "n_times": N_TIMES,
        "e_ops": list(E_OP_NAMES),
    }
    record["mesolve"] = {
        "file": "qutip_control_expectations.json",
        "bytes": 0,
        "sha256": "stub",
    }
    record["sesolve"] = "not_run"
    return record


def _neutralize_qutip_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient QuTiP discovery surface for hermetic tests.

    QuTiP is discovered from ``TEXTLAYOUT_QUTIP``, the ``qutip-smoke``
    launcher on ``PATH``/``.tools``/``$HOME/.cache/textlayout-*``, and
    the in-process ``qutip`` import fallback. All are neutralized here;
    the hermetic tests below must not depend on a QuTiP install that
    happens to be present on the machine running the suite.
    """

    monkeypatch.delenv(QUTIP_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path))
    # ``_locate_qutip`` also consults $HOME/.cache/textlayout-*;
    # point HOME at the empty tmp dir so a real install on the test
    # machine cannot leak into the hermetic tests (USERPROFILE covers
    # Windows).
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(qutip_adapter, "_current_interpreter_has_qutip", lambda: False)


def _write_stub_install(
    tmp_path: Path,
    *,
    failing: bool = False,
    version: str | None = None,
    mesolve_payload: dict | None = None,
    sesolve_payload: dict | None = None,
) -> Path:
    """Write a stub isolated QuTiP install under ``tmp_path/prefix``.

    Layout mirrors the real install: ``prefix/venv/bin/python`` (a
    script that answers the ``importlib.metadata`` version probe with
    ``5.3.1`` and, when invoked on the driver, writes the canned
    analytic expectation series plus ``qutip_run.json``) and
    ``prefix/bin/qutip-smoke``. Returns the prefix path; point
    ``TEXTLAYOUT_QUTIP`` at it. ``version`` overrides the version
    recorded in the run record (default: the canonical value); use it
    to drive invalid-truth paths through ``execute()``.
    ``mesolve_payload``/``sesolve_payload`` override the canned series
    (default: the canonical analytic series); use them to drive a gate
    failure while the other solver stays in tolerance.
    """

    prefix = tmp_path / "prefix"
    venv_bin = prefix / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    (prefix / "bin").mkdir()
    mesolve = _canonical_series_payload("mesolve") if mesolve_payload is None else mesolve_payload
    sesolve = _canonical_series_payload("sesolve") if sesolve_payload is None else sesolve_payload
    control = _canonical_series_payload("mesolve", CONTROL_OMEGA)
    record = _canonical_run_record(version=QUTIP_VERSION if version is None else version)
    control_record = _canonical_control_record()
    script = (
        # Use the running interpreter as the shebang: the hermetic tests
        # neutralize PATH (so no real QuTiP can leak in), and
        # ``#!/usr/bin/env python3`` cannot resolve python3 under that
        # PATH.
        f"#!{sys.executable}\n"
        '"""Stub QuTiP venv python for adapter tests (never a real solve)."""\n'
        "import json\n"
        "import sys\n"
        "\n"
        f"MESOLVE = {mesolve!r}\n"
        f"SESOLVE = {sesolve!r}\n"
        f"CONTROL = {control!r}\n"
        f"RECORD = {record!r}\n"
        f"CONTROL_RECORD = {control_record!r}\n"
        "\n"
        "\n"
        "def _write_probe():\n"
        "    with open('qutip_expectations.json', 'w', encoding='utf-8') as handle:\n"
        "        json.dump(MESOLVE, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "    with open('qutip_expectations_sesolve.json', 'w', encoding='utf-8') as handle:\n"
        "        json.dump(SESOLVE, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "    with open('qutip_run.json', 'w', encoding='utf-8') as handle:\n"
        "        json.dump(RECORD, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "\n"
        "\n"
        "def _write_control():\n"
        "    with open('qutip_control_expectations.json', 'w', encoding='utf-8') as handle:\n"
        "        json.dump(CONTROL, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "    with open('qutip_control_run.json', 'w', encoding='utf-8') as handle:\n"
        "        json.dump(CONTROL_RECORD, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "\n"
        "\n"
        "if __name__ == '__main__':\n"
        "    args = sys.argv[1:]\n"
        "    if args and args[0] == '-c':\n"
        f"        print('{QUTIP_VERSION}')\n"
        "        raise SystemExit(0)\n"
        f"    if {failing!r}:\n"
        "        print('stub qutip: simulated failure', file=sys.stderr)\n"
        "        raise SystemExit(3)\n"
        "    if 'control-no-rabi' in args:\n"
        "        _write_control()\n"
        "    else:\n"
        "        _write_probe()\n"
        "    print('qutip probe: rabi mesolve+sesolve, 101 times')\n"
        "    raise SystemExit(0)\n"
    )
    stub_python = venv_bin / "python"
    stub_python.write_text(script, encoding="utf-8")
    stub_python.chmod(stub_python.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    launcher = prefix / "bin" / "qutip-smoke"
    launcher.write_text(
        "#!/bin/sh\n"
        f"exec {stub_python} -c "
        '"import importlib.metadata; '
        "print(importlib.metadata.version('qutip'))\"\n",
        encoding="utf-8",
    )
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return prefix


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``QutipAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="QutipProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def _assert_launcher_path(path: str) -> None:
    """Assert ``path`` is a QuTiP probe launcher on either platform.

    POSIX installs use ``$PREFIX/bin/qutip-smoke``; a Windows install
    uses ``$PREFIX\\Scripts\\qutip-smoke.exe``. The stub test also
    produces the POSIX layout with Windows separators on a Windows
    runner, so separators are normalized before the suffix check. A
    bare ``endswith("bin/qutip-smoke")`` fails both Windows forms.
    """

    normalized = path.replace("\\", "/")
    assert normalized.endswith(("bin/qutip-smoke", "Scripts/qutip-smoke.exe")), (
        f"expected a qutip-smoke launcher path, got {path!r}"
    )


@pytest.mark.parametrize(
    "path",
    [
        "/home/runner/prefix/bin/qutip-smoke",
        r"C:\Users\runner\prefix\bin\qutip-smoke",
        r"C:\Users\runner\.cache\textlayout-qutip\Scripts\qutip-smoke.exe",
    ],
)
def test_launcher_path_accepts_both_platform_layouts(path: str) -> None:
    _assert_launcher_path(path)


def test_launcher_path_rejects_other_executables() -> None:
    with pytest.raises(AssertionError):
        _assert_launcher_path("/home/runner/prefix/bin/qutip")
    with pytest.raises(AssertionError):
        _assert_launcher_path("/home/runner/prefix/bin/python")


def test_probe_spec_for_qutip_is_a_module_plus_launcher_probe() -> None:
    spec = load_probe_specs()[48]
    assert spec.modules == ("qutip",)
    assert spec.executables == ("qutip-smoke",)
    assert spec.env_var == QUTIP_ENV_VAR
    assert spec.kind == "python+executable"
    assert spec.note is not None and "5.3.1" in spec.note


def test_manifest_install_selects_python_312_before_venv() -> None:
    """The pinned wheel is cp312-only, so the install recipe must
    select Python 3.12 explicitly and validate it before creating the
    venv: a host ``python3`` that is not 3.12 would download a
    different wheel and fail the checksum below.
    """

    manifest = json.loads(
        (ROOT / "docs/integrations/plugins/048-qutip.json").read_text(encoding="utf-8")
    )
    command = manifest["install"]["command"]
    assert "python3 -m venv" not in command
    assert "python3.12" in command
    venv_at = command.index('"$PY" -m venv')
    assert command.index('PY_VERSION="$("$PY"') < venv_at
    assert command.index('if [ "$PY_VERSION" != "3.12" ]') < venv_at


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_qutip_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 48)
    probe = probe_target(target, load_probe_specs()[48], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "python+executable"
    assert "not importable" in probe.detail


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub QuTiP venv python is a POSIX script",
)
def test_probe_reports_found_with_stub_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_qutip_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(QUTIP_ENV_VAR, str(prefix))
    target = next(t for t in load_targets() if t.id == 48)
    probe = probe_target(target, load_probe_specs()[48], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.kind == "python+executable"
    _assert_launcher_path(probe.detail)


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub QuTiP venv python is a POSIX script",
)
def test_discover_accepts_explicit_venv_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit ``<prefix>/venv/bin/python`` discovers the prefix
    (Codex P2 on PR #143: the old code ascended only two directories,
    landed on ``<prefix>/venv``, and rejected a valid install).
    """

    _neutralize_qutip_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    assert qutip_adapter.discover_qutip(explicit=str(prefix / "venv" / "bin" / "python")) == str(
        prefix
    )


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub QuTiP venv python is a POSIX script",
)
def test_discover_accepts_env_var_pointing_at_venv_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_qutip_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(QUTIP_ENV_VAR, str(prefix / "venv" / "bin" / "python"))
    assert qutip_adapter.discover_qutip() == str(prefix)


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub QuTiP venv python is a POSIX script",
)
def test_discover_accepts_explicit_venv_python3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``python3`` symlink beside the venv python discovers the
    prefix too (and must not recurse: ``shutil.which`` returns such a
    path unchanged, which used to loop until ``RecursionError``).
    """

    _neutralize_qutip_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    python3 = prefix / "venv" / "bin" / "python3"
    python3.symlink_to("python")
    assert qutip_adapter.discover_qutip(explicit=str(python3)) == str(prefix)


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub QuTiP venv python is a POSIX script",
)
def test_discover_rejects_unrecognized_executable_without_recursing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit executable with any other basename is not a QuTiP
    install: discovery returns None instead of recursing forever
    (Codex P2 on PR #143: ``<prefix>/venv/bin/python3`` raised
    ``RecursionError`` before this fix).
    """

    _neutralize_qutip_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    other = prefix / "venv" / "bin" / "activate"
    other.write_text("#!/bin/sh\n", encoding="utf-8")
    other.chmod(other.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    assert qutip_adapter.discover_qutip(explicit=str(other)) is None


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub QuTiP venv python is a POSIX script",
)
def test_discover_returns_absolute_prefix_for_relative_explicit_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative explicit prefix or interpreter must come back
    absolute (same relative-prefix flaw Codex flagged on PR #144):
    the version probe runs from the caller's working directory, but
    ``execute()`` invokes the interpreter with ``cwd=out``, so a
    relative interpreter path resolves beneath the output directory
    and fails with ``FileNotFoundError`` despite the install being
    available.
    """

    _neutralize_qutip_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.chdir(tmp_path)
    found = qutip_adapter.discover_qutip(explicit="prefix/venv/bin/python")
    assert found == str(prefix)
    assert Path(found).is_absolute()


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub QuTiP venv python is a POSIX script",
)
def test_discover_returns_absolute_prefix_for_relative_env_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_qutip_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(QUTIP_ENV_VAR, "prefix")
    found = qutip_adapter.discover_qutip()
    assert found == str(prefix)
    assert Path(found).is_absolute()


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub QuTiP venv python is a POSIX script",
)
def test_stub_qutip_execute_with_relative_explicit_path_passes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end proof of the relative-path fix: executing with a
    relative explicit interpreter must succeed (before the fix it
    failed with FileNotFoundError from the output directory).
    """

    _neutralize_qutip_discovery(tmp_path, monkeypatch)
    _write_stub_install(tmp_path)
    monkeypatch.chdir(tmp_path)
    adapter = QutipAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="prefix/venv/bin/python")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


def test_probe_found_after_real_install() -> None:
    """The real isolated install (if present) reports FOUND with 5.3.1."""

    from textlayout.solvers.qutip_adapter import discover_qutip, qutip_version

    prefix = discover_qutip()
    if prefix is None:
        pytest.skip("no QuTiP install present")
    assert qutip_version() == QUTIP_VERSION


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = QutipAdapter()
    assert adapter.name == "qutip"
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


def test_repo_code_never_imports_qutip() -> None:
    """The adapter must never ``import qutip``: only the generated
    driver, running under the isolated venv python, touches the
    upstream package. A top-level ``import qutip`` in repository code
    would break ``import textlayout`` on machines without the install.
    The driver source is a string constant, not an import, so the
    check parses the module AST and looks at real import statements.
    """

    import ast

    adapter_path = ROOT / "src/textlayout/solvers/qutip_adapter.py"
    tree = ast.parse(adapter_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name != "qutip" for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            assert node.module != "qutip"
    # The driver source mentions the import (it runs in the venv).
    from textlayout.solvers.qutip_adapter import _driver_source

    assert "import qutip as qt" in _driver_source()


def test_absent_install_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_qutip_discovery(tmp_path, monkeypatch)
    adapter = QutipAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.solver == "qutip"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["quantity_evidence"] is None


def test_prepare_refuses_existing_directory(tmp_path: Path) -> None:
    out = tmp_path / "probe-run"
    out.mkdir()
    result = QutipAdapter().prepare(**_spec_kwargs(), output_dir=out)
    assert result.status == "failed"
    assert "already exists" in result.reason


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_qutip_discovery(tmp_path, monkeypatch)
    adapter = QutipAdapter()
    prepared = SimulationResult(status="prepared", solver="qutip", readiness_level=2, reason="stub")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Analytic truth and series validation ------------------------------------


def test_analytic_expectations_are_the_rabi_solution() -> None:
    # t = 0: state |0>, <sz> = +1.
    assert analytic_expectations(0.0, OMEGA) == (0.0, -0.0, 1.0)
    # t = 0.25: quarter period, <sy> = -1, <sz> = 0.
    sx, sy, sz = analytic_expectations(0.25, OMEGA)
    assert sx == 0.0
    assert sy == pytest.approx(-1.0, abs=1e-15)
    assert sz == pytest.approx(0.0, abs=1e-15)
    # t = 0.5: half period, <sz> = -1 (the evidence quantity).
    assert analytic_expectations(0.5, OMEGA)[2] == pytest.approx(-1.0, abs=1e-15)
    # t = 1.0: full period, back to |0>.
    assert analytic_expectations(1.0, OMEGA)[2] == pytest.approx(1.0, abs=1e-15)
    # Control: omega = 0 is the constant (0, 0, 1).
    assert analytic_expectations(0.37, CONTROL_OMEGA) == (0.0, -0.0, 1.0)


def test_canonical_series_matches_the_analytic_truth() -> None:
    payload = _canonical_series_payload("mesolve")
    assert payload["solver"] == "mesolve"
    assert payload["omega"] == OMEGA
    assert len(payload["times"]) == N_TIMES
    assert payload["times"][0] == T_START
    assert payload["times"][-1] == T_END
    for name, values in payload["expectations"].items():
        assert len(values) == N_TIMES
    # The canonical series is exactly analytic: zero error by construction.
    series = QutipSeries(
        solver="mesolve",
        omega=OMEGA,
        times=tuple(payload["times"]),
        expectations={name: tuple(values) for name, values in payload["expectations"].items()},
    )
    assert max_expectation_error(series) == 0.0
    assert series.expectations["sigmaz"][HALF_PERIOD_INDEX] == pytest.approx(-1.0, abs=1e-15)


def test_max_expectation_error_detects_a_shifted_series() -> None:
    payload = _canonical_series_payload("mesolve")
    payload["expectations"]["sigmaz"][HALF_PERIOD_INDEX] = 0.0
    series = QutipSeries(
        solver="mesolve",
        omega=OMEGA,
        times=tuple(payload["times"]),
        expectations={name: tuple(values) for name, values in payload["expectations"].items()},
    )
    assert max_expectation_error(series) == pytest.approx(1.0)


def test_max_series_difference_is_zero_for_identical_series() -> None:
    first = QutipSeries(
        solver="mesolve",
        omega=OMEGA,
        times=tuple(_canonical_times()),
        expectations={name: tuple(values) for name, values in _canonical_expectations().items()},
    )
    second = QutipSeries(
        solver="sesolve",
        omega=OMEGA,
        times=tuple(_canonical_times()),
        expectations={name: tuple(values) for name, values in _canonical_expectations().items()},
    )
    assert max_series_difference(first, second) == 0.0


def test_series_validation_rejects_wrong_grid(tmp_path: Path) -> None:
    payload = _canonical_series_payload("mesolve")
    payload["times"] = payload["times"][:-1]
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="wrong time grid"):
        read_qutip_series(path)


def test_series_validation_rejects_non_uniform_spacing(tmp_path: Path) -> None:
    payload = _canonical_series_payload("mesolve")
    payload["times"][50] = 0.5000001
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="non-uniform"):
        read_qutip_series(path)


def test_series_validation_rejects_wrong_operators(tmp_path: Path) -> None:
    payload = _canonical_series_payload("mesolve")
    payload["expectations"] = {
        "sigmax": payload["expectations"]["sigmax"],
        "sigmay": payload["expectations"]["sigmay"],
    }
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="wrong expectation operators"):
        read_qutip_series(path)


def test_default_input_is_the_predeclared_rabi_case() -> None:
    inputs = default_input()
    assert inputs.omega == OMEGA
    assert inputs.control_omega == CONTROL_OMEGA
    assert inputs.t_start == T_START
    assert inputs.t_end == T_END
    assert inputs.n_times == N_TIMES
    assert inputs.rtol == RTOL
    assert inputs.atol == ATOL
    assert inputs.e_ops == E_OP_NAMES
    assert inputs.gate_max_abs_expectation_error == GATE_MAX_ABS_EXPECTATION_ERROR


def test_input_rejects_control_above_drive() -> None:
    with pytest.raises(ValueError, match="control_omega must be below omega"):
        QutipInput(control_omega=OMEGA)


def test_driver_source_is_self_contained() -> None:
    from textlayout.solvers.qutip_adapter import _driver_source

    source = _driver_source()
    assert "import qutip as qt" in source
    assert "from textlayout" not in source
    assert "import textlayout" not in source
    assert "mesolve" in source
    assert "sesolve" in source
    compile(source, "run_qutip_probe.py", "exec")


def test_driver_source_has_no_unused_imports() -> None:
    """Every module the generated driver imports must be used in it,
    and every variable it assigns must be read back: CI runs ``ruff
    check .`` over the committed driver file, so dead imports (or dead
    reads) in the driver string fail the whole test matrix (PR #143
    first round: unused ``math`` import + unused ``text`` read).
    """

    import ast

    from textlayout.solvers.qutip_adapter import _driver_source

    tree = ast.parse(_driver_source())
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.update(alias.asname or alias.name for alias in node.names)
    used: set[str] = set()
    stored: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load):
                used.add(node.id)
            elif isinstance(node.ctx, ast.Store):
                stored.add(node.id)
        elif isinstance(node, ast.Attribute):
            value = node.value
            while isinstance(value, ast.Attribute):
                value = value.value
            if isinstance(value, ast.Name):
                used.add(value.id)
    assert imported, "driver imports nothing"
    assert imported <= used, f"unused driver imports: {sorted(imported - used)}"
    assert stored <= used, f"assigned-but-unused driver names: {sorted(stored - used)}"


# --- Assessment --------------------------------------------------------------


def _write_canonical_files(tmp_path: Path) -> Path:
    """Write the canonical series + run record for direct assessment tests."""

    directory = tmp_path / "canonical"
    directory.mkdir()
    for filename, payload in (
        ("qutip_expectations.json", _canonical_series_payload("mesolve")),
        (
            "qutip_expectations_sesolve.json",
            _canonical_series_payload("sesolve"),
        ),
    ):
        (directory / filename).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    (directory / "qutip_run.json").write_text(
        json.dumps(_canonical_run_record(), indent=2) + "\n", encoding="utf-8"
    )
    return directory


def test_assessment_accepts_canonical_run(tmp_path: Path) -> None:
    directory = _write_canonical_files(tmp_path)
    assessment = assess_qutip_run(
        _canonical_run_record(),
        directory / "qutip_expectations.json",
        directory / "qutip_expectations_sesolve.json",
    )
    assert assessment.all_gates_pass is True
    assert assessment.version_ok is True
    assert assessment.options_ok is True
    assert assessment.time_grid_ok is True
    assert assessment.mesolve_max_abs_error == 0.0
    assert assessment.sesolve_max_abs_error == 0.0
    assert assessment.cross_max_abs_error == 0.0
    assert assessment.sz_at_half_period == pytest.approx(-1.0, abs=1e-15)


def test_assessment_rejects_tampered_series(tmp_path: Path) -> None:
    """A mesolve series with one wrong value must fail even though the
    record still claims success.
    """

    directory = _write_canonical_files(tmp_path)
    payload = _canonical_series_payload("mesolve")
    payload["expectations"]["sigmaz"][HALF_PERIOD_INDEX] = 0.0
    (directory / "qutip_expectations.json").write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
    )
    assessment = assess_qutip_run(
        _canonical_run_record(),
        directory / "qutip_expectations.json",
        directory / "qutip_expectations_sesolve.json",
    )
    assert assessment.all_gates_pass is False
    assert assessment.mesolve_max_abs_error == pytest.approx(1.0)
    assert assessment.sesolve_max_abs_error == 0.0


def test_assessment_rejects_sesolve_mismatch(tmp_path: Path) -> None:
    """A sesolve series that disagrees with mesolve must fail the
    cross-check even though each solver alone is in tolerance: shift
    mesolve by +6e-8 and sesolve by -6e-8, so each stays within the
    1e-7 analytic gate while the two solvers differ by 1.2e-7.
    """

    directory = _write_canonical_files(tmp_path)
    mesolve_payload = _canonical_series_payload("mesolve")
    mesolve_payload["expectations"]["sigmaz"] = [
        v + 6e-8 for v in mesolve_payload["expectations"]["sigmaz"]
    ]
    (directory / "qutip_expectations.json").write_text(
        json.dumps(mesolve_payload, indent=2) + "\n", encoding="utf-8"
    )
    sesolve_payload = _canonical_series_payload("sesolve")
    sesolve_payload["expectations"]["sigmaz"] = [
        v - 6e-8 for v in sesolve_payload["expectations"]["sigmaz"]
    ]
    (directory / "qutip_expectations_sesolve.json").write_text(
        json.dumps(sesolve_payload, indent=2) + "\n", encoding="utf-8"
    )
    assessment = assess_qutip_run(
        _canonical_run_record(),
        directory / "qutip_expectations.json",
        directory / "qutip_expectations_sesolve.json",
    )
    assert assessment.all_gates_pass is False
    assert assessment.mesolve_max_abs_error == pytest.approx(6e-8)
    assert assessment.sesolve_max_abs_error == pytest.approx(6e-8)
    assert assessment.cross_max_abs_error == pytest.approx(1.2e-7)


def test_assessment_rejects_wrong_version(tmp_path: Path) -> None:
    directory = _write_canonical_files(tmp_path)
    assessment = assess_qutip_run(
        _canonical_run_record(version="5.3.0"),
        directory / "qutip_expectations.json",
        directory / "qutip_expectations_sesolve.json",
    )
    assert assessment.all_gates_pass is False
    assert assessment.version_ok is False


def test_assessment_rejects_wrong_options(tmp_path: Path) -> None:
    directory = _write_canonical_files(tmp_path)
    record = _canonical_run_record()
    record["options"] = {"rtol": 1e-6, "atol": 1e-8}
    assessment = assess_qutip_run(
        record,
        directory / "qutip_expectations.json",
        directory / "qutip_expectations_sesolve.json",
    )
    assert assessment.all_gates_pass is False
    assert assessment.options_ok is False


def test_assessment_rejects_wrong_truth(tmp_path: Path) -> None:
    directory = _write_canonical_files(tmp_path)
    record = _canonical_run_record()
    record["truth"]["omega"] = 2.0
    assessment = assess_qutip_run(
        record,
        directory / "qutip_expectations.json",
        directory / "qutip_expectations_sesolve.json",
    )
    assert assessment.all_gates_pass is False
    assert assessment.time_grid_ok is False


def test_control_assessment_detects_no_drive(tmp_path: Path) -> None:
    directory = _write_canonical_files(tmp_path)
    control_path = tmp_path / "qutip_control_expectations.json"
    control_path.write_text(
        json.dumps(_canonical_series_payload("mesolve", CONTROL_OMEGA), indent=2) + "\n",
        encoding="utf-8",
    )
    assessment = assess_qutip_control_run(
        _canonical_control_record(),
        control_path,
        directory / "qutip_expectations.json",
    )
    assert assessment.control_detected is True
    assert assessment.control_matches_no_drive_truth is True
    assert assessment.series_differs_from_rabi is True
    assert assessment.max_abs_difference_from_rabi == pytest.approx(2.0)
    assert assessment.max_abs_error_vs_no_drive_truth == 0.0


def test_control_assessment_rejects_clean_control(tmp_path: Path) -> None:
    """A control series that is just the Rabi series must not detect."""

    directory = _write_canonical_files(tmp_path)
    control_path = tmp_path / "qutip_control_expectations.json"
    control_path.write_text(
        json.dumps(_canonical_series_payload("mesolve"), indent=2) + "\n",
        encoding="utf-8",
    )
    assessment = assess_qutip_control_run(
        _canonical_control_record(),
        control_path,
        directory / "qutip_expectations.json",
    )
    assert assessment.control_detected is False
    assert assessment.series_differs_from_rabi is False


# --- Stub execution ----------------------------------------------------------


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub QuTiP venv python is a POSIX script",
)
def test_stub_qutip_execute_path_passes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_qutip_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(QUTIP_ENV_VAR, str(prefix))
    adapter = QutipAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["mesolve_max_abs_error"] == 0.0
    assert result.extracted_quantities["sesolve_max_abs_error"] == 0.0
    assert result.extracted_quantities["cross_max_abs_error"] == 0.0
    assert result.extracted_quantities["sz_at_half_period"] == pytest.approx(-1.0, abs=1e-15)
    assert result.extracted_quantities["sz_comparison"]["within_tolerance"] is True
    assert result.physics_verified is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity_evidence"] is not None
    assert evidence["quantity_evidence"]["extracted_value"] == pytest.approx(-1.0, abs=1e-15)


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub QuTiP venv python is a POSIX script",
)
def test_stub_qutip_control_run_detects_no_drive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_qutip_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(QUTIP_ENV_VAR, str(prefix))
    adapter = QutipAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    # The control is a separate driver invocation, as in the evidence run.
    from textlayout.solvers.qutip_adapter import qutip_python

    python = qutip_python()
    assert python is not None
    control = subprocess.run(
        [python, "run_qutip_probe.py", "qutip_smoke_input.json", "control-no-rabi"],
        cwd=tmp_path / "probe-run",
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert control.returncode == 0
    out = tmp_path / "probe-run"
    record = json.loads((out / "qutip_control_run.json").read_bytes())
    assessment = assess_qutip_control_run(
        record,
        out / "qutip_control_expectations.json",
        out / "qutip_expectations.json",
    )
    assert assessment.control_detected is True


def test_verify_rejects_fabricated_pass_without_backing_evidence() -> None:
    adapter = QutipAdapter()
    fabricated = SimulationResult(
        status="executed",
        solver="qutip",
        readiness_level=4,
        reason="fabricated",
        extracted_quantities={"all_gates_pass": True},
        target_comparison=target_comparison(-1.0, -1.0, 1e-5, "Rabi <sz> at t=0.5"),
    )
    assert adapter.verify(fabricated) is False
    evidence = adapter.to_evidence(fabricated)
    assert evidence["status"] == "SIMULATION_INVALID"


def test_verify_rejects_pass_without_retained_outputs(tmp_path: Path) -> None:
    adapter = QutipAdapter()
    result = SimulationResult(
        status="executed",
        solver="qutip",
        readiness_level=4,
        reason="fabricated",
        output_dir=tmp_path,
        extracted_quantities={
            "all_gates_pass": True,
            "sz_at_half_period": -1.0,
            "sz_comparison": target_comparison(-1.0, -1.0, 1e-5, "Rabi <sz> at t=0.5"),
        },
        target_comparison=target_comparison(-1.0, -1.0, 1e-5, "Rabi <sz> at t=0.5"),
    )
    assert adapter.verify(result) is False


def test_verify_rejects_pass_with_sz_out_of_tolerance() -> None:
    adapter = QutipAdapter()
    result = SimulationResult(
        status="executed",
        solver="qutip",
        readiness_level=4,
        reason="fabricated",
        extracted_quantities={
            "all_gates_pass": True,
            "sz_at_half_period": -0.5,
            "sz_comparison": target_comparison(-0.5, -1.0, 1e-5, "Rabi <sz> at t=0.5"),
        },
        target_comparison=target_comparison(-0.5, -1.0, 1e-5, "Rabi <sz> at t=0.5"),
    )
    assert adapter.verify(result) is False


def test_verify_recomputes_sz_gate_instead_of_trusting_the_flag() -> None:
    """A supplied comparison flag saying within_tolerance must not
    verify when the extracted <sz> itself is out of tolerance.
    """

    adapter = QutipAdapter()
    result = SimulationResult(
        status="executed",
        solver="qutip",
        readiness_level=4,
        reason="fabricated",
        extracted_quantities={
            "all_gates_pass": True,
            "sz_at_half_period": -0.9,
            "sz_comparison": target_comparison(-1.0, -1.0, 1e-5, "Rabi <sz> at t=0.5"),
        },
        target_comparison=target_comparison(-1.0, -1.0, 1e-5, "Rabi <sz> at t=0.5"),
    )
    assert adapter.verify(result) is False


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub QuTiP venv python is a POSIX script",
)
def test_stub_qutip_gate_failure_is_not_physics_verified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_qutip_discovery(tmp_path, monkeypatch)
    bad_mesolve = _canonical_series_payload("mesolve")
    bad_mesolve["expectations"]["sigmaz"][HALF_PERIOD_INDEX] = 0.0
    prefix = _write_stub_install(tmp_path, mesolve_payload=bad_mesolve)
    monkeypatch.setenv(QUTIP_ENV_VAR, str(prefix))
    adapter = QutipAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.extracted_quantities["sz_at_half_period"] == pytest.approx(0.0)
    assert result.extracted_quantities["mesolve_max_abs_error"] == pytest.approx(1.0)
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
    reason="stub QuTiP venv python is a POSIX script",
)
def test_stub_qutip_failing_run_is_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _neutralize_qutip_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path, failing=True)
    monkeypatch.setenv(QUTIP_ENV_VAR, str(prefix))
    adapter = QutipAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "return code 3" in result.reason


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub QuTiP venv python is a POSIX script",
)
def test_stub_qutip_tampered_truth_fails_gate_not_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_qutip_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path, version="5.3.0")
    monkeypatch.setenv(QUTIP_ENV_VAR, str(prefix))
    adapter = QutipAdapter()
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
        pytest.skip("retained QuTiP evidence not present")
    assessment = QutipAdapter().parse(RETAINED_DIR)
    assert assessment.all_gates_pass is True
    assert assessment.version_ok is True
    assert assessment.options_ok is True
    assert assessment.time_grid_ok is True
    assert assessment.mesolve_max_abs_error <= GATE_MAX_ABS_EXPECTATION_ERROR
    assert assessment.sesolve_max_abs_error <= GATE_MAX_ABS_EXPECTATION_ERROR
    assert assessment.cross_max_abs_error <= GATE_MAX_ABS_CROSS_ERROR
    assert assessment.sz_at_half_period == pytest.approx(-1.0, abs=1e-7)


def test_retained_control_run_detects_fault() -> None:
    if not RETAINED_CONTROL.is_file():
        pytest.skip("retained QuTiP control evidence not present")
    record = json.loads(RETAINED_CONTROL.read_bytes())
    assessment = assess_qutip_control_run(record, RETAINED_CONTROL_SERIES, RETAINED_MESOLVE)
    assert assessment.control_detected is True
    assert assessment.series_differs_from_rabi is True
    assert assessment.max_abs_difference_from_rabi == pytest.approx(2.0, abs=1e-7)


def test_retained_series_roundtrips_through_parser() -> None:
    if not RETAINED_MESOLVE.is_file():
        pytest.skip("retained QuTiP evidence not present")
    mesolve = read_qutip_series(RETAINED_MESOLVE)
    sesolve = read_qutip_series(RETAINED_SESOLVE)
    assert mesolve.solver == "mesolve"
    assert sesolve.solver == "sesolve"
    assert mesolve.times == sesolve.times
    assert len(mesolve.times) == N_TIMES
    assert max_series_difference(mesolve, sesolve) <= GATE_MAX_ABS_CROSS_ERROR
    assert max_expectation_error(mesolve) <= GATE_MAX_ABS_EXPECTATION_ERROR


# --- Live (opt-in) ---------------------------------------------------------------


@pytest.mark.skipif(
    os.environ.get("TEXTLAYOUT_QUTIP_LIVE") != "1",
    reason="live QuTiP test runs only with TEXTLAYOUT_QUTIP_LIVE=1",
)
def test_live_qutip_execute_path_passes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from textlayout.solvers.qutip_adapter import discover_qutip

    if discover_qutip() is None:
        pytest.skip("no QuTiP install present")
    monkeypatch.delenv(QUTIP_ENV_VAR, raising=False)
    adapter = QutipAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["mesolve_max_abs_error"] <= (GATE_MAX_ABS_EXPECTATION_ERROR)
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
