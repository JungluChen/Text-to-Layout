"""Parasitic-inductance corrections (theory ch. 20, §7 S1-S4).

Anchors are the chapter's own numbers: the ch. 03 ideal-cosine spectrum,
the E_J2 Fourier checks, the WM1 RMS table and per-device L_s* values,
the §3.2 CPW shift table, the §4 mutual-inductance bounds, and the §5
wirebond/airbridge magnitudes. WM1 device data are the SQuADDS measured
database (rev 0e25705f) via wm1_all_routes.json: E_J from L_J, E_C,geo
from the HFSS-sweep interpolation, measured f01/alpha.
"""

from __future__ import annotations

import pytest

from textlayout.cli import main
from textlayout.quantum.theory import (
    airbridge_inductance,
    flux_crosstalk,
    mutual_inductance_bound,
    resonator_parasitic_budget,
    series_inductance_shift,
    squid_flux_modulation,
    wirebond_inductance,
)
from textlayout.quantum.transmon_prediction import (
    el_ghz_from_ls_ph,
    joint_ls_diagnosis,
    predict_from_geometry,
    rms_pct,
    series_inductance_ratio,
    solve_ls_for_alpha,
    solve_ls_for_f01,
    transmon_spectrum,
    transmon_spectrum_series_l,
)

# (E_J GHz, E_C,geo HFSS GHz, f01 meas GHz, alpha meas MHz), WM1 qubit_1-6.
WM1 = [
    (16.876, 0.1562, 4.216, -153),
    (14.507, 0.1501, 3.896, -154),
    (15.611, 0.1909, 4.451, -189),
    (11.831, 0.1501, 3.586, -164),
    (12.351, 0.1826, 4.101, -210),
    (12.892, 0.1708, 3.881, -176),
]


# ---------------------------------------------------------------------------
# S1: series-L transmon model
# ---------------------------------------------------------------------------


def test_series_l_zero_reproduces_ideal_cosine_ch03_anchor():
    """Ch. 03 anchor: E_J=15, E_C=0.25 GHz -> f01=5.2142 GHz, a=-282.9 MHz."""
    result = transmon_spectrum_series_l(15.0, 0.25, 0.0)
    assert result.model == "ideal-cosine"
    assert result.f01_ghz == pytest.approx(5.2142, abs=1e-4)
    assert result.alpha_mhz == pytest.approx(-282.9, abs=0.1)
    f_ideal, a_ideal = transmon_spectrum(15.0, 0.25)
    assert result.f01_ghz == pytest.approx(f_ideal, rel=1e-12)
    assert result.alpha_mhz == pytest.approx(a_ideal, rel=1e-12)


def test_el_and_ratio():
    assert el_ghz_from_ls_ph(10.0) == pytest.approx(16346.15, rel=1e-4)
    assert series_inductance_ratio(15.0, el_ghz_from_ls_ph(10.0)) == pytest.approx(
        2.294e-4, rel=1e-3
    )
    with pytest.raises(ValueError):
        el_ghz_from_ls_ph(0.0)


def test_ueff_second_harmonic_matches_ej2_formula():
    """Ch. 20 §2.1: Fourier a_2 == E_J^2/(4 E_L) at 10 pH and 363 pH."""
    for l_s_ph, want_mhz in ((10.0, 3.441), (363.0, 124.9)):
        result = transmon_spectrum_series_l(15.0, 0.25, l_s_ph)
        e_l = el_ghz_from_ls_ph(l_s_ph)
        assert result.e_j2_ghz * 1000.0 == pytest.approx(want_mhz, rel=5e-3)
        assert result.e_j2_ghz == pytest.approx(15.0**2 / (4.0 * e_l), rel=5e-3)


def test_first_order_formulas_match_full_diagonalisation():
    """Ch. 20 §1.4: alpha ~= -E_C (1-12r), df01/f01 ~= -(1/2) L_s/L_J."""
    f0, a0 = transmon_spectrum(15.0, 0.25)
    l_j_nh = 163.4615 / 15.0
    for l_s_ph in (10.0, 100.0):
        result = transmon_spectrum_series_l(15.0, 0.25, l_s_ph)
        r = series_inductance_ratio(15.0, el_ghz_from_ls_ph(l_s_ph))
        assert result.alpha_mhz == pytest.approx(a0 * (1.0 - 12.0 * r), rel=0.02)
        assert result.f01_ghz == pytest.approx(
            f0 * (1.0 - 0.5 * (l_s_ph / 1000.0) / l_j_nh), rel=0.01
        )


