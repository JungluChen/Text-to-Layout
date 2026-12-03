# Integration completion checklist

**Document class: GENERATED_DOCUMENTATION.** Generate with
`python scripts/generate_integration_checklist.py`; verify with `--check`.
This is the 100-slot user-requested candidate inventory, not a claim
that 100 distinct open-source projects exist or are installable.
Source hints in `targets.json` remain unverified until audited.

**Completed with full evidence: 33/100.**

Check a target only after source/license/version review, a typed adapter
using the shared evidence contract, an actual solver or tool execution,
a source-backed numerical comparison when applicable, and verified
platform operation. Record the implementation commit and evidence files
in `docs/integrations/completed.json`; a later documentation commit
records the implementation hash. Existing code or a doctor `FOUND`
probe alone does not satisfy this checklist.

## 1. Quantum Chip EDA, Layout & Device Toolkits

- [x] 001 KQCircuits — implementation `c6f023e9f69d7e353baa7b46ecc9694829c8ce51`; scope: straight CPW gap-mask generation and independent geometric readback only; no EM simulation or full-toolkit claim; evidence in `completed.json`.
- [x] 002 Qiskit Metal — implementation `dde9fcf56c84972fab804678272ed0f1a886062a`; scope: centred positive charge-pad and ground-pocket masks with typed dimensions; no fabrication junction, EM or full-toolkit claim; evidence in `completed.json`.
- [x] 003 pyEPR — implementation `4cd88ee4390d9f1353fdcca5dd036e1ef1acbba2`; scope: specified ideal one-mode full-cosine circuit diagonalization, two charge-insensitive benchmarks; no EM/HFSS extraction or measurement validation; evidence in `completed.json`.
- [x] 004 CircuitQ — implementation `0cc02e3b9b3639b38a3ef5046db7d352b550ab7f`; scope: specified ideal parallel LC circuit with SI/natural matrix equivalence and two repeated numerical benchmarks; no nonlinear/noise, EM or measurement claim; evidence in `completed.json`.
- [x] 005 scqubits — implementation `577471cd62e616facafbdea4a2e81e07a0c253e3`; scope: two fixed ideal ng=0 transmon spectra via the typed SI adapter, with cutoff/residual/Mathieu checks; no noise, EM, measurement or full-toolkit claim; evidence in `completed.json`.
- [x] 006 SQcircuit — implementation `e2f75ad56b00972530a9a1bbe9990f54e8476b97`; scope: two specified ideal parallel LC cases with explicit additional branch capacitance via public Hamiltonian and NumPy dense eigh; no nonlinear, EM, noise or measurement claim; evidence in `completed.json`.
- [x] 007 SQuADDS — implementation `1249e11bf067e98162f1c7c99869b10ac9864c6d`; scope: pinned offline measured-device metadata helpers and WM1 lookup only; PRIOR_ONLY data, no electrical reconstruction or solver validation; evidence in `completed.json`.
- [x] 008 QEDA — implementation `1fe0230d2810928c5f6d369194793780fb16438f`; scope: fixed two-pin passive PCB symbol/footprint generation from explicit dimensions with independent geometric readback; no IPC certification, electrical simulation, native KiCad import validation, or full-toolkit claim; evidence in `completed.json`.
- [x] 009 pycqed — implementation `0d8d4c1c918daff9457867f85af11b8b0bd66881`; scope: hanger-resonator S21 fit only: synthetic complex S21 generated with PycQED's own hanger model at predeclared truth, fitted back with PycQED's residual via lmfit, recovered f0/Q/Qe compared against truth plus a first-principles dip-depth check; no measurement control, instrument drivers, qubit object, EM, or full-toolkit claim; evidence in `completed.json`.
- [x] 010 Qiskit Dynamics — implementation `80013abf5921ee3ade9873616d4b03ee1fd224b6`; scope: two-level Rabi-oscillation solve only: fixed detuned drive, Solver evolution of |0> over one generalized Rabi period, solver P1(t) compared against the analytic two-level formula plus a norm check; no Lindblad/dissipative, pulse-schedule, JAX-backend, or full-toolkit claim; evidence in `completed.json`.

