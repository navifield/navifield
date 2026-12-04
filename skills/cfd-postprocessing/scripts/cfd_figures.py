"""Standard paper-style figure set for a flow field: domain, mesh, planes, streamlines.

Writes PNG (300 dpi) and PDF figures plus figures.json (captions, fields,
colour ranges) to --out. Planes are axis-aligned; give positions in the
result's physical units or 'mid'.

Example:
  python cfd_figures.py case/ --out figs --length 0.1 --velocity 1 \\
      --flow-axis x --plane z:mid --plane x:0.15 --seed-line "x=-0.2,y=-0.1:0.1,z=mid,n=40"
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import case_io  # noqa: E402

import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.tri as mtri  # noqa: E402
from matplotlib.colors import Normalize, TwoSlopeNorm  # noqa: E402
import pyvista as pv  # noqa: E402

pv.OFF_SCREEN = True
AXES = "xyz"
SOLID_GREY = "#c8c8c8"
plt.rcParams.update({"font.size": 10, "axes.titlesize": 10, "axes.labelsize": 10,
                     "savefig.dpi": 300, "savefig.bbox": "tight", "figure.dpi": 110})


# ---------------------------------------------------------------- helpers
def axis_index(name):
    if name not in AXES:
        raise SystemExit(f"axis must be one of x, y, z, got {name!r}")
    return AXES.index(name)


def parse_position(text, axis, bounds):
    lo, hi = bounds[axis]
    return 0.5 * (lo + hi) if text == "mid" else float(text)


def parse_plane(spec, bounds):
    axis_name, _, pos = spec.partition(":")
    axis = axis_index(axis_name)
    return axis, parse_position(pos or "mid", axis, bounds)


def parse_seed_line(spec, bounds):
    """'x=-0.2,y=-0.1:0.1,z=mid,n=40' -> pointa, pointb, n."""
    parts = dict(item.split("=", 1) for item in spec.split(","))
    n = int(parts.pop("n", 40))
    a, b = [0.0] * 3, [0.0] * 3
    for i, ax in enumerate(AXES):
        value = parts.get(ax, "mid")
        if ":" in value:
            lo, hi = value.split(":")
            a[i], b[i] = parse_position(lo, i, bounds), parse_position(hi, i, bounds)
        else:
            a[i] = b[i] = parse_position(value, i, bounds)
    return a, b, n


def to_point_data(mesh):
    return mesh.cell_data_to_point_data(pass_cell_data=False) if mesh.n_points else mesh


def body_surface(groups):
    bodies = [g for name, g in groups.items() if "body" in name.lower() or "wall" in name.lower()
              or "cylinder" in name.lower() or "obstacle" in name.lower()]
    return pv.merge(bodies) if bodies else None


def save(fig, out, stem):
    png, pdf = out / f"{stem}.png", out / f"{stem}.pdf"
    fig.savefig(png)
    fig.savefig(pdf)
    plt.close(fig)
    return png.name


# ---------------------------------------------------------------- figures
def upstream_camera(p, bounds, flow_axis):
    """Oblique view from the upstream side so the inlet, seeds and the body's front are visible."""
    span = bounds[:, 1] - bounds[:, 0]
    eye = np.zeros(3)
    eye[flow_axis] = -1.0
    lateral = [i for i in range(3) if i != flow_axis]
    eye[lateral[0]] = -0.8
    eye[lateral[1]] = 0.9
    p.camera_position = [bounds.mean(axis=1) + eye * span.max() * 2.2, bounds.mean(axis=1),
                         np.eye(3)[lateral[1]]]
    p.reset_camera()


def figure_domain_2d(volume, groups, flow_axis, thin, opts, out):
    """In-plane domain sketch for one-cell-thick 2D cases: boundary edges coloured by group."""
    from matplotlib.collections import LineCollection, PolyCollection
    origin = np.array(volume.center)
    normal = np.eye(3)[thin]
    inplane = [i for i in range(3) if i != thin]
    slc = volume.slice(normal=normal, origin=origin, generate_triangles=False)
    polys = slice_polygons(slc, inplane, opts.scale)
    fig, ax = plt.subplots(figsize=(8, 4.2), layout="constrained")
    ax.add_collection(PolyCollection(polys, facecolors="#eef3f8", edgecolors="none"))
    palette = plt.get_cmap("tab10")
    k = 0
    for name, surf in sorted(groups.items()):
        cut = surf.slice(normal=normal, origin=origin)
        if not cut.n_cells:
            continue  # front/back planes of a 2D case lie in the view plane
        lines = cut.lines.reshape(-1, 3)[:, 1:]
        pts = cut.points / opts.scale
        segs = np.stack([pts[lines[:, 0]][:, inplane], pts[lines[:, 1]][:, inplane]], axis=1)
        is_body = "body" in name.lower() or "wall" in name.lower()
        ax.add_collection(LineCollection(segs, colors=["black" if is_body else palette(k % 10)],
                                         linewidths=2.5 if is_body else 4, label=name))
        k += 0 if is_body else 1
    allpts = np.concatenate(polys)
    lo, hi = allpts.min(axis=0), allpts.max(axis=0)
    fi = inplane.index(flow_axis) if flow_axis in inplane else 0
    start = (lo + hi) / 2
    start[fi] = lo[fi] - 0.1 * (hi[fi] - lo[fi])
    end = start.copy()
    end[fi] = lo[fi] - 0.01 * (hi[fi] - lo[fi])
    ax.annotate("", xy=end, xytext=start, arrowprops=dict(arrowstyle="-|>", lw=2, color="black"))
    ax.text((start[0] + end[0]) / 2, (start[1] + end[1]) / 2 + 0.03 * (hi[1] - lo[1]), "flow",
            ha="center", va="bottom")
    ax.set_xlim(lo[0] - 0.15 * (hi[0] - lo[0]), hi[0] + 0.02 * (hi[0] - lo[0]))
    ax.set_ylim(lo[1] - 0.05 * (hi[1] - lo[1]), hi[1] + 0.05 * (hi[1] - lo[1]))
    ax.set_aspect("equal")
    ax.set_xlabel(f"{AXES[inplane[0]]}{opts.len_suffix}")
    ax.set_ylabel(f"{AXES[inplane[1]]}{opts.len_suffix}")
    ax.legend(loc="upper left", bbox_to_anchor=(1.01, 1), frameon=False)
    ax.set_title(f"Computational domain (2D, {AXES[thin]} is the one-cell direction): "
                 f"{hi[0] - lo[0]:.3g} × {hi[1] - lo[1]:.3g}{opts.len_value_suffix}")
    return save(fig, out, "fig01_domain")


