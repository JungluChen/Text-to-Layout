"""JAX typed adapter: grad/jacfwd/vmap/jit vs analytic derivatives.

The upstream package is JAX (``jax-ml/jax``, Apache-2.0), pinned at
release 0.12.1 (tag ``jax-v0.12.1``, tag commit
``f89b64d60e936e8612f15d8d5dd0c0003d5007fb``, published 2026-11-18;
``main`` HEAD at review time
``907b63dcc5171b2d2c88ea857a337794878d137a``). The install pins the
PyPI wheel ``jax-0.12.1-py3-none-any.whl`` (3,660,228 bytes, sha256
``617d896256e0e3781f5e6b0e5bcdbe49b038d63f69d37dd8de1edf0f1c9f0573``)
with jaxlib 0.12.1 (cp312 manylinux x86_64), numpy 2.5.5, scipy
1.18.1, ml_dtypes 0.7.0 and opt_einsum 3.4.0 resolved by pip.
``requires_python`` is ``>=3.12``. JAX is Apache-2.0; no upstream
code is vendored, repository code never imports ``jax`` (only the
generated driver under the isolated venv python does), and it is
attributed in ``external_tools/registry.toml`` (and the generated
``THIRD_PARTY_NOTICES.md``) and
``docs/integrations/plugins/077-jax.json``.

The fixed probe is the scalar field
``f(x) = sum(a_i x_i^2) + b sin(c . x)`` with
``a=(1.5,0.75,2.25)``, ``b=0.6``, ``c=(0.4,-1.1,0.9)`` at
``x=(0.7,-1.2,2.0)``, plus the residual map
``r(x) = (x0^2-x1, sin(x1)+x2^2, x0 x2-1)``. With
``jax_enable_x64`` the driver runs the real upstream
``jax.value_and_grad``, ``jax.jacfwd``, ``jax.vmap`` (over the origin,
``(1,0,0)`` and ``x``) and ``jax.jit`` on CPU. Every retained value
is compared in this module against the closed-form derivatives
recomputed with the standard library only (gate 1e-12). The control
evaluates the identical program at ``x=(-0.4,0.9,1.1)``; it must
match its own analytic truth and differ from the probe.

Scope is exactly that: CPU float64 autodiff of one fixed analytic
field. No GPU/TPU, sharding, custom derivatives, ODE/PDE solve,
layout optimization, or full-toolkit claim."""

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

JAX_VERSION = "0.12.1"
JAX_TAG = "jax-v0.12.1"
JAX_TAG_COMMIT = "f89b64d60e936e8612f15d8d5dd0c0003d5007fb"
JAX_MAIN_COMMIT = "907b63dcc5171b2d2c88ea857a337794878d137a"
JAX_LICENSE = "Apache-2.0"
JAX_WHEEL = "jax-0.12.1-py3-none-any.whl"
JAX_WHEEL_SHA256 = "617d896256e0e3781f5e6b0e5bcdbe49b038d63f69d37dd8de1edf0f1c9f0573"
JAX_WHEEL_URL = (
    "https://files.pythonhosted.org/packages/63/90/"
    "6ff27c51857224b6dc89a5b4d5b61cb921ef7e7294e895df74f853d8daa4/"
    "jax-0.12.1-py3-none-any.whl"
)
JAX_WHEEL_SIZE_BYTES = 3660228
JAX_ENV_VAR = "TEXTLAYOUT_JAX"
JAX_SMOKE_LAUNCHER = "jax-smoke"

# --- fixed smoke case ---------------------------------------------------------
COEFFS_A: tuple[float, float, float] = (1.5, 0.75, 2.25)
COEFF_B = 0.6
COEFFS_C: tuple[float, float, float] = (0.4, -1.1, 0.9)
POINT: tuple[float, float, float] = (0.7, -1.2, 2.0)
CONTROL_POINT: tuple[float, float, float] = (-0.4, 0.9, 1.1)
GATE_MAX_ABS_ERROR = 1e-12
CONTROL_MIN_DIFFERENCE = 1e-3

