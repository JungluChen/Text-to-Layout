"""OpenVAF typed solver adapter: absent-tool honesty, two-model DC execution, reference.

The deterministic tests run without OpenVAF installed: they exercise
the missing-tool path, the predeclared Ohm / Shockley truth, the
binary-raw parse and gate logic on the retained real raw files, and
the adapter's run path behind a fake openvaf-r binary (whose sha256
pin is monkeypatched to the fake's hash) plus a fake ngspice 47
binary that writes the retained real raw files (the fakes are POSIX
scripts, so the fake-execution tests skip on Windows; the probe,
parse, gate, and assess tests run everywhere). The live test runs
the adapter against the real pinned OpenVAF-reloaded v24.0.2mob on
its ngspice 47 loader; it runs whenever the pinned install is
discoverable and skips (never fails) when it is absent (OpenVAF is
an external tool installed isolated under
``$HOME/.cache/textlayout-openvaf``, not in any pyproject extra
or ``uv.lock`` -- so the live test skips in every CI test job,
which installs from the lockfile; the isolated install is verified
in ``docs/progress/evidence/2026-12-04-073753/``).

NOTE: OpenVAF is a compiler, not a simulator: it compiles Verilog-A
source into an OSDI shared library, which ngspice loads. This
adapter covers OpenVAF's own capability -- compiling the two
Verilog-A compact models (a 1 kOhm resistor and a Shockley diode)
to OSDI 0.4 shared libraries -- on a DC-sweep probe, not a JJ
transient; the JJ RSJ transient is covered by JoSIM (#041), PSCAN2
(#042) and WRspice (#043). The ngspice engine itself is #051, the
Python programmatic layer over it is #053. See
``docs/integrations/openvaf.md``.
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

import textlayout.solvers.openvaf_adapter as openvaf_adapter_module
from textlayout.solvers.openvaf_adapter import (
    COMPONENT_NAME,
    DIODEVA_FILE,
    DIODEVA_NETLIST,
    DIODEVA_NETLIST_FILE,
    DIODEVA_SOURCE,
    DIODE_DC_START_V,
    DIODE_DC_STEP_V,
    DIODE_DC_STOP_V,
    DIODE_IS_A,
    DIODE_N,
    DIODE_P_K,
    DIODE_P_Q,
    DIODE_TARGET_TIMES_V,
    DIODE_TEMP_K,
    DIODE_VT_SI_V,
    DIODE_VT_V,
    EXPECTED_DIODE_POINT_COUNT,
    EXPECTED_RES_POINT_COUNT,
    GATE_DIODE_MAX_REL_ERROR,
    GATE_RES_MAX_REL_ERROR,
    INPUT_FILE,
    NGSPICE_BINARY_SHA256,
    NGSPICE_CACHE_DIRNAME,
    NGSPICE_ENV_VAR,
    NGSPICE_TARBALL_SHA256,
    NGSPICE_VERSION,
    OPENVAF_BINARY_BYTES,
    OPENVAF_BINARY_NAME,
    OPENVAF_BINARY_SHA256,
    OPENVAF_CACHE_DIRNAME,
    OPENVAF_ENV_VAR,
    OPENVAF_LICENSE,
    OPENVAF_MOB_TIP_COMMIT,
    OPENVAF_SOURCE,
    OPENVAF_TAG_COMMIT,
    OPENVAF_TARBALL_BYTES,
    OPENVAF_TARBALL_SHA256,
    OPENVAF_VERSION,
    OSDI_VERSION_MAJOR,
    OSDI_VERSION_MINOR,
    RESISTANCE_OHM,
    RESVA_FILE,
    RESVA_NETLIST,
    RESVA_NETLIST_FILE,
    RESVA_OSDI_FILE,
    RESVA_SOURCE,
    RES_DC_START_V,
    RES_DC_STEP_V,
    RES_DC_STOP_V,
    RES_TARGET_V,
    RESULTS_FILE,
    RUN_RECORD_FILE,
    OpenVAFAdapter,
    OpenVAFDcTrace,
    OpenVAFInput,
    TARGET_VOLTAGE_TOLERANCE_V,
    analyse_diode,
    analyse_res,
    analyse_traces,
    assess_openvaf_run,
    default_input,
    diode_current_exact,
    discover_ngspice,
    discover_openvaf,
    gate_results,
    ngspice_available,
    ngspice_version,
    openvaf_available,
    openvaf_binary_matches_pin,
    openvaf_runs,
    parse_ngspice_raw_dc,
    parse_openvaf_results,
    rel_err,
    res_current_exact,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-04-073753"
RETAINED_RUN = EVIDENCE_DIR / "openvaf_run.json"
RETAINED_RUN_REPEAT = EVIDENCE_DIR / "openvaf_run_repeat.json"
RETAINED_INPUT = EVIDENCE_DIR / "openvaf_smoke_input.json"
RETAINED_RESULTS = EVIDENCE_DIR / "openvaf_probe_results.json"
RETAINED_RESULTS_REPEAT = EVIDENCE_DIR / "openvaf_probe_results_repeat.json"
RETAINED_RES_RAW = EVIDENCE_DIR / "resva_dc.raw"
RETAINED_DIODE_RAW = EVIDENCE_DIR / "diodeva_dc.raw"
RETAINED_RES_OSDI = EVIDENCE_DIR / "resva.osdi"
RETAINED_DIODE_OSDI = EVIDENCE_DIR / "diodeva.osdi"

# --- Real numbers from the pinned run (canonical run, v24.0.2mob / ngspice 47) ---
REAL_RESULTS_SHA256 = "b31542a1f6d88b992177d2b546fc3ee81c6ec39693942bb388863c21f24e9214"
REAL_RESULTS_BYTES = 2029
REAL_RES_POINT_COUNT = 11
REAL_DIODE_POINT_COUNT = 15
REAL_RES_WORST_REL_ERROR = 1.927470528863119e-16
REAL_RES_WORST_REL_ERROR_VOLTAGE_V = 4.5
REAL_RES_TARGET_CURRENT_A = 0.0025
REAL_RES_TARGET_EXACT_A = 0.0025
REAL_RES_TARGET_REL_ERROR = 0.0
REAL_DIODE_WORST_REL_ERROR = 2.1415834156123917e-15
REAL_DIODE_WORST_REL_ERROR_VOLTAGE_V = 0.7000000000000001
REAL_DIODE_VALUES_A = (
    2.4855573291413817e-06,
    0.00011871580548069877,
    0.0056701337166291665,
)
REAL_DIODE_EXACT_A = (
    2.485557329141381e-06,
    0.00011871580548069885,
    0.005670133716629154,
)
REAL_DIODE_REL_ERRORS = (
    3.4078189922374563e-16,
    6.849565026927545e-16,
    2.1415834156123917e-15,
)
REAL_RES_OSDI_SHA256 = (
    "15e0160eed63a5ae2f06119de8692dc9256a8a7ed69266a50b39c69d6c746442"
)
REAL_RES_OSDI_BYTES = 26200
REAL_DIODE_OSDI_SHA256 = (
    "002c2c59163743c061f2049e99ac80112a68d6c859f6e52fdaab23dff1998995"
)
REAL_DIODE_OSDI_BYTES = 26304
REAL_RES_RAW_SHA256 = (
    "86ca897132680792d3affd7dba98beaf6f7b36ebf41b11630bf6fbd0c8cc26ff"
)
REAL_RES_RAW_BYTES = 567
REAL_DIODE_RAW_SHA256 = (
    "a30eeb4848f7e68949a57bb856122185d6f7d44bed857b752355e8ffae144d84"
)
REAL_DIODE_RAW_BYTES = 675
REAL_INPUT_SHA256 = (
    "b186a407f44abbaed366b11edad7e3c59ff6bba157691945e903ae55d0d0587d"
)
REAL_RES_SOURCE_SHA256 = (
    "985f6c46226de91144b72a039ea4c53d6724d38f256ff9fb8b802b76fa599077"
)
REAL_DIODE_SOURCE_SHA256 = (
    "f8b05997089fea13553fa1daef7f8584785d029b4cf472a94bed5743618a531c"
)
REAL_RES_NETLIST_SHA256 = (
    "151dd661c30e2f9ed99c04ea38fdfac5d4dd3d979c5181353382087eee8742d4"
)
REAL_DIODE_NETLIST_SHA256 = (
    "4051a75eb9456ebd4544adc2bfa687364c5ee7695633e0c5f542faf51c3ee62d"
)
FAKE_NGSPICE_BANNER = (
    "******\n** ngspice-47 : Circuit level simulation program\n"
)


def _neutralize_openvaf_discovery(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Remove every ambient OpenVAF/ngspice discovery surface for hermetic tests.

    OpenVAF is discovered from ``TEXTLAYOUT_OPENVAF``, from
    ``openvaf-r`` on ``PATH``, and from the repository ``.tools`` tree
    plus every ``$HOME/.cache/textlayout-*`` directory; ngspice the
    same way via ``TEXTLAYOUT_NGSPICE``. All are neutralized here:
    the env vars are deleted, ``PATH`` points at an empty directory,
    and ``HOME`` points at an empty directory (so no cache root
    exists); ``TEXTLAYOUT_TOOLS_DIR`` is deleted too. The hermetic
    tests below must not depend on an install that happens to be on
    the machine running the suite.
    """

    monkeypatch.delenv(OPENVAF_ENV_VAR, raising=False)
    monkeypatch.delenv(NGSPICE_ENV_VAR, raising=False)
    monkeypatch.delenv("TEXTLAYOUT_TOOLS_DIR", raising=False)
    empty_home = tmp_path / "home"
    empty_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(empty_home))
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty_bin))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``OpenVAFAdapter.prepare``.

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


