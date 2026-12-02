"""Palace typed adapter: absent-tool honesty, cavity2d execution, reference.

The deterministic tests run without Palace installed: they exercise the
missing-binary path, the strict run-record parser on the retained real
run output, and the adapter's run path behind a stub ``palace`` binary
that writes canned solver-owned ``eig.csv``/``domain-E.csv`` outputs
derived from the analytic rectangular-cavity values. The stub is a POSIX
script, so the stub-execution tests skip on Windows (where Palace runs
via WSL, not natively). The live test runs the adapter against the real
pinned Palace 0.17.0 binary and the real official cavity2d inputs; it
runs only with TEXTLAYOUT_PALACE_LIVE=1 and skips (never fails) when the
binary or the example inputs are absent.
"""

from __future__ import annotations

import hashlib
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
from textlayout.solvers.palace_adapter import (
    CAVITY2D_CONFIG,
    CAVITY2D_MESH,
    GATE_MAX_REL_FREQ_ERROR,
    GATE_MAX_REL_Q_ERROR,
    GATE_MODE_COUNT,
    PALACE_COMMIT,
    PALACE_ENV_VAR,
    PALACE_EXAMPLES_ENV_VAR,
    PALACE_SOURCE_SHA256,
    PALACE_VERSION,
    PalaceAdapter,
    analytic_frequencies_ghz,
    analytic_q,
    assess_palace_run,
    discover_palace,
    palace_available,
    resolve_cavity2d_dir,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_RUN = ROOT / "docs/progress/evidence/2026-12-02-223210/palace_run.json"
RETAINED_EIG = ROOT / "docs/progress/evidence/2026-12-02-223210/eig.csv"
COMMITTED_CONFIG = ROOT / "external_tools" / "palace" / "smoke" / "eigenmode" / "cavity2d.json"


def _neutralize_palace_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient Palace discovery surface for hermetic absent tests.

    Palace is discovered from ``TEXTLAYOUT_PALACE``, ``palace`` on PATH,
    the repository ``.tools`` tree, and the install record read by
    ``detect_palace``. All four are neutralized here; the hermetic tests
    below must not depend on a Palace binary that happens to be installed
    on the machine running the suite.
    """

    monkeypatch.delenv(PALACE_ENV_VAR, raising=False)
    monkeypatch.delenv(PALACE_EXAMPLES_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    # ``resolve_cavity2d_dir`` also consults $HOME/.cache/textlayout-palace;
    # point HOME at the empty tmp dir so a real install on the test machine
    # cannot leak into the hermetic tests (USERPROFILE covers Windows).
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(
        "textlayout.solvers.palace.capability._INSTALL_RECORD",
        tmp_path / "install.json",
    )
    monkeypatch.setattr("textlayout.simulation.runners._ROOT", tmp_path)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``PalaceAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="PalaceProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _write_stub_palace(path: Path, *, failing: bool = False, extra_modes: bool = False) -> Path:
    """Write a stub ``palace`` executable that mimics the binary's surface.

    ``--version``/``--help``/``-h`` (and no arguments) report the pinned
    version; a ``-serial <config>.json`` run writes canned Palace-owned
    ``eig.csv``/``domain-E.csv`` outputs under ``postpro/eigenmode`` in
    the current directory. The canned frequencies sit 5e-9 above the
    analytic values, inside the adapter gates. A failing stub exits 3
    without writing outputs. With ``extra_modes`` the stub also writes
    the real (3,0) and (3,1) cavity modes, mirroring the isolated 0.17.0
    build, which converges seven eigenpairs for the five requested.
    """

    frequencies = [f * (1.0 + 5e-9) for f in analytic_frequencies_ghz()]
    if extra_modes:
        base = analytic_frequencies_ghz()[0]
        frequencies.extend([3.0 * base * (1.0 + 5e-9), base * math.sqrt(13.0) * (1.0 + 5e-9)])
    rows = "\n".join(
        f" {i + 1:.2e},        +{freq:.12e},        +{freq * 0.0002:.12e},"
        f"        +2.500000100000e+03,        +1.000000000000e-12,"
        "        +1.000000000000e-10"
        for i, freq in enumerate(frequencies)
    )
    script = (
        # Use the running interpreter as the shebang: the hermetic tests
        # neutralize PATH (so no real Palace can leak in), and
        # ``#!/usr/bin/env python3`` cannot resolve python3 under that
        # PATH, so the stub could never execute and palace_available()
        # was always False in CI.
        f"#!{sys.executable}\n"
        '"""Stub Palace binary for adapter tests (never a real solve)."""\n'
        "import sys\n"
        "from pathlib import Path\n\n"
        f"FREQS = {frequencies!r}\n"
        f"ROWS = {rows!r}\n"
        "HEADER = (\n"
        "    '        m,                Re{f} (GHz),                Im{f} (GHz),'\n"
        "    '                          Q,              Error (Bkwd.),"
        "               Error (Abs.)'\n"
        ")\n"
        "DOMAIN_HEADER = (\n"
        "    '        m,                 E_elec (J),                  E_mag (J),'\n"
        "    '                  E_cap (J),                  E_ind (J),"
        "              E_elec[1] (J),'\n"
        "    '                  p_elec[1],               E_mag[1] (J),"
        "                   p_mag[1]'\n"
        ")\n"
        "DOMAIN_ROW = (\n"
        "    ' 1.00e+00,        +1.667820475991e-09,        +9.439395519031e-17,'\n"
        "    '        +0.000000000000e+00,        +0.000000000000e+00,'\n"
        "    '        +1.667820475991e-09,        +1.000000000000e+00,'\n"
        "    '        +9.439395519031e-17,        +1.000000000000e+00'\n"
        ")\n"
        "if __name__ == '__main__':\n"
        "    args = sys.argv[1:]\n"
        "    if not args or any(a in ('--version', '--help', '-h') for a in args):\n"
        f"        print('Palace version {PALACE_VERSION}')\n"
        "        raise SystemExit(0)\n"
        f"    if {failing!r}:\n"
        "        print('stub palace: simulated failure', file=sys.stderr)\n"
        "        raise SystemExit(3)\n"
        "    out = Path.cwd() / 'postpro' / 'eigenmode'\n"
        "    out.mkdir(parents=True, exist_ok=True)\n"
        "    (out / 'eig.csv').write_text(HEADER + chr(10) + ROWS + chr(10), encoding='utf-8')\n"
        "    (out / 'domain-E.csv').write_text(\n"
        "        DOMAIN_HEADER + chr(10) + DOMAIN_ROW + chr(10), encoding='utf-8'\n"
        "    )\n"
        "    print('stub palace: wrote canned eigenmode outputs')\n"
        "    raise SystemExit(0)\n"
    )
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _fixture_example_dir(tmp_path: Path) -> Path:
    """Example inputs for the stub run: the committed config, fixture mesh.

    The mesh is a fixture (the real upstream mesh is downloaded at install
    time, not committed); the test rewrites the prepared input hashes to
    match these fixture files, so the adapter's hash check still runs.
    """

    example = tmp_path / "cavity2d"
    (example / "mesh").mkdir(parents=True)
    (example / CAVITY2D_CONFIG).write_bytes(COMMITTED_CONFIG.read_bytes())
    (example / CAVITY2D_MESH).write_bytes(b"fixture mesh (not a real mesh)\n")
    return example


def _retarget_prepared_input(prepared: SimulationResult, example: Path) -> None:
    """Point the prepared input hashes at the fixture example files."""

    assert prepared.output_dir is not None
    payload_path = Path(prepared.artifacts["input"])
    payload = json.loads(payload_path.read_bytes())
    payload["config_sha256"] = hashlib.sha256(
        (example / CAVITY2D_CONFIG).read_bytes()
    ).hexdigest()
    payload["mesh_sha256"] = hashlib.sha256((example / CAVITY2D_MESH).read_bytes()).hexdigest()
    payload_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_palace_is_an_executable_probe() -> None:
    spec = load_probe_specs()[11]
    assert spec.executables == ("palace", "palace.exe")
    assert spec.env_var == PALACE_ENV_VAR
    assert spec.kind == "executable"
    assert not spec.modules


def test_probe_reports_missing_without_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_palace_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 11)
    probe = probe_target(target, load_probe_specs()[11], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "executable"
    assert "not located" in probe.detail


def test_probe_reports_found_with_stub_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_palace_discovery(tmp_path, monkeypatch)
    stub = _write_stub_palace(tmp_path / "palace")
    monkeypatch.setenv(PALACE_ENV_VAR, str(stub))
    target = next(t for t in load_targets() if t.id == 11)
    probe = probe_target(target, load_probe_specs()[11], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path == str(stub)


# --- Adapter shape and absent-binary honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = PalaceAdapter()
    assert adapter.name == "palace"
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
    _neutralize_palace_discovery(tmp_path, monkeypatch)
    assert discover_palace() is None
    assert palace_available() is False
    adapter = PalaceAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "palace"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "palace_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_palace_version"] == PALACE_VERSION
    assert evidence["source_pin"] == PALACE_COMMIT
    assert evidence["source_archive_sha256"] == PALACE_SOURCE_SHA256


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_palace_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = PalaceAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_palace_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="palace", readiness_level=2, reason="no dir"
    )
    result = PalaceAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub palace binary is a POSIX script; on Windows Palace runs via WSL",
)
def test_execute_with_present_binary_but_no_example_inputs_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_palace_discovery(tmp_path, monkeypatch)
    stub = _write_stub_palace(tmp_path / "palace")
    monkeypatch.setenv(PALACE_ENV_VAR, str(stub))
    assert palace_available() is True
    assert resolve_cavity2d_dir() is None
    adapter = PalaceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "example inputs were not found" in result.reason


# --- Analytic reference sanity (C5, no binary needed) ------------------------


def test_analytic_frequencies_match_first_principles_values() -> None:
    assert analytic_frequencies_ghz() == pytest.approx(
        (
            0.10393433454965234,
            0.20786866909930468,
            0.20786866909930468,
            0.23240423724922762,
            0.2939706910326818,
        ),
        rel=1e-12,
    )
    assert analytic_q() == pytest.approx(2500.0)


# --- Stub-binary execution path (C4, deterministic, no real Palace) ----------


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub palace binary is a POSIX script; on Windows Palace runs via WSL",
)
def test_stub_palace_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_palace_discovery(tmp_path, monkeypatch)
    stub = _write_stub_palace(tmp_path / "palace")
    example = _fixture_example_dir(tmp_path)
    monkeypatch.setenv(PALACE_ENV_VAR, str(stub))
    monkeypatch.setenv(PALACE_EXAMPLES_ENV_VAR, str(example))
    assert palace_available() is True
    assert resolve_cavity2d_dir() == example
    adapter = PalaceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    _retarget_prepared_input(prepared, example)
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["mode_count"] == GATE_MODE_COUNT
    assert result.extracted_quantities["max_rel_freq_error"] == pytest.approx(5e-9, rel=1e-6)
    assert result.extracted_quantities["max_rel_q_error"] == pytest.approx(4e-8, rel=1e-6)
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.mode_count == GATE_MODE_COUNT
    assert assessment.return_code == 0
    assert assessment.solver_success is True


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub palace binary is a POSIX script; on Windows Palace runs via WSL",
)
def test_stub_palace_extra_modes_assesses_lowest_five(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A solver returning extra converged modes still passes on the lowest five.

    The isolated 0.17.0 build converges seven eigenpairs for the five
    requested (the extra two are the real (3,0) and (3,1) cavity modes);
    the adapter assesses the five lowest and records the returned count.
    """

    _neutralize_palace_discovery(tmp_path, monkeypatch)
    stub = _write_stub_palace(tmp_path / "palace", extra_modes=True)
    example = _fixture_example_dir(tmp_path)
    monkeypatch.setenv(PALACE_ENV_VAR, str(stub))
    monkeypatch.setenv(PALACE_EXAMPLES_ENV_VAR, str(example))
    adapter = PalaceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    _retarget_prepared_input(prepared, example)
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["mode_count"] == GATE_MODE_COUNT
    assert result.extracted_quantities["mode_count_returned"] == 7
    assert result.extracted_quantities["max_rel_freq_error"] == pytest.approx(5e-9, rel=1e-6)
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub palace binary is a POSIX script; on Windows Palace runs via WSL",
)
def test_stub_palace_failing_run_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_palace_discovery(tmp_path, monkeypatch)
    stub = _write_stub_palace(tmp_path / "palace", failing=True)
    example = _fixture_example_dir(tmp_path)
    monkeypatch.setenv(PALACE_ENV_VAR, str(stub))
    monkeypatch.setenv(PALACE_EXAMPLES_ENV_VAR, str(example))
    adapter = PalaceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    _retarget_prepared_input(prepared, example)
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "return code 3" in result.reason
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


