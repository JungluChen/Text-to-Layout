"""Minimal Palace energy-field EPR comparison — EXPERIMENTAL, NOT VALIDATED.

This harness compares the analytical surface-scaling EPR estimate
(:class:`~textlayout.epr.backends.AnalyticalEPRBackend`) against
participations derived from a Palace eigenmode field-energy export
(parsed by :class:`~textlayout.epr.backends.FieldEnergyImportBackend`).

What it is and is not:

- It does **not** run Palace. No Palace binary is executed by this module;
  the Palace side comes from a field-energy export file the caller supplies
  (the per-region electric-energy integrals a Palace eigenmode solve plus a
  field-energy post-process would produce). If no export is supplied, the
  comparison is ``PALACE_UNAVAILABLE`` and only the analytical side is
  returned — never a fabricated Palace side.
- It does **not** validate anything. Every result carries
  ``validated=False`` and the status ``EXPERIMENTAL_COMPARISON``; the
  relative differences it reports are a *disagreement diagnostic* between
  two uncalibrated models, not an error bar. A small difference would not
  prove the analytical model right, and a large difference does not prove
  it wrong — the analytical side is an order-of-magnitude scaling model
  (Wenner et al. 2011 scale) and the export side is only as good as the
  mesh, mode, and region definitions behind the export.
- The fixed-mesh fixture test (``tests/fixtures/``) uses a small synthetic
  export labelled as a fixture, so the harness math can be exercised in CI
  with no Palace binary installed. Fixture results are labelled as such in
  the comparison provenance and must never be quoted as Palace results.

To turn this into a real validation one day, the missing pieces are: a
pinned Palace version + executable hash, a mesh-convergence study on the
export, measured loss tangents for the actual process, and agreement
against a fabricated device — none of which this module claims.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from textlayout.epr.backends import AnalyticalEPRBackend, FieldEnergyImportBackend
from textlayout.epr.materials import MaterialsDB
from textlayout.epr.models import EPR_STATUS_SKIPPED, EPRResult
from textlayout.schemas.dsl import LayoutSpec

#: The Palace side came from a field-energy export; the comparison is
#: experimental and asserts nothing about either model.
PALACE_COMPARISON_STATUS_EXPERIMENTAL = "EXPERIMENTAL_COMPARISON"
#: No Palace export was available, so no comparison was performed.
PALACE_COMPARISON_STATUS_UNAVAILABLE = "PALACE_UNAVAILABLE"


def find_palace_executable() -> str | None:
    """Locate a Palace binary, honouring ``TEXTLAYOUT_PALACE``; None if absent.

    Only used to *report* availability in the comparison provenance. This
    harness never executes the binary.
    """
    env = os.environ.get("TEXTLAYOUT_PALACE")
    if env and Path(env).is_file():
        return env
    return shutil.which("palace")


class RegionComparison(BaseModel):
    """Per-region participation difference between the two EPR sides."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    region: str
    p_analytical: float = Field(ge=0.0, le=1.0)
    p_palace: float = Field(ge=0.0, le=1.0)
    abs_diff: float = Field(ge=0.0)
    #: Relative difference vs the analytical value; None when it is zero.
    rel_diff: float | None = Field(default=None, ge=0.0)


