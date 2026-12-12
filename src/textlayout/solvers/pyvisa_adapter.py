"""Typed PyVISA adapter: frontend API probe.

PyVISA is the Python frontend for VISA instrument control: it owns
resource-name parsing, session management, and the query/write/read
API, while a backend (here PyVISA-py, #025) owns the transport. The
bounded scope is the one hardware-free numeric surface the frontend
exposes that can be executed and checked against a source-anchored
reference: the default ``ResourceManager()`` backend selection (no
NI-VISA installed, so it falls back to the pure-Python backend),
``resource_info()`` parsing and canonicalisation of four resource
names, and a SOCKET session to a deterministic local SCPI server
exercising ``query()``, ``query_ascii_values()``, ``write()`` +
``read()`` equivalence, and the ``timeout`` attribute, plus the
frontend error taxonomy for an invalid resource name
(``VisaIOError`` with ``VI_ERROR_INV_RSRC_NAME``). No resource
discovery is performed: ``list_resources()`` / ``list_resources_info()``
send VXI-11 UDP discovery broadcasts to LAN broadcast addresses,
which is network traffic outside this probe's local-only scope; that
surface is documented as remaining scope. No physical instrument,
NI-VISA backend, GPIB, USB, or full-toolkit claim is covered.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import math
import os
import socket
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
from textlayout.solvers.base import require_artifact

PYVISA_SOURCE = "https://github.com/pyvisa/pyvisa"
PYVISA_VERSION = "1.16.2"
PYVISA_LICENSE = "MIT"
PYVISA_ENV_VAR = "TEXTLAYOUT_PYVISA"
PYVISA_CACHE_DIRNAME = "textlayout-pyvisa"

#: The pinned backend used to reach a session (covered by #025 PyVISA-py).
PYVISA_PY_VERSION = "0.8.1"

#: Fixed smoke case (SCPI server behaviour, predeclared).
EXPECTED_IDN = "ACME,MODEL123,SN001,1.0"
EXPECTED_VOLT_V = 1.234
EXPECTED_DC_LIST = (1.0, 2.0, 3.0)
SCPI_HOST = "127.0.0.1"
EXPECTED_TIMEOUT_MS = 5000
EXPECTED_ERROR_CODE = -1073807342  # VI_ERROR_INV_RSRC_NAME

#: Acceptance gates.
GATE_VOLT_REL = 1e-9

#: resource_info() parsing table: (input, interface_type value, class, canonical name).
RESOURCE_INFO_CASES: tuple[tuple[str, int, str | None, str | None], ...] = (
    ("TCPIP::127.0.0.1::5000::SOCKET", 6, "SOCKET", "TCPIP0::127.0.0.1::5000::SOCKET"),
    ("GPIB::1::INSTR", 1, "INSTR", "GPIB0::1::INSTR"),
    ("USB::0x1234::0x5678::SN1::INSTR", 7, "INSTR", "USB0::0x1234::0x5678::SN1::0::INSTR"),
    ("NOT_A_RESOURCE", -1, None, None),
)


class ScpiServer:
    """Deterministic local SCPI server over a TCP socket.

    Serves one connection: ``*IDN?`` returns the predeclared
    identification, ``MEAS:VOLT?`` returns the predeclared voltage,
    ``MEAS:VOLT:DC?`` returns the predeclared comma-separated list,
    anything else returns ``0``. Used as a context manager; the
    ephemeral port is assigned on entry.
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
                    elif cmd == "MEAS:VOLT?":
                        reply = f"{EXPECTED_VOLT_V:.6f}"
                    elif cmd == "MEAS:VOLT:DC?":
                        reply = ",".join(f"{v:.1f}" for v in EXPECTED_DC_LIST)
                    else:
                        reply = "0"
                    try:
                        conn.sendall((reply + "\n").encode("ascii"))
                    except OSError:
                        return


class PyvisaInput(BaseModel):
    """Explicit inputs for the fixed PyVISA frontend smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    expected_idn: str = EXPECTED_IDN
    expected_volt_v: float = Field(default=EXPECTED_VOLT_V, gt=0)
    expected_dc_list: tuple[float, float, float] = EXPECTED_DC_LIST
    expected_timeout_ms: int = Field(default=EXPECTED_TIMEOUT_MS, gt=0)
    expected_error_code: int = EXPECTED_ERROR_CODE
    host: str = SCPI_HOST


class PyvisaRunAssessment(BaseModel):
    """Strict reading of a ``pyvisa_run.json`` produced by this adapter."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(validation_alias="schema", pattern=r"^textlayout\.pyvisa-run\.v1$")
    default_backend_module: str
    default_backend_class: str
    pyvisa_version: str | None
    pyvisa_py_version: str | None
    resource_info_pass: bool
    idn: str
    volt_v: float = Field(ge=0)
    volt_rel_error: float
    dc_list: tuple[float, ...]
    write_read_matches_query: bool
    timeout_ms: int
    error_code: int
    all_gates_pass: bool


