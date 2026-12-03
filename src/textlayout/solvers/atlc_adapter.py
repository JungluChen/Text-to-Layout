"""Typed ATLC adapter: coaxial-line characteristic-impedance probe.

ATLC (``sourceforge.net/projects/atlc``) is the open-source, GPL-2.0-or-later
finite-difference CAD package for transmission lines and directional
couplers of arbitrary cross section, written by Dr. David Kirkby (G8WRB).
The bounded scope is the one headless numeric surface it exposes that can
be executed on this machine and checked against a source-backed reference:
the ``atlc`` program run on a coaxial bitmap produced by the bundled
``create_bmp_for_circ_in_circ`` generator. The fixed smoke case is the
upstream man-page example 1 (``create_bmp_for_circ_in_circ(1)``):
``create_bmp_for_circ_in_circ 12 3.9 0 1.0 coaxial_1.bmp`` then
``atlc coaxial_1.bmp`` -- a centred coaxial line, outer diameter 12,
inner diameter 3.9, vacuum dielectric (Er = 1.0). The adapter runs the
pinned generator and atlc on that case, independently re-reads the bitmap
it was given (stdlib only: 24-bit header, colour census, circle diameters
from pixel areas), parses the one-line atlc result, and compares Zo against
the exact first-principles coaxial value Zo = (eta0 / 2*pi) * ln(D/d),
recomputed here from first principles, with the generator's own
theoretical Zo, the sqrt(L/C) identity, the propagation velocity against
c, and the analytic C and L as independent consistency gates. The
directional-coupler programs, the other bitmap generators, the field
bitmaps/binaries, and the rest of the toolkit are out of scope.
"""

from __future__ import annotations

import collections
import hashlib
import json
import math
import os
import re
import struct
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

ATLC_SOURCE = "https://sourceforge.net/projects/atlc/"
ATLC_VERSION = "4.6.1"
#: SourceForge release tarball ``atlc-4.6.1.tar.bz2`` (1,784,110 bytes),
#: verified against the Debian ``atlc_4.6.1.orig.tar.bz2`` SHA-256 before
#: install (identical file).
ATLC_TARBALL_SHA256 = (
    "0ad8f9bb2a9c59ed452ffd8fdbad85a53d0c3022e69d479caa4ab9c0a6841321"
)
ATLC_LICENSE = "GPL-2.0-or-later"
ATLC_ENV_VAR = "TEXTLAYOUT_ATLC"
ATLC_CACHE_DIRNAME = "textlayout-atlc"

#: Fixed smoke case: upstream man-page example 1 -- centred coaxial line,
#: outer diameter 12, inner diameter 3.9, offset 0, vacuum (Er = 1.0).
#: The generator draws it on a 410 x 410 grid at 0.03 units per pixel
#: (outer diameter 400 px, inner diameter 130 px).
D_OUTER = 12.0
D_INNER = 3.9
OFFSET = 0.0
ER = 1.0
BITMAPSIZE = 4
BITMAP_FILE = "coaxial_1.bmp"
GRID_UNITS_PER_PX = 0.03

#: First principles: eta0 = mu0 * c (exact SI: mu0 = 4*pi*1e-7 H/m,
#: c = 299792458 m/s); eps0 is the CODATA 2018 value.
MU0 = 4.0 * math.pi * 1e-7
C_LIGHT_M_PER_S = 299792458.0
ETA0_OHM = MU0 * C_LIGHT_M_PER_S
EPS0_F_PER_M = 8.8541878128e-12

#: Acceptance gates, set after the isolated 4.6.1 run on this machine
#: (see ``docs/integrations/atlc.md``). The 1% gates sit far above the
#: observed errors (Zo 1.3e-5, consistency 1e-7..6e-5) while still
#: rejecting a wrong geometry, case, or install; the 1e-6 theory gate
#: sits far above the observed 3.8e-9 while still rejecting a wrong
#: generator or a misread theoretical value.
GATE_MAX_REL_ZO_ERROR = 0.01
GATE_MAX_REL_CONSISTENCY_ERROR = 0.01
GATE_MAX_REL_THEORY_ERROR = 1e-6
GATE_INNER_DIAMETER_PX = (128.0, 132.0)
GATE_OUTER_DIAMETER_PX = (398.0, 402.0)

