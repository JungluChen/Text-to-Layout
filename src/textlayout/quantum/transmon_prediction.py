"""Geometry-to-Hamiltonian prediction for transmon qubits (analytic only).

Predicts the transmon spectrum ``(f01, alpha)`` from the Josephson energy
``E_J`` (from the junction inductance ``L_J``) and a charging energy ``E_C``
predicted independently — never from the measured anharmonicity. The
spectrum comes from an exact charge-basis diagonalisation of the transmon
Hamiltonian (Koch et al., PRA 76, 042319 (2007), Eq. 3), implemented here
in pure NumPy so the library has no ``scqubits`` dependency; it was
cross-checked against ``scqubits`` 4.1.0 to < 1e-9 GHz on the SQuADDS WM1
devices (see the anchor test).

Why exact diagonalisation, not ``alpha = -E_C``
------------------------------------------------
The perturbative relation ``alpha ~= -E_C`` (Jones et al., PRApplied 16,
054039 (2021)) carries a > 50 MHz error on real devices. On the six SQuADDS
WM1 transmons the naive model gives f01 RMS 4.85% and alpha RMS 11.13%,
while the exact diagonalisation with the *same* ``E_C`` model recovers the
measured spectrum to 0.01% when ``E_C`` is anchored on ``f01``. The whole
error of the naive model was the ``alpha ~= -E_C`` approximation, not the
capacitance model.

Routes (all validated on SQuADDS WM1 qubit_1-6, 2026-12-07)
----------------------------------------------------------
- ``(a) f01-anchored``: ``E_C`` solved from ``(E_J, measured f01)`` by exact
  diagonalisation, then ``alpha`` predicted. alpha RMS **0.006%**. This is
  a consistency check of the transmon model + ``L_J`` data, NOT a geometry
  prediction: it eats the measured ``f01``. Never present it as one.
- ``(a2) alpha-anchored``: ``E_C`` solved from ``(E_J, measured alpha)``
  via the universal curve below, then ``f01`` predicted. f01 RMS
  **0.066%**. Same honesty label: it eats the measured ``alpha``.
- ``(b) geometry``: ``E_C = e^2 / (2 C_Sigma)`` with ``C_Sigma`` from the
  analytic conformal model in this module (HFSS-sweep interpolation:
  f01 RMS 3.59%, alpha RMS 8.11%; pure analytic: f01 RMS 5.86%, alpha RMS
  13.45%). The dominant error is NOT the capacitance model — the HFSS
  sweep capacitance is ~10% low vs the spectroscopic ``C_Sigma`` because
  the ideal-cosine model overestimates ``|alpha|`` for a real junction
  (series linear inductance; SQuADDS paper Sec. V). Theory ch. 20
  quantifies that claim: a physical series inductance (Kim et al.,
  ``L_s`` = 10 ± 1 pH) reduces ``|alpha|`` by only ~0.2-0.3% (alpha RMS
  8.11% -> 7.91%, f01 RMS 3.59% -> 3.55%), so series inductance does NOT
  explain the ~10% gap — fitting it would need 300-470 pH, 30-47x the
  measured value, and the ``L_s`` values required by ``f01`` and by
  ``alpha`` differ by ~2.9x. See :func:`transmon_spectrum_series_l` and
  :func:`joint_ls_diagnosis` (ch. 20 §7 S1); the default ``L_s`` is 0
  and ``L_s`` is never silently fitted.
- ``(c) family calibration``: leave-one-out constant factor
  ``E_C = k * (-alpha)``. f01 RMS 0.631%, alpha RMS 1.398% — in-family
  only, not a prediction.

Universal curve
---------------
For a transmon, ``E_C / (-alpha)`` is a function of ``E_J / E_C`` alone
(verified: identical at ``E_J`` = 10, 15, 25 GHz for fixed ``E_J / E_C``).
With ``s = sqrt(E_C / E_J)``::

    |alpha| / E_C - 1 = 0.5887 * s + 3.5888 * s^2

fitted on exact diagonalisation over ``E_J / E_C`` in [30, 300]; max
residual 0.00925 on a 100-point grid (RMS 0.0039). Valid for
``E_J / E_C`` in [30, 300]; outside that range the curve is an
extrapolation and :func:`solve_ec_for_alpha` refuses.

Analytic capacitance model (TransmonCross, Qiskit Metal convention)
--------------------------------------------------------------------
``C_Sigma = C_cross_to_ground + C_cross_to_claw`` (SQuADDS convention:
the claw is a separate resonator-side net; its capacitance to ground
belongs to the resonator, not to ``C_Sigma``). Cross length is the arm
half-length from the island centre (Qiskit Metal ``TransmonCross``:
"Length of one Crossmon arm (from center)").

- Ground term: coplanar-strip conformal formula
  ``C' = 2 eps0 eps_eff K(k') / K(k)`` (``k = w / (w + 2g)``) applied to
  the ground-facing perimeter ``8 Lx - 2 * overlap``, with effective width
  ``w_eff = w + g`` (fringe heuristic). Against the 1933-geometry SQuADDS
  HFSS sweep: mean error -0.19%, std 5.87% (the scatter is dominated by
  the noisy ``ground_spacing`` 4.1 / 10 um slices of the sweep itself).
- Claw term: the same strip formula for the two claw fingers, times a
  screening factor ``0.15 + 0.56 / ground_spacing`` (fitted on the HFSS
  sweep slopes; the ground strip between arm and fingers screens ~80% of
  the unscreened coupling) plus a 1.3 fF end-effect intercept. This term
  is semi-empirical; the ground term is parameter-free apart from the
  standard ``w + g`` fringe width.

Analytic ceiling (2026-12-07; refined by theory ch. 20, 2026-12-07)
-------------------------------------------------------------------
Without geometry-to-capacitance EM, the best honest geometry prediction is
the analytic route above: alpha RMS ~13%. The HFSS-sweep route reaches
alpha RMS 8.1%. Both are dominated by the ~10% systematic offset between
geometric ``E_C`` (HFSS or analytic) and the spectroscopic ``E_C`` that the
ideal-cosine model needs to reproduce the measured ``alpha``. Theory
ch. 20 shows that junction series inductance is only ~0.3% of that
offset at its physical value (``L_s`` = 10 ± 1 pH): a fitted ``L_s`` of
300-470 pH would be needed, 30-47x the measured value, and it would
break the ``f01``-``alpha`` joint consistency (required ``L_s`` values
differ ~2.9x). The remaining gap is therefore a capacitance-extraction
systematic (~6%) plus ~5% device-to-device scatter, not series
inductance. Two devices with identical notebook geometry (WM1 Q2/Q4)
differ by 5% in spectroscopic ``E_C``; no geometry model can beat that
~5% device-to-device scatter without per-junction data. To reach the
SQuADDS paper's alpha RMS of 4.1%, gap-4 EM must deliver (i) a
Q3D-equivalent capacitance extraction on the public-geometry simulated
designs at the paper's convergence (0.05%, >= 3 converged passes, mesh
<= 1/3 smallest dimension) rather than the sweep's looser settings, and
(ii) a junction-inductance correction in the circuit model (or an
empirical ``E_C`` scale factor calibrated per junction family). See the
parity report addendum 2026-12-07.

Scope and honesty limits
-------------------------
- Single junction, single mode, zero external flux, ``ng = 0``.
  Charge dispersion at ``ng = 0.5`` is <= 0.54 kHz on WM1 (qubit_5,
  ``E_J / E_C`` = 66) — negligible vs ``|alpha| ~ 200`` MHz — and is not
  modelled here.
- This module is **analytical**: it diagonalises the Hamiltonian built
  from caller-supplied ``(E_J, E_C)`` / geometry. It does NOT extract
  capacitances from EM fields. Results therefore carry
  ``ANALYTICAL_ONLY`` status until an EM-extracted capacitance is used.
- ``E_C`` from a fit to measured ``(f01, alpha)`` is a consistency check
  only; the module never claims a fitted ``E_C`` as a prediction.

This module imports only the standard library, NumPy, SciPy and Pydantic
(all core dependencies), so its tests run without any solver installed.
"""

