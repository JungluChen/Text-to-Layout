# Process-aware design gallery

The gallery shows how the **same design intent changes shape when the
process premise changes**. Every entry states its premise, generates a
layout under that premise, verifies it with DRC-style checks derived
from the profile, and states what fails if a premise is violated. A
design claims validity only under its stated premises; nothing here is
fabrication-proven.

The profiles are typed frozen Pydantic data in
`src/textlayout/process_gallery/` (`models.py`, `profiles.py`,
`rules.py`), mirroring `src/textlayout/pdk/models.py`
(`extra="forbid"`, mandatory source fields, ranges not constants). A
profile is a **PDK reference, not a copy**: `profile_to_pdk()` projects
worst-case rules into an illustrative PDK (`src/textlayout/knowledge/
pdks/gallery_p*.yaml`); the profile keeps the methods, undercut,
forbidden combos and cannot-do list that a PDK cannot express.

Source for every parameter range: `~/workspace/goals/text-to-layout-q1/
files/process-profiles-research.md` (§9 profiles, §13 device-paper
process records, §14 comparison readiness). Forbidden combinations
F1–F14 live in `src/textlayout/process_gallery/models.py`.

## Profiles

| Profile | Process | Min feature | Min spacing | Overlay | Film | Undercut | Junction area |
|---|---|---|---|---|---|---|---|
| P1 | University optical evaporation lab (Göppl 2008) | 2.0 µm | 2.0 µm | 0.5 µm | 100–400 nm | 0.5–1 µm | 0.04–0.25 µm² |
| P2 | E-beam Manhattan junction lab | 1.0 µm | 1.0 µm | 0.02–0.05 µm | — | — | 0.1–0.5 µm² |
| P3 | Sputtered Nb etch fab (SIMIT Nb04) | 0.5–1.0 µm | 0.8–1.0 µm | 0.05–0.1 µm | 150–300 nm | 0 (dry etch) | 0.25–0.36 µm² |
| P4 | Ta-on-sapphire high-coherence lab (Place 2021, Wang 2022) | 1.0 µm | 1.0 µm | 0.05–0.5 µm | 100–200 nm | — | — |
| P5 | Ta-on-silicon wafer-scale lab — **RECORD, not typical** (Q up to 2.5×10⁷, T₁ up to 1.68 ms) | 1.0 µm | 1.0 µm | 0.05–0.5 µm | — | — | — |
| P6 | Overlap-junction minimal-infrastructure lab (Bal et al. 2024) | 1–2 µm | 2.0 µm | 0.5–1.0 µm | 200 nm | 0.7 µm | 0.5–5 µm² |

P2's lithography is split: **circuits are optical** (min feature
1.0 µm) and **only junctions are e-beam**. That split is the
island-is-a-circuit-feature rule: in the gallery cell generator the M1
island is drawn at the optical min feature and only the JJ square is
e-beam scale. A 0.2 µm island under P2 would violate the 1.0 µm circuit
min feature, and a 0.2 µm junction (0.04 µm²) would sit below P2's
junction-area floor of 0.1 µm².

Inspect a profile: `textlayout gallery profile P2` (exit 2 for an
unknown id). List all: `textlayout gallery profiles`.

## Premise → layout logic

1. A profile fixes the ground rules: min feature/spacing, overlay,
   film thickness, undercut, forbidden combos.
2. The generator draws the cell so the **premise-critical dimensions
   survive the profile's worst case**: a junction must be at least
   `2 × overlay` wide to survive misalignment from both sides; an
   avoidance clearance must be at least `overlay`; a step must be at
   most the film thickness (rule F1) or the route must avoid the step.
3. Verification runs the same rules back over the generated layout:
   `textlayout gallery check <layout.json> --profile <id>` runs the
   evaporation step-height, lift-off, overlay-overlap and wet-etch
   calculators on the layout's `metadata.process_premise`, plus the
   profile DRC (`drc_report.json` in each entry). Exit 0 = all checks
   valid, 1 = any invalid, 2 = bad input or unknown profile.
4. Every entry records what fails if a premise is violated — the
   failure mode, not just the pass.

