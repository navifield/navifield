"""Associate native stage logs and retained solver outputs with one local run."""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile
import time

from . import project
from .foam_readers import complete_internal_field, field_header

TIME = re.compile(r'^(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$')
MESH = ('points', 'faces', 'owner', 'neighbour', 'boundary')
_LABEL = re.compile(r'[A-Za-z0-9_-]{1,48}')


def digest(path):
    hasher = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            hasher.update(block)
    return hasher.hexdigest()


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, encoding='utf-8',
                                     suffix='.tmp', delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(data, stream, ensure_ascii=False, allow_nan=False, indent=2)
    try:
        for attempt in range(10):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(.004)
    finally:
        temporary.unlink(missing_ok=True)


def _context():
    value = os.environ.get('NAVIFIELD_STAGE_FILE')
    if not value:
        return None
    path = Path(value).resolve()
    if path.name != 'stages.json' or path.parent.parent.name != 'result':
        raise ValueError('Invalid native run stage location.')
    root, rid = path.parents[2], path.parent.name
    project.read_run(root, rid)
    return root, rid


def _run_folder(root, rid, name):
    project.read_run(root, rid)
    return project.resolve_path(root, f'result/{rid}/{name}')


def _under(base, relative):
    parts = PurePosixPath(relative)
    if parts.is_absolute() or '..' in parts.parts or '\\' in relative or ':' in relative:
        raise ValueError('Invalid retained source path.')
    path = (base / Path(*parts.parts)).resolve()
    if not path.is_relative_to(base):
        raise ValueError('Retained source path escapes its directory.')
    return path


def _copy(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    sha = digest(target)
    if digest(source) != sha:
        raise ValueError(f'Native source changed during retention: {source.name}')
    return sha


@dataclass
class StageCapture:
    path: Path
    exit_code: int | None = None


@contextmanager
def stage_log(log, *, solver, candidate, opening_mm, phase, norm=None):
    """Give the subprocess a write target that belongs to this run, before spawn."""
    log = Path(log).resolve()
    ctx = _context()
    if ctx is None:
        yield StageCapture(log)
        return
    root, rid = ctx
    if solver not in ('openfoam', 'getdp') or not log.is_relative_to(root):
        raise ValueError('Invalid native stage source.')
    source_id = hashlib.sha256(log.relative_to(root).as_posix().encode()).hexdigest()[:20]
    folder = _run_folder(root, rid, 'solver-logs')
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'{source_id}.log'
    meta = folder / f'{source_id}.json'
    if meta.exists():
        raise ValueError('Native stage log was already registered for this run.')
    data = {'id': source_id, 'run_id': rid, 'solver': solver, 'candidate': candidate,
            'opening_mm': opening_mm, 'phase': phase, 'started_at': project._now(),
            'ended_at': None, 'exit_code': None, 'sha256': None, 'state': 'running',
            'norm': norm, 'path': path.relative_to(root).as_posix()}
    _write(meta, data)
    capture = StageCapture(path)
    try:
        yield capture
    finally:
        data.update(ended_at=project._now(), exit_code=capture.exit_code,
                    state='completed' if capture.exit_code == 0 else 'failed')
        if path.is_file():
            data['sha256'] = digest(path)
        _write(meta, data)
        if path.is_file():
            log.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, log)


def stage_sources(root, rid, *, terminal=False, verify=False):
    folder = _run_folder(root, rid, 'solver-logs')
    found = []
    for path in sorted(folder.glob('*.json')):
        data = json.loads(path.read_text(encoding='utf-8'))
        log = folder / (path.stem + '.log')
        expected = log.relative_to(root).as_posix()
        if data.get('run_id') != rid or data.get('id') != path.stem or data.get('path') != expected:
            raise ValueError('Stage log registration does not match this run.')
        if terminal and data['state'] == 'running':
            data['state'] = 'unfinished'
        if not log.is_file():
            data['issue'] = 'Native log has not appeared' if data['state'] == 'running' else 'Native log is missing'
        elif verify and data.get('sha256') and digest(log) != data['sha256']:
            data['issue'] = 'Native log hash does not match the recorded output'
        found.append(data)
    return sorted(found, key=lambda data: (data['candidate'], data['started_at'], data['id']))


def _latest_velocity(case):
    directories = [p for p in Path(case).iterdir()
                   if TIME.fullmatch(p.name) and math.isfinite(float(p.name)) and (p / 'U').is_file()]
    return max(directories, key=lambda p: (float(p.name), p.name), default=None)


def _probes(case):
    return sorted(path for path in (Path(case) / 'postProcessing').glob('*/*/U') if path.is_file())


def field_baseline(case):
    """Hash inputs that could otherwise be mistaken for outputs of a new solve."""
    case = Path(case)
    return {path.relative_to(case).as_posix(): digest(path)
            for path in [*case.glob('*/U'), *_probes(case)] if path.is_file()}


def _complete_velocity(path):
    with path.open('rb') as stream:
        header, dims = field_header(stream.read(65536))
    return (header.get('class') == 'volVectorField' and header.get('object') == 'U'
            and header.get('format') == 'ascii' and dims == (0., 1., -1., 0., 0., 0., 0.)
            and complete_internal_field(path, 'volVectorField'))


