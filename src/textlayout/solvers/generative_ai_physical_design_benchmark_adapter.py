"""Typed adapter for the Generative AI for Physical Design Benchmark.

Upstream: ``wenboown/generative-ai-for-semiconductor-physical-design``
(the NeurIPS 2024 Adaptive Foundation Models workshop paper "Enhancing
Reasoning to Adapt Large Language Models for Domain-Specific
Applications", Bo Wen, IBM). The benchmark asks an LLM to write gdspy
Python that draws one of 25 GDS layouts, runs the code, and judges the
resulting GDS against the reference by eye (``plots/test_result.csv``
and ``plots/judge_result.csv`` are the published human judgements).

This adapter covers the **offline judge** only: it re-reads the
reference GDS and the already-committed LLM-result GDS files with
gdspy (lazy import) and scores them geometrically, reproducing the
upstream-published verdict counts. It never calls an LLM: the
generation side needs paid API keys (``OPENAI_API_KEY``,
``ANTHROPIC_API_KEY``, WatsonX) and is out of scope; the upstream
harness scripts that execute LLM-generated code (``yaml2gds.py``,
``basic_experiment.py``) are never executed.

Scoring rule (predeclared, deterministic, no human in the loop):

* ``runtime_error`` -- the candidate GDS is missing, or it is an
  upstream error GDS (layers 999/1000 carry the error text), or it
  holds no polygons.
* ``fully_correct`` -- the candidate bounding box matches the
  reference bounding box within 0.1% of the reference's largest
  dimension, and the total layer-0 area matches within 1%.
* ``scaling_error`` -- the candidate is a uniform rescale of the
  reference (width and height ratios agree within 1%, area ratio
  agrees with the square of the scale within 1%) at a scale outside
  [0.99, 1.01].
* ``shape_error`` -- anything else (aspect or outline mismatch).

Tolerances are absolute geometry tolerances, not fitted to the data:
the 0.1% bbox band is 20 um on a 20 mm shape (GDS database unit is
0.001 um, so genuine matches are exact to 0.001 um), and the 1% area
band covers the polygon approximation of curves (the reference Circle
is 12 polygons; its area is 1.36e-6 below pi*r^2, the reference Donut
8.98e-4 below pi*(R^2-r^2)).
"""

from __future__ import annotations

import hashlib
import importlib
import json
import math
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from textlayout.evidence import EvidenceError, EvidenceStatus, QuantityEvidence
from textlayout.integrations.inventory import tool_cache_roots
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison

BENCH_NAME = "generative-ai-physical-design-benchmark"
UPSTREAM_REPO = "wenboown/generative-ai-for-semiconductor-physical-design"
UPSTREAM_COMMIT = "01e3aa194ec190fddf838010cdce81313dc7b8fb"
UPSTREAM_COMMIT_DATE = "2024-10-05"
UPSTREAM_TARBALL_BYTES = 34137686
UPSTREAM_TARBALL_SHA256 = (
    "5bad185e2ec4f5ae385d7d7713bbddebffd19a52b8ef12c6ffb45027f8e51f84"
)
CACHE_DIRNAME = "textlayout-generative-ai-physical-design-benchmark"
BENCH_ENV_VAR = "TEXTLAYOUT_GENAI_PD_BENCH"
LAUNCHER_NAME = "genai-pd-bench-smoke"
GDSPY_VERSION = "1.6.13"
NUMPY_VERSION = "2.0.0"
PYYAML_VERSION = "6.0.1"
INPUT_FILE = "genai_pd_bench_input.json"
RUN_RECORD_FILE = "generative_ai_physical_design_benchmark_run.json"
RUN_RECORD_SCHEMA = "textlayout.genai-pd-bench-probe-run.v1"

#: Tasks scored by the smoke case (Claude-3.5-Sonnet, 5 runs each).
TASKS: tuple[str, ...] = ("Square", "Circle", "Triangle", "Donut", "Oval")
LLM = "claude-3-5-sonnet-20240620"
LLM_RESULTS_DIR = f"{LLM}_results"
RUNS: tuple[int, ...] = (1, 2, 3, 4, 5)

#: Geometry tolerances (see the module docstring for why these bands).
BBOX_REL_TOL = 0.001
AREA_REL_TOL = 0.01
SCALE_AGREE_REL_TOL = 0.01