## 2. 2.5D / 3D EM & Multiphysics Field Solvers

- [x] 011 AWS Palace — implementation `48a4384d0a44769f29a60f56f46aa4b1dcef9ddd`; scope: official cavity2d eigenmode probe only: serial run of the pinned Palace 0.17.0 binary on upstream examples/cavity2d (closed PEC rectangular cavity, 1.0 m x 0.5 m, eps_r 2.08, loss tangent 0.0004), five lowest eigenfrequencies and quality factors parsed from Palace eig.csv/domain-E.csv and compared against the closed-form rectangular-cavity values and Q_d = 2500; no resonator benchmark, driven, electrostatic, or full-toolkit claim; evidence in `completed.json`.
- [x] 012 openEMS — implementation `de735911fda1e22fc0cd9de02806b07117c4f049`; scope: 02 CPW 50-ohm execution only: committed full-run Z0 extraction and a local 2026-12-02 smoke re-run; no resonator-path, no Octave render, no full-toolkit claim; evidence in `completed.json`.
- [x] 013 FasterCap — implementation `75e2ef0a37bf3f56123d7f203d9d87fc0f45c330`; scope: isolated-sphere capacitance probe only: deterministic 1280-panel icosphere (R = 1 m, air), FasterCap -b -a0.01, single diagonal capacitance parsed from stdout and compared against the exact analytic value C = 4*pi*eps_0*R; no IDC, dielectric-interface, mutual-capacitance, or full-toolkit claim; evidence in `completed.json`.
- [x] 014 FastHenry2 — implementation `7223dc61569c6d67a33a6daa9ff15bd5f9a70d5f`; scope: single-bar inductance probe only: deterministic straight copper bar (100 mm x 1 mm x 1 mm, single filament, 1 kHz), FastHenry 3.0.1, R and L parsed from Zc.mat and compared against exact DC resistance R = l/(sigma*w*h) and the Grover rectangular-bar self-inductance formula, plus the documented 3d_example2 cross-check at 330 MHz; no ground-plane, mutual-inductance, superconducting (WRCad), or full-toolkit claim; evidence in `completed.json`.
- [x] 015 Meep — implementation `c90e6348df49e363b8ad541a5e9b9fee5032a6bf`; scope: normal-incidence Fresnel reflectance probe only: deterministic Meep tutorial case 'Angular Reflectance Spectrum of a Planar Interface' (examples/refl-angular.py, -theta 0), 1d cell, Gaussian pulse spanning wavelengths 0.4-0.8 um, dispersionless dielectric n=3.5, P-polarisation, resolution 200, mean reflectance over 50 frequencies compared against the exact Fresnel value R = ((1-n)/(1+n))**2 = 0.3086419753; no waveguide, ring-resonator, Mie-scattering, adjoint-optimisation, or full-toolkit claim; evidence in `completed.json`.
- [x] 016 gprMax — implementation `34bbadddbb139764450f6a298471fd5a6a4dfdd1`; scope: official A-scan reflection probe only: deterministic gprMax tutorial case 'A-scan from a metal cylinder' (examples/gpr/basic/cylinder_Ascan_2D.in), PEC cylinder (r=10 mm, centre 90 mm deep) in a dielectric half-space (eps_r=6), 1.5 GHz Ricker Hertzian dipole, Tx-Rx separation 40 mm, 3 ns window; direct Ez peak in the documented 0.5-1.5 ns window and reflected Ez peak in the documented 1.8-2.6 ns window with opposite polarity, peak-time difference compared against the first-principles propagation-time difference 1.179762840845454 ns; no B-scan, antenna, dispersive-media, subgrid, GPU/MPI, or full-toolkit claim; evidence in `completed.json`.
- [x] 017 Elmer FEM — implementation `5056b73e0c580842c32c08f869d44a98a81d0130`; scope: upstream AnalyticalTest Poisson probe only: serial run of the pinned Elmer 26.2.1 binaries on upstream fem/tests/AnalyticalTest (steady-state 1D heat equation on a unit beam, 1.0 x 0.1, 100 x 2 linear elements, unit heat source, unit conductivity, T=0 at both ends), ElmerSolver's own reference-norm and analytic-solution comparisons against T(x) = 0.5*x*(1-x) with TEST.PASSED == 1 and the first-principles discrete RMS 0.09083405198492468; no electrostatics, magnetostatics, structural-mechanics, fluid-dynamics, transient, MPI, ElmerGUI, or full-toolkit claim; evidence in `completed.json`.
- [x] 018 MFEM — implementation `bade7523e882c943837626a4b380ae0c520c19ae`; scope: upstream ex1 Poisson probe only: serial run of the pinned MFEM 4.10 ex1 binary on upstream data/inline-quad.mesh (unit square 1.0 x 1.0, 4 x 4 quadrilaterals, -Delta u = 1, u = 0 on the boundary, order 1, 5 uniform refinement levels to 16,384 elements, 129 x 129 vertices, 16,641 true unknowns), with the independently re-read sol.gf centre value and discrete L2 norm compared against the first-principles Fourier-series exact solution (centre 0.07367135126666945, L2 norm 0.04126148960856897); no electromagnetics, elasticity, fluids, transient, MPI, GPU, or full-toolkit claim; evidence in `completed.json`.
- [ ] 019 scuff-em — source/license, adapter, execution, comparison and platform acceptance pending.
- [x] 020 FEniCS — implementation `5a0076216a2dcd2143ed3c65582689588387db33`; scope: upstream sine Poisson probe only: serial run of the pinned DOLFINx 0.11.0 conda-forge Python on poisson.py (-Delta u = 2*pi^2*sin(pi*x)*sin(pi*y) on the unit square 1.0 x 1.0, u = 0 on the boundary, CG1, 32 x 32 triangles, 2,048 cells, 1,089 vertices, 1,089 unknowns, serial LU via PETSc), with the independently re-read fenics_solution.json centre value and L2 norm compared against the exact sin(pi*x)*sin(pi*y) solution (centre 1.0, L2 norm 0.5); no electromagnetics, elasticity, fluids, transient, MPI, or full-toolkit claim; evidence in `completed.json`.

