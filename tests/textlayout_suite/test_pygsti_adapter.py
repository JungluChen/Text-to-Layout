"""pyGSTi typed adapter: absent-tool honesty, ladder execution, reference.

The deterministic tests run without pyGSTi installed: they exercise the
missing-install path, the strict run-record assessment, the adapter's
run path behind a stub venv ``python`` that writes canned analytic
probability series plus ``pygsti_run.json``, the analytic ladder
probabilities, the series validation, and the probe spec. The stub is
a POSIX script, so the stub-execution tests skip on Windows. The live
test runs the adapter against the real pinned pyGSTi 0.10.2 isolated
install; it runs only with TEXTLAYOUT_PYGSTI_LIVE=1 and skips (never
fails) when the install is absent.
"""

from __future__ import annotations

import json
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
from textlayout.solvers import pygsti_adapter
from textlayout.solvers.pygsti_adapter import (
    GATE_MAX_ABS_CROSS_ERROR,
    GATE_MAX_ABS_PROBABILITY_ERROR,
    LADDER,
    MODELPACK,
    PYGSTI_ENV_VAR,
    PYGSTI_VERSION,
    TWO_GATE_INDEX,
    PygstiAdapter,
    PygstiInput,
    PygstiProbabilities,
    analytic_probabilities,
    assess_pygsti_control_run,
    assess_pygsti_run,
    default_input,
    max_probabilities_difference,
    max_probability_error,
    read_pygsti_probabilities,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_DIR = ROOT / "docs/progress/evidence/2026-12-10-200000"
RETAINED_RUN = RETAINED_DIR / "pygsti_run.json"
RETAINED_PROBABILITIES = RETAINED_DIR / "pygsti_probabilities.json"
RETAINED_CROSSCHECK = RETAINED_DIR / "pygsti_crosscheck.json"
RETAINED_CONTROL = RETAINED_DIR / "pygsti_control_run.json"
RETAINED_CONTROL_SERIES = RETAINED_DIR / "pygsti_control_probabilities.json"


def _canonical_probabilities() -> list[dict[str, float]]:
    """The exact analytic ladder probabilities (no solver noise)."""

    return [{"0": p0, "1": p1} for p0, p1 in (analytic_probabilities(gates) for gates in LADDER)]


def _canonical_probabilities_payload(
    solver: str = "probabilities",
    probabilities: list[dict[str, float]] | None = None,
    circuits: tuple[tuple[str, ...], ...] | None = None,
) -> dict:
    return {
        "schema": "textlayout.pygsti-probabilities.v1",
        "solver": solver,
        "circuits": [list(gates) for gates in (LADDER if circuits is None else circuits)],
        "probabilities": (_canonical_probabilities() if probabilities is None else probabilities),
    }


def _canonical_run_record(*, version: str = PYGSTI_VERSION) -> dict:
    return {
        "schema": "textlayout.pygsti-run.v1",
        "mode": "probe",
        "engine": "pyGSTi smq1Q_XY target-model probabilities + superoperator cross-check",
        "pygsti_version": version,
        "model": {
            "modelpack": "smq1Q_XY",
            "type": "ExplicitOpModel",
            "operations": ["Gxpi2", "Gypi2"],
            "preparation": "rho0",
            "povm": "Mdefault",
        },
        "truth": {
            "circuits": [list(gates) for gates in LADDER],
            "modelpack": "smq1Q_XY",
        },
        "probabilities": {
            "file": "pygsti_probabilities.json",
            "bytes": 0,
            "sha256": "0" * 64,
        },
        "crosscheck": {
            "file": "pygsti_crosscheck.json",
            "bytes": 0,
            "sha256": "0" * 64,
        },
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": 0.5,
            "model_runtime_seconds": 0.05,
            "probabilities_runtime_seconds": 0.01,
            "crosscheck_runtime_seconds": 0.01,
        },
        "gates": {"max_abs_probability_error": GATE_MAX_ABS_PROBABILITY_ERROR},
    }


def _canonical_control_record() -> dict:
    record = _canonical_run_record()
    record["mode"] = "control-no-gates"
    record["engine"] = "pyGSTi smq1Q_XY target-model probabilities of the no-gates control"
    record["crosscheck"] = "not_run"
    return record


def _canonical_control_payload() -> dict:
    return _canonical_probabilities_payload(
        circuits=tuple(() for _ in LADDER),
        probabilities=[{"0": 1.0, "1": 0.0} for _ in LADDER],
    )


