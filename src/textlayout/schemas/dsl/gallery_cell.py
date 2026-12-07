"""Typed parameters for the process-gallery cell generator.

A gallery cell is a *premise-driven* layout: the same cell kind drawn under
different process profiles (different overlay, min feature, junction size)
comes out a different shape — that shape change is the gallery's content.
Two kinds exist today:

- ``overlap_routing`` — the user's evaporation-only example: a 20 µm
  overlap junction on layer 1 with a layer-2 lead that routes *around*
  the layer-1 island instead of crossing its step (forbidden combo F1).
  The e-beam variant of the same cell shrinks the junction to 0.5 µm on
  a 1.0 µm M1 island (the island is a circuit feature at the optical min
  feature; only the junction is e-beam scale) and the overlay error from
  5 µm to 0.05 µm, and the routing closes in.
- ``transmon_readout`` — a SQUID transmon (two pads shunted by a SQUID
  loop) capacitively coupled to a quarter-wave CPW readout resonator.
  Under a coarse profile the pads, loop traces, and resonator are wide;
  under a fine profile they shrink and the coupling gap tightens.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class GalleryCellSpec(BaseModel):
    """Parameters for one process-gallery cell."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cell_kind: Literal["overlap_routing", "transmon_readout"] = Field(
        description="Which gallery cell this layout is."
    )

    # --- overlap_routing ---
    junction_size_um: float = Field(
        default=20.0, gt=0, description="Junction square side (µm). 20 µm for the evaporation example, 0.5 µm for e-beam."
    )
    overlay_error_um: float = Field(
        default=5.0, gt=0, description="Premise layer-to-layer overlay error (µm). 5 µm for the coarse optical example."
    )
    avoidance_clearance_um: float = Field(
        default=7.0, gt=0,
        description="Clearance kept between the M2 route and any M1 edge it avoids (µm). Must be >= overlay_error_um.",
    )
    lead_width_um: float = Field(default=10.0, gt=0, description="M1/M2 lead width (µm).")
    pad_size_um: float = Field(default=150.0, gt=0, description="Bond pad side (µm).")
    segment_length_um: float = Field(default=200.0, gt=0, description="Lead length (µm).")

    # --- transmon_readout ---
    pad_width_um: float = Field(default=200.0, gt=0, description="Transmon pad width (µm).")
    pad_height_um: float = Field(default=100.0, gt=0, description="Transmon pad height (µm).")
    loop_width_um: float = Field(default=20.0, gt=0, description="SQUID loop inner width (µm).")
    loop_height_um: float = Field(default=20.0, gt=0, description="SQUID loop inner height (µm).")
    trace_width_um: float = Field(default=4.0, gt=0, description="SQUID loop trace width (µm).")
    junction_gap_um: float = Field(default=1.0, gt=0, description="SQUID junction gap (µm).")
    resonator_width_um: float = Field(default=10.0, gt=0, description="Readout resonator centre width (µm).")
    resonator_gap_um: float = Field(default=6.0, gt=0, description="Readout resonator gap (µm).")
    resonator_length_um: float = Field(default=4918.5, gt=0, description="Readout resonator length (µm).")
    coupling_gap_um: float = Field(default=4.0, gt=0, description="Gap between transmon pad and readout resonator (µm).")
    ground_width_um: float = Field(default=50.0, gt=0, description="Resonator ground width (µm).")
    feedline_length_um: float = Field(default=500.0, gt=0, description="Resonator feedline length (µm).")

    metal: str = Field(default="M1")
    metal2: str = Field(default="M2")
    junction_layer: str = Field(default="JJ")

    @model_validator(mode="after")
    def _premises_hold(self) -> GalleryCellSpec:
        if self.cell_kind == "overlap_routing":
            if self.avoidance_clearance_um < self.overlay_error_um:
                raise ValueError(
                    "avoidance_clearance_um must be >= overlay_error_um: "
                    "misregistration by the overlay error must not close the avoided gap"
                )
            if self.junction_size_um < 2 * self.overlay_error_um:
                raise ValueError(
                    "junction_size_um must be >= 2 * overlay_error_um: "
                    "the junction must survive misregistration on both sides"
                )
            # The M2 bond pad is drawn at the full pad width, so it spans
            # x well past the island: it clears the island only in y, by
            # starting segment_length_um above the origin. The pad must
            # start at least avoidance_clearance_um above the island top
            # (junction_size_um/2 is a lower bound on the island half-size;
            # the generator enforces the exact tech-aware bound). A shorter
            # segment would put the M2 pad over the M1 island step (F1),
            # contradicting the cell's stated avoidance (Codex review on
            # the PR #113 follow-up, PR #120).
            if self.segment_length_um < self.junction_size_um / 2.0 + self.avoidance_clearance_um:
                raise ValueError(
                    "segment_length_um must be >= junction_size_um/2 + "
                    "avoidance_clearance_um: the full-width M2 bond pad must "
                    "start clear of the M1 island"
                )
        if self.cell_kind == "transmon_readout":
            if self.junction_size_um > self.trace_width_um:
                raise ValueError("junction_size_um cannot exceed trace_width_um")
            if self.junction_gap_um >= self.loop_height_um:
                raise ValueError("junction_gap_um must be smaller than loop_height_um")
        return self
