"""Goppl diagnostic ladder scaffolding (F5): implied eps_eff, the variant
matrix, the two-layer pass criterion, and the summary-table updater.

All executed values are the committed gallery records; the tests assert the
scaffolding reproduces them (implied eps_eff anchors, variant statuses),
never a new solver result.
"""

from __future__ import annotations

import pytest

from textlayout.simulation.goppl_diagnostics import (
    GOPPL_MEASURED_GHZ,
    TABLE_BEGIN,
    TABLE_END,
    assess_two_layer,
    error_vs_measured_pct,
    f5_status_lines,
    f5_variant_matrix,
    implied_eps_eff,
    render_variant_table,
    update_summary_variant_table,
)


class TestImpliedEpsEff:
    def test_measured_gives_the_fitted_eps_eff(self) -> None:
        # Paper's fitted eps_eff 5.05; the straight-line model gives 5.07.
        assert implied_eps_eff(5.8491) == pytest.approx(5.0713, abs=1e-3)

    def test_single_layer_gives_the_conformal_eps_eff(self) -> None:
        # Conformal single-layer eps_eff 6.45; openEMS 5.1895 GHz gives 6.44.
        assert implied_eps_eff(5.1895) == pytest.approx(6.4424, abs=1e-3)
        assert implied_eps_eff(5.1864) == pytest.approx(6.4501, abs=1e-3)

    def test_palace_gives_the_research_note_eps_eff(self) -> None:
        # Research note: Palace 4.2677 GHz implies eps_eff ~9.5.
        assert implied_eps_eff(4.2677) == pytest.approx(9.5260, abs=1e-3)

    def test_paper_fem_gives_the_paper_eps_eff(self) -> None:
        # Paper FEM 5.753 GHz, eps_eff 5.22; straight-line model gives 5.24
        # (meander/end-effect caveat, as documented in the module).
        assert implied_eps_eff(5.753) == pytest.approx(5.2421, abs=1e-3)

    def test_short_strip_uses_its_own_length(self) -> None:
        # 2026-12-08 sweep: L2 CPW 8.534 GHz at L = 5690 um implies 9.53,
        # L2b 8.499 GHz implies 9.61 -- NOT the ~38 that the full-length
        # formula would give for either.
        assert implied_eps_eff(8.534007358, 5690.0) == pytest.approx(9.53, abs=0.01)
        assert implied_eps_eff(8.498979985, 5690.0) == pytest.approx(9.61, abs=0.01)
        assert implied_eps_eff(16.676013508, 2845.0) == pytest.approx(9.98, abs=0.01)

    def test_bad_inputs_rejected(self) -> None:
        with pytest.raises(ValueError, match="f0_ghz must be finite and positive"):
            implied_eps_eff(0.0)
        with pytest.raises(ValueError, match="length_um must be finite and positive"):
            implied_eps_eff(5.0, length_um=-1.0)


class TestErrorVsMeasured:
    def test_recorded_errors(self) -> None:
        assert error_vs_measured_pct(5.1895) == pytest.approx(-11.28, abs=0.01)
        assert error_vs_measured_pct(4.2677) == pytest.approx(-27.04, abs=0.01)
        assert error_vs_measured_pct(GOPPL_MEASURED_GHZ) == pytest.approx(0.0, abs=1e-9)


