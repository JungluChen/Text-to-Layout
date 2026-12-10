"""SQDMetal Tier-1 replication: spec validation, analytic checks, harness."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from textlayout._legacy.paper_benchmarks import _run_one
from textlayout.mesh.gmsh_pipeline import gmsh_available
from textlayout.solvers.palace.benchmark_sqdmetal import (
    analytic_checks,
    build_nb_geometry,
    build_s1_geometry,
    build_s3_geometry,
    fit_extrapolation,
    load_spec,
    mesh_structure,
    parse_capacitance_matrix,
    order_modes_by_participation,
    parse_palace_dof,
    run_sqdmetal_tier1,
    serpentine_arms,
    structure_fem_model,
)

ROOT = Path(__file__).resolve().parents[2]
SPEC_DIR = ROOT / "benchmarks" / "papers" / "SQDMetal_2025"


def test_spec_loads_and_matches_paper() -> None:
    spec, expected = load_spec(SPEC_DIR)
    assert spec["paper_id"] == "SQDMetal_2025"
    assert spec["model"] == "sqdmetal_tier1"
    assert float(spec["parameters"]["materials"]["substrate_permittivity"]) == 11.45
    assert (
        float(spec["parameters"]["structures"]["s1_single_cpw"]["resonator_length_um"])
        == 6012.0
    )
    assert (
        float(
            spec["parameters"]["structures"]["s2_cpw_feedline"]["resonator_length_um"]
        )
        == 8475.0
    )
    assert len(expected["eigenmode_table_i"]["rows"]) == 6
    assert len(expected["capacitance_table_ii"]["rows"]) == 5
    assert len(expected["nb_table_iii"]["rows"]) == 5
    # Paper Table I spot values, transcribed verbatim.
    rows = expected["eigenmode_table_i"]["rows"]
    assert rows[0]["palace_amr_o2_ghz"] == 9.993
    assert rows[0]["ansys_ghz"] == 10.004
    assert rows[0]["comsol_ghz"] == 9.991
    assert rows[0]["palace_amr_o2_dof"] == 69301924


def test_analytic_checks_pass() -> None:
    spec, expected = load_spec(SPEC_DIR)
    checks = analytic_checks(spec, expected)
    assert checks["eps_eff"]["computed"] == 6.225
    assert checks["cpw_z0_10_6_ohm"]["computed"] == pytest.approx(50.94, abs=0.01)
    failed = [name for name, check in checks.items() if not check["passed"]]
    assert not failed, failed


def test_paper_suite_entry_passes() -> None:
    spec, expected = load_spec(SPEC_DIR)
    result = _run_one(spec, expected)
    assert result["status"] == "passed", result
    assert result["checks"]["table_percent_recomputation_within_0p02pp"]


def test_serpentine_centreline_length_is_exact() -> None:
    rects, _, pitch = serpentine_arms(6012.0, 4800.0, 2400.0, strip_width_um=10.0)
    arms = [r for r in rects if r.y1 - r.y0 == pytest.approx(10.0)]
    turns = len(rects) - len(arms)
    total = sum(r.x1 - r.x0 for r in arms) + turns * pitch
    assert total == pytest.approx(6012.0, abs=1.0)
    assert all(-2400 / 2 <= r.y0 and r.y1 <= 2400 / 2 for r in rects)
    assert all(-4800 / 2 <= r.x0 and r.x1 <= 4800 / 2 for r in rects)


def test_nb_geometry_recovers_lengths_from_paper_frequencies() -> None:
    spec, _ = load_spec(SPEC_DIR)
    geometry = build_nb_geometry(spec, "nb1")
    assert "RECOVERED" in " ".join(geometry.notes)
    strip = next(face for face in geometry.metal if face.role == "resonator")
    xs = [x for x, _ in strip.polygon]
    ys = [y for _, y in strip.polygon]
    assert max(ys) - min(ys) == pytest.approx(4592.8 - 100.0, abs=0.5)
    assert max(xs) - min(xs) == pytest.approx(10.0)


def test_s3_geometry_has_jj_port_and_four_electrodes() -> None:
    spec, _ = load_spec(SPEC_DIR)
    geometry = build_s3_geometry(spec)
    assert geometry.electrodes == ["u", "b", "r", "g"]
    assert len(geometry.ports) == 1
    assert geometry.ports[0].inductance_nh == 11.0
    roles = {face.role for face in geometry.metal}
    assert {"pad_upper", "pad_lower", "resonator", "ground"} <= roles


def test_s3_geometry_is_exact_notebook_device() -> None:
    """Gap 1: notebook + Qiskit Metal defaults, not the legacy approximation."""
    spec, _ = load_spec(SPEC_DIR)
    geometry = build_s3_geometry(spec)
    m = geometry.measurements
    # Chip 2.8 x 2.0 mm centred at (0.5, 0.1) mm; box margins 10% per side.
    assert (m["chip_x0_um"], m["chip_x1_um"]) == (-900.0, 1900.0)
    assert (m["chip_y0_um"], m["chip_y1_um"]) == (-900.0, 1100.0)
    assert (m["box_x0_um"], m["box_x1_um"]) == (-1180.0, 2180.0)
    assert (m["box_y0_um"], m["box_y1_um"]) == (-1100.0, 1300.0)
    assert geometry.substrate_thickness_um == 750.0
    # TransmonPocket defaults: pads 425 x 90, gap 30, pocket 650 x 650.
    assert m["pad_width_um"] == 425.0
    assert m["pad_height_um"] == 90.0
    assert m["pad_gap_um"] == 30.0
    assert m["pocket_width_um"] == 650.0
    assert m["pocket_height_um"] == 650.0
    upper = next(f for f in geometry.metal if f.role == "pad_upper")
    xs = [x for x, _ in upper.polygon]
    ys = [y for _, y in upper.polygon]
    assert (min(xs), max(xs), min(ys), max(ys)) == (-212.5, 212.5, 15.0, 105.0)
    # Readout connection pad 200 x 30 at x[12.5, 212.5], y[120, 150]
    # (15 um above the upper pad); pin at (425, 195).
    assert (m["connector_pad_x0_um"], m["connector_pad_x1_um"]) == (12.5, 212.5)
    assert (m["connector_pad_y0_um"], m["connector_pad_y1_um"]) == (120.0, 150.0)
    assert (m["readout_pin_x_um"], m["readout_pin_y_um"]) == (425.0, 195.0)
    assert m["open_to_ground_x_um"] == 1750.0
    # RouteMeander: 6 mm total (QRoute length convention), wiggle extent
    # from connect_meandered + adjust_length.
    assert m["route_length_um"] == pytest.approx(6000.0, abs=0.1)
    assert m["route_top_y_um"] == pytest.approx(618.24, abs=0.01)
    assert m["route_bottom_y_um"] == pytest.approx(-228.24, abs=0.01)
    # JJ port: inductor_width 20 x pad_gap 30, LJ = 11 nH, CJ = 0.
    port = geometry.ports[0]
    assert (port.rect.x1 - port.rect.x0, port.rect.y1 - port.rect.y0) == (20.0, 30.0)
    assert port.capacitance_ff == 0.0
    # Ground subtract qgeometry: pocket, connector-wire slot, route slot,
    # OpenToGround box.
    assert len(geometry.cuts) == 4
    assert geometry.box is not None


def test_prepare_only_writes_configs_without_a_solver(tmp_path: Path) -> None:
    out = tmp_path / "sqdmetal"
    result = run_sqdmetal_tier1(
        out,
        spec_dir=SPEC_DIR,
        structures=("s1_single_cpw",),
        mesh_scales=(8.0,),
        prepare_only=True,
    )
    assert result.status == "PREPARED_SOLVER_ABSENT"
    assert (out / "spec.json").is_file()
    assert (out / "comparison.json").is_file()
    assert (out / "report.md").is_file()
    assert (out / "manifest.json").is_file()
    config = json.loads(
        (out / "s1_single_cpw" / "mesh-8" / "palace_eigenmode.json").read_text()
    )
    assert config["Problem"]["Type"] == "Eigenmode"
    assert config["Model"]["Mesh"] == "mesh.msh"
    assert config["Solver"]["Order"] == 2
    comparison = json.loads((out / "comparison.json").read_text())
    assert comparison["comparison"]["replicated"] is False
    assert "NOT EXECUTED" in (out / "report.md").read_text()


@pytest.mark.skipif(
    not gmsh_available(), reason="gmsh SDK not installed (install the `fem` extra)"
)
def test_prepare_only_writes_electrostatic_config_for_s3(tmp_path: Path) -> None:
    out = tmp_path / "sqdmetal"
    result = run_sqdmetal_tier1(
        out,
        spec_dir=SPEC_DIR,
        structures=("s3_transmon_resonator",),
        mesh_scales=(14.0,),
        prepare_only=True,
    )
    assert result.status == "PREPARED_SOLVER_ABSENT"
    comparison = json.loads((out / "comparison.json").read_text())
    points = comparison["structures"]["s3_transmon_resonator"]["points"]
    if not any(p.get("status") in ("PREPARED", "EXECUTED") for p in points):
        pytest.skip(f"no S3 mesh generated in this run: {points}")
    config = json.loads(
        (
            out / "s3_transmon_resonator" / "electro-14" / "palace_electrostatic.json"
        ).read_text()
    )
    assert config["Problem"]["Type"] == "Electrostatic"
    assert len(config["Boundaries"]["Terminal"]) == 4
    assert config["Boundaries"]["Ground"]["Attributes"] == [21, 22]


@pytest.mark.skipif(
    not gmsh_available(), reason="gmsh SDK not installed (install the `fem` extra)"
)
def test_mesh_s1_coarse_generates_tetrahedra(tmp_path: Path) -> None:
    spec, _ = load_spec(SPEC_DIR)
    geometry = build_s1_geometry(spec)
    model = structure_fem_model(
        geometry, spec, mesh_scale=8.0, solver_order=2, mode_count=1, target_ghz=10.0
    )
    result = mesh_structure(geometry, model, tmp_path / "s1.msh", solver_order=2)
    assert result.element_count > 0
    assert result.minimum_quality > 0.0
    assert result.dof_estimate > result.element_count
    text = (tmp_path / "s1.msh").read_text(encoding="utf-8", errors="replace")
    for name in ("substrate", "vacuum", "metal_10", "metal_13", "package_walls", "lid"):
        assert name in text


def test_structure_fem_model_test3c_options() -> None:
    """Gap-1 test 3c (ch. 23 §4.6): the local-refinement switches are
    recorded in the FEM model and off by default."""
    spec, _ = load_spec(SPEC_DIR)
    geometry = build_s3_geometry(spec)
    default = structure_fem_model(
        geometry, spec, mesh_scale=10.0, solver_order=2, mode_count=3, target_ghz=6.0
    )
    targets = {r.target for r in default.mesh.refinements}
    assert "gap_local_refinement" not in targets
    assert "ground_conductor_edges" not in targets
    refined = structure_fem_model(
        geometry,
        spec,
        mesh_scale=10.0,
        solver_order=2,
        mode_count=3,
        target_ghz=6.0,
        gap_local_refine_um=2.0,
        include_ground_edges=True,
    )
    by_target = {r.target: r for r in refined.mesh.refinements}
    assert by_target["gap_local_refinement"].characteristic_length == 2.0
    assert by_target["gap_local_refinement"].growth_distance == 8.0
    assert by_target["ground_conductor_edges"].characteristic_length == 20.0
    assert by_target["ground_conductor_edges"].growth_distance == 80.0
    regions = {r.name for r in refined.mesh_regions}
    assert {"gap_local_refinement", "ground_conductor_edges"} <= regions
    with pytest.raises(ValueError, match="gap_local_refine_um must be positive"):
        structure_fem_model(
            geometry,
            spec,
            mesh_scale=10.0,
            solver_order=2,
            mode_count=3,
            target_ghz=6.0,
            gap_local_refine_um=0.0,
        )


@pytest.mark.skipif(
    not gmsh_available(), reason="gmsh SDK not installed (install the `fem` extra)"
)
def test_mesh_s3_gap_refinement_adds_elements(tmp_path: Path) -> None:
    """Gap-1 test 3c: the 2 um gap field must actually refine the mesh.

    Regression: Mesh.MeshSizeMin was the edge size (20 um at scale 10),
    which silently clamped the gap field to 20 um, so gap 2/3/4 um meshes
    came out byte-identical to the ground-tube-only mesh. The gap mesh
    must have strictly more tetrahedra than the ground-only mesh.
    """
    spec, _ = load_spec(SPEC_DIR)
    geometry = build_s3_geometry(spec)
    ground_model = structure_fem_model(
        geometry,
        spec,
        mesh_scale=14.0,
        solver_order=2,
        mode_count=3,
        target_ghz=6.0,
        include_ground_edges=True,
    )
    ground = mesh_structure(
        geometry, ground_model, tmp_path / "s3-ground.msh", solver_order=2
    )
    gap_model = structure_fem_model(
        geometry,
        spec,
        mesh_scale=14.0,
        solver_order=2,
        mode_count=3,
        target_ghz=6.0,
        gap_local_refine_um=2.0,
        include_ground_edges=True,
    )
    gap = mesh_structure(geometry, gap_model, tmp_path / "s3-gap.msh", solver_order=2)
    assert gap.element_count > ground.element_count
    assert gap.dof_estimate > ground.dof_estimate


def test_extrapolation_recovers_continuum_limit() -> None:
    # Points exactly on f(m) = 10.0 - 0.5 * m with m = DoF^(-1/3).
    points = [(1_000_000, 9.995), (8_000_000, 9.9975), (64_000_000, 9.99875)]
    fit = fit_extrapolation(points)
    assert fit is not None
    assert fit["extrapolated"] == pytest.approx(10.0, abs=1e-9)
    assert fit["r_squared"] == pytest.approx(1.0, abs=1e-9)
    assert fit_extrapolation([(100_000, 9.9)]) is None


def test_parse_palace_dof() -> None:
    log = (
        "Assembling system matrices, number of global unknowns:\n"
        " H1 (p = 2): 143757, ND (p = 2): 606088, RT (p = 2): 792723\n"
        " Level 0 (p = 1): 121400 unknowns\n"
    )
    assert parse_palace_dof(log) == 606088
    assert parse_palace_dof("no unknowns here") is None


def test_mode_ordering_by_jj_participation() -> None:
    # Gap-1 run 47662403195 scale 10: resonator is mode 3, not mode 2.
    freqs, parts = order_modes_by_participation(
        [6.015454931569, 9.105195383472, 9.192219797149],
        [-0.9925089534013, 2.097780206788e-06, 0.002482516339245],
    )
    assert freqs[0] == pytest.approx(6.015454931569)
    assert freqs[1] == pytest.approx(9.192219797149)
    assert parts is not None and abs(parts[0]) > 0.99
    # Without participations: sorted ascending (previous behaviour).
    freqs2, parts2 = order_modes_by_participation([9.5, 6.2], None)
    assert freqs2 == [6.2, 9.5]
    assert parts2 is None


def test_parse_capacitance_matrix(tmp_path: Path) -> None:
    (tmp_path / "terminal-Cm.csv").write_text(
        "i, C_m[i][1] (F), C_m[i][2] (F)\n"
        "1.00e+00, +7.603480364677e-13, +4.770975738888e-13\n"
        "2.00e+00, +4.770975738888e-13, +2.001315885967e-12\n",
        encoding="utf-8",
    )
    matrix = parse_capacitance_matrix(tmp_path)
    assert matrix is not None
    assert matrix[(1, 2)] == pytest.approx(4.770975738888e-13)
    assert parse_capacitance_matrix(tmp_path / "missing") is None


def test_cli_prepare_only(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from textlayout.cli import _cmd_simulate_sqdmetal_tier1

    out = tmp_path / "cli"
    args = argparse.Namespace(
        out=str(out),
        structures="s1_single_cpw",
        mesh_scales="8.0",
        solver_order=2,
        processes=1,
        timeout=60.0,
        max_dofs=2_000_000,
        max_rss_gib=12.0,
        prepare_only=True,
    )
    assert _cmd_simulate_sqdmetal_tier1(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "PREPARED_SOLVER_ABSENT"


@pytest.mark.skipif(
    not gmsh_available(), reason="gmsh SDK not installed (install the `fem` extra)"
)
def test_cli_prepare_only_order1_writes_order1_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Order-1 trend mode: the Palace config carries Order 1 and the DoF
    estimate uses the first-order Nedelec count (6 per tet, not 20)."""
    from textlayout.cli import _cmd_simulate_sqdmetal_tier1

    out = tmp_path / "cli-o1"
    args = argparse.Namespace(
        out=str(out),
        structures="s1_single_cpw",
        mesh_scales="8.0",
        solver_order=1,
        processes=1,
        timeout=60.0,
        max_dofs=2_000_000,
        max_rss_gib=12.0,
        prepare_only=True,
    )
    assert _cmd_simulate_sqdmetal_tier1(args) == 0
    config = json.loads(
        (out / "s1_single_cpw" / "mesh-8" / "palace_eigenmode.json").read_text()
    )
    assert config["Solver"]["Order"] == 1
    comparison = json.loads((out / "comparison.json").read_text())
    point = comparison["structures"]["s1_single_cpw"]["points"][0]
    assert point["status"] == "PREPARED"
    assert point["dof_estimate"] == 6 * point["element_count"]


