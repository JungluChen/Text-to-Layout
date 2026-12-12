"""Resonator openEMS timestep method (CFL / Rennings_1).

Regression test for the 05 quarter-wave resonator divergence (GitHub
Actions run 46993010554): openEMS 0.0.35's default timestep method
(Rennings_2 / Var3) computed dt = 3.9063e-15 s on the graded 05 mesh,
1.42% above the vacuum CFL limit (3.8517e-15 s for the smallest 2x2x2 um^3
air cells at the lumped ports), and the Yee update blew up exponentially
(energy inf at step 885,195 of 1,500,000). Setting TimeStepMethod="1"
(CFL / Rennings_1) gives dt = 3.3356e-15 s (Courant number S = 0.866) on
the same mesh.

The static tests pin the attribute in the generator and in the committed
model. The dynamic test measures the actual dt with the openEMS binary on
a 10-step probe of the committed model and asserts dt <= 0.9 * vacuum CFL;
it skips where no binary is discoverable (CI has none), and the measured
value (3.3356e-15 s = 0.866 * CFL) is recorded in the run evidence.

Boundary condition (MUR, not PML_8): with the timestep inside CFL the
full-PML run still diverged (run 47017208585, 1.404e-4/step), a PEC-all
run was stable (run 47035550746), PML_8 on a single air-only face
diverged even faster (run 47036519014, 4.19e-4/step from ~70k steps),
and a MUR-all run was stable for the full 400k steps with clean ports
(run 47038647998). The static tests below pin MUR in the generator
(resonator path) and in the committed model.

Mesh resolution (H2, DIAGNOSIS.md §5): the CPW cross-section was
unresolved in X — the 10 µm centre strip spanned 0.52 mesh cells and
there were no mesh lines at ±5 / ±11 / ±61 µm — so the effective strip
simulated as ~19 µm and Z0/f0 were wrong even on a stable run. The
generator now anchors the mesh on every metal polygon edge (X = ±5 /
±11 / ±61 µm; Y = 0 / 10 / 4866.4652 / 4916.4652 / 4918.4652 /
4922.4652 / 4988.4652 µm for the 05 geometry). The strip is now truly
10 µm, so Z0/f0 move and must be re-validated against the analytic
values (Z0 ≈ 50.04 Ω, f0 = 6 GHz) on the full run — do not expect the
old numbers. The tests below pin the edge lines and the ≥ 2 µm minimum
cell; the full-run verdict belongs to the GH run, not to these tests.

Note: the full 1.5M-step MUR run (47043950084, main 816391d8) still
diverged from ~600k steps (+5.58e-5/step, R²=0.9995), so MUR only
delays the instability — PML-as-sole-cause is falsified and the mesh
(H2) is the next suspect. 05 stays SIMULATION_INVALID until a full run
passes gates (b)–(e).
"""

from __future__ import annotations

import math
import os
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from textlayout.generators.resonator import QuarterWaveResonatorGenerator
from textlayout.models import LayerInfo, Technology
from textlayout.schemas.dsl import LayoutSpec, QuarterWaveResonatorSpec
from textlayout.simulation.open_source import (
    _bridge_short_intervals,
    _metal_edge_lines,
    _render_openems_octave,
)
from textlayout.simulation.runners import discover_openems_stack

ROOT = Path(__file__).resolve().parents[2]

#: The 05 showcase spec, verbatim from examples/showcase/05.../layout.json.
RESONATOR_05_SPEC = LayoutSpec(
    component="QuarterWaveResonator",
    technology="generic_2metal",
    target={"frequency_ghz": 6.0},
    parameters={
        "center_width_um": 10.0,
        "gap_um": 6.0,
        "length_um": 4918.4652,
        "coupling_gap_um": 4.0,
    },
    origin=[0.0, 0.0],
)

SILICON = Technology(
    name="generic_2metal",
    layers={"M1": LayerInfo("M1", 1)},
    substrate_epsilon_r=11.9,
)

#: Committed fixed 05 model (run 46993010554 model + TimeStepMethod="1").
FIXED_MODEL = ROOT / "docs/progress/evidence/2026-12-03-05-fdtd-gh/model.xml"

#: Speed of light (m/s), used for the vacuum CFL limit.
C0 = 299792458.0

