"""The examples evidence index must stay falsifiable against the artifacts.

Regression guards for the 2026-12-06 audit findings: benchmark 06's
layout.json was not a valid LayoutSpec (string target), and showcase 02's
index limitation cited a withdrawn extracted value as the active result.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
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
    assert len(indexed) == 17
    assert "benchmarks/06_lc_5mhz_resonator" in indexed
    assert "showcase/05_quarter_wave_resonator_6ghz" in indexed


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
