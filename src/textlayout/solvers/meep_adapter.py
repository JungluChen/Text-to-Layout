"""Typed Meep adapter: normal-incidence Fresnel reflectance probe.

Meep (MIT Electromagnetic Equation Propagation) is the free finite-difference
time-domain (FDTD) solver for electromagnetic simulations, maintained by the
NanoComp project at MIT as ``NanoComp/meep`` (conda-forge ``pymeep``,
currently 1.35.1). The bounded scope is the one hardware-free numeric
surface it exposes that can be executed on this machine and checked against
an exact first-principles reference: the broadband reflectance spectrum of a
planar air-dielectric interface at normal incidence, from the official Meep
Python tutorial ("Angular Reflectance Spectrum of a Planar Interface",
``examples/refl-angular.py``, run with ``-theta 0``). For a dispersionless
dielectric of index ``n = 3.5`` the Fresnel reflectance at normal incidence
is exactly ``R = ((1 - n) / (1 + n)) ** 2 = 0.3086419753...``, independent of
wavelength, so the mean simulated reflectance over the pulse band gates
directly against that number. Waveguide bends, ring resonators, Mie
scattering, adjoint optimisation, and the rest of the toolkit are out of
scope; the pre-existing ``textlayout._legacy.meep_bridge`` starter script
only writes a script and never executes against a real Meep install.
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

MEEP_SOURCE = "https://github.com/NanoComp/meep"
MEEP_VERSION = "1.35.1"
MEEP_COMMIT = "339a9f910fc7a36a7bf9c3120bf1914edbbdca9f"
MEEP_CONDA_BUILD = "nompi_py312h7a316d3_100"
MEEP_CONDA_SHA256 = "15d2dca80511082ae39aaad00345ce0d32205c9d8a3477cec2dd6d90ad00d2ea"
MEEP_ENV_VAR = "TEXTLAYOUT_MEEP"
MEEP_CACHE_DIRNAME = "textlayout-meep"

#: Fixed smoke case, taken verbatim from the official Meep tutorial
#: "Angular Reflectance Spectrum of a Planar Interface"
#: (``examples/refl-angular.py``, ``-theta 0``): a 1d cell along z, a
#: Gaussian planewave pulse spanning wavelengths 0.4--0.8 um, a
#: dispersionless dielectric half-space of index 3.5, P-polarisation
#: (Ex). The tutorial default resolution (200 pixels/um) is kept.
RESOLUTION = 200
DPML = 1.0
CELL_SZ = 12.0
WVL_MIN_UM = 0.4
WVL_MAX_UM = 0.8
FMIN = 1.0 / WVL_MAX_UM
FMAX = 1.0 / WVL_MIN_UM
FCEN = 0.5 * (FMIN + FMAX)
DF = FMAX - FMIN
NFREQ = 50
DIELECTRIC_INDEX = 3.5

#: Exact Fresnel reflectance at normal incidence for a dispersionless
#: air-dielectric interface, ``R = ((n1 - n2) / (n1 + n2)) ** 2`` with
#: ``n1 = 1`` and ``n2 = 3.5``. Wavelength-independent.
FRESNEL_REFLECTANCE = ((1.0 - DIELECTRIC_INDEX) / (1.0 + DIELECTRIC_INDEX)) ** 2

#: Acceptance gate for the mean simulated reflectance against the Fresnel
#: value. Set after the isolated 1.35.1 run on this machine (see
#: ``docs/integrations/meep.md``); the gate sits well above the observed
#: error while still rejecting a wrong geometry, index, or binary.
GATE_MAX_REL_MEAN_REFLECTANCE_ERROR = 0.05

_VERSION_RE = re.compile(r"(\d+\.\d+\.\d+)")
_MEEP_NAMES = ("meep", "meep.exe")


def fresnel_reflectance(n1: float = 1.0, n2: float = DIELECTRIC_INDEX) -> float:
    """Exact normal-incidence Fresnel reflectance ``((n1-n2)/(n1+n2))**2``."""

    return ((n1 - n2) / (n1 + n2)) ** 2


def reflectance_script_text() -> str:
    """Return the ``reflectance.py`` contents for the fixed smoke case.

    This is the official Meep tutorial script ``examples/refl-angular.py``
    specialised to ``theta = 0`` (normal incidence, 1d cell) with the
    tutorial defaults, plus a JSON dump of the raw flux spectra
    (``meep_flux.json``) so the adapter can parse solver output without
    trusting printed text. The script prints one ``refl:`` line per
    frequency to stdout, exactly as the tutorial does.
    """

    return (
        '"""Text-to-Layout Meep reflectance probe.\n'
        "\n"
        "Adapted from the official Meep Python tutorial 'Angular\n"
        "Reflectance Spectrum of a Planar Interface'\n"
        "(examples/refl-angular.py, run with -theta 0): normal-incidence\n"
        "reflectance of a planar air-dielectric interface (n = 3.5),\n"
        "1d cell, P-polarisation. The only additions to the tutorial\n"
        "script are the meep_flux.json dump of the raw flux spectra and\n"
        "the fixed resolution / frequency grid recorded here.\n"
        '"""\n'
        "\n"
        "import json\n"
        "import math\n"
        "\n"
        "import meep as mp\n"
        "\n"
        "\n"
        "def main():\n"
        "    resolution = 200  # pixels/um (tutorial default)\n"
        "    dpml = 1.0  # PML thickness\n"
        "    sz = 10 + 2 * dpml  # size of cell (without PMLs)\n"
        "    cell_size = mp.Vector3(0, 0, sz)\n"
        "    pml_layers = [mp.PML(dpml)]\n"
        "    wvl_min = 0.4  # min wavelength\n"
        "    wvl_max = 0.8  # max wavelength\n"
        "    fmin = 1 / wvl_max  # min frequency\n"
        "    fmax = 1 / wvl_min  # max frequency\n"
        "    fcen = 0.5 * (fmin + fmax)  # center frequency\n"
        "    df = fmax - fmin  # frequency width\n"
        "    nfreq = 50  # number of frequency bins\n"
        "    theta_r = 0.0  # normal incidence\n"
        "    k = mp.Vector3(math.sin(theta_r), 0, math.cos(theta_r)).scale(fmin)\n"
        "    dimensions = 1  # normal incidence forces a 1d cell\n"
        "    sources = [mp.Source(mp.GaussianSource(fcen, fwidth=df),\n"
        "                         component=mp.Ex,\n"
        "                         center=mp.Vector3(0, 0, -0.5 * sz + dpml))]\n"
        "    sim = mp.Simulation(cell_size=cell_size,\n"
        "                        boundary_layers=pml_layers,\n"
        "                        sources=sources,\n"
        "                        k_point=k,\n"
        "                        dimensions=dimensions,\n"
        "                        resolution=resolution)\n"
        "    refl_fr = mp.FluxRegion(center=mp.Vector3(0, 0, -0.25 * sz))\n"
        "    refl = sim.add_flux(fcen, df, nfreq, refl_fr)\n"
        "    sim.run(until_after_sources=mp.stop_when_fields_decayed(\n"
        "        50, mp.Ex, mp.Vector3(0, 0, -0.5 * sz + dpml), 1e-9))\n"
        "    empty_flux = mp.get_fluxes(refl)\n"
        "    empty_data = sim.get_flux_data(refl)\n"
        "    sim.reset_meep()\n"
        "    geometry = [mp.Block(size=mp.Vector3(mp.inf, mp.inf, 0.5 * sz),\n"
        "                         center=mp.Vector3(0, 0, 0.25 * sz),\n"
        "                         material=mp.Medium(index=3.5))]\n"
        "    sim = mp.Simulation(cell_size=cell_size,\n"
        "                        geometry=geometry,\n"
        "                        boundary_layers=pml_layers,\n"
        "                        sources=sources,\n"
        "                        k_point=k,\n"
        "                        dimensions=dimensions,\n"
        "                        resolution=resolution)\n"
        "    refl = sim.add_flux(fcen, df, nfreq, refl_fr)\n"
        "    sim.load_minus_flux_data(refl, empty_data)\n"
        "    sim.run(until_after_sources=mp.stop_when_fields_decayed(\n"
        "        50, mp.Ex, mp.Vector3(0, 0, -0.5 * sz + dpml), 1e-9))\n"
        "    refl_flux = mp.get_fluxes(refl)\n"
        "    freqs = mp.get_flux_freqs(refl)\n"
        "    reflectance = []\n"
        "    for i in range(nfreq):\n"
        "        r_value = -refl_flux[i] / empty_flux[i]\n"
        "        reflectance.append(float(r_value))\n"
        '        print("refl:, {}, {}, {}, {}".format(\n'
        "            k.x, 1 / freqs[i],\n"
        "            math.degrees(math.asin(k.x / freqs[i])), r_value))\n"
        '    with open("meep_flux.json", "w", encoding="utf-8") as fh:\n'
        "        json.dump({\n"
        '            "schema": "textlayout.meep-flux.v1",\n'
        '            "frequencies": [float(f) for f in freqs],\n'
        '            "wavelengths_um": [float(1 / f) for f in freqs],\n'
        '            "empty_flux": [float(v) for v in empty_flux],\n'
        '            "refl_flux": [float(v) for v in refl_flux],\n'
        '            "reflectance": reflectance,\n'
        "        }, fh, indent=2)\n"
        '        fh.write("\\n")\n'
        "\n"
        "\n"
        'if __name__ == "__main__":\n'
        "    main()\n"
    )


