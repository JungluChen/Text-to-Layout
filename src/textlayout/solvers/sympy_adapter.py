"""Typed SymPy adapter: symbolic transmon Duffing derivation probe.

SymPy (``github.com/sympy/sympy``) is the BSD-licensed Python
library for symbolic mathematics. In Text-to-Layout it is the
symbolic-derivation counterpart of the numeric circuit probes:
theory formulas for circuits and resonators -- here the
transmon Duffing approximation for the 0-1 transition
frequency ``f01`` and the anharmonicity ``alpha`` from the
Josephson and charging energies ``EJ``/``EC`` -- are derived
symbolically first, simplified with SymPy, and only then
turned into numbers with ``lambdify``. The bounded scope is
the one deterministic surface that can be executed headless
on this machine and checked against predeclared truth with
an independent re-read: the perturbative transmon levels
``E_m = sqrt(8 EJ EC)(m + 1/2) - EC (6 m^2 + 6 m + 3) / 12``
are differentiated symbolically into ``f01 = E_1 - E_0``,
``f12 = E_2 - E_1`` and ``alpha = f12 - f01``, each identity
is verified by ``simplify`` to be exactly the closed form
(``sqrt(8 EJ EC) - EC``, ``sqrt(8 EJ EC) - 2 EC``, ``-EC``),
the closed forms are evaluated at the repo's known anchor
(``EJ = 30 GHz``, ``EC = 0.35 GHz``) and compared against
the exact charge-basis diagonalization anchor from theory
chapter 03 (``f01 = 8.8002 GHz``, ``alpha = -386.7 MHz``).

Three SymPy behaviours are recorded, not hidden. First, the
comparison is against the exact-diagonalization anchor, not
against SymPy's own output: the Duffing approximation is a
first-order perturbative result, so its ``f01`` sits 0.17%
above the exact anchor and its ``alpha`` 9.49% above it --
both inside their stated gates (0.5% and 12%), and the gates
judge the approximation error, not float printing. Second,
the symbolic identities are exact: ``simplify`` reduces
each derived difference to the closed form with zero
remainder, so a wrong level formula fails the derivation
gates before any number is produced. Third, the numeric
evaluation is checked two ways: the ``lambdify``-compiled
functions must agree with the same closed forms evaluated
directly from first principles with the standard library
(gate 1e-12), and the repeat run reproduces the derivation
and run records byte-for-byte (verified: two runs,
identical file sha256 values). Fourth, SymPy is an optional
dependency of the repository (it is not in ``pyproject.toml``;
it arrives only as a transitive dependency of scqubits, which
is why the manifest documents the reproducible isolated
install as kind ``pip-pinned``), so the adapter still
lazy-imports SymPy and returns ``SKIPPED_SOLVER_ABSENT``
when the pinned 1.14.0 is not the installation discovery
selects. No other SymPy surface (solvers, printing, code
generation, matrices, series, or any full-toolkit claim) is
covered.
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

SYMPY_SOURCE = "https://github.com/sympy/sympy"
#: Pinned SymPy: 1.14.0, the latest stable release at review
#: time (GitHub release tag ``1.14.0``, published
#: 2025-04-27; the tag points directly at this commit).
#: 1.15.0rc1-rc3 exist only as prereleases, so there is no
#: pin-vs-latest gap for stable releases. SymPy is not in
#: ``pyproject.toml``; it is installed on demand from the
#: pinned PyPI wheel (see the manifest).
SYMPY_VERSION = "1.14.0"
#: GitHub release tag ``1.14.0`` (2025-04-27) points
#: directly at this commit.
SYMPY_PIN = "fe935ceb303891d1f8bea4c03b19fd9ec9464b02"
#: Annotated tag ``sympy-1.14.0`` points at tag object
#: ``2f9c274d2021b5a43de627f703d3a8f8955a1038`` whose
#: target is this commit; recorded for completeness.
SYMPY_TAG_TARGET = "16fa855354eb7bcabd3fe10993841e03b1382692"
#: PyPI wheel ``sympy-1.14.0-py3-none-any.whl``
#: (6,299,353 bytes), the pinned install artifact on this
#: machine (CPython 3.12, x86_64). SymPy publishes one
#: universal wheel per version, so the wheel -- not the
#: sdist -- is the pinned artifact.
SYMPY_WHEEL = "sympy-1.14.0-py3-none-any.whl"
SYMPY_WHEEL_SHA256 = "e091cc3e99d2141a0ba2847328f5479b05d94a6635cb96148ccb3f34671bd8f5"
#: PyPI sdist ``sympy-1.14.0.tar.gz`` (7,793,921 bytes),
#: recorded for completeness.
SYMPY_SDIST_SHA256 = "d3d3fe8df1e5a0b42f0e7bdf50541697dbe7d23746e894990c030e2b05e72517"
#: GitHub API ``license`` field is NOASSERTION, but the
#: repository LICENSE file is the BSD-style licence
#: (Copyright (c) 2006-2023 SymPy Development Team) and the
#: PyPI record says ``BSD``.
SYMPY_LICENSE = "BSD"
#: mpmath resolved by pip for ``sympy==1.14.0``: 1.3.0, the
#: latest release at install time. Recorded, not gated.
MPMATH_VERSION = "1.3.0"
SYMPY_ENV_VAR = "TEXTLAYOUT_SYMPY"
SYMPY_CACHE_DIRNAME = "textlayout-sympy"

#: Fixed smoke case: the transmon Duffing derivation at the
#: Koch representative values from theory chapter 03.
COMPONENT_NAME = "SympyProbe"
PROBE_FILE = "sympy_derivation.json"
RUN_FILE = "sympy_run.json"
INPUT_FILE = "sympy_smoke_input.json"
DERIVATION_SCHEMA = "textlayout.sympy-derivation.v1"
RUN_SCHEMA = "textlayout.sympy-run.v1"
EJ_GHZ = 30.0
EC_GHZ = 0.35
#: Exact charge-basis diagonalization anchor, theory
#: chapter 03 (``docs/theory-foundation`` in the paper
#: workspace): Koch representative values EJ = 30 GHz,
#: EC = 0.35 GHz give f01 = 8.8002 GHz, alpha = -386.7 MHz.
F01_ANCHOR_GHZ = 8.8002
ALPHA_ANCHOR_GHZ = -0.3867
#: Pinned SymPy 1.14.0 ``str()`` of the simplified derived
#: expressions (canonical symbol order EC before EJ).
F01_EXPR_STR = "2*sqrt(2)*sqrt(EC)*sqrt(EJ) - EC"
F12_EXPR_STR = "2*sqrt(2)*sqrt(EC)*sqrt(EJ) - 2*EC"
ALPHA_EXPR_STR = "-EC"

#: Acceptance gates, set after the isolated 1.14.0 run on
#: this machine (see ``docs/integrations/sympy.md``). The
#: 0.5% f01 gate and the 12% alpha gate judge the Duffing
#: approximation against the exact anchor: the approximation
#: itself is 0.17% high on f01 and 9.49% high on alpha at
#: EJ/EC ~ 86, so the gates admit the honest approximation
#: error while still rejecting a wrong formula (alpha = -2 EC
#: would err by 81%, alpha = 0 by 100%). The 1e-12 gate on
#: the lambdified evaluation judges the numeric compilation,
#: not the approximation.
GATE_MAX_REL_F01_ERROR = 0.005
GATE_MAX_REL_ALPHA_ERROR = 0.12
GATE_MAX_LAMBDIFY_REL_ERROR = 1e-12


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def duffing_f01_ghz(ej_ghz: float, ec_ghz: float) -> float:
    """Duffing f01 = sqrt(8 EJ EC) - EC (first principles)."""

    return math.sqrt(8.0 * ej_ghz * ec_ghz) - ec_ghz


def duffing_f12_ghz(ej_ghz: float, ec_ghz: float) -> float:
    """Duffing f12 = sqrt(8 EJ EC) - 2 EC (first principles)."""

    return math.sqrt(8.0 * ej_ghz * ec_ghz) - 2.0 * ec_ghz


def duffing_alpha_ghz(ej_ghz: float, ec_ghz: float) -> float:
    """Duffing anharmonicity alpha = f12 - f01 = -EC."""

    return -ec_ghz


class SympyInput(BaseModel):
    """Explicit inputs for the fixed transmon derivation smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    sympy_version: str = Field(default=SYMPY_VERSION, pattern=r"^1\.14\.0$")
    wheel_sha256: str = Field(default=SYMPY_WHEEL_SHA256, min_length=64, max_length=64)
    git_pin: str = Field(default=SYMPY_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    derivation_file: str = Field(default=PROBE_FILE)
    ej_ghz: float = Field(default=EJ_GHZ, gt=0)
    ec_ghz: float = Field(default=EC_GHZ, gt=0)
    command: str = Field(
        default=(
            "SympyProbe: transmon Duffing derivation (EJ 30 GHz, "
            "EC 0.35 GHz); SymPy symbols EJ/EC, perturbative "
            "levels E_m, simplify f01/f12/alpha to closed forms, "
            "lambdify, evaluate at the anchor, compare against "
            "the exact charge-basis anchor f01 8.8002 GHz, "
            "alpha -386.7 MHz"
        )
    )


class SympyDerivationAssessment(BaseModel):
    """Strict reading of a ``sympy_derivation.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.sympy-derivation\.v1$",
    )
    sympy_version: str = Field(pattern=r"^1\.14\.0$")
    f01_expr: str
    f12_expr: str
    alpha_expr: str
    derivation_exact_f01: bool
    derivation_exact_f12: bool
    derivation_exact_alpha: bool
    f01_ghz: float = Field(gt=0)
    alpha_ghz: float = Field(lt=0)
    f01_direct_ghz: float = Field(gt=0)
    alpha_direct_ghz: float = Field(lt=0)
    lambdify_max_rel_error: float = Field(ge=0)


class SympyRunAssessment(BaseModel):
    """Strict reading of a ``sympy_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.sympy-run\.v1$",
    )
    sympy_version: str = Field(pattern=r"^1\.14\.0$")
    f01_expr: str
    f12_expr: str
    alpha_expr: str
    derivation_exact_f01: bool
    derivation_exact_f12: bool
    derivation_exact_alpha: bool
    f01_ghz: float = Field(gt=0)
    alpha_ghz: float = Field(lt=0)
    rel_f01_error: float = Field(ge=0)
    rel_alpha_error: float = Field(ge=0)
    lambdify_max_rel_error: float = Field(ge=0)
    derivation_sha256: str = Field(min_length=64, max_length=64)
    derivation_bytes: int = Field(gt=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> SympyInput:
    """The one predeclared smoke case, from the module-level truth."""

    return SympyInput()


# --- Analytic comparison (stdlib only) --------------------------------------


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"sympy run {field} is not a number: {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"sympy run {field} is not finite: {value!r}")
    return number


def _count(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"sympy run {field} is not an integer: {value!r}")
    return int(value)


def _hex64(value: Any, field: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(c not in "0123456789abcdef" for c in value)
    ):
        raise ValueError(f"sympy run {field} is not 64 hex: {value!r}")
    return value


def gate_results(
    *,
    sympy_version: str,
    derivation_exact_f01: bool,
    derivation_exact_f12: bool,
    derivation_exact_alpha: bool,
    f01_expr: str,
    f12_expr: str,
    alpha_expr: str,
    rel_f01_error: float,
    rel_alpha_error: float,
    lambdify_max_rel_error: float,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    return {
        "sympy_version_is_1.14.0": sympy_version == SYMPY_VERSION,
        "derivation_f01_exact": derivation_exact_f01,
        "derivation_f12_alpha_exact": derivation_exact_f12 and derivation_exact_alpha,
        "f01_within_0.5pct": rel_f01_error <= GATE_MAX_REL_F01_ERROR,
        "alpha_within_12pct": rel_alpha_error <= GATE_MAX_REL_ALPHA_ERROR,
        "lambdify_agrees_with_symbolic": (
            lambdify_max_rel_error <= GATE_MAX_LAMBDIFY_REL_ERROR
        ),
        "expressions_match_pinned": (
            f01_expr == F01_EXPR_STR
            and f12_expr == F12_EXPR_STR
            and alpha_expr == ALPHA_EXPR_STR
        ),
    }


def assess_sympy_derivation(derivation: dict[str, Any]) -> SympyDerivationAssessment:
    """Validate a derivation record and judge it against the gates.

    The lambdified numbers are recomputed here from the
    recorded EJ/EC with the standard-library closed forms,
    never trusted from the record itself, so a tampered
    record cannot pass by editing a number. The recorded
    expression strings must equal the pinned closed forms,
    so a tampered record cannot pass by keeping the numbers
    and replacing the symbolic evidence either.
    """

    try:
        schema = derivation["schema"]
        if schema != DERIVATION_SCHEMA:
            raise ValueError(
                f"sympy derivation schema is not {DERIVATION_SCHEMA}: {schema!r}"
            )
        sympy_version = derivation["sympy_version"]
        if not isinstance(sympy_version, str):
            raise ValueError(
                f"sympy derivation sympy_version is not a string: {sympy_version!r}"
            )
        ej = _finite_number(derivation["ej_ghz"], "ej_ghz")
        ec = _finite_number(derivation["ec_ghz"], "ec_ghz")
        if ej != EJ_GHZ or ec != EC_GHZ:
            raise ValueError(
                "sympy derivation EJ/EC are not the predeclared anchor values"
            )
        f01_expr = derivation["f01_expr"]
        f12_expr = derivation["f12_expr"]
        alpha_expr = derivation["alpha_expr"]
        for label, value, pinned in (
            ("f01_expr", f01_expr, F01_EXPR_STR),
            ("f12_expr", f12_expr, F12_EXPR_STR),
            ("alpha_expr", alpha_expr, ALPHA_EXPR_STR),
        ):
            if not isinstance(value, str) or not value:
                raise ValueError(f"sympy derivation {label} is not a non-empty string")
            if value != pinned:
                raise ValueError(
                    f"sympy derivation {label} {value!r} does not match the pinned "
                    f"form {pinned!r}"
                )
        exact = derivation["derivation_exact"]
        if not isinstance(exact, dict):
            raise ValueError("sympy derivation derivation_exact is not an object")
        exact_f01 = exact.get("f01")
        exact_f12 = exact.get("f12")
        exact_alpha = exact.get("alpha")
        if exact_f01 is not True or exact_f12 is not True or exact_alpha is not True:
            raise ValueError(
                f"sympy derivation derivation_exact is not all true: {exact!r}"
            )
        f01 = _finite_number(derivation["f01_ghz"], "f01_ghz")
        alpha = _finite_number(derivation["alpha_ghz"], "alpha_ghz")
        f01_direct = _finite_number(derivation["f01_direct_ghz"], "f01_direct_ghz")
        alpha_direct = _finite_number(
            derivation["alpha_direct_ghz"], "alpha_direct_ghz"
        )
        expected_f01 = duffing_f01_ghz(ej, ec)
        expected_alpha = duffing_alpha_ghz(ej, ec)
        if rel_err(f01, expected_f01) > GATE_MAX_LAMBDIFY_REL_ERROR:
            raise ValueError(
                f"sympy derivation f01 {f01} is not the closed form {expected_f01}"
            )
        if rel_err(alpha, expected_alpha) > GATE_MAX_LAMBDIFY_REL_ERROR:
            raise ValueError(
                f"sympy derivation alpha {alpha} is not the closed form {expected_alpha}"
            )
        if rel_err(f01_direct, expected_f01) > GATE_MAX_LAMBDIFY_REL_ERROR:
            raise ValueError(
                f"sympy derivation f01_direct {f01_direct} is not the closed form "
                f"{expected_f01}"
            )
        if rel_err(alpha_direct, expected_alpha) > GATE_MAX_LAMBDIFY_REL_ERROR:
            raise ValueError(
                f"sympy derivation alpha_direct {alpha_direct} is not the closed "
                f"form {expected_alpha}"
            )
        lambdify_max = max(rel_err(f01, expected_f01), rel_err(alpha, expected_alpha))
        recorded_lambdify = _finite_number(
            derivation["lambdify_max_rel_error"], "lambdify_max_rel_error"
        )
        if recorded_lambdify != lambdify_max:
            raise ValueError(
                f"sympy derivation lambdify_max_rel_error {recorded_lambdify} "
                f"is not the recomputed {lambdify_max}"
            )
        return SympyDerivationAssessment(
            record_schema=schema,
            sympy_version=sympy_version,
            f01_expr=f01_expr,
            f12_expr=f12_expr,
            alpha_expr=alpha_expr,
            derivation_exact_f01=True,
            derivation_exact_f12=True,
            derivation_exact_alpha=True,
            f01_ghz=f01,
            alpha_ghz=alpha,
            f01_direct_ghz=f01_direct,
            alpha_direct_ghz=alpha_direct,
            lambdify_max_rel_error=lambdify_max,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"sympy derivation record is missing required fields: {exc}"
        ) from exc


def assess_sympy_run(run: dict[str, Any]) -> SympyRunAssessment:
    """Validate a run record and judge it against the gates.

    The gates are recomputed here from the recorded EJ/EC
    and the recorded numbers, never trusted from the record's
    own ``all_gates_pass`` flag, so a tampered record cannot
    pass by editing the flag. The recorded lambdified values
    are judged against the closed forms evaluated from first
    principles; the recorded relative errors against the
    exact-diagonalization anchors are recomputed; the
    recorded expression strings must equal the pinned
    strings; the recorded derivation hash must be 64 hex.
    """

    try:
        schema = run["schema"]
        if schema != RUN_SCHEMA:
            raise ValueError(f"sympy run schema is not {RUN_SCHEMA}: {schema!r}")
        sympy_version = run["sympy_version"]
        if not isinstance(sympy_version, str):
            raise ValueError(
                f"sympy run sympy_version is not a string: {sympy_version!r}"
            )
        ej = _finite_number(run["ej_ghz"], "ej_ghz")
        ec = _finite_number(run["ec_ghz"], "ec_ghz")
        if ej != EJ_GHZ or ec != EC_GHZ:
            raise ValueError("sympy run EJ/EC are not the predeclared anchor values")
        f01_expr = run["f01_expr"]
        f12_expr = run["f12_expr"]
        alpha_expr = run["alpha_expr"]
        for label, value in (
            ("f01_expr", f01_expr),
            ("f12_expr", f12_expr),
            ("alpha_expr", alpha_expr),
        ):
            if not isinstance(value, str) or not value:
                raise ValueError(f"sympy run {label} is not a non-empty string")
        exact = run["derivation_exact"]
        if not isinstance(exact, dict):
            raise ValueError("sympy run derivation_exact is not an object")
        exact_f01 = exact.get("f01")
        exact_f12 = exact.get("f12")
        exact_alpha = exact.get("alpha")
        if exact_f01 is not True or exact_f12 is not True or exact_alpha is not True:
            raise ValueError(f"sympy run derivation_exact is not all true: {exact!r}")
        f01 = _finite_number(run["f01_ghz"], "f01_ghz")
        alpha = _finite_number(run["alpha_ghz"], "alpha_ghz")
        expected_f01 = duffing_f01_ghz(ej, ec)
        expected_alpha = duffing_alpha_ghz(ej, ec)
        lambdify_max = max(rel_err(f01, expected_f01), rel_err(alpha, expected_alpha))
        if lambdify_max > GATE_MAX_LAMBDIFY_REL_ERROR:
            raise ValueError(
                f"sympy run lambdified values disagree with the closed forms: "
                f"lambdify_max_rel_error {lambdify_max}"
            )
        recorded_lambdify = _finite_number(
            run["lambdify_max_rel_error"], "lambdify_max_rel_error"
        )
        if recorded_lambdify != lambdify_max:
            raise ValueError(
                f"sympy run lambdify_max_rel_error {recorded_lambdify} is not "
                f"the recomputed {lambdify_max}"
            )
        rel_f01 = rel_err(f01, F01_ANCHOR_GHZ)
        rel_alpha = rel_err(alpha, ALPHA_ANCHOR_GHZ)
        recorded_rel_f01 = _finite_number(run["rel_f01_error"], "rel_f01_error")
        recorded_rel_alpha = _finite_number(run["rel_alpha_error"], "rel_alpha_error")
        if recorded_rel_f01 != rel_f01 or recorded_rel_alpha != rel_alpha:
            raise ValueError(
                "sympy run recorded anchor errors do not match the recomputed "
                f"values: {recorded_rel_f01} / {recorded_rel_alpha} vs "
                f"{rel_f01} / {rel_alpha}"
            )
        derivation_sha = _hex64(run["derivation_sha256"], "derivation_sha256")
        derivation_bytes = _count(run["derivation_bytes"], "derivation_bytes")
        results = run["results"]
        if not isinstance(results, dict):
            raise ValueError("sympy run results is not an object")
        if results.get("solver_success") is not True:
            raise ValueError("sympy run results solver_success is not true")
        if _count(results.get("return_code"), "return_code") != 0:
            raise ValueError("sympy run results return_code is not 0")
        gates = gate_results(
            sympy_version=sympy_version,
            derivation_exact_f01=True,
            derivation_exact_f12=True,
            derivation_exact_alpha=True,
            f01_expr=f01_expr,
            f12_expr=f12_expr,
            alpha_expr=alpha_expr,
            rel_f01_error=rel_f01,
            rel_alpha_error=rel_alpha,
            lambdify_max_rel_error=lambdify_max,
        )
        all_pass = all(gates.values())
        return SympyRunAssessment(
            record_schema=schema,
            sympy_version=sympy_version,
            f01_expr=f01_expr,
            f12_expr=f12_expr,
            alpha_expr=alpha_expr,
            derivation_exact_f01=True,
            derivation_exact_f12=True,
            derivation_exact_alpha=True,
            f01_ghz=f01,
            alpha_ghz=alpha,
            rel_f01_error=rel_f01,
            rel_alpha_error=rel_alpha,
            lambdify_max_rel_error=lambdify_max,
            derivation_sha256=derivation_sha,
            derivation_bytes=derivation_bytes,
            return_code=0,
            solver_success=True,
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"sympy run record is missing required fields: {exc}") from exc


# --- Discovery + lazy import -------------------------------------------------


def _discovered_parent(explicit: str | None = None) -> Path | None:
    """Parent directory of the discovered ``sympy`` package, or None."""

    location = discover_sympy(explicit)
    if location is None:
        return None
    return Path(location).parent


def _import_selected(module_name: str, explicit: str | None = None) -> Any | None:
    """Import ``module_name`` from the installation discovery selected.

    The discovered location (explicit path, ``TEXTLAYOUT_SYMPY``,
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


def _import_sympy(explicit: str | None = None) -> Any | None:
    """Import ``sympy`` from the installation discovery selected."""

    return _import_selected("sympy", explicit)


def _metadata_version_for(parent: str | None) -> str | None:
    """Distribution version of ``sympy`` belonging to ``parent``.

    The metadata must belong to the installation discovery
    selected: a distribution whose dist-info directory is not
    under the selected parent is rejected, so a version from
    another installation can never stand in for the selected
    one. Used only as a cross-check on the module's own
    ``__version__`` (see :func:`sympy_version`).
    """

    try:
        dist = importlib.metadata.distribution("sympy")
    except importlib.metadata.PackageNotFoundError:
        return None
    if parent is not None:
        dist_path = getattr(dist, "_path", None)
        if dist_path is not None:
            dist_str = str(dist_path)
            if dist_str != parent and not dist_str.startswith(parent + os.sep):
                return None
    return dist.version


def sympy_version(explicit: str | None = None) -> str | None:
    """Installed ``sympy`` version from the discovered installation, or None.

    The version comes from the module's own ``__version__``
    attribute, read from the module discovery selected, and is
    cross-checked against distribution metadata belonging to
    the same installation when that metadata is available: a
    mismatch means the import and the metadata disagree about
    which installation is in use, and None is returned.
    """

    module = _import_sympy(explicit)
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


def mpmath_version(explicit: str | None = None) -> str | None:
    """mpmath version from the discovered install's environment, or None."""

    module = _import_selected("mpmath", explicit)
    if module is None:
        return None
    version = getattr(module, "__version__", None)
    return version if isinstance(version, str) and version else None


def discover_sympy(explicit: str | None = None) -> str | None:
    """Return the installed ``sympy`` package location, or None.

    Order: explicit path, ``TEXTLAYOUT_SYMPY``, then the
    importable ``sympy`` package. Discovery never installs,
    downloads, or executes any SymPy workload beyond the
    version import.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(SYMPY_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "__init__.py":
            return str(candidate.parent)
        if candidate.is_dir():
            pkg = candidate / "sympy"
            if pkg.is_dir() and (pkg / "__init__.py").is_file():
                return str(pkg)
            if (candidate / "__init__.py").is_file():
                return str(candidate)
    try:
        spec = importlib.util.find_spec("sympy")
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


def sympy_available(explicit: str | None = None) -> bool:
    """True only when the pinned SymPy 1.14.0 is present."""

    if discover_sympy(explicit) is None:
        return False
    return sympy_version(explicit) == SYMPY_VERSION


# --- Symbolic derivation -----------------------------------------------------


def _derive(sympy: Any) -> dict[str, Any]:
    """Derive the Duffing f01/f12/alpha closed forms with SymPy.

    The perturbative transmon levels ``E_m = sqrt(8 EJ EC)
    (m + 1/2) - EC (6 m^2 + 6 m + 3) / 12`` are differentiated
    symbolically; each difference is simplified and checked
    against its closed form exactly. The closed forms are
    compiled with ``lambdify`` and evaluated at the anchor
    EJ/EC, and the same closed forms are evaluated directly
    from first principles with the standard library so the
    numeric compilation is judged, not trusted.
    """

    ej, ec = sympy.symbols("EJ EC", positive=True)
    root = sympy.sqrt(8 * ej * ec)

    def level(m: int) -> Any:
        return root * (m + sympy.Rational(1, 2)) - ec * (6 * m**2 + 6 * m + 3) / 12

    f01_expr = sympy.simplify(level(1) - level(0))
    f12_expr = sympy.simplify(level(2) - level(1))
    alpha_expr = sympy.simplify(f12_expr - f01_expr)
    exact = {
        "f01": bool(sympy.simplify(f01_expr - (sympy.sqrt(8 * ej * ec) - ec)) == 0),
        "f12": bool(sympy.simplify(f12_expr - (sympy.sqrt(8 * ej * ec) - 2 * ec)) == 0),
        "alpha": bool(sympy.simplify(alpha_expr + ec) == 0),
    }
    f01_fn = sympy.lambdify((ej, ec), f01_expr, "math")
    alpha_fn = sympy.lambdify((ej, ec), alpha_expr, "math")
    f01_value = float(f01_fn(EJ_GHZ, EC_GHZ))
    alpha_value = float(alpha_fn(EJ_GHZ, EC_GHZ))
    f01_direct = duffing_f01_ghz(EJ_GHZ, EC_GHZ)
    alpha_direct = duffing_alpha_ghz(EJ_GHZ, EC_GHZ)
    lambdify_max = max(
        rel_err(f01_value, f01_direct),
        rel_err(alpha_value, alpha_direct),
    )
    return {
        "f01_expr": str(f01_expr),
        "f12_expr": str(f12_expr),
        "alpha_expr": str(alpha_expr),
        "derivation_exact": exact,
        "f01_ghz": f01_value,
        "alpha_ghz": alpha_value,
        "f01_direct_ghz": f01_direct,
        "alpha_direct_ghz": alpha_direct,
        "lambdify_max_rel_error": lambdify_max,
    }


# --- Evidence validation -----------------------------------------------------


def _validated_quantity_evidence(result: SimulationResult) -> QuantityEvidence | None:
    """Validate an executed result from its own data; never trust the cached flag.

    Returns the shared-contract :class:`QuantityEvidence` for
    the headline lambdified f01 when -- and only when -- the
    result's own numbers pass *every* acceptance gate and the
    retained solver outputs exist, are non-empty, and
    re-validate by content: the retained run record is
    re-judged by :func:`assess_sympy_run` (which recomputes
    from the recorded EJ/EC and numbers and never trusts the
    flag), and the retained derivation record is re-read and
    re-judged by :func:`assess_sympy_derivation` with its
    hash and byte count matching the run record. A result
    whose artifacts were deleted, replaced with unrelated
    content, or whose quantities were tampered with, or whose
    ``all_gates_pass`` flag was forged returns None: the flag
    alone can never mint ``PHYSICS_VERIFIED``. The contract
    model's own validator is the last word: it re-enforces
    file existence, finite values, and error within tolerance
    structurally.
    """

    if result.solver != "sympy" or result.status != "executed":
        return None
    quantities = result.extracted_quantities
    if quantities.get("all_gates_pass") is not True:
        return None
    f01 = quantities.get("f01_ghz")
    if isinstance(f01, bool) or not isinstance(f01, (int, float)):
        return None
    f01_number = float(f01)
    if not math.isfinite(f01_number):
        return None
    if rel_err(f01_number, F01_ANCHOR_GHZ) > GATE_MAX_REL_F01_ERROR:
        return None
    rel_f01 = quantities.get("rel_f01_error")
    if isinstance(rel_f01, bool) or not isinstance(rel_f01, (int, float)):
        return None
    if float(rel_f01) > GATE_MAX_REL_F01_ERROR:
        return None
    artifacts = result.artifacts
    output_files: list[str] = []
    for key in ("run", "derivation"):
        path = artifacts.get(key)
        if not isinstance(path, str) or not path:
            return None
        output_files.append(path)
    try:
        run_record = json.loads(Path(output_files[0]).read_bytes())
        if not isinstance(run_record, dict):
            return None
        if not assess_sympy_run(run_record).all_gates_pass:
            return None
        retained_derivation = run_record.get("derivation")
        if not isinstance(retained_derivation, dict):
            return None
        derivation_sha = quantities.get("derivation_sha256")
        derivation_bytes = quantities.get("derivation_bytes")
        if not isinstance(derivation_sha, str) or len(derivation_sha) != 64:
            return None
        if not isinstance(derivation_bytes, int) or isinstance(derivation_bytes, bool):
            return None
        if retained_derivation.get("sha256") != derivation_sha:
            return None
        if retained_derivation.get("bytes") != derivation_bytes:
            return None
        derivation_data = Path(output_files[1]).read_bytes()
        if len(derivation_data) != derivation_bytes:
            return None
        if hashlib.sha256(derivation_data).hexdigest() != derivation_sha:
            return None
        derivation_record = json.loads(derivation_data)
        if not isinstance(derivation_record, dict):
            return None
        assess_sympy_derivation(derivation_record)
        if derivation_record.get("f01_ghz") != f01_number:
            return None
        return QuantityEvidence(
            quantity="SymPy Duffing f01 vs exact-diagonalization anchor 8.8002 GHz",
            target_value=F01_ANCHOR_GHZ,
            target_unit="GHz",
            extracted_value=f01_number,
            extracted_unit="GHz",
            error_percent=rel_err(f01_number, F01_ANCHOR_GHZ) * 100.0,
            tolerance_percent=GATE_MAX_REL_F01_ERROR * 100.0,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"sympy {SYMPY_VERSION}",
            parser="textlayout.solvers.sympy_adapter.SympyAdapter.parse",
            output_files=output_files,
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class SympyAdapter:
    """Fixed-probe SymPy adapter satisfying ``SolverAdapter``."""

    name: str = "sympy"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_sympy(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return sympy_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed derivation smoke-case input; no derivation is run here.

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
                solver="sympy",
                readiness_level=0,
                reason=f"sympy probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="sympy",
                readiness_level=0,
                reason=f"sympy probe preparation failed: {exc}",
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
            solver="sympy",
            readiness_level=2,
            reason="sympy transmon Duffing derivation probe input prepared; no derivation run.",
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
        """Derive the Duffing closed forms with SymPy and evaluate them.

        ``executable`` is accepted for protocol conformance only: this
        adapter executes in-process (there is no separate solver
        binary; the langgraph module adapter follows the same
        convention). The installation executed is the one
        :func:`discover_sympy` selects (explicit path,
        ``TEXTLAYOUT_SYMPY``, or the ambient package), resolved
        through :func:`_import_sympy`, so an isolated install
        pointed at by the environment is actually the one that runs.
        """

        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="sympy",
                readiness_level=prepared.readiness_level,
                reason="Prepared sympy run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = SympyInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="sympy",
                readiness_level=prepared.readiness_level,
                reason=f"sympy probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="sympy",
                readiness_level=prepared.readiness_level,
                reason=(
                    "sympy 1.14.0 is not installed; returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # Static imports would make mypy resolve the optional
        # ``sympy`` package, which is not installed in every CI
        # configuration; importlib keeps the discovery lazy and
        # the adapter type-checkable. The import resolves through
        # discovery, so the selected isolated installation is the
        # one that runs (see _import_sympy); it returns None
        # instead of raising when no installation is importable.
        sympy = _import_sympy()
        if sympy is None:
            return SimulationResult(
                status="skipped",
                solver="sympy",
                readiness_level=prepared.readiness_level,
                reason=(
                    "sympy is not importable (discovery selected no "
                    "installation); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            derived = _derive(sympy)
            # The mpmath version recorded in the derivation and run
            # records comes from the imported module's own
            # ``__version__`` -- the installation that actually
            # executed -- not from distribution metadata, which is
            # ambient: under a test double it can disagree with the
            # runtime environment (CI: the fake-sympy run recorded
            # null from metadata while the module reported 1.3.0),
            # and a record whose bytes depend on it is not
            # reproducible.
            mpmath_version_value = mpmath_version()
            exact = derived["derivation_exact"]
            f01_value = float(derived["f01_ghz"])
            alpha_value = float(derived["alpha_ghz"])
            f01_direct = float(derived["f01_direct_ghz"])
            alpha_direct = float(derived["alpha_direct_ghz"])
            lambdify_max = float(derived["lambdify_max_rel_error"])
            rel_f01 = rel_err(f01_value, F01_ANCHOR_GHZ)
            rel_alpha = rel_err(alpha_value, ALPHA_ANCHOR_GHZ)
            gates = gate_results(
                sympy_version=sympy_version() or "",
                derivation_exact_f01=bool(exact["f01"]),
                derivation_exact_f12=bool(exact["f12"]),
                derivation_exact_alpha=bool(exact["alpha"]),
                f01_expr=str(derived["f01_expr"]),
                f12_expr=str(derived["f12_expr"]),
                alpha_expr=str(derived["alpha_expr"]),
                rel_f01_error=rel_f01,
                rel_alpha_error=rel_alpha,
                lambdify_max_rel_error=lambdify_max,
            )
            derivation_record: dict[str, Any] = {
                "schema": DERIVATION_SCHEMA,
                "producer": "textlayout.solvers.sympy_adapter.SympyAdapter.execute",
                "sympy_version": SYMPY_VERSION,
                "mpmath_version": mpmath_version_value,
                "wheel_sha256": SYMPY_WHEEL_SHA256,
                "git_pin": SYMPY_PIN,
                "component_name": inputs.component_name,
                "ej_ghz": inputs.ej_ghz,
                "ec_ghz": inputs.ec_ghz,
                "f01_expr": derived["f01_expr"],
                "f12_expr": derived["f12_expr"],
                "alpha_expr": derived["alpha_expr"],
                "derivation_exact": exact,
                "f01_ghz": f01_value,
                "alpha_ghz": alpha_value,
                "f01_direct_ghz": f01_direct,
                "alpha_direct_ghz": alpha_direct,
                "f01_anchor_ghz": F01_ANCHOR_GHZ,
                "alpha_anchor_ghz": ALPHA_ANCHOR_GHZ,
                "rel_f01_error": rel_f01,
                "rel_alpha_error": rel_alpha,
                "lambdify_max_rel_error": lambdify_max,
            }
            derivation_path = out / inputs.derivation_file
            # Explicit LF bytes, as for the input file above, so
            # the repeat run reproduces the record byte-for-byte.
            derivation_path.write_bytes(
                (json.dumps(derivation_record, indent=2) + "\n").encode("utf-8")
            )
            require_artifact(derivation_path, "sympy derivation record")
            derivation_bytes = derivation_path.read_bytes()
            derivation_sha = hashlib.sha256(derivation_bytes).hexdigest()
            # Independent re-read of the derivation record just
            # written: the run record only cites a derivation
            # that re-validates by content.
            assess_sympy_derivation(json.loads(derivation_bytes))
            record: dict[str, Any] = {
                "schema": RUN_SCHEMA,
                "engine": (
                    "sympy 1.14.0 SympyProbe: transmon Duffing "
                    "derivation (EJ 30 GHz, EC 0.35 GHz); SymPy "
                    "symbols EJ/EC, perturbative levels E_m, "
                    "simplify f01/f12/alpha to closed forms, "
                    "lambdify, evaluate at the anchor, compare "
                    "against the exact charge-basis anchor f01 "
                    "8.8002 GHz, alpha -386.7 MHz"
                ),
                "producer": "textlayout.solvers.sympy_adapter.SympyAdapter.execute",
                "sympy_version": SYMPY_VERSION,
                "mpmath_version": mpmath_version_value,
                "wheel_sha256": SYMPY_WHEEL_SHA256,
                "git_pin": SYMPY_PIN,
                "component_name": inputs.component_name,
                "derivation_file": inputs.derivation_file,
                "derivation_sha256": derivation_sha,
                "derivation_bytes": len(derivation_bytes),
                "derivation": {
                    "bytes": len(derivation_bytes),
                    "sha256": derivation_sha,
                },
                "ej_ghz": inputs.ej_ghz,
                "ec_ghz": inputs.ec_ghz,
                "f01_expr": derived["f01_expr"],
                "f12_expr": derived["f12_expr"],
                "alpha_expr": derived["alpha_expr"],
                "derivation_exact": exact,
                "f01_ghz": f01_value,
                "alpha_ghz": alpha_value,
                "f01_anchor_ghz": F01_ANCHOR_GHZ,
                "alpha_anchor_ghz": ALPHA_ANCHOR_GHZ,
                "rel_f01_error": rel_f01,
                "rel_alpha_error": rel_alpha,
                "lambdify_max_rel_error": lambdify_max,
                "results": {
                    "f01_ghz": f01_value,
                    "alpha_ghz": alpha_value,
                    "rel_f01_error": rel_f01,
                    "rel_alpha_error": rel_alpha,
                    "return_code": 0,
                    "solver_success": True,
                },
                "gates": {
                    "max_rel_f01_error": GATE_MAX_REL_F01_ERROR,
                    "max_rel_alpha_error": GATE_MAX_REL_ALPHA_ERROR,
                    "max_lambdify_rel_error": GATE_MAX_LAMBDIFY_REL_ERROR,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    INPUT_FILE: hashlib.sha256(
                        Path(artifacts["input"]).read_bytes()
                    ).hexdigest(),
                },
                "output_file_hashes": {
                    inputs.derivation_file: derivation_sha,
                },
            }
            run_path = out / RUN_FILE
            # Explicit LF bytes, as for the derivation record above.
            run_path.write_bytes((json.dumps(record, indent=2) + "\n").encode("utf-8"))
            require_artifact(run_path, "sympy run record")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="sympy",
                readiness_level=prepared.readiness_level,
                reason=f"sympy transmon Duffing derivation probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "f01_ghz": f01_value,
            "alpha_ghz": alpha_value,
            "f01_direct_ghz": f01_direct,
            "alpha_direct_ghz": alpha_direct,
            "rel_f01_error": rel_f01,
            "rel_alpha_error": rel_alpha,
            "lambdify_max_rel_error": lambdify_max,
            "derivation_exact_f01": bool(exact["f01"]),
            "derivation_exact_f12": bool(exact["f12"]),
            "derivation_exact_alpha": bool(exact["alpha"]),
            "derivation_sha256": derivation_sha,
            "derivation_bytes": len(derivation_bytes),
            "all_gates_pass": all_pass,
            "sympy_version": SYMPY_VERSION,
            "mpmath_version": mpmath_version_value,
            "wheel_sha256": SYMPY_WHEEL_SHA256,
            "git_pin": SYMPY_PIN,
        }
        artifacts.update(
            {
                "run": str(out / RUN_FILE),
                "derivation": str(out / inputs.derivation_file),
            }
        )
        return SimulationResult(
            status="executed",
            solver="sympy",
            readiness_level=4 if all_pass else 3,
            reason=(
                "sympy 1.14.0 transmon Duffing derivation probe executed; "
                "the symbolically derived f01 and alpha agree with the "
                "exact charge-basis anchor within the gates."
                if all_pass
                else "sympy 1.14.0 transmon Duffing derivation probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                f01_value,
                F01_ANCHOR_GHZ,
                GATE_MAX_REL_F01_ERROR * 100.0,
                "SymPy Duffing f01 vs exact-diagonalization anchor 8.8002 GHz",
            ),
            warnings=(
                "Fixed transmon Duffing derivation probe only; "
                "solvers, printing, code generation, matrices, "
                "series, and any full-toolkit claim are out of "
                "scope -- see docs/integrations/sympy.md.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"sympy {SYMPY_VERSION}",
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

    def parse(self, output: Path) -> SympyRunAssessment:
        """Read a ``sympy_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"sympy run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("sympy run record is not a JSON object")
        return assess_sympy_run(record)

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result re-validates from its own data.

        The cached ``all_gates_pass`` flag is necessary but never
        sufficient: the numbers are recomputed against the analytic
        constants, and the retained run record and derivation
        record must exist and be non-empty (see
        :func:`_validated_quantity_evidence`).
        """

        return _validated_quantity_evidence(result) is not None

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the sympy 1.14.0 transmon Duffing
        derivation probe (one fixed EJ/EC anchor) derives the
        f01/f12/alpha closed forms symbolically, verifies each
        identity exactly with ``simplify``, evaluates them with
        ``lambdify`` at EJ 30 GHz / EC 0.35 GHz, and compares
        the numbers against the exact charge-basis anchor
        within the stated gates. No solver, printing, code
        generation, matrix, series, or full-toolkit claim is
        implied.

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
            "schema": "textlayout.sympy-adapter-evidence.v1",
            "solver": "sympy",
            "required_sympy_version": SYMPY_VERSION,
            "sympy_version": SYMPY_VERSION,
            "mpmath_version": MPMATH_VERSION,
            "wheel_sha256": SYMPY_WHEEL_SHA256,
            "source_pin": SYMPY_PIN,
            "quantity": "SymPy Duffing f01 vs the exact-diagonalization "
            "anchor 8.8002 GHz, with the f01/f12/alpha closed forms "
            "derived symbolically, verified exactly with simplify, "
            "and evaluated with lambdify at EJ 30 GHz / EC 0.35 GHz",
            "gates": {
                "max_rel_f01_error": GATE_MAX_REL_F01_ERROR,
                "max_rel_alpha_error": GATE_MAX_REL_ALPHA_ERROR,
                "max_lambdify_rel_error": GATE_MAX_LAMBDIFY_REL_ERROR,
            },
            "quantity_evidence": quantity_evidence,
            "status": status,
        }


#: Re-exported for tests that build a derivation without the adapter.
__all__ = [
    "SYMPY_VERSION",
    "SYMPY_PIN",
    "SYMPY_TAG_TARGET",
    "SYMPY_WHEEL_SHA256",
    "SYMPY_SDIST_SHA256",
    "MPMATH_VERSION",
    "COMPONENT_NAME",
    "PROBE_FILE",
    "RUN_FILE",
    "INPUT_FILE",
    "EJ_GHZ",
    "EC_GHZ",
    "F01_ANCHOR_GHZ",
    "ALPHA_ANCHOR_GHZ",
    "F01_EXPR_STR",
    "F12_EXPR_STR",
    "ALPHA_EXPR_STR",
    "GATE_MAX_REL_F01_ERROR",
    "GATE_MAX_REL_ALPHA_ERROR",
    "GATE_MAX_LAMBDIFY_REL_ERROR",
    "SympyInput",
    "SympyRunAssessment",
    "SympyDerivationAssessment",
    "SympyAdapter",
    "assess_sympy_derivation",
    "assess_sympy_run",
    "default_input",
    "discover_sympy",
    "duffing_alpha_ghz",
    "duffing_f01_ghz",
    "duffing_f12_ghz",
    "gate_results",
    "mpmath_version",
    "rel_err",
    "sympy_available",
    "sympy_version",
]
