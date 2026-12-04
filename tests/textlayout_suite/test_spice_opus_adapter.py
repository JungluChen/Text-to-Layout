"""SPICE OPUS typed solver adapter: absent-tool honesty, RC AC + step execution, reference.

The deterministic tests run without SPICE OPUS installed: they exercise
the missing-binary path, the predeclared RC truth, the ASCII raw
parse and gate logic on the retained real traces, and the adapter's
run path behind a fake ``spiceopus`` launcher whose version probe
answers the pinned 3.0 r407 and which writes the retained real raw
bytes (the fake is a POSIX script, so the fake-execution tests skip on
Windows; the probe, parse, gate, and assess tests run everywhere).
The live test runs the adapter against the real pinned SPICE OPUS
3.0 r407; it runs whenever the pinned binary is discoverable and
skips (never fails) when it is absent or a different version (SPICE
OPUS is an external tool installed isolated under
``$HOME/.cache/textlayout-spice-opus``, not in any pyproject extra or
``uv.lock`` -- so the live test skips in every CI test job, which
installs from the lockfile; the isolated install is verified in
``docs/progress/evidence/2026-12-04-091400/``).

NOTE: SPICE OPUS has no native Josephson-junction device model, so this
adapter covers the general-purpose SPICE engine with a series-RC
low-pass probe (AC sweep + step response), not a JJ transient; the
JJ RSJ transient is covered by JoSIM (#041), PSCAN2 (#042) and
WRspice (#043). See ``docs/integrations/spice-opus.md``.
"""

from __future__ import annotations

import hashlib
import json
import math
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