All gallery entries are `ANALYTICAL_ONLY` canonical evidence, verdict
at most `PARTIAL`, fabrication status `NOT_FABRICATION_READY`. DRC
only demotes; it never promotes a physics claim.

## Entries

### 07 — Overlap routing under evaporation-only premises (P6 variant)

`examples/showcase/07_overlap_routing_evaporation/`

Evaporation-only, 5 µm overlay error, 20 µm junction, layer-1/2
overlap-avoidance routing. The M2 lead never crosses the M1 island
step (evaporation over the 200 nm edge at step/film = 1.0 is marginal,
rule F1), so it routes around the island with 7 µm clearance
(≥ 5 µm overlay). The 20 µm junction survives the overlay on both
sides (20 ≥ 2 × 5).

Trade-offs: avoidance routing costs area (the M2 detour plus 150 µm
pads dominate the cell); a 20 µm junction is a process-demonstration
cell, not a qubit (Ic and capacitance scale with area); the 5 µm
overlay premise is pessimistic for a stepper but honest for a contact
aligner.

Fails if violated: overlay > 7 µm closes the clearance (M2 can land
on the island edge, step-coverage failure); overlay > 10 µm eats the
junction from both sides; film thinner than the step opens any lead
that does cross a step.

Note: the 5 µm overlay premise is **coarser than P6's own 0.5–1.0 µm
range** — this entry is a P6 *variant* with an explicit premise
override, and its DRC PDK is P6 with the M1–M2 separation overridden
to 5 µm.

### 08 — Same routing under the e-beam profile (P2)

`examples/showcase/08_junction_ebeam_variant/`

