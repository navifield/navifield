---
name: cfd-postprocessing
description: Publication-quality post-processing of CFD and other field-simulation results (OpenFOAM, CalculiX, SU2, Fluent/CGNS exports, Elmer, FEniCS, any VTK/VTU/VTM/.foam data). Produces the figure set a good journal paper shows - computational domain with labelled boundaries, mesh overview and close-ups, representative cross-sections of velocity/pressure/temperature, well-seeded streamlines, profiles against reference data - with honest colormaps, units, non-dimensional scaling and a self-check before reporting. Use this whenever the user wants to visualize, plot, render, post-process, inspect or report simulation results, asks for contours, slices, streamlines, velocity or pressure fields, a mesh picture, figures for a paper or thesis, or says "show me the flow", even if they don't say "post-processing" and even for a quick look.
---

# CFD / simulation post-processing to paper standard

Choose panels that answer the engineering question. For a field study, locate the feature on the domain and mesh, show the relevant sections, then quantify the effect with profiles or integrals. For a history or station comparison, go directly to section 6. Apply the [pre-publication checklist](references/checklist.md) to quick looks as well as final figures. Flag incomplete convergence and unavailable data.

## Workflow

### 1. Inspect before drawing

Run `scripts/inspect_case.py <result>`. It loads the data (see `references/readers.md` for each solver's format) and prints a JSON summary: bounds, cell count and types, point/cell arrays with ranges, time steps, and boundary patches when the format has them.

From that summary, and from the case files if available, establish and write down:
- **Characteristic scales**: length L (diameter, channel height, chord), reference velocity U, reference pressure, Reynolds number. These drive the non-dimensional axes and colour scales. If you cannot find them, ask; do not invent them.
- **Units of every field** you will plot. OpenFOAM incompressible solvers store *kinematic* pressure p/ρ in m²/s², not Pa: say so or multiply by ρ. CalculiX temperatures are in whatever unit the deck used.
- **Is the solution trustworthy enough to show?** Look at residual/monitor history (e.g. NaviField `navifield report --project P --rid r001 --plots`, OpenFOAM `postProcessing/`, solver log). Note non-convergence in the caption rather than hiding it. Check for NaN/Inf and absurd ranges (negative absolute pressure, velocity >> expected).
- **Which time step** to show (final, or a time average for unsteady flow; say which).

### 2. Figure 1 — computational domain

Show the geometry as the reader needs to understand the setup:
- Outline of the domain, boundary patches coloured and labelled (inlet, outlet, walls, symmetry), a flow-direction arrow at the inlet, coordinate axes, and dimensions in units of L (e.g. "20D upstream, 40D downstream").
- Use a view that shows every boundary type; for 3D use an isometric view with the walls semi-transparent.
- Caption states the boundary conditions per patch and the reference scales.

### 3. Figure 2 — mesh

- Show an overview with visible cell edges and a close-up where resolution matters. Match a lettered box to each detail. Preserve aspect ratio, show the local scale and disclose any omitted edges.
- Caption: cell count, cell types, first-cell height or y+ range if a wall-bounded flow, and the mesh-independence evidence if any (or say it was not checked).

### 4. Field figures — representative cross-sections

Choose planes for a physical reason and state it in the caption. Typical choices:
- The symmetry plane or mid-plane containing the main flow direction (shows the whole development).
- Cross-flow planes at stations where something happens: before/inside/after an obstacle, at x/D = 1, 2, 5, 10 in a wake, at the end of a development length, at the outlet.
- Planes through the location of maxima found in step 1 (max velocity, min pressure, max temperature).
- Planes where reference data exist (measurement stations) so contours and profiles line up.

Per plane, show velocity magnitude and pressure (and temperature or the quantity the user cares about), side by side with identical geometry framing. Rules:
- **Colormaps**: sequential, perceptually uniform for magnitudes (`viridis`, `cividis`; `inferno` for temperature); diverging centred on a meaningful zero for signed quantities (`RdBu_r`/`coolwarm` for gauge pressure or Cp, a velocity component, vorticity). Never `jet`/`rainbow`: they invent boundaries that are not in the data.
- **Colour limits.** Match the quantity, units, reference and viewing window before sharing a scale. Start with the full range. If rare extremes obscure the feature, show a separate detail or disclose the clipping bounds, percentiles and overflow directions. Record the actual extrema. Check the final scale against the source data and the options used, especially after a custom `--clip`.
- **Non-dimensionalise**: x/L, U/U_ref, Cp = (p − p_ref)/(½ρU_ref²), θ = (T − T_ref)/ΔT. Label colour bars with symbol and unit, e.g. `|U|/U∞ (–)` or `p (Pa)`.
- Overlay geometry (solid bodies in grey) and a few contour lines on top of the colour field when gradients matter.
- Equal aspect ratio. **Crop to the physics**: a section through a body is framed around the body's cut (about 0.6 body sizes upstream, 1.6 downstream to show the wake, 0.8 to the sides); a cross-flow wake plane is framed around where the flow differs from the free stream. A full 50D domain, or a 3-chord wing in a 30-chord box, shows nothing.
- For an inclined free stream (an aircraft at incidence), plot secondary flow on cross-flow planes *relative to the free stream*; otherwise the free stream's own cross-component sweeps every line across the plane and hides the vortices.

### 5. Streamlines

Streamlines show topology (separation, recirculation, vortices, jets); they are only as good as their seeding.
- **2D / planes through the main flow**: seed along every edge where flow enters (with incidence that includes the lower edge) so each line runs continuously through the field, plus extra seeds wherever the flow reverses so recirculation bubbles are drawn; let lines stop where they would merge into another, instead of piling up into bands. Automatic density seeding (matplotlib's default) chops lines into fragments that form false seams, and its one-arrow-per-line puts arrows in a column that looks like a flow feature; leave arrows off and show the flow direction in the domain figure instead.
- **Cross-flow planes**: plot secondary-flow streamlines (in-plane components) only if they are a meaningful fraction of |U|; here automatic seeding is right, because vortices have no inlet.
- **3D**: seed deliberately — a line or rake upstream across the inlet for through-flow, a small sphere or disk inside recirculation zones, a plane just downstream of a body for wake vortices. Integrate both directions, enough length to cross the region of interest, render as tubes coloured by |U| with the body shown.
- Check the result: lines should not stop in mid-flow (raise max length / step count), should not leave the domain through walls, and should show the separation/reattachment you expect from the contours. If streamlines contradict the contours, investigate before publishing.
- For unsteady flow say whether these are instantaneous streamlines or of the mean field.

### 5b. 3D views of external flows (aircraft, cars, wheels, wings, buildings)

The 3D figure is the one readers remember, and the one most often done badly: a grey half-body with a dozen lines and two opaque rectangles. Good aerodynamics papers and workshop reports (high-lift, vehicle and wind-energy CFD) build it from the same elements:
- **Geometry and pressure.** Keep enough geometry visible to orient the reader. Only label the surface as Cp when the wall pressure and reference scales support it. Otherwise use neutral geometry or name the actual displayed field. Verify the symmetry plane and any component sign changes before mirroring. Label mirrored parts.
- **Many streamlines, draped over the body**, not a few rakes. Seed just upstream of area-weighted points on every component (share seeds equally between patches, so slats, flaps and nacelles get lines too, not just the fuselage), and integrate forward. The lines then hug each surface, show suction peaks as fast colours and roll into the tip vortices. Seeds across the inlet of a large domain mostly miss the body.
- **Vortex cores**: seed small discs at the vortex cores found on the first wake plane (local maxima of streamwise vorticity) and integrate both ways, so the tip and flap-edge vortices appear as twisted ropes. Add a Q-criterion iso-surface, translucent, as the vortex skeleton (level about 10% of the strong-vortex Q; ignore slow near-wall flow when picking it).
- **Wake planes.** Place sections normal to the flow downstream of the relevant trailing edge. Record the section positions, variable, scale and opacity. Check that foreground planes leave the body visible. For each isosurface record the extraction variable and threshold separately from its colouring field and units.
- **Frame the body, not the domain.** Clip streamlines to a box from just ahead of the body to the last wake plane; aim the camera at the body and the planes; 3/4 views from above-behind (the wake) and above-front (the suction side).
- **Two styles**: a white "paper" figure for the article, and a dark-gradient "showcase" figure (posters, talks, the cover image) with the vortex surfaces. Both carry the same colour bars with symbols. VTK fonts lack Greek letters and `|`, so write titles in ASCII (speed / U, vorticity_x L/U).
- Show the same wake planes as 2D figures (Cp0 and vorticity side by side, with secondary-flow streamlines) for the quantitative detail.

### 6. Quantitative figures

- Profiles along lines at the same stations as the planes, plotted against reference data (experiment as markers, other simulations as lines), with the reference cited in the caption.
- Report integral quantities with units, sign conventions and any imbalance. Use the case's acceptance criteria and state any missing checks.
- Use lines for continuous profiles and markers for discrete measurements. Preserve gaps, peaks and sign changes. Label time, iteration, phase or spatial position explicitly. State the sample count and the definition of any error bars or interval.
- Start bars at zero, group by case and label the difference direction and denominator. Use distinct markers or hatching for greyscale. Keep station IDs traceable to the underlying table.
- Prefer vector output for line and bar charts. Check labels and units at final publication width.

### 7. Self-check before reporting

Inspect every panel at reading size and apply `references/checklist.md`. Verify at least one representative value and the extrema against the original data. Check the formula behind each pressure label. In particular, when `cp0` is computed as total pressure minus reference static pressure divided by dynamic pressure, label it as a total-pressure coefficient. A loss requires an upstream and downstream comparison. Correct inconsistent generated labels before delivery.

Report to the user: each figure with a one-line caption (what, where, which time, colour range), the reference scales used, and anything that looked wrong.

## The bundled figure script

`scripts/cfd_figures.py` produces the standard set in one pass and writes a `figures.json` manifest (file, caption, field, colour range). Typical use:

```bash
python scripts/cfd_figures.py RESULT --out figures \
  --length 0.1 --velocity 1.0 --density 1.0 \
  --flow-axis x --plane z:mid --plane x:0.15 --plane x:0.3 \
  --seed-line "x=-0.15,y=-0.1:0.1,z=mid,n=40"
```

What it draws: the domain with boundary groups and the free-stream direction beside the body coloured by patch (or an in-plane sketch for 2D cases); the mesh on the first plane with an overview, the body section and a near-wall close-up at the leading edge; |U|/U and Cp on planes along the flow and Cp0 and streamwise vorticity on cross-flow planes, resampled on a regular grid (robust for polyhedral meshes), cropped to the body or wake, with streamlines; and the 3D views of section 5b. Boundary groups come from the solver's patches when the format has them (OpenFOAM), otherwise they are guessed from the bounding box (upstream/downstream face, lateral boundaries, body) — rename them from the case files in your captions.

Use it as the starting point, then adjust planes, seeds and crops for the physics — the defaults are generic, the paper figure is not. `--crop` (in units of L) matters most: a full domain makes the body tiny. Run `python scripts/cfd_figures.py --help` for all options. Dependencies: `pip install "navifield[plots]"` (or `pip install pyvista vtk matplotlib numpy`).

For an aircraft half model at incidence (the free-stream direction is measured on the inlet, so `--flow-axis` is just the main axis):

```bash
python scripts/cfd_figures.py case.vtm --out figs --length 0.53 --velocity 60.4 --density 1.13 \
  --p-ref 99685 --flow-axis x --plane y:-1.77 --plane x:3.9 --plane x:4.4
```

Everything else is chosen from the geometry: span stations through the body and wake planes behind it when no `--plane` is given, crops around the body section or the wake, draped seeds (`--seeds`, default 180) plus vortex-core seeds, mirroring when a `sym*` patch exists (without one, `--mirror y` uses the domain face the body runs into and `--mirror y:0` gives the position; the script prints a note when this looks necessary), and four 3D images (`--styles paper,showcase` × `--views rear,front`; also `side`, `top`). Override with `--wake-plane x:4.2` (repeatable), `--wake-crop "y=a:b,z=c:d"` (m), `--wake-field cp0|vortx|speed`, `--seed-line`/`--seed-box` (one per feature, replacing the draped seeds), `--q-level`, `--crop` (units of L, applies to every 2D plane) and `--plane-fields`. Surface Cp comes from the wall patches' pressure, so load data that keeps them (OpenFOAM case, or a `.vtm` with the volume and named patch blocks).

A one-cell-thick 2D case (e.g. OpenFOAM `empty` front/back) is detected automatically (or pass `--two-d`): the mid-plane only, no 3D streamtubes. Pass `--kinematic-pressure` for OpenFOAM incompressible solvers so Cp uses p/ρ correctly. The script's `p_ref` default is the mean on the upstream face, which is not the free-stream value when the inlet is close to a body; pass `--p-ref` when you know it.

## Reference files

- `references/readers.md` — how to load OpenFOAM, CalculiX (.frd), SU2, CGNS/Fluent, Elmer, FEniCS, NaviField run folders; field-location and unit pitfalls per solver.
- `references/checklist.md` — the pre-publication checklist and caption template.
