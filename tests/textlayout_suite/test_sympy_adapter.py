"""SymPy typed adapter: absent-tool honesty, Duffing derivation, reference.

The deterministic tests run without SymPy installed: they exercise
the missing-module path, the analytic Duffing closed forms, the
strict run-record assessment on canned and tampered records, and
the adapter's run path behind a fake ``sympy`` module whose
symbols/simplify/lambdify surface is a tiny exact algebra over
monomials in EJ/EC (a placeholder path does not survive Windows
path normalisation, so the fake package directory is real on disk
under ``tmp_path``). The live test runs the adapter against the
real pinned SymPy 1.14.0; it runs whenever the pinned package is
importable and skips (never fails) when it is absent -- SymPy is
not in ``pyproject.toml`` but arrives as a transitive dependency
of scqubits (pinned 1.14.0 in ``uv.lock``), so the live test runs
in CI as well as locally.
"""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
import math
import sys
import types
from fractions import Fraction
from pathlib import Path
from typing import Any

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
from textlayout.solvers.sympy_adapter import (
    ALPHA_ANCHOR_GHZ,
    ALPHA_EXPR_STR,
    EC_GHZ,
    EJ_GHZ,
    F01_ANCHOR_GHZ,
    F01_EXPR_STR,
    F12_EXPR_STR,
    GATE_MAX_REL_ALPHA_ERROR,
    GATE_MAX_REL_F01_ERROR,
    SYMPY_PIN,
    SYMPY_VERSION,
    SYMPY_WHEEL_SHA256,
    SympyAdapter,
    SympyInput,
    assess_sympy_derivation,
    assess_sympy_run,
    default_input,
    discover_sympy,
    duffing_alpha_ghz,
    duffing_f01_ghz,
    duffing_f12_ghz,
    gate_results,
    mpmath_version,
    rel_err,
    sympy_available,
    sympy_version,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-07-113554"
RETAINED_RUN = EVIDENCE_DIR / "sympy_run.json"
RETAINED_DERIVATION = EVIDENCE_DIR / "sympy_derivation.json"
RETAINED_INPUT = EVIDENCE_DIR / "sympy_smoke_input.json"
RETAINED_REPEAT_RUN = EVIDENCE_DIR / "repeat-sympy_run.json"
RETAINED_REPEAT_DERIVATION = EVIDENCE_DIR / "repeat-sympy_derivation.json"

REAL_F01_GHZ = 8.81515138991168
REAL_ALPHA_GHZ = -0.35
REAL_REL_F01_ERROR = 0.0016989829676234368
REAL_REL_ALPHA_ERROR = 0.0949056115852082
REAL_DERIVATION_SHA256 = (
    "edf65d6767aabd712ad1ba1c843edd477027404d32248128abc818fadf56fd1c"
)
REAL_DERIVATION_BYTES = 892


def _spec_kwargs() -> dict[str, Any]:
    return {
        "spec": LayoutSpec(component="SympyProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _canned_derivation_record() -> dict[str, Any]:
    """A well-formed derivation record carrying the analytic truth."""

    return {
        "schema": "textlayout.sympy-derivation.v1",
        "sympy_version": SYMPY_VERSION,
        "ej_ghz": EJ_GHZ,
        "ec_ghz": EC_GHZ,
        "f01_expr": F01_EXPR_STR,
        "f12_expr": F12_EXPR_STR,
        "alpha_expr": ALPHA_EXPR_STR,
        "derivation_exact": {"f01": True, "f12": True, "alpha": True},
        "f01_ghz": REAL_F01_GHZ,
        "alpha_ghz": REAL_ALPHA_GHZ,
        "f01_direct_ghz": REAL_F01_GHZ,
        "alpha_direct_ghz": REAL_ALPHA_GHZ,
        "lambdify_max_rel_error": 0.0,
    }


def _canned_run_record() -> dict[str, Any]:
    """A well-formed run record carrying the analytic truth."""

    return {
        "schema": "textlayout.sympy-run.v1",
        "sympy_version": SYMPY_VERSION,
        "ej_ghz": EJ_GHZ,
        "ec_ghz": EC_GHZ,
        "f01_expr": F01_EXPR_STR,
        "f12_expr": F12_EXPR_STR,
        "alpha_expr": ALPHA_EXPR_STR,
        "derivation_exact": {"f01": True, "f12": True, "alpha": True},
        "f01_ghz": REAL_F01_GHZ,
        "alpha_ghz": REAL_ALPHA_GHZ,
        "rel_f01_error": REAL_REL_F01_ERROR,
        "rel_alpha_error": REAL_REL_ALPHA_ERROR,
        "lambdify_max_rel_error": 0.0,
        "derivation_sha256": REAL_DERIVATION_SHA256,
        "derivation_bytes": REAL_DERIVATION_BYTES,
        "results": {"solver_success": True, "return_code": 0},
    }


# --- Analytic model (deterministic, no SymPy) --------------------------------


def test_duffing_f01_is_sqrt_8ejec_minus_ec() -> None:
    assert duffing_f01_ghz(EJ_GHZ, EC_GHZ) == REAL_F01_GHZ
    assert duffing_f01_ghz(30.0, 0.35) == math.sqrt(84.0) - 0.35


def test_duffing_f12_and_alpha() -> None:
    # Float differences, not exact equalities: f12 and f01 share
    # the sqrt(8 EJ EC) term, so f12 - f01 is -EC only to within a
    # float64 rounding (CI: -0.35000000000000053, not -0.35).
    assert abs(duffing_f12_ghz(EJ_GHZ, EC_GHZ) - (REAL_F01_GHZ - EC_GHZ)) <= 1e-12
    assert duffing_alpha_ghz(EJ_GHZ, EC_GHZ) == -EC_GHZ == REAL_ALPHA_GHZ
    assert (
        abs(duffing_f12_ghz(EJ_GHZ, EC_GHZ) - duffing_f01_ghz(EJ_GHZ, EC_GHZ) + EC_GHZ)
        <= 1e-12
    )


def test_duffing_f01_within_half_percent_of_exact_anchor() -> None:
    assert rel_err(REAL_F01_GHZ, F01_ANCHOR_GHZ) == REAL_REL_F01_ERROR
    assert REAL_REL_F01_ERROR <= GATE_MAX_REL_F01_ERROR


def test_duffing_alpha_within_12pct_of_exact_anchor() -> None:
    assert rel_err(REAL_ALPHA_GHZ, ALPHA_ANCHOR_GHZ) == REAL_REL_ALPHA_ERROR
    assert REAL_REL_ALPHA_ERROR <= GATE_MAX_REL_ALPHA_ERROR


def test_default_input_validates() -> None:
    inputs = default_input()
    assert inputs.sympy_version == SYMPY_VERSION
    assert inputs.wheel_sha256 == SYMPY_WHEEL_SHA256
    assert inputs.git_pin == SYMPY_PIN
    assert inputs.ej_ghz == EJ_GHZ
    assert inputs.ec_ghz == EC_GHZ


def test_input_rejects_wrong_version() -> None:
    with pytest.raises(ValidationError):
        SympyInput(sympy_version="1.13.0")


def test_input_rejects_wrong_pin() -> None:
    with pytest.raises(ValidationError):
        SympyInput(git_pin="g" * 40)


# --- Record assessment (deterministic, no SymPy) ------------------------------


def test_assess_canned_derivation_passes() -> None:
    assessment = assess_sympy_derivation(_canned_derivation_record())
    assert assessment.f01_ghz == REAL_F01_GHZ
    assert assessment.alpha_ghz == REAL_ALPHA_GHZ
    assert assessment.f01_expr == F01_EXPR_STR
    assert assessment.lambdify_max_rel_error == 0.0


def test_assess_canned_run_passes() -> None:
    assessment = assess_sympy_run(_canned_run_record())
    assert assessment.all_gates_pass is True
    assert assessment.f01_ghz == REAL_F01_GHZ
    assert assessment.alpha_ghz == REAL_ALPHA_GHZ
    assert assessment.rel_f01_error == REAL_REL_F01_ERROR
    assert assessment.rel_alpha_error == REAL_REL_ALPHA_ERROR
    assert assessment.derivation_sha256 == REAL_DERIVATION_SHA256


def test_assess_rejects_wrong_schema() -> None:
    record = _canned_run_record()
    record["schema"] = "textlayout.sympy-run.v2"
    with pytest.raises(ValueError):
        assess_sympy_run(record)


def test_assess_derivation_rejects_replaced_expressions() -> None:
    record = _canned_derivation_record()
    record["f01_expr"] = "0"
    record["f12_expr"] = "0"
    record["alpha_expr"] = "0"
    with pytest.raises(ValueError):
        assess_sympy_derivation(record)


def test_assess_rejects_wrong_f01() -> None:
    record = _canned_run_record()
    record["f01_ghz"] = record["f01_ghz"] + 1.0
    with pytest.raises(ValueError):
        assess_sympy_run(record)


def test_assess_rejects_wrong_ej() -> None:
    record = _canned_run_record()
    record["ej_ghz"] = 25.0
    with pytest.raises(ValueError):
        assess_sympy_run(record)


def test_assess_rejects_short_derivation_sha() -> None:
    record = _canned_run_record()
    record["derivation_sha256"] = "abcd"
    with pytest.raises(ValueError):
        assess_sympy_run(record)


def test_assess_rejects_missing_field() -> None:
    record = _canned_run_record()
    del record["f01_ghz"]
    with pytest.raises(ValueError):
        assess_sympy_run(record)


def test_gate_results_cover_all_seven_gates() -> None:
    gates = gate_results(
        sympy_version=SYMPY_VERSION,
        derivation_exact_f01=True,
        derivation_exact_f12=True,
        derivation_exact_alpha=True,
        f01_expr=F01_EXPR_STR,
        f12_expr=F12_EXPR_STR,
        alpha_expr=ALPHA_EXPR_STR,
        rel_f01_error=REAL_REL_F01_ERROR,
        rel_alpha_error=REAL_REL_ALPHA_ERROR,
        lambdify_max_rel_error=0.0,
    )
    assert len(gates) == 7
    assert all(gates.values())


def test_gate_results_fail_on_wrong_version() -> None:
    gates = gate_results(
        sympy_version="1.13.0",
        derivation_exact_f01=True,
        derivation_exact_f12=True,
        derivation_exact_alpha=True,
        f01_expr=F01_EXPR_STR,
        f12_expr=F12_EXPR_STR,
        alpha_expr=ALPHA_EXPR_STR,
        rel_f01_error=REAL_REL_F01_ERROR,
        rel_alpha_error=REAL_REL_ALPHA_ERROR,
        lambdify_max_rel_error=0.0,
    )
    assert gates["sympy_version_is_1.14.0"] is False


def test_gate_results_fail_on_wrong_expression() -> None:
    gates = gate_results(
        sympy_version=SYMPY_VERSION,
        derivation_exact_f01=True,
        derivation_exact_f12=True,
        derivation_exact_alpha=True,
        f01_expr="sqrt(8*EC*EJ) - 2*EC",
        f12_expr=F12_EXPR_STR,
        alpha_expr=ALPHA_EXPR_STR,
        rel_f01_error=REAL_REL_F01_ERROR,
        rel_alpha_error=REAL_REL_ALPHA_ERROR,
        lambdify_max_rel_error=0.0,
    )
    assert gates["expressions_match_pinned"] is False


# --- Retained evidence files (deterministic JSON) -----------------------------


def test_retained_input_validates() -> None:
    inputs = SympyInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert inputs == default_input()


def test_retained_derivation_assesses_clean() -> None:
    record = json.loads(RETAINED_DERIVATION.read_bytes())
    assessment = assess_sympy_derivation(record)
    assert assessment.f01_ghz == REAL_F01_GHZ
    assert assessment.alpha_ghz == REAL_ALPHA_GHZ
    assert assessment.lambdify_max_rel_error == 0.0


def test_retained_run_record_assesses_clean() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    assessment = assess_sympy_run(record)
    assert assessment.all_gates_pass is True
    assert assessment.f01_ghz == REAL_F01_GHZ
    assert assessment.alpha_ghz == REAL_ALPHA_GHZ
    assert assessment.rel_f01_error == REAL_REL_F01_ERROR
    assert assessment.rel_alpha_error == REAL_REL_ALPHA_ERROR
    assert assessment.derivation_sha256 == REAL_DERIVATION_SHA256
    assert assessment.derivation_bytes == REAL_DERIVATION_BYTES


def test_retained_derivation_file_hash_and_size() -> None:
    data = RETAINED_DERIVATION.read_bytes()
    assert len(data) == REAL_DERIVATION_BYTES
    assert hashlib.sha256(data).hexdigest() == REAL_DERIVATION_SHA256


def test_retained_repeat_run_matches_canonical() -> None:
    canonical = json.loads(RETAINED_RUN.read_bytes())
    repeat = json.loads(RETAINED_REPEAT_RUN.read_bytes())
    assert repeat == canonical
    canonical_deriv = RETAINED_DERIVATION.read_bytes()
    repeat_deriv = RETAINED_REPEAT_DERIVATION.read_bytes()
    assert repeat_deriv == canonical_deriv


def test_retained_reference_comparison() -> None:
    comparison = json.loads(
        (EVIDENCE_DIR / "sympy-reference-comparison.json").read_bytes()
    )
    assert comparison["reread_f01_ghz"] == REAL_F01_GHZ
    assert comparison["reread_alpha_ghz"] == REAL_ALPHA_GHZ
    assert comparison["reread_f01_ghz_vs_closed_form_rel_error"] == 0.0
    assert comparison["reread_alpha_ghz_vs_closed_form_rel_error"] == 0.0
    assert comparison["reread_rel_f01_error_vs_anchor"] == REAL_REL_F01_ERROR
    assert comparison["reread_rel_alpha_error_vs_anchor"] == REAL_REL_ALPHA_ERROR
    assert comparison["derivation_sha256_matches_run_record"] is True
    assert comparison["run_record_assessment_all_gates_pass"] is True


def test_retained_negative_controls_all_rejected() -> None:
    controls = json.loads((EVIDENCE_DIR / "sympy-negative-controls.json").read_bytes())[
        "controls"
    ]
    assert set(controls) == {
        "wrong_schema",
        "wrong_f01",
        "wrong_ej",
        "short_derivation_sha",
        "missing_field",
        "truncated_json",
    }
    assert all(entry["rejected"] is True for entry in controls.values())


# --- Probe registration ------------------------------------------------------


def test_probe_spec_registered_for_29() -> None:
    spec = load_probe_specs()[29]
    assert spec.modules == ("sympy",)
    assert spec.executables == ()
    assert spec.env_var is None


def test_probe_target_missing_when_sympy_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "sympy":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "sympy", None)
    target = next(t for t in load_targets() if t.id == 29)
    probe = probe_target(target, load_probe_specs()[29])
    assert probe.status == MISSING


# --- Absent-tool path (deterministic, no SymPy) -------------------------------


def test_adapter_skips_when_sympy_absent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "sympy":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "sympy", None)
    monkeypatch.delenv("TEXTLAYOUT_SYMPY", raising=False)
    assert discover_sympy() is None
    assert sympy_available() is False
    adapter = SympyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "absent")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    assert adapter.to_evidence(result)["status"].name == "SKIPPED_SOLVER_ABSENT"


