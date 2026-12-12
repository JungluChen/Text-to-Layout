"""SciPy typed adapter: absent-tool honesty, sparse solve + notch fit, reference.

The deterministic tests run without SciPy installed: they exercise
the missing-module path, the analytic tridiagonal right-hand side
and Lorentzian notch, the strict run-record assessment on canned
and tampered records, and the adapter's run path behind a fake
``scipy`` module whose ``sparse.linalg.spsolve`` is a dense
Gaussian elimination and whose ``optimize.least_squares`` is a
Nelder-Mead simplex minimisation, both implemented from first
principles in this file. The live test
runs the adapter against the real pinned SciPy 1.18.1; it runs
whenever the pinned package is importable and skips (never
fails) when it is absent -- SciPy is a core dependency pinned
1.17.1 in ``uv.lock``, so the live test skips in CI (where the
installed SciPy is 1.17.1, not the pinned 1.18.1) and runs
locally where the pinned package is installed.
"""

from __future__ import annotations

import dataclasses
import importlib.machinery
import importlib.util
import json
import sys
import types
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from pydantic import ValidationError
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
from textlayout.solvers.scipy_adapter import (
    DEPTH_DB,
    F0_GHZ,
    F0_INDEX,
    FIT_START,
    FREQUENCIES_GHZ,
    GATE_MAX_ABS_FIT_DEPTH_ERROR_DB,
    GATE_MAX_ABS_FIT_F0_ERROR_GHZ,
    GATE_MAX_ABS_SOLVE_ERROR,
    GATE_MAX_ABS_SPARSE_RESIDUAL,
    N_POINTS,
    N_SPARSE,
    Q_VALUE,
    SCIPY_PIN,
    SCIPY_VERSION,
    SCIPY_WHEEL_SHA256,
    X_TRUE,
    ScipyAdapter,
    ScipyInput,
    analytic_s21_db,
    assess_scipy_run,
    default_input,
    discover_scipy,
    gate_results,
    notch_db,
    notch_linear_mag,
    notch_model_db,
    numpy_version,
    scipy_available,
    scipy_version,
    sparse_residual_inf,
    sparse_rhs,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-07-120207"
RETAINED_RUN = EVIDENCE_DIR / "scipy_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "scipy_smoke_input.json"
RETAINED_REPEAT_RUN = EVIDENCE_DIR / "repeat-scipy_run.json"

REAL_SPARSE_MAX_ABS_ERROR = 1.7763568394002505e-15
REAL_SPARSE_RESIDUAL_INF = 8.881784197001252e-16
REAL_FIT_F0_GHZ = 6.0
REAL_FIT_Q = 10000.000000000166
REAL_FIT_DEPTH_DB = -20.000000000000004
REAL_FIT_MAX_ABS_RESIDUAL_DB = 0.0


def _spec_kwargs() -> dict[str, Any]:
    return {
        "spec": LayoutSpec(component="ScipyProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _canned_run_record() -> dict[str, Any]:
    """A well-formed run record carrying the analytic truth."""

    return {
        "schema": "textlayout.scipy-run.v1",
        "scipy_version": SCIPY_VERSION,
        "numpy_version": "2.5.5",
        "x_solved": list(X_TRUE),
        "b_rhs": list(sparse_rhs()),
        "frequencies_ghz": list(FREQUENCIES_GHZ),
        "s21_db": list(analytic_s21_db()),
        "fitted_s21_db": list(analytic_s21_db()),
        "fit_f0_ghz": REAL_FIT_F0_GHZ,
        "fit_q": REAL_FIT_Q,
        "fit_depth_db": REAL_FIT_DEPTH_DB,
        "fit_max_abs_residual_db": REAL_FIT_MAX_ABS_RESIDUAL_DB,
        "results": {"solver_success": True, "return_code": 0},
    }


# --- Analytic model (deterministic, no SciPy) --------------------------------


def test_sparse_rhs_matches_hand_computation() -> None:
    b = sparse_rhs()
    assert len(b) == N_SPARSE
    # b_0 = 2*1 - 2 = 0; interior b_i = -(i) + 2*(i+1) - (i+2) = 0;
    # b_7 = -7 + 2*8 = 9.
    assert b[0] == 0.0
    assert all(v == 0.0 for v in b[1:-1])
    assert b[-1] == 9.0


def test_sparse_residual_of_exact_solution_is_zero() -> None:
    assert sparse_residual_inf(X_TRUE) == 0.0


def test_notch_minimum_is_minus_20_db_at_f0() -> None:
    assert abs(notch_db(F0_GHZ) - DEPTH_DB) <= GATE_MAX_ABS_FIT_DEPTH_ERROR_DB
    assert abs(notch_linear_mag(F0_GHZ) - 0.1) <= 1e-15


def test_notch_is_near_zero_db_far_from_f0() -> None:
    assert abs(notch_db(5.9)) < 1e-4
    assert abs(notch_db(6.1)) < 1e-4


def test_frequency_grid_is_predeclared() -> None:
    assert len(FREQUENCIES_GHZ) == N_POINTS == 21
    assert FREQUENCIES_GHZ[0] == 5.9
    assert FREQUENCIES_GHZ[F0_INDEX] == F0_GHZ
    assert abs(FREQUENCIES_GHZ[-1] - 6.1) < 1e-9
    assert FREQUENCIES_GHZ == tuple(5.9 + 0.01 * i for i in range(N_POINTS))


def test_analytic_s21_minimum_sits_at_f0_index() -> None:
    values = analytic_s21_db()
    assert len(values) == N_POINTS
    assert values.index(min(values)) == F0_INDEX
    assert abs(min(values) - DEPTH_DB) <= GATE_MAX_ABS_FIT_DEPTH_ERROR_DB


def test_notch_model_recovers_analytic_at_truth() -> None:
    for freq, expected in zip(FREQUENCIES_GHZ, analytic_s21_db()):
        assert notch_model_db(freq, F0_GHZ, Q_VALUE, DEPTH_DB) == expected


def test_default_input_validates() -> None:
    inputs = default_input()
    assert inputs.scipy_version == SCIPY_VERSION
    assert inputs.wheel_sha256 == SCIPY_WHEEL_SHA256
    assert inputs.git_pin == SCIPY_PIN
    assert inputs.x_true == X_TRUE
    assert inputs.f0_ghz == F0_GHZ
    assert inputs.q_value == Q_VALUE
    assert inputs.depth_db == DEPTH_DB
    assert inputs.frequencies_ghz == FREQUENCIES_GHZ
    assert inputs.fit_start == FIT_START


def test_input_rejects_wrong_version() -> None:
    with pytest.raises(ValidationError):
        ScipyInput(scipy_version="1.17.1")


def test_input_rejects_wrong_pin() -> None:
    with pytest.raises(ValidationError):
        ScipyInput(git_pin="g" * 40)


# --- Run-record assessment (deterministic, no SciPy) --------------------------


def test_assess_canned_run_passes() -> None:
    assessment = assess_scipy_run(_canned_run_record())
    assert assessment.all_gates_pass is True
    assert assessment.fit_f0_ghz == REAL_FIT_F0_GHZ
    assert assessment.fit_q == REAL_FIT_Q
    assert assessment.sparse_max_abs_error == 0.0
    assert assessment.sparse_residual_inf == 0.0


def test_assess_rejects_wrong_schema() -> None:
    record = _canned_run_record()
    record["schema"] = "textlayout.scipy-run.v2"
    with pytest.raises(ValueError):
        assess_scipy_run(record)


def test_assess_rejects_wrong_solution() -> None:
    record = _canned_run_record()
    record["x_solved"] = [v + 1.0 for v in record["x_solved"]]
    with pytest.raises(ValueError):
        assess_scipy_run(record)


def test_assess_rejects_wrong_rhs() -> None:
    record = _canned_run_record()
    record["b_rhs"] = [v + 1.0 for v in record["b_rhs"]]
    with pytest.raises(ValueError):
        assess_scipy_run(record)


def test_assess_rejects_wrong_fit() -> None:
    record = _canned_run_record()
    record["fit_f0_ghz"] = 5.9
    record["fitted_s21_db"] = [
        notch_model_db(f, 5.9, Q_VALUE, DEPTH_DB) for f in FREQUENCIES_GHZ
    ]
    record["fit_max_abs_residual_db"] = max(
        abs(f - d) for f, d in zip(record["fitted_s21_db"], analytic_s21_db())
    )
    with pytest.raises(ValueError):
        assess_scipy_run(record)


def test_assess_rejects_inconsistent_fitted_s21() -> None:
    record = _canned_run_record()
    record["fitted_s21_db"] = [v + 1.0 for v in record["fitted_s21_db"]]
    with pytest.raises(ValueError):
        assess_scipy_run(record)


def test_assess_rejects_missing_field() -> None:
    record = _canned_run_record()
    del record["fit_q"]
    with pytest.raises(ValueError):
        assess_scipy_run(record)


def test_gate_results_cover_all_seven_gates() -> None:
    gates = gate_results(
        scipy_version=SCIPY_VERSION,
        sparse_max_abs_error=REAL_SPARSE_MAX_ABS_ERROR,
        sparse_residual_inf=REAL_SPARSE_RESIDUAL_INF,
        fit_f0_ghz=REAL_FIT_F0_GHZ,
        fit_q=REAL_FIT_Q,
        fit_depth_db=REAL_FIT_DEPTH_DB,
        fit_max_abs_residual_db=REAL_FIT_MAX_ABS_RESIDUAL_DB,
    )
    assert len(gates) == 7
    assert all(gates.values())


def test_gate_results_fail_on_wrong_version() -> None:
    gates = gate_results(
        scipy_version="1.17.1",
        sparse_max_abs_error=REAL_SPARSE_MAX_ABS_ERROR,
        sparse_residual_inf=REAL_SPARSE_RESIDUAL_INF,
        fit_f0_ghz=REAL_FIT_F0_GHZ,
        fit_q=REAL_FIT_Q,
        fit_depth_db=REAL_FIT_DEPTH_DB,
        fit_max_abs_residual_db=REAL_FIT_MAX_ABS_RESIDUAL_DB,
    )
    assert gates["scipy_version_is_1.18.1"] is False


# --- Retained evidence files (deterministic JSON) -----------------------------


def test_retained_input_validates() -> None:
    inputs = ScipyInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert inputs == default_input()


def test_retained_run_record_assesses_clean() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    assessment = assess_scipy_run(record)
    assert assessment.all_gates_pass is True
    assert assessment.sparse_max_abs_error == REAL_SPARSE_MAX_ABS_ERROR
    assert assessment.sparse_residual_inf == REAL_SPARSE_RESIDUAL_INF
    assert assessment.fit_f0_ghz == REAL_FIT_F0_GHZ
    assert assessment.fit_q == REAL_FIT_Q
    assert assessment.fit_depth_db == REAL_FIT_DEPTH_DB
    # Tolerance, not exact equality: the assessment recomputes this
    # residual from analytic_s21_db(), and math.log10 can differ by
    # 1 ulp between C libraries, so a Windows/macOS recomputation
    # gives ~1e-18 dB here instead of the Linux-recorded 0.0 dB.
    assert (
        abs(assessment.fit_max_abs_residual_db - REAL_FIT_MAX_ABS_RESIDUAL_DB) <= 1e-12
    )


def test_retained_repeat_run_matches_canonical() -> None:
    canonical = json.loads(RETAINED_RUN.read_bytes())
    repeat = json.loads(RETAINED_REPEAT_RUN.read_bytes())
    for key in canonical:
        if key in ("results",):
            for subkey in canonical[key]:
                if subkey == "runtime_seconds":
                    continue
                assert repeat[key][subkey] == canonical[key][subkey]
            continue
        assert repeat[key] == canonical[key], key


def test_retained_reference_comparison() -> None:
    comparison = json.loads(
        (EVIDENCE_DIR / "scipy-reference-comparison.json").read_bytes()
    )
    assert comparison["sparse_residual_recomputed_stdlib"] == REAL_SPARSE_RESIDUAL_INF
    assert comparison["fit_max_abs_residual_recomputed_stdlib"] == (
        REAL_FIT_MAX_ABS_RESIDUAL_DB
    )
    assert comparison["run_record_assessment_all_gates_pass"] is True
    assert comparison["repeat_run_numbers_identical"] is True


def test_retained_negative_controls_all_rejected() -> None:
    controls = json.loads((EVIDENCE_DIR / "scipy-negative-controls.json").read_bytes())[
        "controls"
    ]
    assert set(controls) == {
        "wrong_schema",
        "wrong_solution",
        "wrong_rhs",
        "wrong_fit",
        "inconsistent_fitted_s21",
        "missing_field",
        "truncated_json",
    }
    assert all(entry["rejected"] is True for entry in controls.values())


# --- Probe registration ------------------------------------------------------


def test_probe_spec_registered_for_28() -> None:
    spec = load_probe_specs()[28]
    assert spec.modules == ("scipy",)
    assert spec.executables == ()
    assert spec.env_var is None


def test_probe_target_missing_when_scipy_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "scipy":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "scipy", None)
    target = next(t for t in load_targets() if t.id == 28)
    probe = probe_target(target, load_probe_specs()[28])
    assert probe.status == MISSING


# --- Absent-tool path (deterministic, no SciPy) -------------------------------


def test_adapter_skips_when_scipy_absent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "scipy":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "scipy", None)
    monkeypatch.delenv("TEXTLAYOUT_SCIPY", raising=False)
    assert discover_scipy() is None
    assert scipy_available() is False
    adapter = ScipyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "absent")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    assert adapter.to_evidence(result)["status"].name == "SKIPPED_SOLVER_ABSENT"


