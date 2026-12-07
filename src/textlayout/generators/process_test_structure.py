"""Process test-structure generator.

Each kind measures one unknown process parameter and ships with its
reading rule in ``Geometry.metadata`` (``measures`` / ``how_to_read`` /
``assumptions``). The geometry is plain rectangles on the process layers —
a test structure is a ruler, not a device — so the reading rule, not the
shape, is the deliverable.

Reading rules (summary; full text in metadata):

- ``vernier`` — two scales, M1 pitch P, M2 pitch P + step. The tick pair
  that lines up, counted from the centre, times ``step`` and negated is
  the overlay error: because the M2 pitch is P + step, a rightward M2
  displacement aligns a tick to the *left* of centre, so the sign of the
  aligned index is opposite to the displacement (see
  ``read_vernier_overlay_um``).
- ``dose_matrix`` — columns are dose steps; square size grows linearly
  with relative dose (positive-resist model, stated assumption). The
  column whose developed CD matches the drawn target is the correct dose.
- ``spacing_sweep`` — parallel lines with increasing gaps. The smallest
  gap with no bridging / no metal flags after lift-off is the minimum
  reliable spacing.
- ``junction_sweep`` — squares of increasing side. The smallest square
  that survives lift-off and measures (SEM / resistance) at target area
  is the minimum reliable junction.
"""

from __future__ import annotations

from pydantic import BaseModel

from textlayout.models import Geometry, Point, Polygon, Technology, rectangle
from textlayout.ports.generator import Generator
from textlayout.schemas.dsl.process_test_structure import ProcessTestStructureSpec

EXPLANATIONS: dict[str, dict[str, str]] = {
    "vernier": {
        "measures": (
            "Layer-to-layer overlay error between metal and metal2 "
            "(the registration error between two lithography steps)."
        ),
        "how_to_read": (
            "Find the tick pair (one M1 tick, one M2 tick) that lines up exactly. "
            "Count its position from the centre tick (0 at centre, + to the right, "
            "− to the left), multiply by vernier_step_um, and negate the result: "
            "that is the overlay error in µm. The negation is the reading, not a "
            "convention: the M2 pitch is P + step, so a rightward M2 displacement "
            "aligns a tick to the left of centre — e.g. a +0.2 µm shift with a "
            "0.1 µm step aligns tick −2, which reads +0.2 µm. If the centre pair "
            "lines up, overlay is below one step. Range is ±(ticks−1)/2 × step."
        ),
        "assumptions": (
            "M1 scale pitch is exact; M2 scale pitch is P + step by design; "
            "both scales are on flat field (no step-height distortion); "
            "reading is by optical/SEM inspection of tick alignment."
        ),
    },
    "dose_matrix": {
        "measures": "Exposure dose → developed critical dimension (CD), i.e. the correct dose for a target feature size.",
        "how_to_read": (
            "Measure each square's developed CD (SEM) and plot CD vs column dose. "
            "The column whose CD equals the drawn target (dose_base_um at dose 1.0) "
            "is the correct dose; the slope is the dose latitude. If no column "
            "matches, the dose window is outside the matrix — re-centre it."
        ),
        "assumptions": (
            "Positive-resist linear model: developed CD grows linearly with relative "
            "dose over this window; a negative resist inverts the sign. The model is "
            "a reading aid, not a resist model — the measurement is the CD, the "
            "matrix only organises it."
        ),
    },
    "spacing_sweep": {
        "measures": "Minimum reliable spacing between adjacent features (lift-off / etch limit).",
        "how_to_read": (
            "After lift-off (or etch), inspect the gaps in order of increasing size. "
            "The smallest gap with no bridging, no metal flags, and no merged lines "
            "is the minimum reliable spacing for this resist/metal combination. "
            "Anything smaller is not a design rule, whatever the lithography resolves."
        ),
        "assumptions": (
            "Lines are long enough that end effects do not dominate; inspection is "
            "by SEM after the full process (lift-off or etch), not after develop."
        ),
    },
    "junction_sweep": {
        "measures": "Minimum reliable junction size (area control + lift-off survival).",
        "how_to_read": (
            "After fabrication, measure each junction (SEM area and/or room-temperature "
            "resistance). The smallest square whose area is within tolerance of its "
            "drawn size — and whose resistance follows the area scaling — is the "
            "minimum reliable junction. Smaller squares that vanish, merge, or fall "
            "off the resistance scaling are below the process floor."
        ),
        "assumptions": (
            "Junction resistance scales with 1/area over this range (no pinhole/short "
            "regime); SEM area is the ground truth for size, resistance for barrier quality."
        ),
    },
}


def read_vernier_overlay_um(aligned_tick_index: int, vernier_step_um: float) -> float:
    """Return the overlay error (µm) for the aligned vernier tick index.

    The M2 scale pitch is P + step, so a rightward M2 displacement δ
    aligns tick −δ/step (to the left of centre); the reading is therefore
    the negated index times the step. The geometry is deliberately left
    with M2 at P + step — the sign lives in the reading rule, not in a
    reversed pitch difference — so the drawn scales and the documented
    rule agree (Codex review, PR #113 follow-up).
    """
    return -aligned_tick_index * vernier_step_um


def explain_test_structure(kind: str) -> dict[str, str]:
    """Return the measures/how-to-read/assumptions text for a kind."""
    try:
        return dict(EXPLANATIONS[kind])
    except KeyError:
        raise KeyError(f"unknown test-structure kind {kind!r}; have {sorted(EXPLANATIONS)}") from None


