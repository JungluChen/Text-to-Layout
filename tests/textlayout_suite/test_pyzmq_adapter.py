"""PyZMQ typed adapter: absent-tool honesty, REQ/REP execution, reference.

The deterministic tests run without PyZMQ installed: they exercise the
missing-module path, the analytic notch reference, the stdlib payload
re-reader on the retained real payload, and the adapter's run path
behind a fake ``zmq`` module implementing inproc REQ/REP multipart
semantics with thread-safe queues. The live test runs the adapter
against the real pinned PyZMQ 27.3.0; it skips (never fails) when the
pinned package is absent (CI's lockfile carries pyzmq 27.1.0 as a
transitive dependency, so the exact-version gate skips there).
"""

from __future__ import annotations

import copy
import hashlib
import importlib.machinery
import json
import queue
import struct
import sys
import threading
import types
from pathlib import Path
from typing import Any, TypedDict

import pytest

from textlayout.integrations import load_targets
from textlayout.integrations.inventory import (
    FOUND,
    MISSING,
    ToolProbeSpec,
    load_probe_specs,
    probe_target,
)
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult
from textlayout.solvers.pyzmq_adapter import (
    ANALYTIC_S21_DB,
    ECHO_SHA256,
    ECHO_SUM,
    ECHO_VALUES,
    FREQUENCIES_GHZ,
    LIBZMQ_VERSION,
    PAYLOAD_FILE,
    PYZMQ_ENV_VAR,
    PYZMQ_PIN,
    PYZMQ_VERSION,
    PYZMQ_WHEEL_SHA256,
    PyZmqAdapter,
    PyZmqInput,
    analytic_s21_db,
    assess_pyzmq_run,
    default_input,
    discover_pyzmq,
    echo_payload_sha256,
    gate_results,
    parse_payload_file,
    pyzmq_available,
    pyzmq_version,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-12-113414"
RETAINED_RUN = EVIDENCE_DIR / "pyzmq_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "pyzmq_smoke_input.json"
RETAINED_PAYLOAD = EVIDENCE_DIR / PAYLOAD_FILE

REAL_PAYLOAD_SHA256 = "346cc015a7cdc0b1a4b6d31ad611f50293fd905525892cfca7e268a90df165e4"
REAL_ECHO_SHA256 = "d6f9fed31f14ca4c8015422f6f93c431b66710dee165a4aebb712507977e2048"


class _SpecKwargs(TypedDict):
    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="PyZmqProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _neutralize_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PYZMQ_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "zmq", None)


# --- Fake zmq module (inproc REQ/REP multipart over queues) -----------------


class _FakeSocket:
    def __init__(self, kind: int, registry: dict[str, Any], wrong: bool) -> None:
        self.kind = kind
        self.registry = registry
        self.wrong = wrong
        self.endpoint: str | None = None
        self.inbox: queue.Queue[list[bytes]] = queue.Queue()
        self.peer: _FakeSocket | None = None

    def bind(self, endpoint: str) -> None:
        self.endpoint = endpoint
        self.registry[endpoint] = self

    def connect(self, endpoint: str) -> None:
        self.endpoint = endpoint
        server = self.registry.get(endpoint)
        # The REP socket binds in its thread; wait briefly for it.
        for _ in range(200):
            if server is not None:
                break
            threading.Event().wait(0.005)
            server = self.registry.get(endpoint)
        if server is None:
            raise RuntimeError(f"no fake server bound at {endpoint}")
        self.peer = server
        server.peer = self

    def setsockopt(self, option: int, value: int) -> None:
        return None

    def send_multipart(self, frames: list[bytes]) -> None:
        if self.peer is None:
            raise RuntimeError("fake socket not connected")
        if self.wrong and frames[1] == b"echo-reply":
            (value,) = struct.unpack("<q", frames[2])
            frames = [frames[0], frames[1], struct.pack("<q", value + 1)]
        self.peer.inbox.put(list(frames))

    def recv_multipart(self) -> list[bytes]:
        return self.inbox.get(timeout=10)

    def close(self) -> None:
        return None


class _FakeContext:
    def __init__(self, wrong: bool = False) -> None:
        self.registry: dict[str, Any] = {}
        self.wrong = wrong

    def socket(self, kind: int) -> _FakeSocket:
        return _FakeSocket(kind, self.registry, self.wrong)

    def term(self) -> None:
        return None


def _install_fake_zmq(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, wrong: bool = False
) -> types.ModuleType:
    pkg_dir = tmp_path / "zmq"
    pkg_dir.mkdir(exist_ok=True)
    pkg_init = pkg_dir / "__init__.py"
    pkg_init.write_text('"""Fake zmq package."""\n', encoding="utf-8")
    monkeypatch.setattr(sys, "path", list(sys.path))

    fake = types.ModuleType("zmq")
    fake.__version__ = PYZMQ_VERSION
    fake.__spec__ = importlib.machinery.ModuleSpec("zmq", loader=None, origin=str(pkg_init))
    fake.__path__ = [str(pkg_dir)]
    fake.REQ = 3
    fake.REP = 4
    fake.RCVTIMEO = 27
    fake.LINGER = 17
    fake.Context = lambda: _FakeContext(wrong=wrong)
    fake.zmq_version = lambda: LIBZMQ_VERSION
    monkeypatch.setitem(sys.modules, "zmq", fake)
    monkeypatch.delenv(PYZMQ_ENV_VAR, raising=False)
    return fake


# --- Probe registration -----------------------------------------------------


def test_probe_spec_for_pyzmq_is_a_python_only_probe() -> None:
    spec = load_probe_specs()[90]
    assert spec.modules == ("zmq",)
    assert spec.executables == ()
    assert spec.kind == "python"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 90)
    spec = ToolProbeSpec(target_id=90, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_zmq(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 90)
    probe = probe_target(target, load_probe_specs()[90], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None and probe.path.endswith("__init__.py")


# --- Adapter shape and absent-module honesty --------------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = PyZmqAdapter()
    assert adapter.name == "pyzmq"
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


def test_absent_pyzmq_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(monkeypatch)
    assert discover_pyzmq() is None
    assert pyzmq_version() is None
    assert pyzmq_available() is False
    adapter = PyZmqAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert (tmp_path / "probe-run" / "pyzmq_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_pyzmq_version"] == PYZMQ_VERSION
    assert evidence["wheel_sha256"] == PYZMQ_WHEEL_SHA256
    assert evidence["source_pin"] == PYZMQ_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = PyZmqAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _neutralize_discovery(monkeypatch)
    orphan = SimulationResult(status="prepared", solver="pyzmq", readiness_level=2, reason="no dir")
    result = PyZmqAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


def test_execute_rejects_tampered_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_zmq(monkeypatch, tmp_path)
    adapter = PyZmqAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    payload = json.loads(Path(prepared.artifacts["input"]).read_text())
    payload["echo_sum"] = 1
    Path(prepared.artifacts["input"]).write_text(json.dumps(payload))
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "not the fixed smoke case" in result.reason


# --- Exact analytic reference (no PyZMQ needed) ------------------------------


def test_exact_reference_matches_predeclared_values() -> None:
    assert len(FREQUENCIES_GHZ) == 21
    assert FREQUENCIES_GHZ[10] == 6.0
    assert abs(analytic_s21_db(6.0) - (-20.0)) <= 1e-12
    assert ANALYTIC_S21_DB[10] == min(ANALYTIC_S21_DB)
    assert ECHO_SUM == 328350
    assert ECHO_SHA256 == REAL_ECHO_SHA256
    assert echo_payload_sha256(list(ECHO_VALUES)) == REAL_ECHO_SHA256


def test_retained_input_parses_as_default_input() -> None:
    retained = PyZmqInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert retained == default_input()


def test_payload_parser_reads_retained_payload() -> None:
    data = RETAINED_PAYLOAD.read_bytes()
    assert hashlib.sha256(data).hexdigest() == REAL_PAYLOAD_SHA256
    assert len(data) == 1136
    frequencies, s21_db, echo_values = parse_payload_file(data)
    assert frequencies == list(FREQUENCIES_GHZ)
    # Platform libm may differ in the last ULP from the Linux
    # retained payload; compare within the 1e-12 dB gate.
    assert max(abs(a - b) for a, b in zip(s21_db, ANALYTIC_S21_DB)) <= 1e-12
    assert echo_values == list(ECHO_VALUES)
    assert sum(echo_values) == 328350


def test_payload_parser_rejects_truncated() -> None:
    with pytest.raises(ValueError):
        parse_payload_file(RETAINED_PAYLOAD.read_bytes()[:100])


def test_gate_results_match_real_run() -> None:
    run = json.loads(RETAINED_RUN.read_text())
    gates = gate_results(
        version=PYZMQ_VERSION,
        libzmq_version=LIBZMQ_VERSION,
        frequencies=[float(f) for f in run["frequencies_ghz"]],
        s21_db=[float(v) for v in run["s21_db"]],
        echo_values=[int(v) for v in run["echo_values"]],
        frame_counts_ok=True,
    )
    assert len(gates) == 12
    assert all(gates.values())
    assert gates == run["gates"]


# --- Fake-module execute path ------------------------------------------------


def test_fake_zmq_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_zmq(monkeypatch, tmp_path)
    adapter = PyZmqAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["echo_sum"] == 328350
    assert result.extracted_quantities["max_abs_s21_error_db"] == 0.0
    # Payload sha256 is libm-dependent in the last ULP; the echo
    # sha256 (integers) is exact on every platform.
    assert result.extracted_quantities["echo_sha256"] == REAL_ECHO_SHA256
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity_evidence"]["extracted_value"] == 328350.0


def test_fake_zmq_wrong_echo_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_zmq(monkeypatch, tmp_path, wrong=True)
    adapter = PyZmqAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is False
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Retained evidence and tamper controls -----------------------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = PyZmqAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.echo_sum == 328350
    assert assessment.s21_min_index == 10
    # Platform libm may differ in the last ULP from the retained
    # Linux record; compare against the 1e-12 dB gate (Codex P2).
    assert assessment.max_abs_s21_error_db <= 1e-12
    assert len(assessment.gates) == 12


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(all_gates_pass=False),
        lambda r: r["s21_db"].__setitem__(10, -3.0),
        lambda r: r["echo_values"].__setitem__(99, 1),
        lambda r: r.update(echo_sum=1),
        lambda r: r["echo_values"].__setitem__(99, 9801.9),
        lambda r: r.update(echo_sum=328350.9),
        lambda r: r.update(max_abs_s21_error_db="NaN"),
        lambda r: r["s21_db"].__setitem__(0, "Infinity"),
        lambda r: r.update(libzmq_version="0.0.0"),
        lambda r: r.update(schema="textlayout.other.v1"),
    ],
)
def test_assess_rejects_tampered_record(mutate: Any) -> None:
    run = copy.deepcopy(json.loads(RETAINED_RUN.read_text()))
    mutate(run)
    with pytest.raises(ValueError):
        assess_pyzmq_run(run)


