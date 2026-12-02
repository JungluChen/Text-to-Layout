"""Kinetic-inductance (L-square) corrections for analytic CPW / spiral models.

This module answers one question with numbers, not adjectives: how large is
the error the project makes by treating superconducting films as perfect
electric conductors (PEC, ``L□ = 0``), for the geometries the project
actually ships? It is the analytic companion to register items C1/C5.

Formulas (all first-principles, standard library only)
-----------------------------------------------------
- Surface inductance per square of a film of thickness ``d`` (Park et al.,
  npj Quantum Inf. (2026), Eq. (1), "KICQ", P8)::

      L□ = μ0 · λeff · coth(d / λeff)

  Thin-film limit (``d << λeff``): ``L□ → μ0 λeff² / d``. Thick-film limit
  (``d >> λeff``): ``L□ → μ0 λeff``. The Mattis-Bardeen dirty-limit form
  ``L□ = ħ R□ / (π Δ0)`` with ``Δ0 = 1.764 kB Tc`` is the thin-film limit
  of the same expression; the two routes agree to ~3% on the P8 films,
  and diverge (as they must) once ``d > λeff``.
- Effective penetration depth at ``T ≈ 0`` in the dirty limit (P8 Eq. (2)
  with Zimmermann ``σ2 = π Δ0 σn / (ħ ω)``)::

      λeff = √(ħ / (π μ0 Δ0 σn))

  independent of frequency.
- CPW: kinetic inductance per unit length is ``Lk' = L□ / w`` on the
  centre strip (Barends et al. 2008; the project legacy ``cpw.py`` uses
  the same form). With geometric ``L' = Z0 / vp``, the kinetic
  participation is ``α = Lk' / (L' + Lk')``; at fixed capacitance the
  frequency shifts by ``δf/f = √(1 − α) − 1 ≈ −α/2`` and ``Z0`` shifts
  by ``δZ0/Z0 = 1/√(1 − α) − 1 ≈ +α/2``. A λ/4 resonator of PEC length
  ``L`` must shorten to ``L·√(1 − α)`` to hold its frequency.
- Spiral / meander: ``Lk = L□ · N□`` with ``N□ = length / width``;
  ``δL/L = Lk / Lgeo`` and, in an LC resonator, ``δf/f ≈ −δL / (2L)``.

Calibration (derived, NOT quoted by P8 — P8 states no per-square value)
------------------------------------------------------------------------
The three ``P8_*`` constants below are *derived* from film parameters
P8 publishes (Tc, σn, thickness) through the formulas above. They are
calibration points for the correction scale, not measurements of any
project film, and must never be frozen as "the project's L□":

- Two-qubit device (35 nm Nb on sapphire): Tc = 7.47 K,
  σn = 1.15e7 S/m → λeff ≈ 113 nm, L□ ≈ 0.47 pH/sq (coth 0.473,
  Mattis-Bardeen thin-film 0.458). Consistency check: P8 Table I has
  the readout resonators at PEC +12.6% frequency error, i.e. α ≈ 21%;
  with L□ = 0.47 pH/sq that implies a centre-strip width of ≈ 4.5 µm
  (centre strip only) — a plausible narrow CPW, and the Fig. 1e
  100 nm Nb case independently implies ≈ 3.4 µm. The paper's main text
  does not state the CPW widths, so this is an order-of-magnitude
  consistency check, not a measurement of the width.
- Eight-qubit device (35 nm Nb, separate wafer): Tc = 8.24 K,
  RRR = 3.84 → L□ ≈ 0.26 pH/sq, assuming the same room-temperature
  resistivity as the two-qubit wafer (P8 does not publish ρ(300 K) for
  this wafer; the assumption is stated, not hidden).
- Fig. 1e (100 nm Nb, σn = 5.5e7 S/m, Tc = 9.2 K): L□ ≈ 0.060 pH/sq
  (coth form). The thin-film Mattis-Bardeen form gives 0.027 pH/sq
  here — wrong by 2×, because d = 100 nm > λeff ≈ 47 nm. This is why
  the coth form, not the thin-film form, is the general one.

Project Stack A (M1 Nb, 180 nm) has NO measured film data in the repo.
Literature sputtered-Nb assumptions (ρn = 2–7e-8 Ω·m, Tc = 8.5–9.2 K)
give L□ ≈ 0.06–0.13 pH/sq (representative 0.10). That range happens to
contain the legacy placeholder 0.10 pH/sq — it does NOT validate the
placeholder as a measurement, and the placeholder must still never be
cited as one (see ``docs/design/materials-stack-v1.md``).

Scope and defaults
-------------------
- The switch is ``L□`` itself: ``0.0 pH/sq`` means PEC / OFF, which is
  the frozen default (materials-stack v1). Any nonzero value must be
  accompanied by its source (measured film data, or a cited paper value
  for that exact film).
- This module only *estimates* the correction. It does not change any
  generator output, and it does not model the EM-layer impedance
  boundary condition (Palace IBC) — that is a follow-up.
- The ground planes' share of ``Lk'`` is not included: the numbers
  below are centre-strip-only lower bounds for a CPW. For the project
  geometries the ground share is a ≤ ~30% correction to ``Lk'``
  (current spreads in the grounds), which does not change any verdict
  here; it is recorded as a follow-up, not silently folded in.
- Warning threshold: ``α > 1%`` ⇔ ``|δf/f| > 0.5%``, i.e. the correction
  consumes the whole Tier-0 frequency budget (report §5.4). A PEC
  result on a geometry above this line must carry the warning.

This module imports only the standard library, so the pure-physics tests
run without gdsfactory, KLayout, or any solver installed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

HBAR_J_S = 1.054571817e-34
BOLTZMANN_J_K = 1.380649e-23
ELEMENTARY_CHARGE_C = 1.602176634e-19
MU0_H_PER_M = 4.0e-7 * math.pi
SPEED_OF_LIGHT_M_PER_S = 299792458.0
BCS_GAP_FACTOR = 1.764

#: Switch default: PEC, kinetic inductance OFF (frozen, materials-stack v1).
KINETIC_DEFAULT_LSQ_PH = 0.0
#: Warn when the kinetic participation exceeds this: |δf/f| > 0.5% (Tier-0).
KINETIC_WARN_ALPHA = 0.01

# --- P8 film parameters as published (inputs to the derivation) ----------
P8_TWO_QUBIT_TC_K = 7.47
P8_TWO_QUBIT_SIGMA_N_S_PER_M = 1.15e7
P8_TWO_QUBIT_THICKNESS_NM = 35.0
P8_EIGHT_QUBIT_TC_K = 8.24
P8_EIGHT_QUBIT_RRR = 3.84
P8_EIGHT_QUBIT_THICKNESS_NM = 35.0
P8_FIG1E_TC_K = 9.2
P8_FIG1E_SIGMA_N_S_PER_M = 5.5e7
P8_FIG1E_THICKNESS_NM = 100.0


def superconducting_gap_mev(tc_k: float) -> float:
    """BCS zero-temperature gap ``Δ0 = 1.764 kB Tc`` in meV."""
    if tc_k <= 0.0:
        raise ValueError(f"tc_k must be positive, got {tc_k}")
    return BCS_GAP_FACTOR * BOLTZMANN_J_K * tc_k / ELEMENTARY_CHARGE_C * 1e3


def lambda_eff_nm(*, sigma_n_s_per_m: float, tc_k: float) -> float:
    """Dirty-limit effective penetration depth ``λeff`` in nm at ``T ≈ 0``.

    ``λeff = √(ħ / (π μ0 Δ0 σn))`` (P8 Eq. (2) with Zimmermann
    ``σ2 = π Δ0 σn / (ħ ω)``); frequency-independent.
    """
    if sigma_n_s_per_m <= 0.0:
        raise ValueError(f"sigma_n_s_per_m must be positive, got {sigma_n_s_per_m}")
    delta0_j = superconducting_gap_mev(tc_k) * 1e-3 * ELEMENTARY_CHARGE_C
    return math.sqrt(HBAR_J_S / (math.pi * MU0_H_PER_M * delta0_j * sigma_n_s_per_m)) * 1e9


def sheet_lsq_coth_ph(*, lambda_eff_nm: float, thickness_nm: float) -> float:
    """Sheet kinetic inductance in pH/sq from ``L□ = μ0 λeff coth(d/λeff)``.

    This is P8 Eq. (1) rewritten as a surface inductance (``Zs = iωL□``);
    it is the general form, valid for ``d`` on either side of ``λeff``.
    """
    if lambda_eff_nm <= 0.0:
        raise ValueError(f"lambda_eff_nm must be positive, got {lambda_eff_nm}")
    if thickness_nm <= 0.0:
        raise ValueError(f"thickness_nm must be positive, got {thickness_nm}")
    lam = lambda_eff_nm * 1e-9
    thickness = thickness_nm * 1e-9
    return MU0_H_PER_M * lam / math.tanh(thickness / lam) * 1e12


def sheet_lsq_mb_ph(*, sheet_resistance_ohm: float, tc_k: float) -> float:
    """Thin-film Mattis-Bardeen ``L□ = ħ R□ / (π Δ0)`` in pH/sq.

    Valid only for ``d << λeff``; use :func:`sheet_lsq_coth_ph` otherwise
    (the Fig. 1e 100 nm Nb case shows a 2× error from this form).
    """
    if sheet_resistance_ohm <= 0.0:
        raise ValueError(f"sheet_resistance_ohm must be positive, got {sheet_resistance_ohm}")
    delta0_j = superconducting_gap_mev(tc_k) * 1e-3 * ELEMENTARY_CHARGE_C
    return HBAR_J_S * sheet_resistance_ohm / (math.pi * delta0_j) * 1e12


def p8_two_qubit_lsq_ph() -> float:
    """Derived L□ for the P8 two-qubit film (35 nm Nb, Tc = 7.47 K).

    From the published σn = 1.15e7 S/m via the coth form. DERIVED, not
    quoted by P8; see the module docstring.
    """
    lam = lambda_eff_nm(
        sigma_n_s_per_m=P8_TWO_QUBIT_SIGMA_N_S_PER_M, tc_k=P8_TWO_QUBIT_TC_K
    )
    return sheet_lsq_coth_ph(lambda_eff_nm=lam, thickness_nm=P8_TWO_QUBIT_THICKNESS_NM)


def p8_eight_qubit_lsq_ph(*, rho_300k_ohm_m: float = 2.30 / 1.15e7) -> float:
    """Derived L□ for the P8 eight-qubit film (35 nm Nb, Tc = 8.24 K).

    P8 publishes Tc and RRR = 3.84 but not ρ(300 K) for this wafer, so
    the two-qubit wafer's ρ(300 K) = 2.30/1.15e7 Ω·m is assumed; the
    default is that assumption made explicit, and callers may override
    it. DERIVED, not quoted by P8.
    """
    if rho_300k_ohm_m <= 0.0:
        raise ValueError(f"rho_300k_ohm_m must be positive, got {rho_300k_ohm_m}")
    sigma_n = P8_EIGHT_QUBIT_RRR / rho_300k_ohm_m
    lam = lambda_eff_nm(sigma_n_s_per_m=sigma_n, tc_k=P8_EIGHT_QUBIT_TC_K)
    return sheet_lsq_coth_ph(lambda_eff_nm=lam, thickness_nm=P8_EIGHT_QUBIT_THICKNESS_NM)


def p8_fig1e_lsq_ph() -> float:
    """Derived L□ for the P8 Fig. 1e film (100 nm Nb, σn = 5.5e7 S/m)."""
    lam = lambda_eff_nm(sigma_n_s_per_m=P8_FIG1E_SIGMA_N_S_PER_M, tc_k=P8_FIG1E_TC_K)
    return sheet_lsq_coth_ph(lambda_eff_nm=lam, thickness_nm=P8_FIG1E_THICKNESS_NM)


@dataclass(frozen=True)
class CPWKineticCorrection:
    """Kinetic-inductance correction for one CPW cross-section."""

    lk_per_length_nh_per_m: float
    lm_per_length_nh_per_m: float
    alpha: float
    freq_shift_rel: float
    z0_shift_rel: float


def cpw_kinetic_correction(
    *,
    lsq_ph: float,
    center_width_um: float,
    z0_ohm: float,
    eps_eff: float,
) -> CPWKineticCorrection:
    """CPW correction for a given ``L□`` (centre strip only, lower bound).

    ``Lk' = L□ / w``; ``L' = Z0 / vp`` with ``vp = c / √εeff``.
    ``α = Lk' / (L' + Lk')``; ``δf/f = √(1 − α) − 1`` at fixed length;
    ``δZ0/Z0 = 1/√(1 − α) − 1``.
    """
    if lsq_ph < 0.0:
        raise ValueError(f"lsq_ph must be non-negative, got {lsq_ph}")
    if center_width_um <= 0.0:
        raise ValueError(f"center_width_um must be positive, got {center_width_um}")
    if z0_ohm <= 0.0:
        raise ValueError(f"z0_ohm must be positive, got {z0_ohm}")
    if eps_eff <= 0.0:
        raise ValueError(f"eps_eff must be positive, got {eps_eff}")
    vp = SPEED_OF_LIGHT_M_PER_S / math.sqrt(eps_eff)
    lm = z0_ohm / vp
    lk = lsq_ph * 1e-12 / (center_width_um * 1e-6)
    alpha = lk / (lm + lk) if (lm + lk) > 0.0 else 0.0
    return CPWKineticCorrection(
        lk_per_length_nh_per_m=lk * 1e9,
        lm_per_length_nh_per_m=lm * 1e9,
        alpha=alpha,
        freq_shift_rel=math.sqrt(1.0 - alpha) - 1.0,
        z0_shift_rel=1.0 / math.sqrt(1.0 - alpha) - 1.0,
    )


@dataclass(frozen=True)
class SpiralKineticCorrection:
    """Kinetic-inductance correction for one spiral/meander inductor."""

    lk_nh: float
    inductance_shift_rel: float
    freq_shift_rel: float


def spiral_kinetic_correction(
    *,
    lsq_ph: float,
    n_squares: float,
    geometric_inductance_nh: float,
) -> SpiralKineticCorrection:
    """Spiral correction: ``Lk = L□ · N□``; ``δL/L = Lk / Lgeo``.

    The frequency shift is the LC-resonator value ``δf/f ≈ −δL/(2L)``,
    exact to first order in ``Lk/Lgeo``.
    """
    if lsq_ph < 0.0:
        raise ValueError(f"lsq_ph must be non-negative, got {lsq_ph}")
    if n_squares <= 0.0:
        raise ValueError(f"n_squares must be positive, got {n_squares}")
    if geometric_inductance_nh <= 0.0:
        raise ValueError(
            f"geometric_inductance_nh must be positive, got {geometric_inductance_nh}"
        )
    lk_nh = lsq_ph * n_squares / 1000.0
    shift = lk_nh / geometric_inductance_nh
    return SpiralKineticCorrection(
        lk_nh=lk_nh,
        inductance_shift_rel=shift,
        freq_shift_rel=-0.5 * shift,
    )


def resonator_length_with_kinetic(length_um: float, alpha: float) -> float:
    """λ/4 length that holds the PEC frequency once kinetic inductance is on.

    ``L_kin = L_PEC · √(1 − α)``: the extra series inductance lowers the
    frequency, so the resonator must shorten by ``≈ α/2``.
    """
    if length_um <= 0.0:
        raise ValueError(f"length_um must be positive, got {length_um}")
    if not 0.0 <= alpha < 1.0:
        raise ValueError(f"alpha must be in [0, 1), got {alpha}")
    return length_um * math.sqrt(1.0 - alpha)


def kinetic_warning_needed(alpha: float, *, threshold: float = KINETIC_WARN_ALPHA) -> bool:
    """True when a PEC result on this geometry must carry a warning.

    Default threshold ``α > 1%`` ⇔ ``|δf/f| > 0.5%``, the whole Tier-0
    frequency budget (report §5.4).
    """
    if not 0.0 <= alpha < 1.0:
        raise ValueError(f"alpha must be in [0, 1), got {alpha}")
    if not 0.0 < threshold < 1.0:
        raise ValueError(f"threshold must be in (0, 1), got {threshold}")
    return alpha > threshold
