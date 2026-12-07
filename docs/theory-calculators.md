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

The prose companions are chapters 12–22 of the theory-foundation notes
(goal files, outside this repo:
`~/workspace/goals/text-to-layout-q1/files/theory-foundation/`). Those
filenames below are cited in each result's `references`. Chapter 20
(parasitic inductance) is the companion to the series-inductance
transmon model (in `src/textlayout/quantum/transmon_prediction.py`),
the resonator / mutual-inductance / packaging calculators, the SQUID
loop-inductance gate, and the TWPA per-cell series inductance.
Chapter 21 (multi-channel loss budget) is the companion to
`loss_budget`: every channel is a range with provenance and a
measurement status, and the total Q / T1 is an interval plus a seeded
Monte Carlo distribution — never a single predicted number.
Chapter 22 (kappa / ZZ / CR design checks and frequency-collision
yield) is the companion to `purcell_filter_kappa`, `zz_rate`,
`tunable_coupler_gtilde`, `coupler_g_from_capacitance`,
`cross_resonance_rate`, and the `chip yield-curve` sweep: kappa is a
function of frequency, ZZ/CR are functions of detuning, and yield is a
function of junction spread — none of them is a constant.

| Calculator | CLI | Theory chapter | Key references |
|---|---|---|---|
| `jpa_gain` | `theory jpa` | `12-parametric-amplification-jpa.md` | Yurke & Buks 2006; Castellanos-Beltran & Lehnert 2007; Bergeal et al. 2010 |
| `conversion_efficiency` | `theory convert` | `13-frequency-conversion.md` | Clerk et al. 2010; Andrews et al. 2014 |
| `squeezing_noise_budget` | `theory squeeze` | `15-squeezing-input-output-floquet.md` | Caves 1982; Clerk et al. 2010 |
| `squid_flux_modulation`, `flux_quantum_wb`, `ab_phase_rad` | `theory squid` | `14-aharonov-bohm-flux.md` (see also existing `03-josephson-transmon.md`) | Koch et al. 2007; Schreier et al. 2008 |
| `kinetic_inductance` | `theory kinetic` | `16-cpw-low-temperature.md`, `17-materials-effects.md` | Tinkham 2004; Zmuidzinas 2012; Annunziata et al. 2010 |
| `mattis_bardeen` | `theory mattis-bardeen` | `16-cpw-low-temperature.md`, `17-materials-effects.md` | Mattis & Bardeen 1958; Zmuidzinas 2012 |
| `tls_loss_budget` | `theory tls` | `17-materials-effects.md`, `16-cpw-low-temperature.md` | McRae et al. 2020; Muller et al. 2019 |
| `loss_budget` | `theory loss-budget` | `21-multi-channel-loss-budget.md` | Martinis et al. 2005; Wenner et al. 2011; McRae et al. 2020; Burnett et al. 2019; JCGM 100:2008 (GUM) |
| `material_properties` | `theory material` | `17-materials-effects.md`, `16-cpw-low-temperature.md` | Tinkham 2004; McRae et al. 2020; Place et al. 2021 |
| `transmon_spectrum_series_l`, `joint_ls_diagnosis` | `theory transmon`, `theory ls-diagnosis` | `20-parasitic-inductance.md` (§1, §2, §7 S1) | Kim et al. 2024; Willsch et al. 2024; Koch et al. 2007 |
| `series_inductance_shift`, `resonator_parasitic_budget` | `theory series-shift`, `theory resonator` | `20-parasitic-inductance.md` (§3, §7 S2) | ch. 16 §8 (same energy-fraction form) |
| `mutual_inductance_bound`, `flux_crosstalk` | `theory mutual` (bound only) | `20-parasitic-inductance.md` (§4, §7 S3) | crosstalk-correction work cited in ch. 20 |
| `wirebond_inductance`, `airbridge_inductance` | `theory wirebond`, `theory airbridge` | `20-parasitic-inductance.md` (§5, §7 S4) | Jin et al.; Berlitz et al. 2025 |
| `twpa_gain`, `twpa_phase_match` (`l_series_ph`) | `theory twpa`, `theory twpa-phase-match` | `18-jtwpa-kerr-reversal-balanced.md`, `20-parasitic-inductance.md` (§7 S1) | Bell & Samolov 2015; Bell 2025 |
| `asymmetric_squid_kerr` | `theory twpa-kerr` | `18-jtwpa-kerr-reversal-balanced.md` | Bell & Samolov 2015; Bell 2025 |
| `snail_kerr` | `theory twpa-snail` | `18-jtwpa-kerr-reversal-balanced.md` | Ranadive et al. 2022 |
| `twpa_gain` | `theory twpa` | `18-jtwpa-kerr-reversal-balanced.md` | Bell & Samolov 2015; Bell 2025; Ranadive et al. 2022 |
| `twpa_phase_match` | `theory twpa-phase-match` | `18-jtwpa-kerr-reversal-balanced.md` | Bell & Samolov 2015; Bell 2025 |
| `balanced_twpa` | `theory twpa-balanced` | `18-jtwpa-kerr-reversal-balanced.md` | Klimovich et al. 2026 (**preprint**); Longden et al. 2024 |
| `purcell_filter_kappa`, `filter_suppression` | `theory kappa` | `22-kappa-zz-cr-collision-yield.md` (see also `10-readout-gates-zz-cr.md`) | Sete et al. 2015; Jeffrey et al. 2014 |
| `zz_rate` | `theory zz` | `22-kappa-zz-cr-collision-yield.md` (see also `10-readout-gates-zz-cr.md`) | Krantz et al. 2019 |
| `tunable_coupler_gtilde`, `coupler_zero_crossing` | `theory coupler` | `22-kappa-zz-cr-collision-yield.md` | Yan et al. 2018; DiCarlo et al. 2009 |
| `coupler_g_from_capacitance` | `theory coupler-cap` | `22-kappa-zz-cr-collision-yield.md` | Yan et al. 2018 |
| `cross_resonance_rate` | `theory cr` | `22-kappa-zz-cr-collision-yield.md` (see also `10-readout-gates-zz-cr.md`) | Chow et al. 2011; Krantz et al. 2019 |
| `transmon_freq_sigma_mhz` | (library; feeds `chip yield-curve`) | `22-kappa-zz-cr-collision-yield.md` | Kreikebaum et al. 2020 |
| `pair_collision_probability`, `yield_vs_spread`, `sigma_for_target_yield` | `chip yield-curve` | `22-kappa-zz-cr-collision-yield.md` | Krantz et al. 2019; Kreikebaum et al. 2020 |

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
- **Series-inductance transmon (ch. 20 S1)**:
  `transmon_spectrum_series_l(E_J, E_C, L_s)` diagonalises
  `H = 4*E_C*n^2 + U_eff(phi)` in the charge basis, where `U_eff` is the
  adiabatically eliminated potential `min_{phi_J}[-E_J*cos(phi_J) +
  (1/2)*E_L*(phi-phi_J)^2]` (4096-point grid, Fourier harmonics adapted
  8→64 until α converges within 1 MHz — near `E_J/E_L ~ 0.8` eight
  harmonics corrupt α, even its sign: +44 MHz vs the converged −9.01 MHz
  at `E_J` = 40, `E_C` = 0.05 GHz, `L_s` = 3269 pH; the spectrum is refused
  if no count up to 64 converges).
  `E_L/h = 163.4615/L_s[nH]` GHz, `E_J2 ~= E_J^2/(4*E_L)`,
  `alpha ~= -E_C*(1-12r)` and `df01/f01 ~= -(1/2)*L_s/L_J` to first order
  with `r = E_J/(4*E_L)`. `L_s = 0` reproduces the ideal-cosine spectrum
  exactly (ch. 03 anchor: `E_J` = 15, `E_C` = 0.25 GHz → `f01` = 5.2142
  GHz, `alpha` = -282.9 MHz). Default `L_s` is 0; a nonzero `L_s` needs
  a declared source (`measured` / `magnetostatic` / `fitted`) and is
  never silently fitted. `joint_ls_diagnosis` solves for `L_s*(alpha)`
  and `L_s*(f01)` independently and rejects the fit when their ratio
  exceeds 2 or either has no root ("series-inductance-cannot-explain").
  WM1 verdict: at the physical `L_s` = 10 pH, alpha RMS 8.11% → 7.91%
  and f01 RMS 3.58% → 3.55% — series inductance is real but only
  ~0.2–0.3%, and does NOT explain the ~10% gap (fitting it would need
  300–470 pH, 30–47x measured, with `L_s*(f01)/L_s*(alpha)` ~ 2.9).
