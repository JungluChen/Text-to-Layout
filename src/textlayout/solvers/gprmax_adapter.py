"""Typed gprMax adapter: A-scan reflection probe.

gprMax is the open-source finite-difference time-domain (FDTD) solver
for electromagnetic wave propagation, maintained as ``gprmax/gprMax``
(PyPI ``gprMax``, currently 4.0.2). The bounded scope is the one
hardware-free numeric surface it exposes that can be executed on this
machine and checked against a source-backed reference: the official
gprMax tutorial case "A-scan from a metal cylinder"
(``examples/gpr/basic/cylinder_Ascan_2D.in``) -- a single trace from a
perfect-electric-conductor cylinder buried in a dielectric half-space
(``eps_r = 6``), driven by a 1.5 GHz Ricker Hertzian dipole. The
tutorial documentation states the direct wave occupies ~0.5-1.5 ns
and the reflected wavelet ~1.8-2.6 ns with opposite polarity, and
gives the two-way travel time to the cylinder as
``0.180 / (c / sqrt(6))`` (about 1.5 ns). The adapter gates on those
documented windows and on the first-principles peak-time difference:
the direct and reflected peaks share the Ricker wavelet delay, so
their difference measures pure propagation time and gates directly
against the analytic value. B-scans, antenna models, dispersive
media, subgrids, GPU/MPI execution, and the rest of the toolkit are
out of scope.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.simulation.runners import find_executable
from textlayout.solvers.base import require_artifact, run_subprocess

GPRMAX_SOURCE = "https://github.com/gprmax/gprMax"
GPRMAX_VERSION = "4.0.2"
GPRMAX_COMMIT = "947f5da2247ce5e78d2fe218b92a2413f890e9c8"
GPRMAX_WHEEL_SHA256 = (
    "fada3daa2143181535030e406feefebbac3d3ca80dfd296aa1644b119dcd6587"
)
GPRMAX_ENV_VAR = "TEXTLAYOUT_GPRMAX"
GPRMAX_CACHE_DIRNAME = "textlayout-gprmax"

#: Fixed smoke case: the official gprMax tutorial input
#: ``examples/gpr/basic/cylinder_Ascan_2D.in`` at ``v.4.0.2``. The
#: auxiliary ``#geometry_view`` visualisation line is omitted; the
#: physics input is otherwise verbatim.
SPEED_OF_LIGHT_M_PER_S = 299792458.0
EPS_R = 6.0
PHASE_VELOCITY_M_PER_S = SPEED_OF_LIGHT_M_PER_S / math.sqrt(EPS_R)
TX_M = (0.100, 0.170)
RX_M = (0.140, 0.170)
CYLINDER_CENTRE_M = (0.120, 0.080)
CYLINDER_RADIUS_M = 0.010
RICKER_CENTRE_FREQUENCY_HZ = 1.5e9
TIME_WINDOW_NS = 3.0
DX_M = 0.002

#: Documented signal windows from the gprMax tutorial text: the
#: direct wave occupies ~0.5-1.5 ns and the reflected wavelet
#: ~1.8-2.6 ns with opposite polarity.
DIRECT_WINDOW_NS = (0.5, 1.5)
REFLECTED_WINDOW_NS = (1.8, 2.6)

#: Acceptance gate for the peak-time difference against the analytic
#: value. Set after the isolated 4.0.2 run on this machine (see
#: ``docs/integrations/gprmax.md``); the gate sits ~1.8x above the
#: observed error while still rejecting a wrong geometry,
#: permittivity, or source.
GATE_MAX_REL_PEAK_TIME_DIFFERENCE_ERROR = 0.10
#: A PEC-cylinder reflection must carry a substantial fraction of the
#: direct-wave amplitude; the floor sits 4x below the observed ratio.
MIN_REFLECTED_AMPLITUDE_FRACTION = 0.10

_VERSION_RE = re.compile(r"(\d+\.\d+\.\d+)")
_GPRMAX_NAMES = ("gprmax", "gprMax")


def phase_velocity_m_per_s(eps_r: float = EPS_R) -> float:
    """Phase velocity ``c / sqrt(eps_r)`` of a lossless dielectric."""

    return SPEED_OF_LIGHT_M_PER_S / math.sqrt(eps_r)


def direct_travel_time_ns() -> float:
    """Ground-wave travel time from transmitter to receiver, in ns."""

    path_m = math.hypot(RX_M[0] - TX_M[0], RX_M[1] - TX_M[1])
    return path_m / PHASE_VELOCITY_M_PER_S * 1e9


def two_way_travel_time_ns() -> float:
    """Two-way travel time to the cylinder centre, in ns.

    The tutorial text gives this as ``0.180 / (c / sqrt(6))``, about
    1.5 ns, for the 0.184 m round trip via the cylinder centre.
    """

    leg_m = math.hypot(
        CYLINDER_CENTRE_M[0] - TX_M[0], CYLINDER_CENTRE_M[1] - TX_M[1]
    )
    return 2.0 * leg_m / PHASE_VELOCITY_M_PER_S * 1e9


def analytic_peak_time_difference_ns() -> float:
    """Analytic direct-to-reflected peak-time difference, in ns.

    Both peaks carry the same Ricker-wavelet delay, so the delay
    cancels in the difference and only propagation time remains.
    """

    return two_way_travel_time_ns() - direct_travel_time_ns()


def input_file_text() -> str:
    """Return the ``cylinder_Ascan_2D.in`` contents for the fixed smoke case.

    The official gprMax tutorial input ``examples/gpr/basic/
    cylinder_Ascan_2D.in`` at ``v.4.0.2`` (blob sha
    ``76f3cabb738538bc5f242d6f1d252c40209abaac``), with only the
    auxiliary ``#geometry_view`` visualisation line omitted. The
    physics input is otherwise verbatim.
    """

    return (
        '#title: A-scan from a metal cylinder buried in a dielectric half-space\n#domain_mode: TM'
        '\n#domain: 0.240 0.210 inf\n#dx_dy_dz: 0.002 0.002 0.002\n#time_window: 3e-9\n\n#materia'
        'l: 6 0 1 0 half_space\n\n#waveform: ricker 1 1.5e9 my_ricker\n#hertzian_dipole: z 0.100 '
        '0.170 inf my_ricker\n#rx: 0.140 0.170 inf\n\n#box: 0 0 0 0.240 0.170 inf half_space\n#cy'
        'linder: 0.120 0.080 0 0.120 0.080 inf 0.010 pec\n'
    )


def extract_trace_script_text() -> str:
    """Return the ``extract_trace.py`` contents.

    A small stdlib-plus-h5py script, run with the discovered gprMax
    Python (which bundles h5py as a gprMax dependency), that reads the
    solver-owned ``.h5`` output and dumps the receiver Ez trace as
    ``gprmax_trace.json`` so the adapter can parse solver output
    without depending on h5py in the repository environment.
    """

    return (
        '"""Extract the receiver Ez trace from a gprMax .h5 output (stdlib + h5py)."""\nimport js'
        'on\nimport sys\n\nimport h5py\n\nh5_path, out_path = sys.argv[1], sys.argv[2]\nwith h5py'
        '.File(h5_path, "r") as fh:\n    dt = float(fh.attrs["dt"])\n    iterations = int(fh.attr'
        's["Iterations"])\n    version = str(fh.attrs["gprMax"])\n    title = str(fh.attrs["Title'
        '"])\n    ez = [float(v) for v in fh["rxs/rx1/Ez"][:]]\nif len(ez) != iterations:\n    ra'
        'ise ValueError(f"Ez length {len(ez)} != Iterations {iterations}")\nrecord = {\n    "sche'
        'ma": "textlayout.gprmax-trace.v1",\n    "gprmax_version": version,\n    "title": title,'
        '\n    "dt_s": dt,\n    "iterations": iterations,\n    "times_ns": [i * dt * 1e9 for i in'
        ' range(iterations)],\n    "ez": ez,\n}\nwith open(out_path, "w", encoding="utf-8") as fp'
        ':\n    json.dump(record, fp, indent=2)\n    fp.write("\\n")\n'
    )


class GprMaxInput(BaseModel):
    """Explicit inputs for the fixed A-scan smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    gprmax_version: str = Field(default=GPRMAX_VERSION, pattern=r"^4\.0\.2$")
    gprmax_commit: str = Field(default=GPRMAX_COMMIT, min_length=40, max_length=40)
    wheel_sha256: str = Field(default=GPRMAX_WHEEL_SHA256, min_length=64, max_length=64)
    input_file: str = Field(default="cylinder_Ascan_2D.in")
    eps_r: float = Field(default=EPS_R, gt=0)
    phase_velocity_m_per_s: float = Field(default=PHASE_VELOCITY_M_PER_S, gt=0)
    tx_m: tuple[float, float] = Field(default=TX_M)
    rx_m: tuple[float, float] = Field(default=RX_M)
    cylinder_centre_m: tuple[float, float] = Field(default=CYLINDER_CENTRE_M)
    cylinder_radius_m: float = Field(default=CYLINDER_RADIUS_M, gt=0)
    ricker_centre_frequency_hz: float = Field(
        default=RICKER_CENTRE_FREQUENCY_HZ, gt=0
    )
    time_window_ns: float = Field(default=TIME_WINDOW_NS, gt=0)
    dx_m: float = Field(default=DX_M, gt=0)
    direct_window_ns: tuple[float, float] = Field(default=DIRECT_WINDOW_NS)
    reflected_window_ns: tuple[float, float] = Field(default=REFLECTED_WINDOW_NS)
    analytic_peak_time_difference_ns: float = Field(
        default=analytic_peak_time_difference_ns(), gt=0
    )


