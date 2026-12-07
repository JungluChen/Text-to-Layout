"""Process profiles for the process-aware design gallery.

A profile is a named, self-consistent set of fabrication premises — the
process a gallery layout is designed *under*. Every parameter is a sourced
range, never a constant: the value a lab actually gets differs, and the
gallery states the source and the range so a reader can re-check it.

A profile is a **reference to a PDK, not a copy of one**: see
:func:`textlayout.process_gallery.profiles.profile_to_pdk`, which projects
a profile down to a :class:`textlayout.pdk.models.PDK` so the real DRC
deck (`textlayout.pdk.klayout_drc.run_drc`) checks gallery geometry.
The profile itself carries the process knowledge the PDK schema cannot
express: deposition/lithography/junction methods, undercut, overlay
budgets, forbidden combinations, and what the profile cannot do.

Sources: ``~/workspace/goals/text-to-layout-q1/files/
process-profiles-research.md`` (§9 profiles P1–P6, §8 forbidden
combinations F1–F14, §13 device-paper records). Confidence flags mirror
that document: ``well-established`` (multiple labs / textbook),
``typical`` (widely reported, varies ~2x between labs),
``rough`` (single source or rule of thumb).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

PROFILE_SCHEMA = "textlayout.process-profile.v1"

CONFIDENCE_WELL_ESTABLISHED = "well-established"
CONFIDENCE_TYPICAL = "typical"
CONFIDENCE_ROUGH = "rough"
_VALID_CONFIDENCES = frozenset(
    {
        CONFIDENCE_WELL_ESTABLISHED,
        CONFIDENCE_TYPICAL,
        CONFIDENCE_ROUGH,
    }
)


class SourcedRange(BaseModel):
    """A parameter value as a range with its source and confidence.

    ``low``/``high`` are the ends of the published/lab-typical range in
    ``unit``. A single published value is recorded as ``low == high``
    with a note in ``source``. Nothing here is a material constant.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    low: float
    high: float
    unit: str
    source: str = Field(description="Where this range came from (paper, lab guide, rule of thumb).")
    confidence: str = Field(
        default=CONFIDENCE_TYPICAL,
        description="well-established | typical | rough (see module docstring).",
    )

    @model_validator(mode="after")
    def _range_and_confidence(self) -> SourcedRange:
        if self.low > self.high:
            raise ValueError(f"range low {self.low} > high {self.high}")
        if self.confidence not in _VALID_CONFIDENCES:
            raise ValueError(
                f"confidence {self.confidence!r} not in {sorted(_VALID_CONFIDENCES)}"
            )
        return self

    def __str__(self) -> str:  # pragma: no cover - formatting helper
        if self.low == self.high:
            return f"{self.low:g} {self.unit}"
        return f"{self.low:g}–{self.high:g} {self.unit}"


class ForbiddenCombo(BaseModel):
    """One forbidden process combination (research file §8, F1–F14)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(description="Stable id, e.g. 'F1'.")
    description: str
    consequence: str
    source: str


class ProcessProfile(BaseModel):
    """A named fabrication process: the premises a gallery layout is valid under.

    A design claims validity only under its stated profile; change the
    profile and the layout must be re-checked (different min feature,
    overlay, or deposition method can turn a passing layout into a
    failing one — that is the point of the gallery).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = Field(default=PROFILE_SCHEMA)
    id: str = Field(description="Stable id, e.g. 'P1'.")
    name: str
    description: str
    substrate: str
    deposition_method: str
    lithography_method: str
    junction_method: str
    patterning_method: str
    min_feature_um: SourcedRange = Field(description="Smallest resolvable circuit feature.")
    min_spacing_um: SourcedRange = Field(description="Smallest reliable spacing between features.")
    overlay_um: SourcedRange = Field(description="Layer-to-layer overlay tolerance (1 sigma unless stated).")
    film_thickness_nm: SourcedRange = Field(description="Circuit-metal film thickness.")
    undercut_um: SourcedRange = Field(description="Resist undercut available for lift-off.")
    resist_to_metal_ratio: float = Field(
        gt=0, description="Minimum resist:metal thickness ratio for lift-off (rule of thumb: 3)."
    )
    junction_area_um2: SourcedRange = Field(description="Junction area the process can target.")
    ic_spread_pct: SourcedRange | None = Field(
        default=None, description="Chip-scale Ic spread (RSD) when published."
    )
    target_specs: str = Field(description="What this profile is used to build, with typical specs.")
    cannot_do: list[str] = Field(default_factory=list)
    forbidden_combo_ids: list[str] = Field(
        default_factory=list, description="Ids into FORBIDDEN_COMBOS that this profile must avoid."
    )
    sources: list[str] = Field(default_factory=list)
    pdk_name: str = Field(description="Name of the PDK this profile projects to (profile_to_pdk).")
    pdk_version: str = Field(default="0.1.0")

    @model_validator(mode="after")
    def _ids_known(self) -> ProcessProfile:
        for combo_id in self.forbidden_combo_ids:
            if combo_id not in _KNOWN_FORBIDDEN_IDS:
                raise ValueError(f"profile {self.id!r} names unknown forbidden combo {combo_id!r}")
        return self


