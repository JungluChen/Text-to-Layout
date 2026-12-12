# Text-to-Layout

**An open, local-first design system for superconducting quantum circuits:
from a stated electrical intent to inspectable geometry and reproducible
simulation evidence.**

Text-to-Layout connects natural-language or typed electrical goals to a
validated layout DSL, deterministic GDS generation, independent geometry
readback, open-source solver adapters, EPR/coherence analysis, and an evidence
record that says exactly how far each result can be trusted. The innovation is
the combination: one deterministic, fully open path from intent to layout,
design-rule checks, electromagnetic extraction, and evidence—without requiring
a commercial EDA licence for the core workflow.

> **Current release state:** version `0.3.1` is an unpublished candidate, not a
> PyPI release. Install from this repository for now. A native PySide6 desktop
> application is in development in open pull requests and is not yet part of
> the supported release surface.

**Document class: MANUAL_DOCUMENTATION.** Generated evidence blocks are marked
in place; current test and platform summaries live in
[PROJECT_STATUS.md](PROJECT_STATUS.md).

## Why this project is different

Most layout automation stops at drawing shapes. Text-to-Layout treats the
drawing as only one artifact in a scientific chain:

1. **Intent is typed, not trusted.** A prompt or electrical goal becomes a
   Pydantic-validated design intent and Layout DSL with explicit units,
   process limits, footprint constraints, and target tolerances.
2. **Geometry is deterministic.** Python generators—not a language model—own
   every polygon, port, layer assignment, and GDS export.
3. **Verification is independent.** KLayout reads the exported file back and
   checks the geometry that actually landed on disk.
4. **Solvers stay in their lanes.** Analytical models, prepared solver inputs,
   executed solver output, numerical convergence, and physics validation are
   separate states. A missing solver produces an honest skip, never a
   fabricated result.
5. **Evidence is the product.** Reports retain inputs, assumptions, solver
   provenance, extracted values, tolerances, and missing gates so another
   engineer can reproduce or challenge the claim.
6. **Tools plug in on demand.** The integration programme audits external
   open-source tools one at a time and exposes them through typed adapters and
   isolated plugin manifests instead of making every dependency mandatory.

The product path is local-first and deterministic: no LLM API call is needed
to parse the supported prompts, generate geometry, verify the layout, or mint
an evidence status.

## Verified snapshot

| Area | Current evidence |
| --- | --- |
| Quarter-wave resonator | The [05 showcase](examples/showcase/05_quarter_wave_resonator_6ghz/) records `f0 = 6.000 ± 0.004 GHz` from direct-drive openEMS probe ring-down. Its canonical scientific validation level is `NUMERICALLY_CONVERGED`; see the [canonical evidence](examples/showcase/05_quarter_wave_resonator_6ghz/evidence/canonical.json) and [probe-ringdown packet](examples/showcase/05_quarter_wave_resonator_6ghz/extraction/probe_ringdown/). |
| Resonator loss calibration | Loaded Q follows `Q = 1.44 × 0.0158 × R` for `R` in `[63.3 kΩ, 633 kΩ]`, based on measured values of 1,448 and 14,190. The committed evidence does not claim a lossless Q or a physical-device Q. |
| Tool integrations | **59/100** candidate integrations have completed the repository's full evidence checklist. See the generated [integration checklist](docs/integrations/checklist.md). |
| CLI | `textlayout` exposes **22 subcommands** covering design, prompt workflows, generation, commercial-format interchange, verification, EPR, evidence, doctor checks, jobs, serving, simulation, yield, chip analysis, PDK inspection, measurement correlation, and bounded external-tool operations. |
| Package | Version `0.3.1`, currently an unpublished candidate. The supported package and command are `textlayout`; the historical distribution name is `text-to-gds`. |

No showcase carries full physics signoff, and nothing in this repository is FABRICATION READY.

## 30-second demo

Install the locked development environment, inspect the local toolchain, then
run one closed-loop design:

