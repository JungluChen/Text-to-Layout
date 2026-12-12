"""Stable Baselines3 typed adapter: seeded PPO placement vs optimal policy.

The upstream package is Stable Baselines3
(``DLR-RM/stable-baselines3``, MIT), pinned at release 2.9.2 (tag
``v2.9.2``, tag commit ``0cdcd200deef06b9ad0af72f6ddfb07c06c6df39``,
published 2026-10-26; ``master`` HEAD at review time
``928637704bac7a3334a82c5f01b5f022d514384c``). The install pins the
PyPI wheel ``stable_baselines3-2.9.2-py3-none-any.whl`` (188,412
bytes, sha256
``0b7db1789bea31d43b3e9be4f88abf639549b587f2bf2a2461ee9d3d77c68e96``)
on CPU-only torch 2.15.0+cpu with gymnasium 1.4.0. Stable
Baselines3 is MIT; no upstream code is vendored, repository code
never imports ``stable_baselines3`` (only the generated driver under
the isolated venv python does), and it is attributed in
``external_tools/registry.toml`` (and the generated
``THIRD_PARTY_NOTICES.md``) and
``docs/integrations/plugins/078-stable-baselines3.json``.

The fixed probe is a deterministic 1-D placement task: positions
-3..3, target 2, actions move -1/0/+1 (clamped), reward -0.1 per
step plus 1.0 on reaching the target (terminal), horizon 20, starts
uniform in -3..1. The real upstream ``PPO`` (MlpPolicy [32,32],
seed 0, n_steps 64, batch 32, 6000 timesteps, CPU, one torch
thread) is trained in the driver, then evaluated deterministically
from every start -3..1. The optimal policy (always move right)
gives return ``1 - 0.1*(2-start)`` in ``2-start`` steps; every
retained return/step count is compared against that closed-form
optimum recomputed in this module (gate 1e-6), together with
deterministic-predict agreement and save/load action agreement
(both must be exactly 1). The control executes the reversed action
(``2-a``) of the same trained policy; it must match the reversed
optimal-policy simulation and differ from the probe.

Scope is exactly that: one seeded PPO run on one tiny deterministic
placement env. No other algorithm (SAC/DQN/...), vectorized envs,
hyperparameter tuning, layout placement/routing claim, or
full-toolkit claim."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeGuard

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from textlayout.evidence.contract import EvidenceError, EvidenceStatus, QuantityEvidence
from textlayout.integrations.inventory import tool_cache_roots
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact, run_subprocess

STABLE_BASELINES3_VERSION = "2.9.2"
STABLE_BASELINES3_TAG = "v2.9.2"
STABLE_BASELINES3_TAG_COMMIT = "0cdcd200deef06b9ad0af72f6ddfb07c06c6df39"
STABLE_BASELINES3_MAIN_COMMIT = "928637704bac7a3334a82c5f01b5f022d514384c"
STABLE_BASELINES3_LICENSE = "MIT"
STABLE_BASELINES3_WHEEL = "stable_baselines3-2.9.2-py3-none-any.whl"
STABLE_BASELINES3_WHEEL_SHA256 = "0b7db1789bea31d43b3e9be4f88abf639549b587f2bf2a2461ee9d3d77c68e96"
STABLE_BASELINES3_WHEEL_URL = (
    "https://files.pythonhosted.org/packages/b0/c0/"
    "d4f648cbfb1efce94ad0dd0db3487e3e8f2bd572f035cfc0fc1b8a070cfe/"
    "stable_baselines3-2.9.2-py3-none-any.whl"
)
STABLE_BASELINES3_WHEEL_SIZE_BYTES = 188412
STABLE_BASELINES3_ENV_VAR = "TEXTLAYOUT_STABLE_BASELINES3"
STABLE_BASELINES3_SMOKE_LAUNCHER = "stable-baselines3-smoke"

# --- fixed smoke case ---------------------------------------------------------
STARTS: tuple[int, ...] = (-3, -2, -1, 0, 1)
TARGET = 2
HORIZON = 20
STEP_REWARD = -0.1
TARGET_REWARD = 1.0
SEED = 0
TIMESTEPS = 6000
GATE_MAX_ABS_ERROR = 1e-6
CONTROL_MIN_DIFFERENCE = 1e-3

EXPECTED_TRUTH: dict[str, Any] = {
    "starts": list(STARTS),
    "target": TARGET,
    "horizon": HORIZON,
    "step_reward": STEP_REWARD,
    "target_reward": TARGET_REWARD,
    "seed": SEED,
    "timesteps": TIMESTEPS,
}

RUN_SCHEMA = "textlayout.stable-baselines3-run.v1"
VALUES_SCHEMA = "textlayout.stable-baselines3-values.v1"
INPUT_SCHEMA = "textlayout.stable-baselines3-input.v1"
EVIDENCE_SCHEMA = "textlayout.stable-baselines3-adapter-evidence.v1"
DRIVER_SCRIPT = "run_stable_baselines3_probe.py"
INPUT_RECORD = "stable_baselines3_smoke_input.json"
RUN_RECORD = "stable_baselines3_run.json"
VALUES_FILE = "stable_baselines3_values.json"
CONTROL_RUN_RECORD = "stable_baselines3_control_run.json"
CONTROL_VALUES_FILE = "stable_baselines3_control_values.json"
CONTROL_MODE = "control-reversed-actions"
PRIMARY_KEY = "return0"
QUANTITY = "SB3 PPO return from start -3 vs optimal-policy return"


def _driver_source() -> str:
    """Self-contained driver run under the isolated venv python.

    It imports no repository code: it reads the input record, runs the
    real upstream Stable Baselines3 2.9.2 probe (``probe`` mode) or the
    ``control-reversed-actions`` control, and writes the retained values plus
    the run record with the values file's SHA-256.
    """

    return '\nimport hashlib\nimport json\nimport os\nimport sys\nimport time\n\nCONTROL_MODE = "control-reversed-actions"\nVALUES_SCHEMA = "textlayout.stable-baselines3-values.v1"\nRUN_SCHEMA = "textlayout.stable-baselines3-run.v1"\nENGINE = "Stable Baselines3 PPO (seeded) on a deterministic 1-D placement env (CPU)"\nVERSION_FIELD = "stable_baselines3_version"\nPRIMARY_KEY = "return0"\n\n\ndef compute_values(inputs, mode):\n    import os\n\n    import gymnasium as gym\n    import numpy as np\n    import torch\n    from gymnasium import spaces\n    from stable_baselines3 import PPO\n    from stable_baselines3.common.monitor import Monitor\n\n    import stable_baselines3\n\n    torch.set_num_threads(1)\n    truth = inputs["truth"]\n    target = int(truth["target"])\n    horizon = int(truth["horizon"])\n\n    class PlacementEnv(gym.Env):\n        metadata = {}\n\n        def __init__(self):\n            self.action_space = spaces.Discrete(3)\n            self.observation_space = spaces.Box(\n                low=-3, high=3, shape=(1,), dtype=np.float32\n            )\n            self.pos = 0\n            self.steps = 0\n\n        def reset(self, *, seed=None, options=None):\n            super().reset(seed=seed)\n            self.pos = int(self.np_random.integers(-3, 2))\n            self.steps = 0\n            return np.array([self.pos], dtype=np.float32), {}\n\n        def step(self, action):\n            self.pos = max(-3, min(3, self.pos + int(action) - 1))\n            self.steps += 1\n            done = self.pos == target\n            truncated = self.steps >= horizon\n            reward = (float(truth["target_reward"]) if done else 0.0) + float(\n                truth["step_reward"]\n            )\n            return np.array([self.pos], dtype=np.float32), reward, done, truncated, {}\n\n    model = PPO(\n        "MlpPolicy",\n        Monitor(PlacementEnv()),\n        seed=int(truth["seed"]),\n        verbose=0,\n        n_steps=64,\n        batch_size=32,\n        policy_kwargs=dict(net_arch=[32, 32]),\n    )\n    model.learn(int(truth["timesteps"]))\n\n    def action_at(position):\n        obs = np.array([position], dtype=np.float32)\n        action, _ = model.predict(obs, deterministic=True)\n        return int(action)\n\n    deterministic_agreement = 1.0\n    for position in range(-3, 4):\n        if action_at(position) != action_at(position):\n            deterministic_agreement = 0.0\n    model.save("sb3_probe_model")\n    try:\n        loaded = PPO.load("sb3_probe_model")\n        save_load_agreement = 1.0\n        for position in range(-3, 4):\n            obs = np.array([position], dtype=np.float32)\n            loaded_action, _ = loaded.predict(obs, deterministic=True)\n            if int(loaded_action) != action_at(position):\n                save_load_agreement = 0.0\n    finally:\n        if os.path.exists("sb3_probe_model.zip"):\n            os.remove("sb3_probe_model.zip")\n\n    values = {\n        "deterministic_agreement": deterministic_agreement,\n        "save_load_agreement": save_load_agreement,\n    }\n    for i, start in enumerate(truth["starts"]):\n        env = PlacementEnv()\n        env.pos = int(start)\n        obs = np.array([start], dtype=np.float32)\n        total = 0.0\n        steps = 0\n        for _ in range(horizon):\n            action = action_at(int(obs[0]))\n            if mode != "probe":\n                action = 2 - action\n            obs, reward, done, truncated, _ = env.step(action)\n            total += float(reward)\n            steps += 1\n            if done or truncated:\n                break\n        values[f"return{i}"] = total\n        values[f"steps{i}"] = float(steps)\n    return values, stable_baselines3.__version__\n\n\ndef main() -> int:\n    started = time.perf_counter()\n    input_path = sys.argv[1]\n    mode = sys.argv[2] if len(sys.argv) > 2 else "probe"\n    if mode not in ("probe", CONTROL_MODE):\n        raise ValueError(f"unknown driver mode: {mode!r}")\n    with open(input_path, encoding="utf-8") as handle:\n        inputs = json.load(handle)\n    values, version = compute_values(inputs, mode)\n    values_name = inputs["values_file"] if mode == "probe" else inputs["control_values_file"]\n    payload = {\n        "schema": VALUES_SCHEMA,\n        "mode": mode,\n        "values": values,\n    }\n    with open(values_name, "w", encoding="utf-8") as handle:\n        json.dump(payload, handle, indent=2)\n        handle.write("\\n")\n    digest = hashlib.sha256()\n    with open(values_name, "rb") as handle:\n        for chunk in iter(lambda: handle.read(65536), b""):\n            digest.update(chunk)\n    record = {\n        "schema": RUN_SCHEMA,\n        "mode": mode,\n        "engine": ENGINE,\n        VERSION_FIELD: version,\n        "truth": inputs["truth"],\n        "values": {\n            "file": values_name,\n            "bytes": os.path.getsize(values_name),\n            "sha256": digest.hexdigest(),\n        },\n        "results": {\n            "return_code": 0,\n            "solver_success": True,\n            "runtime_seconds": time.perf_counter() - started,\n        },\n        "gates": {"max_abs_error": float(inputs["gate_max_abs_error"])},\n    }\n    record_name = inputs["run_record"] if mode == "probe" else inputs["control_run_record"]\n    with open(record_name, "w", encoding="utf-8") as handle:\n        json.dump(record, handle, indent=2)\n        handle.write("\\n")\n    print(f"{ENGINE}: mode={mode} primary={values[PRIMARY_KEY]!r}")\n    return 0\n\n\nif __name__ == "__main__":\n    raise SystemExit(main())\n'


@dataclass(frozen=True, slots=True)
class StableBaselines3Values:
    """One retained values record."""

    mode: str
    values: dict[str, float]


class StableBaselines3Input(BaseModel):
    """Fixed PPO placement probe inputs, written by ``prepare()``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_schema: str = Field(default=INPUT_SCHEMA)
    truth: dict[str, Any] = Field(default_factory=lambda: dict(EXPECTED_TRUTH))
    gate_max_abs_error: float = Field(default=GATE_MAX_ABS_ERROR, gt=0.0)
    driver_script: str = Field(default=DRIVER_SCRIPT, min_length=1)
    input_record: str = Field(default=INPUT_RECORD, min_length=1)
    run_record: str = Field(default=RUN_RECORD, min_length=1)
    values_file: str = Field(default=VALUES_FILE, min_length=1)
    control_run_record: str = Field(default=CONTROL_RUN_RECORD, min_length=1)
    control_values_file: str = Field(default=CONTROL_VALUES_FILE, min_length=1)

    @model_validator(mode="after")
    def _model_consistent(self) -> "StableBaselines3Input":
        if self.truth != EXPECTED_TRUTH:
            raise ValueError("truth must be the predeclared fixed SB3 case")
        if self.gate_max_abs_error != GATE_MAX_ABS_ERROR:
            raise ValueError("gate_max_abs_error must be the predeclared 1e-6")
        return self


