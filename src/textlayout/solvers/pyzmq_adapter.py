"""Typed PyZMQ adapter: ZeroMQ REQ/REP messaging probe (inproc).

PyZMQ (``github.com/zeromq/pyzmq``) is the BSD-3-Clause Python
binding for ZeroMQ (libzmq, MPL-2.0, bundled in the wheel). In
Text-to-Layout it is the lightweight asynchronous messaging surface
between pipeline stages (task queues, progress push): this adapter
drives PyZMQ itself -- a ``zmq.REP`` server socket and a ``zmq.REQ``
client socket over an ``inproc://`` endpoint exchange multipart
messages carrying a fixed resonator-notch sweep and a deterministic
echo sequence.

The bounded scope is the one deterministic messaging surface that
can be executed on this machine and checked against predeclared
truth: (1) one multipart request carrying 21 float64 frequencies
(5.9-6.1 GHz in 0.01 GHz steps) whose reply carries the Lorentzian
notch response S21 in dB (f0 = 6.0 GHz, Q = 10000, depth -20 dB),
compared against the analytic formula recomputed independently on
the client side (minimum -19.999999999999996 dB at index 10, within
4e-15 dB of the -20 dB depth; symmetry about f0 within 1e-15 dB --
the float64 frequency grid is not exactly symmetric); (2) 100 sequential REQ/REP round trips echoing the
integers i*i for i in 0..99, whose exact sum (328350) and payload
sha256 are predeclared. Multipart framing, frame counts, and byte
exactness of every payload are gated. The retained payload file is
re-parsed with a stdlib struct reader in ``verify``.

Recorded, not hidden: the probe runs over ``inproc://`` transport
only -- no TCP, IPC, PUB/SUB, PUSH/PULL, ROUTER/DEALER, CURVE
security, or broker pattern is claimed; the server runs in a thread
of the same process, so no cross-process or cross-machine claim is
made. libzmq is the version bundled in the pinned wheel (4.3.5).
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import math
import os
import struct
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus, QuantityEvidence
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison

PYZMQ_SOURCE = "https://github.com/zeromq/pyzmq"
#: Pinned PyZMQ: 27.3.0, the latest release at review time (GitHub
#: release v27.3.0, published 2026-11-03; the tag points directly at
#: this commit). PyZMQ is a transitive dependency in uv.lock at
#: 27.1.0, so the adapter's exact-version gate means the live test
#: skips in CI and runs wherever the pinned isolated install is.
PYZMQ_VERSION = "27.3.0"
#: GitHub tag ``v27.3.0`` peeled to its commit.
PYZMQ_PIN = "1043d5b115521f8a5e4078b9ecf3a9e194c8dab1"
#: PyPI wheel for this platform (cp312-abi3 manylinux x86_64,
#: 855,178 bytes), the pinned install artifact; libzmq is bundled.
PYZMQ_WHEEL = "pyzmq-27.3.0-cp312-abi3-manylinux_2_26_x86_64.manylinux_2_28_x86_64.whl"
PYZMQ_WHEEL_SHA256 = "858fe25231e0fd8612da142efde019faa5ef63fa150a821a27870e791b38c798"
#: PyPI sdist ``pyzmq-27.3.0.tar.gz`` (293,249 bytes), recorded.
PYZMQ_SDIST_SHA256 = "bbedb3d1d99babc625f1dd9d7438acefd442b36b75073fd6bc1ef7c0a4b96d56"
PYZMQ_LICENSE = "BSD-3-Clause"
#: libzmq bundled in the pinned wheel, as reported by
#: ``zmq.zmq_version()`` at probe time. Recorded and gated.
LIBZMQ_VERSION = "4.3.5"
PYZMQ_ENV_VAR = "TEXTLAYOUT_PYZMQ"
PYZMQ_CACHE_DIRNAME = "textlayout-pyzmq"

#: Fixed smoke case: 21-point Lorentzian notch + 100 echo round trips.
COMPONENT_NAME = "PyZmqProbe"
PAYLOAD_FILE = "pyzmq_probe_payload.bin"
ENDPOINT = "inproc://textlayout-pyzmq-probe"
FREQUENCIES_GHZ: tuple[float, ...] = tuple(5.9 + 0.01 * i for i in range(21))
F0_GHZ = 6.0
Q_FACTOR = 10000.0
DEPTH_DB = -20.0
NOTCH_MIN_INDEX = 10
ECHO_COUNT = 100
ECHO_VALUES: tuple[int, ...] = tuple(i * i for i in range(ECHO_COUNT))
ECHO_SUM = sum(ECHO_VALUES)  # 328350, exact integer anchor
TOPIC = b"textlayout-pyzmq-probe"
#: Acceptance gate for the notch reply vs the analytic formula. The
#: server and the client recomputation use the same float64 formula
#: in the same process, so the observed error is 0.0; the gate sits
#: far above float noise while rejecting a wrong case or install.
GATE_MAX_ABS_S21_ERROR_DB = 1e-12


def analytic_s21_db(frequency_ghz: float) -> float:
    """Lorentzian notch S21 in dB: 10*log10(1 - A/(1 + (2Q df/f0)^2)).

    A = 1 - 10^(depth/10), so S21(f0) is exactly the depth in dB.
    """

    amplitude = 1.0 - 10.0 ** (DEPTH_DB / 10.0)
    detuning = 2.0 * Q_FACTOR * (frequency_ghz - F0_GHZ) / F0_GHZ
    return 10.0 * math.log10(1.0 - amplitude / (1.0 + detuning * detuning))


ANALYTIC_S21_DB: tuple[float, ...] = tuple(analytic_s21_db(f) for f in FREQUENCIES_GHZ)


def echo_payload_sha256(values: list[int] | tuple[int, ...]) -> str:
    """sha256 of the echo values as little-endian int64, in order."""

    return hashlib.sha256(b"".join(struct.pack("<q", int(v)) for v in values)).hexdigest()


ECHO_SHA256 = echo_payload_sha256(ECHO_VALUES)


class PyZmqInput(BaseModel):
    """Explicit inputs for the fixed messaging smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    pyzmq_version: str = Field(default=PYZMQ_VERSION, pattern=r"^27\.3\.0$")
    wheel_sha256: str = Field(default=PYZMQ_WHEEL_SHA256, min_length=64, max_length=64)
    git_pin: str = Field(default=PYZMQ_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    payload_file: str = Field(default=PAYLOAD_FILE)
    endpoint: str = Field(default=ENDPOINT)
    frequencies_ghz: tuple[float, ...] = Field(default=FREQUENCIES_GHZ)
    f0_ghz: float = Field(default=F0_GHZ, gt=0)
    q_factor: float = Field(default=Q_FACTOR, gt=0)
    depth_db: float = Field(default=DEPTH_DB, lt=0)
    echo_count: int = Field(default=ECHO_COUNT, gt=0)
    echo_sum: int = Field(default=ECHO_SUM, gt=0)
    command: str = Field(
        default=(
            "PyZmqProbe: REQ/REP inproc multipart notch sweep "
            "(21 frequencies 5.9-6.1 GHz, f0 6.0 GHz, Q 10000, "
            "depth -20 dB) + 100 echo round trips of i*i (sum 328350)"
        )
    )


class PyZmqRunAssessment(BaseModel):
    """Strict reading of a ``pyzmq_run.json`` produced by this adapter."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.pyzmq-messaging-run\.v1$"
    )
    pyzmq_version: str
    libzmq_version: str
    n_frequencies: int = Field(gt=0)
    s21_min_db: float
    s21_min_index: int = Field(ge=0)
    max_abs_s21_error_db: float = Field(ge=0)
    echo_count: int = Field(gt=0)
    echo_sum: int
    echo_sha256: str = Field(min_length=64, max_length=64)
    gates: dict[str, bool]
    all_gates_pass: bool


def default_input() -> PyZmqInput:
    return PyZmqInput()


# --- Gates and run assessment ----------------------------------------------


def gate_results(
    *,
    version: str,
    libzmq_version: str,
    frequencies: list[float],
    s21_db: list[float],
    echo_values: list[int],
    frame_counts_ok: bool,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    analytic = [analytic_s21_db(f) for f in FREQUENCIES_GHZ]
    max_err = (
        max(abs(a - b) for a, b in zip(s21_db, analytic, strict=True))
        if len(s21_db) == len(analytic)
        else math.inf
    )
    return {
        "pyzmq_version_is_27.3.0": version == PYZMQ_VERSION,
        "libzmq_version_is_4.3.5": libzmq_version == LIBZMQ_VERSION,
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
        "multipart_frame_counts_ok": frame_counts_ok,
    }


def assess_pyzmq_run(run: dict[str, Any]) -> PyZmqRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    Gates are recomputed from the recorded frequencies, S21 values,
    and echo values -- never trusted from the record's own flag --
    and every recorded summary number must match its recomputation.
    """

    try:
        version = str(run["pyzmq_version"])
        libzmq_version = str(run["libzmq_version"])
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
        frame_counts_ok = run["frame_counts_ok"] is True
        gates = gate_results(
            version=version,
            libzmq_version=libzmq_version,
            frequencies=frequencies,
            s21_db=s21_db,
            echo_values=echo_values,
            frame_counts_ok=frame_counts_ok,
        )
        if run.get("gates") != gates:
            raise ValueError("recorded gates disagree with recomputed gates")
        all_pass = all(gates.values())
        if run.get("all_gates_pass") is not all_pass:
            raise ValueError("recorded all_gates_pass disagrees with the gates")
        analytic = [analytic_s21_db(f) for f in FREQUENCIES_GHZ]
        if len(s21_db) != len(analytic):
            raise ValueError("recorded S21 length disagrees with the sweep")
        max_err = max(abs(a - b) for a, b in zip(s21_db, analytic, strict=True))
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
        raise ValueError(f"pyzmq run record is invalid: {exc}") from exc
    return PyZmqRunAssessment(
        record_schema=str(run.get("schema", "")),
        pyzmq_version=version,
        libzmq_version=libzmq_version,
        n_frequencies=len(frequencies),
        s21_min_db=min(s21_db),
        s21_min_index=s21_db.index(min(s21_db)),
        max_abs_s21_error_db=max_err,
        echo_count=len(echo_values),
        echo_sum=sum(echo_values),
        echo_sha256=echo_payload_sha256(echo_values),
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


def discover_pyzmq(explicit: str | None = None) -> str | None:
    """Return the installed ``zmq`` package location, or None.

    Order: explicit path, ``TEXTLAYOUT_PYZMQ``, then the importable
    ``zmq`` package. Discovery never installs or downloads.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(PYZMQ_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "__init__.py":
            return str(candidate.parent)
        if candidate.is_dir():
            if (candidate / "zmq" / "__init__.py").is_file():
                return str(candidate / "zmq")
            if (candidate / "__init__.py").is_file():
                return str(candidate)
    try:
        spec = importlib.util.find_spec("zmq")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def _import_selected(module_name: str, explicit: str | None = None) -> Any | None:
    """Import ``module_name`` from the installation discovery selected."""

    location = discover_pyzmq(explicit)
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


def _import_zmq(explicit: str | None = None) -> Any | None:
    return _import_selected("zmq", explicit)


def pyzmq_version(explicit: str | None = None) -> str | None:
    """Installed PyZMQ version from the discovered installation."""

    module = _import_zmq(explicit)
    if module is None:
        return None
    version = getattr(module, "__version__", None)
    if isinstance(version, str):
        return version
    try:
        return importlib.metadata.version("pyzmq")
    except importlib.metadata.PackageNotFoundError:
        return None


def pyzmq_available(explicit: str | None = None) -> bool:
    """True only when the pinned PyZMQ 27.3.0 is present."""

    if discover_pyzmq(explicit) is None:
        return False
    return pyzmq_version(explicit) == PYZMQ_VERSION


def _run_probe(zmq_module: Any) -> dict[str, Any]:
    """Execute the REQ/REP probe; return the raw recorded numbers."""

    context = zmq_module.Context()
    rep = context.socket(zmq_module.REP)
    req = context.socket(zmq_module.REQ)
    frame_counts: list[int] = []
    server_errors: list[str] = []

    def serve() -> None:
        try:
            rep.bind(ENDPOINT)
            # 1 notch request + ECHO_COUNT echo requests.
            for _ in range(1 + ECHO_COUNT):
                frames = rep.recv_multipart()
                frame_counts.append(len(frames))
                kind = frames[1].decode("utf-8")
                if kind == "notch":
                    frequencies = struct.unpack("<21d", frames[2])
                    s21 = [analytic_s21_db(f) for f in frequencies]
                    rep.send_multipart([TOPIC, b"notch-reply", struct.pack("<21d", *s21)])
                elif kind == "echo":
                    (value,) = struct.unpack("<q", frames[2])
                    rep.send_multipart([TOPIC, b"echo-reply", struct.pack("<q", value)])
                else:
                    raise ValueError(f"unknown request kind {kind!r}")
        except Exception as exc:  # noqa: BLE001 - surfaced to the caller
            server_errors.append(f"{type(exc).__name__}: {exc}")

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        req.setsockopt(zmq_module.RCVTIMEO, 10000)
        req.setsockopt(zmq_module.LINGER, 0)
        req.connect(ENDPOINT)
        req.send_multipart([TOPIC, b"notch", struct.pack("<21d", *FREQUENCIES_GHZ)])
        reply = req.recv_multipart()
        if len(reply) != 3 or reply[0] != TOPIC or reply[1] != b"notch-reply":
            raise ValueError(f"malformed notch reply: {reply!r}")
        s21_db = list(struct.unpack("<21d", reply[2]))
        echo_values: list[int] = []
        for value in ECHO_VALUES:
            req.send_multipart([TOPIC, b"echo", struct.pack("<q", value)])
            reply = req.recv_multipart()
            if len(reply) != 3 or reply[0] != TOPIC or reply[1] != b"echo-reply":
                raise ValueError(f"malformed echo reply: {reply!r}")
            (echoed,) = struct.unpack("<q", reply[2])
            echo_values.append(echoed)
    finally:
        req.close()
        thread.join(timeout=10)
        rep.close()
        context.term()
    if server_errors:
        raise ValueError(f"REP server failed: {server_errors}")
    if thread.is_alive():
        raise ValueError("REP server thread did not finish")
    return {
        "s21_db": s21_db,
        "echo_values": echo_values,
        "frame_counts_ok": frame_counts == [3] * (1 + ECHO_COUNT),
    }


def _validated_quantity_evidence(result: SimulationResult) -> QuantityEvidence | None:
    """Validate an executed result from its own data; never trust the flag."""

    if result.solver != "pyzmq" or result.status != "executed":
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
        assessment = assess_pyzmq_run(run_record)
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
            quantity="pyzmq REQ/REP echo sum vs predeclared 328350 "
            "(100 round trips of i*i), with the 21-point notch reply "
            "checked against the analytic Lorentzian",
            target_value=float(ECHO_SUM),
            target_unit="count",
            extracted_value=float(assessment.echo_sum),
            extracted_unit="count",
            error_percent=0.0,
            # Exact integer anchor; the contract requires a positive
            # tolerance, so state the smallest meaningful one.
            tolerance_percent=1e-9,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"pyzmq {PYZMQ_VERSION} (libzmq {LIBZMQ_VERSION})",
            parser="textlayout.solvers.pyzmq_adapter.PyZmqAdapter.parse",
            output_files=output_files,
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class PyZmqAdapter:
    """Fixed-probe PyZMQ adapter satisfying ``SolverAdapter``."""

    name: str = "pyzmq"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_pyzmq(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return pyzmq_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed messaging smoke-case input; no sockets yet."""

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="pyzmq",
                readiness_level=0,
                reason=f"pyzmq probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="pyzmq",
                readiness_level=0,
                reason=f"pyzmq probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        payload = out / "pyzmq_smoke_input.json"
        payload.write_text(default_input().model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="pyzmq",
            readiness_level=2,
            reason="pyzmq messaging probe input prepared; no sockets opened.",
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
        """Run the REQ/REP probe with PyZMQ and compare against truth.

        ``executable`` is accepted for protocol conformance only: this
        adapter executes in-process. The installation executed is the
        one :func:`discover_pyzmq` selects.
        """

        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="pyzmq",
                readiness_level=prepared.readiness_level,
                reason="Prepared pyzmq run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = PyZmqInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="pyzmq",
                readiness_level=prepared.readiness_level,
                reason=f"pyzmq probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if inputs != default_input():
            return SimulationResult(
                status="failed",
                solver="pyzmq",
                readiness_level=prepared.readiness_level,
                reason="pyzmq probe input is not the fixed smoke case.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="pyzmq",
                readiness_level=prepared.readiness_level,
                reason="PyZMQ 27.3.0 is not installed; returning SKIPPED_SOLVER_ABSENT.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        zmq_module = _import_zmq(executable)
        if zmq_module is None:
            return SimulationResult(
                status="skipped",
                solver="pyzmq",
                readiness_level=prepared.readiness_level,
                reason=(
                    "zmq is not importable (discovery selected no "
                    "installation); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            libzmq_version = str(zmq_module.zmq_version())
            probe = _run_probe(zmq_module)
        except Exception as exc:  # noqa: BLE001 - tool failure is a failed result
            return SimulationResult(
                status="failed",
                solver="pyzmq",
                readiness_level=prepared.readiness_level,
                reason=f"pyzmq probe execution failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        s21_db: list[float] = probe["s21_db"]
        echo_values: list[int] = probe["echo_values"]
        gates = gate_results(
            version=PYZMQ_VERSION,
            libzmq_version=libzmq_version,
            frequencies=list(FREQUENCIES_GHZ),
            s21_db=s21_db,
            echo_values=echo_values,
            frame_counts_ok=bool(probe["frame_counts_ok"]),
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
            "schema": "textlayout.pyzmq-messaging-run.v1",
            "pyzmq_version": PYZMQ_VERSION,
            "libzmq_version": libzmq_version,
            "command": inputs.command,
            "endpoint": ENDPOINT,
            "frequencies_ghz": list(FREQUENCIES_GHZ),
            "s21_db": s21_db,
            "max_abs_s21_error_db": max_err,
            "echo_values": echo_values,
            "echo_sum": sum(echo_values),
            "echo_sha256": echo_payload_sha256(echo_values),
            "frame_counts_ok": bool(probe["frame_counts_ok"]),
            "payload_file": inputs.payload_file,
            "payload_bytes": len(payload_bytes),
            "payload_sha256": hashlib.sha256(payload_bytes).hexdigest(),
            "gates": gates,
            "all_gates_pass": all_pass,
            "runtime_seconds": time.perf_counter() - started,
        }
        run_path = out / "pyzmq_run.json"
        run_path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        artifacts.update({"run": str(run_path), "payload": str(payload_path)})
        quantities: dict[str, Any] = {
            "all_gates_pass": all_pass,
            "gate_count": len(gates),
            "libzmq_version": libzmq_version,
            "s21_min_db": min(s21_db),
            "s21_min_index": s21_db.index(min(s21_db)),
            "max_abs_s21_error_db": max_err,
            "echo_count": len(echo_values),
            "echo_sum": sum(echo_values),
            "echo_sha256": record["echo_sha256"],
            "payload_bytes": len(payload_bytes),
            "payload_sha256": record["payload_sha256"],
        }
        return SimulationResult(
            status="executed",
            solver="pyzmq",
            readiness_level=4 if all_pass else 3,
            reason=(
                "pyzmq REQ/REP probe executed; all gates pass."
                if all_pass
                else "pyzmq REQ/REP probe executed; some gates fail."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                float(sum(echo_values)),
                float(ECHO_SUM),
                0.0,
                "pyzmq REQ/REP echo sum vs predeclared 328350",
            ),
            warnings=(
                "Fixed inproc REQ/REP probe only; TCP/IPC transports, "
                "other socket patterns, and CURVE security are out of "
                "scope -- see docs/integrations/pyzmq.md.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"pyzmq {PYZMQ_VERSION} (libzmq {LIBZMQ_VERSION})",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> PyZmqRunAssessment:
        """Read a ``pyzmq_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "pyzmq_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"pyzmq run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("pyzmq run record is not a JSON object")
        return assess_pyzmq_run(record)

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
            "schema": "textlayout.pyzmq-adapter-evidence.v1",
            "solver": "pyzmq",
            "required_pyzmq_version": PYZMQ_VERSION,
            "pyzmq_version": PYZMQ_VERSION,
            "libzmq_version": LIBZMQ_VERSION,
            "wheel_sha256": PYZMQ_WHEEL_SHA256,
            "source_pin": PYZMQ_PIN,
            "quantity": "pyzmq REQ/REP echo sum vs the predeclared 328350 "
            "(100 round trips of i*i), with the 21-point Lorentzian "
            "notch reply checked against the analytic formula and the "
            "retained payload re-parsed with a stdlib struct reader",
            "gates": {"max_abs_s21_error_db": GATE_MAX_ABS_S21_ERROR_DB},
            "quantity_evidence": quantity_evidence,
            "status": status,
        }
