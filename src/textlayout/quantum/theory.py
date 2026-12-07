"""Analytic theory calculators: JPA gain, frequency conversion, SQUID flux
modulation, squeezing / noise budget, the flux quantum, low-temperature
CPW kinetic inductance, Mattis-Bardeen surface impedance, TLS loss
budgets, a superconducting-materials lookup table, and travelling-wave
parametric amplifier (TWPA) models: asymmetric-SQUID / SNAIL Kerr
reversal, the coupled-mode TWPA gain with dispersion + Kerr + phase
mismatch (gamma-free ratio method), inverse-Kerr phase matching, and
the balanced-TWPA leakage / ripple model.

These are closed-form, linearised, single-mode models. They are design
estimates, not solver evidence: every result carries its ``assumptions``,
validity ``warnings``, and ``references``, and a result outside its model's
domain is returned with ``valid=False`` and the affected values set to
``None`` rather than extrapolated silently.

Conventions
-----------
- All frequencies and rates are cyclic frequencies in Hz: a linewidth
  ``kappa_hz`` means ``kappa / (2*pi)`` in Hz. Every formula here is
  homogeneous in frequency, so the convention cancels as long as inputs are
  consistent.
- Noise is quoted in photons with the symmetrised vacuum variance ``1/2``
  (so a phase-preserving amplifier at large gain adds ``1/2`` photon, the
  Caves bound).

Theory chapters 12-17, 21 and 22 of the theory-foundation notes
(``~/workspace/goals/text-to-layout-q1/files/theory-foundation/``) are the
prose companions to these calculators; the filenames cited in
``references`` are the chapter files in that directory. Chapter 20
(parasitic inductance) is the companion to the series-inductance shift,
resonator parasitic budget, mutual-inductance bound, flux crosstalk,
wirebond/airbridge calculators, and the SQUID loop-inductance gate in
this module. Chapter 21 (multi-channel loss budget) is the companion to
``loss_budget``: every channel is a range with provenance and a
measurement status, and the total Q / T1 is an interval plus a seeded
Monte Carlo distribution, never a single predicted number.
"""

from __future__ import annotations

import math
import random
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields, is_dataclass, replace
from typing import Any, ClassVar

# Exact SI defining constants.
PLANCK_J_S = 6.626_070_15e-34
ELEMENTARY_CHARGE_C = 1.602_176_634e-19
BOLTZMANN_J_PER_K = 1.380_649e-23
SPEED_OF_LIGHT_M_PER_S = 299_792_458.0
# CODATA vacuum permeability (not exact since the 2019 SI redefinition;
# differs from 4*pi*1e-7 by ~5e-10 relative, negligible here).
VACUUM_PERMEABILITY_H_PER_M = 1.256_637_061_27e-6


def flux_quantum_wb() -> float:
    """Superconducting flux quantum ``Phi0 = h / (2e)`` in weber.

    From the exact SI constants this is ``2.0678338484619...e-15 Wb``.
    """
    return PLANCK_J_S / (2.0 * ELEMENTARY_CHARGE_C)


def ab_phase_rad(flux_wb: float) -> float:
    """Aharonov-Bohm / Josephson phase ``2*pi*Phi/Phi0`` for a flux in weber."""
    _finite("flux_wb", flux_wb)
    return 2.0 * math.pi * flux_wb / flux_quantum_wb()


def phase_from_flux_ratio(flux_ratio: float) -> float:
    """Phase ``2*pi*(Phi/Phi0)`` for flux given in units of ``Phi0``."""
    _finite("flux_ratio", flux_ratio)
    return 2.0 * math.pi * flux_ratio


def _finite(name: str, value: float) -> float:
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return value


def _positive(name: str, value: float) -> float:
    _finite(name, value)
    if value <= 0.0:
        raise ValueError(f"{name} must be positive, got {value!r}")
    return value


def _nonnegative(name: str, value: float) -> float:
    _finite(name, value)
    if value < 0.0:
        raise ValueError(f"{name} must be non-negative, got {value!r}")
    return value


def _jsonable(value: Any) -> Any:
    """Recursively convert dataclasses / tuples / mappings to JSON types."""
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: _jsonable(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(v) for v in value]
    return value


@dataclass(frozen=True)
class TheoryResult:
    """Shared evidence-style serialisation for calculator results."""

    valid: bool
    assumptions: tuple[str, ...]
    warnings: tuple[str, ...]
    references: tuple[str, ...]

    _calculator: ClassVar[str] = "theory"

    def to_dict(self) -> dict[str, Any]:
        """Evidence-style dict: schema, validity, values, gates, references."""
        meta = {"valid", "assumptions", "warnings", "references"}
        values = {
            f.name: _jsonable(getattr(self, f.name))
            for f in fields(self)
            if f.name not in meta and not f.name.startswith("_")
        }
        return {
            "schema": f"textlayout.theory.{self._calculator}.v1",
            "calculator": self._calculator,
            "valid": self.valid,
            "values": values,
            "assumptions": list(self.assumptions),
            "warnings": list(self.warnings),
            "references": list(self.references),
        }


# --------------------------------------------------------------------------
# 1. Josephson parametric amplifier (non-degenerate, phase-preserving)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class JpaGainResult(TheoryResult):
    _calculator: ClassVar[str] = "jpa-gain"
    f_signal_hz: float = 0.0
    kappa_ext_hz: float = 0.0
    kappa_int_hz: float = 0.0
    kappa_total_hz: float = 0.0
    g_p_hz: float = 0.0
    rho: float = 0.0
    detuning_hz: float = 0.0
    reflection_amplitude_magnitude: float | None = None
    gain_linear: float | None = None
    gain_db: float | None = None
    gain_on_resonance_linear: float | None = None
    gain_on_resonance_db: float | None = None
    bandwidth_3db_hz: float | None = None
    gain_bandwidth_product_hz: float | None = None
    n_add_photons: float | None = None
    noise_temperature_k: float | None = None
    saturation_flag: str = "unknown"


_JPA_ASSUMPTIONS = (
    "Linearised single-mode reflection model: signal and idler share the "
    "same total linewidth kappa = kappa_ext + kappa_int, pump undepleted "
    "and fixed at the signal+idler sum frequency, so the idler detuning "
    "is the mirror of the signal detuning delta. Conjugating the idler "
    "equation makes both diagonal terms kappa/2 + i*delta.",
    "Reflection amplitude r(delta) = kappa_ext*(kappa/2 + i*delta)/D - 1 "
    "with D = (kappa/2 + i*delta)^2 - g_p^2; power gain G = |r|^2. "
    "On resonance and lossless this gives r = (1+rho^2)/(1-rho^2) with "
    "rho = 2*g_p/kappa, so G(rho=0) = 1 and G diverges at rho = 1.",
    "3 dB bandwidth is solved exactly from |r(delta)|^2 = G(0)/2 within "
    "this model; at high gain it approaches kappa/sqrt(G(0)) (constant "
    "gain-bandwidth product), and the reported product is the computed "
    "bandwidth * sqrt(G(0)).",
    "Added noise assumes vacuum signal/idler/internal-loss ports; no "
    "thermal occupation, pump noise, or Kerr saturation is modelled.",
)
_JPA_REFERENCES = (
    "theory-foundation/12-parametric-amplification-jpa.md",
    "Yurke & Buks, J. Lightwave Technol. 24, 5054 (2006)",
    "Castellanos-Beltran & Lehnert, Appl. Phys. Lett. 91, 083509 (2007)",
    "Bergeal et al., Nature 465, 64 (2010)",
    "Caves, Phys. Rev. D 26, 1817 (1982)",
)


def jpa_gain(
    *,
    f_signal_hz: float,
    kappa_ext_hz: float,
    kappa_int_hz: float = 0.0,
    g_p_hz: float | None = None,
    rho: float | None = None,
    detuning_hz: float = 0.0,
) -> JpaGainResult:
    """Resonant non-degenerate JPA gain, bandwidth, and added noise.

    Exactly one of ``g_p_hz`` (pump coupling) and ``rho = 2*g_p/kappa_total``
    must be given. ``rho >= 1`` is above the parametric-oscillation
    threshold: the linear amplifier model is invalid there and gain values
    are returned as ``None`` with ``valid=False``.
    """
    _positive("f_signal_hz", f_signal_hz)
    _positive("kappa_ext_hz", kappa_ext_hz)
    _nonnegative("kappa_int_hz", kappa_int_hz)
    _finite("detuning_hz", detuning_hz)
    if (g_p_hz is None) == (rho is None):
        raise ValueError("give exactly one of g_p_hz and rho")
    kappa = kappa_ext_hz + kappa_int_hz
    if rho is None:
        assert g_p_hz is not None
        _nonnegative("g_p_hz", g_p_hz)
        rho_value = 2.0 * g_p_hz / kappa
        g_value = g_p_hz
    else:
        _nonnegative("rho", rho)
        rho_value = rho
        g_value = rho * kappa / 2.0

    warnings: list[str] = []
    if rho_value >= 1.0:
        warnings.append(
            f"rho={rho_value:g} >= 1: at/above the parametric-oscillation "
            "threshold; the linear amplifier model is invalid and no gain "
            "is quoted."
        )
        return JpaGainResult(
            valid=False,
            assumptions=_JPA_ASSUMPTIONS,
            warnings=tuple(warnings),
            references=_JPA_REFERENCES,
            f_signal_hz=f_signal_hz,
            kappa_ext_hz=kappa_ext_hz,
            kappa_int_hz=kappa_int_hz,
            kappa_total_hz=kappa,
            g_p_hz=g_value,
            rho=rho_value,
            detuning_hz=detuning_hz,
            saturation_flag="above-threshold",
        )

    def reflection(delta: float) -> complex:
        # Fixed-pump susceptibility: signal detuning +delta, idler detuning
        # -delta; conjugating the idler gives both diagonals kappa/2+i*delta,
        # so D = (kappa/2 + i*delta)^2 - g_p^2 (complex, not real).
        diag = complex(kappa / 2.0, delta)
        return kappa_ext_hz * diag / (diag**2 - g_value**2) - 1.0

    r_detuned = reflection(detuning_hz)
    gain = abs(r_detuned) ** 2
    gain0 = abs(reflection(0.0)) ** 2

    # Exact 3 dB bandwidth: solve |r(delta)|^2 = gain0/2 for x = delta^2.
    # With B=(kappa/2)^2-g_p^2 and C=kappa_ext*kappa/2-B,
    # |r|^2 = ((C+x)^2 + (kappa_ext-kappa)^2 x) / ((B-x)^2 + kappa^2 x).
    # Only meaningful when gain0 > 2, since |r| -> 1 far off resonance.
    bandwidth: float | None = None
    if gain0 > 2.0:
        b_coef = (kappa / 2.0) ** 2 - g_value**2
        c_coef = kappa_ext_hz * kappa / 2.0 - b_coef
        target = gain0 / 2.0
        qa = 1.0 - target
        qb = (
            2.0 * c_coef
            + (kappa_ext_hz - kappa) ** 2
            - target * (-2.0 * b_coef + kappa**2)
        )
        qc = c_coef**2 - target * b_coef**2
        disc = qb**2 - 4.0 * qa * qc
        roots = [
            (-qb + s * math.sqrt(max(disc, 0.0))) / (2.0 * qa) for s in (1.0, -1.0)
        ]
        positive = [x for x in roots if x > 0.0]
        if positive:
            bandwidth = 2.0 * math.sqrt(min(positive))
    else:
        warnings.append(
            "peak gain <= 3 dB: a 3 dB bandwidth is undefined because the "
            "gain returns to unity reflection off resonance."
        )

    # Input-referred added noise from idler + internal-loss vacuum ports:
    # a_out = mu*a_in + nu*b_in^dagger + mu_int*c_in + nu_int*d_in^dagger.
    diag = complex(kappa / 2.0, detuning_hz)
    denom = diag**2 - g_value**2
    nu = kappa_ext_hz * g_value / denom
    mu_int = math.sqrt(kappa_ext_hz * kappa_int_hz) * diag / denom
    nu_int = g_value * math.sqrt(kappa_ext_hz * kappa_int_hz) / denom
    n_add: float | None = None
    if gain > 1e-12:
        n_add = (abs(nu) ** 2 + abs(mu_int) ** 2 + abs(nu_int) ** 2) / (2.0 * gain)
    else:
        warnings.append(
            "gain is ~0 at this detuning (critical coupling): input-referred "
            "added noise diverges and is not quoted."
        )
    if kappa_int_hz > 0.0:
        caves = 0.5 * (1.0 - 1.0 / gain) if gain > 1.0 else 0.0
        if n_add is not None and n_add > caves + 1e-12:
            warnings.append(
                "kappa_int > 0: internal loss raises the added noise above "
                "the phase-preserving quantum limit 0.5*(1-1/G)."
            )
        else:
            warnings.append(
                "kappa_int > 0: internal loss is present; added noise "
                "exceeds the lossless quantum limit at useful gain."
            )

    if rho_value < 0.8:
        saturation = "low"
    elif rho_value < 0.95:
        saturation = "elevated"
    else:
        saturation = "high"
        warnings.append(
            "rho close to 1: high saturation risk — the linear model "
            "saturates at low input power; no P1dB is quoted without a "
            "nonlinearity (Kerr) input."
        )

    return JpaGainResult(
        valid=True,
        assumptions=_JPA_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_JPA_REFERENCES,
        f_signal_hz=f_signal_hz,
        kappa_ext_hz=kappa_ext_hz,
        kappa_int_hz=kappa_int_hz,
        kappa_total_hz=kappa,
        g_p_hz=g_value,
        rho=rho_value,
        detuning_hz=detuning_hz,
        reflection_amplitude_magnitude=abs(r_detuned),
        gain_linear=gain,
        gain_db=10.0 * math.log10(gain) if gain > 0.0 else None,
        gain_on_resonance_linear=gain0,
        gain_on_resonance_db=10.0 * math.log10(gain0) if gain0 > 0.0 else None,
        bandwidth_3db_hz=bandwidth,
        gain_bandwidth_product_hz=(
            bandwidth * math.sqrt(gain0) if bandwidth is not None else None
        ),
        n_add_photons=n_add,
        noise_temperature_k=(
            n_add * PLANCK_J_S * f_signal_hz / BOLTZMANN_J_PER_K
            if n_add is not None
            else None
        ),
        saturation_flag=saturation,
    )


# --------------------------------------------------------------------------
# 2. Frequency conversion (cooperativity)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ConversionResult(TheoryResult):
    _calculator: ClassVar[str] = "conversion-efficiency"
    g_hz: float = 0.0
    kappa_a_hz: float = 0.0
    kappa_b_hz: float = 0.0
    cooperativity: float = 0.0
    eta: float = 0.0
    eta_on_resonance: float = 0.0
    bandwidth_3db_hz: float | None = None
    n_add_photons: float | None = None


_CONVERSION_ASSUMPTIONS = (
    "Beam-splitter (state-swap) conversion between modes a and b with "
    "cooperativity C = 4*g^2/(kappa_a*kappa_b); kappa_a/kappa_b are total "
    "linewidths and extraction_a/extraction_b are the port fractions "
    "kappa_ext/kappa (1 = lossless extraction).",
    "eta(delta_a, delta_b) = extraction_a*extraction_b * 4C / "
    "|(1+2i*delta_a/kappa_a)(1+2i*delta_b/kappa_b) + C|^2, reducing to "
    "4C/(1+C)^2 on resonance at unit extraction (eta=1 at C=1).",
    "3 dB bandwidth scans the input frequency with the difference-"
    "frequency pump fixed, so the output detuning moves with the input: "
    "delta_b = delta_a. It is solved from the same eta formula.",
    "Added noise is the beam-splitter loss-port estimate "
    "((1-eta)/eta)*(n_thermal + 1/2) referred to the input.",
)
_CONVERSION_REFERENCES = (
    "theory-foundation/13-frequency-conversion.md",
    "Clerk et al., Rev. Mod. Phys. 82, 1155 (2010)",
    "Andrews et al., Nat. Phys. 10, 321 (2014)",
)


def conversion_efficiency(
    *,
    g_hz: float,
    kappa_a_hz: float,
    kappa_b_hz: float,
    detuning_a_hz: float = 0.0,
    detuning_b_hz: float = 0.0,
    extraction_a: float = 1.0,
    extraction_b: float = 1.0,
    thermal_occupation: float = 0.0,
) -> ConversionResult:
    """Cooperativity-limited conversion efficiency, bandwidth, added noise."""
    _nonnegative("g_hz", g_hz)
    _positive("kappa_a_hz", kappa_a_hz)
    _positive("kappa_b_hz", kappa_b_hz)
    _finite("detuning_a_hz", detuning_a_hz)
    _finite("detuning_b_hz", detuning_b_hz)
    for name, value in (("extraction_a", extraction_a), ("extraction_b", extraction_b)):
        _finite(name, value)
        if not 0.0 < value <= 1.0:
            raise ValueError(f"{name} must be in (0, 1], got {value!r}")
    _nonnegative("thermal_occupation", thermal_occupation)

    coop = 4.0 * g_hz**2 / (kappa_a_hz * kappa_b_hz)
    extraction = extraction_a * extraction_b

    def eta_at(delta_a: float, delta_b: float) -> float:
        denom = (
            complex(1.0, 2.0 * delta_a / kappa_a_hz)
            * complex(1.0, 2.0 * delta_b / kappa_b_hz)
            + coop
        )
        return extraction * 4.0 * coop / abs(denom) ** 2

    eta = eta_at(detuning_a_hz, detuning_b_hz)
    eta0 = eta_at(0.0, 0.0)

    warnings: list[str] = []
    if coop > 1.0:
        warnings.append(
            f"C={coop:g} > 1: past impedance matching — eta decreases as C "
            "grows beyond 1 (overcoupled conversion); more coupling is not "
            "more efficiency."
        )
    if extraction < 1.0:
        warnings.append(
            "extraction < 1: internal loss caps eta below the "
            "cooperativity limit 4C/(1+C)^2."
        )

    bandwidth: float | None = None
    if eta0 > 0.0:
        half = eta0 / 2.0
        lo, hi = 0.0, max(kappa_a_hz, kappa_b_hz)
        while eta_at(hi, hi) > half and hi < 1e7 * max(kappa_a_hz, kappa_b_hz):
            hi *= 2.0
        for _ in range(200):
            mid = 0.5 * (lo + hi)
            if eta_at(mid, mid) > half:
                lo = mid
            else:
                hi = mid
        bandwidth = 2.0 * 0.5 * (lo + hi)
    else:
        warnings.append("g = 0: no conversion; bandwidth and added noise undefined.")

    n_add: float | None = None
    if eta > 0.0:
        n_add = ((1.0 - eta) / eta) * (thermal_occupation + 0.5)

    return ConversionResult(
        valid=True,
        assumptions=_CONVERSION_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_CONVERSION_REFERENCES,
        g_hz=g_hz,
        kappa_a_hz=kappa_a_hz,
        kappa_b_hz=kappa_b_hz,
        cooperativity=coop,
        eta=eta,
        eta_on_resonance=eta0,
        bandwidth_3db_hz=bandwidth,
        n_add_photons=n_add,
    )


# --------------------------------------------------------------------------
# 3. SQUID flux modulation
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class SquidFluxResult(TheoryResult):
    _calculator: ClassVar[str] = "squid-flux-modulation"
    ic_total_a: float = 0.0
    asymmetry: float = 0.0
    flux_ratio: float = 0.0
    phase_rad: float = 0.0
    ic_a: float = 0.0
    ic_min_a: float = 0.0
    ej_hz: float = 0.0
    ec_hz: float = 0.0
    ej_ec_ratio: float = 0.0
    f01_hz: float | None = None
    df01_dflux_ratio_hz: float | None = None
    df01_dflux_hz_per_wb: float | None = None
    loop_inductance_ph: float = 0.0
    beta_l: float = 0.0


_SQUID_ASSUMPTIONS = (
    "Negligible loop inductance (beta_L << 1): Ic(Phi) = Ic_total * "
    "sqrt(cos^2(pi*Phi/Phi0) + d^2*sin^2(pi*Phi/Phi0)) with junction "
    "asymmetry d = (Ic1-Ic2)/(Ic1+Ic2); Ic_total = Ic1+Ic2 is the "
    "zero-flux critical current. The screening parameter is "
    "beta_L = 2*pi*L_loop*Ic_total/Phi0 (loop inductance from the SQUID "
    "arms / leads, theory ch. 20 §1, §7 S1); beta_L > 0.1 warns that the "
    "modulation depth is overestimated, beta_L >= 1 is hysteretic and "
    "the Ic(Phi) formula is invalid there.",
    "EJ(Phi) = Phi0*Ic(Phi)/(2*pi); transmon f01 ~= sqrt(8*EJ*EC) - EC "
    "with EJ, EC in frequency units (EJ/h, EC/h). This perturbative "
    "formula requires EJ/EC >> 1.",
    "df01/dPhi is the analytic derivative of that approximation; it is a "
    "flux-noise sensitivity estimate, not a coherence prediction.",
)
_SQUID_REFERENCES = (
    "theory-foundation/14-aharonov-bohm-flux.md",
    "theory-foundation/03-josephson-transmon.md",
    "theory-foundation/20-parasitic-inductance.md",
    "Koch et al., Phys. Rev. A 76, 042319 (2007)",
    "Schreier et al., Phys. Rev. B 77, 180502 (2008)",
)


def squid_flux_modulation(
    *,
    ic_total_a: float,
    ec_hz: float,
    flux_ratio: float = 0.0,
    asymmetry: float = 0.0,
    loop_inductance_ph: float = 0.0,
) -> SquidFluxResult:
    """SQUID ``Ic(Phi)``, ``EJ(Phi)``, transmon ``f01(Phi)``, ``df01/dPhi``.

    ``flux_ratio`` is ``Phi/Phi0``. Near half flux a symmetric SQUID has
    ``EJ -> 0`` and the transmon approximation fails: that is flagged, and
    ``f01`` is withheld (``valid=False``) once ``sqrt(8*EJ*EC) <= EC``.

    ``loop_inductance_ph`` is the SQUID loop (arms + leads) inductance
    (theory ch. 20 §1, §7 S1 — the same series inductance that shifts a
    transmon's ``alpha`` also screens a SQUID's flux modulation). The
    screening parameter ``beta_L = 2*pi*L_loop*Ic_total/Phi0`` gates the
    result: ``beta_L > 0.1`` warns, ``beta_L >= 1`` is hysteretic and the
    ``Ic(Phi)`` formula is invalid (``valid=False``, ``f01``/``df01/dPhi``
    withheld; ``ic_a``/``EJ`` are retained as the ``beta_L = 0`` values
    and flagged as such).
    """
    _positive("ic_total_a", ic_total_a)
    _positive("ec_hz", ec_hz)
    _finite("flux_ratio", flux_ratio)
    _finite("asymmetry", asymmetry)
    _nonnegative("loop_inductance_ph", loop_inductance_ph)
    if not -1.0 < asymmetry < 1.0:
        raise ValueError(f"asymmetry must be in (-1, 1), got {asymmetry!r}")

    x = flux_ratio
    factor = math.sqrt(
        math.cos(math.pi * x) ** 2 + asymmetry**2 * math.sin(math.pi * x) ** 2
    )
    ic = ic_total_a * factor
    ej_hz = flux_quantum_wb() * ic / (2.0 * math.pi) / PLANCK_J_S
    ratio = ej_hz / ec_hz
    beta_l = (
        2.0 * math.pi * loop_inductance_ph * 1e-12 * ic_total_a / flux_quantum_wb()
    )

    warnings: list[str] = []
    valid = True
    if beta_l > 0.1:
        warnings.append(
            f"beta_L = {beta_l:.3g} > 0.1: the SQUID loop inductance "
            f"({loop_inductance_ph:g} pH) is no longer negligible; the "
            "Ic(Phi) formula assumes beta_L << 1 and overestimates the "
            "modulation depth. Extract the loop inductance "
            "(magnetostatic) or use a full SQUID model."
        )
    if beta_l >= 1.0:
        valid = False
        warnings.append(
            f"beta_L = {beta_l:.3g} >= 1: hysteretic SQUID; the "
            "single-valued Ic(Phi) formula is invalid and f01/df01/dPhi "
            "are withheld. ic_a/EJ are the beta_L = 0 values, not valid "
            "at this loop inductance."
        )
    f01: float | None = None
    if beta_l >= 1.0:
        # f01 withheld: the Ic(Phi) -> EJ(Phi) chain is invalid.
        pass
    elif math.sqrt(8.0 * ej_hz * ec_hz) > ec_hz:
        f01 = math.sqrt(8.0 * ej_hz * ec_hz) - ec_hz
    else:
        valid = False
        warnings.append(
            "EJ/EC <= 1/8 at this flux: sqrt(8*EJ*EC) - EC is not positive; "
            "the transmon approximation is invalid and f01 is not quoted. "
            "Diagonalise the charge-basis Hamiltonian instead."
        )
    if ratio < 10.0 and valid:
        warnings.append(
            f"EJ/EC = {ratio:.3g} < 10: transmon perturbative f01 is "
            "inaccurate here (near half-flux EJ collapses for a symmetric "
            "SQUID); treat f01 and df/dPhi as rough estimates only."
        )

    df_dx: float | None = None
    if beta_l >= 1.0:
        # f01/df01/dPhi already withheld above (hysteretic SQUID).
        pass
    elif factor > 1e-12 and ej_hz > 0.0:
        # dIc/dx = Ic_total * pi*(d^2-1)*sin(2*pi*x) / (2*factor)
        dic_dx = (
            ic_total_a
            * math.pi
            * (asymmetry**2 - 1.0)
            * math.sin(2.0 * math.pi * x)
            / (2.0 * factor)
        )
        dej_dx = flux_quantum_wb() * dic_dx / (2.0 * math.pi) / PLANCK_J_S
        df_dx = math.sqrt(2.0 * ec_hz / ej_hz) * dej_dx
    else:
        warnings.append(
            "Ic(Phi) = 0 at half flux for a symmetric SQUID: Ic(Phi) has a "
            "cusp there and df01/dPhi is undefined in this model."
        )

    return SquidFluxResult(
        valid=valid,
        assumptions=_SQUID_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_SQUID_REFERENCES,
        ic_total_a=ic_total_a,
        asymmetry=asymmetry,
        flux_ratio=x,
        phase_rad=phase_from_flux_ratio(x),
        ic_a=ic,
        ic_min_a=abs(asymmetry) * ic_total_a,
        ej_hz=ej_hz,
        ec_hz=ec_hz,
        ej_ec_ratio=ratio,
        f01_hz=f01,
        df01_dflux_ratio_hz=df_dx,
        df01_dflux_hz_per_wb=(df_dx / flux_quantum_wb() if df_dx is not None else None),
        loop_inductance_ph=loop_inductance_ph,
        beta_l=beta_l,
    )


# --------------------------------------------------------------------------
# 4. Squeezing and noise budget (Caves bound)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class SqueezingNoiseResult(TheoryResult):
    _calculator: ClassVar[str] = "squeezing-noise-budget"
    r: float = 0.0
    squeezing_db: float = 0.0
    variance_squeezed: float = 0.5
    variance_antisqueezed: float = 0.5
    gain_linear: float | None = None
    gain_db: float | None = None
    caves_n_add_min: float | None = None
    claimed_n_add: float | None = None
    noise_temperature_k: float | None = None
    noise_temperature_basis: str = "none"


