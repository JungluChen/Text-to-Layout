"""Ahkab typed solver adapter: absent-tool honesty, RC AC + step execution, reference.

The deterministic tests run without Ahkab installed: they exercise
the missing-tool path, the predeclared RC truth, the results-JSON
parse and gate logic on the retained real results, and the adapter's
run path behind a fake Ahkab Python whose version probe reports
the pinned 0.18 on Python 3.11 and which writes the retained real
results JSON (the fake is a POSIX script, so the fake-execution
tests skip on Windows; the probe, parse, gate, and assess tests run
everywhere). The live test runs the adapter against the real pinned
Ahkab 0.18 on Python 3.11; it runs whenever the pinned install is
discoverable and skips (never fails) when it is absent (Ahkab is an
external tool installed isolated under
``$HOME/.cache/textlayout-ahkab``, not in any pyproject extra or
``uv.lock`` -- so the live test skips in every CI test job, which
installs from the lockfile; the isolated install is verified in
``docs/progress/evidence/2026-12-04-102235/``).

NOTE: Ahkab is the pure-Python SPICE-like simulator itself, not a
binding to another engine: this adapter covers Ahkab's own
capability -- building the circuit with Ahkab's Python API and
running Ahkab's own AC and transient solvers on it -- on a
series-RC low-pass probe (AC sweep + step response), not a JJ
transient; the JJ RSJ transient is covered by JoSIM (#041), PSCAN2
(#042) and WRspice (#043). Ahkab 0.18 runs unmodified only on
Python 3.11 with era dependencies (numpy 1.23.5, scipy 1.12.0,
sympy 1.14.0, tabulate 0.10.0); on Python 3.12+ its import fails
(removed stdlib ``imp``, ``np.complex``, ``scipy.signal`` window
functions), so the adapter requires Python 3.11. See
``docs/integrations/ahkab.md``.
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

from textlayout.solvers.ahkab_adapter import (
    AC_AMPLITUDE_V,
    AC_POINT_COUNT,
    AC_START_HZ,
    AC_STOP_HZ,
    AHKAB_CACHE_DIRNAME,
    AHKAB_ENV_VAR,
    AHKAB_LICENSE,
    AHKAB_MASTER_COMMIT,
    AHKAB_SDIST_BYTES,
    AHKAB_SDIST_SHA256,
    AHKAB_TAG_COMMIT,
    AHKAB_VERSION,
    CAPACITANCE_F,
    COMPONENT_NAME,
    CUTOFF_HZ,
    DRIVER_FILE,
    DRIVER_SOURCE,
    EXPECTED_AC_POINT_COUNT,
    GATE_AC_MAX_REL_ERROR,
    GATE_TRAN_MAX_REL_ERROR,
    INPUT_FILE,
    MPMATH_VERSION,
    NUMPY_VERSION,
    PYTHON_MAJOR,
    PYTHON_MINOR,
    PYTHON_STANDALONE_TARBALL_BYTES,
    PYTHON_STANDALONE_TARBALL_SHA256,
    PYTHON_STANDALONE_VERSION,
    RC_SECONDS,
    RESISTANCE_OHM,
    RESULTS_FILE,
    RUN_RECORD_FILE,
    SCIPY_VERSION,
    STEP_AMPLITUDE_V,
    SYMPY_VERSION,
    TABULATE_VERSION,
    TRAN_STEP_US,
    TRAN_STOP_US,
    TRAN_TARGET_TIMES_US,
    AhkabAdapter,
    AhkabInput,
    ac_magnitude_exact,
    ac_phase_exact_rad,
    ahkab_available,
    ahkab_version,
    analyse_ac,
    analyse_traces,
    analyse_tran,
    assess_ahkab_run,
    default_input,
    discover_ahkab_python,
    gate_results,
    parse_ahkab_results,
    tran_step_exact,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-04-102235"
RETAINED_RUN = EVIDENCE_DIR / "ahkab_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "ahkab_smoke_input.json"
RETAINED_DRIVER = EVIDENCE_DIR / "AhkabProbe-driver.py"
RETAINED_RESULTS = EVIDENCE_DIR / "ahkab_probe_results.json"
RETAINED_RESULTS_REPEAT = EVIDENCE_DIR / "ahkab_probe_results_repeat.json"

# --- Real numbers from the pinned run (canonical run, 0.18 / Python 3.11) ---
REAL_RESULTS_SHA256 = "8ae803fd1401a36495e33b0b1ef18be51ba595c68edd1896b5f8e3407a8ccd90"
REAL_RESULTS_BYTES = 31727
REAL_TRAN_POINT_COUNT = 509
REAL_TRAN_T_START_S = 5.000500050005e-09
REAL_TRAN_T_END_S = 5.004271898405282e-05
REAL_INPUT_SHA256 = (
    "51819fbadaf5c4b99a8f5f41de79cde607ec9d515b4e43763f6b74a4b4a718f6"
)
REAL_DRIVER_SHA256 = (
    "8947eef5d965fd1fb9cfcc0f68a0a0bfcff502724946d5345549ebbd08d898cd"
)
REAL_AC_WORST_REL_MAG_ERROR = 9.99964753607001e-10
REAL_AC_WORST_REL_MAG_ERROR_FREQ_HZ = 100.0
REAL_AC_WORST_PHASE_ERROR_RAD = 4.4999615145258076e-10
REAL_AC_WORST_PHASE_ERROR_FREQ_HZ = 15848.931924611159
REAL_NEAREST_FC_FREQ_HZ = 15848.931924611159
REAL_NEAREST_FC_MAG = 0.7085869679650988
REAL_NEAREST_FC_EXACT = 0.708586968356158
REAL_NEAREST_FC_REL_ERROR = 5.518859399029739e-10
REAL_TRAN_WORST_REL_ERROR = 2.400350007048547e-06
REAL_TRAN_VALUES_V = (
    0.6321190415179698,
    0.8646652858765869,
    0.9502135553048476,
    0.9816847425620538,
    0.9932622488517484,
)
REAL_TRAN_EXACT_V = (
    0.6321205588285577,
    0.8646647167633872,
    0.950212931632136,
    0.9816843611112658,
    0.9932620530009145,
)


def _neutralize_ahkab_discovery(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Remove every ambient Ahkab discovery surface for hermetic tests.

    Ahkab is discovered from ``TEXTLAYOUT_AHKAB`` and from the
    repository ``.tools`` tree plus every
    ``$HOME/.cache/textlayout-*`` directory. Both are neutralized
    here: the env var is deleted, ``PATH`` points at an empty
    directory, and ``HOME`` points at an empty directory (so no
    cache root exists); ``TEXTLAYOUT_TOOLS_DIR`` is deleted too.
    The hermetic tests below must not depend on an Ahkab install
    that happens to be on the machine running the suite.
    """

    monkeypatch.delenv(AHKAB_ENV_VAR, raising=False)
    monkeypatch.delenv("TEXTLAYOUT_TOOLS_DIR", raising=False)
    empty_home = tmp_path / "home"
    empty_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(empty_home))
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty_bin))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``AhkabAdapter.prepare``.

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


