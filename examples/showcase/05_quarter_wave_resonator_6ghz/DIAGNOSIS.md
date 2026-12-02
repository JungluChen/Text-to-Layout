# 05_quarter_wave_resonator_6ghz — Diagnosis (SIMULATION_INVALID)

- **Status:** `SIMULATION_INVALID` (archived). Geometry: `GEOMETRY_PASS`.
  KLayout readback: pass. Fabrication: `NOT_FABRICATION_READY`.
- **Canonical evidence:** `b5e514d1281a9d0fd74c2f47cbb42128`
  (`evidence/canonical.json`).
- **Committed run:** 2026-07-05, openEMS v0.37.0-rc1 / CSXCAD v0.7.0-rc1,
  return code 0, 1011.4 s, 250000 timesteps.
- **Diagnosis date / HEAD:** 2026-12-02, HEAD
  `5d62171e5d1139b5b33bc1ba83fec840f49d5b69`. Read-only analysis only:
  no solver was re-run for this note.

## Verdict

The geometry and the analytical λ/4 sizing are correct. The failure is
in the solver input / port excitation only: both lumped ports failed to
snap to the FDTD mesh, injected zero energy for the whole run, and the
S-parameters came out 0/0 = NaN. Nothing about the design needs
re-sizing. Do not promote this example until a corrected openEMS rerun
passes every gate in "Rerun procedure" below.

## Hand verification (first principles)

Inputs: `eps_r = 11.9`, `f = 6.0 GHz`, `w = 10.0 um`, `gap = 6.0 um`,
`coupling_gap = 4.0 um`, `c = 299792458 m/s`.

- `eps_eff = (1 + eps_r)/2 = (1 + 11.9)/2 = 6.45`
  (scikit-rf: 6.449543, −0.007% — finite-substrate correction, negligible).
- `sqrt(eps_eff) = 2.539685`; `v_p = c/sqrt(eps_eff) ≈ 1.18043e8 m/s`.
- `L = v_p/(4f) = 118043166/(4 × 6e9) = 4918.465 um`,
  vs `length_um = 4918.4652` (difference ~0.0002 um — rounding only).
- CPW impedance (Hilberg, `k = w/(w+2g) = 10/22 = 0.454545`):
  `Z0 = (30π/sqrt(eps_eff)) · K(k′)/K(k) ≈ 37.110/0.74166 ≈ 50.04 ohm`
  (scikit-rf: 50.0083 ohm, +0.06%). Consistent with 02, whose
  `w = 10 um, gap = 5.983 um` solves to 50 ohm.
- Polygons p0–p7 in `extraction/capacitance_input/openems_model.m`
  match `src/textlayout/generators/resonator.py` exactly
  (defaults: ground 50 um, feedline 500 um, short 10 um):
  resonator signal x −5..5, y 0..4918.4652; grounds x ±(11..61);
  short bridge x −11..11, y 0..10 (grounded end); feedline signal
  x −250..250, y 4922.4652..4932.4652; feedline grounds
  y 4938.4652..4988.4652 and 4866.4652..4916.4652.
  Coupling gap = 4922.4652 − 4918.4652 = 4.0 um (open end to feedline).
  Bbox 500.0 × 4988.4652 um; 8 polygons; KLayout readback pass.
- Port centres (`openems_model.json`): RF_IN (−250, 4927.4652),
  RF_OUT (250, 4927.4652); GND_TOP y = 4963.4652; GND_BOTTOM y = 4891.4652.
  All consistent with the generator.

## Root cause (confirmed by committed evidence)

1. The committed `.m` defines the ports as 1-D lumped lines
   `[±250, 4932.4652, 0] → [±250, 4938.4652, 0]`, direction `[0 1 0]`,
   `R = 50`, port 1 excited — i.e. across the 6 um gap above the
   feedline, at the extreme outer edge `x = ±250` of the feedline /
   upper-ground polygons.
