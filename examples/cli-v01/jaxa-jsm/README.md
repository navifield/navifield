# Outer-wing and wingtip flow on the JAXA landing configuration

**English** · [简体中文](README.zh-CN.md)

[Real-case trial of the CFD post-processing skill](skill-trial/README.md) covers the computational domain, mesh, cross-sections, 3D wake views, wind tunnel comparison and the compatibility issue found during the run.

Want to compare pressure on your wing with tunnel measurements? [Draft a local inquiry](../../../docs/feedback.md) or [share your target publicly](https://github.com/navifield/navifield/issues/new?template=simulation-request.yml).

![Tracers moving along steady streamlines near the outer wing and wingtip of the JAXA half-model](wingtip-preview.gif)

[Play or download the tracer video · 8 s, 1.29 MB](wingtip-tracers.mp4?raw=1)

The bright end of each trail shows its direction of travel. The markers follow 99 streamlines integrated from one steady velocity field. Playback is slowed to make transport through that field visible.

![Downstream view of the wingtip with a color scale for local airspeed](wingtip-closeup.jpg)

[Play or download the speed-colored video · 10 s, 1.96 MB, 1080p](wingtip-streamlines.mp4?raw=1)

The camera moves from the half-model to the outer wing. This view retains 12 streamlines, colored by local speed in m/s.

## Flow conditions and wind tunnel comparison

Both clips show the JAXA Standard Model in its nacelle-on landing configuration. A coding agent prepared the case, native Windows OpenFOAM solved the steady free-air RANS flow, and a NaviField Open development build recorded the run and its provenance. The velocity field is from iteration 5600 of fine-grid run `r049`, with 3,458,035 cells at 18.59° incidence, Mach 0.172 and Reynolds number 1.93 million.

Across 100 pressure taps at two span stations in JAXA wind tunnel run 009, the mean absolute pressure coefficient error was 1.116. At one outer-slat tap the calculation gave −3.816 against the measured −9.263, underpredicting local suction. Integrated lift was 33.2% below the corrected wind tunnel value and drag was 20.7% above it. [HLPW-3 geometry and wind tunnel data](https://aiaa-hlpw.org/HLPW3/) · [Published wall-modeled LES of this configuration](https://doi.org/10.1017/flo.2021.17)
