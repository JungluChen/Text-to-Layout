"""Tests for the desktop workbench snapshot core (no Qt required)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from textlayout.app.snapshot import (
    PARAM_FIELDS,
    SnapshotError,
    draft_digest,
    is_stale,
    load_snapshot,
    ribbon_stages,
    validate_parameters,
)
from textlayout.generators.cpw import CPWGenerator
from textlayout.knowledge import default_technology_library
from textlayout.schemas.dsl.cpw import CPWSpec

SNAPSHOT_DIR = Path(__file__).resolve().parents[2] / "web" / "assets"


def test_load_snapshot_ok() -> None:
    snapshot = load_snapshot(SNAPSHOT_DIR)
    assert snapshot.revision == "7b70d2c8fdbb7df54a6b68f6e99d3edad04a8888f562d078ab8b4610dd9a408c"
    assert snapshot.revision_short == "7b70d2c8fdbb"
    assert snapshot.technology == "generic_2metal"
    assert "50 ohm coplanar waveguide" in snapshot.prompt
    assert snapshot.parameters == {
        "center_width_um": 10.0,
        "gap_um": 6.0,
        "length_um": 1000.0,
        "ground_width_um": 50.0,
    }
    assert len(snapshot.geometry["polygons"]) == 3


def test_load_snapshot_rejects_tampered_file(tmp_path: Path) -> None:
    copied = tmp_path / "assets"
    shutil.copytree(SNAPSHOT_DIR, copied)
    layout_path = copied / "layout.json"
    text = layout_path.read_text(encoding="utf-8")
    layout_path.write_text(text.replace("10.0", "11.0", 1), encoding="utf-8")
    with pytest.raises(SnapshotError, match="SHA-256"):
        load_snapshot(copied)


def test_load_snapshot_missing_manifest(tmp_path: Path) -> None:
    with pytest.raises(SnapshotError, match="manifest"):
        load_snapshot(tmp_path)


def test_ribbon_stages_from_real_fields() -> None:
    snapshot = load_snapshot(SNAPSHOT_DIR)
    stages = ribbon_stages(snapshot)
    assert [stage.name for stage in stages] == [
        "Inputs",
        "Geometry checks",
        "Solver output",
        "Reference comparison",
    ]
    assert stages[0].status == "Original retained inputs"
    assert stages[1].status == "pass"
    assert stages[2].status == "input_files_prepared"
    assert "solver_executed: False" in stages[2].detail
    assert "Process exit status: Unknown" in stages[2].detail
    assert stages[3].status == "Unknown"
    assert "Missing reference-comparison evidence" in stages[3].detail


def test_stale_rules() -> None:
    snapshot = load_snapshot(SNAPSHOT_DIR)
    original = snapshot.parameters
    assert not is_stale(snapshot.prompt, dict(original), snapshot)
    assert is_stale(snapshot.prompt + " ", dict(original), snapshot)
    edited = dict(original)
    edited["gap_um"] = 7.0
    assert is_stale(snapshot.prompt, edited, snapshot)
    assert not is_stale(snapshot.prompt, dict(original), snapshot)


def test_validate_parameters() -> None:
    valid, parsed = validate_parameters(
        {"center_width_um": 10.0, "gap_um": 6.0, "length_um": 1000.0, "ground_width_um": 50.0}
    )
    assert valid and parsed["gap_um"] == 6.0
    for bad in (0.0, -1.0, float("nan"), float("inf"), "wide", None):
        values = {key: 10.0 for key, _label, _unit in PARAM_FIELDS}
        values["gap_um"] = bad  # type: ignore[assignment]
        assert validate_parameters(values) == (False, {})
    missing = {key: 10.0 for key, _label, _unit in PARAM_FIELDS}
    del missing["gap_um"]
    assert validate_parameters(missing) == (False, {})


def test_draft_digest_stable_and_changes() -> None:
    snapshot = load_snapshot(SNAPSHOT_DIR)
    first = draft_digest(snapshot.prompt, snapshot.parameters)
    assert first == draft_digest(snapshot.prompt, dict(snapshot.parameters))
    edited = dict(snapshot.parameters)
    edited["gap_um"] = 7.0
    assert draft_digest(snapshot.prompt, edited) != first


def test_regenerated_geometry_matches_retained() -> None:
    """Generate Layout must use the real generator, not a copy of the polygons."""
    snapshot = load_snapshot(SNAPSHOT_DIR)
    spec = CPWSpec(**snapshot.parameters)
    tech = default_technology_library().get("generic_2metal")
    geometry = CPWGenerator().generate(spec, tech, (0.0, 0.0))
    retained = snapshot.geometry["polygons"]
    assert len(geometry.polygons) == len(retained) == 3
    for polygon, retained_polygon in zip(geometry.polygons, retained, strict=True):
        assert polygon.layer == retained_polygon["layer"]
        assert [(float(px), float(py)) for px, py in polygon.points] == [
            (float(x), float(y)) for x, y in retained_polygon["points"]
        ]
