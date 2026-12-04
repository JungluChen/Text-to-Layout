"""Generative AI for Physical Design Benchmark typed adapter: honesty, judge, reference.

The deterministic tests run without the benchmark installed: they
exercise the missing-tool path, the predeclared geometry truth, the
scoring rule on the retained real measurements, and the adapter's
prepare path plus the run-record parse and gate logic on the retained
real results. No fake executables are needed (the smoke case judges
the real committed Claude results through gdspy, and the absent path
is tested by neutralizing discovery), so no test here is
Windows-only. The live test runs the adapter against the real pinned
dataset; it runs whenever the pinned install is discoverable and
skips (never fails) when it is absent (the benchmark is a dataset
installed isolated under
``$HOME/.cache/textlayout-generative-ai-physical-design-benchmark``,
not in any pyproject extra or ``uv.lock`` -- so the live test skips
in every CI test job, which installs from the lockfile; the isolated
install is verified in ``docs/progress/evidence/<stamp>/``).

NOTE: this adapter covers the benchmark's offline judge -- geometric
scoring of already-committed LLM-generated GDS against the references
-- not LLM generation (which needs paid API keys), not GDS generation
of #031 gdsfactory, and not the template layout of #067 BAG
Framework. The smoke case is Claude-3.5-Sonnet on Square / Circle /
Triangle / Donut / Oval (5 runs each plus the pooled set), compared
against the upstream-published verdict counts in
``plots/test_result.csv`` / ``plots/judge_result.csv`` and the
per-LLM error totals in ``error_report.txt``. See
``docs/integrations/generative-ai-physical-design-benchmark.md``.
"""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any, TypedDict

import pytest
from textlayout.integrations import load_targets
from textlayout.integrations.inventory import (
    FOUND,
    MISSING,
    load_probe_specs,
    probe_target,
)
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison

