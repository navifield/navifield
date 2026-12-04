---
name: cfd-postprocessing
description: Publication-quality post-processing of CFD and other field-simulation results (OpenFOAM, CalculiX, SU2, Fluent/CGNS exports, Elmer, FEniCS, any VTK/VTU/VTM/.foam data). Produces the figure set a good journal paper shows - computational domain with labelled boundaries, mesh overview and close-ups, representative cross-sections of velocity/pressure/temperature, well-seeded streamlines, profiles against reference data - with honest colormaps, units, non-dimensional scaling and a self-check before reporting. Use this whenever the user wants to visualize, plot, render, post-process, inspect or report simulation results, asks for contours, slices, streamlines, velocity or pressure fields, a mesh picture, figures for a paper or thesis, or says "show me the flow", even if they don't say "post-processing" and even for a quick look.
---

# CFD / simulation post-processing to paper standard

Good papers show results in a fixed order: first *what was computed* (domain, boundaries, mesh), then *the field* (planes chosen for a physical reason, streamlines that reveal the structure), then *the numbers* (profiles and integrals compared with a reference). A reader who skips the first step cannot trust the others, and a colourful picture of an unconverged or mislabelled field is worse than none. Follow that order every time, also for a "quick look": a quick look is the same figures at lower resolution, not different figures.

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

- Overview of the mesh on a representative plane (edges visible), plus at least one close-up of the region where resolution matters (wall boundary layer, wake, shear layer, gap, refinement zone).
- Caption: cell count, cell types, first-cell height or y+ range if a wall-bounded flow, and the mesh-independence evidence if any (or say it was not checked).

### 4. Field figures — representative cross-sections

Choose planes for a physical reason and state it in the caption. Typical choices:
- The symmetry plane or mid-plane containing the main flow direction (shows the whole development).
- Cross-flow planes at stations where something happens: before/inside/after an obstacle, at x/D = 1, 2, 5, 10 in a wake, at the end of a development length, at the outlet.
- Planes through the location of maxima found in step 1 (max velocity, min pressure, max temperature).
- Planes where reference data exist (measurement stations) so contours and profiles line up.

Per plane, show velocity magnitude and pressure (and temperature or the quantity the user cares about), side by side with identical geometry framing. Rules:
- **Colormaps**: sequential, perceptually uniform for magnitudes (`viridis`, `cividis`; `inferno` for temperature); diverging centred on a meaningful zero for signed quantities (`RdBu_r`/`coolwarm` for gauge pressure or Cp, a velocity component, vorticity). Never `jet`/`rainbow`: they invent boundaries that are not in the data.
- **Colour limits** fixed and shared across panels that will be compared (same quantity, different planes or cases); diverging maps centred on 0 (an asymmetric range around 0 is fine). Default to the full data range: the extremes are usually the physics (stagnation Cp = 1, suction peak, hot spot), and percentile clipping silently removes exactly those. Clip (e.g. 1st–99th percentile) only when a numerical singularity (corner, sharp edge) washes out the rest of the field, then say so in the caption and mark the colour bar with extend arrows.
- **Non-dimensionalise**: x/L, U/U_ref, Cp = (p − p_ref)/(½ρU_ref²), θ = (T − T_ref)/ΔT. Label colour bars with symbol and unit, e.g. `|U|/U∞ (–)` or `p (Pa)`.
- Overlay geometry (solid bodies in grey) and a few contour lines on top of the colour field when gradients matter.
- Equal aspect ratio. Crop to the region of interest; a full 50D domain makes a 1D cylinder invisible.

### 5. Streamlines

