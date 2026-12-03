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
- **Boundary fix (2026-12-03, Stage 2 experiments):** `BoundaryCond`
  PML_8 → MUR on all six faces. With the timestep inside CFL the full-PML
  run still diverged (GH run 47017208585, 1.404e-4/step); a PEC-all run was
  stable (run 47035550746); PML_8 on a single air-only face diverged even
  faster, 4.19e-4/step from ~70k steps (run 47036519014); a MUR-all run
  was stable for the full 400k steps with clean ports (run 47038647998).
  Caveat: MUR absorbs less perfectly than PML (the MUR run's energy
  plateaued at ~-53 dB instead of reaching the -60 dB end criterion), so
  S2P/f0/Q must be re-validated on the full 1.5M run. Evidence:
  `~/workspace/ttl-05-stage2-pml/`.
- **Mesh fix (2026-12-03, H2, DIAGNOSIS.md §5–§6):** the mesh now anchors
  on every metal polygon edge — X = ±5 / ±11 / ±61 µm (CPW strip / gaps /
  grounds), Y = 0 / 10 / 4866.4652 / 4916.4652 / 4918.4652 / 4922.4652 /
  4988.4652 µm (shorting bar, stubs, open end, pads) — so the strip is
  truly 10 µm wide (was 0.52 cells / ~19 µm effective). Z0/f0 will move
  and must be re-validated against the analytic values (Z0 ≈ 50.04 Ω,
  f0 = 6 GHz) on the full run. Short intervals flanking the fine port
  region are bridge-filled at ≥ 2 µm, so no cell is finer than 2 µm and
  the CFL timestep is unchanged (dt = 3.3356e-15 s, S = 0.866, verified
  locally with a 10-step openEMS probe). Mesh is now 71x293x39 =
  811,317 cells (was 66x284x40 = 749,760). New model identity: 11,339
  bytes, sha256
  `b8729f97cb7352e39c493224f525b965b7bf19cd0a63f8061c5f3bb7cc17eca4`,
  regenerated locally from the fixed generator with Octave + openEMS
  0.0.35 (render only, no solver run). Known cosmetic issue: Octave's
  `SmoothMeshLines` prints two CheckMesh grading warnings (a 15.05 µm
  cell next to 5.02 µm cells near y ≈ 4881 µm, ratio 3.0, and a 14.05 µm
  cell next to 4.68 µm cells near y ≈ 4974 µm, ratio 3.0); the mesh is
  still written, the cells are ≤ 15 µm (≪ λ/100), and the second sits
  inside PEC metal — accepted, not chased. Evidence:
  `~/workspace/ttl-05-h2-mesh/`.
- **FDTD:** NumberOfTimesteps=1500000, endCriteria=1e-06, f_max=9 GHz,
  excitation f0=6 GHz, fc=3 GHz. Mesh 71x293x39 = 811,317 cells.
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
