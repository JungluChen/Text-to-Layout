# gds2parasitics — gds2Para (purdue-onchip/gds2Para)

Full-wave electromagnetic parasitic extraction from GDSII layout:
gds2Para parses a GDSII file, meshes the layout, runs a finite-difference
time-domain (FDTD) electromagnetic simulation, and extracts the two-port
Z/Y parameters into an Xyce subcircuit (`.cir`) and a SPEF file. It is the
layout-to-parasitics step of a superconducting / IC design flow: layout in,
R/C (and L) parasitics out.

## Source, license, version (reviewed 2026-12-04)

| Item | Finding |
| --- | --- |
| Upstream | `purdue-onchip/gds2Para` — "GDSII File Parsing, IC Layout Analysis, and Parameter Extraction" (Purdue On-Chip / Yichuan Chen et al.) |
| Pinned version | master commit `974914e2e6349b9e18eef05642057a8b655efc59`, 2026-11-28 (no releases; pinned by full commit SHA). Tarball sha256 `3afdd8f40413e9f4bc6473736bfee7d81919ab27a6ba9212f905b8b3a46fbb59` |
| License | **GPL-2.0-only** — the `LICENSE` file at the pinned tree is the GNU General Public License Version 2, June 1991 text; the GitHub license field reports `GPL-2.0`. There is no "or later" clause in the tree. |
| Integration mode | External binary only (`LayoutAnalyzer`), invoked as a subprocess through `mpirun -np 1`. The adapter never imports, links, or vendors gds2Para code, and the core works without the plugin (lazy import). Same pattern as the Xyce / OpenVAF rows in `docs/simulators/licenses.md`. |

### License flag for the parent decision

GPL-2.0-only is an OSI-approved copyleft license, so the integration is
unblocked on the same terms as the earlier GPL items (#039 Gmsh,
#060 GnuCAP). Two points are recorded, not hidden:

1. The upstream makefile **statically links Intel MKL** (`libmkl_intel_ilp64.a`,
   `libmkl_core.a`, `libmkl_sequential.a`). MKL is distributed by Intel
   under the Intel Simplified Software License — free to use and
   redistribute, but not OSI open source. The installed `LayoutAnalyzer`
   binary therefore contains MKL object code. This is upstream's own build
   choice (the makefile links MKL in the live `-s` path: `matrixCon.cpp`
   and `generateStiff.cpp` call `mkl_sparse_*`); Text-to-Layout does not
   distribute the binary — it is built on demand on the user's machine by
   the install script, from the pinned upstream tree.
2. The install is opt-in and isolated (`$HOME/.cache/textlayout-gds2parasitics`);
   no gds2Para code is shipped in the repo.

## Dependency pins (all verified by sha256 before use)

| Dependency | Pin | License | Role |
| --- | --- | --- | --- |
| gds2Para | master `974914e…` (2026-11-28), tarball sha256 `3afdd8f4…` | GPL-2.0-only | the extractor itself |
| HYPRE | v2.32.0 (`80b4804e…`), sha256 `0725ce4f…` | Apache-2.0 / MIT (dual) | sparse linear solver (IJMatrix / BoomerAMG) |
| Limbo | 3.3.0 (`64b1b410…`), sha256 `125359bb…` | MIT | GDSII / LEF / DEF parsers |
| Parser-SPEF | master `ae991525…`, sha256 `52e305c1…` | MIT | header-only SPEF parser |
| Intel oneAPI MKL | latest from the Intel oneAPI apt repo (`intel-oneapi-mkl-devel`, 2026.2.2) | Intel Simplified Software License (free to use; not OSI) | sparse BLAS used by the FDTD solve |
| Eigen 3.4.0, Boost 1.83, OpenMPI 4.1.6 | system packages (Ubuntu noble) | MPL-2.0 / BSL-1.0 / BSD-style | dense linear algebra, headers, `mpirun` |

HYPRE is pinned at v2.32.0 rather than the latest v3.2.1 for IJMatrix /
BoomerAMG API stability; Limbo 3.3.0 is the version named by upstream's
`INSTALL.md` steps 12–14.

## Distinct capability (not a duplicate)

- #063 Magic: rule-based parasitic extraction (capacitance from geometric
  rules, no EM solve). gds2Para is a **full-wave** extractor: it runs an
  FDTD simulation and derives Z/Y from the fields, so it captures
  frequency-dependent behaviour and coupling that rule extraction cannot.