def test_verify_rejects_deleted_payload_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_zmq(monkeypatch, tmp_path)
    adapter = PyZmqAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True
    Path(result.artifacts["payload"]).unlink()
    assert adapter.verify(result) is False


def test_verify_rejects_replaced_payload_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_zmq(monkeypatch, tmp_path)
    adapter = PyZmqAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    Path(result.artifacts["payload"]).write_bytes(b"\0" * 1136)
    assert adapter.verify(result) is False


# --- Live pinned PyZMQ --------------------------------------------------------


def test_live_pyzmq_run(tmp_path: Path) -> None:
    if not pyzmq_available():
        pytest.skip("pinned PyZMQ 27.3.0 not installed")
    adapter = PyZmqAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["echo_sum"] == 328350
    # Payload sha256 is libm-dependent in the last ULP; the echo
    # sha256 (integers) is exact on every platform.
    assert result.extracted_quantities["echo_sha256"] == REAL_ECHO_SHA256
    assert adapter.verify(result) is True


def test_selected_installation_is_promoted_on_sys_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex P2: switching selections must import the selected copy.

    Two fake installations with different versions; selecting B, then
    A, then B again must report B/A/B -- the selected parent is
    promoted to the front of sys.path even when already present
    behind the competing installation.
    """

    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.delitem(sys.modules, "zmq", raising=False)
    roots = []
    for label, version in (("a", "0.0.1"), ("b", PYZMQ_VERSION)):
        root = tmp_path / label
        package = root / "zmq"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
        roots.append(root)
    # Competing installation A sits ahead of B on sys.path.
    sys.path.insert(0, str(roots[1]))
    sys.path.insert(0, str(roots[0]))
    try:
        assert pyzmq_version(str(roots[1])) == PYZMQ_VERSION
        assert pyzmq_version(str(roots[0])) == "0.0.1"
        assert pyzmq_version(str(roots[1])) == PYZMQ_VERSION
    finally:
        sys.modules.pop("zmq", None)
