"""Palace 0.17 AMR quarter-wave benchmark with domain-convergence sweeps.

This is the executable workflow behind ``textlayout simulate palace-resonator``.
It replaces the three unrelated global Gmsh meshes with Palace's native
solution-based adaptive mesh refinement, tracks the resonator mode across AMR
iterations by frequency continuity and regional energy distribution, and runs
four independent computational-domain sweeps. Every quantity written here is
parsed from Palace-owned output; nothing is synthesised.

Output layout (all under one ``--out`` directory)::

    toolchain.json          solver + mesh runtime identity
    fem_model.json          the typed FEM IR the meshes and configs project
    resolved_configs/       Palace's own fully-resolved configuration sidecars
    base_mesh/              the single validated simplex mesh + the AMR run
    amr/iteration_XX/       Palace-owned outputs and parsed metrics per iteration
    domain_sweeps/          vacuum/substrate/package/lateral sweeps
    mode_tracking.json      match scores and margins across AMR iterations
    convergence.json        every gate and the resulting honest status
    canonical_evidence.json the repository's existing CanonicalEvidence schema
    report.md               human-readable summary
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.canonical import (
    ArtifactDependency,
    CanonicalEvidence,
    ConvergenceMetrics,
    ErrorClass,
    SanityCheck,
    compute_evidence_id,
    sha256_file,
    sha256_json,
    write_canonical,
)
from textlayout.evidence.contract import EvidenceStatus
from textlayout.fem import FEMModel
from textlayout.fem.gmsh_physical import GmshMeshResult, mesh_quarter_wave
from textlayout.generators.resonator import QuarterWaveResonatorGenerator
from textlayout.knowledge.technology_library import default_technology_library
from textlayout.simulation.resource_sampler import (
    MemorySampler,
    decide_process_count,
    evaluate_resource_budget,
    palace_reported_peak_memory_mb,
    read_memory_budget,
)
from textlayout.simulation.palace_verification import (
    DomainSweepPoint,
    PalaceAMRLevel,
    PalaceVerificationStudy,
    SensitivitySweep,
    SweepCategory,
    VerificationGate,
    assess_palace_verification,
)
from textlayout.solvers.palace.capability import capability_report, detect_palace
from textlayout.solvers.palace.atomic_stages import (
    complete_atomic_stage,
    fail_atomic_stage,
    fail_unfinished_atomic_stages,
    read_atomic_stage,
    start_atomic_stage,
)
from textlayout.solvers.palace.config import (
    DomainExtents,
    build_eigenmode_config,
    load_quarter_wave_layout,
    quarter_wave_fem_model,
    write_config,
    write_json,
)
from textlayout.solvers.palace.diagnostic import classify_retained_modes
from textlayout.solvers.palace.global_assignment import (
    assign_modes_globally,
    AssignmentModeSignature,
    PairMac,
)
from textlayout.solvers.palace.models import (
    Eigenmode,
    FieldOverlapResult,
    ModeFieldData,
    PalaceCapability,
    PalaceOutputError,
    PalaceRun,
    MaterialOverlapMap,
    PalaceBoundedAMRPolicy,
)
from textlayout.solvers.palace.mode_classification import select_target_mode
from textlayout.solvers.palace.overlap import (
    build_material_overlap_map,
    centroid_projected_energy_mac,
    reference_interpolated_energy_mac,
    reference_quadrature_energy_mac,
    reconstruct_field_energy_j,
    quarter_wave_longitudinal_sanity,
)
from textlayout.solvers.palace.parser import (
    nearest_node_sampled_mac,
    parse_eigenmodes,
    parse_global_error_indicator,
    parse_mode_fields,
    field_artifact_files,
)
from textlayout.solvers.palace.runner import build_command, run_palace
from textlayout.solvers.palace.retention import (
    FieldRetentionPolicy,
    apply_field_retention,
)
from textlayout.solvers.palace.stages import (
    StageName,
    StageRecord,
    relative_hashes,
    status_report,
    write_stage_record,
)

REQUIRED_PALACE_VERSION = "0.17.0"
PARSER = "textlayout.solvers.palace.parser.parse_eigenmodes"
PARSER_VERSION = "1"
PeakMemory = dict[str, int | float | None]

#: Numerical-domain sweeps vary computational truncation only; the physics
#: must not depend on them, so they gate numerical-domain convergence.
DEFAULT_NUMERICAL_SWEEP_VALUES: dict[str, tuple[float, ...]] = {
    "vacuum_or_air_margin": (250.0, 300.0, 350.0),
    "upper_boundary_distance": (400.0, 450.0, 500.0),
    "lateral_boundary_margin": (75.0, 100.0, 125.0),
}

#: Physical sensitivity studies vary the real device or stack; the frequency
#: is expected to move, and these never gate numerical convergence.
DEFAULT_PHYSICAL_SWEEP_VALUES: dict[str, tuple[float, ...]] = {
    "substrate_thickness": (250.0, 300.0, 350.0),
    "substrate_permittivity": (11.0, 11.45, 11.9),
}

#: Who owns each physical parameter and what kind of uncertainty it carries.
PHYSICAL_PARAMETER_METADATA: dict[str, dict[str, str]] = {
    "substrate_thickness": {
        "owner": "PDK",
        "uncertainty_kind": "physical",
        "unit": "um",
        "note": "wafer thickness tolerance; a real device parameter, not a truncation choice",
    },
    "substrate_permittivity": {
        "owner": "PDK",
        "uncertainty_kind": "physical",
        "unit": "relative",
        "note": "silicon epsilon_r assumption; same mesh, config-only variation",
    },
}

#: Parameters the current model cannot vary; reported honestly as unsupported.
UNSUPPORTED_PHYSICAL_PARAMETERS: dict[str, str] = {
    "metal_thickness": "metal is modelled as an infinitely thin PEC sheet",
    "kinetic_inductance": "no London-depth/kinetic-inductance surface model is configured",
    "package_height": (
        "the PEC lid is used as a numerical truncation boundary in this study, "
        "so its distance is swept as upper_boundary_distance instead"
    ),
}


class AMRSettings(BaseModel):
    """Palace-native AMR controls held fixed across the whole study."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tolerance: float = Field(default=1e-4, gt=0, lt=1)
    max_iterations: int = Field(default=5, ge=1)
    update_fraction: float = Field(default=0.7, gt=0, lt=1)
    nonconformal: bool = False
    max_dofs: int | None = Field(default=1_500_000, gt=0)
    bounded_policy: PalaceBoundedAMRPolicy | None = None

    def refinement_config(self) -> dict[str, Any]:
        config: dict[str, Any] = {
            "Tol": self.tolerance,
            "MaxIts": self.max_iterations,
            "UpdateFraction": self.update_fraction,
            "Nonconformal": self.nonconformal,
            "SaveAdaptIterations": True,
            "SaveAdaptMesh": True,
        }
        if self.max_dofs is not None:
            config["MaxSize"] = self.max_dofs
        if self.bounded_policy is not None:
            config.update(self.bounded_policy.refinement_config())
        return config


class AMRIterationRecord(BaseModel):
    """Parsed, Palace-owned observables for one accepted AMR iteration."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tag: str
    palace_iteration: int = Field(ge=1)
    element_count: int = Field(gt=0)
    degrees_of_freedom: int = Field(gt=0)
    polynomial_order: int = Field(ge=1)
    candidate_frequencies_ghz: list[float]
    tracked_mode_index: int | None = None
    tracked_frequency_ghz: float | None = None
    global_error_indicator_percent: float = Field(ge=0)
    electric_energy_by_region: dict[str, float]
    magnetic_energy_by_region: dict[str, float]
    substrate_participation: float = Field(ge=0, le=1)
    vacuum_participation: float = Field(ge=0, le=1)
    electric_energy_j: float
    magnetic_energy_j: float
    energy_normalization_error_percent: float = Field(ge=0)
    cumulative_runtime_seconds: float | None = None
    runtime_seconds: float | None = None
    resolved_config_sha256: str
    output_file_hashes: dict[str, str]


class ModeMatch(BaseModel):
    """Identity match between adjacent AMR iterations.

    The similarity terms compare *regional energy distributions* from
    ``domain-E.csv`` — they are never true spatial field overlap.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    from_tag: str
    to_tag: str
    from_mode: int = Field(ge=1)
    to_mode: int = Field(ge=1)
    frequency_proximity: float = Field(ge=0, le=1)
    electric_regional_energy_similarity: float = Field(ge=0, le=1)
    magnetic_regional_energy_similarity: float = Field(ge=0, le=1)
    electric_field_mac: float = Field(ge=0, le=1)
    magnetic_field_mac: float = Field(ge=0, le=1)
    diagnostic_electric_centroid_mac: float = Field(default=0.0, ge=0, le=1)
    diagnostic_magnetic_centroid_mac: float = Field(default=0.0, ge=0, le=1)
    electric_mapped_volume_coverage: float = Field(default=0.0, ge=0, le=1)
    magnetic_mapped_volume_coverage: float = Field(default=0.0, ge=0, le=1)
    maximum_normalized_mapping_distance: float = Field(default=float("inf"), ge=0)
    unmapped_critical_region_count: int = Field(default=0, ge=0)
    localization_similarity: float = Field(ge=0, le=1)
    score: float = Field(ge=0, le=1)
    runner_up_score: float = Field(ge=0, le=1)
    assignment_method: str = "global_hungarian"
    global_alternative_margin: float = Field(default=0.0, ge=0)
    physical_class_match: bool = True
    nearest_competitor_mode: int | None = Field(default=None, ge=1)

    @property
    def margin(self) -> float:
        return self.score - self.runner_up_score


class SweepPointRecord(BaseModel):
    """One genuine Palace solve at a perturbed domain or physical parameter."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sweep: str
    category: SweepCategory
    value: float = Field(gt=0)
    unit: str = "um"
    extents: DomainExtents
    mesh_sha256: str
    resolved_config_sha256: str
    frequency_ghz: float = Field(gt=0)
    mode_index: int = Field(ge=1)
    substrate_participation: float = Field(ge=0, le=1)
    vacuum_participation: float = Field(ge=0, le=1)
    electric_participation_by_region: dict[str, float]
    runtime_seconds: float = Field(ge=0)
    output_file_hashes: dict[str, str]


class V017BenchmarkResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: str
    output_dir: Path
    reason: str | None = None
    evidence_path: Path | None = None
    tracked_frequency_ghz: float | None = None


class SweepExecutionPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tier: str
    global_error_indicator_percent: float = Field(ge=0)
    numerical: dict[str, tuple[float, ...]]
    physical: dict[str, tuple[float, ...]]
    reason: str


class SweepMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    low: float
    baseline: float
    high: float
    priority: int = Field(ge=0)
    expected_cost: str
    expected_physical_direction: str
    category: SweepCategory


def _sweep_metadata(
    numerical: dict[str, tuple[float, ...]], physical: dict[str, tuple[float, ...]]
) -> list[SweepMetadata]:
    priorities = {
        "upper_boundary_distance": 10,
        "lateral_boundary_margin": 20,
        "vacuum_or_air_margin": 30,
        "substrate_thickness": 40,
        "substrate_permittivity": 50,
    }
    directions = {
        "upper_boundary_distance": "larger distance should reduce lid perturbation",
        "lateral_boundary_margin": "larger margin should reduce side-boundary perturbation",
        "vacuum_or_air_margin": "larger margin should reduce open-domain truncation sensitivity",
        "substrate_thickness": "larger substrate generally increases electric loading",
        "substrate_permittivity": "larger permittivity should lower eigenfrequency",
    }
    records: list[SweepMetadata] = []
    for category, values_by_name in (
        (SweepCategory.NUMERICAL_DOMAIN, numerical),
        (SweepCategory.PHYSICAL_PARAMETER, physical),
    ):
        for name, values in values_by_name.items():
            if not values:
                continue
            ordered = sorted(values)
            records.append(
                SweepMetadata(
                    name=name,
                    low=ordered[0],
                    baseline=ordered[len(ordered) // 2],
                    high=ordered[-1],
                    priority=priorities.get(name, 1000),
                    expected_cost="one Palace AMR endpoint solve",
                    expected_physical_direction=directions.get(name, "unknown; inspect result"),
                    category=category,
                )
            )
    return sorted(records, key=lambda item: (item.priority, item.name))


def staged_sweep_plan(
    global_error_percent: float,
    numerical: dict[str, tuple[float, ...]],
    physical: dict[str, tuple[float, ...]],
) -> SweepExecutionPlan:
    if global_error_percent > 5.0:
        return SweepExecutionPlan(
            tier="no_sweeps",
            global_error_indicator_percent=global_error_percent,
            numerical={},
            physical={},
            reason="global AMR indicator exceeds 5%",
        )
    if global_error_percent > 1.0:
        candidates = [
            item
            for item in _sweep_metadata(numerical, physical)
            if item.category == SweepCategory.NUMERICAL_DOMAIN
        ]
        selected = candidates[0] if candidates else None
        pilot = {selected.name: (selected.high,)} if selected else {}
        return SweepExecutionPlan(
            tier="one_numerical_endpoint_pilot",
            global_error_indicator_percent=global_error_percent,
            numerical=pilot,
            physical={},
            reason=(
                "global AMR indicator is between 1% and 5%; selected "
                f"{selected.name}@{selected.high:g} by priority {selected.priority}"
                if selected
                else "global AMR indicator is between 1% and 5%; no numerical pilot exists"
            ),
        )
    if global_error_percent > 0.5:
        return SweepExecutionPlan(
            tier="numerical_convergence_only",
            global_error_indicator_percent=global_error_percent,
            numerical=numerical,
            physical={},
            reason="global AMR indicator is between 0.5% and 1%",
        )
    return SweepExecutionPlan(
        tier="full_promotion_assessment",
        global_error_indicator_percent=global_error_percent,
        numerical=numerical,
        physical=physical,
        reason="global AMR indicator is at or below 0.5%",
    )


class CompletedBaseAMR(BaseModel):
    """Validated pre-existing Palace base-AMR output reused during resume."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    config_path: Path
    postpro: Path
    run: PalaceRun
    peak_memory: PeakMemory
    validation: dict[str, Any]


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _git_commit(root: Path) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except OSError:
        return None
    return completed.stdout.strip() or None


def _install_record(root: Path) -> dict[str, Any] | None:
    path = root / ".tools" / "palace" / "install.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _gmsh_identity() -> dict[str, Any]:
    from textlayout.mesh.runtime import gmsh_identity

    return gmsh_identity()