def default_input() -> PyvisaInput:
    """The one predeclared smoke case."""

    return PyvisaInput()


def _discovered_import_root(explicit: str | None = None) -> str | None:
    """Import root of the discovered PyVISA installation, or None."""

    package = discover_pyvisa(explicit)
    if package is None:
        return None
    # Resolve: a relative override (e.g. TEXTLAYOUT_PYVISA=vendor)
    # must compare equal to imported modules' absolute __file__
    # origins, or the purge below would evict even the selected
    # installation on every check (Codex P2, PR #134).
    return str(Path(package).parent.resolve())


def _purge_cached_outside(root: str, names: tuple[str, ...]) -> None:
    """Drop cached modules that do not belong to the selected install.

    ``sys.path`` ordering cannot override ``sys.modules``: if another
    caller already imported ``pyvisa`` (or the ``pyvisa_py`` backend)
    from a different installation, ``import_module`` would silently
    return that cached copy and the version check / execution would
    run against the wrong installation. Any cached module whose
    origin is missing (a stub) or outside the selected import root
    is removed so the next import loads the selected installation.
    """

    prefix = root + os.sep
    for name in list(sys.modules):
        if not any(name == n or name.startswith(n + ".") for n in names):
            continue
        module = sys.modules.get(name)
        origin = getattr(module, "__file__", None)
        if origin is None:
            spec = getattr(module, "__spec__", None)
            origin = getattr(spec, "origin", None) if spec is not None else None
        if origin is None or not str(Path(origin).resolve()).startswith(prefix):
            del sys.modules[name]


def _use_discovered(explicit: str | None = None) -> None:
    """Select the discovered installation for import.

    Discovery (explicit path or ``TEXTLAYOUT_PYVISA``) selects the
    installation; without this, the version check and the execution
    below would import ``pyvisa`` from whatever the ambient interpreter
    already sees, ignoring the advertised override and possibly
    checking a different installation than the one found. The root is
    put first on ``sys.path`` and cached frontend/backend modules
    from any other installation are purged (see
    :func:`_purge_cached_outside`).
    """

    root = _discovered_import_root(explicit)
    if root is None:
        return
    while root in sys.path:
        sys.path.remove(root)
    sys.path.insert(0, root)
    _purge_cached_outside(root, ("pyvisa", "pyvisa_py"))


def pyvisa_version(explicit: str | None = None) -> str | None:
    """Top-level ``pyvisa.__version__`` (light import: version only).

    The discovered installation (explicit path or ``TEXTLAYOUT_PYVISA``)
    is put first on ``sys.path`` before importing, so the version checked
    is the version of the installation discovery selected.
    """

    _use_discovered(explicit)
    try:
        module = importlib.import_module("pyvisa")
    except Exception:
        return None
    version = getattr(module, "__version__", None)
    return str(version) if isinstance(version, str) else None


def pyvisa_py_version(explicit: str | None = None) -> str | None:
    """Actual ``pyvisa_py.__version__`` of the backend that will load.

    Read from the loaded backend module itself, never assumed from
    the pin: a different backend version alongside the pinned
    frontend must be recorded as observed and rejected by the gates,
    not silently recorded as the pinned version.
    """

    _use_discovered(explicit)
    try:
        module = importlib.import_module("pyvisa_py")
    except Exception:
        return None
    version = getattr(module, "__version__", None)
    return str(version) if isinstance(version, str) else None


