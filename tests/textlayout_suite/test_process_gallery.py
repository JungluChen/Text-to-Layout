"""Tests for the process-aware design gallery.

Anchors are closed-form / literature values from
``process-profiles-research.md``: profile ranges, rule thresholds
(F1/F2/F3), and test-structure geometry counts. CLI tests go through
``textlayout.cli.main`` like the theory-calculator tests.
"""

from __future__ import annotations

import json

import pytest

from textlayout.cli import main
from textlayout.generators.gallery_cell import GalleryCellGenerator
from textlayout.generators.process_test_structure import (
    ProcessTestStructureGenerator,
    explain_test_structure,
    read_vernier_overlay_um,
)
from textlayout.generators.registry import default_registry
from textlayout.knowledge.technology_library import default_technology_library
from textlayout.process_gallery import (
    FORBIDDEN_COMBOS,
    PROFILES,
    get_profile,
    profile_to_pdk,
)
from textlayout.process_gallery.models import ProcessProfile, SourcedRange
from textlayout.process_gallery.rules import (
    evaporation_step_check,
    lift_off_check,
    overlay_overlap_check,
    wet_etch_check,
)
from textlayout.schemas.dsl import GalleryCellSpec, LayoutSpec, ProcessTestStructureSpec

TECH = default_technology_library().get("generic_2metal")


# ---------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------


def test_all_six_profiles_present() -> None:
    assert sorted(PROFILES) == ["P1", "P2", "P3", "P4", "P5", "P6"]


def test_p1_min_feature_vs_p2() -> None:
    # Anchor: P1 optical contact lithography 2 µm; P2 stepper optical 1 µm.
    assert get_profile("P1").min_feature_um.low == 2.0
    assert get_profile("P1").min_feature_um.high == 2.0
    assert get_profile("P2").min_feature_um.low == 1.0
    assert get_profile("P2").min_feature_um.high == 1.0
    assert get_profile("P1").min_feature_um.high > get_profile("P2").min_feature_um.high


def test_p3_min_spacing_from_simit_table() -> None:
    p3 = get_profile("P3")
    assert p3.min_spacing_um.low == 0.8
    assert p3.min_spacing_um.high == 1.0
    assert p3.min_feature_um.low == 0.5


def test_p6_undercut_is_bal_measured_value() -> None:
    assert get_profile("P6").undercut_um.low == 0.7
    assert get_profile("P6").undercut_um.high == 0.7


def test_p5_is_flagged_record_not_typical() -> None:
    assert "RECORD" in get_profile("P5").target_specs


def test_unknown_profile_raises() -> None:
    with pytest.raises(KeyError):
        get_profile("P9")


def test_forbidden_combos_f1_f2_f3_present() -> None:
    by_id = {combo.id: combo for combo in FORBIDDEN_COMBOS}
    assert "F1" in by_id and "open circuit" in by_id["F1"].consequence.lower()
    assert "F2" in by_id and "lift-off" in by_id["F2"].consequence.lower()
    assert "F3" in by_id
    assert len(FORBIDDEN_COMBOS) == 14


def test_sourced_range_validation() -> None:
    with pytest.raises(ValueError):
        SourcedRange(low=2.0, high=1.0, unit="µm", source="x")
    with pytest.raises(ValueError):
        SourcedRange(low=1.0, high=2.0, unit="µm", source="x", confidence="certain")


def test_profile_rejects_unknown_forbidden_combo() -> None:
    with pytest.raises(ValueError):
        ProcessProfile(
            id="PX",
            name="x",
            description="x",
            substrate="x",
            deposition_method="x",
            lithography_method="x",
            junction_method="x",
            patterning_method="x",
            min_feature_um=SourcedRange(low=1.0, high=1.0, unit="µm", source="x"),
            min_spacing_um=SourcedRange(low=1.0, high=1.0, unit="µm", source="x"),
            overlay_um=SourcedRange(low=0.1, high=0.1, unit="µm", source="x"),
            film_thickness_nm=SourcedRange(low=100.0, high=100.0, unit="nm", source="x"),
            undercut_um=SourcedRange(low=0.5, high=0.5, unit="µm", source="x"),
            resist_to_metal_ratio=3.0,
            junction_area_um2=SourcedRange(low=0.1, high=0.1, unit="µm²", source="x"),
            forbidden_combo_ids=["F99"],
            pdk_name="px",
        )


