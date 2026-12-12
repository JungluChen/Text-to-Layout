"""BoTorch typed adapter: GP posterior + EI vs closed-form GP regression.

The upstream package is BoTorch (``meta-pytorch/botorch``, MIT),
pinned at release 0.18.1 (tag ``v0.18.1``, tag commit
``cd0249c60b2a81af0d91b5e7d462ef6f574fceec``, published 2026-06-08;
``main`` HEAD at review time
``4e860b7adf9ec60a4a996b6c045c60b5379872f1``). The install pins the
PyPI wheel ``botorch-0.18.1-py3-none-any.whl`` (5,960,420 bytes,
sha256 ``fa1cd4483fbc21087dcc40088b6031661e46ce5fe9d0b47a56ebcd578c260f33``)
on CPU-only torch 2.15.0+cpu with gpytorch 1.15.2. BoTorch is MIT;
no upstream code is vendored, repository code never imports
``botorch`` (only the generated driver under the isolated venv
python does), and it is attributed in ``external_tools/registry.toml``
(and the generated ``THIRD_PARTY_NOTICES.md``) and
``docs/integrations/plugins/075-botorch.json``.

The fixed probe is Bayesian-optimization surrogate evaluation for an
expensive scalar objective ``y = sin(2 pi x)`` sampled at
``x = (0, 0.2, 0.4, 0.6, 0.8)``. A ``SingleTaskGP`` with fixed
hyperparameters (constant mean 0.1, RBF lengthscale 0.35, outputscale
1.3, Gaussian noise 1e-4, no input/outcome transforms, float64) is
evaluated through the real upstream ``model.posterior`` and
``ExpectedImprovement`` acquisition at ``x = (0.1, 0.3, 0.5, 0.7,
0.9)`` with ``best_f`` the best sampled value. Every retained
posterior mean/variance and EI value is compared in this module
against the closed-form GP regression equations recomputed with the
standard library only (gate 1e-9). Hyperparameters are fixed, not
fitted, so the closed form is exact; marginal-likelihood fitting is
remaining scope. The control shifts every training target by +0.5;
it must match its own analytic truth and differ from the probe.

Scope is exactly that: one fixed-hyperparameter 1-D GP posterior + EI
evaluation. No hyperparameter fitting, batch/multi-objective/
constrained acquisition, acquisition optimization, or full-toolkit
claim."""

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

BOTORCH_VERSION = "0.18.1"
BOTORCH_TAG = "v0.18.1"
BOTORCH_TAG_COMMIT = "cd0249c60b2a81af0d91b5e7d462ef6f574fceec"
BOTORCH_MAIN_COMMIT = "4e860b7adf9ec60a4a996b6c045c60b5379872f1"
BOTORCH_LICENSE = "MIT"
BOTORCH_WHEEL = "botorch-0.18.1-py3-none-any.whl"
BOTORCH_WHEEL_SHA256 = "fa1cd4483fbc21087dcc40088b6031661e46ce5fe9d0b47a56ebcd578c260f33"
BOTORCH_WHEEL_URL = (
    "https://files.pythonhosted.org/packages/c1/50/"
    "aaffc306e9f609596a50a3220832058ccee6023436ba6eceb750c3ebc45a/"
    "botorch-0.18.1-py3-none-any.whl"
)
BOTORCH_WHEEL_SIZE_BYTES = 5960420
BOTORCH_ENV_VAR = "TEXTLAYOUT_BOTORCH"
BOTORCH_SMOKE_LAUNCHER = "botorch-smoke"

# --- fixed smoke case ---------------------------------------------------------
TRAIN_X: tuple[float, ...] = (0.0, 0.2, 0.4, 0.6, 0.8)
TEST_X: tuple[float, ...] = (0.1, 0.3, 0.5, 0.7, 0.9)
MEAN_CONSTANT = 0.1
LENGTHSCALE = 0.35
OUTPUTSCALE = 1.3
NOISE = 1e-4
CONTROL_OFFSET = 0.5
GATE_MAX_ABS_ERROR = 1e-9
CONTROL_MIN_DIFFERENCE = 1e-3

EXPECTED_TRUTH: dict[str, Any] = {
    "train_x": list(TRAIN_X),
    "test_x": list(TEST_X),
    "mean_constant": MEAN_CONSTANT,
    "lengthscale": LENGTHSCALE,
    "outputscale": OUTPUTSCALE,
    "noise": NOISE,
    "control_offset": CONTROL_OFFSET,
}

