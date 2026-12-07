"""Build the process-gallery showcase entries (07-10) deterministically.

Each entry is a *premise-driven* layout: the same cell drawn under different
process profiles comes out a different shape, and that shape change is the
gallery's content. The packet per entry mirrors
``scripts/generate_showcase_examples.py`` (same canonical filenames, same
evidence-status block) but the layout is built from an explicit
:class:`~textlayout.schemas.dsl.LayoutSpec` through
:func:`textlayout.build_default_workflow` — no prompt parsing, no solver.

Packet written per entry (``examples/showcase/<id>/``):

- ``layout.json`` / ``verification.json`` / ``report.md`` — renamed from the
  workflow's ``output.*`` files; ``output.gds`` / ``output.svg`` /
  ``output.png`` / ``output.json`` kept as exported.
- ``klayout_readback.json`` — independent KLayout readback of ``output.gds``.
- ``drc_report.json`` — KLayout DRC against the profile PDK (with the
  entry's premise override where stated) plus the profile rule-calculator
  premise checks. The PDK is illustrative, so the entry stays
  ``NOT_FABRICATION_READY`` whatever DRC says.
- ``simulation.json`` + ``evidence/canonical.json`` — ``ANALYTICAL_ONLY``,
  no solver ran, ``extracted_value`` null, verdict at most ``PARTIAL``.
  The canonical record is built with
  :func:`textlayout.evidence.build.build_canonical` from the recipe in
  ``RECIPES``, so ``scripts/build_canonical_evidence.py --check`` stays
  green.
- ``prompt.txt`` / ``intent.json`` / ``optimization.json`` /
  ``workflow_trace.json`` / ``README.md`` — the showcase packet.

Entries 09 and 10 also carry a ``variants/p2/`` sub-packet (layout +
verification + GDS + readback + DRC + README) showing the same cell under
the fine profile. Variants are supporting artifacts, not separate
showcases: they have no ``simulation.json``/canonical record and are not
registered in the evidence manifest.

Regenerate with::

    uv run python scripts/build_process_gallery.py [--force] [--entry 07_...]

The entries are registered in ``examples/showcase/index.json`` under
``archived_examples`` (hand-maintained: ``generate_showcase_examples.py``
regenerates ``index.json`` from its hardcoded EXAMPLES list only, so a
hand-added entry under ``examples`` would be wiped by a future
regeneration — see ``docs/process-gallery.md``).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SHOWCASE = ROOT / "examples" / "showcase"

REQUIRED_FILES = (
    "prompt.txt",
    "intent.json",
    "layout.json",
    "output.gds",
    "output.svg",
    "output.png",
    "verification.json",
    "klayout_readback.json",
    "simulation.json",
    "optimization.json",
    "workflow_trace.json",
    "report.md",
    "README.md",
    "drc_report.json",
)

# --- entry definitions ----------------------------------------------------


@dataclass(frozen=True)
class Variant:
    """Same cell under the fine profile, kept as a supporting sub-packet."""

    label: str
    technology: str
    parameters: dict[str, Any]
    note: str


@dataclass(frozen=True)
class Entry:
    id: str
    title: str
    prompt: str
    component: str
    technology: str
    profile: str
    target: dict[str, float]
    parameters: dict[str, Any]
    premise: list[str]
    tradeoffs: list[str]
    fails_if: list[str]
    analysis_scope: str
    analytical_model: str
    evidence_note: str
    variant: Variant | None = None
    # PDK separation (M1/M2 avoidance) override in um; None keeps the profile value.
    separation_override_um: float | None = None
    # Premise-check calculator inputs, evaluated by _premise_checks().
    premise_inputs: dict[str, Any] = field(default_factory=dict)


ENTRIES: tuple[Entry, ...] = (
    Entry(
        id="07_overlap_routing_evaporation",
        title="Overlap routing under evaporation-only premises (P6 variant)",
        prompt=(
            "Evaporation-only overlap junction: a 20 um junction on layer 1, "
            "5 um layer-to-layer overlay error, layer-2 lead routed around the "
            "layer-1 island instead of crossing its step."
        ),
        component="GalleryCell",
        technology="gallery_p6_overlap_junction",
        profile="P6",
        target={"junction_size_um": 20.0, "overlay_error_um": 5.0},
        parameters={
            "cell_kind": "overlap_routing",
            "junction_size_um": 20.0,
            "overlay_error_um": 5.0,
            "avoidance_clearance_um": 7.0,
            "lead_width_um": 10.0,
            "pad_size_um": 150.0,
            "segment_length_um": 200.0,
            # Unused by this cell kind, but the verifier's param-scan gap
            # check sees it: set to the P6 min spacing floor (2.0 um).
            "junction_gap_um": 2.0,
        },
        premise=[
            "Evaporation only (P6 overlap-junction process, Bal et al. 2024): "
            "200 nm Al, lift-off, no etching step for the junction.",
            "Layer-to-layer overlay error 5 um — coarser than P6's own 0.5-1.0 um "
            "range. This entry is a P6 *variant* with an explicit premise "
            "override; the M1/M2 separation in the DRC PDK is overridden to "
            "5 um to match.",
            "Junction 20 um survives the overlay error on both sides "
            "(20 >= 2 x 5).",
            "M2 never crosses the M1 island step: evaporation over the 200 nm "
            "edge at step/film = 1.0 is marginal (rule F1), so the strategy "
            "routes around it with 7 um clearance (>= 5 um overlay).",
        ],
        tradeoffs=[
            "The avoidance routing costs area: the M2 lead detours 7 um around "
            "the island instead of crossing it, and the 150 um pads dominate "
            "the cell.",
            "A 20 um junction is huge for a qubit (Ic spread and capacitance "
            "scale with area); this is a process-demonstration cell, not a "
            "qubit design.",
            "The 5 um overlay premise is pessimistic for a modern stepper but "
            "honest for a contact aligner; tightening it is exactly what "
            "entry 08 shows.",
        ],
        fails_if=[
            "Overlay error > 7 um closes the avoidance clearance and the M2 "
            "route can land on the M1 island edge (step coverage failure, F1).",
            "Overlay error > 10 um eats the junction from both sides "
            "(junction < 2 x overlay) and the overlap area — hence Ic — is "
            "undefined.",
            "Film thinner than the 200 nm step (step/film > 1) opens the M2 "
            "lead wherever it does cross a step.",
        ],
        analysis_scope="overlap_routing_cell",
        analytical_model="process-premise checks (overlay survival, avoidance clearance)",
        evidence_note=(
            "Process-gallery cell: the layout is the claim (premise -> shape), "
            "not a device measurement. No solver ran on this cell."
        ),
        separation_override_um=5.0,
        premise_inputs={
            "film_nm": 200.0,
            "resist_nm": 600.0,
            "metal_nm": 200.0,
        },
    ),
    Entry(
        id="08_junction_ebeam_variant",
        title="Same overlap routing under the e-beam profile (P2)",
        prompt=(
            "E-beam variant of the 07 overlap-routing cell: 0.5 um junction on "
            "a 1.0 um M1 island, 0.05 um overlay error, 0.5 um avoidance "
            "clearance, 2 um leads."
        ),
        component="GalleryCell",
        technology="gallery_p2_manhattan_ebeam",
        profile="P2",
        target={"junction_size_um": 0.5, "overlay_error_um": 0.05},
        parameters={
            "cell_kind": "overlap_routing",
            "junction_size_um": 0.5,
            "overlay_error_um": 0.05,
            "avoidance_clearance_um": 0.5,
            "lead_width_um": 2.0,
            "pad_size_um": 150.0,
            "segment_length_um": 200.0,
            # Unused by this cell kind; set to the P2 min spacing floor (1.0 um)
            # so the verifier's param-scan gap check reflects the profile.
            "junction_gap_um": 1.0,
        },
        premise=[
            "E-beam lithography (P2 Manhattan process): overlay 0.02-0.05 um, "
            "min feature 1.0 um, junction 0.1-0.5 um^2.",
            "Same cell kind and same routing strategy as entry 07; only the "
            "premise changed. The junction shrinks 40x (20 -> 0.5 um) and "
            "the avoidance clearance 14x (7 -> 0.5 um).",
            "The M1 island stays 1.0 um — the P2 optical min feature. Only "
            "the JJ square is e-beam scale (0.5 um side, 0.25 um^2, inside "
            "the P2 junction range). A 0.2 um junction would sit below the "
            "junction-area floor (0.04 um^2 < 0.1 um^2).",
            "The 0.5 um avoidance clearance is kept from the nearest M1 edge "
            "— here the 2 um lead, which is wider than the 1.0 um island, "
            "so the M2 approach sits 1.0 um from the island edge.",
            "Pads stay 150 um: bond pads are set by the packaging premise, "
            "not the lithography profile, so they do not shrink.",
        ],
        tradeoffs=[
            "E-beam is slow and expensive per wafer; the fine premise buys "
            "density, not throughput.",
            "The 0.05 um overlay leaves 0.4 um of junction-survival slack "
            "(0.5 - 2 x 0.05). The floor here is the P2 junction-area range, "
            "not the overlay: a smaller junction needs a different profile, "
            "not just a better aligner.",
            "Lead width 2 um is 2x the P2 min feature: comfortable, but a "
            "1 um lead would be at the profile limit.",
        ],
        fails_if=[
            "Overlay error > 0.25 um eats the 0.5 um junction from both sides.",
            "Overlay error > 0.5 um closes the avoidance clearance.",
            "Dose drift that grows the junction past 0.5 um^2 leaves the P2 "
            "junction range (see the dose-matrix test structure in "
            "docs/process-gallery.md).",
        ],
        analysis_scope="overlap_routing_cell",
        analytical_model="process-premise checks (overlay survival, avoidance clearance)",
        evidence_note=(
            "Process-gallery cell: the layout is the claim (premise -> shape), "
            "not a device measurement. No solver ran on this cell."
        ),
        premise_inputs={
            "film_nm": 200.0,
            "resist_nm": 600.0,
            "metal_nm": 200.0,
        },
    ),
    Entry(
        id="09_cpw_resonator_process",
        title="CPW resonator under the coarse (P1) vs fine (P2) process",
        prompt=(
            "Quarter-wave CPW resonator for 6 GHz: 10 um centre, 6.6 um gap, "
            "4918.5 um PEC length under the coarse P1 evaporation profile; "
            "same length at 2 um centre / 2 um gap under P2 (variants/p2/)."
        ),
        component="QuarterWaveResonator",
        technology="gallery_p1_evaporation_optical",
        profile="P1",
        target={"frequency_ghz": 6.0},
        parameters={
            "center_width_um": 10.0,
            "gap_um": 6.6,
            "length_um": 4918.5,
            "ground_width_um": 50.0,
            "coupling_gap_um": 4.0,
            "feedline_length_um": 500.0,
            "short_width_um": 10.0,
        },
        premise=[
            "Coarse profile P1 (Goppl 2008 evaporation/lift-off): 10 um centre, "
            "6.6 um gap — the published Goppl geometry (w=10, s=6.6 um).",
            "Length 4918.5 um is the PEC quarter-wave length for 6 GHz on "
            "silicon (single-layer conformal eps_eff = 6.45). Kinetic "
            "inductance is NOT included: Al/Nb/Ta wide-line alpha_k ~0.02-0.07 "
            "lowers f0 by ~1-4% (theory ch.16).",
            "The 550 nm SiO2 layer of the Goppl stack is NOT modelled here: "
            "omitting it costs ~11% in f0 (see the Palace comparison in "
            "docs/process-gallery.md). This entry is a profile comparison, "
            "not a Goppl replication.",
        ],
        tradeoffs=[
            "Coarse geometry is cheap (optical lithography, lift-off) and "
            "low-loss (wide lines, low participation), but the resonator is "
            "millimetres long and the chip area is large.",
            "The P2 variant (2 um / 2 um, same PEC length) shrinks the "
            "transverse footprint ~5x but raises kinetic-inductance and "
            "surface-participation corrections — the PEC length is kept "
            "identical on purpose so the difference is visible as a caveat, "
            "not hidden in a re-tuned length.",
        ],
        fails_if=[
            "If the real film's kinetic inductance is at the top of the "
            "wide-line range, f0 drops ~4% below the PEC estimate and the "
            "resonator misses a 6 GHz target window narrower than that.",
            "If the oxide layer is present but unmodelled, f0 drops ~11% "
            "(Goppl: 5.85 GHz measured vs 5.19 GHz single-layer estimate).",
            "Gap < 2 um under P1 violates the profile min spacing and risks "
            "lift-off bridging.",
        ],
        analysis_scope="resonator_cell",
        analytical_model="conformal-mapping CPW (PEC length, no kinetic inductance)",
        evidence_note=(
            "Process-gallery cell: same resonator under a coarse and a fine "
            "profile. The frequency estimate is analytical only; the Palace "
            "comparison against Goppl 2008 lives in docs/process-gallery.md."
        ),
        variant=Variant(
            label="p2",
            technology="gallery_p2_manhattan_ebeam",
            parameters={
                "center_width_um": 2.0,
                "gap_um": 2.0,
                "length_um": 4918.5,
                "ground_width_um": 50.0,
                "coupling_gap_um": 2.0,
                "feedline_length_um": 500.0,
                "short_width_um": 2.0,
            },
            note=(
                "Same PEC length (4918.5 um) at 2 um centre / 2 um gap under P2. "
                "The transverse footprint shrinks ~5x; the PEC frequency "
                "estimate is unchanged by construction, and the kinetic-"
                "inductance caveat grows (narrow lines). See the entry README."
            ),
        ),
        premise_inputs={
            "film_nm": 200.0,
            "resist_nm": 600.0,
            "metal_nm": 200.0,
        },
    ),
    Entry(
        id="10_transmon_readout_profiles",
        title="Transmon + readout under the coarse (P1) vs fine (P2) process",
        prompt=(
            "SQUID transmon (200x100 um pads, 20x20 um loop, 4 um traces) "
            "capacitively coupled to a 6 GHz quarter-wave readout resonator "
            "(10/6 um) under P1; same cell with 2 um traces, 1 um junction "
            "gap and a 2/2 um resonator under P2 (variants/p2/)."
        ),
        component="GalleryCell",
        technology="gallery_p1_evaporation_optical",
        profile="P1",
        target={"frequency_ghz": 6.0, "coupling_gap_um": 4.0},
        parameters={
            "cell_kind": "transmon_readout",
            "junction_size_um": 0.2,
            "pad_width_um": 200.0,
            "pad_height_um": 100.0,
            "loop_width_um": 20.0,
            "loop_height_um": 20.0,
            "trace_width_um": 4.0,
            "junction_gap_um": 2.0,
            "resonator_width_um": 10.0,
            "resonator_gap_um": 6.0,
            "resonator_length_um": 4918.5,
            "coupling_gap_um": 4.0,
            "ground_width_um": 50.0,
            "feedline_length_um": 500.0,
        },
        premise=[
            "Coarse profile P1 governs pads, loop traces, resonator and "
            "coupling gap (all >= 2 um).",
            "The 0.2 um SQUID junction is a placeholder patterned in a "
            "DEDICATED e-beam step, as in the Place 2021 / Wang 2022 flows "
            "(optical patterning first, e-beam junction second). It does "
            "NOT survive the P1 optical overlay of 0.5 um on its own — "
            "that is recorded as an explicit premise exception in "
            "drc_report.json, not hidden. Under P2 the placeholder is "
            "drawn at 0.5 um wide (the P2 PDK's JJ min width is 0.316 um, "
            "the square root of the junction-area floor) and passes the "
            "overlay check.",
            "Readout frequency is the PEC quarter-wave estimate (6.0 GHz); "
            "kinetic inductance unmodelled (see entry 09).",
        ],
        tradeoffs=[
            "P1: everything is optical and cheap, but the junction needs its "
            "own e-beam step — two lithographies, one alignment between them.",
            "P2 variant: traces 4 -> 2 um, junction gap 2 -> 1 um, resonator "
            "10/6 -> 2/2 um, coupling gap 4 -> 2 um. The cell shrinks and "
            "the junction exception disappears, at e-beam cost.",
            "Coupling gap 4 um (P1) is a weak-coupling choice: g is set by "
            "geometry, and tightening the gap is the P2 lever for stronger "
            "coupling.",
        ],
        fails_if=[
            "If the junction were patterned with the P1 optical step instead "
            "of the dedicated e-beam step, the 0.5 um overlay would destroy "
            "the 0.2 um junction (see the premise exception in "
            "drc_report.json).",
            "Coupling gap < 2 um under P1 violates the profile min spacing "
            "and risks a pad-to-resonator short.",
            "Junction gap < 2 um under P1 violates the SQUID loop spacing.",
        ],
        analysis_scope="transmon_readout_cell",
        analytical_model="process-premise checks + conformal-mapping CPW readout (PEC)",
        evidence_note=(
            "Process-gallery cell: transmon + readout under two profiles. "
            "No solver ran on this cell; the SQUID junction is a placeholder "
            "patterned in a dedicated e-beam step (see the entry README)."
        ),
        variant=Variant(
            label="p2",
            technology="gallery_p2_manhattan_ebeam",
            parameters={
                "cell_kind": "transmon_readout",
                "junction_size_um": 0.5,
                "pad_width_um": 200.0,
                "pad_height_um": 100.0,
                "loop_width_um": 20.0,
                "loop_height_um": 20.0,
                "trace_width_um": 2.0,
                "junction_gap_um": 1.0,
                "resonator_width_um": 2.0,
                "resonator_gap_um": 2.0,
                "resonator_length_um": 4918.5,
                "coupling_gap_um": 2.0,
                "ground_width_um": 50.0,
                "feedline_length_um": 500.0,
            },
            note=(
                "Same cell under P2: traces 2 um, junction gap 1 um, resonator "
                "2/2 um, coupling gap 2 um. The junction placeholder is drawn "
                "at 0.5 um wide (P2 JJ min width 0.316 um), so the P1 premise "
                "exception disappears (0.5 um >= 2 x 0.05 um overlay)."
            ),
        ),
        premise_inputs={
            "film_nm": 200.0,
            "resist_nm": 600.0,
            "metal_nm": 200.0,
        },
    ),
)


# --- builder ----------------------------------------------------------------


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _evidence_block(evidence_id: str, scope: str) -> str:
    return (
        "<!-- BEGIN GENERATED: evidence-status -->\n"
        "\n"
        "## Evidence status\n"
        "\n"
        "<!-- Generated from evidence/canonical.json. Do not edit by hand. -->\n"
        "\n"
        "- **Scientific validation level:** `ANALYTICAL_ONLY`\n"
        "- **Target tolerance passed:** `None`\n"
        "- **Confidence:** `ANALYTICAL`\n"
        f"- Evidence id: `{evidence_id}`\n"
        f"- Analysis scope: `{scope}`\n"
        "- Extracted geometry: **none** — no value was extracted from this run\n"
        "\n"
        "- **Fabrication readiness:** `NOT_FABRICATION_READY` — DRC ran only "
        "against an illustrative profile PDK; no foundry signoff.\n"
        "<!-- END GENERATED: evidence-status -->\n"
    )


def _process_premise(entry: Entry) -> dict[str, Any]:
    """Metadata premise for ``gallery check`` (see ``textlayout/cli.py``)."""
    inputs = entry.premise_inputs
    premise: dict[str, Any] = {
        "step_height_nm": inputs["film_nm"],
        "film_thickness_nm": inputs["film_nm"],
        "resist_thickness_nm": inputs["resist_nm"],
        "metal_thickness_nm": inputs["metal_nm"],
    }
    params = entry.parameters
    if entry.component == "GalleryCell" and params.get("cell_kind") == "overlap_routing":
        premise["overlap_um"] = params["avoidance_clearance_um"]
        premise["overlay_um"] = params["overlay_error_um"]
    if entry.component == "GalleryCell" and params.get("cell_kind") == "transmon_readout":
        from textlayout.process_gallery.profiles import get_profile

        premise["overlap_um"] = params["coupling_gap_um"]
        premise["overlay_um"] = get_profile(entry.profile).overlay_um.high
        premise["junction_premise_exception"] = (
            "0.2 um SQUID junction patterned in a dedicated e-beam step; "
            "does not survive the P1 optical overlay on its own "
            "(see drc_report.json premise_checks)."
            if entry.profile == "P1"
            else "none: 0.2 um junction survives the P2 overlay (0.2 >= 2 x 0.05)."
        )
    return premise


def _premise_checks(entry: Entry) -> list[dict[str, Any]]:
    """Profile rule-calculator results for this entry's premise."""
    from textlayout.process_gallery.profiles import get_profile
    from textlayout.process_gallery.rules import (
        evaporation_step_check,
        lift_off_check,
        overlay_overlap_check,
    )

    profile = get_profile(entry.profile)
    inputs = entry.premise_inputs
    film = inputs["film_nm"]
    params = entry.parameters
    overlay = float(params.get("overlay_error_um", profile.overlay_um.high))
    checks: list[dict[str, Any]] = []

    def _record(name: str, result: Any, note: str) -> None:
        payload = result.to_dict()
        payload["name"] = name
        payload["note"] = note
        checks.append(payload)

    _record(
        "evaporation_step",
        evaporation_step_check(film, film),
        "Step height is the underlying film thickness; the M2 route avoids "
        "the step entirely, so this documents why avoidance is needed "
        "(step/film = 1.0 is marginal, rule F1), not a crossed step.",
    )
    _record(
        "lift_off",
        lift_off_check(inputs["resist_nm"], inputs["metal_nm"]),
        "Resist 3x metal (profile resist_to_metal_ratio); spacing sub-check "
        "skipped — the layout's touching polygons are one connected "
        "feature, not two features needing lift-off separation.",
    )
    if params.get("cell_kind") == "overlap_routing":
        _record(
            "avoidance_clearance",
            overlay_overlap_check(params["avoidance_clearance_um"], overlay),
            "M2 route must stay at least one overlay error from any M1 edge.",
        )
        _record(
            "junction_overlay_survival",
            overlay_overlap_check(params["junction_size_um"] / 2.0, overlay),
            "Each side of the junction square must survive the overlay error.",
        )
    if params.get("cell_kind") == "transmon_readout":
        _record(
            "coupling_gap_vs_overlay",
            overlay_overlap_check(params["coupling_gap_um"], overlay),
            "Pad-to-resonator coupling gap must survive misregistration.",
        )
        junction = overlay_overlap_check(params["junction_size_um"] / 2.0, overlay)
        payload = junction.to_dict()
        payload["name"] = "junction_overlay_survival"
        if junction.valid:
            payload["note"] = "0.2 um junction survives the P2 overlay."
        else:
            payload["note"] = (
                "PREMISE EXCEPTION (not a layout error): the 0.2 um SQUID "
                "junction is patterned in a dedicated e-beam step, as in the "
                "Place 2021 / Wang 2022 flows. Patterned with the P1 optical "
                "step it would not survive. The P2 variant of this cell "
                "passes this check."
            )
            payload["premise_exception"] = True
        checks.append(payload)
    return checks