def test_profile_to_pdk_projects_worst_case_rules() -> None:
    pdk = profile_to_pdk(get_profile("P1"))
    assert pdk.name == "gallery_p1_evaporation_optical"
    assert pdk.foundry_validated is False
    assert pdk.calibration_status == "illustrative"
    assert pdk.layer("M1").min_width_um == 2.0
    assert pdk.layer("M1").min_spacing_um == 2.0
    assert pdk.layer("JJ").min_width_um == pytest.approx(0.2)
    assert pdk.separations[0].a == "M1" and pdk.separations[0].b == "M2"
    assert pdk.separations[0].min_um == 0.5  # P1 overlay
    pdk2 = profile_to_pdk(get_profile("P2"))
    assert pdk2.layer("M1").min_width_um == 1.0
    assert pdk2.separations[0].min_um == 0.05  # P2 e-beam overlay


# ---------------------------------------------------------------------------
# Process-rule calculators
# ---------------------------------------------------------------------------


def test_evaporation_step_rule_gates() -> None:
    # Step taller than the film opens (F1); 0.9 is marginal; 0.5 passes.
    failed = evaporation_step_check(250.0, 200.0)
    assert failed.valid is False
    assert failed.step_to_film_ratio == pytest.approx(1.25)
    assert "F1" in failed.verdict
    marginal = evaporation_step_check(180.0, 200.0)
    assert marginal.valid is True
    assert len(marginal.warnings) == 1
    ok = evaporation_step_check(100.0, 200.0)
    assert ok.valid is True and ok.warnings == ()
    assert ok.to_dict()["schema"] == "textlayout.gallery.evaporation-step.v1"
    with pytest.raises(ValueError):
        evaporation_step_check(-1.0, 200.0)
    with pytest.raises(ValueError):
        evaporation_step_check(100.0, 0.0)


def test_lift_off_rule_gates() -> None:
    # Resist 600 nm vs metal 200 nm is exactly 3:1 — passes.
    ok = lift_off_check(600.0, 200.0, spacing_um=2.0)
    assert ok.valid is True
    assert ok.resist_to_metal_ratio == pytest.approx(3.0)
    thin = lift_off_check(400.0, 200.0)
    assert thin.valid is False and "F2" in thin.verdict
    dense = lift_off_check(1000.0, 200.0, spacing_um=1.0)
    assert dense.valid is False  # spacing < 2x resist (2.0 µm)
    assert dense.to_dict()["schema"] == "textlayout.gallery.lift-off.v1"


def test_overlay_overlap_rule_gates() -> None:
    ok = overlay_overlap_check(overlap_um=7.0, overlay_um=5.0, margin_um=0.0)
    assert ok.valid is True
    assert ok.slack_um == pytest.approx(2.0)
    failed = overlay_overlap_check(overlap_um=4.0, overlay_um=5.0)
    assert failed.valid is False
    assert failed.slack_um == pytest.approx(-1.0)


def test_wet_etch_rule_gates() -> None:
    # 0.5 µm line in 0.2 µm film: remaining 0.1 µm — passes, barely.
    ok = wet_etch_check(0.5, 0.2)
    assert ok.valid is True
    assert ok.remaining_width_um == pytest.approx(0.1)
    gone = wet_etch_check(0.3, 0.2)
    assert gone.valid is False and "F3" in gone.verdict
    assert gone.remaining_width_um is None


# ---------------------------------------------------------------------------
# Gallery cell generator
# ---------------------------------------------------------------------------


def test_overlap_routing_premise_enforced_by_spec() -> None:
    with pytest.raises(ValueError):
        GalleryCellSpec(cell_kind="overlap_routing", overlay_error_um=5.0, avoidance_clearance_um=4.0)
    with pytest.raises(ValueError):
        GalleryCellSpec(cell_kind="overlap_routing", junction_size_um=5.0, overlay_error_um=5.0)


