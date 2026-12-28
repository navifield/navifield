import hashlib
import json
from pathlib import Path
from shutil import copytree

from navifield.local_cli import main
from navifield.run_evidence import _hash


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cli(capsys, root, command, *args, code=0):
    assert main(['evidence', command, '--project', str(root), *map(str, args)]) == code
    return json.loads(capsys.readouterr().out)


def save(path, value):
    path.write_text(json.dumps(value), encoding='utf-8')
    return path


def capture(capsys, root, name='field.dat', write_time='5'):
    raw = root / name
    raw.write_text(f'native result bytes for {name}', encoding='utf-8')
    descriptor = save(root / 'capture.json', {
        'producer': {'program': 'fixture-solver', 'version': '1.0', 'origin': 'independent archive #42'},
        'conditions': {'load_N': 12}, 'input_versions': {'mesh': 'fine'},
        'files': [{'path': name, 'sha256': sha(raw), 'role': 'native_field', 'write_time': write_time}],
    })
    cli_result = cli(capsys, root, 'capture', '--manifest', descriptor)
    assert cli_result['solver_started'] is False
    assert cli_result['source_kind'] == 'supplied_native'
    return raw, cli_result['files'][0]


def study(source):
    return {
        'plan': {'id': 'experiment', 'summary': 'Read the archived native result',
                 'authorization': {'mode': 'existing_data', 'reference': 'supplied material'},
                 'conditions': {'load_N': 12}, 'input_versions': {'mesh': 'fine'}},
        'target': {'id': 'observation', 'quantity_id': 'test_result', 'definition': 'Measure the local scalar',
                   'unit': 'm', 'region': 'observation point', 'write_time': '5'},
        'sources': [{'path': source['path'], 'sha256': source['sha256']}],
        'readback': {'method': 'Read the specified scalar', 'location': 'row 3', 'value': 1.125},
    }


def test_capture_retry_and_reopen_from_copy(tmp_path, capsys):
    root = tmp_path / 'project'
    root.mkdir()
    raw, source = capture(capsys, root)
    data = study(source)
    args = ('--rid', 'r001', '--request', save(root / 'request.json', data))
    first = cli(capsys, root, 'record', *args, code=1)
    assert first['status'] == 'missing_reference'
    data.update(retry_of=first['id'], reference={'value': 1, 'unit': 'm', 'abs_tolerance': 0.125,
                                               'source': 'independent measurement', 'method': 'direct comparison'})
    save(root / 'request.json', data)
    second = cli(capsys, root, 'record', *args)
    assert second['status'] == 'complete' and second['comparison']['passed']
    assert second['retry_of_sha256'] == first['attempt_sha256']

    raw.write_text('the active source changed', encoding='utf-8')
    copied = tmp_path / 'cold-project'
    copytree(root, copied)
    view = cli(capsys, copied, 'show', '--rid', 'r001')
    assert [item['status'] for item in view['attempts']] == ['missing_reference', 'complete']
    assert all(item['integrity']['status'] == 'verified' for item in view['attempts'])
    assert sha(copied / source['path']) == source['sha256']
    report = cli(capsys, copied, 'report', '--rid', 'r001')
    assert 'independent measurement' in (copied / report['report']).read_text(encoding='utf-8')
    assert list((copied / '.navifield/runs').iterdir()) == [copied / '.navifield/runs/r001']


def test_wrong_run_write_and_modified_archive_are_rejected(tmp_path, capsys):
    _, first = capture(capsys, tmp_path)
    _, second = capture(capsys, tmp_path, 'other.dat', write_time='6')
    data = study(second)
    request = tmp_path / 'study.json'
    result = cli(capsys, tmp_path, 'record', '--rid', 'r001', '--request', save(request, data), code=2)
    assert result['status'] == 'invalid' and 'not verified for this run' in result['message']
    result = cli(capsys, tmp_path, 'record', '--rid', 'r002', '--request', request, code=2)
    assert 'write_time mismatch' in result['message'] and 'retained 6' in result['message']
    (tmp_path / first['path']).write_bytes(b'changed retained bytes')
    result = cli(capsys, tmp_path, 'show', '--rid', 'r001', code=2)
    assert first['path'] in result['message'] and 'hash mismatch' in result['message']