```bash
git clone https://github.com/JungluChen/Text-to-Layout.git
cd Text-to-Layout
uv sync --frozen --python 3.12
uv run textlayout doctor
uv run textlayout prompt "Create a 0.6 pF IDC on silicon at 6 GHz with 2 um min gap" --out out/idc_demo
```

The prompt path parses intent, builds and tunes the typed DSL, generates and
verifies geometry, prepares or runs an available solver, and writes an evidence
report. A typical output directory contains:

```text
intent.json             parsed, typed design intent
layout.json             Layout DSL and provenance
output.gds              generated mask geometry
output.svg / output.png previews
verification.json       geometry and design-rule checks
simulation.json         typed simulation/evidence status
optimization.json       analytical initialization and tuning history
workflow_trace.json     stage-by-stage execution record
report.md               target, result, assumptions, and limitations
```

> This project is not fabrication-ready by default. Generated layouts are
> research candidates that still require process-specific DRC, expert review,
> electromagnetic correlation, and measurement validation.

For a solver-free first run, add `--no-solver`. For a typed electrical goal,
use:

```bash
uv run textlayout design examples/requirements/50ohm_connection.json --out out/connection --no-solver
```

## How it works

```text
natural language or typed electrical goal
  -> deterministic intent parsing
  -> validated Layout DSL (the AI firewall)
  -> analytical sizing and bounded parameter search
  -> deterministic geometry generation
  -> GDS / DXF / SVG / PNG / JSON export (DXF + Touchstone interchange:
     docs/commercial-format-interchange.md)
  -> independent KLayout readback and geometry checks
  -> solver preparation or guarded solver execution
  -> parsed extraction and target comparison
  -> EPR / coherence, yield, chip, and measurement analysis where supported
  -> evidence-backed report
```

Three invariants hold the design together:

- **The DSL is the firewall.** An agent may propose typed parameters; it does
  not write polygons or GDS directly.
- **Evidence is minted in one place.** Only the evidence contract can promote
  a result, and only when the required artifacts exist.
- **Failed verification does not export final geometry.** Diagnostics are
  retained instead of silently producing a mask.

See [ARCHITECTURE.md](ARCHITECTURE.md) and
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the module map and dependency
rules.

## Evidence, without inflation

Text-to-Layout distinguishes what was estimated, what was prepared, what a
solver actually executed, and what survived numerical and scientific checks.

| Status | Meaning |
| --- | --- |
| `GEOMETRY_PASS` | Geometry was generated and independent readback checks passed. |
| `ANALYTICAL_ONLY` | An equation produced an estimate; no solver result is claimed. |
| `SIMULATION_INPUT_PREPARED` | Solver inputs exist, but execution is not claimed. |
| `SKIPPED_SOLVER_ABSENT` | A required external solver was unavailable and the run skipped honestly. |
| `SIMULATION_EXECUTED` | A solver ran and its output was parsed. |
| `OUTPUT_PARSED` | A finite extracted value exists, without sufficient convergence evidence for a stronger claim. |
| `NUMERICALLY_CONVERGED` | Extracted value, target tolerance, and recorded convergence evidence agree within the stated scope. |
| `NOT_FABRICATION_READY` | The artifact is not approved for fabrication. |

The headline showcase values below are generated from committed canonical
evidence:

<!-- BEGIN GENERATED: headline-evidence -->

<!-- Generated from examples/showcase/*/evidence/canonical.json. Do not edit. -->

| Quantity | Target | Solver-extracted | Error | Target tolerance passed | Scientific validation level |
| --- | --- | --- | --- | --- | --- |
| 01_idc_0p6pf capacitance | 0.600000 pF | 0.598641 pF | 0.227% | `True` | `NUMERICALLY_CONVERGED` |
| 02_cpw_50ohm characteristic_impedance | 50.000000 ohm | 49.712535 ohm | 0.575% | `True` | `NUMERICALLY_CONVERGED` |
| 03_idc_cpw_test_structure capacitance | 0.600000 pF | 0.610019 pF | 1.670% | `True` | `NUMERICALLY_CONVERGED` |
| 04_spiral_inductor_3nh inductance | 3.000000 nH | 2.958308 nH | 1.390% | `True` | `OUTPUT_PARSED` |
<!-- END GENERATED: headline-evidence -->

## Four MVP examples

These four examples exercise the complete artifact contract. Every row links
to committed geometry, verification, simulation, trace, and canonical evidence
artifacts.

<!-- BEGIN GENERATED: showcase-table -->

<!-- Generated from examples/showcase/*/evidence/canonical.json. Do not edit. -->

