"""PyCircuit typed solver adapter: absent-tool honesty, RC AC + step execution, reference.

The deterministic tests run without PyCircuit installed: they exercise
the missing-tool path, the predeclared RC truth, the results-JSON
parse and gate logic on the retained real results, and the adapter's
run path behind a fake PyCircuit Python whose version probe reports
the pinned commit on Python 3.12 and which writes the retained real
results JSON (the fake is a POSIX script, so the fake-execution
tests skip on Windows; the probe, parse, gate, and assess tests run
everywhere). The live test runs the adapter against the real pinned
PyCircuit commit on Python 3.12; it runs whenever the pinned install is
discoverable and skips (never fails) when it is absent (PyCircuit is an
external tool installed isolated under
``$HOME/.cache/textlayout-pycircuit-058``, not in any pyproject extra or
``uv.lock`` -- so the live test skips in every CI test job, which
installs from the lockfile; the isolated install is verified in
``docs/progress/evidence/2026-12-04-110125/``).

NOTE: PyCircuit is the Python circuit analysis environment itself, not a
binding to another engine: this adapter covers PyCircuit's own
capability -- building the circuit with PyCircuit's Python API and
running PyCircuit's own AC and transient solvers on it -- on a
series-RC low-pass probe (AC sweep + step response), not a JJ
transient; the JJ RSJ transient is covered by JoSIM (#041), PSCAN2
(#042) and WRspice (#043). PyCircuit has no releases, no tags, and no
``__version__`` attribute; its distribution version is the placeholder
``"0.0"``. The pin is the master commit
478ff7035ccd659ec60f9f97add9a68208c51c50 (2026-10-04), fetched as the
codeload tarball (339,036 bytes, sha256
383d9bf0bfdae5f3283e32665e2021075398afcabadab3bf1ceafee8000fb5aa), and
the version probe verifies the installed source against that pin via
the install's ``direct_url.json``. See ``docs/integrations/pycircuit.md``.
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

from textlayout.solvers.pycircuit_adapter import (
    AC_AMPLITUDE_V,
    AC_POINT_COUNT,
    AC_START_HZ,
    AC_STOP_HZ,
    CAPACITANCE_F,
    COMPONENT_NAME,
    CUTOFF_HZ,
    DRIVER_FILE,
    DRIVER_SOURCE,
    EXPECTED_AC_POINT_COUNT,
    GATE_AC_MAX_REL_ERROR,
    GATE_TRAN_MAX_REL_ERROR,
    INPUT_FILE,
    JAXLIB_VERSION,
    JAX_VERSION,
    MPMATH_VERSION,
    NUMPY_VERSION,
    PANDAS_VERSION,
    POLARS_VERSION,
    POLARS_WAVEFORM_VERSION,
    PYCIRCUIT_CACHE_DIRNAME,
    PYCIRCUIT_COMMIT,
    PYCIRCUIT_COMMIT_DATE,
    PYCIRCUIT_DIST_VERSION,
    PYCIRCUIT_ENV_VAR,
    PYCIRCUIT_LICENSE,
    PYCIRCUIT_TARBALL_BYTES,
    PYCIRCUIT_TARBALL_SHA256,
    PYDOT_VERSION,
    PYTEST_XDIST_VERSION,
    PYTHON_MAJOR,
    PYTHON_MINOR,
    PYTHON_MINORS,
    RC_SECONDS,
    RESISTANCE_OHM,
    RESULTS_FILE,
    RUN_RECORD_FILE,
    SCIPY_VERSION,
    STEP_AMPLITUDE_V,
    SYMPY_VERSION,
    TRAN_METHOD,
    TRAN_STEP_US,
    TRAN_STOP_US,
    TRAN_TARGET_TIMES_US,
    PycircuitAdapter,
    PycircuitInput,
    ac_magnitude_exact,
    ac_phase_exact_rad,
    analyse_ac,
    analyse_traces,
    analyse_tran,
    assess_pycircuit_run,
    default_input,
    discover_pycircuit_python,
    gate_results,
    parse_pycircuit_results,
    pycircuit_available,
    pycircuit_version,
    tran_step_exact,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-04-110125"
RETAINED_RUN = EVIDENCE_DIR / "pycircuit_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "pycircuit_smoke_input.json"
RETAINED_DRIVER = EVIDENCE_DIR / "PycircuitProbe-driver.py"
RETAINED_RESULTS = EVIDENCE_DIR / "pycircuit_probe_results.json"
RETAINED_RESULTS_REPEAT = EVIDENCE_DIR / "pycircuit_probe_results_repeat.json"

# --- Real numbers from the pinned run (canonical run, commit 478ff70 / Python 3.12.3) ---
REAL_RESULTS_SHA256 = "83d884c9d02166c7ca13f25bcc0b436d277775abed5de5dbe95ba9068f9821b4"
REAL_RESULTS_BYTES = 31454
REAL_TRAN_POINT_COUNT = 504
REAL_TRAN_T_START_S = 1e-07
REAL_TRAN_T_END_S = 4.9999999999999996e-05
REAL_INPUT_SHA256 = (
    "6ca7b7d18f07529c9e03b246ffdb068039cbffcf1c1e376405f38de83785c6d8"
)
REAL_DRIVER_SHA256 = (
    "ff156ebd720666b5d810c892574f9de1bfc0e9d550e894225ff957ff95c8fe27"
)
REAL_AC_WORST_REL_MAG_ERROR = 4.1413383601839826e-16
REAL_AC_WORST_REL_MAG_ERROR_FREQ_HZ = 316227.7660168379
REAL_AC_WORST_PHASE_ERROR_RAD = 2.220446049250313e-16
REAL_AC_WORST_PHASE_ERROR_FREQ_HZ = 31622.776601683792
REAL_NEAREST_FC_FREQ_HZ = 15848.93192461114
REAL_NEAREST_FC_MAG = 0.7085869683561584
REAL_NEAREST_FC_EXACT = 0.7085869683561584
REAL_NEAREST_FC_REL_ERROR = 0.0
REAL_TRAN_WORST_REL_ERROR = 2.4673954166321508e-05
REAL_TRAN_VALUES_V = (
    0.6321049619148615,
    0.8646601068335519,
    0.950211650644587,
    0.9816840424981864,
    0.9932619980536099,
)
REAL_TRAN_EXACT_V = (
    0.6321205588285577,
    0.8646647167633872,
    0.950212931632136,
    0.9816843611112658,
    0.9932620530009145,
)


def _neutralize_pycircuit_discovery(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Remove every ambient PyCircuit discovery surface for hermetic tests.

    PyCircuit is discovered from ``TEXTLAYOUT_PYCIRCUIT`` and from the
    repository ``.tools`` tree plus every
    ``$HOME/.cache/textlayout-*`` directory. Both are neutralized
    here: the env var is deleted, ``PATH`` points at an empty
    directory, and ``HOME`` points at an empty directory (so no
    cache root exists); ``TEXTLAYOUT_TOOLS_DIR`` is deleted too.
    The hermetic tests below must not depend on a PyCircuit install
    that happens to be on the machine running the suite.
    """

    monkeypatch.delenv(PYCIRCUIT_ENV_VAR, raising=False)
    monkeypatch.delenv("TEXTLAYOUT_TOOLS_DIR", raising=False)
    empty_home = tmp_path / "home"
    empty_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(empty_home))
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty_bin))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``PycircuitAdapter.prepare``.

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


