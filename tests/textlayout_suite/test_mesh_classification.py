"""Tests for mesh classification, presets, ladder and GCI.

Fixed reference numbers only — no solver runs. The two-point GCI case
reuses the S3 p=2 frequencies from theory chapter 19 §7.3 (scale 10:
6.015455 GHz, scale 14: 5.917179 GHz, r = 28/20 = 1.4, assumed order 2),
whose published two-point GCI is 5.11%.
"""

from __future__ import annotations

import math

import pytest

from textlayout.mesh import (
    MeshSpec,
    MeshThresholds,
    RegionRefinement,
    build_ladder,
    classify,
    richardson_gci,
    two_point_gci,
)


def test_preset_derivation_from_rules() -> None:
    # 6 GHz on Si (eps_eff 6.225): lambda = 20.0 mm in-material.
    fine = MeshSpec.from_preset("fine", frequency_ghz=6.0, smallest_feature_um=6.0)
    assert fine.preset == "fine"
    # min(lambda/20 = 1001 um, 6/5 = 1.2 um) -> feature rule binds.
    assert fine.cell_size_um == pytest.approx(1.2)
    assert fine.element_order == 2
    medium = MeshSpec.from_preset("medium", frequency_ghz=6.0, smallest_feature_um=6.0)
    assert medium.cell_size_um == pytest.approx(2.0)  # 6/3
    coarse = MeshSpec.from_preset("coarse", frequency_ghz=6.0, smallest_feature_um=6.0)
    assert coarse.cell_size_um == pytest.approx(6.0)  # 6/1
    assert coarse.element_order == 1
    # Wavelength rule binds when the feature is large.
    wide = MeshSpec.from_preset("fine", frequency_ghz=6.0, smallest_feature_um=6000.0)
    assert wide.cell_size_um == pytest.approx(20026.0 / 20.0, rel=1e-3)


def test_wavelength_and_feature_metrics() -> None:
    spec = MeshSpec(
        cell_size_um=1000.0, frequency_ghz=6.0, smallest_feature_um=6.0,
    )
    assert spec.wavelength_um() == pytest.approx(20026.0, rel=1e-3)
    assert spec.elements_per_wavelength() == pytest.approx(20.026, rel=1e-3)
    assert spec.elements_across_feature() == pytest.approx(0.006)


def test_fine_classification_needs_gci() -> None:
    spec = MeshSpec.from_preset("fine", frequency_ghz=6.0, smallest_feature_um=6.0)
    result = classify(spec)
    # Rules pass, but no GCI evidence: capped at medium.
    assert result.label == "medium"
    assert any("no GCI evidence" in r for r in result.reasons)
    assert result.elements_per_wavelength == pytest.approx(20026.0 / 1.2, rel=1e-3)
    assert result.elements_across_feature == pytest.approx(5.0)


def test_fine_classification_with_asymptotic_gci() -> None:
    spec = MeshSpec.from_preset("fine", frequency_ghz=6.0, smallest_feature_um=6.0)
    # Tight ladder: GCI (fine) ~0.02%, inside the 0.2% fine band.
    gci = richardson_gci(6.001, 6.000, 5.998, ratio=1.4)
    assert gci.in_asymptotic_range
    assert gci.gci_fine_pct == pytest.approx(0.021, rel=1e-2)
    result = classify(spec, gci=gci)
    assert result.label == "fine"


def test_coarse_on_few_elements_across_feature() -> None:
    spec = MeshSpec(
        cell_size_um=50.0, frequency_ghz=6.0, smallest_feature_um=6.0,
    )
    result = classify(spec)
    assert result.label == "coarse"
    assert result.elements_across_feature == pytest.approx(0.12)
    assert any("elements across the smallest feature (<" in w for w in result.warnings)


def test_order1_on_jj_caps_at_coarse() -> None:
    spec = MeshSpec(
        cell_size_um=1.0, element_order=1, frequency_ghz=6.0,
        smallest_feature_um=6.0, has_jj=True,
    )
    result = classify(spec)
    assert result.label == "coarse"
    assert any("Order-1" in w for w in result.warnings)
    # Same mesh without a JJ is not capped by the order rule.
    no_jj = spec.model_copy(update={"has_jj": False})
    assert classify(no_jj).label == "medium"


