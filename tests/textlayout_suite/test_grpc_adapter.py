"""gRPC typed adapter: absent-tool honesty, RPC execution, reference.

The deterministic tests run without grpcio installed: they exercise
the missing-module path, the analytic notch reference, the stdlib
payload re-reader on the retained real payload, and the adapter's
run path behind a fake ``grpc`` module implementing generic-handler
unary-unary semantics synchronously. The live test runs the adapter
against the real pinned grpcio 1.86.0 over a unix socket; it skips
(never fails) when the pinned package is absent (grpcio is not a
project extra, so CI skips it).
"""

from __future__ import annotations

import copy
import hashlib
import importlib.machinery
import json
import os
import struct
import sys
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
from textlayout.solvers.grpc_adapter import (
    ANALYTIC_S21_DB,
    ECHO_SHA256,
    ECHO_SUM,
    ECHO_VALUES,
    FREQUENCIES_GHZ,
    GRPC_ENV_VAR,
    GRPC_PIN,
    GRPC_VERSION,
    GRPC_WHEEL_SHA256,
    PAYLOAD_FILE,
    GrpcAdapter,
    GrpcInput,
    analytic_s21_db,
    assess_grpc_run,
    default_input,
    discover_grpc,
    echo_payload_sha256,
    gate_results,
    grpc_available,
    grpc_version,
    parse_payload_file,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-12-113614"
RETAINED_RUN = EVIDENCE_DIR / "grpc_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "grpc_smoke_input.json"
RETAINED_PAYLOAD = EVIDENCE_DIR / PAYLOAD_FILE

REAL_PAYLOAD_SHA256 = "346cc015a7cdc0b1a4b6d31ad611f50293fd905525892cfca7e268a90df165e4"
REAL_ECHO_SHA256 = "d6f9fed31f14ca4c8015422f6f93c431b66710dee165a4aebb712507977e2048"


class _SpecKwargs(TypedDict):
    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="GrpcProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _neutralize_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(GRPC_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "grpc", None)


# --- Fake grpc module (generic-handler unary-unary, synchronous) ------------


class _FakeRpcError(Exception):
    def code(self) -> str:
        return "StatusCode.UNIMPLEMENTED"


class _FakeContext:
    def __init__(self) -> None:
        self.trailing: tuple[tuple[str, str], ...] = ()

    def set_trailing_metadata(self, metadata: Any) -> None:
        self.trailing = tuple(metadata)


class _FakeCall:
    def __init__(self, trailing: tuple[tuple[str, str], ...]) -> None:
        self._trailing = trailing

    def trailing_metadata(self) -> tuple[tuple[str, str], ...]:
        return self._trailing


class _FakeMultiCallable:
    def __init__(self, handler: Any, wrong: bool) -> None:
        self.handler = handler
        self.wrong = wrong

    def _invoke(self, request: bytes) -> tuple[bytes, _FakeCall]:
        if self.handler is None:
            raise _FakeRpcError("unknown method")
        context = _FakeContext()
        response = self.handler(request, context)
        if self.wrong and len(request) == 8:  # Echo: corrupt the reply
            (value,) = struct.unpack("<q", response)
            response = struct.pack("<q", value + 1)
        return response, _FakeCall(context.trailing)

    def __call__(self, request: bytes, timeout: float | None = None) -> bytes:
        return self._invoke(request)[0]

    def with_call(self, request: bytes, timeout: float | None = None) -> tuple[bytes, _FakeCall]:
        return self._invoke(request)


class _FakeChannel:
    def __init__(self, registry: dict[str, Any], wrong: bool) -> None:
        self.registry = registry
        self.wrong = wrong

    def unary_unary(self, path: str) -> _FakeMultiCallable:
        # path is /service/Method; registry maps service -> {method: fn}
        _, service, method = path.split("/", 2)
        handler = self.registry.get(service, {}).get(method)
        return _FakeMultiCallable(handler, self.wrong)

    def close(self) -> None:
        return None


class _FakeServer:
    def __init__(self, registry: dict[str, Any]) -> None:
        self.registry = registry

    def add_generic_rpc_handlers(self, handlers: Any) -> None:
        for service, methods in handlers:
            self.registry[service] = methods

    def add_insecure_port(self, address: str) -> int:
        return 1

    def start(self) -> None:
        return None

    def stop(self, grace: float | None = None) -> None:
        return None


def _install_fake_grpc(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, wrong: bool = False
) -> types.ModuleType:
    pkg_dir = tmp_path / "grpc"
    pkg_dir.mkdir(exist_ok=True)
    pkg_init = pkg_dir / "__init__.py"
    pkg_init.write_text('"""Fake grpc package."""\n', encoding="utf-8")
    monkeypatch.setattr(sys, "path", list(sys.path))

    registry: dict[str, Any] = {}
    fake = types.ModuleType("grpc")
    fake.__version__ = GRPC_VERSION
    fake.__spec__ = importlib.machinery.ModuleSpec("grpc", loader=None, origin=str(pkg_init))
    fake.__path__ = [str(pkg_dir)]
    fake.server = lambda executor: _FakeServer(registry)
    fake.insecure_channel = lambda address, options=None: _FakeChannel(registry, wrong)
    fake.method_handlers_generic_handler = lambda service, methods: (
        service,
        methods,
    )
    fake.unary_unary_rpc_method_handler = lambda fn: fn
    monkeypatch.setitem(sys.modules, "grpc", fake)
    monkeypatch.delenv(GRPC_ENV_VAR, raising=False)
    return fake


# --- Probe registration -----------------------------------------------------


def test_probe_spec_for_grpc_is_a_python_only_probe() -> None:
    spec = load_probe_specs()[89]
    assert spec.modules == ("grpc",)
    assert spec.executables == ()
    assert spec.kind == "python"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 89)
    spec = ToolProbeSpec(target_id=89, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_grpc(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 89)
    probe = probe_target(target, load_probe_specs()[89], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None and probe.path.endswith("__init__.py")


# --- Adapter shape and absent-module honesty --------------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = GrpcAdapter()
    assert adapter.name == "grpc"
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


def test_absent_grpc_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(monkeypatch)
    assert discover_grpc() is None
    assert grpc_version() is None
    assert grpc_available() is False
    adapter = GrpcAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert (tmp_path / "probe-run" / "grpc_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_grpc_version"] == GRPC_VERSION
    assert evidence["wheel_sha256"] == GRPC_WHEEL_SHA256
    assert evidence["source_pin"] == GRPC_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = GrpcAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _neutralize_discovery(monkeypatch)
    orphan = SimulationResult(status="prepared", solver="grpc", readiness_level=2, reason="no dir")
    result = GrpcAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


def test_execute_rejects_tampered_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_grpc(monkeypatch, tmp_path)
    adapter = GrpcAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    payload = json.loads(Path(prepared.artifacts["input"]).read_text())
    payload["echo_sum"] = 1
    Path(prepared.artifacts["input"]).write_text(json.dumps(payload))
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "not the fixed smoke case" in result.reason


# --- Exact analytic reference (no grpcio needed) -----------------------------


def test_exact_reference_matches_predeclared_values() -> None:
    assert len(FREQUENCIES_GHZ) == 21
    assert FREQUENCIES_GHZ[10] == 6.0
    assert abs(analytic_s21_db(6.0) - (-20.0)) <= 1e-12
    assert ANALYTIC_S21_DB[10] == min(ANALYTIC_S21_DB)
    assert ECHO_SUM == 328350
    assert ECHO_SHA256 == REAL_ECHO_SHA256
    assert echo_payload_sha256(list(ECHO_VALUES)) == REAL_ECHO_SHA256


def test_retained_input_parses_as_default_input() -> None:
    retained = GrpcInput.model_validate_json(RETAINED_INPUT.read_bytes())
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


def test_payload_parser_rejects_truncated() -> None:
    with pytest.raises(ValueError):
        parse_payload_file(RETAINED_PAYLOAD.read_bytes()[:100])


def test_gate_results_match_real_run() -> None:
    run = json.loads(RETAINED_RUN.read_text())
    gates = gate_results(
        version=GRPC_VERSION,
        frequencies=[float(f) for f in run["frequencies_ghz"]],
        s21_db=[float(v) for v in run["s21_db"]],
        echo_values=[int(v) for v in run["echo_values"]],
        metadata_ok=True,
        unknown_method_status=str(run["unknown_method_status"]),
    )
    assert len(gates) == 12
    assert all(gates.values())
    assert gates == run["gates"]


# --- Fake-module execute path ------------------------------------------------


def test_fake_grpc_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_grpc(monkeypatch, tmp_path)
    adapter = GrpcAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["echo_sum"] == 328350
    assert result.extracted_quantities["max_abs_s21_error_db"] == 0.0
    # Payload sha256 is libm-dependent in the last ULP; the echo
    # sha256 (integers) is exact on every platform.
    assert result.extracted_quantities["echo_sha256"] == REAL_ECHO_SHA256
    assert result.extracted_quantities["unknown_method_status"] == ("StatusCode.UNIMPLEMENTED")
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity_evidence"]["extracted_value"] == 328350.0


def test_fake_grpc_wrong_echo_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_grpc(monkeypatch, tmp_path, wrong=True)
    adapter = GrpcAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is False
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Retained evidence and tamper controls -----------------------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = GrpcAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.echo_sum == 328350
    assert assessment.s21_min_index == 10
    # Platform libm may differ in the last ULP from the retained
    # Linux record; compare against the 1e-12 dB gate (Codex P2).
    assert assessment.max_abs_s21_error_db <= 1e-12
    assert assessment.unknown_method_status == "StatusCode.UNIMPLEMENTED"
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
        lambda r: r.update(unknown_method_status="StatusCode.OK"),
        lambda r: r.update(schema="textlayout.other.v1"),
    ],
)
def test_assess_rejects_tampered_record(mutate: Any) -> None:
    run = copy.deepcopy(json.loads(RETAINED_RUN.read_text()))
    mutate(run)
    with pytest.raises(ValueError):
        assess_grpc_run(run)