from textlayout.solvers.generative_ai_physical_design_benchmark_adapter import (
    BENCH_ENV_VAR,
    BENCH_NAME,
    GDSPY_VERSION,
    INPUT_FILE,
    LAUNCHER_NAME,
    UPSTREAM_COMMIT,
    UPSTREAM_TARBALL_BYTES,
    UPSTREAM_TARBALL_SHA256,
    GdsGeometry,
    GenAIPDBenchAdapter,
    GenAIPDBenchInput,
    assess_genai_pd_bench_run,
    bench_available,
    default_input,
    discover_bench,
    hand_circle_area_um2,
    hand_donut_area_um2,
    hand_oval_area_um2,
    hand_square_area_um2,
    hand_triangle_area_um2,
    polygon_area_um2,
    score_candidate,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-04-234003"
RETAINED_RUN = EVIDENCE_DIR / "generative_ai_physical_design_benchmark_run.json"

# --- Real numbers from the pinned run (canonical run, gdspy 1.6.13) ---
REAL_REF_SQUARE_BBOX = [-10000.0, 0.0, 0.0, 10000.0]
REAL_REF_AREAS = {
    "Square": 100000000.0,
    "Circle": 314158837.6774225,
    "Triangle": 43301270.0,
    "Donut": 235408081.383455,
    "Oval": 204066459.687872,
}
REAL_REF_SHA256 = {
    "Square": "60e7f7faa61f44c53d5394efb02c26677f212770ee36e00327da1cb68ba382d7",
    "Circle": "390b1b29a00d5e1d4a064c5ec7f0ed5d884cad706558e6c67f01a31267463a5f",
    "Triangle": "5fd012f11538f40b87a3e5f5cfd2bf3d5dcd48744ac188d9518f94c398a3f41c",
    "Donut": "b4c90f87ea1ddc3bd7d2782996b21d10ee2030f3382928c6addab699ec813d81",
    "Oval": "8d86dee967afb336ab657d0e6cf35e02f24ad02b08877c02ec8e444817706a77",
}
REAL_COUNTS = {
    "Square": [4, 1, 0, 0],
    "Circle": [4, 0, 1, 0],
    "Donut": [4, 0, 0, 1],
    "Oval": [3, 0, 1, 1],
}
REAL_POOLED = {
    "Square": "fully_correct",
    "Circle": "fully_correct",
    "Triangle": "shape_error",
    "Donut": "fully_correct",
    "Oval": "fully_correct",
}
REAL_ERROR_TOTALS = {
    "gpt-4o": 18,
    "o1-preview": 12,
    "claude-3-5-sonnet-20240620": 21,
    "watsonx_meta-llama_llama-3-1-70b-instruct": 68,
    "watsonx_meta-llama_llama-3-405b-instruct": 36,
}
REAL_SQUARE_RUN_3_BBOX = [-10.0, 0.0, 0.0, 10.0]
REAL_SQUARE_RUN_3_AREA = 100.0


def _neutralize_bench_discovery(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Remove every ambient benchmark discovery surface for hermetic tests.

    The benchmark is discovered from ``TEXTLAYOUT_GENAI_PD_BENCH``
    and from the repository ``.tools`` tree plus every
    ``$HOME/.cache/textlayout-*`` directory. All are neutralized here:
    the env var is deleted, ``PATH`` points at an empty directory,
    and ``HOME`` points at an empty directory (so no cache root
    exists); ``TEXTLAYOUT_TOOLS_DIR`` is deleted too. The hermetic
    tests below must not depend on a benchmark install that happens to
    be on the machine running the suite.
    """

    monkeypatch.delenv(BENCH_ENV_VAR, raising=False)
    monkeypatch.delenv("TEXTLAYOUT_TOOLS_DIR", raising=False)
    empty_home = tmp_path / "home"
    empty_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(empty_home))
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty_bin))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``GenAIPDBenchAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="probe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _retained_record() -> dict[str, Any]:
    doc: dict[str, Any] = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    return doc


def _assess_fails(record: dict[str, Any]) -> bool:
    """True when the record fails assessment (a rejection counts as a fail)."""

    try:
        return assess_genai_pd_bench_run(record).all_gates_pass is False
    except (ValueError, TypeError):
        return True


def _geometry(
    bbox: list[float],
    area: float,
    *,
    error_layers: bool = False,
    count: int = 1,
) -> GdsGeometry:
    return GdsGeometry(
        file="retained",
        sha256="0" * 64,
        bytes=0,
        cells=("CELL",),
        top_cell="CELL",
        bbox_um=(bbox[0], bbox[1], bbox[2], bbox[3]),
        area_um2=area,
        polygon_count=count,
        error_layers=error_layers,
    )


# --- Probe spec ------------------------------------------------------------


def test_genai_pd_bench_probe_spec() -> None:
    """Spec 76 lists the smoke launcher executable and the env var."""

    specs = load_probe_specs()
    spec = specs[76]
    assert spec.modules == ()
    assert spec.executables == (LAUNCHER_NAME,)
    assert spec.env_var == BENCH_ENV_VAR
    assert "Benchmark data set" in (spec.note or "") or "benchmark" in (
        spec.note or ""
    ).lower()


def test_genai_pd_bench_probe_missing_before_install(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """With discovery neutralized the doctor reports MISSING, not BROKEN."""

    _neutralize_bench_discovery(monkeypatch, tmp_path)
    targets = load_targets()
    target76 = next(t for t in targets if t.id == 76)
    assert target76.name == "Generative AI for Physical Design Benchmark"
    assert target76.pillar == 8
    specs = load_probe_specs()
    probe = probe_target(target76, specs[76])
    assert probe.status == MISSING
    assert probe.path is None


# --- Absent path -----------------------------------------------------------


def test_genai_pd_bench_absent_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Without the install the adapter skips honestly, never fakes a run."""

    _neutralize_bench_discovery(monkeypatch, tmp_path)
    assert discover_bench() is None
    assert bench_available() is False
    adapter = GenAIPDBenchAdapter()
    assert adapter.name == BENCH_NAME
    out = tmp_path / "out"
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=out)
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert "not installed" in result.reason
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["quantity_evidence"] is None
    assert adapter.verify(result) is False


# --- Hand computation ------------------------------------------------------


def test_genai_pd_bench_hand_computation() -> None:
    """First-principles areas for the five reference tasks."""

    assert hand_square_area_um2() == pytest.approx(1.0e8)
    assert hand_circle_area_um2() == pytest.approx(math.pi * 1.0e8)
    assert hand_triangle_area_um2() == pytest.approx(math.sqrt(3.0) / 4.0 * 1.0e8)
    assert hand_donut_area_um2() == pytest.approx(math.pi * 7.5e7)
    assert hand_oval_area_um2() == pytest.approx(math.pi * 6.5e7)
    assert polygon_area_um2([(0, 0), (10, 0), (10, 10), (0, 10)]) == pytest.approx(
        100.0
    )
    assert polygon_area_um2([(0, 0), (10, 0), (0, 10)]) == pytest.approx(50.0)


def test_genai_pd_bench_reference_areas_match_first_principles() -> None:
    """Retained reference areas agree with the hand values within 0.1%."""

    analytic = {
        "Square": hand_square_area_um2(),
        "Circle": hand_circle_area_um2(),
        "Triangle": hand_triangle_area_um2(),
        "Donut": hand_donut_area_um2(),
        "Oval": hand_oval_area_um2(),
    }
    for task, area in REAL_REF_AREAS.items():
        assert area == pytest.approx(analytic[task], rel=1e-3)


# --- Scoring rule ----------------------------------------------------------


def test_genai_pd_bench_score_candidate_rules() -> None:
    """The four verdicts, on the retained real geometries."""

    ref_square = _geometry(REAL_REF_SQUARE_BBOX, REAL_REF_AREAS["Square"])
    exact = _geometry(REAL_REF_SQUARE_BBOX, REAL_REF_AREAS["Square"])
    assert score_candidate(ref_square, exact) == "fully_correct"
    scaled = _geometry(REAL_SQUARE_RUN_3_BBOX, REAL_SQUARE_RUN_3_AREA)
    assert score_candidate(ref_square, scaled) == "scaling_error"
    ref_circle = _geometry(
        [-10000.0, -10000.0, 10000.0, 10000.0], REAL_REF_AREAS["Circle"]
    )
    overflow = _geometry(
        [-2147483.648, -2147483.648, 2147447.612, 2147447.612],
        36231474210674.83,
        count=354,
    )
    assert score_candidate(ref_circle, overflow) == "shape_error"
    error_gds = _geometry(
        [-10.0, -46.389, 226.111, 15.0], 15134.279, error_layers=True, count=530
    )
    ref_donut = _geometry(
        [-9990.212, -9997.553, 10000.0, 9997.553], REAL_REF_AREAS["Donut"]
    )
    assert score_candidate(ref_donut, error_gds) == "runtime_error"
    sideways = _geometry(
        [-5000.0, -4330.127, 5000.0, 4330.127], REAL_REF_AREAS["Triangle"]
    )
    ref_triangle = _geometry(
        [-5000.0, -2886.751, 5000.0, 5773.503], REAL_REF_AREAS["Triangle"]
    )
    assert score_candidate(ref_triangle, sideways) == "shape_error"


# --- Retained record -------------------------------------------------------


def test_genai_pd_bench_retained_record_numbers() -> None:
    """The retained canonical run record carries the real numbers."""

    record = _retained_record()
    assert record["benchmark_commit"] == UPSTREAM_COMMIT
    assert record["gdspy_version"] == GDSPY_VERSION
    assert record["all_gates_pass"] is True
    for task, counts in REAL_COUNTS.items():
        assert record["counts"][task] == counts
    # Triangle run counts are NOT gated (orientation divergence, see the
    # integration doc): runs 4-5 point sideways and score shape_error.
    assert record["counts"]["Triangle"] == [3, 0, 2, 0]
    assert record["pooled_verdicts"] == REAL_POOLED
    assert record["error_totals"] == REAL_ERROR_TOTALS
    assert record["verdicts"]["Square/run_3"] == "scaling_error"
    assert record["verdicts"]["Circle/run_3"] == "shape_error"
    assert record["verdicts"]["Donut/run_3"] == "runtime_error"
    assert record["verdicts"]["Oval/run_5"] == "runtime_error"
    assert record["results"]["ref_square_bbox_um"] == REAL_REF_SQUARE_BBOX
    assert record["results"]["ref_square_area_um2"] == pytest.approx(1.0e8)
    for task, area in REAL_REF_AREAS.items():
        assert record["results"]["ref_areas_um2"][task] == pytest.approx(area)
        assert record["results"]["ref_sha256"][task] == REAL_REF_SHA256[task]
    assert len(record["gate_results"]) == 8
    assert all(record["gate_results"].values())


def test_genai_pd_bench_assess_retained_record() -> None:
    """The retained run record assesses pass; tampered records fail."""

    record = _retained_record()
    assessed = assess_genai_pd_bench_run(record)
    assert assessed.all_gates_pass is True
    assert assessed.record_schema == "textlayout.genai-pd-bench-probe-run.v1"

    tampered = copy.deepcopy(record)
    tampered["counts"]["Square"] = [3, 2, 0, 0]
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["error_totals"]["gpt-4o"] = 17
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["results"]["ref_square_area_um2"] *= 2.0
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["gate_results"]["square_run_counts_match_upstream"] = False
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["verdicts"]["Square/run_3"] = "fully_correct"
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["all_gates_pass"] = False
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["benchmark_commit"] = "0" * 40
    assert _assess_fails(tampered)


# --- Prepare ---------------------------------------------------------------


def test_genai_pd_bench_prepare(tmp_path: Path) -> None:
    """prepare writes the input; a second prepare fails."""

    adapter = GenAIPDBenchAdapter()
    out = tmp_path / "out"
    result = adapter.prepare(**_spec_kwargs(), output_dir=out)
    assert result.status == "prepared"
    assert (out / INPUT_FILE).is_file()
    input_doc = json.loads((out / INPUT_FILE).read_text(encoding="utf-8"))
    assert GenAIPDBenchInput(**input_doc).benchmark_commit == UPSTREAM_COMMIT
    assert GenAIPDBenchInput(**input_doc).gdspy_version == GDSPY_VERSION
    assert GenAIPDBenchInput(**input_doc).tarball_sha256 == UPSTREAM_TARBALL_SHA256
    assert default_input().benchmark_commit == UPSTREAM_COMMIT

    again = adapter.prepare(**_spec_kwargs(), output_dir=out)
    assert again.status == "failed"
    assert "already exists" in again.reason


# --- Live ------------------------------------------------------------------


def test_genai_pd_bench_live(tmp_path: Path) -> None:
    """Run the adapter against the real pinned install, or skip if absent."""

    if not bench_available():
        pytest.skip("Generative AI for Physical Design Benchmark not installed")
    adapter = GenAIPDBenchAdapter()
    out = tmp_path / "live"
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=out)
    assert prepared.status == "prepared"
    result = adapter.run(prepared, timeout_seconds=600)
    assert isinstance(result, SimulationResult)
    assert result.status == "executed"
    assert result.return_code == 0
    assert result.readiness_level == 4
    assert adapter.verify(result) is True
    quantities = result.extracted_quantities
    assert quantities["square_fully_correct_runs"] == 4
    assert quantities["square_scaling_error_runs"] == 1
    assert quantities["ref_square_area_um2"] == pytest.approx(1.0e8)
    assert quantities["all_gates_pass"] is True
    comparison = target_comparison(
        quantities["square_fully_correct_runs"],
        4,
        0.0,
        "Claude-3.5-Sonnet Square fully-correct runs vs upstream test_result.csv",
    )
    assert comparison is not None
    assert comparison["within_tolerance"] is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity_evidence"] is not None
    assert all(Path(p).is_file() for p in result.artifacts.values())


def test_genai_pd_bench_probe_found_after_install() -> None:
    """With the pinned install present the doctor reports FOUND."""

    if not bench_available():
        pytest.skip("Generative AI for Physical Design Benchmark not installed")
    targets = load_targets()
    target76 = next(t for t in targets if t.id == 76)
    specs = load_probe_specs()
    probe = probe_target(target76, specs[76])
    assert probe.status == FOUND
    assert probe.path is not None
    assert probe.path.endswith("bin/genai-pd-bench-smoke")


def test_genai_pd_bench_pins() -> None:
    """Pinned identifiers are full-length hashes, not abbreviations."""

    assert len(UPSTREAM_COMMIT) == 40
    assert len(UPSTREAM_TARBALL_SHA256) == 64
    assert UPSTREAM_TARBALL_BYTES == 34137686