def test_overlap_routing_evaporation_vs_ebeam() -> None:
    gen = GalleryCellGenerator()
    coarse = GalleryCellSpec(
        cell_kind="overlap_routing",
        junction_size_um=20.0,
        overlay_error_um=5.0,
        avoidance_clearance_um=7.0,
        lead_width_um=10.0,
    )
    fine = GalleryCellSpec(
        cell_kind="overlap_routing",
        junction_size_um=0.5,
        overlay_error_um=0.05,
        avoidance_clearance_um=0.5,
        lead_width_um=2.0,
    )
    geo_coarse = gen.generate(coarse, TECH, (0.0, 0.0))
    geo_fine = gen.generate(fine, TECH, (0.0, 0.0))
    assert geo_coarse.metadata["m1_m2_min_separation_um"] == 7.0
    assert geo_fine.metadata["m1_m2_min_separation_um"] == 0.5
    # The e-beam variant is a much smaller cell: its M2 lead sits 10x closer.
    assert geo_fine.metadata["avoidance_clearance_um"] < geo_coarse.metadata["avoidance_clearance_um"]
    assert set(geo_coarse.layers()) == {"M1", "M2", "JJ"}
    assert len(geo_coarse.polygons) == 7


def test_overlap_routing_island_is_a_circuit_feature() -> None:
    """The M1 island cannot be narrower than the layer min width.

    Only the JJ square is e-beam scale; the island carrying it is an
    optical circuit feature. With generic_2metal (M1 min width 2.0 um) a
    0.5 um junction sits on a 2.0 um island, while a 20 um junction keeps
    its own size as the island.
    """
    gen = GalleryCellGenerator()
    fine = GalleryCellSpec(
        cell_kind="overlap_routing",
        junction_size_um=0.5,
        overlay_error_um=0.05,
        avoidance_clearance_um=0.5,
        lead_width_um=2.0,
    )
    geo_fine = gen.generate(fine, TECH, (0.0, 0.0))
    assert geo_fine.metadata["island_size_um"] == 2.0
    assert geo_fine.metadata["junction_size_um"] == 0.5
    m1 = [p for p in geo_fine.polygons if p.layer == "M1"]
    # The island is the M1 polygon centred on the origin (the pad and the
    # lead are the other two M1 polygons).
    island = next(
        p for p in m1 if p.bbox.xmin <= 0.0 <= p.bbox.xmax and p.bbox.ymin <= 0.0 <= p.bbox.ymax
    )
    assert island.bbox.xmax - island.bbox.xmin == 2.0
    jj = [p for p in geo_fine.polygons if p.layer == "JJ"]
    assert len(jj) == 1
    assert jj[0].bbox.xmax - jj[0].bbox.xmin == 0.5
    # The M2 approach clears every M1 edge by the avoidance clearance:
    # with generic_2metal the lead (half-width 1.0) is as wide as the
    # island, so the approach starts at max(1.0, 1.0) + 0.5 = 1.5 um.
    # Only the approach/lead polygons near the island count here: the
    # bond pad sits 200 um above it and spans the full pad width, so its
    # x extent is bonding area, not approach clearance.
    m2 = [p for p in geo_fine.polygons if p.layer == "M2"]
    m2_near_island = [p for p in m2 if p.bbox.ymin <= 1.0 and p.bbox.ymax >= -1.0]
    assert min(p.bbox.xmin for p in m2_near_island) == 1.5


