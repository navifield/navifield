"""Print a JSON summary of a simulation result before any figure is drawn.

Usage: python inspect_case.py RESULT [--time T]
RESULT: an OpenFOAM case directory or .foam file, or any file pyvista reads
(.vtu, .vtk, .vtm, .pvd, .cgns, .e, ...).
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import case_io  # noqa: E402

CELL_TYPES = {10: "tetra", 12: "hexahedron", 13: "wedge", 14: "pyramid", 42: "polyhedron",
              5: "triangle", 9: "quad", 3: "line"}


def summarize(array):
    a = np.asarray(array, dtype=float)
    finite = np.isfinite(a)
    out = {"components": 1 if a.ndim == 1 else a.shape[1], "non_finite": int((~finite).sum())}
    if a.ndim > 1:
        mag = np.linalg.norm(np.where(finite, a, 0), axis=1)
        out.update(magnitude_min=float(mag.min()), magnitude_max=float(mag.max()),
                   component_min=[float(v) for v in np.nanmin(a, axis=0)],
                   component_max=[float(v) for v in np.nanmax(a, axis=0)])
    else:
        out.update(min=float(np.nanmin(a)), max=float(np.nanmax(a)), mean=float(np.nanmean(a)),
                   p01=float(np.nanpercentile(a, 1)), p99=float(np.nanpercentile(a, 99)))
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("result")
    parser.add_argument("--time", type=float)
    args = parser.parse_args(argv)
    volume, patches, info = case_io.load(args.result, args.time)
    bounds = np.array(volume.bounds).reshape(3, 2)
    span = bounds[:, 1] - bounds[:, 0]
    thin = [("xyz")[i] for i in range(3) if span[i] < 0.02 * span.max()]
    summary = {
        **info,
        "n_cells": int(volume.n_cells), "n_points": int(volume.n_points),
        "cell_types": {CELL_TYPES.get(int(k), str(int(k))): v for k, v in Counter(volume.celltypes.tolist()).items()},
        "bounds": {ax: [float(bounds[i, 0]), float(bounds[i, 1])] for i, ax in enumerate("xyz")},
        "likely_2d_thin_axes": thin,
        "point_data": {k: summarize(volume.point_data[k]) for k in volume.point_data.keys()},
        "cell_data": {k: summarize(volume.cell_data[k]) for k in volume.cell_data.keys()},
        "patches": {name: {"n_faces": int(p.n_cells), "area": float(p.area)} for name, p in patches.items()},
        "guessed_fields": {
            "velocity": case_io.find_field(volume, None, case_io.VELOCITY_NAMES),
            "pressure": case_io.find_field(volume, None, case_io.PRESSURE_NAMES),
            "temperature": case_io.find_field(volume, None, case_io.TEMPERATURE_NAMES),
        },
    }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
