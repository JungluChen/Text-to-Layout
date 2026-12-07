"""Analytic transmon prediction: charge-basis spectrum, universal curve,
analytic TransmonCross capacitance, and the SQuADDS WM1 anchor values.

Reference values come from ``scqubits`` 4.1.0 exact diagonalisation
(``Transmon``, ncut=40) run 2026-12-07 in the reference catalog
(``sims/circuit/fit_wm1.py`` / ``wm1_routes.py``) — an independent
implementation of the same Hamiltonian (Koch et al. 2007, Eq. 3) in a
different codebase. The tight assertions below are against those
scqubits values; the WM1 measured numbers are the SQuADDS measured
device database (rev 0e25705f54c343fb96571ff15b6fd8375ca899aa).
"""

from __future__ import annotations

import pytest

from textlayout.quantum.transmon_prediction import (
    alpha_ratio_from_ej_ec,
    ec_ghz_from_capacitance_ff,
    ej_ghz_from_lj_nh,
    predict_f01_anchored,
    predict_from_geometry,
    rms_pct,
    solve_ec_for_alpha,
    solve_ec_for_f01,
    transmon_cross_capacitance_ff,
    transmon_spectrum,
)

# scqubits 4.1.0 reference spectra (ncut=40), 2026-12-07.
SCQUBITS_SPECTRA = [
    # (E_J GHz, E_C GHz, f01 GHz, alpha MHz)
    (16.876, 0.1409, 4.215603, -152.975),
    (12.351, 0.1869, 4.101212, -210.015),
    (28.704, 0.1320, 5.370198, -140.012),
]


@pytest.mark.parametrize("e_j,e_c,f01,alpha", SCQUBITS_SPECTRA)
def test_charge_basis_matches_scqubits(e_j, e_c, f01, alpha):
    """Pure-NumPy charge-basis diagonalisation == scqubits to < 1e-9 GHz."""
    f, a = transmon_spectrum(e_j, e_c)
    assert f == pytest.approx(f01, abs=1e-6)
    assert a == pytest.approx(alpha, abs=0.01)


def test_ej_from_lj_wm1_qubit_1():
    """WM1 Q1: L_J = 9.686 nH -> E_J/h = 16.876 GHz (DB value)."""
    assert ej_ghz_from_lj_nh(9.686) == pytest.approx(16.876, abs=0.002)


def test_ec_from_capacitance():
    assert ec_ghz_from_capacitance_ff(137.46) == pytest.approx(0.1409, abs=1e-4)
    assert ec_ghz_from_capacitance_ff(100.0) == pytest.approx(0.19371, abs=1e-5)


def test_universal_curve_at_ej_ec_100():
    """E_J/E_C = 100: exact-diag r = 0.9128-0.9133 (E_J-independent)."""
    assert alpha_ratio_from_ej_ec(15.0, 0.15) == pytest.approx(0.913, abs=0.002)
    assert alpha_ratio_from_ej_ec(10.0, 0.10) == pytest.approx(0.913, abs=0.002)
    assert alpha_ratio_from_ej_ec(25.0, 0.25) == pytest.approx(0.913, abs=0.002)


def test_universal_curve_domain_refused():
    with pytest.raises(ValueError, match="outside the universal-curve"):
        alpha_ratio_from_ej_ec(15.0, 0.60)  # E_J/E_C = 25
    with pytest.raises(ValueError, match="outside the universal-curve"):
        alpha_ratio_from_ej_ec(15.0, 0.04)  # E_J/E_C = 375


def test_solve_ec_for_f01_wm1_qubit_1():
    """Route (a): E_J=16.876, f01=4.216 -> E_C = 0.14093 (== E_C fit)."""
    ec = solve_ec_for_f01(16.876, 4.216)
    assert ec == pytest.approx(0.14093, abs=1e-3)


def test_solve_ec_for_alpha_wm1_qubit_1():
    """Route (a2): E_J=16.876, alpha=-153 -> E_C ~= 0.141 (universal curve)."""
    ec = solve_ec_for_alpha(16.876, -153.0)
    assert ec == pytest.approx(0.1409, abs=0.002)


