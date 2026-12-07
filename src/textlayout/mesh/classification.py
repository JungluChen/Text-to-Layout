"""Mesh control: presets, exact cell sizes, ladder, classification, GCI.

Implements the mesh-refinement rules of theory chapter 19
(``theory-foundation/19-mesh-refinement-convergence.md``):

- **lambda/10-lambda/20 rule** (empirical, from FDTD numerical dispersion):
  ``N = lambda / h`` elements per wavelength in the material, where lambda
  is the *shortest in-material wavelength* (highest frequency, highest
  permittivity), not the free-space wavelength.
- **>= 3-5 elements across the smallest feature** (empirical): 3 to resolve
  the edge-peak / valley / edge-peak field shape, 5 for second-order
  quantities (participation ratio, capacitance).
- **GCI** (Roache/Celik): three systematically refined meshes give an
  observed order ``p``, a Richardson-extrapolated value and an error band;
  a single mesh can never estimate its own error.
- **Order-1 failure mode** (S3, 2026-12-07): first-order Nedelec on a JJ
  device finds no qubit mode at all (|p_JJ| ~ 1e-3 vs 0.992 at order 2);
  order 1 + JJ is therefore a hard warning that caps the classification.

Classification labels are *rule-based judgements with reasons*, not solver
evidence. A mesh is only "fine" when the rules pass *and* GCI evidence
exists; without GCI the label caps at "medium" and says so.
"""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from textlayout.mesh.gmsh_pipeline import MeshControls

SPEED_OF_LIGHT_M_S = 299_792_458.0
"""Exact SI speed of light; wavelengths are computed from it, never guessed."""

MeshLabel = Literal["coarse", "medium", "fine"]


class MeshThresholds(BaseModel):
    """User-editable classification thresholds (live re-classification).

    All thresholds are empirical rules from theory chapter 19, stated as
    numbers so the UI/CLI can show and edit them; none is a derived
    constant. Changing a threshold re-runs :func:`classify` with new
    reasons — the thresholds are inputs, not hidden assumptions.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    elements_per_wavelength_fine: float = Field(default=20.0, gt=0)
    elements_per_wavelength_medium: float = Field(default=10.0, gt=0)
    elements_across_feature_fine: float = Field(default=5.0, gt=0)
    elements_across_feature_medium: float = Field(default=3.0, gt=0)
    gci_fine_pct: float = Field(default=0.2, gt=0)
    """GCI (fine) below this percent counts as converged for ``f``."""
    gci_medium_pct: float = Field(default=1.0, gt=0)

    @model_validator(mode="after")
    def _ordered(self) -> MeshThresholds:
        if self.elements_per_wavelength_fine < self.elements_per_wavelength_medium:
            raise ValueError("fine wavelength threshold must be >= medium")
        if self.elements_across_feature_fine < self.elements_across_feature_medium:
            raise ValueError("fine feature threshold must be >= medium")
        if self.gci_fine_pct > self.gci_medium_pct:
            raise ValueError("fine GCI threshold must be <= medium")
        return self


class RegionRefinement(BaseModel):
    """Local refinement: a finer cell size for one named region.

    ``applies_to`` names what the region covers. Only a region with
    ``applies_to="feature"`` (the default) is known to cover the
    smallest feature, so only those regions count toward feature
    resolution (:meth:`MeshSpec.feature_cell_size_um`) and the
    near-metal size. A region applying to something else (e.g.
    ``"vacuum"``) still refines the mesh locally where it applies,
    but it must not certify a feature it does not cover.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    cell_size_um: float = Field(gt=0)
    applies_to: str = Field(
        default="feature",
        description="What the region covers, e.g. 'gap', 'jj', 'edge', 'feature'.",
    )