def _neutralize_pygsti_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient pyGSTi discovery surface for hermetic tests.

    pyGSTi is discovered from ``TEXTLAYOUT_PYGSTI``, the ``pygsti-smoke``
    launcher on ``PATH``/``.tools``/``$HOME/.cache/textlayout-*``, and
    the in-process ``pygsti`` import fallback. All are neutralized here;
    the hermetic tests below must not depend on a pyGSTi install that
    happens to be present on the machine running the suite.
    """

    monkeypatch.delenv(PYGSTI_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path))
    # ``_locate_pygsti`` also consults $HOME/.cache/textlayout-*;
    # point HOME at the empty tmp dir so a real install on the test
    # machine cannot leak into the hermetic tests (USERPROFILE covers
    # Windows).
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(pygsti_adapter, "_current_interpreter_has_pygsti", lambda: False)


def _write_stub_install(
    tmp_path: Path,
    *,
    failing: bool = False,
    version: str | None = None,
    probabilities_payload: dict | None = None,
    crosscheck_payload: dict | None = None,
) -> Path:
    """Write a stub isolated pyGSTi install under ``tmp_path/prefix``.

    Layout mirrors the real install: ``prefix/venv/bin/python`` (a
    script that answers the ``importlib.metadata`` version probe with
    ``0.10.2`` and, when invoked on the driver, writes the canned
    analytic probability series plus ``pygsti_run.json``) and
    ``prefix/bin/pygsti-smoke``. Returns the prefix path; point
    ``TEXTLAYOUT_PYGSTI`` at it. ``version`` overrides the version
    recorded in the run record (default: the canonical value); use it
    to drive invalid-truth paths through ``execute()``.
    ``probabilities_payload``/``crosscheck_payload`` override the canned
    series (default: the canonical analytic series); use them to drive
    a gate failure while the other series stays in tolerance.
    """

    prefix = tmp_path / "prefix"
    venv_bin = prefix / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    (prefix / "bin").mkdir()
    probabilities = (
        _canonical_probabilities_payload()
        if probabilities_payload is None
        else probabilities_payload
    )
    crosscheck = (
        _canonical_probabilities_payload(solver="superoperator")
        if crosscheck_payload is None
        else crosscheck_payload
    )
    control = _canonical_control_payload()
    record = _canonical_run_record(version=PYGSTI_VERSION if version is None else version)
    control_record = _canonical_control_record()
    script = (
        # Use the running interpreter as the shebang: the hermetic tests
        # neutralize PATH (so no real pyGSTi can leak in), and
        # ``#!/usr/bin/env python3`` cannot resolve python3 under that
        # PATH.
        f"#!{sys.executable}\n"
        '"""Stub pyGSTi venv python for adapter tests (never a real solve)."""\n'
        "import json\n"
        "import sys\n"
        "\n"
        f"PROBABILITIES = {probabilities!r}\n"
        f"CROSSCHECK = {crosscheck!r}\n"
        f"CONTROL = {control!r}\n"
        f"RECORD = {record!r}\n"
        f"CONTROL_RECORD = {control_record!r}\n"
        "\n"
        "\n"
        "def _write_probe():\n"
        "    with open('pygsti_probabilities.json', 'w', encoding='utf-8') as handle:\n"
        "        json.dump(PROBABILITIES, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "    with open('pygsti_crosscheck.json', 'w', encoding='utf-8') as handle:\n"
        "        json.dump(CROSSCHECK, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "    with open('pygsti_run.json', 'w', encoding='utf-8') as handle:\n"
        "        json.dump(RECORD, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "\n"
        "\n"
        "def _write_control():\n"
        "    with open('pygsti_control_probabilities.json', 'w', encoding='utf-8') as handle:\n"
        "        json.dump(CONTROL, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "    with open('pygsti_control_run.json', 'w', encoding='utf-8') as handle:\n"
        "        json.dump(CONTROL_RECORD, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "\n"
        "\n"
        "if __name__ == '__main__':\n"
        "    args = sys.argv[1:]\n"
        "    if args and args[0] == '-c':\n"
        f"        print('{PYGSTI_VERSION}')\n"
        "        raise SystemExit(0)\n"
        f"    if {failing!r}:\n"
        "        print('stub pygsti: simulated failure', file=sys.stderr)\n"
        "        raise SystemExit(3)\n"
        "    if 'control-no-gates' in args:\n"
        "        _write_control()\n"
        "    else:\n"
        "        _write_probe()\n"
        "    print('pygsti probe: smq1Q_XY ladder 6 circuits')\n"
        "    raise SystemExit(0)\n"
    )
    stub_python = venv_bin / "python"
    stub_python.write_text(script, encoding="utf-8")
    stub_python.chmod(stub_python.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    launcher = prefix / "bin" / "pygsti-smoke"
    launcher.write_text(
        "#!/bin/sh\n"
        f"exec {stub_python} -c "
        '"import importlib.metadata; '
        "print(importlib.metadata.version('pygsti'))\"\n",
        encoding="utf-8",
    )
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return prefix


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``PygstiAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="PygstiProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def _assert_launcher_path(path: str) -> None:
    """Assert ``path`` is a pyGSTi probe launcher on either platform.

    POSIX installs use ``$PREFIX/bin/pygsti-smoke``; a Windows install
    uses ``$PREFIX\\Scripts\\pygsti-smoke.exe``. The stub test also
    produces the POSIX layout with Windows separators on a Windows
    runner, so separators are normalized before the suffix check. A
    bare ``endswith("bin/pygsti-smoke")`` fails both Windows forms.
    """

    normalized = path.replace("\\", "/")
    assert normalized.endswith(("bin/pygsti-smoke", "Scripts/pygsti-smoke.exe")), (
        f"expected a pygsti-smoke launcher path, got {path!r}"
    )


@pytest.mark.parametrize(
    "path",
    [
        "/home/runner/prefix/bin/pygsti-smoke",
        r"C:\Users\runner\prefix\bin\pygsti-smoke",
        r"C:\Users\runner\.cache\textlayout-pygsti\Scripts\pygsti-smoke.exe",
    ],
)
def test_launcher_path_accepts_both_platform_layouts(path: str) -> None:
    _assert_launcher_path(path)


def test_launcher_path_rejects_other_executables() -> None:
    with pytest.raises(AssertionError):
        _assert_launcher_path("/home/runner/prefix/bin/pygsti")
    with pytest.raises(AssertionError):
        _assert_launcher_path("/home/runner/prefix/bin/python")


def test_probe_spec_for_pygsti_is_a_module_plus_launcher_probe() -> None:
    spec = load_probe_specs()[49]
    assert spec.modules == ("pygsti",)
    assert spec.executables == ("pygsti-smoke",)
    assert spec.env_var == PYGSTI_ENV_VAR
    assert spec.kind == "python+executable"
    assert spec.note is not None and "0.10.2" in spec.note


def test_manifest_install_selects_python_312_before_venv() -> None:
    """The pinned wheel is cp312-only, so the install recipe must
    select Python 3.12 explicitly and validate it before creating the
    venv: a host ``python3`` that is not 3.12 would download a
    different wheel and fail the checksum below.
    """

    manifest = json.loads(
        (ROOT / "docs/integrations/plugins/049-pygsti.json").read_text(encoding="utf-8")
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
    _neutralize_pygsti_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 49)
    probe = probe_target(target, load_probe_specs()[49], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "python+executable"
    assert "not importable" in probe.detail


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub pyGSTi venv python is a POSIX script",
)
def test_probe_reports_found_with_stub_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pygsti_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(PYGSTI_ENV_VAR, str(prefix))
    target = next(t for t in load_targets() if t.id == 49)
    probe = probe_target(target, load_probe_specs()[49], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.kind == "python+executable"
    _assert_launcher_path(probe.detail)


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub pyGSTi venv python is a POSIX script",
)
def test_discover_accepts_explicit_venv_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit ``<prefix>/venv/bin/python`` discovers the prefix
    (the QuTiP #143 lesson: ascending only two directories lands on
    ``<prefix>/venv`` and rejects a valid install).
    """

    _neutralize_pygsti_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    assert pygsti_adapter.discover_pygsti(explicit=str(prefix / "venv" / "bin" / "python")) == str(
        prefix
    )


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub pyGSTi venv python is a POSIX script",
)
def test_discover_accepts_env_var_pointing_at_venv_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pygsti_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(PYGSTI_ENV_VAR, str(prefix / "venv" / "bin" / "python"))
    assert pygsti_adapter.discover_pygsti() == str(prefix)


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub pyGSTi venv python is a POSIX script",
)
def test_discover_accepts_explicit_venv_python3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``python3`` symlink beside the venv python discovers the
    prefix too (and must not recurse: ``shutil.which`` returns such a
    path unchanged, which used to loop until ``RecursionError``).
    """

    _neutralize_pygsti_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    python3 = prefix / "venv" / "bin" / "python3"
    python3.symlink_to("python")
    assert pygsti_adapter.discover_pygsti(explicit=str(python3)) == str(prefix)


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub pyGSTi venv python is a POSIX script",
)
def test_discover_rejects_unrecognized_executable_without_recursing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit executable with any other basename is not a pyGSTi
    install: discovery returns None instead of recursing forever.
    """

    _neutralize_pygsti_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    other = prefix / "venv" / "bin" / "activate"
    other.write_text("#!/bin/sh\n", encoding="utf-8")
    other.chmod(other.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    assert pygsti_adapter.discover_pygsti(explicit=str(other)) is None


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub pyGSTi venv python is a POSIX script",
)
def test_discover_returns_absolute_prefix_for_relative_explicit_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative explicit prefix or interpreter must come back
    absolute (Codex P2 on PR #144): the version probe runs from the
    caller's working directory, but ``execute()`` invokes the
    interpreter with ``cwd=out``, so a relative interpreter path
    resolves beneath the output directory and fails with
    ``FileNotFoundError`` despite the install being available.
    """

    _neutralize_pygsti_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.chdir(tmp_path)
    found = pygsti_adapter.discover_pygsti(explicit="prefix/venv/bin/python")
    assert found == str(prefix)
    assert Path(found).is_absolute()


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub pyGSTi venv python is a POSIX script",
)
def test_discover_returns_absolute_prefix_for_relative_env_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pygsti_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(PYGSTI_ENV_VAR, "prefix")
    found = pygsti_adapter.discover_pygsti()
    assert found == str(prefix)
    assert Path(found).is_absolute()


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub pyGSTi venv python is a POSIX script",
)
def test_stub_pygsti_execute_with_relative_explicit_path_passes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end proof of the relative-path fix: executing with a
    relative explicit interpreter must succeed (before the fix it
    failed with FileNotFoundError from the output directory).
    """

    _neutralize_pygsti_discovery(tmp_path, monkeypatch)
    _write_stub_install(tmp_path)
    monkeypatch.chdir(tmp_path)
    adapter = PygstiAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="prefix/venv/bin/python")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


