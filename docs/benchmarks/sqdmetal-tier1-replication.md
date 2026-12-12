# SQDMetal Tier-1 replication (Palace vs HFSS / COMSOL)

> Status: **harness + spec delivered; no replication run has completed.**
> The paper's numbers below are the reference. They are never presented as
> this project's results. This project's own numbers, when they exist, live
> in the `comparison.json` the harness writes, next to the paper's values.

## Why this benchmark exists (the pain point)

A university quantum lab that wants to design a transmon or a readout
resonator faces the same wall every group hits: the trusted numbers come
from Ansys HFSS and COMSOL, and both need expensive commercial licences —
per-seat, per-HPC-node, with licence servers that do not travel to a
cluster. The open alternative (Palace) is free and scales to HPC, but a lab
adopts it only if someone has shown, on the lab's own kind of device, that
the open solver lands within a fraction of a percent of the commercial ones
and of measurement. Sommers et al. (SQDMetal, arXiv:2511.01220, preprint) did exactly
that demonstration — and this benchmark is the project's attempt to repeat
it with the project's own toolchain, so the claim "commercial-grade accuracy
without a commercial licence" rests on a run anyone can re-execute, not on
a citation.

That is also the PRL evidence core: the paper's central physics claim is
that an open, deterministic Palace workflow reproduces commercial-solver
accuracy on superconducting quantum devices (eigenfrequencies within
0.11% of HFSS, 0.16% of COMSOL; capacitances within 0.3% of Q3D) and
measurement (Nb CPW within 0.24%). Until this benchmark runs, that claim is
a citation, not a result — and PRL does not accept "someone else did it, so
we can too".

## What the paper did (reference values, transcribed verbatim)

Source: Sommers et al., arXiv:2511.01220v2 (preprint), Sections III–IV, Tables I–III.
Code: https://github.com/sqdlab/SQDMetal (Apache-2.0). Machine-readable spec:
`benchmarks/papers/SQDMetal_2025/paper_parameters.yaml` (+
`expected_results.json`).

- **Materials / boundaries (identical across solvers):** Si εr = 11.45
  (cryogenic value); superconducting regions as zero-thickness PEC surfaces;
  chip in a rectangular PEC vacuum box, twice the chip height, 20% larger
  laterally, substrate on the floor, centred. Feedline ends: 50 Ω lumped ports.
- **S1 single λ/2 CPW resonator, 10 GHz, 6.012 mm, 500 µm Si, 10/6 µm:**
  Palace AMR O2 9.993 GHz (DoF 69,301,924) vs COMSOL 9.991 GHz (0.020%) and
  HFSS 10.004 GHz (0.110%).
- **S2 CPW + feedline, 7.089 GHz, 8.475 mm:** Palace AMR O2 7.094 GHz
  (DoF 96,313,892) vs COMSOL 7.092 GHz (0.028%), HFSS 7.101 GHz (0.097%).
- **S3 transmon + CPW resonator, LJ = 11 nH, 6 mm readout, 750 µm Si:**
  Palace AMR O2 6.225 / 9.507 GHz vs COMSOL 6.218 / 9.500 GHz
  (0.112% / 0.074%), HFSS 6.221 / 9.507 GHz (0.064% / 0.000%).
- **S4 two transmons, LJ = 13 / 9 nH:** Palace AMR O2 5.754 / 6.911 GHz vs
  COMSOL 5.745 / 6.900 GHz (0.156% / 0.159%), HFSS 5.754 / 6.911 GHz (0.000%).
- **Capacitance (S3, Table II):** Palace AMR O2 vs Q3D within 0.053–0.272%,
  vs COMSOL within 0.065–0.236% (Cub 31.145 fF, Cur 19.463 fF, Cbr 2.044 fF,
  Cug 30.006 fF, Cbg 35.370 fF).
- **Nb CPW vs measurement (Table III):** five λ/4 resonators, 10/6 µm,
  200 nm film; Palace sim vs measured 6.529–6.931 GHz, differences
  0.16–0.24%. (Al: 0.60–1.34%; Ta: 1.80–3.59% — the Ta gap is the kinetic-
  inductance signal, not a fitting error; see register C1.)
- **Acceptance (Tier-1, report §5.4):** f0 ≤ 0.5%, C ≤ 0.5%, Z0 ≤ 2%.

## Feasibility verdict (evidence, 2026-12-02)

