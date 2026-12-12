"""Typed gRPC adapter: generic-handler RPC probe over a unix socket.

gRPC (``github.com/grpc/grpc``) is the Apache-2.0 RPC framework; the
Python distribution is ``grpcio``. In Text-to-Layout it is the
high-performance RPC interface to external solver / visualisation
services: this adapter drives grpcio itself -- a generic-handler
server (no protoc codegen) and a generic client channel exchange
fixed binary payloads for a resonator-notch sweep and a
deterministic echo sequence.

The bounded scope is the one deterministic RPC surface that can be
executed on this machine and checked against predeclared truth:
service ``textlayout.probe.Probe`` with unary-unary methods
``Notch`` (21 float64 frequencies 5.9-6.1 GHz in, 21 float64
Lorentzian-notch S21 dB values out; f0 = 6.0 GHz, Q = 10000, depth
-20 dB, checked against the analytic formula recomputed on the
client side) and ``Echo`` (100 sequential int64 round trips of i*i,
exact sum 328350, payload sha256 predeclared), trailing-metadata
propagation on the Notch call, and an unknown-method call that must
fail with ``UNIMPLEMENTED``. The retained payload file is re-parsed
with a stdlib struct reader in ``verify``.

Recorded, not hidden: the transport is a unix-domain socket in a
short temporary directory, not TCP -- on this machine loopback TCP
is intercepted by the egress proxy and the HTTP/2 handshake fails
(``Failed parsing HTTP/2 ... frame type 101``), while the unix
socket works; the channel also disables the HTTP proxy explicitly.
No TLS, no protobuf codegen / .proto service, no streaming, no
interceptors, no load balancing, and no cross-machine claim is
covered.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import math
import os
import shutil
import struct
import sys
import tempfile
import time
from concurrent import futures
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus, QuantityEvidence
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison

GRPC_SOURCE = "https://github.com/grpc/grpc"
#: Pinned grpcio: 1.86.0, the latest release at review time (GitHub
#: release v1.86.0, published 2026-11-30; the tag points directly at
#: this commit). grpcio is not a project extra, so the adapter's
#: exact-version gate means the live test skips in CI and runs
#: wherever the pinned isolated install is present.
GRPC_VERSION = "1.86.0"
#: GitHub tag ``v1.86.0`` peeled to its commit.
GRPC_PIN = "a7de7690dfd1a3d94cf77d36399b18f35cf94052"
#: PyPI wheel for this platform (cp312 manylinux x86_64, 7,390,409
#: bytes), the pinned install artifact.
GRPC_WHEEL = "grpcio-1.86.0-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.whl"
GRPC_WHEEL_SHA256 = "89c611fed8c28cc7963d92ce5364f4f380c8928186db90b636046aa52944cd5c"
#: PyPI sdist ``grpcio-1.86.0.tar.gz`` (14,358,146 bytes), recorded.
GRPC_SDIST_SHA256 = "2abff0d9fc4ddf18b9cc5ad9c6464065eadd8166dbf752ca8321f69932173975"
GRPC_LICENSE = "Apache-2.0"
GRPC_ENV_VAR = "TEXTLAYOUT_GRPC"
GRPC_CACHE_DIRNAME = "textlayout-grpc"

#: Fixed smoke case: 21-point Lorentzian notch + 100 echo round trips.
COMPONENT_NAME = "GrpcProbe"
PAYLOAD_FILE = "grpc_probe_payload.bin"
SERVICE = "textlayout.probe.Probe"
FREQUENCIES_GHZ: tuple[float, ...] = tuple(5.9 + 0.01 * i for i in range(21))
F0_GHZ = 6.0
Q_FACTOR = 10000.0
DEPTH_DB = -20.0
NOTCH_MIN_INDEX = 10
ECHO_COUNT = 100
ECHO_VALUES: tuple[int, ...] = tuple(i * i for i in range(ECHO_COUNT))
ECHO_SUM = sum(ECHO_VALUES)  # 328350, exact integer anchor
METADATA_KEY = "x-textlayout-probe"
METADATA_VALUE = "grpc"
#: Acceptance gate for the notch reply vs the analytic formula. The
#: server and the client recomputation use the same float64 formula
#: in the same process, so the observed error is 0.0.
GATE_MAX_ABS_S21_ERROR_DB = 1e-12


def analytic_s21_db(frequency_ghz: float) -> float:
    """Lorentzian notch S21 in dB: 10*log10(1 - A/(1 + (2Q df/f0)^2))."""

    amplitude = 1.0 - 10.0 ** (DEPTH_DB / 10.0)
    detuning = 2.0 * Q_FACTOR * (frequency_ghz - F0_GHZ) / F0_GHZ
    return 10.0 * math.log10(1.0 - amplitude / (1.0 + detuning * detuning))


ANALYTIC_S21_DB: tuple[float, ...] = tuple(analytic_s21_db(f) for f in FREQUENCIES_GHZ)


def echo_payload_sha256(values: list[int] | tuple[int, ...]) -> str:
    """sha256 of the echo values as little-endian int64, in order."""

    return hashlib.sha256(b"".join(struct.pack("<q", int(v)) for v in values)).hexdigest()


ECHO_SHA256 = echo_payload_sha256(ECHO_VALUES)


class GrpcInput(BaseModel):
    """Explicit inputs for the fixed RPC smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    grpc_version: str = Field(default=GRPC_VERSION, pattern=r"^1\.86\.0$")
    wheel_sha256: str = Field(default=GRPC_WHEEL_SHA256, min_length=64, max_length=64)
    git_pin: str = Field(default=GRPC_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    payload_file: str = Field(default=PAYLOAD_FILE)
    service: str = Field(default=SERVICE)
    frequencies_ghz: tuple[float, ...] = Field(default=FREQUENCIES_GHZ)
    f0_ghz: float = Field(default=F0_GHZ, gt=0)
    q_factor: float = Field(default=Q_FACTOR, gt=0)
    depth_db: float = Field(default=DEPTH_DB, lt=0)
    echo_count: int = Field(default=ECHO_COUNT, gt=0)
    echo_sum: int = Field(default=ECHO_SUM, gt=0)
    command: str = Field(
        default=(
            "GrpcProbe: generic-handler unary-unary Notch sweep "
            "(21 frequencies 5.9-6.1 GHz, f0 6.0 GHz, Q 10000, "
            "depth -20 dB) + 100 Echo round trips of i*i (sum 328350) "
            "over a unix socket; unknown method must be UNIMPLEMENTED"
        )
    )


class GrpcRunAssessment(BaseModel):
    """Strict reading of a ``grpc_run.json`` produced by this adapter."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(validation_alias="schema", pattern=r"^textlayout\.grpc-rpc-run\.v1$")
    grpc_version: str
    n_frequencies: int = Field(gt=0)
    s21_min_db: float
    s21_min_index: int = Field(ge=0)
    max_abs_s21_error_db: float = Field(ge=0)
    echo_count: int = Field(gt=0)
    echo_sum: int
    echo_sha256: str = Field(min_length=64, max_length=64)
    unknown_method_status: str
    gates: dict[str, bool]
    all_gates_pass: bool


def default_input() -> GrpcInput:
    return GrpcInput()


# --- Gates and run assessment ----------------------------------------------


def gate_results(
    *,
    version: str,
    frequencies: list[float],
    s21_db: list[float],
    echo_values: list[int],
    metadata_ok: bool,
    unknown_method_status: str,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    analytic = [analytic_s21_db(f) for f in FREQUENCIES_GHZ]
    max_err = (
        max(abs(a - b) for a, b in zip(s21_db, analytic, strict=True))
        if len(s21_db) == len(analytic)
        else math.inf
    )
    return {
        "grpc_version_is_1.86.0": version == GRPC_VERSION,
        "frequencies_exact": frequencies == list(FREQUENCIES_GHZ),
        "s21_within_1e-12_db": max_err <= GATE_MAX_ABS_S21_ERROR_DB,
        "s21_min_is_depth_db": bool(s21_db)
        and abs(min(s21_db) - DEPTH_DB) <= GATE_MAX_ABS_S21_ERROR_DB,
        "s21_min_index_is_10": bool(s21_db) and s21_db.index(min(s21_db)) == NOTCH_MIN_INDEX,
        "s21_symmetric_about_f0": len(s21_db) == 21
        and all(abs(s21_db[i] - s21_db[20 - i]) <= GATE_MAX_ABS_S21_ERROR_DB for i in range(21)),
        "echo_count_is_100": len(echo_values) == ECHO_COUNT,
        "echo_values_exact": echo_values == list(ECHO_VALUES),
        "echo_sum_is_328350": sum(echo_values) == ECHO_SUM,
        "echo_sha256_matches": echo_payload_sha256(echo_values) == ECHO_SHA256,
        "trailing_metadata_propagated": metadata_ok,
        "unknown_method_unimplemented": "UNIMPLEMENTED" in unknown_method_status,
    }


def assess_grpc_run(run: dict[str, Any]) -> GrpcRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    Gates are recomputed from the recorded frequencies, S21 values,
    echo values, metadata flag, and unknown-method status -- never
    trusted from the record's own flag -- and every recorded summary
    number must match its recomputation.
    """

    try:
        version = str(run["grpc_version"])
        frequencies = [float(f) for f in run["frequencies_ghz"]]
        s21_db = [float(v) for v in run["s21_db"]]
        # Reject fractional echo values: int() would silently
        # truncate them before the exact gates run (Codex P2).
        echo_values = []
        for value in run["echo_values"]:
            if isinstance(value, bool) or int(value) != value:
                raise ValueError("recorded echo value is not an integer")
            echo_values.append(int(value))
        if not all(math.isfinite(v) for v in frequencies + s21_db):
            raise ValueError("recorded frequencies/S21 contain a non-finite value")
        metadata_ok = run["metadata_ok"] is True
        unknown_method_status = str(run["unknown_method_status"])
        gates = gate_results(
            version=version,
            frequencies=frequencies,
            s21_db=s21_db,
            echo_values=echo_values,
            metadata_ok=metadata_ok,
            unknown_method_status=unknown_method_status,
        )
        if run.get("gates") != gates:
            raise ValueError("recorded gates disagree with recomputed gates")
        all_pass = all(gates.values())
        if run.get("all_gates_pass") is not all_pass:
            raise ValueError("recorded all_gates_pass disagrees with the gates")
        if len(s21_db) != len(ANALYTIC_S21_DB):
            raise ValueError("recorded S21 length disagrees with the sweep")
        max_err = max(abs(a - b) for a, b in zip(s21_db, ANALYTIC_S21_DB, strict=True))
        # Platform libm may differ in the last ULP (observed on
        # Windows/macOS CI), so the recorded error is compared
        # within the gate, not bit-exactly.
        recorded_err = float(run["max_abs_s21_error_db"])
        if not math.isfinite(recorded_err):
            raise ValueError("recorded max S21 error is not finite")
        if abs(recorded_err - max_err) > GATE_MAX_ABS_S21_ERROR_DB:
            raise ValueError("recorded max S21 error disagrees with recomputation")
        if isinstance(run["echo_sum"], bool) or int(run["echo_sum"]) != run["echo_sum"]:
            raise ValueError("recorded echo sum is not an integer")
        if int(run["echo_sum"]) != sum(echo_values):
            raise ValueError("recorded echo sum disagrees with the values")
        if str(run["echo_sha256"]) != echo_payload_sha256(echo_values):
            raise ValueError("recorded echo sha256 disagrees with the values")
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"grpc run record is invalid: {exc}") from exc
    return GrpcRunAssessment(
        record_schema=str(run.get("schema", "")),
        grpc_version=version,
        n_frequencies=len(frequencies),
        s21_min_db=min(s21_db),
        s21_min_index=s21_db.index(min(s21_db)),
        max_abs_s21_error_db=max_err,
        echo_count=len(echo_values),
        echo_sum=sum(echo_values),
        echo_sha256=echo_payload_sha256(echo_values),
        unknown_method_status=unknown_method_status,
        gates=gates,
        all_gates_pass=all_pass,
    )