_SQUEEZING_ASSUMPTIONS = (
    "Pure squeezed vacuum: squeezed-quadrature variance e^{-2r}/2 and "
    "anti-squeezed e^{2r}/2 in units where vacuum variance is 1/2; "
    "squeezing in dB is 10*log10(e^{2r}) = 20*r*log10(e). Loss, which "
    "mixes in vacuum and degrades squeezing, is not modelled.",
    "Caves bound for a phase-preserving amplifier of power gain G: "
    "n_add >= 0.5*(1 - 1/G) photons referred to the input, approaching "
    "1/2 photon at large gain. A claimed n_add below the bound is "
    "unphysical for phase-preserving amplification.",
    "Noise temperature T = n_add*h*f/k_B at the stated frequency.",
)
_SQUEEZING_REFERENCES = (
    "theory-foundation/15-squeezing-input-output-floquet.md",
    "Caves, Phys. Rev. D 26, 1817 (1982)",
    "Clerk et al., Rev. Mod. Phys. 82, 1155 (2010)",
)

_DB_PER_R = 20.0 * math.log10(math.e)


def squeezing_noise_budget(
    *,
    r: float | None = None,
    squeezing_db: float | None = None,
    gain_linear: float | None = None,
    f_hz: float | None = None,
    claimed_n_add: float | None = None,
) -> SqueezingNoiseResult:
    """Squeezing level, quadrature variances, and the Caves noise bound.

    Give exactly one of ``r`` and ``squeezing_db``. If ``claimed_n_add`` and
    ``gain_linear`` are both given, a claim below the Caves bound returns
    ``valid=False``.
    """
    if (r is None) == (squeezing_db is None):
        raise ValueError("give exactly one of r and squeezing_db")
    if r is None:
        assert squeezing_db is not None
        _nonnegative("squeezing_db", squeezing_db)
        r_value = squeezing_db / _DB_PER_R
    else:
        _nonnegative("r", r)
        r_value = r
    if gain_linear is not None:
        _positive("gain_linear", gain_linear)
    if f_hz is not None:
        _positive("f_hz", f_hz)
    if claimed_n_add is not None:
        _nonnegative("claimed_n_add", claimed_n_add)

    warnings: list[str] = []
    valid = True
    caves: float | None = None
    if gain_linear is not None:
        if gain_linear >= 1.0:
            caves = 0.5 * (1.0 - 1.0 / gain_linear)
        else:
            warnings.append(
                "gain_linear < 1: the Caves phase-preserving amplifier bound "
                "does not apply to an attenuator; no bound is quoted."
            )
    if claimed_n_add is not None and caves is not None and claimed_n_add < caves - 1e-12:
        valid = False
        warnings.append(
            f"claimed n_add={claimed_n_add:g} is below the Caves bound "
            f"0.5*(1-1/G)={caves:g} for this gain: unphysical for "
            "phase-preserving amplification."
        )
    if r_value > 1.5:
        warnings.append(
            "r > 1.5 (>13 dB): pure-state squeezing at this level is "
            "extremely loss-sensitive; the no-loss assumption dominates "
            "the result."
        )

    n_for_temp = claimed_n_add if claimed_n_add is not None else caves
    basis = (
        "claimed_n_add"
        if claimed_n_add is not None
        else ("caves_bound" if caves is not None else "none")
    )
    temperature: float | None = None
    if n_for_temp is not None and f_hz is not None:
        temperature = n_for_temp * PLANCK_J_S * f_hz / BOLTZMANN_J_PER_K
    elif n_for_temp is not None:
        basis = "none (no frequency given)"

    return SqueezingNoiseResult(
        valid=valid,
        assumptions=_SQUEEZING_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_SQUEEZING_REFERENCES,
        r=r_value,
        squeezing_db=_DB_PER_R * r_value,
        variance_squeezed=math.exp(-2.0 * r_value) / 2.0,
        variance_antisqueezed=math.exp(2.0 * r_value) / 2.0,
        gain_linear=gain_linear,
        gain_db=(10.0 * math.log10(gain_linear) if gain_linear is not None else None),
        caves_n_add_min=caves,
        claimed_n_add=claimed_n_add,
        noise_temperature_k=temperature,
        noise_temperature_basis=basis,
    )



# --------------------------------------------------------------------------
# 5. Kinetic inductance of a superconducting film / CPW
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class KineticInductanceResult(TheoryResult):
    _calculator: ClassVar[str] = "kinetic-inductance"
    lambda_m: float = 0.0
    thickness_m: float = 0.0
    thickness_over_lambda: float = 0.0
    lk_sheet_h_per_sq: float = 0.0
    lk_sheet_ph_per_sq: float = 0.0
    lk_sheet_thin_approx_h_per_sq: float = 0.0
    lk_sheet_thin_approx_ph_per_sq: float = 0.0
    thin_approx_relative_error: float = 0.0
    width_m: float | None = None
    effective_width_m: float | None = None
    crowding_factor: float = 1.0
    lk_per_m: float | None = None
    geometric_inductance_per_m: float | None = None
    total_inductance_per_m: float | None = None
    alpha_k: float | None = None
    kinetic_to_geometric_ratio: float | None = None
    capacitance_per_m: float | None = None
    z0_geometric_ohm: float | None = None
    z0_corrected_ohm: float | None = None
    phase_velocity_geometric_m_per_s: float | None = None
    phase_velocity_corrected_m_per_s: float | None = None
    epsilon_eff: float | None = None
    f_geometric_hz: float | None = None
    f_corrected_hz: float | None = None
    fractional_frequency_shift: float | None = None


_KINETIC_ASSUMPTIONS = (
    "Sheet kinetic inductance for a film with the RF magnetic field on one "
    "face (field vanishing at the back face): Lk_sq = mu0*lambda*"
    "coth(t/lambda). Limits: t >> lambda gives mu0*lambda (thick-film "
    "surface inductance); t << lambda gives the thin-film form "
    "mu0*lambda^2/t, reported separately as lk_sheet_thin_approx. The "
    "general coth form, not the thin approximation, feeds alpha_k. "
    "lambda is the effective (dirty-limit) penetration depth at the "
    "operating temperature, not the clean London depth.",
    "CPW estimate Lk' ~= crowding_factor * Lk_sq / w_eff, with w_eff the "
    "effective centre-conductor width (default: the drawn width). This "
    "is an approximation: edge current crowding and the ground-plane "
    "return kinetic inductance are not computed from geometry; fold them "
    "into crowding_factor / w_eff from an EM extraction if available. "
    "With the defaults alpha_k is a centre-conductor-only estimate.",
    "alpha_k = Lk'/(L_geo' + Lk') is the kinetic fraction of the total "
    "series inductance. Geometric line parameters obey Z0 = sqrt(L'/C') "
    "and vp = 1/sqrt(L'C') (vp = c/sqrt(epsilon_eff)); any consistent "
    "subset of L_geo', C', Z0, vp/epsilon_eff may be supplied. Adding "
    "Lk' at fixed C' gives Z0_corr = Z0_geo/sqrt(1-alpha_k), "
    "vp_corr = vp_geo*sqrt(1-alpha_k), and a fixed-length resonator "
    "frequency scales the same way, f_corr = f_geo*sqrt(1-alpha_k) "
    "(fractional shift ~= -alpha_k/2 for small alpha_k).",
    "Linear (current-independent) kinetic inductance only: no nonlinear "
    "Lk(I), temperature dependence of lambda, or quasiparticle loss.",
)
_KINETIC_REFERENCES = (
    "theory-foundation/16-cpw-low-temperature.md",
    "theory-foundation/17-materials-effects.md",
    "Tinkham, Introduction to Superconductivity, 2nd ed. (2004)",
    "Zmuidzinas, Annu. Rev. Condens. Matter Phys. 3, 169 (2012)",
    "Annunziata et al., Nanotechnology 21, 445202 (2010)",
)


def _lk_sheet_h_per_sq(lambda_m: float, thickness_m: float) -> float:
    """General one-sided sheet kinetic inductance mu0*lambda*coth(t/lambda)."""
    return VACUUM_PERMEABILITY_H_PER_M * lambda_m / math.tanh(thickness_m / lambda_m)


def kinetic_inductance(
    *,
    lambda_m: float,
    thickness_m: float,
    width_m: float | None = None,
    effective_width_m: float | None = None,
    crowding_factor: float = 1.0,
    geometric_inductance_per_m: float | None = None,
    capacitance_per_m: float | None = None,
    z0_ohm: float | None = None,
    phase_velocity_m_per_s: float | None = None,
    epsilon_eff: float | None = None,
    f_geometric_hz: float | None = None,
) -> KineticInductanceResult:
    """Sheet kinetic inductance, CPW ``alpha_k``, corrected ``Z0``/``vp``/``f``.

    ``lambda_m`` is the effective penetration depth and ``thickness_m``
    the film thickness. Supply ``width_m`` (or ``effective_width_m``)
    plus a consistent subset of the geometric line parameters to get
    ``alpha_k`` and the corrected impedance / phase velocity; supply
    ``f_geometric_hz`` (the resonance designed with geometric inductance
    only) to get the kinetic-inductance frequency shift.
    """
    _positive("lambda_m", lambda_m)
    _positive("thickness_m", thickness_m)
    _positive("crowding_factor", crowding_factor)
    for name, value in (
        ("width_m", width_m),
        ("effective_width_m", effective_width_m),
        ("geometric_inductance_per_m", geometric_inductance_per_m),
        ("capacitance_per_m", capacitance_per_m),
        ("z0_ohm", z0_ohm),
        ("phase_velocity_m_per_s", phase_velocity_m_per_s),
        ("epsilon_eff", epsilon_eff),
        ("f_geometric_hz", f_geometric_hz),
    ):
        if value is not None:
            _positive(name, value)
    if epsilon_eff is not None and epsilon_eff < 1.0:
        raise ValueError(f"epsilon_eff must be >= 1, got {epsilon_eff!r}")

    lk_sheet = _lk_sheet_h_per_sq(lambda_m, thickness_m)
    lk_thin = VACUUM_PERMEABILITY_H_PER_M * lambda_m**2 / thickness_m
    thin_error = lk_thin / lk_sheet - 1.0

    warnings: list[str] = []
    if abs(thin_error) > 0.10:
        warnings.append(
            f"t/lambda = {thickness_m / lambda_m:.3g}: the thin-film "
            f"approximation mu0*lambda^2/t deviates from the general "
            f"mu0*lambda*coth(t/lambda) by {thin_error:+.1%}; alpha_k "
            "uses the general form."
        )

    # Resolve the geometric line parameters from any consistent subset.
    vp = phase_velocity_m_per_s
    if epsilon_eff is not None:
        vp_from_eps = SPEED_OF_LIGHT_M_PER_S / math.sqrt(epsilon_eff)
        if vp is not None and not math.isclose(vp, vp_from_eps, rel_tol=1e-3):
            raise ValueError(
                "phase_velocity_m_per_s and epsilon_eff are inconsistent: "
                f"vp={vp:g} but c/sqrt(epsilon_eff)={vp_from_eps:g}"
            )
        vp = vp_from_eps
    l_geo = geometric_inductance_per_m
    cap = capacitance_per_m
    z0 = z0_ohm
    if l_geo is None and z0 is not None and vp is not None:
        l_geo = z0 / vp
    if l_geo is None and z0 is not None and cap is not None:
        l_geo = z0**2 * cap
    if l_geo is None and cap is not None and vp is not None:
        l_geo = 1.0 / (cap * vp**2)
    if cap is None and l_geo is not None and z0 is not None:
        cap = l_geo / z0**2
    if cap is None and l_geo is not None and vp is not None:
        cap = 1.0 / (l_geo * vp**2)
    if cap is None and z0 is not None and vp is not None:
        cap = 1.0 / (z0 * vp)
    # Cross-check any over-determined inputs against the resolved pair.
    if l_geo is not None and cap is not None:
        z0_derived = math.sqrt(l_geo / cap)
        vp_derived = 1.0 / math.sqrt(l_geo * cap)
        if z0 is not None and not math.isclose(z0, z0_derived, rel_tol=1e-3):
            raise ValueError(
                f"z0_ohm={z0:g} inconsistent with sqrt(L_geo'/C')="
                f"{z0_derived:g} from the other inputs"
            )
        if vp is not None and not math.isclose(vp, vp_derived, rel_tol=1e-3):
            raise ValueError(
                f"phase velocity {vp:g} inconsistent with "
                f"1/sqrt(L_geo'*C')={vp_derived:g} from the other inputs"
            )
        z0, vp = z0_derived, vp_derived
    elif l_geo is not None and z0 is None and vp is None:
        warnings.append(
            "only L_geo' given (no C', Z0, or vp/epsilon_eff): alpha_k is "
            "quoted but corrected Z0/vp/f cannot be derived."
        )

    w_eff = effective_width_m if effective_width_m is not None else width_m
    lk_per_m: float | None = None
    alpha_k: float | None = None
    ratio: float | None = None
    total_l: float | None = None
    if w_eff is None:
        warnings.append(
            "no width_m/effective_width_m given: sheet inductance only, "
            "no CPW alpha_k."
        )
    else:
        lk_per_m = crowding_factor * lk_sheet / w_eff
        if l_geo is None:
            warnings.append(
                "no geometric line parameters given: Lk' is quoted but "
                "alpha_k and corrected Z0/vp/f need L_geo' (or Z0 with "
                "vp/epsilon_eff, or C')."
            )
        else:
            total_l = l_geo + lk_per_m
            alpha_k = lk_per_m / total_l
            ratio = lk_per_m / l_geo
            if alpha_k > 0.5:
                warnings.append(
                    f"alpha_k = {alpha_k:.3g} > 0.5: kinetic-dominated "
                    "line; frequency/impedance are strongly sensitive to "
                    "lambda, thickness, temperature, and RF current "
                    "(nonlinear Lk), none of which are modelled here."
                )

    z0_corr: float | None = None
    vp_corr: float | None = None
    f_corr: float | None = None
    frac_shift: float | None = None
    if alpha_k is not None and cap is not None and total_l is not None:
        z0_corr = math.sqrt(total_l / cap)
        vp_corr = 1.0 / math.sqrt(total_l * cap)
    if alpha_k is not None:
        # The frequency correction depends only on alpha_k, not on C'.
        frac_shift = math.sqrt(1.0 - alpha_k) - 1.0
        if f_geometric_hz is not None:
            f_corr = f_geometric_hz * math.sqrt(1.0 - alpha_k)
    elif f_geometric_hz is not None:
        warnings.append(
            "f_geometric_hz given but alpha_k unavailable: no "
            "frequency shift quoted."
        )

    return KineticInductanceResult(
        valid=True,
        assumptions=_KINETIC_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_KINETIC_REFERENCES,
        lambda_m=lambda_m,
        thickness_m=thickness_m,
        thickness_over_lambda=thickness_m / lambda_m,
        lk_sheet_h_per_sq=lk_sheet,
        lk_sheet_ph_per_sq=lk_sheet * 1e12,
        lk_sheet_thin_approx_h_per_sq=lk_thin,
        lk_sheet_thin_approx_ph_per_sq=lk_thin * 1e12,
        thin_approx_relative_error=thin_error,
        width_m=width_m,
        effective_width_m=w_eff,
        crowding_factor=crowding_factor,
        lk_per_m=lk_per_m,
        geometric_inductance_per_m=l_geo,
        total_inductance_per_m=total_l,
        alpha_k=alpha_k,
        kinetic_to_geometric_ratio=ratio,
        capacitance_per_m=cap,
        z0_geometric_ohm=z0,
        z0_corrected_ohm=z0_corr,
        phase_velocity_geometric_m_per_s=vp,
        phase_velocity_corrected_m_per_s=vp_corr,
        epsilon_eff=(
            (SPEED_OF_LIGHT_M_PER_S / vp) ** 2 if vp is not None else epsilon_eff
        ),
        f_geometric_hz=f_geometric_hz,
        f_corrected_hz=f_corr,
        fractional_frequency_shift=frac_shift,
    )


# --------------------------------------------------------------------------
# 6. Mattis-Bardeen surface impedance (low-temperature asymptotic)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class MattisBardeenResult(TheoryResult):
    _calculator: ClassVar[str] = "mattis-bardeen"
    f_hz: float = 0.0
    temperature_k: float = 0.0
    tc_k: float = 0.0
    reduced_temperature: float = 0.0
    lambda0_m: float = 0.0
    lambda_t_m: float | None = None
    delta_uev: float = 0.0
    delta_over_kb_k: float = 0.0
    delta_source: str = "bcs_1.76kTc"
    sigma_n_s_per_m: float = 0.0
    resistivity_ohm_m: float = 0.0
    hf_over_2delta: float = 0.0
    sigma1_over_sigma_n: float | None = None
    rs_ohm: float | None = None
    rs_log10_ohm: float | None = None
    xs_ohm: float | None = None
    surface_inductance_h_per_sq: float | None = None
    rs_over_xs: float | None = None


_MATTIS_BARDEEN_ASSUMPTIONS = (
    "Low-temperature Mattis-Bardeen asymptotic (hbar*omega << Delta, "
    "k_B*T << Delta, local limit, sigma1 << sigma2): "
    "sigma1/sigma_n = (4*Delta/(hbar*omega)) * exp(-Delta/(k_B*T)) * "
    "sinh(hbar*omega/(2*k_B*T)) * K0(hbar*omega/(2*k_B*T)), and "
    "Rs = (1/2)*mu0^2*omega^2*lambda(T)^3*sigma1. In the further limit "
    "hbar*omega << k_B*T this reduces to Rs = (1/2)*mu0^2*omega^2*"
    "lambda^3*sigma_n * (Delta/(k_B*T))*exp(-Delta/(k_B*T)) * "
    "2*ln(C1*k_B*T/(hbar*omega)) with C1 = 4/exp(gamma) ~= 2.246 "
    "(gamma: Euler-Mascheroni); that bracket is the convention-dependent "
    "factor. The sinh*K0 form is evaluated here because it stays valid "
    "when k_B*T <= hbar*omega, where the logarithmic form breaks down.",
    "Xs = omega*mu0*lambda(T) with the two-fluid approximation "
    "lambda(T) = lambda0/sqrt(1-(T/Tc)^4), labelled as an approximation: "
    "it is not the Mattis-Bardeen lambda(T), and Delta is held at its "
    "zero-temperature value (Delta(T) suppression near Tc is ignored). "
    "The same lambda(T) is used in Rs.",
    "Delta defaults to the BCS estimate Delta = 1.76*k_B*Tc unless "
    "delta_uev is supplied; strong-coupling materials (e.g. Nb) have "
    "Delta/(k_B*Tc) above 1.76, which matters exponentially in Rs.",
    "Thermal quasiparticles only: no residual (non-equilibrium "
    "quasiparticle, TLS, vortex, or radiation) surface resistance, so "
    "Rs is a floor, not a prediction of measured loss at mK "
    "temperatures. Thick-film (t >> lambda) surface impedance; for "
    "t ~ lambda the film geometry modifies Rs/Xs.",
)
_MATTIS_BARDEEN_REFERENCES = (
    "theory-foundation/16-cpw-low-temperature.md",
    "theory-foundation/17-materials-effects.md",
    "Mattis & Bardeen, Phys. Rev. 111, 412 (1958)",
    "Zmuidzinas, Annu. Rev. Condens. Matter Phys. 3, 169 (2012)",
    "Tinkham, Introduction to Superconductivity, 2nd ed. (2004)",
)

_EULER_GAMMA = 0.577_215_664_901_532_9


def _k0_asymptotic_series(x: float) -> float:
    """Hankel series factor for K0(x), x > 8 (rel. accuracy ~1e-6)."""
    return (
        1.0
        - 1.0 / (8.0 * x)
        + 9.0 / (128.0 * x**2)
        - 225.0 / (3072.0 * x**3)
        + 11025.0 / (98304.0 * x**4)
        - 893025.0 / (3932160.0 * x**5)
    )


def _bessel_k0(x: float) -> float:
    """Modified Bessel function K0(x) for x > 0 (series + asymptotic).

    Series K0(x) = -(ln(x/2)+gamma)*I0(x) + sum_k H_k (x^2/4)^k/(k!)^2
    for x <= 8 (relative accuracy ~1e-12); Hankel asymptotic expansion
    beyond (~1e-6 relative, far below the model uncertainty in Rs).
    No scipy dependency.
    """
    _positive("x", x)
    if x > 8.0:
        # K0(x) ~ sqrt(pi/(2x)) e^-x * _k0_asymptotic_series(x)
        return (
            math.sqrt(math.pi / (2.0 * x))
            * math.exp(-x)
            * _k0_asymptotic_series(x)
        )
    quarter_x2 = x * x / 4.0
    i0 = 1.0
    correction = 0.0
    term = 1.0
    harmonic = 0.0
    for k in range(1, 200):
        term *= quarter_x2 / (k * k)
        harmonic += 1.0 / k
        i0 += term
        correction += harmonic * term
        if term < 1e-18 * i0:
            break
    return -(math.log(x / 2.0) + _EULER_GAMMA) * i0 + correction


def _log_sinh_k0(x: float) -> float:
    """ln(sinh(x) * K0(x)) without overflow/underflow at large x."""
    if x > 8.0:
        # sinh(x) ~ e^x/2 and K0(x) ~ sqrt(pi/(2x)) e^-x (1 - 1/(8x)+...):
        # the exponentials cancel.
        return (
            0.5 * math.log(math.pi / (2.0 * x))
            - math.log(2.0)
            + math.log(_k0_asymptotic_series(x))
        )
    return math.log(math.sinh(x) * _bessel_k0(x))


def mattis_bardeen(
    *,
    f_hz: float,
    temperature_k: float,
    tc_k: float,
    lambda0_m: float,
    sigma_n_s_per_m: float | None = None,
    resistivity_ohm_m: float | None = None,
    delta_uev: float | None = None,
) -> MattisBardeenResult:
    """Low-T Mattis-Bardeen ``Rs``/``Xs`` vs temperature and frequency.

    Exactly one of ``sigma_n_s_per_m`` and ``resistivity_ohm_m`` must be
    given. ``T >= Tc`` and ``h*f >= 2*Delta`` are outside the model:
    ``valid=False`` with ``Rs`` withheld (and ``Xs`` too above ``Tc``).
    """
    _positive("f_hz", f_hz)
    _positive("temperature_k", temperature_k)
    _positive("tc_k", tc_k)
    _positive("lambda0_m", lambda0_m)
    if (sigma_n_s_per_m is None) == (resistivity_ohm_m is None):
        raise ValueError("give exactly one of sigma_n_s_per_m and resistivity_ohm_m")
    if sigma_n_s_per_m is not None:
        _positive("sigma_n_s_per_m", sigma_n_s_per_m)
        sigma_n = sigma_n_s_per_m
        resistivity = 1.0 / sigma_n
    else:
        assert resistivity_ohm_m is not None
        _positive("resistivity_ohm_m", resistivity_ohm_m)
        resistivity = resistivity_ohm_m
        sigma_n = 1.0 / resistivity
    if delta_uev is not None:
        _positive("delta_uev", delta_uev)
        delta_j = delta_uev * 1e-6 * ELEMENTARY_CHARGE_C
        delta_source = "input"
    else:
        delta_j = 1.76 * BOLTZMANN_J_PER_K * tc_k
        delta_source = "bcs_1.76kTc"
    delta_uev_value = delta_j / ELEMENTARY_CHARGE_C * 1e6
    delta_over_kb = delta_j / BOLTZMANN_J_PER_K
    hf_over_2delta = PLANCK_J_S * f_hz / (2.0 * delta_j)
    reduced_t = temperature_k / tc_k

    warnings: list[str] = []
    valid = True
    lambda_t: float | None = None
    xs: float | None = None
    surface_l: float | None = None
    if temperature_k >= tc_k:
        valid = False
        warnings.append(
            f"T = {temperature_k:g} K >= Tc = {tc_k:g} K: normal state; "
            "the superconducting surface-impedance model is invalid and "
            "Rs/Xs are not quoted (normal-state skin effect not modelled)."
        )
    else:
        lambda_t = lambda0_m / math.sqrt(1.0 - reduced_t**4)
        omega = 2.0 * math.pi * f_hz
        xs = omega * VACUUM_PERMEABILITY_H_PER_M * lambda_t
        surface_l = VACUUM_PERMEABILITY_H_PER_M * lambda_t
        if reduced_t > 0.5:
            warnings.append(
                f"T/Tc = {reduced_t:.3g} > 0.5: the low-temperature "
                "asymptotic, the two-fluid lambda(T), and the fixed "
                "Delta(0) are all crude here; treat Rs/Xs as order-of-"
                "magnitude only."
            )

    rs: float | None = None
    rs_log10: float | None = None
    sigma1_ratio: float | None = None
    rs_over_xs: float | None = None
    if hf_over_2delta >= 1.0:
        valid = False
        warnings.append(
            f"h*f/(2*Delta) = {hf_over_2delta:.3g} >= 1: photons break "
            "Cooper pairs directly; the sub-gap Mattis-Bardeen Rs is "
            "invalid and is not quoted."
        )
    elif temperature_k < tc_k:
        assert lambda_t is not None and xs is not None
        omega = 2.0 * math.pi * f_hz
        hbar_omega = PLANCK_J_S * f_hz
        x = hbar_omega / (2.0 * BOLTZMANN_J_PER_K * temperature_k)
        log_sigma1_ratio = (
            math.log(4.0 * delta_j / hbar_omega)
            - delta_over_kb / temperature_k
            + _log_sinh_k0(x)
        )
        sigma1_ratio = (
            math.exp(log_sigma1_ratio) if log_sigma1_ratio > -745.0 else 0.0
        )
        log_rs = (
            math.log(0.5)
            + 2.0 * math.log(VACUUM_PERMEABILITY_H_PER_M * omega)
            + 3.0 * math.log(lambda_t)
            + math.log(sigma_n)
            + log_sigma1_ratio
        )
        rs_log10 = log_rs / math.log(10.0)
        rs = math.exp(log_rs) if log_rs > -745.0 else 0.0
        if rs == 0.0:
            warnings.append(
                "thermal-quasiparticle Rs underflows double precision "
                f"(log10(Rs/ohm) = {rs_log10:.3g}): it is negligible "
                "against any residual loss; use rs_log10_ohm."
            )
        rs_over_xs = rs / xs if xs > 0.0 else None
        if hf_over_2delta > 0.25:
            warnings.append(
                f"h*f/(2*Delta) = {hf_over_2delta:.3g}: hbar*omega << "
                "Delta is weakening; the asymptotic sigma1 loses accuracy "
                "toward the pair-breaking edge."
            )
        if delta_over_kb / temperature_k < 5.0:
            warnings.append(
                f"Delta/(k_B*T) = {delta_over_kb / temperature_k:.3g} < 5: "
                "k_B*T << Delta is weakening; the exponential asymptotic "
                "is only qualitative."
            )
        if rs_over_xs is not None and rs_over_xs > 0.1:
            warnings.append(
                f"Rs/Xs = {rs_over_xs:.3g} > 0.1: sigma1 << sigma2 is "
                "weakening; the Rs = (1/2)mu0^2 omega^2 lambda^3 sigma1 "
                "expansion is losing accuracy."
            )

    return MattisBardeenResult(
        valid=valid,
        assumptions=_MATTIS_BARDEEN_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_MATTIS_BARDEEN_REFERENCES,
        f_hz=f_hz,
        temperature_k=temperature_k,
        tc_k=tc_k,
        reduced_temperature=reduced_t,
        lambda0_m=lambda0_m,
        lambda_t_m=lambda_t,
        delta_uev=delta_uev_value,
        delta_over_kb_k=delta_over_kb,
        delta_source=delta_source,
        sigma_n_s_per_m=sigma_n,
        resistivity_ohm_m=resistivity,
        hf_over_2delta=hf_over_2delta,
        sigma1_over_sigma_n=sigma1_ratio,
        rs_ohm=rs,
        rs_log10_ohm=rs_log10,
        xs_ohm=xs,
        surface_inductance_h_per_sq=surface_l,
        rs_over_xs=rs_over_xs,
    )