Only the premise changed. Junction 20 → 0.5 µm (40×), clearance
7 → 0.5 µm (14×), lead 10 → 2 µm. The M1 island stays 1.0 µm — the
P2 optical min feature; only the JJ square is e-beam scale (0.5 µm
side, 0.25 µm², inside P2's 0.1–0.5 µm² junction range). Pads stay
150 µm: bond pads are set by the packaging premise, not lithography.
The 0.5 µm clearance is kept from the nearest M1 edge — the 2 µm
lead, wider than the island — so the M2 approach sits 1.0 µm from the
island edge.

Trade-offs: e-beam buys density, not throughput; the floor here is the
P2 junction-area range, not the overlay — a smaller junction needs a
different profile, not just a better aligner.

Fails if violated: overlay > 0.25 µm eats the junction; overlay >
0.5 µm closes the clearance; dose drift past 0.5 µm² leaves the P2
junction range (see the dose-matrix test structure below).

### 09 — CPW resonator under coarse (P1) vs fine (P2) process

`examples/showcase/09_cpw_resonator_process/`

P1: w = 10 µm, g = 6.6 µm — the published Göppl geometry — length
4918.5 µm, the PEC quarter-wave length for 6 GHz on silicon
(single-layer conformal εeff = 6.45). The P2 variant (`variants/p2/`)
is 2/2 µm at the same PEC length, so the difference is visible as a
caveat, not hidden in a re-tuned length.

Trade-offs: coarse geometry is cheap (optical, lift-off) and low-loss
but millimetres long; the fine variant shrinks the transverse
footprint ~5× but raises kinetic-inductance and surface-participation
corrections. Kinetic inductance is NOT included in either: Al/Nb/Ta
wide-line αk ≈ 0.02–0.07 lowers f₀ by ~1–4% (theory ch.16). The
550 nm SiO₂ layer of the Göppl stack is NOT modelled here: omitting
it costs ~11% in f₀ (see the Göppl comparison below). This entry is a
profile comparison, not a Göppl replication.

Fails if violated: αk at the top of the wide-line range drops f₀ ~4%
below the PEC estimate; an unmodelled oxide drops f₀ ~11%; gap < 2 µm
under P1 violates min spacing and risks lift-off bridging.

### 10 — Transmon + readout under two profiles

`examples/showcase/10_transmon_readout_profiles/`

P1 governs pads, loop traces, resonator and coupling gap (all ≥ 2 µm).
The 0.2 µm SQUID junction is a placeholder patterned in a **dedicated
e-beam step**, as in the Place 2021 / Wang 2022 flows — it does NOT
survive the P1 optical overlay of 0.5 µm on its own, and that is
recorded as an explicit premise exception in `drc_report.json`, not
hidden. Under P2 (`variants/p2/`) the junction is drawn at 0.5 µm
(the P2 PDK JJ min width is 0.316 µm = √(0.1 µm² area floor)) and the
exception disappears; traces 4 → 2 µm, junction gap 2 → 1 µm,
resonator 10/6 → 2/2 µm, coupling gap 4 → 2 µm.

Trade-offs: P1 is all-optical and cheap but needs two lithographies
with one alignment between them; P2 shrinks the cell and removes the
exception at e-beam cost; the 4 µm P1 coupling gap is a weak-coupling
choice, and tightening it is the P2 lever for stronger coupling.

Fails if violated: patterning the junction with the P1 optical step
destroys it; coupling gap < 2 µm under P1 risks a pad-to-resonator
short; junction gap < 2 µm under P1 violates the SQUID loop spacing.

## Test structures: measuring what you don't know

When a process parameter is unknown (overlay error, undercut, min
spacing, junction size, dose), don't guess it — measure it with a test
structure. `textlayout gallery test-structure --kind <kind>` prints
what the structure measures and how to read the result, and generates
the layout through the `ProcessTestStructure` generator
(`src/textlayout/generators/process_test_structure.py`).

| Kind | What it measures | How to read it |
|---|---|---|
| `vernier` | Layer-to-layer overlay error | M1 ticks at pitch P, M2 ticks at P + step; the aligned pair's index × step, negated, is the overlay (a rightward M2 shift aligns a tick to the left of centre) |
| `dose_matrix` | Dose / junction-size response | 5 columns × 3 rows, size = base × dose (0.8–1.2); the column whose measured size matches target is the correct dose |
| `spacing_sweep` | Minimum resolvable spacing / lift-off bridging | 8 gaps 0.5–4.0 µm; the smallest gap that stays open (no bridging) is the min spacing |
| `junction_sweep` | Junction size vs Ic / area floor | 8 JJ squares 0.1–0.8 µm; measure Ic per size — the linear fit gives Jc, the smallest working size is the area floor |

```bash
textlayout gallery test-structure --kind vernier
textlayout gallery test-structure --kind dose_matrix --json
```

Exit codes follow the theory CLI pattern: 0 ok, 1 check failed,
2 bad input (unknown kind / invalid parameters). Per-kind validators
reject nonsense up front (vernier ticks odd and step < pitch; dose
pitch > largest feature; junction pitch > largest junction).

## Paper-device comparisons (steps 3–4)

For each device paper, the fabrication method and final appearance
were recorded from the paper's stated dimensions (research file §13;
copyrighted figures are cited, never republished), our simulators were
run on the reproduced geometry where the geometry is sufficient, and
the result is compared against **both** the paper's measured values
**and** the paper's own simulated values. Where geometry is
insufficient, no comparison is claimed.

### Göppl et al. 2008 — λ/2 CPW resonator (D1)

Device: l = 11.380 mm, w = 10 µm, s = 6.6 µm, 500 µm high-ρ Si +
550 nm thermal oxide, 200 nm Al evaporated at 5 Å/s, lift-off.
Paper Table I f₀ vs l (2.3430 GHz / 28.449 mm … 8.1778 GHz / 8.130 mm).

| Quantity | Paper measured | Paper simulated | Our simulated | Error vs measured | Verdict |
|---|---|---|---|---|---|
| f₀ (l = 11.380 mm) | 5.8491 GHz | 5.753 GHz (FEM, εeff 5.22) | 5.1895 GHz (openEMS FDTD, single-layer Si) | −11.3% | Systematic: 550 nm oxide unmodelled (see below) |
| f₀ (l = 11.380 mm) | 5.8491 GHz | 5.753 GHz | 4.2677 GHz (Palace, single-layer Si, scale-1 mesh, 225,358 tets) | −27.0% | **Unresolved modelling systematic** — see diagnosis below; do not quote as the device frequency; error_class: modelling, error_bound_pct: null (UNRESOLVED_SYSTEMATIC) |
| Cκ (coupling capacitance) | QL-extracted, agrees with FEM within ~4% std | FEM | Not rerun | — | Paper-internal agreement only |
| Qint | ≈ 2.3×10⁵ (undercoupled) | — | Not rerun | — | Loss not modelled |

