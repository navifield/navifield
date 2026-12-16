"""Paper-style figure set for a flow field: domain, mesh, sections, streamlines, 3D views.

Writes PNG (300 dpi) and PDF figures plus figures.json (captions, fields, colour
ranges) to --out. Planes are axis-aligned; give positions in the result's
physical units or 'mid'. Defaults are chosen from the geometry: sections are
cropped to the body or the wake, half models are mirrored, streamlines are
draped over the body and seeded in the vortex cores found behind it.

Example:
  python cfd_figures.py case.vtm --out figs --length 0.53 --velocity 60 --density 1.13 \\
      --flow-axis x --plane y:-1.77 --plane x:3.9
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import case_io  # noqa: E402

import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.collections import LineCollection, PolyCollection  # noqa: E402
from matplotlib.colors import Normalize, TwoSlopeNorm  # noqa: E402
import pyvista as pv  # noqa: E402

pv.OFF_SCREEN = True
AXES = "xyz"
SOLID_GREY = "#c8c8c8"
plt.rcParams.update({"font.size": 10, "axes.titlesize": 10.5, "axes.labelsize": 10,
                     "savefig.dpi": 300, "savefig.bbox": "tight", "figure.dpi": 110,
                     "axes.spines.top": True, "axes.linewidth": 0.8})

FIELD_STYLE = {  # key: (title, label, cmap, diverging)
    "speed": ("Velocity magnitude", "|U|/U_ref (–)", "viridis", False),
    "cp": ("Static pressure", "C_p (–)", "RdBu_r", True),
    "cp0": ("Total-pressure loss", "C_p0 = (p0 − p_ref)/(½ρU²) (–)", "magma", False),
    "vortx": ("Streamwise vorticity", "ω_flow·L/U (–)", "RdBu_r", True),
}
SHORT = {"speed": "|U|/U", "cp": "Cp", "cp0": "Cp0", "vortx": "ω L/U", "scalar": "scalar"}
VTK_TITLE = {"speed": "speed / U", "cp": "Cp", "cp0": "Cp0", "vortx": "vorticity_x L/U",
             "scalar": "scalar"}


# ---------------------------------------------------------------- small helpers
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


def parse_ranges(text, factor=1.0):
    out = {}
    for item in (text or "").split(","):
        if item.strip():
            ax_name, rng = item.split("=")
            lo, hi = rng.split(":")
            out[axis_index(ax_name.strip())] = (float(lo) * factor, float(hi) * factor)
    return out


def inplane_axes(axis):
    return [i for i in range(3) if i != axis]


def box_of(mesh):
    return np.array(mesh.bounds).reshape(3, 2)


def save(fig, out, stem):
    png, pdf = out / f"{stem}.png", out / f"{stem}.pdf"
    fig.savefig(png)
    fig.savefig(pdf)
    plt.close(fig)
    return png.name


def is_wall(name):
    n = name.lower()
    return any(k in n for k in ("body", "wall", "cylinder", "obstacle", "wing", "fuselage", "tyre", "tire"))


def body_surface(groups):
    bodies = [g for name, g in groups.items() if is_wall(name) and g.n_points]
    return pv.merge(bodies).extract_surface(algorithm="dataset_surface") if bodies else None


def robust_limits(values, clip, diverging, floor=0.0):
    """Full range unless a few points would wash out the rest of the field.

    Returns (lo, hi, clipped). With clip=(a, b) those percentiles are used as given. The range is
    never narrower than floor, so numerical noise in a uniform field is not drawn as a pattern."""
    v = np.asarray(values, float)
    v = v[np.isfinite(v)]
    if not v.size:
        return 0.0, 1.0, False
    lo, hi = float(v.min()), float(v.max())
    clipped = False
    if clip is not None:
        lo, hi = (float(x) for x in np.percentile(v, clip))
        clipped = clip != (0.0, 100.0)
    else:
        plo, phi = (float(x) for x in np.percentile(v, (0.5, 99.5)))
        if (phi - plo) < 0.5 * (hi - lo):  # extremes live in < 1% of the samples
            lo, hi, clipped = plo, phi, True
    if diverging:
        m = max(abs(lo), abs(hi), 1e-12)
        lo, hi = (-m, m) if lo < 0 < hi else (lo, hi)
    if hi - lo < floor:
        lo, hi = (-floor, floor) if diverging else (hi - floor, hi)
    if hi <= lo:
        hi = lo + 1e-12
    return lo, hi, clipped


# ---------------------------------------------------------------- geometry analysis
def freestream_direction(volume, vel, flow, bounds):
    span = bounds[:, 1] - bounds[:, 0]
    up = volume.points[:, flow] < bounds[flow, 0] + 0.02 * span[flow]
    d = np.eye(3)[flow]
    if vel and up.any():
        v = np.asarray(volume.point_data[vel], float)[up].mean(axis=0)
        if np.linalg.norm(v) > 0 and v[flow] > 0:
            d = v / np.linalg.norm(v)
    return d


def touched_faces(body, flow, bounds):
    """Lateral domain faces the body runs into: the candidates for a half model's symmetry plane."""
    if body is None:
        return []
    bb, tol = box_of(body), 1e-3 * np.ptp(box_of(body), axis=1).max()
    return [(axis, float(bounds[axis, side])) for axis in inplane_axes(flow) for side in (0, 1)
            if abs(bb[axis, side] - bounds[axis, side]) < tol]


def find_symmetry(groups, mode, flow, bounds, body=None):
    """Symmetry plane (axis, position) of a half model.

    auto: a flat patch named sym*. y (or x, z): that patch if it exists, else the domain face the
    body runs into, so it also works for files without patch names. y:0.0 gives the position."""
    if mode == "off":
        return None
    flat = 1e-6 * np.ptp(bounds, axis=1).max()
    named = []
    for name, g in groups.items():
        if "sym" in name.lower() and g.n_points:
            ext = np.ptp(g.points, axis=0)
            axis = int(np.argmin(ext))
            if axis != flow and ext[axis] < flat:
                named.append((axis, float(g.points[:, axis].mean())))
    if mode == "auto":
        return named[0] if named else None
    axis_name, _, pos = mode.partition(":")
    axis = axis_index(axis_name)
    if axis == flow:
        raise SystemExit(f"--mirror {mode}: a symmetry plane cannot be normal to the flow axis")
    if pos:
        found = [(axis, float(pos))]
    else:
        found = [f for f in named if f[0] == axis] or [f for f in touched_faces(body, flow, bounds) if f[0] == axis]
    if len(found) != 1:
        raise SystemExit(f"--mirror {mode}: the body touches {len(found)} of the two {axis_name} faces of the domain, "
                         f"so the symmetry plane is not clear; give its position, e.g. --mirror {axis_name}:0")
    if min(found[0][1] - bounds[axis, 0], bounds[axis, 1] - found[0][1]) > 1e-3 * np.ptp(bounds[axis]):
        raise SystemExit(f"--mirror {mode}: {axis_name} = {found[0][1]:g} is inside the domain "
                         f"({bounds[axis, 0]:g} to {bounds[axis, 1]:g}), so both halves are already there")
    return found[0]


def mirrored(mesh, sym):
    if sym is None or mesh is None or not mesh.n_points:
        return mesh
    normal = np.eye(3)[sym[0]]
    point = np.zeros(3)
    point[sym[0]] = sym[1]
    image = mesh.reflect(normal, point=point)
    if isinstance(image, pv.PolyData) and image.n_cells and (image.faces.size or image.strips.size):
        image = image.triangulate().flip_faces()  # reflection reverses the winding; keep normals facing out
    return mesh + image


def outer_trailing_edge(body, flow, span_ax):
    """Downstream end of the body's outer part (wing trailing edge, tyre sidewall): wakes start there."""
    c = body.points[:, span_ax]
    mid = 0.5 * (c.min() + c.max())
    outer = np.abs(c - mid) > 0.3 * (c.max() - c.min())
    return float(body.points[outer, flow].max()) if outer.any() else float(body.points[:, flow].max())


