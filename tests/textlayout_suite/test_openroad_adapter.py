"""OpenROAD typed solver adapter: absent-tool honesty, floorplan+placement execution, reference.

The deterministic tests run without OpenROAD installed: they exercise
the missing-binary path, the predeclared floorplan truth, the DEF
parse and gate logic on the retained real output, and the adapter's
run path behind a fake ``openroad`` whose version probe answers the
pinned ``2.0-17598-ga008522d8`` and which prints the retained real
log and writes the retained real DEF (the fake is a POSIX script, so
the fake-execution tests skip on Windows; the probe, parse, gate,
and assess tests run everywhere). The live test runs the adapter
against the real pinned OpenROAD; it runs whenever the pinned binary
is discoverable and skips (never fails) when it is absent or a
different version (OpenROAD is an external tool installed isolated
under ``$HOME/.cache/textlayout-openroad``, not in any pyproject
extra or ``uv.lock`` -- so the live test skips in every CI test job,
which installs from the lockfile; the isolated install is verified
in ``docs/progress/evidence/2026-12-04-050320/``).

NOTE: this adapter covers OpenROAD's own ``openroad`` binary and its
own Tcl flow (floorplan, pin placement, global + detailed placement,
DEF write-back) on a two-buffer chain, not a routed, CTS,
timing-driven, DRC/LVS, GDS, or full-toolkit flow; the pinned
prebuilt binary has no ``write_gds`` command. See
``docs/integrations/openroad.md``.
"""

from __future__ import annotations

import hashlib
import json
import os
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
from textlayout.simulation.models import SimulationResult, target_comparison

