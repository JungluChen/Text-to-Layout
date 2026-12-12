"""Mitiq typed adapter: absent-tool honesty, ZNE execution, reference.

The deterministic tests run without Mitiq installed: they exercise the
missing-install path, the strict run-record assessment, the adapter's
run path behind a stub venv ``python`` that writes canned analytic ZNE
values plus ``mitiq_run.json``, the analytic ``<Z>`` truth, the values
validation, and the probe spec. The stub is a POSIX script, so the
stub-execution tests skip on Windows. The live test runs the adapter
against the real pinned Mitiq 1.1.0 isolated install; it runs only with
TEXTLAYOUT_MITIQ_LIVE=1 and skips (never fails) when the install is
absent.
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
from textlayout.solvers import mitiq_adapter
from textlayout.solvers.mitiq_adapter import (
    CIRCUIT_GATES,
    CONTROL_GATES,
    CONTROL_Z,
    GATE_MAX_ABS_CROSS_ERROR,
    GATE_MAX_ABS_Z_ERROR,
    GATE_MAX_MITIGATED_ERROR,
    IDEAL_Z,
    MITIQ_ENV_VAR,
    MITIQ_VERSION,
    NOISE_P,
    SCALE_FACTORS,
    MitiqAdapter,
    MitiqInput,
    assess_mitiq_control_run,
    assess_mitiq_run,
    default_input,
    read_mitiq_zne,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_DIR = ROOT / "docs/progress/evidence/2026-12-10-205100"
RETAINED_RUN = RETAINED_DIR / "mitiq_run.json"
RETAINED_VALUES = RETAINED_DIR / "mitiq_zne.json"
RETAINED_CONTROL = RETAINED_DIR / "mitiq_control_run.json"
RETAINED_CONTROL_VALUES = RETAINED_DIR / "mitiq_control_zne.json"


def _canonical_values() -> dict[str, float]:
    """The measured probe values (noiseless entries exact, noisy measured)."""

    return {
        "unmitigated_noiseless": -1.0,
        "richardson_noiseless": -0.9999999999999977,
        "linear_noiseless": -0.9999999999999997,
        "unmitigated_noisy": -0.9333333075046539,
        "linear_noisy": -1.013530785838763,
        "richardson_noisy": -0.8130370900034894,
    }


def _canonical_values_payload(
    mode: str = "probe",
    values: dict[str, float] | None = None,
) -> dict:
    circuit = list(CIRCUIT_GATES) if mode == "probe" else list(CONTROL_GATES)
    if values is None:
        values = (
            _canonical_values()
            if mode == "probe"
            else {
                "unmitigated_noiseless": 1.0,
                "richardson_noiseless": 0.9999999999999977,
                "linear_noiseless": 0.9999999999999997,
            }
        )
    return {
        "schema": "textlayout.mitiq-zne.v1",
        "mode": mode,
        "circuit": circuit,
        "values": values,
        "noise_p": NOISE_P,
        "scale_factors": list(SCALE_FACTORS),
    }


def _canonical_run_record(*, version: str = MITIQ_VERSION) -> dict:
    return {
        "schema": "textlayout.mitiq-run.v1",
        "mode": "probe",
        "engine": "Mitiq ZNE (Richardson primary, Linear cross-check, fold_all) of <Z> for one X gate",
        "mitiq_version": version,
        "circuit": {"gates": list(CIRCUIT_GATES), "ideal_z": IDEAL_Z},
        "truth": {
            "circuit_gates": list(CIRCUIT_GATES),
            "control_gates": list(CONTROL_GATES),
            "ideal_z": IDEAL_Z,
            "control_z": CONTROL_Z,
            "noise_p": NOISE_P,
            "scale_factors": list(SCALE_FACTORS),
        },
        "values": {
            "file": "mitiq_zne.json",
            "bytes": 0,
            "sha256": "0" * 64,
        },
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": 3.5,
            "zne_runtime_seconds": 0.5,
            "noisy_runtime_seconds": 0.3,
        },
        "gates": {"max_abs_z_error": GATE_MAX_ABS_Z_ERROR},
    }


def _canonical_control_record() -> dict:
    record = _canonical_run_record()
    record["mode"] = "control-identity"
    record["engine"] = "Mitiq ZNE of <Z> for the identity-gate control"
    record["circuit"] = {"gates": list(CONTROL_GATES), "ideal_z": CONTROL_Z}
    return record


def _neutralize_mitiq_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient Mitiq discovery surface for hermetic tests.

    Mitiq is discovered from ``TEXTLAYOUT_MITIQ``, the ``mitiq-smoke``
    launcher on ``PATH``/``.tools``/``$HOME/.cache/textlayout-*``, and
    the in-process ``mitiq`` import fallback. All are neutralized here;
    the hermetic tests below must not depend on a Mitiq install that
    happens to be present on the machine running the suite.
    """

    monkeypatch.delenv(MITIQ_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path))
    # ``_locate_mitiq`` also consults $HOME/.cache/textlayout-*;
    # point HOME at the empty tmp dir so a real install on the test
    # machine cannot leak into the hermetic tests (USERPROFILE covers
    # Windows).
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(mitiq_adapter, "_current_interpreter_has_mitiq", lambda: False)


