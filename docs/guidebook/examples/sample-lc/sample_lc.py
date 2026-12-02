#!/usr/bin/env python3
"""Sample "solver" for the Text-to-Layout plugin development guide.

WORKED EXAMPLE ONLY — not a real tool integration and not one of the 100
checklist items. This script stands in for an external solver so the guide
can walk the full plugin contract (probe, manifest, adapter, execution,
comparison, evidence) with zero dependencies and a sub-second run.

What it computes
----------------
The resonance of a series LC circuit: the frequency where the impedance
magnitude ``|Z(f)| = |2*pi*f*L - 1 / (2*pi*f*C)|`` is minimal. The reported
``frequency_hz`` is found by *numerical minimisation* (golden-section search
on ``|Z|`` over a bracket around the closed-form estimate), not by evaluating
the closed-form formula ``f0 = 1 / (2*pi*sqrt(L*C))``. The adapter checks
the minimised value against that closed form independently, so the comparison
exercises the execute -> parse -> compare path. It is a self-consistency
check of the minimiser, not physics validation of any device — which is why
the adapter caps its evidence at ``SIMULATION_EXECUTED`` and never claims
``PHYSICS_VERIFIED``. A real plugin must compare against an independent
source (upstream documentation, a measured device, or a different method).

Usage
-----
    sample-lc --version
    sample-lc --inductance-nh 2.0 --capacitance-pf 0.352 \\
        --output sample_lc_result.json --sweep sample_lc_sweep.csv

Exit status is 0 on success, 2 on bad arguments, 1 on an I/O failure.
Only the Python standard library is used; there is no network access.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path

VERSION = "0.1.0"
SCHEMA = "textlayout.sample-lc-result.v1"
TOOL_NAME = "sample-lc"

#: Search bracket, as a fraction of the closed-form estimate. The estimate
#: only places the bracket; the reported frequency comes from minimisation.
BRACKET_FRACTION = 0.10
#: Golden-section iterations. The interval shrinks by ~0.618 per iteration,
#: so 100 iterations take the bracket from ~1.2 GHz wide to ~1e-19 Hz.
GOLDEN_ITERATIONS = 100
#: Points in the retained sweep file (the independent re-read artifact).
SWEEP_POINTS = 201


def impedance_magnitude_ohm(frequency_hz: float, inductance_h: float, capacitance_f: float) -> float:
    """|Z| of a series LC circuit at ``frequency_hz`` (ohms)."""

    angular = 2.0 * math.pi * frequency_hz
    return abs(angular * inductance_h - 1.0 / (angular * capacitance_f))


def closed_form_f0_hz(inductance_h: float, capacitance_f: float) -> float:
    """Lumped-resonator resonance ``f0 = 1 / (2*pi*sqrt(L*C))`` (Hz)."""

    return 1.0 / (2.0 * math.pi * math.sqrt(inductance_h * capacitance_f))


def minimise_resonance_hz(
    inductance_h: float, capacitance_f: float, *, iterations: int = GOLDEN_ITERATIONS
) -> tuple[float, float, int]:
    """Golden-section minimisation of ``|Z(f)|``; returns ``(f0, |Z|min, evals)``."""

    centre = closed_form_f0_hz(inductance_h, capacitance_f)
    low = centre * (1.0 - BRACKET_FRACTION)
    high = centre * (1.0 + BRACKET_FRACTION)
    golden = (math.sqrt(5.0) - 1.0) / 2.0
    inner_low = high - golden * (high - low)
    inner_high = low + golden * (high - low)
    evaluations = 0

    def magnitude(frequency_hz: float) -> float:
        nonlocal evaluations
        evaluations += 1
        return impedance_magnitude_ohm(frequency_hz, inductance_h, capacitance_f)

    for _ in range(iterations):
        if magnitude(inner_low) < magnitude(inner_high):
            high, inner_high = inner_high, inner_low
            inner_low = high - golden * (high - low)
        else:
            low, inner_low = inner_low, inner_high
            inner_high = low + golden * (high - low)
    frequency = (low + high) / 2.0
    return frequency, magnitude(frequency), evaluations


def build_parser() -> argparse.ArgumentParser:
    """Command-line interface for the sample tool."""

    parser = argparse.ArgumentParser(
        prog=TOOL_NAME,
        description=(
            "Worked-example LC-resonator 'solver' for the Text-to-Layout "
            "plugin development guide. Finds the series-LC resonance by "
            "numerical minimisation of |Z(f)|."
        ),
    )
    parser.add_argument("--version", action="version", version=f"{TOOL_NAME} {VERSION}")
    parser.add_argument("--inductance-nh", type=float, required=True, help="inductance in nH (> 0)")
    parser.add_argument("--capacitance-pf", type=float, required=True, help="capacitance in pF (> 0)")
    parser.add_argument("--output", type=Path, required=True, help="result JSON to write")
    parser.add_argument("--sweep", type=Path, required=True, help="sweep CSV to write")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the sample tool; see the module docstring for the contract."""

    args = build_parser().parse_args(argv)
    if args.inductance_nh <= 0 or args.capacitance_pf <= 0:
        print("error: --inductance-nh and --capacitance-pf must be > 0", file=sys.stderr)
        return 2
    inductance_h = args.inductance_nh * 1e-9
    capacitance_f = args.capacitance_pf * 1e-12
    bracket_centre = closed_form_f0_hz(inductance_h, capacitance_f)
    frequency_hz, impedance_min, evaluations = minimise_resonance_hz(inductance_h, capacitance_f)
    low = bracket_centre * (1.0 - BRACKET_FRACTION)
    high = bracket_centre * (1.0 + BRACKET_FRACTION)
    try:
        with args.sweep.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["f_hz", "abs_z_ohm"])
            for index in range(SWEEP_POINTS):
                frequency = low + (high - low) * index / (SWEEP_POINTS - 1)
                writer.writerow(
                    [f"{frequency:.6f}", f"{impedance_magnitude_ohm(frequency, inductance_h, capacitance_f):.6e}"]
                )
        record = {
            "schema": SCHEMA,
            "tool": TOOL_NAME,
            "version": VERSION,
            "inductance_nh": args.inductance_nh,
            "capacitance_pf": args.capacitance_pf,
            "bracket_centre_f0_hz": bracket_centre,
            "frequency_hz": frequency_hz,
            "impedance_min_ohm": impedance_min,
            "n_evaluations": evaluations,
            "bracket": {"low_hz": low, "high_hz": high},
            "note": (
                "Worked example only: frequency_hz is the numerically minimised "
                "|Z| minimum; bracket_centre_f0_hz is the closed-form value used "
                "only to place the search bracket. Not a real solver result."
            ),
        }
        args.output.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"error: cannot write output: {exc}", file=sys.stderr)
        return 1
    print(f"{TOOL_NAME} {VERSION}: f0 = {frequency_hz:.3f} Hz (|Z|min = {impedance_min:.3e} ohm)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
