"""Typed zarr adapter: chunked, compressed Zarr round-trip probe.

zarr (``github.com/zarr-developers/zarr-python``) is the
MIT-licensed Python implementation of chunked, compressed,
N-dimensional arrays. In Text-to-Layout it is the
chunked-storage counterpart of the HDF5 probe (#098 h5py):
simulation results -- S-parameter sweeps, field snapshots,
ringdown series -- leave the pipeline as chunked arrays, and
this adapter drives zarr itself. The bounded scope is the one
deterministic surface that can be executed headless on this
machine and checked against predeclared truth with an
independent re-read: one Zarr v3 store holding the same
21-point resonator notch as #098 -- frequencies 5.9-6.1 GHz
in 0.01 GHz steps, S21 in dB from the analytic Lorentzian
notch with f0 = 6.0 GHz, Q = 10000, depth -20 dB -- stored
as two chunked arrays under ``/resonator`` plus a 64x64
deterministic standing-wave field snapshot under ``/field``,
all written with zstd level-3 compression, re-opened with a
fresh handle, and compared against the same analytic formulas
recomputed from first principles.

Five zarr behaviours are recorded, not hidden. First, the
comparison is against the analytic formulas, not against
zarr's own output: the stored dB values are converted back
to linear magnitude and judged against the Lorentzian
evaluated from the re-read frequencies, and the re-read field
is judged element-for-element against the analytic
standing wave, so a wrong model, a wrong grid, or a
corrupted store all fail the gates. Second, zstd is
lossless: the re-read frequencies, dB values, and field
values must equal the written arrays bit-for-bit, and the
gates judge that equality. Third, the repeat run reproduces
the probe store byte-for-byte on the pinned build (verified:
two runs, identical store sha256): the Zarr v3 metadata
carries no timestamps, so the store hash is a stable run
identity. Fourth, chunking and compression are evidenced,
not asserted: the store's own ``zarr.json`` metadata files
are re-read with stdlib json and must declare the chunk
shapes (7,) and (16, 16) and the zstd level-3 codec, the
field array must hold exactly 16 chunk files, and the
compressed field chunks (22,078 bytes) must be smaller than
the raw 32,768 bytes. Fifth, zarr is an optional dependency
of the repository (``zarr>=3.0`` in the ``viz`` extra, pinned
3.4.2 in ``uv.lock``), so the live test runs in CI as well as
locally; the adapter still lazy-imports zarr and returns
``SKIPPED_SOLVER_ABSENT`` when the pinned 3.4.2 is not the
installation discovery selects. No other zarr surface
(sharding, v2 stores, other codecs, distributed or cloud
stores, consolidated metadata, or any full-toolkit claim)
is covered.

HDF5 vs Zarr, stated honestly: HDF5 (#098) is the single-file,
self-describing archive -- one ``.h5`` file to copy, archive,
or attach to a report -- while Zarr is the directory store
whose per-chunk files suit parallel, partial, and cloud
reads (read one chunk without opening the whole array).
This probe covers the Zarr side only; it does not claim Zarr
replaces HDF5, and the two adapters share the same notch so
their round-trip numbers are directly comparable.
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
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from textlayout.evidence.contract import EvidenceStatus, QuantityEvidence
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact

ZARR_SOURCE = "https://github.com/zarr-developers/zarr-python"
#: Pinned zarr: 3.4.2, the latest release at review time
#: (GitHub release ``v3.4.2``, published 2026-10-27; the tag
#: points directly at this commit). zarr is an optional
#: dependency (``zarr>=3.0`` in the ``viz`` extra) pinned
#: 3.4.2 in ``uv.lock``, so the live test runs in CI.
ZARR_VERSION = "3.4.2"
#: GitHub tag ``v3.4.2`` (tagged 2026-10-27) points directly at
#: this commit.
ZARR_PIN = "a2f2415c86f7d35212ae8c0d5dc5e4a22a6c6191"
#: PyPI wheel ``zarr-3.4.2-py3-none-any.whl`` (410,801 bytes),
#: the pinned install artifact on this machine (CPython 3.12,
#: x86_64). zarr publishes one pure-Python wheel per version,
#: so the wheel -- not the sdist -- is the pinned artifact.
ZARR_WHEEL = "zarr-3.4.2-py3-none-any.whl"
ZARR_WHEEL_SHA256 = "a21530a931ac3123b4a4aa17146d11eb9ace227733650d5efbebbbfe38053428"
#: PyPI sdist ``zarr-3.4.2.tar.gz`` (943,610 bytes), recorded
#: for completeness.
ZARR_SDIST_SHA256 = "645d64f292f457120fc0ca18dbe38f665b4c21aaea38a2a88b5eead8f06f3d28"
#: Codeload tarball of the pinned tag (2,419,872 bytes),
#: recorded for completeness; the install uses the PyPI wheel,
#: not this tarball.
ZARR_TARBALL_SHA256 = "1bd4aeab24aed1773066c782328eb3fd66e3468e00f323d950610e9f81eeae11"
ZARR_LICENSE = "MIT"
#: numcodecs resolved by pip for ``zarr==3.4.2``: 0.17.1, the
#: latest release at install time. Recorded, not gated: the
#: codec library version is informational; the probe numbers
#: are judged against the analytic truth, not the codec.
NUMCODECS_VERSION = "0.17.1"
#: NumPy resolved by pip for ``zarr==3.4.2``: 2.5.5, the
#: latest release at install time. Recorded, not gated.
NUMPY_VERSION = "2.5.5"
ZARR_ENV_VAR = "TEXTLAYOUT_ZARR"
ZARR_CACHE_DIRNAME = "textlayout-zarr"

#: Fixed smoke case: a 21-point Lorentzian notch centred on
#: 6.0 GHz, the 05 quarter-wave resonator design frequency --
#: the same notch as #098 h5py, so the two round-trips are
#: directly comparable -- plus a 64x64 deterministic
#: standing-wave field snapshot, the array that evidences
#: chunking and compression (the 21-point arrays are too
#: small for a meaningful compression ratio).
COMPONENT_NAME = "ZarrProbe"
STORE_DIR = "zarr_probe.zarr"
RUN_FILE = "zarr_run.json"
INPUT_FILE = "zarr_smoke_input.json"
MANIFEST_FILE = "zarr_store_manifest.json"
PROBE_SCHEMA = "textlayout.zarr-probe.v1"
RUN_SCHEMA = "textlayout.zarr-run.v1"
MANIFEST_SCHEMA = "textlayout.zarr-store-manifest.v1"
F0_GHZ = 6.0
Q_VALUE = 10000.0
DEPTH_DB = -20.0
#: Notch half-width at half depth (GHz): f0 / (2Q).
GAMMA_GHZ: float = F0_GHZ / (2.0 * Q_VALUE)
#: Linear depth: |S21| at f0 is 10**(depth/20) = 0.1, so the
#: Lorentzian amplitude is 1 - 0.1 = 0.9.
NOTCH_AMPLITUDE: float = 1.0 - 10.0 ** (DEPTH_DB / 20.0)
N_POINTS = 21
FREQUENCIES_GHZ: tuple[float, ...] = tuple(5.9 + 0.01 * i for i in range(N_POINTS))
F0_INDEX = 10
#: Chunk shape of the two 21-point notch arrays: 3 chunks each.
NOTCH_CHUNKS: tuple[int, ...] = (7,)
#: Field snapshot: 64x64 cell-centre grid, standing wave
#: sin(2*pi*3*x) * cos(2*pi*2*y), chunked (16, 16) into
#: 4x4 = 16 chunks.
FIELD_N = 64
FIELD_CHUNKS: tuple[int, int] = (16, 16)
FIELD_KX = 3
FIELD_KY = 2
FIELD_RAW_BYTES = FIELD_N * FIELD_N * 8
#: zstd compression level applied to every array in the probe.
ZSTD_LEVEL = 3

#: Acceptance gates, set after the isolated 3.4.2 run on this
#: machine (see ``docs/integrations/zarr.md``). The stored dB
#: values are converted back to linear magnitude before the
#: comparison, so the 1e-12 gate judges the round-trip plus the
#: analytic model, not float printing. The 1e-9 gate on the
#: notch minimum sits far above float64 printing precision
#: while still rejecting a wrong f0, Q, or depth. The field
#: gate is 1e-12, not 0.0: zstd is lossless, so the round-trip
#: itself is exact, but the gate judges the re-read values
#: against the analytic formula recomputed on the assessing
#: machine, and ``math.sin``/``math.cos`` are platform-libm
#: dependent at the 1-ULP level -- Windows CI measured a
#: 1.11e-16 difference against the Linux-recorded snapshot.
#: 1e-12 is ~1e4 ULPs at O(1) field values, still far below
#: any genuine tamper (which differs by O(0.1-1)). The Linux
#: canonical run measured 0.0.
GATE_MAX_REL_S21_ERROR = 1e-12
GATE_MAX_ABS_MIN_DB_ERROR = 1e-9
GATE_MAX_ABS_FIELD_DIFF = 1e-12


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def notch_linear_mag(freq_ghz: float) -> float:
    """Lorentzian notch magnitude at ``freq_ghz`` (first principles)."""

    detuning = freq_ghz - F0_GHZ
    return 1.0 - NOTCH_AMPLITUDE * (GAMMA_GHZ**2) / (detuning**2 + GAMMA_GHZ**2)


def notch_db(freq_ghz: float) -> float:
    """Lorentzian notch S21 in dB at ``freq_ghz``."""

    return 20.0 * math.log10(notch_linear_mag(freq_ghz))


def analytic_s21_db() -> tuple[float, ...]:
    """The predeclared S21 (dB) at every smoke-case frequency."""

    return tuple(notch_db(f) for f in FREQUENCIES_GHZ)


def field_value(row: int, col: int) -> float:
    """Analytic standing-wave field at cell ``(row, col)`` (first principles)."""

    x = (row + 0.5) / FIELD_N
    y = (col + 0.5) / FIELD_N
    return math.sin(2.0 * math.pi * FIELD_KX * x) * math.cos(2.0 * math.pi * FIELD_KY * y)


def analytic_field() -> tuple[tuple[float, ...], ...]:
    """The predeclared 64x64 field snapshot, row-major."""

    return tuple(tuple(field_value(r, c) for c in range(FIELD_N)) for r in range(FIELD_N))


class ZarrInput(BaseModel):
    """Explicit inputs for the fixed Zarr round-trip smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    zarr_version: str = Field(default=ZARR_VERSION, pattern=r"^3\.4\.2$")
    wheel_sha256: str = Field(default=ZARR_WHEEL_SHA256, min_length=64, max_length=64)
    git_pin: str = Field(default=ZARR_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    store_dir: str = Field(default=STORE_DIR)

    @field_validator("store_dir")
    @classmethod
    def _store_dir_is_single_component(cls, value: str) -> str:
        """The store must be one relative path component.

        The writer opens the store with ``mode="w"``, which erases
        whatever is at the destination, so an absolute path or a
        ``..`` traversal in a tampered input JSON must never reach
        the join: only a single child name under the prepared
        output directory is accepted.
        """

        candidate = Path(value)
        if (
            candidate.is_absolute()
            or value in ("", ".", "..")
            or candidate.name != value
            or "/" in value
            or "\\" in value
        ):
            raise ValueError(
                f"zarr store_dir must be a single relative path component: {value!r}"
            )
        return value

    f0_ghz: float = Field(default=F0_GHZ, gt=0)
    q_value: float = Field(default=Q_VALUE, gt=0)
    depth_db: float = Field(default=DEPTH_DB, lt=0)
    frequencies_ghz: tuple[float, ...] = Field(default=FREQUENCIES_GHZ)
    field_n: int = Field(default=FIELD_N, gt=0)
    field_kx: int = Field(default=FIELD_KX, gt=0)
    field_ky: int = Field(default=FIELD_KY, gt=0)
    zstd_level: int = Field(default=ZSTD_LEVEL, ge=0)
    command: str = Field(
        default=(
            "ZarrProbe: 21-point Lorentzian notch (5.9-6.1 GHz, "
            "f0 6.0 GHz, Q 10000, depth -20 dB) as chunked (7,) "
            "arrays plus a 64x64 standing-wave field snapshot "
            "chunked (16, 16), all zstd level 3, in one Zarr v3 "
            "store; fresh-handle re-read; analytic re-comparison"
        )
    )


class ZarrRunAssessment(BaseModel):
    """Strict reading of a ``zarr_run.json`` produced by this adapter."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.zarr-run\.v1$",
    )
    zarr_version: str = Field(pattern=r"^3\.4\.2$")
    numcodecs_version: str = Field(min_length=1)
    min_s21_db: float = Field(le=0)
    min_index: int = Field(ge=0)
    max_rel_s21_error: float = Field(ge=0)
    max_abs_field_diff: float = Field(ge=0)
    field_compression_ratio: float = Field(ge=0)
    frequencies_match_exact: bool
    structure_exact: bool
    field_exact: bool
    reread_matches_written: bool
    store_bytes: int = Field(gt=0)
    store_sha256: str = Field(min_length=64, max_length=64)
    data_sha256: str = Field(min_length=64, max_length=64)
    field_sha256: str = Field(min_length=64, max_length=64)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> ZarrInput:
    """The one predeclared smoke case, from the module-level truth."""

    return ZarrInput()


# --- Analytic comparison (stdlib only) --------------------------------------


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"zarr run {field} is not a number: {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"zarr run {field} is not finite: {value!r}")
    return number


def _count(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"zarr run {field} is not an integer: {value!r}")
    return int(value)


def _data_sha256(frequencies: list[float], s21_db: list[float]) -> str:
    """Hash of the concatenated notch dataset bytes (run-stable identity)."""

    payload = b"".join(struct.pack("<d", v) for v in frequencies + s21_db)
    return hashlib.sha256(payload).hexdigest()


def _field_sha256(field: list[list[float]]) -> str:
    """Hash of the concatenated field bytes, row-major (run-stable identity)."""

    payload = b"".join(struct.pack("<d", v) for row in field for v in row)
    return hashlib.sha256(payload).hexdigest()


def gate_results(
    *,
    zarr_version: str,
    structure_exact: bool,
    frequencies_match_exact: bool,
    max_rel_s21_error: float,
    min_s21_db: float,
    min_index: int,
    reread_matches_written: bool,
    field_exact: bool,
    field_chunk_count: int,
    field_chunk_shape_ok: bool,
    field_codec_ok: bool,
    field_compression_ratio: float,
    store_bytes: int,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    return {
        "zarr_version_is_3.4.2": zarr_version == ZARR_VERSION,
        "store_structure_exact": structure_exact,
        "frequencies_exact": frequencies_match_exact,
        "s21_db_within_1e-12": max_rel_s21_error <= GATE_MAX_REL_S21_ERROR,
        "s21_min_at_f0_minus_20_db": (
            min_index == F0_INDEX and abs(min_s21_db - DEPTH_DB) <= GATE_MAX_ABS_MIN_DB_ERROR
        ),
        "reread_matches_written": reread_matches_written,
        "field_snapshot_exact": field_exact,
        "field_chunks_16_zstd_level_3": (
            field_chunk_count == 16 and field_chunk_shape_ok and field_codec_ok
        ),
        "field_compressed_smaller": field_compression_ratio < 1.0,
        "store_bytes_positive": store_bytes > 0,
    }

def assess_zarr_run(run: dict[str, Any]) -> ZarrRunAssessment:
    """Validate a run record and judge it against the gates.

    The gates are recomputed here from the recorded frequencies,
    S21 values, and field values, never trusted from the
    record's own ``all_gates_pass`` flag, so a tampered record
    cannot pass by editing the flag. The recorded S21 values
    are converted back to linear magnitude and judged against
    the Lorentzian evaluated from the recorded frequencies;
    the recorded minimum must sit at the f0 index and read
    -20 dB; the recorded field must equal the analytic
    standing wave element-for-element; the recorded structure,
    frequency-exactness, field-exactness, and reread flags must
    all be true; the recorded field chunk count must be 16 and
    its compression ratio below 1.0 and consistent with the
    recorded chunk/raw byte counts.
    """

    try:
        schema = run["schema"]
        if schema != RUN_SCHEMA:
            raise ValueError(f"zarr run schema is not {RUN_SCHEMA}: {schema!r}")
        zarr_version = run["zarr_version"]
        if not isinstance(zarr_version, str):
            raise ValueError(f"zarr run zarr_version is not a string: {zarr_version!r}")
        numcodecs_version = run["numcodecs_version"]
        if not isinstance(numcodecs_version, str) or not numcodecs_version:
            raise ValueError(
                "zarr run numcodecs_version is not a non-empty string: "
                f"{numcodecs_version!r}"
            )
        frequencies_raw = run["frequencies_ghz"]
        s21_raw = run["s21_db"]
        if not isinstance(frequencies_raw, list) or len(frequencies_raw) != N_POINTS:
            raise ValueError(
                f"zarr run frequencies_ghz is not a {N_POINTS}-list: {frequencies_raw!r}"
            )
        if not isinstance(s21_raw, list) or len(s21_raw) != N_POINTS:
            raise ValueError(f"zarr run s21_db is not a {N_POINTS}-list: {s21_raw!r}")
        frequencies = tuple(_finite_number(v, "frequencies_ghz") for v in frequencies_raw)
        s21_db = tuple(_finite_number(v, "s21_db") for v in s21_raw)
        if frequencies != FREQUENCIES_GHZ:
            raise ValueError("zarr run frequencies_ghz are not the predeclared grid")
        expected = analytic_s21_db()
        max_rel = 0.0
        for stored, freq in zip(s21_db, frequencies):
            linear = 10.0 ** (stored / 20.0)
            exact = notch_linear_mag(freq)
            max_rel = max(max_rel, rel_err(linear, exact))
        min_value = min(s21_db)
        min_index = s21_db.index(min_value)
        if abs(min_value - expected[F0_INDEX]) > GATE_MAX_ABS_MIN_DB_ERROR:
            raise ValueError(
                f"zarr run minimum {min_value} is not the analytic {expected[F0_INDEX]}"
            )
        field_raw = run["field_snapshot"]
        if not isinstance(field_raw, list) or len(field_raw) != FIELD_N:
            raise ValueError(f"zarr run field_snapshot is not a {FIELD_N}-row list")
        field: list[list[float]] = []
        for row in field_raw:
            if not isinstance(row, list) or len(row) != FIELD_N:
                raise ValueError(f"zarr run field_snapshot row is not a {FIELD_N}-list")
            field.append([_finite_number(v, "field_snapshot") for v in row])
        expected_field = analytic_field()
        max_abs_field_diff = 0.0
        for row, expected_row in zip(field, expected_field):
            for stored, exact in zip(row, expected_row):
                max_abs_field_diff = max(max_abs_field_diff, abs(stored - exact))
        if max_abs_field_diff > GATE_MAX_ABS_FIELD_DIFF:
            raise ValueError(
                f"zarr run field_snapshot differs from the analytic field by "
                f"{max_abs_field_diff}"
            )
        for flag in (
            "structure_exact",
            "frequencies_match_exact",
            "reread_matches_written",
            "field_exact",
            "field_chunk_shape_ok",
            "field_codec_ok",
        ):
            if run[flag] is not True:
                raise ValueError(f"zarr run {flag} is not true: {run[flag]!r}")
        field_chunk_count = _count(run["field_chunk_count"], "field_chunk_count")
        if field_chunk_count != 16:
            raise ValueError(f"zarr run field_chunk_count is not 16: {field_chunk_count}")
        field_chunk_bytes = _count(run["field_chunk_bytes"], "field_chunk_bytes")
        field_raw_bytes = _count(run["field_raw_bytes"], "field_raw_bytes")
        if field_raw_bytes != FIELD_RAW_BYTES:
            raise ValueError(
                f"zarr run field_raw_bytes is not {FIELD_RAW_BYTES}: {field_raw_bytes}"
            )
        ratio = _finite_number(run["field_compression_ratio"], "field_compression_ratio")
        if abs(ratio - field_chunk_bytes / field_raw_bytes) > 1e-12:
            raise ValueError(
                "zarr run field_compression_ratio is inconsistent with the "
                "recorded chunk/raw bytes"
            )
        if ratio >= 1.0:
            raise ValueError(f"zarr run field_compression_ratio is not below 1: {ratio}")
        if _data_sha256(list(frequencies), list(s21_db)) != run["data_sha256"]:
            raise ValueError("zarr run data_sha256 does not match the recorded arrays")
        if _field_sha256(field) != run["field_sha256"]:
            raise ValueError("zarr run field_sha256 does not match the recorded field")
        store_bytes = _count(run["store_bytes"], "store_bytes")
        store_sha = run["store_sha256"]
        for label, digest in (
            ("store_sha256", store_sha),
            ("data_sha256", run["data_sha256"]),
            ("field_sha256", run["field_sha256"]),
        ):
            if (
                not isinstance(digest, str)
                or len(digest) != 64
                or any(c not in "0123456789abcdef" for c in digest)
            ):
                raise ValueError(f"zarr run {label} is not 64 hex: {digest!r}")
        results = run["results"]
        if not isinstance(results, dict):
            raise ValueError("zarr run results is not an object")
        if results.get("solver_success") is not True:
            raise ValueError("zarr run results solver_success is not true")
        if _count(results.get("return_code"), "return_code") != 0:
            raise ValueError("zarr run results return_code is not 0")
        gates = gate_results(
            zarr_version=zarr_version,
            structure_exact=True,
            frequencies_match_exact=True,
            max_rel_s21_error=max_rel,
            min_s21_db=min_value,
            min_index=min_index,
            reread_matches_written=True,
            field_exact=True,
            field_chunk_count=field_chunk_count,
            field_chunk_shape_ok=run["field_chunk_shape_ok"] is True,
            field_codec_ok=run["field_codec_ok"] is True,
            field_compression_ratio=ratio,
            store_bytes=store_bytes,
        )
        all_pass = all(gates.values())
        return ZarrRunAssessment(
            record_schema=schema,
            zarr_version=zarr_version,
            numcodecs_version=numcodecs_version,
            min_s21_db=min_value,
            min_index=min_index,
            max_rel_s21_error=max_rel,
            max_abs_field_diff=max_abs_field_diff,
            field_compression_ratio=ratio,
            frequencies_match_exact=True,
            structure_exact=True,
            field_exact=True,
            reread_matches_written=True,
            store_bytes=store_bytes,
            store_sha256=store_sha,
            data_sha256=run["data_sha256"],
            field_sha256=run["field_sha256"],
            return_code=0,
            solver_success=True,
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"zarr run record is missing required fields: {exc}") from exc


# --- Discovery + lazy import -------------------------------------------------


def _discovered_parent(explicit: str | None = None) -> Path | None:
    """Parent directory of the discovered ``zarr`` package, or None."""

    location = discover_zarr(explicit)
    if location is None:
        return None
    return Path(location).parent


def _import_selected(module_name: str, explicit: str | None = None) -> Any | None:
    """Import ``module_name`` from the installation discovery selected.

    The discovered location (explicit path, ``TEXTLAYOUT_ZARR``,
    or the ambient package) is moved to the front of ``sys.path``
    first, so version checks and execution use the same
    installation discovery selected. When a *different* copy of
    the module is already loaded (its origin is not under the
    selected location), it -- and every cached submodule under
    it -- is evicted and re-imported from the selected one;
    selection means selection. When discovery is neutralised
    (``sys.modules`` holds ``None``), the import raises and None
    is returned.
    """

    parent = _discovered_parent(explicit)
    parent_str = str(parent) if parent is not None else None
    if parent_str is not None:
        while parent_str in sys.path:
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


def _import_zarr(explicit: str | None = None) -> Any | None:
    """Import ``zarr`` from the installation discovery selected."""

    return _import_selected("zarr", explicit)


def _metadata_version_for(name: str, parent: str | None) -> str | None:
    """Distribution version of ``name`` belonging to ``parent``.

    The metadata must belong to the installation discovery
    selected: a distribution whose dist-info directory is not
    under the selected parent is rejected, so a version from
    another installation can never stand in for the selected
    one. Used only as a cross-check on the module's own
    ``__version__`` (see :func:`zarr_version`).
    """

    try:
        dist = importlib.metadata.distribution(name)
    except importlib.metadata.PackageNotFoundError:
        return None
    if parent is not None:
        dist_path = getattr(dist, "_path", None)
        if dist_path is not None:
            dist_str = str(dist_path)
            if dist_str != parent and not dist_str.startswith(parent + os.sep):
                return None
    return dist.version


def zarr_version(explicit: str | None = None) -> str | None:
    """Installed ``zarr`` version from the discovered installation, or None.

    The version comes from the module's own ``__version__``
    attribute, read from the module discovery selected, and is
    cross-checked against distribution metadata belonging to
    the same installation when that metadata is available: a
    mismatch means the import and the metadata disagree about
    which installation is in use, and None is returned.
    """

    module = _import_zarr(explicit)
    if module is None:
        return None
    version = getattr(module, "__version__", None)
    if not isinstance(version, str):
        return None
    parent = _discovered_parent(explicit)
    parent_str = str(parent) if parent is not None else None
    metadata = _metadata_version_for("zarr", parent_str)
    if metadata is not None and metadata != version:
        return None
    return version


def numcodecs_version(explicit: str | None = None) -> str | None:
    """numcodecs version from the discovered installation, or None.

    Informational only: the codec library version is recorded
    in the run record but never gated -- the probe numbers are
    judged against the analytic truth, not the codec. The
    version comes from distribution metadata belonging to the
    discovered installation when available, else from the
    imported ``numcodecs`` module's own ``__version__``.
    """

    parent = _discovered_parent(explicit)
    parent_str = str(parent) if parent is not None else None
    metadata = _metadata_version_for("numcodecs", parent_str)
    if metadata is not None:
        return metadata
    try:
        module = importlib.import_module("numcodecs")
    except ImportError:
        return None
    version = getattr(module, "__version__", None)
    return version if isinstance(version, str) and version else None


def discover_zarr(explicit: str | None = None) -> str | None:
    """Return the installed ``zarr`` package location, or None.

    Order: explicit path, ``TEXTLAYOUT_ZARR``, then the
    importable ``zarr`` package. Discovery never installs,
    downloads, or executes any zarr workload beyond the
    version import.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(ZARR_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "__init__.py":
            return str(candidate.parent)
        if candidate.is_dir():
            pkg = candidate / "zarr"
            if pkg.is_dir() and (pkg / "__init__.py").is_file():
                return str(pkg)
            if (candidate / "__init__.py").is_file():
                return str(candidate)
    try:
        spec = importlib.util.find_spec("zarr")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None:
        return None
    if spec.origin is not None:
        return str(Path(spec.origin).parent)
    locations = getattr(spec, "submodule_search_locations", None)
    if locations:
        return str(Path(next(iter(locations))))
    return None


def zarr_available(explicit: str | None = None) -> bool:
    """True only when the pinned zarr 3.4.2 is present."""

    if discover_zarr(explicit) is None:
        return False
    return zarr_version(explicit) == ZARR_VERSION


def _distribution_version(name: str) -> str | None:
    """Installed distribution version, or None (informational only)."""

    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _zstd_codec(zarr_module: Any, level: int) -> Any:
    """A ``ZstdCodec(level=...)`` from the discovered zarr installation."""

    codecs = getattr(zarr_module, "codecs", None)
    codec_cls = getattr(codecs, "ZstdCodec", None) if codecs is not None else None
    if codec_cls is None:
        codecs_module = importlib.import_module("zarr.codecs")
        codec_cls = getattr(codecs_module, "ZstdCodec")
    return codec_cls(level=level)


# --- Zarr probe write + independent re-read ----------------------------------


def _require_store(path: Path) -> Path:
    """Reject a missing or empty Zarr store before it reaches evidence mapping."""

    if not path.is_dir() or not (path / "zarr.json").is_file():
        raise ValueError(f"zarr probe store is missing or has no zarr.json: {path}")
    if not any(path.rglob("*")):
        raise ValueError(f"zarr probe store is empty: {path}")
    return path


def store_manifest(store_path: Path) -> dict[str, Any]:
    """Hash every file in a Zarr store, in sorted-path order.

    The store hash is the sha256 over each file's relative path
    plus its content hash, so it is a stable run identity: the
    pinned zarr writes no timestamps into the store (verified:
    two runs, identical store sha256).
    """

    entries: list[dict[str, Any]] = []
    for file_path in sorted(p for p in store_path.rglob("*") if p.is_file()):
        data = file_path.read_bytes()
        entries.append(
            {
                "path": file_path.relative_to(store_path).as_posix(),
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        )
    digest = hashlib.sha256()
    for entry in entries:
        digest.update(str(entry["path"]).encode("utf-8"))
        digest.update(b"\0")
        digest.update(bytes.fromhex(str(entry["sha256"])))
    return {
        "schema": MANIFEST_SCHEMA,
        "files": entries,
        "total_bytes": sum(int(e["bytes"]) for e in entries),
        "store_sha256": digest.hexdigest(),
    }


def _write_probe_store(zarr_module: Any, path: Path, inputs: ZarrInput) -> None:
    """Write the fixed notch + field-snapshot probe store with ``zarr``.

    The notch arrays are chunked (7,) and the field snapshot
    (16, 16); every array uses zstd level 3. The store is
    written with ``zarr.open_group(mode="w")`` into the fresh
    output directory the adapter prepared.
    """

    codec = _zstd_codec(zarr_module, inputs.zstd_level)
    s21_db = analytic_s21_db()
    field = analytic_field()
    root = zarr_module.open_group(store=str(path), mode="w")
    root.attrs["schema"] = PROBE_SCHEMA
    root.attrs["component_name"] = inputs.component_name
    root.attrs["zarr_version"] = ZARR_VERSION
    resonator = root.create_group("resonator")
    resonator.attrs["f0_ghz"] = inputs.f0_ghz
    resonator.attrs["q"] = inputs.q_value
    resonator.attrs["depth_db"] = inputs.depth_db
    resonator.attrs["n_points"] = N_POINTS
    freq_array = resonator.create_array(
        "frequencies_ghz",
        shape=(N_POINTS,),
        chunks=NOTCH_CHUNKS,
        dtype="float64",
        compressors=[codec],
    )
    freq_array[:] = list(inputs.frequencies_ghz)
    s21_array = resonator.create_array(
        "s21_db",
        shape=(N_POINTS,),
        chunks=NOTCH_CHUNKS,
        dtype="float64",
        compressors=[codec],
    )
    s21_array[:] = list(s21_db)
    field_group = root.create_group("field")
    field_group.attrs["kind"] = "field_snapshot"
    field_group.attrs["n"] = FIELD_N
    field_group.attrs["kx"] = FIELD_KX
    field_group.attrs["ky"] = FIELD_KY
    snapshot = field_group.create_array(
        "snapshot",
        shape=(FIELD_N, FIELD_N),
        chunks=FIELD_CHUNKS,
        dtype="float64",
        compressors=[codec],
    )
    snapshot[:] = [list(row) for row in field]


def _array_values(array: Any) -> Any:
    """Read an array whole, as plain Python lists (ndarray or list alike)."""

    raw = array[:]
    if hasattr(raw, "tolist"):
        raw = raw.tolist()
    return raw


def _array_metadata(store_path: Path, relpath: str) -> dict[str, Any]:
    """Read one array's ``zarr.json`` with stdlib json (independent of zarr)."""

    try:
        record = json.loads((store_path / relpath / "zarr.json").read_bytes())
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"zarr store {relpath}/zarr.json is missing or invalid: {exc}") from exc
    if not isinstance(record, dict):
        raise ValueError(f"zarr store {relpath}/zarr.json is not a JSON object")
    return record


def _nested_get(record: dict[str, Any], *keys: str) -> Any:
    """Nested dict lookup that returns None instead of raising on bad shapes."""

    current: Any = record
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _codec_is_zstd_level(metadata: dict[str, Any], level: int) -> bool:
    """True when the array metadata declares zstd at ``level``."""

    codecs = metadata.get("codecs")
    if not isinstance(codecs, list):
        return False
    for codec in codecs:
        if not isinstance(codec, dict):
            continue
        if codec.get("name") != "zstd":
            continue
        configuration = codec.get("configuration")
        if isinstance(configuration, dict) and configuration.get("level") == level:
            return True
    return False


def _chunk_files(store_path: Path, relpath: str) -> list[Path]:
    """Chunk files of one array, in sorted order."""

    chunk_dir = store_path / relpath / "c"
    if not chunk_dir.is_dir():
        return []
    return sorted(p for p in chunk_dir.rglob("*") if p.is_file())


def _reread_probe_store(zarr_module: Any, path: Path) -> dict[str, Any]:
    """Re-open the probe store with a fresh handle and read it back.

    Returns the root attributes, the group attributes, and the
    three arrays as plain Python lists, plus a structural
    verdict. The read uses a second, independent
    ``zarr.open_group(mode="r")`` open, not the handle that
    wrote the store, and the chunk shapes and codecs are
    additionally checked against the store's own ``zarr.json``
    metadata files read with stdlib json, not through zarr.
    """

    root = zarr_module.open_group(store=str(path), mode="r")
    root_attrs = {str(k): root.attrs[k] for k in root.attrs}
    if "resonator" not in root or "field" not in root:
        return {"structure_exact": False}
    resonator = root["resonator"]
    field_group = root["field"]
    resonator_attrs = {str(k): resonator.attrs[k] for k in resonator.attrs}
    field_attrs = {str(k): field_group.attrs[k] for k in field_group.attrs}
    if (
        "frequencies_ghz" not in resonator
        or "s21_db" not in resonator
        or "snapshot" not in field_group
    ):
        return {"structure_exact": False}
    freq_array = resonator["frequencies_ghz"]
    s21_array = resonator["s21_db"]
    snapshot_array = field_group["snapshot"]
    frequencies = [float(v) for v in _array_values(freq_array)]
    s21_db = [float(v) for v in _array_values(s21_array)]
    field = [[float(v) for v in row] for row in _array_values(snapshot_array)]
    freq_meta = _array_metadata(path, "resonator/frequencies_ghz")
    s21_meta = _array_metadata(path, "resonator/s21_db")
    snap_meta = _array_metadata(path, "field/snapshot")
    freq_chunks = _chunk_files(path, "resonator/frequencies_ghz")
    s21_chunks = _chunk_files(path, "resonator/s21_db")
    snap_chunks = _chunk_files(path, "field/snapshot")
    snap_chunk_bytes = sum(p.stat().st_size for p in snap_chunks)
    freq_chunk_ok = (
        freq_meta.get("shape") == [N_POINTS]
        and _nested_get(freq_meta, "chunk_grid", "configuration", "chunk_shape")
        == list(NOTCH_CHUNKS)
        and freq_meta.get("data_type") == "float64"
        and freq_meta.get("zarr_format") == 3
        and freq_meta.get("node_type") == "array"
        and _codec_is_zstd_level(freq_meta, ZSTD_LEVEL)
        and tuple(freq_array.shape) == (N_POINTS,)
        and tuple(freq_array.chunks) == NOTCH_CHUNKS
        and str(freq_array.dtype) == "float64"
        and len(freq_chunks) == 3
    )
    s21_chunk_ok = (
        s21_meta.get("shape") == [N_POINTS]
        and _nested_get(s21_meta, "chunk_grid", "configuration", "chunk_shape")
        == list(NOTCH_CHUNKS)
        and s21_meta.get("data_type") == "float64"
        and s21_meta.get("zarr_format") == 3
        and s21_meta.get("node_type") == "array"
        and _codec_is_zstd_level(s21_meta, ZSTD_LEVEL)
        and tuple(s21_array.shape) == (N_POINTS,)
        and tuple(s21_array.chunks) == NOTCH_CHUNKS
        and str(s21_array.dtype) == "float64"
        and len(s21_chunks) == 3
    )
    snap_chunk_ok = (
        snap_meta.get("shape") == [FIELD_N, FIELD_N]
        and _nested_get(snap_meta, "chunk_grid", "configuration", "chunk_shape")
        == list(FIELD_CHUNKS)
        and snap_meta.get("data_type") == "float64"
        and snap_meta.get("zarr_format") == 3
        and snap_meta.get("node_type") == "array"
        and _codec_is_zstd_level(snap_meta, ZSTD_LEVEL)
        and tuple(snapshot_array.shape) == (FIELD_N, FIELD_N)
        and tuple(snapshot_array.chunks) == FIELD_CHUNKS
        and str(snapshot_array.dtype) == "float64"
        and len(snap_chunks) == 16
    )
    structure_exact = (
        root_attrs.get("schema") == PROBE_SCHEMA
        and root_attrs.get("component_name") == COMPONENT_NAME
        and root_attrs.get("zarr_version") == ZARR_VERSION
        and resonator_attrs.get("f0_ghz") == F0_GHZ
        and resonator_attrs.get("q") == Q_VALUE
        and resonator_attrs.get("depth_db") == DEPTH_DB
        and resonator_attrs.get("n_points") == N_POINTS
        and field_attrs.get("kind") == "field_snapshot"
        and field_attrs.get("n") == FIELD_N
        and field_attrs.get("kx") == FIELD_KX
        and field_attrs.get("ky") == FIELD_KY
        and set(root.keys()) == {"resonator", "field"}
        and set(resonator.keys()) == {"frequencies_ghz", "s21_db"}
        and set(field_group.keys()) == {"snapshot"}
        and freq_chunk_ok
        and s21_chunk_ok
        and snap_chunk_ok
    )
    return {
        "structure_exact": bool(structure_exact),
        "root_attrs": root_attrs,
        "resonator_attrs": resonator_attrs,
        "field_attrs": field_attrs,
        "frequencies_ghz": frequencies,
        "s21_db": s21_db,
        "field_snapshot": field,
        "field_chunk_count": len(snap_chunks),
        "field_chunk_shape_ok": _nested_get(snap_meta, "chunk_grid", "configuration", "chunk_shape")
        == list(FIELD_CHUNKS),
        "field_codec_ok": _codec_is_zstd_level(snap_meta, ZSTD_LEVEL),
        "field_chunk_bytes": snap_chunk_bytes,
        "field_raw_bytes": FIELD_RAW_BYTES,
        "field_compression_ratio": snap_chunk_bytes / FIELD_RAW_BYTES,
        "freq_chunk_count": len(freq_chunks),
        "s21_chunk_count": len(s21_chunks),
    }


# --- Evidence validation -----------------------------------------------------


def _validated_quantity_evidence(result: SimulationResult) -> QuantityEvidence | None:
    """Validate an executed result from its own data; never trust the cached flag.

    Returns the shared-contract :class:`QuantityEvidence` for
    the headline re-read notch minimum when -- and only when --
    the result's own numbers pass *every* acceptance gate and
    the retained solver outputs exist, are non-empty, and
    re-validate by content: the retained run record is
    re-judged by :func:`assess_zarr_run` (which recomputes
    from the recorded frequencies, S21 values, and field
    values and never trusts the flag), the retained store
    manifest must match a fresh walk of the retained store
    directory, and the retained store is re-opened with a
    fresh handle and its re-read frequencies, S21 values,
    field, structure, and hashes must match the claimed
    numbers. A result whose artifacts were deleted, replaced
    with unrelated content, or whose quantities were tampered
    with, or whose ``all_gates_pass`` flag was forged returns
    None: the flag alone can never mint ``PHYSICS_VERIFIED``.
    The contract model's own validator is the last word: it
    re-enforces file existence, finite values, and error within
    tolerance structurally.
    """

    if result.solver != "zarr" or result.status != "executed":
        return None
    quantities = result.extracted_quantities
    if quantities.get("all_gates_pass") is not True:
        return None
    min_s21 = quantities.get("min_s21_db")
    if isinstance(min_s21, bool) or not isinstance(min_s21, (int, float)):
        return None
    min_number = float(min_s21)
    if not math.isfinite(min_number):
        return None
    if abs(min_number - DEPTH_DB) > GATE_MAX_ABS_MIN_DB_ERROR:
        return None
    max_rel = quantities.get("max_rel_s21_error")
    if isinstance(max_rel, bool) or not isinstance(max_rel, (int, float)):
        return None
    if float(max_rel) > GATE_MAX_REL_S21_ERROR:
        return None
    max_abs_field = quantities.get("max_abs_field_diff")
    if isinstance(max_abs_field, bool) or not isinstance(max_abs_field, (int, float)):
        return None
    if float(max_abs_field) > GATE_MAX_ABS_FIELD_DIFF:
        return None
    artifacts = result.artifacts
    output_files: list[str] = []
    for key in ("run", "manifest"):
        path = artifacts.get(key)
        if not isinstance(path, str) or not path:
            return None
        output_files.append(path)
    try:
        run_record = json.loads(Path(output_files[0]).read_bytes())
        if not isinstance(run_record, dict):
            return None
        if not assess_zarr_run(run_record).all_gates_pass:
            return None
        retained_manifest = json.loads(Path(output_files[1]).read_bytes())
        if not isinstance(retained_manifest, dict):
            return None
        probe_sha = quantities.get("store_sha256")
        probe_bytes = quantities.get("store_bytes")
        if not isinstance(probe_sha, str) or len(probe_sha) != 64:
            return None
        if not isinstance(probe_bytes, int) or isinstance(probe_bytes, bool):
            return None
        if retained_manifest.get("store_sha256") != probe_sha:
            return None
        if retained_manifest.get("total_bytes") != probe_bytes:
            return None
        store_dir = artifacts.get("probe")
        if not isinstance(store_dir, str) or not store_dir:
            return None
        store_path = Path(store_dir)
        if not store_path.is_dir():
            return None
        fresh_manifest = store_manifest(store_path)
        if fresh_manifest != retained_manifest:
            return None
        zarr_module = _import_zarr()
        if zarr_module is None:
            return None
        reread = _reread_probe_store(zarr_module, store_path)
        if reread.get("structure_exact") is not True:
            return None
        reread_frequencies = reread["frequencies_ghz"]
        reread_s21 = reread["s21_db"]
        reread_field = reread["field_snapshot"]
        if list(reread_frequencies) != list(FREQUENCIES_GHZ):
            return None
        expected = analytic_s21_db()
        # Tolerance, not bit-exactness: the re-read values are the
        # exact float64 bytes written on the recording platform,
        # but the analytic values are recomputed on the verifying
        # platform, whose math.log10/math.sin/math.cos can differ
        # by 1 ULP (1.11e-16 observed Windows vs Linux). The same
        # gates as assess_zarr_run judge them; a genuine tamper
        # differs by far more than either gate. (Codex P2, PR
        # #138: verify() previously compared bit-for-bit here
        # while assess tolerated 1e-12, so the same valid
        # artifacts were PHYSICS_VERIFIED by assess and
        # SIMULATION_INVALID by verify on a different platform.)
        for stored, exact in zip(reread_s21, expected):
            if abs(stored - exact) > GATE_MAX_ABS_MIN_DB_ERROR:
                return None
        expected_field = analytic_field()
        for row, expected_row in zip(reread_field, expected_field):
            for stored, exact in zip(row, expected_row):
                if abs(stored - exact) > GATE_MAX_ABS_FIELD_DIFF:
                    return None
        max_reread_rel = 0.0
        for stored, freq in zip(reread_s21, reread_frequencies):
            max_reread_rel = max(
                max_reread_rel,
                rel_err(10.0 ** (stored / 20.0), notch_linear_mag(freq)),
            )
        if max_reread_rel > GATE_MAX_REL_S21_ERROR:
            return None
        if min(reread_s21) != min_number:
            return None
        if _data_sha256(reread_frequencies, reread_s21) != quantities.get("data_sha256"):
            return None
        if _field_sha256(reread_field) != quantities.get("field_sha256"):
            return None
        return QuantityEvidence(
            quantity="zarr Zarr round-trip S21 notch minimum vs predeclared -20 dB",
            target_value=DEPTH_DB,
            target_unit="dB",
            extracted_value=min_number,
            extracted_unit="dB",
            error_percent=rel_err(min_number, DEPTH_DB) * 100.0,
            tolerance_percent=GATE_MAX_ABS_MIN_DB_ERROR / abs(DEPTH_DB) * 100.0,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"zarr {ZARR_VERSION}",
            parser="textlayout.solvers.zarr_adapter.ZarrAdapter.parse",
            output_files=output_files,
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class ZarrAdapter:
    """Fixed-probe zarr adapter satisfying ``SolverAdapter``."""

    name: str = "zarr"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_zarr(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return zarr_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed Zarr round-trip smoke-case input; no store is written here.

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
                solver="zarr",
                readiness_level=0,
                reason=f"zarr probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="zarr",
                readiness_level=0,
                reason=f"zarr probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / INPUT_FILE
        # Explicit LF bytes, not write_text: on Windows write_text
        # translates "\n" to "\r\n", which would change the file's
        # bytes (and any hash over them) across platforms.
        payload.write_bytes((inputs.model_dump_json(indent=2) + "\n").encode("utf-8"))
        return SimulationResult(
            status="prepared",
            solver="zarr",
            readiness_level=2,
            reason="zarr Zarr round-trip probe input prepared; no store written.",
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
        """Write the probe Zarr store and re-read it, then compare.

        ``executable`` is accepted for protocol conformance only: this
        adapter executes in-process (there is no separate solver
        binary; the langgraph module adapter follows the same
        convention). The installation executed is the one
        :func:`discover_zarr` selects (explicit path,
        ``TEXTLAYOUT_ZARR``, or the ambient package), resolved
        through :func:`_import_zarr`, so an isolated install
        pointed at by the environment is actually the one that runs.
        """

        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="zarr",
                readiness_level=prepared.readiness_level,
                reason="Prepared zarr run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = ZarrInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="zarr",
                readiness_level=prepared.readiness_level,
                reason=f"zarr probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="zarr",
                readiness_level=prepared.readiness_level,
                reason=("zarr 3.4.2 is not installed; returning SKIPPED_SOLVER_ABSENT."),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # Static imports would make mypy resolve the optional
        # ``zarr`` package, which is not installed in every CI
        # configuration; importlib keeps the discovery lazy and
        # the adapter type-checkable. The import resolves through
        # discovery, so the selected isolated installation is the
        # one that runs (see _import_zarr); it returns None
        # instead of raising when no installation is importable.
        zarr_module = _import_zarr()
        if zarr_module is None:
            return SimulationResult(
                status="skipped",
                solver="zarr",
                readiness_level=prepared.readiness_level,
                reason=(
                    "zarr is not importable (discovery selected no "
                    "installation); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            # Contain the store inside the prepared output directory
            # and refuse an existing destination before the writer
            # runs: mode="w" would erase whatever is already there.
            # The model validator already rejects absolute paths and
            # traversals, but execute() re-checks the resolved path
            # so a hand-built input JSON cannot bypass the model.
            out_resolved = out.resolve()
            store_path = (out / inputs.store_dir).resolve()
            if not store_path.is_relative_to(out_resolved):
                return SimulationResult(
                    status="failed",
                    solver="zarr",
                    readiness_level=prepared.readiness_level,
                    reason=(
                        "zarr store_dir escapes the prepared output "
                        f"directory: {inputs.store_dir!r}"
                    ),
                    output_dir=out,
                    artifacts=artifacts,
                    warnings=prepared.warnings,
                )
            if store_path.exists():
                return SimulationResult(
                    status="failed",
                    solver="zarr",
                    readiness_level=prepared.readiness_level,
                    reason=(
                        "zarr store destination already exists: "
                        f"{store_path}"
                    ),
                    output_dir=out,
                    artifacts=artifacts,
                    warnings=prepared.warnings,
                )
            _write_probe_store(zarr_module, store_path, inputs)
            _require_store(store_path)
            manifest = store_manifest(store_path)
            manifest_path = out / MANIFEST_FILE
            manifest_path.write_bytes(
                (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
            )
            require_artifact(manifest_path, "zarr store manifest")
            # Independent re-read with a fresh handle.
            reread = _reread_probe_store(zarr_module, store_path)
            if reread.get("structure_exact") is not True:
                raise ValueError("zarr probe store structure is not exact on re-read")
            reread_frequencies = [float(v) for v in reread["frequencies_ghz"]]
            reread_s21 = [float(v) for v in reread["s21_db"]]
            reread_field = [
                [float(v) for v in row] for row in reread["field_snapshot"]
            ]
            frequencies_match_exact = reread_frequencies == list(FREQUENCIES_GHZ)
            written_s21 = list(analytic_s21_db())
            written_field = [[float(v) for v in row] for row in analytic_field()]
            reread_matches_written = (
                reread_frequencies == list(inputs.frequencies_ghz)
                and reread_s21 == written_s21
                and reread_field == written_field
            )
            max_rel = 0.0
            for stored, freq in zip(reread_s21, reread_frequencies):
                max_rel = max(
                    max_rel,
                    rel_err(10.0 ** (stored / 20.0), notch_linear_mag(freq)),
                )
            min_s21 = min(reread_s21)
            min_index = reread_s21.index(min_s21)
            max_abs_field_diff = 0.0
            for row, expected_row in zip(reread_field, written_field):
                for stored, exact in zip(row, expected_row):
                    max_abs_field_diff = max(max_abs_field_diff, abs(stored - exact))
            data_sha = _data_sha256(reread_frequencies, reread_s21)
            field_sha = _field_sha256(reread_field)
            field_exact = max_abs_field_diff <= GATE_MAX_ABS_FIELD_DIFF
            gates = gate_results(
                zarr_version=zarr_version() or "",
                structure_exact=True,
                frequencies_match_exact=frequencies_match_exact,
                max_rel_s21_error=max_rel,
                min_s21_db=min_s21,
                min_index=min_index,
                reread_matches_written=reread_matches_written,
                field_exact=field_exact,
                field_chunk_count=int(reread["field_chunk_count"]),
                field_chunk_shape_ok=bool(reread["field_chunk_shape_ok"]),
                field_codec_ok=bool(reread["field_codec_ok"]),
                field_compression_ratio=float(reread["field_compression_ratio"]),
                store_bytes=int(manifest["total_bytes"]),
            )
            record: dict[str, Any] = {
                "schema": RUN_SCHEMA,
                "engine": (
                    "zarr 3.4.2 ZarrProbe: 21-point Lorentzian notch "
                    "(5.9-6.1 GHz, f0 6.0 GHz, Q 10000, depth -20 dB) "
                    "as chunked (7,) arrays plus a 64x64 standing-wave "
                    "field snapshot chunked (16, 16), all zstd level 3, "
                    "in one Zarr v3 store; fresh-handle re-read; "
                    "analytic re-comparison"
                ),
                "producer": "textlayout.solvers.zarr_adapter.ZarrAdapter.execute",
                "zarr_version": ZARR_VERSION,
                "numcodecs_version": numcodecs_version() or "",
                "numpy_version": _distribution_version("numpy"),
                "wheel_sha256": ZARR_WHEEL_SHA256,
                "git_pin": ZARR_PIN,
                "component_name": inputs.component_name,
                "store_dir": inputs.store_dir,
                "store_sha256": manifest["store_sha256"],
                "store_bytes": manifest["total_bytes"],
                "store": {
                    "bytes": manifest["total_bytes"],
                    "sha256": manifest["store_sha256"],
                    "files": manifest["files"],
                },
                "frequencies_ghz": reread_frequencies,
                "s21_db": reread_s21,
                "field_snapshot": reread_field,
                "structure_exact": True,
                "frequencies_match_exact": frequencies_match_exact,
                "reread_matches_written": reread_matches_written,
                "field_exact": field_exact,
                "field_chunk_count": reread["field_chunk_count"],
                "field_chunk_shape_ok": reread["field_chunk_shape_ok"],
                "field_codec_ok": reread["field_codec_ok"],
                "field_chunk_bytes": reread["field_chunk_bytes"],
                "field_raw_bytes": reread["field_raw_bytes"],
                "field_compression_ratio": reread["field_compression_ratio"],
                "freq_chunk_count": reread["freq_chunk_count"],
                "s21_chunk_count": reread["s21_chunk_count"],
                "min_s21_db": min_s21,
                "min_index": min_index,
                "max_rel_s21_error": max_rel,
                "max_abs_field_diff": max_abs_field_diff,
                "data_sha256": data_sha,
                "field_sha256": field_sha,
                "results": {
                    "min_s21_db": min_s21,
                    "min_index": min_index,
                    "max_rel_s21_error": max_rel,
                    "max_abs_field_diff": max_abs_field_diff,
                    "field_compression_ratio": reread["field_compression_ratio"],
                    "return_code": 0,
                    "solver_success": True,
                    "runtime_seconds": time.perf_counter() - started,
                },
                "gates": {
                    "max_rel_s21_error": GATE_MAX_REL_S21_ERROR,
                    "max_abs_min_db_error": GATE_MAX_ABS_MIN_DB_ERROR,
                    "max_abs_field_diff": GATE_MAX_ABS_FIELD_DIFF,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    INPUT_FILE: hashlib.sha256(Path(artifacts["input"]).read_bytes()).hexdigest(),
                },
                "output_file_hashes": {
                    inputs.store_dir: manifest["store_sha256"],
                    MANIFEST_FILE: hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
                },
            }
            run_path = out / RUN_FILE
            # Explicit LF bytes, as for the input file above.
            run_path.write_bytes((json.dumps(record, indent=2) + "\n").encode("utf-8"))
            require_artifact(run_path, "zarr run record")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="zarr",
                readiness_level=prepared.readiness_level,
                reason=f"zarr Zarr round-trip probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "min_s21_db": min_s21,
            "min_index": min_index,
            "max_rel_s21_error": max_rel,
            "max_abs_field_diff": max_abs_field_diff,
            "field_compression_ratio": reread["field_compression_ratio"],
            "field_chunk_count": reread["field_chunk_count"],
            "frequencies_match_exact": frequencies_match_exact,
            "structure_exact": True,
            "field_exact": field_exact,
            "reread_matches_written": reread_matches_written,
            "store_bytes": manifest["total_bytes"],
            "store_sha256": manifest["store_sha256"],
            "data_sha256": data_sha,
            "field_sha256": field_sha,
            "all_gates_pass": all_pass,
            "zarr_version": ZARR_VERSION,
            "numcodecs_version": numcodecs_version() or "",
            "wheel_sha256": ZARR_WHEEL_SHA256,
            "git_pin": ZARR_PIN,
        }
        artifacts.update(
            {
                "run": str(out / RUN_FILE),
                "manifest": str(out / MANIFEST_FILE),
                "probe": str(out / inputs.store_dir),
            }
        )
        return SimulationResult(
            status="executed",
            solver="zarr",
            readiness_level=4 if all_pass else 3,
            reason=(
                "zarr 3.4.2 Zarr round-trip probe executed; "
                "independently re-read frequencies, S21 values, "
                "field snapshot, structure, chunking, and codecs "
                "agree with the predeclared notch and field within "
                "the gates."
                if all_pass
                else "zarr 3.4.2 Zarr round-trip probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                min_s21,
                DEPTH_DB,
                GATE_MAX_ABS_MIN_DB_ERROR / abs(DEPTH_DB) * 100.0,
                "zarr Zarr round-trip S21 notch minimum vs predeclared -20 dB",
            ),
            warnings=(
                "Fixed Zarr round-trip probe only; sharding, v2 "
                "stores, other codecs, distributed or cloud stores, "
                "consolidated metadata, and any full-toolkit claim "
                "are out of scope -- see docs/integrations/zarr.md.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"zarr {ZARR_VERSION}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> ZarrRunAssessment:
        """Read a ``zarr_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"zarr run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("zarr run record is not a JSON object")
        return assess_zarr_run(record)

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result re-validates from its own data.

        The cached ``all_gates_pass`` flag is necessary but never
        sufficient: the numbers are recomputed against the analytic
        constants, and the retained run record, store manifest,
        and probe store must exist and be non-empty (see
        :func:`_validated_quantity_evidence`).
        """

        return _validated_quantity_evidence(result) is not None

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the zarr 3.4.2 Zarr round-trip
        probe (one 21-point Lorentzian notch plus one 64x64
        standing-wave field snapshot, chunked and zstd-compressed)
        writes the frequencies, S21 values, and field to a Zarr
        v3 store whose independently re-read values, structure,
        chunking, codecs, and attributes agree with the
        predeclared notch and field within the stated gates. No
        sharding, v2-store, other-codec, distributed/cloud-store,
        consolidated-metadata, or full-toolkit claim is implied.

        Promotion to ``PHYSICS_VERIFIED`` is routed through the
        shared evidence contract: the headline quantity is built as
        a :class:`QuantityEvidence` (whose validator enforces
        file existence, finite values, and error within tolerance)
        and the validated record is included as
        ``quantity_evidence``. An executed result that fails that
        validation is ``SIMULATION_INVALID``, however its cached
        ``all_gates_pass`` flag reads.
        """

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
            "schema": "textlayout.zarr-adapter-evidence.v1",
            "solver": "zarr",
            "required_zarr_version": ZARR_VERSION,
            "zarr_version": ZARR_VERSION,
            "numcodecs_version": NUMCODECS_VERSION,
            "wheel_sha256": ZARR_WHEEL_SHA256,
            "source_pin": ZARR_PIN,
            "quantity": "zarr Zarr round-trip S21 notch minimum vs the "
            "predeclared -20 dB, with per-read frequencies, S21 values, "
            "field snapshot, structure, chunking, codecs, and attributes "
            "independently re-read from the Zarr store with a fresh handle",
            "gates": {
                "max_rel_s21_error": GATE_MAX_REL_S21_ERROR,
                "max_abs_min_db_error": GATE_MAX_ABS_MIN_DB_ERROR,
                "max_abs_field_diff": GATE_MAX_ABS_FIELD_DIFF,
            },
            "quantity_evidence": quantity_evidence,
            "status": status,
        }


#: Re-exported for tests that build a probe store without the adapter.
__all__ = [
    "ZARR_VERSION",
    "ZARR_PIN",
    "ZARR_WHEEL_SHA256",
    "ZARR_SDIST_SHA256",
    "ZARR_TARBALL_SHA256",
    "NUMCODECS_VERSION",
    "NUMPY_VERSION",
    "COMPONENT_NAME",
    "STORE_DIR",
    "RUN_FILE",
    "INPUT_FILE",
    "MANIFEST_FILE",
    "F0_GHZ",
    "Q_VALUE",
    "DEPTH_DB",
    "FREQUENCIES_GHZ",
    "F0_INDEX",
    "N_POINTS",
    "NOTCH_CHUNKS",
    "FIELD_N",
    "FIELD_CHUNKS",
    "FIELD_KX",
    "FIELD_KY",
    "FIELD_RAW_BYTES",
    "ZSTD_LEVEL",
    "GATE_MAX_REL_S21_ERROR",
    "GATE_MAX_ABS_MIN_DB_ERROR",
    "GATE_MAX_ABS_FIELD_DIFF",
    "ZarrInput",
    "ZarrRunAssessment",
    "ZarrAdapter",
    "analytic_field",
    "analytic_s21_db",
    "assess_zarr_run",
    "default_input",
    "discover_zarr",
    "field_value",
    "gate_results",
    "numcodecs_version",
    "store_manifest",
    "zarr_available",
    "zarr_version",
    "notch_db",
    "notch_linear_mag",
    "rel_err",
]
