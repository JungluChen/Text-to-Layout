"""Retained-snapshot loading for the native desktop workbench.

The workbench opens a byte-identical snapshot of benchmark ``02_cpw_50ohm``,
identified by its input SHA-256. Nothing here touches Qt or runs a solver:
it only reads retained files, verifies them against the snapshot manifest,
and derives the evidence-ribbon stages and draft/stale rules from the real
verification fields — the same contract as the browser reference
(``web/app.js``).

A snapshot is found either as wheel package data
(``textlayout/data/workbench``, shipped via the ``force-include`` in
``pyproject.toml``) or, in a source checkout, under ``web/assets``.
"""

from __future__ import annotations

import hashlib
import importlib.resources as resources
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SNAPSHOT_FILES = ("layout.json", "output.json", "verification.json", "prompt.md", "manifest.json")

#: Unit-labelled numeric intent fields, in display order: key, label, unit.
PARAM_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("center_width_um", "Center width", "µm"),
    ("gap_um", "Gap", "µm"),
    ("length_um", "Length", "µm"),
    ("ground_width_um", "Ground width", "µm"),
)


class SnapshotError(ValueError):
    """The retained snapshot is missing, unreadable, or fails its SHA check."""


@dataclass(frozen=True)
class Snapshot:
    """A verified retained snapshot of benchmark ``02_cpw_50ohm``."""

    prompt: str
    layout: dict[str, Any]
    geometry: dict[str, Any]
    verification: dict[str, Any]
    manifest: dict[str, Any]
    #: Full SHA-256 of the retained ``layout.json`` (the input revision).
    revision: str
    source_dir: Path

    @property
    def revision_short(self) -> str:
        """First 12 hex characters of the input revision, for display."""
        return self.revision[:12]

    @property
    def parameters(self) -> dict[str, float]:
        """Original numeric intent parameters from the retained layout."""
        raw: dict[str, Any] = self.layout["parameters"]
        return {key: float(raw[key]) for key, _label, _unit in PARAM_FIELDS}

    @property
    def technology(self) -> str:
        """Technology of the retained layout (``generic_2metal``)."""
        return str(self.layout["technology"])


@dataclass(frozen=True)
class RibbonStage:
    """One evidence-ribbon stage: name, status label, and drill-down detail."""

    name: str
    status: str
    detail: str


def find_snapshot_dir() -> Path:
    """Locate the retained snapshot directory (wheel data, else checkout)."""
    try:
        packaged = resources.files("textlayout") / "data" / "workbench"
        if (packaged / "manifest.json").is_file():
            return Path(str(packaged))
    except (ModuleNotFoundError, FileNotFoundError):
        pass
    checkout = Path(__file__).resolve().parents[3] / "web" / "assets"
    if (checkout / "manifest.json").is_file():
        return checkout
    raise SnapshotError(
        "Retained 02_cpw_50ohm snapshot not found: expected textlayout/data/workbench "
        "in the installed package or web/assets in a source checkout."
    )


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_snapshot(snapshot_dir: Path | None = None) -> Snapshot:
    """Load and SHA-verify the retained snapshot; raise :class:`SnapshotError`."""
    directory = snapshot_dir or find_snapshot_dir()
    manifest_path = directory / "manifest.json"
    if not manifest_path.is_file():
        raise SnapshotError(f"Snapshot manifest missing: {manifest_path}")
    manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    recorded: dict[str, Any] = manifest.get("files", {})
    for name in SNAPSHOT_FILES:
        if name == "manifest.json":
            continue
        path = directory / name
        if not path.is_file():
            raise SnapshotError(f"Snapshot file missing: {path}")
        expected = recorded.get(name, {}).get("sha256")
        if expected is None:
            raise SnapshotError(f"Snapshot manifest has no SHA-256 for {name}.")
        actual = _sha256_file(path)
        if actual != expected:
            raise SnapshotError(
                f"Snapshot file {name} fails its SHA-256 check "
                f"(expected {expected}, got {actual})."
            )
    layout: dict[str, Any] = json.loads((directory / "layout.json").read_text(encoding="utf-8"))
    geometry: dict[str, Any] = json.loads((directory / "output.json").read_text(encoding="utf-8"))
    verification: dict[str, Any] = json.loads(
        (directory / "verification.json").read_text(encoding="utf-8")
    )
    prompt = (directory / "prompt.md").read_text(encoding="utf-8")
    revision = str(recorded["layout.json"]["sha256"])
    if _sha256_file(directory / "layout.json") != revision:
        raise SnapshotError("Snapshot manifest revision does not match layout.json.")
    return Snapshot(
        prompt=prompt,
        layout=layout,
        geometry=geometry,
        verification=verification,
        manifest=manifest,
        revision=revision,
        source_dir=directory,
    )


