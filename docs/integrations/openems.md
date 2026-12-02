# openEMS acceptance work — checklist entry 012

Document class: MANUAL_DOCUMENTATION.

**Scoped solver adapter accepted for the 02 CPW 50-ohm execution only.**
The supported operation is the committed 02 full-run Z0 extraction plus a
local smoke re-run on openEMS v0.0.35. No resonator-path execution, no
Octave render-to-run flow and no full-toolkit claim are covered.

## Pinned source and scope

openEMS upstream is `thliebig/openEMS-Project` (source hint in
`src/textlayout/integrations/targets.json`). The solver is GPL-licensed;
`openems --version` prints the GPL banner. The verification machine runs
openEMS v0.0.35 (64-bit), CSXCAD v0.6.2, HDF5 1.10.10, Boost 1.74,
VTK 9.1.0, installed from Debian bookworm .deb packages
(`openems`, `libopenems0`, `libcsxcad0`, `libnf2ff0`, `libqcsxcad0` plus
Ubuntu 24.04 libraries) extracted with `dpkg-deb -x` into
`~/workspace/openems/`; nothing was installed into system paths. No Linux
binary was found in upstream releases and no openEMS package was found on
conda-forge, so this is not the upstream latest (0.37.0).

The adapter is `src/textlayout/simulation/open_source.py::
_render_openems_octave`, with `src/textlayout/simulation/mesh_snapping.py`
(MeshSnappingGuard, PR #16) and
`src/textlayout/simulation/openems_evidence.py`
(schema `textlayout.openems-evidence.v1`). The 02 result uses schema
`textlayout.capacitance-extraction-result.v1` with
`backend_status: executed`. PR #16 added a guard to the non-CPW path, but
the committed 05 model predates it and carries no guard record; the 05
rerun below executes the committed model.xml directly, so no guard
applies to that run.

## Execute and inspect

Committed full run (evidence in `examples/showcase/02_cpw_50ohm/`):

- `openems_result.json`: `characteristic_impedance_ohm =
  49.71253451171291`, target 50.0 ohm, `error_pct = -0.574931`,
  tolerance 5% as recorded in the frozen file (the threshold in force
  when the run was accepted; the unified 2% policy is stated in the
  Acceptance record below), `within_tolerance: true`; `s11_magnitude =
  0.0011439061772806117`, `return_loss_db = 58.83219189478079`.
  `return_code: 0`, `runtime_seconds: 1223.167`, command via
  `octave-cli openems_model.m`.
- `evidence/canonical.json` (evidence_id
  `525c5c091c57223099a616761124d031`, generated 2026-08-04T02:21:05Z,
  git commit `358c983d48a770bd72c9d88ab64b3a238ef60896`): same extracted
  value, `target_tolerance_passed: true`, status PHYSICS_VERIFIED.
  The file records the solver only as "openEMS via Octave frontend"
  (no version number); the committed result is the full run, not the
  smoke test below.

Local smoke re-run, 2026-12-02 (recorded in
`docs/progress/evidence/2026-12-02-132700/openems-platform-run.json`):

- `~/workspace/openems/openems model_smoke.xml` (the committed 02 model
  with timesteps reduced to 2,000): exit 0, 145,089 FDTD cells
  (47x49x63), 2,000 timesteps, real non-zero `et` / `ht` / `port_ut*` /
  `port_it*` outputs. Verified twice on 2026-12-02 (13:27 and 13:47 CST).
- The smoke test re-proves the solver runs; it does not reproduce the
  committed Z0 number (truncated run, no S2P extraction).

First-principles cross-check (`textlayout/verification/first_principles.py`,
PR #17): 02 Z0 −0.574931% vs 50 ohm; the "−0.57%" limitation text is
correct.

## 05 quarter-wave resonator — rerun completed 2026-12-02, all gates failed

A full 05 rerun on the installed v0.0.35 ran 2026-12-02 05:34:20–05:56:16
UTC: committed model.xml (byte-identical to GitHub main, md5
`8b3aea2f76066fc0d98f1315e742b360`), full 250,000 steps, EXIT=0, 1311.64 s
FDTD (38.02 MCells/s, 199,456 cells). No repo changes. All five
DIAGNOSIS.md gates failed:

- (a) stderr has 2× "Lumped Element snapping failed! Dimension is: 0"
  (ID 9 `port_resist_1`, ID 10 `port_resist_2`), identical to the
  original. `CalcVoltageIntegral: Error` count is 0 (original: 1390) —
  v0.0.35 silently returns 0 for degenerate probes, so stderr alone is a
  weaker diagnostic on this version.
- (b) all 254 stdout energy samples are 0.0, including 23 inside the
  excitation window — failed injection, not decay.
- (c) S2P 401/401 rows all NaN (802/802 non-finite S values).
- (d) no f0 or Q can be extracted.
- (e) not satisfied as a rerun gate: `build_canonical_evidence.py
  --check` passes only on the unchanged old evidence; no new canonical
  evidence was built from this rerun.

Conclusion: 05 stays SIMULATION_INVALID. The original fault reproduces
exactly on v0.0.35, confirming the DIAGNOSIS.md root cause across
versions. A rerun that could overturn this still needs a HEAD-regenerated
model (fine mesh lines through the port coordinates + MeshSnappingGuard),
which needs Octave, unavailable on this machine. Full record:
`~/workspace/ttl-05-rerun/` (GATES.md, RUN_MANIFEST.md, run/ with
solver.stdout.txt, solver.stderr.txt, openems_result.s2p,
compute_s2p_05.py, s2p_analysis.json, energy_summary.csv) — verification
machine only, not committed. The S2P computation method was validated
against the committed 02 result (max|ΔS11| = 1.0e-04, max|ΔS21| =
8.4e-06); the all-NaN outcome is real, not a post-processing artifact.

## Acceptance record and remaining scope

- DONE for this scope: committed 02 full-run Z0 extraction within the
  unified 2% tolerance of 50 ohm (policy unified 2026-12-02, see
  `docs/design/z0-tolerance-v1.md`; the frozen evidence file
  `openems_result.json` records the 5% threshold in force when the run was
  accepted and is untouched — the −0.574931% result passes under 2% as
  well), plus a local 2026-12-02 smoke re-run exit 0 on openEMS v0.0.35
  (Ubuntu 24.04, Python 3.12). Source/license, execution, reference and
  platform records are retained in completed.json. Entry 012 covers only
  the 02 CPW execution.
- Remaining scope: resonator (non-CPW) openEMS path and its
  MeshSnappingGuard gap; the Octave render-to-run flow (no Octave on the
  verification machine); macOS and Windows platform runs; full-toolkit
  openEMS support beyond the 02 CPW execution.