def default_input() -> StableBaselines3Input:
    """The predeclared fixed smoke case."""

    return StableBaselines3Input()


def _simulate(start: int, action_for_position: Any) -> tuple[float, int]:
    """Exact deterministic dynamics: clamp to [-3, 3], -0.1/step,
    +1 and terminal at the target, horizon truncation."""

    position = start
    total = 0.0
    for step in range(1, HORIZON + 1):
        action = int(action_for_position(position))
        position = max(-3, min(3, position + action - 1))
        total += STEP_REWARD + (TARGET_REWARD if position == TARGET else 0.0)
        if position == TARGET:
            return total, step
    return total, HORIZON


def analytic_values(mode: str) -> dict[str, float]:
    """Optimal-policy (probe) / reversed-optimal (control) truth.

    The optimal action is always move-right (2) from every start
    below the target, reaching it in ``2-start`` steps with return
    ``1 - 0.1*(2-start)``; the control reverses it to move-left (0),
    clamping at -3 until the horizon. Both are recomputed here by
    exact simulation of the declared dynamics, stdlib only.
    """

    if mode == "probe":

        def policy(position: int) -> int:
            return 2

    elif mode == CONTROL_MODE:

        def policy(position: int) -> int:
            return 0
    else:
        raise ValueError(f"unknown Stable Baselines3 analytic mode: {mode!r}")
    values: dict[str, float] = {
        "deterministic_agreement": 1.0,
        "save_load_agreement": 1.0,
    }
    for i, start in enumerate(STARTS):
        total, steps = _simulate(start, policy)
        values[f"return{i}"] = total
        values[f"steps{i}"] = float(steps)
    return values