def frame_axes(flow, sym, body, bounds):
    """(span, up) lateral axes, so cars and wheels stand upright and wings lie flat.

    Span is the symmetry normal of a half model, or the axis a body crosses from wall to wall
    (an extruded cylinder). A body standing on one domain face has its up axis normal to that
    face (the ground). A free body is taken to be wider than it is tall."""
    lat = inplane_axes(flow)
    other = {lat[0]: lat[1], lat[1]: lat[0]}
    touched = [axis for axis, _ in touched_faces(body, flow, bounds)]
    across = [axis for axis in lat if touched.count(axis) == 2]
    ground = [axis for axis in lat if touched.count(axis) == 1]
    if sym is not None:
        span = sym[0]
    elif len(across) == 1:
        span = across[0]
    elif len(ground) == 1:
        span = other[ground[0]]
    elif body is not None:
        ext = np.ptp(body.points, axis=0)
        span = lat[0] if ext[lat[0]] >= ext[lat[1]] else lat[1]
    else:
        span = lat[0]
    return span, other[span]


# ---------------------------------------------------------------- plane sampling
def sample_plane(volume, axis, pos, crop, n):
    """Resample the volume on a regular grid in the plane (robust for polyhedra, any crop)."""
    a, b = inplane_axes(axis)
    (x0, x1), (y0, y1) = crop[a], crop[b]
    nx = int(n)
    ny = int(np.clip(n * (y1 - y0) / max(x1 - x0, 1e-30), 30, 2 * n))
    dims, spacing, origin = [1, 1, 1], [1.0, 1.0, 1.0], [0.0, 0.0, 0.0]
    dims[a], dims[b] = nx, ny
    spacing[a], spacing[b] = (x1 - x0) / (nx - 1), (y1 - y0) / (ny - 1)
    origin[axis], origin[a], origin[b] = pos, x0, y0
    img = pv.ImageData(dimensions=dims, spacing=spacing, origin=origin)
    s = img.sample(volume)
    shape = (ny, nx)
    mask = np.asarray(s.point_data["vtkValidPointMask"]).reshape(shape).astype(bool)
    grid = {"x": np.linspace(x0, x1, nx), "y": np.linspace(y0, y1, ny), "mask": mask, "axes": (a, b)}
    for name in s.point_data.keys():
        arr = np.asarray(s.point_data[name])
        if name == "vtkValidPointMask" or arr.dtype.kind not in "fiu":
            continue
        arr = arr.reshape(shape + arr.shape[1:]).astype(float)
        arr[~mask] = np.nan
        grid[name] = arr
    return grid


def body_section(body, axis, pos):
    if body is None:
        return None
    o = np.array(body.center)
    o[axis] = pos
    sec = body.slice(normal=np.eye(3)[axis], origin=o)
    return sec if sec.n_points else None


def auto_crop(volume, body, axis, pos, opts, bounds):
    """Crop in metres: around the body section this plane cuts, else around the wake/disturbance."""
    a, b = inplane_axes(axis)
    if opts.crop:
        crop = {i: opts.crop.get(i, tuple(bounds[i])) for i in (a, b)}
        return crop, "given"
    sec = body_section(body, axis, pos)
    crop = {}
    if sec is not None and axis != opts.flow:
        bb = box_of(sec)
        size = max(bb[a, 1] - bb[a, 0], bb[b, 1] - bb[b, 0])
        for i in (a, b):
            if i == opts.flow:
                lo, hi = bb[i, 0] - 0.6 * size, bb[i, 1] + 1.6 * size
            elif axis == opts.flow:
                lo, hi = bb[i, 0] - 0.35 * size, bb[i, 1] + 0.35 * size
            else:
                lo, hi = bb[i, 0] - 0.8 * size, bb[i, 1] + 0.8 * size
            crop[i] = (max(lo, bounds[i, 0]), min(hi, bounds[i, 1]))
        return crop, "body section"
    # No body in this plane (wake plane): look where the flow differs from the free stream.
    region = {}
    for i in (a, b):
        if body is not None:
            bb = box_of(body)
            size = bb[i, 1] - bb[i, 0]
            # An inclined free stream carries the wake sideways: centre the search on it.
            drift = max(pos - bb[axis, 1], 0.0) * opts.u_dir[i] / opts.u_dir[axis] if axis == opts.flow else 0.0
            region[i] = (max(bounds[i, 0], bb[i, 0] + min(drift, 0) - 1.5 * size),
                         min(bounds[i, 1], bb[i, 1] + max(drift, 0) + 1.5 * size))
        else:
            region[i] = tuple(bounds[i])
    key = opts.derived.get("cp0") or opts.derived.get("speed")
    start, found, touching = dict(region), False, {}
    for step in range(7):
        coarse = sample_plane(volume, axis, pos, region, 220)
        if not key or key not in coarse:
            break
        deficit = np.nanpercentile(coarse[key], 99) - coarse[key]
        free = abs(np.nanpercentile(coarse[key], 99))
        active = np.nan_to_num(deficit) > 0.02 * max(free, 1e-12)
        # Widen the search while a clear part of the wake still reaches its edge, or none is in it.
        found = active.sum() > 20
        strong = active & (np.nan_to_num(deficit) > 0.1 * np.nanmax(deficit)) if found else np.ones_like(active)
        touching = {a: (strong[:, :2].any(), strong[:, -2:].any()), b: (strong[:2].any(), strong[-2:].any())}
        wider = {}
        for i, (lo, hi) in region.items():
            grow = 0.5 * (hi - lo)
            wider[i] = (max(bounds[i, 0], lo - grow) if touching[i][0] else lo,
                        min(bounds[i, 1], hi + grow) if touching[i][1] else hi)
        if wider == region or step == 6:
            break
        region = wider
    if found:
        X, Y = np.meshgrid(coarse["x"], coarse["y"])
        for i, vals in ((a, X[active]), (b, Y[active])):
            lo, hi = vals.min(), vals.max()
            pad = 0.25 * max(hi - lo, 0.2 * (region[i][1] - region[i][0]) / 3)
            # Losses that reach the domain's own wall are a ground or tunnel boundary layer, not
            # the wake: frame that side around the body instead of showing the whole domain.
            near = tuple(start[i][k] if touching[i][k] else bounds[i, k] for k in (0, 1))
            crop[i] = (max(near[0], lo - pad), min(near[1], hi + pad))
            if crop[i][0] >= crop[i][1]:
                crop[i] = (max(bounds[i, 0], lo - pad), min(bounds[i, 1], hi + pad))
        if sec is not None:  # keep the body section in view too
            sb = box_of(sec)
            for i in (a, b):
                crop[i] = (min(crop[i][0], sb[i, 0]), max(crop[i][1], sb[i, 1]))
        return crop, "wake region (Cp0 or |U| 2% below free stream)"
    return start, "around the body's lateral extent"


