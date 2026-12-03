"""XicTools typed solver adapter: absent-tool honesty, XicProbe execution, reference.

The deterministic tests run without Xic installed: they exercise
the missing-binary path, the predeclared probe geometry, the GDSII
parse and gate logic on the retained real GDSII file, and the
adapter's run path behind a fake ``xic`` launcher whose ``--v``
probe reports the pinned 4.3.15 and which writes the retained real
GDSII bytes (the fake is a POSIX script, so the fake-execution tests
skip on Windows; the probe, parse, gate, and assess tests run
everywhere). The live test runs the adapter against the real pinned
Xic 4.3.15; it runs whenever the pinned binary is discoverable
and skips (never fails) when it is absent or a different version
(Xic is an external tool installed isolated under
``$HOME/.cache/textlayout-xictools``, not in any pyproject extra or
``uv.lock`` -- so the live test skips in every CI test job, which
installs from the lockfile; the isolated install is verified in
``docs/progress/evidence/2026-12-03-125100/``).

NOTE: ``tests/textlayout_suite/test_wrspice_solver_adapter.py``
covers the WRspice typed adapter (``textlayout.solvers.wrspice_adapter``,
checklist #043, the SPICE simulator of the same upstream
repository). This file is named ``test_xictools_solver_adapter.py``
for the typed ``SolverAdapter`` in
``textlayout.solvers.xictools_adapter`` (checklist #044, the Xic
layout editor). The two adapters share only the upstream
repository and the pinned tag; see ``docs/integrations/xictools.md``
for the scope boundary.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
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

from textlayout.solvers.xictools_adapter import (
    BOX_A_UM,
    BOX_B_UM,
    COMPONENT_NAME,
    EXPECTED_BOUNDARY_COUNT,
    EXPECTED_BOX_A_AREA_UM2,
    EXPECTED_BOX_B_AREA_UM2,
    EXPECTED_TOTAL_AREA_UM2,
    EXPECTED_TRIANGLE_AREA_UM2,
    GATE_MAX_REL_ERROR,
    GATE_TOLERANCE_PCT,
    INPUT_FILE,
    OUTPUT_GDS_FILE,
    RUN_RECORD_FILE,
    SCRIPT_FILE,
    SCRIPT_TEXT,
    TRIANGLE_UM,
    XIC_CACHE_DIRNAME,
    XIC_ENV_VAR,
    XIC_LICENSE,
    XIC_PIN,
    XIC_TAG,
    XIC_TARBALL_BYTES,
    XIC_TARBALL_SHA256,
    XIC_VERSION,
    XictoolsAdapter,
    XictoolsInput,
    analyse_gds,
    assess_xictools_run,
    default_input,
    discover_xic,
    gate_results,
    parse_gds,
    xic_available,
    xic_version,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-03-125100"
RETAINED_RUN = EVIDENCE_DIR / "xictools_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "xictools_smoke_input.json"
RETAINED_GDS = EVIDENCE_DIR / "XicProbe.gds"
RETAINED_SCRIPT = EVIDENCE_DIR / "XicProbe.scr"

# --- Retained real run (filled in from the isolated install) ---------------
REAL_GDS_SHA256 = "fbda846a5c821a2b3401bbc2a1a7fe16c1c1d155c4546e1e672d25851412e3b2"
REAL_GDS_BYTES = 2048
REAL_SCRIPT_SHA256 = "f23a60c7a88e7f4cd984d533b15fd1d7b678f127c7f35f8afe64e76c90bb8f75"
REAL_GDS_LAYER = 42
REAL_GDS_DATATYPE = 0
REAL_UNITS_PER_DB_UNIT_UM = 0.001
REAL_BOX_A_AREA_UM2 = 50.0
REAL_BOX_B_AREA_UM2 = 21.0
REAL_TRIANGLE_AREA_UM2 = 12.0
REAL_TOTAL_AREA_UM2 = 83.0


def _neutralize_xic_discovery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Remove every ambient Xic discovery surface for hermetic tests.

    Xic is discovered from ``TEXTLAYOUT_XIC``, from ``xic`` on
    ``PATH``, and from the repository ``.tools`` tree plus every
    ``$HOME/.cache/textlayout-*`` directory. All three are
    neutralized here: the env var is deleted, ``PATH`` points at an
    empty directory, and ``HOME`` points at an empty directory (so
    no cache root exists); ``TEXTLAYOUT_TOOLS_DIR`` is deleted too.
    The hermetic tests below must not depend on a Xic install that
    happens to be on the machine running the suite.
    """

    monkeypatch.delenv(XIC_ENV_VAR, raising=False)
    monkeypatch.delenv("TEXTLAYOUT_TOOLS_DIR", raising=False)
    empty_home = tmp_path / "home"
    empty_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(empty_home))
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty_bin))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``XictoolsAdapter.prepare``.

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


