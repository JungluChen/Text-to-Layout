"""GF180MCU PDK typed adapter: honesty, parsers, retained record.

Deterministic tests run without the PDK installed: missing-tool path,
LEF/tech-LEF/Liberty-JSON parsers on retained real excerpts, and the
run-record gate recomputation on the retained canonical record.  The
live test runs against the real pinned data slice whenever it is
discoverable and skips (never fails) when absent -- the PDK data is
installed isolated under ``$HOME/.cache/textlayout-gf180mcu-pdk``,
not in any pyproject extra, so it skips in CI; the isolated install
is verified in ``docs/progress/evidence/2026-12-12-122424/``.

Scope: four ``gf180mcu_fd_sc_mcu7t5v0`` drive-1 cells cross-checked
across LEF, Liberty JSON (tt/25 C/5.00 V) and the 5LM_1TM_9K tech
LEF.  See ``docs/integrations/gf180mcu-pdk.md``.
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

from textlayout.solvers.gf180mcu_pdk_adapter import (
    EXPECTED_CELLS,
    EXPECTED_ROUTING,
    EXPECTED_SITE_UM,
    FILE_SHA256,
    LAUNCHER_NAME,
    LIBRARY_COMMIT,
    LIBRARY_TARBALL_BYTES,
    LIBRARY_TARBALL_SHA256,
    PDK_ENV_VAR,
    PDK_NAME,
    SUPERPROJECT_TARBALL_BYTES,
    SUPERPROJECT_TARBALL_SHA256,
    UPSTREAM_COMMIT,
    Gf180mcuPdkAdapter,
    assess_gf180mcu_pdk_run,
    default_input,
    discover_pdk,
    gate_results_for,
    parse_lef_macro,
    parse_liberty_json,
    parse_tech_lef,
    pdk_available,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-12-122424"
RETAINED_RUN = EVIDENCE_DIR / "gf180mcu_pdk_run.json"


def _neutralize(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv(PDK_ENV_VAR, raising=False)
    monkeypatch.delenv("TEXTLAYOUT_TOOLS_DIR", raising=False)
    empty_home = tmp_path / "home"
    empty_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(empty_home))
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty_bin))


class _SpecKwargs(TypedDict):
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
    record: dict[str, Any] = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    return record


# --- Probe spec / absent path -------------------------------------------------


def test_gf180mcu_pdk_probe_spec() -> None:
    spec = load_probe_specs()[70]
    assert spec.modules == ()
    assert spec.executables == (LAUNCHER_NAME,)
    assert spec.env_var == PDK_ENV_VAR
    assert "gf180mcu_fd_sc_mcu7t5v0" in (spec.note or "")


def test_gf180mcu_pdk_probe_missing_before_install(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _neutralize(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 70)
    assert target.name == "GF180MCU PDK"
    assert target.pillar == 7
    probe = probe_target(target, load_probe_specs()[70])
    assert probe.status == MISSING
    assert probe.path is None


def test_gf180mcu_pdk_absent_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _neutralize(monkeypatch, tmp_path)
    assert discover_pdk() is None
    assert pdk_available() is False
    adapter = Gf180mcuPdkAdapter()
    assert adapter.name == PDK_NAME
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert "not installed" in result.reason
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["quantity_evidence"] is None
    assert adapter.verify(result) is False


# --- Parsers on retained real excerpts -----------------------------------------

INV_LEF = """MACRO gf180mcu_fd_sc_mcu7t5v0__inv_1
  CLASS core ;
  SITE GF018hv5v_mcu_sc7 ;
  SIZE 2.24 BY 3.92 ;
  PIN I
    DIRECTION INPUT ;
    PORT
      LAYER Metal1 ;
        POLYGON 0.71 1.2 1.035 1.2 1.035 2.2 0.71 2.2  ;
    END
  END I
  PIN ZN
    DIRECTION OUTPUT ;
    PORT
      LAYER Metal1 ;
        POLYGON 1.265 0.53 1.595 0.53 1.595 3.39 1.265 3.39  ;
    END
  END ZN
  PIN VDD
    DIRECTION INOUT ;
    USE power ;
  END VDD
  PIN VSS
    DIRECTION INOUT ;
    USE ground ;
  END VSS
