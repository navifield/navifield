"""Validate and update a structured simulation requirement supplied by a client."""
from copy import deepcopy
from graphlib import CycleError, TopologicalSorter
import re
from urllib.parse import urlsplit

_INTENTS = {'selection', 'reproduction', 'trial', 'interpretation'}
_SECTION_KEYS = {
    'sources': {'id', 'title', 'url', 'path', 'doi', 'reference', 'version', 'locator'},
    'targets': {'id', 'object', 'quantity', 'definition', 'unit', 'region', 'time', 'comparison',
                'conditions', 'depends_on', 'acceptance', 'evidence'},
    'original_methods': {'id', 'category', 'description', 'disclosure', 'evidence', 'rationale', 'target_ids'},
    'unknowns': {'id', 'field', 'question', 'impact', 'target_ids', 'blocking', 'status', 'resolution', 'evidence'},
}
_TOP_KEYS = {'original_request', 'intents', 'scenario', 'notes', *_SECTION_KEYS}
_ID = re.compile(r'[A-Za-z][A-Za-z0-9_.-]{0,63}')
_UNKNOWN = {'unknown', 'not disclosed', 'undisclosed', '未知', '未披露', '待确认'}
_TARGET_DETAILS = ('object', 'quantity', 'definition', 'unit', 'region', 'time')


def _mapping(value, path):
    if not isinstance(value, dict):
        raise ValueError(f'{path} must be an object.')
    return value


def _reject_extra(value, allowed, path):
    unknown = value.keys() - allowed
    if unknown:
        raise ValueError(f'{path} contains unknown fields: {", ".join(sorted(unknown))}.')


def _text(value, path):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{path} must be nonempty text.')
    return value


def _missing(value):
    return value is None or value == {} or value == [] or (
        isinstance(value, str) and (not value.strip() or value.strip().lower() in _UNKNOWN))


def _identifier(value, path):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError(f'{path} must be a stable identifier beginning with a letter.')
    return value


def _array(value, path):
    if not isinstance(value, list):
        raise ValueError(f'{path} must be an array.')
    return value


def _ids(values, path):
    items = [_identifier(item, path) for item in _array(values, path)]
    if len(set(items)) != len(items):
        raise ValueError(f'{path} has duplicate identifiers.')
    return items


def _indexed(value, section):
    indexed = {}
    for entry in _array(value, section):
        row = _mapping(entry, section)
        _reject_extra(row, _SECTION_KEYS[section], section)
        identity = _identifier(row.get('id'), section + '.id')
        if identity in indexed:
            raise ValueError(f'{section} has duplicate ID {identity}.')
        indexed[identity] = deepcopy(row)
    return indexed


def _check_source(row):
    path = f"sources.{row['id']}"
    for field in ('title', 'url', 'path', 'doi', 'reference', 'version', 'locator'):
        if field in row:
            _text(row[field], f'{path}.{field}')
    if not any(field in row for field in ('url', 'path', 'doi', 'reference')):
        raise ValueError(f'{path} requires a URL, DOI, local path or reference description.')
    if 'url' in row:
        parsed = urlsplit(row['url'])
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError(f'{path}.url must be an HTTP(S) source URL without credentials.')


def _check_evidence(row, sources, path):
    references = _array(row.get('evidence', []), path + '.evidence')
    for item in references:
        ref = _mapping(item, path + '.evidence')
        _reject_extra(ref, {'source_id', 'locator'}, path + '.evidence')
        identity = _identifier(ref.get('source_id'), path + '.evidence.source_id')
        if identity not in sources:
            raise ValueError(f'{path} refers to unknown source {identity}.')
        _text(ref.get('locator', sources[identity].get('locator')), path + '.evidence.locator')
    return bool(references)


def _check_targets(targets, sources):
    dependencies = {}
    for identity, row in targets.items():
        path = f'targets.{identity}'
        for field in ('object', 'quantity', 'definition', 'unit'):
            if not _missing(row.get(field)):
                _text(row[field], f'{path}.{field}')
        dependencies[identity] = _ids(row.get('depends_on', []), path + '.depends_on')
        if set(dependencies[identity]) - targets.keys():
            raise ValueError(f'{path} has an unknown target dependency.')
        _check_evidence(row, sources, path)
    try:
        TopologicalSorter(dependencies).prepare()
    except CycleError as error:
        raise ValueError('Target dependencies contain a cycle.') from error