# --------------------------------------------------------------------------
# 7. TLS dielectric loss budget
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class TlsChannel:
    """One dielectric loss channel: participation p and loss tangent."""

    name: str
    participation: float
    tan_delta: float
    tan_delta_low: float | None = None
    tan_delta_high: float | None = None


@dataclass(frozen=True)
class TlsChannelResult:
    name: str
    participation: float
    tan_delta: float
    inv_q: float
    share: float


@dataclass(frozen=True)
class TlsLossBudgetResult(TheoryResult):
    _calculator: ClassVar[str] = "tls-loss-budget"
    f_hz: float | None = None
    channels: tuple[TlsChannelResult, ...] = ()
    participation_sum: float = 0.0
    inv_q_tls: float = 0.0
    q_tls: float | None = None
    inv_q_min: float = 0.0
    inv_q_max: float = 0.0
    q_tls_min: float | None = None
    q_tls_max: float | None = None
    dominant_channel: str | None = None
    t1_limit_s: float | None = None
    t1_limit_min_s: float | None = None
    t1_limit_max_s: float | None = None


_TLS_ASSUMPTIONS = (
    "Dielectric (TLS) loss budget 1/Q_TLS = sum_i p_i * tan_delta_i, "
    "where p_i is the electric-energy participation of region/material i "
    "and tan_delta_i its loss tangent at the operating power and "
    "temperature (low-power, unsaturated TLS values unless the inputs "
    "say otherwise). Participations must come from an EM/EPR extraction "
    "or a stated estimate; they are not computed here.",
    "Per-channel share is p_i*tan_delta_i / (1/Q_TLS). Optional "
    "tan_delta_low/high per channel propagate as a worst-case interval: "
    "inv_q_min uses every low (nominal where no low is given), "
    "inv_q_max every high; q_tls_min = 1/inv_q_max and q_tls_max = "
    "1/inv_q_min. This is an interval, not a statistical uncertainty.",
    "T1 limit T1 = Q_TLS/(2*pi*f) assumes this dielectric budget is the "
    "only energy-decay channel at frequency f; Purcell, quasiparticle, "
    "radiation, and other losses only shorten T1 below this limit.",
)
_TLS_REFERENCES = (
    "theory-foundation/17-materials-effects.md",
    "theory-foundation/16-cpw-low-temperature.md",
    "McRae et al., Rev. Sci. Instrum. 91, 091101 (2020)",
    "Muller et al., Rep. Prog. Phys. 82, 124501 (2019)",
)


def _coerce_tls_channel(channel: TlsChannel | Mapping[str, Any]) -> TlsChannel:
    if isinstance(channel, TlsChannel):
        return channel
    return TlsChannel(
        name=str(channel["name"]),
        participation=float(channel["participation"]),
        tan_delta=float(channel["tan_delta"]),
        tan_delta_low=(
            float(channel["tan_delta_low"])
            if channel.get("tan_delta_low") is not None
            else None
        ),
        tan_delta_high=(
            float(channel["tan_delta_high"])
            if channel.get("tan_delta_high") is not None
            else None
        ),
    )


def tls_loss_budget(
    channels: Iterable[TlsChannel | Mapping[str, Any]],
    *,
    f_hz: float | None = None,
) -> TlsLossBudgetResult:
    """TLS ``1/Q = sum p*tan_delta`` budget with per-channel shares.

    ``channels`` items are :class:`TlsChannel` or equivalent mappings.
    With ``f_hz`` the corresponding ``T1 = Q/(2*pi*f)`` limit is quoted.
    """
    if f_hz is not None:
        _positive("f_hz", f_hz)
    coerced = [_coerce_tls_channel(c) for c in channels]
    if not coerced:
        raise ValueError("at least one TLS channel is required")
    names: set[str] = set()
    for channel in coerced:
        if not channel.name.strip():
            raise ValueError("TLS channel name must be non-empty")
        if channel.name in names:
            raise ValueError(f"duplicate TLS channel name {channel.name!r}")
        names.add(channel.name)
        _finite("participation", channel.participation)
        if not 0.0 <= channel.participation <= 1.0:
            raise ValueError(
                f"participation for {channel.name!r} must be in [0, 1], "
                f"got {channel.participation!r}"
            )
        _nonnegative("tan_delta", channel.tan_delta)
        for label, bound in (
            ("tan_delta_low", channel.tan_delta_low),
            ("tan_delta_high", channel.tan_delta_high),
        ):
            if bound is not None:
                _nonnegative(label, bound)
        if (
            channel.tan_delta_low is not None
            and channel.tan_delta_high is not None
            and channel.tan_delta_low > channel.tan_delta_high
        ):
            raise ValueError(
                f"tan_delta_low > tan_delta_high for {channel.name!r}"
            )

    warnings: list[str] = []
    participation_sum = sum(c.participation for c in coerced)
    if participation_sum > 1.0:
        warnings.append(
            f"participations sum to {participation_sum:.3g} > 1: disjoint "
            "electric-energy participations cannot exceed 1; check for "
            "double counting or overlapping region definitions."
        )
    for channel in coerced:
        if (
            channel.tan_delta_low is not None
            and channel.tan_delta < channel.tan_delta_low
        ) or (
            channel.tan_delta_high is not None
            and channel.tan_delta > channel.tan_delta_high
        ):
            warnings.append(
                f"nominal tan_delta for {channel.name!r} lies outside its "
                "stated low/high range."
            )

    inv_q = sum(c.participation * c.tan_delta for c in coerced)
    inv_q_min = sum(
        c.participation
        * (c.tan_delta_low if c.tan_delta_low is not None else c.tan_delta)
        for c in coerced
    )
    inv_q_max = sum(
        c.participation
        * (c.tan_delta_high if c.tan_delta_high is not None else c.tan_delta)
        for c in coerced
    )
    channel_results = tuple(
        TlsChannelResult(
            name=c.name,
            participation=c.participation,
            tan_delta=c.tan_delta,
            inv_q=c.participation * c.tan_delta,
            share=(c.participation * c.tan_delta / inv_q if inv_q > 0.0 else 0.0),
        )
        for c in coerced
    )
    dominant = max(channel_results, key=lambda c: c.inv_q).name if inv_q > 0 else None

    def _q(inv: float) -> float | None:
        return 1.0 / inv if inv > 0.0 else None

    q_tls = _q(inv_q)
    q_min = _q(inv_q_max)
    q_max = _q(inv_q_min)
    if inv_q == 0.0:
        warnings.append(
            "1/Q_TLS = 0 for the stated channels: no dielectric loss in "
            "this budget, so Q_TLS/T1 are not quoted as infinite; other "
            "loss channels will dominate."
        )

    def _t1(q: float | None) -> float | None:
        if q is None or f_hz is None:
            return None
        return q / (2.0 * math.pi * f_hz)

    return TlsLossBudgetResult(
        valid=True,
        assumptions=_TLS_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_TLS_REFERENCES,
        f_hz=f_hz,
        channels=channel_results,
        participation_sum=participation_sum,
        inv_q_tls=inv_q,
        q_tls=q_tls,
        inv_q_min=inv_q_min,
        inv_q_max=inv_q_max,
        q_tls_min=q_min,
        q_tls_max=q_max,
        dominant_channel=dominant,
        t1_limit_s=_t1(q_tls),
        t1_limit_min_s=_t1(q_min),
        t1_limit_max_s=_t1(q_max),
    )


# --------------------------------------------------------------------------
# 8. Superconducting materials table
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class MaterialResult(TheoryResult):
    _calculator: ClassVar[str] = "material"
    name: str = ""
    tc_k: float = 0.0
    tc_range_k: tuple[float, float] = (0.0, 0.0)
    delta_bcs_uev: float = 0.0
    delta_literature_range_uev: tuple[float, float] = (0.0, 0.0)
    lambda_eff_range_m: tuple[float, float] = (0.0, 0.0)
    lambda_eff_range_nm: tuple[float, float] = (0.0, 0.0)
    lk_sheet_range_h_per_sq: tuple[float, float] = (0.0, 0.0)
    lk_sheet_range_ph_per_sq: tuple[float, float] = (0.0, 0.0)
    lk_reference_thickness_m: float = 0.0
    provenance: str = ""
    notes: str = ""


_MATERIAL_ASSUMPTIONS = (
    "Ranges are typical thin-film values for qubit/resonator-grade "
    "films, not constants of nature: Tc, effective penetration depth, "
    "and Lk_sq all move with deposition, disorder, stoichiometry, "
    "thickness, and substrate/seed layer. Measure the actual film "
    "(Tc, sheet resistance, resonator frequency shift) before using "
    "these numbers in a design.",
    "delta_bcs_uev = 1.76*k_B*Tc at the typical Tc is the weak-coupling "
    "BCS estimate only; delta_literature_range_uev is the separately "
    "reported film range and need not equal 1.76*k_B*Tc over the Tc "
    "range (strong coupling and disorder shift the ratio).",
    "lambda_eff is the effective (dirty-limit) penetration depth of "
    "typical films, larger than the clean London depth. "
    "lk_sheet_range is derived, not tabulated from measurement: "
    "mu0*lambda*coth(t_ref/lambda) evaluated at the lambda range ends "
    "for the stated reference thickness t_ref (one-sided field, as in "
    "kinetic_inductance). Thinner films have larger Lk_sq, roughly "
    "proportional to 1/t in the thin limit.",
)
_MATERIAL_REFERENCES = (
    "theory-foundation/17-materials-effects.md",
    "theory-foundation/16-cpw-low-temperature.md",
    "Tinkham, Introduction to Superconductivity, 2nd ed. (2004)",
    "McRae et al., Rev. Sci. Instrum. 91, 091101 (2020)",
    "Place et al., Nat. Commun. 12, 1779 (2021)",
)


@dataclass(frozen=True)
class _MaterialEntry:
    name: str
    tc_k: float
    tc_range_k: tuple[float, float]
    delta_literature_range_uev: tuple[float, float]
    lambda_eff_range_nm: tuple[float, float]
    lk_reference_thickness_nm: float
    provenance: str
    notes: str


_MATERIALS: dict[str, _MaterialEntry] = {
    "al": _MaterialEntry(
        name="Al",
        tc_k=1.2,
        tc_range_k=(1.18, 1.4),
        delta_literature_range_uev=(170.0, 200.0),
        lambda_eff_range_nm=(50.0, 150.0),
        lk_reference_thickness_nm=100.0,
        provenance=(
            "Bulk Tc = 1.18 K (Tinkham); evaporated/sputtered qubit "
            "films commonly 1.2-1.4 K with Delta ~ 180 ueV and "
            "effective lambda of order 50-150 nm depending on disorder "
            "and thickness (McRae et al. 2020 review ranges)."
        ),
        notes=(
            "Josephson-junction and wiring metal; low Lk_sq at 100 nm. "
            "Granular Al is a different, high-Lk material and is not "
            "this entry."
        ),
    ),
    "nb": _MaterialEntry(
        name="Nb",
        tc_k=9.25,
        tc_range_k=(9.0, 9.35),
        delta_literature_range_uev=(1400.0, 1600.0),
        lambda_eff_range_nm=(80.0, 130.0),
        lk_reference_thickness_nm=100.0,
        provenance=(
            "Bulk Tc = 9.25 K (Tinkham); sputtered resonator films "
            "9.0-9.35 K, Delta ~ 1.5 meV (strong coupling, "
            "Delta/(k_B*Tc) ~ 1.9), effective lambda ~ 80-130 nm in "
            "disordered films vs ~39 nm clean London depth."
        ),
        notes="Standard CPW/resonator metal; surface oxide loss is process-dependent.",
    ),
    "ta": _MaterialEntry(
        name="Ta",
        tc_k=4.48,
        tc_range_k=(4.0, 4.5),
        delta_literature_range_uev=(650.0, 760.0),
        lambda_eff_range_nm=(60.0, 140.0),
        lk_reference_thickness_nm=100.0,
        provenance=(
            "alpha-Ta (bcc) bulk Tc = 4.48 K; sputtered films on "
            "sapphire/Si with seed layers report Tc ~ 4.0-4.5 K "
            "(thickness-dependent, thinner films lower) and effective "
            "lambda of order 60-140 nm (Place et al. 2021 and "
            "subsequent alpha-Ta resonator work)."
        ),
        notes=(
            "Only alpha-Ta is a good superconductor for qubits; "
            "beta-Ta films are lossy and can have strongly suppressed "
            "Tc. Phase control (substrate/seed) is part of the material."
        ),
    ),
    "tin": _MaterialEntry(
        name="TiN",
        tc_k=4.5,
        tc_range_k=(3.5, 5.6),
        delta_literature_range_uev=(550.0, 900.0),
        lambda_eff_range_nm=(200.0, 450.0),
        lk_reference_thickness_nm=20.0,
        provenance=(
            "Reactive-sputtered TiN: Tc and lambda are strongly "
            "stoichiometry/disorder dependent; resonator films "
            "commonly Tc ~ 3.5-5.6 K with effective lambda of order "
            "200-450 nm, giving pH/sq-scale Lk_sq at ~20 nm "
            "(McRae et al. 2020 review ranges)."
        ),
        notes=(
            "High-kinetic-inductance resonator/inductor material; "
            "quoted Lk_sq range is at 20 nm, much thinner than the "
            "100 nm reference used for Al/Nb/Ta."
        ),
    ),
    "nbtin": _MaterialEntry(
        name="NbTiN",
        tc_k=14.0,
        tc_range_k=(10.5, 15.5),
        delta_literature_range_uev=(1900.0, 2400.0),
        lambda_eff_range_nm=(150.0, 400.0),
        lk_reference_thickness_nm=20.0,
        provenance=(
            "Reactive-sputtered NbTiN: optimised films Tc ~ 14-15.5 K, "
            "thin/disordered nanowire films down to ~10.5 K; effective "
            "lambda of order 150-400 nm reported for resonator and "
            "MKID films, giving pH/sq-scale Lk_sq at ~20 nm."
        ),
        notes=(
            "High-Tc, high-Lk_sq resonator/MKID material; quoted "
            "Lk_sq range is at 20 nm. Composition (Nb:Ti ratio, N "
            "content) moves every number in this entry."
        ),
    ),
}

_MATERIAL_ALIASES = {
    "al": "al",
    "aluminium": "al",
    "aluminum": "al",
    "nb": "nb",
    "niobium": "nb",
    "ta": "ta",
    "tantalum": "ta",
    "tin": "tin",
    "titanium nitride": "tin",
    "titanium-nitride": "tin",
    "nbtin": "nbtin",
    "niobium titanium nitride": "nbtin",
    "niobium-titanium-nitride": "nbtin",
}


def available_materials() -> tuple[str, ...]:
    """Canonical names in the materials table."""
    return tuple(entry.name for entry in _MATERIALS.values())


def material_properties(name: str) -> MaterialResult:
    """Look up typical thin-film properties for Al/Nb/Ta/TiN/NbTiN.

    ``name`` is case-insensitive and common aliases (``aluminium``,
    ``titanium nitride``, ...) are accepted. Unknown names raise
    ``ValueError`` listing the available materials.
    """
    key = _MATERIAL_ALIASES.get(name.strip().lower())
    if key is None:
        raise ValueError(
            f"unknown material {name!r}; available: "
            + ", ".join(available_materials())
        )
    entry = _MATERIALS[key]
    lambda_range_m = (
        entry.lambda_eff_range_nm[0] * 1e-9,
        entry.lambda_eff_range_nm[1] * 1e-9,
    )
    t_ref_m = entry.lk_reference_thickness_nm * 1e-9
    lk_range_h = (
        _lk_sheet_h_per_sq(lambda_range_m[0], t_ref_m),
        _lk_sheet_h_per_sq(lambda_range_m[1], t_ref_m),
    )
    delta_bcs_uev = (
        1.76 * BOLTZMANN_J_PER_K * entry.tc_k / ELEMENTARY_CHARGE_C * 1e6
    )
    return MaterialResult(
        valid=True,
        assumptions=_MATERIAL_ASSUMPTIONS,
        warnings=(
            "process-dependent film ranges, not design values: measure "
            "the actual film before relying on Tc/lambda/Lk_sq.",
        ),
        references=_MATERIAL_REFERENCES,
        name=entry.name,
        tc_k=entry.tc_k,
        tc_range_k=entry.tc_range_k,
        delta_bcs_uev=delta_bcs_uev,
        delta_literature_range_uev=entry.delta_literature_range_uev,
        lambda_eff_range_m=lambda_range_m,
        lambda_eff_range_nm=entry.lambda_eff_range_nm,
        lk_sheet_range_h_per_sq=lk_range_h,
        lk_sheet_range_ph_per_sq=(lk_range_h[0] * 1e12, lk_range_h[1] * 1e12),
        lk_reference_thickness_m=t_ref_m,
        provenance=entry.provenance,
        notes=entry.notes,
    )

# --------------------------------------------------------------------------
# 9. Travelling-wave parametric amplifier (TWPA): Kerr reversal,
#    coupled-mode gain, inverse-Kerr phase matching, balanced TWPA
# --------------------------------------------------------------------------
# Theory chapter 18 (``18-jtwpa-kerr-reversal-balanced.md``) and the
# TWPA papers survey (``twpa-papers-survey.md``) are the prose companions.
# Papers: Bell & Samolov, Phys. Rev. Applied 4, 024014 (2015) [R105];
# Ranadive et al., Nat. Commun. 13, 1737 (2022) [R106]; Bell,
# arXiv:2507.17039 (2025) / Phys. Rev. Applied 25, 014075 (2026) [R107];
# Longden et al., Phys. Scr. 99, 065046 (2024) [R108]; Klimovich et al.,
# arXiv:2610.23810 (2026, preprint) [R109].
#
# Honest boundary, stated in every TWPA result: Bell & Samolov's eq. (2)
# / appendix A for the Kerr coefficient ``gamma`` is NOT reproduced
# literally here. Substituting SI units into the printed ``gamma`` gives
# ``gamma ~ -2.2e19`` and ``alpha_p * a ~ 1e27 rad/cell`` (see
# ``numerical-checks.md``: a failed check, not a usable value) — a
# units/normalisation ambiguity in the paper (``z`` in cells vs metres,
# ``C_gnd`` per cell vs per unit length) that the paper does not resolve.
# These calculators therefore use the verified gamma-free ratio method:
# ``alpha_s/alpha_p`` and ``alpha_i/alpha_p`` depend only on wavenumbers
# and frequencies, so ``gamma`` cancels, and the pump strength enters
# only as a measured/specified ``alpha_p`` (rad/cell) or the measured
# nonlinear phase shift ``theta_NL = alpha_p * n_cells`` (Bell 2025).
# No absolute ``alpha_p`` is ever derived from ``gamma`` here.


@dataclass(frozen=True)
class AsymmetricSquidKerrResult(TheoryResult):
    _calculator: ClassVar[str] = "twpa-kerr"
    r: float = 0.0
    flux_ratio: float = 0.0
    linear_coeff: float = 0.0
    cubic_coeff: float = 0.0
    kerr_sign: int = 0
    zero_crossing_flux_ratio: float | None = None
    cell_inductance_nh: float | None = None
    z0_ohm: float | None = None
    z0_ratio_vs_zero_flux: float | None = None


_TWPA_KERR_ASSUMPTIONS = (
    "Coupled asymmetric-SQUID unit (Bell & Samolov 2015, eq. (1)): one "
    "small junction (I_js0, C_js) in one arm, two large junctions "
    "(r*I_js0, r*C_js) in the other; neighbouring cells share a large "
    "junction. Current-phase relation I(phi) = I_js0*[r/2 + "
    "2*cos(2*pi*Phi/Phi0)]*phi - I_js0*[r/48 + (1/3)*cos(2*pi*Phi/"
    "Phi0)]*phi^3 + ... . The linear coefficient sets the cell "
    "inductance L_cell = phi0/(I_js0 * linear_coeff) with phi0 = "
    "Phi0/(2*pi); the cubic coefficient sets the Kerr sign and size.",
    "Even number of SQUIDs per chain makes the Josephson energy an even "
    "function of phi, so there is no phi^2 (3WM) term: the device is a "
    "pure 4WM element. Assumes a long, translation-invariant chain "
    "(boundaries ignored), wavelength >> cell length a (continuum "
    "approximation), and negligible geometric inductance.",
    "Z0 = sqrt(L_cell/C_gnd); the Z0 ratio vs zero flux is "
    "sqrt(linear_coeff(0)/linear_coeff(Phi)) and needs no I_js0/C_gnd.",
)
_TWPA_KERR_REFERENCES = (
    "theory-foundation/18-jtwpa-kerr-reversal-balanced.md",
    "Bell & Samolov, Phys. Rev. Applied 4, 024014 (2015)",
    "Bell, arXiv:2507.17039 (2025)",
)


def asymmetric_squid_kerr(
    *,
    r: float,
    flux_ratio: float,
    i_js0_ua: float | None = None,
    c_gnd_ff: float | None = None,
) -> AsymmetricSquidKerrResult:
    """Asymmetric-SQUID Kerr coefficients, zero crossing, and Z0 tuning.

    ``r`` is the large/small junction ratio, ``flux_ratio`` is
    ``Phi/Phi0``. The cubic coefficient is ``r/48 + (1/3)*cos(2*pi*Phi/
    Phi0)``; it vanishes at ``cos(2*pi*Phi/Phi0) = -r/16`` when ``r <= 16``.
    With ``i_js0_ua`` and ``c_gnd_ff`` the cell inductance and ``Z0`` are
    also quoted.
    """
    _positive("r", r)
    _finite("flux_ratio", flux_ratio)
    if i_js0_ua is not None:
        _positive("i_js0_ua", i_js0_ua)
    if c_gnd_ff is not None:
        _positive("c_gnd_ff", c_gnd_ff)

    phase = 2.0 * math.pi * flux_ratio
    linear = r / 2.0 + 2.0 * math.cos(phase)
    cubic = r / 48.0 + (1.0 / 3.0) * math.cos(phase)
    sign = 1 if cubic > 0.0 else (-1 if cubic < 0.0 else 0)
    zero: float | None = None
    if r <= 16.0:
        zero = math.acos(-r / 16.0) / (2.0 * math.pi)

    warnings: list[str] = []
    valid = True
    if r > 16.0:
        warnings.append(
            f"r={r:g} > 16: the cubic coefficient r/48 + (1/3)*cos(...) "
            "never vanishes (minimum r/48 - 1/3 > 0); Kerr reversal by "
            "flux is impossible for this r."
        )
    if linear <= 0.0:
        valid = False
        warnings.append(
            f"linear coefficient {linear:.3g} <= 0 at this flux: the cell "
            "inductance L_cell = phi0/(I_js0*linear) is not positive; "
            "the chain model is invalid there and Z0 is not quoted."
        )

    l_cell_nh: float | None = None
    z0: float | None = None
    z0_ratio: float | None = None
    if linear > 0.0:
        z0_ratio = math.sqrt((r / 2.0 + 2.0) / linear)
        if i_js0_ua is not None and c_gnd_ff is not None:
            l_cell_h = flux_quantum_wb() / (2.0 * math.pi) / (i_js0_ua * 1e-6) / linear
            l_cell_nh = l_cell_h * 1e9
            z0 = math.sqrt(l_cell_h / (c_gnd_ff * 1e-15))
    if i_js0_ua is None or c_gnd_ff is None:
        warnings.append(
            "i_js0_ua/c_gnd_ff not both given: Z0 (absolute) is not "
            "quoted; only the flux ratio Z0(Phi)/Z0(0) is."
        )

    return AsymmetricSquidKerrResult(
        valid=valid,
        assumptions=_TWPA_KERR_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_TWPA_KERR_REFERENCES,
        r=r,
        flux_ratio=flux_ratio,
        linear_coeff=linear,
        cubic_coeff=cubic,
        kerr_sign=sign,
        zero_crossing_flux_ratio=zero,
        cell_inductance_nh=l_cell_nh,
        z0_ohm=z0,
        z0_ratio_vs_zero_flux=z0_ratio,
    )


@dataclass(frozen=True)
class SnailKerrResult(TheoryResult):
    _calculator: ClassVar[str] = "twpa-snail"
    r: float = 0.0
    i0_ua: float = 0.0
    cg_ff: float = 0.0
    flux_ratio: float = 0.0
    phi_star_rad: float | None = None
    stable_equilibria_rad: tuple[float, ...] = ()
    alpha_tilde: float | None = None
    beta_tilde: float | None = None
    gamma_tilde: float | None = None
    ec_hz: float = 0.0
    omega0_ghz: float | None = None
    g3_mhz: float | None = None
    g4_mhz: float | None = None


_SNAIL_ASSUMPTIONS = (
    "SNAIL unit (Ranadive et al. 2022, eqs. (9)(10)(17)): one arm of 3 "
    "large junctions (I0), one arm of 1 small junction (r*I0), ground "
    "capacitance C_g. I(phi) = r*I0*sin(phi) + I0*sin((phi-phi_ext)/3), "
    "phi_ext = 2*pi*Phi_ext/Phi0. At the steady state phi* (I(phi*)=0), "
    "I/I0 ~= alpha_tilde*phi - beta_tilde*phi^2 - gamma_tilde*phi^3 "
    "with alpha/beta/gamma from the derivatives at phi*; hbar*g3 = "
    "beta_tilde/(3*alpha_tilde)*sqrt(E_C*hbar*omega0) and hbar*g4 = "
    "gamma_tilde/(2*alpha_tilde)*E_C, E_C = e^2/(2*C_g), omega0 = "
    "1/sqrt(L*C_g), L = phi0/(I0*alpha_tilde).",
    "gamma_tilde uses the derivative-consistent cos form "
    "(1/6)*[r*cos(phi*) + (1/27)*cos((phi*-phi_ext)/3)]: the paper's "
    "eq. (15) prints sin in the second term, which is inconsistent "
    "with the derivative of I(phi) (same sign at half flux, ~2x value "
    "difference). For r > ~1/3 several stable minima of the Josephson "
    "energy can coexist; the reported phi* is then the "
    "lowest-energy (ground-state) branch and all stable equilibria "
    "are listed in stable_equilibria_rad (for r <= 1/3 the stable "
    "minimum is unique in the surveyed flux range).",
    "with I'''(phi); both forms give the same sign at half flux but "
    "differ by ~2x in value (see numerical-checks.md).",
    "phi* is the lowest-Josephson-energy stable root of I(phi)=0 in "
    "one 6*pi period ([-3*pi, 3*pi]); g3 is the 3WM coefficient and g4 "
    "the Kerr coefficient. Adjacent SNAILs are placed with alternating polarity "
    "in the device, so g3 (odd in flux) cancels cell-to-cell while g4 "
    "(even) does not — that cancellation is a layout property, not "
    "computed here.",
)
_SNAIL_REFERENCES = (
    "theory-foundation/18-jtwpa-kerr-reversal-balanced.md",
    "Ranadive et al., Nat. Commun. 13, 1737 (2022)",
)


