"""Process-rule calculators for the gallery (TheoryResult-style).

These are the DRC-*style* checks a PDK deck cannot express: evaporation
step coverage, lift-off resist rules, overlay/overlap budgets, wet-etch
undercut. Each calculator follows the theory-calculator pattern
(``src/textlayout/quantum/theory.py``): frozen dataclass result with
``valid`` / ``assumptions`` / ``warnings`` / ``references``, ``None`` on
out-of-domain, ``ValueError`` on bad inputs, schema
``textlayout.gallery.<calculator>.v1``.

Validity convention: out-of-domain → ``valid=False`` with the affected
value ``None``, never silent extrapolation. A ``valid=False`` result is a
failed premise, not a failed layout — the gallery entry that depends on
it must say so.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, fields
from typing import Any, ClassVar, Mapping

RESEARCH = "process-profiles-research.md"
CH16 = "theory-foundation/16-cpw-low-temperature-kinetic-inductance.md"
CH17 = "theory-foundation/17-materials-effects-design-rules.md"


def _finite(value: float, name: str) -> float:
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return value


def _positive(value: float, name: str) -> float:
    _finite(value, name)
    if value <= 0:
        raise ValueError(f"{name} must be > 0, got {value!r}")
    return value


def _nonnegative(value: float, name: str) -> float:
    _finite(value, name)
    if value < 0:
        raise ValueError(f"{name} must be >= 0, got {value!r}")
    return value


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(v) for v in value]
    return value


@dataclass(frozen=True)
class GalleryResult:
    """Shared evidence-style serialisation for gallery calculators."""

    valid: bool
    assumptions: tuple[str, ...]
    warnings: tuple[str, ...]
    references: tuple[str, ...]

    _calculator: ClassVar[str] = "gallery"

    def to_dict(self) -> dict[str, Any]:
        meta = {"valid", "assumptions", "warnings", "references"}
        values = {
            f.name: _jsonable(getattr(self, f.name))
            for f in fields(self)
            if f.name not in meta and not f.name.startswith("_")
        }
        return {
            "schema": f"textlayout.gallery.{self._calculator}.v1",
            "calculator": self._calculator,
            "valid": self.valid,
            "values": values,
            "assumptions": list(self.assumptions),
            "warnings": list(self.warnings),
            "references": list(self.references),
        }


# ---------------------------------------------------------------------------
# Evaporation step rule (forbidden combo F1)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EvaporationStepResult(GalleryResult):
    """Evaporated metal crossing a step: open-circuit risk (F1)."""

    _calculator: ClassVar[str] = "evaporation-step"

    step_height_nm: float = 0.0
    film_thickness_nm: float = 0.0
    step_to_film_ratio: float | None = None
    verdict: str = ""


def evaporation_step_check(step_height_nm: float, film_thickness_nm: float) -> EvaporationStepResult:
    """Check whether evaporated metal survives a step of ``step_height_nm``.

    Evaporation is line-of-sight: step coverage is ~0 on vertical
    sidewalls, so a step taller than the film is an open circuit (F1).
    A step above 80% of the film is flagged as marginal — the film
    thins on the sidewall before it opens.
    """
    step = _nonnegative(step_height_nm, "step_height_nm")
    film = _positive(film_thickness_nm, "film_thickness_nm")
    ratio = step / film
    assumptions = (
        "Evaporation is line-of-sight; sidewall coverage ~0 (cosine flux).",
        "Step is vertical; a sloped step or tilt/rotation improves coverage and is not modelled.",
    )
    references = (RESEARCH + " §2 (F1)", "Rogue Valley Microdevices, e-beam vs sputter guide")
    if ratio > 1.0:
        return EvaporationStepResult(
            valid=False,
            assumptions=assumptions,
            warnings=("Step taller than the film: evaporated metal opens at the step edge (F1).",),
            references=references,
            step_height_nm=step,
            film_thickness_nm=film,
            step_to_film_ratio=round(ratio, 4),
            verdict="FAIL: open circuit (F1)",
        )
    warnings: tuple[str, ...] = ()
    if ratio > 0.8:
        warnings = ("Step above 80% of film thickness: marginal coverage, verify with a step-coverage test structure.",)
    return EvaporationStepResult(
        valid=True,
        assumptions=assumptions,
        warnings=warnings,
        references=references,
        step_height_nm=step,
        film_thickness_nm=film,
        step_to_film_ratio=round(ratio, 4),
        verdict="PASS: step covered by film thickness",
    )


# ---------------------------------------------------------------------------
# Lift-off rules (forbidden combo F2 + spacing rule of thumb)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LiftOffResult(GalleryResult):
    """Lift-off feasibility: resist ratio and min spacing."""

    _calculator: ClassVar[str] = "lift-off"

    resist_thickness_nm: float = 0.0
    metal_thickness_nm: float = 0.0
    resist_to_metal_ratio: float | None = None
    min_spacing_um: float | None = None
    verdict: str = ""


def lift_off_check(
    resist_thickness_nm: float,
    metal_thickness_nm: float,
    spacing_um: float | None = None,
) -> LiftOffResult:
    """Check lift-off: resist ≥ 3× metal; spacing ≥ ~2× resist (rule of thumb).

    The 3:1 ratio is well-established (Bal et al. 2021: 0.7 µm undercut
    for 200 nm Al). The 2× spacing rule is a rule of thumb, flagged
    ``rough`` — a dense pattern needs a spacing-sweep test structure,
    not this calculator.
    """
    resist = _positive(resist_thickness_nm, "resist_thickness_nm")
    metal = _positive(metal_thickness_nm, "metal_thickness_nm")
    ratio = resist / metal
    assumptions = (
        "Bilayer resist with undercut ≥ metal thickness; solvent lift-off (hot NMP/acetone).",
        "Spacing rule (≥2× resist thickness) is a rule of thumb, not a measured spec.",
    )
    references = (
        RESEARCH + " §2 (lift-off rule of thumb)",
        "Bal et al. 2021 (arXiv:2005.10908): 0.7 µm undercut for 200 nm Al",
    )
    spacing_ok: bool | None = None
    if spacing_um is not None:
        spacing = _positive(spacing_um, "spacing_um")
        spacing_ok = spacing >= 2.0 * resist / 1000.0
    if ratio < 3.0:
        return LiftOffResult(
            valid=False,
            assumptions=assumptions,
            warnings=("Resist thinner than 3× metal: sidewall coating bridges film to resist (F2).",),
            references=references,
            resist_thickness_nm=resist,
            metal_thickness_nm=metal,
            resist_to_metal_ratio=round(ratio, 4),
            min_spacing_um=(2.0 * resist / 1000.0),
            verdict="FAIL: resist too thin for lift-off (F2)",
        )
    if spacing_ok is False:
        return LiftOffResult(
            valid=False,
            assumptions=assumptions,
            warnings=("Spacing below ~2× resist thickness: dense features merge during lift-off (rule of thumb).",),
            references=references,
            resist_thickness_nm=resist,
            metal_thickness_nm=metal,
            resist_to_metal_ratio=round(ratio, 4),
            min_spacing_um=round(2.0 * resist / 1000.0, 4),
            verdict="FAIL: spacing too dense for lift-off",
        )
    return LiftOffResult(
        valid=True,
        assumptions=assumptions,
        warnings=(),
        references=references,
        resist_thickness_nm=resist,
        metal_thickness_nm=metal,
        resist_to_metal_ratio=round(ratio, 4),
        min_spacing_um=round(2.0 * resist / 1000.0, 4),
        verdict="PASS: lift-off rules satisfied",
    )


# ---------------------------------------------------------------------------
# Overlay / overlap budget (junction-to-pad patch, layer avoidance)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OverlayOverlapResult(GalleryResult):
    """Whether an overlap survives the overlay error plus margin."""

    _calculator: ClassVar[str] = "overlay-overlap"

    overlap_um: float = 0.0
    overlay_um: float = 0.0
    margin_um: float = 0.0
    required_overlap_um: float | None = None
    slack_um: float | None = None
    verdict: str = ""


def overlay_overlap_check(overlap_um: float, overlay_um: float, margin_um: float = 0.0) -> OverlayOverlapResult:
    """Check an overlap against overlay error: overlap ≥ overlay + margin.

    Applies to junction-to-pad patches (overlap ≥ 1–2 µm for contact,
    research §5) and to the gallery's layer-avoidance routing, where the
    *clearance* between layers that must not meet plays the same role as
    an overlap: misregistration by the overlay error must not close it.
    """
    overlap = _nonnegative(overlap_um, "overlap_um")
    overlay = _nonnegative(overlay_um, "overlay_um")
    margin = _nonnegative(margin_um, "margin_um")
    required = overlay + margin
    slack = overlap - required
    assumptions = (
        "Overlay error is the 1-sigma layer-to-layer registration error; worst case is the full error in one direction.",
        "Margin is a design choice, not a process parameter; 0 means the design relies on the full overlay budget.",
    )
    references = (RESEARCH + " §3 (overlay), §5 (patch overlap ≥ 1–2 µm)",)
    if slack < 0:
        return OverlayOverlapResult(
            valid=False,
            assumptions=assumptions,
            warnings=(f"Overlap {overlap} µm is below the required {required} µm (overlay + margin): misregistration opens the contact.",),
            references=references,
            overlap_um=overlap,
            overlay_um=overlay,
            margin_um=margin,
            required_overlap_um=round(required, 4),
            slack_um=round(slack, 4),
            verdict="FAIL: overlap does not survive overlay error",
        )
    return OverlayOverlapResult(
        valid=True,
        assumptions=assumptions,
        warnings=(),
        references=references,
        overlap_um=overlap,
        overlay_um=overlay,
        margin_um=margin,
        required_overlap_um=round(required, 4),
        slack_um=round(slack, 4),
        verdict="PASS: overlap survives overlay error",
    )


# ---------------------------------------------------------------------------
# Wet-etch undercut rule (forbidden combo F3)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WetEtchResult(GalleryResult):
    """Whether a wet-etched feature survives isotropic undercut (F3)."""

    _calculator: ClassVar[str] = "wet-etch"

    feature_width_um: float = 0.0
    film_thickness_um: float = 0.0
    undercut_um: float | None = None
    remaining_width_um: float | None = None
    verdict: str = ""


def wet_etch_check(feature_width_um: float, film_thickness_um: float) -> WetEtchResult:
    """Check a wet-etched feature: lateral undercut ≈ etch depth (isotropic).

    A line narrower than ~2× the film thickness vanishes; a gap widens
    by 2× the undercut. Dry etch is the remedy for sub-micron features.
    """
    width = _positive(feature_width_um, "feature_width_um")
    thick = _positive(film_thickness_um, "film_thickness_um")
    remaining = width - 2.0 * thick
    assumptions = (
        "Wet etch is isotropic: lateral undercut ≈ vertical etch depth.",
        "Etch stops exactly at the substrate; over-etch is not modelled.",
    )
    references = (RESEARCH + " §4 (F3)",)
    if remaining <= 0:
        return WetEtchResult(
            valid=False,
            assumptions=assumptions,
            warnings=("Feature narrower than ~2× film thickness: isotropic undercut removes it (F3). Use dry etch.",),
            references=references,
            feature_width_um=width,
            film_thickness_um=thick,
            undercut_um=round(thick, 4),
            remaining_width_um=None,
            verdict="FAIL: feature etched away (F3)",
        )
    return WetEtchResult(
        valid=True,
        assumptions=assumptions,
        warnings=(),
        references=references,
        feature_width_um=width,
        film_thickness_um=thick,
        undercut_um=round(thick, 4),
        remaining_width_um=round(remaining, 4),
        verdict="PASS: feature survives wet etch",
    )