RUN_SCHEMA = "textlayout.botorch-run.v1"
VALUES_SCHEMA = "textlayout.botorch-values.v1"
INPUT_SCHEMA = "textlayout.botorch-input.v1"
EVIDENCE_SCHEMA = "textlayout.botorch-adapter-evidence.v1"
DRIVER_SCRIPT = "run_botorch_probe.py"
INPUT_RECORD = "botorch_smoke_input.json"
RUN_RECORD = "botorch_run.json"
VALUES_FILE = "botorch_values.json"
CONTROL_RUN_RECORD = "botorch_control_run.json"
CONTROL_VALUES_FILE = "botorch_control_values.json"
CONTROL_MODE = "control-offset-targets"
PRIMARY_KEY = "mean1"
QUANTITY = "BoTorch GP posterior mean at x=0.3 vs closed-form GP regression"


def _driver_source() -> str:
    """Self-contained driver run under the isolated venv python.

    It imports no repository code: it reads the input record, runs the
    real upstream BoTorch 0.18.1 probe (``probe`` mode) or the
    ``control-offset-targets`` control, and writes the retained values plus
    the run record with the values file's SHA-256.
    """

    return '\nimport hashlib\nimport json\nimport os\nimport sys\nimport time\n\nCONTROL_MODE = "control-offset-targets"\nVALUES_SCHEMA = "textlayout.botorch-values.v1"\nRUN_SCHEMA = "textlayout.botorch-run.v1"\nENGINE = "BoTorch SingleTaskGP posterior + ExpectedImprovement (fixed hypers, CPU float64)"\nVERSION_FIELD = "botorch_version"\nPRIMARY_KEY = "mean1"\n\n\ndef compute_values(inputs, mode):\n    import math\n\n    import torch\n    from botorch.acquisition import ExpectedImprovement\n    from botorch.models import SingleTaskGP\n    from gpytorch.kernels import RBFKernel, ScaleKernel\n    from gpytorch.likelihoods import GaussianLikelihood\n    from gpytorch.means import ConstantMean\n\n    import botorch\n\n    torch.set_default_dtype(torch.float64)\n    truth = inputs["truth"]\n    offset = 0.0 if mode == "probe" else float(truth["control_offset"])\n    train_x = torch.tensor([[x] for x in truth["train_x"]], dtype=torch.float64)\n    train_y = torch.tensor(\n        [[math.sin(2.0 * math.pi * x) + offset] for x in truth["train_x"]],\n        dtype=torch.float64,\n    )\n    likelihood = GaussianLikelihood(noise_constraint=None)\n    likelihood.noise = torch.tensor(float(truth["noise"]), dtype=torch.float64)\n    covar = ScaleKernel(RBFKernel(lengthscale_constraint=None))\n    covar.outputscale = torch.tensor(float(truth["outputscale"]), dtype=torch.float64)\n    covar.base_kernel.lengthscale = torch.tensor(\n        float(truth["lengthscale"]), dtype=torch.float64\n    )\n    mean_module = ConstantMean()\n    mean_module.constant = torch.tensor(float(truth["mean_constant"]), dtype=torch.float64)\n    model = SingleTaskGP(\n        train_x,\n        train_y,\n        likelihood=likelihood,\n        covar_module=covar,\n        mean_module=mean_module,\n        input_transform=None,\n        outcome_transform=None,\n    )\n    model.eval()\n    test_x = torch.tensor([[x] for x in truth["test_x"]], dtype=torch.float64)\n    best_f = float(train_y.max())\n    with torch.no_grad():\n        posterior = model.posterior(test_x)\n        means = posterior.mean.squeeze(-1).tolist()\n        variances = posterior.variance.squeeze(-1).tolist()\n        ei = ExpectedImprovement(model, best_f=best_f)(test_x.unsqueeze(1)).tolist()\n    values = {"best_f": best_f}\n    for i in range(len(truth["test_x"])):\n        values[f"mean{i}"] = float(means[i])\n        values[f"var{i}"] = float(variances[i])\n        values[f"ei{i}"] = float(ei[i])\n    return values, botorch.__version__\n\n\ndef main() -> int:\n    started = time.perf_counter()\n    input_path = sys.argv[1]\n    mode = sys.argv[2] if len(sys.argv) > 2 else "probe"\n    if mode not in ("probe", CONTROL_MODE):\n        raise ValueError(f"unknown driver mode: {mode!r}")\n    with open(input_path, encoding="utf-8") as handle:\n        inputs = json.load(handle)\n    values, version = compute_values(inputs, mode)\n    values_name = inputs["values_file"] if mode == "probe" else inputs["control_values_file"]\n    payload = {\n        "schema": VALUES_SCHEMA,\n        "mode": mode,\n        "values": values,\n    }\n    with open(values_name, "w", encoding="utf-8") as handle:\n        json.dump(payload, handle, indent=2)\n        handle.write("\\n")\n    digest = hashlib.sha256()\n    with open(values_name, "rb") as handle:\n        for chunk in iter(lambda: handle.read(65536), b""):\n            digest.update(chunk)\n    record = {\n        "schema": RUN_SCHEMA,\n        "mode": mode,\n        "engine": ENGINE,\n        VERSION_FIELD: version,\n        "truth": inputs["truth"],\n        "values": {\n            "file": values_name,\n            "bytes": os.path.getsize(values_name),\n            "sha256": digest.hexdigest(),\n        },\n        "results": {\n            "return_code": 0,\n            "solver_success": True,\n            "runtime_seconds": time.perf_counter() - started,\n        },\n        "gates": {"max_abs_error": float(inputs["gate_max_abs_error"])},\n    }\n    record_name = inputs["run_record"] if mode == "probe" else inputs["control_run_record"]\n    with open(record_name, "w", encoding="utf-8") as handle:\n        json.dump(record, handle, indent=2)\n        handle.write("\\n")\n    print(f"{ENGINE}: mode={mode} primary={values[PRIMARY_KEY]!r}")\n    return 0\n\n\nif __name__ == "__main__":\n    raise SystemExit(main())\n'


