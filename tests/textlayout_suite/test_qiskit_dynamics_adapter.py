"""Qiskit Dynamics typed adapter: absent-tool honesty, Rabi execution, reference.

The deterministic tests run without Qiskit Dynamics installed: they
exercise the missing-package path, the strict run-record parser on the
retained real run output, and the adapter's run path behind a stub
``qiskit_dynamics`` package that integrates the two-level Schrodinger
equation with a pure-NumPy RK4 stepper. The live test installs the real
pinned Qiskit Dynamics 0.6.0 in an isolated target directory and runs
the adapter against it; it runs only with
TEXTLAYOUT_QISKIT_DYNAMICS_LIVE=1 and skips (never fails) when the
network, pip, or a dependency is unavailable.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from pathlib import Path
from typing import TypedDict

import numpy as np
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
from textlayout.solvers.qiskit_dynamics_adapter import (
    GATE_MAX_ABS_P1,
    GATE_MAX_NORM,
    GATE_RMS_P1,
    QISKIT_DYNAMICS_ENV_VAR,
    QISKIT_DYNAMICS_PIN,
    QISKIT_DYNAMICS_VERSION,
    RABI_N_POINTS,
    RABI_TRUTH,
    QiskitDynamicsAdapter,
    analytic_p1,
    assess_rabi_run,
    discover_qiskit_dynamics,
    p1_max_analytic,
    qiskit_dynamics_available,
    rabi_frequency,
    rabi_period_us,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_RUN = ROOT / "docs/progress/evidence/2026-12-02-162912/qiskit_dynamics_run.json"
RETAINED_P1 = ROOT / "docs/progress/evidence/2026-12-02-162912/qiskit_dynamics_p1.csv"


def _purge_qiskit_dynamics_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every imported ``qiskit_dynamics`` module so discovery re-probes."""

    for name in [
        n for n in sys.modules if n == "qiskit_dynamics" or n.startswith("qiskit_dynamics.")
    ]:
        monkeypatch.delitem(sys.modules, name, raising=False)


def _neutralize_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient Qiskit Dynamics discovery surface for hermetic absent tests.

    Never call ``monkeypatch.syspath_prepend`` on the same ``monkeypatch``
    after this: ``setattr`` restores ``sys.path`` in ``undo()`` *before* the
    ``_savesyspath`` snapshot (taken after this replacement) is written back,
    so the combination leaves ``sys.path == [tmp_path]`` for the rest of the
    session and breaks every later lazy import (``_strptime``, package
    metadata, ...). ``sys.path`` is already exactly ``[tmp_path]`` here, so
    no prepend is needed.
    """

    monkeypatch.delenv(QISKIT_DYNAMICS_ENV_VAR, raising=False)
    monkeypatch.setattr(sys, "path", [str(tmp_path)])
    _purge_qiskit_dynamics_modules(monkeypatch)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``QiskitDynamicsAdapter.prepare`` (TypedDict so ``**`` unpacking type-checks under strict mypy)."""

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="QiskitDynamicsProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_qiskit_dynamics_is_a_module_probe() -> None:
    spec = load_probe_specs()[10]
    assert spec.modules == ("qiskit_dynamics",)
    assert spec.env_var == QISKIT_DYNAMICS_ENV_VAR
    assert spec.kind == "python"
    assert not spec.executables


def test_probe_reports_missing_without_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 10)
    probe = probe_target(target, load_probe_specs()[10])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_stub_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    package = tmp_path / "qiskit_dynamics"
    package.mkdir()
    package.joinpath("__init__.py").write_text(
        f'__version__ = "{QISKIT_DYNAMICS_VERSION}"\n', encoding="utf-8"
    )
    # No syspath_prepend here: _neutralize_discovery already set sys.path to
    # exactly [tmp_path]; prepending the same entry would poison monkeypatch
    # teardown (see its docstring) and break later tests' lazy imports.
    target = next(t for t in load_targets() if t.id == 10)
    probe = probe_target(target, load_probe_specs()[10], import_modules=True)
    assert probe.status == FOUND
    assert probe.version == QISKIT_DYNAMICS_VERSION
    assert probe.path == str(package / "__init__.py")


# --- Adapter shape and absent-package honesty (C1) ---------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = QiskitDynamicsAdapter()
    assert adapter.name == "qiskit-dynamics"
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


def test_absent_package_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    assert discover_qiskit_dynamics() is None
    assert qiskit_dynamics_available() is False
    adapter = QiskitDynamicsAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "qiskit-dynamics"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "qiskit_dynamics_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_qiskit_dynamics_version"] == QISKIT_DYNAMICS_VERSION
    assert evidence["source_pin"] == QISKIT_DYNAMICS_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = QiskitDynamicsAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="qiskit-dynamics", readiness_level=2, reason="no dir"
    )
    result = QiskitDynamicsAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Analytic reference sanity (C5, no package needed) -----------------------


