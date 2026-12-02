"""Automatic, provenance-aware paper reproduction benchmark registry."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from textlayout._legacy.jtwpa import (
    gaydamachenko_reference_config,
    jtwpa_reduced_3wm_gain,
    jtwpa_stop_bands,
)
from textlayout._legacy.traveling_wave import planat_linear_gap
from textlayout.verification.first_principles import cpw_eps_eff, cpw_z0


def _sqdmetal_tier1_checks(
    parameters: dict[str, Any], expected: dict[str, Any]
) -> dict[str, Any]:
    """Analytic spec validation for the SQDMetal Tier-1 replication.

    No solver is needed: the paper's geometry/material values are checked
    against first-principles recomputation and the paper's own Tables I-III
    are checked for internal consistency (recomputed percentage differences
    from the 3-decimal table values, allowing 0.02 percentage points of
    table-rounding noise). Full Palace execution is the sqdmetal-tier1
    harness (``textlayout simulate sqdmetal-tier1``), not this suite entry.
    """
    params = parameters["parameters"]
    materials = params["materials"]
    eps_r = float(materials["substrate_permittivity"])
    eps_eff = cpw_eps_eff(eps_r)
    z0, _ = cpw_z0(10.0, 6.0, eps_r)
    analytic = expected["analytic"]
    checks = {
        "eps_eff": abs(eps_eff - float(analytic["eps_eff"])) < 1e-9,
        "half_wave_10ghz_mm": abs(
            3.0e8 / (2 * 10e9 * eps_eff**0.5) * 1e3
            - float(analytic["half_wave_length_10ghz_mm"])
        )
        / 6.012
        < 0.002,
        "half_wave_7p089ghz_mm": abs(
            3.0e8 / (2 * 7.089e9 * eps_eff**0.5) * 1e3
            - float(analytic["half_wave_length_7p089ghz_mm"])
        )
        / 8.475
        < 0.002,
        # 10/6 um is ~50 ohm: at eps_r = 11.45 the AGM value is 50.94 ohm.
        "cpw_z0_within_2_percent": abs(z0 - 50.0) / 50.0 <= 0.02,
    }
    worst = 0.0
    for row in expected["eigenmode_table_i"]["rows"]:
        palace = float(row["palace_amr_o2_ghz"])
        for key, stated in (
            ("comsol_ghz", "palace_amr_o2_vs_comsol_percent"),
            ("ansys_ghz", "palace_amr_o2_vs_hfss_percent"),
        ):
            recomputed = abs(palace - float(row[key])) / float(row[key]) * 100.0
            worst = max(worst, abs(recomputed - float(row[stated])))
    for row in expected["capacitance_table_ii"]["rows"]:
        palace = float(row["palace_amr_o2_ff"])
        for key, stated in (
            ("comsol_ff", "comsol_vs_palace_percent"),
            ("ansys_q3d_ff", "ansys_q3d_vs_palace_percent"),
        ):
            recomputed = abs(float(row[key]) - palace) / palace * 100.0
            worst = max(worst, abs(recomputed - float(row[stated])))
    for row in expected["nb_table_iii"]["rows"]:
        recomputed = (
            abs(float(row["simulated_ghz"]) - float(row["measured_ghz"]))
            / float(row["measured_ghz"])
            * 100.0
        )
        worst = max(worst, abs(recomputed - float(row["difference_percent"])))
    checks["table_percent_recomputation_within_0p02pp"] = worst <= 0.02
    computed = {
        "eps_eff": eps_eff,
        "cpw_z0_10_6_um_eps_11_45_ohm": z0,
        "half_wave_10ghz_mm": 3.0e8 / (2 * 10e9 * eps_eff**0.5) * 1e3,
        "worst_table_recomputation_deviation_pp": worst,
    }
    return {
        "status": "passed" if all(checks.values()) else "failed",
        "checks": checks,
        "computed": computed,
        "expected": expected,
    }


def _run_one(parameters: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    model = parameters["model"]
    if model == "planat_linear_gap":
        result = planat_linear_gap(parameters.get("parameters", {}).get("sample", "A"))
        computed = result["computed"]["gap_center_ghz"]
        target = float(expected["gap_center_ghz"])
        error = abs(computed - target) / target
        passed = error <= float(expected["gap_center_tolerance_fraction"])
        return {
            "status": "passed" if passed else "failed",
            "computed": {"gap_center_ghz": computed},
            "expected": expected,
            "relative_error": error,
        }
    if model == "gaydamachenko_tmm":
        config = gaydamachenko_reference_config(
            pump_frequency_ghz=float(parameters["parameters"]["pump_frequency_ghz"])
        )
        gain = jtwpa_reduced_3wm_gain(config)
        bands = jtwpa_stop_bands(config)
        coherence_error = (
            abs(
                gain["coherence_length_cells_at_6p7ghz"]
                - expected["coherence_length_cells"]
            )
            / expected["coherence_length_cells"]
        )
        checks = {
            "coherence": coherence_error <= expected["coherence_tolerance_fraction"],
            "gain": gain["gain_3_to_9_ghz"]["minimum_db"]
            >= expected["minimum_gain_3_to_9_ghz_db"],
            "second_harmonic_gap": bands[1]["lower_ghz"]
            < 2.0 * config.pump_frequency_ghz
            < bands[1]["upper_ghz"],
        }
        return {
            "status": "passed" if all(checks.values()) else "failed",
            "checks": checks,
            "computed": {
                "coherence_length_cells": gain["coherence_length_cells_at_6p7ghz"],
                "minimum_gain_3_to_9_ghz_db": gain["gain_3_to_9_ghz"]["minimum_db"],
            },
            "expected": expected,
        }
    if model == "sqdmetal_tier1":
        return _sqdmetal_tier1_checks(parameters, expected)
    return {
        "status": "skipped",
        "reason": expected.get(
            "reason", f"Required backend: {parameters.get('required_backend')}"
        ),
        "expected": expected,
    }


def run_paper_benchmark_suite(
    root: str | Path, *, report_path: str | Path
) -> dict[str, Any]:
    benchmark_root = Path(root)
    results = []
    for directory in sorted(path for path in benchmark_root.iterdir() if path.is_dir()):
        parameters = json.loads(
            (directory / "paper_parameters.yaml").read_text(encoding="utf-8")
        )
        expected = json.loads(
            (directory / "expected_results.json").read_text(encoding="utf-8")
        )
        result = _run_one(parameters, expected)
        results.append(
            {"paper_id": parameters["paper_id"], "title": parameters["title"], **result}
        )
    counts = {
        status: sum(item["status"] == status for item in results)
        for status in ("passed", "failed", "skipped")
    }
    report = {
        "schema": "text-to-gds.paper-benchmark-suite.v1",
        "status": "passed"
        if counts["failed"] == 0 and counts["passed"] > 0
        else "failed",
        "counts": counts,
        "results": results,
        "coverage_fraction": float(
            np.mean([item["status"] == "passed" for item in results])
        )
        if results
        else 0.0,
    }
    output = Path(report_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    report["report_path"] = str(output)
    return report
