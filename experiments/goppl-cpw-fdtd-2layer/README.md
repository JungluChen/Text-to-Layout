# Göppl 2008 CPW resonator FDTD experiment — two-layer (F8)

GitHub Actions run of the two-layer (Si + 550 nm SiO2) openEMS 0.0.35
model: the F8 test of whether the oxide closes the −11.28% gap between
the single-layer run (5.1895 GHz, run 47620158938) and the measured
5.8491 GHz. This experiment branch is not intended to be merged.

## Model

- Göppl et al. design point: 11.380 mm half-wave CPW resonator,
  published f0 = 5.8491 GHz.
- Centre conductor 10 µm, gaps 6.6 µm; silicon epsilon 11.9 (kept from
  the single-layer run for a clean A/B); **550 nm thermal oxide,
  epsilon 3.78** (the paper's FEM value; the F5(d) spec's generic 3.9
  differs by <0.2% in eps_eff).
- PEC boundaries on all six sides, H2-style mesh with 0.55 µm minimum
  cell (Z, oxide layer), 72 × 608 × 42 = 1,766,977 cells.
- Direct drive at the y = 0 end with a transverse bar; `res_ut` is the
  far-end probe and `res_ut_drive` is the near-end control.
- `endCriteria=1e-200`, `TimeStepMethod="1"`, excitation f0 = 5.8491 GHz,
  fc = 3 GHz.
- 3,375,000 timesteps: the 0.55 µm cell cuts dt ~0.444x, so the step
  count is raised from 1,500,000 to keep the same ~4.2 ns simulated
  window (and the same 1.25/1.75/2.25 ns analysis windows). Expected
  wall time ~2.4x the single-layer run's 1h21m (~3h20m).
- Model SHA-256:
  `fa9e680c9e1378a4a0f909a5f1c12d6d016b6cb0952420574ce4f158c35fb663`

`build_model_2layer.py` regenerates `model-goppl-cpw-2layer.xml` (adapted
from the single-layer `build_model.py`, which reproduces the committed
single-layer model byte-for-byte). The workflow verifies the committed
model hash before running it.

Expected result: the paper's FEM says the oxide moves eps_eff 6.45 →
5.22 (f0 ×1.111), so this run is expected at ~5.77 GHz (−1.4% vs
measured), inside the F8 2% pass band.

## Analysis gates

`analyze_res.py` uses only the Python standard library. It reports a
measured f0 only if all gates pass:

1. solver exit code is zero;
2. the full requested timestep count is reached;
3. logged energy is finite and bounded in the latter half;
4. the far-end probe is present, finite and nonzero in the tail;
5. tail FFT peak SNR is at least 10;
6. peaks from three tail-window starts agree within 0.35 GHz.

The primary tail starts at 1.25 ns, after the approximately 0.955 ns
excitation. The script linearly detrends, applies a Hann window,
zero-pads the FFT, searches 3.0–8.8 GHz and parabolically interpolates
the log-magnitude peak. SNR is peak magnitude divided by the median
background outside ±0.5 GHz of the peak. The raw peak remains in the JSON
for diagnosis even when `measured_f0_ghz` is null because a gate failed.

Comparisons are against the published 5.8491 GHz and the
conformal-mapping estimate 5.1864 GHz. The inferred effective
permittivity uses epsilon_eff = (c / (2 L f0))^2 with L = 11.380 mm.