END gf180mcu_fd_sc_mcu7t5v0__inv_1
"""

DFFQ_CLK_LEF = """MACRO gf180mcu_fd_sc_mcu7t5v0__dffq_1
  SITE GF018hv5v_mcu_sc7 ;
  SIZE 16.24 BY 3.92 ;
  PIN CLK
    DIRECTION INPUT ;
    USE clock ;
    PORT
      LAYER Metal1 ;
        POLYGON 1.0 1.0 1.2 1.0 1.2 1.2 1.0 1.2  ;
    END
  END CLK
END gf180mcu_fd_sc_mcu7t5v0__dffq_1
"""

TECH_LEF = """SITE GF018hv5v_mcu_sc7
  CLASS core ;
  SIZE 0.56 BY 3.92 ;
END GF018hv5v_mcu_sc7
LAYER Metal1
    TYPE ROUTING ;
    DIRECTION HORIZONTAL ;
    PITCH 0.56 ;
    WIDTH 0.230 ;
END Metal1
LAYER Via1
  TYPE CUT ;
  WIDTH   0.26 ;
END Via1
"""


def test_gf180mcu_pdk_parse_lef_macro() -> None:
    macro = parse_lef_macro(INV_LEF)
    assert macro.name == "gf180mcu_fd_sc_mcu7t5v0__inv_1"
    assert (macro.width_um, macro.height_um) == (2.24, 3.92)
    assert macro.area_um2 == pytest.approx(8.7808)
    assert macro.site == "GF018hv5v_mcu_sc7"
    assert macro.signal_pins == ("I", "ZN")
    assert macro.power_pins == ("VDD", "VSS")
    assert macro.signal_polygons_inside is True


def test_gf180mcu_pdk_parse_lef_clock_pin_is_signal() -> None:
    macro = parse_lef_macro(DFFQ_CLK_LEF)
    assert macro.signal_pins == ("CLK",)


def test_gf180mcu_pdk_parse_tech_lef() -> None:
    site, routing = parse_tech_lef(TECH_LEF)
    assert site == EXPECTED_SITE_UM
    assert routing == {"Metal1": (0.23, 0.56)}


def test_gf180mcu_pdk_parse_liberty_json() -> None:
    text = json.dumps(
        {
            "cell gf180mcu_fd_sc_mcu7t5v0__inv_1": {
                "area": "8.780800",
                "pin I": {"direction": "input"},
                "pin ZN": {"direction": "output"},
                "pg_pin VDD": {"pg_type": "primary_power"},
                "pg_pin VSS": {"pg_type": "primary_ground"},
            }
        }
    )
    area, signal, pg = parse_liberty_json(text)
    assert area == 8.7808
    assert signal == ("I", "ZN")
    assert pg == ("VDD", "VSS")


def test_gf180mcu_pdk_expected_truth_is_consistent() -> None:
    for expected in EXPECTED_CELLS.values():
        width, height = expected["size_um"]
        assert width * height == pytest.approx(expected["liberty_area_um2"])
        assert height == EXPECTED_SITE_UM[1]
        assert width / EXPECTED_SITE_UM[0] == pytest.approx(expected["site_units"])
    for width, pitch in EXPECTED_ROUTING.values():
        assert pitch > width


# --- Retained record ------------------------------------------------------------


def test_gf180mcu_pdk_retained_record_numbers() -> None:
    record = _retained_record()
    assert record["upstream_commit"] == UPSTREAM_COMMIT
    assert record["library_commit"] == LIBRARY_COMMIT
    assert record["all_gates_pass"] is True
    assert all(record["gate_results"].values())
    assert len(record["gate_results"]) == 10
    results = record["results"]
    assert results["lef_total_area_um2"] == pytest.approx(100.9792)
    assert results["liberty_total_area_um2"] == 100.9792
    assert results["worst_area_rel_err"] == pytest.approx(2.023001138165373e-16)
    assert results["site_um"] == list(EXPECTED_SITE_UM)
    assert results["file_sha256"] == FILE_SHA256
    for name, expected in EXPECTED_CELLS.items():
        cell = results["cells"][name]
        assert cell["size_um"] == expected["size_um"]
        assert cell["liberty_area_um2"] == expected["liberty_area_um2"]
        assert cell["lef_signal_pins"] == expected["signal_pins"]
        assert abs(cell["area_rel_err"]) <= 1e-9


def test_gf180mcu_pdk_assess_retained_record() -> None:
    assessment = assess_gf180mcu_pdk_run(_retained_record())
    assert assessment.all_gates_pass is True
    adapter = Gf180mcuPdkAdapter()
    assert adapter.parse(RETAINED_RUN).all_gates_pass is True


def test_gf180mcu_pdk_assess_rejects_tampered_record() -> None:
    record = copy.deepcopy(_retained_record())
    record["results"]["cells"]["gf180mcu_fd_sc_mcu7t5v0__inv_1"]["liberty_area_um2"] = 9.9
    with pytest.raises(ValueError, match="gates do not recompute"):
        assess_gf180mcu_pdk_run(record)


def test_gf180mcu_pdk_gates_recompute_from_numbers() -> None:
    record = _retained_record()
    results = record["results"]
    gates = gate_results_for(
        results["cells"], results["site_um"], results["routing"], results["file_sha256"]
    )
    assert gates == record["gate_results"]


def test_gf180mcu_pdk_prepare(tmp_path: Path) -> None:
    adapter = Gf180mcuPdkAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    assert prepared.status == "prepared"
    payload = json.loads((tmp_path / "out" / "gf180mcu_pdk_input.json").read_text())
    assert payload["upstream_commit"] == UPSTREAM_COMMIT
    assert payload["library_commit"] == LIBRARY_COMMIT
    assert default_input().cells == list(EXPECTED_CELLS)
    again = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    assert again.status == "failed"


def test_gf180mcu_pdk_pins() -> None:
    assert len(UPSTREAM_COMMIT) == 40
    assert len(LIBRARY_COMMIT) == 40
    assert SUPERPROJECT_TARBALL_BYTES == 33303486
    assert LIBRARY_TARBALL_BYTES == 130143548
    assert len(SUPERPROJECT_TARBALL_SHA256) == 64
    assert len(LIBRARY_TARBALL_SHA256) == 64
    assert len(FILE_SHA256) == 9


# --- Live (skips when the isolated install is absent) ---------------------------


def test_gf180mcu_pdk_live(tmp_path: Path) -> None:
    if not pdk_available():
        pytest.skip("gf180mcu-pdk data slice not installed (isolated prefix)")
    adapter = Gf180mcuPdkAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    result = adapter.run(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["lef_total_area_um2"] == pytest.approx(100.9792)
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assert adapter.parse(tmp_path / "out").all_gates_pass is True


def test_gf180mcu_pdk_probe_found_after_install() -> None:
    if not pdk_available():
        pytest.skip("gf180mcu-pdk data slice not installed (isolated prefix)")
    target = next(t for t in load_targets() if t.id == 70)
    probe = probe_target(target, load_probe_specs()[70])
    assert probe.status == FOUND
    assert probe.path is not None


def test_gf180mcu_pdk_assess_rejects_nonfinite_area() -> None:
    record = copy.deepcopy(_retained_record())
    record["results"]["cells"]["gf180mcu_fd_sc_mcu7t5v0__inv_1"]["lef_area_um2"] = "NaN"
    with pytest.raises(ValueError, match="gates do not recompute"):
        assess_gf180mcu_pdk_run(record)


def test_gf180mcu_pdk_verify_reassesses_retained_record(tmp_path: Path) -> None:
    from textlayout.simulation.models import SimulationResult, target_comparison

    record = copy.deepcopy(_retained_record())
    record["results"]["cells"]["gf180mcu_fd_sc_mcu7t5v0__inv_1"]["liberty_area_um2"] = 9.9
    corrupted = tmp_path / "gf180mcu_pdk_run.json"
    corrupted.write_text(json.dumps(record), encoding="utf-8")
    result = SimulationResult(
        status="executed",
        solver=PDK_NAME,
        readiness_level=4,
        reason="corrupted-record regression",
        output_dir=tmp_path,
        artifacts={"run_record": str(corrupted)},
        extracted_quantities={"all_gates_pass": True, "lef_total_area_um2": 100.9792},
        target_comparison=target_comparison(100.9792, 100.9792, 1e-7, "area"),
    )
    adapter = Gf180mcuPdkAdapter()
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_gf180mcu_pdk_assess_rejects_structurally_corrupted_record() -> None:
    record = copy.deepcopy(_retained_record())
    del record["results"]["cells"]["gf180mcu_fd_sc_mcu7t5v0__inv_1"]["lef_area_um2"]
    with pytest.raises(ValueError, match="gates do not recompute"):
        assess_gf180mcu_pdk_run(record)
