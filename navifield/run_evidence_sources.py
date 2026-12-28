"""Resolve run-owned artifacts and preserve supplied native files for later readback."""

from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile

from . import project, run_sources
from .execution_common import _case_writer
from .extension_execution import read_result


def required_text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{label} must be nonempty text')
    return value


def required_object(value, label):
    if not isinstance(value, dict):
        raise ValueError(f'{label} must be an object')
    return value


def checked_path(root, relative):
    required_text(relative, 'artifact path')
    if PurePosixPath(relative).as_posix() != relative:
        raise ValueError(f'Artifact path is not canonical: {relative}')
    path = project.resolve_path(root, relative)
    if path.relative_to(root).as_posix() != relative:
        raise ValueError(f'Artifact path points to a different project location: {relative}')
    return path


def read_object(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f'Duplicate JSON field: {key}')
            result[key] = value
        return result

    def invalid_number(value):
        raise ValueError(f'Invalid JSON number: {value}')

    return required_object(json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=unique,
                                      parse_constant=invalid_number), 'JSON input')


def write_new_json(path, value):
    payload = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + '\n'
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode='w', encoding='utf-8') as stream:
        temporary = Path(stream.name)
        stream.write(payload)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def checked_source(root, relative, role, *, sha256=None, **details):
    path = checked_path(root, relative)
    if not path.is_file():
        raise ValueError(f'Run artifact is missing: {relative}')
    digest = run_sources.digest(path)
    if sha256 is not None and digest != sha256:
        raise ValueError(f'Run artifact hash mismatch: {relative}')
    return {'path': relative, 'sha256': digest, 'role': role, **details}


def capture(root, request):
    """Allocate a capture ID in the existing run store, without starting any job."""
    root = Path(root).resolve()
    producer = required_object(request.get('producer'), 'producer')
    for field in ('program', 'version', 'origin'):
        required_text(producer.get(field), f'producer.{field}')
    conditions = required_object(request.get('conditions'), 'conditions')
    versions = required_object(request.get('input_versions'), 'input_versions')
    files = request.get('files')
    if not isinstance(files, list) or not files:
        raise ValueError('files must list at least one original native artifact')

    originals = []
    for item in files:
        item = required_object(item, 'files item')
        role = required_text(item.get('role'), 'artifact role')
        digest = required_text(item.get('sha256'), 'artifact sha256')
        if not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise ValueError('artifact sha256 must be a lowercase SHA-256')
        details = {key: required_text(item[key], key) for key in ('candidate', 'write_time') if key in item}
        originals.append(checked_source(root, item.get('path'), role, sha256=digest, **details))
    if len({item['path'] for item in originals}) != len(originals):
        raise ValueError('Capture lists the same original path more than once')

    with _case_writer(root, root):
        project.open_project(root)
        temporal = checked_path(root, 'temporal')
        with tempfile.TemporaryDirectory(prefix='native-capture-', dir=temporal) as staging:
            staged = Path(staging) / 'files'
            staged.mkdir()
            names = []
            for index, item in enumerate(originals, 1):
                source = checked_path(root, item['path'])
                basename = re.sub(r'[^a-zA-Z0-9_.-]', '_', source.name)[-60:]
                name = f'{index:03d}-{basename}'
                copied = staged / name
                shutil.copyfile(source, copied)
                if run_sources.digest(copied) != item['sha256']:
                    raise ValueError(f'Original artifact changed during capture: {item["path"]}')
                names.append(name)

            manifest = project.allocate_run(root, 'generic', 'temporal')
            rid = manifest['run_id']
            prefix = f'result/{rid}/captured'
            destination = checked_path(root, prefix)
            receipt = {
                'producer': producer, 'conditions': conditions, 'input_versions': versions,
                'files': [{**item, 'original_path': item['path'], 'path': f'{prefix}/{name}'}
                          for name, item in zip(names, originals)],
            }
            state = {'state': 'failed', 'step': 'capture', 'started_at': None,
                     'finished_at': project._now(), 'exit_code': None, 'job_id': None, 'log_path': None}
            manifest.update(status='failed', stage='capture', execution_state=state)
            try:
                os.replace(staged, destination)
                receipt_relative = f'result/{rid}/capture.json'
                receipt_path = checked_path(root, receipt_relative)
                write_new_json(receipt_path, {'run_id': rid, **receipt})
                manifest['supplied_native'] = {'path': receipt_relative, 'sha256': run_sources.digest(receipt_path)}
                state['state'] = 'completed'
                manifest['status'] = 'completed'
            finally:
                project.save_run(root, manifest)
    return {'status': 'captured', 'run_id': rid, 'source_kind': 'supplied_native', 'solver_started': False,
            'receipt': manifest['supplied_native'], **receipt}


def _captured(root, rid, pin, file_issues=None):
    expected = f'result/{rid}/capture.json'
    if pin['path'] != expected:
        raise ValueError('Supplied native capture points to a different run')
    checked_source(root, expected, 'capture_receipt', sha256=pin['sha256'])
    receipt = read_object(checked_path(root, expected))
    if receipt['run_id'] != rid:
        raise ValueError('Supplied native receipt belongs to a different run')
    files = []
    for item in receipt['files']:
        if not item['path'].startswith(f'result/{rid}/captured/'):
            raise ValueError('Supplied native artifact belongs to a different run')
        details = {key: value for key, value in item.items() if key != 'path'}
        try:
            files.append(checked_source(root, item['path'], **details))
        except (OSError, ValueError) as exc:
            if file_issues is None:
                raise
            file_issues.append(str(exc))
    return receipt, files