def _preflight_peak_mb(root: Path) -> int | None:
    """Peak used-memory (MB) from a sibling ``*_preflight`` base-AMR run, if any.

    The reduced preflight writes ``base_mesh/peak_memory.json``; its peak is
    the best available estimate for the resource gate before the full run.
    """
    candidate = root.parent / f"{root.name}_preflight" / "base_mesh" / "peak_memory.json"
    if not candidate.is_file():
        return None
    try:
        payload = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    value = payload.get("peak_used_mb")
    return int(value) if isinstance(value, (int, float)) and value > 0 else None


def _load_existing_base_mesh(base_dir: Path) -> GmshMeshResult | None:
    metrics_path = base_dir / "mesh_metrics.json"
    mesh_path = base_dir / "quarter_wave_base.msh"
    if not metrics_path.is_file() or not mesh_path.is_file():
        return None
    metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
    recorded_hash = metrics.get("mesh_sha256")
    actual_hash = sha256_file(mesh_path)
    if recorded_hash and recorded_hash != actual_hash:
        raise PalaceOutputError(
            f"{mesh_path}: mesh hash {actual_hash} does not match mesh_metrics.json {recorded_hash}"
        )
    return GmshMeshResult(
        path=mesh_path,
        runtime_seconds=float(metrics.get("runtime_seconds", 0.0)),
        element_count=int(metrics["element_count"]),
        minimum_quality=float(metrics["minimum_quality"]),
        mean_quality=float(metrics["mean_quality"]),
    )


def _resume_base_amr(root: Path, profile: dict[str, Any]) -> bool:
    """Return whether AMR may be reused; validate before mutating retained evidence.

    A completed mesh plus an untouched solver directory permits the next stage.
    Any started/partial solve is refused, including a crash before solver output.
    Legacy directories without the pinned profile need a fresh diagnostic run.
    """
    profile_path = root / "resume_profile.json"
    if not profile_path.is_file():
        raise PalaceOutputError("resume profile missing; use a fresh output directory")
    if json.loads(profile_path.read_text(encoding="utf-8")) != profile:
        raise PalaceOutputError(
            "resume profile differs from retained inputs/settings/tool identity"
        )
    for stage in ("preflight", "base_mesh", "base_amr"):
        record_path = root / "stages" / f"{stage}.json"
        if not record_path.is_file():
            if stage == "base_amr":
                break
            raise PalaceOutputError(f"resume requires completed {stage} evidence")
        record = StageRecord.model_validate_json(record_path.read_text(encoding="utf-8"))
        if record.stage != stage or record.status not in {"complete", "reused"}:
            raise PalaceOutputError(f"resume refuses partial/inconsistent {stage} state")
        if stage == "base_amr" and record.return_code != 0:
            raise PalaceOutputError("resume refuses unsuccessful base_amr state")
        required = {
            "preflight": {"fem_model.json"},
            "base_mesh": {"base_mesh/quarter_wave_base.msh", "base_mesh/mesh_metrics.json"},
            "base_amr": set(),
        }[stage]
        if not record.output_hashes or not required.issubset(record.output_hashes):
            raise PalaceOutputError(f"resume lacks required {stage} output hashes")
        for name, digest in {**record.input_hashes, **record.output_hashes}.items():
            path = root / name
            if not path.is_file() or sha256_file(path) != digest:
                raise PalaceOutputError(f"resume {stage} artifact missing or changed: {name}")
        if stage == "base_amr":
            return True
    allowed = {"quarter_wave_base.msh", "mesh_metrics.json"}
    if any(path.name not in allowed for path in (root / "base_mesh").iterdir()):
        raise PalaceOutputError("resume refuses unrecorded/partial base_amr artifacts")
    for stage in ("solve_state_0", "adapt_mesh_0", "solve_state_1"):
        if (root / "atomic_stages" / stage).exists():
            raise PalaceOutputError("resume refuses partial atomic AMR state")
    return False


def _runtime_from_stdout(stdout_path: Path) -> float | None:
    if not stdout_path.is_file():
        return None
    text = stdout_path.read_text(encoding="utf-8", errors="replace")
    matches = re.findall(
        r"(?im)^\s*Total\s+([0-9]+(?:\.[0-9]+)?)\s+([0-9]+(?:\.[0-9]+)?)\s+([0-9]+(?:\.[0-9]+)?)\s*$",
        text,
    )
    return float(matches[-1][2]) if matches else None


def _completed_stdout(stdout_path: Path) -> bool:
    if not stdout_path.is_file():
        return False
    text = stdout_path.read_text(encoding="utf-8", errors="replace")
    return "Completed" in text and "adaptive mesh refinement" in text


def _load_peak_memory(run_dir: Path) -> PeakMemory:
    path = run_dir / "peak_memory.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return {
        str(key): value
        for key, value in data.items()
        if value is None or isinstance(value, (int, float))
    }


def validate_completed_base_amr(
    root: str | Path,
    *,
    capability: PalaceCapability | None = None,
    processes: int = 4,
    require_adapted_mesh: bool = True,
) -> CompletedBaseAMR:
    """Validate and reconstruct a completed base AMR run without rerunning it."""
    root = Path(root).resolve()
    detected = capability or detect_palace()
    if not detected.available:
        raise PalaceOutputError(detected.unavailable_reason or "Palace is unavailable")
    base_dir = root / "base_mesh"
    config_path = base_dir / "palace_amr.json"
    mesh_path = base_dir / "quarter_wave_base.msh"
    postpro = base_dir / "postpro"
    required = [
        config_path,
        mesh_path,
        postpro / "eig.csv",
        postpro / "domain-E.csv",
        postpro / "error-indicators.csv",
        postpro / "palace.json",
    ]
    missing = [path for path in required if not path.is_file()]
    if missing:
        raise PalaceOutputError(
            "completed base AMR cannot be reused; missing artifact(s): "
            + ", ".join(str(path) for path in missing)
        )
    resolved = _resolved_config(postpro)
    adapted_meshes = [
        (path.resolve() if path.is_symlink() else path) for path in postpro.rglob("*.mesh")
    ]
    adapted_meshes = [path for path in adapted_meshes if path.is_file()]
    raw_adapted = root / "raw" / "final_adapted.mesh"
    if require_adapted_mesh and not adapted_meshes and not raw_adapted.is_file():
        raise PalaceOutputError(
            "completed base AMR cannot be reused; no Palace adapted mesh was retained"
        )
    modes = parse_eigenmodes(postpro / "eig.csv")
    _ = parse_global_error_indicator(postpro / "error-indicators.csv")
    if not _completed_stdout(base_dir / "palace.stdout.txt"):
        raise PalaceOutputError(
            "completed base AMR cannot be reused; retained stdout does not contain "
            "Palace's AMR completion line"
        )
    install = _install_record(Path(__file__).resolve().parents[4]) or {}
    install_hash = install.get("palace_executable_sha256")
    if install_hash and detected.executable_sha256 and install_hash != detected.executable_sha256:
        raise PalaceOutputError(
            "completed base AMR cannot be reused; executable hash "
            f"{detected.executable_sha256} does not match install.json {install_hash}"
        )
    command = build_command(detected, config_path, cwd=base_dir, processes=processes)
    runtime = _runtime_from_stdout(base_dir / "palace.stdout.txt") or 0.0
    resource_summary = base_dir / "resource_summary.json"
    if not resource_summary.is_file():
        raise PalaceOutputError("completed base AMR has no process resource summary")
    resource = json.loads(resource_summary.read_text(encoding="utf-8"))
    if resource.get("termination_reason") is not None:
        raise PalaceOutputError(
            f"completed base AMR has termination reason {resource['termination_reason']}"
        )
    if resource.get("orphan_processes_remaining") is not False:
        raise PalaceOutputError("completed base AMR did not verify orphan-free completion")
    peak_memory = _load_peak_memory(base_dir)
    palace_peak = palace_reported_peak_memory_mb(
        (base_dir / "palace.stdout.txt").read_text(encoding="utf-8", errors="replace")
    )
    observed_group = resource.get("observed_process_group_peak_rss_bytes")
    if isinstance(observed_group, int):
        peak_memory["observed_process_group_peak_rss_mb"] = observed_group / 1024**2
    peak_memory["palace_reported_peak_memory_mb"] = palace_peak
    write_json(peak_memory, base_dir / "peak_memory.json")
    output_files = [
        postpro / "eig.csv",
        postpro / "domain-E.csv",
        postpro / "error-indicators.csv",
        postpro / "palace.json",
        resolved,
        base_dir / "palace.stdout.txt",
        base_dir / "palace.stderr.txt",
        resource_summary,
        *(adapted_meshes[-1:] or ([raw_adapted] if raw_adapted.is_file() else [])),
    ]
    run = PalaceRun(
        command=command,
        return_code=0,
        runtime_seconds=runtime,
        stdout_path=base_dir / "palace.stdout.txt",
        stderr_path=base_dir / "palace.stderr.txt",
        output_dir=base_dir,
        resource_summary_path=resource_summary,
        input_file_hashes=relative_hashes([config_path, mesh_path], base_dir),
        output_file_hashes=relative_hashes(output_files, root),
    )
    validation = {
        "schema": "textlayout.palace-base-amr-validation.v1",
        "validated_at": _timestamp(),
        "return_code": 0,
        "return_code_basis": (
            "reconstructed from completed Palace stdout, parseable required outputs, "
            "and an orphan-free process resource summary"
        ),
        "modes_ghz": [mode.frequency_ghz for mode in modes],
        "resolved_config": str(resolved),
        "adapted_mesh": (
            str(adapted_meshes[-1])
            if adapted_meshes
            else (str(raw_adapted) if raw_adapted.is_file() else None)
        ),
        "executable_sha256": detected.executable_sha256,
        "install_executable_sha256": install_hash,
        "command": command,
        "mpi_processes": processes,
    }
    write_json(validation, root / "base_amr_validation.json")
    return CompletedBaseAMR(
        config_path=config_path,
        postpro=postpro,
        run=run,
        peak_memory=peak_memory,
        validation=validation,
    )


def palace_resonator_status(output_dir: str | Path) -> dict[str, Any]:
    return status_report(Path(output_dir).resolve())


def _environment(repo_root: Path, capability: PalaceCapability) -> dict[str, Any]:
    """Capture the execution environment for the benchmark output tree.

    Combines the installed Palace identity (which already records the probed
    MPI and compiler versions and the native root) with a light WSL probe for
    OS, CPU, and memory so every benchmark run is accompanied by its context.
    """
    import platform

    record = _install_record(repo_root) or {}
    wsl = "unknown"
    cpu_model = "unknown"
    cores = "unknown"
    ram = "unknown"
    try:
        from textlayout.simulation.runners import _wsl_exe

        wsl_exe = _wsl_exe()
        if wsl_exe is not None:
            probe = subprocess.run(
                [
                    wsl_exe,
                    "-d",
                    "Ubuntu",
                    "--",
                    "bash",
                    "-lc",
                    "(. /etc/os-release 2>/dev/null && echo wsl=$PRETTY_NAME); "
                    "echo cores=$(nproc); "
                    "echo ram_kb=$(awk '/MemTotal/{print $2}' /proc/meminfo); "
                    "echo cpu=$(grep -m1 'model name' /proc/cpuinfo | cut -d: -f2- | "
                    "sed 's/^ *//')",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
                check=False,
            )
            fields = dict(line.split("=", 1) for line in probe.stdout.splitlines() if "=" in line)
            wsl = fields.get("wsl", wsl)
            cpu_model = fields.get("cpu", cpu_model)
            cores = fields.get("cores", cores)
            ram_kb = fields.get("ram_kb", "")
            if ram_kb.isdigit():
                ram = f"{int(ram_kb) / 1024 / 1024:.1f} GB"
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return {
        "schema": "textlayout.palace-environment.v1",
        "timestamp": _timestamp(),
        "os": platform.platform(),
        "wsl": wsl,
        "cpu_model": cpu_model,
        "cpu_logical_cores": cores,
        "ram": ram,
        "python": platform.python_version(),
        "palace_version": capability.version,
        "palace_executable_sha256": capability.executable_sha256,
        "gmsh_version": _gmsh_identity().get("version"),
        "mpi_version": record.get("mpi_version"),
        "compiler_versions": record.get("compiler_versions"),
        "native_root": record.get("native_root"),
        "git_commit": _git_commit(repo_root),
    }


def _cosine(left: dict[str, float], right: dict[str, float]) -> float:
    keys = sorted(set(left) | set(right))
    a = [left.get(key, 0.0) for key in keys]
    b = [right.get(key, 0.0) for key in keys]
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return max(0.0, min(1.0, sum(x * y for x, y in zip(a, b)) / (norm_a * norm_b)))


def _grouped_participation(participation: dict[str, float]) -> tuple[float, float]:
    substrate = sum(v for k, v in participation.items() if "substrate" in k.lower())
    vacuum = sum(v for k, v in participation.items() if "vacuum" in k.lower())
    return max(0.0, min(1.0, substrate)), max(0.0, min(1.0, vacuum))


def _mode_field(fields: list[ModeFieldData], index: int, source: str) -> ModeFieldData:
    match = next((item for item in fields if item.mode_index == index), None)
    if match is None:
        raise PalaceOutputError(f"{source}: no field record for mode {index}")
    return match


def _elapsed_total(meta: dict[str, Any]) -> float | None:
    durations = meta.get("ElapsedTime", {}).get("Durations", {})
    if not isinstance(durations, dict):
        return None
    for key, value in durations.items():
        if str(key).strip().lower() == "total" and isinstance(value, (int, float)):
            return float(value)
    numeric = [float(v) for v in durations.values() if isinstance(v, (int, float))]
    return max(numeric) if numeric else None


def _domain_energy_totals(domain_csv: Path, mode: int) -> tuple[float, float]:
    import csv

    with domain_csv.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle, skipinitialspace=True))
    for row in rows:
        normalized = {str(key).strip(): value for key, value in row.items()}
        if int(float(normalized.get("m", "0"))) == mode:
            return float(normalized["E_elec (J)"]), float(normalized["E_mag (J)"])
    raise PalaceOutputError(f"{domain_csv}: no energy row for mode {mode}")


def _score_pair(
    left_frequency: float,
    left_electric: dict[str, float],
    left_magnetic: dict[str, float],
    left_localization: float,
    candidate_frequency: float,
    candidate_electric: dict[str, float],
    candidate_magnetic: dict[str, float],
    candidate_localization: float,
) -> tuple[float, float, float, float]:
    frequency = max(0.0, 1.0 - abs(candidate_frequency - left_frequency) / left_frequency / 0.15)
    electric = _cosine(left_electric, candidate_electric)
    magnetic = _cosine(left_magnetic, candidate_magnetic)
    localization = max(0.0, 1.0 - abs(candidate_localization - left_localization))
    return frequency, electric, magnetic, localization


