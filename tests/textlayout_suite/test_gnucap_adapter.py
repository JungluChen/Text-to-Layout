"""GnuCAP typed solver adapter: absent-tool honesty, RC AC + step execution, reference.

The deterministic tests run without GnuCAP installed: they exercise
the missing-binary path, the predeclared RC truth, the stdout-table
parse and gate logic on the retained real output, and the adapter's
run path behind a fake ``gnucap`` whose version probe answers the
pinned ``pulse_evt 2026.12.03`` banner and which prints the retained
real stdout (the fake is a POSIX script, so the fake-execution tests
skip on Windows; the probe, parse, gate, and assess tests run
everywhere). The live test runs the adapter against the real pinned
GnuCAP; it runs whenever the pinned binary is discoverable and
skips (never fails) when it is absent or a different version (GnuCAP
is an external tool installed isolated under
``$HOME/.cache/textlayout-gnucap``, not in any pyproject extra or
``uv.lock`` -- so the live test skips in every CI test job, which
installs from the lockfile; the isolated install is verified in
``docs/progress/evidence/2026-12-04-042420/``).

NOTE: GnuCAP has no native Josephson-junction device model, so this
adapter covers the general-purpose SPICE-class engine with a
series-RC low-pass probe (AC sweep + step response), not a JJ
transient; the JJ RSJ transient is covered by JoSIM (#041), PSCAN2
(#042) and WRspice (#043). See ``docs/integrations/gnucap.md``.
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

from textlayout.solvers.gnucap_adapter import (
    AC_POINTS_PER_DECADE,
    AC_START_HZ,
    AC_STOP_HZ,
    CAPACITANCE_F,
    COMPONENT_NAME,
    CUTOFF_HZ,
    EXPECTED_AC_POINT_COUNT,
    EXPECTED_TRAN_POINT_COUNT,
    GATE_AC_MAX_PHASE_ERROR_RAD,
    GATE_AC_MAX_REL_ERROR,
    GATE_TRAN_MAX_REL_ERROR,
    GNUCAP_BINARY_BYTES,
    GNUCAP_BINARY_SHA256,
    GNUCAP_CACHE_DIRNAME,
    GNUCAP_COMMIT,
    GNUCAP_COMMIT_DATE,
    GNUCAP_ENV_VAR,
    GNUCAP_LIB_BYTES,
    GNUCAP_LIB_SHA256,
    GNUCAP_LICENSE,
    GNUCAP_TARBALL_BYTES,
    GNUCAP_TARBALL_SHA256,
    GNUCAP_VERSION,
    INPUT_FILE,
    NETLIST_FILE,
    NETLIST_TEXT,
    RC_SECONDS,
    RESISTANCE_OHM,
    RUN_RECORD_FILE,
    STDERR_FILE,
    STDOUT_FILE,
    TRAN_START_US,
    TRAN_STEP_US,
    TRAN_STOP_US,
    TRAN_TARGET_TIMES_US,
    GnucapAdapter,
    GnucapInput,
    ac_magnitude_exact,
    ac_phase_exact_rad,
    analyse_ac,
    analyse_traces,
    analyse_tran,
    assess_gnucap_run,
    default_input,
    discover_gnucap,
    gate_results,
    gnucap_available,
    gnucap_version,
    parse_engineering_number,
    parse_gnucap_stdout_ac,
    parse_gnucap_stdout_tran,
    tran_step_exact,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-04-042420"
RETAINED_RUN = EVIDENCE_DIR / "gnucap_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "gnucap_smoke_input.json"
RETAINED_STDOUT = EVIDENCE_DIR / "gnucap.stdout.txt"
RETAINED_NETLIST = EVIDENCE_DIR / "GnucapProbe.ckt"

REAL_STDOUT_SHA256 = "3436dac47b8fca55d601416e14464c070b713d62338be05aa1cf35b6f9024182"
REAL_STDOUT_BYTES = 24828
REAL_NETLIST_SHA256 = "96f869d5b67b5425794c10199e3f7320b6852309f744bb2cac0e1b3429212acb"
REAL_AC_WORST_REL_MAG_ERROR = 9.997467857992798e-09
REAL_AC_WORST_PHASE_ERROR_RAD = 4.999957115003895e-09
REAL_NEAREST_FC_FREQ_HZ = 15848.931924611099
REAL_NEAREST_FC_MAG = 0.708586964828072
REAL_NEAREST_FC_REL_ERROR = 4.979046220627705e-09
REAL_TRAN_POINT_COUNT = 501
REAL_TRAN_WORST_REL_ERROR = 4.837859118130316e-06
REAL_TRAN_VALUES_V = (
    0.632123616938767,
    0.864666967726353,
    0.950214173525171,
    0.981684969809843,
    0.993262332384614,
)
REAL_TRAN_EXACT_V = (
    0.6321205588285577,
    0.8646647167633872,
    0.950212931632136,
    0.9816843611112658,
    0.9932620530009145,
)


def _neutralize_gnucap_discovery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Remove every ambient GnuCAP discovery surface for hermetic tests.

    GnuCAP is discovered from ``TEXTLAYOUT_GNUCAP``, from ``gnucap``
    on ``PATH``, and from the repository ``.tools`` tree plus every
    ``$HOME/.cache/textlayout-*`` directory. All three are neutralized
    here: the env var is deleted, ``PATH`` points at an empty
    directory, and ``HOME`` points at an empty directory (so no cache
    root exists); ``TEXTLAYOUT_TOOLS_DIR`` is deleted too. The hermetic
    tests below must not depend on a GnuCAP install that happens to be
    on the machine running the suite.
    """

    monkeypatch.delenv(GNUCAP_ENV_VAR, raising=False)
    monkeypatch.delenv("TEXTLAYOUT_TOOLS_DIR", raising=False)
    empty_home = tmp_path / "home"
    empty_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(empty_home))
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty_bin))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``GnucapAdapter.prepare``.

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


