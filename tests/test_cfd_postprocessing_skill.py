"""Checks for the cfd-postprocessing agent skill in skills/."""
from __future__ import annotations

import json
import py_compile
import re
import subprocess
import sys
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[1] / "skills" / "cfd-postprocessing"
SCRIPTS = SKILL / "scripts"


def test_skill_front_matter_and_links():
    text = SKILL.joinpath("SKILL.md").read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert match, "SKILL.md needs YAML front matter"
    fields = dict(line.split(":", 1) for line in match.group(1).splitlines())
    assert fields["name"].strip() == "cfd-postprocessing"
    assert 0 < len(fields["description"].strip()) <= 1024
    for link in re.findall(r"`((?:scripts|references)/[\w./-]+)`", text):
        assert (SKILL / link).exists(), link


@pytest.mark.parametrize("script", sorted(SCRIPTS.glob("*.py")), ids=lambda p: p.name)
def test_scripts_compile(script, tmp_path):
    py_compile.compile(str(script), cfile=str(tmp_path / "out.pyc"), doraise=True)


def _cylinder_case(path):
    """Potential flow past a cylinder (D = 0.1 m, axis z); exact surface Cp = 1 - 4 sin^2(theta)."""
    np = pytest.importorskip("numpy")
    pv = pytest.importorskip("pyvista")
    U, R, rho = 1.0, 0.05, 1000.0
    axes = np.linspace(-0.3, 0.7, 51), np.linspace(-0.25, 0.25, 26), np.linspace(0.0, 0.1, 5)
    grid = pv.StructuredGrid(*np.meshgrid(*axes, indexing="ij"))
    centers = grid.cell_centers().points
    mesh = grid.extract_cells(np.flatnonzero(np.hypot(centers[:, 0], centers[:, 1]) > 1.02 * R))
    X, Y, Z = mesh.points.T
    r2 = np.maximum(X**2 + Y**2, R**2)
    th = np.arctan2(Y, X)
    u = U * (1 - R**2 * np.cos(2 * th) / r2)
    v = -U * R**2 * np.sin(2 * th) / r2
    w = 0.05 * U * np.sin(np.pi * Z / 0.1)
    mesh.point_data["U"] = np.column_stack([u, v, w])
    mesh.point_data["p"] = 0.5 * rho * (U**2 - (u**2 + v**2))
    mesh.save(path)


def test_figure_script_on_synthetic_cylinder(tmp_path):
    pytest.importorskip("matplotlib")
    case = tmp_path / "cylinder.vtu"
    _cylinder_case(case)
    summary = subprocess.run([sys.executable, str(SCRIPTS / "inspect_case.py"), str(case)],
                             capture_output=True, text=True, check=True)
    assert "U" in summary.stdout and "p" in summary.stdout
    out = tmp_path / "figs"
    subprocess.run([sys.executable, str(SCRIPTS / "cfd_figures.py"), str(case), "--out", str(out),
                    "--length", "0.1", "--velocity", "1", "--density", "1000", "--p-ref", "0",
                    "--flow-axis", "x", "--plane", "z:mid", "--plane", "x:0.15",
                    "--seed-line", "x=-0.25,y=-0.1:0.1,z=mid,n=12"],
                   capture_output=True, text=True, check=True, timeout=600)
    manifest = json.loads((out / "figures.json").read_text(encoding="utf-8"))
    files = [item["file"] for item in manifest["figures"]]
    assert len(files) >= 4
    assert all((out / name).stat().st_size > 10_000 for name in files)