class _ParsedIteration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tag: str
    palace_iteration: int
    directory: Path
    modes: list[Eigenmode]
    fields: list[ModeFieldData]
    global_error_percent: float
    element_count: int
    degrees_of_freedom: int
    cumulative_runtime_seconds: float | None
    output_file_hashes: dict[str, str]


def _parse_iteration_dir(
    source: Path,
    *,
    tag: str,
    palace_iteration: int,
    model: FEMModel,
    output_root: Path,
) -> _ParsedIteration:
    eig = source / "eig.csv"
    domain = source / "domain-E.csv"
    indicators = source / "error-indicators.csv"
    metadata = source / "palace.json"
    modes = parse_eigenmodes(eig)
    fields = parse_mode_fields(domain, region_names=model.energy_regions(), output_dir=source)
    global_error = parse_global_error_indicator(indicators)
    if not metadata.is_file():
        raise PalaceOutputError(f"{source}: Palace metadata palace.json is missing")
    meta = json.loads(metadata.read_text(encoding="utf-8"))
    problem = meta.get("Problem", {})
    elements = problem.get("MeshElements")
    dof = problem.get("DegreesOfFreedom")
    if not isinstance(elements, int) or elements <= 0:
        raise PalaceOutputError(f"{metadata}: Problem.MeshElements is missing or invalid")
    if not isinstance(dof, int) or dof <= 0:
        raise PalaceOutputError(f"{metadata}: Problem.DegreesOfFreedom is missing or invalid")
    retained = [eig, domain, indicators, metadata]
    for field in fields:
        if field.field_file is not None:
            retained.extend(field_artifact_files(field.field_file))
    hashes = {
        str(path.resolve().relative_to(output_root.resolve())).replace("\\", "/"): sha256_file(path)
        for path in dict.fromkeys(retained)
    }
    return _ParsedIteration(
        tag=tag,
        palace_iteration=palace_iteration,
        directory=source,
        modes=modes,
        fields=fields,
        global_error_percent=global_error,
        element_count=elements,
        degrees_of_freedom=dof,
        cumulative_runtime_seconds=_elapsed_total(meta),
        output_file_hashes=hashes,
    )


def _collect_amr_iterations(postpro: Path) -> list[tuple[int, Path]]:
    """Return ``(palace_iteration, directory)`` in solve order.

    Palace moves each superseded iteration into ``iterationN`` and leaves the
    final accepted iteration's outputs at the top level of the output folder.
    """
    saved: list[tuple[int, Path]] = []
    for candidate in sorted(postpro.glob("iteration*")):
        if not candidate.is_dir():
            continue
        suffix = candidate.name.removeprefix("iteration")
        try:
            saved.append((int(suffix), candidate))
        except ValueError:
            continue
    saved.sort(key=lambda item: item[0])
    final_index = (saved[-1][0] + 1) if saved else 1
    return [*saved, (final_index, postpro)]


def _resolved_config(postpro: Path) -> Path:
    matches = sorted(postpro.glob("*_resolved.json"))
    if not matches:
        raise PalaceOutputError(
            f"{postpro}: Palace did not write its resolved configuration sidecar"
        )
    return matches[0]


def _run_palace_once(
    capability: PalaceCapability,
    *,
    run_dir: Path,
    model: FEMModel,
    mesh: GmshMeshResult,
    refinement: dict[str, Any],
    processes: int,
    timeout_seconds: float,
    cancel_event: Event | None,
    max_rss_bytes: int | None = None,
) -> tuple[Path, Path, PalaceRun, PeakMemory]:
    """Execute one Palace AMR solve while sampling memory.

    Returns ``(config_path, postpro, retained run, peak-memory dict)``.
    """
    config = build_eigenmode_config(model, mesh_filename=mesh.path.name, output_dir="postpro")
    config["Model"]["Refinement"] = refinement
    # Retain selected-mode fields for every saved adaptive iteration. These
    # Palace-owned vectors are required for electric/magnetic field MAC and
    # ParaView error/localization diagnostics.
    config["Problem"]["OutputFormats"] = {"GridFunction": True, "Paraview": True}
    config["Solver"]["Eigenmode"]["Save"] = model.eigenmode.mode_count
    config_path = run_dir / "palace_amr.json"
    write_config(config, config_path)
    process_record = run_dir / "solver_process.json"
    with MemorySampler(
        solver_process_record=str(process_record) if os.environ.get("TEXTLAYOUT_JOB_ID") else None
    ) as sampler:
        run = run_palace(
            capability,
            config_path,
            cwd=run_dir,
            processes=processes,
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
            input_paths=[mesh.path],
            max_rss_bytes=max_rss_bytes,
        )
    peak: PeakMemory = {**sampler.result.to_dict()}
    palace_peak = palace_reported_peak_memory_mb(
        run.stdout_path.read_text(encoding="utf-8", errors="replace")
    )
    measured_peak = float(peak.get("peak_solver_rss_mb") or 0)
    peak["palace_reported_peak_memory_mb"] = palace_peak
    peak["measured_vs_palace_percent"] = (
        abs(measured_peak - palace_peak) / palace_peak * 100.0
        if palace_peak and palace_peak > 0
        else None
    )
    if run.timed_out:
        raise PalaceOutputError(f"{run_dir.name}: Palace timed out")
    if run.cancelled:
        raise PalaceOutputError(f"{run_dir.name}: Palace was cancelled")
    if run.resource_limit_terminated:
        raise PalaceOutputError(f"{run_dir.name}: RESOURCE_LIMIT_TERMINATED")
    if run.orphan_processes_remaining:
        raise PalaceOutputError(f"{run_dir.name}: owned Palace/MPI process remains active")
    if run.return_code != 0:
        raise PalaceOutputError(
            f"{run_dir.name}: Palace returned non-zero exit code {run.return_code}"
        )
    write_json(peak, run_dir / "peak_memory.json")
    return config_path, run_dir / "postpro", run, peak


def _invocation_record(
    label: str,
    run: PalaceRun,
    capability: PalaceCapability,
    *,
    processes: int,
    mesh_sha256: str,
    resolved_config_sha256: str | None,
    root: Path,
    peak_memory: PeakMemory | None = None,
) -> dict[str, Any]:
    """Every Palace invocation retains its full process-level identity."""

    def _relative(path: Path) -> str:
        try:
            return str(path.resolve().relative_to(root.resolve())).replace("\\", "/")
        except ValueError:
            return str(path)

    return {
        "label": label,
        "command": run.command,
        "mpi_processes": processes,
        "palace_version": capability.version,
        "palace_executable_sha256": capability.executable_sha256,
        "initial_mesh_sha256": mesh_sha256,
        "resolved_config_sha256": resolved_config_sha256,
        "return_code": run.return_code,
        "runtime_seconds": run.runtime_seconds,
        "peak_memory": peak_memory or {},
        "stdout": _relative(run.stdout_path),
        "stderr": _relative(run.stderr_path),
        "input_file_hashes": run.input_file_hashes,
        "output_file_hashes": run.output_file_hashes,
    }


def track_amr_modes(
    iterations: list[_ParsedIteration],
    *,
    seed_frequency_ghz: float,
    seed_mode_index: int | None = None,
    material_map: MaterialOverlapMap,
    minimum_score: float = 0.75,
    minimum_margin: float = 0.05,
    max_process_rss_bytes: int | None = None,
    classifications_by_iteration: dict[str, dict[int, str]] | None = None,
) -> tuple[list[int], list[ModeMatch]]:
    """Track one physical mode using a global assignment at every AMR hop.

    Every pair receives reference-mesh electric and magnetic MAC values before
    Hungarian matching. The selected target is then read from that one-to-one
    assignment, so two previous modes cannot silently claim the same candidate.
    """
    if len(iterations) < 2:
        raise PalaceOutputError("mode tracking requires at least two AMR iterations")
    if seed_mode_index is None:
        first = min(
            iterations[0].modes,
            key=lambda mode: abs(mode.frequency_ghz - seed_frequency_ghz),
        )
    else:
        classified_first = next(
            (mode for mode in iterations[0].modes if mode.index == seed_mode_index),
            None,
        )
        if classified_first is None:
            raise PalaceOutputError(
                f"{iterations[0].tag}: classified seed mode {seed_mode_index} is absent"
            )
        first = classified_first
    indices = [first.index]
    matches: list[ModeMatch] = []
    current = first.index
    for left, right in zip(iterations, iterations[1:]):
        left_classes = (classifications_by_iteration or {}).get(left.tag, {})
        right_classes = (classifications_by_iteration or {}).get(right.tag, {})
        previous_signatures: list[AssignmentModeSignature] = []
        current_signatures: list[AssignmentModeSignature] = []
        for mode in left.modes:
            field = _mode_field(left.fields, mode.index, left.tag)
            previous_signatures.append(
                AssignmentModeSignature(
                    mode_index=mode.index,
                    frequency_ghz=mode.frequency_ghz,
                    regional_signature={
                        **{
                            f"electric:{key}": value
                            for key, value in field.electric_participation.items()
                        },
                        **{
                            f"magnetic:{key}": value
                            for key, value in field.magnetic_participation.items()
                        },
                    },
                    resonator_localization=field.resonator_localization,
                    physical_class=left_classes.get(mode.index, "UNCLASSIFIED"),
                )
            )
        for mode in right.modes:
            field = _mode_field(right.fields, mode.index, right.tag)
            current_signatures.append(
                AssignmentModeSignature(
                    mode_index=mode.index,
                    frequency_ghz=mode.frequency_ghz,
                    regional_signature={
                        **{
                            f"electric:{key}": value
                            for key, value in field.electric_participation.items()
                        },
                        **{
                            f"magnetic:{key}": value
                            for key, value in field.magnetic_participation.items()
                        },
                    },
                    resonator_localization=field.resonator_localization,
                    physical_class=right_classes.get(mode.index, "UNCLASSIFIED"),
                )
            )

        pair_macs: list[PairMac] = []
        evidence: dict[tuple[int, int], tuple[Any, ...]] = {}
        for left_mode in left.modes:
            left_field = _mode_field(left.fields, left_mode.index, left.tag)
            if left_field.field_file is None:
                raise PalaceOutputError(f"{left.tag}: mode {left_mode.index} has no field")
            for right_mode in right.modes:
                right_field = _mode_field(right.fields, right_mode.index, right.tag)
                if right_field.field_file is None:
                    raise PalaceOutputError(f"{right.tag}: mode {right_mode.index} has no field")
                regional = _score_pair(
                    left_mode.frequency_ghz,
                    left_field.electric_participation,
                    left_field.magnetic_participation,
                    left_field.resonator_localization,
                    right_mode.frequency_ghz,
                    right_field.electric_participation,
                    right_field.magnetic_participation,
                    right_field.resonator_localization,
                )
                diagnostic_e = centroid_projected_energy_mac(
                    left_field.field_file,
                    right_field.field_file,
                    kind="electric",
                    material_map=material_map,
                )
                diagnostic_m = centroid_projected_energy_mac(
                    left_field.field_file,
                    right_field.field_file,
                    kind="magnetic",
                    material_map=material_map,
                )
                reference_e = reference_interpolated_energy_mac(
                    left_field.field_file,
                    right_field.field_file,
                    kind="electric",
                    material_map=material_map,
                    max_process_rss_bytes=max_process_rss_bytes,
                )
                reference_m = reference_interpolated_energy_mac(
                    left_field.field_file,
                    right_field.field_file,
                    kind="magnetic",
                    material_map=material_map,
                    max_process_rss_bytes=max_process_rss_bytes,
                )
                edge = (left_mode.index, right_mode.index)
                pair_macs.append(
                    PairMac(
                        from_mode=edge[0],
                        to_mode=edge[1],
                        electric_mac=reference_e.total_mac,
                        magnetic_mac=reference_m.total_mac,
                    )
                )
                evidence[edge] = (
                    *regional,
                    diagnostic_e,
                    diagnostic_m,
                    reference_e,
                    reference_m,
                )
        assignment = assign_modes_globally(
            previous_signatures,
            current_signatures,
            pair_macs,
            minimum_confidence=minimum_score,
            minimum_global_margin=minimum_margin,
        )
        if not assignment.promotion_allowed:
            raise PalaceOutputError(
                f"ambiguous_mode_identity: {left.tag} to {right.tag} global assignment "
                "status MODE_TRACKING_AMBIGUOUS"
            )
        assigned = next(pair for pair in assignment.pairs if pair.from_mode == current)
        (
            frequency,
            electric,
            magnetic,
            localization,
            diagnostic_e,
            diagnostic_m,
            reference_e,
            reference_m,
        ) = evidence[(current, assigned.to_mode)]
        best = ModeMatch(
            from_tag=left.tag,
            to_tag=right.tag,
            from_mode=current,
            to_mode=assigned.to_mode,
            frequency_proximity=frequency,
            electric_regional_energy_similarity=electric,
            magnetic_regional_energy_similarity=magnetic,
            electric_field_mac=reference_e.total_mac,
            magnetic_field_mac=reference_m.total_mac,
            diagnostic_electric_centroid_mac=diagnostic_e.total_mac,
            diagnostic_magnetic_centroid_mac=diagnostic_m.total_mac,
            electric_mapped_volume_coverage=reference_e.global_mapped_volume_coverage,
            magnetic_mapped_volume_coverage=reference_m.global_mapped_volume_coverage,
            maximum_normalized_mapping_distance=max(
                reference_e.maximum_normalized_mapping_distance,
                reference_m.maximum_normalized_mapping_distance,
            ),
            unmapped_critical_region_count=(
                reference_e.unmapped_critical_region_cell_count
                + reference_m.unmapped_critical_region_cell_count
            ),
            localization_similarity=localization,
            score=assigned.confidence,
            runner_up_score=(
                1.0 - assigned.nearest_competitor_cost
                if assigned.nearest_competitor_cost is not None
                else 0.0
            ),
            global_alternative_margin=assigned.global_alternative_margin,
            physical_class_match=(
                left_classes.get(current, "UNCLASSIFIED")
                == right_classes.get(assigned.to_mode, "UNCLASSIFIED")
            ),
            nearest_competitor_mode=assigned.nearest_competitor_mode,
        )
        indices.append(best.to_mode)
        matches.append(best)
        current = best.to_mode
    return indices, matches


