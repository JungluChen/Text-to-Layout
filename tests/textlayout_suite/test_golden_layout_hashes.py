"""Golden-layout hash regression for the seven generators.

Each generator, run through the default workflow with fixed inputs, must
produce byte-identical geometry (polygons + bounding box) on every run.
The hash pins the deterministic contract DSL -> geometry: if a refactor
changes any emitted coordinate, this test fails loudly.

What is hashed: ``{"component", "polygons", "bbox_um"}`` from the workflow
JSON artifact, canonicalised with ``sort_keys=True`` and hashed with
SHA-256. Metadata (Z0, capacitance, ...) is deliberately NOT hashed:
those values are covered by the first-principles tests, and hashing them
would couple this regression to analytical-model churn. Ports are not in
the JSON artifact, so they are not hashed either.

Fixed inputs (traceable, not invented):
- IDC / CPW / SpiralInductor / QuarterWaveResonator / SQUID: the committed
  ``examples/benchmarks/<folder>/layout.json`` specs (01..05).
- TestStructure: ``LayoutSpec(component=\"TestStructure\", parameters={})``.
- TestChip: ``LayoutSpec(component=\"TestChip\", {\"tile_width_um\": 2000.0,
  \"tile_height_um\": 2000.0})``.

Regenerating the fixture: run with ``TEXTLAYOUT_UPDATE_GOLDENS=1``. That
writes ``tests/fixtures/golden_layout_hashes.json`` and the test passes
trivially; only do it when a deliberate geometry change is intended, and
review the diff — a hash change with no intended geometry change is a
regression, not a fixture update.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from textlayout import LayoutSpec, build_default_workflow

ROOT = Path(__file__).resolve().parents[2]
BENCHMARKS = ROOT / "examples" / "benchmarks"
FIXTURE = ROOT / "tests" / "fixtures" / "golden_layout_hashes.json"

#: (component, benchmark folder or None, explicit parameters or None)
GOLDEN_CASES: tuple[tuple[str, str | None, dict | None], ...] = (
    ("IDC", "01_idc_0p6pf", None),
    ("CPW", "02_cpw_50ohm", None),
    ("SpiralInductor", "03_spiral_inductor", None),
    ("QuarterWaveResonator", "04_quarter_wave_resonator", None),
    ("SQUID", "05_squid_loop", None),
    ("TestStructure", None, {}),
    ("TestChip", None, {"tile_width_um": 2000.0, "tile_height_um": 2000.0}),
)


def _spec_for(component: str, folder: str | None, parameters: dict | None) -> LayoutSpec:
    if folder is not None:
        return LayoutSpec.model_validate_json(
            (BENCHMARKS / folder / "layout.json").read_text(encoding="utf-8")
        )
    return LayoutSpec(component=component, parameters=parameters or {})


def _layout_hash(component: str, folder: str | None, parameters: dict | None) -> str:
    workflow = build_default_workflow()
    result = workflow.run(_spec_for(component, folder, parameters), formats=("json",))
    assert result.report.passed, f"{component}: workflow report did not pass"
    doc = json.loads(result.artifacts["json"])
    payload = {
        "component": component,
        "polygons": doc["polygons"],
        "bbox_um": doc["bbox_um"],
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _expected() -> dict[str, str]:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert data["schema"] == "textlayout.golden-layout-hashes.v1"
    return dict(data["hashes"])


def test_golden_layout_hashes() -> None:
    computed = {
        component: _layout_hash(component, folder, parameters)
        for component, folder, parameters in GOLDEN_CASES
    }
    if os.environ.get("TEXTLAYOUT_UPDATE_GOLDENS") == "1":
        data = {
            "schema": "textlayout.golden-layout-hashes.v1",
            "hashes": computed,
            "cases": [
                {"component": c, "benchmark": f, "parameters": p}
                for c, f, p in GOLDEN_CASES
            ],
        }
        FIXTURE.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return
    expected = _expected()
    assert set(computed) == set(expected), (
        f"golden cases changed: extra={set(computed) - set(expected)}, "
        f"missing={set(expected) - set(computed)}"
    )
    for component, digest in computed.items():
        assert digest == expected[component], (
            f"{component}: layout hash changed "
            f"(got {digest}, expected {expected[component]}). "
            "If the geometry change was deliberate, regenerate with "
            "TEXTLAYOUT_UPDATE_GOLDENS=1 and review the diff."
        )
