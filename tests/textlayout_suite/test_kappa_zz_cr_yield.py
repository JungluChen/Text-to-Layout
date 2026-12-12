"""Anchors and gates for the ch. 22 calculators and the yield curve.

Covers: resonator kappa / Purcell filter (theory.py §11), ZZ rate,
tunable-coupler g-tilde and its zero crossing, coupler couplings from
capacitances (Yan 2018), cross-resonance rate, junction-spread to
frequency-spread propagation, the analytic pair-collision formula, and
the yield-vs-spread curve with its CLI.

Anchor sources are named in each test. All numbers below were recomputed
independently of the implementation (closed forms, literature values, or
exact-diagonalization reproductions in the quantum-circuit reference
catalog); none of them is the implementation evaluated against itself.
"""

from __future__ import annotations

import json
import math

import pytest

from textlayout.chip_lattice import (
    CollisionRules,
    CouplerEdge,
    QubitLattice,
    QubitNode,
    pair_collision_probability,
    sigma_for_target_yield,
    yield_vs_spread,
)
from textlayout.cli import main as cli_main
from textlayout.quantum.theory import (
    coupler_g_from_capacitance,
    coupler_zero_crossing,
    cross_resonance_rate,
    filter_suppression,
    purcell_filter_kappa,
    tunable_coupler_gtilde,
    zz_rate,
)
from textlayout.yield_model.physics import (
    ec_ghz,
    transmon_f01_ghz,
    transmon_freq_sigma_mhz,
)


# ---------------------------------------------------------------------------
# §11.1 Purcell / filter
# ---------------------------------------------------------------------------


class TestPurcellFilter:
    def test_filter_suppression_ch10_anchors(self) -> None:
        # Theory-foundation ch. 10 worked examples:
        # 1 GHz detuning, kappa_f/2pi = 50 MHz -> 6.25e-4;
        # 1.5 GHz detuning, kappa_f/2pi = 30 MHz -> 1e-4.
        assert filter_suppression(5e9, 6e9, 50e6) == pytest.approx(
            6.246096181988132e-04, rel=1e-9
        )
        assert filter_suppression(5e9, 6.5e9, 30e6) == pytest.approx(
            9.999e-05, rel=1e-3
        )
        # On resonance the filter does nothing.
        assert filter_suppression(6e9, 6e9, 50e6) == pytest.approx(1.0)

    def test_purcell_t1_no_filter_anchor(self) -> None:
        # kappa/2pi = 5 MHz, g/2pi = 100 MHz, Delta = 1 GHz:
        # T1 = Delta^2 / (kappa g^2) = 3.183 us (ch. 10).
        result = purcell_filter_kappa(
            f_qubit_hz=5e9, f_res_hz=6e9, kappa_hz=5e6, g_hz=100e6
        )
        assert result.t1_purcell_s == pytest.approx(3.1830988618379057e-06, rel=1e-9)
        # No filter fitted: suppression is 1 (no reduction), not absent.
        assert result.suppression == pytest.approx(1.0)
        assert result.valid

    def test_purcell_filter_ch10_anchor(self) -> None:
        result = purcell_filter_kappa(
            f_qubit_hz=5e9,
            f_res_hz=6e9,
            kappa_hz=5e6,
            g_hz=100e6,
            f_filter_hz=6e9,
            kappa_filter_hz=50e6,
        )
        assert result.suppression == pytest.approx(6.246096181988132e-04, rel=1e-9)
        assert result.suppression_db == pytest.approx(-32.04, abs=0.01)
        assert result.kappa_eff_hz == pytest.approx(3123.048, rel=1e-6)
        # Filtered T1 is ~1600x the bare Purcell T1 (1 / 6.246e-4).
        assert result.t1_purcell_s == pytest.approx(5.096141277802488e-03, rel=1e-9)

    def test_purcell_invalid_near_resonance(self) -> None:
        # |Delta| = g is not dispersive: the Purcell formula is invalid.
        result = purcell_filter_kappa(
            f_qubit_hz=5.9e9, f_res_hz=6e9, kappa_hz=5e6, g_hz=100e6
        )
        assert not result.valid

    def test_purcell_t1_target_check(self) -> None:
        result = purcell_filter_kappa(
            f_qubit_hz=5e9,
            f_res_hz=6e9,
            kappa_hz=5e6,
            g_hz=100e6,
            t1_target_s=100e-6,
        )
        assert not result.t1_limit_ok
        assert result.valid