# --- Fake PyCircuit install (C4, deterministic, no real install) -------------


def _double_results_values(results_bytes: bytes) -> bytes:
    """Double every solver value in a retained PyCircuit results JSON.

    Doubling the values makes the AC magnitudes and the step response
    wrong by ~2x, so the gates fail while the run itself succeeds.
    """

    doc = json.loads(results_bytes)
    doc["ac"]["out_re"] = [value * 2.0 for value in doc["ac"]["out_re"]]
    doc["ac"]["out_im"] = [value * 2.0 for value in doc["ac"]["out_im"]]
    doc["tran"]["out_v"] = [value * 2.0 for value in doc["tran"]["out_v"]]
    return (json.dumps(doc, indent=2) + "\n").encode("utf-8")


def _install_fake_pycircuit(
    tmp_path: Path, *, wrong_scale: bool = False, direct_url: str = "archive"
) -> Path:
    """Write a fake PyCircuit install prefix that reports the pinned commit.

    The prefix lays out like the real isolated install:
    ``venv/bin/python`` (a script that answers the ``-c`` version
    probe with ``3``, ``12``, ``0.0`` and a ``direct_url.json`` line
    proving the pinned commit -- the tarball hash by default, the git
    commit id when ``direct_url="vcs"``, or a wrong hash when
    ``direct_url="wrong"`` -- and, for a driver invocation, writes
    the retained real results JSON -- doubled when ``wrong_scale``
    is set -- to the results path). It is a POSIX script and is only
    executed on non-Windows platforms (see the skip in the
    fake-execution tests).
    """

    prefix = tmp_path / "prefix"
    results_bytes = RETAINED_RESULTS.read_bytes()
    if wrong_scale:
        results_bytes = _double_results_values(results_bytes)
    fake_results = tmp_path / "fake-pycircuit-results.json"
    fake_results.write_bytes(results_bytes)
    if direct_url == "archive":
        direct_url_line = (
            '{"archive_info": {"hash": "sha256='
            + PYCIRCUIT_TARBALL_SHA256
            + '"}}'
        )
    elif direct_url == "vcs":
        direct_url_line = (
            '{"vcs_info": {"vcs": "git", "commit_id": "' + PYCIRCUIT_COMMIT + '"}}'
        )
    else:
        direct_url_line = '{"archive_info": {"hash": "sha256=0000000000000000000000000000000000000000000000000000000000000000"}}'
    script = prefix / "venv" / "bin" / "python"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"RESULTS = Path({str(fake_results)!r})\n"
        f"DIRECT_URL = {direct_url_line!r}\n"
        "args = sys.argv[1:]\n"
        "if args and args[0] == '-c':\n"
        "    print('3')\n"
        "    print('12')\n"
        "    print('0.0')\n"
        "    print(DIRECT_URL)\n"
        "    raise SystemExit(0)\n"
        "if args and args[0].endswith('.py'):\n"
        "    Path(args[2]).write_bytes(RESULTS.read_bytes())\n"
        "    print('PyCircuit 478ff7035ccd on Python 3.12.3: AC 41 points, transient 504 points')\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return prefix