def figure_domain(volume, groups, flow_axis, scale, out, label_unit, view_axis):
    p = pv.Plotter(window_size=(1600, 1000))
    p.set_background("white")
    palette = plt.get_cmap("tab10")
    for i, (name, surf) in enumerate(sorted(groups.items())):
        is_body = "body" in name.lower() or "wall" in name.lower()
        p.add_mesh(surf, color=(0.45, 0.45, 0.45) if is_body else palette(i % 10)[:3],
                   opacity=1.0 if is_body else (0.45 if ("stream" in name or "inlet" in name or "outlet" in name)
                                                else 0.12), label=name, show_edges=False)
    bounds = np.array(volume.bounds).reshape(3, 2)
    span = bounds[:, 1] - bounds[:, 0]
    start = bounds.mean(axis=1)
    start[flow_axis] = bounds[flow_axis, 0] - 0.12 * span[flow_axis]
    direction = np.zeros(3)
    direction[flow_axis] = 1
    p.add_mesh(pv.Arrow(start=start, direction=direction, scale=0.1 * span[flow_axis]), color="black",
               label="flow direction")
    p.add_mesh(volume.outline(), color="black", line_width=1)
    p.add_legend(bcolor="white", face="rectangle", size=(0.24, 0.24), loc="upper left")
    p.show_bounds(xtitle=f"x ({label_unit})", ytitle=f"y ({label_unit})", ztitle=f"z ({label_unit})",
                  font_size=12, color="black", location="outer", fmt="%.3g")
    if view_axis is None:
        upstream_camera(p, bounds, flow_axis)
    else:
        getattr(p, "view_" + {0: "yz", 1: "xz", 2: "xy"}[view_axis])()
        p.enable_parallel_projection()
    p.camera.zoom(1.1)
    path = out / "fig01_domain.png"
    p.screenshot(str(path))
    p.close()
    return path.name


def slice_polygons(slc, inplane, scale):
    """Cell polygons of a slice in plane coordinates (no triangulation, so edges are real cell edges)."""
    a, b = inplane
    faces, polys, i = slc.faces, [], 0
    pts = slc.points / scale
    while i < len(faces):
        n = faces[i]
        polys.append(pts[faces[i + 1:i + 1 + n]][:, [a, b]])
        i += n + 1
    return polys


def figure_mesh(volume, body, plane_axis, plane_pos, opts, out):
    from matplotlib.collections import PolyCollection
    origin = np.array(volume.center)
    origin[plane_axis] = plane_pos
    slc = volume.slice(normal=np.eye(3)[plane_axis], origin=origin, generate_triangles=False)
    inplane = [i for i in range(3) if i != plane_axis]
    polys = slice_polygons(slc, inplane, opts.scale)
    allpts = np.concatenate(polys)
    if body is not None and body.n_cells:
        bb = np.array(body.bounds).reshape(3, 2)[inplane] / opts.scale
        size = (bb[:, 1] - bb[:, 0]).max()
        close = [(bb[k, 0] - 0.75 * size, bb[k, 1] + 0.75 * size) for k in range(2)]
        close_note = "around the body"
    else:
        c, half = allpts.mean(axis=0), 0.12 * np.ptp(allpts, axis=0)
        close = [(c[k] - half[k], c[k] + half[k]) for k in range(2)]
        close_note = "at the domain centre"
    fig, axes = plt.subplots(1, 2, figsize=(11, 3.8), layout="constrained",
                             gridspec_kw={"width_ratios": [1.6, 1]})
    for ax, lims, title in ((axes[0], None, "overview"), (axes[1], close, f"close-up {close_note}")):
        ax.add_collection(PolyCollection(polys, facecolors="white", edgecolors="#303030",
                                         linewidths=0.25 if lims is None else 0.5))
        ax.set_facecolor(SOLID_GREY)
        draw_outline(ax, slc, inplane, opts.scale)
        xl = lims[0] if lims else (allpts[:, 0].min(), allpts[:, 0].max())
        yl = lims[1] if lims else (allpts[:, 1].min(), allpts[:, 1].max())
        ax.set_xlim(*xl)
        ax.set_ylim(*yl)
        ax.set_aspect("equal")
        ax.set_xlabel(f"{AXES[inplane[0]]}{opts.len_suffix}")
        ax.set_ylabel(f"{AXES[inplane[1]]}{opts.len_suffix}")
        ax.set_title(title)
    where = f"{AXES[plane_axis]} = {plane_pos / opts.scale:.4g}{opts.len_value_suffix}"
    fig.suptitle(f"Mesh on plane {where}: {slc.n_cells} cells in this plane, {volume.n_cells} in the volume")
    return save(fig, out, "fig02_mesh")