**A full-scale replication is not feasible on any machine available to this
project, and the harness says so in its output.**

| Route | Verdict | Evidence |
|---|---|---|
| This VM, local Palace run | Not feasible | No `palace` binary; no MFEM/PETSc in `~/workspace/ttl-venv`; 4 CPUs; 7.9 GB RAM with ~1.1 GB free; `docker` binary absent and containers cannot start on this VM (unprivileged user namespace, `setns` EPERM — verified 2026-12-02). A Spack source build needs hours and GBs of RAM/disk the VM does not have. No local build was attempted. |
| GitHub Actions standard runner (4 vCPU / 16 GB) | Feasible for install + smoke; **not** feasible at the paper's scale, and not even at the existing reduced benchmark's scale | Palace 0.17.0 installs via Spack in ~4.5 min (binary cache; verified in run 43432426498, 2026-11-13, `SMOKE_TEST_PASSED`). But the existing reduced CPW benchmark (mesh-scale 3.0, AMR 4, 2 procs) peaked at 16.0 GB cgroup memory (two Palace ranks ~7 GB RSS each) and the runner shut down mid-run (run 45174178163, 2026-11-23). The paper's converged DoF (4e7–1.5e8) needs HPC: the paper used the UQ Bunya cluster; Ansys needed a ~768 GB workstation. |
| GitHub Actions, this harness (bounded) | Feasible — this is what ships | Mesh-scale ladder + DoF cap (default 2,000,000) + max-RSS guard + 1 process. Produces a real convergence curve and a DoF⁻¹ᐟ³ extrapolation, honestly labelled `REDUCED_SCALE_EXECUTED`. It cannot pass the 0.5% replication gate as a replication claim, by design. |
| HPC (not available) | Required for `REPLICATED` | `REPLICATED` needs max DoF within 10× of the paper's converged DoF *and* extrapolated frequencies inside 0.5%. No HPC allocation exists for this project. |

The workflow `.github/workflows/sqdmetal-benchmark.yml` is the bounded route.
It reuses the `palace-integration` Spack install and cache, then runs the
harness. Recent `palace-integration` runs mostly fail at `apt-get` (transient
Ubuntu mirror 503s, e.g. run 46428762842, 2026-11-30) — the new workflow
retries the apt step; a failure there is infrastructure, not the benchmark.

## What the harness does

`textlayout simulate sqdmetal-tier1` (see
`src/textlayout/solvers/palace/benchmark_sqdmetal.py`):