def _snail_current(r: float, phi_ext: float, phi: float) -> float:
    return r * math.sin(phi) + math.sin((phi - phi_ext) / 3.0)


def _snail_alpha(r: float, phi_ext: float, phi: float) -> float:
    """dI/dphi at ``phi`` (= ``alpha_tilde``); > 0 marks a stable minimum."""
    return r * math.cos(phi) + (1.0 / 3.0) * math.cos((phi - phi_ext) / 3.0)


def _snail_energy(r: float, phi_ext: float, phi: float) -> float:
    """Josephson energy in units of ``E_J = phi0*I0/(2*pi)`` (up to a
    constant): ``U = -r*cos(phi) - 3*cos((phi-phi_ext)/3)``, so that
    ``dU/dphi`` is the SNAIL current. Minima (``alpha_tilde > 0``) are
    the stable equilibria."""
    return -r * math.cos(phi) - 3.0 * math.cos((phi - phi_ext) / 3.0)


def _snail_stable_equilibria(
    r: float, phi_ext: float
) -> list[tuple[float, float]]:
    """All stable equilibria ``(phi*, U)`` in one 6*pi period.

    Zeros of the SNAIL current in ``[-3*pi, 3*pi]`` (the current is
    6*pi-periodic), keeping only minima of the Josephson energy
    (``alpha_tilde > 0``). For ``r <= 1/3`` there is a unique stable
    minimum in the surveyed flux range; for larger ``r`` several can
    coexist (e.g. three at ``r = 0.7``, flux 0.45-0.55), and the
    expansion coefficients depend on which branch is taken.
    """
    lo_bound, hi_bound = -3.0 * math.pi, 3.0 * math.pi
    steps = 6000
    roots: list[float] = []

    def record(phi: float) -> None:
        if not roots or abs(phi - roots[-1]) > 1e-9:
            roots.append(phi)

    prev_x = lo_bound
    prev_v = _snail_current(r, phi_ext, prev_x)
    if prev_v == 0.0:
        record(prev_x)
    for step in range(1, steps + 1):
        x = lo_bound + (hi_bound - lo_bound) * step / steps
        v = _snail_current(r, phi_ext, x)
        if v == 0.0:
            record(x)
        elif prev_v * v < 0.0:
            lo, hi, vlo = prev_x, x, prev_v
            for _ in range(100):
                mid = 0.5 * (lo + hi)
                vm = _snail_current(r, phi_ext, mid)
                if vlo * vm <= 0.0:
                    hi = mid
                else:
                    lo, vlo = mid, vm
            record(0.5 * (lo + hi))
        prev_x, prev_v = x, v
    return [
        (phi, _snail_energy(r, phi_ext, phi))
        for phi in roots
        if _snail_alpha(r, phi_ext, phi) > 0.0
    ]


def snail_kerr(
    *,
    r: float,
    i0_ua: float,
    cg_ff: float,
    flux_ratio: float,
) -> SnailKerrResult:
    """SNAIL steady state, expansion coefficients, and g3/g4 in MHz.

    ``r`` is the small/large junction ratio (< 1), ``i0_ua`` the large-
    junction critical current in uA, ``cg_ff`` the ground capacitance in
    fF, ``flux_ratio`` is ``Phi_ext/Phi0`` (reduced modulo 1).

    Branch rule: when several stable equilibria coexist (``r > ~1/3``),
    the reported ``phi*`` is the lowest-Josephson-energy (ground-state)
    branch, and all stable equilibria are listed in
    ``stable_equilibria_rad`` with a warning; the coefficients depend
    on the branch, so an unqualified first-root selection would be
    wrong. For ``r <= 1/3`` the stable minimum is unique.
    """
    _positive("r", r)
    _positive("i0_ua", i0_ua)
    _positive("cg_ff", cg_ff)
    _finite("flux_ratio", flux_ratio)
    if r >= 1.0:
        raise ValueError(f"SNAIL r must be < 1 (small/large), got {r!r}")

    flux_mod = flux_ratio % 1.0
    phi_ext = 2.0 * math.pi * flux_mod
    equilibria = _snail_stable_equilibria(r, phi_ext)
    ec_j = ELEMENTARY_CHARGE_C**2 / (2.0 * cg_ff * 1e-15)
    ec_hz = ec_j / PLANCK_J_S

    warnings: list[str] = []
    if not equilibria:
        return SnailKerrResult(
            valid=False,
            assumptions=_SNAIL_ASSUMPTIONS,
            warnings=(
                "no stable steady state (I(phi*)=0 with "
                "alpha_tilde > 0) found in [-3*pi, 3*pi] for this flux; "
                "g3/g4 are not quoted.",
            ),
            references=_SNAIL_REFERENCES,
            r=r,
            i0_ua=i0_ua,
            cg_ff=cg_ff,
            flux_ratio=flux_ratio,
            ec_hz=ec_hz,
            stable_equilibria_rad=(),
        )
    phi_star = min(equilibria, key=lambda item: item[1])[0]
    stable_phis = tuple(sorted(phi for phi, _ in equilibria))
    if len(equilibria) > 1:
        others = ", ".join(f"{phi:.3f}" for phi in stable_phis if phi != phi_star)
        warnings.append(
            f"r = {r} has {len(equilibria)} stable equilibria at "
            f"phi* = {', '.join(f'{phi:.3f}' for phi in stable_phis)} "
            f"rad; reporting the lowest-Josephson-energy branch "
            f"phi* = {phi_star:.3f} rad (the others, at {others} rad, "
            "are metastable and give different g3/g4)."
        )
    alpha = r * math.cos(phi_star) + (1.0 / 3.0) * math.cos((phi_star - phi_ext) / 3.0)
    beta = 0.5 * (
        r * math.sin(phi_star) + (1.0 / 9.0) * math.sin((phi_star - phi_ext) / 3.0)
    )
    gamma = (1.0 / 6.0) * (
        r * math.cos(phi_star) + (1.0 / 27.0) * math.cos((phi_star - phi_ext) / 3.0)
    )
    valid = True
    omega0_ghz: float | None = None
    g3_mhz: float | None = None
    g4_mhz: float | None = None
    if alpha <= 0.0:
        valid = False
        warnings.append(
            f"alpha_tilde = {alpha:.3g} <= 0 at this flux: the cell "
            "inductance L = phi0/(I0*alpha_tilde) is not positive; "
            "g3/g4 are not quoted."
        )
    else:
        l_h = flux_quantum_wb() / (2.0 * math.pi) / (i0_ua * 1e-6) / alpha
        omega0 = 1.0 / math.sqrt(l_h * cg_ff * 1e-15)
        omega0_ghz = omega0 / (2.0 * math.pi * 1e9)
        # hbar*g3 = beta/(3*alpha)*sqrt(E_C*hbar*omega0); report g3/2pi.
        g3_mhz = (
            beta
            / (3.0 * alpha)
            * math.sqrt(ec_j * omega0 / (PLANCK_J_S / (2.0 * math.pi)))
            / (2.0 * math.pi)
            / 1e6
        )
        # hbar*g4 = gamma/(2*alpha)*E_C; report g4/2pi.
        g4_mhz = (
            gamma
            / (2.0 * alpha)
            * ec_j
            / (PLANCK_J_S / (2.0 * math.pi))
            / (2.0 * math.pi)
            / 1e6
        )
    if abs(beta) < 1e-12:
        warnings.append(
            "beta_tilde ~= 0 at this flux: g3 vanishes here (the 3WM "
            "coefficient is flux-tuned through zero; at half flux this "
            "is the Kerr-maximum / g3-free operating point)."
        )
    return SnailKerrResult(
        valid=valid,
        assumptions=_SNAIL_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_SNAIL_REFERENCES,
        r=r,
        i0_ua=i0_ua,
        cg_ff=cg_ff,
        flux_ratio=flux_ratio,
        phi_star_rad=phi_star,
        stable_equilibria_rad=stable_phis,
        alpha_tilde=alpha,
        beta_tilde=beta,
        gamma_tilde=gamma,
        ec_hz=ec_hz,
        omega0_ghz=omega0_ghz,
        g3_mhz=g3_mhz,
        g4_mhz=g4_mhz,
    )


# --- end TWPA section 9A ---


@dataclass(frozen=True)
class TwpaGainResult(TheoryResult):
    _calculator: ClassVar[str] = "twpa-gain"
    r: float = 0.0
    flux_ratio: float = 0.0
    f_pump_hz: float = 0.0
    f_signal_hz: float = 0.0
    f_idler_hz: float = 0.0
    n_cells: int = 0
    cell_length_um: float | None = None
    length_mm: float | None = None
    k_pump_per_cell_rad: float | None = None
    k_signal_per_cell_rad: float | None = None
    k_idler_per_cell_rad: float | None = None
    delta_k_per_cell_rad: float | None = None
    alpha_p_per_cell_rad: float | None = None
    theta_nl_rad: float | None = None
    alpha_s_per_alpha_p: float | None = None
    alpha_i_per_alpha_p: float | None = None
    alpha_nl_per_alpha_p: float | None = None
    kappa_per_cell_rad: float | None = None
    kappa_total_rad: float | None = None
    coupling_prefactor: float | None = None
    g_per_cell_rad: float | None = None
    g_total: float | None = None
    gain_linear: float | None = None
    gain_db: float | None = None
    gain_at_phase_match_db: float | None = None
    required_alpha_p_per_cell_rad: float | None = None
    phase_matched: bool = False
    l_series_ph: float = 0.0
    l_snail_h: float | None = None
    l_cell_h: float | None = None


_TWPA_GAIN_ASSUMPTIONS = (
    "Coupled-mode gain, degenerate 4WM (2*omega_p = omega_s + omega_i), "
    "slowly-varying envelope + undepleted pump, lossless, no reflections, "
    "single idler mode (Bell & Samolov 2015 eqs. (3)-(5); Bell 2025 "
    "eq. (6); Ranadive et al. 2022 eqs. (2)(3) — same form). "
    "G = |cosh(g*z) - i*(kappa/(2*g))*sinh(g*z)|^2 with "
    "g = sqrt(kappa_s*kappa_i - (kappa/2)^2), kappa = -Delta_k + "
    "2*alpha_p - alpha_s - alpha_i; when g^2 < 0 the gain is the "
    "oscillatory form with cos/sin instead of cosh/sinh.",
    "Dispersion (Bell 2015 appendix A eq. (A14); Bell 2025 eq. (3)): "
    "k(omega) per cell = omega*sqrt(L0*C_gnd)/sqrt(D - omega^2*L0*C_js*"
    "(r/2+2)), D = r/2 + 2*cos(2*pi*Phi/Phi0), L0 = phi0/I_js0. "
    "Delta_k = k_s + k_i - 2*k_p >= 0 for r > r0.",
    "Kerr (SPM/XPM) ratios, gamma-free: alpha_s/alpha_p = "
    "2*(k_s/k_p)^3*(omega_p/omega_s)^2, alpha_i/alpha_p likewise, so "
    "alpha_nl/alpha_p = alpha_s/alpha_p + alpha_i/alpha_p - 2 and "
    "kappa = -Delta_k - alpha_p*(alpha_nl/alpha_p). The pump strength "
    "is an input — alpha_p per cell, or the signed measured nonlinear "
    "phase shift theta_NL = alpha_p*n_cells (negative for inverse "
    "Kerr, gamma < 0). gamma itself is never used: see the section "
    "header on the Bell 2015 eq. (2)/(A13) SI normalisation ambiguity. "
    "The k^3 form is Bell 2015 appendix A; Bell 2025 eq. (8) as printed "
    "gives alpha_{s,i} proportional to k_{s,i}^2*k_p^2, whose ratio to "
    "alpha_p (proportional to k_p^5) is not dimensionless, so the 2015 "
    "form is used here and the 2025 print form is treated as a typo.",
    "Per-cell series inductance L_s (lead + SNAIL-loop-arm inductance, "
    "theory ch. 20 §1, §7 S1) adds to the SNAIL inductance: L_cell = "
    "L_snail + L_s, with L_snail = L0/D at the operating flux. It shifts "
    "every k and lowers the plasma edge; the Kerr ratios are unchanged "
    "(they depend on k ratios, not on L0). L_s = 0 reproduces the Bell "
    "dispersion exactly. L_s is an input (measured / magnetostatic), "
    "never fitted to absorb a dispersion error.",
    "Coupling prefactor P = sqrt[(k_s^2*k_i^2*(2*k_p-k_s)*(2*k_p-k_i)*"
    "omega_p^4)/(k_p^6*omega_i^2*omega_s^2)] (Bell 2015 eq. (5)); at "
    "phase match (kappa = 0) g = P*|alpha_p| and G = cosh^2(P*"
    "theta_NL), reported as gain_at_phase_match_db. Near the pump "
    "kappa ~= 2*alpha_p and the gain is only quadratic in length, "
    "G ~= 1 + (alpha_p*z)^2.",
)
_TWPA_GAIN_REFERENCES = (
    "theory-foundation/18-jtwpa-kerr-reversal-balanced.md",
    "theory-foundation/20-parasitic-inductance.md",
    "Bell & Samolov, Phys. Rev. Applied 4, 024014 (2015)",
    "Bell, arXiv:2507.17039 (2025)",
    "Ranadive et al., Nat. Commun. 13, 1737 (2022)",
)


def _twpa_snail_inductance_h(
    r: float, flux_ratio: float, i_js0_a: float, l_series_h: float = 0.0
) -> tuple[float, float] | None:
    """``(L_snail, L_cell)`` in henry at the operating flux, or ``None``.

    ``L_snail = L0 / D`` with ``L0 = phi0 / I_js0`` and ``D = r/2 +
    2*cos(2*pi*Phi/Phi0)`` (Bell 2015 appendix A); ``L_cell`` adds the
    per-cell linear series inductance ``L_s`` (lead + loop-arm
    inductance, theory ch. 20 §1, §7 S1) in series with the SNAIL.
    ``None`` when ``D <= 0`` (no stable SNAIL inductance there).
    """
    d_coeff = r / 2.0 + 2.0 * math.cos(2.0 * math.pi * flux_ratio)
    if d_coeff <= 0.0:
        return None
    l0 = flux_quantum_wb() / (2.0 * math.pi) / i_js0_a
    l_snail = l0 / d_coeff
    return l_snail, l_snail + l_series_h


def _twpa_k_per_cell(
    f_hz: float,
    *,
    r: float,
    flux_ratio: float,
    i_js0_a: float,
    c_gnd_f: float,
    c_js_f: float,
    l_series_h: float = 0.0,
) -> float | None:
    """Dispersion ``k`` in rad/cell, or ``None`` above the plasma edge.

    Ladder dispersion ``k^2 = omega^2 * L_cell * C_gnd / (1 - omega^2 *
    L_cell * C_js * (r/2+2))`` with ``L_cell = L_snail + L_s``. At
    ``L_s = 0`` this is exactly the Bell form ``k = omega*sqrt(L0*C_gnd)
    / sqrt(D - omega^2*L0*C_js*(r/2+2))`` (multiply numerator and
    denominator by ``sqrt(D)``). A series inductance lowers the plasma
    edge (more inductance per cell) and shifts every ``k``.
    """
    inductances = _twpa_snail_inductance_h(r, flux_ratio, i_js0_a, l_series_h)
    if inductances is None:
        return None
    _, l_cell = inductances
    omega = 2.0 * math.pi * f_hz
    radicand = 1.0 - omega**2 * l_cell * c_js_f * (r / 2.0 + 2.0)
    if radicand <= 0.0:
        return None
    return omega * math.sqrt(l_cell * c_gnd_f) / math.sqrt(radicand)


def twpa_gain(
    *,
    r: float,
    flux_ratio: float,
    i_js0_ua: float,
    c_gnd_ff: float,
    c_js_ff: float,
    f_pump_hz: float,
    f_signal_hz: float,
    n_cells: int,
    alpha_p_per_cell_rad: float | None = None,
    theta_nl_rad: float | None = None,
    cell_length_um: float | None = None,
    l_series_ph: float = 0.0,
) -> TwpaGainResult:
    """Coupled-mode TWPA gain with dispersion + Kerr + phase mismatch.

    Exactly one of ``alpha_p_per_cell_rad`` (signed, rad/cell; negative
    for inverse Kerr) and ``theta_nl_rad`` (signed, ``alpha_p*n_cells``,
    as measured by Bell 2025) must be given. ``f_idler = 2*f_pump -
    f_signal`` must be positive. ``n_cells`` is the chain length in cells.

    ``l_series_ph`` is the per-cell linear series inductance (pH, lead +
    SNAIL-loop-arm inductance, theory ch. 20 §1, §7 S1): it adds to the
    SNAIL inductance (``L_cell = L_snail + L_s``), shifting every ``k``
    and lowering the plasma edge. Default 0 reproduces the Bell
    dispersion exactly.
    """
    _positive("r", r)
    _finite("flux_ratio", flux_ratio)
    _positive("i_js0_ua", i_js0_ua)
    _positive("c_gnd_ff", c_gnd_ff)
    _positive("c_js_ff", c_js_ff)
    _positive("f_pump_hz", f_pump_hz)
    _positive("f_signal_hz", f_signal_hz)
    _nonnegative("l_series_ph", l_series_ph)
    if n_cells <= 0:
        raise ValueError(f"n_cells must be positive, got {n_cells!r}")
    if cell_length_um is not None:
        _positive("cell_length_um", cell_length_um)
    if (alpha_p_per_cell_rad is None) == (theta_nl_rad is None):
        raise ValueError("give exactly one of alpha_p_per_cell_rad and theta_nl_rad")
    if alpha_p_per_cell_rad is not None:
        _finite("alpha_p_per_cell_rad", alpha_p_per_cell_rad)
        alpha_p = alpha_p_per_cell_rad
        theta = alpha_p * n_cells
    else:
        assert theta_nl_rad is not None
        _finite("theta_nl_rad", theta_nl_rad)
        theta = theta_nl_rad
        alpha_p = theta_nl_rad / n_cells
    f_idler_hz = 2.0 * f_pump_hz - f_signal_hz
    if f_idler_hz <= 0.0:
        raise ValueError(
            f"f_signal {f_signal_hz:g} Hz must be below 2*f_pump "
            f"({2.0 * f_pump_hz:g} Hz) so the idler frequency is positive"
        )

    warnings: list[str] = []
    inductances = _twpa_snail_inductance_h(
        r, flux_ratio, i_js0_ua * 1e-6, l_series_ph * 1e-12
    )
    l_snail_h = inductances[0] if inductances is not None else None
    l_cell_h = inductances[1] if inductances is not None else None
    if (
        inductances is not None
        and l_series_ph > 0.0
        and l_series_ph * 1e-12 > 0.1 * inductances[0]
    ):
        warnings.append(
            f"L_s = {l_series_ph:g} pH is > 10% of the SNAIL inductance "
            f"({inductances[0] * 1e12:.3g} pH at this flux): dispersion is "
            "sensitive to the lead/loop-arm geometry — extract L_s "
            "magnetostatically rather than fitting it to the gain."
        )
    base: dict[str, Any] = {
        "r": r,
        "flux_ratio": flux_ratio,
        "f_pump_hz": f_pump_hz,
        "f_signal_hz": f_signal_hz,
        "f_idler_hz": f_idler_hz,
        "n_cells": n_cells,
        "cell_length_um": cell_length_um,
        "length_mm": (
            n_cells * cell_length_um / 1000.0 if cell_length_um is not None else None
        ),
        "alpha_p_per_cell_rad": alpha_p,
        "theta_nl_rad": theta,
        "l_series_ph": l_series_ph,
        "l_snail_h": l_snail_h,
        "l_cell_h": l_cell_h,
    }
    if f_signal_hz == f_pump_hz:
        warnings.append(
            "degenerate signal = pump = idler: the coupled-mode model "
            "still evaluates, but signal/idler separation is undefined "
            "there (the balanced-TWPA degenerate point)."
        )
    kp = _twpa_k_per_cell(
        f_pump_hz, r=r, flux_ratio=flux_ratio, i_js0_a=i_js0_ua * 1e-6,
        c_gnd_f=c_gnd_ff * 1e-15, c_js_f=c_js_ff * 1e-15,
        l_series_h=l_series_ph * 1e-12,
    )
    ks = _twpa_k_per_cell(
        f_signal_hz, r=r, flux_ratio=flux_ratio, i_js0_a=i_js0_ua * 1e-6,
        c_gnd_f=c_gnd_ff * 1e-15, c_js_f=c_js_ff * 1e-15,
        l_series_h=l_series_ph * 1e-12,
    )
    ki = _twpa_k_per_cell(
        f_idler_hz, r=r, flux_ratio=flux_ratio, i_js0_a=i_js0_ua * 1e-6,
        c_gnd_f=c_gnd_ff * 1e-15, c_js_f=c_js_ff * 1e-15,
        l_series_h=l_series_ph * 1e-12,
    )
    if kp is None or ks is None or ki is None:
        return TwpaGainResult(
            valid=False,
            assumptions=_TWPA_GAIN_ASSUMPTIONS,
            warnings=tuple(
                warnings
                + [
                    "dispersion denominator 1 - omega^2*L_cell*C_js*(r/2+2) "
                    "<= 0 at pump, signal, or idler: that frequency is "
                    "at/above the plasma edge (or D <= 0 at this flux); "
                    "k is imaginary and no gain is quoted."
                ]
            ),
            references=_TWPA_GAIN_REFERENCES,
            **base,
        )
    wp = 2.0 * math.pi * f_pump_hz
    ws = 2.0 * math.pi * f_signal_hz
    wi = 2.0 * math.pi * f_idler_hz
    delta_k = ks + ki - 2.0 * kp
    ratio_s = 2.0 * (ks / kp) ** 3 * (wp / ws) ** 2
    ratio_i = 2.0 * (ki / kp) ** 3 * (wp / wi) ** 2
    ratio_nl = ratio_s + ratio_i - 2.0
    kappa = -delta_k - alpha_p * ratio_nl
    required_alpha_p: float | None = None
    if abs(ratio_nl) > 1e-12:
        required_alpha_p = -delta_k / ratio_nl
    if required_alpha_p is not None and alpha_p * required_alpha_p < 0.0:
        warnings.append(
            "alpha_p has the opposite sign to the phase-matching value: "
            "with this Kerr sign kappa cannot vanish (inverse Kerr "
            "needs alpha_p < 0 when Delta_k > 0); gain stays in the "
            "quadratic-in-length regime near the pump."
        )
    prefactor_sq = (
        ks**2 * ki**2 * (2.0 * kp - ks) * (2.0 * kp - ki) * wp**4
    ) / (kp**6 * wi**2 * ws**2)
    if prefactor_sq < 0.0:
        return TwpaGainResult(
            valid=False,
            assumptions=_TWPA_GAIN_ASSUMPTIONS,
            warnings=tuple(
                warnings
                + [
                    "coupling-prefactor radicand < 0 (idler wavenumber "
                    "k_i > 2*k_p, signal too far from the pump): the "
                    "Bell eq. (5) prefactor is not real there and no "
                    "gain is quoted; move the signal closer to the pump."
                ]
            ),
            references=_TWPA_GAIN_REFERENCES,
            k_pump_per_cell_rad=kp,
            k_signal_per_cell_rad=ks,
            k_idler_per_cell_rad=ki,
            delta_k_per_cell_rad=delta_k,
            alpha_s_per_alpha_p=ratio_s,
            alpha_i_per_alpha_p=ratio_i,
            alpha_nl_per_alpha_p=ratio_nl,
            kappa_per_cell_rad=kappa,
            kappa_total_rad=kappa * n_cells,
            required_alpha_p_per_cell_rad=required_alpha_p,
            **base,
        )
    prefactor = math.sqrt(prefactor_sq)
    g_sq = (prefactor * alpha_p) ** 2 - (kappa / 2.0) ** 2
    gain_at_pm = math.cosh(prefactor * abs(alpha_p) * n_cells) ** 2
    if g_sq >= 0.0:
        g = math.sqrt(g_sq)
        if g > 0.0:
            gain = abs(
                complex(math.cosh(g * n_cells), 0.0)
                - 1j * (kappa / (2.0 * g)) * math.sinh(g * n_cells)
            ) ** 2
        else:
            gain = 1.0 + (kappa * n_cells / 2.0) ** 2 if kappa != 0.0 else 1.0
    else:
        g_imag = math.sqrt(-g_sq)
        gain = abs(
            complex(math.cos(g_imag * n_cells), 0.0)
            - 1j * (kappa / (2.0 * g_imag)) * math.sin(g_imag * n_cells)
        ) ** 2
        warnings.append(
            "g^2 < 0 (|kappa|/2 > P*|alpha_p|): gain is oscillatory in "
            "length, not exponential — this signal frequency is outside "
            "the phase-matched lobes."
        )
        g = g_imag
    phase_matched = abs(kappa * n_cells) < 0.05
    if abs(theta) > 5.0:
        warnings.append(
            f"|theta_NL| = {abs(theta):.3g} rad > 5: the undepleted-pump "
            "assumption is strained (Bell 2025: theta_NL departs from "
            "proportional-to-P_p above ~3 rad); treat the gain as an "
            "upper bound."
        )
    if delta_k < 0.0:
        warnings.append(
            "Delta_k < 0: the dispersion mismatch is negative, contrary "
            "to the r > r0 proof in Bell & Samolov 2015; check the "
            "flux/r parameters."
        )
    return TwpaGainResult(
        valid=True,
        assumptions=_TWPA_GAIN_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_TWPA_GAIN_REFERENCES,
        k_pump_per_cell_rad=kp,
        k_signal_per_cell_rad=ks,
        k_idler_per_cell_rad=ki,
        delta_k_per_cell_rad=delta_k,
        alpha_s_per_alpha_p=ratio_s,
        alpha_i_per_alpha_p=ratio_i,
        alpha_nl_per_alpha_p=ratio_nl,
        kappa_per_cell_rad=kappa,
        kappa_total_rad=kappa * n_cells,
        coupling_prefactor=prefactor,
        g_per_cell_rad=g,
        g_total=g * n_cells,
        gain_linear=gain,
        gain_db=10.0 * math.log10(gain) if gain > 0.0 else None,
        gain_at_phase_match_db=(
            10.0 * math.log10(gain_at_pm) if gain_at_pm > 0.0 else None
        ),
        required_alpha_p_per_cell_rad=required_alpha_p,
        phase_matched=phase_matched,
        **base,
    )


@dataclass(frozen=True)
class TwpaPhaseMatchPoint:
    f_signal_hz: float
    gain_db: float | None
    kappa_per_cell_rad: float


@dataclass(frozen=True)
class TwpaPhaseMatchResult(TheoryResult):
    _calculator: ClassVar[str] = "twpa-phase-match"
    r: float = 0.0
    flux_ratio: float = 0.0
    f_pump_hz: float = 0.0
    alpha_p_per_cell_rad: float = 0.0
    n_cells: int = 0
    points: tuple[TwpaPhaseMatchPoint, ...] = ()
    l_series_ph: float = 0.0