def test_overlap_routing_origin_translates_m2() -> None:
    """Translating the cell must move the M2 route with the M1 island.

    Regression for Codex review on PR #113: the M2 coordinates were
    computed without the x origin, so at origin (20, 0) the M2 approach
    overlapped the island despite reporting a 7 um clearance.
    """
    gen = GalleryCellGenerator()
    spec = GalleryCellSpec(
        cell_kind="overlap_routing",
        junction_size_um=20.0,
        overlay_error_um=5.0,
        avoidance_clearance_um=7.0,
        lead_width_um=10.0,
    )
    geo = gen.generate(spec, TECH, (20.0, 0.0))
    m1 = [p for p in geo.polygons if p.layer == "M1"]
    island = next(
        p for p in m1 if p.bbox.xmin <= 20.0 <= p.bbox.xmax and p.bbox.ymin <= 0.0 <= p.bbox.ymax
    )
    assert (island.bbox.xmin, island.bbox.xmax) == (10.0, 30.0)
    m2 = [p for p in geo.polygons if p.layer == "M2"]
    # Approach starts clr beyond the binding M1 edge (lead half-width 5):
    # 20 + max(10, 5) + 7 = 37, so the island (xmax 30) keeps its 7 um.
    # The bond pad is excluded: it sits 200 um above the island and spans
    # the full pad width, so its x extent is bonding area, not clearance.
    m2_near_island = [p for p in m2 if p.bbox.ymin <= 10.0 and p.bbox.ymax >= -10.0]
    assert min(p.bbox.xmin for p in m2_near_island) == 37.0
    assert min(p.bbox.xmin for p in m2_near_island) - island.bbox.xmax == 7.0
    m2_pad = next(p for p in geo.ports if p.name == "M2_PAD")
    assert m2_pad.center[0] == 42.0


def test_overlap_routing_m2_pad_is_full_pad_size() -> None:
    """The M2 bond pad is drawn at the requested pad width.

    Regression for Codex review on PR #113 (follow-up): the pad was drawn
    at the lead half-width, a 10 x 150 um strip, while the M2_PAD port
    advertised a 150 um width. The pad must be pad_size_um square; only
    the connecting lead stays at the lead width.
    """
    gen = GalleryCellGenerator()
    spec = GalleryCellSpec(cell_kind="overlap_routing")  # defaults: lead 10, pad 150, seg 200
    geo = gen.generate(spec, TECH, (0.0, 0.0))
    m2 = [p for p in geo.polygons if p.layer == "M2"]
    # The pad is the M2 polygon on top of the vertical lead (y 200..350).
    pad = next(p for p in m2 if p.bbox.ymin == 200.0)
    assert (pad.bbox.xmax - pad.bbox.xmin, pad.bbox.ymax - pad.bbox.ymin) == (150.0, 150.0)
    # The connecting lead below it stays at the lead width.
    lead = next(p for p in m2 if p.bbox.ymin == 0.0 and p.bbox.ymax == 200.0)
    assert lead.bbox.xmax - lead.bbox.xmin == 10.0
    # Port and drawn pad agree.
    port = next(p for p in geo.ports if p.name == "M2_PAD")
    assert port.width == 150.0


def test_overlap_routing_short_segment_rejected() -> None:
    """A segment too short to keep the M2 pad off the M1 island is rejected.

    Regression for Codex review on PR #120 (follow-up to PR #113): the
    widened full-width M2 pad clears the island only in y, so with
    segment_length_um=5 under the defaults the pad overlapped the island
    by 100 um^2 while the metadata still claimed a 7 um separation and
    that the M1 step is never crossed.
    """
    gen = GalleryCellGenerator()
    # Spec-level premise check: 5 < junction/2 + clearance = 10 + 7.
    with pytest.raises(ValueError):
        GalleryCellSpec(cell_kind="overlap_routing", segment_length_um=5.0)
    # Boundary: seg == half-island + clearance generates, pad exactly clr
    # above the island top.
    spec = GalleryCellSpec(cell_kind="overlap_routing", segment_length_um=17.0)
    geo = gen.generate(spec, TECH, (0.0, 0.0))
    m2_pad = next(
        p for p in geo.polygons if p.layer == "M2" and p.bbox.ymin == 17.0
    )
    assert m2_pad.bbox.ymin - 10.0 == 7.0  # island top 10, clearance 7
    # Exact tech-aware generator bound: the island is the PDK min width
    # (2.0 um), not the 0.5 um junction, so seg must reach 1.0 + 0.5 even
    # though the spec check (0.25 + 0.5) passes.
    fine_short = GalleryCellSpec(
        cell_kind="overlap_routing",
        junction_size_um=0.5,
        overlay_error_um=0.05,
        avoidance_clearance_um=0.5,
        lead_width_um=2.0,
        segment_length_um=0.75,
    )
    with pytest.raises(ValueError):
        gen.generate(fine_short, TECH, (0.0, 0.0))
    fine_ok = GalleryCellSpec(
        cell_kind="overlap_routing",
        junction_size_um=0.5,
        overlay_error_um=0.05,
        avoidance_clearance_um=0.5,
        lead_width_um=2.0,
        segment_length_um=1.5,
    )
    geo_fine = gen.generate(fine_ok, TECH, (0.0, 0.0))
    assert geo_fine.metadata["m1_m2_min_separation_um"] == 0.5


