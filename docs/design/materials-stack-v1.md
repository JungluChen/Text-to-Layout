# Materials stack — frozen specification v1

Document class: MANUAL_DOCUMENTATION. 2026-12-02. Frozen design specification
for the Text-to-Layout Q1 paper (PRL + Quantum, goal_8f281c03d6f6).
Register item: C2 (was: needs parameters). Status: **FROZEN v1**.

## Why this spec exists

Silicon's permittivity is quoted as 11.9 in one part of this project and
11.45 in another — and the difference moves every resonator frequency by
~1.8%, more than three times the paper's 0.5% Tier-0 frequency target. A
lab that reproduces our numbers with the wrong εr will conclude our flow is
wrong, when the flow was never told which value to use. The same silent
mixing affects loss tangents (the illustrative database still carries a bulk
Si tanδ 2.7× smaller than the measured mK value) and kinetic inductance
(a placeholder value that must never be cited as measured). This spec
freezes two named stacks and states which value applies where. **The two
stacks must never be mixed inside one comparison.**

## Stack A — default design stack (room-temperature analytic)

The stack every generator, analytic formula, and shipped example uses unless
a document explicitly says "Stack B".

| Parameter | Frozen value | Source in repo / literature |
| --- | --- | --- |
| Substrate | high-resistivity Si | `Technology.substrate_epsilon_r` |
| εr | **11.9** | `generic_2metal` (`technology_library.py`); Steer, *Microwave and RF Design II* (HR-Si 11.9); report §2.1 |
| εeff (thick substrate) | **6.45** = (11.9+1)/2 | Simons 2001, Ch. 2 |
| Substrate thickness h | **500 µm** | `formulas.cpw_skrf_z0` default; CPW generator "500 um substrate assumption" |
| Metal model (analytic) | zero-thickness PEC | `first_principles.py`, `formulas.py` |
| M1 physical thickness | **180 nm Nb** | legacy `DEFAULT_LAYERS` (`_legacy/process.py`) |
| M2 physical thickness | **200 nm Nb** | legacy `DEFAULT_LAYERS` |
| M3 physical thickness | **350 nm Nb** | legacy `DEFAULT_LAYERS` (legacy process only; not in `generic_2metal`) |
| JJ barrier | **2 nm AlOx, εr = 9.0** | legacy `DEFAULT_MATERIALS` |
| Bulk Si tanδ (mK) | **2.7e-6** | Checchin et al., Phys. Rev. Applied 18, 034013 (2022), P15 — see §"Loss tangents" |

Note: `generic_2metal` carries no thickness field, so the physical metal
thicknesses are frozen here from the legacy process stack
(`generic_nb_3metal_sis_v0`), the only thickness values in the repo. The
analytic models treat metal as zero-thickness PEC; the thicknesses above
apply to finite-thickness EM work and to any claim about kinetic inductance
or measured frequency shifts.

## Stack B — low-temperature / SQDMetal comparison stack

Use **only** when replicating SQDMetal (P4) or comparing against mK
measurements. Every number produced under Stack B must be labelled Stack B.

| Parameter | Frozen value | Source |
| --- | --- | --- |
| εr | **11.45** | SQDMetal (P4, §III); Checchin low-temperature εr ≈ 11.5 (P15) |
| εeff (thick substrate) | **6.225** = (11.45+1)/2 | Simons 2001, Ch. 2 |
| Substrate thickness h | **500 µm** (same as Stack A unless the replicated device states otherwise) | project default; SQDMetal device thicknesses vary — record the actual h per replication |
| Everything else (metal, tanδ, L□) | same values as Stack A unless stated | — |

**Frequency shift between stacks:** f0 scales as 1/√εeff, so a Stack B
device resonates higher than the same geometry under Stack A by
√(6.45/6.225) = **1.0179 (+1.79%)**. The IDC Bahl value also shifts:
0.6983 pF (Stack A) → **0.6772 pF** (Stack B) at the frozen IDC geometry.
Any comparison that mixes stacks inherits a ~1.8% systematic error before
any solver runs.

## Mixing found in the repo (now assigned, not hidden)

- `Technology.generic_2metal.substrate_epsilon_r = 11.9` → **Stack A**.
  This is what the generators, the 01 IDC benchmark, and the 02 CPW
  acceptance actually used.