class ProcessTestStructureGenerator(Generator):
    """Generates one process test structure (vernier / dose matrix / spacing / junction sweep)."""

    name = "ProcessTestStructure"
    params_model = ProcessTestStructureSpec

    def generate(self, params: BaseModel, tech: Technology, origin: Point) -> Geometry:
        assert isinstance(params, ProcessTestStructureSpec)
        builders = {
            "vernier": self._vernier,
            "dose_matrix": self._dose_matrix,
            "spacing_sweep": self._spacing_sweep,
            "junction_sweep": self._junction_sweep,
        }
        geometry = builders[params.kind](params, origin)
        explanation = EXPLANATIONS[params.kind]
        metadata = dict(geometry.metadata)
        metadata.update(
            {
                "component": "ProcessTestStructure",
                "kind": params.kind,
                "measures": explanation["measures"],
                "how_to_read": explanation["how_to_read"],
                "assumptions": explanation["assumptions"],
                "min_ports": 0,
            }
        )
        return Geometry(
            name="ProcessTestStructure",
            polygons=geometry.polygons,
            ports=geometry.ports,
            metadata=metadata,
        )

    # --- vernier ---
    def _vernier(self, p: ProcessTestStructureSpec, origin: Point) -> Geometry:
        x0, y0 = origin
        half = p.vernier_ticks // 2
        tick_h = p.vernier_pitch_um * 2.0
        polys: list[Polygon] = []
        # M1 fixed scale: ticks at pitch P, centred.
        for i in range(-half, half + 1):
            cx = x0 + i * p.vernier_pitch_um
            polys.append(
                rectangle(p.metal, cx - p.vernier_line_um / 2.0, y0, cx + p.vernier_line_um / 2.0, y0 + tick_h)
            )
        # M2 moving scale: ticks at pitch P + step, centred, offset above.
        y1 = y0 + tick_h + p.vernier_pitch_um
        for i in range(-half, half + 1):
            cx = x0 + i * (p.vernier_pitch_um + p.vernier_step_um)
            polys.append(
                rectangle(p.metal2, cx - p.vernier_line_um / 2.0, y1, cx + p.vernier_line_um / 2.0, y1 + tick_h)
            )
        return Geometry(
            name="ProcessTestStructure",
            polygons=tuple(polys),
            ports=(),
            metadata={
                "vernier_pitch_um": p.vernier_pitch_um,
                "vernier_step_um": p.vernier_step_um,
                "vernier_ticks": p.vernier_ticks,
                "overlay_range_um": round(half * p.vernier_step_um, 4),
            },
        )

    # --- dose matrix ---
    def _dose_matrix(self, p: ProcessTestStructureSpec, origin: Point) -> Geometry:
        x0, y0 = origin
        polys: list[Polygon] = []
        doses: list[float] = []
        for col in range(p.dose_columns):
            dose = p.dose_start + col * p.dose_step
            doses.append(round(dose, 4))
            size = p.dose_base_um * dose
            for row in range(p.dose_rows):
                cx = x0 + col * p.dose_pitch_um
                cy = y0 + row * p.dose_pitch_um
                polys.append(
                    rectangle(p.metal, cx - size / 2.0, cy - size / 2.0, cx + size / 2.0, cy + size / 2.0)
                )
        return Geometry(
            name="ProcessTestStructure",
            polygons=tuple(polys),
            ports=(),
            metadata={
                "dose_columns": p.dose_columns,
                "dose_rows": p.dose_rows,
                "doses": doses,
                "dose_base_um": p.dose_base_um,
            },
        )

    # --- spacing sweep ---
    def _spacing_sweep(self, p: ProcessTestStructureSpec, origin: Point) -> Geometry:
        x0, y0 = origin
        polys: list[Polygon] = []
        gaps: list[float] = []
        x = x0
        for i in range(p.sweep_count):
            gap = p.sweep_gap_start_um + i * p.sweep_gap_step_um
            gaps.append(round(gap, 4))
            polys.append(rectangle(p.metal, x, y0, x + p.sweep_line_width_um, y0 + p.sweep_length_um))
            x += p.sweep_line_width_um + gap
        # Final line closes the last gap.
        polys.append(rectangle(p.metal, x, y0, x + p.sweep_line_width_um, y0 + p.sweep_length_um))
        return Geometry(
            name="ProcessTestStructure",
            polygons=tuple(polys),
            ports=(),
            metadata={"gaps_um": gaps, "line_width_um": p.sweep_line_width_um},
        )

    # --- junction sweep ---
    def _junction_sweep(self, p: ProcessTestStructureSpec, origin: Point) -> Geometry:
        x0, y0 = origin
        polys: list[Polygon] = []
        sizes: list[float] = []
        for i in range(p.junction_count):
            size = p.junction_start_um + i * p.junction_step_um
            sizes.append(round(size, 4))
            cx = x0 + i * p.junction_pitch_um
            polys.append(
                rectangle(p.junction_layer, cx - size / 2.0, y0 - size / 2.0, cx + size / 2.0, y0 + size / 2.0)
            )
        return Geometry(
            name="ProcessTestStructure",
            polygons=tuple(polys),
            ports=(),
            metadata={"junction_sizes_um": sizes},
        )