def test_analytic_p1_matches_first_principles_values() -> None:
    omega = RABI_TRUTH["omega_rad_per_us"]
    delta = RABI_TRUTH["delta_rad_per_us"]
    assert rabi_frequency(omega, delta) == pytest.approx(7.024814731040727)
    assert rabi_period_us(omega, delta) == pytest.approx(0.8944271909999159)
    assert p1_max_analytic(omega, delta) == pytest.approx(0.8)
    assert analytic_p1(0.0, omega, delta) == pytest.approx(0.0)
    assert analytic_p1(rabi_period_us(omega, delta) / 2, omega, delta) == pytest.approx(
        0.8
    )
    assert analytic_p1(rabi_period_us(omega, delta), omega, delta) == pytest.approx(0.0)


# --- Strict parsing of the retained real run output (C4/C5) ------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = QiskitDynamicsAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.max_abs_p1_error <= GATE_MAX_ABS_P1
    assert assessment.rms_p1_error <= GATE_RMS_P1
    assert assessment.max_norm_error <= GATE_MAX_NORM
    assert assessment.max_p1 == pytest.approx(0.8, abs=1e-6)
    assert assessment.p1_at_midpoint == pytest.approx(0.8, abs=1e-6)
    assert assessment.solver_success is True
    assert assessment.nfev == 182


def test_parse_tampered_run_is_a_mismatch_not_a_pass(tmp_path: Path) -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    record["results"]["max_abs_p1_error"] = 0.01
    tampered = tmp_path / "qiskit_dynamics_run.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    assessment = assess_rabi_run(json.loads(tampered.read_bytes()))
    assert assessment.all_gates_pass is False
    assert assessment.max_abs_p1_error == pytest.approx(0.01)


def test_parse_truncated_output_raises(tmp_path: Path) -> None:
    truncated = tmp_path / "qiskit_dynamics_run.json"
    truncated.write_bytes(RETAINED_RUN.read_bytes()[:100])
    with pytest.raises(ValueError):
        QiskitDynamicsAdapter().parse(truncated)