class MeshSpec(BaseModel):
    """A complete, explicit mesh prescription (UI + CLI + DSL share it)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    preset: Literal["coarse", "medium", "fine", "custom"] = "custom"
    cell_size_um: float = Field(default=50.0, gt=0)
    """Uniform (global) cell size in um; the coarsest size anywhere."""
    cell_size_x_um: float | None = Field(default=None, gt=0)
    cell_size_y_um: float | None = Field(default=None, gt=0)
    cell_size_z_um: float | None = Field(default=None, gt=0)
    regions: tuple[RegionRefinement, ...] = ()
    element_order: int = Field(default=2, ge=1, le=2)
    frequency_ghz: float | None = Field(default=None, gt=0)
    """Highest frequency of interest; needed for the wavelength rule."""
    epsilon_eff: float = Field(default=6.225, gt=1.0)
    """Effective permittivity (SQDMetal benchmark value for Si CPW)."""
    smallest_feature_um: float | None = Field(default=None, gt=0)
    has_jj: bool = False

    @property
    def max_cell_size_um(self) -> float:
        sizes = [self.cell_size_um]
        for axis in (self.cell_size_x_um, self.cell_size_y_um, self.cell_size_z_um):
            if axis is not None:
                sizes.append(axis)
        return max(sizes)

    def _feature_region_sizes(self) -> list[float]:
        """Cell sizes of regions known to cover the smallest feature."""
        return [
            region.cell_size_um for region in self.regions if region.applies_to == "feature"
        ]

    @property
    def feature_cell_size_um(self) -> float:
        """Finest cell size that covers the smallest feature (local first).

        Conservative across axes: the worst (largest) axis spacing governs
        feature resolution, because a feature unresolved along one axis
        is unresolved — an anisotropic spec with a 100 um x spacing does
        not resolve a 6 um feature even if its uniform cell is 1 um.
        Local region refinements lower it only where they are known to
        cover the smallest feature (``applies_to="feature"``); a region
        applying elsewhere (e.g. vacuum) does not certify the feature.
        """
        sizes = [self.max_cell_size_um]
        sizes.extend(self._feature_region_sizes())
        return min(sizes)

    def cell_size(self, axis: Literal["x", "y", "z"] | None = None) -> float:
        if axis == "x":
            return self.cell_size_x_um or self.cell_size_um
        if axis == "y":
            return self.cell_size_y_um or self.cell_size_um
        if axis == "z":
            return self.cell_size_z_um or self.cell_size_um
        return self.cell_size_um

    def wavelength_um(self) -> float | None:
        """In-material wavelength at ``frequency_ghz`` (um), or None."""
        if self.frequency_ghz is None:
            return None
        return SPEED_OF_LIGHT_M_S * 1e6 / (self.frequency_ghz * 1e9 * math.sqrt(self.epsilon_eff))

    def elements_per_wavelength(self) -> float | None:
        wavelength = self.wavelength_um()
        if wavelength is None:
            return None
        return wavelength / self.max_cell_size_um

    def elements_across_feature(self) -> float | None:
        if self.smallest_feature_um is None:
            return None
        return self.smallest_feature_um / self.feature_cell_size_um

    @classmethod
    def from_preset(
        cls,
        preset: Literal["coarse", "medium", "fine"],
        *,
        frequency_ghz: float,
        epsilon_eff: float = 6.225,
        smallest_feature_um: float,
        has_jj: bool = False,
        element_order: int | None = None,
    ) -> MeshSpec:
        """Derive explicit cell sizes from a preset + device numbers.

        Presets encode the theory-chapter rules, not magic sizes:

        - coarse: lambda/10, 1 element across the feature (existence only)
        - medium: lambda/10, 3 elements across the feature
        - fine: lambda/20, 5 elements across the feature, order 2

        The binding constraint is whichever of the wavelength rule and the
        feature rule demands the smaller cell.
        """
        wavelength = SPEED_OF_LIGHT_M_S * 1e6 / (frequency_ghz * 1e9 * math.sqrt(epsilon_eff))
        if preset == "coarse":
            per_wavelength, per_feature = 10.0, 1.0
        elif preset == "medium":
            per_wavelength, per_feature = 10.0, 3.0
        else:
            per_wavelength, per_feature = 20.0, 5.0
        cell = min(wavelength / per_wavelength, smallest_feature_um / per_feature)
        order = element_order if element_order is not None else (1 if preset == "coarse" else 2)
        return cls(
            preset=preset,
            cell_size_um=cell,
            element_order=order,
            frequency_ghz=frequency_ghz,
            epsilon_eff=epsilon_eff,
            smallest_feature_um=smallest_feature_um,
            has_jj=has_jj,
        )

    def refined(self, factor: float) -> MeshSpec:
        """Return a copy with every cell size divided by ``factor`` (> 0)."""
        if factor <= 0:
            raise ValueError("refinement factor must be positive")
        return self.model_copy(
            update={
                "cell_size_um": self.cell_size_um / factor,
                "cell_size_x_um": self.cell_size_x_um / factor if self.cell_size_x_um else None,
                "cell_size_y_um": self.cell_size_y_um / factor if self.cell_size_y_um else None,
                "cell_size_z_um": self.cell_size_z_um / factor if self.cell_size_z_um else None,
                "regions": tuple(
                    region.model_copy(update={"cell_size_um": region.cell_size_um / factor})
                    for region in self.regions
                ),
            }
        )

    def to_controls(self) -> MeshControls:
        """Lower this spec to the Gmsh pipeline's :class:`MeshControls`.

        The global size is the uniform cell; the near-metal size is the
        uniform cell refined by local regions only. The feature/3 rule
        is a *classification* threshold, not a mesh override: capping the
        near-metal size at feature/3 here used to pin coarse ladder
        levels to 2 um while their global cells refined by the ladder
        ratio, which breaks the equal-refinement assumption
        :func:`richardson_gci` relies on. A spec that violates the
        feature rule therefore meshes as specified — coarse — and
        :func:`classify` labels it so, instead of being silently
        repaired into a different mesh.

        Anisotropic (per-axis) cell sizes are **rejected**: the Gmsh
        pipeline's controls are scalar, so silently discarding the axis
        sizes would mesh something other than what was requested.

        The same rule applies to local refinements: only regions with
        ``applies_to="feature"`` are lowered (they set the near-metal
        size). Any other region (``"vacuum"``, ``"gap"``, ``"jj"``,
        ``"edge"``) is **rejected**, because ``MeshControls`` carries no
        spatial region information and the pipeline would otherwise
        generate a mesh without the requested local resolution and
        without warning. Use ``applies_to="feature"`` for the feature
        refinement, or remove the region.
        """
        for axis, size in (
            ("x", self.cell_size_x_um),
            ("y", self.cell_size_y_um),
            ("z", self.cell_size_z_um),
        ):
            if size is not None and abs(size - self.cell_size_um) > 1e-9:
                raise ValueError(
                    f"Anisotropic mesh: cell_size_{axis}_um={size:g} um differs "
                    f"from the uniform cell {self.cell_size_um:g} um. The Gmsh "
                    "pipeline takes scalar sizes only; set the per-axis sizes "
                    "equal to the uniform cell or leave them unset."
                )
        for region in self.regions:
            if region.applies_to != "feature":
                raise ValueError(
                    f"Unsupported region {region.name!r} (applies_to="
                    f"{region.applies_to!r}): the Gmsh pipeline takes scalar "
                    "sizes only and cannot apply a local refinement outside "
                    "the feature region. Use applies_to='feature' for the "
                    "feature refinement, or remove the region."
                )
        metal_edge = self.cell_size_um
        if self._feature_region_sizes():
            metal_edge = min(metal_edge, min(self._feature_region_sizes()))
        return MeshControls(
            characteristic_length_um=self.cell_size_um,
            metal_edge_length_um=metal_edge,
            element_order=self.element_order,
        )


def build_ladder(finest: MeshSpec, *, steps: int = 3, ratio: float = 1.4) -> list[MeshSpec]:
    """Mesh ladder for a convergence study, ordered coarse -> fine.

    Each step refines every cell size by ``ratio`` (>= 1.3 per Celik et
    al.; smaller ratios let solver noise swamp the differences). The last
    entry is ``finest`` itself. Run the ladder in order and feed the
    monitored quantities to :func:`richardson_gci`.
    """
    if steps < 2:
        raise ValueError("a convergence ladder needs at least 2 steps")
    if ratio < 1.3:
        raise ValueError("ladder ratio must be >= 1.3 (Celik et al.)")
    ladder = [finest.refined(1.0 / ratio**k) for k in range(steps - 1, -1, -1)]
    return ladder


class GciResult(BaseModel):
    """Richardson extrapolation + GCI for one monitored quantity."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    observed_order: float | None = None
    extrapolated: float | None = None
    gci_fine_pct: float | None = None
    gci_coarse_pct: float | None = None
    asymptotic_ratio: float | None = None
    in_asymptotic_range: bool = False
    monotonic: bool = True
    two_point: bool = False
    assumed_order: float | None = None
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return self.model_dump(mode="json")