EXPECTED_TRUTH: dict[str, Any] = {
    "coeffs_a": list(COEFFS_A),
    "coeff_b": COEFF_B,
    "coeffs_c": list(COEFFS_C),
    "point": list(POINT),
    "control_point": list(CONTROL_POINT),
}

RUN_SCHEMA = "textlayout.jax-run.v1"
VALUES_SCHEMA = "textlayout.jax-values.v1"
INPUT_SCHEMA = "textlayout.jax-input.v1"
EVIDENCE_SCHEMA = "textlayout.jax-adapter-evidence.v1"
DRIVER_SCRIPT = "run_jax_probe.py"
INPUT_RECORD = "jax_smoke_input.json"
RUN_RECORD = "jax_run.json"
VALUES_FILE = "jax_values.json"
CONTROL_RUN_RECORD = "jax_control_run.json"
CONTROL_VALUES_FILE = "jax_control_values.json"
CONTROL_MODE = "control-shifted-point"
PRIMARY_KEY = "value"
QUANTITY = "JAX f(x) for the fixed analytic field vs closed form"


def _driver_source() -> str:
    """Self-contained driver run under the isolated venv python.

    It imports no repository code: it reads the input record, runs the
    real upstream JAX 0.12.1 probe (``probe`` mode) or the
    ``control-shifted-point`` control, and writes the retained values plus
    the run record with the values file's SHA-256.
    """

    return '\nimport hashlib\nimport json\nimport os\nimport sys\nimport time\n\nCONTROL_MODE = "control-shifted-point"\nVALUES_SCHEMA = "textlayout.jax-values.v1"\nRUN_SCHEMA = "textlayout.jax-run.v1"\nENGINE = "JAX value_and_grad/jacfwd/vmap/jit of a fixed analytic field (CPU, float64)"\nVERSION_FIELD = "jax_version"\nPRIMARY_KEY = "value"\n\n\ndef compute_values(inputs, mode):\n    import jax\n    import jax.numpy as jnp\n\n    jax.config.update("jax_enable_x64", True)\n    jax.config.update("jax_platform_name", "cpu")\n    if jax.default_backend() != "cpu":\n        raise RuntimeError(f"JAX probe requires CPU backend, got {jax.default_backend()}")\n    truth = inputs["truth"]\n    a = jnp.array(truth["coeffs_a"], dtype=jnp.float64)\n    c = jnp.array(truth["coeffs_c"], dtype=jnp.float64)\n    b = float(truth["coeff_b"])\n    point = truth["point"] if mode == "probe" else truth["control_point"]\n    x = jnp.array(point, dtype=jnp.float64)\n\n    def field(v):\n        return jnp.sum(a * v**2) + b * jnp.sin(jnp.dot(c, v))\n\n    def residuals(v):\n        return jnp.array([v[0] ** 2 - v[1], jnp.sin(v[1]) + v[2] ** 2, v[0] * v[2] - 1.0])\n\n    value, grad = jax.value_and_grad(field)(x)\n    jac = jax.jacfwd(residuals)(x)\n    batch = jnp.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], point], dtype=jnp.float64)\n    vmapped = jax.vmap(field)(batch)\n    jitted = jax.jit(field)(x)\n    values = {"value": float(value), "jit_value": float(jitted)}\n    for i in range(3):\n        values[f"grad{i}"] = float(grad[i])\n    for i in range(3):\n        for j in range(3):\n            values[f"jac{i}{j}"] = float(jac[i, j])\n    for i in range(3):\n        values[f"vmap{i}"] = float(vmapped[i])\n    return values, jax.__version__\n\n\ndef main() -> int:\n    started = time.perf_counter()\n    input_path = sys.argv[1]\n    mode = sys.argv[2] if len(sys.argv) > 2 else "probe"\n    if mode not in ("probe", CONTROL_MODE):\n        raise ValueError(f"unknown driver mode: {mode!r}")\n    with open(input_path, encoding="utf-8") as handle:\n        inputs = json.load(handle)\n    values, version = compute_values(inputs, mode)\n    values_name = inputs["values_file"] if mode == "probe" else inputs["control_values_file"]\n    payload = {\n        "schema": VALUES_SCHEMA,\n        "mode": mode,\n        "values": values,\n    }\n    with open(values_name, "w", encoding="utf-8") as handle:\n        json.dump(payload, handle, indent=2)\n        handle.write("\\n")\n    digest = hashlib.sha256()\n    with open(values_name, "rb") as handle:\n        for chunk in iter(lambda: handle.read(65536), b""):\n            digest.update(chunk)\n    record = {\n        "schema": RUN_SCHEMA,\n        "mode": mode,\n        "engine": ENGINE,\n        VERSION_FIELD: version,\n        "truth": inputs["truth"],\n        "values": {\n            "file": values_name,\n            "bytes": os.path.getsize(values_name),\n            "sha256": digest.hexdigest(),\n        },\n        "results": {\n            "return_code": 0,\n            "solver_success": True,\n            "runtime_seconds": time.perf_counter() - started,\n        },\n        "gates": {"max_abs_error": float(inputs["gate_max_abs_error"])},\n    }\n    record_name = inputs["run_record"] if mode == "probe" else inputs["control_run_record"]\n    with open(record_name, "w", encoding="utf-8") as handle:\n        json.dump(record, handle, indent=2)\n        handle.write("\\n")\n    print(f"{ENGINE}: mode={mode} primary={values[PRIMARY_KEY]!r}")\n    return 0\n\n\nif __name__ == "__main__":\n    raise SystemExit(main())\n'