# --- Fake gnucap (C4, deterministic, no real binary) -------------------------


def _double_gnucap_values(data: bytes) -> bytes:
    """Double every solver value in a retained GnuCAP stdout.

    The ``#Freq`` table's magnitude and phase columns and the
    ``#Time`` table's voltage column are doubled; frequencies and
    times are left alone. Doubling the values makes the AC magnitudes
    and the step response wrong by ~2x, so the gates fail while the
    run itself succeeds. (Doubled phases stay inside [-180, 180]
    degrees, so the parse still succeeds.)
    """

    lines = data.decode("utf-8").splitlines()
    out: list[str] = []
    table: str | None = None
    for line in lines:
        if line.startswith("#Freq"):
            table = "ac"
            out.append(line)
            continue
        if line.startswith("#Time"):
            table = "tran"
            out.append(line)
            continue
        fields = line.split()
        if table == "ac" and len(fields) == 3:
            try:
                # GnuCAP prints engineering suffixes (1.K, 15.8489319246111K,
                # 1.Meg), so plain float() cannot parse the frequencies.
                f, m, p = (parse_engineering_number(x) for x in fields)
            except ValueError:
                table = None
                out.append(line)
                continue
            out.append(f"{f!r} {m * 2.0!r} {p * 2.0!r}")
            continue
        if table == "tran" and len(fields) == 2:
            try:
                t, v = (parse_engineering_number(x) for x in fields)
            except ValueError:
                table = None
                out.append(line)
                continue
            out.append(f"{t!r} {v * 2.0!r}")
            continue
        table = None
        out.append(line)
    return ("\n".join(out) + "\n").encode("utf-8")


def _fake_gnucap_script(
    stdout_path: Path, *, version: str, no_write: bool = False
) -> str:
    """Source of a fake ``gnucap`` binary.

    GnuCAP has no ``--version`` flag: ``gnucap --version`` prints the
    sign-on banner (``main version: <version>``) and then reports the
    unknown ``version`` command before exiting 0 on EOF. With
    ``--acs -b <netlist>`` it prints the retained real stdout to its
    own stdout (which the adapter's ``run_subprocess`` captures into
    ``gnucap.stdout.txt``).
    """

    return (
        f"#!{sys.executable}\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"STDOUT = Path({str(stdout_path)!r})\n"
        f"VERSION = {version!r}\n"
        "args = sys.argv[1:]\n"
        "if args == ['--version']:\n"
        "    print('Gnucap: The Gnu Circuit Analysis Package.')\n"
        "    print('main version: ' + VERSION)\n"
        "    print('core-lib version: ' + VERSION)\n"
        "    print('default plugins: ' + VERSION)\n"
        "    print('version')\n"
        '    print("^? what\'s this?")\n'
        "    raise SystemExit(0)\n"
        "if args[:2] == ['--acs', '-b']:\n"
        + (
            "    raise SystemExit(0)\n"
            if no_write
            else "    sys.stdout.buffer.write(STDOUT.read_bytes())\n    raise SystemExit(0)\n"
        )
        + "raise SystemExit(2)\n"
    )


