# PDK / measurement roadmap

**Status: research / demo only — `NOT_FABRICATION_READY`.** This page is
the roadmap required by issue #10. It contains no new measurement data and
no new PDK. Every number below is copied from the record cited next to it;
empty cells are empty because the value does not exist, not because it is
zero.

## Current status (unchanged by this page)

- `PROJECT_STATUS.md`: "**NOT_FABRICATION_READY: no foundry-validated PDK
  is present**".
- Both shipped PDKs are version `0.1.0` with `Foundry-validated: False`:
  `example_superconducting_pdk` ("Illustrative example combining published
  order-of-magnitude Nb/Al-on-Si process figures; NOT a real foundry PDK")
  and `generic_2metal_pdk` ("Mirrors the built-in generic_2metal
  Technology; illustrative only").
- `PROJECT_STATUS.md`: "Committed fixtures are synthetic: **True** — All
  committed measurement data is synthetic. Real fabrication confidence
  requires correlation against measured devices."
- `CHANGELOG.md` [0.3.0]: `textlayout.pdk` provides only a "typed foundry
  PDK schema beyond generic_2metal" and "two shipped illustrative PDKs".
- `docs/pdk_abstraction.md`: **no PDK shipped in this repository sets**
  `foundry_validated=True` or `calibration_status="foundry_calibrated"`,
  enforced by the test `test_no_shipped_pdk_claims_foundry_calibrated`.
- `RELEASE_NOTES.md` (0.3.1): "No foundry-qualified PDK is included. All
  committed measurement calibration data is synthetic. Nothing is
  fabrication ready."

Until real PDK or real measurement data arrives, the
`NOT_FABRICATION_READY` declarations in `README.md` and
`PROJECT_STATUS.md` must stay as they are. Do not weaken them.

## The SQuADDS WM1 comparison-table framework

Source: `BENCHMARK_SPEC.md` §1 and
`benchmarks/squadds_reference/results.json` (schema
`textlayout.squadds-reference.v1`).

The published SQuADDS Table 1 (Quantum 8, 1465 (2024),
DOI 10.22331/q-2024-09-09-1465) reports simulation-to-measurement RMS
errors for six qubit/resonator pairs: anharmonicity **4.1%**, linewidth
**16.9%**, coupling **10.4%**, resonance **3.8%**. Convergence setting:
**<0.05%** between passes, with **three** converged passes.

The six-device WM1 measurement population is preserved verbatim as
published, with attribution to the MIT-licensed SQuADDS database. The
measurement database revision is
`0e25705f54c343fb96571ff15b6fd8375ca899aa`; the WM1 GDS revision is
`5329ff178980c16a299caa4804a2e5251e326833`. Mask geometry parity is done:
all four top cells (`TOP`, `TOP$1`, `TOP$2`, `TOP$3`) pass with zero XOR
area. **Electrical reproduction is `NOT_EVALUATED`, with null electrical
errors** — the measured-to-top-variant mapping remains unknown, the
database describes aluminium on silicon and marks the fabrication recipe
confidential, and its `sim_results` names datasets rather than providing
paired simulation values.

### Comparison table (published measurements; predictions not yet made)

| Device | F_res (GHz) | F_01 (GHz) | Anharmonicity (MHz) | Punchout shift (MHz) | Extracted g (MHz) | Dispersive shift (kHz) | L_j (nH) | Our prediction | Error vs measured |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| qubit_1 | 6.116 | 4.216 | -153 | 1.6672 | 61 | 303 | 9.686 | — (not computed) | — (null) |
| qubit_2 | 6.353 | 3.896 | -154 | 1.4 | 67 | 230 | 11.268 | — (not computed) | — (null) |
| qubit_3 | 6.472 | 4.451 | -189 | 1.8 | 67 | 392 | 10.471 | — (not computed) | — (null) |
| qubit_4 | 6.568 | 3.586 | -164 | 1.05 | 66 | 170 | 13.816 | — (not computed) | — (null) |
| qubit_5 | 6.655 | 4.101 | -210 | 0.7 | 48 | 150 | 13.235 | — (not computed) | — (null) |
| qubit_6 | 6.704 | 3.881 | -176 | 0.4 | 39 | 70 | 12.679 | — (not computed) | — (null) |

Field names as recorded in `benchmarks/squadds_reference/results.json`
(`F_res_GHz`, `F_01_GHz`, `Anharmocity_MHz` — sic — `punchout_shift_MHz`
/ `Punchout_shift_MHz`, `Extracted_g_MHz`,
`Estimated_Dispersive_shift_KHz`, `L_j_nH`). A missing result is `null`,
never zero, PASS, or a fabricated delta (`BENCHMARK_SPEC.md`). These
measurements are not used to calibrate the generic process or to claim
measurement-validated generated layouts.

### What external data is needed before this table can be filled

From `benchmarks/squadds_reference/results.json`
(`remaining_requirements`), verbatim:

1. Identify the fabricated top variant and match each measured device to
   its geometry.
2. Specify the physical stack, ports, junction model and boundary
   conditions.
3. Run converged open-source field extraction and pair every prediction
   with its measurement.

Until then the "Our prediction" and "Error vs measured" columns stay
empty. The comparison machinery already exists — `textlayout.measurement`
(simulation-vs-measurement residual comparison and correction-factor
calibration; CLI `textlayout measurement compare` /
`measurement calibrate`) — but it has only synthetic fixtures to work
with, and synthetic fixtures must never be presented as measured devices.

## Candidate routes to a real foundry PDK

**None is recorded.** No foundry, MPW service, open-PDK program, NDA
pathway, or contact is named anywhere in the repository, and no owner is
assigned to finding one. This section is therefore a list of decisions
that have to be made, not a list of options:

| Decision | Status | Owner |
| --- | --- | --- |
| Which foundry / process (or open PDK) to pursue | Unknown — no candidate recorded | Unknown |
| Who negotiates access / signs an NDA | Unknown | Unknown |
| What a PDK delivery must contain to count (layer stack, DRC deck, JJ process statistics, density/antenna rules) | Defined in principle by `docs/pdk_abstraction.md` (see admission list below); no delivery on file | Unknown |
| Budget / MPW slot / timeline | Unknown | Unknown |

Do not fill this table with a named foundry until the maintainer records
one. A plausible-sounding foundry name with no contact behind it would be
a fabricated claim.

## `FABRICATION_READY` admission list

All of the following must hold; each item names the evidence it needs.
Until every item is met, the project stays `NOT_FABRICATION_READY`.

| # | Requirement | Evidence needed | Status |
| --- | --- | --- | --- |
| 1 | Foundry-validated PDK present | A PDK YAML with `foundry_validated=True` and `calibration_status="foundry_calibrated"`, with source and file hash recorded in `pdk_provenance` | Not met — both shipped PDKs illustrative |
| 2 | Measured process statistics | Jc distribution, loss tangents, sheet resistance measured on the target process (`docs/pdk_abstraction.md`: "Real fabrication requires a foundry-qualified PDK — measured process statistics …") | Not met — no measured process data |
| 3 | Foundry-validated design-rule deck | DRC run against the foundry deck on generated layouts, with the deck version recorded | Not met — only the built-in min width/spacing checks exist |
| 4 | Real density / antenna / LVS checks | Density tiling implemented (currently a placeholder: `textlayout.pdk.drc.check_density` needs the caller to compute fill fraction); LVS currently reports `SKIPPED_NOT_IMPLEMENTED` via `NotImplementedLVSChecker` | Not met |
| 5 | EM cross-validation | At least one showcase validated by two independent solvers with agreement, per the signoff contract; the 05 quarter-wave resonator is currently `SIMULATION_INVALID` (issue #9) | Not met — see issue #9 |
| 6 | Measurement comparison | The WM1 comparison table above filled with real predictions paired to the six published measurements, using `textlayout.measurement`; electrical reproduction currently `NOT_EVALUATED` | Not met |
| 7 | EPR field-solver verification | Default EPR is analytical-only (`EPR_ANALYTICAL_ONLY`); a field-solver EPR (pyEPR/HFSS or Palace energies) is required before T1/Q claims can support fabrication | Not met — see issue #11 |

## Synthetic data: sources and scope

Every committed measurement fixture is synthetic. The places that say so
in the record:

- `PROJECT_STATUS.md` — "Committed fixtures are synthetic: True".
- `RELEASE_NOTES.md` (0.3.1) — "All committed measurement calibration
  data is synthetic."
- `BENCHMARK_SPEC.md` — the 64-case local population is "a new local
  engineering testbed, not a paper dataset"; the generic technology uses
  epsilon_r=11.9 and "No prediction from this generic geometry is compared
  numerically against either paper's measured device."

Synthetic fixtures exist to exercise the comparison and calibration code
paths. They must never be relabelled as measured, and no calibration
factor derived from them may be applied to a fabrication decision.