def discover_pyvisa(explicit: str | None = None) -> str | None:
    """Return the installed ``pyvisa`` package directory, or None.

    Order: explicit path, ``TEXTLAYOUT_PYVISA``, then the importable
    ``pyvisa`` module. Discovery never installs, downloads, or
    executes any PyVISA workload.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(PYVISA_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        package = candidate / "pyvisa" if candidate.name != "pyvisa" else candidate
        if (package / "__init__.py").is_file():
            return str(package)
        if candidate.is_dir() and (candidate / "__init__.py").is_file():
            return str(candidate)
    try:
        spec = importlib.util.find_spec("pyvisa")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def pyvisa_available(explicit: str | None = None) -> bool:
    """True only when the pinned frontend and backend are selected.

    Both pins are checked against the modules that will actually
    load: PyVISA 1.16.2 and the PyVISA-py 0.8.1 backend it drives.
    """

    if discover_pyvisa(explicit) is None:
        return False
    return (
        pyvisa_version(explicit) == PYVISA_VERSION
        and pyvisa_py_version(explicit) == PYVISA_PY_VERSION
    )


def assess_pyvisa_run(run: dict[str, Any]) -> PyvisaRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded values, never trusted
    from the record's own ``all_gates_pass`` flag or stored residuals, so
    a tampered record cannot pass by editing a flag or a residual.
    """

    try:
        measured = run["measured"]
        volt_v = float(measured["volt_v"])
        # Recompute the relative error from the recorded measurement and
        # the predeclared truth; never trust the record's stored residual.
        volt_rel_error = (volt_v - EXPECTED_VOLT_V) / EXPECTED_VOLT_V
        dc_list = tuple(float(v) for v in measured["dc_list"])
        # Recompute the resource-info gate from the recorded rows
        # against the predeclared parsing table; never trust the
        # record's stored resource_info_pass verdict.
        rows = run["resource_info"]
        resource_info_pass = (
            isinstance(rows, list)
            and len(rows) == len(RESOURCE_INFO_CASES)
            and all(
                isinstance(row, dict)
                and row.get("input") == name
                and type(row.get("interface_type")) is int
                and row.get("interface_type") == want_type
                and row.get("resource_class") == want_class
                and row.get("resource_name") == want_canonical
                for row, (name, want_type, want_class, want_canonical) in zip(
                    rows, RESOURCE_INFO_CASES, strict=True
                )
            )
        )
        # Integer observations must be JSON integers: int() would
        # silently truncate 5000.9 / -1073807342.5 into passing
        # values (Codex P2, PR #132).
        timeout_ms = measured["timeout_ms"]
        error_code = measured["error_code"]
        if type(timeout_ms) is not int or type(error_code) is not int:
            raise ValueError(
                "PyVISA run record timeout_ms/error_code must be integers, "
                f"got {timeout_ms!r}/{error_code!r}"
            )
        recorded_pyvisa_version = run.get("pyvisa_version")
        recorded_backend_version = run.get("pyvisa_py_version")
        all_pass = (
            run["default_backend"]["module"] == "pyvisa_py.highlevel"
            and run["default_backend"]["class"] == "PyVisaLibrary"
            and recorded_pyvisa_version == PYVISA_VERSION
            and recorded_backend_version == PYVISA_PY_VERSION
            and resource_info_pass
            and str(measured["idn"]) == EXPECTED_IDN
            and abs(volt_rel_error) <= GATE_VOLT_REL
            and dc_list == EXPECTED_DC_LIST
            and measured["write_read_matches_query"] is True
            and timeout_ms == EXPECTED_TIMEOUT_MS
            and error_code == EXPECTED_ERROR_CODE
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"PyVISA run record is missing required fields: {exc}") from exc
    return PyvisaRunAssessment(
        record_schema=run["schema"],
        default_backend_module=run["default_backend"]["module"],
        default_backend_class=run["default_backend"]["class"],
        pyvisa_version=(
            recorded_pyvisa_version
            if isinstance(recorded_pyvisa_version, str)
            else None
        ),
        pyvisa_py_version=(
            recorded_backend_version
            if isinstance(recorded_backend_version, str)
            else None
        ),
        resource_info_pass=resource_info_pass,
        idn=str(measured["idn"]),
        volt_v=volt_v,
        volt_rel_error=volt_rel_error,
        dc_list=dc_list,
        write_read_matches_query=measured["write_read_matches_query"] is True,
        timeout_ms=timeout_ms,
        error_code=error_code,
        all_gates_pass=all_pass,
    )


def _rel_error(measured: float, truth: float) -> float:
    return (measured - truth) / truth



