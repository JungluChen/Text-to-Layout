"""First-principles research for process test structures.

A test structure is a ruler, not a device: it turns one unknown process
parameter (overlay error, dose, min spacing, junction size) into a
readable pattern. The research model therefore does not size anything —
it states the structure's measurement range and resolution from its
drawn parameters, so the reader knows what the pattern can and cannot
resolve before fabricating it.

Every number below is analytical only, derived from the drawn geometry.
The measurement itself (SEM/optical inspection, resistance) is outside
this model; the reading rules live in the generator metadata and in
docs/process-gallery.md.
"""

from __future__ import annotations

from typing import Any

from textlayout.models import Technology
from textlayout.research.models import Equation, Reference, ResearchReport

_REFERENCES = (
    Reference(
        "Process-profiles research, ~/workspace/goals/text-to-layout-q1/"
        "files/process-profiles-research.md, §3 (overlay, undercut, dose) "
        "and §9 (profiles P1–P6).",
        "Source of the overlay-error ranges, the lift-off spacing rule of "
        "thumb, and the junction-area floors the sweeps are designed around.",
    ),
    Reference(
        "M. Bal et al., 'Overlap Josephson junctions', arXiv:2401.07863 (2024).",
        "Overlap-junction process (P6): junction area survives overlay only "
        "when the overlap exceeds the overlay error on every side — the "
        "junction sweep's reading rule.",
    ),
)

_EQUATIONS = (
    Equation(
        "Vernier overlay readout",
        "overlay_um = -aligned_tick_index * vernier_step_um",
        "M1 ticks at pitch P, M2 ticks at P + step; a rightward M2 "
        "displacement δ aligns tick −δ/step, so the aligned pair's index "
        "from the centre, times the step and negated, is the overlay error.",
    ),
    Equation(
        "Vernier range and resolution",
        "range_um = ±(ticks − 1)/2 * step; resolution_um = step",
        "The scale resolves one step; the range is set by the tick count.",
    ),
    Equation(
        "Dose-matrix CD (positive-resist linear model)",
        "size_um = dose_base_um * relative_dose",
        "Developed CD grows linearly with relative dose over the matrix "
        "window; the column whose CD matches the drawn target is the "
        "correct dose.",
    ),
    Equation(
        "Junction area scaling",
        "area_um2 = side_um^2; R ∝ 1/area",
        "Junction resistance scales with inverse area over the sweep range; "
        "a square that falls off the scaling is below the process floor.",
    ),
)

_LIMITATIONS = (
    "All estimates are analytical, derived from the drawn parameters. "
    "No measurement is simulated and no process parameter is inferred "
    "here — the structure must be fabricated and read.",
    "The dose-matrix model is a positive-resist linear reading aid, not "
    "a resist model; a negative resist inverts the sign.",
    "The junction resistance scaling (R ∝ 1/area) holds only outside the "
    "pinhole/short regime; SEM area is the ground truth for size.",
    "The vernier reading assumes both scales are on flat field (no "
    "step-height distortion) and the M1 pitch is exact.",
)


def research_process_test_structure(
    target: dict[str, float], parameters: dict[str, Any], tech: Technology
) -> ResearchReport:
    kind = str(parameters.get("kind", "vernier"))
    estimates: dict[str, Any] = {"kind": kind}

    if kind == "vernier":
        ticks = int(parameters.get("vernier_ticks", 11))
        step = float(parameters.get("vernier_step_um", 0.1))
        estimates.update(
            {
                "vernier_pitch_um": float(parameters.get("vernier_pitch_um", 10.0)),
                "vernier_step_um": step,
                "vernier_ticks": ticks,
                "resolution_um": step,
                "range_um": round((ticks - 1) / 2.0 * step, 4),
            }
        )
    elif kind == "dose_matrix":
        columns = int(parameters.get("dose_columns", 5))
        base = float(parameters.get("dose_base_um", 10.0))
        start = float(parameters.get("dose_start", 0.8))
        step = float(parameters.get("dose_step", 0.1))
        doses = [round(start + i * step, 4) for i in range(columns)]
        estimates.update(
            {
                "doses": doses,
                "sizes_um": [round(base * d, 4) for d in doses],
                "dose_base_um": base,
                "cd_slope_um_per_unit_dose": base,
            }
        )
    elif kind == "spacing_sweep":
        count = int(parameters.get("sweep_count", 8))
        start = float(parameters.get("sweep_gap_start_um", 0.5))
        step = float(parameters.get("sweep_gap_step_um", 0.5))
        gaps = [round(start + i * step, 4) for i in range(count)]
        estimates.update(
            {
                "gaps_um": gaps,
                "min_gap_um": gaps[0],
                "max_gap_um": gaps[-1],
                "line_width_um": float(parameters.get("sweep_line_width_um", 2.0)),
            }
        )
    elif kind == "junction_sweep":
        count = int(parameters.get("junction_count", 8))
        start = float(parameters.get("junction_start_um", 0.1))
        step = float(parameters.get("junction_step_um", 0.1))
        sides = [round(start + i * step, 4) for i in range(count)]
        estimates.update(
            {
                "sides_um": sides,
                "areas_um2": [round(s * s, 4) for s in sides],
                "min_area_um2": round(sides[0] ** 2, 4),
                "max_area_um2": round(sides[-1] ** 2, 4),
            }
        )
    else:
        raise ValueError(f"unknown test-structure kind {kind!r}")

    return ResearchReport(
        component="ProcessTestStructure",
        model_name="Test-structure range and resolution (analytical only)",
        physical_target=target,
        equations=_EQUATIONS,
        assumptions=(
            "The drawn parameters are exact; the structure measures the process, not the drawing.",
            "The reading rule for this kind is the one in the generator "
            "metadata (measures / how_to_read / assumptions).",
        ),
        references=_REFERENCES,
        analytical_estimates=estimates,
        design_notes=(
            "A test structure without a stated reading rule is decoration: "
            "the range and resolution above are what the pattern can "
            "resolve, and anything outside them needs a re-centred matrix.",
            "Choose the sweep to bracket the unknown: the vernier range "
            "must exceed the expected overlay, the dose matrix must "
            "bracket the correct dose, and the junction sweep must bracket "
            "the profile's junction-area floor.",
        ),
        limitations=_LIMITATIONS,
        simulation_recommendation={
            "measurement": "Fabricate and read (SEM/optical inspection, "
            "resistance): no solver validates a test structure.",
        },
    )
