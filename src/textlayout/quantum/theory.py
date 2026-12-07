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

Theory chapters 12-17 of the theory-foundation notes
(``~/workspace/goals/text-to-layout-q1/files/theory-foundation/``) are the
prose companions to these calculators; the filenames cited in
``references`` are the chapter files in that directory.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields, is_dataclass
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


_SQUID_ASSUMPTIONS = (
    "Negligible loop inductance (beta_L << 1): Ic(Phi) = Ic_total * "
    "sqrt(cos^2(pi*Phi/Phi0) + d^2*sin^2(pi*Phi/Phi0)) with junction "
    "asymmetry d = (Ic1-Ic2)/(Ic1+Ic2); Ic_total = Ic1+Ic2 is the "
    "zero-flux critical current.",
    "EJ(Phi) = Phi0*Ic(Phi)/(2*pi); transmon f01 ~= sqrt(8*EJ*EC) - EC "
    "with EJ, EC in frequency units (EJ/h, EC/h). This perturbative "
    "formula requires EJ/EC >> 1.",
    "df01/dPhi is the analytic derivative of that approximation; it is a "
    "flux-noise sensitivity estimate, not a coherence prediction.",
)
_SQUID_REFERENCES = (
    "theory-foundation/14-aharonov-bohm-flux.md",
    "theory-foundation/03-josephson-transmon.md",
    "Koch et al., Phys. Rev. A 76, 042319 (2007)",
    "Schreier et al., Phys. Rev. B 77, 180502 (2008)",
)


def squid_flux_modulation(
    *,
    ic_total_a: float,
    ec_hz: float,
    flux_ratio: float = 0.0,
    asymmetry: float = 0.0,
) -> SquidFluxResult:
    """SQUID ``Ic(Phi)``, ``EJ(Phi)``, transmon ``f01(Phi)``, ``df01/dPhi``.

    ``flux_ratio`` is ``Phi/Phi0``. Near half flux a symmetric SQUID has
    ``EJ -> 0`` and the transmon approximation fails: that is flagged, and
    ``f01`` is withheld (``valid=False``) once ``sqrt(8*EJ*EC) <= EC``.
    """
    _positive("ic_total_a", ic_total_a)
    _positive("ec_hz", ec_hz)
    _finite("flux_ratio", flux_ratio)
    _finite("asymmetry", asymmetry)
    if not -1.0 < asymmetry < 1.0:
        raise ValueError(f"asymmetry must be in (-1, 1), got {asymmetry!r}")

    x = flux_ratio
    factor = math.sqrt(
        math.cos(math.pi * x) ** 2 + asymmetry**2 * math.sin(math.pi * x) ** 2
    )
    ic = ic_total_a * factor
    ej_hz = flux_quantum_wb() * ic / (2.0 * math.pi) / PLANCK_J_S
    ratio = ej_hz / ec_hz

    warnings: list[str] = []
    valid = True
    f01: float | None = None
    if math.sqrt(8.0 * ej_hz * ec_hz) > ec_hz:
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
    if factor > 1e-12 and ej_hz > 0.0:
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
    "Coupling prefactor P = sqrt[(k_s^2*k_i^2*(2*k_p-k_s)*(2*k_p-k_i)*"
    "omega_p^4)/(k_p^6*omega_i^2*omega_s^2)] (Bell 2015 eq. (5)); at "
    "phase match (kappa = 0) g = P*|alpha_p| and G = cosh^2(P*"
    "theta_NL), reported as gain_at_phase_match_db. Near the pump "
    "kappa ~= 2*alpha_p and the gain is only quadratic in length, "
    "G ~= 1 + (alpha_p*z)^2.",
)
_TWPA_GAIN_REFERENCES = (
    "theory-foundation/18-jtwpa-kerr-reversal-balanced.md",
    "Bell & Samolov, Phys. Rev. Applied 4, 024014 (2015)",
    "Bell, arXiv:2507.17039 (2025)",
    "Ranadive et al., Nat. Commun. 13, 1737 (2022)",
)


def _twpa_k_per_cell(
    f_hz: float,
    *,
    r: float,
    flux_ratio: float,
    i_js0_a: float,
    c_gnd_f: float,
    c_js_f: float,
) -> float | None:
    """Dispersion ``k`` in rad/cell, or ``None`` above the plasma edge."""
    d_coeff = r / 2.0 + 2.0 * math.cos(2.0 * math.pi * flux_ratio)
    if d_coeff <= 0.0:
        return None
    l0 = flux_quantum_wb() / (2.0 * math.pi) / i_js0_a
    omega = 2.0 * math.pi * f_hz
    radicand = d_coeff - omega**2 * l0 * c_js_f * (r / 2.0 + 2.0)
    if radicand <= 0.0:
        return None
    return omega * math.sqrt(l0 * c_gnd_f) / math.sqrt(radicand)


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
) -> TwpaGainResult:
    """Coupled-mode TWPA gain with dispersion + Kerr + phase mismatch.

    Exactly one of ``alpha_p_per_cell_rad`` (signed, rad/cell; negative
    for inverse Kerr) and ``theta_nl_rad`` (signed, ``alpha_p*n_cells``,
    as measured by Bell 2025) must be given. ``f_idler = 2*f_pump -
    f_signal`` must be positive. ``n_cells`` is the chain length in cells.
    """
    _positive("r", r)
    _finite("flux_ratio", flux_ratio)
    _positive("i_js0_ua", i_js0_ua)
    _positive("c_gnd_ff", c_gnd_ff)
    _positive("c_js_ff", c_js_ff)
    _positive("f_pump_hz", f_pump_hz)
    _positive("f_signal_hz", f_signal_hz)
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
    )
    ks = _twpa_k_per_cell(
        f_signal_hz, r=r, flux_ratio=flux_ratio, i_js0_a=i_js0_ua * 1e-6,
        c_gnd_f=c_gnd_ff * 1e-15, c_js_f=c_js_ff * 1e-15,
    )
    ki = _twpa_k_per_cell(
        f_idler_hz, r=r, flux_ratio=flux_ratio, i_js0_a=i_js0_ua * 1e-6,
        c_gnd_f=c_gnd_ff * 1e-15, c_js_f=c_js_ff * 1e-15,
    )
    if kp is None or ks is None or ki is None:
        return TwpaGainResult(
            valid=False,
            assumptions=_TWPA_GAIN_ASSUMPTIONS,
            warnings=tuple(
                warnings
                + [
                    "dispersion denominator D - omega^2*L0*C_js*(r/2+2) "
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
    "BOLTZMANN_J_PER_K",
    "ELEMENTARY_CHARGE_C",
    "PLANCK_J_S",
    "SPEED_OF_LIGHT_M_PER_S",
    "VACUUM_PERMEABILITY_H_PER_M",
    "ConversionResult",
    "JpaGainResult",
    "KineticInductanceResult",
    "MaterialResult",
    "MattisBardeenResult",
    "SqueezingNoiseResult",
    "SquidFluxResult",
    "TheoryResult",
    "TlsChannel",
    "TlsChannelResult",
    "TlsLossBudgetResult",
    "ab_phase_rad",
    "available_materials",
    "conversion_efficiency",
    "flux_quantum_wb",
    "jpa_gain",
    "kinetic_inductance",
    "material_properties",
    "mattis_bardeen",
    "phase_from_flux_ratio",
    "squeezing_noise_budget",
    "squid_flux_modulation",
    "tls_loss_budget",
]
