"""First-principles verification of generator outputs.

Hand values (independently derived, see DIAGNOSIS.md of the 05 example):
eps_r = 11.9, f = 6.0 GHz, w = 10 um, gap = 6 um:

- eps_eff = (1 + 11.9) / 2 = 6.45
- v_p = c / sqrt(6.45) = 1.18043e8 m/s
- L = v_p / (4 f) = 4918.465 um (spec stores 4918.4652 um)
- Z0 = (30 pi / sqrt(eps_eff)) * K(k') / K(k), k = 10/22 = 0.454545,
  = 50.04 ohm (scikit-rf finite-substrate: 50.0083 ohm, +0.06%)

Each test records the computed difference between the independent
re-derivation and the generator value; the tolerances are stated in
``textlayout.verification.first_principles`` and repeated at each call
site below.
"""

from __future__ import annotations

import math

import pytest

from textlayout.generators.cpw import CPWGenerator
from textlayout.generators.idc import IDCGenerator
from textlayout.generators.resonator import QuarterWaveResonatorGenerator
from textlayout.models import LayerInfo, Technology
from textlayout.research.formulas import cpw_skrf_z0, cpw_z0, idc_capacitance_pf
from textlayout.schemas.dsl import CPWSpec, IDCSpec, QuarterWaveResonatorSpec
from textlayout.verification.first_principles import (
    FirstPrinciplesMismatch,
    TOL_Z0_REL,
    check_cpw,
    check_idc,
    check_quarter_wave_resonator,
    cpw_eps_eff,
    cpw_phase_velocity_m_per_s,
    elliptic_k,
    quarter_wave_length_um,
    verify_cpw,
    verify_idc,
    verify_quarter_wave_resonator,
)
from textlayout.verification.first_principles import (
    cpw_z0 as fp_cpw_z0,
)
from textlayout.verification.first_principles import (
    idc_capacitance_pf as fp_idc_capacitance_pf,
)

EPS_R = 11.9
SILICON = Technology(
    name="generic_2metal",
    layers={"M1": LayerInfo("M1", 1)},
    substrate_epsilon_r=EPS_R,
)


def test_eps_eff_hand_value() -> None:
    assert cpw_eps_eff(EPS_R) == pytest.approx(6.45, rel=1e-12)


def test_phase_velocity_hand_value() -> None:
    v_p = cpw_phase_velocity_m_per_s(6.45)
    # Hand value: c / sqrt(6.45) = 1.18043e8 m/s.
    assert v_p == pytest.approx(1.18043e8, rel=1e-5)
    assert v_p == pytest.approx(299_792_458.0 / math.sqrt(6.45), rel=1e-12)


def test_quarter_wave_length_hand_value() -> None:
    length = quarter_wave_length_um(6.0, 6.45)
    # Hand value: 118043165 / (4 * 6e9) m = 4918.465 um.
    assert length == pytest.approx(4918.465, rel=1e-6)
    assert length == pytest.approx(4918.4652, rel=1e-6)


def test_z0_exact_elliptic_vs_hilberg_and_hand_value() -> None:
    z0_exact, eps_eff = fp_cpw_z0(10.0, 6.0, EPS_R)
    assert eps_eff == pytest.approx(6.45, rel=1e-12)
    # Hand value from the Hilberg evaluation in DIAGNOSIS.md: 50.04 ohm.
    assert z0_exact == pytest.approx(50.04, rel=1e-3)
    # The generator's Hilberg implementation must agree with the exact
    # elliptic-integral evaluation to the Hilberg error bound (< 8e-6).
    z0_hilberg, _ = cpw_z0(10.0, 6.0, EPS_R)
    assert z0_exact == pytest.approx(z0_hilberg, rel=1e-5)
    # Record the actual difference for the report.
    assert abs(z0_exact - z0_hilberg) < 1e-5


def test_z0_scikit_rf_finite_substrate_agrees_within_tolerance() -> None:
    """scikit-rf's finite-substrate model differs by ~0.06% — inside the 2% band (TOL_Z0_REL)."""
    estimate = cpw_skrf_z0(10.0, 6.0, EPS_R)
    if estimate is None:
        pytest.skip("scikit-rf not installed")
    z0_skrf, eps_skrf = estimate
    z0_exact, _ = fp_cpw_z0(10.0, 6.0, EPS_R)
    assert z0_skrf == pytest.approx(50.0083, rel=1e-4)
    assert abs(z0_skrf - z0_exact) / z0_exact < TOL_Z0_REL
    assert eps_skrf == pytest.approx(6.449543, rel=1e-6)