# --- Fake-SciPy execute path (deterministic, no real SciPy) -------------------


class _FakeSparseMatrix:
    """Minimal ``scipy.sparse`` matrix stand-in (tridiagonal, dense-backed)."""

    def __init__(self, dense: list[list[float]]) -> None:
        self._dense = [[float(v) for v in row] for row in dense]

    def __matmul__(self, other: Any) -> Any:
        vec = [float(v) for v in np.asarray(other, dtype=float).ravel()]
        return np.array(
            [sum(row[j] * vec[j] for j in range(len(vec))) for row in self._dense],
            dtype=float,
        )

    def toarray(self) -> Any:
        return np.array(self._dense, dtype=float)


def _fake_diags(
    diagonals: Any, offsets: Any, format: str | None = None
) -> _FakeSparseMatrix:
    del format
    diags = [np.asarray(d, dtype=float).ravel() for d in diagonals]
    offs = [int(o) for o in offsets]
    n = len(diags[offs.index(0)])
    dense = [[0.0] * n for _ in range(n)]
    for diag, off in zip(diags, offs):
        for k, value in enumerate(diag):
            # diags layout: for offset off, element k sits at
            # (k, k+off) for off >= 0 and (k-off, k) for off < 0.
            if off >= 0:
                i, j = k, k + off
            else:
                i, j = k - off, k
            dense[i][j] = float(value)
    return _FakeSparseMatrix(dense)


