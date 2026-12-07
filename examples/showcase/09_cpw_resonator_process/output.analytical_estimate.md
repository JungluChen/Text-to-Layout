# Analytical Estimate - QuarterWaveResonator

- Model: **Quarter-wave CPW hanger (Simons/Pozar initial model)**
- Status: **analytical** (not simulated or measured)

## Target

- `frequency_ghz`: `6.0`

## Calculated values

- `substrate_eps_r`: `11.9`
- `eps_eff`: `6.45`
- `estimated_z0_ohm`: `51.44`
- `analytical_backend`: `built-in Simons/Hilberg (install text-to-gds[rf] for scikit-rf correlation)`
- `target_frequency_ghz`: `6.0`
- `quarter_wave_length_um`: `4918.4652`

## Equations

- **CPW impedance:** `Z0 = (30*pi / sqrt(eps_eff)) * K(k')/K(k)` - k = w/(w+2g), k'=sqrt(1-k^2).
- **Effective permittivity:** `eps_eff = (1 + eps_r) / 2` - Thick-substrate quasi-static CPW.
- **Phase velocity:** `v_p = c / sqrt(eps_eff)`
- **Quarter-wave length:** `L = v_p / (4 f)` - Physical length of a λ/4 resonator at f.

## Assumptions

- Substrate eps_r = 11.9 (from technology 'gallery_p1_evaporation_optical'); baseline eps_eff = (1+eps_r)/2.
- Baseline estimate and proposed gap/length use symmetric, thick-substrate, zero-thickness, lossless CPW.

## Limitations

- Quasi-static, infinitely thick substrate, zero metal thickness, lossless.
- No universal accuracy bound is established; a matching independent comparison is required. The thick-substrate estimate omits dispersion, radiation and coupling; f0 needs EM.