#: Vacuum CFL limit of the 05 mesh (worst real cell, 2x2x2 um^3), in seconds.
#: Computed from the mesh lines in the committed model; pinned here so a
#: future mesh change that moves the limit fails loudly instead of silently
#: changing what the dt bound means.
VACUUM_CFL_S = 3.851666e-15


def _resonator_05_geometry():
    params = QuarterWaveResonatorSpec.model_validate(RESONATOR_05_SPEC.parameters)
    return QuarterWaveResonatorGenerator().generate(params, SILICON, (0.0, 0.0))


def _vacuum_cfl_from_mesh(model_path: Path) -> float:
    """Vacuum CFL limit (s) of the worst real cell in a model.xml mesh."""
    root = ET.parse(model_path).getroot()
    grid = root.find(".//RectilinearGrid")
    assert grid is not None, f"no RectilinearGrid in {model_path}"

    def lines(tag: str) -> list[float]:
        element = grid.find(tag)
        assert element is not None and element.text is not None
        return [float(value) for value in element.text.split(",")]

    def diffs(values: list[float]) -> list[float]:
        return [(b - a) * 1e-6 for a, b in zip(values, values[1:])]

    dx = diffs(lines("XLines"))
    dy = diffs(lines("YLines"))
    dz = diffs(lines("ZLines"))
    return min(
        1.0 / (C0 * math.sqrt(1.0 / a**2 + 1.0 / b**2 + 1.0 / c**2))
        for a in dx
        for b in dy
        for c in dz
    )


def test_resonator_driver_uses_cfl_timestep_method() -> None:
    """The rendered 05 driver must request timestep method 1 (CFL).

    Without it, openEMS 0.0.35 falls back to method 3 (Rennings_2), which
    overestimates dt on this graded mesh and the run diverges.
    """
    geometry = _resonator_05_geometry()
    driver = _render_openems_octave(RESONATOR_05_SPEC, geometry, SILICON)
    init_lines = [line for line in driver.splitlines() if "InitFDTD" in line]
    assert len(init_lines) == 1
    assert "'TimeStepMethod', 1" in init_lines[0]


def test_resonator_driver_uses_mur_boundaries() -> None:
    """The rendered 05 driver must request MUR boundaries, not PML_8.

    openEMS 0.0.35's PML_8 is unstable for this resonator (see the module
    docstring): any PML_8 face diverges the run, MUR on all six faces is
    stable. The CPW renderer is a separate path and keeps PML_8.
    """
    geometry = _resonator_05_geometry()
    driver = _render_openems_octave(RESONATOR_05_SPEC, geometry, SILICON)
    bc_lines = [line for line in driver.splitlines() if "SetBoundaryCond" in line]
    assert len(bc_lines) == 1
    assert bc_lines[0].count("MUR") == 6
    assert "PML_8" not in bc_lines[0]


def test_committed_05_model_uses_mur_boundaries() -> None:
    """The committed fixed 05 model must carry MUR on all six faces."""
    root = ET.parse(FIXED_MODEL).getroot()
    fdtd = root.find("FDTD")
    assert fdtd is not None
    bc = fdtd.find("BoundaryCond")
    assert bc is not None
    for side in ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax"):
        assert bc.get(side) == "MUR", f"{side} is {bc.get(side)}, not MUR"


def test_committed_05_model_uses_cfl_timestep_method() -> None:
    """The committed fixed 05 model must carry TimeStepMethod="1"."""
    root = ET.parse(FIXED_MODEL).getroot()
    fdtd = root.find("FDTD")
    assert fdtd is not None
    assert fdtd.get("TimeStepMethod") == "1"
    # The timestep-count override target of the GH workflow is untouched.
    assert fdtd.get("NumberOfTimesteps") == "1500000"


def test_committed_05_mesh_vacuum_cfl_is_pinned() -> None:
    """The mesh the diagnosis measured has not drifted under the fix.

    The fix changes only the <FDTD> attribute, not the mesh: the vacuum
    CFL limit must still be 3.851666e-15 s (worst real cell 2x2x2 um^3).
    """
    assert _vacuum_cfl_from_mesh(FIXED_MODEL) == pytest.approx(VACUUM_CFL_S, rel=1e-6)


