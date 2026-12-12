"""BEMPP typed adapter: absent-tool honesty, sphere execution, reference.

The deterministic tests run without BEMPP installed: they exercise the
missing-install path, the strict run-record assessment, the adapter's
run path behind a stub venv ``python`` that writes a canned run record
derived from the analytic isolated-sphere value, and the probe spec.
The stub is a POSIX script, so the stub-execution tests skip on
Windows. The live test runs the adapter against the real pinned
BEMPP-cl 0.4.2 isolated install; it runs only with
TEXTLAYOUT_BEMPP_LIVE=1 and skips (never fails) when the install is
absent.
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
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers import bempp_adapter
from textlayout.solvers.bempp_adapter import (
    BEMPP_ENV_VAR,
    BEMPP_MAIN_COMMIT,
    BEMPP_TAG_COMMIT,
    BEMPP_VERSION,
    BEMPP_WHEEL_SHA256,
    EPSILON_0_F_PER_M,
    GATE_MAX_REL_CAP_ERROR,
    SPHERE_ELEMENT_COUNT,
    SPHERE_RADIUS_M,
    SPHERE_REFINE_LEVEL,
    BemppAdapter,
    SphereInput,
    analytic_capacitance_f,
    assess_bempp_run,
    bempp_available,
    bempp_python,
    bempp_version,
    default_input,
    discover_bempp,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_RUN = ROOT / "docs/progress/evidence/2026-12-07-121005/bempp_run.json"


def _neutralize_bempp_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient BEMPP discovery surface for hermetic tests.

    BEMPP is discovered from ``TEXTLAYOUT_BEMPP``, the ``bempp-smoke``
    launcher on ``PATH``/``.tools``/``$HOME/.cache/textlayout-*``, and
    the in-process ``bempp_cl`` import fallback. All are neutralized
    here; the hermetic tests below must not depend on a BEMPP install
    that happens to be present on the machine running the suite.
    """

    monkeypatch.delenv(BEMPP_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path))
    # ``_locate_bempp`` also consults $HOME/.cache/textlayout-*; point
    # HOME at the empty tmp dir so a real install on the test machine
    # cannot leak into the hermetic tests (USERPROFILE covers Windows).
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(bempp_adapter, "_current_interpreter_has_bempp", lambda: False)