def plane_triangulation(slc, plane_axis, scale):
    tri = slc.triangulate()
    faces = tri.faces.reshape(-1, 4)[:, 1:] if tri.faces.size else np.empty((0, 3), int)
    a, b = [i for i in range(3) if i != plane_axis]
    pts = tri.points / scale
    return tri, mtri.Triangulation(pts[:, a], pts[:, b], faces), (a, b)


def draw_outline(ax, slc, inplane, scale):
    edges = slc.extract_feature_edges(boundary_edges=True, feature_edges=False,
                                      manifold_edges=False, non_manifold_edges=False)
    if not edges.n_cells:
        return
    lines = edges.lines.reshape(-1, 3)[:, 1:]
    pts = edges.points / scale
    a, b = inplane
    segs = np.stack([pts[lines[:, 0]][:, [a, b]], pts[lines[:, 1]][:, [a, b]]], axis=1)
    from matplotlib.collections import LineCollection
    ax.add_collection(LineCollection(segs, colors="black", linewidths=0.8))


def figure_plane(volume, plane_axis, pos, fields, limits, opts, out, index):
    origin = np.array(volume.center)
    origin[plane_axis] = pos
    slc = volume.slice(normal=np.eye(3)[plane_axis], origin=origin)
    if not slc.n_points:
        print(f"warning: plane {AXES[plane_axis]}={pos} misses the domain; skipped", file=sys.stderr)
        return None
    tri, triang, (a, b) = plane_triangulation(slc, plane_axis, opts.scale)
    panels = [p for p in fields if p["array"](tri) is not None]
    fig, axes = plt.subplots(1, len(panels), figsize=(5.2 * len(panels), 3.6), squeeze=False, layout="constrained")
    streamlines_drawn = False
    for ax, panel in zip(axes[0], panels):
        values = panel["array"](tri)
        vmin, vmax = limits[panel["key"]]
        norm = (TwoSlopeNorm(vcenter=0.0, vmin=min(vmin, -1e-12), vmax=max(vmax, 1e-12))
                if panel["diverging"] else Normalize(vmin, vmax))
        ax.set_facecolor(SOLID_GREY)
        cf = ax.tripcolor(triang, values, shading="gouraud", cmap=panel["cmap"], norm=norm, rasterized=True)
        levels = np.linspace(vmin, vmax, 9)[1:-1]
        try:
            ax.tricontour(triang, values, levels=levels, colors="k", linewidths=0.35, alpha=0.6)
        except ValueError:
            pass
        if panel["key"] == "speed" and opts.vel is not None:
            streamlines_drawn = draw_streamplot(ax, triang, tri, opts, (a, b)) or streamlines_drawn
        draw_outline(ax, slc, (a, b), opts.scale)
        cb = fig.colorbar(cf, ax=ax, shrink=0.85, extend="both" if panel["clipped"] else "neither")
        cb.set_label(panel["label"])
        ax.set_xlabel(f"{AXES[a]}{opts.len_suffix}")
        ax.set_ylabel(f"{AXES[b]}{opts.len_suffix}")
        ax.set_aspect("equal")
        crop = opts.crop
        ax.set_xlim(*(crop.get(a) or (triang.x.min(), triang.x.max())))
        ax.set_ylim(*(crop.get(b) or (triang.y.min(), triang.y.max())))
        ax.set_title(panel["title"])
    where = f"{AXES[plane_axis]} = {pos / opts.scale:.4g}{opts.len_value_suffix}"
    fig.suptitle(f"Plane {where}")
    name = save(fig, out, f"fig{index:02d}_plane_{AXES[plane_axis]}{index}")
    return {"file": name, "plane": where, "streamlines": streamlines_drawn,
            "panels": [{"field": p["label"], "range": list(limits[p["key"]]), "colormap": p["cmap"],
                        "clipped_percentiles": p["clipped"]} for p in panels]}


