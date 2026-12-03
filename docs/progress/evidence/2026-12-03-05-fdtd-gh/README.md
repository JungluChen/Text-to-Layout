# 05 FDTD rerun on GitHub Actions — HEAD-regenerated model

- **Model:** `model.xml` — the HEAD-regenerated 05 quarter-wave resonator
  model from `~/workspace/ttl-render-test/05-resonator/openems_run/model.xml`
  (rendered 2026-12-02 with the fixed `_render_openems_octave` +
  MeshSnappingGuard).
- **Identity:** 11,512 bytes, sha256
  `a97247b267bf7cc4da5af6d4a1201e6a4f3174e910b8bbc625e9bd1bebf7ae9b`.
- **Fix (2026-12-03):** `TimeStepMethod="1"` added to the `<FDTD>` element.
  Run 46993010554 diverged because openEMS 0.0.35's default timestep
  method (Rennings_2) computed dt = 3.9063e-15 s, 1.42% above the vacuum
  CFL limit on this mesh; method 1 gives dt = 3.3356e-15 s (S = 0.866).
  The model run 46993010554 actually used is preserved byte-identical in
  the run artifact and in `~/workspace/ttl-05-rerun-gh/run/model.xml`:
  11,493 bytes, sha256
  `65171e88c1336f54acebe2bd6fff695fe627da677baf4ee5857897e355555e16`.
  Full diagnosis: `~/workspace/ttl-05-diagnosis/DIAGNOSIS.md`.
- **FDTD:** NumberOfTimesteps=1500000, endCriteria=1e-06, f_max=9 GHz,
  excitation f0=6 GHz, fc=3 GHz. Mesh 66x284x40 = 749,760 cells.
- **Port fix:** 4 Y mesh lines inside the port interval [4932.4652, 4938.4652]
  (the committed old model had 0 — the DIAGNOSIS.md root cause).
- **This is NOT the committed model:** the committed
  `extraction/capacitance_input/openems_run/model.xml` (v0.37.0-rc1 era) has
  the zero-volume port bug and is left untouched. Do not overwrite it.
- **Solver:** openEMS v0.0.35 (Debian bookworm .debs), same version as the
  local evidence. Version caveat: the original 2026-07-05 run used
  v0.37.0-rc1 — a 0.0.35 rerun is evidence, not an equivalent rerun.
- **Workflow:** `.github/workflows/resonator-05-fdtd.yml` (manual dispatch
  only). Run outputs are uploaded as the `resonator-05-fdtd-gh` artifact;
  the 5 DIAGNOSIS.md gates are checked locally from the artifact, in
  `~/workspace/ttl-05-rerun-gh/` — not in this directory.