Streamlines show topology (separation, recirculation, vortices, jets); they are only as good as their seeding.
- **2D / planes through the main flow**: seed a rake just inside the upstream edge so each line runs continuously through the field, plus extra seeds wherever the flow reverses so recirculation bubbles are drawn. Automatic density seeding (matplotlib's default) chops lines into fragments that form false seams, and its one-arrow-per-line puts arrows in a column that looks like a flow feature; leave arrows off and show the flow direction in the domain figure instead.
- **Cross-flow planes**: plot secondary-flow streamlines (in-plane components) only if they are a meaningful fraction of |U|; here automatic seeding is right, because vortices have no inlet.
- **3D**: seed deliberately — a line or rake upstream across the inlet for through-flow, a small sphere or disk inside recirculation zones, a plane just downstream of a body for wake vortices. Integrate both directions, enough length to cross the region of interest, render as tubes coloured by |U| with the body shown.
- Check the result: lines should not stop in mid-flow (raise max length / step count), should not leave the domain through walls, and should show the separation/reattachment you expect from the contours. If streamlines contradict the contours, investigate before publishing.
- For unsteady flow say whether these are instantaneous streamlines or of the mean field.

### 5b. Combined 3D streamlines and cross-sections (vehicles, wheels, wings, bluff bodies)

For external aerodynamics (a full car, an F1 tyre or front wing, a building, a wing tip) the paper figure is a single 3D view combining three things, because each alone hides something: streamtubes show where the flow goes, wake cross-sections show what it lost, and the body surface shows where the loads come from. Make that view, *and* the same cross-sections as flat 2D figures, which carry the quantitative detail.
- **Seed at the feature, not the inlet**: a rake or box just ahead of the component (tyre, front-wing endplate, mirror, wing tip), or a small box at a separation line or contact patch. Seeds across the whole inlet of a full-car domain fill the picture with straight lines that never touch the car. For a full vehicle use several seed regions (front wing, front tyres, floor edge, rear wing tips) rather than one big rake.
- **Wake planes, normal to the flow**, just behind the component and further downstream (for example 0.25 and 1.5 component lengths behind; for a car, at the front axle, mid-floor, rear axle and one car length behind).
- **Colour by total-pressure coefficient Cp0** (1 in undisturbed flow, lower where energy was lost: wakes, separated flow, vortex cores). This is the standard vehicle-wake quantity. Use **streamwise vorticity ω·L/U** (diverging map) to find vortex cores and their sense of rotation. Show Cp0 and vorticity side by side on the 2D versions of the planes.
- **Draw only the part of each plane that differs from the free stream** (Cp0 a few percent below its free-stream value, or |ω| above a small fraction of its maximum), inside a faint frame marking the plane's extent. Full opaque planes hide the body and every plane behind them.
- **One colour scale for streamtubes and planes** when they show the same quantity, so a streamline turning dark as it passes through a vortex core reads directly. Colour the body by Cp with its own diverging scale.
- **Render planes unlit**: shading changes their colours, so they no longer match the colour bar.
- **Two views**: from upstream (body and seeds visible) and from downstream (the wake and its vortices). Add a side view when vertical motion matters (ride height, diffuser).

### 6. Quantitative figures

- Profiles along lines at the same stations as the planes, plotted against reference data (experiment as markers, other simulations as lines), with the reference cited in the caption.
- Integral quantities with units (pressure drop, drag/lift coefficients, Nusselt number, mass-flow balance in − out). A mass imbalance above ~0.1% of the inlet flow or an energy-balance error deserves a sentence.
- Line plots: vector output (PDF/SVG), axes with symbols and units, no chart junk.

### 7. Self-check before reporting

Open and look at every image you produced (use the Read tool on the PNG). Then confirm against `references/checklist.md`. Typical failures to catch: empty or all-one-colour slices (wrong plane position or wrong field association), colour bar without units, streamlines all bunched in one corner, labels overlapping, geometry missing, a plane placed outside the body of interest.

Report to the user: each figure with a one-line caption (what, where, which time, colour range), the reference scales used, and anything that looked wrong.

## The bundled figure script

`scripts/cfd_figures.py` produces the standard set in one pass and writes a `figures.json` manifest (file, caption, field, colour range). Typical use:

```bash
python scripts/cfd_figures.py RESULT --out figures \
  --length 0.1 --velocity 1.0 --density 1.0 \
  --flow-axis x --plane z:mid --plane x:0.15 --plane x:0.3 \
  --seed-line "x=-0.15,y=-0.1:0.1,z=mid,n=40"
```

What it draws: the domain (3D view from upstream with boundary groups, or an in-plane sketch for 2D cases), the mesh on the first plane as real cell edges with an overview and a close-up around the body, |U|/U and Cp (or p − p_ref) on each plane with shared full-range limits and the solid regions in grey, rake-seeded in-plane streamlines, and 3D streamtubes from the seed line. Boundary groups come from the solver's patches when the format has them (OpenFOAM), otherwise they are guessed from the bounding box (upstream/downstream face, lateral boundaries, body) — rename them from the case files in your captions.

Use it as the starting point, then adjust planes, seeds and crops for the physics — the defaults are generic, the paper figure is not. `--crop` (in units of L) matters most: a full domain makes the body tiny. Run `python scripts/cfd_figures.py --help` for all options. Dependencies: `pip install "navifield[plots]"` (or `pip install pyvista vtk matplotlib numpy`).

For the combined 3D view (section 5b), for example an isolated tyre with D = 0.66 m at 50 m/s:

```bash
python scripts/cfd_figures.py case/ --out figs --length 0.66 --velocity 50 --density 1.2 \
  --flow-axis x --plane y:0 --plane x:0.5 --plane-fields speed,cp0,vortx \
  --seed-box "x=-0.6:-0.55,y=-0.35:0.35,z=0.03:0.75,n=150" \
  --composite-plane x:0.5 --composite-plane x:1.4 --composite-view upstream,downstream
```

`--seed-box` and `--seed-line` repeat, one per feature. `--composite-field` picks cp0 (default), vortx, speed or cp. `--composite-crop "y=a:b,z=c:d"` sets the wake-plane region (default: one body size around the body). `--plane-threshold` changes what counts as "differs from the free stream". `--stream-color grey|speed` decouples the streamtube colour from the planes. Without `--composite-plane` and with a body, two wake planes are chosen automatically.

A one-cell-thick 2D case (e.g. OpenFOAM `empty` front/back) is detected automatically (or pass `--two-d`): the mid-plane only, no 3D streamtubes. Pass `--kinematic-pressure` for OpenFOAM incompressible solvers so Cp uses p/ρ correctly. The script's `p_ref` default is the mean on the upstream face, which is not the free-stream value when the inlet is close to a body; pass `--p-ref` when you know it.

## Reference files

- `references/readers.md` — how to load OpenFOAM, CalculiX (.frd), SU2, CGNS/Fluent, Elmer, FEniCS, NaviField run folders; field-location and unit pitfalls per solver.
- `references/checklist.md` — the pre-publication checklist and caption template.
