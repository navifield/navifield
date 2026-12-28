import hashlib
import json

import pytest

from navifield.local_cli import main


def run(capsys, *args, code=0):
    assert main(list(args)) == code
    return json.loads(capsys.readouterr().out)


def args(keys='point,time', *extra):
    return ['compare-table', '--csv', '原始数据.csv', '--project', '审查 A',
            '--group', 'batch', '--left', 'L', '--right', 'R',
            '--keys', keys, '--value', 'y', '--unit', 'Pa', '--quantity', '压降', *extra]


def test_reopen_composite_key_order_lines_and_ties(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    data = ('batch,point,time,y,unit,note\n'
            'L,a|b,c,10.2,Pa,"line\nbreak"\n'
            'L,a,b|c,10.1,Pa,c\n'
            'R,a,b|c,10.3,Pa,c\n'
            'R,a|b,c,10.0,Pa,c\n'
            'X,a,b|c,7,K,c\n').encode('utf-8-sig')
    source = tmp_path / '原始数据.csv'
    source.write_bytes(data)
    result = run(capsys, *args())
    assert result['status'] == 'descriptive'
    assert result['matched_count'] == 2 and result['max_absolute_difference'] == .2
    assert result['max_keys'] == [{'point': 'a|b', 'time': 'c'}, {'point': 'a', 'time': 'b|c'}]
    assert result['rows'][0] == {'keys': result['max_keys'][0], 'difference': .2,
                                  'left': 10.2, 'right': 10, 'left_line': 2, 'right_line': 6}
    assert result['rows'][1]['difference'] == -.2 and result['rows'][1]['left_line'] == 4
    assert not result['solver_started'] and source.read_bytes() == data
    assert result['source_sha256'] == hashlib.sha256(data).hexdigest()
    moved = (tmp_path / '审查 A').rename(tmp_path / 'moved')
    report = (moved / result['report']).read_text(encoding='utf-8')
    assert '原始数据.csv' in report and '仅描述差异' in report and 'original_line' in report
    view = run(capsys, 'evidence', 'show', '--project', str(moved), '--rid', result['run_id'])
    item = view['comparisons'][0]
    assert item['id'] == result['comparison_id']
    assert item['status'] == 'descriptive' and item['integrity']['status'] == 'verified'
    pin, = item['originals'].values()
    assert (moved / pin['path']).read_bytes() == data
    assert pin['sha256'] == result['source_sha256']


@pytest.mark.parametrize('other,expected,n', [('001', 'partial', 1), ('01', 'no_matches', 0)])
def test_nonmatched_subsets_and_filters(tmp_path, monkeypatch, capsys, other, expected, n):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / '原始数据.csv'
    source.write_text(f'batch,point,time,y\nL,001,3,12\nL,2,3,6\nR,{other},3,10\n'
                      'R,003,3,8\nL,001,7,14\nR,001,7,15\n', encoding='utf8')
    result = run(capsys, *args('point', '--where', 'time=3'), code=1)
    assert result['status'] == expected and result['matched_count'] == n
    assert result['max_absolute_difference'] == (2 if n else None)
    assert {'point': '2'} in result['left_only'] and {'point': '003'} in result['right_only']
    assert result['rows'][-1]['left'] is None and result['rows'][-1]['difference'] is None
    assert result['rows'][-1]['right_line'] == 5
    assert result['where'] == {'time': '3'} and (tmp_path / '审查 A' / result['report']).is_file()


@pytest.mark.parametrize('changed,extra,error', [
    ('L,x,4,1,Pa', [], 'Duplicate key'),
    ('X,x,4,1,Pa', [], 'No rows'),
    ('R,x,4,2,K', [], 'unit conflict'),
    ('R,,4,2,Pa', [], 'missing key'),
    ('R,x,4,nan,Pa', [], 'finite number'),
    ('R,x,4,inf,Pa', [], 'finite number'),
    ('R,x,4,2,Pa,0', [], 'expected 5 columns'),
    ('R,x,4,2,Pa', ['--where', 'time'], 'COLUMN=TEXT'),
    ('R,x,4,2,Pa', ['--where', 'time=4', '--where', 'time=5'], 'COLUMN=TEXT'),
    ('R,x,4,2,Pa', ['--left', 'R'], 'distinct nonempty groups'),
    ('R,x,4,2,Pa', ['--keys', 'time,time'], 'distinct group'),
    ('R,x,4,2,Pa', ['--keys', 'p'], 'Missing columns'),
])
def test_reject_bad_sources(tmp_path, monkeypatch, capsys, changed, extra, error):
    monkeypatch.chdir(tmp_path)
    data = 'batch,point,time,y,unit\nL,x,4,1,Pa\n' + changed + '\n'
    (tmp_path / '原始数据.csv').write_text(data, encoding='utf8')
    result = run(capsys, *args(), *extra, code=2)
    assert error in result['message'] and result['status'] == 'invalid'
    assert not (tmp_path / '审查 A').exists()


def test_doctor_advertises_compare_table(capsys):
    assert run(capsys, 'doctor', '--task', 'evidence', '--json')['commands']['compare-table']


def test_percent_and_vector_metadata(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / '原始数据.csv'
    data = 'batch,point,time,y,unit\nL,a,1,9,"[0.0,1.0]"\nR,a,1,7,"[1,2]"\n'
    source.write_text(data, encoding='utf8')
    result = run(capsys, *args(), '--unit', '%', '--quantity', '占比')
    assert result['difference_unit'] == 'pp' and 'numeric arrays' in result['unit_column']
    assert result['rows'][0]['difference'] == 2
    html = (tmp_path / '审查 A' / result['report']).read_text(encoding='utf8')
    assert '占比 [%]' in html and '差值 [pp]' in html and '百分点' in html
    explicit = run(capsys, *args(), '--unit-column', 'unit', code=2)
    assert 'unit conflict' in explicit['message']
    source.write_text(data.replace('"[1,2]"', 'Pa'), encoding='utf8')
    mixed = run(capsys, *args(), code=2)
    assert 'Mixed scalar' in mixed['message']