- Legacy `DEFAULT_MATERIALS["Si"].relative_permittivity = 11.45` →
  **Stack B**. It is the low-temperature value, not a second opinion on the
  same stack.
- No code changes are made by this spec. The code deltas are recorded as
  follow-ups in §"Code alignment follow-ups" so the freeze itself is not
  blocked on refactoring.

## Loss tangents

| Channel | tanδ | Thickness | εr | Status | Source |
| --- | --- | --- | --- | --- | --- |
| Bulk substrate (HR-Si, mK) | **2.7e-6** | bulk | 11.9 / 11.45 per stack | **Measured** (frozen paper value) | Checchin 2022 (P15); QPDK Monte-Carlo notes cite the same value |
| Metal–substrate interface | 2.0e-3 | 3 nm | 10.0 | Illustrative | Wenner et al., APL 99, 113513 (2011) |
| Metal–air interface | 2.0e-3 | 3 nm | 10.0 | Illustrative | Wenner 2011 |
| Substrate–air interface | 2.0e-3 | 3 nm | 4.0 | Illustrative | Wenner 2011 |
| Junction dielectric (AlOx) | 3.0e-3 | 2 nm | 10.0 | Illustrative placeholder | `materials.py` — process-specific, not modelled by the analytic backend |

Two warnings travel with this table. First, the Checchin value is **~10×
larger than the old 1e-7-scale assumption**; any Q/T1 estimate still using
the old scale overestimates coherence by an order of magnitude. The
illustrative database
(`knowledge/materials/illustrative_si_surface_loss.yaml`) currently carries
bulk tanδ = **1.0e-6** — that value is superseded for paper claims by the
2.7e-6 frozen here; updating the YAML is a follow-up (see below), not part
of this freeze. Second, Checchin measured a **bulk Si wafer**, not device
interfaces: the 2.7e-6 must never be applied to a surface participation
ratio (register C3). T1 estimates must always state the stack and the tanδ
assumption per interface (register B3, C4).

## Kinetic inductance (L□ switch)

| Setting | Frozen value | Meaning |
| --- | --- | --- |
| Default | **OFF — PEC, L□ = 0 pH/sq** | All analytic models and shipped examples. The PEC risk (register C1: up to 5.4% frequency / 41% cross-Kerr error on thin films) must be stated wherever PEC results are quoted for thin-film, narrow-line, or compact devices. |
| Nb placeholder in code | 0.10 pH/sq | Legacy `DEFAULT_MATERIALS["Nb"].kinetic_inductance_ph_per_square`, explicitly marked "placeholder; replace with measured film data". **Never cite as measured.** |
| Ta 40 nm (literature anchor) | **≤ 0.6 pH/sq** | Delfanazari et al., Sci. Rep. 15, 27113 (2025), P16 |
| Disordered Nb 35 nm (KICQ) | value not frozen | Park et al., npj QI (2026), P8, demonstrates the effect size but the report states no per-square L□ to freeze. Do not invent one. |

Rule: enabling the L□ correction requires stating the per-film value **and
its source** (measured film data or a cited paper value for that exact film).
The implementation of the switch itself is register item C5 (open gap) and
is not part of this spec.

## Code alignment follow-ups (not done by this freeze)

1. `illustrative_si_surface_loss.yaml`: bulk substrate tanδ 1.0e-6 → 2.7e-6
   (Checchin, mK), with the calibration label updated from
   `illustrative_literature_range` to the measured citation.
2. `Technology` should gain explicit `substrate_thickness_um` and
   per-layer `thickness_nm` fields so Stack A thicknesses live in the
   technology object instead of only in this document and the legacy
   process module.
3. A `stack` label ("A" / "B") on every generator output and evidence file,
   so a mixed-stack comparison fails loudly instead of silently.

## Pain point it answers

A top lab's first reproduction attempt fails on a 1.8% frequency offset
that is not physics but bookkeeping. Freezing the stack — and labelling
every number with it — turns that failure into a one-line check.

## Change log

- v1, 2026-12-02: frozen. Resolves register C2 (was: needs parameters).
  Sources: research report §2.1, §2.7, P4, P8, P15, P16;
  `src/textlayout/knowledge/technology_library.py`;
  `src/textlayout/_legacy/process.py`;
  `src/textlayout/epr/materials.py` and
  `src/textlayout/knowledge/materials/illustrative_si_surface_loss.yaml`.