# ---------------------------------------------------------------------------
# §11.2 ZZ
# ---------------------------------------------------------------------------


class TestZzRate:
    def test_zz_ch10_anchor(self) -> None:
        # g/2pi = 15 MHz, Delta/2pi = -300 MHz, alpha = (-250, -230) MHz
        # -> zeta/2pi = -5.61 MHz (theory-foundation ch. 10, §5).
        result = zz_rate(
            g_hz=15e6, delta_hz=-300e6, alpha1_hz=-250e6, alpha2_hz=-230e6
        )
        assert result.zeta_hz == pytest.approx(-5.61038961038961e6, rel=1e-9)
        assert not result.within_limit  # 5.61 MHz >> 50 kHz default limit
        assert not result.straddling_regime
        assert result.valid

    def test_zz_straddling_cancellation(self) -> None:
        # Delta straddles the two |20>/|02> resonances (|Delta| = 400 MHz
        # sits inside max(|alpha|) = 600 MHz): the denominators
        # Delta - alpha2 = +200 MHz and Delta + alpha1 = -600 MHz have
        # opposite signs, so the two terms add instead of cancelling:
        # zeta = 2 g^2 (1/200 - 1/-600) MHz = +1.333 MHz.
        result = zz_rate(
            g_hz=10e6, delta_hz=-400e6, alpha1_hz=-200e6, alpha2_hz=-600e6
        )
        assert result.straddling_regime
        assert result.zeta_hz == pytest.approx(1.3333333333333333e6, rel=1e-9)

    def test_zz_straddling_is_denominator_sign_not_magnitude(self) -> None:
        # Codex P2 (PR #122): |Delta| < max(|alpha|) mislabels pairs
        # with unequal anharmonicities. Delta = +400 MHz with
        # alpha = (-200, -600) MHz has denominators +1000/+200 MHz —
        # same sign, so NOT straddling, even though |Delta| < 600 MHz.
        result = zz_rate(
            g_hz=10e6, delta_hz=400e6, alpha1_hz=-200e6, alpha2_hz=-600e6
        )
        assert not result.straddling_regime
        # Mirror case on the negative side: Delta = -400 MHz,
        # alpha = (-600, -200) MHz has denominators -200/-1000 MHz.
        result = zz_rate(
            g_hz=10e6, delta_hz=-400e6, alpha1_hz=-600e6, alpha2_hz=-200e6
        )
        assert not result.straddling_regime

    def test_zz_zero_detuning_and_resonance_invalid(self) -> None:
        # Delta = 0 is outside the dispersive regime: invalid, not a raise.
        result = zz_rate(
            g_hz=10e6, delta_hz=0.0, alpha1_hz=-250e6, alpha2_hz=-230e6
        )
        assert not result.valid
        # Delta = alpha2 hits the |20> resonance: the formula diverges.
        result = zz_rate(
            g_hz=10e6, delta_hz=-230e6, alpha1_hz=-250e6, alpha2_hz=-230e6
        )
        assert not result.valid


# ---------------------------------------------------------------------------
# §11.3 Tunable coupler (Yan et al. 2018)
# ---------------------------------------------------------------------------