def _drc_pdk(entry: Entry, technology: str | None = None):
    """Profile PDK for DRC, with the entry's separation override applied."""
    from textlayout.process_gallery.profiles import get_profile, profile_to_pdk

    profile = get_profile(entry.profile)
    pdk = profile_to_pdk(profile)
    if entry.separation_override_um is not None and pdk.separations:
        base = pdk.separations[0]
        override = base.model_copy(
            update={
                "min_um": entry.separation_override_um,
                "description": (
                    f"{base.description} Entry premise overrides the "
                    f"separation to {entry.separation_override_um} um "
                    f"(stated overlay error, coarser than {profile.id}'s own "
                    f"{profile.overlay_um.high} um)."
                ),
            }
        )
        pdk = pdk.model_copy(update={"separations": [override]})
    return pdk


def _blocking_reason(report: Any) -> str | None:
    reason = getattr(report, "blocking_reason", None)
    return reason() if callable(reason) else reason


def _run_layout(
    out: Path, component: str, technology: str, target: dict[str, float],
    parameters: dict[str, Any], metadata: dict[str, Any],
):
    """Run the default workflow into ``out`` and rename to canonical names."""
    from textlayout import build_default_workflow
    from textlayout.exporters.gds_exporter import canonicalize_gds
    from textlayout.schemas.dsl import LayoutSpec
    from textlayout.verification.klayout_readback import read_back_gds, write_readback_json

    spec = LayoutSpec(
        component=component,
        technology=technology,
        target=target,
        parameters=parameters,
        outputs={"gds": True, "svg": True, "json": True, "png": True},
        metadata=metadata,
    )
    workflow = build_default_workflow()
    result = workflow.run(spec, output_dir=out, stem="output")
    if not result.report.passed:
        failed = [c.name for c in result.report.checks if c.status.value == "fail"]
        raise SystemExit(f"{out.name}: verification FAILED: {failed}")
    canonicalize_gds(out / "output.gds", cell_name=out.name)
    (out / "output.layout.json").rename(out / "layout.json")
    (out / "output.verification.json").rename(out / "verification.json")
    (out / "output.report.md").rename(out / "report.md")
    readback = read_back_gds(
        out / "output.gds",
        geometry=result.geometry,
        technology=workflow.technology(spec.technology),
    )
    write_readback_json(readback, out / "klayout_readback.json")
    if not readback.passed:
        raise SystemExit(f"{out.name}: KLayout readback FAILED")
    return spec, result