def _bounded_overlap_and_energy_report(
    root: Path,
    iterations: list[_ParsedIteration],
    tracked: list[int],
    material_map: MaterialOverlapMap,
    *,
    electrical_length: float,
    endpoint_mesh_size: float,
    conductor_dimension: float,
    energy_tolerance_percent: float = 2.0,
    max_process_rss_bytes: int | None = None,
) -> Path:
    if len(iterations) != 2 or len(tracked) != 2:
        raise PalaceOutputError("bounded overlap validation requires exactly two solved states")
    fields = [
        _mode_field(iteration.fields, mode, iteration.tag)
        for iteration, mode in zip(iterations, tracked, strict=True)
    ]
    if any(field.field_file is None for field in fields):
        raise PalaceOutputError("bounded overlap validation requires retained target fields")
    left = fields[0].field_file
    right = fields[1].field_file
    assert left is not None and right is not None
    methods: dict[str, dict[str, Any]] = {}
    overlap_dir = root / "overlap_methods"
    overlap_dir.mkdir(parents=True, exist_ok=True)
    for kind in ("electric", "magnetic"):
        result_by_name: dict[str, FieldOverlapResult] = {}
        for name, function in (
            ("centroid_projected_energy_mac", centroid_projected_energy_mac),
            ("reference_interpolated_energy_mac", reference_interpolated_energy_mac),
            ("reference_quadrature_energy_mac", reference_quadrature_energy_mac),
        ):
            result_path = overlap_dir / f"{kind}_{name}.json"
            if result_path.is_file():
                result = FieldOverlapResult.model_validate_json(
                    result_path.read_text(encoding="utf-8")
                )
            else:
                kwargs: dict[str, Any] = {
                    "kind": kind,
                    "material_map": material_map,
                }
                if name.startswith("reference_"):
                    kwargs["max_process_rss_bytes"] = max_process_rss_bytes
                result = function(left, right, **kwargs)
                write_json(result.model_dump(mode="json"), result_path)
            result_by_name[name] = result
        nearest_path = overlap_dir / f"{kind}_nearest_node_sampled_mac.json"
        if nearest_path.is_file():
            nearest = float(json.loads(nearest_path.read_text(encoding="utf-8"))["mac"])
        else:
            nearest = nearest_node_sampled_mac(left, right, kind=kind)
            write_json({"mac": nearest, "diagnostic_only": True}, nearest_path)
        methods[kind] = {
            "nearest_node_sampled_mac": nearest,
            **{name: result.model_dump(mode="json") for name, result in result_by_name.items()},
        }
    energy_rows: list[dict[str, Any]] = []
    energy_consistent = True
    for iteration, field in zip(iterations, fields, strict=True):
        assert field.field_file is not None
        reconstructed_e = reconstruct_field_energy_j(
            field.field_file, kind="electric", material_map=material_map
        )
        reconstructed_m = reconstruct_field_energy_j(
            field.field_file, kind="magnetic", material_map=material_map
        )
        if field.electric_energy_j is None or field.magnetic_energy_j is None:
            raise PalaceOutputError(f"{iteration.tag}: Palace total field energies are missing")
        difference_e = (
            abs(reconstructed_e - field.electric_energy_j) / field.electric_energy_j * 100.0
        )
        difference_m = (
            abs(reconstructed_m - field.magnetic_energy_j) / field.magnetic_energy_j * 100.0
        )
        energy_consistent &= max(difference_e, difference_m) <= energy_tolerance_percent
        energy_rows.append(
            {
                "state": iteration.tag,
                "mode": field.mode_index,
                "palace_electric_energy_j": field.electric_energy_j,
                "reconstructed_electric_energy_j": reconstructed_e,
                "electric_relative_difference_percent": difference_e,
                "palace_magnetic_energy_j": field.magnetic_energy_j,
                "reconstructed_magnetic_energy_j": reconstructed_m,
                "magnetic_relative_difference_percent": difference_m,
            }
        )
    path = root / "field_energy_validation.json"
    physical_sanity = quarter_wave_longitudinal_sanity(
        right,
        material_map=material_map,
        electrical_length=electrical_length,
        local_mesh_size=endpoint_mesh_size,
        conductor_dimension=conductor_dimension,
    )
    final_localization = fields[-1].resonator_localization
    physical_sanity.update(
        {
            "resonator_energy_localization": final_localization,
            "package_or_slab_contamination": 1.0 - final_localization,
            "stable_target_identity": tracked[0] > 0 and tracked[1] > 0,
        }
    )
    sanity_passed = bool(physical_sanity["passed"]) and bool(
        physical_sanity["stable_target_identity"]
    )
    write_json(
        {
            "schema": "textlayout.palace-field-energy-validation.v1",
            "target_modes": tracked,
            "methods": methods,
            "amplitude_invariant": True,
            "global_phase_invariant": True,
            "energy_tolerance_percent": energy_tolerance_percent,
            "energy_comparisons": energy_rows,
            "energy_consistent": energy_consistent,
            "mac_status": "REFERENCE_GATE" if energy_consistent else "DIAGNOSTIC_ONLY",
            "promotion_allowed": energy_consistent,
            "physical_sanity": physical_sanity,
            "physical_sanity_passed": sanity_passed,
        },
        path,
    )
    return path


def _iteration_records(
    iterations: list[_ParsedIteration],
    tracked: list[int],
    *,
    polynomial_order: int,
    resolved_config_sha256: str,
) -> list[AMRIterationRecord]:
    records: list[AMRIterationRecord] = []
    previous_cumulative: float | None = None
    for parsed, mode_index in zip(iterations, tracked):
        field = _mode_field(parsed.fields, mode_index, parsed.tag)
        substrate, vacuum = _grouped_participation(field.electric_participation)
        electric_j, magnetic_j = _domain_energy_totals(
            parsed.directory / "domain-E.csv", mode_index
        )
        tracked_frequency = next(
            mode.frequency_ghz for mode in parsed.modes if mode.index == mode_index
        )
        delta: float | None = None
        if parsed.cumulative_runtime_seconds is not None:
            delta = (
                parsed.cumulative_runtime_seconds
                if previous_cumulative is None
                else max(0.0, parsed.cumulative_runtime_seconds - previous_cumulative)
            )
            previous_cumulative = parsed.cumulative_runtime_seconds
        records.append(
            AMRIterationRecord(
                tag=parsed.tag,
                palace_iteration=parsed.palace_iteration,
                element_count=parsed.element_count,
                degrees_of_freedom=parsed.degrees_of_freedom,
                polynomial_order=polynomial_order,
                candidate_frequencies_ghz=[mode.frequency_ghz for mode in parsed.modes],
                tracked_mode_index=mode_index,
                tracked_frequency_ghz=tracked_frequency,
                global_error_indicator_percent=parsed.global_error_percent,
                electric_energy_by_region=field.electric_participation,
                magnetic_energy_by_region=field.magnetic_participation,
                substrate_participation=substrate,
                vacuum_participation=vacuum,
                electric_energy_j=electric_j,
                magnetic_energy_j=magnetic_j,
                energy_normalization_error_percent=field.energy_normalization_error_percent,
                cumulative_runtime_seconds=parsed.cumulative_runtime_seconds,
                runtime_seconds=delta,
                resolved_config_sha256=resolved_config_sha256,
                output_file_hashes=parsed.output_file_hashes,
            )
        )
    return records


def _select_sweep_mode(
    modes: list[Eigenmode],
    fields: list[ModeFieldData],
    *,
    reference_frequency_ghz: float,
    reference_electric: dict[str, float],
    reference_magnetic: dict[str, float],
    reference_localization: float,
    source: str,
    minimum_margin: float = 0.05,
) -> tuple[Eigenmode, ModeFieldData]:
    scored: list[tuple[float, Eigenmode, ModeFieldData]] = []
    for mode in modes:
        field = _mode_field(fields, mode.index, source)
        frequency, electric, magnetic, localization = _score_pair(
            reference_frequency_ghz,
            reference_electric,
            reference_magnetic,
            reference_localization,
            mode.frequency_ghz,
            field.electric_participation,
            field.magnetic_participation,
            field.resonator_localization,
        )
        score = (frequency + 2.0 * electric + 2.0 * magnetic + localization) / 6.0
        scored.append((score, mode, field))
    scored.sort(key=lambda item: (-item[0], item[1].index))
    if not scored:
        raise PalaceOutputError(f"{source}: no candidate modes")
    if len(scored) > 1 and scored[0][0] - scored[1][0] < minimum_margin:
        raise PalaceOutputError(
            f"ambiguous_mode_identity: {source} margin "
            f"{scored[0][0] - scored[1][0]:.6f} is below {minimum_margin:.6f}"
        )
    return scored[0][1], scored[0][2]