class TestTunableCoupler:
    def test_gtilde_catalog_anchor(self) -> None:
        # Catalog Yan reproduction (set B couplings, qubits 4 GHz,
        # coupler 5 GHz): g-tilde = -3.51 MHz from exact diagonalization.
        result = tunable_coupler_gtilde(
            g1_hz=79.8e6,
            g2_hz=79.8e6,
            g12_hz=2.87e6,
            f_q1_hz=4e9,
            f_q2_hz=4e9,
            f_c_hz=5e9,
        )
        assert result.gtilde_hz == pytest.approx(-3.49804e6, rel=1e-6)
        assert result.f_q1_lamb_hz == pytest.approx(3.99363196e9, rel=1e-9)
        assert result.valid

    def test_zero_crossing_eq2_anchor(self) -> None:
        # Same parameters: Eq. 2 zero crossing at 6.22 GHz. The catalog
        # exact-diagonalization sim puts it beyond 8 GHz, so this is an
        # Eq. 2 estimate, not a prediction — the calculator says so in
        # its assumptions; the test pins the Eq. 2 number only.
        result = coupler_zero_crossing(
            g1_hz=79.8e6,
            g2_hz=79.8e6,
            g12_hz=2.87e6,
            f_q1_hz=4e9,
            f_q2_hz=4e9,
            f_c_lo_hz=4.5e9,
            f_c_hi_hz=8e9,
        )
        assert result.f_c_off_hz == pytest.approx(6.218829268477857e9, rel=1e-9)
        assert result.valid

    def test_zero_crossing_withheld_outside_dispersive_regime(self) -> None:
        # Codex P2 (PR #122): qubits 4 GHz, g1 = g2 = 100 MHz,
        # g12 = 200 MHz, search 4.01–5 GHz. The Eq. 2 crossing sits at
        # 4.05 GHz where |g/Delta| = 2 — outside the dispersive regime,
        # so the off-point must be withheld, not returned valid.
        result = coupler_zero_crossing(
            g1_hz=100e6,
            g2_hz=100e6,
            g12_hz=200e6,
            f_q1_hz=4e9,
            f_q2_hz=4e9,
            f_c_lo_hz=4.01e9,
            f_c_hi_hz=5e9,
        )
        assert result.f_c_off_hz is None
        assert not result.valid

    def test_zero_crossing_edge_of_dispersive_warns_but_valid(self) -> None:
        # g1 = g2 = 100 MHz, g12 = 20 MHz: crossing at 4.5 GHz,
        # |g/Delta| = 0.2 — inside the invalid threshold (0.25) but at
        # the edge of the dispersive regime, so valid with a warning.
        result = coupler_zero_crossing(
            g1_hz=100e6,
            g2_hz=100e6,
            g12_hz=20e6,
            f_q1_hz=4e9,
            f_q2_hz=4e9,
            f_c_lo_hz=4.1e9,
            f_c_hi_hz=5e9,
        )
        assert result.f_c_off_hz == pytest.approx(4.5e9, rel=1e-9)
        assert result.valid
        assert any("|g/Delta|" in w for w in result.warnings)

    def test_zero_crossing_absent_when_g12_negative(self) -> None:
        result = coupler_zero_crossing(
            g1_hz=79.8e6,
            g2_hz=79.8e6,
            g12_hz=-1e6,
            f_q1_hz=4e9,
            f_q2_hz=4e9,
            f_c_lo_hz=4.5e9,
            f_c_hi_hz=8e9,
        )
        assert result.f_c_off_hz is None
        assert not result.valid

    def test_coupler_below_qubits_rejected(self) -> None:
        # The Yan design needs Delta_j < 0, i.e. the coupler above both
        # qubits; a search range below them is a caller error.
        with pytest.raises(ValueError, match="above both qubit"):
            coupler_zero_crossing(
                g1_hz=79.8e6,
                g2_hz=79.8e6,
                g12_hz=2.87e6,
                f_q1_hz=4e9,
                f_q2_hz=4e9,
                f_c_lo_hz=3e9,
                f_c_hi_hz=3.99e9,
            )

    def test_coupler_g_from_capacitance_set_b(self) -> None:
        # Yan Fig. 2 set B capacitances (fF): g1 = 75.6 MHz,
        # g12 = 5.18 MHz, Eq. 5 g-tilde = -1.39 MHz at f_c = 5 GHz.
        # The four Eq. 5 contributions are the paper's (i)-(iv) in the
        # same order: (-2.1, -0.233, 0.84, 1.0) up to the g12 scale.
        result = coupler_g_from_capacitance(
            c1_ff=70,
            c2_ff=72,
            cc_ff=200,
            c1c_ff=4,
            c2c_ff=4.2,
            c12_ff=0.1,
            f_q1_hz=4e9,
            f_q2_hz=4e9,
            f_c_hz=5e9,
        )
        assert result.g1_hz == pytest.approx(75.59e6, rel=2e-3)
        assert result.g12_hz == pytest.approx(5.18e6, rel=2e-3)
        assert result.gtilde_eq5_hz == pytest.approx(-1.39e6, rel=2e-2)
        assert result.contributions == pytest.approx(
            (-2.1, -0.233, 0.84, 1.0), abs=0.02
        )

    def test_coupler_g_from_capacitance_set_a_terms(self) -> None:
        # Set A (paper Eq. 5 worked terms): (-1.25, -0.1389, 0.5, 1.0).
        result = coupler_g_from_capacitance(
            c1_ff=100,
            c2_ff=100,
            cc_ff=100,
            c1c_ff=1,
            c2c_ff=1,
            c12_ff=0.02,
            f_q1_hz=4e9,
            f_q2_hz=4e9,
            f_c_hz=5e9,
        )
        assert result.contributions == pytest.approx(
            (-1.25, -0.1389, 0.5, 1.0), abs=1e-3
        )