def twpa_phase_match(
    *,
    r: float,
    flux_ratio: float,
    i_js0_ua: float,
    c_gnd_ff: float,
    c_js_ff: float,
    f_pump_hz: float,
    alpha_p_per_cell_rad: float,
    n_cells: int,
    scan_points: int = 400,
    l_series_ph: float = 0.0,
) -> TwpaPhaseMatchResult:
    """Signal frequencies where ``kappa = 0`` for a given pump strength.

    Scans ``f_signal`` in ``(0, 2*f_pump)``, bisects each sign change
    of ``kappa(f_signal)``, and quotes the coupled-mode gain at each
    root. Returns no points when the Kerr sign cannot cancel
    ``Delta_k`` (e.g. ``alpha_p > 0`` with ``Delta_k > 0``).

    The pump point itself is a trivial root (``kappa = 0`` at
    degeneracy, ``f_signal = f_pump = f_idler``), so the scan never
    brackets across it: the grid skips a guard of one grid step on
    either side of the pump, and each side is then refined inward
    geometrically (``step/2, step/4, ...``) so that lobe roots
    arbitrarily close to the pump for weak pumping are still found.
    When the pump sits just below the plasma edge, the real-dispersion
    interval can be narrower than the grid spacing and the coarse grid
    supplies no valid seed; the refinement then establishes its own
    seed by walking inward to the first evaluable kappa and bisecting
    validity outward to the band edge.
    The same geometric refinement runs toward both domain endpoints
    (``f_signal -> 0`` and ``f_signal -> 2*f_pump``), so roots in the
    frequency tails are not excluded by the scan bounds either. Two
    roots can also fall inside one grid interval, leaving kappa with
    the same sign at both endpoints; those paired roots are hunted by
    an extremum-aware pass that bisects kappa' inside same-sign
    intervals. Roots whose gain evaluation is invalid (e.g. outside
    the real coupling-prefactor domain) are formal kappa zeros only:
    they are reported in the warnings with the gain diagnostic, never
    as points with ``gain_db=None``. A pump outside the dispersion
    domain (e.g. above the plasma edge) makes the result invalid
    instead of "no roots found".
    """
    _positive("r", r)
    _finite("flux_ratio", flux_ratio)
    _positive("i_js0_ua", i_js0_ua)
    _positive("c_gnd_ff", c_gnd_ff)
    _positive("c_js_ff", c_js_ff)
    _positive("f_pump_hz", f_pump_hz)
    _finite("alpha_p_per_cell_rad", alpha_p_per_cell_rad)
    _nonnegative("l_series_ph", l_series_ph)
    if n_cells <= 0:
        raise ValueError(f"n_cells must be positive, got {n_cells!r}")
    if scan_points < 10:
        raise ValueError(f"scan_points must be >= 10, got {scan_points!r}")

    _gain_kwargs: dict[str, Any] = dict(
        r=r,
        flux_ratio=flux_ratio,
        i_js0_ua=i_js0_ua,
        c_gnd_ff=c_gnd_ff,
        c_js_ff=c_js_ff,
        f_pump_hz=f_pump_hz,
        n_cells=n_cells,
        alpha_p_per_cell_rad=alpha_p_per_cell_rad,
        l_series_ph=l_series_ph,
    )

    def kappa_at(f_signal_hz: float) -> float | None:
        return twpa_gain(f_signal_hz=f_signal_hz, **_gain_kwargs).kappa_per_cell_rad

    def gain_at(f_signal_hz: float) -> TwpaGainResult:
        return twpa_gain(f_signal_hz=f_signal_hz, **_gain_kwargs)

    # Pump-dispersion probe: at the degenerate point the signal and
    # idler are both the pump, so this evaluates exactly the pump's
    # dispersion. If it is invalid (e.g. pump above the plasma edge),
    # no kappa value anywhere in the scan is meaningful; report that
    # instead of a misleading "no roots" verdict.
    probe = gain_at(f_pump_hz)
    if not probe.valid:
        return TwpaPhaseMatchResult(
            valid=False,
            assumptions=_TWPA_GAIN_ASSUMPTIONS,
            warnings=tuple(
                [
                    "pump dispersion is outside the model domain: "
                    "twpa_gain at the degenerate point (f_signal = "
                    "f_pump) is invalid, so no kappa(f_signal) value "
                    "in (0, 2*f_pump) can be evaluated.",
                ]
                + list(probe.warnings)
            ),
            references=_TWPA_GAIN_REFERENCES,
            r=r,
            flux_ratio=flux_ratio,
            f_pump_hz=f_pump_hz,
            alpha_p_per_cell_rad=alpha_p_per_cell_rad,
            n_cells=n_cells,
            points=(),
            l_series_ph=l_series_ph,
        )

    points: list[TwpaPhaseMatchPoint] = []
    # Formal kappa zeros whose gain evaluation is invalid (e.g. the
    # coupling-prefactor radicand is negative there): kappa is still
    # defined by its formula, so the scan can locate them, but they are
    # not phase-matching points supported by the gain model. They are
    # reported in the warnings with the gain diagnostic, never as
    # points with gain_db=None.
    formal_roots: list[float] = []
    formal_diagnostics: list[str] = []

    def append_root(f_signal_hz: float) -> bool:
        """Record a kappa root; True if it is a supported point.

        Returns False for a formal root (gain invalid there): the root
        is recorded in the warnings with the gain diagnostic instead.
        Callers keep walking inward after a formal root — one nearer
        the band edge can hide a supported root nearer the pump.
        """
        gain = gain_at(f_signal_hz)
        if not gain.valid:
            formal_roots.append(f_signal_hz)
            for diagnostic in gain.warnings:
                if diagnostic not in formal_diagnostics:
                    formal_diagnostics.append(diagnostic)
            return False
        points.append(
            TwpaPhaseMatchPoint(
                f_signal_hz=f_signal_hz,
                gain_db=gain.gain_db,
                kappa_per_cell_rad=gain.kappa_per_cell_rad or 0.0,
            )
        )
        return True

    def bisect_root(a: float, b: float, ka: float) -> float | None:
        """Bisect a kappa sign change bracketed by ``a`` and ``b``.

        Both endpoints must lie on the same side of the pump, so the
        bisection can never converge onto the trivial degenerate root.
        Returns ``None`` if kappa becomes unevaluable inside the bracket.
        """
        for _ in range(80):
            mid = 0.5 * (a + b)
            km = kappa_at(mid)
            if km is None:
                return None
            if ka * km <= 0.0:
                b = mid
            else:
                a, ka = mid, km
        return 0.5 * (a + b)

    warnings: list[str] = []
    lo = 0.001 * f_pump_hz
    hi = 1.999 * f_pump_hz
    step = (hi - lo) / (scan_points - 1)
    # Guard of one grid step around the pump: the trivial degenerate
    # root sits exactly at f_pump, so no bracket may cross it.
    grid = [
        lo + (hi - lo) * i / (scan_points - 1) for i in range(scan_points)
    ]
    any_valid = False
    # Innermost sampled (frequency, kappa) on each side of the pump,
    # for the near-pump refinement below, and outermost sampled points
    # for the tail refinement. ``samples`` records the valid grid
    # samples in order (None separators at the pump guard and at
    # unevaluable samples) for the paired-root refinement below.
    inner: dict[str, tuple[float, float] | None] = {"below": None, "above": None}
    outer: dict[str, tuple[float, float] | None] = {"low": None, "high": None}
    samples: list[tuple[float, float] | None] = []
    prev_f: float | None = None
    prev_k: float | None = None
    for f_signal in grid:
        if abs(f_signal - f_pump_hz) < step:
            samples.append(None)
            prev_f, prev_k = None, None
            continue
        k_value = kappa_at(f_signal)
        if k_value is None:
            samples.append(None)
            prev_f, prev_k = None, None
            continue
        samples.append((f_signal, k_value))
        any_valid = True
        side = "below" if f_signal < f_pump_hz else "above"
        current_inner = inner[side]
        if current_inner is None or abs(f_signal - f_pump_hz) < abs(
            current_inner[0] - f_pump_hz
        ):
            inner[side] = (f_signal, k_value)
        tail = "low" if f_signal < f_pump_hz else "high"
        current_outer = outer[tail]
        if current_outer is None or (
            (tail == "low" and f_signal < current_outer[0])
            or (tail == "high" and f_signal > current_outer[0])
        ):
            outer[tail] = (f_signal, k_value)
        if k_value == 0.0:
            append_root(f_signal)
        elif prev_k is not None and prev_f is not None and k_value * prev_k < 0.0:
            root = bisect_root(prev_f, f_signal, prev_k)
            if root is not None:
                append_root(root)
        prev_f, prev_k = f_signal, k_value

    # Paired-root (extremum) refinement: two roots can fall inside one
    # grid interval, leaving kappa with the same sign at both endpoints
    # (a dip below zero, or a bump above it), so the sign-change scan
    # misses both — the near-pump and tail refinements do not revisit
    # interior grid intervals. A dip/bump inside an interval forces
    # kappa' to change sign there, so check the endpoint derivatives
    # (central differences, cached); on a sign flip, locate the
    # extremum by bisecting kappa' and bisect each half in which kappa
    # at the extremum has the opposite sign to the endpoint. Only
    # same-sign pairs are considered here: sign-change pairs were
    # already bisected by the grid scan, so no root can be duplicated.
    deriv_cache: dict[float, float | None] = {}

    def kappa_prime_at(f_signal_hz: float) -> float | None:
        if f_signal_hz in deriv_cache:
            return deriv_cache[f_signal_hz]
        h = step * 1e-3
        k_plus = kappa_at(f_signal_hz + h)
        k_minus = kappa_at(f_signal_hz - h)
        value = (
            None
            if k_plus is None or k_minus is None
            else (k_plus - k_minus) / (2.0 * h)
        )
        deriv_cache[f_signal_hz] = value
        return value

    def bisect_extremum(a: float, b: float, da: float) -> float | None:
        """Locate the kappa extremum in [a, b] by bisecting kappa'."""
        for _ in range(50):
            mid = 0.5 * (a + b)
            dm = kappa_prime_at(mid)
            if dm is None:
                return None
            if da * dm <= 0.0:
                b = mid
            else:
                a, da = mid, dm
        return 0.5 * (a + b)

    segment: list[tuple[float, float]] = []
    for sample in samples + [None]:
        if sample is None:
            for (a, ka), (b, kb) in zip(segment, segment[1:]):
                if ka * kb <= 0.0:
                    continue
                da = kappa_prime_at(a)
                db = kappa_prime_at(b)
                if da is None or db is None or da * db >= 0.0:
                    continue
                extremum = bisect_extremum(a, b, da)
                if extremum is None:
                    continue
                k_ext = kappa_at(extremum)
                if k_ext is None:
                    continue
                if k_ext == 0.0:
                    append_root(extremum)
                    continue
                if k_ext * ka < 0.0:
                    root = bisect_root(a, extremum, ka)
                    if root is not None:
                        append_root(root)
                if k_ext * kb < 0.0:
                    root = bisect_root(extremum, b, k_ext)
                    if root is not None:
                        append_root(root)
            segment = []
        else:
            segment.append(sample)

    # Near-pump refinement: lobe roots approach the pump as the pump
    # weakens, so probe geometrically inward from the innermost grid
    # point on each side and bisect any sign change found there. A root
    # already found by the grid scan lies outside the innermost grid
    # point, so the probes on its inside share one sign and cannot
    # duplicate it. When the coarse grid supplied no valid seed on a
    # side (the pump just below the plasma edge pinches the real
    # dispersion interval to narrower than the grid spacing), the walk
    # establishes its own seed: it walks inward until kappa becomes
    # evaluable, then pushes the seed outward to the edge of the valid
    # band by bisecting validity, so a root between the first valid
    # probe and the band edge is not missed.
    for side, sign in (("below", -1.0), ("above", +1.0)):
        innermost = inner[side]
        if innermost is not None:
            prev_probe_f: float | None = innermost[0]
            prev_probe_k: float | None = innermost[1]
        else:
            prev_probe_f, prev_probe_k = None, None
        last_invalid_d: float | None = None
        for k in range(1, 25):
            probe_d = step / (2.0**k)
            probe_f = f_pump_hz + sign * probe_d
            probe_k = kappa_at(probe_f)
            if probe_k is None:
                last_invalid_d = probe_d
                continue
            any_valid = True
            if prev_probe_k is None or prev_probe_f is None:
                # First valid probe on this side: establish the
                # outermost valid seed by bisecting validity between
                # this probe (valid) and the last invalid probe, or the
                # one-grid-step guard edge when no probe was invalid.
                outer_d = (
                    last_invalid_d if last_invalid_d is not None else step
                )
                outer_k = kappa_at(f_pump_hz + sign * outer_d)
                if outer_k is None:
                    lo_d, hi_d = probe_d, outer_d
                    for _ in range(40):
                        mid_d = 0.5 * (lo_d + hi_d)
                        if kappa_at(f_pump_hz + sign * mid_d) is None:
                            hi_d = mid_d
                        else:
                            lo_d = mid_d
                    outer_d = lo_d
                    outer_k = kappa_at(f_pump_hz + sign * outer_d)
                if outer_k is not None:
                    prev_probe_f, prev_probe_k = (
                        f_pump_hz + sign * outer_d,
                        outer_k,
                    )
                else:
                    prev_probe_f, prev_probe_k = probe_f, probe_k
                # Process the first evaluable probe against the seed
                # instead of discarding it: the seed sits near the band
                # edge and this probe is the first evaluable point
                # inside it, so the two can bracket a root (the seed
                # and the next inward probe may share one sign while
                # enclosing two).
                if probe_k == 0.0:
                    append_root(probe_f)
                elif probe_k * prev_probe_k < 0.0:
                    root = bisect_root(prev_probe_f, probe_f, prev_probe_k)
                    if root is not None:
                        append_root(root)
                prev_probe_f, prev_probe_k = probe_f, probe_k
                continue
            if probe_k == 0.0:
                append_root(probe_f)
                # A probe exactly on a root: keep walking inward (a
                # zero probe cannot bracket a spurious sign change).
            elif probe_k * prev_probe_k < 0.0:
                root = bisect_root(prev_probe_f, probe_f, prev_probe_k)
                if root is not None:
                    # append_root records formal roots in the warnings
                    # and only lists supported roots as points; either
                    # way keep walking inward — a formal root nearer the
                    # band edge can hide a supported root nearer the pump.
                    append_root(root)
            prev_probe_f, prev_probe_k = probe_f, probe_k

    # Tail refinement: the scan bounds are (0.001, 1.999)*f_pump, but
    # roots can sit even closer to a domain endpoint than the outermost
    # grid point. Walk geometrically from the outermost sampled point
    # toward each endpoint (halving the distance each step) and bisect
    # any sign change found there; kappa approaches a finite limit at
    # either endpoint, so a sign change against the outermost point is
    # a genuine root. Stops when kappa becomes unevaluable (e.g. the
    # prefactor radicand turns negative in the far tail).
    for tail, endpoint in (("low", 0.0), ("high", 2.0 * f_pump_hz)):
        outermost = outer[tail]
        if outermost is None:
            continue
        prev_probe_f, prev_probe_k = outermost
        for _ in range(40):
            probe_f = 0.5 * (prev_probe_f + endpoint)
            if probe_f <= 0.0 or probe_f >= 2.0 * f_pump_hz:
                break
            probe_k = kappa_at(probe_f)
            if probe_k is None:
                break
            any_valid = True
            if probe_k == 0.0:
                append_root(probe_f)
                # A probe exactly on a root: keep walking toward the
                # endpoint (a zero probe cannot bracket a spurious
                # sign change).
            elif probe_k * prev_probe_k < 0.0:
                root = bisect_root(prev_probe_f, probe_f, prev_probe_k)
                if root is not None:
                    # Keep walking after a formal root as well as after
                    # a supported one: several zeros can share one tail.
                    append_root(root)
            prev_probe_f, prev_probe_k = probe_f, probe_k

    points.sort(key=lambda p: p.f_signal_hz)
    if not any_valid:
        return TwpaPhaseMatchResult(
            valid=False,
            assumptions=_TWPA_GAIN_ASSUMPTIONS,
            warnings=(
                "no kappa(f_signal) value could be evaluated over "
                "(0, 2*f_pump): every scanned signal frequency is "
                "outside the dispersion domain (e.g. prefactor "
                "radicand < 0 far from the pump); no phase-matching "
                "search is possible.",
            ),
            references=_TWPA_GAIN_REFERENCES,
            r=r,
            flux_ratio=flux_ratio,
            f_pump_hz=f_pump_hz,
            alpha_p_per_cell_rad=alpha_p_per_cell_rad,
            n_cells=n_cells,
            points=(),
            l_series_ph=l_series_ph,
        )
    if not points:
        if formal_roots:
            warnings.append(
                "formal kappa = 0 roots found at "
                + ", ".join(f"{f / 1e9:.3f} GHz" for f in formal_roots)
                + ", but twpa_gain is invalid there ("
                + "; ".join(formal_diagnostics)
                + "); no phase-matching point supported by the gain "
                "model exists."
            )
        else:
            warnings.append(
                "no kappa = 0 root found in (0.001*f_pump, 1.999*f_pump) "
                f"at a grid spacing of {step / 1e9:.3f} GHz, with "
                "extremum-aware refinement of same-sign intervals and "
                "geometric refinement toward the pump and both "
                "endpoints: with this alpha_p sign/magnitude the Kerr "
                "term cannot cancel Delta_k > 0 (inverse Kerr needs "
                "alpha_p < 0 of sufficient magnitude); the gain stays "
                "quadratic in length. This is a resolution-limited "
                "search, not a proof of absence: roots sharing one "
                "grid interval with several extrema narrower than the "
                "grid spacing may still be missed."
            )
    elif formal_roots:
        warnings.append(
            "formal kappa = 0 roots at "
            + ", ".join(f"{f / 1e9:.3f} GHz" for f in formal_roots)
            + " were excluded: twpa_gain is invalid there ("
            + "; ".join(formal_diagnostics)
            + "); only the listed points are supported by the gain model."
        )
    return TwpaPhaseMatchResult(
        valid=True,
        assumptions=_TWPA_GAIN_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_TWPA_GAIN_REFERENCES,
        r=r,
        flux_ratio=flux_ratio,
        f_pump_hz=f_pump_hz,
        alpha_p_per_cell_rad=alpha_p_per_cell_rad,
        n_cells=n_cells,
        points=tuple(points),
        l_series_ph=l_series_ph,
    )


# --- end TWPA section 9B ---


@dataclass(frozen=True)
class BalancedTwpaResult(TheoryResult):
    _calculator: ClassVar[str] = "twpa-balanced"
    amplitude_ratio: float = 1.0
    eta: float = 0.0
    amplitude_imbalance_db: float = 0.0
    phase_imbalance_deg: float = 0.0
    phase_imbalance_rad: float = 0.0
    leak_linear_exact: float = 0.0
    leak_db_exact: float | None = None
    leak_linear_approx: float = 0.0
    leak_db_approx: float | None = None
    image_rejection_db: float | None = None
    ripple_r1: float = 1.0
    ripple_r1_db: float | None = None
    ripple_r2: float = 1.0
    ripple_r2_db: float | None = None
    ripple_r3: float = 1.0
    ripple_r3_db: float | None = None


_BALANCED_ASSUMPTIONS = (
    "Balanced TWPA (Klimovich et al. 2026, preprint, §2.3; Longden et "
    "al. 2024): two nominally identical TWPAs in parallel between two "
    "hybrids. Signal enters the Sigma port (arms in phase), pump the "
    "Delta port (arms in anti-phase); for DC-3WM the idler phase "
    "delta_i = delta_p - delta_s (+ const), so the idler is also in "
    "anti-phase and recombines at the Delta output, while the signal "
    "recombines at the Sigma output. Ideal hybrids and identical arms "
    "give balanced gain equal to single-arm gain (the two 3 dB splits "
    "are recovered by coherent recombination).",
    "Leakage (Klimovich eq. (25)): with arm amplitude ratio r = 1 + "
    "eta and phase error epsilon, P_leak/P_desired = "
    "|1 - r*exp(i*epsilon)|^2 / |1 + r*exp(i*epsilon)|^2 ~= "
    "(eta^2 + epsilon^2)/4 for |eta|, |epsilon| << 1. The image "
    "rejection in dB is that leakage ratio in dB (negative). At the "
    "degenerate point omega_s = omega_i = omega_p/2 signal and idler "
    "are the same mode and cannot be separated: rejection is 0 dB "
    "there by principle, not by fabrication.",
    "Ripple suppression (Klimovich eq. (33)): the nth round-trip "
    "reflection is suppressed by R_n = |cos((2n+1)*delta/2)/"
    "cos(delta/2)| relative to a single TWPA, where delta is the arm "
    "phase imbalance. A small imbalance therefore helps ripple "
    "suppression while hurting image rejection — the trade-off stated "
    "in the paper.",
    "Measured rejection is capped by the hybrid itself: Klimovich et "
    "al. report a back-to-back hybrid baseline of -20 dB, so a "
    "leakage prediction below -20 dB does not mean the built device "
    "reaches it.",
)
_BALANCED_REFERENCES = (
    "theory-foundation/18-jtwpa-kerr-reversal-balanced.md",
    "Klimovich et al., arXiv:2610.23810 (2026) [preprint]",
    "Longden et al., Phys. Scr. 99, 065046 (2024)",
)


def balanced_twpa(
    *,
    eta: float | None = None,
    amplitude_imbalance_db: float | None = None,
    phase_imbalance_deg: float,
) -> BalancedTwpaResult:
    """Balanced-TWPA leakage and ripple suppression vs arm imbalance.

    Give exactly one of ``eta`` (arm amplitude ratio ``r = 1 + eta``)
    and ``amplitude_imbalance_db`` (``20*log10(r)``). ``phase_imbalance_deg``
    is the arm phase error ``epsilon`` in degrees (also the ``delta`` of
    the ripple formula).
    """
    if (eta is None) == (amplitude_imbalance_db is None):
        raise ValueError(
            "give exactly one of eta and amplitude_imbalance_db"
        )
    _finite("phase_imbalance_deg", phase_imbalance_deg)
    if eta is not None:
        _finite("eta", eta)
        if eta <= -1.0:
            raise ValueError(f"eta must be > -1, got {eta!r}")
        ratio = 1.0 + eta
        eta_value = eta
    else:
        assert amplitude_imbalance_db is not None
        _finite("amplitude_imbalance_db", amplitude_imbalance_db)
        ratio = 10.0 ** (amplitude_imbalance_db / 20.0)
        eta_value = ratio - 1.0
    epsilon = math.radians(phase_imbalance_deg)
    phasor = complex(math.cos(epsilon), math.sin(epsilon))
    leak_exact = abs(1.0 - ratio * phasor) ** 2 / abs(1.0 + ratio * phasor) ** 2
    leak_approx = (eta_value**2 + epsilon**2) / 4.0

    def ripple_factor(n: int) -> float:
        return abs(
            math.cos((2 * n + 1) * epsilon / 2.0) / math.cos(epsilon / 2.0)
        )

    warnings: list[str] = []
    if abs(epsilon) > math.radians(35.0) or abs(eta_value) > 0.2:
        warnings.append(
            "imbalance outside the small-error regime (|epsilon| > 35 deg "
            "or |eta| > 0.2): the (eta^2+epsilon^2)/4 approximation is "
            "unreliable; use the exact leakage ratio."
        )
    if leak_exact > 0.0 and 10.0 * math.log10(leak_exact) < -20.0:
        warnings.append(
            "predicted leakage is below -20 dB, the back-to-back hybrid "
            "baseline reported by Klimovich et al.: the hybrid, not the "
            "arms, then limits the measured rejection."
        )
    r1, r2, r3 = ripple_factor(1), ripple_factor(2), ripple_factor(3)

    def _db(linear: float) -> float | None:
        # A zero linear leakage/ripple is -inf dB; report it as withheld
        # (None) instead of emitting non-JSON -Infinity.
        return 10.0 * math.log10(linear) if linear > 0.0 else None

    return BalancedTwpaResult(
        valid=True,
        assumptions=_BALANCED_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_BALANCED_REFERENCES,
        amplitude_ratio=ratio,
        eta=eta_value,
        amplitude_imbalance_db=20.0 * math.log10(ratio),
        phase_imbalance_deg=phase_imbalance_deg,
        phase_imbalance_rad=epsilon,
        leak_linear_exact=leak_exact,
        leak_db_exact=_db(leak_exact),
        leak_linear_approx=leak_approx,
        leak_db_approx=_db(leak_approx),
        image_rejection_db=_db(leak_exact),
        ripple_r1=r1,
        ripple_r1_db=20.0 * math.log10(r1) if r1 > 0.0 else None,
        ripple_r2=r2,
        ripple_r2_db=20.0 * math.log10(r2) if r2 > 0.0 else None,
        ripple_r3=r3,
        ripple_r3_db=20.0 * math.log10(r3) if r3 > 0.0 else None,
    )


# --- end TWPA section 9C ---

# --------------------------------------------------------------------------
# 9. Series-inductance shift of a resonator (ch. 20 §3.2, §7 S2)
# --------------------------------------------------------------------------


#: First-order lumped-series-inductance regime (ch. 20 §3.2): L_s / L_tot
#: must stay below this; above it the shift must be re-solved in a
#: transmission-line / EM model, not extrapolated.
SERIES_SHIFT_RATIO_MAX = 0.1


@dataclass(frozen=True)
class SeriesInductanceShiftResult(TheoryResult):
    _calculator: ClassVar[str] = "series-inductance-shift"
    l_series_h: float = 0.0
    l_total_h: float = 0.0
    ratio: float = 0.0
    fractional_frequency_shift: float | None = None
    fractional_impedance_shift: float | None = None
    f0_hz: float | None = None
    f0_shifted_hz: float | None = None
    f0_shift_hz: float | None = None
    z0_ohm: float | None = None
    z0_shifted_ohm: float | None = None


_SERIES_SHIFT_ASSUMPTIONS = (
    "A lumped series inductance L_s on a resonant mode's current path "
    "shifts the mode by its energy fraction: df0/f0 ~= -(1/2) L_s/L_tot "
    "and dZ0/Z0 ~= +(1/2) L_s/L_tot (theory ch. 20 §3.2; same energy-"
    "fraction structure as the kinetic-inductance alpha_k correction, "
    "ch. 16 §8). L_tot is the mode's total equivalent inductance.",
    "First-order only, valid for L_s/L_tot < 0.1 (second-order error "
    "~(L_s/L_tot)^2). Above that the result is withheld and the "
    "inductance must go into a transmission-line / EM model.",
    "The shift applies to the mode whose current path carries L_s: a "
    "stub or lead that is not on the mode's current path does not shift "
    "it. CPW line length itself is part of the resonator, not parasitic.",
)
_SERIES_SHIFT_REFERENCES = (
    "theory-foundation/20-parasitic-inductance.md",
    "theory-foundation/16-cpw-low-temperature.md",
)