def _install_fake_pycircuit_no_write(tmp_path: Path) -> Path:
    """Write a fake PyCircuit prefix that reports the pin but writes no results.

    Used to prove a re-run never re-promotes the previous run's
    output: it exits 0 on a driver invocation without writing
    anything.
    """

    prefix = tmp_path / "prefix-nowrite"
    script = prefix / "venv" / "bin" / "python"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "args = sys.argv[1:]\n"
        "if args and args[0] == '-c':\n"
        "    print('3')\n"
        "    print('12')\n"
        "    print('0.0')\n"
        "    print('{\"archive_info\": {\"hash\": \"sha256="
        + PYCIRCUIT_TARBALL_SHA256
        + '\"}}'
        "')\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return prefix


# --- Probe spec (C2) -------------------------------------------------------


def test_probe_spec_for_pycircuit_is_a_module_probe() -> None:
    spec = load_probe_specs()[58]
    assert spec.modules == ("pycircuit",)
    assert spec.executables == ()
    assert spec.env_var is None
    assert spec.kind == "python"
    assert spec.note is not None and "058-pycircuit.json" in spec.note


def test_probe_reports_missing_with_empty_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pycircuit_discovery(monkeypatch, tmp_path)
    # The module probe reads the running interpreter's sys.path, so
    # the hermetic check also scrubs it (and any already-imported
    # PyCircuit): a machine whose active environment has PyCircuit
    # installed must still report MISSING here.
    target = next(t for t in load_targets() if t.id == 58)
    spec = load_probe_specs()[58]
    empty_dir = tmp_path / "empty-path"
    empty_dir.mkdir(exist_ok=True)
    monkeypatch.setattr(sys, "path", [str(empty_dir)])
    monkeypatch.delitem(sys.modules, "pycircuit", raising=False)
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert probe.path is None
    assert probe.version is None
    assert probe.detail == (
        "module(s) pycircuit not importable; "
        "not located on PATH, .tools, or $HOME/.cache/textlayout-*"
    )


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pycircuit_discovery(monkeypatch, tmp_path)
    fake_pkg = tmp_path / "fake-site" / "pycircuit"
    fake_pkg.mkdir(parents=True)
    # PyCircuit has no __version__ attribute, so the doctor probe
    # reports version None (advisory only); the adapter's own
    # version probe verifies the source pin via direct_url.json.
    (fake_pkg / "__init__.py").write_text("", encoding="utf-8")
    monkeypatch.syspath_prepend(str(fake_pkg.parent))
    target = next(t for t in load_targets() if t.id == 58)
    probe = probe_target(target, load_probe_specs()[58], import_modules=True)
    assert probe.status == FOUND
    assert probe.version is None
    assert Path(probe.path).name == "__init__.py"
    assert probe.detail == "module pycircuit imported"


# --- Adapter shape and absent-tool honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = PycircuitAdapter()
    assert adapter.name == "pycircuit"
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


def test_adapter_never_imports_pycircuit() -> None:
    """The adapter module must not import PyCircuit at module level.

    Only the generated driver imports PyCircuit, in the isolated
    interpreter; the core stays importable with PyCircuit absent.
    """

    source = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "textlayout"
        / "solvers"
        / "pycircuit_adapter.py"
    )
    # The repo checkout may not exist under this path in a harness
    # run; fall back to this file's own adapter import location.
    if not source.is_file():
        import textlayout.solvers.pycircuit_adapter as module

        source = Path(module.__file__)
    text = source.read_text(encoding="utf-8")
    assert "\nimport pycircuit" not in text
    assert "\nfrom pycircuit" not in text
    # The driver DOES import PyCircuit (that is its job); the adapter
    # itself must only carry the driver as a string constant.
    assert "import pycircuit.circuit.circuit as _circuit  # noqa: E402" in DRIVER_SOURCE


