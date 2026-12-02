"""Kinetic-inductance (L-square) corrections: P8 calibration + project geometries.

Hand values (see ``textlayout.verification.kinetic_inductance`` for the
derivations; every number below is reproducible from the published film
parameters or the frozen showcase geometry, not copied from a paper):

- P8 two-qubit film (35 nm Nb, Tc = 7.47 K, σn = 1.15e7 S/m):
  λeff ≈ 113 nm; L□ ≈ 0.47 pH/sq (coth 0.473, Mattis-Bardeen 0.458).
- P8 eight-qubit film (35 nm Nb, Tc = 8.24 K, RRR = 3.84, same ρ(300 K)
  assumed): L□ ≈ 0.26 pH/sq (coth 0.263, Mattis-Bardeen 0.249).
- P8 Fig. 1e (100 nm Nb, σn = 5.5e7 S/m): L□ ≈ 0.060 pH/sq (coth);
  the thin-film Mattis-Bardeen form gives 0.027 pH/sq — wrong by 2×
  because d = 100 nm > λeff ≈ 47 nm.
- Stack A M1 Nb 180 nm, literature assumptions (ρn = 5e-8 Ω·m, Tc 9.2 K):
  λeff ≈ 77 nm, L□ ≈ 0.10 pH/sq.
- CPW 02/05 (w = 10 µm, Z0 = 50 Ω, εeff = 6.45): L□ = 0.10 → α = 2.3%,
  δf/f = −1.16%, δZ0/Z0 = +1.17%; L□ = 0.47 (P8 film) → δf/f = −5.13%.
- Spiral 04 (N□ ≈ 444.7, Lgeo = 2.9583 nH FastHenry): L□ = 0.10 →
  Lk = 44.5 pH, δL/L = +1.50%; L□ = 0.47 → Lk = 209 pH, δL/L = +7.07%.
- Narrow CPW (w = 2 µm, Z0 ≈ 70 Ω): Stack A L□ = 0.085 → δf/f = −3.40%.
"""

from __future__ import annotations

import pytest

from textlayout._legacy.superconductivity import (
    sheet_kinetic_inductance_from_rn_ph,
    sheet_kinetic_inductance_ph,
)
from textlayout.verification.kinetic_inductance import (
    KINETIC_DEFAULT_LSQ_PH,
    KINETIC_WARN_ALPHA,
    cpw_kinetic_correction,
    kinetic_warning_needed,
    lambda_eff_nm,
    p8_eight_qubit_lsq_ph,
    p8_fig1e_lsq_ph,
    p8_two_qubit_lsq_ph,
    resonator_length_with_kinetic,
    sheet_lsq_coth_ph,
    sheet_lsq_mb_ph,
    spiral_kinetic_correction,
    superconducting_gap_mev,
)


def test_bcs_gap_matches_p8_fig1e_value() -> None:
    # P8 Fig. 1 uses Δ0 = 1.395 meV at Tc = 9.2 K.
    assert superconducting_gap_mev(9.2) == pytest.approx(1.398, abs=0.005)
    # P8 two-qubit film: Δ0 = 1.764 kB × 7.47 K ≈ 1.136 meV.
    assert superconducting_gap_mev(7.47) == pytest.approx(1.136, abs=0.005)


def test_p8_two_qubit_film_lsq_two_routes_agree() -> None:
    lam = lambda_eff_nm(sigma_n_s_per_m=1.15e7, tc_k=7.47)
    assert lam == pytest.approx(113.0, abs=0.5)
    lsq_coth = sheet_lsq_coth_ph(lambda_eff_nm=lam, thickness_nm=35.0)
    assert lsq_coth == pytest.approx(0.473, abs=0.005)
    # Thin-film Mattis-Bardeen route, R□ = 1/(σn d) = 2.484 Ω/sq.
    lsq_mb = sheet_lsq_mb_ph(sheet_resistance_ohm=2.484, tc_k=7.47)
    assert lsq_mb == pytest.approx(0.458, abs=0.005)
    # d = 35 nm << λeff = 113 nm, so the two routes must agree closely.
    assert abs(lsq_coth - lsq_mb) / lsq_coth < 0.04
    assert p8_two_qubit_lsq_ph() == pytest.approx(0.473, abs=0.005)