class MeepInput(BaseModel):
    """Explicit inputs for the fixed reflectance smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    meep_version: str = Field(default=MEEP_VERSION, pattern=r"^1\.35\.1$")
    meep_commit: str = Field(default=MEEP_COMMIT, min_length=40, max_length=40)
    conda_build: str = Field(default=MEEP_CONDA_BUILD)
    conda_sha256: str = Field(default=MEEP_CONDA_SHA256, min_length=64, max_length=64)
    input_file: str = Field(default="reflectance.py")
    resolution: int = Field(default=RESOLUTION, gt=0)
    dpml: float = Field(default=DPML, gt=0)
    cell_sz: float = Field(default=CELL_SZ, gt=0)
    wvl_min_um: float = Field(default=WVL_MIN_UM, gt=0)
    wvl_max_um: float = Field(default=WVL_MAX_UM, gt=0)
    fmin: float = Field(default=FMIN, gt=0)
    fmax: float = Field(default=FMAX, gt=0)
    fcen: float = Field(default=FCEN, gt=0)
    df: float = Field(default=DF, gt=0)
    nfreq: int = Field(default=NFREQ, gt=0)
    dielectric_index: float = Field(default=DIELECTRIC_INDEX, gt=0)
    fresnel_reflectance: float = Field(default=FRESNEL_REFLECTANCE, gt=0)


class MeepRunAssessment(BaseModel):
    """Strict reading of a ``meep_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.meep-reflectance-run\.v1$",
    )
    mean_reflectance: float = Field(ge=0)
    fresnel_reflectance: float = Field(gt=0)
    rel_mean_reflectance_error: float = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> MeepInput:
    """The one predeclared smoke case, from the module-level truth."""

    return MeepInput()