def richardson_gci(
    fine: float, medium: float, coarse: float, *, ratio: float, formal_order: float | None = None
) -> GciResult:
    """Three-point GCI (Celik et al., equal refinement ratio ``r``).

    ``fine``/``medium``/``coarse`` are the same monitored quantity
    (e.g. eigenfrequency in Hz) on three systematically refined meshes,
    ``ratio = h_coarse / h_fine`` per step. Returns the observed order,
    Richardson-extrapolated value, GCI bands and the asymptotic-range
    check ``GCI_23 / (r^p * GCI_12) ~= 1``. A non-monotonic sequence or an
    asymptotic ratio far from 1 means the three points are not on one
    power law — the extrapolation must not be cited.
    """
    if ratio <= 1.0:
        raise ValueError("refinement ratio must be > 1")
    diff_fm = medium - fine
    diff_mc = coarse - medium
    if diff_fm == 0.0 or diff_mc == 0.0:
        raise ValueError("mesh ladder values are identical; no order can be observed")
    warnings: list[str] = []
    monotonic = (diff_fm > 0) == (diff_mc > 0)
    if not monotonic:
        warnings.append(
            "Monitored quantity is not monotonic across the ladder; "
            "the three points are not on one power law (possible mode misidentification)."
        )
    observed = math.log(abs(diff_mc / diff_fm)) / math.log(ratio)
    if observed <= 0:
        # Differences grow (or stay constant) under refinement: there is
        # no convergence to extrapolate, and r**p - 1 would be zero or
        # negative. Return an explicitly invalid, non-asymptotic result
        # instead of a GCI number — a negative observed order is a
        # diagnostic, not an error band.
        warnings.append(
            f"Observed order {observed:.2f} is not positive: the monitored "
            "quantity does not converge under refinement. No extrapolation "
            "or GCI is reported; do not cite a value from this ladder."
        )
        return GciResult(
            observed_order=observed,
            extrapolated=None,
            gci_fine_pct=None,
            gci_coarse_pct=None,
            asymptotic_ratio=None,
            in_asymptotic_range=False,
            monotonic=monotonic,
            warnings=tuple(warnings),
        )
    if formal_order is not None and abs(observed - formal_order) > 1.0:
        warnings.append(
            f"Observed order {observed:.2f} is far from the formal order {formal_order:g}; "
            "the ladder is probably not in the asymptotic range."
        )
    denominator = ratio**observed - 1.0
    extrapolated = fine + (fine - medium) / denominator
    e_a_fine = abs((fine - medium) / fine) if fine != 0 else math.inf
    e_a_coarse = abs((medium - coarse) / medium) if medium != 0 else math.inf
    gci_fine = 1.25 * e_a_fine / abs(denominator) * 100.0
    gci_coarse = 1.25 * e_a_coarse / abs(denominator) * 100.0
    asymptotic = gci_coarse / (ratio**observed * gci_fine) if gci_fine > 0 else math.inf
    in_range = 0.5 <= asymptotic <= 1.5
    if not in_range:
        warnings.append(
            f"Asymptotic ratio {asymptotic:.2f} is far from 1; "
            "GCI and extrapolated value must not be cited — refine one more level."
        )
    if extrapolated <= 0 and fine > 0:
        warnings.append("Richardson extrapolation is non-positive; the fit is invalid.")
    return GciResult(
        observed_order=observed,
        extrapolated=extrapolated,
        gci_fine_pct=gci_fine,
        gci_coarse_pct=gci_coarse,
        asymptotic_ratio=asymptotic,
        in_asymptotic_range=in_range and monotonic,
        monotonic=monotonic,
        warnings=tuple(warnings),
    )