def test_wm1_rms_table_physical_ls_is_only_0p2_to_0p3_percent():
    """Ch. 20 §2.3: at the physical L_s = 10 pH the RMS barely moves."""
    want = {
        0.0: (3.58, 8.11),
        10.0: (3.55, 7.91),
        100.0: (3.28, 6.23),
        300.0: (2.73, 4.15),
        500.0: (2.28, 5.80),
    }
    for l_s_ph, (f01_want, alpha_want) in want.items():
        f_pred, a_pred = [], []
        for e_j, e_c, _, _ in WM1:
            result = transmon_spectrum_series_l(e_j, e_c, l_s_ph)
            f_pred.append(result.f01_ghz)
            a_pred.append(result.alpha_mhz)
        assert rms_pct(f_pred, [w[2] for w in WM1]) == pytest.approx(
            f01_want, abs=0.05
        )
        assert rms_pct(a_pred, [w[3] for w in WM1]) == pytest.approx(
            alpha_want, abs=0.05
        )


def test_joint_diagnosis_wm1_qubit_1_ratio_2p9_cannot_explain():
    """Ch. 20 §2.2: Q1 needs L_s*(a)=410 pH but L_s*(f01)=1195 pH."""
    diagnosis = joint_ls_diagnosis(16.876, 0.1562, 4.216, -153.0)
    assert diagnosis.l_s_star_alpha_ph == pytest.approx(410, rel=0.03)
    assert diagnosis.l_s_star_f01_ph == pytest.approx(1195, rel=0.03)
    assert diagnosis.ratio == pytest.approx(2.9, rel=0.05)
    assert diagnosis.verdict == "series-inductance-cannot-explain"
    # At L_s*(alpha) the f01 error stays +3.27% (ch. 20 Table §2.2).
    assert diagnosis.f01_residual_at_ls_alpha_pct == pytest.approx(3.27, abs=0.1)


def test_joint_diagnosis_wm1_qubit_4_and_qubit_5():
    """Q4: 90/253 pH (ratio ~2.8); Q5: no root either way (wrong sign)."""
    q4 = joint_ls_diagnosis(11.831, 0.1501, 3.586, -164.0)
    assert q4.l_s_star_alpha_ph == pytest.approx(90, rel=0.05)
    assert q4.l_s_star_f01_ph == pytest.approx(253, rel=0.05)
    assert q4.verdict == "series-inductance-cannot-explain"
    q5 = joint_ls_diagnosis(12.351, 0.1826, 4.101, -210.0)
    assert q5.l_s_star_alpha_ph is None
    assert q5.l_s_star_f01_ph is None
    assert q5.ratio is None
    assert q5.verdict == "series-inductance-cannot-explain"


def test_solve_ls_helpers_agree_with_diagnosis():
    assert solve_ls_for_alpha(16.876, -153.0, 0.1562) == pytest.approx(410, rel=0.03)
    assert solve_ls_for_f01(16.876, 4.216, 0.1562) == pytest.approx(1195, rel=0.03)
    assert solve_ls_for_alpha(12.351, -210.0, 0.1826) is None


def test_joint_diagnosis_ratio_is_two_sided():
    """Codex PR #119: a device whose alpha root exceeds its f01 root by
    >2x must also be cannot-explain. The old one-sided L_s*(f01)/L_s*(alpha)
    ratio passed this synthetic device (roots 300/50 pH, ratio 0.17) as
    'consistent' despite the sixfold disagreement."""
    at_50 = transmon_spectrum_series_l(15.0, 0.19, 50.0)
    at_300 = transmon_spectrum_series_l(15.0, 0.19, 300.0)
    diagnosis = joint_ls_diagnosis(15.0, 0.19, at_50.f01_ghz, at_300.alpha_mhz)
    assert diagnosis.l_s_star_alpha_ph == pytest.approx(300.0, rel=0.01)
    assert diagnosis.l_s_star_f01_ph == pytest.approx(50.0, rel=0.01)
    assert diagnosis.ratio == pytest.approx(6.0, rel=0.01)
    assert diagnosis.verdict == "series-inductance-cannot-explain"