# --- Fake Ahkab install (C4, deterministic, no real install) -----------------


def _double_results_values(results_bytes: bytes) -> bytes:
    """Double every solver value in a retained Ahkab results JSON.

    Doubling the values makes the AC magnitudes and the step response
    wrong by ~2x, so the gates fail while the run itself succeeds.
    """

    doc = json.loads(results_bytes)
    doc["ac"]["out_re"] = [value * 2.0 for value in doc["ac"]["out_re"]]
    doc["ac"]["out_im"] = [value * 2.0 for value in doc["ac"]["out_im"]]
    doc["tran"]["out_v"] = [value * 2.0 for value in doc["tran"]["out_v"]]
    return (json.dumps(doc, indent=2) + "\n").encode("utf-8")


def _install_fake_ahkab(tmp_path: Path, *, wrong_scale: bool = False) -> Path:
    """Write a fake Ahkab install prefix that reports the pinned 0.18.

    The prefix lays out like the real isolated install:
    ``venv/bin/python`` (a script that answers the ``-c`` version
    probe with ``3``, ``11``, ``0.18`` and, for a driver invocation,
    writes the retained real results JSON -- doubled when
    ``wrong_scale`` is set -- to the results path). It is a POSIX
    script and is only executed on non-Windows platforms (see the
    skip in the fake-execution tests).
    """

    prefix = tmp_path / "prefix"
    results_bytes = RETAINED_RESULTS.read_bytes()
    if wrong_scale:
        results_bytes = _double_results_values(results_bytes)
    fake_results = tmp_path / "fake-ahkab-results.json"
    fake_results.write_bytes(results_bytes)
    script = prefix / "venv" / "bin" / "python"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"RESULTS = Path({str(fake_results)!r})\n"
        "args = sys.argv[1:]\n"
        "if args and args[0] == '-c':\n"
        "    print('3')\n"
        "    print('11')\n"
        "    print('0.18')\n"
        "    raise SystemExit(0)\n"
        "if args and args[0].endswith('.py'):\n"
        "    Path(args[2]).write_bytes(RESULTS.read_bytes())\n"
        "    print('Ahkab 0.18 on Python 3.11.11: AC 41 points, transient 509 points')\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return prefix