def test_probe_found_after_real_install() -> None:
    """The real isolated install (if present) reports FOUND with 0.10.2."""

    from textlayout.solvers.pygsti_adapter import discover_pygsti, pygsti_version

    prefix = discover_pygsti()
    if prefix is None:
        pytest.skip("no pyGSTi install present")
    assert pygsti_version() == PYGSTI_VERSION


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = PygstiAdapter()
    assert adapter.name == "pygsti"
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


def test_repo_code_never_imports_pygsti() -> None:
    """The adapter must never ``import pygsti``: only the generated
    driver, running under the isolated venv python, touches the
    upstream package. A top-level ``import pygsti`` in repository code
    would break ``import textlayout`` on machines without the install.
    The driver source is a string constant, not an import, so the
    check parses the module AST and looks at real import statements.
    """

    import ast

    adapter_path = ROOT / "src/textlayout/solvers/pygsti_adapter.py"
    tree = ast.parse(adapter_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name != "pygsti" for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            assert node.module != "pygsti"
    # The driver source mentions the import (it runs in the venv).
    from textlayout.solvers.pygsti_adapter import _driver_source

    assert "import pygsti" in _driver_source()


def test_absent_install_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pygsti_discovery(tmp_path, monkeypatch)
    adapter = PygstiAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.solver == "pygsti"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["quantity_evidence"] is None


def test_prepare_refuses_existing_directory(tmp_path: Path) -> None:
    out = tmp_path / "probe-run"
    out.mkdir()
    result = PygstiAdapter().prepare(**_spec_kwargs(), output_dir=out)
    assert result.status == "failed"
    assert "already exists" in result.reason


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pygsti_discovery(tmp_path, monkeypatch)
    adapter = PygstiAdapter()
    prepared = SimulationResult(
        status="prepared", solver="pygsti", readiness_level=2, reason="stub"
    )
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Analytic truth and series validation ------------------------------------


def test_analytic_probabilities_are_the_ladder_truth() -> None:
    # Empty circuit: |0> stays |0>.
    assert analytic_probabilities(()) == (1.0, 0.0)
    # One pi/2 X rotation: equal superposition.
    assert analytic_probabilities(("Gxpi2",)) == pytest.approx((0.5, 0.5), abs=1e-15)
    # Two pi/2 X rotations: pi flip to |1> (the evidence quantity).
    assert analytic_probabilities(("Gxpi2", "Gxpi2")) == pytest.approx((0.0, 1.0), abs=1e-15)
    # Three pi/2 X rotations: 3pi/2, back to equal superposition.
    assert analytic_probabilities(("Gxpi2", "Gxpi2", "Gxpi2")) == pytest.approx(
        (0.5, 0.5), abs=1e-15
    )
    # One pi/2 Y rotation: equal superposition.
    assert analytic_probabilities(("Gypi2",)) == pytest.approx((0.5, 0.5), abs=1e-15)
    # pi/2 X then pi/2 Y: also equal superposition.
    assert analytic_probabilities(("Gxpi2", "Gypi2")) == pytest.approx((0.5, 0.5), abs=1e-15)


def test_canonical_series_matches_the_analytic_truth() -> None:
    payload = _canonical_probabilities_payload()
    assert payload["solver"] == "probabilities"
    assert len(payload["circuits"]) == len(LADDER)
    assert len(payload["probabilities"]) == len(LADDER)
    # The canonical series is exactly analytic: zero error by construction.
    series = PygstiProbabilities(
        solver="probabilities",
        circuits=tuple(tuple(gates) for gates in payload["circuits"]),
        probabilities=tuple((entry["0"], entry["1"]) for entry in payload["probabilities"]),
    )
    assert max_probability_error(series) == 0.0
    assert series.probabilities[TWO_GATE_INDEX] == pytest.approx((0.0, 1.0), abs=1e-15)


def test_max_probability_error_detects_a_shifted_series() -> None:
    payload = _canonical_probabilities_payload()
    payload["probabilities"][TWO_GATE_INDEX] = {"0": 1.0, "1": 0.0}
    series = PygstiProbabilities(
        solver="probabilities",
        circuits=tuple(tuple(gates) for gates in payload["circuits"]),
        probabilities=tuple((entry["0"], entry["1"]) for entry in payload["probabilities"]),
    )
    assert max_probability_error(series) == pytest.approx(1.0)


def test_max_probabilities_difference_is_zero_for_identical_series() -> None:
    first = PygstiProbabilities(
        solver="probabilities",
        circuits=LADDER,
        probabilities=tuple((entry["0"], entry["1"]) for entry in _canonical_probabilities()),
    )
    second = PygstiProbabilities(
        solver="superoperator",
        circuits=LADDER,
        probabilities=tuple((entry["0"], entry["1"]) for entry in _canonical_probabilities()),
    )
    assert max_probabilities_difference(first, second) == 0.0


def test_series_validation_rejects_wrong_ladder(tmp_path: Path) -> None:
    payload = _canonical_probabilities_payload()
    payload["circuits"] = payload["circuits"][:-1]
    payload["probabilities"] = payload["probabilities"][:-1]
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="wrong ladder"):
        read_pygsti_probabilities(path)


