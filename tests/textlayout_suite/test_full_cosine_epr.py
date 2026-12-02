"""Full-cosine EPR branch: P7 fluxonium case, error curve, switch rule.

Reference values come from two independent sources, neither of which is the
module under test:

- ``GOLD``: real-space grid diagonalisation of
  ``H = -4 E_C d^2/dphi^2 + (E_L/2) phi^2 - E_J cos(phi - phi_ext)``
  (801-point grid, phi in [-4pi, 4pi]; 801-vs-1601-point drift < 5e-4 GHz).
  Independent of the Fock construction — different basis, different
  discretisation.
- ``PAPER``: Yilmaz et al., arXiv:2411.15039, Sec. IV text anchors
  ("qubit frequency shifts smoothly from around 5 GHz down to around
  300 MHz"). These are loose text descriptions of Fig. 3b, not precise
  numbers — the precise measured traces live in the 4TU dataset
  (doi:10.4121/833e20fb-9863-4d0d-828a-d2ec44108e12). The tight assertions
  below are therefore against GOLD; the PAPER anchors only get loose bands.

P7 parameters (Sec. III-IV): E_C/(2pi) = 0.943 GHz (Q3D capacitance
matrix), E_J/(2pi) = 4.028 GHz and E_L/(2pi) = 0.775 GHz (fitted to the
measured f01 at zero flux and at half a flux quantum), C_J = 0.72 fF,
Fock cutoff 30 states/mode. EPR phi_zpf of the qubit mode (Eq. 12):
(2 E_C / (E_J + E_L)) ** 1/4 = 0.7916, participation p = 0.8386.
"""

from __future__ import annotations

import math

import pytest

from textlayout.quantum.full_cosine import (
    PHI_ZPF_SWITCH,
    analyze_junction,
    fourth_order_f01_ghz,
    full_cosine_spectrum,
    phi_zpf_single_mode,
    select_epr_branch,
)

# P7 fluxonium parameters (GHz).
EC_P7 = 0.943
EJ_P7 = 4.028
EL_P7 = 0.775

# Independent grid-diagonalisation gold values (GHz), see module docstring.
GOLD_F01_ZERO_FLUX = 5.1071
GOLD_F01_HALF_FLUX = 0.3565


def _rel_err(value: float, reference: float) -> float:
    return (value - reference) / reference


def test_p7_zero_flux_full_cosine_matches_grid_gold():
    result = full_cosine_spectrum(EC_P7, EJ_P7, EL_P7, phi_ext_rad=0.0)
    assert result.branch == "full_cosine"
    assert result.phi_zpf == pytest.approx(0.7916, abs=1e-3)
    assert _rel_err(result.f01_ghz, GOLD_F01_ZERO_FLUX) == pytest.approx(0.0, abs=1e-3)
    assert result.convergence_drift_rel is not None and result.convergence_drift_rel < 1e-3


def test_p7_half_flux_full_cosine_matches_grid_gold():
    result = full_cosine_spectrum(EC_P7, EJ_P7, EL_P7, phi_ext_rad=math.pi)
    assert result.branch == "full_cosine"
    assert _rel_err(result.f01_ghz, GOLD_F01_HALF_FLUX) == pytest.approx(0.0, abs=1e-3)
    assert result.convergence_drift_rel is not None and result.convergence_drift_rel < 1e-3


def test_p7_frequencies_match_paper_text_anchors_loosely():
    # "around 5 GHz" at zero flux, "around 300 MHz" at half flux (Sec. IV).
    # Loose bands only — the precise measured traces are in the 4TU dataset.
    zero = full_cosine_spectrum(EC_P7, EJ_P7, EL_P7, phi_ext_rad=0.0)
    half = full_cosine_spectrum(EC_P7, EJ_P7, EL_P7, phi_ext_rad=math.pi)
    assert zero.f01_ghz == pytest.approx(5.0, rel=0.10)
    assert half.f01_ghz == pytest.approx(0.30, rel=0.25)


def test_p7_quartic_branch_fails_as_documented():
    # Zero flux: +2.38% (outside the 1% band). Half flux: +394% (catastrophic).
    zero = fourth_order_f01_ghz(EC_P7, EJ_P7, EL_P7, 0.0)
    half = fourth_order_f01_ghz(EC_P7, EJ_P7, EL_P7, math.pi)
    assert _rel_err(zero, GOLD_F01_ZERO_FLUX) == pytest.approx(0.0238, abs=0.002)
    assert _rel_err(half, GOLD_F01_HALF_FLUX) == pytest.approx(3.94, abs=0.05)


def test_full_cosine_matches_quartic_at_small_phi_zpf():
    # Transmon phi_zpf = 0.15 (project's transmon regime): the two branches
    # agree to 0.003% — the veto evidence for existing transmon geometries.
    e_c = 4.028 * 0.15**4 / 2.0
    full = full_cosine_spectrum(e_c, EJ_P7, 0.0, 0.0)
    fourth = fourth_order_f01_ghz(e_c, EJ_P7, 0.0, 0.0)
    assert abs(full.f01_ghz - fourth) / fourth < 1e-3
    # ... and both reproduce sqrt(8 E_J E_C) - E_C.
    assert fourth == pytest.approx(math.sqrt(8 * EJ_P7 * e_c) - e_c, rel=1e-9)


def test_switch_rule_threshold():
    assert PHI_ZPF_SWITCH == 0.3
    assert select_epr_branch(0.15) == "fourth_order"
    assert select_epr_branch(0.30) == "fourth_order"
    assert select_epr_branch(0.31) == "full_cosine"
    assert select_epr_branch(0.7916) == "full_cosine"
    # P7 case auto-selects full-cosine at both fluxes.
    assert analyze_junction(EC_P7, EJ_P7, EL_P7, 0.0).branch == "full_cosine"
    assert analyze_junction(EC_P7, EJ_P7, EL_P7, math.pi).branch == "full_cosine"
    # Transmon regime stays on the quartic branch.
    e_c = 4.028 * 0.15**4 / 2.0
    assert analyze_junction(e_c, EJ_P7, 0.0, 0.0).branch == "fourth_order"


def test_explicit_quartic_above_threshold_raises():
    with pytest.raises(ValueError, match="refusing quartic EPR"):
        analyze_junction(EC_P7, EJ_P7, EL_P7, 0.0, method="fourth_order")


def test_transmon_fock_construction_refused_at_large_phi_zpf():
    # E_L == 0, phi_zpf = 0.7: the Fock construction sees the multi-well
    # band structure; refuse instead of returning a tunnel splitting.
    e_c = 4.028 * 0.7**4 / 2.0
    assert phi_zpf_single_mode(e_c, EJ_P7, 0.0) == pytest.approx(0.7, abs=1e-9)
    with pytest.raises(ValueError, match="band structure"):
        full_cosine_spectrum(e_c, EJ_P7, 0.0, 0.0)


def test_fock_cutoff_convergence_p7():
    # P7 Sec. IV uses 30 states/mode; 20 vs 50 agree to < 0.01% at both fluxes.
    for phi_ext in (0.0, math.pi):
        low = full_cosine_spectrum(EC_P7, EJ_P7, EL_P7, phi_ext, fock_cutoff=20)
        high = full_cosine_spectrum(EC_P7, EJ_P7, EL_P7, phi_ext, fock_cutoff=50)
        assert abs(low.f01_ghz - high.f01_ghz) / high.f01_ghz < 1e-4