The −11% gap between the single-layer value (5.19 GHz) and measured
(5.8491 GHz) is the oxide: single-layer Si conformal εeff = 6.45
gives f₀ = 5.1864 GHz, matching the openEMS value to 0.06%; the
paper's double-layer FEM (Si ε₁ = 11.6 + SiO₂ ε₂ = 3.78) gives
εeff = 5.22 → 5.753 GHz (−1.64% vs measured).

The Palace value (4.2677 GHz) sits a further −17.8% below the
single-layer value, and that gap is an **unresolved modelling
systematic**, investigated and documented in
`simulation/gallery-paper-devices/goppl-cpw/summary.md`:

- The mode is verified to be the CPW even fundamental (field 96.5%
  within 50 µm of the strip; E_y opposite signs in the two gaps;
  |E|² antinodes at the strip ends, node at the centre).
- Mesh ladder (PEC floor, 500 µm substrate): scale 2.0 (38,857 tets)
  4.6749 GHz → scale 1.0 (225,358 tets) 4.2677 GHz. Finer mesh
  lowers f₀ — it converges downward, away from the conformal value.
- Floor boundary: PEC vs PMC floor give the same fundamental
  (4.26773 vs 4.26769 GHz) — the box floor does not load the mode.
- Substrate depth (scale 2.0): 500 µm 4.6749 GHz → 2000 µm 4.7899 GHz
  (+2.5%); the scale-1 deep run (441,543 tets) was OOM-killed here.
- Order-2 (scale 2.0, 310,480 DoF) did not finish on this VM
  (>16 min, ~7 GB): inconclusive; needs GitHub Actions or HPC.
- Two traps found and fixed along the way: grounds run to the PEC
  box walls made a 13.656 mm shorted resonator at 4.339 GHz (grounds
  now end at the strip ends); and the eigensolver target sets the
  lower edge of the search window, so a target above the fundamental
  misses it (target now 4.0 GHz).

The solver itself is validated by the Reshitnyk empty-box run
(+0.0002% vs closed form), so this is a model/boundary/mesh-order
question, not a solver failure. Run artifacts (script
`scripts/run_goppl_cpw.py`, meshes gitignored, configs/CSVs/logs
committed): `simulation/gallery-paper-devices/goppl-cpw/` (plus
`goppl-cpw-scale2/`, `goppl-cpw-deep/`, `goppl-cpw-pmc/`,
`goppl-cpw-o2/` variants).

### Reshitnyk et al. 2016 — hybrid 3D cavity (D9)

Device: hybrid cavity 30.00×4.60×27.40 mm, Al 6061 + Cu C10100
insert, ~2 µm Al e-beam-evaporated on Cu contact surfaces, indium
seal; 3 transmons on 10×5 mm intrinsic Si. The empty-box TE101 mode
is the reproducible quantity: the Cu insert size and port geometry
are unpublished, so a closed-form empty-box value is the honest
reference and the residual vs measured is the unmodelled insert.

| Quantity | Paper measured | Paper simulated | Our simulated | Error vs measured | Verdict |
|---|---|---|---|---|---|
| TE101 (bare cavity, no chip) | 7.5905 GHz @ ~20 mK | — (HFSS quoted Q only, no frequency) | 7.409040 GHz (Palace, fine mesh, 12,672 tets) | −2.391% | Expected residual: unmodelled Cu insert / ports |
| TE101 (bare cavity, no chip) | 7.5905 GHz | — | 7.409022 GHz (closed form, empty box) | −2.4% | Reference value; Palace fine is +0.0002% vs this |
| Q (hybrid, 20 mK) | 102,000 (80,000 months later) | 180,000 (HFSS, fitted Cu σ) | Not comparable | — | HFSS Q used fitted conductivity; a PEC eigenmode gives no Q |
| Mode with chip | 7.295 GHz | — | Not rerun | — | Chip + insert geometry unpublished |