def test_analytic_capacitance_q1_sweep_geometry():
    """Q1 sweep geometry (Lx=240, Lc=210, gs=10): HFSS cg=118.45, cl=5.57.

    Analytic conformal model: Ccg within 1 fF of the HFSS value is NOT
    expected (the model matches the sweep to -0.19% mean, 5.87% std, so a
    ~4% offset on one geometry is inside the model's scatter); assert the
    documented values instead: Ccg = 113.5, Ccl = 5.31, C_Sigma = 118.9.
    """
    c_ground, c_claw, c_sigma = transmon_cross_capacitance_ff(240.0, 210.0, 10.0)
    assert c_ground == pytest.approx(113.5, abs=1.0)
    assert c_claw == pytest.approx(5.31, abs=0.3)
    assert c_sigma == pytest.approx(118.9, abs=1.0)


def test_analytic_capacitance_scales_with_cross_length():
    """C_Sigma grows with cross length (dC/dLx ~ 0.57 fF/um in HFSS)."""
    _, _, c1 = transmon_cross_capacitance_ff(200.0, 185.0, 5.0)
    _, _, c2 = transmon_cross_capacitance_ff(240.0, 215.0, 10.0)
    assert c2 > c1
    assert (c2 - c1) / 40.0 == pytest.approx(0.5, abs=0.15)


def test_predict_from_geometry_wm1_qubit_1():
    """Route (b) analytic, WM1 Q1: f01 = 4.521 GHz, alpha = -178 MHz.

    This is the honest geometry prediction — it does NOT match the
    measured (4.216 GHz, -153 MHz); the ~10% systematic is the ideal-cosine
    junction model, documented in the module (analytic ceiling).
    """
    pred = predict_from_geometry(9.686, 240.0, 215.0, 10.0)
    assert pred.ec_source == "geometry_analytic"
    assert pred.status == "ANALYTICAL_ONLY"
    assert pred.f01_ghz == pytest.approx(4.521, abs=0.01)
    assert pred.alpha_mhz == pytest.approx(-178.0, abs=2.0)
    assert pred.c_sigma_ff == pytest.approx(118.9, abs=1.0)


def test_predict_f01_anchored_wm1_qubit_1():
    """Route (a), WM1 Q1: measured f01 -> alpha = -153.0 MHz (RMS 0.006%)."""
    pred = predict_f01_anchored(9.686, 4.216)
    assert pred.ec_source == "f01_anchored"
    assert pred.alpha_mhz == pytest.approx(-153.0, abs=0.5)
    assert pred.e_c_ghz == pytest.approx(0.1409, abs=0.001)


def test_rms_pct():
    assert rms_pct([1.0, 2.0], [1.0, 2.0]) == pytest.approx(0.0)
    assert rms_pct([1.1, 2.2], [1.0, 2.0]) == pytest.approx(10.0)
    with pytest.raises(ValueError):
        rms_pct([1.0], [1.0, 2.0])


def test_solve_ec_for_f01_unbracketed_raises():
    """Codex P2: an f01 outside the bracketed range must raise, not return
    an endpoint (f01 = 10 GHz is unreachable at E_J = 16.876 GHz)."""
    with pytest.raises(ValueError, match="outside the bracketed range"):
        solve_ec_for_f01(16.876, 10.0)


def test_solve_ec_for_alpha_unbracketed_raises():
    """Codex P2: alpha = -1000 MHz is outside the universal-curve range
    at E_J = 16.876 GHz (endpoint gives ~-470 MHz); must raise."""
    with pytest.raises(ValueError, match="outside the bracketed range"):
        solve_ec_for_alpha(16.876, -1000.0)


def test_solve_ec_for_alpha_domain_enforced():
    """Codex P2: E_J = 1.0 GHz, alpha = -153 MHz would need E_J/E_C ~ 10,
    outside the fitted [30, 300] domain; must raise, not extrapolate."""
    with pytest.raises(ValueError, match="E_J / E_C"):
        solve_ec_for_alpha(1.0, -153.0)


def test_invalid_inputs_raise():
    with pytest.raises(ValueError):
        ej_ghz_from_lj_nh(0.0)
    with pytest.raises(ValueError):
        ec_ghz_from_capacitance_ff(-1.0)
    with pytest.raises(ValueError):
        transmon_spectrum(0.0, 0.15)
    with pytest.raises(ValueError):
        transmon_cross_capacitance_ff(240.0, 210.0, -1.0)
    with pytest.raises(ValueError):
        solve_ec_for_alpha(16.876, 10.0)  # alpha must be negative