def two_point_gci(
    fine: float, coarse: float, *, ratio: float, assumed_order: float
) -> GciResult:
    """Two-point GCI with an *assumed* order and the Fs=3.0 penalty.

    Only two meshes exist, so the order cannot be observed; the result is
    conditional on the assumed order and carries the conservative safety
    factor 3.0 (Roache). Always report it as non-asymptotic and add a
    third mesh when possible.
    """
    if ratio <= 1.0:
        raise ValueError("refinement ratio must be > 1")
    if assumed_order <= 0:
        raise ValueError("assumed order must be positive")
    e_a = abs((fine - coarse) / fine) if fine != 0 else math.inf
    denominator = ratio**assumed_order - 1.0
    gci = 3.0 * e_a / abs(denominator) * 100.0
    extrapolated = fine + (fine - coarse) / denominator
    return GciResult(
        observed_order=None,
        extrapolated=extrapolated,
        gci_fine_pct=gci,
        gci_coarse_pct=None,
        asymptotic_ratio=None,
        in_asymptotic_range=False,
        monotonic=True,
        two_point=True,
        assumed_order=assumed_order,
        warnings=(
            "Two-point GCI: order assumed, not observed; safety factor Fs=3.0 applied. "
            "Add a third mesh level for an observed order.",
        ),
    )


