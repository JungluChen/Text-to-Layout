"""BAG Framework typed solver adapter: absent-tool honesty, inverter GDS execution, reference.

The deterministic tests run without BAG Framework installed: they
exercise the missing-tool path, the predeclared inverter geometry
truth, the run-record parse and gate logic on the retained real
results, and the adapter's prepare path. No fake executables are
needed (the smoke case runs through BAG's Python API, not a CLI),
so no test here is Windows-only. The live test runs the adapter
against the real pinned BAG Framework 2.0 on Python 3.12; it runs
whenever the pinned install is discoverable and skips (never fails)
when it is absent (BAG Framework is an external tool installed
isolated under ``$HOME/.cache/textlayout-bag-framework``, not in any
pyproject extra or ``uv.lock`` -- so the live test skips in every CI
test job, which installs from the lockfile; the isolated install is
verified in ``docs/progress/evidence/2026-12-04-121200/``).

NOTE: this adapter covers BAG's own capability -- template-driven
analog layout generation, one parameterised CMOS inverter template
instantiated twice into GDS -- not the hand layout of #063 Magic,
not the netlist-driven placement of #065 ALIGN, and not the
RTL-to-GDS digital flow of #066 SiliconCompiler. The smoke case
uses BAG's own DummyTechInfo placeholder technology (no PDK, no
Cadence tool, no OpenAccess database). See
``docs/integrations/bag-framework.md``.
"""

from __future__ import annotations

import copy
import json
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

