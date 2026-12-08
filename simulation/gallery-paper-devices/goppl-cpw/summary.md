# Goppl 2008 CPW lambda/2 resonator — Palace rerun

- Device: l = 11380 um, w = 10 um, s = 6.6 um, Si 500 um, eps_r = 11.6 (Goppl et al. 2008, JAP 104, 113904, Table I).
- Paper measured f0: 5.8491 GHz.
- Paper simulated f0 (double-layer FEM, eps_eff 5.22): 5.753 GHz (-1.64% vs measured).
- Prior openEMS FDTD (single-layer Si): 5.1895 GHz.
- Closed-form single-layer Si (eps_eff 6.45): 5.1864 GHz.
- Mesh: 225358 tets, bulk 200.0 um, edge 2.0 um, scale 1.0, order 1.
- Error taxonomy: error_class=modelling, error_bound_pct=null (UNRESOLVED_SYSTEMATIC: residual gap vs the single-layer conformal/openEMS value is not yet localised; do not quote 4.2677 GHz as the device frequency).

## Systematic note — read this before quoting 4.2677 GHz

The 550 nm thermal oxide is NOT modelled: a 0.55 um layer over an
11.38 mm device cannot be meshed at the CPW edge size without an
explosion in element count. The oxide pulls field out of the Si
(eps 3.78 vs 11.6) and lowers eps_eff from 6.45 to 5.22, which is
the whole -11% gap between the single-layer value (~5.19 GHz) and
the measured 5.8491 GHz. The paper's own FEM bridges the gap
(-1.64%). The resonator is modelled straight; the paper's meander
fold shape is not dimensioned in the paper and affects f0 only at
second order.

But the oxide is NOT the whole story for this run: our Palace
single-layer value is 4.2677 GHz, -17.8% below the single-layer
conformal/openEMS value (5.19 GHz). The mode itself is verified to
be the CPW even fundamental (field 96.5% within 50 um of the strip;
E_y opposite signs in the two gaps; |E|^2 antinodes at the strip
ends, node at the centre). Mode 2 (8.239 GHz, 1.93x the fundamental)
is not a clean 2nd harmonic, consistent with other transverse/box
mode families being present in this box.
The discrepancy is a modelling systematic, investigated as follows:

- Mesh ladder (PEC floor, substrate 500 um): scale 2.0 (38,857 tets,
  edge 4 um) 4.6749 GHz; scale 1.0 (225,358 tets, edge 2 um)
  4.2677 GHz. Finer mesh lowers f0 — the value converges DOWNWARD,
  away from the conformal 5.19 GHz, so this is not ordinary mesh
  error hiding the right answer.
- Floor boundary: PEC floor vs PMC floor at 500 um give the SAME
  fundamental (4.26773 vs 4.26769 GHz). The PEC box floor does NOT
  load the mode.
- Substrate depth (scale 2.0): 500 um 4.6749 GHz; 2000 um 4.7899 GHz
  (+2.5%). Deepening helps a little, in the direction of the
  conformal value, but does not close the gap; the scale-1 deep run
  (441,543 tets) was OOM-killed on this VM.
- First-run mistake (documented, not repeated): grounds run to the
  PEC box walls made a 13.656 mm resonator shorted at both ends at
  4.339 GHz; the grounds now end at the strip ends. A related trap:
  the eigensolver target sets the LOWER edge of the search window —
  target 5.2 GHz missed the 4.34 GHz fundamental entirely; the
  target must sit below the expected fundamental (now 4.0 GHz).
- Order 2 (scale 2.0, 310,480 DoF) did not finish on this VM
  (>16 min, ~7 GB, killed before any eigenpair converged):
  inconclusive here; needs GitHub Actions or HPC.

