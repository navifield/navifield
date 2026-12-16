# Loading results by solver

All scripts in this skill accept anything `pyvista.read` can open, plus the special cases below.

## OpenFOAM
- Create an empty marker file `case.foam` in the case directory and read it: `pv.POpenFOAMReader("case/case.foam")`. Set `reader.set_active_time_value(t)` for a time step (`reader.time_values` lists them); `reader.enable_all_patch_arrays()` to get boundary patches (`boundary` block, one sub-block per patch — use these for the domain figure).
- Decomposed cases: `reader.case_type = "decomposed"`, or run `reconstructPar` first.
- Cell data is the native solution; convert with `cell_data_to_point_data()` for smooth contours and streamlines, but compute integrals from cell data.
- `p` is kinematic (m²/s²) for incompressible solvers (simpleFoam, pisoFoam, pimpleFoam, icoFoam); multiply by ρ for Pa. Compressible solvers store Pa. `p_rgh` excludes the hydrostatic part.
- 2D cases have one cell in the empty direction; slice at its mid-plane.
- `foamToVTK` is an alternative that writes VTK files per time step.

## CalculiX (.frd / .dat)
- PyVista cannot read `.frd`. Convert with `ccx2paraview` (`pip install ccx2paraview`, then `ccx2paraview job.frd vtu`) and read the `.vtu`.
- Field names after conversion: `U` (displacement), `S` (stress tensor), `NT`/`NT11` (temperature), `RF` (reaction force). Units are whatever the deck used — CalculiX is unit-agnostic; check the material cards.
- For structural results show the deformed shape (`warp_by_vector`) with the scale factor stated, plus the undeformed outline.
- NaviField's fin example reads `.dat` with `navifield fin read`; use that for the numbers and the converted `.vtu` for pictures.

## SU2
- Volume output `flow.vtu` (or `.vtk`) and surface output `surface_flow.vtu`; set `OUTPUT_FILES= (RESTART, PARAVIEW, SURFACE_PARAVIEW)`. Fields are named `Velocity`, `Pressure`, `Pressure_Coefficient`, etc. Non-dimensional if `REF_DIMENSIONALIZATION` says so.

## Fluent / CGNS / Star
- Export to CGNS or EnSight; `pv.read("file.cgns")` (needs VTK built with CGNS, standard in wheels) or `pv.get_reader` for `.case`.

## Elmer, FEniCS/DOLFINx, MOOSE, OpenGeoSys
- Elmer: `.vtu` from `ResultOutputSolver`. DOLFINx: write with `VTXWriter`/`XDMFFile`; read `.bp` with `pv.read` (ADIOS2 reader) or XDMF via `meshio`. MOOSE: Exodus `.e` via `pv.read`. OpenGeoSys: `.vtu`/`.pvd`.

## NaviField run folders
- The solver writes its fields into the run's case directory (the `--cwd` given to `navifield run`, e.g. OpenFOAM time folders); load them from there.
- `navifield show --project P --rid r001 --full` prints the run record: program, arguments, exit code, input snapshot. Use it to state the solver, version and run ID in captions. The record itself is `.navifield/runs/<rid>/manifest.json`; the native log is `result/<rid>/native.log`.
- `navifield report --project P --rid r001 --plots` draws the residual and monitor history into `report/<rid>/`: use it for the convergence check in step 1 and keep field figures beside it, e.g. in `report/<rid>/figures/`.

## Exported VTK (.vtm, .vtu)
- Keep the wall patches when exporting: a `.vtm` whose largest block is the volume and whose surface blocks carry patch names (`foamToVTK`, ParaView "Save Data" of a multiblock) gives surface Cp, patch-coloured geometry and symmetry detection. A lone `.vtu` volume only allows a guessed, stair-stepped body.
- Name the symmetry patch `sym…` (OpenFOAM `symmetryPlane` does) so half models are mirrored in 3D views.

## Field-location and naming pitfalls
- Point vs cell data: slices and streamlines need point data; integrals and min/max should use cell data.
- Vector fields may be split (`Ux`, `Uy`, `Uz`) — assemble them before computing magnitudes.
- Multi-block datasets (`MultiBlock`): the volume is usually the first block (`internalMesh` for OpenFOAM); combine or select explicitly, never plot the whole block tree blindly.
