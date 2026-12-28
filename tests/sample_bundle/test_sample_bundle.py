"""Synthetic archive round trips through the public evidence capture and reopen paths."""

import copy
import hashlib
import json
import subprocess
import sys

import pytest

from navifield.project import init_project, read_run, save_run
from navifield.run_evidence_sources import capture
from navifield.sample_bundle import export_bundle, verify_bundle


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def metadata(reference='reference'):
    units = {'speed': 'm/s', 'time': 's', 'power': 'W'}
    if reference is not None:
        units[reference] = 'W'
    return {'dataset_id': 'synthetic', 'source_kind': 'external_publication',
            'source_version': 'revision-1', 'citation': 'Synthetic fixture, Table A',
            'scope': 'Fixed test geometry', 'features': ['speed', 'time'], 'target': 'power',
            'reference': reference, 'group_by': ['speed'], 'units': units}


TABLE = 'time,speed,power,reference\n0,2,003.40e-1,0.35\n1,2,-4.25,5\n'


def archive(root, table=TABLE, meta=None):
    init_project(root)
    meta = metadata() if meta is None else meta
    folder = root / 'content'
    (folder / 'data.csv').write_text(table, encoding='utf-8-sig')
    (folder / 'notes.txt').write_text('Synthetic fixture source definition', encoding='utf-8')
    files = [{'role': role, 'path': 'content/' + name, 'sha256': sha(folder / name)}
             for role, name in [('sample_table', 'data.csv'), ('source_notes', 'notes.txt')]]
    receipt = capture(root, {'producer': {'program': 'fixture generator', 'version': '1',
                                          'origin': 'external'},
                             'conditions': {'sample_spec': meta}, 'input_versions': {'revision': '1'},
                             'files': files})
    table_row = receipt['files'][0]
    spec = dict(meta, csv_path=table_row['path'], csv_sha256=table_row['sha256'])
    return receipt['run_id'], spec, receipt


def test_capture_round_trip_and_exclusive_creation(tmp_path):
    root = tmp_path / 'project'
    rid, spec, receipt = archive(root)
    output = tmp_path / 'new' / 'sample.json'
    saved = export_bundle(root, rid, spec, output)
    assert saved['schema'] == 'navifield.sample-bundle/1'
    assert saved['archive']['files'] == receipt['files']
    assert saved['archive']['receipt']['sha256'] == receipt['receipt']['sha256']
    assert saved['archive']['solver_started'] is False
    assert saved['rows'][0] == {'line': 2, 'values': {'speed': '2', 'time': '0',
                                                    'power': '003.40e-1', 'reference': '0.35'}}
    original = output.read_bytes()
    # Evidence capture preserves the supplied bytes independently of the editable incoming file.
    (root / 'content/data.csv').write_text('new incoming data', encoding='utf-8')
    assert saved == verify_bundle(root, output, sha(output))
    with pytest.raises(ValueError):
        export_bundle(root, rid, spec, output)
    assert output.read_bytes() == original


def test_optional_reference_generic_thermal_simulation_and_cli(tmp_path):
    root = tmp_path / 'project'
    meta = {**metadata(None), 'source_kind': 'external_simulation', 'target': 'wall_temp',
            'features': ['load'], 'group_by': ['load'], 'units': {'load': 'N', 'wall_temp': 'K'}}
    rid, spec, _ = archive(root, 'load,wall_temp\n120,317.2\n80,302.1\n', meta)
    spec_path, output = tmp_path / 'spec.json', tmp_path / 'samples.json'
    spec_path.write_text(json.dumps(spec), encoding='utf-8')
    cmd = [sys.executable, '-B', '-m', 'navifield.sample_bundle']
    subprocess.run([*cmd, 'export', '--project', root, '--run-id', rid,
                    '--spec', spec_path, '--output', output], check=True)
    result = subprocess.run([*cmd, 'verify', '--project', root, '--bundle', output,
                             '--sha256', sha(output)], check=True, capture_output=True)
    assert json.loads(result.stdout)['rows'] == 2
    saved = verify_bundle(root, output, sha(output))
    assert saved['spec']['reference'] is None
    assert saved['rows'][0]['values'] == {'load': '120', 'wall_temp': '317.2'}


