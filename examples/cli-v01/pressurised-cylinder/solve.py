"""Solve a thick cylinder under internal pressure with DOLFINx and save what it computes.

Plane strain, SI units. A quarter of the cross-section is solved on three meshes, each
twice as fine as the last. This script does not know the exact answer: check.py does.

    python solve.py work/cylinder                        # PETSc
    python solve.py work/cylinder --solver superlu_dist  # parallel, no PETSc
    python solve.py work/cylinder --solver scipy         # one process, no PETSc
"""

import argparse
import json
from pathlib import Path

import dolfinx
import numpy as np
import ufl
from dolfinx import fem, la, mesh
from mpi4py import MPI

INNER_RADIUS, OUTER_RADIUS = 0.05, 0.10  # m
PRESSURE = 100e6  # Pa, on the inner wall
YOUNG_MODULUS, POISSON_RATIO = 200e9, 0.3
RADIAL_CELLS = (4, 8, 16)
INNER_WALL, SYMMETRY_X, SYMMETRY_Y = 1, 2, 3


def quarter_ring(radial_cells):
    """Draw a rectangle in (radius, angle), then bend it into a quarter ring.

    The cells are second order, so their edges follow the round walls.
    """
    flat = mesh.create_rectangle(
        MPI.COMM_WORLD,
        [[INNER_RADIUS, 0.0], [OUTER_RADIUS, np.pi / 2]],
        [radial_cells, 2 * radial_cells],
        mesh.CellType.quadrilateral,
    )
    ring = fem.interpolate_geometry(flat, fem.coordinate_element(mesh.CellType.quadrilateral, 2))
    points = ring.geometry.x
    radius, angle = points[:, 0].copy(), points[:, 1].copy()
    points[:, 0], points[:, 1] = radius * np.cos(angle), radius * np.sin(angle)
    return ring


def tag_walls(ring):
    """Mark the loaded inner wall and the two symmetry planes. The outer wall is free."""
    walls = {
        INNER_WALL: lambda x: np.isclose(np.hypot(x[0], x[1]), INNER_RADIUS),
        SYMMETRY_X: lambda x: np.isclose(x[0], 0.0),
        SYMMETRY_Y: lambda x: np.isclose(x[1], 0.0),
    }
    dim = ring.topology.dim - 1
    found = {tag: mesh.locate_entities_boundary(ring, dim, where) for tag, where in walls.items()}
    facets = np.concatenate(list(found.values()))
    tags = np.concatenate([np.full(len(f), tag, dtype=np.int32) for tag, f in found.items()])
    order = np.argsort(facets)
    return mesh.meshtags(ring, dim, facets[order], tags[order])


def strain(u):
    """Plane strain as a 3 x 3 tensor: nothing stretches along the axis."""
    e = ufl.sym(ufl.grad(u))
    return ufl.as_tensor([[e[0, 0], e[0, 1], 0], [e[1, 0], e[1, 1], 0], [0, 0, 0]])


def stress(u):
    """Hooke's law. The axial stress is not zero, and von Mises needs it."""
    shear = YOUNG_MODULUS / (2 * (1 + POISSON_RATIO))
    lame = YOUNG_MODULUS * POISSON_RATIO / ((1 + POISSON_RATIO) * (1 - 2 * POISSON_RATIO))
    return lame * ufl.tr(strain(u)) * ufl.Identity(3) + 2 * shear * strain(u)


def von_mises(u):
    s = stress(u)
    deviator = s - ufl.tr(s) / 3 * ufl.Identity(3)
    return ufl.sqrt(1.5 * ufl.inner(deviator, deviator))


def solve_petsc(a, L, bcs):
    from dolfinx.fem.petsc import LinearProblem

    options = {
        "ksp_type": "preonly",
        "pc_type": "lu",
        "pc_factor_mat_solver_type": "mumps",
        "ksp_error_if_not_converged": True,
    }
    return LinearProblem(
        a, L, bcs=bcs, petsc_options_prefix="cylinder_", petsc_options=options
    ).solve()