def test_series_validation_rejects_unknown_gate(tmp_path: Path) -> None:
    payload = _canonical_probabilities_payload()
    payload["circuits"][1] = ["Gzpi2"]
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="unknown gate label"):
        read_pygsti_probabilities(path)


def test_series_validation_rejects_pair_not_summing_to_one(tmp_path: Path) -> None:
    payload = _canonical_probabilities_payload()
    payload["probabilities"][0] = {"0": 0.6, "1": 0.6}
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="not summing to 1"):
        read_pygsti_probabilities(path)


def test_default_input_is_the_predeclared_ladder_case() -> None:
    inputs = default_input()
    assert inputs.modelpack == MODELPACK
    assert inputs.circuits == LADDER
    assert inputs.gate_max_abs_probability_error == GATE_MAX_ABS_PROBABILITY_ERROR
    assert inputs.gate_max_abs_cross_error == GATE_MAX_ABS_CROSS_ERROR


def test_input_rejects_wrong_modelpack() -> None:
    with pytest.raises(ValueError, match="modelpack must be smq1Q_XY"):
        PygstiInput(modelpack="smq1Q_XYI")


def test_input_rejects_wrong_ladder() -> None:
    with pytest.raises(ValueError, match="circuits must be the predeclared"):
        PygstiInput(circuits=((), ("Gxpi2",)))


