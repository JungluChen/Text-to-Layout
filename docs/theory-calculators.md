# Analytic theory calculators

Closed-form estimates in
`src/textlayout/quantum/theory.py`, exposed as `textlayout theory …`.
These are design estimates, **not solver evidence**: every result carries
its assumptions, validity warnings, and references, and a result outside
its model's domain returns `valid: false` with the affected values `null`
instead of extrapolating silently.

Conventions: all frequencies/rates are cyclic (`kappa_hz` means
`kappa/2pi` in Hz; every formula is homogeneous so the convention cancels
for consistent inputs). Noise is in photons with symmetrised vacuum
variance 1/2.

## Calculators ↔ theory chapters

The prose companions are chapters 12–17 of the theory-foundation notes
(goal files, outside this repo:
`~/workspace/goals/text-to-layout-q1/files/theory-foundation/`). Those
filenames below are cited in each result's `references`.

| Calculator | CLI | Theory chapter | Key references |
|---|---|---|---|
| `jpa_gain` | `theory jpa` | `12-parametric-amplification-jpa.md` | Yurke & Buks 2006; Castellanos-Beltran & Lehnert 2007; Bergeal et al. 2010 |
| `conversion_efficiency` | `theory convert` | `13-frequency-conversion.md` | Clerk et al. 2010; Andrews et al. 2014 |
| `squeezing_noise_budget` | `theory squeeze` | `15-squeezing-input-output-floquet.md` | Caves 1982; Clerk et al. 2010 |
| `squid_flux_modulation`, `flux_quantum_wb`, `ab_phase_rad` | `theory squid` | `14-aharonov-bohm-flux.md` (see also existing `03-josephson-transmon.md`) | Koch et al. 2007; Schreier et al. 2008 |
| `kinetic_inductance` | `theory kinetic` | `16-cpw-low-temperature.md`, `17-materials-effects.md` | Tinkham 2004; Zmuidzinas 2012; Annunziata et al. 2010 |
| `mattis_bardeen` | `theory mattis-bardeen` | `16-cpw-low-temperature.md`, `17-materials-effects.md` | Mattis & Bardeen 1958; Zmuidzinas 2012 |
| `tls_loss_budget` | `theory tls` | `17-materials-effects.md`, `16-cpw-low-temperature.md` | McRae et al. 2020; Muller et al. 2019 |
| `material_properties` | `theory material` | `17-materials-effects.md`, `16-cpw-low-temperature.md` | Tinkham 2004; McRae et al. 2020; Place et al. 2021 |

## Models

- **JPA** (non-degenerate, phase-preserving reflection): signal/idler share
  `kappa = kappa_ext + kappa_int`, idler detuning mirrors signal detuning,
  pump undepleted. Reflection amplitude
  `r(delta) = kappa_ext*(kappa/2 + i*delta)/D - 1`,
  `D = (kappa/2 + i*delta)^2 - g_p^2` (fixed pump at the signal+idler sum;
  conjugating the idler makes both diagonal terms `kappa/2 + i*delta`),
  power gain `G = |r|^2`. With `rho = 2*g_p/kappa`, lossless on-resonance
  `r = (1+rho^2)/(1-rho^2)`, so `G(rho=0) = 1` and gain diverges at
  `rho = 1`. The 3 dB bandwidth is solved exactly from
  `|r(delta)|^2 = G(0)/2` in this model; at high gain it approaches
  `kappa/sqrt(G(0))` (constant gain-bandwidth product), and the reported
  product is the computed `bandwidth*sqrt(G(0))`. Added noise counts idler and internal-loss vacuum ports.
- **Conversion**: cooperativity `C = 4g^2/(kappa_a*kappa_b)`,
  `eta = extraction_a*extraction_b * 4C/|(1+2i*delta_a/kappa_a)(1+2i*delta_b/kappa_b) + C|^2`,
  reducing to `4C/(1+C)^2` on resonance at unit extraction (`eta = 1` at
  `C = 1`, `0.36` at `C = 9`). Bandwidth scans input frequency at fixed
  difference-frequency pump, so output detuning moves with input
  (`delta_b = delta_a`).