def test_user_thresholds_reclassify_live() -> None:
    spec = MeshSpec(
        cell_size_um=2.0, frequency_ghz=6.0, smallest_feature_um=6.0,
    )
    # 3 elements across the feature: medium under default thresholds.
    assert classify(spec).label == "medium"
    strict = MeshThresholds(elements_across_feature_medium=4.0)
    assert classify(spec, strict).label == "coarse"
    with pytest.raises(ValueError, match="fine.*>= medium"):
        MeshThresholds(
            elements_per_wavelength_fine=5.0, elements_per_wavelength_medium=10.0
        )


def test_richardson_gci_three_point() -> None:
    gci = richardson_gci(6.10, 6.00, 5.80, ratio=1.4)
    # p = ln(0.20/0.10) / ln(1.4) = ln 2 / ln 1.4
    assert gci.observed_order == pytest.approx(math.log(2) / math.log(1.4))
    assert gci.monotonic
    assert gci.gci_fine_pct == pytest.approx(2.05, rel=1e-2)
    assert gci.extrapolated == pytest.approx(6.20, rel=1e-3)
    assert gci.in_asymptotic_range


def test_two_point_gci_s3_reference() -> None:
    # Theory ch. 19 §7.3: qubit two-point GCI (Fs=3) is 5.11%.
    gci = two_point_gci(6.015455, 5.917179, ratio=1.4, assumed_order=2.0)
    assert gci.two_point
    assert gci.gci_fine_pct == pytest.approx(5.11, rel=1e-2)
    assert not gci.in_asymptotic_range
    assert gci.assumed_order == 2.0
    assert any("Fs=3.0" in w for w in gci.warnings)


def test_gci_rejects_non_positive_observed_order() -> None:
    # Codex review on PR #115: differences growing under refinement
    # (observed order -2.06) must not be extrapolated into a GCI, and a
    # zero observed order (6, 7, 8) must not divide by zero.
    diverging = richardson_gci(6.0, 6.0001, 6.00015, ratio=1.4)
    assert diverging.observed_order == pytest.approx(-2.06, rel=1e-2)
    assert diverging.extrapolated is None
    assert diverging.gci_fine_pct is None
    assert not diverging.in_asymptotic_range
    assert any("not positive" in w for w in diverging.warnings)
    zero_order = richardson_gci(6.0, 7.0, 8.0, ratio=1.4)
    assert zero_order.observed_order == pytest.approx(0.0)
    assert zero_order.extrapolated is None
    assert zero_order.gci_fine_pct is None
    assert not zero_order.in_asymptotic_range
    # A diverging ladder can never lift a spec to fine.
    spec = MeshSpec.from_preset("fine", frequency_ghz=6.0, smallest_feature_um=6.0)
    result = classify(spec, gci=diverging)
    assert result.label != "fine"
    assert any("GCI" in reason for reason in result.reasons)


def test_gci_rejects_non_monotonic_and_identical() -> None:
    gci = richardson_gci(6.00, 6.10, 5.80, ratio=1.4)
    assert not gci.monotonic
    assert not gci.in_asymptotic_range
    with pytest.raises(ValueError, match="identical"):
        richardson_gci(6.0, 6.0, 6.0, ratio=1.4)
    with pytest.raises(ValueError, match="ratio"):
        richardson_gci(6.1, 6.0, 5.8, ratio=1.0)


def test_ladder_coarse_to_fine() -> None:
    finest = MeshSpec.from_preset("fine", frequency_ghz=6.0, smallest_feature_um=6.0)
    ladder = build_ladder(finest, steps=3, ratio=1.4)
    assert len(ladder) == 3
    assert ladder[-1].cell_size_um == pytest.approx(1.2)
    assert ladder[0].cell_size_um == pytest.approx(1.2 * 1.4**2)
    assert ladder[1].cell_size_um == pytest.approx(1.2 * 1.4)
    with pytest.raises(ValueError, match=">= 1.3"):
        build_ladder(finest, steps=3, ratio=1.1)
    with pytest.raises(ValueError, match="at least 2"):
        build_ladder(finest, steps=1, ratio=1.4)