# ---------------------------------------------------------------------------
# §11.4 Cross-resonance
# ---------------------------------------------------------------------------


class TestCrossResonance:
    def test_cr_ch10_anchor(self) -> None:
        # g/2pi = 3 MHz, Delta/2pi = -150 MHz, alpha = -300 MHz,
        # drive 80 MHz -> ratio 0.0133, ZX(pi/2) ~ 234 ns (ch. 10).
        result = cross_resonance_rate(
            g_hz=3e6, delta_hz=-150e6, alpha_hz=-300e6, drive_hz=80e6
        )
        assert result.ratio == pytest.approx(-0.013333333333333334, rel=1e-9)
        assert result.omega_zx_hz == pytest.approx(-1.0666666666666667e6, rel=1e-9)
        assert result.gate_time_s == pytest.approx(234.375e-9, rel=1e-9)
        assert result.n_crit == pytest.approx(625.0)
        assert result.valid


# ---------------------------------------------------------------------------
# Junction spread -> frequency spread
# ---------------------------------------------------------------------------


class TestTransmonFreqSigma:
    def test_sigma_matches_closed_form(self) -> None:
        # f01 = sqrt(8 EJ EC) - EC with EJ ~ Ic: d f01 / d Ic * Ic is
        # exactly (f01 + EC) / 2, so sigma_f = (f01 + EC)/2 * sigma_Ic.
        # Ic = 30 nA, C = 100 fF is a realistic transmon point
        # (EJ/EC ~ 77, f01 ~ 4.6 GHz).
        ic_ua, c_ff = 0.03, 100.0
        sigma = transmon_freq_sigma_mhz(ic_ua, c_ff, 0.05)
        closed_form_mhz = 0.5 * (transmon_f01_ghz(ic_ua, c_ff) + ec_ghz(c_ff)) * 0.05 * 1e3
        assert sigma == pytest.approx(closed_form_mhz, rel=1e-3)
        assert sigma == pytest.approx(120.0, rel=0.05)

    def test_sigma_combines_both_inputs(self) -> None:
        ic_only = transmon_freq_sigma_mhz(0.03, 100.0, 0.05, 0.0)
        c_only = transmon_freq_sigma_mhz(0.03, 100.0, 0.0, 0.05)
        both = transmon_freq_sigma_mhz(0.03, 100.0, 0.05, 0.05)
        assert both == pytest.approx(math.hypot(ic_only, c_only), rel=1e-9)

    def test_sigma_rejects_non_transmon_point(self) -> None:
        # EJ/EC ~ 7.7 here: outside the transmon approximation.
        with pytest.raises(ValueError, match="EJ/EC"):
            transmon_freq_sigma_mhz(0.003, 100.0, 0.05)


# ---------------------------------------------------------------------------
# Pair collision (analytic) and yield-vs-spread curve
# ---------------------------------------------------------------------------