- **SQUID**: `Ic(Phi) = Ic_total*sqrt(cos^2(pi*Phi/Phi0) + d^2*sin^2(pi*Phi/Phi0))`
  (negligible loop inductance), `EJ = Phi0*Ic/(2pi)`, transmon
  `f01 ~= sqrt(8*EJ*EC) - EC`, analytic `df01/dPhi`. `Phi0 = h/2e =
  2.067833848e-15 Wb` from exact SI constants.
- **Squeezing / noise**: variance `e^{-2r}/2`, squeezing
  `10*log10(e^{2r})` dB (`r = 0.5` → 4.34 dB), Caves bound
  `n_add >= 0.5*(1 - 1/G)` for phase-preserving gain `G`, noise
  temperature `T = n_add*h*f/k_B`.
- **Kinetic inductance**: sheet value for a film with the RF field on
  one face, `Lk_sq = mu0*lambda*coth(t/lambda)` (thick limit
  `mu0*lambda`; thin limit `mu0*lambda^2/t`, reported separately —
  e.g. Al `lambda=50 nm, t=100 nm`: thin approx 0.0314 pH/sq, general
  form 0.0652 pH/sq; Nb `lambda=90 nm, t=100 nm`: 0.102 vs
  0.141 pH/sq). CPW estimate `Lk' ~= crowding_factor * Lk_sq / w_eff`
  (edge crowding and ground-return kinetic inductance are folded into
  the crowding factor / effective width, not computed from geometry),
  kinetic fraction `alpha_k = Lk'/(L_geo' + Lk')`, and at fixed `C'`:
  `Z0_corr = Z0_geo/sqrt(1-alpha_k)`, `vp_corr = vp_geo*sqrt(1-alpha_k)`,
  fixed-length resonator `f_corr = f_geo*sqrt(1-alpha_k)`
  (shift `~= -alpha_k/2`). Geometric parameters may be given as any
  consistent subset of `L_geo'`, `C'`, `Z0`, `vp`/`epsilon_eff`.
- **Mattis–Bardeen**: low-temperature asymptotic
  (`hbar*omega << Delta`, `k_B*T << Delta`)
  `sigma1/sigma_n = (4*Delta/(hbar*omega)) * exp(-Delta/(k_B*T)) *
  sinh(hbar*omega/(2*k_B*T)) * K0(hbar*omega/(2*k_B*T))`,
  `Rs = (1/2)*mu0^2*omega^2*lambda(T)^3*sigma1`,
  `Xs = omega*mu0*lambda(T)` with the two-fluid approximation
  `lambda(T) = lambda0/sqrt(1-(T/Tc)^4)` (labelled approximation, not
  the Mattis–Bardeen `lambda(T)`; `Delta` held at `Delta(0)`, default
  BCS `1.76*k_B*Tc`). For `hbar*omega << k_B*T` the `Rs` form reduces
  to `(1/2)*mu0^2*omega^2*lambda^3*sigma_n * (Delta/(k_B*T)) *
  exp(-Delta/(k_B*T)) * 2*ln(C1*k_B*T/(hbar*omega))`,
  `C1 = 4/exp(gamma) ~= 2.246` — that bracket is the
  convention-dependent factor; the `sinh*K0` form is evaluated because
  it stays valid when `k_B*T <= hbar*omega`. Thermal quasiparticles
  only: `Rs` is a floor, with no residual/TLS/vortex loss.
- **TLS loss budget**: `1/Q_TLS = sum_i p_i * tan_delta_i` over named
  channels (participation `p_i`, loss tangent `tan_delta_i`, optional
  low/high range propagated as a worst-case interval), per-channel
  share of `1/Q`, dominant channel, and `T1` limit `Q_TLS/(2*pi*f)`
  (anchor: `p=1e-3, tan_delta=1e-3` → `Q=1e6`). Participations are
  inputs from an EM/EPR extraction, not computed here.
- **Materials table**: Al/Nb/Ta/TiN/NbTiN typical thin-film `Tc` (with
  range), `Delta` as both the BCS estimate `1.76*k_B*Tc` (labelled)
  and a literature film range, effective (dirty-limit) `lambda` range,
  and a derived `Lk_sq` range `mu0*lambda*coth(t_ref/lambda)` at a
  stated reference thickness (100 nm for Al/Nb/Ta, 20 nm for
  TiN/NbTiN), each with a provenance string. Film values are
  process-dependent ranges, not design values.

