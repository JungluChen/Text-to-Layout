"""Text-to-Layout scikit-rf probe.

Matched quarter-wave line and shorted eighth-wave line on a lossless
50-ohm TEM medium at 5 GHz, built with scikit-rf 2.3.0
(`skrf.media.DefinedGammaZ0` plus `Media.line` / `Media.delay_short`,
the calls demonstrated in the upstream
`doc/source/tutorials/Media.ipynb` tutorial at v2.3.0, blob
`60cc36dcc58cd2ad1bac3105995f2cd658bc891d`). The medium is
defined directly by its propagation constant gamma(f) = 1j*2*pi*f/c
and characteristic impedance Z0 = 50 ohm, so the first-principles
expectations are exact: a matched lambda/4 line has S11 = 0 and
S21 = exp(-j*beta*l) = -j (magnitude 1, phase -90 deg), and a
shorted lambda/8 line has S11 = -exp(-2j*beta*l) = +j (magnitude 1,
phase +90 deg). Writes skrf_solution.json in the working directory,
the Touchstone files line.s2p and dshort.s1p, and prints one `skrf:`
line with the same numbers.
"""

import json
import math
import time

import numpy as np

import skrf as rf
from skrf.media import DefinedGammaZ0

C = 299792458.0
F0_HZ = 5e9
Z0_OHM = 50.0
F_START_GHZ = 1.0
F_STOP_GHZ = 10.0
NPOINTS = 901
LENGTH_QW_M = C / (4 * F0_HZ)
LENGTH_EIGHTH_M = C / (8 * F0_HZ)


def main():
    started = time.perf_counter()
    freq = rf.Frequency(F_START_GHZ, F_STOP_GHZ, NPOINTS, "GHz")
    gamma = 1j * 2 * np.pi * freq.f / C
    media = DefinedGammaZ0(frequency=freq, z0=Z0_OHM, gamma=gamma)
    line = media.line(d=LENGTH_QW_M, unit="m")
    dshort = media.delay_short(d=LENGTH_EIGHTH_M, unit="m")
    idx = int(np.argmin(np.abs(freq.f - F0_HZ)))
    assert freq.f[idx] == F0_HZ
    s11 = complex(line.s[idx, 0, 0])
    s21 = complex(line.s[idx, 1, 0])
    s11_short = complex(dshort.s[idx, 0, 0])
    max_s11_mag = float(np.max(np.abs(line.s[:, 0, 0])))
    max_s21_mag_error = float(np.max(np.abs(np.abs(line.s[:, 1, 0]) - 1.0)))
    max_short_mag_error = float(
        np.max(np.abs(np.abs(dshort.s[:, 0, 0]) - 1.0))
    )
    runtime = time.perf_counter() - started
    record = {
        "schema": "textlayout.skrf-solution.v1",
        "solver": "skrf",
        "skrf_version": "2.3.0",
        "case": "matched lambda/4 line and shorted lambda/8 line on a "
        "lossless 50-ohm TEM medium (gamma = 1j*2*pi*f/c) at 5 GHz",
        "frequency": {
            "start_ghz": F_START_GHZ,
            "stop_ghz": F_STOP_GHZ,
            "npoints": NPOINTS,
            "f0_ghz": F0_HZ / 1e9,
            "f0_index": idx,
        },
        "line": {
            "length_m": LENGTH_QW_M,
            "s11": {"real": s11.real, "imag": s11.imag},
            "s21": {"real": s21.real, "imag": s21.imag},
            "s11_mag": abs(s11),
            "s21_mag": abs(s21),
            "s21_phase_deg": math.degrees(math.atan2(s21.imag, s21.real)),
            "exact_s11": {"real": 0.0, "imag": 0.0},
            "exact_s21": {"real": 0.0, "imag": -1.0},
            "exact_s21_phase_deg": -90.0,
            "max_s11_mag": max_s11_mag,
            "max_s21_mag_error": max_s21_mag_error,
        },
        "delay_short": {
            "length_m": LENGTH_EIGHTH_M,
            "s11": {"real": s11_short.real, "imag": s11_short.imag},
            "s11_mag": abs(s11_short),
            "s11_phase_deg": math.degrees(
                math.atan2(s11_short.imag, s11_short.real)
            ),
            "exact_s11": {"real": 0.0, "imag": 1.0},
            "exact_s11_phase_deg": 90.0,
            "max_s11_mag_error": max_short_mag_error,
        },
        "return_code": 0,
        "solver_success": True,
        "runtime_seconds": runtime,
    }
    with open("skrf_solution.json", "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=2)
        fh.write("\n")
    line.write_touchstone("line", form="ma")
    dshort.write_touchstone("dshort", form="ma")
    print(
        "skrf:, {}, {}, {}, {}, {}, {}, {}".format(
            repr(s11.real),
            repr(s11.imag),
            repr(s21.real),
            repr(s21.imag),
            repr(s11_short.real),
            repr(s11_short.imag),
            repr(runtime),
        )
    )


if __name__ == "__main__":
    main()
