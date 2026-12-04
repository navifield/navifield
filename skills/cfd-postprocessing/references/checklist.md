# Pre-publication checklist

Go through this after looking at every image.

## Setup figures
- [ ] Domain figure shows every boundary type, labelled, with flow direction and dimensions in units of the reference length.
- [ ] Mesh figure has an overview and a close-up of the critical region; caption gives cell count and near-wall resolution.

## Field figures
- [ ] Each plane has a stated physical reason (symmetry plane, station x/D = …, location of maximum …).
- [ ] Perceptually uniform sequential map for magnitudes, diverging map centred on zero for signed quantities, no jet/rainbow.
- [ ] Comparable panels share colour limits; limits printed in the manifest/caption; robust clipping disclosed.
- [ ] Colour bars carry symbol and unit (or "–" for non-dimensional).
- [ ] Axes non-dimensional where a reference scale exists; equal aspect; cropped to the region of interest; solid bodies shown.
- [ ] No empty/flat slices; pressure reference stated (gauge vs absolute, kinematic vs Pa).

## Streamlines
- [ ] Seeds placed for a reason (inlet rake, recirculation, wake plane) and stated.
- [ ] Lines cover the region of interest without merging into blobs or stopping mid-flow.
- [ ] Topology agrees with the contours (separation/reattachment where |U| shows it).
- [ ] Instantaneous vs mean field stated for unsteady runs.

## Combined 3D views (external aerodynamics)
- [ ] Seeds placed at the components of interest (named in the caption), not only across the inlet.
- [ ] Wake planes show only the region that differs from the free stream, inside a frame; the body is not hidden.
- [ ] Streamtubes and planes share one colour scale when they show the same quantity; body Cp has its own.
- [ ] Planes rendered unlit; both an upstream and a downstream view; the same planes also shown as 2D figures with Cp0 and vorticity.

## Numbers
- [ ] Profiles at the same stations as planes, compared with cited reference data.
- [ ] Integral balances (mass, energy, force) reported with units and imbalance.
- [ ] Convergence status and time step/averaging window stated.

## Caption template

> **Figure N.** [Quantity, symbol, unit] on [plane, position in units of L, chosen because …] at [time / averaged over …], Re = …. Colour range [min, max] (shared with Fig. M). [Streamlines seeded at …]. [Solver, version, run ID]. [Any caveat: not mesh-independent, residuals stalled at 1e-3, …].
