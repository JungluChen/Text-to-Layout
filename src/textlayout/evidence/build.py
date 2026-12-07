"""Build canonical evidence by re-deriving it from committed solver outputs.

Nothing here trusts a status string. For each showcase the recorded solver
output is re-parsed with the current parser, the value is recomputed, the
convergence criterion the solver actually enforced is read back, and the status
is *computed*:

    parser rejects the output        -> SIMULATION_INVALID
    no convergence criterion         -> SIMULATION_EXECUTED  (never verified)
    converged and inside tolerance   -> PHYSICS_VERIFIED
    converged and outside tolerance  -> SIMULATION_EXECUTED

F7 (openEMS): a time-domain/probe convergence criterion is not a mesh
study. An openEMS recipe flagged ``requires_openems_mesh_ladder_gci`` is
capped at SIMULATION_EXECUTED until a >=3-point mesh ladder with a passing
GCI is on file (GCI < 0.5% for f0, < 1% for Z0) -- the single-mesh
+0.0054% ring-down and -0.575% Z0 numbers are executed evidence, not
verified claims, however good their time-domain convergence looks.

No solver is re-run. A solver that is unavailable is never invoked and its
evidence is never fabricated.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from textlayout.evidence.canonical import (
    CanonicalEvidence,
    ConvergenceMetrics,
    ErrorClass,
    SupersededClaim,
    compute_evidence_id,
    sha256_file,
    sha256_json,
)
from textlayout.evidence.contract import EvidenceStatus
from textlayout.simulation.openems_gci_gate import OpenEMSQuantity, single_mesh_note

PARSER_VERSION = "2"


def _audit_level_and_missing(
    *,
    extracted_value: float | None,
    target_tolerance_passed: bool | None,
    convergence: ConvergenceMetrics | None,
    analytical_model: str | None,
    depends_on: bool = False,
    solver_identity_known: bool = False,
    split_environment_known: bool = False,
    sanity_checks_present: bool = False,
) -> tuple[str, list[str]]:
    missing: list[str] = []
    if not solver_identity_known:
        missing.append("solver identity hash or immutable container digest")
    if extracted_value is None:
        missing.append("finite parsed output")
    if not sanity_checks_present:
        missing.append("non-empty passing physical sanity checks")
    if convergence is None or not convergence.converged:
        missing.append("independent numerical-convergence evidence")
    if not (analytical_model or depends_on):
        missing.append("independent reference or measurement")
    if not split_environment_known:
        missing.append("split execution/generation environment identity")

    if not missing and target_tolerance_passed is True:
        return "PHYSICS_VERIFIED", missing
    if convergence is not None and convergence.converged and target_tolerance_passed is True:
        return "NUMERICALLY_CONVERGED", missing
    if extracted_value is not None:
        return "OUTPUT_PARSED", missing
    return "IMPLEMENTED", missing


@dataclass(frozen=True)
class Recipe:
    """How to re-derive one showcase's headline claim from its own outputs."""

    component: str
    analysis_scope: str
    target_quantity: str
    target_value: float | None
    target_unit: str | None
    #: Solver-level result file that carries command/runtime/return_code.
    result_json: str | None = None
    output_files: tuple[str, ...] = ()
    input_files: tuple[str, ...] = ()
    parser: str | None = None
    extraction_config: dict[str, Any] = field(default_factory=dict)
    #: Recompute the extracted value from the committed output. Raises when the
    #: output cannot honestly yield a number.
    extract: Callable[[Path], float] | None = None
    #: Read back the convergence criterion the solver actually enforced.
    convergence: Callable[[Path], ConvergenceMetrics] | None = None
    analytical_only: bool = False
    analytical_model: str | None = None
    superseded: SupersededClaim | None = None
    notes: tuple[str, ...] = ()
    #: F1 error taxonomy. The defaults are the honest fallback (unknown +
    #: no bound), which the canonical validator caps at
    #: SIMULATION_EXECUTED; every recipe below sets explicit values.
    #: F7: when set, the recipe is an openEMS result whose promotion to
    #: PHYSICS_VERIFIED additionally requires a >=3-point mesh ladder with
    #: a passing GCI for the named quantity. No ladder is on file for any
    #: recipe today, so a flagged recipe is capped at SIMULATION_EXECUTED.
    requires_openems_mesh_ladder_gci: OpenEMSQuantity | None = None
    error_class: ErrorClass = ErrorClass.UNKNOWN
    error_bound_pct: float | None = None
    error_bound_reason: str | None = None