def draw_streamplot(ax, triang, tri, opts, inplane):
    u = np.asarray(tri.point_data[opts.vel])
    a, b = inplane
    ua, ub = u[:, a], u[:, b]
    inplane_speed = np.hypot(ua, ub)
    if inplane_speed.max() < 0.02 * np.linalg.norm(u, axis=1).max():
        return False  # cross-flow plane without meaningful secondary flow
    nx = 300
    x0, x1 = opts.crop.get(a) or (triang.x.min(), triang.x.max())
    y0, y1 = opts.crop.get(b) or (triang.y.min(), triang.y.max())
    xs = np.linspace(x0, x1, nx)
    ys = np.linspace(y0, y1, max(20, int(nx * (y1 - y0) / max(x1 - x0, 1e-30))))
    X, Y = np.meshgrid(xs, ys)
    finder = triang.get_trifinder()
    U = mtri.LinearTriInterpolator(triang, ua, trifinder=finder)(X, Y)
    V = mtri.LinearTriInterpolator(triang, ub, trifinder=finder)(X, Y)
    Uf, Vf = U.filled(np.nan), V.filled(np.nan)
    # No arrows: matplotlib puts one at each line's midpoint and they line up into a false seam.
    style = dict(color="white", linewidth=0.6, arrowstyle="-")
    if opts.flow not in inplane:
        # Cross-flow plane: secondary flow (vortices) has no inlet, let matplotlib place seeds.
        ax.streamplot(X, Y, Uf, Vf, density=opts.stream_density, **style)
        return True
    # Through-flow plane: seed a rake just inside the upstream edge so every line is continuous
    # (automatic seeding breaks lines into fragments with seams), plus seeds wherever the flow
    # reverses so recirculation bubbles are not left empty.
    flow_first = inplane.index(opts.flow) == 0
    n = int(32 * opts.stream_density)
    if flow_first:
        rake = np.column_stack([np.full(n, x0 + 0.005 * (x1 - x0)), np.linspace(y0, y1, n + 2)[1:-1]])
        reverse = Uf < 0
    else:
        rake = np.column_stack([np.linspace(x0, x1, n + 2)[1:-1], np.full(n, y0 + 0.005 * (y1 - y0))])
        reverse = Vf < 0
    seeds = [rake]
    if np.any(reverse):
        step = max(1, nx // 25)
        coarse = np.zeros_like(reverse)
        coarse[::step, ::step] = True
        pick = reverse & coarse
        seeds.append(np.column_stack([X[pick], Y[pick]]))
    starts = np.concatenate(seeds)
    inside = np.isfinite(mtri.LinearTriInterpolator(triang, ua, trifinder=finder)(starts[:, 0], starts[:, 1]).filled(np.nan))
    ax.streamplot(X, Y, Uf, Vf, start_points=starts[inside], broken_streamlines=False,
                  integration_direction="both", **style)
    return True


def figure_streamlines_3d(volume, body, groups, opts, out):
    seeds, seed_shape, seed_note = opts.seed
    lines = volume.streamlines_from_source(seeds, vectors=opts.vel,
                                           integration_direction="both",
                                           max_length=opts.max_stream_length, initial_step_length=0.2,
                                           step_unit="cl", max_steps=20000)
    if not lines.n_points:
        print("warning: no streamlines produced; check the seeds lie inside the fluid", file=sys.stderr)
        return None
    lines["|U|/Uref"] = np.linalg.norm(lines[opts.vel], axis=1) / opts.uref
    bounds = np.array(volume.bounds).reshape(3, 2)
    p = pv.Plotter(window_size=(1800, 1100))
    p.set_background("white")
    p.add_mesh(lines.tube(radius=0.003 * (bounds[:, 1] - bounds[:, 0]).max()), scalars="|U|/Uref",
               cmap="viridis", clim=opts.speed_clim, smooth_shading=True,
               scalar_bar_args={"title": opts.speed_label.replace("|U|", "U magnitude "), "color": "black",
                                "vertical": True, "fmt": "%.2f"})
    if body is not None:
        p.add_mesh(body, color=(0.55, 0.55, 0.55), smooth_shading=True)
    p.add_mesh(seed_shape, color="red", line_width=4, style="wireframe")
    p.add_mesh(volume.outline(), color="black")
    upstream_camera(p, bounds, opts.flow)
    path = out / "fig_streamlines_3d.png"
    p.screenshot(str(path))
    p.close()
    return {"file": path.name, "seed": seed_note, "n_lines": int(lines.n_lines),
            "caption": "3D streamtubes coloured by velocity magnitude; seeds in red (" + seed_note + ")."}


def parse_box(spec, bounds):
    """'x=a:b,y=c:d,z=e:f,n=300' -> (lo, hi, n). Missing axes span the domain."""
    parts = dict(item.split("=", 1) for item in spec.split(","))
    n = int(parts.pop("n", 200))
    lo, hi = bounds[:, 0].copy(), bounds[:, 1].copy()
    for i, ax in enumerate(AXES):
        if ax in parts:
            a, b = parts[ax].split(":")
            lo[i], hi[i] = parse_position(a, i, bounds), parse_position(b, i, bounds)
    return lo, hi, n


def build_seeds(volume, body, args, bounds, flow):
    """Combine every --seed-line / --seed-box into one point set; default rake in front of the body."""
    span = bounds[:, 1] - bounds[:, 0]
    points, shapes, notes = [], [], []
    for spec in args.seed_line:
        a, b, n = parse_seed_line(spec, bounds)
        line = pv.Line(a, b, resolution=n - 1)
        points.append(line.points)
        shapes.append(line)
        notes.append(f"{n} on a line {np.round(a, 4).tolist()}→{np.round(b, 4).tolist()}")
    rng = np.random.default_rng(0)
    for spec in args.seed_box:
        lo, hi, n = parse_box(spec, bounds)
        pts = lo + rng.random((n, 3)) * (hi - lo)
        points.append(pts)
        shapes.append(pv.Box(bounds=np.column_stack([lo, hi]).ravel()).extract_all_edges())
        notes.append(f"{n} random in box {np.round(lo, 4).tolist()}–{np.round(hi, 4).tolist()}")
    if not points:
        # Rake across the inlet. With a body, only over the body's cross-section enlarged by 30%,
        # so every line interacts with it instead of most of them passing far away.
        lateral = [i for i in range(3) if i != flow]
        lo_l, hi_l = bounds[lateral, 0].copy(), bounds[lateral, 1].copy()
        x_seed = bounds[flow, 0] + 0.02 * span[flow]
        if body is not None:
            bb = np.array(body.bounds).reshape(3, 2)[lateral]
            pad = 0.3 * (bb[:, 1] - bb[:, 0])
            lo_l = np.maximum(lo_l, bb[:, 0] - pad)
            hi_l = np.minimum(hi_l, bb[:, 1] + pad)
            bf = np.array(body.bounds).reshape(3, 2)[flow]
            x_seed = max(x_seed, bf[0] - 0.5 * (bf[1] - bf[0]))  # half a body length upstream
        n0, n1 = 14, 6
        g0 = np.linspace(lo_l[0], hi_l[0], n0 + 2)[1:-1]
        g1 = np.linspace(lo_l[1], hi_l[1], n1 + 2)[1:-1]
        G0, G1 = np.meshgrid(g0, g1)
        pts = np.zeros((n0 * n1, 3))
        pts[:, flow] = x_seed
        pts[:, lateral[0]], pts[:, lateral[1]] = G0.ravel(), G1.ravel()
        points.append(pts)
        shapes.append(pv.lines_from_points(pts[[0, n0 - 1, -1, -n0, 0]]))
        notes.append(f"{n0}×{n1} rake on {AXES[flow]} = {x_seed:.4g} m"
                     + (" over the body's cross-section (+30%)" if body is not None else " across the inlet"))
    seeds = pv.PolyData(np.concatenate(points))
    # Drop seeds inside solids or outside the fluid mesh.
    inside = volume.find_containing_cell(seeds.points) >= 0
    seeds = pv.PolyData(seeds.points[inside])
    return seeds, shapes, "; ".join(notes) + f" ({int(inside.sum())} seeds in the fluid)"


def add_derived_fields(volume, vel, prs, p_ref, q, rho_factor, opts, want_vorticity):
    """Store non-dimensional arrays on the volume so slices and streamlines carry them."""
    names = {}
    if vel:
        volume.point_data["nf_speed"] = np.linalg.norm(volume.point_data[vel], axis=1) / opts.uref
        names["speed"] = "nf_speed"
    if prs:
        p = np.asarray(volume.point_data[prs], float)
        volume.point_data["nf_cp"] = (p - p_ref) / q
        names["cp"] = "nf_cp"
        if vel:
            # Total-pressure coefficient: 1 in undisturbed flow, lower where energy was lost
            # (wakes, separated regions, vortex cores). q already includes rho when p is in Pa.
            dyn = 0.5 * rho_factor * np.sum(np.asarray(volume.point_data[vel], float) ** 2, axis=1)
            volume.point_data["nf_cp0"] = (p + dyn - p_ref) / q
            names["cp0"] = "nf_cp0"
    if vel and want_vorticity:
        deriv = volume.compute_derivative(scalars=vel, gradient=False, vorticity=True)
        volume.point_data["nf_vortx"] = deriv.point_data["vorticity"][:, opts.flow] * opts.scale / opts.uref
        names["vortx"] = "nf_vortx"
    return names


FIELD_STYLE = {  # key: (title, label, cmap, diverging)
    "speed": ("Velocity magnitude", "|U|/U_ref (–)", "viridis", False),
    "cp": ("Static pressure", "C_p (–)", "RdBu_r", True),
    "cp0": ("Total pressure", "C_p0 = (p0 − p_ref)/(½ρU²) (–)", "magma", False),
    "vortx": ("Streamwise vorticity", "ω·L/U (–)", "RdBu_r", True),
}


def camera(p, bounds, flow, view):
    lateral = [i for i in range(3) if i != flow]
    centre, span = bounds.mean(axis=1), (bounds[:, 1] - bounds[:, 0]).max()
    eye = np.zeros(3)
    if view == "side":
        eye[lateral[0]] = -1
    elif view == "top":
        eye[lateral[1]] = 1
    else:
        eye[flow] = -1 if view == "upstream" else 1
        eye[lateral[0]] = -0.8
        eye[lateral[1]] = 0.7
    up = np.eye(3)[lateral[1]] if view != "top" else np.eye(3)[lateral[0]]
    p.camera_position = [centre + eye * span * 2.2, centre, up]
    p.reset_camera()
    p.camera.zoom(1.35)


SHORT = {"speed": "|U|/U", "cp": "Cp", "cp0": "Cp0", "vortx": "wx L/U"}


def wake_part(slc, field, arr, threshold):
    """Keep only the part of a cross-section that differs from the free stream.

    Full-size planes hide the body and everything behind them; showing just the loss
    region (Cp0 below free stream), the deficit or the vortices is the convention in
    vehicle and wind-tunnel wake plots."""
    v = np.asarray(slc.point_data[arr], float)
    if field in ("cp0", "speed"):
        # Relative to the free-stream value seen on this plane (its 99th percentile), so a
        # reference pressure taken slightly inside the body's influence does not shift the cut.
        free = np.nanpercentile(v, 99)
        keep = v < (free - 0.02 * abs(free) if threshold is None else threshold)
    else:
        keep = np.abs(v) > (0.05 if threshold is None else threshold) * np.nanmax(np.abs(v))
    if not keep.any():
        return None
    slc.point_data["_nf_keep"] = keep.astype(float)
    part = slc.threshold(0.5, scalars="_nf_keep", all_scalars=True)
    return part if part.n_cells else None


def figure_composite_3d(volume, body, seeds, seed_shapes, seed_note, planes, field, limits, opts, out,
                        view, stream_color, body_field, tag, crop_box, threshold):
    """Body + streamtubes + wake cross-sections in one 3D view."""
    title, label, cmap, diverging = FIELD_STYLE[field]
    arr = opts.derived[field]
    clim = limits[field]
    if diverging:
        m = max(abs(clim[0]), abs(clim[1]))
        clim = (-m, m)
    bounds = np.array(volume.bounds).reshape(3, 2)
    lines = volume.streamlines_from_source(seeds, vectors=opts.vel, integration_direction="both",
                                           max_length=opts.max_stream_length, initial_step_length=0.2,
                                           step_unit="cl", max_steps=20000)
    p = pv.Plotter(window_size=(2000, 1250))
    p.set_background("white")
    bar = dict(color="black", vertical=False, fmt="%.2f", title_font_size=20, label_font_size=16,
               width=0.3, height=0.04, position_y=0.05, n_labels=5)
    p.add_mesh(volume.outline(), color="#9a9a9a")
    if body is not None:
        if body_field == "cp" and "cp" in opts.derived:
            surf = body if opts.derived["cp"] in body.point_data else body.sample(volume)
            m = float(np.nanmax(np.abs(surf.point_data[opts.derived["cp"]])))
            p.add_mesh(surf, scalars=opts.derived["cp"], cmap="RdBu_r", clim=(-m, m), smooth_shading=True,
                       scalar_bar_args={**bar, "title": "body Cp\n", "position_x": 0.06})
        else:
            p.add_mesh(body, color=(0.6, 0.6, 0.6), smooth_shading=True)
    shown = []
    for axis, pos in planes:
        o = np.array(volume.center)
        o[axis] = pos
        slc = volume.slice(normal=np.eye(3)[axis], origin=o)
        if not slc.n_points:
            continue
        box = bounds.copy()
        box[axis] = (pos - 1e-6 * (bounds[axis, 1] - bounds[axis, 0]), pos + 1e-6 * (bounds[axis, 1] - bounds[axis, 0]))
        for i, rng in crop_box.items():
            if i != axis:
                box[i] = rng
        slc = slc.clip_box(box.ravel(), invert=False)
        # Faint frame marks where the plane is, even where nothing is drawn on it.
        frame = pv.Box(bounds=box.ravel()).extract_feature_edges()
        p.add_mesh(frame, color="#7a7a7a", line_width=1.5)
        part = wake_part(slc, field, arr, threshold) if slc.n_points else None
        if part is not None:
            p.add_mesh(part, scalars=arr, cmap=cmap, clim=clim, show_scalar_bar=False, lighting=False)
            shown.append(f"{AXES[axis]} = {pos / opts.scale:.3g}{opts.len_value_suffix}")
    shared = stream_color == "same"
    if lines.n_points:
        radius = 0.002 * (bounds[:, 1] - bounds[:, 0]).max()
        if stream_color == "grey":
            p.add_mesh(lines.tube(radius=radius), color=(0.75, 0.75, 0.75), smooth_shading=True)
        else:
            key = field if shared else "speed"
            p.add_mesh(lines.tube(radius=radius), scalars=opts.derived[key], cmap=FIELD_STYLE[key][2],
                       clim=clim if shared else limits["speed"], smooth_shading=True,
                       scalar_bar_args={**bar, "position_x": 0.62,
                                        "title": ("streamlines and planes: " if shared else "streamlines: ") + SHORT[key] + "\n"})
    if not shared:
        dummy = pv.PolyData(np.array([bounds[:, 0]]))
        dummy[arr] = [clim[0]]
        p.add_mesh(dummy, scalars=arr, cmap=cmap, clim=clim, opacity=0.0,
                   scalar_bar_args={**bar, "title": "planes: " + SHORT[field] + "\n", "position_x": 0.34})
    for shape in seed_shapes:
        p.add_mesh(shape, color="red", line_width=3, style="wireframe")
    camera(p, bounds, opts.flow, view)
    p.enable_anti_aliasing("ssaa")
    path = out / f"fig_composite_3d_{tag}.png"
    p.screenshot(str(path))
    p.close()
    rule = {"cp0": "Cp0 is 2% below its free-stream value", "speed": "|U| is 2% below free stream"}.get(
        field, "|value| > 5% of its maximum")
    return {"file": path.name, "field": label, "range": list(map(float, clim)), "planes": shown,
            "seeds": seed_note, "n_lines": int(lines.n_lines) if lines.n_points else 0,
            "caption": f"{title} ({label}) on wake planes at {', '.join(shown) or 'none'}, drawn only where "
                       f"{rule if threshold is None else 'beyond threshold ' + str(threshold)}; grey frames mark the "
                       f"plane extents; streamtubes "
                       f"{'coloured by the same quantity' if shared else 'coloured by |U|/U' if stream_color != 'grey' else 'in grey'}"
                       f"; body coloured by Cp; view from {view}; seeds: {seed_note}."}


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("result")
    ap.add_argument("--out", default="figures")
    ap.add_argument("--time", type=float)
    ap.add_argument("--velocity-field")
    ap.add_argument("--pressure-field")
    ap.add_argument("--scalar-field", help="extra field to plot on every plane, e.g. T")
    ap.add_argument("--scalar-label", help="colour-bar label for --scalar-field, e.g. 'T (K)'")
    ap.add_argument("--length", type=float, help="reference length L (m); axes become x/L")
    ap.add_argument("--velocity", type=float, help="reference velocity U (m/s); |U|/U and Cp are plotted")
    ap.add_argument("--density", type=float, default=1.0, help="rho for Cp from pressure in Pa")
    ap.add_argument("--kinematic-pressure", action="store_true",
                    help="pressure is p/rho (OpenFOAM incompressible solvers)")
    ap.add_argument("--p-ref", type=float, help="reference pressure (default: mean on upstream face)")
    ap.add_argument("--flow-axis", default="x")
    ap.add_argument("--plane", action="append", default=[], help="axis:position or axis:mid; repeatable")
    ap.add_argument("--plane-fields", default="speed,cp",
                    help="panels per 2D plane figure, from speed,cp,cp0,vortx")
    ap.add_argument("--seed-line", action="append", default=[],
                    help="x=..,y=a:b,z=..,n=N (physical units or mid); repeatable")
    ap.add_argument("--seed-box", action="append", default=[],
                    help="x=a:b,y=c:d,z=e:f,n=N random seeds in a box, e.g. around a tyre; repeatable")
    ap.add_argument("--composite-plane", action="append", default=[],
                    help="cross-section shown inside the 3D streamline view (axis:position); repeatable")
    ap.add_argument("--composite-field", choices=sorted(FIELD_STYLE), help="colour of composite planes "
                    "(default cp0 when pressure and velocity exist, else speed)")
    ap.add_argument("--composite-view", default="downstream,upstream",
                    help="comma list of upstream, downstream, side, top; one image each")
    ap.add_argument("--stream-color", choices=("same", "speed", "grey"), default="same",
                    help="streamtubes in the composite: same quantity as the planes, |U|, or grey")
    ap.add_argument("--body-field", choices=("cp", "grey"), default="cp")
    ap.add_argument("--composite-crop", help="y=a:b,z=c:d (m) region of the wake planes "
                    "(default: around the body, 1 body size to the sides, 0.5 above)")
    ap.add_argument("--plane-threshold", type=float, help="composite planes show Cp0 or |U|/U below this "
                    "(default 0.98), or |vorticity|, |Cp| above this fraction of the max (default 0.05)")
    ap.add_argument("--crop", help="x=a:b,y=c:d in units of L (or m) for plane figures")
    ap.add_argument("--clip", default="0,100",
                    help="percentiles for colour limits, e.g. 1,99 only when a singular point washes out the field")
    ap.add_argument("--stream-density", type=float, default=1.2)
    ap.add_argument("--two-d", action="store_true", help="one-cell-thick 2D case: mid-plane only")
    args = ap.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    volume, patches, info = case_io.load(args.result, args.time)
    volume = to_point_data(volume)
    bounds = np.array(volume.bounds).reshape(3, 2)
    span = bounds[:, 1] - bounds[:, 0]
    flow = axis_index(args.flow_axis)
    thin = int(np.argmin(span))
    two_d = args.two_d or span[thin] < 0.02 * span.max()

    vel = case_io.ensure_vector(volume, case_io.find_field(volume, args.velocity_field, case_io.VELOCITY_NAMES))
    prs = case_io.find_field(volume, args.pressure_field, case_io.PRESSURE_NAMES)
    if vel is None and prs is None and not args.scalar_field:
        raise SystemExit("no velocity or pressure field found; pass --velocity-field/--pressure-field")

    class O:  # plotting options shared by figure functions
        pass
    opts = O()
    opts.vel = vel
    opts.flow = flow
    opts.scale = args.length or 1.0
    opts.len_suffix = "/L (–)" if args.length else " (m)"
    opts.len_value_suffix = "L" if args.length else " m"
    opts.crop = {}
    if args.crop:
        for item in args.crop.split(","):
            ax_name, rng = item.split("=")
            lo, hi = rng.split(":")
            opts.crop[axis_index(ax_name)] = (float(lo), float(hi))
    opts.stream_density = args.stream_density
    speed_all = np.linalg.norm(volume.point_data[vel], axis=1) if vel else None
    opts.uref = args.velocity or (float(np.percentile(speed_all, 99)) if vel else 1.0)
    speed_label = "|U|/U_ref (–)" if args.velocity else "|U|/U_99 (–)"

    # Reference pressure; without --velocity "coefficients" are plain differences (q = 1).
    p_ref = p_ref_note = None
    q = 1.0
    if prs:
        p_all = np.asarray(volume.point_data[prs], dtype=float)
        if args.p_ref is not None:
            p_ref, p_ref_note = args.p_ref, "given"
        else:
            up = volume.points[:, flow] < bounds[flow, 0] + 0.01 * span[flow]
            p_ref = float(p_all[up].mean()) if up.any() else float(np.median(p_all))
            p_ref_note = "mean on upstream face" if up.any() else "median of field"
        if args.velocity:
            q = 0.5 * args.velocity ** 2 * (1.0 if args.kinematic_pressure else args.density)

    plane_keys = [k.strip() for k in args.plane_fields.split(",") if k.strip()]
    unknown = set(plane_keys) - set(FIELD_STYLE)
    if unknown:
        raise SystemExit(f"--plane-fields: unknown {sorted(unknown)}; choose from {sorted(FIELD_STYLE)}")
    composite_field = args.composite_field or ("cp0" if (vel and prs) else "speed")
    want_vort = "vortx" in plane_keys or composite_field == "vortx"
    rho_factor = 1.0 if args.kinematic_pressure else args.density
    opts.derived = add_derived_fields(volume, vel, prs, p_ref, q, rho_factor, opts, want_vort)
    style = dict(FIELD_STYLE)
    style["speed"] = (style["speed"][0], speed_label, "viridis", False)
    if not args.velocity:
        unit = "m²/s², kinematic" if args.kinematic_pressure else "Pa"
        style["cp"] = ("Static pressure", f"p − p_ref ({unit})", "RdBu_r", True)
        style["cp0"] = ("Total pressure", f"p0 − p_ref ({unit})", "magma", False)
    FIELD_STYLE.update(style)

    # Classify boundaries after the derived fields exist, so the body surface carries Cp.
    groups = patches or case_io.classify_boundary(volume, flow)
    body = body_surface(groups)

    lo_pct, hi_pct = (float(v) for v in args.clip.split(","))
    clipped = (lo_pct, hi_pct) != (0.0, 100.0)

    # 2D planes
    planes = [parse_plane(s, bounds) for s in args.plane]
    if two_d:
        planes = [(thin, 0.5 * (bounds[thin, 0] + bounds[thin, 1]))]
    elif not planes:
        lateral = [i for i in range(3) if i != flow]
        planes = [(lateral[-1], 0.5 * (bounds[lateral[-1], 0] + bounds[lateral[-1], 1]))]
        if body is not None:
            bb = np.array(body.bounds).reshape(3, 2)
            size = bb[flow, 1] - bb[flow, 0]
            stations = [bb[flow].mean(), bb[flow, 1] + 1.0 * size, bb[flow, 1] + 3.0 * size]
        else:
            stations = [bounds[flow, 0] + f * span[flow] for f in (0.25, 0.5, 0.75)]
        planes += [(flow, s) for s in stations if bounds[flow, 0] < s < bounds[flow, 1]]

    # Composite planes default to the wake: just behind the body and one body length further.
    comp_planes = [parse_plane(s, bounds) for s in args.composite_plane]
    if not comp_planes and not two_d and body is not None:
        bb = np.array(body.bounds).reshape(3, 2)
        size = bb[flow, 1] - bb[flow, 0]
        comp_planes = [(flow, s) for s in (bb[flow, 1] + 0.25 * size, bb[flow, 1] + 1.5 * size)
                       if bounds[flow, 0] < s < bounds[flow, 1]]

    comp_crop = {}
    if args.composite_crop:
        for item in args.composite_crop.split(","):
            ax_name, rng = item.split("=")
            lo, hi = rng.split(":")
            comp_crop[axis_index(ax_name)] = (float(lo), float(hi))
    elif body is not None:
        bb = np.array(body.bounds).reshape(3, 2)
        for i in range(3):
            if i != flow:
                size = bb[i, 1] - bb[i, 0]
                comp_crop[i] = (max(bounds[i, 0], bb[i, 0] - size), min(bounds[i, 1], bb[i, 1] + size))

    # Shared colour limits per quantity over every plane where it is shown
    samples = {k: [] for k in opts.derived}
    for axis, pos in planes + comp_planes:
        o = np.array(volume.center)
        o[axis] = pos
        s = volume.slice(normal=np.eye(3)[axis], origin=o)
        for key, name in opts.derived.items():
            if s.n_points:
                samples[key].append(np.asarray(s.point_data[name], float))
    if args.scalar_field:
        samples["scalar"] = []
        opts.derived["scalar"] = args.scalar_field
        FIELD_STYLE["scalar"] = (args.scalar_field, args.scalar_label or args.scalar_field, "inferno", False)
        plane_keys.append("scalar")
        for axis, pos in planes:
            o = np.array(volume.center)
            o[axis] = pos
            s = volume.slice(normal=np.eye(3)[axis], origin=o)
            if s.n_points:
                samples["scalar"].append(np.asarray(s.point_data[args.scalar_field], float))
    limits = {}
    for key, chunks in samples.items():
        if chunks:
            allv = np.concatenate(chunks)
            limits[key] = (float(np.nanpercentile(allv, lo_pct)), float(np.nanpercentile(allv, hi_pct)))
    if "speed" in limits:
        limits["speed"] = (0.0, limits["speed"][1])
    opts.speed_clim = limits.get("speed", (0, 1))
    opts.speed_label = speed_label

    fields = []
    for key in plane_keys:
        if key in opts.derived and key in limits:
            title, label, cmap, div = FIELD_STYLE[key]
            fields.append({"key": key, "label": label, "title": title, "cmap": cmap, "diverging": div,
                           "clipped": clipped, "array": (lambda name: lambda m: np.asarray(m.point_data[name], float))(opts.derived[key])})

    manifest = {"source": info, "velocity_field": vel, "pressure_field": prs,
                "reference": {"length": args.length, "velocity": opts.uref,
                              "velocity_note": "given" if args.velocity else "99th percentile of |U| (no --velocity)",
                              "p_ref": p_ref, "p_ref_note": p_ref_note,
                              "kinematic_pressure": args.kinematic_pressure},
                "two_d": bool(two_d), "boundary_groups": sorted(groups), "figures": []}

    domain_file = (figure_domain_2d(volume, groups, flow, thin, opts, out) if two_d
                   else figure_domain(volume, groups, flow, opts.scale, out, "m", None))
    manifest["figures"].append({"file": domain_file,
                                "caption": "Computational domain: boundary groups, flow direction, extents."})
    mesh_axis, mesh_pos = planes[0]
    manifest["figures"].append({"file": figure_mesh(volume, body, mesh_axis, mesh_pos, opts, out),
                                "caption": f"Mesh on plane {AXES[mesh_axis]} = {mesh_pos:.4g} m: overview and "
                                           f"close-up; {volume.n_cells} cells in total."})
    for i, (axis, pos) in enumerate(planes, start=3):
        entry = figure_plane(volume, axis, pos, fields, limits, opts, out, i)
        if entry:
            manifest["figures"].append(entry)
    if vel and not two_d:
        opts.max_stream_length = 4 * span.max()
        seeds, shapes, note = build_seeds(volume, body, args, bounds, flow)
        if not seeds.n_points:
            print("warning: every seed lies outside the fluid; check --seed-line/--seed-box", file=sys.stderr)
        else:
            opts.seed = (seeds, shapes[0] if len(shapes) == 1 else pv.merge(shapes), note)
            entry = figure_streamlines_3d(volume, body, groups, opts, out)
            if entry:
                manifest["figures"].append(entry)
            if comp_planes and composite_field in opts.derived:
                for view in [v.strip() for v in args.composite_view.split(",") if v.strip()]:
                    manifest["figures"].append(figure_composite_3d(
                        volume, body, seeds, shapes, note, comp_planes, composite_field, limits, opts, out,
                        view, args.stream_color, args.body_field, view, comp_crop, args.plane_threshold))
    (out / "figures.json").write_text(json.dumps(manifest, indent=2, default=float), encoding="utf-8")
    print(json.dumps({"out": str(out), "figures": [f["file"] for f in manifest["figures"]]}, indent=2))


if __name__ == "__main__":
    main()