def test_elliptic_k_against_known_values() -> None:
    # K(0) = pi/2; K(1/sqrt(2)) = 1.854074677301372.
    assert elliptic_k(0.0) == pytest.approx(math.pi / 2, rel=1e-12)
    assert elliptic_k(1.0 / math.sqrt(2.0)) == pytest.approx(1.854074677301372, rel=1e-12)


def test_cpw_generator_matches_first_principles() -> None:
    """CPW generator metadata (Z0, eps_eff) vs independent re-derivation."""
    params = CPWSpec(
        center_width_um=10.0, gap_um=6.0, length_um=1000.0, ground_width_um=50.0
    )
    geometry = CPWGenerator().generate(params, SILICON, (0.0, 0.0))
    checks = check_cpw(
        10.0,
        6.0,
        EPS_R,
        z0_ohm=float(geometry.metadata["estimated_z0_ohm"]),
        eps_eff=float(geometry.metadata["effective_permittivity"]),
    )
    assert len(checks) == 2
    for check in checks:
        assert check.passed, check.describe()
    # Record the computed differences (also asserted tight for the report).
    z0_check = next(c for c in checks if c.quantity == "cpw_z0")
    eps_check = next(c for c in checks if c.quantity == "cpw_eps_eff")
    assert eps_check.rel_diff < 1e-4  # scikit-rf finite-substrate + 4-decimal storage
    assert z0_check.rel_diff < TOL_Z0_REL  # scikit-rf vs exact-elliptic modelling gap


def test_resonator_05_length_matches_first_principles() -> None:
    """05 spec length (4918.4652 um) vs lambda/4 re-derived from eps_r and f."""
    params = QuarterWaveResonatorSpec(
        center_width_um=10.0,
        gap_um=6.0,
        length_um=4918.4652,
        coupling_gap_um=4.0,
    )
    geometry = QuarterWaveResonatorGenerator().generate(params, SILICON, (0.0, 0.0))
    checks = check_quarter_wave_resonator(
        float(params.length_um),
        6.0,
        EPS_R,
        eps_eff=float(geometry.metadata["effective_permittivity"]),
    )
    assert len(checks) == 2
    for check in checks:
        assert check.passed, check.describe()
    length_check = next(c for c in checks if c.quantity == "quarter_wave_length")
    assert length_check.computed == pytest.approx(4918.4652, rel=1e-6)
    assert length_check.abs_diff < 1e-4  # um; spec rounding only


def test_idc_generator_matches_first_principles() -> None:
    """IDC generator capacitance vs an independent Bahl/Alley evaluation."""
    params = IDCSpec(
        finger_pairs=22,
        finger_width_um=4.0,
        gap_um=2.0,
        overlap_um=250.0,
        bus_width_um=25.0,
    )
    geometry = IDCGenerator().generate(params, SILICON, (0.0, 0.0))
    stored = float(geometry.metadata["estimated_capacitance_pf"])
    # Independent re-implementation: (7.45) * 0.025 cm * ((44-3)*0.089 + 0.10).
    assert fp_idc_capacitance_pf(22, 250.0, EPS_R) == pytest.approx(0.69825125, rel=1e-9)
    checks = check_idc(22, 250.0, EPS_R, capacitance_pf=stored)
    assert len(checks) == 1
    assert checks[0].passed, checks[0].describe()
    assert checks[0].rel_diff < 1e-4  # generator stores capacitance rounded to 4 decimals
    # The generator's own formulas module must agree with the independent
    # implementation as well (same closed form, separate code path).
    assert idc_capacitance_pf(22, 250.0, EPS_R) == pytest.approx(
        fp_idc_capacitance_pf(22, 250.0, EPS_R), rel=1e-12
    )


def test_verify_functions_raise_loudly_on_mismatch() -> None:
    with pytest.raises(FirstPrinciplesMismatch, match="cpw_z0"):
        verify_cpw(10.0, 6.0, EPS_R, z0_ohm=75.0)
    with pytest.raises(FirstPrinciplesMismatch, match="quarter_wave_length"):
        verify_quarter_wave_resonator(4000.0, 6.0, EPS_R)
    with pytest.raises(FirstPrinciplesMismatch, match="idc_capacitance"):
        verify_idc(22, 250.0, EPS_R, capacitance_pf=0.6)
    # And the passing paths return their checks.
    assert verify_cpw(10.0, 6.0, EPS_R, z0_ohm=50.04, eps_eff=6.45)
    assert verify_quarter_wave_resonator(4918.4652, 6.0, EPS_R, eps_eff=6.45)
    assert verify_idc(22, 250.0, EPS_R, capacitance_pf=0.69825125)