# ---------------------------------------------------------------- figures: setup
def figure_domain(volume, groups, flow, u_dir, body, out, two_d_axis=None):
    """Left: the domain with boundary groups and the free-stream direction. Right: the body by patch."""
    bounds = box_of(volume)
    span = bounds[:, 1] - bounds[:, 0]
    p = pv.Plotter(window_size=(2400, 1000), shape=(1, 2), border=False)
    p.set_background("white")
    palette = plt.get_cmap("tab10")
    outer = [(n, g) for n, g in sorted(groups.items()) if not is_wall(n)]
    walls = [(n, g) for n, g in sorted(groups.items()) if is_wall(n)]
    p.subplot(0, 0)
    for i, (name, surf) in enumerate(outer):
        p.add_mesh(surf, color=palette(i % 10)[:3], opacity=0.18, label=name)
    for k, (name, surf) in enumerate(walls):
        p.add_mesh(surf, color=(0.3, 0.3, 0.3), smooth_shading=True, label="walls (right)" if k == 0 else None)
    start = bounds.mean(axis=1) - u_dir * 0.62 * span[flow]
    p.add_mesh(pv.Arrow(start=start, direction=u_dir, scale=0.12 * span[flow]), color="black",
               label="free-stream direction")
    p.add_mesh(volume.outline(), color="black", line_width=1)
    p.add_legend(bcolor="white", face="rectangle", size=(0.34, 0.3), loc="upper left")
    p.show_bounds(xtitle="x (m)", ytitle="y (m)", ztitle="z (m)", font_size=11, color="black",
                  location="outer", fmt="%.3g")
    _oblique(p, bounds, flow, -1)
    p.subplot(0, 1)
    if walls:
        wall_pal = plt.get_cmap("Set2")
        for i, (name, surf) in enumerate(walls):
            p.add_mesh(surf, color=wall_pal(i % 8)[:3], smooth_shading=True, label=name, specular=0.3)
        p.add_legend(bcolor="white", face="rectangle", size=(0.3, 0.06 * len(walls) + 0.04), loc="upper left")
        _oblique(p, box_of(pv.merge([s for _, s in walls])), flow, -1)
    p.enable_anti_aliasing("ssaa")
    path = out / "fig01_domain.png"
    p.screenshot(str(path))
    p.close()
    return path.name


def _oblique(p, bounds, flow, side, zoom=1.0):
    lat = inplane_axes(flow)
    eye = np.zeros(3)
    eye[flow], eye[lat[0]], eye[lat[1]] = side * 1.0, -0.8, 0.9
    centre = bounds.mean(axis=1)
    p.camera_position = [centre + eye * np.ptp(bounds, axis=1).max() * 2.2, centre, np.eye(3)[lat[1]]]
    p.reset_camera(bounds=bounds.ravel())
    p.camera.zoom(zoom)


def figure_domain_2d(volume, groups, flow, thin, opts, out):
    """In-plane domain sketch for one-cell-thick 2D cases: boundary edges coloured by group."""
    origin = np.array(volume.center)
    normal = np.eye(3)[thin]
    inplane = inplane_axes(thin)
    slc = volume.slice(normal=normal, origin=origin, generate_triangles=False)
    polys = slice_polygons(slc, inplane, opts.scale)
    fig, ax = plt.subplots(figsize=(8, 4.2), layout="constrained")
    ax.add_collection(PolyCollection(polys, facecolors="#eef3f8", edgecolors="none"))
    palette = plt.get_cmap("tab10")
    k = 0
    for name, surf in sorted(groups.items()):
        cut = surf.slice(normal=normal, origin=origin)
        if not cut.n_cells:
            continue
        lines = cut.lines.reshape(-1, 3)[:, 1:]
        pts = cut.points / opts.scale
        segs = np.stack([pts[lines[:, 0]][:, inplane], pts[lines[:, 1]][:, inplane]], axis=1)
        wall = is_wall(name)
        ax.add_collection(LineCollection(segs, colors=["black" if wall else palette(k % 10)],
                                         linewidths=2.5 if wall else 4, label=name))
        k += 0 if wall else 1
    allpts = np.concatenate(polys)
    lo, hi = allpts.min(axis=0), allpts.max(axis=0)
    fi = inplane.index(flow) if flow in inplane else 0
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


def slice_polygons(slc, inplane, scale):
    """Cell polygons of a slice in plane coordinates (real cell edges, no triangulation)."""
    a, b = inplane
    faces, polys, i = slc.faces, [], 0
    pts = slc.points / scale
    while i < len(faces):
        n = faces[i]
        polys.append(pts[faces[i + 1:i + 1 + n]][:, [a, b]])
        i += n + 1
    return polys


def section_segments(sec, inplane, scale):
    if sec is None or not sec.n_cells:
        return None
    lines = sec.lines
    segs, i = [], 0
    pts = sec.points / scale
    a, b = inplane
    while i < len(lines):
        n = lines[i]
        ids = lines[i + 1:i + 1 + n]
        segs.extend(np.stack([pts[ids[:-1]][:, [a, b]], pts[ids[1:]][:, [a, b]]], axis=1))
        i += n + 1
    return np.array(segs)


def figure_mesh(volume, body, plane_axis, plane_pos, opts, out):
    origin = np.array(volume.center)
    origin[plane_axis] = plane_pos
    slc = volume.slice(normal=np.eye(3)[plane_axis], origin=origin, generate_triangles=False)
    inplane = inplane_axes(plane_axis)
    polys = slice_polygons(slc, inplane, opts.scale)
    allpts = np.concatenate(polys)
    sec = body_section(body, plane_axis, plane_pos)
    segs = section_segments(sec, inplane, opts.scale)
    windows = [("overview", None)]
    if sec is not None:
        bb = box_of(sec)[inplane] / opts.scale
        size = (bb[:, 1] - bb[:, 0]).max()
        windows.append(("around the body section",
                        [(bb[k, 0] - 0.5 * size, bb[k, 1] + 0.5 * size) for k in range(2)]))
        # Near-wall detail at the most upstream point of the section (leading edge, nose).
        fa = inplane.index(opts.flow) if opts.flow in inplane else 0
        pts = sec.points[:, inplane] / opts.scale
        le = pts[np.argmin(pts[:, fa])]
        w = 0.08 * size
        windows.append(("near-wall detail at the leading edge", [(le[0] - w, le[0] + 1.5 * w), (le[1] - w, le[1] + w)]))
    else:
        c, half = allpts.mean(axis=0), 0.12 * np.ptp(allpts, axis=0)
        windows.append(("at the domain centre", [(c[k] - half[k], c[k] + half[k]) for k in range(2)]))
    centroids = np.array([p.mean(axis=0) for p in polys])
    fig, axes = plt.subplots(1, len(windows), figsize=(5.0 * len(windows), 4.0), layout="constrained")
    for ax, (title, lims) in zip(np.atleast_1d(axes), windows):
        if lims is None:
            sel = polys
            xl, yl = (allpts[:, 0].min(), allpts[:, 0].max()), (allpts[:, 1].min(), allpts[:, 1].max())
        else:
            xl, yl = lims
            dx, dy = xl[1] - xl[0], yl[1] - yl[0]
            keep = ((centroids[:, 0] > xl[0] - dx) & (centroids[:, 0] < xl[1] + dx)
                    & (centroids[:, 1] > yl[0] - dy) & (centroids[:, 1] < yl[1] + dy))
            sel = [polys[i] for i in np.flatnonzero(keep)]
        ax.add_collection(PolyCollection(sel, facecolors="white", edgecolors="#303030",
                                         linewidths=0.15 if lims is None else 0.35))
        ax.set_facecolor(SOLID_GREY)
        if segs is not None:
            ax.add_collection(LineCollection(segs, colors="#b0201c", linewidths=0.9))
        ax.set_xlim(*xl)
        ax.set_ylim(*yl)
        ax.set_aspect("equal")
        ax.locator_params(axis="x", nbins=5)
        ax.set_xlabel(f"{AXES[inplane[0]]}{opts.len_suffix}")
        ax.set_ylabel(f"{AXES[inplane[1]]}{opts.len_suffix}")
        ax.set_title(title)
    where = f"{AXES[plane_axis]} = {plane_pos / opts.scale:.4g}{opts.len_value_suffix}"
    fig.suptitle(f"Mesh on plane {where}: {slc.n_cells:,} cells in this plane, {volume.n_cells:,} in the volume"
                 + ("; wall in red" if segs is not None else ""))
    return save(fig, out, "fig02_mesh")


# ---------------------------------------------------------------- figures: planes
def plane_fields_for(axis, opts, requested):
    if requested:
        return requested
    if axis == opts.flow:  # cross-flow plane: what the body left behind
        keys = [k for k in ("cp0", "vortx") if k in opts.derived] or ["speed"]
    else:
        keys = [k for k in ("speed", "cp") if k in opts.derived]
    return keys


