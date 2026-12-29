# NaviField Open simulation figure guidelines v1

**English** · [简体中文](figure-quality.md) · [Pre-publication checklist](../skills/cfd-postprocessing/references/checklist.md)

Give each group of figures one engineering question. To compare two impellers, locate the tip clearance in an overview, show the same section with a shared scale, then quantify the difference with a profile or station errors. Choose the panels that the data support. Some of the checks below require manual review.

## Five figure types

| Figure | Layout | What to check |
| --- | --- | --- |
| Mesh | Show the domain, the component and a critical wall or gap. Match each detail to a lettered box. Use fine grey cell edges and a distinct wall outline. | Preserve aspect ratio. Give the section coordinates, local scale, total cell count and any edge subsampling. Report first-cell height, layer count and y⁺ only from available data. A mesh independence claim needs a quantitative comparison across meshes. |
| Line plot | Draw continuous profiles as lines and discrete measurements as markers. Keep colours, line styles and legend order consistent. Retain the full trace and mark the interval of any inset. | Label axes and units. Distinguish time, iteration, phase and position. Break lines at missing data and preserve extrema. Flag non-positive values on a log plot or switch to a linear scale. |
| Bar chart | Start bars at zero. Group related bars closely and separate groups. Show absolute values and deviations separately. Use horizontal bars or a keyed table for long labels. | Define the sign and denominator. Mark relative differences as undefined when the denominator is zero. Stack only additive quantities with the same units and reference. Stack positive and negative contributions separately and show the net value when they cancel. |
| 3D view | Keep geometry visible for orientation. Add another view or a matching section if streamlines, planes or isosurfaces obscure the feature. | Lock the camera, projection, crop, lighting and range across cases. Give the isosurface variable and threshold separately from the colouring variable and units. Record seeds, opacity, hidden parts and any symmetry assumption. |
| 2D field | Look normal to the plane and preserve aspect ratio. Use a sequential map for magnitudes and a diverging map with a neutral centre when values cross a meaningful zero. Add sparse streamlines or arrows for direction. | Identify the station and viewing direction. Use the same framing, limits and levels for direct comparisons of one quantity. Give different quantities their own scales. Streamline density cannot measure flow rate. |

## Make comparisons reproducible

- **Align conditions.** Check the operating point, geometry revision, origin, orientation, reference frame and time or averaging window. Organise rows and columns by case and station. Label panels (a), (b) and so on. Explain any differences in units, reference values or sampling windows that limit comparisons.
- **Preserve the measurements.** Distinguish cell data, point data and resampled values. Record source extrema, sampled section range and display limits separately. Start with the full range. If clipping by percentile, give the percentiles, limits, direction of overflow and actual extrema. Label a uniform field with its value. Mark missing data separately.
- **Identify the reference.** Cite measurements, simulations, fits and interpolations. Define the statistic, sample count and interval behind error bars or bands. For a difference defined as simulation minus reference, positive values mean overprediction. Keep the original station IDs and reference values accessible.
- **Define pressure.** State the reference length, velocity, pressure and density. At constant density, `Cp = (p − p_ref)/(ρ U_ref²/2)`. For kinematic pressure use the corresponding kinematic pressure difference and divide by `U_ref²/2`. A total-pressure coefficient uses total pressure relative to a reference static pressure. For a total-pressure loss, specify the upstream and downstream total pressures, sign and normalisation. Use the case definition for compressible flow. Check pressure datums before comparing disconnected regions.

## Starting values at final size

| Setting | Recommendation |
| --- | --- |
| Background and series | White background, dark grey text and light guides. Suggested colours are blue `#185D91` for simulation, orange `#BA4B1E` for reference, teal `#00776B` for additional series and purple `#775398` for differences. Add line styles, markers or hatching. Check greyscale output. |
| Density and type | Aim for one to four series per panel. Split plots above eight. At 180 mm width, start with 10 pt axis titles, 9 pt ticks, legends of at least 8 pt and main lines around 1.4 pt. Reflow for an 85 mm column. |
| Format and resolution | Prefer PDF or SVG for line and bar charts. Target at least 300 dpi at final size for raster images, about 2126 px across at 180 mm. Aim for at least 2400 px on the long edge of a 3D view. Inspect assembled panels at reading size. |

## Before delivery

1. Keep the case and revision, field, units, time, section, camera, sampling, colour scale, script and output together. Disclose subsampling, mirroring, interpolation and clipping.
2. Check the extrema and at least one representative point against the original data. Verify signs, units and limits. Report missing data, incomplete convergence and any unverified claims.
3. Check every panel in the final layout for blank or black views, occlusion, missing glyphs, ambiguous legends, repeated tick labels and cut-off text. Link each numerical claim to a reading or table.

Example caption for the [synthetic cylinder test](../tests/test_cfd_postprocessing_skill.py)

> **Figure 3.** Speed and static pressure coefficient at the cylinder mid-plane z/D = 0.5. Diameter D = 0.10 m, reference speed 1 m/s, reference pressure 0 Pa and density 1000 kg/m³. The left panel overlays in-plane streamlines on speed. The right panel shows the static pressure coefficient. Both sections use samples from the volume mesh. The synthetic field exercises the plotting workflow.

## Layout examples from the literature

Use these figures to study presentation. Use the current case and cited reference data for numerical claims.

| Figure | Examples |
| --- | --- |
| Mesh | [Turbine overview and detail, Fig. 8](https://doi.org/10.1080/19942060.2021.1974559) · [Near-wall grading around a cylinder, Fig. 2](https://doi.org/10.1017/jfm.2024.1113) |
| Line plot | [Peak insets on periodic traces, Fig. 12](https://doi.org/10.1017/jfm.2021.918) · [Measurements, error bars and wake profiles, Fig. 8](https://doi.org/10.1080/19942060.2023.2270505) |
| Bar chart | [Paired bars by station group, Fig. 5](https://doi.org/10.1080/19942060.2017.1307282) · [Signed pressure-drop deviations, Fig. 10](https://doi.org/10.1080/19942060.2023.2182831) |
| 3D view | [Streamlines with a shared speed scale, Fig. 9](https://doi.org/10.1080/19942060.2026.2641020) · [Vortex pair and matching section, Fig. 22](https://doi.org/10.1017/jfm.2026.12240) |
| 2D field | [Pressure and Mach number in matching frames, Fig. 11](https://doi.org/10.1017/jfm.2019.796) · [Cases and stations in a grid, Fig. 17](https://doi.org/10.1080/19942060.2026.2641020) |

See the [CFD post-processing guide](../skills/cfd-postprocessing/SKILL.md) for reading results, choosing sections, placing seeds and running the figure scripts.
