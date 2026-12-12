# SQDMetal Tier-1 replication (Palace 0.17)

Status: **FAILED**

Reference: Sommers et al., arXiv:2511.01220v2 (SQDMetal preprint). The paper's own numbers are the reference; nothing below presents them as this project's results.

Palace available: True

## Analytic pre-checks (no solver needed)

- eps_eff: PASS (computed 6.225)
- half_wave_10ghz_mm: PASS (computed 6.012036120421517)
- half_wave_7p089ghz_mm: PASS (computed 8.480795768686017)
- cpw_z0_10_6_ohm: PASS (computed 50.93748121347146)
- table_percent_recomputation: PASS (computed None)

## Eigenmode comparison (extrapolated vs paper Table I)

- s3_transmon_resonator f_qubit: NOT EXECUTED (paper Palace 6.225 GHz, DoF 95143250)
- s3_transmon_resonator f_res: NOT EXECUTED (paper Palace 9.507 GHz, DoF 95143250)

## Capacitance comparison (vs paper Table II)

- No capacitance values executed.

## Nb CPW regression anchor (vs paper Table III, measurement)


## Notes

- Paper converged DoF ~4e7-1.5e8 (HPC); this harness caps DoF at 2000000 and labels every run below that REDUCED_SCALE.
- c = 3e8 m/s is the paper's length convention (see spec assumptions).
- s3_transmon_resonator: pocket 425 x 650 um, JJ gap 20 um, pad height 300 um (Qiskit Metal TransmonPocket convention)
- s3_transmon_resonator: Readout meander starts below the pocket across a 6 um coupling gap (assumption).
- s3_transmon_resonator: Chip 2.8 x 2.0 mm from the SQDMetal Transmon_Res example notebook.