def series_inductance_shift(
    *,
    l_series_h: float,
    l_total_h: float,
    f0_hz: float | None = None,
    z0_ohm: float | None = None,
) -> SeriesInductanceShiftResult:
    """Lumped series inductance: resonator ``df0/f0`` and ``dZ0/Z0``.

    Anchor (ch. 20 §3.2): a 6 GHz lambda/4 resonator with ``L_tot`` =
    2.085 nH shifts by -2.40% (-144 MHz) for ``L_s`` = 100 pH and by
    -0.24% (-14 MHz) for 10 pH. ``L_s / L_tot >= 0.1`` returns
    ``valid=False`` with the shifted values withheld.
    """
    _positive("l_series_h", l_series_h)
    _positive("l_total_h", l_total_h)
    if f0_hz is not None:
        _positive("f0_hz", f0_hz)
    if z0_ohm is not None:
        _positive("z0_ohm", z0_ohm)
    ratio = l_series_h / l_total_h
    warnings: list[str] = []
    if ratio >= SERIES_SHIFT_RATIO_MAX:
        warnings.append(
            f"L_s/L_tot = {ratio:.3g} >= {SERIES_SHIFT_RATIO_MAX}: outside "
            "the first-order regime (error ~(L_s/L_tot)^2); the shift is "
            "withheld — put L_s into a transmission-line / EM model and "
            "re-solve instead of extrapolating."
        )
        return SeriesInductanceShiftResult(
            valid=False,
            assumptions=_SERIES_SHIFT_ASSUMPTIONS,
            warnings=tuple(warnings),
            references=_SERIES_SHIFT_REFERENCES,
            l_series_h=l_series_h,
            l_total_h=l_total_h,
            ratio=ratio,
            f0_hz=f0_hz,
            z0_ohm=z0_ohm,
        )
    frac_f = -0.5 * ratio
    frac_z = 0.5 * ratio
    return SeriesInductanceShiftResult(
        valid=True,
        assumptions=_SERIES_SHIFT_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_SERIES_SHIFT_REFERENCES,
        l_series_h=l_series_h,
        l_total_h=l_total_h,
        ratio=ratio,
        fractional_frequency_shift=frac_f,
        fractional_impedance_shift=frac_z,
        f0_hz=f0_hz,
        f0_shifted_hz=(f0_hz * (1.0 + frac_f) if f0_hz is not None else None),
        f0_shift_hz=(f0_hz * frac_f if f0_hz is not None else None),
        z0_ohm=z0_ohm,
        z0_shifted_ohm=(z0_ohm * (1.0 + frac_z) if z0_ohm is not None else None),
    )


# --------------------------------------------------------------------------
# 10. Resonator parasitic-inductance budget (ch. 20 §7 S2)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ResonatorParasiticBudgetResult(TheoryResult):
    _calculator: ClassVar[str] = "resonator-parasitic-budget"
    f_geometric_hz: float = 0.0
    l_geometric_h: float = 0.0
    l_kinetic_h: float = 0.0
    l_parasitic_distributed_h: float = 0.0
    l_series_lumped_h: float = 0.0
    l_total_h: float = 0.0
    geometric_fraction: float = 0.0
    kinetic_fraction: float = 0.0
    parasitic_distributed_fraction: float = 0.0
    series_lumped_fraction: float = 0.0
    f0_corrected_hz: float | None = None
    fractional_frequency_shift: float | None = None
    fractional_shift_kinetic: float | None = None
    fractional_shift_parasitic_distributed: float | None = None
    fractional_shift_series_lumped: float | None = None
    z0_geometric_ohm: float | None = None
    z0_corrected_ohm: float | None = None


_RESONATOR_BUDGET_ASSUMPTIONS = (
    "Resonator inductance budget L_tot = L_geo + L_k + L_par' + L_s, "
    "with the terms kept separate (theory ch. 20 §7 S2): geometric "
    "(CPW L_g' x length), kinetic (ch. 16 alpha_k; use kinetic_inductance "
    "for L_k), distributed parasitic (stubs / leads on the mode path, "
    "L_par'), and lumped series (bond / lead sections, L_s). The terms "
    "are never merged into a single fudge factor.",
    "At fixed C', f0 scales as 1/sqrt(L_tot) and Z0 as sqrt(L_tot): "
    "f0_corr = f_geo*sqrt(L_geo/L_tot), Z0_corr = Z0_geo*sqrt(L_tot/L_geo). "
    "The per-term fractional shifts are first-order (-(1/2) L_term/L_tot) "
    "and sum to the total shift to first order.",
    "The lumped term is first-order only for L_s/L_tot < 0.1; above that "
    "the corrected values are withheld (same gate as "
    "series_inductance_shift). Distributed terms are part of L' and are "
    "not separately gated.",
)
_RESONATOR_BUDGET_REFERENCES = (
    "theory-foundation/20-parasitic-inductance.md",
    "theory-foundation/16-cpw-low-temperature.md",
    "theory-foundation/01-cpw-transmission-line.md",
)


def resonator_parasitic_budget(
    *,
    f_geometric_hz: float,
    l_geometric_h: float,
    l_kinetic_h: float = 0.0,
    l_parasitic_distributed_h: float = 0.0,
    l_series_lumped_h: float = 0.0,
    z0_geometric_ohm: float | None = None,
) -> ResonatorParasiticBudgetResult:
    """Resonator ``f0``/``Z0`` with geometric, kinetic, and parasitic terms.

    ``f_geometric_hz`` is the frequency designed with geometric inductance
    only; the corrected frequency accounts for all four budget terms.
    Anchor (ch. 20 §3.2): 6 GHz, ``L_geo`` = 2.085 nH, plus Al kinetic
    0.054 nH, a 100 um stub (0.042 nH), and 100 pH lumped series gives
    ``L_tot`` = 2.282 nH and ``f0`` = 5.736 GHz (-4.4%).
    """
    _positive("f_geometric_hz", f_geometric_hz)
    _positive("l_geometric_h", l_geometric_h)
    _nonnegative("l_kinetic_h", l_kinetic_h)
    _nonnegative("l_parasitic_distributed_h", l_parasitic_distributed_h)
    _nonnegative("l_series_lumped_h", l_series_lumped_h)
    if z0_geometric_ohm is not None:
        _positive("z0_geometric_ohm", z0_geometric_ohm)
    l_total = (
        l_geometric_h
        + l_kinetic_h
        + l_parasitic_distributed_h
        + l_series_lumped_h
    )
    lumped_ratio = l_series_lumped_h / l_total
    warnings: list[str] = []
    if lumped_ratio >= SERIES_SHIFT_RATIO_MAX:
        warnings.append(
            f"lumped L_s/L_tot = {lumped_ratio:.3g} >= "
            f"{SERIES_SHIFT_RATIO_MAX}: the lumped term is outside the "
            "first-order regime; corrected f0/Z0 are withheld — re-solve "
            "with L_s in a transmission-line / EM model."
        )
        return ResonatorParasiticBudgetResult(
            valid=False,
            assumptions=_RESONATOR_BUDGET_ASSUMPTIONS,
            warnings=tuple(warnings),
            references=_RESONATOR_BUDGET_REFERENCES,
            f_geometric_hz=f_geometric_hz,
            l_geometric_h=l_geometric_h,
            l_kinetic_h=l_kinetic_h,
            l_parasitic_distributed_h=l_parasitic_distributed_h,
            l_series_lumped_h=l_series_lumped_h,
            l_total_h=l_total,
            geometric_fraction=l_geometric_h / l_total,
            kinetic_fraction=l_kinetic_h / l_total,
            parasitic_distributed_fraction=l_parasitic_distributed_h / l_total,
            series_lumped_fraction=lumped_ratio,
            z0_geometric_ohm=z0_geometric_ohm,
        )
    scale = math.sqrt(l_geometric_h / l_total)
    return ResonatorParasiticBudgetResult(
        valid=True,
        assumptions=_RESONATOR_BUDGET_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_RESONATOR_BUDGET_REFERENCES,
        f_geometric_hz=f_geometric_hz,
        l_geometric_h=l_geometric_h,
        l_kinetic_h=l_kinetic_h,
        l_parasitic_distributed_h=l_parasitic_distributed_h,
        l_series_lumped_h=l_series_lumped_h,
        l_total_h=l_total,
        geometric_fraction=l_geometric_h / l_total,
        kinetic_fraction=l_kinetic_h / l_total,
        parasitic_distributed_fraction=l_parasitic_distributed_h / l_total,
        series_lumped_fraction=lumped_ratio,
        f0_corrected_hz=f_geometric_hz * scale,
        fractional_frequency_shift=scale - 1.0,
        fractional_shift_kinetic=-0.5 * l_kinetic_h / l_total,
        fractional_shift_parasitic_distributed=(
            -0.5 * l_parasitic_distributed_h / l_total
        ),
        fractional_shift_series_lumped=-0.5 * lumped_ratio,
        z0_geometric_ohm=z0_geometric_ohm,
        z0_corrected_ohm=(
            z0_geometric_ohm / scale if z0_geometric_ohm is not None else None
        ),
    )


# --------------------------------------------------------------------------
# 11. Mutual inductance bound and flux crosstalk (ch. 20 §4, §7 S3)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class MutualInductanceBoundResult(TheoryResult):
    _calculator: ClassVar[str] = "mutual-inductance-bound"
    length_m: float = 0.0
    spacing_m: float = 0.0
    length_over_spacing: float = 0.0
    # None when withheld: the formula's bracket ln(2l/d) - 1 is <= 0
    # outside its domain (l/d <= e/2), where it would give a
    # non-positive "upper bound".
    mutual_inductance_h: float | None = None
    mutual_inductance_ph: float | None = None


_MUTUAL_BOUND_ASSUMPTIONS = (
    "Parallel-wire formula M ~= (mu0*l/(2*pi)) * [ln(2*l/d) - 1] for two "
    "wires of length l and spacing d, l >> d (theory ch. 20 §4). This is "
    "an UNSHIELDED UPPER BOUND, not a design value: a CPW ground plane "
    "strongly shields flux, so the real M is far smaller. It only shows "
    "the scaling (M ~ l, and doubling d reduces M by less than half — "
    "logarithmic). Design values must come from an EM extraction of the "
    "M matrix.",
)
_MUTUAL_BOUND_REFERENCES = (
    "theory-foundation/20-parasitic-inductance.md",
)


def mutual_inductance_bound(
    *, length_m: float, spacing_m: float
) -> MutualInductanceBoundResult:
    """Unshielded upper bound on the mutual inductance of parallel wires.

    Anchors (ch. 20 §4, l = 1 mm): d = 50 um -> 538 pH, d = 100 um ->
    399 pH, d = 200 um -> 261 pH, d = 500 um -> 77 pH. The result is a
    bound for order-of-magnitude checks only — never a design value.
    ``l/d <= e/2`` returns ``valid=False`` with the bound withheld: the
    formula's bracket ``ln(2l/d) - 1`` is non-positive there, so it
    would report a negative "upper bound".
    """
    _positive("length_m", length_m)
    _positive("spacing_m", spacing_m)
    if length_m <= spacing_m:
        raise ValueError(
            f"length_m ({length_m:g}) must exceed spacing_m ({spacing_m:g}); "
            "the parallel-wire formula needs l >> d"
        )
    warnings: list[str] = [
        "UNSHIELDED UPPER BOUND, not a design value: CPW ground planes "
        "shield flux strongly, so the real M is far below this. Use an "
        "EM-extracted M matrix for any design or crosstalk calculation.",
    ]
    ratio = length_m / spacing_m
    if ratio < 10.0:
        warnings.append(
            f"l/d = {ratio:.3g} < 10: the l >> d assumption behind the "
            "parallel-wire formula is weak; treat the bound as rough."
        )
    bracket = math.log(2.0 * length_m / spacing_m) - 1.0
    if bracket <= 0.0:
        # l/d <= e/2: the formula gives a non-positive "upper bound"
        # (e.g. l = 1 mm, d = 900 um -> about -40 pH), which is not a
        # usable bound. Withhold it instead of reporting valid=True
        # (Codex, PR #119); use a finite-length expression or an EM
        # extraction for such spacings.
        warnings.append(
            f"l/d = {ratio:.3g} <= e/2: ln(2l/d) - 1 <= 0, so the "
            "parallel-wire formula gives a non-positive 'upper bound' "
            "outside its domain; the bound is withheld."
        )
        return MutualInductanceBoundResult(
            valid=False,
            assumptions=_MUTUAL_BOUND_ASSUMPTIONS,
            warnings=tuple(warnings),
            references=_MUTUAL_BOUND_REFERENCES,
            length_m=length_m,
            spacing_m=spacing_m,
            length_over_spacing=ratio,
            mutual_inductance_h=None,
            mutual_inductance_ph=None,
        )
    mutual = (
        VACUUM_PERMEABILITY_H_PER_M
        * length_m
        / (2.0 * math.pi)
        * bracket
    )
    return MutualInductanceBoundResult(
        valid=True,
        assumptions=_MUTUAL_BOUND_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_MUTUAL_BOUND_REFERENCES,
        length_m=length_m,
        spacing_m=spacing_m,
        length_over_spacing=ratio,
        mutual_inductance_h=mutual,
        mutual_inductance_ph=mutual * 1e12,
    )


@dataclass(frozen=True)
class FluxCrosstalkResult(TheoryResult):
    _calculator: ClassVar[str] = "flux-crosstalk"
    mutual_matrix_h: tuple[tuple[float, ...], ...] = ()
    currents_a: tuple[float, ...] = ()
    offset_flux_wb: tuple[float, ...] = ()
    flux_ext_wb: tuple[float, ...] = ()
    flux_ext_phi0: tuple[float, ...] = ()
    crosstalk_ratio: tuple[tuple[float, ...], ...] = ()


_FLUX_CROSSTALK_ASSUMPTIONS = (
    "External flux Phi_ext = M i + Phi_os (theory ch. 20 §4): M is the "
    "mutual-inductance matrix from an EM extraction (self inductances on "
    "the diagonal, crosstalk off-diagonal), i the bias-current vector, "
    "Phi_os the stray offset flux. Crosstalk ratio M_ij/M_jj is the flux "
    "induced on loop i per unit flux on loop j.",
    "M must come from an EM extraction. The parallel-wire bound "
    "(mutual_inductance_bound) is an unshielded upper bound and must "
    "never be used as an M-matrix entry.",
    "The residual crosstalk after correction-matrix calibration still "
    "enters the frequency-error budget via df/dPhi (ch. 14): recent "
    "multi-qubit chips report uncorrected crosstalk ~56.5 per mille, "
    "corrected to ~0.13 per mille.",
)
_FLUX_CROSSTALK_REFERENCES = (
    "theory-foundation/20-parasitic-inductance.md",
    "theory-foundation/14-aharonov-bohm-flux.md",
)


def flux_crosstalk(
    mutual_matrix_h: Iterable[Iterable[float]],
    currents_a: Iterable[float],
    offset_flux_wb: Iterable[float] | None = None,
) -> FluxCrosstalkResult:
    """``Phi_ext = M i + Phi_os`` for a flux-bias crosstalk matrix.

    ``mutual_matrix_h`` is the (square, symmetric) M matrix in henry,
    ``currents_a`` the bias currents in ampere, ``offset_flux_wb`` the
    stray offset flux in weber (default zero). Returns the external flux
    per loop in weber and in units of ``Phi0``, plus the crosstalk-ratio
    matrix ``M_ij / M_jj`` (diagonal 1).
    """
    matrix = tuple(
        tuple(float(v) for v in row) for row in mutual_matrix_h
    )
    currents = tuple(float(v) for v in currents_a)
    n = len(matrix)
    if n == 0:
        raise ValueError("mutual matrix must be non-empty")
    if any(len(row) != n for row in matrix):
        raise ValueError("mutual matrix must be square")
    if len(currents) != n:
        raise ValueError(
            f"currents vector has length {len(currents)}, expected {n}"
        )
    for i, row in enumerate(matrix):
        for j, value in enumerate(row):
            _finite(f"M[{i}][{j}]", value)
        if row[i] <= 0.0:
            raise ValueError(
                f"self inductance M[{i}][{i}] must be positive, got {row[i]!r}"
            )
    # The matrix entries are checked above; the current and offset
    # vectors need the same treatment, otherwise a NaN/inf calibration
    # input propagates into an apparently valid non-finite flux
    # (Codex, PR #119).
    for i, value in enumerate(currents):
        _finite(f"currents_a[{i}]", value)
    for i in range(n):
        for j in range(n):
            if not math.isclose(matrix[i][j], matrix[j][i], rel_tol=1e-6):
                raise ValueError(
                    "mutual matrix must be symmetric "
                    f"(M[{i}][{j}] = {matrix[i][j]:g} != M[{j}][{i}] = "
                    f"{matrix[j][i]:g})"
                )
    offset = (
        tuple(float(v) for v in offset_flux_wb)
        if offset_flux_wb is not None
        else tuple(0.0 for _ in range(n))
    )
    if len(offset) != n:
        raise ValueError(f"offset flux has length {len(offset)}, expected {n}")
    for i, value in enumerate(offset):
        _finite(f"offset_flux_wb[{i}]", value)
    phi0 = flux_quantum_wb()
    flux = tuple(
        sum(matrix[i][j] * currents[j] for j in range(n)) + offset[i]
        for i in range(n)
    )
    ratios = tuple(
        tuple(matrix[i][j] / matrix[j][j] if i != j else 1.0 for j in range(n))
        for i in range(n)
    )
    warnings: list[str] = []
    worst = max(
        (abs(ratios[i][j]) for i in range(n) for j in range(n) if i != j),
        default=0.0,
    )
    if worst > 0.01:
        warnings.append(
            f"largest off-diagonal crosstalk ratio is {worst:.3g} (> 1%): "
            "a crosstalk-correction matrix is required for flux-bias "
            "calibration; uncorrected, a 1 Phi0 bias on a neighbour "
            f"induces ~{worst:.3g} Phi0 here."
        )
    return FluxCrosstalkResult(
        valid=True,
        assumptions=_FLUX_CROSSTALK_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_FLUX_CROSSTALK_REFERENCES,
        mutual_matrix_h=matrix,
        currents_a=currents,
        offset_flux_wb=offset,
        flux_ext_wb=flux,
        flux_ext_phi0=tuple(f / phi0 for f in flux),
        crosstalk_ratio=ratios,
    )


# --------------------------------------------------------------------------
# 12. Packaging inductance: wirebond and airbridge (ch. 20 §5, §7 S4)
# --------------------------------------------------------------------------


#: Wirebond inductance per unit length (ch. 20 §5.2, [R129]): ~1 nH/mm.
WIREBOND_NH_PER_MM = 1.0
#: Airbridge inductance per unit length (ch. 20 §5.1): ~0.5 pH/um for a
#: ~10 um wide bridge.
AIRBRIDGE_PH_PER_UM = 0.5


@dataclass(frozen=True)
class WirebondInductanceResult(TheoryResult):
    _calculator: ClassVar[str] = "wirebond-inductance"
    length_mm: float = 0.0
    n_parallel: int = 1
    inductance_h: float = 0.0
    inductance_nh: float = 0.0
    f_hz: float | None = None
    impedance_ohm: float | None = None


_WIREBOND_ASSUMPTIONS = (
    "Wirebond inductance ~1 nH/mm per bond (theory ch. 20 §5.2, "
    "including the ground-plane effect); n bonds in parallel divide the "
    "inductance by n (mutual-inductance correction is second order). "
    "Flip-chip bumps (tens of um) drop the inductance by more than an "
    "order of magnitude.",
    "The bond enters the feedline S-parameter / kappa model as a lumped "
    "inductance discontinuity, not the qubit Hamiltonian and not the "
    "resonator L_tot. At 6 GHz a 1 mm bond has omega*L ~= 38 ohm — "
    "comparable to a 50 ohm system, so a single 1 mm bond is not a short.",
)
_WIREBOND_REFERENCES = (
    "theory-foundation/20-parasitic-inductance.md",
)


def wirebond_inductance(
    *,
    length_mm: float,
    n_parallel: int = 1,
    f_hz: float | None = None,
    near_flux_tunable: bool = False,
) -> WirebondInductanceResult:
    """Wirebond lumped inductance and its impedance at ``f_hz``.

    ``length_mm`` is the bond length in mm (default 1 nH/mm per bond).
    ``near_flux_tunable`` flags the parasitic RF-SQUID risk (ch. 20
    §5.2): a poor Al bond / native-oxide contact can form a parasitic
    Josephson junction whose loop with the bond inductance couples
    strongly to a nearby flux-tunable transmon.
    """
    _positive("length_mm", length_mm)
    if n_parallel < 1:
        raise ValueError(f"n_parallel must be >= 1, got {n_parallel!r}")
    if f_hz is not None:
        _positive("f_hz", f_hz)
    inductance_nh = WIREBOND_NH_PER_MM * length_mm / n_parallel
    impedance = (
        2.0 * math.pi * f_hz * inductance_nh * 1e-9 if f_hz is not None else None
    )
    warnings: list[str] = []
    if impedance is not None and impedance > 10.0:
        warnings.append(
            f"omega*L = {impedance:.3g} ohm at {f_hz:.3g} Hz (> 10 ohm): "
            "this bond is a lumped discontinuity in the feedline, not a "
            "short — it reflects and shifts the line; shorten it or add "
            "parallel bonds."
        )
    if near_flux_tunable:
        warnings.append(
            "Bond near a flux-tunable device: a poor Al bond / native-"
            "oxide contact can form a parasitic Josephson junction, and "
            "its loop with the bond inductance makes a parasitic RF-SQUID "
            "that can destroy qubit function (Berlitz et al. 2025). "
            "Prefer a lithographic airbridge, and put bond loop area and "
            "contact quality on the process check list. If a flux sweep "
            "shows periodic anomalous frequency shifts, flag it as a "
            "process/packaging problem — do not fit it away with circuit "
            "parameters (ch. 20 §7 S4)."
        )
    return WirebondInductanceResult(
        valid=True,
        assumptions=_WIREBOND_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_WIREBOND_REFERENCES,
        length_mm=length_mm,
        n_parallel=n_parallel,
        inductance_h=inductance_nh * 1e-9,
        inductance_nh=inductance_nh,
        f_hz=f_hz,
        impedance_ohm=impedance,
    )


@dataclass(frozen=True)
class AirbridgeInductanceResult(TheoryResult):
    _calculator: ClassVar[str] = "airbridge-inductance"
    length_um: float = 0.0
    width_um: float = 0.0
    inductance_h: float = 0.0
    inductance_ph: float = 0.0
    f_hz: float | None = None
    impedance_ohm: float | None = None


_AIRBRIDGE_ASSUMPTIONS = (
    "Airbridge inductance ~0.5 pH/um of length for a ~10 um wide bridge "
    "(theory ch. 20 §5.1: a 120 um bridge is ~60 pH, omega*L ~ 2.3 ohm "
    "at 6 GHz, far below the slotline-mode impedance, so it is an "
    "effective short — but not a zero-inductance one. Longer/narrower "
    "bridges short less well and add parasitic capacitance and interfaces.",
    "The bridge inductance enters the slotline-mode check, not the qubit "
    "Hamiltonian. Omitting airbridge crossovers in simulation overestimates "
    "g (SQuADDS): the crossover adds resonator capacitance and reduces "
    "the coupling capacitance.",
)
_AIRBRIDGE_REFERENCES = (
    "theory-foundation/20-parasitic-inductance.md",
)


def airbridge_inductance(
    *,
    length_um: float,
    width_um: float = 10.0,
    f_hz: float | None = None,
) -> AirbridgeInductanceResult:
    """Airbridge inductance (~0.5 pH/um) and its impedance at ``f_hz``.

    The 0.5 pH/um estimate assumes a ~10 um wide bridge; a narrower
    bridge has higher inductance per um — the width is an input, and a
    width far from 10 um is warned.
    """
    _positive("length_um", length_um)
    _positive("width_um", width_um)
    if f_hz is not None:
        _positive("f_hz", f_hz)
    inductance_ph = AIRBRIDGE_PH_PER_UM * length_um
    impedance = (
        2.0 * math.pi * f_hz * inductance_ph * 1e-12 if f_hz is not None else None
    )
    warnings: list[str] = []
    if not 5.0 <= width_um <= 20.0:
        warnings.append(
            f"width {width_um:g} um is far from the ~10 um the 0.5 pH/um "
            "estimate assumes; the inductance is a rough order of "
            "magnitude only — extract it (magnetostatic) for this width."
        )
    if impedance is not None and impedance > 5.0:
        warnings.append(
            f"omega*L = {impedance:.3g} ohm at {f_hz:.3g} Hz: this bridge "
            "is no longer a good short for the slotline mode — shorten "
            "or widen it, or add more bridges."
        )
    return AirbridgeInductanceResult(
        valid=True,
        assumptions=_AIRBRIDGE_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_AIRBRIDGE_REFERENCES,
        length_um=length_um,
        width_um=width_um,
        inductance_h=inductance_ph * 1e-12,
        inductance_ph=inductance_ph,
        f_hz=f_hz,
        impedance_ohm=impedance,
    )


# --------------------------------------------------------------------------
# 13. Multi-channel loss budget with ranges and uncertainty propagation
# (theory ch. 21). Extends the TLS budget of section 7: every channel is
# a RANGE with provenance and a measurement status, non-TLS channels
# (quasiparticle, junction, package/radiation, vortex) enter as 1/Q
# ranges, and the total Q / T1 is reported as an interval plus a seeded
# Monte Carlo distribution -- never as a single predicted number.
# --------------------------------------------------------------------------


#: Statuses a loss channel can carry. ``measured`` means the range comes
#: from a measurement on a comparable device/process; ``assumed`` means
#: it is a literature range or an engineering assumption; ``unmeasured``
#: means no bound exists yet for this device/process -- the range is a
#: placeholder that must be replaced by a measurement.
LOSS_CHANNEL_STATUSES = ("measured", "assumed", "unmeasured")

#: Default Monte Carlo draws and seed. The seed is part of the result so
#: a budget is reproducible bit-for-bit from its inputs.
LOSS_BUDGET_DEFAULT_SAMPLES = 20_000
LOSS_BUDGET_DEFAULT_SEED = 20_261_207


@dataclass(frozen=True)
class LossChannel:
    """One loss channel of a multi-channel budget, given as a range.

    ``kind`` is ``"tls"`` (participation x loss tangent, both ranges) or
    ``"rate"`` (a 1/Q range directly, for quasiparticle, junction,
    package/radiation, vortex and any other non-dielectric channel).
    A ``high`` bound of ``math.inf`` means the loss is unbounded above:
    the budget then has no Q floor and is reported invalid (see
    :func:`loss_budget`). ``provenance`` names where the range came from
    (paper, measurement run, or assumption); ``measurement`` names the
    lab measurement that would pin the channel down.
    """

    name: str
    kind: str = "tls"
    p_low: float | None = None
    p_nominal: float | None = None
    p_high: float | None = None
    tan_delta_low: float | None = None
    tan_delta_nominal: float | None = None
    tan_delta_high: float | None = None
    inv_q_low: float | None = None
    inv_q_nominal: float | None = None
    inv_q_high: float | None = None
    provenance: str = ""
    status: str = "assumed"
    measurement: str = ""


@dataclass(frozen=True)
class LossBudgetChannelResult:
    name: str
    kind: str
    status: str
    provenance: str
    measurement: str
    p_low: float | None = None
    p_nominal: float | None = None
    p_high: float | None = None
    tan_delta_low: float | None = None
    tan_delta_nominal: float | None = None
    tan_delta_high: float | None = None
    inv_q_low: float = 0.0
    inv_q_nominal: float = 0.0
    inv_q_high: float | None = None
    bounded: bool = True
    share_nominal: float = 0.0
    share_median: float | None = None


