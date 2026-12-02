"""Lock the spiral/SQUID cQED failure-boundary evidence (2026-12-03).

Re-parses the embedded FastHenry Zc.mat texts in the evidence packet and
recomputes the analytical values from the project formulas, so the
>2% verdict is checked offline without the solver binary. No Palace
numbers are claimed: the packet records why Palace is absent.
"""

import hashlib
import json
import math
import re
from pathlib import Path

from textlayout.research.formulas import (
    rectangular_loop_inductance_ph,
    spiral_inductance_nh,
)

PACKET = Path(__file__).resolve().parents[2] / (
    "docs/verification/evidence/spiral-cqed-boundary-20261203.json"
)

_NUMBER_RE = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")


def _load() -> dict:
    return json.loads(PACKET.read_text(encoding="utf-8"))


def _parse_zc(text: str) -> list[tuple[float, float, float]]:
    blocks: list[tuple[float, float, float]] = []
    lines = text.splitlines()
    for index, line in enumerate(lines):
        match = re.search(r"frequency\s*=\s*([0-9.eE+-]+)", line)
        if match is None:
            continue
        frequency = float(match.group(1))
        for entry in lines[index + 1 :]:
            numbers = _NUMBER_RE.findall(entry)
            if len(numbers) >= 2:
                blocks.append((frequency, float(numbers[0]), float(numbers[1])))
                break
    return blocks


def _inductance_nh(blocks: list[tuple[float, float, float]]) -> list[tuple[float, float]]:
    return [(f, im_z / (2.0 * math.pi * f) * 1e9) for f, _, im_z in blocks]


def test_packet_hashes_match_embedded_texts() -> None:
    packet = _load()
    for case in packet["cases"].values():
        assert hashlib.sha256(case["input_deck"].encode()).hexdigest() == case["input_deck_sha256"]
        assert (
            hashlib.sha256(case["zc_matrix_raw"].encode()).hexdigest() == case["zc_matrix_sha256"]
        )


def test_mohan_overestimates_both_spirals_by_more_than_2pct() -> None:
    packet = _load()
    for key, expected_mohan in (
        ("A_04_3nH", 3.2227437278859212),
        ("B_03_2nH", 1.9809891191646625),
    ):
        case = packet["cases"][key]
        params = case["geometry"]
        recomputed = spiral_inductance_nh(
            params["turns"],
            params["outer_dimension_um"],
            case["inner_um"],
        )
        assert recomputed == expected_mohan
        assert case["analytical_value"] == expected_mohan
        assert len(case["freq_rows"]) == 81
        band = [r for r in case["freq_rows"] if 4e9 <= r["f_hz"] <= 8e9]
        assert band, "4-8 GHz band must be covered"
        diffs = [r["diff_vs_mohan_pct"] for r in band]
        # Failure boundary: every in-band point is beyond the 2% bar,
        # and the discrepancy is flat in frequency (spread < 0.1 pp).
        assert all(d < -2.0 for d in diffs)
        assert max(diffs) - min(diffs) < 0.1


def test_reparsed_zc_mat_reproduces_stored_inductances() -> None:
    packet = _load()
    for key in ("A_04_3nH", "B_03_2nH"):
        case = packet["cases"][key]
        reparsed = dict(_inductance_nh(_parse_zc(case["zc_matrix_raw"])))
        assert len(reparsed) == 81
        for row in case["freq_rows"]:
            assert reparsed[row["f_hz"]] == row["L_nh"]
    # Geometry A at 1 MHz reproduces the July 2026 value bit-identically.
    assert packet["cases"]["A_04_3nH"]["freq_rows"][0]["L_nh"] == (2.9583084202149137)


def test_filament_refinement_moves_geometry_a_by_about_0_1pct() -> None:
    packet = _load()
    base = packet["cases"]["A_04_3nH"]["freq_rows"][0]["L_nh"]
    refined = packet["cases"]["A_04_3nH_refined"]["freq_rows"][0]["L_nh"]
    assert abs((refined - base) / base * 100.0 + 0.11) < 0.02


def test_squid_loop_analytic_overestimates_by_about_17pct() -> None:
    packet = _load()
    case = packet["cases"]["SQUID_05_loop"]
    recomputed = rectangular_loop_inductance_ph(20.0, 20.0, 4.0, 0.2)
    assert recomputed == case["analytical_value_ph"]
    band = [r for r in case["freq_rows"] if 4e9 <= r["f_hz"] <= 8e9]
    diffs = [r["diff_vs_analytic_pct"] for r in band]
    assert all(d < -2.0 for d in diffs)
    assert abs(sum(diffs) / len(diffs) + 17.34) < 0.01
    assert max(diffs) - min(diffs) < 0.01
    # The packet is explicit that no Palace numbers exist.
    assert "No Palace numbers" in packet["method"]["palace"]