@dataclass(frozen=True, slots=True)
class JaxValues:
    """One retained values record."""

    mode: str
    values: dict[str, float]


class JaxInput(BaseModel):
    """Fixed autodiff probe inputs, written by ``prepare()``."""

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
    def _model_consistent(self) -> "JaxInput":
        if self.truth != EXPECTED_TRUTH:
            raise ValueError("truth must be the predeclared fixed JAX case")
        if self.gate_max_abs_error != GATE_MAX_ABS_ERROR:
            raise ValueError("gate_max_abs_error must be the predeclared 1e-12")
        return self


def default_input() -> JaxInput:
    """The predeclared fixed smoke case."""

    return JaxInput()


def _field(point: tuple[float, float, float]) -> float:
    phase = sum(c * x for c, x in zip(COEFFS_C, point, strict=True))
    return sum(a * x * x for a, x in zip(COEFFS_A, point, strict=True)) + COEFF_B * math.sin(phase)


def analytic_values(mode: str) -> dict[str, float]:
    """Closed-form values for ``probe``/control, stdlib only.

    ``f(x)=sum(a_i x_i^2)+b sin(c.x)`` so
    ``df/dx_i = 2 a_i x_i + b cos(c.x) c_i``; the residual Jacobian of
    ``r=(x0^2-x1, sin(x1)+x2^2, x0 x2-1)`` is
    ``[[2x0,-1,0],[0,cos(x1),2x2],[x2,0,x0]]``.
    """

    if mode == "probe":
        point = POINT
    elif mode == CONTROL_MODE:
        point = CONTROL_POINT
    else:
        raise ValueError(f"unknown JAX analytic mode: {mode!r}")
    phase = sum(c * x for c, x in zip(COEFFS_C, point, strict=True))
    values: dict[str, float] = {"value": _field(point), "jit_value": _field(point)}
    for i, (a, c, x) in enumerate(zip(COEFFS_A, COEFFS_C, point, strict=True)):
        values[f"grad{i}"] = 2.0 * a * x + COEFF_B * math.cos(phase) * c
    jac = (
        (2.0 * point[0], -1.0, 0.0),
        (0.0, math.cos(point[1]), 2.0 * point[2]),
        (point[2], 0.0, point[0]),
    )
    for i, row in enumerate(jac):
        for j, entry in enumerate(row):
            values[f"jac{i}{j}"] = entry
    for i, batch_point in enumerate(((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), point)):
        values[f"vmap{i}"] = _field(batch_point)
    return values