## 3. Microwave, RF Network Analysis & Impedance Synthesis

- [x] 021 scikit-rf — implementation `46c8f500b24fb0f225f4087501eb244fa72f543c`; scope: upstream line/short probe only: serial run of the pinned scikit-rf 2.3.0 Python on skrf_probe.py (matched lambda/4 line and shorted lambda/8 line on a lossless 50-ohm TEM medium, gamma = 1j*2*pi*f/c, 1-10 GHz, 901 points, 5 GHz check), with the independently re-read line.s2p/dshort.s1p S-parameters compared against the exact transmission-line values (S11 = 0, S21 = -j; shorted stub S11 = +j); no calibration, de-embedding, vector fitting, or full-toolkit claim; evidence in `completed.json`.
- [x] 022 Qucs-S — implementation `46c95bc05d7cb4598b60be3f7495417ce0172c45`; scope: qucsator RC AC-sweep probe only: serial run of the pinned qucsator 1.0.8 backend (Qucs-S 26.2.0 AppImage) on qucs_rc_ac.net (series RC low-pass, R = 1 kOhm, C = 10 nF, Vac 1 V, AC log sweep 1 kHz to 1 MHz, 101 points), with the independently re-read Qucs dataset transfer function H(f) = out.v/in.v compared against the exact first-principles RC values (worst |complex error| 1.5700924586837752e-16) and the source-current KCL check; no GUI, ngspice/Xyce/SpiceOpus-kernel, transient, S-parameter, noise, or full-toolkit claim; evidence in `completed.json`.
- [ ] 023 TxLine CLI — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 024 rfplot — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 025 Schematic-to-Layout — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 026 CoupledLines — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 027 FilterSolutions-Clone — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 028 SmithPredictor — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 029 PySmith — source/license, adapter, execution, comparison and platform acceptance pending.
- [x] 030 ATLC (Arbitrary Transmission Line Calculator) — implementation `ca29678266d11a504ccd4bfad52cbbd7e18c46d8`; scope: coaxial-line characteristic-impedance probe only: pinned ATLC 4.6.1 run of the upstream man-page example 1 (create_bmp_for_circ_in_circ 12 3.9 0 1.0, centred coax, D = 12, d = 3.9, Er = 1.0), with the independently re-read bitmap geometry and Zo = 67.390 Ohms compared against the exact first-principles value 67.389153 Ohms (relative error 1.26e-05); no directional-coupler, field-map, or full-toolkit claim; evidence in `completed.json`.

