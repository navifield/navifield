import copy
import csv
import json

import pytest

from navifield.local_cli import main
from navifield.run_evidence import reopen
from navifield.evidence_comparison import compare
from navifield.evidence_tables import evaluate


def inputs(root):
    root.mkdir(exist_ok=True)
    data = [b'id,x,val\n007,1,4\n08,2,0\nL,5,-7\n', b'id,x,val\n08,2,0\n007,1,2\nR,9,8\n']
    request = {}
    for side, raw in zip(('simulation', 'reference'), data):
        path = side + '.csv'
        (root / path).write_bytes(raw)
        request[side] = dict(path=path, source=side + ' instrument', columns={'id': 'id', 'value': 'val'},
                             quantity='displacement', unit='mm', location='tip', statistic='final',
                             conditions={'load_N': 9}, point_fields={'x_mm': 'x'})
    return request, data


def test_partial_reorder_lines_zero_and_portability(tmp_path, capsys):
    root = tmp_path / 'original'
    request, _ = inputs(root)
    (root / 'lab.txt').write_text('lab notebook')
    request['reference']['originals'] = ['lab.txt']
    request.update(abs_tolerance=50, acceptance_basis='example')
    (root / 'q.json').write_text(json.dumps(request))
    assert main(['evidence', 'compare', '--project', str(root), '--request', str(root / 'q.json')]) == 0
    event = json.loads(capsys.readouterr().out)
    assert (event['status'], event['matched_count'], event['mae']) == ('partial', 2, 1)
    assert (event['simulation_only'], event['reference_only']) == (['L'], ['R'])
    assert (event['rows'][0]['reference_line'], event['rows'][1]['relative_error_pct']) == (3, None)
    moved = root.rename(tmp_path / 'moved')
    for action in ('show', 'report'):
        assert main(['evidence', action, '--project', str(moved), '--rid', event['run_id']]) == 0
    report = moved / event['report']
    text = report.read_text(encoding='utf-8')
    assert text.count('<svg') == 2 and '007' in text and 'lab.txt' in text
    with (report.parent / event['id'] / 'points.csv').open(encoding='utf8', newline='') as stream:
        assert len(list(csv.DictReader(stream))) == 4
    (moved / 'lab.txt').write_text('replacement')
    assert main(['evidence', 'show', '--project', str(moved), '--rid', event['run_id']]) == 0
    history = reopen(moved, event['run_id'])['comparisons'][0]
    assert history['status'] == 'source_changed' and history['source_changes'][0]['role'] == 'upstream'


@pytest.mark.parametrize('field,new', [('unit', 'Pa'), ('quantity', 'Cp'), ('location', 'root'),
                                      ('conditions', {'load_N': 3}), ('statistic', 'instant')])
def test_definition_conflicts(tmp_path, field, new):
    request, data = inputs(tmp_path)
    request['reference'][field] = new
    with pytest.raises(ValueError, match=field):
        evaluate(request, data)


@pytest.mark.parametrize('bad,match', [
    (b'id,x,val\n08,2,0\n08,2,1\n', 'duplicate ID'),
    (b'id,x,val\n08,1,0\n', 'point .08.'),
    (b'id,id,val\n08,2,0\n', 'header'),
    (b'id,x,val\n08,2,NaN\n', 'finite'),
    (b'id,x,val\n,2,0\n', 'missing point ID'),
    (b'id,x,val\n08,2\n', 'expected 3 columns'),
    (b'id,x,pressure\n08,2,0\n', 'missing columns')])
def test_invalid_tables(tmp_path, bad, match):
    request, data = inputs(tmp_path)
    with pytest.raises(ValueError, match=match):
        evaluate(request, [data[0], bad])


def test_tolerance_requires_coverage_and_basis(tmp_path):
    request, _ = inputs(tmp_path)
    data = [b'id,x,val\n01,4,1\n2,7,3\n', b'id,x,val\n2,7,2\n01,4,2\n']
    assert evaluate(request, data)['status'] == 'descriptive'
    request['abs_tolerance'] = 1
    with pytest.raises(ValueError, match='acceptance_basis'):
        evaluate(request, data)
    request['acceptance_basis'] = 'approved 1 mm per point against independent gauge'
    result = evaluate(request, data)
    assert result['status'] == 'within_tolerance' and result['max_point_ids'] == ['01', '2']
    request['abs_tolerance'] = 0.5
    assert evaluate(request, data)['status'] == 'outside_tolerance'
    assert evaluate(request, [data[0], b'id,x,val\n1,4,1\n'])['status'] == 'no_matches'
    del request['simulation']['statistic']
    with pytest.raises(ValueError, match='statistic'):
        evaluate(request, data)