# --- extractors ------------------------------------------------------------


def _fastercap_mutual_pf(showcase: Path) -> float:
    from textlayout.simulation.fastercap import _parse_capacitance_matrix_pf

    text = (showcase / "extraction/capacitance_input/solver.stdout.txt").read_text(
        encoding="utf-8", errors="replace"
    )
    matrix = _parse_capacitance_matrix_pf(text)
    if len(matrix) < 2:
        raise ValueError("FasterCap matrix has no mutual term")
    return abs(matrix[0][1])


def _fasthenry_inductance_nh(showcase: Path) -> float:
    from textlayout.simulation.runners import parse_fasthenry_inductance

    text = (showcase / "extraction/capacitance_input/Zc.mat").read_text(encoding="utf-8")
    return parse_fasthenry_inductance(text) * 1e9


def _cpw_impedance_ohm(showcase: Path) -> float:
    from textlayout.simulation.runners import extract_cpw_from_touchstone

    path = showcase / "extraction/capacitance_input/openems_result.s2p"
    return float(
        extract_cpw_from_touchstone(path, frequency_ghz=6.0)["characteristic_impedance_ohm"]
    )


def _probe_ringdown_f0_ghz(showcase: Path) -> float:
    """Headline f0 from the direct-drive probe ring-down (longest lossless run).

    The S2P path cannot yield this number: the committed Touchstone file is
    the superseded 2026-07-05 run (401/401 samples NaN), and a directly driven
    resonator has no meaningful S21 anyway. The value is re-derived from the
    committed ``res_ut`` time series of the 10M-step run.
    """
    from textlayout.simulation.runners import extract_resonance_from_probe_ringdown

    path = showcase / "extraction/probe_ringdown/res_ut_longq.txt"
    return float(extract_resonance_from_probe_ringdown(path)["resonance_frequency_ghz"])


