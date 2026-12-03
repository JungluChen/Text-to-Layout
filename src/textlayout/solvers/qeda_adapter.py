"""Typed QEDA adapter: fixed two-pin passive PCB symbol/footprint probe.

QEDA is a Node.js/CoffeeScript PCB symbol and land-pattern generator, not a
quantum solver. The bounded scope is the audited fixed probe: generate a local
two-pin passive footprint from explicit dimensions and independently read back
its geometry and pin map. The adapter satisfies
``textlayout.solvers.base.SolverAdapter``; it never substitutes an analytical
estimate, a version probe, or a process exit code for a QEDA execution.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from textlayout.evidence.contract import EvidenceStatus
from textlayout.external.qeda_prepare import prepare_probe
from textlayout.external.qeda_reference import (
    PadReferenceAssessment,
    assess_probe_pad_reference,
)
from textlayout.external.qeda_symbol import decode_probe_symbol
from textlayout.integrations.inventory import tool_cache_roots
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult
from textlayout.solvers.base import require_artifact, run_subprocess

QEDA_VERSION = "0.4.1"
QEDA_EXECUTABLE = "qeda"
QEDA_ENV_VAR = "TEXTLAYOUT_QEDA"
QEDA_CACHE_DIRNAME = "textlayout-qeda"
QEDA_PACKAGE = "node_modules/qeda"

#: QEDA-owned outputs of the fixed probe, relative to the prepared directory.
EXPECTED_OUTPUTS = (
    "kicad/probe.lib",
    "kicad/probe.dcm",
    "kicad/probe.pretty/Resistor_PROBERESISTOR.kicad_mod",
    "kicad/probe.3dshapes/Resistor_PROBERESISTOR.wrl",
)
FOOTPRINT_OUTPUT = "kicad/probe.pretty/Resistor_PROBERESISTOR.kicad_mod"
SYMBOL_OUTPUT = "kicad/probe.lib"


def default_runtime_package() -> Path:
    """Conventional isolated runtime package path (unverified until executed)."""
    return Path.home() / ".cache" / QEDA_CACHE_DIRNAME / QEDA_PACKAGE


def _read_qeda_version(package_dir: Path) -> str | None:
    """Return the declared qeda version, or None when it cannot be read."""
    try:
        data = json.loads((package_dir / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    version = data.get("version")
    return version if isinstance(version, str) else None


def _resolve_runtime_root(candidate: Path) -> Path | None:
    """Map a runtime root, qeda package dir, or qeda executable to the root.

    The root is the directory containing ``node_modules/qeda/package.json``.
    Anything else returns None; discovery never raises.
    """
    try:
        if candidate.is_file():
            if candidate.name not in {"qeda", "qeda.cmd"}:
                return None
            parent = candidate.parent
            root = parent.parent.parent if parent.name == ".bin" else parent
            return root if (root / QEDA_PACKAGE / "package.json").is_file() else None
        if candidate.is_dir():
            if (candidate / QEDA_PACKAGE / "package.json").is_file():
                return candidate
            if (candidate / "package.json").is_file() and candidate.name == "qeda":
                parent = candidate.parent
                return parent.parent if parent.name == "node_modules" else None
            return None
    except OSError:
        return None
    return None


def discover_qeda_runtime(explicit: str | None = None) -> str | None:
    """Return the isolated QEDA runtime root, or None when it is absent.

    Order: explicit path, ``TEXTLAYOUT_QEDA``, ``qeda`` on PATH, then the
    ``.tools`` / ``$HOME/.cache/textlayout-*`` cache roots. Discovery never
    installs, downloads, or executes anything.
    """
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(QEDA_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        root = _resolve_runtime_root(candidate)
        if root is not None:
            return str(root)
    found = shutil.which(QEDA_EXECUTABLE)
    if found:
        root = _resolve_runtime_root(Path(found))
        if root is not None:
            return str(root)
    for cache_root in tool_cache_roots():
        root = _resolve_runtime_root(cache_root)
        if root is not None:
            return str(root)
    return None


def qeda_available(explicit: str | None = None) -> bool:
    """True only when a qeda 0.4.1 runtime and a Node.js executable exist."""
    root = discover_qeda_runtime(explicit)
    if root is None or shutil.which("node") is None:
        return False
    return _read_qeda_version(Path(root) / QEDA_PACKAGE) == QEDA_VERSION


def _node_version(node: str, *, cwd: Path) -> str | None:
    """Best-effort Node.js version probe; advisory only, never a gate.

    Runs in the prepared output directory so a stub executable cannot write
    outside it.
    """
    try:
        completed = subprocess.run(
            [node, "--version"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            cwd=cwd,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    version = completed.stdout.strip()
    return version or None


@dataclass(frozen=True, slots=True)
class QedaAdapter:
    """Fixed-probe QEDA adapter satisfying ``SolverAdapter``."""

    name: str = "qeda"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_qeda_runtime(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return qeda_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed probe inputs; no generation is executed here.

        ``spec``/``geometry``/``technology`` are accepted for protocol
        conformance only: the bounded scope is one fixed probe, so they do not
        alter the prepared inputs. ``output_dir`` must not exist yet; the
        preparation contract never reuses an existing directory.
        """
        _ = (spec, geometry, technology)
        out = Path(output_dir)
        root = self.discover()
        package = Path(root) / QEDA_PACKAGE if root else default_runtime_package()
        try:
            prepared = prepare_probe(out, runtime_package=package)
        except (FileExistsError, FileNotFoundError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="qeda",
                readiness_level=0,
                reason=f"QEDA probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        artifacts = {
            "input": str(out / "library" / "probe.yaml"),
            "script": str(out / "generate.cjs"),
            "manifest": str(prepared.manifest_path),
            "runtime_package": str(package),
        }
        if root:
            artifacts["runtime_root"] = root
        return SimulationResult(
            status="prepared",
            solver="qeda",
            readiness_level=2,
            reason="QEDA probe inputs prepared; no generation executed.",
            output_dir=out,
            artifacts=artifacts,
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
        """Run the prepared probe under Node.js and assess its outputs."""
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="qeda",
                readiness_level=prepared.readiness_level,
                reason="Prepared QEDA run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        package = Path(prepared.artifacts.get("runtime_package", ""))
        if not package.is_absolute() or _read_qeda_version(package) != QEDA_VERSION:
            return SimulationResult(
                status="skipped",
                solver="qeda",
                readiness_level=prepared.readiness_level,
                reason="QEDA 0.4.1 runtime is not installed; returning SKIPPED_SOLVER_ABSENT.",
                output_dir=out,
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        node = executable or shutil.which("node")
        if node is None:
            return SimulationResult(
                status="failed",
                solver="qeda",
                readiness_level=prepared.readiness_level,
                reason="Node.js executable not found; the QEDA runtime cannot run.",
                output_dir=out,
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        script = out / "generate.cjs"
        if not script.is_file():
            return SimulationResult(
                status="failed",
                solver="qeda",
                readiness_level=prepared.readiness_level,
                reason="Prepared generate.cjs is missing.",
                output_dir=out,
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        try:
            completed = run_subprocess(
                [node, "generate.cjs"],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="qeda",
            )
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="qeda",
                readiness_level=prepared.readiness_level,
                reason=f"QEDA probe timed out after {timeout_seconds} seconds.",
                output_dir=out,
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="qeda",
                readiness_level=prepared.readiness_level,
                reason=f"QEDA probe could not start: {exc}",
                output_dir=out,
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        if completed.returncode != 0:
            return SimulationResult(
                status="failed",
                solver="qeda",
                readiness_level=prepared.readiness_level,
                reason=(
                    f"QEDA probe exited with return code {completed.returncode}; "
                    "see qeda.stdout.txt and qeda.stderr.txt."
                ),
                output_dir=out,
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
                command=completed.command,
                return_code=completed.returncode,
                runtime_seconds=completed.runtime_seconds,
            )
        try:
            for relative in EXPECTED_OUTPUTS:
                require_artifact(out / relative, f"QEDA output {relative}")
            assessment = assess_probe_pad_reference((out / FOOTPRINT_OUTPUT).read_bytes())
            symbol = decode_probe_symbol((out / SYMBOL_OUTPUT).read_bytes())
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="qeda",
                readiness_level=prepared.readiness_level,
                reason=f"QEDA ran but its output failed strict parsing: {exc}",
                output_dir=out,
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
                command=completed.command,
                return_code=completed.returncode,
                runtime_seconds=completed.runtime_seconds,
            )
        node_version = _node_version(node, cwd=out)
        solver_version = f"qeda {QEDA_VERSION}" + (
            f" / node {node_version}" if node_version else ""
        )
        quantities: dict[str, Any] = {
            "pad_reference_matches": assessment.pad_reference_matches,
            "max_absolute_error_mm": assessment.max_absolute_error_mm,
            "absolute_tolerance_mm": assessment.absolute_tolerance_mm,
            "reference_id": assessment.reference_id,
            "reference_sha256": assessment.reference_sha256,
            "module_sha256": assessment.module_sha256,
            "symbol_name": symbol.name,
            "symbol_footprint_reference": symbol.footprint_reference,
            "symbol_pin_mapping": dict(symbol.pin_mapping),
            "symbol_raw_date": symbol.raw_date,
            "symbol_body_sha256": symbol.body_sha256,
        }
        artifacts = dict(prepared.artifacts)
        artifacts.update(
            {
                "footprint": str(out / FOOTPRINT_OUTPUT),
                "symbol": str(out / SYMBOL_OUTPUT),
                "documentation": str(out / "kicad/probe.dcm"),
                "vrml": str(out / "kicad/probe.3dshapes/Resistor_PROBERESISTOR.wrl"),
                "stdout": str(completed.stdout_path),
                "stderr": str(completed.stderr_path),
            }
        )
        matches = assessment.pad_reference_matches
        return SimulationResult(
            status="executed",
            solver="qeda",
            readiness_level=4 if matches else 3,
            reason=(
                "QEDA 0.4.1 probe executed; pads match the predeclared reference "
                "within 1e-6 mm."
                if matches
                else "QEDA 0.4.1 probe executed; pads do NOT match the predeclared "
                "reference within 1e-6 mm."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            warnings=(
                "Geometry-only comparison against a fixed two-pin reference; "
                "not IPC certification, electrical simulation, or native KiCad "
                "import validation.",
            ),
            command=completed.command,
            return_code=completed.returncode,
            runtime_seconds=completed.runtime_seconds,
            solver_version=solver_version,
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(
            prepared, executable=executable, timeout_seconds=timeout_seconds
        )

    def parse(self, output: Path) -> PadReferenceAssessment:
        """Assess a QEDA footprint file against the fixed pad reference."""
        return assess_probe_pad_reference(Path(output).read_bytes())

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "qeda"
            and result.status == "executed"
            and result.extracted_quantities.get("pad_reference_matches") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The geometric claim is explicit: pad positions/sizes versus the
        predeclared fixed reference, within the 1e-6 mm tolerance. No physics
        simulation or fabrication claim is implied.
        """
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
        return {
            "schema": "textlayout.qeda-adapter-evidence.v1",
            "solver": "qeda",
            "required_qeda_version": QEDA_VERSION,
            "quantity": "two-pin pad geometry vs predeclared fixed reference",
            "tolerance_mm": 1e-6,
            "status": status.value,
            "parser": "textlayout.external.qeda_reference.assess_probe_pad_reference",
            "symbol_parser": "textlayout.external.qeda_symbol.decode_probe_symbol",
            "result": result.to_dict(),
        }


__all__ = [
    "EXPECTED_OUTPUTS",
    "QEDA_CACHE_DIRNAME",
    "QEDA_ENV_VAR",
    "QEDA_EXECUTABLE",
    "QEDA_VERSION",
    "QedaAdapter",
    "default_runtime_package",
    "discover_qeda_runtime",
    "qeda_available",
]