def test_vtm_patches_and_symmetry(tmp_path):
    pv = pytest.importorskip("pyvista")
    np = pytest.importorskip("numpy")
    sys.path.insert(0, str(SCRIPTS))
    import case_io
    import cfd_figures

    volume = pv.ImageData(dimensions=(6, 4, 3)).cast_to_unstructured_grid()
    volume.point_data["U"] = np.tile([1.0, 0.0, 0.0], (volume.n_points, 1))
    blocks = pv.MultiBlock()
    blocks["internalMesh"] = volume
    blocks["symmetryPlane"] = pv.Plane(center=(2.5, 0.0, 1.0), direction=(0, 1, 0), i_size=5, j_size=2)
    blocks["wall wing"] = pv.Sphere(radius=0.4, center=(2.5, 1.0, 1.0))
    blocks.save(tmp_path / "half.vtm")
    vol, patches, _ = case_io.load(tmp_path / "half.vtm")
    assert vol.n_cells == volume.n_cells
    assert {"symmetryPlane", "wall wing"} <= set(patches)
    bounds = cfd_figures.box_of(vol)
    sym = cfd_figures.find_symmetry(patches, "auto", 0, bounds)
    assert sym is not None and sym[0] == 1 and abs(sym[1]) < 1e-9
    body = cfd_figures.body_surface(patches)
    assert cfd_figures.mirrored(body, sym).n_points == 2 * body.n_points


@pytest.fixture
def figures():
    pytest.importorskip("pyvista")
    pytest.importorskip("matplotlib")
    sys.path.insert(0, str(SCRIPTS))
    import cfd_figures
    return cfd_figures


def test_missing_opengl_is_reported(figures, monkeypatch):
    """VTK would crash the interpreter here, so the script has to stop before it draws."""
    import ctypes
    from types import SimpleNamespace
    from vtkmodules import vtkRenderingCore

    def missing(name, **kwargs):
        raise OSError(name)

    window = SimpleNamespace(GetClassName=lambda: "vtkOSOpenGLRenderWindow")
    monkeypatch.setattr(figures, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(vtkRenderingCore, "vtkRenderWindow", lambda: window)
    monkeypatch.setattr(ctypes, "WinDLL", missing, raising=False)
    with pytest.raises(SystemExit, match="no usable OpenGL driver"):
        figures.check_3d_drawing()
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, **kwargs: None, raising=False)
    figures.check_3d_drawing()


def _box_with_hole(lo, hi, shape, hole):
    """Box mesh without patch names; hole = (lo, hi) of the cells removed to form a body."""
    import numpy as np
    import pyvista as pv
    axes = [np.linspace(a, b, n + 1) for a, b, n in zip(lo, hi, shape)]
    grid = pv.RectilinearGrid(*axes).cast_to_unstructured_grid()
    c = grid.cell_centers().points
    solid = np.all((c > hole[0]) & (c < hole[1]), axis=1)
    return grid.extract_cells(np.flatnonzero(~solid))


def _groups(volume, figures):
    import case_io
    groups = case_io.classify_boundary(volume, 0)
    return groups, figures.body_surface(groups), figures.box_of(volume)


def test_mirror_without_patch_names(figures):
    # Half model on y = 0, in a domain so large that the first row of body cells is closer to
    # the symmetry plane than the position tolerance of classify_boundary.
    np = pytest.importorskip("numpy")
    half = _box_with_hole((-100, -50, -50), (100, 0, 50), (20, 10, 10), ((-10, -10, -10), (10, 0, 10)))
    pts = half.points.copy()
    pts[np.isclose(pts[:, 1], -5.0), 1] = -0.05
    half.points = pts
    groups, body, bounds = _groups(half, figures)
    assert not any("sym" in name for name in groups)
    assert figures.box_of(body)[1, 1] == pytest.approx(0.0)
    assert figures.find_symmetry(groups, "auto", 0, bounds, body) is None
    for mode in ("y", "y:0"):
        assert figures.find_symmetry(groups, mode, 0, bounds, body) == (1, pytest.approx(0.0))
    whole = figures.box_of(figures.mirrored(body, (1, 0.0)))
    assert whole[1].tolist() == pytest.approx([-10.0, 10.0])
    for mode in ("z", "x", "y:-25"):  # not touching, along the flow, inside the domain
        with pytest.raises(SystemExit):
            figures.find_symmetry(groups, mode, 0, bounds, body)


@pytest.mark.parametrize("hole, span_up", [
    (((-1, -0.4, 0), (1, 0.4, 2)), (1, 2)),    # tall body standing on the ground, z = 0
    (((-1, -5, 4), (1, 5, 6)), (1, 2)),        # crosses the domain from wall to wall in y
    (((-1, -1, 0), (1, 1, 10)), (2, 1)),       # crosses it in z
    (((-1, -3, 4), (1, 3, 5)), (1, 2)),        # free body, wider than tall
])
def test_body_is_drawn_upright(figures, hole, span_up):
    volume = _box_with_hole((-10, -5, 0), (10, 5, 10), (20, 50, 20), hole)
    _, body, bounds = _groups(volume, figures)
    assert figures.frame_axes(0, None, body, bounds) == span_up


