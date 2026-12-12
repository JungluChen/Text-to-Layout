"""PyVISA-py typed adapter: absent-tool honesty, backend probe, reference.

The deterministic tests run without PyVISA or PyVISA-py installed: they
exercise the missing-package path, the strict run-record parser on the
retained real backend-probe output, the local SCPI server behind a raw
socket, and the adapter's execute path behind stub ``pyvisa`` /
``pyvisa_py`` packages that implement only the backend-identity and
SOCKET-transport surface. The live test installs the real pinned
PyVISA 1.16.2 + PyVISA-py 0.8.1 in an isolated target directory and
runs the adapter against them; it runs only with
TEXTLAYOUT_LAB_MEASUREMENT_LIVE=1 and skips (never fails) when the
network, pip, or a probe dependency is unavailable.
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
from textlayout.solvers.pyvisa_py_adapter import (
    EXPECTED_CURRENT_A,
    EXPECTED_ERROR,
    EXPECTED_IDN,
    PYVISA_PY_ENV_VAR,
    PYVISA_PY_VERSION,
    PYVISA_VERSION,
    PyvisaPyAdapter,
    ScpiServer,
    assess_pyvisa_py_run,
    discover_pyvisa_py,
    pyvisa_py_available,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_RUN = ROOT / "docs/progress/evidence/2026-12-07-200001/pyvisa_py_run.json"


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
    """Remove every ambient PyVISA-py discovery surface for hermetic absent tests.

    Never call ``monkeypatch.syspath_prepend`` on the same ``monkeypatch``
    after this: ``setattr`` restores ``sys.path`` in ``undo()`` *before* the
    ``_savesyspath`` snapshot (taken after this replacement) is written back,
    so the combination leaves ``sys.path == [tmp_path]`` for the rest of the
    session and breaks every later lazy import. ``sys.path`` is already
    exactly ``[tmp_path]`` here, so no prepend is needed.
    """

    monkeypatch.delenv(PYVISA_PY_ENV_VAR, raising=False)
    monkeypatch.setattr(sys, "path", [str(tmp_path)])
    _purge_pyvisa_modules(monkeypatch)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``PyvisaPyAdapter.prepare`` (TypedDict so ``**`` unpacking type-checks under strict mypy)."""

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="PyvisaPyProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_pyvisa_py_is_a_module_probe() -> None:
    spec = load_probe_specs()[25]
    assert spec.modules == ("pyvisa_py",)
    assert spec.env_var == PYVISA_PY_ENV_VAR
    assert spec.kind == "python"
    assert not spec.executables


def test_probe_reports_missing_without_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 25)
    probe = probe_target(target, load_probe_specs()[25])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_stub_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    package = tmp_path / "pyvisa_py"
    package.mkdir()
    package.joinpath("__init__.py").write_text(
        f'__version__ = "{PYVISA_PY_VERSION}"\n', encoding="utf-8"
    )
    # No syspath_prepend here: _neutralize_discovery already set sys.path to
    # exactly [tmp_path]; prepending the same entry would poison monkeypatch
    # teardown (see its docstring) and break later tests' lazy imports.
    target = next(t for t in load_targets() if t.id == 25)
    probe = probe_target(target, load_probe_specs()[25], import_modules=True)
    assert probe.status == FOUND
    assert probe.version == PYVISA_PY_VERSION
    assert probe.path == str(package / "__init__.py")


# --- Adapter shape and absent-package honesty (C1) ---------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = PyvisaPyAdapter()
    assert adapter.name == "pyvisa-py"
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
    assert discover_pyvisa_py() is None
    assert pyvisa_py_available() is False
    adapter = PyvisaPyAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "pyvisa-py"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "pyvisa_py_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_pyvisa_py_version"] == PYVISA_PY_VERSION
    assert evidence["required_pyvisa_version"] == PYVISA_VERSION


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = PyvisaPyAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="pyvisa-py", readiness_level=2, reason="no dir"
    )
    result = PyvisaPyAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Strict parsing of the retained real backend-probe output (C4/C5) --------