#: Upstream-published verdict counts (plots/test_result.csv, 5 runs).
#: Each tuple is (fully_correct, scaling_error, shape_error, runtime_error).
EXPECTED_COUNTS: dict[str, tuple[int, int, int, int]] = {
    "Square": (4, 1, 0, 0),
    "Circle": (4, 0, 1, 0),
    "Donut": (4, 0, 0, 1),
    "Oval": (3, 0, 1, 1),
}
#: Upstream-published pooled judgements (plots/judge_result.csv).
EXPECTED_POOLED: dict[str, str] = {
    "Square": "fully_correct",
    "Circle": "fully_correct",
    "Triangle": "shape_error",
    "Donut": "fully_correct",
    "Oval": "fully_correct",
}
#: Upstream-published error totals (error_report.txt, all 5 runs).
EXPECTED_ERROR_TOTALS: dict[str, int] = {
    "gpt-4o": 18,
    "o1-preview": 12,
    "claude-3-5-sonnet-20240620": 21,
    "watsonx_meta-llama_llama-3-1-70b-instruct": 68,
    "watsonx_meta-llama_llama-3-405b-instruct": 36,
}
ERROR_LAYERS = (999, 1000)

#: Reference Square, from example_questions.yaml: "Generate a square
#: with width 10 mm, put lower right corner of the square at 0,0."
REF_SQUARE_BBOX_UM: tuple[float, float, float, float] = (-10000.0, 0.0, 0.0, 10000.0)
REF_SQUARE_AREA_UM2 = 10000.0 * 10000.0


def polygon_area_um2(points: Any) -> float:
    """Shoelace area of one polygon, summed with ``math.fsum``."""

    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    n = len(points)
    return abs(
        math.fsum(
            xs[i] * ys[(i + 1) % n] - xs[(i + 1) % n] * ys[i] for i in range(n)
        )
        / 2.0
    )


def hand_square_area_um2() -> float:
    """First principles: a 10 mm square is (10,000 um)^2."""

    return 10000.0 * 10000.0


def hand_circle_area_um2() -> float:
    """First principles: pi * r^2 for r = 10 mm."""

    return math.pi * 10000.0 * 10000.0


def hand_triangle_area_um2() -> float:
    """First principles: (sqrt(3)/4) * s^2 for an equilateral s = 10 mm."""

    return math.sqrt(3.0) / 4.0 * 10000.0 * 10000.0


def hand_donut_area_um2() -> float:
    """First principles: pi * (R^2 - r^2), R = 10 mm, r = 5 mm."""

    return math.pi * (10000.0 * 10000.0 - 5000.0 * 5000.0)


def hand_oval_area_um2() -> float:
    """First principles: pi * a * b, a = 10 mm, b = 6.5 mm."""

    return math.pi * 10000.0 * 6500.0


HAND_AREAS: dict[str, float] = {
    "Square": hand_square_area_um2(),
    "Circle": hand_circle_area_um2(),
    "Triangle": hand_triangle_area_um2(),
    "Donut": hand_donut_area_um2(),
    "Oval": hand_oval_area_um2(),
}


def rel_err(value: float, exact: float) -> float:
    """Relative error; exact is never zero for the quantities here."""

    return (value - exact) / exact


@dataclass(frozen=True, slots=True)
class GdsGeometry:
    """Independent gdspy re-read of one GDS file (geometry only)."""

    file: str
    sha256: str
    bytes: int
    cells: tuple[str, ...]
    top_cell: str
    bbox_um: tuple[float, float, float, float]
    area_um2: float
    polygon_count: int
    error_layers: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "sha256": self.sha256,
            "bytes": self.bytes,
            "cells": list(self.cells),
            "top_cell": self.top_cell,
            "bbox_um": list(self.bbox_um),
            "area_um2": self.area_um2,
            "polygon_count": self.polygon_count,
            "error_layers": self.error_layers,
        }


