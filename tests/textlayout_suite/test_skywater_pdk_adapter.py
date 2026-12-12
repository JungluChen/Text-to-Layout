"""SkyWater SKY130 PDK typed adapter: honesty, parsers, retained record.

Deterministic tests run without the PDK installed: missing-tool path,
LEF/tech-LEF/Liberty-JSON parsers on retained real excerpts, and the
run-record gate recomputation on the retained canonical record.  The
live test runs against the real pinned data slice whenever it is
discoverable and skips (never fails) when absent -- the PDK data is
installed isolated under ``$HOME/.cache/textlayout-skywater-pdk``,
not in any pyproject extra, so it skips in CI; the isolated install
is verified in ``docs/progress/evidence/2026-12-12-121059/``.

Scope: four ``sky130_fd_sc_hd`` drive-1 cells cross-checked across
LEF, Liberty JSON (tt/25 C/1.80 V) and the tech LEF.  See
``docs/integrations/skywater-pdk.md``.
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

from textlayout.solvers.skywater_pdk_adapter import (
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
    SkyWaterPdkAdapter,
    assess_skywater_pdk_run,
    default_input,
    discover_pdk,
    gate_results_for,
    parse_lef_macro,
    parse_liberty_json,
    parse_tech_lef,
    pdk_available,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-12-121059"
RETAINED_RUN = EVIDENCE_DIR / "skywater_pdk_run.json"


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


def test_skywater_pdk_probe_spec() -> None:
    spec = load_probe_specs()[69]
    assert spec.modules == ()
    assert spec.executables == (LAUNCHER_NAME,)
    assert spec.env_var == PDK_ENV_VAR
    assert "sky130_fd_sc_hd" in (spec.note or "")


def test_skywater_pdk_probe_missing_before_install(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _neutralize(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 69)
    assert target.name == "SkyWater PDK"
    assert target.pillar == 7
    probe = probe_target(target, load_probe_specs()[69])
    assert probe.status == MISSING
    assert probe.path is None


def test_skywater_pdk_absent_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _neutralize(monkeypatch, tmp_path)
    assert discover_pdk() is None
    assert pdk_available() is False
    adapter = SkyWaterPdkAdapter()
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

INV_LEF = """VERSION 5.5 ;
MACRO sky130_fd_sc_hd__inv_1
  CLASS CORE ;
  SIZE  1.380000 BY  2.720000 ;
  SITE unithd ;
  PIN A
    DIRECTION INPUT ;
    USE SIGNAL ;
    PORT
      LAYER li1 ;
        RECT 0.320000 1.075000 0.650000 1.315000 ;
    END
  END A
  PIN Y
    DIRECTION OUTPUT ;
    USE SIGNAL ;
    PORT
      LAYER li1 ;
        RECT 0.720000 0.255000 1.050000 0.885000 ;
    END
  END Y
  PIN VGND
    DIRECTION INOUT ;
    USE GROUND ;
  END VGND
  PIN VPWR
    DIRECTION INOUT ;
    USE POWER ;
  END VPWR
END sky130_fd_sc_hd__inv_1
END LIBRARY
"""

DFXTP_CLK_LEF = """MACRO sky130_fd_sc_hd__dfxtp_1
  SIZE  7.360000 BY  2.720000 ;
  SITE unithd ;
  PIN CLK
    DIRECTION INPUT ;
    USE CLOCK ;
    PORT
      LAYER li1 ;
        RECT 1.000000 1.000000 1.200000 1.200000 ;
    END
  END CLK
END sky130_fd_sc_hd__dfxtp_1
"""

TECH_LEF = """SITE unithd
  CLASS CORE ;
  SIZE 0.46 BY 2.72 ;
END unithd
LAYER met1
  TYPE ROUTING ;
  PITCH 0.34 ;
  WIDTH 0.14 ;
END met1
LAYER mcon
  TYPE CUT ;
  WIDTH 0.17 ;
  SPACING 0.19 ;