# The forbidden combinations (research file §8). A profile lists the ids
# that apply to it; a gallery entry that violates one fails its DRC-style
# checks by construction, whatever the geometry-level DRC says.
FORBIDDEN_COMBOS: tuple[ForbiddenCombo, ...] = (
    ForbiddenCombo(
        id="F1",
        description="Evaporated metal over a step taller than the film thickness",
        consequence="Open circuit at step edge",
        source="Research §2, line-of-sight evaporation",
    ),
    ForbiddenCombo(
        id="F2",
        description="Sputtered metal + lift-off with resist < 3x metal thickness",
        consequence="Sidewall coating, lift-off failure, shorts",
        source="Research §2",
    ),
    ForbiddenCombo(
        id="F3",
        description="Wet etch for features < ~2x film thickness",
        consequence="Isotropic undercut removes the feature",
        source="Research §4",
    ),
    ForbiddenCombo(
        id="F4",
        description="Dolan bridge on TSV / non-planar substrate",
        consequence="Bridge collapse, yield loss",
        source="Muthusubramanian et al. 2024",
    ),
    ForbiddenCombo(
        id="F5",
        description="Junction counter-electrode by sputtering",
        consequence="Barrier bombardment damage",
        source="Research §2",
    ),
    ForbiddenCombo(
        id="F6",
        description="Al on Si without HF dip / surface prep",
        consequence="TLS loss, Qi collapse",
        source="Verjauw et al. 2024; Elo et al. 2018",
    ),
    ForbiddenCombo(
        id="F7",
        description="Airbridge reflow bake after junction fabrication",
        consequence="Junction resistance drift",
        source="Dunsworth et al. 2017",
    ),
    ForbiddenCombo(
        id="F8",
        description="Dielectric crossover left in qubit mode volume",
        consequence="tanδ ~1e-3 dominates loss",
        source="Dunsworth et al. 2017",
    ),
    ForbiddenCombo(
        id="F9",
        description="Manhattan junctions without wafer-scale shadowing correction",
        consequence="Centre-to-edge Ic gradient",
        source="Muthusubramanian et al. 2024",
    ),
    ForbiddenCombo(
        id="F10",
        description="Wirebond-only ground stitching for slotline suppression",
        consequence="mm wires too inductive, modes persist",
        source="Two-photon airbridge work, arXiv:2503.10909",
    ),
    ForbiddenCombo(
        id="F11",
        description="Design targeting f without laser-annealing headroom (target low)",
        consequence="Annealing can only lower f",
        source="Muthusubramanian et al. 2024",
    ),
    ForbiddenCombo(
        id="F12",
        description="Nb wirebond pads (no Al/Au cap)",
        consequence="Bond adhesion failure",
        source="US20240243082",
    ),
    ForbiddenCombo(
        id="F13",
        description="Devices within ~100 µm of dicing street",
        consequence="Dicing damage, chipping",
        source="Research §7, practice",
    ),
    ForbiddenCombo(
        id="F14",
        description="Junction area set by dose-uncontrolled e-beam (no PEC, no bias correction)",
        consequence="Systematic Ic error, all frequencies shifted",
        source="Michigan LNF wiki; Kreikebaum et al. 2020",
    ),
)

_KNOWN_FORBIDDEN_IDS: frozenset[str] = frozenset(c.id for c in FORBIDDEN_COMBOS)