def read_gds_geometry(path: str | Path) -> GdsGeometry:
    """Re-read one GDS file with gdspy (lazy import, no upstream code).

    Raises ``ImportError`` when gdspy is not importable in this
    interpreter (the caller maps that to ``SKIPPED_SOLVER_ABSENT``)
    and ``ValueError`` when the file is missing, empty, or unreadable.
    """

    # gdspy ships no py.typed marker: importlib keeps the lazy import
    # invisible to strict mypy, mirroring gdspy_adapter.py.
    gdspy = importlib.import_module("gdspy")

    file = Path(path)
    if not file.is_file():
        raise ValueError(f"GDS file is missing: {file}")
    raw = file.read_bytes()
    if not raw:
        raise ValueError(f"GDS file is empty: {file}")
    lib = gdspy.GdsLibrary()
    lib.read_gds(str(file))
    tops = lib.top_level()
    if not tops:
        raise ValueError(f"GDS file has no top-level cell: {file}")
    area = 0.0
    count = 0
    error_layers = False
    xs: list[float] = []
    ys: list[float] = []
    for cell in tops:
        for (layer, _datatype), polygons in cell.get_polygons(by_spec=True).items():
            if int(layer) in ERROR_LAYERS:
                error_layers = True
            for points in polygons:
                count += 1
                area += polygon_area_um2(points)
                xs.extend(float(p[0]) for p in points)
                ys.extend(float(p[1]) for p in points)
    if count == 0 or not xs:
        raise ValueError(f"GDS file holds no polygons: {file}")
    return GdsGeometry(
        file=str(file),
        sha256=hashlib.sha256(raw).hexdigest(),
        bytes=len(raw),
        cells=tuple(sorted(lib.cells.keys())),
        top_cell=tops[0].name,
        bbox_um=(min(xs), min(ys), max(xs), max(ys)),
        area_um2=area,
        polygon_count=count,
        error_layers=error_layers,
    )


def score_candidate(ref: GdsGeometry, cand: GdsGeometry) -> str:
    """Score one candidate GDS against its reference (see docstring)."""

    if cand.error_layers or cand.polygon_count == 0:
        return "runtime_error"
    ref_w = ref.bbox_um[2] - ref.bbox_um[0]
    ref_h = ref.bbox_um[3] - ref.bbox_um[1]
    cand_w = cand.bbox_um[2] - cand.bbox_um[0]
    cand_h = cand.bbox_um[3] - cand.bbox_um[1]
    if ref_w <= 0 or ref_h <= 0 or cand_w <= 0 or cand_h <= 0:
        return "shape_error"
    bbox_tol = BBOX_REL_TOL * max(ref_w, ref_h)
    max_delta = max(
        abs(c - r) for c, r in zip(cand.bbox_um, ref.bbox_um, strict=True)
    )
    area_rel = abs(rel_err(cand.area_um2, ref.area_um2))
    if max_delta <= bbox_tol and area_rel <= AREA_REL_TOL:
        return "fully_correct"
    scale_w = cand_w / ref_w
    scale_h = cand_h / ref_h
    area_ratio = cand.area_um2 / ref.area_um2
    if (
        abs(scale_w - scale_h) / max(scale_w, scale_h) <= SCALE_AGREE_REL_TOL
        and abs(area_ratio - scale_w * scale_h) / (scale_w * scale_h)
        <= SCALE_AGREE_REL_TOL
        and (scale_w < 0.99 or scale_w > 1.01)
    ):
        return "scaling_error"
    return "shape_error"


def resolve_candidate(dataset: str | Path, task: str, run: int) -> Path | None:
    """Locate one committed candidate GDS.

    ``run == 0`` is the pooled set (``pool_all``); runs 1-5 are
    ``run_<n>``. Upstream's own pipeline prefers ``{Task}.gds`` and
    falls back to the LayoutViewer-fixed ``{Task}_fixed_LayoutViewer.gds``
    (see ``combine_results.py``); the same order is used here.
    """

    base = Path(dataset)
    if run == 0:
        folder = base / "pool_all" / "gds" / LLM_RESULTS_DIR
    else:
        folder = base / f"run_{run}" / "gds" / LLM_RESULTS_DIR
    for name in (f"{task}.gds", f"{task}_fixed_LayoutViewer.gds"):
        candidate = folder / name
        if candidate.is_file():
            return candidate
    return None


def count_errors(dataset: str | Path) -> dict[str, int]:
    """Reproduce upstream ``analysis_err.py``'s per-LLM .err counts.

    That script counts every ``*.err`` file under each run's
    ``gds/<llm>_results`` directory; the same count is used here so
    the totals compare against the committed ``error_report.txt``.
    """

    base = Path(dataset)
    totals: dict[str, int] = {}
    for run in RUNS:
        gds_dir = base / f"run_{run}" / "gds"
        if not gds_dir.is_dir():
            continue
        for llm_dir in sorted(gds_dir.iterdir()):
            if not llm_dir.is_dir() or not llm_dir.name.endswith("_results"):
                continue
            llm = llm_dir.name[: -len("_results")]
            totals[llm] = totals.get(llm, 0) + len(
                [p for p in llm_dir.iterdir() if p.name.endswith(".err")]
            )
    return totals


