"""Analytic-anchor and validity-gate tests for quantum.theory calculators."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from textlayout.cli import main
from textlayout.quantum.theory import (
    ab_phase_rad,
    conversion_efficiency,
    flux_quantum_wb,
    jpa_gain,
    phase_from_flux_ratio,
    squeezing_noise_budget,
    squid_flux_modulation,
)


def test_flux_quantum_exact_si_anchor() -> None:
    # h/(2e) from exact SI constants; CODATA rounded value 2.067833848e-15 Wb.
    assert flux_quantum_wb() == pytest.approx(2.067833848e-15, rel=1e-9)
    assert ab_phase_rad(flux_quantum_wb()) == pytest.approx(2.0 * math.pi)
    assert phase_from_flux_ratio(0.5) == pytest.approx(math.pi)


def test_jpa_zero_pump_is_unity_reflection() -> None:
    result = jpa_gain(f_signal_hz=6e9, kappa_ext_hz=50e6, rho=0.0)
    assert result.valid
    assert result.gain_linear == pytest.approx(1.0)
    assert result.gain_db == pytest.approx(0.0)
    assert result.n_add_photons == pytest.approx(0.0)
    assert result.bandwidth_3db_hz is None  # peak gain <= 3 dB gate
    assert result.warnings


def test_jpa_gain_grows_toward_threshold_and_matches_closed_form() -> None:
    gains = [
        jpa_gain(f_signal_hz=6e9, kappa_ext_hz=50e6, rho=rho).gain_linear
        for rho in (0.0, 0.5, 0.9, 0.99)
    ]
    assert gains == sorted(gains)
    rho = 0.9
    expected = ((1.0 + rho**2) / (1.0 - rho**2)) ** 2  # lossless on resonance
    assert gains[2] == pytest.approx(expected)
    # g_p input path agrees with rho input path.
    via_g = jpa_gain(f_signal_hz=6e9, kappa_ext_hz=50e6, g_p_hz=rho * 50e6 / 2.0)
    assert via_g.gain_linear == pytest.approx(expected)


def test_jpa_bandwidth_is_exact_half_power_point() -> None:
    result = jpa_gain(f_signal_hz=6e9, kappa_ext_hz=50e6, rho=0.9)
    assert result.bandwidth_3db_hz is not None
    assert result.gain_on_resonance_linear is not None
    at_edge = jpa_gain(
        f_signal_hz=6e9,
        kappa_ext_hz=50e6,
        rho=0.9,
        detuning_hz=result.bandwidth_3db_hz / 2.0,
    )
    assert at_edge.gain_linear == pytest.approx(
        result.gain_on_resonance_linear / 2.0, rel=1e-9
    )
    assert result.gain_bandwidth_product_hz == pytest.approx(
        result.bandwidth_3db_hz * math.sqrt(result.gain_on_resonance_linear)
    )


def test_jpa_fixed_pump_susceptibility_anchor() -> None:
    # Independent derivation: fixed pump at signal+idler sum, idler detuning
    # -delta; conjugating the idler makes both diagonals kappa/2 + i*delta,
    # so D = (kappa/2 + i*delta)^2 - g_p^2. (A real determinant
    # (kappa/2)^2 + delta^2 - g_p^2 would give a ~2.8x too-wide bandwidth.)
    kappa, rho = 50e6, 0.9
    g_p = rho * kappa / 2.0

    def expected_gain(delta: float) -> float:
        diag = complex(kappa / 2.0, delta)
        return abs(kappa * diag / (diag**2 - g_p**2) - 1.0) ** 2

    for delta in (0.0, 2.5e6, 10e6, -10e6):
        result = jpa_gain(
            f_signal_hz=6e9, kappa_ext_hz=kappa, rho=rho, detuning_hz=delta
        )
        assert result.gain_linear == pytest.approx(expected_gain(delta), rel=1e-12)
    result = jpa_gain(f_signal_hz=6e9, kappa_ext_hz=kappa, rho=rho)
    assert result.bandwidth_3db_hz == pytest.approx(5.04e6, rel=0.01)
    # High-gain gain-bandwidth product approaches kappa.
    assert result.gain_bandwidth_product_hz == pytest.approx(kappa, rel=0.05)


def test_conversion_fixed_pump_bandwidth_anchor() -> None:
    # Fixed difference-frequency pump: output detuning moves with input
    # (delta_b = delta_a). Matched C=1, kappa=10 MHz: eta(delta) half-max at
    # delta = kappa/sqrt(2), so FWHM = sqrt(2)*kappa = 14.14 MHz.
    matched = conversion_efficiency(g_hz=5e6, kappa_a_hz=10e6, kappa_b_hz=10e6)
    assert matched.bandwidth_3db_hz == pytest.approx(
        math.sqrt(2.0) * 10e6, rel=1e-9
    )
    assert matched.bandwidth_3db_hz is not None
    edge = matched.bandwidth_3db_hz / 2.0
    at_edge = conversion_efficiency(
        g_hz=5e6,
        kappa_a_hz=10e6,
        kappa_b_hz=10e6,
        detuning_a_hz=edge,
        detuning_b_hz=edge,
    )
    assert at_edge.eta == pytest.approx(0.5, rel=1e-9)


def test_jpa_above_threshold_is_invalid_not_extrapolated() -> None:
    for rho in (1.0, 1.2):
        result = jpa_gain(f_signal_hz=6e9, kappa_ext_hz=50e6, rho=rho)
        assert not result.valid
        assert result.gain_linear is None
        assert any("threshold" in w for w in result.warnings)


def test_jpa_internal_loss_exceeds_quantum_limit() -> None:
    lossy = jpa_gain(
        f_signal_hz=6e9, kappa_ext_hz=45e6, kappa_int_hz=5e6, rho=0.9
    )
    assert lossy.gain_linear is not None and lossy.n_add_photons is not None
    caves = 0.5 * (1.0 - 1.0 / lossy.gain_linear)
    assert lossy.n_add_photons > caves
    assert any("quantum limit" in w for w in lossy.warnings)
    lossless = jpa_gain(f_signal_hz=6e9, kappa_ext_hz=50e6, rho=0.9)
    assert lossless.n_add_photons == pytest.approx(
        0.5 * (1.0 - 1.0 / lossless.gain_linear)  # type: ignore[operator]
    )


def test_jpa_input_validation() -> None:
    with pytest.raises(ValueError, match="exactly one"):
        jpa_gain(f_signal_hz=6e9, kappa_ext_hz=50e6)
    with pytest.raises(ValueError, match="exactly one"):
        jpa_gain(f_signal_hz=6e9, kappa_ext_hz=50e6, rho=0.5, g_p_hz=1e6)
    with pytest.raises(ValueError, match="positive"):
        jpa_gain(f_signal_hz=6e9, kappa_ext_hz=0.0, rho=0.5)


def test_conversion_efficiency_anchors() -> None:
    # C = 4g^2/(ka kb) = 1 -> eta = 1; C = 9 -> eta = 36/100 = 0.36.
    matched = conversion_efficiency(g_hz=5e6, kappa_a_hz=10e6, kappa_b_hz=10e6)
    assert matched.cooperativity == pytest.approx(1.0)
    assert matched.eta == pytest.approx(1.0)
    assert matched.n_add_photons == pytest.approx(0.0)
    assert not matched.warnings
    over = conversion_efficiency(g_hz=15e6, kappa_a_hz=10e6, kappa_b_hz=10e6)
    assert over.cooperativity == pytest.approx(9.0)
    assert over.eta == pytest.approx(0.36)
    assert any("impedance matching" in w for w in over.warnings)


def test_conversion_detuning_and_extraction_reduce_eta() -> None:
    detuned = conversion_efficiency(
        g_hz=5e6, kappa_a_hz=10e6, kappa_b_hz=10e6, detuning_a_hz=10e6
    )
    assert detuned.eta < detuned.eta_on_resonance == pytest.approx(1.0)
    lossy = conversion_efficiency(
        g_hz=5e6, kappa_a_hz=10e6, kappa_b_hz=10e6, extraction_a=0.5
    )
    assert lossy.eta == pytest.approx(0.5)
    assert lossy.warnings
    with pytest.raises(ValueError, match="extraction_a"):
        conversion_efficiency(
            g_hz=5e6, kappa_a_hz=10e6, kappa_b_hz=10e6, extraction_a=1.5
        )


def test_squid_symmetric_half_flux_vanishes_and_gates() -> None:
    half = squid_flux_modulation(ic_total_a=30e-9, ec_hz=250e6, flux_ratio=0.5)
    assert half.ic_a == pytest.approx(0.0, abs=1e-18)
    assert not half.valid
    assert half.f01_hz is None
    assert half.df01_dflux_ratio_hz is None
    assert half.warnings


def test_squid_zero_flux_and_asymmetry_floor() -> None:
    zero = squid_flux_modulation(ic_total_a=30e-9, ec_hz=250e6, flux_ratio=0.0)
    assert zero.ic_a == pytest.approx(30e-9)
    assert zero.valid and zero.f01_hz is not None
    # f01 ~= sqrt(8 EJ EC) - EC with EJ/h from Ic.
    ej = flux_quantum_wb() * 30e-9 / (2.0 * math.pi) / 6.62607015e-34
    assert zero.f01_hz == pytest.approx(math.sqrt(8.0 * ej * 250e6) - 250e6)
    assert zero.df01_dflux_ratio_hz == pytest.approx(0.0, abs=1.0)  # sweet spot
    asym = squid_flux_modulation(
        ic_total_a=30e-9, ec_hz=250e6, flux_ratio=0.5, asymmetry=0.2
    )
    assert asym.ic_a == pytest.approx(0.2 * 30e-9)
    assert asym.ic_min_a == pytest.approx(0.2 * 30e-9)
    assert asym.valid and asym.f01_hz is not None
    with pytest.raises(ValueError, match="asymmetry"):
        squid_flux_modulation(ic_total_a=30e-9, ec_hz=250e6, asymmetry=1.0)


def test_squid_derivative_matches_finite_difference() -> None:
    x, h = 0.25, 1e-6
    centre = squid_flux_modulation(ic_total_a=30e-9, ec_hz=250e6, flux_ratio=x)
    plus = squid_flux_modulation(ic_total_a=30e-9, ec_hz=250e6, flux_ratio=x + h)
    minus = squid_flux_modulation(ic_total_a=30e-9, ec_hz=250e6, flux_ratio=x - h)
    assert centre.df01_dflux_ratio_hz is not None
    assert plus.f01_hz is not None and minus.f01_hz is not None
    numeric = (plus.f01_hz - minus.f01_hz) / (2.0 * h)
    assert centre.df01_dflux_ratio_hz == pytest.approx(numeric, rel=1e-6)
    assert centre.df01_dflux_ratio_hz < 0.0  # f01 falls away from sweet spot


def test_squeezing_anchor_and_caves_bound() -> None:
    result = squeezing_noise_budget(r=0.5, gain_linear=100.0, f_hz=6e9)
    # 20 * 0.5 * log10(e) = 4.3429... dB; variance e^{-1}/2.
    assert result.squeezing_db == pytest.approx(4.342944819032518)
    assert result.variance_squeezed == pytest.approx(math.exp(-1.0) / 2.0)
    assert result.caves_n_add_min == pytest.approx(0.495)
    large_gain = squeezing_noise_budget(r=0.0, gain_linear=1e9)
    assert large_gain.caves_n_add_min == pytest.approx(0.5, abs=1e-8)
    assert result.noise_temperature_k is not None
    assert result.noise_temperature_basis == "caves_bound"


def test_squeezing_below_caves_claim_is_invalid() -> None:
    claim = squeezing_noise_budget(r=0.5, gain_linear=100.0, claimed_n_add=0.1)
    assert not claim.valid
    assert any("Caves bound" in w for w in claim.warnings)
    ok = squeezing_noise_budget(r=0.5, gain_linear=100.0, claimed_n_add=0.5)
    assert ok.valid
    via_db = squeezing_noise_budget(squeezing_db=4.342944819032518)
    assert via_db.r == pytest.approx(0.5)


def test_results_serialise_evidence_style() -> None:
    payload = jpa_gain(f_signal_hz=6e9, kappa_ext_hz=50e6, rho=0.9).to_dict()
    assert payload["schema"] == "textlayout.theory.jpa-gain.v1"
    assert payload["valid"] is True
    assert payload["values"]["gain_db"] == pytest.approx(19.578, abs=1e-3)
    assert payload["assumptions"] and payload["references"]
    json.dumps(payload)  # must be JSON-serializable


def test_cli_theory_subcommands_json_and_exit_codes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert (
        main(
            [
                "theory", "jpa", "--f-ghz", "6", "--kappa-ext-mhz", "50",
                "--rho", "0.9", "--json",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["calculator"] == "jpa-gain"
    assert payload["values"]["gain_db"] == pytest.approx(19.578, abs=1e-3)

    assert (
        main(
            [
                "theory", "convert", "--g-mhz", "5", "--kappa-a-mhz", "10",
                "--kappa-b-mhz", "10", "--json",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["values"]["eta"] == pytest.approx(1.0)

    assert (
        main(
            [
                "theory", "squid", "--ic-ua", "0.03", "--ec-mhz", "250",
                "--flux-ratio", "0.5", "--json",
            ]
        )
        == 1  # invalid model domain, still printed
    )
    assert json.loads(capsys.readouterr().out)["valid"] is False

    assert (
        main(
            [
                "theory", "squeeze", "--r", "0.5", "--gain-db", "20",
                "--claimed-n-add", "0.1", "--json",
            ]
        )
        == 1  # below Caves bound
    )
    capsys.readouterr()

    assert (
        main(
            [
                "theory", "jpa", "--f-ghz", "6", "--kappa-ext-mhz", "-50",
                "--rho", "0.9", "--json",
            ]
        )
        == 2  # invalid input
    )
    assert "error" in capsys.readouterr().err



# --------------------------------------------------------------------------
# Phase B: low-T CPW / materials calculators (chapters 16-17)
# --------------------------------------------------------------------------

MU0 = 1.25663706127e-6


def test_kinetic_sheet_anchors_al_and_nb() -> None:
    from textlayout.quantum.theory import kinetic_inductance

    # Al: lambda=50 nm, t=100 nm. Thin approx mu0*lambda^2/t = 0.0314 pH/sq;
    # general mu0*lambda*coth(t/lambda) = mu0*50nm*coth(2) = 0.0652 pH/sq.
    al = kinetic_inductance(lambda_m=50e-9, thickness_m=100e-9)
    assert al.lk_sheet_thin_approx_ph_per_sq == pytest.approx(0.0314, rel=1e-3)
    assert al.lk_sheet_thin_approx_h_per_sq == pytest.approx(
        MU0 * (50e-9) ** 2 / 100e-9, rel=1e-12
    )
    assert al.lk_sheet_ph_per_sq == pytest.approx(
        MU0 * 50e-9 / math.tanh(2.0) * 1e12, rel=1e-12
    )
    assert al.lk_sheet_ph_per_sq == pytest.approx(0.0652, rel=1e-3)
    assert al.alpha_k is None and al.warnings  # no width / geometry given

    # Nb: lambda=90 nm, t=100 nm -> thin 0.102 pH/sq, general 0.141 pH/sq.
    nb = kinetic_inductance(lambda_m=90e-9, thickness_m=100e-9)
    assert nb.lk_sheet_thin_approx_ph_per_sq == pytest.approx(0.1018, rel=1e-3)
    assert nb.lk_sheet_ph_per_sq == pytest.approx(0.1406, rel=1e-3)

    # Thin and thick limits of the general form.
    thin = kinetic_inductance(lambda_m=300e-9, thickness_m=10e-9)
    assert thin.lk_sheet_h_per_sq == pytest.approx(
        thin.lk_sheet_thin_approx_h_per_sq, rel=2e-3
    )
    thick = kinetic_inductance(lambda_m=50e-9, thickness_m=2e-6)
    assert thick.lk_sheet_h_per_sq == pytest.approx(MU0 * 50e-9, rel=1e-9)


def test_kinetic_alpha_k_cpw_example_and_corrections() -> None:
    from textlayout.quantum.theory import kinetic_inductance

    # Al CPW: w=10 um, Z0=50 ohm, epsilon_eff=6.5 -> L_geo'=Z0/vp.
    result = kinetic_inductance(
        lambda_m=50e-9,
        thickness_m=100e-9,
        width_m=10e-6,
        z0_ohm=50.0,
        epsilon_eff=6.5,
        f_geometric_hz=6e9,
    )
    vp = 299792458.0 / math.sqrt(6.5)
    l_geo = 50.0 / vp
    lk_per_m = result.lk_sheet_h_per_sq / 10e-6
    assert result.geometric_inductance_per_m == pytest.approx(l_geo)
    assert result.alpha_k == pytest.approx(lk_per_m / (l_geo + lk_per_m))
    assert result.alpha_k == pytest.approx(0.0151, rel=1e-3)
    assert result.alpha_k is not None
    assert result.z0_corrected_ohm == pytest.approx(
        50.0 / math.sqrt(1.0 - result.alpha_k)
    )
    assert result.phase_velocity_corrected_m_per_s == pytest.approx(
        vp * math.sqrt(1.0 - result.alpha_k)
    )
    assert result.f_corrected_hz == pytest.approx(
        6e9 * math.sqrt(1.0 - result.alpha_k)
    )
    assert result.fractional_frequency_shift == pytest.approx(
        math.sqrt(1.0 - result.alpha_k) - 1.0
    )
    assert result.fractional_frequency_shift == pytest.approx(
        -result.alpha_k / 2.0, rel=0.01
    )
    # Equivalent input subsets agree.
    via_l = kinetic_inductance(
        lambda_m=50e-9,
        thickness_m=100e-9,
        width_m=10e-6,
        geometric_inductance_per_m=l_geo,
        capacitance_per_m=1.0 / (50.0 * vp),
    )
    assert via_l.alpha_k == pytest.approx(result.alpha_k)
    assert via_l.z0_corrected_ohm == pytest.approx(result.z0_corrected_ohm)
    # Crowding factor scales Lk' (and hence alpha_k) as documented.
    crowded = kinetic_inductance(
        lambda_m=50e-9,
        thickness_m=100e-9,
        width_m=10e-6,
        crowding_factor=1.3,
        z0_ohm=50.0,
        epsilon_eff=6.5,
    )
    assert crowded.lk_per_m == pytest.approx(1.3 * lk_per_m)
    assert crowded.alpha_k is not None and crowded.alpha_k > result.alpha_k
    # Frequency correction needs only alpha_k, not C'/Z0/vp.
    l_only = kinetic_inductance(
        lambda_m=50e-9, thickness_m=100e-9, width_m=10e-6,
        geometric_inductance_per_m=4e-7, f_geometric_hz=6e9,
    )
    assert l_only.alpha_k == pytest.approx(0.01603, rel=1e-3)
    assert l_only.z0_corrected_ohm is None
    assert l_only.f_corrected_hz == pytest.approx(5.9517e9, rel=1e-3)
    assert l_only.fractional_frequency_shift is not None
    with pytest.raises(ValueError, match="inconsistent"):
        kinetic_inductance(
            lambda_m=50e-9, thickness_m=100e-9, z0_ohm=50.0,
            epsilon_eff=6.5, geometric_inductance_per_m=1e-6,
            capacitance_per_m=1e-10,
        )
    with pytest.raises(ValueError, match="positive"):
        kinetic_inductance(lambda_m=0.0, thickness_m=100e-9)


def test_bessel_k0_anchors() -> None:
    from textlayout.quantum.theory import _bessel_k0

    assert _bessel_k0(0.5) == pytest.approx(0.924419071227665, rel=1e-12)
    assert _bessel_k0(1.0) == pytest.approx(0.421024438240708, rel=1e-12)
    assert _bessel_k0(2.0) == pytest.approx(0.113893872749533, rel=1e-12)
    assert _bessel_k0(10.0) == pytest.approx(1.77800623161677e-5, rel=1e-5)


def test_mattis_bardeen_anchors_and_temperature_ratio() -> None:
    from textlayout.quantum.theory import mattis_bardeen

    def nb(temperature_k: float, f_hz: float = 6e9):  # type: ignore[no-untyped-def]
        return mattis_bardeen(
            f_hz=f_hz, temperature_k=temperature_k, tc_k=9.25,
            lambda0_m=90e-9, resistivity_ohm_m=1e-7,
        )

    result = nb(1.0)
    assert result.valid and not result.warnings
    # Delta = 1.76 k_B Tc -> Delta/k_B = 16.28 K, Delta = 1403 ueV.
    assert result.delta_over_kb_k == pytest.approx(1.76 * 9.25)
    assert result.delta_uev == pytest.approx(1403.0, rel=1e-3)
    assert result.delta_source == "bcs_1.76kTc"
    # Xs = omega mu0 lambda(T), two-fluid lambda(T).
    lambda_t = 90e-9 / math.sqrt(1.0 - (1.0 / 9.25) ** 4)
    assert result.lambda_t_m == pytest.approx(lambda_t)
    assert result.xs_ohm == pytest.approx(2 * math.pi * 6e9 * MU0 * lambda_t)
    assert result.rs_ohm is not None and result.rs_ohm > 0.0
    assert result.rs_log10_ohm == pytest.approx(math.log10(result.rs_ohm))

    # Exponential T dependence: Rs(2K)/Rs(1K) is dominated by
    # exp(-Delta/k_B * (1/2 - 1/1)) = exp(8.14) ~ 3.4e3, with the
    # sinh*K0 prefactor reducing it; measured ratio ~2.3e3.
    ratio = nb(2.0).rs_ohm / result.rs_ohm  # type: ignore[operator]
    assert 1e3 < ratio < 4e3
    assert math.log(ratio) == pytest.approx(16.28 / 2.0, rel=0.1)

    # Low-frequency limit hbar*omega << k_B*T recovers the logarithmic
    # form Rs = (1/2) mu0^2 omega^2 lambda^3 sigma_n (Delta/kT)
    # exp(-Delta/kT) * 2 ln(C1 kT/(hbar omega)), C1 = 4/exp(gamma).
    low_f = nb(1.0, f_hz=10e6)
    hbar_omega = 6.62607015e-34 * 10e6
    k_t = 1.380649e-23 * 1.0
    delta_j = 1.76 * 1.380649e-23 * 9.25
    c1 = 4.0 / math.exp(0.5772156649015329)
    expected = (
        0.5 * MU0**2 * (2 * math.pi * 10e6) ** 2 * lambda_t**3 * 1e7
        * (delta_j / k_t) * math.exp(-delta_j / k_t)
        * 2.0 * math.log(c1 * k_t / hbar_omega)
    )
    assert low_f.rs_ohm == pytest.approx(expected, rel=0.01)


def test_mattis_bardeen_gates() -> None:
    from textlayout.quantum.theory import mattis_bardeen

    base = dict(tc_k=9.25, lambda0_m=90e-9, sigma_n_s_per_m=1e7)
    above_tc = mattis_bardeen(f_hz=6e9, temperature_k=9.25, **base)
    assert not above_tc.valid
    assert above_tc.rs_ohm is None and above_tc.xs_ohm is None
    # hf >= 2 Delta: Al-like gap 180 ueV -> 2Delta/h = 87 GHz.
    pair_breaking = mattis_bardeen(
        f_hz=100e9, temperature_k=0.02, tc_k=1.2, lambda0_m=50e-9,
        sigma_n_s_per_m=1e7, delta_uev=180.0,
    )
    assert not pair_breaking.valid
    assert pair_breaking.rs_ohm is None
    assert pair_breaking.xs_ohm is not None  # Xs retained, Rs withheld
    assert pair_breaking.delta_source == "input"
    # T/Tc > 0.5 warning, still valid.
    warm = mattis_bardeen(f_hz=6e9, temperature_k=6.0, **base)
    assert warm.valid
    assert any("T/Tc" in w for w in warm.warnings)
    with pytest.raises(ValueError, match="exactly one"):
        mattis_bardeen(f_hz=6e9, temperature_k=1.0, tc_k=9.25, lambda0_m=90e-9)


def test_tls_loss_budget_anchor_shares_and_ranges() -> None:
    from textlayout.quantum.theory import TlsChannel, tls_loss_budget

    # Anchor: p=1e-3, tan_delta=1e-3 -> 1/Q=1e-6, Q=1e6.
    anchor = tls_loss_budget(
        [TlsChannel("bulk", 1e-3, 1e-3)], f_hz=5e9
    )
    assert anchor.inv_q_tls == pytest.approx(1e-6)
    assert anchor.q_tls == pytest.approx(1e6)
    assert anchor.t1_limit_s == pytest.approx(1e6 / (2 * math.pi * 5e9))
    assert anchor.dominant_channel == "bulk"
    assert anchor.channels[0].share == pytest.approx(1.0)

    budget = tls_loss_budget(
        [
            {"name": "substrate", "participation": 0.9, "tan_delta": 1e-7},
            TlsChannel("interfaces", 2e-3, 1e-3, 5e-4, 2e-3),
            TlsChannel("metal-air", 1e-3, 1e-3),
        ],
        f_hz=5e9,
    )
    inv_q = 0.9e-7 + 2e-6 + 1e-6
    assert budget.inv_q_tls == pytest.approx(inv_q)
    assert budget.q_tls == pytest.approx(1.0 / inv_q)
    shares = {c.name: c.share for c in budget.channels}
    assert shares["interfaces"] == pytest.approx(2e-6 / inv_q)
    assert sum(shares.values()) == pytest.approx(1.0)
    assert budget.dominant_channel == "interfaces"
    # Range propagation: low/high only on the interfaces channel.
    assert budget.inv_q_min == pytest.approx(0.9e-7 + 1e-6 + 1e-6)
    assert budget.inv_q_max == pytest.approx(0.9e-7 + 4e-6 + 1e-6)
    assert budget.q_tls_min == pytest.approx(1.0 / budget.inv_q_max)
    assert budget.q_tls_max == pytest.approx(1.0 / budget.inv_q_min)
    assert budget.q_tls_min < budget.q_tls < budget.q_tls_max  # type: ignore[operator]
    assert budget.t1_limit_min_s < budget.t1_limit_s < budget.t1_limit_max_s  # type: ignore[operator]
    json.dumps(budget.to_dict())

    zero = tls_loss_budget([TlsChannel("none", 0.0, 1e-3)], f_hz=5e9)
    assert zero.q_tls is None and zero.t1_limit_s is None and zero.warnings
    with pytest.raises(ValueError, match="participation"):
        tls_loss_budget([TlsChannel("bad", 1.5, 1e-3)])
    with pytest.raises(ValueError, match="at least one"):
        tls_loss_budget([])


def _worked_loss_channels() -> list:
    """Ch. 21 §5 worked example: 8 channels, ranges with provenance.

    TLS inputs are the ch. 17 §3 illustrative picks widened to ranges;
    rate channels are assumed literature scales. Every number here is a
    conditional-budget input, not a device measurement.
    """
    from textlayout.quantum.theory import LossChannel

    return [
        LossChannel("MS", "tls", 2e-4, 3e-4, 5e-4, 5e-4, 1e-3, 2e-3,
                    provenance="ch. 17 §3 pick, widened", status="assumed",
                    measurement="trench-depth series + FEM"),
        LossChannel("MA", "tls", 1e-4, 2e-4, 4e-4, 1e-3, 2e-3, 4e-3,
                    provenance="ch. 17 §3 pick, widened", status="assumed",
                    measurement="trench-depth series + FEM"),
        LossChannel("SA", "tls", 3e-4, 5e-4, 8e-4, 2e-4, 5e-4, 1e-3,
                    provenance="ch. 17 §3 pick, widened", status="assumed",
                    measurement="trench-depth series + FEM"),
        LossChannel("substrate-bulk", "tls", 0.85, 0.9, 0.95,
                    5e-8, 1e-7, 2e-7,
                    provenance="ch. 17 §3; McRae 2020", status="assumed",
                    measurement="tripole stripline separation"),
        LossChannel("junction", "rate", inv_q_low=1e-7,
                    inv_q_nominal=3e-7, inv_q_high=1e-6,
                    provenance="Bland 2025", status="assumed",
                    measurement="junction-area scaling series"),
        LossChannel("quasiparticle", "rate", inv_q_low=1e-7,
                    inv_q_nominal=1e-6, inv_q_high=1e-5,
                    provenance="Catelani scaling, x_qp 1e-8..1e-6",
                    status="unmeasured",
                    measurement="T1 vs temperature / IR shielding"),
        LossChannel("package-radiation", "rate", inv_q_low=1e-8,
                    inv_q_nominal=1e-7, inv_q_high=1e-6,
                    provenance="Ganjam 2024 tripole scale",
                    status="assumed",
                    measurement="package-mode spectroscopy"),
        LossChannel("vortex", "rate", inv_q_low=0.0,
                    inv_q_nominal=1e-8, inv_q_high=1e-7,
                    provenance="shielded B_cool <= 1 uT",
                    status="assumed",
                    measurement="field-cool B_cool series"),
    ]


def test_loss_budget_ch17_anchor_and_trenching() -> None:
    """Ch. 17 §3 anchor as point ranges: Q ~ 9.6e5, T1 ~ 31 us at 5 GHz."""
    from textlayout.quantum.theory import LossChannel, loss_budget

    anchor = loss_budget(
        [
            LossChannel("MA", "tls", 2e-4, 2e-4, 2e-4, 2e-3, 2e-3, 2e-3,
                        provenance="ch. 17 §3", status="measured",
                        measurement="n/a"),
            LossChannel("MS", "tls", 3e-4, 3e-4, 3e-4, 1e-3, 1e-3, 1e-3,
                        provenance="ch. 17 §3", status="measured",
                        measurement="n/a"),
            LossChannel("SA", "tls", 5e-4, 5e-4, 5e-4, 5e-4, 5e-4, 5e-4,
                        provenance="ch. 17 §3", status="measured",
                        measurement="n/a"),
            LossChannel("bulk", "tls", 0.9, 0.9, 0.9, 1e-7, 1e-7, 1e-7,
                        provenance="ch. 17 §3", status="measured",
                        measurement="n/a"),
        ],
        f_hz=5e9,
    )
    assert anchor.valid
    assert anchor.inv_q_nominal == pytest.approx(1.04e-6)
    assert anchor.q_nominal == pytest.approx(9.615e5, rel=1e-3)
    assert anchor.t1_nominal_s == pytest.approx(30.6e-6, rel=1e-2)
    shares = {c.name: c.share_nominal for c in anchor.channels}
    assert shares["MA"] == pytest.approx(0.385, abs=1e-3)
    assert shares["MS"] == pytest.approx(0.288, abs=1e-3)
    assert shares["SA"] == pytest.approx(0.240, abs=1e-3)
    assert shares["bulk"] == pytest.approx(0.087, abs=1e-3)
    assert anchor.dominant_channel == "MA"
    # Point ranges collapse the interval and the Monte Carlo.
    assert anchor.inv_q_min == pytest.approx(anchor.inv_q_nominal)
    assert anchor.inv_q_max == pytest.approx(anchor.inv_q_nominal)
    assert anchor.q_mc_median == pytest.approx(anchor.q_nominal, rel=1e-9)

    trenched = loss_budget(
        [
            LossChannel("MA", "tls", 4e-5, 4e-5, 4e-5, 2e-3, 2e-3, 2e-3,
                        provenance="ch. 17 §3, trench p/5",
                        status="measured", measurement="n/a"),
            LossChannel("MS", "tls", 6e-5, 6e-5, 6e-5, 1e-3, 1e-3, 1e-3,
                        provenance="ch. 17 §3, trench p/5",
                        status="measured", measurement="n/a"),
            LossChannel("SA", "tls", 1e-4, 1e-4, 1e-4, 5e-4, 5e-4, 5e-4,
                        provenance="ch. 17 §3, trench p/5",
                        status="measured", measurement="n/a"),
            LossChannel("bulk", "tls", 0.9, 0.9, 0.9, 1e-7, 1e-7, 1e-7,
                        provenance="ch. 17 §3", status="measured",
                        measurement="n/a"),
        ],
        f_hz=5e9,
    )
    assert trenched.q_nominal == pytest.approx(3.571e6, rel=1e-3)
    bulk = next(c for c in trenched.channels if c.name == "bulk")
    assert bulk.share_nominal == pytest.approx(0.321, abs=1e-3)


def test_loss_budget_ch09_interface_example() -> None:
    """Ch. 09 §2: interface p 2e-3 -> Q 5e5 (16 us); trench to 2e-4 -> 5e6."""
    from textlayout.quantum.theory import LossChannel, loss_budget

    for p, q_expect, t1_us in ((2e-3, 5e5, 15.9), (2e-4, 5e6, 159.2)):
        result = loss_budget(
            [LossChannel("interface", "tls", p, p, p, 1e-3, 1e-3, 1e-3,
                         provenance="ch. 09 §2", status="measured",
                         measurement="n/a")],
            f_hz=5e9,
        )
        assert result.q_nominal == pytest.approx(q_expect, rel=1e-3)
        assert result.t1_nominal_s is not None
        assert result.t1_nominal_s * 1e6 == pytest.approx(t1_us, rel=1e-2)


def test_loss_budget_monte_carlo_worked_example() -> None:
    """Ch. 21 §5: interval + seeded Monte Carlo, dominant channel, flags."""
    from textlayout.quantum.theory import loss_budget

    result = loss_budget(_worked_loss_channels(), f_hz=5e9)
    assert result.valid
    assert result.inv_q_nominal == pytest.approx(2.45e-6)
    assert result.inv_q_min == pytest.approx(5.125e-7)
    assert result.inv_q_max == pytest.approx(1.569e-5)
    assert result.q_nominal == pytest.approx(4.082e5, rel=1e-3)
    assert result.q_min == pytest.approx(6.373e4, rel=1e-3)
    assert result.q_max == pytest.approx(1.951e6, rel=1e-3)
    assert result.t1_nominal_s == pytest.approx(12.99e-6, rel=1e-2)
    assert result.t1_min_s == pytest.approx(2.03e-6, rel=1e-2)
    assert result.t1_max_s == pytest.approx(62.11e-6, rel=1e-2)
    # Seeded Monte Carlo: reproducible and inside the interval.
    assert result.q_mc_median == pytest.approx(3.153e5, rel=0.02)
    assert result.q_mc_p16 == pytest.approx(1.484e5, rel=0.02)
    assert result.q_mc_p84 == pytest.approx(5.022e5, rel=0.02)
    assert result.q_min <= result.q_mc_p16 <= result.q_mc_median  # type: ignore[operator]
    assert result.q_mc_median <= result.q_mc_p84 <= result.q_max  # type: ignore[operator]
    assert result.t1_mc_median_s == pytest.approx(10.04e-6, rel=0.02)
    assert result.dominant_channel == "quasiparticle"
    assert result.dominant_channel_mc == "quasiparticle"
    assert result.unmeasured_channels == ("quasiparticle",)
    assert len(result.assumed_channels) == 7
    assert len(result.unmeasurable_without_lab) == 8
    assert any(
        "quasiparticle: T1 vs temperature" in item
        for item in result.unmeasurable_without_lab
    )
    median_shares = [
        c.share_median for c in result.channels if c.share_median is not None
    ]
    # Medians of per-draw shares need not sum to 1 (each channel's
    # median is taken over different draws); each is a share in [0, 1]
    # and the largest belongs to the Monte Carlo dominant channel.
    assert all(0.0 <= s <= 1.0 for s in median_shares)
    assert max(median_shares) == pytest.approx(
        next(
            c.share_median
            for c in result.channels
            if c.name == result.dominant_channel_mc
        )
    )
    # Same seed -> identical result; JSON-serializable evidence dict.
    again = loss_budget(_worked_loss_channels(), f_hz=5e9)
    assert again.to_dict() == result.to_dict()
    json.dumps(result.to_dict())


def test_loss_budget_unbounded_channel_is_invalid() -> None:
    """An unbounded loss above means no Q floor: valid=False, exit 1."""
    from textlayout.quantum.theory import LossChannel, loss_budget

    result = loss_budget(
        [LossChannel("quasiparticle", "rate", inv_q_low=1e-7,
                     inv_q_nominal=1e-6, inv_q_high=math.inf,
                     provenance="none", status="unmeasured",
                     measurement="T1 vs temperature")],
        f_hz=5e9,
    )
    assert not result.valid
    assert result.q_min is None
    assert result.inv_q_max is None
    assert result.q_mc_median is None
    assert result.n_samples == 0
    assert any("no Q floor" in w for w in result.warnings)
    assert result.channels[0].bounded is False
    assert result.channels[0].inv_q_high is None


def test_loss_budget_input_errors() -> None:
    from textlayout.quantum.theory import LossChannel, loss_budget

    with pytest.raises(ValueError, match="not ordered"):
        loss_budget([LossChannel("x", "tls", 5e-4, 3e-4, 2e-4,
                                 1e-3, 1e-3, 1e-3)])
    with pytest.raises(ValueError, match="non-negative"):
        loss_budget([LossChannel("x", "rate", inv_q_low=-1e-7,
                                 inv_q_nominal=1e-6, inv_q_high=1e-5)])
    with pytest.raises(ValueError, match="unknown kind"):
        loss_budget([LossChannel("x", "other")])
    with pytest.raises(ValueError, match="unknown status"):
        loss_budget([LossChannel("x", "rate", inv_q_low=1e-7,
                                 inv_q_nominal=1e-6, inv_q_high=1e-5,
                                 status="maybe")])
    with pytest.raises(ValueError, match="duplicate"):
        loss_budget([
            LossChannel("x", "rate", inv_q_low=1e-7, inv_q_nominal=1e-6,
                        inv_q_high=1e-5),
            LossChannel("x", "rate", inv_q_low=1e-7, inv_q_nominal=1e-6,
                        inv_q_high=1e-5),
        ])
    with pytest.raises(ValueError, match="at least one"):
        loss_budget([])
    with pytest.raises(ValueError, match="n_samples"):
        loss_budget(_worked_loss_channels(), n_samples=50)
    # Malformed channel records (e.g. from a channels file) are input
    # errors, not tracebacks: missing name, non-object entry, non-number.
    with pytest.raises(ValueError, match="missing 'name'"):
        loss_budget([{"kind": "rate", "inv_q_low": 1e-7,
                      "inv_q_nominal": 1e-6, "inv_q_high": 1e-5}])
    with pytest.raises(ValueError, match="must be an object"):
        loss_budget([None])  # type: ignore[list-item]
    with pytest.raises(ValueError, match="must be a number"):
        loss_budget([{"name": "x", "kind": "rate", "inv_q_low": "1e-7",
                      "inv_q_nominal": 1e-6, "inv_q_high": 1e-5}])


def test_cli_theory_loss_budget_subcommand(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    channels_file = tmp_path / "channels.json"
    channels_file.write_text(json.dumps({
        "f_ghz": 5,
        "channels": [
            {"name": "MS", "kind": "tls", "p_low": 2e-4,
             "p_nominal": 3e-4, "p_high": 5e-4, "tan_delta_low": 5e-4,
             "tan_delta_nominal": 1e-3, "tan_delta_high": 2e-3,
             "provenance": "ch. 17", "status": "assumed",
             "measurement": "trench series"},
            {"name": "quasiparticle", "kind": "rate", "inv_q_low": 1e-7,
             "inv_q_nominal": 1e-6, "inv_q_high": 1e-5,
             "provenance": "Catelani", "status": "unmeasured",
             "measurement": "T1 vs temperature"},
        ],
    }), encoding="utf-8")
    assert main([
        "theory", "loss-budget", "--channels-file", str(channels_file),
        "--json",
    ]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["calculator"] == "loss-budget"
    assert payload["valid"] is True
    assert payload["values"]["q_nominal"] == pytest.approx(
        1.0 / (3e-7 + 1e-6), rel=1e-9
    )
    assert payload["values"]["unmeasured_channels"] == ["quasiparticle"]

    # --channel specs, including an unbounded high -> exit 1.
    assert main([
        "theory", "loss-budget",
        "--channel", "bulk:tls:0.9,0.9,0.9:1e-7,1e-7,1e-7:measured:ch.17",
        "--f-ghz", "5", "--json",
    ]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["values"]["q_nominal"] == pytest.approx(1.0 / 0.9e-7)

    assert main([
        "theory", "loss-budget",
        "--channel", "qp:rate:1e-7,1e-6,inf:unmeasured:Catelani",
        "--f-ghz", "5", "--json",
    ]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["valid"] is False
    assert payload["values"]["q_min"] is None

    # Bad specs -> exit 2.
    assert main([
        "theory", "loss-budget", "--channel", "not-a-channel", "--json",
    ]) == 2
    assert "error" in capsys.readouterr().err
    assert main(["theory", "loss-budget", "--json"]) == 2
    assert "error" in capsys.readouterr().err

    # Malformed channels-file records -> exit 2, no traceback.
    for bad_channels in (
        [{"kind": "rate", "inv_q_low": 1e-7, "inv_q_nominal": 1e-6,
          "inv_q_high": 1e-5}],
        [None],
        [{"name": "x", "kind": "rate", "inv_q_low": "1e-7",
          "inv_q_nominal": 1e-6, "inv_q_high": 1e-5}],
    ):
        bad_file = tmp_path / "bad-channels.json"
        bad_file.write_text(json.dumps({"channels": bad_channels}),
                            encoding="utf-8")
        assert main([
            "theory", "loss-budget", "--channels-file", str(bad_file),
            "--json",
        ]) == 2
        assert "error" in capsys.readouterr().err


def test_materials_table_lookup() -> None:
    from textlayout.quantum.theory import available_materials, material_properties

    assert available_materials() == ("Al", "Nb", "Ta", "TiN", "NbTiN")
    ta = material_properties("Ta")
    assert ta.valid and ta.name == "Ta"
    assert ta.tc_k == pytest.approx(4.48)
    # BCS estimate 1.76 k_B Tc = 679 ueV, distinct from literature range.
    assert ta.delta_bcs_uev == pytest.approx(679.0, rel=1e-3)
    assert ta.delta_literature_range_uev == (650.0, 760.0)
    assert ta.provenance and ta.warnings
    # Lk range derived from lambda range at the reference thickness.
    lo, hi = ta.lambda_eff_range_m
    t_ref = ta.lk_reference_thickness_m
    assert ta.lk_sheet_range_h_per_sq[0] == pytest.approx(
        MU0 * lo / math.tanh(t_ref / lo)
    )
    assert ta.lk_sheet_range_ph_per_sq[1] > ta.lk_sheet_range_ph_per_sq[0] > 0
    # Aliases / case-insensitivity, and every entry is self-consistent.
    assert material_properties("aluminium").name == "Al"
    assert material_properties("titanium nitride").name == "TiN"
    for name in available_materials():
        entry = material_properties(name.lower())
        assert entry.tc_range_k[0] <= entry.tc_k <= entry.tc_range_k[1]
        assert entry.delta_bcs_uev == pytest.approx(
            1.76 * 1.380649e-23 * entry.tc_k / 1.602176634e-19 * 1e6
        )
        json.dumps(entry.to_dict())
    with pytest.raises(ValueError, match="unknown material"):
        material_properties("Unobtainium")


def test_cli_theory_cpw_materials_subcommands(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main([
        "theory", "kinetic", "--lambda-nm", "50", "--thickness-nm", "100",
        "--width-um", "10", "--z0-ohm", "50", "--epsilon-eff", "6.5",
        "--f-geo-ghz", "6", "--json",
    ]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["calculator"] == "kinetic-inductance"
    assert payload["values"]["lk_sheet_thin_approx_ph_per_sq"] == pytest.approx(
        0.0314, rel=1e-3
    )
    assert payload["values"]["alpha_k"] == pytest.approx(0.0151, rel=1e-3)

    assert main([
        "theory", "mattis-bardeen", "--f-ghz", "6", "--temperature-k", "1",
        "--tc-k", "9.25", "--lambda-nm", "90",
        "--resistivity-uohm-cm", "10", "--json",
    ]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["calculator"] == "mattis-bardeen"
    assert payload["values"]["rs_ohm"] > 0

    assert main([
        "theory", "mattis-bardeen", "--f-ghz", "6", "--temperature-k", "10",
        "--tc-k", "9.25", "--lambda-nm", "90", "--sigma-n", "1e7", "--json",
    ]) == 1  # T >= Tc: invalid model domain, still printed
    assert json.loads(capsys.readouterr().out)["valid"] is False

    assert main([
        "theory", "tls", "--channel", "bulk:1e-3:1e-3",
        "--channel", "interfaces:2e-3:1e-3:5e-4:2e-3",
        "--f-ghz", "5", "--json",
    ]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["values"]["q_tls"] == pytest.approx(1.0 / 3e-6)
    assert payload["values"]["channels"][1]["share"] == pytest.approx(2 / 3)

    assert main(["theory", "material", "--name", "Ta", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["values"]["name"] == "Ta"
    assert payload["values"]["tc_k"] == pytest.approx(4.48)

    assert main(["theory", "material", "--name", "Unobtainium", "--json"]) == 2
    assert "error" in capsys.readouterr().err
    assert main([
        "theory", "tls", "--channel", "not-a-channel", "--json",
    ]) == 2
    assert "error" in capsys.readouterr().err


# --------------------------------------------------------------------------
# Phase B: TWPA calculators (theory ch. 18; Bell 2015 / Ranadive 2022 /
# Bell 2025 / Klimovich 2026). Anchors are the Phase A recomputed numbers
# in theory-foundation/numerical-checks.md.
# --------------------------------------------------------------------------

_BELL2015 = dict(
    r=6.0, flux_ratio=0.45, i_js0_ua=1.0, c_gnd_ff=50.0, c_js_ff=50.0,
)
_BELL2025 = dict(
    r=6.2, flux_ratio=0.475, i_js0_ua=1.25, c_gnd_ff=115.0, c_js_ff=45.0,
)


def test_twpa_kerr_zero_crossing_and_z0_ratio() -> None:
    from textlayout.quantum.theory import asymmetric_squid_kerr

    # Bell 2015, r=6: cubic coeff +0.458/+0.228/+0.002/-0.071/-0.192/-0.208
    # at flux 0/0.2/0.31/0.35/0.45/0.5; zero crossing 0.3112.
    for flux, expected in (
        (0.0, 0.4583), (0.2, 0.2280), (0.31, 0.0023),
        (0.35, -0.0709), (0.45, -0.1920), (0.5, -0.2083),
    ):
        result = asymmetric_squid_kerr(r=6.0, flux_ratio=flux)
        assert result.cubic_coeff == pytest.approx(expected, abs=1e-4)
    result = asymmetric_squid_kerr(r=6.0, flux_ratio=0.0)
    assert result.zero_crossing_flux_ratio == pytest.approx(0.3112, abs=1e-4)
    assert result.kerr_sign == 1
    assert asymmetric_squid_kerr(r=6.0, flux_ratio=0.5).kerr_sign == -1
    # Z0 ratio vs zero flux: 2.13 at 0.45, 2.21 at 0.475, 2.24 at 0.5.
    for flux, ratio in ((0.45, 2.13), (0.475, 2.21), (0.5, 2.24)):
        assert asymmetric_squid_kerr(
            r=6.0, flux_ratio=flux
        ).z0_ratio_vs_zero_flux == pytest.approx(ratio, abs=0.01)
    # r > 16: the cubic coefficient never vanishes.
    assert asymmetric_squid_kerr(r=20.0, flux_ratio=0.5).zero_crossing_flux_ratio is None
    assert asymmetric_squid_kerr(r=20.0, flux_ratio=0.5).warnings
    with pytest.raises(ValueError, match="positive"):
        asymmetric_squid_kerr(r=0.0, flux_ratio=0.0)


def test_twpa_snail_g4_sign_reversal() -> None:
    from textlayout.quantum.theory import snail_kerr

    # Ranadive 2022, r=0.07, I0=2.19 uA, Cg=250 fF (derivative-consistent
    # cos form of gamma-tilde): g4/2pi = +1.7 MHz at flux 0, -0.8 MHz
    # at half flux; beta_tilde = 0 (g3 = 0) at both points.
    zero = snail_kerr(r=0.07, i0_ua=2.19, cg_ff=250.0, flux_ratio=0.0)
    assert zero.valid
    assert zero.phi_star_rad == pytest.approx(0.0, abs=1e-9)
    assert zero.beta_tilde == pytest.approx(0.0, abs=1e-12)
    assert zero.g4_mhz == pytest.approx(1.7, abs=0.05)
    assert zero.g3_mhz == pytest.approx(0.0, abs=1e-9)
    half = snail_kerr(r=0.07, i0_ua=2.19, cg_ff=250.0, flux_ratio=0.5)
    assert half.valid
    assert half.phi_star_rad == pytest.approx(math.pi)
    assert half.beta_tilde == pytest.approx(0.0, abs=1e-12)
    assert half.g4_mhz == pytest.approx(-0.8, abs=0.05)
    assert half.g3_mhz == pytest.approx(0.0, abs=1e-9)
    # Mid-flux: g3 is non-zero (beta != 0) and g4 stays positive.
    mid = snail_kerr(r=0.07, i0_ua=2.19, cg_ff=250.0, flux_ratio=0.25)
    assert mid.phi_star_rad == pytest.approx(1.3651, abs=1e-3)
    assert mid.g3_mhz is not None and mid.g3_mhz > 0.0
    assert mid.g4_mhz is not None and mid.g4_mhz > 0.0
    json.dumps(half.to_dict())
    with pytest.raises(ValueError, match="r must be < 1"):
        snail_kerr(r=1.5, i0_ua=2.19, cg_ff=250.0, flux_ratio=0.0)


def test_twpa_snail_multistable_branch_selection() -> None:
    from textlayout.quantum.theory import snail_kerr

    # Codex review (PR #112): for r > ~1/3 several stable minima
    # coexist, and the first root in scan order is a metastable branch
    # with wrong g3/g4. r=0.7, flux 0.55 has stable minima at -6.573,
    # 1.264 and 5.309 rad; the reported phi* must be the
    # lowest-Josephson-energy (ground-state) branch, 5.309 rad.
    result = snail_kerr(r=0.7, i0_ua=2.19, cg_ff=250.0, flux_ratio=0.55)
    assert result.valid
    assert result.phi_star_rad == pytest.approx(5.309, abs=1e-3)
    assert list(result.stable_equilibria_rad) == pytest.approx(
        [-6.573, 1.264, 5.309], abs=1e-3
    )
    assert result.g3_mhz == pytest.approx(-165.3, abs=0.5)
    assert result.g4_mhz == pytest.approx(4.1, abs=0.1)
    assert any("3 stable equilibria" in w for w in result.warnings)
    # Ground-state branch restores the odd/even flux symmetry: g3
    # flips sign between opposite fluxes, g4 does not.
    plus = snail_kerr(r=0.7, i0_ua=2.19, cg_ff=250.0, flux_ratio=0.45)
    minus = snail_kerr(r=0.7, i0_ua=2.19, cg_ff=250.0, flux_ratio=-0.45)
    assert plus.g3_mhz == pytest.approx(-minus.g3_mhz, abs=0.5)
    assert plus.g4_mhz == pytest.approx(minus.g4_mhz, abs=0.1)
    json.dumps(result.to_dict())


def test_twpa_gain_bell2015_phase_match_anchor() -> None:
    from textlayout.quantum.theory import twpa_gain

    # Ratio method (gamma cancels): at fs=3.6 GHz, Delta_k*a=+0.0173,
    # alpha_nl/alpha_p=+2.69, so kappa=0 needs alpha_p*a=-0.0064
    # rad/cell; 600 cells then give 21.5 dB (paper Fig. 3: kappa=0 at
    # 3.6/9.4 GHz, gain ~20 dB).
    result = twpa_gain(
        **_BELL2015, f_pump_hz=6.5e9, f_signal_hz=3.6e9, n_cells=600,
        alpha_p_per_cell_rad=-0.00643, cell_length_um=8.0,
    )
    assert result.valid
    assert result.delta_k_per_cell_rad == pytest.approx(0.0173, abs=1e-4)
    assert result.alpha_nl_per_alpha_p == pytest.approx(2.69, abs=0.01)
    assert result.kappa_per_cell_rad == pytest.approx(0.0, abs=1e-4)
    assert result.required_alpha_p_per_cell_rad == pytest.approx(
        -0.00643, abs=1e-4
    )
    assert result.coupling_prefactor == pytest.approx(0.822, abs=0.005)
    assert result.gain_db == pytest.approx(21.5, abs=0.1)
    assert result.length_mm == pytest.approx(4.8)
    # The mirror lobe at 9.4 GHz gives the same gain.
    mirror = twpa_gain(
        **_BELL2015, f_pump_hz=6.5e9, f_signal_hz=9.4e9, n_cells=600,
        alpha_p_per_cell_rad=-0.00643,
    )
    assert mirror.gain_db == pytest.approx(21.5, abs=0.1)
    # Wrong Kerr sign cannot phase-match: positive alpha_p is flagged
    # and the gain collapses to the quadratic regime near the pump.
    wrong_sign = twpa_gain(
        **_BELL2015, f_pump_hz=6.5e9, f_signal_hz=3.6e9, n_cells=600,
        alpha_p_per_cell_rad=+0.00643,
    )
    assert wrong_sign.valid
    assert wrong_sign.gain_db is not None and wrong_sign.gain_db < 1.0
    assert any("opposite sign" in w for w in wrong_sign.warnings)
    # Above the plasma edge the dispersion is invalid, not extrapolated.
    above_edge = twpa_gain(
        **_BELL2015, f_pump_hz=6.5e9, f_signal_hz=12.0e9, n_cells=600,
        alpha_p_per_cell_rad=-0.00643,
    )
    assert not above_edge.valid
    assert above_edge.gain_db is None
    with pytest.raises(ValueError, match="exactly one"):
        twpa_gain(
            **_BELL2015, f_pump_hz=6.5e9, f_signal_hz=3.6e9, n_cells=600,
        )


def test_twpa_gain_bell2025_theta_nl_anchors() -> None:
    from textlayout.quantum.theory import twpa_gain

    # Bell 2025, fitted params, pump 6 GHz, fs=4 GHz, P=0.925.
    # JTWPA A (theta_NL=-3.1 rad, 865 cells): phase-matched gain
    # cosh^2(P*theta)=18.9 dB, full kappa model 18.4 dB, measured ~20 dB.
    a = twpa_gain(
        **_BELL2025, f_pump_hz=6e9, f_signal_hz=4e9, n_cells=865,
        theta_nl_rad=-3.1, cell_length_um=10.0,
    )
    assert a.valid
    assert a.coupling_prefactor == pytest.approx(0.925, abs=0.005)
    assert a.gain_at_phase_match_db == pytest.approx(18.9, abs=0.1)
    assert a.gain_db == pytest.approx(18.4, abs=0.2)
    assert a.theta_nl_rad == pytest.approx(-3.1)
    assert a.alpha_p_per_cell_rad == pytest.approx(-3.1 / 865)
    # JTWPA B (theta_NL=-2.1 rad, 350 cells): phase-matched 11.0 dB,
    # full model 9.4 dB, measured ~20 dB — the ~9-10 dB open
    # discrepancy (see the worked example; do NOT treat the model as a
    # prediction for B).
    b = twpa_gain(
        **_BELL2025, f_pump_hz=6e9, f_signal_hz=4e9, n_cells=350,
        theta_nl_rad=-2.1, cell_length_um=10.0,
    )
    assert b.valid
    assert b.gain_at_phase_match_db == pytest.approx(11.0, abs=0.1)
    assert b.gain_db == pytest.approx(9.4, abs=0.2)
    assert b.gain_db is not None and b.gain_db < 12.0  # vs ~20 dB measured
    # theta_nl and alpha_p input paths agree.
    via_alpha = twpa_gain(
        **_BELL2025, f_pump_hz=6e9, f_signal_hz=4e9, n_cells=865,
        alpha_p_per_cell_rad=-3.1 / 865,
    )
    assert via_alpha.gain_db == pytest.approx(a.gain_db)
    json.dumps(a.to_dict())


def test_twpa_phase_match_finds_both_lobes() -> None:
    from textlayout.quantum.theory import twpa_phase_match

    # Bell 2015, alpha_p*a=-0.00643 rad/cell: kappa=0 at 3.6 and 9.4 GHz
    # (paper Fig. 3), both with 21.5 dB at 600 cells.
    result = twpa_phase_match(
        **_BELL2015, f_pump_hz=6.5e9, alpha_p_per_cell_rad=-0.00643,
        n_cells=600,
    )
    assert result.valid
    assert [round(p.f_signal_hz / 1e9, 1) for p in result.points] == [3.6, 9.4]
    for point in result.points:
        assert point.gain_db == pytest.approx(21.5, abs=0.1)
        assert point.kappa_per_cell_rad == pytest.approx(0.0, abs=1e-6)
    # Positive Kerr cannot cancel Delta_k > 0: no roots.
    none_found = twpa_phase_match(
        **_BELL2015, f_pump_hz=6.5e9, alpha_p_per_cell_rad=+0.00643,
        n_cells=600,
    )
    assert none_found.valid
    assert none_found.points == ()
    assert none_found.warnings


def test_twpa_phase_match_weak_pump_roots_near_pump() -> None:
    from textlayout.quantum.theory import twpa_phase_match

    # Codex review (PR #112): for weak inverse-Kerr pumping the two
    # roots approach the pump and must not be swallowed by an exclusion
    # window. alpha_p=-1e-6 rad/cell puts them at 6.46805 and 6.53195
    # GHz (twpa_gain kappa ~ -2e-10 there), with ~1.6e-6 dB gain.
    result = twpa_phase_match(
        **_BELL2015, f_pump_hz=6.5e9, alpha_p_per_cell_rad=-1e-6,
        n_cells=600,
    )
    assert result.valid
    assert [p.f_signal_hz / 1e9 for p in result.points] == pytest.approx(
        [6.46805, 6.53195], abs=1e-4
    )
    for point in result.points:
        assert point.gain_db == pytest.approx(1.56e-6, rel=0.05)
        assert point.kappa_per_cell_rad == pytest.approx(0.0, abs=1e-6)


def test_twpa_phase_match_tail_roots() -> None:
    from textlayout.quantum.theory import twpa_phase_match

    # Codex review (PR #112): roots in the frequency tails must not be
    # excluded by the scan bounds. With a 1 GHz pump and
    # alpha_p=-1.0422175478801176e-4 rad/cell, kappa vanishes at
    # 10 MHz and 1.99 GHz (twpa_gain valid there, kappa 0), with
    # ~4.1e-5 dB gain at 600 cells.
    result = twpa_phase_match(
        **_BELL2015, f_pump_hz=1e9,
        alpha_p_per_cell_rad=-0.00010422175478801176, n_cells=600,
    )
    assert result.valid
    assert [p.f_signal_hz / 1e9 for p in result.points] == pytest.approx(
        [0.01, 1.99], abs=1e-4
    )
    for point in result.points:
        assert point.gain_db == pytest.approx(4.09e-5, rel=0.05)
        assert point.kappa_per_cell_rad == pytest.approx(0.0, abs=1e-6)


def test_twpa_phase_match_formal_roots_outside_prefactor_domain() -> None:
    from textlayout.quantum.theory import twpa_phase_match

    # Codex review (PR #112): kappa zeros outside the real
    # coupling-prefactor domain are formal only. With
    # alpha_p=-0.013760620424195895 rad/cell, kappa vanishes at 1 and
    # 12 GHz but twpa_gain is invalid at both (prefactor radicand < 0),
    # so they must not be reported as points with gain_db=None.
    result = twpa_phase_match(
        **_BELL2015, f_pump_hz=6.5e9,
        alpha_p_per_cell_rad=-0.013760620424195895, n_cells=600,
    )
    assert result.valid
    assert result.points == ()
    assert any("formal kappa = 0 roots" in w for w in result.warnings)
    assert any("1.000 GHz" in w and "12.000 GHz" in w for w in result.warnings)
    assert any("prefactor radicand" in w for w in result.warnings)
    # The Bell 2015 anchor has no formal roots to exclude.
    anchor = twpa_phase_match(
        **_BELL2015, f_pump_hz=6.5e9, alpha_p_per_cell_rad=-0.00643,
        n_cells=600,
    )
    assert [round(p.f_signal_hz / 1e9, 1) for p in anchor.points] == [3.6, 9.4]
    assert not any("formal" in w for w in anchor.warnings)


def test_twpa_phase_match_narrow_band_near_plasma_edge() -> None:
    from textlayout.quantum.theory import twpa_phase_match

    # Codex review (PR #112): with the pump just below the plasma edge
    # the real-dispersion interval is narrower than the coarse-grid
    # spacing, so the grid supplies no valid seed and the near-pump
    # refinement must establish its own. Pump 18.3830523829816 GHz,
    # alpha_p=-0.001185288575317431 rad/cell: kappa vanishes at
    # f_pump*(1-1e-6) with ~2.03 dB gain at 600 cells. The search also
    # finds formal outer roots near the band edge, which must be
    # reported as excluded, not listed as points.
    result = twpa_phase_match(
        **_BELL2015, f_pump_hz=18383052382.9816,
        alpha_p_per_cell_rad=-0.001185288575317431, n_cells=600,
    )
    assert result.valid
    assert [p.f_signal_hz / 1e9 for p in result.points] == pytest.approx(
        [18.383034, 18.383071], abs=1e-4
    )
    for point in result.points:
        assert point.gain_db == pytest.approx(2.03, abs=0.01)
        assert point.kappa_per_cell_rad == pytest.approx(0.0, abs=1e-6)
    assert any("formal kappa = 0 roots" in w for w in result.warnings)
    assert any("18.381 GHz" in w and "18.385 GHz" in w for w in result.warnings)


def test_twpa_phase_match_seed_probe_checked_against_seed() -> None:
    from textlayout.quantum.theory import twpa_phase_match

    # Codex review (PR #112): when the near-pump refinement establishes
    # its own seed, the first evaluable probe must be checked against
    # that seed instead of discarded. Pump 18.366505981196735 GHz,
    # alpha_p=-0.3874050514693977 rad/cell, 6 cells: twpa_gain at
    # f_pump*(1-4e-4) is valid with kappa=0 and ~14 dB gain.
    result = twpa_phase_match(
        **_BELL2015, f_pump_hz=18366505981.196735,
        alpha_p_per_cell_rad=-0.3874050514693977, n_cells=6,
    )
    assert result.valid
    assert [p.f_signal_hz / 1e9 for p in result.points] == pytest.approx(
        [18.359159, 18.373853], abs=1e-4
    )
    for point in result.points:
        assert point.gain_db == pytest.approx(14.0, abs=0.01)
        assert point.kappa_per_cell_rad == pytest.approx(0.0, abs=1e-6)
    assert any("formal kappa = 0 roots" in w for w in result.warnings)


def test_twpa_phase_match_paired_roots_in_one_grid_interval() -> None:
    from textlayout.quantum.theory import twpa_phase_match

    # Codex review (PR #112): two supported roots can fall inside one
    # grid interval, leaving kappa with the same sign at both endpoints,
    # so the sign-change scan misses both. Pump 18 GHz,
    # alpha_p=-0.119 rad/cell, 20 cells: the default 400-point scan
    # must find the four roots that a 4000-point scan finds, with
    # gains 9.96-11.44 dB.
    result = twpa_phase_match(
        **_BELL2015, f_pump_hz=18e9, alpha_p_per_cell_rad=-0.119,
        n_cells=20,
    )
    assert result.valid
    assert [p.f_signal_hz / 1e9 for p in result.points] == pytest.approx(
        [17.745783, 17.758986, 18.241014, 18.254217], abs=1e-4
    )
    assert [p.gain_db for p in result.points] == pytest.approx(
        [9.96, 11.44, 11.44, 9.96], abs=0.05
    )
    for point in result.points:
        assert point.kappa_per_cell_rad == pytest.approx(0.0, abs=1e-6)


def test_twpa_phase_match_pump_above_plasma_edge_is_invalid() -> None:
    from textlayout.quantum.theory import twpa_phase_match

    # Codex review (PR #112): a pump above the plasma edge must make
    # the result invalid with the dispersion diagnostic, not "no roots"
    # with a Kerr-sign warning.
    result = twpa_phase_match(
        **_BELL2015, f_pump_hz=30e9, alpha_p_per_cell_rad=-0.00643,
        n_cells=600,
    )
    assert not result.valid
    assert result.points == ()
    assert any("plasma edge" in w for w in result.warnings)
    assert any("pump dispersion" in w for w in result.warnings)


def test_twpa_balanced_leakage_and_ripple_anchors() -> None:
    from textlayout.quantum.theory import balanced_twpa

    # Klimovich eq. (25), approx (eta^2+eps^2)/4: eps=5/10/20/35 deg
    # (eta=0) -> -27.2/-21.2/-15.2/-10.3 dB; measured image rejection
    # ~-15 dB corresponds to an effective eps ~ 20 deg.
    for eps_deg, leak_db in ((5, -27.2), (10, -21.2), (20, -15.2), (35, -10.3)):
        result = balanced_twpa(eta=0.0, phase_imbalance_deg=eps_deg)
        assert result.leak_db_approx == pytest.approx(leak_db, abs=0.1)
        assert result.image_rejection_db == pytest.approx(
            result.leak_db_exact, abs=0.5
        )
    # Longden HB point: AB=0.25 dB (eta=0.029), PB=2 deg -> -32.9 dB
    # (paper: wrong port 30 dB down; same order, different hybrid).
    longden = balanced_twpa(eta=0.029, phase_imbalance_deg=2.0)
    assert longden.leak_db_approx == pytest.approx(-32.9, abs=0.1)
    assert longden.amplitude_imbalance_db == pytest.approx(0.25, abs=0.01)
    # eta and amplitude_imbalance_db paths agree (0.25 dB is eta=0.0292,
    # so the exact leakage differs from the eta=0.029 case by ~0.02 dB).
    via_db = balanced_twpa(amplitude_imbalance_db=0.25, phase_imbalance_deg=2.0)
    assert via_db.leak_db_exact == pytest.approx(longden.leak_db_exact, abs=0.05)
    assert via_db.eta == pytest.approx(10.0 ** (0.25 / 20.0) - 1.0)
    # Ripple suppression, Klimovich eq. (33), n=1: R1 = 0.992/0.970/
    # 0.879/0.638 at delta=5/10/20/35 deg (-0.07/-0.27/-1.12/-3.90 dB).
    for delta_deg, r1, r1_db in (
        (5, 0.992, -0.07), (10, 0.970, -0.27),
        (20, 0.879, -1.12), (35, 0.638, -3.90),
    ):
        result = balanced_twpa(eta=0.0, phase_imbalance_deg=delta_deg)
        assert result.ripple_r1 == pytest.approx(r1, abs=0.002)
        assert result.ripple_r1_db == pytest.approx(r1_db, abs=0.05)
    # Leakage below the -20 dB hybrid floor is flagged, not hidden.
    deep = balanced_twpa(eta=0.0, phase_imbalance_deg=2.0)
    assert any("hybrid" in w for w in deep.warnings)
    # Perfect balance: zero leakage is reported as withheld (None), not
    # as non-JSON -Infinity; the result still serialises.
    perfect = balanced_twpa(eta=0.0, phase_imbalance_deg=0.0)
    assert perfect.leak_linear_exact == pytest.approx(0.0)
    assert perfect.leak_db_exact is None
    assert perfect.image_rejection_db is None
    assert perfect.ripple_r1 == pytest.approx(1.0)
    assert perfect.ripple_r1_db == pytest.approx(0.0)
    json.dumps(perfect.to_dict())
    with pytest.raises(ValueError, match="exactly one"):
        balanced_twpa(phase_imbalance_deg=10.0)


def test_cli_theory_twpa_subcommands(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main([
        "theory", "twpa-kerr", "--r", "6", "--flux-ratio", "0.45",
        "--i-ua", "1", "--cgnd-ff", "50", "--json",
    ]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["calculator"] == "twpa-kerr"
    assert payload["values"]["zero_crossing_flux_ratio"] == pytest.approx(
        0.3112, abs=1e-4
    )

    assert main([
        "theory", "twpa-snail", "--r", "0.07", "--i0-ua", "2.19",
        "--cg-ff", "250", "--flux-ratio", "0.5", "--json",
    ]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["calculator"] == "twpa-snail"
    assert payload["values"]["g4_mhz"] == pytest.approx(-0.8, abs=0.05)

    assert main([
        "theory", "twpa", "--r", "6", "--flux-ratio", "0.45",
        "--i-ua", "1", "--cgnd-ff", "50", "--cjs-ff", "50",
        "--f-pump-ghz", "6.5", "--f-signal-ghz", "3.6", "--n-cells", "600",
        "--alpha-p-per-cell", "-0.00643", "--json",
    ]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["calculator"] == "twpa-gain"
    assert payload["values"]["gain_db"] == pytest.approx(21.5, abs=0.1)

    assert main([
        "theory", "twpa", "--r", "6.2", "--flux-ratio", "0.475",
        "--i-ua", "1.25", "--cgnd-ff", "115", "--cjs-ff", "45",
        "--f-pump-ghz", "6", "--f-signal-ghz", "4", "--n-cells", "865",
        "--theta-nl", "-3.1", "--json",
    ]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["values"]["gain_at_phase_match_db"] == pytest.approx(
        18.9, abs=0.1
    )

    assert main([
        "theory", "twpa-phase-match", "--r", "6", "--flux-ratio", "0.45",
        "--i-ua", "1", "--cgnd-ff", "50", "--cjs-ff", "50",
        "--f-pump-ghz", "6.5", "--alpha-p-per-cell", "-0.00643",
        "--n-cells", "600", "--json",
    ]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["calculator"] == "twpa-phase-match"
    assert [round(p["f_signal_hz"] / 1e9, 1) for p in payload["values"]["points"]] == [3.6, 9.4]

    assert main([
        "theory", "twpa-balanced", "--eta", "0", "--epsilon-deg", "20",
        "--json",
    ]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["calculator"] == "twpa-balanced"
    assert payload["values"]["leak_db_approx"] == pytest.approx(-15.2, abs=0.1)

    # Neither alpha_p nor theta_nl: argparse rejects the call (exit 2).
    with pytest.raises(SystemExit) as excinfo:
        main([
            "theory", "twpa", "--r", "6", "--flux-ratio", "0.45",
            "--i-ua", "1", "--cgnd-ff", "50", "--cjs-ff", "50",
            "--f-pump-ghz", "6.5", "--f-signal-ghz", "3.6", "--n-cells", "600",
            "--json",
        ])
    assert excinfo.value.code == 2