def _install_fake_gnucap(
    tmp_path: Path, *, wrong_scale: bool = False, wrong_version: bool = False
) -> Path:
    """Write a fake ``gnucap`` that reports the pinned version.

    The fake answers the ``--version`` banner probe with the pinned
    ``pulse_evt 2026.12.03`` and, for a driver invocation, prints the
    retained real stdout (with every solver value doubled when
    ``wrong_scale`` is set, so the RC gates then fail while the run
    itself succeeds; with ``wrong_version`` it reports
    ``pulse_evt 2020.01.01`` instead, so the pinned-version gate
    refuses it). It is a POSIX script and is only executed on
    non-Windows platforms (see the skip in the fake-execution tests).
    """

    stdout_bytes = RETAINED_STDOUT.read_bytes()
    if wrong_scale:
        stdout_bytes = _double_gnucap_values(stdout_bytes)
    fake_stdout = tmp_path / "fake-gnucap-stdout.txt"
    fake_stdout.parent.mkdir(parents=True, exist_ok=True)
    fake_stdout.write_bytes(stdout_bytes)
    version = "pulse_evt 2020.01.01" if wrong_version else GNUCAP_VERSION
    script = tmp_path / "bin" / "gnucap"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        _fake_gnucap_script(fake_stdout, version=version),
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def _install_fake_gnucap_no_write(tmp_path: Path) -> Path:
    """Write a fake ``gnucap`` that reports the pinned version but prints nothing.

    Used to prove a re-run never re-promotes a previous run's output:
    it exits 0 on a driver invocation without printing anything.
    """

    script = tmp_path / "bin-nowrite" / "gnucap"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        _fake_gnucap_script(
            tmp_path / "fake-gnucap-stdout.txt", version=GNUCAP_VERSION, no_write=True
        ),
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


# --- Probe spec (C2) -------------------------------------------------------


def test_probe_spec_for_gnucap_is_an_executable_probe() -> None:
    spec = load_probe_specs()[60]
    assert spec.modules == ()
    assert spec.executables == ("gnucap", "gnucap.exe")
    assert spec.env_var == "TEXTLAYOUT_GNUCAP"
    assert spec.kind == "executable"
    assert spec.note is not None and "060-gnucap.json" in spec.note


def test_probe_reports_missing_with_empty_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gnucap_discovery(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 60)
    probe = probe_target(target, load_probe_specs()[60], roots=[])
    assert probe.status == MISSING
    assert probe.kind == "executable"
    assert probe.path is None
    assert probe.version is None
    assert probe.detail == "not located on PATH, .tools, or $HOME/.cache/textlayout-*"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake gnucap is a POSIX script and cannot execute on Windows",
)
def test_discover_accepts_install_prefix_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gnucap_discovery(monkeypatch, tmp_path)
    fake = _install_fake_gnucap(tmp_path)
    prefix = tmp_path / "prefix"
    target_dir = prefix / "bin"
    target_dir.mkdir(parents=True)
    (target_dir / "gnucap").write_bytes(fake.read_bytes())
    (target_dir / "gnucap").chmod(0o755)
    monkeypatch.setenv(GNUCAP_ENV_VAR, str(prefix))
    assert discover_gnucap() == str(target_dir / "gnucap")
    assert gnucap_version() == GNUCAP_VERSION
    assert gnucap_available() is True


