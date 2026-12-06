# Function and MCP catalog

**Document class: MANUAL_DOCUMENTATION.** Source inventory recorded on
2026-09-15 from repository baseline `c0df0aaa99cb2de5c4baf6be181b4f313772979e`.
Inventory is not execution certification. See [maturity evidence](function_maturity_matrix.md),
[requirements](../REQUIREMENTS.md), [Design.md](../Design.md) and the
[guidebook](guidebook/README.md).

## Product capability map

| Capability | Existing product entry point | MCP / GUI delivery requirement |
| --- | --- | --- |
| Environment and solvers | `textlayout doctor --json`; `GET /health` | Keep environment health distinct from per-solver readiness. `integration_targets` lists requested candidate slots, not callable MCP tools or working solvers. |
| Prompt to design | `textlayout prompt`; `POST /layout/from-text` | Shared deterministic workflow behind future UI and modern MCP adapter. |
| Typed DSL generation | `textlayout generate`; `POST /layout/generate` | Same units, verification and artifacts across clients. |
| Research and assumptions | `POST /layout/research` | Display sources and model limits before executing a run. |
| Geometry verification | `textlayout verify`; `POST /layout/verify` | Display measured values, limits and evidence. |
| Preview and export | `POST /layout/preview`; `POST /layout/export` | Accessible geometry inspection and explicit output destination. |
| Simulation | `textlayout simulate`; `POST /layout/simulate` | Preserve preparation/execution/convergence distinctions. |
| Reports and benchmarks | `POST /layout/report`; `POST /layout/benchmark` | Show provenance, comparison criteria and artifact access. |
| Long jobs | `textlayout jobs start/status/cancel/collect/resume` | Reuse job IDs; web/MCP adapters and parity need validation. |
| EPR, yield, chip, measurement | Existing CLI command families | Present only supported operations with their actual scientific limits. |
| Typed electrical-goal design | `textlayout design`; `POST /layout/from-goal` | CLI/API locally verified on 2026-09-15; GUI and modern MCP adapters pending. |
| Update check | `textlayout update check`; desktop Help menu/banner | GitHub Releases only; prompt/link only, never silent download or install. Automatic desktop checks are opt-out and cached for 24 hours. |

The current product API and legacy MCP server are different adapters. This table
is a capability mapping, not a claim that every HTTP route has an identical MCP
method today. Modern MCP facade names/schemas must be specified and tested before
being advertised. Do not add implementation to the frozen legacy tree merely to
make feature counts match.

The 100-slot integration catalog is a roadmap and appears separately from
`external_solvers` in doctor JSON. Only eight slots map to a specific existing
import or executable probe; every catalog source/license remains unverified and
every slot has `execution_verified: false`. `NOT_PROBED` means there is no
target-specific check yet, not that the tool is missing. The existing legacy
MCP function list below is unchanged by this catalog.

## Typed electrical-goal function

`textlayout design REQUIREMENTS.json --out DIRECTORY --no-solver` and
`POST /layout/from-goal` use the shared deterministic graph. The API body is
`{"requirements": {...}, "execute_solver": false}`; `output_dir` is optional.
CLI/API default to attempting solver execution unless explicitly disabled.

| Input | Contract |
| --- | --- |
| `quantity` | Required: `capacitance_pf`, `inductance_nh`, `impedance_ohm`, or `quarter_wave_frequency_ghz`. |
| `value` | Required positive finite number in the units encoded by `quantity`. |
| `technology` | Default `generic_2metal`; must name an available technology. |
| `operating_frequency_ghz` | Optional positive context frequency; must equal a quarter-wave frequency target when both are supplied. It is not bandwidth qualification. |
| `min_width_um`, `min_gap_um` | Optional positive limits; cannot weaken the technology rules. |
| `max_bbox_width_um`, `max_bbox_height_um` | Optional positive footprint limits in micrometres. |
| `tolerance_percent` | Positive target-error limit; default 5%. |