def test_driver_source_is_self_contained() -> None:
    from textlayout.solvers.pygsti_adapter import _driver_source

    source = _driver_source()
    assert "import pygsti" in source
    assert "from textlayout" not in source
    assert "import textlayout" not in source
    assert "smq1Q_XY" in source
    assert "probabilities" in source
    assert "to_dense" in source
    compile(source, "run_pygsti_probe.py", "exec")


def test_driver_source_has_no_unused_imports() -> None:
    """Every module the generated driver imports must be used in it,
    and every variable it assigns must be read back: CI runs ``ruff
    check .`` over the committed driver file, so dead imports (or dead
    reads) in the driver string fail the whole test matrix (the QuTiP
    PR #143 lesson: unused ``math`` import + unused ``text`` read).
    """

    import ast

    from textlayout.solvers.pygsti_adapter import _driver_source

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
    # ``_`` is the conventional throwaway (ruff exempts it too); the
    # control-mode comprehension ``[[] for _ in circuits]`` is the one use.
    assert stored - {"_"} <= used, (
        f"assigned-but-unused driver names: {sorted(stored - used - {'_'})}"
    )


# --- Assessment --------------------------------------------------------------


def _write_canonical_files(tmp_path: Path) -> Path:
    """Write the canonical series + run record for direct assessment tests."""

    directory = tmp_path / "canonical"
    directory.mkdir()
    for filename, payload in (
        ("pygsti_probabilities.json", _canonical_probabilities_payload()),
        (
            "pygsti_crosscheck.json",
            _canonical_probabilities_payload(solver="superoperator"),
        ),
    ):
        (directory / filename).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    (directory / "pygsti_run.json").write_text(
        json.dumps(_canonical_run_record(), indent=2) + "\n", encoding="utf-8"
    )
    return directory