@dataclass(frozen=True, slots=True)
class BotorchValues:
    """One retained values record."""

    mode: str
    values: dict[str, float]


class BotorchInput(BaseModel):
    """Fixed GP probe inputs, written by ``prepare()``."""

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
    def _model_consistent(self) -> "BotorchInput":
        if self.truth != EXPECTED_TRUTH:
            raise ValueError("truth must be the predeclared fixed BoTorch case")
        if self.gate_max_abs_error != GATE_MAX_ABS_ERROR:
            raise ValueError("gate_max_abs_error must be the predeclared 1e-9")
        return self


def default_input() -> BotorchInput:
    """The predeclared fixed smoke case."""

    return BotorchInput()


def _kernel(a: float, b: float) -> float:
    return OUTPUTSCALE * math.exp(-0.5 * ((a - b) / LENGTHSCALE) ** 2)


def _solve(matrix: list[list[float]], rhs: list[float]) -> list[float]:
    """Gaussian elimination with partial pivoting (stdlib only)."""

    n = len(rhs)
    rows = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(rows[r][col]))
        rows[col], rows[pivot] = rows[pivot], rows[col]
        for r in range(n):
            if r != col:
                factor = rows[r][col] / rows[col][col]
                for c in range(col, n + 1):
                    rows[r][c] -= factor * rows[col][c]
    return [rows[i][n] / rows[i][i] for i in range(n)]


def analytic_values(mode: str) -> dict[str, float]:
    """Closed-form GP posterior mean/variance + EI, stdlib only.

    With ``K`` the RBF Gram matrix, ``alpha = (K + noise I)^-1 (y-m)``:
    ``mu(x) = m + k(x)^T alpha``,
    ``var(x) = k(x,x) - k(x)^T (K + noise I)^-1 k(x)``, and
    ``EI = (mu-best) Phi(u) + sigma phi(u)``, ``u=(mu-best)/sigma``.
    """

    if mode == "probe":
        offset = 0.0
    elif mode == CONTROL_MODE:
        offset = CONTROL_OFFSET
    else:
        raise ValueError(f"unknown BoTorch analytic mode: {mode!r}")
    targets = [math.sin(2.0 * math.pi * x) + offset for x in TRAIN_X]
    gram = [[_kernel(a, b) + (NOISE if a == b else 0.0) for b in TRAIN_X] for a in TRAIN_X]
    alpha = _solve(gram, [y - MEAN_CONSTANT for y in targets])
    best_f = max(targets)
    values: dict[str, float] = {"best_f": best_f}
    for i, x in enumerate(TEST_X):
        k = [_kernel(x, t) for t in TRAIN_X]
        mu = MEAN_CONSTANT + sum(ki * ai for ki, ai in zip(k, alpha, strict=True))
        solved = _solve(gram, k)
        var = OUTPUTSCALE - sum(ki * si for ki, si in zip(k, solved, strict=True))
        sigma = math.sqrt(max(var, 0.0))
        if sigma > 0.0:
            u = (mu - best_f) / sigma
            ei = (mu - best_f) * 0.5 * (1.0 + math.erf(u / math.sqrt(2.0))) + (
                sigma * math.exp(-0.5 * u * u) / math.sqrt(2.0 * math.pi)
            )
        else:
            ei = max(mu - best_f, 0.0)
        values[f"mean{i}"] = mu
        values[f"var{i}"] = var
        values[f"ei{i}"] = ei
    return values