def _install_fake_ahkab_no_write(tmp_path: Path) -> Path:
    """Write a fake Ahkab prefix that reports 0.18 but writes no results.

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
        "    print('11')\n"
        "    print('0.18')\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return prefix


# --- Probe spec (C2) -------------------------------------------------------


def test_probe_spec_for_ahkab_is_a_module_probe() -> None:
    spec = load_probe_specs()[57]
    assert spec.modules == ("ahkab",)
    assert spec.executables == ()
    assert spec.env_var is None
    assert spec.kind == "python"
    assert spec.note is not None and "057-ahkab.json" in spec.note


def test_probe_reports_missing_with_empty_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_ahkab_discovery(monkeypatch, tmp_path)
    # The module probe reads the running interpreter's sys.path, so
    # the hermetic check also scrubs it (and any already-imported
    # Ahkab): a machine whose active environment has Ahkab
    # installed must still report MISSING here.
    target = next(t for t in load_targets() if t.id == 57)
    spec = load_probe_specs()[57]
    empty_dir = tmp_path / "empty-path"
    empty_dir.mkdir(exist_ok=True)
    monkeypatch.setattr(sys, "path", [str(empty_dir)])
    monkeypatch.delitem(sys.modules, "ahkab", raising=False)
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert probe.path is None
    assert probe.version is None
    assert probe.detail == (
        "module(s) ahkab not importable; "
        "not located on PATH, .tools, or $HOME/.cache/textlayout-*"
    )


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_ahkab_discovery(monkeypatch, tmp_path)
    fake_pkg = tmp_path / "fake-site" / "ahkab"
    fake_pkg.mkdir(parents=True)
    (fake_pkg / "__init__.py").write_text('__version__ = "0.18"\n', encoding="utf-8")
    monkeypatch.syspath_prepend(str(fake_pkg.parent))
    target = next(t for t in load_targets() if t.id == 57)
    probe = probe_target(target, load_probe_specs()[57], import_modules=True)
    assert probe.status == FOUND
    assert probe.version == "0.18"
    assert Path(probe.path).name == "__init__.py"
    assert probe.detail == "module ahkab imported"


# --- Adapter shape and absent-tool honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = AhkabAdapter()
    assert adapter.name == "ahkab"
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


def test_adapter_never_imports_ahkab() -> None:
    """The adapter module must not import Ahkab at module level.

    Only the generated driver imports Ahkab, in the isolated
    interpreter; the core stays importable with Ahkab absent.
    """

    source = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "textlayout"
        / "solvers"
        / "ahkab_adapter.py"
    )
    # The repo checkout may not exist under this path in a harness
    # run; fall back to this file's own adapter import location.
    if not source.is_file():
        import textlayout.solvers.ahkab_adapter as module

        source = Path(module.__file__)
    text = source.read_text(encoding="utf-8")
    assert "\nimport ahkab" not in text
    assert "\nfrom ahkab" not in text
    # The driver DOES import Ahkab (that is its job); the adapter
    # itself must only carry the driver as a string constant.
    assert "import ahkab  # noqa: E402" in DRIVER_SOURCE


def test_absent_ahkab_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_ahkab_discovery(monkeypatch, tmp_path)
    assert discover_ahkab_python() is None
    assert ahkab_version() is None
    assert ahkab_available() is False
    adapter = AhkabAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "ahkab"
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
    assert evidence["required_ahkab_version"] == AHKAB_VERSION
    assert evidence["ahkab_sdist_sha256"] == AHKAB_SDIST_SHA256
    # Ahkab's source pin is the PyPI sdist sha256: upstream
    # releases are distributed as sdists, so the registry
    # integrity hash is the pin.
    assert evidence["source_pin"] == AHKAB_SDIST_SHA256


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_ahkab_discovery(monkeypatch, tmp_path)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = AhkabAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_ahkab_discovery(monkeypatch, tmp_path)
    orphan = SimulationResult(
        status="prepared", solver="ahkab", readiness_level=2, reason="no dir"
    )
    result = AhkabAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact RC truth (C5, no Ahkab needed) --------------------------------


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
    assert TRAN_STEP_US == 0.1
    assert TRAN_STOP_US == 50.0
    assert TRAN_TARGET_TIMES_US == (10.0, 20.0, 30.0, 40.0, 50.0)
    assert ac_magnitude_exact(CUTOFF_HZ) == pytest.approx(
        1.0 / math.sqrt(2.0), rel=1e-12
    )
    assert ac_phase_exact_rad(CUTOFF_HZ) == pytest.approx(-math.pi / 4, rel=1e-12)
    assert tran_step_exact(10e-6) == pytest.approx(1.0 - math.exp(-1.0), rel=1e-12)
    assert tran_step_exact(50e-6) == pytest.approx(1.0 - math.exp(-5.0), rel=1e-12)
    assert AHKAB_VERSION == "0.18"
    assert AHKAB_SDIST_SHA256 == (
        "69625db9c5c8c4e20f16e6c0afe15b34cfce85c80a41049feda30891dcdbffe5"
    )
    assert AHKAB_SDIST_BYTES == 163005
    assert AHKAB_TAG_COMMIT == "e6314347519d97b06fd68d1fbdb9c3348009a4c2"
    assert AHKAB_MASTER_COMMIT == "1e8939194b689909b8184ce7eba478b485ff9e3a"
    assert AHKAB_LICENSE == "GPL-2.0"
    assert PYTHON_MAJOR == 3
    assert PYTHON_MINOR == 11
    assert PYTHON_STANDALONE_VERSION == "3.11.11"
    assert PYTHON_STANDALONE_TARBALL_SHA256 == (
        "579aa5409eb2d10df075baa9b4d53fef52a6e3f8b991907a54a25525f1f1151c"
    )
    assert PYTHON_STANDALONE_TARBALL_BYTES == 29967957
    assert NUMPY_VERSION == "1.23.5"
    assert SCIPY_VERSION == "1.12.0"
    assert SYMPY_VERSION == "1.14.0"
    assert TABULATE_VERSION == "0.10.0"
    assert MPMATH_VERSION == "1.3.0"
    assert AHKAB_CACHE_DIRNAME == "textlayout-ahkab"
    assert COMPONENT_NAME == "AhkabProbe"


def test_default_input_matches_retained_input() -> None:
    inputs = default_input()
    assert isinstance(inputs, AhkabInput)
    retained = json.loads(RETAINED_INPUT.read_text(encoding="utf-8"))
    assert inputs.model_dump() == AhkabInput.model_validate(retained).model_dump()
    assert hashlib.sha256(RETAINED_INPUT.read_bytes()).hexdigest() == REAL_INPUT_SHA256
    assert hashlib.sha256(RETAINED_DRIVER.read_bytes()).hexdigest() == REAL_DRIVER_SHA256
    assert RETAINED_DRIVER.read_text(encoding="utf-8") == DRIVER_SOURCE
    assert inputs.resistance_ohm == RESISTANCE_OHM
    assert inputs.capacitance_f == CAPACITANCE_F
    assert inputs.ac_start_hz == AC_START_HZ
    assert inputs.ac_stop_hz == AC_STOP_HZ
    assert inputs.tran_step_us == TRAN_STEP_US
    assert inputs.tran_stop_us == TRAN_STOP_US


def test_parse_retained_results_match_truth() -> None:
    ac_trace, tran_trace = parse_ahkab_results(RETAINED_RESULTS.read_bytes())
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


def test_parse_ahkab_results_rejects_bad_input() -> None:
    good = json.loads(RETAINED_RESULTS.read_text(encoding="utf-8"))

    def _dump(doc: dict) -> bytes:
        return (json.dumps(doc) + "\n").encode("utf-8")

    with pytest.raises(ValueError, match="not valid JSON"):
        parse_ahkab_results(b"{not json")
    with pytest.raises(ValueError, match="not a JSON object"):
        parse_ahkab_results(b"[1, 2]")
    bad_schema = dict(good)
    bad_schema["schema"] = "textlayout.something-else.v1"
    with pytest.raises(ValueError, match="missing or invalid"):
        parse_ahkab_results(_dump(bad_schema))
    bad_version = dict(good)
    bad_version["ahkab_version"] = "0.17"
    with pytest.raises(ValueError, match="missing or invalid"):
        parse_ahkab_results(_dump(bad_version))
    bad_python = dict(good)
    bad_python["python_version"] = "3.12.0"
    with pytest.raises(ValueError, match="missing or invalid"):
        parse_ahkab_results(_dump(bad_python))
    bad_lengths = json.loads(RETAINED_RESULTS.read_text(encoding="utf-8"))
    bad_lengths["ac"]["out_re"] = bad_lengths["ac"]["out_re"][:-1]
    with pytest.raises(ValueError, match="mismatched lengths"):
        parse_ahkab_results(_dump(bad_lengths))
    bad_finite = json.loads(RETAINED_RESULTS.read_text(encoding="utf-8"))
    bad_finite["tran"]["out_v"][0] = float("inf")
    with pytest.raises(ValueError, match="finite number"):
        # json.dumps renders inf as Infinity, which json.loads accepts
        # back as inf, so the validator sees the non-finite value.
        parse_ahkab_results(_dump(bad_finite))
    bad_order = json.loads(RETAINED_RESULTS.read_text(encoding="utf-8"))
    bad_order["ac"]["frequency_hz"][1] = bad_order["ac"]["frequency_hz"][0]
    with pytest.raises(ValueError, match="not strictly increasing"):
        parse_ahkab_results(_dump(bad_order))


# --- Fake-install execution path (C4, deterministic, no real install) ------


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake Ahkab python is a POSIX script and cannot execute on Windows",
)
def test_discover_accepts_install_prefix_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_ahkab_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_ahkab(tmp_path)
    monkeypatch.setenv(AHKAB_ENV_VAR, str(prefix))
    python = discover_ahkab_python()
    assert python == str(prefix / "venv" / "bin" / "python")
    assert ahkab_version() == AHKAB_VERSION
    assert ahkab_available() is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake Ahkab python is a POSIX script and cannot execute on Windows",
)
def test_fake_ahkab_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_ahkab_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_ahkab(tmp_path)
    monkeypatch.setenv(AHKAB_ENV_VAR, str(prefix))
    assert discover_ahkab_python() == str(prefix / "venv" / "bin" / "python")
    assert ahkab_version() == AHKAB_VERSION
    assert ahkab_available() is True
    adapter = AhkabAdapter()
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
    assert evidence["required_ahkab_version"] == AHKAB_VERSION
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
    reason="the fake Ahkab python is a POSIX script and cannot execute on Windows",
)
def test_fake_ahkab_wrong_scale_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_ahkab_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_ahkab(tmp_path, wrong_scale=True)
    monkeypatch.setenv(AHKAB_ENV_VAR, str(prefix))
    adapter = AhkabAdapter()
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

    adapter = AhkabAdapter()
    comparison = target_comparison(
        REAL_NEAREST_FC_MAG, REAL_NEAREST_FC_MAG, 1e-4, "|H(f)| at fc"
    )
    assert comparison is not None and comparison["within_tolerance"] is True
    flag_only = SimulationResult(
        status="executed",
        solver="ahkab",
        readiness_level=4,
        reason="hand-built",
        extracted_quantities={"all_gates_pass": True},
        target_comparison=comparison,
    )
    assert adapter.verify(flag_only) is False
    assert adapter.to_evidence(flag_only)["status"] == "SIMULATION_INVALID"
    with_value_but_no_output = SimulationResult(
        status="executed",
        solver="ahkab",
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
    reason="the fake Ahkab python is a POSIX script and cannot execute on Windows",
)
def test_execute_rejects_stale_results_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A re-run never re-promotes the previous run's results.

    After a successful run, a second launch that exits 0 without
    writing results must fail: the stale results JSON and run record
    are removed before launching.
    """

    _neutralize_ahkab_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_ahkab(tmp_path)
    monkeypatch.setenv(AHKAB_ENV_VAR, str(prefix))
    adapter = AhkabAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    first = adapter.execute(prepared)
    assert first.status == "executed"
    assert (tmp_path / "probe-run" / RESULTS_FILE).is_file()
    assert (tmp_path / "probe-run" / RUN_RECORD_FILE).is_file()
    no_write = _install_fake_ahkab_no_write(tmp_path)
    monkeypatch.setenv(AHKAB_ENV_VAR, str(no_write))
    second = adapter.execute(prepared)
    assert second.status == "failed"
    assert "missing or invalid" in second.reason
    assert not (tmp_path / "probe-run" / RUN_RECORD_FILE).is_file()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake Ahkab python is a POSIX script and cannot execute on Windows",
)
def test_execute_with_relative_output_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative output directory still executes.

    The input path recorded by prepare() is relative to the
    caller's working directory; execute() resolves it before
    launching the child with cwd set to the output directory.
    """

    _neutralize_ahkab_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_ahkab(tmp_path)
    monkeypatch.setenv(AHKAB_ENV_VAR, str(prefix))
    monkeypatch.chdir(tmp_path)
    adapter = AhkabAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir="probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake Ahkab python is a POSIX script and cannot execute on Windows",
)
def test_execute_with_bare_executable_name_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bare PATH name is resolved before hashing.

    ``execute(prepared, executable="python")`` used to keep the bare
    name, which made the binary-hash step raise FileNotFoundError.
    """

    _neutralize_ahkab_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_ahkab(tmp_path)
    fake_python = prefix / "venv" / "bin" / "python"
    monkeypatch.setenv("PATH", str(fake_python.parent) + os.pathsep + os.environ["PATH"])
    adapter = AhkabAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="python")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake Ahkab python is a POSIX script and cannot execute on Windows",
)
def test_execute_with_install_prefix_directory_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An install-prefix directory is resolved to its venv python."""

    _neutralize_ahkab_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_ahkab(tmp_path)
    adapter = AhkabAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable=str(prefix))
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake Ahkab python is a POSIX script and cannot execute on Windows",
)
def test_verify_unverifies_when_results_output_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleting the results JSON after execution un-verifies the run."""

    _neutralize_ahkab_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_ahkab(tmp_path)
    monkeypatch.setenv(AHKAB_ENV_VAR, str(prefix))
    adapter = AhkabAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True
    (tmp_path / "probe-run" / RESULTS_FILE).unlink()
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake Ahkab python is a POSIX script and cannot execute on Windows",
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

    _neutralize_ahkab_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_ahkab(tmp_path)
    monkeypatch.chdir(tmp_path)
    adapter = AhkabAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="prefix/venv/bin/python")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True
    record = json.loads(
        (tmp_path / "probe-run" / RUN_RECORD_FILE).read_text(encoding="utf-8")
    )
    assert Path(record["ahkab_python"]).resolve() == (
        prefix / "venv" / "bin" / "python"
    ).resolve()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake Ahkab python is a POSIX script and cannot execute on Windows",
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

    _neutralize_ahkab_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_ahkab(tmp_path)
    monkeypatch.setenv(AHKAB_ENV_VAR, str(prefix))
    adapter = AhkabAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert adapter.verify(result) is True
    result.extracted_quantities["ac_nearest_fc_mag"] *= 2.0
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -----------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = AhkabAdapter().parse(RETAINED_RUN.parent)
    assert assessment.all_gates_pass is True
    assert assessment.ahkab_version == "0.18"
    assert assessment.python_version == "3.11.11"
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
    assert record["ahkab_version"] == "0.18"
    assert record["ahkab_sdist_sha256"] == AHKAB_SDIST_SHA256
    assert record["python_version"] == "3.11.11"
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
    ac_trace, tran_trace = parse_ahkab_results(RETAINED_RESULTS.read_bytes())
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
        (EVIDENCE_DIR / "ahkab_run_repeat.json").read_text(encoding="utf-8")
    )
    assert repeat_record["results_sha256"] == REAL_RESULTS_SHA256
    assert repeat_record["all_gates_pass"] is True