def parse_flux_record(record: dict[str, Any]) -> list[float]:
    """Extract the reflectance list from a raw ``meep_flux.json`` record.

    The record is solver output (frequencies, incident and reflected
    fluxes, per-frequency reflectance); a record that is not a JSON
    object, has the wrong schema, or carries non-finite or unphysical
    (outside ``[0, 1]``) reflectance values is a hard parser failure,
    never a number.
    """

    if not isinstance(record, dict):
        raise ValueError("Meep flux record is not a JSON object")
    if record.get("schema") != "textlayout.meep-flux.v1":
        raise ValueError(f"unexpected Meep flux schema: {record.get('schema')!r}")
    reflectance = record.get("reflectance")
    frequencies = record.get("frequencies")
    empty_flux = record.get("empty_flux")
    refl_flux = record.get("refl_flux")
    if not (
        isinstance(reflectance, list)
        and isinstance(frequencies, list)
        and isinstance(empty_flux, list)
        and isinstance(refl_flux, list)
    ):
        raise ValueError("Meep flux record is missing required lists")
    if not (
        len(reflectance) == len(frequencies) == len(empty_flux) == len(refl_flux)
        and len(reflectance) == NFREQ
    ):
        raise ValueError(
            f"expected {NFREQ} flux entries, found "
            f"{len(reflectance)}/{len(frequencies)}/"
            f"{len(empty_flux)}/{len(refl_flux)}"
        )
    values: list[float] = []
    for value in reflectance:
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("non-finite reflectance in Meep flux record")
        if not 0.0 <= number <= 1.0:
            raise ValueError(f"unphysical reflectance outside [0, 1]: {number:g}")
        values.append(number)
    return values