@dataclass(frozen=True, slots=True)
class GprMaxPeaks:
    """Direct and reflected Ez peaks found in the documented windows."""

    direct_time_ns: float
    direct_ez: float
    direct_index: int
    reflected_time_ns: float
    reflected_ez: float
    reflected_index: int

    @property
    def observed_difference_ns(self) -> float:
        return self.reflected_time_ns - self.direct_time_ns

    @property
    def reflected_over_direct_amplitude(self) -> float:
        return abs(self.reflected_ez) / abs(self.direct_ez)


class GprMaxRunAssessment(BaseModel):
    """Strict reading of a ``gprmax_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.gprmax-ascan-run\.v1$",
    )
    direct_peak_time_ns: float
    reflected_peak_time_ns: float
    observed_peak_time_difference_ns: float
    analytic_peak_time_difference_ns: float = Field(gt=0)
    rel_peak_time_difference_error: float = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> GprMaxInput:
    """The one predeclared smoke case, from the module-level truth."""

    return GprMaxInput()


def parse_trace_record(record: dict[str, Any]) -> tuple[list[float], list[float]]:
    """Extract ``(times_ns, ez)`` from a ``gprmax_trace.json`` record.

    The record is solver output (the receiver Ez time history read
    from the ``.h5`` file); a record that is not a JSON object, has
    the wrong schema or version, or carries non-finite values, a
    non-increasing time grid, or a length mismatch is a hard parser
    failure, never a number.
    """

    if not isinstance(record, dict):
        raise ValueError("gprMax trace record is not a JSON object")
    if record.get("schema") != "textlayout.gprmax-trace.v1":
        raise ValueError(f"unexpected gprMax trace schema: {record.get('schema')!r}")
    if record.get("gprmax_version") != GPRMAX_VERSION:
        raise ValueError(
            f"unexpected gprMax trace version: {record.get('gprmax_version')!r}"
        )
    times = record.get("times_ns")
    ez = record.get("ez")
    iterations = record.get("iterations")
    if not (isinstance(times, list) and isinstance(ez, list)):
        raise ValueError("gprMax trace record is missing required lists")
    if not isinstance(iterations, int) or len(times) != iterations or len(ez) != iterations:
        raise ValueError(
            f"expected {iterations} trace samples, found "
            f"{len(times)}/{len(ez)}"
        )
    if iterations < 2:
        raise ValueError("gprMax trace record has too few samples")
    times_out: list[float] = []
    ez_out: list[float] = []
    previous = -math.inf
    for raw_t, raw_v in zip(times, ez):
        stamp = float(raw_t)
        value = float(raw_v)
        if not (math.isfinite(stamp) and math.isfinite(value)):
            raise ValueError("non-finite value in gprMax trace record")
        if stamp <= previous:
            raise ValueError("gprMax trace times are not strictly increasing")
        previous = stamp
        times_out.append(stamp)
        ez_out.append(value)
    if times_out[0] != 0.0:
        raise ValueError("gprMax trace does not start at t = 0")
    return times_out, ez_out


def find_peaks(times: list[float], ez: list[float]) -> GprMaxPeaks:
    """Find the direct and reflected Ez peaks in the documented windows.

    Each peak is the largest ``|Ez|`` sample inside its window. A
    window with no samples, or a zero direct peak, is a hard failure.
    """

    found: dict[str, tuple[int, float, float]] = {}
    for label, (lo, hi) in (
        ("direct", DIRECT_WINDOW_NS),
        ("reflected", REFLECTED_WINDOW_NS),
    ):
        best: tuple[int, float, float] | None = None
        for index, (stamp, value) in enumerate(zip(times, ez)):
            if lo <= stamp < hi and (best is None or abs(value) > abs(best[2])):
                best = (index, stamp, value)
        if best is None:
            raise ValueError(f"no gprMax trace samples in {label} window [{lo}, {hi}) ns")
        found[label] = best
    direct_index, direct_time, direct_value = found["direct"]
    reflected_index, reflected_time, reflected_value = found["reflected"]
    if direct_value == 0.0:
        raise ValueError("gprMax direct-wave peak is zero")
    return GprMaxPeaks(
        direct_time_ns=direct_time,
        direct_ez=direct_value,
        direct_index=direct_index,
        reflected_time_ns=reflected_time,
        reflected_ez=reflected_value,
        reflected_index=reflected_index,
    )


def _python_from_candidate(candidate: Path) -> str | None:
    """Resolve a discovery candidate to a gprMax-capable Python, or None.

    A file named ``python``/``python3`` is used as-is; a file named
    ``gprmax``/``gprMax`` resolves to the sibling ``bin/python`` of
    the same prefix; a directory resolves to its ``bin/python``.
    """

    if candidate.is_dir():
        for name in ("python", "python3"):
            python = candidate / "bin" / name
            if python.is_file() and os.access(python, os.X_OK):
                return str(python)
        return None
    if not candidate.is_file():
        return None
    if candidate.name in ("python", "python3"):
        return str(candidate)
    if candidate.name in _GPRMAX_NAMES:
        return _python_from_candidate(candidate.parent.parent)
    return None


def discover_gprmax(explicit: str | None = None) -> str | None:
    """Return the discovered gprMax-capable Python interpreter, or None.

    Order: explicit path, ``TEXTLAYOUT_GPRMAX``, the ``gprmax`` CLI on
    PATH and in the repository ``.tools`` tree (via
    ``textlayout.simulation.runners``; the interpreter is the sibling
    ``bin/python`` of the same prefix), then the isolated install at
    ``$HOME/.cache/textlayout-gprmax/env/bin/python``. Discovery never
    installs, downloads, or executes any gprMax workload beyond the
    ``import gprMax`` version probe.
    """

    for raw in (explicit, os.environ.get(GPRMAX_ENV_VAR)):
        if raw:
            found = _python_from_candidate(Path(raw).expanduser())
            if found is not None:
                return found
    cli = find_executable(_GPRMAX_NAMES)
    if cli is not None:
        found = _python_from_candidate(Path(cli))
        if found is not None:
            return found
    cache_python = (
        Path.home() / ".cache" / GPRMAX_CACHE_DIRNAME / "env" / "bin" / "python"
    )
    if cache_python.is_file() and os.access(cache_python, os.X_OK):
        return str(cache_python)
    return None


def gprmax_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered gprMax Python, or None."""

    python = discover_gprmax(explicit)
    if python is None:
        return None
    try:
        completed = subprocess.run(
            [python, "-c", "import gprMax; print(gprMax.__version__)"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _VERSION_RE.search(completed.stdout + "\n" + completed.stderr)
    return match.group(1) if match else None


def gprmax_available(explicit: str | None = None) -> bool:
    """True only when the pinned gprMax 4.0.2 Python is discoverable."""

    if discover_gprmax(explicit) is None:
        return False
    return gprmax_version(explicit) == GPRMAX_VERSION


def assess_gprmax_run(run: dict[str, Any]) -> GprMaxRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded numbers, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag.
    """

    try:
        results = run["results"]
        direct_time = float(results["direct_peak_time_ns"])
        reflected_time = float(results["reflected_peak_time_ns"])
        observed = float(results["observed_peak_time_difference_ns"])
        analytic = float(results["analytic_peak_time_difference_ns"])
        rel_error = float(results["rel_peak_time_difference_error"])
        direct_ez = float(results["direct_peak_ez"])
        reflected_ez = float(results["reflected_peak_ez"])
        recomputed_rel = abs(observed - analytic) / analytic
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and DIRECT_WINDOW_NS[0] <= direct_time < DIRECT_WINDOW_NS[1]
            and REFLECTED_WINDOW_NS[0] <= reflected_time < REFLECTED_WINDOW_NS[1]
            and (direct_ez > 0) != (reflected_ez > 0)
            and abs(reflected_ez) >= MIN_REFLECTED_AMPLITUDE_FRACTION * abs(direct_ez)
            and rel_error <= GATE_MAX_REL_PEAK_TIME_DIFFERENCE_ERROR
            and abs(recomputed_rel - rel_error) <= 1e-12
            and abs((reflected_time - direct_time) - observed) <= 1e-9
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"gprMax run record is missing required fields: {exc}") from exc
    return GprMaxRunAssessment(
        record_schema=run["schema"],
        direct_peak_time_ns=direct_time,
        reflected_peak_time_ns=reflected_time,
        observed_peak_time_difference_ns=observed,
        analytic_peak_time_difference_ns=analytic,
        rel_peak_time_difference_error=rel_error,
        return_code=int(results["return_code"]),
        solver_success=bool(results["solver_success"]),
        all_gates_pass=all_pass,
    )


@dataclass(frozen=True, slots=True)
class GprMaxAdapter:
    """Fixed-probe gprMax adapter satisfying ``SolverAdapter``."""

    name: str = "gprmax"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_gprmax(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return gprmax_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed A-scan smoke-case input; no solve is run here.

        ``spec``/``geometry``/``technology`` are accepted for protocol
        conformance only: the bounded scope is one fixed probe, so they
        do not alter the prepared inputs. ``output_dir`` must not exist
        yet; the preparation contract never reuses an existing
        directory.
        """

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="gprmax",
                readiness_level=0,
                reason=f"gprMax probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="gprmax",
                readiness_level=0,
                reason=f"gprMax probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        (out / inputs.input_file).write_text(input_file_text(), encoding="utf-8")
        (out / "extract_trace.py").write_text(
            extract_trace_script_text(), encoding="utf-8"
        )
        payload = out / "gprmax_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="gprmax",
            readiness_level=2,
            reason="gprMax A-scan probe input prepared; no solve run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "input_file": str(out / inputs.input_file),
                "extract_trace": str(out / "extract_trace.py"),
            },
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
        timeout_seconds: int = 1800,
    ) -> SimulationResult:
        """Run the pinned gprMax Python on the probe and compare to theory."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="gprmax",
                readiness_level=prepared.readiness_level,
                reason="Prepared gprMax run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = GprMaxInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="gprmax",
                readiness_level=prepared.readiness_level,
                reason=f"gprMax probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="gprmax",
                readiness_level=prepared.readiness_level,
                reason=(
                    "gprMax 4.0.2 is not installed; returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            python_path = self.discover(executable)
            if python_path is None:
                raise ValueError(
                    "gprMax 4.0.2 Python disappeared after availability check"
                )
            command = [
                python_path,
                "-m",
                "gprMax",
                "--hide-progress-bars",
                inputs.input_file,
            ]
            execution = run_subprocess(
                command,
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="gprmax",
            )
            if execution.returncode != 0:
                raise ValueError(
                    f"gprMax A-scan run failed with return code "
                    f"{execution.returncode}"
                )
            h5_path = out / "cylinder_Ascan_2D.h5"
            require_artifact(h5_path, "gprMax HDF5 output")
            extract = subprocess.run(
                [
                    python_path,
                    "extract_trace.py",
                    "cylinder_Ascan_2D.h5",
                    "gprmax_trace.json",
                ],
                cwd=out,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=300,
                check=False,
            )
            if extract.returncode != 0:
                raise ValueError(
                    f"gprMax trace extraction failed with return code "
                    f"{extract.returncode}: {extract.stderr.strip()}"
                )
            trace_path = out / "gprmax_trace.json"
            require_artifact(trace_path, "gprMax trace record")
            times, ez = parse_trace_record(
                json.loads(trace_path.read_text(encoding="utf-8"))
            )
            peaks = find_peaks(times, ez)
            analytic = inputs.analytic_peak_time_difference_ns
            rel_error = (
                abs(peaks.observed_difference_ns - analytic) / analytic
            )
            gates = {
                "direct_peak_in_docs_window": (
                    DIRECT_WINDOW_NS[0] <= peaks.direct_time_ns < DIRECT_WINDOW_NS[1]
                ),
                "reflected_peak_in_docs_window": (
                    REFLECTED_WINDOW_NS[0]
                    <= peaks.reflected_time_ns
                    < REFLECTED_WINDOW_NS[1]
                ),
                "opposite_polarity": (peaks.direct_ez > 0)
                != (peaks.reflected_ez > 0),
                "reflected_amplitude_fraction": (
                    peaks.reflected_over_direct_amplitude
                    >= MIN_REFLECTED_AMPLITUDE_FRACTION
                ),
                "rel_peak_time_difference_error": (
                    rel_error <= GATE_MAX_REL_PEAK_TIME_DIFFERENCE_ERROR
                ),
                "solver_success": execution.returncode == 0,
            }
            record = {
                "schema": "textlayout.gprmax-ascan-run.v1",
                "engine": (
                    "gprMax cylinder_Ascan_2D.in (official A-scan tutorial: "
                    "PEC cylinder in dielectric half-space, eps_r=6)"
                ),
                "gprmax_version": gprmax_version(executable),
                "gprmax_commit": GPRMAX_COMMIT,
                "gprmax_python": python_path,
                "gprmax_python_sha256": _file_sha256(Path(python_path)),
                "truth": {
                    "eps_r": inputs.eps_r,
                    "phase_velocity_m_per_s": inputs.phase_velocity_m_per_s,
                    "tx_m": list(inputs.tx_m),
                    "rx_m": list(inputs.rx_m),
                    "cylinder_centre_m": list(inputs.cylinder_centre_m),
                    "cylinder_radius_m": inputs.cylinder_radius_m,
                    "direct_path_m": math.hypot(
                        inputs.rx_m[0] - inputs.tx_m[0],
                        inputs.rx_m[1] - inputs.tx_m[1],
                    ),
                    "direct_travel_time_ns": direct_travel_time_ns(),
                    "two_way_travel_time_to_cylinder_centre_ns": (
                        two_way_travel_time_ns()
                    ),
                    "analytic_peak_time_difference_ns": analytic,
                    "direct_window_ns": list(inputs.direct_window_ns),
                    "reflected_window_ns": list(inputs.reflected_window_ns),
                    "ricker_centre_frequency_hz": (
                        inputs.ricker_centre_frequency_hz
                    ),
                    "time_window_ns": inputs.time_window_ns,
                    "dx_m": inputs.dx_m,
                },
                "solver_options": {
                    "tutorial": (
                        "gprMax docs 'A-scan from a metal cylinder' "
                        "(examples/gpr/basic/cylinder_Ascan_2D.in at "
                        "v.4.0.2); the #geometry_view visualisation line "
                        "is omitted, the physics input is otherwise verbatim"
                    ),
                    "timeout_seconds": timeout_seconds,
                },
                "results": {
                    "direct_peak_time_ns": peaks.direct_time_ns,
                    "direct_peak_ez": peaks.direct_ez,
                    "direct_peak_index": peaks.direct_index,
                    "reflected_peak_time_ns": peaks.reflected_time_ns,
                    "reflected_peak_ez": peaks.reflected_ez,
                    "reflected_peak_index": peaks.reflected_index,
                    "observed_peak_time_difference_ns": (
                        peaks.observed_difference_ns
                    ),
                    "analytic_peak_time_difference_ns": analytic,
                    "rel_peak_time_difference_error": rel_error,
                    "reflected_over_direct_amplitude": (
                        peaks.reflected_over_direct_amplitude
                    ),
                    "n_samples": len(ez),
                    "dt_s": (times[1] - times[0]) / 1e9 if len(times) > 1 else 0.0,
                    "return_code": execution.returncode,
                    "solver_success": execution.returncode == 0,
                    "runtime_seconds": execution.runtime_seconds,
                },
                "gates": {
                    "max_rel_peak_time_difference_error": (
                        GATE_MAX_REL_PEAK_TIME_DIFFERENCE_ERROR
                    ),
                    "min_reflected_amplitude_fraction": (
                        MIN_REFLECTED_AMPLITUDE_FRACTION
                    ),
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    inputs.input_file: _file_sha256(out / inputs.input_file),
                },
                "output_file_hashes": {
                    "cylinder_Ascan_2D.h5": _file_sha256(h5_path),
                    "gprmax_trace.json": _file_sha256(trace_path),
                },
            }
            run_path = out / "gprmax_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "gprMax run record")
            require_artifact(execution.stdout_path, "gprMax stdout")
            require_artifact(execution.stderr_path, "gprMax stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="gprmax",
                readiness_level=prepared.readiness_level,
                reason=f"gprMax A-scan run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "direct_peak_time_ns": peaks.direct_time_ns,
            "direct_peak_ez": peaks.direct_ez,
            "reflected_peak_time_ns": peaks.reflected_time_ns,
            "reflected_peak_ez": peaks.reflected_ez,
            "observed_peak_time_difference_ns": peaks.observed_difference_ns,
            "analytic_peak_time_difference_ns": analytic,
            "rel_peak_time_difference_error": rel_error,
            "reflected_over_direct_amplitude": (
                peaks.reflected_over_direct_amplitude
            ),
            "all_gates_pass": all_pass,
            "gprmax_version": record["gprmax_version"],
            "gprmax_commit": GPRMAX_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / "gprmax_run.json"),
                "trace": str(out / "gprmax_trace.json"),
                "h5": str(out / "cylinder_Ascan_2D.h5"),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="gprmax",
            readiness_level=4 if all_pass else 3,
            reason=(
                "gprMax 4.0.2 A-scan peaks agree with the documented "
                "windows and the analytic peak-time difference within "
                "the gate."
                if all_pass
                else "gprMax 4.0.2 A-scan run executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                peaks.observed_difference_ns,
                analytic,
                GATE_MAX_REL_PEAK_TIME_DIFFERENCE_ERROR * 100.0,
                "direct-to-reflected peak-time difference (ns)",
            ),
            warnings=(
                "Fixed A-scan reflection probe only; not a B-scan, "
                "antenna, dispersive-media, subgrid, GPU/MPI, or "
                "full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"gprMax {record['gprmax_version']}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 1800,
    ) -> SimulationResult:
        return self.execute(
            prepared, executable=executable, timeout_seconds=timeout_seconds
        )

    def parse(self, output: Path) -> GprMaxRunAssessment:
        """Read a ``gprmax_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "gprmax_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"gprMax run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("gprMax run record is not a JSON object")
        return assess_gprmax_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "gprmax"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the gprMax 4.0.2 A-scan of a PEC
        cylinder in a dielectric half-space (``eps_r = 6``) places its
        direct and reflected Ez peaks inside the windows the tutorial
        documentation states, with opposite polarity, and their
        peak-time difference agrees with the first-principles
        propagation-time difference within the stated gate. No B-scan,
        antenna, dispersive-media, subgrid, GPU/MPI, or full-toolkit
        claim is implied.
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
            "schema": "textlayout.gprmax-adapter-evidence.v1",
            "solver": "gprmax",
            "required_gprmax_version": GPRMAX_VERSION,
            "source_pin": GPRMAX_COMMIT,
            "wheel_sha256": GPRMAX_WHEEL_SHA256,
            "quantity": "direct-to-reflected A-scan peak-time difference "
            "vs analytic propagation-time difference (eps_r=6)",
            "gates": {
                "max_rel_peak_time_difference_error": (
                    GATE_MAX_REL_PEAK_TIME_DIFFERENCE_ERROR
                ),
                "min_reflected_amplitude_fraction": (
                    MIN_REFLECTED_AMPLITUDE_FRACTION
                ),
            },
            "status": status.value,
            "parser": "textlayout.solvers.gprmax_adapter.GprMaxAdapter.parse",
            "result": result.to_dict(),
        }


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