class PalaceEPRComparison(BaseModel):
    """Result of comparing analytical EPR against a Palace field-energy export."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    component: str
    frequency_ghz: float = Field(gt=0.0)
    status: str = Field(
        description="EXPERIMENTAL_COMPARISON or PALACE_UNAVAILABLE (never a validation claim)"
    )
    #: Always False. No comparison produced by this harness validates either side.
    validated: bool = False
    analytical: EPRResult
    palace: EPRResult | None = Field(
        default=None,
        description="Field-energy-import result; None when no export was available.",
    )
    region_diffs: list[RegionComparison] = Field(default_factory=list)
    max_rel_diff: float | None = Field(
        default=None,
        description="Largest per-region relative difference; None when no comparison ran.",
    )
    notes: list[str] = Field(default_factory=list)
    provenance: dict[str, str] = Field(default_factory=dict)


def compare_palace_epr(
    spec: LayoutSpec,
    *,
    frequency_ghz: float,
    palace_export_path: str | Path | None = None,
    materials: MaterialsDB | None = None,
) -> PalaceEPRComparison:
    """Compare analytical EPR against a Palace field-energy export.

    ``palace_export_path`` is a ``textlayout.field-energy-export.v1`` file.
    When it is omitted (or the Palace binary is absent) the result is
    ``PALACE_UNAVAILABLE`` with the analytical side only. The Palace binary
    is never executed here; running Palace and producing the export is a
    separate, explicitly manual step until a Palace runner is wired in.
    """
    analytical = AnalyticalEPRBackend().analyze(
        spec, frequency_ghz=frequency_ghz, materials=materials
    )
    palace_binary = find_palace_executable()
    provenance = {
        "analytical_backend": analytical.backend,
        "palace_binary": palace_binary or "not found",
        "palace_execution": "not executed by this harness",
    }
    base_notes = [
        (
            "EXPERIMENTAL — NOT VALIDATED: this comparison does not validate "
            "either EPR side. See module docstring for what is missing."
        ),
    ]

    if palace_export_path is None:
        return PalaceEPRComparison(
            component=spec.component,
            frequency_ghz=frequency_ghz,
            status=PALACE_COMPARISON_STATUS_UNAVAILABLE,
            analytical=analytical,
            notes=base_notes
            + [
                (
                    "No Palace field-energy export was supplied, so no comparison "
                    "was performed; only the analytical scaling estimate is reported."
                ),
                "Palace binary "
                + ("found at " + palace_binary if palace_binary else "not found")
                + " (reported for provenance only; it was not executed).",
            ],
            provenance=provenance,
        )

    export = Path(palace_export_path)
    if not export.is_file():
        raise FileNotFoundError(
            f"Palace field-energy export not found: {export} — refusing to "
            "compare against a missing Palace side"
        )
    provenance["palace_export"] = str(export)
    palace = FieldEnergyImportBackend(export).analyze(
        spec, frequency_ghz=frequency_ghz, materials=materials
    )
    if palace.status == EPR_STATUS_SKIPPED:
        raise ValueError(f"Palace field-energy export {export} could not be parsed")

    analytical_by_region = {r.region: r.p_electric for r in analytical.participations}
    region_diffs: list[RegionComparison] = []
    for record in palace.participations:
        p_ref = analytical_by_region.get(record.region)
        if p_ref is None:
            continue
        abs_diff = abs(record.p_electric - p_ref)
        region_diffs.append(
            RegionComparison(
                region=record.region,
                p_analytical=p_ref,
                p_palace=record.p_electric,
                abs_diff=abs_diff,
                rel_diff=(abs_diff / p_ref) if p_ref > 0 else None,
            )
        )
    rel_diffs = [d.rel_diff for d in region_diffs if d.rel_diff is not None]
    return PalaceEPRComparison(
        component=spec.component,
        frequency_ghz=frequency_ghz,
        status=PALACE_COMPARISON_STATUS_EXPERIMENTAL,
        analytical=analytical,
        palace=palace,
        region_diffs=region_diffs,
        max_rel_diff=max(rel_diffs) if rel_diffs else None,
        notes=base_notes
        + [
            (
                "Palace side: participations parsed from a field-energy export "
                f"({export.name}); the Palace eigenmode solve itself was not run "
                "by this harness and its mesh/mode are the export's own claim."
            ),
            (
                "Differences are disagreement diagnostics between two uncalibrated "
                "models, not error bars; see the module docstring."
            ),
        ],
        provenance=provenance,
    )


__all__ = [
    "PALACE_COMPARISON_STATUS_EXPERIMENTAL",
    "PALACE_COMPARISON_STATUS_UNAVAILABLE",
    "PalaceEPRComparison",
    "RegionComparison",
    "compare_palace_epr",
    "find_palace_executable",
]