def _python_from_candidate(candidate: Path) -> str | None:
    """Resolve a discovery candidate to a Meep-capable Python, or None.

    A file named ``python``/``python3`` is used as-is; a file named
    ``meep`` resolves to the sibling ``bin/python`` of the same prefix;
    a directory resolves to its ``bin/python``.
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
    if candidate.name in _MEEP_NAMES:
        return _python_from_candidate(candidate.parent.parent)
    return None


def discover_meep(explicit: str | None = None) -> str | None:
    """Return the discovered Meep-capable Python interpreter, or None.

    Order: explicit path, ``TEXTLAYOUT_MEEP``, the ``meep`` CLI on PATH
    and in the repository ``.tools`` tree (via
    ``textlayout.simulation.runners``; the interpreter is the sibling
    ``bin/python`` of the same prefix), then the isolated install at
    ``$HOME/.cache/textlayout-meep/env/bin/python``. Discovery never
    installs, downloads, or executes any Meep workload beyond the
    ``import meep`` version probe.
    """

    for raw in (explicit, os.environ.get(MEEP_ENV_VAR)):
        if raw:
            found = _python_from_candidate(Path(raw).expanduser())
            if found is not None:
                return found
    cli = find_executable(_MEEP_NAMES)
    if cli is not None:
        found = _python_from_candidate(Path(cli))
        if found is not None:
            return found
    cache_python = (
        Path.home() / ".cache" / MEEP_CACHE_DIRNAME / "env" / "bin" / "python"
    )
    if cache_python.is_file() and os.access(cache_python, os.X_OK):
        return str(cache_python)
    return None


def meep_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered Meep Python, or None."""

    python = discover_meep(explicit)
    if python is None:
        return None
    try:
        completed = subprocess.run(
            [python, "-c", "import meep; print(meep.__version__)"],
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


def meep_available(explicit: str | None = None) -> bool:
    """True only when the pinned Meep 1.35.1 Python is discoverable."""

    if discover_meep(explicit) is None:
        return False
    return meep_version(explicit) == MEEP_VERSION


def assess_meep_run(run: dict[str, Any]) -> MeepRunAssessment:
    """Validate a run record and judge it against the acceptance gate.

    The gate is recomputed here from the recorded error, never trusted
    from the record's own ``all_gates_pass`` flag, so a tampered record
    cannot pass by editing the flag.
    """

    try:
        results = run["results"]
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and float(results["rel_mean_reflectance_error"])
            <= GATE_MAX_REL_MEAN_REFLECTANCE_ERROR
            and float(results["mean_reflectance"]) > 0
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Meep run record is missing required fields: {exc}") from exc
    return MeepRunAssessment(
        record_schema=run["schema"],
        mean_reflectance=float(results["mean_reflectance"]),
        fresnel_reflectance=float(results["fresnel_reflectance"]),
        rel_mean_reflectance_error=float(results["rel_mean_reflectance_error"]),
        return_code=int(results["return_code"]),
        solver_success=bool(results["solver_success"]),
        all_gates_pass=all_pass,
    )


@dataclass(frozen=True, slots=True)
class MeepAdapter:
    """Fixed-probe Meep adapter satisfying ``SolverAdapter``."""

    name: str = "meep"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_meep(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return meep_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed reflectance smoke-case input; no solve is run here.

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
                solver="meep",
                readiness_level=0,
                reason=f"Meep probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="meep",
                readiness_level=0,
                reason=f"Meep probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        (out / inputs.input_file).write_text(
            reflectance_script_text(), encoding="utf-8"
        )
        payload = out / "meep_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="meep",
            readiness_level=2,
            reason="Meep reflectance probe input prepared; no solve run.",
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
        timeout_seconds: int = 1800,
    ) -> SimulationResult:
        """Run the pinned Meep Python on the probe and compare to Fresnel."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="meep",
                readiness_level=prepared.readiness_level,
                reason="Prepared Meep run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = MeepInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="meep",
                readiness_level=prepared.readiness_level,
                reason=f"Meep probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="meep",
                readiness_level=prepared.readiness_level,
                reason=(
                    "Meep 1.35.1 is not installed; returning SKIPPED_SOLVER_ABSENT."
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
                    "Meep 1.35.1 Python disappeared after availability check"
                )
            command = [python_path, inputs.input_file]
            execution = run_subprocess(
                command,
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="meep",
            )
            if execution.returncode != 0:
                raise ValueError(
                    f"Meep reflectance run failed with return code "
                    f"{execution.returncode}"
                )
            flux_path = out / "meep_flux.json"
            require_artifact(flux_path, "Meep flux record")
            reflectance = parse_flux_record(
                json.loads(flux_path.read_text(encoding="utf-8"))
            )
            mean_reflectance = sum(reflectance) / len(reflectance)
            analytic = inputs.fresnel_reflectance
            rel_error = abs(mean_reflectance - analytic) / analytic
            gates = {
                "rel_mean_reflectance_error": (
                    rel_error <= GATE_MAX_REL_MEAN_REFLECTANCE_ERROR
                ),
                "solver_success": execution.returncode == 0,
            }
            record = {
                "schema": "textlayout.meep-reflectance-run.v1",
                "engine": (
                    "meep reflectance.py (normal-incidence Fresnel "
                    "reflectance probe, n=3.5, resolution 200)"
                ),
                "meep_version": meep_version(executable),
                "meep_commit": MEEP_COMMIT,
                "meep_python": python_path,
                "meep_python_sha256": _file_sha256(Path(python_path)),
                "truth": {
                    "resolution": inputs.resolution,
                    "dpml": inputs.dpml,
                    "cell_sz": inputs.cell_sz,
                    "wvl_min_um": inputs.wvl_min_um,
                    "wvl_max_um": inputs.wvl_max_um,
                    "fmin": inputs.fmin,
                    "fmax": inputs.fmax,
                    "fcen": inputs.fcen,
                    "df": inputs.df,
                    "nfreq": inputs.nfreq,
                    "dielectric_index": inputs.dielectric_index,
                    "fresnel_reflectance": analytic,
                },
                "solver_options": {
                    "tutorial": (
                        "Meep Python tutorial 'Angular Reflectance Spectrum "
                        "of a Planar Interface' (examples/refl-angular.py, "
                        "-theta 0)"
                    ),
                    "timeout_seconds": timeout_seconds,
                },
                "results": {
                    "mean_reflectance": mean_reflectance,
                    "min_reflectance": min(reflectance),
                    "max_reflectance": max(reflectance),
                    "fresnel_reflectance": analytic,
                    "rel_mean_reflectance_error": rel_error,
                    "return_code": execution.returncode,
                    "solver_success": execution.returncode == 0,
                    "runtime_seconds": execution.runtime_seconds,
                },
                "gates": {
                    "max_rel_mean_reflectance_error": (
                        GATE_MAX_REL_MEAN_REFLECTANCE_ERROR
                    ),
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    inputs.input_file: _file_sha256(out / inputs.input_file),
                },
            }
            run_path = out / "meep_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "Meep run record")
            require_artifact(execution.stdout_path, "Meep stdout")
            require_artifact(execution.stderr_path, "Meep stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="meep",
                readiness_level=prepared.readiness_level,
                reason=f"Meep reflectance run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "mean_reflectance": mean_reflectance,
            "min_reflectance": min(reflectance),
            "max_reflectance": max(reflectance),
            "fresnel_reflectance": analytic,
            "rel_mean_reflectance_error": rel_error,
            "all_gates_pass": all_pass,
            "meep_version": record["meep_version"],
            "meep_commit": MEEP_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / "meep_run.json"),
                "flux": str(out / "meep_flux.json"),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="meep",
            readiness_level=4 if all_pass else 3,
            reason=(
                "Meep 1.35.1 mean reflectance agrees with the Fresnel "
                "normal-incidence value within the gate."
                if all_pass
                else "Meep 1.35.1 reflectance run executed; the Fresnel gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                mean_reflectance,
                analytic,
                GATE_MAX_REL_MEAN_REFLECTANCE_ERROR * 100.0,
                "normal-incidence Fresnel reflectance (n=3.5)",
            ),
            warnings=(
                "Fixed normal-incidence Fresnel reflectance probe only; not "
                "a waveguide, resonator, Mie, adjoint, or full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"Meep {record['meep_version']}",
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

    def parse(self, output: Path) -> MeepRunAssessment:
        """Read a ``meep_run.json`` and judge it against the gate."""

        path = Path(output)
        if path.is_dir():
            path = path / "meep_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"Meep run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("Meep run record is not a JSON object")
        return assess_meep_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "meep"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the mean Meep 1.35.1 reflectance of a
        planar air-dielectric (n = 3.5) interface at normal incidence
        agrees with the exact Fresnel value ``((1-n)/(1+n))**2`` within
        the stated gate. No waveguide, resonator, Mie, adjoint, or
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
            "schema": "textlayout.meep-adapter-evidence.v1",
            "solver": "meep",
            "required_meep_version": MEEP_VERSION,
            "source_pin": MEEP_COMMIT,
            "conda_build": MEEP_CONDA_BUILD,
            "conda_sha256": MEEP_CONDA_SHA256,
            "quantity": "mean normal-incidence reflectance vs Fresnel "
            "((1-n)/(1+n))**2 for n=3.5",
            "gates": {
                "max_rel_mean_reflectance_error": (GATE_MAX_REL_MEAN_REFLECTANCE_ERROR),
            },
            "status": status.value,
            "parser": "textlayout.solvers.meep_adapter.MeepAdapter.parse",
            "result": result.to_dict(),
        }


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


__all__ = [
    "CELL_SZ",
    "DF",
    "DIELECTRIC_INDEX",
    "DPML",
    "FCEN",
    "FMAX",
    "FMIN",
    "FRESNEL_REFLECTANCE",
    "GATE_MAX_REL_MEAN_REFLECTANCE_ERROR",
    "MEEP_CACHE_DIRNAME",
    "MEEP_COMMIT",
    "MEEP_CONDA_BUILD",
    "MEEP_CONDA_SHA256",
    "MEEP_ENV_VAR",
    "MEEP_SOURCE",
    "MEEP_VERSION",
    "NFREQ",
    "RESOLUTION",
    "WVL_MAX_UM",
    "WVL_MIN_UM",
    "MeepAdapter",
    "MeepInput",
    "MeepRunAssessment",
    "assess_meep_run",
    "default_input",
    "discover_meep",
    "fresnel_reflectance",
    "meep_available",
    "meep_version",
    "parse_flux_record",
    "reflectance_script_text",
]
