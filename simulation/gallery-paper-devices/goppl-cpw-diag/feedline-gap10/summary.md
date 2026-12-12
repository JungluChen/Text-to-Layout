# Goppl 2008 CPW lambda/2 resonator — Palace rerun

- Device: l = 11380 um, w = 10 um, s = 6.6 um, Si 500 um, eps_r = 11.6 (Goppl et al. 2008, JAP 104, 113904, Table I).
- Box: half-length 6828 um, half-width 1200 um; ground outer edge 1200.0 um.
- Ends: coupling gap 10 um, feedlines to 6828 um, grounds to the walls.
- Paper measured f0: 5.8491 GHz.
- Paper simulated f0 (double-layer FEM, eps_eff 5.22): 5.753 GHz (-1.64% vs measured).
- Prior openEMS FDTD (single-layer Si): 5.1895 GHz.
- Closed-form single-layer Si (eps_eff 6.45): 5.1864 GHz.
- Mesh: 61874 tets, bulk 400.0 um, edge 4.0 um, scale 2.0, order 1.
- Error taxonomy: error_class=modelling, error_bound_pct=null (UNRESOLVED_SYSTEMATIC: residual gap vs the single-layer conformal/openEMS value is not yet localised; do not quote 4.2677 GHz as the device frequency).

## Systematic note

The 550 nm thermal oxide is NOT modelled: a 0.55 um layer over an
11.38 mm device cannot be meshed at the CPW edge size without an
explosion in element count. The oxide pulls field out of the Si
(eps 3.78 vs 11.6) and lowers eps_eff from 6.45 to 5.22, which is
the whole -11% gap between the single-layer value (~5.19 GHz) and
the measured 5.8491 GHz. The paper's own FEM bridges the gap
(-1.64%). This run is therefore a solver cross-check (Palace vs
prior openEMS), not a replication of the measured frequency. The
resonator is modelled straight; the paper's meander fold shape is
not dimensioned in the paper and affects f0 only at second order.

## Palace modes

- mode 1: 4.7107 GHz (backward error 1.72e-17)
- mode 2: 8.5351 GHz (backward error 3.09e-17)
- mode 3: 9.1993 GHz (backward error 9.07e-16)
- mode 4: 10.7420 GHz (backward error 5.71e-13)

Our simulated f0: 4.7107 GHz; error vs measured -19.46%; vs paper sim -18.12%; vs prior openEMS -9.23%.
