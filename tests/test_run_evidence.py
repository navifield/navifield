import csv
import pytest

from navifield import project
from navifield.cli_plots import export_stage_history, stage_history
from navifield.cli_valve_report import _field
from navifield.live_monitor import _Monitor
from navifield.run_sources import MESH, field_baseline, retain_velocity, stage_log, velocity_archive


def _run(root, state='running'):
    (root / 'case').mkdir(exist_ok=True)
    run = project.allocate_run(root, 'generic', 'case')
    run['execution_state'] = {'state': state}
    project.save_run(root, run)
    return run['run_id']


def test_registered_native_samples_and_csv_are_distinct(tmp_path, monkeypatch):
    rid = _run(tmp_path)
    monkeypatch.setenv('NAVIFIELD_STAGE_FILE', str(tmp_path / 'result' / rid / 'stages.json'))
    mag = tmp_path / 'case' / 'candidate-01' / 'getdp.log'
    fluid = tmp_path / 'case' / 'candidate-02' / 'simpleFoam.log'
    monitor = _Monitor(tmp_path)
    with stage_log(mag, solver='getdp', candidate='candidate-01', opening_mm=0.5, phase='magnetic') as first:
        with stage_log(fluid, solver='openfoam', candidate='candidate-02', opening_mm=1.5, phase='fluid') as second:
            first.path.write_text('Info : Solve[A]\nInfo : 0 KSP Residual norm 3.2\n', encoding='ascii')
            second.path.write_text('Time = 4\nGAMG: Solving for p, Initial residual = 0.001, '
                                   'Final residual = 1e-7, No Iterations 2\n', encoding='ascii')
            samples = monitor.samples(rid)['sources']
            assert [(source['candidate'], source['state']) for source in samples] == [
                ('candidate-01', 'running'), ('candidate-02', 'running')]
            assert samples[0]['samples']['A']['line'] == 2
            assert samples[1]['samples']['p']['axis'] == 4
            with first.path.open('a', encoding='ascii') as stream:
                stream.write('Info : 1 KSP Residual norm 8e-14\n')
            with second.path.open('a', encoding='ascii') as stream:
                stream.write('GAMG: Solving for p, Initial residual = 0.0002, '
                             'Final residual = 1e-8, No Iterations 1\n')
            first.exit_code = second.exit_code = 0
    charts, sources = stage_history(tmp_path, rid)
    assert len(charts) == 2
    csv_path = tmp_path / export_stage_history(tmp_path, rid, sources)
    with csv_path.open(newline='', encoding='utf-8') as stream:
        rows = list(csv.DictReader(stream))
    assert [(row['axis'], row['value'], row['solve_index'], row['line']) for row in rows] == [
        ('0', '3.2', '1', '2'), ('1', '8e-14', '1', '3'),
        ('4.0', '0.001', '1', '2'), ('4.0', '0.0002', '2', '3')]
    mag.unlink()
    assert len(stage_history(tmp_path, rid)[0]) == 2
    first.path.write_text('changed', encoding='ascii')
    assert 'hash' in stage_history(tmp_path, rid)[1][0]['issue']


def _velocity(case, value):
    location = case / '17' / 'U'
    location.parent.mkdir(parents=True, exist_ok=True)
    location.write_text(
        'FoamFile { format ascii; class volVectorField; object U; }\n'
        'dimensions [0 1 -1 0 0 0 0];\n'
        f'internalField uniform ({value} 0 0);\nboundaryField {{}}\n', encoding='ascii')
    return location


def test_retained_velocity_isolated_from_second_run_and_checks_hash(tmp_path):
    rid = _run(tmp_path, 'completed')
    case = tmp_path / 'case'
    for name in ['system/controlDict', *(f'constant/polyMesh/{name}' for name in MESH)]:
        file = case / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(name, encoding='ascii')
    baseline = field_baseline(case)
    active = _velocity(case, 1)
    first = retain_velocity(case, baseline, context=(tmp_path, rid))
    rid2 = _run(tmp_path, 'completed')
    baseline = field_baseline(case)
    assert retain_velocity(case, baseline, context=(tmp_path, rid2)) is None
    _velocity(case, 2)
    second = retain_velocity(case, baseline, context=(tmp_path, rid2))
    assert first['u_sha256'] != second['u_sha256']
    assert velocity_archive(tmp_path, rid, '17')['u_sha256'] == first['u_sha256']
    with pytest.raises(ValueError, match='time'):
        velocity_archive(tmp_path, rid, '18')
    archived = tmp_path / first['path'] / '17' / 'U'
    archived.write_bytes(active.read_bytes())
    with pytest.raises(ValueError, match='does not match its hash'):
        velocity_archive(tmp_path, rid, '17')


def test_wrong_valve_opening_cannot_render_other_candidate(tmp_path):
    with pytest.raises(ValueError, match='selected candidate'):
        _field(tmp_path, 'r001', {'candidate': 'candidate-03', 'field_id': 'candidate-02'})
