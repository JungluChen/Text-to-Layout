# Examples evidence index

Every committed example, its claim, how strongly that claim is proven, and
where the proof lives. Audited 2026-12-06 against `origin/main`
(`00da98e`). The machine-readable twin is
[`evidence_manifest.json`](evidence_manifest.json); CI re-verifies the two
against the repo with `scripts/check_examples_evidence.py`, so this index
cannot silently drift from the artifacts it describes.

## Proof levels

| Level | Meaning |
|---|---|
| (a) | Analytic derivation / closed-form model, recomputed during the audit |
| (b) | Open-solver simulation **executed**, solver output retained in repo |
| (c) | Commercial-tool or published-measurement anchor |
| (d) | Prepared-only / not executed (input deck exists, no solver ran) |

No example currently carries level (c): nothing here has been measured or
cross-checked in a commercial tool. That is the honest ceiling of the
current evidence, and no example claims otherwise.

## Verdicts

| Verdict | Meaning |
|---|---|
| `PASS` | Claim reproduced within its stated tolerance at the stated proof level |
| `PARTIAL` | Part proven; the rest analytical, scoped, or unconverged |
| `UNPROVEN` | Electrical claim has no executed-solver or measurement proof |

## Benchmarks (`examples/benchmarks/`)

Analytical packets. Geometry verifies for 01–05; no solver executed in any
benchmark packet (level d), and each `evidence.md` says so.

| Example | Claim | Result | Proof | Verdict |
|---|---|---|---|---|
| `benchmarks/01_idc_0p6pf` | 0.6 pF IDC, 22 finger pairs | Bahl/Alley estimate 0.6983 pF (**+16.4%**) | (a)(d) | **PARTIAL** — geometry pass, analytical estimate misses target; executed proof is showcase 01 |
| `benchmarks/02_cpw_50ohm` | 50 Ω CPW | Conformal Z0 50.04 Ω (+0.08%), scikit-rf 50.0083 Ω | (a)(d) | **PASS** |
| `benchmarks/03_spiral_inductor` | 2.0 nH spiral | Mohan estimate 1.981 nH (−0.95%) | (a)(d) | **PASS** — analytical only; Mohan bias ~4–8% known |
| `benchmarks/04_quarter_wave_resonator` | 6 GHz λ/4 resonator | L = vp/(4f) = 4918.4652 µm, exact by construction | (a)(d) | **PARTIAL** — f0/Q unproven in this packet; executed proof is showcase 05 |
| `benchmarks/05_squid_loop` | 400 µm² SQUID, ΔB = 5.1696 µT | Φ0/A reproduces | (a)(d) | **PARTIAL** — JJ polygons are placeholders, simulation planned |
| `benchmarks/06_lc_5mhz_resonator` | 5 MHz on-chip LC is infeasible | Required LC 1.013e-15 s² vs ~1e-18 s² achievable | (a) | **PASS** — infeasibility proof; no geometry, correctly |

## Showcase (`examples/showcase/`)

Executed-solver packets with canonical evidence
(`evidence/canonical.json`, re-derivable via
`scripts/build_canonical_evidence.py --check`).

