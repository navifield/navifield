"""The checker of the pressurised-cylinder case must accept good results and reject bad ones.

DOLFINx itself runs in .github/workflows/benchmarks.yml, not here.
"""
import importlib.util
import math
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[1] / 'examples/cli-v01/pressurised-cylinder/check.py'
spec = importlib.util.spec_from_file_location('cylinder_check', PATH)
cylinder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cylinder)


def results(pressure=1.0, improvement=(16, 4)):
    """Exact fields plus an error that shrinks by `improvement` on each finer mesh."""
    levels = []
    for step in range(3):
        u_factor = pressure * (1 + 4e-5 / improvement[0] ** step)
        s_factor = pressure * (1 + 1e-2 / improvement[1] ** step)
        displacement, von_mises = [], []
        for r in (0.05, 0.06, 0.08, 0.1):
            for angle in (0.0, 0.7, math.pi / 2):
                x, y = r * math.cos(angle), r * math.sin(angle)
                u = u_factor * cylinder.exact_radial_displacement(r)
                displacement.append([x, y, u * x / r, u * y / r])
                von_mises.append([x, y, s_factor * cylinder.exact_von_mises(r)])
        levels.append({'radial_cells': 4 * 2**step, 'displacement': displacement,
                       'von_mises': von_mises, 'cut_force': 5e6 * pressure})
    return {'levels': levels}


def failed(data):
    return [name for name, _, _, passed in cylinder.check(data) if not passed]


def test_exact_solution_matches_hand_calculation():
    # 100 MPa on a 50/100 mm cylinder: -100, 166.67 and 20 MPa at the inner wall.
    expected = math.sqrt((266.6667**2 + 146.6667**2 + 120**2) / 2) * 1e6
    assert cylinder.exact_von_mises(0.05) == pytest.approx(expected, rel=1e-6)
    assert cylinder.exact_radial_displacement(0.05) == pytest.approx(47.6667e-6, rel=1e-6)


def test_good_results_pass():
    assert failed(results()) == []


def test_wrong_load_fails():
    assert {'displacement error', 'von Mises error', 'force balance error'} <= set(failed(results(pressure=1.01)))


def test_results_that_do_not_improve_with_the_mesh_fail():
    assert {'displacement order', 'von Mises order'} <= set(failed(results(improvement=(1, 1))))


def test_missing_numbers_fail():
    data = results()
    data['levels'][-1]['displacement'][0][2] = float('nan')
    assert 'displacement error' in failed(data)