@dataclass(frozen=True)
class LossBudgetResult(TheoryResult):
    _calculator: ClassVar[str] = "loss-budget"
    f_hz: float | None = None
    channels: tuple[LossBudgetChannelResult, ...] = ()
    inv_q_nominal: float = 0.0
    inv_q_min: float = 0.0
    inv_q_max: float | None = None
    q_nominal: float | None = None
    q_min: float | None = None
    q_max: float | None = None
    q_mc_median: float | None = None
    q_mc_p16: float | None = None
    q_mc_p84: float | None = None
    t1_nominal_s: float | None = None
    t1_min_s: float | None = None
    t1_max_s: float | None = None
    t1_mc_median_s: float | None = None
    t1_mc_p16_s: float | None = None
    t1_mc_p84_s: float | None = None
    dominant_channel: str | None = None
    dominant_channel_mc: str | None = None
    unmeasured_channels: tuple[str, ...] = ()
    assumed_channels: tuple[str, ...] = ()
    unmeasurable_without_lab: tuple[str, ...] = ()
    n_samples: int = 0
    seed: int = 0
    mc_method: str = ""


_LOSS_BUDGET_ASSUMPTIONS = (
    "Multi-channel budget 1/Q = sum_i 1/Q_i. TLS channels contribute "
    "p_i * tan_delta_i with participation p_i and loss tangent "
    "tan_delta_i; non-TLS channels (quasiparticle, junction, "
    "package/radiation, vortex) contribute a 1/Q range directly. "
    "Channels are weakly coupled and add linearly; correlated losses "
    "(e.g. a shared surface treatment moving several tan_delta_i "
    "together, or a cosmic-ray event hitting quasiparticle and "
    "radiation channels at once) break the additivity and are not "
    "modelled here.",
    "Every channel is a RANGE [low, nominal, high] with provenance and "
    "a status (measured / assumed / unmeasured). A range is a statement "
    "about what is known, not a measurement: an 'assumed' or "
    "'unmeasured' channel is reported as a range and flagged, never "
    "collapsed to a single number. A high bound of infinity means the "
    "loss is unbounded above: the budget then has no Q floor, the "
    "Monte Carlo distribution is withheld, and the result is invalid "
    "until that channel is measured or an assumed bound is stated.",
    "Interval propagation is worst-case: inv_q_min sums every low, "
    "inv_q_max sums every high. The Monte Carlo samples each channel "
    "independently (log-uniform on [low, high] when low > 0, uniform "
    "when low == 0) with the stated seed, and reports the median and "
    "16th/84th percentiles of Q and T1. Independence is optimistic "
    "when channels share a cause; the interval is the conservative "
    "bound and the Monte Carlo percentiles are the central estimate "
    "under independence.",
    "T1 = Q/(2*pi*f) assumes the budget is the only energy-decay "
    "channel at frequency f; it is a conditional budget, never a "
    "first-principles prediction of a device T1. Material and tan_delta "
    "parameters are literature ranges, not constants.",
)
_LOSS_BUDGET_REFERENCES = (
    "theory-foundation/21-multi-channel-loss-budget.md",
    "theory-foundation/09-fluxonium-loss-budget.md",
    "theory-foundation/17-materials-effects.md",
    "Martinis et al., Phys. Rev. Lett. 95, 210503 (2005)",
    "Wenner et al., Appl. Phys. Lett. 99, 113513 (2011)",
    "McRae et al., Rev. Sci. Instrum. 91, 091101 (2020)",
    "Muller et al., Rep. Prog. Phys. 82, 124501 (2019)",
    "Burnett et al., npj Quantum Inf. 5, 54 (2019)",
    "JCGM 100:2008 (GUM), Evaluation of measurement data -- Guide to "
    "the expression of uncertainty in measurement",
)


def _coerce_loss_channel(
    channel: LossChannel | Mapping[str, Any],
) -> LossChannel:
    if isinstance(channel, LossChannel):
        return channel
    return LossChannel(
        name=str(channel["name"]),
        kind=str(channel.get("kind", "tls")),
        p_low=(
            float(channel["p_low"])
            if channel.get("p_low") is not None
            else None
        ),
        p_nominal=(
            float(channel["p_nominal"])
            if channel.get("p_nominal") is not None
            else None
        ),
        p_high=(
            float(channel["p_high"])
            if channel.get("p_high") is not None
            else None
        ),
        tan_delta_low=(
            float(channel["tan_delta_low"])
            if channel.get("tan_delta_low") is not None
            else None
        ),
        tan_delta_nominal=(
            float(channel["tan_delta_nominal"])
            if channel.get("tan_delta_nominal") is not None
            else None
        ),
        tan_delta_high=(
            float(channel["tan_delta_high"])
            if channel.get("tan_delta_high") is not None
            else None
        ),
        inv_q_low=(
            float(channel["inv_q_low"])
            if channel.get("inv_q_low") is not None
            else None
        ),
        inv_q_nominal=(
            float(channel["inv_q_nominal"])
            if channel.get("inv_q_nominal") is not None
            else None
        ),
        inv_q_high=(
            float(channel["inv_q_high"])
            if channel.get("inv_q_high") is not None
            else None
        ),
        provenance=str(channel.get("provenance", "") or ""),
        status=str(channel.get("status", "assumed")),
        measurement=str(channel.get("measurement", "") or ""),
    )


def _loss_range_triple(
    channel: LossChannel,
) -> tuple[float, float, float | None]:
    """Validate one channel and return its (low, nominal, high) 1/Q."""
    if channel.kind == "tls":
        if channel.inv_q_low is not None or channel.inv_q_nominal is not None \
                or channel.inv_q_high is not None:
            raise ValueError(
                f"TLS channel {channel.name!r} must not carry inv_q_* "
                "bounds; give participation and tan_delta ranges."
            )
        parts = (
            ("p_low", channel.p_low),
            ("p_nominal", channel.p_nominal),
            ("p_high", channel.p_high),
            ("tan_delta_low", channel.tan_delta_low),
            ("tan_delta_nominal", channel.tan_delta_nominal),
            ("tan_delta_high", channel.tan_delta_high),
        )
        for label, value in parts:
            if value is None:
                raise ValueError(
                    f"TLS channel {channel.name!r} is missing {label}"
                )
            if label.startswith("p_"):
                _nonnegative(label, value)
                if value > 1.0:
                    raise ValueError(
                        f"participation {label} for {channel.name!r} must "
                        f"be in [0, 1], got {value!r}"
                    )
            elif math.isinf(value):
                raise ValueError(
                    f"tan_delta {label} for {channel.name!r} must be "
                    f"finite, got {value!r}"
                )
            else:
                _nonnegative(label, value)
        p_low, p_nom, p_high = (
            channel.p_low,
            channel.p_nominal,
            channel.p_high,
        )
        td_low, td_nom, td_high = (
            channel.tan_delta_low,
            channel.tan_delta_nominal,
            channel.tan_delta_high,
        )
        assert p_low is not None and p_nom is not None and p_high is not None
        assert td_low is not None and td_nom is not None and td_high is not None
        if not (p_low <= p_nom <= p_high):
            raise ValueError(
                f"participation range for {channel.name!r} is not ordered: "
                f"low {p_low!r} <= nominal {p_nom!r} <= high {p_high!r} "
                "is required"
            )
        if not (td_low <= td_nom <= td_high):
            raise ValueError(
                f"tan_delta range for {channel.name!r} is not ordered: "
                f"low {td_low!r} <= nominal {td_nom!r} <= high {td_high!r} "
                "is required"
            )
        return (
            p_low * td_low,
            p_nom * td_nom,
            p_high * td_high,
        )
    if channel.kind == "rate":
        if (
            channel.p_low is not None
            or channel.p_nominal is not None
            or channel.p_high is not None
            or channel.tan_delta_low is not None
            or channel.tan_delta_nominal is not None
            or channel.tan_delta_high is not None
        ):
            raise ValueError(
                f"rate channel {channel.name!r} must not carry "
                "participation or tan_delta bounds; give an inv_q range."
            )
        if (
            channel.inv_q_low is None
            or channel.inv_q_nominal is None
            or channel.inv_q_high is None
        ):
            raise ValueError(
                f"rate channel {channel.name!r} needs inv_q_low, "
                "inv_q_nominal and inv_q_high"
            )
        low, nominal, high = (
            channel.inv_q_low,
            channel.inv_q_nominal,
            channel.inv_q_high,
        )
        _nonnegative("inv_q_low", low)
        _nonnegative("inv_q_nominal", nominal)
        if math.isnan(high):
            raise ValueError(
                f"inv_q_high for {channel.name!r} must not be NaN"
            )
        if high < 0.0:
            raise ValueError(
                f"inv_q_high for {channel.name!r} must be non-negative, "
                f"got {high!r}"
            )
        if not (low <= nominal <= high):
            raise ValueError(
                f"inv_q range for {channel.name!r} is not ordered: low "
                f"{low!r} <= nominal {nominal!r} <= high {high!r} "
                "is required"
            )
        return (low, nominal, high)
    raise ValueError(
        f"channel {channel.name!r} has unknown kind {channel.kind!r}: "
        "expected 'tls' or 'rate'"
    )


def _mc_draw(rng: random.Random, low: float, high: float) -> float:
    """One Monte Carlo draw of a channel loss, log-uniform if possible."""
    if high <= 0.0:
        return 0.0
    if low <= 0.0:
        return rng.uniform(0.0, high)
    return math.exp(rng.uniform(math.log(low), math.log(high)))


def _percentile(sorted_values: list[float], pct: float) -> float:
    """Linear-interpolation percentile of an ascending sorted list."""
    if not sorted_values:
        raise ValueError("percentile of an empty sample")
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    lo = int(math.floor(rank))
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = rank - lo
    return sorted_values[lo] * (1.0 - frac) + sorted_values[hi] * frac


def loss_budget(
    channels: Iterable[LossChannel | Mapping[str, Any]],
    *,
    f_hz: float | None = None,
    n_samples: int = LOSS_BUDGET_DEFAULT_SAMPLES,
    seed: int = LOSS_BUDGET_DEFAULT_SEED,
) -> LossBudgetResult:
    """Multi-channel loss budget with ranges and uncertainty propagation.

    ``channels`` items are :class:`LossChannel` or equivalent mappings.
    The total ``1/Q`` is reported as a worst-case interval (sum of lows
    to sum of highs) and as a seeded Monte Carlo distribution (median
    and 16th/84th percentiles) over independent log-uniform channel
    draws. With ``f_hz`` the corresponding ``T1 = Q/(2*pi*f)`` ranges
    are quoted. The result is a conditional budget, never a prediction
    of a device ``T1``.
    """
    if f_hz is not None:
        _positive("f_hz", f_hz)
    if not isinstance(n_samples, int) or isinstance(n_samples, bool):
        raise ValueError(f"n_samples must be an integer, got {n_samples!r}")
    if n_samples < 100:
        raise ValueError(
            f"n_samples must be >= 100 for stable percentiles, got "
            f"{n_samples!r}"
        )
    if n_samples > 1_000_000:
        raise ValueError(
            f"n_samples must be <= 1000000, got {n_samples!r}"
        )
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError(f"seed must be an integer, got {seed!r}")
    coerced = [_coerce_loss_channel(c) for c in channels]
    if not coerced:
        raise ValueError("at least one loss channel is required")
    names: set[str] = set()
    for channel in coerced:
        if not channel.name.strip():
            raise ValueError("loss channel name must be non-empty")
        if channel.name in names:
            raise ValueError(f"duplicate loss channel name {channel.name!r}")
        names.add(channel.name)
        if channel.status not in LOSS_CHANNEL_STATUSES:
            raise ValueError(
                f"channel {channel.name!r} has unknown status "
                f"{channel.status!r}: expected one of "
                f"{', '.join(LOSS_CHANNEL_STATUSES)}"
            )

    triples = [_loss_range_triple(c) for c in coerced]
    warnings: list[str] = []
    # A high bound of infinity surfaces as math.inf in the triple.
    unbounded = [
        c.name
        for c, (_, _, high) in zip(coerced, triples)
        if high is not None and math.isinf(high)
    ]
    valid = not unbounded
    if unbounded:
        warnings.append(
            "no Q floor: channel(s) "
            + ", ".join(unbounded)
            + " have an unbounded loss above; measure them or state an "
            "assumed upper bound before quoting a Q range."
        )

    p_nominal_sum = sum(
        c.p_nominal
        for c in coerced
        if c.kind == "tls" and c.p_nominal is not None
    )
    if p_nominal_sum > 1.0:
        warnings.append(
            f"nominal TLS participations sum to {p_nominal_sum:.3g} > 1: "
            "disjoint electric-energy participations cannot exceed 1; "
            "check for double counting or overlapping region definitions."
        )
    for channel in coerced:
        if channel.status in ("assumed", "unmeasured") and not channel.provenance:
            warnings.append(
                f"channel {channel.name!r} is {channel.status} but carries "
                "no provenance: state where its range came from."
            )
        if channel.status == "unmeasured" and not channel.measurement:
            warnings.append(
                f"channel {channel.name!r} is unmeasured but names no "
                "measurement that would pin it down."
            )

    inv_q_nominal = sum(nom for _, nom, _ in triples)
    inv_q_min = sum(low for low, _, _ in triples)
    highs = [high for _, _, high in triples]
    inv_q_max: float | None = (
        None if any(h is None or math.isinf(h) for h in highs)
        else sum(highs)  # type: ignore[arg-type]
    )

    def _q(inv: float | None) -> float | None:
        if inv is None or inv <= 0.0:
            return None
        return 1.0 / inv

    q_nominal = _q(inv_q_nominal)
    q_min = _q(inv_q_max)
    q_max = _q(inv_q_min)
    if inv_q_nominal == 0.0:
        warnings.append(
            "nominal 1/Q = 0 for the stated channels: no loss in this "
            "budget, so Q/T1 are not quoted as infinite; the budget is "
            "empty, not lossless."
        )

    channel_results = tuple(
        LossBudgetChannelResult(
            name=c.name,
            kind=c.kind,
            status=c.status,
            provenance=c.provenance,
            measurement=c.measurement,
            p_low=c.p_low,
            p_nominal=c.p_nominal,
            p_high=c.p_high,
            tan_delta_low=c.tan_delta_low,
            tan_delta_nominal=c.tan_delta_nominal,
            tan_delta_high=c.tan_delta_high,
            inv_q_low=low,
            inv_q_nominal=nom,
            inv_q_high=None if (high is None or math.isinf(high)) else high,
            bounded=not (high is None or math.isinf(high)),
            share_nominal=(nom / inv_q_nominal if inv_q_nominal > 0.0 else 0.0),
        )
        for c, (low, nom, high) in zip(coerced, triples)
    )
    dominant = (
        max(channel_results, key=lambda c: c.inv_q_nominal).name
        if inv_q_nominal > 0.0
        else None
    )

    # Monte Carlo: independent log-uniform draws per channel, seeded.
    q_mc_median = q_mc_p16 = q_mc_p84 = None
    dominant_mc: str | None = None
    mc_method = ""
    channel_results_mc: tuple[LossBudgetChannelResult, ...] = channel_results
    if valid:
        rng = random.Random(seed)
        totals: list[float] = []
        per_channel: list[list[float]] = [[] for _ in coerced]
        for _ in range(n_samples):
            # Valid here means every high bound is finite (see above).
            draws = [
                _mc_draw(rng, low, high)  # type: ignore[arg-type]
                for (low, _, high) in triples
            ]
            total = sum(draws)
            totals.append(total)
            for samples, draw in zip(per_channel, draws):
                samples.append(draw)
        q_samples = sorted(
            1.0 / total if total > 0.0 else math.inf for total in totals
        )
        finite_q = [q for q in q_samples if math.isfinite(q)]
        if finite_q:
            q_mc_median = _percentile(finite_q, 50.0)
            q_mc_p16 = _percentile(finite_q, 16.0)
            q_mc_p84 = _percentile(finite_q, 84.0)
        median_shares: list[float] = []
        for samples in per_channel:
            shares = sorted(
                draw / total if total > 0.0 else 0.0
                for draw, total in zip(samples, totals)
            )
            median_shares.append(_percentile(shares, 50.0))
        if median_shares and inv_q_nominal > 0.0:
            dominant_mc = coerced[
                max(range(len(median_shares)), key=lambda i: median_shares[i])
            ].name
        channel_results_mc = tuple(
            replace(c, share_median=share)
            for c, share in zip(channel_results, median_shares)
        )
        mc_method = (
            f"Monte Carlo, n={n_samples}, seed={seed}: independent "
            "log-uniform draws on [low, high] per channel (uniform when "
            "low == 0); Q = 1/sum(1/Q_i); percentiles are linear-"
            "interpolation percentiles of the Q samples."
        )
    else:
        mc_method = (
            "Monte Carlo withheld: at least one channel loss is unbounded "
            "above, so no Q distribution exists until that channel is "
            "bounded."
        )

    def _t1(q: float | None) -> float | None:
        if q is None or f_hz is None:
            return None
        return q / (2.0 * math.pi * f_hz)

    return LossBudgetResult(
        valid=valid,
        assumptions=_LOSS_BUDGET_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_LOSS_BUDGET_REFERENCES,
        f_hz=f_hz,
        channels=channel_results_mc,
        inv_q_nominal=inv_q_nominal,
        inv_q_min=inv_q_min,
        inv_q_max=inv_q_max,
        q_nominal=q_nominal,
        q_min=q_min,
        q_max=q_max,
        q_mc_median=q_mc_median,
        q_mc_p16=q_mc_p16,
        q_mc_p84=q_mc_p84,
        t1_nominal_s=_t1(q_nominal),
        t1_min_s=_t1(q_min),
        t1_max_s=_t1(q_max),
        t1_mc_median_s=_t1(q_mc_median),
        t1_mc_p16_s=_t1(q_mc_p16),
        t1_mc_p84_s=_t1(q_mc_p84),
        dominant_channel=dominant,
        dominant_channel_mc=dominant_mc,
        unmeasured_channels=tuple(
            c.name for c in coerced if c.status == "unmeasured"
        ),
        assumed_channels=tuple(
            c.name for c in coerced if c.status == "assumed"
        ),
        unmeasurable_without_lab=tuple(
            f"{c.name}: {c.measurement}"
            if c.measurement
            else f"{c.name}: no measurement method stated"
            for c in coerced
            if c.status in ("assumed", "unmeasured")
        ),
        n_samples=n_samples if valid else 0,
        seed=seed,
        mc_method=mc_method,
    )



# --------------------------------------------------------------------------
# 11. Readout kappa(omega), static ZZ, tunable-coupler g-tilde, cross-resonance
# --------------------------------------------------------------------------
# Companion chapter: theory-foundation/22-kappa-zz-cr-collision-yield.md
# (which extends ch. 10). All frequencies are cyclic Hz unless a name says
# otherwise; rates quoted as "X_hz" are likewise cyclic (Gamma/2*pi).


_KAPPA_REFERENCES = (
    "theory-foundation/10-readout-gates-zz-cr.md",
    "theory-foundation/22-kappa-zz-cr-collision-yield.md",
)


def filter_suppression(
    f_eval_hz: float, f_filter_hz: float, kappa_filter_hz: float
) -> float:
    """Lorentzian-tail suppression of one filter mode at ``f_eval_hz``.

    ``(kappa_f/2)^2 / ((f - f_f)^2 + (kappa_f/2)^2)`` — the single-mode
    Purcell-filter model of ch. 10 §1. Returns 1.0 at the filter centre.
    """
    _finite("f_eval_hz", f_eval_hz)
    _finite("f_filter_hz", f_filter_hz)
    _positive("kappa_filter_hz", kappa_filter_hz)
    half = 0.5 * kappa_filter_hz
    return half * half / ((f_eval_hz - f_filter_hz) ** 2 + half * half)


@dataclass(frozen=True)
class PurcellFilterResult(TheoryResult):
    _calculator: ClassVar[str] = "purcell-filter-kappa"
    f_qubit_hz: float = 0.0
    f_res_hz: float = 0.0
    kappa_hz: float = 0.0
    g_hz: float = 0.0
    f_filter_hz: float | None = None
    kappa_filter_hz: float | None = None
    kappa_eff_hz: float | None = None
    suppression: float | None = None
    suppression_db: float | None = None
    gamma_purcell_hz: float | None = None
    t1_purcell_s: float | None = None
    t1_target_s: float | None = None
    t1_limit_ok: bool | None = None


_PURCELL_ASSUMPTIONS = (
    "Dispersive regime: the Purcell rate is Gamma_P = kappa_eff * "
    "(g/Delta)^2 with Delta = f_q - f_r (cyclic Hz); the formula needs "
    "|g/Delta| << 1 and breaks down on resonance.",
    "A single filter mode gives the Lorentzian tail of ch. 10 §1; a "
    "multi-pole or notch filter needs its own transfer function — do not "
    "force this single-pole shape onto it.",
    "kappa_eff is the resonator loss the qubit sees at f_q; kappa at the "
    "readout frequency (which sets the measurement speed) is a separate "
    "number and is NOT reduced by the filter.",
)


def purcell_filter_kappa(
    *,
    f_qubit_hz: float,
    f_res_hz: float,
    kappa_hz: float,
    g_hz: float,
    f_filter_hz: float | None = None,
    kappa_filter_hz: float | None = None,
    t1_target_s: float | None = None,
) -> PurcellFilterResult:
    """Effective kappa at the qubit frequency, and the Purcell T1 limit.

    Without a filter (``f_filter_hz`` omitted) kappa_eff is just kappa.
    With one filter mode the Lorentzian tail suppresses it. The design
    check is ``t1_purcell_s`` against ``t1_target_s`` when given.
    """
    _finite("f_qubit_hz", f_qubit_hz)
    _finite("f_res_hz", f_res_hz)
    _positive("kappa_hz", kappa_hz)
    _finite("g_hz", g_hz)
    if (f_filter_hz is None) != (kappa_filter_hz is None):
        raise ValueError("f_filter_hz and kappa_filter_hz must be given together")
    if t1_target_s is not None:
        _positive("t1_target_s", t1_target_s)
    delta = f_qubit_hz - f_res_hz
    warnings: list[str] = []
    if delta == 0.0:
        return PurcellFilterResult(
            valid=False,
            assumptions=_PURCELL_ASSUMPTIONS,
            warnings=("Qubit on resonance with the readout resonator: "
                      "the dispersive Purcell formula diverges — this is "
                      "not a design point, it is a collision.",),
            references=_KAPPA_REFERENCES,
            f_qubit_hz=f_qubit_hz,
            f_res_hz=f_res_hz,
            kappa_hz=kappa_hz,
            g_hz=g_hz,
            f_filter_hz=f_filter_hz,
            kappa_filter_hz=kappa_filter_hz,
            t1_target_s=t1_target_s,
        )
    ratio = abs(g_hz / delta)
    if ratio > 0.25:
        return PurcellFilterResult(
            valid=False,
            assumptions=_PURCELL_ASSUMPTIONS,
            warnings=(f"|g/Delta| = {ratio:.3g} is outside the dispersive "
                      "regime; the Purcell estimate is not valid here.",),
            references=_KAPPA_REFERENCES,
            f_qubit_hz=f_qubit_hz,
            f_res_hz=f_res_hz,
            kappa_hz=kappa_hz,
            g_hz=g_hz,
            f_filter_hz=f_filter_hz,
            kappa_filter_hz=kappa_filter_hz,
            t1_target_s=t1_target_s,
        )
    if ratio > 0.1:
        warnings.append(
            f"|g/Delta| = {ratio:.3g} is at the edge of the dispersive "
            "regime; treat the Purcell number as an order of magnitude."
        )
    if f_filter_hz is None:
        suppression = 1.0
        kappa_eff = kappa_hz
        warnings.append(
            "No filter mode given: kappa_eff = kappa. If a Purcell "
            "filter exists in the layout, pass its frequency and "
            "linewidth — otherwise the Purcell limit is overstated."
        )
    else:
        assert kappa_filter_hz is not None
        suppression = filter_suppression(f_qubit_hz, f_filter_hz, kappa_filter_hz)
        kappa_eff = kappa_hz * suppression
        if abs(f_qubit_hz - f_filter_hz) < 5.0 * kappa_filter_hz:
            warnings.append(
                "Qubit frequency is within 5 filter linewidths of the "
                "filter mode: the single-pole tail model is at its limit "
                "and the suppression is sensitive to the exact filter shape."
            )
    suppression_db = 10.0 * math.log10(suppression) if suppression > 0 else None
    gamma_purcell = kappa_eff * (g_hz / delta) ** 2
    t1_purcell = 1.0 / (2.0 * math.pi * gamma_purcell) if gamma_purcell > 0 else None
    t1_ok = (
        None
        if t1_purcell is None or t1_target_s is None
        else t1_purcell >= t1_target_s
    )
    if (
        t1_purcell is not None
        and t1_target_s is not None
        and t1_purcell < t1_target_s
    ):
        warnings.append(
            f"Purcell-limited T1 = {t1_purcell * 1e6:.3g} us is below the "
            f"target {t1_target_s * 1e6:.3g} us: increase the qubit-"
            "resonator detuning, reduce g, or add filter suppression."
        )
    return PurcellFilterResult(
        valid=True,
        assumptions=_PURCELL_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_KAPPA_REFERENCES,
        f_qubit_hz=f_qubit_hz,
        f_res_hz=f_res_hz,
        kappa_hz=kappa_hz,
        g_hz=g_hz,
        f_filter_hz=f_filter_hz,
        kappa_filter_hz=kappa_filter_hz,
        kappa_eff_hz=kappa_eff,
        suppression=suppression,
        suppression_db=suppression_db,
        gamma_purcell_hz=gamma_purcell,
        t1_purcell_s=t1_purcell,
        t1_target_s=t1_target_s,
        t1_limit_ok=t1_ok,
    )


@dataclass(frozen=True)
class ZzRateResult(TheoryResult):
    _calculator: ClassVar[str] = "zz-rate"
    g_hz: float = 0.0
    delta_hz: float = 0.0
    alpha1_hz: float = 0.0
    alpha2_hz: float = 0.0
    zeta_hz: float | None = None
    zz_limit_hz: float = 0.0
    within_limit: bool | None = None
    straddling_regime: bool = False


_ZZ_ASSUMPTIONS = (
    "Second-order perturbation theory in the dispersive regime "
    "(ch. 10 §3): zeta = 2 g^2 [1/(Delta - alpha2) - 1/(Delta + alpha1)] "
    "with Delta = f1 - f2; |10>/|01> Lamb shifts cancel in zeta.",
    "The two virtual paths add when their denominators have opposite "
    "signs (straddling regime: Delta between the |20> and |02> "
    "resonances) and partly cancel when they share a sign — the sign "
    "and size of zeta follow from that structure, not from a fit.",
    "A tunable coupler can zero zeta at one bias, but QuTech showed "
    "residual ZZ and the exchange couplings J1, J2 cannot be zeroed "
    "simultaneously — a single 'ZZ-free point' is not a full design "
    "check (ch. 10 §3, [R35]).",
)


