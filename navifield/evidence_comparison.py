"""Bind CSV observations to the run archive and replay verified bytes on reopen."""
from __future__ import annotations

import hashlib
from pathlib import Path
import shutil
import tempfile
from uuid import uuid4

from . import project
from .execution_common import _case_writer
from .run_sources import digest as file_digest
from .run_evidence import _hash, _run_identity
from .run_evidence_sources import capture, checked_path, inspect_run, read_object, write_new_json
from .evidence_tables import SIDES, evaluate, validate


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _run(root, rid):
    view = inspect_run(root, rid)
    if view['issues'] or view['run']['execution'].get('state') != 'completed':
        raise ValueError(f'Comparison requires a completed, intact source run {rid}: {view["issues"]}')
    return view


def _owned(view, path):
    for entry in view['sources'] + view['run']['inputs']:
        if entry['path'] == path:
            return entry
    raise ValueError(f'{path} is not a verified source of {view["run_id"]}. Select a path from evidence show.')


def _check_conditions(spec, view):
    if view is None:
        return {'status': 'declared', 'declared_fields': sorted(spec['conditions'])}
    archived = (view['supplied_native'] or view['run']).get('conditions') or {}
    for name, value in spec['conditions'].items():
        if name in archived and archived[name] != value:
            raise ValueError(f'{name} conflicts with run {view["run_id"]}: {value!r} vs {archived[name]!r}')

    declared = spec['conditions'].keys()
    missing = sorted(archived.keys() - declared)
    unbound = sorted(declared - archived.keys())
    return {'status': 'unverified' if missing or unbound else 'matched',
            'matched_fields': sorted(declared & archived.keys()),
            'unbound_fields': unbound, 'omitted_run_fields': missing, 'run_id': view['run_id']}


def _assess(result, bindings):
    if any(row['status'] == 'unverified' for row in bindings.values()):
        return {**result, 'numeric_status': result['status'], 'status': 'conditions_unverified'}
    return result


def _self_reference(request, pins):
    return (pins['simulation']['sha256'] == pins['reference']['sha256']
            and request['simulation']['columns']['value'] == request['reference']['columns']['value'])


def compare(root, rid, request, *, finalize=None):
    root = Path(root).resolve()
    validate(request)
    rid = rid or request['simulation'].get('run_id')
    data, pins, originals, bindings = [], {}, {}, {}
    for side in SIDES:
        spec = request[side]
        source_rid = spec.get('run_id', rid if side == 'simulation' else None)
        if side == 'simulation' and source_rid != rid:
            raise ValueError('simulation.run_id conflicts with --rid')
        path = spec['path']
        raw = checked_path(root, path).read_bytes()
        digest = _sha(raw)
        if 'sha256' in spec and spec['sha256'] != digest:
            raise ValueError(f'{path}: SHA-256 mismatch')
        pin = {'path': path, 'sha256': digest}
        owner = None
        if source_rid:
            owner = _run(root, source_rid)
            if _owned(owner, path)['sha256'] != digest:
                raise ValueError(f'Run source changed: {path}')
            pin.update(run_id=source_rid, run_sha256=_run_identity(owner))
        bindings[side] = _check_conditions(spec, owner)
        originals[path] = {'path': path, 'sha256': digest, 'role': f'{side}_table'}
        pins[side] = pin
        data.append(raw)
    parents = {}
    for side in SIDES:
        for path in request[side].get('originals', []):
            if path not in parents:
                parents[path] = {'path': path, 'sha256': file_digest(checked_path(root, path)), 'role': 'upstream'}
                originals.setdefault(path, parents[path])
    if _self_reference(request, pins):
        raise ValueError('Both endpoints select the same bytes and value column. Supply a distinct reference.')
    result = _assess(evaluate(request, data), bindings)
    if not rid:
        captured = capture(root, {'producer': {'program': 'CSV comparison', 'version': '1',
                                  'origin': 'User-supplied tabular observations'},
                                  'conditions': request['simulation']['conditions'], 'input_versions': {},
                                  'files': list(originals.values())})
        rid = captured['run_id']
        inventory = {entry['original_path']: entry for entry in captured['files']}
        for path, parent in list(parents.items()):
            parents[path] = dict(parent, path=inventory[path]['path'])
        for pin in pins.values():
            if 'run_id' not in pin:
                pin['path'] = inventory[pin['path']]['path']
                pin['run_id'] = rid
    owner = _run(root, rid)
    identity = _run_identity(owner)
    cid = 'c' + uuid4().hex
    prefix = f'result/{rid}/evidence'
    folder = checked_path(root, prefix)
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='staging-', dir=folder) as temp:
        stage = Path(temp) / cid
        stage.mkdir()
        for side, raw in zip(SIDES, data):
            pin = pins[side]
            if 'run_id' not in pin:
                name = side + '.csv'
                (stage / name).write_bytes(raw)
                pin['path'] = f'{prefix}/{cid}/{name}'
            elif pin['run_id'] == rid:
                pin['run_sha256'] = identity
        for i, (original, pin) in enumerate(parents.items()):
            if pin['path'] == original:
                name = f'original-{i+1}{Path(original).suffix[:12]}'
                shutil.copyfile(checked_path(root, original), stage / name)
                if file_digest(stage / name) != pin['sha256']:
                    raise ValueError(f'Upstream original changed during capture: {original}')
                pin['path'] = f'{prefix}/{cid}/{name}'
        entry = {'schema_version': 1, 'id': cid, 'run_id': rid, 'project_id': owner['project_id'],
                 'created_at': project._now(), 'run_sha256': identity, 'sources': pins, 'originals': parents, 'request': request}
        entry['recorded_status'] = result['status']
        write_new_json(stage / 'comparison.json', {'sha256': _hash(entry), 'comparison': entry})
        destination = folder / cid
        with _case_writer(root, root / 'report' / rid):
            stage.rename(destination)
            try:
                output = {**entry, **result, 'condition_binding': bindings, 'source_changes': [],
                          'integrity': {'status': 'verified', 'issues': []}}
                if finalize:
                    output.update(finalize(root, rid, cid))
            except BaseException:
                # Return only this call's newly published record to private staging.
                destination.rename(stage)
                assets = checked_path(root, f'report/{rid}/{cid}')
                if assets.is_dir():
                    assets.rename(Path(temp) / 'incomplete-report')
                raise
    return output