def test_transmon_readout_composes_sub_generators() -> None:
    gen = GalleryCellGenerator()
    spec = GalleryCellSpec(
        cell_kind="transmon_readout",
        junction_size_um=0.2,
        trace_width_um=4.0,
        resonator_width_um=10.0,
        resonator_gap_um=6.0,
        resonator_length_um=4918.5,
        coupling_gap_um=4.0,
    )
    geo = gen.generate(spec, TECH, (0.0, 0.0))
    sub = geo.metadata["sub_devices"]
    # SQUID has 12 polygons; resonator has 8; composition is exact.
    assert sub["squid"]["polygon_count"] == 12
    assert sub["resonator"]["polygon_count"] == 8
    assert len(geo.polygons) == 20
    assert len(geo.ports) == 8


# ---------------------------------------------------------------------------
# Test-structure generator
# ---------------------------------------------------------------------------


def test_vernier_geometry_and_reading() -> None:
    gen = ProcessTestStructureGenerator()
    spec = ProcessTestStructureSpec(kind="vernier")
    geo = gen.generate(spec, TECH, (0.0, 0.0))
    assert len(geo.polygons) == 22  # 11 ticks per scale
    assert set(geo.layers()) == {"M1", "M2"}
    assert geo.metadata["overlay_range_um"] == pytest.approx(0.5)
    assert "multiply by vernier_step_um" in geo.metadata["how_to_read"]


def test_vernier_reading_sign() -> None:
    """A rightward M2 displacement reads positive.

    Regression for Codex review on PR #113 (follow-up): the old reading
    rule reported index * step, but the M2 pitch is P + step, so a +0.2 um
    rightward M2 displacement aligns tick −2 — the old rule read −0.2 um.
    The reading is the negated index times the step.
    """
    gen = ProcessTestStructureGenerator()
    spec = ProcessTestStructureSpec(kind="vernier")  # P=10, step=0.1, 11 ticks
    geo = gen.generate(spec, TECH, (0.0, 0.0))
    m1_centres = sorted(
        (p.bbox.xmin + p.bbox.xmax) / 2.0 for p in geo.polygons if p.layer == "M1"
    )
    m2_centres = sorted(
        (p.bbox.xmin + p.bbox.xmax) / 2.0 for p in geo.polygons if p.layer == "M2"
    )
    # Displace the M2 scale +0.2 um (to the right) and find the tick that
    # lines up with an M1 tick. Tick index i sits at i * (P + step).
    delta = 0.2
    aligned = None
    for i, cx in enumerate(m2_centres, start=-5):
        if any(abs(cx + delta - m1) < 1e-9 for m1 in m1_centres):
            aligned = i
    assert aligned == -2
    assert read_vernier_overlay_um(aligned, spec.vernier_step_um) == pytest.approx(delta)
    # The documented rule states the negation.
    assert "negate" in geo.metadata["how_to_read"]


