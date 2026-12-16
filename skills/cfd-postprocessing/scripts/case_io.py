"""Load simulation results into a volume mesh plus optional named boundary patches."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pyvista as pv

VELOCITY_NAMES = ("U", "Velocity", "velocity", "u", "UMean", "U_mean", "vel")
PRESSURE_NAMES = ("p", "Pressure", "pressure", "P", "pMean", "p_mean", "p_rgh")
TEMPERATURE_NAMES = ("T", "Temperature", "temperature", "NT", "NT11")


def _foam_reader(path: Path):
    if path.is_dir():
        markers = list(path.glob("*.foam")) + list(path.glob("*.OpenFOAM"))
        marker = markers[0] if markers else path / "case.foam"
        if not markers:
            marker.touch()
        path = marker
    reader = pv.POpenFOAMReader(str(path))
    return reader


def _named_blocks(multi, prefix=""):
    for i, block in enumerate(multi):
        name = multi.get_block_name(i) or f"{prefix}block{i}"
        if isinstance(block, pv.MultiBlock):
            yield from _named_blocks(block, name + "/")
        elif block is not None and block.n_cells:
            yield name, block


def load(path, time=None):
    """Return (volume, patches, info). patches maps patch name -> PolyData (may be empty)."""
    path = Path(path)
    info = {"source": str(path), "time": None, "times": []}
    patches: dict[str, pv.PolyData] = {}
    is_foam = path.is_dir() and (path / "system").is_dir() or path.suffix in (".foam", ".OpenFOAM")
    if is_foam:
        reader = _foam_reader(path)
        times = list(reader.time_values)
        info["times"] = times
        if times:
            chosen = times[-1] if time is None else min(times, key=lambda t: abs(t - float(time)))
            reader.set_active_time_value(chosen)
            info["time"] = chosen
        try:
            reader.enable_all_patch_arrays()
        except AttributeError:
            pass
        data = reader.read()
        volume = data["internalMesh"]
        boundary = data["boundary"] if "boundary" in data.keys() else None
        if boundary is not None:
            for name in boundary.keys():
                block = boundary[name]
                if block is not None and block.n_cells:
                    patches[name] = block.extract_surface(algorithm='dataset_surface')
    else:
        data = pv.read(str(path))
        if isinstance(data, pv.MultiBlock):
            # The volume is the largest non-surface block; named surface blocks are boundary
            # patches (ParaView / foamToVTK exports keep patch names as block names).
            named = list(_named_blocks(data))
            solids = [(n, b) for n, b in named if not isinstance(b, pv.PolyData)] or named
            vol_name, volume = max(solids, key=lambda nb: nb[1].n_cells)
            volume = volume.cast_to_unstructured_grid()
            for name, block in named:
                if block is not volume and isinstance(block, pv.PolyData) and name != vol_name:
                    patches[name] = block
        else:
            volume = data
    if not isinstance(volume, pv.UnstructuredGrid):
        volume = volume.cast_to_unstructured_grid()
    return volume, patches, info


def find_field(mesh, preferred, candidates):
    names = list(mesh.point_data.keys()) + list(mesh.cell_data.keys())
    if preferred:
        if preferred not in names:
            raise SystemExit(f"field {preferred!r} not found; available: {sorted(set(names))}")
        return preferred
    for name in candidates:
        if name in names:
            return name
    return None


def ensure_vector(mesh, base):
    """Assemble split components (Ux, Uy, Uz) into one vector array if needed."""
    if base and base in (list(mesh.point_data.keys()) + list(mesh.cell_data.keys())):
        return base
    for stem in ("U", "Velocity", "u"):
        comps = [stem + c for c in ("x", "y", "z")] or []
        for store in (mesh.point_data, mesh.cell_data):
            if all(c in store for c in comps):
                store[stem] = np.column_stack([store[c] for c in comps])
                return stem
    return None


def classify_boundary(volume, flow_axis: int, tol=1e-6):
    """Split the outer surface into named groups when the format has no patches.

    Flat faces on the min/max planes of the flow axis are inlet/outlet candidates,
    other bounding-box faces are lateral boundaries, everything else is a body
    (an internal wall such as an obstacle). The normal is checked as well as the
    position: where a half model meets its symmetry plane, the body's own faces lie
    within the tolerance of that plane too and must stay part of the body."""
    surface = volume.extract_surface(algorithm='dataset_surface').compute_normals(cell_normals=True, point_normals=False)
    centers = surface.cell_centers().points
    normals = np.abs(surface.cell_data["Normals"])
    bounds = np.array(volume.bounds).reshape(3, 2)
    span = bounds[:, 1] - bounds[:, 0]
    eps = tol * max(span.max(), 1e-30) * 1e3
    labels = np.full(surface.n_cells, "body", dtype=object)
    names = "xyz"
    for axis in range(3):
        lo = (np.abs(centers[:, axis] - bounds[axis, 0]) < eps) & (normals[:, axis] > 0.99)
        hi = (np.abs(centers[:, axis] - bounds[axis, 1]) < eps) & (normals[:, axis] > 0.99)
        if axis == flow_axis:
            labels[lo] = f"upstream face ({names[axis]} min)"
            labels[hi] = f"downstream face ({names[axis]} max)"
        else:
            labels[lo] = f"{names[axis]} min boundary"
            labels[hi] = f"{names[axis]} max boundary"
    groups = {}
    for name in dict.fromkeys(labels):
        ids = np.flatnonzero(labels == name)
        groups[name] = surface.extract_cells(ids).extract_surface(algorithm='dataset_surface')
    return groups