def test_assessment_accepts_canonical_run(tmp_path: Path) -> None:
    directory = _write_canonical_files(tmp_path)
    assessment = assess_pygsti_run(
        _canonical_run_record(),
        directory / "pygsti_probabilities.json",
        directory / "pygsti_crosscheck.json",
    )
    assert assessment.all_gates_pass is True
    assert assessment.version_ok is True
    assert assessment.model_ok is True
    assert assessment.ladder_ok is True
    assert assessment.primary_max_abs_error == 0.0
    assert assessment.cross_max_abs_error == 0.0
    assert assessment.p1_after_two_gx == pytest.approx(1.0, abs=1e-15)


def test_assessment_rejects_tampered_series(tmp_path: Path) -> None:
    """A probability series with one wrong value must fail even though
    the record still claims success.
    """

    directory = _write_canonical_files(tmp_path)
    payload = _canonical_probabilities_payload()
    payload["probabilities"][TWO_GATE_INDEX] = {"0": 1.0, "1": 0.0}
    (directory / "pygsti_probabilities.json").write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
    )
    assessment = assess_pygsti_run(
        _canonical_run_record(),
        directory / "pygsti_probabilities.json",
        directory / "pygsti_crosscheck.json",
    )
    assert assessment.all_gates_pass is False
    assert assessment.primary_max_abs_error == pytest.approx(1.0)
    assert assessment.cross_max_abs_error == pytest.approx(1.0)


def test_assessment_rejects_crosscheck_mismatch(tmp_path: Path) -> None:
    """A cross-check series that disagrees with the primary must fail
    even though each series alone is in tolerance: shift the primary
    by +6e-10 and the cross-check by -6e-10 on one entry, so each
    stays within the 1e-9 analytic gate while the two differ by 1.2e-9.
    """

    directory = _write_canonical_files(tmp_path)
    primary_payload = _canonical_probabilities_payload()
    primary_payload["probabilities"][1] = {"0": 0.5 + 6e-10, "1": 0.5 - 6e-10}
    (directory / "pygsti_probabilities.json").write_text(
        json.dumps(primary_payload, indent=2) + "\n", encoding="utf-8"
    )
    crosscheck_payload = _canonical_probabilities_payload(solver="superoperator")
    crosscheck_payload["probabilities"][1] = {"0": 0.5 - 6e-10, "1": 0.5 + 6e-10}
    (directory / "pygsti_crosscheck.json").write_text(
        json.dumps(crosscheck_payload, indent=2) + "\n", encoding="utf-8"
    )
    assessment = assess_pygsti_run(
        _canonical_run_record(),
        directory / "pygsti_probabilities.json",
        directory / "pygsti_crosscheck.json",
    )
    assert assessment.all_gates_pass is False
    assert assessment.primary_max_abs_error == pytest.approx(6e-10)
    assert assessment.cross_max_abs_error == pytest.approx(1.2e-9)


def test_assessment_rejects_wrong_version(tmp_path: Path) -> None:
    directory = _write_canonical_files(tmp_path)
    assessment = assess_pygsti_run(
        _canonical_run_record(version="0.10.1"),
        directory / "pygsti_probabilities.json",
        directory / "pygsti_crosscheck.json",
    )
    assert assessment.all_gates_pass is False
    assert assessment.version_ok is False


def test_assessment_rejects_wrong_truth(tmp_path: Path) -> None:
    directory = _write_canonical_files(tmp_path)
    record = _canonical_run_record()
    record["truth"]["modelpack"] = "smq1Q_XYI"
    assessment = assess_pygsti_run(
        record,
        directory / "pygsti_probabilities.json",
        directory / "pygsti_crosscheck.json",
    )
    assert assessment.all_gates_pass is False
    assert assessment.model_ok is False


