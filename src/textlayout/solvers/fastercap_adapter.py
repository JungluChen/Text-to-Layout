"""Typed FasterCap adapter: isolated-sphere capacitance probe.

FasterCap is FastFieldSolvers' three- and two-dimensional capacitance
extraction program (multipole-accelerated boundary-element solver, LGPL
2.1). The bounded scope is the one hardware-free numeric surface it
exposes that can be executed on this machine and checked against an exact
first-principles reference: a single isolated conducting sphere of radius
1 m in air, whose capacitance is exactly ``C = 4 * pi * eps_0 * R``. The
adapter generates the sphere mesh deterministically (subdivided
icosahedron, 1280 triangular panels), runs the pinned FasterCap 6.0.7
headless binary in automatic-refinement mode (``-b -a0.01``), parses the
last capacitance matrix printed on stdout, and gates the single diagonal
value against the analytic capacitance. The IDC effective-medium
preparation, dielectric interfaces, two-conductor mutual extraction, and
the rest of the toolkit are out of scope; the pre-existing IDC surface
lives in ``textlayout.simulation.fastercap`` and keeps its own evidence.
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
from textlayout.simulation.fastercap import _capture_solver_version, _find_solver
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact, run_subprocess

FASTERCAP_SOURCE = "https://github.com/ediloren/FasterCap"
FASTERCAP_VERSION = "6.0.7"
FASTERCAP_COMMIT = "b42179a8fdd25ab42fe45527282b4a738d7e7f87"
FASTERCAP_SOURCE_SHA256 = (
    "fe64f2cff785194274861ec4a0bd8e67c4decd3cd7cef672c56ebb7cb3169ae4"
)
GEOMETRY_COMMIT = "de03ffebfd5013b96102bd60f71c8fe8b73870e2"
GEOMETRY_SOURCE_SHA256 = (
    "b6c595dad7cb6b21f0414554d312569b85bbb39750fa542fe41ee2fa277272da"
)
LINALGEBRA_COMMIT = "627132d70bfd7eadd727f930286938a5a01d9914"
LINALGEBRA_SOURCE_SHA256 = (
    "4065e6dca5f3b948d9e9fbf9890450db37c6ed733e1156b4dba9bf72b4281bd6"
)
FASTERCAP_ENV_VAR = "TEXTLAYOUT_FASTERCAP"
FASTERCAP_CACHE_DIRNAME = "textlayout-fastercap"

#: Fixed smoke case: an isolated conducting sphere of radius 1 m in air
#: (relative permittivity 1). The mesh is a subdivided icosahedron at
#: depth 3, i.e. 20 * 4**3 = 1280 triangular panels, every vertex exactly
#: on the unit sphere. FasterCap's automatic refinement (``-a0.01``)
#: refines from this coarse input; the manual recommends starting coarse.
SPHERE_RADIUS_M = 1.0
SPHERE_SUBDIVISION_DEPTH = 3
SPHERE_PANEL_COUNT = 1280
SPHERE_CONDUCTOR_NAME = "sphere"

#: Vacuum permittivity, CODATA-2018 value in F/m. The isolated-sphere
#: capacitance ``C = 4 * pi * eps_0 * R`` is exact for a perfect sphere;
#: the faceted input mesh and FasterCap's discretisation are the only
#: error sources, which the gate below bounds.
EPSILON_0_F_PER_M = 8.8541878128e-12

#: Acceptance gate for the solver capacitance against the analytic value.
#: The isolated 6.0.7 build on this machine converges to a relative error
#: of 2.8e-3 (see ``docs/integrations/fastercap.md``), so the 1% gate sits
#: roughly 3.6x above the observed discretisation error while still
#: rejecting a wrong mesh, input file, or binary.
GATE_MAX_REL_CAP_ERROR = 0.01

_VERSION_RE = re.compile(r"(\d+\.\d+\.\d+)")
_MATRIX_HEADING_RE = re.compile(r"^\s*Capacitance matrix is\s*:\s*$", re.IGNORECASE)
_DIMENSION_RE = re.compile(r"Dimension\s+(\d+)\s*x\s*(\d+)", re.IGNORECASE)


def analytic_capacitance_f(radius_m: float = SPHERE_RADIUS_M) -> float:
    """Exact capacitance of an isolated conducting sphere, in farads."""

    return 4.0 * math.pi * EPSILON_0_F_PER_M * radius_m


def _normalize(vertex: tuple[float, float, float]) -> tuple[float, float, float]:
    length = math.sqrt(sum(component * component for component in vertex))
    return (vertex[0] / length, vertex[1] / length, vertex[2] / length)


def _midpoint(
    first: tuple[float, float, float],
    second: tuple[float, float, float],
) -> tuple[float, float, float]:
    return _normalize(
        (
            (first[0] + second[0]) / 2.0,
            (first[1] + second[1]) / 2.0,
            (first[2] + second[2]) / 2.0,
        )
    )


def icosphere_triangles(
    depth: int = SPHERE_SUBDIVISION_DEPTH,
) -> tuple[tuple[tuple[float, float, float], ...], ...]:
    """Deterministic unit-sphere triangulation (subdivided icosahedron).

    Vertices are shared through a midpoint cache, so the mesh is
    watertight: every edge belongs to exactly two triangles. At depth 3
    the mesh has 1280 triangles, 642 vertices, and 1920 edges.
    """

    t = (1.0 + math.sqrt(5.0)) / 2.0
    vertices: list[tuple[float, float, float]] = [
        _normalize(vertex)
        for vertex in (
            (-1.0, t, 0.0),
            (1.0, t, 0.0),
            (-1.0, -t, 0.0),
            (1.0, -t, 0.0),
            (0.0, -1.0, t),
            (0.0, 1.0, t),
            (0.0, -1.0, -t),
            (0.0, 1.0, -t),
            (t, 0.0, -1.0),
            (t, 0.0, 1.0),
            (-t, 0.0, -1.0),
            (-t, 0.0, 1.0),
        )
    ]
    faces: list[tuple[int, int, int]] = [
        (0, 11, 5),
        (0, 5, 1),
        (0, 1, 7),
        (0, 7, 10),
        (0, 10, 11),
        (1, 5, 9),
        (5, 11, 4),
        (11, 10, 2),
        (10, 7, 6),
        (7, 1, 8),
        (3, 9, 4),
        (3, 4, 2),
        (3, 2, 6),
        (3, 6, 8),
        (3, 8, 9),
        (4, 9, 5),
        (2, 4, 11),
        (6, 2, 10),
        (8, 6, 7),
        (9, 8, 1),
    ]
    cache: dict[tuple[int, int], int] = {}

    def midpoint_index(i: int, j: int) -> int:
        key = (i, j) if i < j else (j, i)
        if key not in cache:
            cache[key] = len(vertices)
            vertices.append(_midpoint(vertices[i], vertices[j]))
        return cache[key]

    for _ in range(depth):
        refined: list[tuple[int, int, int]] = []
        for a, b, c in faces:
            ab = midpoint_index(a, b)
            bc = midpoint_index(b, c)
            ca = midpoint_index(c, a)
            refined.extend(((a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca)))
        faces = refined
    return tuple(tuple(vertices[index] for index in face) for face in faces)


def sphere_input_text() -> tuple[str, str]:
    """Return the (list file, panel file) contents for the sphere probe.

    The list file references the panel file with a conductor in air
    (relative permittivity 1.0) at zero offset, per the FasterCap 3D
    input-file documentation (``C <file> <outperm> <xoffset> <yoffset>
    <zoffset>``; ``T <condname> <x1> <y1> <z1> ...``). Both files start
    with a comment line: the first line of any FasterCap input file is
    ignored.
    """

    triangles = icosphere_triangles()
    panel_lines = ["* Text-to-Layout FasterCap sphere probe: unit-sphere panels"]
    for triangle in triangles:
        coords = " ".join(
            f"{component:.12g}" for vertex in triangle for component in vertex
        )
        panel_lines.append(f"T {SPHERE_CONDUCTOR_NAME} {coords}")
    list_lines = [
        "* Text-to-Layout FasterCap sphere probe: isolated sphere, R = 1 m, air",
        "C sphere.txt 1.0 0 0 0",
    ]
    return "\n".join(list_lines) + "\n", "\n".join(panel_lines) + "\n"


class SphereInput(BaseModel):
    """Explicit inputs for the fixed isolated-sphere smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    fastercap_version: str = Field(default=FASTERCAP_VERSION, pattern=r"^6\.0\.7$")
    fastercap_commit: str = Field(
        default=FASTERCAP_COMMIT, min_length=40, max_length=40
    )
    source_archive_sha256: str = Field(
        default=FASTERCAP_SOURCE_SHA256, min_length=64, max_length=64
    )
    geometry_commit: str = Field(default=GEOMETRY_COMMIT, min_length=40, max_length=40)
    linalg_commit: str = Field(default=LINALGEBRA_COMMIT, min_length=40, max_length=40)
    list_file: str = Field(default="sphere.lst")
    panel_file: str = Field(default="sphere.txt")
    sphere_radius_m: float = Field(default=SPHERE_RADIUS_M, gt=0)
    subdivision_depth: int = Field(default=SPHERE_SUBDIVISION_DEPTH, ge=0)
    panel_count: int = Field(default=SPHERE_PANEL_COUNT, gt=0)
    analytic_capacitance_f: float = Field(default=analytic_capacitance_f(), gt=0)


