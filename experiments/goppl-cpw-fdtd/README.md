# Göppl 2008 CPW resonator FDTD experiment

One-off GitHub Actions rerun of the full 1,500,000-step openEMS 0.0.35
model after two local runs were killed by VM restarts (run3 stopped at
537,113 steps). This experiment branch is not intended to be merged.

## Model

- Göppl et al. design point: 11.380 mm half-wave CPW resonator,
  published f0 = 5.8491 GHz.
- Centre conductor 10 µm, gaps 6.6 µm, silicon epsilon 11.9; the paper's
  550 nm thermal oxide is not modelled.
- PEC boundaries on all six sides, H2-style mesh with 2 µm minimum cell,
  72 × 608 × 40 = 1,751,040 cells.
- Direct drive at the y = 0 end with a transverse bar; `res_ut` is the
  far-end probe and `res_ut_drive` is the near-end control.
- `endCriteria=1e-200`, `TimeStepMethod="1"`, excitation f0 = 5.8491 GHz,
  fc = 3 GHz.
- Model SHA-256:
  `69c527dd740b4181d3d21ba88a5f166cd5d4d0a4b50836ded31a6797831419c8`
  (identical to the local run3 model).

`build_model.py` regenerates `model-goppl-cpw.xml`. The workflow verifies
the committed model hash before running it.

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