def _probe_ringdown_convergence(showcase: Path) -> ConvergenceMetrics:
    """Replication across the committed probe series, re-extracted, not asserted.

    The headline f0 is trusted only because four independently recorded probe
    series -- three loss configurations of ``res_ut`` plus the feed-line port
    control -- re-extract to the same frequency. The check re-runs the
    extractor on each committed file; a series that fails the SNR or band-edge
    gate, or a spread wider than 0.1% of the 6 GHz target, means no
    convergence is evidenced.

    Frequency agreement alone is not convergence: an exponentially growing
    6 GHz oscillation would still FFT to a sharp, high-SNR, cross-run
    consistent peak. So each series must also be bounded -- its tail RMS
    must not grow from its first third to its last third (the lossless
    trapped mode is flat, ratio ~1.0, which the revised gate (c) allows;
    lossy tails decay). A growing series refuses convergence outright.
    """
    import json as _json

    from textlayout.simulation.runners import (
        check_probe_ringdown_bounded,
        extract_resonance_from_probe_ringdown,
    )

    probe_dir = showcase / "extraction/probe_ringdown"
    series = ("res_ut_longq.txt", "res_ut_lossy.txt", "res_ut_63k.txt", "port_ut1_longq.txt")
    extracted: dict[str, float] = {}
    ratios: dict[str, float] = {}
    for name in series:
        try:
            extracted[name] = float(
                extract_resonance_from_probe_ringdown(probe_dir / name)["resonance_frequency_ghz"]
            )
        except (ValueError, OSError) as exc:
            return ConvergenceMetrics(
                method="fdtd_probe_ringdown_replication",
                refinement_levels=len(series),
                converged=False,
                notes=[f"{name} does not re-extract a resonance: {exc}"],
            )
        bounded = check_probe_ringdown_bounded(probe_dir / name)
        ratios[name] = float(bounded["rms_ratio"])
        if not bounded["bounded"]:
            return ConvergenceMetrics(
                method="fdtd_probe_ringdown_replication",
                refinement_levels=len(series),
                converged=False,
                notes=[
                    f"{name} ring-down tail grows (last-third/first-third "
                    f"tail RMS ratio {bounded['rms_ratio']:.2f} > 1.5); a "
                    "growing oscillation is not a stable trapped mode, so no "
                    "convergence is evidenced"
                ],
            )
    values = sorted(extracted.values())
    spread_ghz = values[-1] - values[0]
    spread_percent = spread_ghz / 6.0 * 100.0
    manifest = _json.loads((probe_dir / "runs.json").read_text(encoding="utf-8"))
    run_ids = ", ".join(str(run["github_run_id"]) for run in manifest["runs"])
    notes = [
        "f0 re-extracted from four committed probe series (three loss "
        f"configurations plus the port control): {spread_percent:.4f}% spread "
        f"({spread_ghz * 1e3:.3f} MHz over 6.0 GHz target, threshold 0.1%)",
        "ring-down tails are bounded, not growing (last-third/first-third "
        "tail RMS ratios: "
        + ", ".join(f"{name} {ratios[name]:.2f}" for name in series)
        + "; bound 1.5 -- the lossless case is flat, not decaying, which the "
        "revised gate (c) allows for a trapped mode)",
        "three detrending treatments of the headline tail agree (linear / "
        "quadratic / first-difference); the DC ramp in the tail does not move f0",
        "mesh sensitivity is resolved, not assumed: the same drive on the "
        "coarse mesh (strip 0.52 X-cells wide) excites no CPW mode at all, "
        "while the H2 mesh (all metal edges on mesh lines) rings at the design "
        "frequency in every run",
        f"five GitHub runs replicate the result: {run_ids}",
        "no mesh-refinement study was performed; only time-domain convergence "
        "(full ring-down over 33.355 ns) plus cross-run replication is evidenced",
    ]
    return ConvergenceMetrics(
        method="fdtd_probe_ringdown_replication",
        refinement_levels=len(series),
        delta_percent=round(spread_percent, 6),
        threshold_percent=0.1,
        converged=spread_percent <= 0.1,
        notes=notes,
    )


# --- convergence read-back --------------------------------------------------


def _fastercap_convergence(showcase: Path) -> ConvergenceMetrics:
    """FasterCap's `-a<tol>` is automatic refinement to a relative tolerance."""
    import json as _json

    result = _json.loads(
        (showcase / "extraction/capacitance_result.json").read_text(encoding="utf-8")
    )
    tolerance = None
    for token in result.get("command", []):
        if isinstance(token, str) and token.startswith("-a"):
            tolerance = float(token[2:]) * 100.0
    if tolerance is None:
        return ConvergenceMetrics(
            method="none_recorded",
            refinement_levels=1,
            converged=False,
            notes=["no -a refinement tolerance in the recorded command"],
        )
    return ConvergenceMetrics(
        method="fastercap_automatic_refinement",
        refinement_levels=1,
        threshold_percent=tolerance,
        converged=result.get("return_code") == 0,
        notes=[
            f"solver refined its panel discretisation until the relative change "
            f"fell below {tolerance:g}% (-a flag), and exited 0"
        ],
    )


def _openems_convergence(showcase: Path) -> ConvergenceMetrics:
    """FDTD convergence: the field energy decayed and the source pulse finished.

    This is a genuine time-domain convergence criterion -- a DFT taken before
    the ring-down completes is wrong. It is NOT a mesh-refinement study, and
    that gap is stated rather than glossed.
    """
    from textlayout.simulation.runners import _openems_convergence_problem

    stdout = showcase / "extraction/capacitance_input/solver.stdout.txt"
    problem = _openems_convergence_problem(stdout)
    return ConvergenceMetrics(
        method="fdtd_energy_decay_and_excitation_support",
        refinement_levels=1,
        converged=problem is None,
        notes=(
            ["no mesh-refinement study was performed; only time-domain convergence is evidenced"]
            if problem is None
            else [problem]
        ),
    )


