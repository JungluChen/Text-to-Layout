# Kinetic inductance (L□ switch) — design note v1

Document class: MANUAL_DOCUMENTATION. 2026-12-03. Design note for the
Text-to-Layout Q1 paper (PRL + Quantum, goal_8f281c03d6f6).
Register items: C1 (PEC risk), C5 (L□ switch gap). Status: **estimate done,
switch designed; generator wiring is a follow-up, not part of this note.**

This note is a design record, not a frozen spec: it freezes no L□ value.
Every L□ number in it is labelled **published** (P8's film parameters),
**derived** (computed here from those parameters), or **assumed**
(literature film parameters for Stack A, which has no measured film data).

## Verdict (one paragraph)

**The switch is needed; the veto does not trigger.** The veto condition
was "all geometries are thick-Nb wide lines AND the correction is < 1%".
Neither half holds: (1) the project ships a 4 µm spiral (445 squares)
and its rules allow 2 µm lines, so the geometries are not all wide lines;
(2) even the flagship wide CPW (10/6 µm, Stack A 180 nm Nb) corrects by
δf/f = −0.72% to −1.16% — it straddles 1%, not safely below it — and that
is 1.4–2.3× the Tier-0 frequency budget of 0.5%. On P8's 35 nm film the
same CPW corrects by −5.1%, reproducing P8's 5.4% scale on the project's
own geometry. Default stays OFF (PEC, L□ = 0), frozen in
materials-stack v1; the switch is opt-in per film, with a sourced value.

## P8 calibration (Park et al., npj Quantum Inf. (2026), P8)

P8 is open access (doi:10.1038/s41534-026-01187-1; preprint
arXiv:2410.24004). Its method (KICQ) models thin films as reactive
impedance-boundary sheets, `Zs ≈ iμ0ωλeff coth(d/λeff)` (Eq. 1), inside
otherwise conventional EPR/BBQ quantization. Devices: two-qubit and
eight-qubit chips in 35 nm disordered Nb on 550 µm c-plane sapphire.

| Quantity | Value | Condition / geometry |
| --- | --- | --- |
| Mode-frequency error, PEC | **5.4% avg** | both devices, all modes (qubits ~1%, resonators ~10–13%) |
| Mode-frequency error, KICQ | **1.1% avg** | same |
| Cross-Kerr error, PEC | **41% avg** | χ_Q,R |
| Cross-Kerr error, KICQ | **11% avg** | χ_Q,R |
| R1 frequency, measured | 6.6571 GHz | two-qubit device; design target 7.5 GHz, length ~4.2 mm |
| R1 frequency, EPR PEC | 7.4959 GHz | **+12.60%** error |
| R1 frequency, EPR KICQ | 6.6909 GHz | **+0.51%** error |
| χ_Q1,R1, measured | −3.6 MHz | |
| χ_Q1,R1, EPR PEC | −2.19 MHz | **−39.06%** error |
| χ_Q1,R1, EPR KICQ | −3.43 MHz | **−4.72%** error |
| R2 frequency, EPR PEC / KICQ | +12.49% / +1.07% | measured 6.7383 GHz |
| χ_Q2,R2, EPR PEC / KICQ | −40.78% / −7.57% | measured −3.7 MHz |
| Eight-qubit resonators | ~600 MHz low (~8.4%) | λ/4 CPW, targets 6.8–7.5 GHz; IBC residual ~100 MHz |
| 100 nm Nb CPW (Fig. 1e) | 7.064 → 6.910 GHz | −2.18% (−154 MHz) at 0 K, PEC vs IBC/BCS |
| Qubit frequencies / α | ~1% / ~1% either way | kinetic inductance barely moves the transmon itself |

Two mechanism facts matter for the paper. First, the error is almost
entirely in the *resonator* modes (qubits ~1% with or without KICQ):
the 5.4% average is qubits ≈ 1% averaged with resonators ≈ 10–13%.
Second, χ amplifies the frequency error by ~3× (39–41% χ error from
~12.6% resonator error in Table I), because χ depends on the
qubit–resonator detuning, which the resonator shift moves directly.
P8 also notes clean Al/Ta films shift resonators by "at least tens of
MHz" — thin-film-only thinking understates the problem.

### Derived L□ calibration points (computed here, NOT quoted by P8)

P8 states no per-square value. The values below are derived from film
parameters P8 publishes, via `L□ = μ0λeff coth(d/λeff)` and the
Mattis-Bardeen thin-film form `L□ = ħR□/(πΔ0)`, `Δ0 = 1.764 kB Tc`.
Implementation: `src/textlayout/verification/kinetic_inductance.py`;
tests: `tests/textlayout_suite/test_kinetic_inductance.py`.

| Film | Inputs (published) | λeff | L□ (derived) |
| --- | --- | --- | --- |
| P8 two-qubit, 35 nm Nb | Tc 7.47 K, σn 1.15e7 S/m | 113 nm | **≈ 0.47 pH/sq** (coth 0.473, MB 0.458) |
| P8 eight-qubit, 35 nm Nb | Tc 8.24 K, RRR 3.84 | 83 nm | **≈ 0.26 pH/sq** (coth 0.263, MB 0.249; assumes same ρ(300 K) as the two-qubit wafer — stated, not hidden) |
| P8 Fig. 1e, 100 nm Nb | σn 5.5e7 S/m, Tc 9.2 K | 47 nm | **≈ 0.060 pH/sq** (coth; MB thin-film form gives 0.027 — wrong by 2× because d > λeff, which is why the coth form is the general one) |

Consistency check (order-of-magnitude, not a measurement): the observed
R1 shift (+12.6%) implies kinetic participation α ≈ 21%; with
L□ = 0.47 pH/sq that implies a CPW centre width of ≈ 4.5 µm
(centre strip only), and the Fig. 1e case independently implies
≈ 3.4 µm. Both are plausible narrow CPWs. P8's main text does not state
the CPW widths, so this checks the *scale* of the derived L□, nothing more.

## Correction on project geometries

Centre-strip-only lower bounds (`Lk' = L□/w` for CPW, `Lk = L□·N□`
for spirals); ground-plane share (≤ ~30% of `Lk'`) is a follow-up, not
folded in. Stack A L□ range 0.06–0.13 pH/sq comes from literature
sputtered-Nb assumptions (ρn = 2–7e-8 Ω·m, Tc = 8.5–9.2 K) — the
project has no measured film data, and this range must not be cited as
measured. It happens to contain the legacy placeholder 0.10 pH/sq;
that does not validate the placeholder.

| Geometry | Film | α | δf/f | δZ0/Z0 or δL/L |
| --- | --- | --- | --- | --- |
| CPW 02/05, w 10 µm | Stack A 0.062 | 1.4% | **−0.72%** | Z0 +0.73% |
| CPW 02/05, w 10 µm | Stack A 0.10 | 2.3% | **−1.16%** | Z0 +1.17% |
| CPW 02/05, w 10 µm | P8 35 nm, 0.47 | 10.0% | **−5.13%** | Z0 +5.40% |
| CPW narrow, w 2 µm (RULES min) | Stack A 0.085 | 6.7% | **−3.40%** | Z0 +3.52% |
| CPW narrow, w 2 µm | P8 35 nm, 0.47 | 28% | **−15.4%** | Z0 +17.8% |
| Spiral 04 (N□ ≈ 445, Lgeo 2.9583 nH) | Stack A 0.062 | — | −0.47% (LC) | δL/L +0.93% (Lk 27.6 pH) |
| Spiral 04 | Stack A 0.10 | — | −0.75% (LC) | δL/L +1.50% (Lk 44.5 pH) |
| Spiral 04 | P8 35 nm, 0.47 | — | −3.53% (LC) | δL/L +7.07% (Lk 209 pH) |
| Spiral 04 | Ta 40 nm bound, 0.6 | — | −4.51% (LC) | δL/L +9.02% (Lk 267 pH) |

Reading: the wide CPW alone consumes 1.4–2.3× the Tier-0 0.5%
frequency budget and ~half the 2% Z0 tolerance. The λ/4 resonator
(05, PEC length 4918.465 µm) must shorten by 57 µm (Stack A) or
252 µm (P8 film) to hold 6.0 GHz. The spiral is the compact-element
case: even on thick Nb its inductance is off by ~1–1.5%, and on a
thin film by ~7%.

## Switch form (designed, analytic layer only)

- **Parameter:** per-metal-layer `L□` in pH/sq. The field already
  exists in three places (`PDKLayer.kinetic_inductance_ph_per_sq`,
  legacy `DEFAULT_MATERIALS["Nb"].kinetic_inductance_ph_per_square`,
  legacy `full_cpw_analysis(kinetic_inductance_ph_per_sq=…)`); this
  note standardises its meaning rather than inventing a fourth.
- **Default:** `0.0` = PEC / OFF, frozen (materials-stack v1). Nothing
  in the shipped examples changes.
- **Enabling rule** (from materials-stack v1, unchanged): a nonzero
  value must state its source — measured film data, or a cited paper
  value for that exact film. A derived estimate (like the P8 table
  above) may be used for screening, never frozen as a film value.
- **Analytic corrections** (implemented in
  `src/textlayout/verification/kinetic_inductance.py`, stdlib-only,
  same style as `first_principles.py`): CPW `Lk' = L□/w`, `α`,
  `δf/f = √(1−α) − 1`, `δZ0/Z0 = 1/√(1−α) − 1`; spiral
  `Lk = L□·N□`; λ/4 length `L·√(1−α)`; warning predicate.
- **Warning:** any PEC result on a geometry with `α > 1%`
  (⇔ `|δf/f| > 0.5%`, the whole Tier-0 budget) must carry a warning
  naming the would-be correction. The predicate is implemented;
  wiring it into generator/verification output is a follow-up.
- **What this note does NOT do:** no change to any generator output;
  no EM-layer impedance boundary condition (Palace IBC / openEMS
  surface impedance); no frozen L□ value for any project film.

## Existing-code audit (found while designing)

- Legacy `full_cpw_analysis` already takes `kinetic_inductance_ph_per_sq`
  (default 0.0) and corrects Z0 — but it does **not** correct the λ/4
  length it also returns. Follow-up: apply `L·√(1−α)` there.
- Legacy `superconductivity.py` already implements both L□ routes
  (`μ0λ coth(t/λ)` and Mattis-Bardeen `ħRn/(πΔ)`); the new module
  re-implements them independently and tests agreement to 1e-9
  (same philosophy as `first_principles.py` vs the generators).
- The legacy Nb default **0.10 pH/sq is a placeholder test-locked as
  the process default** (`tests/test_superconductivity.py` asserts it),
  and the meander pcell reports `estimated_kinetic_inductance_ph`
  from it. That is the one place a placeholder silently stands in for
  a measurement. Follow-up: relabel or retire that default (set 0.0
  with explicit opt-in) — not changed in this PR, which must not
  silently move a default other code depends on.
- The example PDK YAML carries illustrative L□ values (0.3/0.15/0.1
  pH/sq), correctly labelled illustrative.

## Follow-ups (not in this PR)

1. Wire the `α > 1%` warning into generator/verification output.
2. Fix the legacy `full_cpw_analysis` λ/4 length (see audit).
3. Retire/relabel the legacy 0.10 placeholder default.
4. Ground-plane share of `Lk'` for CPW (analytic, ≤ ~30% effect).
5. EM-layer validation: Palace impedance-boundary (KICQ-style) on the
   05 resonator / 02 CPW; openEMS has no clean surface-impedance path.
   Palace validation needs a working Palace run — the S1 reduced-scale
   benchmark timed out on the available machines, so this is not a
   quick check (see resource note in the coordinator report).
6. A measured L□ for the project's own film (four-point + Tc + σn)
   is the only way to freeze a Stack A value; until then Stack A
   stays PEC by default.

## PRL relevance

If the E1/F1 replication lands cleanly, the PRL centre stays the
commercial-equivalence claim. The backup centre from the register —
"the systematic effect of kinetic inductance on compact elements" —
is now quantified on project geometries: a 7% inductance error on the
shipped spiral on a thin film, 3–15% frequency errors on narrow
lines. That is a paper-sized effect, not a footnote, and it is the
reason the switch exists.
