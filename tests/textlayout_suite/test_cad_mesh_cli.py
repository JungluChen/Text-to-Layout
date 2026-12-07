"""CLI tests for `textlayout cad`, `textlayout mesh` and `textlayout setup`.

Fixed reference geometry only — no solver runs. `mesh generate` runs
without gmsh installed, so it must report SKIPPED_SOLVER_ABSENT honestly
and exit 1.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from textlayout.cad import CadDocument
from textlayout.cli import main


def _cad_doc(tmp_path: Path) -> Path:
    doc = CadDocument("cli-cpw")
    doc.add_shape("cpw", "M1", x0=0.0, x1=1000.0, cy=0.0, w=10.0, gap=6.0, ground=100.0)
    return doc.save(tmp_path / "doc.json")


def test_cad_new_drc_export(tmp_path: Path, capsys) -> None:
    out = tmp_path / "new.json"
    assert main(["cad", "new", "fresh", "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["state"] == "Draft"
    capsys.readouterr()  # drain the `cad new` confirmation line

    doc_path = _cad_doc(tmp_path)
    assert main(["cad", "drc", str(doc_path), "--profile", "P1", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is True
    assert payload["profile"] == "P1"

    bad = CadDocument("bad")
    bad.add_shape("rect", "M1", x0=0.0, y0=0.0, x1=100.0, y1=1.0)
    bad_path = bad.save(tmp_path / "bad.json")
    assert main(["cad", "drc", str(bad_path), "--profile", "P1"]) == 1

    json_out = tmp_path / "geom.json"
    assert main(["cad", "export", str(doc_path), "--out", str(json_out), "--format", "json"]) == 0
    geometry = json.loads(json_out.read_text(encoding="utf-8"))
    assert geometry["schema"] == "textlayout.geometry.v1"
    assert len(geometry["polygons"]) == 3

    gds_out = tmp_path / "layout.gds"
    assert main(["cad", "export", str(doc_path), "--out", str(gds_out), "--format", "gds"]) == 0
    assert gds_out.stat().st_size > 0


def test_cad_export_refuses_failing_document(tmp_path: Path, capsys) -> None:
    # Codex review on PR #115 / AGENTS.md invariant 3: failed
    # verification never exports. A 1 um rect fails P1, so export must
    # exit 1 and write nothing; the same rect passes P3, so an explicit
    # --profile P3 export succeeds.
    bad = CadDocument("bad")
    bad.add_shape("rect", "M1", x0=0.0, y0=0.0, x1=100.0, y1=1.0)
    bad_path = bad.save(tmp_path / "bad.json")
    out = tmp_path / "bad.gds"
    assert main(["cad", "export", str(bad_path), "--out", str(out), "--format", "gds"]) == 1
    assert not out.exists()
    payload = json.loads(capsys.readouterr().err)
    assert payload["error"] == "DrcFailed"
    assert payload["profile"] == "P1"
    assert main(
        ["cad", "export", str(bad_path), "--out", str(out), "--format", "gds",
         "--profile", "P3"]
    ) == 0
    assert out.stat().st_size > 0


def test_cad_export_transmon_to_gds(tmp_path: Path) -> None:
    # Codex review on PR #115: the transmon junction used to be drawn
    # on "M1_JJ", which GENERIC_2METAL does not define, so GDS export
    # rejected it even when DRC passed. It now maps to "JJ".
    doc = CadDocument("transmon")
    doc.add_shape(
        "transmon", "M1", cx=0.0, cy=0.0, pad_w=200.0, pad_h=100.0,
        gap=30.0, jj_w=20.0, jj_h=30.0,
    )
    doc_path = doc.save(tmp_path / "transmon.json")
    out = tmp_path / "transmon.gds"
    assert main(["cad", "export", str(doc_path), "--out", str(out), "--format", "gds"]) == 0
    assert out.stat().st_size > 0


def test_mesh_classify_preset_preserves_explicit_axis_size(capsys) -> None:
    # Codex review on PR #115: preset + --cell-size-x-um used to
    # silently discard the axis size and classify an isotropic spec.
    # The explicit size is now preserved (and the spec is labelled
    # custom, not the preset), so the worst-axis rules judge it.
    code = main(
        [
            "mesh", "classify", "--preset", "fine",
            "--frequency-ghz", "6.0", "--smallest-feature-um", "6.0",
            "--cell-size-x-um", "100", "--json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["spec"]["cell_size_x_um"] == 100.0
    assert payload["spec"]["preset"] == "custom"
    assert payload["classification"]["elements_across_feature"] == pytest.approx(0.06)
    assert payload["classification"]["label"] == "coarse"


def test_mesh_generate_preset_with_axis_size_rejected(tmp_path: Path, capsys) -> None:
    # The preserved axis size reaches to_controls(), which rejects
    # anisotropic specs instead of meshing something else.
    doc_path = _cad_doc(tmp_path)
    code = main(
        [
            "mesh", "generate", "--cad", str(doc_path), "--out", str(tmp_path / "mesh3"),
            "--preset", "fine", "--frequency-ghz", "6.0",
            "--smallest-feature-um", "6.0", "--cell-size-x-um", "100",
        ]
    )
    assert code == 2
    assert "Anisotropic" in json.loads(capsys.readouterr().err)["message"]


def test_mesh_classify_cli(tmp_path: Path, capsys) -> None:
    code = main(
        [
            "mesh", "classify", "--preset", "fine",
            "--frequency-ghz", "6.0", "--smallest-feature-um", "6.0", "--json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["classification"]["label"] == "medium"  # no GCI: capped
    assert payload["classification"]["elements_across_feature"] == 5.0
    assert payload["spec"]["cell_size_um"] == 1.2

    code = main(
        [
            "mesh", "classify", "--cell-size-um", "50",
            "--frequency-ghz", "6.0", "--smallest-feature-um", "6.0",
            "--has-jj", "--element-order", "1",
        ]
    )
    assert code == 0
    assert "Order-1" in capsys.readouterr().out

    # Custom thresholds re-classify live.
    code = main(
        [
            "mesh", "classify", "--cell-size-um", "2.0",
            "--frequency-ghz", "6.0", "--smallest-feature-um", "6.0", "--json",
            "--thresholds-json", '{"elements_across_feature_medium": 4.0}',
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["classification"]["label"] == "coarse"

    # GCI from the S3 two-point reference: 5.11% -> coarse (no asymptotic range).
    code = main(
        [
            "mesh", "classify", "--cell-size-um", "1.2",
            "--frequency-ghz", "6.0", "--smallest-feature-um", "6.0", "--json",
            "--gci-two", "6.015455,5.917179", "--gci-ratio", "1.4", "--assumed-order", "2",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["gci"]["gci_fine_pct"] == pytest.approx(5.11, rel=1e-2)


def test_mesh_ladder_cli(capsys) -> None:
    assert main(
        [
            "mesh", "ladder", "--preset", "fine",
            "--frequency-ghz", "6.0", "--smallest-feature-um", "6.0",
            "--steps", "3", "--ratio", "1.4", "--json",
        ]
    ) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["steps"] == 3
    cells = [spec["cell_size_um"] for spec in payload["specs"]]
    assert cells[0] > cells[1] > cells[2] == 1.2
    assert main(["mesh", "ladder", "--cell-size-um", "10", "--ratio", "1.1"]) == 2


def test_mesh_generate_without_gmsh(tmp_path: Path, capsys) -> None:
    doc_path = _cad_doc(tmp_path)
    out = tmp_path / "mesh"
    code = main(
        [
            "mesh", "generate", "--cad", str(doc_path), "--out", str(out),
            "--cell-size-um", "50",
        ]
    )
    assert code == 1  # gmsh absent: honest skip, not a fake mesh
    manifest = json.loads((out / "mesh-manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "SKIPPED_SOLVER_ABSENT"
    assert (out / "model.geo").is_file()
    assert "openEMS" in capsys.readouterr().out  # planned-note is printed


def test_mesh_generate_rejects_anisotropic(tmp_path: Path, capsys) -> None:
    # Codex review on PR #115: per-axis sizes that differ from the
    # uniform cell must be rejected, not silently discarded.
    doc_path = _cad_doc(tmp_path)
    code = main(
        [
            "mesh", "generate", "--cad", str(doc_path), "--out", str(tmp_path / "mesh2"),
            "--cell-size-um", "50", "--cell-size-x-um", "1",
        ]
    )
    assert code == 2
    payload = json.loads(capsys.readouterr().err)
    assert "Anisotropic" in payload["message"]


def test_setup_cli(tmp_path: Path, capsys) -> None:
    assert main(["setup", "list", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    by_tool = {row["tool"]: row for row in rows}
    assert by_tool["gmsh"]["runnable"] is True
    assert by_tool["palace"]["runnable"] is False

    # Without --confirm only the plan is shown; nothing is installed.
    assert main(["setup", "install", "gmsh"]) == 1
    assert "planned" in capsys.readouterr().out
    assert main(["setup", "install", "not-a-tool"]) == 1


def test_mesh_prepare_openems_adopts_spec(tmp_path: Path, capsys) -> None:
    # The mesh setting must reach the simulation: the fine preset's cell
    # lands in the driver's fine region and in openems_model.json.
    root = Path(__file__).resolve().parents[2]
    layout = root / "examples" / "benchmarks" / "02_cpw_50ohm" / "layout.json"
    out = tmp_path / "openems"
    code = main(
        [
            "mesh", "prepare-openems", "--layout", str(layout), "--out", str(out),
            "--preset", "fine", "--frequency-ghz", "6.0", "--smallest-feature-um", "6.0",
            "--json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "input_files_prepared"
    assert payload["mesh"]["fdtd_grid_um"]["fine_um"] == 1.2
    assert payload["mesh"]["classification"]["label"] == "medium"
    driver = (out / "openems_model.m").read_text(encoding="utf-8")
    assert "mesh.y = SmoothMeshLines([4.6 5.8 10.2 11.4], 1.2, 1.3, 0);" in driver
    assert (out / "openems_model.json").is_file()


def test_mesh_prepare_openems_rejects_unsupported_component(tmp_path: Path, capsys) -> None:
    root = Path(__file__).resolve().parents[2]
    layout = root / "examples" / "benchmarks" / "01_idc_0p6pf" / "layout.json"
    code = main(
        [
            "mesh", "prepare-openems", "--layout", str(layout),
            "--out", str(tmp_path / "idc"), "--cell-size-um", "2.0",
        ]
    )
    assert code == 2
    assert "cannot drive an FDTD grid" in capsys.readouterr().err
