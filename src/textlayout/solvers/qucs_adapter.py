"""Typed Qucs-S adapter: series RC low-pass AC-sweep probe.

Qucs-S (``ra3xdh/qucs_s``) is the open-source, GPL-2.0 Qt circuit
simulation program with SPICE kernels. The bounded scope is the one
headless numeric surface it exposes that can be executed on this
machine and checked against a source-backed reference: the ``qucsator``
backend (shipped as ``qucsator_rf`` 1.0.8 inside the Qucs-S 26.2.0
Linux AppImage) running an AC sweep of a series RC low-pass. The fixed
smoke case is the upstream Qucs text-mode tutorial example
(``qucs.sourceforge.net/docs/tutorial/textmode.pdf``, chapter 3):
Vac 1 V, R = 1 kOhm, C = 10 nF, ``.AC`` log sweep 1 kHz to 1 MHz,
101 points. The adapter runs the pinned qucsator on the netlist,
independently re-reads the Qucs dataset it writes (stdlib only),
recomputes the transfer function H(f) = out.v/in.v, and compares it
against the exact first-principles RC value H(f) = 1/(1 + j*2*pi*f*R*C),
recomputed here from first principles, with the source-current KCL
check |V1.i| = |in.v - out.v|/R as a second, independent consistency
gate. The GUI, the ngspice/Xyce/SpiceOpus kernels, transient, S-parameter
and noise analyses, and the rest of the toolkit are out of scope.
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

QUCS_SOURCE = "https://github.com/ra3xdh/qucs_s"
QUCS_VERSION = "26.2.0"
QUCS_TAG = "26.2.0"
#: Annotated tag ``26.2.0`` (released 2026-12-01) points at this commit;
#: the tag object itself is ``1887960835fe57ce22c8d3108e7eaa7eb22a3e42``.
QUCS_COMMIT = "c0edcb025a4e32269c1203b81f0839996b4fda81"
#: Linux AppImage ``Qucs-S-26.2.0-linux-x86_64.AppImage`` (43,817,464
#: bytes), verified against the release ``hashes.sha256`` before install.
QUCS_APPIMAGE_SHA256 = (
    "0e0b5b14a90869709efa17231f7ec2c529461fbde0e87ce8190f9c7c201295ba"
)
#: Qucsator backend version reported by ``qucsator --version``.
QUCSATOR_VERSION = "1.0.8"
QUCS_ENV_VAR = "TEXTLAYOUT_QUCS"
QUCS_CACHE_DIRNAME = "textlayout-qucs-s"

#: Fixed smoke case: series RC low-pass, R = 1 kOhm, C = 10 nF, Vac 1 V,
#: AC log sweep 1 kHz to 1 MHz, 101 points. The corner frequency is
#: fc = 1/(2*pi*R*C) = 15915.494309189537 Hz.
R_OHM = 1000.0
C_F = 10e-9
F_START_HZ = 1000.0
F_STOP_HZ = 1e6
NPOINTS = 101
FC_HZ = 1.0 / (2.0 * math.pi * R_OHM * C_F)

#: Acceptance gates, set after the isolated 26.2.0 run on this machine
#: (see ``docs/integrations/qucs-s.md``); each gate sits well above the
#: observed error (order 1e-16 for the transfer function, 1e-19 A for the
#: KCL check) while still rejecting a wrong R, C, sweep, or install.
GATE_MAX_COMPLEX_ERR = 1e-12
GATE_MAX_MAG_ERR = 1e-12
GATE_MAX_PHASE_ERR_DEG = 1e-9
GATE_MAX_SOURCE_ERR = 1e-12
GATE_MAX_KCL_ERR_A = 1e-12
#: Frequency-grid agreement with the ideal log grid (relative).
GATE_GRID_REL_ERR = 1e-9

_VERSION_RE = re.compile(r"Qucsator\s+(\d+\.\d+\.\d+)")
_QUCSATOR_NAMES = ("qucsator", "qucsator_rf", "qucs-s")
_DATASET_HEADER = "<Qucs Dataset 1.0.8>"
#: Qucs dataset complex tokens are ``real+jimag`` / ``real-jimag`` with
#: ``j`` as an infix operator (never a suffix), or a bare real number.
_NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_COMPLEX_RE = re.compile(rf"^({_NUM})(?:([+-])j({_NUM}))?$")
_INDEP_RE = re.compile(r"<indep acfrequency (\d+)>(.*?)</indep>", re.S)


def exact_fc_hz() -> float:
    """Corner frequency fc = 1/(2*pi*R*C) of the smoke-case RC low-pass."""

    return 1.0 / (2.0 * math.pi * R_OHM * C_F)


def exact_transfer(frequency_hz: float) -> complex:
    """Exact H(f) = 1/(1 + j*2*pi*f*R*C) of the series RC low-pass."""

    return 1.0 / complex(1.0, 2.0 * math.pi * frequency_hz * R_OHM * C_F)


def exact_transfer_at_fc() -> complex:
    """Exact H(fc) = 1/(1 + j) = 0.5 - 0.5j; |H(fc)| = 1/sqrt(2)."""

    return complex(0.5, -0.5)


def qucs_netlist_text() -> str:
    """Return the ``qucs_rc_ac.net`` contents for the fixed smoke case.

    The structure follows the upstream Qucs text-mode tutorial
    (``qucs.sourceforge.net/docs/tutorial/textmode.pdf``, chapter 3):
    the RC AC example netlist -- a Vac source, a resistor, a capacitor,
    plus the ``.AC`` action line that starts the log sweep. The only
    change from the tutorial example is the sweep window (1 kHz to
    1 MHz, 101 points instead of 1 Hz to 10 MHz, 300 points), so the
    corner frequency fc = 15915.49... Hz falls inside the sweep.
    """

    return (
        "# Qucs 26.2.0 qucs_rc_ac.net -- Text-to-Layout Qucs-S smoke case.\n"
        "# Series RC low-pass: R1 = 1 kOhm, C1 = 10 nF, Vac 1 V; AC log sweep\n"
        "# 1 kHz to 1 MHz, 101 points. Follows the upstream Qucs text-mode\n"
        "# tutorial example (qucs.sourceforge.net/docs/tutorial/textmode.pdf,\n"
        "# chapter 3): Vac/R/C lines plus the .AC action line.\n"
        'Vac:V1 in gnd U="1 V" f="1 kHz"\n'
        'R:R1 out in R="1 kOhm"\n'
        'C:C1 out gnd C="10 nF"\n'
        '.AC:AC1 Type="log" Start="1 kHz" Stop="1 MHz" Points="101" Noise="no"\n'
    )


class QucsInput(BaseModel):
    """Explicit inputs for the fixed RC AC-sweep smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    qucs_version: str = Field(default=QUCS_VERSION, pattern=r"^26\.2\.0$")
    qucs_commit: str = Field(default=QUCS_COMMIT, min_length=40, max_length=40)
    appimage_sha256: str = Field(
        default=QUCS_APPIMAGE_SHA256, min_length=64, max_length=64
    )
    qucsator_version: str = Field(default=QUCSATOR_VERSION, pattern=r"^1\.0\.8$")
    input_file: str = Field(default="qucs_rc_ac.net")
    r_ohm: float = Field(default=R_OHM, gt=0)
    c_f: float = Field(default=C_F, gt=0)
    f_start_hz: float = Field(default=F_START_HZ, gt=0)
    f_stop_hz: float = Field(default=F_STOP_HZ, gt=0)
    npoints: int = Field(default=NPOINTS, gt=0)
    fc_hz: float = Field(default=FC_HZ, gt=0)