# --- Discovery -------------------------------------------------------------


def _locate_launcher(explicit: str | None = None) -> str | None:
    """Find the isolated-install probe launcher, or ``None``.

    Order mirrors the doctor probe: an explicit path (or the
    ``TEXTLAYOUT_GENAI_PD_BENCH`` env var), then ``PATH``, then the
    tool cache roots (``.tools`` / ``$HOME/.cache/textlayout-*``).
    """

    if explicit:
        candidate = Path(explicit).expanduser()
        if candidate.is_file():
            return str(candidate)
        resolved = shutil.which(explicit)
        if resolved:
            return resolved
        return None
    env = os.environ.get(BENCH_ENV_VAR)
    if env:
        candidate = Path(env).expanduser()
        if candidate.is_file():
            return str(candidate)
        resolved = shutil.which(env)
        if resolved:
            return resolved
        return None
    resolved = shutil.which(LAUNCHER_NAME)
    if resolved:
        return resolved
    for root in tool_cache_roots():
        candidate = root / "bin" / LAUNCHER_NAME
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def discover_bench(explicit: str | None = None) -> str | None:
    """Return the probe launcher path, or ``None`` when not installed."""

    return _locate_launcher(explicit)


def bench_dataset_dir(explicit: str | None = None) -> Path | None:
    """Return the pinned dataset directory, or ``None`` when absent."""

    launcher = _locate_launcher(explicit)
    if launcher is None:
        return None
    prefix = Path(launcher).resolve().parents[1]
    dataset = prefix / "dataset"
    if (dataset / "examples.yaml").is_file():
        return dataset
    return None


def bench_available(explicit: str | None = None) -> bool:
    """True only when the launcher and the dataset are both present."""

    return bench_dataset_dir(explicit) is not None


def bench_gdspy_version() -> str | None:
    """gdspy version importable in *this* interpreter, else ``None``."""

    try:
        gdspy = importlib.import_module("gdspy")
    except ImportError:
        return None
    return str(getattr(gdspy, "__version__", "")) or None


# --- Typed input / assessment ----------------------------------------------


class GenAIPDBenchInput(BaseModel):
    """Explicit inputs for the fixed offline-judge smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    benchmark_commit: str = Field(default=UPSTREAM_COMMIT, min_length=40, max_length=40)
    tarball_sha256: str = Field(
        default=UPSTREAM_TARBALL_SHA256, min_length=64, max_length=64
    )
    gdspy_version: str = Field(default=GDSPY_VERSION, pattern=r"^1\.6\.13$")
    tasks: list[str] = Field(default=list(TASKS))
    llm: str = Field(default=LLM)
    runs: list[int] = Field(default=list(RUNS))
    bbox_rel_tol: float = Field(default=BBOX_REL_TOL, gt=0)
    area_rel_tol: float = Field(default=AREA_REL_TOL, gt=0)


class GenAIPDBenchRunAssessment(BaseModel):
    """Strict reading of a probe run record produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.genai-pd-bench-probe-run\.v1$"
    )
    benchmark_commit: str = Field(min_length=40, max_length=40)
    gdspy_version: str = Field(pattern=r"^1\.6\.13$")
    verdicts: dict[str, str]
    pooled_verdicts: dict[str, str]
    counts: dict[str, list[int]]
    error_totals: dict[str, int]
    ref_square_bbox_um: list[float]
    ref_square_area_um2: float = Field(gt=0)
    ref_areas_um2: dict[str, float]
    analytic_areas_um2: dict[str, float]
    ref_sha256: dict[str, str]
    gate_results: dict[str, bool]
    all_gates_pass: bool


def default_input() -> GenAIPDBenchInput:
    """The one predeclared smoke case, from the module-level truth."""

    return GenAIPDBenchInput()