def test_dose_matrix_sizes_grow_with_dose() -> None:
    gen = ProcessTestStructureGenerator()
    spec = ProcessTestStructureSpec(kind="dose_matrix")
    geo = gen.generate(spec, TECH, (0.0, 0.0))
    assert len(geo.polygons) == 15  # 5 columns x 3 rows
    assert geo.metadata["doses"] == [0.8, 0.9, 1.0, 1.1, 1.2]
    widths = sorted({round(p.bbox.xmax - p.bbox.xmin, 6) for p in geo.polygons})
    assert widths[0] == pytest.approx(8.0)  # 10 µm * 0.8
    assert widths[-1] == pytest.approx(12.0)  # 10 µm * 1.2


def test_spacing_sweep_gaps_increase() -> None:
    gen = ProcessTestStructureGenerator()
    spec = ProcessTestStructureSpec(kind="spacing_sweep")
    geo = gen.generate(spec, TECH, (0.0, 0.0))
    assert geo.metadata["gaps_um"] == [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0]
    assert len(geo.polygons) == 9  # 8 gaps + closing line


def test_junction_sweep_sizes() -> None:
    gen = ProcessTestStructureGenerator()
    spec = ProcessTestStructureSpec(kind="junction_sweep")
    geo = gen.generate(spec, TECH, (0.0, 0.0))
    assert geo.metadata["junction_sizes_um"] == [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8]
    assert set(geo.layers()) == {"JJ"}


def test_test_structure_spec_validators() -> None:
    with pytest.raises(ValueError):
        ProcessTestStructureSpec(kind="vernier", vernier_ticks=10)  # must be odd
    with pytest.raises(ValueError):
        ProcessTestStructureSpec(kind="dose_matrix", dose_pitch_um=5.0)  # too small


def test_explain_unknown_kind() -> None:
    with pytest.raises(KeyError):
        explain_test_structure("nope")


def test_generators_registered() -> None:
    registry = default_registry(discover=False)
    assert "GalleryCell" in registry
    assert "ProcessTestStructure" in registry
    assert registry.get("GalleryCell").params_model is GalleryCellSpec
    assert registry.get("ProcessTestStructure").params_model is ProcessTestStructureSpec


# ---------------------------------------------------------------------------
# CLI round-trips
# ---------------------------------------------------------------------------


def test_cli_gallery_profiles(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["gallery", "profiles"]) == 0
    out = capsys.readouterr().out
    payload = json.loads(out)
    assert set(payload) == {"P1", "P2", "P3", "P4", "P5", "P6"}


def test_cli_gallery_profile_unknown_is_exit_2() -> None:
    assert main(["gallery", "profile", "P9"]) == 2


def test_cli_gallery_test_structure(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["gallery", "test-structure", "--kind", "dose_matrix"]) == 0
    out = capsys.readouterr().out
    assert "dose_matrix" in out and "15 polygons" in out


def test_cli_gallery_check_pass_and_fail(tmp_path, capsys: pytest.CaptureFixture[str]) -> None:
    passing = LayoutSpec(
        component="GalleryCell",
        technology="generic_2metal",
        target={"junction_size_um": 20.0},
        parameters={
            "cell_kind": "overlap_routing",
            "junction_size_um": 20.0,
            "overlay_error_um": 5.0,
            "avoidance_clearance_um": 7.0,
        },
        metadata={
            "process_premise": {
                "step_height_nm": 200.0,
                "film_thickness_nm": 200.0,
                "resist_thickness_nm": 600.0,
                "metal_thickness_nm": 200.0,
                "spacing_um": 2.0,
                "overlap_um": 7.0,
                "overlay_um": 5.0,
            }
        },
    )
    path = tmp_path / "layout.json"
    path.write_text(passing.model_dump_json(), encoding="utf-8")
    assert main(["gallery", "check", str(path), "--profile", "P6"]) == 0

    failing = passing.model_copy(
        update={
            "metadata": {
                "process_premise": {
                    "step_height_nm": 300.0,
                    "film_thickness_nm": 200.0,
                }
            }
        }
    )
    path2 = tmp_path / "layout_fail.json"
    path2.write_text(failing.model_dump_json(), encoding="utf-8")
    assert main(["gallery", "check", str(path2), "--profile", "P6"]) == 1
    assert main(["gallery", "check", str(path2), "--profile", "P9"]) == 2


