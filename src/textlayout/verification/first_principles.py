"""First-principles verification of generator outputs.

This module re-derives the analytical quantities the generators claim —
CPW effective permittivity, characteristic impedance, quarter-wave length,
and IDC capacitance — from the cited closed forms, using an *independent*
implementation from the one the generators use:

- ``Z0`` here uses the **exact** complete elliptic integrals ``K(k)`` and
  ``K(k')`` evaluated by the arithmetic-geometric mean (AGM), while
  ``textlayout.research.formulas.cpw_z0`` uses Hilberg's closed-form
  approximation to the same ratio. Agreement between the two is therefore a
  real cross-check, not the same code agreeing with itself.
- The IDC capacitance re-implements the Bahl/Alley closed form from the
  cited paper (Bahl 2003, Ch. 2; Alley, IEEE Trans. MTT-18 (1970) 1028)
  instead of importing ``textlayout.research.formulas``.
- ``eps_eff`` and the quarter-wave length use the same textbook definitions
  as the generators (Simons 2001, Ch. 2: ``eps_eff = (1 + eps_r)/2`` for a
  thick substrate; ``L = v_p / (4 f)`` with ``v_p = c / sqrt(eps_eff)``), so
  those checks guard against wiring/rounding errors, not against the model
  itself. The model limits are stated in the module docstring of
  ``textlayout.research.formulas`` and are NOT re-validated here.

Tolerances (stated here and enforced in code)
--------------------------------------------
- ``eps_eff``: relative tolerance ``1e-4``. The re-derivation and the
  generator's thick-substrate formula agree to float precision, but the
  CPW generator prefers scikit-rf's finite-substrate Ghione/Naldi value
  when it is installed, which differs from ``(1 + eps_r)/2`` by ~0.007%
  at ``h = 500 um`` (6.449543 vs 6.45), and generators store eps_eff
  rounded to 4 decimals. The 1e-4 band covers both; a wrong ``eps_r``
  or a units error is orders of magnitude larger.
- ``Z0``: relative tolerance ``2e-2`` (2%). Unified acceptance tolerance
  for analytic-vs-EM Z0 agreement (frozen 2026-12-02, see
  ``docs/design/z0-tolerance-v1.md``): the research report recommends 2%
  (report §2.6) and the Tier-0/1/2 acceptance table sets Z0 ≤ 2%
  (report §5.4). It replaces the former 0.5% module band and the former 5%
  02-acceptance threshold, which disagreed by 10×. The Hilberg
  approximation the generator uses is accurate to <8e-6, and the CPW
  generator's preferred scikit-rf finite-substrate Ghione/Naldi model
  differs from the thick-substrate conformal-mapping value by only ~0.07%
  at ``w = 10 um, gap = 6 um, h = 500 um`` (50.008 vs 50.041 ohm), so the
  2% band still passes for modelling differences while still catching a
  wrong gap, a wrong ``eps_r``, or a units error. The committed 02 result
  (Z0 = 49.71253451171291 ohm, error −0.574931%) passes under 2%.
- Quarter-wave length: relative tolerance ``1e-6``. Spec lengths are stored
  rounded to 4 decimals (e.g. 4918.4652 um), so the check must tolerate
  ~1e-5 um of rounding, but nothing larger.
- IDC capacitance: relative tolerance ``1e-4``. Both sides evaluate the
  identical Bahl/Alley closed form, but the generator stores the value
  rounded to 4 decimals (for a ~0.7 pF device that alone is up to ~7e-5
  relative), so the band must cover storage rounding, not just float error.

Every ``verify_*`` function raises :class:`FirstPrinciplesMismatch` on
failure — a mismatch is a loud failure, never a warning. The ``check_*``
functions return the per-quantity records instead, for callers that need to
report the computed differences.

This module imports only the standard library, so the pure-physics tests
run without gdsfactory, KLayout, or any solver installed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

SPEED_OF_LIGHT_M_PER_S = 299_792_458.0

#: Relative tolerances, with the justification in the module docstring.
TOL_EPS_EFF_REL = 1e-4
TOL_Z0_REL = 2e-2
TOL_LENGTH_REL = 1e-6
TOL_IDC_REL = 1e-4

# Bahl interdigital-capacitor per-finger capacitance coefficients (pF/cm).
# I. J. Bahl, "Lumped Elements for RF and Microwave Circuits", Artech House,
# 2003, Ch. 2; after G. D. Alley, IEEE Trans. MTT-18 (1970) 1028.
# Re-stated here (not imported) so this check is independent of the
# generator's implementation of the same formula.
_IDC_A1_PF_PER_CM = 0.089  # interior fingers
_IDC_A2_PF_PER_CM = 0.10  # the two terminal fingers


class FirstPrinciplesMismatch(ValueError):
    """A generator output disagrees with its first-principles re-derivation."""


@dataclass(frozen=True)
class FirstPrinciplesCheck:
    """One re-derived quantity compared against a generator value."""

    quantity: str
    unit: str
    computed: float
    reference: float
    abs_diff: float
    rel_diff: float
    tolerance_rel: float
    passed: bool
    method: str

    def describe(self) -> str:
        return (
            f"{self.quantity}: computed {self.computed:.9g} {self.unit} vs "
            f"generator {self.reference:.9g} {self.unit} "
            f"(abs diff {self.abs_diff:.3g}, rel diff {self.rel_diff:.3g}, "
            f"tolerance {self.tolerance_rel:.3g}) -> "
            f"{'PASS' if self.passed else 'FAIL'} [{self.method}]"
        )


def _check(
    quantity: str,
    unit: str,
    *,
    computed: float,
    reference: float,
    tolerance_rel: float,
    method: str,
) -> FirstPrinciplesCheck:
    abs_diff = abs(computed - reference)
    rel_diff = abs_diff / abs(reference) if reference != 0 else abs_diff
    return FirstPrinciplesCheck(
        quantity=quantity,
        unit=unit,
        computed=computed,
        reference=reference,
        abs_diff=abs_diff,
        rel_diff=rel_diff,
        tolerance_rel=tolerance_rel,
        passed=rel_diff <= tolerance_rel,
        method=method,
    )


def _verify(checks: list[FirstPrinciplesCheck]) -> list[FirstPrinciplesCheck]:
    failures = [c for c in checks if not c.passed]
    if failures:
        detail = "; ".join(c.describe() for c in failures)
        raise FirstPrinciplesMismatch(
            "first-principles verification failed: " + detail
        )
    return checks


def elliptic_k(k: float) -> float:
    """Complete elliptic integral of the first kind, K(k), via the AGM.

    K(k) = pi / (2 * AGM(1, k')), k' = sqrt(1 - k^2). Exact to float
    precision; no approximation comparable to Hilberg's is involved.
    """
    if not 0.0 <= k < 1.0:
        raise ValueError(f"k must be in [0, 1), got {k}")
    a, b = 1.0, math.sqrt(1.0 - k * k)
    while abs(a - b) > 1e-15 * max(a, b):
        a, b = (a + b) / 2.0, math.sqrt(a * b)
    return math.pi / (2.0 * a)


def cpw_eps_eff(eps_r: float) -> float:
    """Effective permittivity of a CPW on a thick substrate: (1 + eps_r) / 2.

    R. N. Simons, "Coplanar Waveguide Circuits, Components, and Systems",
    Wiley, 2001, Ch. 2 (quasi-static, infinitely thick substrate).
    """
    if eps_r <= 0:
        raise ValueError(f"eps_r must be positive, got {eps_r}")
    return (1.0 + eps_r) / 2.0


def cpw_phase_velocity_m_per_s(eps_eff: float) -> float:
    """Phase velocity v_p = c / sqrt(eps_eff)."""
    if eps_eff <= 0:
        raise ValueError(f"eps_eff must be positive, got {eps_eff}")
    return SPEED_OF_LIGHT_M_PER_S / math.sqrt(eps_eff)


def cpw_z0(center_width_um: float, gap_um: float, eps_r: float) -> tuple[float, float]:
    """CPW characteristic impedance (ohm) and eps_eff, exact elliptic integrals.

    Z0 = (30*pi / sqrt(eps_eff)) * K(k') / K(k), k = w / (w + 2g).
    Simons (2001) Ch. 2; D. M. Pozar, "Microwave Engineering", Wiley.
    K is evaluated exactly (AGM) here, unlike the Hilberg approximation
    used by the generator path.
    """
    if center_width_um <= 0 or gap_um <= 0:
        raise ValueError("center width and gap must be positive")
    eps_eff = cpw_eps_eff(eps_r)
    k = center_width_um / (center_width_um + 2.0 * gap_um)
    z0 = (30.0 * math.pi / math.sqrt(eps_eff)) * (
        elliptic_k(math.sqrt(1.0 - k * k)) / elliptic_k(k)
    )
    return z0, eps_eff


def quarter_wave_length_um(frequency_ghz: float, eps_eff: float) -> float:
    """Quarter-wave resonator physical length (um): L = v_p / (4 f)."""
    if frequency_ghz <= 0:
        raise ValueError("frequency must be positive")
    v_p = cpw_phase_velocity_m_per_s(eps_eff)
    return v_p / (4.0 * frequency_ghz * 1e9) * 1e6


def idc_capacitance_pf(finger_pairs: int, overlap_um: float, eps_r: float) -> float:
    """Interdigital-capacitor capacitance (pF), Bahl/Alley closed form.

    C = (eps_re + 1) * l_cm * [(N - 3) * A1 + A2], N = 2 * finger_pairs,
    eps_re = (eps_r + 1) / 2, l = finger overlap length.
    Bahl (2003) Ch. 2; Alley, IEEE Trans. MTT-18 (1970) 1028.
    """
    if finger_pairs <= 0 or overlap_um <= 0:
        raise ValueError("finger_pairs and overlap must be positive")
    n_fingers = 2 * finger_pairs
    eps_re = (eps_r + 1.0) / 2.0
    l_cm = overlap_um * 1e-4
    return (eps_re + 1.0) * l_cm * (
        (n_fingers - 3) * _IDC_A1_PF_PER_CM + _IDC_A2_PF_PER_CM
    )


def check_cpw(
    center_width_um: float,
    gap_um: float,
    eps_r: float,
    *,
    z0_ohm: float | None = None,
    eps_eff: float | None = None,
) -> list[FirstPrinciplesCheck]:
    """Re-derive CPW eps_eff and Z0; compare against the given generator values."""
    computed_z0, computed_eps_eff = cpw_z0(center_width_um, gap_um, eps_r)
    checks: list[FirstPrinciplesCheck] = []
    if eps_eff is not None:
        checks.append(
            _check(
                "cpw_eps_eff",
                "",
                computed=computed_eps_eff,
                reference=eps_eff,
                tolerance_rel=TOL_EPS_EFF_REL,
                method="Simons thick-substrate (1+eps_r)/2",
            )
        )
    if z0_ohm is not None:
        checks.append(
            _check(
                "cpw_z0",
                "ohm",
                computed=computed_z0,
                reference=z0_ohm,
                tolerance_rel=TOL_Z0_REL,
                method="conformal mapping, exact K(k)/K(k') via AGM",
            )
        )
    return checks


def verify_cpw(
    center_width_um: float,
    gap_um: float,
    eps_r: float,
    *,
    z0_ohm: float | None = None,
    eps_eff: float | None = None,
) -> list[FirstPrinciplesCheck]:
    """Like :func:`check_cpw`, but raises :class:`FirstPrinciplesMismatch` on failure."""
    return _verify(
        check_cpw(center_width_um, gap_um, eps_r, z0_ohm=z0_ohm, eps_eff=eps_eff)
    )


def check_quarter_wave_resonator(
    length_um: float,
    frequency_ghz: float,
    eps_r: float,
    *,
    eps_eff: float | None = None,
) -> list[FirstPrinciplesCheck]:
    """Re-derive eps_eff and the lambda/4 length; compare against the given values."""
    computed_eps_eff = cpw_eps_eff(eps_r)
    computed_length = quarter_wave_length_um(frequency_ghz, computed_eps_eff)
    checks = [
        _check(
            "quarter_wave_length",
            "um",
            computed=computed_length,
            reference=length_um,
            tolerance_rel=TOL_LENGTH_REL,
            method="L = c / (4 f sqrt(eps_eff)), eps_eff = (1+eps_r)/2",
        )
    ]
    if eps_eff is not None:
        checks.append(
            _check(
                "cpw_eps_eff",
                "",
                computed=computed_eps_eff,
                reference=eps_eff,
                tolerance_rel=TOL_EPS_EFF_REL,
                method="Simons thick-substrate (1+eps_r)/2",
            )
        )
    return checks


def verify_quarter_wave_resonator(
    length_um: float,
    frequency_ghz: float,
    eps_r: float,
    *,
    eps_eff: float | None = None,
) -> list[FirstPrinciplesCheck]:
    """Like :func:`check_quarter_wave_resonator`, raising on mismatch."""
    return _verify(
        check_quarter_wave_resonator(
            length_um, frequency_ghz, eps_r, eps_eff=eps_eff
        )
    )


def check_idc(
    finger_pairs: int,
    overlap_um: float,
    eps_r: float,
    *,
    capacitance_pf: float | None = None,
) -> list[FirstPrinciplesCheck]:
    """Re-derive IDC capacitance (Bahl/Alley); compare against the given value."""
    computed = idc_capacitance_pf(finger_pairs, overlap_um, eps_r)
    if capacitance_pf is None:
        return []
    return [
        _check(
            "idc_capacitance",
            "pF",
            computed=computed,
            reference=capacitance_pf,
            tolerance_rel=TOL_IDC_REL,
            method="Bahl/Alley closed form (Bahl 2003 Ch. 2)",
        )
    ]


def verify_idc(
    finger_pairs: int,
    overlap_um: float,
    eps_r: float,
    *,
    capacitance_pf: float | None = None,
) -> list[FirstPrinciplesCheck]:
    """Like :func:`check_idc`, raising on mismatch."""
    return _verify(
        check_idc(finger_pairs, overlap_um, eps_r, capacitance_pf=capacitance_pf)
    )


__all__ = [
    "SPEED_OF_LIGHT_M_PER_S",
    "TOL_EPS_EFF_REL",
    "TOL_IDC_REL",
    "TOL_LENGTH_REL",
    "TOL_Z0_REL",
    "FirstPrinciplesCheck",
    "FirstPrinciplesMismatch",
    "check_cpw",
    "check_idc",
    "check_quarter_wave_resonator",
    "cpw_eps_eff",
    "cpw_phase_velocity_m_per_s",
    "cpw_z0",
    "elliptic_k",
    "idc_capacitance_pf",
    "quarter_wave_length_um",
    "verify_cpw",
    "verify_idc",
    "verify_quarter_wave_resonator",
]