def _validated_quantity_evidence(result: SimulationResult) -> QuantityEvidence | None:
    """Validate an executed result from its own data; never trust the cached flag.

    The retained run record must exist and re-judge as passing
    through :func:`assess_pyvisa_run` (which recomputes the
    resource-info, voltage, and version gates from the recorded
    rows/values), its values must match the result's extracted
    quantities, and the claim is minted through the shared
    :class:`QuantityEvidence` contract. A forged
    ``all_gates_pass`` flag, or a deleted/corrupted retained
    record, returns None.
    """

    if result.solver != "pyvisa" or result.status != "executed":
        return None
    quantities = result.extracted_quantities
    if quantities.get("all_gates_pass") is not True:
        return None
    if quantities.get("pyvisa_version") != PYVISA_VERSION:
        return None
    if quantities.get("pyvisa_py_version") != PYVISA_PY_VERSION:
        return None
    if quantities.get("default_backend_module") != "pyvisa_py.highlevel":
        return None
    if quantities.get("default_backend_class") != "PyVisaLibrary":
        return None
    if quantities.get("resource_info_pass") is not True:
        return None
    if quantities.get("write_read_matches_query") is not True:
        return None
    if quantities.get("idn") != EXPECTED_IDN:
        return None
    if quantities.get("timeout_ms") != EXPECTED_TIMEOUT_MS:
        return None
    if quantities.get("error_code") != EXPECTED_ERROR_CODE:
        return None
    volt = quantities.get("volt_v")
    if isinstance(volt, bool) or not isinstance(volt, (int, float)):
        return None
    volt_v = float(volt)
    if not math.isfinite(volt_v):
        return None
    rel_error = abs((volt_v - EXPECTED_VOLT_V) / EXPECTED_VOLT_V)
    if rel_error > GATE_VOLT_REL:
        return None
    try:
        dc_list = tuple(float(v) for v in quantities["dc_list"])
    except (KeyError, TypeError, ValueError):
        return None
    if dc_list != EXPECTED_DC_LIST:
        return None
    comparison = result.target_comparison
    if comparison is None or comparison.get("within_tolerance") is not True:
        return None
    run_path = result.artifacts.get("run")
    if not isinstance(run_path, str) or not run_path:
        return None
    try:
        record = json.loads(Path(run_path).read_bytes())
        if not isinstance(record, dict):
            return None
        assessment = assess_pyvisa_run(record)
        if not assessment.all_gates_pass:
            return None
        if assessment.volt_v != volt_v or assessment.dc_list != dc_list:
            return None
        if assessment.idn != quantities.get("idn"):
            return None
        return QuantityEvidence(
            quantity="pyvisa frontend MEAS:VOLT? vs predeclared SCPI truth",
            target_value=EXPECTED_VOLT_V,
            target_unit="V",
            extracted_value=volt_v,
            extracted_unit="V",
            error_percent=rel_error * 100.0,
            tolerance_percent=GATE_VOLT_REL * 100.0,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"pyvisa {PYVISA_VERSION}",
            parser="textlayout.solvers.pyvisa_adapter.PyvisaAdapter.parse",
            output_files=[run_path],
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class PyvisaAdapter:
    """Fixed-probe PyVISA adapter satisfying ``SolverAdapter``."""

    name: str = "pyvisa"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_pyvisa(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return pyvisa_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed PyVISA smoke-case inputs; no session is opened here.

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
                solver="pyvisa",
                readiness_level=0,
                reason=f"PyVISA probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="pyvisa",
                readiness_level=0,
                reason=f"PyVISA probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        payload = out / "pyvisa_input.json"
        payload.write_text(
            default_input().model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        return SimulationResult(
            status="prepared",
            solver="pyvisa",
            readiness_level=2,
            reason="PyVISA frontend probe inputs prepared; no session opened.",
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
        """Run the frontend probe: backend selection, parsing, session API."""

        _ = (executable, timeout_seconds)
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="pyvisa",
                readiness_level=prepared.readiness_level,
                reason="Prepared PyVISA run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = PyvisaInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="pyvisa",
                readiness_level=prepared.readiness_level,
                reason=f"PyVISA probe input is missing or invalid: {exc}",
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
                solver="pyvisa",
                readiness_level=prepared.readiness_level,
                reason=(
                    "PyVISA probe input is not the fixed smoke case; "
                    "only the fixed case is supported."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="pyvisa",
                readiness_level=prepared.readiness_level,
                reason=(
                    "PyVISA 1.16.2 with PyVISA-py 0.8.1 backend is not "
                    "installed; returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # Select the discovered installation (explicit path or
        # TEXTLAYOUT_PYVISA) for the frontend import, so the session
        # runs through the installation discovery found.
        _use_discovered()
        try:
            import pyvisa
            from pyvisa import errors as visa_errors
        except ImportError as exc:
            return SimulationResult(
                status="skipped",
                solver="pyvisa",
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
            # 1. Default backend selection: with no NI-VISA installed,
            # ResourceManager() falls back to the pure-Python backend.
            default_rm = pyvisa.ResourceManager()
            default_backend = default_rm.visalib
            default_module = type(default_backend).__module__
            default_class = type(default_backend).__name__
            default_rm.close()
            # 2. resource_info() parsing and canonicalisation (no I/O).
            rm = pyvisa.ResourceManager("@py")
            resource_info_rows: list[dict[str, Any]] = []
            resource_info_pass = True
            for name, want_type, want_class, want_canonical in RESOURCE_INFO_CASES:
                info = rm.resource_info(name)
                got_type = int(info.interface_type.value)
                row = {
                    "input": name,
                    "interface_type": got_type,
                    "resource_class": info.resource_class,
                    "resource_name": info.resource_name,
                    "alias": info.alias,
                }
                resource_info_rows.append(row)
                if (
                    got_type != want_type
                    or info.resource_class != want_class
                    or info.resource_name != want_canonical
                ):
                    resource_info_pass = False
            # 3. SOCKET session API against the local SCPI server.
            # No resource discovery is performed: list_resources() would
            # send VXI-11 UDP discovery broadcasts to LAN broadcast
            # addresses, which is network traffic outside this probe's
            # local-only scope.
            with ScpiServer(host=inputs.host) as server:
                assert server.port is not None
                resource_name = (
                    f"TCPIP::{inputs.host}::{server.port}::SOCKET"
                )
                resource = rm.open_resource(resource_name)
                resource.timeout = inputs.expected_timeout_ms
                resource.read_termination = "\n"
                resource.write_termination = "\n"
                try:
                    timeout_ms = int(resource.timeout)
                    idn = resource.query("*IDN?").strip()
                    volt_list = resource.query_ascii_values("MEAS:VOLT?")
                    volt_v = float(volt_list[0]) if volt_list else float("nan")
                    dc_list = tuple(
                        float(v)
                        for v in resource.query_ascii_values("MEAS:VOLT:DC?")
                    )
                    queried = resource.query("MEAS:VOLT?").strip()
                    resource.write("MEAS:VOLT?")
                    read_back = resource.read().strip()
                    write_read_matches_query = read_back == queried
                finally:
                    resource.close()
                error_code = 0
                error_name = ""
                try:
                    rm.open_resource("FOO::bar::INSTR")
                except visa_errors.VisaIOError as exc:
                    error_code = int(exc.error_code)
                    error_name = type(exc).__name__
                except Exception as exc:  # noqa: BLE001 - error type is evidence
                    error_code = 0
                    error_name = f"{type(exc).__name__}: {exc}"
                rm.close()
            volt_rel = _rel_error(volt_v, inputs.expected_volt_v)
            backend_version = pyvisa_py_version()
            gates = {
                "backend_version": backend_version == PYVISA_PY_VERSION,
                "default_backend": (
                    default_module == "pyvisa_py.highlevel"
                    and default_class == "PyVisaLibrary"
                ),
                "resource_info": resource_info_pass,
                "idn": idn == inputs.expected_idn,
                "volt": abs(volt_rel) <= GATE_VOLT_REL,
                "dc_list": dc_list == tuple(inputs.expected_dc_list),
                "write_read": write_read_matches_query,
                "timeout": timeout_ms == inputs.expected_timeout_ms,
                "error_code": error_code == inputs.expected_error_code,
            }
            record = {
                "schema": "textlayout.pyvisa-run.v1",
                "engine": (
                    "pyvisa.ResourceManager() + ResourceManager('@py') + "
                    "TCPIP::127.0.0.1::<port>::SOCKET session"
                ),
                "pyvisa_version": pyvisa_version(),
                "pyvisa_py_version": backend_version,
                "default_backend": {"module": default_module, "class": default_class},
                "notes": (
                    "No resource discovery was performed: list_resources() "
                    "sends VXI-11 UDP discovery broadcasts, so it is out "
                    "of this probe's local-only scope. No physical "
                    "instrument was present."
                ),
                "resource_info": resource_info_rows,
                "measured": {
                    "resource_info_pass": resource_info_pass,
                    "idn": idn,
                    "volt_v": volt_v,
                    "volt_rel_error": volt_rel,
                    "dc_list": list(dc_list),
                    "write_read_matches_query": write_read_matches_query,
                    "timeout_ms": timeout_ms,
                    "error_code": error_code,
                    "error_name": error_name,
                },
                "expected": {
                    "idn": inputs.expected_idn,
                    "volt_v": inputs.expected_volt_v,
                    "dc_list": list(inputs.expected_dc_list),
                    "timeout_ms": inputs.expected_timeout_ms,
                    "error_code": inputs.expected_error_code,
                },
                "gates": {"volt_rel": GATE_VOLT_REL},
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "resource_name": resource_name,
            }
            run_path = out / "pyvisa_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "PyVISA run record")
        except (OSError, ValueError, RuntimeError, visa_errors.VisaIOError) as exc:
            return SimulationResult(
                status="failed",
                solver="pyvisa",
                readiness_level=prepared.readiness_level,
                reason=f"PyVISA frontend probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "default_backend_module": default_module,
            "default_backend_class": default_class,
            "resource_info_pass": resource_info_pass,
            "idn": idn,
            "volt_v": volt_v,
            "volt_rel_error": volt_rel,
            "dc_list": dc_list,
            "write_read_matches_query": write_read_matches_query,
            "timeout_ms": timeout_ms,
            "error_code": error_code,
            "all_gates_pass": all_pass,
            "expected_idn": inputs.expected_idn,
            "expected_volt_v": inputs.expected_volt_v,
            "pyvisa_version": record["pyvisa_version"],
            "pyvisa_py_version": record["pyvisa_py_version"],
        }
        artifacts.update({"run": str(out / "pyvisa_run.json")})
        return SimulationResult(
            status="executed",
            solver="pyvisa",
            readiness_level=4 if all_pass else 3,
            reason=(
                "PyVISA 1.16.2 frontend probe executed; backend selection, "
                "resource-info parsing, session API and error taxonomy "
                "within gates."
                if all_pass
                else "PyVISA 1.16.2 frontend probe executed; one or more gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=(
                target_comparison(
                volt_v, inputs.expected_volt_v, GATE_VOLT_REL * 100.0, "MEAS:VOLT?"
                )
                if all_pass
                else None
            ),
            warnings=(
                "Local deterministic SCPI server, not a physical instrument; "
                "no resource discovery performed.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"pyvisa {record['pyvisa_version']}",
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

    def parse(self, output: Path) -> PyvisaRunAssessment:
        """Read a ``pyvisa_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "pyvisa_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"PyVISA run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("PyVISA run record is not a JSON object")
        return assess_pyvisa_run(record)

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result re-validates from its retained record.

        See :func:`_validated_quantity_evidence`: the cached flag
        alone can never mint ``PHYSICS_VERIFIED``.
        """

        return _validated_quantity_evidence(result) is not None

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the PyVISA frontend selected the
        pure-Python backend by default, parsed and canonicalised four
        resource names, and drove a SOCKET session to a deterministic
        local SCPI server through query / ASCII-values / write+read /
        timeout, with the invalid-name error taxonomy confirmed. No
        physical instrument, resource discovery, NI-VISA, or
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
            "schema": "textlayout.pyvisa-adapter-evidence.v1",
            "solver": "pyvisa",
            "required_pyvisa_version": PYVISA_VERSION,
            "required_pyvisa_py_version": PYVISA_PY_VERSION,
            "source": PYVISA_SOURCE,
            "license": PYVISA_LICENSE,
            "quantity": "pyvisa frontend API probe: backend selection, resource-info parsing, SOCKET session query/ASCII-values/write-read/timeout, error taxonomy",
            "gates": {"volt_rel": GATE_VOLT_REL},
            "status": status.value,
            "parser": "textlayout.solvers.pyvisa_adapter.PyvisaAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "EXPECTED_DC_LIST",
    "EXPECTED_ERROR_CODE",
    "EXPECTED_IDN",
    "EXPECTED_TIMEOUT_MS",
    "EXPECTED_VOLT_V",
    "GATE_VOLT_REL",
    "PYVISA_CACHE_DIRNAME",
    "PYVISA_ENV_VAR",
    "PYVISA_LICENSE",
    "PYVISA_PY_VERSION",
    "PYVISA_SOURCE",
    "PYVISA_VERSION",
    "RESOURCE_INFO_CASES",
    "PyvisaAdapter",
    "PyvisaInput",
    "PyvisaRunAssessment",
    "ScpiServer",
    "assess_pyvisa_run",
    "default_input",
    "discover_pyvisa",
    "pyvisa_available",
    "pyvisa_py_version",
    "pyvisa_version",
]