- **Series-inductance shift / resonator budget (ch. 20 S2)**:
  `df0/f0 = -(1/2)*L_s/L_tot`, `dZ0/Z0 = +(1/2)*L_s/L_tot`, first-order
  only for `L_s/L_tot < 0.1` (anchor: 6 GHz λ/4, `L_tot` = 2.085 nH;
  100 pH → -2.40% / -144 MHz, 10 pH → -0.24% / -14 MHz). The budget
  keeps geometric, kinetic, distributed-parasitic, and lumped-series
  terms separate: `L_tot = L_geo + L_k + L_par' + L_s`,
  `f0_corr = f_geo*sqrt(L_geo/L_tot)`,
  `Z0_corr = Z0_geo*sqrt(L_tot/L_geo)` (anchor: 2.085 + 0.054 + 0.042 +
  0.100 nH → 5.736 GHz, -4.4%). Above the 0.1 lumped ratio the
  corrected values are withheld.
- **Mutual inductance / flux crosstalk (ch. 20 S3)**:
  `M ~= (mu0*l/(2*pi))*[ln(2*l/d) - 1]` is an **unshielded upper
  bound**, not a design value (anchor: 1 mm wires, d = 50/100/200/500 um
  → 538/399/261/77 pH; a CPW ground plane shields flux strongly, so the
  real `M` is far smaller). `l/d <= e/2` returns `valid=False` with the
  bound withheld — the bracket `ln(2l/d) - 1` is non-positive there, so
  the formula would report a negative "upper bound". `flux_crosstalk` evaluates
  `Phi_ext = M*i + Phi_os` from an EM-extracted `M` matrix and reports
  the off-diagonal crosstalk ratios `M_ij/M_jj`.