class FasterCapRunAssessment(BaseModel):
    """Strict reading of a ``fastercap_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.fastercap-sphere-run\.v1$"
    )
    capacitance_f: float = Field(gt=0)
    analytic_capacitance_f: float = Field(gt=0)
    rel_cap_error: float = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> SphereInput:
    """The one predeclared smoke case, from the module-level truth."""

    return SphereInput()


def parse_capacitance_matrix_stdout(text: str) -> list[list[float]]:
    """Parse the LAST capacitance matrix printed by FasterCap on stdout.

    With automatic refinement (``-a``) FasterCap prints one matrix per
    refinement pass; only the last is the converged result, and early
    passes can be numerically invalid. A matrix that violates the
    Maxwell sign convention (non-positive diagonal, positive
    off-diagonal) is a hard parser failure, never a number.
    """

    lines = text.splitlines()
    headings = [
        index for index, line in enumerate(lines) if _MATRIX_HEADING_RE.match(line)
    ]
    if not headings:
        raise ValueError("missing 'Capacitance matrix is:' heading")
    remaining = lines[headings[-1] + 1 :]
    dimension: tuple[int, int] | None = None
    dimension_line = 0
    for offset, candidate in enumerate(remaining[:10]):
        match = _DIMENSION_RE.search(candidate)
        if match:
            dimension = (int(match.group(1)), int(match.group(2)))
            dimension_line = offset
            break
    if dimension is None or dimension[0] != dimension[1] or dimension[0] < 1:
        raise ValueError("missing or invalid FasterCap matrix dimension")
    n = dimension[0]
    rows: list[list[float]] = []
    for data_line in remaining[dimension_line + 1 :]:
        stripped = data_line.strip()
        if not stripped:
            continue
        tokens = stripped.split()
        if tokens and tokens[0].lower() == "dimension":
            continue
        if len(tokens) < 1 + n:
            if rows:
                break
            continue
        try:
            values = [float(token) for token in tokens[1 : 1 + n]]
        except ValueError:
            if rows:
                break
            continue
        if not all(math.isfinite(value) for value in values):
            raise ValueError("non-finite value in FasterCap capacitance matrix")
        rows.append(values)
        if len(rows) >= n:
            break
    if len(rows) != n:
        raise ValueError(
            f"expected {n} FasterCap capacitance-matrix rows, found {len(rows)}"
        )
    if any(len(row) != n for row in rows):
        raise ValueError("malformed FasterCap capacitance matrix")
    return _validate_maxwell_matrix(rows)


def _validate_maxwell_matrix(rows: list[list[float]]) -> list[list[float]]:
    """Reject non-physical Maxwell capacitance matrices (see module note)."""

    for i, row in enumerate(rows):
        if row[i] <= 0:
            raise ValueError(
                f"non-physical capacitance matrix: diagonal element [{i}][{i}] = "
                f"{row[i]:g} F is not positive (unconverged or invalid solve)"
            )
        for j, value in enumerate(row):
            if j != i and value > 0:
                raise ValueError(
                    f"non-physical capacitance matrix: off-diagonal element [{i}][{j}] = "
                    f"{value:g} F is positive (unconverged or invalid solve)"
                )
    return rows


def discover_fastercap(explicit: str | None = None) -> str | None:
    """Return the discovered FasterCap binary path, or None.

    Order: explicit path, ``TEXTLAYOUT_FASTERCAP``, the repository
    ``.tools/FasterCap/bin`` tree and PATH (via
    ``textlayout.simulation.fastercap._find_solver``), then the isolated
    install at ``$HOME/.cache/textlayout-fastercap/install/bin``.
    Discovery never installs, downloads, or executes any FasterCap
    workload beyond its ``-bv`` version probe.
    """

    found = _find_solver(explicit)
    if found is not None:
        return found
    cache_binary = (
        Path.home()
        / ".cache"
        / FASTERCAP_CACHE_DIRNAME
        / "install"
        / "bin"
        / "FasterCap"
    )
    if cache_binary.is_file() and os.access(cache_binary, os.X_OK):
        return str(cache_binary)
    return None


def fastercap_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered FasterCap binary, or None."""

    executable = discover_fastercap(explicit)
    if executable is None:
        return None
    try:
        banner = _capture_solver_version(executable, Path.cwd())
    except Exception:
        return None
    if banner is None:
        return None
    match = _VERSION_RE.search(banner)
    return match.group(1) if match else None