2. The committed mesh is coarse and has no line through the port
   coordinates: `SmoothMeshLines([-450 450], 20, 1.4)` /
   `SmoothMeshLines([-200 5188.4652], 20, 1.4)`.
   In the committed `openems_run/model.xml`, `XLines` step 20 um and do
   contain ±250, but `YLines` near the ports are
   `… 4909.0633, 4929.0206, 4948.9779 …` — **no Y line lies inside
   [4932.4652, 4938.4652]**. The port Box is zero-volume
   (`P1 = P2` in x and z), so it snaps to dimension 0.
3. openEMS says so directly in `solver.stderr.txt`:
   `Operator::Calc_LumpedElements(): Warning: Lumped Element snapping
   failed! Dimension is: 0 skipping. ID: 9 @ Property: port_resist_1`
   (and ID 10, `port_resist_2`), plus `Unused primitive (type: Box)`
   for `port_resist_1/2` and `port_excite_1`, plus repeated
   `CalcVoltageIntegral: Error, only a 1D/line integration is allowed`.
4. `solver.stdout.txt`: `Energy: ~0.00e+00` at every step from step
   1080 (during excitation; signal length 24811 steps) through
   step 250000. The run consumed the full `NrTS` (1006.67 s of FDTD).
   Zero energy during excitation proves failed injection, not decay,
   truncation, or post-processing.
5. Consequence: `calcPort` divides `uf.ref ./ uf.inc` = 0/0, so
   `openems_result.s2p` is 401/401 non-finite (real NaN, imag 0).
   No quantity was extracted.

## Withdrawn claim (audit history, not a result)

An earlier pipeline run reported a resonance of 3.0 GHz. That value is
withdrawn: 3.0 GHz is the lower sweep edge (`f_start = 3 GHz`), and an
argmin over all-NaN magnitudes returns index 0. See `superseded_claim`
in `openems_result.json` / `evidence/canonical.json`. The
`error -50.0%` phrasing that used to appear in this example's README
limitation was the same withdrawn artefact restated as a result; it is
not a measurement.

## What is NOT the cause

- **Geometry / analytical sizing:** verified by hand above; no change needed.
- **Substrate epsilon handling:** the old `.m` used the deprecated
  `AddMaterial(CSX, 'substrate', 'Epsilon', 11.9)` form, and HEAD now
  uses `SetMaterialProperty`. But a vacuum substrate (even `eps_r = 1`)
  would still carry energy and give finite S-parameters — it cannot
  explain all-zero energy and all-NaN output. Moreover the committed
  `model.xml` carries `<Material Name="substrate" Epsilon="11.9">`
  (attribute form), while the fixed 02 model uses a `<Property>`
  child element; whether the engine honoured the attribute form in
  v0.37.0-rc1 is **not established by any committed file**. Treat the
  `AddMaterial` form as a latent input defect (already removed at HEAD),
  not as a cause of this failure.
- **`NrTS` / `EndCriteria` (250000 / 1e-3):** the run used the full
  250000 steps; these settings only decide how long a dead run burns.
- **Boundaries:** `solver.stderr.txt` also warns
  `Operator_Ext_UPML: Not enough lines in direction: 2, resetting to
  PEC` (z has only 16 lines). That is a secondary issue; it cannot
  explain zero energy during excitation.

## Contrast with 02_cpw_50ohm (passes)

02 uses `AddCPWPort` with `MeasPlaneShift 200` / `Feed_R 50` — a
200 um-long finite-volume CPW-mode port — plus a fine mesh and the
`MeshSnappingGuard` (`_cpw_mesh_snapping`, raises on failure).
Its stdout energy rises during excitation (4.10e-26 → 1.73e-22).
Its committed `.m` is already the HEAD-style driver
(`NrTS 1500000`, `EndCriteria 1e-6`, `SetMaterialProperty`); the
committed 05 `.m` is not — 05 was never regenerated after those fixes.

## HEAD generator status (unvalidated)