def test_control_assessment_detects_no_gates(tmp_path: Path) -> None:
    directory = _write_canonical_files(tmp_path)
    control_path = tmp_path / "pygsti_control_probabilities.json"
    control_path.write_text(
        json.dumps(_canonical_control_payload(), indent=2) + "\n", encoding="utf-8"
    )
    assessment = assess_pygsti_control_run(
        _canonical_control_record(),
        control_path,
        directory / "pygsti_probabilities.json",
    )
    assert assessment.control_detected is True
    assert assessment.control_matches_no_gates_truth is True
    assert assessment.series_differs_from_probe is True
    assert assessment.max_abs_difference_from_probe == pytest.approx(1.0)
    assert assessment.max_abs_error_vs_no_gates_truth == 0.0


def test_control_assessment_rejects_clean_control(tmp_path: Path) -> None:
    """A control series that is just the probe ladder must not detect."""

    directory = _write_canonical_files(tmp_path)
    control_path = tmp_path / "pygsti_control_probabilities.json"
    control_path.write_text(
        json.dumps(_canonical_probabilities_payload(), indent=2) + "\n",
        encoding="utf-8",
    )
    assessment = assess_pygsti_control_run(
        _canonical_control_record(),
        control_path,
        directory / "pygsti_probabilities.json",
    )
    assert assessment.control_detected is False
    assert assessment.series_differs_from_probe is False


# --- Stub execution ----------------------------------------------------------


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub pyGSTi venv python is a POSIX script",
)
def test_stub_pygsti_execute_path_passes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pygsti_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(PYGSTI_ENV_VAR, str(prefix))
    adapter = PygstiAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["primary_max_abs_error"] == 0.0
    assert result.extracted_quantities["cross_max_abs_error"] == 0.0
    assert result.extracted_quantities["p1_after_two_gx"] == pytest.approx(1.0, abs=1e-15)
    assert result.extracted_quantities["p1_comparison"]["within_tolerance"] is True
    assert result.physics_verified is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity_evidence"] is not None
    assert evidence["quantity_evidence"]["extracted_value"] == pytest.approx(1.0, abs=1e-15)


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub pyGSTi venv python is a POSIX script",
)
def test_stub_pygsti_control_run_detects_no_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pygsti_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(PYGSTI_ENV_VAR, str(prefix))
    adapter = PygstiAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    # The control is a separate driver invocation, as in the evidence run.
    from textlayout.solvers.pygsti_adapter import pygsti_python

    python = pygsti_python()
    assert python is not None
    control = subprocess.run(
        [python, "run_pygsti_probe.py", "pygsti_smoke_input.json", "control-no-gates"],
        cwd=tmp_path / "probe-run",
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert control.returncode == 0
    out = tmp_path / "probe-run"
    record = json.loads((out / "pygsti_control_run.json").read_bytes())
    assessment = assess_pygsti_control_run(
        record,
        out / "pygsti_control_probabilities.json",
        out / "pygsti_probabilities.json",
    )
    assert assessment.control_detected is True


def test_verify_rejects_fabricated_pass_without_backing_evidence() -> None:
    adapter = PygstiAdapter()
    fabricated = SimulationResult(
        status="executed",
        solver="pygsti",
        readiness_level=4,
        reason="fabricated",
        extracted_quantities={"all_gates_pass": True},
        target_comparison=target_comparison(1.0, 1.0, 1e-7, "P(1) after Gxpi2 x2"),
    )
    assert adapter.verify(fabricated) is False
    evidence = adapter.to_evidence(fabricated)
    assert evidence["status"] == "SIMULATION_INVALID"


def test_verify_rejects_pass_without_retained_outputs(tmp_path: Path) -> None:
    adapter = PygstiAdapter()
    result = SimulationResult(
        status="executed",
        solver="pygsti",
        readiness_level=4,
        reason="fabricated",
        output_dir=tmp_path,
        extracted_quantities={
            "all_gates_pass": True,
            "p1_after_two_gx": 1.0,
            "p1_comparison": target_comparison(1.0, 1.0, 1e-7, "P(1) after Gxpi2 x2"),
        },
        target_comparison=target_comparison(1.0, 1.0, 1e-7, "P(1) after Gxpi2 x2"),
    )
    assert adapter.verify(result) is False


def test_verify_rejects_pass_with_p1_out_of_tolerance() -> None:
    adapter = PygstiAdapter()
    result = SimulationResult(
        status="executed",
        solver="pygsti",
        readiness_level=4,
        reason="fabricated",
        extracted_quantities={
            "all_gates_pass": True,
            "p1_after_two_gx": 0.5,
            "p1_comparison": target_comparison(0.5, 1.0, 1e-7, "P(1) after Gxpi2 x2"),
        },
        target_comparison=target_comparison(0.5, 1.0, 1e-7, "P(1) after Gxpi2 x2"),
    )
    assert adapter.verify(result) is False


def test_verify_recomputes_p1_gate_instead_of_trusting_the_flag() -> None:
    """A supplied comparison flag saying within_tolerance must not
    verify when the extracted P(1) itself is out of tolerance.
    """

    adapter = PygstiAdapter()
    result = SimulationResult(
        status="executed",
        solver="pygsti",
        readiness_level=4,
        reason="fabricated",
        extracted_quantities={
            "all_gates_pass": True,
            "p1_after_two_gx": 0.9,
            "p1_comparison": target_comparison(1.0, 1.0, 1e-7, "P(1) after Gxpi2 x2"),
        },
        target_comparison=target_comparison(1.0, 1.0, 1e-7, "P(1) after Gxpi2 x2"),
    )
    assert adapter.verify(result) is False


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub pyGSTi venv python is a POSIX script",
)
def test_stub_pygsti_gate_failure_is_not_physics_verified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pygsti_discovery(tmp_path, monkeypatch)
    bad_probabilities = _canonical_probabilities_payload()
    bad_probabilities["probabilities"][TWO_GATE_INDEX] = {"0": 1.0, "1": 0.0}
    prefix = _write_stub_install(tmp_path, probabilities_payload=bad_probabilities)
    monkeypatch.setenv(PYGSTI_ENV_VAR, str(prefix))
    adapter = PygstiAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.extracted_quantities["p1_after_two_gx"] == pytest.approx(0.0)
    assert result.extracted_quantities["primary_max_abs_error"] == pytest.approx(1.0)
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
    reason="stub pyGSTi venv python is a POSIX script",
)
def test_stub_pygsti_failing_run_is_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _neutralize_pygsti_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path, failing=True)
    monkeypatch.setenv(PYGSTI_ENV_VAR, str(prefix))
    adapter = PygstiAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "return code 3" in result.reason


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub pyGSTi venv python is a POSIX script",
)
def test_stub_pygsti_tampered_truth_fails_gate_not_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pygsti_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path, version="0.10.1")
    monkeypatch.setenv(PYGSTI_ENV_VAR, str(prefix))
    adapter = PygstiAdapter()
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
        pytest.skip("retained pyGSTi evidence not present")
    assessment = PygstiAdapter().parse(RETAINED_DIR)
    assert assessment.all_gates_pass is True
    assert assessment.version_ok is True
    assert assessment.model_ok is True
    assert assessment.ladder_ok is True
    assert assessment.primary_max_abs_error <= GATE_MAX_ABS_PROBABILITY_ERROR
    assert assessment.cross_max_abs_error <= GATE_MAX_ABS_CROSS_ERROR
    assert assessment.p1_after_two_gx == pytest.approx(1.0, abs=1e-9)