- **Wirebond / airbridge (ch. 20 S4)**: wirebond ~1 nH/mm per bond
  (`n` parallel bonds divide by `n`; 1 mm → 1 nH, `omega*L` ~ 38 ohm
  at 6 GHz — not a short); a bond near a flux-tunable device flags the
  parasitic RF-SQUID risk (Berlitz et al. 2025). Airbridge ~0.5 pH/um
  (120 um → ~60 pH, `omega*L` ~ 2.3 ohm at 6 GHz). Both enter feedline /
  slotline models, never the qubit Hamiltonian.
- **TWPA series inductance (ch. 20 S1)**: `twpa_gain` /
  `twpa_phase_match` take a per-cell `l_series_ph`; the cell inductance
  becomes `L_cell = L_snail + L_s` with `L_snail = L0/D` at the
  operating flux, shifting every `k` and lowering the plasma edge.
  `L_s = 0` reproduces the Bell 2015 anchor exactly (600 cells,
  21.5 dB at 3.6 GHz). `L_s` above 10% of `L_snail` warns.
- **SQUID loop inductance (ch. 20 S1)**: `squid_flux_modulation` takes
  `--loop-inductance-ph`; `beta_L = 2*pi*L_loop*Ic_total/Phi0` gates the
  result (`beta_L > 0.1` warns, `beta_L >= 1` is hysteretic and
  `f01`/`df01/dPhi` are withheld).
- **TWPA Kerr (asymmetric SQUID)**: unit current–phase relation
  `I(phi) = I_js0*[r/2 + 2*cos(2*pi*Phi/Phi0)]*phi
  - I_js0*[r/48 + (1/3)*cos(2*pi*Phi/Phi0)]*phi^3`. The cubic
  coefficient is the Kerr sign/size: for `r = 6` it is
  +0.458/+0.228/+0.002/−0.071/−0.192/−0.208 at
  `Phi/Phi0 = 0/0.2/0.31/0.35/0.45/0.5`, vanishing at 0.3112
  (paper: "Φ > 0.31 Φ₀"). `Z0 = sqrt(L_cell/C_gnd)` with
  `L_cell = phi0/(I_js0 * linear_coeff)`; the Z0 ratio vs zero flux is
  2.13/2.21/2.24 at 0.45/0.475/0.5 (Bell 2025 measured 22 Ω → 50 Ω,
  ratio 2.27).