| Example | Claim | Result | Proof | Verdict |
|---|---|---|---|---|
| `showcase/01_idc_0p6pf` | 0.6 pF IDC | FasterCap extracted **0.598641 pF** (−0.23%) | (a)(b) | **PASS** |
| `showcase/02_cpw_50ohm` | 50 Ω CPW | openEMS extracted **49.7125 Ω** (−0.575%) | (a)(b) | **PASS** — time-domain convergence only, no mesh study; withdrawn 49.888 Ω is audit history, not the result |
| `showcase/03_idc_cpw_test_structure` | 0.6 pF IDC + CPW launches | FasterCap **0.610019 pF** (+1.67%), embedded IDC region only | (a)(b) | **PARTIAL** — launches/feeds not simulated |
| `showcase/04_spiral_inductor_3nh` | 3 nH spiral | FastHenry **2.958308 nH** (−1.39%), `OUTPUT_PARSED` | (a)(b) | **PARTIAL** — executed but no convergence criterion evidenced |
| `showcase/05_quarter_wave_resonator_6ghz` | 6 GHz λ/4 resonator | openEMS ring-down **6.000324 GHz** (+0.0054%) | (a)(b) | **PASS** — `SIMULATION_EXECUTED` (single-mesh, no GCI — F7); device Q not claimed |
| `showcase/06_research_test_chip` | 2×2 mm tile, IDC + CPW + spiral | Geometry/readback pass, `ANALYTICAL_ONLY` | (a)(d) | **UNPROVEN** — no full-tile solver ran |
| `showcase/07_overlap_routing_evaporation` | Evaporation-only overlap routing, 20 um junction, 5 um overlay | Geometry/readback/DRC pass, `ANALYTICAL_ONLY` | (a)(d) | **PARTIAL** — premise checks pass; no solver ran |
| `showcase/08_junction_ebeam_variant` | Same cell under e-beam P2: 0.5 um junction, 0.05 um overlay | Geometry/readback/DRC pass, `ANALYTICAL_ONLY` | (a)(d) | **PARTIAL** — premise checks pass; no solver ran |
| `showcase/09_cpw_resonator_process` | 6 GHz CPW resonator, P1 10/6.6 um vs P2 2/2 um | Geometry/readback/DRC pass, `ANALYTICAL_ONLY` | (a)(d) | **PARTIAL** — PEC estimate only; kinetic inductance + oxide unmodelled |
| `showcase/10_transmon_readout_profiles` | Transmon + readout, P1 vs P2 | Geometry/readback/DRC pass, `ANALYTICAL_ONLY` | (a)(d) | **PARTIAL** — P1 junction premise exception recorded; no solver ran |

## Acceptance (`examples/acceptance/`)

| Example | Claim | Result | Proof | Verdict |
|---|---|---|---|---|
| `acceptance/A_infeasible_5mhz_lc` | 5 MHz on-chip LC refused | `INFEASIBLE`, required LC 1.0132118364233776e-15 s², aggressive pairing reaches 50.3 MHz | (a) | **PASS** |
| `acceptance/B_feasible_6ghz_resonator` | λ/4 length from vp/(4f) | 4918.47 µm, `GEOMETRY_PASS` | (a)(d) | **PARTIAL** — by design; promotion rule documented |
| `acceptance/C_idc_autosize_0p6pf` | Auto-sized IDC hits 0.6 pF | 19 pairs, 0.5988 pF (−0.2%), `GEOMETRY_PASS` | (a)(d) | **PARTIAL** — analytical only, stated as such |

## Solver benchmarks (`examples/solver_benchmarks/`)

| Example | Claim | Result | Proof | Verdict |
|---|---|---|---|---|
| `solver_benchmarks/palace_cavity_te101` | TE101 cavity = 6 GHz closed form | Palace **6.001456 GHz** (+0.024%), GCI 0.034% | (a)(b) | **PASS** — frequency `PHYSICS_VERIFIED`; participation `SIMULATION_EXECUTED` only |
| `solver_benchmarks/palace_cpw_quarter_wave` | λ/4 CPW f0 vs 6 GHz model | Palace **5.709556 GHz** (−4.84%) | (a)(b) | **PARTIAL** — executed, honestly not verified (non-nested meshes, order not asymptotic, box loading untested) |

## What the audit fixed (2026-12-06)

1. `benchmarks/06_lc_5mhz_resonator/layout.json` was not a valid
   `LayoutSpec` (`target.topology` was a string; targets are numeric).
   `textlayout verify` crashed on it. Topology moved to `metadata`.
2. `showcase/02_cpw_50ohm` carried stale text in three places: the README
   limitation and the generator claimed "no EM solver was executed", and
   `showcase/index.json` cited the **withdrawn** 49.888 Ω value as the
   extracted result. All three now state the current 49.713 Ω result.
   The check script guards against a withdrawn value reappearing as an
   active result in the index.

## How to re-verify

```bash
python scripts/check_examples_evidence.py          # this index vs repo
python scripts/check_benchmarks.py --strict        # benchmark packets
python scripts/build_canonical_evidence.py --check # showcase canonical evidence
python scripts/audit_evidence_consistency.py       # cross-artifact consistency
python scripts/build_palace_benchmark_evidence.py --check
textlayout verify examples/benchmarks/01_idc_0p6pf/layout.json
```