def test_absent_pycircuit_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pycircuit_discovery(monkeypatch, tmp_path)
    assert discover_pycircuit_python() is None
    assert pycircuit_version() is None
    assert pycircuit_available() is False
    adapter = PycircuitAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "pycircuit"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / INPUT_FILE).is_file()
    assert (tmp_path / "probe-run" / DRIVER_FILE).is_file()
    assert (tmp_path / "probe-run" / DRIVER_FILE).read_text(
        encoding="utf-8"
    ) == DRIVER_SOURCE
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_pycircuit_commit"] == PYCIRCUIT_COMMIT
    assert evidence["pycircuit_tarball_sha256"] == PYCIRCUIT_TARBALL_SHA256
    # PyCircuit's source pin is the upstream commit: upstream has no
    # releases, so the commit hash (fetched as the codeload tarball)
    # is the pin.
    assert evidence["source_pin"] == PYCIRCUIT_COMMIT


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pycircuit_discovery(monkeypatch, tmp_path)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = PycircuitAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pycircuit_discovery(monkeypatch, tmp_path)
    orphan = SimulationResult(
        status="prepared", solver="pycircuit", readiness_level=2, reason="no dir"
    )
    result = PycircuitAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact RC truth (C5, no PyCircuit needed) ------------------------------


def test_rc_truth_values() -> None:
    assert RESISTANCE_OHM == 1000.0
    assert CAPACITANCE_F == pytest.approx(10e-9, rel=0)
    assert RC_SECONDS == pytest.approx(10e-6, rel=0)
    assert CUTOFF_HZ == pytest.approx(15915.494309189533, rel=1e-12)
    assert AC_AMPLITUDE_V == 1.0
    assert AC_POINT_COUNT == 41
    assert AC_START_HZ == 100.0
    assert AC_STOP_HZ == 1e6
    assert EXPECTED_AC_POINT_COUNT == 41
    assert STEP_AMPLITUDE_V == 1.0
    assert TRAN_METHOD == "trap"
    assert TRAN_STEP_US == 0.1
    assert TRAN_STOP_US == 50.0
    assert TRAN_TARGET_TIMES_US == (10.0, 20.0, 30.0, 40.0, 50.0)
    assert ac_magnitude_exact(CUTOFF_HZ) == pytest.approx(
        1.0 / math.sqrt(2.0), rel=1e-12
    )
    assert ac_phase_exact_rad(CUTOFF_HZ) == pytest.approx(-math.pi / 4, rel=1e-12)
    assert tran_step_exact(10e-6) == pytest.approx(1.0 - math.exp(-1.0), rel=1e-12)
    assert tran_step_exact(50e-6) == pytest.approx(1.0 - math.exp(-5.0), rel=1e-12)
    assert PYCIRCUIT_COMMIT == "478ff7035ccd659ec60f9f97add9a68208c51c50"
    assert PYCIRCUIT_COMMIT_DATE == "2026-10-04"
    assert PYCIRCUIT_TARBALL_SHA256 == (
        "383d9bf0bfdae5f3283e32665e2021075398afcabadab3bf1ceafee8000fb5aa"
    )
    assert PYCIRCUIT_TARBALL_BYTES == 339036
    assert PYCIRCUIT_DIST_VERSION == "0.0"
    assert PYCIRCUIT_LICENSE == "BSD-3-Clause"
    assert PYTHON_MAJOR == 3
    assert PYTHON_MINOR == 12
    assert PYTHON_MINORS == (11, 12)
    assert NUMPY_VERSION == "2.5.5"
    assert SCIPY_VERSION == "1.18.1"
    assert SYMPY_VERSION == "1.14.0"
    assert JAX_VERSION == "0.12.1"
    assert JAXLIB_VERSION == "0.12.1"
    assert PYDOT_VERSION == "4.0.1"
    assert POLARS_WAVEFORM_VERSION == "0.1.0"
    assert PYTEST_XDIST_VERSION == "3.8.0"
    assert PANDAS_VERSION == "3.1.2"
    assert POLARS_VERSION == "2.2.0"
    assert MPMATH_VERSION == "1.3.0"
    assert PYCIRCUIT_CACHE_DIRNAME == "textlayout-pycircuit-058"
    assert COMPONENT_NAME == "PycircuitProbe"


def test_default_input_matches_retained_input() -> None:
    inputs = default_input()
    assert isinstance(inputs, PycircuitInput)
    retained = json.loads(RETAINED_INPUT.read_text(encoding="utf-8"))
    assert inputs.model_dump() == PycircuitInput.model_validate(retained).model_dump()
    assert hashlib.sha256(RETAINED_INPUT.read_bytes()).hexdigest() == REAL_INPUT_SHA256
    assert hashlib.sha256(RETAINED_DRIVER.read_bytes()).hexdigest() == REAL_DRIVER_SHA256
    assert RETAINED_DRIVER.read_text(encoding="utf-8") == DRIVER_SOURCE
    assert inputs.resistance_ohm == RESISTANCE_OHM
    assert inputs.capacitance_f == CAPACITANCE_F
    assert inputs.ac_start_hz == AC_START_HZ
    assert inputs.ac_stop_hz == AC_STOP_HZ
    assert inputs.tran_method == TRAN_METHOD
    assert inputs.tran_step_us == TRAN_STEP_US
    assert inputs.tran_stop_us == TRAN_STOP_US