def test_claims_conflict_pending_legacy_and_other_target(tmp_path, capsys):
    _, source = capture(capsys, tmp_path)
    data = study(source)
    data['reference'] = {'value': 1.125, 'unit': 'm', 'abs_tolerance': 0, 'source': 'independent',
                         'method': 'direct'}
    request = tmp_path / 'request.json'
    args = ('--rid', 'r001', '--request', request)
    data['target']['id'] = 'unaffected'
    save(request, data)
    unaffected = cli(capsys, tmp_path, 'record', *args)
    assert unaffected['binding']['status'] == 'verified'
    data['target']['id'] = 'claimed-against-archive'
    data['plan']['conditions'].update(load_N=13, handling='customer statement without retained support')
    save(request, data)
    conflict = cli(capsys, tmp_path, 'record', *args, code=1)
    assert conflict['status'] == 'claim_conflict'
    check, = (row for row in conflict['binding']['checks'] if row['status'] == 'conflict')
    assert check['field'] == 'plan.conditions.load_N'
    assert check['claimed'] == 13 and check['evidence'][0]['retained'] == 12

    # Recreate the former schema with a valid old receipt hash and no binding fields.
    legacy = {key: value for key, value in unaffected.items()
              if key not in ('bindings', 'binding_snapshot', 'binding', 'attempt_sha256')}
    legacy.update(id='a' + '1' * 32, plan=data['plan'], target=data['target'])
    old_file = save(tmp_path / f'result/r001/evidence/{legacy["id"]}.json',
                    {'attempt': legacy, 'sha256': _hash(legacy)})
    old_hash = sha(old_file)
    reopened = cli(capsys, tmp_path, 'show', '--rid', 'r001', code=1)
    assert reopened['status'] == 'integrity_error'
    current = {item['target']['id']: item for item in reopened['objectives']}
    assert current['unaffected']['integrity']['status'] == 'verified'
    affected = current['claimed-against-archive']
    assert affected['status'] == 'claim_conflict' and affected['recorded_status'] == 'complete'
    assert affected['integrity']['status'] == 'mismatch'
    assert any(row['status'] == 'unverified' for row in affected['binding']['checks'])
    report = cli(capsys, tmp_path, 'report', '--rid', 'r001', code=1)
    html = (tmp_path / report['report']).read_text(encoding='utf-8')
    assert all(value in html for value in ('plan.conditions.load_N', 'declared 13', 'retained 12', 'claim_conflict'))
    assert sha(old_file) == old_hash


def test_explicit_json_pointer_and_file_digest_are_bound_to_the_run(tmp_path, capsys):
    raw = save(tmp_path / 'settings.json', {'outer': {'gain/db': [3, 6]}, 'options': {'quiet': True}})
    path = save(tmp_path / 'capture.json', {
        'producer': {'program': 'fixture-solver', 'version': '1.0', 'origin': 'fixture'},
        'conditions': {}, 'input_versions': {},
        'files': [{'path': raw.name, 'sha256': sha(raw), 'role': 'native_configuration'}],
    })
    capture_receipt = cli(capsys, tmp_path, 'capture', '--manifest', path)
    source, = capture_receipt['files']
    data = study(source)
    data['target'].pop('write_time')
    data['plan']['conditions'] = {'gain': 6, 'quiet': True, 'unknown': 'customer label'}
    data['plan']['input_versions'] = {'settings': sha(raw)}
    data['reference'] = {'value': 1.125, 'unit': 'm', 'abs_tolerance': 0, 'source': 'independent',
                         'method': 'direct'}
    data['bindings'] = {
        'conditions': {'gain': {'path': source['path'], 'pointer': '/outer/gain~1db/1'},
                       'quiet': {'path': source['path'], 'pointer': '/options/quiet'}},
        'input_versions': {'settings': {'path': source['path']}},
    }
    args = ('--rid', 'r001', '--request', tmp_path / 'request.json')
    save(args[-1], data)
    attempt = cli(capsys, tmp_path, 'record', *args)
    checks = {row['field']: row['status'] for row in attempt['binding']['checks']}
    assert checks == {'plan.conditions.gain': 'verified', 'plan.conditions.quiet': 'verified',
                      'plan.conditions.unknown': 'unverified', 'plan.input_versions.settings': 'verified'}
    data['plan']['conditions']['quiet'] = 1
    save(args[-1], data)
    blocked = cli(capsys, tmp_path, 'record', *args, code=1)
    assert blocked['status'] == 'claim_conflict'
    assert 'plan.conditions.quiet' in blocked['message']