from __future__ import annotations

import math

import numpy as np
import numpy.typing as npt
from pydantic import BaseModel, ConfigDict, Field
from scipy.special import ellipk  # type: ignore[import-untyped]

TRANSMON_PREDICTION_SCHEMA = "textlayout.transmon-prediction.v1"

#: E_J / h from the junction inductance: E_J/h [GHz] = 163.4615 / L_J [nH].
#: (Phi_0 / 2 pi)^2 / (h L_J); Phi_0 = h / 2e.
EJ_GHZ_PER_NH = 163.4615
#: E_C [GHz] = 19.3710229 / C [fF] (e^2 / 2C in frequency units).
EC_GHZ_PER_FF = 19.3710229
#: Silicon relative permittivity used for the effective-medium model.
EPS_R_SILICON = 11.45
#: Effective permittivity of a coplanar structure half in silicon, half in
#: vacuum: eps_eff = (eps_r + 1) / 2 (repo FasterCap convention).
EPS_EFF = (EPS_R_SILICON + 1.0) / 2.0
#: Vacuum permittivity (F/m).
EPS0 = 8.8541878128e-12

#: Universal-curve coefficients: |alpha| / E_C - 1 = A * s + B * s^2,
#: s = sqrt(E_C / E_J). Fitted on exact diagonalisation, E_J/E_C in
#: [30, 300]; max residual 0.00925 on a 100-point grid.
UNIVERSAL_CURVE_A = 0.5887
UNIVERSAL_CURVE_B = 3.5888
#: Valid E_J / E_C range of the universal curve (fitted domain).
UNIVERSAL_CURVE_EJ_EC_MIN = 30.0
UNIVERSAL_CURVE_EJ_EC_MAX = 300.0

#: E_L / h from the series inductance: E_L/h [GHz] = 163.4615 / L_s [nH],
#: the same (Phi_0 / 2 pi)^2 / h constant as E_J (theory ch. 20, §1.1).
EL_GHZ_PER_NH = 163.4615
#: Measured junction series inductance (Kim et al., PRApplied 2024, via
#: theory ch. 20 §1.3): L_s = 10 +/- 1 pH, consistent with InductEx
#: magnetostatic extraction (10.2-10.7 pH). The physical value, not a fit.
LS_PHYSICAL_PH = 10.0
LS_PHYSICAL_UNCERTAINTY_PH = 1.0
#: Truncated E_J2 (cos 2 phi) model valid only for r = E_J / (4 E_L)
#: below this (theory ch. 20 §7 S1); above it the full U_eff must be used.
SERIES_L_TRUNCATION_R_MAX = 0.02
#: Adiabatic-elimination gate (theory ch. 20 §7 S1): the series-mode
#: frequency 1 / (2 pi sqrt(L_s C_J)) must exceed this multiple of f01.
SERIES_L_ADIABATIC_MIN_RATIO = 10.0
#: Default junction capacitance (fF) for the adiabatic check when the
#: caller does not supply C_J (theory ch. 20 §1.2 uses C_J = 3 fF).
CJ_DEFAULT_FF = 3.0
#: U_eff grid (phi points) and Fourier harmonics kept (theory ch. 20
#: §2.1: 4096-point grid, coefficients to cos 8 phi).
UEFF_GRID_POINTS = 4096
UEFF_HARMONICS = 8
#: Adaptive Fourier ladder for the series-L spectrum (Codex, PR #119):
#: near E_J/E_L ~ 0.8 the U_eff potential is sharply peaked and eight
#: harmonics corrupt alpha — even its sign (E_J=40, E_C=0.05,
#: L_s=3269 pH: +44 MHz at 8 harmonics vs the converged -9.01 MHz).
#: The spectrum is evaluated at 8, 16, 32, 64 harmonics from one FFT
#: and the first count whose successor agrees within the tolerances
#: below is used; if none agrees the spectrum is refused.
UEFF_HARMONICS_LADDER = (8, 16, 32, 64)
#: Largest tolerated |alpha(m) - alpha(2m)| (MHz) and relative
#: |f01(m) - f01(2m)| / f01 between successive harmonic counts.
UEFF_ALPHA_CONVERGENCE_TOL_MHZ = 1.0
UEFF_F01_CONVERGENCE_TOL_REL = 1e-3
#: Largest L_s (pH) the joint-fit solver searches (theory ch. 20 §2.2:
#: the WM1 L_s* values are <= ~1.7 nH; 5 nH bounds the search).
LS_FIT_MAX_PH = 5000.0
#: Joint-fit rejection rule (theory ch. 20 §7 S1): when the L_s values
#: required by f01 and by alpha differ by more than this factor, series
#: inductance cannot explain the data.
LS_JOINT_RATIO_MAX = 2.0
#: U_eff fixed-point/Newton solver must keep E_J / E_L below this, so the
#: constraint E_J sin(phi_J) = E_L (phi - phi_J) has a single minimum.
UEFF_EJ_EL_MAX = 0.9

#: Allowed L_s provenance labels (theory ch. 20 §7 S1). A series
#: inductance may only come from a spectral measurement, a magnetostatic
#: extraction, or a labelled family fit — never silently fitted to absorb
#: a capacitance error.
LS_SOURCES = ("measured", "magnetostatic", "fitted")

#: Default charge-basis cutoff: states n in [-ncut, ncut].
CHARGE_CUTOFF_DEFAULT = 40
#: Convergence-check offset: spectrum is recomputed at cutoff + this many.
CHARGE_CONVERGENCE_OFFSET = 20
#: Largest tolerated |f01(cutoff) - f01(cutoff+20)| / f01 before refusing.
CHARGE_CONVERGENCE_TOL_REL = 1e-2

#: Claw-coupling screening-factor fit (HFSS sweep slopes, 2026-12-07):
#: factor = CLAW_SCREEN_A + CLAW_SCREEN_B / ground_spacing_um.
CLAW_SCREEN_A = 0.15
CLAW_SCREEN_B = 0.56
#: Claw end-effect intercept (fF) from the HFSS sweep fit at gs = 10 um.
CLAW_INTERCEPT_FF = 1.3
#: Claw gap (um) in the SQuADDS TransmonCross sweep (fixed).
CLAW_GAP_UM = 5.1


def ej_ghz_from_lj_nh(l_j_nh: float) -> float:
    """Josephson energy (GHz) from the junction inductance (nH)."""
    if l_j_nh <= 0:
        raise ValueError(f"L_J must be positive, got {l_j_nh}")
    return EJ_GHZ_PER_NH / l_j_nh


def ec_ghz_from_capacitance_ff(c_ff: float) -> float:
    """Charging energy (GHz) from the total island capacitance (fF)."""
    if c_ff <= 0:
        raise ValueError(f"capacitance must be positive, got {c_ff}")
    return EC_GHZ_PER_FF / c_ff


def el_ghz_from_ls_ph(l_s_ph: float) -> float:
    """Series-inductance energy scale ``E_L / h`` (GHz) from ``L_s`` (pH).

    ``E_L = (Phi_0 / 2 pi)^2 / L_s`` (theory ch. 20 §1.1), so
    ``E_L / h [GHz] = 163.4615 / L_s [nH]`` — the same constant as
    :func:`ej_ghz_from_lj_nh`.
    """
    if l_s_ph <= 0:
        raise ValueError(f"L_s must be positive, got {l_s_ph}")
    return EL_GHZ_PER_NH / (l_s_ph / 1000.0)


def series_inductance_ratio(e_j_ghz: float, e_l_ghz: float) -> float:
    """``r = E_J / (4 E_L)`` — the series-inductance perturbation parameter.

    ``r`` sets the second-harmonic fraction ``E_J2 / E_J`` (theory ch. 20
    §1.3) and the anharmonicity shift ``alpha ~= -E_C (1 - 12 r)`` (§1.4).
    """
    if e_j_ghz <= 0 or e_l_ghz <= 0:
        raise ValueError("require E_J > 0, E_L > 0")
    return e_j_ghz / (4.0 * e_l_ghz)


