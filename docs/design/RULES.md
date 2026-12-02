# Text-to-Layout design rules (RULES.md) — rule set v1

Document class: MANUAL_DOCUMENTATION. 2026-12-02. Frozen rule set for the
Text-to-Layout Q1 paper (PRL + Quantum, goal_8f281c03d6f6).
Register item: D1 (was: confirmed as a concept — no universal superconducting
DRC exists — with the project's own rule set missing). Status: **FROZEN v1**.

Rule-set identifier: **`textlayout-rules-v1`**
Rule-set hash (SHA-256 of the canonical rules table in §2, between the
`RULES-TABLE-BEGIN` / `RULES-TABLE-END` markers): **`1190bb92034b5dea2a2f720796821424bd2d5516825f03cda99d717dbd46ec32**`

## 1. Why this file exists

There is no universal superconducting DRC. Every number in the literature
is some process's number: Qiao et al. (arXiv:2604.11379, 2026) publish 9
quantum-specific rules for their stack; Feldmeier et al. (P2) evaluate with
185 µm minimum spacing for their study; Silicofeller's generic rules state
in writing that they are not a foundry rule deck. KLayout is a viewer and
scripting tool, not a standard. So "DRC pass" means nothing unless the rule
set is named, versioned, and hashed on every output. This file is that rule
set. A lab that re-runs our DRC with `textlayout-rules-v1` must get the same
verdict we did — that is the whole point.

This file also resolves three contradictions that were live in the repo:

1. `generic_2metal` enforces M1/M2 min width/spacing **2.0 µm**, while the
   legacy process (`generic_nb_3metal_sis_v0`) and the starter KLayout deck
   (`drc/superconducting_min_width.drc`) use **0.20 µm**. The 0.20 µm values
   belong to the legacy process, not to `generic_2metal`.
2. The starter deck reads M1 from GDS layer **(3, 0)**, but `generic_2metal`
   maps M1 to **(1, 0)**. The deck cannot check a `generic_2metal` layout
   correctly. It is superseded by this rule set for `generic_2metal`
   (see §5).
3. The shipped examples were already passing 2.0 µm rules (benchmark 01
   IDC layout declares `min_width_um: 2.0, min_gap_um: 2.0`; the 02 CPW
   uses 10 µm / 6 µm). This freeze adopts the values the code already
   enforces and the examples already pass — it does not invent stricter
   ones.

## 2. Canonical rules table (the hashed content)

<!-- RULES-TABLE-BEGIN -->
textlayout-rules-v1
technology: generic_2metal
grid_nm: 5.0
layer M1: gds=(1,0) material=Nb thickness_nm=180 min_width_um=2.0 min_spacing_um=2.0
layer M2: gds=(2,0) material=Nb thickness_nm=200 min_width_um=2.0 min_spacing_um=2.0
layer JJ: gds=(3,0) material=AlOx thickness_nm=2 min_width_um=0.1 min_spacing_um=0.2
layer GND: gds=(10,0) material=Nb thickness_nm=180 min_width_um=2.0 min_spacing_um=2.0
layer TEXT: gds=(63,0) material=n/a thickness_nm=0 min_width_um=0.0 min_spacing_um=0.0
global min_cpw_gap_um: 1.0
global min_junction_um: 0.1 x 0.1
global edge_clearance_um: 150.0
global port_rule: CPW=6 explicit ports; resonator=open+short boundaries; IDC=2 ports
<!-- RULES-TABLE-END -->

SHA-256 of the bytes between the markers (exclusive), computed at freeze
time: recorded in the header above. If any value in this table changes, the
identifier becomes `textlayout-rules-v2` and the hash is recomputed — v1
values are never edited in place.

## 3. Rules in full

### 3.1 Layers and minimum width / spacing

| Layer | GDS (layer, datatype) | Material | Thickness | Min width | Min spacing | Provenance |
| --- | --- | --- | --- | --- | --- | --- |
| M1 | (1, 0) | Nb | 180 nm | **2.0 µm** | **2.0 µm** | Enforced in code (`technology_library.py`); thicknesses from legacy `DEFAULT_LAYERS` |
| M2 | (2, 0) | Nb | 200 nm | **2.0 µm** | **2.0 µm** | Enforced in code; thicknesses from legacy `DEFAULT_LAYERS` |
| JJ | (3, 0) | AlOx | 2 nm | **0.1 µm** | **0.2 µm** | Enforced in code (`technology_library.py`) |
| GND | (10, 0) | Nb | 180 nm | **2.0 µm** | **2.0 µm** | Enforced in code |
| TEXT | (63, 0) | annotation | — | — (no rule) | — (no rule) | Labels only; never part of electrical geometry |

Enforcement: `check_minimum_width`, `check_minimum_gap`,
`check_geometry_spacing`, and `check_idc_no_shorts` in
`src/textlayout/verification/checks.py` read these limits from the
technology object (or a per-spec `rules` override, which may only tighten,
never loosen). A spec-level override such as the showcase 01 IDC layout's
`min_width_um: 4.0` is a stricter local bound, not a change to this table.

Out of scope for this rule set: M3, VIA12, VIA23, UNDERCUT, MARKER,
CHIP_BOUNDARY, KEEPOUT, PORT — those layers exist only in the legacy
process `generic_nb_3metal_sis_v0` and have no `generic_2metal` mapping.
A layout that needs them is not a `textlayout-rules-v1` layout.

### 3.2 Manufacturing grid

All geometry snaps to a **5 nm** grid (`generic_2metal.grid_nm = 5.0`).
Coordinates not on the grid are non-conforming, even if every width/spacing
rule passes. (The `Technology` dataclass default is 1 nm; the frozen value
for this rule set is the `generic_2metal` value, 5 nm.)

### 3.3 Global rules

| Rule | Value | Provenance |
| --- | --- | --- |
| Minimum CPW gap | **1.00 µm** | Legacy `DEFAULT_RULES.min_cpw_gap_um`. Subordinate to the 2.0 µm min spacing wherever both apply — the stricter value governs. The shipped CPW gap is 6 µm, so this rule is not currently binding. |
| Minimum junction | **0.10 µm × 0.10 µm** | Legacy `DEFAULT_RULES.min_junction_width_um / min_junction_height_um` |
| Edge clearance | **150 µm** from chip/tile edge | `TestChipSpec.margin_um` default (150.0 µm, "Keep-out from the tile edge"). Every component must lie inside the usable area `tile − 2 × margin` on each axis; the test-chip validator already rejects layouts that violate this. |
| Via rules | not applicable | No via layers exist in `generic_2metal`. Legacy via values (0.30/0.40 µm) belong to the legacy process only. |

### 3.4 Port and connectivity rules

| Component | Rule | Enforcing check |
| --- | --- | --- |
| CPW | Exactly 6 explicit ports: `RF_IN`, `RF_OUT`, `GND_L_IN`, `GND_L_OUT`, `GND_R_IN`, `GND_R_OUT` | `check_rf_port_semantics` |
| Quarter-wave resonator | Explicit coupled-open boundary AND grounded-short boundary | `check_resonator_boundaries` |
| IDC | Exactly 2 ports (`P1`/`P2`; `INPUT`/`OUTPUT` for the JPA layout role); two disjoint alternating comb nets covering all 2 + 2·pairs polygons; opposing-comb clearance ≥ min gap | `check_ports`, `check_idc_connectivity`, `check_idc_no_shorts` |
| Spiral inductor | Continuous centerline (≥ 4 points) and exactly 2 terminals | `check_spiral_centerline` |
| SQUID | Loop closed (port/netlist consistency; see §4) | port/netlist consistency guarantee |
| All components | Port positions must agree with the circuit netlist (LVS level); a port that names a net that does not exist is a failure, not a warning | §4 guarantee 6 |

## 4. Deterministic-generator guarantees (register D2, tied to this version)

The generator guarantees below hold **under `textlayout-rules-v1`** and are
void if the rule set changes without re-running the checks. Each guarantee
names the check that enforces it; a guarantee with no enforcing check is
marked as such.

1. **Closed polygons, no self-intersection, no zero-area or duplicate
   points.** Enforced by construction in the generators and by
   `check_component_generated` / `check_bounding_box` (area > 0).
2. **Grid alignment.** All coordinates on the 5 nm grid (§3.2).
3. **No unintended overlap / short.** Same-layer features respect min
   spacing; opposing IDC combs respect min gap.
   Enforced by `check_geometry_spacing`, `check_idc_no_shorts`.
4. **Minimum width / gap never shrunk by construction.** Min width/gap hold
   at bends, T-junctions, and finger ends, not just on straight sections.
   Enforced by `check_minimum_width`, `check_minimum_gap`.
5. **Inside the chip boundary.** All geometry inside the 150 µm edge
   clearance (§3.3). Enforced for test chips by the `TestChipSpec`
   validator; single-component layouts must satisfy it when placed on a
   tile (no standalone boundary check exists yet — see §6).
6. **Ports / netlist consistency.** Port names, net assignments, and the
   circuit netlist agree; SQUID loops are closed.
   Enforced by `check_ports`, `check_rf_port_semantics`,
   `check_idc_connectivity`, `check_resonator_boundaries`.
7. **Determinism.** Same input hash → same GDS bytes. The rule-set
   identifier and hash (§2) are part of the input: the same layout under a
   different rule-set version is a different output.

## 5. Superseded documents (do not use for `generic_2metal`)

- `drc/superconducting_min_width.drc` (starter deck): **superseded** for
  `generic_2metal`. It checks 0.20 µm widths/spacings on GDS layers
  (3,0)/(5,0)/(6,0)/(4,0), which are the legacy process's layer numbers,
  not `generic_2metal`'s. It remains in the repo as a KLayout batch-mode
  example only; its verdicts on `generic_2metal` layouts are invalid.
- Legacy `DEFAULT_PROCESS` values (`generic_nb_3metal_sis_v0`, 0.20 µm
  M1/M2 rules, M3/via rules): a **different rule set for a different
  process**, not a looser version of this one. Do not merge the two tables.
- Silicofeller generic rules (trace ≥ 5 µm, gap ≥ 4 µm) and Feldmeier P2
  evaluation values (185 µm spacing): literature references, not this
  project's rules. Cited in the research report §2.8 only to show that no
  universal values exist.

## 6. Rule-set hash on every output (requirement)

Every generator output and verification report must record:

```text
ruleset: textlayout-rules-v1
ruleset_sha256: <hash from §2 header>
```

**Status at v1 freeze: requirement stated, not yet implemented in code.**
No generator or evidence writer currently emits these two fields. Until the
implementation lands, a "DRC pass" claim must cite this file and version by
hand in the accompanying report, and any output without the fields is
unverifiable against a rule-set version. Implementing the emission (and a
`--ruleset` verification flag) is the first follow-up; the frozen values in
§2 do not depend on it.

## 7. Regression anchors for v1

The golden polygon counts recorded at PR #22 are the v1 regression anchors —
a generator change that alters any count without a rule-set version bump is
a regression, not an improvement:

| Component | Polygons |
| --- | --- |
| IDC | 46 |
| CPW | 3 |
| Spiral | 18 |
| Resonator | 8 |
| SQUID | 12 |
| TestStructure | 48 |
| TestChip | 191 |

KLayout GDS readback passes on each shipped example under v1.

## 8. Pain point it answers

A lab that cannot re-run your DRC cannot trust your signoff — and a
"DRC pass" with no named rule set is exactly that. Versioned rules plus a
hash turn signoff from a claim into a checkable artifact, which is what a
foundry-less open flow has to offer instead of a foundry deck.

## Change log

- v1, 2026-12-02: frozen. Resolves register D1 (was: concept confirmed,
  project rule set missing). Sources: research report §2.8;
  `src/textlayout/knowledge/technology_library.py`;
  `src/textlayout/_legacy/process.py`; `drc/superconducting_min_width.drc`;
  `src/textlayout/verification/checks.py`;
  `src/textlayout/schemas/dsl/test_chip.py` (margin default 150 µm);
  PR #22 golden polygon counts.