def _pair_lattice(f1: float = 5.000, f2: float = 5.500) -> QubitLattice:
    # 500 MHz spacing: 300 MHz clear of the two-photon hook (|Δf| - |α|,
    # alpha = 200 MHz by default) and 200 MHz clear of the qubit-qubit
    # rule, so the yield curve is driven by spread, not by a nominal
    # near-miss. A 300 MHz spacing would sit only 100 MHz from the
    # two-photon hook and the curve would collapse between 10 and 50 MHz
    # sigma for that reason alone.
    return QubitLattice(
        name="pair",
        nodes=[
            QubitNode(qubit_id="Q1", target_freq_ghz=f1, freq_sigma_mhz=5.0),
            QubitNode(qubit_id="Q2", target_freq_ghz=f2, freq_sigma_mhz=5.0),
        ],
        edges=[CouplerEdge(node_a="Q1", node_b="Q2", coupling_mhz=5.0)],
        rules=CollisionRules(),
    )


class TestYieldCurve:
    def test_pair_collision_probability_anchor(self) -> None:
        # spacing 200 MHz, sigma 50 MHz each, min detuning 30 MHz:
        # detuning ~ N(200, 50*sqrt(2)) -> P(|d| < 30) = 0.00753.
        assert pair_collision_probability(200.0, 50.0, 30.0) == pytest.approx(
            0.007533182405934424, rel=1e-9
        )

    def test_pair_collision_rejects_non_finite(self) -> None:
        # Codex P2 (PR #122): NaN must raise, not silently return NaN.
        with pytest.raises(ValueError, match="must be finite"):
            pair_collision_probability(200.0, float("nan"), 30.0)
        with pytest.raises(ValueError, match="must be finite"):
            pair_collision_probability(float("inf"), 50.0, 30.0)

    def test_pair_collision_zero_sigma(self) -> None:
        assert pair_collision_probability(200.0, 0.0, 30.0) == 0.0
        assert pair_collision_probability(10.0, 0.0, 30.0) == 1.0

    def test_yield_vs_spread_shape_and_target(self) -> None:
        lattice = _pair_lattice()
        sigmas = [0.0, 10.0, 50.0, 150.0]
        results = yield_vs_spread(lattice, sigmas, n_samples=2000, seed=1234)
        assert len(results) == 4
        yields = [r.collision_free_pct for r in results]
        assert yields[0] == pytest.approx(100.0)
        # Monotone decreasing within Monte Carlo noise (8% slack: the
        # curve genuinely collapses 100 -> 93.4 between 50 and 150 MHz
        # sigma as the two-photon channel opens).
        for earlier, later in zip(yields, yields[1:]):
            assert later >= earlier - 8.0
        # At sigma = 150 MHz the channels sum to ~6.6% collisions
        # (two-photon 5.2%, charge-parity 1.1%, qubit-qubit 0.4%), so
        # the Monte Carlo yield sits near 93.4%.
        assert yields[-1] == pytest.approx(93.4, abs=2.5)
        # Spread budget: 99% yield sits between 50 and 150 MHz here.
        budget_99 = sigma_for_target_yield(sigmas, results, 99.0)
        assert budget_99 is not None and 50.0 < budget_99 < 150.0
        # The whole curve clears 50% yield.
        assert sigma_for_target_yield(sigmas, results, 50.0) == 150.0

    def test_sigma_for_target_yield_edge_cases(self) -> None:
        lattice = _pair_lattice()
        sigmas = [0.0, 150.0]
        results = yield_vs_spread(lattice, sigmas, n_samples=500, seed=7)
        assert sigma_for_target_yield(sigmas, results, 100.0) in (None, 0.0, 150.0)
        with pytest.raises(ValueError, match="target_pct"):
            sigma_for_target_yield(sigmas, results, 0.0)
        with pytest.raises(ValueError, match="aligned"):
            sigma_for_target_yield(sigmas, results[:1], 90.0)
        with pytest.raises(ValueError, match="must not be empty"):
            yield_vs_spread(lattice, [])
        # Codex P2 (PR #122): a NaN sigma must raise — it would
        # otherwise sample NaN frequencies and report a spurious
        # 100% collision-free yield.
        with pytest.raises(ValueError, match="finite and non-negative"):
            yield_vs_spread(lattice, [float("nan")])


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