def _fake_spsolve(matrix: Any, b: Any) -> Any:
    """Dense Gaussian elimination with partial pivoting (first principles)."""

    dense = [[float(v) for v in row] for row in matrix.toarray()]
    rhs = [float(v) for v in np.asarray(b, dtype=float).ravel()]
    n = len(rhs)
    aug = [dense[i] + [rhs[i]] for i in range(n)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot][col]) == 0.0:
            raise ValueError("singular matrix")
        aug[col], aug[pivot] = aug[pivot], aug[col]
        for row in range(col + 1, n):
            factor = aug[row][col] / aug[col][col]
            for k in range(col, n + 1):
                aug[row][k] -= factor * aug[col][k]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        x[i] = (aug[i][n] - sum(aug[i][j] * x[j] for j in range(i + 1, n))) / aug[i][i]
    return np.array(x, dtype=float)


class _FakeLeastSquaresResult:
    def __init__(self, x: Any, nfev: int, cost: float, optimality: float) -> None:
        self.x = np.asarray(x, dtype=float)
        self.nfev = nfev
        self.cost = cost
        self.optimality = optimality


def _fake_least_squares(
    fun: Any,
    x0: Any,
    bounds: Any = (-np.inf, np.inf),
    x_scale: Any = 1.0,
    xtol: float = 1e-8,
    ftol: float = 1e-8,
    gtol: float = 1e-8,
) -> _FakeLeastSquaresResult:
    """Nelder-Mead simplex minimisation of ``0.5 * ||fun(x)||^2``.

    A damped Gauss-Newton was tried first and crawls along
    the problem's narrow curved valley (the 21-point notch is
    0.0003 GHz wide against a 0.01 GHz grid step, so f0, Q and
    depth trade against each other almost freely off the
    centre point); Nelder-Mead's adaptive simplex follows the
    valley and converges from the pinned start (5.999, 9000,
    -19) to the analytic truth. The initial simplex steps are
    1% of ``|x0|`` per coordinate -- large enough to span the
    valley, small enough not to jump over the notch. Bounds
    are enforced by clipping. Deterministic: no randomness.
    """

    del x_scale, xtol, ftol, gtol
    x_start = np.asarray(x0, dtype=float).copy()
    low = np.asarray(bounds[0], dtype=float)
    high = np.asarray(bounds[1], dtype=float)
    n = len(x_start)
    nfev = 0

    def cost_of(p: Any) -> float:
        nonlocal nfev
        nfev += 1
        r = np.asarray(fun(np.asarray(p, dtype=float)), dtype=float).ravel()
        return float(0.5 * np.dot(r, r))

    steps = np.array(
        [0.01 * abs(float(v)) if float(v) != 0.0 else 0.01 for v in x_start],
        dtype=float,
    )
    simplex = [np.clip(x_start, low, high)]
    for j in range(n):
        point = np.array(simplex[0], dtype=float)
        point[j] += steps[j]
        simplex.append(np.clip(point, low, high))
    values = [cost_of(p) for p in simplex]
    for _ in range(60000):
        order = np.argsort(values)
        simplex = [simplex[i] for i in order]
        values = [values[i] for i in order]
        if values[0] < 1e-28:
            break
        centroid = np.mean(simplex[:-1], axis=0)
        reflected = np.clip(centroid + (centroid - simplex[-1]), low, high)
        cost_reflected = cost_of(reflected)
        if cost_reflected < values[0]:
            expanded = np.clip(centroid + 2.0 * (centroid - simplex[-1]), low, high)
            cost_expanded = cost_of(expanded)
            if cost_expanded < cost_reflected:
                simplex[-1], values[-1] = expanded, cost_expanded
            else:
                simplex[-1], values[-1] = reflected, cost_reflected
        elif cost_reflected < values[-2]:
            simplex[-1], values[-1] = reflected, cost_reflected
        else:
            contracted = np.clip(centroid + 0.5 * (simplex[-1] - centroid), low, high)
            cost_contracted = cost_of(contracted)
            if cost_contracted < values[-1]:
                simplex[-1], values[-1] = contracted, cost_contracted
            else:
                for i in range(1, n + 1):
                    simplex[i] = np.clip(
                        simplex[0] + 0.5 * (simplex[i] - simplex[0]), low, high
                    )
                    values[i] = cost_of(simplex[i])
    best = simplex[0]
    residuals = np.asarray(fun(best), dtype=float).ravel()
    nfev += 1
    optimality = float(np.max(np.abs(residuals))) if len(residuals) else 0.0
    return _FakeLeastSquaresResult(best, nfev, float(values[0]), optimality)


