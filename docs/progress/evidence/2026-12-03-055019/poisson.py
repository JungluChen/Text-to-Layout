"""Text-to-Layout FEniCS Poisson probe.

Solves -Delta u = 2*pi^2*sin(pi*x)*sin(pi*y) with u = 0 on the boundary
of the unit square, using DOLFINx 0.11.0 (continuous Lagrange elements
of degree 1 on a 32 x 32 triangular mesh, serial LU solve via PETSc).
The structure follows the upstream DOLFINx demo
`python/demo/demo_poisson.py` at v0.11.0 (blob
95c45b069cc490c1db5e2b36e3608a5e1ef500a7): unit-square mesh, function
space, Dirichlet boundary conditions located on the boundary facets,
UFL variational problem, `dolfinx.fem.petsc.LinearProblem` with a
preonly/LU solver. The right-hand side and boundary data are changed
to the sine case, whose exact solution u = sin(pi*x)*sin(pi*y) has
centre value 1.0 and L2 norm 0.5. Writes fenics_solution.json in the
working directory and prints one `fenics:` line per quantity.
"""

import json
import math
import time

import numpy as np
from mpi4py import MPI
from petsc4py.PETSc import ScalarType

import ufl
from dolfinx import fem, geometry, mesh
from dolfinx.fem.petsc import LinearProblem

NX = 32
NY = 32
EXACT_CENTER_VALUE = 1.0
EXACT_L2_NORM = 0.5


def main():
    started = time.perf_counter()
    comm = MPI.COMM_WORLD
    msh = mesh.create_unit_square(comm, NX, NY)
    V = fem.functionspace(msh, ("Lagrange", 1))
    tdim = msh.topology.dim
    fdim = tdim - 1
    facets = mesh.locate_entities_boundary(
        msh, dim=fdim, marker=lambda x: np.full(x.shape[1], True, dtype=bool)
    )
    dofs = fem.locate_dofs_topological(V=V, entity_dim=fdim, entities=facets)
    bc = fem.dirichletbc(value=ScalarType(0), dofs=dofs, V=V)
    u = ufl.TrialFunction(V)
    v = ufl.TestFunction(V)
    x = ufl.SpatialCoordinate(msh)
    f = 2 * math.pi**2 * ufl.sin(math.pi * x[0]) * ufl.sin(math.pi * x[1])
    a = ufl.inner(ufl.grad(u), ufl.grad(v)) * ufl.dx
    L = ufl.inner(f, v) * ufl.dx
    problem = LinearProblem(
        a,
        L,
        bcs=[bc],
        petsc_options_prefix="textlayout_fenics_",
        petsc_options={
            "ksp_type": "preonly",
            "pc_type": "lu",
            "ksp_error_if_not_converged": True,
        },
    )
    uh = problem.solve()
    assert isinstance(uh, fem.Function)

    u_ex = fem.Function(V)
    u_ex.interpolate(lambda x: np.sin(np.pi * x[0]) * np.sin(np.pi * x[1]))

    err_form = fem.form(ufl.inner(uh - u_ex, uh - u_ex) * ufl.dx)
    l2_error = math.sqrt(comm.allreduce(fem.assemble_scalar(err_form), op=MPI.SUM))
    norm_form = fem.form(ufl.inner(uh, uh) * ufl.dx)
    l2_norm = math.sqrt(comm.allreduce(fem.assemble_scalar(norm_form), op=MPI.SUM))

    points = np.array([[0.5, 0.5, 0.0]])
    bb_tree = geometry.bb_tree(msh, tdim)
    cell_candidates = geometry.compute_collisions_points(bb_tree, points)
    colliding_cells = geometry.compute_colliding_cells(msh, cell_candidates, points)
    cells = np.array([colliding_cells.links(0)[0]], dtype=np.int32)
    center_value = float(uh.eval(points, cells)[0])

    num_cells = int(msh.topology.index_map(tdim).size_global)
    num_vertices = int(msh.topology.index_map(0).size_global)
    num_dofs = int(V.dofmap.index_map.size_global)
    runtime = time.perf_counter() - started

    record = {
        "schema": "textlayout.fenics-solution.v1",
        "solver": "dolfinx",
        "dolfinx_version": "0.11.0",
        "case": "-Delta u = 2*pi^2*sin(pi*x)*sin(pi*y) on the unit square, "
        "u = 0 on the boundary; CG1, 32 x 32 triangles, serial LU (PETSc)",
        "mesh": {"nx": NX, "ny": NY, "cells": num_cells, "vertices": num_vertices},
        "dofs": num_dofs,
        "center_value": center_value,
        "exact_center_value": EXACT_CENTER_VALUE,
        "rel_center_error": abs(center_value - EXACT_CENTER_VALUE) / EXACT_CENTER_VALUE,
        "l2_norm": l2_norm,
        "exact_l2_norm": EXACT_L2_NORM,
        "rel_l2_error": abs(l2_norm - EXACT_L2_NORM) / EXACT_L2_NORM,
        "l2_error": l2_error,
        "rel_l2_error_norm": l2_error / EXACT_L2_NORM,
        "return_code": 0,
        "solver_success": True,
        "runtime_seconds": runtime,
    }
    with open("fenics_solution.json", "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=2)
        fh.write("\n")
    print(
        "fenics:, {}, {}, {}, {}, {}, {}, {}, {}".format(
            num_cells,
            num_vertices,
            num_dofs,
            repr(center_value),
            repr(l2_norm),
            repr(l2_error),
            repr(record["rel_center_error"]),
            repr(record["rel_l2_error"]),
        )
    )


if __name__ == "__main__":
    main()