- **TWPA Kerr (SNAIL)**: steady state `phi*` of
  `I(phi) = r*I0*sin(phi) + I0*sin((phi-phi_ext)/3)`, expansion
  `I/I0 ~= alpha_tilde*phi - beta_tilde*phi^2 - gamma_tilde*phi^3`,
  `hbar*g3 = beta_tilde/(3*alpha_tilde)*sqrt(E_C*hbar*omega0)`,
  `hbar*g4 = gamma_tilde/(2*alpha_tilde)*E_C`. Ranadive parameters
  (`r = 0.07`, `I0 = 2.19 µA`, `Cg = 250 fF`): `g4/2pi = +1.7 MHz` at
  zero flux, `−0.8 MHz` at half flux, with `g3 = 0` at both points.
  `gamma_tilde` uses the derivative-consistent cos form, not the sin
  printed in the paper's eq. (15) (same sign, ~2× value difference).
  Branch rule: `phi*` is the lowest-Josephson-energy stable minimum
  in one 6π period; for `r > ~1/3` several stable minima can coexist
  (e.g. three at `r = 0.7`, flux 0.45–0.55), and the result then warns
  and lists all of them in `stable_equilibria_rad` — the first root
  in scan order would be a metastable branch with different g3/g4
  (and would break the odd/even flux symmetry of g3/g4).
- **TWPA coupled-mode gain**: degenerate 4WM, slow envelope +
  undepleted pump, lossless, single idler mode.
  `G = |cosh(g*z) - i*(kappa/(2*g))*sinh(g*z)|^2`,
  `g = sqrt(kappa_s*kappa_i - (kappa/2)^2)`,
  `kappa = -Delta_k + 2*alpha_p - alpha_s - alpha_i`, with dispersion
  `k(omega)` per cell `= omega*sqrt(L0*C_gnd)/sqrt(D - omega^2*L0*C_js*(r/2+2))`
  and the **gamma-free ratio method**: `alpha_s/alpha_p =
  2*(k_s/k_p)^3*(omega_p/omega_s)^2` (and likewise for the idler), so
  `gamma` cancels and the pump enters only as a signed `alpha_p`
  (rad/cell) or the measured `theta_NL = alpha_p*n_cells` (negative
  for inverse Kerr). At phase match (`kappa = 0`) `g = P*|alpha_p|`
  with the Bell eq. (5) prefactor `P`, and `G = cosh^2(P*theta_NL)`.
  Anchors: Bell 2015 (`r = 6`, flux 0.45, pump 6.5 GHz, 600 cells,
  `alpha_p = −0.00643` rad/cell) gives `Delta_k*a = +0.0173`,
  `alpha_nl/alpha_p = +2.69`, `kappa = 0` at 3.6/9.4 GHz and 21.5 dB;
  Bell 2025 (fitted params, pump 6 GHz, `P = 0.925`) gives JTWPA A
  18.9 dB phase-matched / 18.4 dB full model (measured ~20 dB) and
  JTWPA B 11.0 dB / 9.4 dB (measured ~20 dB — open discrepancy, see
  below). **Bell 2015 γ warning:** substituting SI units into the
  printed γ (eq. (2)/App. A) gives γ ~ −2.2e19 and
  `alpha_p*a ~ 1e27` rad/cell — a units/normalisation ambiguity the
  paper does not resolve; no absolute `alpha_p` is ever derived from γ
  here. Bell 2025 eq. (8) as printed gives α_{s,i} ∝ k_{s,i}²k_p²,
  whose ratio to α_p is not dimensionless; the Bell 2015 App. A form
  (k³) is used and the 2025 print form is treated as a typo.
- **TWPA phase matching**: `twpa_phase_match` scans `f_signal` in
  `(0, 2*f_pump)`, bisects sign changes of `kappa`, and quotes the
  gain at each root (Bell 2015 anchor above: 3.6 and 9.4 GHz, both
  21.5 dB). Paired roots inside one grid interval are found by an
  extremum-aware pass (bisecting `kappa'` in same-sign intervals);
  near-pump and tail roots by geometric refinement; a pump above the
  plasma edge makes the result invalid. No roots exist when the Kerr
  sign cannot cancel `Delta_k > 0` — stated as a resolution-limited
  search, not a proof of absence.