def _install_fake_scipy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Install a fake ``scipy`` backed by a real on-disk package directory.

    The fake package directory is written under ``tmp_path`` so the
    module origin is a real, platform-native path (see the h5py
    fake for why a placeholder path does not survive Windows path
    normalisation). The ``sys.path`` snapshot keeps the adapter's
    path mutation test-local.
    """

    pkg_dir = tmp_path / "fake-scipy" / "scipy"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    init_file = pkg_dir / "__init__.py"
    init_file.write_text(
        f'"""Fake scipy package (test-only)."""\n\n__version__ = "{SCIPY_VERSION}"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "path", list(sys.path))
    fake = types.ModuleType("scipy")
    fake.__file__ = str(init_file)
    fake.__spec__ = importlib.machinery.ModuleSpec(
        "scipy", loader=None, origin=str(init_file)
    )
    fake.__path__ = [str(pkg_dir)]
    fake.__version__ = SCIPY_VERSION
    fake.sparse = types.SimpleNamespace(
        diags=_fake_diags,
        linalg=types.SimpleNamespace(spsolve=_fake_spsolve),
    )
    fake.optimize = types.SimpleNamespace(least_squares=_fake_least_squares)
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "scipy":
            return importlib.machinery.ModuleSpec(
                "scipy", loader=None, origin=str(init_file)
            )
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "scipy", fake)
    monkeypatch.delenv("TEXTLAYOUT_SCIPY", raising=False)


def test_fake_scipy_execute_passes_gates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_fake_scipy(monkeypatch, tmp_path)
    assert scipy_available() is True
    assert scipy_version() == SCIPY_VERSION
    assert numpy_version() is not None
    adapter = ScipyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert (
        result.extracted_quantities["sparse_max_abs_error"] <= GATE_MAX_ABS_SOLVE_ERROR
    )
    assert (
        result.extracted_quantities["sparse_residual_inf"]
        <= GATE_MAX_ABS_SPARSE_RESIDUAL
    )
    assert abs(result.extracted_quantities["fit_f0_ghz"] - F0_GHZ) <= (
        GATE_MAX_ABS_FIT_F0_ERROR_GHZ
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
    assessment = adapter.parse(result.artifacts["run"])
    assert assessment.all_gates_pass is True


def test_fake_scipy_parse_rejects_tampered_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_fake_scipy(monkeypatch, tmp_path)
    adapter = ScipyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake2")
    result = adapter.execute(prepared)
    record = json.loads(Path(result.artifacts["run"]).read_bytes())
    record["x_solved"] = [v + 1.0 for v in record["x_solved"]]
    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError):
        adapter.parse(tampered)


def test_fake_scipy_execute_gate_failure_has_no_verified_comparison(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A failed probe must not mint an in-tolerance comparison (Codex P2).

    The fake spsolve is patched to return a wrong vector while the
    notch fit still converges, so only the sparse-solve gates fail.
    The executed result must carry no target comparison, so
    physics_verified stays False even though the run record keeps
    every number for diagnosis.
    """

    _install_fake_scipy(monkeypatch, tmp_path)

    def _wrong_spsolve(a: Any, b: Any) -> Any:
        return _fake_spsolve(a, b) + 1.0

    monkeypatch.setattr(sys.modules["scipy"].sparse.linalg, "spsolve", _wrong_spsolve)
    adapter = ScipyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake-fail")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.target_comparison is None
    assert result.physics_verified is False
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"].name == "SIMULATION_INVALID"