def _is_number(value: Any) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _values_from_json(data: Any, path: Path) -> JaxValues:
    """Parse and validate one retained values file (exact schema/keys)."""

    if not isinstance(data, dict) or set(data) != {"schema", "mode", "values"}:
        raise ValueError(f"JAX values file has the wrong shape: {path}")
    if data.get("schema") != VALUES_SCHEMA:
        raise ValueError(f"JAX values file has the wrong schema: {path}")
    mode = data.get("mode")
    if mode not in ("probe", CONTROL_MODE):
        raise ValueError(f"JAX values file has an unknown mode: {path}")
    raw = data.get("values")
    if not isinstance(raw, dict):
        raise ValueError(f"JAX values file has non-object values: {path}")
    expected = analytic_values(str(mode))
    if set(raw) != set(expected):
        raise ValueError(f"JAX values file has the wrong value keys: {path}")
    values: dict[str, float] = {}
    for name, value in raw.items():
        if not _is_number(value) or not math.isfinite(float(value)):
            raise ValueError(f"JAX values file has a bad value {name}: {path}")
        values[str(name)] = float(value)
    return JaxValues(mode=str(mode), values=values)


def read_jax_values(path: str | Path) -> JaxValues:
    """Read one retained values file, validating it."""

    try:
        data = json.loads(Path(path).read_bytes())
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"JAX values file is missing or invalid: {exc}") from exc
    return _values_from_json(data, Path(path))


class JaxRunAssessment(BaseModel):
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


class JaxControlAssessment(BaseModel):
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
        version = str(run["jax_version"])
        truth = run["truth"]
        results = run["results"]
        return_code = results["return_code"]
        solver_success = results["solver_success"]
        runtime = float(results["runtime_seconds"])
        sha_record = run["values"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"JAX run record is missing required fields: {exc}") from exc
    if not isinstance(return_code, int) or isinstance(return_code, bool):
        raise ValueError("JAX run record return_code is not an int")
    if not isinstance(solver_success, bool):
        raise ValueError("JAX run record solver_success is not a bool")
    if not math.isfinite(runtime) or runtime < 0.0:
        raise ValueError("JAX run record runtime is not finite/non-negative")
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
    return schema, return_code, solver_success, version == JAX_VERSION, model_ok, runtime