def test_input_digest_role_is_shared_by_inventory_and_path_selectors(tmp_path, capsys):
    material = tmp_path / 'material.txt'
    material.write_bytes(b'fixture revision')
    log = tmp_path / 'output.log'
    log.write_bytes(material.read_bytes())
    digest = sha(material)
    manifest = save(tmp_path / 'upstream.json', {'upstream': {'inputs': {'material': {'sha256': digest}}}})
    capture_request = save(tmp_path / 'capture.json', {
        'producer': {'program': 'fixture-solver', 'version': '1.0', 'origin': 'fixture'},
        'conditions': {}, 'input_versions': {},
        'files': [{'path': p.name, 'sha256': sha(p), 'role': role}
                  for p, role in ((material, 'input'), (log, 'native_log'), (manifest, 'provenance'))],
    })
    receipt = cli(capsys, tmp_path, 'capture', '--manifest', capture_request)
    material_source, log_source, upstream_source = receipt['files']
    data = study(log_source)
    data['target'].pop('write_time')
    data['plan']['conditions'] = {}
    options = {
        'material_path': ({'path': material_source['path']}, 'verified'),
        'material_row': ({'artifact': material_source['path'], 'pointer': '/sha256'}, 'verified'),
        'log_path': ({'path': log_source['path']}, 'unverified'),
        'log_row': ({'artifact': log_source['path'], 'pointer': '/sha256'}, 'unverified'),
        'material_metadata': ({'metadata': '/supplied_native/files/0/sha256'}, 'verified'),
        'log_metadata': ({'metadata': '/supplied_native/files/1/sha256'}, 'unverified'),
        'upstream': ({'path': upstream_source['path'], 'pointer': '/upstream/inputs/material/sha256'}, 'verified'),
    }
    data['plan']['input_versions'] = {key: digest for key in options}
    data['bindings'] = {'input_versions': {key: selector for key, (selector, _) in options.items()}}
    data['reference'] = {'value': 1.125, 'unit': 'm', 'abs_tolerance': 0, 'source': 'independent',
                         'method': 'direct'}
    req = save(tmp_path / 'request.json', data)
    attempt = cli(capsys, tmp_path, 'record', '--rid', 'r001', '--request', req)
    expected = {f'plan.input_versions.{key}': status for key, (_, status) in options.items()}
    assert {row['field']: row['status'] for row in attempt['binding']['checks']} == expected

    # A 2602 attempt reported a verified inventory lookup for the same log.
    saved = tmp_path / f'result/r001/evidence/{attempt["id"]}.json'
    original = json.loads(saved.read_bytes())['attempt']
    row = next(row for row in original['binding_snapshot']['checks'] if row['field'].endswith('.log_row'))
    row.update(status='verified', reason='Claim matches retained evidence',
               evidence=[{'retained': digest, 'source': row.pop('requested_source')}])
    row.pop('reason_code')
    save(saved, {'attempt': original, 'sha256': _hash(original)})
    old_hash = sha(saved)
    reopened = cli(capsys, tmp_path, 'show', '--rid', 'r001')
    reopened_attempt, = reopened['objectives']
    checks = {row['field']: row for row in reopened_attempt['binding']['checks']}
    assert {key: row['status'] for key, row in checks.items()} == expected
    assert checks['plan.input_versions.log_row']['recorded_status'] == 'verified'
    assert reopened_attempt['status'] == 'complete' and reopened_attempt['comparison']['passed']
    html = cli(capsys, tmp_path, 'report', '--rid', 'r001')
    text = (tmp_path / html['report']).read_text(encoding='utf-8')
    assert 'Retained artifact is not recorded as an input to this run' in text
    assert 'Previously recorded as verified' in text and sha(saved) == old_hash