def test_p8_eight_qubit_film_lsq() -> None:
    # Tc = 8.24 K, RRR = 3.84, same ρ(300 K) as the two-qubit wafer.
    assert p8_eight_qubit_lsq_ph() == pytest.approx(0.263, abs=0.005)
    assert sheet_lsq_mb_ph(sheet_resistance_ohm=1.488, tc_k=8.24) == pytest.approx(
        0.249, abs=0.005
    )


def test_p8_fig1e_thick_film_needs_coth_form() -> None:
    lam = lambda_eff_nm(sigma_n_s_per_m=5.5e7, tc_k=9.2)
    assert lam == pytest.approx(46.6, abs=0.5)
    # d = 100 nm > λeff: the coth form is the correct one.
    assert p8_fig1e_lsq_ph() == pytest.approx(0.060, abs=0.005)
    # The thin-film Mattis-Bardeen form underestimates by ~2× here.
    assert sheet_lsq_mb_ph(sheet_resistance_ohm=0.182, tc_k=9.2) == pytest.approx(
        0.027, abs=0.005
    )


def test_stack_a_m1_lsq_from_literature_assumptions() -> None:
    # ρn = 5e-8 Ω·m, Tc = 9.2 K, d = 180 nm (NO measured project film data).
    lam = lambda_eff_nm(sigma_n_s_per_m=1.0 / 5e-8, tc_k=9.2)
    assert lam == pytest.approx(77.2, abs=0.5)
    assert sheet_lsq_coth_ph(lambda_eff_nm=lam, thickness_nm=180.0) == pytest.approx(
        0.099, abs=0.005
    )


def test_new_module_agrees_with_legacy_implementation() -> None:
    # Independent re-implementation cross-check against the legacy module:
    # same formulas, same numbers (guards against transcription errors).
    assert sheet_lsq_coth_ph(lambda_eff_nm=113.0, thickness_nm=35.0) == pytest.approx(
        sheet_kinetic_inductance_ph(113.0, 35.0), rel=1e-9
    )
    assert sheet_lsq_mb_ph(sheet_resistance_ohm=2.484, tc_k=7.47) == pytest.approx(
        sheet_kinetic_inductance_from_rn_ph(2.484, 7.47), rel=1e-9
    )


def test_cpw_10um_stack_a_correction_straddles_one_percent() -> None:
    # L□ = 0.062 (clean bound): δf/f = −0.72%; L□ = 0.10: δf/f = −1.16%.
    clean = cpw_kinetic_correction(
        lsq_ph=0.062, center_width_um=10.0, z0_ohm=50.0, eps_eff=6.45
    )
    assert clean.alpha == pytest.approx(0.0144, abs=0.001)
    assert clean.freq_shift_rel == pytest.approx(-0.0072, abs=0.0005)
    assert clean.z0_shift_rel == pytest.approx(0.0073, abs=0.0005)
    rep = cpw_kinetic_correction(
        lsq_ph=0.10, center_width_um=10.0, z0_ohm=50.0, eps_eff=6.45
    )
    assert rep.alpha == pytest.approx(0.0231, abs=0.001)
    assert rep.freq_shift_rel == pytest.approx(-0.0116, abs=0.0005)
    assert rep.z0_shift_rel == pytest.approx(0.0117, abs=0.0005)


