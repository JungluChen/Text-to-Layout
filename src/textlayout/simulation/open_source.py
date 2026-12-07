"""Honest input preparation for openEMS and FastHenry benchmarks."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from textlayout.mesh import MeshSpec, classify, cpw_fdtd_defaults, fdtd_grid_from_spec
from textlayout.mesh.fdtd import FdtdGrid
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.mesh_snapping import (
    MeshSnappingResult,
    PortTerminal,
    SnappingDiagnostic,
    snap_mesh_lines,
)
from textlayout.simulation.models import SimulationResult


def prepare_cpw_openems(
    spec: LayoutSpec,
    geometry: Geometry,
    technology: Technology,
    output_dir: str | Path,
    *,
    mesh: MeshSpec | None = None,
) -> SimulationResult:
    """Prepare CPW openEMS inputs; ``mesh`` drives the FDTD grid when given.

    Without ``mesh`` the driver renders exactly as before (geometry-derived
    grid rules). With ``mesh`` the spec's cell size governs the fine
    region — see :func:`textlayout.mesh.fdtd_grid_from_spec`.
    """
    return _prepare_openems(
        spec,
        geometry,
        technology,
        output_dir,
        expected=("Z0", "S11", "S21", "effective_permittivity"),
        mesh=mesh,
    )


def prepare_resonator_openems(
    spec: LayoutSpec,
    geometry: Geometry,
    technology: Technology,
    output_dir: str | Path,
    *,
    mesh: MeshSpec | None = None,
) -> SimulationResult:
    return _prepare_openems(
        spec,
        geometry,
        technology,
        output_dir,
        expected=("resonance_frequency", "loaded_Q", "S21"),
        mesh=mesh,
    )


def _mesh_fdtd_grid(
    spec: LayoutSpec, mesh: MeshSpec
) -> tuple[FdtdGrid, dict[str, object]]:
    """Translate a MeshSpec into this component's FDTD grid + classification.

    Only the openEMS components (CPW, QuarterWaveResonator) have an FDTD
    grid; a spec for anything else is rejected rather than silently
    ignored, so a caller cannot believe a setting was adopted when it
    was not.
    """
    if spec.component not in {"CPW", "QuarterWaveResonator"}:
        raise ValueError(
            f"MeshSpec cannot drive an FDTD grid for component {spec.component!r}: "
            "only CPW and QuarterWaveResonator have an openEMS grid."
        )
    width = float(spec.parameters["center_width_um"])
    gap = float(spec.parameters["gap_um"])
    if spec.component == "CPW":
        length = float(spec.parameters["length_um"])
        edge_rule, coarse_default, air_default = cpw_fdtd_defaults(width, gap, length)
    else:
        edge_rule = max(0.5, min(gap / 3.0, width / 4.0))
        coarse_default, air_default = 20.0, 20.0
    grid = fdtd_grid_from_spec(
        mesh,
        coarse_default_um=coarse_default,
        air_default_um=air_default,
        edge_rule_um=edge_rule,
    )
    return grid, classify(mesh).to_dict()


def _prepare_openems(
    spec: LayoutSpec,
    geometry: Geometry,
    technology: Technology,
    output_dir: str | Path,
    *,
    expected: tuple[str, ...],
    mesh: MeshSpec | None = None,
) -> SimulationResult:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    config = out / "openems_model.json"
    driver = out / "openems_model.m"
    bbox = geometry.bbox()
    grid: FdtdGrid | None = None
    classification: dict[str, object] | None = None
    if mesh is not None:
        grid, classification = _mesh_fdtd_grid(spec, mesh)
    payload = {
        "status": "input_files_prepared",
        "solver": "openEMS",
        "component": spec.component,
        "target": dict(spec.target),
        "technology": technology.name,
        "substrate_epsilon_r": technology.substrate_epsilon_r,
        "bbox_um": [bbox.xmin, bbox.ymin, bbox.xmax, bbox.ymax],
        "ports": [
            {
                "name": port.name,
                "center_um": list(port.center),
                "width_um": port.width,
                "orientation_deg": port.orientation,
                "layer": port.layer,
            }
            for port in geometry.ports
        ],
        "expected_outputs": list(expected),
        "execution": "not_run",
        "driver": driver.name,
    }
    if mesh is not None and grid is not None and classification is not None:
        # The mesh setting is recorded where the run can be audited:
        # the exact spec, the grid it produced, and its classification.
        payload["mesh"] = {
            "spec": mesh.model_dump(mode="json"),
            "fdtd_grid_um": grid.to_dict(),
            "classification": classification,
        }
    if spec.component == "CPW":
        payload["mesh_snapping"] = _cpw_mesh_snapping(spec)[2].to_dict()
    elif spec.component == "QuarterWaveResonator":
        payload["mesh_snapping"] = _resonator_mesh_snapping(spec, geometry)[2].to_dict()
    config.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    driver.write_text(
        _render_openems_octave(spec, geometry, technology, fdtd_grid=grid), encoding="utf-8"
    )
    warnings = [
        "The Octave driver is runnable only with the external openEMS/CSXCAD stack installed.",
        "Boundary placement and mesh convergence must be reviewed before signoff.",
    ]
    if grid is not None and classification is not None:
        warnings.extend(grid.warnings)
        label = str(classification.get("label", ""))
        if label == "coarse":
            warnings.append(
                "Mesh classification is coarse: the prepared FDTD grid follows "
                "the spec as given — refine the cell size (or add GCI evidence) "
                "before citing results from it."
            )
        raw_warnings = classification.get("warnings")
        if isinstance(raw_warnings, (list, tuple)):
            warnings.extend(str(w) for w in raw_warnings)
    warnings_tuple = tuple(warnings)
    # No host-solver discovery is written into these artifacts. They are
    # committed to the repository and describe *prepared inputs*
    # (execution="not_run"), so the absolute path of whichever openEMS binary
    # happens to sit on the generating machine is not evidence about the
    # design -- it is evidence about the machine. Embedding it made the
    # artifacts non-reproducible (the CI determinism gate fails for anyone who
    # has openEMS installed) and leaked local usernames into committed JSON.
    # Host capability belongs in `textlayout doctor`; solver identity and
    # version belong in the evidence record of a run that actually executed.
    manifest = _write_manifest(out, "openEMS", spec.component, expected, warnings_tuple)
    return SimulationResult(
        status="input_files_prepared",
        solver="openEMS",
        readiness_level=2,
        reason="A runnable openEMS/CSXCAD Octave model and manifest were generated.",
        output_dir=out,
        artifacts={"model": str(config), "driver": str(driver), "manifest": str(manifest)},
        warnings=warnings_tuple,
    )


def _render_openems_octave(
    spec: LayoutSpec,
    geometry: Geometry,
    technology: Technology,
    *,
    fdtd_grid: FdtdGrid | None = None,
) -> str:
    """Render a self-contained openEMS Octave driver from verified polygons.

    The port call deliberately uses openEMS' native ``AddCPWPort`` API for a
    straight CPW.  Resonators use calibrated lumped ports on the feedline,
    because a hanger is not itself a through CPW-port cross-section.

    ``fdtd_grid`` (from a MeshSpec) replaces the geometry-derived grid
    resolutions; without it the renderer uses the legacy defaults, so
    previously prepared drivers render byte-identical output.
    """
    if spec.component == "CPW":
        return _render_cpw_openems_octave(spec, technology, fdtd_grid=fdtd_grid)
    bbox = geometry.bbox()
    margin = min(max(bbox.width, bbox.height) * 0.05 + 20.0, 200.0)
    f0 = float(spec.target.get("frequency_ghz", 6.0)) * 1e9
    f_start = max(1e6, f0 * 0.5)
    f_stop = f0 * 1.5
    substrate_h = 200.0
    interface_lines = _openems_octave_bootstrap_lines()
    # Absorbing boundary for the FDTD domain (see the SetBoundaryCond
    # comment below for the evidence). Resonators use MUR; everything
    # else rendered here keeps PML_8.
    boundary_cond = "MUR" if spec.component == "QuarterWaveResonator" else "PML_8"
    lines = [
        "% Generated by textlayout; units are micrometres.",
        "close all; clear; clc;",
        *interface_lines,
        "physical_constants;",
        "unit = 1e-6;",
        f"f_start = {f_start:.12g}; f_stop = {f_stop:.12g};",
        # Micron-scale cells force a femtosecond timestep; a high-Q hanger
        # additionally needs many ring-down time constants, so a converged
        # resonator run is inherently hours long. The runner's convergence
        # gate keeps a truncated run honest (FAILED, no numbers) rather than
        # letting a broadened/edge resonance masquerade as evidence.
        # TimeStepMethod 1 (CFL / Rennings_1): openEMS 0.0.35's default
        # method 3 (Rennings_2) overestimates dt on graded meshes — on the
        # 05 mesh it computed dt = 3.9063e-15 s, 1.42% above the vacuum CFL
        # limit, and the GH run diverged exponentially (run 46993010554).
        # Method 1 gives dt = 3.3356e-15 s (S = 0.866) on the same mesh.
        "FDTD = InitFDTD('NrTS', 1500000, 'EndCriteria', 1e-6, 'TimeStepMethod', 1);",
        "FDTD = SetGaussExcite(FDTD, (f_start+f_stop)/2, (f_stop-f_start)/2);",
        # Boundary condition: MUR for resonators, PML_8 otherwise.
        # openEMS 0.0.35's PML_8 is unstable for the 05 quarter-wave
        # resonator even with the timestep inside CFL (method 1): the
        # full-PML run still diverged at 1.404e-4/step (GH run 47017208585);
        # a PEC-all run was stable (run 47035550746); a run with PML_8 on
        # a single air-only face diverged even faster, 4.19e-4/step from
        # ~70k steps (run 47036519014); and a MUR-all run was stable for
        # the full 400k steps with clean ports (run 47038647998).
        # MUR is therefore the absorbing boundary for resonators until
        # the PML instability is understood or openEMS is upgraded.
        # Caveat: MUR absorbs less perfectly than PML (the MUR run's
        # energy plateaued at ~-53 dB instead of reaching the -60 dB end
        # criterion), so S2P/f0/Q must be re-validated on the full 1.5M
        # run. The 02 CPW keeps PML_8 (its own renderer below) and is
        # stable with it — the defect is specific to this resonator
        # configuration, so the change is scoped to resonators only.
        f"FDTD = SetBoundaryCond(FDTD, {{'{boundary_cond}','{boundary_cond}','{boundary_cond}','{boundary_cond}','{boundary_cond}','{boundary_cond}'}});",
        "CSX = InitCSX();",
        # AddMaterial's varargin sets generic property attributes, NOT the
        # material constants — Epsilon passed there is silently ignored and
        # the "substrate" simulates as vacuum. SetMaterialProperty is the
        # only call the engine reads (root cause of air-like Z0/eps_eff).
        "CSX = AddMaterial(CSX, 'substrate');",
        f"CSX = SetMaterialProperty(CSX, 'substrate', 'Epsilon', {technology.substrate_epsilon_r:.12g});",
        (
            "CSX = AddBox(CSX, 'substrate', 0, "
            f"[{bbox.xmin - margin:.9g} {bbox.ymin - margin:.9g} {-substrate_h:.9g}], "
            f"[{bbox.xmax + margin:.9g} {bbox.ymax + margin:.9g} 0]);"
        ),
        "CSX = AddMetal(CSX, 'metal');",
    ]
    for index, polygon in enumerate(geometry.polygons):
        if polygon.layer != str(spec.parameters.get("metal", "M1")):
            continue
        xs = " ".join(f"{point[0]:.9g}" for point in polygon.points)
        ys = " ".join(f"{point[1]:.9g}" for point in polygon.points)
        lines.extend(
            (
                f"p{index} = [{xs}; {ys}];",
                f"CSX = AddPolygon(CSX, 'metal', 10, 'z', 0, p{index});",
            )
        )
    width = float(spec.parameters["center_width_um"])
    gap = float(spec.parameters["gap_um"])
    edge_res = max(0.5, min(gap / 3.0, width / 4.0))
    # MeshSpec-driven grid: the spec's cell governs the fine region (z
    # around the metal plane) and the coarse region (x/y plane away from
    # the ports); the port-snapping anchors below still use edge_res so
    # the guard's geometry is unchanged.
    plane_res = 20.0
    if fdtd_grid is not None:
        edge_res = fdtd_grid.fine_um
        plane_res = fdtd_grid.coarse_um
    # A lumped/gap port that does not lie exactly on grid lines rasterizes to
    # nothing: the excitation injects ZERO energy for the whole run and every
    # S-parameter becomes 0/0 = NaN (observed: a 250k-timestep run with
    # "Energy: ~0.00e+00" throughout). Collect the port coordinates BEFORE
    # DefineRectGrid and force mesh lines through them.
    # MeshSnappingGuard: the resonator lumped ports are zero-volume boxes
    # (P1 == P2 in x and z), so they snap to dimension 0 unless the y-gap
    # spans distinct Yee lines AND the port x lies on a mesh line. This is
    # the same guard the CPW path applies via _cpw_mesh_snapping; the
    # resonator path previously had none, which is exactly how the committed
    # 05 run failed ("Lumped Element snapping failed! Dimension is: 0",
    # no Y line inside the port interval [4932.4652, 4938.4652]).
    fine_x, fine_y, guard = _resonator_mesh_snapping(spec, geometry)
    if not guard.passed:
        raise ValueError(
            "MeshSnappingGuard rejected the resonator lumped ports: "
            + "; ".join(detail.detail for detail in guard.diagnostics)
        )
    port_x = " ".join(f"{value:.9g}" for value in fine_x)
    port_y = " ".join(f"{value:.9g}" for value in fine_y)
    lines.extend(
        (
            (
                "mesh.x = SmoothMeshLines(["
                f"{bbox.xmin - margin:.9g} {port_x} {bbox.xmax + margin:.9g}], "
                f"{plane_res:.9g}, 1.4);"
            ),
            (
                "mesh.y = SmoothMeshLines(["
                f"{bbox.ymin - margin:.9g} {port_y} {bbox.ymax + margin:.9g}], "
                f"{plane_res:.9g}, 1.4);"
            ),
            # Resolve z finely at the metal plane (z=0) where the CPW gap
            # fields live; coarsen into the substrate and the air above.
            f"mesh.z = SmoothMeshLines([{-3*gap:.9g} 0 {3*gap:.9g}], {edge_res:.9g}, 1.3, 0);",
            f"mesh.z = SmoothMeshLines([{-substrate_h:.9g} mesh.z 100], {plane_res:.9g}, 1.4);",
            "CSX = DefineRectGrid(CSX, unit, mesh);",
        )
    )
    # Feedline-to-upper-ground gap ports for the hanger; the first is excited.
    for number, port in enumerate(geometry.ports[:2], 1):
        x, y = port.center
        excite = 1 if number == 1 else 0
        lines.append(
            f"[CSX, port{{{number}}}] = AddLumpedPort(CSX, 999, {number}, 50, "
            f"[{x:.9g} {y + width / 2:.9g} 0], "
            f"[{x:.9g} {y + width / 2 + gap:.9g} 0], "
            f"[0 1 0], {excite});"
        )
    lines.extend(
        (
            "Sim_Path = 'openems_run'; Sim_CSX = 'model.xml';",
            "[status, message] = rmdir(Sim_Path, 's'); mkdir(Sim_Path);",
            "WriteOpenEMS(fullfile(Sim_Path, Sim_CSX), FDTD, CSX);",
            "RunOpenEMS(Sim_Path, Sim_CSX);",
            "freq = linspace(f_start, f_stop, 401);",
            "port = calcPort(port, Sim_Path, freq);",
            "s11 = port{1}.uf.ref ./ port{1}.uf.inc;",
            "s21 = port{2}.uf.ref ./ port{1}.uf.inc;",
            "fid = fopen('openems_result.s2p', 'w');",
            "fprintf(fid, '# Hz S RI R 50\\n');",
            "for k=1:numel(freq)",
            "  fprintf(fid, '%.12e %.12e %.12e %.12e %.12e %.12e %.12e %.12e %.12e\\n', freq(k), real(s11(k)), imag(s11(k)), real(s21(k)), imag(s21(k)), real(s21(k)), imag(s21(k)), real(s11(k)), imag(s11(k)));",
            "end",
            "fclose(fid);",
        )
    )
    return "\n".join(lines) + "\n"


def _openems_octave_bootstrap_lines() -> list[str]:
    from textlayout.simulation.runners import discover_openems_stack

    stack = discover_openems_stack()
    lines: list[str] = []
    for key in ("octave_openems_path", "octave_csxcad_path"):
        value = stack.get(key)
        if value:
            lines.append(f"addpath('{value.removeprefix('wsl:')}');")
    core = stack.get("openems")
    if core and core.startswith("wsl:"):
        binary_dir = str(Path(core.removeprefix("wsl:")).parent).replace("\\", "/")
        prefix = str(Path(binary_dir).parent).replace("\\", "/")
        lines.extend(
            (
                f"setenv('PATH', ['{binary_dir}' pathsep getenv('PATH')]);",
                f"setenv('LD_LIBRARY_PATH', ['{prefix}/lib' pathsep '{prefix}/lib64' pathsep getenv('LD_LIBRARY_PATH')]);",
            )
        )
    return lines


def _cpw_mesh_snapping(spec: LayoutSpec) -> tuple[list[float], list[float], MeshSnappingResult]:
    """Compute CPW y-anchors and run the MeshSnappingGuard on both port gaps.

    The FDTD Yee grid collapses a port when the signal and ground terminals
    rasterise onto the same or adjacent lines; the excitation then injects zero
    energy and every S-parameter becomes 0/0.  The guard guarantees that each
    signal-to-ground gap spans at least three distinct anchor lines, which
    ``SmoothMeshLines`` preserves when it subdivides.
    """
    width = float(spec.parameters["center_width_um"])
    gap = float(spec.parameters["gap_um"])
    y_lines: list[float] = [0.0, width / 2.0, width / 2.0 + gap]
    ports = [
        PortTerminal(port_index=1, terminal_low=width / 2.0, terminal_high=width / 2.0 + gap),
        PortTerminal(port_index=2, terminal_low=-(width / 2.0 + gap), terminal_high=-width / 2.0),
    ]
    result = snap_mesh_lines({"y": y_lines}, ports, min_distinct_lines=3)
    return [], sorted(result.mesh_lines_after["y"]), result


def _resonator_mesh_snapping(
    spec: LayoutSpec, geometry: Geometry
) -> tuple[list[float], list[float], MeshSnappingResult]:
    """Compute resonator lumped-port mesh anchors and run the MeshSnappingGuard.

    The non-CPW renderer places a lumped port across the feedline-to-ground
    gap (``y + width/2`` to ``y + width/2 + gap``) at each of the first two
    ports. The port box is zero-volume in x and z, so openEMS can only snap
    it when (a) the y-gap spans at least three distinct Yee lines and
    (b) the port x-coordinate lies on an x mesh line. The guard checks both
    against the exact anchor lines the renderer passes to
    ``SmoothMeshLines`` and inserts y-lines into the gap when it is too
    coarse. It returns the *snapped* anchor lines, which the renderer must
    use verbatim — checking one set of lines and rendering another would
    silently reintroduce the 05 failure.

    Mirrors :func:`_cpw_mesh_snapping`; raises nothing itself, but the
    renderer raises :class:`ValueError` when the returned result fails.
    """
    width = float(spec.parameters["center_width_um"])
    gap = float(spec.parameters["gap_um"])
    edge_res = max(0.5, min(gap / 3.0, width / 4.0))
    port_positions = [port.center for port in geometry.ports[:2]]
    # Local fine lines only — a fine SmoothMeshLines interval spanning between
    # two distant ports would explode the cell count by orders of magnitude.
    fine_x = sorted(
        {
            round(coord, 6)
            for x, _ in port_positions
            for coord in (x - edge_res, x, x + edge_res)
        }
    )
    fine_y = sorted(
        {
            round(coord, 6)
            for _, y in port_positions
            for base in (y + width / 2, y + width / 2 + gap)
            for coord in (base - edge_res, base, base + edge_res)
        }
    )
    ports = [
        PortTerminal(
            port_index=index + 1,
            terminal_low=y + width / 2.0,
            terminal_high=y + width / 2.0 + gap,
            axis="y",
        )
        for index, (_, y) in enumerate(port_positions)
    ]
    result = snap_mesh_lines({"y": fine_y, "x": fine_x}, ports, min_distinct_lines=3)
    # snap_mesh_lines only repairs the y-gaps it was given terminals for; the
    # port x-coincidence (condition (b)) must be checked explicitly, since a
    # lumped port whose x falls between mesh lines is equally unsnappable.
    missing_x = [
        x
        for x, _ in port_positions
        if not any(abs(x - line) < 1e-6 for line in result.mesh_lines_after["x"])
    ]
    if missing_x:
        result.diagnostics.append(
            SnappingDiagnostic(
                port_index=0,
                axis="x",
                terminal_low=min(missing_x),
                terminal_high=max(missing_x),
                gap_um=0.0,
                distinct_lines_before=0,
                distinct_lines_after=0,
                lines_inserted=0,
                passed=False,
                detail=(
                    "port x-coordinate(s) "
                    + ", ".join(f"{x:.9g}" for x in missing_x)
                    + " do not lie on an x mesh line — lumped port cannot snap"
                ),
            )
        )
        result.passed = False
    return (
        sorted(result.mesh_lines_after["x"]),
        sorted(result.mesh_lines_after["y"]),
        result,
    )


def _render_cpw_openems_octave(
    spec: LayoutSpec, technology: Technology, *, fdtd_grid: FdtdGrid | None = None
) -> str:
    """Render a finite, terminated CPW model following the official openEMS example.

    ``fdtd_grid`` (from a MeshSpec) replaces the geometry-derived grid
    resolutions; without it the legacy defaults render byte-identical output.
    """
    length = float(spec.parameters["length_um"])
    width = float(spec.parameters["center_width_um"])
    gap = float(spec.parameters["gap_um"])
    ground = float(spec.parameters.get("ground_width_um", 50.0))
    substrate_h = 500.0
    # A CPW analysis assumes quasi-infinite grounds: keep at least ~10 full
    # cross-sections of ground+substrate on each side, whatever the drawn
    # ground width is (a 122 um-wide substrate ribbon under 50 um grounds
    # measurably shifted both eps_eff and Z0).
    substrate_width = max(2.0 * (ground + gap + width / 2.0), 20.0 * (width + 2.0 * gap))
    port_length = min(max(length * 0.2, 100.0), length * 0.4)
    f0 = float(spec.target.get("frequency_ghz", 6.0)) * 1e9
    # Micron-scale cells force a femtosecond FDTD timestep, so the Gaussian
    # source pulse spans hundreds of thousands of timesteps: keep the band
    # wide (short pulse). But do NOT excite down to DC — MUR boundaries and
    # the feed resistors never drain the static charge a near-DC pulse
    # deposits, leaving a permanent energy plateau in the domain.
    f_start = f0 / 4.0
    f_stop = 2.0 * f0
    edge_rule, coarse_default, air_default = cpw_fdtd_defaults(width, gap, length)
    if fdtd_grid is not None:
        # The MeshSpec cell governs the fine region; coarse/air follow the
        # spec (never finer than the fine region) instead of the legacy
        # geometry defaults. The mesh-snapping guard lines below are
        # unchanged — they place port anchors, not grid resolution.
        edge_res, coarse_res, air_res = (
            fdtd_grid.fine_um,
            fdtd_grid.coarse_um,
            fdtd_grid.air_um,
        )
    else:
        edge_res, coarse_res, air_res = edge_rule, coarse_default, air_default
    half = length / 2.0
    # Absorbing-boundary clearance and the coarse cell size in the air region
    # scale with wavelength, not with the (micron-scale) line cross-section.
    air = 2000.0
    third = edge_res / 3.0
    _, guard_y_lines, guard = _cpw_mesh_snapping(spec)
    if not guard.passed:
        raise ValueError(
            "MeshSnappingGuard rejected the CPW port gaps: "
            + "; ".join(detail.detail for detail in guard.diagnostics)
        )
    guard_y = " ".join(f"{value:.9g}" for value in guard_y_lines)
    lines = [
        "% Generated by textlayout from the official openEMS finite CPW pattern",
        "% (matlab/examples/transmission_lines/CPW_Line.m).",
        "close all; clear; clc;",
        *_openems_octave_bootstrap_lines(),
        "physical_constants; unit = 1e-6;",
        f"f_start = {f_start:.12g}; f_stop = {f_stop:.12g};",
        # EndCriteria 1e-6 (-60 dB): with a femtosecond timestep the domain
        # energy tracks the source envelope, so a looser criterion trips on
        # the Gaussian tail while meaningful source amplitude remains. The
        # runner additionally refuses to extract numbers when the run covered
        # less than 90% of the excitation support or ended by NrTS with the
        # energy still high (truncated DFT = garbage S either way).
        "FDTD = InitFDTD('NrTS', 1500000, 'EndCriteria', 1e-6);",
        "FDTD = SetGaussExcite(FDTD, (f_start+f_stop)/2, (f_stop-f_start)/2);",
        "FDTD = SetBoundaryCond(FDTD, [2 2 2 2 2 2]);",
        "CSX = InitCSX();",
        f"mesh.x = SmoothMeshLines([-{half:.9g} 0 {half:.9g}], {coarse_res:.9g}, 1.4, 0);",
        f"mesh.x = SmoothMeshLines([-{half + air:.9g} mesh.x {half + air:.9g}], {air_res:.9g}, 1.4, 0);",
        # Thirds rule at the four metal edges (1/3 of a cell inside the metal,
        # 2/3 outside) — the standard treatment of the CPW edge singularity.
        f"mesh.y = SmoothMeshLines([{width/2 - third:.9g} {width/2 + 2*third:.9g} {width/2 + gap - 2*third:.9g} {width/2 + gap + third:.9g}], {edge_res:.9g}, 1.3, 0);",
        f"mesh.y = SmoothMeshLines([0 mesh.y], {edge_res:.9g}, 1.3, 0);",
        "mesh.y = unique(sort([-mesh.y mesh.y]));",
        f"mesh.y = SmoothMeshLines([{-substrate_width/2 - air:.9g} {-substrate_width/2:.9g} mesh.y {substrate_width/2:.9g} {substrate_width/2 + air:.9g}], {air_res:.9g}, 1.4, 0);",
        # MeshSnappingGuard: every CPW signal-to-ground gap spans >= 3 distinct
        # Yee lines (computed, not hardcoded; see _cpw_mesh_snapping).
        f"mesh.y = unique(sort([mesh.y {guard_y}]));",
        # MeshSnappingGuard: assert CPW excitation gaps span at least 3 distinct Yee lines
        f"mesh.y = unique(sort([mesh.y {width/2:.9g} {width/2 + gap*0.25:.9g} {width/2 + gap*0.5:.9g} {width/2 + gap*0.75:.9g} {width/2 + gap:.9g} -{width/2:.9g} -{width/2 + gap*0.25:.9g} -{width/2 + gap*0.5:.9g} -{width/2 + gap*0.75:.9g} -{width/2 + gap:.9g}]));",
        # Resolve z at edge resolution within a few gap-widths of the metal
        # plane (the field-carrying region for a micron-scale cross-section),
        # a handful of lines through the substrate, wavelength-scale air.
        f"mesh.z = SmoothMeshLines([{substrate_h - 3*gap:.9g} {substrate_h:.9g} {substrate_h + 3*gap:.9g}], {edge_res:.9g}, 1.3, 0);",
        f"mesh.z = SmoothMeshLines([0 {substrate_h/2:.9g} mesh.z], {substrate_h/4:.9g}, 1.4, 0);",
        f"mesh.z = SmoothMeshLines([{-air:.9g} mesh.z {substrate_h + air:.9g}], {air_res:.9g}, 1.4, 0);",
        "CSX = DefineRectGrid(CSX, unit, mesh);",
        # SetMaterialProperty, not AddMaterial varargin: only the former sets
        # the real Epsilon (the latter silently produced a vacuum substrate).
        "CSX = AddMaterial(CSX, 'substrate');",
        f"CSX = SetMaterialProperty(CSX, 'substrate', 'Epsilon', {technology.substrate_epsilon_r:.12g});",
        f"CSX = AddBox(CSX, 'substrate', 0, [-{half:.9g} {-substrate_width/2:.9g} 0], [{half:.9g} {substrate_width/2:.9g} {substrate_h:.9g}]);",
        "CSX = AddMetal(CSX, 'CPW_PORT');",
        f"[CSX, port{{1}}] = AddCPWPort(CSX, 999, 1, 'CPW_PORT', [-{half:.9g} {-width/2:.9g} {substrate_h:.9g}], [-{half-port_length:.9g} {width/2:.9g} {substrate_h:.9g}], {gap:.9g}, 'x', [0 1 0], 'ExcitePort', true, 'MeasPlaneShift', {port_length:.9g}, 'Feed_R', 50);",
        f"[CSX, port{{2}}] = AddCPWPort(CSX, 999, 2, 'CPW_PORT', [{half:.9g} {-width/2:.9g} {substrate_h:.9g}], [{half-port_length:.9g} {width/2:.9g} {substrate_h:.9g}], {gap:.9g}, 'x', [0 1 0], 'MeasPlaneShift', {port_length:.9g}, 'Feed_R', 50);",
        "CSX = AddMetal(CSX, 'CPW');",
        f"CSX = AddBox(CSX, 'CPW', 999, [-{half-port_length:.9g} {-width/2:.9g} {substrate_h:.9g}], [{half-port_length:.9g} {width/2:.9g} {substrate_h:.9g}]);",
        "CSX = AddMetal(CSX, 'GND');",
        f"CSX = AddBox(CSX, 'GND', 999, [-{half:.9g} {-substrate_width/2:.9g} {substrate_h:.9g}], [{half:.9g} {-width/2-gap:.9g} {substrate_h:.9g}]);",
        f"CSX = AddBox(CSX, 'GND', 999, [-{half:.9g} {width/2+gap:.9g} {substrate_h:.9g}], [{half:.9g} {substrate_width/2:.9g} {substrate_h:.9g}]);",
        "Sim_Path = 'openems_run'; Sim_CSX = 'model.xml';",
        "CleanupSimPath(Sim_Path);",
        "WriteOpenEMS(fullfile(Sim_Path, Sim_CSX), FDTD, CSX);",
        "RunOpenEMS(Sim_Path, Sim_CSX);",
        "freq = linspace(f_start, f_stop, 401);",
        "port = calcPort(port, Sim_Path, freq, 'RefImpedance', 50);",
        "s11 = port{1}.uf.ref ./ port{1}.uf.inc;",
        "s21 = port{2}.uf.ref ./ port{1}.uf.inc;",
        "fid = fopen('openems_result.s2p', 'w'); fprintf(fid, '# Hz S RI R 50\\n');",
        "for k=1:numel(freq)",
        "  fprintf(fid, '%.12e %.12e %.12e %.12e %.12e %.12e %.12e %.12e %.12e\\n', freq(k), real(s11(k)), imag(s11(k)), real(s21(k)), imag(s21(k)), real(s21(k)), imag(s21(k)), real(s11(k)), imag(s11(k)));",
        "end; fclose(fid);",
        "fid = fopen('openems_metrics.csv', 'w');",
        "fprintf(fid, 'frequency_hz,z0_real,z0_imag,s11_real,s11_imag,s21_real,s21_imag\\n');",
        "for k=1:numel(freq)",
        "  fprintf(fid, '%.12e,%.12e,%.12e,%.12e,%.12e,%.12e,%.12e\\n', freq(k), real(port{1}.ZL(k)), imag(port{1}.ZL(k)), real(s11(k)), imag(s11(k)), real(s21(k)), imag(s21(k)));",
        "end; fclose(fid);",
    ]
    return "\n".join(lines) + "\n"


def prepare_spiral_fasthenry(
    spec: LayoutSpec, geometry: Geometry, technology: Technology, output_dir: str | Path
) -> SimulationResult:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    points = geometry.metadata.get("centerline_points_um")
    if not isinstance(points, list) or len(points) < 2:
        return SimulationResult(
            status="failed",
            solver="FastHenry",
            readiness_level=1,
            reason="Continuous centerline metadata is missing.",
            output_dir=out,
        )
    width = float(geometry.metadata["trace_width_um"])
    thickness = float(geometry.metadata["thickness_um"])
    conductivity = float(geometry.metadata.get("conductivity_s_per_m", 5.8e7))
    # FastHenry converts sigma to S/m by dividing by the input length unit.
    # In a .units um deck, 5.8e7 S/m must therefore be written as 58, not 5.8e4.
    lines = [
        "* Text-to-Layout square spiral",
        ".units um",
        f".default sigma={conductivity * 1e-6:.9g}",
    ]
    for index, point in enumerate(points, 1):
        x, y = point
        lines.append(f"N{index} x={x:.9g} y={y:.9g} z=0")
    for index in range(1, len(points)):
        lines.append(f"E{index} N{index} N{index + 1} w={width:.9g} h={thickness:.9g}")
    lines.extend((f".external N1 N{len(points)}", ".freq fmin=1e6 fmax=1e10 ndec=20", ".end"))
    input_path = out / "spiral.inp"
    input_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    warnings = (
        "A prepared deck alone is not evidence; retained Zc.mat and logs are required.",
        f"Normal-metal conductivity={conductivity:.9g} S/m and thickness={thickness:.9g} um; "
        "replace these assumptions with process data. Kinetic inductance is not modeled.",
    )
    manifest = _write_manifest(
        out, "FastHenry", spec.component, ("inductance", "resistance", "Q"), warnings
    )
    return SimulationResult(
        status="input_files_prepared",
        solver="FastHenry",
        readiness_level=2,
        reason="A continuous centerline and conductor cross-section were written as FastHenry input.",
        output_dir=out,
        artifacts={"input": str(input_path), "manifest": str(manifest)},
        warnings=warnings,
    )


def prepare_squid_plan(
    spec: LayoutSpec, geometry: Geometry, output_dir: str | Path
) -> SimulationResult:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    warnings = (
        "The two JJ polygons are generic process placeholders.",
        "No loop-inductance or Josephson simulation is valid until a foundry stack, Ic, and thickness are supplied.",
    )
    manifest = _write_manifest(
        out, "planned:FastHenry+Josephson-circuit-solver", spec.component, (), warnings, level=1
    )
    return SimulationResult(
        status="planned",
        solver="FastHenry + Josephson circuit solver",
        readiness_level=1,
        reason="Geometry exists, but process-specific junction and conductor parameters are absent.",
        output_dir=out,
        artifacts={"manifest": str(manifest)},
        warnings=warnings,
    )


def _write_manifest(
    out: Path,
    solver: str,
    component: str,
    expected: tuple[str, ...],
    warnings: tuple[str, ...],
    *,
    level: int = 2,
) -> Path:
    target = out / "simulation_manifest.json"
    data: dict[str, Any] = {
        "status": "input_files_prepared" if level >= 2 else "planned",
        "solver": solver,
        "component": component,
        "readiness_level": level,
        "expected_outputs": list(expected),
        "warnings": list(warnings),
        "solver_executed": False,
    }
    target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return target