def test_solve_ls_endpoint_stays_inside_ueff_domain():
    """Codex PR #119: with E_J=40, E_C=0.05 the single-minimum search bound
    used to land exactly on E_J/E_L = 0.9, which _ueff_fourier_coefficients
    rejects — both solvers raised before bisection began, even for a
    target generated at a small valid inductance."""
    target = transmon_spectrum_series_l(40.0, 0.05, 10.0)
    assert solve_ls_for_alpha(40.0, target.alpha_mhz, 0.05) == pytest.approx(
        10.0, rel=0.02
    )
    assert solve_ls_for_f01(40.0, target.f01_ghz, 0.05) == pytest.approx(
        10.0, rel=0.02
    )


def test_series_l_fourier_adapts_at_high_ratio():
    """Codex PR #119 (round 4): at E_J/E_L = 0.8 eight harmonics corrupt
    alpha — even its sign (+44.1 MHz). The adaptive ladder must return
    the converged spectrum: alpha -9.01 MHz, f01 2.9726 GHz, with the
    method recording the adapted harmonic count."""
    result = transmon_spectrum_series_l(40.0, 0.05, 3269.23)
    assert result.alpha_mhz == pytest.approx(-9.01, abs=0.1)
    assert result.f01_ghz == pytest.approx(2.9726, abs=0.001)
    assert "cos 32 phi" in result.method


def test_adiabatic_gate_refuses_and_truncation_warns():
    """S1: series-mode frequency <= 10x f01 -> refuse (full 2D needed)."""
    with pytest.raises(ValueError, match="full 2D diagonalisation"):
        transmon_spectrum_series_l(15.0, 0.25, 5000.0, c_j_ff=1000.0)
    # r >= 0.02 (L_s = 1000 pH at E_J = 15 GHz): full U_eff used, warned.
    result = transmon_spectrum_series_l(15.0, 0.25, 1000.0)
    assert result.model == "full-Ueff"
    assert any("truncated E_J2" in w for w in result.warnings)
    # 10x the measured 10 pH: warned as unphysically large if fitted.
    result = transmon_spectrum_series_l(15.0, 0.25, 300.0, l_s_source="fitted")
    assert any("FITTED" in w.upper() or "fitted" in w for w in result.warnings)
    assert any("10 +/- 1 pH" in w for w in result.warnings)


def test_predict_from_geometry_ls_source_must_be_declared():
    """S1: a nonzero L_s without provenance raises; never silently fitted."""
    with pytest.raises(ValueError, match="l_s_source"):
        predict_from_geometry(9.686, 240.0, 215.0, 10.0, l_s_ph=10.0)
    pred = predict_from_geometry(
        9.686, 240.0, 215.0, 10.0, l_s_ph=10.0, l_s_source="measured"
    )
    assert pred.l_s_ph == 10.0
    assert pred.l_s_source == "measured"
    assert pred.f01_ghz == pytest.approx(4.519, abs=0.01)
    assert pred.alpha_mhz == pytest.approx(-177.7, abs=1.0)
    fitted = predict_from_geometry(
        9.686, 240.0, 215.0, 10.0, l_s_ph=300.0, l_s_source="fitted"
    )
    assert any("FITTED" in a for a in fitted.assumptions)
    # L_s = 0 default is unchanged (existing anchor).
    ideal = predict_from_geometry(9.686, 240.0, 215.0, 10.0)
    assert ideal.l_s_ph == 0.0
    assert ideal.f01_ghz == pytest.approx(4.521, abs=0.01)


# ---------------------------------------------------------------------------
# S2: CPW / interconnect corrections
# ---------------------------------------------------------------------------


def test_series_shift_cpw_anchor_table():
    """Ch. 20 §3.2: 6 GHz, L_tot = 2.085 nH; 100 pH -> -2.40% / -144 MHz."""
    result = series_inductance_shift(
        l_series_h=100e-12, l_total_h=2.085e-9, f0_hz=6e9, z0_ohm=50.0
    )
    assert result.valid
    # Chapter values are rounded (-2.40% is exactly -2.398%; -144 MHz is
    # -143.9 MHz); assert to the chapter's rounding, not to 1e-9.
    assert result.fractional_frequency_shift == pytest.approx(-0.024, rel=5e-3)
    assert result.f0_shift_hz == pytest.approx(-144e6, abs=1e6)
    assert result.fractional_impedance_shift == pytest.approx(0.024, rel=5e-3)
    assert result.z0_shifted_ohm == pytest.approx(51.2, rel=5e-3)
    small = series_inductance_shift(l_series_h=10e-12, l_total_h=2.085e-9, f0_hz=6e9)
    assert small.fractional_frequency_shift == pytest.approx(-0.0024, rel=5e-3)
    assert small.f0_shift_hz == pytest.approx(-14e6, abs=1e6)