def test_cpw_10um_on_p8_film_reproduces_p8_error_scale() -> None:
    # The project's own 10/6 µm CPW on P8's 35 nm film: δf/f ≈ −5.1%,
    # the same scale as P8's reported 5.4% average mode-frequency error.
    corr = cpw_kinetic_correction(
        lsq_ph=0.47, center_width_um=10.0, z0_ohm=50.0, eps_eff=6.45
    )
    assert corr.alpha == pytest.approx(0.0999, abs=0.002)
    assert corr.freq_shift_rel == pytest.approx(-0.0513, abs=0.001)


def test_narrow_cpw_2um_stack_a_is_multi_percent() -> None:
    # RULES minimum width, Stack A film: δf/f = −3.40% — not negligible.
    corr = cpw_kinetic_correction(
        lsq_ph=0.085, center_width_um=2.0, z0_ohm=70.0, eps_eff=6.45
    )
    assert corr.freq_shift_rel == pytest.approx(-0.0340, abs=0.001)


def test_spiral_04_kinetic_correction() -> None:
    # N□ ≈ 444.7 (4 turns, w = 4 µm, outer 129.168 µm), Lgeo = 2.9583 nH.
    stack_a = spiral_kinetic_correction(
        lsq_ph=0.10, n_squares=444.7, geometric_inductance_nh=2.9583
    )
    assert stack_a.lk_nh == pytest.approx(0.0445, abs=0.0005)
    assert stack_a.inductance_shift_rel == pytest.approx(0.0150, abs=0.0005)
    assert stack_a.freq_shift_rel == pytest.approx(-0.0075, abs=0.0005)
    p8_film = spiral_kinetic_correction(
        lsq_ph=0.47, n_squares=444.7, geometric_inductance_nh=2.9583
    )
    assert p8_film.lk_nh == pytest.approx(0.209, abs=0.001)
    assert p8_film.inductance_shift_rel == pytest.approx(0.0707, abs=0.001)
    assert p8_film.freq_shift_rel == pytest.approx(-0.0353, abs=0.001)


def test_resonator_length_shortens_with_kinetic_inductance() -> None:
    # 05 resonator PEC length 4918.465 µm; α = 2.3% (Stack A, L□ = 0.10).
    assert resonator_length_with_kinetic(4918.465, 0.0231) == pytest.approx(
        4861.3, abs=0.5
    )
    # On the P8 film (α ≈ 9.99%) the same resonator must shorten by ~250 µm.
    assert resonator_length_with_kinetic(4918.465, 0.0999) == pytest.approx(
        4666.3, abs=0.5
    )


def test_warning_threshold_is_the_tier0_budget() -> None:
    assert KINETIC_WARN_ALPHA == pytest.approx(0.01)
    assert KINETIC_DEFAULT_LSQ_PH == pytest.approx(0.0)
    # Stack A wide CPW (α = 2.3%) must warn; a 0.5% participation must not.
    assert kinetic_warning_needed(0.0231) is True
    assert kinetic_warning_needed(0.005) is False


def test_invalid_inputs_raise() -> None:
    with pytest.raises(ValueError):
        superconducting_gap_mev(0.0)
    with pytest.raises(ValueError):
        lambda_eff_nm(sigma_n_s_per_m=0.0, tc_k=9.2)
    with pytest.raises(ValueError):
        sheet_lsq_coth_ph(lambda_eff_nm=100.0, thickness_nm=0.0)
    with pytest.raises(ValueError):
        sheet_lsq_mb_ph(sheet_resistance_ohm=-1.0, tc_k=9.2)
    with pytest.raises(ValueError):
        cpw_kinetic_correction(
            lsq_ph=-0.1, center_width_um=10.0, z0_ohm=50.0, eps_eff=6.45
        )
    with pytest.raises(ValueError):
        spiral_kinetic_correction(lsq_ph=0.1, n_squares=0.0, geometric_inductance_nh=3.0)
    with pytest.raises(ValueError):
        resonator_length_with_kinetic(4918.465, 1.0)
    with pytest.raises(ValueError):
        kinetic_warning_needed(1.5)
