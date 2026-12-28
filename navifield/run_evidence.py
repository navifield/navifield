"""Record objective-level readback, comparison and recovery against retained run evidence."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
from uuid import uuid4

from . import project
from .evidence_bindings import RunClaims, describe
from .run_evidence_sources import checked_path, inspect_run, read_object
from .run_evidence_sources import required_object, required_text, write_new_json


_ATTEMPT_ID = re.compile(r'a[0-9a-f]{32}')


def _hash(value):
    data = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def _number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f'{label} must be a finite number')
    return value


def _plan(value):
    plan = required_object(value, 'plan')
    for key in ('id', 'summary'):
        required_text(plan.get(key), f'plan.{key}')
    authorization = required_object(plan.get('authorization'), 'plan.authorization')
    if authorization.get('mode') not in ('confirmed', 'existing_data'):
        raise ValueError('plan.authorization.mode must be confirmed or existing_data')
    required_text(authorization.get('reference'), 'plan.authorization.reference')
    for key in ('conditions', 'input_versions'):
        required_object(plan.get(key), f'plan.{key}')
    return plan


def _target(value):
    target = required_object(value, 'target')
    for key in ('id', 'quantity_id', 'definition', 'unit', 'region'):
        required_text(target.get(key), f'target.{key}')
    for key in ('candidate', 'write_time'):
        if key in target:
            required_text(target[key], f'target.{key}')
    return target


def _sources(entries, inventory, target):
    if not isinstance(entries, list):
        raise ValueError('sources must be a list of run-owned paths and SHA-256 values')
    known = {item['path']: item for item in inventory}
    selected = {}
    for entry in entries:
        item = required_object(entry, 'source')
        path = required_text(item.get('path'), 'source.path')
        digest = required_text(item.get('sha256'), 'source.sha256')
        source = known.get(path)
        if not source:
            raise ValueError(f'Source is not verified for this run: {path}')
        if source['sha256'] != digest:
            raise ValueError(f'Source SHA-256 mismatch for this run: {path}')
        if path in selected:
            raise ValueError(f'Duplicate source path: {path}')
        selected[path] = source
    for key in ('candidate', 'write_time'):
        if not selected:
            continue
        relevant = [item for item in selected.values() if item.get(key) is not None]
        if key not in target:
            if len({item[key] for item in relevant}) > 1:
                raise ValueError(f'Selected sources disagree on {key}. Specify the intended source.')
            continue
        if not relevant:
            raise ValueError(f'No retained {key} supports the target')
        for item in relevant:
            if item[key] != target[key]:
                raise ValueError(f'{key} mismatch at {item["path"]}: requested {target[key]}, retained {item[key]}')
    return [selected[name] for name in sorted(selected)]


def _readback(value):
    if value is None:
        return None
    result = required_object(value, 'readback')
    required_text(result.get('method'), 'readback.method')
    required_text(result.get('location'), 'readback.location')
    _number(result.get('value'), 'readback.value')
    return result


def _reference(value, target):
    if value is None:
        return None
    reference = required_object(value, 'reference')
    for key in ('source', 'method'):
        required_text(reference.get(key), f'reference.{key}')
    if reference.get('unit') != target['unit']:
        raise ValueError('Reference unit does not match target.unit')
    _number(reference.get('value'), 'reference.value')
    if _number(reference.get('abs_tolerance'), 'reference.abs_tolerance') < 0:
        raise ValueError('reference.abs_tolerance must be nonnegative')
    return reference


def _outcome(view, sources, readback, reference):
    if view['run']['execution'].get('state') != 'completed':
        return 'run_failed', 'The source run is not completed.', None
    if not sources or not readback:
        return 'missing_conditions', 'Identify the original artifact and record a readback location and value.', None
    if not reference:
        return 'missing_reference', 'Provide an independent comparison, target unit and tolerance.', None
    error = abs(readback['value'] - reference['value'])
    if not math.isfinite(error):
        raise ValueError('Absolute error exceeds the numeric range')
    comparison = {'absolute_error': error, 'abs_tolerance': reference['abs_tolerance'],
                  'passed': error <= reference['abs_tolerance'], 'unit': reference['unit']}
    if not comparison['passed']:
        return 'outside_tolerance', 'Review the physical definition, readback and independent reference.', comparison
    return 'complete', None, comparison


def _folder(root, rid):
    return checked_path(root, f'result/{rid}/evidence')


def _stored(path, project_id, rid):
    payload = read_object(path)
    registered = payload['attempt']
    if (_hash(registered) != payload['sha256'] or registered['id'] != path.stem
            or registered['project_id'] != project_id or registered['run_id'] != rid):
        raise ValueError(f'Evidence attempt has been changed or belongs to another run: {path.name}')
    return {**registered, 'attempt_sha256': payload['sha256']}


def _run_identity(view):
    return _hash({key: view[key] for key in ('source_kind', 'run', 'supplied_native', 'extension', 'valve')})


def record(root, rid, request):
    """Compare a customer readback and append a case-bound attempt, including missing inputs."""
    root = Path(root).resolve()
    view = inspect_run(root, rid)
    # Do not pin an in-progress run that still changes its original evidence.
    if view['run']['execution'].get('state') in ('queued', 'running'):
        raise ValueError('Wait for the original run to reach its terminal state')
    plan, target = _plan(request.get('plan')), _target(request.get('target'))
    if view['source_kind'] != 'supplied_native' and plan['authorization']['mode'] != 'confirmed':
        raise ValueError('Record the confirmation for the original execution in plan.authorization')
    sources = _sources(request.get('sources', []), view['sources'], target)
    bindings = request.get('bindings', {})
    binding = RunClaims(root, view).assess(plan, bindings, sources)
    if binding['status'] == 'conflict':
        return {'status': 'claim_conflict', 'run_id': rid, 'binding': binding, 'message': ' '.join(
            describe(check) for check in binding['checks'] if check['status'] == 'conflict'
        )}
    result, reference = _readback(request.get('readback')), _reference(request.get('reference'), target)
    status, reason, comparison = _outcome(view, sources, result, reference)
    next_action = request.get('next_action', reason)
    if next_action is not None:
        required_text(next_action, 'next_action')
    identity = _run_identity(view)
    retry = request.get('retry_of')
    prior_hash = None
    if retry is not None:
        if not isinstance(retry, str) or not _ATTEMPT_ID.fullmatch(retry):
            raise ValueError('retry_of must be an attempt id from this project and run')
        prior = _stored(_folder(root, rid) / f'{retry}.json', view['project_id'], rid)
        if prior['status'] == 'complete':
            raise ValueError('retry_of must identify an incomplete attempt')
        if prior['plan'] != plan or prior['target'] != target or prior['run_identity_sha256'] != identity:
            raise ValueError('Retry changes the plan, target or original run identity')
        known = {item['path']: item for item in sources}
        if any(known.get(item['path']) != item for item in prior['sources']):
            raise ValueError('Retry changes or removes an original pinned artifact')
        for group, selectors in prior.get('bindings', {}).items():
            if any(bindings.get(group, {}).get(key) != selector for key, selector in selectors.items()):
                raise ValueError('Retry changes or removes an original binding selector')
        if prior['readback'] is not None and prior['status'] == 'missing_reference' and prior['readback'] != result:
            raise ValueError('A missing-reference retry must keep the existing readback')
        prior_hash = prior['attempt_sha256']
    attempt = {
        'schema_version': 1, 'id': 'a' + uuid4().hex, 'created_at': project._now(),
        'project_id': view['project_id'], 'run_id': rid, 'run_identity_sha256': identity,
        'plan': plan, 'target': target, 'sources': sources, 'readback': result,
        'reference': reference, 'comparison': comparison, 'status': status, 'reason': reason,
        'next_action': next_action, 'retry_of': retry, 'retry_of_sha256': prior_hash,
        'bindings': bindings, 'binding_snapshot': binding,
    }
    digest = _hash(attempt)
    write_new_json(_folder(root, rid) / f'{attempt["id"]}.json', {'sha256': digest, 'attempt': attempt})
    return {**attempt, 'attempt_sha256': digest, 'binding': binding}


def reopen(root, rid):
    """Verify attempt identity, original artifacts and lineage in a new process."""
    root = Path(root).resolve()
    comparison_history = any(_folder(root, rid).glob('c*/comparison.json'))
    view = inspect_run(root, rid, isolate_captured_files=comparison_history)
    by_id = {}
    for path in sorted(_folder(root, rid).glob('a*.json')):
        if not _ATTEMPT_ID.fullmatch(path.stem):
            raise ValueError(f'Invalid evidence attempt filename: {path.name}')
        attempt = _stored(path, view['project_id'], rid)
        by_id[attempt['id']] = attempt
    known = {item['path']: item for item in view['sources']}
    run_identity = _run_identity(view)
    resolver = RunClaims(root, view)
    attempts = sorted(by_id.values(), key=lambda attempt: (attempt['created_at'], attempt['id']))
    current = {}
    for attempt in attempts:
        problems = []
        previous = attempt['retry_of']
        if previous is not None and (previous not in by_id
                or by_id[previous]['attempt_sha256'] != attempt['retry_of_sha256']):
            problems.append(f'Retry source attempt has changed or is missing: {previous}')
        if attempt['run_identity_sha256'] != run_identity:
            problems.append('Original run metadata or retained inputs have changed.')
        for source in attempt['sources']:
            if known.get(source['path']) != source:
                problems.append(f'Original run artifact no longer matches: {source["path"]}')
        selected = [known[source['path']] for source in attempt['sources'] if known.get(source['path']) == source]
        binding = resolver.assess(attempt['plan'], attempt.get('bindings', {}), selected)
        attempt['binding'] = binding
        pinned = {item['field']: item for item in attempt.get('binding_snapshot', {}).get('checks', [])
                  if item['status'] == 'verified'}
        for check in binding['checks']:
            if check['status'] == 'conflict':
                problems.append(describe(check))
            elif check['field'] in pinned and check != pinned[check['field']]:
                previous_check = pinned[check['field']]
                if (check['status'] == 'unverified' and check.get('reason_code') == 'source_not_input'
                        and any(item['source'] == check['requested_source'] for item in previous_check['evidence'])):
                    # Reclassifying an intact output digest is a provenance downgrade,
                    # independent of the previously recorded numeric comparison.
                    check['recorded_status'] = 'verified'
                else:
                    problems.append(f"Retained evidence changed for {check['field']}: {describe(check)}")
        if binding['status'] == 'conflict':
            attempt['recorded_status'] = attempt['status']
            attempt['status'] = 'claim_conflict'
            attempt['reason'] = 'An archived run disagrees with the recorded plan claims.'
        attempt['integrity'] = {'status': 'mismatch' if problems else 'verified', 'issues': problems}
        current[(attempt['plan']['id'], attempt['target']['id'])] = attempt
    from .evidence_comparison import replay
    comparisons = replay(root, view)
    return {
        **view, 'status': 'integrity_error' if view['issues'] or any(
            row['status'] == 'integrity_error' for row in comparisons) or any(
            attempt['integrity']['issues'] for attempt in attempts) else 'open',
        'objectives': list(current.values()), 'attempts': attempts, 'comparisons': comparisons,
    }
