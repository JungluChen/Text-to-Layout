"""FasterCap typed adapter: absent-tool honesty, sphere execution, reference.

The deterministic tests run without FasterCap installed: they exercise the
missing-binary path, the strict stdout parser on canned solver output,
the icosphere mesh generation, and the adapter's run path behind a stub
``FasterCap`` binary that prints a canned capacitance matrix derived from
the analytic isolated-sphere value. The stub is a POSIX script, so the
stub-execution tests skip on Windows (where FasterCap runs via WSL, not
natively). The live test runs the adapter against the real pinned
FasterCap 6.0.7 binary; it runs only with TEXTLAYOUT_FASTERCAP_LIVE=1
and skips (never fails) when the binary is absent.
"""

from __future__ import annotations

import json
import math
import os
import stat
import sys
from pathlib import Path
from typing import TypedDict

import pytest

from textlayout.integrations import load_targets
from textlayout.integrations.inventory import (
    FOUND,
    MISSING,
    load_probe_specs,
    probe_target,
)
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult
from textlayout.solvers.fastercap_adapter import (
    EPSILON_0_F_PER_M,
    FASTERCAP_COMMIT,
    FASTERCAP_ENV_VAR,
    FASTERCAP_SOURCE_SHA256,
    FASTERCAP_VERSION,
    GATE_MAX_REL_CAP_ERROR,
    SPHERE_PANEL_COUNT,
    SPHERE_RADIUS_M,
    FasterCapAdapter,
    analytic_capacitance_f,
    assess_fastercap_run,
    discover_fastercap,
    fastercap_available,
    icosphere_triangles,
    parse_capacitance_matrix_stdout,
    sphere_input_text,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_RUN = ROOT / "docs/progress/evidence/2026-12-03-000237/fastercap_run.json"


def _neutralize_fastercap_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Remove every ambient FasterCap discovery surface for hermetic tests.

    FasterCap is discovered from ``TEXTLAYOUT_FASTERCAP``, the repository
    ``.tools`` tree, PATH, and the ``$HOME/.cache/textlayout-fastercap``
    install record. All four are neutralized here; the hermetic tests
    below must not depend on a FasterCap binary that happens to be
    installed on the machine running the suite.
    """

    monkeypatch.delenv(FASTERCAP_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path))
    # ``discover_fastercap`` also consults $HOME/.cache/textlayout-fastercap;
    # point HOME at the empty tmp dir so a real install on the test machine
    # cannot leak into the hermetic tests (USERPROFILE covers Windows).
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``FasterCapAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="FasterCapProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _write_stub_fastercap(path: Path, *, failing: bool = False) -> Path:
    """Write a stub ``FasterCap`` executable that mimics the binary's surface.

    ``-bv`` reports the pinned version; a ``-b -a0.01 <input>.lst`` run
    prints a canned FasterCap stdout whose last capacitance matrix is the
    analytic isolated-sphere value shifted by +5e-4, inside the adapter
    gate. A failing stub exits 3 without writing a matrix.
    """

    capacitance = analytic_capacitance_f() * (1.0 + 5e-4)
    script = (
        # Use the running interpreter as the shebang: the hermetic tests
        # neutralize PATH (so no real FasterCap can leak in), and
        # ``#!/usr/bin/env python3`` cannot resolve python3 under that
        # PATH, so the stub could never execute and fastercap_available()
        # was always False in CI.
        f"#!{sys.executable}\n"
        '"""Stub FasterCap binary for adapter tests (never a real solve)."""\n'
        "import sys\n"
        "\n"
        f"CAPACITANCE = {capacitance!r}\n"
        "STDOUT = (\n"
        "    'Running FasterCap version 6.0.7\\n'\n"
        "    'Capacitance matrix is:\\n'\n"
        "    'Dimension 1 x 1\\n'\n"
        "    f'g1_sphere {CAPACITANCE:.12e}\\n'\n"
        ")\n"
        "if __name__ == '__main__':\n"
        "    args = sys.argv[1:]\n"
        "    if '-bv' in args:\n"
        f"        print('FasterCap version {FASTERCAP_VERSION}')\n"
        "        raise SystemExit(0)\n"
        f"    if {failing!r}:\n"
        "        print('stub fastercap: simulated failure', file=sys.stderr)\n"
        "        raise SystemExit(3)\n"
        "    print(STDOUT, end='')\n"
        "    raise SystemExit(0)\n"
    )
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_fastercap_is_an_executable_probe() -> None:
    spec = load_probe_specs()[13]
    assert spec.executables == ("FasterCap", "fastercap", "FastCap")
    assert spec.env_var == FASTERCAP_ENV_VAR
    assert spec.kind == "executable"
    assert not spec.modules


def test_probe_reports_missing_without_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fastercap_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 13)
    probe = probe_target(target, load_probe_specs()[13], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "executable"
    assert "not located" in probe.detail


def test_probe_reports_found_with_stub_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fastercap_discovery(tmp_path, monkeypatch)
    stub = _write_stub_fastercap(tmp_path / "FasterCap")
    monkeypatch.setenv(FASTERCAP_ENV_VAR, str(stub))
    target = next(t for t in load_targets() if t.id == 13)
    probe = probe_target(target, load_probe_specs()[13], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path == str(stub)


# --- Adapter shape and absent-binary honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = FasterCapAdapter()
    assert adapter.name == "fastercap"
    for method in (
        "discover",
        "available",
        "prepare",
        "execute",
        "run",
        "parse",
        "verify",
        "to_evidence",
    ):
        assert callable(getattr(adapter, method))


def test_absent_binary_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fastercap_discovery(tmp_path, monkeypatch)
    assert discover_fastercap() is None
    assert fastercap_available() is False
    adapter = FasterCapAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "fastercap"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "fastercap_smoke_input.json").is_file()
    assert (tmp_path / "probe-run" / "sphere.lst").is_file()
    assert (tmp_path / "probe-run" / "sphere.txt").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_fastercap_version"] == FASTERCAP_VERSION
    assert evidence["source_pin"] == FASTERCAP_COMMIT
    assert evidence["source_archive_sha256"] == FASTERCAP_SOURCE_SHA256


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fastercap_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = FasterCapAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fastercap_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="fastercap", readiness_level=2, reason="no dir"
    )
    result = FasterCapAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Analytic reference and mesh sanity (C5, no binary needed) ---------------


def test_analytic_capacitance_matches_first_principles_value() -> None:
    assert analytic_capacitance_f() == pytest.approx(
        4.0 * math.pi * EPSILON_0_F_PER_M * SPHERE_RADIUS_M, rel=1e-12
    )
    assert analytic_capacitance_f() == pytest.approx(1.112650056e-10, rel=1e-9)
    assert analytic_capacitance_f() * 1e12 == pytest.approx(111.2650056, rel=1e-9)


def test_icosphere_mesh_is_closed_and_on_the_unit_sphere() -> None:
    triangles = icosphere_triangles()
    assert len(triangles) == SPHERE_PANEL_COUNT
    vertices = {vertex for triangle in triangles for vertex in triangle}
    assert len(vertices) == 642
    for vertex in vertices:
        radius = math.sqrt(sum(component * component for component in vertex))
        assert radius == pytest.approx(1.0, rel=1e-12)
    edges: dict[tuple[tuple[float, float, float], tuple[float, float, float]], int] = {}
    for triangle in triangles:
        for i in range(3):
            edge = tuple(sorted((triangle[i], triangle[(i + 1) % 3])))
            edges[edge] = edges.get(edge, 0) + 1
    assert len(edges) == 1920
    assert all(count == 2 for count in edges.values())


def test_sphere_input_text_follows_documented_format() -> None:
    list_text, panel_text = sphere_input_text()
    assert list_text.splitlines()[0].startswith("*")
    assert "C sphere.txt 1.0 0 0 0" in list_text
    panel_lines = [line for line in panel_text.splitlines() if line.startswith("T ")]
    assert len(panel_lines) == SPHERE_PANEL_COUNT
    for line in panel_lines:
        tokens = line.split()
        assert tokens[0] == "T" and tokens[1] == "sphere"
        assert len(tokens) == 11
        assert all(math.isfinite(float(token)) for token in tokens[2:])


# --- Strict stdout parser (C4, no binary needed) -----------------------------


def test_parser_takes_last_matrix_when_auto_refinement_prints_several() -> None:
    text = (
        "Capacitance matrix is:\n"
        "Dimension 1 x 1\n"
        "g1_sphere -1.000000000000e-010\n"
        "Capacitance matrix is:\n"
        "Dimension 1 x 1\n"
        "g1_sphere 1.112650056000e-010\n"
    )
    matrix = parse_capacitance_matrix_stdout(text)
    assert matrix == [[pytest.approx(1.112650056e-10)]]


def test_parser_accepts_two_conductor_maxwell_matrix() -> None:
    text = (
        "Capacitance matrix is:\n"
        "Dimension 2 x 2\n"
        "g1_mycube 8.267570000000e-011 -2.738190000000e-011\n"
        "g2_mycube -2.738070000000e-011 8.268040000000e-011\n"
    )
    matrix = parse_capacitance_matrix_stdout(text)
    assert matrix[0][0] == pytest.approx(8.26757e-11)
    assert matrix[0][1] == pytest.approx(-2.73819e-11)


def test_parser_rejects_missing_heading() -> None:
    with pytest.raises(ValueError, match="missing 'Capacitance matrix is"):
        parse_capacitance_matrix_stdout("no matrix here\n")


def test_parser_rejects_non_physical_diagonal() -> None:
    text = "Capacitance matrix is:\nDimension 1 x 1\ng1_sphere -1.000000000000e-010\n"
    with pytest.raises(ValueError, match="not positive"):
        parse_capacitance_matrix_stdout(text)


def test_parser_rejects_positive_off_diagonal() -> None:
    text = (
        "Capacitance matrix is:\n"
        "Dimension 2 x 2\n"
        "g1_a 8.000000000000e-011 2.000000000000e-011\n"
        "g2_b -2.000000000000e-011 8.000000000000e-011\n"
    )
    with pytest.raises(ValueError, match="positive"):
        parse_capacitance_matrix_stdout(text)


# --- Stub-binary execution path (C4, deterministic, no real FasterCap) -------


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub FasterCap binary is a POSIX script; on Windows FasterCap runs via WSL",
)
def test_stub_fastercap_execute_path_passes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fastercap_discovery(tmp_path, monkeypatch)
    stub = _write_stub_fastercap(tmp_path / "FasterCap")
    monkeypatch.setenv(FASTERCAP_ENV_VAR, str(stub))
    assert fastercap_available() is True
    adapter = FasterCapAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["rel_cap_error"] == pytest.approx(5e-4, rel=1e-6)
    assert result.extracted_quantities["capacitance_f"] == pytest.approx(
        analytic_capacitance_f(), rel=GATE_MAX_REL_CAP_ERROR
    )
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.rel_cap_error == pytest.approx(5e-4, rel=1e-6)
    assert assessment.return_code == 0
    assert assessment.solver_success is True


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub FasterCap binary is a POSIX script; on Windows FasterCap runs via WSL",
)
def test_stub_fastercap_failing_run_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fastercap_discovery(tmp_path, monkeypatch)
    stub = _write_stub_fastercap(tmp_path / "FasterCap", failing=True)
    monkeypatch.setenv(FASTERCAP_ENV_VAR, str(stub))
    adapter = FasterCapAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "return code 3" in result.reason
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


# --- Strict parsing of the retained real run output (C4/C5) ------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = FasterCapAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.rel_cap_error <= GATE_MAX_REL_CAP_ERROR
    assert assessment.capacitance_f == pytest.approx(1.10954e-10, rel=1e-9)
    assert assessment.analytic_capacitance_f == pytest.approx(
        analytic_capacitance_f(), rel=1e-12
    )
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_tampered_run_is_a_mismatch_not_a_pass(tmp_path: Path) -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    record["results"]["rel_cap_error"] = 0.5
    tampered = tmp_path / "fastercap_run.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    assessment = assess_fastercap_run(json.loads(tampered.read_bytes()))
    assert assessment.all_gates_pass is False
    assert assessment.rel_cap_error == pytest.approx(0.5)


def test_parse_truncated_output_raises(tmp_path: Path) -> None:
    truncated = tmp_path / "fastercap_run.json"
    truncated.write_bytes(RETAINED_RUN.read_bytes()[:100])
    with pytest.raises(ValueError):
        FasterCapAdapter().parse(truncated)


def test_retained_stdout_is_independently_re_readable() -> None:
    """The retained stdout parses with the adapter parser to the run's value."""

    stdout_path = RETAINED_RUN.parent / "fastercap.stdout.txt"
    text = stdout_path.read_text(encoding="utf-8")
    matrix = parse_capacitance_matrix_stdout(text)
    assert len(matrix) == 1 and len(matrix[0]) == 1
    assert matrix[0][0] == pytest.approx(1.10954e-10, rel=1e-9)


# --- Live test (real binary; opt-in only) -------------------------------------


def test_live_fastercap_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the adapter against the real pinned FasterCap 6.0.7, when present.

    Runs only with TEXTLAYOUT_FASTERCAP_LIVE=1; skips (never fails) when
    the binary is absent.
    """

    if os.environ.get("TEXTLAYOUT_FASTERCAP_LIVE") != "1":
        pytest.skip("live FasterCap test needs TEXTLAYOUT_FASTERCAP_LIVE=1")
    if not fastercap_available():
        pytest.skip("pinned FasterCap 6.0.7 binary not discovered")
    adapter = FasterCapAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=1800)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["capacitance_f"] == pytest.approx(
        analytic_capacitance_f(), rel=GATE_MAX_REL_CAP_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