def _ueff_fourier_coefficients(
    e_j_ghz: float, e_l_ghz: float, n_harmonics: int = UEFF_HARMONICS
) -> tuple[float, npt.NDArray[np.float64]]:
    """Fourier coefficients of the adiabatically eliminated ``U_eff(phi)``.

    For each total phase ``phi``, ``U_eff(phi) = min_{phi_J} [-E_J cos
    phi_J + (1/2) E_L (phi - phi_J)^2]`` (theory ch. 20 §1.2), solved on a
    4096-point grid by fixed-point iteration refined with Newton steps on
    the constraint ``E_J sin(phi_J) = E_L (phi - phi_J)``. Returns
    ``(a_0, a_1..a_n)`` with ``U_eff = a_0 + sum_m a_m cos(m phi)``; the
    ``a_2`` coefficient is the second-harmonic energy ``E_J2`` (≈
    ``E_J^2 / (4 E_L)`` for ``r << 1``).
    """
    if e_j_ghz / e_l_ghz >= UEFF_EJ_EL_MAX:
        raise ValueError(
            f"E_J / E_L = {e_j_ghz / e_l_ghz:.3g} >= {UEFF_EJ_EL_MAX}: the "
            "series-mode constraint has no single minimum; adiabatic "
            "elimination does not apply (use a full 2D diagonalisation)."
        )
    if n_harmonics < 1:
        raise ValueError(f"n_harmonics must be positive, got {n_harmonics}")
    n_grid = UEFF_GRID_POINTS
    phi = 2.0 * np.pi * np.arange(n_grid) / n_grid
    ratio = e_j_ghz / e_l_ghz
    phi_j = phi - ratio * np.sin(phi)
    # Fixed-point contraction factor is ~ratio, so near the E_J/E_L = 0.9
    # domain edge ~300 iterations are needed for 1e-14 (0.9**300 ~ 2e-14);
    # the old 200-iteration cap raised there even though the map is
    # contractive for every ratio < 1 (Codex, PR #119). The loop breaks
    # early on convergence, so small ratios pay nothing extra; the Newton
    # refinement and residual check below still guard correctness.
    for _ in range(2000):
        new = phi - ratio * np.sin(phi_j)
        if float(np.max(np.abs(new - phi_j))) < 1e-14:
            phi_j = new
            break
        phi_j = new
    else:
        raise ValueError("U_eff fixed-point iteration did not converge")
    # Newton refinement on g(phi_J) = E_J sin(phi_J) + E_L phi_J - E_L phi.
    for _ in range(50):
        g = e_j_ghz * np.sin(phi_j) + e_l_ghz * phi_j - e_l_ghz * phi
        dg = e_j_ghz * np.cos(phi_j) + e_l_ghz
        step = g / dg
        phi_j = phi_j - step
        if float(np.max(np.abs(step))) < 1e-14:
            break
    residual = np.max(
        np.abs(e_j_ghz * np.sin(phi_j) - e_l_ghz * (phi - phi_j))
    )
    if residual > 1e-9 * e_l_ghz:
        raise ValueError(
            f"U_eff constraint residual {residual:.3g} GHz exceeds "
            f"{1e-9 * e_l_ghz:.3g} GHz; adiabatic elimination failed."
        )
    u_eff = -e_j_ghz * np.cos(phi_j) + 0.5 * e_l_ghz * (phi - phi_j) ** 2
    spectrum = np.fft.rfft(u_eff)
    a_0 = float(spectrum[0].real / n_grid)
    harmonics = 2.0 * spectrum[1 : n_harmonics + 1].real / n_grid
    return a_0, harmonics


def _series_l_spectrum(
    e_j_ghz: float,
    e_c_ghz: float,
    a_0: float,
    harmonics: npt.NDArray[np.float64],
    ncut: int,
) -> tuple[float, float, npt.NDArray[np.float64]]:
    """``(f01 [GHz], alpha [MHz], levels)`` for a truncated ``U_eff``."""
    levels = _charge_basis_eigenvalues_series_l(
        e_j_ghz, e_c_ghz, a_0, harmonics, ncut
    )
    f01 = float(levels[1] - levels[0])
    alpha = float(levels[2] - 2.0 * levels[1] + levels[0]) * 1000.0
    return f01, alpha, levels


def _charge_basis_eigenvalues_series_l(
    e_j_ghz: float,
    e_c_ghz: float,
    a_0: float,
    harmonics: npt.NDArray[np.float64],
    ncut: int,
    count: int = 3,
) -> npt.NDArray[np.float64]:
    """Lowest ``count`` eigenvalues (GHz) with ``U_eff(phi)`` as potential.

    ``H = 4 E_C n^2 + U_eff(phi)`` at ``ng = 0``; ``a_m cos(m phi)``
    couples ``|n>`` to ``|n +/- m>`` with ``a_m / 2``.
    """
    n = np.arange(-ncut, ncut + 1, dtype=float)
    hamiltonian = np.diag(4.0 * e_c_ghz * n * n + a_0)
    for m, coeff in enumerate(harmonics, start=1):
        off = 0.5 * float(coeff) * np.ones(2 * ncut - m + 1)
        hamiltonian += np.diag(off, m) + np.diag(off, -m)
    return np.linalg.eigvalsh(hamiltonian)[:count]


