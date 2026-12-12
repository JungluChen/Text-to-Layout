"""Assemble a full openEMS evidence report from a completed (or failed) run.

One honest document per device: what was targeted, what the solver actually
produced, how the model was set up (mesh / ports / boundaries / excitation),
whether the run converged, and the resulting status classification — plus a
diagnosis section whenever the classification is anything short of
PHYSICS_VERIFIED. The report never invents fields: everything is read from
the run directory's own artifacts (driver, manifest, solver logs, Touchstone).
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from textlayout.simulation.convergence_order import GridLevel
from textlayout.simulation.models import SimulationResult
from textlayout.simulation.openems_gci_gate import (
    GCIGateVerdict,
    OpenEMSQuantity,
    assess_openems_gci_gate,
    gci_threshold_percent,
    promotion_allowed,
    single_mesh_note,
)

OPENEMS_EVIDENCE_SCHEMA = "textlayout.openems-evidence.v1"

_MESH_RE = re.compile(r"^mesh\.[xyz] = .*$", re.M)
_PORT_RE = re.compile(r"^\[CSX, port\{\d\}\] = Add\w+Port\(.*$", re.M)
_BC_RE = re.compile(r"^FDTD = SetBoundaryCond\((.*)\);$", re.M)
_EXCITE_RE = re.compile(r"^FDTD = (InitFDTD|SetGaussExcite)\((.*)\);$", re.M)
_ENERGY_RE = re.compile(r"Energy:.*\((\s*-?\d+(?:\.\d+)?)dB\)")
_EXCITE_LEN_RE = re.compile(r"Excitation signal length is:\s+(\d+)\s+timesteps")
_TIMESTEP_RE = re.compile(r"Timestep:\s+(\d+)")


def _driver_summary(driver_path: Path) -> dict[str, Any]:
    if not driver_path.is_file():
        return {"available": False}
    text = driver_path.read_text(encoding="utf-8")
    bc = _BC_RE.search(text)
    return {
        "available": True,
        "mesh_lines": _MESH_RE.findall(text),
        "ports": _PORT_RE.findall(text),
        "boundary_conditions": bc.group(1) if bc else None,
        "excitation": [" = ".join(m) for m in _EXCITE_RE.findall(text)],
    }


def _convergence_summary(stdout_path: Path | None) -> dict[str, Any]:
    if stdout_path is None or not stdout_path.is_file():
        return {"log_available": False}
    text = stdout_path.read_text(encoding="utf-8", errors="replace")
    energies = [float(v) for v in _ENERGY_RE.findall(text)]
    timesteps = [int(v) for v in _TIMESTEP_RE.findall(text)]
    excite = _EXCITE_LEN_RE.search(text)
    excite_ts = int(excite.group(1)) if excite else None
    final_ts = timesteps[-1] if timesteps else None
    return {
        "log_available": True,
        "final_timestep": final_ts,
        "excitation_length_timesteps": excite_ts,
        "excitation_fully_recorded": (
            bool(final_ts and excite_ts and final_ts >= 0.9 * excite_ts)
            if (final_ts and excite_ts)
            else None
        ),
        "final_energy_decay_db": energies[-1] if energies else None,
        "energy_tail_db": energies[-5:],
        "energy_plateaued": (len(energies) >= 5 and max(energies[-5:]) - min(energies[-5:]) < 0.2),
    }


def classify(
    result: SimulationResult, *, mesh_ladder_gate: GCIGateVerdict | None = None
) -> tuple[str, str]:
    """(status_label, reason) under the project evidence vocabulary.

    F7: an executed, in-tolerance result is promoted to PHYSICS_VERIFIED
    only when ``mesh_ladder_gate`` is a passing >=3-point GCI gate verdict.
    With no gate assessed (a single-mesh result) or a failing gate it stays
    SIMULATION_EXECUTED -- executed evidence, NOT physics-verified.
    """
    if result.status == "skipped":
        return "SKIPPED_SOLVER_ABSENT", result.reason
    if result.status == "failed":
        return "SIMULATION_FAILED", result.reason
    if result.status == "executed":
        comparison = result.target_comparison or {}
        if comparison.get("within_tolerance") and result.physics_verified:
            if mesh_ladder_gate is not None and promotion_allowed(mesh_ladder_gate):
                return (
                    "PHYSICS_VERIFIED",
                    "Real solver output parsed; convergence gates passed; extracted "
                    f"value within {comparison.get('tolerance_pct')}% of target; "
                    f"mesh-ladder GCI {mesh_ladder_gate.gci_percent}% below the gate.",
                )
            gate_reason = (
                "no mesh ladder was assessed (single-mesh, no GCI)"
                if mesh_ladder_gate is None
                else (
                    f"mesh-ladder gate returned {mesh_ladder_gate.verdict} "
                    f"(GCI {mesh_ladder_gate.gci_percent}%)"
                )
            )
            return (
                "SIMULATION_EXECUTED",
                "Real solver output parsed and within tolerance, but F7 refuses "
                f"promotion: {gate_reason} -- a >=3-point mesh ladder with a "
                "passing GCI is required before PHYSICS_VERIFIED.",
            )
        return (
            "SIMULATION_EXECUTED",
            "Real solver output parsed, but the extracted value misses the "
            "target tolerance — executed evidence, NOT physics-verified.",
        )
    return "SIMULATION_INPUT_PREPARED", result.reason


def _gate_record(gate: GCIGateVerdict | None, *, quantity: OpenEMSQuantity) -> dict[str, Any]:
    """The F7 mesh-ladder gate as a JSON-serialisable report section."""
    if gate is None:
        return {
            "assessed": False,
            "verdict": "NOT_ASSESSED",
            "threshold_percent": gci_threshold_percent(quantity),
            "notes": [single_mesh_note(quantity)],
        }
    return {
        "assessed": True,
        "verdict": gate.verdict,
        "gci_percent": gate.gci_percent,
        "observed_order": gate.observed_order,
        "extrapolated_value": gate.extrapolated_ghz,
        "reference_within_gci_band": gate.reference_within_gci_band,
        "threshold_percent": gci_threshold_percent(quantity),
        "n_levels": gate.n_levels,
        "notes": list(gate.notes),
    }


def build_openems_evidence(
    result: SimulationResult,
    *,
    device_type: str,
    target_value: float | None,
    target_unit: str,
    diagnosis: list[str] | None = None,
    mesh_ladder: list[GridLevel] | None = None,
    mesh_quantity: OpenEMSQuantity = "f0",
    mesh_reference: float | None = None,
    mesh_expected_order: float | None = 2.0,
) -> dict[str, Any]:
    """Assemble the evidence report, applying the F7 mesh-ladder gate.

    ``mesh_ladder`` is the >=3-point refinement sequence (finest last) the
    extracted value was taken from; when supplied, the gate is assessed
    against ``mesh_reference`` (default: ``target_value``) and promotion to
    PHYSICS_VERIFIED requires it to pass. When omitted, no gate is assessed
    and the result stays SIMULATION_EXECUTED (single-mesh, no GCI).
    ``mesh_expected_order`` is the discretisation's declared formal order
    (default 2.0: openEMS' Yee FDTD scheme is second-order accurate); the
    gate needs it, or a fourth ladder level, to establish the asymptotic
    range.
    """
    gate: GCIGateVerdict | None = None
    if mesh_ladder is not None:
        reference = mesh_reference if mesh_reference is not None else target_value
        if reference is None:
            raise ValueError(
                "a mesh ladder needs a reference value (mesh_reference or target_value)"
            )
        gate = assess_openems_gci_gate(
            mesh_ladder,
            quantity=mesh_quantity,
            reference=reference,
            expected_order=mesh_expected_order,
        )
    artifacts = dict(result.artifacts)
    run_dir = Path(result.output_dir) if result.output_dir else None
    driver = Path(artifacts["driver"]) if "driver" in artifacts else None
    if driver is not None and not driver.is_absolute() and run_dir is not None:
        driver = run_dir / driver.name if not driver.is_file() else driver
    stdout = Path(artifacts["solver_stdout"]) if "solver_stdout" in artifacts else None

    status_label, reason = classify(result, mesh_ladder_gate=gate)
    comparison = result.target_comparison or {}
    report: dict[str, Any] = {
        "schema": OPENEMS_EVIDENCE_SCHEMA,
        "device_type": device_type,
        "status": status_label,
        "reason": reason,
        "target_value": target_value,
        "target_unit": target_unit,
        "extracted_quantities": dict(result.extracted_quantities),
        "error_percent": comparison.get("error_pct"),
        "tolerance_percent": comparison.get("tolerance_pct"),
        "within_tolerance": comparison.get("within_tolerance"),
        "mesh_ladder_gate": _gate_record(gate, quantity=mesh_quantity),
        "solver_backend": result.solver,
        "solver_version": result.solver_version,
        "solver_command": list(result.command or ()),
        "runtime_seconds": result.runtime_seconds,
        "raw_output_paths": artifacts,
        "touchstone_path": artifacts.get("touchstone"),
        "model_setup": _driver_summary(driver) if driver else {"available": False},
        "convergence": _convergence_summary(stdout),
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if status_label != "PHYSICS_VERIFIED":
        report["known_issue"] = diagnosis or [reason]
    return report


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        f"# openEMS evidence — {report['device_type']}",
        "",
        f"- **Status:** **{report['status']}**",
        f"- **Reason:** {report['reason']}",
        f"- **Target:** {report['target_value']} {report['target_unit']}",
        f"- **Solver:** `{report['solver_backend']}` ({report.get('solver_version')})",
        f"- **Runtime:** {report.get('runtime_seconds')} s",
        f"- **Generated:** {report['timestamp']}",
        "",
        "## Extracted quantities",
        "",
        "```json",
        json.dumps(report["extracted_quantities"], indent=2),
        "```",
        "",
        f"- Error vs target: **{report.get('error_percent')}%** "
        f"(tolerance {report.get('tolerance_percent')}%, "
        f"within: {report.get('within_tolerance')})",
        "",
        "## Mesh ladder (F7)",
        "",
        "```json",
        json.dumps(report.get("mesh_ladder_gate"), indent=2),
        "```",
        "",
        "## Convergence",
        "",
        "```json",
        json.dumps(report["convergence"], indent=2),
        "```",
        "",
        "## Model setup (from the generated Octave driver)",
        "",
        "```json",
        json.dumps(report["model_setup"], indent=2),
        "```",
    ]
    if "known_issue" in report:
        lines += ["", "## Known issue / diagnosis", ""]
        lines += [f"- {item}" for item in report["known_issue"]]
    lines += [
        "",
        "## Honesty statement",
        "",
        "Only `PHYSICS_VERIFIED` means: real solver output, parsed cleanly,",
        "convergence gates passed, the extracted value within the stated",
        "tolerance of the target, AND a >=3-point mesh ladder whose GCI is",
        "below the F7 threshold (0.5% for f0, 1% for Z0). Every other label",
        "is exactly what it says.",
        "Nothing here is fabrication-ready.",
        "",
    ]
    return "\n".join(lines)


def write_openems_evidence(
    result: SimulationResult,
    out_dir: str | Path,
    *,
    device_type: str,
    target_value: float | None,
    target_unit: str,
    stem: str,
    diagnosis: list[str] | None = None,
    mesh_ladder: list[GridLevel] | None = None,
    mesh_quantity: OpenEMSQuantity = "f0",
    mesh_reference: float | None = None,
    mesh_expected_order: float | None = 2.0,
) -> dict[str, str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    report = build_openems_evidence(
        result,
        device_type=device_type,
        target_value=target_value,
        target_unit=target_unit,
        diagnosis=diagnosis,
        mesh_ladder=mesh_ladder,
        mesh_quantity=mesh_quantity,
        mesh_reference=mesh_reference,
        mesh_expected_order=mesh_expected_order,
    )
    json_path = out / f"{stem}.json"
    md_path = out / f"{stem}.md"
    json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
