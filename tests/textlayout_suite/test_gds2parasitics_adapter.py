"""gds2Para typed solver adapter: absent-tool honesty, strip extraction, reference.

The deterministic tests run without gds2Para installed: they exercise
the missing-tool path, the predeclared strip geometry truth, the
run-record parse and gate logic on the retained real results, and
the adapter's prepare path. No fake executables are needed (the
smoke case runs the real ``LayoutAnalyzer`` binary through ``mpirun``,
and the absent path is tested by neutralizing discovery), so no test
here is Windows-only. The live test runs the adapter against the
real pinned gds2Para 0.2 build; it runs whenever the pinned install
is discoverable and skips (never fails) when it is absent (gds2Para
is an external tool installed isolated under
``$HOME/.cache/textlayout-gds2parasitics``, not in any pyproject
extra or ``uv.lock`` -- so the live test skips in every CI test job,
which installs from the lockfile; the isolated install is verified
in ``docs/progress/evidence/<stamp>/``).

NOTE: this adapter covers gds2Para's own capability -- full-wave
electromagnetic parasitic extraction from GDSII (FDTD solve, Z/Y
parameters, Xyce subcircuit output) -- not the rule-based
extraction of #063 Magic, not the LVS of #064 Netgen, not the GDS
generation of #031 gdsfactory, and not the template layout of #067
BAG Framework. The smoke case is one 100 x 10 um metal strip over
the ground plane of upstream's ``singleStrip_100.sim_input``
8-layer stack (port return z corrected to the ground plane bottom,
-0.296 um -- upstream's 0.00 / +1.020 returns can never be located by
the pinned build; see ``gds2parasitics_adapter.SIM_INPUT_TEXT``),
compared against the parallel-plate / sheet-resistance
hand computation. See ``docs/integrations/gds2parasitics.md``.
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

from textlayout.solvers.gds2parasitics_adapter import (
    C_TOTAL_MAX_MULTIPLE,
    C_TOTAL_MIN_MULTIPLE,
    CIR_FILE,
    GDS2PARA_CACHE_DIRNAME,
    GDS2PARA_COMMIT,
    GDS2PARA_ENV_VAR,
    GDS2PARA_TARBALL_BYTES,
    GDS2PARA_TARBALL_SHA256,
    GDS2PARA_VERSION,
    GDS_FILE,
    INPUT_FILE,
    R_SERIES_MAX_REL_ERROR,
    SIM_INPUT_FILE,
    Gds2ParaAdapter,
    Gds2ParaInput,
    assess_gds2parasitics_run,
    build_strip_gds,
    derive_parasitics,
    discover_gds2para,
    gds2para_available,
    gds2para_version,
    hand_dc_resistance_ohm,
    hand_parallel_plate_capacitance_f,
    hand_skin_depth_m,
    parse_cir,
    parse_gds,
    parse_z_parameters,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-04-134010"
RETAINED_RUN = EVIDENCE_DIR / "gds2parasitics_run.json"
RETAINED_READ = EVIDENCE_DIR / "gds2parasitics_gds_read.json"

# --- Real numbers from the pinned run (canonical run, gds2Para 0.2) ---
# Filled after the first live run; the GDS values are already fixed
# (the strip GDS is authored by the adapter and byte-deterministic).
REAL_GDS_SHA256 = "8392c67699918799377b38b9403f505d4b2848ef1a8cca11e545678f546db73a"
REAL_GDS_BYTES = 184
REAL_C_PP_F = 5.902791875200002e-13
REAL_R_DC_OHM = 0.6049606775559588
# --- TO FILL after the live run ---
REAL_C_TOTAL_F = 2.2421517309090816e-13
REAL_R_SERIES_OHM = 0.4371273838325116
REAL_C1G_F = 1.1225505333381729e-13
REAL_C2G_F = 1.1196011975709087e-13
REAL_Z11 = (0.153632, -70.9831)
REAL_Z12 = (-0.0649115, -70.9831)
REAL_Z21 = (-0.0646445, -70.9831)
REAL_Z22 = (0.15394, -70.9831)
REAL_CIR_BYTES = 328
REAL_CIR_SHA256 = "b629acae08bc682953a4942ecd9d013123aabe98f688df17abb08d62817d767d"
REAL_CIR_N_RESISTORS = 3
REAL_CIR_N_CAPACITORS = 2
REAL_CIR_N_INDUCTORS = 1
REAL_STDOUT_BYTES = 8988
REAL_STDOUT_SHA256 = "fd5d942488586462f6299581510df5ada8473fcd6ef8f411a8a163b01013c3b0"
REAL_PEAK_RSS_MB_CANONICAL = 51.30859375
REAL_PEAK_RSS_MB_REPEAT = 136.6796875


def _neutralize_gds2para_discovery(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Remove every ambient gds2Para discovery surface for hermetic tests.

    gds2Para is discovered from ``TEXTLAYOUT_GDS2PARA`` and from the
    repository ``.tools`` tree plus every
    ``$HOME/.cache/textlayout-*`` directory. All are neutralized here:
    the env var is deleted, ``PATH`` points at an empty directory,
    and ``HOME`` points at an empty directory (so no cache root
    exists); ``TEXTLAYOUT_TOOLS_DIR`` is deleted too. The hermetic
    tests below must not depend on a gds2Para install that happens to
    be on the machine running the suite.
    """

    monkeypatch.delenv(GDS2PARA_ENV_VAR, raising=False)
    monkeypatch.delenv("TEXTLAYOUT_TOOLS_DIR", raising=False)
    empty_home = tmp_path / "home"
    empty_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(empty_home))
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty_bin))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``Gds2ParaAdapter.prepare``.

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
        return assess_gds2parasitics_run(record).all_gates_pass is False
    except (ValueError, TypeError):
        return True