class SeriesLTransmonSpectrum(BaseModel):
    """Transmon spectrum with a junction series inductance (ch. 20 §7 S1)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = Field(default="textlayout.transmon-series-l.v1")
    e_j_ghz: float = Field(gt=0)
    e_c_ghz: float = Field(gt=0)
    l_s_ph: float = Field(ge=0, description="Series inductance (pH).")
    l_s_source: str = Field(
        description="L_s provenance: 'measured', 'magnetostatic', "
        "'fitted', or 'none' (L_s = 0, ideal cosine)."
    )
    e_l_ghz: float | None = Field(
        default=None, description="E_L / h (GHz); None at L_s = 0."
    )
    r: float = Field(
        default=0.0,
        description="Perturbation parameter r = E_J / (4 E_L); 0 at L_s = 0.",
    )
    e_j2_ghz: float = Field(
        default=0.0,
        description="Second-harmonic energy E_J2 (GHz) from the U_eff "
        "Fourier coefficient a_2; 0 at L_s = 0.",
    )
    adiabatic_ratio: float | None = Field(
        default=None,
        description="Series-mode frequency / f01; must exceed 10 (S1 gate).",
    )
    model: str = Field(
        description="'ideal-cosine' at L_s = 0; 'full-Ueff' otherwise "
        "(adiabatic elimination + charge-basis diagonalisation; the "
        "truncated E_J2 model is never used for the spectrum)."
    )
    f01_ghz: float
    alpha_mhz: float
    method: str = Field(
        default="U_eff minimisation (ch. 20 §1.2, 4096-point grid, Fourier "
        "harmonics adapted 8->64 until alpha converges within 1 MHz) + "
        "exact charge-basis diagonalisation, ncut=40, "
        "convergence-checked at ncut+20.",
        description="U_eff minimisation (ch. 20 §1.2, 4096-point grid, "
        "Fourier harmonics adapted 8->64 until alpha converges within "
        "1 MHz) + exact charge-basis diagonalisation, ncut=40, "
        "convergence-checked at ncut+20.",
    )
    warnings: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


def transmon_spectrum_series_l(
    e_j_ghz: float,
    e_c_ghz: float,
    l_s_ph: float,
    *,
    c_j_ff: float = CJ_DEFAULT_FF,
    l_s_source: str = "measured",
    ncut: int = CHARGE_CUTOFF_DEFAULT,
) -> SeriesLTransmonSpectrum:
    """``(f01, alpha)`` with a junction series inductance ``L_s`` (S1).

    ``L_s = 0`` reproduces the ideal-cosine :func:`transmon_spectrum`
    exactly (ch. 03 anchor: ``E_J`` = 15, ``E_C`` = 0.25 GHz gives
    ``f01`` = 5.2142 GHz, ``alpha`` = -282.9 MHz). For ``L_s > 0`` the
    spectrum comes from the adiabatically eliminated ``U_eff`` (§1.2)
    diagonalised in the charge basis; the second harmonic is
    ``E_J2 ≈ E_J^2 / (4 E_L)`` and, to first order,
    ``alpha ≈ -E_C (1 - 12 r)`` and ``Δf01 / f01 ≈ -(1/2) L_s / L_J``.

    Gates (ch. 20 §7 S1): the adiabatic check
    ``1 / (2 pi sqrt(L_s C_J)) > 10 f01`` is enforced — a failure raises
    ``ValueError`` ("needs full 2D diagonalisation"). ``r >= 0.02``
    warns that the truncated ``E_J2`` model is invalid (the full
    ``U_eff`` is used regardless). ``L_s`` above the measured
    ``10 ± 1`` pH range is warned, and a ``'fitted'`` source is labelled
    as fitted, never as a measurement. ``L_s`` is an input: this function
    never fits it.
    """
    if e_j_ghz <= 0 or e_c_ghz <= 0:
        raise ValueError("require E_J > 0, E_C > 0")
    if l_s_ph < 0:
        raise ValueError(f"L_s must be non-negative, got {l_s_ph}")
    if l_s_ph > 0 and l_s_source not in LS_SOURCES:
        raise ValueError(
            f"l_s_source must be one of {LS_SOURCES} when L_s > 0, got "
            f"{l_s_source!r} (L_s provenance must be declared; it is "
            "never silently fitted)"
        )
    if c_j_ff <= 0:
        raise ValueError(f"C_J must be positive, got {c_j_ff}")
    if ncut < 10:
        raise ValueError(f"ncut too small: {ncut}")

    f01_ideal, _ = transmon_spectrum(e_j_ghz, e_c_ghz, ncut=ncut)
    warnings: list[str] = []
    assumptions: list[str] = [
        "Single junction, single mode, zero flux, ng = 0; charge "
        "dispersion neglected (<= 0.54 kHz on WM1).",
        "Series inductance is linear, lossless, and frequency-independent "
        "(hf << 2 Delta); C_J is absorbed into C_Sigma (ch. 03 "
        "convention) and L_s does not change the capacitance.",
    ]
    if l_s_ph == 0.0:
        f01, alpha = f01_ideal, transmon_spectrum(e_j_ghz, e_c_ghz, ncut=ncut)[1]
        return SeriesLTransmonSpectrum(
            e_j_ghz=e_j_ghz,
            e_c_ghz=e_c_ghz,
            l_s_ph=0.0,
            l_s_source="none",
            e_l_ghz=None,
            r=0.0,
            e_j2_ghz=0.0,
            adiabatic_ratio=None,
            model="ideal-cosine",
            method="Ideal cosine (L_s = 0); exact charge-basis "
            "diagonalisation.",
            f01_ghz=f01,
            alpha_mhz=alpha,
            warnings=warnings,
            assumptions=assumptions
            + ["Ideal cosine junction: L_s = 0 (default, ch. 20 §7 S1)."],
        )

    e_l = el_ghz_from_ls_ph(l_s_ph)
    r = series_inductance_ratio(e_j_ghz, e_l)
    # Adiabatic gate: series-mode frequency vs f01 (ch. 20 §7 S1).
    f_series_ghz = (
        1.0 / (2.0 * math.pi * math.sqrt(l_s_ph * 1e-12 * c_j_ff * 1e-15)) / 1e9
    )
    adiabatic_ratio = f_series_ghz / f01_ideal
    if adiabatic_ratio <= SERIES_L_ADIABATIC_MIN_RATIO:
        raise ValueError(
            f"adiabatic check failed: series-mode frequency "
            f"{f_series_ghz:.3g} GHz is only {adiabatic_ratio:.3g}x f01 "
            f"(<= {SERIES_L_ADIABATIC_MIN_RATIO:g}x); U_eff elimination "
            "does not apply — needs full 2D diagonalisation"
        )
    if r >= SERIES_L_TRUNCATION_R_MAX:
        warnings.append(
            f"r = E_J / (4 E_L) = {r:.3g} >= {SERIES_L_TRUNCATION_R_MAX}: "
            "the truncated E_J2 (cos 2 phi) model is invalid; the full "
            "U_eff diagonalisation is used instead."
        )
    if l_s_ph > 10.0 * LS_PHYSICAL_PH:
        warnings.append(
            f"L_s = {l_s_ph:g} pH exceeds the measured "
            f"{LS_PHYSICAL_PH:g} +/- {LS_PHYSICAL_UNCERTAINTY_PH:g} pH "
            "(Kim et al.) by more than 10x; if this value was fitted, "
            "it must be labelled fitted, not measured — and it must "
            "not be used to absorb a capacitance error (ch. 20 §7 S1)."
        )
    if l_s_source == "fitted":
        warnings.append(
            "L_s source is 'fitted': this value is a fit, not a "
            "measurement — report it as such and check the f01/alpha "
            "joint consistency (S1 rule) before quoting it."
        )

    # Adaptive Fourier harmonics (Codex, PR #119): near the E_J/E_L
    # limit the U_eff potential is sharply peaked and eight harmonics
    # corrupt alpha — even its sign (E_J=40, E_C=0.05, L_s=3269 pH:
    # +44 MHz at 8 harmonics vs the converged -9.01 MHz). Evaluate the
    # spectrum at 8, 16, 32, 64 harmonics from one FFT and use the
    # first count whose successor agrees within tolerance; refuse when
    # none converges. The ladder is capped at 2*ncut: a harmonic m
    # couples |n> to |n +/- m>, which needs m <= 2*ncut.
    max_harmonics = min(UEFF_HARMONICS_LADDER[-1], 2 * ncut)
    a_0, harmonics_all = _ueff_fourier_coefficients(
        e_j_ghz, e_l, n_harmonics=max_harmonics
    )
    ladder = [m for m in UEFF_HARMONICS_LADDER if m <= max_harmonics]
    spectra = {
        m: _series_l_spectrum(e_j_ghz, e_c_ghz, a_0, harmonics_all[:m], ncut)
        for m in ladder
    }
    chosen: int | None = None
    for coarse, fine in zip(ladder, ladder[1:]):
        f01_c, alpha_c, _ = spectra[coarse]
        f01_f, alpha_f, _ = spectra[fine]
        if (
            abs(alpha_f - alpha_c) <= UEFF_ALPHA_CONVERGENCE_TOL_MHZ
            and abs(f01_f - f01_c) / abs(f01_f) <= UEFF_F01_CONVERGENCE_TOL_REL
        ):
            chosen = fine
            break
    if chosen is None:
        raise ValueError(
            "U_eff Fourier convergence failed: alpha/f01 keep changing "
            f"up to {max_harmonics} harmonics "
            f"(E_J/E_L = {e_j_ghz / e_l:.3g}); the full-Ueff spectrum "
            "is not verified in this regime — use a smaller L_s or a "
            "full 2D diagonalisation"
        )
    harmonics = harmonics_all[:chosen]
    e_j2 = float(harmonics[1])
    _, _, levels = spectra[chosen]
    check = _charge_basis_eigenvalues_series_l(
        e_j_ghz, e_c_ghz, a_0, harmonics, ncut + CHARGE_CONVERGENCE_OFFSET, count=2
    )
    f01 = float(levels[1] - levels[0])
    f01_check = float(check[1] - check[0])
    drift = abs(f01 - f01_check) / abs(f01) if f01 != 0 else float("inf")
    if drift > CHARGE_CONVERGENCE_TOL_REL:
        raise ValueError(
            f"charge-cutoff convergence failed: f01({ncut}) = {f01:.4f} GHz vs "
            f"f01({ncut + CHARGE_CONVERGENCE_OFFSET}) = {f01_check:.4f} GHz "
            f"(drift {drift * 100:.2f}% > 1%)"
        )
    alpha = float(levels[2] - 2.0 * levels[1] + levels[0]) * 1000.0
    assumptions.append(
        f"U_eff adiabatic elimination (series-mode frequency "
        f"{f_series_ghz:.4g} GHz = {adiabatic_ratio:.1f}x f01, "
        f"C_J = {c_j_ff:g} fF); L_s source: {l_s_source}."
    )
    return SeriesLTransmonSpectrum(
        e_j_ghz=e_j_ghz,
        e_c_ghz=e_c_ghz,
        l_s_ph=l_s_ph,
        l_s_source=l_s_source,
        e_l_ghz=e_l,
        r=r,
        e_j2_ghz=e_j2,
        adiabatic_ratio=adiabatic_ratio,
        model="full-Ueff",
        method=(
            "U_eff minimisation (ch. 20 §1.2, 4096-point grid, Fourier "
            f"to cos {chosen} phi, adapted 8->64 until alpha converges "
            "within 1 MHz) + exact charge-basis diagonalisation, "
            f"ncut={ncut}, convergence-checked at ncut+20."
        ),
        f01_ghz=f01,
        alpha_mhz=alpha,
        warnings=warnings,
        assumptions=assumptions,
    )


def _solve_ls_for_target(
    e_j_ghz: float,
    e_c_ghz: float,
    target: float,
    *,
    which: str,
    c_j_ff: float = CJ_DEFAULT_FF,
    hi_ph: float = LS_FIT_MAX_PH,
) -> float | None:
    """``L_s`` (pH) reproducing ``target`` (alpha MHz / f01 GHz), or None.

    Bisection on ``[0, hi_ph]``; returns ``None`` when the target is
    unreachable on that interval (no root — e.g. the ideal model already
    overshoots the target in the wrong direction, as for WM1 qubit_5).
    ``f01`` decreases with ``L_s`` while ``alpha`` increases toward 0,
    so the two targets bracket in opposite directions.
    """
    # Bound the search where the U_eff constraint stays single-minimum.
    e_l_at_hi = el_ghz_from_ls_ph(hi_ph)
    if e_j_ghz / e_l_at_hi >= UEFF_EJ_EL_MAX:
        # The U_eff guard rejects E_J / E_L >= 0.9, so the endpoint must
        # sit strictly inside the domain (0.999x), not on it — otherwise
        # evaluating v_hi raises before bisection begins (Codex, PR #119).
        hi_ph = 0.999 * UEFF_EJ_EL_MAX * EL_GHZ_PER_NH / e_j_ghz * 1000.0
    # Bound the search where the adiabatic gate holds: the series-mode
    # frequency 1 / (2 pi sqrt(L_s C_J)) must stay above 10x f01 (S1).
    # Solve 1 / (2 pi sqrt(L_s C_J)) = 10 f01 for L_s.
    f01_ideal, _ = transmon_spectrum(e_j_ghz, e_c_ghz)
    hi_adiabatic_ph = (
        1.0 / ((2.0 * math.pi * SERIES_L_ADIABATIC_MIN_RATIO * f01_ideal * 1e9) ** 2
               * c_j_ff * 1e-15)
        * 1e12
    )
    hi_ph = min(hi_ph, 0.999 * hi_adiabatic_ph)

    def value(l_s_ph: float) -> float:
        result = transmon_spectrum_series_l(
            e_j_ghz, e_c_ghz, l_s_ph, c_j_ff=c_j_ff
        )
        return result.alpha_mhz if which == "alpha" else result.f01_ghz

    v_lo = value(0.0)
    v_hi = value(hi_ph)
    if which == "alpha":
        if not v_lo <= target <= v_hi:
            return None
        increasing = True
    else:
        if not v_hi <= target <= v_lo:
            return None
        increasing = False
    lo, hi = 0.0, hi_ph
    for _ in range(45):
        mid = 0.5 * (lo + hi)
        v = value(mid)
        if increasing:
            if v > target:
                hi = mid
            else:
                lo = mid
        elif v > target:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def solve_ls_for_alpha(
    e_j_ghz: float, alpha_mhz: float, e_c_ghz: float, **kwargs: float
) -> float | None:
    """``L_s`` (pH) reproducing ``alpha`` at fixed ``(E_J, E_C)``, or None.

    A fit value only — the caller must label it ``'fitted'`` and run the
    joint check (:func:`joint_ls_diagnosis`) before quoting it.
    """
    return _solve_ls_for_target(
        e_j_ghz, e_c_ghz, alpha_mhz, which="alpha", **kwargs
    )


def solve_ls_for_f01(
    e_j_ghz: float, f01_ghz: float, e_c_ghz: float, **kwargs: float
) -> float | None:
    """``L_s`` (pH) reproducing ``f01`` at fixed ``(E_J, E_C)``, or None."""
    return _solve_ls_for_target(
        e_j_ghz, e_c_ghz, f01_ghz, which="f01", **kwargs
    )


class SeriesLJointDiagnosis(BaseModel):
    """Joint f01/alpha consistency check for a fitted L_s (ch. 20 §7 S1)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = Field(default="textlayout.transmon-series-l-diagnosis.v1")
    e_j_ghz: float = Field(gt=0)
    e_c_ghz: float = Field(gt=0)
    f01_meas_ghz: float = Field(gt=0)
    alpha_meas_mhz: float = Field(lt=0)
    l_s_star_alpha_ph: float | None = Field(
        default=None, description="L_s reproducing alpha; None when no root."
    )
    l_s_star_f01_ph: float | None = Field(
        default=None, description="L_s reproducing f01; None when no root."
    )
    ratio: float | None = Field(
        default=None,
        description="max(L_s*(f01), L_s*(alpha)) / min(...); None when either root is missing.",
    )
    f01_residual_at_ls_alpha_pct: float | None = Field(
        default=None,
        description="f01 error (%) at L_s*(alpha); None when no alpha root.",
    )
    alpha_residual_at_ls_f01_pct: float | None = Field(
        default=None,
        description="alpha error (%) at L_s*(f01); None when no f01 root.",
    )
    verdict: str = Field(
        description="'consistent' when both roots exist and their ratio "
        "is <= 2; otherwise 'series-inductance-cannot-explain'."
    )
    warnings: list[str] = Field(default_factory=list)


