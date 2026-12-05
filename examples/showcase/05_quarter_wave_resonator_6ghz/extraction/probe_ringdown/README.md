# Probe ring-down evidence — 05 quarter-wave resonator (6 GHz)

This directory holds the committed solver outputs behind the canonical
`resonance_frequency` evidence for `05_quarter_wave_resonator_6ghz`. The
headline value is **not** extracted from S-parameters: the committed
Touchstone file (`../capacitance_input/openems_result.s2p`) is the superseded
2026-07-05 run whose 401/401 samples are NaN. The resonance is instead read
from the direct-drive probe ring-down of five GitHub Actions runs
(December 2026, openEMS 0.0.35, H2 mesh + PEC boundaries + direct drive).
`runs.json` is the machine-readable manifest for those runs.

## Files

| File | What it is |
|---|---|
| `res_ut_longq.txt` | `res_ut` voltage time series, headline run 47282151432 (10M steps / 33.355 ns, no load). The canonical recipe re-extracts f0 from this file. |
| `port_ut1_longq.txt` | Feed-line port voltage, same run — independent control probe, re-extracted at the same f0. |
| `res_ut_lossy.txt` | `res_ut`, run 47326459820 (R = 633 kΩ parallel load, 12M steps). Q = 14,190 ± ~200. |
| `res_ut_63k.txt` | `res_ut`, run 47446584658 (R = 63.3 kΩ parallel load, 6M steps). Q = 1448 ± ~5. |
| `model_longq.xml`, `model_lossy.xml`, `model_63k.xml` | The run-copy openEMS models that produced the series above (only `NumberOfTimesteps` differs from the branch models). |
| `runs.json` | Manifest: run ids, branches, commits, runtimes, published f0/SNR/Q values, the Q-calibration mapping, and the not-claimed list. |

The two 1.5M-step runs (47269412171, H2 mesh first sighting; 47446577815,
gap current probe) are reported in `runs.json` with their published values
but their probe series are not committed here — the three committed series
plus the port control already span the loss configurations and the
replication check.

## Method (what the recipe recomputes)

Tail `t > 1 ns` (after the 0.955 ns Gaussian drive ends), mean-subtracted,
8× zero-padded FFT over 3–9 GHz, parabolic peak interpolation on log
magnitude. The peak must sit inside the band (not at an edge) with
SNR ≥ 10× the band median. Headline: **6.000324 GHz, SNR 230.6×**.
Cross-checks re-extracted by the recipe: lossy 6.000327 GHz, 63.3 kΩ
6.000247 GHz, port control 6.000357 GHz — spread 0.0018%.

## What is claimed, and what is not

- Claimed: f0 = 6.000 GHz (0.00% vs the 6 GHz design value); the calibrated
  load-Q mapping `Q = 1.44 × 0.0158 × R` for R ∈ [63.3 kΩ, 633 kΩ]
  (measured 14,190 and 1448); stability over 10M steps / 33 ns lossless and
  12M steps / 40 ns lossy, with no exponential growth.
- Not claimed: the lossless Q ≈ 1.47×10⁶ (suspect — see `runs.json`);
  a physical device Q; any S2P-derived f0/Q; `CalcFastEnergy()` numbers as
  joules (grid-dependent proxy); the +1307 V/s DC slope (fitting artifact).

Full analysis trail (per-run DESIGN.md / RUN_MANIFEST.md / GATES.md) lives
outside the repo in the 05 experiment directories; the run ids in
`runs.json` link each claim back to its GitHub Actions run.