def inspect_run(root, rid, *, isolate_captured_files=False):
    """Return verified copies, origin metadata and actionable problems for one run."""
    root = Path(root).resolve()
    identity = read_object(checked_path(root, '.navifield/project.json'))['project_id']
    manifest = project.read_run(root, rid)
    if manifest['run_id'] != rid:
        raise ValueError(f'Run manifest identity does not match {rid}')
    run_prefix = f'result/{rid}/'
    state = manifest.get('execution_state') or {}
    extension = supplied = valve = None
    sources = {}
    input_aliases = []
    issues = []

    def add(record):
        sources.setdefault(record['path'], record)

    supplied_pin = manifest.get('supplied_native')
    if supplied_pin:
        supplied, files = _captured(root, rid, supplied_pin, issues if isolate_captured_files else None)
        for row in files:
            add(row)
    elif manifest.get('extension_result'):
        extension = read_result(root, rid)
        add(checked_source(root, extension['raw_output'], 'extension_native_output',
                           sha256=extension['output_sha256']))
        add(checked_source(root, extension['result'], 'extension_result',
                           sha256=manifest['extension_result']['sha256']))

    if state.get('state') == 'completed' and not supplied_pin:
        for field in run_sources.velocity_inventory(root, rid):
            try:
                field = run_sources.velocity_archive(root, rid, field['time'], field['candidate'])
                if not field:
                    raise ValueError('Run field inventory has no retained source')
                details = {'write_time': field['time'], 'candidate': field['candidate'],
                           'opening_mm': field['opening_mm']}
                for name, sha in field['files'].items():
                    if name == f"{field['time']}/U":
                        role = 'native_field'
                    elif name.startswith('constant/polyMesh/'):
                        role = 'native_mesh'
                    elif name.startswith('postProcessing/'):
                        role = 'native_probe'
                    else:
                        role = 'native_configuration'
                    add(checked_source(root, f"{field['path']}/{name}", role, sha256=sha, **details))
            except (OSError, ValueError, KeyError, TypeError) as error:
                issues.append(str(error))
        valve = run_sources.valve_archive(root, rid)
        if valve:
            issues.extend(valve['issues'])
            if not valve['issues']:
                for name, record in valve['files'].items():
                    retained = checked_source(root, f'{run_prefix}valve/{name}', 'native_valve_observation',
                                              sha256=record['sha256'], original_path=record['origin'])
                    add(retained)
                    if name.startswith('native/input/'):
                        input_aliases.append(retained['path'])

    for log in run_sources.stage_sources(root, rid, terminal=state.get('state') != 'running', verify=True):
        if log.get('issue'):
            issues.append(f"{log['path']}: {log['issue']}")
        elif log.get('sha256'):
            add(checked_source(root, log['path'], 'native_stage_log', sha256=log['sha256'],
                               candidate=log['candidate'], solver=log['solver'], phase=log['phase']))
    native_log = state.get('log_path')
    if native_log and native_log.startswith(run_prefix) and state.get('finished_at'):
        try:
            add(checked_source(root, native_log, 'native_controller_log'))
        except (OSError, ValueError) as error:
            issues.append(str(error))

    # A run can publish a point CSV directly without a specialized field archive.
    # Only accept manifest entries located inside this run's own result directory.
    if state.get('state') == 'completed':
        for item in manifest.get('artifacts', []):
            path = item.get('path', '')
            if (item.get('run_id', rid) != rid or not path.startswith(run_prefix)
                    or not path.lower().endswith('.csv') or path in sources):
                continue
            try:
                add(checked_source(root, path, 'published_csv', sha256=item.get('sha256')))
            except (OSError, ValueError) as error:
                issues.append(str(error))

    snapshot = manifest.get('input_snapshot') or {}
    retained_inputs = []
    for item in snapshot.get('copied', []):
        original = {}
        if isinstance(item, dict):
            relative = item['path']
            original = {'original_path': item['source']}
        else:
            relative = f"{snapshot['path']}/{item}"
        if not relative.startswith(f'model/{rid}/'):
            raise ValueError('Input snapshot belongs to a different run')
        try:
            retained_inputs.append(checked_source(root, relative, 'run_input', **original))
        except (OSError, ValueError) as error:
            issues.append(str(error))

    source_kind = 'supplied_native' if supplied_pin else 'extension' if extension else 'local_execution'
    metadata = manifest.get('record_metadata') or {}
    run = {
        'case_path': manifest.get('case_path'), 'execution': state,
        'request': metadata.get('original_request'), 'conditions': metadata.get('conditions'),
        'input_snapshot': snapshot, 'inputs': retained_inputs,
        'producer': (supplied or {}).get('producer'),
    }
    return {'project_id': identity, 'run_id': rid, 'source_kind': source_kind,
            'sources': list(sources.values()), 'run': run, 'issues': issues, 'input_aliases': input_aliases,
            'supplied_native': supplied, 'extension': extension,
            'valve': valve['document'] if valve and not valve['issues'] else None}