def _no_convergence(_: Path) -> ConvergenceMetrics:
    return ConvergenceMetrics(
        method="none_recorded",
        refinement_levels=1,
        converged=False,
        notes=[
            "FastHenry ran once at the deck's default single-filament "
            "discretisation: the deck declares no nhinc/nwinc, and no refinement "
            "sweep exists. Current crowding in a spiral is unresolved, so no "
            "convergence is evidenced."
        ],
    )


# --- the recipes ------------------------------------------------------------

_IDC_OUTPUTS = ("extraction/capacitance_input/solver.stdout.txt",)
_IDC_INPUTS = ("extraction/capacitance_input/idc.lst", "extraction/capacitance_input/idc.qui")

RECIPES: dict[str, Recipe] = {
    "01_idc_0p6pf": Recipe(
        component="IDC",
        analysis_scope="idc_electrodes",
        target_quantity="capacitance",
        target_value=0.6,
        target_unit="pF",
        result_json="extraction/capacitance_result.json",
        output_files=_IDC_OUTPUTS,
        input_files=_IDC_INPUTS,
        parser="textlayout.simulation.fastercap._parse_capacitance_matrix_pf",
        extraction_config={"term": "mutual", "matrix_index": [0, 1], "unit": "pF"},
        extract=_fastercap_mutual_pf,
        convergence=_fastercap_convergence,
        # F1: single panel density; -a is automatic refinement, not a ladder.
        error_class=ErrorClass.SOLVER,
        error_bound_reason="single panel density; no panel-convergence study",
    ),
    "02_cpw_50ohm": Recipe(
        component="CPW",
        analysis_scope="through_line_center_conductor",
        target_quantity="characteristic_impedance",
        target_value=50.0,
        target_unit="ohm",
        result_json="openems_result.json",
        output_files=("extraction/capacitance_input/openems_result.s2p",),
        input_files=(
            "extraction/capacitance_input/openems_model.json",
            "extraction/capacitance_input/openems_model.m",
        ),
        parser="textlayout.simulation.runners.extract_cpw_from_touchstone",
        extraction_config={"frequency_ghz": 6.0, "method": "symmetric_reciprocal_two_port"},
        extract=_cpw_impedance_ohm,
        convergence=_openems_convergence,
        # F1: single-mesh openEMS; time-domain convergence only, no GCI.
        error_class=ErrorClass.SOLVER,
        error_bound_reason="single-mesh, no GCI",
        # F7: Z0 promotion needs a >=3-point ladder with GCI < 1%.
        requires_openems_mesh_ladder_gci="Z0",
        superseded=SupersededClaim(
            status="CHARACTERISTIC_IMPEDANCE_EXTRACTED",
            extracted_value=49.88827755069874,
            extracted_unit="ohm",
            why_withdrawn=(
                "not reproducible from the committed openems_result.s2p. Re-extracting "
                "at the design frequency gives 49.712535 ohm; sample_frequency_ghz, "
                "s11_magnitude and return_loss_db all reproduce exactly, so the file and "
                "the parser agree and only this number is stale. No output hash existed "
                "at the time, so it cannot be established whether the Touchstone file or "
                "the impedance estimator changed."
            ),
        ),
    ),
    "03_idc_cpw_test_structure": Recipe(
        component="TestStructure",
        analysis_scope="embedded_idc_region_only",
        target_quantity="capacitance",
        target_value=0.6,
        target_unit="pF",
        result_json="extraction/capacitance_result.json",
        output_files=_IDC_OUTPUTS,
        input_files=_IDC_INPUTS,
        parser="textlayout.simulation.fastercap._parse_capacitance_matrix_pf",
        extraction_config={"term": "mutual", "matrix_index": [0, 1], "unit": "pF"},
        extract=_fastercap_mutual_pf,
        convergence=_fastercap_convergence,
        # F1: single panel density; launches/feeds not simulated either.
        error_class=ErrorClass.SOLVER,
        error_bound_reason=(
            "single panel density, no convergence study; CPW launches not simulated"
        ),
        notes=(
            "FasterCap was run on the extracted IDC region only. The CPW launches "
            "and their transitions are not full-wave verified by this record.",
        ),
    ),
    "04_spiral_inductor_3nh": Recipe(
        component="SpiralInductor",
        analysis_scope="spiral_winding",
        target_quantity="inductance",
        target_value=3.0,
        target_unit="nH",
        result_json="extraction/capacitance_result.json",
        output_files=("extraction/capacitance_input/Zc.mat",),
        input_files=("extraction/capacitance_input/spiral.inp",),
        parser="textlayout.simulation.runners.parse_fasthenry_inductance",
        extraction_config={"frequency_hz": 1e6, "unit": "nH"},
        extract=_fasthenry_inductance_nh,
        convergence=_no_convergence,
        # F1: single-filament discretisation; no convergence criterion.
        error_class=ErrorClass.SOLVER,
        error_bound_reason="no convergence criterion evidenced; single-filament discretisation",
    ),
    "05_quarter_wave_resonator_6ghz": Recipe(
        component="QuarterWaveResonator",
        analysis_scope="resonator_open_end_probe_ringdown",
        target_quantity="resonance_frequency",
        target_value=6.0,
        target_unit="GHz",
        result_json="openems_result.json",
        output_files=(
            "extraction/probe_ringdown/res_ut_longq.txt",
            "extraction/probe_ringdown/res_ut_lossy.txt",
            "extraction/probe_ringdown/res_ut_63k.txt",
            "extraction/probe_ringdown/port_ut1_longq.txt",
            "extraction/probe_ringdown/runs.json",
        ),
        input_files=(
            "extraction/probe_ringdown/model_longq.xml",
            "extraction/probe_ringdown/model_lossy.xml",
            "extraction/probe_ringdown/model_63k.xml",
        ),
        parser="textlayout.simulation.runners.extract_resonance_from_probe_ringdown",
        extraction_config={
            "method": "probe_ringdown_fft",
            "probe": "res_ut (open-end gap voltage, direct-drive runs)",
            "tail_start_ns": 1.0,
            "band_ghz": [3.0, 9.0],
            "snr_min": 10.0,
            "zero_padding": 8,
            "peak_interpolation": "parabolic_on_log_magnitude",
            "headline_run": 47282151432,
            "q_calibration": {
                "formula": "Q = k * 0.0158 * R",
                "k": 1.44,
                "k_uncertainty": 0.02,
                "r_range_ohm": [63300, 633000],
                "q_measured": {"633000": 14190, "63300": 1448},
                "c_eq_ff": 600,
            },
        },
        extract=_probe_ringdown_f0_ghz,
        convergence=_probe_ringdown_convergence,
        # F1: single-mesh openEMS; cross-run replication is not a mesh ladder.
        error_class=ErrorClass.SOLVER,
        error_bound_reason="single-mesh, no GCI",
        # F7: f0 promotion needs a >=3-point ladder with GCI < 0.5%.
        requires_openems_mesh_ladder_gci="f0",
        superseded=SupersededClaim(
            status="RESONANCE_FREQUENCY_EXTRACTED",
            extracted_value=3.0,
            extracted_unit="GHz",
            why_withdrawn=(
                "3.0 GHz is the first point of the sweep, not a resonance. An argmin "
                "over all-NaN magnitudes returns index 0 because every NaN comparison "
                "is False, so the sweep's lower bound was reported as 'the resonance'."
            ),
        ),
        notes=(
            "f0 is extracted from the probe ring-down, not from S-parameters: "
            "the committed Touchstone file is the superseded 2026-07-05 run "
            "(401/401 samples NaN), and a directly driven resonator has no "
            "meaningful S21 (the drive is not on a port).",
            "Loaded Q is claimed only through the calibrated mapping "
            "Q = 1.44 x 0.0158 x R for R in [63.3 kOhm, 633 kOhm] "
            "(measured 14,190 and 1448). The lossless Q ~= 1.47e6 is suspect "
            "and is not claimed; neither is a physical device Q.",
            "openEMS CalcFastEnergy() numbers are a grid-dependent proxy, not "
            "joules; the old port-leakage Q ~= 2.6e11 derived from them is invalid.",
        ),
    ),
    "06_research_test_chip": Recipe(
        component="TestChip",
        analysis_scope="full_tile",
        target_quantity="geometry",
        target_value=None,
        target_unit=None,
        analytical_only=True,
        analytical_model="per-sub-device analytical models",
        # F1: geometry-only claim; no numeric result to bound.
        error_class=ErrorClass.GEOMETRY,
        error_bound_reason="geometry-only claim; no numeric error to bound",
        notes=(
            "No whole-tile field solve exists. Sub-block evidence (FasterCap IDC, "
            "FastHenry spiral) lives in tile_simulation_map.json and is scoped to "
            "those sub-blocks, never to the tile.",
        ),
    ),
    "07_overlap_routing_evaporation": Recipe(
        component="GalleryCell",
        analysis_scope="overlap_routing_cell",
        target_quantity="geometry",
        target_value=None,
        target_unit=None,
        analytical_only=True,
        analytical_model="process-premise checks (overlay survival, avoidance clearance)",
        # F1: geometry-only claim; no numeric result to bound.
        error_class=ErrorClass.GEOMETRY,
        error_bound_reason="geometry-only claim; no numeric error to bound",
        notes=(
            "Process-gallery cell: the layout is the claim (premise -> shape), "
            "not a device measurement. No solver ran on this cell.",
        ),
    ),
    "08_junction_ebeam_variant": Recipe(
        component="GalleryCell",
        analysis_scope="overlap_routing_cell",
        target_quantity="geometry",
        target_value=None,
        target_unit=None,
        analytical_only=True,
        analytical_model="process-premise checks (overlay survival, avoidance clearance)",
        # F1: geometry-only claim; no numeric result to bound.
        error_class=ErrorClass.GEOMETRY,
        error_bound_reason="geometry-only claim; no numeric error to bound",
        notes=(
            "Process-gallery cell: the layout is the claim (premise -> shape), "
            "not a device measurement. No solver ran on this cell.",
        ),
    ),
    "09_cpw_resonator_process": Recipe(
        component="QuarterWaveResonator",
        analysis_scope="resonator_cell",
        target_quantity="geometry",
        target_value=None,
        target_unit=None,
        analytical_only=True,
        analytical_model="conformal-mapping CPW (PEC length, no kinetic inductance)",
        # F1: geometry-only claim; the PEC frequency estimate is analytical.
        error_class=ErrorClass.GEOMETRY,
        error_bound_reason="geometry-only claim; no numeric error to bound",
        notes=(
            "Process-gallery cell: same resonator under a coarse and a fine "
            "profile. The frequency estimate is analytical only; the Palace "
            "comparison against Goppl 2008 lives in docs/process-gallery.md.",
        ),
    ),
    "10_transmon_readout_profiles": Recipe(
        component="GalleryCell",
        analysis_scope="transmon_readout_cell",
        target_quantity="geometry",
        target_value=None,
        target_unit=None,
        analytical_only=True,
        analytical_model="process-premise checks + conformal-mapping CPW readout (PEC)",
        # F1: geometry-only claim; no numeric result to bound.
        error_class=ErrorClass.GEOMETRY,
        error_bound_reason="geometry-only claim; no numeric error to bound",
        notes=(
            "Process-gallery cell: transmon + readout under two profiles. "
            "No solver ran on this cell; the SQUID junction is a placeholder "
            "patterned in a dedicated e-beam step (see the entry README).",
        ),
    ),
}