Verdict: our simulated f0 is 4.2677 GHz with an UNRESOLVED
modelling systematic (implied eps_eff 9.5 vs conformal 6.3). The
solver itself is validated by the Reshitnyk empty-box run
(+0.0002% vs closed form), so this is a model/boundary/mesh-order
question, not a solver failure. Do not quote 4.2677 GHz as the
device frequency; quote it as the Palace value for THIS box model,
with the systematic above. The paper's FEM (5.753 GHz) and the
conformal/openEMS single-layer value (5.19 GHz) remain the
references for the device.

## F5 — Goppl diagnostic ladder: ladder executed at scale 2.0; (d) BLOCKED (2026-12-08)

Status: **PARTIAL** — the 2026-12-08 sweep executed the ladder at
scale 2.0 locally (branch `sweep/goppl-palace-20261208`, full log in
`files/goppl-palace-sweep-20261208.md`); arms (a) partial, (b)/(c)
executed and ruled out, (d) BLOCKED pending a Palace re-run on
the fixed mesh. The
gallery entry still carries `UNRESOLVED_SYSTEMATIC — do not quote`.
Evidence (research note §1.3.1, parity Gap 1 log, sweep log):

- Per-system GMRES cost grows steeply with DoF: ~100 s/system at
  606k DoF, ~160 s at 635k, ~360 s at 1.12M DoF. A full eig solve at
  1.1M DoF needs ~2 h; scale 3.5 (~1.5M DoF) ~3 h+ — past the runner
  time wall (Gap 1 runs 2–8 produced no frequencies).
- Local order-2 solve infeasible on this VM: >8 min in preconditioner
  setup at ~7 GB with no eigenpair (Gap 1 follow-up); the scale-1 deep
  substrate run (441,543 tets) was OOM-killed here.
- SQDMetal's converged point is 95.1M DoF on 105 CPUs; we are at ~1M
  DoF on 1–4 CPUs. The durable fix is the bigger machine (user's
  planned local Linux box or a larger runner), not more dispatches.

Sweep results (CPW fundamentals, VTU-identified, scale 2.0 order 1):

- R0 4.6749 GHz (repro, exact); L2 (L halved, box fixed) 8.534;
  L2b (box halved) 8.499; G100 (grounds 100 um) 4.5493; V2000
  (vacuum 2000 um) 4.3919; B2 (box 22.76 mm) 4.2838; feedline
  (10 um gaps, continuous grounds) 4.7107. No variant moves f0
  toward measured 5.8491 GHz.
- Mesh ladder at L = 2.845 mm: scale 2.0 CPW 16.676 GHz; scales 1.0
  and 1.414 need GH Actions or a bigger machine (VM: 879 MB free).
- (d) Two-layer Palace: implementation done (oxide patch, eps 3.9
  on attribute 3) but Palace rejected the first mesh (MFEM invalid
  topology, 11,295 faces shared by >2 tets in the 0.55 um layer).
  Root cause was the export, not the mesher: the oxide tets were
  written under both physical tags 1 and 3 (PR #139 Codex review;
  fixed in scripts/run_goppl_cpw.py -- fixed local build: 46,996
  tets, 0 faces shared by >2 tets). A Palace re-run on the fixed
  mesh is still needed -- no two-layer f0 yet.
  Two-layer openEMS GH run 47964567988 in progress (lands ~13:00
  CST 2026-12-08).

Ladder specification (exact, runnable on the bigger machine):