# --- Fake SymPy (deterministic, no real SymPy) --------------------------------
#
# A tiny exact algebra over monomials in EJ/EC. A term is
# (monomial key, (Fraction coefficient, sqrt(2) exponent 0/1))
# where the monomial key is a tuple of (symbol, Fraction
# exponent) pairs. Only the operations the adapter's derivation
# uses are supported: symbols, sqrt, Rational, simplify,
# lambdify, arithmetic, and == 0. ``str()`` reproduces SymPy
# 1.14.0's canonical printing for exactly the three derived
# expressions, so the expressions_match_pinned gate is judged
# for real behind the fake.


class _FakeExpr:
    """Monomial-sum expression over EJ/EC with sqrt(2) coefficients."""

    def __init__(self, terms: dict[Any, Any]) -> None:
        self._terms = {k: v for k, v in terms.items() if v[0] != 0}

    @classmethod
    def _const(cls, value: Any) -> _FakeExpr:
        q = Fraction(value)
        return cls({(): (q, 0)}) if q != 0 else cls({})

    @classmethod
    def _symbol(cls, name: str) -> _FakeExpr:
        return cls({((name, Fraction(1)),): (Fraction(1), 0)})

    @staticmethod
    def _as_expr(value: Any) -> _FakeExpr:
        if isinstance(value, _FakeExpr):
            return value
        if isinstance(value, (int, Fraction)):
            return _FakeExpr._const(value)
        raise TypeError(f"fake sympy cannot use {value!r} as an expression")

    @staticmethod
    def _mul_coeff(
        c1: tuple[Fraction, int], c2: tuple[Fraction, int]
    ) -> tuple[Fraction, int]:
        q, k = c1[0] * c2[0], c1[1] + c2[1]
        if k == 2:
            q *= 2
            k = 0
        return (q, k)

    @staticmethod
    def _mul_key(
        k1: tuple[tuple[str, Fraction], ...], k2: tuple[tuple[str, Fraction], ...]
    ) -> tuple[tuple[str, Fraction], ...]:
        merged: dict[str, Fraction] = {}
        for name, exp in k1:
            merged[name] = merged.get(name, Fraction(0)) + exp
        for name, exp in k2:
            merged[name] = merged.get(name, Fraction(0)) + exp
        return tuple(sorted((n, e) for n, e in merged.items() if e != 0))

    def __add__(self, other: Any) -> _FakeExpr:
        other_expr = _FakeExpr._as_expr(other)
        terms = dict(self._terms)
        for key, coeff in other_expr._terms.items():
            if key in terms:
                q = terms[key][0] + coeff[0]
                k = terms[key][1]
                if coeff[1] != k:
                    raise ValueError("fake sympy cannot add mismatched sqrt(2) terms")
                terms[key] = (q, k)
            else:
                terms[key] = coeff
        return _FakeExpr(terms)

    def __radd__(self, other: Any) -> _FakeExpr:
        return self.__add__(other)

    def __neg__(self) -> _FakeExpr:
        return _FakeExpr({k: (-c[0], c[1]) for k, c in self._terms.items()})

    def __sub__(self, other: Any) -> _FakeExpr:
        return self.__add__(-_FakeExpr._as_expr(other))

    def __rsub__(self, other: Any) -> _FakeExpr:
        return _FakeExpr._as_expr(other).__sub__(self)

    def __mul__(self, other: Any) -> _FakeExpr:
        other_expr = _FakeExpr._as_expr(other)
        terms: dict[Any, Any] = {}
        for k1, c1 in self._terms.items():
            for k2, c2 in other_expr._terms.items():
                key = _FakeExpr._mul_key(k1, k2)
                coeff = _FakeExpr._mul_coeff(c1, c2)
                if key in terms:
                    terms[key] = (terms[key][0] + coeff[0], terms[key][1])
                else:
                    terms[key] = coeff
        return _FakeExpr(terms)

    def __rmul__(self, other: Any) -> _FakeExpr:
        return self.__mul__(other)

    def __truediv__(self, other: Any) -> _FakeExpr:
        if isinstance(other, (int, Fraction)):
            return self.__mul__(Fraction(1, other))
        raise TypeError("fake sympy only divides by a rational")

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, _FakeExpr):
            return self._terms == other._terms
        if isinstance(other, (int, Fraction)):
            return self._terms == _FakeExpr._const(other)._terms
        return NotImplemented

    def __hash__(self) -> int:  # pragma: no cover - expressions are never hashed
        raise TypeError("fake sympy expressions are unhashable")

    def __str__(self) -> str:
        if not self._terms:
            return "0"

        def _term_body(
            key: tuple[tuple[str, Fraction], ...], coeff: tuple[Fraction, int]
        ) -> str:
            q, k = coeff
            parts: list[str] = []
            magnitude = abs(q)
            if magnitude != 1:
                parts.append(
                    str(magnitude.numerator)
                    if magnitude.denominator == 1
                    else f"({magnitude.numerator}/{magnitude.denominator})"
                )
            if k == 1:
                parts.append("sqrt(2)")
            for name, exp in key:
                if exp == 1:
                    parts.append(name)
                elif exp == Fraction(1, 2):
                    parts.append(f"sqrt({name})")
                else:
                    parts.append(f"{name}**({exp})")
            return "*".join(parts) if parts else "1"

        ordered = sorted(self._terms.items(), key=lambda kv: (-len(kv[0]), str(kv[0])))
        out = ""
        for index, (key, coeff) in enumerate(ordered):
            body = _term_body(key, coeff)
            negative = coeff[0] < 0
            if index == 0:
                out += ("-" + body) if negative else body
            else:
                out += (" - " + body) if negative else (" + " + body)
        return out

    def _evaluate(self, ej: float, ec: float) -> float:
        total = 0.0
        for key, (q, k) in self._terms.items():
            term = float(q) * (math.sqrt(2.0) ** k)
            for name, exp in key:
                value = ej if name == "EJ" else ec
                # math.sqrt, not ** 0.5: the real lambdify compiles
                # to math.sqrt, and pow(x, 0.5) need not be
                # bit-identical to sqrt(x); the fake must reproduce
                # the real numbers bit-for-bit.
                if exp == Fraction(1, 2):
                    term *= math.sqrt(value)
                elif exp == 1:
                    term *= value
                else:
                    term *= value ** float(exp)
            total += term
        return total