# --- Minimal GDSII writer (synthetic parser fixtures) -----------------------


def _gds_real8(value: float) -> bytes:
    """Encode a float as one GDSII 8-byte real (base-16 exponent)."""

    if value == 0.0:
        return b"\x00" * 8
    sign = 0x80 if value < 0 else 0x00
    mantissa = abs(value)
    exponent = 64
    while mantissa >= 1.0:
        mantissa /= 16.0
        exponent += 1
    while mantissa < 1.0 / 16.0:
        mantissa *= 16.0
        exponent -= 1
    fraction = round(mantissa * float(1 << 56))
    if fraction >= (1 << 56):
        fraction //= 16
        exponent += 1
    return bytes([sign | exponent]) + fraction.to_bytes(7, "big")


def _gds_record(rectype: int, datatype: int, payload: bytes) -> bytes:
    length = 4 + len(payload)
    assert length % 2 == 0
    return struct.pack(">HBB", length, rectype, datatype) + payload


def _synthetic_gds(
    boundaries: list[tuple[int, int, list[tuple[int, int]]]],
    *,
    cell_name: str = "XicProbe",
    units: tuple[float, float] = (0.001, 1e-9),
) -> bytes:
    """Build a small valid GDSII file with the given boundaries.

    Each boundary is ``(layer, datatype, [(x, y), ...])`` in raw
    database-unit integers; the points are closed here (first point
    repeated at the end), as a GDSII writer does. The default UNITS
    mirror the real Xic file: 0.001 um per db unit and 1e-9 m per db
    unit (Xic writes metres per db unit as the second value).
    """

    out = bytearray()
    out += _gds_record(0, 2, struct.pack(">h", 7))
    out += _gds_record(1, 2, b"\x00" * 24)
    out += _gds_record(2, 6, b"XicProbeLib\x00")
    out += _gds_record(
        3, 5, _gds_real8(units[0]) + _gds_real8(units[1])
    )
    out += _gds_record(5, 2, b"\x00" * 24)
    out += _gds_record(6, 6, cell_name.encode("ascii") + b"\x00" * 2)
    for layer, datatype, points in boundaries:
        closed = points + [points[0]]
        out += _gds_record(8, 0, b"")
        out += _gds_record(13, 2, struct.pack(">h", layer))
        out += _gds_record(14, 2, struct.pack(">h", datatype))
        xy = b"".join(
            struct.pack(">ii", x, y) for x, y in closed
        )
        out += _gds_record(16, 3, xy)
        out += _gds_record(17, 0, b"")
    out += _gds_record(7, 0, b"")
    out += _gds_record(4, 0, b"")
    return bytes(out)


def _probe_boundaries() -> list[tuple[int, int, list[tuple[int, int]]]]:
    """The predeclared probe geometry as database-unit integers (1 nm)."""

    return [
        (REAL_GDS_LAYER, REAL_GDS_DATATYPE, [(0, 0), (10000, 0), (10000, 5000), (0, 5000)]),
        (REAL_GDS_LAYER, REAL_GDS_DATATYPE, [(20000, 0), (23000, 0), (23000, 7000), (20000, 7000)]),
        (REAL_GDS_LAYER, REAL_GDS_DATATYPE, [(40000, 0), (46000, 0), (43000, 4000)]),
    ]