__all__ = [
    "CYLINDER_CENTRE_M",
    "CYLINDER_RADIUS_M",
    "DIRECT_WINDOW_NS",
    "DX_M",
    "EPS_R",
    "GATE_MAX_REL_PEAK_TIME_DIFFERENCE_ERROR",
    "GPRMAX_CACHE_DIRNAME",
    "GPRMAX_COMMIT",
    "GPRMAX_ENV_VAR",
    "GPRMAX_SOURCE",
    "GPRMAX_VERSION",
    "GPRMAX_WHEEL_SHA256",
    "MIN_REFLECTED_AMPLITUDE_FRACTION",
    "PHASE_VELOCITY_M_PER_S",
    "REFLECTED_WINDOW_NS",
    "RICKER_CENTRE_FREQUENCY_HZ",
    "RX_M",
    "SPEED_OF_LIGHT_M_PER_S",
    "TIME_WINDOW_NS",
    "TX_M",
    "GprMaxAdapter",
    "GprMaxInput",
    "GprMaxPeaks",
    "GprMaxRunAssessment",
    "analytic_peak_time_difference_ns",
    "assess_gprmax_run",
    "default_input",
    "direct_travel_time_ns",
    "discover_gprmax",
    "extract_trace_script_text",
    "find_peaks",
    "gprmax_available",
    "gprmax_version",
    "input_file_text",
    "parse_trace_record",
    "phase_velocity_m_per_s",
    "two_way_travel_time_ns",
]
