"""PyVISA typed adapter: absent-tool honesty, frontend probe, reference.

The deterministic tests run without PyVISA installed: they exercise the
missing-package path, the strict run-record parser on the retained real
frontend-probe output, the local SCPI server behind a raw socket, and
the adapter's execute path behind stub ``pyvisa`` / ``pyvisa_py``
packages that implement only the frontend surface the probe uses. The
live test installs the real pinned PyVISA 1.16.2 + PyVISA-py 0.8.1 in
an isolated target directory and runs the adapter against them; it
runs only with TEXTLAYOUT_LAB_MEASUREMENT_LIVE=1 and skips (never
fails) when the network, pip, or a probe dependency is unavailable.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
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
from textlayout.solvers.pyvisa_adapter import (
    EXPECTED_DC_LIST,
    EXPECTED_ERROR_CODE,
    EXPECTED_IDN,
    EXPECTED_TIMEOUT_MS,
    EXPECTED_VOLT_V,
    PYVISA_ENV_VAR,
    PYVISA_VERSION,
    PyvisaAdapter,
    ScpiServer,
    assess_pyvisa_run,
    discover_pyvisa,
    pyvisa_available,
    pyvisa_version,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_RUN = ROOT / "docs/progress/evidence/2026-12-07-223652/pyvisa_run.json"


def _purge_pyvisa_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every imported ``pyvisa`` / ``pyvisa_py`` module so discovery re-probes."""

    for name in [
        n
        for n in sys.modules
        if n == "pyvisa" or n.startswith("pyvisa.")
        or n == "pyvisa_py" or n.startswith("pyvisa_py.")
    ]:
        monkeypatch.delitem(sys.modules, name, raising=False)


def _neutralize_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient PyVISA discovery surface for hermetic absent tests.

    Never call ``monkeypatch.syspath_prepend`` on the same ``monkeypatch``
    after this: ``setattr`` restores ``sys.path`` in ``undo()`` *before* the
    ``_savesyspath`` snapshot (taken after this replacement) is written back,
    so the combination leaves ``sys.path == [tmp_path]`` for the rest of the
    session and breaks every later lazy import. ``sys.path`` is already
    exactly ``[tmp_path]`` here, so no prepend is needed.
    """

    monkeypatch.delenv(PYVISA_ENV_VAR, raising=False)
    monkeypatch.setattr(sys, "path", [str(tmp_path)])
    _purge_pyvisa_modules(monkeypatch)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``PyvisaAdapter.prepare`` (TypedDict so ``**`` unpacking type-checks under strict mypy)."""

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="PyvisaProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_pyvisa_is_a_module_probe() -> None:
    spec = load_probe_specs()[24]
    assert spec.modules == ("pyvisa",)
    assert spec.env_var == PYVISA_ENV_VAR
    assert spec.kind == "python"
    assert not spec.executables


def test_probe_reports_missing_without_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 24)
    probe = probe_target(target, load_probe_specs()[24])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_stub_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    package = tmp_path / "pyvisa"
    package.mkdir()
    package.joinpath("__init__.py").write_text(
        f'__version__ = "{PYVISA_VERSION}"\n', encoding="utf-8"
    )
    # No syspath_prepend here: _neutralize_discovery already set sys.path to
    # exactly [tmp_path]; prepending the same entry would poison monkeypatch
    # teardown (see its docstring) and break later tests' lazy imports.
    target = next(t for t in load_targets() if t.id == 24)
    probe = probe_target(target, load_probe_specs()[24], import_modules=True)
    assert probe.status == FOUND
    assert probe.version == PYVISA_VERSION
    assert probe.path == str(package / "__init__.py")


# --- Adapter shape and absent-package honesty (C1) ---------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = PyvisaAdapter()
    assert adapter.name == "pyvisa"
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


def test_absent_package_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    assert discover_pyvisa() is None
    assert pyvisa_available() is False
    adapter = PyvisaAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "pyvisa"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "pyvisa_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_pyvisa_version"] == PYVISA_VERSION


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = PyvisaAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="pyvisa", readiness_level=2, reason="no dir"
    )
    result = PyvisaAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Strict parsing of the retained real frontend-probe output (C4/C5) -------