- **Balanced TWPA**: arm amplitude ratio `r = 1 + eta`, phase error
  `epsilon`: leakage `P_leak/P_desired =
  |1 - r*exp(i*epsilon)|^2/|1 + r*exp(i*epsilon)|^2 ~=
  (eta^2 + epsilon^2)/4` (Klimovich eq. (25)); ripple suppression
  `R_n = |cos((2n+1)*delta/2)/cos(delta/2)|` (eq. (33)). Anchors:
  `epsilon = 5/10/20/35°` (eta = 0) → leakage −27.2/−21.2/−15.2/−10.3 dB
  (measured image rejection ~−15 dB corresponds to effective
  `epsilon ~ 20°`); `R_1 = 0.992/0.970/0.879/0.638`. Leakage below
  −20 dB is flagged: the back-to-back hybrid baseline caps measured
  rejection. Klimovich et al. is an **arXiv preprint (2026-10-16),
  not peer-reviewed** — cite it as such.
- **Purcell / filter**: `Gamma_P = kappa_eff*(g/Delta)^2`,
  `T1_Purcell = Delta^2/(kappa_eff*g^2)`; with a filter resonator at
  `f_filter` the suppression is
  `S = (kappa_f/2)^2/((f_filter - f_qubit)^2 + (kappa_f/2)^2)` and
  `kappa_eff = kappa*S`. Anchors: no filter, `kappa/2pi = 5 MHz`,
  `g/2pi = 100 MHz`, `Delta/2pi = 1 GHz` → `T1 = 3.183 us`; filter at
  the readout frequency, `kappa_f/2pi = 50 MHz` → `S = 6.246e-4`
  (−32.04 dB), `kappa_eff = 3123 Hz`, `T1 = 5.096 ms`.
- **ZZ**: `zeta = 2*g^2*(1/(Delta - alpha2) - 1/(Delta + alpha1))`.
  Anchor: `g = 15`, `Delta = -300`, `alpha = (-250, -230)` MHz →
  `zeta/2pi = -5.61 MHz` (ch. 10 §5). The straddling regime
  (the two denominators `Delta - alpha2` and `Delta + alpha1` have
  opposite signs, i.e. `Delta` sits between the |20>/|02> resonances)
  only flags that the terms add rather than partly cancel — it does
  not imply small `|zeta|`.
- **Tunable coupler**: Yan Eq. (2)
  `g_tilde = g1*g2/Delta + g12` with `1/Delta` the harmonic mean of the
  two `Delta_j = f_qj - f_c < 0`, plus Lamb shifts
  `f_qj + g_j^2/Delta_j`; zero crossing by scan + bisection. Anchor:
  `g1 = g2 = 79.8`, `g12 = 2.87` MHz, qubits 4 GHz, coupler 5 GHz →
  `g_tilde = -3.498 MHz` (catalog exact diagonalization −3.51 MHz),
  Eq. (2) crossing 6.219 GHz — the catalog sim puts it beyond 8 GHz,
  so the crossing is a **first estimate, not a prediction**.
  Yan Eqs. (3)–(5) give the same couplings from capacitances; set B
  anchors `g1 = 75.59`, `g12 = 5.18`, Eq. (5) `g_tilde = -1.39` MHz.
- **Cross-resonance**: `Omega_ZX/Omega_d = -(g/Delta)*alpha/(Delta+alpha)`,
  gate time `1/(4*|Omega_ZX|)`, `n_crit = (Delta/2g)^2`. Anchor:
  `g = 3`, `Delta = -150`, `alpha = -300`, drive 80 MHz → ratio
  −0.01333, `Omega_ZX/2pi = -1.067` MHz, gate 234.4 ns,
  `n_crit = 625`.
- **Spread → yield**: `transmon_freq_sigma_mhz` propagates Ic/C spreads
  through `f01 ~= sqrt(8*EJ*EC) - EC` by central differences; Ic-only
  closed form `sigma_f = (f01 + EC)/2 * sigma_Ic/Ic` (anchor: 30 nA,
  100 fF, 5% Ic spread → ~120 MHz). `pair_collision_probability` is the
  closed-form two-qubit collision probability (anchor: spacing 200,
  sigma 50, min detuning 30 MHz → 0.007533); `yield_vs_spread` sweeps
  `run_chip_collision_yield` over sigma and `sigma_for_target_yield`
  reads a spread budget off the curve (worked pair: 500 MHz spacing,
  99% yield at ~65 MHz sigma; the 150 MHz point is dominated by the
  two-photon channel, not qubit–qubit).

## Worked example