def _is_number(value: Any) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _values_from_json(data: Any, path: Path) -> BotorchValues:
    """Parse and validate one retained values file (exact schema/keys)."""

    if not isinstance(data, dict) or set(data) != {"schema", "mode", "values"}:
        raise ValueError(f"BoTorch values file has the wrong shape: {path}")
    if data.get("schema") != VALUES_SCHEMA:
        raise ValueError(f"BoTorch values file has the wrong schema: {path}")
    mode = data.get("mode")
    if mode not in ("probe", CONTROL_MODE):
        raise ValueError(f"BoTorch values file has an unknown mode: {path}")
    raw = data.get("values")
    if not isinstance(raw, dict):
        raise ValueError(f"BoTorch values file has non-object values: {path}")
    expected = analytic_values(str(mode))
    if set(raw) != set(expected):
        raise ValueError(f"BoTorch values file has the wrong value keys: {path}")
    values: dict[str, float] = {}
    for name, value in raw.items():
        if not _is_number(value) or not math.isfinite(float(value)):
            raise ValueError(f"BoTorch values file has a bad value {name}: {path}")
        values[str(name)] = float(value)
    return BotorchValues(mode=str(mode), values=values)


def read_botorch_values(path: str | Path) -> BotorchValues:
    """Read one retained values file, validating it."""

    try:
        data = json.loads(Path(path).read_bytes())
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"BoTorch values file is missing or invalid: {exc}") from exc
    return _values_from_json(data, Path(path))


class BotorchRunAssessment(BaseModel):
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


class BotorchControlAssessment(BaseModel):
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
        version = str(run["botorch_version"])
        truth = run["truth"]
        results = run["results"]
        return_code = results["return_code"]
        solver_success = results["solver_success"]
        runtime = float(results["runtime_seconds"])
        sha_record = run["values"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"BoTorch run record is missing required fields: {exc}") from exc
    if not isinstance(return_code, int) or isinstance(return_code, bool):
        raise ValueError("BoTorch run record return_code is not an int")
    if not isinstance(solver_success, bool):
        raise ValueError("BoTorch run record solver_success is not a bool")
    if not math.isfinite(runtime) or runtime < 0.0:
        raise ValueError("BoTorch run record runtime is not finite/non-negative")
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
    return schema, return_code, solver_success, version == BOTORCH_VERSION, model_ok, runtime