def test_parse_retained_run_matches_truth() -> None:
    assessment = PyvisaAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.default_backend_module == "pyvisa_py.highlevel"
    assert assessment.default_backend_class == "PyVisaLibrary"
    assert assessment.resource_info_pass is True
    assert assessment.idn == EXPECTED_IDN
    assert assessment.volt_v == pytest.approx(EXPECTED_VOLT_V, rel=1e-9)
    assert assessment.volt_rel_error == pytest.approx(0.0, abs=1e-9)
    assert assessment.dc_list == EXPECTED_DC_LIST
    assert assessment.write_read_matches_query is True
    assert assessment.timeout_ms == EXPECTED_TIMEOUT_MS
    assert assessment.error_code == EXPECTED_ERROR_CODE


def test_parse_tampered_run_is_a_mismatch_not_a_pass(tmp_path: Path) -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    record["measured"]["idn"] = "ACME,OTHER,SN999,9.9"
    tampered = tmp_path / "pyvisa_run.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    assessment = assess_pyvisa_run(json.loads(tampered.read_bytes()))
    assert assessment.all_gates_pass is False
    assert assessment.idn == "ACME,OTHER,SN999,9.9"


def test_parse_tampered_volt_with_stale_zero_error_is_rejected(
    tmp_path: Path,
) -> None:
    """A tampered voltage must fail even when its stored error still says 0.0.

    The parser recomputes the relative error from the recorded voltage
    and the predeclared truth; trusting the stored residual would let a
    record with volt_v 9.9 V and volt_rel_error 0.0 pass.
    """

    record = json.loads(RETAINED_RUN.read_bytes())
    record["measured"]["volt_v"] = 9.9
    record["measured"]["volt_rel_error"] = 0.0
    tampered = tmp_path / "pyvisa_run.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    assessment = assess_pyvisa_run(json.loads(tampered.read_bytes()))
    assert assessment.all_gates_pass is False
    assert assessment.volt_v == pytest.approx(9.9)
    assert assessment.volt_rel_error == pytest.approx(
        (9.9 - EXPECTED_VOLT_V) / EXPECTED_VOLT_V
    )


def test_parse_tampered_resource_info_row_is_rejected() -> None:
    """Codex P2 (#132): resource-info gate recomputed from recorded rows."""

    record = json.loads(RETAINED_RUN.read_bytes())
    record["resource_info"][0]["resource_name"] = "WRONG"
    assert record["measured"]["resource_info_pass"] is True
    assessment = assess_pyvisa_run(record)
    assert assessment.resource_info_pass is False
    assert assessment.all_gates_pass is False


def test_parse_missing_resource_info_rows_is_rejected() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    record["resource_info"] = record["resource_info"][:2]
    assessment = assess_pyvisa_run(record)
    assert assessment.resource_info_pass is False
    assert assessment.all_gates_pass is False


def test_parse_wrong_backend_version_is_rejected() -> None:
    """Codex P2 (#132): recorded backend version must match the pin."""

    record = json.loads(RETAINED_RUN.read_bytes())
    record["pyvisa_py_version"] = "0.7.0"
    assessment = assess_pyvisa_run(record)
    assert assessment.pyvisa_py_version == "0.7.0"
    assert assessment.all_gates_pass is False


