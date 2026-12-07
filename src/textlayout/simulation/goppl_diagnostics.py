"""Goppl CPW diagnostic ladder scaffolding (fix F5).

The Palace side of the Goppl diagnostic ladder needs large-DoF solves this
VM and the GitHub-Actions runner cannot complete (1.1M DoF full solve ~2 h,
scale 3.5 ~3 h+, runner time wall; local order-2 infeasible at ~7 GB), so
F5 is BLOCKED as a set of runs. What can be built without the big solves is
built here: the variant matrix (the exact ladder specification, with the
variants already executed filled in from the committed records), the
implied-epsilon-effective each variant's f0 corresponds to, and the
summary-table updater that records them in the gallery entry.

Implied epsilon-effective uses the straight-line lambda/2 model,
``eps_eff = (c / (2 * L * f0))^2``. It is a diagnostic, not a fit: the
paper's meander fold is undimensioned, so the value carries the same
second-order meander/end-effect caveat as the conformal number. It
reproduces the known anchors -- measured 5.8491 GHz -> eps_eff ~5.07
(paper's fitted 5.05), single-layer 5.1895 GHz -> ~6.44 (conformal 6.45),
Palace 4.2677 GHz -> ~9.52 (research note 9.5) -- which is the check that
the formula is the right one.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from textlayout.simulation.dielectric_stack import DielectricLayer

#: Speed of light in vacuum, m/s (exact, SI).
SPEED_OF_LIGHT_M_PER_S = 299_792_458.0

#: Goppl 2008 straight-line resonator length, um (JAP 104, 113904, Table I).
GOPPL_LENGTH_UM = 11_380.0

#: Goppl 2008 measured f0, GHz.
GOPPL_MEASURED_GHZ = 5.8491

#: Goppl 2008 paper FEM f0 (double-layer, eps_eff 5.22), GHz.
GOPPL_PAPER_SIM_GHZ = 5.753

#: F5(d)/F8 pass criterion: the two-layer run lands within this of measured.
TWO_LAYER_PASS_PERCENT = 2.0

#: The 550 nm thermal oxide, lossless in this model (no measured tan_delta
#: on file -- see dielectric_stack).
GOPPL_OXIDE_LAYER = DielectricLayer(epsilon_r=3.9, tan_delta=0.0, thickness_um=0.55)

#: The two-layer stack for F5(d)/F8: 500 um Si bulk + 550 nm SiO2 on top.
GOPPL_TWO_LAYER_STACK: tuple[DielectricLayer, ...] = (
    DielectricLayer(epsilon_r=11.6, tan_delta=0.0, thickness_um=500.0),
    GOPPL_OXIDE_LAYER,
)


def implied_eps_eff(f0_ghz: float, length_um: float = GOPPL_LENGTH_UM) -> float:
    """Implied epsilon-effective of a lambda/2 resonance at ``f0_ghz``.

    ``eps_eff = (c / (2 * L * f0))^2`` for a straight-line resonator of
    length ``length_um``. Raises on non-finite or non-positive inputs.
    """
    if not math.isfinite(f0_ghz) or f0_ghz <= 0:
        raise ValueError(f"f0_ghz must be finite and positive, got {f0_ghz!r}")
    if not math.isfinite(length_um) or length_um <= 0:
        raise ValueError(f"length_um must be finite and positive, got {length_um!r}")
    length_m = length_um * 1e-6
    return (SPEED_OF_LIGHT_M_PER_S / (2.0 * length_m * f0_ghz * 1e9)) ** 2


def error_vs_measured_pct(f0_ghz: float) -> float:
    """Error of ``f0_ghz`` against the measured 5.8491 GHz, in percent."""
    if not math.isfinite(f0_ghz) or f0_ghz <= 0:
        raise ValueError(f"f0_ghz must be finite and positive, got {f0_ghz!r}")
    return (f0_ghz - GOPPL_MEASURED_GHZ) / GOPPL_MEASURED_GHZ * 100.0


@dataclass(frozen=True)
class VariantSpec:
    """One rung of the F5 diagnostic ladder."""

    name: str
    #: Which F5 arm: "mesh_ladder" | "floor_bc" | "substrate_depth" | "two_layer".
    arm: str
    params: dict[str, str]
    f0_ghz: float | None = None
    #: "EXECUTED" | "BLOCKED" | "NOT_RUN".
    status: str = "NOT_RUN"
    note: str = ""


@dataclass(frozen=True)
class VariantRow:
    """One variant with its derived diagnostics (implied eps_eff, error)."""

    variant: VariantSpec
    implied_eps_eff: float | None = None
    error_vs_measured_pct: float | None = None


def f5_variant_matrix() -> list[VariantSpec]:
    """The exact F5 ladder specification, with executed variants filled in.

    Values marked EXECUTED are read verbatim from the committed gallery
    records (``simulation/gallery-paper-devices/goppl-cpw*/results.json`` and
    ``goppl-cpw/summary.md``); nothing here is a new result. BLOCKED /
    NOT_RUN rungs name what stops them, so the bigger machine can pick the
    ladder up without re-deriving it.
    """
    return [
        # (a) mesh ladder at fixed stack (single-layer Si, PEC floor, 500 um).
        VariantSpec(
            name="mesh scale 2.0",
            arm="mesh_ladder",
            params={"mesh_scale": "2.0", "edge_um": "4", "tetrahedra": "38857"},
            f0_ghz=4.674876651919,
            status="EXECUTED",
            note="single-layer Si, PEC floor, 500 um substrate",
        ),
        VariantSpec(
            name="mesh scale 1.0",
            arm="mesh_ladder",
            params={"mesh_scale": "1.0", "edge_um": "2", "tetrahedra": "225358"},
            f0_ghz=4.267734633683,
            status="EXECUTED",
            note="single-layer Si, PEC floor, 500 um substrate",
        ),
        VariantSpec(
            name="mesh scale finer than 1.0",
            arm="mesh_ladder",
            params={"mesh_scale": "<1.0", "edge_um": "<2"},
            status="BLOCKED",
            note=(
                "third rung of the ladder (GCI needs >=3 scales). BLOCKED: "
                "finer than scale 1.0 at order 1 already exceeds the runner "
                "time wall and the VM memory; exact scale set by the bigger "
                "machine. Note the executed pair converges DOWNWARD away from "
                "the 5.19 GHz single-layer value, so the ladder is diagnostic, "
                "not expected to close the gap on this stack."
            ),
        ),
        # (b) floor-BC variants at fixed stack/scale.
        VariantSpec(
            name="floor PEC (scale 1.0)",
            arm="floor_bc",
            params={"floor": "PEC", "mesh_scale": "1.0"},
            f0_ghz=4.267734633683,
            status="EXECUTED",
            note="same fundamental as the PMC variant to 4e-5 GHz",
        ),
        VariantSpec(
            name="floor PMC (scale 1.0)",
            arm="floor_bc",
            params={"floor": "PMC", "mesh_scale": "1.0"},
            f0_ghz=4.267686133121,
            status="EXECUTED",
            note="PEC floor does NOT load the mode (4.26773 vs 4.26769 GHz)",
        ),
        VariantSpec(
            name="floor open/absorbing",
            arm="floor_bc",
            params={"floor": "open/absorbing"},
            status="NOT_RUN",
            note="PEC and PMC agree, so an open floor is expected to agree too; run to close the arm",
        ),
        # (c) substrate-depth sweep at scale 2.0.
        VariantSpec(
            name="substrate 500 um (scale 2.0)",
            arm="substrate_depth",
            params={"substrate_um": "500", "mesh_scale": "2.0"},
            f0_ghz=4.674876651919,
            status="EXECUTED",
            note="baseline for the depth sweep",
        ),
        VariantSpec(
            name="substrate 2000 um (scale 2.0)",
            arm="substrate_depth",
            params={"substrate_um": "2000", "mesh_scale": "2.0"},
            f0_ghz=4.78989840498,
            status="EXECUTED",
            note="+2.5% vs 500 um: deepening helps, does not close the gap",
        ),
        VariantSpec(
            name="substrate semi-infinite approx.",
            arm="substrate_depth",
            params={"substrate_um": "semi-infinite"},
            status="BLOCKED",
            note=(
                "BLOCKED: the scale-1 deep run (441,543 tets) was OOM-killed "
                "on this VM; needs the bigger machine"
            ),
        ),
        # (d) two-layer stack (Si + 550 nm SiO2).
        VariantSpec(
            name="two-layer Si + 550 nm SiO2 (Palace)",
            arm="two_layer",
            params={"stack": "Si 500 um eps 11.6 + SiO2 0.55 um eps 3.9"},
            status="BLOCKED",
            note=(
                "BLOCKED with F5: a 0.55 um layer over an 11.38 mm device "
                "cannot be meshed at the CPW edge size without an explosion "
                "in element count; needs the bigger machine"
            ),
        ),
        VariantSpec(
            name="two-layer Si + 550 nm SiO2 (openEMS)",
            arm="two_layer",
            params={"stack": "Si 500 um eps 11.6 + SiO2 0.55 um eps 3.9"},
            status="BLOCKED",
            note=(
                "BLOCKED: openEMS/Octave/CSXCAD are not installed on this VM "
                "(textlayout doctor 2026-12-07: all MISSING); the stack input "
                "exists (F8) but no run can execute here"
            ),
        ),
    ]


def variant_rows(variants: list[VariantSpec]) -> list[VariantRow]:
    """Attach implied eps_eff and error-vs-measured to each executed variant."""
    rows: list[VariantRow] = []
    for variant in variants:
        if variant.f0_ghz is None:
            rows.append(VariantRow(variant=variant))
            continue
        rows.append(
            VariantRow(
                variant=variant,
                implied_eps_eff=implied_eps_eff(variant.f0_ghz),
                error_vs_measured_pct=error_vs_measured_pct(variant.f0_ghz),
            )
        )
    return rows


def assess_two_layer(
    f0_ghz: float, *, pass_percent: float = TWO_LAYER_PASS_PERCENT
) -> tuple[bool, float]:
    """(passes, error_pct) for a two-layer run against the F5(d)/F8 criterion.

    Passes when the two-layer f0 lands within ``pass_percent`` of the
    measured 5.8491 GHz. A failure is not a verdict on its own -- the
    residual must then be attributed to a named cause with its own test.
    """
    error = error_vs_measured_pct(f0_ghz)
    return abs(error) <= pass_percent, error


#: Markers delimiting the generated variant table inside summary.md; the
#: updater replaces only the text between them, never hand-written prose.
TABLE_BEGIN = "<!-- F5-VARIANT-TABLE:BEGIN -->"
TABLE_END = "<!-- F5-VARIANT-TABLE:END -->"


def render_variant_table(variants: list[VariantSpec]) -> str:
    """The variant matrix as a Markdown table (implied eps_eff included)."""
    lines = [
        "| Variant | Arm | f0 (GHz) | Implied eps_eff | Error vs measured | Status |",
        "|---|---|---|---|---|---|",
    ]
    for row in variant_rows(variants):
        variant = row.variant
        f0 = f"{variant.f0_ghz:.9f}" if variant.f0_ghz is not None else "--"
        eps = f"{row.implied_eps_eff:.2f}" if row.implied_eps_eff is not None else "--"
        err = (
            f"{row.error_vs_measured_pct:+.2f}%" if row.error_vs_measured_pct is not None else "--"
        )
        lines.append(
            f"| {variant.name} | {variant.arm} | {f0} | {eps} | {err} | {variant.status} |"
        )
    lines.append("")
    lines.append(
        "Implied eps_eff is the straight-line lambda/2 value "
        "`(c / (2 L f0))^2`, L = 11380 um; the paper's meander fold is "
        "undimensioned, so it carries the same second-order caveat as the "
        "conformal number."
    )
    return "\n".join(lines) + "\n"


def update_summary_variant_table(summary_text: str, variants: list[VariantSpec]) -> str:
    """Insert or replace the F5 variant table between its markers.

    If the markers are absent, the table block is appended. Hand-written
    prose outside the markers is never touched.
    """
    block = f"{TABLE_BEGIN}\n\n{render_variant_table(variants)}{TABLE_END}"
    if TABLE_BEGIN in summary_text and TABLE_END in summary_text:
        before, rest = summary_text.split(TABLE_BEGIN, 1)
        _, after = rest.split(TABLE_END, 1)
        return f"{before}{block}{after}"
    if not summary_text.endswith("\n"):
        summary_text += "\n"
    return f"{summary_text}\n{block}\n"


def f5_status_lines() -> list[str]:
    """The one-paragraph F5 BLOCKED record for the gallery summary."""
    return [
        "## F5 — Goppl diagnostic ladder: BLOCKED (2026-12-07)",
        "",
        "Status: **BLOCKED** — the Palace runs in arms (a)/(c)/(d) need",
        "large-DoF solves this VM and the GitHub-Actions runner cannot",
        "complete. Evidence (research note §1.3.1, parity Gap 1 log):",
        "",
        "- Per-system GMRES cost grows steeply with DoF: ~100 s/system at",
        "  606k DoF, ~160 s at 635k, ~360 s at 1.12M DoF. A full eig solve at",
        "  1.1M DoF needs ~2 h; scale 3.5 (~1.5M DoF) ~3 h+ — past the runner",
        "  time wall (Gap 1 runs 2–8 produced no frequencies).",
        "- Local order-2 solve infeasible on this VM: >8 min in preconditioner",
        "  setup at ~7 GB with no eigenpair (Gap 1 follow-up); the scale-1 deep",
        "  substrate run (441,543 tets) was OOM-killed here.",
        "- SQDMetal's converged point is 95.1M DoF on 105 CPUs; we are at ~1M",
        "  DoF on 1–4 CPUs. The durable fix is the bigger machine (user's",
        "  planned local Linux box or a larger runner), not more dispatches.",
        "",
        "Ladder specification (exact, runnable on the bigger machine):",
        "",
        "- (a) Mesh ladder at fixed stack (single-layer Si, PEC floor, 500 um):",
        "  scales 2.0, 1.0, and finer than 1.0 (edge < 2 um; exact scale set by",
        "  the bigger machine's memory). 3 scales, GCI < 0.5% (F3 gate).",
        "- (b) Floor-BC variants at fixed stack/scale: PEC (done, 4.26773 GHz),",
        "  PMC (done, 4.26769 GHz), open/absorbing (not run).",
        "- (c) Substrate-depth sweep at scale 2.0: 500 um (done, 4.6749 GHz),",
        "  2000 um (done, 4.7899 GHz), semi-infinite approximation (blocked,",
        "  scale-1 deep run OOM-killed).",
        "- (d) Two-layer stack Si 500 um (eps 11.6) + SiO2 0.55 um (eps 3.9):",
        "  Palace (blocked — 0.55 um layer over an 11.38 mm device explodes the",
        "  element count at CPW edge size) and openEMS (blocked — no openEMS on",
        "  this VM; F8 stack input exists, run pending a machine with openEMS).",
        "",
        "Pass criterion: the two-layer run lands within 2% of measured 5.8491 GHz,",
        "or the residual is attributed to a named cause with its own test. Until",
        "then the gallery entry carries `UNRESOLVED_SYSTEMATIC — do not quote`.",
        "Each variant's implied eps_eff is recorded in the table below.",
        "",
    ]