def joint_ls_diagnosis(
    e_j_ghz: float,
    e_c_ghz: float,
    f01_meas_ghz: float,
    alpha_meas_mhz: float,
    *,
    c_j_ff: float = CJ_DEFAULT_FF,
) -> SeriesLJointDiagnosis:
    """Check whether one ``L_s`` can explain both ``f01`` and ``alpha``.

    Solves for ``L_s*(alpha)`` and ``L_s*(f01)`` independently. The S1
    rule: the fit must report both residuals, and when the two required
    ``L_s`` values differ by more than 2x — or either has no root — the
    verdict is ``'series-inductance-cannot-explain'`` and no single
    ``L_s`` may be quoted as fitting the device. On WM1 (HFSS-sweep
    ``E_C``) the ratio is ~2.8-2.9 on five devices and qubit_5 has no
    root at all, so series inductance does not explain the ~10% gap
    (theory ch. 20 §2.2).
    """
    if e_j_ghz <= 0 or e_c_ghz <= 0 or f01_meas_ghz <= 0 or alpha_meas_mhz >= 0:
        raise ValueError("require E_J > 0, E_C > 0, f01 > 0, alpha < 0")
    ls_alpha = solve_ls_for_alpha(e_j_ghz, alpha_meas_mhz, e_c_ghz, c_j_ff=c_j_ff)
    ls_f01 = solve_ls_for_f01(e_j_ghz, f01_meas_ghz, e_c_ghz, c_j_ff=c_j_ff)
    # Two-sided disagreement factor: the rule rejects the fit when the
    # two required L_s values differ by more than 2x in EITHER direction
    # (a one-sided f01/alpha ratio would pass a device whose alpha root
    # is far above its f01 root — Codex, PR #119).
    ratio = (
        max(ls_alpha, ls_f01) / min(ls_alpha, ls_f01)
        if ls_alpha is not None and ls_f01 is not None and ls_alpha > 0 and ls_f01 > 0
        else None
    )
    f01_residual: float | None = None
    if ls_alpha is not None:
        at_alpha = transmon_spectrum_series_l(
            e_j_ghz, e_c_ghz, ls_alpha, c_j_ff=c_j_ff
        )
        f01_residual = (at_alpha.f01_ghz - f01_meas_ghz) / f01_meas_ghz * 100.0
    alpha_residual: float | None = None
    if ls_f01 is not None:
        at_f01 = transmon_spectrum_series_l(
            e_j_ghz, e_c_ghz, ls_f01, c_j_ff=c_j_ff
        )
        alpha_residual = (
            (at_f01.alpha_mhz - alpha_meas_mhz) / abs(alpha_meas_mhz) * 100.0
        )
    warnings: list[str] = []
    if ls_alpha is None:
        warnings.append(
            "no L_s reproduces the measured alpha: at L_s = 0 the model "
            "|alpha| is already below the measured value, and series "
            "inductance only reduces |alpha| further (wrong direction)."
        )
    if ls_f01 is None:
        warnings.append(
            "no L_s reproduces the measured f01: at L_s = 0 the model "
            "f01 is already below the measured value, and series "
            "inductance only reduces f01 further (wrong direction)."
        )
    if ratio is not None and ratio > LS_JOINT_RATIO_MAX:
        warnings.append(
            f"L_s*(alpha) = {ls_alpha:.0f} pH and L_s*(f01) = {ls_f01:.0f} pH "
            f"differ by {ratio:.2f}x > {LS_JOINT_RATIO_MAX}: "
            "no single series inductance fits both f01 and alpha — "
            "series inductance cannot explain this device (ch. 20 §2.2)."
        )
    verdict = (
        "consistent"
        if ratio is not None and ratio <= LS_JOINT_RATIO_MAX
        else "series-inductance-cannot-explain"
    )
    return SeriesLJointDiagnosis(
        e_j_ghz=e_j_ghz,
        e_c_ghz=e_c_ghz,
        f01_meas_ghz=f01_meas_ghz,
        alpha_meas_mhz=alpha_meas_mhz,
        l_s_star_alpha_ph=ls_alpha,
        l_s_star_f01_ph=ls_f01,
        ratio=ratio,
        f01_residual_at_ls_alpha_pct=f01_residual,
        alpha_residual_at_ls_f01_pct=alpha_residual,
        verdict=verdict,
        warnings=warnings,
    )