def test_cached_wrong_version_module_does_not_override_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex P2 (#132): a cached pyvisa must not shadow the selected install."""

    import types

    _neutralize_discovery(tmp_path, monkeypatch)
    isolated = tmp_path / "isolated"
    frontend = isolated / "pyvisa"
    frontend.mkdir(parents=True)
    frontend.joinpath("__init__.py").write_text(
        f'__version__ = "{PYVISA_VERSION}"\n', encoding="utf-8"
    )
    backend = isolated / "pyvisa_py"
    backend.mkdir()
    backend.joinpath("__init__.py").write_text(
        '__version__ = "0.8.1"\n', encoding="utf-8"
    )
    monkeypatch.setenv(PYVISA_ENV_VAR, str(isolated))
    stale = types.ModuleType("pyvisa")
    stale.__version__ = "0.0.0"  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pyvisa", stale)
    assert pyvisa_version() == PYVISA_VERSION
    assert pyvisa_available() is True


def test_verify_rejects_forged_flag_only_result() -> None:
    """Codex P2 (#132 r2): all_gates_pass alone must never mint PHYSICS_VERIFIED."""

    forged = SimulationResult(
        status="executed",
        solver="pyvisa",
        readiness_level=4,
        reason="forged",
        extracted_quantities={"all_gates_pass": True},
    )
    adapter = PyvisaAdapter()
    assert adapter.verify(forged) is False
    assert adapter.to_evidence(forged)["status"] == "SIMULATION_INVALID"


def test_verify_accepts_retained_record_and_rejects_deleted(
    tmp_path: Path,
) -> None:
    from textlayout.simulation.models import target_comparison
    from textlayout.solvers.pyvisa_adapter import PYVISA_PY_VERSION

    record = json.loads(RETAINED_RUN.read_bytes())
    measured = record["measured"]
    quantities = {
        "default_backend_module": record["default_backend"]["module"],
        "default_backend_class": record["default_backend"]["class"],
        "resource_info_pass": measured["resource_info_pass"],
        "idn": measured["idn"],
        "volt_v": measured["volt_v"],
        "volt_rel_error": measured["volt_rel_error"],
        "dc_list": tuple(measured["dc_list"]),
        "write_read_matches_query": measured["write_read_matches_query"],
        "timeout_ms": measured["timeout_ms"],
        "error_code": measured["error_code"],
        "all_gates_pass": True,
        "expected_idn": EXPECTED_IDN,
        "expected_volt_v": EXPECTED_VOLT_V,
        "pyvisa_version": record["pyvisa_version"],
        "pyvisa_py_version": PYVISA_PY_VERSION,
    }
    result = SimulationResult(
        status="executed",
        solver="pyvisa",
        readiness_level=4,
        reason="retained",
        artifacts={"run": str(RETAINED_RUN)},
        extracted_quantities=quantities,
        target_comparison=target_comparison(
            measured["volt_v"], EXPECTED_VOLT_V, 1e-7, "MEAS:VOLT?"
        ),
    )
    adapter = PyvisaAdapter()
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    missing = SimulationResult(
        status="executed",
        solver="pyvisa",
        readiness_level=4,
        reason="retained but record deleted",
        artifacts={"run": str(tmp_path / "gone.json")},
        extracted_quantities=quantities,
        target_comparison=result.target_comparison,
    )
    assert adapter.verify(missing) is False


def test_parse_string_boolean_write_read_is_rejected() -> None:
    """Codex P2 (#132): "false" string must not coerce to True."""

    record = json.loads(RETAINED_RUN.read_bytes())
    record["measured"]["write_read_matches_query"] = "false"
    assessment = assess_pyvisa_run(record)
    assert assessment.write_read_matches_query is False
    assert assessment.all_gates_pass is False


def test_execute_rejects_nondefault_input(tmp_path: Path) -> None:
    adapter = PyvisaAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    payload = json.loads(Path(prepared.artifacts["input"]).read_bytes())
    payload["expected_volt_v"] = 9.9
    Path(prepared.artifacts["input"]).write_text(json.dumps(payload), encoding="utf-8")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "fixed smoke case" in result.reason
    assert result.physics_verified is False


def test_parse_fractional_integer_observations_are_rejected() -> None:
    """Codex P2 (#132): int() truncation must not turn mismatches into passes."""

    record = json.loads(RETAINED_RUN.read_bytes())
    record["measured"]["timeout_ms"] = 5000.9
    record["measured"]["error_code"] = -1073807342.5
    with pytest.raises(ValueError, match="must be integers"):
        assess_pyvisa_run(record)


def test_parse_truncated_output_raises(tmp_path: Path) -> None:
    truncated = tmp_path / "pyvisa_run.json"
    truncated.write_bytes(RETAINED_RUN.read_bytes()[:100])
    with pytest.raises(ValueError):
        PyvisaAdapter().parse(truncated)


# --- Local SCPI server behind a raw socket (no PyVISA needed) ---------------


def test_scpi_server_answers_predeclared_replies() -> None:
    with ScpiServer() as server:
        assert server.port is not None
        with socket.create_connection(("127.0.0.1", server.port), timeout=5) as conn:
            f = conn.makefile("rwb", buffering=0)
            f.write(b"*IDN?\n")
            assert f.readline().decode().strip() == EXPECTED_IDN
            f.write(b"MEAS:VOLT?\n")
            assert f.readline().decode().strip() == f"{EXPECTED_VOLT_V:.6f}"
            f.write(b"MEAS:VOLT:DC?\n")
            assert f.readline().decode().strip() == ",".join(
                f"{v:.1f}" for v in EXPECTED_DC_LIST
            )
            f.write(b"UNKNOWN?\n")
            assert f.readline().decode().strip() == "0"


# --- Execute path behind stub pyvisa / pyvisa_py packages (C4 mechanics) -----


_STUB_PYVISA_PY_HIGHLEVEL = '''"""Test stub: pyvisa_py backend identity only."""


class PyVisaLibrary:
    """Stand-in for pyvisa_py.highlevel.PyVisaLibrary."""
'''


_STUB_PYVISA = '''"""Test stub: minimal pyvisa frontend backed by real sockets."""

import socket


class VisaIOError(Exception):
    def __init__(self, error_code):
        super().__init__(f"VI_ERROR_INV_RSRC_NAME ({error_code})")
        self.error_code = error_code


class _Errors:
    VisaIOError = VisaIOError


errors = _Errors()


class _FakeResource:
    def __init__(self, host, port):
        self._sock = socket.create_connection((host, port), timeout=5)
        self._buf = b""
        self.timeout = 5000
        self.read_termination = "\\n"
        self.write_termination = "\\n"

    def query(self, cmd):
        self._sock.sendall((cmd + "\\n").encode("ascii"))
        return self.read().strip()

    def query_ascii_values(self, cmd):
        return [float(v) for v in self.query(cmd).split(",")]

    def write(self, cmd):
        self._sock.sendall((cmd + "\\n").encode("ascii"))

    def read(self):
        while b"\\n" not in self._buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                break
            self._buf += chunk
        line, self._buf = self._buf.split(b"\\n", 1)
        return line.decode("ascii")

    def close(self):
        self._sock.close()


class _FakeResourceManager:
    def __init__(self, backend="@py"):
        import pyvisa_py.highlevel as highlevel

        self.visalib = highlevel.PyVisaLibrary()

    def resource_info(self, name):
        import pyvisa as _pyvisa

        return _pyvisa.ResourceInfo(name)

    def open_resource(self, name):
        if name.startswith("FOO::"):
            raise VisaIOError(-1073807342)
        parts = name.split("::")
        return _FakeResource(parts[1], int(parts[2]))

    def close(self):
        pass


class _InterfaceType:
    def __init__(self, value):
        self.value = value


class ResourceInfo:
    """Stand-in for pyvisa.ResourceInfo: parse + canonicalise the name."""

    _TABLE = {
        "TCPIP::127.0.0.1::5000::SOCKET": (
            6, "SOCKET", "TCPIP0::127.0.0.1::5000::SOCKET"),
        "GPIB::1::INSTR": (1, "INSTR", "GPIB0::1::INSTR"),
        "USB::0x1234::0x5678::SN1::INSTR": (
            7, "INSTR", "USB0::0x1234::0x5678::SN1::0::INSTR"),
    }

    def __init__(self, name):
        parsed = self._TABLE.get(name)
        if parsed is None:
            self.interface_type = _InterfaceType(-1)
            self.resource_class = None
            self.resource_name = None
        else:
            self.interface_type = _InterfaceType(parsed[0])
            self.resource_class = parsed[1]
            self.resource_name = parsed[2]
        self.interface_board_number = 0
        self.alias = None


def ResourceManager(backend="@py"):
    return _FakeResourceManager(backend)


__version__ = "1.16.2"
'''


def _stub_pyvisa(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Install stub ``pyvisa`` / ``pyvisa_py`` packages exposing only the probe surface."""

    _neutralize_discovery(tmp_path, monkeypatch)
    backend = tmp_path / "pyvisa_py"
    backend.mkdir()
    backend.joinpath("__init__.py").write_text(
        '__version__ = "0.8.1"\n', encoding="utf-8"
    )
    backend.joinpath("highlevel.py").write_text(
        _STUB_PYVISA_PY_HIGHLEVEL, encoding="utf-8"
    )
    frontend = tmp_path / "pyvisa"
    frontend.mkdir()
    frontend.joinpath("__init__.py").write_text(_STUB_PYVISA, encoding="utf-8")
    # No syspath_prepend here: _neutralize_discovery already set sys.path to
    # exactly [tmp_path]; prepending the same entry would poison monkeypatch
    # teardown (see its docstring) and break later tests' lazy imports.


def test_execute_with_stub_pyvisa_probes_back_truth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_pyvisa(tmp_path, monkeypatch)
    adapter = PyvisaAdapter()
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["default_backend_module"] == "pyvisa_py.highlevel"
    assert result.extracted_quantities["default_backend_class"] == "PyVisaLibrary"
    assert result.extracted_quantities["resource_info_pass"] is True
    assert result.extracted_quantities["idn"] == EXPECTED_IDN
    assert result.extracted_quantities["volt_v"] == pytest.approx(
        EXPECTED_VOLT_V, rel=1e-9
    )
    assert result.extracted_quantities["volt_rel_error"] == pytest.approx(0.0, abs=1e-9)
    assert tuple(result.extracted_quantities["dc_list"]) == EXPECTED_DC_LIST
    assert result.extracted_quantities["write_read_matches_query"] is True
    assert result.extracted_quantities["timeout_ms"] == EXPECTED_TIMEOUT_MS
    assert result.extracted_quantities["error_code"] == EXPECTED_ERROR_CODE
    assert result.return_code == 0
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert result.readiness_level == 4
    assert result.evidence_stage == "compared"
    assert (tmp_path / "probe-run" / "pyvisa_run.json").is_file()
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity"].startswith("pyvisa frontend API probe")
    reparsed = adapter.parse(tmp_path / "probe-run" / "pyvisa_run.json")
    assert reparsed.all_gates_pass is True


def test_execute_uses_env_var_isolated_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The TEXTLAYOUT_PYVISA path override selects the frontend used.

    The stub packages live in an isolated directory that is NOT on
    sys.path; only the env var points at it. The adapter must find the
    install through the env var, import the stub frontend from that
    directory, and execute the probe against it.
    """

    _neutralize_discovery(tmp_path, monkeypatch)
    isolated = tmp_path / "isolated"
    backend = isolated / "pyvisa_py"
    backend.mkdir(parents=True)
    backend.joinpath("__init__.py").write_text(
        '__version__ = "0.8.1"\n', encoding="utf-8"
    )
    backend.joinpath("highlevel.py").write_text(
        _STUB_PYVISA_PY_HIGHLEVEL, encoding="utf-8"
    )
    frontend = isolated / "pyvisa"
    frontend.mkdir()
    frontend.joinpath("__init__.py").write_text(_STUB_PYVISA, encoding="utf-8")
    monkeypatch.setenv(PYVISA_ENV_VAR, str(isolated))
    adapter = PyvisaAdapter()
    assert adapter.discover() == str(frontend)
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["default_backend_module"] == "pyvisa_py.highlevel"
    assert result.extracted_quantities["idn"] == EXPECTED_IDN
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"


# --- Live execution against the real pinned PyVISA (C3/C4/C5) ----------------


@pytest.mark.skipif(
    os.environ.get("TEXTLAYOUT_LAB_MEASUREMENT_LIVE", "") != "1",
    reason=(
        "live lab-measurement install test runs only with "
        "TEXTLAYOUT_LAB_MEASUREMENT_LIVE=1; the full recipe is recorded in "
        "docs/integrations/plugins/024-pyvisa.json; the real execution "
        "evidence is the local run in "
        "docs/progress/evidence/2026-12-07-223652/"
    ),
)
def test_live_adapter_execution_with_real_pyvisa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """Install the pinned PyVISA 1.16.2 + PyVISA-py 0.8.1 isolated, then run the adapter.

    Skips (never fails) when the network, pip, or a probe dependency is
    unavailable, so an offline runner cannot turn an optional-tool test red.
    """

    target = tmp_path / "site-packages"
    target.mkdir()
    pip_tmp = tmp_path / "pip-tmp"
    pip_tmp.mkdir()
    env = {**os.environ, "TMPDIR": str(pip_tmp)}
    installs = [
        [sys.executable, "-m", "pip", "install", "--target", str(target),
         "pyvisa==1.16.2", "pyvisa-py==0.8.1"],
    ]
    for command in installs:
        installed = subprocess.run(
            command, capture_output=True, text=True, timeout=900, check=False, env=env
        )
        if installed.returncode != 0:
            pytest.skip(f"pip install failed; network unavailable? {installed.stderr[-500:]}")
    # The deterministic tests above import stub pyvisa / pyvisa_py modules
    # that stay cached in sys.modules after their monkeypatch teardown, so
    # purge both package trees before importing: prepending the real
    # install directory would not replace the cached stubs, and the live
    # probe would pass against the stubs without exercising the frontend.
    _purge_pyvisa_modules_after_live()
    request.addfinalizer(_purge_pyvisa_modules_after_live)
    monkeypatch.syspath_prepend(str(target))
    try:
        import pyvisa  # noqa: F401 - frontend required
        import pyvisa_py  # noqa: F401 - backend required
    except ImportError as exc:
        pytest.skip(f"probe dependency unavailable after install: {exc}")
    assert str(pyvisa.__file__).startswith(str(target))
    assert str(pyvisa_py.__file__).startswith(str(target))
    adapter = PyvisaAdapter()
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"


def _purge_pyvisa_modules_after_live() -> None:
    for name in [
        n
        for n in sys.modules
        if n == "pyvisa" or n.startswith("pyvisa.")
        or n == "pyvisa_py" or n.startswith("pyvisa_py.")
    ]:
        sys.modules.pop(name, None)