def assess_jax_run(run: dict[str, Any], values_path: str | Path) -> JaxRunAssessment:
    """Validate a probe run against the independently recomputed analytic
    values, never trusting the record's own flags."""

    path = Path(values_path)
    schema, return_code, solver_success, version_ok, model_ok, runtime = _record_fields(
        run, path, "probe"
    )
    record = read_jax_values(path)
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
    return JaxRunAssessment(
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


def assess_jax_control_run(
    run: dict[str, Any],
    control_values_path: str | Path,
    probe_values_path: str | Path,
) -> JaxControlAssessment:
    """Validate the control run: its values must match the control
    analytic truth and differ from the probe, and the run itself must
    have succeeded -- a failed run cannot satisfy the control gate."""

    path = Path(control_values_path)
    schema, return_code, solver_success, version_ok, model_ok, _runtime = _record_fields(
        run, path, CONTROL_MODE
    )
    control = read_jax_values(path)
    probe = read_jax_values(probe_values_path)
    analytic = analytic_values(CONTROL_MODE)
    error = max(abs(control.values[k] - analytic[k]) for k in analytic)
    difference = max(abs(control.values[k] - probe.values[k]) for k in analytic)
    matches = model_ok and control.mode == CONTROL_MODE and error <= GATE_MAX_ABS_ERROR
    differs = difference >= CONTROL_MIN_DIFFERENCE
    return JaxControlAssessment(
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
    """Prefix of a ``jax-smoke`` launcher (``<prefix>/bin/jax-smoke``)."""

    try:
        resolved = launcher.resolve(strict=False)
    except (OSError, RuntimeError):
        return None
    if resolved.name != JAX_SMOKE_LAUNCHER or resolved.parent.name != "bin":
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
        if resolved.name == JAX_SMOKE_LAUNCHER:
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


def _locate_jax(explicit: str | None = None) -> Path | None:
    """Locate the isolated JAX prefix without executing a workload."""

    for value in (explicit, os.environ.get(JAX_ENV_VAR) if explicit is None else None):
        prefix = _locate_prefix_from_value(value)
        if prefix is not None:
            return prefix
        if value:
            return None
    resolved = shutil.which(JAX_SMOKE_LAUNCHER)
    if resolved:
        prefix = _prefix_from_launcher(Path(resolved))
        if prefix is not None:
            return prefix
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for candidate in sorted(root.glob(f"bin/{JAX_SMOKE_LAUNCHER}")):
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    prefix = _prefix_from_launcher(candidate)
                    if prefix is not None:
                        return prefix
            except OSError:
                continue
    return None


def discover_jax(explicit: str | None = None) -> str | None:
    """Return the discovered isolated JAX install prefix, or None."""

    try:
        prefix = _locate_jax(explicit)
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


def _current_interpreter_has_jax() -> bool:
    """True when ``jax`` is importable here (find_spec never executes it)."""

    return importlib.util.find_spec("jax") is not None


def jax_python(explicit: str | None = None) -> str | None:
    """Venv python that can run the upstream probe, or None."""

    prefix = _locate_jax(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return str(python)
    if _current_interpreter_has_jax():
        return sys.executable
    return None


def jax_version(explicit: str | None = None) -> str | None:
    """Version of the discovered JAX install, or None."""

    prefix = _locate_jax(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return _venv_package_version(python, "jax")
    if _current_interpreter_has_jax():
        try:
            import importlib.metadata

            return importlib.metadata.version("jax")
        except Exception:
            return None
    return None


def jax_available(explicit: str | None = None) -> bool:
    """True only when the pinned JAX 0.12.1 install is discoverable."""

    if jax_python(explicit) is None:
        return False
    return jax_version(explicit) == JAX_VERSION


# --- adapter -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class JaxAdapter:
    """Fixed-probe JAX adapter satisfying ``SolverAdapter``."""

    name: str = "jax"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_jax(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return jax_available(explicit)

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
                solver="jax",
                readiness_level=0,
                reason=f"JAX probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="jax",
                readiness_level=0,
                reason=f"JAX probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        return SimulationResult(
            status="prepared",
            solver="jax",
            readiness_level=2,
            reason="JAX probe inputs prepared; no solve run.",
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
        """Run the pinned upstream JAX probe and read back its values."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="jax",
                readiness_level=prepared.readiness_level,
                reason="Prepared JAX run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = JaxInput.model_validate_json(Path(artifacts["input"]).read_bytes())
            if inputs != default_input():
                raise ValueError("prepared input is not the predeclared fixed case")
            driver_path = Path(artifacts["driver"])
            if driver_path.read_text(encoding="utf-8") != _driver_source():
                raise ValueError("prepared driver does not match the adapter driver")
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="jax",
                readiness_level=prepared.readiness_level,
                reason=f"JAX probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="jax",
                readiness_level=prepared.readiness_level,
                reason="JAX 0.12.1 is not installed; returning SKIPPED_SOLVER_ABSENT.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            python = jax_python(executable)
            if python is None:
                raise ValueError("JAX 0.12.1 python disappeared after availability check")
            execution = run_subprocess(
                [python, inputs.driver_script, inputs.input_record],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="jax",
            )
            if execution.returncode != 0:
                raise ValueError(f"JAX probe run failed with return code {execution.returncode}")
            run_path = out / inputs.run_record
            values_path = out / inputs.values_file
            record = json.loads(run_path.read_bytes())
            if not isinstance(record, dict):
                raise ValueError("JAX run record is not a JSON object")
            assessment = assess_jax_run(record, values_path)
            require_artifact(run_path, "JAX run record")
            require_artifact(values_path, "JAX values")
            require_artifact(execution.stdout_path, "JAX stdout")
            require_artifact(execution.stderr_path, "JAX stderr")
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            return SimulationResult(
                status="failed",
                solver="jax",
                readiness_level=prepared.readiness_level,
                reason=f"JAX probe run failed: {type(exc).__name__}: {exc}",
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
            "jax_version": record["jax_version"],
            "jax_tag_commit": JAX_TAG_COMMIT,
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
            solver="jax",
            readiness_level=4 if all_pass else 3,
            reason=(
                "JAX 0.12.1 value_and_grad/jacfwd/vmap/jit reproduce the closed-form field and derivatives within the gate."
                if all_pass
                else "JAX 0.12.1 probe executed; the version/model/analytic gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            # Withheld on a rejected run: a passing primary comparison
            # must not mint physics_verified when another gate failed.
            target_comparison=comparison if all_pass else None,
            warnings=(
                "Fixed CPU float64 autodiff probe only; not a GPU/TPU, sharding, layout-optimization, or full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"JAX {record['jax_version']}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> JaxRunAssessment:
        """Read a ``jax_run.json`` and its values, judging the gates."""

        path = Path(output)
        directory = path if path.is_dir() else path.parent
        try:
            record = json.loads((directory / RUN_RECORD).read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"JAX run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("JAX run record is not a JSON object")
        return assess_jax_run(record, directory / VALUES_FILE)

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
            analytical_model="f(x)=sum(a_i x_i^2)+b sin(c.x) with a=(1.5,0.75,2.25), b=0.6, c=(0.4,-1.1,0.9) at x=(0.7,-1.2,2.0), recomputed with stdlib math",
            error_percent=error_pct,
            tolerance_percent=GATE_MAX_ABS_ERROR / abs(target) * 100.0 if target else 100.0,
            status=status,
            solver=result.solver_version or "JAX 0.12.1",
            command=" ".join(result.command) if result.command else None,
            input_files=[result.artifacts[k] for k in ("input", "driver") if k in result.artifacts],
            output_files=[
                result.artifacts[k]
                for k in ("run", "values", "stdout", "stderr")
                if k in result.artifacts
            ],
            parser="textlayout.solvers.jax_adapter.JaxAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        The analytic gate is recomputed here from the extracted values;
        a supplied ``within_tolerance`` flag is never trusted alone, and
        the shared evidence contract must accept the claim.
        """

        if result.solver != "jax" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        if result.solver_version != "JAX 0.12.1":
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
            "solver": "jax",
            "required_jax_version": JAX_VERSION,
            "source_pin": JAX_TAG_COMMIT,
            "source_main_commit": JAX_MAIN_COMMIT,
            "wheel_sha256": JAX_WHEEL_SHA256,
            "quantity": QUANTITY,
            "gates": {"max_abs_error": GATE_MAX_ABS_ERROR},
            "status": status.value,
            "parser": "textlayout.solvers.jax_adapter.JaxAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "COEFFS_A",
    "COEFFS_C",
    "COEFF_B",
    "CONTROL_MIN_DIFFERENCE",
    "CONTROL_MODE",
    "CONTROL_POINT",
    "CONTROL_RUN_RECORD",
    "CONTROL_VALUES_FILE",
    "DRIVER_SCRIPT",
    "EVIDENCE_SCHEMA",
    "EXPECTED_TRUTH",
    "GATE_MAX_ABS_ERROR",
    "INPUT_RECORD",
    "INPUT_SCHEMA",
    "JAX_ENV_VAR",
    "JAX_LICENSE",
    "JAX_MAIN_COMMIT",
    "JAX_SMOKE_LAUNCHER",
    "JAX_TAG",
    "JAX_TAG_COMMIT",
    "JAX_VERSION",
    "JAX_WHEEL",
    "JAX_WHEEL_SHA256",
    "JAX_WHEEL_SIZE_BYTES",
    "JAX_WHEEL_URL",
    "POINT",
    "PRIMARY_KEY",
    "QUANTITY",
    "RUN_RECORD",
    "RUN_SCHEMA",
    "VALUES_FILE",
    "VALUES_SCHEMA",
    "JaxAdapter",
    "JaxControlAssessment",
    "JaxInput",
    "JaxRunAssessment",
    "JaxValues",
    "analytic_values",
    "assess_jax_control_run",
    "assess_jax_run",
    "default_input",
    "discover_jax",
    "jax_available",
    "jax_python",
    "jax_version",
    "read_jax_values",
]
