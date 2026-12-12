"""Typed Optuna adapter: fixed-seed TPE tuning of a transmon EJ to a 6 GHz target.

Optuna (``github.com/optuna/optuna``) is the MIT-licensed
hyperparameter-optimization framework. In Text-to-Layout it is the
optimizer for layout and device parameters -- the bounded scope here
is the one deterministic surface that can be executed headless on
this machine and checked against predeclared truth with an
independent re-read: a fixed-seed TPE study (20 trials, seed 42)
tuning the transmon Josephson energy ``EJ`` (10-30 GHz) to minimize
``|f01 - 6.0 GHz|`` under the repo's analytic transmon model
``f01 = sqrt(8*EJ*EC) - EC`` with ``EC = 0.25 GHz``
(``src/textlayout/quantum/theory.py``, ``squid_flux_modulation``;
Koch et al., Phys. Rev. A 76, 042319 (2007)). The analytic optimum
is ``EJ* = (6.0 + 0.25)^2 / (8 * 0.25) = 19.53125 GHz``
(``EJ/EC = 78.125 >> 1``, so the perturbative formula applies),
and the study's best trial is judged against it.

Four Optuna behaviours are recorded, not hidden. First, the
comparison is against the analytic optimum, not against Optuna's
own output: every recorded trial ``f01`` is recomputed from its
recorded ``EJ`` with the analytic formula, and the best trial
must be the argmin of the recorded objectives, so a wrong model,
a wrong search range, or a corrupted record all fail the gates.
The adapter supports exactly one smoke case: prepared inputs
that change EC, the target, the search range, the seed, the
trial count, or the sampler are rejected before execution, and
run records claiming other values are rejected by the strict
assessment, so the objective the study optimizes can never
diverge from the objective the record ranks trials by.
Second, the study is deterministic at the pinned version: the
adapter runs the study twice with the same fixed seed and the
two serialized trial payloads must be byte-identical, and the
probe script runs the whole adapter twice and compares the run
files byte-for-byte. Third, Optuna is an optional dependency of
the repository (``optuna>=4.0`` in the ``optimization`` extra),
so the live test runs in CI as well as locally; the adapter
still lazy-imports Optuna and returns ``SKIPPED_SOLVER_ABSENT``
when the pinned 5.1.0 is not the installation discovery selects.
Fourth, no other Optuna surface (other samplers, pruners,
multi-objective studies, RDB storage, distributed optimization,
or any full-toolkit claim) is covered.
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

OPTUNA_SOURCE = "https://github.com/optuna/optuna"
#: Pinned Optuna: 5.1.0, the latest release at review time
#: (GitHub release ``v5.1.0``, published 2026-11-16; the tag
#: points directly at this commit). Optuna is an optional
#: dependency (``optuna>=4.0`` in the ``optimization`` extra),
#: so the live test runs in CI as well as locally.
OPTUNA_VERSION = "5.1.0"
#: GitHub tag ``v5.1.0`` (tagged 2026-11-16) points directly at
#: this commit.
OPTUNA_PIN = "aee308aaee8ef65e32143158d1acdddaa85ff950"
#: PyPI wheel ``optuna-5.1.0-py3-none-any.whl`` (442,816 bytes),
#: the pinned install artifact on this machine. Optuna publishes
#: a universal wheel, so the wheel -- not the sdist -- is the
#: pinned artifact.
OPTUNA_WHEEL = "optuna-5.1.0-py3-none-any.whl"
OPTUNA_WHEEL_SHA256 = "aba6a73d32e4ccf58c00ea70a60bf5bcece6b34defb024474dddd0962dc070b1"
#: PyPI sdist ``optuna-5.1.0.tar.gz`` (512,428 bytes), recorded
#: for completeness.
OPTUNA_SDIST_SHA256 = "6a4eed79680fdb4f0a70e9a9a59530ae8e9e976db1362e4660de1fdd89434e67"
OPTUNA_LICENSE = "MIT"
#: NumPy resolved by pip for ``optuna==5.1.0``: 2.5.5, the
#: latest release at install time. Recorded, not gated.
NUMPY_VERSION = "2.5.5"
OPTUNA_ENV_VAR = "TEXTLAYOUT_OPTUNA"
OPTUNA_CACHE_DIRNAME = "textlayout-optuna"

#: Fixed smoke case: fixed-seed TPE tuning of EJ to hit f01 = 6.0 GHz.
COMPONENT_NAME = "OptunaProbe"
RUN_FILE = "optuna_run.json"
INPUT_FILE = "optuna_smoke_input.json"
RUN_SCHEMA = "textlayout.optuna-run.v1"
EC_GHZ = 0.25
TARGET_F01_GHZ = 6.0
EJ_LOW_GHZ = 10.0
EJ_HIGH_GHZ = 30.0
SEED = 42
N_TRIALS = 20
SAMPLER = "TPESampler"
#: Analytic optimum: (TARGET_F01_GHZ + EC_GHZ)**2 / (8 * EC_GHZ).
EJ_STAR_GHZ: float = (TARGET_F01_GHZ + EC_GHZ) ** 2 / (8.0 * EC_GHZ)

#: Acceptance gates, set after the isolated 5.1.0 run on this
#: machine (see ``docs/integrations/optuna.md``). The observed
#: best trial is |f01 - 6.0| = 0.018512618241861567 GHz
#: (|EJ - EJ*| = 0.1155325054945493 GHz); the 0.05 GHz / 0.25 GHz
#: gates sit ~2.7x / ~2.2x above the observed errors while still
#: rejecting a study that never approaches the optimum.
GATE_MAX_ABS_F01_ERROR_GHZ = 0.05
GATE_MAX_ABS_EJ_ERROR_GHZ = 0.25


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def transmon_f01_ghz(ej_ghz: float, ec_ghz: float = EC_GHZ) -> float:
    """Analytic transmon f01 (GHz) from EJ, EC (first principles).

    ``f01 = sqrt(8*EJ*EC) - EC``; the repo's own statement of
    this formula is ``src/textlayout/quantum/theory.py``
    (``squid_flux_modulation``). Requires ``EJ/EC >> 1``.
    """

    return math.sqrt(8.0 * ej_ghz * ec_ghz) - ec_ghz


def analytic_optimum_ej_ghz(
    target_f01_ghz: float = TARGET_F01_GHZ, ec_ghz: float = EC_GHZ
) -> float:
    """EJ (GHz) whose analytic f01 equals ``target_f01_ghz``."""

    return (target_f01_ghz + ec_ghz) ** 2 / (8.0 * ec_ghz)


def objective_ghz(ej_ghz: float) -> float:
    """Study objective: |f01(EJ) - 6.0 GHz| for the fixed smoke case."""

    return abs(transmon_f01_ghz(ej_ghz) - TARGET_F01_GHZ)


def fixed_case_mismatch(inputs: OptunaInput) -> str | None:
    """Reason ``inputs`` is not the fixed smoke case, or None.

    The adapter supports exactly one smoke case: the module-level
    constants below. A prepared input that changes any model
    parameter (EC, target, search range, seed, trial count,
    sampler) is rejected before execution, so the objective the
    study optimizes can never diverge from the objective the
    record ranks trials by (Codex review on PR #126: a 7 GHz
    target would reverse the ranking of two trials between the
    study and the recorded payload).
    """

    if inputs.ec_ghz != EC_GHZ:
        return f"ec_ghz {inputs.ec_ghz} is not the fixed {EC_GHZ}"
    if inputs.target_f01_ghz != TARGET_F01_GHZ:
        return f"target_f01_ghz {inputs.target_f01_ghz} is not the fixed {TARGET_F01_GHZ}"
    if inputs.ej_low_ghz != EJ_LOW_GHZ:
        return f"ej_low_ghz {inputs.ej_low_ghz} is not the fixed {EJ_LOW_GHZ}"
    if inputs.ej_high_ghz != EJ_HIGH_GHZ:
        return f"ej_high_ghz {inputs.ej_high_ghz} is not the fixed {EJ_HIGH_GHZ}"
    if inputs.seed != SEED:
        return f"seed {inputs.seed} is not the fixed {SEED}"
    if inputs.n_trials != N_TRIALS:
        return f"n_trials {inputs.n_trials} is not the fixed {N_TRIALS}"
    if inputs.sampler != SAMPLER:
        return f"sampler {inputs.sampler!r} is not the fixed {SAMPLER!r}"
    return None


class OptunaInput(BaseModel):
    """Explicit inputs for the fixed-seed TPE smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    optuna_version: str = Field(default=OPTUNA_VERSION, pattern=r"^5\.1\.0$")
    wheel_sha256: str = Field(default=OPTUNA_WHEEL_SHA256, min_length=64, max_length=64)
    git_pin: str = Field(default=OPTUNA_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    run_file: str = Field(default=RUN_FILE)
    ec_ghz: float = Field(default=EC_GHZ, gt=0)
    target_f01_ghz: float = Field(default=TARGET_F01_GHZ, gt=0)
    ej_low_ghz: float = Field(default=EJ_LOW_GHZ, gt=0)
    ej_high_ghz: float = Field(default=EJ_HIGH_GHZ, gt=EJ_LOW_GHZ)
    seed: int = Field(default=SEED, ge=0)
    n_trials: int = Field(default=N_TRIALS, gt=0)
    sampler: str = Field(default=SAMPLER)
    command: str = Field(
        default=(
            "OptunaProbe: fixed-seed TPE study (20 trials, seed 42) "
            "tuning EJ in [10, 30] GHz to minimize |f01 - 6.0 GHz| "
            "under f01 = sqrt(8*EJ*EC) - EC with EC = 0.25 GHz; "
            "best trial judged against the analytic optimum "
            "EJ* = 19.53125 GHz; study run twice, payloads compared"
        )
    )


class OptunaRunAssessment(BaseModel):
    """Strict reading of an ``optuna_run.json`` produced by this adapter."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.optuna-run\.v1$",
    )
    optuna_version: str = Field(pattern=r"^5\.1\.0$")
    n_trials: int = Field(ge=0)
    best_ej_ghz: float = Field(gt=0)
    best_f01_ghz: float = Field(gt=0)
    best_value_ghz: float = Field(ge=0)
    repeat_identical: bool
    repeat_json_sha256: str = Field(min_length=64, max_length=64)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> OptunaInput:
    """The one predeclared smoke case, from the module-level truth."""

    return OptunaInput()


# --- Analytic comparison (stdlib only) --------------------------------------


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"optuna run {field} is not a number: {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"optuna run {field} is not finite: {value!r}")
    return number


def _count(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"optuna run {field} is not an integer: {value!r}")
    return int(value)


def gate_results(
    *,
    optuna_version: str,
    trial_count: int,
    best_f01_ghz: float,
    best_ej_ghz: float,
    repeat_identical: bool,
    best_is_min: bool,
    objectives_finite_nonnegative: bool,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    return {
        "optuna_version_is_5.1.0": optuna_version == OPTUNA_VERSION,
        "trial_count_exact_20": trial_count == N_TRIALS,
        "best_f01_within_0.05_ghz": abs(best_f01_ghz - TARGET_F01_GHZ)
        <= GATE_MAX_ABS_F01_ERROR_GHZ,
        "best_ej_within_0.25_ghz": abs(best_ej_ghz - EJ_STAR_GHZ)
        <= GATE_MAX_ABS_EJ_ERROR_GHZ,
        "repeat_run_byte_identical": repeat_identical,
        "best_value_is_min_over_trials": best_is_min,
        "objectives_finite_and_nonnegative": objectives_finite_nonnegative,
    }


def assess_optuna_run(run: dict[str, Any]) -> OptunaRunAssessment:
    """Validate a run record and judge it against the gates.

    The gates are recomputed here from the recorded trials, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag. Every
    recorded trial ``f01`` and objective is recomputed from its
    recorded ``EJ`` with the analytic formula; the recorded best
    trial must be the argmin of the recorded objectives; the
    recorded repeat flag must be true; and the recorded repeat
    sha must equal the hash of the trial payload rebuilt from
    the record, so a forged repeat sha is rejected.
    """

    try:
        schema = run["schema"]
        if schema != RUN_SCHEMA:
            raise ValueError(f"optuna run schema is not {RUN_SCHEMA}: {schema!r}")
        optuna_version = run["optuna_version"]
        if not isinstance(optuna_version, str):
            raise ValueError(
                f"optuna run optuna_version is not a string: {optuna_version!r}"
            )
        trials_raw = run["trials"]
        # The record must carry the fixed smoke case: a record
        # claiming another EC, target, search range, seed, trial
        # count, or sampler was not produced by this adapter's one
        # supported case and is rejected, not re-judged against
        # gates defined for the fixed case.
        for field, expected in (
            ("ec_ghz", EC_GHZ),
            ("target_f01_ghz", TARGET_F01_GHZ),
            ("ej_low_ghz", EJ_LOW_GHZ),
            ("ej_high_ghz", EJ_HIGH_GHZ),
            ("seed", SEED),
            ("n_trials", N_TRIALS),
            ("sampler", SAMPLER),
        ):
            if run.get(field) != expected:
                raise ValueError(
                    f"optuna run {field} {run.get(field)!r} is not the fixed {expected!r}"
                )
        if not isinstance(trials_raw, list) or len(trials_raw) != N_TRIALS:
            raise ValueError(
                f"optuna run trials is not a {N_TRIALS}-list: {trials_raw!r}"
            )
        objectives: list[float] = []
        for index, trial in enumerate(trials_raw):
            if not isinstance(trial, dict):
                raise ValueError(f"optuna run trial {index} is not an object")
            if trial.get("trial") != index:
                raise ValueError(f"optuna run trial {index} has a wrong index")
            ej = _finite_number(trial.get("ej_ghz"), "ej_ghz")
            if not EJ_LOW_GHZ <= ej <= EJ_HIGH_GHZ:
                raise ValueError(f"optuna run trial {index} EJ is out of range: {ej!r}")
            f01 = _finite_number(trial.get("f01_ghz"), "f01_ghz")
            if f01 != transmon_f01_ghz(ej):
                raise ValueError(
                    f"optuna run trial {index} f01 {f01!r} is not the analytic "
                    f"f01({ej!r})"
                )
            objective = _finite_number(trial.get("objective_ghz"), "objective_ghz")
            if objective != abs(f01 - TARGET_F01_GHZ):
                raise ValueError(
                    f"optuna run trial {index} objective {objective!r} is not "
                    f"|f01 - 6.0|"
                )
            objectives.append(objective)
        best_value = _finite_number(run.get("best_value_ghz"), "best_value_ghz")
        if best_value != min(objectives):
            raise ValueError("optuna run best_value_ghz is not the min over trials")
        best_index = objectives.index(best_value)
        best_ej = _finite_number(run.get("best_ej_ghz"), "best_ej_ghz")
        best_f01 = _finite_number(run.get("best_f01_ghz"), "best_f01_ghz")
        if best_ej != _finite_number(trials_raw[best_index].get("ej_ghz"), "ej_ghz"):
            raise ValueError("optuna run best_ej_ghz is not the argmin trial EJ")
        if best_f01 != transmon_f01_ghz(best_ej):
            raise ValueError("optuna run best_f01_ghz is not the analytic f01(best EJ)")
        repeat_identical = run["repeat_identical"]
        if repeat_identical is not True:
            raise ValueError(
                f"optuna run repeat_identical is not true: {repeat_identical!r}"
            )
        repeat_sha = run["repeat_json_sha256"]
        if (
            not isinstance(repeat_sha, str)
            or len(repeat_sha) != 64
            or any(c not in "0123456789abcdef" for c in repeat_sha)
        ):
            raise ValueError(f"optuna run repeat_json_sha256 is not 64 hex: {repeat_sha!r}")
        if _count(run.get("best_trial"), "best_trial") != best_index:
            raise ValueError("optuna run best_trial is not the argmin trial index")
        # The repeat sha is the sha256 of the repeat study's
        # serialized trial payload (trials + best fields, no repeat
        # metadata). Rebuild that payload from the record in the
        # adapter's key order: a forged repeat sha is rejected.
        payload = {
            "trials": trials_raw,
            "best_ej_ghz": best_ej,
            "best_f01_ghz": best_f01,
            "best_value_ghz": best_value,
            "best_trial": best_index,
        }
        payload_sha = hashlib.sha256(
            (json.dumps(payload, indent=2) + "\n").encode("utf-8")
        ).hexdigest()
        if payload_sha != repeat_sha:
            raise ValueError(
                "optuna run repeat_json_sha256 does not match the "
                "recomputed trial payload hash"
            )
        results = run["results"]
        if not isinstance(results, dict):
            raise ValueError("optuna run results is not an object")
        if results.get("solver_success") is not True:
            raise ValueError("optuna run results solver_success is not true")
        if _count(results.get("return_code"), "return_code") != 0:
            raise ValueError("optuna run results return_code is not 0")
        gates = gate_results(
            optuna_version=optuna_version,
            trial_count=len(trials_raw),
            best_f01_ghz=best_f01,
            best_ej_ghz=best_ej,
            repeat_identical=True,
            best_is_min=True,
            objectives_finite_nonnegative=all(
                math.isfinite(v) and v >= 0.0 for v in objectives
            ),
        )
        all_pass = all(gates.values())
        return OptunaRunAssessment(
            record_schema=schema,
            optuna_version=optuna_version,
            n_trials=len(trials_raw),
            best_ej_ghz=best_ej,
            best_f01_ghz=best_f01,
            best_value_ghz=best_value,
            repeat_identical=True,
            repeat_json_sha256=repeat_sha,
            return_code=0,
            solver_success=True,
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"optuna run record is missing required fields: {exc}") from exc


# --- Discovery + lazy import -------------------------------------------------


def _discovered_parent(explicit: str | None = None) -> Path | None:
    """Parent directory of the discovered ``optuna`` package, or None."""

    location = discover_optuna(explicit)
    if location is None:
        return None
    return Path(location).parent


def _import_selected(module_name: str, explicit: str | None = None) -> Any | None:
    """Import ``module_name`` from the installation discovery selected.

    The discovered location (explicit path, ``TEXTLAYOUT_OPTUNA``,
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


def _import_optuna(explicit: str | None = None) -> Any | None:
    """Import ``optuna`` from the installation discovery selected."""

    return _import_selected("optuna", explicit)


def _metadata_version_for(parent: str | None) -> str | None:
    """Distribution version of ``optuna`` belonging to ``parent``.

    The metadata must belong to the installation discovery
    selected: a distribution whose dist-info directory is not
    under the selected parent is rejected, so a version from
    another installation can never stand in for the selected
    one. Used only as a cross-check on the module's own
    ``__version__`` (see :func:`optuna_version`).
    """

    try:
        dist = importlib.metadata.distribution("optuna")
    except importlib.metadata.PackageNotFoundError:
        return None
    if parent is not None:
        dist_path = getattr(dist, "_path", None)
        if dist_path is not None:
            dist_str = str(dist_path)
            if dist_str != parent and not dist_str.startswith(parent + os.sep):
                return None
    return dist.version


def optuna_version(explicit: str | None = None) -> str | None:
    """Installed ``optuna`` version from the discovered installation, or None.

    The version comes from the module's own ``__version__``
    attribute, read from the module discovery selected, and is
    cross-checked against distribution metadata belonging to
    the same installation when that metadata is available: a
    mismatch means the import and the metadata disagree about
    which installation is in use, and None is returned.
    """

    module = _import_optuna(explicit)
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


def discover_optuna(explicit: str | None = None) -> str | None:
    """Return the installed ``optuna`` package location, or None.

    Order: explicit path, ``TEXTLAYOUT_OPTUNA``, then the
    importable ``optuna`` package. Discovery never installs,
    downloads, or executes any Optuna workload beyond the
    version import.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(OPTUNA_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "__init__.py":
            return str(candidate.parent)
        if candidate.is_dir():
            pkg = candidate / "optuna"
            if pkg.is_dir() and (pkg / "__init__.py").is_file():
                return str(pkg)
            if (candidate / "__init__.py").is_file():
                return str(candidate)
    try:
        spec = importlib.util.find_spec("optuna")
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


def optuna_available(explicit: str | None = None) -> bool:
    """True only when the pinned Optuna 5.1.0 is present."""

    if discover_optuna(explicit) is None:
        return False
    return optuna_version(explicit) == OPTUNA_VERSION


def _distribution_version(name: str) -> str | None:
    """Installed distribution version, or None (informational only)."""

    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


# --- Fixed-seed TPE study ----------------------------------------------------


def _run_study(optuna: Any, inputs: OptunaInput) -> dict[str, Any]:
    """Run one fixed-seed TPE study; return its deterministic payload.

    The payload carries only deterministic fields -- trial index,
    EJ, analytic f01, and objective -- so two runs with the same
    seed serialize byte-identically. Trial datetimes and runtimes
    are deliberately excluded: they vary run to run and are not
    part of the comparison.
    """

    logging = getattr(optuna, "logging", None)
    set_verbosity = getattr(logging, "set_verbosity", None) if logging else None
    warning = getattr(logging, "WARNING", None) if logging else None
    if callable(set_verbosity) and warning is not None:
        set_verbosity(warning)
    samplers = getattr(optuna, "samplers", None)
    tpe_cls = getattr(samplers, "TPESampler", None) if samplers else None
    if tpe_cls is None:
        raise ValueError("optuna samplers.TPESampler is not available")
    sampler = tpe_cls(seed=inputs.seed)

    def _objective(trial: Any) -> float:
        ej = trial.suggest_float("EJ_GHz", inputs.ej_low_ghz, inputs.ej_high_ghz)
        # The objective is computed from the supplied inputs, not
        # the module constants, so the study and the recorded
        # ranking can never diverge; execute() additionally rejects
        # nondefault inputs before the study runs.
        return abs(transmon_f01_ghz(float(ej), inputs.ec_ghz) - inputs.target_f01_ghz)

    study = optuna.create_study(direction="minimize", sampler=sampler)
    study.optimize(_objective, n_trials=inputs.n_trials)
    trials: list[dict[str, Any]] = []
    for index, trial in enumerate(study.trials):
        ej = float(trial.params["EJ_GHz"])
        f01 = transmon_f01_ghz(ej, inputs.ec_ghz)
        trials.append(
            {
                "trial": index,
                "ej_ghz": ej,
                "f01_ghz": f01,
                "objective_ghz": abs(f01 - inputs.target_f01_ghz),
            }
        )
    best_value = min(t["objective_ghz"] for t in trials)
    best_index = next(i for i, t in enumerate(trials) if t["objective_ghz"] == best_value)
    best = trials[best_index]
    return {
        "trials": trials,
        "best_ej_ghz": best["ej_ghz"],
        "best_f01_ghz": best["f01_ghz"],
        "best_value_ghz": best_value,
        "best_trial": best_index,
    }


def _payload_bytes(payload: dict[str, Any]) -> bytes:
    """Deterministic JSON bytes of a study payload (explicit LF)."""

    return (json.dumps(payload, indent=2) + "\n").encode("utf-8")


# --- Evidence validation -----------------------------------------------------


def _validated_quantity_evidence(result: SimulationResult) -> QuantityEvidence | None:
    """Validate an executed result from its own data; never trust the cached flag.

    Returns the shared-contract :class:`QuantityEvidence` for
    the headline best-trial f01 when -- and only when -- the
    result's own numbers pass *every* acceptance gate and the
    retained solver outputs exist, are non-empty, and
    re-validate by content: the retained run record is
    re-judged by :func:`assess_optuna_run` (which recomputes
    every trial f01 and objective from the recorded EJ values
    and never trusts the flag), the retained quantities
    must match the record's best trial, and the retained
    input's SHA-256 must match the hash recorded in the run. A result whose
    artifacts were deleted, replaced with unrelated content,
    or whose quantities were tampered with, or whose
    ``all_gates_pass`` flag was forged returns None: the flag
    alone can never mint ``PHYSICS_VERIFIED``. The contract
    model's own validator is the last word: it re-enforces
    file existence, finite values, and error within tolerance
    structurally.
    """

    if result.solver != "optuna" or result.status != "executed":
        return None
    quantities = result.extracted_quantities
    if quantities.get("all_gates_pass") is not True:
        return None
    best_f01 = quantities.get("best_f01_ghz")
    if isinstance(best_f01, bool) or not isinstance(best_f01, (int, float)):
        return None
    best_number = float(best_f01)
    if not math.isfinite(best_number):
        return None
    if abs(best_number - TARGET_F01_GHZ) > GATE_MAX_ABS_F01_ERROR_GHZ:
        return None
    best_ej = quantities.get("best_ej_ghz")
    if isinstance(best_ej, bool) or not isinstance(best_ej, (int, float)):
        return None
    if abs(float(best_ej) - EJ_STAR_GHZ) > GATE_MAX_ABS_EJ_ERROR_GHZ:
        return None
    artifacts = result.artifacts
    output_files: list[str] = []
    for key in ("run", "input"):
        path = artifacts.get(key)
        if not isinstance(path, str) or not path:
            return None
        output_files.append(path)
    try:
        run_record = json.loads(Path(output_files[0]).read_bytes())
        if not isinstance(run_record, dict):
            return None
        if not assess_optuna_run(run_record).all_gates_pass:
            return None
        if run_record.get("best_f01_ghz") != best_number:
            return None
        if run_record.get("best_ej_ghz") != float(best_ej):
            return None
        if run_record.get("repeat_identical") is not True:
            return None
        repeat_sha = quantities.get("repeat_json_sha256")
        if not isinstance(repeat_sha, str) or len(repeat_sha) != 64:
            return None
        if run_record.get("repeat_json_sha256") != repeat_sha:
            return None
        # The retained input must be byte-identical to the input the
        # run recorded hashing: an overwritten input (e.g. a
        # different target) no longer reproduces this result, so it
        # cannot certify it. Existence/size checks are not enough.
        recorded_hashes = run_record.get("input_file_hashes")
        if not isinstance(recorded_hashes, dict):
            return None
        recorded_input_sha = recorded_hashes.get(INPUT_FILE)
        if not isinstance(recorded_input_sha, str) or len(recorded_input_sha) != 64:
            return None
        actual_input_sha = hashlib.sha256(
            Path(output_files[1]).read_bytes()
        ).hexdigest()
        if actual_input_sha != recorded_input_sha:
            return None
        return QuantityEvidence(
            quantity="Optuna TPE best transmon f01 vs 6.0 GHz target",
            target_value=TARGET_F01_GHZ,
            target_unit="GHz",
            extracted_value=best_number,
            extracted_unit="GHz",
            error_percent=rel_err(best_number, TARGET_F01_GHZ) * 100.0,
            tolerance_percent=GATE_MAX_ABS_F01_ERROR_GHZ / TARGET_F01_GHZ * 100.0,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"optuna {OPTUNA_VERSION}",
            parser="textlayout.solvers.optuna_adapter.OptunaAdapter.parse",
            output_files=output_files,
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class OptunaAdapter:
    """Fixed-seed TPE Optuna adapter satisfying ``SolverAdapter``."""

    name: str = "optuna"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_optuna(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return optuna_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed TPE smoke-case input; no study is run here.

        ``spec``/``geometry``/``technology`` are accepted for protocol
        conformance only: the bounded scope is one fixed study, so they do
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
                solver="optuna",
                readiness_level=0,
                reason=f"optuna probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="optuna",
                readiness_level=0,
                reason=f"optuna probe preparation failed: {exc}",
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
            solver="optuna",
            readiness_level=2,
            reason="optuna TPE probe input prepared; no study run.",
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
        """Run the fixed-seed TPE study twice and judge it.

        ``executable`` is accepted for protocol conformance only: this
        adapter executes in-process (there is no separate solver
        binary; the langgraph module adapter follows the same
        convention). The installation executed is the one
        :func:`discover_optuna` selects (explicit path,
        ``TEXTLAYOUT_OPTUNA``, or the ambient package), resolved
        through :func:`_import_optuna`, so an isolated install
        pointed at by the environment is actually the one that runs.
        The study is run twice with the same fixed seed; the two
        serialized trial payloads must be byte-identical, so the
        repeat gate judges determinism, not a cached flag.
        """

        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="optuna",
                readiness_level=prepared.readiness_level,
                reason="Prepared optuna run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = OptunaInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="optuna",
                readiness_level=prepared.readiness_level,
                reason=f"optuna probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        mismatch = fixed_case_mismatch(inputs)
        if mismatch is not None:
            return SimulationResult(
                status="failed",
                solver="optuna",
                readiness_level=prepared.readiness_level,
                reason=(
                    "optuna probe input is not the fixed smoke case: "
                    f"{mismatch}; only the fixed case is supported."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="optuna",
                readiness_level=prepared.readiness_level,
                reason=("optuna 5.1.0 is not installed; returning SKIPPED_SOLVER_ABSENT."),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # Static imports would make mypy resolve the optional
        # ``optuna`` package, which is not installed in every CI
        # configuration; importlib keeps the discovery lazy and
        # the adapter type-checkable. The import resolves through
        # discovery, so the selected isolated installation is the
        # one that runs (see _import_optuna); it returns None
        # instead of raising when no installation is importable.
        optuna = _import_optuna()
        if optuna is None:
            return SimulationResult(
                status="skipped",
                solver="optuna",
                readiness_level=prepared.readiness_level,
                reason=(
                    "optuna is not importable (discovery selected no "
                    "installation); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            canonical = _run_study(optuna, inputs)
            repeat = _run_study(optuna, inputs)
            canonical_bytes = _payload_bytes(canonical)
            repeat_bytes = _payload_bytes(repeat)
            repeat_identical = canonical_bytes == repeat_bytes
            repeat_sha = hashlib.sha256(repeat_bytes).hexdigest()
            objectives = [t["objective_ghz"] for t in canonical["trials"]]
            gates = gate_results(
                optuna_version=optuna_version() or "",
                trial_count=len(canonical["trials"]),
                best_f01_ghz=canonical["best_f01_ghz"],
                best_ej_ghz=canonical["best_ej_ghz"],
                repeat_identical=repeat_identical,
                best_is_min=canonical["best_value_ghz"] == min(objectives),
                objectives_finite_nonnegative=all(
                    math.isfinite(v) and v >= 0.0 for v in objectives
                ),
            )
            record: dict[str, Any] = {
                "schema": RUN_SCHEMA,
                "engine": (
                    "optuna 5.1.0 OptunaProbe: fixed-seed TPE study "
                    "(20 trials, seed 42) tuning EJ in [10, 30] GHz to "
                    "minimize |f01 - 6.0 GHz| under f01 = "
                    "sqrt(8*EJ*EC) - EC with EC = 0.25 GHz; best trial "
                    "judged against the analytic optimum EJ* = "
                    "19.53125 GHz; study run twice, payloads compared"
                ),
                "producer": "textlayout.solvers.optuna_adapter.OptunaAdapter.execute",
                "optuna_version": OPTUNA_VERSION,
                "numpy_version": _distribution_version("numpy"),
                "wheel_sha256": OPTUNA_WHEEL_SHA256,
                "git_pin": OPTUNA_PIN,
                "component_name": inputs.component_name,
                "run_file": inputs.run_file,
                "ec_ghz": inputs.ec_ghz,
                "target_f01_ghz": inputs.target_f01_ghz,
                "ej_low_ghz": inputs.ej_low_ghz,
                "ej_high_ghz": inputs.ej_high_ghz,
                "ej_star_ghz": EJ_STAR_GHZ,
                "seed": inputs.seed,
                "n_trials": inputs.n_trials,
                "sampler": inputs.sampler,
                "trials": canonical["trials"],
                "best_trial": canonical["best_trial"],
                "best_ej_ghz": canonical["best_ej_ghz"],
                "best_f01_ghz": canonical["best_f01_ghz"],
                "best_value_ghz": canonical["best_value_ghz"],
                "repeat_identical": repeat_identical,
                "repeat_json_sha256": repeat_sha,
                "results": {
                    "best_ej_ghz": canonical["best_ej_ghz"],
                    "best_f01_ghz": canonical["best_f01_ghz"],
                    "best_value_ghz": canonical["best_value_ghz"],
                    "return_code": 0,
                    "solver_success": True,
                },
                "gates": {
                    "max_abs_f01_error_ghz": GATE_MAX_ABS_F01_ERROR_GHZ,
                    "max_abs_ej_error_ghz": GATE_MAX_ABS_EJ_ERROR_GHZ,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    INPUT_FILE: hashlib.sha256(Path(artifacts["input"]).read_bytes()).hexdigest(),
                },
            }
            run_path = out / RUN_FILE
            # Explicit LF bytes, as for the input file above.
            # No runtime is recorded in the run file: the probe
            # script runs the whole adapter twice and compares
            # the run files byte-for-byte.
            run_path.write_bytes((json.dumps(record, indent=2) + "\n").encode("utf-8"))
            require_artifact(run_path, "optuna run record")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="optuna",
                readiness_level=prepared.readiness_level,
                reason=f"optuna TPE probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "best_ej_ghz": canonical["best_ej_ghz"],
            "best_f01_ghz": canonical["best_f01_ghz"],
            "best_value_ghz": canonical["best_value_ghz"],
            "best_trial": canonical["best_trial"],
            "n_trials": len(canonical["trials"]),
            "ej_star_ghz": EJ_STAR_GHZ,
            "repeat_identical": repeat_identical,
            "repeat_json_sha256": repeat_sha,
            "all_gates_pass": all_pass,
            "optuna_version": OPTUNA_VERSION,
            "wheel_sha256": OPTUNA_WHEEL_SHA256,
            "git_pin": OPTUNA_PIN,
        }
        artifacts.update({"run": str(out / RUN_FILE)})
        return SimulationResult(
            status="executed",
            solver="optuna",
            readiness_level=4 if all_pass else 3,
            reason=(
                "optuna 5.1.0 fixed-seed TPE study executed; best "
                "trial EJ and f01 agree with the analytic optimum "
                "within the gates, and the repeat study reproduces "
                "the trial payload byte-for-byte."
                if all_pass
                else "optuna 5.1.0 fixed-seed TPE study executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                canonical["best_f01_ghz"],
                TARGET_F01_GHZ,
                GATE_MAX_ABS_F01_ERROR_GHZ / TARGET_F01_GHZ * 100.0,
                "optuna TPE best transmon f01 vs 6.0 GHz target",
            ),
            warnings=(
                "Fixed-seed TPE probe only; other samplers, pruners, "
                "multi-objective studies, RDB storage, distributed "
                "optimization, and any full-toolkit claim are out of "
                "scope -- see docs/integrations/optuna.md.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"optuna {OPTUNA_VERSION}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> OptunaRunAssessment:
        """Read an ``optuna_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"optuna run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("optuna run record is not a JSON object")
        return assess_optuna_run(record)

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

        The claim is explicit: the optuna 5.1.0 fixed-seed TPE
        study (20 trials, seed 42) tunes EJ in [10, 30] GHz to
        minimize |f01 - 6.0 GHz| under the analytic transmon
        model, and its best trial agrees with the analytic
        optimum EJ* = 19.53125 GHz within the stated gates,
        with the repeat study reproducing the trial payload
        byte-for-byte. No other sampler, pruner, multi-objective
        study, RDB storage, distributed optimization, or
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
            "schema": "textlayout.optuna-adapter-evidence.v1",
            "solver": "optuna",
            "required_optuna_version": OPTUNA_VERSION,
            "optuna_version": OPTUNA_VERSION,
            "numpy_version": NUMPY_VERSION,
            "wheel_sha256": OPTUNA_WHEEL_SHA256,
            "source_pin": OPTUNA_PIN,
            "quantity": "optuna TPE best transmon f01 vs the 6.0 GHz "
            "target, with every trial f01 and objective recomputed "
            "from the recorded EJ values against the analytic model "
            "and the best trial judged against EJ* = 19.53125 GHz",
            "gates": {
                "max_abs_f01_error_ghz": GATE_MAX_ABS_F01_ERROR_GHZ,
                "max_abs_ej_error_ghz": GATE_MAX_ABS_EJ_ERROR_GHZ,
            },
            "quantity_evidence": quantity_evidence,
            "status": status,
        }


#: Re-exported for tests that build a study without the adapter.
__all__ = [
    "OPTUNA_VERSION",
    "OPTUNA_PIN",
    "OPTUNA_WHEEL_SHA256",
    "OPTUNA_SDIST_SHA256",
    "OPTUNA_LICENSE",
    "NUMPY_VERSION",
    "COMPONENT_NAME",
    "RUN_FILE",
    "INPUT_FILE",
    "EC_GHZ",
    "TARGET_F01_GHZ",
    "EJ_LOW_GHZ",
    "EJ_HIGH_GHZ",
    "EJ_STAR_GHZ",
    "SEED",
    "N_TRIALS",
    "SAMPLER",
    "GATE_MAX_ABS_F01_ERROR_GHZ",
    "GATE_MAX_ABS_EJ_ERROR_GHZ",
    "OptunaInput",
    "OptunaRunAssessment",
    "OptunaAdapter",
    "analytic_optimum_ej_ghz",
    "assess_optuna_run",
    "default_input",
    "discover_optuna",
    "fixed_case_mismatch",
    "gate_results",
    "objective_ghz",
    "optuna_available",
    "optuna_version",
    "transmon_f01_ghz",
    "rel_err",
]
