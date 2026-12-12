# Worked example: Bell 2025 JTWPA gain (JTWPA A, and the JTWPA B discrepancy)

Reproduction of the gain of Bell, "Josephson Traveling-Wave Parametric
Amplifier with Inverse Kerr Phase Matching", arXiv:2507.17039 (2025, preprint) /
*Phys. Rev. Applied* **25**, 014075 (2026). Pump 6 GHz, signal 4 and
8 GHz, flux 0.475 Φ₀ (A) — the paper's Fig. 5 representative conditions
(B's Fig. 5 flux is 0.45; the B row at 0.45 is in `results.json`).

**Verdict: PARTIAL.** The analytic model reproduces JTWPA A within
1.6 dB, but JTWPA B is ~10 dB discrepant (an open discrepancy the
paper itself shows in its Fig. 6(a)), and the WRspice transient
reproduction of the full 865-cell device was **not** achieved. Nothing
here claims a WRspice gain for the full device.

## Comparison table (ours vs paper measured vs paper simulated)

"Ours" is the analytic coupled-mode calculator
(`textlayout theory twpa`, gamma-free ratio method, θ_NL-anchored;
see `docs/theory-calculators.md` and theory ch. 18). The paper's
measured and WRspice numbers are figure readings ("~20 dB", Fig. 5
solid/dotted lines, Fig. 6(a) at f_s = 4 GHz); no per-point gain table
is published, so ~1 dB reading uncertainty applies to the paper side.

| Device | f_s | Ours, full κ model | Ours, phase-matched cosh²(P·θ_NL) | Paper measured | Paper WRspice (Fig. 5, dotted) |
|---|---|---|---|---|---|
| JTWPA A (865 cells, θ_NL = −3.1 rad) | 4 GHz | **18.39 dB** | 18.92 dB | ~20 dB | ~20 dB |
| JTWPA A | 8 GHz | **18.39 dB** | 18.92 dB | ~20 dB | ~20 dB |
| JTWPA B (350 cells, θ_NL = −2.1 rad) | 4 GHz | **9.38 dB** | 11.03 dB | ~20 dB | ~20 dB |
| JTWPA B | 8 GHz | **9.38 dB** | 11.03 dB | ~20 dB | ~20 dB |

Reproduce the A row:

```bash
textlayout theory twpa --r 6.2 --flux-ratio 0.475 --i-ua 1.25 \
  --cgnd-ff 115 --cjs-ff 45 --f-pump-ghz 6 --f-signal-ghz 4 \
  --n-cells 865 --theta-nl -3.1 --json
```

Notes:

- The full model is *not* phase-matched at 4/8 GHz: with the
  design-parameter dispersion, κ_total = 1.47 rad (A) / 2.45 rad (B),
  so the full-model gain sits ~0.5 dB (A) / ~1.6 dB (B) below the
  phase-matched value. The design-parameter dispersion puts κ = 0 near
  3.7/8.3 GHz for A, not the paper's measured-Δk values of 3.1/8.1 GHz
  (Fig. 4(a)) — the analytic model uses design parameters, the paper's
  κ = 0 uses measured Δk and α_NL.
- **JTWPA B is an open discrepancy, not a modelling error on our side
  alone:** the paper's own Fig. 6(a) plots B's measured gain at
  θ_NL = 2.1 rad ~9 dB above its Eq. (6) dashed line (the same 11.0 dB
  our calculator gives). The paper attributes the excess to
  higher-order parametric products and pump depletion, mechanism
  undetermined. Do not use Eq. (6) + θ_NL as a quantitative prediction
  for the short device.

## WRspice attempt (executed, did not reproduce the device)

Solver: WRspice 4.3.24, batch mode, `.tran` 1 ps, last-10-ns Hann FFT.
Deck generator: `wrspice_deck.py` in this directory; the committed
`jtwpa_50cell.cir` is byte-identical to its output for N = 50, pump on.
All runs are logged in `results.json` (runtimes, ratios, phases).

What the deck is: one asymmetric-SQUID loop per cell (1 small JJ +
2 large JJs in series) in series along the line, Cgnd per node, flux
via a per-cell bias-line inductor (Lc = Lf = 20 pH, K = 0.9,
I_flux = 54.6 µA — assumed, not tabulated in the paper). This is an
**approximation**: Bell's unit cell contains *two* coupled SQUIDs
sharing the large-junction backbone (Fig. 1(b)), and Fig. B.1's
Lc / M / I_flux / I_pump values are not tabulated; the paper's pump is
calibrated via measured ∠S21 vs pump current, not via Pp in dBm.

Findings (all measured, not inferred):

1. **The node-voltage ratio Vout/Vin is not a gain measurement for
   these short lines.** The pump-off (passive) ratio alone is +1.51 dB
   at N = 50, and the pump-on ratio varies −0.05 to +5.07 dB with N
   (50/60/75/80/85/100) — standing-wave ripple from end mismatch
   dominates it.
2. **Differential gain at N = 50 is consistent with the analytic
   model:** pump-on minus pump-off signal ratio is +0.08 dB, vs
   +0.12 dB analytic for 50 cells. The differential cancels the
   passive ripple to first order, but at 50 cells the parametric
   signal is ~0.1 dB, at the edge of what this extraction resolves.
3. **θ_NL calibration fails for this deck.** Pump phase shift
   (out − in) is 0.2580 rad at −78 dBm vs 0.2456 rad at −110 dBm
   (linear reference): θ_NL ≈ +0.01 rad per 50 cells, vs the paper's
   −0.179 rad per 50 cells. The linear phase shift itself (0.25 rad /
   50 cells) is inconsistent with the paper's dispersion
   (kp ≈ 0.20 rad/cell → ~10 rad / 50 cells). The single-loop deck's
   cell inductance (~64 pH, parallel small+large arms) is ~3.6× smaller
   than the paper's L = L0/D (~234 pH at flux 0.475): the deck does
   not implement Bell's unit cell.
4. **Silent aborts block the full device.** N = 90 (40 ns) and N = 100
   (40 ns) abort with "Simulation aborted", no error text, no output
   file; the same N = 100 deck completes at tstop ≤ 30 ns. Runtime is
   ~35–56 s per 50–100 cells per run, so an 865-cell 40 ns run was not
   attempted on this basis.

The paper's WRspice reproduction is therefore underdetermined by the
publication as it stands. The natural follow-up is
JosephsonCircuits.jl (queued integration #046): harmonic balance gives
gain directly in the frequency domain, without the transient
standing-wave extraction problem — and it is the tool that would also
test the JTWPA B discrepancy. It is **not** implemented here.

## Open discrepancies (see also `results.json`)

- JTWPA B gain ~10 dB above the θ_NL-anchored coupled-mode model
  (paper's Fig. 6(a) shows the same excess).
- Bell 2025 Eq. (8) as printed gives α_{s,i} ∝ k_{s,i}²k_p², whose
  ratio to α_p is not dimensionless; the calculator uses the Bell 2015
  App. A form (k³). Treat the 2025 print form as a typo (unconfirmed).
- Plasma frequency from Eq. (3): 21.7 GHz vs the paper's ~30 GHz;
  Z0 at flux 0.475: 45.1 Ω from fitted parameters vs 50 Ω stated.
- WRspice full-device transient: not achieved (findings 3–4 above).
