"""The beam example must write the stated problem, and its checker must reject wrong results.

CalculiX itself runs in .github/workflows/benchmarks.yml, not here.
"""
from pathlib import Path
import re
import subprocess
import sys

import pytest

BEAM = Path(__file__).resolve().parents[1] / 'examples/cli-v01/beam'
EXACT = 1000 * 1000**3 / (3 * 210000 * 100**4 / 12)  # F L^3 / (3 E I), in mm


def run(script, *args):
    return subprocess.run([sys.executable, str(BEAM / script), *map(str, args)], capture_output=True, text=True)


def write_result(folder, *deflections):
    """Write beam.dat the way CalculiX prints it, one block per increment."""
    nodes = range(40 * 49 + 1, 41 * 49 + 1)
    blocks = [' displacements (vx,vy,vz) for set TIP and time  0.1000000E+01\n\n'
              + ''.join(f'{node:10d} {0:13.6E} {-value:13.6E} {0:13.6E}\n' for node in nodes) for value in deflections]
    folder.mkdir(exist_ok=True)
    (folder / 'beam.dat').write_text('\n' + '\n'.join(blocks), encoding='ascii')
    return folder


def test_input_matches_the_stated_problem(tmp_path):
    assert run('make_case.py', tmp_path / 'case').returncode == 0
    sections = dict(re.findall(r'^\*([^\n]+)\n((?:[^*][^\n]*\n)*)', (tmp_path / 'case/beam.inp').read_text(), re.M))
    nodes = [list(map(float, line.split(','))) for line in sections['NODE'].splitlines()]
    assert len(nodes) == 41 * 7 * 7
    assert [max(column) for column in zip(*nodes)][1:] == [1000, 100, 100]
    assert len(sections['ELEMENT,TYPE=C3D8I,ELSET=ALL'].splitlines()) == 40 * 6 * 6
    assert sections['ELASTIC'].strip() == '210000,0.3'
    loads = [line.split(',') for line in sections['CLOAD'].splitlines()]
    assert {direction for _, direction, _ in loads} == {'2'}
    assert sum(float(force) for *_, force in loads) == pytest.approx(-1000)


def test_checker_accepts_beam_theory(tmp_path):
    result = run('check.py', write_result(tmp_path, EXACT))
    assert result.returncode == 0, result.stderr
    assert 'limit=0.02' in result.stdout


# 3 % is what the same mesh gives with plain bricks, which are too stiff in bending.
@pytest.mark.parametrize('factor', [0.97, 1.1, -1, 0])
def test_checker_rejects_wrong_deflection(tmp_path, factor):
    assert run('check.py', write_result(tmp_path, factor * EXACT)).returncode == 1


def test_checker_reads_the_last_increment(tmp_path):
    assert run('check.py', write_result(tmp_path, EXACT / 2, EXACT)).returncode == 0
    assert run('check.py', write_result(tmp_path, EXACT, EXACT / 2)).returncode == 1


def test_missing_result_is_an_error(tmp_path):
    (tmp_path / 'beam.dat').write_text('no displacements here\n', encoding='ascii')
    assert run('check.py', tmp_path).returncode != 0