# --- Fake xic launcher (C4, deterministic, no real binary) -----------------


def _install_fake_xic(tmp_path: Path, *, wrong_cell_name: bool = False) -> Path:
    """Write a fake ``xic`` launcher that reports the pinned 4.3.15.

    The fake answers the ``--v`` probe with the real output
    (``4.3.15 LinuxUbuntu24 x86_64``) and, for a driver invocation, writes the retained real GDSII
    bytes to ``XicProbe.gds`` in its working directory (with the
    cell named ``noname`` instead of ``XicProbe`` when
    ``wrong_cell_name`` is set, so the cell-name gate fails while
    the run itself succeeds and every area still matches -- the
    geometry is identical, only the cell name is wrong; this is
    exactly what the pre-RenameCell script produced. A stretched
    Box B would NOT work here: ``analyse_gds`` raises on
    unmatched vertices, so that case reports ``failed``, not
    executed-with-failing-gates). It is a POSIX script and is only
    executed on non-Windows platforms (see the skip in the
    fake-execution tests).
    """

    if wrong_cell_name:
        gds_bytes = _synthetic_gds(_probe_boundaries(), cell_name="noname")
    else:
        gds_bytes = RETAINED_GDS.read_bytes()
    fake_gds = tmp_path / "fake-xic-output.gds"
    fake_gds.write_bytes(gds_bytes)
    script = tmp_path / "bin" / "xic"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"GDS = Path({str(fake_gds)!r})\n"
        "if '--v' in sys.argv:\n"
        "    print('4.3.15 LinuxUbuntu24 x86_64')\n"
        "    raise SystemExit(0)\n"
        "Path('XicProbe.gds').write_bytes(GDS.read_bytes())\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def _install_fake_xic_no_write(tmp_path: Path) -> Path:
    """Write a fake ``xic`` that reports 4.3.15 but writes no GDSII.

    Used to prove a re-run never re-promotes a previous run's
    geometry: it exits 0 on a driver invocation without writing
    anything.
    """

    script = tmp_path / "bin-nowrite" / "xic"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "if '--v' in sys.argv:\n"
        "    print('4.3.15 LinuxUbuntu24 x86_64')\n"
        "    raise SystemExit(0)\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


# --- Probe spec (C2) -------------------------------------------------------


def test_probe_spec_for_xictools_is_an_executable_probe() -> None:
    spec = load_probe_specs()[44]
    assert spec.modules == ()
    assert spec.executables == ("xic", "xic.exe")
    assert spec.env_var == "TEXTLAYOUT_XIC"
    assert spec.kind == "executable"


def test_probe_reports_missing_with_empty_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xic_discovery(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 44)
    probe = probe_target(target, load_probe_specs()[44], roots=[])
    assert probe.status == MISSING
    assert probe.kind == "executable"
    assert probe.path is None
    assert probe.version is None
    assert probe.detail == "not located on PATH, .tools, or $HOME/.cache/textlayout-*"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake xic is a POSIX script and cannot execute on Windows",
)
def test_discover_accepts_install_prefix_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xic_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xic(tmp_path)
    prefix = tmp_path / "prefix"
    target_dir = prefix / "xictools" / "bin"
    target_dir.mkdir(parents=True)
    (target_dir / "xic").write_bytes(fake.read_bytes())
    (target_dir / "xic").chmod(0o755)
    monkeypatch.setenv(XIC_ENV_VAR, str(prefix))
    assert discover_xic() == str(target_dir / "xic")
    assert xic_version() == XIC_VERSION
    assert xic_available() is True