def _source_changes(root, source, pin, role):
    if source == pin['path']:
        return []
    path = checked_path(root, source)
    current = file_digest(path) if path.exists() else None
    if current == pin['sha256']:
        return []
    return [{'role': role, 'path': source, 'archived_sha256': pin['sha256'], 'current_sha256': current}]


def _replay_one(root, owner, cid):
    rid = owner['run_id']
    payload = read_object(checked_path(root, f'result/{rid}/evidence/{cid}/comparison.json'))
    entry = payload['comparison']
    if (payload['sha256'] != _hash(entry) or entry['id'] != cid or entry['run_id'] != rid
            or entry['project_id'] != owner['project_id'] or entry['run_sha256'] != _run_identity(owner)):
        raise ValueError(f'Comparison record or owning run changed: {cid}')
    changes, bindings, data = [], {}, []
    for original, pin in entry['originals'].items():
        if file_digest(checked_path(root, pin['path'])) != pin['sha256']:
            raise ValueError(f'Retained upstream original changed: {pin["path"]}')
        changes.extend(_source_changes(root, original, pin, 'upstream'))
    for side in SIDES:
        pin = entry['sources'][side]
        spec = entry['request'][side]
        view = None
        if 'run_id' in pin:
            view = owner if pin['run_id'] == rid else _run(root, pin['run_id'])
            if (_run_identity(view) != pin['run_sha256']
                    or _owned(view, pin['path'])['sha256'] != pin['sha256']):
                raise ValueError(f'Comparison source run changed: {side}')
        # An automatic CSV capture copies the request's declarations into its receipt.
        # Only a selected source of a pre-existing run provides a separate binding.
        bindings[side] = _check_conditions(spec, view if spec['path'] == pin['path'] else None)
        raw = checked_path(root, pin['path']).read_bytes()
        if _sha(raw) != pin['sha256']:
            raise ValueError(f'Retained {side} CSV changed: {pin["path"]}')
        changes.extend(_source_changes(root, spec['path'], pin, side))
        data.append(raw)
    verified = {**entry, 'source_changes': changes, 'condition_binding': bindings,
                'integrity': {'status': 'verified', 'issues': []}}
    if _self_reference(entry['request'], entry['sources']):
        return {**verified, 'status': 'invalid_reference',
                'reason': 'Both endpoints select the same bytes and value column.'}
    result = _assess(evaluate(entry['request'], data), bindings)
    if changes:
        result.update(archived_comparison_status=result['status'], status='source_changed')
    return {**verified, **result}


def replay(root, owner):
    rid = owner['run_id']
    records = []
    for folder in sorted(checked_path(root, f'result/{rid}/evidence').glob('c*')):
        try:
            record = _replay_one(root, owner, folder.name)
        except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
            record = {'id': folder.name, 'run_id': rid, 'status': 'integrity_error',
                      'integrity': {'status': 'mismatch', 'issues': [str(exc)]}}
        records.append(record)
    return records