def test_retained_control_run_detects_fault() -> None:
    if not RETAINED_CONTROL.is_file():
        pytest.skip("retained pyGSTi control evidence not present")
    record = json.loads(RETAINED_CONTROL.read_bytes())
    assessment = assess_pygsti_control_run(record, RETAINED_CONTROL_SERIES, RETAINED_PROBABILITIES)
    assert assessment.control_detected is True
    assert assessment.series_differs_from_probe is True
    assert assessment.max_abs_difference_from_probe == pytest.approx(1.0, abs=1e-9)


def test_retained_series_roundtrips_through_parser() -> None:
    if not RETAINED_PROBABILITIES.is_file():
        pytest.skip("retained pyGSTi evidence not present")
    primary = read_pygsti_probabilities(RETAINED_PROBABILITIES)
    crosscheck = read_pygsti_probabilities(RETAINED_CROSSCHECK)
    assert primary.solver == "probabilities"
    assert crosscheck.solver == "superoperator"
    assert primary.circuits == crosscheck.circuits == LADDER
    assert len(primary.probabilities) == len(LADDER)
    assert max_probabilities_difference(primary, crosscheck) <= GATE_MAX_ABS_CROSS_ERROR
    assert max_probability_error(primary) <= GATE_MAX_ABS_PROBABILITY_ERROR


# --- Live (opt-in) ---------------------------------------------------------------


@pytest.mark.skipif(
    os.environ.get("TEXTLAYOUT_PYGSTI_LIVE") != "1",
    reason="live pyGSTi test runs only with TEXTLAYOUT_PYGSTI_LIVE=1",
)
def test_live_pygsti_execute_path_passes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from textlayout.solvers.pygsti_adapter import discover_pygsti

    if discover_pygsti() is None:
        pytest.skip("no pyGSTi install present")
    monkeypatch.delenv(PYGSTI_ENV_VAR, raising=False)
    adapter = PygstiAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["primary_max_abs_error"] <= (GATE_MAX_ABS_PROBABILITY_ERROR)
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