# --- Probe spec ------------------------------------------------------------


def test_gds2parasitics_probe_spec() -> None:
    """Spec 68 lists the LayoutAnalyzer executable and the env var."""

    targets = load_targets()
    target68 = next(t for t in targets if t.id == 68)
    assert target68.name == "gds2parasitics"
    specs = load_probe_specs()
    spec68 = specs[68]
    assert spec68.modules == ()
    assert spec68.executables == ("LayoutAnalyzer",)
    assert spec68.env_var == "TEXTLAYOUT_GDS2PARA"


def test_gds2parasitics_probe_missing_before_install(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """With no install present the doctor reports MISSING."""

    _neutralize_gds2para_discovery(monkeypatch, tmp_path)
    targets = load_targets()
    target68 = next(t for t in targets if t.id == 68)
    specs = load_probe_specs()
    probe = probe_target(target68, specs[68])
    assert probe.status == MISSING


# --- Absent-tool honesty ---------------------------------------------------


def test_gds2parasitics_absent_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No install: discover None, unavailable, execute skipped, evidence honest."""

    _neutralize_gds2para_discovery(monkeypatch, tmp_path)
    assert discover_gds2para() is None
    assert gds2para_version() is None
    assert gds2para_available() is False

    adapter = Gds2ParaAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "out")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=60)
    assert result.status == "skipped"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"


# --- Predeclared strip truth -----------------------------------------------


def test_gds2parasitics_hand_computation() -> None:
    """The hand values are the predeclared parallel-plate / sheet numbers."""

    assert GDS2PARA_VERSION == "0.2"
    assert GDS2PARA_COMMIT == "974914e2e6349b9e18eef05642057a8b655efc59"
    assert GDS2PARA_TARBALL_BYTES == 1803702
    assert GDS2PARA_TARBALL_SHA256 == (
        "3afdd8f40413e9f4bc6473736bfee7d81919ab27a6ba9212f905b8b3a46fbb59"
    )
    assert GDS2PARA_CACHE_DIRNAME == "textlayout-gds2parasitics"

    # eps0 * 8.0 * (100 um * 10 um) / 0.12 um, left-to-right order.
    # Full-precision literals: the rounded 6-digit forms are outside a
    # 1e-9 relative tolerance of the exact hand values (#055 ulp lesson).
    assert hand_parallel_plate_capacitance_f() == pytest.approx(REAL_C_PP_F)
    assert hand_parallel_plate_capacitance_f() == pytest.approx(
        5.902791875200002e-13, rel=1e-9
    )
    # 100 um / (5.8e7 S/m * 10 um * 0.285 um).
    assert hand_dc_resistance_ohm() == pytest.approx(REAL_R_DC_OHM)
    assert hand_dc_resistance_ohm() == pytest.approx(0.6049606775559588, rel=1e-9)
    # Quasi-static at 10 GHz: skin depth exceeds the metal thickness.
    assert hand_skin_depth_m(10e9) == pytest.approx(0.661e-6, rel=1e-3)
    assert hand_skin_depth_m(10e9) > 0.285e-6
    assert C_TOTAL_MIN_MULTIPLE == 0.2
    assert C_TOTAL_MAX_MULTIPLE == 3.0
    assert R_SERIES_MAX_REL_ERROR == 0.5


def test_gds2parasitics_strip_gds_round_trip() -> None:
    """The authored strip GDS is byte-deterministic and re-reads exactly."""

    gds = build_strip_gds()
    assert len(gds) == REAL_GDS_BYTES
    import hashlib

    assert hashlib.sha256(gds).hexdigest() == REAL_GDS_SHA256
    assert build_strip_gds() == gds
    parsed = parse_gds(gds)
    assert parsed.cell_names == ("singleStrip",)
    assert parsed.boundary_count == 1
    assert len(parsed.elements) == 1
    assert parsed.elements[0].kind == "BOUNDARY"
    assert parsed.elements[0].layer == 1
    assert parsed.elements[0].bbox_um == (150.0, 0.0, 160.0, 100.0)
    assert parsed.total_area_um2 == pytest.approx(1000.0)
    assert parsed.user_unit_m == pytest.approx(1e-6)
    assert parsed.dbu_m == pytest.approx(1e-9)


def test_gds2parasitics_z_parse_and_derive() -> None:
    """The Z parse + Y inversion recovers a self-consistent pi-model."""

    f0 = 10e9
    omega = 2.0 * math.pi * f0
    c1 = c2 = 0.295e-12
    r = 0.605
    inductance = 0.1e-9
    zs = complex(r, omega * inductance)
    y11 = 1 / zs + 1j * omega * c1
    y12 = -1 / zs
    y21 = -1 / zs
    y22 = 1 / zs + 1j * omega * c2
    det = y11 * y22 - y12 * y21
    z11 = y22 / det
    z12 = -y12 / det
    z21 = -y21 / det
    z22 = y11 / det

    def fmt(z: complex) -> str:
        return f"({z.real:.6e},{z.imag:.6e})"

    stdout = (
        "Z-parameters at frequency 10000000000 Hz:\n"
        f"{fmt(z11)} {fmt(z12)} \n"
        f"{fmt(z21)} {fmt(z22)} \n"
    )
    blocks = parse_z_parameters(stdout)
    assert sorted(blocks) == [10e9]
    derived = derive_parasitics(*blocks[10e9], 10e9)
    # Limited by the solver's 6-significant-digit stdout print.
    assert derived["c1g_f"] == pytest.approx(c1, rel=1e-6)
    assert derived["c2g_f"] == pytest.approx(c2, rel=1e-6)
    assert derived["r_series_ohm"] == pytest.approx(r, rel=1e-6)
    assert derived["l_series_h"] == pytest.approx(inductance, rel=1e-6)


def test_gds2parasitics_cir_parse() -> None:
    """The .cir parser reads subcircuit, ports, R/C/L elements."""

    cir = parse_cir(
        "* File: strip.cir\n"
        "* Design: singleStrip\n"
        ".subckt singleStrip near far\n"
        "C1 near 0 2.95e-13\n"
        "C2 far 0 2.95e-13\n"
        "R1 near far 0.605\n"
        ".ends\n"
    )
    assert cir.design == "singleStrip"
    assert cir.ports == ("near", "far")
    assert len(cir.resistors) == 1
    assert len(cir.capacitors) == 2
    assert cir.resistors[0].value == pytest.approx(0.605)


def test_gds2parasitics_retained_record_numbers() -> None:
    """The retained canonical run record carries the real numbers."""

    record = _retained_record()
    assert record["gds2para_version"] == GDS2PARA_VERSION
    assert record["gds_bytes"] == REAL_GDS_BYTES
    assert record["gds_sha256"] == REAL_GDS_SHA256
    assert record["all_gates_pass"] is True
    assert record["c_pp_f"] == pytest.approx(REAL_C_PP_F)
    assert record["r_dc_ohm"] == pytest.approx(REAL_R_DC_OHM)
    assert record["c_total_f"] == pytest.approx(REAL_C_TOTAL_F)
    assert record["r_series_ohm"] == pytest.approx(REAL_R_SERIES_OHM)
    assert record["results"]["c1g_f"] == pytest.approx(REAL_C1G_F)
    assert record["results"]["c2g_f"] == pytest.approx(REAL_C2G_F)
    assert record["results"]["z11_real_ohm"] == pytest.approx(REAL_Z11[0])
    assert record["results"]["z11_imag_ohm"] == pytest.approx(REAL_Z11[1])
    assert record["results"]["z12_real_ohm"] == pytest.approx(REAL_Z12[0])
    assert record["results"]["z12_imag_ohm"] == pytest.approx(REAL_Z12[1])
    assert record["results"]["z21_real_ohm"] == pytest.approx(REAL_Z21[0])
    assert record["results"]["z21_imag_ohm"] == pytest.approx(REAL_Z21[1])
    assert record["results"]["z22_real_ohm"] == pytest.approx(REAL_Z22[0])
    assert record["results"]["z22_imag_ohm"] == pytest.approx(REAL_Z22[1])
    assert record["results"]["z_freqs_hz"] == [1e10, 2e10, 3e10, 4e10, 5e10]
    assert record["results"]["cir_design"] == "singleStrip"
    assert record["results"]["cir_ports"] == ["near", "far"]
    assert record["results"]["cir_n_resistors"] == REAL_CIR_N_RESISTORS
    assert record["results"]["cir_n_capacitors"] == REAL_CIR_N_CAPACITORS
    assert record["results"]["cir_n_inductors"] == REAL_CIR_N_INDUCTORS
    assert record["cir_bytes"] == REAL_CIR_BYTES
    assert record["cir_sha256"] == REAL_CIR_SHA256
    assert record["stdout_bytes"] == REAL_STDOUT_BYTES
    assert record["stdout_sha256"] == REAL_STDOUT_SHA256
    assert record["results"]["inv_cells"] == ["via", "inv1"]
    assert record["results"]["inv_boundary_count"] == 62
    assert record["results"]["inv_path_count"] == 10
    assert record["results"]["inv_sref_count"] == 2
    assert len(record["gate_results"]) == 17
    assert all(record["gate_results"].values())


def test_gds2parasitics_assess_retained_record() -> None:
    """The retained run record assesses pass; tampered records fail."""

    record = _retained_record()
    assessed = assess_gds2parasitics_run(record)
    assert assessed.all_gates_pass is True
    assert assessed.record_schema == "textlayout.gds2parasitics-probe-run.v1"

    tampered = copy.deepcopy(record)
    tampered["c_total_f"] *= 2.0
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["r_series_ohm"] *= 2.0
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["results"]["z12_real_ohm"] *= 2.0
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["c_pp_f"] *= 2.0
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["gate_results"]["c_total_in_fringing_band"] = False
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["gds2para_version"] = "0.3"
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["gds_bytes"] = 0
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["results"]["inv_boundary_count"] = 61
    assert _assess_fails(tampered)

    tampered = copy.deepcopy(record)
    tampered["results"]["cir_n_resistors"] = 0
    assert _assess_fails(tampered)


# --- Prepare -----------------------------------------------------------------


def test_gds2parasitics_prepare(tmp_path: Path) -> None:
    """prepare writes the input + GDS + sim_input; a second prepare fails."""

    adapter = Gds2ParaAdapter()
    out = tmp_path / "out"
    result = adapter.prepare(**_spec_kwargs(), output_dir=out)
    assert result.status == "prepared"
    for name in (INPUT_FILE, GDS_FILE, SIM_INPUT_FILE, CIR_FILE):
        assert (out / name).is_file()
    assert (out / GDS_FILE).read_bytes() == build_strip_gds()
    input_doc = json.loads((out / INPUT_FILE).read_text(encoding="utf-8"))
    assert Gds2ParaInput(**input_doc).gds2para_version == GDS2PARA_VERSION
    assert Gds2ParaInput(**input_doc).expected_c_pp_f == pytest.approx(REAL_C_PP_F)
    assert Gds2ParaInput(**input_doc).expected_r_dc_ohm == pytest.approx(REAL_R_DC_OHM)

    again = adapter.prepare(**_spec_kwargs(), output_dir=out)
    assert again.status == "failed"
    assert "already exists" in again.reason


# --- Live --------------------------------------------------------------------


def test_gds2parasitics_live(tmp_path: Path) -> None:
    """Run the adapter against the real pinned install, or skip if absent."""

    if not gds2para_available():
        pytest.skip("gds2Para 0.2 not installed")
    adapter = Gds2ParaAdapter()
    out = tmp_path / "live"
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=out)
    assert prepared.status == "prepared"
    result = adapter.run(prepared, timeout_seconds=1200)
    assert isinstance(result, SimulationResult)
    assert result.status == "executed"
    assert result.return_code == 0
    assert result.readiness_level == 4
    assert adapter.verify(result) is True
    quantities = result.extracted_quantities
    assert quantities["c_total_f"] == pytest.approx(REAL_C_TOTAL_F)
    assert quantities["r_series_ohm"] == pytest.approx(REAL_R_SERIES_OHM)
    assert quantities["c_pp_f"] == pytest.approx(REAL_C_PP_F)
    assert quantities["r_dc_ohm"] == pytest.approx(REAL_R_DC_OHM)
    assert quantities["gds_bytes"] == REAL_GDS_BYTES
    assert quantities["gds_sha256"] == REAL_GDS_SHA256
    assert quantities["all_gates_pass"] is True
    comparison = target_comparison(
        quantities["c_total_f"],
        REAL_C_PP_F,
        200.0,
        "C_total vs parallel-plate hand value",
    )
    assert comparison is not None
    assert comparison["within_tolerance"] is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity_evidence"] is not None
    assert all(Path(p).is_file() for p in result.artifacts.values())


def test_gds2parasitics_probe_found_after_install() -> None:
    """With the pinned install present the doctor reports FOUND."""

    if not gds2para_available():
        pytest.skip("gds2Para 0.2 not installed")
    targets = load_targets()
    target68 = next(t for t in targets if t.id == 68)
    specs = load_probe_specs()
    probe = probe_target(target68, specs[68])
    assert probe.status == FOUND
    assert probe.path is not None
    assert probe.path.endswith("bin/LayoutAnalyzer")