Unknown fields and invalid numbers are rejected. Unreachable bounded searches
fail with a feasibility record. The operation writes geometry, research,
verification and review files to the output directory; optional extraction
requires an installed solver. `requirements_verification.json`,
`verification.json`, `design_review.json` and `report.md` share the final target
verdict. Read `target_basis` and simulation status before interpreting a pass.
CLI exit 1 indicates a rejected/failed design; `--require-simulation` returns
2 when a passing design lacks the required physics evidence. See the
[verified command and AI example](guidebook/README.md#design-from-an-electrical-goal).
No MCP method for this modern function is advertised until its adapter exists.

## Current MCP source inventory

The `text-to-gds` entry point resolves through `src/text_to_gds/server.py` to
`src/textlayout/_legacy/server.py`. Static inspection found **95 decorated MCP
tool functions**. They are compatibility inventory; registration at runtime,
dependency availability, numerical correctness and host behavior were not tested
by this inventory. Descriptions below are source docstrings, not verified claims.
In particular, historical claims such as “analog”, “validated”, or function
counts inside docstrings do not establish supported commercial parity or maturity.

For the installed release, the authoritative invocation contract is MCP
`tools/list` after initialization; use `tools/call` for an operation. Python
signatures below aid navigation but do not replace the runtime JSON Schema.
Optional backends may fail or be unavailable. Broad dispatcher tools may write
files or run solvers; discovery alone must not execute them.

| Tool | Python inputs (defaults included) | Python return annotation | Source description (unverified) |
| --- | --- | --- | --- |
| [`compile_layout`](../src/textlayout/_legacy/server.py#L226) | `pcell: str='manhattan_josephson_junction', parameters: dict[str, Any] \| None=None, output_name: str='layout.gds', layout_quality_mode: str=DEFAULT_LAYOUT_QUALITY_MODE, design_intent_path: str \| None=None` | `dict[str, Any]` | Compile a registered superconducting PCell into GDS and a semantic sidecar. |
| [`list_professional_backends`](../src/textlayout/_legacy/server.py#L294) | `(none)` | `list[dict[str, object]]` | List professional EDA/simulation backends and their local availability. |
| [`run_backend_operation`](../src/textlayout/_legacy/server.py#L300) | `backend_name: str, operation: str, request: dict[str, Any] \| None=None, output_name: str='backend_run'` | `dict[str, Any]` | Run a universal backend operation: generate, simulate, or extract. |
| [`run_drc`](../src/textlayout/_legacy/server.py#L319) | `gds_path: str, ruleset: str='builtin_min_bbox_width', min_width_um: float=0.1` | `dict[str, Any]` | Run a local KLayout-backed min-width pass and emit a JSON DRC report. |
| [`run_process_drc`](../src/textlayout/_legacy/server.py#L364) | `gds_path: str, deck_path: str='drc/superconducting_min_width.drc', output_name: str \| None=None, klayout_executable: str='klayout'` | `dict[str, Any]` | Run an external headless KLayout DRC deck and normalize its report. |
| [`list_pcells`](../src/textlayout/_legacy/server.py#L437) | `(none)` | `dict[str, Any]` | List registered PCells and the active process-stack defaults. |
| [`extract_layout`](../src/textlayout/_legacy/server.py#L452) | `sidecar_path: str, include_gds_shapes: bool=True, jc_ua_per_um2: float \| None=None, specific_capacitance_ff_per_um2: float \| None=None` | `dict[str, Any]` | Summarize performance-relevant parameters from a sidecar and optional GDS scan. |
| [`extract_physics_graph_artifact`](../src/textlayout/_legacy/server.py#L517) | `sidecar_path: str, output_name: str \| None=None, jc_ua_per_um2: float \| None=None, specific_capacitance_ff_per_um2: float \| None=None` | `dict[str, Any]` | Extract the physics_graph.json compiler IR from a layout sidecar. |
| [`generate_solver_inputs_from_physics_graph`](../src/textlayout/_legacy/server.py#L538) | `physics_graph_path: str, output_name: str='solver_inputs'` | `dict[str, Any]` | Generate openEMS, Elmer, and Palace input files from physics_graph.json. |
| [`generate_josephsoncircuits_model_from_physics_graph`](../src/textlayout/_legacy/server.py#L549) | `physics_graph_path: str, output_name: str='josephsoncircuits_model.json'` | `dict[str, Any]` | Generate a JosephsonCircuits-ready model list from physics_graph.json. |
| [`run_inverse_design_jpa`](../src/textlayout/_legacy/server.py#L564) | `prompt: str, output_name: str='inverse_jpa', iterations: int=5, algorithm: str='cma-es'` | `dict[str, Any]` | Run gradient-free inverse design where every candidate regenerates GDS. |
| [`compare_measurement_engine`](../src/textlayout/_legacy/server.py#L576) | `measurement_path: str, simulation_path: str \| None=None, output_name: str='measurement_comparison.json', fit_kind: str='auto'` | `dict[str, Any]` | Fit measurement data and compare it with a simulation result artifact. |
| [`run_axion_search_jpa_final_test`](../src/textlayout/_legacy/server.py#L596) | `output_name: str='axion_jpa'` | `dict[str, Any]` | Run the final flux-tunable JPA compiler test from the user request. |
| [`run_magic_extract`](../src/textlayout/_legacy/server.py#L603) | `gds_path: str, output_name: str \| None=None, top_cell: str \| None=None, tech_file: str \| None=None, magic_executable: str='magic'` | `dict[str, Any]` | Run Magic VLSI GDS import/extraction/SPICE export when Magic is available. |
| [`list_simulators`](../src/textlayout/_legacy/server.py#L646) | `(none)` | `dict[str, Any]` | List local external simulator adapters and installation hints. |
| [`list_research_integrations`](../src/textlayout/_legacy/server.py#L655) | `(none)` | `dict[str, Any]` | List optional upstream research integrations and their local availability. |
| [`list_fabrication_processes`](../src/textlayout/_legacy/server.py#L664) | `(none)` | `dict[str, Any]` | List local measured fabrication-process records. |
| [`list_process_design_kits`](../src/textlayout/_legacy/server.py#L674) | `(none)` | `dict[str, Any]` | List validated, versioned superconducting PDKs available to local workflows. |
| [`inspect_process_design_kit`](../src/textlayout/_legacy/server.py#L684) | `process_id: str, version: str \| None=None, material: str \| None=None, frequency_ghz: float=6.0` | `dict[str, Any]` | Resolve a PDK version and optionally calculate one material's surface impedance. |
| [`list_improvement_functions`](../src/textlayout/_legacy/server.py#L706) | `(none)` | `dict[str, Any]` | List and validate all 157 improvement-list implementations. |
| [`run_improvement_function`](../src/textlayout/_legacy/server.py#L714) | `feature_id: int, arguments: dict[str, Any] \| None=None` | `Any` | Execute one registered improvement function with JSON-compatible arguments. |
| [`list_next_improvement_functions`](../src/textlayout/_legacy/server.py#L722) | `(none)` | `dict[str, Any]` | List and import-validate all 146 functions in the Next Improvement List. |
| [`run_next_improvement_function`](../src/textlayout/_legacy/server.py#L730) | `feature_id: int, arguments: dict[str, Any] \| None=None` | `Any` | Execute one next-list function with JSON-compatible arguments. |
| [`list_third_wave_improvement_functions`](../src/textlayout/_legacy/server.py#L738) | `(none)` | `dict[str, Any]` | List and import-validate all 37 third-wave autonomous-scientist functions. |
| [`run_third_wave_improvement_function`](../src/textlayout/_legacy/server.py#L746) | `feature_id: int, arguments: dict[str, Any] \| None=None` | `Any` | Execute one third-wave function with JSON-compatible arguments. |
| [`extract_equivalent_circuit`](../src/textlayout/_legacy/server.py#L754) | `sidecar_path: str, output_name: str \| None=None` | `dict[str, Any]` | Extract a circuit from GDS polygons or a sidecar, then generate SPICE and Julia. |
| [`run_lvs`](../src/textlayout/_legacy/server.py#L782) | `extracted_circuit_path: str, schematic_path: str` | `dict[str, Any]` | Run superconducting LVS against a JSON or SPICE schematic. |
| [`generate_wafer_level_mask`](../src/textlayout/_legacy/server.py#L794) | `chip_gds: str, output_name: str='wafer.gds', wafer_diameter_mm: float=50.8, chip_width_mm: float=5.0, chip_height_mm: float=5.0, dicing_lane_um: float=100.0, edge_exclusion_mm: float=2.0` | `dict[str, Any]` | Generate a wafer GDS containing chip placements, dicing lanes, and alignment marks. |
| [`plan_process_aware_jpa`](../src/textlayout/_legacy/server.py#L816) | `prompt: str, nominal_junction_area_um2: float=0.0484` | `dict[str, Any]` | Correct a JPA design using a named process record and report expected Ic yield. |
| [`run_uncertainty_analysis`](../src/textlayout/_legacy/server.py#L829) | `process_name: str='NCU 2025 AlOx process', output_name: str='jpa-process-yield', samples: int=5000, seed: int=42, junction_area_um2: float=0.0484, target_frequency_ghz: float=6.0, target_gain_db: float=20.0` | `dict[str, Any]` | Run process/lithography/capacitance Monte Carlo and write a yield report. |
| [`analyze_cryostat_input_chain`](../src/textlayout/_legacy/server.py#L855) | `chain_path: str \| None=None, source_temperature_k: float=300.0` | `dict[str, Any]` | Calculate cryogenic chain Friis noise, pump power, and JPA headroom. |
| [`plan_ljpa`](../src/textlayout/_legacy/server.py#L865) | `prompt: str` | `dict[str, Any]` | Convert an LJPA prompt into clarification questions and a local design workflow. |
| [`export_3d_preview`](../src/textlayout/_legacy/server.py#L887) | `gds_path: str, output_name: str \| None=None` | `dict[str, Any]` | Export a local 2.5D HTML/JSON process-stack preview from GDS layer boxes. |
| [`export_cad_artifacts`](../src/textlayout/_legacy/server.py#L897) | `gds_path: str, output_name: str \| None=None` | `dict[str, Any]` | Export SVG/DXF/STL/GLB CAD-style inspection artifacts from a GDS layout. |
| [`export_scientific_plot`](../src/textlayout/_legacy/server.py#L912) | `simulation_path: str, output_name: str \| None=None, title: str \| None=None` | `dict[str, Any]` | Export publication-style PNG/SVG/CSV/JSON plot artifacts from simulation JSON. |
| [`export_rf_network`](../src/textlayout/_legacy/server.py#L931) | `simulation_path: str, output_name: str \| None=None, reference_ohm: float=50.0` | `dict[str, Any]` | Export simulation data as Touchstone S2P, RF plot, CSV, and JSON report. |
| [`export_mesh`](../src/textlayout/_legacy/server.py#L951) | `gds_path: str, sidecar_path: str \| None=None, process_path: str \| None=None, output_name: str \| None=None, mesh_size_um: float \| None=None` | `dict[str, Any]` | Mesh the GDS-on-process-stack geometry with gmsh into a 3D .msh for Palace/Elmer. |
| [`export_palace_project`](../src/textlayout/_legacy/server.py#L992) | `gds_path: str, sidecar_path: str \| None=None, process_path: str \| None=None, output_name: str \| None=None, problem_type: str='Eigenmode', target_frequency_ghz: float=6.0, num_modes: int=4, run: bool=False` | `dict[str, Any]` | Generate a Palace eigenmode/driven project (config + gmsh mesh); the HFSS-eigenmode analog. |
| [`export_elmer_project`](../src/textlayout/_legacy/server.py#L1022) | `gds_path: str, sidecar_path: str \| None=None, process_path: str \| None=None, output_name: str \| None=None, run: bool=False` | `dict[str, Any]` | Generate an Elmer electrostatic capacitance project (mesh + .sif); the Q3D analog. |
| [`export_fasthenry`](../src/textlayout/_legacy/server.py#L1046) | `gds_path: str, sidecar_path: str \| None=None, process_path: str \| None=None, output_name: str \| None=None, run: bool=True` | `dict[str, Any]` | Generate (and run when installed) a FastHenry conductor-inductance extraction deck. |
| [`export_fastcap`](../src/textlayout/_legacy/server.py#L1068) | `gds_path: str, sidecar_path: str \| None=None, process_path: str \| None=None, output_name: str \| None=None, run: bool=True` | `dict[str, Any]` | Generate (and run when installed) a FastCap capacitance-matrix extraction deck. |
| [`list_em_solvers`](../src/textlayout/_legacy/server.py#L1090) | `(none)` | `dict[str, Any]` | List EM backends (openEMS, HFSS, Sonnet, Palace, Elmer) with method, license, availability. |
| [`recommend_em_solver`](../src/textlayout/_legacy/server.py#L1096) | `sidecar_path: str \| None=None, device_type: str \| None=None` | `dict[str, Any]` | Route a device to the best EM backend, open-first (commercial = validation-only). |
| [`route_open_solver`](../src/textlayout/_legacy/server.py#L1111) | `device: str, target_accuracy: str='iteration', validation: bool=False` | `dict[str, Any]` | Plan the open-source solver backends for a device (CPW/JPA/qubit/...). |
| [`cross_validate_solvers`](../src/textlayout/_legacy/server.py#L1125) | `sources: list[dict[str, Any]], quantity: str='value', tolerance_pct: float=5.0` | `dict[str, Any]` | Cross-check one quantity across >=2 solver/theory sources and score confidence. |
| [`export_open_eigenmode`](../src/textlayout/_legacy/server.py#L1140) | `gds_path: str, output_name: str \| None=None, sidecar_path: str \| None=None, process_path: str \| None=None, target_frequency_ghz: float=6.0, run: bool=False` | `dict[str, Any]` | Open HFSS-eigenmode analog (gmsh -> Palace) in the HFSS schema (f0/Q/participation). |
| [`extract_open_q3d`](../src/textlayout/_legacy/server.py#L1162) | `gds_path: str, output_name: str \| None=None, sidecar_path: str \| None=None, process_path: str \| None=None, run: bool=False` | `dict[str, Any]` | Open Q3D analog: C matrix (Elmer/FastCap) + L (FastHenry) + coupling. |
| [`tune_idc_capacitance`](../src/textlayout/_legacy/server.py#L1182) | `target_pf: float, epsilon_r: float=11.45, min_feature_um: float=0.2, tolerance_pct: float=1.0` | `dict[str, Any]` | Auto-tune interdigital-capacitor finger geometry to hit a target capacitance. |
| [`export_superconducting_material`](../src/textlayout/_legacy/server.py#L1198) | `material: str='Nb', thickness_nm: float=100.0, tc_k: float \| None=None, lambda_l_nm: float \| None=None, rn_sheet_ohm: float \| None=None, trace_width_um: float \| None=None, trace_length_um: float \| None=None, geometric_inductance_ph: float \| None=None, output_name: str \| None=None` | `dict[str, Any]` | Model a superconducting film: sheet kinetic inductance, total Lk, participation. |
| [`export_package_model`](../src/textlayout/_legacy/server.py#L1231) | `operating_frequency_ghz: float=6.0, bondwire_length_um: float=800.0, bondwire_diameter_um: float=25.0, bondwire_count: int=1, bondwire_pitch_um: float \| None=None, package_width_mm: float=6.0, package_length_mm: float=6.0, package_height_mm: float=3.0, package_epsilon_r: float=1.0, coupling_capacitance_ff: float \| None=None, output_name: str \| None=None` | `dict[str, Any]` | Estimate chip/wirebond/package parasitics: bondwire L, package modes, warnings. |
| [`fit_measurement`](../src/textlayout/_legacy/server.py#L1263) | `data_path: str, fit_kind: str='auto', output_name: str \| None=None, device_id: str \| None=None, process_id: str \| None=None, target_frequency_ghz: float \| None=None, database_name: str='experiments.sqlite'` | `dict[str, Any]` | Fit a resonator/JPA-gain/pump/noise trace (CSV or JSON) into device metrics. |
| [`export_openems_project`](../src/textlayout/_legacy/server.py#L1303) | `sidecar_path: str, output_name: str \| None=None, target_frequency_ghz: float \| None=None, run: bool=True` | `dict[str, Any]` | Generate and (when openEMS is installed and run=True) execute a real CPW EM extraction. |
| [`export_hfss_project`](../src/textlayout/_legacy/server.py#L1325) | `gds_path: str, sidecar_path: str \| None=None, process_path: str \| None=None, output_name: str \| None=None, setup_frequency_ghz: float=6.0` | `dict[str, Any]` | Write a process-mapped PyAEDT HFSS driven/eigenmode project script. |
| [`export_pyaedt_project`](../src/textlayout/_legacy/server.py#L1349) | `gds_path: str, sidecar_path: str \| None=None, process_path: str \| None=None, output_name: str \| None=None, setup_frequency_ghz: float=6.0, sweep_start_ghz: float=1.0, sweep_stop_ghz: float=12.0, sweep_points: int=221, run: bool=False, solve: bool=False` | `dict[str, Any]` | Build HFSS driven/eigenmode and Q3D PyAEDT scripts, optionally running AEDT. |
| [`export_q3d_extract`](../src/textlayout/_legacy/server.py#L1391) | `gds_path: str, sidecar_path: str \| None=None, process_path: str \| None=None, output_name: str \| None=None, setup_frequency_ghz: float=6.0, run: bool=False, solve: bool=False` | `dict[str, Any]` | Generate or run Q3D capacitance-matrix extraction from GDS and process data. |
| [`recommend_pyaedt_design_correction`](../src/textlayout/_legacy/server.py#L1431) | `target_frequency_ghz: float, extracted_frequency_ghz: float, extracted_impedance_ohm: float \| None=None, target_impedance_ohm: float=50.0` | `dict[str, Any]` | Convert HFSS/Q3D errors into first-order geometry seeds for Optuna. |
| [`run_pyaedt_design_iteration`](../src/textlayout/_legacy/server.py#L1447) | `sidecar_path: str, target_frequency_ghz: float, extracted_frequency_ghz: float, extracted_impedance_ohm: float \| None=None, target_impedance_ohm: float=50.0, output_name: str \| None=None` | `dict[str, Any]` | Apply one HFSS-derived correction to supported CPW/LJPA geometry and write new GDS. |
| [`run_pyaedt_benchmarks`](../src/textlayout/_legacy/server.py#L1516) | `results_root: str \| None=None, output_name: str='pyaedt-benchmark-suite'` | `dict[str, Any]` | Compare licensed HFSS/Q3D result JSON against solver qualification targets. |
| [`export_sonnet_project`](../src/textlayout/_legacy/server.py#L1531) | `gds_path: str, output_name: str \| None=None` | `dict[str, Any]` | Write a SonnetLab script and expected Sonnet project path from GDS. |
| [`export_measurement_plan`](../src/textlayout/_legacy/server.py#L1547) | `sidecar_path: str, simulation_path: str \| None=None, output_name: str \| None=None` | `dict[str, Any]` | Write a QCoDeS-style measurement plan and script without touching instruments. |
| [`export_measurement_recipe`](../src/textlayout/_legacy/server.py#L1571) | `recipe: str='gain_map', output_name: str \| None=None` | `dict[str, Any]` | Write an executable dry-run/QCoDeS-oriented JPA measurement recipe. |
| [`export_epr_analysis`](../src/textlayout/_legacy/server.py#L1587) | `sidecar_path: str, field_energy_path: str \| None=None, hfss_project_path: str \| None=None, output_name: str \| None=None` | `dict[str, Any]` | Write pyEPR HFSS analysis and optionally evaluate exported field energies. |
| [`export_hamiltonian_model`](../src/textlayout/_legacy/server.py#L1609) | `sidecar_path: str, output_name: str \| None=None, jc_ua_per_um2: float=1.0, capacitance_ff: float \| None=None, flux_bias_phi0: float=0.0, squid_asymmetry: float=0.0` | `dict[str, Any]` | Write a scqubits-ready Hamiltonian starter model from sidecar JJ/SQUID values. |
| [`export_quantum_metal_bridge`](../src/textlayout/_legacy/server.py#L1634) | `sidecar_path: str, output_name: str \| None=None` | `dict[str, Any]` | Write Quantum Metal/Qiskit Metal bridge metadata for component architecture mapping. |
| [`export_scientific_report`](../src/textlayout/_legacy/server.py#L1651) | `sidecar_path: str, gds_layout_png: str \| None=None, output_name: str \| None=None, jc_ua_per_um2: float=1.0, target_frequency_ghz: float \| None=None, target_bandwidth_mhz: float \| None=None, flux_bias_phi0: float=0.0, squid_asymmetry: float=0.05` | `dict[str, Any]` | Assemble the full ten-figure JPA scientific report (composite PNG/SVG + JSON manifest). |
| [`golden_compare`](../src/textlayout/_legacy/server.py#L1683) | `device: dict[str, Any] \| str, reference: dict[str, Any] \| str \| None=None` | `dict[str, Any]` | Compare generated/extracted device metadata against cited golden references. |
| [`run_analytical_verification`](../src/textlayout/_legacy/server.py#L1699) | `output_name: str='jpa-theory-verification', center_frequency_ghz: float=6.0, kappa_mhz: float=120.0, pump_coupling_mhz: float=55.0, simulation_path: str \| None=None, measurement_path: str \| None=None` | `dict[str, Any]` | Compare analytical Kerr-JPA metrics with optional simulation and measurement JSON. |
| [`record_experiment_feedback`](../src/textlayout/_legacy/server.py#L1727) | `device_id: str, design_path: str, measurement_path: str, process_id: str \| None=None, database_name: str='experiments.sqlite'` | `dict[str, Any]` | Record measured results and return correction factors for the next design. |
| [`export_jpa_analysis`](../src/textlayout/_legacy/server.py#L1747) | `sidecar_path: str, output_name: str \| None=None, jc_ua_per_um2: float=1.0, target_frequency_ghz: float \| None=None, target_bandwidth_mhz: float \| None=None, n_pump_points: int=16` | `dict[str, Any]` | Run a real JosephsonCircuits.jl pump sweep for gain/P1dB/noise/squeezing/stability. |
| [`run_traveling_wave_paper_benchmark`](../src/textlayout/_legacy/server.py#L1773) | `output_name: str='traveling-wave-paper-parity'` | `dict[str, Any]` | Reproduce the two bundled papers' linear bands and reduced traveling-wave gain. |
| [`run_gaydamachenko_jtwpa_benchmark`](../src/textlayout/_legacy/server.py#L1786) | `output_name: str='gaydamachenko-3wm-jtwpa', pump_frequency_ghz: float=12.92` | `dict[str, Any]` | Reproduce the arXiv:2209.11052v2 loaded 3WM-JTWPA reference design. |
| [`run_paper_benchmarks`](../src/textlayout/_legacy/server.py#L1802) | `output_name: str='paper-benchmark-suite'` | `dict[str, Any]` | Run every supported paper reproduction and explicitly skip missing backends. |
| [`run_research_optimization`](../src/textlayout/_legacy/server.py#L1814) | `sidecar_path: str, output_name: str \| None=None, n_trials: int=16, target_frequency_ghz: float=5.0, target_gain_db: float=20.0, target_bandwidth_mhz: float=500.0, min_p1db_dbm: float=-100.0, force_fallback: bool=False` | `dict[str, Any]` | Run Optuna if installed, else deterministic constrained surrogate optimization. |
| [`run_validation_checklist`](../src/textlayout/_legacy/server.py#L1863) | `gds_path: str \| None=None, sidecar_path: str \| None=None, drc_path: str \| None=None, extraction_path: str \| None=None, simulation_path: str \| None=None, cad_path: str \| None=None, em_path: str \| None=None, measurement_path: str \| None=None, output_name: str='validation.json'` | `dict[str, Any]` | Write an academic/industrial validation checklist plus a TRL readiness score. |
| [`run_parameter_sweep`](../src/textlayout/_legacy/server.py#L2043) | `sidecar_path: str, sweep_parameter: str='jc_ua_per_um2', start: float=0.5, stop: float=5.0, points: int=9, output_name: str \| None=None, jc_ua_per_um2: float=1.0, shunt_capacitance_ff: float=0.0, target_frequency_ghz: float \| None=None, target_gain_db: float=20.0, target_bandwidth_mhz: float \| None=None, pump_current_fraction: float=0.017, coupling_capacitance_ff: float \| None=None, resonator_capacitance_ff: float \| None=None, flux_bias_phi0: float=0.0, squid_asymmetry: float=0.0, flux_sweep_span_phi0: float=1.0, flux_sweep_points: int=101, flux_period_current_ma: float \| None=None, flux_mutual_inductance_ph: float \| None=None` | `dict[str, Any]` | Run a local layout-derived parameter sweep and write JSON/CSV/PNG/SVG artifacts. |
| [`run_design_workflow`](../src/textlayout/_legacy/server.py#L2116) | `prompt: str, output_name: str='ljpa_seed.gds', parameters: dict[str, Any] \| None=None, jc_ua_per_um2: float \| None=2.0, simulator: str='analytical_jj', analysis_mode: str='auto', pump_current_fraction: float=0.017, coupling_capacitance_ff: float \| None=None, resonator_capacitance_ff: float \| None=None, flux_bias_phi0: float=0.0, squid_asymmetry: float=0.0, flux_sweep_span_phi0: float=1.0, flux_sweep_points: int=101, flux_period_current_ma: float \| None=None, flux_mutual_inductance_ph: float \| None=None, substrate: str \| None=None, epsilon_r: float \| None=None, substrate_thickness_um: float \| None=None, ground_width_um: float \| None=None, package_clearance_um: float \| None=None, pump_frequency_ghz: float \| None=None, pump_power_dbm: float \| None=None, pump_mode: str \| None=None, impedance_tolerance_ohm: float=2.5, literature_comparison: dict[str, Any] \| None=None` | `dict[str, Any]` | Run a local prompt-to-layout workflow and write a browser workbench. |
| [`run_optimized_design_workflow`](../src/textlayout/_legacy/server.py#L2370) | `prompt: str, output_name: str='ljpa_optimized.gds', parameters: dict[str, Any] \| None=None, jc_ua_per_um2: float=2.0, max_iterations: int=4, simulator: str='analytical_jj', analysis_mode: str='auto', pump_current_fraction: float=0.017, coupling_capacitance_ff: float \| None=None, resonator_capacitance_ff: float \| None=None, flux_bias_phi0: float=0.0, squid_asymmetry: float=0.0, flux_sweep_span_phi0: float=1.0, flux_sweep_points: int=101, flux_period_current_ma: float \| None=None, flux_mutual_inductance_ph: float \| None=None, substrate: str \| None=None, epsilon_r: float \| None=None, substrate_thickness_um: float \| None=None, ground_width_um: float \| None=None, package_clearance_um: float \| None=None, pump_frequency_ghz: float \| None=None, pump_power_dbm: float \| None=None, pump_mode: str \| None=None, impedance_tolerance_ohm: float=8.0` | `dict[str, Any]` | Optimize first-pass LJPA geometry with a local surrogate, then run workflow. |
| [`run_simulation`](../src/textlayout/_legacy/server.py#L2466) | `sidecar_path: str, simulator: str='analytical_jj', jc_ua_per_um2: float=1.0, shunt_capacitance_ff: float=0.0, analysis_mode: str='auto', pump_current_fraction: float=0.017, coupling_capacitance_ff: float \| None=None, resonator_capacitance_ff: float \| None=None, adapter_executable: str \| None=None, target_frequency_ghz: float \| None=None, target_gain_db: float=20.0, target_bandwidth_mhz: float \| None=None, flux_bias_phi0: float=0.0, squid_asymmetry: float=0.0, flux_sweep_span_phi0: float=1.0, flux_sweep_points: int=101, flux_period_current_ma: float \| None=None, flux_mutual_inductance_ph: float \| None=None` | `dict[str, Any]` | Run ideal JJ simulation and optional local external simulator adapters. |
| [`record_quantum_device`](../src/textlayout/_legacy/server.py#L2626) | `device_id: str, gds_path: str='', status: str='draft', device_type: str='', process_id: str='', jc_ua_per_um2: float=0.0, paper_doi: str='', tags: list[str] \| None=None, geometry_json: str='{}', sidecar_json: str='{}'` | `dict[str, Any]` | Record a quantum device in the device database. |
| [`query_quantum_devices`](../src/textlayout/_legacy/server.py#L2695) | `device_type: str='', status: str='', process_id: str='', limit: int=50` | `dict[str, Any]` | Query the quantum device database with optional filters. |
| [`export_device_training_data`](../src/textlayout/_legacy/server.py#L2736) | `(none)` | `dict[str, Any]` | Export device database as (geometry, performance) training pairs. |
| [`check_physics_constraints`](../src/textlayout/_legacy/server.py#L2758) | `specs_json: str, device_id: str=''` | `dict[str, Any]` | Run physics constraint checks against a specification dict. |
| [`check_design_feasibility`](../src/textlayout/_legacy/server.py#L2777) | `device: str, targets_json: str, device_id: str=''` | `dict[str, Any]` | Pre-layout 'can this exist?' gate: ACCEPT/REJECT a spec before generating GDS. |
| [`list_physics_templates`](../src/textlayout/_legacy/server.py#L2793) | `(none)` | `dict[str, Any]` | List device physics templates (CPW, Resonator, JPA, JTWPA, SFQ, Transmon). |
| [`validate_device_template`](../src/textlayout/_legacy/server.py#L2799) | `sidecar_path: str, device: str` | `dict[str, Any]` | Check a layout sidecar against a device template's must-have feature list. |
| [`validate_layout_geometry`](../src/textlayout/_legacy/server.py#L2806) | `gds_path: str, sidecar_path: str \| None=None` | `dict[str, Any]` | Polygon-level GDS geometry validation. |
| [`review_layout`](../src/textlayout/_legacy/server.py#L2824) | `sidecar_path: str, simulation_path: str \| None=None, drc_path: str \| None=None, device: str \| None=None` | `dict[str, Any]` | Run the rule-based review committee on a layout's evidence. |
| [`evaluate_signoff_level`](../src/textlayout/_legacy/server.py#L2855) | `evidence_json: str` | `dict[str, Any]` | Evaluate Text-to-GDS signoff Level 0-6 from explicit evidence JSON. |
| [`understand_layout`](../src/textlayout/_legacy/server.py#L2862) | `gds_path: str, sidecar_path: str \| None=None` | `dict[str, Any]` | Parse a GDS into circuit elements and classify the device drawn. |
| [`run_open_benchmarks`](../src/textlayout/_legacy/server.py#L2872) | `(none)` | `dict[str, Any]` | Run the open functional benchmark suite (CPW Z0/f0, IDC 0.6 pF, JPA gain). |
| [`run_ai_scientist`](../src/textlayout/_legacy/server.py#L2878) | `prompt: str, device: str='JPA', targets_json: str \| None=None, output_name: str='ai_scientist.gds', jc_ua_per_um2: float=2.0` | `dict[str, Any]` | End-to-end open-source pipeline: feasibility -> generate -> review -> readiness. |
| [`predict_device_performance`](../src/textlayout/_legacy/server.py#L2952) | `source_path: str, device_id: str=''` | `dict[str, Any]` | Predict EM performance from GDS or sidecar using the layout transformer. |
| [`score_layout_quality`](../src/textlayout/_legacy/server.py#L2975) | `sidecar_json: str='{}', drc_json: str='{}', target_specs_json: str='{}'` | `dict[str, Any]` | Score a quantum device layout on fabrication, design, and performance. |
| [`tokenize_layout`](../src/textlayout/_legacy/server.py#L3000) | `source_path: str, max_tokens: int=2048` | `dict[str, Any]` | Tokenize a GDS or sidecar into ML-ready token sequences. |
| [`list_quantum_devices`](../src/textlayout/_legacy/server.py#L3028) | `(none)` | `dict[str, Any]` | List all devices in the quantum device database with summary stats. |

## Catalog requirements for each release

For every user-facing function, record a stable capability ID and display name,
purpose, current status/maturity and evidence, CLI syntax, HTTP method/path and
actual MCP tool name. Include input JSON Schema, units, constraints/defaults,
output schema/artifacts, required solver/version, execution location, side
effects, expected errors, runnable CLI/MCP examples and an AI prompt. Mark absent
adapters explicitly pending. Runtime availability and scientific maturity are
separate fields; neither may be inferred from the existence of a function.

Build the searchable Functions UI and published reference from the same
versioned registry. Add `tools/list` and OpenAPI comparison checks to prevent
catalog drift when adapters change. Keep legacy names documented until their
migration and compatibility policy are implemented. Generated plugin bundles
must be refreshed through `scripts/bundle_plugin.py`, not hand-edited.

Before publishing a release, verify all advertised names against live discovery,
validate example arguments against returned schemas, execute bounded discovery
and geometry examples on both Codex and Claude Code, and retain explicit
missing-solver and invalid-input results. Large dispatcher registries need their
own expanded inventory before being advertised as individually tested functions.


### Shared solver timeout artifacts

`textlayout.solvers.base.run_subprocess` retains partial stdout/stderr on
timeout and re-raises `TimeoutExpired`. JosephsonCircuits failed results expose
`solver_stdout` and `solver_stderr` artifact paths; no successful return code
or numerical validation is inferred. This is an internal Python contract, not
a new CLI or MCP function. See [recovery instructions](guidebook/README.md#recover-evidence-after-a-solver-timeout).

## v0.3.1 public-reference CLI addition

`textlayout verify --reference --out out/reference` downloads hash-pinned
public source assets into a local cache and executes mask roundtrips.
Optional `--cache PATH` selects the cache; `--offline` requires cached assets.
Outputs are results.json and retained per-variant geometry evidence. Exit zero
means the mask check passed, not electrical or fabrication validation.
See [the verified workflow](guidebook/public-reference.md). This command does
not introduce a callable MCP method. AI prompt example: “Run the public mask
reference check and explain which electrical comparisons remain missing.”

### CPW research model provenance

Generated research reports keep `estimated_z0_ohm` and proposed gap/length
labelled as the built-in Simons/Hilberg model. Optional `scikit_rf_z0_ohm`
is a separate analytical comparison with explicit 500 um substrate and 1 GHz
defaults. These are not interchangeable solver results or an accuracy claim.

### Browser design preview

`web/app.html` provides local-in-tab draft editing, original-input restoration,
geometry/table selection, fit/zoom, evidence drill-down and retained artifact
links. Inputs are the hashed CPW benchmark snapshot; outputs are presentation
only, with no file writes or solver calls. No MCP method or native command is
created. Use the existing `textlayout generate` command for real generation;
see [preview guide](guidebook/web-preview.md).

Browser 3D geometry: expand **3D geometry · Three.js**. Inputs are the same
retained polygon coordinates; output is a WebGL view, with no solver or filesystem
side effects. Orbit, top/reset, zoom and linked selection are presentation actions,
not new MCP functions. WebGL2 is required; missing thickness is not reconstructed.


## KQCircuits straight-CPW geometry

- CLI: `textlayout kqcircuits-cpw REQUEST.json --python EXTERNAL_PYTHON --out FRESH_DIR`.
- Python: `StraightCPWRequest` / `generate_straight_cpw` in `textlayout.external.kqcircuits_bridge`.
- Required inputs: length_um, width_um, gap_um; finite positive numeric micrometres.
  Length <= 100000, width/gap <= 10000; length/gap on 0.001 um grid, width on 0.002 um.
- Prerequisites: separate Python with KQCircuits 4.9.11, KLayout 0.30.12, gdstk 0.9.61.
- Effects: starts an external geometry process, writes fresh request/GDS/report/logs/manifest;
  120-second API timeout by default, no implicit installation or overwrite.
- Outputs: typed execution_completed, geometry_verified, return_code, failure_reason,
  output_dir and optional verified report. Geometry verification is not EM validation.
- Scope: straight gap masks only; no new MCP/HTTP method. Platform acceptance is
  recorded in [entry 001](integrations/kqcircuits.md).
- Example request: `{"length_um":1000.0,"width_um":10.0,"gap_um":6.0}`.
- Commands, recovery and AI prompt: [KQCircuits guide](integrations/kqcircuits.md).

### Quantum Metal transmon mask benchmark gate (entry 002, experimental)

`uv run --no-sync python scripts/check_quantum_metal_transmon_gds.py INPUT.gds --out NEW.json`
accepts the fixed 2 mm chip/455 × 90 um pad/30 um gap/650 um pocket fixture.
KLayout readback requires one top cell, 1 nm grid, explicit layers and exact
zero mask XOR. Writes a new report; never overwrites an existing report.
Exit 0 verifies only this mask; junction and electrical checks remain unverified.
No public product API/MCP method is introduced. See the
[reference, recovery steps and AI prompt](integrations/quantum-metal.md).

### Quantum Metal positive-mask CLI and typed API

`textlayout quantum-metal-mask REQUEST.json --python EXTERNAL_PYTHON --out NEW_DIR`
uses `TransmonMaskRequest` / `generate_transmon_mask`. Seven explicit micrometre
fields specify pads, gap, pocket and chip; all are positive 0.002 um multiples
with strict containment and bounds. External quantum-metal 0.9.0/gdstk 1.0.1 is
required; the core independently reads GDS with KLayout. Writes retained request,
GDS, exporter metadata, logs and manifest. No installation, overwrite or physical
evidence promotion. See [full input contract and recovery](integrations/quantum-metal.md#typed-product-operation).
AI prompt: “Generate both checked-in mask examples through quantum-metal-mask,
using an explicit runtime and new directories. Compare retained masks against
independent references; report missing junction and unperformed EM validation.”
No schema-valid MCP example exists because this operation has no MCP endpoint.

## pyEPR ideal-circuit benchmark (developer gate)

`scripts/check_pyepr_charge_insensitive.py --out NEW_DIRECTORY` runs two locked
input cases with pyEPR-quantum 1.0.2 in a separate interpreter. Inputs and units
are fixed in `references/pyepr/charge-insensitive-plan.json`; there are no
user-adjustable thresholds. Outputs retain versions, raw frequency in Hz,
chi in MHz, signed alpha in Hz, convergence and independent charge-basis
comparisons. This launches local numerical computations and writes a new
directory. No product CLI/MCP schema is exposed. See the
[walkthrough](integrations/pyepr.md#reproducible-ideal-circuit-benchmark).

### `pyepr-circuit` / `CircuitRequest`, `run_circuit`

Typed inputs: `ej_over_h_hz`, `ec_over_h_hz`, no defaults; EC/h 100–200 MHz,
EJ/EC 200–250. CLI requires `--python` (pyEPR-quantum 1.0.2) and `--out`
(fresh directory). Returns execution status separately from numerical checks,
metrics and canonical Hz quantities. Runs a bounded local process, preserves
logs/hashes; no EM, measurements, checkpoint/resume or MCP mapping.
[Commands, failures and AI prompt](integrations/pyepr.md#typed-product-operation).

## CircuitQ LC developer gate

`scripts/check_circuitq_lc.py --out NEW_DIRECTORY` uses an isolated audited
CircuitQ 1.2.1 runtime and two immutable physical cases. Outputs: plan/report,
raw joule eigenvalues, Hz quantities and acceptance metrics; starts bounded
local numerical calculations. No product CLI/MCP schema or canonical evidence
promotion. [Commands, units, limits and AI prompt](integrations/circuitq.md#predeclared-lc-acceptance-gate).

### `circuitq-lc` / `LCRequest`, `run_lc`

Requires capacitance_f (80–120 fF), inductance_h (60–80 nH), explicit external
CircuitQ 1.2.1 interpreter and fresh output directory. No input/tolerance defaults
exposed by CLI. API timeout 120 seconds. Runs bounded local diagonalization;
retains logs, hashes, raw energies, Hz quantities and canonical status separately
from numerical gates. No MCP mapping or resume.
[Commands and AI prompt](integrations/circuitq.md#typed-product-command).

### scqubits conversion correction

The existing `execute_scqubits` operation now derives Phi0 from exact h/(2e),
matching the corrected legacy extraction conversion. Result lineage records
h (J s), e (C), Phi0 (Wb) and its definition. Existing inputs/defaults and
execution effects are unchanged; this is not a new MCP tool or validation level.

### Developer benchmark: scqubits transmon

`PYTHONPATH=src python scripts/check_scqubits_transmon.py --out NEW_DIR` uses
optional scqubits 4.1.0 and the locked references/scqubits/transmon-plan.json.
It executes six existing typed adapter calls and retains benchmark.json, raw
eigenvectors/eigenvalues, source/version identity and SHA-256 manifest. Exit 1
rejects numerical checks; exceptions reject missing/invalid evidence. No MCP
entrypoint or new public solver capability is introduced.

The scqubits benchmark now writes canonical.json alongside benchmark.json.
Passing fixed numerical gates emits SIMULATION_EXECUTED quantities; rejection
emits CONVERGENCE_FAILED without values. Neither outcome claims physical or
measurement validation. The dedicated scqubits-integration workflow repeats
the two-case benchmark on each OS; only retained successful artifacts count
as platform evidence. General product results keep their original statuses.


### SQcircuit LC preparation boundary

`textlayout.external.sqcircuit_lc.SQcircuitLCRequest` requires capacitance_f
(80–100 fF expressed in F), inductance_h (60–100 nH expressed in H), and
branch_capacitance_f (1e-20–1e-15 F), with no physical defaults. Branch
capacitance is additional parallel capacitance, never included silently.
`prepare_sqcircuit_lc(request, output_dir=Path(...))` writes request.json in a
new directory and returns its absolute path, SHA256 and only
SIMULATION_INPUT_PREPARED. Existing directories are refused. No numerical
packages are imported, no solver is probed or run, and no quantities are
returned. Bounds limit intended scope; they do not certify the whole range.
Execution, canonical numerical results, CLI/MCP mappings and platform
acceptance remain pending. No graphical screen or screenshot is delivered.


### SQcircuit raw worker (developer interface)

The isolated `src/textlayout/external/_sqcircuit_lc_worker.py` accepts a prepared
request.json and a new output filename. It validates the fixed plan and explicit
SI bounds before numerical imports, requires SQcircuit 1.0.0 and refuses existing
outputs. It builds the public Hamiltonian with explicit branch capacitance and
uses NumPy dense eigh, retaining angular-frequency matrices/eigenpairs, resolved
capacitance, request hash, source hashes, Python/platform and dependency versions.
Raw JSON says numerical_acceptance=NOT_EVALUATED. This is not a canonical
executed/validated result, public CLI or MCP endpoint. A separate numerical
assessment and product subprocess failure/timeout wrapper remain pending.
Optional dependencies stay isolated; no base install change or UI delivery.


### SQcircuit retained-packet assessment

`textlayout.external.sqcircuit_assessment.assess_sqcircuit_lc(plan, rows)`
recomputes reference, last-truncation change, scaled eigenpair residual,
Hermiticity and orthonormality from retained raw arrays. It checks explicit
resolved C+Cbranch, component shapes, finite values, nonzero norms and ordered
levels. Malformed packets raise ValueError; finite numerical disagreement
returns numerical_checks_passed=false. No files or processes are changed.
The fixed orthonormality budget is 1e-12; last-truncation and reference limits
are both the predeclared 1 Hz numerical resolution, not experimental error.
This assessment emits no canonical quantities and verifies no process/source
identity. Product orchestration, canonical result conversion, CLI/MCP and
three-platform execution remain pending. No screenshot or UI claim is added.


### SQcircuit typed execution wrapper (2026-10-12)

`textlayout.external.sqcircuit_runner.run_sqcircuit_lc(request, *, python,
output_dir, timeout_seconds=120)` runs the bounded prepared LC plan in an
explicit isolated Python interpreter. Request fields and SI bounds remain as
above; output_dir must be new and timeout finite and positive. The wrapper
retains request.json, raw.json when available, stdout/stderr, typed result.json
and a SHA256 manifest containing command and worker identity. It verifies the
request hash, pinned SQcircuit source hashes/version, method and runtime
provenance before assessing matrices and eigenpairs. Only passing packets
produce a canonical SIMULATION_EXECUTED frequency in Hz. This is an ideal LC
calculation, not EM extraction, measurement validation or spatial convergence.
Missing interpreter is SKIPPED_SOLVER_ABSENT; worker errors/timeouts are FAILED;
malformed or mismatched output is SIMULATION_INVALID; rejected numerical checks
are CONVERGENCE_FAILED. These states contain no accepted quantities. Inspect
failure_reason and retained logs, repair the environment/input, then use a new
output directory; timed-out jobs cannot resume.

Two explicit LC cases executed twice locally with identical raw packets in each
pair. Maximum reference error was 9.5367431640625e-7 Hz (fixed limit 1 Hz);
last-truncation change, scaled residual, Hermiticity and orthonormality errors
were zero for these diagonal harmonic-basis cases. Evidence:
`docs/progress/evidence/2026-10-12-102833/`. This supersedes the pending product
orchestration/result-conversion work above. CLI/MCP mapping, dedicated
Windows/Linux execution and checklist acceptance remain pending. Base
installation stays lean; no UI or screenshot is delivered.


### SQcircuit CLI (2026-10-13)

`textlayout sqcircuit-lc REQUEST.json --python INTERPRETER --out NEW_DIRECTORY
[--timeout SECONDS]` exposes the typed ideal LC wrapper. All three SI request
fields are required: capacitance_f (8e-14–1e-13 F), inductance_h (6e-8–1e-7 H),
and additional branch_capacitance_f (1e-20–1e-15 F). No physical defaults.
Timeout defaults to 120 seconds and must be finite/positive. The external
interpreter must provide the audited SQcircuit 1.0.0 runtime; no base dependency
is added. The command writes the wrapper's evidence packet and prints typed
result JSON. Exit 0 means SIMULATION_EXECUTED with fixed numerical checks
passed; all other result states exit 1, including missing solver. Invalid
request or existing output directory produces JSON error on stderr, exit 1.
This supersedes the earlier pending CLI mapping. Dedicated solver runs on
Windows/Linux, MCP mapping and entry 006 acceptance remain pending. No UI,
screenshot, nonlinear/EM extraction or measurement claim is added.


### SQcircuit platform benchmark workflow (2026-10-13)

The manually dispatched `sqcircuit-integration` workflow runs the two explicit
LC requests in examples/integrations/sqcircuit-lc-{a,b}.json twice through the
product CLI on Windows, macOS and Linux. It provisions an isolated SQcircuit
1.0.0 runtime with the locally tested numerical pins (NumPy 2.5.3, SciPy 1.18.1,
QuTiP 5.3.1, Torch 2.14.1, stable SymPy 1.14.0), retains resolved dependency
versions and all CLI packets, and requires byte-identical raw repeats per case.
No packages are added to the base install. Uploaded packets still require
independent hash, source identity, eigenpair and reference review; green generic
CI or workflow configuration alone does not establish platform acceptance.
Entry 006 stays unchecked until actual solver execution and review are complete.
No MCP, UI/screenshot or measurement validation is added.


### SQcircuit bounded acceptance (2026-10-13)

Entry 006 is accepted only for the two specified ideal parallel LC cases with
explicit additional branch capacitance, public SQcircuit Hamiltonian and NumPy
dense eigh. Implementation e2f75ad56b00972530a9a1bbe9990f54e8476b97 passed
repeated solver workflow 38337411823 on all three OSs; all twelve downloaded
packets independently verified. Exact CI 38337385997 and test 38337385977
passed. Worst reference error 9.5367431640625e-7 Hz; raw repeats identical
within each platform. Evidence: docs/progress/2026-10-13-102945.md. This
supersedes earlier pending platform/checklist statements for this narrow scope.
Nonlinear/noise/EM/measurement and broader domain support remain pending;
harmonic truncation does not demonstrate nontrivial spatial convergence.

## Offline SQuADDS WM1 prior API

`textlayout.external.squadds_mcp.load_wm1_prior(database: str | Path, device_id: str)`
returns the existing `SquaddsPrior`; serialize with `to_dict()`. No defaults:
provide a local pinned measured_device_database.json and qubit_1 through qubit_6.
Returns resonator_frequency_hz, qubit_frequency_hz and signed anharmonicity_hz
with source fields/units/scale, selection and SHA256/revision metadata. Reads at
most 1 MiB plus a sentinel byte; no writes, network, upstream import or solver.
Changed bytes/invalid selection raise ValueError; filesystem errors propagate.
Status PRIOR_ONLY; geometry_priors empty, electrical reproduction NOT_EVALUATED.
CLI: `textlayout squadds-prior DATABASE --device qubit_N`; prints JSON to stdout.
Exit 0 means prior read, 1 means source/hash failure (JSON stderr), 2 means
argument error. No writes or network. Live MCP schema remains pending.
See [the guidebook](guidebook/public-reference.md) for a verified Python example.

### Offline SQuADDS metadata worker

Developer interface: run `src/textlayout/external/_squadds_metadata_worker.py
DATABASE NEW_OUTPUT.json` with the explicitly selected isolated Python runtime.
Requires SQuADDS 0.4.5, datasets 5.0.1, PyArrow 21.0.0, NumPy 1.26.4 and
pandas 2.3.3 (complete audited runtime pins retained in the integration audit).
It checks dataset SHA256/1 MiB bound and installed helper hash, uses normal
upstream imports with offline dataset flags, and writes a new raw JSON packet.
Existing outputs are refused. No base dependency is added, no SQuADDS_DB
constructor or remote retrieval is invoked. Optional imports may create library
caches; use the isolated runtime/cache configuration documented in the audit.

Output is PRIOR_ONLY, physics_verified=false, assessment_status=NOT_EVALUATED.
Configuration names are identifiers, not simulation values. The observed
SQUILL/N/A foundry discrepancy is preserved. This raw worker is not a typed
public runner, CLI command, MCP endpoint or electrical validation; product-side
assessment, timeout/log retention and Windows/Linux execution remain pending.
No UI or screenshot delivered. On errors retain stderr, repair the explicit
runtime/input and retry with a new output path; do not promote partial results.

### SQuADDS metadata packet assessment

`textlayout.external.squadds_metadata_assessment.assess_metadata(database: bytes,
packet: dict)` checks raw worker records, lookup results, pinned hashes/revision,
versions and status flags against an independent projection of the pinned local
dataset. No defaults, filesystem writes, optional imports or processes. Returns
frozen MetadataAssessment(records_checked, dataset_sha256, PRIOR_ONLY, false);
malformed or mismatched data raises ValueError. Runtime strings are required
but are self-reported: data agreement does not prove execution identity.
The upstream foundry discrepancy is preserved. Boolean/numeric substitutions
and extra fields are rejected. No electrical or measurement promotion.

Example: read the pinned database bytes and raw JSON packet, call assess_metadata,
and expect records_checked=3 for the retained example. On rejection retain both
inputs and inspect source/identity differences; do not rewrite the evidence to
make it pass. AI prompt: “Assess this raw metadata packet against pinned local
source bytes, report discrepancies, and keep process verification separate.”
Product runner, timeout/log retention and Windows/Linux execution remain next.
No public CLI/MCP tool or GUI/screenshot is added by this pure assessment API.

### Metadata process runner

`textlayout.external.squadds_metadata_runner.run_metadata(database: Path, *, python: Path, output_dir: Path, timeout_seconds: float = 120) -> MetadataRun` requires pinned local source and the audited optional environment. Timeout is finite positive seconds. It creates a fresh directory, runs a child, writes logs/raw/result/manifest and library caches. Returns output_dir, return_code, optional assessment and failure_reason. Invalid input/timeout or reused output raises before execution. No CLI/MCP equivalent is delivered yet.

### Metadata CLI

`textlayout squadds-metadata DATABASE --python PYTHON --out NEW_DIRECTORY
[--timeout SECONDS]` calls the existing typed metadata runner, prints its JSON
result and exits zero only for successful metadata assessment. Timeout defaults
to 120 finite positive seconds. Pinned local data and the audited optional
SQuADDS environment are required. Inputs, logs, raw output and hashes are written
in the fresh directory; invalid inputs or existing output return nonzero.
Results remain PRIOR_ONLY; no electrical validation, MCP method or GUI is added.
Repeated Windows/Linux execution of this new command remains pending.

### Metadata platform benchmark

Manual workflow `squadds-metadata-integration.yml` installs the retained
platform hash manifests into isolated Python 3.12 environments, checks Linux
glibc >=2.34/macOS ARM64, retains install/check/freeze logs and runs the metadata
CLI twice. It requires matching raw bytes and verifies artifact hashes and
PRIOR_ONLY status. Failed runs upload available evidence; caches are excluded.
Before dispatch inspect `gh run list --workflow squadds-metadata-integration.yml`,
then dispatch once with `gh workflow run squadds-metadata-integration.yml --ref main`.
Retain the exact SHA/run ID and download all three artifacts for independent
review. On failure retain logs and rerun unchanged before modifying pins.
Workflow configuration is not platform acceptance; entry 007 remains pending.
AI prompt: “Review these repeated metadata packets, verify source and output
hashes, and distinguish package execution from electrical validation.”
No MCP method, GUI screenshot or physical comparison is added.

### QEDA bounded syntax reader

`textlayout.external.qeda_syntax.parse_footprint_syntax(data: bytes)` returns an
immutable `Expression`/`Atom` tree or raises `ValueError`. UTF-8 input is bounded
to 1 MiB, 20,000 nodes, depth 32 and 4,096 decoded characters per atom. Quotes
and escaped quote/backslash are explicit; malformed/trailing tokens and control
characters in atoms fail closed. It has no optional dependencies, file writes,
network access or execution side effects. This is syntax parsing only: numeric
finiteness, units, geometry, pin identity, solver provenance and KiCad schema
acceptance are not evaluated. No CLI/MCP equivalent or GUI is delivered yet.

### QEDA rectangular-pad decoder

`textlayout.external.qeda_pad.decode_rectangular_pad(data: bytes)` returns a frozen
`RectangularPad` with number, x/y/width/height/mask-margin in mm and SHA-256 of
the original bytes. It accepts one unrotated F.Cu/F.Mask/F.Paste SMD rectangle
numbered 1 or 2; required fields appear exactly once. Extra/drill/rotation fields,
quoted numbers, exponents and non-finite values fail with `ValueError`. Decimal
coordinates are bounded to +/-1000 mm with at most nine fractional digits; sizes
are positive, mask margin nonnegative. These are supported input limits, not
scientific tolerances. No defaults, optional dependencies or side effects.
This decodes one pad only: whole-footprint identity, extra conductive geometry,
symbol mapping, reference comparison and execution provenance remain pending.
No CLI/MCP/GUI equivalent or solver/geometry acceptance is implied.

### QEDA planar graphic decoder

`textlayout.external.qeda_graphic.decode_planar_graphic(data: bytes)` decodes
one fp_line or fp_circle into frozen PlanarGraphic: kind, layer, origin_mm,
end_mm, width_mm and raw_sha256. Origin is line start or circle centre; end is
line endpoint or a point on the circle. Required fields are unique and explicit;
only F.SilkS/F.Fab/F.CrtYd are supported. Copper/unknown layers, extra or nested
fields, nonpositive width and degenerate shapes raise ValueError. Coordinates
use the pad decoder's bounded decimal mm domain. No defaults, dependencies,
I/O or execution side effects. No whole-footprint, clearance, reference, 3D or
fabrication acceptance; no CLI/MCP/GUI equivalent yet.

### QEDA model-reference record

`textlayout.external.qeda_model.decode_model_reference(data: bytes,
expected_basename: str)` requires an explicit keyword basename: ASCII letter,
digit or underscore first, up to128 stem characters from letters/digits/_/-,
then `.wrl`. No paths, quoted names or implicit defaults. Returns frozen
ModelReference (basename, dimensionless scale triple, zero_translation,
zero_rotation, raw_sha256). Exactly one at/scale/rotate field with xyz triples
is required, matching the audited 0.4.1 emitter's zero/0.3937/zero values.
Bounded decimal equality rejects changed, non-finite, exponent or nested values
with ValueError. No file/network access, dependency or side effect. This checks
record identity only: VRML existence, units, geometry, full-footprint/reference
acceptance and execution provenance remain unverified. CLI/MCP/GUI pending.

### QEDA text-annotation decoder

`textlayout.external.qeda_text.decode_text_annotation(data: bytes,
expected_text: str)` requires keyword text identity and returns frozen
TextAnnotation: role, text, layer, hidden, position_mm, font_size_mm,
thickness_mm and raw_sha256. Supported forms: visible reference REF** on
F.SilkS, visible ASCII-identifier value on F.Fab, hidden user REF** on F.Fab.
Only zero or omitted angle; explicit unique at/layer/effects/font/size/thickness
fields, bounded decimal mm coordinates and positive font metrics. Unknown,
duplicate, nested extra fields and copper layers raise ValueError. No I/O,
optional dependencies or defaults for missing required fields. Full-module,
placement reference, text clearance/readability and provenance remain pending;
no CLI/MCP/GUI equivalent or integration acceptance.

### QEDA whole-module structural decoding

`textlayout.external.qeda_module.decode_footprint_module(data: bytes,
expected_name: str)` requires keyword ASCII identifier (1–128 stem characters)
and returns frozen FootprintModule: name, pad/graphic/annotation tuples,
model record and raw_sha256. Requires matching module/value/model identity,
F.Cu+smd metadata, unique pads1/2, one reference/value/user annotation each and
one model. Every child is dispatched to its strict record decoder; unknown
atoms/lists, duplicates, missing required records and unsupported geometry reject
with ValueError. Original child byte slices are checked against the parsed tree
before decoding; hashes do not describe reserialized text. All syntax resource
limits apply. No dependencies, I/O or execution side effects. Supported graphics
may vary in count: shape/reference agreement, required outline completeness,
clearance, symbol mapping, VRML units and execution provenance remain pending.
A successful decode is structural evidence only, not integration acceptance.
CLI/MCP/GUI delivery remains pending.

### Fixed QEDA custom-pad reference assessment

`textlayout.external.qeda_reference.assess_probe_pad_reference(data: bytes)`
first decodes the complete Resistor_PROBERESISTOR module, then compares pad1/2
x/y/width/height to the pre-execution reference (centres(-1.5,0)/(1.5,0)mm,
size1x1.5mm). Returns frozen PadReferenceAssessment with eight PadComparison
records (actual/expected/error in mm and within_tolerance), maximum error,
pad_reference_matches, module raw hash and fixed reference ID/hash. Absolute
1e-6mm tolerance is fixed with no caller override: it permits parsing roundoff,
not the generator's0.001mm quantization shift. Decimal decisions use an isolated
32-digit context. Invalid structure raises ValueError; valid out-of-tolerance
geometry returns a mismatch. No dependencies/I/O/side effects. This is pad
position/size agreement only; mask margins, graphics completeness, symbol pins,
VRML, execution provenance and whole-integration acceptance remain pending.
No CLI/MCP/GUI equivalent yet; no electrical or fabrication claim.

### QEDA fixed-probe symbol identity

`textlayout.external.qeda_symbol.decode_probe_symbol(data: bytes)` returns frozen
ProbeSymbol: name, footprint_reference, pin_mapping, raw_date, raw_sha256 and
body_sha256. It checks every token/record of the audited ProbeResistor legacy2.3
symbol template, including passive L1/R2 pins and probe:Resistor_PROBERESISTOR
association; no caller defaults/options. A valid calendar Date header is retained
with no timezone assertion. Input limit16KiB, ASCII template only; LF/CRLF and
horizontal whitespace may vary, but raw hashes never normalize them. Unexpected,
missing/extra records, changed identity or malformed timestamps raise ValueError.
No I/O/dependencies/process effects. Pin mapping is checked against the retained
input YAML in tests; drawing-template equality is not independent geometry proof.
General KiCad/native import, electrical accuracy, fresh execution/provenance and
integration acceptance remain pending. No CLI/MCP/GUI equivalent yet.

### QEDA fixed-probe preparation

`textlayout.external.qeda_prepare.prepare_probe(output_dir: Path, *,
runtime_package: Path) -> PreparedQedaProbe` creates a new directory containing
fixed library/probe.yaml (geometry in mm), generate.cjs and preparation.json.
Parent must exist and be trusted; existing paths are refused. Runtime package
path must be absolute, bounded and control-free; JSON encoding preserves it as
a JavaScript string. No runtime import/discovery/download or process is invoked.
The returned frozen record provides paths, input/script/manifest SHA256 values
and input_files_prepared status. Manifest explicitly reports runtime NOT_VERIFIED,
execution NOT_EXECUTED and reference NOT_EVALUATED. Required version0.4.1 is a
requirement, not an observed version. Expected output names are a plan only.
I/O failures propagate and may leave a partial directory for inspection; use a
new directory after recovery. No hostile-parent/concurrent-writer guarantee.
Optional dependencies and base install are unchanged. Runtime identity checks,
bounded execution, CLI/MCP, platform acceptance and GUI captures remain pending.

### QEDA supplied-inventory comparison

`textlayout.external.qeda_inventory.decode_inventory(data: bytes)` returns a
sorted immutable tuple of InventoryEntry records (path and exactly one SHA256 or
relative symlink target). UTF-8 JSON is bounded to2MiB/20000entries; duplicate
keys/paths, unknown fields, malformed hashes, non-normalized/absolute paths and
lexically escaping links raise ValueError. No links are followed or files read.
`compare_inventories(expected: bytes, observed: bytes)` returns frozen
InventoryComparison with both raw snapshot hashes and sorted missing/added/changed
paths plus matches_supplied_inventory. Empty expected snapshots are rejected;
empty observed snapshots report all entries missing. Ordering/JSON whitespace
can differ while records match; raw hashes preserve those differences.
No dependencies, filesystem/process/network side effects, units or defaults.
This compares caller-supplied records, NOT installations: snapshot authority,
freshness, actual file hashing, lock/root-package coverage, executable identity,
symlink resolution and concurrent mutation require separate capture/probe logic.
Matching does not establish installed/ready/executed status or numerical validity.
No CLI/MCP/GUI endpoint yet; entry008 remains pending.


### QEDA audited inventory binding

Python API `textlayout.external.qeda_baseline.compare_audited_inventory(expected:
bytes, observed: bytes)` requires the exact retained baseline bytes with SHA256
`0d3354e18cb8aec1ac647fcfaed646273651c607d959be944b39121f86582002`.
Returns frozen AuditedInventoryComparison (audit_id and InventoryComparison).
Audit ID is `qeda-0.4.1-node-modules-2026-10-26`; provenance is
`docs/progress/evidence/2026-10-26-102228/runtime-before.json`.
Expected bytes are limited to2MiB before hashing; observed decoding uses the
existing2MiB/20000-entry contract. Wrong or reformatted expected bytes raise
ValueError, even when they describe equivalent records. Observed record order
and JSON whitespace may differ. There are no defaults, units, dependencies,
filesystem reads/writes, imports of QEDA, processes or network calls.

The pin identifies this repository's retained node_modules audit, not publisher
attestation or a universal cross-platform installation layout. It excludes root
package/lock and Node executable identity. Caller-supplied observations remain
unverified for freshness and filesystem correspondence. A match establishes only
agreement with that audited snapshot; installation readiness, execution and
scientific acceptance remain pending. General compare_inventories stays available
for arbitrary supplied snapshots. No CLI/MCP equivalent or GUI is implemented.


### QEDA bounded filesystem capture

`textlayout.external.qeda_capture.capture_inventory(root: pathlib.Path) -> bytes`
reads node_modules below an explicit absolute runtime root and returns sorted
JSON compatible with compare_audited_inventory. Root and node_modules must be
real directories; ancestors and tree must be trusted and quiescent. Limits:
20,000 visited entries including directories, depth64,16MiB per regular file,
256MiB aggregate file data,2MiB final snapshot. Symlinks are recorded without
traversal; lexical escape is rejected by inventory decoding. Other reparse
points and special files are rejected. Missing/unreadable paths raise OSError;
unsupported/oversized trees or detected file changes raise ValueError. No partial
snapshot is returned. Ordinary files are read in bounded chunks with identity
checks before/after; no atomic snapshot or hostile concurrent-writer guarantee.
Directory mutations, ancestor replacement and metadata-preserving writes are not
proven absent. This is not an execution-time integrity guarantee.

There are no optional dependencies, writes, network calls or runtime imports/
execution. Root package/lock and Node executable remain outside coverage.
A successful capture plus pinned comparison is snapshot evidence only, never
installed/ready/executed or scientific acceptance. Windows symlink/reparse
fixtures remain pending; POSIX fixture coverage must not imply Windows coverage.
No CLI/MCP/GUI equivalent or screenshot is delivered.


Historical Windows capture status (2026-10-29), superseded by the post-fix
verification below: the fresh-lstat correction was not yet repeatably verified. Exact SHA3e1b292 passed workflow40768426028 attempt1, then
failed attempt2 on an unchanged ordinary-file capture with “changed before
read.” Both used Windows image20261021.278.1/Python3.12.10/pytest9.0.3.
The differing identity field is not retained in those logs. Do not suppress the
error or remove identity checks; retain path/fstat identity tuples on a real
Windows diagnostic before another correction. Green matrix runs do not resolve
this inconsistent repeat. Entry008 and Windows capture acceptance remain pending.


Capture timestamp correction: Windows path/handle comparisons now require equal
device, inode, size and mtime_ns. ctime_ns is compared within path-to-path and
handle-to-handle before/after checks, not across APIs: CPython3.12.10 path stat
copies birthtime into ctime whereas fstat can expose change time. POSIX retains
the full cross-API comparison. This preserves same-API change detection without
treating distinct timestamp meanings as file mutation. No atomicity or hostile
writer guarantee is added. Evidence: repeated Windows samples in
2026-10-29-234220; source
https://github.com/python/cpython/blob/v3.12.10/Modules/posixmodule.c
(win32_xstat) and
https://github.com/python/cpython/blob/v3.12.10/Python/fileutils.c
(_Py_attribute_data_to_stat); upstream issue157671.

Post-fix verification on exact SHA `6f508aa0fdff669c1bf9ad95f0871f144e7d77bd`
is retained in [the timestamp correction checkpoint](progress/2026-10-30-184711.md).
[Windows diagnostic 41043300309](https://github.com/JungluChen/Text-to-Layout/actions/runs/41043300309)
recorded zero failures across 8,000 captures, with unchanged first/repeat runs
on Python 3.11 and 3.12 and matching source hashes.
[Full Windows tests](https://github.com/JungluChen/Text-to-Layout/actions/runs/41043300446)
and the [platform matrix](https://github.com/JungluChen/Text-to-Layout/actions/runs/41043300497)
passed. This verifies the scoped timestamp correction only. Actual Windows
reparse fixtures, root package/lock and Node identity verification, bounded
product execution and QEDA entry 008 acceptance remain pending.


### QEDA root metadata comparison

`textlayout.external.qeda_root.compare_root_metadata(root: pathlib.Path)` returns
frozen `RootMetadataComparison(package_sha256, lock_sha256)` with the derived
`matches_audited_metadata` boolean. The absolute runtime root and ancestors must
be trusted and quiescent. It reads only package.json and package-lock.json,
with a 1 MiB per-file bound and before/after identity checks, rejecting links,
other reparse points and special files. Missing/unreadable files raise OSError;
invalid paths, oversized files or detected changes raise ValueError. Different
bytes, including whitespace, return a nonmatch. No defaults or physical units.

Pins identify the retained QEDA 0.4.1 reconstruction: package SHA256
`c2f7b0bf023cdbedf93cdd4e38f5c341ef893e20118e7b9def23ce9e0820ec66` and lock SHA256
`c5a36c6ae2f9b7c2b2f31f1a83c25b4f6e31c8987247e9fa001b8d6ee088a8b0`.
The lock is retained in docs/progress/evidence/2026-10-22-220849/runtime-lock.json;
root bytes/hashes were independently observed twice in the 2026-10-30-233652 audit.
This is exact byte comparison, not publisher attestation or semantic JSON validation.
No optional dependencies, writes, processes, network calls or QEDA imports occur.
The result excludes Node and node_modules; it does not prove atomicity, absence
of concurrent/ancestor changes, execution-time integrity, installation readiness
or scientific validity. Actual Windows reparse tests and product execution remain
pending. No CLI/MCP/GUI endpoint is added; entry 008 remains unchecked.

## Developer Python package check

`uv run --no-sync python scripts/check_python_packages.py --out out/packages-first`
requires a synced `--all-extras` checkout. `--out` is a new directory; existing
paths are refused. Each of30 direct distributions is imported in a separate
process with a90second timeout, headless Matplotlib/Quantum Metal settings,
retained stdout/stderr and installed version. `report.json` records platform,
Python, per-package exit codes and missing distribution mappings. Exit0 means
metadata/import success only. Run `uv pip check` separately for dependency
constraints. This is a developer script, not a product/MCP callable method.
AI prompt: “Read each failed import log and distinguish installation, import,
execution and numerical-validation evidence; do not infer solver readiness.”

## Research container execution

`docker compose -f compose.research.yaml run --rm research <command>` runs the
existing CLI in linux/amd64 by default. Requires a running Docker engine and
built image; commands can write persistent output/tool/cache volumes. Override
TEXTLAYOUT_PLATFORM only with a separately tested image tag. No new MCP method
is introduced. See [Apple Silicon guide](guidebook/docker-apple-silicon.md).

## Official Palace smoke retention and comparison

Developer scripts: `scripts/external/run_palace_smoke.py --out <fresh-directory>`
runs the existing pinned official example with verified Palace installation.
Writes solver inputs/outputs/logs and canonical evidence; refuses existing explicit
destinations. The default destination remains compatible with the legacy workflow.
`check_palace_smoke_repeat.py --first <dir> --repeat <dir> --out <new-json>`
rehashes retained files and reparses eigenvalues, checks matching binary/input
identity and mode indices, and requires relative drift strictly below 1e-6.
Returns nonzero for invalid evidence or excessive drift. Writes only the new
comparison JSON; no solver invocation, MCP tool or convergence promotion.
Scientific execution evidence is pending.