#: A parseable Palace eigenvalue file: two modes, as ``postpro/eig.csv``.
STALE_EIG_CSV = (
    "m,Re{f} (GHz),Im{f} (GHz),Q,error (bkwd),error (abs)\n"
    "1,6.225,0.0,1000,1e-11,1e-12\n"
    "2,9.507,0.0,1000,1e-11,1e-12\n"
)


def _fake_palace_run(monkeypatch: pytest.MonkeyPatch, *, return_code: int, eig_csv: str | None):
    """Replace ``run_palace`` with a stub writing fresh logs (and, when the
    invocation "succeeds", a fresh ``postpro/eig.csv``)."""
    from textlayout.solvers.palace import benchmark_sqdmetal as bench
    from textlayout.solvers.palace.models import PalaceRun

    def fake_run_palace(capability, config_path, *, cwd, timeout_seconds,
                        processes, max_rss_bytes, extra_args=None):
        (cwd / "palace.stdout.txt").write_text(
            "Palace run (stub)\n", encoding="utf-8"
        )
        (cwd / "palace.stderr.txt").write_text("", encoding="utf-8")
        if eig_csv is not None:
            (cwd / "postpro").mkdir(parents=True, exist_ok=True)
            (cwd / "postpro" / "eig.csv").write_text(eig_csv, encoding="utf-8")
        return PalaceRun(
            command=["palace", config_path.name],
            return_code=return_code,
            runtime_seconds=1.0,
            stdout_path=cwd / "palace.stdout.txt",
            stderr_path=cwd / "palace.stderr.txt",
            output_dir=cwd,
        )

    monkeypatch.setattr(bench, "run_palace", fake_run_palace)
    return bench


