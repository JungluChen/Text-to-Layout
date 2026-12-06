"""Analytic-anchor and validity-gate tests for quantum.theory calculators."""

from __future__ import annotations

import json
import math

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