def _check_method(row, sources):
    path = f"original_methods.{row['id']}"
    _text(row.get('category'), path + '.category')
    _text(row.get('description'), path + '.description')
    disclosure = row.get('disclosure')
    if disclosure not in ('disclosed', 'inferred', 'undisclosed'):
        raise ValueError(f'{path}.disclosure must be disclosed, inferred or undisclosed.')
    refers_to_source = _check_evidence(row, sources, path)
    if disclosure in ('disclosed', 'inferred') and not refers_to_source:
        raise ValueError(f'{path} requires evidence with a source locator for {disclosure} claims.')
    if disclosure == 'inferred':
        _text(row.get('rationale'), path + '.rationale')


def _check_unknown(row, targets, sources):
    path = f"unknowns.{row['id']}"
    for field in ('field', 'question', 'impact'):
        _text(row.get(field), f'{path}.{field}')
    if set(_ids(row.get('target_ids', []), path + '.target_ids')) - targets.keys():
        raise ValueError(f'{path} cites an unknown target.')
    blocking = row.setdefault('blocking', True)
    if not isinstance(blocking, bool):
        raise ValueError(f'{path}.blocking must be boolean.')
    status = row.setdefault('status', 'open')
    if status not in ('open', 'resolved'):
        raise ValueError(f'{path}.status must be open or resolved.')
    if status == 'resolved':
        _text(row.get('resolution'), path + '.resolution')
    _check_evidence(row, sources, path)


def _combine(previous, request):
    original = _text(request.get('original_request', previous.get('original_request')), 'original_request')
    if 'original_request' in previous and previous['original_request'] != original:
        raise ValueError('original_request is fixed. Store follow-up information in notes or matching records.')
    data = {'schema_version': 1, 'original_request': original}
    intents = _array(request.get('intents', previous.get('intents', [])), 'intents')
    if any(not isinstance(item, str) or item not in _INTENTS for item in intents):
        raise ValueError('intents supports selection, reproduction, trial and interpretation.')
    if len(intents) != len(set(intents)):
        raise ValueError('intents has duplicates.')
    data['intents'] = list(intents)
    scenario = dict(_mapping(previous.get('scenario', {}), 'scenario'))
    scenario.update(deepcopy(_mapping(request.get('scenario', {}), 'scenario')))
    data['scenario'] = scenario
    old_notes = _array(previous.get('notes', []), 'notes')
    new_notes = _array(request.get('notes', []), 'notes')
    data['notes'] = list(dict.fromkeys(_text(note, 'notes[]') for note in [*old_notes, *new_notes]))
    for section in _SECTION_KEYS:
        prior = _indexed(previous.get(section, []), section)
        updates = _indexed(request.get(section, []), section)
        for identity, update in updates.items():
            prior.setdefault(identity, {}).update(update)
        data[section] = prior
    return data


def record_requirements(request, previous=None):
    """Build a customer-owned, portable record. This API never authorizes calculation."""
    request = _mapping(request, 'request')
    _reject_extra(request, _TOP_KEYS, 'request')
    if previous is None:
        previous = {}
    else:
        previous = _mapping(previous, 'previous record')
        _reject_extra(previous, _TOP_KEYS | {'schema_version', 'review'}, 'previous record')
        if previous.get('schema_version') != 1:
            raise ValueError('previous record has an unsupported schema_version.')
    record = _combine(previous, request)
    targets = record['targets']
    sources = record['sources']
    for source in sources.values():
        _check_source(source)
    _check_targets(targets, sources)
    for method in record['original_methods'].values():
        _check_method(method, sources)
        if set(_ids(method.get('target_ids', []), 'original_methods.target_ids')) - targets.keys():
            raise ValueError('An original method refers to an unknown target.')
    unknowns = record['unknowns']
    for row in unknowns.values():
        _check_unknown(row, targets, sources)
    missing = [field for field, present in (
        ('intents', record['intents']), ('scenario', record['scenario']), ('targets', targets)) if not present]
    missing.extend(f'targets.{identity}.{field}' for identity, row in targets.items()
                   for field in _TARGET_DETAILS if _missing(row.get(field)))
    critical = [identity for identity, row in unknowns.items()
                if row['blocking'] and row['status'] == 'open']
    has_target = any(not _missing(target.get('quantity')) for target in targets.values())
    if not record['intents'] or not has_target or critical:
        next_action = 'clarify_route_changing_unknowns'
    elif 'trial' in record['intents']:
        next_action = 'prepare_plan_for_user_confirmation'
    else:
        next_action = 'research_or_review'
    record['review'] = {'missing_fields': missing, 'blocking_unknowns': critical,
                        'next_action': next_action, 'execution_authorized': False}
    for section in _SECTION_KEYS:
        record[section] = list(record[section].values())
    return record
