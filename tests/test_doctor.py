import json
import os
from pathlib import Path
import sys

import pytest

from navifield import doctor, doctor_tools, local_cli


def report(capsys, *args, code=0):
    assert local_cli.main(['doctor', *args, '--json']) == code
    return json.loads(capsys.readouterr().out)


def fixture_tool(root, name='research-tool'):
    root.mkdir(parents=True, exist_ok=True)
    suffix = '.cmd' if os.name == 'nt' else ''
    target = root / (name + suffix)
    marker = root / 'executed'
    script = f'@echo called > "{marker}"' if os.name == 'nt' else f'#!/bin/sh\ntouch "{marker}"'
    target.write_text(script, encoding='utf-8')
    target.chmod(0o755)
    return target


@pytest.mark.parametrize('task', ['selection', 'evidence'])
def test_no_solver_requested(task, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('PATH', str(tmp_path))
    monkeypatch.setenv('NAVIFIELD_CCX_BIN', 'unrelated missing directory')
    monkeypatch.setenv('TEST_PRIVATE_VALUE', 'SAMPLE_DO_NOT_PRINT')
    result = report(capsys, '--task', task)
    assert result['tool'] is None and not result['blockers']
    assert result['knowledge_base'] == 'readable'
    assert all(result['commands'].values())
    assert 'SAMPLE_DO_NOT_PRINT' not in json.dumps(result)
    assert not list(tmp_path.iterdir())


def test_solve_requires_program(monkeypatch, capsys):
    result = report(capsys, '--task', 'solve', code=1)
    assert result['blockers'] == ['tool_name_required']


def test_tool_missing_does_not_run(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('PATH', str(tmp_path))
    result = report(capsys, '--task', 'solve', '--tool', 'not-in-catalog', code=1)
    assert result['blockers'] == ['tool_missing']
    assert result['tool']['runtime'] == 'not_tested'


def test_ambiguity_and_explicit_path_with_unicode(tmp_path, monkeypatch, capsys):
    one = fixture_tool(tmp_path / '工具 one')
    two = fixture_tool(tmp_path / 'tools two')
    monkeypatch.setenv('PATH', os.pathsep.join(map(str, [one.parent, two.parent, one.parent])))
    result = report(capsys, '--tool', 'research-tool', code=1)
    assert result['tool']['matches'] == [str(one), str(two)]
    assert result['blockers'] == ['tool_ambiguous']
    explicit = report(capsys, '--tool', 'research-tool', '--executable', str(two))
    assert explicit['tool']['matches'] == [str(two)]
    assert explicit['tool']['runtime'] == 'not_tested'
    assert not list(tmp_path.rglob('executed'))


@pytest.mark.parametrize('bad', ['wrong-name', 'not-there', 'relative'])
def test_invalid_explicit_path_never_falls_back(bad, tmp_path, monkeypatch, capsys):
    good = fixture_tool(tmp_path)
    monkeypatch.setenv('PATH', str(good.parent))
    bad_path = {'wrong-name': fixture_tool(tmp_path, 'different'), 'not-there': tmp_path / 'absent' / good.name,
                'relative': Path(good.name)}[bad]
    result = report(capsys, '--tool', 'research-tool', '--executable', str(bad_path), code=1)
    assert result['tool']['source'] == 'explicit_executable'
    assert result['blockers'] == ['tool_invalid_configuration']


def test_ccx_bin_precedence_and_failure(tmp_path, monkeypatch, capsys):
    configured = fixture_tool(tmp_path / '配置', 'ccx')
    on_path = fixture_tool(tmp_path / 'path', 'ccx')
    monkeypatch.setenv('PATH', str(on_path.parent))
    monkeypatch.setenv('NAVIFIELD_CCX_BIN', str(configured.parent))
    result = report(capsys, '--tool', 'ccx')
    assert result['tool']['matches'] == [str(configured)]
    monkeypatch.setenv('NAVIFIELD_CCX_BIN', str(tmp_path / 'missing'))
    result = report(capsys, '--tool', 'ccx', code=1)
    assert result['blockers'] == ['tool_invalid_configuration']
    assert result['tool']['source'] == 'NAVIFIELD_CCX_BIN'


def test_path_shadow_does_not_replace_current_interpreter(tmp_path, monkeypatch, capsys):
    old = fixture_tool(tmp_path, 'navifield')
    monkeypatch.setenv('PATH', str(tmp_path))
    result = report(capsys)
    assert result['path_cli'] == {'first': str(old), 'status': 'other'}
    assert result['interpreter'] == sys.executable
    assert result['next_step'] and not (tmp_path / 'executed').exists()


def test_capability_check_is_task_specific(monkeypatch, capsys):
    monkeypatch.setattr(doctor, '_knowledge_base', lambda: 'unreadable')
    assert report(capsys, code=1)['blockers'] == ['knowledge_base_unavailable']
    assert not report(capsys, '--task', 'evidence')['blockers']


def test_missing_dependency_is_diagnosed(monkeypatch, capsys):
    original = doctor.metadata.version
    def no_psutil(name):
        if name == 'psutil':
            raise doctor.metadata.PackageNotFoundError(name)
        return original(name)
    monkeypatch.setattr(doctor.metadata, 'version', no_psutil)
    result = report(capsys, code=1)
    assert result['python_dependencies']['psutil']['status'] == 'missing'
    assert result['blockers'] == ['python_dependency']


def test_private_source_information_omitted():
    class Distribution:
        def read_text(self, name):
            return json.dumps({'url': 'file:///sensitive/directory/pkg.whl',
                               'archive_info': {'hashes': {'sha256': 'a' * 64}}})
    assert doctor._source(Distribution()) == {'kind': 'archive', 'archive_sha256': 'a' * 64}
    assert doctor._source(None)['kind'] == 'unknown'


def test_network_and_relative_paths_skipped_before_inspection(monkeypatch):
    def forbidden(path):
        pytest.fail('remote or relative path inspected')
    monkeypatch.setattr(doctor_tools, 'assert_safe_components', forbidden)
    assert not doctor_tools.local_path('//server/share/tool')
    assert not doctor_tools.local_path('relative/tool')


def test_dotted_program_name_keeps_version_suffix(tmp_path, monkeypatch, capsys):
    filename = 'simulator.v2.exe' if os.name == 'nt' else 'simulator.v2'
    path = tmp_path / filename
    path.write_bytes(b'fixture, never executed')
    path.chmod(0o755)
    monkeypatch.setenv('PATH', str(tmp_path))
    for options in [[], ['--executable', str(path)]]:
        result = report(capsys, '--task', 'solve', '--tool', 'simulator.v2', *options)
        assert result['tool']['matches'] == [str(path)]
        assert result['tool']['runtime'] == 'not_tested'