def test_verify_rejects_deleted_payload_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_grpc(monkeypatch, tmp_path)
    adapter = GrpcAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True
    Path(result.artifacts["payload"]).unlink()
    assert adapter.verify(result) is False


def test_verify_rejects_replaced_payload_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_grpc(monkeypatch, tmp_path)
    adapter = GrpcAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    Path(result.artifacts["payload"]).write_bytes(b"\0" * 1136)
    assert adapter.verify(result) is False


# --- Live pinned grpcio --------------------------------------------------------


def test_live_grpc_run(tmp_path: Path) -> None:
    if os.name != "posix":
        pytest.skip("unix-socket transport requires POSIX")
    if not grpc_available():
        pytest.skip("pinned grpcio 1.86.0 not installed")
    adapter = GrpcAdapter()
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
    monkeypatch.delitem(sys.modules, "grpc", raising=False)
    roots = []
    for label, version in (("a", "0.0.1"), ("b", GRPC_VERSION)):
        root = tmp_path / label
        package = root / "grpc"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
        roots.append(root)
    # Competing installation A sits ahead of B on sys.path.
    sys.path.insert(0, str(roots[1]))
    sys.path.insert(0, str(roots[0]))
    try:
        assert grpc_version(str(roots[1])) == GRPC_VERSION
        assert grpc_version(str(roots[0])) == "0.0.1"
        assert grpc_version(str(roots[1])) == GRPC_VERSION
    finally:
        sys.modules.pop("grpc", None)
