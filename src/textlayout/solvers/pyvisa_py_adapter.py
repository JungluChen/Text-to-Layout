"""Typed PyVISA-py adapter: pure-Python VISA backend probe.

PyVISA-py is the pure-Python backend for PyVISA: it transports VISA
sessions (here a raw TCP/IP SOCKET session) without the NI-VISA binary
driver. The bounded scope is the one hardware-free numeric surface it
exposes that can be executed and checked against a source-anchored
reference: opening a ``TCPIP::127.0.0.1::<port>::SOCKET`` session to a
local deterministic SCPI server, querying identification, a current
reading and the error queue, plus the backend identity itself
(``pyvisa_py.highlevel.PyVisaLibrary``) and the rejection of an unknown
interface name. The frontend API surface (resource discovery semantics,
query behaviour) belongs to #024 PyVISA; this item covers the backend
only. No physical instrument, NI-VISA, GPIB, USB, or full-toolkit claim
is covered.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import socket
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact

PYVISA_PY_SOURCE = "https://github.com/pyvisa/pyvisa-py"
PYVISA_PY_VERSION = "0.8.1"
PYVISA_PY_LICENSE = "MIT"
PYVISA_PY_ENV_VAR = "TEXTLAYOUT_PYVISA_PY"
PYVISA_PY_CACHE_DIRNAME = "textlayout-pyvisa-py"

#: The pinned PyVISA frontend version used to reach this backend.
PYVISA_VERSION = "1.16.2"

#: Fixed smoke case (SCPI server behaviour, predeclared).
EXPECTED_IDN = "ACME,MODEL123,SN001,1.0"
EXPECTED_CURRENT_A = 0.0025
EXPECTED_ERROR = '0,"No error"'
SCPI_HOST = "127.0.0.1"

#: Acceptance gates.
GATE_CURRENT_REL = 1e-9


class ScpiServer:
    """Deterministic local SCPI server over a TCP socket.

    Serves one connection: ``*IDN?`` returns the predeclared
    identification, ``MEAS:CURR?`` returns the predeclared current,
    ``SYST:ERR?`` returns the empty error queue, anything else returns
    ``0``. Used as a context manager; the ephemeral port is assigned on
    entry.
    """

    def __init__(self, host: str = SCPI_HOST) -> None:
        self._host = host
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._server: socket.socket | None = None
        self.port: int | None = None

    def __enter__(self) -> ScpiServer:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((self._host, 0))
        server.listen(1)
        self._server = server
        self.port = server.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._server is not None:
            try:
                probe = socket.create_connection(
                    (self._host, self.port), timeout=1
                )
                probe.close()
            except OSError:
                pass
            self._server.close()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _serve(self) -> None:
        assert self._server is not None
        try:
            conn, _ = self._server.accept()
        except OSError:
            return
        with conn:
            conn.settimeout(10)
            buf = b""
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(4096)
                except (OSError, socket.timeout):
                    break
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    cmd = line.decode("ascii", "replace").strip()
                    if cmd == "*IDN?":
                        reply = EXPECTED_IDN
                    elif cmd == "MEAS:CURR?":
                        reply = f"{EXPECTED_CURRENT_A:.6f}"
                    elif cmd == "SYST:ERR?":
                        reply = EXPECTED_ERROR
                    else:
                        reply = "0"
                    try:
                        conn.sendall((reply + "\n").encode("ascii"))
                    except OSError:
                        return


class PyvisaPyInput(BaseModel):
    """Explicit inputs for the fixed PyVISA-py smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    expected_idn: str = EXPECTED_IDN
    expected_current_a: float = Field(default=EXPECTED_CURRENT_A, gt=0)
    expected_error: str = EXPECTED_ERROR
    host: str = SCPI_HOST


