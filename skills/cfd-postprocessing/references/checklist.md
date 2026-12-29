# Pre-publication checklist

Check each applicable item at the final report width. Record missing data and checks you could not complete. Keep the case, revision, field, time window and plotting settings with each output.

## Setup figures
- [ ] Domain figure shows every boundary type, labelled, with flow direction and dimensions in units of the reference length.
- [ ] Match each detail to a box on the overview. Preserve aspect ratio and identify the station, local scale, total cells and any edge subsampling.
- [ ] Quote near-wall resolution only when measured. Support a mesh independence claim with a comparison across meshes.

## Line and bar charts
- [ ] Show discrete measurements as markers and continuous profiles as lines. Preserve gaps and extrema. Identify the time, iteration, phase or station axis.
- [ ] Start bars at zero. Label the sign and denominator of deviations. Mark undefined ratios. Stack only additive quantities with a common reference and units.
- [ ] Define the uncertainty measure, sample count and interval. Keep station labels traceable to the original table.
- [ ] Use consistent series colours, line styles or hatching. Check a greyscale view. Split crowded plots above eight series.

## Field figures
- [ ] Each plane has a stated physical reason (symmetry plane, station x/D = …, location of maximum …).
- [ ] Perceptually uniform sequential map for magnitudes, diverging map centred on zero for signed quantities, no jet/rainbow.
- [ ] For a direct comparison, align quantity, units, reference, time window, station and framing. Share limits and levels for comparable quantities. Use separate scales for different quantities.
- [ ] Preserve source extrema and sampled ranges. For clipped displays give the limits, percentiles if used and overflow directions.
- [ ] Each plane is cropped to the body section or the wake, so the feature fills the panel.
- [ ] Colour bars carry symbol and unit (or "–" for non-dimensional).
- [ ] Axes non-dimensional where a reference scale exists; equal aspect; cropped to the region of interest; solid bodies shown.
- [ ] Investigate empty sections. Label genuinely uniform fields with their value. Identify missing regions separately.
- [ ] Verify pressure units, datum and normalisation. Distinguish static pressure, total pressure, coefficients and losses.

## Streamlines
- [ ] Seeds placed for a reason (inlet rake, recirculation, wake plane) and stated.
- [ ] Lines cover the region of interest without merging into blobs or stopping mid-flow.
- [ ] Topology agrees with the contours (separation/reattachment where |U| shows it).
- [ ] Instantaneous vs mean field stated for unsteady runs.

## 3D views (external aerodynamics)
- [ ] Label the actual surface field and units. Verify the symmetry plane and vector or vorticity signs if mirroring. Identify hidden and mirrored parts.
- [ ] Lock the camera, projection, crop, lighting and limits across comparable cases. Identify isosurface thresholds, colouring variables and opacity.
- [ ] Streamlines cover every component (draped seeds shared between patches) and the vortex cores; they start just ahead of the body and end at the last wake plane, not at the domain edge.
- [ ] Position wake planes downstream of the relevant trailing edge. Check opacity and occlusion from each viewpoint.
- [ ] Camera frames the body and wake, not the domain; both a rear and a front view; colour-bar titles legible (ASCII).
- [ ] The same wake planes shown as 2D figures with Cp0 and vorticity.

## Numbers
- [ ] Profiles at the same stations as planes, compared with cited reference data.
- [ ] Integral balances (mass, energy, force) reported with units and imbalance.
- [ ] Convergence status and time step/averaging window stated.

## Final output
- [ ] Check the extrema and a representative reading against the source. Distinguish native values from interpolation and verify the claims in the text.
- [ ] Prefer PDF or SVG for charts. For raster images target at least 300 dpi at final size, about 2126 px for 180 mm width.
- [ ] Check every panel for blank or black views, clipped text, missing glyphs, duplicate ticks, ambiguous legends and occlusion. At 180 mm width start with 10 pt axis titles, 9 pt ticks and at least 8 pt legends. Reflow for a single column.

## Caption template

> **Figure N.** [Quantity, symbol, unit] on [plane, position in units of L, chosen because …] at [time / averaged over …], Re = …. Colour range [min, max] (shared with Fig. M). [Streamlines seeded at …]. [Solver, version, run ID]. [Any caveat: not mesh-independent, residuals stalled at 1e-3, …].
