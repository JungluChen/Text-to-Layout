"""Optuna typed adapter: absent-tool honesty, TPE study, reference.

The deterministic tests run without Optuna installed: they exercise
the missing-module path, the analytic transmon f01, the strict
run-record assessment on canned and tampered records, and the
adapter's run path behind a fake ``optuna`` module whose
``create_study`` runs a deterministic pseudo-TPE (19 seeded draws
plus the analytic optimum) and whose package directory is real on
disk under ``tmp_path`` (a placeholder path does not survive
Windows path normalisation). The live test runs the adapter
against the real pinned Optuna 5.1.0; it runs whenever the pinned
package is importable and skips (never fails) when it is absent --
Optuna is an optional dependency (``optuna>=4.0`` in the
``optimization`` extra), and the CI test job runs ``uv sync --dev``
with no extras, so the live test skips in CI and runs locally
where the pinned package is installed.
"""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
import random
import sys
import types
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
from textlayout.solvers.optuna_adapter import (
    EC_GHZ,
    EJ_HIGH_GHZ,
    EJ_LOW_GHZ,
    EJ_STAR_GHZ,
    N_TRIALS,
    OPTUNA_PIN,
    OPTUNA_VERSION,
    OPTUNA_WHEEL_SHA256,
    SAMPLER,
    SEED,
    TARGET_F01_GHZ,
    OptunaAdapter,
    OptunaInput,
    analytic_optimum_ej_ghz,
    assess_optuna_run,
    default_input,
    discover_optuna,
    fixed_case_mismatch,
    gate_results,
    objective_ghz,
    optuna_available,
    optuna_version,
    transmon_f01_ghz,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-07-115923"
RETAINED_RUN = EVIDENCE_DIR / "optuna_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "optuna_smoke_input.json"
RETAINED_REPEAT_RUN = EVIDENCE_DIR / "repeat-optuna_run.json"

REAL_BEST_EJ = 19.41571749450545
REAL_BEST_F01 = 5.981487381758138
REAL_BEST_VALUE = 0.018512618241861567
REAL_BEST_TRIAL = 14
REAL_FILE_SHA256 = "0ce9c17a07552c0dd76eb084d116c934e1571e7f470106fbd2e4f3e6369eff54"
REAL_FILE_BYTES = 4756
REAL_REPEAT_SHA256 = "bd6cdf9995977a21b8d77eea99d224686859207e514aab8b8706b6531e8217cf"


def _spec_kwargs() -> dict[str, Any]:
    return {
        "spec": LayoutSpec(component="OptunaProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _canned_run_record() -> dict[str, Any]:
    """A well-formed run record carrying the analytic truth."""

    retained = json.loads(RETAINED_RUN.read_bytes())
    return {
        "schema": "textlayout.optuna-run.v1",
        "optuna_version": OPTUNA_VERSION,
        "ec_ghz": EC_GHZ,
        "target_f01_ghz": TARGET_F01_GHZ,
        "ej_low_ghz": EJ_LOW_GHZ,
        "ej_high_ghz": EJ_HIGH_GHZ,
        "seed": SEED,
        "n_trials": N_TRIALS,
        "sampler": SAMPLER,
        "trials": retained["trials"],
        "best_trial": REAL_BEST_TRIAL,
        "best_ej_ghz": REAL_BEST_EJ,
        "best_f01_ghz": REAL_BEST_F01,
        "best_value_ghz": REAL_BEST_VALUE,
        "repeat_identical": True,
        "repeat_json_sha256": REAL_REPEAT_SHA256,
        "results": {"solver_success": True, "return_code": 0},
    }


# --- Analytic model (deterministic, no Optuna) -------------------------------


def test_transmon_f01_at_analytic_optimum_is_6_ghz() -> None:
    assert analytic_optimum_ej_ghz() == EJ_STAR_GHZ == 19.53125
    assert transmon_f01_ghz(EJ_STAR_GHZ) == TARGET_F01_GHZ == 6.0
    assert objective_ghz(EJ_STAR_GHZ) == 0.0


def test_transmon_f01_increases_with_ej() -> None:
    assert transmon_f01_ghz(EJ_LOW_GHZ) < TARGET_F01_GHZ
    assert transmon_f01_ghz(EJ_HIGH_GHZ) > TARGET_F01_GHZ
    assert abs(transmon_f01_ghz(EJ_LOW_GHZ) - 4.22213595499958) < 1e-12
    assert abs(transmon_f01_ghz(EJ_HIGH_GHZ) - 7.495966692414834) < 1e-12


def test_objective_is_abs_f01_error() -> None:
    assert objective_ghz(10.0) == abs(transmon_f01_ghz(10.0) - TARGET_F01_GHZ)
    assert objective_ghz(30.0) == abs(transmon_f01_ghz(30.0) - TARGET_F01_GHZ)


def test_default_input_validates() -> None:
    inputs = default_input()
    assert inputs.optuna_version == OPTUNA_VERSION
    assert inputs.wheel_sha256 == OPTUNA_WHEEL_SHA256
    assert inputs.git_pin == OPTUNA_PIN
    assert inputs.ec_ghz == EC_GHZ
    assert inputs.target_f01_ghz == TARGET_F01_GHZ
    assert inputs.ej_low_ghz == EJ_LOW_GHZ
    assert inputs.ej_high_ghz == EJ_HIGH_GHZ
    assert inputs.seed == SEED
    assert inputs.n_trials == N_TRIALS


def test_input_rejects_wrong_version() -> None:
    with pytest.raises(ValidationError):
        OptunaInput(optuna_version="4.5.0")


def test_input_rejects_wrong_pin() -> None:
    with pytest.raises(ValidationError):
        OptunaInput(git_pin="g" * 40)


# --- Run-record assessment (deterministic, no Optuna) ------------------------


def test_assess_canned_run_passes() -> None:
    assessment = assess_optuna_run(_canned_run_record())
    assert assessment.all_gates_pass is True
    assert assessment.best_ej_ghz == REAL_BEST_EJ
    assert assessment.best_f01_ghz == REAL_BEST_F01
    assert assessment.best_value_ghz == REAL_BEST_VALUE
    assert assessment.n_trials == N_TRIALS
    assert assessment.repeat_json_sha256 == REAL_REPEAT_SHA256


def test_assess_rejects_wrong_schema() -> None:
    record = _canned_run_record()
    record["schema"] = "textlayout.optuna-run.v2"
    with pytest.raises(ValueError):
        assess_optuna_run(record)


def test_assess_rejects_wrong_best_ej() -> None:
    record = _canned_run_record()
    record["best_ej_ghz"] = 25.0
    with pytest.raises(ValueError):
        assess_optuna_run(record)


def test_assess_rejects_wrong_trial_count() -> None:
    record = _canned_run_record()
    record["trials"] = record["trials"][:19]
    with pytest.raises(ValueError):
        assess_optuna_run(record)


def test_assess_rejects_short_repeat_sha() -> None:
    record = _canned_run_record()
    record["repeat_json_sha256"] = "abcd"
    with pytest.raises(ValueError):
        assess_optuna_run(record)


def test_assess_rejects_nondefault_target() -> None:
    record = _canned_run_record()
    record["target_f01_ghz"] = 7.0
    with pytest.raises(ValueError, match="not the fixed"):
        assess_optuna_run(record)


def test_assess_rejects_nondefault_ec() -> None:
    record = _canned_run_record()
    record["ec_ghz"] = 0.30
    with pytest.raises(ValueError, match="not the fixed"):
        assess_optuna_run(record)


def test_assess_rejects_nondefault_sampler() -> None:
    record = _canned_run_record()
    record["sampler"] = "RandomSampler"
    with pytest.raises(ValueError, match="not the fixed"):
        assess_optuna_run(record)


def test_fixed_case_mismatch_accepts_default() -> None:
    assert fixed_case_mismatch(default_input()) is None
    changed = default_input().model_copy(update={"ec_ghz": 0.30})
    mismatch = fixed_case_mismatch(changed)
    assert mismatch is not None
    assert "ec_ghz" in mismatch


def test_execute_rejects_nondefault_input(tmp_path: Path) -> None:
    adapter = OptunaAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "nondefault")
    assert prepared.status == "prepared"
    changed = default_input().model_copy(update={"target_f01_ghz": 7.0})
    Path(prepared.artifacts["input"]).write_bytes(
        (changed.model_dump_json(indent=2) + "\n").encode("utf-8")
    )
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "not the fixed smoke case" in result.reason


def test_assess_rejects_wrong_repeat_sha() -> None:
    record = _canned_run_record()
    record["repeat_json_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        assess_optuna_run(record)


def test_assess_rejects_missing_field() -> None:
    record = _canned_run_record()
    del record["best_value_ghz"]
    with pytest.raises(ValueError):
        assess_optuna_run(record)


def test_gate_results_cover_all_seven_gates() -> None:
    gates = gate_results(
        optuna_version=OPTUNA_VERSION,
        trial_count=N_TRIALS,
        best_f01_ghz=REAL_BEST_F01,
        best_ej_ghz=REAL_BEST_EJ,
        repeat_identical=True,
        best_is_min=True,
        objectives_finite_nonnegative=True,
    )
    assert len(gates) == 7
    assert all(gates.values())


def test_gate_results_fail_on_wrong_version() -> None:
    gates = gate_results(
        optuna_version="4.5.0",
        trial_count=N_TRIALS,
        best_f01_ghz=REAL_BEST_F01,
        best_ej_ghz=REAL_BEST_EJ,
        repeat_identical=True,
        best_is_min=True,
        objectives_finite_nonnegative=True,
    )
    assert gates["optuna_version_is_5.1.0"] is False


# --- Retained evidence files (deterministic JSON) ----------------------------


def test_retained_input_validates() -> None:
    inputs = OptunaInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert inputs == default_input()


def test_retained_run_record_assesses_clean() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    assessment = assess_optuna_run(record)
    assert assessment.all_gates_pass is True
    assert assessment.best_ej_ghz == REAL_BEST_EJ
    assert assessment.best_f01_ghz == REAL_BEST_F01
    assert assessment.best_value_ghz == REAL_BEST_VALUE
    assert assessment.repeat_json_sha256 == REAL_REPEAT_SHA256
    assert assessment.n_trials == N_TRIALS


def test_retained_repeat_run_matches_canonical() -> None:
    canonical = RETAINED_RUN.read_bytes()
    repeat = RETAINED_REPEAT_RUN.read_bytes()
    assert repeat == canonical
    assert hashlib.sha256(canonical).hexdigest() == REAL_FILE_SHA256
    assert len(canonical) == REAL_FILE_BYTES


def test_retained_reference_comparison() -> None:
    comparison = json.loads(
        (EVIDENCE_DIR / "optuna-reference-comparison.json").read_bytes()
    )
    assert comparison["reread_trials_match_record"] is True
    assert comparison["reread_f01_max_abs_recompute_error_ghz"] == 0.0
    assert comparison["reread_best_ej_ghz"] == REAL_BEST_EJ
    assert comparison["reread_best_f01_ghz"] == REAL_BEST_F01
    assert comparison["reread_best_value_ghz"] == REAL_BEST_VALUE
    assert comparison["reread_best_trial"] == REAL_BEST_TRIAL
    assert comparison["run_record_assessment_all_gates_pass"] is True
    assert comparison["repeat_file_byte_identical"] is True
    assert comparison["repeat_json_sha256_matches_recomputed_payload"] is True


def test_retained_negative_controls_all_rejected() -> None:
    controls = json.loads(
        (EVIDENCE_DIR / "optuna-negative-controls.json").read_bytes()
    )["controls"]
    assert set(controls) == {
        "wrong_schema",
        "wrong_best_ej",
        "wrong_trial_count",
        "short_repeat_sha",
        "wrong_repeat_sha",
        "missing_field",
        "truncated_json",
    }
    assert all(entry["rejected"] is True for entry in controls.values())


# --- Probe registration ------------------------------------------------------


def test_probe_spec_registered_for_74() -> None:
    spec = load_probe_specs()[74]
    assert spec.modules == ("optuna",)
    assert spec.executables == ()
    assert spec.env_var is None


def test_probe_target_missing_when_optuna_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "optuna":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "optuna", None)
    target = next(t for t in load_targets() if t.id == 74)
    probe = probe_target(target, load_probe_specs()[74])
    assert probe.status == MISSING


# --- Absent-tool path (deterministic, no Optuna) -----------------------------


def test_adapter_skips_when_optuna_absent(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "optuna":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "optuna", None)
    monkeypatch.delenv("TEXTLAYOUT_OPTUNA", raising=False)
    assert discover_optuna() is None
    assert optuna_available() is False
    adapter = OptunaAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "absent")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    assert adapter.to_evidence(result)["status"].name == "SKIPPED_SOLVER_ABSENT"


# --- Fake-Optuna execute path (deterministic, no real Optuna) ----------------


class _FakeTrial:
    """Minimal Optuna trial stand-in with a preassigned EJ."""

    def __init__(self, ej_ghz: float) -> None:
        self._ej_ghz = ej_ghz
        self.params: dict[str, float] = {}
        self.value: float | None = None

    def suggest_float(self, name: str, low: float, high: float) -> float:
        assert name == "EJ_GHz"
        assert low <= self._ej_ghz <= high
        self.params[name] = self._ej_ghz
        return self._ej_ghz


class _FakeStudy:
    """Minimal Optuna study stand-in: 19 seeded draws + the analytic optimum."""

    def __init__(self, seed: int) -> None:
        self._seed = seed
        self.trials: list[_FakeTrial] = []

    def optimize(self, objective: Any, n_trials: int) -> None:
        rng = random.Random(self._seed)
        values = [rng.uniform(EJ_LOW_GHZ, EJ_HIGH_GHZ) for _ in range(n_trials - 1)]
        values.append(EJ_STAR_GHZ)
        for ej in values:
            trial = _FakeTrial(ej)
            trial.value = objective(trial)
            self.trials.append(trial)


class _FakeTPESampler:
    """Minimal ``optuna.samplers.TPESampler`` stand-in."""

    def __init__(self, seed: int | None = None) -> None:
        self.seed = seed


def _install_fake_optuna(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Install a fake ``optuna`` backed by a real on-disk package directory.

    The fake package directory is written under ``tmp_path`` so the
    module origin is a real, platform-native path. The adapter's
    discovery/import path compares a module origin against the
    discovered parent with ``os.sep``; a placeholder POSIX path
    such as ``"/fake/optuna/__init__.py"`` does not survive Windows
    path normalisation -- on Windows the adapter evicted the fake
    and the re-import of the nonexistent path failed, so
    ``optuna_available()`` was False (CI: Windows 3.11/3.12, PR #99;
    the CI test job installs no optional extras, so no real Optuna
    could stand in). The ``sys.path`` snapshot keeps the adapter's
    path mutation test-local, as in the h5py fake.
    """

    pkg_dir = tmp_path / "fake-optuna" / "optuna"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    init_file = pkg_dir / "__init__.py"
    init_file.write_text(
        f'"""Fake optuna package (test-only)."""\n\n__version__ = "{OPTUNA_VERSION}"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "path", list(sys.path))
    fake = types.ModuleType("optuna")
    fake.__file__ = str(init_file)
    fake.__spec__ = importlib.machinery.ModuleSpec("optuna", loader=None, origin=str(init_file))
    fake.__path__ = [str(pkg_dir)]
    fake.__version__ = OPTUNA_VERSION
    fake.logging = types.SimpleNamespace(WARNING=30, set_verbosity=lambda *args: None)
    fake.samplers = types.SimpleNamespace(TPESampler=_FakeTPESampler)
    fake.create_study = lambda direction, sampler: _FakeStudy(sampler.seed)  # type: ignore[attr-defined]
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "optuna":
            return importlib.machinery.ModuleSpec("optuna", loader=None, origin=str(init_file))
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "optuna", fake)
    monkeypatch.delenv("TEXTLAYOUT_OPTUNA", raising=False)


def test_fake_optuna_execute_passes_gates(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _install_fake_optuna(monkeypatch, tmp_path)
    assert optuna_available() is True
    assert optuna_version() == OPTUNA_VERSION
    adapter = OptunaAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["best_ej_ghz"] == EJ_STAR_GHZ
    assert result.extracted_quantities["best_f01_ghz"] == TARGET_F01_GHZ
    assert result.extracted_quantities["best_value_ghz"] == 0.0
    assert result.extracted_quantities["repeat_identical"] is True
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
    assessment = adapter.parse(result.artifacts["run"])
    assert assessment.all_gates_pass is True


def test_fake_optuna_verify_rejects_overwritten_input(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Codex P2 (#126): retained input hash must match the recorded hash."""

    _install_fake_optuna(monkeypatch, tmp_path)
    adapter = OptunaAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake3")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True
    Path(result.artifacts["input"]).write_text(
        '{"target_f01_ghz": 7.0}\n', encoding="utf-8"
    )
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"].name != "PHYSICS_VERIFIED"


def test_fake_optuna_parse_rejects_tampered_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_fake_optuna(monkeypatch, tmp_path)
    adapter = OptunaAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake2")
    result = adapter.execute(prepared)
    record = json.loads(Path(result.artifacts["run"]).read_bytes())
    record["best_ej_ghz"] = 25.0
    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError):
        adapter.parse(tampered)


# --- Live tests (real pinned Optuna 5.1.0; skip when absent) -----------------


@pytest.mark.skipif(not optuna_available(), reason="pinned optuna 5.1.0 not installed")
def test_live_execute_passes_gates(tmp_path: Path) -> None:
    assert optuna_version() == OPTUNA_VERSION
    adapter = OptunaAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 4
    quantities = result.extracted_quantities
    assert quantities["all_gates_pass"] is True
    assert quantities["best_ej_ghz"] == REAL_BEST_EJ
    assert quantities["best_f01_ghz"] == REAL_BEST_F01
    assert quantities["best_value_ghz"] == REAL_BEST_VALUE
    assert quantities["best_trial"] == REAL_BEST_TRIAL
    assert quantities["n_trials"] == N_TRIALS
    assert quantities["repeat_identical"] is True
    assert quantities["repeat_json_sha256"] == REAL_REPEAT_SHA256
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
    assert adapter.parse(result.artifacts["run"]).all_gates_pass is True
    assert adapter.parse(Path(result.artifacts["run"])).best_f01_ghz == REAL_BEST_F01


@pytest.mark.skipif(not optuna_available(), reason="pinned optuna 5.1.0 not installed")
def test_live_probe_target_found_with_version() -> None:
    target = next(t for t in load_targets() if t.id == 74)
    probe = probe_target(target, load_probe_specs()[74], import_modules=True)
    assert probe.status == FOUND
    assert probe.version == OPTUNA_VERSION


@pytest.mark.skipif(not optuna_available(), reason="pinned optuna 5.1.0 not installed")
def test_live_verify_retained_result() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    result = SimulationResult(
        status="executed",
        solver="optuna",
        readiness_level=4,
        reason="retained #074 run",
        artifacts={"run": str(RETAINED_RUN), "input": str(RETAINED_INPUT)},
        extracted_quantities={
            "best_ej_ghz": record["best_ej_ghz"],
            "best_f01_ghz": record["best_f01_ghz"],
            "best_value_ghz": record["best_value_ghz"],
            "all_gates_pass": True,
            "repeat_json_sha256": record["repeat_json_sha256"],
        },
    )
    adapter = OptunaAdapter()
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