from textlayout.solvers.spice_opus_adapter import (
    AC_POINTS_PER_DECADE,
    AC_START_HZ,
    AC_STOP_HZ,
    CAPACITANCE_F,
    COMPONENT_NAME,
    CUTOFF_HZ,
    EXPECTED_AC_POINT_COUNT,
    GATE_AC_MAX_REL_ERROR,
    GATE_TRAN_MAX_REL_ERROR,
    INPUT_FILE,
    NETLIST_FILE,
    NETLIST_TEXT,
    RUN_RECORD_FILE,
    SPICE_OPUS_BINARY_BYTES,
    SPICE_OPUS_BINARY_SHA256,
    SPICE_OPUS_CACHE_DIRNAME,
    SPICE_OPUS_ENV_VAR,
    SPICE_OPUS_LICENSE,
    SPICE_OPUS_TARBALL_BYTES,
    SPICE_OPUS_TARBALL_SHA256,
    SPICE_OPUS_VERSION,
    OUTPUT_AC_RAW_FILE,
    OUTPUT_TRAN_RAW_FILE,
    RC_SECONDS,
    RESISTANCE_OHM,
    TRAN_STEP_US,
    TRAN_STOP_US,
    TRAN_TARGET_TIMES_US,
    SpiceOpusAdapter,
    SpiceOpusInput,
    ac_magnitude_exact,
    ac_phase_exact_rad,
    analyse_ac,
    analyse_traces,
    analyse_tran,
    assess_spice_opus_run,
    default_input,
    discover_spice_opus,
    gate_results,
    parse_spice_opus_raw_ac,
    parse_spice_opus_raw_tran,
    spice_opus_available,
    spice_opus_version,
    tran_step_exact,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-04-091400"
RETAINED_RUN = EVIDENCE_DIR / "spice_opus_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "spice_opus_smoke_input.json"
RETAINED_AC_RAW = EVIDENCE_DIR / "SpiceOpusProbe-ac.raw"
RETAINED_TRAN_RAW = EVIDENCE_DIR / "SpiceOpusProbe-tran.raw"
RETAINED_NETLIST = EVIDENCE_DIR / "SpiceOpusProbe.cir"

REAL_AC_RAW_SHA256 = "9f9cc71d2dbe63ffce61dcf70bc4399445ade3431628da59a71dd2a8017d9375"
REAL_AC_RAW_BYTES = 4153
REAL_TRAN_RAW_SHA256 = "e064fa5af50286154f8912bfa118202325fa6beeb6079b9d935b74915d7fb5bf"
REAL_TRAN_RAW_BYTES = 26768
REAL_NETLIST_SHA256 = "732125be235a6d6091477d58f9a09f5db0cd64a71938b5e6effcb03b120db822"
REAL_AC_WORST_REL_MAG_ERROR = 5.235987824221713e-16
REAL_AC_WORST_PHASE_ERROR_RAD = 2.220446049250313e-16
REAL_NEAREST_FC_FREQ_HZ = 15848.93192461115
REAL_NEAREST_FC_MAG = 0.7085869683561582
REAL_NEAREST_FC_REL_ERROR = 0.0
REAL_TRAN_POINT_COUNT = 522
REAL_TRAN_WORST_REL_ERROR = 4.342955991038666e-06
REAL_TRAN_VALUES_V = (
    0.6321233041003257,
    0.8646668544902527,
    0.9502141329480696,
    0.9816849556789871,
    0.9932623329493878,
)
REAL_TRAN_EXACT_V = (
    0.6321205588285577,
    0.8646647167633872,
    0.950212931632136,
    0.9816843611112658,
    0.9932620530009145,
)


def _neutralize_spice_opus_discovery(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Remove every ambient SPICE OPUS discovery surface for hermetic tests.

    SPICE OPUS is discovered from ``TEXTLAYOUT_SPICE_OPUS``, from
    ``spiceopus`` on ``PATH``, and from the repository ``.tools``
    tree plus every ``$HOME/.cache/textlayout-*`` directory. All
    three are neutralized here: the env var is deleted, ``PATH``
    points at an empty directory, and ``HOME`` points at an empty
    directory (so no cache root exists); ``TEXTLAYOUT_TOOLS_DIR``
    is deleted too. The hermetic tests below must not depend on a
    SPICE OPUS install that happens to be on the machine running
    the suite.
    """

    monkeypatch.delenv(SPICE_OPUS_ENV_VAR, raising=False)
    monkeypatch.delenv("TEXTLAYOUT_TOOLS_DIR", raising=False)
    empty_home = tmp_path / "home"
    empty_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(empty_home))
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty_bin))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``SpiceOpusAdapter.prepare``.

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


# --- Fake spiceopus launcher (C4, deterministic, no real binary) -------------


def _double_value_lines(raw_bytes: bytes) -> bytes:
    """Double every solver value in a retained SPICE OPUS raw file.

    Value lines start with a tab (index lines start with a space
    plus the point index); AC value lines are ``re,im`` pairs and
    tran value lines are a single voltage. Doubling the values
    makes the AC magnitudes and the step response wrong by ~2x, so
    the gates fail while the run itself succeeds.
    """

    lines = raw_bytes.decode("utf-8").splitlines()
    values_at = lines.index("Values:")
    out: list[str] = list(lines[: values_at + 1])
    for line in lines[values_at + 1 :]:
        # Only value lines (tab-prefixed) past "Values:" are doubled;
        # the Variables block above it is tab-prefixed too and must
        # be left alone.
        if line.startswith("\t"):
            body = line[1:]
            if "," in body:
                re_s, im_s = body.split(",")
                out.append(f"\t{float(re_s) * 2.0:.15e},{float(im_s) * 2.0:.15e}")
            else:
                out.append(f"\t{float(body) * 2.0:.15e}")
        else:
            out.append(line)
    return ("\n".join(out) + "\n").encode("utf-8")


def _fake_spice_opus_script(ac_path: Path, tran_path: Path, *, version_line: str) -> str:
    """Source of a fake ``spiceopus`` launcher.

    The version probe is stdin-driven (SPICE OPUS has no
    ``--version`` flag): with ``-c`` and no ``-b`` it reads stdin
    and answers ``version`` with the given version line. With
    ``-b`` it writes the retained real raw bytes to
    ``SpiceOpusProbe-ac.raw`` / ``SpiceOpusProbe-tran.raw`` in its
    working directory. The launcher also reproduces the real
    wrapper's ``exec $0.bin`` behaviour: invoked under the name
    ``spiceopus-config`` it fails with exit 127, because the real
    wrapper would then look for the nonexistent
    ``spiceopus-config.bin``.
    """

    return (
        f"#!{sys.executable}\n"
        "import os\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"AC = Path({str(ac_path)!r})\n"
        f"TRAN = Path({str(tran_path)!r})\n"
        f"VERSION_LINE = {version_line!r}\n"
        "name = os.path.basename(sys.argv[0])\n"
        "if name == 'spiceopus-config':\n"
        "    print('exec: spiceopus-config.bin: not found', file=sys.stderr)\n"
        "    raise SystemExit(127)\n"
        "if '-b' in sys.argv:\n"
        "    Path('SpiceOpusProbe-ac.raw').write_bytes(AC.read_bytes())\n"
        "    Path('SpiceOpusProbe-tran.raw').write_bytes(TRAN.read_bytes())\n"
        "    raise SystemExit(0)\n"
        "if '-c' in sys.argv:\n"
        "    data = sys.stdin.read()\n"
        "    if 'version' in data:\n"
        "        print(VERSION_LINE)\n"
        "        print('Date built: Aug 23 2023 -- 08:44:03')\n"
        "    raise SystemExit(0)\n"
    )


def _install_fake_spice_opus(
    tmp_path: Path, *, wrong_scale: bool = False, wrong_version: bool = False
) -> Path:
    """Write a fake ``spiceopus`` launcher that reports the pinned 3.0 r407.

    The fake answers the stdin version probe with the real banner
    and, for a driver invocation, writes the retained real raw
    bytes to ``SpiceOpusProbe-ac.raw`` / ``SpiceOpusProbe-tran.raw``
    in its working directory (with every solver value doubled
    when ``wrong_scale`` is set, so the RC gates then fail while
    the run itself succeeds; with ``wrong_version`` it reports
    2.33 r297 instead, so the pinned-version gate refuses it).
    It is a POSIX script and is only executed on non-Windows
    platforms (see the skip in the fake-execution tests).
    """

    ac_bytes = RETAINED_AC_RAW.read_bytes()
    tran_bytes = RETAINED_TRAN_RAW.read_bytes()
    if wrong_scale:
        ac_bytes = _double_value_lines(ac_bytes)
        tran_bytes = _double_value_lines(tran_bytes)
    fake_ac = tmp_path / "fake-spice-opus-output-ac.raw"
    fake_ac.write_bytes(ac_bytes)
    fake_tran = tmp_path / "fake-spice-opus-output-tran.raw"
    fake_tran.write_bytes(tran_bytes)
    version_line = (
        "Program: SpiceOpus (c), version: 2.33 r297 x86_64"
        if wrong_version
        else "Program: SpiceOpus (c), version: 3.0 r407 x86_64"
    )
    script = tmp_path / "bin" / "spiceopus"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        _fake_spice_opus_script(fake_ac, fake_tran, version_line=version_line),
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def _install_symlinked_fake_spice_opus(tmp_path: Path) -> Path:
    """Write a fake ``spiceopus`` launcher reached through a symlink.

    The real launcher is a symlink (``bin/spiceopus`` ->
    ``spiceopus-config``) whose wrapper ends in ``exec $0.bin``:
    resolving the symlink would rename the launcher
    ``spiceopus-config`` and make it look for the nonexistent
    ``spiceopus-config.bin`` (exit 127). The adapter must therefore
    make the discovered path absolute WITHOUT resolving symlinks.
    """

    ac_bytes = RETAINED_AC_RAW.read_bytes()
    tran_bytes = RETAINED_TRAN_RAW.read_bytes()
    fake_ac = tmp_path / "fake-symlink-output-ac.raw"
    fake_ac.write_bytes(ac_bytes)
    fake_tran = tmp_path / "fake-symlink-output-tran.raw"
    fake_tran.write_bytes(tran_bytes)
    target = tmp_path / "bin" / "spiceopus-config"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        _fake_spice_opus_script(
            fake_ac,
            fake_tran,
            version_line="Program: SpiceOpus (c), version: 3.0 r407 x86_64",
        ),
        encoding="utf-8",
    )
    target.chmod(0o755)
    link = tmp_path / "bin" / "spiceopus"
    link.symlink_to(target)
    return link


def _install_fake_spice_opus_no_write(tmp_path: Path) -> Path:
    """Write a fake ``spiceopus`` that reports 3.0 r407 but writes no raw file.

    Used to prove a re-run never re-promotes a previous run's output:
    it exits 0 on a driver invocation without writing anything.
    """

    script = tmp_path / "bin-nowrite" / "spiceopus"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        f"#!{sys.executable}\n"
        "import os\n"
        "import sys\n"
        "name = os.path.basename(sys.argv[0])\n"
        "if name == 'spiceopus-config':\n"
        "    print('exec: spiceopus-config.bin: not found', file=sys.stderr)\n"
        "    raise SystemExit(127)\n"
        "if '-b' in sys.argv:\n"
        "    raise SystemExit(0)\n"
        "if '-c' in sys.argv:\n"
        "    data = sys.stdin.read()\n"
        "    if 'version' in data:\n"
        "        print('Program: SpiceOpus (c), version: 3.0 r407 x86_64')\n"
        "        print('Date built: Aug 23 2023 -- 08:44:03')\n"
        "    raise SystemExit(0)\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


# --- Probe spec (C2) -------------------------------------------------------


def test_probe_spec_for_spice_opus_is_an_executable_probe() -> None:
    spec = load_probe_specs()[56]
    assert spec.modules == ()
    assert spec.executables == ("spiceopus", "spiceopus.exe")
    assert spec.env_var == "TEXTLAYOUT_SPICE_OPUS"
    assert spec.kind == "executable"


def test_probe_reports_missing_with_empty_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_spice_opus_discovery(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 56)
    probe = probe_target(target, load_probe_specs()[56], roots=[])
    assert probe.status == MISSING
    assert probe.kind == "executable"
    assert probe.path is None
    assert probe.version is None
    assert probe.detail == "not located on PATH, .tools, or $HOME/.cache/textlayout-*"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake spiceopus is a POSIX script and cannot execute on Windows",
)
def test_discover_accepts_install_prefix_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_spice_opus_discovery(monkeypatch, tmp_path)
    fake = _install_fake_spice_opus(tmp_path)
    prefix = tmp_path / "prefix"
    target_dir = prefix / "bin"
    target_dir.mkdir(parents=True)
    (target_dir / "spiceopus").write_bytes(fake.read_bytes())
    (target_dir / "spiceopus").chmod(0o755)
    monkeypatch.setenv(SPICE_OPUS_ENV_VAR, str(prefix))
    assert discover_spice_opus() == str(target_dir / "spiceopus")
    assert spice_opus_version() == SPICE_OPUS_VERSION
    assert spice_opus_available() is True


def test_probe_reports_found_with_fake_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_spice_opus_discovery(monkeypatch, tmp_path)
    fake = _install_fake_spice_opus(tmp_path)
    target = next(t for t in load_targets() if t.id == 56)
    probe = probe_target(target, load_probe_specs()[56], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None
    # Path-part check, not a "/"-joined suffix: on Windows the probe
    # path uses backslashes, so endswith("bin/spiceopus") is False
    # there (the #040 class of failure).
    assert Path(probe.path) == fake
    assert Path(probe.path).name == "spiceopus"
    # Executable probes never set a version (the inventory probe
    # records a version only for importable Python modules); the
    # pinned version is read from the launcher's stdin version probe
    # by the adapter.
    assert probe.version is None


# --- Adapter shape and absent-binary honesty (C1) --------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = SpiceOpusAdapter()
    assert adapter.name == "spice-opus"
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


def test_absent_spice_opus_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_spice_opus_discovery(monkeypatch, tmp_path)
    assert discover_spice_opus() is None
    assert spice_opus_version() is None
    assert spice_opus_available() is False
    adapter = SpiceOpusAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "spice-opus"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / INPUT_FILE).is_file()
    assert (tmp_path / "probe-run" / NETLIST_FILE).is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_spice_opus_version"] == SPICE_OPUS_VERSION
    assert evidence["spice_opus_tarball_sha256"] == SPICE_OPUS_TARBALL_SHA256
    # SPICE OPUS has no commit-SHA pin (unlike WRspice, whose source pin
    # is the release tag commit): upstream publishes no public
    # repository, so the tarball sha256 is the source pin -- the same
    # practice as ngspice #051.
    assert evidence["source_pin"] == SPICE_OPUS_TARBALL_SHA256


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_spice_opus_discovery(monkeypatch, tmp_path)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = SpiceOpusAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_spice_opus_discovery(monkeypatch, tmp_path)
    orphan = SimulationResult(
        status="prepared", solver="spice-opus", readiness_level=2, reason="no dir"
    )
    result = SpiceOpusAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact RC truth (C5, no SPICE OPUS needed) ------------------------------


def test_rc_truth_values() -> None:
    assert RESISTANCE_OHM == 1000.0
    assert CAPACITANCE_F == pytest.approx(10e-9, rel=0)
    assert RC_SECONDS == pytest.approx(10e-6, rel=0)
    assert CUTOFF_HZ == pytest.approx(15915.494309189533, rel=1e-12)
    assert AC_POINTS_PER_DECADE == 10
    assert AC_START_HZ == 100.0
    assert AC_STOP_HZ == 1e6
    assert EXPECTED_AC_POINT_COUNT == 41
    assert TRAN_STEP_US == 0.1
    assert TRAN_STOP_US == 50.0
    assert TRAN_TARGET_TIMES_US == (10.0, 20.0, 30.0, 40.0, 50.0)
    assert ac_magnitude_exact(CUTOFF_HZ) == pytest.approx(1.0 / math.sqrt(2.0), rel=1e-12)
    assert ac_phase_exact_rad(CUTOFF_HZ) == pytest.approx(-math.pi / 4, rel=1e-12)
    assert tran_step_exact(10e-6) == pytest.approx(1.0 - math.exp(-1.0), rel=1e-12)
    assert tran_step_exact(50e-6) == pytest.approx(1.0 - math.exp(-5.0), rel=1e-12)
    assert SPICE_OPUS_VERSION == "3.0 r407"
    assert SPICE_OPUS_TARBALL_SHA256 == (
        "3238984426e230be76ecec7296b342298c0e187d72f2d2426f79bc763f22aaa5"
    )
    assert SPICE_OPUS_TARBALL_BYTES == 33772048
    assert SPICE_OPUS_BINARY_SHA256 == (
        "947ef308dcdc250747fd5e652537b55bc12a962e18230e873c348024bb69cc45"
    )
    assert SPICE_OPUS_BINARY_BYTES == 60848544
    assert SPICE_OPUS_LICENSE == "SPICE OPUS License Agreement"
    assert SPICE_OPUS_CACHE_DIRNAME == "textlayout-spice-opus"
    assert COMPONENT_NAME == "SpiceOpusProbe"


def test_default_input_matches_retained_input() -> None:
    inputs = default_input()
    assert isinstance(inputs, SpiceOpusInput)
    retained = json.loads(RETAINED_INPUT.read_text(encoding="utf-8"))
    assert inputs.model_dump() == SpiceOpusInput.model_validate(retained).model_dump()
    assert inputs.netlist == NETLIST_TEXT
    assert inputs.netlist == RETAINED_NETLIST.read_text(encoding="utf-8")
    assert "vin in 0 dc 0 ac 1 pulse(0 1 0 1p 1p 1 2)" in inputs.netlist
    assert "r1 in out 1k" in inputs.netlist
    assert "c1 out 0 10n" in inputs.netlist
    assert ".ac dec 10 100 1e6" in inputs.netlist
    assert ".tran 0.1u 50u 0 0.1u" in inputs.netlist


def test_parse_retained_raws_match_truth() -> None:
    ac_trace = parse_spice_opus_raw_ac(RETAINED_AC_RAW.read_bytes())
    assert ac_trace.sample_count == EXPECTED_AC_POINT_COUNT
    assert ac_trace.freqs_hz[0] == pytest.approx(100.0, rel=1e-9)
    assert ac_trace.freqs_hz[-1] == pytest.approx(1e6, rel=1e-9)
    ac = analyse_ac(ac_trace)
    assert ac.sample_count == EXPECTED_AC_POINT_COUNT
    assert ac.worst_rel_mag_error == pytest.approx(REAL_AC_WORST_REL_MAG_ERROR, rel=1e-9)
    assert ac.worst_phase_error_rad == pytest.approx(REAL_AC_WORST_PHASE_ERROR_RAD, rel=1e-9)
    assert ac.nearest_fc_freq_hz == pytest.approx(REAL_NEAREST_FC_FREQ_HZ, rel=1e-12)
    assert ac.nearest_fc_mag == pytest.approx(REAL_NEAREST_FC_MAG, rel=1e-12)
    assert ac.nearest_fc_rel_error == pytest.approx(REAL_NEAREST_FC_REL_ERROR, abs=1e-15)
    assert ac.mag_monotonic_decreasing is True
    tran_trace = parse_spice_opus_raw_tran(RETAINED_TRAN_RAW.read_bytes())
    assert tran_trace.sample_count == REAL_TRAN_POINT_COUNT
    assert tran_trace.times_s[0] == 0.0
    assert tran_trace.times_s[-1] == pytest.approx(50e-6, rel=1e-9)
    tran = analyse_tran(tran_trace)
    assert tran.sample_count == REAL_TRAN_POINT_COUNT
    assert tran.t_start_s == 0.0
    assert tran.t_end_s == pytest.approx(50e-6, rel=1e-9)
    assert tran.worst_rel_error == pytest.approx(REAL_TRAN_WORST_REL_ERROR, rel=1e-9)
    for got, want in zip(tran.target_values_v, REAL_TRAN_VALUES_V):
        assert got == pytest.approx(want, rel=1e-12)
    for got, want in zip(tran.target_exact_v, REAL_TRAN_EXACT_V):
        assert got == pytest.approx(want, rel=1e-12)
    analysis = analyse_traces(ac_trace, tran_trace)
    gates = gate_results(analysis)
    assert len(gates) == 7
    assert all(gates.values())


def test_parse_spice_opus_raw_rejects_bad_input() -> None:
    good_ac = RETAINED_AC_RAW.read_bytes()
    good_tran = RETAINED_TRAN_RAW.read_bytes()

    with pytest.raises(ValueError, match="no 'Values:' section"):
        parse_spice_opus_raw_ac(b"Title: x\nNo. Variables: 2\nNo. Points: 1\n")
    with pytest.raises(ValueError, match="no 'Values:' section"):
        parse_spice_opus_raw_tran(b"Title: x\nNo. Variables: 2\nNo. Points: 1\n")
    with pytest.raises(ValueError, match="Flags 'real', expected 'complex'"):
        parse_spice_opus_raw_ac(good_ac.replace(b"Flags: complex", b"Flags: real"))
    with pytest.raises(ValueError, match="Flags 'complex', expected 'real'"):
        parse_spice_opus_raw_tran(good_tran.replace(b"Flags: real", b"Flags: complex"))
    with pytest.raises(ValueError, match="unexpected variables"):
        parse_spice_opus_raw_ac(good_ac.replace(b"v(out)", b"v(in)"))
    with pytest.raises(ValueError, match="non-numeric"):
        parse_spice_opus_raw_tran(good_tran.replace(b"6.249999843750004e-09", b"not-a-number", 1))
    with pytest.raises(ValueError, match="not strictly increasing"):
        lines = good_tran.decode("utf-8").splitlines()
        values_at = lines.index("Values:")
        # Duplicate the first point's time on the second point,
        # keeping the second point's index so the time check fires.
        first_time = lines[values_at + 1].split("\t")[1]
        idx, _ = lines[values_at + 4].split("\t")
        lines[values_at + 4] = f"{idx}\t{first_time}"
        parse_spice_opus_raw_tran(("\n".join(lines) + "\n").encode("utf-8"))


# --- Fake-binary execution path (C4, deterministic, no real binary) --------


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake spiceopus is a POSIX script and cannot execute on Windows",
)
def test_fake_spice_opus_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_spice_opus_discovery(monkeypatch, tmp_path)
    fake = _install_fake_spice_opus(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    assert discover_spice_opus() == str(fake)
    assert spice_opus_version() == SPICE_OPUS_VERSION
    assert spice_opus_available() is True
    adapter = SpiceOpusAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["ac_point_count"] == EXPECTED_AC_POINT_COUNT
    assert result.extracted_quantities["tran_point_count"] == REAL_TRAN_POINT_COUNT
    assert result.extracted_quantities["ac_worst_rel_mag_error"] == pytest.approx(
        REAL_AC_WORST_REL_MAG_ERROR, rel=1e-9
    )
    assert result.extracted_quantities["ac_worst_phase_error_rad"] == pytest.approx(
        REAL_AC_WORST_PHASE_ERROR_RAD, rel=1e-9
    )
    assert result.extracted_quantities["ac_nearest_fc_mag"] == pytest.approx(
        REAL_NEAREST_FC_MAG, rel=1e-12
    )
    assert result.extracted_quantities["ac_nearest_fc_rel_error"] == pytest.approx(
        REAL_NEAREST_FC_REL_ERROR, abs=1e-15
    )
    assert result.extracted_quantities["tran_worst_rel_error"] == pytest.approx(
        REAL_TRAN_WORST_REL_ERROR, rel=1e-9
    )
    for got, want in zip(result.extracted_quantities["tran_target_values_v"], REAL_TRAN_VALUES_V):
        assert got == pytest.approx(want, rel=1e-12)
    assert result.extracted_quantities["ac_raw_sha256"] == REAL_AC_RAW_SHA256
    assert result.extracted_quantities["ac_raw_bytes"] == REAL_AC_RAW_BYTES
    assert result.extracted_quantities["tran_raw_sha256"] == REAL_TRAN_RAW_SHA256
    assert result.extracted_quantities["tran_raw_bytes"] == REAL_TRAN_RAW_BYTES
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert result.readiness_level == 4
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_spice_opus_version"] == SPICE_OPUS_VERSION
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.ac_nearest_fc_mag == pytest.approx(REAL_NEAREST_FC_MAG, rel=1e-12)
    assert assessment.ac_nearest_fc_rel_error == pytest.approx(REAL_NEAREST_FC_REL_ERROR, abs=1e-15)
    assert assessment.tran_worst_rel_error == pytest.approx(REAL_TRAN_WORST_REL_ERROR, rel=1e-9)
    assert assessment.ac_point_count == EXPECTED_AC_POINT_COUNT
    assert assessment.tran_point_count == REAL_TRAN_POINT_COUNT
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
    reason="the fake spiceopus is a POSIX script and cannot execute on Windows",
)
def test_fake_spice_opus_wrong_scale_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_spice_opus_discovery(monkeypatch, tmp_path)
    fake = _install_fake_spice_opus(tmp_path, wrong_scale=True)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = SpiceOpusAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    # The doubled trace is re-serialised as ASCII, so the doubled
    # nearest-fc magnitude agrees with 2x the real magnitude to
    # float-text precision.
    assert result.extracted_quantities["ac_nearest_fc_mag"] == pytest.approx(
        REAL_NEAREST_FC_MAG * 2.0, rel=1e-9
    )
    assert result.extracted_quantities["tran_target_values_v"][0] == pytest.approx(
        REAL_TRAN_VALUES_V[0] * 2.0, rel=1e-9
    )
    assert result.readiness_level == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake spiceopus is a POSIX script and cannot execute on Windows",
)
def test_fake_spice_opus_wrong_version_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A launcher reporting a different version is not the pinned one.

    SPICE OPUS has no ``--version`` flag, so the adapter reads the
    version from the stdin ``version`` command; a 2.33 r297 answer
    must make the adapter skip, never execute.
    """

    _neutralize_spice_opus_discovery(monkeypatch, tmp_path)
    fake = _install_fake_spice_opus(tmp_path, wrong_version=True)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    assert discover_spice_opus() == str(fake)
    assert spice_opus_version() is None
    assert spice_opus_available() is False
    adapter = SpiceOpusAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SKIPPED_SOLVER_ABSENT"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake spiceopus is a POSIX script and cannot execute on Windows",
)
def test_symlinked_launcher_is_not_resolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The symlinked launcher must be invoked under its own name.

    The real launcher is a symlink (``bin/spiceopus`` ->
    ``spiceopus-config``) whose wrapper ends in ``exec $0.bin``:
    resolving the symlink would rename it ``spiceopus-config`` and
    make it look for the nonexistent ``spiceopus-config.bin``
    (exit 127). The adapter makes the discovered path absolute
    without resolving symlinks, so this run must execute.
    """

    _neutralize_spice_opus_discovery(monkeypatch, tmp_path)
    link = _install_symlinked_fake_spice_opus(tmp_path)
    monkeypatch.setenv("PATH", str(link.parent) + os.pathsep + os.environ["PATH"])
    assert discover_spice_opus() == str(link)
    assert spice_opus_version() == SPICE_OPUS_VERSION
    assert spice_opus_available() is True
    adapter = SpiceOpusAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True
    # The recorded binary path keeps the launcher name, not the
    # symlink target's name.
    record = json.loads((tmp_path / "probe-run" / RUN_RECORD_FILE).read_text(encoding="utf-8"))
    assert Path(record["spice_opus_binary"]).name == "spiceopus"


# --- Evidence honesty regressions ------------------------------------------


def test_verify_requires_real_evidence_not_just_flag() -> None:
    """A hand-built executed result is never PHYSICS_VERIFIED.

    The mutable ``all_gates_pass`` flag alone, even with an
    in-tolerance target comparison, must not mint a verified claim:
    verification also requires a finite extracted magnitude and an
    existing non-empty solver output on disk.
    """

    adapter = SpiceOpusAdapter()
    comparison = target_comparison(REAL_NEAREST_FC_MAG, REAL_NEAREST_FC_MAG, 1e-4, "|H(f)| at fc")
    assert comparison is not None and comparison["within_tolerance"] is True
    flag_only = SimulationResult(
        status="executed",
        solver="spice-opus",
        readiness_level=4,
        reason="hand-built",
        extracted_quantities={"all_gates_pass": True},
        target_comparison=comparison,
    )
    assert adapter.verify(flag_only) is False
    assert adapter.to_evidence(flag_only)["status"] == "SIMULATION_INVALID"
    with_value_but_no_output = SimulationResult(
        status="executed",
        solver="spice-opus",
        readiness_level=4,
        reason="hand-built",
        extracted_quantities={
            "all_gates_pass": True,
            "ac_nearest_fc_mag": REAL_NEAREST_FC_MAG,
            "ac_nearest_fc_exact": REAL_NEAREST_FC_MAG,
        },
        target_comparison=comparison,
    )
    assert adapter.verify(with_value_but_no_output) is False
    assert adapter.to_evidence(with_value_but_no_output)["status"] == "SIMULATION_INVALID"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake spiceopus is a POSIX script and cannot execute on Windows",
)
def test_execute_rejects_stale_raw_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A re-run never re-promotes the previous run's traces.

    After a successful run, a second launch that exits 0 without
    writing raw files must fail: the stale raw files and run record
    are removed before launching.
    """

    _neutralize_spice_opus_discovery(monkeypatch, tmp_path)
    fake = _install_fake_spice_opus(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = SpiceOpusAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    first = adapter.execute(prepared)
    assert first.status == "executed"
    assert (tmp_path / "probe-run" / OUTPUT_AC_RAW_FILE).is_file()
    assert (tmp_path / "probe-run" / OUTPUT_TRAN_RAW_FILE).is_file()
    assert (tmp_path / "probe-run" / RUN_RECORD_FILE).is_file()
    no_write = _install_fake_spice_opus_no_write(tmp_path)
    monkeypatch.setenv("PATH", str(no_write.parent) + os.pathsep + os.environ["PATH"])
    second = adapter.execute(prepared)
    assert second.status == "failed"
    assert "missing or invalid" in second.reason
    assert not (tmp_path / "probe-run" / RUN_RECORD_FILE).is_file()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake spiceopus is a POSIX script and cannot execute on Windows",
)
def test_execute_with_relative_output_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A relative output directory still executes.

    The netlist path recorded by prepare() is relative to the
    caller's working directory; execute() resolves it before
    launching the child with cwd set to the output directory.
    """

    _neutralize_spice_opus_discovery(monkeypatch, tmp_path)
    fake = _install_fake_spice_opus(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    monkeypatch.chdir(tmp_path)
    adapter = SpiceOpusAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir="probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake spiceopus is a POSIX script and cannot execute on Windows",
)
def test_execute_with_bare_executable_name_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bare PATH name is resolved before hashing.

    ``execute(prepared, executable="spiceopus")`` used to keep the bare
    name, which made the binary-hash step raise FileNotFoundError.
    """

    _neutralize_spice_opus_discovery(monkeypatch, tmp_path)
    fake = _install_fake_spice_opus(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = SpiceOpusAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="spiceopus")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake spiceopus is a POSIX script and cannot execute on Windows",
)
def test_execute_with_install_prefix_directory_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An install-prefix directory is resolved to its binary."""

    _neutralize_spice_opus_discovery(monkeypatch, tmp_path)
    fake = _install_fake_spice_opus(tmp_path)
    prefix = tmp_path / "prefix"
    target_dir = prefix / "bin"
    target_dir.mkdir(parents=True)
    (target_dir / "spiceopus").write_bytes(fake.read_bytes())
    (target_dir / "spiceopus").chmod(0o755)
    adapter = SpiceOpusAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable=str(prefix))
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake spiceopus is a POSIX script and cannot execute on Windows",
)
def test_verify_unverifies_when_raw_output_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleting the AC raw output after execution un-verifies the run."""

    _neutralize_spice_opus_discovery(monkeypatch, tmp_path)
    fake = _install_fake_spice_opus(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = SpiceOpusAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True
    (tmp_path / "probe-run" / OUTPUT_AC_RAW_FILE).unlink()
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake spiceopus is a POSIX script and cannot execute on Windows",
)
def test_execute_with_relative_executable_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative executable path is resolved before launching.

    Discovery and the version probe succeed from the caller's
    directory, but the subprocess runs with cwd set to the output
    directory, so a relative ``bin/spiceopus`` must be made absolute
    before probing, launching, and hashing.
    """

    _neutralize_spice_opus_discovery(monkeypatch, tmp_path)
    fake = _install_fake_spice_opus(tmp_path)
    monkeypatch.chdir(tmp_path)
    adapter = SpiceOpusAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="bin/spiceopus")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True
    record = json.loads((tmp_path / "probe-run" / RUN_RECORD_FILE).read_text(encoding="utf-8"))
    assert Path(record["spice_opus_binary"]).resolve() == fake.resolve()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake spiceopus is a POSIX script and cannot execute on Windows",
)
def test_verify_rejects_tampered_magnitude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A tampered extracted value must not stay PHYSICS_VERIFIED.

    The target comparison is a stale record of the run, so the error
    is recomputed from the extracted magnitude itself: doubling
    the magnitude must un-verify the run even though the recorded
    comparison still claims to be within tolerance.
    """

    _neutralize_spice_opus_discovery(monkeypatch, tmp_path)
    fake = _install_fake_spice_opus(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = SpiceOpusAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert adapter.verify(result) is True
    result.extracted_quantities["ac_nearest_fc_mag"] *= 2.0
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -----------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = SpiceOpusAdapter().parse(RETAINED_RUN.parent)
    assert assessment.all_gates_pass is True
    assert assessment.spice_opus_version == "3.0 r407"
    assert assessment.ac_point_count == EXPECTED_AC_POINT_COUNT
    assert assessment.tran_point_count == REAL_TRAN_POINT_COUNT
    assert assessment.ac_worst_rel_mag_error == pytest.approx(REAL_AC_WORST_REL_MAG_ERROR, rel=1e-9)
    assert assessment.ac_worst_phase_error_rad == pytest.approx(
        REAL_AC_WORST_PHASE_ERROR_RAD, rel=1e-9
    )
    assert assessment.ac_nearest_fc_freq_hz == pytest.approx(REAL_NEAREST_FC_FREQ_HZ, rel=1e-12)
    assert assessment.ac_nearest_fc_mag == pytest.approx(REAL_NEAREST_FC_MAG, rel=1e-12)
    assert assessment.ac_nearest_fc_rel_error == pytest.approx(REAL_NEAREST_FC_REL_ERROR, abs=1e-15)
    assert assessment.tran_worst_rel_error == pytest.approx(REAL_TRAN_WORST_REL_ERROR, rel=1e-9)
    assert assessment.ac_raw_sha256 == REAL_AC_RAW_SHA256
    assert assessment.ac_raw_bytes == REAL_AC_RAW_BYTES
    assert assessment.tran_raw_sha256 == REAL_TRAN_RAW_SHA256
    assert assessment.tran_raw_bytes == REAL_TRAN_RAW_BYTES
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_raws_match_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert record["ac_raw_sha256"] == REAL_AC_RAW_SHA256
    assert record["ac_raw_bytes"] == len(RETAINED_AC_RAW.read_bytes())
    assert record["ac_raw_bytes"] == REAL_AC_RAW_BYTES
    assert record["tran_raw_sha256"] == REAL_TRAN_RAW_SHA256
    assert record["tran_raw_bytes"] == len(RETAINED_TRAN_RAW.read_bytes())
    assert record["tran_raw_bytes"] == REAL_TRAN_RAW_BYTES
    assert record["output_ac_raw_file"] == OUTPUT_AC_RAW_FILE
    assert record["output_tran_raw_file"] == OUTPUT_TRAN_RAW_FILE
    assert record["netlist_file"] == NETLIST_FILE
    assert record["spice_opus_version"] == "3.0 r407"
    assert record["spice_opus_tarball_sha256"] == SPICE_OPUS_TARBALL_SHA256
    assert record["netlist_sha256"] == REAL_NETLIST_SHA256
    assert record["netlist_sha256"] == hashlib.sha256(RETAINED_NETLIST.read_bytes()).hexdigest()
    assert record["input_file_hashes"][NETLIST_FILE] == record["netlist_sha256"]
    assert (
        record["input_file_hashes"][INPUT_FILE]
        == hashlib.sha256(RETAINED_INPUT.read_bytes()).hexdigest()
    )
    assert record["output_file_hashes"][OUTPUT_AC_RAW_FILE] == REAL_AC_RAW_SHA256
    assert record["output_file_hashes"][OUTPUT_TRAN_RAW_FILE] == REAL_TRAN_RAW_SHA256
    ac_trace = parse_spice_opus_raw_ac(RETAINED_AC_RAW.read_bytes())
    ac = analyse_ac(ac_trace)
    assert ac.nearest_fc_mag == record["results"]["ac_nearest_fc_mag"]
    assert ac.worst_rel_mag_error == record["results"]["ac_worst_rel_mag_error"]
    assert ac.worst_phase_error_rad == record["results"]["ac_worst_phase_error_rad"]
    tran_trace = parse_spice_opus_raw_tran(RETAINED_TRAN_RAW.read_bytes())
    tran = analyse_tran(tran_trace)
    assert tran.target_values_v == tuple(record["results"]["tran_target_values_v"])
    assert tran.worst_rel_error == record["results"]["tran_worst_rel_error"]


def test_assess_rejects_tampered_magnitude() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["ac_nearest_fc_mag"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_spice_opus_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_rel_error() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["ac_nearest_fc_rel_error"] = 0.0
    record["results"]["ac_nearest_fc_mag"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_spice_opus_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["all_gates_pass"] = False
    assessment = assess_spice_opus_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_entry() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["ac_mag_within_1e-6"] = False
    assessment = assess_spice_opus_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_monotonic_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["ac_mag_monotonic_decreasing"] = False
    assessment = assess_spice_opus_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_tran_coverage_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["tran_covers_0_to_50us"] = False
    assessment = assess_spice_opus_run(record)
    assert assessment.all_gates_pass is False


def test_parse_rejects_structurally_invalid_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    del record["results"]
    with pytest.raises(ValueError, match="missing or invalid"):
        assess_spice_opus_run(record)


# --- Live test (real SPICE OPUS; runs when the pinned binary is present) ----


def test_live_spice_opus_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned SPICE OPUS 3.0 r407.

    SPICE OPUS is an external tool installed isolated under
    ``$HOME/.cache/textlayout-spice-opus``, not in any pyproject extra
    or ``uv.lock``, so this executes only where the pinned binary
    is discoverable. It skips (never fails) on a machine whose
    SPICE OPUS is absent or a different version -- including every
    CI test job, which installs from the lockfile; the isolated
    install is verified in
    ``docs/progress/evidence/2026-12-04-091400/``.
    """

    if not spice_opus_available():
        pytest.skip("pinned SPICE OPUS 3.0 r407 not discoverable")
    adapter = SpiceOpusAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["ac_nearest_fc_mag"] == pytest.approx(
        REAL_NEAREST_FC_MAG, rel=GATE_AC_MAX_REL_ERROR
    )
    assert result.extracted_quantities["tran_worst_rel_error"] <= GATE_TRAN_MAX_REL_ERROR
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "live-run")
    assert assessment.all_gates_pass is True