def test_probe_reports_found_with_fake_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gnucap_discovery(monkeypatch, tmp_path)
    fake = _install_fake_gnucap(tmp_path)
    target = next(t for t in load_targets() if t.id == 60)
    probe = probe_target(target, load_probe_specs()[60], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None
    # Path-part check, not a "/"-joined suffix: on Windows the probe
    # path uses backslashes, so endswith("bin/gnucap") is False
    # there (the #040 class of failure).
    assert Path(probe.path) == fake
    assert Path(probe.path).name == "gnucap"
    # Executable probes never set a version (the inventory probe
    # records a version only for importable Python modules); the
    # pinned version is read from the banner by the adapter.
    assert probe.version is None


# --- Adapter shape and absent-binary honesty (C1) --------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = GnucapAdapter()
    assert adapter.name == "gnucap"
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


def test_absent_gnucap_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gnucap_discovery(monkeypatch, tmp_path)
    assert discover_gnucap() is None
    assert gnucap_version() is None
    assert gnucap_available() is False
    adapter = GnucapAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "gnucap"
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
    assert evidence["required_gnucap_version"] == GNUCAP_VERSION
    assert evidence["gnucap_tarball_sha256"] == GNUCAP_TARBALL_SHA256
    # GnuCAP's source pin is the pinned develop-head commit (unlike
    # SPICE OPUS #056, whose source pin is the tarball sha because no
    # public repository exists).
    assert evidence["source_pin"] == GNUCAP_COMMIT
    assert evidence["gnucap_commit"] == GNUCAP_COMMIT


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gnucap_discovery(monkeypatch, tmp_path)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = GnucapAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gnucap_discovery(monkeypatch, tmp_path)
    orphan = SimulationResult(
        status="prepared", solver="gnucap", readiness_level=2, reason="no dir"
    )
    result = GnucapAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact RC truth (C5, no GnuCAP needed) ----------------------------------


def test_rc_truth_values() -> None:
    assert RESISTANCE_OHM == 1000.0
    assert CAPACITANCE_F == pytest.approx(10e-9, rel=0)
    assert RC_SECONDS == pytest.approx(10e-6, rel=0)
    assert CUTOFF_HZ == pytest.approx(15915.494309189533, rel=1e-12)
    assert AC_POINTS_PER_DECADE == 10
    assert AC_START_HZ == 100.0
    assert AC_STOP_HZ == 1e6
    assert EXPECTED_AC_POINT_COUNT == 41
    assert EXPECTED_TRAN_POINT_COUNT == 501
    assert TRAN_START_US == 0.0
    assert TRAN_STEP_US == 0.1
    assert TRAN_STOP_US == 50.0
    assert TRAN_TARGET_TIMES_US == (10.0, 20.0, 30.0, 40.0, 50.0)
    assert ac_magnitude_exact(CUTOFF_HZ) == pytest.approx(
        1.0 / math.sqrt(2.0), rel=1e-12
    )
    assert ac_phase_exact_rad(CUTOFF_HZ) == pytest.approx(-math.pi / 4, rel=1e-12)
    assert tran_step_exact(10e-6) == pytest.approx(1.0 - math.exp(-1.0), rel=1e-12)
    assert tran_step_exact(50e-6) == pytest.approx(1.0 - math.exp(-5.0), rel=1e-12)
    assert GNUCAP_VERSION == "pulse_evt 2026.12.03"
    assert GNUCAP_COMMIT == "dc8103a79e73a8f9507a100f24bd807b4cb5d77e"
    assert GNUCAP_COMMIT_DATE == "2026-12-03"
    assert GNUCAP_TARBALL_SHA256 == (
        "f87de21317e7ba632a151908c9110a444bb8c9942370a719a5dc9eba0eb7b7ab"
    )
    assert GNUCAP_TARBALL_BYTES == 1432827
    assert GNUCAP_BINARY_SHA256 == (
        "cd1763d4a19c01088aa906b9ec6b745053ad530ec41f265361f1529e712e5a25"
    )
    assert GNUCAP_BINARY_BYTES == 95648
    assert GNUCAP_LIB_SHA256 == (
        "d6b6f736615f76d43115f42385ea87705687889a7476cbded9bc00f3901f9b9a"
    )
    assert GNUCAP_LIB_BYTES == 1552824
    assert GNUCAP_LICENSE == "GPL-3.0-or-later"
    assert GNUCAP_CACHE_DIRNAME == "textlayout-gnucap"
    assert COMPONENT_NAME == "GnucapProbe"


def test_parse_engineering_number() -> None:
    assert parse_engineering_number("1.K") == pytest.approx(1000.0, rel=0)
    assert parse_engineering_number("1.Meg") == pytest.approx(1e6, rel=0)
    assert parse_engineering_number("100.n") == pytest.approx(1e-7, rel=0)
    assert parse_engineering_number("1.p") == pytest.approx(1e-12, rel=0)
    assert parse_engineering_number("10u") == pytest.approx(1e-5, rel=0)
    assert parse_engineering_number("125.89") == pytest.approx(125.89, rel=0)
    assert parse_engineering_number("1.5e3") == pytest.approx(1500.0, rel=0)
    with pytest.raises(ValueError, match="not a GnuCAP number"):
        parse_engineering_number("not-a-number")
    with pytest.raises(ValueError, match="not a GnuCAP number"):
        parse_engineering_number("1.X")


def test_default_input_matches_retained_input() -> None:
    inputs = default_input()
    assert isinstance(inputs, GnucapInput)
    retained = json.loads(RETAINED_INPUT.read_text(encoding="utf-8"))
    assert inputs.model_dump() == GnucapInput.model_validate(retained).model_dump()
    assert inputs.netlist == NETLIST_TEXT
    assert inputs.netlist == RETAINED_NETLIST.read_text(encoding="utf-8")
    assert "V1 in 0 dc 0 ac 1 pulse(0 1 0 1p 1p 1 2)" in inputs.netlist
    assert "R1 in out 1k" in inputs.netlist
    assert "C1 out 0 10n" in inputs.netlist
    assert ".options numdgt=15" in inputs.netlist
    assert ".ac dec 10 100 1e6" in inputs.netlist
    assert ".tran 0 50u 0.1u" in inputs.netlist


def test_parse_retained_stdout_matches_truth() -> None:
    ac_trace = parse_gnucap_stdout_ac(RETAINED_STDOUT.read_bytes())
    assert ac_trace.sample_count == EXPECTED_AC_POINT_COUNT
    assert ac_trace.freqs_hz[0] == pytest.approx(100.0, rel=1e-9)
    assert ac_trace.freqs_hz[-1] == pytest.approx(1e6, rel=1e-9)
    ac = analyse_ac(ac_trace)
    assert ac.sample_count == EXPECTED_AC_POINT_COUNT
    assert ac.worst_rel_mag_error == pytest.approx(
        REAL_AC_WORST_REL_MAG_ERROR, rel=1e-9
    )
    assert ac.worst_phase_error_rad == pytest.approx(
        REAL_AC_WORST_PHASE_ERROR_RAD, rel=1e-9
    )
    assert ac.nearest_fc_freq_hz == pytest.approx(REAL_NEAREST_FC_FREQ_HZ, rel=1e-12)
    assert ac.nearest_fc_mag == pytest.approx(REAL_NEAREST_FC_MAG, rel=1e-12)
    assert ac.nearest_fc_rel_error == pytest.approx(REAL_NEAREST_FC_REL_ERROR, rel=1e-9)
    assert ac.mag_monotonic_decreasing is True
    tran_trace = parse_gnucap_stdout_tran(RETAINED_STDOUT.read_bytes())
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
    assert len(gates) == 8
    assert all(gates.values())


def test_parse_gnucap_stdout_rejects_bad_input() -> None:
    good = RETAINED_STDOUT.read_bytes()

    with pytest.raises(ValueError, match="no table header"):
        parse_gnucap_stdout_ac(
            b"Gnucap: The Gnu Circuit Analysis Package.\nno tables here\n"
        )
    with pytest.raises(ValueError, match="no table header"):
        parse_gnucap_stdout_tran(
            b"Gnucap: The Gnu Circuit Analysis Package.\nno tables here\n"
        )
    # Empty AC table: truncate right after the header line.
    lines = good.decode("utf-8").splitlines()
    ac_header = next(i for i, ln in enumerate(lines) if ln.startswith("#Freq"))
    with pytest.raises(ValueError, match="no data rows"):
        parse_gnucap_stdout_ac(
            ("\n".join(lines[: ac_header + 1]) + "\n").encode("utf-8")
        )
    # Negative AC magnitude on the first data row.
    bad = list(lines)
    row = bad[ac_header + 1].split()
    row[1] = "-0.5"
    bad[ac_header + 1] = " ".join(row)
    with pytest.raises(ValueError, match="magnitude is negative"):
        parse_gnucap_stdout_ac(("\n".join(bad) + "\n").encode("utf-8"))
    # AC phase outside [-180, 180] on the first data row.
    bad = list(lines)
    row = bad[ac_header + 1].split()
    row[2] = "200"
    bad[ac_header + 1] = " ".join(row)
    with pytest.raises(ValueError, match="phase is outside"):
        parse_gnucap_stdout_ac(("\n".join(bad) + "\n").encode("utf-8"))
    # Non-increasing AC frequency: duplicate the first frequency on
    # the second data row.
    bad = list(lines)
    first_freq = bad[ac_header + 1].split()[0]
    row = bad[ac_header + 2].split()
    row[0] = first_freq
    bad[ac_header + 2] = " ".join(row)
    with pytest.raises(ValueError, match="not strictly increasing"):
        parse_gnucap_stdout_ac(("\n".join(bad) + "\n").encode("utf-8"))
    # Non-increasing tran time: duplicate the first time on the
    # second data row.
    tran_header = next(i for i, ln in enumerate(lines) if ln.startswith("#Time"))
    bad = list(lines)
    first_time = bad[tran_header + 1].split()[0]
    row = bad[tran_header + 2].split()
    row[0] = first_time
    bad[tran_header + 2] = " ".join(row)
    with pytest.raises(ValueError, match="not strictly increasing"):
        parse_gnucap_stdout_tran(("\n".join(bad) + "\n").encode("utf-8"))


# --- Fake-binary execution path (C4, deterministic, no real binary) --------


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake gnucap is a POSIX script and cannot execute on Windows",
)
def test_fake_gnucap_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gnucap_discovery(monkeypatch, tmp_path)
    fake = _install_fake_gnucap(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    assert discover_gnucap() == str(fake)
    assert gnucap_version() == GNUCAP_VERSION
    assert gnucap_available() is True
    adapter = GnucapAdapter()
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
        REAL_NEAREST_FC_REL_ERROR, rel=1e-9
    )
    assert result.extracted_quantities["tran_worst_rel_error"] == pytest.approx(
        REAL_TRAN_WORST_REL_ERROR, rel=1e-9
    )
    for got, want in zip(
        result.extracted_quantities["tran_target_values_v"], REAL_TRAN_VALUES_V
    ):
        assert got == pytest.approx(want, rel=1e-12)
    assert result.extracted_quantities["stdout_sha256"] == REAL_STDOUT_SHA256
    assert result.extracted_quantities["stdout_bytes"] == REAL_STDOUT_BYTES
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert result.readiness_level == 4
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_gnucap_version"] == GNUCAP_VERSION
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.ac_nearest_fc_mag == pytest.approx(REAL_NEAREST_FC_MAG, rel=1e-12)
    assert assessment.ac_nearest_fc_rel_error == pytest.approx(
        REAL_NEAREST_FC_REL_ERROR, rel=1e-9
    )
    assert assessment.tran_worst_rel_error == pytest.approx(
        REAL_TRAN_WORST_REL_ERROR, rel=1e-9
    )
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
    reason="the fake gnucap is a POSIX script and cannot execute on Windows",
)
def test_fake_gnucap_wrong_scale_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gnucap_discovery(monkeypatch, tmp_path)
    fake = _install_fake_gnucap(tmp_path, wrong_scale=True)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = GnucapAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    # The doubled trace is re-serialised as text, so the doubled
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
    reason="the fake gnucap is a POSIX script and cannot execute on Windows",
)
def test_fake_gnucap_wrong_version_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A binary reporting a different version is not the pinned one.

    GnuCAP has no ``--version`` flag, so the adapter reads the
    version from the ``main version:`` banner line; a
    ``pulse_evt 2020.01.01`` answer must make the adapter skip, never
    execute.
    """

    _neutralize_gnucap_discovery(monkeypatch, tmp_path)
    fake = _install_fake_gnucap(tmp_path, wrong_version=True)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    assert discover_gnucap() == str(fake)
    assert gnucap_version() == "pulse_evt 2020.01.01"
    assert gnucap_available() is False
    adapter = GnucapAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SKIPPED_SOLVER_ABSENT"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake gnucap is a POSIX script and cannot execute on Windows",
)
def test_symlinked_launcher_is_not_resolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The symlinked binary must be invoked under its own name.

    The adapter makes the discovered path absolute WITHOUT resolving
    symlinks (the #056 lesson: resolving could rename a launcher
    reached through a symlink and break its ``$0``-relative lookup),
    so a run through a symlink must execute and the run record must
    keep the launcher name, not the symlink target's name.
    """

    _neutralize_gnucap_discovery(monkeypatch, tmp_path)
    fake = _install_fake_gnucap(tmp_path / "src")
    target = tmp_path / "bin" / "gnucap-real"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(fake.read_bytes())
    target.chmod(0o755)
    link = tmp_path / "bin" / "gnucap"
    link.symlink_to(target)
    monkeypatch.setenv("PATH", str(link.parent) + os.pathsep + os.environ["PATH"])
    assert discover_gnucap() == str(link)
    assert gnucap_version() == GNUCAP_VERSION
    assert gnucap_available() is True
    adapter = GnucapAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True
    record = json.loads(
        (tmp_path / "probe-run" / RUN_RECORD_FILE).read_text(encoding="utf-8")
    )
    assert Path(record["gnucap_binary"]).name == "gnucap"