# ---------------------------------------------------------------------------
# GalleryCell research model
# ---------------------------------------------------------------------------


def test_research_gallery_cell_registered() -> None:
    from textlayout.research.engine import research_components

    assert "GalleryCell" in research_components()


def test_research_gallery_cell_overlap_routing() -> None:
    from textlayout.research.engine import research

    spec = LayoutSpec(
        component="GalleryCell",
        technology="generic_2metal",
        parameters={
            "cell_kind": "overlap_routing",
            "junction_size_um": 20.0,
            "overlay_error_um": 5.0,
            "avoidance_clearance_um": 7.0,
        },
    )
    report = research(spec, TECH)
    assert report.component == "GalleryCell"
    assert report.references and report.equations
    assert report.analytical_estimates["junction_survival_margin_um"] == 10.0
    assert report.analytical_estimates["avoidance_margin_um"] == 2.0


def test_research_gallery_cell_transmon_readout_f0() -> None:
    from textlayout.research.engine import research

    spec = LayoutSpec(
        component="GalleryCell",
        technology="generic_2metal",
        parameters={
            "cell_kind": "transmon_readout",
            "resonator_width_um": 10.0,
            "resonator_gap_um": 6.0,
            "resonator_length_um": 4918.5,
        },
    )
    report = research(spec, TECH)
    # PEC quarter-wave on silicon (eps_eff 6.45): 6 GHz by construction.
    assert abs(report.analytical_estimates["readout_f0_ghz_pec"] - 6.0) < 0.01
    assert report.analytical_estimates["readout_z0_ohm"] > 0


def test_research_process_test_structure_registered() -> None:
    """Codex review on PR #113: a ProcessTestStructure spec must have a
    research model, or GenerateWorkflow raises MissingResearchError."""
    from textlayout.research.engine import research, research_components

    assert "ProcessTestStructure" in research_components()
    spec = LayoutSpec(
        component="ProcessTestStructure",
        technology="generic_2metal",
        parameters={"kind": "vernier"},
    )
    report = research(spec, TECH)
    assert report.component == "ProcessTestStructure"
    assert report.references and report.equations
    # 11 ticks at 0.1 um/step: resolution 0.1 um, range ±0.5 um.
    assert report.analytical_estimates["resolution_um"] == 0.1
    assert report.analytical_estimates["range_um"] == 0.5
    # Codex review on PR #113 (follow-up): the vernier readout equation
    # carries the minus sign — a rightward M2 shift aligns a left tick.
    vernier_eq = next(e for e in report.equations if e.name == "Vernier overlay readout")
    assert vernier_eq.expression == "overlay_um = -aligned_tick_index * vernier_step_um"
    dose = LayoutSpec(
        component="ProcessTestStructure",
        technology="generic_2metal",
        parameters={"kind": "dose_matrix"},
    )
    assert research(dose, TECH).analytical_estimates["doses"] == [0.8, 0.9, 1.0, 1.1, 1.2]
    junction = LayoutSpec(
        component="ProcessTestStructure",
        technology="generic_2metal",
        parameters={"kind": "junction_sweep"},
    )
    assert research(junction, TECH).analytical_estimates["areas_um2"][0] == 0.01


def test_process_test_structure_workflow_exports(tmp_path) -> None:
    """All four kinds complete the standard workflow and export.

    Regression for Codex review on PR #113 (missing research model) plus
    the verifier exemptions a measurement sweep needs: its gaps are the
    measurand, so the param-scan minimum-gap check and the exact geometry
    spacing check do not apply to it.
    """
    from textlayout import build_default_workflow

    for kind in ("vernier", "dose_matrix", "spacing_sweep", "junction_sweep"):
        out = tmp_path / kind
        out.mkdir()
        spec = LayoutSpec(
            component="ProcessTestStructure",
            technology="generic_2metal",
            parameters={"kind": kind},
            outputs={"gds": True, "svg": True, "json": True, "png": True},
        )
        result = build_default_workflow().run(spec, output_dir=out, stem="output")
        assert result.report.passed, kind
        assert (out / "output.gds").is_file()