END mcon
"""


def test_skywater_pdk_parse_lef_macro() -> None:
    macro = parse_lef_macro(INV_LEF)
    assert macro.name == "sky130_fd_sc_hd__inv_1"
    assert (macro.width_um, macro.height_um) == (1.38, 2.72)
    assert macro.area_um2 == 3.7536
    assert macro.site == "unithd"
    assert macro.signal_pins == ("A", "Y")
    assert macro.power_pins == ("VGND", "VPWR")
    assert macro.signal_rects_inside is True


def test_skywater_pdk_parse_lef_clock_pin_is_signal() -> None:
    macro = parse_lef_macro(DFXTP_CLK_LEF)
    assert macro.signal_pins == ("CLK",)


def test_skywater_pdk_parse_tech_lef() -> None:
    site, routing = parse_tech_lef(TECH_LEF)
    assert site == EXPECTED_SITE_UM
    assert routing == {"met1": (0.14, 0.34)}


def test_skywater_pdk_parse_liberty_json() -> None:
    text = json.dumps(
        {
            "area": 3.7536,
            "pin,A": {"direction": "input"},
            "pin,Y": {"direction": "output"},
            "pg_pin,VGND": {"pg_type": "primary_ground"},
            "pg_pin,VPWR": {"pg_type": "primary_power"},
        }
    )
    area, signal, pg = parse_liberty_json(text)
    assert area == 3.7536
    assert signal == ("A", "Y")
    assert pg == ("VGND", "VPWR")


def test_skywater_pdk_expected_truth_is_consistent() -> None:
    for expected in EXPECTED_CELLS.values():
        width, height = expected["size_um"]
        assert width * height == expected["liberty_area_um2"]
        assert height == EXPECTED_SITE_UM[1]
        assert width / EXPECTED_SITE_UM[0] == pytest.approx(expected["site_units"])
    for width, pitch in EXPECTED_ROUTING.values():
        assert pitch > width


# --- Retained record ------------------------------------------------------------


def test_skywater_pdk_retained_record_numbers() -> None:
    record = _retained_record()
    assert record["upstream_commit"] == UPSTREAM_COMMIT
    assert record["library_commit"] == LIBRARY_COMMIT
    assert record["all_gates_pass"] is True
    assert all(record["gate_results"].values())
    assert len(record["gate_results"]) == 10
    results = record["results"]
    assert results["lef_total_area_um2"] == 33.7824
    assert results["liberty_total_area_um2"] == 33.7824
    assert results["worst_area_rel_err"] == 0.0
    assert results["site_um"] == list(EXPECTED_SITE_UM)
    assert results["file_sha256"] == FILE_SHA256
    for name, expected in EXPECTED_CELLS.items():
        cell = results["cells"][name]
        assert cell["size_um"] == expected["size_um"]
        assert cell["liberty_area_um2"] == expected["liberty_area_um2"]
        assert cell["lef_signal_pins"] == expected["signal_pins"]
        assert cell["area_rel_err"] == 0.0


def test_skywater_pdk_assess_retained_record() -> None:
    assessment = assess_skywater_pdk_run(_retained_record())
    assert assessment.all_gates_pass is True
    adapter = SkyWaterPdkAdapter()
    assert adapter.parse(RETAINED_RUN).all_gates_pass is True


def test_skywater_pdk_assess_rejects_tampered_record() -> None:
    record = copy.deepcopy(_retained_record())
    record["results"]["cells"]["sky130_fd_sc_hd__inv_1"]["liberty_area_um2"] = 9.9
    with pytest.raises(ValueError, match="gates do not recompute"):
        assess_skywater_pdk_run(record)


def test_skywater_pdk_gates_recompute_from_numbers() -> None:
    record = _retained_record()
    results = record["results"]
    gates = gate_results_for(
        results["cells"], results["site_um"], results["routing"], results["file_sha256"]
    )
    assert gates == record["gate_results"]


def test_skywater_pdk_prepare(tmp_path: Path) -> None:
    adapter = SkyWaterPdkAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    assert prepared.status == "prepared"
    payload = json.loads((tmp_path / "out" / "skywater_pdk_input.json").read_text())
    assert payload["upstream_commit"] == UPSTREAM_COMMIT
    assert payload["library_commit"] == LIBRARY_COMMIT
    assert default_input().cells == list(EXPECTED_CELLS)
    again = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    assert again.status == "failed"


def test_skywater_pdk_pins() -> None:
    assert len(UPSTREAM_COMMIT) == 40
    assert len(LIBRARY_COMMIT) == 40
    assert SUPERPROJECT_TARBALL_BYTES == 2462950
    assert LIBRARY_TARBALL_BYTES == 81763296
    assert len(SUPERPROJECT_TARBALL_SHA256) == 64
    assert len(LIBRARY_TARBALL_SHA256) == 64
    assert len(FILE_SHA256) == 9


# --- Live (skips when the isolated install is absent) ---------------------------


def test_skywater_pdk_live(tmp_path: Path) -> None:
    if not pdk_available():
        pytest.skip("skywater-pdk data slice not installed (isolated prefix)")
    adapter = SkyWaterPdkAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    result = adapter.run(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["lef_total_area_um2"] == 33.7824
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assert adapter.parse(tmp_path / "out").all_gates_pass is True


def test_skywater_pdk_probe_found_after_install() -> None:
    if not pdk_available():
        pytest.skip("skywater-pdk data slice not installed (isolated prefix)")
    target = next(t for t in load_targets() if t.id == 69)
    probe = probe_target(target, load_probe_specs()[69])
    assert probe.status == FOUND
    assert probe.path is not None


def test_skywater_pdk_assess_rejects_nonfinite_area() -> None:
    record = copy.deepcopy(_retained_record())
    record["results"]["cells"]["sky130_fd_sc_hd__inv_1"]["lef_area_um2"] = "NaN"
    with pytest.raises(ValueError, match="gates do not recompute"):
        assess_skywater_pdk_run(record)


def test_skywater_pdk_verify_reassesses_retained_record(tmp_path: Path) -> None:
    from textlayout.simulation.models import SimulationResult, target_comparison

    record = copy.deepcopy(_retained_record())
    record["results"]["cells"]["sky130_fd_sc_hd__inv_1"]["liberty_area_um2"] = 9.9
    corrupted = tmp_path / "skywater_pdk_run.json"
    corrupted.write_text(json.dumps(record), encoding="utf-8")
    result = SimulationResult(
        status="executed",
        solver=PDK_NAME,
        readiness_level=4,
        reason="corrupted-record regression",
        output_dir=tmp_path,
        artifacts={"run_record": str(corrupted)},
        extracted_quantities={"all_gates_pass": True, "lef_total_area_um2": 33.7824},
        target_comparison=target_comparison(33.7824, 33.7824, 1e-7, "area"),
    )
    adapter = SkyWaterPdkAdapter()
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_skywater_pdk_assess_rejects_structurally_corrupted_record() -> None:
    record = copy.deepcopy(_retained_record())
    del record["results"]["cells"]["sky130_fd_sc_hd__inv_1"]["lef_area_um2"]
    with pytest.raises(ValueError, match="gates do not recompute"):
        assess_skywater_pdk_run(record)