`src/textlayout/simulation/open_source.py::_render_openems_octave`
(non-CPW path) now adds `fine_x` / `fine_y` mesh lines through the
port coordinates (`edge_res = 2.0 um`) and uses `NrTS 1500000` /
`EndCriteria 1e-6` with `SetMaterialProperty`. However:

- the resonator path has **no** `MeshSnappingGuard` / `snap_mesh_lines`
  call, no `ValueError` on failure, and no `mesh_snapping` record in
  `openems_model.json` (only the CPW branch writes one);
- the port coordinates themselves are unchanged (still `x = ±250`,
  still the 6 um gap above the feedline) and `calcPort` still has no
  `'RefImpedance', 50`.

The HEAD change is therefore a plausible mitigation, not a proven fix.
It must be validated by the rerun below, not by inspection.

## Rerun procedure (trusted environment with openEMS only)

1. Check out HEAD `5d62171e5d1139b5b33bc1ba83fec840f49d5b69`; record
   the openEMS/CSXCAD versions (committed run: v0.37.0-rc1 / v0.7.0-rc1).
2. Regenerate: `uv run python scripts/generate_showcase_examples.py --force`
   (note: `--only 05_quarter_wave_resonator_6ghz` does **not** rewrite
   `index.json`; use the full run or update the index separately).
3. Statically check the new `openems_model.m`: `SetMaterialProperty`
   with `Epsilon 11.9`, `NrTS 1500000`, `EndCriteria 1e-6`, fine mesh
   lines through the port coordinates.
4. Execute with the recorded command and retain `solver.stdout.txt`,
   `solver.stderr.txt`, `openems_result.s2p`, `openems_run/model.xml`.
5. Gates — **all** must pass before any status change:
   (a) no `Lumped Element snapping failed` and no
   `CalcVoltageIntegral: Error` in stderr;
   (b) stdout Energy rises above zero during excitation and then decays;
   (c) `openems_result.s2p`: 0/401 non-finite, and the S21 notch is not
   at a sweep edge (not 3.0 / 9.0 GHz);
   (d) extracted `f0` within ±5% of 6.0 GHz, Q finite;
   (e) `uv run python scripts/build_canonical_evidence.py --check` passes.
6. Only then: move 05 from `archived_examples` to `examples` in
   `index.json`, update the limitation, re-render the README GENERATED
   blocks and `PROJECT_STATUS.md` with their generators, and append the
   rerun evidence here. A code change alone never changes the status.

## References (repo-relative)

- `examples/showcase/05_quarter_wave_resonator_6ghz/layout.json`
- `examples/showcase/05_quarter_wave_resonator_6ghz/output.analytical_estimate.md`
- `examples/showcase/05_quarter_wave_resonator_6ghz/simulation.json`
- `examples/showcase/05_quarter_wave_resonator_6ghz/openems_result.json`
- `examples/showcase/05_quarter_wave_resonator_6ghz/evidence/canonical.json`
- `examples/showcase/05_quarter_wave_resonator_6ghz/extraction/capacitance_input/openems_model.m`
- `examples/showcase/05_quarter_wave_resonator_6ghz/extraction/capacitance_input/openems_run/model.xml`
- `examples/showcase/05_quarter_wave_resonator_6ghz/extraction/capacitance_input/solver.stdout.txt`
- `examples/showcase/05_quarter_wave_resonator_6ghz/extraction/capacitance_input/solver.stderr.txt`
- `examples/showcase/05_quarter_wave_resonator_6ghz/extraction/capacitance_input/openems_result.s2p`
- `src/textlayout/simulation/open_source.py`
  (`_render_openems_octave`, `_cpw_mesh_snapping`)
- `src/textlayout/simulation/mesh_snapping.py`
- `src/textlayout/generators/resonator.py`
- `examples/showcase/02_cpw_50ohm/extraction/capacitance_input/openems_model.m`
  (passing reference)