def assess_botorch_run(run: dict[str, Any], values_path: str | Path) -> BotorchRunAssessment:
    """Validate a probe run against the independently recomputed analytic
    values, never trusting the record's own flags."""

    path = Path(values_path)
    schema, return_code, solver_success, version_ok, model_ok, runtime = _record_fields(
        run, path, "probe"
    )
    record = read_botorch_values(path)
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
    return BotorchRunAssessment(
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


def assess_botorch_control_run(
    run: dict[str, Any],
    control_values_path: str | Path,
    probe_values_path: str | Path,
) -> BotorchControlAssessment:
    """Validate the control run: its values must match the control
    analytic truth and differ from the probe, and the run itself must
    have succeeded -- a failed run cannot satisfy the control gate."""

    path = Path(control_values_path)
    schema, return_code, solver_success, version_ok, model_ok, _runtime = _record_fields(
        run, path, CONTROL_MODE
    )
    control = read_botorch_values(path)
    probe = read_botorch_values(probe_values_path)
    analytic = analytic_values(CONTROL_MODE)
    error = max(abs(control.values[k] - analytic[k]) for k in analytic)
    difference = max(abs(control.values[k] - probe.values[k]) for k in analytic)
    matches = model_ok and control.mode == CONTROL_MODE and error <= GATE_MAX_ABS_ERROR
    differs = difference >= CONTROL_MIN_DIFFERENCE
    return BotorchControlAssessment(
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
    """Prefix of a ``botorch-smoke`` launcher (``<prefix>/bin/botorch-smoke``)."""

    try:
        resolved = launcher.resolve(strict=False)
    except (OSError, RuntimeError):
        return None
    if resolved.name != BOTORCH_SMOKE_LAUNCHER or resolved.parent.name != "bin":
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
        if resolved.name == BOTORCH_SMOKE_LAUNCHER:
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


def _locate_botorch(explicit: str | None = None) -> Path | None:
    """Locate the isolated BoTorch prefix without executing a workload."""

    for value in (explicit, os.environ.get(BOTORCH_ENV_VAR) if explicit is None else None):
        prefix = _locate_prefix_from_value(value)
        if prefix is not None:
            return prefix
        if value:
            return None
    resolved = shutil.which(BOTORCH_SMOKE_LAUNCHER)
    if resolved:
        prefix = _prefix_from_launcher(Path(resolved))
        if prefix is not None:
            return prefix
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for candidate in sorted(root.glob(f"bin/{BOTORCH_SMOKE_LAUNCHER}")):
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    prefix = _prefix_from_launcher(candidate)
                    if prefix is not None:
                        return prefix
            except OSError:
                continue
    return None


def discover_botorch(explicit: str | None = None) -> str | None:
    """Return the discovered isolated BoTorch install prefix, or None."""

    try:
        prefix = _locate_botorch(explicit)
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


def _current_interpreter_has_botorch() -> bool:
    """True when ``botorch`` is importable here (find_spec never executes it)."""

    return importlib.util.find_spec("botorch") is not None


def botorch_python(explicit: str | None = None) -> str | None:
    """Venv python that can run the upstream probe, or None."""

    prefix = _locate_botorch(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return str(python)
    if _current_interpreter_has_botorch():
        return sys.executable
    return None


def botorch_version(explicit: str | None = None) -> str | None:
    """Version of the discovered BoTorch install, or None."""

    prefix = _locate_botorch(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return _venv_package_version(python, "botorch")
    if _current_interpreter_has_botorch():
        try:
            import importlib.metadata

            return importlib.metadata.version("botorch")
        except Exception:
            return None
    return None


def botorch_available(explicit: str | None = None) -> bool:
    """True only when the pinned BoTorch 0.18.1 install is discoverable."""

    if botorch_python(explicit) is None:
        return False
    return botorch_version(explicit) == BOTORCH_VERSION


# --- adapter -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BotorchAdapter:
    """Fixed-probe BoTorch adapter satisfying ``SolverAdapter``."""

    name: str = "botorch"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_botorch(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return botorch_available(explicit)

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
                solver="botorch",
                readiness_level=0,
                reason=f"BoTorch probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="botorch",
                readiness_level=0,
                reason=f"BoTorch probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        return SimulationResult(
            status="prepared",
            solver="botorch",
            readiness_level=2,
            reason="BoTorch probe inputs prepared; no solve run.",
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
        """Run the pinned upstream BoTorch probe and read back its values."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="botorch",
                readiness_level=prepared.readiness_level,
                reason="Prepared BoTorch run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = BotorchInput.model_validate_json(Path(artifacts["input"]).read_bytes())
            if inputs != default_input():
                raise ValueError("prepared input is not the predeclared fixed case")
            driver_path = Path(artifacts["driver"])
            if driver_path.read_text(encoding="utf-8") != _driver_source():
                raise ValueError("prepared driver does not match the adapter driver")
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="botorch",
                readiness_level=prepared.readiness_level,
                reason=f"BoTorch probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="botorch",
                readiness_level=prepared.readiness_level,
                reason="BoTorch 0.18.1 is not installed; returning SKIPPED_SOLVER_ABSENT.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            python = botorch_python(executable)
            if python is None:
                raise ValueError("BoTorch 0.18.1 python disappeared after availability check")
            execution = run_subprocess(
                [python, inputs.driver_script, inputs.input_record],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="botorch",
            )
            if execution.returncode != 0:
                raise ValueError(
                    f"BoTorch probe run failed with return code {execution.returncode}"
                )
            run_path = out / inputs.run_record
            values_path = out / inputs.values_file
            record = json.loads(run_path.read_bytes())
            if not isinstance(record, dict):
                raise ValueError("BoTorch run record is not a JSON object")
            assessment = assess_botorch_run(record, values_path)
            require_artifact(run_path, "BoTorch run record")
            require_artifact(values_path, "BoTorch values")
            require_artifact(execution.stdout_path, "BoTorch stdout")
            require_artifact(execution.stderr_path, "BoTorch stderr")
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            return SimulationResult(
                status="failed",
                solver="botorch",
                readiness_level=prepared.readiness_level,
                reason=f"BoTorch probe run failed: {type(exc).__name__}: {exc}",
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
            "botorch_version": record["botorch_version"],
            "botorch_tag_commit": BOTORCH_TAG_COMMIT,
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
            solver="botorch",
            readiness_level=4 if all_pass else 3,
            reason=(
                "BoTorch 0.18.1 GP posterior mean/variance and ExpectedImprovement reproduce the closed-form GP regression within the gate."
                if all_pass
                else "BoTorch 0.18.1 probe executed; the version/model/analytic gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            # Withheld on a rejected run: a passing primary comparison
            # must not mint physics_verified when another gate failed.
            target_comparison=comparison if all_pass else None,
            warnings=(
                "Fixed-hyperparameter 1-D GP posterior + EI probe only; not hyperparameter fitting, acquisition optimization, or a full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"BoTorch {record['botorch_version']}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> BotorchRunAssessment:
        """Read a ``botorch_run.json`` and its values, judging the gates."""

        path = Path(output)
        directory = path if path.is_dir() else path.parent
        try:
            record = json.loads((directory / RUN_RECORD).read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"BoTorch run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("BoTorch run record is not a JSON object")
        return assess_botorch_run(record, directory / VALUES_FILE)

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
            analytical_model="closed-form GP regression (RBF lengthscale 0.35, outputscale 1.3, noise 1e-4, mean 0.1) on sin(2 pi x) samples, recomputed with stdlib math",
            error_percent=error_pct,
            tolerance_percent=GATE_MAX_ABS_ERROR / abs(target) * 100.0 if target else 100.0,
            status=status,
            solver=result.solver_version or "BoTorch 0.18.1",
            command=" ".join(result.command) if result.command else None,
            input_files=[result.artifacts[k] for k in ("input", "driver") if k in result.artifacts],
            output_files=[
                result.artifacts[k]
                for k in ("run", "values", "stdout", "stderr")
                if k in result.artifacts
            ],
            parser="textlayout.solvers.botorch_adapter.BotorchAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        The analytic gate is recomputed here from the extracted values;
        a supplied ``within_tolerance`` flag is never trusted alone, and
        the shared evidence contract must accept the claim.
        """

        if result.solver != "botorch" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        if result.solver_version != "BoTorch 0.18.1":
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
            "solver": "botorch",
            "required_botorch_version": BOTORCH_VERSION,
            "source_pin": BOTORCH_TAG_COMMIT,
            "source_main_commit": BOTORCH_MAIN_COMMIT,
            "wheel_sha256": BOTORCH_WHEEL_SHA256,
            "quantity": QUANTITY,
            "gates": {"max_abs_error": GATE_MAX_ABS_ERROR},
            "status": status.value,
            "parser": "textlayout.solvers.botorch_adapter.BotorchAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "BOTORCH_ENV_VAR",
    "BOTORCH_LICENSE",
    "BOTORCH_MAIN_COMMIT",
    "BOTORCH_SMOKE_LAUNCHER",
    "BOTORCH_TAG",
    "BOTORCH_TAG_COMMIT",
    "BOTORCH_VERSION",
    "BOTORCH_WHEEL",
    "BOTORCH_WHEEL_SHA256",
    "BOTORCH_WHEEL_SIZE_BYTES",
    "BOTORCH_WHEEL_URL",
    "CONTROL_MIN_DIFFERENCE",
    "CONTROL_MODE",
    "CONTROL_OFFSET",
    "CONTROL_RUN_RECORD",
    "CONTROL_VALUES_FILE",
    "DRIVER_SCRIPT",
    "EVIDENCE_SCHEMA",
    "EXPECTED_TRUTH",
    "GATE_MAX_ABS_ERROR",
    "INPUT_RECORD",
    "INPUT_SCHEMA",
    "LENGTHSCALE",
    "MEAN_CONSTANT",
    "NOISE",
    "OUTPUTSCALE",
    "PRIMARY_KEY",
    "QUANTITY",
    "RUN_RECORD",
    "RUN_SCHEMA",
    "TEST_X",
    "TRAIN_X",
    "VALUES_FILE",
    "VALUES_SCHEMA",
    "BotorchAdapter",
    "BotorchControlAssessment",
    "BotorchInput",
    "BotorchRunAssessment",
    "BotorchValues",
    "analytic_values",
    "assess_botorch_control_run",
    "assess_botorch_run",
    "default_input",
    "discover_botorch",
    "botorch_available",
    "botorch_python",
    "botorch_version",
    "read_botorch_values",
]