def gate_results_for(
    verdicts: dict[str, str],
    pooled_verdicts: dict[str, str],
    error_totals: dict[str, int],
    ref_geometries: dict[str, GdsGeometry],
) -> dict[str, bool]:
    """Recompute every gate from the measured numbers (never trusted)."""

    gates: dict[str, bool] = {}
    square = ref_geometries.get("Square")
    gates["reference_square_matches_task_spec"] = bool(
        square is not None
        and tuple(square.bbox_um) == REF_SQUARE_BBOX_UM
        and square.area_um2 == REF_SQUARE_AREA_UM2
    )
    analytic_ok = True
    for task, analytic in HAND_AREAS.items():
        ref = ref_geometries.get(task)
        if ref is None or abs(rel_err(ref.area_um2, analytic)) > 0.001:
            analytic_ok = False
    gates["reference_areas_match_first_principles"] = analytic_ok
    for task, expected in EXPECTED_COUNTS.items():
        counts = [0, 0, 0, 0]
        order = ("fully_correct", "scaling_error", "shape_error", "runtime_error")
        for run in RUNS:
            verdict = verdicts.get(f"{task}/run_{run}")
            if verdict in order:
                counts[order.index(verdict)] += 1
        gates[f"{task.lower()}_run_counts_match_upstream"] = tuple(counts) == expected
    pooled_ok = all(
        pooled_verdicts.get(task) == expected
        for task, expected in EXPECTED_POOLED.items()
    )
    gates["pooled_verdicts_match_upstream_judge"] = pooled_ok
    gates["error_totals_match_upstream_report"] = all(
        error_totals.get(llm) == total
        for llm, total in EXPECTED_ERROR_TOTALS.items()
    )
    return gates


def assess_genai_pd_bench_run(run: dict[str, Any]) -> GenAIPDBenchRunAssessment:
    """Validate a run record and recompute its gates from its numbers.

    The recorded ``all_gates_pass`` flag, the ``gate_results``
    entries, and the recorded verdicts are never trusted on their
    own: the per-task counts are recomputed from the recorded
    verdicts, the reference checks are recomputed from the recorded
    reference areas, and the gates are recomputed from those. A
    tampered record therefore assesses as failed, never as passed.
    """

    try:
        results = run["results"]
        raw = GenAIPDBenchRunAssessment.model_validate(
            {
                "schema": run["schema"],
                "benchmark_commit": run["benchmark_commit"],
                "gdspy_version": run["gdspy_version"],
                "verdicts": dict(run["verdicts"]),
                "pooled_verdicts": dict(run["pooled_verdicts"]),
                "counts": {
                    task: [int(v) for v in counts]
                    for task, counts in run["counts"].items()
                },
                "error_totals": {
                    llm: int(total) for llm, total in run["error_totals"].items()
                },
                "ref_square_bbox_um": [float(v) for v in results["ref_square_bbox_um"]],
                "ref_square_area_um2": float(results["ref_square_area_um2"]),
                "ref_areas_um2": {
                    task: float(area)
                    for task, area in results["ref_areas_um2"].items()
                },
                "analytic_areas_um2": {
                    task: float(area)
                    for task, area in results["analytic_areas_um2"].items()
                },
                "ref_sha256": dict(results["ref_sha256"]),
                "gate_results": dict(run["gate_results"]),
                "all_gates_pass": bool(run["all_gates_pass"]),
            }
        )
    except (KeyError, TypeError, ValueError, ValidationError) as exc:
        raise ValueError(f"genai-pd-bench run record is invalid: {exc}") from exc
    if raw.benchmark_commit != UPSTREAM_COMMIT:
        raise ValueError("genai-pd-bench run record pins a different benchmark commit")
    ref_geometries: dict[str, GdsGeometry] = {}
    square_bbox_list = raw.ref_square_bbox_um
    square_bbox: tuple[float, float, float, float] = (
        square_bbox_list[0],
        square_bbox_list[1],
        square_bbox_list[2],
        square_bbox_list[3],
    )
    for task in TASKS:
        ref_geometries[task] = GdsGeometry(
            file="",
            sha256=raw.ref_sha256.get(task, ""),
            bytes=0,
            cells=(),
            top_cell="",
            bbox_um=square_bbox if task == "Square" else (0.0, 0.0, 0.0, 0.0),
            area_um2=raw.ref_areas_um2.get(task, 0.0),
            polygon_count=0,
            error_layers=False,
        )
    recomputed = gate_results_for(
        raw.verdicts, raw.pooled_verdicts, raw.error_totals, ref_geometries
    )
    # The Square bbox gate needs the real bbox, which the assessment
    # model carries; recompute it directly from the record.
    recomputed["reference_square_matches_task_spec"] = bool(
        tuple(raw.ref_square_bbox_um) == REF_SQUARE_BBOX_UM
        and raw.ref_square_area_um2 == REF_SQUARE_AREA_UM2
    )
    counts_ok = True
    order = ("fully_correct", "scaling_error", "shape_error", "runtime_error")
    for task, expected in EXPECTED_COUNTS.items():
        counts = [0, 0, 0, 0]
        for run_no in RUNS:
            verdict = raw.verdicts.get(f"{task}/run_{run_no}")
            if verdict in order:
                counts[order.index(verdict)] += 1
        if tuple(counts) != expected or tuple(raw.counts.get(task, [])) != expected:
            counts_ok = False
    recomputed_counts_match = counts_ok
    if raw.gate_results != recomputed or not recomputed_counts_match:
        raise ValueError("genai-pd-bench run record gates do not recompute")
    if raw.all_gates_pass is not all(recomputed.values()):
        raise ValueError("genai-pd-bench run record all_gates_pass disagrees")
    return raw


