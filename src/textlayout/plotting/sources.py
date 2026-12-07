"""Computed data sources wired end-to-end into the plot CLI.

Both sources call real calculators — no fabricated numbers. The TWPA
sweep calls ``textlayout.quantum.theory.twpa_gain`` per frequency; the
ringdown envelope is the analytic decay ``exp(-pi*f0*t/Q)`` for a
resonator with the given ``f0``/``Q``. Each source states its provenance
on the returned :class:`PlotData`, including which points were skipped
as invalid.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from textlayout.plotting.data import PlotData, PlotSeries


@dataclass(frozen=True)
class TwpaSweepParams:
    """TWPA cell parameters shared with ``textlayout theory twpa``."""

    r: float
    flux_ratio: float
    i_js0_ua: float
    c_gnd_ff: float
    c_js_ff: float
    f_pump_ghz: float
    n_cells: int
    alpha_p_per_cell_rad: float | None = None
    theta_nl_rad: float | None = None
    cell_length_um: float | None = None
    # Per-cell series inductance in pH (lead + SNAIL-loop-arm, ch. 20 S1);
    # forwarded to twpa_gain so `plot gain --l-series-ph` matches
    # `theory twpa` for the same parameters (Codex, PR #119).
    l_series_ph: float = 0.0


def twpa_gain_sweep(
    params: TwpaSweepParams,
    *,
    f_start_ghz: float,
    f_stop_ghz: float,
    n_points: int,
) -> PlotData:
    """Sweep ``twpa_gain`` over signal frequency; gain in dB vs GHz.

    Points where the calculator is invalid (e.g. above the plasma edge)
    are skipped and counted in the provenance; fewer than two valid
    points is an error.
    """
    from textlayout.quantum.theory import twpa_gain

    if n_points < 2:
        raise ValueError("TWPA gain sweep needs at least 2 points")
    if not f_start_ghz < f_stop_ghz:
        raise ValueError("TWPA gain sweep needs f_start_ghz < f_stop_ghz")
    freqs: list[float] = []
    gains: list[float] = []
    skipped = 0
    for n in range(n_points):
        f_ghz = f_start_ghz + (f_stop_ghz - f_start_ghz) * n / (n_points - 1)
        try:
            result = twpa_gain(
                r=params.r,
                flux_ratio=params.flux_ratio,
                i_js0_ua=params.i_js0_ua,
                c_gnd_ff=params.c_gnd_ff,
                c_js_ff=params.c_js_ff,
                f_pump_hz=params.f_pump_ghz * 1e9,
                f_signal_hz=f_ghz * 1e9,
                n_cells=params.n_cells,
                alpha_p_per_cell_rad=params.alpha_p_per_cell_rad,
                theta_nl_rad=params.theta_nl_rad,
                cell_length_um=params.cell_length_um,
                l_series_ph=params.l_series_ph,
            )
        except ValueError:
            # Calculator rejects the point (e.g. idler <= 0 at 2*f_pump):
            # skip it like an invalid result, never extrapolate.
            skipped += 1
            continue
        if not result.valid or result.gain_db is None:
            skipped += 1
            continue
        freqs.append(f_ghz)
        gains.append(result.gain_db)
    if len(freqs) < 2:
        raise ValueError(
            "TWPA gain sweep produced fewer than 2 valid points "
            f"({skipped} skipped as invalid); check the sweep range"
        )
    pump = (
        f"alpha_p={params.alpha_p_per_cell_rad} rad/cell"
        if params.alpha_p_per_cell_rad is not None
        else f"theta_NL={params.theta_nl_rad} rad"
    )
    return PlotData(
        tuple(freqs),
        "Signal frequency (GHz)",
        (PlotSeries(label="Gain", values=tuple(gains)),),
        y_label="Gain (dB)",
        provenance=(
            "computed with textlayout.quantum.theory.twpa_gain "
            f"(r={params.r}, flux={params.flux_ratio}, pump={params.f_pump_ghz} GHz, "
            f"n_cells={params.n_cells}, l_series_ph={params.l_series_ph} pH/cell, "
            f"{pump}; {skipped} of {n_points} points "
            "skipped as invalid by the calculator)"
        ),
    )


def ringdown_envelope(*, f0_ghz: float, q: float, t_max_ns: float, n_points: int = 200) -> PlotData:
    """Analytic ringdown envelope ``exp(-pi*f0*t/Q)`` vs time in ns.

    This is the *envelope* of a decaying resonator, not measured data:
    it shows what a resonator with the given ``f0``/``Q`` would decay
    like. Import measured ringdown traces with ``textlayout plot xy``
    instead of claiming this curve is a measurement.
    """
    if f0_ghz <= 0:
        raise ValueError("ringdown needs f0_ghz > 0")
    if q <= 0:
        raise ValueError("ringdown needs Q > 0")
    if t_max_ns <= 0:
        raise ValueError("ringdown needs t_max_ns > 0")
    if n_points < 2:
        raise ValueError("ringdown needs at least 2 points")
    decay_per_ns = math.pi * f0_ghz / q  # f0 in GHz == 1/ns
    times = tuple(t_max_ns * n / (n_points - 1) for n in range(n_points))
    envelope = tuple(math.exp(-decay_per_ns * t) for t in times)
    return PlotData(
        times,
        "Time (ns)",
        (PlotSeries(label="Envelope", values=envelope),),
        y_label="Normalised amplitude",
        provenance=(
            "analytic ringdown envelope exp(-pi*f0*t/Q) for "
            f"f0={f0_ghz} GHz, Q={q} (computed, not measured)"
        ),
    )