def run_quarter_wave_benchmark_v017(
    output_dir: str | Path,
    *,
    layout_path: str | Path,
    capability: PalaceCapability | None = None,
    processes: int = 4,
    timeout_seconds: float = 7200.0,
    cancel_event: Event | None = None,
    mesh_scale: float = 3.0,
    mode_count: int = 4,
    extents: DomainExtents | None = None,
    amr: AMRSettings | None = None,
    sweep_amr: AMRSettings | None = None,
    numerical_sweep_values: dict[str, tuple[float, ...]] | None = None,
    physical_sweep_values: dict[str, tuple[float, ...]] | None = None,
    resume: bool = False,
    stop_after_stage: StageName | None = None,
    from_stage: StageName | None = None,
) -> V017BenchmarkResult:
    """Run the Palace 0.17 AMR + domain-convergence benchmark end to end.

    The main convergence study uses ``amr``; the domain and physical sweeps use
    ``sweep_amr`` (default: the same as ``amr``). A lighter ``sweep_amr`` keeps
    the many sweep solves tractable while the main study stays rigorous. Every
    sweep point uses the *same* settings, so its sensitivity is a fair
    comparison.
    """
    root = Path(output_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    detected = capability or detect_palace()
    base_extents = extents or DomainExtents()
    settings = amr or AMRSettings()
    sweep_settings = sweep_amr or settings
    bounded = settings.bounded_policy
    atomic_two_state = bounded is not None and bounded.solved_states == 2
    numerical_requested = dict(
        numerical_sweep_values
        if numerical_sweep_values is not None
        else DEFAULT_NUMERICAL_SWEEP_VALUES
    )
    physical_requested = dict(
        physical_sweep_values
        if physical_sweep_values is not None
        else DEFAULT_PHYSICAL_SWEEP_VALUES
    )
    repo_root = Path(__file__).resolve().parents[4]
    layout = Path(layout_path).resolve()
    stage_ids: list[str] = []
    resume = resume or from_stage is not None

    spec, params = load_quarter_wave_layout(layout)
    target_frequency = float(spec.target.get("frequency_ghz", 6.0))
    technology = default_technology_library().get(spec.technology)
    geometry = QuarterWaveResonatorGenerator().generate(params, technology, spec.origin)

    toolchain = {
        "schema": "textlayout.palace-toolchain.v1",
        "required_palace_version": REQUIRED_PALACE_VERSION,
        "capability": capability_report(detected),
        "install_record": _install_record(repo_root),
        "gmsh": _gmsh_identity(),
        "git_commit": _git_commit(repo_root),
        "generated_at": _timestamp(),
    }
    profile = {
        "schema": "textlayout.palace-resume-profile.v1",
        "layout_sha256": sha256_file(layout),
        "capability": toolchain["capability"],
        "gmsh": toolchain["gmsh"],
        "mesh_scale": mesh_scale,
        "mode_count": mode_count,
        "extents": base_extents.model_dump(mode="json"),
        "amr": settings.model_dump(mode="json"),
        "sweep_amr": sweep_settings.model_dump(mode="json"),
        "numerical_sweeps": {key: list(value) for key, value in numerical_requested.items()},
        "physical_sweeps": {key: list(value) for key, value in physical_requested.items()},
        "requested_processes": processes,
        "timeout_seconds": timeout_seconds,
    }
    reuse_base_amr = False
    completed: CompletedBaseAMR | None = None
    if resume:
        try:
            reuse_base_amr = _resume_base_amr(root, profile)
            if reuse_base_amr:
                completed = validate_completed_base_amr(
                    root,
                    capability=detected,
                    processes=processes,
                    require_adapted_mesh=(
                        settings.bounded_policy is None
                        or settings.bounded_policy.retain_final_adapted_mesh
                    ),
                )
            if (
                from_stage not in {None, "preflight", "base_mesh", "base_amr"}
                and not reuse_base_amr
            ):
                raise PalaceOutputError("requested stage requires a completed base_amr")
        except (OSError, ValueError, PalaceOutputError) as exc:
            return V017BenchmarkResult(
                status="SIMULATION_INVALID", output_dir=root, reason=f"resume rejected: {exc}"
            )
    else:
        if (root / "resume_profile.json").exists() or (root / "base_mesh").exists():
            return V017BenchmarkResult(
                status="SIMULATION_INVALID",
                output_dir=root,
                reason="existing benchmark artifacts; resume or use a fresh output directory",
            )
        write_json(profile, root / "resume_profile.json")
    if atomic_two_state:
        start_atomic_stage(root, "preflight", inputs=[layout])
    if not resume or not (root / "toolchain.json").is_file():
        write_json(toolchain, root / "toolchain.json")
    if not resume or not (root / "environment.json").is_file():
        write_json(_environment(repo_root, detected), root / "environment.json")

    # Documented resource gate: record the memory budget and the process-count
    # decision before any solve. The count is never silently changed; when a
    # prior preflight peak is available the tier is applied and recorded.
    budget = read_memory_budget()
    preflight_peak = _preflight_peak_mb(root)
    resource_decision = decide_process_count(processes, budget, preflight_peak_mb=preflight_peak)
    resource_decision["timestamp"] = _timestamp()
    if resume and (root / "resource_decision.json").is_file():
        resource_decision = json.loads(
            (root / "resource_decision.json").read_text(encoding="utf-8")
        )
    else:
        write_json(resource_decision, root / "resource_decision.json")
    accepted = resource_decision["accepted_processes"]
    processes = accepted if isinstance(accepted, int) else processes
    if bounded is not None:
        hard_budget = evaluate_resource_budget(
            root,
            configured_max_rss_bytes=bounded.max_rss_bytes,
            estimated_field_output_bytes=250 * 1024**2,
            estimated_mesh_output_bytes=64 * 1024**2,
        )
        if not resume or not (root / "hard_resource_budget.json").is_file():
            write_json(hard_budget.model_dump(mode="json"), root / "hard_resource_budget.json")
        if not reuse_base_amr and not hard_budget.allowed:
            if atomic_two_state:
                fail_atomic_stage(root, "preflight", reason="; ".join(hard_budget.blockers))
            return V017BenchmarkResult(
                status="RESOURCE_BUDGET_REJECTED",
                output_dir=root,
                reason="; ".join(hard_budget.blockers),
            )
        timeout_seconds = min(timeout_seconds, float(bounded.max_runtime_seconds))

    model = quarter_wave_fem_model(layout, mesh_scale=mesh_scale, extents=base_extents)
    if mode_count < 2:
        raise ValueError("mode_count must be at least 2 for target/competitor tracking")
    model = model.model_copy(
        update={"eigenmode": model.eigenmode.model_copy(update={"mode_count": mode_count})}
    )
    fem_path = root / "fem_model.json"
    if resume and fem_path.is_file():
        existing_model = FEMModel.model_validate_json(fem_path.read_text(encoding="utf-8"))
        if existing_model != model:
            raise PalaceOutputError("resume FEM model differs from the retained model")
        fem_hash = sha256_file(fem_path)
    else:
        fem_hash = write_json(model.model_dump(mode="json"), fem_path)
    if atomic_two_state:
        complete_atomic_stage(
            root,
            "preflight",
            return_code=0,
            required_outputs=[
                root / "toolchain.json",
                root / "environment.json",
                root / "resource_decision.json",
                root / "hard_resource_budget.json",
                root / "fem_model.json",
            ],
            parsed_result=root / "fem_model.json",
            resource_summary=root / "hard_resource_budget.json",
            owned_children_remaining=False,
        )
    preflight_record = write_stage_record(
        root,
        stage="preflight",
        status="complete",
        input_hashes=relative_hashes([layout], root),
        output_hashes=relative_hashes(
            [
                root / "toolchain.json",
                root / "environment.json",
                root / "resource_decision.json",
                root / "fem_model.json",
                root / "resume_profile.json",
            ],
            root,
        ),
        capability=detected,
        notes=["toolchain identity, environment, resource decision and FEM model prepared"],
    )
    stage_ids.append(preflight_record.evidence_id)
    if stop_after_stage == "preflight":
        return V017BenchmarkResult(status="STAGE_COMPLETE", output_dir=root)

    if not detected.available:
        evidence = _skipped_evidence(detected, layout, fem_hash, target_frequency, repo_root)
        evidence_path = write_canonical(evidence, root / "canonical_evidence.json")
        (root / "report.md").write_text(
            "# Palace 0.17 quarter-wave AMR benchmark\n\n"
            f"Status: `{evidence.status.value}`\n\n"
            f"Palace is unavailable: {detected.unavailable_reason}\n",
            encoding="utf-8",
            newline="\n",
        )
        return V017BenchmarkResult(
            status=evidence.status.value,
            output_dir=root,
            reason=detected.unavailable_reason,
            evidence_path=evidence_path,
        )

    resolved_dir = root / "resolved_configs"
    resolved_dir.mkdir(parents=True, exist_ok=True)
    base_dir = root / "base_mesh"
    base_dir.mkdir(parents=True, exist_ok=True)

    def _mesh_for(extent: DomainExtents, directory: Path, stem: str) -> GmshMeshResult:
        mesh = mesh_quarter_wave(
            geometry,
            params,
            model,
            directory / f"{stem}.msh",
            substrate_thickness_um=extent.substrate_thickness_um,
            vacuum_height_um=extent.vacuum_height_um,
            lid_height_um=extent.lid_height_um,
            lateral_margin_um=extent.lateral_margin_um,
        )
        if mesh.minimum_quality < model.mesh.min_element_quality:
            raise PalaceOutputError(
                f"{mesh.path.name}: minimum element quality {mesh.minimum_quality:.4f} "
                f"is below {model.mesh.min_element_quality:.4f}"
            )
        return mesh

    try:
        if atomic_two_state:
            start_atomic_stage(root, "mesh_generation", inputs=[root / "fem_model.json"])
        base_mesh = _load_existing_base_mesh(base_dir) if resume else None
        if base_mesh is None:
            base_mesh = _mesh_for(base_extents, base_dir, "quarter_wave_base")
            write_json(
                {
                    "mesh_sha256": sha256_file(base_mesh.path),
                    "element_count": base_mesh.element_count,
                    "minimum_quality": base_mesh.minimum_quality,
                    "mean_quality": base_mesh.mean_quality,
                    "runtime_seconds": base_mesh.runtime_seconds,
                    "extents": base_extents.model_dump(mode="json"),
                    "mesh_scale": mesh_scale,
                },
                base_dir / "mesh_metrics.json",
            )
        if atomic_two_state:
            complete_atomic_stage(
                root,
                "mesh_generation",
                return_code=0,
                required_outputs=[base_mesh.path, base_dir / "mesh_metrics.json"],
                parsed_result=base_dir / "mesh_metrics.json",
                resource_summary=root / "hard_resource_budget.json",
                owned_children_remaining=False,
            )

        base_mesh_hash = sha256_file(base_mesh.path)
        mesh_record = write_stage_record(
            root,
            stage="base_mesh",
            status="reused" if resume else "complete",
            input_hashes=relative_hashes([root / "fem_model.json"], root),
            output_hashes=relative_hashes([base_mesh.path, base_dir / "mesh_metrics.json"], root),
            runtime_seconds=base_mesh.runtime_seconds,
            capability=detected,
            upstream_stage_evidence_ids=list(stage_ids),
        )
        stage_ids.append(mesh_record.evidence_id)
        if stop_after_stage == "base_mesh":
            return V017BenchmarkResult(status="STAGE_COMPLETE", output_dir=root)

        if completed is not None:
            config_path = completed.config_path
            postpro = completed.postpro
            amr_run = completed.run
            amr_peak = completed.peak_memory
        else:
            write_stage_record(
                root,
                stage="base_amr",
                status="started",
                input_hashes=relative_hashes([base_mesh.path, root / "resume_profile.json"], root),
                capability=detected,
                upstream_stage_evidence_ids=list(stage_ids),
            )
            if atomic_two_state:
                start_atomic_stage(root, "solve_state_0", inputs=[base_mesh.path])
                start_atomic_stage(root, "adapt_mesh_0", inputs=[base_mesh.path])
                start_atomic_stage(root, "solve_state_1", inputs=[base_mesh.path])
            config_path, postpro, amr_run, amr_peak = _run_palace_once(
                detected,
                run_dir=base_dir,
                model=model,
                mesh=base_mesh,
                refinement=settings.refinement_config(),
                processes=processes,
                timeout_seconds=timeout_seconds,
                cancel_event=cancel_event,
                max_rss_bytes=(
                    settings.bounded_policy.max_rss_bytes
                    if settings.bounded_policy is not None
                    else None
                ),
            )
        base_amr_record = write_stage_record(
            root,
            stage="base_amr",
            status="reused" if reuse_base_amr else "complete",
            input_hashes=relative_hashes(
                [config_path, base_mesh.path, root / "resume_profile.json"], root
            ),
            output_hashes=amr_run.output_file_hashes,
            command=amr_run.command,
            return_code=amr_run.return_code,
            runtime_seconds=amr_run.runtime_seconds,
            capability=detected,
            upstream_stage_evidence_ids=list(stage_ids),
            notes=(
                ["return code reconstructed from completed stdout and parseable Palace outputs"]
                if reuse_base_amr
                else []
            ),
        )
        stage_ids.append(base_amr_record.evidence_id)
        if stop_after_stage == "base_amr":
            return V017BenchmarkResult(status="STAGE_COMPLETE", output_dir=root)
        amr_runtime = amr_run.runtime_seconds
        command = amr_run.command
        resolved_source = _resolved_config(postpro)
        resolved_base = resolved_dir / "amr_palace_resolved.json"
        shutil.copy2(resolved_source, resolved_base)
        resolved_hash = sha256_file(resolved_base)
        invocations: list[dict[str, Any]] = [
            _invocation_record(
                "amr",
                amr_run,
                detected,
                processes=processes,
                mesh_sha256=base_mesh_hash,
                resolved_config_sha256=resolved_hash,
                root=root,
                peak_memory=amr_peak,
            )
        ]

        # Palace's final adapted mesh (SaveAdaptMesh) is retained raw, hashed,
        # and never committed: it is large solver-owned provenance. Palace's
        # SaveIteration leaves the top-level ``*.mesh`` as a *relative symlink*
        # into the final iteration subdirectory, so resolve it to the real file
        # (moving the symlink would dangle) and copy the content into raw/.
        raw_dir = root / "raw"
        raw_dir.mkdir(parents=True, exist_ok=True)
        retain_adapted_mesh = (
            settings.bounded_policy is None or settings.bounded_policy.retain_final_adapted_mesh
        )
        adapted_meshes = sorted(postpro.rglob("*.mesh")) if retain_adapted_mesh else []
        final_adapted_mesh: Path | None = None
        final_adapted_mesh_hash: str | None = None
        real_meshes = [(path.resolve() if path.is_symlink() else path) for path in adapted_meshes]
        real_meshes = [path for path in real_meshes if path.is_file()]
        if real_meshes:
            final_adapted_mesh = raw_dir / "final_adapted.mesh"
            try:
                if real_meshes[-1].resolve() != final_adapted_mesh.resolve():
                    if final_adapted_mesh.exists() or final_adapted_mesh.is_symlink():
                        final_adapted_mesh.unlink()
                    shutil.copy2(real_meshes[-1], final_adapted_mesh)
                final_adapted_mesh_hash = sha256_file(final_adapted_mesh)
            except OSError:
                # Some Windows/WSL runs expose Palace's relative mesh symlink in
                # a way pathlib reports as a file but CopyFile2 cannot follow.
                # Reuse the raw retained mesh if an earlier post-processing
                # attempt already copied it.
                if final_adapted_mesh.is_file():
                    final_adapted_mesh_hash = sha256_file(final_adapted_mesh)
                else:
                    raise

        amr_dir = root / "amr"
        parsed_iterations: list[_ParsedIteration] = []
        iteration_sources = _collect_amr_iterations(postpro)
        if atomic_two_state:
            start_atomic_stage(root, "field_parse", inputs=[config_path])
        for order, (palace_iteration, source) in enumerate(iteration_sources):
            tag = f"iteration_{order:02d}"
            destination = amr_dir / tag
            destination.mkdir(parents=True, exist_ok=True)
            for name in ("eig.csv", "domain-E.csv", "error-indicators.csv", "palace.json"):
                candidate = source / name
                if not candidate.is_file():
                    raise PalaceOutputError(
                        f"{source}: Palace-owned output {name} is missing for {tag}"
                    )
                shutil.copy2(candidate, destination / name)
            parsed = _parse_iteration_dir(
                source,
                tag=tag,
                palace_iteration=palace_iteration,
                model=model,
                output_root=root,
            )
            packet_hashes = relative_hashes(
                [
                    destination / name
                    for name in ("eig.csv", "domain-E.csv", "error-indicators.csv", "palace.json")
                ],
                root,
            )
            parsed_iterations.append(
                parsed.model_copy(
                    update={
                        "output_file_hashes": {
                            **parsed.output_file_hashes,
                            **packet_hashes,
                        }
                    }
                )
            )

        if bounded is not None:
            if len(parsed_iterations) != bounded.solved_states:
                raise PalaceOutputError(
                    "bounded AMR solved-state count mismatch: "
                    f"expected {bounded.solved_states}, parsed {len(parsed_iterations)}"
                )
            elements = [item.element_count for item in parsed_iterations]
            dofs = [item.degrees_of_freedom for item in parsed_iterations]
            if any(right <= left for left, right in zip(elements, elements[1:])):
                raise PalaceOutputError(
                    f"bounded AMR element counts are not strictly increasing: {elements}"
                )
            if any(right <= left for left, right in zip(dofs, dofs[1:])):
                raise PalaceOutputError(
                    f"bounded AMR degrees of freedom are not strictly increasing: {dofs}"
                )
            if bounded.max_elements is not None and max(elements) > bounded.max_elements:
                raise PalaceOutputError(
                    f"bounded AMR element limit exceeded: {max(elements)} > {bounded.max_elements}"
                )
            if bounded.max_dofs is not None and max(dofs) > bounded.max_dofs:
                raise PalaceOutputError(
                    f"bounded AMR DOF limit exceeded: {max(dofs)} > {bounded.max_dofs}"
                )
        if atomic_two_state:
            assert bounded is not None
            state_summary = root / "bounded_solved_states.json"
            write_json(
                {
                    "solved_state_count": len(parsed_iterations),
                    "refinement_count": bounded.effective_refinement_count,
                    "adapted_mesh_count": bounded.adapted_mesh_count,
                    "saved_mesh_count": bounded.saved_mesh_count,
                    "states": [
                        {
                            "tag": item.tag,
                            "palace_iteration": item.palace_iteration,
                            "element_count": item.element_count,
                            "degrees_of_freedom": item.degrees_of_freedom,
                        }
                        for item in parsed_iterations
                    ],
                },
                state_summary,
            )
            resource_summary = base_dir / "resource_summary.json"
            state_outputs = [
                [
                    source / name
                    for name in ("eig.csv", "domain-E.csv", "error-indicators.csv", "palace.json")
                ]
                for _, source in iteration_sources
            ]
            complete_atomic_stage(
                root,
                "solve_state_0",
                return_code=amr_run.return_code,
                required_outputs=state_outputs[0],
                parsed_result=state_summary,
                resource_summary=resource_summary,
                owned_children_remaining=amr_run.orphan_processes_remaining,
                command=amr_run.command,
            )
            complete_atomic_stage(
                root,
                "adapt_mesh_0",
                return_code=amr_run.return_code,
                required_outputs=[state_outputs[0][2], state_outputs[1][3]],
                parsed_result=state_summary,
                resource_summary=resource_summary,
                owned_children_remaining=amr_run.orphan_processes_remaining,
                command=amr_run.command,
            )
            complete_atomic_stage(
                root,
                "solve_state_1",
                return_code=amr_run.return_code,
                required_outputs=state_outputs[1],
                parsed_result=state_summary,
                resource_summary=resource_summary,
                owned_children_remaining=amr_run.orphan_processes_remaining,
                command=amr_run.command,
            )
            complete_atomic_stage(
                root,
                "field_parse",
                return_code=0,
                required_outputs=[state_summary],
                parsed_result=state_summary,
                resource_summary=resource_summary,
                owned_children_remaining=False,
            )

        tracking_error: str | None = None
        tracked: list[int] = []
        matches: list[ModeMatch] = []
        classifications_by_iteration: dict[str, dict[int, str]] = {}
        classified_seed_mode: int | None = None
        classification_selection: dict[str, Any] | None = None
        mode_tracking_evidence_id: str | None = None
        mode_tracking_path = root / "mode_tracking.json"
        mode_completion_path = root / "atomic_stages" / "mode_tracking" / "stage_completed.json"
        reuse_mode_tracking = (
            atomic_two_state
            and resume
            and mode_tracking_path.is_file()
            and mode_completion_path.is_file()
        )
        if atomic_two_state:
            start_atomic_stage(root, "mode_tracking", inputs=[root / "bounded_solved_states.json"])
        try:
            material_map = build_material_overlap_map(
                model, json.loads(resolved_base.read_text(encoding="utf-8"))
            )
            write_json(material_map.model_dump(mode="json"), root / "material_overlap_map.json")
            maximum_candidate_frequency = max(
                mode.frequency_ghz for iteration in parsed_iterations for mode in iteration.modes
            )
            classifier_window = (
                max(target_frequency * 0.3, 0.001),
                max(maximum_candidate_frequency * 1.1, target_frequency * 1.5),
            )
            for iteration in parsed_iterations:
                signatures, _ = classify_retained_modes(
                    iteration.modes,
                    iteration.fields,
                    model=model,
                    material_map=material_map,
                    params=params,
                    search_window_ghz=classifier_window,
                )
                classifications_by_iteration[iteration.tag] = {
                    signature.mode_index: str(signature.mode_class) for signature in signatures
                }
                if classified_seed_mode is None:
                    selection = select_target_mode(signatures)
                    classification_selection = selection.model_dump(mode="json")
                    if (
                        selection.status != "TARGET_MODE_IDENTIFIED"
                        or selection.target_mode is None
                    ):
                        raise PalaceOutputError(
                            f"physical target classification failed: {selection.status}"
                        )
                    classified_seed_mode = selection.target_mode
            if reuse_mode_tracking:
                payload = json.loads(mode_tracking_path.read_text(encoding="utf-8"))
                tracked = [int(value) for value in payload["tracked_mode_indices"]]
                matches = [ModeMatch.model_validate(item) for item in payload["matches"]]
                mode_tracking_evidence_id = read_atomic_stage(mode_completion_path).evidence_id
            else:
                tracked, matches = track_amr_modes(
                    parsed_iterations,
                    seed_frequency_ghz=target_frequency,
                    seed_mode_index=classified_seed_mode,
                    material_map=material_map,
                    max_process_rss_bytes=(bounded.max_rss_bytes if bounded else None),
                    classifications_by_iteration=classifications_by_iteration,
                )
        except PalaceOutputError as exc:
            tracking_error = str(exc)

        if not reuse_mode_tracking:
            write_json(
                {
                    "schema": "textlayout.palace-mode-tracking.v3",
                    "method": (
                        "frequency continuity + regional electric/magnetic energy "
                        "similarity + electric/magnetic field MAC + resonator localization"
                    ),
                    "seed_frequency_ghz": target_frequency,
                    "classified_seed_mode": classified_seed_mode,
                    "classification_selection": classification_selection,
                    "classifications_by_iteration": classifications_by_iteration,
                    "tracked_mode_indices": tracked,
                    "matches": [match.model_dump(mode="json") for match in matches],
                    "minimum_regional_energy_similarity": 0.98,
                    "minimum_electric_field_mac": 0.95,
                    "minimum_magnetic_field_mac": 0.90,
                    "minimum_margin": 0.05,
                    "error": tracking_error,
                },
                mode_tracking_path,
            )
        if atomic_two_state:
            if tracking_error is None:
                mode_stage_record = complete_atomic_stage(
                    root,
                    "mode_tracking",
                    return_code=0,
                    required_outputs=[root / "mode_tracking.json"],
                    parsed_result=root / "mode_tracking.json",
                    resource_summary=base_dir / "resource_summary.json",
                    owned_children_remaining=False,
                )
                mode_tracking_evidence_id = mode_stage_record.evidence_id
            else:
                fail_atomic_stage(root, "mode_tracking", reason=tracking_error)
        mode_record = write_stage_record(
            root,
            stage="mode_tracking",
            status="failed" if tracking_error is not None else "complete",
            input_hashes={
                path: digest
                for parsed in parsed_iterations
                for path, digest in parsed.output_file_hashes.items()
            },
            output_hashes=relative_hashes([root / "mode_tracking.json"], root),
            capability=detected,
            upstream_stage_evidence_ids=list(stage_ids),
            notes=[tracking_error] if tracking_error is not None else [],
        )
        stage_ids.append(mode_record.evidence_id)
        if tracking_error is not None:
            return _finish_invalid(
                root,
                detected,
                layout,
                fem_hash,
                target_frequency,
                repo_root,
                reason="ambiguous_mode_identity",
                detail=tracking_error,
                command=command,
            )
        if stop_after_stage == "mode_tracking":
            return V017BenchmarkResult(status="STAGE_COMPLETE", output_dir=root)

        if atomic_two_state:
            assert bounded is not None
            start_atomic_stage(root, "energy_validation", inputs=[root / "mode_tracking.json"])
            energy_validation_path = _bounded_overlap_and_energy_report(
                root,
                parsed_iterations,
                tracked,
                material_map,
                electrical_length=float(geometry.metadata["electrical_length_um"]),
                endpoint_mesh_size=min(
                    refinement.characteristic_length
                    for refinement in model.mesh.refinements
                    if refinement.target in {"open_end", "grounded_end"}
                ),
                conductor_dimension=params.center_width_um,
                max_process_rss_bytes=bounded.max_rss_bytes,
            )
            complete_atomic_stage(
                root,
                "energy_validation",
                return_code=0,
                required_outputs=[energy_validation_path],
                parsed_result=energy_validation_path,
                resource_summary=base_dir / "resource_summary.json",
                owned_children_remaining=False,
            )
            if mode_tracking_evidence_id is None:
                raise PalaceOutputError("mode-tracking evidence ID was not finalized")
            competitors: list[int | None] = []
            fields_by_iteration: list[dict[int, Path]] = []
            for iteration, target_mode in zip(parsed_iterations, tracked, strict=True):
                target_frequency_value = next(
                    mode.frequency_ghz for mode in iteration.modes if mode.index == target_mode
                )
                alternatives = [mode for mode in iteration.modes if mode.index != target_mode]
                competitor = min(
                    alternatives,
                    key=lambda mode: (
                        abs(mode.frequency_ghz - target_frequency_value),
                        mode.index,
                    ),
                )
                competitors.append(competitor.index)
                fields_by_iteration.append(
                    {
                        field.mode_index: field.field_file
                        for field in iteration.fields
                        if field.field_file is not None
                    }
                )
            start_atomic_stage(
                root,
                "field_retention",
                inputs=[energy_validation_path, root / "mode_tracking.json"],
            )
            retention_completion = apply_field_retention(
                root,
                fields_by_iteration,
                target_modes=tracked,
                competitor_modes=competitors,
                policy=FieldRetentionPolicy(final_accepted_iterations=2),
                evidence_id=mode_tracking_evidence_id,
            )
            complete_atomic_stage(
                root,
                "field_retention",
                return_code=0,
                required_outputs=[
                    root / "field_retention_plan.json",
                    retention_completion,
                ],
                parsed_result=retention_completion,
                resource_summary=base_dir / "resource_summary.json",
                owned_children_remaining=False,
            )

        records = _iteration_records(
            parsed_iterations,
            tracked,
            polynomial_order=model.eigenmode.element_order,
            resolved_config_sha256=resolved_hash,
        )
        for record in records:
            write_json(record.model_dump(mode="json"), amr_dir / record.tag / "metrics.json")

        accepted = records[-1]
        accepted_frequency = accepted.tracked_frequency_ghz
        if accepted_frequency is None:
            raise PalaceOutputError("final AMR iteration has no tracked frequency")
        accepted_field = _mode_field(
            parsed_iterations[-1].fields, tracked[-1], parsed_iterations[-1].tag
        )
        sweep_plan = staged_sweep_plan(
            accepted.global_error_indicator_percent,
            numerical_requested,
            physical_requested,
        )
        numerical_requested = sweep_plan.numerical
        physical_requested = sweep_plan.physical
        write_json(sweep_plan.model_dump(mode="json"), root / "scientific_gate.json")

        sweeps: list[SensitivitySweep] = []
        sweep_records: list[SweepPointRecord] = []

        def _run_sweep_point(
            sweep_name: str,
            category: SweepCategory,
            value: float,
            unit: str,
            group_root: Path,
        ) -> tuple[SweepPointRecord, DomainSweepPoint]:
            point_dir = group_root / sweep_name / f"{value:g}{unit if unit == 'um' else ''}"
            point_dir.mkdir(parents=True, exist_ok=True)
            if sweep_name == "substrate_permittivity":
                extent = base_extents
                point_model = quarter_wave_fem_model(
                    layout,
                    mesh_scale=mesh_scale,
                    extents=extent,
                    substrate_permittivity=value,
                )
                # Identical geometry: the base mesh is reused byte-for-byte so
                # the sweep isolates the permittivity assumption.
                mesh_path = point_dir / base_mesh.path.name
                shutil.copy2(base_mesh.path, mesh_path)
                point_mesh = GmshMeshResult(
                    path=mesh_path,
                    runtime_seconds=0.0,
                    element_count=base_mesh.element_count,
                    minimum_quality=base_mesh.minimum_quality,
                    mean_quality=base_mesh.mean_quality,
                )
            else:
                extent = _extents_for(base_extents, sweep_name, value)
                point_model = quarter_wave_fem_model(layout, mesh_scale=mesh_scale, extents=extent)
                point_mesh = _mesh_for(extent, point_dir, "quarter_wave")
            point_mesh_hash = sha256_file(point_mesh.path)
            _, point_postpro, point_run, point_peak = _run_palace_once(
                detected,
                run_dir=point_dir,
                model=point_model,
                mesh=point_mesh,
                refinement=sweep_settings.refinement_config(),
                processes=processes,
                timeout_seconds=timeout_seconds,
                cancel_event=cancel_event,
                max_rss_bytes=(
                    sweep_settings.bounded_policy.max_rss_bytes
                    if sweep_settings.bounded_policy is not None
                    else None
                ),
            )
            point_resolved = _resolved_config(point_postpro)
            resolved_copy = resolved_dir / f"{sweep_name}_{value:g}_resolved.json"
            shutil.copy2(point_resolved, resolved_copy)
            invocations.append(
                _invocation_record(
                    f"{sweep_name}@{value:g}",
                    point_run,
                    detected,
                    processes=processes,
                    mesh_sha256=point_mesh_hash,
                    resolved_config_sha256=sha256_file(resolved_copy),
                    root=root,
                    peak_memory=point_peak,
                )
            )
            for stale_mesh in point_postpro.rglob("*.mesh"):
                stale_mesh.unlink()
            modes = parse_eigenmodes(point_postpro / "eig.csv")
            fields = parse_mode_fields(
                point_postpro / "domain-E.csv",
                region_names=point_model.energy_regions(),
                output_dir=point_postpro,
            )
            mode, field = _select_sweep_mode(
                modes,
                fields,
                reference_frequency_ghz=accepted_frequency,
                reference_electric=accepted_field.electric_participation,
                reference_magnetic=accepted_field.magnetic_participation,
                reference_localization=accepted_field.resonator_localization,
                source=f"{sweep_name}@{value:g}",
            )
            substrate, vacuum = _grouped_participation(field.electric_participation)
            hashes = {
                str(path.resolve().relative_to(root)).replace("\\", "/"): sha256_file(path)
                for path in (
                    point_postpro / "eig.csv",
                    point_postpro / "domain-E.csv",
                    resolved_copy,
                )
            }
            record = SweepPointRecord(
                sweep=sweep_name,
                category=category,
                value=value,
                unit=unit,
                extents=extent,
                mesh_sha256=point_mesh_hash,
                resolved_config_sha256=sha256_file(resolved_copy),
                frequency_ghz=mode.frequency_ghz,
                mode_index=mode.index,
                substrate_participation=substrate,
                vacuum_participation=vacuum,
                electric_participation_by_region=field.electric_participation,
                runtime_seconds=point_run.runtime_seconds,
                output_file_hashes=hashes,
            )
            write_json(record.model_dump(mode="json"), point_dir / "point.json")
            point = DomainSweepPoint(
                value_um=value,
                frequency_ghz=mode.frequency_ghz,
                participation_by_region={"substrate": substrate, "vacuum": vacuum},
                output_file_hashes=hashes,
            )
            return record, point

        for group_root, category, requested in (
            (root / "numerical_domain_sweeps", SweepCategory.NUMERICAL_DOMAIN, numerical_requested),
            (root / "physical_sensitivity", SweepCategory.PHYSICAL_PARAMETER, physical_requested),
        ):
            for sweep_name, values in requested.items():
                unit = PHYSICAL_PARAMETER_METADATA.get(sweep_name, {}).get("unit", "um")
                points: list[DomainSweepPoint] = []
                for value in values:
                    sweep_point_record, point = _run_sweep_point(
                        sweep_name, category, value, unit, group_root
                    )
                    sweep_records.append(sweep_point_record)
                    points.append(point)
                sweeps.append(SensitivitySweep(name=sweep_name, category=category, points=points))
        numerical_files = [
            path for path in (root / "numerical_domain_sweeps").rglob("*") if path.is_file()
        ]
        numerical_record = write_stage_record(
            root,
            stage="numerical_sweeps",
            status="skipped" if not numerical_requested else "complete",
            input_hashes=relative_hashes([root / "mode_tracking.json"], root),
            output_hashes=relative_hashes(numerical_files, root),
            capability=detected,
            upstream_stage_evidence_ids=list(stage_ids),
            notes=([f"{sweep_plan.tier}: {sweep_plan.reason}"] if not numerical_requested else []),
        )
        stage_ids.append(numerical_record.evidence_id)
        if stop_after_stage == "numerical_sweeps":
            return V017BenchmarkResult(status="STAGE_COMPLETE", output_dir=root)
        physical_files = [
            path for path in (root / "physical_sensitivity").rglob("*") if path.is_file()
        ]
        physical_record = write_stage_record(
            root,
            stage="physical_sensitivity",
            status="skipped" if not physical_requested else "complete",
            input_hashes=relative_hashes([root / "mode_tracking.json"], root),
            output_hashes=relative_hashes(physical_files, root),
            capability=detected,
            upstream_stage_evidence_ids=list(stage_ids),
            notes=([f"{sweep_plan.tier}: {sweep_plan.reason}"] if not physical_requested else []),
        )
        stage_ids.append(physical_record.evidence_id)
        if stop_after_stage == "physical_sensitivity":
            return V017BenchmarkResult(status="STAGE_COMPLETE", output_dir=root)
    except (PalaceOutputError, RuntimeError) as exc:
        if atomic_two_state:
            fail_unfinished_atomic_stages(root, reason=str(exc))
        if "RESOURCE_LIMIT_TERMINATED" in str(exc):
            return V017BenchmarkResult(
                status="RESOURCE_LIMIT_TERMINATED",
                output_dir=root,
                reason=str(exc),
            )
        return _finish_invalid(
            root,
            detected,
            layout,
            fem_hash,
            target_frequency,
            repo_root,
            reason="palace_output_invalid",
            detail=str(exc),
            command=None,
        )

    levels = [
        PalaceAMRLevel(
            tag=record.tag,
            refinement_kind="adaptive",
            polynomial_order=record.polynomial_order,
            frequency_ghz=record.tracked_frequency_ghz or 1e-9,
            global_error_indicator_percent=record.global_error_indicator_percent,
            element_error_indicator_file=f"amr/{record.tag}/error-indicators.csv",
            element_error_indicator_sha256=record.output_file_hashes[
                f"amr/{record.tag}/error-indicators.csv"
            ],
            energy_normalization_error_percent=record.energy_normalization_error_percent,
            electric_energy_by_region=record.electric_energy_by_region,
            magnetic_energy_by_region=record.magnetic_energy_by_region,
            participation_by_region={
                "substrate": record.substrate_participation,
                "vacuum": record.vacuum_participation,
            },
            output_file_hashes=record.output_file_hashes,
        )
        for record in records
    ]
    study = PalaceVerificationStudy(
        design_id="quarter_wave_resonator_6ghz_palace_v017",
        solver_version=detected.version,
        solver_artifact_hash=detected.executable_sha256,
        levels=levels,
        sweeps=sweeps,
        independent_reference=None,
    )
    verification = assess_palace_verification(study)
    stop_reason = (
        "tolerance_reached" if len(records) < settings.max_iterations else "max_iterations_reached"
    )
    supplementary = _supplementary_gates(
        detected, records, matches, target_frequency, model, stop_reason=stop_reason
    )
    run_manifest = {
        "schema": "textlayout.palace-run-manifest.v1",
        "generated_at": _timestamp(),
        "git_commit": _git_commit(repo_root),
        "palace_version": detected.version,
        "palace_executable_sha256": detected.executable_sha256,
        "initial_mesh": {
            "path": f"base_mesh/{base_mesh.path.name}",
            "sha256": base_mesh_hash,
            "element_count": base_mesh.element_count,
            "minimum_quality": base_mesh.minimum_quality,
            "mean_quality": base_mesh.mean_quality,
        },
        "final_adapted_mesh": {
            "path": "raw/final_adapted.mesh" if final_adapted_mesh is not None else None,
            "sha256": final_adapted_mesh_hash,
            "retention": (
                "raw solver-owned provenance; kept locally under out/, uploaded by CI "
                "only as an optional expiring artifact, never committed"
            ),
        },
        "polynomial_order": model.eigenmode.element_order,
        "amr": {
            "accepted_iterations": len(records),
            "solved_state_count": len(records),
            "refinement_count": len(records) - 1,
            "adapted_mesh_count": len(records) - 1,
            "saved_mesh_count": (
                settings.bounded_policy.saved_mesh_count
                if settings.bounded_policy is not None
                else int(final_adapted_mesh is not None)
            ),
            "stop_reason": stop_reason,
            "settings": settings.model_dump(mode="json"),
            "final_element_count": records[-1].element_count,
            "final_degrees_of_freedom": records[-1].degrees_of_freedom,
            "final_global_error_indicator_percent": records[-1].global_error_indicator_percent,
        },
        "scientific_gate": sweep_plan.model_dump(mode="json"),
        "resolved_config_sha256": resolved_hash,
        "resource": {
            "decision": resource_decision,
            "peak_used_mb": max(
                (inv.get("peak_memory", {}).get("peak_used_mb", 0) for inv in invocations),
                default=0,
            ),
            "peak_solver_rss_mb": max(
                (inv.get("peak_memory", {}).get("peak_solver_rss_mb", 0) for inv in invocations),
                default=0,
            ),
            "observed_process_group_peak_rss_mb": max(
                (
                    inv.get("peak_memory", {}).get("observed_process_group_peak_rss_mb", 0)
                    for inv in invocations
                ),
                default=0,
            ),
            "palace_reported_peak_memory_mb": max(
                (
                    inv.get("peak_memory", {}).get("palace_reported_peak_memory_mb", 0) or 0
                    for inv in invocations
                ),
                default=0,
            ),
        },
        "invocations": invocations,
    }
    write_json(run_manifest, root / "run_manifest.json")
    write_json(run_manifest["resource"], root / "resource_summary.json")
    invalid_names = {
        gate.name
        for gate in supplementary
        if not gate.passed
        and gate.name
        in {
            "palace_version_exactly_0_17_0",
            "frequencies_finite_and_positive",
            "element_count_increases",
            "degrees_of_freedom_increase",
            "eigenfrequency_not_at_search_window_boundary",
        }
    }
    convergence_blockers = [
        *(gate for gate in verification.gates if not gate.passed),
        *(gate for gate in supplementary if not gate.passed and gate.name not in invalid_names),
    ]
    convergence_blockers = [
        gate for gate in convergence_blockers if gate.name != "independent_reference_target"
    ]
    if invalid_names:
        status = EvidenceStatus.SIMULATION_INVALID
    elif convergence_blockers:
        status = EvidenceStatus.CONVERGENCE_FAILED
    else:
        status = EvidenceStatus.SIMULATION_EXECUTED

    energy_validation = (
        json.loads((root / "field_energy_validation.json").read_text(encoding="utf-8"))
        if (root / "field_energy_validation.json").is_file()
        else {}
    )
    promotion_status = (
        "PHYSICAL_SANITY_PASSED"
        if energy_validation.get("physical_sanity_passed") is True
        else "OUTPUT_PARSED"
    )
    write_json(
        {
            "schema": "textlayout.palace-workflow-status.v1",
            "operational_status": "WORKFLOW_COMPLETED",
            "solver_status": "SOLVER_EXECUTED",
            "parse_status": "OUTPUT_PARSED",
            "promotion_status": promotion_status,
            "scientific_status": status.value,
            "physical_sanity_passed": energy_validation.get("physical_sanity_passed", False),
            "numerically_converged": not convergence_blockers,
            "cross_validated": False,
            "physics_verified": False,
            "retention_completed": (root / "field_retention_completion.json").is_file(),
            "pre_evidence_atomic_stages_completed": all(
                (root / "atomic_stages" / stage / "stage_completed.json").is_file()
                for stage in (
                    "preflight",
                    "mesh_generation",
                    "solve_state_0",
                    "adapt_mesh_0",
                    "solve_state_1",
                    "field_parse",
                    "mode_tracking",
                    "energy_validation",
                    "field_retention",
                )
            ),
        },
        root / "workflow_status.json",
    )

    write_json(
        {
            "schema": "textlayout.palace-convergence.v2",
            "status": status.value,
            "verification_report": verification.model_dump(mode="json"),
            "supplementary_gates": [gate.model_dump(mode="json") for gate in supplementary],
            "amr_iterations": [record.model_dump(mode="json") for record in records],
            "amr_settings": settings.model_dump(mode="json"),
            "amr_stop_reason": stop_reason,
            "sweep_points": [record.model_dump(mode="json") for record in sweep_records],
            "unsupported_physical_parameters": UNSUPPORTED_PHYSICAL_PARAMETERS,
            "physical_parameter_metadata": PHYSICAL_PARAMETER_METADATA,
        },
        root / "convergence.json",
    )

    if atomic_two_state:
        start_atomic_stage(
            root,
            "canonical_evidence",
            inputs=[
                root / "convergence.json",
                root / "run_manifest.json",
                root / "field_retention_completion.json",
                root / "workflow_status.json",
            ],
        )
    evidence = _executed_evidence(
        detected,
        layout=layout,
        fem_hash=fem_hash,
        target_frequency=target_frequency,
        repo_root=repo_root,
        root=root,
        records=records,
        sweep_records=sweep_records,
        status=status,
        command=command,
        runtime_seconds=amr_runtime + sum(r.runtime_seconds for r in sweep_records),
        verification_gates=[*verification.gates, *supplementary],
        invalid_names=invalid_names,
        base_mesh=base_mesh,
        config_path=config_path,
        resolved_hash=resolved_hash,
        final_adapted_mesh_hash=final_adapted_mesh_hash,
    )
    evidence_path = write_canonical(evidence, root / "canonical_evidence.json")
    _write_report(root, status, records, matches, sweep_records, verification, supplementary)
    if atomic_two_state:
        complete_atomic_stage(
            root,
            "canonical_evidence",
            return_code=0,
            required_outputs=[
                evidence_path,
                root / "report.md",
                root / "workflow_status.json",
            ],
            parsed_result=evidence_path,
            resource_summary=base_dir / "resource_summary.json",
            owned_children_remaining=False,
            command=command,
        )
    evidence_record = write_stage_record(
        root,
        stage="evidence_promotion",
        status=status.value,
        input_hashes=relative_hashes([root / "convergence.json", root / "run_manifest.json"], root),
        output_hashes=relative_hashes([root / "canonical_evidence.json"], root),
        command=command,
        return_code=0,
        runtime_seconds=amr_runtime + sum(r.runtime_seconds for r in sweep_records),
        capability=detected,
        upstream_stage_evidence_ids=list(stage_ids),
        notes=["without an independent reference, the maximum valid status is SIMULATION_EXECUTED"],
    )
    stage_ids.append(evidence_record.evidence_id)
    if stop_after_stage == "evidence_promotion":
        return V017BenchmarkResult(
            status=status.value,
            output_dir=root,
            evidence_path=evidence_path,
            tracked_frequency_ghz=records[-1].tracked_frequency_ghz,
        )
    write_stage_record(
        root,
        stage="packet_generation",
        status="complete",
        input_hashes=relative_hashes([root / "canonical_evidence.json"], root),
        output_hashes=relative_hashes(
            [
                root / "report.md",
                root / "run_manifest.json",
                root / "resource_summary.json",
                root / "convergence.json",
                root / "base_amr_validation.json",
            ],
            root,
        ),
        capability=detected,
        upstream_stage_evidence_ids=list(stage_ids),
    )
    return V017BenchmarkResult(
        status=status.value,
        output_dir=root,
        evidence_path=evidence_path,
        tracked_frequency_ghz=records[-1].tracked_frequency_ghz,
    )


def _extents_for(base: DomainExtents, sweep: str, value: float) -> DomainExtents:
    if sweep == "vacuum_or_air_margin":
        return base.model_copy(update={"vacuum_height_um": value})
    if sweep == "substrate_thickness":
        return base.model_copy(update={"substrate_thickness_um": value})
    if sweep == "upper_boundary_distance":
        return base.model_copy(update={"lid_height_um": value})
    if sweep == "lateral_boundary_margin":
        return base.model_copy(update={"lateral_margin_um": value})
    raise ValueError(f"unknown sweep {sweep!r}")


def _supplementary_gates(
    capability: PalaceCapability,
    records: list[AMRIterationRecord],
    matches: list[ModeMatch],
    target_frequency: float,
    model: FEMModel,
    *,
    stop_reason: str,
) -> list[VerificationGate]:
    gates: list[VerificationGate] = []
    gates.append(
        VerificationGate(
            name="palace_version_exactly_0_17_0",
            passed=capability.version == REQUIRED_PALACE_VERSION,
            detail=f"detected {capability.version!r}",
        )
    )
    # Four accepted iterations are preferred; three usable iterations are
    # acceptable only when Palace itself stopped at its declared tolerance.
    enough = len(records) >= 4 or (len(records) >= 3 and stop_reason == "tolerance_reached")
    gates.append(
        VerificationGate(
            name="at_least_four_accepted_amr_iterations",
            passed=enough,
            value=float(len(records)),
            threshold=4.0,
            detail=(
                f"{len(records)} Palace-owned accepted adaptive iterations; "
                f"stop reason: {stop_reason}"
            ),
        )
    )
    elements = [record.element_count for record in records]
    gates.append(
        VerificationGate(
            name="element_count_increases",
            passed=all(a < b for a, b in zip(elements, elements[1:])),
            detail=str(elements),
        )
    )
    dofs = [record.degrees_of_freedom for record in records]
    gates.append(
        VerificationGate(
            name="degrees_of_freedom_increase",
            passed=all(a < b for a, b in zip(dofs, dofs[1:])),
            detail=str(dofs),
        )
    )
    minimum_score = min(
        (
            min(
                match.electric_regional_energy_similarity,
                match.magnetic_regional_energy_similarity,
            )
            for match in matches
        ),
        default=0.0,
    )
    minimum_margin = min((match.margin for match in matches), default=0.0)
    minimum_electric_mac = min((match.electric_field_mac for match in matches), default=0.0)
    minimum_magnetic_mac = min((match.magnetic_field_mac for match in matches), default=0.0)
    minimum_coverage = min(
        (
            min(match.electric_mapped_volume_coverage, match.magnetic_mapped_volume_coverage)
            for match in matches
        ),
        default=0.0,
    )
    maximum_mapping_distance = max(
        (match.maximum_normalized_mapping_distance for match in matches), default=float("inf")
    )
    unmapped_critical = sum(match.unmapped_critical_region_count for match in matches)
    gates.extend(
        [
            VerificationGate(
                name="mapped_volume_coverage_at_least_0p99",
                passed=bool(matches) and minimum_coverage >= 0.99,
                value=minimum_coverage,
                threshold=0.99,
                detail="minimum electric/magnetic mapped integration volume coverage",
            ),
            VerificationGate(
                name="unmapped_critical_region_coverage_zero",
                passed=bool(matches) and unmapped_critical == 0,
                value=unmapped_critical,
                threshold=0,
                detail="unmapped integration cells across tracked comparisons",
            ),
            VerificationGate(
                name="maximum_normalized_mapping_distance_below_0p25",
                passed=bool(matches) and maximum_mapping_distance <= 0.25,
                value=maximum_mapping_distance,
                threshold=0.25,
                detail="maximum centroid mapping distance normalized by local cell length",
            ),
        ]
    )
    gates.append(
        VerificationGate(
            name="electric_field_mac_above_0p95",
            passed=bool(matches) and minimum_electric_mac > 0.95,
            value=minimum_electric_mac,
            threshold=0.95,
            detail="minimum adjacent-iteration electric-field modal assurance criterion",
        )
    )
    gates.append(
        VerificationGate(
            name="magnetic_field_mac_above_0p90",
            passed=bool(matches) and minimum_magnetic_mac > 0.90,
            value=minimum_magnetic_mac,
            threshold=0.90,
            detail="minimum adjacent-iteration magnetic-field modal assurance criterion",
        )
    )
    gates.append(
        VerificationGate(
            name="mode_regional_energy_similarity_above_0p98",
            passed=bool(matches) and minimum_score > 0.98,
            value=minimum_score,
            threshold=0.98,
            detail=(
                "minimum adjacent-iteration regional-energy similarity score; "
                "not spatial field overlap"
            ),
        )
    )
    gates.append(
        VerificationGate(
            name="mode_match_margin_above_0p05",
            passed=bool(matches) and minimum_margin > 0.05,
            value=minimum_margin,
            threshold=0.05,
            detail="minimum winner-versus-runner-up margin",
        )
    )
    all_frequencies = [
        frequency for record in records for frequency in record.candidate_frequencies_ghz
    ]
    gates.append(
        VerificationGate(
            name="frequencies_finite_and_positive",
            passed=bool(all_frequencies)
            and all(math.isfinite(value) and value > 0 for value in all_frequencies),
            detail="every parsed candidate frequency across AMR iterations",
        )
    )
    window_low = model.eigenmode.target_frequency_ghz
    tracked = [
        record.tracked_frequency_ghz
        for record in records
        if record.tracked_frequency_ghz is not None
    ]
    pinned = any(math.isclose(frequency, window_low, rel_tol=1e-6) for frequency in tracked)
    gates.append(
        VerificationGate(
            name="eigenfrequency_not_at_search_window_boundary",
            passed=bool(tracked) and not pinned,
            detail=f"target window floor {window_low} GHz, tracked {tracked}",
        )
    )
    return gates


def _skipped_evidence(
    capability: PalaceCapability,
    layout: Path,
    fem_hash: str,
    target_frequency: float,
    repo_root: Path,
) -> CanonicalEvidence:
    return CanonicalEvidence(
        evidence_id=compute_evidence_id(
            design_id="quarter_wave_resonator_6ghz_palace_v017",
            target_quantity="eigenmode_frequency",
            output_file_hashes={},
            extraction_config_hash=None,
        ),
        design_id="quarter_wave_resonator_6ghz_palace_v017",
        design_hash=sha256_file(layout),
        component="quarter_wave_resonator",
        analysis_scope="palace_017_amr_domain_convergence",
        target_quantity="eigenmode_frequency",
        target_value=target_frequency,
        target_unit="GHz",
        status=EvidenceStatus.SKIPPED_SOLVER_ABSENT,
        skip_reason=capability.unavailable_reason or "Palace is unavailable",
        # F1: no solver ran, so there is no numeric result to classify.
        error_class=ErrorClass.UNKNOWN,
        error_bound_reason="no solver ran; no numeric result to classify",
        input_file_hashes={"fem_model.json": fem_hash},
        git_commit=_git_commit(repo_root),
        timestamp=_timestamp(),
    )


def _finish_invalid(
    root: Path,
    capability: PalaceCapability,
    layout: Path,
    fem_hash: str,
    target_frequency: float,
    repo_root: Path,
    *,
    reason: str,
    detail: str,
    command: list[str] | None,
) -> V017BenchmarkResult:
    evidence = CanonicalEvidence(
        evidence_id=compute_evidence_id(
            design_id="quarter_wave_resonator_6ghz_palace_v017",
            target_quantity="eigenmode_frequency",
            output_file_hashes={},
            extraction_config_hash=None,
        ),
        design_id="quarter_wave_resonator_6ghz_palace_v017",
        design_hash=sha256_file(layout),
        component="quarter_wave_resonator",
        analysis_scope="palace_017_amr_domain_convergence",
        target_quantity="eigenmode_frequency",
        target_value=target_frequency,
        target_unit="GHz",
        status=EvidenceStatus.SIMULATION_INVALID,
        invalidation_reason=f"{reason}: {detail}",
        # F1: the run was rejected, so there is no usable numeric result.
        error_class=ErrorClass.UNKNOWN,
        error_bound_reason=(
            f"run rejected as SIMULATION_INVALID ({reason}); "
            "no usable numeric result to classify"
        ),
        solver_name="Palace",
        solver_version=capability.version,
        solver_executable_sha256=capability.executable_sha256,
        command=command or [],
        input_file_hashes={"fem_model.json": fem_hash},
        git_commit=_git_commit(repo_root),
        timestamp=_timestamp(),
    )
    evidence_path = write_canonical(evidence, root / "canonical_evidence.json")
    (root / "report.md").write_text(
        "# Palace 0.17 quarter-wave AMR benchmark\n\n"
        f'Status: `SIMULATION_INVALID`\n\nreason = "{reason}"\n\n{detail}\n',
        encoding="utf-8",
        newline="\n",
    )
    return V017BenchmarkResult(
        status=EvidenceStatus.SIMULATION_INVALID.value,
        output_dir=root,
        reason=f"{reason}: {detail}",
        evidence_path=evidence_path,
    )


def _executed_evidence(
    capability: PalaceCapability,
    *,
    layout: Path,
    fem_hash: str,
    target_frequency: float,
    repo_root: Path,
    root: Path,
    records: list[AMRIterationRecord],
    sweep_records: list[SweepPointRecord],
    status: EvidenceStatus,
    command: list[str],
    runtime_seconds: float,
    verification_gates: list[VerificationGate],
    invalid_names: set[str],
    base_mesh: GmshMeshResult,
    config_path: Path,
    resolved_hash: str,
    final_adapted_mesh_hash: str | None,
) -> CanonicalEvidence:
    output_hashes: dict[str, str] = {}
    for record in records:
        output_hashes.update(record.output_file_hashes)
    for sweep_record in sweep_records:
        output_hashes.update(sweep_record.output_file_hashes)
    input_hashes = {
        "fem_model.json": fem_hash,
        f"base_mesh/{base_mesh.path.name}": sha256_file(base_mesh.path),
        f"base_mesh/{config_path.name}": sha256_file(config_path),
    }
    extraction = {
        "parser": PARSER,
        "parser_version": PARSER_VERSION,
        "tracked_mode_indices": [record.tracked_mode_index for record in records],
        "resolved_config_sha256": resolved_hash,
        "final_adapted_mesh_sha256": final_adapted_mesh_hash,
        "sweep_resolved_config_sha256": {
            f"{record.sweep}@{record.value:g}": record.resolved_config_sha256
            for record in sweep_records
        },
        "gates": [gate.model_dump(mode="json") for gate in verification_gates],
    }
    extraction_hash = sha256_json(extraction)
    finest = records[-1].tracked_frequency_ghz
    tracked_series = [
        record.tracked_frequency_ghz
        for record in records
        if record.tracked_frequency_ghz is not None
    ]
    frequency_changes = [
        abs(b - a) / max(abs(b), 1e-12) * 100.0 for a, b in zip(tracked_series, tracked_series[1:])
    ]
    sanity_names = {
        "palace_version_exactly_0_17_0",
        "frequencies_finite_and_positive",
        "element_count_increases",
        "degrees_of_freedom_increase",
        "eigenfrequency_not_at_search_window_boundary",
    }
    sanity = [
        SanityCheck(name=gate.name, passed=gate.passed, detail=gate.detail)
        for gate in verification_gates
        if gate.name in sanity_names
    ]
    convergence = ConvergenceMetrics(
        method="palace_native_amr_with_domain_sweeps",
        refinement_levels=len(records),
        delta_percent=frequency_changes[-1] if frequency_changes else None,
        threshold_percent=0.2,
        converged=status is EvidenceStatus.SIMULATION_EXECUTED,
        notes=[
            f"{gate.name}: {'PASS' if gate.passed else 'FAIL'}; {gate.detail}"
            for gate in verification_gates
            if gate.name not in sanity_names
        ],
    )
    error = (finest - target_frequency) / target_frequency * 100.0 if finest is not None else None
    promoted_value = finest if status is EvidenceStatus.SIMULATION_EXECUTED else None
    # F1: the AMR ladder converges by finest-level change, which is not an
    # upper bound on the remaining error (no Richardson/GCI bound is
    # computed here), so the bound stays null with the reason.
    if status is EvidenceStatus.SIMULATION_INVALID:
        error_class = ErrorClass.UNKNOWN
        error_bound_reason = (
            "output failed physical-sanity checks; no usable numeric result to classify"
        )
    elif status is EvidenceStatus.CONVERGENCE_FAILED:
        error_class = ErrorClass.SOLVER
        error_bound_reason = (
            "one or more required convergence gates failed; no converged error bound"
        )
    else:
        error_class = ErrorClass.SOLVER
        error_bound_reason = (
            "AMR ladder converged by finest-level change; no Richardson/GCI bound computed"
        )
    return CanonicalEvidence(
        evidence_id=compute_evidence_id(
            design_id="quarter_wave_resonator_6ghz_palace_v017",
            target_quantity="eigenmode_frequency",
            output_file_hashes=output_hashes,
            extraction_config_hash=extraction_hash,
        ),
        design_id="quarter_wave_resonator_6ghz_palace_v017",
        design_hash=sha256_file(layout),
        component="quarter_wave_resonator",
        analysis_scope="palace_017_amr_domain_convergence",
        target_quantity="eigenmode_frequency",
        target_value=target_frequency,
        target_unit="GHz",
        extracted_quantity="eigenmode_frequency" if promoted_value is not None else None,
        extracted_value=promoted_value,
        extracted_unit="GHz" if promoted_value is not None else None,
        analytical_value=target_frequency,
        analytical_model=(
            "lambda/4 CPW with eps_eff=(1+eps_r)/2; comparison only, not an "
            "independent verification artifact"
        ),
        tolerance_percent=2.0,
        error_percent=error if promoted_value is not None else None,
        status=status,
        error_class=error_class,
        error_bound_reason=error_bound_reason,
        invalidation_reason=(
            "solver output failed physical-sanity checks: " + ", ".join(sorted(invalid_names))
            if status is EvidenceStatus.SIMULATION_INVALID
            else None
        ),
        solver_name="Palace",
        solver_version=capability.version,
        solver_executable_sha256=capability.executable_sha256,
        command=command,
        return_code=0,
        runtime_seconds=runtime_seconds,
        input_file_hashes=input_hashes,
        output_file_hashes=output_hashes,
        parser=PARSER,
        parser_version=PARSER_VERSION,
        extraction_config=extraction,
        extraction_config_hash=extraction_hash,
        convergence=convergence,
        sanity_checks=sanity,
        depends_on=[
            ArtifactDependency(
                role="mesh",
                artifact=str(base_mesh.path),
                sha256=sha256_file(base_mesh.path),
            ),
            *(
                [
                    ArtifactDependency(
                        role="final_adapted_mesh",
                        artifact="raw/final_adapted.mesh",
                        sha256=final_adapted_mesh_hash,
                    )
                ]
                if final_adapted_mesh_hash is not None
                else []
            ),
        ],
        git_commit=_git_commit(repo_root),
        timestamp=_timestamp(),
        warnings=[
            "No independent reference artifact exists for this design, so a fully "
            "converged result is limited to SIMULATION_EXECUTED.",
            "The analytical quarter-wave model is included as a comparison only.",
        ],
    )


def _write_report(
    root: Path,
    status: EvidenceStatus,
    records: list[AMRIterationRecord],
    matches: list[ModeMatch],
    sweep_records: list[SweepPointRecord],
    verification: Any,
    supplementary: list[VerificationGate],
) -> None:
    lines = [
        "# Palace 0.17 quarter-wave AMR benchmark",
        "",
        f"Status: `{status.value}`",
        "",
        "## AMR iterations",
        "",
        "| iteration | elements | ND DOF | order | tracked f (GHz) | global error (%) | "
        "substrate p | runtime (s) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for record in records:
        lines.append(
            "| {} | {} | {} | {} | {} | {:.4f} | {:.6f} | {} |".format(
                record.tag,
                record.element_count,
                record.degrees_of_freedom,
                record.polynomial_order,
                f"{record.tracked_frequency_ghz:.6f}"
                if record.tracked_frequency_ghz is not None
                else "-",
                record.global_error_indicator_percent,
                record.substrate_participation,
                f"{record.runtime_seconds:.1f}" if record.runtime_seconds is not None else "-",
            )
        )
    lines += [
        "",
        "## Mode tracking (regional-energy similarity, not spatial field overlap)",
        "",
    ]
    for match in matches:
        lines.append(
            f"- {match.from_tag} -> {match.to_tag}: mode {match.from_mode} -> "
            f"{match.to_mode}, regional-energy similarity score {match.score:.4f}, "
            f"margin {match.margin:.4f}"
        )

    def _sweep_table(category: SweepCategory, title: str, note: str) -> None:
        lines.extend(
            [
                "",
                f"## {title}",
                "",
                note,
                "",
                "| sweep | value | f (GHz) | substrate p | vacuum p |",
                "| --- | ---: | ---: | ---: | ---: |",
            ]
        )
        for record in sweep_records:
            if record.category is not category:
                continue
            lines.append(
                f"| {record.sweep} | {record.value:g} {record.unit} | "
                f"{record.frequency_ghz:.6f} | {record.substrate_participation:.6f} | "
                f"{record.vacuum_participation:.6f} |"
            )

    _sweep_table(
        SweepCategory.NUMERICAL_DOMAIN,
        "Numerical-domain convergence sweeps",
        "Computational truncation choices; the physics must not depend on these, "
        "so they gate numerical-domain convergence (< 0.2% frequency sensitivity).",
    )
    _sweep_table(
        SweepCategory.PHYSICAL_PARAMETER,
        "Physical sensitivity studies (reported, never gated)",
        "Real device/stack parameters; the frequency is *expected* to move. "
        "Physical sensitivity is not numerical convergence and never fails it.",
    )
    lines += ["", "### Physical parameter ownership", ""]
    for name, meta in PHYSICAL_PARAMETER_METADATA.items():
        lines.append(
            f"- `{name}`: owner {meta['owner']}, {meta['uncertainty_kind']} uncertainty "
            f"({meta['note']})"
        )
    for name, reason in UNSUPPORTED_PHYSICAL_PARAMETERS.items():
        lines.append(f"- `{name}`: not swept — {reason}")
    lines += [
        "",
        "## Uncertainty separation",
        "",
        "- **Mesh-discretization uncertainty**: bounded by the Palace AMR error "
        "indicator and the last-two-iteration frequency change above.",
        "- **Computational-domain uncertainty**: bounded by the numerical-domain sweeps above.",
        "- **Physical-model uncertainty**: shown by the physical sensitivity "
        "studies above; it is a property of the stack assumptions, not the solver.",
        "- **Fabrication/process uncertainty**: not assessed here; substrate "
        "thickness/permittivity spreads above indicate the direction and scale.",
    ]
    lines += ["", "## Gates", ""]
    for gate in [*verification.gates, *supplementary]:
        lines.append(f"- {'PASS' if gate.passed else 'FAIL'} `{gate.name}`: {gate.detail}")
    lines += [
        "",
        "This result has no independent reference artifact; even with every "
        "convergence gate passing it is limited to `SIMULATION_EXECUTED`.",
        "",
    ]
    (root / "report.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")