## Validity ranges

| Calculator | Valid | Warning | Invalid (`valid: false`, exit 1) |
|---|---|---|---|
| JPA | `0 <= rho < 1`, peak gain > 3 dB for bandwidth | `kappa_int > 0` (noise above quantum limit); `rho >= 0.95` saturation risk, no P1dB without a Kerr input; peak gain ≤ 3 dB → bandwidth undefined | `rho >= 1` (at/above parametric-oscillation threshold; no gain quoted) |
| Conversion | any `C >= 0`, extraction in (0, 1] | `C > 1` past impedance matching (eta falls as C grows); extraction < 1 caps eta; `g = 0` → no bandwidth/noise | — (bad inputs are `ValueError`, CLI exit 2) |
| SQUID | `EJ/EC >> 1`, `|d| < 1` | `EJ/EC < 10` perturbative f01 inaccurate; symmetric half-flux cusp → `df01/dPhi` undefined | `EJ/EC <= 1/8`: f01 withheld |
| Squeezing | `r >= 0`, `G >= 1` for the Caves bound | `r > 1.5` loss sensitivity dominates (loss not modelled); `G < 1` bound not applicable | claimed `n_add` below Caves bound |
| Kinetic inductance | any `lambda, t > 0`; `alpha_k` needs width + geometric parameters | thin approx deviates > 10% from general form (general form used); `alpha_k > 0.5` kinetic-dominated, nonlinear/temperature sensitivity not modelled; missing width/geometry → sheet/`Lk'` only | — (inconsistent geometric inputs are `ValueError`, CLI exit 2) |
| Mattis–Bardeen | `T < Tc`, `h*f < 2*Delta`, ideally `T/Tc << 0.5`, `hbar*omega << Delta` | `T/Tc > 0.5`; `h*f/(2*Delta) > 0.25`; `Delta/(k_B*T) < 5`; `Rs/Xs > 0.1`; `Rs` underflow → use `rs_log10_ohm` | `T >= Tc` (Rs/Xs withheld); `h*f >= 2*Delta` pair-breaking (Rs withheld, Xs retained) |
| TLS budget | `p_i` in [0, 1], `tan_delta >= 0`, low ≤ high | participations sum > 1 (double counting?); nominal outside stated range; `1/Q = 0` → Q/T1 not quoted as infinite | — (bad channels are `ValueError`, CLI exit 2) |
| Materials | Al/Nb/Ta/TiN/NbTiN (aliases accepted) | always: process-dependent ranges, measure the actual film | — (unknown name is `ValueError`, CLI exit 2) |

## CLI examples

```bash
textlayout theory jpa --f-ghz 6 --kappa-ext-mhz 50 --rho 0.9 --json
textlayout theory convert --g-mhz 5 --kappa-a-mhz 10 --kappa-b-mhz 10 --json
textlayout theory squid --ic-ua 0.03 --ec-mhz 250 --flux-ratio 0.25 --json
textlayout theory squeeze --r 0.5 --gain-db 20 --f-ghz 6 --json
textlayout theory kinetic --lambda-nm 50 --thickness-nm 100 --width-um 10 --z0-ohm 50 --epsilon-eff 6.5 --f-geo-ghz 6 --json
textlayout theory mattis-bardeen --f-ghz 6 --temperature-k 1 --tc-k 9.25 --lambda-nm 90 --resistivity-uohm-cm 10 --json
textlayout theory tls --channel bulk:1e-3:1e-3 --channel interfaces:2e-3:1e-3:5e-4:2e-3 --f-ghz 5 --json
textlayout theory material --name Ta --json
```

Exit codes: `0` valid result, `1` result printed but model invalid
(above-threshold JPA, f01 withheld, below-Caves claim, Mattis–Bardeen
at/above `Tc` or the pair-breaking edge), `2` invalid input.
`--json` emits the evidence-style dict (`schema`, `valid`, `values`,
`assumptions`, `warnings`, `references`).