def _charge_basis_eigenvalues(
    e_j_ghz: float, e_c_ghz: float, ncut: int, count: int = 3
) -> npt.NDArray[np.float64]:
    """Lowest ``count`` eigenvalues (GHz) of the transmon Hamiltonian.

    ``H = 4 E_C (n - ng)^2 - E_J cos(phi)`` at ``ng = 0`` in the charge
    basis ``|n>``, ``n`` in ``[-ncut, ncut]``; ``cos(phi)`` couples
    ``|n>`` to ``|n +/- 1>`` with ``-E_J / 2`` (Koch et al. 2007, Eq. 3).
    """
    n = np.arange(-ncut, ncut + 1, dtype=float)
    hamiltonian = np.diag(4.0 * e_c_ghz * n * n)
    off = -0.5 * e_j_ghz * np.ones(2 * ncut)
    hamiltonian += np.diag(off, 1) + np.diag(off, -1)
    return np.linalg.eigvalsh(hamiltonian)[:count]


def transmon_spectrum(
    e_j_ghz: float, e_c_ghz: float, ncut: int = CHARGE_CUTOFF_DEFAULT
) -> tuple[float, float]:
    """Exact-diagonalisation ``(f01 [GHz], alpha [MHz])`` of a transmon.

    Recomputes at ``ncut + 20`` and refuses when the f01 drift exceeds 1%.
    """
    if e_j_ghz <= 0 or e_c_ghz <= 0:
        raise ValueError("require E_J > 0, E_C > 0")
    if ncut < 10:
        raise ValueError(f"ncut too small: {ncut}")
    levels = _charge_basis_eigenvalues(e_j_ghz, e_c_ghz, ncut)
    check = _charge_basis_eigenvalues(
        e_j_ghz, e_c_ghz, ncut + CHARGE_CONVERGENCE_OFFSET, count=2
    )
    f01 = float(levels[1] - levels[0])
    f01_check = float(check[1] - check[0])
    drift = abs(f01 - f01_check) / abs(f01) if f01 != 0 else float("inf")
    if drift > CHARGE_CONVERGENCE_TOL_REL:
        raise ValueError(
            f"charge-cutoff convergence failed: f01({ncut}) = {f01:.4f} GHz vs "
            f"f01({ncut + CHARGE_CONVERGENCE_OFFSET}) = {f01_check:.4f} GHz "
            f"(drift {drift * 100:.2f}% > 1%)"
        )
    alpha_mhz = float(levels[2] - 2.0 * levels[1] + levels[0]) * 1000.0
    return f01, alpha_mhz


def alpha_ratio_from_ej_ec(e_j_ghz: float, e_c_ghz: float) -> float:
    """``E_C / (-alpha)`` from the universal curve (exact-diag fit).

    ``r = 1 / (1 + A s + B s^2)`` with ``s = sqrt(E_C / E_J)``. Valid for
    ``E_J / E_C`` in [30, 300]; refuses outside that range.
    """
    if e_j_ghz <= 0 or e_c_ghz <= 0:
        raise ValueError("require E_J > 0, E_C > 0")
    ratio = e_j_ghz / e_c_ghz
    if not UNIVERSAL_CURVE_EJ_EC_MIN <= ratio <= UNIVERSAL_CURVE_EJ_EC_MAX:
        raise ValueError(
            f"E_J / E_C = {ratio:.1f} outside the universal-curve fitted "
            f"domain [{UNIVERSAL_CURVE_EJ_EC_MIN}, {UNIVERSAL_CURVE_EJ_EC_MAX}]"
        )
    s = math.sqrt(e_c_ghz / e_j_ghz)
    return 1.0 / (1.0 + UNIVERSAL_CURVE_A * s + UNIVERSAL_CURVE_B * s * s)


def solve_ec_for_f01(
    e_j_ghz: float, f01_ghz: float, lo_ghz: float = 0.05, hi_ghz: float = 0.40
) -> float:
    """``E_C`` that reproduces ``f01`` at fixed ``E_J`` (bisection, exact diag).

    Route (a): f01-anchored. The result eats the measured ``f01`` — label
    any spectrum built from it as f01-anchored, never as a prediction.

    Raises ``ValueError`` when ``f01_ghz`` lies outside the spectrum
    reachable on ``[lo_ghz, hi_ghz]`` (an unbracketed target has no
    solution; returning an endpoint would silently misreport the fit).
    """
    if e_j_ghz <= 0 or f01_ghz <= 0:
        raise ValueError("require E_J > 0, f01 > 0")
    if not 0.0 < lo_ghz < hi_ghz:
        raise ValueError("require 0 < lo < hi")
    f_lo, _ = transmon_spectrum(e_j_ghz, lo_ghz)
    f_hi, _ = transmon_spectrum(e_j_ghz, hi_ghz)
    if not f_lo <= f01_ghz <= f_hi:
        raise ValueError(
            f"f01 = {f01_ghz} GHz is outside the bracketed range "
            f"[{f_lo:.4f}, {f_hi:.4f}] GHz on E_C in [{lo_ghz}, {hi_ghz}] GHz"
        )
    for _ in range(60):
        mid = 0.5 * (lo_ghz + hi_ghz)
        f, _ = transmon_spectrum(e_j_ghz, mid)
        if f < f01_ghz:
            lo_ghz = mid
        else:
            hi_ghz = mid
    return 0.5 * (lo_ghz + hi_ghz)