def test_existing_run_reference_and_tampering(tmp_path):
    request, _ = inputs(tmp_path)
    first = compare(tmp_path, None, request)
    second = compare(tmp_path, None, request)
    req = copy.deepcopy(request)
    for side, owner in [('simulation', first), ('reference', second)]:
        req[side].update(path=owner['sources'][side]['path'], run_id=owner['run_id'])
    linked = compare(tmp_path, first['run_id'], req)
    assert linked['run_id'] == first['run_id']
    assert len(reopen(tmp_path, first['run_id'])['comparisons']) == 2
    req['simulation']['conditions'] = req['reference']['conditions'] = {'load_N': 10}
    with pytest.raises(ValueError, match='conflicts with run'):
        compare(tmp_path, first['run_id'], req)
    (tmp_path / linked['sources']['reference']['path']).write_text('replaced')
    history = reopen(tmp_path, first['run_id'])
    assert history['status'] == 'integrity_error'
    damaged = next(row for row in history['comparisons'] if row['id'] == linked['id'])
    assert damaged['status'] == 'integrity_error' and 'rows' not in damaged
    assert 'hash mismatch' in damaged['integrity']['issues'][0]


def test_appended_external_reference_is_pinned(tmp_path):
    request, _ = inputs(tmp_path)
    first = compare(tmp_path, None, request)
    request['simulation']['path'] = first['sources']['simulation']['path']
    (tmp_path / 'notes.txt').write_text('gauge')
    request['reference']['originals'] = ['notes.txt']
    second = compare(tmp_path, first['run_id'], request)
    pinned = tmp_path / second['sources']['reference']['path']
    assert pinned.is_file()
    (tmp_path / 'reference.csv').unlink()
    assert len(reopen(tmp_path, first['run_id'])['comparisons']) == 2
    pinned.write_bytes(b'bad')
    history = reopen(tmp_path, first['run_id'])
    assert history['status'] == 'integrity_error'
    damaged = next(row for row in history['comparisons'] if row['id'] == second['id'])
    assert damaged['status'] == 'integrity_error' and 'rows' not in damaged
    assert 'CSV changed' in damaged['integrity']['issues'][0]


def test_registered_csv_in_existing_run(tmp_path):
    from navifield import project
    from navifield.run_evidence_sources import inspect_run
    request, data = inputs(tmp_path)
    run = project.allocate_run(tmp_path, 'generic', 'temporal')
    rid = run['run_id']
    path = f'result/{rid}/sensor.csv'
    (tmp_path / path).write_bytes(data[0])
    run.update(status='completed', execution_state={'state': 'completed'},
               artifacts=[{'path': path, 'kind': 'data', 'media_type': 'text/csv', 'run_id': rid},
                          {'path': 'result/r999/foreign.csv', 'run_id': 'r999'}])
    project.save_run(tmp_path, run)
    assert [s['path'] for s in inspect_run(tmp_path, rid)['sources']] == [path]
    request['simulation']['path'] = path
    item = compare(tmp_path, rid, request)
    assert item['run_id'] == rid and item['matched_count'] == 2
    (tmp_path / path).write_bytes(b'changed')
    history = reopen(tmp_path, rid)
    assert history['status'] == 'integrity_error'
    damaged = next(row for row in history['comparisons'] if row['id'] == item['id'])
    assert damaged['status'] == 'integrity_error' and 'rows' not in damaged
    assert 'source run changed' in damaged['integrity']['issues'][0]


def test_identical_value_column_self_reference_including_legacy_history(tmp_path):
    from navifield.run_evidence import _hash
    request, _ = inputs(tmp_path)
    table = b'model_id,meter_id,x,predicted,measured\nA,A,1,10,100\nB,B,2,13,130\n'
    for path in ('joined.csv', 'identical-copy.csv'):
        (tmp_path / path).write_bytes(table)
    for side, column, path in [('simulation', 'model_id', 'joined.csv'),
                               ('reference', 'meter_id', 'identical-copy.csv')]:
        request[side].update(path=path, columns={'id': column, 'value': 'predicted'})
    request.update(abs_tolerance=1, acceptance_basis='1 mm per station')
    with pytest.raises(ValueError, match='same bytes and value'):
        compare(tmp_path, None, request)
    assert not (tmp_path / 'result').exists()
    request['reference']['columns']['value'] = 'measured'
    good = compare(tmp_path, None, request)
    assert good['status'] == 'outside_tolerance' and good['mae'] == 103.5
    record = tmp_path / 'result' / good['run_id'] / 'evidence' / good['id'] / 'comparison.json'
    content = json.loads(record.read_text(encoding='utf8'))
    entry = content['comparison']
    del entry['recorded_status']
    entry['request']['reference']['columns']['value'] = 'predicted'
    content['sha256'] = _hash(entry)
    record.write_text(json.dumps(content), encoding='utf8')
    old_bytes = record.read_bytes()
    legacy = reopen(tmp_path, good['run_id'])['comparisons'][0]
    assert legacy['status'] == 'invalid_reference' and 'mae' not in legacy
    assert record.read_bytes() == old_bytes