def test_parse_retained_results_match_truth() -> None:
    ac_trace, tran_trace = parse_pycircuit_results(RETAINED_RESULTS.read_bytes())
    assert ac_trace.sample_count == EXPECTED_AC_POINT_COUNT
    assert ac_trace.freqs_hz[0] == pytest.approx(100.0, rel=1e-9)
    assert ac_trace.freqs_hz[-1] == pytest.approx(1e6, rel=1e-9)
    ac = analyse_ac(ac_trace)
    assert ac.sample_count == EXPECTED_AC_POINT_COUNT
    assert ac.worst_rel_mag_error == pytest.approx(
        REAL_AC_WORST_REL_MAG_ERROR, rel=1e-9
    )
    assert ac.worst_rel_mag_error_freq_hz == pytest.approx(
        REAL_AC_WORST_REL_MAG_ERROR_FREQ_HZ, rel=1e-9
    )
    assert ac.worst_phase_error_rad == pytest.approx(
        REAL_AC_WORST_PHASE_ERROR_RAD, rel=1e-9
    )
    assert ac.worst_phase_error_freq_hz == pytest.approx(
        REAL_AC_WORST_PHASE_ERROR_FREQ_HZ, rel=1e-9
    )
    assert ac.nearest_fc_freq_hz == pytest.approx(REAL_NEAREST_FC_FREQ_HZ, rel=1e-12)
    assert ac.nearest_fc_mag == pytest.approx(REAL_NEAREST_FC_MAG, rel=1e-12)
    assert ac.nearest_fc_exact == pytest.approx(REAL_NEAREST_FC_EXACT, rel=1e-12)
    assert ac.nearest_fc_rel_error == pytest.approx(
        REAL_NEAREST_FC_REL_ERROR, abs=1e-15
    )
    assert ac.mag_monotonic_decreasing is True
    assert tran_trace.sample_count == REAL_TRAN_POINT_COUNT
    assert tran_trace.times_s[0] == pytest.approx(REAL_TRAN_T_START_S, rel=1e-9)
    assert tran_trace.times_s[-1] == pytest.approx(REAL_TRAN_T_END_S, rel=1e-9)
    tran = analyse_tran(tran_trace)
    assert tran.sample_count == REAL_TRAN_POINT_COUNT
    assert tran.t_start_s == pytest.approx(REAL_TRAN_T_START_S, rel=1e-9)
    assert tran.t_end_s == pytest.approx(REAL_TRAN_T_END_S, rel=1e-9)
    assert tran.worst_rel_error == pytest.approx(REAL_TRAN_WORST_REL_ERROR, rel=1e-9)
    for got, want in zip(tran.target_values_v, REAL_TRAN_VALUES_V):
        assert got == pytest.approx(want, rel=1e-12)
    for got, want in zip(tran.target_exact_v, REAL_TRAN_EXACT_V):
        assert got == pytest.approx(want, rel=1e-12)
    analysis = analyse_traces(ac_trace, tran_trace)
    gates = gate_results(analysis)
    assert len(gates) == 7
    assert all(gates.values())


def test_parse_pycircuit_results_rejects_bad_input() -> None:
    good = json.loads(RETAINED_RESULTS.read_text(encoding="utf-8"))

    def _dump(doc: dict) -> bytes:
        return (json.dumps(doc) + "\n").encode("utf-8")

    with pytest.raises(ValueError, match="not valid JSON"):
        parse_pycircuit_results(b"{not json")
    with pytest.raises(ValueError, match="not a JSON object"):
        parse_pycircuit_results(b"[1, 2]")
    bad_schema = dict(good)
    bad_schema["schema"] = "textlayout.something-else.v1"
    with pytest.raises(ValueError, match="missing or invalid"):
        parse_pycircuit_results(_dump(bad_schema))
    bad_commit = dict(good)
    bad_commit["pycircuit_commit"] = "0" * 40
    with pytest.raises(ValueError, match="missing or invalid"):
        parse_pycircuit_results(_dump(bad_commit))
    bad_version = dict(good)
    bad_version["pycircuit_version"] = "0.1"
    with pytest.raises(ValueError, match="missing or invalid"):
        parse_pycircuit_results(_dump(bad_version))
    bad_python = dict(good)
    bad_python["python_version"] = "3.13.0"
    with pytest.raises(ValueError, match="missing or invalid"):
        parse_pycircuit_results(_dump(bad_python))
    bad_lengths = json.loads(RETAINED_RESULTS.read_text(encoding="utf-8"))
    bad_lengths["ac"]["out_re"] = bad_lengths["ac"]["out_re"][:-1]
    with pytest.raises(ValueError, match="mismatched lengths"):
        parse_pycircuit_results(_dump(bad_lengths))
    bad_finite = json.loads(RETAINED_RESULTS.read_text(encoding="utf-8"))
    bad_finite["tran"]["out_v"][0] = float("inf")
    with pytest.raises(ValueError, match="finite number"):
        # json.dumps renders inf as Infinity, which json.loads accepts
        # back as inf, so the validator sees the non-finite value.
        parse_pycircuit_results(_dump(bad_finite))
    bad_order = json.loads(RETAINED_RESULTS.read_text(encoding="utf-8"))
    bad_order["ac"]["frequency_hz"][1] = bad_order["ac"]["frequency_hz"][0]
    with pytest.raises(ValueError, match="not strictly increasing"):
        parse_pycircuit_results(_dump(bad_order))