- #064 Netgen: LVS (netlist comparison), not extraction.
- #031 gdsfactory: GDS generation / reading, not parasitic extraction.
- #067 BAG Framework: template layout generation (no simulation at all).

The probe for #068 is therefore a numeric comparison against hand
computation, not a re-run of any earlier probe.

## Smoke case (fixed, predeclared)

A single metal strip, 100 µm × 10 µm × 0.285 µm, GDS layer 1 (`ILDM1`),
x 150–160 µm, y 0–100 µm, cell `singleStrip`, library `testmodel`,
UNITS 1e-6 m (user) / 1e-9 m (database). Upstream's shipped
`singleStrip_100.sim_input` is used with **one minimal correction**
(8-layer stack, near/far ports at x=155 µm, y=0/100 µm, 5 frequencies
10–50 GHz linear). Run: `mpirun -np 1 LayoutAnalyzer -s strip.gds
strip.sim_input strip.cir`, plus a `-r` readback of upstream's
`inv.gds`.

**Upstream sim_input gap (recorded, not worked around silently):**
upstream's port return z is 0.00 for the first pair of each port and
+1.020 for the second pair, and neither can be located by the pinned
build. The ground-plane conductor's mesh nodes exist only on the
bottom z-plane (z = −0.296 µm, the ground plane's bottom), so a return
at z = 0.00 maps to mesh z-index 1, which holds no conductor node;
`findPortNode` walks down to index 0, finds the node, and then returns
failure because its post-walk check treats `z2n == 0` as "walked off
the bottom". The second pair's return at z = +1.020 (ILDM2's bottom)
fails the same way: ILDM2 is a uniform stack layer with no conductor
nodes at all (only 2 isolated conductors exist: ground and strip), and
the upward walk finds nothing before the top plane. Both returns are
therefore set to −0.296 µm, where the reference conductor's nodes
actually are; the stack, frequencies, TOTAL SIZE, port x/y, supply z
(+0.12 / +0.405), multiplicity 2, and flags are unchanged. Verified:
the verbatim sim_input exits 1 ("Port node could not be located
within a conductor"), the corrected one exits 0 and writes
`strip.cir`.

**Upstream GDS gap (recorded, not worked around silently):** upstream's
shipped `singleStrip_100.gds` contains no conductor polygon (only 3 TEXT
labels) and `singleStrip.gds` is empty, so neither can be the extraction
input. The strip polygon is authored by the adapter's own stdlib GDS
writer (zero timestamps, byte-deterministic, 184 bytes) — the geometry
under test is the one declared in this section.

Hand computation (first principles, predeclared before the run):

- Parallel-plate capacitance to the ground plane (ILD0, eps_r 8.0,
  0.12 µm above ground):
  `C_pp = eps0 · 8.0 · (100e-6 · 10e-6) / 0.12e-6 = 5.902792e-13 F`
  (0.5903 pF).
- DC resistance (copper, 5.8e7 S/m):
  `R_dc = 100e-6 / (5.8e7 · 10e-6 · 0.285e-6) = 0.604961 Ω`.
- Skin depth at 10 GHz is 0.661 µm > 0.285 µm metal thickness, and the
  100 µm strip is electrically tiny at 10 GHz, so the 10 GHz fit is
  quasi-static.

Gates (10 GHz, the lowest sweep frequency):

- `0.2 · C_pp <= C_total <= 3 · C_pp`, where `C_total` is the total
  shunt capacitance to ground from the common-mode Y rows
  (`Im{Y11+Y12+Y22+Y21} / (2·π·10 GHz)`). The parallel-plate value is
  the ideal infinite-ground value; the pinned solver's FDTD mesh (one
  z-cell across ILD0, ground plane truncated to the strip footprint)
  extracts a systematically smaller capacitance — measured 0.38× C_pp
  on the smoke case, stable across three geometries (0.380 at
  100×10 µm, 0.367 at 100×20 µm, 0.380 at 200×10 µm) while scaling
  with area (1.93× for 2× width, 2.00× for 2× length) — so the band
  verifies the right order of magnitude; 3× is a generous upper bound
  for a 10 µm strip 0.12 µm above ground. The measured 0.38 factor is
  a documented solver characteristic, not a theoretical prediction.
- `|R_series − R_dc| / R_dc ≤ 50%`, where `R_series = Re{−1/Y12}`
  (the π-equivalent series branch of the two-port).
- Reciprocity `|Z12 − Z21| / |Z12| ≤ 5%` (solver self-consistency).
- GDS re-read: 1 BOUNDARY on layer 1, bbox (150, 0)–(160, 100) µm,
  area 1000.0 µm², UNITS 1e-6 / 1e-9.
- `inv.gds` re-read: cells `via` + `inv1`, 62 BOUNDARY, 10 PATH,
  2 SREF.
- `.cir`: `.subckt singleStrip near far`, at least one R and at least
  one C-or-L element, all values finite and positive.

### Observed run

- `LayoutAnalyzer --version`: `0.2` (binary sha256
  `f421985051bedb76fa300bacbe4b9c5f992b14ed6052f4c72b8fdf80544fca79`).
- 10 GHz Z: Z11 = (0.153632, −70.9831), Z12 = (−0.0649115, −70.9831),
  Z21 = (−0.0646445, −70.9831), Z22 = (0.15394, −70.9831) Ω.
- C_total = 2.242152e-13 F (0.5903 pF hand value C_pp =
  5.902792e-13 F), C_total / C_pp = 0.380, inside [0.2×, 3×].
  C1g = 1.122551e-13 F, C2g = 1.119601e-13 F.
- R_series = 0.437127 Ω, R_series / R_dc = 0.723 (R_dc = 0.604961 Ω),
  within 50%.
- Reciprocity |Z12−Z21|/|Z12| = 3.76e-06 (≤ 5%).
- Z12 cross-check R = 0.2596 Ω (0.594× R_series, within the 50%
  diagnostic band).
- `.cir`: 328 bytes, sha256
  `b629acae08bc682953a4942ecd9d013123aabe98f688df17abb08d62817d767d`,
  `.subckt singleStrip near far`, 3 R, 2 C, 1 L (C1 = C2 =
  4.48431e-13 F, L1 = 1.12973e-09 H, R1 = 11.2544, R2 = 15.4373,
  R3 = 11.2156 Ω — recorded, not compared; see the Xyce-writer caveat).
- stdout: 8988 bytes, sha256
  `fd5d942488586462f6299581510df5ada8473fcd6ef8f411a8a163b01013c3b0`.
- Runtime 2.9 s canonical, 2.6 s repeat. Peak RSS 51.31 MB canonical,
  136.68 MB repeat (max of the largest solver child so far).
- All 17 gates pass; repeat run reproduces every number (C, R, Z,
  areas). The `.cir` Date line is uninitialized garbage that differs
  per run and the stdout carries timing lines, so the repeat is
  byte-identical for the GDS, identical for the `.cir` after masking
  its Date line, and identical for the stdout Z-blocks — not for the
  raw file bytes.

### Upstream Xyce-writer caveat (read before trusting `.cir` values)

The pinned tree builds with `EIGEN_SPARSE` commented out, so the dense
branch of `computeYBusFromParam` fills the capacitance matrix with
`−1 / (Im{Y} · 2πf)` and `toXyce` may emit capacitors as inductors of
numerically equal value. The `.cir` file is therefore recorded as an
artifact and gated only on structure (subcircuit, ports, element
presence, finite positive values) — the numeric comparison is done on
the stdout Z-parameters, not on the `.cir` values. This is an upstream
quirk of the pinned tree, not an adapter error.

## Scope

gds2Para is a full-wave GDSII parasitic extractor; in Text-to-Layout it
extracts R/C parasitics from layout into a SPICE subcircuit. This item
covers: the `LayoutAnalyzer` binary built from the pinned tree in an
isolated prefix, the adapter (`src/textlayout/solvers/gds2parasitics_adapter.py`),
the single-strip smoke case with hand-computed comparison, the `inv.gds`
readback, and the Linux platform record.

## Remaining scope

- Platforms other than Linux (macOS / Windows) were not run.
- SPEF output parsing is not exercised (Parser-SPEF is built as a
  dependency of the upstream build, but the smoke case compares the
  stdout Z-parameters and the `.cir` structure, not a SPEF file).
- The Xyce-writer dense-branch quirk above is documented, not fixed
  upstream; a future item could pin a tree with `EIGEN_SPARSE` enabled
  and compare `.cir` values directly.
- Larger layouts (multi-net, via stacks) and the full 5-frequency sweep
  fit were not run; only the 10 GHz point is compared.
- The MKL static-link license note above is flagged for the parent
  decision.