# --- Evidence honesty regressions ------------------------------------------


def test_verify_requires_real_evidence_not_just_flag() -> None:
    """A hand-built executed result is never PHYSICS_VERIFIED.

    The mutable ``all_gates_pass`` flag alone, even with an
    in-tolerance target comparison, must not mint a verified claim:
    verification also requires a finite extracted magnitude and an
    existing non-empty solver output on disk.
    """

    adapter = GnucapAdapter()
    comparison = target_comparison(
        REAL_NEAREST_FC_MAG, REAL_NEAREST_FC_MAG, 1e-4, "|H(f)| at fc"
    )
    assert comparison is not None and comparison["within_tolerance"] is True
    flag_only = SimulationResult(
        status="executed",
        solver="gnucap",
        readiness_level=4,
        reason="hand-built",
        extracted_quantities={"all_gates_pass": True},
        target_comparison=comparison,
    )
    assert adapter.verify(flag_only) is False
    assert adapter.to_evidence(flag_only)["status"] == "SIMULATION_INVALID"
    with_value_but_no_output = SimulationResult(
        status="executed",
        solver="gnucap",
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
    assert (
        adapter.to_evidence(with_value_but_no_output)["status"] == "SIMULATION_INVALID"
    )


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake gnucap is a POSIX script and cannot execute on Windows",
)
def test_execute_rejects_stale_stdout_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A re-run never re-promotes the previous run's output.

    After a successful run, a second launch that exits 0 without
    printing anything must fail: the stale stdout/stderr and run
    record are removed before launching.
    """

    _neutralize_gnucap_discovery(monkeypatch, tmp_path)
    fake = _install_fake_gnucap(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = GnucapAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    first = adapter.execute(prepared)
    assert first.status == "executed"
    assert (tmp_path / "probe-run" / STDOUT_FILE).is_file()
    assert (tmp_path / "probe-run" / STDERR_FILE).is_file()
    assert (tmp_path / "probe-run" / RUN_RECORD_FILE).is_file()
    no_write = _install_fake_gnucap_no_write(tmp_path)
    monkeypatch.setenv("PATH", str(no_write.parent) + os.pathsep + os.environ["PATH"])
    second = adapter.execute(prepared)
    assert second.status == "failed"
    assert "missing or invalid" in second.reason
    assert not (tmp_path / "probe-run" / RUN_RECORD_FILE).is_file()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake gnucap is a POSIX script and cannot execute on Windows",
)
def test_execute_with_relative_output_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative output directory still executes.

    The netlist path recorded by prepare() is relative to the
    caller's working directory; execute() resolves it before
    launching the child with cwd set to the output directory.
    """

    _neutralize_gnucap_discovery(monkeypatch, tmp_path)
    fake = _install_fake_gnucap(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    monkeypatch.chdir(tmp_path)
    adapter = GnucapAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir="probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake gnucap is a POSIX script and cannot execute on Windows",
)
def test_execute_with_bare_executable_name_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bare PATH name is resolved before hashing.

    ``execute(prepared, executable="gnucap")`` used to keep the bare
    name, which made the binary-hash step raise FileNotFoundError.
    """

    _neutralize_gnucap_discovery(monkeypatch, tmp_path)
    fake = _install_fake_gnucap(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = GnucapAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="gnucap")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake gnucap is a POSIX script and cannot execute on Windows",
)
def test_execute_with_install_prefix_directory_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An install-prefix directory is resolved to its binary."""

    _neutralize_gnucap_discovery(monkeypatch, tmp_path)
    fake = _install_fake_gnucap(tmp_path)
    prefix = tmp_path / "prefix"
    target_dir = prefix / "bin"
    target_dir.mkdir(parents=True)
    (target_dir / "gnucap").write_bytes(fake.read_bytes())
    (target_dir / "gnucap").chmod(0o755)
    adapter = GnucapAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable=str(prefix))
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake gnucap is a POSIX script and cannot execute on Windows",
)
def test_verify_unverifies_when_stdout_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleting the stdout output after execution un-verifies the run."""

    _neutralize_gnucap_discovery(monkeypatch, tmp_path)
    fake = _install_fake_gnucap(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = GnucapAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True
    (tmp_path / "probe-run" / STDOUT_FILE).unlink()
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake gnucap is a POSIX script and cannot execute on Windows",
)
def test_execute_with_relative_executable_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative executable path is resolved before launching.

    Discovery and the version probe succeed from the caller's
    directory, but the subprocess runs with cwd set to the output
    directory, so a relative ``bin/gnucap`` must be made absolute
    before probing, launching, and hashing.
    """

    _neutralize_gnucap_discovery(monkeypatch, tmp_path)
    fake = _install_fake_gnucap(tmp_path)
    monkeypatch.chdir(tmp_path)
    adapter = GnucapAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="bin/gnucap")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True
    record = json.loads(
        (tmp_path / "probe-run" / RUN_RECORD_FILE).read_text(encoding="utf-8")
    )
    assert Path(record["gnucap_binary"]) == fake


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake gnucap is a POSIX script and cannot execute on Windows",
)
def test_verify_rejects_tampered_magnitude(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tampered extracted value must not stay PHYSICS_VERIFIED.

    The target comparison is a stale record of the run, so the error
    is recomputed from the extracted magnitude itself: doubling
    the magnitude must un-verify the run even though the recorded
    comparison still claims to be within tolerance.
    """

    _neutralize_gnucap_discovery(monkeypatch, tmp_path)
    fake = _install_fake_gnucap(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = GnucapAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert adapter.verify(result) is True
    result.extracted_quantities["ac_nearest_fc_mag"] *= 2.0
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -----------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = GnucapAdapter().parse(RETAINED_RUN.parent)
    assert assessment.all_gates_pass is True
    assert assessment.gnucap_version == "pulse_evt 2026.12.03"
    assert assessment.ac_point_count == EXPECTED_AC_POINT_COUNT
    assert assessment.tran_point_count == REAL_TRAN_POINT_COUNT
    assert assessment.ac_worst_rel_mag_error == pytest.approx(
        REAL_AC_WORST_REL_MAG_ERROR, rel=1e-9
    )
    assert assessment.ac_worst_phase_error_rad == pytest.approx(
        REAL_AC_WORST_PHASE_ERROR_RAD, rel=1e-9
    )
    assert assessment.ac_nearest_fc_freq_hz == pytest.approx(
        REAL_NEAREST_FC_FREQ_HZ, rel=1e-12
    )
    assert assessment.ac_nearest_fc_mag == pytest.approx(REAL_NEAREST_FC_MAG, rel=1e-12)
    assert assessment.ac_nearest_fc_rel_error == pytest.approx(
        REAL_NEAREST_FC_REL_ERROR, rel=1e-9
    )
    assert assessment.tran_worst_rel_error == pytest.approx(
        REAL_TRAN_WORST_REL_ERROR, rel=1e-9
    )
    assert assessment.stdout_sha256 == REAL_STDOUT_SHA256
    assert assessment.stdout_bytes == REAL_STDOUT_BYTES
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_stdout_matches_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert record["stdout_sha256"] == REAL_STDOUT_SHA256
    assert record["stdout_bytes"] == len(RETAINED_STDOUT.read_bytes())
    assert record["stdout_bytes"] == REAL_STDOUT_BYTES
    assert record["netlist_file"] == NETLIST_FILE
    assert record["stdout_file"] == STDOUT_FILE
    assert record["gnucap_version"] == "pulse_evt 2026.12.03"
    assert record["gnucap_commit"] == GNUCAP_COMMIT
    assert record["gnucap_tarball_sha256"] == GNUCAP_TARBALL_SHA256
    assert record["netlist_sha256"] == REAL_NETLIST_SHA256
    assert (
        record["netlist_sha256"]
        == hashlib.sha256(RETAINED_NETLIST.read_bytes()).hexdigest()
    )
    assert record["input_file_hashes"][NETLIST_FILE] == record["netlist_sha256"]
    assert (
        record["input_file_hashes"][INPUT_FILE]
        == hashlib.sha256(RETAINED_INPUT.read_bytes()).hexdigest()
    )
    assert record["output_file_hashes"][STDOUT_FILE] == REAL_STDOUT_SHA256
    ac_trace = parse_gnucap_stdout_ac(RETAINED_STDOUT.read_bytes())
    ac = analyse_ac(ac_trace)
    assert ac.nearest_fc_mag == record["results"]["ac_nearest_fc_mag"]
    assert ac.worst_rel_mag_error == record["results"]["ac_worst_rel_mag_error"]
    assert ac.worst_phase_error_rad == record["results"]["ac_worst_phase_error_rad"]
    tran_trace = parse_gnucap_stdout_tran(RETAINED_STDOUT.read_bytes())
    tran = analyse_tran(tran_trace)
    assert tran.target_values_v == tuple(record["results"]["tran_target_values_v"])
    assert tran.worst_rel_error == record["results"]["tran_worst_rel_error"]


def test_assess_rejects_tampered_magnitude() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["ac_nearest_fc_mag"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_gnucap_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_rel_error() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["ac_nearest_fc_rel_error"] = 0.0
    record["results"]["ac_nearest_fc_mag"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_gnucap_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["all_gates_pass"] = False
    assessment = assess_gnucap_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_entry() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["ac_mag_within_1e-6"] = False
    assessment = assess_gnucap_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_monotonic_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["ac_mag_monotonic_decreasing"] = False
    assessment = assess_gnucap_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_tran_coverage_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["tran_covers_0_to_50us"] = False
    assessment = assess_gnucap_run(record)
    assert assessment.all_gates_pass is False


def test_parse_rejects_structurally_invalid_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    del record["results"]
    with pytest.raises(ValueError, match="missing or invalid"):
        assess_gnucap_run(record)


# --- Live test (real GnuCAP; runs when the pinned binary is present) --------


def test_live_gnucap_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned GnuCAP.

    GnuCAP is an external tool installed isolated under
    ``$HOME/.cache/textlayout-gnucap``, not in any pyproject extra
    or ``uv.lock``, so this executes only where the pinned binary
    is discoverable. It skips (never fails) on a machine whose
    GnuCAP is absent or a different version -- including every
    CI test job, which installs from the lockfile; the isolated
    install is verified in
    ``docs/progress/evidence/2026-12-04-042420/``.
    """

    if not gnucap_available():
        pytest.skip("pinned GnuCAP pulse_evt 2026.12.03 not discoverable")
    adapter = GnucapAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["ac_nearest_fc_mag"] == pytest.approx(
        REAL_NEAREST_FC_MAG, rel=GATE_AC_MAX_REL_ERROR
    )
    assert (
        result.extracted_quantities["ac_worst_phase_error_rad"]
        <= GATE_AC_MAX_PHASE_ERROR_RAD
    )
    assert (
        result.extracted_quantities["tran_worst_rel_error"] <= GATE_TRAN_MAX_REL_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "live-run")
    assert assessment.all_gates_pass is True