def test_reference_revision_is_scoped_and_retriable(tmp_path, capsys):
    import hashlib
    request, data = inputs(tmp_path)
    first = compare(tmp_path, None, request)
    rid = first['run_id']
    folder = tmp_path / 'result' / rid / 'evidence'
    original = (folder / first['id'] / 'comparison.json').read_bytes()
    request['simulation']['path'] = first['sources']['simulation']['path']
    (tmp_path / 'other.csv').write_bytes(data[1])
    request['reference']['path'] = 'other.csv'
    other = compare(tmp_path, rid, request)
    request['reference']['path'] = 'reference.csv'
    new_data = data[1].replace(b'007,1,2', b'007,1,3')
    (tmp_path / 'reference.csv').write_bytes(new_data)
    result = reopen(tmp_path, rid)
    by_id = {x['id']: x for x in result['comparisons']}
    assert by_id[other['id']]['status'] == 'partial'
    old = by_id[first['id']]
    assert old['status'] == 'source_changed' and old['archived_comparison_status'] == 'partial'
    assert old['source_changes'][0]['current_sha256'] == hashlib.sha256(new_data).hexdigest()
    assert main(['evidence', 'report', '--project', str(tmp_path), '--rid', rid]) == 0
    capsys.readouterr()
    report = tmp_path / 'report' / rid / 'execution-evidence.html'
    assert old['source_changes'][0]['current_sha256'] in report.read_text(encoding='utf8')
    path = tmp_path / 'req.json'
    path.write_text(json.dumps(request))
    assert main(['evidence', 'compare', '--project', str(tmp_path), '--rid', rid, '--request', str(path)]) == 0
    third = json.loads(capsys.readouterr().out)
    assert third['run_id'] == rid and third['mae'] == 0.5 and third['solver_started'] is False
    assert (folder / first['id'] / 'comparison.json').read_bytes() == original
    assert len(list(folder.glob('c*'))) == 3
    assert sorted(x.name for x in (tmp_path / 'result').iterdir()) == [rid]

    # Corruption of the first capture's retained reference is separate from a change to a working copy.
    (tmp_path / first['sources']['reference']['path']).write_bytes(b'damaged archive')
    reopened = reopen(tmp_path, rid)
    by_id = {x['id']: x for x in reopened['comparisons']}
    assert reopened['status'] == 'integrity_error'
    assert by_id[first['id']]['status'] == 'integrity_error'
    assert by_id[other['id']]['status'] == by_id[third['id']]['status'] == 'partial'
    assert main(['evidence', 'report', '--project', str(tmp_path), '--rid', rid]) == 1
    assert 'integrity_error' in report.read_text(encoding='utf8')
    assert main(['evidence', 'compare', '--project', str(tmp_path), '--rid', rid, '--request', str(path)]) == 2
    assert len(list(folder.glob('c*'))) == 3


def test_report_failure_rolls_back_just_the_new_record(tmp_path, monkeypatch):
    from navifield import evidence_cli
    request, _ = inputs(tmp_path)
    first = compare(tmp_path, None, request)
    request['simulation']['path'] = first['sources']['simulation']['path']
    rid = first['run_id']
    folder = tmp_path / 'result' / rid / 'evidence'
    def failed_export(*args):
        raise OSError('report destination unavailable')
    monkeypatch.setattr(evidence_cli, '_report', failed_export)
    path = tmp_path / 'request.json'
    path.write_text(json.dumps(request))
    assert main(['evidence', 'compare', '--project', str(tmp_path), '--rid', rid, '--request', str(path)]) == 2
    assert [p.name for p in folder.glob('c*')] == [first['id']]


def test_decimal_boundary_ties_and_unbound_conditions(tmp_path):
    request, _ = inputs(tmp_path)
    data = [b'id,x,val\nP1,1,1.1\nP2,2,0.3\n', b'id,x,val\nP1,1,1.0\nP2,2,0.2\n']
    for side, raw in zip(('simulation', 'reference'), data):
        (tmp_path / request[side]['path']).write_bytes(raw)
    request.update(abs_tolerance=0.1, acceptance_basis='inclusive instrument specification')
    first = compare(tmp_path, None, request)
    assert first['status'] == 'within_tolerance' and first['max_point_ids'] == ['P1', 'P2']
    assert first['condition_binding']['simulation']['status'] == 'declared'
    request['simulation']['path'] = first['sources']['simulation']['path']
    for side in ('simulation', 'reference'):
        request[side]['conditions'] = {'load_kN': 10}
    new = compare(tmp_path, first['run_id'], request)
    assert new['status'] == 'conditions_unverified' and new['numeric_status'] == 'within_tolerance'
    binding = new['condition_binding']['simulation']
    assert binding['status'] == 'unverified' and binding['unbound_fields'] == ['load_kN']
    assert binding['omitted_run_fields'] == ['load_N']
    cold = next(x for x in reopen(tmp_path, first['run_id'])['comparisons'] if x['id'] == new['id'])
    assert cold['condition_binding'] == new['condition_binding'] and cold['status'] == new['status']