def test_parse_retained_run_matches_truth() -> None:
    assessment = PyvisaPyAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.backend_module == "pyvisa_py.highlevel"
    assert assessment.backend_class == "PyVisaLibrary"
    assert assessment.idn == EXPECTED_IDN
    assert assessment.current_a == pytest.approx(EXPECTED_CURRENT_A, rel=1e-9)
    assert assessment.error_queue == EXPECTED_ERROR
    assert assessment.current_rel_error == pytest.approx(0.0, abs=1e-9)
    assert assessment.negative_control_raised is True


def test_parse_tampered_run_is_a_mismatch_not_a_pass(tmp_path: Path) -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    record["measured"]["idn"] = "ACME,OTHER,SN999,9.9"
    tampered = tmp_path / "pyvisa_py_run.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    assessment = assess_pyvisa_py_run(json.loads(tampered.read_bytes()))
    assert assessment.all_gates_pass is False
    assert assessment.idn == "ACME,OTHER,SN999,9.9"


def test_parse_tampered_current_with_stale_zero_error_is_rejected(
    tmp_path: Path,
) -> None:
    """A tampered current must fail even when its stored error still says 0.0.

    The parser recomputes the relative error from the recorded current
    and the predeclared truth; trusting the stored residual would let a
    record with current_a 1.0 A and current_rel_error 0.0 pass.
    """

    record = json.loads(RETAINED_RUN.read_bytes())
    record["measured"]["current_a"] = 1.0
    record["measured"]["current_rel_error"] = 0.0
    tampered = tmp_path / "pyvisa_py_run.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    assessment = assess_pyvisa_py_run(json.loads(tampered.read_bytes()))
    assert assessment.all_gates_pass is False
    assert assessment.current_a == pytest.approx(1.0)
    assert assessment.current_rel_error == pytest.approx(
        (1.0 - EXPECTED_CURRENT_A) / EXPECTED_CURRENT_A
    )


def test_parse_string_boolean_negative_control_is_rejected() -> None:
    """Codex P2 (#125): "false" string must not coerce to True."""

    record = json.loads(RETAINED_RUN.read_bytes())
    record["measured"]["negative_control_raised"] = "false"
    assessment = assess_pyvisa_py_run(record)
    assert assessment.negative_control_raised is False
    assert assessment.all_gates_pass is False


def test_execute_rejects_nondefault_input(tmp_path: Path) -> None:
    adapter = PyvisaPyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    payload = json.loads(Path(prepared.artifacts["input"]).read_bytes())
    payload["expected_current_a"] = 9.9
    Path(prepared.artifacts["input"]).write_text(json.dumps(payload), encoding="utf-8")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "fixed smoke case" in result.reason
    assert result.physics_verified is False


def test_parse_truncated_output_raises(tmp_path: Path) -> None:
    truncated = tmp_path / "pyvisa_py_run.json"
    truncated.write_bytes(RETAINED_RUN.read_bytes()[:100])
    with pytest.raises(ValueError):
        PyvisaPyAdapter().parse(truncated)


# --- Local SCPI server behind a raw socket (no PyVISA needed) ---------------


def test_scpi_server_answers_predeclared_replies() -> None:
    with ScpiServer() as server:
        assert server.port is not None
        with socket.create_connection(("127.0.0.1", server.port), timeout=5) as conn:
            f = conn.makefile("rwb", buffering=0)
            f.write(b"*IDN?\n")
            assert f.readline().decode().strip() == EXPECTED_IDN
            f.write(b"MEAS:CURR?\n")
            assert f.readline().decode().strip() == f"{EXPECTED_CURRENT_A:.6f}"
            f.write(b"SYST:ERR?\n")
            assert f.readline().decode().strip() == EXPECTED_ERROR
            f.write(b"UNKNOWN?\n")
            assert f.readline().decode().strip() == "0"


# --- Execute path behind stub pyvisa / pyvisa_py packages (C4 mechanics) -----