| # | Target | Prompt | Output | Step Results | Evidence Status |
|---|--------|--------|--------|--------------|-----------------|
| 1 | 0.6 pF interdigitated capacitor for a lumped LC / JPA front end | Create a 0.6 pF interdigitated capacitor on silicon at 6 GHz with 2 um minimum gap, 4 um finger width, and two RF ports. | [![IDC](examples/showcase/01_idc_0p6pf/output.png)](examples/showcase/01_idc_0p6pf/output.svg) | [report](examples/showcase/01_idc_0p6pf/report.md) · [simulation](examples/showcase/01_idc_0p6pf/simulation.json) · [trace](examples/showcase/01_idc_0p6pf/workflow_trace.json) · [evidence](examples/showcase/01_idc_0p6pf/evidence/canonical.json) | **NUMERICALLY_CONVERGED** -- FasterCap extracted 0.598641 pF versus 0.600000 pF target; 0.227% error, target_tolerance_passed=`True`. Convergence: `fastercap_automatic_refinement`. Missing gates: solver identity hash or immutable container digest, non-empty passing physical sanity checks, split execution/generation environment identity. **NOT_FABRICATION_READY** |
| 2 | 50 ohm coplanar-waveguide feedline for microwave routing | Create a 50 ohm CPW feedline on silicon at 6 GHz with ground-signal-ground geometry and labeled input/output ports. | [![CPW](examples/showcase/02_cpw_50ohm/output.png)](examples/showcase/02_cpw_50ohm/output.svg) | [report](examples/showcase/02_cpw_50ohm/report.md) · [simulation](examples/showcase/02_cpw_50ohm/simulation.json) · [trace](examples/showcase/02_cpw_50ohm/workflow_trace.json) · [evidence](examples/showcase/02_cpw_50ohm/evidence/canonical.json) | **NUMERICALLY_CONVERGED** -- openEMS+scikit-rf extracted 49.712535 ohm versus 50.000000 ohm target; 0.575% error, target_tolerance_passed=`True`. Convergence: `fdtd_energy_decay_and_excitation_support`. Missing gates: solver identity hash or immutable container digest, non-empty passing physical sanity checks, split execution/generation environment identity, openEMS mesh-ladder GCI (F7): single-mesh, no GCI -- F7 requires a >=3-point mesh ladder with GCI < 1.0% for Z0 before promotion to PHYSICS_VERIFIED. **NOT_FABRICATION_READY** |
| 3 | 0.6 pF IDC with CPW launches for on-chip measurement | Create a test structure with a 0.6 pF IDC connected to two 50 ohm CPW feedlines, with GSG-style launch regions, ground clearance, and measurement-friendly port labels. | [![TestStructure](examples/showcase/03_idc_cpw_test_structure/output.png)](examples/showcase/03_idc_cpw_test_structure/output.svg) | [report](examples/showcase/03_idc_cpw_test_structure/report.md) · [simulation](examples/showcase/03_idc_cpw_test_structure/simulation.json) · [trace](examples/showcase/03_idc_cpw_test_structure/workflow_trace.json) · [evidence](examples/showcase/03_idc_cpw_test_structure/evidence/canonical.json) | **NUMERICALLY_CONVERGED** -- FasterCap extracted 0.610019 pF versus 0.600000 pF target; 1.670% error, target_tolerance_passed=`True`. Convergence: `fastercap_automatic_refinement`. Missing gates: solver identity hash or immutable container digest, non-empty passing physical sanity checks, split execution/generation environment identity. **NOT_FABRICATION_READY** |
| 4 | Compact planar spiral inductor targeting 3 nH | Create a compact planar spiral inductor targeting 3 nH with 4 turns, 4 um trace width, 2 um spacing, and two labeled ports. | [![SpiralInductor](examples/showcase/04_spiral_inductor_3nh/output.png)](examples/showcase/04_spiral_inductor_3nh/output.svg) | [report](examples/showcase/04_spiral_inductor_3nh/report.md) · [simulation](examples/showcase/04_spiral_inductor_3nh/simulation.json) · [trace](examples/showcase/04_spiral_inductor_3nh/workflow_trace.json) · [evidence](examples/showcase/04_spiral_inductor_3nh/evidence/canonical.json) | **OUTPUT_PARSED** -- fasthenry extracted 2.958308 nH versus 3.000000 nH target (-1.390%), but no convergence criterion is evidenced, so it is **not** physics-verified. **NOT_FABRICATION_READY** |
<!-- END GENERATED: showcase-table -->

