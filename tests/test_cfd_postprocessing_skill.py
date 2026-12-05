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
