"""Process-gallery cell generator.

Composes existing sub-generators (SQUID, quarter-wave resonator) or plain
rectangles into premise-driven cells. Like
:class:`textlayout.generators.test_structure.TestStructureGenerator`, the
geometry is deterministic and the metadata records the premise (profile,
overlay, junction size) and the sub-device bounding boxes, so a reader can
check the layout against the premise without re-running anything.
"""

from __future__ import annotations

from pydantic import BaseModel

from textlayout.generators.resonator import QuarterWaveResonatorGenerator
from textlayout.generators.squid import SQUIDGenerator
from textlayout.models import Geometry, Point, Polygon, Port, Technology, rectangle
from textlayout.ports.generator import Generator
from textlayout.schemas.dsl.gallery_cell import GalleryCellSpec
from textlayout.schemas.dsl.resonator import QuarterWaveResonatorSpec
from textlayout.schemas.dsl.squid import SQUIDSpec


class GalleryCellGenerator(Generator):
    """Generates one process-gallery cell (overlap routing or transmon+readout)."""

    name = "GalleryCell"
    params_model = GalleryCellSpec

    def generate(self, params: BaseModel, tech: Technology, origin: Point) -> Geometry:
        assert isinstance(params, GalleryCellSpec)  # narrowed by the engine; guards misuse
        if params.cell_kind == "overlap_routing":
            return self._overlap_routing(params, tech, origin)
        return self._transmon_readout(params, tech, origin)

    # --- overlap_routing -------------------------------------------------
    #
    # Layout (x right, y up), island centred on the origin:
    #
    #   M2 pad ── M2 lead ──┐
    #                       │  (turns toward the island, stops
    #   M1 island (JJ)      │   `avoidance_clearance_um` short of it)
    #   M1 lead ── M1 pad   │
    #
    # The M1 island carries the junction but is itself a *circuit* feature:
    # it cannot be narrower than the layer's min width (optical circuits
    # are 1 um under P2; only the junction is e-beam scale). The JJ square
    # stays junction-sized, so under a fine profile the cell is a small
    # e-beam junction on an optical-scale island.
    # The M2 route never crosses an M1 step: evaporation over the 200 nm
    # M1 island edge with a 200 nm M2 film is step/film = 1.0 (marginal,
    # rule F1), so the strategy routes around it. The junction itself is
    # the JJ-layer square coincident with the M1 island — an overlap
    # junction whose area survives the overlay error on both sides
    # (enforced by the spec validator).

    def _overlap_routing(
        self, params: GalleryCellSpec, tech: Technology, origin: Point
    ) -> Geometry:
        x0, y0 = origin
        j = params.junction_size_um
        clr = params.avoidance_clearance_um
        lead = params.lead_width_um
        pad = params.pad_size_um
        seg = params.segment_length_um
        m1, m2, jj = params.metal, params.metal2, params.junction_layer

        island = max(j, tech.min_width_for(m1))
        half_island = island / 2.0
        half_j = j / 2.0
        half_lead = lead / 2.0
        # Exact tech-aware bound behind the spec validator's premise check:
        # the full-width M2 pad starts at y0 + seg and spans x past the
        # island on both sides, so it clears the island only in y. A
        # shorter segment would put the pad over the M1 island step (F1)
        # while the metadata still claimed the avoidance clearance.
        if seg < half_island + clr:
            raise ValueError(
                "segment_length_um must be >= island_half_size_um + "
                "avoidance_clearance_um: the full-width M2 bond pad must "
                "start clear of the M1 island"
            )
        # The approach must clear every M1 edge it passes, not just the
        # island: under a fine profile the M1 lead below the island is
        # wider than the island itself, so it is the binding edge.
        # Both M2 x-coordinates include x0: translating the cell must
        # move the M2 route with the M1 island, or the avoidance
        # clearance is silently lost (Codex review, PR #113).
        m2_approach_x1 = x0 + max(half_island, half_lead) + clr
        # M2 vertical lead x-centre: clear of the island by `clr`, plus its own half width.
        m2_x = m2_approach_x1 + half_lead

        polygons: tuple[Polygon, ...] = (
            # M1 island (junction pad) + JJ square on top of it.
            rectangle(m1, x0 - half_island, y0 - half_island, x0 + half_island, y0 + half_island),
            rectangle(jj, x0 - half_j, y0 - half_j, x0 + half_j, y0 + half_j),
            # M1 lead down from the island to its bond pad.
            rectangle(m1, x0 - half_lead, y0 - half_island - seg, x0 + half_lead, y0 - half_island),
            rectangle(
                m1,
                x0 - pad / 2.0,
                y0 - half_island - seg - pad,
                x0 + pad / 2.0,
                y0 - half_island - seg,
            ),
            # M2 lead: vertical from its bond pad, then a horizontal approach
            # that stops `clr` short of the island — the avoidance strategy.
            # The bond pad is drawn at the full requested pad width (pad/2
            # on each side); only the connecting lead stays narrow. Drawing
            # the pad at the lead half-width (Codex review, PR #113
            # follow-up) made it a 10 x 150 um strip while the M2_PAD port
            # advertised a 150 um width.
            rectangle(m2, m2_x - half_lead, y0, m2_x + half_lead, y0 + seg),
            rectangle(
                m2,
                m2_x - pad / 2.0,
                y0 + seg,
                m2_x + pad / 2.0,
                y0 + seg + pad,
            ),
            rectangle(m2, m2_approach_x1, y0 - half_lead, m2_x + half_lead, y0 + half_lead),
        )
        ports = (
            Port("M1_PAD", (x0, y0 - half_island - seg - pad), pad, 270.0, m1),
            Port("M2_PAD", (m2_x, y0 + seg + pad), pad, 90.0, m2),
            Port("JJ", (x0, y0), j, 0.0, jj),
        )
        return Geometry(
            name="GalleryCell",
            polygons=polygons,
            ports=ports,
            metadata={
                "component": "GalleryCell",
                "cell_kind": "overlap_routing",
                "junction_size_um": j,
                "island_size_um": island,
                "overlay_error_um": params.overlay_error_um,
                "avoidance_clearance_um": clr,
                "m1_m2_min_separation_um": clr,
                "step_avoided": "M2 never crosses the M1 island step (F1)",
                "min_ports": 3,
                "analytical_estimate": False,
            },
        )

    # --- transmon_readout ------------------------------------------------
    #
    # A SQUID transmon (SQUID loop + its top/bottom pads as the shunt
    # capacitance) with a quarter-wave CPW readout resonator placed to its
    # right, the resonator's left ground edge `coupling_gap_um` from the
    # nearest pad edge. Sub-generators are composed exactly (no re-draw),
    # so the SQUID and resonator keep their own verified geometry.

    def _transmon_readout(
        self, params: GalleryCellSpec, tech: Technology, origin: Point
    ) -> Geometry:
        x0, y0 = origin
        squid_spec = SQUIDSpec(
            loop_inner_width_um=params.loop_width_um,
            loop_inner_height_um=params.loop_height_um,
            trace_width_um=params.trace_width_um,
            junction_gap_um=params.junction_gap_um,
            junction_width_um=params.junction_size_um,
            pad_width_um=params.pad_width_um,
            pad_height_um=params.pad_height_um,
            metal=params.metal,
            junction_layer=params.junction_layer,
        )
        squid = SQUIDGenerator().generate(squid_spec, tech, (x0, y0))

        # Resonator origin: its left ground outer edge sits coupling_gap_um
        # from the SQUID pad's right edge (pad right edge = pad_width/2).
        res_w = params.resonator_width_um
        res_gap = params.resonator_gap_um
        res_gw = params.ground_width_um
        res_ground_inner = res_w / 2.0 + res_gap
        res_x0 = (
            x0
            + params.pad_width_um / 2.0
            + params.coupling_gap_um
            + res_ground_inner
            + res_gw
        )
        res_y0 = y0 - params.resonator_length_um / 2.0
        res_spec = QuarterWaveResonatorSpec(
            center_width_um=res_w,
            gap_um=res_gap,
            length_um=params.resonator_length_um,
            ground_width_um=res_gw,
            coupling_gap_um=params.coupling_gap_um,
            feedline_length_um=params.feedline_length_um,
            metal=params.metal,
        )
        resonator = QuarterWaveResonatorGenerator().generate(res_spec, tech, (res_x0, res_y0))

        polygons = (*squid.polygons, *resonator.polygons)
        ports = (*squid.ports, *resonator.ports)
        return Geometry(
            name="GalleryCell",
            polygons=polygons,
            ports=ports,
            metadata={
                "component": "GalleryCell",
                "cell_kind": "transmon_readout",
                "junction_size_um": params.junction_size_um,
                "coupling_gap_um": params.coupling_gap_um,
                "resonator_length_um": params.resonator_length_um,
                "sub_devices": {
                    "squid": {
                        "polygon_start": 0,
                        "polygon_count": len(squid.polygons),
                        "bbox_um": [
                            x0 - params.loop_width_um / 2.0 - params.trace_width_um,
                            y0 - params.loop_height_um / 2.0 - params.trace_width_um - params.pad_height_um,
                            x0 + params.pad_width_um / 2.0,
                            y0 + params.loop_height_um / 2.0 + params.trace_width_um + params.pad_height_um,
                        ],
                    },
                    "resonator": {
                        "polygon_start": len(squid.polygons),
                        "polygon_count": len(resonator.polygons),
                        "bbox_um": [
                            res_x0 - res_ground_inner - res_gw,
                            res_y0,
                            res_x0 + res_ground_inner + res_gw,
                            res_y0 + params.resonator_length_um + params.coupling_gap_um + res_w,
                        ],
                    },
                },
                "min_ports": 2,
                "analytical_estimate": True,
                "analytical_quantity": "readout resonator frequency (quarter-wave, PEC)",
            },
        )
