"""Process-isolated JosephsonCircuits.jl adapter.

This module prepares circuit/netlist files and can invoke Julia when the pinned
environment is installed. It never substitutes a local JPA gain formula for a
JosephsonCircuits.jl result.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from textlayout.simulation.models import SimulationResult
from textlayout.solvers.base import run_subprocess

JULIA_PROJECT = Path("external_tools") / "julia" / "JosephsonCircuits"
RESULT_FILE = "josephsoncircuits_result.json"
SPARAM_FILE = "josephsoncircuits_sparameters.csv"

# Pinned upstream (checklist #046; verified 2026-12-07 via GitHub API):
# canonical repo kpobrien/JosephsonCircuits.jl (gunsuer/ is a stale fork,
# last pushed 2026-03-31), MIT, release v0.5.4, tag commit
# a88bafb8f57ad5b43ef302ae893288f0b75c11e3, Julia compat 1.10.
PINNED_PACKAGE_VERSION = "0.5.4"
PINNED_JULIA_VERSION = "1.10.10"
UPSTREAM_REPO = "kpobrien/JosephsonCircuits.jl"
UPSTREAM_TAG_COMMIT = "a88bafb8f57ad5b43ef302ae893288f0b75c11e3"
PACKAGE_UUID = "23a5dba6-321f-4fcf-be1e-689e290df087"

# Harmonic-balance spec (typed C/L/M/JJ/pump/port mapping, §7 of
# docs/integrations/josephsoncircuits.md).
HB_SCHEMA = "textlayout.josephsoncircuits-hb.v1"
HB_SPEC_FILE = "josephsoncircuits_hb_spec.json"
HB_DRIVER_FILE = "run_josephsoncircuits_hb.jl"
HB_RESULT_FILE = "josephsoncircuits_hb_result.json"
HB_SPARAM_FILE = "josephsoncircuits_hb_sparameters.csv"

# Harmonic-balance solver settings. hbsolve's Newton iteration stops when
# ||F||_inf <= ftol (default 1e-8) or the relative residual falls below ftol,
# within `iterations` steps (default 1000). The package exposes no residual
# or solver-info object on its result (verified against v0.5.4 source:
# src/hbsolve.jl returns HB(nonlinear::NonlinearHB, linearized::LinearizedHB)
# and src/nlsolve.jl only @warns "Solver did not converge after maximum
# iterations" on a non-converged Newton solve). Convergence is therefore
# evidenced three ways: hbsolve returns without throwing, no
# non-convergence warning appears on the solver's stderr (checked in
# execute_josephsoncircuits), and the linearized commutation relation CM
# stays ~1 (max_cm_error in the result document; upstream plots 1 .- CM
# as the commutation-relation error). ftol=1e-12 matches upstream's own
# JPA test (test/hbsolve.jl).
HB_FTOL = 1e-12
HB_MAX_ITERATIONS = 1000
# dB floor applied by the Julia driver to zero-magnitude S-parameters
# (Codex P2, PR #135): an exactly-zero S-parameter -- perfect match, or
# transmission between uncoupled ports -- has magnitude -Inf dB, which
# is not JSON-safe and would fail the result-document gate even though
# the complex solve is valid and finite. 10*log10(1e-30) = -300 dB, far
# below any resolvable signal; real/imag keep the exact zero.
HB_DB_FLOOR_MAG2 = 1e-30
HB_DB_FLOOR_DB = -300.0
# Bound on the linearized commutation-relation error |1 - CM| accepted by
# parse_hb_result. A correct solve keeps CM at solver roundoff: measured
# 1.8e-14 (README JPA), 1.2e-10 (Macklin JTWPA), 3.3e-11 / 1.7e-12
# (Bell 2025 JTWPA A/B). The 1e-6 bound admits that roundoff with four
# orders of margin while rejecting any physically meaningless result
# (a broken solve has CM error O(1)). Enforced here, in the result
# document gate -- not only in the live test -- so a tampered result
# cannot be accepted by run() or verify().
MAX_CM_ERROR = 1e-6
NONCONVERGENCE_WARNING = "Solver did not converge after maximum iterations"

# Isolated install prefix (see docs/integrations/plugins/046-josephsoncircuits.json).
DEFAULT_INSTALL_PREFIX = Path.home() / ".cache" / "textlayout-josephsoncircuits"
JULIA_ENV_VAR = "TEXTLAYOUT_JOSEPHSONCIRCUITS"
JULIA_PROJECT_ENV_VAR = "TEXTLAYOUT_JOSEPHSONCIRCUITS_PROJECT"


def resolve_install_prefix(explicit: str | None = None) -> Path:
    """Resolve the isolated JosephsonCircuits.jl install prefix.

    ``explicit`` (or ``$TEXTLAYOUT_JOSEPHSONCIRCUITS``) may name the prefix
    directory or the Julia binary inside it; anything else falls back to
    ``$HOME/.cache/textlayout-josephsoncircuits``. The returned prefix is
    always absolute: execute() launches Julia with cwd=the run output
    dir, so a relative prefix would make project/depot discovery resolve
    against the wrong directory (Codex P2, PR #135).
    """
    candidate = explicit or os.environ.get(JULIA_ENV_VAR)
    if candidate:
        path = Path(candidate).expanduser()
        if path.is_dir():
            return path.resolve()
        if path.is_file():
            # Documented binary layout: <prefix>/julia-<ver>/bin/julia.
            # Ascend three parents to the prefix, consistently with the
            # shutil.which branch below.
            if (
                path.name == "julia"
                and path.parent.name == "bin"
                and path.parent.parent.name.startswith("julia-")
            ):
                return path.parent.parent.parent.resolve()
            return path.parent.parent.resolve()
        resolved = shutil.which(candidate)
        if resolved:
            return Path(resolved).parent.parent.parent.resolve()
    return DEFAULT_INSTALL_PREFIX


def resolve_julia_executable(explicit: str | None = None) -> str | None:
    """Return a Julia executable path, preferring the isolated install."""
    if explicit:
        if Path(explicit).is_file():
            # Absolute: execute() launches with cwd=the run output dir.
            return str(Path(explicit).expanduser().resolve())
        return shutil.which(explicit)
    prefix = resolve_install_prefix()
    for candidate in sorted(prefix.glob("julia-*/bin/julia")):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return shutil.which("julia")


def resolve_julia_project(
    explicit: str | None = None, *, executable: str | None = None
) -> Path | None:
    """Return the Julia project dir for the selected installation.

    Precedence: an explicit project override (argument or
    ``$TEXTLAYOUT_JOSEPHSONCIRCUITS_PROJECT``) > the project of the
    explicitly selected Julia executable > the project of the install
    prefix resolved from ``$TEXTLAYOUT_JOSEPHSONCIRCUITS`` / default >
    the legacy checkout project. The project and the depot must come
    from the same selected installation: a custom-prefix executable
    must not be launched with the legacy project (Codex P2, PR #135).
    """
    candidate = explicit or os.environ.get(JULIA_PROJECT_ENV_VAR)
    if candidate:
        path = Path(candidate).expanduser()
        # Absolute: execute() launches Julia with cwd=the run output
        # dir, so a relative override would resolve against the output
        # dir instead of the caller's directory (Codex P2, PR #135).
        return path.resolve() if path.is_dir() else None
    if executable is not None:
        prefix = resolve_install_prefix(executable)
        project = prefix / "project"
        if (project / "Project.toml").is_file():
            return project
    prefix = resolve_install_prefix()
    project = prefix / "project"
    if (project / "Project.toml").is_file():
        return project
    legacy = Path.cwd() / JULIA_PROJECT
    if (legacy / "Project.toml").is_file():
        return legacy
    return None


def isolated_install_ready() -> bool:
    """True only when the pinned isolated install exists with the package.

    A bare Julia on PATH (e.g. the one preinstalled on GitHub's Windows
    runner image) does not qualify, and neither does the legacy
    ``external_tools/julia/JosephsonCircuits`` project in the checkout:
    neither has JosephsonCircuits.jl installed. The live tests use this
    gate so they skip everywhere except a machine with the pinned
    isolated install (see docs/integrations/josephsoncircuits.md).
    """
    if resolve_julia_executable() is None:
        return False
    prefix = resolve_install_prefix()
    project = prefix / "project"
    manifest = project / "Manifest.toml"
    if not (project / "Project.toml").is_file() or not manifest.is_file():
        return False
    try:
        text = manifest.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    return "[[deps.JosephsonCircuits]]" in text


def discover_julia(explicit: str | None = None) -> str | None:
    """Return a Julia executable path/name if available.

    Prefers the isolated install under
    ``$HOME/.cache/textlayout-josephsoncircuits`` (or
    ``$TEXTLAYOUT_JOSEPHSONCIRCUITS``) over any Julia on ``PATH``.
    """
    return resolve_julia_executable(explicit)


def prepare_jpa_netlist(
    circuit: dict[str, Any],
    output_dir: str | Path,
) -> SimulationResult:
    """Write a JSON netlist handoff for a JPA/JTWPA run."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    netlist = out / "josephsoncircuits_netlist.json"
    driver = out / "run_josephsoncircuits.jl"
    netlist.write_text(json.dumps(circuit, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    driver.write_text(
        "\n".join(
            [
                "using JSON3",
                "using JosephsonCircuits",
                f'input = JSON3.read(read("{netlist.name}", String))',
                "# TODO: map extracted C/L/M/JJ/environment records into a full",
                "# JosephsonCircuits.jl harmonic-balance problem.",
                f'open("{RESULT_FILE}", "w") do io',
                '    JSON3.pretty(io, Dict("status" => "INPUT_FILES_PREPARED",',
                '        "solver" => "JosephsonCircuits.jl",',
                '        "reason" => "netlist prepared; nonlinear solve not executed by this driver"))',
                '    write(io, "\\n")',
                "end",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return SimulationResult(
        status="prepared",
        solver="JosephsonCircuits.jl",
        readiness_level=2,
        reason="JosephsonCircuits.jl netlist and Julia driver prepared; no solver executed.",
        output_dir=out,
        artifacts={"netlist": str(netlist), "driver": str(driver)},
        warnings=(
            "Prepared inputs are not solver evidence.",
            "Do not claim JPA/JTWPA gain, bandwidth, conversion, or noise without parsed solver output.",
        ),
    )


def execute_josephsoncircuits(
    prepared: SimulationResult,
    *,
    executable: str | None = None,
    timeout_seconds: int = 600,
) -> SimulationResult:
    """Run the prepared Julia driver when Julia is available."""
    if prepared.output_dir is None:
        return SimulationResult(
            status="failed",
            solver="JosephsonCircuits.jl",
            readiness_level=prepared.readiness_level,
            reason="No output directory was attached to the prepared run.",
            artifacts=dict(prepared.artifacts),
            warnings=prepared.warnings,
        )
    julia = discover_julia(executable)
    if julia is None:
        return SimulationResult(
            status="skipped",
            solver="JosephsonCircuits.jl",
            readiness_level=prepared.readiness_level,
            reason="Julia executable not found; returning SKIPPED_SOLVER_ABSENT.",
            output_dir=prepared.output_dir,
            artifacts=dict(prepared.artifacts),
            warnings=prepared.warnings,
        )
    driver = Path(prepared.artifacts.get("driver", ""))
    if not driver.is_file():
        return SimulationResult(
            status="failed",
            solver="JosephsonCircuits.jl",
            readiness_level=prepared.readiness_level,
            reason="Prepared Julia driver is missing.",
            output_dir=prepared.output_dir,
            artifacts=dict(prepared.artifacts),
            warnings=prepared.warnings,
        )
    project = resolve_julia_project(executable=executable)
    command = [julia]
    extra_args = os.environ.get("TEXTLAYOUT_JOSEPHSONCIRCUITS_JULIA_ARGS", "")
    if extra_args:
        # Escape hatch for constrained machines, e.g.
        # TEXTLAYOUT_JOSEPHSONCIRCUITS_JULIA_ARGS="--compiled-modules=no"
        # to skip .ji precompilation and JIT only the called methods.
        command.extend(extra_args.split())
    if project is not None:
        command.append(f"--project={project}")
    command.append(driver.name)
    prefix = resolve_install_prefix(executable)
    depot = prefix / "depot"
    saved_env: dict[str, str | None] = {}
    if depot.is_dir():
        for key, value in (
            ("JULIA_DEPOT_PATH", str(depot)),
            ("JULIA_PROJECT", str(project) if project is not None else None),
        ):
            if value is None:
                continue
            saved_env[key] = os.environ.get(key)
            os.environ[key] = value
    try:
        completed = run_subprocess(
            command,
            cwd=Path(prepared.output_dir),
            timeout_seconds=timeout_seconds,
            log_prefix="josephsoncircuits",
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        artifacts = dict(prepared.artifacts)
        if isinstance(exc, subprocess.TimeoutExpired):
            artifacts.update(
                solver_stdout=str(Path(prepared.output_dir) / "josephsoncircuits.stdout.txt"),
                solver_stderr=str(Path(prepared.output_dir) / "josephsoncircuits.stderr.txt"),
            )
        return SimulationResult(
            status="failed",
            solver="JosephsonCircuits.jl",
            readiness_level=prepared.readiness_level,
            reason=f"JosephsonCircuits.jl subprocess failed: {exc}",
            output_dir=prepared.output_dir,
            artifacts=artifacts,
            warnings=prepared.warnings,
        )
    finally:
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    result_name = prepared.artifacts.get("result_file", RESULT_FILE)
    result = Path(prepared.output_dir) / result_name
    artifacts = {
        **prepared.artifacts,
        "solver_stdout": str(completed.stdout_path),
        "solver_stderr": str(completed.stderr_path),
    }
    if completed.returncode != 0 or not result.is_file() or result.stat().st_size == 0:
        return SimulationResult(
            status="failed",
            solver="JosephsonCircuits.jl",
            readiness_level=prepared.readiness_level,
            reason=f"Julia exited {completed.returncode} without a non-empty solver result.",
            output_dir=prepared.output_dir,
            artifacts=artifacts,
            warnings=prepared.warnings,
            command=completed.command,
            return_code=completed.returncode,
            runtime_seconds=completed.runtime_seconds,
        )
    try:
        payload = json.loads(result.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return SimulationResult(
            status="failed",
            solver="JosephsonCircuits.jl",
            readiness_level=prepared.readiness_level,
            reason=f"Julia driver produced an invalid result document: {exc}",
            output_dir=prepared.output_dir,
            artifacts={**artifacts, "result": str(result)},
            warnings=prepared.warnings,
            command=completed.command,
            return_code=completed.returncode,
            runtime_seconds=completed.runtime_seconds,
        )
    executed_statuses = {"SOLVER_EXECUTED", "executed"}
    if (
        not isinstance(payload, dict)
        or payload.get("status") not in executed_statuses
        or payload.get("solver_executed") is not True
    ):
        status = payload.get("status") if isinstance(payload, dict) else type(payload).__name__
        return SimulationResult(
            status="failed",
            solver="JosephsonCircuits.jl",
            readiness_level=prepared.readiness_level,
            reason=(
                "JosephsonCircuits.jl driver did not execute a nonlinear solve; "
                f"result status was {status!r}. Prepared handoffs are not solver evidence."
            ),
            output_dir=prepared.output_dir,
            artifacts={**artifacts, "result": str(result)},
            warnings=prepared.warnings,
            command=completed.command,
            return_code=completed.returncode,
            runtime_seconds=completed.runtime_seconds,
        )
    # Convergence gate: the package's Newton solver has no residual or
    # solver-info object on its result; its only non-convergence signal is
    # a @warn on the solver stderr ("Solver did not converge after maximum
    # iterations"). A run whose stderr carries that warning did not
    # converge, even though hbsolve returned a result document.
    try:
        stderr_text = completed.stderr_path.read_text(encoding="utf-8", errors="ignore")
    except OSError as exc:
        return SimulationResult(
            status="failed",
            solver="JosephsonCircuits.jl",
            readiness_level=prepared.readiness_level,
            reason=f"JosephsonCircuits.jl solver stderr unreadable; cannot evidence convergence: {exc}",
            output_dir=prepared.output_dir,
            artifacts={**artifacts, "result": str(result)},
            warnings=prepared.warnings,
            command=completed.command,
            return_code=completed.returncode,
            runtime_seconds=completed.runtime_seconds,
        )
    if NONCONVERGENCE_WARNING in stderr_text:
        return SimulationResult(
            status="failed",
            solver="JosephsonCircuits.jl",
            readiness_level=prepared.readiness_level,
            reason=(
                "JosephsonCircuits.jl nonlinear solve did not converge "
                "(solver stderr reports the maximum-iterations warning)."
            ),
            output_dir=prepared.output_dir,
            artifacts={**artifacts, "result": str(result)},
            warnings=prepared.warnings,
            command=completed.command,
            return_code=completed.returncode,
            runtime_seconds=completed.runtime_seconds,
        )
    return SimulationResult(
        status="executed",
        solver="JosephsonCircuits.jl",
        readiness_level=3,
        reason="JosephsonCircuits.jl subprocess produced a non-empty result file.",
        output_dir=prepared.output_dir,
        artifacts={**artifacts, "result": str(result)},
        warnings=prepared.warnings,
        command=completed.command,
        return_code=completed.returncode,
        runtime_seconds=completed.runtime_seconds,
    )


class JosephsonCircuitsAdapter:
    """Minimal adapter object used by registry checks and future workflows."""

    name = "JosephsonCircuits.jl"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_julia(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return self.discover(explicit) is not None

    def prepare(self, circuit: dict[str, Any], output_dir: str | Path) -> SimulationResult:
        return prepare_jpa_netlist(circuit, output_dir)

    def prepare_harmonic_balance(
        self, spec: dict[str, Any], output_dir: str | Path
    ) -> SimulationResult:
        return prepare_harmonic_balance(spec, output_dir)

    def execute(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return execute_josephsoncircuits(
            prepared, executable=executable, timeout_seconds=timeout_seconds
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        """Execute a prepared harmonic-balance run and parse its result."""
        executed = self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)
        if not executed.solver_executed:
            return executed
        result_name = executed.artifacts.get("result_file", RESULT_FILE)
        if result_name != HB_RESULT_FILE or executed.output_dir is None:
            return executed
        try:
            quantities = parse_hb_result(Path(executed.output_dir) / HB_RESULT_FILE)
        except ValueError as exc:
            return SimulationResult(
                status="failed",
                solver=executed.solver,
                readiness_level=executed.readiness_level,
                reason=f"JosephsonCircuits.jl result failed parsing gates: {exc}",
                output_dir=executed.output_dir,
                artifacts=dict(executed.artifacts),
                warnings=executed.warnings,
                command=executed.command,
                return_code=executed.return_code,
                runtime_seconds=executed.runtime_seconds,
                solver_version=executed.solver_version,
            )
        quantities = dict(quantities)
        # execute() already rejected any run whose solver stderr carries the
        # package's non-convergence warning, and parse_hb_result gated the
        # commutation-relation error, so a parsed result is converged.
        quantities["converged"] = True
        return SimulationResult(
            status="executed",
            solver=executed.solver,
            readiness_level=3,
            reason="JosephsonCircuits.jl harmonic-balance result parsed and gated.",
            output_dir=executed.output_dir,
            artifacts=dict(executed.artifacts),
            extracted_quantities=quantities,
            warnings=executed.warnings,
            command=executed.command,
            return_code=executed.return_code,
            runtime_seconds=executed.runtime_seconds,
            solver_version=quantities.get("solver_version"),
        )

    def parse(self, output: Path) -> dict[str, Any]:
        return parse_hb_result(output)

    def verify(self, result: SimulationResult) -> bool:
        if not result.solver_executed or result.output_dir is None:
            return False
        try:
            parse_hb_result(Path(result.output_dir) / HB_RESULT_FILE)
        except (ValueError, OSError):
            return False
        stderr_path = result.artifacts.get("solver_stderr")
        if not stderr_path:
            return False
        try:
            stderr_text = Path(stderr_path).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return False
        return NONCONVERGENCE_WARNING not in stderr_text

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        return {
            "schema": "textlayout.josephsoncircuits-evidence.v1",
            "solver": result.solver,
            "solver_version": result.solver_version,
            "status": result.status,
            "solver_executed": result.solver_executed,
            "extracted_quantities": dict(result.extracted_quantities),
            "target_comparison": result.target_comparison,
            "artifacts": dict(result.artifacts),
        }


# ---------------------------------------------------------------------------
# Harmonic-balance path (typed C/L/M/JJ/pump/port mapper, §7 of
# docs/integrations/josephsoncircuits.md)
# ---------------------------------------------------------------------------

_HB_COMPONENT_PREFIXES = ("P", "R", "C", "L", "Lj", "K")


def validate_hb_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """Validate a harmonic-balance spec; return a normalized copy.

    Raises ``ValueError`` with a specific reason for any malformed field.
    No defaults are invented: frequencies, pump, sources, harmonics, and
    the circuit must all be present and finite.
    """
    if not isinstance(spec, dict):
        raise ValueError("harmonic-balance spec must be a JSON object")
    if spec.get("schema") != HB_SCHEMA:
        raise ValueError(f"spec schema must be {HB_SCHEMA!r}")
    circuit = spec.get("circuit")
    if not isinstance(circuit, list) or not circuit:
        raise ValueError("spec circuit must be a non-empty list of components")
    normalized_circuit: list[dict[str, Any]] = []
    for entry in circuit:
        if not isinstance(entry, dict):
            raise ValueError("circuit entries must be objects")
        name = entry.get("name")
        node1 = entry.get("node1")
        node2 = entry.get("node2")
        value = entry.get("value")
        if not isinstance(name, str) or not any(
            name.startswith(prefix) for prefix in _HB_COMPONENT_PREFIXES
        ):
            raise ValueError(f"circuit component name {name!r} has no known prefix")
        if not isinstance(node1, str) or not isinstance(node2, str):
            raise ValueError(f"circuit component {name!r} needs string node1/node2")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"circuit component {name!r} needs a numeric value")
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError(f"circuit component {name!r} value must be finite")
        normalized_circuit.append(
            {"name": name, "node1": node1, "node2": node2, "value": float(value)}
        )
    frequencies = spec.get("frequencies_hz")
    if (
        not isinstance(frequencies, list)
        or not frequencies
        or any(
            isinstance(f, bool)
            or not isinstance(f, (int, float))
            or not math.isfinite(f)
            or f <= 0
            for f in frequencies
        )
    ):
        raise ValueError(
            "frequencies_hz must be a non-empty list of positive finite numbers"
        )
    pump = spec.get("pump_frequencies_hz")
    if (
        not isinstance(pump, list)
        or not pump
        or any(
            isinstance(f, bool)
            or not isinstance(f, (int, float))
            or not math.isfinite(f)
            or f <= 0
            for f in pump
        )
    ):
        raise ValueError(
            "pump_frequencies_hz must be a non-empty list of positive finite numbers"
        )
    sources = spec.get("sources")
    if not isinstance(sources, list) or not sources:
        raise ValueError("sources must be a non-empty list")
    normalized_sources: list[dict[str, Any]] = []
    for source in sources:
        if not isinstance(source, dict):
            raise ValueError("sources must be objects")
        mode = source.get("mode")
        port = source.get("port")
        current = source.get("current_a")
        if (
            not isinstance(mode, list)
            or not mode
            or any(not isinstance(m, int) for m in mode)
            or not isinstance(port, int)
            or isinstance(current, bool)
            or not isinstance(current, (int, float))
            or not math.isfinite(current)
        ):
            raise ValueError(
                "each source needs integer mode list, integer port, finite numeric current_a"
            )
        normalized_sources.append(
            {"mode": [int(m) for m in mode], "port": port, "current_a": float(current)}
        )
    for key in ("n_pump_harmonics", "n_modulation_harmonics"):
        harmonics = spec.get(key)
        if (
            not isinstance(harmonics, list)
            or not harmonics
            or any(not isinstance(h, int) or h < 1 for h in harmonics)
        ):
            raise ValueError(f"{key} must be a non-empty list of positive integers")
    s_params = spec.get("s_parameters", [])
    if not isinstance(s_params, list):
        raise ValueError("s_parameters must be a list")
    normalized_s: list[dict[str, Any]] = []
    for entry in s_params:
        if not isinstance(entry, dict):
            raise ValueError("s_parameters entries must be objects")
        for field in ("output_mode", "input_mode"):
            if (
                not isinstance(entry.get(field), list)
                or not entry[field]
                or any(not isinstance(m, int) for m in entry[field])
            ):
                raise ValueError(f"s_parameters entry needs integer {field} list")
        for field in ("output_port", "input_port"):
            if not isinstance(entry.get(field), int):
                raise ValueError(f"s_parameters entry needs integer {field}")
        label = entry.get("label")
        if not isinstance(label, str) or not label:
            raise ValueError("s_parameters entries need a non-empty label")
        normalized_s.append(
            {
                "output_mode": [int(m) for m in entry["output_mode"]],
                "output_port": entry["output_port"],
                "input_mode": [int(m) for m in entry["input_mode"]],
                "input_port": entry["input_port"],
                "label": label,
            }
        )
    return {
        "schema": HB_SCHEMA,
        "circuit": normalized_circuit,
        "frequencies_hz": [float(f) for f in frequencies],
        "pump_frequencies_hz": [float(f) for f in pump],
        "sources": normalized_sources,
        "n_pump_harmonics": [int(h) for h in spec["n_pump_harmonics"]],
        "n_modulation_harmonics": [int(h) for h in spec["n_modulation_harmonics"]],
        "s_parameters": normalized_s,
    }


_HB_DRIVER_TEMPLATE = r"""
# Generated by textlayout.solvers.josephsoncircuits.prepare_harmonic_balance.
# Runs a typed harmonic-balance problem with JosephsonCircuits.jl and writes
# josephsoncircuits_hb_result.json + josephsoncircuits_hb_sparameters.csv.
# It never substitutes an analytic gain formula for a solver result.
using JosephsonCircuits
using JSON3
using Pkg

const SPEC_FILE = "josephsoncircuits_hb_spec.json"
const RESULT_FILE = "josephsoncircuits_hb_result.json"
const SPARAM_FILE = "josephsoncircuits_hb_sparameters.csv"

function fail(reason)
    open(RESULT_FILE, "w") do io
        JSON3.pretty(io, Dict(
            "status" => "FAILED",
            "solver_executed" => false,
            "solver" => "JosephsonCircuits.jl",
            "reason" => reason,
        ))
        write(io, "\n")
    end
    exit(1)
end

spec = JSON3.read(read(SPEC_FILE, String))
version = string(Pkg.dependencies()[Base.UUID("23a5dba6-321f-4fcf-be1e-689e290df087")].version)

circuit = Tuple{String,String,String,Float64}[]
for entry in spec["circuit"]
    push!(circuit, (String(entry["name"]), String(entry["node1"]), String(entry["node2"]), Float64(entry["value"])))
end
ws = 2 * pi .* Float64.(spec["frequencies_hz"])
wp = Tuple(2 * pi .* Float64.(spec["pump_frequencies_hz"]))
sources = [(
    mode = Tuple(Int.(s["mode"])),
    port = Int(s["port"]),
    current = Float64(s["current_a"]),
) for s in spec["sources"]]
nmod = Tuple(Int.(spec["n_modulation_harmonics"]))
npump = Tuple(Int.(spec["n_pump_harmonics"]))

result = try
    hbsolve(ws, wp, sources, nmod, npump, circuit, Dict{String,Float64}();
        ftol = __HB_FTOL__, iterations = __HB_MAX_ITERATIONS__)
catch err
    fail("hbsolve raised $(typeof(err)): $(sprint(showerror, err))")
end

# Convergence evidence (see the HB_FTOL comment in the adapter: the package
# exposes no residual or solver-info object). hbsolve returned without
# throwing, and the linearized commutation relation CM must stay ~1
# (upstream plots 1 .- CM as the commutation-relation error). max_cm_error
# is the largest |1 - CM| over every requested S-parameter output (mode,
# port) and frequency. A non-converged Newton solve is additionally caught
# from the solver stderr by the adapter (the package @warns on it).
maxcmerror = try
    worst = 0.0
    for entry in spec["s_parameters"]
        cm = result.linearized.CM(
            Tuple(Int.(entry["output_mode"])), Int(entry["output_port"]), :)
        worst = max(worst, maximum(abs.(1 .- cm)))
    end
    worst
catch err
    fail("could not read linearized commutation relation: $(sprint(showerror, err))")
end

freqs_hz = Float64.(spec["frequencies_hz"])
sparams = Dict{String,Any}()
for entry in spec["s_parameters"]
    label = String(entry["label"])
    values = result.linearized.S(
        outputmode = Tuple(Int.(entry["output_mode"])),
        outputport = Int(entry["output_port"]),
        inputmode = Tuple(Int.(entry["input_mode"])),
        inputport = Int(entry["input_port"]),
        freqindex = :,
    )
    sparams[label] = Dict(
        "real" => [real(v) for v in values],
        "imag" => [imag(v) for v in values],
        # dB floor: an exactly-zero S-parameter has magnitude -Inf dB,
        # which is not JSON-safe; clamp |S|^2 at HB_DB_FLOOR_MAG2
        # (-300 dB) while real/imag keep the exact zero.
        "db" => [10 * log10(max(abs2(v), __HB_DB_FLOOR_MAG2__)) for v in values],
    )
end

open(SPARAM_FILE, "w") do io
    header = ["freq_hz"]
    for label in keys(sparams)
        push!(header, label * "_re", label * "_im", label * "_db")
    end
    println(io, join(header, ","))
    for i in eachindex(freqs_hz)
        row = [string(freqs_hz[i])]
        for label in keys(sparams)
            push!(row, string(sparams[label]["real"][i]), string(sparams[label]["imag"][i]), string(sparams[label]["db"][i]))
        end
        println(io, join(row, ","))
    end
end

open(RESULT_FILE, "w") do io
    JSON3.pretty(io, Dict(
        "status" => "SOLVER_EXECUTED",
        "solver_executed" => true,
        "solver" => "JosephsonCircuits.jl",
        "solver_version" => version,
        "hbsolve_completed" => true,
        "ftol" => __HB_FTOL__,
        "max_iterations" => __HB_MAX_ITERATIONS__,
        "max_cm_error" => maxcmerror,
        "frequencies_hz" => freqs_hz,
        "s_parameters" => sparams,
    ))
    write(io, "\n")
end
println("JosephsonCircuits.jl harmonic balance done: max_cm_error=$(maxcmerror), ftol=$(__HB_FTOL__)")
"""


def prepare_harmonic_balance(
    spec: dict[str, Any],
    output_dir: str | Path,
) -> SimulationResult:
    """Write a typed harmonic-balance spec + Julia driver for execution.

    The driver runs ``hbsolve`` and records the commutation-relation
    self-consistency error; the non-convergence warning is checked from
    the solver stderr at execution time. It never writes a gain number
    without a solve.
    """
    normalized = validate_hb_spec(spec)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    spec_path = out / HB_SPEC_FILE
    driver = out / HB_DRIVER_FILE
    spec_path.write_text(json.dumps(normalized, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    driver_text = (
        _HB_DRIVER_TEMPLATE.replace("__HB_FTOL__", repr(HB_FTOL))
        .replace("__HB_MAX_ITERATIONS__", repr(HB_MAX_ITERATIONS))
        .replace("__HB_DB_FLOOR_MAG2__", repr(HB_DB_FLOOR_MAG2))
    )
    driver.write_text(driver_text.lstrip("\n"), encoding="utf-8")
    return SimulationResult(
        status="prepared",
        solver="JosephsonCircuits.jl",
        readiness_level=2,
        reason="JosephsonCircuits.jl harmonic-balance spec and driver prepared; no solver executed.",
        output_dir=out,
        artifacts={
            "spec": str(spec_path),
            "driver": str(driver),
            "result_file": HB_RESULT_FILE,
            "sparameters": str(out / HB_SPARAM_FILE),
        },
        warnings=(
            "Prepared inputs are not solver evidence.",
            "Do not claim JPA/JTWPA gain, bandwidth, conversion, or noise without parsed solver output.",
        ),
    )


def reflection_phase_crossing_ghz(
    frequencies_hz: list[float], real: list[float], imag: list[float]
) -> list[float]:
    """Frequencies where the S11 reflection phase passes through +/-180 deg.

    For a lossless one-port resonator the reflection magnitude is ~1
    everywhere (|S11| in dB is floating-point roundoff, not a resolvable
    dip), but the reflection phase swings through the full circle and
    passes through +/-180 deg at the resonance, where the input
    susceptance vanishes and the input impedance is real. A phase wrap
    between adjacent samples (a jump of more than 180 deg) marks that
    crossing; linear interpolation of the unwrapped phase locates it.
    Returns the crossing frequencies in GHz (usually exactly one).
    Raises ``ValueError`` if the inputs are empty or mismatched.
    """
    if not frequencies_hz or len(frequencies_hz) != len(real) or len(real) != len(imag):
        raise ValueError("phase crossing needs non-empty, equal-length inputs")
    phase = [math.degrees(math.atan2(i, r)) for r, i in zip(real, imag)]
    crossings: list[float] = []
    for k in range(len(phase) - 1):
        p0, p1 = phase[k], phase[k + 1]
        if abs(p1 - p0) <= 180.0:
            continue
        # Wrap: unwrap p1 into p0's branch and find the +/-180 deg line.
        if p0 < 0.0:
            p1_unwrapped = p1 - 360.0
            target = -180.0
        else:
            p1_unwrapped = p1 + 360.0
            target = 180.0
        if (p0 - target) * (p1_unwrapped - target) > 0:
            continue
        frac = (target - p0) / (p1_unwrapped - p0)
        f0 = frequencies_hz[k] / 1e9
        f1 = frequencies_hz[k + 1] / 1e9
        crossings.append(f0 + frac * (f1 - f0))
    return crossings


def parse_hb_result(path: str | Path) -> dict[str, Any]:
    """Parse and gate a harmonic-balance result document.

    Gates: ``SOLVER_EXECUTED`` + ``solver_executed`` marker, pinned solver
    version, hbsolve completed with the pinned ftol / max-iterations, a
    finite commutation-relation error within ``MAX_CM_ERROR``, finite
    S-parameters at every requested frequency. Convergence itself (no
    non-convergence warning on the solver stderr) is checked in
    execute_josephsoncircuits / JosephsonCircuitsAdapter.run, not here:
    this function gates only the result document, so its output carries
    no ``converged`` key.
    Raises ``ValueError`` on any failed gate.
    """
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"harmonic-balance result unreadable: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("harmonic-balance result must be a JSON object")
    if payload.get("status") != "SOLVER_EXECUTED" or payload.get("solver_executed") is not True:
        raise ValueError(f"result status {payload.get('status')!r} is not a solver-executed record")
    version = payload.get("solver_version")
    if version != PINNED_PACKAGE_VERSION:
        raise ValueError(
            f"solver version {version!r} does not match pinned {PINNED_PACKAGE_VERSION!r}"
        )
    if payload.get("hbsolve_completed") is not True:
        raise ValueError("hbsolve did not complete")
    ftol = payload.get("ftol")
    max_iterations = payload.get("max_iterations")
    if ftol != HB_FTOL or max_iterations != HB_MAX_ITERATIONS:
        raise ValueError(
            f"hbsolve settings ftol={ftol!r} max_iterations={max_iterations!r} "
            f"do not match pinned {HB_FTOL!r} / {HB_MAX_ITERATIONS!r}"
        )
    cm_error = payload.get("max_cm_error")
    if (
        not isinstance(cm_error, (int, float))
        or cm_error != cm_error
        or abs(cm_error) == float("inf")
    ):
        raise ValueError("result carries no finite commutation-relation error")
    if abs(float(cm_error)) > MAX_CM_ERROR:
        raise ValueError(
            f"commutation-relation error {float(cm_error):.3e} exceeds bound "
            f"{MAX_CM_ERROR:.0e}; the linearized solve is not self-consistent"
        )
    frequencies = payload.get("frequencies_hz")
    s_params = payload.get("s_parameters")
    if (
        not isinstance(frequencies, list)
        or not frequencies
        or not isinstance(s_params, dict)
        or not s_params
    ):
        raise ValueError("result carries no frequencies or S-parameters")
    count = len(frequencies)
    parsed: dict[str, Any] = {
        "solver": "JosephsonCircuits.jl",
        "solver_version": version,
        "hbsolve_completed": True,
        "ftol": float(ftol),
        "max_iterations": int(max_iterations),
        "max_cm_error": float(cm_error),
        "frequencies_hz": [float(f) for f in frequencies],
        "s_parameters_db": {},
        "s_parameters": {},
    }
    for label, entry in s_params.items():
        if not isinstance(entry, dict):
            raise ValueError(f"S-parameter {label!r} is not an object")
        for field in ("real", "imag", "db"):
            values = entry.get(field)
            if (
                not isinstance(values, list)
                or len(values) != count
                or any(
                    not isinstance(v, (int, float)) or v != v or abs(v) == float("inf")
                    for v in values
                )
            ):
                raise ValueError(
                    f"S-parameter {label!r} field {field!r} is not finite over all frequencies"
                )
        parsed["s_parameters_db"][label] = [float(v) for v in entry["db"]]
        parsed["s_parameters"][label] = {
            "real": [float(v) for v in entry["real"]],
            "imag": [float(v) for v in entry["imag"]],
            "db": [float(v) for v in entry["db"]],
        }
    return parsed