# --- Fake installs (C4, deterministic, no real install) --------------------


def _double_raw_currents(raw_bytes: bytes) -> bytes:
    """Double every source current in a retained ngspice binary raw file.

    Doubling the currents makes the resistor and diode currents wrong
    by ~2x, so the gates fail while the runs themselves succeed.
    """

    marker = b"Binary:\n"
    idx = raw_bytes.find(marker)
    header, body = raw_bytes[: idx + len(marker)], raw_bytes[idx + len(marker):]
    npoints = len(body) // 24
    values = list(struct.unpack(f"<{npoints * 3}d", body[: npoints * 3 * 8]))
    for i in range(npoints):
        values[3 * i + 2] *= 2.0
    return header + struct.pack(f"<{npoints * 3}d", *values)


def _install_fake_openvaf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Write a fake openvaf-r install prefix that reports the pinned release.

    The prefix lays out like the real isolated install:
    ``bin/openvaf-r`` (a script that answers ``--version`` with
    ``OpenVAF-reloaded unknown`` and, for a compile invocation,
    writes the retained real ``.osdi`` bytes). It is a POSIX script
    and is only executed on non-Windows platforms (see the skip in
    the fake-execution tests). The test monkeypatches the module's
    binary-sha256 pin to this fake's hash, because the release
    binary's identity IS its sha256.
    """

    prefix = tmp_path / "openvaf-prefix"
    script = prefix / "bin" / "openvaf-r"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"RES_OSDI = Path({str(RETAINED_RES_OSDI)!r})\n"
        f"DIODE_OSDI = Path({str(RETAINED_DIODE_OSDI)!r})\n"
        "args = sys.argv[1:]\n"
        "if args and args[0] == '--version':\n"
        "    print('OpenVAF-reloaded unknown')\n"
        "    raise SystemExit(0)\n"
        "if len(args) == 3 and args[1] == '-o':\n"
        "    src = Path(args[0]).name\n"
        "    data = RES_OSDI.read_bytes() if 'resva' in src else DIODE_OSDI.read_bytes()\n"
        "    Path(args[2]).write_bytes(data)\n"
        "    print(f'Finished building {src} in 0.12s')\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    fake_sha = hashlib.sha256(script.read_bytes()).hexdigest()
    monkeypatch.setattr(
        openvaf_adapter_module, "OPENVAF_BINARY_SHA256", fake_sha
    )
    monkeypatch.setenv(OPENVAF_ENV_VAR, str(prefix))
    return prefix


def _install_fake_ngspice(tmp_path: Path, *, wrong_scale: bool = False) -> Path:
    """Write a fake ngspice 47 binary that writes the retained raw files.

    A POSIX script: ``--version`` prints the ngspice-47 banner, and
    ``-b <netlist>`` writes the retained real raw bytes for that
    netlist into the current directory (currents doubled when
    ``wrong_scale`` is set). Only executed on non-Windows platforms.
    """

    prefix = tmp_path / "ngspice-prefix"
    script = prefix / "bin" / "ngspice"
    script.parent.mkdir(parents=True, exist_ok=True)
    res_raw = RETAINED_RES_RAW.read_bytes()
    diode_raw = RETAINED_DIODE_RAW.read_bytes()
    if wrong_scale:
        res_raw = _double_raw_currents(res_raw)
        diode_raw = _double_raw_currents(diode_raw)
    res_file = tmp_path / "fake-res.raw"
    diode_file = tmp_path / "fake-diode.raw"
    res_file.write_bytes(res_raw)
    diode_file.write_bytes(diode_raw)
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"RES_RAW = Path({str(res_file)!r})\n"
        f"DIODE_RAW = Path({str(diode_file)!r})\n"
        "args = sys.argv[1:]\n"
        "if args and args[0] == '--version':\n"
        f"    print({FAKE_NGSPICE_BANNER!r})\n"
        "    raise SystemExit(0)\n"
        "if len(args) == 2 and args[0] == '-b':\n"
        "    name = Path(args[1]).name\n"
        "    data = RES_RAW.read_bytes() if 'resva' in name else DIODE_RAW.read_bytes()\n"
        "    out = 'resva_dc.raw' if 'resva' in name else 'diodeva_dc.raw'\n"
        "    Path(out).write_bytes(data)\n"
        "    print('No. of Data Rows : 11' if 'resva' in name else 'No. of Data Rows : 15')\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def _install_fake_ngspice_no_write(tmp_path: Path) -> Path:
    """Write a fake ngspice binary that reports 47 but writes no raw file.

    Used to prove a re-run never re-promotes the previous run's
    output: it exits 0 on a batch invocation without writing anything.
    """

    prefix = tmp_path / "ngspice-prefix-nowrite"
    script = prefix / "bin" / "ngspice"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "args = sys.argv[1:]\n"
        "if args and args[0] == '--version':\n"
        f"    print({FAKE_NGSPICE_BANNER!r})\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def _install_fakes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, wrong_scale: bool = False
) -> None:
    """Install the fake openvaf-r prefix and fake ngspice binary."""

    _install_fake_openvaf(tmp_path, monkeypatch)
    monkeypatch.setenv(NGSPICE_ENV_VAR, str(_install_fake_ngspice(tmp_path, wrong_scale=wrong_scale)))


# --- Probe spec (C2) -------------------------------------------------------


def test_probe_spec_for_openvaf_is_an_executable_probe() -> None:
    spec = load_probe_specs()[54]
    assert spec.modules == ()
    assert spec.executables == ("openvaf-r", "openvaf-r.exe")
    assert spec.env_var == OPENVAF_ENV_VAR
    assert spec.kind == "executable"


def test_probe_reports_missing_with_empty_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openvaf_discovery(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 54)
    probe = probe_target(target, load_probe_specs()[54], roots=[])
    assert probe.status == MISSING
    assert probe.kind == "executable"
    assert probe.path is None
    assert probe.version is None
    assert probe.detail == (
        "not located on PATH, .tools, or $HOME/.cache/textlayout-*"
    )


def test_probe_reports_found_with_fake_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openvaf_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_openvaf(tmp_path, monkeypatch)
    # The doctor probe resolves TEXTLAYOUT_OPENVAF to a binary file
    # or a PATH name (the adapter additionally accepts an install
    # prefix directory); point the probe at the binary itself.
    monkeypatch.setenv(OPENVAF_ENV_VAR, str(prefix / "bin" / "openvaf-r"))
    target = next(t for t in load_targets() if t.id == 54)
    probe = probe_target(target, load_probe_specs()[54])
    assert probe.status == FOUND
    assert probe.path == str(prefix / "bin" / "openvaf-r")
    assert probe.detail == f"executable {prefix / 'bin' / 'openvaf-r'}"


# --- Adapter shape and absent-tool honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = OpenVAFAdapter()
    assert adapter.name == "openvaf"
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


def test_adapter_never_loads_solver_output() -> None:
    """The adapter must not dlopen the compiled .osdi libraries.

    The .osdi files are solver output: the adapter proves them only
    by compiling (exit 0 + non-empty file) and by loading them in
    ngspice. Reading their OSDI version with ctypes would execute
    solver code, so no ctypes/dlopen may appear in the adapter.
    """

    source = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "textlayout"
        / "solvers"
        / "openvaf_adapter.py"
    )
    # The repo checkout may not exist under this path in a harness
    # run; fall back to this file's own adapter import location.
    if not source.is_file():
        import textlayout.solvers.openvaf_adapter as module

        source = Path(module.__file__)
    text = source.read_text(encoding="utf-8")
    assert "\nimport ctypes" not in text
    assert "\nfrom ctypes" not in text
    assert "ctypes." not in text
    assert "CDLL" not in text
    # The docstring mentions dlopen only to state that the adapter
    # does NOT do it; the checks above prove there is no such call.


def test_absent_openvaf_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openvaf_discovery(monkeypatch, tmp_path)
    assert discover_openvaf() is None
    assert discover_ngspice() is None
    assert ngspice_version() is None
    assert openvaf_available() is False
    assert ngspice_available() is False
    adapter = OpenVAFAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "openvaf"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / INPUT_FILE).is_file()
    assert (tmp_path / "probe-run" / RESVA_FILE).read_text(encoding="utf-8") == RESVA_SOURCE
    assert (tmp_path / "probe-run" / DIODEVA_FILE).read_text(encoding="utf-8") == DIODEVA_SOURCE
    assert (tmp_path / "probe-run" / RESVA_NETLIST_FILE).read_text(
        encoding="utf-8"
    ) == RESVA_NETLIST
    assert (tmp_path / "probe-run" / DIODEVA_NETLIST_FILE).read_text(
        encoding="utf-8"
    ) == DIODEVA_NETLIST
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_openvaf_version"] == OPENVAF_VERSION
    assert evidence["openvaf_tarball_sha256"] == OPENVAF_TARBALL_SHA256
    assert evidence["openvaf_binary_sha256"] == OPENVAF_BINARY_SHA256
    # OpenVAF's source pin is the release tarball sha256: upstream
    # releases are distributed as tarballs, so the registry integrity
    # hash is the pin.
    assert evidence["source_pin"] == OPENVAF_TARBALL_SHA256


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openvaf_discovery(monkeypatch, tmp_path)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = OpenVAFAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openvaf_discovery(monkeypatch, tmp_path)
    orphan = SimulationResult(
        status="prepared", solver="openvaf", readiness_level=2, reason="no dir"
    )
    result = OpenVAFAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact Ohm / Shockley truth (C5, no OpenVAF needed) --------------------


def test_probe_truth_values() -> None:
    assert RESISTANCE_OHM == 1000.0
    assert RES_DC_START_V == 0.0
    assert RES_DC_STOP_V == 5.0
    assert RES_DC_STEP_V == 0.5
    assert EXPECTED_RES_POINT_COUNT == 11
    assert RES_TARGET_V == 2.5
    assert res_current_exact(2.5) == 0.0025
    assert res_current_exact(5.0) == 0.005
    assert DIODE_IS_A == 1e-14
    assert DIODE_N == 1.0
    assert DIODE_P_K == 1.3806503e-23
    assert DIODE_P_Q == 1.602176462e-19
    assert DIODE_TEMP_K == 300.15
    assert DIODE_VT_V == 0.025864952917090102
    # The NIST1998 thermal voltage the model uses is NOT the exact-SI
    # value; the difference is the explained 2.8e-5 diode offset.
    assert DIODE_VT_SI_V == 0.025864925786328753
    assert DIODE_VT_V != DIODE_VT_SI_V
    assert DIODE_DC_START_V == 0.0
    assert DIODE_DC_STOP_V == 0.7
    assert DIODE_DC_STEP_V == 0.05
    assert EXPECTED_DIODE_POINT_COUNT == 15
    assert DIODE_TARGET_TIMES_V == (0.5, 0.6, 0.7)
    assert diode_current_exact(0.0) == 0.0
    assert diode_current_exact(0.5) == pytest.approx(2.485557329141381e-06, rel=1e-12)
    assert diode_current_exact(0.6) == pytest.approx(0.00011871580548069885, rel=1e-12)
    assert diode_current_exact(0.7) == pytest.approx(0.005670133716629154, rel=1e-12)
    assert OPENVAF_VERSION == "v24.0.2mob"
    assert OPENVAF_TAG_COMMIT == "fdf2522b70f42793f64b1c72f0195c96dea0cc19"
    assert OPENVAF_MOB_TIP_COMMIT == "de3a3905fcbe591dc413b42909b1010cb68b40ec"
    assert OPENVAF_TARBALL_SHA256 == (
        "b12b7b1726d103e18c2588c3a1f91f8475cf03df8a3bde14d919797d221e3110"
    )
    assert OPENVAF_TARBALL_BYTES == 26226644
    assert OPENVAF_BINARY_SHA256 == (
        "ca1037be094cbfecb1249a1f220c9c390bc265015dd177ec27800ed365d6ef3a"
    )
    assert OPENVAF_BINARY_BYTES == 110161208
    assert OPENVAF_LICENSE == "GPL-3.0"
    assert OPENVAF_SOURCE == "https://github.com/OpenVAF/OpenVAF-Reloaded"
    assert OPENVAF_BINARY_NAME == "openvaf-r"
    assert OPENVAF_CACHE_DIRNAME == "textlayout-openvaf"
    assert OSDI_VERSION_MAJOR == 0
    assert OSDI_VERSION_MINOR == 4
    assert NGSPICE_VERSION == "47"
    assert NGSPICE_TARBALL_SHA256 == (
        "894e649651f1838a14095e5a5439e7d3aa63e87ede14d283173fda4fcdef675f"
    )
    assert NGSPICE_BINARY_SHA256 == (
        "df0aa47f493a4118ab36de21ac42d0d526e6b5ac93be524f0101598ed28f158a"
    )
    assert NGSPICE_CACHE_DIRNAME == "textlayout-ngspice"
    assert COMPONENT_NAME == "OpenVAFProbe"


def test_default_input_matches_retained_input() -> None:
    inputs = default_input()
    assert isinstance(inputs, OpenVAFInput)
    retained = json.loads(RETAINED_INPUT.read_text(encoding="utf-8"))
    assert inputs.model_dump() == OpenVAFInput.model_validate(retained).model_dump()
    assert hashlib.sha256(RETAINED_INPUT.read_bytes()).hexdigest() == REAL_INPUT_SHA256
    assert inputs.resistance_ohm == RESISTANCE_OHM
    assert inputs.diode_vt_v == DIODE_VT_V
    assert inputs.res_dc_stop_v == RES_DC_STOP_V
    assert inputs.diode_dc_stop_v == DIODE_DC_STOP_V


def test_parse_retained_results_match_truth() -> None:
    res_trace, diode_trace = parse_openvaf_results(RETAINED_RESULTS.read_bytes())
    assert res_trace.sample_count == EXPECTED_RES_POINT_COUNT
    assert res_trace.sweep_v[0] == 0.0
    assert res_trace.sweep_v[-1] == pytest.approx(5.0, rel=1e-9)
    res = analyse_res(res_trace)
    assert res.sample_count == EXPECTED_RES_POINT_COUNT
    assert res.worst_rel_error == pytest.approx(REAL_RES_WORST_REL_ERROR, rel=1e-9)
    assert res.worst_rel_error_voltage_v == pytest.approx(
        REAL_RES_WORST_REL_ERROR_VOLTAGE_V, rel=1e-9
    )
    assert res.target_voltage_v == pytest.approx(RES_TARGET_V, rel=1e-9)
    assert res.target_current_a == pytest.approx(REAL_RES_TARGET_CURRENT_A, rel=1e-12)
    assert res.target_exact_a == pytest.approx(REAL_RES_TARGET_EXACT_A, rel=1e-12)
    assert res.target_rel_error == REAL_RES_TARGET_REL_ERROR
    assert diode_trace.sample_count == EXPECTED_DIODE_POINT_COUNT
    assert diode_trace.sweep_v[0] == 0.0
    assert diode_trace.sweep_v[-1] == pytest.approx(0.7, rel=1e-9)
    diode = analyse_diode(diode_trace)
    assert diode.sample_count == EXPECTED_DIODE_POINT_COUNT
    assert diode.worst_rel_error == pytest.approx(
        REAL_DIODE_WORST_REL_ERROR, rel=1e-9
    )
    assert diode.worst_rel_error_voltage_v == pytest.approx(
        REAL_DIODE_WORST_REL_ERROR_VOLTAGE_V, rel=1e-9
    )
    for got, want in zip(diode.target_values_a, REAL_DIODE_VALUES_A):
        assert got == pytest.approx(want, rel=1e-12)
    for got, want in zip(diode.target_exact_a, REAL_DIODE_EXACT_A):
        assert got == pytest.approx(want, rel=1e-12)
    for got, want in zip(diode.target_rel_errors, REAL_DIODE_REL_ERRORS):
        assert got == pytest.approx(want, rel=1e-9)
    analysis = analyse_traces(res_trace, diode_trace)
    gates = gate_results(analysis)
    assert len(gates) == 8
    assert all(gates.values())


def test_analyse_diode_rejects_shifted_grid_targets() -> None:
    """A sweep grid that misses the targets must fail the diode gates.

    Regression for the PR #77 Codex review: a 0.01-1.41 V sweep in
    0.1 V steps with exact Shockley currents used to pass all gates
    while reporting the 0.51 V current as the 0.5 V current. The
    target currents now fail the voltage-match gate, and the
    selected sample voltages are recorded alongside.
    """

    sweep = tuple(round(0.01 + 0.1 * i, 2) for i in range(15))
    diode_trace = OpenVAFDcTrace(
        sweep_v=sweep,
        node_v=sweep,
        current_a=tuple(diode_current_exact(v) for v in sweep),
    )
    diode = analyse_diode(diode_trace)
    assert diode.sample_voltages_v == pytest.approx((0.51, 0.61, 0.71))
    assert diode.target_values_a[0] == pytest.approx(diode_current_exact(0.51), rel=1e-12)
    res_sweep = tuple(0.5 * i for i in range(11))
    res_trace = OpenVAFDcTrace(
        sweep_v=res_sweep,
        node_v=res_sweep,
        current_a=tuple(res_current_exact(v) for v in res_sweep),
    )
    gates = gate_results(analyse_traces(res_trace, diode_trace))
    assert gates["diode_target_voltages_match"] is False
    assert gates["res_target_voltage_is_2p5v"] is True
    assert all(gates.values()) is False


def test_analyse_res_rejects_shifted_target() -> None:
    """A resistor grid that misses 2.5 V must fail the res voltage gate."""

    sweep = tuple(round(0.01 + 0.5 * i, 2) for i in range(11))
    res_trace = OpenVAFDcTrace(
        sweep_v=sweep,
        node_v=sweep,
        current_a=tuple(res_current_exact(v) for v in sweep),
    )
    res = analyse_res(res_trace)
    assert res.target_voltage_v == pytest.approx(2.51)
    _, diode_trace = parse_openvaf_results(RETAINED_RESULTS.read_bytes())
    gates = gate_results(analyse_traces(res_trace, diode_trace))
    assert gates["res_target_voltage_is_2p5v"] is False
    assert gates["diode_target_voltages_match"] is True
    assert all(gates.values()) is False


def test_parse_retained_raw_files_match_truth() -> None:
    res_trace = parse_ngspice_raw_dc(RETAINED_RES_RAW.read_bytes())
    assert res_trace.sample_count == EXPECTED_RES_POINT_COUNT
    assert res_trace.current_a[5] == pytest.approx(0.0025, rel=1e-12)
    assert res_trace.node_v[5] == pytest.approx(2.5, rel=1e-9)
    diode_trace = parse_ngspice_raw_dc(RETAINED_DIODE_RAW.read_bytes())
    assert diode_trace.sample_count == EXPECTED_DIODE_POINT_COUNT
    assert diode_trace.current_a[14] == pytest.approx(
        REAL_DIODE_VALUES_A[2], rel=1e-12
    )
    res = analyse_res(res_trace)
    assert res.worst_rel_error == pytest.approx(REAL_RES_WORST_REL_ERROR, rel=1e-9)
    diode = analyse_diode(diode_trace)
    assert diode.worst_rel_error == pytest.approx(
        REAL_DIODE_WORST_REL_ERROR, rel=1e-9
    )


def test_parse_openvaf_results_rejects_bad_input() -> None:
    good = json.loads(RETAINED_RESULTS.read_text(encoding="utf-8"))

    def _dump(doc: dict) -> bytes:
        return (json.dumps(doc) + "\n").encode("utf-8")

    with pytest.raises(ValueError, match="not valid JSON"):
        parse_openvaf_results(b"{not json")
    with pytest.raises(ValueError, match="not a JSON object"):
        parse_openvaf_results(b"[1, 2]")
    bad_schema = dict(good)
    bad_schema["schema"] = "textlayout.something-else.v1"
    with pytest.raises(ValueError, match="missing or invalid"):
        parse_openvaf_results(_dump(bad_schema))
    bad_version = dict(good)
    bad_version["ngspice_version"] = "42"
    with pytest.raises(ValueError, match="missing or invalid"):
        parse_openvaf_results(_dump(bad_version))
    bad_lengths = json.loads(RETAINED_RESULTS.read_text(encoding="utf-8"))
    bad_lengths["res"]["current_a"] = bad_lengths["res"]["current_a"][:-1]
    with pytest.raises(ValueError, match="mismatched lengths"):
        parse_openvaf_results(_dump(bad_lengths))
    bad_finite = json.loads(RETAINED_RESULTS.read_text(encoding="utf-8"))
    bad_finite["diode"]["current_a"][0] = float("inf")
    with pytest.raises(ValueError, match="missing or invalid"):
        # json.dumps renders inf as Infinity, which json.loads accepts
        # back as inf, so the validator sees the non-finite value.
        parse_openvaf_results(_dump(bad_finite))


def test_parse_raw_rejects_bad_input() -> None:
    good = RETAINED_RES_RAW.read_bytes()
    with pytest.raises(ValueError, match="no Binary"):
        parse_ngspice_raw_dc(b"Title: not a raw file\n")
    truncated = good[: len(good) - 8]
    with pytest.raises(ValueError, match="truncated"):
        parse_ngspice_raw_dc(truncated)
    wrong_flags = good.replace(b"Flags: real", b"Flags: complex", 1)
    with pytest.raises(ValueError, match="flags"):
        parse_ngspice_raw_dc(wrong_flags)
    wrong_vars = good.replace(b"i(v1)", b"i(v2)", 1)
    with pytest.raises(ValueError, match="variables"):
        parse_ngspice_raw_dc(wrong_vars)


# --- Fake-install execution path (C4, deterministic, no real install) ------


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openvaf-r and ngspice binaries are POSIX scripts and cannot execute on Windows",
)
def test_discover_accepts_install_prefix_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openvaf_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_openvaf(tmp_path, monkeypatch)
    monkeypatch.setenv(NGSPICE_ENV_VAR, str(_install_fake_ngspice(tmp_path)))
    assert discover_openvaf() == str(prefix / "bin" / "openvaf-r")
    assert openvaf_runs() is True
    assert openvaf_binary_matches_pin(str(prefix / "bin" / "openvaf-r")) is True
    assert ngspice_version() == NGSPICE_VERSION
    assert openvaf_available() is True
    assert ngspice_available() is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openvaf-r and ngspice binaries are POSIX scripts and cannot execute on Windows",
)
def test_fake_openvaf_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openvaf_discovery(monkeypatch, tmp_path)
    _install_fakes(tmp_path, monkeypatch)
    assert openvaf_available() is True
    adapter = OpenVAFAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["res_point_count"] == EXPECTED_RES_POINT_COUNT
    assert result.extracted_quantities["diode_point_count"] == EXPECTED_DIODE_POINT_COUNT
    assert result.extracted_quantities["res_worst_rel_error"] == pytest.approx(
        REAL_RES_WORST_REL_ERROR, rel=1e-9
    )
    assert result.extracted_quantities["res_current_at_target_a"] == pytest.approx(
        REAL_RES_TARGET_CURRENT_A, rel=1e-12
    )
    assert result.extracted_quantities["diode_worst_rel_error"] == pytest.approx(
        REAL_DIODE_WORST_REL_ERROR, rel=1e-9
    )
    for got, want in zip(
        result.extracted_quantities["diode_target_values_a"], REAL_DIODE_VALUES_A
    ):
        assert got == pytest.approx(want, rel=1e-12)
    assert result.extracted_quantities["results_sha256"] == REAL_RESULTS_SHA256
    assert result.extracted_quantities["results_bytes"] == REAL_RESULTS_BYTES
    assert result.extracted_quantities["resva_osdi_sha256"] == REAL_RES_OSDI_SHA256
    assert result.extracted_quantities["diodeva_osdi_sha256"] == REAL_DIODE_OSDI_SHA256
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert result.readiness_level == 4
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_openvaf_version"] == OPENVAF_VERSION
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.res_current_at_target_a == pytest.approx(
        REAL_RES_TARGET_CURRENT_A, rel=1e-12
    )
    assert assessment.res_target_rel_error == REAL_RES_TARGET_REL_ERROR
    assert assessment.diode_worst_rel_error == pytest.approx(
        REAL_DIODE_WORST_REL_ERROR, rel=1e-9
    )
    assert assessment.res_point_count == EXPECTED_RES_POINT_COUNT
    assert assessment.diode_point_count == EXPECTED_DIODE_POINT_COUNT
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
    reason="the fake openvaf-r and ngspice binaries are POSIX scripts and cannot execute on Windows",
)
def test_fake_openvaf_wrong_scale_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_openvaf_discovery(monkeypatch, tmp_path)
    _install_fakes(tmp_path, monkeypatch, wrong_scale=True)
    adapter = OpenVAFAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.extracted_quantities["res_current_at_target_a"] == pytest.approx(
        REAL_RES_TARGET_CURRENT_A * 2.0, rel=1e-9
    )
    assert result.extracted_quantities["diode_target_values_a"][0] == pytest.approx(
        REAL_DIODE_VALUES_A[0] * 2.0, rel=1e-9
    )
    assert result.readiness_level == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Evidence honesty regressions ------------------------------------------


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openvaf-r and ngspice binaries are POSIX scripts and cannot execute on Windows",
)
def test_execute_hashes_actual_input_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Edited prepared inputs are hashed as the files actually run.

    Regression for the PR #77 Codex review: ``execute()`` used to
    record the module-level template hashes in ``input_file_hashes``
    and in the results document even when the retained ``.va`` /
    ``.cir`` files had been edited before execution, so a run whose
    inputs differed from the templates carried the templates'
    hashes. The fake binaries ignore the input contents (they write
    the retained outputs), so the gates still pass here -- only the
    recorded hashes change.
    """

    _neutralize_openvaf_discovery(monkeypatch, tmp_path)
    _install_fakes(tmp_path, monkeypatch)
    adapter = OpenVAFAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    diodeva_path = tmp_path / "probe-run" / DIODEVA_FILE
    diodeva_path.write_text(
        diodeva_path.read_text(encoding="utf-8") + "// edited after prepare\n",
        encoding="utf-8",
    )
    netlist_path = tmp_path / "probe-run" / DIODEVA_NETLIST_FILE
    netlist_path.write_text(
        netlist_path.read_text(encoding="utf-8") + "* edited after prepare\n",
        encoding="utf-8",
    )
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    record = json.loads(
        (tmp_path / "probe-run" / RUN_RECORD_FILE).read_text(encoding="utf-8")
    )
    actual_diodeva = hashlib.sha256(diodeva_path.read_bytes()).hexdigest()
    actual_netlist = hashlib.sha256(netlist_path.read_bytes()).hexdigest()
    assert record["input_file_hashes"][DIODEVA_FILE] == actual_diodeva
    assert record["input_file_hashes"][DIODEVA_FILE] != hashlib.sha256(
        DIODEVA_SOURCE.encode("utf-8")
    ).hexdigest()
    assert record["input_file_hashes"][DIODEVA_NETLIST_FILE] == actual_netlist
    assert record["input_file_hashes"][DIODEVA_NETLIST_FILE] != hashlib.sha256(
        DIODEVA_NETLIST.encode("utf-8")
    ).hexdigest()
    results_doc = json.loads(
        (tmp_path / "probe-run" / RESULTS_FILE).read_text(encoding="utf-8")
    )
    assert results_doc["diodeva_source_sha256"] == actual_diodeva
    # Unedited inputs still hash to the templates, and the new gates
    # pass on the unshifted grid with the sample voltages recorded.
    assert record["input_file_hashes"][RESVA_FILE] == REAL_RES_SOURCE_SHA256
    assert results_doc["resva_source_sha256"] == REAL_RES_SOURCE_SHA256
    assert record["gate_results"]["diode_target_voltages_match"] is True
    assert record["gate_results"]["res_target_voltage_is_2p5v"] is True
    for sample, target in zip(
        record["results"]["diode_sample_voltages_v"], DIODE_TARGET_TIMES_V
    ):
        assert abs(sample - target) <= TARGET_VOLTAGE_TOLERANCE_V


