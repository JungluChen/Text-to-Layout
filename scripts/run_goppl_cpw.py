#!/usr/bin/env python3
"""Goppl 2008 lambda/2 CPW resonator (D1) — Palace eigenmode rerun.

Reproduces the 5.8491 GHz device from Goppl et al., J. Appl. Phys. 104,
113904 (2008), Table I: l = 11.380 mm, w = 10 um, s = 6.6 um, on a
500 um high-resistivity Si substrate. Single-layer Si (eps_r = 11.6, the
value the paper's own finite-element model used); the 550 nm thermal
oxide is NOT modelled — see the systematic note in summary.md. The
resonator is modelled straight (the paper's 11.38 mm line is meandered
to fit a 2x7 mm chip; the meander layout is not dimensioned in the
paper, and to first order f0 depends on length and eps_eff, not on the
fold shape). Open ends; PEC box 20% larger laterally, vacuum height =
substrate thickness, following the SQDMetal mesh pattern. The ground
planes end at the strip ends (they must NOT run to the PEC box walls:
in the first run they did, and the strip-end field continued through
the slot between the grounds to the walls, making a 13.656 mm resonator
shorted at both ends at 4.339 GHz instead of the 11.380 mm open-ended
CPW at ~5.19 GHz). The eigensolver target defaults to 4.0 GHz, below
the expected fundamental: the shift-invert search finds modes above
the target, so a target above the fundamental misses it.

Expected outcome: f0 ~ 5.19 GHz (single-layer Si conformal eps_eff =
6.45), i.e. about -11% vs the measured 5.8491 GHz — the same value the
prior openEMS FDTD run recorded (5.1895 GHz). The paper's own
double-layer FEM (Si + 550 nm SiO2, eps_eff = 5.22) gives 5.753 GHz
(-1.64%). This run is therefore a solver cross-check (Palace vs
openEMS), NOT a replication of the measured frequency; the oxide layer
is the documented dominant systematic.

Usage (Palace libs + Gmsh bindings must be importable; see docs):
    uv run python scripts/run_goppl_cpw.py --out simulation/gallery-paper-devices/goppl-cpw
    uv run python scripts/run_goppl_cpw.py --out ... --mesh-scale 2.0 --order 1

Writes meshes, configs, eig CSVs, results.json and summary.md under
the output directory. Deterministic: fixed geometry, fixed mesh seeds
(Gmsh single-threaded, RandomFactor 0), fixed solver tolerances.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

# Paper device (Goppl et al. 2008, Table I, 5.8491 GHz row).
LENGTH_UM = 11_380.0
WIDTH_UM = 10.0
GAP_UM = 6.6
SUBSTRATE_UM = 500.0
EPS_SI = 11.6  # paper FEM value
MEASURED_GHZ = 5.8491
PAPER_FEM_GHZ = 5.753  # paper FEM eps_eff 5.22 -> c/(2*l*sqrt(eps_eff))
PRIOR_OPENEMS_GHZ = 5.1895  # prior recorded openEMS FDTD, single-layer Si

ATTR_SUBSTRATE = 1
ATTR_VACUUM = 2
ATTR_METAL_SIGNAL = 10
ATTR_METAL_GROUND = 13
ATTR_PACKAGE_WALLS = 21
ATTR_PACKAGE_LID = 22


def closed_form_single_layer_ghz() -> float:
    """Conformal single-layer Si eps_eff = 6.45 -> f0 = c/(2*l*sqrt(eps))."""
    eps_eff = 6.45
    c_um_per_ns = 299_792.458
    return c_um_per_ns / (2.0 * LENGTH_UM * math.sqrt(eps_eff))


def build_model(
    *,
    mesh_scale: float,
    solver_order: int,
    target_ghz: float,
    mode_count: int,
    floor_kind: str = "pec",
) -> object:
    from textlayout.fem.model import (
        EigenmodeSolve,
        FEMModel,
        LocalRefinement,
        Material,
        MeshControl,
        MeshRegion,
        Surface,
        Volume,
    )

    bulk = 200.0 * mesh_scale
    mesh = MeshControl(
        characteristic_length=bulk,
        min_element_quality=0.01,
        refinements=[
            LocalRefinement(
                target="cpw_conductor_edges",
                characteristic_length=2.0 * mesh_scale,
                growth_distance=60.0,
            ),
        ],
    )
    return FEMModel(
        name=f"goppl_cpw_lambda2_scale_{mesh_scale:g}",
        length_unit_m=1e-6,
        materials=[
            Material(name="silicon", permittivity=EPS_SI, loss_tangent=0.0),
            Material(name="vacuum", permittivity=1.0),
        ],
        volumes=[
            Volume(
                name="substrate",
                attribute=ATTR_SUBSTRATE,
                material="silicon",
                role="substrate",
                postprocess_energy=True,
            ),
            Volume(
                name="vacuum",
                attribute=ATTR_VACUUM,
                material="vacuum",
                role="vacuum",
                postprocess_energy=True,
            ),
        ],
        surfaces=[
            Surface(
                name="metal_signal",
                attribute=ATTR_METAL_SIGNAL,
                kind="pec",
                role="superconducting_metal",
            ),
            Surface(
                name="metal_ground",
                attribute=ATTR_METAL_GROUND,
                kind="pec",
                role="superconducting_metal",
            ),
            Surface(
                name="package_walls",
                attribute=ATTR_PACKAGE_WALLS,
                # The floor is the PEC box bottom 500 um below the CPW; a
                # Dirichlet floor adds strip-to-floor capacitance through
                # the Si and loads f0 (see summary.md). "pmc_symmetry"
                # makes the package boundary a magnetic wall, which removes
                # that loading as a diagnostic for the semi-infinite case.
                kind=floor_kind,
                role="package_wall",
            ),
            Surface(name="lid", attribute=ATTR_PACKAGE_LID, kind="pec", role="lid"),
        ],
        lumped_ports=[],
        mesh_regions=[
            MeshRegion(name="cpw_conductor_edges", kind="conductor_edge", dimension=1),
        ],
        mesh=mesh,
        eigenmode=EigenmodeSolve(
            mode_count=mode_count,
            target_frequency_ghz=target_ghz,
            tolerance=1e-8,
            element_order=solver_order,
            linear_tolerance=1e-8,
            linear_max_iterations=200,
        ),
    )


def build_mesh(
    model: object, output_path: Path, *, substrate_um: float, vacuum_um: float
) -> dict[str, object]:
    """Gmsh OCC mesh following the SQDMetal mesh_structure pattern."""
    import gmsh

    target = output_path.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    t = substrate_um
    half_l = LENGTH_UM / 2.0
    chip_half_w = 1000.0
    box_x = half_l * 1.2
    box_y = chip_half_w * 1.2
    bulk_size = model.mesh.characteristic_length  # type: ignore[attr-defined]
    edge_size = 2.0 * (bulk_size / 200.0)

    started = time.perf_counter()
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("General.NumThreads", 1)
        gmsh.option.setNumber("Mesh.MaxNumThreads3D", 1)
        gmsh.option.setNumber("Mesh.RandomFactor", 0)
        gmsh.option.setNumber("Mesh.MshFileVersion", 2.2)
        gmsh.option.setNumber("Mesh.Binary", 0)
        gmsh.model.add(model.name)  # type: ignore[attr-defined]
        occ = gmsh.model.occ
        substrate = occ.addBox(-box_x, -box_y, -t, 2 * box_x, 2 * box_y, t)
        vacuum = occ.addBox(-box_x, -box_y, 0.0, 2 * box_x, 2 * box_y, vacuum_um)

        def plane_rect(x0: float, y0: float, x1: float, y1: float) -> tuple[int, int]:
            points = [occ.addPoint(x, y, 0.0) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
            wire = occ.addWire(
                [occ.addLine(points[i], points[(i + 1) % len(points)]) for i in range(len(points))]
            )
            return (2, occ.addPlaneSurface([wire]))

        strip = plane_rect(-half_l, -WIDTH_UM / 2, half_l, WIDTH_UM / 2)
        # Grounds are COEXTENSIVE with the strip, not the box: if they ran
        # to the PEC box walls, the strip-end fringing field would continue
        # through the 23.2 um slot between the grounds to the walls, and the
        # resonator would be the full box length (13.656 mm) shorted at both
        # ends instead of the 11.380 mm open-ended CPW — that mistake gave
        # 4.339 GHz instead of ~5.19 GHz in the first run. With grounds
        # ending at the strip ends, the open ends fringe into bare
        # substrate/vacuum and the walls sit 1.14 mm away.
        ground_lo = plane_rect(-half_l, -box_y, half_l, -WIDTH_UM / 2 - GAP_UM)
        ground_hi = plane_rect(-half_l, WIDTH_UM / 2 + GAP_UM, half_l, box_y)
        volume_inputs = [(3, substrate), (3, vacuum)]
        volume_attributes = [ATTR_SUBSTRATE, ATTR_VACUUM]
        metal_inputs = [strip, ground_lo, ground_hi]
        metal_attributes = [
            ATTR_METAL_SIGNAL,
            ATTR_METAL_GROUND,
            ATTR_METAL_GROUND,
        ]
        _, mapping = occ.fragment(volume_inputs, metal_inputs, removeObject=True, removeTool=True)
        occ.synchronize()

        def faces_of(mapped: list[tuple[int, int]]) -> list[int]:
            return sorted({tag for dim, tag in mapped if dim == 2})

        metal_surfaces: dict[int, list[int]] = {}
        for attr, mapped in zip(metal_attributes, mapping[len(volume_inputs) :]):
            metal_surfaces.setdefault(attr, []).extend(faces_of(mapped))
        metal_surfaces = {a: sorted(set(v)) for a, v in metal_surfaces.items() if v}
        if not metal_surfaces:
            raise RuntimeError("Gmsh projection produced no metal surfaces")

        volume_tags = sorted(tag for dim, tag in gmsh.model.getEntities(3) if dim == 3)
        volume_groups: dict[int, list[int]] = {
            ATTR_SUBSTRATE: [],
            ATTR_VACUUM: [],
        }
        for attribute, mapped in zip(volume_attributes, mapping[: len(volume_inputs)]):
            volume_groups[attribute].extend(tag for dim, tag in mapped if dim == 3)
        volume_groups = {a: sorted(set(v)) for a, v in volume_groups.items()}

        boundary_counts: dict[int, int] = {}
        for tag in volume_tags:
            for dim, surface in gmsh.model.getBoundary([(3, tag)], oriented=False):
                if dim == 2:
                    boundary_counts[surface] = boundary_counts.get(surface, 0) + 1
        all_metal = {tag for tags in metal_surfaces.values() for tag in tags}
        package: list[int] = []
        lid: list[int] = []
        tol = 1e-6
        for surface, count in sorted(boundary_counts.items()):
            if surface in all_metal:
                continue
            bbox = gmsh.model.getBoundingBox(2, surface)
            on_z0 = abs(bbox[2]) < tol and abs(bbox[5]) < tol
            if on_z0 and count >= 2:
                continue
            elif count == 1 and abs(bbox[5] - vacuum_um) < tol:
                lid.append(surface)
            elif count == 1:
                package.append(surface)

        physical: list[tuple[int, int, list[int], str]] = [
            (3, ATTR_SUBSTRATE, volume_groups[ATTR_SUBSTRATE], "substrate"),
            (3, ATTR_VACUUM, volume_groups[ATTR_VACUUM], "vacuum"),
            *((2, attr, tags, f"metal_{attr}") for attr, tags in sorted(metal_surfaces.items())),
            (2, ATTR_PACKAGE_WALLS, package, "package_walls"),
            (2, ATTR_PACKAGE_LID, lid, "lid"),
        ]
        for dimension, attribute, tags, name in physical:
            if not tags:
                raise RuntimeError(f"Gmsh projection produced no entities for {name}")
            gmsh.model.addPhysicalGroup(dimension, tags, attribute)
            gmsh.model.setPhysicalName(dimension, attribute, name)

        metal_curves = sorted(
            {
                tag
                for surface in all_metal
                for dim, tag in gmsh.model.getBoundary([(2, surface)], oriented=False)
                if dim == 1
            }
        )
        fields: list[int] = []
        if metal_curves:
            distance_field = gmsh.model.mesh.field.add("Distance")
            gmsh.model.mesh.field.setNumbers(distance_field, "CurvesList", metal_curves)
            field = gmsh.model.mesh.field.add("Threshold")
            gmsh.model.mesh.field.setNumber(field, "InField", distance_field)
            gmsh.model.mesh.field.setNumber(field, "SizeMin", edge_size)
            gmsh.model.mesh.field.setNumber(field, "SizeMax", bulk_size)
            gmsh.model.mesh.field.setNumber(
                field, "DistMin", min(max(edge_size * 2.0, 1.0), 60.0 * 0.8)
            )
            gmsh.model.mesh.field.setNumber(field, "DistMax", 60.0)
            fields.append(field)
        if fields:
            minimum = gmsh.model.mesh.field.add("Min")
            gmsh.model.mesh.field.setNumbers(minimum, "FieldsList", fields)
            gmsh.model.mesh.field.setAsBackgroundMesh(minimum)

        gmsh.option.setNumber("Mesh.MeshSizeMin", edge_size)
        gmsh.option.setNumber("Mesh.MeshSizeMax", bulk_size)
        gmsh.option.setNumber("Mesh.Algorithm3D", 10)
        gmsh.model.mesh.generate(3)
        types, element_tags, _ = gmsh.model.mesh.getElements(3)
        tetra_count = 0
        for element_type, tags in zip(types, element_tags):
            name = gmsh.model.mesh.getElementProperties(element_type)[0].lower()
            if "tetra" in name:
                tetra_count += len(tags)
        if not tetra_count:
            raise RuntimeError("Gmsh produced no tetrahedra")
        gmsh.write(str(target))
        return {
            "tetrahedra": tetra_count,
            "bulk_um": bulk_size,
            "edge_um": edge_size,
            "mesh_seconds": time.perf_counter() - started,
        }
    finally:
        gmsh.finalize()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, help="output directory")
    parser.add_argument("--mesh-scale", type=float, default=1.0)
    parser.add_argument("--order", type=int, default=1)
    parser.add_argument(
        "--target",
        type=float,
        default=4.0,
        help="eigensolver target GHz; set BELOW the expected fundamental "
        "(the shift-invert search finds modes above the target)",
    )
    parser.add_argument("--modes", type=int, default=4)
    parser.add_argument(
        "--substrate-um",
        type=float,
        default=500.0,
        help="substrate thickness in um (paper: 500). Deepening it tests "
        "the PEC-floor loading of the CPW mode.",
    )
    parser.add_argument(
        "--vacuum-um",
        type=float,
        default=500.0,
        help="vacuum height above the CPW in um.",
    )
    parser.add_argument(
        "--floor",
        choices=["pec", "pmc"],
        default="pec",
        help="package-boundary kind: pec (paper-faithful box) or pmc "
        "(diagnostic: removes the PEC-floor loading of the CPW mode).",
    )
    parser.add_argument(
        "--skip-palace", action="store_true", help="build mesh + config only, do not run Palace"
    )
    args = parser.parse_args()
    if args.mesh_scale <= 0:
        parser.error("--mesh-scale must be positive")
    if args.order not in (1, 2):
        parser.error("--order must be 1 or 2")

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    model = build_model(
        mesh_scale=args.mesh_scale,
        solver_order=args.order,
        target_ghz=args.target,
        mode_count=args.modes,
        floor_kind="pmc_symmetry" if args.floor == "pmc" else "pec",
    )
    mesh_path = out / f"goppl_cpw_scale_{args.mesh_scale:g}.msh"
    mesh_info = build_mesh(
        model, mesh_path, substrate_um=args.substrate_um, vacuum_um=args.vacuum_um
    )
    print(
        f"mesh: {mesh_info['tetrahedra']} tets, "
        f"bulk {mesh_info['bulk_um']} um, edge {mesh_info['edge_um']} um, "
        f"{mesh_info['mesh_seconds']:.1f}s"
    )

    from textlayout.solvers.palace.config import build_eigenmode_config

    # run_palace passes only the config file NAME to Palace, so the config
    # and the mesh must both live in the run directory.
    run_dir = out / f"run_scale_{args.mesh_scale:g}"
    run_dir.mkdir(parents=True, exist_ok=True)
    run_mesh_path = run_dir / mesh_path.name
    run_mesh_path.write_bytes(mesh_path.read_bytes())
    config = build_eigenmode_config(model, mesh_filename=mesh_path.name, output_dir=".")
    config_path = out / f"config_scale_{args.mesh_scale:g}.json"
    config_text = json.dumps(config, indent=2, sort_keys=True) + "\n"
    config_path.write_text(config_text, encoding="utf-8")
    run_config_path = run_dir / config_path.name
    run_config_path.write_text(config_text, encoding="utf-8")

    result: dict[str, object] = {
        "device": "Goppl et al. 2008, JAP 104, 113904, Table I (5.8491 GHz row)",
        # F1 error taxonomy: the Palace value disagrees with measurement by
        # -27%, and the residual gap vs the single-layer conformal/openEMS
        # value (-17.8%) is an unresolved modelling systematic -- the cause
        # is not yet localised, so no error bound can be justified and the
        # value must not be quoted as the device frequency.
        "error_class": "modelling",
        "error_bound_pct": None,
        "error_bound_reason": (
            "UNRESOLVED_SYSTEMATIC: residual gap vs the single-layer "
            "conformal/openEMS value is not yet localised; do not quote "
            "4.2677 GHz as the device frequency"
        ),
        "geometry": {
            "length_um": LENGTH_UM,
            "width_um": WIDTH_UM,
            "gap_um": GAP_UM,
            "substrate_um": args.substrate_um,
            "vacuum_um": args.vacuum_um,
            "floor": args.floor,
            "eps_si": EPS_SI,
            "oxide_modelled": False,
            "meander": "straight-line equivalent; paper meander not dimensioned",
        },
        "paper_measured_ghz": MEASURED_GHZ,
        "paper_simulated_ghz": PAPER_FEM_GHZ,
        "prior_openems_ghz": PRIOR_OPENEMS_GHZ,
        "closed_form_single_layer_ghz": closed_form_single_layer_ghz(),
        "mesh_scale": args.mesh_scale,
        "solver_order": args.order,
        "mesh": mesh_info,
        "config": config_path.name,
    }
    modes: list[dict[str, object]] = []
    if not args.skip_palace:
        from textlayout.solvers.palace.capability import detect_palace
        from textlayout.solvers.palace.parser import parse_eigenmodes
        from textlayout.solvers.palace.runner import run_palace

        capability = detect_palace()
        run = run_palace(
            capability, run_config_path, cwd=run_dir, timeout_seconds=7200.0
        )
        eig_csv = run_dir / "eig.csv"
        if not eig_csv.is_file():
            # Palace writes eig.csv inside the Problem Output directory;
            # with a non-"." output that is a subdirectory of the run dir.
            subdirs = sorted(run_dir.glob("*/eig.csv"))
            if subdirs:
                eig_csv = subdirs[0]
        if run.return_code != 0 or not eig_csv.is_file():
            raise RuntimeError(
                f"Palace exit {run.return_code}; eig.csv present: {eig_csv.is_file()}"
            )
        parsed = parse_eigenmodes(eig_csv)
        modes = [
            {
                "index": m.index,
                "frequency_ghz": m.frequency_ghz,
                "backward_error": m.backward_error,
                "absolute_error": m.absolute_error,
            }
            for m in parsed
        ]
        result["palace_return_code"] = run.return_code
        result["palace_seconds"] = run.runtime_seconds
        result["modes"] = modes
        fundamental = modes[0]["frequency_ghz"] if modes else None
        if fundamental is not None:
            f = float(fundamental)  # type: ignore[arg-type]
            result["our_simulated_ghz"] = f
            result["error_vs_measured_pct"] = 100.0 * (f - MEASURED_GHZ) / MEASURED_GHZ
            result["error_vs_paper_sim_pct"] = 100.0 * (f - PAPER_FEM_GHZ) / PAPER_FEM_GHZ
            result["error_vs_prior_openems_pct"] = (
                100.0 * (f - PRIOR_OPENEMS_GHZ) / PRIOR_OPENEMS_GHZ
            )
            print(
                f"fundamental: {f:.4f} GHz "
                f"(vs measured {MEASURED_GHZ}: "
                f"{result['error_vs_measured_pct']:.2f}%)"
            )
    (out / "results.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    lines = [
        "# Goppl 2008 CPW lambda/2 resonator — Palace rerun",
        "",
        f"- Device: l = {LENGTH_UM:.0f} um, w = {WIDTH_UM:.0f} um, "
        f"s = {GAP_UM} um, Si {args.substrate_um:.0f} um, eps_r = {EPS_SI} "
        "(Goppl et al. 2008, JAP 104, 113904, Table I).",
        f"- Paper measured f0: {MEASURED_GHZ} GHz.",
        f"- Paper simulated f0 (double-layer FEM, eps_eff 5.22): "
        f"{PAPER_FEM_GHZ} GHz (-1.64% vs measured).",
        f"- Prior openEMS FDTD (single-layer Si): {PRIOR_OPENEMS_GHZ} GHz.",
        f"- Closed-form single-layer Si (eps_eff 6.45): {closed_form_single_layer_ghz():.4f} GHz.",
        f"- Mesh: {mesh_info['tetrahedra']} tets, bulk "
        f"{mesh_info['bulk_um']} um, edge {mesh_info['edge_um']} um, "
        f"scale {args.mesh_scale}, order {args.order}.",
        "- Error taxonomy: error_class=modelling, error_bound_pct=null "
        "(UNRESOLVED_SYSTEMATIC: residual gap vs the single-layer "
        "conformal/openEMS value is not yet localised; do not quote "
        "4.2677 GHz as the device frequency).",
        "",
        "## Systematic note",
        "",
        "The 550 nm thermal oxide is NOT modelled: a 0.55 um layer over an",
        "11.38 mm device cannot be meshed at the CPW edge size without an",
        "explosion in element count. The oxide pulls field out of the Si",
        "(eps 3.78 vs 11.6) and lowers eps_eff from 6.45 to 5.22, which is",
        "the whole -11% gap between the single-layer value (~5.19 GHz) and",
        "the measured 5.8491 GHz. The paper's own FEM bridges the gap",
        "(-1.64%). This run is therefore a solver cross-check (Palace vs",
        "prior openEMS), not a replication of the measured frequency. The",
        "resonator is modelled straight; the paper's meander fold shape is",
        "not dimensioned in the paper and affects f0 only at second order.",
        "",
    ]
    if modes:
        lines += ["## Palace modes", ""]
        for m in modes:
            lines.append(
                f"- mode {m['index']}: {m['frequency_ghz']:.4f} GHz "
                f"(backward error {m['backward_error']:.2e})"
            )
        lines.append("")
        if "our_simulated_ghz" in result:
            lines += [
                f"Our simulated f0: {result['our_simulated_ghz']:.4f} GHz; "
                f"error vs measured {result['error_vs_measured_pct']:.2f}%; "
                f"vs paper sim {result['error_vs_paper_sim_pct']:.2f}%; "
                f"vs prior openEMS {result['error_vs_prior_openems_pct']:.2f}%.",
                "",
            ]
    (out / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