def test_wake_crop_follows_an_inclined_wake(figures):
    from types import SimpleNamespace

    import numpy as np
    import pyvista as pv
    slope, pos = 0.35, 8.0
    volume = pv.ImageData(dimensions=(41, 41, 61), spacing=(0.25, 0.2, 0.15), origin=(0, -4, -3))
    x, y, z = volume.points.T
    volume.point_data["nf_cp0"] = 1 - 0.8 * np.exp(-((y ** 2 + (z - slope * x) ** 2) / 0.3 ** 2))
    body = pv.Box(bounds=(0, 1, -1, 1, -0.2, 0.2))
    for u_dir in (np.array([1, 0, slope]), np.array([1.0, 0, 0])):  # also when the drift is not known
        opts = SimpleNamespace(crop={}, flow=0, derived={"cp0": "nf_cp0"}, u_dir=u_dir / np.linalg.norm(u_dir))
        crop, _ = figures.auto_crop(volume, body, 0, pos, opts, figures.box_of(volume))
        assert crop[2][0] < slope * pos - 0.5 and crop[2][1] > slope * pos + 0.5


def test_wake_crop_ignores_the_ground_boundary_layer(figures):
    from types import SimpleNamespace

    import numpy as np
    import pyvista as pv
    volume = pv.ImageData(dimensions=(21, 161, 41), spacing=(0.5, 0.25, 0.25), origin=(0, -20, 0))
    x, y, z = volume.points.T
    volume.point_data["nf_cp0"] = 1 - np.maximum(0.9 * np.exp(-z / 0.2), 0.6 * np.exp(-(y ** 2 + (z - 1) ** 2)))
    body = pv.Box(bounds=(0, 4, -1, 1, 0, 1.5))
    opts = SimpleNamespace(crop={}, flow=0, derived={"cp0": "nf_cp0"}, u_dir=np.array([1.0, 0, 0]))
    crop, _ = figures.auto_crop(volume, body, 0, 6.0, opts, figures.box_of(volume))
    assert crop[1][0] >= -4.01 and crop[1][1] <= 4.01  # the body's width plus 1.5 widths a side
    assert crop[2][0] == 0 and 2 < crop[2][1] < 6


@pytest.mark.parametrize("eye", [(1.0, 0.75, 0.85), (-1.0, 0.8, 0.6), (0.0, 1.0, 0.05)])
def test_camera_keeps_everything_above_the_colour_bars(figures, eye):
    import numpy as np
    import pyvista as pv
    points = pv.Box(bounds=(0, 12, -3, 3, -1, 4)).points.astype(float)
    p = pv.Plotter(off_screen=True, window_size=(2400, 1400))
    figures.fit_camera(p, points, eye, np.eye(3)[2])
    m = p.camera.GetCompositeProjectionTransformMatrix(2400 / 1400, 0, 1)
    m = np.array([[m.GetElement(i, j) for j in range(4)] for i in range(4)])
    h = np.column_stack([points, np.ones(len(points))]) @ m.T
    screen = 0.5 + 0.5 * h[:, :2] / h[:, 3:]
    p.close()
    assert screen[:, 0].min() > 0.02 and screen[:, 0].max() < 0.98
    assert screen[:, 1].min() > 0.16 and screen[:, 1].max() < 0.97
    assert max(np.ptp(screen[:, 0]) / 0.94, np.ptp(screen[:, 1]) / 0.79) > 0.98  # and fills the frame


def test_noise_is_not_stretched_over_the_colour_map(figures):
    import numpy as np
    noise = np.linspace(0, 1e-12, 50)
    assert figures.robust_limits(noise, None, True, 0.1)[:2] == (-0.1, 0.1)
    assert figures.robust_limits(0.98 + noise, None, False, 0.05)[:2] == pytest.approx((0.93, 0.98))
    assert figures.robust_limits(np.linspace(0, 1, 50), None, False, 0.05)[:2] == (0.0, 1.0)