def _is_number(value: Any) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _values_from_json(data: Any, path: Path) -> StableBaselines3Values:
    """Parse and validate one retained values file (exact schema/keys)."""

    if not isinstance(data, dict) or set(data) != {"schema", "mode", "values"}:
        raise ValueError(f"Stable Baselines3 values file has the wrong shape: {path}")
    if data.get("schema") != VALUES_SCHEMA:
        raise ValueError(f"Stable Baselines3 values file has the wrong schema: {path}")
    mode = data.get("mode")
    if mode not in ("probe", CONTROL_MODE):
        raise ValueError(f"Stable Baselines3 values file has an unknown mode: {path}")
    raw = data.get("values")
    if not isinstance(raw, dict):
        raise ValueError(f"Stable Baselines3 values file has non-object values: {path}")
    expected = analytic_values(str(mode))
    if set(raw) != set(expected):
        raise ValueError(f"Stable Baselines3 values file has the wrong value keys: {path}")
    values: dict[str, float] = {}
    for name, value in raw.items():
        if not _is_number(value) or not math.isfinite(float(value)):
            raise ValueError(f"Stable Baselines3 values file has a bad value {name}: {path}")
        values[str(name)] = float(value)
    return StableBaselines3Values(mode=str(mode), values=values)


def read_stable_baselines3_values(path: str | Path) -> StableBaselines3Values:
    """Read one retained values file, validating it."""

    try:
        data = json.loads(Path(path).read_bytes())
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"Stable Baselines3 values file is missing or invalid: {exc}") from exc
    return _values_from_json(data, Path(path))