def solve_ec_for_alpha(
    e_j_ghz: float, alpha_mhz: float, lo_ghz: float = 0.05, hi_ghz: float = 0.40
) -> float:
    """``E_C`` that reproduces ``alpha`` at fixed ``E_J`` (universal curve).

    Route (a2): alpha-anchored. The result eats the measured ``alpha`` —
    label any spectrum built from it as alpha-anchored, never as a
    prediction.

    The inversion is restricted to the universal curve's fitted domain
    ``E_J / E_C`` in [30, 300]: the bisection bracket is intersected with
    ``[E_J / 300, E_J / 30]`` and the target must be bracketed there.
    Raises ``ValueError`` when the target is unreachable in that domain
    (unbracketed target or empty domain intersection) instead of returning
    an extrapolated endpoint.
    """
    if e_j_ghz <= 0 or alpha_mhz >= 0:
        raise ValueError("require E_J > 0 and alpha < 0 (MHz)")
    if not 0.0 < lo_ghz < hi_ghz:
        raise ValueError("require 0 < lo < hi")
    # Restrict the bracket to the universal curve's fitted domain.
    lo_eff = max(lo_ghz, e_j_ghz / UNIVERSAL_CURVE_EJ_EC_MAX)
    hi_eff = min(hi_ghz, e_j_ghz / UNIVERSAL_CURVE_EJ_EC_MIN)
    if lo_eff >= hi_eff:
        raise ValueError(
            f"no E_C in [{lo_ghz}, {hi_ghz}] GHz satisfies E_J / E_C in "
            f"[{UNIVERSAL_CURVE_EJ_EC_MIN}, {UNIVERSAL_CURVE_EJ_EC_MAX}] "
            f"at E_J = {e_j_ghz} GHz"
        )
    def _alpha_curve(e_c: float) -> float:
        s = math.sqrt(e_c / e_j_ghz)
        return -e_c * (1.0 + UNIVERSAL_CURVE_A * s + UNIVERSAL_CURVE_B * s * s) * 1000.0

    a_lo = _alpha_curve(lo_eff)
    a_hi = _alpha_curve(hi_eff)
    if not a_hi <= alpha_mhz <= a_lo:
        raise ValueError(
            f"alpha = {alpha_mhz} MHz is outside the bracketed range "
            f"[{a_hi:.1f}, {a_lo:.1f}] MHz on E_C in [{lo_eff:.4f}, "
            f"{hi_eff:.4f}] GHz (universal-curve domain E_J / E_C in "
            f"[{UNIVERSAL_CURVE_EJ_EC_MIN}, {UNIVERSAL_CURVE_EJ_EC_MAX}])"
        )
    for _ in range(60):
        mid = 0.5 * (lo_eff + hi_eff)
        a = _alpha_curve(mid)
        if a > alpha_mhz:  # |a| too small -> need larger E_C
            lo_eff = mid
        else:
            hi_eff = mid
    return 0.5 * (lo_eff + hi_eff)


def _strip_ratio_k(width_um: float, gap_um: float) -> float:
    """``K(k') / K(k)`` for a coplanar strip of width ``w``, gap ``g``."""
    k = width_um / (width_um + 2.0 * gap_um)
    return float(ellipk(1.0 - k * k) / ellipk(k * k))


def transmon_cross_capacitance_ff(
    cross_length_um: float,
    claw_length_um: float,
    ground_spacing_um: float,
    cross_width_um: float = 30.0,
    cross_gap_um: float = 30.0,
    claw_width_um: float = 15.0,
    claw_gap_um: float = CLAW_GAP_UM,
) -> tuple[float, float, float]:
    """Analytic ``(C_cross_to_ground, C_cross_to_claw, C_Sigma)`` in fF.

    ``cross_length_um`` is the arm half-length from the island centre
    (Qiskit Metal ``TransmonCross`` convention). The ground term applies
    the coplanar-strip conformal formula to the ground-facing perimeter
    ``8 * cross_length - 2 * overlap`` with effective width
    ``w_eff = cross_width + cross_gap``; the claw term applies the same
    formula to the two fingers times the screening factor
    ``0.15 + 0.56 / ground_spacing`` plus a 1.3 fF end-effect intercept.
    """
    for name, v in (
        ("cross_length_um", cross_length_um),
        ("claw_length_um", claw_length_um),
        ("ground_spacing_um", ground_spacing_um),
        ("cross_width_um", cross_width_um),
        ("cross_gap_um", cross_gap_um),
        ("claw_width_um", claw_width_um),
        ("claw_gap_um", claw_gap_um),
    ):
        if v <= 0:
            raise ValueError(f"{name} must be positive, got {v}")
    # Finger/arm overlap along the claw arm, per side.
    overlap = max(
        0.0,
        claw_length_um
        - (cross_gap_um + ground_spacing_um + claw_gap_um + claw_width_um),
    )
    c_per_um = EPS0 * EPS_EFF * 1e-6 * 1e15  # fF per um of strip length
    c_ground = (
        c_per_um
        * _strip_ratio_k(cross_width_um + cross_gap_um, cross_gap_um)
        * (8.0 * cross_length_um - 2.0 * overlap)
    )
    screen = CLAW_SCREEN_A + CLAW_SCREEN_B / ground_spacing_um
    c_claw = (
        c_per_um * _strip_ratio_k(claw_width_um, claw_gap_um) * (2.0 * overlap) * screen
        + CLAW_INTERCEPT_FF
    )
    return float(c_ground), float(c_claw), float(c_ground + c_claw)


def rms_pct(predicted: list[float], measured: list[float]) -> float:
    """Root-mean-square relative error in percent."""
    if len(predicted) != len(measured) or not predicted:
        raise ValueError("predicted and measured must be non-empty and equal-length")
    pred = np.asarray(predicted, dtype=float)
    meas = np.asarray(measured, dtype=float)
    return float(np.sqrt(np.mean(((pred - meas) / meas * 100.0) ** 2)))