def fastercap_available(explicit: str | None = None) -> bool:
    """True only when the pinned FasterCap 6.0.7 binary is discoverable."""

    if discover_fastercap(explicit) is None:
        return False
    return fastercap_version(explicit) == FASTERCAP_VERSION


def assess_fastercap_run(run: dict[str, Any]) -> FasterCapRunAssessment:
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
            and float(results["rel_cap_error"]) <= GATE_MAX_REL_CAP_ERROR
            and float(results["capacitance_f"]) > 0
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"FasterCap run record is missing required fields: {exc}"
        ) from exc
    return FasterCapRunAssessment(
        record_schema=run["schema"],
        capacitance_f=float(results["capacitance_f"]),
        analytic_capacitance_f=float(results["analytic_capacitance_f"]),
        rel_cap_error=float(results["rel_cap_error"]),
        return_code=int(results["return_code"]),
        solver_success=bool(results["solver_success"]),
        all_gates_pass=all_pass,
    )


@dataclass(frozen=True, slots=True)
class FasterCapAdapter:
    """Fixed-probe FasterCap adapter satisfying ``SolverAdapter``."""

    name: str = "fastercap"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_fastercap(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return fastercap_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed sphere smoke-case inputs; no solve is run here.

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
                solver="fastercap",
                readiness_level=0,
                reason=f"FasterCap probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="fastercap",
                readiness_level=0,
                reason=f"FasterCap probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        list_text, panel_text = sphere_input_text()
        (out / inputs.list_file).write_text(list_text, encoding="ascii")
        (out / inputs.panel_file).write_text(panel_text, encoding="ascii")
        payload = out / "fastercap_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="fastercap",
            readiness_level=2,
            reason="FasterCap sphere probe inputs prepared; no solve run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "list_file": str(out / inputs.list_file),
                "panel_file": str(out / inputs.panel_file),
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
        """Run the pinned FasterCap binary on the sphere and compare to analytic."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="fastercap",
                readiness_level=prepared.readiness_level,
                reason="Prepared FasterCap run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = SphereInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="fastercap",
                readiness_level=prepared.readiness_level,
                reason=f"FasterCap probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="fastercap",
                readiness_level=prepared.readiness_level,
                reason=(
                    "FasterCap 6.0.7 is not installed; returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            executable_path = self.discover(executable)
            if executable_path is None:
                raise ValueError(
                    "FasterCap 6.0.7 binary disappeared after availability check"
                )
            command = [executable_path, "-b", "-a0.01", inputs.list_file]
            execution = run_subprocess(
                command,
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="fastercap",
            )
            if execution.returncode != 0:
                raise ValueError(
                    f"FasterCap sphere run failed with return code {execution.returncode}"
                )
            matrix = parse_capacitance_matrix_stdout(execution.stdout)
            if len(matrix) != 1 or len(matrix[0]) != 1:
                raise ValueError(
                    f"FasterCap sphere run returned a {len(matrix)}x{len(matrix[0])} "
                    "matrix, expected 1x1 for a single isolated sphere"
                )
            capacitance_f = matrix[0][0]
            analytic_f = inputs.analytic_capacitance_f
            rel_error = abs(capacitance_f - analytic_f) / analytic_f
            gates = {
                "rel_cap_error": rel_error <= GATE_MAX_REL_CAP_ERROR,
                "solver_success": execution.returncode == 0,
            }
            record = {
                "schema": "textlayout.fastercap-sphere-run.v1",
                "engine": "FasterCap -b -a0.01 sphere.lst (isolated unit sphere)",
                "fastercap_version": fastercap_version(executable),
                "fastercap_commit": FASTERCAP_COMMIT,
                "fastercap_executable": executable_path,
                "fastercap_executable_sha256": _file_sha256(Path(executable_path)),
                "truth": {
                    "sphere_radius_m": inputs.sphere_radius_m,
                    "subdivision_depth": inputs.subdivision_depth,
                    "panel_count": inputs.panel_count,
                    "epsilon_0_f_per_m": EPSILON_0_F_PER_M,
                    "analytic_capacitance_f": analytic_f,
                },
                "solver_options": {
                    "auto_relative_error": 0.01,
                    "timeout_seconds": timeout_seconds,
                },
                "results": {
                    "capacitance_f": capacitance_f,
                    "capacitance_pf": capacitance_f * 1e12,
                    "analytic_capacitance_f": analytic_f,
                    "analytic_capacitance_pf": analytic_f * 1e12,
                    "rel_cap_error": rel_error,
                    "return_code": execution.returncode,
                    "solver_success": execution.returncode == 0,
                    "runtime_seconds": execution.runtime_seconds,
                },
                "gates": {"max_rel_cap_error": GATE_MAX_REL_CAP_ERROR},
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    inputs.list_file: _file_sha256(out / inputs.list_file),
                    inputs.panel_file: _file_sha256(out / inputs.panel_file),
                },
            }
            run_path = out / "fastercap_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "FasterCap run record")
            require_artifact(execution.stdout_path, "FasterCap stdout")
            require_artifact(execution.stderr_path, "FasterCap stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="fastercap",
                readiness_level=prepared.readiness_level,
                reason=f"FasterCap sphere run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "capacitance_f": capacitance_f,
            "capacitance_pf": capacitance_f * 1e12,
            "analytic_capacitance_f": analytic_f,
            "analytic_capacitance_pf": analytic_f * 1e12,
            "rel_cap_error": rel_error,
            "all_gates_pass": all_pass,
            "fastercap_version": record["fastercap_version"],
            "fastercap_commit": FASTERCAP_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / "fastercap_run.json"),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="fastercap",
            readiness_level=4 if all_pass else 3,
            reason=(
                "FasterCap 6.0.7 sphere capacitance agrees with the analytic "
                "isolated-sphere value within the gate."
                if all_pass
                else "FasterCap 6.0.7 sphere run executed; the capacitance gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                capacitance_f,
                analytic_f,
                GATE_MAX_REL_CAP_ERROR * 100.0,
                "isolated-sphere capacitance",
            ),
            warnings=(
                "Fixed isolated-sphere capacitance probe only; not an IDC, "
                "dielectric-interface, or full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"FasterCap {record['fastercap_version']}",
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

    def parse(self, output: Path) -> FasterCapRunAssessment:
        """Read a ``fastercap_run.json`` and judge it against the gate."""

        path = Path(output)
        if path.is_dir():
            path = path / "fastercap_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(
                f"FasterCap run record is missing or invalid: {exc}"
            ) from exc
        if not isinstance(record, dict):
            raise ValueError("FasterCap run record is not a JSON object")
        return assess_fastercap_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "fastercap"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the isolated-sphere capacitance from
        FasterCap 6.0.7 agrees with the exact analytic value ``4 * pi *
        eps_0 * R`` within the stated gate. No IDC, dielectric-interface,
        or full-toolkit claim is implied.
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
            "schema": "textlayout.fastercap-adapter-evidence.v1",
            "solver": "fastercap",
            "required_fastercap_version": FASTERCAP_VERSION,
            "source_pin": FASTERCAP_COMMIT,
            "source_archive_sha256": FASTERCAP_SOURCE_SHA256,
            "quantity": "isolated-sphere capacitance vs analytic 4*pi*eps_0*R",
            "gates": {"max_rel_cap_error": GATE_MAX_REL_CAP_ERROR},
            "status": status.value,
            "parser": "textlayout.solvers.fastercap_adapter.FasterCapAdapter.parse",
            "result": result.to_dict(),
        }


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


__all__ = [
    "EPSILON_0_F_PER_M",
    "FASTERCAP_CACHE_DIRNAME",
    "FASTERCAP_COMMIT",
    "FASTERCAP_ENV_VAR",
    "FASTERCAP_SOURCE",
    "FASTERCAP_SOURCE_SHA256",
    "FASTERCAP_VERSION",
    "GATE_MAX_REL_CAP_ERROR",
    "GEOMETRY_COMMIT",
    "LINALGEBRA_COMMIT",
    "SPHERE_CONDUCTOR_NAME",
    "SPHERE_PANEL_COUNT",
    "SPHERE_RADIUS_M",
    "SPHERE_SUBDIVISION_DEPTH",
    "FasterCapAdapter",
    "FasterCapRunAssessment",
    "SphereInput",
    "analytic_capacitance_f",
    "assess_fastercap_run",
    "default_input",
    "discover_fastercap",
    "fastercap_available",
    "fastercap_version",
    "icosphere_triangles",
    "parse_capacitance_matrix_stdout",
    "sphere_input_text",
]