class TestCli:
    def test_cli_theory_kappa_zz_coupler_cr_json(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert (
            cli_main(
                [
                    "theory", "kappa", "--fq-ghz", "5", "--fr-ghz", "6",
                    "--kappa-mhz", "5", "--g-mhz", "100",
                    "--ff-ghz", "6", "--kappa-f-mhz", "50", "--json",
                ]
            )
            == 0
        )
        payload = json.loads(capsys.readouterr().out)
        assert payload["values"]["suppression"] == pytest.approx(
            6.246096181988132e-04, rel=1e-9
        )

        assert (
            cli_main(
                [
                    "theory", "zz", "--g-mhz", "15", "--delta-mhz", "-300",
                    "--alpha1-mhz", "-250", "--alpha2-mhz", "-230", "--json",
                ]
            )
            == 0
        )
        payload = json.loads(capsys.readouterr().out)
        assert payload["values"]["zeta_hz"] == pytest.approx(-5.61e6, rel=1e-3)

        assert (
            cli_main(
                [
                    "theory", "coupler", "--g1-mhz", "79.8", "--g2-mhz", "79.8",
                    "--g12-mhz", "2.87", "--fq1-ghz", "4", "--fq2-ghz", "4",
                    "--fc-ghz", "5", "--find-off", "--json",
                ]
            )
            == 0
        )
        payload = json.loads(capsys.readouterr().out)
        assert payload["zero_crossing"]["values"]["f_c_off_hz"] == pytest.approx(
            6.219e9, rel=1e-3
        )

        assert (
            cli_main(
                [
                    "theory", "cr", "--g-mhz", "3", "--delta-mhz", "-150",
                    "--alpha-mhz", "-300", "--drive-mhz", "80", "--json",
                ]
            )
            == 0
        )
        payload = json.loads(capsys.readouterr().out)
        assert payload["values"]["gate_time_s"] == pytest.approx(234.4e-9, rel=1e-3)

    def test_cli_theory_invalid_input_exit_2(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert (
            cli_main(
                [
                    "theory", "kappa", "--fq-ghz", "5", "--fr-ghz", "6",
                    "--kappa-mhz", "-5", "--g-mhz", "100",
                ]
            )
            == 2
        )

    def test_cli_chip_yield_curve(self, tmp_path, capsys) -> None:
        lattice_path = tmp_path / "lattice.json"
        lattice_path.write_text(
            _pair_lattice().model_dump_json(), encoding="utf-8"
        )
        out_dir = tmp_path / "curve"
        assert (
            cli_main(
                [
                    "chip", "yield-curve", str(lattice_path),
                    "--sigmas", "0,50,150", "--n-samples", "500",
                    "--out", str(out_dir),
                ]
            )
            == 0
        )
        payload = json.loads(capsys.readouterr().out)
        assert [p["sigma_mhz"] for p in payload["points"]] == [0.0, 50.0, 150.0]
        assert payload["sigma_for_50pct_yield_mhz"] == 150.0
        assert (out_dir / "yield_curve.json").exists()
        assert (out_dir / "yield_curve.csv").exists()
        csv_text = (out_dir / "yield_curve.csv").read_text(encoding="utf-8")
        assert csv_text.startswith("sigma_mhz,collision_free_pct,ci95_lo,ci95_hi")
        assert len(csv_text.strip().splitlines()) == 4

    def test_cli_chip_yield_curve_rejects_nan_sigma(self, tmp_path, capsys) -> None:
        # Codex P2 (PR #122): `--sigmas nan` must exit 2, not report
        # a 100% yield from NaN samples.
        lattice_path = tmp_path / "lattice.json"
        lattice_path.write_text(
            _pair_lattice().model_dump_json(), encoding="utf-8"
        )
        assert (
            cli_main(
                [
                    "chip", "yield-curve", str(lattice_path),
                    "--sigmas", "nan", "--n-samples", "100",
                ]
            )
            == 2
        )