- (a) Mesh ladder at fixed stack (single-layer Si, PEC floor, 500 um):
  scales 2.0, 1.0, and finer than 1.0 (edge < 2 um; exact scale set by
  the bigger machine's memory). 3 scales, GCI < 0.5% (F3 gate).
- (b) Floor-BC variants at fixed stack/scale: PEC (done, 4.26773 GHz),
  PMC (done, 4.26769 GHz), open/absorbing (not applicable — Palace
  eigenmode needs a closed box).
- (c) Substrate-depth sweep at scale 2.0: 500 um (done, 4.6749 GHz),
  2000 um (done, 4.7899 GHz), semi-infinite approximation (blocked,
  scale-1 deep run OOM-killed).
- (d) Two-layer stack Si 500 um (eps 11.6) + SiO2 0.55 um (eps 3.9):
  Palace (blocked — mesh export fixed on PR #139, Palace re-run on
  the fixed mesh still needed) and openEMS (GH run
  47964567988 in progress).

Pass criterion: the two-layer run lands within 2% of measured 5.8491 GHz,
or the residual is attributed to a named cause with its own test. Until
then the gallery entry carries `UNRESOLVED_SYSTEMATIC — do not quote`.
Each variant's implied eps_eff is recorded in the table below.


<!-- F5-VARIANT-TABLE:BEGIN -->

| Variant | Arm | f0 (GHz) | Implied eps_eff | Error vs measured | Status |
|---|---|---|---|---|---|
| mesh scale 2.0 | mesh_ladder | 4.674876652 | 7.94 | -20.08% | EXECUTED |
| mesh scale 1.0 | mesh_ladder | 4.267734634 | 9.53 | -27.04% | EXECUTED |
| mesh scale finer than 1.0 | mesh_ladder | -- | -- | -- | BLOCKED |
| mesh L=2.845 mm scale 2.0 | mesh_ladder | 16.676013508 | 9.98 | +185.10% | EXECUTED |
| mesh L=2.845 mm scale 1.0 | mesh_ladder | -- | -- | -- | BLOCKED |
| mesh L=2.845 mm scale 1.414 | mesh_ladder | -- | -- | -- | BLOCKED |
| strip L=5.69 mm, box fixed | boundary | 8.534007358 | 9.53 | +45.90% | EXECUTED |
| strip L=5.69 mm, box halved | boundary | 8.498979985 | 9.61 | +45.30% | EXECUTED |
| grounds 100 um wide | boundary | 4.549281042 | 8.38 | -22.22% | EXECUTED |
| vacuum 2000 um | boundary | 4.391896365 | 8.99 | -24.91% | EXECUTED |
| box 22.76 mm long | boundary | 4.283845219 | 9.45 | -26.76% | EXECUTED |
| feedline, 10 um coupling gaps | boundary | 4.710678395 | 7.82 | -19.46% | EXECUTED |
| floor PEC (scale 1.0) | floor_bc | 4.267734634 | 9.53 | -27.04% | EXECUTED |
| floor PMC (scale 1.0) | floor_bc | 4.267686133 | 9.53 | -27.04% | EXECUTED |
| floor open/absorbing | floor_bc | -- | -- | -- | NOT_RUN |
| substrate 500 um (scale 2.0) | substrate_depth | 4.674876652 | 7.94 | -20.08% | EXECUTED |
| substrate 2000 um (scale 2.0) | substrate_depth | 4.789898405 | 7.56 | -18.11% | EXECUTED |
| substrate semi-infinite approx. | substrate_depth | -- | -- | -- | BLOCKED |
| two-layer Si + 550 nm SiO2 (Palace) | two_layer | -- | -- | -- | BLOCKED |
| two-layer Si + 550 nm SiO2 (openEMS) | two_layer | -- | -- | -- | BLOCKED |

Implied eps_eff is the straight-line lambda/2 value `(c / (2 L f0))^2` at each variant's own length (L = 11380 um unless the variant names another length); the paper's meander fold is undimensioned, so it carries the same second-order caveat as the conformal number. f0 values are the VTU-identified CPW fundamentals (lambda/2 profile + ODD E_y parity), not modes[0].
<!-- F5-VARIANT-TABLE:END -->

## Palace modes

- mode 1: 4.2677 GHz (backward error 7.78e-18)
- mode 2: 8.2389 GHz (backward error 1.71e-17)
- mode 3: 8.8496 GHz (backward error 4.93e-16)
- mode 4: 10.2414 GHz (backward error 1.62e-13)

Our simulated f0: 4.2677 GHz; error vs measured -27.04%; vs paper sim -25.82%; vs prior openEMS -17.76%.

