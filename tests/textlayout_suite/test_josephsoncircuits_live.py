"""Live JosephsonCircuits.jl harmonic-balance tests (checklist #046).

These tests run the pinned isolated Julia install when present and skip
otherwise (``SKIPPED_SOLVER_ABSENT`` in the adapter is the honest
equivalent; the tests must never fail merely because Julia is absent).
The smoke case is the upstream README JPA example verbatim: a driven
nonlinear LC resonator, Lj = 1000 pH, Cj = 1000 fF, Cc = 100 fF, R = 50
ohm, pump 4.75001 GHz, Ip = 0.00565 uA, 16 pump harmonics, 8 modulation
harmonics, signal sweep 4.5-5.0 GHz.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from textlayout.solvers import josephsoncircuits as jc

# Upstream README JPA example, verbatim parameters.
JPA_CIRCUIT = [
    {"name": "P1", "node1": "1", "node2": "0", "value": 1},
    {"name": "R1", "node1": "1", "node2": "0", "value": 50.0},
    {"name": "C1", "node1": "1", "node2": "2", "value": 100.0e-15},
    {"name": "Lj1", "node1": "2", "node2": "0", "value": 1000.0e-12},
    {"name": "C2", "node1": "2", "node2": "0", "value": 1000.0e-15},
]


def readme_jpa_spec(*, pump_current_a: float = 0.00565e-6) -> dict:
    """The upstream README JPA harmonic-balance problem."""
    return {
        "schema": jc.HB_SCHEMA,
        "circuit": JPA_CIRCUIT,
        "frequencies_hz": [f * 1e9 for f in [4.5 + 0.001 * i for i in range(501)]],
        "pump_frequencies_hz": [4.75001e9],
        "sources": [{"mode": [1], "port": 1, "current_a": pump_current_a}],
        "n_pump_harmonics": [16],
        "n_modulation_harmonics": [8],
        "s_parameters": [
            {
                "output_mode": [0],
                "output_port": 1,
                "input_mode": [0],
                "input_port": 1,
                "label": "S11",
            }
        ],
    }


def _julia_available() -> bool:
    return jc.discover_julia() is not None and jc.resolve_julia_project() is not None


pytestmark = pytest.mark.skipif(
    not _julia_available(), reason="JosephsonCircuits.jl isolated install absent"
)


def test_hb_spec_validation_rejects_bad_inputs() -> None:
    spec = readme_jpa_spec()
    assert jc.validate_hb_spec(spec)["schema"] == jc.HB_SCHEMA
    bad = dict(spec, schema="wrong")
    with pytest.raises(ValueError, match="schema"):
        jc.validate_hb_spec(bad)
    bad = dict(spec, circuit=[{"name": "X1", "node1": "1", "node2": "0", "value": 1.0}])
    with pytest.raises(ValueError, match="prefix"):
        jc.validate_hb_spec(bad)
    bad = dict(spec, frequencies_hz=[])
    with pytest.raises(ValueError, match="frequencies_hz"):
        jc.validate_hb_spec(bad)


def test_jpa_harmonic_balance_executes_and_converges(tmp_path: Path) -> None:
    adapter = jc.JosephsonCircuitsAdapter()
    prepared = adapter.prepare_harmonic_balance(readme_jpa_spec(), tmp_path)
    assert prepared.status == "prepared"
    result = adapter.run(prepared, timeout_seconds=900)
    assert result.status == "executed", result.reason
    assert result.solver_executed
    quantities = result.extracted_quantities
    assert quantities["solver_version"] == jc.PINNED_PACKAGE_VERSION
    assert quantities["converged"] is True
    assert quantities["final_residual"] <= quantities["initial_residual"]
    gain_db = quantities["s_parameters_db"]["S11"]
    freqs = quantities["frequencies_hz"]
    assert len(gain_db) == len(freqs) == 501
    assert all(math.isfinite(g) for g in gain_db)
    peak = max(gain_db)
    peak_freq = freqs[gain_db.index(peak)] / 1e9
    # A driven JPA must show reflection gain near the pump; the README
    # example plots ~10-20 dB of gain across the sweep.
    assert 0.0 < peak < 60.0
    assert 4.5 <= peak_freq <= 5.0
    (tmp_path / "jpa_gain_peak.json").write_text(
        json.dumps({"peak_gain_db": peak, "peak_freq_ghz": peak_freq}, indent=2),
        encoding="utf-8",
    )


def test_jpa_unpumped_resonance_matches_lc_anchor(tmp_path: Path) -> None:
    """With no pump the S11 dip must sit at the LC resonance.

    f0 = 1 / (2*pi*sqrt(Lj * (Cj + Cc))) with Lj = 1 nH, Cj + Cc = 1.1 pF
    is 4.799 GHz; the unpumped harmonic-balance S11 minimum is the
    first-principles anchor for the pumped gain curve.
    """
    adapter = jc.JosephsonCircuitsAdapter()
    prepared = adapter.prepare_harmonic_balance(readme_jpa_spec(pump_current_a=0.0), tmp_path)
    result = adapter.run(prepared, timeout_seconds=900)
    assert result.status == "executed", result.reason
    gain_db = result.extracted_quantities["s_parameters_db"]["S11"]
    freqs = result.extracted_quantities["frequencies_hz"]
    dip = min(gain_db)
    dip_freq = freqs[gain_db.index(dip)] / 1e9
    analytic_f0 = 1.0 / (2 * math.pi * math.sqrt(1000.0e-12 * 1100.0e-15)) / 1e9
    assert abs(dip_freq - analytic_f0) / analytic_f0 < 0.02, (
        f"S11 dip at {dip_freq:.4f} GHz vs LC anchor {analytic_f0:.4f} GHz"
    )
    assert dip < 0.0  # a real resonance dip, not a flat line