def retain_velocity(case, baseline, *, candidate=None, opening_mm=None, context=None):
    ctx = context or _context()
    if ctx is None:
        return None
    root, rid = ctx
    case = Path(case).resolve()
    field_id = candidate or 'direct'
    if not _LABEL.fullmatch(field_id) or not case.is_relative_to(root):
        raise ValueError('Invalid retained velocity source.')
    folder = _run_folder(root, rid, 'fields') / field_id
    latest = _latest_velocity(case)
    if latest is None:
        return None
    time_name = latest.name
    rel_u = f'{time_name}/U'
    u = latest / 'U'
    if baseline.get(rel_u) == digest(u) or not _complete_velocity(u):
        return None
    if any((p / 'polyMesh').is_dir() for p in case.iterdir()
           if TIME.fullmatch(p.name) and float(p.name) <= float(time_name)):
        return None
    names = ['system/controlDict', *(f'constant/polyMesh/{name}' for name in MESH), rel_u]
    if not all(_under(case, name).is_file() for name in names):
        return None
    if (folder / 'source.json').exists():
        raise ValueError('A field is already retained for this candidate and run.')
    destination = folder / 'case'
    files = {name: _copy(_under(case, name), _under(destination, name)) for name in names}
    for source in _probes(case):
        name = source.relative_to(case).as_posix()
        if digest(source) != baseline.get(name):
            files[name] = _copy(_under(case, name), _under(destination, name))
    data = {'id': field_id, 'run_id': rid, 'candidate': candidate, 'opening_mm': opening_mm,
            'time': time_name, 'path': destination.relative_to(root).as_posix(),
            'original_case': case.relative_to(root).as_posix(),
            'files': files, 'u_sha256': files[rel_u]}
    _write(folder / 'source.json', data)
    return data


def velocity_archive(root, rid, time, candidate=None):
    """Read only a verified, run-produced field with the requested identity."""
    root = Path(root).resolve()
    run = project.read_run(root, rid)
    field_id = candidate or 'direct'
    if not _LABEL.fullmatch(field_id):
        raise ValueError('Invalid velocity candidate.')
    folder = _run_folder(root, rid, 'fields') / field_id
    path = folder / 'source.json'
    if not path.exists():
        return None
    if (run.get('execution_state') or {}).get('state') != 'completed':
        raise ValueError('Velocity cannot be attributed to an incomplete run.')
    data = json.loads(path.read_text(encoding='utf-8'))
    expected = folder / 'case'
    if (data.get('id') != field_id or data.get('run_id') != rid or data.get('candidate') != candidate
            or data.get('path') != expected.relative_to(root).as_posix() or data.get('time') != time):
        raise ValueError('Retained velocity time, candidate or run does not match the request.')
    required = ['system/controlDict', *(f'constant/polyMesh/{name}' for name in MESH), f'{time}/U']
    if data['u_sha256'] != data['files'].get(f'{time}/U') or not all(name in data['files'] for name in required):
        raise ValueError('Retained velocity manifest is incomplete.')
    for name, sha in data['files'].items():
        source = _under(expected, name)
        if not source.is_file() or digest(source) != sha:
            raise ValueError(f'Retained velocity or probe source does not match its hash: {name}')
    return data


def velocity_inventory(root, rid):
    root = Path(root).resolve()
    folder = _run_folder(root, rid, 'fields')
    return [json.loads(path.read_text(encoding='utf-8')) for path in sorted(folder.glob('*/source.json'))]


def probe_archive(root, rid, name):
    if not _LABEL.fullmatch(name):
        raise ValueError('Invalid probe name.')
    root = Path(root).resolve()
    record = _run_folder(root, rid, 'fields') / 'direct' / 'source.json'
    if not record.exists():
        return None
    data = velocity_archive(root, rid, json.loads(record.read_text(encoding='utf-8'))['time'])
    sources = [key for key in data['files']
               if PurePosixPath(key).match(f'postProcessing/{name}/*/U')]
    if len(sources) > 1:
        raise ValueError('Multiple retained probe tables are associated with this run.')
    return _under(project.resolve_path(root, data['path']), sources[0]) if sources else None


def retain_valve(result_document, input_path, sources):
    ctx = _context()
    if ctx is None:
        return
    root, rid = ctx
    folder = _run_folder(root, rid, 'valve')
    files = {}
    for label, paths in {'input': [input_path], **sources}.items():
        if not _LABEL.fullmatch(label):
            raise ValueError('Invalid valve output label.')
        if isinstance(paths, (str, Path)):
            paths = [paths]
        for index, source in enumerate(paths):
            source = Path(source).resolve()
            if not source.is_relative_to(root) or not source.is_file():
                raise ValueError(f'Required valve source is unavailable: {label}')
            name = f'native/{label}/{index:02d}-{source.name}'
            files[name] = {'sha256': _copy(source, _under(folder, name)),
                           'origin': source.relative_to(root).as_posix()}
    _write(folder / 'source.json', {'run_id': rid, 'document': result_document, 'files': files})


def valve_archive(root, rid):
    folder = _run_folder(root, rid, 'valve')
    path = folder / 'source.json'
    if not path.exists():
        return None
    run = project.read_run(root, rid)
    if (run.get('execution_state') or {}).get('state') != 'completed':
        raise ValueError('Valve results cannot be attributed to an incomplete run.')
    data = json.loads(path.read_text(encoding='utf-8'))
    if data.get('run_id') != rid:
        raise ValueError('Retained valve result does not belong to this run.')
    data['issues'] = []
    for name, meta in data['files'].items():
        source = _under(folder, name)
        if not source.is_file() or digest(source) != meta['sha256']:
            data['issues'].append(f'Retained valve source does not match its hash: {name}')
    return data