# --- Adapter ---------------------------------------------------------------


class GenAIPDBenchAdapter:
    """Typed adapter for the pinned benchmark dataset (offline judge)."""

    name = BENCH_NAME

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_bench(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return bench_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed offline-judge probe input; no solver run here.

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
                solver=BENCH_NAME,
                readiness_level=0,
                reason=f"genai-pd-bench probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver=BENCH_NAME,
                readiness_level=0,
                reason=f"genai-pd-bench probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / INPUT_FILE
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver=BENCH_NAME,
            readiness_level=2,
            reason=(
                "genai-pd-bench offline-judge probe input prepared; "
                "no solver run."
            ),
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
        """Judge the committed Claude results against the references."""

        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver=BENCH_NAME,
                readiness_level=prepared.readiness_level,
                reason="Prepared genai-pd-bench run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir).resolve()
        artifacts = dict(prepared.artifacts)
        input_path = Path(artifacts.get("input", out / INPUT_FILE))
        if not input_path.is_file():
            input_path = out / INPUT_FILE
        try:
            inputs = GenAIPDBenchInput.model_validate_json(input_path.read_bytes())
        except (KeyError, OSError, ValueError, ValidationError) as exc:
            return SimulationResult(
                status="failed",
                solver=BENCH_NAME,
                readiness_level=prepared.readiness_level,
                reason=f"genai-pd-bench probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        artifacts["input"] = str(input_path.resolve())
        dataset = bench_dataset_dir(executable)
        launcher = discover_bench(executable)
        if dataset is None or launcher is None:
            return SimulationResult(
                status="skipped",
                solver=BENCH_NAME,
                readiness_level=prepared.readiness_level,
                reason=(
                    "genai-pd-bench dataset not installed: "
                    f"{BENCH_ENV_VAR} / {LAUNCHER_NAME} not found; "
                    "install per docs/integrations/plugins/"
                    "076-generative-ai-physical-design-benchmark.json"
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        gdspy_version = bench_gdspy_version()
        if gdspy_version is None:
            return SimulationResult(
                status="skipped",
                solver=BENCH_NAME,
                readiness_level=prepared.readiness_level,
                reason=(
                    "gdspy 1.6.13 is not importable in this interpreter; "
                    "run the adapter from the isolated venv under "
                    f"$HOME/.cache/{CACHE_DIRNAME}/venv"
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            ref_geometries = {
                task: read_gds_geometry(dataset / "examples_gds" / f"{task}.gds")
                for task in inputs.tasks
            }
        except (ImportError, ValueError, OSError) as exc:
            return SimulationResult(
                status="failed",
                solver=BENCH_NAME,
                readiness_level=prepared.readiness_level,
                reason=f"genai-pd-bench reference GDS unreadable: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        verdicts: dict[str, str] = {}
        pooled_verdicts: dict[str, str] = {}
        geometries: dict[str, dict[str, Any]] = {}
        for task in inputs.tasks:
            ref = ref_geometries[task]
            for run_no in (0, *inputs.runs):
                key = f"{task}/pool" if run_no == 0 else f"{task}/run_{run_no}"
                candidate_path = resolve_candidate(dataset, task, run_no)
                if candidate_path is None:
                    verdicts[key] = "runtime_error"
                    geometries[key] = {"file": None, "missing": True}
                    continue
                try:
                    cand = read_gds_geometry(candidate_path)
                except (ImportError, ValueError, OSError):
                    verdicts[key] = "runtime_error"
                    geometries[key] = {
                        "file": str(candidate_path),
                        "missing": False,
                        "unreadable": True,
                    }
                    continue
                verdicts[key] = score_candidate(ref, cand)
                geometries[key] = cand.to_dict()
            pooled_verdicts[task] = verdicts[f"{task}/pool"]
        run_verdicts = {
            key: value for key, value in verdicts.items() if "/pool" not in key
        }
        order = ("fully_correct", "scaling_error", "shape_error", "runtime_error")
        counts: dict[str, list[int]] = {}
        for task in inputs.tasks:
            tally = [0, 0, 0, 0]
            for run_no in inputs.runs:
                verdict = run_verdicts.get(f"{task}/run_{run_no}")
                if verdict in order:
                    tally[order.index(verdict)] += 1
            counts[task] = tally
        error_totals = count_errors(dataset)
        gates = gate_results_for(
            run_verdicts, pooled_verdicts, error_totals, ref_geometries
        )
        all_gates_pass = all(gates.values())
        runtime_seconds = time.perf_counter() - started
        record: dict[str, Any] = {
            "schema": RUN_RECORD_SCHEMA,
            "benchmark_commit": inputs.benchmark_commit,
            "gdspy_version": gdspy_version,
            "dataset": str(dataset),
            "launcher": str(launcher),
            "verdicts": run_verdicts,
            "pooled_verdicts": pooled_verdicts,
            "counts": counts,
            "error_totals": error_totals,
            "results": {
                "ref_square_bbox_um": list(ref_geometries["Square"].bbox_um),
                "ref_square_area_um2": ref_geometries["Square"].area_um2,
                "ref_areas_um2": {
                    task: ref_geometries[task].area_um2 for task in inputs.tasks
                },
                "analytic_areas_um2": {
                    task: HAND_AREAS[task] for task in inputs.tasks
                },
                "ref_sha256": {
                    task: ref_geometries[task].sha256 for task in inputs.tasks
                },
                "geometries": geometries,
            },
            "gate_results": gates,
            "all_gates_pass": all_gates_pass,
            "runtime_seconds": runtime_seconds,
        }
        record_path = out / RUN_RECORD_FILE
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        artifacts["run_record"] = str(record_path)
        square_fully = counts.get("Square", [0, 0, 0, 0])[0]
        comparison = target_comparison(
            float(square_fully),
            float(EXPECTED_COUNTS["Square"][0]),
            0.0,
            "Claude-3.5-Sonnet Square fully-correct runs vs upstream test_result.csv",
        )
        return SimulationResult(
            status="executed",
            solver=BENCH_NAME,
            readiness_level=4,
            reason=(
                "genai-pd-bench offline judge executed: "
                f"Square {counts.get('Square')} runs, "
                f"all_gates_pass={all_gates_pass}."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities={
                "square_fully_correct_runs": square_fully,
                "square_scaling_error_runs": counts.get("Square", [0, 0, 0, 0])[1],
                "all_gates_pass": all_gates_pass,
                "ref_square_area_um2": ref_geometries["Square"].area_um2,
                "ref_square_bbox_um": list(ref_geometries["Square"].bbox_um),
                "error_totals": dict(error_totals),
            },
            target_comparison=comparison,
            warnings=(),
            command=(str(launcher),),
            return_code=0,
            runtime_seconds=runtime_seconds,
            solver_version=f"gdspy {gdspy_version}",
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

    def parse(self, output: Path) -> GenAIPDBenchRunAssessment:
        """Read a probe run record and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(
                f"genai-pd-bench run record is missing or invalid: {exc}"
            ) from exc
        if not isinstance(record, dict):
            raise TypeError("genai-pd-bench run record is not a JSON object")
        return assess_genai_pd_bench_run(record)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        """Build the shared-contract record for the Square count.

        The contract's validator enforces what a bare
        ``all_gates_pass`` flag cannot: a verified claim needs a named
        solver and parser, a finite extracted value, a computed
        in-tolerance error, and existing non-empty solver output files
        on disk.
        """

        quantities = result.extracted_quantities
        extracted = quantities.get("square_fully_correct_runs")
        target = float(EXPECTED_COUNTS["Square"][0])
        if isinstance(extracted, (int, float)) and math.isfinite(float(extracted)):
            error_pct: float | None = rel_err(float(extracted), target) * 100.0
        else:
            error_pct = None
        return QuantityEvidence(
            quantity=(
                "Claude-3.5-Sonnet Square fully-correct runs (of 5) vs "
                "upstream test_result.csv"
            ),
            target_value=target,
            target_unit="runs",
            extracted_value=(
                float(extracted) if isinstance(extracted, (int, float)) else None
            ),
            extracted_unit="runs",
            error_percent=error_pct,
            # The contract requires tolerance_percent > 0; 0.5% of the
            # 4-run target is 0.02 runs, so any single-run deviation
            # (25%) still fails -- the count must match exactly.
            tolerance_percent=0.5,
            status=status,
            solver=f"generative-ai-physical-design-benchmark (gdspy {GDSPY_VERSION} offline judge)",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [result.artifacts["input"]] if "input" in result.artifacts else []
            ),
            output_files=(
                [result.artifacts["run_record"]]
                if "run_record" in result.artifacts
                else []
            ),
            parser=(
                "textlayout.solvers.generative_ai_physical_design_benchmark_adapter"
                ".GenAIPDBenchAdapter.parse"
            ),
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        The mutable ``all_gates_pass`` summary flag is never trusted on
        its own: verification also requires an in-tolerance target
        comparison and a ``QuantityEvidence`` that the shared evidence
        contract accepts -- which in turn requires a finite extracted
        Square count and existing non-empty solver output on disk.
        Deleting the run record after execution therefore un-verifies
        the run.
        """

        if result.solver != BENCH_NAME or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        try:
            self._quantity_evidence(result, EvidenceStatus.PHYSICS_VERIFIED)
        except (EvidenceError, ValidationError):
            # Pydantic wraps the validator's EvidenceError in a
            # ValidationError; either one means the contract refuses
            # the claim, so the result is not verified.
            return False
        return True

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the pinned benchmark dataset (main
        commit ``01e3aa194ec190fddf838010cdce81313dc7b8fb``,
        Apache-2.0) judged offline with gdspy 1.6.13 reproduces the
        upstream-published verdict counts for Claude-3.5-Sonnet on
        Square / Circle / Donut / Oval (5 runs each) and the pooled
        judgements for Square / Circle / Triangle / Donut / Oval, the
        reference geometries match the task specs and first-principles
        areas, and the per-LLM error totals match the committed
        ``error_report.txt``. No LLM generation, no API key, no
        human-judgement, and no full-25-task claim is implied.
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
        quantity_evidence = None
        if status is EvidenceStatus.PHYSICS_VERIFIED:
            quantity_evidence = self._quantity_evidence(result, status).model_dump(
                mode="json"
            )
        return {
            "schema": "textlayout.genai-pd-bench-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": BENCH_NAME,
            "benchmark_commit": UPSTREAM_COMMIT,
            "tarball_sha256": UPSTREAM_TARBALL_SHA256,
            "gdspy_version": GDSPY_VERSION,
            "source_pin": UPSTREAM_COMMIT,
            "quantity": (
                "Claude-3.5-Sonnet Square fully-correct runs (of 5) vs "
                "upstream test_result.csv, with Circle / Donut / Oval run "
                "counts, pooled verdicts, reference-vs-first-principles "
                "areas, and per-LLM error totals vs error_report.txt"
            ),
            "gates": {
                "bbox_rel_tol": BBOX_REL_TOL,
                "area_rel_tol": AREA_REL_TOL,
                "scale_agree_rel_tol": SCALE_AGREE_REL_TOL,
                "expected_counts": {
                    task: list(counts)
                    for task, counts in EXPECTED_COUNTS.items()
                },
                "expected_pooled": dict(EXPECTED_POOLED),
                "expected_error_totals": dict(EXPECTED_ERROR_TOTALS),
            },
            "status": status.value,
            "parser": (
                "textlayout.solvers.generative_ai_physical_design_benchmark_adapter"
                ".GenAIPDBenchAdapter.parse"
            ),
            "result": result.to_dict(),
        }
