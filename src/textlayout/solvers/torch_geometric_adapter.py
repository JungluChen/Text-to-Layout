"""PyTorch Geometric typed adapter: GCNConv vs hand-computed aggregation.

The upstream package is PyTorch Geometric
(``pyg-team/pytorch_geometric``, MIT), pinned at release 2.8.1
(tag ``2.8.1``, tag commit
``6bc98104b5a3472176a2bec4187a65f9fc429213``, published
2026-10-06; ``master`` HEAD at review time
``d1f2f8642387b6e0563d6aee227c39130746c738``). The install pins the
PyPI wheel ``torch_geometric-2.8.1-py3-none-any.whl`` (1,325,471
bytes, sha256
``b628de243c0893f3435b6eca9a7bbc07f3219293ed27c974b8929aaae42e65d0``)
on CPU-only torch 2.15.0+cpu. PyTorch Geometric is MIT; no upstream
code is vendored, repository code never imports ``torch_geometric``
(only the generated driver under the isolated venv python does), and
it is attributed in ``external_tools/registry.toml`` (and the
generated ``THIRD_PARTY_NOTICES.md``) and
``docs/integrations/plugins/071-pytorch-geometric.json``.

The fixed probe is one graph-convolution layer over a 4-node circuit
connectivity graph (nodes 0-3, eight directed edges forming the
undirected pairs 0-1, 1-2, 2-3, 0-2), with fixed 2-D node features,
a fixed 2x2 weight matrix and bias, float64 on CPU. The real
upstream ``GCNConv`` (``normalize=True``, ``add_self_loops=True``,
``cached=False``) output is compared in this module against the
Kipf-Welling aggregation ``D^-1/2 (A + I) D^-1/2 X W^T + b``
recomputed with the standard library only (gate 1e-9). Weights are
fixed, not trained, so the closed form is exact; training,
heterogeneous graphs, and other convolutions are remaining scope.
The control disables self-loops; it must match its own analytic
truth and differ from the probe.

Scope is exactly that: one fixed-weight GCNConv layer on one fixed
4-node graph. No training, dataset loading, heterogeneous or
temporal graphs, other convolution types, GPU execution, or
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

TORCH_GEOMETRIC_VERSION = "2.8.1"
TORCH_GEOMETRIC_TAG = "2.8.1"
TORCH_GEOMETRIC_TAG_COMMIT = "6bc98104b5a3472176a2bec4187a65f9fc429213"
TORCH_GEOMETRIC_MAIN_COMMIT = "d1f2f8642387b6e0563d6aee227c39130746c738"
TORCH_GEOMETRIC_LICENSE = "MIT"
TORCH_GEOMETRIC_WHEEL = "torch_geometric-2.8.1-py3-none-any.whl"
TORCH_GEOMETRIC_WHEEL_SHA256 = (
    "b628de243c0893f3435b6eca9a7bbc07f3219293ed27c974b8929aaae42e65d0"
)
TORCH_GEOMETRIC_WHEEL_URL = (
    "https://files.pythonhosted.org/packages/7c/24/"
    "486ae77b41d129b6a5035dd9f028141ec8d520c210a0c3fb803434f18b5f/"
    "torch_geometric-2.8.1-py3-none-any.whl"
)
TORCH_GEOMETRIC_WHEEL_SIZE_BYTES = 1325471
TORCH_VERSION = "2.15.0+cpu"
TORCH_GEOMETRIC_ENV_VAR = "TEXTLAYOUT_TORCH_GEOMETRIC"
TORCH_GEOMETRIC_SMOKE_LAUNCHER = "torch-geometric-smoke"

# --- fixed smoke case ---------------------------------------------------------
N_NODES = 4
FEATURES: tuple[tuple[float, float], ...] = (
    (1.0, 0.25),
    (0.5, 2.0),
    (-1.0, 1.0),
    (0.25, -0.75),
)
#: Directed edges (source, target): undirected pairs 0-1, 1-2, 2-3, 0-2.
EDGES: tuple[tuple[int, int], ...] = (
    (0, 1),
    (1, 0),
    (1, 2),
    (2, 1),
    (2, 3),
    (3, 2),
    (0, 2),
    (2, 0),
)
#: GCNConv linear weight, shape (out_features, in_features).
WEIGHT: tuple[tuple[float, float], ...] = ((0.5, -0.25), (1.5, 0.75))
BIAS: tuple[float, float] = (0.125, -0.375)
GATE_MAX_ABS_ERROR = 1e-9
CONTROL_MIN_DIFFERENCE = 1e-3

EXPECTED_TRUTH: dict[str, Any] = {
    "features": [list(row) for row in FEATURES],
    "edges": [list(edge) for edge in EDGES],
    "weight": [list(row) for row in WEIGHT],
    "bias": list(BIAS),
}

RUN_SCHEMA = "textlayout.torch-geometric-run.v1"
VALUES_SCHEMA = "textlayout.torch-geometric-values.v1"
INPUT_SCHEMA = "textlayout.torch-geometric-input.v1"
EVIDENCE_SCHEMA = "textlayout.torch-geometric-adapter-evidence.v1"
DRIVER_SCRIPT = "run_torch_geometric_probe.py"
INPUT_RECORD = "torch_geometric_smoke_input.json"
RUN_RECORD = "torch_geometric_run.json"
VALUES_FILE = "torch_geometric_values.json"
CONTROL_RUN_RECORD = "torch_geometric_control_run.json"
CONTROL_VALUES_FILE = "torch_geometric_control_values.json"
CONTROL_MODE = "control-no-self-loops"
PRIMARY_KEY = "out00"
QUANTITY = "PyTorch Geometric GCNConv node 0 feature 0 vs hand-computed aggregation"


def _driver_source() -> str:
    """Self-contained driver run under the isolated venv python.

    It imports no repository code: it reads the input record, runs the
    real upstream PyTorch Geometric 2.8.1 probe (``probe`` mode) or
    the ``control-no-self-loops`` control, and writes the retained
    values plus the run record with the values file's SHA-256.
    """

    return '\nimport hashlib\nimport json\nimport os\nimport sys\nimport time\n\nCONTROL_MODE = "control-no-self-loops"\nVALUES_SCHEMA = "textlayout.torch-geometric-values.v1"\nRUN_SCHEMA = "textlayout.torch-geometric-run.v1"\nENGINE = "PyTorch Geometric GCNConv one layer (fixed weights, CPU float64)"\nVERSION_FIELD = "torch_geometric_version"\nPRIMARY_KEY = "out00"\n\n\ndef compute_values(inputs, mode):\n    import torch\n    import torch_geometric\n    from torch_geometric.nn import GCNConv\n\n    truth = inputs["truth"]\n    features = torch.tensor(truth["features"], dtype=torch.float64)\n    edges = truth["edges"]\n    edge_index = torch.tensor(\n        [[int(e[0]) for e in edges], [int(e[1]) for e in edges]], dtype=torch.long\n    )\n    conv = GCNConv(\n        2,\n        2,\n        bias=True,\n        add_self_loops=(mode == "probe"),\n        normalize=True,\n        cached=False,\n    ).double()\n    with torch.no_grad():\n        conv.lin.weight.copy_(torch.tensor(truth["weight"], dtype=torch.float64))\n        conv.bias.copy_(torch.tensor(truth["bias"], dtype=torch.float64))\n        output = conv(features, edge_index)\n    values = {}\n    rows = output.tolist()\n    for i, row in enumerate(rows):\n        for j, value in enumerate(row):\n            values[f"out{i}{j}"] = float(value)\n    return values, torch_geometric.__version__, torch.__version__\n\n\ndef main() -> int:\n    started = time.perf_counter()\n    input_path = sys.argv[1]\n    mode = sys.argv[2] if len(sys.argv) > 2 else "probe"\n    if mode not in ("probe", CONTROL_MODE):\n        raise ValueError(f"unknown driver mode: {mode!r}")\n    with open(input_path, encoding="utf-8") as handle:\n        inputs = json.load(handle)\n    values, version, torch_version = compute_values(inputs, mode)\n    values_name = inputs["values_file"] if mode == "probe" else inputs["control_values_file"]\n    payload = {\n        "schema": VALUES_SCHEMA,\n        "mode": mode,\n        "values": values,\n    }\n    with open(values_name, "w", encoding="utf-8") as handle:\n        json.dump(payload, handle, indent=2)\n        handle.write("\\n")\n    digest = hashlib.sha256()\n    with open(values_name, "rb") as handle:\n        for chunk in iter(lambda: handle.read(65536), b""):\n            digest.update(chunk)\n    record = {\n        "schema": RUN_SCHEMA,\n        "mode": mode,\n        "engine": ENGINE,\n        VERSION_FIELD: version,\n        "torch_version": torch_version,\n        "truth": inputs["truth"],\n        "values": {\n            "file": values_name,\n            "bytes": os.path.getsize(values_name),\n            "sha256": digest.hexdigest(),\n        },\n        "results": {\n            "return_code": 0,\n            "solver_success": True,\n            "runtime_seconds": time.perf_counter() - started,\n        },\n        "gates": {"max_abs_error": float(inputs["gate_max_abs_error"])},\n    }\n    record_name = inputs["run_record"] if mode == "probe" else inputs["control_run_record"]\n    with open(record_name, "w", encoding="utf-8") as handle:\n        json.dump(record, handle, indent=2)\n        handle.write("\\n")\n    print(f"{ENGINE}: mode={mode} primary={values[PRIMARY_KEY]!r}")\n    return 0\n\n\nif __name__ == "__main__":\n    raise SystemExit(main())\n'


@dataclass(frozen=True, slots=True)
class TorchGeometricValues:
    """One retained values record."""

    mode: str
    values: dict[str, float]


class TorchGeometricInput(BaseModel):
    """Fixed GCN probe inputs, written by ``prepare()``."""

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
    def _model_consistent(self) -> "TorchGeometricInput":
        if self.truth != EXPECTED_TRUTH:
            raise ValueError("truth must be the predeclared fixed GCN case")
        if self.gate_max_abs_error != GATE_MAX_ABS_ERROR:
            raise ValueError("gate_max_abs_error must be the predeclared 1e-9")
        return self


def default_input() -> TorchGeometricInput:
    """The predeclared fixed smoke case."""

    return TorchGeometricInput()


def analytic_values(mode: str) -> dict[str, float]:
    """Kipf-Welling GCN aggregation, stdlib only.

    ``Y = D^-1/2 (A + I) D^-1/2 X W^T + b`` for the probe; the
    control drops the identity (``add_self_loops=False``), so both
    the adjacency and the degree normalisation change. ``A[i][j]``
    counts messages from node ``j`` to node ``i``.
    """

    if mode == "probe":
        self_loops = True
    elif mode == CONTROL_MODE:
        self_loops = False
    else:
        raise ValueError(f"unknown PyTorch Geometric analytic mode: {mode!r}")
    adjacency = [[0.0] * N_NODES for _ in range(N_NODES)]
    for source, target in EDGES:
        adjacency[target][source] += 1.0
    if self_loops:
        for i in range(N_NODES):
            adjacency[i][i] += 1.0
    degree = [sum(row) for row in adjacency]
    projected = [
        [sum(FEATURES[i][k] * WEIGHT[j][k] for k in range(2)) for j in range(2)]
        for i in range(N_NODES)
    ]
    values: dict[str, float] = {}
    for i in range(N_NODES):
        for c in range(2):
            total = BIAS[c] + sum(
                adjacency[i][j] / math.sqrt(degree[i] * degree[j]) * projected[j][c]
                for j in range(N_NODES)
            )
            values[f"out{i}{c}"] = total
    return values


def _is_number(value: Any) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _values_from_json(data: Any, path: Path) -> TorchGeometricValues:
    """Parse and validate one retained values file (exact schema/keys)."""

    if not isinstance(data, dict) or set(data) != {"schema", "mode", "values"}:
        raise ValueError(f"PyTorch Geometric values file has the wrong shape: {path}")
    if data.get("schema") != VALUES_SCHEMA:
        raise ValueError(f"PyTorch Geometric values file has the wrong schema: {path}")
    mode = data.get("mode")
    if mode not in ("probe", CONTROL_MODE):
        raise ValueError(f"PyTorch Geometric values file has an unknown mode: {path}")
    raw = data.get("values")
    if not isinstance(raw, dict):
        raise ValueError(f"PyTorch Geometric values file has non-object values: {path}")
    expected = analytic_values(str(mode))
    if set(raw) != set(expected):
        raise ValueError(f"PyTorch Geometric values file has the wrong value keys: {path}")
    values: dict[str, float] = {}
    for name, value in raw.items():
        if not _is_number(value) or not math.isfinite(float(value)):
            raise ValueError(f"PyTorch Geometric values file has a bad value {name}: {path}")
        values[str(name)] = float(value)
    return TorchGeometricValues(mode=str(mode), values=values)


def read_torch_geometric_values(path: str | Path) -> TorchGeometricValues:
    """Read one retained values file, validating it."""

    try:
        data = json.loads(Path(path).read_bytes())
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"PyTorch Geometric values file is missing or invalid: {exc}") from exc
    return _values_from_json(data, Path(path))


class TorchGeometricRunAssessment(BaseModel):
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


class TorchGeometricControlAssessment(BaseModel):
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
    expected mode, the pinned torch version, and a values-file
    SHA-256/size record matching the retained file on disk -- a
    record cannot vouch for other values.
    """

    try:
        schema = str(run["schema"])
        mode = str(run["mode"])
        version = str(run["torch_geometric_version"])
        torch_version = str(run["torch_version"])
        truth = run["truth"]
        results = run["results"]
        return_code = results["return_code"]
        solver_success = results["solver_success"]
        runtime = float(results["runtime_seconds"])
        sha_record = run["values"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"PyTorch Geometric run record is missing required fields: {exc}"
        ) from exc
    if not isinstance(return_code, int) or isinstance(return_code, bool):
        raise ValueError("PyTorch Geometric run record return_code is not an int")
    if not isinstance(solver_success, bool):
        raise ValueError("PyTorch Geometric run record solver_success is not a bool")
    if not math.isfinite(runtime) or runtime < 0.0:
        raise ValueError("PyTorch Geometric run record runtime is not finite/non-negative")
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
    model_ok = (
        schema == RUN_SCHEMA
        and mode == expected_mode
        and truth == EXPECTED_TRUTH
        and torch_version == TORCH_VERSION
        and sha_ok
    )
    return (
        schema,
        return_code,
        solver_success,
        version == TORCH_GEOMETRIC_VERSION,
        model_ok,
        runtime,
    )