from textlayout.solvers.bag_framework_adapter import (
    AREA_TOLERANCE_PCT,
    BAG_CACHE_DIRNAME,
    BAG_COMMIT,
    BAG_COMMIT_DATE,
    BAG_COMMIT_SUBJECT,
    BAG_CONFIG_FILE,
    BAG_ENV_VAR,
    BAG_TARBALL_BYTES,
    BAG_TARBALL_SHA256,
    BAG_VERSION,
    CASES,
    DRIVER_FILE,
    GDS_LAYERS_FILE,
    GDSPY_VERSION,
    INPUT_FILE,
    LAYER_MAP,
    SETUPTOOLS_VERSION,
    TECH_CONFIG_FILE,
    BagFrameworkAdapter,
    BagFrameworkInput,
    assess_bag_framework_run,
    bag_framework_available,
    bag_framework_version,
    discover_bag_framework,
    expected_area_um2,
    expected_bbox,
    expected_rects,
    gate_results,
    parse_driver_record,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-04-121200"
RETAINED_RUN = EVIDENCE_DIR / "bag_run.json"
RETAINED_DRIVER = EVIDENCE_DIR / "bag_gds_read.json"

# --- Real numbers from the pinned run (canonical run, BAG 2.0 / gdspy 1.6.13) ---
REAL_GDS_SHA256 = "df1ab81dfbc40f6642abccfe30270728a3f72c07316bfbd08a676787ebca2830"
REAL_REPEAT_GDS_SHA256 = "42478b4538ee8f3c83487083da73a7891a72d6e9d976f849452a4313c0588321"
REAL_GDS_BYTES = 3868
REAL_INV_X1_N_RECTS = 20
REAL_INV_X2_N_RECTS = 30
REAL_INV_X1_BBOX_NM = [-300, -500, 1500, 3100]
REAL_INV_X2_BBOX_NM = [-300, -500, 2700, 3300]
REAL_INV_X1_AREA_UM2 = 6.48
REAL_INV_X2_AREA_UM2 = 11.4
REAL_LABELS = ["IN", "OUT", "VDD", "VSS"]
REAL_PEAK_RSS_MB_CANONICAL = 109.2
REAL_PEAK_RSS_MB_REPEAT = 109.6


def _neutralize_bag_framework_discovery(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Remove every ambient BAG Framework discovery surface for hermetic tests.

    BAG Framework is discovered from ``TEXTLAYOUT_BAG_FRAMEWORK`` and
    from the repository ``.tools`` tree plus every
    ``$HOME/.cache/textlayout-*`` directory. All are neutralized here:
    the env var is deleted, ``PATH`` points at an empty directory,
    and ``HOME`` points at an empty directory (so no cache root
    exists); ``TEXTLAYOUT_TOOLS_DIR`` is deleted too. The hermetic
    tests below must not depend on a BAG Framework install that
    happens to be on the machine running the suite.
    """

    monkeypatch.delenv(BAG_ENV_VAR, raising=False)
    monkeypatch.delenv("TEXTLAYOUT_TOOLS_DIR", raising=False)
    empty_home = tmp_path / "home"
    empty_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(empty_home))
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty_bin))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``BagFrameworkAdapter.prepare``.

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
        return assess_bag_framework_run(record).all_gates_pass is False
    except (ValueError, TypeError):
        return True


# --- Probe spec ------------------------------------------------------------


def test_bag_framework_probe_spec() -> None:
    """Spec 67 lists the module, the launcher, and the env var."""

    targets = load_targets()
    target67 = next(t for t in targets if t.id == 67)
    assert target67.name == "BAG Framework"
    specs = load_probe_specs()
    spec67 = specs[67]
    assert spec67.modules == ("bag",)
    assert spec67.executables == ("bag-smoke",)
    assert spec67.env_var == "TEXTLAYOUT_BAG_FRAMEWORK"


def test_bag_framework_probe_missing_before_install(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """With no install present the doctor reports MISSING."""

    _neutralize_bag_framework_discovery(monkeypatch, tmp_path)
    targets = load_targets()
    target67 = next(t for t in targets if t.id == 67)
    specs = load_probe_specs()
    probe = probe_target(target67, specs[67])
    assert probe.status == MISSING


# --- Absent-tool honesty ---------------------------------------------------


def test_bag_framework_absent_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No install: discover None, unavailable, execute skipped, evidence honest."""

    _neutralize_bag_framework_discovery(monkeypatch, tmp_path)
    assert discover_bag_framework() is None
    assert bag_framework_version() is None
    assert bag_framework_available() is False

    adapter = BagFrameworkAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=60)
    assert result.status == "skipped"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"


# --- Predeclared geometry truth --------------------------------------------


def test_bag_framework_expected_geometry() -> None:
    """The integer-nm hand computation matches the retained run."""

    assert BAG_VERSION == "2.0"
    assert BAG_COMMIT == "daf4b0aaa72f056c7b3c90a402812a07dba9b4d7"
    assert BAG_COMMIT_DATE == "2022-12-04"
    assert BAG_COMMIT_SUBJECT == "Merge pull request #26 from ucb-art/cell_cache_fix"
    assert BAG_TARBALL_BYTES == 824847
    assert BAG_TARBALL_SHA256 == (
        "752228274e193dada586be05f1ebf6bf03dd69e66ca3be373025d34853cbe588"
    )
    assert GDSPY_VERSION == "1.6.13"
    assert SETUPTOOLS_VERSION == "80.9.0"
    assert BAG_CACHE_DIRNAME == "textlayout-bag-framework"

    x1 = {"w_n": 0.5, "w_p": 1.0, "lch": 0.18, "nf": 2}
    x2 = {"w_n": 1.0, "w_p": 2.0, "lch": 0.18, "nf": 4}
    assert [dict(p) for _, p in CASES] == [x1, x2]

    rects_x1 = expected_rects(x1)
    rects_x2 = expected_rects(x2)
    assert len(rects_x1) == REAL_INV_X1_N_RECTS
    assert len(rects_x2) == REAL_INV_X2_N_RECTS
    assert expected_bbox(x1) == REAL_INV_X1_BBOX_NM
    assert expected_bbox(x2) == REAL_INV_X2_BBOX_NM
    assert expected_area_um2(x1) == REAL_INV_X1_AREA_UM2
    assert expected_area_um2(x2) == REAL_INV_X2_AREA_UM2
    # First rect: the ndiff diffusion, layer 1, 1.2 x 0.5 um.
    assert rects_x1[0] == {
        "layer": 1,
        "datatype": 0,
        "bbox_nm": [0, 0, 1200, 500],
    }
    # Width scales with nf: x2 is 1200 nm wider, 10 more rects.
    assert expected_bbox(x2)[2] - expected_bbox(x1)[2] == 1200
    assert len(rects_x2) - len(rects_x1) == 10
    # The layer map covers every layer the template draws.
    assert set(LAYER_MAP) == {
        ("ndiff", "drawing"),
        ("pdiff", "drawing"),
        ("nwell", "drawing"),
        ("poly", "drawing"),
        ("metal1", "drawing"),
        ("contact", "drawing"),
        ("metal1", "pin"),
        ("poly", "pin"),
    }


def test_bag_framework_retained_record_numbers() -> None:
    """The retained canonical run record carries the real numbers."""

    record = _retained_record()
    assert record["bag_version"] == BAG_VERSION
    assert record["gdspy_version"] == GDSPY_VERSION
    assert record["gds_bytes"] == REAL_GDS_BYTES
    assert record["gds_sha256"] == REAL_GDS_SHA256
    assert record["all_gates_pass"] is True
    assert record["cells"]["inv_x1"]["n_rects"] == REAL_INV_X1_N_RECTS
    assert record["cells"]["inv_x2"]["n_rects"] == REAL_INV_X2_N_RECTS
    assert record["cells"]["inv_x1"]["bbox_nm"] == REAL_INV_X1_BBOX_NM
    assert record["cells"]["inv_x2"]["bbox_nm"] == REAL_INV_X2_BBOX_NM
    assert record["cells"]["inv_x1"]["area_um2"] == REAL_INV_X1_AREA_UM2
    assert record["cells"]["inv_x2"]["area_um2"] == REAL_INV_X2_AREA_UM2
    assert record["cells"]["inv_x1"]["labels"] == REAL_LABELS
    assert record["cells"]["inv_x2"]["labels"] == REAL_LABELS
    assert len(record["gate_results"]) == 13
    assert all(record["gate_results"].values())


def test_bag_framework_assess_retained_record() -> None:
    """The retained run record assesses pass; tampered records fail."""

    record = _retained_record()
    assessed = assess_bag_framework_run(record)
    assert assessed.all_gates_pass is True
    assert assessed.record_schema == "textlayout.bag-framework-run.v1"

    tampered = copy.deepcopy(record)
    tampered["cells"]["inv_x1"]["rects"][0]["bbox_nm"][2] += 1
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["cells"]["inv_x1"]["area_um2"] *= 2.0
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["gate_results"]["inv_x1_rects_exact"] = False
    tampered["cells"]["inv_x1"]["rects"] = tampered["cells"]["inv_x1"]["rects"][:-1]
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["bag_version"] = "2.1"
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["gds_bytes"] = 0
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["cases"][0]["params"]["nf"] = 3
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["cells"]["inv_x1"]["labels"] = ["IN", "OUT"]
    assert _assess_fails(tampered)


def test_bag_framework_gate_results_recompute() -> None:
    """gate_results is computed from the driver record, not from stored flags."""

    driver = json.loads(RETAINED_DRIVER.read_text(encoding="utf-8"))
    analysis = parse_driver_record(driver)
    assert analysis.bag_version == BAG_VERSION
    assert analysis.gdspy_version == GDSPY_VERSION
    assert analysis.gds_bytes == REAL_GDS_BYTES
    assert analysis.gds_sha256 == REAL_GDS_SHA256
    assert sorted(analysis.cells) == ["inv_x1", "inv_x2"]
    assert analysis.cells["inv_x1"].n_rects == REAL_INV_X1_N_RECTS
    assert analysis.cells["inv_x2"].n_rects == REAL_INV_X2_N_RECTS
    assert analysis.peak_rss_mb == REAL_PEAK_RSS_MB_CANONICAL
    gates = gate_results(analysis)
    assert gates["returncode_is_0"] is True
    assert gates["driver_run_ok"] is True
    assert gates["gds_exists_nonempty"] is True
    assert gates["bag_version_is_2_0"] is True
    assert gates["inv_x1_rects_exact"] is True
    assert gates["inv_x2_rects_exact"] is True
    assert gates["inv_x1_bbox_exact"] is True
    assert gates["inv_x2_bbox_exact"] is True
    assert gates["inv_x1_area_exact"] is True
    assert gates["inv_x2_area_exact"] is True
    assert gates["inv_x1_labels"] is True
    assert gates["inv_x2_labels"] is True
    assert gates["parameterization_scales_with_nf"] is True
    assert len(gates) == 13


# --- Prepare -----------------------------------------------------------------


def test_bag_framework_prepare(tmp_path: Path) -> None:
    """prepare writes the driver + configs + input; a second prepare fails."""

    adapter = BagFrameworkAdapter()
    out = tmp_path / "out"
    result = adapter.prepare(**_spec_kwargs(), output_dir=out)
    assert result.status == "prepared"
    for name in (INPUT_FILE, DRIVER_FILE, BAG_CONFIG_FILE, TECH_CONFIG_FILE, GDS_LAYERS_FILE):
        assert (out / name).is_file()
    input_doc = json.loads((out / INPUT_FILE).read_text(encoding="utf-8"))
    assert BagFrameworkInput(**input_doc).bag_version == BAG_VERSION

    again = adapter.prepare(**_spec_kwargs(), output_dir=out)
    assert again.status == "failed"
    assert "already exists" in again.reason


# --- Live --------------------------------------------------------------------


def test_bag_framework_live(tmp_path: Path) -> None:
    """Run the adapter against the real pinned install, or skip if absent."""

    if not bag_framework_available():
        pytest.skip("BAG Framework 2.0 not installed")
    adapter = BagFrameworkAdapter()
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
    assert quantities["inv_x1_area_um2"] == REAL_INV_X1_AREA_UM2
    assert quantities["inv_x2_area_um2"] == REAL_INV_X2_AREA_UM2
    assert quantities["inv_x1_n_rects"] == REAL_INV_X1_N_RECTS
    assert quantities["inv_x2_n_rects"] == REAL_INV_X2_N_RECTS
    assert quantities["gds_bytes"] == REAL_GDS_BYTES
    # No exact GDS sha assertion here: the GDS carries a timestamp, so a
    # fresh live run has a different sha with identical geometry.
    assert quantities["all_gates_pass"] is True
    comparison = target_comparison(
        quantities["inv_x1_area_um2"],
        REAL_INV_X1_AREA_UM2,
        AREA_TOLERANCE_PCT,
        "inv_x1 area",
    )
    assert comparison is not None
    assert comparison["within_tolerance"] is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity_evidence"] is not None
    assert all(Path(p).is_file() for p in result.artifacts.values())


def test_bag_framework_probe_found_after_install() -> None:
    """With the pinned install present the doctor reports FOUND."""

    if not bag_framework_available():
        pytest.skip("BAG Framework 2.0 not installed")
    targets = load_targets()
    target67 = next(t for t in targets if t.id == 67)
    specs = load_probe_specs()
    probe = probe_target(target67, specs[67])
    assert probe.status == FOUND
    assert probe.path is not None
    assert probe.path.endswith("bin/bag-smoke")