def _write_stub_install(
    tmp_path: Path, *, failing: bool = False, analytic: float | None = None
) -> Path:
    """Write a stub isolated BEMPP install under ``tmp_path/prefix``.

    Layout mirrors the real install: ``prefix/venv/bin/python`` (a
    script that answers the ``importlib.metadata`` version probe with
    ``0.4.2`` and, when invoked on the driver, writes a canned
    ``bempp_run.json`` whose capacitance is the analytic value shifted
    by +5e-4, inside the adapter gate) and ``prefix/bin/bempp-smoke``.
    Returns the prefix path; point ``TEXTLAYOUT_BEMPP`` at it.
    ``analytic`` overrides the analytic reference written into the
    canned record (default: the canonical value); use it to drive
    invalid-reference paths through ``execute()``.
    """

    prefix = tmp_path / "prefix"
    venv_bin = prefix / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    (prefix / "bin").mkdir()
    capacitance = analytic_capacitance_f() * (1.0 + 5e-4)
    analytic_value = analytic_capacitance_f() if analytic is None else analytic
    script = (
        # Use the running interpreter as the shebang: the hermetic tests
        # neutralize PATH (so no real BEMPP can leak in), and
        # ``#!/usr/bin/env python3`` cannot resolve python3 under that
        # PATH.
        f"#!{sys.executable}\n"
        '"""Stub BEMPP venv python for adapter tests (never a real solve)."""\n'
        "import json\n"
        "import sys\n"
        "\n"
        f"CAPACITANCE = {capacitance!r}\n"
        f"ANALYTIC = {analytic_value!r}\n"
        "RECORD = {\n"
        '    "schema": "textlayout.bempp-sphere-run.v1",'
        '    "engine": "stub bempp-cl",'
        f'    "bempp_version": "{BEMPP_VERSION}",'
        '    "bempp_module": "bempp_cl",'
        '    "truth": {'
        '        "sphere_radius_m": 1.0,'
        '        "refine_level": 4,'
        '        "element_count": 2048,'
        '        "dof_count": 2048,'
        '        "epsilon_0_f_per_m": 8.8541878128e-12,'
        '        "analytic_capacitance_f": ANALYTIC,'
        "    },"
        '    "solver_options": {"gmres_tol": 1e-05},'
        '    "results": {'
        '        "capacitance_f": CAPACITANCE,'
        '        "capacitance_pf": CAPACITANCE * 1e12,'
        '        "charge_integral_bempp_units": CAPACITANCE / 8.8541878128e-12,'
        '        "analytic_capacitance_f": ANALYTIC,'
        '        "analytic_capacitance_pf": ANALYTIC * 1e12,'
        '        "rel_cap_error": 0.0005,'
        '        "gmres_info": 0,'
        '        "gmres_iterations": 3,'
        '        "assembly_seconds": 0.01,'
        '        "solve_seconds": 0.01,'
        '        "return_code": 0,'
        '        "solver_success": True,'
        '        "runtime_seconds": 0.02,'
        "    },"
        '    "gates": {"max_rel_cap_error": 0.01},'
        '    "gate_results": {"rel_cap_error": True, "solver_success": True},'
        '    "all_gates_pass": True,'
        "}\n"
        "if __name__ == '__main__':\n"
        "    args = sys.argv[1:]\n"
        "    if args and args[0] == '-c':\n"
        f"        print('{BEMPP_VERSION}')\n"
        "        raise SystemExit(0)\n"
        f"    if {failing!r}:\n"
        "        print('stub bempp: simulated failure', file=sys.stderr)\n"
        "        raise SystemExit(3)\n"
        "    with open('bempp_run.json', 'w', encoding='utf-8') as handle:\n"
        "        json.dump(RECORD, handle, indent=2)\n"
        "        handle.write('\\n')\n"
        "    print(f'bempp sphere: C = {CAPACITANCE:.6e} F')\n"
        "    raise SystemExit(0)\n"
    )
    stub_python = venv_bin / "python"
    stub_python.write_text(script, encoding="utf-8")
    stub_python.chmod(stub_python.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    launcher = prefix / "bin" / "bempp-smoke"
    launcher.write_text(
        "#!/bin/sh\n"
        f"exec {stub_python} -c "
        '"import importlib.metadata; '
        "print(importlib.metadata.version('bempp-cl'))\"\n",
        encoding="utf-8",
    )
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return prefix


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``BemppAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="BemppProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def _assert_launcher_path(path: str) -> None:
    """Assert ``path`` is a BEMPP probe launcher on either platform.

    POSIX installs use ``$PREFIX/bin/bempp-smoke``; a Windows install
    uses ``$PREFIX\\Scripts\\bempp-smoke.exe``. The stub test also
    produces the POSIX layout with Windows separators
    (``...\\bin\\bempp-smoke``) on a Windows runner, so separators are
    normalized before the suffix check. A bare
    ``endswith("bin/bempp-smoke")`` fails both Windows forms.
    """

    normalized = path.replace("\\", "/")
    assert normalized.endswith(("bin/bempp-smoke", "Scripts/bempp-smoke.exe")), (
        f"expected a bempp-smoke launcher path, got {path!r}"
    )


@pytest.mark.parametrize(
    "path",
    [
        "/home/runner/prefix/bin/bempp-smoke",
        r"C:\Users\runner\prefix\bin\bempp-smoke",
        r"C:\Users\runner\.cache\textlayout-bempp\Scripts\bempp-smoke.exe",
    ],
)
def test_launcher_path_accepts_both_platform_layouts(path: str) -> None:
    _assert_launcher_path(path)


def test_launcher_path_rejects_other_executables() -> None:
    with pytest.raises(AssertionError):
        _assert_launcher_path("/home/runner/prefix/bin/other-tool")


def test_probe_spec_for_bempp_is_a_module_plus_launcher_probe() -> None:
    spec = load_probe_specs()[19]
    # The import name is bempp_cl, not bempp (legacy 3.x name).
    assert spec.modules == ("bempp_cl",)
    assert spec.executables == ("bempp-smoke",)
    assert spec.env_var == BEMPP_ENV_VAR
    assert spec.kind == "python+executable"


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_bempp_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 19)
    probe = probe_target(target, load_probe_specs()[19], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "python+executable"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_stub_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_bempp_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    # The doctor probe resolves TEXTLAYOUT_BEMPP as a file or PATH name
    # (pre-existing inventory behaviour: a directory value is BROKEN),
    # so point it at the launcher; the adapter itself also accepts the
    # prefix directory.
    monkeypatch.setenv(BEMPP_ENV_VAR, str(prefix / "bin" / "bempp-smoke"))
    target = next(t for t in load_targets() if t.id == 19)
    probe = probe_target(target, load_probe_specs()[19], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None
    _assert_launcher_path(probe.path)


def test_probe_found_after_real_install() -> None:
    """With the pinned install present the doctor reports FOUND."""

    if not bempp_available():
        pytest.skip("pinned BEMPP-cl 0.4.2 install not present")
    target = next(t for t in load_targets() if t.id == 19)
    probe = probe_target(target, load_probe_specs()[19])
    assert probe.status == FOUND
    assert probe.path is not None
    _assert_launcher_path(probe.path)


# --- Adapter shape and absent-install honesty (C1) ---------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = BemppAdapter()
    assert adapter.name == "bempp"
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


def test_absent_install_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_bempp_discovery(tmp_path, monkeypatch)
    assert discover_bempp() is None
    assert bempp_python() is None
    assert bempp_version() is None
    assert bempp_available() is False
    adapter = BemppAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "bempp"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "bempp_smoke_input.json").is_file()
    assert (tmp_path / "probe-run" / "run_bempp_sphere.py").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_bempp_version"] == BEMPP_VERSION
    assert evidence["source_pin"] == BEMPP_TAG_COMMIT
    assert evidence["wheel_sha256"] == BEMPP_WHEEL_SHA256


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_bempp_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = BemppAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_bempp_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(status="prepared", solver="bempp", readiness_level=2, reason="no dir")
    result = BemppAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Analytic reference and input sanity (C5, no install needed) -------------


def test_analytic_capacitance_matches_first_principles_value() -> None:
    assert analytic_capacitance_f() == pytest.approx(
        4.0 * math.pi * EPSILON_0_F_PER_M * SPHERE_RADIUS_M, rel=1e-12
    )
    assert analytic_capacitance_f() == pytest.approx(1.112650056e-10, rel=1e-9)
    assert analytic_capacitance_f() * 1e12 == pytest.approx(111.2650056, rel=1e-9)


def test_default_input_is_the_predeclared_unit_sphere_case() -> None:
    inputs = default_input()
    assert inputs.sphere_radius_m == 1.0
    assert inputs.refine_level == SPHERE_REFINE_LEVEL == 4
    assert inputs.element_count == SPHERE_ELEMENT_COUNT == 2048
    assert inputs.element_count == 8 * 4**inputs.refine_level
    assert inputs.bempp_version == BEMPP_VERSION
    assert inputs.bempp_main_commit == BEMPP_MAIN_COMMIT
    assert inputs.bempp_tag_commit == BEMPP_TAG_COMMIT


def test_sphere_input_rejects_non_unit_radius() -> None:
    payload = default_input().model_dump()
    payload["sphere_radius_m"] = 2.0
    with pytest.raises(ValueError, match="unit sphere"):
        SphereInput.model_validate(payload)


def test_driver_source_is_self_contained() -> None:
    from textlayout.solvers.bempp_adapter import _driver_source

    source = _driver_source()
    assert "bempp_cl.api" in source
    assert "regular_sphere" in source
    assert "single_layer" in source
    assert "gmres" in source
    assert "import textlayout" not in source
    assert "from textlayout" not in source
    assert "bempp_run.json" in source


# --- Stub-install execution path (C4, deterministic, no real BEMPP) ----------


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub BEMPP venv python is a POSIX script",
)
def test_stub_bempp_execute_path_passes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_bempp_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path)
    monkeypatch.setenv(BEMPP_ENV_VAR, str(prefix))
    assert bempp_available() is True
    assert bempp_version() == BEMPP_VERSION
    adapter = BemppAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["rel_cap_error"] == pytest.approx(5e-4, rel=1e-6)
    assert result.extracted_quantities["capacitance_f"] == pytest.approx(
        analytic_capacitance_f(), rel=GATE_MAX_REL_CAP_ERROR
    )
    assert result.extracted_quantities["element_count"] == 2048
    assert result.extracted_quantities["gmres_info"] == 0
    assert result.extracted_quantities["gmres_iterations"] == 3
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    quantity_evidence = evidence["quantity_evidence"]
    assert quantity_evidence is not None
    assert quantity_evidence["status"] == "PHYSICS_VERIFIED"
    assert quantity_evidence["extracted_value"] == pytest.approx(
        analytic_capacitance_f(), rel=GATE_MAX_REL_CAP_ERROR
    )
    assert quantity_evidence["error_percent"] == pytest.approx(0.05, rel=1e-6)
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.rel_cap_error == pytest.approx(5e-4, rel=1e-6)
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    assert assessment.gmres_info == 0
    assert assessment.gmres_iterations == 3
    assert assessment.element_count == 2048


