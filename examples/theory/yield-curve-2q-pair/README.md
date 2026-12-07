# Yield curve: two-qubit pair (worked example, ch. 22)

Two transmons, 500 MHz apart (`lattice.json`), swept over per-qubit
frequency sigma with `textlayout chip yield-curve`:

```bash
textlayout chip yield-curve examples/theory/yield-curve-2q-pair/lattice.json \
  --sigmas 0,10,50,150 --n-samples 2000 \
  --out examples/theory/yield-curve-2q-pair
```

## Result (`yield_curve.csv`)

| sigma (MHz) | collision-free yield (%) | 95% CI |
|---|---|---|
| 0 | 100.0 | 99.81–100.0 |
| 10 | 100.0 | 99.81–100.0 |
| 50 | 100.0 | 99.81–100.0 |
| 150 | 93.4 | 92.23–94.41 |

## Reading

- The 150 MHz point's 6.6% collisions split into two-photon 5.15%,
  charge-parity 1.05%, qubit–qubit 0.4%: the **two-photon channel
  dominates**, not qubit–qubit. The pair sits 500 MHz apart but only
  300 MHz from the two-photon hook (`|Δf| = |α| = 200 MHz`), and a
  `√2 × 150 = 212` MHz spread is enough to push samples over it.
- Spread budget for 99% yield, read off the curve by linear
  interpolation between the 50 and 150 MHz points: **≈ 65 MHz**.
  (The CLI's `sigma_for_90pct_yield_mhz` reports 150.0 because the
  whole swept curve clears 90% — the 99% number is the informative one
  here, and it is computed by `sigma_for_target_yield` in
  `src/textlayout/chip_lattice/monte_carlo.py`, tested in
  `tests/textlayout_suite/test_kappa_zz_cr_yield.py`.)
- Counter-example (ch. 22 §6.3): the same pair at 300 MHz spacing sits
  only 100 MHz from the two-photon hook, and yield collapses between
  10 and 50 MHz sigma. Spacing alone does not determine yield; distance
  to the nearest hook does.

## Scope

Analytic + Monte Carlo only — no EM, no measured process data. The
sigmas are sweep inputs, not a claim about any real process; see
ch. 22 §5–§6 for the Kreikebaum et al. 2020 literature anchors
(σ_Ic < 3.5% RSD wafer-scale, best 1.8% within 1×1 cm) and the
independent-spread assumption.