@pytest.mark.parametrize('table', [
    'speed,time,power,power\n1,2,3,4\n',
    'speed,time,power\n1,2,3\n',
    'speed,time,power,reference,leak\n1,2,3,4,5\n',
    TABLE + '2,1,NaN,3\n', TABLE + '2,1,1e9999,3\n', TABLE + '2,1,1e-1000,3\n',
    TABLE + '2,1,,3\n', TABLE + '2,1,3\n', TABLE + '2,1,3,4,5\n', TABLE + '\n',
    TABLE + '0.0,2e0,4,3\n', TABLE + '2,2.0,4,3\n',
    TABLE.splitlines()[0] + '\n', TABLE + '2,1,"4,3\n',
])
def test_invalid_rows_and_columns_fail_before_writing(tmp_path, table):
    rid, spec, _ = archive(tmp_path, table)
    out = tmp_path / 'samples.json'
    with pytest.raises(ValueError):
        export_bundle(tmp_path, rid, spec, out)
    assert not out.exists()


@pytest.mark.parametrize(('field', 'change'), [
    ('source_kind', 'local_execution'), ('source_kind', 'external_simulation'),
    ('target', 'reference'), ('scope', 'changed'), ('citation', 'changed'),
    ('features', ['speed', 'Speed']), ('reference', 'ＰＯＷＥＲ'),
    ('units', {'speed': 'mm/s', 'time': 's', 'power': 'W', 'reference': 'W'}),
    ('group_by', ['power']), ('csv_sha256', '0' * 64), ('csv_path', 'content/data.csv'),
])
def test_spec_conflicts_and_ambiguous_roles(tmp_path, field, change):
    rid, spec, _ = archive(tmp_path)
    with pytest.raises(ValueError):
        export_bundle(tmp_path, rid, {**spec, field: change}, tmp_path / 'samples.json')


@pytest.mark.parametrize('which', [0, 1])
def test_archived_replacement_including_non_csv_fails_reopen(tmp_path, which):
    rid, spec, receipt = archive(tmp_path)
    out = tmp_path / 'samples.json'
    export_bundle(tmp_path, rid, spec, out)
    (tmp_path / receipt['files'][which]['path']).write_bytes(b'replaced')
    with pytest.raises(ValueError):
        verify_bundle(tmp_path, out, sha(out))


def test_mixed_runs_projects_and_rehashed_false_rows(tmp_path):
    root, other = tmp_path / 'a', tmp_path / 'b'
    rid, spec, _ = archive(root)
    other_rid, _, _ = archive(root)
    archive(other)
    out = tmp_path / 'samples.json'
    with pytest.raises(ValueError):
        export_bundle(root, other_rid, spec, out)
    saved = export_bundle(root, rid, spec, out)
    with pytest.raises(ValueError):
        verify_bundle(other, out, sha(out))
    with pytest.raises(ValueError):
        verify_bundle(root, out, '0' * 64)
    for field, value in [('rows', []), ('archive', {}), ('open_version', 'other')]:
        bad = copy.deepcopy(saved)
        bad[field] = value
        modified = tmp_path / (field + '.json')
        modified.write_text(json.dumps(bad), encoding='utf-8')
        with pytest.raises(ValueError):
            verify_bundle(root, modified, sha(modified))


def test_recaptured_source_from_another_run_is_rejected(tmp_path):
    _, spec, receipt = archive(tmp_path)
    paths = [{key: item[key] for key in ('role', 'path', 'sha256')} for item in receipt['files']]
    second = capture(tmp_path, {**receipt, 'files': paths})
    spec['csv_path'] = second['files'][0]['path']
    with pytest.raises(ValueError, match='original from another run'):
        export_bundle(tmp_path, second['run_id'], spec, tmp_path / 'samples.json')


def test_changed_receipt_bytes_are_detected_if_run_pin_was_updated(tmp_path):
    rid, spec, receipt = archive(tmp_path)
    out = tmp_path / 'samples.json'
    export_bundle(tmp_path, rid, spec, out)
    capture_path = tmp_path / receipt['receipt']['path']
    capture_path.write_bytes(capture_path.read_bytes() + b'\n')
    manifest = read_run(tmp_path, rid)
    manifest['supplied_native']['sha256'] = sha(capture_path)
    save_run(tmp_path, manifest)
    with pytest.raises(ValueError, match='reconstructed project archive'):
        verify_bundle(tmp_path, out, sha(out))


def test_missing_declaration_and_wrong_csv_role_do_not_export(tmp_path):
    _, spec, original = archive(tmp_path)
    files = [{'path': item['original_path'], 'role': item['role'], 'sha256': item['sha256']}
             for item in original['files']]
    for conditions, role in [({}, 'sample_table'), (original['conditions'], 'output_log')]:
        files[0]['role'] = role
        run = capture(tmp_path, {**original, 'conditions': conditions, 'files': files})
        with pytest.raises(ValueError):
            export_bundle(tmp_path, run['run_id'], {**spec, 'csv_path': run['files'][0]['path']},
                          tmp_path / 'samples.json')
