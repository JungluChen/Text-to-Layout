"""The examples evidence index must stay falsifiable against the artifacts.

Regression guards for the 2026-12-06 audit findings: benchmark 06's
layout.json was not a valid LayoutSpec (string target), and showcase 02's
index limitation cited a withdrawn extracted value as the active result.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _checker():
    spec = importlib.util.spec_from_file_location(
        "check_examples_evidence", ROOT / "scripts" / "check_examples_evidence.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_examples_evidence_index_matches_repo() -> None:
    assert _checker().check(ROOT) == []


def test_every_example_directory_is_indexed() -> None:
    manifest = json.loads((ROOT / "examples" / "evidence_manifest.json").read_text())
    indexed = {entry["id"] for entry in manifest["entries"]}
    assert len(indexed) == 21
    assert "benchmarks/06_lc_5mhz_resonator" in indexed
    assert "showcase/05_quarter_wave_resonator_6ghz" in indexed
    for gallery_id in (
        "showcase/07_overlap_routing_evaporation",
        "showcase/08_junction_ebeam_variant",
        "showcase/09_cpw_resonator_process",
        "showcase/10_transmon_readout_profiles",
    ):
        assert gallery_id in indexed


def test_benchmark_06_layout_targets_are_numeric() -> None:
    spec = json.loads(
        (ROOT / "examples" / "benchmarks" / "06_lc_5mhz_resonator" / "layout.json").read_text()
    )
    assert all(isinstance(v, (int, float)) for v in spec["target"].values())
    assert spec["metadata"]["topology"] == "parallel_lc_tank"


def test_withdrawn_showcase_value_not_cited_as_result() -> None:
    index = json.loads((ROOT / "examples" / "showcase" / "index.json").read_text())
    entry = next(e for e in index["examples"] if e["id"] == "02_cpw_50ohm")
    assert "49.888" not in entry["limitation"]
    assert "49.713" in entry["limitation"]
    readme = (ROOT / "examples" / "showcase" / "02_cpw_50ohm" / "README.md").read_text()
    assert "no EM solver was executed" not in readme


def test_checker_rejects_stale_manifest_value(tmp_path: Path) -> None:
    """Forging a manifest result must fail the audit (negative control)."""
    work = tmp_path / "repo"
    shutil.copytree(ROOT / "examples", work / "examples")
    manifest_path = work / "examples" / "evidence_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    for entry in manifest["entries"]:
        if entry["id"] == "showcase/01_idc_0p6pf":
            entry["result"]["value"] = 0.5
    manifest_path.write_text(json.dumps(manifest))
    errors = _checker().check(work)
    assert any("showcase/01_idc_0p6pf" in e for e in errors)


def test_checker_rejects_solver_benchmark_drift(tmp_path: Path) -> None:
    work = tmp_path / "repo"
    shutil.copytree(ROOT / "examples", work / "examples")
    manifest_path = work / "examples" / "evidence_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    for entry in manifest["entries"]:
        if entry["id"] == "solver_benchmarks/palace_cavity_te101":
            entry["result"]["value"] = 1000.0
    manifest_path.write_text(json.dumps(manifest))
    errors = _checker().check(work)
    assert any("palace_cavity_te101" in e for e in errors)


def test_checker_rejects_markdown_row_verdict_mismatch(tmp_path: Path) -> None:
    work = tmp_path / "repo"
    shutil.copytree(ROOT / "examples", work / "examples")
    index_path = work / "examples" / "EVIDENCE.md"
    text = index_path.read_text()
    row = next(line for line in text.splitlines() if "`benchmarks/02_cpw_50ohm`" in line)
    index_path.write_text(text.replace(row, row.replace("**PASS**", "**UNPROVEN**")))
    errors = _checker().check(work)
    assert any("benchmarks/02_cpw_50ohm" in e for e in errors)


def test_cpw_limitation_derived_from_evidence() -> None:
    spec = importlib.util.spec_from_file_location(
        "generate_showcase_examples", ROOT / "scripts" / "generate_showcase_examples.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    example = next(e for e in module.EXAMPLES if e.id == "02_cpw_50ohm")
    not_executed = module._limitation(example, {"solver_executed": False})
    assert "no EM solver was executed" in not_executed
    assert "49.713" not in not_executed
    executed = module._limitation(
        example,
        {
            "solver_executed": True,
            "extracted_value": 49.71253451171291,
            "target_comparison": {"error_pct": -0.574931},
        },
    )
    assert "49.713" in executed


def test_checker_rejects_benchmark_analytical_drift(tmp_path: Path) -> None:
    work = tmp_path / "repo"
    shutil.copytree(ROOT / "examples", work / "examples")
    manifest_path = work / "examples" / "evidence_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    for entry in manifest["entries"]:
        if entry["id"] == "benchmarks/02_cpw_50ohm":
            entry["result"]["value"] = 1000.0
    manifest_path.write_text(json.dumps(manifest))
    errors = _checker().check(work)
    assert any("benchmarks/02_cpw_50ohm" in e for e in errors)


def test_cpw_limitation_reports_failing_comparison() -> None:
    spec = importlib.util.spec_from_file_location(
        "generate_showcase_examples", ROOT / "scripts" / "generate_showcase_examples.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    example = next(e for e in module.EXAMPLES if e.id == "02_cpw_50ohm")
    failing = module._limitation(
        example,
        {
            "solver_executed": True,
            "extracted_value": 60.0,
            "target_comparison": {
                "error_pct": 20.0,
                "tolerance_pct": 5.0,
                "within_tolerance": False,
            },
        },
    )
    assert "OUTSIDE the 5% tolerance" in failing
    assert "within the 5% tolerance" not in failing


def test_checker_rejects_markdown_result_drift(tmp_path: Path) -> None:
    work = tmp_path / "repo"
    shutil.copytree(ROOT / "examples", work / "examples")
    index_path = work / "examples" / "EVIDENCE.md"
    index_path.write_text(index_path.read_text().replace("0.598641 pF", "1000 pF"))
    errors = _checker().check(work)
    assert any("showcase/01_idc_0p6pf" in e for e in errors)


def test_checker_rejects_acceptance_result_drift(tmp_path: Path) -> None:
    work = tmp_path / "repo"
    shutil.copytree(ROOT / "examples", work / "examples")
    manifest_path = work / "examples" / "evidence_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    for entry in manifest["entries"]:
        if entry["id"] == "acceptance/C_idc_autosize_0p6pf":
            entry["result"]["value"] = 1000.0
    manifest_path.write_text(json.dumps(manifest))
    errors = _checker().check(work)
    assert any("acceptance/C_idc_autosize_0p6pf" in e for e in errors)


def test_checker_rejects_zero_lc_product(tmp_path: Path) -> None:
    work = tmp_path / "repo"
    shutil.copytree(ROOT / "examples", work / "examples")
    manifest_path = work / "examples" / "evidence_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    for entry in manifest["entries"]:
        if entry["id"] == "benchmarks/06_lc_5mhz_resonator":
            entry["result"]["value"] = 0.0
    manifest_path.write_text(json.dumps(manifest))
    errors = _checker().check(work)
    assert any("benchmarks/06_lc_5mhz_resonator" in e for e in errors)


def test_manifest_schema_is_v2_and_every_result_carries_taxonomy() -> None:
    """F1: the index schema is v2 and every result names its error class plus
    either a justified bound or the reason no bound can be justified."""
    manifest = json.loads((ROOT / "examples" / "evidence_manifest.json").read_text())
    assert manifest["schema"] == "textlayout.examples-evidence.v2"
    for entry in manifest["entries"]:
        result = entry["result"]
        assert result["error_class"] in {"solver", "modelling", "geometry", "unknown"}
        assert "error_bound_pct" in result
        if result["error_bound_pct"] is None:
            assert result["error_bound_reason"].strip()
        else:
            assert result["error_bound_pct"] >= 0


def _mutated_manifest(tmp_path: Path, entry_id: str, **result_updates: object) -> Path:
    work = tmp_path / "repo"
    shutil.copytree(ROOT / "examples", work / "examples")
    manifest_path = work / "examples" / "evidence_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    for entry in manifest["entries"]:
        if entry["id"] == entry_id:
            entry["result"].update(result_updates)
    manifest_path.write_text(json.dumps(manifest))
    return work


def test_checker_rejects_showcase_entry_missing_error_class(tmp_path: Path) -> None:
    """F1 anchor: the audit must fail on a showcase entry lacking the field."""
    work = tmp_path / "repo"
    shutil.copytree(ROOT / "examples", work / "examples")
    manifest_path = work / "examples" / "evidence_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    for entry in manifest["entries"]:
        if entry["id"] == "showcase/02_cpw_50ohm":
            del entry["result"]["error_class"]
    manifest_path.write_text(json.dumps(manifest))
    errors = _checker().check(work)
    assert any("showcase/02_cpw_50ohm" in e and "error_class" in e for e in errors)


def test_checker_rejects_unknown_unbounded_promotion(tmp_path: Path) -> None:
    """F1: unknown + unbounded cannot sit above SIMULATION_EXECUTED, so a
    PHYSICS_VERIFIED showcase entry reclassified that way must fail."""
    work = _mutated_manifest(
        tmp_path,
        "showcase/05_quarter_wave_resonator_6ghz",
        error_class="unknown",
        error_bound_reason="cause not yet localised",
    )
    errors = _checker().check(work)
    assert any(
        "showcase/05_quarter_wave_resonator_6ghz" in e
        and "cannot be promoted above SIMULATION_EXECUTED" in e
        for e in errors
    )


def test_checker_rejects_null_bound_without_reason(tmp_path: Path) -> None:
    work = _mutated_manifest(
        tmp_path, "showcase/01_idc_0p6pf", error_bound_reason=""
    )
    errors = _checker().check(work)
    assert any(
        "showcase/01_idc_0p6pf" in e and "error_bound_reason" in e for e in errors
    )


def test_checker_rejects_manifest_bound_drift_from_canonical(tmp_path: Path) -> None:
    work = _mutated_manifest(
        tmp_path, "solver_benchmarks/palace_cavity_te101", error_bound_pct=0.5
    )
    errors = _checker().check(work)
    assert any(
        "palace_cavity_te101" in e and "error_bound_pct" in e for e in errors
    )