_STUB_PYVISA_PY_HIGHLEVEL = '''"""Test stub: pyvisa_py backend identity only."""


class PyVisaLibrary:
    """Stand-in for pyvisa_py.highlevel.PyVisaLibrary."""
'''


_STUB_PYVISA = '''"""Test stub: minimal pyvisa frontend backed by real sockets."""

import socket


class _FakeResource:
    def __init__(self, host, port):
        self._sock = socket.create_connection((host, port), timeout=5)
        self._buf = b""
        self.timeout = 5000
        self.read_termination = "\\n"
        self.write_termination = "\\n"

    def query(self, cmd):
        self._sock.sendall((cmd + "\\n").encode("ascii"))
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

    def open_resource(self, name):
        if name.startswith("FOO::"):
            raise ValueError(f"Invalid resource name: {name}")
        parts = name.split("::")
        return _FakeResource(parts[1], int(parts[2]))

    def close(self):
        pass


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
        f'__version__ = "{PYVISA_PY_VERSION}"\n', encoding="utf-8"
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
    adapter = PyvisaPyAdapter()
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["backend_module"] == "pyvisa_py.highlevel"
    assert result.extracted_quantities["backend_class"] == "PyVisaLibrary"
    assert result.extracted_quantities["idn"] == EXPECTED_IDN
    assert result.extracted_quantities["current_a"] == pytest.approx(
        EXPECTED_CURRENT_A, rel=1e-9
    )
    assert result.extracted_quantities["current_rel_error"] == pytest.approx(0.0, abs=1e-9)
    assert result.extracted_quantities["negative_control_raised"] is True
    assert result.return_code == 0
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert result.readiness_level == 4
    assert result.evidence_stage == "compared"
    assert (tmp_path / "probe-run" / "pyvisa_py_run.json").is_file()
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity"].startswith("pyvisa-py backend SOCKET session")
    reparsed = adapter.parse(tmp_path / "probe-run" / "pyvisa_py_run.json")
    assert reparsed.all_gates_pass is True


def test_execute_uses_env_var_isolated_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The TEXTLAYOUT_PYVISA_PY path override selects the backend used.

    The stub packages live in an isolated directory that is NOT on
    sys.path; only the env var points at it. The adapter must find the
    install through the env var, import the stub backend from that
    directory, and execute the probe against it.
    """

    _neutralize_discovery(tmp_path, monkeypatch)
    isolated = tmp_path / "isolated"
    backend = isolated / "pyvisa_py"
    backend.mkdir(parents=True)
    backend.joinpath("__init__.py").write_text(
        f'__version__ = "{PYVISA_PY_VERSION}"\n', encoding="utf-8"
    )
    backend.joinpath("highlevel.py").write_text(
        _STUB_PYVISA_PY_HIGHLEVEL, encoding="utf-8"
    )
    frontend = isolated / "pyvisa"
    frontend.mkdir()
    frontend.joinpath("__init__.py").write_text(_STUB_PYVISA, encoding="utf-8")
    monkeypatch.setenv(PYVISA_PY_ENV_VAR, str(isolated))
    adapter = PyvisaPyAdapter()
    assert adapter.discover() == str(backend)
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["backend_module"] == "pyvisa_py.highlevel"
    assert result.extracted_quantities["idn"] == EXPECTED_IDN
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"


# --- Live execution against the real pinned PyVISA-py (C3/C4/C5) -------------


@pytest.mark.skipif(
    os.environ.get("TEXTLAYOUT_LAB_MEASUREMENT_LIVE", "") != "1",
    reason=(
        "live lab-measurement install test runs only with "
        "TEXTLAYOUT_LAB_MEASUREMENT_LIVE=1; the full recipe is recorded in "
        "docs/integrations/plugins/025-pyvisa-py.json; the real execution "
        "evidence is the local run in "
        "docs/progress/evidence/2026-12-07-200001/"
    ),
)
def test_live_adapter_execution_with_real_pyvisa_py(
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
    # probe would pass against the stubs without exercising the backend.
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
    adapter = PyvisaPyAdapter()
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