class TestVariantMatrix:
    def test_all_five_arms_present(self) -> None:
        arms = {variant.arm for variant in f5_variant_matrix()}
        assert arms == {"mesh_ladder", "floor_bc", "substrate_depth", "two_layer", "boundary"}

    def test_executed_variants_carry_the_committed_values(self) -> None:
        executed = {
            variant.name: variant.f0_ghz
            for variant in f5_variant_matrix()
            if variant.status == "EXECUTED"
        }
        assert executed["mesh scale 2.0"] == pytest.approx(4.674877, abs=1e-6)
        assert executed["mesh scale 1.0"] == pytest.approx(4.267735, abs=1e-6)
        assert executed["floor PEC (scale 1.0)"] == pytest.approx(4.267735, abs=1e-6)
        assert executed["floor PMC (scale 1.0)"] == pytest.approx(4.267686, abs=1e-6)
        assert executed["substrate 2000 um (scale 2.0)"] == pytest.approx(4.789898, abs=1e-6)
        # 2026-12-08 sweep: VTU-identified CPW fundamentals (not modes[0]).
        assert executed["strip L=5.69 mm, box fixed"] == pytest.approx(8.534007, abs=1e-6)
        assert executed["strip L=5.69 mm, box halved"] == pytest.approx(8.498980, abs=1e-6)
        assert executed["grounds 100 um wide"] == pytest.approx(4.549281, abs=1e-6)
        assert executed["vacuum 2000 um"] == pytest.approx(4.391896, abs=1e-6)
        assert executed["box 22.76 mm long"] == pytest.approx(4.283845, abs=1e-6)
        assert executed["feedline, 10 um coupling gaps"] == pytest.approx(4.710678, abs=1e-6)
        assert executed["mesh L=2.845 mm scale 2.0"] == pytest.approx(16.676014, abs=1e-6)

    def test_short_strip_rows_use_their_own_length(self) -> None:
        table = render_variant_table(f5_variant_matrix())
        # L2 row: 8.534 GHz at L = 5690 um -> implied eps_eff 9.53.
        l2 = [line for line in table.splitlines() if "box fixed" in line][0]
        assert "9.53" in l2
        # L2b row: 8.499 GHz at L = 5690 um -> implied eps_eff 9.61.
        l2b = [line for line in table.splitlines() if "box halved" in line][0]
        assert "9.61" in l2b
        # L=2.845 mm row: 16.676 GHz -> implied eps_eff 9.98.
        short = [line for line in table.splitlines() if "L=2.845 mm scale 2.0" in line][0]
        assert "9.98" in short

    def test_unfinished_rungs_are_blocked_not_silent(self) -> None:
        blocked = {variant.name for variant in f5_variant_matrix() if variant.status == "BLOCKED"}
        assert "mesh scale finer than 1.0" in blocked
        assert "substrate semi-infinite approx." in blocked
        assert "two-layer Si + 550 nm SiO2 (Palace)" in blocked
        assert "two-layer Si + 550 nm SiO2 (openEMS)" in blocked
        assert "mesh L=2.845 mm scale 1.0" in blocked
        assert "mesh L=2.845 mm scale 1.414" in blocked
        for variant in f5_variant_matrix():
            if variant.status == "BLOCKED":
                assert variant.note, variant.name
                assert variant.f0_ghz is None, variant.name


class TestTwoLayerCriterion:
    def test_within_two_percent_passes(self) -> None:
        passes, error = assess_two_layer(5.8491 * 0.99)
        assert passes is True
        assert error == pytest.approx(-1.0, abs=1e-9)

    def test_single_layer_value_fails(self) -> None:
        passes, error = assess_two_layer(5.1895)
        assert passes is False
        assert error == pytest.approx(-11.28, abs=0.01)


class TestVariantTable:
    def test_table_carries_values_and_statuses(self) -> None:
        table = render_variant_table(f5_variant_matrix())
        assert "4.267734634" in table
        assert "9.53" in table  # implied eps_eff of the Palace value
        assert "BLOCKED" in table and "EXECUTED" in table
        assert "Implied eps_eff" in table

    def test_updater_appends_when_markers_absent(self) -> None:
        text = "# Goppl 2008 CPW lambda/2 resonator — Palace rerun\n"
        updated = update_summary_variant_table(text, f5_variant_matrix())
        assert updated.startswith(text)
        assert TABLE_BEGIN in updated and TABLE_END in updated
        assert "4.267734634" in updated

    def test_updater_replaces_idempotently_and_preserves_prose(self) -> None:
        prose = "# Title\n\nHand-written prose stays.\n"
        once = update_summary_variant_table(prose, f5_variant_matrix())
        twice = update_summary_variant_table(once, f5_variant_matrix())
        assert once == twice
        assert "Hand-written prose stays." in twice
        assert twice.count(TABLE_BEGIN) == 1 and twice.count(TABLE_END) == 1

    def test_f5_status_lines_record_the_block(self) -> None:
        lines = f5_status_lines()
        text = "\n".join(lines)
        assert "BLOCKED" in text
        assert "~2 h" in text or "2 h" in text
        assert "OOM-killed" in text
        assert "550 nm SiO2" in text or "SiO2 0.55 um" in text