def ribbon_stages(snapshot: Snapshot) -> tuple[RibbonStage, ...]:
    """Evidence-ribbon stages derived from the snapshot's real verification fields.

    Reference comparison is ``Unknown`` because that record is absent from the
    benchmark revision; a process exit status is never invented (no solver ran).
    """
    verification = snapshot.verification
    geometry_checks: dict[str, Any] = verification["geometry_verification"]
    simulation: dict[str, Any] = verification["simulation_evidence"]
    physics: dict[str, Any] = verification["physics_verification"]
    geometry_detail = "Retained geometry verification: " + "; ".join(
        f"{check['name']}: {check['status']}" for check in geometry_checks["checks"]
    )
    geometry_detail += ". A geometry pass is not physics validation."
    solver_files: list[str] = simulation["solver_output_files"]
    return (
        RibbonStage(
            name="Inputs",
            status="Original retained inputs",
            detail=(
                f"Original layout SHA-256: {snapshot.revision}. "
                f"Technology {snapshot.technology}. "
                "No new input validation is performed by this preview."
            ),
        ),
        RibbonStage(
            name="Geometry checks",
            status=str(geometry_checks["status"]),
            detail=geometry_detail,
        ),
        RibbonStage(
            name="Solver output",
            status=str(simulation["status"]),
            detail=(
                f"{simulation['note']} solver_executed: {simulation['solver_executed']}. "
                f"Solver output files: {len(solver_files)}. "
                "Process exit status: Unknown; no solver executed."
            ),
        ),
        RibbonStage(
            name="Reference comparison",
            status="Unknown",
            detail=(
                "Missing reference-comparison evidence for this benchmark revision. "
                f"Physics verification status: {physics['status']}. "
                "Analytical estimates must not be promoted to independent solver validation."
            ),
        ),
    )


def validate_parameters(values: dict[str, Any]) -> tuple[bool, dict[str, float]]:
    """Check intent parameters are present, finite, and positive (µm).

    Invalid drafts are reported, not coerced: returns ``(False, {})`` and the
    caller keeps the invalid values on screen for correction.
    """
    parsed: dict[str, float] = {}
    for key, _label, _unit in PARAM_FIELDS:
        raw = values.get(key)
        try:
            number = float(raw)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return False, {}
        if not math.isfinite(number) or number <= 0:
            return False, {}
        parsed[key] = number
    return True, parsed


def is_stale(prompt: str, parameters: dict[str, float], snapshot: Snapshot) -> bool:
    """True when the draft differs from the retained snapshot's inputs.

    Editing the prompt or any numeric field marks the retained results
    "From an earlier revision"; restoring the originals clears the marker.
    """
    if prompt != snapshot.prompt:
        return True
    original = snapshot.parameters
    return any(parameters.get(key) != original[key] for key, _label, _unit in PARAM_FIELDS)


def draft_digest(prompt: str, parameters: dict[str, float]) -> str:
    """Immutable input digest for a draft revision (new runs reference it)."""
    canonical = json.dumps(
        {"prompt": prompt, "parameters": parameters}, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