The Palace ladder (`scripts/run_reshitnyk_box.py`: coarse/mid/fine
structured meshes, Richardson/GCI via
`textlayout.simulation.convergence_order.estimate_order`) gives
7.419932 / 7.409533 / 7.409040 GHz (h = 5.0 / 2.5 / 1.25 mm; 180 /
1,584 / 12,672 tets), converging monotonically onto the closed-form
7.409022 GHz (fine: +0.0002%). Observed order 4.40 — the levels are
not in the asymptotic range of the formal order-2 scheme, so
Richardson extrapolation was withheld; GCI 0.0004%. The 2.4% gap to
measured is the insert, not solver error. Run artifacts:
`simulation/gallery-paper-devices/reshitnyk-box/` (Palace 0.17.0).

### Devices with insufficient published geometry — no comparison claimed

| Device | Why insufficient | Paper measured (reference only) | Paper simulated (reference only) |
|---|---|---|---|
| Paik et al. 2011, 3D transmon (D2) | Cavity internal dimensions unpublished | fc 8.003 GHz; J1 f₀₁ 6.808 GHz, EJ 21.1 GHz, EC 0.301 GHz, g/2π 138 MHz, T₁ 60 µs | None stated |
| Place et al. 2021, Ta on sapphire (D3) | No dimensioned layout | Best T₁ 0.36 ± 0.01 ms | None stated |
| Wang et al. 2022, Ta (D4) | Micrograph only, no dimensions | Best T₁ 503 µs | None stated |
| SQuADDS WM1 (D5) | No foundry recipe; geometry in SQuADDS DB, not dimensioned in paper | Per-qubit f₀₁/α/fr (DB) | HFSS RMS: α 4.1%, κ 16.9%, g 10.4%, fr 3.8% |
| SQDMetal Device A (D6) | Designs via LFL, not in public repo | Table IV (AQ1–AQ3) | EPR: α 17.21%, g 16.40% RMSE |
| SQDMetal Device B (D7) | As D6 | Table IV (BQ1–BQ6) | EPR pooled: fge 5.99%, α 13.25%, fr 3.54%, g 24.53% RMSE |
| SQDMetal CPW resonators (D8) | Resonator lengths unpublished | Table III (Al/Ta/Nb, 5.70–6.94 GHz) | Palace 4th-order, 4 µm min mesh |
| SQDMetal S3 (benchmark-3) | Harness S3 readout is an approximated serpentine, not the notebook's meander-from-pad route | fqubit 6.225 GHz, fres 9.507 GHz (Palace AMR refs) | COMSOL 6.218/9.500, HFSS 6.221/9.507 GHz |

Future routes: WM1 / Devices A–B via SQuADDS DB Qiskit Metal designs;
S3 after exact polygon reconstruction (see the parity report,
`~/workspace/goals/text-to-layout-q1/files/parity-sqdmetal-squadds.md`,
Gap 1). SQDMetal S3 reduced-scale status: the local scale-14 run was
prepared successfully (72,232 tets, DoF estimate 1,444,640, order 2)
but the local solve is not feasible on this VM — the order-2
preconditioner setup ran >8 min at ~7 GB without reaching the first
eigenpair (same failure mode as the Göppl order-2 test). It was
dispatched to GitHub Actions instead (`.github/workflows/
sqdmetal-benchmark.yml`, structures `s3_transmon_resonator`,
mesh_scales `14.0`, max DoF 2,000,000); run
https://github.com/JungluChen/Text-to-Layout/actions/runs/47732814738
(queued 2026-12-07; result pending at PR time — update this section
when it lands).
The S3 geometry caveat stands: the harness readout is an approximated
serpentine, not the notebook's meander-from-pad route, so even a
completed run is `REDUCED_SCALE_EXECUTED`, never a same-device claim.

## Evidence registration

The four gallery entries are registered in
`examples/evidence_manifest.json` and `examples/EVIDENCE.md` (verdict
`PARTIAL`, proof levels (a)+(d), result quantity `geometry`, value
null), and in `examples/showcase/index.json` under
`archived_examples` — **hand-maintained**: `scripts/
generate_showcase_examples.py` regenerates `index.json` from its
hardcoded six-example list only on `--force`, so hand-added entries
would be wiped by a regeneration. Gates:
`scripts/check_examples_evidence.py`,
`scripts/audit_evidence_consistency.py`,
`scripts/build_canonical_evidence.py --check`.
