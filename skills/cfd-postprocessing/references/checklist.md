# Pre-publication checklist

Go through this after looking at every image.

## Setup figures
- [ ] Domain figure shows every boundary type, labelled, with flow direction and dimensions in units of the reference length.
- [ ] Mesh figure has an overview and a close-up of the critical region; caption gives cell count and near-wall resolution.

## Field figures
- [ ] Each plane has a stated physical reason (symmetry plane, station x/D = …, location of maximum …).
- [ ] Perceptually uniform sequential map for magnitudes, diverging map centred on zero for signed quantities, no jet/rainbow.
- [ ] Planes of the same orientation share colour limits (a wing section and a wake plane do not); limits in the manifest/caption; clipping disclosed with extend arrows.
- [ ] Each plane is cropped to the body section or the wake, so the feature fills the panel.
- [ ] Colour bars carry symbol and unit (or "–" for non-dimensional).
- [ ] Axes non-dimensional where a reference scale exists; equal aspect; cropped to the region of interest; solid bodies shown.
- [ ] No empty/flat slices; pressure reference stated (gauge vs absolute, kinematic vs Pa).

## Streamlines
- [ ] Seeds placed for a reason (inlet rake, recirculation, wake plane) and stated.
- [ ] Lines cover the region of interest without merging into blobs or stopping mid-flow.
- [ ] Topology agrees with the contours (separation/reattachment where |U| shows it).
- [ ] Instantaneous vs mean field stated for unsteady runs.

## 3D views (external aerodynamics)
- [ ] Whole body visible and coloured by surface Cp; a half model mirrored about its symmetry plane.
- [ ] Streamlines cover every component (draped seeds shared between patches) and the vortex cores; they start just ahead of the body and end at the last wake plane, not at the domain edge.
- [ ] Wake planes start behind the outer trailing edge and fade to transparent in the free stream; nothing opaque hides the body.
- [ ] Camera frames the body and wake, not the domain; both a rear and a front view; colour-bar titles legible (ASCII).
- [ ] The same wake planes shown as 2D figures with Cp0 and vorticity.

## Numbers
- [ ] Profiles at the same stations as planes, compared with cited reference data.
- [ ] Integral balances (mass, energy, force) reported with units and imbalance.
- [ ] Convergence status and time step/averaging window stated.

## Caption template

> **Figure N.** [Quantity, symbol, unit] on [plane, position in units of L, chosen because …] at [time / averaged over …], Re = …. Colour range [min, max] (shared with Fig. M). [Streamlines seeded at …]. [Solver, version, run ID]. [Any caveat: not mesh-independent, residuals stalled at 1e-3, …].
