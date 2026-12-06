# Analytic theory calculators

Closed-form, linearised, single-mode estimates in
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

The prose companions are chapters 12–15 of the theory-foundation notes
(goal files, outside this repo:
`~/workspace/goals/text-to-layout-q1/files/theory-foundation/`). Those
chapter files were **planned but not yet present** when this page was
written (chapters 01–11 existed); the filenames below are the planned
names cited in each result's `references`.

| Calculator | CLI | Planned chapter | Key references |
|---|---|---|---|
| `jpa_gain` | `theory jpa` | `12-jpa-parametric-amplification.md` | Yurke & Buks 2006; Castellanos-Beltran & Lehnert 2007; Bergeal et al. 2010 |
| `conversion_efficiency` | `theory convert` | `13-frequency-conversion-cooperativity.md` | Clerk et al. 2010; Andrews et al. 2014 |
| `squeezing_noise_budget` | `theory squeeze` | `14-squeezing-noise-budget.md` | Caves 1982; Clerk et al. 2010 |
| `squid_flux_modulation`, `flux_quantum_wb`, `ab_phase_rad` | `theory squid` | `15-squid-flux-modulation.md` (see also existing `03-josephson-transmon.md`) | Koch et al. 2007; Schreier et al. 2008 |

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

## Validity ranges

| Calculator | Valid | Warning | Invalid (`valid: false`, exit 1) |
|---|---|---|---|
| JPA | `0 <= rho < 1`, peak gain > 3 dB for bandwidth | `kappa_int > 0` (noise above quantum limit); `rho >= 0.95` saturation risk, no P1dB without a Kerr input; peak gain ≤ 3 dB → bandwidth undefined | `rho >= 1` (at/above parametric-oscillation threshold; no gain quoted) |
| Conversion | any `C >= 0`, extraction in (0, 1] | `C > 1` past impedance matching (eta falls as C grows); extraction < 1 caps eta; `g = 0` → no bandwidth/noise | — (bad inputs are `ValueError`, CLI exit 2) |
| SQUID | `EJ/EC >> 1`, `|d| < 1` | `EJ/EC < 10` perturbative f01 inaccurate; symmetric half-flux cusp → `df01/dPhi` undefined | `EJ/EC <= 1/8`: f01 withheld |
| Squeezing | `r >= 0`, `G >= 1` for the Caves bound | `r > 1.5` loss sensitivity dominates (loss not modelled); `G < 1` bound not applicable | claimed `n_add` below Caves bound |

## CLI examples

```bash
textlayout theory jpa --f-ghz 6 --kappa-ext-mhz 50 --rho 0.9 --json
textlayout theory convert --g-mhz 5 --kappa-a-mhz 10 --kappa-b-mhz 10 --json
textlayout theory squid --ic-ua 0.03 --ec-mhz 250 --flux-ratio 0.25 --json
textlayout theory squeeze --r 0.5 --gain-db 20 --f-ghz 6 --json
```

Exit codes: `0` valid result, `1` result printed but model invalid
(above-threshold JPA, f01 withheld, below-Caves claim), `2` invalid input.
`--json` emits the evidence-style dict (`schema`, `valid`, `values`,
`assumptions`, `warnings`, `references`).
