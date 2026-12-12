"""Regression tests for scripts/run_goppl_cpw.py (PR #139 Codex review).

P1: the oxide-patch mesh build wrote the oxide tets under both physical
tags 1 (substrate) and 3 (oxide) because occ.fragment reports the patch
in both input mappings. The small-mesh test builds an oxide-patch mesh
and parses the written .msh: no tetrahedron may appear under two
physical tags. It fails on the pre-fix script (800 duplicated tets at
this size) and passes after it.

P2: the reported f0 must come from the identified CPW mode, not
modes[0]. The selection helper is unit-tested, and the two corrected
L2 records are checked against their own mode lists and the F5
variant matrix.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from collections import defaultdict
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "run_goppl_cpw.py"
DIAG_DIR = REPO_ROOT / "simulation" / "gallery-paper-devices" / "goppl-cpw-diag"

pytest.importorskip("gmsh")

from textlayout.simulation.goppl_diagnostics import f5_variant_matrix  # noqa: E402


def _load_script():
    spec = importlib.util.spec_from_file_location("run_goppl_cpw_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["run_goppl_cpw_test"] = module
    spec.loader.exec_module(module)
    return module


def _tet_physical_tags(mesh_path: Path) -> dict[frozenset[int], set[int]]:
    """Map each tetrahedron's node set to the physical tags it is written under."""
    lines = mesh_path.read_text(encoding="utf-8").splitlines()
    start = lines.index("$Elements")
    count = int(lines[start + 1])
    tags_by_tet: dict[frozenset[int], set[int]] = defaultdict(set)
    for line in lines[start + 2 : start + 2 + count]:
        parts = line.split()
        element_type, n_tags = int(parts[1]), int(parts[2])
        if element_type != 4:  # tetrahedron (Gmsh element type 4)
            continue
        physical = int(parts[3])
        nodes = frozenset(int(n) for n in parts[3 + n_tags :])
        tags_by_tet[nodes].add(physical)
    return tags_by_tet


class TestSelectCpwMode:
    @pytest.fixture()
    def script(self):
        return _load_script()

    @staticmethod
    def _modes():
        return [
            {"index": 1, "frequency_ghz": 7.960652819216},
            {"index": 2, "frequency_ghz": 8.534007358107},
            {"index": 3, "frequency_ghz": 12.19403648748},
        ]

    def test_returns_the_identified_mode_not_modes_zero(self, script) -> None:
        mode = script.select_cpw_mode(self._modes(), 2)
        assert mode["index"] == 2
        assert mode["frequency_ghz"] == pytest.approx(8.534007358107)

    def test_default_index_one_still_works(self, script) -> None:
        assert script.select_cpw_mode(self._modes(), 1)["index"] == 1

    def test_missing_index_raises_instead_of_silently_using_another_mode(self, script) -> None:
        with pytest.raises(ValueError, match="not among Palace modes"):
            script.select_cpw_mode(self._modes(), 4)


class TestOxidePatchMesh:
    def test_oxide_tets_are_not_written_under_substrate_too(self, tmp_path: Path) -> None:
        script = _load_script()
        model = script.build_model(
            mesh_scale=4.0, solver_order=1, target_ghz=4.0, mode_count=4, oxide=True
        )
        mesh_path = tmp_path / "goppl_cpw_scale_4.msh"
        script.build_mesh(
            model,
            mesh_path,
            substrate_um=500.0,
            vacuum_um=500.0,
            length_um=2000.0,
            oxide_patch_half_width_um=100.0,
        )
        tags_by_tet = _tet_physical_tags(mesh_path)
        oxide_tets = {nodes for nodes, tags in tags_by_tet.items() if 3 in tags}
        assert oxide_tets, "oxide patch produced no tetrahedra; test is vacuous"
        duplicated = {nodes: tags for nodes, tags in tags_by_tet.items() if len(tags) > 1}
        assert not duplicated, (
            f"{len(duplicated)} tetrahedra written under >1 physical tag "
            f"(e.g. {next(iter(duplicated.values()))}); the oxide volume "
            "must belong to exactly one physical group"
        )


class TestL2RecordsReportCpwMode:
    @pytest.mark.parametrize(
        ("record", "expected_f0"),
        [
            ("l2-length-half-box-fixed", 8.534007358),
            ("l2-length-half", 8.498979985),
        ],
    )
    def test_record_reports_the_cpw_mode(self, record: str, expected_f0: float) -> None:
        result = json.loads((DIAG_DIR / record / "results.json").read_text())
        modes = {m["index"]: m["frequency_ghz"] for m in result["modes"]}
        # The CPW fundamental is mode 2 (VTU-identified); modes[0] is
        # slotline-like and must not be the reported f0.
        assert result["cpw_mode_index"] == 2
        assert result["our_simulated_ghz"] == modes[2]
        assert result["our_simulated_ghz"] == pytest.approx(expected_f0, abs=1e-9)
        assert result["our_simulated_ghz"] != modes[1]
        assert result["cpw_mode_identification"].startswith("VTU-identified")
        # Comparison percentages derive from the selected mode.
        for key, reference in (
            ("error_vs_measured_pct", 5.8491),
            ("error_vs_paper_sim_pct", 5.753),
            ("error_vs_prior_openems_pct", 5.1895),
        ):
            assert result[key] == pytest.approx(
                100.0 * (result["our_simulated_ghz"] - reference) / reference
            )

    def test_records_agree_with_the_f5_variant_matrix(self) -> None:
        matrix = {v.name: v for v in f5_variant_matrix()}
        for record, name in (
            ("l2-length-half-box-fixed", "strip L=5.69 mm, box fixed"),
            ("l2-length-half", "strip L=5.69 mm, box halved"),
        ):
            result = json.loads((DIAG_DIR / record / "results.json").read_text())
            assert result["our_simulated_ghz"] == pytest.approx(matrix[name].f0_ghz, abs=1e-9)