# --- Strict parsing of the retained real run output (C4/C5) ------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = PalaceAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.mode_count == GATE_MODE_COUNT
    assert assessment.max_rel_freq_error <= GATE_MAX_REL_FREQ_ERROR
    assert assessment.max_rel_q_error <= GATE_MAX_REL_Q_ERROR
    assert assessment.mode1_frequency_ghz == pytest.approx(0.103934328377, rel=1e-6)
    assert assessment.domain_energy_j == pytest.approx(1.667820475991e-09, rel=1e-6)
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_tampered_run_is_a_mismatch_not_a_pass(tmp_path: Path) -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    record["results"]["max_rel_freq_error"] = 0.01
    tampered = tmp_path / "palace_run.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    assessment = assess_palace_run(json.loads(tampered.read_bytes()))
    assert assessment.all_gates_pass is False
    assert assessment.max_rel_freq_error == pytest.approx(0.01)


def test_parse_truncated_output_raises(tmp_path: Path) -> None:
    truncated = tmp_path / "palace_run.json"
    truncated.write_bytes(RETAINED_RUN.read_bytes()[:100])
    with pytest.raises(ValueError):
        PalaceAdapter().parse(truncated)


def test_retained_eig_csv_is_independently_re_readable() -> None:
    """The retained eig.csv parses with the repo parser to the run's modes.

    The retained run converged seven eigenpairs for the five requested;
    the five lowest are the assessed modes.
    """

    from textlayout.solvers.palace.parser import parse_eigenmodes

    modes = parse_eigenmodes(RETAINED_EIG)
    assert len(modes) == 7
    lowest = modes[:GATE_MODE_COUNT]
    assert lowest[0].frequency_ghz == pytest.approx(0.103934328377, rel=1e-9)
    assert lowest[0].quality_factor == pytest.approx(2500.0, rel=1e-3)


# --- Live test (real binary; opt-in only) -------------------------------------


def test_live_palace_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run the adapter against the real pinned Palace 0.17.0, when present.

    Runs only with TEXTLAYOUT_PALACE_LIVE=1; skips (never fails) when the
    binary or the official example inputs are absent.
    """

    if os.environ.get("TEXTLAYOUT_PALACE_LIVE") != "1":
        pytest.skip("live Palace test needs TEXTLAYOUT_PALACE_LIVE=1")
    if not palace_available():
        pytest.skip("pinned Palace 0.17.0 binary not discovered")
    if resolve_cavity2d_dir() is None:
        pytest.skip("official cavity2d example inputs not found")
    adapter = PalaceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=1800)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["mode1_frequency_ghz"] == pytest.approx(
        analytic_frequencies_ghz()[0], rel=GATE_MAX_REL_FREQ_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