def solve_superlu_dist(a, L, bcs):
    if not dolfinx.has_superlu_dist:
        raise SystemExit("This DOLFINx was built without SuperLU_DIST. Use --solver scipy.")
    from dolfinx.fem.problems import LinearProblem

    return LinearProblem(a, L, bcs=bcs).solve()


def solve_scipy(a, L, bcs):
    if MPI.COMM_WORLD.size > 1:
        raise SystemExit("The SciPy solver works on one process only. Run without mpirun.")
    from scipy.sparse.linalg import spsolve

    displacement = fem.Function(L.arguments()[0].ufl_function_space())
    a, L = fem.form(a), fem.form(L)
    A = fem.assemble_matrix(a, bcs)
    A.scatter_reverse()
    b = fem.assemble_vector(L)
    fem.apply_lifting(b.array, [a], [bcs])
    b.scatter_reverse(la.InsertMode.add)
    for bc in bcs:
        bc.set(b.array)
    displacement.x.array[:] = spsolve(A.to_scipy().tocsc(), b.array)
    return displacement


SOLVERS = {"petsc": solve_petsc, "superlu_dist": solve_superlu_dist, "scipy": solve_scipy}


def nodal_values(function):
    """Collect [x, y, value, ...] for every node on process 0."""
    space = function.function_space
    owned = space.dofmap.index_map.size_local
    size = space.dofmap.index_map_bs
    points = space.tabulate_dof_coordinates()[:owned, :2]
    values = function.x.array[: owned * size].reshape(owned, size)
    parts = space.mesh.comm.gather(np.hstack([points, values]), root=0)
    return np.vstack(parts).tolist() if parts else None


def solve_level(radial_cells, solver):
    ring = quarter_ring(radial_cells)
    tags = tag_walls(ring)
    V = fem.functionspace(ring, ("Lagrange", 2, (2,)))
    u, v = ufl.TrialFunction(V), ufl.TestFunction(V)
    ds = ufl.Measure("ds", domain=ring, subdomain_data=tags)

    # A symmetry plane stops motion across it and lets the material slide along it.
    bcs = []
    for tag, component in ((SYMMETRY_X, 0), (SYMMETRY_Y, 1)):
        dofs = fem.locate_dofs_topological(V.sub(component), tags.dim, tags.find(tag))
        bcs.append(fem.dirichletbc(dolfinx.default_scalar_type(0), dofs, V.sub(component)))

    # The normal points out of the metal, so pressure pushes against it.
    a = ufl.inner(stress(u), strain(v)) * ufl.dx
    L = -PRESSURE * ufl.inner(ufl.FacetNormal(ring), v) * ds(INNER_WALL)
    displacement = SOLVERS[solver](a, L, bcs)

    W = fem.functionspace(ring, ("Discontinuous Lagrange", 1))
    mises = fem.Function(W)
    mises.interpolate(fem.Expression(von_mises(displacement), W.element.interpolation_points))

    cut_force = fem.assemble_scalar(fem.form(stress(displacement)[1, 1] * ds(SYMMETRY_Y)))
    return {
        "radial_cells": radial_cells,
        "displacement": nodal_values(displacement),
        "von_mises": nodal_values(mises),
        "cut_force": float(np.real(ring.comm.allreduce(cut_force, op=MPI.SUM))),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("output", type=Path, help="folder for results.json")
    parser.add_argument("--solver", choices=SOLVERS, default="petsc")
    args = parser.parse_args()
    if np.issubdtype(dolfinx.default_scalar_type, np.complexfloating):
        raise SystemExit("This case needs a DOLFINx build with real numbers.")
    results = {
        "dolfinx_version": dolfinx.__version__,
        "solver": args.solver,
        "processes": MPI.COMM_WORLD.size,
        "levels": [solve_level(cells, args.solver) for cells in RADIAL_CELLS],
    }
    if MPI.COMM_WORLD.rank == 0:
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "results.json").write_text(json.dumps(results), encoding="utf-8")
        print(args.output / "results.json")


if __name__ == "__main__":
    main()
