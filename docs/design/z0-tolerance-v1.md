# Z0 tolerance — unified acceptance v1

Document class: MANUAL_DOCUMENTATION. 2026-12-02. Frozen verification policy
for the Text-to-Layout Q1 paper (PRL + Quantum, goal_8f281c03d6f6).
Register item: A6 (was: needs parameters — number confirmed, tolerance to fix).
Status: **FROZEN v1**.

## Why this spec exists

A lab comparing our open flow against a commercial solver needs one number
for "does this Z0 agree". The project had two: the first-principles module
checked Z0 to **0.5%** while the 02 CPW acceptance passed Z0 at **5%** — a
10× gap, with neither value traceable to literature. A 5% bar is also too
loose to support any "matches commercial tools" claim: converged
solver-to-solver frequency differences in the literature reach 0.16%
(SQDMetal, P4), and the paper's own Tier thresholds (report §5.4) set
Z0 ≤ 2%. This spec unifies the tolerance at **2%** and records exactly what
changed.

## Adopted tolerance

| Quantity | Tolerance | Applies to |
| --- | --- | --- |
| Z0 (analytic vs EM, and analytic cross-check) | **2% relative (0.02)** | `TOL_Z0_REL` in `src/textlayout/verification/first_principles.py`; all 02-style CPW Z0 acceptances going forward |
| εeff | 1e-4 relative (unchanged) | `TOL_EPS_EFF_REL` |
| λ/4 length | 1e-6 relative (unchanged) | `TOL_LENGTH_REL` |
| IDC capacitance | 1e-4 relative (unchanged) | `TOL_IDC_REL` |

Rationale for 2%: the research report §2.6 recommendation ("tighten Z0 to
2%, analytic vs EM"); consistent with the Tier-0/1/2 acceptance table
(report §5.4, Z0 ≤ 2%); ~3.5× tighter than the old 5% while still ~30×
looser than the ~0.07% modelling gap between the exact-AGM conformal-mapping
value and the scikit-rf finite-substrate value at w = 10 µm, gap = 6 µm,
h = 500 µm — so the check still passes for modelling differences and still
fails loudly on a wrong gap, wrong εr, or units error. 5% survives only as a
historical record inside frozen evidence files (see below); it is no longer
a live threshold anywhere.

## What changed (2026-12-02)

1. `src/textlayout/verification/first_principles.py`: `TOL_Z0_REL = 5e-3`
   → **`2e-2`**, with the module docstring justification rewritten to the
   rationale above.
2. `tests/textlayout_suite/test_first_principles.py`: the three hardcoded
   `5e-3` bounds (scikit-rf agreement test, generator cross-check test, and
   the "0.5% band" docstring) now reference `TOL_Z0_REL`.
3. `docs/integrations/openems.md`: the acceptance record now states the
   unified 2% policy. The committed-result paragraph still describes what
   the frozen evidence file records (see below) and is explicitly marked
   historical.
4. `docs/integrations/completed.json` entry "12" (openEMS): the acceptance
   string now records tolerance 2% with a note that the historical evidence
   file recorded 5%.
5. This spec file: `docs/design/z0-tolerance-v1.md`.

## What did NOT change (frozen evidence)

- `examples/showcase/02_cpw_50ohm/openems_result.json` — untouched. It
  records `characteristic_impedance_ohm = 49.71253451171291`,
  `error_pct = -0.574931`, `tolerance_pct = 5.0`, `within_tolerance: true`.
- `examples/showcase/02_cpw_50ohm/evidence/canonical.json` — untouched.

Those files are historical records of what was accepted, when, and under
which threshold. Rewriting them would falsify the audit trail. The 02
result needs no rewriting anyway: the error is −0.574931% at full precision,
which passes under 2% exactly as it passed under 5%.

## Arithmetic note (report §2.6 correction, corrected)

The research report states the 02 error "should be −0.58%, not −0.57%".
That is itself a rounding artifact: (49.71253451171291 − 50)/50 =
**−0.574931%**, which rounds to −0.57%. The report's −0.58% comes from
rounding Z0 to 49.71 first and then computing. The project's −0.57% is
arithmetically correct at full precision and is retained.

## The 02 result under the unified tolerance

- Extracted Z0: **49.71253451171291 Ω** (committed full run, openEMS via
  Octave frontend, 2026-07-05 era; `openems_result.json`).
- Target: 50.0 Ω. Error: **−0.574931%**. Tolerance: **2%**. Verdict: **PASS**.

## Pain point it answers

Top university labs will not adopt an open flow whose pass/fail bar moves
between the code and the acceptance record. One tolerance, in one place,
traceable to published solver agreement — that is the minimum for a
reproducible "matches commercial tools" claim.

## Change log

- v1, 2026-12-02: frozen at 2%. Resolves register A6 (was: needs parameters).
  Sources: research report §2.6 and §5.4; `docs/integrations/openems.md`;
  `docs/integrations/completed.json` #12; PR #17 / PR #32 first-principles
  module history.