def prepare_plane(volume, body, axis, pos, keys, opts, bounds):
    crop, why = auto_crop(volume, body, axis, pos, opts, bounds)
    grid = sample_plane(volume, axis, pos, crop, opts.plane_resolution)
    if not grid["mask"].any():
        print(f"warning: plane {AXES[axis]}={pos} misses the domain; skipped", file=sys.stderr)
        return None
    return {"axis": axis, "pos": pos, "crop": crop, "crop_note": why, "grid": grid, "keys": keys,
            "section": section_segments(body_section(body, axis, pos), inplane_axes(axis), opts.scale)}


def draw_streamlines_2d(ax, plane, opts):
    g = plane["grid"]
    a, b = g["axes"]
    if opts.vel not in g:
        return None
    u = g[opts.vel]
    ua, ub = u[..., a], u[..., b]
    through = opts.flow in (a, b)
    note = "in-plane streamlines"
    if not through:
        # Secondary flow relative to the free stream: an inclined free stream would otherwise
        # sweep every line across the plane and hide the vortices.
        ua = ua - opts.uref * opts.u_dir[a]
        ub = ub - opts.uref * opts.u_dir[b]
        note = "secondary-flow streamlines (in-plane velocity minus the free stream's component)"
        mag = np.hypot(ua, ub)
        if np.nanmax(mag) < 0.02 * opts.uref:
            return None
    X, Y = g["x"] / opts.scale, g["y"] / opts.scale
    style = dict(color="white", linewidth=0.55, arrowstyle="-")
    Ua, Ub = np.where(g["mask"], ua, np.nan), np.where(g["mask"], ub, np.nan)
    if not through:
        ax.streamplot(X, Y, Ua, Ub, density=1.6 * opts.stream_density, **style)
        return note
    # Through-flow: seed every edge where flow enters, plus where it reverses (recirculation).
    n = int(40 * opts.stream_density)
    seeds = []
    # (line points, normal velocity along the edge, inward sign) for bottom, top, left, right
    edges = ((np.column_stack([X, np.full(len(X), Y[0] + 0.5 * (Y[1] - Y[0]))]), Ub[0], +1),
             (np.column_stack([X, np.full(len(X), Y[-1] - 0.5 * (Y[1] - Y[0]))]), Ub[-1], -1),
             (np.column_stack([np.full(len(Y), X[0] + 0.5 * (X[1] - X[0])), Y]), Ua[:, 0], +1),
             (np.column_stack([np.full(len(Y), X[-1] - 0.5 * (X[1] - X[0])), Y]), Ua[:, -1], -1))
    for line, normal_vel, sign in edges:
        inflow = np.nan_to_num(normal_vel * sign) > 0.2 * opts.uref
        if inflow.sum() > 2:
            idx = np.flatnonzero(inflow)
            seeds.append(line[idx[np.linspace(0, len(idx) - 1, min(n, len(idx))).astype(int)]])
    flow_comp = Ua if opts.flow == a else Ub
    reverse = np.nan_to_num(flow_comp) < 0
    if reverse.any():
        step = max(1, len(X) // 30)
        coarse = np.zeros_like(reverse)
        coarse[::step, ::step] = True
        pick = reverse & coarse
        XX, YY = np.meshgrid(X, Y)
        seeds.append(np.column_stack([XX[pick], YY[pick]]))
    if not seeds:
        ax.streamplot(X, Y, Ua, Ub, density=opts.stream_density, **style)
        return note
    # broken_streamlines=True stops a line where another already runs, so lines entering from
    # two edges do not pile up into thick bands; seeds still come only from the inflow edges.
    ax.streamplot(X, Y, Ua, Ub, start_points=np.concatenate(seeds), density=2.0 * opts.stream_density,
                  integration_direction="forward", **style)
    return note + " seeded along the inflow edges and in reversed flow"


def figure_plane(plane, limits, opts, out, index):
    g = plane["grid"]
    a, b = g["axes"]
    X, Y = g["x"] / opts.scale, g["y"] / opts.scale
    extent = (X[0], X[-1], Y[0], Y[-1])
    aspect = (Y[-1] - Y[0]) / max(X[-1] - X[0], 1e-30)
    keys = [k for k in plane["keys"] if opts.derived.get(k) in g]
    if not keys:
        return None
    stacked = aspect < 0.5 and len(keys) > 1
    width = 6.6 if stacked else 4.6
    h = width * aspect + 0.9
    shape = (len(keys), 1) if stacked else (1, len(keys))
    fig, axes = plt.subplots(*shape, figsize=(width + 1.4, h * len(keys)) if stacked else (len(keys) * (width + 1.3), h + 0.4),
                             squeeze=False, layout="constrained")
    stream_note = None
    panels = []
    for ax, key in zip(axes.ravel(), keys):
        title, label, cmap_name, div = FIELD_STYLE[key]
        lo, hi, clipped = limits[(plane["axis"], key)]
        values = np.ma.masked_invalid(g[opts.derived[key]])
        cmap = plt.get_cmap(cmap_name).copy()
        cmap.set_bad(SOLID_GREY)
        norm = TwoSlopeNorm(vcenter=0.0, vmin=lo, vmax=hi) if (div and lo < 0 < hi) else Normalize(lo, hi)
        im = ax.imshow(values, origin="lower", extent=extent, cmap=cmap, norm=norm,
                       interpolation="bilinear", rasterized=True, aspect="equal")
        levels = np.linspace(lo, hi, 11)[1:-1]
        if div:  # contours of numerical noise around zero only add stripes
            levels = levels[np.abs(levels) > 0.15 * max(abs(lo), abs(hi))]
        if np.isfinite(values.filled(np.nan)).sum() > 10:
            ax.contour(X, Y, values, levels=levels, colors="k", linewidths=0.3, alpha=0.45)
        if key in ("speed", "vortx") and opts.vel and stream_note is None:
            stream_note = draw_streamlines_2d(ax, plane, opts)
        if plane["section"] is not None:
            ax.add_collection(LineCollection(plane["section"], colors="black", linewidths=0.9))
        elif (~g["mask"]).any():
            ax.contour(X, Y, g["mask"].astype(float), levels=[0.5], colors="black", linewidths=0.8)
        cb = fig.colorbar(im, ax=ax, shrink=0.9, pad=0.01, extend="both" if clipped else "neither")
        cb.set_label(label)
        ax.set_xlim(X[0], X[-1])
        ax.set_ylim(Y[0], Y[-1])
        ax.set_xlabel(f"{AXES[a]}{opts.len_suffix}")
        ax.set_ylabel(f"{AXES[b]}{opts.len_suffix}")
        ax.set_title(title)
        panels.append({"field": label, "range": [lo, hi], "colormap": cmap_name, "clipped_to_percentiles_0.5_99.5": clipped})
    where = f"{AXES[plane['axis']]} = {plane['pos'] / opts.scale:.4g}{opts.len_value_suffix}"
    fig.suptitle(f"Plane {where}" + ("  (cross-flow)" if plane["axis"] == opts.flow else ""))
    name = save(fig, out, f"fig{index:02d}_plane_{AXES[plane['axis']]}{index}")
    return {"file": name, "plane": where, "crop": {AXES[k]: list(v) for k, v in plane["crop"].items()},
            "crop_reason": plane["crop_note"], "streamlines": stream_note, "panels": panels,
            "caption": f"{', '.join(FIELD_STYLE[k][0].lower() for k in keys)} on plane {where}, cropped to the "
                       f"{plane['crop_note']}; colour limits shared by every plane with this orientation"
                       + (f"; {stream_note}" if stream_note else "") + "."}


# ---------------------------------------------------------------- 3D views
def drape_seeds(body, u_dir, n, rng, size=None):
    """Seeds upstream of area-weighted points on the body, offset off the wall, so each
    streamline passes close to the surface and the lines cover the whole body."""
    surf = body.triangulate().compute_normals(cell_normals=True, point_normals=False, auto_orient_normals=True)
    areas = surf.compute_cell_sizes(length=False, volume=False).cell_data["Area"]
    centres = surf.cell_centers().points
    normals = surf.cell_data["Normals"]
    pick = rng.choice(surf.n_cells, size=min(n, surf.n_cells), replace=False, p=areas / areas.sum())
    size = size or np.ptp(body.points, axis=0).max()
    pts = centres[pick] + 0.008 * size * normals[pick]
    # Start each line a short, fixed distance ahead of its own surface point, so lines over a
    # wing tip do not begin a fuselage length upstream and clutter the view.
    return pts - 0.12 * size * u_dir[None, :]


def vortex_seeds(volume, body, plane_axis, pos, opts, bounds, rng, per_core=28, max_cores=6):
    """Small discs of seeds around the strongest streamwise-vorticity cores on a wake plane."""
    if "vortx" not in opts.derived:
        return np.empty((0, 3)), []
    crop, _ = auto_crop(volume, body, plane_axis, pos, opts, bounds)
    g = sample_plane(volume, plane_axis, pos, crop, 260)
    w = np.abs(g.get(opts.derived["vortx"], np.full(g["mask"].shape, np.nan)))
    if not np.isfinite(w).any():
        return np.empty((0, 3)), []
    a, b = g["axes"]
    XX, YY = np.meshgrid(g["x"], g["y"])
    order = np.argsort(np.nan_to_num(w, nan=-1).ravel())[::-1]
    wmax = np.nanmax(w)
    size = np.ptp(box_of(body) if body is not None else bounds, axis=1).max()
    if wmax * size / opts.scale < 0.05:  # no vortices here, only numerical noise
        return np.empty((0, 3)), []
    sep = 0.08 * max(np.ptp(g["x"]), np.ptp(g["y"]))
    cores = []
    for k in order[:5000]:
        if w.ravel()[k] < 0.3 * wmax or len(cores) >= max_cores:
            break
        c = np.array([XX.ravel()[k], YY.ravel()[k]])
        if all(np.hypot(*(c - d)) > sep for d in cores):
            cores.append(c)
    pts = []
    r = 0.25 * sep
    for c in cores:
        ang, rad = rng.random(per_core) * 2 * np.pi, r * np.sqrt(rng.random(per_core))
        p = np.zeros((per_core, 3))
        p[:, plane_axis] = pos
        p[:, a], p[:, b] = c[0] + rad * np.cos(ang), c[1] + rad * np.sin(ang)
        pts.append(p)
    return (np.concatenate(pts) if pts else np.empty((0, 3))), cores


def clip_lines(lines, box):
    if lines is None:
        return None
    clipped = lines.clip_box(box.ravel(), invert=False)
    clipped = clipped.extract_geometry() if not isinstance(clipped, pv.PolyData) else clipped
    return clipped if clipped.n_points else None


def compute_streamlines(volume, seeds, opts, length, direction="both"):
    seeds = seeds[volume.find_containing_cell(seeds) >= 0]
    if not len(seeds):
        return None, 0
    lines = volume.streamlines_from_source(pv.PolyData(seeds), vectors=opts.vel, integration_direction=direction,
                                           max_length=length, initial_step_length=0.2, step_unit="cl",
                                           max_steps=40000)
    return (lines if lines.n_points else None), len(seeds)


def wake_slice_3d(volume, axis, pos, crop, key, field_kind):
    o = np.array(volume.center)
    o[axis] = pos
    slc = volume.slice(normal=np.eye(3)[axis], origin=o)
    if not slc.n_points:
        return None, None
    box = box_of(volume).copy()
    eps = 1e-6 * np.ptp(box)
    box[axis] = (pos - eps, pos + eps)
    for i, rng in crop.items():
        if i != axis:
            box[i] = rng
    slc = slc.clip_box(box.ravel(), invert=False)
    return (slc if slc.n_points else None), box


def fit_camera(p, points, toward_eye, up, left=0.03, right=0.03, bottom=0.17, top=0.04):
    """Aim the camera so every point is inside the window minus the given margins (fractions of
    the window). The bottom margin is the strip that holds the colour bars."""
    d = np.asarray(toward_eye, float) / np.linalg.norm(toward_eye)
    r = np.cross(up, d)
    r /= np.linalg.norm(r)
    u = np.cross(d, r)
    tan_v = np.tan(np.radians(p.camera.view_angle) / 2)
    tan_h = tan_v * p.window_size[0] / p.window_size[1]
    target_c = np.array([left - right, bottom - top])  # centre and size of the free area, window = [-1, 1]
    target_s = 2 * np.array([1 - left - right, 1 - bottom - top])
    centre = 0.5 * (points.min(axis=0) + points.max(axis=0))
    dist = 4 * np.ptp(points, axis=0).max()
    for _ in range(60):
        rel = points - centre
        depth = dist - rel @ d
        xy = np.column_stack([rel @ r / (depth * tan_h), rel @ u / (depth * tan_v)])
        lo, hi = xy.min(axis=0), xy.max(axis=0)
        off = 0.5 * (lo + hi) - target_c
        centre = centre + dist * (off[0] * tan_h * r + off[1] * tan_v * u)
        nearest = ((points - centre) @ d).max()
        dist = max(dist * float(((hi - lo) / target_s).max()), nearest + 0.05 * dist)
    p.camera_position = [centre + d * dist, centre, u]
    p.reset_camera_clipping_range()


def figure_3d(ctx, view, style):
    """Body coloured by Cp (mirrored for half models), streamtubes, faded wake planes, vortex surfaces."""
    opts = ctx["opts"]
    dark = style == "showcase"
    fg = "white" if dark else "black"
    p = pv.Plotter(window_size=(2400, 1400))
    if dark:
        p.set_background("#10151f", top="#33415c")
    else:
        p.set_background("white")
    bar = dict(color=fg, vertical=False, fmt="%.2g", title_font_size=22, label_font_size=18, width=0.22,
               height=0.035, position_y=0.04, n_labels=5, font_family="arial")
    sym = ctx["sym"]
    focus, content = [], []  # boxes for sizes; points the camera must keep in view
    if ctx["body"] is not None:
        surf = mirrored(ctx["body"], sym)
        focus.append(box_of(surf))
        content.append(surf.points)
        if ctx["body_cp"] and "nf_cp" in surf.point_data:
            lo, hi, _ = ctx["body_cp_limits"]
            p.add_mesh(surf, scalars="nf_cp", cmap="RdBu_r", clim=(lo, hi), smooth_shading=True, specular=0.35,
                       specular_power=25, scalar_bar_args={**bar, "title": "surface Cp\n", "position_x": 0.05})
        else:
            p.add_mesh(surf, color=(0.75, 0.76, 0.78), smooth_shading=True, specular=0.4, specular_power=25)
    # Wake planes, faded to transparent where the flow equals the free stream.
    field = ctx["plane_field"][style]
    title, label, cmap, div = FIELD_STYLE[field]
    arr = opts.derived[field]
    if div:
        m = ctx["limits3d"][field]
        clim, opacity = (-m, m), [1.0, 0.85, 0.0, 0.85, 1.0]
        cmap = "PuOr_r" if dark else cmap
    else:
        clim = ctx["limits3d"][field]
        opacity = [1.0, 0.9, 0.6, 0.15, 0.0] if field in ("cp0", "speed") else [0, 0.3, 0.7, 1, 1]
    shown = []
    for axis, pos, crop in ctx["wake_planes"]:
        slc, box = wake_slice_3d(opts.volume, axis, pos, crop, arr, field)
        if slc is None:
            continue
        slc = mirrored(slc, sym)
        frame = mirrored(pv.Box(bounds=box.ravel()).extract_feature_edges(), sym)
        if not dark:
            p.add_mesh(frame, color="#9a9a9a", line_width=1.0)
        p.add_mesh(slc, scalars=arr, cmap=cmap, clim=clim, opacity=opacity, lighting=False,
                   show_scalar_bar=False)
        content.append(frame.points)
        shown.append(f"{AXES[axis]} = {pos / opts.scale:.3g}{opts.len_value_suffix}")
    dummy = pv.PolyData(np.array([box_of(opts.volume)[:, 0]]))
    dummy[arr] = [clim[0]]
    p.add_mesh(dummy, scalars=arr, cmap=cmap, clim=clim, opacity=0.0,
               scalar_bar_args={**bar, "title": f"wake planes: {VTK_TITLE[field]}\n", "position_x": 0.39})
    # Vortex surfaces (Q-criterion) in the showcase view.
    qnote = ""
    if dark and ctx.get("qsurf") is not None:
        p.add_mesh(mirrored(ctx["qsurf"], sym), color="#8fd3ff", opacity=0.55, smooth_shading=True, specular=0.6,
                   ambient=0.25)
        qnote = f"; translucent surfaces: Q·(L/U)² = {ctx['q_level']:.3g}"
    # Streamtubes.
    for lines, radius_f, name in ((ctx["lines"], 0.0011, "draped"), (ctx["vlines"], 0.0016, "vortex")):
        if lines is None:
            continue
        size = np.ptp(focus[0], axis=1).max() if focus else np.ptp(box_of(opts.volume))
        tubes = mirrored(lines.tube(radius=radius_f * size, n_sides=8), sym)
        content.append(tubes.points)
        p.add_mesh(tubes, scalars="nf_speed", cmap="plasma" if dark else "viridis", clim=ctx["speed_clim"],
                   smooth_shading=True, specular=0.3, ambient=0.35, diffuse=0.75,
                   scalar_bar_args={**bar, "title": "streamlines: speed / U\n", "position_x": 0.73})
    span, up = ctx["span_up"]
    eye = np.zeros(3)
    side = ctx["side_sign"]
    presets = {"rear": (1.0, 0.75, 0.85), "downstream": (1.0, 0.75, 0.85), "front": (-1.0, 0.8, 0.6),
               "upstream": (-1.0, 0.8, 0.6), "side": (0.0, 1.0, 0.05), "top": (0.05, 0.0, 1.0)}
    f, s, u = presets.get(view, presets["rear"])
    eye[opts.flow], eye[span], eye[up] = f, side * s, u
    points = np.concatenate(content) if content else box_of(opts.volume).T
    fit_camera(p, np.asarray(points, float), eye, np.eye(3)[up] if view != "top" else np.eye(3)[opts.flow])
    p.enable_depth_peeling(number_of_peels=6)
    p.enable_anti_aliasing("ssaa")
    path = ctx["out"] / f"fig_3d_{style}_{view}.png"
    p.screenshot(str(path))
    p.close()
    n_lines = sum(int(lines.n_lines) for lines in (ctx["lines"], ctx["vlines"]) if lines is not None)
    return {"file": path.name, "style": style, "view": view, "planes": shown, "plane_field": label,
            "plane_range": list(map(float, clim)), "n_streamlines": n_lines * (2 if sym else 1),
            "mirrored": sym is not None,
            "caption": f"{'Mirrored half model' if sym else 'Body'} coloured by surface Cp; {title.lower()} "
                       f"({label}) on wake planes at {', '.join(shown) or 'none'}, fading to transparent where the "
                       f"flow equals the free stream; streamtubes coloured by |U|/U, {ctx['seed_note']}{qnote}; "
                       f"view from {view}."}


def vortex_surface(volume, opts, focus_box, level):
    if "q" not in opts.derived:
        return None, None
    centres = volume.cell_centers().points
    inside = np.all((centres >= focus_box[:, 0]) & (centres <= focus_box[:, 1]), axis=1)
    sub = volume.extract_cells(np.flatnonzero(inside))
    if not sub.n_points:
        return None, None
    qv = np.asarray(sub.point_data[opts.derived["q"]])
    if level is None:
        # Boundary layers and wall corners have large Q too; judge vortices away from them.
        away = np.asarray(sub.point_data[opts.derived["speed"]]) > 0.6
        pos = qv[(qv > 0) & away]
        if not pos.size:
            return None, None
        level = 0.1 * float(np.percentile(pos, 99.95))
    iso = sub.contour([level], scalars=opts.derived["q"])
    if not iso.n_points:
        return None, level
    conn = iso.connectivity("all")
    region = np.asarray(conn.cell_data["RegionId"])
    ids, counts = np.unique(region, return_counts=True)
    keep = ids[counts >= 0.03 * counts.max()]
    iso = conn.extract_cells(np.flatnonzero(np.isin(region, keep))).extract_surface(algorithm="dataset_surface")
    return iso.smooth(n_iter=20), level


# ---------------------------------------------------------------- derived fields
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
        deriv = volume.compute_derivative(scalars=vel, gradient=False, vorticity=True, qcriterion=True)
        volume.point_data["nf_vortx"] = deriv.point_data["vorticity"][:, opts.flow] * opts.scale / opts.uref
        volume.point_data["nf_q"] = deriv.point_data["qcriterion"] * (opts.scale / opts.uref) ** 2
        names["vortx"], names["q"] = "nf_vortx", "nf_q"
    return names


def surface_cp(body, volume, prs, p_ref, q):
    if body is None or not prs:
        return None
    if prs not in body.point_data and prs in body.cell_data:
        body = body.cell_data_to_point_data()
    if prs in body.point_data:
        body.point_data["nf_cp"] = (np.asarray(body.point_data[prs], float) - p_ref) / q
        return body
    return None


# ---------------------------------------------------------------- main
def check_3d_drawing():
    """Stop with a message where VTK would crash the interpreter.

    Without a usable OpenGL driver on Windows, VTK falls back to Mesa's osmesa.dll,
    and drawing is an access violation if that library is missing too. Creating a
    window can be enough to crash, so try it in a separate process.
    """
    if sys.platform != "win32":
        return
    code = ("import os, pyvista as pv; p = pv.Plotter(off_screen=True, window_size=(64, 64)); "
            "p.add_mesh(pv.Sphere()); p.screenshot(None); os._exit(0)")
    trial = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, errors="replace")
    if trial.returncode:
        reason = (trial.stderr.strip().splitlines() or ["no error text"])[-1]
        raise SystemExit("cannot draw the 3D figures: a small test image failed, usually because this Windows session "
                         "has no usable OpenGL driver. Update the graphics driver, run from a normal desktop session, "
                         "or install Mesa (https://github.com/pal1000/mesa-dist-win).\n"
                         f"Exit code {trial.returncode}: {reason}")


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
    ap.add_argument("--flow-axis", default="x", help="main flow axis; the free-stream direction itself is "
                    "measured on the upstream face, so incidence is handled")
    ap.add_argument("--plane", action="append", default=[], help="axis:position or axis:mid; repeatable")
    ap.add_argument("--plane-fields", help="panels for every 2D plane, from speed,cp,cp0,vortx (default: "
                    "speed,cp on planes along the flow; cp0,vortx on cross-flow planes)")
    ap.add_argument("--crop", help="x=a:b,y=c:d in units of L for all plane figures (default: automatic)")
    ap.add_argument("--plane-resolution", type=int, default=700, help="samples across each plane figure")
    ap.add_argument("--seed-line", action="append", default=[],
                    help="x=..,y=a:b,z=..,n=N (physical units or mid); repeatable; replaces draped seeds")
    ap.add_argument("--seed-box", action="append", default=[],
                    help="x=a:b,y=c:d,z=e:f,n=N random seeds in a box; repeatable; replaces draped seeds")
    ap.add_argument("--seeds", type=int, default=180, help="number of draped seeds over the body")
    ap.add_argument("--wake-plane", "--composite-plane", dest="wake_plane", action="append", default=[],
                    help="cross-section in the 3D views (axis:position); repeatable (default: 4 behind the body)")
    ap.add_argument("--wake-crop", "--composite-crop", dest="wake_crop",
                    help="y=a:b,z=c:d (m) extent of the 3D wake planes (default: the wake region)")
    ap.add_argument("--wake-field", "--composite-field", dest="wake_field", choices=sorted(FIELD_STYLE),
                    help="colour of wake planes in the paper view (default cp0; the showcase uses vortx)")
    ap.add_argument("--views", "--composite-view", dest="views", default="rear,front",
                    help="comma list of rear, front, side, top (upstream/downstream also accepted)")
    ap.add_argument("--styles", default="paper,showcase", help="paper (white), showcase (dark, vortex surfaces)")
    ap.add_argument("--mirror", default="auto", help="auto (patch named sym*), off, or the axis normal "
                    "to the symmetry plane: y finds the plane where the body meets the domain, y:0 gives it")
    ap.add_argument("--q-level", type=float, help="Q·(L/U)² of the vortex surfaces (default: 10%% of the strong-vortex level)")
    ap.add_argument("--body-field", choices=("cp", "grey"), default="cp")
    ap.add_argument("--clip", help="percentiles for colour limits, e.g. 1,99 (default: full range unless a "
                    "few points would wash out the field, then 0.5,99.5 and the colour bars get arrows)")
    ap.add_argument("--stream-density", type=float, default=1.2)
    ap.add_argument("--two-d", action="store_true", help="one-cell-thick 2D case: mid-plane only")
    # Accepted for compatibility with earlier versions; no longer needed.
    ap.add_argument("--stream-color", help=argparse.SUPPRESS)
    ap.add_argument("--plane-threshold", type=float, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    volume, patches, info = case_io.load(args.result, args.time)
    volume = volume.cell_data_to_point_data(pass_cell_data=False) if not volume.point_data.keys() else volume
    bounds = box_of(volume)
    span = bounds[:, 1] - bounds[:, 0]
    flow = axis_index(args.flow_axis)
    thin = int(np.argmin(span))
    two_d = args.two_d or span[thin] < 0.02 * span.max()
    if not two_d:
        check_3d_drawing()

    vel = case_io.ensure_vector(volume, case_io.find_field(volume, args.velocity_field, case_io.VELOCITY_NAMES))
    prs = case_io.find_field(volume, args.pressure_field, case_io.PRESSURE_NAMES)
    if vel is None and prs is None and not args.scalar_field:
        raise SystemExit("no velocity or pressure field found; pass --velocity-field/--pressure-field")

    class O:  # plotting options shared by figure functions
        pass
    opts = O()
    opts.volume, opts.vel, opts.flow = volume, vel, flow
    opts.scale = args.length or 1.0
    opts.len_suffix = "/L (–)" if args.length else " (m)"
    opts.len_value_suffix = "L" if args.length else " m"
    opts.crop = parse_ranges(args.crop, opts.scale)
    opts.stream_density = args.stream_density
    opts.plane_resolution = args.plane_resolution
    speed_all = np.linalg.norm(volume.point_data[vel], axis=1) if vel else None
    opts.uref = args.velocity or (float(np.percentile(speed_all, 99)) if vel else 1.0)
    opts.u_dir = freestream_direction(volume, vel, flow, bounds)
    # Smallest colour range worth drawing, for quantities that are truly non-dimensional.
    opts.floor = {"speed": 0.05, "cp": 0.05, "cp0": 0.05} if args.velocity else {}
    if args.velocity and args.length:
        opts.floor["vortx"] = 0.1
    speed_label = "|U|/U_ref (–)" if args.velocity else "|U|/U_99 (–)"
    clip = tuple(float(v) for v in args.clip.split(",")) if args.clip else None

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

    requested = [k.strip() for k in (args.plane_fields or "").split(",") if k.strip()]
    unknown = set(requested) - set(FIELD_STYLE)
    if unknown:
        raise SystemExit(f"--plane-fields: unknown {sorted(unknown)}; choose from {sorted(FIELD_STYLE)}")
    rho_factor = 1.0 if args.kinematic_pressure else args.density
    opts.derived = add_derived_fields(volume, vel, prs, p_ref, q, rho_factor, opts, want_vorticity=not two_d)
    FIELD_STYLE["speed"] = (FIELD_STYLE["speed"][0], speed_label, "viridis", False)
    FIELD_STYLE["vortx"] = ("Streamwise vorticity", f"ω_{AXES[flow]}·L/U (–)", "RdBu_r", True)
    if not args.velocity:
        unit = "m²/s², kinematic" if args.kinematic_pressure else "Pa"
        FIELD_STYLE["cp"] = ("Static pressure", f"p − p_ref ({unit})", "RdBu_r", True)
        FIELD_STYLE["cp0"] = ("Total pressure", f"p0 − p_ref ({unit})", "magma", False)
    if args.scalar_field:
        opts.derived["scalar"] = args.scalar_field
        FIELD_STYLE["scalar"] = (args.scalar_field, args.scalar_label or args.scalar_field, "inferno", False)
        requested = (requested or ["speed", "cp"]) + ["scalar"]

    groups = patches or case_io.classify_boundary(volume, flow)
    body = body_surface(groups)
    body = surface_cp(body, volume, prs, p_ref, q) or body
    sym = None if two_d else find_symmetry(groups, args.mirror, flow, bounds, body)
    if sym is None and not two_d and args.mirror == "auto":
        faces = touched_faces(body, flow, bounds)
        if len(faces) == 1:
            name = AXES[faces[0][0]]
            print(f"note: the body runs into the domain face {name} = {faces[0][1]:g}; if that is the symmetry plane of a "
                  f"half model (not the ground), add --mirror {name} to show the whole body", file=sys.stderr)

    # ---- planes: defaults from the geometry
    planes = [parse_plane(s, bounds) for s in args.plane]
    span_ax, up_ax = frame_axes(flow, sym, body, bounds)
    if two_d:
        planes = [(thin, 0.5 * (bounds[thin, 0] + bounds[thin, 1]))]
    elif not planes:
        if body is not None:
            bb = box_of(body)
            # along the flow: two span stations through the body (40% and 80% from the root/side)
            root = bb[span_ax, 1] if (sym is not None and abs(bb[span_ax, 1] - sym[1]) < abs(bb[span_ax, 0] - sym[1])) else bb[span_ax, 0]
            tip = bb[span_ax, 0] if root == bb[span_ax, 1] else bb[span_ax, 1]
            fracs = (0.4, 0.8) if sym is not None else (0.5,)
            planes = [(span_ax, root + f * (tip - root)) for f in fracs]
            size = bb[flow, 1] - bb[flow, 0]
            x0 = outer_trailing_edge(body, flow, span_ax)
            planes += [(flow, s) for s in (x0 + 0.1 * size, x0 + 0.6 * size)
                       if bounds[flow, 0] < s < bounds[flow, 1]]
        else:
            planes = [(up_ax, 0.5 * (bounds[up_ax, 0] + bounds[up_ax, 1]))]
            planes += [(flow, bounds[flow, 0] + f * span[flow]) for f in (0.25, 0.5, 0.75)]

    manifest = {"source": info, "velocity_field": vel, "pressure_field": prs,
                "reference": {"length": args.length, "velocity": opts.uref,
                              "velocity_note": "given" if args.velocity else "99th percentile of |U| (no --velocity)",
                              "p_ref": p_ref, "p_ref_note": p_ref_note,
                              "kinematic_pressure": args.kinematic_pressure,
                              "free_stream_direction": np.round(opts.u_dir, 5).tolist()},
                "two_d": bool(two_d), "boundary_groups": sorted(groups),
                "symmetry_plane": None if sym is None else {"axis": AXES[sym[0]], "position": sym[1]},
                "figures": []}

    domain_file = (figure_domain_2d(volume, groups, flow, thin, opts, out) if two_d
                   else figure_domain(volume, groups, flow, opts.u_dir, body, out))
    manifest["figures"].append({"file": domain_file, "caption": "Computational domain with boundary groups and the "
                                "free-stream direction (left); walls by patch (right)."})
    mesh_axis, mesh_pos = planes[0]
    manifest["figures"].append({"file": figure_mesh(volume, body, mesh_axis, mesh_pos, opts, out),
                                "caption": f"Mesh on plane {AXES[mesh_axis]} = {mesh_pos:.4g} m: overview, the body "
                                           f"section and the near-wall cells; {volume.n_cells:,} cells in total."})

    prepared = []
    for axis, pos in planes:
        pl = prepare_plane(volume, body, axis, pos, plane_fields_for(axis, opts, requested), opts, bounds)
        if pl:
            prepared.append(pl)
    # Colour limits shared by planes of the same orientation (comparable), per quantity.
    limits = {}
    for axis in {pl["axis"] for pl in prepared}:
        for key in {k for pl in prepared if pl["axis"] == axis for k in pl["keys"]}:
            name = opts.derived.get(key)
            chunks = [pl["grid"][name].ravel() for pl in prepared if pl["axis"] == axis and name in pl["grid"]]
            if chunks:
                limits[(axis, key)] = robust_limits(np.concatenate(chunks), clip, FIELD_STYLE[key][3],
                                                      opts.floor.get(key, 0.0))
                if key == "speed":
                    limits[(axis, key)] = (0.0,) + limits[(axis, key)][1:]
    for i, pl in enumerate(prepared, start=3):
        entry = figure_plane(pl, limits, opts, out, i)
        if entry:
            manifest["figures"].append(entry)

    # ---- 3D views
    if vel and not two_d:
        rng = np.random.default_rng(0)
        bb = box_of(body) if body is not None else bounds
        size = np.ptp(bb, axis=1).max()
        wake = [parse_plane(s, bounds) for s in args.wake_plane]
        if not wake:
            length = bb[flow, 1] - bb[flow, 0]
            x0 = outer_trailing_edge(body, flow, span_ax) if body is not None else bb[flow, 1]
            wake = [(flow, x0 + f * length) for f in (0.03, 0.25, 0.55, 0.9)
                    if bounds[flow, 0] < x0 + f * length < bounds[flow, 1]]
        given_crop = parse_ranges(args.wake_crop)
        wake_planes = []
        for axis, pos in wake:
            crop = given_crop or auto_crop(volume, body, axis, pos, opts, bounds)[0]
            wake_planes.append((axis, pos, crop))
        seeds, notes = [], []
        for spec in args.seed_line:
            a, b, n = parse_seed_line(spec, bounds)
            seeds.append(pv.Line(a, b, resolution=n - 1).points)
            notes.append(f"{n} on a line")
        for spec in args.seed_box:
            lo, hi, n = parse_box(spec, bounds)
            seeds.append(lo + rng.random((n, 3)) * (hi - lo))
            notes.append(f"{n} in a box")
        if not seeds and body is not None:
            walls = [g for n, g in groups.items() if is_wall(n) and g.n_cells] or [body]
            for w in walls:
                seeds.append(drape_seeds(w.extract_surface(algorithm="dataset_surface"), opts.u_dir,
                                         max(12, args.seeds // len(walls)), rng, size=np.ptp(bb, axis=1).max()))
            notes.append(f"about {args.seeds} seeds upstream of area-weighted points, shared equally between "
                         f"{len(walls)} wall patch(es) (draped)")
        elif not seeds:
            lat = inplane_axes(flow)
            G0, G1 = np.meshgrid(np.linspace(*bounds[lat[0]], 18)[1:-1], np.linspace(*bounds[lat[1]], 10)[1:-1])
            pts = np.zeros((G0.size, 3))
            pts[:, flow] = bounds[flow, 0] + 0.02 * span[flow]
            pts[:, lat[0]], pts[:, lat[1]] = G0.ravel(), G1.ravel()
            seeds.append(pts)
            notes.append("rake across the inlet")
        length = 3.0 * max(size, 1e-12) + (bounds[flow, 1] - bb[flow, 1])
        # Draped seeds already sit just upstream of the body: integrate forward only.
        lines, n_in = compute_streamlines(volume, np.concatenate(seeds), opts, length,
                                          "forward" if not (args.seed_line or args.seed_box) else "both")
        vlines, vnote = None, ""
        if wake_planes and "vortx" in opts.derived:
            vs, cores = vortex_seeds(volume, body, wake_planes[0][0], wake_planes[0][1], opts, bounds, rng)
            if len(vs):
                vlines, nv = compute_streamlines(volume, vs, opts, length)
                vnote = f"; {nv} seeds in {len(cores)} vortex cores found on the first wake plane"
        speed_vals = np.concatenate([ln["nf_speed"] for ln in (lines, vlines) if ln is not None]) if (lines is not None or vlines is not None) else np.array([0.0, 1.0])
        focus = np.column_stack([bb[:, 0] - 0.15 * np.ptp(bb, axis=1), bb[:, 1] + 0.15 * np.ptp(bb, axis=1)])
        # An inclined wake leaves the body's own box: keep lines and vortices up to the wake planes.
        for axis, _, crop in wake_planes:
            for i, (lo, hi) in crop.items():
                if axis == flow and i != flow:
                    focus[i] = min(focus[i, 0], lo), max(focus[i, 1], hi)
        last = max([pos for _, pos, _ in wake_planes], default=bb[flow, 1])
        focus[flow, 1] = min(bounds[flow, 1], max(bb[flow, 1], last) + 0.1 * (bb[flow, 1] - bb[flow, 0]))
        focus = np.column_stack([np.maximum(focus[:, 0], bounds[:, 0]), np.minimum(focus[:, 1], bounds[:, 1])])
        lines = clip_lines(lines, focus)
        vlines = clip_lines(vlines, focus)
        qsurf, qlevel = (None, None)
        if "showcase" in args.styles:
            qsurf, qlevel = vortex_surface(volume, opts, focus, args.q_level)
        limits3d = {}
        for key in ("cp0", "vortx", "speed", "cp"):
            name = opts.derived.get(key)
            if not name:
                continue
            vals = []
            for axis, pos, crop in wake_planes:
                g = sample_plane(volume, axis, pos, crop, 160)
                if name in g:
                    vals.append(g[name].ravel())
            if vals:
                lo, hi, _ = robust_limits(np.concatenate(vals), clip, FIELD_STYLE[key][3], opts.floor.get(key, 0.0))
                limits3d[key] = max(abs(lo), abs(hi)) if FIELD_STYLE[key][3] else (lo, min(hi, 1.0) if key == "cp0" else hi)
        body_cp_limits = robust_limits(body.point_data["nf_cp"], clip, True) if (
            body is not None and "nf_cp" in body.point_data) else None
        default_field = args.wake_field or ("cp0" if "cp0" in limits3d else "speed")
        ctx = {"opts": opts, "out": out, "body": body, "sym": sym, "lines": lines, "vlines": vlines,
               "wake_planes": wake_planes, "limits3d": limits3d, "speed_clim": robust_limits(speed_vals, clip, False)[:2],
               "plane_field": {"paper": default_field,
                               "showcase": "vortx" if "vortx" in limits3d else default_field},
               "body_cp": args.body_field == "cp", "body_cp_limits": body_cp_limits,
               "qsurf": qsurf, "q_level": qlevel, "span_up": (span_ax, up_ax),
               "side_sign": -1.0 if (sym is not None and bb[span_ax].mean() < sym[1]) else 1.0,
               "seed_note": f"{'; '.join(notes)} ({n_in} inside the fluid){vnote}"}
        if lines is None and vlines is None:
            print("warning: no streamlines produced; check the seeds lie inside the fluid", file=sys.stderr)
        for style in [s.strip() for s in args.styles.split(",") if s.strip()]:
            for view in [v.strip() for v in args.views.split(",") if v.strip()]:
                if ctx["plane_field"][style] in limits3d:
                    manifest["figures"].append(figure_3d(ctx, view, style))
    (out / "figures.json").write_text(json.dumps(manifest, indent=2, default=float), encoding="utf-8")
    print(json.dumps({"out": str(out), "figures": [f["file"] for f in manifest["figures"]]}, indent=2))


if __name__ == "__main__":
    main()