def assess_torch_geometric_run(
    run: dict[str, Any], values_path: str | Path
) -> TorchGeometricRunAssessment:
    """Validate a probe run against the independently recomputed analytic
    values, never trusting the record's own flags."""

    path = Path(values_path)
    schema, return_code, solver_success, version_ok, model_ok, runtime = _record_fields(
        run, path, "probe"
    )
    record = read_torch_geometric_values(path)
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
    return TorchGeometricRunAssessment(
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


def assess_torch_geometric_control_run(
    run: dict[str, Any],
    control_values_path: str | Path,
    probe_values_path: str | Path,
) -> TorchGeometricControlAssessment:
    """Validate the control run: its values must match the control
    analytic truth and differ from the probe, and the run itself must
    have succeeded -- a failed run cannot satisfy the control gate."""

    path = Path(control_values_path)
    schema, return_code, solver_success, version_ok, model_ok, _runtime = _record_fields(
        run, path, CONTROL_MODE
    )
    control = read_torch_geometric_values(path)
    probe = read_torch_geometric_values(probe_values_path)
    analytic = analytic_values(CONTROL_MODE)
    error = max(abs(control.values[k] - analytic[k]) for k in analytic)
    difference = max(abs(control.values[k] - probe.values[k]) for k in analytic)
    matches = model_ok and control.mode == CONTROL_MODE and error <= GATE_MAX_ABS_ERROR
    differs = difference >= CONTROL_MIN_DIFFERENCE
    return TorchGeometricControlAssessment(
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
    """Prefix of a ``torch-geometric-smoke`` launcher (``<prefix>/bin/...``)."""

    try:
        resolved = launcher.resolve(strict=False)
    except (OSError, RuntimeError):
        return None
    if resolved.name != TORCH_GEOMETRIC_SMOKE_LAUNCHER or resolved.parent.name != "bin":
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
        if resolved.name == TORCH_GEOMETRIC_SMOKE_LAUNCHER:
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


def _locate_torch_geometric(explicit: str | None = None) -> Path | None:
    """Locate the isolated PyTorch Geometric prefix without a workload."""

    for value in (
        explicit,
        os.environ.get(TORCH_GEOMETRIC_ENV_VAR) if explicit is None else None,
    ):
        prefix = _locate_prefix_from_value(value)
        if prefix is not None:
            return prefix
        if value:
            return None
    resolved = shutil.which(TORCH_GEOMETRIC_SMOKE_LAUNCHER)
    if resolved:
        prefix = _prefix_from_launcher(Path(resolved))
        if prefix is not None:
            return prefix
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for candidate in sorted(root.glob(f"bin/{TORCH_GEOMETRIC_SMOKE_LAUNCHER}")):
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    prefix = _prefix_from_launcher(candidate)
                    if prefix is not None:
                        return prefix
            except OSError:
                continue
    return None


def discover_torch_geometric(explicit: str | None = None) -> str | None:
    """Return the discovered isolated PyTorch Geometric prefix, or None."""

    try:
        prefix = _locate_torch_geometric(explicit)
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


def _current_interpreter_has_torch_geometric() -> bool:
    """True when ``torch_geometric`` is importable here (find_spec only)."""

    return importlib.util.find_spec("torch_geometric") is not None


def torch_geometric_python(explicit: str | None = None) -> str | None:
    """Venv python that can run the upstream probe, or None."""

    prefix = _locate_torch_geometric(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return str(python)
    if _current_interpreter_has_torch_geometric():
        return sys.executable
    return None


def torch_geometric_version(explicit: str | None = None) -> str | None:
    """Version of the discovered PyTorch Geometric install, or None."""

    prefix = _locate_torch_geometric(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return _venv_package_version(python, "torch_geometric")
    if _current_interpreter_has_torch_geometric():
        try:
            import importlib.metadata

            return importlib.metadata.version("torch_geometric")
        except Exception:
            return None
    return None


def torch_geometric_available(explicit: str | None = None) -> bool:
    """True only when the pinned PyTorch Geometric 2.8.1 is discoverable."""

    if torch_geometric_python(explicit) is None:
        return False
    return torch_geometric_version(explicit) == TORCH_GEOMETRIC_VERSION


# --- adapter -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TorchGeometricAdapter:
    """Fixed-probe PyTorch Geometric adapter satisfying ``SolverAdapter``."""

    name: str = "torch_geometric"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_torch_geometric(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return torch_geometric_available(explicit)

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
                solver="torch_geometric",
                readiness_level=0,
                reason=f"PyTorch Geometric probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="torch_geometric",
                readiness_level=0,
                reason=f"PyTorch Geometric probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        return SimulationResult(
            status="prepared",
            solver="torch_geometric",
            readiness_level=2,
            reason="PyTorch Geometric probe inputs prepared; no solve run.",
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
        """Run the pinned upstream GCNConv probe and read back its values."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="torch_geometric",
                readiness_level=prepared.readiness_level,
                reason="Prepared PyTorch Geometric run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = TorchGeometricInput.model_validate_json(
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
                solver="torch_geometric",
                readiness_level=prepared.readiness_level,
                reason=f"PyTorch Geometric probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="torch_geometric",
                readiness_level=prepared.readiness_level,
                reason=(
                    "PyTorch Geometric 2.8.1 is not installed; "
                    "returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            python = torch_geometric_python(executable)
            if python is None:
                raise ValueError(
                    "PyTorch Geometric 2.8.1 python disappeared after availability check"
                )
            execution = run_subprocess(
                [python, inputs.driver_script, inputs.input_record],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="torch_geometric",
            )
            if execution.returncode != 0:
                raise ValueError(
                    f"PyTorch Geometric probe run failed with return code "
                    f"{execution.returncode}"
                )
            run_path = out / inputs.run_record
            values_path = out / inputs.values_file
            record = json.loads(run_path.read_bytes())
            if not isinstance(record, dict):
                raise ValueError("PyTorch Geometric run record is not a JSON object")
            assessment = assess_torch_geometric_run(record, values_path)
            require_artifact(run_path, "PyTorch Geometric run record")
            require_artifact(values_path, "PyTorch Geometric values")
            require_artifact(execution.stdout_path, "PyTorch Geometric stdout")
            require_artifact(execution.stderr_path, "PyTorch Geometric stderr")
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            return SimulationResult(
                status="failed",
                solver="torch_geometric",
                readiness_level=prepared.readiness_level,
                reason=f"PyTorch Geometric probe run failed: {type(exc).__name__}: {exc}",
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
            "torch_geometric_version": record["torch_geometric_version"],
            "torch_geometric_tag_commit": TORCH_GEOMETRIC_TAG_COMMIT,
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
            solver="torch_geometric",
            readiness_level=4 if all_pass else 3,
            reason=(
                "PyTorch Geometric 2.8.1 GCNConv output reproduces the "
                "hand-computed Kipf-Welling aggregation within the gate."
                if all_pass
                else "PyTorch Geometric 2.8.1 probe executed; the "
                "version/model/analytic gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            # Withheld on a rejected run: a passing primary comparison
            # must not mint physics_verified when another gate failed.
            target_comparison=comparison if all_pass else None,
            warnings=(
                "Fixed-weight one-layer GCNConv probe only; not training, "
                "heterogeneous graphs, or a full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"PyTorch Geometric {record['torch_geometric_version']}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> TorchGeometricRunAssessment:
        """Read a ``torch_geometric_run.json`` and its values, judging gates."""

        path = Path(output)
        directory = path if path.is_dir() else path.parent
        try:
            record = json.loads((directory / RUN_RECORD).read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(
                f"PyTorch Geometric run record is missing or invalid: {exc}"
            ) from exc
        if not isinstance(record, dict):
            raise ValueError("PyTorch Geometric run record is not a JSON object")
        return assess_torch_geometric_run(record, directory / VALUES_FILE)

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
            analytical_model=(
                "Kipf-Welling aggregation D^-1/2 (A+I) D^-1/2 X W^T + b on the "
                "fixed 4-node graph, recomputed with stdlib math"
            ),
            error_percent=error_pct,
            tolerance_percent=GATE_MAX_ABS_ERROR / abs(target) * 100.0 if target else 100.0,
            status=status,
            solver=result.solver_version or "PyTorch Geometric 2.8.1",
            command=" ".join(result.command) if result.command else None,
            input_files=[result.artifacts[k] for k in ("input", "driver") if k in result.artifacts],
            output_files=[
                result.artifacts[k]
                for k in ("run", "values", "stdout", "stderr")
                if k in result.artifacts
            ],
            parser="textlayout.solvers.torch_geometric_adapter.TorchGeometricAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        The analytic gate is recomputed here from the extracted values;
        a supplied ``within_tolerance`` flag is never trusted alone, and
        the shared evidence contract must accept the claim.
        """

        if result.solver != "torch_geometric" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        if result.solver_version != "PyTorch Geometric 2.8.1":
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
            "solver": "torch_geometric",
            "required_torch_geometric_version": TORCH_GEOMETRIC_VERSION,
            "source_pin": TORCH_GEOMETRIC_TAG_COMMIT,
            "source_main_commit": TORCH_GEOMETRIC_MAIN_COMMIT,
            "wheel_sha256": TORCH_GEOMETRIC_WHEEL_SHA256,
            "quantity": QUANTITY,
            "gates": {"max_abs_error": GATE_MAX_ABS_ERROR},
            "status": status.value,
            "parser": "textlayout.solvers.torch_geometric_adapter.TorchGeometricAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "BIAS",
    "CONTROL_MIN_DIFFERENCE",
    "CONTROL_MODE",
    "CONTROL_RUN_RECORD",
    "CONTROL_VALUES_FILE",
    "DRIVER_SCRIPT",
    "EDGES",
    "EVIDENCE_SCHEMA",
    "EXPECTED_TRUTH",
    "FEATURES",
    "GATE_MAX_ABS_ERROR",
    "INPUT_RECORD",
    "INPUT_SCHEMA",
    "N_NODES",
    "PRIMARY_KEY",
    "QUANTITY",
    "RUN_RECORD",
    "RUN_SCHEMA",
    "TORCH_GEOMETRIC_ENV_VAR",
    "TORCH_GEOMETRIC_LICENSE",
    "TORCH_GEOMETRIC_MAIN_COMMIT",
    "TORCH_GEOMETRIC_SMOKE_LAUNCHER",
    "TORCH_GEOMETRIC_TAG",
    "TORCH_GEOMETRIC_TAG_COMMIT",
    "TORCH_GEOMETRIC_VERSION",
    "TORCH_GEOMETRIC_WHEEL",
    "TORCH_GEOMETRIC_WHEEL_SHA256",
    "TORCH_GEOMETRIC_WHEEL_SIZE_BYTES",
    "TORCH_GEOMETRIC_WHEEL_URL",
    "TORCH_VERSION",
    "VALUES_FILE",
    "VALUES_SCHEMA",
    "WEIGHT",
    "TorchGeometricAdapter",
    "TorchGeometricControlAssessment",
    "TorchGeometricInput",
    "TorchGeometricRunAssessment",
    "TorchGeometricValues",
    "analytic_values",
    "assess_torch_geometric_control_run",
    "assess_torch_geometric_run",
    "default_input",
    "discover_torch_geometric",
    "read_torch_geometric_values",
    "torch_geometric_available",
    "torch_geometric_python",
    "torch_geometric_version",
]