def test_series_shift_beyond_first_order_withheld():
    """1 nH is ~half of L_tot: not a perturbation, no extrapolated value."""
    result = series_inductance_shift(l_series_h=1e-9, l_total_h=2.085e-9, f0_hz=6e9)
    assert not result.valid
    assert result.f0_shifted_hz is None
    assert result.fractional_frequency_shift is None
    assert any("first-order" in w for w in result.warnings)


def test_resonator_parasitic_budget_separate_terms():
    """Ch. 20 §3.2 anchor: L_tot = 2.282 nH -> f0 = 5.736 GHz (-4.4%)."""
    result = resonator_parasitic_budget(
        f_geometric_hz=6e9,
        l_geometric_h=2.085e-9,
        l_kinetic_h=0.0541e-9,
        l_parasitic_distributed_h=0.0424e-9,
        l_series_lumped_h=100e-12,
        z0_geometric_ohm=50.0,
    )
    assert result.valid
    assert result.l_total_h == pytest.approx(2.2815e-9, rel=1e-9)
    assert (
        result.geometric_fraction
        + result.kinetic_fraction
        + result.parasitic_distributed_fraction
        + result.series_lumped_fraction
    ) == pytest.approx(1.0)
    assert result.f0_corrected_hz == pytest.approx(5.736e9, rel=1e-3)
    assert result.fractional_frequency_shift == pytest.approx(-0.044, rel=0.02)
    assert result.z0_corrected_ohm == pytest.approx(52.30, rel=1e-3)
    assert result.fractional_shift_series_lumped == pytest.approx(
        -0.5 * 100e-12 / 2.2815e-9, rel=1e-9
    )


def test_resonator_budget_lumped_gate():
    result = resonator_parasitic_budget(
        f_geometric_hz=6e9, l_geometric_h=2.085e-9, l_series_lumped_h=300e-12
    )
    assert not result.valid
    assert result.f0_corrected_hz is None


# ---------------------------------------------------------------------------
# S3: mutual inductance and flux crosstalk
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "spacing_um, want_ph", [(50.0, 538.0), (100.0, 399.0), (200.0, 261.0), (500.0, 77.0)]
)
def test_mutual_inductance_bound_anchors(spacing_um, want_ph):
    """Ch. 20 §4: 1 mm parallel wires, unshielded upper bound."""
    result = mutual_inductance_bound(length_m=1e-3, spacing_m=spacing_um * 1e-6)
    assert result.valid
    assert result.mutual_inductance_ph == pytest.approx(want_ph, rel=0.02)


def test_mutual_inductance_bound_withheld_when_bracket_nonpositive():
    """Codex PR #119: l = 1 mm, d = 900 um (1 < l/d < e/2) made the
    formula return about -40 pH as a valid 'upper bound'."""
    result = mutual_inductance_bound(length_m=1e-3, spacing_m=900e-6)
    assert not result.valid
    assert result.mutual_inductance_ph is None
    assert result.mutual_inductance_h is None
    assert any("withheld" in w for w in result.warnings)


def test_mutual_inductance_bound_just_inside_domain():
    """l/d just above e/2 stays valid with a small positive bound."""
    result = mutual_inductance_bound(length_m=1e-3, spacing_m=700e-6)
    assert result.valid
    assert result.mutual_inductance_ph == pytest.approx(10.0, rel=0.05)
    assert any("UPPER BOUND" in w for w in result.warnings)
    assert any("not a design value" in w for w in result.warnings)


def test_mutual_bound_requires_long_wires():
    with pytest.raises(ValueError, match="must exceed"):
        mutual_inductance_bound(length_m=10e-6, spacing_m=50e-6)


