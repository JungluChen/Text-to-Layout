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

## Palace modes

- mode 1: 4.2677 GHz (backward error 7.78e-18)
- mode 2: 8.2389 GHz (backward error 1.71e-17)
- mode 3: 8.8496 GHz (backward error 4.93e-16)
- mode 4: 10.2414 GHz (backward error 1.62e-13)

Our simulated f0: 4.2677 GHz; error vs measured -27.04%; vs paper sim -25.82%; vs prior openEMS -17.76%.