def test_fake_scipy_execute_nan_solution_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A solve with an interior NaN must fail, not pass gates (Codex P2).

    Python's max() silently discards an interior NaN, so without
    an explicit finiteness check the [1, 2, 3, 4, NaN, 6, 7, 8]
    vector reduces to a 0.0 error and passes every gate.
    """

    _install_fake_scipy(monkeypatch, tmp_path)

    def _nan_spsolve(a: Any, b: Any) -> Any:
        x = _fake_spsolve(a, b).copy()
        x[4] = float("nan")
        return x

    monkeypatch.setattr(sys.modules["scipy"].sparse.linalg, "spsolve", _nan_spsolve)
    adapter = ScipyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake-nan-x")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert result.physics_verified is False


def test_fake_scipy_execute_nan_fit_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A non-finite least_squares result must fail, not pass gates (Codex P2)."""

    _install_fake_scipy(monkeypatch, tmp_path)
    real_least_squares = sys.modules["scipy"].optimize.least_squares

    def _nan_least_squares(*args: Any, **kwargs: Any) -> Any:
        fitted = real_least_squares(*args, **kwargs)
        fitted.x = np.array([float("nan"), 10000.0, -20.0])
        return fitted

    monkeypatch.setattr(
        sys.modules["scipy"].optimize, "least_squares", _nan_least_squares
    )
    adapter = ScipyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake-nan-fit")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert result.physics_verified is False