def test_probe_reports_found_with_fake_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xic_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xic(tmp_path)
    target = next(t for t in load_targets() if t.id == 44)
    probe = probe_target(target, load_probe_specs()[44], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None
    # Path-part check, not a "/"-joined suffix: on Windows the probe
    # path uses backslashes, so endswith("bin/xic") is False there
    # (the #040 class of failure).
    assert Path(probe.path) == fake
    assert Path(probe.path).name == "xic"
    # Executable probes never set a version (the inventory probe
    # records a version only for importable Python modules); the
    # pinned version is read from the launcher's "--v" probe by the
    # adapter.
    assert probe.version is None


# --- Adapter shape and absent-binary honesty (C1) --------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = XictoolsAdapter()
    assert adapter.name == "xictools"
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


def test_absent_xictools_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xic_discovery(monkeypatch, tmp_path)
    assert discover_xic() is None
    assert xic_version() is None
    assert xic_available() is False
    adapter = XictoolsAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "xictools"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / INPUT_FILE).is_file()
    assert (tmp_path / "probe-run" / SCRIPT_FILE).is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_xic_version"] == XIC_VERSION
    assert evidence["xic_tarball_sha256"] == XIC_TARBALL_SHA256
    # XicTools has a commit-SHA pin (unlike PSCAN2, whose source pin
    # is the tarball sha because no public repository exists).
    assert evidence["source_pin"] == XIC_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xic_discovery(monkeypatch, tmp_path)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = XictoolsAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xic_discovery(monkeypatch, tmp_path)
    orphan = SimulationResult(
        status="prepared", solver="xictools", readiness_level=2, reason="no dir"
    )
    result = XictoolsAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact XicProbe truth (C5, no xic needed) -------------------------------


def test_xicprobe_truth_values() -> None:
    assert BOX_A_UM == (0.0, 0.0, 10.0, 5.0)
    assert BOX_B_UM == (20.0, 0.0, 23.0, 7.0)
    assert TRIANGLE_UM == ((40.0, 0.0), (46.0, 0.0), (43.0, 4.0))
    assert EXPECTED_BOX_A_AREA_UM2 == 50.0
    assert EXPECTED_BOX_B_AREA_UM2 == 21.0
    assert EXPECTED_TRIANGLE_AREA_UM2 == 12.0
    assert EXPECTED_TOTAL_AREA_UM2 == 83.0
    assert EXPECTED_BOUNDARY_COUNT == 3
    assert GATE_MAX_REL_ERROR == 1e-9
    # 1e-9 * 100.0 is 1.0000000000000001e-07 in binary floating
    # point, not exactly 1e-7 (#039 class: never assert exact
    # equality on a computed float).
    assert GATE_TOLERANCE_PCT == pytest.approx(1e-7)
    assert XIC_VERSION == "4.3.15"
    assert XIC_TAG == "xt-4.3.24"
    assert XIC_PIN == "8591744a22359b14d7b7bcb015aa625f4fef43bc"
    assert XIC_TARBALL_SHA256 == (
        "b71cf8d9dbf1b2f206cbf1a8114519cf66f3365e093331ea7410909a028c669c"
    )
    assert XIC_TARBALL_BYTES == 112205607
    assert XIC_LICENSE == "Apache-2.0"
    assert XIC_CACHE_DIRNAME == "textlayout-xictools"
    assert COMPONENT_NAME == "XicProbe"


def test_default_input_matches_retained_input() -> None:
    inputs = default_input()
    assert isinstance(inputs, XictoolsInput)
    retained = json.loads(RETAINED_INPUT.read_text(encoding="utf-8"))
    assert inputs.model_dump() == XictoolsInput.model_validate(retained).model_dump()
    assert inputs.script == SCRIPT_TEXT
    assert inputs.script == RETAINED_SCRIPT.read_text(encoding="utf-8")
    assert "Box(0, 0, 10, 5)" in inputs.script
    assert "Box(20, 0, 23, 7)" in inputs.script
    assert "Polygon(4, tri)" in inputs.script
    assert 'RenameCell("noname", "XicProbe")' in inputs.script
    assert 'Save("gds XicProbe.gds")' in inputs.script
    # CreateCell must not be CALLED: the script's NOTE comment
    # itself mentions CreateCell (to explain why it is not used),
    # so only non-comment lines are checked.
    code_lines = [
        line
        for line in inputs.script.splitlines()
        if not line.strip().startswith("//")
    ]
    assert not any("CreateCell" in line for line in code_lines)


