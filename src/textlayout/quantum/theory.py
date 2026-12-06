"""Analytic theory calculators: JPA gain, frequency conversion, SQUID flux
modulation, squeezing / noise budget, and the flux quantum.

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

Theory chapters 12-15 of the theory-foundation notes
(``~/workspace/goals/text-to-layout-q1/files/theory-foundation/``) are the
planned prose companions to these calculators; the filenames cited in
``references`` are the planned chapter names and did not yet exist in the
goal files when this module was written (chapters 01-11 were present).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, fields
from typing import Any, ClassVar

# Exact SI defining constants.
PLANCK_J_S = 6.626_070_15e-34
ELEMENTARY_CHARGE_C = 1.602_176_634e-19
BOLTZMANN_J_PER_K = 1.380_649e-23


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
            f.name: getattr(self, f.name) for f in fields(self) if f.name not in meta and not f.name.startswith("_")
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
    "theory-foundation/12-jpa-parametric-amplification.md (planned chapter)",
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
    "theory-foundation/13-frequency-conversion-cooperativity.md (planned chapter)",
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
    "theory-foundation/15-squid-flux-modulation.md (planned chapter)",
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
    "theory-foundation/14-squeezing-noise-budget.md (planned chapter)",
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


__all__ = [
    "BOLTZMANN_J_PER_K",
    "ELEMENTARY_CHARGE_C",
    "PLANCK_J_S",
    "ConversionResult",
    "JpaGainResult",
    "SqueezingNoiseResult",
    "SquidFluxResult",
    "TheoryResult",
    "ab_phase_rad",
    "conversion_efficiency",
    "flux_quantum_wb",
    "jpa_gain",
    "phase_from_flux_ratio",
    "squeezing_noise_budget",
    "squid_flux_modulation",
]