class StableBaselines3RunAssessment(BaseModel):
    """Judgement of one probe run, recomputed from the retained values."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record_schema: str
    version_ok: bool
    model_ok: bool
    max_abs_error: float
    primary_value: float
    primary_analytic: float
    runtime_seconds: float
    return_code: int
    solver_success: bool
    all_gates_pass: bool


class StableBaselines3ControlAssessment(BaseModel):
    """Judgement of one control run: the fault must be detected."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record_schema: str
    version_ok: bool
    model_ok: bool
    control_matches_analytic: bool
    values_differ_from_probe: bool
    max_abs_difference_from_probe: float
    max_abs_error_vs_control_analytic: float
    return_code: int
    solver_success: bool
    control_detected: bool


def _record_fields(
    run: dict[str, Any], values_path: Path, expected_mode: str
) -> tuple[str, int, bool, bool, bool, float]:
    """Validate the common run-record fields; raises on missing fields.

    Returns (schema, return_code, solver_success, version_ok, model_ok,
    runtime). ``model_ok`` requires the exact predeclared truth, the
    expected mode, and a values-file SHA-256/size record matching the
    retained file on disk -- a record cannot vouch for other values.
    """

    try:
        schema = str(run["schema"])
        mode = str(run["mode"])
        version = str(run["stable_baselines3_version"])
        truth = run["truth"]
        results = run["results"]
        return_code = results["return_code"]
        solver_success = results["solver_success"]
        runtime = float(results["runtime_seconds"])
        sha_record = run["values"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Stable Baselines3 run record is missing required fields: {exc}") from exc
    if not isinstance(return_code, int) or isinstance(return_code, bool):
        raise ValueError("Stable Baselines3 run record return_code is not an int")
    if not isinstance(solver_success, bool):
        raise ValueError("Stable Baselines3 run record solver_success is not a bool")
    if not math.isfinite(runtime) or runtime < 0.0:
        raise ValueError("Stable Baselines3 run record runtime is not finite/non-negative")
    sha_ok = False
    if isinstance(sha_record, dict):
        try:
            payload = values_path.read_bytes()
        except OSError:
            payload = b""
        sha_ok = (
            sha_record.get("file") == values_path.name
            and sha_record.get("bytes") == len(payload)
            and sha_record.get("sha256") == hashlib.sha256(payload).hexdigest()
        )
    model_ok = schema == RUN_SCHEMA and mode == expected_mode and truth == EXPECTED_TRUTH and sha_ok
    return (
        schema,
        return_code,
        solver_success,
        version == STABLE_BASELINES3_VERSION,
        model_ok,
        runtime,
    )


def assess_stable_baselines3_run(
    run: dict[str, Any], values_path: str | Path
) -> StableBaselines3RunAssessment:
    """Validate a probe run against the independently recomputed analytic
    values, never trusting the record's own flags."""

    path = Path(values_path)
    schema, return_code, solver_success, version_ok, model_ok, runtime = _record_fields(
        run, path, "probe"
    )
    record = read_stable_baselines3_values(path)
    analytic = analytic_values("probe")
    max_error = max(abs(record.values[k] - analytic[k]) for k in analytic)
    model_ok = model_ok and record.mode == "probe"
    all_pass = (
        solver_success
        and return_code == 0
        and version_ok
        and model_ok
        and max_error <= GATE_MAX_ABS_ERROR
    )
    return StableBaselines3RunAssessment(
        record_schema=schema,
        version_ok=version_ok,
        model_ok=model_ok,
        max_abs_error=max_error,
        primary_value=record.values[PRIMARY_KEY],
        primary_analytic=analytic[PRIMARY_KEY],
        runtime_seconds=runtime,
        return_code=return_code,
        solver_success=solver_success,
        all_gates_pass=all_pass,
    )


def assess_stable_baselines3_control_run(
    run: dict[str, Any],
    control_values_path: str | Path,
    probe_values_path: str | Path,
) -> StableBaselines3ControlAssessment:
    """Validate the control run: its values must match the control
    analytic truth and differ from the probe, and the run itself must
    have succeeded -- a failed run cannot satisfy the control gate."""

    path = Path(control_values_path)
    schema, return_code, solver_success, version_ok, model_ok, _runtime = _record_fields(
        run, path, CONTROL_MODE
    )
    control = read_stable_baselines3_values(path)
    probe = read_stable_baselines3_values(probe_values_path)
    analytic = analytic_values(CONTROL_MODE)
    error = max(abs(control.values[k] - analytic[k]) for k in analytic)
    difference = max(abs(control.values[k] - probe.values[k]) for k in analytic)
    matches = model_ok and control.mode == CONTROL_MODE and error <= GATE_MAX_ABS_ERROR
    differs = difference >= CONTROL_MIN_DIFFERENCE
    return StableBaselines3ControlAssessment(
        record_schema=schema,
        version_ok=version_ok,
        model_ok=model_ok,
        control_matches_analytic=matches,
        values_differ_from_probe=differs,
        max_abs_difference_from_probe=difference,
        max_abs_error_vs_control_analytic=error,
        return_code=return_code,
        solver_success=solver_success,
        control_detected=(
            matches and differs and version_ok and solver_success and return_code == 0
        ),
    )


# --- discovery ---------------------------------------------------------------


def _prefix_from_launcher(launcher: Path) -> Path | None:
    """Prefix of a ``stable-baselines3-smoke`` launcher (``<prefix>/bin/stable-baselines3-smoke``)."""

    try:
        resolved = launcher.resolve(strict=False)
    except (OSError, RuntimeError):
        return None
    if resolved.name != STABLE_BASELINES3_SMOKE_LAUNCHER or resolved.parent.name != "bin":
        return None
    prefix = resolved.parent.parent
    return prefix if (prefix / "venv" / "bin" / "python").is_file() else None


def _locate_prefix_from_value(value: str | None) -> Path | None:
    """Prefix from an explicit value: directory, launcher, venv python, PATH name.

    The validated prefix is returned absolute (lexically, without
    resolving interpreter symlinks): a relative prefix would pass the
    version probe from the caller's cwd but fail in ``execute()``,
    which invokes the interpreter with ``cwd=out``. An existing
    executable with an unrecognized basename is rejected directly
    instead of recursing through ``shutil.which``.
    """

    if not value:
        return None
    candidate = Path(value).expanduser()
    if candidate.is_dir():
        prefix: Path | None = candidate
    else:
        resolved = candidate if candidate.exists() else None
        if resolved is None:
            which = shutil.which(value)
            if which is None:
                return None
            resolved = Path(which)
        if resolved.name == STABLE_BASELINES3_SMOKE_LAUNCHER:
            prefix = _prefix_from_launcher(resolved)
            if prefix is None:
                return None
        elif resolved.name == "python" or resolved.name.startswith("python3"):
            prefix = resolved.parent.parent
            if prefix.name == "venv":
                prefix = prefix.parent
        else:
            return None
    if prefix is None or not (prefix / "venv" / "bin" / "python").is_file():
        return None
    return Path(os.path.abspath(prefix))


def _locate_stable_baselines3(explicit: str | None = None) -> Path | None:
    """Locate the isolated Stable Baselines3 prefix without executing a workload."""

    for value in (
        explicit,
        os.environ.get(STABLE_BASELINES3_ENV_VAR) if explicit is None else None,
    ):
        prefix = _locate_prefix_from_value(value)
        if prefix is not None:
            return prefix
        if value:
            return None
    resolved = shutil.which(STABLE_BASELINES3_SMOKE_LAUNCHER)
    if resolved:
        prefix = _prefix_from_launcher(Path(resolved))
        if prefix is not None:
            return prefix
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for candidate in sorted(root.glob(f"bin/{STABLE_BASELINES3_SMOKE_LAUNCHER}")):
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    prefix = _prefix_from_launcher(candidate)
                    if prefix is not None:
                        return prefix
            except OSError:
                continue
    return None


def discover_stable_baselines3(explicit: str | None = None) -> str | None:
    """Return the discovered isolated Stable Baselines3 install prefix, or None."""

    try:
        prefix = _locate_stable_baselines3(explicit)
    except (OSError, ValueError):
        return None
    return str(prefix) if prefix is not None else None


def _venv_python(prefix: Path) -> Path | None:
    candidate = prefix / "venv" / "bin" / "python"
    return candidate if candidate.is_file() else None


def _venv_package_version(python: Path, package: str) -> str | None:
    try:
        completed = subprocess.run(
            [
                str(python),
                "-c",
                f"import importlib.metadata; print(importlib.metadata.version({package!r}))",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    version = (completed.stdout or "").strip()
    return version or None


def _current_interpreter_has_stable_baselines3() -> bool:
    """True when ``stable_baselines3`` is importable here (find_spec never executes it)."""

    return importlib.util.find_spec("stable_baselines3") is not None


def stable_baselines3_python(explicit: str | None = None) -> str | None:
    """Venv python that can run the upstream probe, or None."""

    prefix = _locate_stable_baselines3(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return str(python)
    if _current_interpreter_has_stable_baselines3():
        return sys.executable
    return None


def stable_baselines3_version(explicit: str | None = None) -> str | None:
    """Version of the discovered Stable Baselines3 install, or None."""

    prefix = _locate_stable_baselines3(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return _venv_package_version(python, "stable-baselines3")
    if _current_interpreter_has_stable_baselines3():
        try:
            import importlib.metadata

            return importlib.metadata.version("stable-baselines3")
        except Exception:
            return None
    return None


def stable_baselines3_available(explicit: str | None = None) -> bool:
    """True only when the pinned Stable Baselines3 2.9.2 install is discoverable."""

    if stable_baselines3_python(explicit) is None:
        return False
    return stable_baselines3_version(explicit) == STABLE_BASELINES3_VERSION


# --- adapter -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StableBaselines3Adapter:
    """Fixed-probe Stable Baselines3 adapter satisfying ``SolverAdapter``."""

    name: str = "stable_baselines3"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_stable_baselines3(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return stable_baselines3_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed probe inputs; no solve is run here.

        ``spec``/``geometry``/``technology`` are accepted for protocol
        conformance only. ``output_dir`` must not exist yet.
        """

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
            inputs = default_input()
            payload = out / inputs.input_record
            payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
            driver = out / inputs.driver_script
            driver.write_text(_driver_source(), encoding="utf-8")
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="stable_baselines3",
                readiness_level=0,
                reason=f"Stable Baselines3 probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="stable_baselines3",
                readiness_level=0,
                reason=f"Stable Baselines3 probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        return SimulationResult(
            status="prepared",
            solver="stable_baselines3",
            readiness_level=2,
            reason="Stable Baselines3 probe inputs prepared; no solve run.",
            output_dir=out,
            artifacts={"input": str(payload), "driver": str(driver)},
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
        """Run the pinned upstream Stable Baselines3 probe and read back its values."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="stable_baselines3",
                readiness_level=prepared.readiness_level,
                reason="Prepared Stable Baselines3 run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = StableBaselines3Input.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
            if inputs != default_input():
                raise ValueError("prepared input is not the predeclared fixed case")
            driver_path = Path(artifacts["driver"])
            if driver_path.read_text(encoding="utf-8") != _driver_source():
                raise ValueError("prepared driver does not match the adapter driver")
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="stable_baselines3",
                readiness_level=prepared.readiness_level,
                reason=f"Stable Baselines3 probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="stable_baselines3",
                readiness_level=prepared.readiness_level,
                reason="Stable Baselines3 2.9.2 is not installed; returning SKIPPED_SOLVER_ABSENT.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            python = stable_baselines3_python(executable)
            if python is None:
                raise ValueError(
                    "Stable Baselines3 2.9.2 python disappeared after availability check"
                )
            execution = run_subprocess(
                [python, inputs.driver_script, inputs.input_record],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="stable_baselines3",
            )
            if execution.returncode != 0:
                raise ValueError(
                    f"Stable Baselines3 probe run failed with return code {execution.returncode}"
                )
            run_path = out / inputs.run_record
            values_path = out / inputs.values_file
            record = json.loads(run_path.read_bytes())
            if not isinstance(record, dict):
                raise ValueError("Stable Baselines3 run record is not a JSON object")
            assessment = assess_stable_baselines3_run(record, values_path)
            require_artifact(run_path, "Stable Baselines3 run record")
            require_artifact(values_path, "Stable Baselines3 values")
            require_artifact(execution.stdout_path, "Stable Baselines3 stdout")
            require_artifact(execution.stderr_path, "Stable Baselines3 stderr")
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            return SimulationResult(
                status="failed",
                solver="stable_baselines3",
                readiness_level=prepared.readiness_level,
                reason=f"Stable Baselines3 probe run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = assessment.all_gates_pass
        analytic = assessment.primary_analytic
        tolerance_pct = GATE_MAX_ABS_ERROR / abs(analytic) * 100.0 if analytic != 0 else 100.0
        comparison = target_comparison(assessment.primary_value, analytic, tolerance_pct, QUANTITY)
        quantities: dict[str, Any] = {
            "max_abs_error": assessment.max_abs_error,
            "primary_value": assessment.primary_value,
            "primary_analytic": analytic,
            "model_ok": assessment.model_ok,
            "version_ok": assessment.version_ok,
            "primary_comparison": comparison,
            "all_gates_pass": all_pass,
            "stable_baselines3_version": record["stable_baselines3_version"],
            "stable_baselines3_tag_commit": STABLE_BASELINES3_TAG_COMMIT,
        }
        artifacts.update(
            {
                "run": str(run_path),
                "values": str(values_path),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="stable_baselines3",
            readiness_level=4 if all_pass else 3,
            reason=(
                "Stable Baselines3 2.9.2 seeded PPO reaches the optimal-policy return from every start, with deterministic and save/load action agreement."
                if all_pass
                else "Stable Baselines3 2.9.2 probe executed; the version/model/analytic gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            # Withheld on a rejected run: a passing primary comparison
            # must not mint physics_verified when another gate failed.
            target_comparison=comparison if all_pass else None,
            warnings=(
                "One seeded PPO run on a tiny deterministic placement env only; not another algorithm, vectorized envs, or a layout-placement claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"Stable Baselines3 {record['stable_baselines3_version']}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> StableBaselines3RunAssessment:
        """Read a ``stable_baselines3_run.json`` and its values, judging the gates."""

        path = Path(output)
        directory = path if path.is_dir() else path.parent
        try:
            record = json.loads((directory / RUN_RECORD).read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"Stable Baselines3 run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("Stable Baselines3 run record is not a JSON object")
        return assess_stable_baselines3_run(record, directory / VALUES_FILE)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        quantities = result.extracted_quantities
        extracted = quantities.get("primary_value")
        target = analytic_values("probe")[PRIMARY_KEY]
        if _is_number(extracted) and math.isfinite(float(extracted)) and target != 0:
            error_pct: float | None = abs(float(extracted) - target) / abs(target) * 100.0
        else:
            error_pct = None
        return QuantityEvidence(
            quantity=QUANTITY,
            target_value=float(target),
            target_unit="dimensionless",
            extracted_value=float(extracted) if _is_number(extracted) else None,
            extracted_unit="dimensionless",
            analytical_value=float(target),
            analytical_model="optimal move-right policy on the declared deterministic placement dynamics: return 1-0.1*(2-start) from start -3, recomputed by exact stdlib simulation",
            error_percent=error_pct,
            tolerance_percent=GATE_MAX_ABS_ERROR / abs(target) * 100.0 if target else 100.0,
            status=status,
            solver=result.solver_version or "Stable Baselines3 2.9.2",
            command=" ".join(result.command) if result.command else None,
            input_files=[result.artifacts[k] for k in ("input", "driver") if k in result.artifacts],
            output_files=[
                result.artifacts[k]
                for k in ("run", "values", "stdout", "stderr")
                if k in result.artifacts
            ],
            parser="textlayout.solvers.stable_baselines3_adapter.StableBaselines3Adapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        The analytic gate is recomputed here from the extracted values;
        a supplied ``within_tolerance`` flag is never trusted alone, and
        the shared evidence contract must accept the claim.
        """

        if result.solver != "stable_baselines3" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        if result.solver_version != "Stable Baselines3 2.9.2":
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        primary = result.extracted_quantities.get("primary_value")
        max_error = result.extracted_quantities.get("max_abs_error")
        if not _is_number(primary) or not _is_number(max_error):
            return False
        if abs(float(primary) - analytic_values("probe")[PRIMARY_KEY]) > GATE_MAX_ABS_ERROR:
            return False
        if not math.isfinite(float(max_error)) or float(max_error) > GATE_MAX_ABS_ERROR:
            return False
        inner = result.extracted_quantities.get("primary_comparison")
        if not isinstance(inner, dict) or inner.get("within_tolerance") is not True:
            return False
        try:
            self._quantity_evidence(result, EvidenceStatus.PHYSICS_VERIFIED)
        except (EvidenceError, ValidationError):
            return False
        return True

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary."""

        if result.status == "skipped":
            status = EvidenceStatus.SKIPPED_SOLVER_ABSENT
        elif result.status == "prepared":
            status = EvidenceStatus.SIMULATION_INPUT_PREPARED
        elif result.status == "failed":
            status = EvidenceStatus.FAILED
        elif self.verify(result):
            status = EvidenceStatus.PHYSICS_VERIFIED
        elif result.status == "executed":
            status = EvidenceStatus.SIMULATION_INVALID
        else:
            status = EvidenceStatus.FAILED
        quantity_evidence = None
        if status is EvidenceStatus.PHYSICS_VERIFIED:
            quantity_evidence = self._quantity_evidence(result, status).model_dump(mode="json")
        return {
            "schema": EVIDENCE_SCHEMA,
            "quantity_evidence": quantity_evidence,
            "solver": "stable_baselines3",
            "required_stable_baselines3_version": STABLE_BASELINES3_VERSION,
            "source_pin": STABLE_BASELINES3_TAG_COMMIT,
            "source_main_commit": STABLE_BASELINES3_MAIN_COMMIT,
            "wheel_sha256": STABLE_BASELINES3_WHEEL_SHA256,
            "quantity": QUANTITY,
            "gates": {"max_abs_error": GATE_MAX_ABS_ERROR},
            "status": status.value,
            "parser": "textlayout.solvers.stable_baselines3_adapter.StableBaselines3Adapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "CONTROL_MIN_DIFFERENCE",
    "CONTROL_MODE",
    "CONTROL_RUN_RECORD",
    "CONTROL_VALUES_FILE",
    "DRIVER_SCRIPT",
    "EVIDENCE_SCHEMA",
    "EXPECTED_TRUTH",
    "GATE_MAX_ABS_ERROR",
    "HORIZON",
    "INPUT_RECORD",
    "INPUT_SCHEMA",
    "PRIMARY_KEY",
    "QUANTITY",
    "RUN_RECORD",
    "RUN_SCHEMA",
    "SEED",
    "STABLE_BASELINES3_ENV_VAR",
    "STABLE_BASELINES3_LICENSE",
    "STABLE_BASELINES3_MAIN_COMMIT",
    "STABLE_BASELINES3_SMOKE_LAUNCHER",
    "STABLE_BASELINES3_TAG",
    "STABLE_BASELINES3_TAG_COMMIT",
    "STABLE_BASELINES3_VERSION",
    "STABLE_BASELINES3_WHEEL",
    "STABLE_BASELINES3_WHEEL_SHA256",
    "STABLE_BASELINES3_WHEEL_SIZE_BYTES",
    "STABLE_BASELINES3_WHEEL_URL",
    "STARTS",
    "STEP_REWARD",
    "TARGET",
    "TARGET_REWARD",
    "TIMESTEPS",
    "VALUES_FILE",
    "VALUES_SCHEMA",
    "StableBaselines3Adapter",
    "StableBaselines3ControlAssessment",
    "StableBaselines3Input",
    "StableBaselines3RunAssessment",
    "StableBaselines3Values",
    "analytic_values",
    "assess_stable_baselines3_control_run",
    "assess_stable_baselines3_run",
    "default_input",
    "discover_stable_baselines3",
    "stable_baselines3_available",
    "stable_baselines3_python",
    "stable_baselines3_version",
    "read_stable_baselines3_values",
]