## 4. Layout Compilation, Geometry Cores & Meshing

- [x] 031 gdsfactory — implementation `9e970ea9f249485083d64d93288bb503b4d0fff9`; scope: rectangle-geometry probe only: pinned gdsfactory 9.43.0 build of GdsfactoryProbe (explicit 100x50 um polygon on (1,0) plus gf.components.rectangle 60x30 um on (2,0) referenced at (200,100) um), written with write_gds(..., with_metadata=False); the GDS was independently re-read with a stdlib GDSII parser and the per-layer vertex sets, bounding boxes, and shoelace areas agree exactly with the predeclared geometry (total area 6800.0 um^2, relative error 0.0) and with gdsfactory's own reported bbox/areas; no routing, netlist, port, cross-section, or full-toolkit claim; evidence in `completed.json`.
- [x] 032 kfactory — implementation `444e95819a0b433764c89be9f2cf524f361fd941`; scope: rectangle-geometry probe only: pinned kfactory 2.5.3 build of KfactoryProbe (explicit 100x50 um box on (1,0) plus KfactoryRect cell 60x30 um box on (2,0) instantiated at (200,100) um), written with KCell.write(..., set_meta_data=False); the GDS was independently re-read with a stdlib GDSII parser and the per-layer vertex sets, bounding boxes, and shoelace areas agree exactly with the predeclared geometry (total area 6800.0 um^2, relative error 0.0) and with kfactory's own reported bbox/areas; no routing, cross-section, netlist, port, boolean, DRC, or full-toolkit claim; evidence in `completed.json`.
- [x] 033 KLayout — implementation `ed1933e7ab3fc98b91ca18411198eef103f38f7a`; scope: rectangle-geometry probe with DRC width checks only: pinned KLayout 0.30.9 build of KlayoutProbe (explicit 100x50 um box on (1,0) plus KlayoutRect cell 60x30 um box on (2,0) instantiated at (200,100) um), written with Layout.write; Region.width_check 10 um rule passes on both layers (0 violations) and the deliberately failing 60 um rule on (1,0) and 40 um rule on (2,0) each report exactly 1 violation; the GDS was independently re-read with a stdlib GDSII parser and the per-layer vertex sets, bounding boxes, and shoelace areas agree exactly with the predeclared geometry (total area 6800.0 um^2, relative error 0.0) and with KLayout's own reported bbox/areas; no routing, cross-section, netlist, port, LVS, GUI, boolean, or full-toolkit claim; evidence in `completed.json`.
- [x] 034 PHIDL — implementation `97edbbc6f86fa17a2b15465e209e5b18d5a98f31`; scope: rectangle-geometry probe only: pinned PHIDL 1.7.2 build of PhidlProbe (pg.rectangle 60x30 um on (2,0) as PhidlRect plus explicit 100x50 um polygon on (1,0), referenced at (200,100) um), written with Device.write_gds(cellname='PhidlProbe'); the GDS was independently re-read with a stdlib GDSII parser and the per-layer vertex sets, bounding boxes, and shoelace areas agree exactly with the predeclared geometry (total area 6800.0 um^2, relative error 0.0) and with PHIDL's own reported bbox and total area; no routing, port, boolean, klayout-helper, text, waveguide, or full-toolkit claim; evidence in `completed.json`.
- [x] 035 Gdspy — implementation `44f784283c7a835819419eb097599623e1e9d906`; scope: boolean-geometry probe only: pinned Gdspy 1.6.13 build of GdspyProbe (gdspy.boolean('or') of Rectangle (0,0)-(60,50) and Rectangle (40,0)-(100,50) on (1,0) as the 100x50 um rectangle, plus explicit Polygon (200,100)-(260,130) on (2,0), plus CellReference to GdspyRect (Rectangle (0,0)-(40,20) on (3,0)) at origin (300,0)), written with GdsLibrary.write_gds('GdspyProbe.gds'); the GDS was independently re-read with a stdlib GDSII parser and the per-layer vertex sets, bounding boxes, and shoelace areas agree exactly with the predeclared geometry (total area 7600.0 um^2, relative error 0.0) and with Gdspy's own reported bbox/total area and its own re-read of the written file (GdsLibrary.read_gds); no offset, text, path, flexpath, other-boolean, label, viewer, or full-toolkit claim; evidence in `completed.json`.
- [x] 036 Shapely — implementation `6e825137f2b9d76a82635c5c95345a23addb8e7f`; scope: boolean/buffer-geometry probe only: pinned Shapely 2.2.0 build of ShapelyProbe (A=box(0,0,60,50), B=box(40,0,100,50), C=Polygon (200,100)-(260,130); A.union(B) as the 100x50 um rectangle (5000.0 um^2), A.intersection(B) (1000.0 um^2), A.difference(B) (2000.0 um^2), A.symmetric_difference(B) (4000.0 um^2, MultiPolygon), A.buffer(10, join_style='mitre') as the 80x70 um rectangle (5600.0 um^2), unary_union([A, B]) (5000.0 um^2), plus explicit C (1800.0 um^2); total 6800.0 um^2), written with shapely.to_wkt('ShapelyProbe.wkt'); the WKT was independently re-read with a stdlib WKT parser and the per-geometry vertex sets, bounding boxes, and shoelace areas agree exactly with the predeclared geometry (total area 6800.0 um^2, relative error 0.0) and with Shapely's own reported areas/bounds and its own WKT re-read of the written file (shapely.from_wkt); no STRtree, vectorized API, plotting, other-predicate, WKB/GeoJSON, or full-toolkit claim; evidence in `completed.json`.
- [x] 037 Clipper2 — implementation `d05b63c57654d175c145455a24923efe65246bea`; scope: boolean/offset-geometry probe only: pinned pyclipper2 0.0.8 (Clipper2 1.5.4) build of Clipper2Probe (A=(0,0)-(60,50), B=(40,0)-(100,50), C=Polygon (200,100)-(260,130) on a 1000 units/um int64 grid; union([A, B]) as the 100x50 um rectangle (5000.0 um^2), intersection([A], [B]) (1000.0 um^2), difference([A], [B]) (2000.0 um^2), xor_([A], [B]) (4000.0 um^2, two 2000.0 um^2 paths), inflate_paths([A], 10 um, MITER, POLYGON) as the 80x70 um rectangle (5600.0 um^2), plus explicit C (1800.0 um^2) and point_in_polygon probes (IS_INSIDE/IS_OUTSIDE); total 6800.0 um^2), written as plain-text paths ('Clipper2Probe.txt'); the text was independently re-read with a stdlib path parser (collinear-point normalisation) and the per-geometry vertex sets, bounding boxes, and shoelace areas agree exactly with the predeclared geometry (total area 6800.0 um^2, relative error 0.0) and with Clipper2's own reported areas/bounds and its own area re-read of the written file (pyclipper2.area), and with the retained Shapely #036 run record on the same geometry; no RectClip, Minkowski, triangulation, variable-offset, C#/Delphi, or full-toolkit claim; evidence in `completed.json`.
- [x] 038 Trimesh — implementation `0e3dc261ff6625c2e3856579adcd54223fa08e88`; scope: box/cube/STL-geometry probe only: pinned trimesh 4.12.2 (the uv.lock version, so the live test executes in CI) build of TrimeshProbe (a 2x3x4 um box, volume 24.0 um^3, area 52.0 um^2, and a 1x1x1 um unit cube, volume 1.0 um^3, area 6.0 um^2, both centred on the origin; each watertight with consistent winding, Euler number 2, 8 vertices, 12 faces, centre of mass at the origin; total volume 25.0 um^3), the box written as binary STL ('TrimeshProbe.stl', 684 bytes, 12 triangles); the STL was independently re-read with a stdlib binary-STL parser (volume by the divergence theorem, area from triangle cross products) and the recomputed volume/area, bounds, and vertex set agree exactly with the predeclared analytic values (total volume 25.0 um^3, relative error 0.0) and with Trimesh's own reported volume/area and its own load re-read of the written file; no boolean, convex-hull, ray-query, voxelisation, smoothing, scene, or full-toolkit claim; evidence in `completed.json`.
- [x] 039 Gmsh — implementation `e3aa9a1db65ef1ed1215905b155ed6beeb9b1185`; scope: unit-cube mesh probe only: pinned gmsh 4.15.2 (the uv.lock version, also the upstream latest; GitLab tag gmsh_4_15_2, commit 657c8e915f60405e6cad0c8ec7faf812bfff1a60, GPL-2.0-or-later) OCC build of a 1x1x1 um unit cube at the origin corner, meshed in 3D at characteristic length 0.5 um (341 nodes, 1140 tetrahedra, 540 surface triangles, 72 edge lines, 8 point elements; volume 1.0 um^3, area 6.0 um^2, bounds (0,0,0)-(1,1,1)), written as ASCII MSH 4.1 ('GmshProbe.msh', 50,449 bytes); the MSH was independently re-read with a stdlib MSH 4.1 parser and the recomputed volume/area, bounds, and element counts agree exactly with the predeclared analytic values (relative error 0.0) and with Gmsh's own in-memory node/element data; no CAD-boolean, refinement-study, second-order-element, physical-group, solver-coupling, or full-toolkit claim; evidence in `completed.json`.
- [x] 040 OpenCASCADE — implementation `1c86c98d0e3de9f83cd7d50b81d1d62d857bfba1`; scope: box + boolean-fuse B-Rep probe only: pinned pythonocc-core 8.0.1.2 (OCCT 8.0.1; conda-forge builds pythonocc-core-8.0.1.2-novtk_h7a2a5ce_1 / occt-8.0.1-novtk_h6e372de_101; OCCT LGPL-2.1-only with the Open CASCADE exception, pythonocc-core LGPL-3.0-or-later; upstream latest pythonocc-core 8.0.1.2, kernel 8.0.2 one patch ahead) build of a 2x3x4 um box at the origin corner (volume 24.0 um^3, area 52.0 um^2, centre of mass (1.0, 1.5, 2.0), bounds (0,0,0)-(2,3,4)) and the fuse of two 2x2x2 um boxes into the 3x2x2 um union (volume 12.0 um^3, area 32.0 um^2, centre of mass (1.5, 1.0, 1.0), bounds (0,0,0)-(3,2,2), 14 faces), tessellated to 28 triangles (16 vertices) and written as BRep ('OpenCascadeProbe.brep', 8,433 bytes, sha256 870df95f514cb5dd54494e357b0a71eaa6bb40a0e1874fd29a4713edfe001014); the triangulation was independently re-read with stdlib math (volume 12.0 um^3, area 32.0 um^2, bounds exact) and the BRep file re-imported and re-measured (volume 11.999999999999995 um^3, area 32.0 um^2), all agreeing with the predeclared analytic values within 1e-9 relative (bounds within 1e-6 um absolute) and with OCCT's own in-memory measurements; no STEP/IGES, cut/common-boolean, refinement-study, solver-coupling, or full-toolkit claim; evidence in `completed.json`.

