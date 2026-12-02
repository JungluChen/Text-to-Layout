"""Minimal Palace energy-field EPR comparison — experimental, not validated.

The harness compares the analytical surface-scaling EPR estimate against
participations parsed from a Palace field-energy export. No Palace binary
is executed here: with no binary installed (the normal CI case) the test
below uses a small fixed-mesh *fixture* export and labels it as such.
Nothing in this file claims validation of either EPR side.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from textlayout.epr.palace_comparison import (
    PALACE_COMPARISON_STATUS_EXPERIMENTAL,
    PALACE_COMPARISON_STATUS_UNAVAILABLE,
    compare_palace_epr,
    find_palace_executable,
)
from textlayout.schemas.dsl import LayoutSpec

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_EXPORT = (
    REPO_ROOT / "tests" / "fixtures" / "palace_field_energy_fixed_mesh.json"
)

RESONATOR_SPEC = LayoutSpec(
    component="QuarterWaveResonator",
    technology="generic_2metal",
    target={"frequency_ghz": 6.0},
    parameters={
        "center_width_um": 10.0,
        "gap_um": 6.0,
        "length_um": 4918.4652,
        "coupling_gap_um": 4.0,
    },
    origin=[0.0, 0.0],
)


def test_palace_binary_absent_in_this_environment() -> None:
    """Records the environment fact the fixture test depends on.

    If a Palace binary ever appears on PATH, the fixture test below still
    uses the fixture (it never executes the binary); this test then fails
    as a signal to re-examine that assumption, not as a validation claim.
    """
    assert find_palace_executable() is None
    assert shutil.which("palace") is None


def test_palace_epr_comparison_with_fixed_mesh_fixture() -> None:
    """Harness math works end-to-end on the fixed-mesh fixture export."""
    assert FIXTURE_EXPORT.is_file()
    comparison = compare_palace_epr(
        RESONATOR_SPEC,
        frequency_ghz=6.0,
        palace_export_path=FIXTURE_EXPORT,
    )
    # Labelling: experimental, never validated, fixture provenance stated.
    assert comparison.status == PALACE_COMPARISON_STATUS_EXPERIMENTAL
    assert comparison.validated is False
    assert any("NOT VALIDATED" in note for note in comparison.notes)
    assert any("fixture" in note.lower() or "export" in note.lower() for note in comparison.notes)
    assert comparison.provenance["palace_execution"] == "not executed by this harness"
    assert comparison.palace is not None
    assert comparison.palace.status == "FIELD_ENERGY_IMPORTED"

    # The fixture participations are p = E_region / E_total; check the
    # substrate channel independently of the harness code.
    total_j = 9.0e-14 + 1.2e-16 + 9.0e-17 + 6.0e-17
    substrate = next(r for r in comparison.palace.participations if r.region == "substrate")
    assert substrate.p_electric == pytest.approx(9.0e-14 / total_j, rel=1e-12)

    # Per-region differences are computed against the analytical side and
    # recorded; agreement is NOT asserted — the two models are both
    # uncalibrated, so a large difference is a diagnostic, not a failure.
    assert len(comparison.region_diffs) == 4
    assert {d.region for d in comparison.region_diffs} == {
        "substrate",
        "metal_substrate",
        "substrate_air",
        "metal_air",
    }
    for diff in comparison.region_diffs:
        assert diff.abs_diff == pytest.approx(
            abs(diff.p_palace - diff.p_analytical), rel=1e-12
        )
        assert diff.rel_diff is not None
    assert comparison.max_rel_diff == pytest.approx(
        max(d.rel_diff for d in comparison.region_diffs if d.rel_diff is not None),
        rel=1e-12,
    )


def test_palace_epr_comparison_without_export_is_unavailable() -> None:
    """No export -> no comparison, analytical side only, still not validated."""
    comparison = compare_palace_epr(RESONATOR_SPEC, frequency_ghz=6.0)
    assert comparison.status == PALACE_COMPARISON_STATUS_UNAVAILABLE
    assert comparison.validated is False
    assert comparison.palace is None
    assert comparison.region_diffs == []
    assert comparison.max_rel_diff is None
    assert comparison.analytical.status == "EPR_ANALYTICAL_ONLY"
    assert any("No Palace field-energy export" in note for note in comparison.notes)


def test_palace_epr_comparison_rejects_missing_export_path(tmp_path: Path) -> None:
    """An explicitly named but absent export fails loudly instead of comparing."""
    with pytest.raises(FileNotFoundError, match="not found"):
        compare_palace_epr(
            RESONATOR_SPEC,
            frequency_ghz=6.0,
            palace_export_path=tmp_path / "no_such_export.json",
        )