def test_assess_rejects_tampered_magnitude() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["ac_nearest_fc_mag"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_ahkab_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_rel_error() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["ac_nearest_fc_rel_error"] = 0.0
    record["results"]["ac_nearest_fc_mag"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_ahkab_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["all_gates_pass"] = False
    assessment = assess_ahkab_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_entry() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["ac_mag_within_1e-6"] = False
    assessment = assess_ahkab_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_monotonic_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["ac_mag_monotonic_decreasing"] = False
    assessment = assess_ahkab_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_tran_coverage_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["tran_covers_0_to_50us"] = False
    assessment = assess_ahkab_run(record)
    assert assessment.all_gates_pass is False


def test_parse_rejects_structurally_invalid_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    del record["results"]
    with pytest.raises(ValueError, match="missing or invalid"):
        assess_ahkab_run(record)


# --- Live test (real Ahkab; runs when the pinned install is present) --------


def test_live_ahkab_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned Ahkab 0.18 on Python 3.11.

    Ahkab is an external tool installed isolated under
    ``$HOME/.cache/textlayout-ahkab``, not in any pyproject extra
    or ``uv.lock``, so this executes only where the pinned install
    is discoverable. It skips (never fails) on a machine whose
    Ahkab is absent or a different version -- including every
    CI test job, which installs from the lockfile; the isolated
    install is verified in
    ``docs/progress/evidence/2026-12-04-102235/``.
    """

    if not ahkab_available():
        pytest.skip("pinned ahkab 0.18 on Python 3.11 not discoverable")
    adapter = AhkabAdapter()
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