def test_fixed_05_model_dt_within_cfl(tmp_path: Path) -> None:
    """Measured dt on the fixed model must satisfy dt <= 0.9 * vacuum CFL.

    A 10-step probe with the openEMS binary; dt is read from the time
    column of the excitation (`et`) output, exactly as the diagnosis
    measured it (dt = 3.3356e-15 s = 0.866 * CFL). Skips where no openEMS
    binary is discoverable (CI has none).
    """
    stack = discover_openems_stack()
    binary = stack.get("openems")
    if not binary:
        pytest.skip("no openEMS binary discoverable (TEXTLAYOUT_OPENEMS_CORE/PATH)")

    probe_dir = tmp_path / "probe"
    probe_dir.mkdir()
    probe_model = probe_dir / "model.xml"
    text = FIXED_MODEL.read_text(encoding="utf-8")
    assert text.count('NumberOfTimesteps="1500000"') == 1
    probe_model.write_text(
        text.replace('NumberOfTimesteps="1500000"', 'NumberOfTimesteps="10"'),
        encoding="utf-8",
    )

    env = dict(os.environ)
    lib_dir = Path(binary).resolve().parent.parent / "lib" / "x86_64-linux-gnu"
    if lib_dir.is_dir():
        env["LD_LIBRARY_PATH"] = (
            f"{lib_dir}{os.pathsep}{env.get('LD_LIBRARY_PATH', '')}"
            if env.get("LD_LIBRARY_PATH")
            else str(lib_dir)
        )
    completed = subprocess.run(
        [binary, "model.xml"],
        cwd=probe_dir,
        env=env,
        timeout=300,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr[-2000:]

    et_file = probe_dir / "et"
    assert et_file.is_file(), "openEMS wrote no 'et' output"
    times = [
        float(line.split()[0])
        for line in et_file.read_text(encoding="utf-8").splitlines()
        if line.split()
    ]
    assert len(times) >= 2, "fewer than 2 excitation samples; cannot read dt"
    dt = times[1] - times[0]
    assert dt > 0
    cfl = _vacuum_cfl_from_mesh(FIXED_MODEL)
    assert dt <= 0.9 * cfl, f"dt {dt:.6e} s exceeds 0.9 * CFL {0.9 * cfl:.6e} s"


#: Metal polygon edges of the 05 geometry (DIAGNOSIS.md §2/§6, H2).
#: Derived from the generated polygons, pinned here so a future geometry
#: or renderer change that drops an edge line fails loudly.
EXPECTED_EDGE_X_UM = (-61.0, -11.0, -5.0, 5.0, 11.0, 61.0)
EXPECTED_EDGE_Y_UM = (
    0.0,
    10.0,
    4866.4652,
    4916.4652,
    4918.4652,
    4922.4652,
    4988.4652,
)

#: Minimum mesh cell (µm) the H2 fix guarantees: the 05 edge spacings are
#: 5–6 µm in X and ≥ 2.0 µm in Y (coupling stub 4916.4652 µm vs open end
#: 4918.4652 µm), and the bridge-fill keeps every other cell ≥ 2 µm too.
MIN_CELL_UM = 2.0


def _mesh_lines(model_path: Path) -> dict[str, list[float]]:
    """Mesh lines of a model.xml, per axis (µm)."""
    root = ET.parse(model_path).getroot()
    grid = root.find(".//RectilinearGrid")
    assert grid is not None, f"no RectilinearGrid in {model_path}"

    def lines(tag: str) -> list[float]:
        element = grid.find(tag)
        assert element is not None and element.text is not None
        return [float(value) for value in element.text.split(",")]

    return {"x": lines("XLines"), "y": lines("YLines"), "z": lines("ZLines")}


def _driver_mesh_anchors(driver: str) -> dict[str, list[float]]:
    """The SmoothMeshLines anchor lists of the rendered resonator driver."""
    anchors: dict[str, list[float]] = {}
    for line in driver.splitlines():
        for axis in ("x", "y"):
            if line.startswith(f"mesh.{axis} = SmoothMeshLines(["):
                values = line.split("[", 1)[1].split("]", 1)[0]
                anchors[axis] = [float(value) for value in values.split()]
    assert set(anchors) == {"x", "y"}, f"driver mesh anchors not found: {anchors}"
    return anchors


def test_metal_edge_lines_come_from_polygons() -> None:
    """The H2 edge lines are the generated polygons' vertex coordinates."""
    geometry = _resonator_05_geometry()
    edge_x, edge_y = _metal_edge_lines(geometry, "M1")
    for expected in EXPECTED_EDGE_X_UM:
        assert any(abs(value - expected) < 1e-6 for value in edge_x), (
            f"missing metal edge x={expected} in {edge_x}"
        )
    for expected in EXPECTED_EDGE_Y_UM:
        assert any(abs(value - expected) < 1e-6 for value in edge_y), (
            f"missing metal edge y={expected} in {edge_y}"
        )


def test_resonator_driver_anchors_mesh_on_metal_edges() -> None:
    """The rendered 05 driver must anchor mesh.x/mesh.y on metal edges.

    Without these anchors the CPW strip is 0.52 cells wide and Z0/f0 are
    wrong even on a stable run (DIAGNOSIS.md §5 H2).
    """
    geometry = _resonator_05_geometry()
    driver = _render_openems_octave(RESONATOR_05_SPEC, geometry, SILICON)
    anchors = _driver_mesh_anchors(driver)
    for expected in EXPECTED_EDGE_X_UM:
        assert any(abs(value - expected) < 1e-6 for value in anchors["x"]), (
            f"driver mesh.x has no anchor at x={expected}: {anchors['x']}"
        )
    for expected in EXPECTED_EDGE_Y_UM:
        assert any(abs(value - expected) < 1e-6 for value in anchors["y"]), (
            f"driver mesh.y has no anchor at y={expected}: {anchors['y']}"
        )


def test_bridge_short_intervals_never_goes_below_2um() -> None:
    """The bridge-fill splits short flanked intervals at >= 2 µm parts.

    Regression for the first H2 render, where SmoothMeshLines' repair pass
    subdivided the 8 µm interval between the pad edge 4922.4652 µm and the
    port fine line 4930.4652 µm into six 1.3333 µm cells.
    """
    filled = _bridge_short_intervals(
        [-200.0, 0.0, 10.0, 4916.4652, 4918.4652, 4922.4652, 4930.4652, 4932.4652]
    )
    gaps = [b - a for a, b in zip(filled, filled[1:])]
    assert min(gaps) >= MIN_CELL_UM - 1e-9, f"bridge-fill made a sub-2um gap: {filled}"
    assert 4920.4652 in filled, f"4um interval not split at 2um: {filled}"
    assert any(4922.4652 < value < 4930.4652 for value in filled), (
        f"8um interval not bridged: {filled}"
    )
    # Intervals the repair pass would leave alone are untouched (the 05
    # X-mesh 6 / 10 / 6 µm strip intervals, ratio 1.667 < 1.8).
    untouched = _bridge_short_intervals([-61.0, -11.0, -5.0, 5.0, 11.0, 61.0])
    assert untouched == [-61.0, -11.0, -5.0, 5.0, 11.0, 61.0]


def test_committed_05_model_mesh_resolves_metal_edges() -> None:
    """The committed H2 model must have a mesh line on every metal edge."""
    mesh = _mesh_lines(FIXED_MODEL)
    for expected in EXPECTED_EDGE_X_UM:
        nearest = min(mesh["x"], key=lambda value: abs(value - expected))
        assert abs(nearest - expected) < 1e-4, (
            f"committed model mesh.x has no line at x={expected} (nearest {nearest})"
        )
    for expected in EXPECTED_EDGE_Y_UM:
        nearest = min(mesh["y"], key=lambda value: abs(value - expected))
        assert abs(nearest - expected) < 1e-4, (
            f"committed model mesh.y has no line at y={expected} (nearest {nearest})"
        )


def test_committed_05_model_min_cell_not_below_2um() -> None:
    """The H2 mesh must not create a cell finer than 2 µm on any axis.

    A finer cell would shrink the CFL timestep below the 3.3356e-15 s the
    diagnosis measured and invalidate the pinned vacuum CFL.
    """
    mesh = _mesh_lines(FIXED_MODEL)
    for axis, values in mesh.items():
        gaps = [b - a for a, b in zip(values, values[1:])]
        assert min(gaps) >= MIN_CELL_UM - 1e-6, (
            f"committed model mesh.{axis} has a {min(gaps):.4f} um cell, "
            f"below the {MIN_CELL_UM} um minimum"
        )