_ATLC_LINE_RE = re.compile(
    r"^(\S+) 2 Er=\s*([\d.]+) Zo=\s*([\d.]+) Ohms C=\s*([\d.]+) pF/m "
    r"L=\s*([\d.]+) nH/m v=\s*([\d.eE+-]+) m/s v_f=\s*([\d.]+) VERSION=\s*(\S+)$"
)
_THEORY_RE = re.compile(r"Zo is theoretically ([\d.]+) Ohms")
_VERSION_RE = re.compile(r"atlc (\d+\.\d+\.\d+)")
_ATLC_NAMES = ("atlc",)
_GENERATOR_NAMES = ("create_bmp_for_circ_in_circ",)

#: Bitmap colours (R, G, B): red is the live conductor, green the grounded
#: conductor, white the vacuum dielectric (Er = 1.0).
_RED = (255, 0, 0)
_GREEN = (0, 255, 0)
_WHITE = (255, 255, 255)


def exact_zo_ohm() -> float:
    """Exact Zo = (eta0 / 2*pi) * ln(D/d) of the smoke-case coaxial line."""

    return ETA0_OHM / (2.0 * math.pi) * math.log(D_OUTER / D_INNER)


def exact_c_pf_per_m() -> float:
    """Exact C = 2*pi*eps0 / ln(D/d) of the smoke-case coaxial line."""

    return 2.0 * math.pi * EPS0_F_PER_M / math.log(D_OUTER / D_INNER) * 1e12


def exact_l_nh_per_m() -> float:
    """Exact L = (mu0 / 2*pi) * ln(D/d) of the smoke-case coaxial line."""

    return MU0 / (2.0 * math.pi) * math.log(D_OUTER / D_INNER) * 1e9