def zz_rate(
    *,
    g_hz: float,
    delta_hz: float,
    alpha1_hz: float,
    alpha2_hz: float,
    zz_limit_hz: float = 50e3,
) -> ZzRateResult:
    """Static ZZ rate between two transmons, with a design-limit check.

    ``zz_limit_hz`` is the largest |zeta| the design tolerates (default
    50 kHz — fault-tolerance scale; pass it explicitly for other budgets).
    """
    _finite("g_hz", g_hz)
    _finite("delta_hz", delta_hz)
    _finite("alpha1_hz", alpha1_hz)
    _finite("alpha2_hz", alpha2_hz)
    _positive("zz_limit_hz", zz_limit_hz)
    warnings: list[str] = []
    denom_a = delta_hz - alpha2_hz
    denom_b = delta_hz + alpha1_hz
    # Straddling is a statement about the two denominators, not about
    # |Delta| vs |alpha|: Delta sits between the |20> and |02>
    # resonances exactly when the denominators have opposite signs.
    # The |Delta| < max(|alpha|) shortcut mislabels pairs with unequal
    # anharmonicities (e.g. Delta = +400 MHz, alpha = (-200, -600) MHz
    # has denominators +1000/+200 MHz — same sign, not straddling).
    straddling = (denom_a > 0.0) != (denom_b > 0.0)
    if denom_a == 0.0 or denom_b == 0.0:
        return ZzRateResult(
            valid=False,
            assumptions=_ZZ_ASSUMPTIONS,
            warnings=("Delta hits a |20>/|02> resonance (Delta - alpha2 = 0 "
                      "or Delta + alpha1 = 0): second-order perturbation "
                      "diverges — this is a frequency collision, not a "
                      "design point.",),
            references=_KAPPA_REFERENCES,
            g_hz=g_hz,
            delta_hz=delta_hz,
            alpha1_hz=alpha1_hz,
            alpha2_hz=alpha2_hz,
            zz_limit_hz=zz_limit_hz,
            straddling_regime=straddling,
        )
    if delta_hz == 0.0 or abs(g_hz / delta_hz) > 0.25:
        return ZzRateResult(
            valid=False,
            assumptions=_ZZ_ASSUMPTIONS,
            warnings=("|g/Delta| is outside the dispersive regime (or "
                      "Delta = 0); the perturbative ZZ formula is not "
                      "valid here — use exact diagonalization.",),
            references=_KAPPA_REFERENCES,
            g_hz=g_hz,
            delta_hz=delta_hz,
            alpha1_hz=alpha1_hz,
            alpha2_hz=alpha2_hz,
            zz_limit_hz=zz_limit_hz,
            straddling_regime=straddling,
        )
    if abs(g_hz / delta_hz) > 0.1:
        warnings.append(
            f"|g/Delta| = {abs(g_hz / delta_hz):.3g} is at the edge of the "
            "dispersive regime; the ZZ number is an order of magnitude."
        )
    if min(abs(denom_a), abs(denom_b)) < 5.0 * abs(g_hz):
        warnings.append(
            "Delta is within 5g of a |20>/|02> resonance: higher-order "
            "terms matter and the perturbative zeta is unreliable."
        )
    zeta = 2.0 * g_hz * g_hz * (1.0 / denom_a - 1.0 / denom_b)
    within = abs(zeta) <= zz_limit_hz
    if not within:
        warnings.append(
            f"|zeta| = {abs(zeta) * 1e-6:.3g} MHz exceeds the limit "
            f"{zz_limit_hz * 1e-6:.3g} MHz: this pair needs a tunable "
            "coupler, retuning, or a straddling-regime cancellation — "
            "not a calibration fix."
        )
    return ZzRateResult(
        valid=True,
        assumptions=_ZZ_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_KAPPA_REFERENCES,
        g_hz=g_hz,
        delta_hz=delta_hz,
        alpha1_hz=alpha1_hz,
        alpha2_hz=alpha2_hz,
        zeta_hz=zeta,
        zz_limit_hz=zz_limit_hz,
        within_limit=within,
        straddling_regime=straddling,
    )


@dataclass(frozen=True)
class CouplerGtildeResult(TheoryResult):
    _calculator: ClassVar[str] = "tunable-coupler-gtilde"
    g1_hz: float = 0.0
    g2_hz: float = 0.0
    g12_hz: float = 0.0
    f_q1_hz: float = 0.0
    f_q2_hz: float = 0.0
    f_c_hz: float = 0.0
    gtilde_hz: float | None = None
    virtual_hz: float | None = None
    f_q1_lamb_hz: float | None = None
    f_q2_lamb_hz: float | None = None


_COUPLER_REFERENCES = (
    "theory-foundation/10-readout-gates-zz-cr.md",
    "theory-foundation/22-kappa-zz-cr-collision-yield.md",
    "quantum-circuit-reference-catalog/yan-tunable-coupler-2018.md",
)


def _coupler_gtilde_value(
    g1_hz: float, g2_hz: float, g12_hz: float,
    f_q1_hz: float, f_q2_hz: float, f_c_hz: float,
) -> float:
    delta1 = f_q1_hz - f_c_hz
    delta2 = f_q2_hz - f_c_hz
    inv_delta = 0.5 * (1.0 / delta1 + 1.0 / delta2)
    return g1_hz * g2_hz * inv_delta + g12_hz


def tunable_coupler_gtilde(
    *,
    g1_hz: float,
    g2_hz: float,
    g12_hz: float,
    f_q1_hz: float,
    f_q2_hz: float,
    f_c_hz: float,
) -> CouplerGtildeResult:
    """Effective coupling g-tilde of a tunable coupler (Yan Eq. 2).

    g-tilde = g1*g2/Delta + g12 with 1/Delta = (1/Delta1 + 1/Delta2)/2,
    Delta_j = f_qj - f_c < 0 in the dispersive design. The virtual term
    is negative and cancels the positive direct term at the off point.
    """
    _finite("g1_hz", g1_hz)
    _finite("g2_hz", g2_hz)
    _finite("g12_hz", g12_hz)
    _finite("f_q1_hz", f_q1_hz)
    _finite("f_q2_hz", f_q2_hz)
    _finite("f_c_hz", f_c_hz)
    assumptions = (
        "Two-level Schrieffer-Wolff result (Yan et al. 2018 Eq. 2, [R15]): "
        "g-tilde = g1 g2 / Delta + g12. It omits transmon anharmonicity "
        "and counter-rotating terms — against the catalog's "
        "exact-diagonalization reproduction, the Eq. 2 zero crossing "
        "sits ~1-2 GHz from the sim's (set B: Eq. 2 gives ~6.2 GHz, "
        "the sim puts it beyond 8 GHz). Treat the crossing as a first "
        "estimate, not a prediction.",
        "Qubits negatively detuned from the coupler (Delta_j < 0) and "
        "dispersive (g_j << |Delta_j|); the coupler stays in its ground "
        "state.",
    )
    delta1 = f_q1_hz - f_c_hz
    delta2 = f_q2_hz - f_c_hz
    if delta1 == 0.0 or delta2 == 0.0:
        return CouplerGtildeResult(
            valid=False,
            assumptions=assumptions,
            warnings=("Coupler on resonance with a qubit: the dispersive "
                      "g-tilde formula diverges.",),
            references=_COUPLER_REFERENCES,
            g1_hz=g1_hz, g2_hz=g2_hz, g12_hz=g12_hz,
            f_q1_hz=f_q1_hz, f_q2_hz=f_q2_hz, f_c_hz=f_c_hz,
        )
    ratio = max(abs(g1_hz / delta1), abs(g2_hz / delta2))
    if ratio > 0.25:
        return CouplerGtildeResult(
            valid=False,
            assumptions=assumptions,
            warnings=(f"max |g_j/Delta_j| = {ratio:.3g} is outside the "
                      "dispersive regime; use exact diagonalization.",),
            references=_COUPLER_REFERENCES,
            g1_hz=g1_hz, g2_hz=g2_hz, g12_hz=g12_hz,
            f_q1_hz=f_q1_hz, f_q2_hz=f_q2_hz, f_c_hz=f_c_hz,
        )
    warnings: list[str] = []
    if ratio > 0.1:
        warnings.append(
            f"max |g_j/Delta_j| = {ratio:.3g} is at the edge of the "
            "dispersive regime; the g-tilde is an estimate."
        )
    virtual = g1_hz * g2_hz * 0.5 * (1.0 / delta1 + 1.0 / delta2)
    return CouplerGtildeResult(
        valid=True,
        assumptions=assumptions,
        warnings=tuple(warnings),
        references=_COUPLER_REFERENCES,
        g1_hz=g1_hz, g2_hz=g2_hz, g12_hz=g12_hz,
        f_q1_hz=f_q1_hz, f_q2_hz=f_q2_hz, f_c_hz=f_c_hz,
        gtilde_hz=virtual + g12_hz,
        virtual_hz=virtual,
        f_q1_lamb_hz=f_q1_hz + g1_hz * g1_hz / delta1,
        f_q2_lamb_hz=f_q2_hz + g2_hz * g2_hz / delta2,
    )


@dataclass(frozen=True)
class CouplerZeroCrossingResult(TheoryResult):
    _calculator: ClassVar[str] = "tunable-coupler-zero-crossing"
    g1_hz: float = 0.0
    g2_hz: float = 0.0
    g12_hz: float = 0.0
    f_q1_hz: float = 0.0
    f_q2_hz: float = 0.0
    f_c_lo_hz: float = 0.0
    f_c_hi_hz: float = 0.0
    f_c_off_hz: float | None = None
    gtilde_at_lo_hz: float | None = None
    gtilde_at_hi_hz: float | None = None


def coupler_zero_crossing(
    *,
    g1_hz: float,
    g2_hz: float,
    g12_hz: float,
    f_q1_hz: float,
    f_q2_hz: float,
    f_c_lo_hz: float,
    f_c_hi_hz: float,
    n_scan: int = 200,
) -> CouplerZeroCrossingResult:
    """Find the coupler off-point f_c where g-tilde crosses zero.

    Scans f_c from ``f_c_lo_hz`` to ``f_c_hi_hz`` (both must stay above
    both qubit frequencies so Delta_j = f_qj - f_c < 0 throughout, the
    Yan design) and bisects the first sign change. Returns
    ``f_c_off_hz=None`` with valid=False when no crossing exists in the
    range — e.g. g12 <= 0, which cannot cancel a negative virtual term.
    """
    _finite("g1_hz", g1_hz)
    _finite("g2_hz", g2_hz)
    _finite("g12_hz", g12_hz)
    _positive("f_c_lo_hz", f_c_lo_hz)
    _positive("f_c_hi_hz", f_c_hi_hz)
    if f_c_lo_hz >= f_c_hi_hz:
        raise ValueError("f_c_lo_hz must be below f_c_hi_hz")
    if f_c_lo_hz <= max(f_q1_hz, f_q2_hz):
        raise ValueError(
            "f_c_lo_hz must stay above both qubit frequencies (Delta_j < 0)"
        )
    if n_scan < 10:
        raise ValueError("n_scan must be at least 10")
    assumptions = (
        "Zero crossing of the Yan Eq. 2 g-tilde, found by scan + "
        "bisection. Same model limits as tunable_coupler_gtilde: the "
        "crossing is a first estimate, exact diagonalization shifts it "
        "(catalog set B: Eq. 2 gives ~6.2 GHz, the sim puts it beyond "
        "8 GHz). Do not quote the crossing to 0.1 GHz.",
    )
    lo_val = _coupler_gtilde_value(g1_hz, g2_hz, g12_hz, f_q1_hz, f_q2_hz, f_c_lo_hz)
    hi_val = _coupler_gtilde_value(g1_hz, g2_hz, g12_hz, f_q1_hz, f_q2_hz, f_c_hi_hz)
    prev_f = f_c_lo_hz
    prev_v = lo_val
    bracket: tuple[float, float] | None = None
    for i in range(1, n_scan + 1):
        f_c = f_c_lo_hz + (f_c_hi_hz - f_c_lo_hz) * i / n_scan
        value = _coupler_gtilde_value(g1_hz, g2_hz, g12_hz, f_q1_hz, f_q2_hz, f_c)
        if value == 0.0:
            bracket = (f_c, f_c)
            break
        if (prev_v < 0.0) != (value < 0.0):
            bracket = (prev_f, f_c)
            break
        prev_f, prev_v = f_c, value
    if bracket is None:
        return CouplerZeroCrossingResult(
            valid=False,
            assumptions=assumptions,
            warnings=("No zero crossing in the scanned coupler range: "
                      "g-tilde keeps one sign. Check g12 > 0 and that "
                      "the range reaches far enough above the qubits.",),
            references=_COUPLER_REFERENCES,
            g1_hz=g1_hz, g2_hz=g2_hz, g12_hz=g12_hz,
            f_q1_hz=f_q1_hz, f_q2_hz=f_q2_hz,
            f_c_lo_hz=f_c_lo_hz, f_c_hi_hz=f_c_hi_hz,
            gtilde_at_lo_hz=lo_val, gtilde_at_hi_hz=hi_val,
        )
    a, b = bracket
    fa = _coupler_gtilde_value(g1_hz, g2_hz, g12_hz, f_q1_hz, f_q2_hz, a)
    for _ in range(80):
        mid = 0.5 * (a + b)
        fm = _coupler_gtilde_value(g1_hz, g2_hz, g12_hz, f_q1_hz, f_q2_hz, mid)
        if fm == 0.0 or (b - a) < 1.0:
            a = b = mid
            break
        if (fa < 0.0) != (fm < 0.0):
            b = mid
        else:
            a, fa = mid, fm
    off = 0.5 * (a + b)
    # Same dispersive gate as tunable_coupler_gtilde: a crossing that
    # sits within |g/Delta| > 0.25 of a qubit is not a usable off-point
    # — the perturbative Eq. 2 value is invalid there, so withhold it
    # instead of returning a supposedly valid off-bias.
    ratio = max(
        abs(g1_hz / (f_q1_hz - off)),
        abs(g2_hz / (f_q2_hz - off)),
    )
    if ratio > 0.25:
        return CouplerZeroCrossingResult(
            valid=False,
            assumptions=assumptions,
            warnings=(
                f"Zero crossing found at {off * 1e-9:.4g} GHz, but "
                f"|g/Delta| = {ratio:.3g} there exceeds the dispersive "
                "limit 0.25 — the perturbative Eq. 2 value is not valid "
                "at that bias, so the off-point is withheld.",
            ),
            references=_COUPLER_REFERENCES,
            g1_hz=g1_hz, g2_hz=g2_hz, g12_hz=g12_hz,
            f_q1_hz=f_q1_hz, f_q2_hz=f_q2_hz,
            f_c_lo_hz=f_c_lo_hz, f_c_hi_hz=f_c_hi_hz,
            gtilde_at_lo_hz=lo_val, gtilde_at_hi_hz=hi_val,
        )
    warnings = [
        "Eq. 2 crossing only — exact diagonalization shifts it; "
        "verify with the full three-transmon model before freezing "
        "the off bias.",
    ]
    if ratio > 0.1:
        warnings.append(
            f"|g/Delta| = {ratio:.3g} at the crossing is at the edge of "
            "the dispersive regime; the off-point is an order of magnitude."
        )
    return CouplerZeroCrossingResult(
        valid=True,
        assumptions=assumptions,
        warnings=tuple(warnings),
        references=_COUPLER_REFERENCES,
        g1_hz=g1_hz, g2_hz=g2_hz, g12_hz=g12_hz,
        f_q1_hz=f_q1_hz, f_q2_hz=f_q2_hz,
        f_c_lo_hz=f_c_lo_hz, f_c_hi_hz=f_c_hi_hz,
        f_c_off_hz=off,
        gtilde_at_lo_hz=lo_val, gtilde_at_hi_hz=hi_val,
    )


@dataclass(frozen=True)
class CouplerCapacitanceResult(TheoryResult):
    _calculator: ClassVar[str] = "tunable-coupler-capacitance"
    c1_ff: float = 0.0
    c2_ff: float = 0.0
    cc_ff: float = 0.0
    c1c_ff: float = 0.0
    c2c_ff: float = 0.0
    c12_ff: float = 0.0
    f_q1_hz: float = 0.0
    f_q2_hz: float = 0.0
    f_c_hz: float = 0.0
    g1_hz: float | None = None
    g2_hz: float | None = None
    g12_hz: float | None = None
    gtilde_eq5_hz: float | None = None
    contributions: tuple[float, float, float, float] | None = None


def coupler_g_from_capacitance(
    *,
    c1_ff: float,
    c2_ff: float,
    cc_ff: float,
    c1c_ff: float,
    c2c_ff: float,
    c12_ff: float,
    f_q1_hz: float,
    f_q2_hz: float,
    f_c_hz: float,
) -> CouplerCapacitanceResult:
    """Qubit-coupler couplings from capacitances (Yan Eqs. 3-5).

    Eq. 3 gives g_j, Eq. 4 gives g12, and Eq. 5 gives the four-term
    g-tilde with dimensionless contributions (i) virtual exchange via
    |010>, (ii) virtual exchange via |111>, (iii) capacitive coupling
    via the intermediate network, (iv) direct coupling. The paper
    prints sqrt(omega_1 omega_c) in Eq. 3 for both j; the symmetric
    sqrt(omega_j omega_c) is used here and noted.
    """
    for name, value in (
        ("c1_ff", c1_ff), ("c2_ff", c2_ff), ("cc_ff", cc_ff),
        ("c1c_ff", c1c_ff), ("c2c_ff", c2c_ff), ("c12_ff", c12_ff),
    ):
        _positive(name, value)
    _positive("f_q1_hz", f_q1_hz)
    _positive("f_q2_hz", f_q2_hz)
    _positive("f_c_hz", f_c_hz)
    assumptions = (
        "Yan et al. 2018 Eqs. 3-5 ([R15]): perturbative capacitive "
        "couplings, transmon modes, dispersive regime. Eq. 5 omits "
        "transmon anharmonicity and counter-rotating terms — against "
        "the catalog's exact-diagonalization reproduction it is a "
        "design estimate, not a prediction: set B at omega_c = 5 GHz "
        "gives g-tilde(Eq. 5) = -1.39 MHz vs sim -3.51 MHz, and its "
        "zero crossing sits ~1-2 GHz below the sim's.",
        "Eq. 4 is known to overestimate g12 vs exact diagonalization "
        "(set B: 5.18 MHz vs the sim's 2.87 MHz control-run value); "
        "prefer the Eq. 2 path with extracted g's for the off-point.",
    )
    delta1 = f_q1_hz - f_c_hz
    delta2 = f_q2_hz - f_c_hz
    if delta1 == 0.0 or delta2 == 0.0:
        raise ValueError("f_c_hz must not equal a qubit frequency")
    inv_delta = 0.5 * (1.0 / delta1 + 1.0 / delta2)
    inv_sigma = 0.5 * (
        1.0 / (f_q1_hz + f_c_hz) + 1.0 / (f_q2_hz + f_c_hz)
    )
    g1 = 0.5 * (c1c_ff / math.sqrt(c1_ff * cc_ff)) * math.sqrt(f_q1_hz * f_c_hz)
    g2 = 0.5 * (c2c_ff / math.sqrt(c2_ff * cc_ff)) * math.sqrt(f_q2_hz * f_c_hz)
    g12 = 0.5 * (
        c12_ff / math.sqrt(c1_ff * c2_ff)
        + (c1c_ff * c2c_ff) / math.sqrt(c1_ff * c2_ff * cc_ff * cc_ff)
    ) * math.sqrt(f_q1_hz * f_q2_hz)
    eta = (c1c_ff * c2c_ff) / (c12_ff * cc_ff)
    contrib = (
        (f_c_hz / 2.0) * inv_delta * eta,
        -(f_c_hz / 2.0) * inv_sigma * eta,
        eta,
        1.0,
    )
    gtilde_eq5 = (
        0.5 * sum(contrib) * (c12_ff / math.sqrt(c1_ff * c2_ff))
        * math.sqrt(f_q1_hz * f_q2_hz)
    )
    warnings: list[str] = []
    if max(abs(g1 / delta1), abs(g2 / delta2)) > 0.1:
        warnings.append(
            "A qubit-coupler ratio |g_j/Delta_j| exceeds 0.1: the "
            "perturbative Eqs. 3-4 are estimates only."
        )
    return CouplerCapacitanceResult(
        valid=True,
        assumptions=assumptions,
        warnings=tuple(warnings),
        references=_COUPLER_REFERENCES,
        c1_ff=c1_ff, c2_ff=c2_ff, cc_ff=cc_ff,
        c1c_ff=c1c_ff, c2c_ff=c2c_ff, c12_ff=c12_ff,
        f_q1_hz=f_q1_hz, f_q2_hz=f_q2_hz, f_c_hz=f_c_hz,
        g1_hz=g1, g2_hz=g2, g12_hz=g12,
        gtilde_eq5_hz=gtilde_eq5,
        contributions=contrib,
    )


@dataclass(frozen=True)
class CrossResonanceResult(TheoryResult):
    _calculator: ClassVar[str] = "cross-resonance-rate"
    g_hz: float = 0.0
    delta_hz: float = 0.0
    alpha_hz: float = 0.0
    drive_hz: float = 0.0
    ratio: float | None = None
    omega_zx_hz: float | None = None
    gate_time_s: float | None = None
    n_crit: float | None = None


_CR_ASSUMPTIONS = (
    "Fixed-frequency cross-resonance, ch. 10 §4: Omega_ZX / Omega_d "
    "~ g*alpha / (Delta (Delta + alpha)) is a magnitude-scale relation "
    "(exact coefficient depends on drive definition and level "
    "truncation); Omega_ZX here is the cyclic rate whose ZX(pi/2) time "
    "is 1/(4 Omega_ZX), matching the ch. 10 worked example.",
    "IX (unconditional rotation) and ZI (Stark shift) are the same "
    "order as ZX and are NOT computed here — echo and pulse shaping "
    "suppress them, and a fidelity claim needs time-dependent "
    "simulation with decoherence, which this calculator does not do.",
    "Drive photons must stay far below n_crit = Delta^2/(4 g^2) to "
    "avoid measurement-induced transitions; the check below is on the "
    "drive amplitude vs detuning, not a photon-number simulation.",
)


def cross_resonance_rate(
    *,
    g_hz: float,
    delta_hz: float,
    alpha_hz: float,
    drive_hz: float,
) -> CrossResonanceResult:
    """Cross-resonance ZX rate, gate time, and critical photon number.

    ``drive_hz`` is the drive amplitude Omega_d/2pi in Hz (cyclic).
    """
    _finite("g_hz", g_hz)
    _finite("delta_hz", delta_hz)
    _finite("alpha_hz", alpha_hz)
    _finite("drive_hz", drive_hz)
    if drive_hz < 0.0:
        raise ValueError("drive_hz must be non-negative")
    if delta_hz == 0.0 or delta_hz + alpha_hz == 0.0:
        return CrossResonanceResult(
            valid=False,
            assumptions=_CR_ASSUMPTIONS,
            warnings=("Delta = 0 or Delta + alpha = 0: the CR ratio "
                      "diverges — this is a frequency collision, not a "
                      "design point.",),
            references=_KAPPA_REFERENCES,
            g_hz=g_hz, delta_hz=delta_hz, alpha_hz=alpha_hz,
            drive_hz=drive_hz,
        )
    if abs(g_hz / delta_hz) > 0.25:
        return CrossResonanceResult(
            valid=False,
            assumptions=_CR_ASSUMPTIONS,
            warnings=("|g/Delta| is outside the dispersive regime; the "
                      "perturbative CR ratio is not valid here.",),
            references=_KAPPA_REFERENCES,
            g_hz=g_hz, delta_hz=delta_hz, alpha_hz=alpha_hz,
            drive_hz=drive_hz,
        )
    warnings: list[str] = []
    if abs(g_hz / delta_hz) > 0.1:
        warnings.append(
            f"|g/Delta| = {abs(g_hz / delta_hz):.3g} is at the edge of "
            "the dispersive regime; the CR rate is an order of magnitude."
        )
    if abs(drive_hz) > 0.1 * abs(delta_hz):
        warnings.append(
            f"Drive amplitude {drive_hz * 1e-6:.3g} MHz exceeds 10% of "
            f"|Delta| = {abs(delta_hz) * 1e-6:.3g} MHz: strong-drive "
            "corrections and leakage outside this model matter."
        )
    ratio = g_hz * alpha_hz / (delta_hz * (delta_hz + alpha_hz))
    omega_zx = ratio * drive_hz
    gate_time = 1.0 / (4.0 * abs(omega_zx)) if omega_zx != 0.0 else None
    n_crit = delta_hz * delta_hz / (4.0 * g_hz * g_hz) if g_hz != 0.0 else None
    return CrossResonanceResult(
        valid=True,
        assumptions=_CR_ASSUMPTIONS,
        warnings=tuple(warnings),
        references=_KAPPA_REFERENCES,
        g_hz=g_hz, delta_hz=delta_hz, alpha_hz=alpha_hz,
        drive_hz=drive_hz,
        ratio=ratio,
        omega_zx_hz=omega_zx,
        gate_time_s=gate_time,
        n_crit=n_crit,
    )

__all__ = [
    "AsymmetricSquidKerrResult",
    "BalancedTwpaResult",
    "SnailKerrResult",
    "TwpaGainResult",
    "TwpaPhaseMatchPoint",
    "TwpaPhaseMatchResult",
    "asymmetric_squid_kerr",
    "balanced_twpa",
    "snail_kerr",
    "twpa_gain",
    "twpa_phase_match",
    "AIRBRIDGE_PH_PER_UM",
    "BOLTZMANN_J_PER_K",
    "ELEMENTARY_CHARGE_C",
    "PLANCK_J_S",
    "SERIES_SHIFT_RATIO_MAX",
    "SPEED_OF_LIGHT_M_PER_S",
    "VACUUM_PERMEABILITY_H_PER_M",
    "WIREBOND_NH_PER_MM",
    "AirbridgeInductanceResult",
    "CouplerCapacitanceResult",
    "CouplerGtildeResult",
    "CouplerZeroCrossingResult",
    "CrossResonanceResult",
    "PurcellFilterResult",
    "ZzRateResult",
    "coupler_g_from_capacitance",
    "coupler_zero_crossing",
    "cross_resonance_rate",
    "filter_suppression",
    "purcell_filter_kappa",
    "tunable_coupler_gtilde",
    "zz_rate",
    "ConversionResult",
    "FluxCrosstalkResult",
    "JpaGainResult",
    "KineticInductanceResult",
    "LossBudgetChannelResult",
    "LossBudgetResult",
    "LossChannel",
    "MaterialResult",
    "MattisBardeenResult",
    "MutualInductanceBoundResult",
    "ResonatorParasiticBudgetResult",
    "SeriesInductanceShiftResult",
    "SqueezingNoiseResult",
    "SquidFluxResult",
    "TheoryResult",
    "TlsChannel",
    "TlsChannelResult",
    "TlsLossBudgetResult",
    "WirebondInductanceResult",
    "ab_phase_rad",
    "airbridge_inductance",
    "available_materials",
    "conversion_efficiency",
    "flux_crosstalk",
    "flux_quantum_wb",
    "jpa_gain",
    "kinetic_inductance",
    "loss_budget",
    "material_properties",
    "mattis_bardeen",
    "mutual_inductance_bound",
    "phase_from_flux_ratio",
    "resonator_parasitic_budget",
    "series_inductance_shift",
    "squeezing_noise_budget",
    "squid_flux_modulation",
    "tls_loss_budget",
    "wirebond_inductance",
]
