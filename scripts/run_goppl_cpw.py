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

Diagnostic ladder (2026-12-08 sweep, approaches 3/4): --length-um,
--box-x-um, --box-y-um and --ground-width-um vary the strip length, box
half-extents and ground-plane width at fixed mesh scale, to localise the
Palace-vs-conformal -18% (excess C' +48%): L2 (short strip, unchanged
box) discriminates effective-length vs excess-C'; B2 (longer box) tests
box loading; G100 (narrow grounds) tests the ground-to-PEC-wall contact;
V2000 (taller vacuum, via --vacuum-um) tests lid loading. All ladder
runs go to simulation/gallery-paper-devices/goppl-cpw-diag/<variant>/ --
never --out into the curated goppl-cpw* gallery dirs (the script
rewrites summary.md fresh and would destroy the F5 variant table).

Feedline variant (2026-12-08 sweep, approach 3): --coupling-gap-um
with --grounds-to-wall models the paper's end-coupled device — grounds
continuous to the box walls, centre conductor split by the gap (paper
Table 1: wg = 10 um) with feedline stubs to the walls. It tests whether
the open-end fringing (the strip end facing ~1 mm of bare substrate)
is what loads the model resonator: the continuous grounds pinch the end
field off to the gap region. Requires both flags together.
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
ATTR_OXIDE = 3
ATTR_METAL_SIGNAL = 10
ATTR_METAL_GROUND = 13
ATTR_PACKAGE_WALLS = 21
ATTR_PACKAGE_LID = 22

#: F5(d) two-layer stack: 550 nm thermal SiO2 (paper: eps 3.78; the PR #136
#: spec uses eps 3.9 -- see goppl_diagnostics.GOPPL_OXIDE_LAYER).
EPS_OXIDE = 3.9
OXIDE_THICKNESS_UM = 0.55


def closed_form_single_layer_ghz(length_um: float = LENGTH_UM) -> float:
    """Conformal single-layer Si eps_eff = 6.45 -> f0 = c/(2*l*sqrt(eps)).

    Uses eps = 11.9 (the value the 6.45 figure was derived with); the
    Palace model itself uses eps = 11.6, whose single-layer conformal
    value is 5.2480 GHz (eps_eff 6.30). The default length is the paper
    device; the ladder passes shorter lengths explicitly.
    """
    eps_eff = 6.45
    c_um_per_ns = 299_792.458
    return c_um_per_ns / (2.0 * length_um * math.sqrt(eps_eff))


def select_cpw_mode(
    modes: list[dict[str, object]], cpw_mode_index: int
) -> dict[str, object]:
    """Return the Palace mode identified as the CPW fundamental.

    ``modes`` is the parsed eig.csv list (``{"index": 1-based, ...}``).
    The CPW fundamental is NOT always ``modes[0]``: in the short-strip
    ladder runs the lowest mode is slotline-like and the CPW mode is
    mode 2 (VTU-identified: lambda/2 profile, ODD E_y parity), so the
    caller passes the field-inspected index explicitly. Raises when the
    requested index is absent instead of silently reporting another
    mode's frequency.
    """
    for mode in modes:
        if mode.get("index") == cpw_mode_index:
            return mode
    available = [mode.get("index") for mode in modes]
    raise ValueError(
        f"CPW mode index {cpw_mode_index} not among Palace modes {available}"
    )