No example is fabrication-ready. Each folder retains `prompt.txt`,
`intent.json`, `layout.json`, `output.gds`, previews, KLayout readback,
verification, simulation, optimization, workflow trace, report, and a
per-example README.

## What is verified and what is not

<!-- BEGIN GENERATED: evidence-summary -->

<!-- Generated from examples/showcase/*/evidence/canonical.json. Do not edit. -->

| Showcase | Scientific validation level | Target tolerance passed | Scope | Evidence |
| --- | --- | --- | --- | --- |
| 01_idc_0p6pf | `NUMERICALLY_CONVERGED` | `True` | idc_electrodes | extracted `0.598641` pF versus `0.600000` pF target; `-0.227%` error |
| 02_cpw_50ohm | `NUMERICALLY_CONVERGED` | `True` | through_line_center_conductor | extracted `49.712535` ohm versus `50.000000` ohm target; `-0.575%` error |
| 03_idc_cpw_test_structure | `NUMERICALLY_CONVERGED` | `True` | embedded_idc_region_only | extracted `0.610019` pF versus `0.600000` pF target; `+1.670%` error |
| 04_spiral_inductor_3nh | `OUTPUT_PARSED` | `True` | spiral_winding | extracted `2.958308` nH versus `3.000000` nH target; `-1.390%` error |

**NUMERICALLY_CONVERGED** (3): `01_idc_0p6pf`, `02_cpw_50ohm`, `03_idc_cpw_test_structure` -- a historical solver output re-parses to the value shown, a convergence criterion was recorded, and target tolerance passed. This is not full physics signoff.

**SIMULATION_EXECUTED** (2): `02_cpw_50ohm`, `04_spiral_inductor_3nh` — a solver ran and produced a finite value, but the result is not verified (no convergence criterion evidenced, or no mesh-ladder GCI under F7).

**SIMULATION_INVALID** (0): none — a solver ran and its output failed a physical-sanity check. No quantity was extracted.

**ANALYTICAL_ONLY** (0): none — no solver result for this scope.

**Archived examples (not counted above; see `PROJECT_STATUS.md`): `05_quarter_wave_resonator_6ghz` (`NUMERICALLY_CONVERGED`), `06_research_test_chip` (`ANALYTICAL_ONLY`), `07_overlap_routing_evaporation` (`ANALYTICAL_ONLY`), `08_junction_ebeam_variant` (`ANALYTICAL_ONLY`), `09_cpw_resonator_process` (`ANALYTICAL_ONLY`), `10_transmon_readout_profiles` (`ANALYTICAL_ONLY`).**

**Not claimed at all:** self-resonance, loss/Q, EM transitions, JJ physics on generic placeholders, and the fabrication readiness of anything. No example is fabrication-ready.
<!-- END GENERATED: evidence-summary -->

<!-- BEGIN GENERATED: verified-list -->

The `NUMERICALLY_CONVERGED` artifacts are [01_idc_0p6pf](examples/showcase/01_idc_0p6pf/) (FasterCap, scope `idc_electrodes`), [02_cpw_50ohm](examples/showcase/02_cpw_50ohm/) (openEMS+scikit-rf, scope `through_line_center_conductor`), [03_idc_cpw_test_structure](examples/showcase/03_idc_cpw_test_structure/) (FasterCap, scope `embedded_idc_region_only`). Each keeps historical solver provenance and target agreement, but missing scientific-validation gates are still recorded in canonical evidence.
<!-- END GENERATED: verified-list -->

The resonator showcase is tracked separately from the four MVP rows because
its evidence comes from a direct-drive probe ring-down rather than the older
port-driven measurement configuration. Its result is scoped to the simulated
system and calibrated loss model; it does not establish a fabricated device's
Q or foundry readiness.

Trust artifacts:

- [PROJECT_STATUS.md](PROJECT_STATUS.md) — generated package, CLI, showcase,
  and limitation status.
- [CLEAN_ROOM_VERIFICATION.md](CLEAN_ROOM_VERIFICATION.md) — fresh-checkout
  local CLI/API/plugin-style verification. This repo is **not** claimed to be
  "public ChatGPT plugin ready"; that requires a public HTTPS deployment (see
  [docs/public_gpt_action_deployment.md](docs/public_gpt_action_deployment.md)).
- [docs/artifact_policy.md](docs/artifact_policy.md) — deterministic artifact
  and timestamp policy.
- [examples/acceptance/](examples/acceptance/) — feasible, infeasible, and
  auto-sized acceptance packets.

## Component support matrix

Validated in CI by `scripts/validate_readme_claims.py`: every "yes" must map
to committed schemas, generators, research models, tests, and benchmark
artifacts.

| Component | Geometry | Analytical estimate | Solver input | Solver executed | Scientific validation | Status |
| --- | --- | --- | --- | --- | --- | --- |
| IDC | yes | yes (Bahl/Alley) | yes (FasterCap/FastCap) | environment-dependent (runs when installed; honest skip otherwise) | environment-dependent | Supported — full closed loop |
| CPW | yes | yes (scikit-rf or Simons/Hilberg fallback) | yes (openEMS/CSXCAD model) | environment-dependent | environment-dependent | Supported — conditional solver closed loop |
| SpiralInductor | yes | yes (Mohan/Wheeler) | yes (FastHenry) | environment-dependent | environment-dependent | Supported — conditional solver closed loop |
| QuarterWaveResonator | yes | yes (λ/4 line theory) | yes (openEMS/CSXCAD model) | environment-dependent | environment-dependent | Supported — conditional solver closed loop |
| SQUID | yes | yes (RSJ/Josephson + loop estimate) | conditional (explicit Ic/R/C required) | environment-dependent | no by default | Experimental — generic JJ geometry is not foundry-qualified |
| TestStructure | yes | yes (Bahl IDC + conformal CPW feed) | yes (embedded IDC region) | environment-dependent | environment-dependent | Supported — documented extraction region |
| TestChip | yes | yes (per-sub-device models) | yes (sub-block decks) | sub-block only | no for the full tile | Supported — sub-block evidence map |

"Environment-dependent" means the adapter runs only when the external tool is
installed and discoverable. Otherwise the result remains prepared or
`SKIPPED_SOLVER_ABSENT`; installation alone never upgrades evidence.

## Installation and interfaces

Python 3.11 or newer is required; Python 3.12 is the recommended tested
environment.

```bash
git clone https://github.com/JungluChen/Text-to-Layout.git
cd Text-to-Layout
uv sync --frozen --python 3.12
uv run textlayout --help
uv run textlayout doctor --json
```

Without `uv`, create a virtual environment and install the checkout in editable
mode:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -U pip
pip install -e ".[dev]"
```

The distribution metadata name remains `text-to-gds` for historical reasons.
The supported import package and CLI are `textlayout`. Optional extras are
installed from the checkout, for example `pip install -e ".[rf]"` for
scikit-rf support. External solver executables remain separate installations;
they are discovered and probed rather than silently bundled.

Useful entry points:

```bash
uv run textlayout prompt "Create a 50 ohm CPW on silicon at 6 GHz with 8 um min gap" --out out/cpw
uv run textlayout verify examples/benchmarks/01_idc_0p6pf/layout.json
uv run textlayout generate examples/benchmarks/01_idc_0p6pf/layout.json --out out/idc
uv run textlayout evidence check --help
uv run textlayout serve --host 127.0.0.1 --port 8000
```

The local API and CLI share the deterministic workflow. The
[guidebook](docs/guidebook/README.md) explains interface boundaries, and the
[function catalog](docs/function-catalog.md) maps capabilities to entry points
without treating planned GUI or MCP surfaces as already delivered.

### Optional 3D FEM: Palace + Gmsh

Palace 0.17.0 (Apache-2.0) and Gmsh 4.15.2 are optional external tools. They
are not bundled in the wheel, and their source is not merged into `src/`.
Windows users should use WSL Ubuntu for the pinned installer.

The storage model keeps auditable inputs separate from the large build tree:

- `.tools/external/sources/` — pinned, SHA-256-verified source archives.
- `.tools/palace/install.json` — Palace version, executable path, and hash.
- `$HOME/.cache/textlayout-palace/` — WSL-native Spack/build/install tree,
  overridable with `TEXTLAYOUT_PALACE_NATIVE_ROOT`.

```bash
uv sync --all-extras
uv run python scripts/external/install_palace.py
uv run python scripts/external/check_palace.py
uv run python scripts/external/run_palace_smoke.py
uv run textlayout simulate palace-resonator --out out/palace_resonator_v017
```

Make equivalents are `make setup-palace`, `make check-palace`,
`make smoke-palace`, and `make benchmark-palace`. Installation does not make a
result validated: only parsed Palace-owned output with the required
convergence gates can become evidence. Details:
[external_tools/palace/README.md](external_tools/palace/README.md),
[docs/install/palace.md](docs/install/palace.md),
[docs/troubleshooting/palace.md](docs/troubleshooting/palace.md), and
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Simulator Setup

Circuit-level superconducting simulators can be bootstrapped separately from
electromagnetic extraction:

```bash
make setup-simulators
make check-simulators
make demo-jpa
```

JoSIM is the first-priority circuit backend. PSCAN2 and WRspice are optional
and detected when present; absence does not block setup. These tools simulate
circuit behaviour from known L/C/JJ parameters. They are not EM field solvers
and cannot prove that drawn geometry meets a capacitance or impedance target.

## Integrations and plugins

Text-to-Layout is being built as an evidence-audited integration platform, not
as a monolith that vendors every scientific tool. The current checklist is
**59/100 complete**. A completed integration requires source, licence, and
version review; a typed adapter using the shared evidence contract; actual
tool execution; a source-backed comparison where applicable; and recorded
platform evidence.

Each completed or candidate tool has a manifest under
`docs/integrations/plugins/<id>-<name>.json`. Manifests describe how to probe,
install into an isolated environment when needed, verify hashes, and invoke
the tool only when a workflow requests it. `textlayout doctor --json` reports
probe state without treating a `FOUND` import or version check as simulation
evidence.

Labs and contributors can add tools through the
[plugin development guide](docs/guidebook/plugin-development.md). New device
generators can also register through the `textlayout.generators` entry-point
group, but a generator without a research model, verification, tests, and a
reproducible benchmark cannot become evidence-backed support.

## Legacy analytical benchmarks

These older packets are retained for regression and feasibility checks. They
are not the current showcase evidence.

Geometry Status | Simulation Status | Evidence Status | Fabrication Status

| # | Target | Prompt | Output | Geometry Status | Simulation Status | Evidence Status | Fabrication Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | [IDC capacitor](examples/benchmarks/01_idc_0p6pf/) | 0.6 pF IDC, 22 finger pairs | [![IDC](examples/benchmarks/01_idc_0p6pf/output.png)](examples/benchmarks/01_idc_0p6pf/output.svg) | **GEOMETRY PASS** | **SIMULATION INPUT PREPARED** (FasterCap/FastCap input exists; solver not executed) | **ANALYTICAL ONLY** (0.6983 pF estimate) | **NOT READY** |
| 2 | [50 ohm CPW](examples/benchmarks/02_cpw_50ohm/) | 50 ohm CPW on silicon | [![CPW](examples/benchmarks/02_cpw_50ohm/output.png)](examples/benchmarks/02_cpw_50ohm/output.svg) | **GEOMETRY PASS** | **SIMULATION INPUT PREPARED** | **ANALYTICAL ONLY** (50.04 ohm estimate) | **NOT READY** |
| 3 | [Spiral inductor](examples/benchmarks/03_spiral_inductor/) | Compact planar spiral | [![Spiral](examples/benchmarks/03_spiral_inductor/output.png)](examples/benchmarks/03_spiral_inductor/output.svg) | **GEOMETRY PASS** | **SIMULATION INPUT PREPARED** | **ANALYTICAL ONLY** | **NOT READY** |
| 4 | [Quarter-wave resonator](examples/benchmarks/04_quarter_wave_resonator/) | 6 GHz quarter-wave CPW resonator | [![Resonator](examples/benchmarks/04_quarter_wave_resonator/output.png)](examples/benchmarks/04_quarter_wave_resonator/output.svg) | **GEOMETRY PASS** | **SIMULATION INPUT PREPARED** | **ANALYTICAL ONLY** (4918.5 um initial length) | **NOT READY** |
| 5 | [SQUID loop](examples/benchmarks/05_squid_loop/) | Symmetric two-junction SQUID | [![SQUID](examples/benchmarks/05_squid_loop/output.png)](examples/benchmarks/05_squid_loop/output.svg) | **GEOMETRY PASS** | **NOT READY** | **ANALYTICAL ONLY** | **NOT READY** |
| 6 | [5 MHz LC resonator](examples/benchmarks/06_lc_5mhz_resonator/) | 5 MHz lumped LC target | **NOT GENERATED** | **NOT GENERATED** | **NOT APPLICABLE** | **INFEASIBLE** (required LC = 1.013×10⁻¹⁵ s²; 159 MHz minimum feasible in the stated bounds) | **NOT APPLICABLE** |

The infeasible LC case is deliberate: the system should refuse or bound a
physically unrealistic request instead of drawing a plausible-looking layout.

## Development

From a fresh checkout:

```bash
uv sync --frozen --python 3.12
uv run textlayout doctor
uv run python scripts/validate_readme_claims.py
uv run python scripts/check_project_claims.py
uv run python scripts/render_showcase_artifacts.py --check
uv run python scripts/generate_project_status.py --check
uv run ruff check .
uv run mypy
uv run pytest
uv build
```

Contribution rules, evidence requirements, and the small-PR policy are in
[CONTRIBUTING.md](CONTRIBUTING.md). Analytical references are collected in
[REFERENCES.md](REFERENCES.md); a citation supports a method, not a claim that
a generated geometry meets its target.

## Limitations and next work

- The generic technology is not a foundry PDK. A richer, still-illustrative PDK schema and example (`textlayout pdk list` / `textlayout pdk info`) is documented in [docs/pdk_abstraction.md](docs/pdk_abstraction.md) — real fabrication still requires a foundry-qualified PDK.
- Legacy `examples/benchmarks/` IDC capacitance is an analytical starting estimate; showcase examples 01 and 03 have the solver evidence stated above.
- The FasterCap model uses zero-thickness panels and an effective dielectric — a correlation model, not signoff; it requires mesh convergence and finite-thickness/full-wave cross-checks.
- Full-chip density, antenna, slot, enclosure, LVS, and process-specific DRC are outside the clean plugin package today.
- The next component should be promoted only after typed ports, extraction, literature comparison, and a reproducible benchmark are complete.
<!-- BEGIN GENERATED: verified-bullet -->

- **NUMERICALLY_CONVERGED currently exists for `01_idc_0p6pf`, `02_cpw_50ohm`, `03_idc_cpw_test_structure`.** Other scopes remain analytical, executed-without-convergence, invalid, prepared, or honestly skipped unless their canonical evidence says otherwise. No showcase carries full physics signoff.
<!-- END GENERATED: verified-bullet -->
- **Nothing in this repository is FABRICATION READY** — every layout requires process-specific DRC, EM cross-check, measurement planning, and expert review.

## License

MIT; see [LICENSE](LICENSE).