# --- Fake-install execution path (C4, deterministic, no real install) ------


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake PyCircuit python is a POSIX script and cannot execute on Windows",
)
def test_discover_accepts_install_prefix_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pycircuit_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_pycircuit(tmp_path)
    monkeypatch.setenv(PYCIRCUIT_ENV_VAR, str(prefix))
    python = discover_pycircuit_python()
    assert python == str(prefix / "venv" / "bin" / "python")
    assert pycircuit_version() == PYCIRCUIT_DIST_VERSION
    assert pycircuit_available() is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake PyCircuit python is a POSIX script and cannot execute on Windows",
)
def test_discover_accepts_git_direct_url_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pycircuit_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_pycircuit(tmp_path, direct_url="vcs")
    monkeypatch.setenv(PYCIRCUIT_ENV_VAR, str(prefix))
    assert pycircuit_version() == PYCIRCUIT_DIST_VERSION
    assert pycircuit_available() is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake PyCircuit python is a POSIX script and cannot execute on Windows",
)
def test_discover_rejects_wrong_direct_url_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pycircuit_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_pycircuit(tmp_path, direct_url="wrong")
    monkeypatch.setenv(PYCIRCUIT_ENV_VAR, str(prefix))
    assert discover_pycircuit_python() == str(prefix / "venv" / "bin" / "python")
    assert pycircuit_version() is None
    assert pycircuit_available() is False
    adapter = PycircuitAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SKIPPED_SOLVER_ABSENT"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake PyCircuit python is a POSIX script and cannot execute on Windows",
)
def test_fake_pycircuit_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pycircuit_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_pycircuit(tmp_path)
    monkeypatch.setenv(PYCIRCUIT_ENV_VAR, str(prefix))
    assert discover_pycircuit_python() == str(prefix / "venv" / "bin" / "python")
    assert pycircuit_version() == PYCIRCUIT_DIST_VERSION
    assert pycircuit_available() is True
    adapter = PycircuitAdapter()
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
    for got, want in zip(
        result.extracted_quantities["tran_target_values_v"], REAL_TRAN_VALUES_V
    ):
        assert got == pytest.approx(want, rel=1e-12)
    assert result.extracted_quantities["results_sha256"] == REAL_RESULTS_SHA256
    assert result.extracted_quantities["results_bytes"] == REAL_RESULTS_BYTES
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert result.readiness_level == 4
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_pycircuit_commit"] == PYCIRCUIT_COMMIT
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.ac_nearest_fc_mag == pytest.approx(REAL_NEAREST_FC_MAG, rel=1e-12)
    assert assessment.ac_nearest_fc_rel_error == pytest.approx(
        REAL_NEAREST_FC_REL_ERROR, abs=1e-15
    )
    assert assessment.tran_worst_rel_error == pytest.approx(
        REAL_TRAN_WORST_REL_ERROR, rel=1e-9
    )
    assert assessment.ac_point_count == EXPECTED_AC_POINT_COUNT
    assert assessment.tran_point_count == REAL_TRAN_POINT_COUNT
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    assert assessment.results_sha256 == REAL_RESULTS_SHA256
    assert assessment.results_bytes == REAL_RESULTS_BYTES
    # A second run in the same process works: the adapter builds fresh
    # objects per run.
    prepared2 = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run-2")
    result2 = adapter.execute(prepared2)
    assert result2.status == "executed"
    assert result2.extracted_quantities["all_gates_pass"] is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake PyCircuit python is a POSIX script and cannot execute on Windows",
)
def test_fake_pycircuit_wrong_scale_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pycircuit_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_pycircuit(tmp_path, wrong_scale=True)
    monkeypatch.setenv(PYCIRCUIT_ENV_VAR, str(prefix))
    adapter = PycircuitAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    # The doubled results are re-serialised as JSON, so the doubled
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


# --- Evidence honesty regressions ------------------------------------------