def _fake_sqrt(value: Any) -> _FakeExpr:
    """Square root of a single monomial (the only sqrt the adapter needs)."""

    expr = _FakeExpr._as_expr(value)
    if len(expr._terms) != 1:
        raise ValueError("fake sympy sqrt only handles a single monomial")
    ((key, (q, k)),) = expr._terms.items()
    if k != 0:
        raise ValueError("fake sympy sqrt cannot handle a sqrt(2) coefficient")
    if q < 0:
        raise ValueError("fake sympy sqrt of a negative coefficient")

    def _sqrt_fraction(number: Fraction) -> tuple[Fraction, int]:
        def _sqrt_int(n: int) -> tuple[int, int, int]:
            exp2 = 0
            while n % 2 == 0:
                n //= 2
                exp2 += 1
            root = math.isqrt(n)
            if root * root != n:
                raise ValueError(f"fake sympy sqrt cannot handle {number}")
            return exp2, root, n

        e_num, r_num, _ = _sqrt_int(number.numerator)
        e_den, r_den, _ = _sqrt_int(number.denominator)
        rational = Fraction(
            2 ** max((e_num // 2) - (e_den // 2), 0) * r_num,
            2 ** max((e_den // 2) - (e_num // 2), 0) * r_den,
        )
        d = (e_num % 2) - (e_den % 2)
        if d == -1:
            return (rational / 2, 1)
        if d == 1:
            return (rational, 1)
        return (rational, 0)

    root_q, root_k = _sqrt_fraction(q)
    new_key = tuple(sorted((name, exp / 2) for name, exp in key))
    return _FakeExpr({new_key: (root_q, root_k)})


def _fake_symbols(names: str, **kwargs: Any) -> tuple[_FakeExpr, ...]:
    del kwargs
    return tuple(_FakeExpr._symbol(name) for name in names.split())


def _fake_rational(a: int, b: int = 1) -> _FakeExpr:
    return _FakeExpr._const(Fraction(a, b))


def _fake_lambdify(args: Any, expr: Any, modules: Any = None) -> Any:
    del args, modules
    fake_expr = _FakeExpr._as_expr(expr)

    def _fn(ej: float, ec: float) -> float:
        return fake_expr._evaluate(float(ej), float(ec))

    return _fn


def _install_fake_sympy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Install a fake ``sympy`` backed by a real on-disk package directory.

    The fake package directory is written under ``tmp_path`` so the
    module origin is a real, platform-native path. The adapter's
    discovery/import path compares a module origin against the
    discovered parent with ``os.sep``; a placeholder POSIX path
    such as ``"/fake/sympy/__init__.py"`` does not survive Windows
    path normalisation -- on Windows the adapter evicted the fake
    and the re-import of the nonexistent path failed, so
    ``sympy_available()`` was False (same failure mode as the
    h5py fake in CI: Windows 3.11/3.12, PR #99). The ``sys.path``
    snapshot keeps the adapter's path mutation test-local, as in
    the LangGraph fake.
    """

    pkg_dir = tmp_path / "fake-sympy" / "sympy"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    init_file = pkg_dir / "__init__.py"
    init_file.write_text(
        f'"""Fake sympy package (test-only)."""\n\n__version__ = "{SYMPY_VERSION}"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "path", list(sys.path))
    fake = types.ModuleType("sympy")
    fake.__file__ = str(init_file)
    fake.__spec__ = importlib.machinery.ModuleSpec(
        "sympy", loader=None, origin=str(init_file)
    )
    fake.__path__ = [str(pkg_dir)]
    fake.__version__ = SYMPY_VERSION
    fake.symbols = _fake_symbols  # type: ignore[attr-defined]
    fake.sqrt = _fake_sqrt  # type: ignore[attr-defined]
    fake.Rational = _fake_rational  # type: ignore[attr-defined]
    fake.simplify = lambda expr: expr  # type: ignore[attr-defined]
    fake.lambdify = _fake_lambdify  # type: ignore[attr-defined]
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "sympy":
            return importlib.machinery.ModuleSpec(
                "sympy", loader=None, origin=str(init_file)
            )
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "sympy", fake)
    monkeypatch.delenv("TEXTLAYOUT_SYMPY", raising=False)


def test_fake_sympy_execute_passes_gates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_fake_sympy(monkeypatch, tmp_path)
    assert sympy_available() is True
    assert sympy_version() == SYMPY_VERSION
    assert mpmath_version() in (None, "1.3.0")
    adapter = SympyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["f01_ghz"] == REAL_F01_GHZ
    assert result.extracted_quantities["alpha_ghz"] == REAL_ALPHA_GHZ
    assert result.extracted_quantities["rel_f01_error"] == REAL_REL_F01_ERROR
    assert result.extracted_quantities["rel_alpha_error"] == REAL_REL_ALPHA_ERROR
    assert result.extracted_quantities["lambdify_max_rel_error"] == 0.0
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
    assessment = adapter.parse(result.artifacts["run"])
    assert assessment.all_gates_pass is True
    # Self-consistency, not the pinned retained sha: the derivation
    # record carries the mpmath version of the executing environment,
    # which can legitimately differ behind a test double (CI: the
    # fake run's distribution-metadata lookup returned null while
    # the module reported 1.3.0). The live test pins the retained
    # sha against the real pinned install instead.
    derivation_path = Path(result.artifacts["derivation"])
    assert (
        hashlib.sha256(derivation_path.read_bytes()).hexdigest()
        == result.extracted_quantities["derivation_sha256"]
        == assessment.derivation_sha256
    )
    assert (
        assessment.derivation_bytes == result.extracted_quantities["derivation_bytes"]
    )


def test_fake_sympy_parse_rejects_tampered_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_fake_sympy(monkeypatch, tmp_path)
    adapter = SympyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake2")
    result = adapter.execute(prepared)
    record = json.loads(Path(result.artifacts["run"]).read_bytes())
    record["f01_ghz"] = record["f01_ghz"] + 1.0
    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError):
        adapter.parse(tampered)


# --- Live tests (real pinned SymPy 1.14.0; skip when absent) ------------------


@pytest.mark.skipif(not sympy_available(), reason="pinned SymPy 1.14.0 not installed")
def test_live_execute_passes_gates(tmp_path: Path) -> None:
    assert sympy_version() == SYMPY_VERSION
    assert mpmath_version() == "1.3.0"
    adapter = SympyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 4
    quantities = result.extracted_quantities
    assert quantities["all_gates_pass"] is True
    assert quantities["f01_ghz"] == REAL_F01_GHZ
    assert quantities["alpha_ghz"] == REAL_ALPHA_GHZ
    assert quantities["rel_f01_error"] == REAL_REL_F01_ERROR
    assert quantities["rel_alpha_error"] == REAL_REL_ALPHA_ERROR
    assert quantities["lambdify_max_rel_error"] == 0.0
    assert quantities["derivation_sha256"] == REAL_DERIVATION_SHA256
    assert quantities["derivation_bytes"] == REAL_DERIVATION_BYTES
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
    assert adapter.parse(result.artifacts["run"]).all_gates_pass is True
    assert adapter.parse(Path(result.artifacts["run"])).f01_ghz == REAL_F01_GHZ


@pytest.mark.skipif(not sympy_available(), reason="pinned SymPy 1.14.0 not installed")
def test_live_probe_target_found_with_version() -> None:
    target = next(t for t in load_targets() if t.id == 29)
    probe = probe_target(target, load_probe_specs()[29], import_modules=True)
    assert probe.status == FOUND
    assert probe.version == SYMPY_VERSION


@pytest.mark.skipif(not sympy_available(), reason="pinned SymPy 1.14.0 not installed")
def test_live_verify_retained_result() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    result = SimulationResult(
        status="executed",
        solver="sympy",
        readiness_level=4,
        reason="retained #029 run",
        artifacts={"run": str(RETAINED_RUN), "derivation": str(RETAINED_DERIVATION)},
        extracted_quantities={
            "f01_ghz": record["f01_ghz"],
            "rel_f01_error": record["rel_f01_error"],
            "all_gates_pass": True,
            "derivation_sha256": record["derivation_sha256"],
            "derivation_bytes": record["derivation_bytes"],
        },
    )
    adapter = SympyAdapter()
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