def test_verify_rejects_nan_and_negative_quantities(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """NaN/negative quantities must not pass verify() (Codex P2).

    Upper-bound gate comparisons pass NaN vacuously (NaN > gate is
    False), so a tampered extracted quantity must be rejected on
    finiteness/non-negativity before any gate is evaluated.
    """

    _install_fake_scipy(monkeypatch, tmp_path)
    adapter = ScipyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake-nan")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True
    for key, bad in (
        ("fit_q", float("nan")),
        ("fit_depth_db", float("nan")),
        ("fit_max_abs_residual_db", float("nan")),
        ("sparse_max_abs_error", float("nan")),
        ("sparse_residual_inf", float("nan")),
        ("sparse_max_abs_error", -1.0),
        ("sparse_residual_inf", -1.0),
        ("fit_max_abs_residual_db", -1.0),
    ):
        tampered = dataclasses.replace(
            result,
            extracted_quantities={**result.extracted_quantities, key: bad},
        )
        assert adapter.verify(tampered) is False
        assert adapter.to_evidence(tampered)["status"].name == "SIMULATION_INVALID"


def test_to_evidence_uses_recorded_numpy_version(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Evidence provenance uses the executed NumPy version (Codex P2)."""

    _install_fake_scipy(monkeypatch, tmp_path)
    adapter = ScipyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake-np")
    assert adapter.to_evidence(prepared)["numpy_version"] == "unknown"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert (
        adapter.to_evidence(result)["numpy_version"]
        == result.extracted_quantities["numpy_version"]
    )


# --- Live tests (real pinned SciPy 1.18.1; skip when absent) -----------------


@pytest.mark.skipif(not scipy_available(), reason="pinned scipy 1.18.1 not installed")
def test_live_execute_passes_gates(tmp_path: Path) -> None:
    assert scipy_version() == SCIPY_VERSION
    # NumPy's version is informational, not gated: record the
    # runtime version accurately rather than requiring the version
    # from the retained Linux run (2.5.5).
    runtime_numpy = numpy_version()
    assert runtime_numpy is not None
    adapter = ScipyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 4
    quantities = result.extracted_quantities
    assert quantities["numpy_version"] == runtime_numpy
    assert adapter.to_evidence(result)["numpy_version"] == runtime_numpy
    assert quantities["all_gates_pass"] is True
    assert quantities["sparse_max_abs_error"] == REAL_SPARSE_MAX_ABS_ERROR
    assert quantities["sparse_residual_inf"] == REAL_SPARSE_RESIDUAL_INF
    assert quantities["fit_f0_ghz"] == REAL_FIT_F0_GHZ
    assert quantities["fit_q"] == REAL_FIT_Q
    assert quantities["fit_depth_db"] == REAL_FIT_DEPTH_DB
    assert quantities["fit_max_abs_residual_db"] == REAL_FIT_MAX_ABS_RESIDUAL_DB
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
    assert adapter.parse(result.artifacts["run"]).all_gates_pass is True
    assert adapter.parse(Path(result.artifacts["run"])).fit_f0_ghz == REAL_FIT_F0_GHZ


@pytest.mark.skipif(not scipy_available(), reason="pinned scipy 1.18.1 not installed")
def test_live_probe_target_found_with_version() -> None:
    target = next(t for t in load_targets() if t.id == 28)
    probe = probe_target(target, load_probe_specs()[28], import_modules=True)
    assert probe.status == FOUND
    assert probe.version == SCIPY_VERSION


@pytest.mark.skipif(not scipy_available(), reason="pinned scipy 1.18.1 not installed")
def test_live_verify_retained_result() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    result = SimulationResult(
        status="executed",
        solver="scipy",
        readiness_level=4,
        reason="retained #028 run",
        artifacts={"run": str(RETAINED_RUN)},
        extracted_quantities={
            "sparse_max_abs_error": record["sparse_max_abs_error"],
            "sparse_residual_inf": record["sparse_residual_inf"],
            "fit_f0_ghz": record["fit_f0_ghz"],
            "fit_q": record["fit_q"],
            "fit_depth_db": record["fit_depth_db"],
            "fit_max_abs_residual_db": record["fit_max_abs_residual_db"],
            "all_gates_pass": True,
        },
    )
    adapter = ScipyAdapter()
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