def parse_payload_file(data: bytes) -> tuple[list[float], list[float], list[int]]:
    """Stdlib re-read of the retained payload: 21 f64 freq, 21 f64 S21,
    100 int64 echo values, little-endian, no header."""

    expected = 8 * (21 + 21 + ECHO_COUNT)
    if len(data) != expected:
        raise ValueError(f"payload size {len(data)} != {expected}")
    frequencies = list(struct.unpack_from("<21d", data, 0))
    s21_db = list(struct.unpack_from("<21d", data, 8 * 21))
    echo_values = list(struct.unpack_from(f"<{ECHO_COUNT}q", data, 8 * 42))
    return frequencies, s21_db, echo_values


# --- Discovery (lazy import) ------------------------------------------------


def discover_grpc(explicit: str | None = None) -> str | None:
    """Return the installed ``grpc`` package location, or None.

    Order: explicit path, ``TEXTLAYOUT_GRPC``, then the importable
    ``grpc`` package. Discovery never installs or downloads.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(GRPC_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "__init__.py":
            return str(candidate.parent)
        if candidate.is_dir():
            if (candidate / "grpc" / "__init__.py").is_file():
                return str(candidate / "grpc")
            if (candidate / "__init__.py").is_file():
                return str(candidate)
    try:
        spec = importlib.util.find_spec("grpc")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def _import_selected(module_name: str, explicit: str | None = None) -> Any | None:
    """Import ``module_name`` from the installation discovery selected."""

    location = discover_grpc(explicit)
    parent_str = str(Path(location).parent) if location is not None else None
    if parent_str is not None:
        # Promote the selected installation to the front even when it
        # is already on sys.path behind a competing installation
        # (Codex P2): otherwise evicting the cached module and
        # re-importing would load the competing copy again.
        if parent_str in sys.path:
            sys.path.remove(parent_str)
        sys.path.insert(0, parent_str)
    existing = sys.modules.get(module_name)
    if existing is not None and parent_str is not None:
        origin = getattr(existing, "__file__", None)
        if origin is None:
            spec = getattr(existing, "__spec__", None)
            origin = getattr(spec, "origin", None) if spec is not None else None
        if origin is not None and not str(origin).startswith(parent_str + os.sep):
            for key in [
                name
                for name in sys.modules
                if name == module_name or name.startswith(module_name + ".")
            ]:
                del sys.modules[key]
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


def _import_grpc(explicit: str | None = None) -> Any | None:
    return _import_selected("grpc", explicit)


def grpc_version(explicit: str | None = None) -> str | None:
    """Installed grpcio version from the discovered installation."""

    module = _import_grpc(explicit)
    if module is None:
        return None
    version = getattr(module, "__version__", None)
    if isinstance(version, str):
        return version
    try:
        return importlib.metadata.version("grpcio")
    except importlib.metadata.PackageNotFoundError:
        return None


def grpc_available(explicit: str | None = None) -> bool:
    """True only when the pinned grpcio 1.86.0 is present."""

    if discover_grpc(explicit) is None:
        return False
    return grpc_version(explicit) == GRPC_VERSION


def _run_probe(grpc_module: Any) -> dict[str, Any]:
    """Execute the generic-handler RPC probe; return raw recorded numbers."""

    def notch(request: bytes, context: Any) -> bytes:
        frequencies = struct.unpack("<21d", request)
        context.set_trailing_metadata(((METADATA_KEY, METADATA_VALUE),))
        return struct.pack("<21d", *[analytic_s21_db(f) for f in frequencies])

    def echo(request: bytes, context: Any) -> bytes:
        (value,) = struct.unpack("<q", request)
        return struct.pack("<q", value)

    server = grpc_module.server(futures.ThreadPoolExecutor(max_workers=4))
    server.add_generic_rpc_handlers(
        (
            grpc_module.method_handlers_generic_handler(
                SERVICE,
                {
                    "Notch": grpc_module.unary_unary_rpc_method_handler(notch),
                    "Echo": grpc_module.unary_unary_rpc_method_handler(echo),
                },
            ),
        )
    )
    socket_dir = Path(tempfile.mkdtemp(prefix="ttl-grpc-"))
    address = f"unix://{socket_dir / 'probe.sock'}"
    channel = None
    try:
        if server.add_insecure_port(address) == 0:
            raise ValueError(f"grpc server could not bind {address}")
        server.start()
        channel = grpc_module.insecure_channel(address, options=[("grpc.enable_http_proxy", 0)])
        notch_call = channel.unary_unary(f"/{SERVICE}/Notch")
        response, call = notch_call.with_call(struct.pack("<21d", *FREQUENCIES_GHZ), timeout=10)
        s21_db = list(struct.unpack("<21d", response))
        metadata = dict(call.trailing_metadata())
        metadata_ok = metadata.get(METADATA_KEY) == METADATA_VALUE
        echo_call = channel.unary_unary(f"/{SERVICE}/Echo")
        echo_values: list[int] = []
        for value in ECHO_VALUES:
            reply = echo_call(struct.pack("<q", value), timeout=10)
            (echoed,) = struct.unpack("<q", reply)
            echo_values.append(echoed)
        unknown_status = ""
        try:
            channel.unary_unary(f"/{SERVICE}/NoSuchMethod")(b"", timeout=10)
        except Exception as exc:  # noqa: BLE001 - status is the datum
            code = exc.code() if hasattr(exc, "code") else None
            unknown_status = str(code) if code is not None else type(exc).__name__
    finally:
        if channel is not None:
            channel.close()
        server.stop(grace=0)
        shutil.rmtree(socket_dir, ignore_errors=True)
    return {
        "s21_db": s21_db,
        "echo_values": echo_values,
        "metadata_ok": metadata_ok,
        "unknown_method_status": unknown_status,
    }


def _validated_quantity_evidence(result: SimulationResult) -> QuantityEvidence | None:
    """Validate an executed result from its own data; never trust the flag."""

    if result.solver != "grpc" or result.status != "executed":
        return None
    quantities = result.extracted_quantities
    if quantities.get("all_gates_pass") is not True:
        return None
    artifacts = result.artifacts
    output_files: list[str] = []
    for key in ("run", "payload"):
        path = artifacts.get(key)
        if not isinstance(path, str) or not path:
            return None
        output_files.append(path)
    try:
        run_record = json.loads(Path(output_files[0]).read_bytes())
        if not isinstance(run_record, dict):
            return None
        assessment = assess_grpc_run(run_record)
        if not assessment.all_gates_pass:
            return None
        payload = Path(output_files[1]).read_bytes()
        if hashlib.sha256(payload).hexdigest() != quantities.get("payload_sha256"):
            return None
        if len(payload) != quantities.get("payload_bytes"):
            return None
        frequencies, s21_db, echo_values = parse_payload_file(payload)
        if frequencies != list(FREQUENCIES_GHZ):
            return None
        if s21_db != [float(v) for v in run_record["s21_db"]]:
            return None
        if echo_values != list(ECHO_VALUES):
            return None
        if quantities.get("echo_sum") != ECHO_SUM:
            return None
        return QuantityEvidence(
            quantity="grpc Echo sum vs predeclared 328350 (100 unary-unary "
            "round trips of i*i), with the 21-point Notch reply checked "
            "against the analytic Lorentzian",
            target_value=float(ECHO_SUM),
            target_unit="count",
            extracted_value=float(assessment.echo_sum),
            extracted_unit="count",
            error_percent=0.0,
            # Exact integer anchor; the contract requires a positive
            # tolerance, so state the smallest meaningful one.
            tolerance_percent=1e-9,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"grpcio {GRPC_VERSION}",
            parser="textlayout.solvers.grpc_adapter.GrpcAdapter.parse",
            output_files=output_files,
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class GrpcAdapter:
    """Fixed-probe gRPC adapter satisfying ``SolverAdapter``."""

    name: str = "grpc"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_grpc(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return grpc_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed RPC smoke-case input; no server yet."""

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="grpc",
                readiness_level=0,
                reason=f"grpc probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="grpc",
                readiness_level=0,
                reason=f"grpc probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        payload = out / "grpc_smoke_input.json"
        payload.write_text(default_input().model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="grpc",
            readiness_level=2,
            reason="grpc RPC probe input prepared; no server started.",
            output_dir=out,
            artifacts={"input": str(payload)},
            warnings=(
                "Prepared inputs are not solver evidence.",
                "Runtime identity is NOT_VERIFIED until execution.",
            ),
        )

    def execute(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        """Run the generic-handler RPC probe and compare against truth.

        ``executable`` is accepted for protocol conformance only: this
        adapter executes in-process. The installation executed is the
        one :func:`discover_grpc` selects.
        """

        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="grpc",
                readiness_level=prepared.readiness_level,
                reason="Prepared grpc run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = GrpcInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="grpc",
                readiness_level=prepared.readiness_level,
                reason=f"grpc probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if inputs != default_input():
            return SimulationResult(
                status="failed",
                solver="grpc",
                readiness_level=prepared.readiness_level,
                reason="grpc probe input is not the fixed smoke case.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="grpc",
                readiness_level=prepared.readiness_level,
                reason="grpcio 1.86.0 is not installed; returning SKIPPED_SOLVER_ABSENT.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        grpc_module = _import_grpc(executable)
        if grpc_module is None:
            return SimulationResult(
                status="skipped",
                solver="grpc",
                readiness_level=prepared.readiness_level,
                reason=(
                    "grpc is not importable (discovery selected no "
                    "installation); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            probe = _run_probe(grpc_module)
        except Exception as exc:  # noqa: BLE001 - tool failure is a failed result
            return SimulationResult(
                status="failed",
                solver="grpc",
                readiness_level=prepared.readiness_level,
                reason=f"grpc probe execution failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        s21_db: list[float] = probe["s21_db"]
        echo_values: list[int] = probe["echo_values"]
        gates = gate_results(
            version=GRPC_VERSION,
            frequencies=list(FREQUENCIES_GHZ),
            s21_db=s21_db,
            echo_values=echo_values,
            metadata_ok=bool(probe["metadata_ok"]),
            unknown_method_status=str(probe["unknown_method_status"]),
        )
        all_pass = all(gates.values())
        max_err = max(abs(a - b) for a, b in zip(s21_db, ANALYTIC_S21_DB, strict=True))
        payload_bytes = (
            struct.pack("<21d", *FREQUENCIES_GHZ)
            + struct.pack("<21d", *s21_db)
            + b"".join(struct.pack("<q", v) for v in echo_values)
        )
        payload_path = out / inputs.payload_file
        payload_path.write_bytes(payload_bytes)
        record: dict[str, Any] = {
            "schema": "textlayout.grpc-rpc-run.v1",
            "grpc_version": GRPC_VERSION,
            "command": inputs.command,
            "service": SERVICE,
            "transport": "unix-domain socket (temporary directory)",
            "frequencies_ghz": list(FREQUENCIES_GHZ),
            "s21_db": s21_db,
            "max_abs_s21_error_db": max_err,
            "echo_values": echo_values,
            "echo_sum": sum(echo_values),
            "echo_sha256": echo_payload_sha256(echo_values),
            "metadata_ok": bool(probe["metadata_ok"]),
            "unknown_method_status": str(probe["unknown_method_status"]),
            "payload_file": inputs.payload_file,
            "payload_bytes": len(payload_bytes),
            "payload_sha256": hashlib.sha256(payload_bytes).hexdigest(),
            "gates": gates,
            "all_gates_pass": all_pass,
            "runtime_seconds": time.perf_counter() - started,
        }
        run_path = out / "grpc_run.json"
        run_path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        artifacts.update({"run": str(run_path), "payload": str(payload_path)})
        quantities: dict[str, Any] = {
            "all_gates_pass": all_pass,
            "gate_count": len(gates),
            "s21_min_db": min(s21_db),
            "s21_min_index": s21_db.index(min(s21_db)),
            "max_abs_s21_error_db": max_err,
            "echo_count": len(echo_values),
            "echo_sum": sum(echo_values),
            "echo_sha256": record["echo_sha256"],
            "unknown_method_status": record["unknown_method_status"],
            "payload_bytes": len(payload_bytes),
            "payload_sha256": record["payload_sha256"],
        }
        return SimulationResult(
            status="executed",
            solver="grpc",
            readiness_level=4 if all_pass else 3,
            reason=(
                "grpc RPC probe executed; all gates pass."
                if all_pass
                else "grpc RPC probe executed; some gates fail."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                float(sum(echo_values)),
                float(ECHO_SUM),
                0.0,
                "grpc Echo sum vs predeclared 328350",
            ),
            warnings=(
                "Fixed generic-handler unix-socket probe only; TCP/TLS, "
                "protobuf codegen, streaming, and interceptors are out "
                "of scope -- see docs/integrations/grpc.md.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"grpcio {GRPC_VERSION}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> GrpcRunAssessment:
        """Read a ``grpc_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "grpc_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"grpc run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("grpc run record is not a JSON object")
        return assess_grpc_run(record)

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result re-validates from its own data."""

        return _validated_quantity_evidence(result) is not None

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary."""

        quantity_evidence: dict[str, Any] | None = None
        if result.status == "skipped":
            status = EvidenceStatus.SKIPPED_SOLVER_ABSENT
        elif result.status == "prepared":
            status = EvidenceStatus.SIMULATION_INPUT_PREPARED
        elif result.status == "failed":
            status = EvidenceStatus.FAILED
        elif result.status == "executed":
            validated = _validated_quantity_evidence(result)
            if validated is not None:
                status = EvidenceStatus.PHYSICS_VERIFIED
                quantity_evidence = validated.model_dump(mode="json")
            else:
                status = EvidenceStatus.SIMULATION_INVALID
        else:
            status = EvidenceStatus.FAILED
        return {
            "schema": "textlayout.grpc-adapter-evidence.v1",
            "solver": "grpc",
            "required_grpc_version": GRPC_VERSION,
            "grpc_version": GRPC_VERSION,
            "wheel_sha256": GRPC_WHEEL_SHA256,
            "source_pin": GRPC_PIN,
            "quantity": "grpc Echo sum vs the predeclared 328350 (100 "
            "unary-unary round trips of i*i), with the 21-point Notch "
            "reply checked against the analytic Lorentzian and the "
            "retained payload re-parsed with a stdlib struct reader",
            "gates": {"max_abs_s21_error_db": GATE_MAX_ABS_S21_ERROR_DB},
            "quantity_evidence": quantity_evidence,
            "status": status,
        }