def test_parse_retained_gds_matches_truth() -> None:
    gds = parse_gds(RETAINED_GDS.read_bytes())
    assert gds.gds_version == 7
    assert gds.units_per_db_unit_um == 0.001
    assert gds.db_units_per_meter == pytest.approx(1e9, rel=1e-9)
    assert len(gds.structures) == 1
    assert gds.structures[0].name == "XicProbe"
    assert gds.boundary_count == 3
    assert gds.other_element_count == 0
    analysis = analyse_gds(gds)
    assert analysis.cell_name == "XicProbe"
    assert analysis.structure_count == 1
    assert analysis.boundary_count == 3
    assert analysis.other_element_count == 0
    assert analysis.gds_layer == REAL_GDS_LAYER
    assert analysis.gds_datatype == REAL_GDS_DATATYPE
    assert analysis.single_layer is True
    assert analysis.box_a_vertices_match is True
    assert analysis.box_b_vertices_match is True
    assert analysis.triangle_vertices_match is True
    assert analysis.box_a_area_um2 == REAL_BOX_A_AREA_UM2
    assert analysis.box_b_area_um2 == REAL_BOX_B_AREA_UM2
    assert analysis.triangle_area_um2 == REAL_TRIANGLE_AREA_UM2
    assert analysis.total_area_um2 == REAL_TOTAL_AREA_UM2
    assert analysis.units_per_db_unit_um == REAL_UNITS_PER_DB_UNIT_UM
    gates = gate_results(analysis)
    assert len(gates) == 12
    assert all(gates.values())


def test_parse_gds_rejects_bad_input() -> None:
    good = RETAINED_GDS.read_bytes()
    with pytest.raises(ValueError, match="too short for a record header"):
        parse_gds(b"")
    with pytest.raises(ValueError, match="does not start with a HEADER"):
        parse_gds(b"\x00\x06\x01\x02\x00\x07" + good[6:])
    with pytest.raises(ValueError, match="unknown type"):
        parse_gds(good[:2] + bytes([60, 0]) + good[4:])
    # A second UNITS record (the 20-byte record starting at the
    # 00 14 03 05 marker) must be rejected, not silently accepted.
    marker = good.index(b"\x00\x14\x03\x05")
    units_record = good[marker:marker + 20]
    with pytest.raises(ValueError, match="more than one UNITS"):
        parse_gds(good[:marker + 20] + units_record + good[marker + 20:])
    # Non-zero bytes after ENDLIB (records end at offset 308).
    with pytest.raises(ValueError, match="non-zero bytes after the ENDLIB"):
        parse_gds(good[:308] + b"\x00\x04\x08\x00" + good[308:])
    # A file truncated before ENDLIB does not end with one.
    with pytest.raises(ValueError, match="does not end with an ENDLIB"):
        parse_gds(good[:304])