class TestStaleEigenvalueOutputs:
    def test_a_failed_attempt_does_not_inherit_a_stale_eig_csv(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Codex PR #136: rerunning the harness in the same output directory
        # must not classify a failed invocation as CONVERGED on the previous
        # attempt's frequencies.
        from textlayout.solvers.palace.models import PalaceCapability

        run_dir = tmp_path / "eigen-14"
        (run_dir / "postpro").mkdir(parents=True)
        (run_dir / "postpro" / "eig.csv").write_text(STALE_EIG_CSV, encoding="utf-8")
        (run_dir / "palace.json").write_text("{}\n", encoding="utf-8")
        bench = _fake_palace_run(monkeypatch, return_code=1, eig_csv=None)
        attempt = bench._run_eigenmode_attempt(
            PalaceCapability(executable="palace"),
            run_dir,
            timeout_seconds=60.0,
            processes=1,
            max_rss_gib=1.0,
        )
        assert attempt["outcome"].outcome == "SOLVER_FAILED"
        assert attempt["outcome"].eig_csv_present is False
        assert attempt["modes"] is None

    def test_a_successful_attempt_reads_its_own_eig_csv(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Guard against a fix that stops parsing eig.csv altogether: a
        # successful invocation's own output is still read, and the stale
        # frequencies are not.
        from textlayout.solvers.palace.models import PalaceCapability

        run_dir = tmp_path / "eigen-14"
        (run_dir / "postpro").mkdir(parents=True)
        (run_dir / "postpro" / "eig.csv").write_text(STALE_EIG_CSV, encoding="utf-8")
        (run_dir / "palace.json").write_text("{}\n", encoding="utf-8")
        fresh_eig_csv = (
            "m,Re{f} (GHz),Im{f} (GHz),Q,error (bkwd),error (abs)\n"
            "1,5.0,0.0,1000,1e-11,1e-12\n"
            "2,8.0,0.0,1000,1e-11,1e-12\n"
        )
        bench = _fake_palace_run(monkeypatch, return_code=0, eig_csv=fresh_eig_csv)
        attempt = bench._run_eigenmode_attempt(
            PalaceCapability(executable="palace"),
            run_dir,
            timeout_seconds=60.0,
            processes=1,
            max_rss_gib=1.0,
        )
        assert attempt["outcome"].outcome == "CONVERGED"
        assert attempt["modes"] is not None
        assert [mode.frequency_ghz for mode in attempt["modes"]] == [5.0, 8.0]
