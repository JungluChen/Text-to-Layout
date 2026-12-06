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