def build_model(
    *,
    mesh_scale: float,
    solver_order: int,
    target_ghz: float,
    mode_count: int,
    floor_kind: str = "pec",
    oxide: bool = False,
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
    materials = [
        Material(name="silicon", permittivity=EPS_SI, loss_tangent=0.0),
        Material(name="vacuum", permittivity=1.0),
    ]
    volumes = [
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
    ]
    if oxide:
        # F5(d): 550 nm thermal SiO2 on top of the Si (paper eps 3.78;
        # PR #136 spec eps 3.9). Modelled as a patch under the CPW (see
        # build_mesh), not a full layer -- a 0.55 um layer over the whole
        # 13.656 x 2.4 mm box cannot be meshed with isotropic tets.
        materials.append(
            Material(name="silicon_dioxide", permittivity=EPS_OXIDE, loss_tangent=0.0)
        )
        volumes.append(
            Volume(
                name="oxide",
                attribute=ATTR_OXIDE,
                material="silicon_dioxide",
                # No 'oxide' role in the Volume literal; 'custom' is the
                # catch-all for non-substrate/vacuum volumes.
                role="custom",
                postprocess_energy=True,
            )
        )
    return FEMModel(
        name=f"goppl_cpw_lambda2_scale_{mesh_scale:g}",
        length_unit_m=1e-6,
        materials=materials,
        volumes=volumes,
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
    model: object,
    output_path: Path,
    *,
    substrate_um: float,
    vacuum_um: float,
    length_um: float = LENGTH_UM,
    box_x_um: float | None = None,
    box_y_um: float | None = None,
    ground_width_um: float | None = None,
    coupling_gap_um: float | None = None,
    feedline_end_um: float | None = None,
    grounds_to_wall: bool = False,
    oxide_patch_half_width_um: float | None = None,
    mesh_algorithm: int = 10,
) -> dict[str, object]:
    """Gmsh OCC mesh following the SQDMetal mesh_structure pattern.

    Ladder parameters (all default to the paper-faithful model):
    ``length_um`` is the strip length; ``box_x_um``/``box_y_um`` are the
    box half-extents (defaults: 1.2x the strip half-length / 1.2x the
    1000 um chip half-width); ``ground_width_um`` is the ground-plane
    width measured outward from the gap edge (default: grounds run to
    the box walls, as in the original model).
    ``coupling_gap_um`` (with ``grounds_to_wall``) models the paper's
    end-coupled device: the grounds run continuously to the box walls
    and the centre conductor is split by ``coupling_gap_um`` gaps
    (paper Table 1: wg = 10 um) with feedline stubs running to
    ``feedline_end_um`` (default: the box wall). Without feedlines the
    grounds must end at the strip ends — grounds to the wall with an
    open strip end made the slotline run to the walls and gave
    4.339 GHz in the first run.
    ``oxide_patch_half_width_um`` adds the F5(d) 550 nm SiO2 as a patch
    under the CPW (x: the strip extent, y: +/- the half-width, z:
    -0.55..0 um, eps 3.9). A full layer over the whole box cannot be
    meshed with isotropic tets; the patch captures the oxide energy,
    which is concentrated in the gaps and under the strip edges. The
    patch is meshed by the existing metal-distance field (it lies
    within 60 um of the metal curves); do NOT add a Box size field for
    it -- that exploded the mesh 9x (see the note at the field code).
    """
    import gmsh

    target = output_path.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    t = substrate_um
    half_l = length_um / 2.0
    chip_half_w = 1000.0
    box_x = box_x_um if box_x_um is not None else half_l * 1.2
    box_y = box_y_um if box_y_um is not None else chip_half_w * 1.2
    ground_outer = (
        WIDTH_UM / 2.0 + GAP_UM + ground_width_um
        if ground_width_um is not None
        else box_y
    )
    if ground_outer > box_y + 1e-9:
        raise ValueError(
            f"ground planes (outer edge {ground_outer} um) would extend "
            f"past the box wall (box_y {box_y} um)"
        )
    if coupling_gap_um is not None and not grounds_to_wall:
        raise ValueError(
            "coupling gaps require --grounds-to-wall: the paper's device "
            "has continuous grounds past the gap (a feedline without a "
            "ground return is unphysical)"
        )
    feed_end = box_x
    if feedline_end_um is not None:
        feed_end = feedline_end_um
        if coupling_gap_um is None:
            raise ValueError("--feedline-end-um needs --coupling-gap-um")
        if not half_l + coupling_gap_um < feed_end <= box_x:
            raise ValueError(
                f"feedline end {feed_end} um must lie between the gap "
                f"({half_l + coupling_gap_um} um) and the box wall ({box_x} um)"
            )
    ground_half = box_x if grounds_to_wall else half_l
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
        oxide_box = None
        if oxide_patch_half_width_um is not None:
            if oxide_patch_half_width_um <= WIDTH_UM / 2 + GAP_UM:
                raise ValueError(
                    "oxide patch half-width must exceed the gap outer edge "
                    f"({WIDTH_UM / 2 + GAP_UM} um) so it covers both slots"
                )
            oxide_box = occ.addBox(
                -half_l,
                -oxide_patch_half_width_um,
                -OXIDE_THICKNESS_UM,
                2 * half_l,
                2 * oxide_patch_half_width_um,
                OXIDE_THICKNESS_UM,
            )

        def plane_rect(x0: float, y0: float, x1: float, y1: float) -> tuple[int, int]:
            points = [occ.addPoint(x, y, 0.0) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
            wire = occ.addWire(
                [occ.addLine(points[i], points[(i + 1) % len(points)]) for i in range(len(points))]
            )
            return (2, occ.addPlaneSurface([wire]))

        strip = plane_rect(-half_l, -WIDTH_UM / 2, half_l, WIDTH_UM / 2)
        # Grounds are COEXTENSIVE with the strip, not the box, UNLESS the
        # feedline variant is on: if they ran to the PEC box walls with an
        # open strip end, the strip-end fringing field would continue
        # through the 23.2 um slot between the grounds to the walls, and the
        # resonator would be the full box length (13.656 mm) shorted at both
        # ends instead of the 11.380 mm open-ended CPW — that mistake gave
        # 4.339 GHz instead of ~5.19 GHz in the first run. With grounds
        # ending at the strip ends, the open ends fringe into bare
        # substrate/vacuum and the walls sit 1.14 mm away. (The ladder's
        # --ground-width-um narrows the grounds in y; the default runs
        # them to the box walls, as in the original model.)
        # The feedline variant is the exception: the paper's device is
        # end-coupled through 10 um gaps to a feedline whose grounds ARE
        # continuous past the gap, so the grounds run to the walls AND the
        # centre conductor continues as feedline stubs across the gaps.
        # The grounds then pinch the end field off to the gap region
        # instead of letting it fringe ~1 mm into bare substrate.
        ground_lo = plane_rect(-ground_half, -ground_outer, ground_half, -WIDTH_UM / 2 - GAP_UM)
        ground_hi = plane_rect(-ground_half, WIDTH_UM / 2 + GAP_UM, ground_half, ground_outer)
        metal_inputs = [strip, ground_lo, ground_hi]
        metal_attributes = [
            ATTR_METAL_SIGNAL,
            ATTR_METAL_GROUND,
            ATTR_METAL_GROUND,
        ]
        if coupling_gap_um is not None:
            gap = coupling_gap_um
            feed_lo = plane_rect(-feed_end, -WIDTH_UM / 2, -(half_l + gap), WIDTH_UM / 2)
            feed_hi = plane_rect(half_l + gap, -WIDTH_UM / 2, feed_end, WIDTH_UM / 2)
            metal_inputs += [feed_lo, feed_hi]
            metal_attributes += [ATTR_METAL_SIGNAL, ATTR_METAL_SIGNAL]
        volume_inputs = [(3, substrate), (3, vacuum)]
        volume_attributes = [ATTR_SUBSTRATE, ATTR_VACUUM]
        if oxide_box is not None:
            volume_inputs.append((3, oxide_box))
            volume_attributes.append(ATTR_OXIDE)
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
            ATTR_OXIDE: [],
        }
        for attribute, mapped in zip(volume_attributes, mapping[: len(volume_inputs)]):
            volume_groups[attribute].extend(tag for dim, tag in mapped if dim == 3)
        volume_groups = {a: sorted(set(v)) for a, v in volume_groups.items()}
        if oxide_box is not None:
            # occ.fragment reports the oxide patch in BOTH the substrate
            # and the oxide input mappings (the patch is a sub-volume of
            # the substrate box), so without this the oxide tets are
            # written under both physical tags 1 and 3 and Palace rejects
            # the mesh ("interior triangular face ... connecting three
            # elements"). The patch is oxide, not substrate: subtract its
            # volume tags from the substrate group before exporting.
            oxide_tags = set(volume_groups[ATTR_OXIDE])
            volume_groups[ATTR_SUBSTRATE] = [
                tag for tag in volume_groups[ATTR_SUBSTRATE] if tag not in oxide_tags
            ]
        # Guard: a volume must belong to exactly one physical group, or
        # the exported mesh contains duplicate elements. Fail here, where
        # the cause is visible, instead of in the solver's topology check.
        seen_group: dict[int, int] = {}
        for attribute, tags in volume_groups.items():
            for tag in tags:
                if tag in seen_group:
                    raise RuntimeError(
                        f"Gmsh volume {tag} is in both physical groups "
                        f"{seen_group[tag]} and {attribute}; refusing to "
                        "export a mesh with duplicate elements"
                    )
                seen_group[tag] = attribute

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
            *(
                [(3, ATTR_OXIDE, volume_groups[ATTR_OXIDE], "oxide")]
                if oxide_box is not None
                else []
            ),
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
        # NOTE: an earlier version added a Box size field capping the mesh
        # inside the oxide patch (bulk/40). It EXPLODED the mesh: 350,970
        # tets for a +/-30 um patch (substrate 267,697 + vacuum 144,847 +
        # oxide 123,148, 425 s meshing) vs 38,857 for the same model
        # without oxide -- the abrupt 40x size jump at the thin box
        # boundary forces a dense transition layer. The distance field
        # alone already refines the patch (it lies within 60 um of the
        # metal curves), so no Box field is used; see the sweep log.
        if fields:
            minimum = gmsh.model.mesh.field.add("Min")
            gmsh.model.mesh.field.setNumbers(minimum, "FieldsList", fields)
            gmsh.model.mesh.field.setAsBackgroundMesh(minimum)

        gmsh.option.setNumber("Mesh.MeshSizeMin", edge_size)
        gmsh.option.setNumber("Mesh.MeshSizeMax", bulk_size)
        gmsh.option.setNumber("Mesh.Algorithm3D", mesh_algorithm)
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
            "length_um": length_um,
            "box_x_um": box_x,
            "box_y_um": box_y,
            "ground_outer_um": ground_outer,
            "ground_half_um": ground_half,
            "coupling_gap_um": coupling_gap_um,
            "feedline_end_um": feed_end if coupling_gap_um is not None else None,
            "grounds_to_wall": grounds_to_wall,
            "oxide_patch_half_width_um": oxide_patch_half_width_um,
            "oxide_thickness_um": (
                OXIDE_THICKNESS_UM if oxide_patch_half_width_um is not None else None
            ),
            "eps_oxide": EPS_OXIDE if oxide_patch_half_width_um is not None else None,
        }
    finally:
        gmsh.finalize()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, help="output directory")
    parser.add_argument("--mesh-scale", type=float, default=1.0)
    parser.add_argument("--order", type=int, default=1)
    parser.add_argument(
        "--mesh-algorithm",
        type=int,
        default=10,
        help="Gmsh 3D meshing algorithm (default 10 = HXT). The 0.55 um "
        "oxide patch meshes conformally under HXT once the export is "
        "fixed (PR #139: the oxide tets were written under both "
        "physical tags 1 and 3, which Palace rejected as invalid "
        "topology); Delaunay (1) / Frontal (4) remain alternatives.",
    )
    parser.add_argument(
        "--target",
        type=float,
        default=4.0,
        help="eigensolver target GHz; set BELOW the expected fundamental "
        "(the shift-invert search finds modes above the target)",
    )
    parser.add_argument("--modes", type=int, default=4)
    parser.add_argument(
        "--cpw-mode-index",
        type=int,
        default=1,
        help="1-based Palace mode index of the CPW fundamental (default "
        "1). In short-strip runs modes[0] can be a slotline-like mode, "
        "so the CPW fundamental must be identified by field inspection "
        "(VTU: lambda/2 profile, ODD E_y parity) and passed explicitly; "
        "the reported f0 and comparison percentages are derived from it.",
    )
    parser.add_argument(
        "--cpw-mode-identification",
        type=str,
        default=None,
        help="how the CPW mode was identified (e.g. 'VTU: lambda/2 "
        "profile, ODD E_y parity'). Recorded in results.json; required "
        "when --cpw-mode-index is not 1.",
    )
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
    parser.add_argument(
        "--length-um",
        type=float,
        default=LENGTH_UM,
        help="strip length in um (paper: 11380). Ladder: halving it at "
        "fixed box discriminates effective-length vs excess-C'.",
    )
    parser.add_argument(
        "--box-x-um",
        type=float,
        default=None,
        help="box half-length in x in um (default: 1.2x the strip "
        "half-length). Ladder: enlarging it at fixed strip tests box loading.",
    )
    parser.add_argument(
        "--box-y-um",
        type=float,
        default=None,
        help="box half-width in y in um (default: 1200).",
    )
    parser.add_argument(
        "--ground-width-um",
        type=float,
        default=None,
        help="ground-plane width in um, measured outward from the gap "
        "edge (default: grounds run to the box walls). Ladder: narrowing "
        "it tests the ground-to-PEC-wall contact.",
    )
    parser.add_argument(
        "--coupling-gap-um",
        type=float,
        default=None,
        help="end-coupling gap in um (paper Table 1: wg = 10). Setting it "
        "adds feedline stubs across the gaps; requires --grounds-to-wall "
        "(the paper's device has continuous grounds past the gap). Tests "
        "whether the open-end fringing (not the coupling capacitance) is "
        "what loads the model resonator.",
    )
    parser.add_argument(
        "--feedline-end-um",
        type=float,
        default=None,
        help="|x| where the feedline stubs end in um (default: the box "
        "wall). Needs --coupling-gap-um.",
    )
    parser.add_argument(
        "--grounds-to-wall",
        action="store_true",
        help="grounds run the full box length in x instead of ending at "
        "the strip ends. Only valid with --coupling-gap-um (grounds to "
        "the wall with an open strip end gave 4.339 GHz in the first run).",
    )
    parser.add_argument(
        "--oxide-patch-half-width-um",
        type=float,
        default=None,
        help="F5(d): model the 550 nm thermal SiO2 (eps 3.9) as a patch "
        "under the CPW, +/- this half-width in y over the strip extent. "
        "A full layer over the whole box cannot be meshed with isotropic "
        "tets; the patch captures the oxide energy (concentrated in the "
        "gaps). The solve is heavy (patch adds ~40k tets at +/-30 um, "
        "~140k at +/-100 um) -- use GitHub Actions for the full run.",
    )
    args = parser.parse_args()
    if args.mesh_scale <= 0:
        parser.error("--mesh-scale must be positive")
    if args.order not in (1, 2):
        parser.error("--order must be 1 or 2")
    if args.length_um <= 0:
        parser.error("--length-um must be positive")
    if args.box_x_um is not None and args.box_x_um <= args.length_um / 2.0:
        parser.error("--box-x-um must exceed the strip half-length")
    if args.box_y_um is not None and args.box_y_um <= WIDTH_UM / 2.0 + GAP_UM:
        parser.error("--box-y-um must exceed the gap outer edge")
    if args.ground_width_um is not None and args.ground_width_um <= 0:
        parser.error("--ground-width-um must be positive")
    if args.coupling_gap_um is not None and args.coupling_gap_um <= 0:
        parser.error("--coupling-gap-um must be positive")
    if args.coupling_gap_um is not None and not args.grounds_to_wall:
        parser.error("--coupling-gap-um requires --grounds-to-wall")
    if args.grounds_to_wall and args.coupling_gap_um is None:
        parser.error("--grounds-to-wall requires --coupling-gap-um")
    if args.feedline_end_um is not None and args.coupling_gap_um is None:
        parser.error("--feedline-end-um requires --coupling-gap-um")
    if (
        args.oxide_patch_half_width_um is not None
        and args.oxide_patch_half_width_um <= WIDTH_UM / 2.0 + GAP_UM
    ):
        parser.error(
            "--oxide-patch-half-width-um must exceed the gap outer edge "
            f"({WIDTH_UM / 2.0 + GAP_UM} um)"
        )
    if args.cpw_mode_index < 1:
        parser.error("--cpw-mode-index must be >= 1")
    if args.cpw_mode_index != 1 and args.cpw_mode_identification is None:
        parser.error(
            "--cpw-mode-identification is required when --cpw-mode-index "
            "is not 1 (record how the CPW mode was identified)"
        )

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    model = build_model(
        mesh_scale=args.mesh_scale,
        solver_order=args.order,
        target_ghz=args.target,
        mode_count=args.modes,
        floor_kind="pmc_symmetry" if args.floor == "pmc" else "pec",
        oxide=args.oxide_patch_half_width_um is not None,
    )
    mesh_path = out / f"goppl_cpw_scale_{args.mesh_scale:g}.msh"
    mesh_info = build_mesh(
        model,
        mesh_path,
        substrate_um=args.substrate_um,
        vacuum_um=args.vacuum_um,
        length_um=args.length_um,
        box_x_um=args.box_x_um,
        box_y_um=args.box_y_um,
        ground_width_um=args.ground_width_um,
        coupling_gap_um=args.coupling_gap_um,
        feedline_end_um=args.feedline_end_um,
        grounds_to_wall=args.grounds_to_wall,
        oxide_patch_half_width_um=args.oxide_patch_half_width_um,
        mesh_algorithm=args.mesh_algorithm,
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
            "length_um": args.length_um,
            "width_um": WIDTH_UM,
            "gap_um": GAP_UM,
            "substrate_um": args.substrate_um,
            "vacuum_um": args.vacuum_um,
            "floor": args.floor,
            "eps_si": EPS_SI,
            "box_x_um": mesh_info["box_x_um"],
            "box_y_um": mesh_info["box_y_um"],
            "ground_outer_um": mesh_info["ground_outer_um"],
            "ground_half_um": mesh_info["ground_half_um"],
            "ground_width_um": args.ground_width_um,
            "coupling_gap_um": args.coupling_gap_um,
            "feedline_end_um": mesh_info["feedline_end_um"],
            "grounds_to_wall": args.grounds_to_wall,
            "oxide_patch_half_width_um": args.oxide_patch_half_width_um,
            "oxide_thickness_um": (
                OXIDE_THICKNESS_UM if args.oxide_patch_half_width_um is not None else None
            ),
            "eps_oxide": EPS_OXIDE if args.oxide_patch_half_width_um is not None else None,
            "oxide_modelled": args.oxide_patch_half_width_um is not None,
            "meander": "straight-line equivalent; paper meander not dimensioned",
        },
        "paper_measured_ghz": MEASURED_GHZ,
        "paper_simulated_ghz": PAPER_FEM_GHZ,
        "prior_openems_ghz": PRIOR_OPENEMS_GHZ,
        "closed_form_single_layer_ghz": closed_form_single_layer_ghz(args.length_um),
        "mesh_scale": args.mesh_scale,
        "solver_order": args.order,
        "mesh": mesh_info,
        "config": config_path.name,
    }
    modes: list[dict[str, object]] = []
    cpw_mode_identification = (
        args.cpw_mode_identification
        if args.cpw_mode_identification is not None
        else "lowest Palace mode (default; no field inspection recorded)"
    )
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
        # The reported f0 is the identified CPW fundamental, NOT
        # modes[0]: in short-strip runs modes[0] is slotline-like.
        # (No modes -> no f0, as before; select_cpw_mode raises on a
        # missing index rather than reporting another mode.)
        cpw_mode = select_cpw_mode(modes, args.cpw_mode_index) if modes else None
        if cpw_mode is not None:
            result["cpw_mode_index"] = args.cpw_mode_index
            result["cpw_mode_identification"] = cpw_mode_identification
        fundamental = cpw_mode["frequency_ghz"] if cpw_mode is not None else None
        if fundamental is not None:
            f = float(fundamental)  # type: ignore[arg-type]
            result["our_simulated_ghz"] = f
            result["error_vs_measured_pct"] = 100.0 * (f - MEASURED_GHZ) / MEASURED_GHZ
            result["error_vs_paper_sim_pct"] = 100.0 * (f - PAPER_FEM_GHZ) / PAPER_FEM_GHZ
            result["error_vs_prior_openems_pct"] = (
                100.0 * (f - PRIOR_OPENEMS_GHZ) / PRIOR_OPENEMS_GHZ
            )
            print(
                f"fundamental (CPW mode {args.cpw_mode_index}): {f:.4f} GHz "
                f"(vs measured {MEASURED_GHZ}: "
                f"{result['error_vs_measured_pct']:.2f}%)"
            )
    (out / "results.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    lines = [
        "# Goppl 2008 CPW lambda/2 resonator — Palace rerun",
        "",
        f"- Device: l = {args.length_um:.0f} um, w = {WIDTH_UM:.0f} um, "
        f"s = {GAP_UM} um, Si {args.substrate_um:.0f} um, eps_r = {EPS_SI} "
        "(Goppl et al. 2008, JAP 104, 113904, Table I).",
        f"- Box: half-length {mesh_info['box_x_um']:.0f} um, half-width "
        f"{mesh_info['box_y_um']:.0f} um; ground outer edge "
        f"{mesh_info['ground_outer_um']:.1f} um.",
        "- Ends: "
        + (
            f"coupling gap {args.coupling_gap_um:.0f} um, feedlines to "
            f"{mesh_info['feedline_end_um']:.0f} um, grounds to the walls."
            if args.coupling_gap_um is not None
            else "open ends, grounds coextensive with the strip."
        ),
        f"- Paper measured f0: {MEASURED_GHZ} GHz.",
        f"- Paper simulated f0 (double-layer FEM, eps_eff 5.22): "
        f"{PAPER_FEM_GHZ} GHz (-1.64% vs measured).",
        f"- Prior openEMS FDTD (single-layer Si): {PRIOR_OPENEMS_GHZ} GHz.",
        f"- Closed-form single-layer Si (eps_eff 6.45): {closed_form_single_layer_ghz(args.length_um):.4f} GHz.",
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
            marker = (
                " (CPW fundamental)"
                if m["index"] == result.get("cpw_mode_index")
                else ""
            )
            lines.append(
                f"- mode {m['index']}: {m['frequency_ghz']:.4f} GHz "
                f"(backward error {m['backward_error']:.2e}){marker}"
            )
        lines.append("")
        if "our_simulated_ghz" in result:
            lines += [
                f"Our simulated f0 (CPW mode {result['cpw_mode_index']}): "
                f"{result['our_simulated_ghz']:.4f} GHz; "
                f"error vs measured {result['error_vs_measured_pct']:.2f}%; "
                f"vs paper sim {result['error_vs_paper_sim_pct']:.2f}%; "
                f"vs prior openEMS {result['error_vs_prior_openems_pct']:.2f}%.",
                f"CPW mode identification: {result['cpw_mode_identification']}.",
                "",
            ]
    (out / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