# --- Fake-binary execution path (C4, deterministic, no real binary) --------


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake xic is a POSIX script and cannot execute on Windows",
)
def test_fake_xic_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xic_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xic(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    assert discover_xic() == str(fake)
    assert xic_version() == XIC_VERSION
    assert xic_available() is True
    adapter = XictoolsAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["box_a_area_um2"] == REAL_BOX_A_AREA_UM2
    assert result.extracted_quantities["box_b_area_um2"] == REAL_BOX_B_AREA_UM2
    assert result.extracted_quantities["triangle_area_um2"] == REAL_TRIANGLE_AREA_UM2
    assert result.extracted_quantities["total_area_um2"] == REAL_TOTAL_AREA_UM2
    assert result.extracted_quantities["rel_total_area_error"] == 0.0
    assert result.extracted_quantities["gds_sha256"] == REAL_GDS_SHA256
    assert result.extracted_quantities["gds_bytes"] == REAL_GDS_BYTES
    assert result.extracted_quantities["gds_layer"] == REAL_GDS_LAYER
    assert result.extracted_quantities["gds_datatype"] == REAL_GDS_DATATYPE
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert result.readiness_level == 4
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_xic_version"] == XIC_VERSION
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.box_a_area_um2 == REAL_BOX_A_AREA_UM2
    assert assessment.box_b_area_um2 == REAL_BOX_B_AREA_UM2
    assert assessment.triangle_area_um2 == REAL_TRIANGLE_AREA_UM2
    assert assessment.total_area_um2 == REAL_TOTAL_AREA_UM2
    assert assessment.rel_total_area_error == 0.0
    assert assessment.gds_sha256 == REAL_GDS_SHA256
    assert assessment.gds_bytes == REAL_GDS_BYTES
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    # A second run in the same process works: the adapter builds fresh
    # objects per run.
    prepared2 = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run-2")
    result2 = adapter.execute(prepared2)
    assert result2.status == "executed"
    assert result2.extracted_quantities["all_gates_pass"] is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake xic is a POSIX script and cannot execute on Windows",
)
def test_fake_xic_wrong_cell_name_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xic_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xic(tmp_path, wrong_cell_name=True)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = XictoolsAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    # The geometry is identical (areas still exact); only the cell
    # name is wrong, so only the cell-name gate fails -- 11/12,
    # exactly what the pre-RenameCell script produced live.
    assert result.extracted_quantities["cell_name"] == "noname"
    assert result.extracted_quantities["box_b_area_um2"] == REAL_BOX_B_AREA_UM2
    assert result.extracted_quantities["total_area_um2"] == REAL_TOTAL_AREA_UM2
    assert result.readiness_level == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Codex review regressions (PR #71) --------------------------------------


def test_verify_requires_real_evidence_not_just_flag() -> None:
    """A hand-built executed result is never PHYSICS_VERIFIED.

    The mutable ``all_gates_pass`` flag alone, even with an
    in-tolerance target comparison, must not mint a verified claim:
    verification also requires a finite extracted total area and an
    existing non-empty solver output on disk (Codex P1).
    """

    adapter = XictoolsAdapter()
    comparison = target_comparison(
        REAL_TOTAL_AREA_UM2,
        EXPECTED_TOTAL_AREA_UM2,
        GATE_TOLERANCE_PCT,
        "total probe geometry area",
    )
    assert comparison is not None and comparison["within_tolerance"] is True
    flag_only = SimulationResult(
        status="executed",
        solver="xictools",
        readiness_level=4,
        reason="hand-built",
        extracted_quantities={"all_gates_pass": True},
        target_comparison=comparison,
    )
    assert adapter.verify(flag_only) is False
    assert adapter.to_evidence(flag_only)["status"] == "SIMULATION_INVALID"
    with_value_but_no_output = SimulationResult(
        status="executed",
        solver="xictools",
        readiness_level=4,
        reason="hand-built",
        extracted_quantities={
            "all_gates_pass": True,
            "total_area_um2": REAL_TOTAL_AREA_UM2,
        },
        target_comparison=comparison,
    )
    assert adapter.verify(with_value_but_no_output) is False
    assert (
        adapter.to_evidence(with_value_but_no_output)["status"]
        == "SIMULATION_INVALID"
    )


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake xic is a POSIX script and cannot execute on Windows",
)
def test_execute_rejects_stale_gds_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A re-run never re-promotes the previous run's geometry (Codex P1).

    After a successful run, a second launch that exits 0 without
    writing a GDS file must fail: the stale GDS file and run record
    are removed before launching.
    """

    _neutralize_xic_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xic(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = XictoolsAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    first = adapter.execute(prepared)
    assert first.status == "executed"
    assert (tmp_path / "probe-run" / OUTPUT_GDS_FILE).is_file()
    assert (tmp_path / "probe-run" / RUN_RECORD_FILE).is_file()
    no_write = _install_fake_xic_no_write(tmp_path)
    monkeypatch.setenv(
        "PATH", str(no_write.parent) + os.pathsep + os.environ["PATH"]
    )
    second = adapter.execute(prepared)
    assert second.status == "failed"
    assert "missing or invalid" in second.reason
    assert not (tmp_path / "probe-run" / RUN_RECORD_FILE).is_file()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake xic is a POSIX script and cannot execute on Windows",
)
def test_execute_with_relative_output_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative output directory still executes (Codex P2).

    The script path recorded by prepare() is relative to the
    caller's working directory; execute() resolves it before
    launching the child with cwd set to the output directory.
    """

    _neutralize_xic_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xic(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    monkeypatch.chdir(tmp_path)
    adapter = XictoolsAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir="probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake xic is a POSIX script and cannot execute on Windows",
)
def test_execute_with_bare_executable_name_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bare PATH name is resolved before hashing (Codex P2).

    ``execute(prepared, executable="xic")`` used to keep the bare
    name, which made the binary-hash step raise FileNotFoundError.
    """

    _neutralize_xic_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xic(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = XictoolsAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="xic")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake xic is a POSIX script and cannot execute on Windows",
)
def test_execute_with_install_prefix_directory_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An install-prefix directory is resolved to its binary (Codex P2)."""

    _neutralize_xic_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xic(tmp_path)
    prefix = tmp_path / "prefix"
    target_dir = prefix / "xictools" / "bin"
    target_dir.mkdir(parents=True)
    (target_dir / "xic").write_bytes(fake.read_bytes())
    (target_dir / "xic").chmod(0o755)
    adapter = XictoolsAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable=str(prefix))
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake xic is a POSIX script and cannot execute on Windows",
)
def test_verify_unverifies_when_gds_output_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleting the GDSII output after execution un-verifies the run."""

    _neutralize_xic_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xic(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = XictoolsAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True
    (tmp_path / "probe-run" / OUTPUT_GDS_FILE).unlink()
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake xic is a POSIX script and cannot execute on Windows",
)
def test_verify_rejects_tampered_total_area(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tampered extracted value must not stay PHYSICS_VERIFIED.

    The target comparison is a stale record of the run, so the error
    is recomputed from the extracted total area itself: doubling
    the total must un-verify the run even though the recorded
    comparison still claims to be within tolerance.
    """

    _neutralize_xic_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xic(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = XictoolsAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert adapter.verify(result) is True
    result.extracted_quantities["total_area_um2"] *= 2.0
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -----------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = XictoolsAdapter().parse(RETAINED_RUN.parent)
    assert assessment.all_gates_pass is True
    assert assessment.xic_version == "4.3.15"
    assert assessment.xic_pin == XIC_PIN
    assert assessment.cell_name == "XicProbe"
    assert assessment.boundary_count == 3
    assert assessment.gds_layer == REAL_GDS_LAYER
    assert assessment.gds_datatype == REAL_GDS_DATATYPE
    assert assessment.box_a_area_um2 == REAL_BOX_A_AREA_UM2
    assert assessment.box_b_area_um2 == REAL_BOX_B_AREA_UM2
    assert assessment.triangle_area_um2 == REAL_TRIANGLE_AREA_UM2
    assert assessment.total_area_um2 == REAL_TOTAL_AREA_UM2
    assert assessment.expected_box_a_area_um2 == REAL_BOX_A_AREA_UM2
    assert assessment.expected_box_b_area_um2 == REAL_BOX_B_AREA_UM2
    assert assessment.expected_triangle_area_um2 == REAL_TRIANGLE_AREA_UM2
    assert assessment.expected_total_area_um2 == REAL_TOTAL_AREA_UM2
    assert assessment.rel_box_a_area_error == 0.0
    assert assessment.rel_box_b_area_error == 0.0
    assert assessment.rel_triangle_area_error == 0.0
    assert assessment.rel_total_area_error == 0.0
    assert assessment.gds_sha256 == REAL_GDS_SHA256
    assert assessment.gds_bytes == REAL_GDS_BYTES
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_gds_matches_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert record["gds_sha256"] == REAL_GDS_SHA256
    assert record["gds_bytes"] == len(RETAINED_GDS.read_bytes())
    assert record["gds_bytes"] == REAL_GDS_BYTES
    assert record["output_gds_file"] == OUTPUT_GDS_FILE
    assert record["script_file"] == SCRIPT_FILE
    assert record["xic_version"] == "4.3.15"
    assert record["xic_pin"] == XIC_PIN
    assert record["xic_tarball_sha256"] == XIC_TARBALL_SHA256
    assert record["script_sha256"] == REAL_SCRIPT_SHA256
    assert record["script_sha256"] == hashlib.sha256(
        RETAINED_SCRIPT.read_bytes()
    ).hexdigest()
    assert record["input_file_hashes"][SCRIPT_FILE] == record["script_sha256"]
    assert record["input_file_hashes"][INPUT_FILE] == hashlib.sha256(
        RETAINED_INPUT.read_bytes()
    ).hexdigest()
    assert record["output_file_hashes"][OUTPUT_GDS_FILE] == REAL_GDS_SHA256
    gds = parse_gds(RETAINED_GDS.read_bytes())
    analysis = analyse_gds(gds)
    assert analysis.box_a_area_um2 == record["results"]["box_a_area_um2"]
    assert analysis.box_b_area_um2 == record["results"]["box_b_area_um2"]
    assert analysis.triangle_area_um2 == record["results"]["triangle_area_um2"]
    assert analysis.total_area_um2 == record["results"]["total_area_um2"]
    assert analysis.cell_name == record["cell_name"]
    assert analysis.gds_layer == record["gds_layer"]
    assert analysis.gds_datatype == record["gds_datatype"]


def test_assess_rejects_tampered_total_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["total_area_um2"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_xictools_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_rel_error() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["rel_total_area_error"] = 0.0
    record["results"]["total_area_um2"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_xictools_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["all_gates_pass"] = False
    assessment = assess_xictools_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_entry() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["total_area_within_1e-9"] = False
    assessment = assess_xictools_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_boundary() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    # Move one Box A vertex by one database unit (1 nm): the
    # re-analysis of the recorded boundaries then raises -- a
    # tampered boundary is a structurally invalid record, and it
    # is never assessed as passed.
    record["boundaries"][0]["xy"][1][0] += 1
    record["all_gates_pass"] = True
    with pytest.raises(ValueError, match="invalid recorded boundaries"):
        assess_xictools_run(record)


def test_parse_rejects_structurally_invalid_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    del record["results"]
    with pytest.raises(ValueError, match="missing or invalid"):
        assess_xictools_run(record)


# --- Live test (real xic; runs when the pinned binary is present) ----------


def test_live_xic_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned Xic 4.3.15.

    Xic is an external tool installed isolated under
    ``$HOME/.cache/textlayout-xictools``, not in any pyproject extra
    or ``uv.lock``, so this executes only where the pinned binary
    is discoverable. It skips (never fails) on a machine whose
    Xic is absent or a different version -- including every
    CI test job, which installs from the lockfile; the isolated
    install is verified in
    ``docs/progress/evidence/2026-12-03-125100/``.
    """

    if not xic_available():
        pytest.skip("pinned Xic 4.3.15 not discoverable")
    adapter = XictoolsAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["total_area_um2"] == pytest.approx(
        EXPECTED_TOTAL_AREA_UM2, rel=GATE_MAX_REL_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "live-run")
    assert assessment.all_gates_pass is True