def test_flux_crosstalk_matrix():
    result = flux_crosstalk(
        [[10e-12, 0.5e-12], [0.5e-12, 10e-12]], [1e-3, 0.0]
    )
    assert result.valid
    assert result.flux_ext_wb[0] == pytest.approx(1e-14, rel=1e-9)
    assert result.flux_ext_wb[1] == pytest.approx(5e-16, rel=1e-9)
    assert result.flux_ext_phi0[0] == pytest.approx(1e-14 / 2.067833848e-15, rel=1e-9)
    assert result.crosstalk_ratio[0][1] == pytest.approx(0.05)
    assert result.crosstalk_ratio[0][0] == pytest.approx(1.0)
    assert any("crosstalk" in w for w in result.warnings)  # 5% > 1% gate
    with pytest.raises(ValueError, match="symmetric"):
        flux_crosstalk([[10e-12, 0.5e-12], [0.6e-12, 10e-12]], [1e-3, 0.0])


def test_flux_crosstalk_rejects_nonfinite_inputs():
    """Codex PR #119: a NaN current (or inf offset) used to return
    valid=True with non-finite flux; the matrix entries were checked
    with _finite but the vectors were not."""
    import math

    with pytest.raises(ValueError, match="must be finite"):
        flux_crosstalk([[10e-12]], [math.nan])
    with pytest.raises(ValueError, match="must be finite"):
        flux_crosstalk([[10e-12]], [1e-6], offset_flux_wb=[math.inf])
    with pytest.raises(ValueError, match="must be finite"):
        flux_crosstalk([[10e-12]], [1e-6], offset_flux_wb=[-math.inf])


# ---------------------------------------------------------------------------
# S4: packaging inductance
# ---------------------------------------------------------------------------


def test_wirebond_anchor_1nh_per_mm():
    """Ch. 20 §5.2: 1 mm bond -> 1 nH, omega*L ~= 38 ohm at 6 GHz."""
    result = wirebond_inductance(length_mm=1.0, f_hz=6e9)
    assert result.inductance_nh == pytest.approx(1.0)
    assert result.impedance_ohm == pytest.approx(37.7, rel=0.01)
    assert any("not a" in w and "short" in w for w in result.warnings)
    three = wirebond_inductance(length_mm=1.0, n_parallel=3, f_hz=6e9)
    assert three.inductance_nh == pytest.approx(1.0 / 3.0)
    assert three.impedance_ohm == pytest.approx(37.7 / 3.0, rel=0.01)


def test_wirebond_near_flux_tunable_flags_rf_squid_risk():
    result = wirebond_inductance(length_mm=1.0, f_hz=6e9, near_flux_tunable=True)
    assert any("RF-SQUID" in w for w in result.warnings)
    assert any("airbridge" in w for w in result.warnings)


def test_airbridge_anchor_120um():
    """Ch. 20 §5.1: 120 um bridge -> ~60 pH, omega*L ~ 2.3 ohm at 6 GHz."""
    result = airbridge_inductance(length_um=120.0, f_hz=6e9)
    assert result.inductance_ph == pytest.approx(60.0)
    assert result.impedance_ohm == pytest.approx(2.26, rel=0.02)
    assert result.valid


# ---------------------------------------------------------------------------
# SQUID loop-inductance gate (S1 applied to the flux-tuned JPA/TWPA core)
# ---------------------------------------------------------------------------


def test_squid_loop_inductance_beta_l_gate():
    small = squid_flux_modulation(
        ic_total_a=30e-9, ec_hz=250e6, loop_inductance_ph=100.0
    )
    assert small.valid
    assert small.beta_l == pytest.approx(0.00912, rel=0.01)
    assert small.f01_hz is not None
    hysteretic = squid_flux_modulation(
        ic_total_a=1e-6, ec_hz=250e6, loop_inductance_ph=1000.0
    )
    assert hysteretic.beta_l == pytest.approx(3.04, rel=0.01)
    assert not hysteretic.valid
    assert hysteretic.f01_hz is None
    assert hysteretic.df01_dflux_ratio_hz is None
    assert any("hysteretic" in w for w in hysteretic.warnings)


# ---------------------------------------------------------------------------
# TWPA per-cell series inductance (S1/S2 applied to the SNAIL line)
# ---------------------------------------------------------------------------

_BELL2015 = dict(r=6.0, flux_ratio=0.45, i_js0_ua=1.0, c_gnd_ff=50.0, c_js_ff=50.0)