def _write_stub_install(
    tmp_path: Path,
    *,
    failing: bool = False,
    version: str | None = None,
    values_payload: dict | None = None,
) -> Path:
    """Write a stub isolated Mitiq install under ``tmp_path/prefix``.

    Layout mirrors the real install: ``prefix/venv/bin/python`` (a
    script that answers the ``importlib.metadata`` version probe with
    ``1.1.0`` and, when invoked on the driver, writes the canned ZNE
    values plus ``mitiq_run.json``) and ``prefix/bin/mitiq-smoke``.
    Returns the prefix path; point ``TEXTLAYOUT_MITIQ`` at it.
    ``version`` overrides the version recorded in the run record
    (default: the canonical value); use it to drive invalid-truth
    paths through ``execute()``. ``values_payload`` overrides the
    canned values (default: the canonical values); use it to drive a
    gate failure.
    """

    prefix = tmp_path / "prefix"
    venv_bin = prefix / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    (prefix / "bin").mkdir()
    values = _canonical_values_payload() if values_payload is None else values_payload
    control = _canonical_values_payload(mode="control-identity")
    record = _canonical_run_record(version=MITIQ_VERSION if version is None else version)
    control_record = _canonical_control_record()
    script = (
        # Use the running interpreter as the shebang: the hermetic tests
        # neutralize PATH (so no real Mitiq can leak in), and
        # ``#!/usr/bin/env python3`` cannot resolve python3 under that
        # PATH.
        f"#!{sys.executable}\n"
        '"""Stub Mitiq venv python for adapter tests (never a real solve)."""\n'
        "import json\n"
        "import sys\n"
        "\n"
        f"VALUES = {values!r}\n"
        f"CONTROL = {control!r}\n"
        f"RECORD = {record!r}\n"
        f"CONTROL_RECORD = {control_record!r}\n"
        "\n"
        "\n"
        "def _write_probe():\n"
        "    with open('mitiq_zne.json', 'w', encoding='utf-8') as handle:\n"
        "        json.dump(VALUES, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "    with open('mitiq_run.json', 'w', encoding='utf-8') as handle:\n"
        "        json.dump(RECORD, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "\n"
        "\n"
        "def _write_control():\n"
        "    with open('mitiq_control_zne.json', 'w', encoding='utf-8') as handle:\n"
        "        json.dump(CONTROL, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "    with open('mitiq_control_run.json', 'w', encoding='utf-8') as handle:\n"
        "        json.dump(CONTROL_RECORD, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "\n"
        "\n"
        "if __name__ == '__main__':\n"
        "    args = sys.argv[1:]\n"
        "    if args and args[0] == '-c':\n"
        f"        print('{MITIQ_VERSION}')\n"
        "        raise SystemExit(0)\n"
        f"    if {failing!r}:\n"
        "        print('stub mitiq: simulated failure', file=sys.stderr)\n"
        "        raise SystemExit(3)\n"
        "    if 'control-identity' in args:\n"
        "        _write_control()\n"
        "    else:\n"
        "        _write_probe()\n"
        "    print('mitiq probe: ZNE <Z> X gate')\n"
        "    raise SystemExit(0)\n"
    )
    stub_python = venv_bin / "python"
    stub_python.write_text(script, encoding="utf-8")
    stub_python.chmod(stub_python.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    launcher = prefix / "bin" / "mitiq-smoke"
    launcher.write_text(
        "#!/bin/sh\n"
        f"exec {stub_python} -c "
        '"import importlib.metadata; '
        "print(importlib.metadata.version('mitiq'))\"\n",
        encoding="utf-8",
    )
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return prefix


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``MitiqAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="MitiqProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def _assert_launcher_path(path: str) -> None:
    """Assert ``path`` is a Mitiq probe launcher on either platform.

    POSIX installs use ``$PREFIX/bin/mitiq-smoke``; a Windows install
    uses ``$PREFIX\\Scripts\\mitiq-smoke.exe``. The stub test also
    produces the POSIX layout with Windows separators on a Windows
    runner, so separators are normalized before the suffix check. A
    bare ``endswith("bin/mitiq-smoke")`` fails both Windows forms.
    """

    normalized = path.replace("\\", "/")
    assert normalized.endswith(("bin/mitiq-smoke", "Scripts/mitiq-smoke.exe")), (
        f"expected a mitiq-smoke launcher path, got {path!r}"
    )


@pytest.mark.parametrize(
    "path",
    [
        "/home/runner/prefix/bin/mitiq-smoke",
        r"C:\Users\runner\prefix\bin\mitiq-smoke",
        r"C:\Users\runner\.cache\textlayout-mitiq\Scripts\mitiq-smoke.exe",
    ],
)
def test_launcher_path_accepts_both_platform_layouts(path: str) -> None:
    _assert_launcher_path(path)


def test_launcher_path_rejects_other_executables() -> None:
    with pytest.raises(AssertionError):
        _assert_launcher_path("/home/runner/prefix/bin/mitiq")
    with pytest.raises(AssertionError):
        _assert_launcher_path("/home/runner/prefix/bin/python")


def test_probe_spec_for_mitiq_is_a_module_plus_launcher_probe() -> None:
    spec = load_probe_specs()[50]
    assert spec.modules == ("mitiq",)
    assert spec.executables == ("mitiq-smoke",)
    assert spec.env_var == MITIQ_ENV_VAR
    assert spec.kind == "python+executable"
    assert spec.note is not None and "1.1.0" in spec.note


def test_manifest_install_verifies_universal_wheel_and_python_version() -> None:
    """The pinned wheel is pure Python (py3-none-any), not cp312-only,
    so the install recipe hash-verifies the universal wheel and
    validates the interpreter against requires_python (>=3.11,<3.13)
    before creating the venv.
    """

    manifest = json.loads(
        (ROOT / "docs/integrations/plugins/050-mitiq.json").read_text(encoding="utf-8")
    )
    command = manifest["install"]["command"]
    assert "mitiq-1.1.0-py3-none-any.whl" in command
    assert "353807dfec1ba96c2814d2e6e3b4d2456eb9b37e07facb856f7b5a8bc0d10305" in command
    assert "python3 -m venv" not in command
    venv_at = command.index('"$PY" -m venv')
    assert command.index('case "$PY_VERSION" in 3.11|3.12)') < venv_at
    assert manifest["install"]["integrity"]["wheel_sha256"] == (
        "353807dfec1ba96c2814d2e6e3b4d2456eb9b37e07facb856f7b5a8bc0d10305"
    )


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mitiq_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 50)
    probe = probe_target(target, load_probe_specs()[50], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "python+executable"
    assert "not importable" in probe.detail


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub Mitiq venv python is a POSIX script",
)
def test_probe_reports_found_with_stub_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mitiq_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(MITIQ_ENV_VAR, str(prefix))
    target = next(t for t in load_targets() if t.id == 50)
    probe = probe_target(target, load_probe_specs()[50], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.kind == "python+executable"
    _assert_launcher_path(probe.detail)


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub Mitiq venv python is a POSIX script",
)
def test_discover_accepts_explicit_venv_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit ``<prefix>/venv/bin/python`` discovers the prefix
    (the QuTiP #143 lesson: ascending only two directories lands on
    ``<prefix>/venv`` and rejects a valid install).
    """

    _neutralize_mitiq_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    assert mitiq_adapter.discover_mitiq(explicit=str(prefix / "venv" / "bin" / "python")) == str(
        prefix
    )


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub Mitiq venv python is a POSIX script",
)
def test_discover_accepts_env_var_pointing_at_venv_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mitiq_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(MITIQ_ENV_VAR, str(prefix / "venv" / "bin" / "python"))
    assert mitiq_adapter.discover_mitiq() == str(prefix)


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub Mitiq venv python is a POSIX script",
)
def test_discover_accepts_explicit_venv_python3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``python3`` symlink beside the venv python discovers the
    prefix too (and must not recurse: ``shutil.which`` returns such a
    path unchanged, which used to loop until ``RecursionError``).
    """

    _neutralize_mitiq_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    python3 = prefix / "venv" / "bin" / "python3"
    python3.symlink_to("python")
    assert mitiq_adapter.discover_mitiq(explicit=str(python3)) == str(prefix)


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub Mitiq venv python is a POSIX script",
)
def test_discover_rejects_unrecognized_executable_without_recursing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit executable with any other basename is not a Mitiq
    install: discovery returns None instead of recursing forever.
    """

    _neutralize_mitiq_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    other = prefix / "venv" / "bin" / "activate"
    other.write_text("#!/bin/sh\n", encoding="utf-8")
    other.chmod(other.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    assert mitiq_adapter.discover_mitiq(explicit=str(other)) is None


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub Mitiq venv python is a POSIX script",
)
def test_discover_returns_absolute_prefix_for_relative_explicit_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative explicit prefix or interpreter must come back
    absolute (the pyGSTi #144 lesson: a relative interpreter path
    passes the version probe but fails in ``execute()`` with
    ``FileNotFoundError`` from the output directory).
    """

    _neutralize_mitiq_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.chdir(tmp_path)
    found = mitiq_adapter.discover_mitiq(explicit="prefix/venv/bin/python")
    assert found == str(prefix)
    assert Path(found).is_absolute()


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub Mitiq venv python is a POSIX script",
)
def test_discover_returns_absolute_prefix_for_relative_env_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mitiq_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(MITIQ_ENV_VAR, "prefix")
    found = mitiq_adapter.discover_mitiq()
    assert found == str(prefix)
    assert Path(found).is_absolute()


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub Mitiq venv python is a POSIX script",
)
def test_stub_mitiq_execute_with_relative_explicit_path_passes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end proof of the relative-path fix: executing with a
    relative explicit interpreter must succeed.
    """

    _neutralize_mitiq_discovery(tmp_path, monkeypatch)
    _write_stub_install(tmp_path)
    monkeypatch.chdir(tmp_path)
    adapter = MitiqAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="prefix/venv/bin/python")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


def test_probe_found_after_real_install() -> None:
    """The real isolated install (if present) reports FOUND with 1.1.0."""

    from textlayout.solvers.mitiq_adapter import discover_mitiq, mitiq_version

    prefix = discover_mitiq()
    if prefix is None:
        pytest.skip("no Mitiq install present")
    assert mitiq_version() == MITIQ_VERSION


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = MitiqAdapter()
    assert adapter.name == "mitiq"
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


def test_repo_code_never_imports_mitiq() -> None:
    """The adapter must never ``import mitiq``: only the generated
    driver, running under the isolated venv python, touches the
    upstream package. A top-level ``import mitiq`` in repository code
    would break ``import textlayout`` on machines without the install
    -- and, for this GPL-3.0 tool, would also blur the external-process
    license boundary. The driver source is a string constant, not an
    import, so the check parses the module AST and looks at real import
    statements.
    """

    import ast

    adapter_path = ROOT / "src/textlayout/solvers/mitiq_adapter.py"
    tree = ast.parse(adapter_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name != "mitiq" for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            assert node.module != "mitiq"
    # The driver source mentions the import (it runs in the venv).
    from textlayout.solvers.mitiq_adapter import _driver_source

    assert "import mitiq" in _driver_source()


def test_absent_install_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mitiq_discovery(tmp_path, monkeypatch)
    adapter = MitiqAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.solver == "mitiq"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["quantity_evidence"] is None


def test_prepare_refuses_existing_directory(tmp_path: Path) -> None:
    out = tmp_path / "probe-run"
    out.mkdir()
    result = MitiqAdapter().prepare(**_spec_kwargs(), output_dir=out)
    assert result.status == "failed"
    assert "already exists" in result.reason


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mitiq_discovery(tmp_path, monkeypatch)
    adapter = MitiqAdapter()
    prepared = SimulationResult(status="prepared", solver="mitiq", readiness_level=2, reason="stub")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Analytic truth and values validation ------------------------------------


def test_canonical_values_match_the_analytic_truth() -> None:
    values = _canonical_values()
    # Noiseless entries are the exact analytic -1 (X flips |0> to |1>).
    assert values["unmitigated_noiseless"] == IDEAL_Z
    assert values["richardson_noiseless"] == pytest.approx(IDEAL_Z, abs=1e-9)
    assert values["linear_noiseless"] == pytest.approx(IDEAL_Z, abs=1e-9)
    # The noisy Linear mitigation improves on the unmitigated value.
    unmitigated_error = abs(values["unmitigated_noisy"] - IDEAL_Z)
    mitigated_error = abs(values["linear_noisy"] - IDEAL_Z)
    assert mitigated_error < unmitigated_error
    assert mitigated_error <= GATE_MAX_MITIGATED_ERROR


def test_values_validation_rejects_wrong_circuit(tmp_path: Path) -> None:
    payload = _canonical_values_payload()
    payload["circuit"] = ["I"]
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="wrong circuit"):
        read_mitiq_zne(path)


def test_values_validation_rejects_missing_noisy_values(tmp_path: Path) -> None:
    payload = _canonical_values_payload()
    del payload["values"]["linear_noisy"]
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="wrong values"):
        read_mitiq_zne(path)


def test_values_validation_rejects_wrong_noise_p(tmp_path: Path) -> None:
    payload = _canonical_values_payload()
    payload["noise_p"] = 0.1
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="wrong noise_p"):
        read_mitiq_zne(path)


def test_default_input_is_the_predeclared_zne_case() -> None:
    inputs = default_input()
    assert inputs.circuit_gates == CIRCUIT_GATES
    assert inputs.control_gates == CONTROL_GATES
    assert inputs.ideal_z == IDEAL_Z
    assert inputs.control_z == CONTROL_Z
    assert inputs.noise_p == NOISE_P
    assert inputs.scale_factors == SCALE_FACTORS
    assert inputs.gate_max_abs_z_error == GATE_MAX_ABS_Z_ERROR
    assert inputs.gate_max_mitigated_error == GATE_MAX_MITIGATED_ERROR


def test_input_rejects_wrong_circuit() -> None:
    with pytest.raises(ValueError, match="circuit_gates must be"):
        MitiqInput(circuit_gates=("X", "X"))


def test_input_rejects_wrong_scale_factors() -> None:
    with pytest.raises(ValueError, match="scale_factors must be"):
        MitiqInput(scale_factors=(1.0, 2.0, 4.0))


def test_driver_source_is_self_contained() -> None:
    from textlayout.solvers.mitiq_adapter import _driver_source

    source = _driver_source()
    assert "import mitiq" in source
    assert "from textlayout" not in source
    assert "import textlayout" not in source
    assert "execute_with_zne" in source
    assert "fold_all" in source
    assert "DensityMatrixSimulator" in source
    compile(source, "run_mitiq_probe.py", "exec")


def test_driver_source_has_no_unused_imports() -> None:
    """Every module the generated driver imports must be used in it,
    and every variable it assigns must be read back: CI runs ``ruff
    check .`` over the committed driver file, so dead imports (or dead
    reads) in the driver string fail the whole test matrix (the QuTiP
    PR #143 lesson: unused ``math`` import + unused ``text`` read).
    """

    import ast

    from textlayout.solvers.mitiq_adapter import _driver_source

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
    # ``_`` is the conventional throwaway (ruff exempts it too).
    assert stored - {"_"} <= used, (
        f"assigned-but-unused driver names: {sorted(stored - used - {'_'})}"
    )


# --- Assessment --------------------------------------------------------------


def _write_canonical_files(tmp_path: Path) -> Path:
    """Write the canonical values + run record for direct assessment tests."""

    directory = tmp_path / "canonical"
    directory.mkdir()
    (directory / "mitiq_zne.json").write_text(
        json.dumps(_canonical_values_payload(), indent=2) + "\n", encoding="utf-8"
    )
    (directory / "mitiq_run.json").write_text(
        json.dumps(_canonical_run_record(), indent=2) + "\n", encoding="utf-8"
    )
    return directory


def test_assessment_accepts_canonical_run(tmp_path: Path) -> None:
    directory = _write_canonical_files(tmp_path)
    assessment = assess_mitiq_run(
        _canonical_run_record(),
        directory / "mitiq_zne.json",
    )
    assert assessment.all_gates_pass is True
    assert assessment.version_ok is True
    assert assessment.model_ok is True
    assert assessment.richardson_max_abs_error == pytest.approx(2.3e-15, abs=1e-16)
    assert assessment.linear_max_abs_error == pytest.approx(3e-16, abs=1e-16)
    assert assessment.cross_max_abs_error == pytest.approx(2.0e-15, abs=1e-16)
    assert assessment.mitigation_improves is True
    assert assessment.mitigated_noisy_error == pytest.approx(0.013530785838763)
    assert assessment.richardson_noiseless == pytest.approx(IDEAL_Z, abs=1e-9)


def test_assessment_rejects_tampered_values(tmp_path: Path) -> None:
    """A values record with the Richardson value moved to 0 must fail
    even though the record still claims success.
    """

    directory = _write_canonical_files(tmp_path)
    payload = _canonical_values_payload()
    payload["values"]["richardson_noiseless"] = 0.0
    (directory / "mitiq_zne.json").write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
    )
    assessment = assess_mitiq_run(
        _canonical_run_record(),
        directory / "mitiq_zne.json",
    )
    assert assessment.all_gates_pass is False
    assert assessment.richardson_max_abs_error == pytest.approx(1.0)


def test_assessment_rejects_mitigation_that_does_not_improve(tmp_path: Path) -> None:
    """A mitigated value worse than the unmitigated one must fail the
    mitigation gate even though the noiseless entries are exact.
    """

    directory = _write_canonical_files(tmp_path)
    payload = _canonical_values_payload()
    # Richardson's noisy value is worse than unmitigated; pretend Linear did the same.
    payload["values"]["linear_noisy"] = payload["values"]["richardson_noisy"]
    (directory / "mitiq_zne.json").write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
    )
    assessment = assess_mitiq_run(
        _canonical_run_record(),
        directory / "mitiq_zne.json",
    )
    assert assessment.all_gates_pass is False
    assert assessment.mitigation_improves is False


def test_assessment_rejects_wrong_version(tmp_path: Path) -> None:
    directory = _write_canonical_files(tmp_path)
    assessment = assess_mitiq_run(
        _canonical_run_record(version="1.0.0"),
        directory / "mitiq_zne.json",
    )
    assert assessment.all_gates_pass is False
    assert assessment.version_ok is False


def test_assessment_rejects_wrong_truth(tmp_path: Path) -> None:
    directory = _write_canonical_files(tmp_path)
    record = _canonical_run_record()
    record["truth"]["noise_p"] = 0.1
    assessment = assess_mitiq_run(
        record,
        directory / "mitiq_zne.json",
    )
    assert assessment.all_gates_pass is False
    assert assessment.model_ok is False


def test_control_assessment_detects_identity(tmp_path: Path) -> None:
    directory = _write_canonical_files(tmp_path)
    control_path = tmp_path / "mitiq_control_zne.json"
    control_path.write_text(
        json.dumps(_canonical_values_payload(mode="control-identity"), indent=2) + "\n",
        encoding="utf-8",
    )
    assessment = assess_mitiq_control_run(
        _canonical_control_record(),
        control_path,
        directory / "mitiq_zne.json",
    )
    assert assessment.control_detected is True
    assert assessment.control_matches_identity_truth is True
    assert assessment.values_differ_from_probe is True
    assert assessment.max_abs_difference_from_probe == pytest.approx(2.0, abs=1e-9)
    assert assessment.max_abs_error_vs_identity_truth == pytest.approx(2.3e-15, abs=1e-16)


def test_control_assessment_rejects_failed_control_run(tmp_path: Path) -> None:
    """A control run that reports failure must not detect, even when
    the retained values are identity-valued (the Codex P2 finding on
    PR #145: execution-status fields were collected but omitted from
    the acceptance condition).
    """

    directory = _write_canonical_files(tmp_path)
    control_path = tmp_path / "mitiq_control_zne.json"
    control_path.write_text(
        json.dumps(_canonical_values_payload(mode="control-identity"), indent=2) + "\n",
        encoding="utf-8",
    )
    record = _canonical_control_record()
    record["results"] = {"return_code": 1, "solver_success": False, "runtime_seconds": 3.5}
    assessment = assess_mitiq_control_run(
        record,
        control_path,
        directory / "mitiq_zne.json",
    )
    assert assessment.control_detected is False
    assert assessment.return_code == 1
    assert assessment.solver_success is False
    # The numerical checks still hold; only the execution gate fails.
    assert assessment.control_matches_identity_truth is True
    assert assessment.values_differ_from_probe is True


def test_assessment_rejects_failed_probe_run(tmp_path: Path) -> None:
    """The probe assessment requires successful execution too: a
    failed run with exact values must not pass the gates.
    """

    directory = _write_canonical_files(tmp_path)
    record = _canonical_run_record()
    record["results"]["return_code"] = 3
    record["results"]["solver_success"] = False
    assessment = assess_mitiq_run(
        record,
        directory / "mitiq_zne.json",
    )
    assert assessment.all_gates_pass is False
    assert assessment.return_code == 3
    assert assessment.solver_success is False


def test_control_assessment_rejects_clean_control(tmp_path: Path) -> None:
    """A control record that is just the probe values must not detect."""

    directory = _write_canonical_files(tmp_path)
    control_path = tmp_path / "mitiq_control_zne.json"
    control_path.write_text(
        json.dumps(_canonical_values_payload(), indent=2) + "\n",
        encoding="utf-8",
    )
    assessment = assess_mitiq_control_run(
        _canonical_control_record(),
        control_path,
        directory / "mitiq_zne.json",
    )
    assert assessment.control_detected is False
    assert assessment.values_differ_from_probe is False


# --- Stub execution ----------------------------------------------------------


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub Mitiq venv python is a POSIX script",
)
def test_stub_mitiq_execute_path_passes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mitiq_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(MITIQ_ENV_VAR, str(prefix))
    adapter = MitiqAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["richardson_max_abs_error"] == pytest.approx(
        2.3e-15, abs=1e-16
    )
    assert result.extracted_quantities["cross_max_abs_error"] == pytest.approx(2.0e-15, abs=1e-16)
    assert result.extracted_quantities["mitigation_improves"] is True
    assert result.extracted_quantities["richardson_noiseless"] == pytest.approx(IDEAL_Z, abs=1e-9)
    assert result.extracted_quantities["z_comparison"]["within_tolerance"] is True
    assert result.physics_verified is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity_evidence"] is not None
    assert evidence["quantity_evidence"]["extracted_value"] == pytest.approx(IDEAL_Z, abs=1e-9)


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub Mitiq venv python is a POSIX script",
)
def test_stub_mitiq_control_run_detects_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mitiq_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(MITIQ_ENV_VAR, str(prefix))
    adapter = MitiqAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    # The control is a separate driver invocation, as in the evidence run.
    from textlayout.solvers.mitiq_adapter import mitiq_python

    python = mitiq_python()
    assert python is not None
    control = subprocess.run(
        [python, "run_mitiq_probe.py", "mitiq_smoke_input.json", "control-identity"],
        cwd=tmp_path / "probe-run",
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert control.returncode == 0
    out = tmp_path / "probe-run"
    record = json.loads((out / "mitiq_control_run.json").read_bytes())
    assessment = assess_mitiq_control_run(
        record,
        out / "mitiq_control_zne.json",
        out / "mitiq_zne.json",
    )
    assert assessment.control_detected is True


def test_verify_rejects_fabricated_pass_without_backing_evidence() -> None:
    adapter = MitiqAdapter()
    fabricated = SimulationResult(
        status="executed",
        solver="mitiq",
        readiness_level=4,
        reason="fabricated",
        extracted_quantities={"all_gates_pass": True},
        target_comparison=target_comparison(-1.0, -1.0, 1e-7, "ZNE <Z> for one X gate"),
    )
    assert adapter.verify(fabricated) is False
    evidence = adapter.to_evidence(fabricated)
    assert evidence["status"] == "SIMULATION_INVALID"


def test_verify_rejects_pass_without_retained_outputs(tmp_path: Path) -> None:
    adapter = MitiqAdapter()
    result = SimulationResult(
        status="executed",
        solver="mitiq",
        readiness_level=4,
        reason="fabricated",
        output_dir=tmp_path,
        extracted_quantities={
            "all_gates_pass": True,
            "richardson_noiseless": -1.0,
            "z_comparison": target_comparison(-1.0, -1.0, 1e-7, "ZNE <Z> for one X gate"),
        },
        target_comparison=target_comparison(-1.0, -1.0, 1e-7, "ZNE <Z> for one X gate"),
    )
    assert adapter.verify(result) is False


def test_verify_rejects_pass_with_z_out_of_tolerance() -> None:
    adapter = MitiqAdapter()
    result = SimulationResult(
        status="executed",
        solver="mitiq",
        readiness_level=4,
        reason="fabricated",
        extracted_quantities={
            "all_gates_pass": True,
            "richardson_noiseless": -0.5,
            "z_comparison": target_comparison(-0.5, -1.0, 1e-7, "ZNE <Z> for one X gate"),
        },
        target_comparison=target_comparison(-0.5, -1.0, 1e-7, "ZNE <Z> for one X gate"),
    )
    assert adapter.verify(result) is False


def test_verify_recomputes_z_gate_instead_of_trusting_the_flag() -> None:
    """A supplied comparison flag saying within_tolerance must not
    verify when the extracted <Z> itself is out of tolerance.
    """

    adapter = MitiqAdapter()
    result = SimulationResult(
        status="executed",
        solver="mitiq",
        readiness_level=4,
        reason="fabricated",
        extracted_quantities={
            "all_gates_pass": True,
            "richardson_noiseless": -0.9,
            "z_comparison": target_comparison(-1.0, -1.0, 1e-7, "ZNE <Z> for one X gate"),
        },
        target_comparison=target_comparison(-1.0, -1.0, 1e-7, "ZNE <Z> for one X gate"),
    )
    assert adapter.verify(result) is False


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub Mitiq venv python is a POSIX script",
)
def test_stub_mitiq_gate_failure_is_not_physics_verified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mitiq_discovery(tmp_path, monkeypatch)
    bad_values = _canonical_values_payload()
    bad_values["values"]["richardson_noiseless"] = 0.0
    prefix = _write_stub_install(tmp_path, values_payload=bad_values)
    monkeypatch.setenv(MITIQ_ENV_VAR, str(prefix))
    adapter = MitiqAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.extracted_quantities["richardson_noiseless"] == pytest.approx(0.0)
    assert result.extracted_quantities["richardson_max_abs_error"] == pytest.approx(1.0)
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
    reason="stub Mitiq venv python is a POSIX script",
)
def test_stub_mitiq_failing_run_is_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _neutralize_mitiq_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path, failing=True)
    monkeypatch.setenv(MITIQ_ENV_VAR, str(prefix))
    adapter = MitiqAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "return code 3" in result.reason


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub Mitiq venv python is a POSIX script",
)
def test_stub_mitiq_tampered_truth_fails_gate_not_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mitiq_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path, version="1.0.0")
    monkeypatch.setenv(MITIQ_ENV_VAR, str(prefix))
    adapter = MitiqAdapter()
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
        pytest.skip("retained Mitiq evidence not present")
    assessment = MitiqAdapter().parse(RETAINED_DIR)
    assert assessment.all_gates_pass is True
    assert assessment.version_ok is True
    assert assessment.model_ok is True
    assert assessment.richardson_max_abs_error <= GATE_MAX_ABS_Z_ERROR
    assert assessment.linear_max_abs_error <= GATE_MAX_ABS_Z_ERROR
    assert assessment.cross_max_abs_error <= GATE_MAX_ABS_CROSS_ERROR
    assert assessment.mitigation_improves is True
    assert assessment.mitigated_noisy_error <= GATE_MAX_MITIGATED_ERROR
    assert assessment.richardson_noiseless == pytest.approx(IDEAL_Z, abs=1e-9)


def test_retained_control_run_detects_fault() -> None:
    if not RETAINED_CONTROL.is_file():
        pytest.skip("retained Mitiq control evidence not present")
    record = json.loads(RETAINED_CONTROL.read_bytes())
    assessment = assess_mitiq_control_run(record, RETAINED_CONTROL_VALUES, RETAINED_VALUES)
    assert assessment.control_detected is True
    assert assessment.values_differ_from_probe is True
    assert assessment.max_abs_difference_from_probe == pytest.approx(2.0, abs=1e-9)


def test_retained_series_roundtrips_through_parser() -> None:
    if not RETAINED_VALUES.is_file():
        pytest.skip("retained Mitiq evidence not present")
    probe = read_mitiq_zne(RETAINED_VALUES)
    control = read_mitiq_zne(RETAINED_CONTROL_VALUES)
    assert probe.mode == "probe"
    assert probe.circuit == CIRCUIT_GATES
    assert control.mode == "control-identity"
    assert control.circuit == CONTROL_GATES
    assert probe.values["richardson_noiseless"] == pytest.approx(IDEAL_Z, abs=1e-9)


# --- Live (opt-in) ---------------------------------------------------------------


@pytest.mark.skipif(
    os.environ.get("TEXTLAYOUT_MITIQ_LIVE") != "1",
    reason="live Mitiq test runs only with TEXTLAYOUT_MITIQ_LIVE=1",
)
def test_live_mitiq_execute_path_passes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from textlayout.solvers.mitiq_adapter import discover_mitiq

    if discover_mitiq() is None:
        pytest.skip("no Mitiq install present")
    monkeypatch.delenv(MITIQ_ENV_VAR, raising=False)
    adapter = MitiqAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["richardson_max_abs_error"] <= GATE_MAX_ABS_Z_ERROR
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