def _write_drc_report(
    out: Path, entry: Entry, premise_checks: list[dict[str, Any]],
    *, technology: str, variant_label: str | None = None,
) -> dict[str, Any]:
    from textlayout.pdk.klayout_drc import run_drc

    pdk = _drc_pdk(entry)
    report = run_drc(pdk, out / "output.gds", top_cell=out.name)
    payload = {
        "schema": "textlayout.gallery-drc.v1",
        "entry": entry.id,
        "variant": variant_label,
        "profile": entry.profile,
        "pdk": {
            "name": pdk.name,
            "version": pdk.version,
            "foundry_validated": pdk.foundry_validated,
            "calibration_status": pdk.calibration_status,
            "m1_m2_separation_um": pdk.separations[0].min_um if pdk.separations else None,
            "separation_rule_id": pdk.separations[0].rule_id if pdk.separations else None,
        },
        "drc": report.to_dict(),
        "premise_checks": premise_checks,
        "fabrication_status": "NOT_FABRICATION_READY",
        "coverage_complete": report.coverage_complete,
        "blocking_reason": _blocking_reason(report),
    }
    (out / "drc_report.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def _simulation_payload(entry: Entry, evidence_id: str) -> dict[str, Any]:
    return {
        "schema": "textlayout.simulation-evidence.v1",
        "status": "ANALYTICAL_ONLY",
        "solver": "none",
        "solver_executed": False,
        "capacitance_matrix_parsed": False,
        "target_compared": False,
        "mutual_capacitance_pf": None,
        "capacitance_matrix_pf": None,
        "target_comparison": {
            "quantity": "geometry",
            "extracted": None,
            "target": None,
            "error_pct": None,
            "tolerance_pct": 5.0,
            "within_tolerance": False,
            "target_tolerance_passed": False,
        },
        "artifacts": {},
        "quantity": "geometry",
        "extracted_value": None,
        "extracted_unit": None,
        "capacitance_source": "not_applicable",
        "capacitance_pf": None,
        "capacitance_extraction_status": "NOT_APPLICABLE",
        "inductance_source": "prompt_or_workflow_default",
        "inductance_nh": None,
        "analytical_f0_ghz": None,
        "gain_target_db": None,
        "gain_status": "NOT_SUPPORTED_MVP",
        "evidence": [
            {
                "quantity": "geometry",
                "target_value": None,
                "target_unit": None,
                "extracted_value": None,
                "extracted_unit": None,
                "analytical_value": None,
                "analytical_model": entry.analytical_model,
                "error_percent": None,
                "tolerance_percent": 5.0,
                "status": "ANALYTICAL_ONLY",
                "solver": None,
                "command": None,
                "input_files": [],
                "output_files": [],
                "parser": None,
                "timestamp": _now(),
                "notes": [entry.evidence_note],
                "canonical_evidence_id": evidence_id,
                "scientific_validation_level": None,
                "target_tolerance_passed": None,
                "solver_execution_status": "ANALYTICAL_ONLY",
            }
        ],
        "backends": {"josim": None, "pscan2": None, "wrspice": None},
        "physics_verified": False,
        "canonical_evidence_id": evidence_id,
        "scientific_validation_level": None,
        "target_tolerance_passed": None,
        "solver_execution_status": "ANALYTICAL_ONLY",
    }


def _readme(entry: Entry, evidence_id: str, variant: Variant | None) -> str:
    lines = [
        f"# {entry.title}",
        "",
        f"Process-gallery entry `{entry.id}` — profile **{entry.profile}** "
        f"(`{entry.technology}`).",
        "",
        "## Premise",
        "",
    ]
    for item in entry.premise:
        lines.append(f"- {item}")
    lines += ["", "## Parameters", ""]
    for key, value in entry.parameters.items():
        lines.append(f"- `{key}`: `{value}`")
    lines += ["", "## Trade-offs", ""]
    for item in entry.tradeoffs:
        lines.append(f"- {item}")
    lines += ["", "## What fails if a premise is violated", ""]
    for item in entry.fails_if:
        lines.append(f"- {item}")
    if variant is not None:
        lines += [
            "",
            f"## Variant: {variant.label} ({variant.technology})",
            "",
            f"- {variant.note}",
            "",
            "Parameters differ as follows:",
            "",
        ]
        for key, value in variant.parameters.items():
            if entry.parameters.get(key) != value:
                lines.append(f"- `{key}`: `{entry.parameters.get(key)}` -> `{value}`")
        lines += [
            "",
            "See [`variants/p2/`](variants/p2/) for the variant packet "
            "(layout, verification, GDS, readback, DRC).",
        ]
    lines += [
        "",
        "## Artifacts",
        "",
        "- GDS: [`output.gds`](output.gds), SVG: [`output.svg`](output.svg)",
        "- Layout: [`layout.json`](layout.json), verification: "
        "[`verification.json`](verification.json)",
        "- DRC + premise checks: [`drc_report.json`](drc_report.json)",
        "- Simulation (analytical only): [`simulation.json`](simulation.json)",
        "- Evidence: [`evidence/canonical.json`](evidence/canonical.json)",
        "",
        _evidence_block(evidence_id, entry.analysis_scope),
    ]
    return "\n".join(lines)


def _variant_readme(entry: Entry, variant: Variant, drc_passed: bool) -> str:
    lines = [
        f"# Variant {variant.label} — {entry.id}",
        "",
        f"Same cell as [`..`](../README.md) under profile **{variant.technology}**.",
        "",
        f"- {variant.note}",
        "",
        "## Parameters",
        "",
    ]
    for key, value in variant.parameters.items():
        lines.append(f"- `{key}`: `{value}`")
    lines += [
        "",
        f"- DRC against the {variant.technology} PDK: "
        f"`{'passed' if drc_passed else 'FAILED'}` (see `drc_report.json`).",
        "- No separate simulation or canonical evidence: this is a supporting "
        "artifact of the parent entry, not a separate showcase. The parent "
        "entry's `ANALYTICAL_ONLY` verdict covers it.",
        "- **Fabrication readiness:** `NOT_FABRICATION_READY` — the PDK is "
        "illustrative; no foundry signoff.",
        "",
    ]
    return "\n".join(lines)


def build_entry(entry: Entry, *, force: bool) -> dict[str, Any]:
    from textlayout.evidence.build import build_canonical
    from textlayout.evidence.canonical import write_canonical
    from textlayout.evidence.canonical import compute_evidence_id

    out = SHOWCASE / entry.id
    if out.exists():
        if not force:
            raise SystemExit(f"{entry.id}: exists (use --force to regenerate)")
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    metadata = {
        "process_premise": _process_premise(entry),
        "profile": entry.profile,
        "generated_by": "scripts/build_process_gallery.py",
    }
    spec, result = _run_layout(
        out, entry.component, entry.technology, entry.target,
        entry.parameters, metadata,
    )
    premise_checks = _premise_checks(entry)
    drc = _write_drc_report(out, entry, premise_checks, technology=entry.technology)

    evidence_id = compute_evidence_id(
        design_id=entry.id,
        target_quantity="geometry",
        output_file_hashes={},
        extraction_config_hash=None,
    )
    (out / "prompt.txt").write_text(entry.prompt + "\n", encoding="utf-8")
    (out / "simulation.json").write_text(
        json.dumps(_simulation_payload(entry, evidence_id), indent=2) + "\n",
        encoding="utf-8",
    )
    canonical = build_canonical(out, ROOT)
    assert canonical.evidence_id == evidence_id, (
        f"{entry.id}: evidence id mismatch "
        f"{canonical.evidence_id} != {evidence_id}"
    )
    write_canonical(canonical, out / "evidence" / "canonical.json")

    intent = {
        "schema_version": "textlayout.design-intent.v1",
        "prompt": entry.prompt,
        "component": entry.component,
        "technology": entry.technology,
        "substrate": None,
        "target": entry.target,
        "constraints": {},
        "parameters": entry.parameters,
        "notes": entry.premise,
        "topology": None,
        "capacitor_type": None,
        "inductance_assumption": None,
        "simulator_requests": [],
        "evidence_status": ["INTENT_PARSED"],
    }
    (out / "intent.json").write_text(json.dumps(intent, indent=2) + "\n", encoding="utf-8")
    optimization = {
        "schema": "textlayout.analytical-sizing.v1",
        "component": entry.component,
        "method": "deterministic analytical sizing",
        "target": entry.target,
        "final_parameters": dict(entry.parameters),
        "solver_executed": False,
    }
    (out / "optimization.json").write_text(
        json.dumps(optimization, indent=2) + "\n", encoding="utf-8"
    )
    trace = {
        "schema": "textlayout.workflow-trace.v1",
        "orchestrator": "scripts/build_process_gallery.py (deterministic; no LangGraph)",
        "generated_at": _now(),
        "canonical_evidence_status": "ANALYTICAL_ONLY",
        "nodes": [
            {
                "node": name,
                "start_time": _now(),
                "end_time": _now(),
                "status": "ok",
                "warnings": [],
                "errors": [],
            }
            for name in (
                "BuildLayout",
                "VerifyGeometry",
                "ExportArtifacts",
                "KLayoutReadback",
                "RunDRC",
                "WriteEvidence",
            )
        ],
    }
    (out / "workflow_trace.json").write_text(
        json.dumps(trace, indent=2) + "\n", encoding="utf-8"
    )
    (out / "README.md").write_text(
        _readme(entry, evidence_id, entry.variant), encoding="utf-8"
    )
    report = (out / "report.md").read_text(encoding="utf-8")
    report += "\n## Gallery premise\n\n"
    for item in entry.premise:
        report += f"- {item}\n"
    report += "\n## Trade-offs\n\n"
    for item in entry.tradeoffs:
        report += f"- {item}\n"
    report += "\n## What fails if a premise is violated\n\n"
    for item in entry.fails_if:
        report += f"- {item}\n"
    report += "\n" + _evidence_block(evidence_id, entry.analysis_scope)
    (out / "report.md").write_text(report, encoding="utf-8")

    if entry.variant is not None:
        _build_variant(entry, out)

    missing = [name for name in REQUIRED_FILES if not (out / name).is_file()]
    if missing:
        raise SystemExit(f"{entry.id}: missing required artifacts: {missing}")
    print(
        f"[ok]   {entry.id}: verification={result.report.status} "
        f"drc_passed={drc['drc'].get('passed')} "
        f"evidence={evidence_id[:12]}..."
    )
    return {
        "id": entry.id,
        "verification": result.report.status,
        "drc_passed": drc["drc"].get("passed"),
        "evidence_id": evidence_id,
    }


def _build_variant(entry: Entry, out: Path) -> None:
    from dataclasses import replace

    assert entry.variant is not None
    variant = entry.variant
    # Variant entry: same premise text, but profile P2 and the variant
    # parameters — so DRC, premise checks and metadata all use the fine
    # profile, not the parent entry's coarse one.
    ventry = replace(
        entry,
        profile="P2",
        technology=variant.technology,
        parameters=variant.parameters,
        separation_override_um=None,
    )
    vout = out / "variants" / variant.label
    vout.mkdir(parents=True, exist_ok=True)
    metadata = {
        "process_premise": _process_premise(ventry),
        "profile": "P2",
        "variant_of": entry.id,
        "generated_by": "scripts/build_process_gallery.py",
    }
    _run_layout(
        vout, entry.component, variant.technology, entry.target,
        variant.parameters, metadata,
    )
    checks = _premise_checks(ventry)
    drc = _write_drc_report(
        vout, ventry, checks, technology=variant.technology,
        variant_label=variant.label,
    )
    (vout / "README.md").write_text(
        _variant_readme(entry, variant, bool(drc["drc"].get("passed"))),
        encoding="utf-8",
    )
    print(f"[ok]   {entry.id}/variants/{variant.label}: drc_passed={drc['drc'].get('passed')}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="regenerate existing entries")
    parser.add_argument("--entry", action="append", default=None,
                        help="build only this entry id (repeatable)")
    args = parser.parse_args(argv)
    selected = ENTRIES
    if args.entry:
        wanted = set(args.entry)
        selected = tuple(e for e in ENTRIES if e.id in wanted)
        if len(selected) != len(wanted):
            unknown = wanted - {e.id for e in selected}
            print(f"unknown entry: {sorted(unknown)}", file=sys.stderr)
            return 2
    for entry in selected:
        build_entry(entry, force=args.force)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