def test_spec_to_controls_rejects_anisotropic() -> None:
    # Codex review on PR #115: the Gmsh pipeline takes scalar sizes
    # only, so per-axis sizes that differ from the uniform cell must be
    # rejected, not silently discarded.
    spec = MeshSpec(
        cell_size_um=50.0, smallest_feature_um=6.0, cell_size_x_um=1.0,
    )
    with pytest.raises(ValueError, match="Anisotropic"):
        spec.to_controls()
    isotropic = MeshSpec(
        cell_size_um=50.0, smallest_feature_um=6.0,
        cell_size_x_um=50.0, cell_size_y_um=50.0, cell_size_z_um=50.0,
    )
    assert isotropic.to_controls().characteristic_length_um == 50.0


def test_ladder_preserves_refinement_ratio_in_controls() -> None:
    # Codex review on PR #115: the old feature/3 cap pinned coarse
    # ladder levels' near-metal size at 2 um while global cells refined
    # by the ratio, breaking richardson_gci's equal-refinement
    # assumption. Near-metal sizes must scale by the ladder ratio too.
    finest = MeshSpec.from_preset("fine", frequency_ghz=6.0, smallest_feature_um=6.0)
    ladder = build_ladder(finest, steps=4, ratio=1.4)
    metal = [spec.to_controls().metal_edge_length_um for spec in ladder]
    assert metal == pytest.approx([3.2928, 2.352, 1.68, 1.2], rel=1e-3)
    for coarse, fine in zip(metal, metal[1:]):
        assert coarse / fine == pytest.approx(1.4, rel=1e-3)


def test_anisotropic_feature_check_uses_worst_axis() -> None:
    # Codex review on PR #115: a 100 um x spacing does not resolve a
    # 6 um feature, even with a 1 um uniform cell — the worst axis
    # governs, and no GCI can lift it to fine.
    spec = MeshSpec(
        cell_size_um=1.0, cell_size_x_um=100.0,
        frequency_ghz=6.0, smallest_feature_um=6.0,
    )
    assert spec.elements_across_feature() == pytest.approx(0.06)
    gci = richardson_gci(6.001, 6.000, 5.998, ratio=1.4)
    assert classify(spec, gci=gci).label == "coarse"


def test_vacuum_region_does_not_certify_feature() -> None:
    # Codex review on PR #115: a region applying only to the vacuum
    # must not certify the smallest feature — applies_to is never
    # consulted otherwise, so a 1 um vacuum region plus passing GCI
    # labelled a 50 um mesh fine.
    spec = MeshSpec(
        cell_size_um=50.0, smallest_feature_um=6.0, frequency_ghz=6.0,
        regions=(RegionRefinement(name="vacuum", cell_size_um=1.0, applies_to="vacuum"),),
    )
    assert spec.feature_cell_size_um == 50.0
    assert spec.elements_across_feature() == pytest.approx(0.12)
    # ... and the region is rejected at mesh time, not silently dropped:
    # the pipeline cannot apply a local refinement outside the feature.
    with pytest.raises(ValueError, match="Unsupported region"):
        spec.to_controls()
    gci = richardson_gci(6.001, 6.000, 5.998, ratio=1.4)
    result = classify(spec, gci=gci)
    assert result.label == "coarse"
    assert any("barely resolved" in w for w in result.warnings)


def test_spec_to_controls_and_regions() -> None:
    spec = MeshSpec(
        cell_size_um=50.0, smallest_feature_um=6.0,
        regions=(RegionRefinement(name="gap", cell_size_um=1.2, applies_to="feature"),),
    )
    assert spec.feature_cell_size_um == 1.2
    controls = spec.to_controls()
    assert controls.characteristic_length_um == 50.0
    # Near-metal size is the finest feature-resolving size (6/3 = 2, region 1.2).
    assert controls.metal_edge_length_um == 1.2
    refined = spec.refined(2.0)
    assert refined.cell_size_um == 25.0
    assert refined.regions[0].cell_size_um == 0.6