def test_verify_requires_real_evidence_not_just_flag() -> None:
    """A hand-built executed result is never PHYSICS_VERIFIED.

    The mutable ``all_gates_pass`` flag alone, even with an
    in-tolerance target comparison, must not mint a verified claim:
    verification also requires a finite extracted magnitude and an
    existing non-empty solver output on disk.
    """

    adapter = PycircuitAdapter()
    comparison = target_comparison(
        REAL_NEAREST_FC_MAG, REAL_NEAREST_FC_MAG, 1e-4, "|H(f)| at fc"
    )
    assert comparison is not None and comparison["within_tolerance"] is True
    flag_only = SimulationResult(
        status="executed",
        solver="pycircuit",
        readiness_level=4,
        reason="hand-built",
        extracted_quantities={"all_gates_pass": True},
        target_comparison=comparison,
    )
    assert adapter.verify(flag_only) is False
    assert adapter.to_evidence(flag_only)["status"] == "SIMULATION_INVALID"
    with_value_but_no_output = SimulationResult(
        status="executed",
        solver="pycircuit",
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
    reason="the fake PyCircuit python is a POSIX script and cannot execute on Windows",
)
def test_execute_rejects_stale_results_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A re-run never re-promotes the previous run's results.

    After a successful run, a second launch that exits 0 without
    writing results must fail: the stale results JSON and run record
    are removed before launching.
    """

    _neutralize_pycircuit_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_pycircuit(tmp_path)
    monkeypatch.setenv(PYCIRCUIT_ENV_VAR, str(prefix))
    adapter = PycircuitAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    first = adapter.execute(prepared)
    assert first.status == "executed"
    assert (tmp_path / "probe-run" / RESULTS_FILE).is_file()
    assert (tmp_path / "probe-run" / RUN_RECORD_FILE).is_file()
    no_write = _install_fake_pycircuit_no_write(tmp_path)
    monkeypatch.setenv(PYCIRCUIT_ENV_VAR, str(no_write))
    second = adapter.execute(prepared)
    assert second.status == "failed"
    assert "missing or invalid" in second.reason
    assert not (tmp_path / "probe-run" / RUN_RECORD_FILE).is_file()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake PyCircuit python is a POSIX script and cannot execute on Windows",
)
def test_execute_with_relative_output_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative output directory still executes.

    The input path recorded by prepare() is relative to the
    caller's working directory; execute() resolves it before
    launching the child with cwd set to the output directory.
    """

    _neutralize_pycircuit_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_pycircuit(tmp_path)
    monkeypatch.setenv(PYCIRCUIT_ENV_VAR, str(prefix))
    monkeypatch.chdir(tmp_path)
    adapter = PycircuitAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir="probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake PyCircuit python is a POSIX script and cannot execute on Windows",
)
def test_execute_with_bare_executable_name_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bare PATH name is resolved before hashing.

    ``execute(prepared, executable="python")`` used to keep the bare
    name, which made the binary-hash step raise FileNotFoundError.
    """

    _neutralize_pycircuit_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_pycircuit(tmp_path)
    fake_python = prefix / "venv" / "bin" / "python"
    monkeypatch.setenv("PATH", str(fake_python.parent) + os.pathsep + os.environ["PATH"])
    adapter = PycircuitAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="python")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake PyCircuit python is a POSIX script and cannot execute on Windows",
)
def test_execute_with_install_prefix_directory_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An install-prefix directory is resolved to its venv python."""

    _neutralize_pycircuit_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_pycircuit(tmp_path)
    adapter = PycircuitAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable=str(prefix))
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake PyCircuit python is a POSIX script and cannot execute on Windows",
)
def test_verify_unverifies_when_results_output_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleting the results JSON after execution un-verifies the run."""

    _neutralize_pycircuit_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_pycircuit(tmp_path)
    monkeypatch.setenv(PYCIRCUIT_ENV_VAR, str(prefix))
    adapter = PycircuitAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True
    (tmp_path / "probe-run" / RESULTS_FILE).unlink()
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake PyCircuit python is a POSIX script and cannot execute on Windows",
)
def test_execute_with_relative_executable_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative executable path is resolved before launching.

    Discovery and the version probe succeed from the caller's
    directory, but the subprocess runs with cwd set to the output
    directory, so a relative ``prefix/venv/bin/python`` must be made
    absolute before probing, launching, and hashing.
    """

    _neutralize_pycircuit_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_pycircuit(tmp_path)
    monkeypatch.chdir(tmp_path)
    adapter = PycircuitAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="prefix/venv/bin/python")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True
    record = json.loads(
        (tmp_path / "probe-run" / RUN_RECORD_FILE).read_text(encoding="utf-8")
    )
    assert Path(record["pycircuit_python"]).resolve() == (
        prefix / "venv" / "bin" / "python"
    ).resolve()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake PyCircuit python is a POSIX script and cannot execute on Windows",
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

    _neutralize_pycircuit_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_pycircuit(tmp_path)
    monkeypatch.setenv(PYCIRCUIT_ENV_VAR, str(prefix))
    adapter = PycircuitAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert adapter.verify(result) is True
    result.extracted_quantities["ac_nearest_fc_mag"] *= 2.0
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -----------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = PycircuitAdapter().parse(RETAINED_RUN.parent)
    assert assessment.all_gates_pass is True
    assert assessment.pycircuit_commit == PYCIRCUIT_COMMIT
    assert assessment.pycircuit_version == "0.0"
    assert assessment.python_version == "3.12.3"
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
        REAL_NEAREST_FC_REL_ERROR, abs=1e-15
    )
    assert assessment.tran_worst_rel_error == pytest.approx(
        REAL_TRAN_WORST_REL_ERROR, rel=1e-9
    )
    assert assessment.tran_t_start_s == pytest.approx(REAL_TRAN_T_START_S, rel=1e-9)
    assert assessment.tran_t_end_s == pytest.approx(REAL_TRAN_T_END_S, rel=1e-9)
    assert assessment.results_sha256 == REAL_RESULTS_SHA256
    assert assessment.results_bytes == REAL_RESULTS_BYTES
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_results_match_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert record["results_sha256"] == REAL_RESULTS_SHA256
    assert record["results_bytes"] == len(RETAINED_RESULTS.read_bytes())
    assert record["results_bytes"] == REAL_RESULTS_BYTES
    assert record["results_file"] == RESULTS_FILE
    assert record["driver_file"] == DRIVER_FILE
    assert record["input_file"] == INPUT_FILE
    assert record["pycircuit_commit"] == PYCIRCUIT_COMMIT
    assert record["pycircuit_tarball_sha256"] == PYCIRCUIT_TARBALL_SHA256
    assert record["python_version"] == "3.12.3"
    assert record["numpy_version"] == NUMPY_VERSION
    assert record["scipy_version"] == SCIPY_VERSION
    assert (
        record["input_file_hashes"][INPUT_FILE]
        == hashlib.sha256(RETAINED_INPUT.read_bytes()).hexdigest()
    )
    assert record["input_file_hashes"][INPUT_FILE] == REAL_INPUT_SHA256
    assert (
        record["input_file_hashes"][DRIVER_FILE]
        == hashlib.sha256(RETAINED_DRIVER.read_bytes()).hexdigest()
    )
    assert record["input_file_hashes"][DRIVER_FILE] == REAL_DRIVER_SHA256
    assert (
        record["output_file_hashes"][RESULTS_FILE] == REAL_RESULTS_SHA256
    )
    ac_trace, tran_trace = parse_pycircuit_results(RETAINED_RESULTS.read_bytes())
    ac = analyse_ac(ac_trace)
    assert ac.nearest_fc_mag == record["results"]["ac_nearest_fc_mag"]
    assert ac.worst_rel_mag_error == record["results"]["ac_worst_rel_mag_error"]
    assert ac.worst_phase_error_rad == record["results"]["ac_worst_phase_error_rad"]
    tran = analyse_tran(tran_trace)
    assert tran.target_values_v == tuple(record["results"]["tran_target_values_v"])
    assert tran.worst_rel_error == record["results"]["tran_worst_rel_error"]
    # The repeat run reproduces the canonical results byte-for-byte.
    assert RETAINED_RESULTS_REPEAT.read_bytes() == RETAINED_RESULTS.read_bytes()
    repeat_record = json.loads(
        (EVIDENCE_DIR / "pycircuit_run_repeat.json").read_text(encoding="utf-8")
    )
    assert repeat_record["results_sha256"] == REAL_RESULTS_SHA256
    assert repeat_record["all_gates_pass"] is True