## 5. Superconducting Electronics & RSFQ SPICE Engines

- [x] 041 JoSIM — implementation `be3c96b6c331f4482ea7d09e54a510c405744a81`; scope: single-JJ RSJ transient probe only: pinned prebuilt josim-cli 3.1.0 (tag v3.1.0, commit 098537c1e59f4e6ac68a207ba716155ce6cf8c34, MIT; release archive JoSIM-v3.1.0-linux-x64-rhel6.tar.gz sha256 ddb1eec2d577defd20c552dbdac2bd194b4d427fc340e69c8e071b5ebbb3a17a; binary sha256 62b3c43fbea1ebb57e3685f52f0124e6d0f7b35901dac1a7a5c3efa2a622a6f8; upstream latest 3.1.0, no pin-vs-latest gap) run on a single overdamped Josephson junction (RTYPE=0, Ic 100 uA, R0 = RN = 5 ohm, C = 0), DC-biased at 200 uA, .tran 0.05p 500p DST, 10,000 samples on the uniform 0.05 ps grid (CSV 390,020 bytes, sha256 1e8bec9296a8dcbc5bbbe7c8f81e48bb34293c018fce64924853cc504ab7a5ea); settled 100-500 ps window (8,000 samples): mean voltage 866.0521 uV against the RSJ truth 866.0254 uV (relative error 3.086e-05), voltage integral 3.4637755017e-13 V*s against the flux-quantum pulse-area identity (Phi0/2*pi)*Delta_phi = 3.4637890540e-13 V*s (relative error 3.913e-06, Delta_phi 1052.4844 rad), sampled extrema exactly 500 uV / 1500 uV; all 7 gates pass at 1%; repeat run byte-identical; no SFQ logic cell, JTL, SQUID, noise, sweep, or full-toolkit claim; evidence in `completed.json`.
- [ ] 042 PSCAN2 — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 043 WRspice — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 044 XicTools — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 045 SuperCAD — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 046 JSIM — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 047 SPiCE-J — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 048 SFQex — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 049 ColdSPICE — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 050 CryoPDK — source/license, adapter, execution, comparison and platform acceptance pending.

