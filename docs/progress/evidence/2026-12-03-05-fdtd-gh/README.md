# 05 FDTD rerun on GitHub Actions — HEAD-regenerated model

- **Model:** `model.xml` — the HEAD-regenerated 05 quarter-wave resonator
  model from `~/workspace/ttl-render-test/05-resonator/openems_run/model.xml`
  (rendered 2026-12-02 with the fixed `_render_openems_octave` +
  MeshSnappingGuard).
- **Identity:** 11,493 bytes, sha256
  `65171e88c1336f54acebe2bd6fff695fe627da677baf4ee5857897e355555e16`.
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