@dataclass(frozen=True, slots=True)
class QucsDataset:
    """Strict reading of a ``qucs_rc_ac.dat`` the solver writes."""

    dataset_version: str
    frequencies: tuple[float, ...]
    out_v: tuple[complex, ...]
    in_v: tuple[complex, ...]
    v1_i: tuple[complex, ...]


@dataclass(frozen=True, slots=True)
class QucsCheckPoint:
    """Transfer-function values at one sweep frequency."""

    frequency_hz: float
    h_sim: complex
    h_exact: complex
    h_sim_mag: float
    h_exact_mag: float
    complex_err: float
    mag_err: float
    phase_err_deg: float


class QucsRunAssessment(BaseModel):
    """Strict reading of a ``qucs_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.qucs-rc-run\.v1$",
    )
    max_complex_err: float = Field(ge=0)
    max_mag_err: float = Field(ge=0)
    max_phase_err_deg: float = Field(ge=0)
    max_source_err: float = Field(ge=0)
    max_kcl_err_a: float = Field(ge=0)
    h_fc_mag: float = Field(ge=0)
    h_fc_exact_mag: float = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> QucsInput:
    """The one predeclared smoke case, from the module-level truth."""

    return QucsInput()


def _phase_diff_deg(first: complex, second: complex) -> float:
    """Absolute phase difference in degrees, wrapped to [0, 180]."""

    diff = math.degrees(math.atan2(first.imag, first.real)) - math.degrees(
        math.atan2(second.imag, second.real)
    )
    return abs((diff + 180.0) % 360.0 - 180.0)


def parse_qucs_complex(token: str) -> complex:
    """Parse one Qucs dataset complex token (``real+jimag`` grammar).

    The ``j`` is an infix operator between the real and imaginary parts,
    so Python's ``complex()`` cannot parse these tokens (it expects the
    ``j`` as a suffix); a bare real number parses as a real value.
    """

    match = _COMPLEX_RE.match(token)
    if match is None:
        raise ValueError(f"Qucs dataset complex token is not numeric: {token!r}")
    real = float(match.group(1))
    if match.group(3) is None:
        value = complex(real, 0.0)
    else:
        imag = float(match.group(3)) * (-1.0 if match.group(2) == "-" else 1.0)
        value = complex(real, imag)
    if not (math.isfinite(value.real) and math.isfinite(value.imag)):
        raise ValueError(f"Qucs dataset complex token is not finite: {token!r}")
    return value


def parse_qucs_dataset(path: Path) -> QucsDataset:
    """Parse and strictly validate a Qucs dataset file.

    The header, the 101-point ``acfrequency`` grid (checked against the
    ideal log grid), and the ``out.v`` / ``in.v`` / ``V1.i`` dependent
    sections are re-derived here, never trusted from the file alone; a
    missing section, a wrong count, a non-finite number, or a grid point
    off the ideal log sweep is a hard parser failure, never a number.
    """

    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"Qucs dataset file is missing: {path}") from exc
    lines = text.splitlines()
    if not lines or lines[0] != _DATASET_HEADER:
        raise ValueError(
            f"unexpected Qucs dataset header: {lines[0] if lines else ''!r}"
        )
    indep = _INDEP_RE.search(text)
    if indep is None:
        raise ValueError("Qucs dataset has no acfrequency indep section")
    try:
        npoints = int(indep.group(1))
        frequencies = tuple(float(item) for item in indep.group(2).split())
    except ValueError as exc:
        raise ValueError(f"Qucs dataset frequency grid is not numeric: {exc}") from exc
    if npoints != NPOINTS or len(frequencies) != NPOINTS:
        raise ValueError(
            f"Qucs dataset has {len(frequencies)} frequencies, expected {NPOINTS}"
        )
    for index, frequency in enumerate(frequencies):
        if not math.isfinite(frequency) or frequency <= 0:
            raise ValueError(f"Qucs dataset frequency {index} is not positive finite")
        ideal = F_START_HZ * 10 ** (3.0 * index / (NPOINTS - 1))
        if abs(frequency - ideal) / ideal > GATE_GRID_REL_ERR:
            raise ValueError(
                f"Qucs dataset frequency grid point {index} is off the log sweep: "
                f"{frequency} vs {ideal}"
            )
    if any(
        second <= first for first, second in zip(frequencies, frequencies[1:])
    ):
        raise ValueError("Qucs dataset frequency grid is not strictly increasing")

    def dep(name: str) -> tuple[complex, ...]:
        pattern = re.compile(
            rf"<dep {re.escape(name)} acfrequency>(.*?)</dep>", re.S
        )
        section = pattern.search(text)
        if section is None:
            raise ValueError(f"Qucs dataset has no dep {name} section")
        values = tuple(parse_qucs_complex(token) for token in section.group(1).split())
        if len(values) != NPOINTS:
            raise ValueError(
                f"Qucs dataset dep {name} has {len(values)} values, expected {NPOINTS}"
            )
        return values

    return QucsDataset(
        dataset_version="1.0.8",
        frequencies=frequencies,
        out_v=dep("out.v"),
        in_v=dep("in.v"),
        v1_i=dep("V1.i"),
    )


def transfer_errors(dataset: QucsDataset) -> dict[str, float]:
    """Compare H(f) = out.v/in.v against the exact RC transfer function."""

    if any(value == 0 for value in dataset.in_v):
        raise ValueError("Qucs dataset in.v is zero at a sweep point")
    simulated = tuple(out / inp for out, inp in zip(dataset.out_v, dataset.in_v))
    exact = tuple(exact_transfer(f) for f in dataset.frequencies)
    return {
        "max_complex_err": max(
            abs(h - e) for h, e in zip(simulated, exact)
        ),
        "max_mag_err": max(
            abs(abs(h) - abs(e)) for h, e in zip(simulated, exact)
        ),
        "max_phase_err_deg": max(
            _phase_diff_deg(h, e) for h, e in zip(simulated, exact)
        ),
        "max_source_err": max(abs(value - 1.0) for value in dataset.in_v),
        "max_kcl_err_a": max(
            abs(abs(current) - abs(inp - out) / R_OHM)
            for current, inp, out in zip(dataset.v1_i, dataset.in_v, dataset.out_v)
        ),
    }


def check_point(dataset: QucsDataset, index: int) -> QucsCheckPoint:
    """Transfer-function values at one sweep index, with exact values."""

    frequency = dataset.frequencies[index]
    simulated = dataset.out_v[index] / dataset.in_v[index]
    exact = exact_transfer(frequency)
    return QucsCheckPoint(
        frequency_hz=frequency,
        h_sim=simulated,
        h_exact=exact,
        h_sim_mag=abs(simulated),
        h_exact_mag=abs(exact),
        complex_err=abs(simulated - exact),
        mag_err=abs(abs(simulated) - abs(exact)),
        phase_err_deg=_phase_diff_deg(simulated, exact),
    )


def fc_grid_index(dataset: QucsDataset) -> int:
    """Index of the sweep point nearest the corner frequency."""

    return min(
        range(NPOINTS), key=lambda index: abs(dataset.frequencies[index] - FC_HZ)
    )


def assess_qucs_run(run: dict[str, Any]) -> QucsRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded numbers, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag.
    """

    try:
        results = run["results"]
        max_complex_err = float(results["max_complex_err"])
        max_mag_err = float(results["max_mag_err"])
        max_phase_err = float(results["max_phase_err_deg"])
        max_source_err = float(results["max_source_err"])
        max_kcl_err = float(results["max_kcl_err_a"])
        h_fc_mag = float(results["h_fc_mag"])
        h_fc_exact_mag = float(results["h_fc_exact_mag"])
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and max_complex_err <= GATE_MAX_COMPLEX_ERR
            and max_mag_err <= GATE_MAX_MAG_ERR
            and max_phase_err <= GATE_MAX_PHASE_ERR_DEG
            and max_source_err <= GATE_MAX_SOURCE_ERR
            and max_kcl_err <= GATE_MAX_KCL_ERR_A
            and abs(h_fc_mag - h_fc_exact_mag) <= GATE_MAX_MAG_ERR
        )
        return QucsRunAssessment(
            record_schema=run["schema"],
            max_complex_err=max_complex_err,
            max_mag_err=max_mag_err,
            max_phase_err_deg=max_phase_err,
            max_source_err=max_source_err,
            max_kcl_err_a=max_kcl_err,
            h_fc_mag=h_fc_mag,
            h_fc_exact_mag=h_fc_exact_mag,
            return_code=int(results["return_code"]),
            solver_success=bool(results["solver_success"]),
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Qucs run record is missing required fields: {exc}") from exc


def _qucsator_from_candidate(candidate: Path) -> str | None:
    """Resolve a discovery candidate to a qucsator binary, or None.

    A file named ``qucsator``/``qucsator_rf``/``qucs-s`` is used as-is;
    a directory resolves to its ``bin/qucsator`` (isolated install),
    ``usr/bin/qucsator_rf`` (extracted AppImage), ``bin/qucsator_rf``,
    or a top-level ``qucsator_rf`` / ``qucsator`` binary.
    """

    if candidate.is_dir():
        for sub in (
            Path("bin") / "qucsator",
            Path("usr") / "bin" / "qucsator_rf",
            Path("bin") / "qucsator_rf",
            Path("qucsator_rf"),
            Path("usr") / "bin" / "qucsator",
            Path("qucsator"),
        ):
            resolved = candidate / sub
            if resolved.is_file() and os.access(resolved, os.X_OK):
                return str(resolved)
        return None
    if not candidate.is_file():
        return None
    if candidate.name in _QUCSATOR_NAMES:
        return str(candidate)
    return None


def discover_qucs(explicit: str | None = None) -> str | None:
    """Return the discovered qucsator binary path, or None.

    Order: explicit path, ``TEXTLAYOUT_QUCS``, the ``qucsator`` /
    ``qucsator_rf`` / ``qucs-s`` binary on PATH and in the repository
    ``.tools`` tree (via ``textlayout.simulation.runners``), then the
    isolated install at ``$HOME/.cache/textlayout-qucs-s/bin/qucsator``
    and the extracted AppImage binary under it. Discovery never
    installs, downloads, or executes any Qucs-S workload beyond the
    ``--version`` probe.
    """

    for raw in (explicit, os.environ.get(QUCS_ENV_VAR)):
        if raw:
            found = _qucsator_from_candidate(Path(raw).expanduser())
            if found is not None:
                return found
    cli = find_executable(_QUCSATOR_NAMES)
    if cli is not None:
        return cli
    for cache_binary in (
        Path.home() / ".cache" / QUCS_CACHE_DIRNAME / "bin" / "qucsator",
        Path.home()
        / ".cache"
        / QUCS_CACHE_DIRNAME
        / "appimage"
        / "squashfs-root"
        / "usr"
        / "bin"
        / "qucsator_rf",
    ):
        if cache_binary.is_file() and os.access(cache_binary, os.X_OK):
            return str(cache_binary)
    return None


def qucs_version(explicit: str | None = None) -> str | None:
    """Qucsator version string reported by the discovered binary, or None."""

    executable = discover_qucs(explicit)
    if executable is None:
        return None
    try:
        completed = subprocess.run(
            [executable, "--version"],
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


def qucs_available(explicit: str | None = None) -> bool:
    """True only when the pinned qucsator 1.0.8 binary is discoverable."""

    if discover_qucs(explicit) is None:
        return False
    return qucs_version(explicit) == QUCSATOR_VERSION


@dataclass(frozen=True, slots=True)
class QucsAdapter:
    """Fixed-probe Qucs-S adapter satisfying ``SolverAdapter``."""

    name: str = "qucs"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_qucs(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return qucs_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed RC AC-sweep smoke-case input; no solve is run here.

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
                solver="qucs",
                readiness_level=0,
                reason=f"Qucs-S probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="qucs",
                readiness_level=0,
                reason=f"Qucs-S probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        (out / inputs.input_file).write_text(qucs_netlist_text(), encoding="utf-8")
        payload = out / "qucs_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="qucs",
            readiness_level=2,
            reason="Qucs-S RC AC-sweep probe input prepared; no solve run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "input_file": str(out / inputs.input_file),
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
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        """Run the pinned qucsator on the probe netlist and compare to theory."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="qucs",
                readiness_level=prepared.readiness_level,
                reason="Prepared Qucs-S run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = QucsInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="qucs",
                readiness_level=prepared.readiness_level,
                reason=f"Qucs-S probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="qucs",
                readiness_level=prepared.readiness_level,
                reason=(
                    "qucsator 1.0.8 is not installed; returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            qucsator_path = self.discover(executable)
            if qucsator_path is None:
                raise ValueError(
                    "qucsator 1.0.8 binary disappeared after availability check"
                )
            dataset_path = out / "qucs_rc_ac.dat"
            cache_binary = (
                Path.home()
                / ".cache"
                / QUCS_CACHE_DIRNAME
                / "appimage"
                / "squashfs-root"
                / "usr"
                / "bin"
                / "qucsator_rf"
            )
            cache_binary_sha = (
                _file_sha256(cache_binary) if cache_binary.is_file() else None
            )
            command = [qucsator_path, "-i", inputs.input_file, "-o", "qucs_rc_ac.dat"]
            execution = run_subprocess(
                command,
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="qucs",
            )
            if execution.returncode != 0:
                raise ValueError(
                    "Qucs-S probe run failed with return code "
                    f"{execution.returncode}"
                )
            if "NOTIFY: AC1: solving AC netlist" not in execution.stdout:
                raise ValueError(
                    "Qucs-S probe stdout has no AC-solve notification line"
                )
            require_artifact(dataset_path, "Qucs-S dataset")
            dataset = parse_qucs_dataset(dataset_path)
            errors = transfer_errors(dataset)
            index_fc = fc_grid_index(dataset)
            points = (
                check_point(dataset, 0),
                check_point(dataset, index_fc),
                check_point(dataset, NPOINTS - 1),
            )
            gates = {
                "max_complex_err": errors["max_complex_err"] <= GATE_MAX_COMPLEX_ERR,
                "max_mag_err": errors["max_mag_err"] <= GATE_MAX_MAG_ERR,
                "max_phase_err_deg": (
                    errors["max_phase_err_deg"] <= GATE_MAX_PHASE_ERR_DEG
                ),
                "max_source_err": errors["max_source_err"] <= GATE_MAX_SOURCE_ERR,
                "max_kcl_err_a": errors["max_kcl_err_a"] <= GATE_MAX_KCL_ERR_A,
                "h_fc_mag_error": (
                    abs(points[1].h_sim_mag - points[1].h_exact_mag)
                    <= GATE_MAX_MAG_ERR
                ),
                "solver_success": execution.returncode == 0,
            }
            record = {
                "schema": "textlayout.qucs-rc-run.v1",
                "engine": (
                    "qucsator qucs_rc_ac.net (series RC low-pass, R = 1 kOhm, "
                    "C = 10 nF, Vac 1 V, AC log sweep 1 kHz to 1 MHz, 101 points)"
                ),
                "qucs_version": QUCS_VERSION,
                "qucs_tag": QUCS_TAG,
                "qucs_commit": QUCS_COMMIT,
                "qucsator_version": QUCSATOR_VERSION,
                "appimage_sha256": QUCS_APPIMAGE_SHA256,
                "qucsator": qucsator_path,
                "qucsator_sha256": _file_sha256(Path(qucsator_path)),
                "qucsator_binary": str(cache_binary),
                "qucsator_binary_sha256": cache_binary_sha,
                "truth": {
                    "r_ohm": R_OHM,
                    "c_f": C_F,
                    "f_start_hz": F_START_HZ,
                    "f_stop_hz": F_STOP_HZ,
                    "npoints": NPOINTS,
                    "fc_hz": FC_HZ,
                    "h_fc_mag_exact_at_grid": points[1].h_exact_mag,
                    "fc_grid_index": index_fc,
                    "fc_grid_frequency_hz": points[1].frequency_hz,
                },
                "solver_options": {
                    "command": "qucsator -i qucs_rc_ac.net -o qucs_rc_ac.dat",
                    "tutorial": (
                        "Qucs text-mode tutorial "
                        "(qucs.sourceforge.net/docs/tutorial/textmode.pdf), "
                        "chapter 3 RC AC example: Vac/R/C lines plus the "
                        ".AC action line"
                    ),
                    "timeout_seconds": timeout_seconds,
                },
                "check_points": [
                    {
                        "frequency_hz": point.frequency_hz,
                        "h_sim": {"real": point.h_sim.real, "imag": point.h_sim.imag},
                        "h_exact": {
                            "real": point.h_exact.real,
                            "imag": point.h_exact.imag,
                        },
                        "h_sim_mag": point.h_sim_mag,
                        "h_exact_mag": point.h_exact_mag,
                        "complex_err": point.complex_err,
                        "mag_err": point.mag_err,
                        "phase_err_deg": point.phase_err_deg,
                    }
                    for point in points
                ],
                "results": {
                    "max_complex_err": errors["max_complex_err"],
                    "max_mag_err": errors["max_mag_err"],
                    "max_phase_err_deg": errors["max_phase_err_deg"],
                    "max_source_err": errors["max_source_err"],
                    "max_kcl_err_a": errors["max_kcl_err_a"],
                    "h_fc_mag": points[1].h_sim_mag,
                    "h_fc_exact_mag": points[1].h_exact_mag,
                    "return_code": execution.returncode,
                    "solver_success": execution.returncode == 0,
                    "runtime_seconds": execution.runtime_seconds,
                },
                "gates": {
                    "max_complex_err": GATE_MAX_COMPLEX_ERR,
                    "max_mag_err": GATE_MAX_MAG_ERR,
                    "max_phase_err_deg": GATE_MAX_PHASE_ERR_DEG,
                    "max_source_err": GATE_MAX_SOURCE_ERR,
                    "max_kcl_err_a": GATE_MAX_KCL_ERR_A,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    inputs.input_file: _file_sha256(out / inputs.input_file),
                    "qucs_smoke_input.json": _file_sha256(out / "qucs_smoke_input.json"),
                },
                "output_file_hashes": {
                    "qucs_rc_ac.dat": _file_sha256(dataset_path),
                },
            }
            run_path = out / "qucs_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "Qucs-S run record")
            require_artifact(execution.stdout_path, "Qucs-S stdout")
            require_artifact(execution.stderr_path, "Qucs-S stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="qucs",
                readiness_level=prepared.readiness_level,
                reason=f"Qucs-S probe run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "max_complex_err": errors["max_complex_err"],
            "max_mag_err": errors["max_mag_err"],
            "max_phase_err_deg": errors["max_phase_err_deg"],
            "max_source_err": errors["max_source_err"],
            "max_kcl_err_a": errors["max_kcl_err_a"],
            "h_fc_mag": points[1].h_sim_mag,
            "h_fc_exact_mag": points[1].h_exact_mag,
            "all_gates_pass": all_pass,
            "qucs_version": QUCS_VERSION,
            "qucs_commit": QUCS_COMMIT,
            "qucsator_version": QUCSATOR_VERSION,
        }
        artifacts.update(
            {
                "run": str(out / "qucs_run.json"),
                "dataset": str(out / "qucs_rc_ac.dat"),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="qucs",
            readiness_level=4 if all_pass else 3,
            reason=(
                "Qucs-S 26.2.0 RC AC-sweep probe executed; the transfer "
                "function agrees with the exact RC values within the gates."
                if all_pass
                else "Qucs-S 26.2.0 RC AC-sweep probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                points[1].h_sim_mag,
                points[1].h_exact_mag,
                GATE_MAX_MAG_ERR * 100.0 / points[1].h_exact_mag,
                "RC low-pass |H| at the grid point nearest fc vs exact",
            ),
            warnings=(
                "Fixed RC AC-sweep probe only; not a GUI, ngspice/Xyce, "
                "transient, S-parameter, noise, or full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"Qucs-S {QUCS_VERSION} (qucsator {QUCSATOR_VERSION})",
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

    def parse(self, output: Path) -> QucsRunAssessment:
        """Read a ``qucs_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "qucs_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"Qucs-S run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("Qucs-S run record is not a JSON object")
        return assess_qucs_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "qucs"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the Qucs-S 26.2.0 qucsator 1.0.8 RC
        low-pass AC sweep (R = 1 kOhm, C = 10 nF, 1 kHz to 1 MHz, 101
        points) produces a transfer function H(f) that agrees with the
        exact first-principles RC values within the stated gates, with
        the source node at 1 V and the source current consistent with
        KCL. No GUI, ngspice/Xyce-kernel, transient, S-parameter,
        noise, or full-toolkit claim is implied.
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
            "schema": "textlayout.qucs-adapter-evidence.v1",
            "solver": "qucs",
            "required_qucs_version": QUCS_VERSION,
            "required_qucsator_version": QUCSATOR_VERSION,
            "source_pin": QUCS_COMMIT,
            "appimage_sha256": QUCS_APPIMAGE_SHA256,
            "quantity": "series RC low-pass transfer function H(f) vs the "
            "exact first-principles values over the 1 kHz to 1 MHz AC sweep",
            "gates": {
                "max_complex_err": GATE_MAX_COMPLEX_ERR,
                "max_mag_err": GATE_MAX_MAG_ERR,
                "max_phase_err_deg": GATE_MAX_PHASE_ERR_DEG,
                "max_source_err": GATE_MAX_SOURCE_ERR,
                "max_kcl_err_a": GATE_MAX_KCL_ERR_A,
            },
            "status": status.value,
            "parser": "textlayout.solvers.qucs_adapter.QucsAdapter.parse",
            "result": result.to_dict(),
        }


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


__all__ = [
    "C_F",
    "FC_HZ",
    "F_START_HZ",
    "F_STOP_HZ",
    "GATE_GRID_REL_ERR",
    "GATE_MAX_COMPLEX_ERR",
    "GATE_MAX_KCL_ERR_A",
    "GATE_MAX_MAG_ERR",
    "GATE_MAX_PHASE_ERR_DEG",
    "GATE_MAX_SOURCE_ERR",
    "NPOINTS",
    "QUCS_APPIMAGE_SHA256",
    "QUCS_CACHE_DIRNAME",
    "QUCS_COMMIT",
    "QUCS_ENV_VAR",
    "QUCS_SOURCE",
    "QUCS_TAG",
    "QUCS_VERSION",
    "QUCSATOR_VERSION",
    "R_OHM",
    "QucsAdapter",
    "QucsCheckPoint",
    "QucsDataset",
    "QucsInput",
    "QucsRunAssessment",
    "assess_qucs_run",
    "check_point",
    "default_input",
    "discover_qucs",
    "exact_fc_hz",
    "exact_transfer",
    "exact_transfer_at_fc",
    "fc_grid_index",
    "parse_qucs_complex",
    "parse_qucs_dataset",
    "qucs_available",
    "qucs_netlist_text",
    "qucs_version",
    "transfer_errors",
]