def test_verify_rejects_fabricated_pass_without_backing_evidence() -> None:
    """Codex review (PR #130, P1): an executed result carrying
    all_gates_pass=True but no extracted capacitance, no target
    comparison, and no retained solver outputs must not verify --
    the shared evidence contract is the only place PHYSICS_VERIFIED
    can be minted, and the nested physics_verified flag already says
    false for such a result."""

    adapter = BemppAdapter()
    fabricated = SimulationResult(
        status="executed",
        solver="bempp",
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
    """Same gate, second leg: an in-tolerance comparison with a
    capacitance is still not verifiable when the solver outputs it
    cites do not exist on disk."""

    adapter = BemppAdapter()
    fabricated = SimulationResult(
        status="executed",
        solver="bempp",
        readiness_level=4,
        reason="fabricated pass with comparison",
        extracted_quantities={
            "all_gates_pass": True,
            "capacitance_f": analytic_capacitance_f(),
            "analytic_capacitance_f": analytic_capacitance_f(),
            "rel_cap_error": 0.0,
        },
        target_comparison=target_comparison(
            analytic_capacitance_f(),
            analytic_capacitance_f(),
            GATE_MAX_REL_CAP_ERROR * 100.0,
            "isolated-sphere capacitance",
        ),
        artifacts={"run": str(tmp_path / "missing-bempp_run.json")},
    )
    assert fabricated.physics_verified is True
    assert adapter.verify(fabricated) is False
    assert adapter.to_evidence(fabricated)["status"] == "SIMULATION_INVALID"


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub BEMPP venv python is a POSIX script",
)
def test_stub_bempp_failing_run_is_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _neutralize_bempp_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path, failing=True)
    monkeypatch.setenv(BEMPP_ENV_VAR, str(prefix))
    adapter = BemppAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "return code 3" in result.reason
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub BEMPP venv python is a POSIX script",
)
def test_stub_bempp_zero_analytic_reference_is_failed_not_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex review (PR #130, P2): a run record with a zero analytic
    reference must come back as a failed SimulationResult, not raise
    out of execute()."""

    _neutralize_bempp_discovery(tmp_path, monkeypatch)
    prefix = _write_stub_install(tmp_path, analytic=0.0)
    monkeypatch.setenv(BEMPP_ENV_VAR, str(prefix))
    adapter = BemppAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "analytic reference is not positive finite" in result.reason
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


# --- Strict parsing of the retained real run output (C4/C5) ------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = BemppAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.rel_cap_error <= GATE_MAX_REL_CAP_ERROR
    assert assessment.capacitance_f == pytest.approx(
        analytic_capacitance_f(), rel=GATE_MAX_REL_CAP_ERROR
    )
    assert assessment.analytic_capacitance_f == pytest.approx(analytic_capacitance_f(), rel=1e-12)
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    assert assessment.gmres_info == 0
    assert assessment.element_count == SPHERE_ELEMENT_COUNT


def test_parse_tampered_run_is_a_mismatch_not_a_pass(tmp_path: Path) -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    record["results"]["rel_cap_error"] = 0.5
    tampered = tmp_path / "bempp_run.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    assessment = assess_bempp_run(json.loads(tampered.read_bytes()))
    assert assessment.all_gates_pass is False
    # The assessment reports the recomputed error, not the tampered one.
    assert assessment.rel_cap_error == pytest.approx(0.001966614528288077, rel=1e-9)


def test_parse_doubled_capacitance_is_rejected_not_passed(tmp_path: Path) -> None:
    """Codex review (PR #130, P2): doubling capacitance_f while leaving
    rel_cap_error unchanged must fail -- the assessment recomputes the
    error from the capacitance and the canonical analytic value."""

    record = json.loads(RETAINED_RUN.read_bytes())
    record["results"]["capacitance_f"] *= 2.0
    record["results"]["capacitance_pf"] *= 2.0
    doubled = tmp_path / "bempp_run.json"
    doubled.write_text(json.dumps(record), encoding="utf-8")
    assessment = assess_bempp_run(json.loads(doubled.read_bytes()))
    assert assessment.all_gates_pass is False
    assert assessment.rel_cap_error == pytest.approx(0.996, rel=1e-3)
    assert assessment.capacitance_f == pytest.approx(
        2.0 * analytic_capacitance_f(), rel=GATE_MAX_REL_CAP_ERROR
    )


def test_parse_altered_analytic_reference_is_rejected(tmp_path: Path) -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    record["results"]["analytic_capacitance_f"] *= 0.5
    altered = tmp_path / "bempp_run.json"
    altered.write_text(json.dumps(record), encoding="utf-8")
    assessment = assess_bempp_run(json.loads(altered.read_bytes()))
    assert assessment.all_gates_pass is False


@pytest.mark.parametrize("bad_analytic", [0.0, -1.0, float("nan")])
def test_parse_nonpositive_analytic_reference_raises_value_error(
    tmp_path: Path, bad_analytic: float
) -> None:
    """Codex review (PR #130, P2): a zero analytic reference must raise
    ValueError, not ZeroDivisionError, so parse() and execute() keep
    their normal failure paths."""

    record = json.loads(RETAINED_RUN.read_bytes())
    record["results"]["analytic_capacitance_f"] = bad_analytic
    record["truth"]["analytic_capacitance_f"] = bad_analytic
    broken = tmp_path / "bempp_run.json"
    broken.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError, match="analytic reference is not positive finite"):
        assess_bempp_run(json.loads(broken.read_bytes()))
    with pytest.raises(ValueError, match="analytic reference is not positive finite"):
        BemppAdapter().parse(broken)


def test_parse_truncated_output_raises(tmp_path: Path) -> None:
    truncated = tmp_path / "bempp_run.json"
    truncated.write_bytes(RETAINED_RUN.read_bytes()[:100])
    with pytest.raises(ValueError):
        BemppAdapter().parse(truncated)


# --- Live test (real install; opt-in only) ------------------------------------


def test_live_bempp_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the adapter against the real pinned BEMPP-cl 0.4.2, when present.

    Runs only with TEXTLAYOUT_BEMPP_LIVE=1; skips (never fails) when
    the install is absent.
    """

    if os.environ.get("TEXTLAYOUT_BEMPP_LIVE") != "1":
        pytest.skip("live BEMPP test needs TEXTLAYOUT_BEMPP_LIVE=1")
    if not bempp_available():
        pytest.skip("pinned BEMPP-cl 0.4.2 install not discovered")
    adapter = BemppAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=1800)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["capacitance_f"] == pytest.approx(
        analytic_capacitance_f(), rel=GATE_MAX_REL_CAP_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