class MeshClassification(BaseModel):
    """A classification label with the reasons and warnings behind it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    label: MeshLabel
    elements_per_wavelength: float | None = None
    elements_across_feature: float | None = None
    gci_fine_pct: float | None = None
    reasons: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return self.model_dump(mode="json")


def classify(
    spec: MeshSpec,
    thresholds: MeshThresholds | None = None,
    *,
    gci: GciResult | None = None,
) -> MeshClassification:
    """Classify a mesh spec as coarse / medium / fine, with reasons.

    Rules (theory chapter 19): elements per wavelength, elements across
    the smallest feature, local refinement coverage, and GCI when
    available. Hard caps: fewer than 3 elements across a feature, or
    order-1 elements on a JJ device, cap the label at "coarse" — the S3
    order-1 run showed order 1 cannot even find the qubit mode. Without
    GCI evidence the label caps at "medium": a single mesh cannot prove
    its own error, however fine its rules look.
    """
    limits = thresholds or MeshThresholds()
    reasons: list[str] = []
    warnings: list[str] = []
    epw = spec.elements_per_wavelength()
    eaf = spec.elements_across_feature()
    gci_pct = gci.gci_fine_pct if gci is not None else None

    if epw is None:
        reasons.append("No frequency given: wavelength rule not evaluated.")
    else:
        wavelength = spec.wavelength_um() or 0.0
        reasons.append(
            f"{epw:.1f} elements per wavelength "
            f"(lambda={wavelength:,.0f} um in-material, h={spec.max_cell_size_um:g} um)."
        )
    if eaf is None:
        reasons.append("No smallest feature given: feature rule not evaluated.")
    else:
        reasons.append(
            f"{eaf:.1f} elements across the smallest feature "
            f"({spec.smallest_feature_um:g} um / h={spec.feature_cell_size_um:g} um)."
        )
    if spec.regions:
        reasons.append(
            f"Local refinement present in {len(spec.regions)} region(s): "
            + ", ".join(f"{r.name} ({r.cell_size_um:g} um)" for r in spec.regions)
            + "."
        )
    else:
        reasons.append("No local refinement regions defined.")
    if gci is not None:
        if gci_pct is None:
            reasons.append(
                "GCI (fine) not computed: the ladder did not converge "
                f"(observed order {gci.observed_order:.2f}); no error band is claimed."
            )
        else:
            reasons.append(
                f"GCI (fine) = {gci_pct:.3g}%"
                + ("; asymptotic range reached." if gci.in_asymptotic_range else "; NOT in asymptotic range.")
            )
        warnings.extend(gci.warnings)
    else:
        reasons.append("No GCI/convergence evidence supplied.")

    capped = False
    if eaf is not None and eaf < limits.elements_across_feature_medium:
        warnings.append(
            f"Only {eaf:.1f} elements across the smallest feature (< "
            f"{limits.elements_across_feature_medium:g} required): the feature is "
            "barely resolved — gap capacitance and participation will be wrong."
        )
        capped = True
    if spec.has_jj and spec.element_order == 1:
        warnings.append(
            "Order-1 elements on a JJ device: the S3 order-1 run found no qubit "
            "mode at all (|p_JJ| ~ 1e-3 vs 0.992 at order 2). Use order 2."
        )
        capped = True
    if epw is not None and epw < limits.elements_per_wavelength_medium:
        warnings.append(
            f"Only {epw:.1f} elements per wavelength (< "
            f"{limits.elements_per_wavelength_medium:g}); phase error accumulates "
            "along the device."
        )
        capped = True

    if capped:
        label: MeshLabel = "coarse"
        reasons.append("Label capped at coarse by a rule violation above.")
    elif (
        epw is not None
        and epw >= limits.elements_per_wavelength_fine
        and eaf is not None
        and eaf >= limits.elements_across_feature_fine
        and gci is not None
        and gci_pct is not None
        and gci_pct <= limits.gci_fine_pct
        and gci.in_asymptotic_range
    ):
        label = "fine"
        reasons.append("All fine thresholds met with asymptotic GCI evidence.")
    elif (
        epw is not None
        and epw >= limits.elements_per_wavelength_medium
        and eaf is not None
        and eaf >= limits.elements_across_feature_medium
        and (gci is None or (gci_pct is not None and gci_pct <= limits.gci_medium_pct))
    ):
        label = "medium"
        if gci is None:
            reasons.append("Capped at medium: no GCI evidence (a single mesh cannot prove its own error).")
        else:
            reasons.append("Medium thresholds met; GCI within the medium band.")
    else:
        label = "coarse"
        reasons.append("At least one medium threshold not met.")
    return MeshClassification(
        label=label,
        elements_per_wavelength=epw,
        elements_across_feature=eaf,
        gci_fine_pct=gci_pct,
        reasons=tuple(reasons),
        warnings=tuple(warnings),
    )


__all__ = [
    "GciResult",
    "MeshClassification",
    "MeshLabel",
    "MeshSpec",
    "MeshThresholds",
    "RegionRefinement",
    "SPEED_OF_LIGHT_M_S",
    "build_ladder",
    "classify",
    "richardson_gci",
    "two_point_gci",
]
