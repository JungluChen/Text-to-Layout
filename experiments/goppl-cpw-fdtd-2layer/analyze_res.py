#!/usr/bin/env python3
"""Ring-down analysis for the Goeppl 2008 CPW FDTD experiment.

The input directory is an openEMS run directory containing ``res_ut``,
``res_ut_drive``, ``solver.stdout.txt`` and, when produced by the GitHub
workflow, ``run.status``.  Only the Python standard library is used so the
same script can run on a bare GitHub runner and locally.

An f0 is reported as a measurement only if every gate passes.  The JSON
output always retains the raw spectral peak for diagnosis, but
``measured_f0_ghz`` is null when extraction fails.
"""

from __future__ import annotations

import argparse
import cmath
import json
import math
import re
import statistics
import sys
from pathlib import Path
from typing import Any

C_M_PER_S = 299_792_458.0
RESONATOR_LENGTH_M = 11.380e-3
PUBLISHED_F0_GHZ = 5.8491
CONFORMAL_F0_GHZ = 5.1864
PAPER_EPS_EFF = 5.05


def parse_probe(path: Path) -> tuple[list[float], list[float]]:
    times: list[float] = []
    values: list[float] = []
    for line in path.read_text(errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("%"):
            continue
        fields = line.split()
        if len(fields) < 2:
            continue
        try:
            times.append(float(fields[0]))
            values.append(float(fields[1]))
        except ValueError:
            continue
    return times, values


def parse_solver_log(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {
            "present": False,
            "max_timesteps": None,
            "last_timestep": None,
            "energies": [],
            "speeds_mc_per_s": [],
        }
    text = path.read_text(errors="replace")
    max_match = re.search(r"Max\. number of timesteps:\s*([0-9]+)", text)
    steps = [int(v) for v in re.findall(r"Timestep:\s*([0-9]+)", text)]
    energies = [
        float(v)
        for v in re.findall(r"Energy:\s*~?([-+0-9.eE]+)", text)
    ]
    speeds = [
        float(v)
        for v in re.findall(r"Speed:\s*([-+0-9.eE]+)\s*MC/s", text)
    ]
    return {
        "present": True,
        "max_timesteps": int(max_match.group(1)) if max_match else None,
        "last_timestep": steps[-1] if steps else None,
        "energies": energies,
        "speeds_mc_per_s": speeds,
    }


def parse_exit_code(run_dir: Path) -> int | None:
    status = run_dir / "run.status"
    if not status.exists():
        return None
    match = re.search(r"exit_code=(-?[0-9]+)", status.read_text(errors="replace"))
    return int(match.group(1)) if match else None


def fft(values: list[complex]) -> list[complex]:
    """Iterative radix-2 FFT; len(values) must be a power of two."""
    n = len(values)
    if n == 0 or n & (n - 1):
        raise ValueError("FFT length must be a nonzero power of two")
    result = values[:]
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j |= bit
        if i < j:
            result[i], result[j] = result[j], result[i]
    length = 2
    while length <= n:
        angle = -2.0 * math.pi / length
        wlen = complex(math.cos(angle), math.sin(angle))
        for i in range(0, n, length):
            w = 1.0 + 0.0j
            half = length // 2
            for k in range(half):
                u = result[i + k]
                v = result[i + k + half] * w
                result[i + k] = u + v
                result[i + k + half] = u - v
                w *= wlen
        length <<= 1
    return result


def detrend(values: list[float]) -> list[float]:
    n = len(values)
    if n < 2:
        return values[:]
    mean_x = (n - 1) / 2.0
    mean_y = statistics.fmean(values)
    denom = sum((i - mean_x) ** 2 for i in range(n))
    slope = (
        sum((i - mean_x) * (v - mean_y) for i, v in enumerate(values)) / denom
        if denom
        else 0.0
    )
    intercept = mean_y - slope * mean_x
    return [v - (intercept + slope * i) for i, v in enumerate(values)]


def spectral_peak(
    times: list[float],
    values: list[float],
    start_s: float,
    end_s: float | None = None,
) -> dict[str, Any] | None:
    pairs = [
        (t, v)
        for t, v in zip(times, values)
        if t >= start_s and (end_s is None or t <= end_s)
    ]
    if len(pairs) < 16:
        return None
    ts = [p[0] for p in pairs]
    vs = detrend([p[1] for p in pairs])
    diffs = [b - a for a, b in zip(ts, ts[1:]) if b > a]
    if not diffs:
        return None
    dt = statistics.median(diffs)
    duration = ts[-1] - ts[0]
    if dt <= 0 or duration <= 0:
        return None

    windowed = []
    n = len(vs)
    for i, value in enumerate(vs):
        hann = 0.5 - 0.5 * math.cos(2.0 * math.pi * i / max(1, n - 1))
        windowed.append(complex(value * hann, 0.0))
    fft_len = 1
    while fft_len < max(16384, n * 128):
        fft_len <<= 1
    spectrum = fft(windowed + [0.0j] * (fft_len - n))
    magnitudes = [abs(v) for v in spectrum[: fft_len // 2]]
    freq_step = 1.0 / (fft_len * dt)

    lo_hz, hi_hz = 3.0e9, 8.8e9
    lo = max(1, int(math.ceil(lo_hz / freq_step)))
    hi = min(len(magnitudes) - 2, int(math.floor(hi_hz / freq_step)))
    if hi <= lo:
        return None
    peak_idx = max(range(lo, hi + 1), key=lambda i: magnitudes[i])
    peak_mag = magnitudes[peak_idx]

    # Parabolic interpolation on log magnitude.
    offset = 0.0
    y0, y1, y2 = (
        math.log(max(magnitudes[peak_idx - 1], 1e-300)),
        math.log(max(peak_mag, 1e-300)),
        math.log(max(magnitudes[peak_idx + 1], 1e-300)),
    )
    denom = y0 - 2.0 * y1 + y2
    if denom != 0:
        offset = max(-1.0, min(1.0, 0.5 * (y0 - y2) / denom))
    peak_hz = (peak_idx + offset) * freq_step

    background = [
        magnitudes[i]
        for i in range(lo, hi + 1)
        if abs(i * freq_step - peak_hz) > 0.5e9
    ]
    background_median = statistics.median(background) if background else 0.0
    snr = peak_mag / background_median if background_median > 0 else math.inf
    rms = math.sqrt(statistics.fmean([v * v for _, v in pairs]))
    return {
        "start_ns": ts[0] * 1e9,
        "end_ns": ts[-1] * 1e9,
        "duration_ns": duration * 1e9,
        "samples": n,
        "sample_interval_ps": dt * 1e12,
        "frequency_bin_ghz": 1.0 / duration / 1e9,
        "raw_peak_ghz": peak_hz / 1e9,
        "peak_magnitude": peak_mag,
        "background_median_magnitude": background_median,
        "snr_peak_to_median_background": snr,
        "tail_rms_v": rms,
        "tail_max_abs_v": max(abs(v) for _, v in pairs),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--expected-timesteps", type=int, default=1_500_000)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    run_dir: Path = args.run_dir

    gates: dict[str, bool] = {}
    notes: list[str] = []

    exit_code = parse_exit_code(run_dir)
    gates["solver_exit_zero"] = exit_code == 0
    if exit_code is None:
        notes.append("run.status missing; solver exit code not verified")

    solver = parse_solver_log(run_dir / "solver.stdout.txt")
    gates["solver_log_present"] = bool(solver["present"])
    gates["full_timesteps"] = (
        solver["max_timesteps"] == args.expected_timesteps
        and solver["last_timestep"] is not None
        and solver["last_timestep"] >= args.expected_timesteps - 12_491
    )

    energies = [e for e in solver["energies"] if math.isfinite(e)]
    energy_bounded = False
    energy_summary: dict[str, Any] = {"samples": len(energies)}
    if len(energies) >= 10 and all(e >= 0 for e in energies):
        latter = energies[len(energies) // 2 :]
        latter_median = statistics.median(latter)
        final = energies[-1]
        maximum = max(energies)
        # A trapped lossless mode should plateau, not grow exponentially.
        # Allow generous numerical variation while rejecting clear growth.
        energy_bounded = (
            latter_median > 0
            and final <= 3.0 * latter_median
            and maximum <= 10.0 * latter_median
        )
        energy_summary.update(
            {
                "initial": energies[0],
                "maximum": maximum,
                "latter_half_median": latter_median,
                "final": final,
                "final_over_latter_half_median": final / latter_median
                if latter_median
                else None,
            }
        )
    gates["energy_finite_and_bounded"] = energy_bounded

    probe_path = run_dir / "res_ut"
    drive_path = run_dir / "res_ut_drive"
    gates["far_end_probe_present"] = probe_path.exists()
    times: list[float] = []
    values: list[float] = []
    if probe_path.exists():
        times, values = parse_probe(probe_path)
    gates["probe_finite"] = bool(values) and all(
        math.isfinite(v) for v in values
    ) and all(math.isfinite(t) for t in times)

    # Excitation length in the model log is about 0.955 ns.  Start the
    # primary ring-down window after it, at 1.25 ns.
    primary = spectral_peak(times, values, 1.25e-9) if values else None
    gates["tail_spectrum_available"] = primary is not None
    gates["tail_nonzero"] = bool(primary and primary["tail_rms_v"] > 0)
    gates["snr_at_least_10"] = bool(
        primary and primary["snr_peak_to_median_background"] >= 10.0
    )

    windows: list[dict[str, Any]] = []
    if values:
        for start_ns, end_ns in ((1.25, None), (1.75, None), (2.25, None)):
            result = spectral_peak(
                times,
                values,
                start_ns * 1e-9,
                end_ns * 1e-9 if end_ns is not None else None,
            )
            if result:
                windows.append(result)
    window_peaks = [w["raw_peak_ghz"] for w in windows]
    window_spread = (
        max(window_peaks) - min(window_peaks) if len(window_peaks) >= 2 else None
    )
    gates["window_peak_spread_at_most_0p35_ghz"] = bool(
        window_spread is not None and window_spread <= 0.35
    )

    drive_summary: dict[str, Any] | None = None
    if drive_path.exists():
        d_times, d_values = parse_probe(drive_path)
        drive_peak = spectral_peak(d_times, d_values, 1.25e-9)
        if drive_peak:
            drive_summary = {
                "raw_peak_ghz": drive_peak["raw_peak_ghz"],
                "snr_peak_to_median_background": drive_peak[
                    "snr_peak_to_median_background"
                ],
                "tail_rms_v": drive_peak["tail_rms_v"],
            }

    passed = all(gates.values())
    measured_f0 = primary["raw_peak_ghz"] if passed and primary else None
    comparison: dict[str, Any] = {
        "published_f0_ghz": PUBLISHED_F0_GHZ,
        "conformal_f0_ghz": CONFORMAL_F0_GHZ,
        "paper_eps_eff_fit": PAPER_EPS_EFF,
    }
    if measured_f0 is not None:
        comparison.update(
            {
                "vs_published_percent": 100.0
                * (measured_f0 - PUBLISHED_F0_GHZ)
                / PUBLISHED_F0_GHZ,
                "vs_conformal_percent": 100.0
                * (measured_f0 - CONFORMAL_F0_GHZ)
                / CONFORMAL_F0_GHZ,
                "inferred_eps_eff": (
                    C_M_PER_S / (2.0 * RESONATOR_LENGTH_M * measured_f0 * 1e9)
                )
                ** 2,
            }
        )

    speeds = solver["speeds_mc_per_s"]
    result: dict[str, Any] = {
        "verdict": "PASS" if passed else "FAIL",
        "measured_f0_ghz": measured_f0,
        "primary_tail": primary,
        "window_peaks_ghz": window_peaks,
        "window_peak_spread_ghz": window_spread,
        "drive_probe_tail": drive_summary,
        "comparison": comparison,
        "gates": gates,
        "solver": {
            "exit_code": exit_code,
            "max_timesteps": solver["max_timesteps"],
            "last_logged_timestep": solver["last_timestep"],
            "expected_timesteps": args.expected_timesteps,
            "median_speed_mc_per_s": statistics.median(speeds)
            if speeds
            else None,
            "energy": energy_summary,
        },
        "notes": notes,
        "method": (
            "res_ut tail from 1.25 ns, linear detrend, Hann window, "
            "zero-padded FFT, peak search 3.0-8.8 GHz, parabolic "
            "log-magnitude interpolation; SNR is peak / median background "
            "outside +/-0.5 GHz of the peak"
        ),
    }

    text = json.dumps(result, indent=2, sort_keys=True)
    print(text)
    if args.out:
        args.out.write_text(text + "\n")
    return 0 if passed else 2


if __name__ == "__main__":
    sys.exit(main())