class AtlcInput(BaseModel):
    """Explicit inputs for the fixed coaxial-line smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    atlc_version: str = Field(default=ATLC_VERSION, pattern=r"^4\.6\.1$")
    tarball_sha256: str = Field(
        default=ATLC_TARBALL_SHA256, min_length=64, max_length=64
    )
    input_file: str = Field(default=BITMAP_FILE)
    outer_diameter: float = Field(default=D_OUTER, gt=0)
    inner_diameter: float = Field(default=D_INNER, gt=0)
    offset: float = Field(default=OFFSET, ge=0)
    er: float = Field(default=ER, gt=0)
    bitmapsize: int = Field(default=BITMAPSIZE, ge=1, le=15)
    exact_zo_ohm: float = Field(default=exact_zo_ohm(), gt=0)
    exact_c_pf_per_m: float = Field(default=exact_c_pf_per_m(), gt=0)
    exact_l_nh_per_m: float = Field(default=exact_l_nh_per_m(), gt=0)
    generator_command: str = Field(
        default="create_bmp_for_circ_in_circ -v 12 3.9 0 1.0 coaxial_1.bmp"
    )
    atlc_command: str = Field(default="atlc -s -S coaxial_1.bmp")


@dataclass(frozen=True, slots=True)
class AtlcOutput:
    """Strict reading of the one-line ``atlc`` result."""

    bitmap_file: str
    er: float
    zo_ohm: float
    c_pf_per_m: float
    l_nh_per_m: float
    v_m_per_s: float
    v_f: float
    version: str


@dataclass(frozen=True, slots=True)
class CoaxBitmapGeometry:
    """Independent stdlib readback of the generated coaxial bitmap."""

    width_px: int
    height_px: int
    bits_per_pixel: int
    distinct_colours: int
    red_live_px: int
    green_ground_px: int
    white_vacuum_px: int
    inner_diameter_px: float
    outer_diameter_px: float
    sha256: str
    file_size_bytes: int
    data_offset: int
    header_size: int
    planes: int


@dataclass(frozen=True, slots=True)
class AtlcCheckPoint:
    """Parsed atlc values against their exact counterparts."""

    zo_ohm: float
    exact_zo_ohm: float
    rel_zo_error: float
    sqrt_l_over_c_ohm: float
    rel_sqrt_lc_error: float
    v_m_per_s: float
    rel_v_error: float
    c_pf_per_m: float
    rel_c_error: float
    l_nh_per_m: float
    rel_l_error: float


class AtlcRunAssessment(BaseModel):
    """Strict reading of an ``atlc_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.atlc-coax-run\.v1$",
    )
    zo_ohm: float = Field(gt=0)
    exact_zo_ohm: float = Field(gt=0)
    rel_zo_error: float = Field(ge=0)
    rel_sqrt_lc_error: float = Field(ge=0)
    rel_v_error: float = Field(ge=0)
    rel_c_error: float = Field(ge=0)
    rel_l_error: float = Field(ge=0)
    rel_theory_error: float = Field(ge=0)
    inner_diameter_px: float = Field(gt=0)
    outer_diameter_px: float = Field(gt=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> AtlcInput:
    """The one predeclared smoke case, from the module-level truth."""

    return AtlcInput()


def parse_atlc_stdout(text: str) -> AtlcOutput:
    """Parse and strictly validate the one-line ``atlc`` result.

    The line carries exactly one result for a two-conductor line; a
    missing line, a second line, a non-finite number, Er != 1.0, or a
    version other than the pinned 4.6.1 is a hard parser failure.
    """

    lines = [item for item in text.strip().splitlines() if item.strip()]
    if len(lines) != 1:
        raise ValueError(f"atlc stdout must hold exactly one result line, got {len(lines)}")
    match = _ATLC_LINE_RE.match(lines[0])
    if match is None:
        raise ValueError(f"unparsable atlc output line: {lines[0]!r}")
    bitmap_file, er_s, zo_s, c_s, l_s, v_s, vf_s, version = match.groups()
    try:
        er = float(er_s)
        zo = float(zo_s)
        cap = float(c_s)
        ind = float(l_s)
        vel = float(v_s)
        vf = float(vf_s)
    except ValueError as exc:
        raise ValueError(f"atlc output line is not numeric: {exc}") from exc
    values = (er, zo, cap, ind, vel, vf)
    if not all(math.isfinite(item) for item in values):
        raise ValueError("atlc output line has a non-finite number")
    if er != ER:
        raise ValueError(f"atlc output Er is {er}, expected {ER}")
    if zo <= 0 or cap <= 0 or ind <= 0 or vel <= 0:
        raise ValueError("atlc output has a non-positive Zo, C, L, or v")
    if version != ATLC_VERSION:
        raise ValueError(f"atlc output version is {version}, expected {ATLC_VERSION}")
    if bitmap_file != BITMAP_FILE:
        raise ValueError(f"atlc output names {bitmap_file!r}, expected {BITMAP_FILE!r}")
    return AtlcOutput(
        bitmap_file=bitmap_file,
        er=er,
        zo_ohm=zo,
        c_pf_per_m=cap,
        l_nh_per_m=ind,
        v_m_per_s=vel,
        v_f=vf,
        version=version,
    )


def parse_generator_theoretical_zo(text: str) -> float:
    """Parse the ``Zo is theoretically ... Ohms`` line from generator stdout.

    ``create_bmp_for_circ_in_circ -v`` prints its own theoretical Zo for
    the case it drew; that number must agree with the first-principles
    exact value, so a wrong generator, case, or install is caught here.
    """

    match = _THEORY_RE.search(text)
    if match is None:
        raise ValueError("generator stdout has no theoretical Zo line")
    try:
        value = float(match.group(1))
    except ValueError as exc:
        raise ValueError(f"generator theoretical Zo is not numeric: {exc}") from exc
    if not math.isfinite(value) or value <= 0:
        raise ValueError("generator theoretical Zo is not positive finite")
    return value


def parse_coax_bitmap(path: Path) -> CoaxBitmapGeometry:
    """Independently re-read a 24-bit coaxial bitmap (stdlib only).

    The header (410 x 410, 24-bit), the colour census (exactly red /
    green / white), and the circle diameters derived from pixel areas
    (inner from the red live conductor, outer from red + white) are
    re-derived here, never trusted from the generator; a wrong size, a
    wrong bit depth, an unexpected colour, or a missing conductor is a
    hard parser failure, never a number.
    """

    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise ValueError(f"coaxial bitmap is missing: {path}") from exc
    if len(data) < 54 or data[:2] != b"BM":
        raise ValueError("coaxial bitmap is not a BMP file")
    size = struct.unpack_from("<I", data, 2)[0]
    offset = struct.unpack_from("<I", data, 10)[0]
    header_size = struct.unpack_from("<I", data, 14)[0]
    width = struct.unpack_from("<i", data, 18)[0]
    height = struct.unpack_from("<i", data, 22)[0]
    planes = struct.unpack_from("<H", data, 26)[0]
    bpp = struct.unpack_from("<H", data, 28)[0]
    if size != len(data):
        raise ValueError(f"coaxial bitmap size field is {size}, file holds {len(data)}")
    if width <= 0 or height <= 0:
        raise ValueError(f"coaxial bitmap dimensions are {width}x{height}")
    if planes != 1 or bpp != 24:
        raise ValueError(f"coaxial bitmap must be 24-bit, got planes={planes} bpp={bpp}")
    row_bytes = ((width * 3 + 3) // 4) * 4
    if offset + row_bytes * height > len(data):
        raise ValueError("coaxial bitmap pixel data is truncated")
    counts: collections.Counter[tuple[int, int, int]] = collections.Counter()
    for y in range(height):
        base = offset + y * row_bytes
        for x in range(width):
            blue, green, red = data[base + 3 * x: base + 3 * x + 3]
            counts[(red, green, blue)] += 1
    if set(counts) != {_RED, _GREEN, _WHITE}:
        raise ValueError(f"coaxial bitmap colours are {sorted(counts)}, expected red/green/white")
    red = counts[_RED]
    green = counts[_GREEN]
    white = counts[_WHITE]
    if red == 0 or green == 0 or white == 0:
        raise ValueError("coaxial bitmap is missing a conductor or the dielectric")
    return CoaxBitmapGeometry(
        width_px=width,
        height_px=height,
        bits_per_pixel=bpp,
        distinct_colours=len(counts),
        red_live_px=red,
        green_ground_px=green,
        white_vacuum_px=white,
        inner_diameter_px=2.0 * math.sqrt(red / math.pi),
        outer_diameter_px=2.0 * math.sqrt((red + white) / math.pi),
        sha256=hashlib.sha256(data).hexdigest(),
        file_size_bytes=len(data),
        data_offset=offset,
        header_size=header_size,
        planes=planes,
    )


def check_point(output: AtlcOutput, theory_zo_ohm: float) -> AtlcCheckPoint:
    """Parsed atlc values against the exact coaxial values."""

    exact_zo = exact_zo_ohm()
    sqrt_lc = math.sqrt(output.l_nh_per_m * 1e-9 / (output.c_pf_per_m * 1e-12))
    return AtlcCheckPoint(
        zo_ohm=output.zo_ohm,
        exact_zo_ohm=exact_zo,
        rel_zo_error=abs(output.zo_ohm - exact_zo) / exact_zo,
        sqrt_l_over_c_ohm=sqrt_lc,
        rel_sqrt_lc_error=abs(sqrt_lc - output.zo_ohm) / output.zo_ohm,
        v_m_per_s=output.v_m_per_s,
        rel_v_error=abs(output.v_m_per_s - C_LIGHT_M_PER_S) / C_LIGHT_M_PER_S,
        c_pf_per_m=output.c_pf_per_m,
        rel_c_error=abs(output.c_pf_per_m - exact_c_pf_per_m()) / exact_c_pf_per_m(),
        l_nh_per_m=output.l_nh_per_m,
        rel_l_error=abs(output.l_nh_per_m - exact_l_nh_per_m()) / exact_l_nh_per_m(),
    )


def gate_results(
    point: AtlcCheckPoint, theory_zo_ohm: float, geometry: CoaxBitmapGeometry
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    return {
        "zo_within_1pct_of_exact": point.rel_zo_error <= GATE_MAX_REL_ZO_ERROR,
        "sqrt_lc_within_1pct_of_zo": (
            point.rel_sqrt_lc_error <= GATE_MAX_REL_CONSISTENCY_ERROR
        ),
        "v_within_1pct_of_c": point.rel_v_error <= GATE_MAX_REL_CONSISTENCY_ERROR,
        "c_within_1pct_of_analytic": point.rel_c_error <= GATE_MAX_REL_CONSISTENCY_ERROR,
        "l_within_1pct_of_analytic": point.rel_l_error <= GATE_MAX_REL_CONSISTENCY_ERROR,
        "generator_theory_within_1e-6_of_exact": (
            abs(theory_zo_ohm - exact_zo_ohm()) / exact_zo_ohm()
            <= GATE_MAX_REL_THEORY_ERROR
        ),
        "inner_diameter_px_in_gate": (
            GATE_INNER_DIAMETER_PX[0]
            <= geometry.inner_diameter_px
            <= GATE_INNER_DIAMETER_PX[1]
        ),
        "outer_diameter_px_in_gate": (
            GATE_OUTER_DIAMETER_PX[0]
            <= geometry.outer_diameter_px
            <= GATE_OUTER_DIAMETER_PX[1]
        ),
        "bitmap_is_410x410_24bit_3colour": (
            geometry.width_px == 410
            and geometry.height_px == 410
            and geometry.bits_per_pixel == 24
            and geometry.distinct_colours == 3
        ),
    }


def assess_atlc_run(run: dict[str, Any]) -> AtlcRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded numbers, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag.
    """

    try:
        results = run["results"]
        truth = run["truth"]
        geometry = run["bitmap"]
        gates = gate_results(
            AtlcCheckPoint(
                zo_ohm=float(results["zo_ohm"]),
                exact_zo_ohm=float(truth["exact_zo_ohm"]),
                rel_zo_error=float(results["rel_zo_error"]),
                sqrt_l_over_c_ohm=float(results["sqrt_l_over_c_ohm"]),
                rel_sqrt_lc_error=float(results["rel_sqrt_lc_error"]),
                v_m_per_s=float(results["v_m_per_s"]),
                rel_v_error=float(results["rel_v_error"]),
                c_pf_per_m=float(results["c_pf_per_m"]),
                rel_c_error=float(results["rel_c_error"]),
                l_nh_per_m=float(results["l_nh_per_m"]),
                rel_l_error=float(results["rel_l_error"]),
            ),
            float(run["generator"]["theoretical_zo_ohm"]),
            CoaxBitmapGeometry(
                width_px=int(geometry["width_px"]),
                height_px=int(geometry["height_px"]),
                bits_per_pixel=int(geometry["bits_per_pixel"]),
                distinct_colours=int(geometry["distinct_colours"]),
                red_live_px=int(geometry["red_live_px"]),
                green_ground_px=int(geometry["green_ground_px"]),
                white_vacuum_px=int(geometry["white_vacuum_px"]),
                inner_diameter_px=float(geometry["inner_diameter_px"]),
                outer_diameter_px=float(geometry["outer_diameter_px"]),
                sha256=str(geometry["sha256"]),
                file_size_bytes=int(geometry["file_size_bytes"]),
                data_offset=int(geometry["data_offset"]),
                header_size=int(geometry["header_size"]),
                planes=int(geometry["planes"]),
            ),
        )
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and str(results["version"]) == ATLC_VERSION
            and all(gates.values())
        )
        return AtlcRunAssessment(
            record_schema=run["schema"],
            zo_ohm=float(results["zo_ohm"]),
            exact_zo_ohm=float(truth["exact_zo_ohm"]),
            rel_zo_error=float(results["rel_zo_error"]),
            rel_sqrt_lc_error=float(results["rel_sqrt_lc_error"]),
            rel_v_error=float(results["rel_v_error"]),
            rel_c_error=float(results["rel_c_error"]),
            rel_l_error=float(results["rel_l_error"]),
            rel_theory_error=float(results["rel_theory_error"]),
            inner_diameter_px=float(geometry["inner_diameter_px"]),
            outer_diameter_px=float(geometry["outer_diameter_px"]),
            return_code=int(results["return_code"]),
            solver_success=bool(results["solver_success"]),
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"ATLC run record is missing required fields: {exc}") from exc


def _atlc_from_candidate(candidate: Path) -> str | None:
    """Resolve a discovery candidate to an ``atlc`` binary, or None.

    A file named ``atlc`` is used as-is; a directory resolves to its
    ``bin/atlc`` (isolated install).
    """

    if candidate.is_dir():
        resolved = candidate / "bin" / "atlc"
        if resolved.is_file() and os.access(resolved, os.X_OK):
            return str(resolved)
        return None
    if not candidate.is_file():
        return None
    if candidate.name in _ATLC_NAMES:
        return str(candidate)
    return None


def discover_atlc(explicit: str | None = None) -> str | None:
    """Return the discovered ``atlc`` binary path, or None.

    Order: explicit path, ``TEXTLAYOUT_ATLC``, the ``atlc`` binary on
    PATH and in the repository ``.tools`` tree (via
    ``textlayout.simulation.runners``), then the isolated install at
    ``$HOME/.cache/textlayout-atlc/bin/atlc``. Discovery never
    installs, downloads, or executes any ATLC workload beyond the
    no-argument version probe.
    """

    for raw in (explicit, os.environ.get(ATLC_ENV_VAR)):
        if raw:
            found = _atlc_from_candidate(Path(raw).expanduser())
            if found is not None:
                return found
    cli = find_executable(_ATLC_NAMES, env_var=ATLC_ENV_VAR)
    if cli is not None:
        return cli
    cache_binary = Path.home() / ".cache" / ATLC_CACHE_DIRNAME / "bin" / "atlc"
    if cache_binary.is_file() and os.access(cache_binary, os.X_OK):
        return str(cache_binary)
    return None


def discover_generator(atlc_path: str | None = None) -> str | None:
    """Return the discovered ``create_bmp_for_circ_in_circ`` path, or None.

    The generator ships in the same ``bin/`` directory as ``atlc`` in
    the isolated install; otherwise it is looked up on PATH / ``.tools``.
    """

    if atlc_path is not None:
        sibling = Path(atlc_path).parent / "create_bmp_for_circ_in_circ"
        if sibling.is_file() and os.access(sibling, os.X_OK):
            return str(sibling)
    cli = find_executable(_GENERATOR_NAMES)
    if cli is not None:
        return cli
    return None


def atlc_version(explicit: str | None = None) -> str | None:
    """ATLC version string reported by the discovered binary, or None.

    Bare ``atlc`` prints ``atlc 4.6.1: options are:`` on stderr and
    exits 8 (usage); the version is parsed from that line, so no
    bitmap is needed for the probe.
    """

    executable = discover_atlc(explicit)
    if executable is None:
        return None
    try:
        completed = subprocess.run(
            [executable],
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


def atlc_available(explicit: str | None = None) -> bool:
    """True only when the pinned ATLC 4.6.1 binary is discoverable."""

    if discover_atlc(explicit) is None:
        return False
    return atlc_version(explicit) == ATLC_VERSION


@dataclass(frozen=True, slots=True)
class AtlcAdapter:
    """Fixed-probe ATLC adapter satisfying ``SolverAdapter``."""

    name: str = "atlc"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_atlc(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return atlc_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed coaxial-line smoke-case input; no solve is run here.

        ``spec``/``geometry``/``technology`` are accepted for protocol
        conformance only: the bounded scope is one fixed probe, so they do
        not alter the prepared inputs. The bitmap itself is produced by
        the upstream generator during execution, not here, so the
        prepared artifacts hold only the typed input record.
        ``output_dir`` must not exist yet; the preparation contract never
        reuses an existing directory.
        """

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="atlc",
                readiness_level=0,
                reason=f"ATLC probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="atlc",
                readiness_level=0,
                reason=f"ATLC probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / "atlc_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="atlc",
            readiness_level=2,
            reason="ATLC coaxial-line probe input prepared; no solve run.",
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
        """Run the pinned generator and atlc on the probe case and compare."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="atlc",
                readiness_level=prepared.readiness_level,
                reason="Prepared ATLC run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = AtlcInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="atlc",
                readiness_level=prepared.readiness_level,
                reason=f"ATLC probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="atlc",
                readiness_level=prepared.readiness_level,
                reason=(
                    "ATLC 4.6.1 is not installed; returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            atlc_path = self.discover(executable)
            if atlc_path is None:
                raise ValueError("ATLC 4.6.1 binary disappeared after availability check")
            generator_path = discover_generator(atlc_path)
            if generator_path is None:
                raise ValueError(
                    "create_bmp_for_circ_in_circ is not installed next to atlc"
                )
            bitmap_path = out / inputs.input_file
            gen_execution = run_subprocess(
                [
                    generator_path,
                    "-v",
                    str(inputs.outer_diameter),
                    str(inputs.inner_diameter),
                    str(inputs.offset),
                    str(inputs.er),
                    inputs.input_file,
                ],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="create_bmp",
            )
            if gen_execution.returncode != 0:
                raise ValueError(
                    "ATLC bitmap generator failed with return code "
                    f"{gen_execution.returncode}"
                )
            theory_zo = parse_generator_theoretical_zo(gen_execution.stdout)
            require_artifact(bitmap_path, "ATLC coaxial bitmap")
            geometry = parse_coax_bitmap(bitmap_path)
            execution = run_subprocess(
                [atlc_path, "-s", "-S", inputs.input_file],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="atlc",
            )
            if execution.returncode != 0:
                raise ValueError(
                    f"ATLC probe run failed with return code {execution.returncode}"
                )
            output = parse_atlc_stdout(execution.stdout)
            point = check_point(output, theory_zo)
            gates = gate_results(point, theory_zo, geometry)
            record: dict[str, Any] = {
                "schema": "textlayout.atlc-coax-run.v1",
                "engine": (
                    "atlc -s -S coaxial_1.bmp (coaxial line, D = 12, d = 3.9, "
                    "offset 0, Er = 1.0; bitmap from create_bmp_for_circ_in_circ "
                    "-v 12 3.9 0 1.0 coaxial_1.bmp)"
                ),
                "atlc_version": ATLC_VERSION,
                "tarball_sha256": ATLC_TARBALL_SHA256,
                "atlc": atlc_path,
                "atlc_sha256": _file_sha256(Path(atlc_path)),
                "generator_binary": str(generator_path),
                "generator_binary_sha256": _file_sha256(Path(generator_path)),
                "truth": {
                    "outer_diameter": D_OUTER,
                    "inner_diameter": D_INNER,
                    "offset": OFFSET,
                    "er": ER,
                    "exact_zo_ohm": exact_zo_ohm(),
                    "exact_c_pf_per_m": exact_c_pf_per_m(),
                    "exact_l_nh_per_m": exact_l_nh_per_m(),
                    "eta0_ohm": ETA0_OHM,
                    "c_light_m_per_s": C_LIGHT_M_PER_S,
                    "man_page_documented_atlc_zo_ohm": 67.3667,
                    "man_page_documented_exact_zo_ohm": 67.4358,
                },
                "solver_options": {
                    "generator_command": inputs.generator_command,
                    "atlc_command": inputs.atlc_command,
                    "source": (
                        "create_bmp_for_circ_in_circ(1) man page, example 1 "
                        "(Debian unstable manpages): D = 12, d = 3.9, offset 0, "
                        "Er = 1.0; atlc reports 67.3667 Ohms there, exact 67.4358 Ohms"
                    ),
                    "timeout_seconds": timeout_seconds,
                },
                "bitmap": {
                    "file_size_bytes": geometry.file_size_bytes,
                    "data_offset": geometry.data_offset,
                    "header_size": geometry.header_size,
                    "width_px": geometry.width_px,
                    "height_px": geometry.height_px,
                    "planes": geometry.planes,
                    "bits_per_pixel": geometry.bits_per_pixel,
                    "distinct_colours": geometry.distinct_colours,
                    "colours": {
                        "#FF0000": geometry.red_live_px,
                        "#00FF00": geometry.green_ground_px,
                        "#FFFFFF": geometry.white_vacuum_px,
                    },
                    "red_live_px": geometry.red_live_px,
                    "green_ground_px": geometry.green_ground_px,
                    "white_vacuum_px": geometry.white_vacuum_px,
                    "inner_diameter_px": geometry.inner_diameter_px,
                    "outer_diameter_px": geometry.outer_diameter_px,
                    "inner_diameter_units": geometry.inner_diameter_px * GRID_UNITS_PER_PX,
                    "outer_diameter_units": geometry.outer_diameter_px * GRID_UNITS_PER_PX,
                    "sha256": geometry.sha256,
                },
                "generator": {
                    "return_code": gen_execution.returncode,
                    "runtime_seconds": gen_execution.runtime_seconds,
                    "theoretical_zo_ohm": theory_zo,
                    "stdout": gen_execution.stdout,
                },
                "atlc_output_line": execution.stdout.strip(),
                "results": {
                    "er": output.er,
                    "zo_ohm": output.zo_ohm,
                    "c_pf_per_m": output.c_pf_per_m,
                    "l_nh_per_m": output.l_nh_per_m,
                    "v_m_per_s": output.v_m_per_s,
                    "v_f": output.v_f,
                    "version": output.version,
                    "sqrt_l_over_c_ohm": point.sqrt_l_over_c_ohm,
                    "rel_zo_error": point.rel_zo_error,
                    "rel_sqrt_lc_error": point.rel_sqrt_lc_error,
                    "rel_v_error": point.rel_v_error,
                    "rel_c_error": point.rel_c_error,
                    "rel_l_error": point.rel_l_error,
                    "rel_theory_error": (
                        abs(theory_zo - exact_zo_ohm()) / exact_zo_ohm()
                    ),
                    "return_code": execution.returncode,
                    "solver_success": execution.returncode == 0,
                    "runtime_seconds": execution.runtime_seconds,
                },
                "gates": {
                    "max_rel_zo_error": GATE_MAX_REL_ZO_ERROR,
                    "max_rel_consistency_error": GATE_MAX_REL_CONSISTENCY_ERROR,
                    "max_rel_theory_error": GATE_MAX_REL_THEORY_ERROR,
                    "inner_diameter_px": list(GATE_INNER_DIAMETER_PX),
                    "outer_diameter_px": list(GATE_OUTER_DIAMETER_PX),
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    inputs.input_file: geometry.sha256,
                    "atlc_smoke_input.json": _file_sha256(out / "atlc_smoke_input.json"),
                },
                "output_file_hashes": {
                    "atlc.stdout.txt": _file_sha256(execution.stdout_path),
                },
            }
            run_path = out / "atlc_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "ATLC run record")
            require_artifact(execution.stdout_path, "ATLC stdout")
            require_artifact(execution.stderr_path, "ATLC stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="atlc",
                readiness_level=prepared.readiness_level,
                reason=f"ATLC probe run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "zo_ohm": point.zo_ohm,
            "exact_zo_ohm": point.exact_zo_ohm,
            "rel_zo_error": point.rel_zo_error,
            "rel_sqrt_lc_error": point.rel_sqrt_lc_error,
            "rel_v_error": point.rel_v_error,
            "rel_c_error": point.rel_c_error,
            "rel_l_error": point.rel_l_error,
            "rel_theory_error": record["results"]["rel_theory_error"],
            "inner_diameter_px": geometry.inner_diameter_px,
            "outer_diameter_px": geometry.outer_diameter_px,
            "all_gates_pass": all_pass,
            "atlc_version": ATLC_VERSION,
            "tarball_sha256": ATLC_TARBALL_SHA256,
        }
        artifacts.update(
            {
                "run": str(out / "atlc_run.json"),
                "bitmap": str(out / inputs.input_file),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="atlc",
            readiness_level=4 if all_pass else 3,
            reason=(
                "ATLC 4.6.1 coaxial-line probe executed; Zo agrees with the "
                "exact coaxial value within the gates."
                if all_pass
                else "ATLC 4.6.1 coaxial-line probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                point.zo_ohm,
                point.exact_zo_ohm,
                GATE_MAX_REL_ZO_ERROR * 100.0,
                "coaxial-line Zo vs exact (eta0/2*pi)*ln(D/d)",
            ),
            warnings=(
                "Fixed coaxial-line probe only; not a directional-coupler, "
                "field-map, or full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"ATLC {ATLC_VERSION}",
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

    def parse(self, output: Path) -> AtlcRunAssessment:
        """Read an ``atlc_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "atlc_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"ATLC run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("ATLC run record is not a JSON object")
        return assess_atlc_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "atlc"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the ATLC 4.6.1 coaxial-line probe (D = 12,
        d = 3.9, offset 0, Er = 1.0) produces a characteristic impedance
        Zo that agrees with the exact first-principles coaxial value
        (eta0 / 2*pi) * ln(D/d) within the stated gates, with the
        generator's own theoretical Zo, the sqrt(L/C) identity, the
        propagation velocity, and the analytic C and L as independent
        consistency checks, on a bitmap whose geometry was independently
        re-read. No directional-coupler, field-map, or full-toolkit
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
            "schema": "textlayout.atlc-adapter-evidence.v1",
            "solver": "atlc",
            "required_atlc_version": ATLC_VERSION,
            "tarball_sha256": ATLC_TARBALL_SHA256,
            "source_pin": ATLC_TARBALL_SHA256,
            "quantity": "coaxial-line characteristic impedance Zo vs the "
            "exact first-principles value (eta0/2*pi)*ln(D/d)",
            "gates": {
                "max_rel_zo_error": GATE_MAX_REL_ZO_ERROR,
                "max_rel_consistency_error": GATE_MAX_REL_CONSISTENCY_ERROR,
                "max_rel_theory_error": GATE_MAX_REL_THEORY_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.atlc_adapter.AtlcAdapter.parse",
            "result": result.to_dict(),
        }


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


__all__ = [
    "ATLC_CACHE_DIRNAME",
    "ATLC_ENV_VAR",
    "ATLC_LICENSE",
    "ATLC_SOURCE",
    "ATLC_TARBALL_SHA256",
    "ATLC_VERSION",
    "BITMAPSIZE",
    "BITMAP_FILE",
    "C_LIGHT_M_PER_S",
    "D_INNER",
    "D_OUTER",
    "EPS0_F_PER_M",
    "ER",
    "ETA0_OHM",
    "GATE_INNER_DIAMETER_PX",
    "GATE_MAX_REL_CONSISTENCY_ERROR",
    "GATE_MAX_REL_THEORY_ERROR",
    "GATE_MAX_REL_ZO_ERROR",
    "GATE_OUTER_DIAMETER_PX",
    "MU0",
    "OFFSET",
    "AtlcAdapter",
    "AtlcCheckPoint",
    "AtlcInput",
    "AtlcOutput",
    "AtlcRunAssessment",
    "CoaxBitmapGeometry",
    "assess_atlc_run",
    "atlc_available",
    "atlc_version",
    "check_point",
    "default_input",
    "discover_atlc",
    "discover_generator",
    "exact_c_pf_per_m",
    "exact_l_nh_per_m",
    "exact_zo_ohm",
    "gate_results",
    "parse_atlc_stdout",
    "parse_coax_bitmap",
    "parse_generator_theoretical_zo",
]