## 6. Analog, Mixed-Signal & General SPICE Simulators

- [ ] 051 ngspice — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 052 Xyce — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 053 PySpice — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 054 OpenVAF — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 055 Xschem — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 056 SPICE OPUS — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 057 Ahkab — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 058 PyCircuit — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 059 Qucs — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 060 GnuCAP — source/license, adapter, execution, comparison and platform acceptance pending.

## 7. Physical Design, Routing & VLSI Signoff

- [ ] 061 OpenROAD — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 062 OpenLane — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 063 Magic VLSI — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 064 Netgen — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 065 ALIGN — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 066 SiliconCompiler — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 067 BAG Framework — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 068 gds2parasitics — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 069 OpenFASoC — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 070 CLayout — source/license, adapter, execution, comparison and platform acceptance pending.

## 8. AI Placement, Spatial Routing & Design Automation

- [ ] 071 AlphaChip / Circuit Training — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 072 DREAMPlace — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 073 AutoCkt — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 074 RL-Router — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 075 GLayout — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 076 Generative AI for Physical Design Benchmark — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 077 RouteNet — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 078 CongestionNet — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 079 GraphSAGE-EDA — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 080 Chip-LLM — source/license, adapter, execution, comparison and platform acceptance pending.

## 9. Commercial EDA Bridges & Interoperability

- [ ] 081 PyAEDT — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 082 CST Python Bridge — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 083 Keysight ADS Python Bridge — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 084 Cadence SKILL-to-Python Bridge — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 085 PyKLayout — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 086 SonnetLab — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 087 PDKMaster — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 088 GDS2Touchstone — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 089 VirtuosoBridge — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 090 Calibre-Interface — source/license, adapter, execution, comparison and platform acceptance pending.

## 10. 3D Visualization, Diagnostics & Workflow Auditing

- [ ] 091 PyVista — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 092 Meshio — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 093 Mayavi — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 094 Three.js GDS Viewer — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 095 Plotly — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 096 Rich — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 097 LangGraph — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 098 HDF5 / h5py — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 099 Zarr — source/license, adapter, execution, comparison and platform acceptance pending.
- [ ] 100 Netron — source/license, adapter, execution, comparison and platform acceptance pending.