1. Loads the frozen spec and runs analytic pre-checks with the project's
   first-principles module (εeff = 6.225; λ/2 lengths; Z0 ≈ 50.94 Ω for
   10/6 µm at εr = 11.45; Tables I–III recomputed % differences within
   0.02 pp of the paper's stated values). A failed pre-check aborts the run.
2. Builds each structure's metal layout deterministically from the spec
   and meshes it with Gmsh (tetrahedral, MSH 2.2). S3 is the exact
   notebook device (see below); S1/S2 keep deterministic serpentines and
   S4 the approximated pockets, labelled as such in the spec.
3. Writes Palace eigenmode configs (Order 2, Tol 1e-8, JJ ports as lumped
   L — CJ omitted exactly as in the paper) and, for S3, an electrostatic
   config (terminals u/b/r/g, package as ground).
4. Validates every config with `palace --dry-run` before solving; solves
   with `run_palace` under a DoF cap and an RSS guard; parses frequencies
   from `postpro/eig.csv` and capacitances from `postpro/terminal-Cm.csv`.
5. Fits f vs DoF⁻¹ᐟ³, compares against Tables I–III, and writes
   `comparison.json`, `report.md`, and a `manifest.json` of sha256 hashes.
   Statuses: `PREPARED_SOLVER_ABSENT` (configs only), `REDUCED_SCALE_EXECUTED`,
   `REPLICATED` (unreachable on available hardware; defined for HPC),
   `FAILED`.

## Correctness gates (F3/F4/F6)

- **F3 — GCI gate.** Every frequency claim in `comparison.json` carries a
  `gci_gate` verdict (`src/textlayout/simulation/gci_gate.py`): ≥3 mesh
  scales, Richardson extrapolation, GCI < 0.5%, and the reference inside
  the GCI band around the finest value. A claim that fails the gate gets
  no parity verdict ("no parity verdict may be drawn until the gate
  passes"); points whose mode tracking is unresolved are excluded from
  the fits. The TE101 cavity (+0.024%, GCI 0.034%) is the passing
  template; Gap 1 has no GCI yet, so its status stays
  `REDUCED_SCALE_EXECUTED`.
- **F4 — participation-based mode ID.** Modes are identified by JJ
  participation from `port-EPR.csv`, never by sorted eigen-order
  (`src/textlayout/simulation/mode_tracking.py`). Between consecutive
  mesh scales, if a tracked mode's |p| drifts by > 0.05, or two modes'
  |p| ranking swaps while the closest sampled separation is ≤ 0.01,
  the ladder aborts with `MODE_CROSSING_UNRESOLVED` and requires manual
  labelling. A frequency-order index change alone is not an abort — it
  is exactly what participation ID is for (the S3 resonator is mode 2
  at scale 14 and mode 3 at scale 10, with |p| ≈ 0.0025 at both).
- **F6 — runner vs solver failures.** Every eigenmode run writes
  `run_outcome.json` (`src/textlayout/solvers/palace/run_outcome.py`):
  `CONVERGED` (eig.csv parseable), `SOLVER_FAILED` (Palace exit code,
  eig.csv absent after timeout, RSS-guard kill), or `INFRA_FAILED`
  (mpirun/PRRTE errors, SIGTERM from the runner, cancelled). A
  per-system GMRES timing log (systems converged vs wall time) makes
  ARPACK random-start variance visible; if < 50% of the expected
  GMRES systems converge in the timeout, the run is labelled
  `ARPACK_VARIANCE_SUSPECTED` and retried once with a different
  `-random_seed` (CLI `--arpack-retry-seed`, default 20261207) before
  any scaling wall is declared. Workflow
  `.github/workflows/sqdmetal-benchmark.yml` uploads artifacts on
  every exit path and summarises the outcome files.

## Mesh design (measured 2026-12-02, Gmsh 4.15.2, S1 single CPW)

The mesh uses a single size field: a threshold on the metal-edge curves
(edge size = 2 µm × mesh scale, DistMax 60 µm), bulk elsewhere. An
ablation on S1 at scale 6.0 (edge 12 µm, bulk 1200 µm) measured:

| Field set | Tetrahedra | O2 DoF estimate |
|---|---|---|
| Uniform bulk only | 1,289 | — |
| + conductor-edge threshold | 44,767 | ~895,000 |
| + gap boxes + interface + transition thresholds | 1,025,618 | 20,512,360 |

The full field set is 10× over the 2M DoF cap at the coarsest scale, so
it was dropped. The cost is honest and documented: the 6 µm CPW gap is
resolved only to the edge size (28 µm at scale 14.0, 24 µm at 12.0,
20 µm at 10.0), and the substrate/vacuum interface is bulk-sized away
from the metal. A reduced-scale run therefore cannot resolve the gap
physics the way the paper's converged mesh does; its value is the
convergence trend and the DoF⁻¹ᐟ³ extrapolation, not a replication claim.

Measured curve-threshold-only element counts (O2, 20 DoF/tet, cap 2M):

| Structure | Scale 8.0 | Scale 10.0 | Scale 12.0 |
|---|---|---|---|
| S1 single CPW | 42,589 tets / 851,780 DoF | — | — |
| S3 transmon+CPW | 150,714 / 3,014,280 (over cap) | 118,111 / 2,362,220 (over cap) | 98,816 / 1,976,320 |
| S4 two transmons | — | 96,472 / 1,929,440 | 85,976 / 1,719,520 |

S3 is the binding constraint: only scales 12.0 and coarser fit the cap, so
the default ladder is 14.0, 12.0, 10.0 — S1 and S4 solve at all three,
S3 solves at 14.0 and 12.0 and is skipped at 10.0. The ladder stops at
the first scale whose DoF estimate exceeds the cap (finer scales only
get bigger); the over-cap mesh file (tens of MB) is deleted and the
measured DoF is recorded as the evidence.

## Runbook

```bash
# Prepare only (no solver needed; validates the spec and writes configs):
uv run textlayout simulate sqdmetal-tier1 --out out/sqdmetal-tier1 \
  --structures s1_single_cpw --mesh-scales 8.0 --prepare-only

# Bounded CI run (Palace installed by the workflow):
uv run textlayout simulate sqdmetal-tier1 --out out/sqdmetal-tier1 \
  --mesh-scales 14.0,12.0,10.0 --max-dofs 2000000 --max-rss-gib 12
```

Or dispatch the workflow: Actions → `sqdmetal-benchmark` → Run workflow
(inputs: structures, mesh scales, max DoF). Artifacts
(`sqdmetal-tier1-evidence`, 30 days) contain only compact JSON/CSV/MD/logs.

## S3 exact geometry (Gap 1, 2026-12-06)

S3 is reconstructed from SQDMetal's public
`Palace_Eigenmode_Transmon_Res.ipynb` (sqdlab/SQDMetal@287669427934) plus
Qiskit Metal defaults (qiskit-community/qiskit-metal@aff87e59e2b2), frozen
in the spec: chip 2.8 × 2.0 mm centred at (0.5, 0.1) mm, substrate 750 µm
(DesignPlanar `size_z` default, not overridden); TransmonPocket at the
origin, pads 425 × 90 µm, pad gap 30 µm, pocket 650 × 650 µm, JJ port
20 × 30 µm (LJ = 11 nH, CJ = 0), readout connection pad 200 × 30 µm at
x[12.5, 212.5] y[120, 150] µm with its CPW wire to the pin at (425, 195) µm;
RouteMeander 6 mm (fillet 90 µm, 12 points/quarter, lead start 100 µm,
spacing 200 µm) to OpenToGround at (1750, 0) µm; CPW 10/6 µm; ground =
chip minus subtract qgeometry; air-box proportions x/y 0.1, z-top 1.0 ×
substrate, z-bottom 0, PEC far field; substrate footprint is the chip.
The pre-Gap-1 approximation (serpentine below an approximated pocket,
assumed 6 µm coupling gap, centred chip, substrate filling the box) is
kept only as `build_s3_geometry_legacy_approx`, a labelled variant.
Solver settings follow the notebook: Order 2, Tol 1e-8, starting
frequency 5.5 GHz, 3 modes. Mesh resolution remains reduced-scale (see
below); exact geometry does not make a reduced mesh a replication.

## Known deviations and gaps (all recorded in the spec and run manifests)

- **Meander path (S1/S2 only):** the paper states lengths, not the exact
  serpentine path. The harness builds a deterministic serpentine (90 µm
  fillet convention, sharp U-turns); centreline length is exact. S3's
  RouteMeander path is the reconstructed notebook path (above).
- **S2 coupling gap (6 µm), S4 pocket gap (100 µm) and chip sizes:** not
  stated in the paper; assumptions, labelled in the spec.
- **Nb lengths:** recovered from the paper's simulated frequencies via
  Eq. (1); the regression anchor is the comparison against measurement.
- **Gap and interface resolution at reduced scale:** the CPW gap is
  resolved only to the edge size and the substrate/vacuum interface is
  bulk-sized away from the metal (see "Mesh design" above). This is the
  price of the 2M DoF cap, not a modelling choice to hide.
- **Basis order:** the paper's converged runs used AMR O2 and MMR O4; the
  harness defaults to Order 2 (the paper's AMR order). Order 1
  (`--solver-order 1`, workflow input `solver_order`) is a fast trend
  mode only: same geometry and participation-based mode ID, much cheaper
  per solve, but first-order Nedelec eigenvalue error scales as h^2
  (DoF^(-2/3)), so its points must be extrapolated on that abscissa and
  never compared directly against Order-2 points at the same mesh.
- **Kinetic inductance:** omitted, exactly as in the paper (PEC). The Ta
  1.8–3.6% gap is therefore expected, not a failure to chase by tuning εr.
- **EPR:** the harness extracts linearised eigenfrequencies only. Hamiltonian
  parameters (f_ge, α, g) via EPR are the next step (register B1/F2) and are
  not claimed here.
- **c convention:** the paper's lengths use c = 3×10⁸ m/s (reproduces
  6.012 mm exactly); exact c gives 6.0076 mm. Both are recorded.

## What remains unreplicated and why

1. The four structures at the paper's converged DoF (4e7–1.5e8) — needs an
   HPC allocation; no route exists on this VM or on GitHub-hosted runners.
2. S3/S4 at the paper's MMR O4 accuracy — same reason (DoF, not method).
3. The EPR Hamiltonian extraction (f_ge, α, g vs Table IV/V) — needs the
   eigenmode fields plus the EPR post-processing; out of scope for this
   harness version.
4. HFSS/COMSOL re-runs — no licences; the paper's published numbers are the
   commercial reference, as the report §5.4 prescribes.