def test_twpa_series_l_zero_reproduces_bell_anchor():
    """L_s = 0 reproduces the Bell 2015 phase-match anchor exactly."""
    from textlayout.quantum.theory import twpa_gain

    result = twpa_gain(
        **_BELL2015, f_pump_hz=6.5e9, f_signal_hz=3.6e9, n_cells=600,
        alpha_p_per_cell_rad=-0.00643, cell_length_um=8.0,
    )
    assert result.valid
    assert result.delta_k_per_cell_rad == pytest.approx(0.0173, abs=1e-4)
    assert result.gain_db == pytest.approx(21.5, abs=0.1)
    assert result.l_series_ph == 0.0
    assert result.l_snail_h == result.l_cell_h
    assert result.l_snail_h == pytest.approx(299.8e-12, rel=0.02)


def test_twpa_series_l_shifts_dispersion_and_warns():
    """10 pH/cell (3% of L_snail) moves k_p and the gain; 100 pH warns."""
    from textlayout.quantum.theory import twpa_gain

    base = twpa_gain(
        **_BELL2015, f_pump_hz=6.5e9, f_signal_hz=3.6e9, n_cells=600,
        alpha_p_per_cell_rad=-0.00643,
    )
    with_ls = twpa_gain(
        **_BELL2015, f_pump_hz=6.5e9, f_signal_hz=3.6e9, n_cells=600,
        alpha_p_per_cell_rad=-0.00643, l_series_ph=10.0,
    )
    assert with_ls.l_cell_h == pytest.approx(base.l_cell_h + 10e-12, rel=1e-9)
    assert with_ls.k_pump_per_cell_rad > base.k_pump_per_cell_rad
    assert with_ls.gain_db != pytest.approx(base.gain_db)
    large_ls = twpa_gain(
        **_BELL2015, f_pump_hz=6.5e9, f_signal_hz=3.6e9, n_cells=600,
        alpha_p_per_cell_rad=-0.00643, l_series_ph=100.0,
    )
    assert any("L_s =" in w for w in large_ls.warnings)
    with pytest.raises(ValueError):
        twpa_gain(
            **_BELL2015, f_pump_hz=6.5e9, f_signal_hz=3.6e9, n_cells=600,
            alpha_p_per_cell_rad=-0.00643, l_series_ph=-1.0,
        )


def test_twpa_phase_match_threads_series_l():
    from textlayout.quantum.theory import twpa_phase_match

    result = twpa_phase_match(
        **_BELL2015, f_pump_hz=6.5e9, alpha_p_per_cell_rad=-0.00643,
        n_cells=600, l_series_ph=10.0,
    )
    assert result.l_series_ph == 10.0
    assert result.points  # phase-match lobes still found with L_s


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_theory_parasitic_subcommands(capsys):
    assert main(["theory", "transmon", "--ej-ghz", "15", "--ec-ghz", "0.25", "--json"]) == 0
    assert main(["theory", "transmon", "--ej-ghz", "15", "--ec-ghz", "0.25",
                 "--ls-ph", "10", "--ls-source", "measured", "--json"]) == 0
    assert main(["theory", "ls-diagnosis", "--ej-ghz", "16.876", "--ec-ghz", "0.1562",
                 "--f01-meas-ghz", "4.216", "--alpha-meas-mhz", "-153",
                 "--json"]) == 0
    assert main(["theory", "series-shift", "--ls-ph", "100", "--l-tot-nh", "2.085",
                 "--f-ghz", "6", "--json"]) == 0
    assert main(["theory", "resonator", "--f-ghz", "6", "--l-geo-nh", "2.085",
                 "--l-series-ph", "100", "--json"]) == 0
    assert main(["theory", "mutual", "--length-mm", "1", "--spacing-um", "100",
                 "--json"]) == 0
    assert main(["theory", "wirebond", "--length-mm", "1", "--f-ghz", "6",
                 "--json"]) == 0
    assert main(["theory", "airbridge", "--length-um", "120", "--f-ghz", "6",
                 "--json"]) == 0
    # Invalid: L_s without a declared source is a usage error (exit 2).
    assert main(["theory", "transmon", "--ej-ghz", "15", "--ec-ghz", "0.25",
                 "--ls-ph", "10", "--json"]) == 2
    # Invalid model: 1 nH series shift on a 2.085 nH resonator (exit 1).
    assert main(["theory", "series-shift", "--ls-ph", "1000", "--l-tot-nh", "2.085",
                 "--f-ghz", "6", "--json"]) == 1
    out = capsys.readouterr().out
    assert "series-inductance-cannot-explain" in out