def test_assess_rejects_tampered_magnitude() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["ac_nearest_fc_mag"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_pycircuit_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_rel_error() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["ac_nearest_fc_rel_error"] = 0.0
    record["results"]["ac_nearest_fc_mag"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_pycircuit_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["all_gates_pass"] = False
    assessment = assess_pycircuit_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_entry() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["ac_mag_within_1e-6"] = False
    assessment = assess_pycircuit_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_monotonic_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["ac_mag_monotonic_decreasing"] = False
    assessment = assess_pycircuit_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_tran_coverage_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["tran_covers_0_to_50us"] = False
    assessment = assess_pycircuit_run(record)
    assert assessment.all_gates_pass is False


def test_parse_rejects_structurally_invalid_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    del record["results"]
    with pytest.raises(ValueError, match="missing or invalid"):
        assess_pycircuit_run(record)


# --- Live test (real PyCircuit; runs when the pinned install is present) ----


def test_live_pycircuit_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned PyCircuit commit on Python 3.12.

    PyCircuit is an external tool installed isolated under
    ``$HOME/.cache/textlayout-pycircuit-058``, not in any pyproject extra
    or ``uv.lock``, so this executes only where the pinned install
    is discoverable. It skips (never fails) on a machine whose
    PyCircuit is absent or a different commit -- including every
    CI test job, which installs from the lockfile; the isolated
    install is verified in
    ``docs/progress/evidence/2026-12-04-110125/``.
    """

    if not pycircuit_available():
        pytest.skip("pinned pycircuit commit 478ff70 on Python 3.11/3.12 not discoverable")
    adapter = PycircuitAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["ac_nearest_fc_mag"] == pytest.approx(
        REAL_NEAREST_FC_MAG, rel=GATE_AC_MAX_REL_ERROR
    )
    assert (
        result.extracted_quantities["tran_worst_rel_error"] <= GATE_TRAN_MAX_REL_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "live-run")
    assert assessment.all_gates_pass is True