from textlayout.solvers.openroad_adapter import (
    CELL_HEIGHT_UM,
    CELL_LEF_FILE,
    CELL_LEF_TEXT,
    CELL_WIDTH_UM,
    CORE_AREA_UM2,
    DEF_FILE,
    DIE_AREA_UM2,
    EXPECTED_CELL_AREA_UM2,
    EXPECTED_COMPONENT_COUNT,
    EXPECTED_NET_COUNT,
    EXPECTED_PIN_COUNT,
    EXPECTED_ROW_COUNT,
    EXPECTED_UTIL_FRACTION,
    FLOW_FILE,
    FLOW_TEXT,
    GATE_HPWL_MAX_REL_ERROR,
    GATE_HPWL_MAX_UM,
    INPUT_FILE,
    OPENROAD_BINARY_BYTES,
    OPENROAD_BINARY_SHA256,
    OPENROAD_CACHE_DIRNAME,
    OPENROAD_COMMIT,
    OPENROAD_COMMIT_DATE,
    OPENROAD_DEB_BYTES,
    OPENROAD_DEB_NAME,
    OPENROAD_DEB_SHA256,
    OPENROAD_ENV_VAR,
    OPENROAD_LICENSE,
    OPENROAD_RELEASE_TAG,
    OPENROAD_VERSION,
    STDOUT_FILE,
    TECH_LEF_FILE,
    TECH_LEF_TEXT,
    VERILOG_FILE,
    VERILOG_TEXT,
    OpenroadAdapter,
    OpenroadInput,
    analyse_def,
    assess_openroad_run,
    default_input,
    discover_openroad,
    gate_results,
    openroad_available,
    openroad_runtime_lib_dirs,
    openroad_version,
    parse_openroad_def,
    parse_openroad_log_numbers,
    rel_err,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-04-050320"
RETAINED_RUN = EVIDENCE_DIR / "openroad_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "openroad_smoke_input.json"
RETAINED_STDOUT = EVIDENCE_DIR / "openroad.stdout.txt"
RETAINED_DEF = EVIDENCE_DIR / "out.def"
RETAINED_TECH_LEF = EVIDENCE_DIR / "tech.lef"
RETAINED_CELL_LEF = EVIDENCE_DIR / "cells.lef"
RETAINED_VERILOG = EVIDENCE_DIR / "top.v"
RETAINED_FLOW = EVIDENCE_DIR / "flow.tcl"

REAL_DEF_SHA256 = "6e47d7fe29f77b91d0b538b100f55f106809470383a6447507c8532c9f491cd5"
REAL_DEF_BYTES = 1910
REAL_STDOUT_SHA256 = "069d8eadc32474bde0ee836b6290b18579f02ff82e19b900ecae4a4b5813ea48"
REAL_STDOUT_BYTES = 3230
REAL_DIE_AREA_UM2 = 40000.0
REAL_CORE_AREA_UM2 = 32400.0
REAL_CELL_AREA_UM2 = 40.0
REAL_UTIL_FRACTION = 40.0 / 32400.0
REAL_NET_HPWL_UM = {"a": 18.25, "n1": 2.5, "y": 16.25}
REAL_TOTAL_HPWL_UM = 37.0
REAL_LOG_HPWL_UM = 37.0
REAL_LOG_UTIL_PCT = 0.123


def _neutralize_openroad_discovery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Remove every ambient OpenROAD discovery surface for hermetic tests.

    OpenROAD is discovered from ``TEXTLAYOUT_OPENROAD``, from
    ``openroad`` on ``PATH``, and from the repository ``.tools`` tree
    plus every ``$HOME/.cache/textlayout-*`` directory. All three are
    neutralized here: the env var is deleted, ``PATH`` points at an
    empty directory, and ``HOME`` points at an empty directory (so no
    cache root exists); ``TEXTLAYOUT_TOOLS_DIR`` is deleted too. The
    hermetic tests below must not depend on an OpenROAD install that
    happens to be on the machine running the suite.
    """

    monkeypatch.delenv(OPENROAD_ENV_VAR, raising=False)
    monkeypatch.delenv("TEXTLAYOUT_TOOLS_DIR", raising=False)
    empty_home = tmp_path / "home"
    empty_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(empty_home))
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty_bin))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``OpenroadAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="probe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Fake openroad (deterministic, no real binary) ---------------------------


def _fake_openroad_script(
    stdout_path: Path,
    def_path: Path,
    *,
    version: str,
    no_write: bool = False,
    wrong_hpwl: bool = False,
) -> str:
    """Source of a fake ``openroad`` binary.

    ``openroad -version`` prints ``v<version> `` (trailing space) and
    exits 0. With ``-exit -no_init -no_splash flow.tcl`` it prints
    the retained real log to its own stdout (which the adapter's
    ``run_subprocess`` captures into ``openroad.stdout.txt``) and
    writes the retained real DEF to ``out.def`` (with u1 moved +20 um
    when ``wrong_hpwl`` is set, so the DEF-recomputed HPWL disagrees
    with the log's legalized HPWL while the run itself succeeds).
    """

    return (
        f"#!{sys.executable}\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"STDOUT = Path({str(stdout_path)!r})\n"
        f"DEF = Path({str(def_path)!r})\n"
        f"VERSION = {version!r}\n"
        "args = sys.argv[1:]\n"
        "if args == ['-version']:\n"
        "    print('v' + VERSION + ' ')\n"
        "    raise SystemExit(0)\n"
        "if args[:4] == ['-exit', '-no_init', '-no_splash', 'flow.tcl']:\n"
        + (
            "    raise SystemExit(0)\n"
            if no_write
            else (
                "    sys.stdout.buffer.write(STDOUT.read_bytes())\n"
                "    data = DEF.read_bytes()\n"
                + (
                    "    data = data.replace(b'( 101000 10000 )', b'( 121000 10000 )')\n"
                    if wrong_hpwl
                    else ""
                )
                + "    Path('out.def').write_bytes(data)\n"
                "    raise SystemExit(0)\n"
            )
        )
        + "raise SystemExit(2)\n"
    )


def _install_fake_openroad(
    tmp_path: Path, *, wrong_hpwl: bool = False, wrong_version: bool = False
) -> Path:
    """Write a fake ``openroad`` that reports the pinned version.

    The fake answers the ``-version`` probe with the pinned
    ``2.0-17598-ga008522d8`` and, for a driver invocation, prints the
    retained real log and writes the retained real DEF (with u1 moved
    +20 um when ``wrong_hpwl`` is set, so the HPWL gate then fails
    while the run itself succeeds; with ``wrong_version`` it reports
    ``1.0-00000-gdeadbeef`` instead, so the pinned-version gate
    refuses it). It is a POSIX script and is only executed on
    non-Windows platforms (see the skip in the fake-execution tests).
    """

    stdout_bytes = RETAINED_STDOUT.read_bytes()
    fake_stdout = tmp_path / "fake-openroad-stdout.txt"
    fake_stdout.parent.mkdir(parents=True, exist_ok=True)
    fake_stdout.write_bytes(stdout_bytes)
    fake_def = tmp_path / "fake-openroad-def.txt"
    fake_def.write_bytes(RETAINED_DEF.read_bytes())
    version = "1.0-00000-gdeadbeef" if wrong_version else OPENROAD_VERSION
    script = tmp_path / "bin" / "openroad"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        _fake_openroad_script(
            fake_stdout, fake_def, version=version, wrong_hpwl=wrong_hpwl
        ),
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def _install_fake_openroad_no_write(tmp_path: Path) -> Path:
    """Write a fake ``openroad`` that reports the pinned version but prints nothing.

    Used to prove a re-run never re-promotes a previous run's output:
    it exits 0 on a driver invocation without printing anything or
    writing a DEF.
    """

    script = tmp_path / "bin-nowrite" / "openroad"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        _fake_openroad_script(
            tmp_path / "fake-openroad-stdout.txt",
            tmp_path / "fake-openroad-def.txt",
            version=OPENROAD_VERSION,
            no_write=True,
        ),
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


# --- Probe spec (C2) -------------------------------------------------------


def test_probe_spec_for_openroad_is_an_executable_probe() -> None:
    spec = load_probe_specs()[61]
    assert spec.modules == ()
    assert spec.executables == ("openroad",)
    assert spec.env_var == "TEXTLAYOUT_OPENROAD"
    assert spec.kind == "executable"
    assert spec.note is not None and "061-openroad.json" in spec.note


def test_probe_reports_missing_with_empty_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openroad_discovery(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 61)
    probe = probe_target(target, load_probe_specs()[61], roots=[])
    assert probe.status == MISSING
    assert probe.kind == "executable"
    assert probe.path is None
    assert probe.version is None
    assert probe.detail == "not located on PATH, .tools, or $HOME/.cache/textlayout-*"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openroad is a POSIX script and cannot execute on Windows",
)
def test_discover_accepts_install_prefix_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openroad_discovery(monkeypatch, tmp_path)
    fake = _install_fake_openroad(tmp_path)
    prefix = tmp_path / "prefix"
    target_dir = prefix / "usr" / "bin"
    target_dir.mkdir(parents=True)
    (target_dir / "openroad").write_bytes(fake.read_bytes())
    (target_dir / "openroad").chmod(0o755)
    monkeypatch.setenv(OPENROAD_ENV_VAR, str(prefix))
    assert discover_openroad() == str(target_dir / "openroad")
    assert openroad_version() == OPENROAD_VERSION
    assert openroad_available() is True


def test_probe_reports_found_with_fake_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openroad_discovery(monkeypatch, tmp_path)
    fake = _install_fake_openroad(tmp_path)
    target = next(t for t in load_targets() if t.id == 61)
    probe = probe_target(target, load_probe_specs()[61], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None
    # Path-part check, not a "/"-joined suffix: on Windows the probe
    # path uses backslashes, so endswith("bin/openroad") is False
    # there (the #040 class of failure).
    assert Path(probe.path) == fake
    assert Path(probe.path).name == "openroad"
    # Executable probes never set a version (the inventory probe
    # records a version only for importable Python modules); the
    # pinned version is read from `-version` by the adapter.
    assert probe.version is None


# --- Adapter shape and absent-binary honesty (C1) --------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = OpenroadAdapter()
    assert adapter.name == "openroad"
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


def test_absent_openroad_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openroad_discovery(monkeypatch, tmp_path)
    assert discover_openroad() is None
    assert openroad_version() is None
    assert openroad_available() is False
    adapter = OpenroadAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "openroad"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / INPUT_FILE).is_file()
    assert (tmp_path / "probe-run" / TECH_LEF_FILE).is_file()
    assert (tmp_path / "probe-run" / CELL_LEF_FILE).is_file()
    assert (tmp_path / "probe-run" / VERILOG_FILE).is_file()
    assert (tmp_path / "probe-run" / FLOW_FILE).is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.readiness_level == 2
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert adapter.verify(result) is False


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openroad_discovery(monkeypatch, tmp_path)
    existing = tmp_path / "existing"
    existing.mkdir()
    adapter = OpenroadAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=existing)
    assert prepared.status == "failed"
    assert prepared.readiness_level == 0


def test_execute_without_output_directory_is_failed() -> None:
    adapter = OpenroadAdapter()
    prepared = SimulationResult(
        status="prepared",
        solver="openroad",
        readiness_level=2,
        reason="no output directory",
        output_dir=None,
    )
    result = adapter.execute(prepared)
    assert result.status == "failed"


# --- Floorplan truth and DEF parsing ----------------------------------------


def test_def_truth_values() -> None:
    assert DIE_AREA_UM2 == REAL_DIE_AREA_UM2
    assert CORE_AREA_UM2 == REAL_CORE_AREA_UM2
    assert EXPECTED_CELL_AREA_UM2 == REAL_CELL_AREA_UM2
    assert EXPECTED_UTIL_FRACTION == pytest.approx(REAL_UTIL_FRACTION, rel=1e-12)
    assert CELL_WIDTH_UM == 2.0
    assert CELL_HEIGHT_UM == 10.0
    assert EXPECTED_COMPONENT_COUNT == 2
    assert EXPECTED_ROW_COUNT == 18
    assert EXPECTED_NET_COUNT == 3
    assert EXPECTED_PIN_COUNT == 2
    assert GATE_HPWL_MAX_UM == 720.0
    assert OPENROAD_VERSION == "2.0-17598-ga008522d8"
    assert OPENROAD_COMMIT == "a008522d88b669ac4c985609533cf5a3d2649222"
    assert OPENROAD_COMMIT_DATE == "2024-12-11"
    assert OPENROAD_RELEASE_TAG == "2024-12-14"
    assert OPENROAD_DEB_NAME == "openroad_2.0-17598-ga008522d8_amd64-ubuntu-22.04.deb"
    assert OPENROAD_DEB_BYTES == 56971996
    assert OPENROAD_DEB_SHA256 == (
        "40ed178396b0276a5d5dfbbe695c9de9aac9088157a6655be02b39a0cef07207"
    )
    assert OPENROAD_BINARY_BYTES == 83704232
    assert OPENROAD_BINARY_SHA256 == (
        "93fe61454a52b927602fd6c798c4402214c19e80e7d614636345f0f427ea2f46"
    )
    assert OPENROAD_LICENSE == "BSD-3-Clause"
    assert OPENROAD_CACHE_DIRNAME == "textlayout-openroad"


def test_default_input_matches_retained_input() -> None:
    inputs = default_input()
    retained = OpenroadInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert inputs == retained
    assert inputs.tech_lef == RETAINED_TECH_LEF.read_text(encoding="utf-8")
    assert inputs.cell_lef == RETAINED_CELL_LEF.read_text(encoding="utf-8")
    assert inputs.verilog == RETAINED_VERILOG.read_text(encoding="utf-8")
    assert inputs.flow_tcl == RETAINED_FLOW.read_text(encoding="utf-8")
    assert inputs.tech_lef == TECH_LEF_TEXT
    assert inputs.cell_lef == CELL_LEF_TEXT
    assert inputs.verilog == VERILOG_TEXT
    assert inputs.flow_tcl == FLOW_TEXT


def test_parse_retained_def_matches_truth() -> None:
    parsed = parse_openroad_def(RETAINED_DEF.read_bytes())
    assert parsed.dbu_per_um == 1000
    assert parsed.die_area_um2 == REAL_DIE_AREA_UM2
    assert parsed.core_area_um2 == REAL_CORE_AREA_UM2
    assert parsed.row_count == EXPECTED_ROW_COUNT
    assert len(parsed.components) == EXPECTED_COMPONENT_COUNT
    assert len(parsed.pins) == EXPECTED_PIN_COUNT
    assert len(parsed.nets) == EXPECTED_NET_COUNT
    assert parsed.cell_area_um2 == REAL_CELL_AREA_UM2
    assert parsed.utilization_fraction == pytest.approx(
        REAL_UTIL_FRACTION, rel=1e-12
    )
    assert parsed.net_hpwl_um("a") == pytest.approx(REAL_NET_HPWL_UM["a"], rel=1e-12)
    assert parsed.net_hpwl_um("n1") == pytest.approx(REAL_NET_HPWL_UM["n1"], rel=1e-12)
    assert parsed.net_hpwl_um("y") == pytest.approx(REAL_NET_HPWL_UM["y"], rel=1e-12)
    assert parsed.total_hpwl_um() == pytest.approx(REAL_TOTAL_HPWL_UM, rel=1e-12)
    log_hpwl, log_util = parse_openroad_log_numbers(
        RETAINED_STDOUT.read_text(encoding="utf-8")
    )
    assert log_hpwl == REAL_LOG_HPWL_UM
    assert log_util == REAL_LOG_UTIL_PCT
    analysis = analyse_def(
        parsed, log_legalized_hpwl_um=log_hpwl, log_util_pct=log_util
    )
    assert analysis.all_inside_core is True
    assert analysis.no_overlap is True
    gates = gate_results(analysis)
    assert len(gates) == 7
    assert all(gates.values())


def test_parse_openroad_def_rejects_bad_input() -> None:
    good = RETAINED_DEF.read_bytes()
    for bad in (
        b"",
        good.replace(b"DIEAREA", b"DIEXREA"),
        good.replace(b"MICRONS 1000", b"MICRONS 2000"),
        good.replace(b"BUF_X1", b"BUF_X2"),
        good.replace(b"PLACED ( 101000 10000 ) N", b"PLACED ( 101000 10000 ) FN"),
    ):
        with pytest.raises(ValueError):
            parse_openroad_def(bad)
    with pytest.raises(ValueError):
        parse_openroad_log_numbers("no numbers here")


def test_rel_err() -> None:
    assert rel_err(37.0, 37.0) == 0.0
    assert rel_err(36.0, 37.0) == pytest.approx(1.0 / 37.0, rel=1e-12)


# --- Fake execution (POSIX only) --------------------------------------------


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openroad is a POSIX script and cannot execute on Windows",
)
def test_fake_openroad_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openroad_discovery(monkeypatch, tmp_path)
    fake = _install_fake_openroad(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + str(tmp_path / "bin"))
    assert discover_openroad() == str(fake)
    assert openroad_version() == OPENROAD_VERSION
    assert openroad_available() is True
    adapter = OpenroadAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["die_area_um2"] == REAL_DIE_AREA_UM2
    assert result.extracted_quantities["core_area_um2"] == REAL_CORE_AREA_UM2
    assert result.extracted_quantities["total_hpwl_um"] == pytest.approx(
        REAL_TOTAL_HPWL_UM, rel=1e-12
    )
    assert result.extracted_quantities["log_legalized_hpwl_um"] == REAL_LOG_HPWL_UM
    assert result.extracted_quantities["def_sha256"] == REAL_DEF_SHA256
    assert result.extracted_quantities["def_bytes"] == REAL_DEF_BYTES
    assert result.extracted_quantities["stdout_sha256"] == REAL_STDOUT_SHA256
    assert result.extracted_quantities["stdout_bytes"] == REAL_STDOUT_BYTES
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.total_hpwl_um == pytest.approx(REAL_TOTAL_HPWL_UM, rel=1e-12)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openroad is a POSIX script and cannot execute on Windows",
)
def test_fake_openroad_wrong_hpwl_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openroad_discovery(monkeypatch, tmp_path)
    fake = _install_fake_openroad(tmp_path, wrong_hpwl=True)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + str(tmp_path / "bin"))
    adapter = OpenroadAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openroad is a POSIX script and cannot execute on Windows",
)
def test_fake_openroad_wrong_version_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openroad_discovery(monkeypatch, tmp_path)
    fake = _install_fake_openroad(tmp_path, wrong_version=True)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + str(tmp_path / "bin"))
    assert openroad_available() is False
    adapter = OpenroadAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert adapter.to_evidence(result)["status"] == "SKIPPED_SOLVER_ABSENT"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openroad is a POSIX script and cannot execute on Windows",
)
def test_symlinked_launcher_is_not_resolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openroad_discovery(monkeypatch, tmp_path)
    fake = _install_fake_openroad(tmp_path)
    link_dir = tmp_path / "linkdir"
    link_dir.mkdir()
    link = link_dir / "openroad"
    link.symlink_to(fake)
    # Discovery through PATH returns the symlink path itself; the
    # adapter makes it absolute without resolving it (the #056
    # lesson: resolving could rename a launcher reached through a
    # symlink and break its $0-relative lookup).
    monkeypatch.setenv("PATH", str(link_dir) + os.pathsep + str(tmp_path / "bin"))
    discovered = discover_openroad()
    assert discovered is not None
    assert Path(discovered) == link
    assert "linkdir" in discovered
    assert openroad_version() == OPENROAD_VERSION


def test_verify_requires_real_evidence_not_just_flag(tmp_path: Path) -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    adapter = OpenroadAdapter()
    assessment = adapter.parse(RETAINED_RUN.parent)
    assert assessment.all_gates_pass is True
    # A result that claims executed + all_gates_pass but has no
    # target comparison cannot verify.
    bare = SimulationResult(
        status="executed",
        solver="openroad",
        readiness_level=4,
        reason="bare",
        extracted_quantities={"all_gates_pass": True},
        target_comparison=None,
    )
    assert adapter.verify(bare) is False
    # A result whose comparison is out of tolerance cannot verify.
    bad_compare = SimulationResult(
        status="executed",
        solver="openroad",
        readiness_level=4,
        reason="bad compare",
        extracted_quantities={
            "all_gates_pass": True,
            "total_hpwl_um": 36.0,
            "log_legalized_hpwl_um": 37.0,
        },
        target_comparison=target_comparison(
            36.0, 37.0, GATE_HPWL_MAX_REL_ERROR * 100.0, "total HPWL"
        ),
        artifacts={"output_def": str(RETAINED_DEF)},
    )
    assert adapter.verify(bad_compare) is False
    assert record["all_gates_pass"] is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openroad is a POSIX script and cannot execute on Windows",
)
def test_execute_rejects_stale_def_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openroad_discovery(monkeypatch, tmp_path)
    fake = _install_fake_openroad(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + str(tmp_path / "bin"))
    adapter = OpenroadAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    # A second run behind a no-write fake must fail, not re-promote
    # the first run's DEF.
    no_write = _install_fake_openroad_no_write(tmp_path)
    monkeypatch.setenv(
        "PATH", str(no_write.parent) + os.pathsep + str(tmp_path / "bin")
    )
    monkeypatch.setenv(OPENROAD_ENV_VAR, str(no_write))
    prepared2 = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run-2")
    result2 = adapter.execute(prepared2)
    assert result2.status == "failed"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openroad is a POSIX script and cannot execute on Windows",
)
def test_execute_with_relative_output_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openroad_discovery(monkeypatch, tmp_path)
    fake = _install_fake_openroad(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + str(tmp_path / "bin"))
    monkeypatch.chdir(tmp_path)
    adapter = OpenroadAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=Path("rel-run"))
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openroad is a POSIX script and cannot execute on Windows",
)
def test_execute_with_bare_executable_name_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openroad_discovery(monkeypatch, tmp_path)
    fake = _install_fake_openroad(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + str(tmp_path / "bin"))
    adapter = OpenroadAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="openroad")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openroad is a POSIX script and cannot execute on Windows",
)
def test_execute_with_install_prefix_directory_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openroad_discovery(monkeypatch, tmp_path)
    fake = _install_fake_openroad(tmp_path)
    prefix = tmp_path / "prefix"
    target_dir = prefix / "usr" / "bin"
    target_dir.mkdir(parents=True)
    (target_dir / "openroad").write_bytes(fake.read_bytes())
    (target_dir / "openroad").chmod(0o755)
    adapter = OpenroadAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable=str(prefix))
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openroad is a POSIX script and cannot execute on Windows",
)
def test_verify_unverifies_when_def_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openroad_discovery(monkeypatch, tmp_path)
    fake = _install_fake_openroad(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + str(tmp_path / "bin"))
    adapter = OpenroadAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True
    (tmp_path / "probe-run" / DEF_FILE).unlink()
    assert adapter.verify(result) is False


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openroad is a POSIX script and cannot execute on Windows",
)
def test_execute_with_relative_executable_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openroad_discovery(monkeypatch, tmp_path)
    fake = _install_fake_openroad(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + str(tmp_path / "bin"))
    monkeypatch.chdir(tmp_path)
    adapter = OpenroadAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="bin/openroad")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openroad is a POSIX script and cannot execute on Windows",
)
def test_verify_rejects_tampered_hpwl() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    adapter = OpenroadAdapter()
    assessment = adapter.parse(RETAINED_RUN.parent)
    assert assessment.all_gates_pass is True
    # Tamper the run record's HPWL: the assessment must fail.
    record["results"]["total_hpwl_um"] = 36.0
    record["all_gates_pass"] = True
    assert assess_openroad_run(record).all_gates_pass is False


# --- Retained run record ---------------------------------------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = OpenroadAdapter().parse(RETAINED_RUN.parent)
    assert assessment.all_gates_pass is True
    assert assessment.openroad_version == "2.0-17598-ga008522d8"
    assert assessment.die_area_um2 == REAL_DIE_AREA_UM2
    assert assessment.core_area_um2 == REAL_CORE_AREA_UM2
    assert assessment.component_count == EXPECTED_COMPONENT_COUNT
    assert assessment.row_count == EXPECTED_ROW_COUNT
    assert assessment.net_count == EXPECTED_NET_COUNT
    assert assessment.pin_count == EXPECTED_PIN_COUNT
    assert assessment.cell_area_um2 == REAL_CELL_AREA_UM2
    assert assessment.utilization_fraction == pytest.approx(
        REAL_UTIL_FRACTION, rel=1e-12
    )
    assert assessment.total_hpwl_um == pytest.approx(REAL_TOTAL_HPWL_UM, rel=1e-12)
    assert assessment.log_legalized_hpwl_um == REAL_LOG_HPWL_UM
    assert assessment.log_util_pct == REAL_LOG_UTIL_PCT
    assert assessment.def_sha256 == REAL_DEF_SHA256
    assert assessment.def_bytes == REAL_DEF_BYTES
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_def_matches_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert record["def_sha256"] == REAL_DEF_SHA256
    assert record["def_bytes"] == len(RETAINED_DEF.read_bytes())
    assert record["def_bytes"] == REAL_DEF_BYTES
    assert record["def_file"] == DEF_FILE
    assert record["stdout_file"] == STDOUT_FILE
    assert record["openroad_version"] == "2.0-17598-ga008522d8"
    assert record["openroad_commit"] == OPENROAD_COMMIT
    assert record["openroad_deb_sha256"] == OPENROAD_DEB_SHA256
    assert (
        record["def_sha256"]
        == hashlib.sha256(RETAINED_DEF.read_bytes()).hexdigest()
    )
    assert record["input_file_hashes"][INPUT_FILE] == hashlib.sha256(
        RETAINED_INPUT.read_bytes()
    ).hexdigest()
    assert record["output_file_hashes"][DEF_FILE] == REAL_DEF_SHA256
    parsed = parse_openroad_def(RETAINED_DEF.read_bytes())
    assert parsed.total_hpwl_um() == record["results"]["total_hpwl_um"]
    assert parsed.die_area_um2 == record["die_area_um2"]
    assert parsed.core_area_um2 == record["core_area_um2"]
    assert parsed.utilization_fraction == record["results"]["utilization_fraction"]


def test_assess_rejects_tampered_hpwl_total() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["total_hpwl_um"] = 36.0
    record["all_gates_pass"] = True
    assessment = assess_openroad_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_log_hpwl() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["log_legalized_hpwl_um"] = 36.0
    record["all_gates_pass"] = True
    assessment = assess_openroad_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_die_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["die_area_um2"] = 39999.0
    record["all_gates_pass"] = True
    assessment = assess_openroad_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["all_gates_pass"] = False
    assessment = assess_openroad_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_entry() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["hpwl_matches_log_legalized"] = False
    assessment = assess_openroad_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_net_hpwl() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["net_hpwl_um"]["n1"] = 3.5
    record["all_gates_pass"] = True
    assessment = assess_openroad_run(record)
    assert assessment.all_gates_pass is False


def test_parse_rejects_structurally_invalid_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    del record["results"]
    with pytest.raises(ValueError, match="missing or invalid"):
        assess_openroad_run(record)


def test_runtime_lib_dirs_point_at_prefix() -> None:
    # The pinned binary lives at $PREFIX/usr/bin/openroad; the lib
    # dirs are derived from that prefix without resolving symlinks.
    exe = "/home/user/.cache/textlayout-openroad/usr/bin/openroad"
    dirs = openroad_runtime_lib_dirs(exe)
    assert dirs == []


# --- Live test (real OpenROAD; runs when the pinned binary is present) ------


def test_live_openroad_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned OpenROAD.

    OpenROAD is an external tool installed isolated under
    ``$HOME/.cache/textlayout-openroad``, not in any pyproject extra
    or ``uv.lock``, so this executes only where the pinned binary
    is discoverable. It skips (never fails) on a machine whose
    OpenROAD is absent or a different version -- including every
    CI test job, which installs from the lockfile; the isolated
    install is verified in
    ``docs/progress/evidence/2026-12-04-050320/``.
    """

    if not openroad_available():
        pytest.skip("pinned OpenROAD 2.0-17598-ga008522d8 not discoverable")
    adapter = OpenroadAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["total_hpwl_um"] == pytest.approx(
        REAL_TOTAL_HPWL_UM, rel=GATE_HPWL_MAX_REL_ERROR
    )
    assert (
        result.extracted_quantities["die_area_um2"] == REAL_DIE_AREA_UM2
    )
    assert (
        result.extracted_quantities["core_area_um2"] == REAL_CORE_AREA_UM2
    )
    assert (
        result.extracted_quantities["def_sha256"] == REAL_DEF_SHA256
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "live-run")
    assert assessment.all_gates_pass is True