class TransmonPrediction(BaseModel):
    """One analytic transmon prediction (geometry -> spectrum)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = Field(default=TRANSMON_PREDICTION_SCHEMA)
    e_j_ghz: float = Field(gt=0)
    e_c_ghz: float = Field(gt=0)
    f01_ghz: float
    alpha_mhz: float
    ec_source: str = Field(
        description="How E_C was obtained: 'geometry_analytic', "
        "'geometry_hfss', 'f01_anchored', 'alpha_anchored', 'loo_family'."
    )
    c_sigma_ff: float | None = Field(
        default=None, description="Total island capacitance (fF), if geometry-based."
    )
    l_s_ph: float = Field(
        default=0.0,
        ge=0,
        description="Junction series inductance (pH); 0 = ideal cosine "
        "(default, ch. 20 §7 S1).",
    )
    l_s_source: str = Field(
        default="none",
        description="L_s provenance: 'measured', 'magnetostatic', "
        "'fitted', or 'none' (L_s = 0). A fitted value is labelled as "
        "such, never as a measurement.",
    )
    e_l_ghz: float | None = Field(
        default=None, description="E_L / h (GHz); None at L_s = 0."
    )
    r: float = Field(
        default=0.0, description="Series-inductance parameter r = E_J / (4 E_L)."
    )
    e_j2_ghz: float = Field(
        default=0.0, description="Second-harmonic energy E_J2 (GHz); 0 at L_s = 0."
    )
    warnings: list[str] = Field(default_factory=list)
    method: str = Field(
        description="Exact charge-basis diagonalisation (Koch et al. 2007), "
        "ncut=40, convergence-checked at ncut+20."
    )
    status: str = Field(
        default="ANALYTICAL_ONLY",
        description="ANALYTICAL_ONLY: Hamiltonian from caller-supplied "
        "energies/geometry, no EM-extracted capacitance. Never field-solved.",
    )
    assumptions: list[str] = Field(default_factory=list)
    provenance: dict[str, str] = Field(default_factory=dict)


def predict_from_geometry(
    l_j_nh: float,
    cross_length_um: float,
    claw_length_um: float,
    ground_spacing_um: float,
    cross_width_um: float = 30.0,
    cross_gap_um: float = 30.0,
    claw_width_um: float = 15.0,
    claw_gap_um: float = CLAW_GAP_UM,
    l_s_ph: float = 0.0,
    l_s_source: str = "none",
    c_j_ff: float = CJ_DEFAULT_FF,
) -> TransmonPrediction:
    """Route (b): predict ``(f01, alpha)`` from ``L_J`` + cross geometry.

    ``E_J`` from ``L_J``; ``E_C = e^2 / (2 C_Sigma)`` with ``C_Sigma`` from
    the analytic conformal model; spectrum from exact charge-basis
    diagonalisation. Honest label: geometry prediction (no measured
    ``f01`` / ``alpha`` input).

    ``l_s_ph`` adds the junction series inductance (theory ch. 20 §7 S1;
    default 0 = ideal cosine). A nonzero ``L_s`` requires its provenance
    in ``l_s_source`` (``'measured'``, ``'magnetostatic'``, or
    ``'fitted'``); it is never silently fitted, and a fitted value is
    labelled as such in the result.
    """
    e_j = ej_ghz_from_lj_nh(l_j_nh)
    c_ground, c_claw, c_sigma = transmon_cross_capacitance_ff(
        cross_length_um,
        claw_length_um,
        ground_spacing_um,
        cross_width_um,
        cross_gap_um,
        claw_width_um,
        claw_gap_um,
    )
    e_c = ec_ghz_from_capacitance_ff(c_sigma)
    if l_s_ph == 0.0:
        f01, alpha = transmon_spectrum(e_j, e_c)
        series: SeriesLTransmonSpectrum | None = None
    else:
        series = transmon_spectrum_series_l(
            e_j, e_c, l_s_ph, c_j_ff=c_j_ff, l_s_source=l_s_source
        )
        f01, alpha = series.f01_ghz, series.alpha_mhz
    assumptions = [
        f"C_cross_to_ground = {c_ground:.1f} fF (conformal strip, "
        f"w_eff = w + g); C_cross_to_claw = {c_claw:.2f} fF (screened "
        "strip + 1.3 fF intercept); C_Sigma = "
        f"{c_sigma:.1f} fF (SQuADDS convention: claw-to-ground excluded).",
        "Silicon eps_r = 11.45, eps_eff = 6.225 (effective-medium model).",
        "Single junction, single mode, zero flux, ng = 0; charge "
        "dispersion (<= 0.54 kHz on WM1) neglected.",
    ]
    if series is None:
        method = (
            "Exact charge-basis diagonalisation (Koch et al., PRA 76, "
            "042319 (2007), Eq. 3), ncut=40, convergence-checked at ncut+20; "
            "E_C from the analytic conformal TransmonCross capacitance model "
            "(this module)."
        )
        assumptions.append(
            "Ideal cosine junction (L_s = 0). A physical series "
            "inductance (~10 pH, Kim et al.) reduces |alpha| by only "
            "~0.2-0.3% (theory ch. 20 §2.3) — it does NOT explain the "
            "~10% |alpha| systematic; the remaining gap is a capacitance-"
            "extraction systematic (~6%) plus ~5% device scatter."
        )
    else:
        method = (
            "U_eff adiabatic elimination + exact charge-basis "
            "diagonalisation (theory ch. 20 §1.2, §7 S1), ncut=40, "
            "convergence-checked at ncut+20; E_C from the analytic "
            "conformal TransmonCross capacitance model (this module)."
        )
        assumptions.append(
            f"Series inductance L_s = {l_s_ph:g} pH "
            f"(source: {l_s_source}); E_L/h = {series.e_l_ghz:.1f} GHz, "
            f"r = E_J/(4 E_L) = {series.r:.2e}, E_J2 = "
            f"{series.e_j2_ghz * 1000.0:.2f} MHz."
        )
        if l_s_source == "fitted":
            assumptions.append(
                "L_s is a FITTED value, not a measurement — see the "
                "joint f01/alpha diagnosis (S1 rule) before quoting it."
            )
        assumptions.extend(series.assumptions[1:])
    return TransmonPrediction(
        e_j_ghz=e_j,
        e_c_ghz=e_c,
        f01_ghz=f01,
        alpha_mhz=alpha,
        ec_source="geometry_analytic",
        c_sigma_ff=c_sigma,
        l_s_ph=l_s_ph,
        l_s_source="none" if series is None else l_s_source,
        e_l_ghz=None if series is None else series.e_l_ghz,
        r=0.0 if series is None else series.r,
        e_j2_ghz=0.0 if series is None else series.e_j2_ghz,
        warnings=[] if series is None else list(series.warnings),
        method=method,
        assumptions=assumptions,
        provenance={
            "reference": "Koch et al., PRA 76, 042319 (2007); Shanto et al., "
            "Quantum 8, 1465 (2024)",
            "validation": "SQuADDS WM1 qubit_1-6: f01 RMS 5.86%, alpha RMS "
            "13.45% (2026-12-07)",
        },
    )


def predict_f01_anchored(l_j_nh: float, f01_ghz: float) -> TransmonPrediction:
    """Route (a): ``E_C`` from ``(E_J, measured f01)``; predict ``alpha``.

    F01-ANCHORED — a consistency check of the transmon model + ``L_J``,
    not a geometry prediction. Never present it as one.
    """
    e_j = ej_ghz_from_lj_nh(l_j_nh)
    e_c = solve_ec_for_f01(e_j, f01_ghz)
    _, alpha = transmon_spectrum(e_j, e_c)
    return TransmonPrediction(
        e_j_ghz=e_j,
        e_c_ghz=e_c,
        f01_ghz=f01_ghz,
        alpha_mhz=alpha,
        ec_source="f01_anchored",
        method="Exact charge-basis diagonalisation (Koch et al. 2007); "
        "E_C solved from the measured f01 by bisection on the exact spectrum.",
        assumptions=[
            "F01-ANCHORED: uses the measured f01 as input. Consistency "
            "check only — not a geometry prediction.",
            "Single junction, single mode, zero flux, ng = 0.",
        ],
        provenance={
            "validation": "SQuADDS WM1 qubit_1-6: alpha RMS 0.006% (2026-12-07)",
        },
    )


__all__ = [
    "CHARGE_CONVERGENCE_OFFSET",
    "CHARGE_CONVERGENCE_TOL_REL",
    "CHARGE_CUTOFF_DEFAULT",
    "CJ_DEFAULT_FF",
    "CLAW_GAP_UM",
    "CLAW_INTERCEPT_FF",
    "CLAW_SCREEN_A",
    "CLAW_SCREEN_B",
    "EC_GHZ_PER_FF",
    "EJ_GHZ_PER_NH",
    "EL_GHZ_PER_NH",
    "EPS0",
    "EPS_EFF",
    "EPS_R_SILICON",
    "LS_FIT_MAX_PH",
    "LS_JOINT_RATIO_MAX",
    "LS_PHYSICAL_PH",
    "LS_PHYSICAL_UNCERTAINTY_PH",
    "LS_SOURCES",
    "SERIES_L_ADIABATIC_MIN_RATIO",
    "SERIES_L_TRUNCATION_R_MAX",
    "TRANSMON_PREDICTION_SCHEMA",
    "UEFF_GRID_POINTS",
    "UEFF_HARMONICS",
    "UNIVERSAL_CURVE_A",
    "UNIVERSAL_CURVE_B",
    "UNIVERSAL_CURVE_EJ_EC_MAX",
    "UNIVERSAL_CURVE_EJ_EC_MIN",
    "SeriesLJointDiagnosis",
    "SeriesLTransmonSpectrum",
    "TransmonPrediction",
    "alpha_ratio_from_ej_ec",
    "ec_ghz_from_capacitance_ff",
    "ej_ghz_from_lj_nh",
    "el_ghz_from_ls_ph",
    "joint_ls_diagnosis",
    "predict_f01_anchored",
    "predict_from_geometry",
    "rms_pct",
    "series_inductance_ratio",
    "solve_ec_for_alpha",
    "solve_ec_for_f01",
    "solve_ls_for_alpha",
    "solve_ls_for_f01",
    "transmon_cross_capacitance_ff",
    "transmon_spectrum",
    "transmon_spectrum_series_l",
]