`examples/theory/twpa-bell2025-jtwpa-a/` reproduces Bell 2025's
gain with the analytic calculator (JTWPA A 18.39 dB full model vs ~20 dB
measured; JTWPA B 9.38 dB vs ~20 dB measured — open discrepancy) and
documents the WRspice transient attempt that did **not** reproduce the
full 865-cell device (short-chain runs only, silent aborts at N ≥ 90 /
40 ns, single-loop deck fails the θ_NL calibration). It is deliberately
**not** listed in `examples/EVIDENCE.md` or the evidence manifest: that
index covers layout packets (`benchmarks/`, `showcase/`,
`acceptance/`, `solver_benchmarks/`), each of which must carry a
`layout.json` / canonical solver record, and this theory reproduction
has no layout and no solver-canonical gain record — inventing either
to earn a verdict would be fabrication. Its comparison table and
verdict-in-words (**PARTIAL**: A within 1.6 dB, B discrepant, WRspice
full-device run not achieved) live in the example's own README and
`results.json`. The follow-up is
JosephsonCircuits.jl (queued integration #046): harmonic balance gives
gain directly in the frequency domain and is the tool that would test
the JTWPA B discrepancy. It is not implemented here.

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
| Series-L transmon | `L_s = 0` ideal cosine; `r < 0.02` truncated-`E_J2` regime; adiabatic ratio > 10 | `r >= 0.02` (full `U_eff` used, truncated model invalid); `L_s` > 100 pH (> 10x measured 10 ± 1 pH); `fitted` source labelled | adiabatic ratio ≤ 10 (needs full 2D diagonalisation, `ValueError`, CLI exit 2); `L_s` without a declared source (CLI exit 2) |
| Series-inductance shift / resonator budget | `L_s/L_tot < 0.1` | lumped term approaching 0.1 | `L_s/L_tot >= 0.1` (shifted/corrected values withheld, `valid: false`, exit 1) |
| Mutual-inductance bound | any `l > d` | `l/d < 10` (formula assumption weak); always: unshielded upper bound, not a design value; `l/d <= e/2` is invalid (bracket non-positive, bound withheld) | — (bad inputs are `ValueError`, CLI exit 2) |
| Flux crosstalk | square symmetric `M`, positive self-inductances | largest off-diagonal ratio > 1% (correction matrix required) | — (bad inputs are `ValueError`; library-only, no CLI) |
| Wirebond / airbridge | any length > 0 | `omega*L > 10 ohm` (wirebond: not a short) / `> 5 ohm` (airbridge: no longer a good short); bond near a flux-tunable device (parasitic RF-SQUID risk) | — (bad inputs are `ValueError`, CLI exit 2) |
| TWPA (`l_series_ph`) | `L_s >= 0` | `L_s > 10%` of `L_snail` at the operating flux | — (bad inputs are `ValueError`, CLI exit 2) |
| SQUID loop inductance | `beta_L << 1` | `beta_L > 0.1` (modulation depth overestimated) | `beta_L >= 1` (hysteretic; `f01`/`df01/dPhi` withheld, `valid: false`, exit 1) |
| TWPA Kerr (SQUID) | `r > 0`, `D = r/2 + 2*cos(2*pi*Phi/Phi0) > 0` | `r > 16`: cubic never vanishes, no Kerr reversal by flux; missing `i_js0_ua`/`c_gnd_ff` → Z0 not quoted (ratio only) | `D <= 0`: cell inductance not positive, Z0 withheld |
| TWPA Kerr (SNAIL) | `0 < r < 1`, `alpha_tilde > 0` | `beta_tilde ~= 0`: g3 vanishes (Kerr-maximum / g3-free point at half flux); `r > ~1/3`: several stable minima can coexist — the lowest-energy branch is reported, the others listed in `stable_equilibria_rad` with a warning | no stable steady state `phi*` found, or `alpha_tilde <= 0`: g3/g4 withheld |
| TWPA gain | `f_idler = 2*f_pump - f_signal > 0`, dispersion denominator > 0, prefactor radicand ≥ 0 | wrong Kerr sign (cannot phase-match); `g^2 < 0` oscillatory-in-length regime (outside the lobes); `|theta_NL| > 5` undepleted-pump assumption strained; near-pump gain is quadratic in length | at/above the plasma edge or prefactor radicand < 0: no gain quoted |
| TWPA phase match | same dispersion domain as TWPA gain | no roots: Kerr sign/magnitude cannot cancel `Delta_k > 0` (search covers (0.001, 1.999)·f_pump at the stated grid spacing, with extremum-aware refinement of same-sign intervals for paired roots and geometric refinement toward the pump and both endpoints; the diagnostic is resolution-limited, not a proof of absence) | formal κ = 0 roots outside the coupling-prefactor domain are reported in the warnings, never as points | pump above the plasma edge (or no kappa evaluable anywhere): `valid=False` with the dispersion diagnostic, not "no roots" |
| Balanced TWPA | any `eta > -1`, any phase imbalance | `|epsilon| > 35°` or `|eta| > 0.2`: small-error approximation unreliable (use exact ratio); leakage < −20 dB: hybrid baseline caps measured rejection | — (bad inputs are `ValueError`, CLI exit 2) |
| Purcell / filter | dispersive `|g/Delta| <= 0.1`; filter detuned from the qubit by `>= 10*kappa_f/2` | `|g/Delta|` in (0.1, 0.25]: order-of-magnitude only; filter near the qubit (`S` not << 1) | `|g/Delta| > 0.25` or `Delta = 0`: Purcell formula withheld (`valid: false`, exit 1) |
| ZZ | `|g/Delta| <= 0.1`; denominators `>= 5|g|` from the \|20>/\|02> resonances | straddling regime; `|zeta|` above the 50 kHz default limit (a design failure, not a model failure) | `Delta` on a \|20>/\|02> resonance or `|g/Delta| > 0.25`: `valid: false`, exit 1 |
| Tunable coupler | coupler above both qubits (`Delta_j < 0`), dispersive `g_j << |Delta_j|` | Eq. (2) crossing is a first estimate — exact diagonalization shifts it (catalog set B: 6.2 vs > 8 GHz) | search range below the qubits (`ValueError`, CLI exit 2); no crossing in range (`f_c_off_hz = null`, `valid: false`, exit 1) |
| Cross-resonance | `|g/Delta| <= 0.1`, drive `<< |Delta|` | drive `> 10%` of `|Delta|`: strong-drive corrections unmodelled | `Delta = 0` or `alpha = -Delta` (denominator zero): `valid: false`, exit 1 |
| Spread → yield | `EJ/EC >= 20` (transmon approximation); independent Gaussian spreads | Ic/C correlation unmodelled (independent-input bound); wafer-common correlation must be folded into `freq_sigma_mhz` upstream | `EJ/EC < 20`: spread propagation refused (`ValueError`, CLI exit 2) |

## CLI examples

```bash
textlayout theory jpa --f-ghz 6 --kappa-ext-mhz 50 --rho 0.9 --json
textlayout theory convert --g-mhz 5 --kappa-a-mhz 10 --kappa-b-mhz 10 --json
textlayout theory squid --ic-ua 0.03 --ec-mhz 250 --flux-ratio 0.25 --json
textlayout theory squeeze --r 0.5 --gain-db 20 --f-ghz 6 --json
textlayout theory kinetic --lambda-nm 50 --thickness-nm 100 --width-um 10 --z0-ohm 50 --epsilon-eff 6.5 --f-geo-ghz 6 --json
textlayout theory mattis-bardeen --f-ghz 6 --temperature-k 1 --tc-k 9.25 --lambda-nm 90 --resistivity-uohm-cm 10 --json
textlayout theory tls --channel bulk:1e-3:1e-3 --channel interfaces:2e-3:1e-3:5e-4:2e-3 --f-ghz 5 --json
textlayout theory loss-budget --channel MS:tls:2e-4,3e-4,5e-4:5e-4,1e-3,2e-3:assumed:"ch. 17 §3 pick" --channel quasiparticle:rate:1e-7,1e-6,1e-5:unmeasured:Catelani --f-ghz 5 --json
textlayout theory loss-budget --channels-file examples/theory/loss-budget-ch21-worked-example.json --json
textlayout theory material --name Ta --json
textlayout theory twpa-kerr --r 6 --flux-ratio 0.45 --i-ua 1 --cgnd-ff 50 --json
textlayout theory twpa-snail --r 0.07 --i0-ua 2.19 --cg-ff 250 --flux-ratio 0.5 --json
textlayout theory twpa --r 6 --flux-ratio 0.45 --i-ua 1 --cgnd-ff 50 --cjs-ff 50 --f-pump-ghz 6.5 --f-signal-ghz 3.6 --n-cells 600 --alpha-p-per-cell -0.00643 --json
textlayout theory twpa --r 6.2 --flux-ratio 0.475 --i-ua 1.25 --cgnd-ff 115 --cjs-ff 45 --f-pump-ghz 6 --f-signal-ghz 4 --n-cells 865 --theta-nl -3.1 --json
textlayout theory twpa-phase-match --r 6 --flux-ratio 0.45 --i-ua 1 --cgnd-ff 50 --cjs-ff 50 --f-pump-ghz 6.5 --alpha-p-per-cell -0.00643 --n-cells 600 --json
textlayout theory twpa-balanced --eta 0 --epsilon-deg 20 --json
textlayout theory transmon --ej-ghz 15 --ec-ghz 0.25 --ls-ph 10 --ls-source measured --json
textlayout theory ls-diagnosis --ej-ghz 16.876 --ec-ghz 0.1562 --f01-meas-ghz 4.216 --alpha-meas-mhz -153 --json
textlayout theory series-shift --ls-ph 100 --l-tot-nh 2.085 --f-ghz 6 --json
textlayout theory resonator --f-ghz 6 --l-geo-nh 2.085 --l-kinetic-ph 54.1 --l-parasitic-ph 42.4 --l-series-ph 100 --z0-ohm 50 --json
textlayout theory mutual --length-mm 1 --spacing-um 100 --json
textlayout theory wirebond --length-mm 1 --f-ghz 6 --json
textlayout theory airbridge --length-um 120 --f-ghz 6 --json
textlayout theory squid --ic-ua 0.03 --ec-mhz 250 --flux-ratio 0.25 --loop-inductance-ph 100 --json
textlayout theory twpa --r 6 --flux-ratio 0.45 --i-ua 1 --cgnd-ff 50 --cjs-ff 50 --f-pump-ghz 6.5 --f-signal-ghz 3.6 --n-cells 600 --alpha-p-per-cell -0.00643 --l-series-ph 10 --json
textlayout theory kappa --fq-ghz 5 --fr-ghz 6 --kappa-mhz 5 --g-mhz 100 --ff-ghz 6 --kappa-f-mhz 50 --json
textlayout theory zz --g-mhz 15 --delta-mhz -300 --alpha1-mhz -250 --alpha2-mhz -230 --json
textlayout theory coupler --g1-mhz 79.8 --g2-mhz 79.8 --g12-mhz 2.87 --fq1-ghz 4 --fq2-ghz 4 --fc-ghz 5 --find-off --json
textlayout theory coupler-cap --c1-ff 70 --c2-ff 72 --cc-ff 200 --c1c-ff 4 --c2c-ff 4.2 --c12-ff 0.1 --fq1-ghz 4 --fq2-ghz 4 --fc-ghz 5 --json
textlayout theory cr --g-mhz 3 --delta-mhz -150 --alpha-mhz -300 --drive-mhz 80 --json
textlayout chip yield-curve examples/theory/yield-curve-2q-pair/lattice.json --sigmas 0,10,50,150 --n-samples 2000 --out examples/theory/yield-curve-2q-pair
```

Exit codes: `0` valid result, `1` result printed but model invalid
(above-threshold JPA, f01 withheld, below-Caves claim, Mattis–Bardeen
at/above `Tc` or the pair-breaking edge, TWPA dispersion/prefactor
outside its domain, SNAIL/asymmetric-SQUID cell inductance not
positive, series-inductance shift or resonator budget beyond the
first-order `L_s/L_tot < 0.1` regime, hysteretic SQUID `beta_L >= 1`,
loss budget with an unbounded channel loss above (no Q floor until
that channel is measured or an assumed bound is stated)),
`2` invalid input (including a series inductance given without a
declared source, and an adiabatic-check failure in the transmon
series-L model).
`--json` emits the evidence-style dict (`schema`, `valid`, `values`,
`assumptions`, `warnings`, `references`). The transmon / L_s-diagnosis
commands emit pydantic models instead (`schema_version` plus the
diagnostic fields); their exit code is `0` for a computed verdict
(including `series-inductance-cannot-explain`, which is a finding, not
a failure) and `2` for invalid input.
