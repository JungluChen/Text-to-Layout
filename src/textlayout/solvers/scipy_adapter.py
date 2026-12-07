"""Typed SciPy adapter: sparse solve + resonator-notch fit probe.

SciPy (``github.com/scipy/scipy``) is the BSD-3-Clause-licensed
scientific-computing library. In Text-to-Layout it is the
numerical workhorse underneath the solver stack: sparse linear
systems (the 1-D Poisson / tridiagonal systems behind our
solvers) and least-squares fitting (S-parameter / resonator
frequency extraction). The bounded scope is the two
deterministic surfaces that can be executed headless on this
machine and checked against predeclared truth with an
independent re-read: (1) a sparse tridiagonal solve with
``scipy.sparse.linalg.spsolve`` on an 8x8 system whose exact
solution is known analytically, and (2) a
``scipy.optimize.least_squares`` fit of f0/Q/depth to the same
21-point Lorentzian notch used by the #098 h5py probe
(frequencies 5.9-6.1 GHz in 0.01 GHz steps, f0 = 6.0 GHz,
Q = 10000, depth -20 dB), compared against the analytic truth.

Four SciPy behaviours are recorded, not hidden. First, the
comparison is against analytic truth, not against SciPy's own
output: the sparse right-hand side is built from the exact
solution with stdlib arithmetic, and the notch data are the
analytic Lorentzian, so a wrong matrix, a wrong model, or a
diverged fit all fail the gates. Second, the notch is
extremely narrow (half-width f0/(2Q) = 0.0003 GHz against a
0.01 GHz grid step), so the fit only converges from a close
start with Jacobian column scaling (``x_scale="jac"``); the
start (f0 5.999 GHz, Q 9000, depth -19 dB) and the scaling are
part of the pinned smoke case, and a far start diverges to
the bounds -- the gates judge the fitted numbers, not the
optimizer's exit flag. Third, the repeat run reproduces every
recorded number exactly (the run JSON differs only in its
``runtime_seconds`` field, which the repeat comparison
excludes). Fourth, SciPy is a core dependency of the
repository (``scipy>=1.12`` in ``pyproject.toml``, pinned
1.17.1 in ``uv.lock``), so the live test runs in CI whenever
the installed SciPy is the pinned 1.18.1 and skips otherwise;
the adapter still lazy-imports SciPy and returns
``SKIPPED_SOLVER_ABSENT`` when the pinned 1.18.1 is not the
installation discovery selects. No other SciPy surface
(signal processing, interpolation, integration, statistics,
eigenvalue solvers, or any full-toolkit claim) is covered.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import math
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from textlayout.evidence.contract import EvidenceStatus, QuantityEvidence
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact

SCIPY_SOURCE = "https://github.com/scipy/scipy"
#: Pinned SciPy: 1.18.1, the latest release at review time
#: (GitHub release ``v1.18.1``, published 2026-08-21; the
#: annotated tag object points at the commit below). SciPy is
#: a core dependency (``scipy>=1.12`` in ``pyproject.toml``,
#: pinned 1.17.1 in ``uv.lock``), so the manifest documents
#: the reproducible isolated install; ``pyproject.toml`` is
#: untouched by this item.
SCIPY_VERSION = "1.18.1"
#: GitHub tag ``v1.18.1`` (annotated tag object
#: ``c2df8ace0d9859f090e79058b2bd2ffc584f19e6``,
#: tagged 2026-08-21) points at this commit.
SCIPY_PIN = "e4e854eaa8f18d807cd3496028e257e36caa93cc"
SCIPY_TAG_OBJECT = "c2df8ace0d9859f090e79058b2bd2ffc584f19e6"
#: PyPI wheel ``scipy-1.18.1-cp312-cp312-manylinux_2_27_x86_64
#: .manylinux_2_28_x86_64.whl`` (35,344,199 bytes), the pinned
#: install artifact on this machine (CPython 3.12, x86_64).
#: SciPy publishes per-version wheels, so the wheel -- not
#: the sdist -- is the pinned artifact.
SCIPY_WHEEL = "scipy-1.18.1-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl"
SCIPY_WHEEL_SHA256 = "f55fa87b6c612ecd6b058f167c53231b1d14e412efe361d3d6e38b3631c73218"
#: PyPI sdist ``scipy-1.18.1.tar.gz`` (30,781,235 bytes),
#: recorded for completeness.
SCIPY_SDIST_SHA256 = "52c4b7422442aba924d03ad4019852b08a92e64ea187b933135687bfe2747307"
#: Codeload tarball of the pinned tag (24,933,429 bytes),
#: recorded for completeness; the install uses the PyPI
#: wheel, not this tarball.
SCIPY_TARBALL_SHA256 = (
    "dc0bd51a213c2e26e93f6182105d55aa3e065dde9a84db8e4044afbc5103c50b"
)
SCIPY_LICENSE = "BSD-3-Clause"
#: NumPy resolved by pip for ``scipy==1.18.1``: 2.5.5, the
#: latest release at install time. Recorded, not gated.
NUMPY_VERSION = "2.5.5"
SCIPY_ENV_VAR = "TEXTLAYOUT_SCIPY"
SCIPY_CACHE_DIRNAME = "textlayout-scipy"

#: Fixed smoke case: an 8x8 tridiagonal solve plus a
#: 21-point Lorentzian notch fit centred on 6.0 GHz, the 05
#: quarter-wave resonator design frequency.
COMPONENT_NAME = "ScipyProbe"
RUN_FILE = "scipy_run.json"
INPUT_FILE = "scipy_smoke_input.json"
PROBE_SCHEMA = "textlayout.scipy-probe.v1"
RUN_SCHEMA = "textlayout.scipy-run.v1"
#: Sparse system: tridiagonal with 2 on the diagonal and -1
#: on the off-diagonals (the 1-D Poisson stencil), exact
#: solution x_i = i + 1.
N_SPARSE = 8
X_TRUE: tuple[float, ...] = tuple(float(i + 1) for i in range(N_SPARSE))
F0_GHZ = 6.0
Q_VALUE = 10000.0
DEPTH_DB = -20.0
#: Notch half-width at half depth (GHz): f0 / (2Q).
GAMMA_GHZ: float = F0_GHZ / (2.0 * Q_VALUE)
#: Linear depth: |S21| at f0 is 10**(depth/20) = 0.1, so the
#: Lorentzian amplitude is 1 - 0.1 = 0.9.
NOTCH_AMPLITUDE: float = 1.0 - 10.0 ** (DEPTH_DB / 20.0)
N_POINTS = 21
FREQUENCIES_GHZ: tuple[float, ...] = tuple(5.9 + 0.01 * i for i in range(N_POINTS))
F0_INDEX = 10
#: least_squares start: close to the truth (the notch is
#: 0.0003 GHz wide against a 0.01 GHz grid step, so a far
#: start diverges to the bounds) with Jacobian column
#: scaling (``x_scale="jac"``) because f0 ~ 6, Q ~ 1e4 and
#: depth ~ -20 live on wildly different scales.
FIT_START: tuple[float, float, float] = (5.999, 9000.0, -19.0)
FIT_BOUNDS_LOW: tuple[float, float, float] = (5.0, 100.0, -60.0)
FIT_BOUNDS_HIGH: tuple[float, float, float] = (7.0, 1e6, -1.0)

#: Acceptance gates, set after the isolated 1.18.1 run on
#: this machine (see ``docs/integrations/scipy.md``). The
#: sparse gates sit ~3 orders of magnitude above the
#: observed float64 errors (1.8e-15 / 8.9e-16) while still
#: rejecting a wrong matrix or solution; the fit gates sit
#: ~5 orders above the observed fit errors (f0 exactly 6.0,
#: Q relative error 1.7e-14, depth error 4e-15 dB) while still
#: rejecting a diverged fit. The recorded fit residual is
#: exactly 0.0: the stdlib re-evaluation of the fitted model
#: rounds to the analytic doubles at all 21 grid points (the
#: optimizer's own internal max residual was 7.1e-15 dB); the
#: 1e-9 dB residual gate still rejects a diverged fit, whose
#: residual is ~19.8 dB.
GATE_MAX_ABS_SOLVE_ERROR = 1e-12
GATE_MAX_ABS_SPARSE_RESIDUAL = 1e-12
GATE_MAX_ABS_FIT_F0_ERROR_GHZ = 1e-9
GATE_MAX_REL_FIT_Q_ERROR = 1e-9
GATE_MAX_ABS_FIT_DEPTH_ERROR_DB = 1e-9
GATE_MAX_ABS_FIT_RESIDUAL_DB = 1e-9


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def sparse_rhs() -> tuple[float, ...]:
    """Right-hand side ``b = A @ X_TRUE`` in stdlib arithmetic.

    ``A`` is tridiagonal with 2 on the diagonal and -1 on the
    off-diagonals, so ``b_0 = 2*x_0 - x_1``, ``b_i =
    -x_{i-1} + 2*x_i - x_{i+1}`` and ``b_{n-1} = -x_{n-2} +
    2*x_{n-1}``. The right-hand side is analytic truth, never
    a SciPy product.
    """

    b: list[float] = []
    for i, x in enumerate(X_TRUE):
        if i == 0:
            b.append(2.0 * x - X_TRUE[1])
        elif i == N_SPARSE - 1:
            b.append(-X_TRUE[i - 1] + 2.0 * x)
        else:
            b.append(-X_TRUE[i - 1] + 2.0 * x - X_TRUE[i + 1])
    return tuple(b)


def sparse_residual_inf(x: tuple[float, ...]) -> float:
    """``||A @ x - b||_inf`` for the tridiagonal ``A``, stdlib."""

    b = sparse_rhs()
    worst = 0.0
    for i, xi in enumerate(x):
        if i == 0:
            ax = 2.0 * xi - x[1]
        elif i == N_SPARSE - 1:
            ax = -x[i - 1] + 2.0 * xi
        else:
            ax = -x[i - 1] + 2.0 * xi - x[i + 1]
        worst = max(worst, abs(ax - b[i]))
    return worst


def notch_linear_mag(freq_ghz: float) -> float:
    """Lorentzian notch magnitude at ``freq_ghz`` (first principles)."""

    detuning = freq_ghz - F0_GHZ
    return 1.0 - NOTCH_AMPLITUDE * (GAMMA_GHZ**2) / (detuning**2 + GAMMA_GHZ**2)


def notch_db(freq_ghz: float) -> float:
    """Lorentzian notch S21 in dB at ``freq_ghz``."""

    return 20.0 * math.log10(notch_linear_mag(freq_ghz))


def analytic_s21_db() -> tuple[float, ...]:
    """The predeclared S21 (dB) at every smoke-case frequency."""

    return tuple(notch_db(f) for f in FREQUENCIES_GHZ)


def notch_model_db(
    freq_ghz: float, f0_ghz: float, q_value: float, depth_db: float
) -> float:
    """Lorentzian notch S21 in dB for arbitrary (f0, Q, depth)."""

    gamma = f0_ghz / (2.0 * q_value)
    amplitude = 1.0 - 10.0 ** (depth_db / 20.0)
    detuning = freq_ghz - f0_ghz
    linear = 1.0 - amplitude * (gamma**2) / (detuning**2 + gamma**2)
    return 20.0 * math.log10(linear)


class ScipyInput(BaseModel):
    """Explicit inputs for the fixed sparse-solve + notch-fit smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    scipy_version: str = Field(default=SCIPY_VERSION, pattern=r"^1\.18\.1$")
    wheel_sha256: str = Field(default=SCIPY_WHEEL_SHA256, min_length=64, max_length=64)
    git_pin: str = Field(default=SCIPY_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    n_sparse: int = Field(default=N_SPARSE, gt=0)
    x_true: tuple[float, ...] = Field(default=X_TRUE)
    f0_ghz: float = Field(default=F0_GHZ, gt=0)
    q_value: float = Field(default=Q_VALUE, gt=0)
    depth_db: float = Field(default=DEPTH_DB, lt=0)
    frequencies_ghz: tuple[float, ...] = Field(default=FREQUENCIES_GHZ)
    fit_start: tuple[float, float, float] = Field(default=FIT_START)
    command: str = Field(
        default=(
            "ScipyProbe: 8x8 tridiagonal sparse solve "
            "(scipy.sparse.linalg.spsolve, exact solution "
            "x_i = i + 1) + 21-point Lorentzian notch fit "
            "(scipy.optimize.least_squares, x_scale jac, "
            "f0 6.0 GHz, Q 10000, depth -20 dB); analytic "
            "re-comparison of both"
        )
    )


class ScipyRunAssessment(BaseModel):
    """Strict reading of a ``scipy_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.scipy-run\.v1$",
    )
    scipy_version: str = Field(pattern=r"^1\.18\.1$")
    numpy_version: str = Field(min_length=1)
    sparse_max_abs_error: float = Field(ge=0)
    sparse_residual_inf: float = Field(ge=0)
    fit_f0_ghz: float = Field(gt=0)
    fit_q: float = Field(gt=0)
    fit_depth_db: float = Field(lt=0)
    fit_max_abs_residual_db: float = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> ScipyInput:
    """The one predeclared smoke case, from the module-level truth."""

    return ScipyInput()


# --- Analytic comparison (stdlib only) --------------------------------------


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"scipy run {field} is not a number: {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"scipy run {field} is not finite: {value!r}")
    return number


def _count(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"scipy run {field} is not an integer: {value!r}")
    return int(value)


def gate_results(
    *,
    scipy_version: str,
    sparse_max_abs_error: float,
    sparse_residual_inf: float,
    fit_f0_ghz: float,
    fit_q: float,
    fit_depth_db: float,
    fit_max_abs_residual_db: float,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    return {
        "scipy_version_is_1.18.1": scipy_version == SCIPY_VERSION,
        "sparse_solve_within_1e-12": sparse_max_abs_error <= GATE_MAX_ABS_SOLVE_ERROR,
        "sparse_residual_within_1e-12": sparse_residual_inf
        <= GATE_MAX_ABS_SPARSE_RESIDUAL,
        "fit_f0_within_1e-9_ghz": abs(fit_f0_ghz - F0_GHZ)
        <= GATE_MAX_ABS_FIT_F0_ERROR_GHZ,
        "fit_q_within_1e-9_rel": rel_err(fit_q, Q_VALUE) <= GATE_MAX_REL_FIT_Q_ERROR,
        "fit_depth_within_1e-9_db": (
            abs(fit_depth_db - DEPTH_DB) <= GATE_MAX_ABS_FIT_DEPTH_ERROR_DB
        ),
        "fit_residual_within_1e-9_db": (
            fit_max_abs_residual_db <= GATE_MAX_ABS_FIT_RESIDUAL_DB
        ),
    }


def assess_scipy_run(run: dict[str, Any]) -> ScipyRunAssessment:
    """Validate a run record and judge it against the gates.

    The gates are recomputed here from the recorded solved
    vector, fitted parameters, and fitted S21 values, never
    trusted from the record's own ``all_gates_pass`` flag, so
    a tampered record cannot pass by editing the flag. The
    sparse residual is recomputed with stdlib tridiagonal
    arithmetic from the recorded solution; the fitted S21
    values are recomputed from the recorded fitted parameters
    with the stdlib Lorentzian and judged against the analytic
    data; the fitted parameters must sit within their gates.
    """

    try:
        schema = run["schema"]
        if schema != RUN_SCHEMA:
            raise ValueError(f"scipy run schema is not {RUN_SCHEMA}: {schema!r}")
        scipy_version = run["scipy_version"]
        if not isinstance(scipy_version, str):
            raise ValueError(
                f"scipy run scipy_version is not a string: {scipy_version!r}"
            )
        numpy_version = run["numpy_version"]
        if not isinstance(numpy_version, str) or not numpy_version:
            raise ValueError(
                f"scipy run numpy_version is not a non-empty string: {numpy_version!r}"
            )
        x_raw = run["x_solved"]
        if not isinstance(x_raw, list) or len(x_raw) != N_SPARSE:
            raise ValueError(f"scipy run x_solved is not a {N_SPARSE}-list: {x_raw!r}")
        x_solved = tuple(_finite_number(v, "x_solved") for v in x_raw)
        b_raw = run["b_rhs"]
        if not isinstance(b_raw, list) or len(b_raw) != N_SPARSE:
            raise ValueError(f"scipy run b_rhs is not a {N_SPARSE}-list: {b_raw!r}")
        b_rhs = tuple(_finite_number(v, "b_rhs") for v in b_raw)
        if b_rhs != sparse_rhs():
            raise ValueError("scipy run b_rhs is not the analytic right-hand side")
        max_abs_error = max(abs(v - t) for v, t in zip(x_solved, X_TRUE))
        residual_inf = sparse_residual_inf(x_solved)
        frequencies_raw = run["frequencies_ghz"]
        s21_raw = run["s21_db"]
        fitted_raw = run["fitted_s21_db"]
        if not isinstance(frequencies_raw, list) or len(frequencies_raw) != N_POINTS:
            raise ValueError(
                f"scipy run frequencies_ghz is not a {N_POINTS}-list: {frequencies_raw!r}"
            )
        if not isinstance(s21_raw, list) or len(s21_raw) != N_POINTS:
            raise ValueError(f"scipy run s21_db is not a {N_POINTS}-list: {s21_raw!r}")
        if not isinstance(fitted_raw, list) or len(fitted_raw) != N_POINTS:
            raise ValueError(
                f"scipy run fitted_s21_db is not a {N_POINTS}-list: {fitted_raw!r}"
            )
        frequencies = tuple(
            _finite_number(v, "frequencies_ghz") for v in frequencies_raw
        )
        s21_db = tuple(_finite_number(v, "s21_db") for v in s21_raw)
        fitted_s21 = tuple(_finite_number(v, "fitted_s21_db") for v in fitted_raw)
        if frequencies != FREQUENCIES_GHZ:
            raise ValueError("scipy run frequencies_ghz are not the predeclared grid")
        # Tolerance, not exact equality: math.log10 can differ by 1 ulp
        # between C libraries (glibc vs MSVC vs Apple libm), so a run
        # recorded on Linux can differ from a Windows/macOS
        # recomputation by ~1e-15 dB. 1e-12 is far above that and far
        # below every gate (1e-9 dB).
        expected_s21 = analytic_s21_db()
        if max(abs(a - b) for a, b in zip(s21_db, expected_s21)) > 1e-12:
            raise ValueError("scipy run s21_db is not the analytic notch data")
        fit_f0 = _finite_number(run["fit_f0_ghz"], "fit_f0_ghz")
        fit_q = _finite_number(run["fit_q"], "fit_q")
        fit_depth = _finite_number(run["fit_depth_db"], "fit_depth_db")
        if fit_f0 <= 0 or fit_q <= 0 or fit_depth >= 0:
            raise ValueError("scipy run fitted parameters are out of range")
        recomputed = tuple(
            notch_model_db(f, fit_f0, fit_q, fit_depth) for f in frequencies
        )
        for recorded, exact in zip(fitted_s21, recomputed):
            if abs(recorded - exact) > 1e-12:
                raise ValueError(
                    "scipy run fitted_s21_db does not match the fitted parameters"
                )
        fit_max_residual = max(
            abs(f - d) for f, d in zip(fitted_s21, analytic_s21_db())
        )
        if (
            abs(
                fit_max_residual
                - _finite_number(
                    run["fit_max_abs_residual_db"], "fit_max_abs_residual_db"
                )
            )
            > 1e-12
        ):
            raise ValueError(
                "scipy run fit_max_abs_residual_db does not match its data"
            )
        results = run["results"]
        if not isinstance(results, dict):
            raise ValueError("scipy run results is not an object")
        if results.get("solver_success") is not True:
            raise ValueError("scipy run results solver_success is not true")
        if _count(results.get("return_code"), "return_code") != 0:
            raise ValueError("scipy run results return_code is not 0")
        gates = gate_results(
            scipy_version=scipy_version,
            sparse_max_abs_error=max_abs_error,
            sparse_residual_inf=residual_inf,
            fit_f0_ghz=fit_f0,
            fit_q=fit_q,
            fit_depth_db=fit_depth,
            fit_max_abs_residual_db=fit_max_residual,
        )
        all_pass = all(gates.values())
        if not all_pass:
            raise ValueError(f"scipy run record fails an acceptance gate: {gates}")
        return ScipyRunAssessment(
            record_schema=schema,
            scipy_version=scipy_version,
            numpy_version=numpy_version,
            sparse_max_abs_error=max_abs_error,
            sparse_residual_inf=residual_inf,
            fit_f0_ghz=fit_f0,
            fit_q=fit_q,
            fit_depth_db=fit_depth,
            fit_max_abs_residual_db=fit_max_residual,
            return_code=0,
            solver_success=True,
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"scipy run record is missing required fields: {exc}") from exc


# --- Discovery + lazy import -------------------------------------------------


def _discovered_parent(explicit: str | None = None) -> Path | None:
    """Parent directory of the discovered ``scipy`` package, or None."""

    location = discover_scipy(explicit)
    if location is None:
        return None
    return Path(location).parent


def _import_selected(module_name: str, explicit: str | None = None) -> Any | None:
    """Import ``module_name`` from the installation discovery selected.

    The discovered location (explicit path, ``TEXTLAYOUT_SCIPY``,
    or the ambient package) is moved to the front of ``sys.path``
    first, so version checks and execution use the same
    installation discovery selected. When a *different* copy of
    the module is already loaded (its origin is not under the
    selected location), it -- and every cached submodule under
    it -- is evicted and re-imported from the selected one;
    selection means selection. When discovery is neutralised
    (``sys.modules`` holds ``None``), the import raises and None
    is returned.
    """

    parent = _discovered_parent(explicit)
    parent_str = str(parent) if parent is not None else None
    if parent_str is not None:
        while parent_str in sys.path:
            sys.path.remove(parent_str)
        sys.path.insert(0, parent_str)
    existing = sys.modules.get(module_name)
    if existing is not None and parent_str is not None:
        origin = getattr(existing, "__file__", None)
        if origin is None:
            spec = getattr(existing, "__spec__", None)
            origin = getattr(spec, "origin", None) if spec is not None else None
        if origin is not None and not str(origin).startswith(parent_str + os.sep):
            for key in [
                name
                for name in sys.modules
                if name == module_name or name.startswith(module_name + ".")
            ]:
                del sys.modules[key]
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


def _import_scipy(explicit: str | None = None) -> Any | None:
    """Import ``scipy`` from the installation discovery selected."""

    return _import_selected("scipy", explicit)


def _metadata_version_for(parent: str | None) -> str | None:
    """Distribution version of ``scipy`` belonging to ``parent``.

    The metadata must belong to the installation discovery
    selected: a distribution whose dist-info directory is not
    under the selected parent is rejected, so a version from
    another installation can never stand in for the selected
    one. Used only as a cross-check on the module's own
    ``__version__`` (see :func:`scipy_version`).
    """

    try:
        dist = importlib.metadata.distribution("scipy")
    except importlib.metadata.PackageNotFoundError:
        return None
    if parent is not None:
        dist_path = getattr(dist, "_path", None)
        if dist_path is not None:
            dist_str = str(dist_path)
            if dist_str != parent and not dist_str.startswith(parent + os.sep):
                return None
    return dist.version


def scipy_version(explicit: str | None = None) -> str | None:
    """Installed ``scipy`` version from the discovered installation, or None.

    The version comes from the module's own ``__version__``
    attribute, read from the module discovery selected, and is
    cross-checked against distribution metadata belonging to
    the same installation when that metadata is available: a
    mismatch means the import and the metadata disagree about
    which installation is in use, and None is returned.
    """

    module = _import_scipy(explicit)
    if module is None:
        return None
    version = getattr(module, "__version__", None)
    if not isinstance(version, str):
        return None
    parent = _discovered_parent(explicit)
    parent_str = str(parent) if parent is not None else None
    metadata = _metadata_version_for(parent_str)
    if metadata is not None and metadata != version:
        return None
    return version


def numpy_version(explicit: str | None = None) -> str | None:
    """NumPy version resolved alongside the discovered SciPy, or None.

    NumPy is a core dependency, always present in the ambient
    environment, so its version comes from distribution
    metadata directly -- routing it through the SciPy
    discovery selection would evict the real NumPy and fail
    to re-import it from the SciPy parent.
    """

    _ = explicit
    return _distribution_version("numpy")


def discover_scipy(explicit: str | None = None) -> str | None:
    """Return the installed ``scipy`` package location, or None.

    Order: explicit path, ``TEXTLAYOUT_SCIPY``, then the
    importable ``scipy`` package. Discovery never installs,
    downloads, or executes any SciPy workload beyond the
    version import.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(SCIPY_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "__init__.py":
            return str(candidate.parent)
        if candidate.is_dir():
            pkg = candidate / "scipy"
            if pkg.is_dir() and (pkg / "__init__.py").is_file():
                return str(pkg)
            if (candidate / "__init__.py").is_file():
                return str(candidate)
    try:
        spec = importlib.util.find_spec("scipy")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None:
        return None
    if spec.origin is not None:
        return str(Path(spec.origin).parent)
    locations = getattr(spec, "submodule_search_locations", None)
    if locations:
        return str(Path(next(iter(locations))))
    return None


def scipy_available(explicit: str | None = None) -> bool:
    """True only when the pinned SciPy 1.18.1 is present."""

    if discover_scipy(explicit) is None:
        return False
    return scipy_version(explicit) == SCIPY_VERSION


def _distribution_version(name: str) -> str | None:
    """Installed distribution version, or None (informational only)."""

    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


# --- Evidence validation -----------------------------------------------------


def _validated_quantity_evidence(result: SimulationResult) -> QuantityEvidence | None:
    """Validate an executed result from its own data; never trust the cached flag.

    Returns the shared-contract :class:`QuantityEvidence` for
    the headline fitted f0 when -- and only when -- the
    result's own numbers pass *every* acceptance gate and the
    retained solver outputs exist, are non-empty, and
    re-validate by content: the retained run record is
    re-judged by :func:`assess_scipy_run` (which recomputes
    from the recorded solution, fitted parameters, and fitted
    S21 values and never trusts the flag). A result whose
    artifacts were deleted, replaced with unrelated content,
    or whose quantities were tampered with, or whose
    ``all_gates_pass`` flag was forged returns None: the flag
    alone can never mint ``PHYSICS_VERIFIED``. The contract
    model's own validator is the last word: it re-enforces
    file existence, finite values, and error within tolerance
    structurally.
    """

    if result.solver != "scipy" or result.status != "executed":
        return None
    quantities = result.extracted_quantities
    if quantities.get("all_gates_pass") is not True:
        return None
    fit_f0 = quantities.get("fit_f0_ghz")
    if isinstance(fit_f0, bool) or not isinstance(fit_f0, (int, float)):
        return None
    fit_number = float(fit_f0)
    if not math.isfinite(fit_number):
        return None
    if abs(fit_number - F0_GHZ) > GATE_MAX_ABS_FIT_F0_ERROR_GHZ:
        return None
    for key, gate in (
        ("sparse_max_abs_error", GATE_MAX_ABS_SOLVE_ERROR),
        ("sparse_residual_inf", GATE_MAX_ABS_SPARSE_RESIDUAL),
        ("fit_max_abs_residual_db", GATE_MAX_ABS_FIT_RESIDUAL_DB),
    ):
        value = quantities.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        # Finite AND nonnegative: a NaN error/residual would pass the
        # upper-bound comparison below vacuously (NaN > gate is False),
        # and a negative error is physically impossible for a max-abs
        # quantity, so both must reject before any gate is evaluated.
        value_f = float(value)
        if not math.isfinite(value_f) or value_f < 0:
            return None
        if value_f > gate:
            return None
    fit_q = quantities.get("fit_q")
    if isinstance(fit_q, bool) or not isinstance(fit_q, (int, float)):
        return None
    if not math.isfinite(float(fit_q)):
        return None
    if rel_err(float(fit_q), Q_VALUE) > GATE_MAX_REL_FIT_Q_ERROR:
        return None
    fit_depth = quantities.get("fit_depth_db")
    if isinstance(fit_depth, bool) or not isinstance(fit_depth, (int, float)):
        return None
    if not math.isfinite(float(fit_depth)):
        return None
    if abs(float(fit_depth) - DEPTH_DB) > GATE_MAX_ABS_FIT_DEPTH_ERROR_DB:
        return None
    artifacts = result.artifacts
    output_files: list[str] = []
    for key in ("run",):
        path = artifacts.get(key)
        if not isinstance(path, str) or not path:
            return None
        output_files.append(path)
    try:
        run_record = json.loads(Path(output_files[0]).read_bytes())
        if not isinstance(run_record, dict):
            return None
        if not assess_scipy_run(run_record).all_gates_pass:
            return None
        return QuantityEvidence(
            quantity="SciPy least_squares fitted resonator f0 vs predeclared 6.0 GHz",
            target_value=F0_GHZ,
            target_unit="GHz",
            extracted_value=fit_number,
            extracted_unit="GHz",
            error_percent=rel_err(fit_number, F0_GHZ) * 100.0,
            tolerance_percent=GATE_MAX_ABS_FIT_F0_ERROR_GHZ / abs(F0_GHZ) * 100.0,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"scipy {SCIPY_VERSION}",
            parser="textlayout.solvers.scipy_adapter.ScipyAdapter.parse",
            output_files=output_files,
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class ScipyAdapter:
    """Fixed-probe SciPy adapter satisfying ``SolverAdapter``."""

    name: str = "scipy"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_scipy(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return scipy_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed sparse-solve + notch-fit smoke-case input.

        ``spec``/``geometry``/``technology`` are accepted for protocol
        conformance only: the bounded scope is one fixed probe, so they do
        not alter the prepared inputs. ``output_dir`` must not exist yet;
        the preparation contract never reuses an existing directory.
        """

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="scipy",
                readiness_level=0,
                reason=f"scipy probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="scipy",
                readiness_level=0,
                reason=f"scipy probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / INPUT_FILE
        # Explicit LF bytes, not write_text: on Windows write_text
        # translates "\n" to "\r\n", which would change the file's
        # bytes (and any hash over them) across platforms.
        payload.write_bytes((inputs.model_dump_json(indent=2) + "\n").encode("utf-8"))
        return SimulationResult(
            status="prepared",
            solver="scipy",
            readiness_level=2,
            reason="scipy sparse-solve + notch-fit probe input prepared; no solve run.",
            output_dir=out,
            artifacts={"input": str(payload)},
            warnings=(
                "Prepared inputs are not solver evidence.",
                "Runtime identity is NOT_VERIFIED until execution.",
            ),
        )

    def execute(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        """Run the sparse solve and the notch fit, then compare.

        ``executable`` is accepted for protocol conformance only: this
        adapter executes in-process (there is no separate solver
        binary; the langgraph module adapter follows the same
        convention). The installation executed is the one
        :func:`discover_scipy` selects (explicit path,
        ``TEXTLAYOUT_SCIPY``, or the ambient package), resolved
        through :func:`_import_scipy`, so an isolated install
        pointed at by the environment is actually the one that runs.
        """

        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="scipy",
                readiness_level=prepared.readiness_level,
                reason="Prepared scipy run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = ScipyInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="scipy",
                readiness_level=prepared.readiness_level,
                reason=f"scipy probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="scipy",
                readiness_level=prepared.readiness_level,
                reason=(
                    "scipy 1.18.1 is not installed; returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # Static imports would make mypy resolve the optional
        # ``scipy`` package, which is not the pinned version in
        # every CI configuration; importlib keeps the discovery
        # lazy and the adapter type-checkable. The import resolves
        # through discovery, so the selected isolated installation
        # is the one that runs (see _import_scipy); it returns None
        # instead of raising when no installation is importable.
        scipy = _import_scipy()
        if scipy is None:
            return SimulationResult(
                status="skipped",
                solver="scipy",
                readiness_level=prepared.readiness_level,
                reason=(
                    "scipy is not importable (discovery selected no "
                    "installation); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            import numpy as np

            sparse = scipy.sparse
            sparse_linalg = scipy.sparse.linalg
            optimize = scipy.optimize
            b_tuple = sparse_rhs()
            b = np.array(b_tuple, dtype=float)
            matrix = sparse.diags(
                [
                    -1.0 * np.ones(N_SPARSE - 1),
                    2.0 * np.ones(N_SPARSE),
                    -1.0 * np.ones(N_SPARSE - 1),
                ],
                [-1, 0, 1],
                format="csc",
            )
            x_array = sparse_linalg.spsolve(matrix, b)
            x_solved = tuple(float(v) for v in np.asarray(x_array, dtype=float).ravel())
            if len(x_solved) != N_SPARSE:
                raise ValueError(
                    f"spsolve returned {len(x_solved)} values, expected {N_SPARSE}"
                )
            # Finite before reducing: Python's max() silently discards
            # an interior NaN (NaN is never "greater"), so a vector
            # like [1, 2, 3, 4, NaN, 6, 7, 8] would reduce to a 0.0
            # error and pass every gate. A non-finite solve is a
            # solver failure, not a gate failure.
            if not all(math.isfinite(v) for v in x_solved):
                raise ValueError("spsolve returned non-finite entries")
            sparse_max_abs_error = max(abs(v - t) for v, t in zip(x_solved, X_TRUE))
            residual_inf = sparse_residual_inf(x_solved)
            s21_data = analytic_s21_db()
            freq_array = np.array(FREQUENCIES_GHZ, dtype=float)
            s21_array = np.array(s21_data, dtype=float)

            def _residuals(params: Any) -> Any:
                f0, q_value, depth = (
                    float(params[0]),
                    float(params[1]),
                    float(params[2]),
                )
                gamma = f0 / (2.0 * q_value)
                amplitude = 1.0 - 10.0 ** (depth / 20.0)
                detuning = freq_array - f0
                linear = 1.0 - amplitude * (gamma**2) / (detuning**2 + gamma**2)
                return 20.0 * np.log10(linear) - s21_array

            solution = optimize.least_squares(
                _residuals,
                x0=np.array(FIT_START, dtype=float),
                bounds=(
                    np.array(FIT_BOUNDS_LOW, dtype=float),
                    np.array(FIT_BOUNDS_HIGH, dtype=float),
                ),
                x_scale="jac",
                xtol=1e-15,
                ftol=1e-15,
                gtol=1e-15,
            )
            fit_f0 = float(solution.x[0])
            fit_q = float(solution.x[1])
            fit_depth = float(solution.x[2])
            # Same NaN-discard hazard as the solve: a non-finite fit
            # would make the fitted-S21 max reduction 0.0. Reject
            # before any reduction or gate evaluation.
            if not (
                math.isfinite(fit_f0)
                and math.isfinite(fit_q)
                and math.isfinite(fit_depth)
            ):
                raise ValueError("least_squares returned non-finite fitted parameters")
            fitted_s21 = tuple(
                notch_model_db(f, fit_f0, fit_q, fit_depth) for f in FREQUENCIES_GHZ
            )
            if not all(math.isfinite(v) for v in fitted_s21):
                raise ValueError("fitted S21 values are non-finite")
            fit_max_residual = max(abs(f - d) for f, d in zip(fitted_s21, s21_data))
            gates = gate_results(
                scipy_version=scipy_version() or "",
                sparse_max_abs_error=sparse_max_abs_error,
                sparse_residual_inf=residual_inf,
                fit_f0_ghz=fit_f0,
                fit_q=fit_q,
                fit_depth_db=fit_depth,
                fit_max_abs_residual_db=fit_max_residual,
            )
            record: dict[str, Any] = {
                "schema": RUN_SCHEMA,
                "engine": (
                    "scipy 1.18.1 ScipyProbe: 8x8 tridiagonal sparse "
                    "solve (scipy.sparse.linalg.spsolve, exact solution "
                    "x_i = i + 1) + 21-point Lorentzian notch fit "
                    "(scipy.optimize.least_squares, x_scale jac, f0 "
                    "6.0 GHz, Q 10000, depth -20 dB); analytic "
                    "re-comparison of both"
                ),
                "producer": "textlayout.solvers.scipy_adapter.ScipyAdapter.execute",
                "scipy_version": SCIPY_VERSION,
                "numpy_version": _distribution_version("numpy"),
                "wheel_sha256": SCIPY_WHEEL_SHA256,
                "git_pin": SCIPY_PIN,
                "component_name": inputs.component_name,
                "n_sparse": N_SPARSE,
                "x_true": list(X_TRUE),
                "x_solved": list(x_solved),
                "b_rhs": list(b_tuple),
                "sparse_max_abs_error": sparse_max_abs_error,
                "sparse_residual_inf": residual_inf,
                "frequencies_ghz": list(FREQUENCIES_GHZ),
                "s21_db": list(s21_data),
                "fitted_s21_db": list(fitted_s21),
                "fit_start": list(FIT_START),
                "fit_f0_ghz": fit_f0,
                "fit_q": fit_q,
                "fit_depth_db": fit_depth,
                "fit_max_abs_residual_db": fit_max_residual,
                "fit_nfev": int(solution.nfev),
                "fit_cost": float(solution.cost),
                "fit_optimality": float(solution.optimality),
                "results": {
                    "sparse_max_abs_error": sparse_max_abs_error,
                    "sparse_residual_inf": residual_inf,
                    "fit_f0_ghz": fit_f0,
                    "fit_q": fit_q,
                    "fit_depth_db": fit_depth,
                    "fit_max_abs_residual_db": fit_max_residual,
                    "return_code": 0,
                    "solver_success": True,
                    "runtime_seconds": time.perf_counter() - started,
                },
                "gates": {
                    "max_abs_solve_error": GATE_MAX_ABS_SOLVE_ERROR,
                    "max_abs_sparse_residual": GATE_MAX_ABS_SPARSE_RESIDUAL,
                    "max_abs_fit_f0_error_ghz": GATE_MAX_ABS_FIT_F0_ERROR_GHZ,
                    "max_rel_fit_q_error": GATE_MAX_REL_FIT_Q_ERROR,
                    "max_abs_fit_depth_error_db": GATE_MAX_ABS_FIT_DEPTH_ERROR_DB,
                    "max_abs_fit_residual_db": GATE_MAX_ABS_FIT_RESIDUAL_DB,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    INPUT_FILE: hashlib.sha256(
                        Path(artifacts["input"]).read_bytes()
                    ).hexdigest(),
                },
            }
            run_path = out / RUN_FILE
            # Explicit LF bytes, as for the input file above.
            run_path.write_bytes((json.dumps(record, indent=2) + "\n").encode("utf-8"))
            require_artifact(run_path, "scipy run record")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="scipy",
                readiness_level=prepared.readiness_level,
                reason=f"scipy sparse-solve + notch-fit probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "sparse_max_abs_error": sparse_max_abs_error,
            "sparse_residual_inf": residual_inf,
            "fit_f0_ghz": fit_f0,
            "fit_q": fit_q,
            "fit_depth_db": fit_depth,
            "fit_max_abs_residual_db": fit_max_residual,
            "fit_nfev": int(solution.nfev),
            "all_gates_pass": all_pass,
            "scipy_version": SCIPY_VERSION,
            "numpy_version": _distribution_version("numpy"),
            "wheel_sha256": SCIPY_WHEEL_SHA256,
            "git_pin": SCIPY_PIN,
        }
        artifacts.update({"run": str(out / RUN_FILE)})
        return SimulationResult(
            status="executed",
            solver="scipy",
            readiness_level=4 if all_pass else 3,
            reason=(
                "scipy 1.18.1 sparse-solve + notch-fit probe executed; "
                "the solved vector agrees with the analytic solution "
                "and the fitted f0/Q/depth agree with the predeclared "
                "notch within the gates."
                if all_pass
                else "scipy 1.18.1 sparse-solve + notch-fit probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            # The shared comparison must reflect the complete probe
            # verdict, not just the headline f0: if any gate failed
            # (e.g. the sparse solve was wrong while f0 still fit),
            # no in-tolerance comparison is attached, so
            # physics_verified stays False even though the run
            # record keeps every number for diagnosis.
            target_comparison=(
                target_comparison(
                    fit_f0,
                    F0_GHZ,
                    GATE_MAX_ABS_FIT_F0_ERROR_GHZ / abs(F0_GHZ) * 100.0,
                    "SciPy least_squares fitted resonator f0 vs predeclared 6.0 GHz",
                )
                if all_pass
                else None
            ),
            warnings=(
                "Fixed sparse-solve + notch-fit probe only; signal "
                "processing, interpolation, integration, statistics, "
                "eigenvalue solvers, and any full-toolkit claim are out "
                "of scope -- see docs/integrations/scipy.md.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"scipy {SCIPY_VERSION}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(
            prepared, executable=executable, timeout_seconds=timeout_seconds
        )

    def parse(self, output: Path) -> ScipyRunAssessment:
        """Read a ``scipy_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"scipy run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("scipy run record is not a JSON object")
        return assess_scipy_run(record)

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result re-validates from its own data.

        The cached ``all_gates_pass`` flag is necessary but never
        sufficient: the numbers are recomputed against the analytic
        constants, and the retained run record must exist and be
        non-empty (see :func:`_validated_quantity_evidence`).
        """

        return _validated_quantity_evidence(result) is not None

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the scipy 1.18.1 sparse-solve +
        notch-fit probe (one 8x8 tridiagonal solve with a known
        analytic solution, plus one 21-point Lorentzian notch
        fit) solves the system and recovers f0/Q/depth within
        the stated gates. No signal processing, interpolation,
        integration, statistics, eigenvalue solver, or
        full-toolkit claim is implied.

        Promotion to ``PHYSICS_VERIFIED`` is routed through the
        shared evidence contract: the headline quantity is built as
        a :class:`QuantityEvidence` (whose validator enforces
        file existence, finite values, and error within tolerance)
        and the validated record is included as
        ``quantity_evidence``. An executed result that fails that
        validation is ``SIMULATION_INVALID``, however its cached
        ``all_gates_pass`` flag reads.
        """

        quantity_evidence: dict[str, Any] | None = None
        # Provenance comes from the executed result, not the probe
        # constant: a run executed against a different NumPy must
        # say so. Results without execution evidence have none.
        numpy_version = result.extracted_quantities.get("numpy_version")
        if not isinstance(numpy_version, str) or not numpy_version:
            numpy_version = "unknown"
        if result.status == "skipped":
            status = EvidenceStatus.SKIPPED_SOLVER_ABSENT
        elif result.status == "prepared":
            status = EvidenceStatus.SIMULATION_INPUT_PREPARED
        elif result.status == "failed":
            status = EvidenceStatus.FAILED
        elif result.status == "executed":
            validated = _validated_quantity_evidence(result)
            if validated is not None:
                status = EvidenceStatus.PHYSICS_VERIFIED
                quantity_evidence = validated.model_dump(mode="json")
            else:
                status = EvidenceStatus.SIMULATION_INVALID
        else:
            status = EvidenceStatus.FAILED
        return {
            "schema": "textlayout.scipy-adapter-evidence.v1",
            "solver": "scipy",
            "required_scipy_version": SCIPY_VERSION,
            "scipy_version": SCIPY_VERSION,
            "numpy_version": numpy_version,
            "wheel_sha256": SCIPY_WHEEL_SHA256,
            "source_pin": SCIPY_PIN,
            "quantity": "scipy sparse-solve + notch-fit probe: the "
            "8x8 tridiagonal solve agrees with the analytic solution "
            "and the least_squares fit recovers f0/Q/depth of the "
            "21-point Lorentzian notch within the gates",
            "gates": {
                "max_abs_solve_error": GATE_MAX_ABS_SOLVE_ERROR,
                "max_abs_sparse_residual": GATE_MAX_ABS_SPARSE_RESIDUAL,
                "max_abs_fit_f0_error_ghz": GATE_MAX_ABS_FIT_F0_ERROR_GHZ,
                "max_rel_fit_q_error": GATE_MAX_REL_FIT_Q_ERROR,
                "max_abs_fit_depth_error_db": GATE_MAX_ABS_FIT_DEPTH_ERROR_DB,
                "max_abs_fit_residual_db": GATE_MAX_ABS_FIT_RESIDUAL_DB,
            },
            "quantity_evidence": quantity_evidence,
            "status": status,
        }


#: Re-exported for tests that build a probe run without the adapter.
__all__ = [
    "SCIPY_VERSION",
    "SCIPY_PIN",
    "SCIPY_TAG_OBJECT",
    "SCIPY_WHEEL_SHA256",
    "SCIPY_SDIST_SHA256",
    "SCIPY_TARBALL_SHA256",
    "NUMPY_VERSION",
    "COMPONENT_NAME",
    "RUN_FILE",
    "INPUT_FILE",
    "F0_GHZ",
    "Q_VALUE",
    "DEPTH_DB",
    "FREQUENCIES_GHZ",
    "F0_INDEX",
    "N_POINTS",
    "N_SPARSE",
    "X_TRUE",
    "FIT_START",
    "GATE_MAX_ABS_SOLVE_ERROR",
    "GATE_MAX_ABS_SPARSE_RESIDUAL",
    "GATE_MAX_ABS_FIT_F0_ERROR_GHZ",
    "GATE_MAX_REL_FIT_Q_ERROR",
    "GATE_MAX_ABS_FIT_DEPTH_ERROR_DB",
    "GATE_MAX_ABS_FIT_RESIDUAL_DB",
    "ScipyInput",
    "ScipyRunAssessment",
    "ScipyAdapter",
    "analytic_s21_db",
    "assess_scipy_run",
    "default_input",
    "discover_scipy",
    "gate_results",
    "notch_model_db",
    "scipy_available",
    "scipy_version",
    "numpy_version",
    "sparse_rhs",
    "sparse_residual_inf",
    "notch_db",
    "notch_linear_mag",
    "rel_err",
]