class PyvisaPyRunAssessment(BaseModel):
    """Strict reading of a ``pyvisa_py_run.json`` produced by this adapter."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(validation_alias="schema", pattern=r"^textlayout\.pyvisa-py-run\.v1$")
    backend_module: str
    backend_class: str
    idn: str
    current_a: float = Field(ge=0)
    error_queue: str
    current_rel_error: float
    negative_control_raised: bool
    negative_control_error: str
    all_gates_pass: bool


def default_input() -> PyvisaPyInput:
    """The one predeclared smoke case."""

    return PyvisaPyInput()


def _discovered_import_root(explicit: str | None = None) -> str | None:
    """Import root of the discovered PyVISA-py installation, or None."""

    package = discover_pyvisa_py(explicit)
    if package is None:
        return None
    return str(Path(package).parent)


def _use_discovered(explicit: str | None = None) -> None:
    """Put the discovered installation first on ``sys.path``.

    Discovery (explicit path or ``TEXTLAYOUT_PYVISA_PY``) selects the
    installation; without this, the version check and the execution
    below would import ``pyvisa_py`` / ``pyvisa`` from whatever the
    ambient interpreter already sees, ignoring the advertised override
    and possibly checking a different installation than the one found.
    """

    root = _discovered_import_root(explicit)
    if root is not None and root not in sys.path:
        sys.path.insert(0, root)


def pyvisa_py_version(explicit: str | None = None) -> str | None:
    """Top-level ``pyvisa_py.__version__`` (light import: version only).

    The discovered installation (explicit path or ``TEXTLAYOUT_PYVISA_PY``)
    is put first on ``sys.path`` before importing, so the version checked
    is the version of the installation discovery selected.
    """

    _use_discovered(explicit)
    try:
        module = importlib.import_module("pyvisa_py")
    except Exception:
        return None
    version = getattr(module, "__version__", None)
    return str(version) if isinstance(version, str) else None


def discover_pyvisa_py(explicit: str | None = None) -> str | None:
    """Return the installed ``pyvisa_py`` package directory, or None.

    Order: explicit path, ``TEXTLAYOUT_PYVISA_PY``, then the importable
    ``pyvisa_py`` module. Discovery never installs, downloads, or
    executes any PyVISA-py workload.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(PYVISA_PY_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        package = candidate / "pyvisa_py" if candidate.name != "pyvisa_py" else candidate
        if (package / "__init__.py").is_file():
            return str(package)
        if candidate.is_dir() and (candidate / "__init__.py").is_file():
            return str(candidate)
    try:
        spec = importlib.util.find_spec("pyvisa_py")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def pyvisa_py_available(explicit: str | None = None) -> bool:
    """True only when the pinned PyVISA-py 0.8.1 package is discoverable."""

    if discover_pyvisa_py(explicit) is None:
        return False
    return pyvisa_py_version(explicit) == PYVISA_PY_VERSION


def assess_pyvisa_py_run(run: dict[str, Any]) -> PyvisaPyRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded values, never trusted
    from the record's own ``all_gates_pass`` flag, so a tampered record
    cannot pass by editing the flag.
    """

    try:
        measured = run["measured"]
        current_a = float(measured["current_a"])
        # Recompute the relative error from the recorded measurement and
        # the predeclared truth; never trust the record's own stored
        # residual, or a tampered current with a stale 0.0 error passes.
        current_rel_error = (current_a - EXPECTED_CURRENT_A) / EXPECTED_CURRENT_A
        all_pass = (
            run["backend"]["module"] == "pyvisa_py.highlevel"
            and run["backend"]["class"] == "PyVisaLibrary"
            and str(measured["idn"]) == EXPECTED_IDN
            and abs(current_rel_error) <= GATE_CURRENT_REL
            and str(measured["error_queue"]) == EXPECTED_ERROR
            and measured["negative_control_raised"] is True
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"PyVISA-py run record is missing required fields: {exc}") from exc
    return PyvisaPyRunAssessment(
        record_schema=run["schema"],
        backend_module=run["backend"]["module"],
        backend_class=run["backend"]["class"],
        idn=str(measured["idn"]),
        current_a=current_a,
        error_queue=str(measured["error_queue"]),
        current_rel_error=current_rel_error,
        negative_control_raised=measured["negative_control_raised"] is True,
        negative_control_error=str(measured["negative_control_error"]),
        all_gates_pass=all_pass,
    )


def _rel_error(measured: float, truth: float) -> float:
    return (measured - truth) / truth


@dataclass(frozen=True, slots=True)
class PyvisaPyAdapter:
    """Fixed-probe PyVISA-py adapter satisfying ``SolverAdapter``."""

    name: str = "pyvisa-py"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_pyvisa_py(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return pyvisa_py_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed PyVISA-py smoke-case inputs; no session is opened here.

        ``spec``/``geometry``/``technology`` are accepted for protocol
        conformance only: the bounded scope is one fixed probe, so they do
        not alter the prepared inputs. ``output_dir`` must not exist yet;
        the preparation contract never reuses an existing directory.
        """

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="pyvisa-py",
                readiness_level=0,
                reason=f"PyVISA-py probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="pyvisa-py",
                readiness_level=0,
                reason=f"PyVISA-py probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        payload = out / "pyvisa_py_input.json"
        payload.write_text(
            default_input().model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        return SimulationResult(
            status="prepared",
            solver="pyvisa-py",
            readiness_level=2,
            reason="PyVISA-py backend probe inputs prepared; no session opened.",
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
        """Open a SOCKET session through the pyvisa-py backend and query it."""

        _ = (executable, timeout_seconds)
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="pyvisa-py",
                readiness_level=prepared.readiness_level,
                reason="Prepared PyVISA-py run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = PyvisaPyInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="pyvisa-py",
                readiness_level=prepared.readiness_level,
                reason=f"PyVISA-py probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if inputs != default_input():
            # Fixed probe: a prepared input that changes any
            # predeclared value is rejected before execution, so
            # execution can never certify a different case than
            # parse()/evidence claim (Codex P2, PR #133 class).
            return SimulationResult(
                status="failed",
                solver="pyvisa-py",
                readiness_level=prepared.readiness_level,
                reason=(
                    "PyVISA-py probe input is not the fixed smoke case; "
                    "only the fixed case is supported."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="pyvisa-py",
                readiness_level=prepared.readiness_level,
                reason=(
                    "PyVISA-py 0.8.1 is not installed; returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # Select the discovered installation (explicit path or
        # TEXTLAYOUT_PYVISA_PY) for the frontend import too, so the
        # session runs through the installation discovery found.
        _use_discovered()
        try:
            import pyvisa
        except ImportError as exc:
            return SimulationResult(
                status="skipped",
                solver="pyvisa-py",
                readiness_level=prepared.readiness_level,
                reason=(
                    "PyVISA frontend is not importable "
                    f"({type(exc).__name__}: {exc}); returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            with ScpiServer(host=inputs.host) as server:
                assert server.port is not None
                rm = pyvisa.ResourceManager("@py")
                backend = rm.visalib
                backend_module = type(backend).__module__
                backend_class = type(backend).__name__
                # No resource discovery is performed here: the probe opens
                # only the known loopback resource. list_resources()
                # would send VXI-11 UDP discovery broadcasts to LAN
                # broadcast addresses, which is network traffic outside
                # this probe's local-only scope.
                resource_name = (
                    f"TCPIP::{inputs.host}::{server.port}::SOCKET"
                )
                resource = rm.open_resource(resource_name)
                resource.timeout = 5000
                resource.read_termination = "\n"
                resource.write_termination = "\n"
                try:
                    idn = resource.query("*IDN?").strip()
                    current_raw = resource.query("MEAS:CURR?").strip()
                    error_queue = resource.query("SYST:ERR?").strip()
                finally:
                    resource.close()
                negative_raised = False
                negative_error = ""
                try:
                    rm.open_resource("FOO::bar::INSTR")
                except Exception as exc:  # noqa: BLE001 - error type is evidence
                    negative_raised = True
                    negative_error = f"{type(exc).__name__}: {exc}"
                rm.close()
            current_a = float(current_raw)
            current_rel = _rel_error(current_a, inputs.expected_current_a)
            gates = {
                "backend_identity": (
                    backend_module == "pyvisa_py.highlevel"
                    and backend_class == "PyVisaLibrary"
                ),
                "idn": idn == inputs.expected_idn,
                "current": abs(current_rel) <= GATE_CURRENT_REL,
                "error_queue": error_queue == inputs.expected_error,
                "negative_control": negative_raised,
            }
            record = {
                "schema": "textlayout.pyvisa-py-run.v1",
                "engine": (
                    "pyvisa.ResourceManager('@py') + "
                    "TCPIP::127.0.0.1::<port>::SOCKET session through "
                    "pyvisa_py.highlevel.PyVisaLibrary"
                ),
                "pyvisa_py_version": pyvisa_py_version(),
                "pyvisa_version": pyvisa.__version__,
                "backend": {"module": backend_module, "class": backend_class},
                "notes": (
                    "No resource discovery was performed: the probe opens "
                    "only the known loopback resource, so it generates no "
                    "LAN discovery traffic. No physical instrument was "
                    "present."
                ),
                "measured": {
                    "idn": idn,
                    "current_a": current_a,
                    "current_raw": current_raw,
                    "current_rel_error": current_rel,
                    "error_queue": error_queue,
                    "negative_control_raised": negative_raised,
                    "negative_control_error": negative_error,
                },
                "expected": {
                    "idn": inputs.expected_idn,
                    "current_a": inputs.expected_current_a,
                    "error_queue": inputs.expected_error,
                },
                "gates": {"current_rel": GATE_CURRENT_REL},
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "resource_name": resource_name,
            }
            run_path = out / "pyvisa_py_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "PyVISA-py run record")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="pyvisa-py",
                readiness_level=prepared.readiness_level,
                reason=f"PyVISA-py backend probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "backend_module": backend_module,
            "backend_class": backend_class,
            "idn": idn,
            "current_a": current_a,
            "current_rel_error": current_rel,
            "error_queue": error_queue,
            "negative_control_raised": negative_raised,
            "all_gates_pass": all_pass,
            "expected_idn": inputs.expected_idn,
            "expected_current_a": inputs.expected_current_a,
            "pyvisa_py_version": record["pyvisa_py_version"],
            "pyvisa_version": record["pyvisa_version"],
        }
        artifacts.update({"run": str(out / "pyvisa_py_run.json")})
        return SimulationResult(
            status="executed",
            solver="pyvisa-py",
            readiness_level=4 if all_pass else 3,
            reason=(
                "PyVISA-py 0.8.1 backend probe executed; backend identity, "
                "SCPI replies and negative control within gates."
                if all_pass
                else "PyVISA-py 0.8.1 backend probe executed; one or more gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=(
                target_comparison(
                current_a, inputs.expected_current_a, GATE_CURRENT_REL * 100.0, "MEAS:CURR?"
                )
                if all_pass
                else None
            ),
            warnings=(
                "Local deterministic SCPI server, not a physical instrument; "
                "no NI-VISA backend exercised.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"pyvisa-py {record['pyvisa_py_version']}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(
            prepared, executable=executable, timeout_seconds=timeout_seconds
        )

    def parse(self, output: Path) -> PyvisaPyRunAssessment:
        """Read a ``pyvisa_py_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "pyvisa_py_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"PyVISA-py run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("PyVISA-py run record is not a JSON object")
        return assess_pyvisa_py_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "pyvisa-py"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the pure-Python PyVISA-py backend opened
        a SOCKET session to a deterministic local SCPI server and the
        replies matched the predeclared values, with the backend
        identity confirmed. No physical instrument, NI-VISA, or
        full-toolkit claim is implied.
        """

        if result.status == "skipped":
            status = EvidenceStatus.SKIPPED_SOLVER_ABSENT
        elif result.status == "prepared":
            status = EvidenceStatus.SIMULATION_INPUT_PREPARED
        elif result.status == "failed":
            status = EvidenceStatus.FAILED
        elif self.verify(result):
            status = EvidenceStatus.PHYSICS_VERIFIED
        elif result.status == "executed":
            status = EvidenceStatus.SIMULATION_INVALID
        else:
            status = EvidenceStatus.FAILED
        return {
            "schema": "textlayout.pyvisa-py-adapter-evidence.v1",
            "solver": "pyvisa-py",
            "required_pyvisa_py_version": PYVISA_PY_VERSION,
            "required_pyvisa_version": PYVISA_VERSION,
            "source": PYVISA_PY_SOURCE,
            "license": PYVISA_PY_LICENSE,
            "quantity": "pyvisa-py backend SOCKET session: SCPI replies vs predeclared values + backend identity",
            "gates": {"current_rel": GATE_CURRENT_REL},
            "status": status.value,
            "parser": "textlayout.solvers.pyvisa_py_adapter.PyvisaPyAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "EXPECTED_CURRENT_A",
    "EXPECTED_ERROR",
    "EXPECTED_IDN",
    "GATE_CURRENT_REL",
    "PYVISA_PY_CACHE_DIRNAME",
    "PYVISA_PY_ENV_VAR",
    "PYVISA_PY_LICENSE",
    "PYVISA_PY_SOURCE",
    "PYVISA_PY_VERSION",
    "PYVISA_VERSION",
    "PyvisaPyAdapter",
    "PyvisaPyInput",
    "PyvisaPyRunAssessment",
    "ScpiServer",
    "assess_pyvisa_py_run",
    "default_input",
    "discover_pyvisa_py",
    "pyvisa_py_available",
    "pyvisa_py_version",
]