def test_verify_requires_real_evidence_not_just_flag() -> None:
    """A hand-built executed result is never PHYSICS_VERIFIED.

    The mutable ``all_gates_pass`` flag alone, even with an
    in-tolerance target comparison, must not mint a verified claim:
    verification also requires a finite extracted current and an
    existing non-empty solver output on disk.
    """

    adapter = OpenVAFAdapter()
    comparison = target_comparison(
        REAL_RES_TARGET_CURRENT_A, REAL_RES_TARGET_CURRENT_A, 1e-4, "|I| at 2.5 V"
    )
    assert comparison is not None and comparison["within_tolerance"] is True
    flag_only = SimulationResult(
        status="executed",
        solver="openvaf",
        readiness_level=4,
        reason="hand-built",
        extracted_quantities={"all_gates_pass": True},
        target_comparison=comparison,
    )
    assert adapter.verify(flag_only) is False
    assert adapter.to_evidence(flag_only)["status"] == "SIMULATION_INVALID"
    with_value_but_no_output = SimulationResult(
        status="executed",
        solver="openvaf",
        readiness_level=4,
        reason="hand-built",
        extracted_quantities={
            "all_gates_pass": True,
            "res_current_at_target_a": REAL_RES_TARGET_CURRENT_A,
            "res_current_at_target_exact_a": REAL_RES_TARGET_CURRENT_A,
        },
        target_comparison=comparison,
    )
    assert adapter.verify(with_value_but_no_output) is False
    assert (
        adapter.to_evidence(with_value_but_no_output)["status"] == "SIMULATION_INVALID"
    )


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openvaf-r and ngspice binaries are POSIX scripts and cannot execute on Windows",
)
def test_execute_rejects_stale_results_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A re-run never re-promotes the previous run's results.

    After a successful run, a second launch that exits 0 without
    writing raw files must fail: the stale .osdi files, raw files,
    results JSON and run record are removed before launching.
    """

    _neutralize_openvaf_discovery(monkeypatch, tmp_path)
    _install_fakes(tmp_path, monkeypatch)
    adapter = OpenVAFAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    first = adapter.execute(prepared)
    assert first.status == "executed"
    assert (tmp_path / "probe-run" / RESULTS_FILE).is_file()
    assert (tmp_path / "probe-run" / RUN_RECORD_FILE).is_file()
    assert (tmp_path / "probe-run" / RESVA_OSDI_FILE).is_file()
    no_write = _install_fake_ngspice_no_write(tmp_path)
    monkeypatch.setenv(NGSPICE_ENV_VAR, str(no_write))
    second = adapter.execute(prepared)
    assert second.status == "failed"
    assert "missing or invalid" in second.reason
    assert not (tmp_path / "probe-run" / RUN_RECORD_FILE).is_file()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openvaf-r and ngspice binaries are POSIX scripts and cannot execute on Windows",
)
def test_execute_with_relative_output_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative output directory still executes.

    The input path recorded by prepare() is relative to the
    caller's working directory; execute() resolves it before
    launching the children with cwd set to the output directory.
    """

    _neutralize_openvaf_discovery(monkeypatch, tmp_path)
    _install_fakes(tmp_path, monkeypatch)
    monkeypatch.chdir(tmp_path)
    adapter = OpenVAFAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir="probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openvaf-r and ngspice binaries are POSIX scripts and cannot execute on Windows",
)
def test_execute_with_bare_executable_name_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bare PATH name is resolved before hashing.

    ``execute(prepared, executable="openvaf-r")`` used to keep the
    bare name, which made the binary-hash step raise FileNotFoundError.
    """

    _neutralize_openvaf_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_openvaf(tmp_path, monkeypatch)
    monkeypatch.setenv(NGSPICE_ENV_VAR, str(_install_fake_ngspice(tmp_path)))
    fake_binary = prefix / "bin" / "openvaf-r"
    monkeypatch.setenv("PATH", str(fake_binary.parent) + os.pathsep + os.environ["PATH"])
    adapter = OpenVAFAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="openvaf-r")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openvaf-r and ngspice binaries are POSIX scripts and cannot execute on Windows",
)
def test_execute_with_install_prefix_directory_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An install-prefix directory is resolved to its binary."""

    _neutralize_openvaf_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_openvaf(tmp_path, monkeypatch)
    monkeypatch.setenv(NGSPICE_ENV_VAR, str(_install_fake_ngspice(tmp_path)))
    adapter = OpenVAFAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable=str(prefix))
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openvaf-r and ngspice binaries are POSIX scripts and cannot execute on Windows",
)
def test_verify_unverifies_when_results_output_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleting the results JSON after execution un-verifies the run."""

    _neutralize_openvaf_discovery(monkeypatch, tmp_path)
    _install_fakes(tmp_path, monkeypatch)
    adapter = OpenVAFAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True
    (tmp_path / "probe-run" / RESULTS_FILE).unlink()
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openvaf-r and ngspice binaries are POSIX scripts and cannot execute on Windows",
)
def test_execute_with_relative_executable_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative executable path is resolved before launching.

    Discovery and the version probe succeed from the caller's
    directory, but the subprocesses run with cwd set to the output
    directory, so a relative ``prefix/bin/openvaf-r`` must be made
    absolute before probing, launching, and hashing.
    """

    _neutralize_openvaf_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_openvaf(tmp_path, monkeypatch)
    monkeypatch.setenv(NGSPICE_ENV_VAR, str(_install_fake_ngspice(tmp_path)))
    monkeypatch.chdir(tmp_path)
    adapter = OpenVAFAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="openvaf-prefix/bin/openvaf-r")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True
    record = json.loads(
        (tmp_path / "probe-run" / RUN_RECORD_FILE).read_text(encoding="utf-8")
    )
    assert Path(record["openvaf_binary"]).resolve() == (
        prefix / "bin" / "openvaf-r"
    ).resolve()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake openvaf-r and ngspice binaries are POSIX scripts and cannot execute on Windows",
)
def test_verify_rejects_tampered_current(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tampered extracted value must not stay PHYSICS_VERIFIED.

    The target comparison is a stale record of the run, so the error
    is recomputed from the extracted current itself: doubling
    the current must un-verify the run even though the recorded
    comparison still claims to be within tolerance.
    """

    _neutralize_openvaf_discovery(monkeypatch, tmp_path)
    _install_fakes(tmp_path, monkeypatch)
    adapter = OpenVAFAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert adapter.verify(result) is True
    result.extracted_quantities["res_current_at_target_a"] *= 2.0
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -----------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = OpenVAFAdapter().parse(RETAINED_RUN.parent)
    assert assessment.all_gates_pass is True
    assert assessment.openvaf_version == "v24.0.2mob"
    assert assessment.ngspice_version == "47"
    assert assessment.res_point_count == EXPECTED_RES_POINT_COUNT
    assert assessment.diode_point_count == EXPECTED_DIODE_POINT_COUNT
    assert assessment.res_worst_rel_error == pytest.approx(
        REAL_RES_WORST_REL_ERROR, rel=1e-9
    )
    assert assessment.res_current_at_target_a == pytest.approx(
        REAL_RES_TARGET_CURRENT_A, rel=1e-12
    )
    assert assessment.res_target_rel_error == REAL_RES_TARGET_REL_ERROR
    assert assessment.diode_worst_rel_error == pytest.approx(
        REAL_DIODE_WORST_REL_ERROR, rel=1e-9
    )
    for got, want in zip(assessment.diode_target_values_a, REAL_DIODE_VALUES_A):
        assert got == pytest.approx(want, rel=1e-12)
    for got, want in zip(assessment.diode_target_exact_a, REAL_DIODE_EXACT_A):
        assert got == pytest.approx(want, rel=1e-12)
    assert assessment.resva_osdi_sha256 == REAL_RES_OSDI_SHA256
    assert assessment.diodeva_osdi_sha256 == REAL_DIODE_OSDI_SHA256
    assert assessment.res_raw_sha256 == REAL_RES_RAW_SHA256
    assert assessment.diode_raw_sha256 == REAL_DIODE_RAW_SHA256
    assert assessment.results_sha256 == REAL_RESULTS_SHA256
    assert assessment.results_bytes == REAL_RESULTS_BYTES
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_results_match_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert record["results_sha256"] == REAL_RESULTS_SHA256
    assert record["results_bytes"] == len(RETAINED_RESULTS.read_bytes())
    assert record["results_bytes"] == REAL_RESULTS_BYTES
    assert record["openvaf_version"] == "v24.0.2mob"
    assert record["openvaf_tarball_sha256"] == OPENVAF_TARBALL_SHA256
    assert record["ngspice_version"] == "47"
    assert record["ngspice_binary_sha256"] == NGSPICE_BINARY_SHA256
    assert record["resva_osdi_sha256"] == REAL_RES_OSDI_SHA256
    assert record["diodeva_osdi_sha256"] == REAL_DIODE_OSDI_SHA256
    assert record["resva_osdi_bytes"] == REAL_RES_OSDI_BYTES
    assert record["diodeva_osdi_bytes"] == REAL_DIODE_OSDI_BYTES
    assert record["res_raw_sha256"] == REAL_RES_RAW_SHA256
    assert record["diode_raw_sha256"] == REAL_DIODE_RAW_SHA256
    assert record["res_raw_bytes"] == REAL_RES_RAW_BYTES
    assert record["diode_raw_bytes"] == REAL_DIODE_RAW_BYTES
    assert record["osdi_version_major"] == OSDI_VERSION_MAJOR
    assert record["osdi_version_minor"] == OSDI_VERSION_MINOR
    assert (
        record["input_file_hashes"][INPUT_FILE]
        == hashlib.sha256(RETAINED_INPUT.read_bytes()).hexdigest()
    )
    assert record["input_file_hashes"][INPUT_FILE] == REAL_INPUT_SHA256
    assert record["input_file_hashes"][RESVA_FILE] == REAL_RES_SOURCE_SHA256
    assert record["input_file_hashes"][DIODEVA_FILE] == REAL_DIODE_SOURCE_SHA256
    assert record["input_file_hashes"][RESVA_NETLIST_FILE] == REAL_RES_NETLIST_SHA256
    assert record["input_file_hashes"][DIODEVA_NETLIST_FILE] == REAL_DIODE_NETLIST_SHA256
    assert (
        record["output_file_hashes"][RESULTS_FILE] == REAL_RESULTS_SHA256
    )
    assert (
        record["output_file_hashes"][RESVA_OSDI_FILE] == REAL_RES_OSDI_SHA256
    )
    res_trace, diode_trace = parse_openvaf_results(RETAINED_RESULTS.read_bytes())
    res = analyse_res(res_trace)
    assert res.target_current_a == record["results"]["res_current_at_target_a"]
    assert res.worst_rel_error == record["results"]["res_worst_rel_error"]
    diode = analyse_diode(diode_trace)
    assert diode.target_values_a == tuple(record["results"]["diode_target_values_a"])
    assert diode.worst_rel_error == record["results"]["diode_worst_rel_error"]
    # The repeat run reproduces the canonical results byte-for-byte.
    assert RETAINED_RESULTS_REPEAT.read_bytes() == RETAINED_RESULTS.read_bytes()
    repeat_record = json.loads(RETAINED_RUN_REPEAT.read_text(encoding="utf-8"))
    assert repeat_record["results_sha256"] == REAL_RESULTS_SHA256
    assert repeat_record["all_gates_pass"] is True
    # The repeat .osdi files are byte-identical too; only the raw
    # files differ, in the Date header line alone.
    assert (EVIDENCE_DIR / "resva.osdi").read_bytes() == RETAINED_RES_OSDI.read_bytes()
    assert (EVIDENCE_DIR / "diodeva.osdi").read_bytes() == RETAINED_DIODE_OSDI.read_bytes()


def test_assess_rejects_tampered_current() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["res_current_at_target_a"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_openvaf_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_rel_error() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["res_target_rel_error"] = 0.0
    record["results"]["res_current_at_target_a"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_openvaf_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["all_gates_pass"] = False
    assessment = assess_openvaf_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_entry() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["res_current_within_1e-6"] = False
    assessment = assess_openvaf_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_diode_value() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["diode_target_values_a"][2] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_openvaf_run(record)
    assert assessment.all_gates_pass is False


def _shifted_grid_record(*, with_sample_voltages: bool) -> dict:
    """A retained run record rewritten as if the diode grid had shifted.

    The diode values are the exact Shockley currents at 0.51/0.61/
    0.71 V -- the 0.01-1.41 V sweep from the PR #77 Codex review --
    while every gate entry claims to pass. ``with_sample_voltages``
    selects the post-fix record shape (exacts at the literal targets
    plus the recorded sample voltages); without it, the pre-fix shape
    (exacts computed at the sample voltages, no sample-voltage field).
    """

    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    shifted_v = (0.51, 0.61, 0.71)
    values = [diode_current_exact(v) for v in shifted_v]
    if with_sample_voltages:
        record["results"]["diode_target_exact_a"] = [
            diode_current_exact(v) for v in DIODE_TARGET_TIMES_V
        ]
        record["results"]["diode_sample_voltages_v"] = list(shifted_v)
        record["gate_results"]["res_target_voltage_is_2p5v"] = True
        record["gate_results"]["diode_target_voltages_match"] = True
    else:
        record["results"]["diode_target_exact_a"] = values
    record["results"]["diode_target_values_a"] = values
    record["results"]["diode_target_rel_errors"] = [
        rel_err(got, exact)
        for got, exact in zip(values, record["results"]["diode_target_exact_a"])
    ]
    record["results"]["diode_worst_target_rel_error"] = max(
        record["results"]["diode_target_rel_errors"]
    )
    record["gate_results"] = {key: True for key in record["gate_results"]}
    record["all_gates_pass"] = True
    return record


def test_assess_rejects_shifted_grid_record() -> None:
    """parse() must reject the shifted-grid run execute() used to pass.

    The PR #77 Codex review found execute() and parse() disagreeing:
    execute() passed a shifted diode grid while parse() rejected the
    same run. Both record shapes -- with and without the new
    sample-voltage field -- must now assess as failed.
    """

    for with_sample_voltages in (False, True):
        record = _shifted_grid_record(with_sample_voltages=with_sample_voltages)
        assessment = assess_openvaf_run(record)
        assert assessment.all_gates_pass is False


def test_assess_accepts_record_with_sample_voltages() -> None:
    """A new-shape record with on-target samples still assesses passed."""

    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    _, diode_trace = parse_openvaf_results(RETAINED_RESULTS.read_bytes())
    sample_voltages = list(analyse_diode(diode_trace).sample_voltages_v)
    record["results"]["diode_sample_voltages_v"] = sample_voltages
    record["gate_results"]["res_target_voltage_is_2p5v"] = True
    record["gate_results"]["diode_target_voltages_match"] = True
    assessment = assess_openvaf_run(record)
    assert assessment.all_gates_pass is True
    assert assessment.diode_sample_voltages_v == sample_voltages
    assert assessment.res_target_voltage_v == pytest.approx(RES_TARGET_V)


def test_parse_rejects_structurally_invalid_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    del record["results"]
    with pytest.raises(ValueError, match="missing or invalid"):
        assess_openvaf_run(record)


# --- Live test (real OpenVAF; runs when the pinned install is present) -----


def test_live_openvaf_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned OpenVAF-reloaded v24.0.2mob.

    OpenVAF is an external tool installed isolated under
    ``$HOME/.cache/textlayout-openvaf``, not in any pyproject extra
    or ``uv.lock``, so this executes only where the pinned install
    is discoverable (with its ngspice 47 loader). It skips (never
    fails) on a machine whose OpenVAF is absent or a different
    version -- including every CI test job, which installs from the
    lockfile; the isolated install is verified in
    ``docs/progress/evidence/2026-12-04-073753/``.
    """

    if not openvaf_available():
        pytest.skip("pinned openvaf-r v24.0.2mob with ngspice 47 not discoverable")
    adapter = OpenVAFAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["res_current_at_target_a"] == pytest.approx(
        REAL_RES_TARGET_CURRENT_A, rel=GATE_RES_MAX_REL_ERROR
    )
    assert (
        result.extracted_quantities["diode_worst_rel_error"]
        <= GATE_DIODE_MAX_REL_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "live-run")
    assert assessment.all_gates_pass is True