def _git_commit(root: Path, paths: list[str]) -> str | None:
    """The commit that last changed this evidence's own files.

    Deliberately NOT `HEAD`. Recording HEAD would make every canonical record
    stale the moment any unrelated commit landed, so `--check` could never pass
    and the "regeneration is deterministic" guarantee would be a lie. What the
    record needs is the provenance of *its* inputs and outputs.
    """
    if not paths:
        return None
    try:
        out = subprocess.run(
            ["git", "log", "-1", "--format=%H", "--", *paths],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return (out.stdout.strip() or None) if out.returncode == 0 else None


def _result_payload(showcase: Path, recipe: Recipe) -> dict[str, Any]:
    import json as _json

    if not recipe.result_json:
        return {}
    path = showcase / recipe.result_json
    if not path.is_file():
        return {}
    payload = _json.loads(path.read_text(encoding="utf-8"))
    return payload if isinstance(payload, dict) else {}


def _analytical(showcase: Path, recipe: Recipe) -> tuple[float | None, str | None]:
    """The closed-form estimate this design was sized from.

    It is recorded next to the solver result, clearly labelled, because a reader
    comparing the two is the fastest way to notice that a solver result is wrong.
    """
    import json as _json

    result = _result_payload(showcase, recipe)
    value = result.get("analytical_value")
    model: str | None = None
    simulation = showcase / "simulation.json"
    if simulation.is_file():
        payload = _json.loads(simulation.read_text(encoding="utf-8"))
        for item in payload.get("evidence") or []:
            if isinstance(item, dict) and item.get("analytical_model"):
                model = str(item["analytical_model"])
                break
    return (float(value) if isinstance(value, (int, float)) else None), model


def build_canonical(
    showcase: Path, repo_root: Path, *, timestamp: str | None = None
) -> CanonicalEvidence:
    """Re-derive one showcase's canonical evidence from its committed outputs."""
    recipe = RECIPES[showcase.name]
    result = _result_payload(showcase, recipe)

    design_hash = sha256_file(showcase / "layout.json")
    gds = showcase / "output.gds"
    geometry_hash = sha256_file(gds) if gds.is_file() else None
    lock = repo_root / "uv.lock"
    environment_hash = sha256_file(lock) if lock.is_file() else None
    stamp = timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds")

    analytical_value, analytical_model = _analytical(showcase, recipe)
    common: dict[str, Any] = {
        "design_id": showcase.name,
        "design_hash": design_hash,
        "geometry_hash": geometry_hash,
        "component": recipe.component,
        "analysis_scope": recipe.analysis_scope,
        "target_quantity": recipe.target_quantity,
        "target_value": recipe.target_value,
        "target_unit": recipe.target_unit,
        "tolerance_percent": float(
            (result.get("target_comparison") or {}).get("tolerance_pct", 5.0)
        ),
        "git_commit": _git_commit(
            repo_root,
            [
                str((showcase / name).relative_to(repo_root)).replace("\\", "/")
                for name in ("layout.json", *recipe.output_files, *recipe.input_files)
                if (showcase / name).is_file()
            ],
        ),
        "environment_hash": environment_hash,
        "timestamp": stamp,
        "evidence_generation_environment_hash": environment_hash,
        "evidence_generation_git_commit": _git_commit(
            repo_root, ["src/textlayout/evidence/build.py"]
        ),
        "evidence_generated_at": stamp,
        "warnings": list(result.get("warnings", [])),
        "analytical_value": analytical_value,
        "analytical_model": analytical_model,
    }

    if recipe.analytical_only:
        return CanonicalEvidence(
            evidence_id=compute_evidence_id(
                design_id=showcase.name,
                target_quantity=recipe.target_quantity,
                output_file_hashes={},
                extraction_config_hash=None,
            ),
            status=EvidenceStatus.ANALYTICAL_ONLY,
            error_class=recipe.error_class,
            error_bound_pct=recipe.error_bound_pct,
            error_bound_reason=recipe.error_bound_reason,
            warnings=[*common.pop("warnings"), *recipe.notes],
            **{**common, "analytical_model": recipe.analytical_model},
        )

    input_hashes = {
        name: sha256_file(showcase / name)
        for name in recipe.input_files
        if (showcase / name).is_file()
    }
    output_hashes = {
        name: sha256_file(showcase / name)
        for name in recipe.output_files
        if (showcase / name).is_file()
    }
    config_hash = sha256_json(recipe.extraction_config)
    evidence_id = compute_evidence_id(
        design_id=showcase.name,
        target_quantity=recipe.target_quantity,
        output_file_hashes=output_hashes,
        extraction_config_hash=config_hash,
    )

    assert recipe.extract is not None and recipe.convergence is not None
    convergence = recipe.convergence(showcase)

    solver_common: dict[str, Any] = {
        **common,
        "evidence_id": evidence_id,
        "error_class": recipe.error_class,
        "error_bound_pct": recipe.error_bound_pct,
        "error_bound_reason": recipe.error_bound_reason,
        "solver_name": str(result.get("solver") or "unknown"),
        "solver_version": result.get("solver_version"),
        "command": [str(token) for token in result.get("command", [])],
        "return_code": result.get("return_code"),
        "runtime_seconds": result.get("runtime_seconds"),
        "input_file_hashes": input_hashes,
        "output_file_hashes": output_hashes,
        "parser": recipe.parser,
        "parser_version": PARSER_VERSION,
        "extraction_config": recipe.extraction_config,
        "extraction_config_hash": config_hash,
        "provenance_gaps": ["solver_executable_hash_unrecorded"],
        "solver_execution_git_commit": common["git_commit"],
        "solver_execution_environment_hash": None,
        "solver_executable_sha256": None,
        "solver_container_digest": None,
        "solver_executed_at": None,
        "superseded": recipe.superseded,
    }
    solver_common["warnings"] = [*solver_common.pop("warnings"), *recipe.notes]

    try:
        extracted = recipe.extract(showcase)
    except (ValueError, OSError) as exc:
        return CanonicalEvidence(
            status=EvidenceStatus.SIMULATION_INVALID,
            convergence=convergence,
            invalidation_reason=str(exc),
            **solver_common,
        )

    target = recipe.target_value
    error_percent = (
        (extracted - target) / abs(target) * 100.0 if target is not None and target != 0 else None
    )
    target_tolerance_passed = (
        abs(error_percent) <= solver_common["tolerance_percent"]
        if error_percent is not None
        else None
    )
    scientific_validation_level, missing_gates = _audit_level_and_missing(
        extracted_value=extracted,
        target_tolerance_passed=target_tolerance_passed,
        convergence=convergence,
        analytical_model=analytical_model,
    )
    verified = (
        convergence.converged
        and error_percent is not None
        and abs(error_percent) <= solver_common["tolerance_percent"]
    )
    f7_quantity = recipe.requires_openems_mesh_ladder_gci
    if f7_quantity is not None:
        # F7: no mesh ladder is on file for any openEMS showcase, so a
        # flagged recipe cannot be promoted however good its time-domain /
        # probe convergence looks. The cap is recorded on the convergence
        # notes and the missing gates, not applied silently.
        f7_note = single_mesh_note(f7_quantity)
        convergence = convergence.model_copy(update={"notes": [*convergence.notes, f7_note]})
        missing_gates = [*missing_gates, f"openEMS mesh-ladder GCI (F7): {f7_note}"]
        verified = False
    return CanonicalEvidence(
        status=EvidenceStatus.PHYSICS_VERIFIED if verified else EvidenceStatus.SIMULATION_EXECUTED,
        extracted_quantity=recipe.target_quantity,
        extracted_value=extracted,
        extracted_unit=recipe.target_unit,
        error_percent=round(error_percent, 6) if error_percent is not None else None,
        target_tolerance_passed=target_tolerance_passed,
        scientific_validation_level=scientific_validation_level,
        missing_scientific_validation_gates=missing_gates,
        convergence=convergence,
        **solver_common,
    )