def test_retained_p1_csv_is_independently_readable() -> None:
    data = np.loadtxt(RETAINED_P1, delimiter=",", skiprows=1)
    assert data.shape == (RABI_N_POINTS, 3)
    assert data[0, 0] == pytest.approx(0.0)
    assert data[-1, 0] == pytest.approx(rabi_period_us(2.0 * math.pi, math.pi))
    # The stored analytic column matches a fresh evaluation of the
    # documented two-level formula; the solver column tracks it.
    # math.sin (adapter) vs np.sin (smoke script) can differ by 1 ulp
    # across platforms/libm builds, so the bound is a few ulps, not 0.
    omega = RABI_TRUTH["omega_rad_per_us"]
    delta = RABI_TRUTH["delta_rad_per_us"]
    recomputed = np.array([analytic_p1(float(t), omega, delta) for t in data[:, 0]])
    assert np.max(np.abs(recomputed - data[:, 2])) <= 1e-15
    assert np.max(np.abs(data[:, 1] - data[:, 2])) <= GATE_MAX_ABS_P1
    assert data[:, 1].max() == pytest.approx(0.8, abs=1e-6)
    assert data[RABI_N_POINTS // 2, 1] == pytest.approx(0.8, abs=1e-6)


# --- Run path behind a stub qiskit_dynamics package (C4 mechanics) -----------


_STUB_QISKIT_DYNAMICS = '''"""Test stub: two-level Schrodinger evolution via pure-NumPy RK4.

Implements only the ``Solver`` surface the adapter uses
(``Solver(static_hamiltonian=...).solve(t_span, y0, t_eval, rtol, atol)``),
with an independent fixed-step RK4 integrator -- no qiskit_dynamics import.
"""

from types import SimpleNamespace

import numpy as np

__version__ = "0.6.0"


class Solver:
    """Fixed-step RK4 evolution of d|psi>/dt = -i H |psi>."""

    def __init__(self, static_hamiltonian=None, **kwargs):
        self._hamiltonian = np.asarray(static_hamiltonian, dtype=complex)

    def solve(self, t_span, y0, t_eval=None, rtol=None, atol=None, **kwargs):
        _ = (rtol, atol, kwargs)
        h = self._hamiltonian
        t_eval = np.asarray(t_eval, dtype=float)
        n_steps = 2000
        t0, t1 = float(t_span[0]), float(t_span[-1])
        dt = (t1 - t0) / n_steps
        psi = np.asarray(y0, dtype=complex).copy()
        states = np.empty((len(t_eval), 2), dtype=complex)
        eval_idx = 0

        def rhs(state):
            return -1j * (h @ state)

        for step in range(n_steps + 1):
            t = t0 + step * dt
            while eval_idx < len(t_eval) and t_eval[eval_idx] <= t + 1e-15:
                states[eval_idx] = psi
                eval_idx += 1
            if step == n_steps:
                break
            k1 = rhs(psi)
            k2 = rhs(psi + 0.5 * dt * k1)
            k3 = rhs(psi + 0.5 * dt * k2)
            k4 = rhs(psi + dt * k3)
            psi = psi + (dt / 6.0) * (k1 + 2 * k2 + 2 * k3 + k4)
        return SimpleNamespace(
            y=states,
            success=True,
            status=0,
            message="The solver successfully reached the end of the integration interval.",
            nfev=4 * n_steps,
        )
'''


def _stub_qiskit_dynamics(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Install a stub ``qiskit_dynamics`` package exposing only the Solver surface."""

    _neutralize_discovery(tmp_path, monkeypatch)
    package = tmp_path / "qiskit_dynamics"
    package.mkdir()
    package.joinpath("__init__.py").write_text(_STUB_QISKIT_DYNAMICS, encoding="utf-8")
    # No syspath_prepend here: _neutralize_discovery already set sys.path to
    # exactly [tmp_path]; prepending the same entry would poison monkeypatch
    # teardown (see its docstring) and break later tests' lazy imports.


def test_execute_with_stub_qiskit_dynamics_recovers_analytic_p1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_qiskit_dynamics(tmp_path, monkeypatch)
    adapter = QiskitDynamicsAdapter()
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["max_p1"] == pytest.approx(0.8, abs=1e-6)
    assert result.extracted_quantities["p1_max_analytic"] == pytest.approx(0.8)
    assert result.return_code == 0
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert result.readiness_level == 4
    assert result.evidence_stage == "compared"
    assert (tmp_path / "probe-run" / "qiskit_dynamics_run.json").is_file()
    assert (tmp_path / "probe-run" / "qiskit_dynamics_p1.csv").is_file()
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity"].startswith("two-level Rabi-oscillation")
    reparsed = adapter.parse(tmp_path / "probe-run" / "qiskit_dynamics_run.json")
    assert reparsed.all_gates_pass is True


# --- Live execution against the real pinned Qiskit Dynamics (C3/C4/C5) -------


@pytest.mark.skipif(
    os.environ.get("TEXTLAYOUT_QISKIT_DYNAMICS_LIVE", "") != "1",
    reason=(
        "live Qiskit Dynamics install test runs only with "
        "TEXTLAYOUT_QISKIT_DYNAMICS_LIVE=1: the pinned 0.6.0 install pulls "
        "qiskit 1.3.0 and the full scientific stack, and the real execution "
        "evidence is the local run in "
        "docs/progress/evidence/2026-12-02-162912/"
    ),
)
def test_live_adapter_execution_with_real_qiskit_dynamics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """Install the pinned Qiskit Dynamics 0.6.0 isolated, then run the adapter.

    Skips (never fails) when the network, pip, or a dependency is
    unavailable, so an offline runner cannot turn an optional-tool test red.
    The install mirrors the manifest recipe: one pinned pip install of
    ``qiskit-dynamics==0.6.0`` (which resolves qiskit<=1.3, numpy, scipy,
    matplotlib, multiset, sympy and arraylias).
    """

    target = tmp_path / "site-packages"
    target.mkdir()
    pip_tmp = tmp_path / "pip-tmp"
    pip_tmp.mkdir()
    env = {**os.environ, "TMPDIR": str(pip_tmp)}
    installed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--target",
            str(target),
            "qiskit-dynamics==0.6.0",
        ],
        capture_output=True,
        text=True,
        timeout=1200,
        check=False,
        env=env,
    )
    if installed.returncode != 0:
        pytest.skip(f"pip install failed; network unavailable? {installed.stderr[-500:]}")
    monkeypatch.syspath_prepend(str(target))
    request.addfinalizer(_purge_qiskit_dynamics_modules_after_live)
    try:
        import numpy  # noqa: F401 - ambient numpy/scipy required
        import scipy  # noqa: F401
        from qiskit_dynamics import Solver  # noqa: F401
    except ImportError as exc:
        pytest.skip(f"dependency unavailable after install: {exc}")
    adapter = QiskitDynamicsAdapter()
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"


def _purge_qiskit_dynamics_modules_after_live() -> None:
    for name in [
        n for n in sys.modules if n == "qiskit_dynamics" or n.startswith("qiskit_dynamics.")
    ]:
        sys.modules.pop(name, None)
