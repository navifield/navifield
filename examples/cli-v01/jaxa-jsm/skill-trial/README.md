# CFD post-processing skill trial on the JAXA landing configuration

**English** · [简体中文](README.zh-CN.md) · [Case and videos](../README.md)

The trial used a real OpenFOAM solution with **3,458,035 cells**. The original skill inspected both fields, then stopped on its first cut-plane plot. A local adapter retained the skill's VTK streamline integration and produced the nine figures below. [Skill pull request #11](https://github.com/navifield/navifield/pull/11) · [Tested source revision](https://github.com/navifield/navifield/tree/7105032917607be14f3f80de72a1a8d45a8e80ad/skills/cfd-postprocessing)

Need a specific slice or sampling line from an existing field? [Draft a local inquiry](../../../../docs/feedback.md) or [share your target publicly](https://github.com/navifield/navifield/issues/new?template=simulation-request.yml).

![Speed-colored streamlines over the outer wing and two low-total-pressure regions in the wake](figures/fig_composite_3d_upstream.png)

| Result | Details |
| --- | --- |
| [Domain](figures/fig01_domain.png) and [mesh](figures/fig02_mesh.png) | Native farfield, symmetry plane and six aircraft wall patches. The arrow marks the geometric +x axis. The actual freestream is inclined by 18.59°. |
| [Outer-wing section](figures/fig03_plane_y3.png) | y = −1.77 m, near the G–G main-wing station. The wind tunnel taps use separate inclined planes for the slat, main wing and flap. |
| [Near wake](figures/fig04_plane_x4.png) and [farther wake](figures/fig05_plane_x5.png) | x = 3.92 m and 4.42 m. All section plots share the same limits for each quantity. The cuts are normal to geometric x. |
| [3D streamlines](figures/fig_streamlines_3d.png), [upstream](figures/fig_composite_3d_upstream.png) and [downstream](figures/fig_composite_3d_downstream.png) views | Two rakes of nine seeds near the outer wing and wingtip. Color on the streamlines shows speed divided by freestream speed. The framed sections show regions with estimated total-pressure coefficient below 0.98. |
| [Wind tunnel comparison](figures/wind-tunnel-pressure.png) | The mean absolute pressure coefficient difference was 1.116 over 100 taps. The largest group error was 2.79 on the outer slat. This plot uses the archived wall-pressure readback paired with JAXA test 009. |

## Test record

- Windows, Python 3.12, PyVista 0.47.3, VTK 9.3.1 and Matplotlib 3.10.8. The source field is native OpenFOAM v2606, free-air compressible steady RANS with k–ω SST, run `r049` at iteration 5600. The inspected cell fields were velocity `U` in m/s and absolute pressure `p` in Pa, both with zero non-finite values. The [figure manifest](figures/figures.json) records color limits and figure provenance.
- Reference chord 0.5292 m, freestream speed 60.36650 m/s, density 1.13283978 kg/m³, static pressure 99,685.149 Pa and dynamic pressure 2,064.099 Pa. The skill estimates wake total pressure as p + ½ρ∞|U|². The terminal window passed the study's stability checks. The pressure and force results retain their observed wind tunnel differences and mesh sensitivity. [HLPW-3 geometry and data](https://aiaa-hlpw.org/HLPW3/)
- The unmodified script fails in `figure_plane → draw_streamplot → triang.get_trifinder()` with `RuntimeError: Triangulation is invalid`. Before stopping it writes the domain and mesh images. The local adapter suppresses the 2D streamline overlay, supplies the native patch labels and frames the 3D views around the wing. VTK also logged warnings that some non-manifold polyhedra could not be contoured.
- The 332.4 MB source volume is identified by SHA-256 `31f842512f4cb81d696054edcd7e6a61def53d60be7ea70a8b6820061fa88be1`. The trial page contains images and test evidence. The [recorded command](command.txt) applies to the original VTU; it pins the same reference scales and the failing section.
