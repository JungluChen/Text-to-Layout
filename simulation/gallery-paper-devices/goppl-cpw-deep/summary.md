# Goppl 2008 CPW lambda/2 resonator — Palace rerun

- Device: l = 11380 um, w = 10 um, s = 6.6 um, Si 2000 um, eps_r = 11.6 (Goppl et al. 2008, JAP 104, 113904, Table I).
- Paper measured f0: 5.8491 GHz.
- Paper simulated f0 (double-layer FEM, eps_eff 5.22): 5.753 GHz (-1.64% vs measured).
- Prior openEMS FDTD (single-layer Si): 5.1895 GHz.
- Closed-form single-layer Si (eps_eff 6.45): 5.1864 GHz.
- Mesh: 74294 tets, bulk 400.0 um, edge 4.0 um, scale 2.0, order 1.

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

- mode 1: 4.7899 GHz (backward error 1.03e-17)
- mode 2: 6.1401 GHz (backward error 1.25e-17)
- mode 3: 8.0699 GHz (backward error 1.23e-17)
- mode 4: 9.6292 GHz (backward error 5.72e-14)
- mode 5: 11.7405 GHz (backward error 3.83e-12)

Our simulated f0: 4.7899 GHz; error vs measured -18.11%; vs paper sim -16.74%; vs prior openEMS -7.70%.
