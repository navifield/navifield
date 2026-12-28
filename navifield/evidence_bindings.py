"""Check plan claims against retained evidence from the selected run."""

from hashlib import sha256
import json
from pathlib import PurePosixPath
import re

from .run_evidence_sources import checked_path, required_object, required_text


_GROUPS = ('conditions', 'input_versions')
_CAPTURE_INPUT_ROLES = {'input', 'model', 'native_configuration', 'native_input'}
_MISSING = object()
_NOT_INPUT = object()


def _equal(left, right):
    if type(left) is not type(right):
        return type(left) in (int, float) and type(right) in (int, float) and left == right
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_equal(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(_equal(a, b) for a, b in zip(left, right))
    return left == right


def _pointer(document, pointer):
    if not isinstance(pointer, str) or (pointer and not pointer.startswith('/')) or re.search(r'~(?![01])', pointer):
        raise ValueError('Expected a JSON Pointer such as /key or /rows/0')
    if not pointer:
        return document
    for raw in pointer[1:].split('/'):
        part = raw.replace('~1', '/').replace('~0', '~')
        if isinstance(document, dict) and part in document:
            document = document[part]
        elif isinstance(document, list) and re.fullmatch(r'0|[1-9][0-9]*', part) and int(part) < len(document):
            document = document[int(part)]
        else:
            return _MISSING
    return document


def _member(name):
    return '/' + name.replace('~', '~0').replace('/', '~1')


def _observation(value, **source):
    return {'retained': value, 'source': source}


def _file_json(root, artifact):
    data = checked_path(root, artifact['path']).read_bytes()
    if sha256(data).hexdigest() != artifact['sha256']:
        raise ValueError(f'Retained evidence changed during lookup: {artifact["path"]}')

    def unique(pairs):
        document = {}
        for key, value in pairs:
            if key in document:
                raise ValueError(f'Duplicate evidence key: {key}')
            document[key] = value
        return document

    try:
        document = json.loads(data, object_pairs_hook=unique)
        json.dumps(document, allow_nan=False)
        return document
    except ValueError:
        return _MISSING


def _values(observations):
    values = []
    for item in observations:
        if not any(_equal(item['retained'], value) for value in values):
            values.append(item['retained'])
    return values


class RunClaims:
    """Resolve explicit selectors and conservative legacy keys against one run."""

    def __init__(self, root, view):
        self.root = root
        self.metadata = {key: view[key] for key in ('run', 'supplied_native', 'extension', 'valve')}
        self.run_id = view['run_id']
        inputs = view['run']['inputs']
        self.files = {item['path']: item for item in [*inputs, *view['sources']]}
        input_digests = {item['sha256'] for item in inputs}
        self.input_paths = {item['path'] for item in inputs}
        self.input_paths.update(item['path'] for item in (view['supplied_native'] or {}).get('files', [])
                                if item['role'] in _CAPTURE_INPUT_ROLES)
        # An archived alias has its own input provenance. Equal bytes alone do not make an output an input.
        self.input_paths.update(path for path in view.get('input_aliases', ())
                                if self.files[path]['sha256'] in input_digests)
        self.inputs = [item for path, item in self.files.items() if path in self.input_paths]
        self.documents = {}

    def _document(self, item):
        path = item['path']
        if path not in self.documents:
            self.documents[path] = _file_json(self.root, item)
        return self.documents[path]

    def _artifact_value(self, path, value, group):
        if group == 'input_versions' and path not in self.input_paths and value is not _MISSING:
            return _NOT_INPUT
        return value

    def _metadata_value(self, pointer, group):
        value = _pointer(self.metadata, pointer)
        if group != 'input_versions' or not isinstance(value, str):
            return value
        parent_pointer, _, member = pointer.rpartition('/')
        parent = _pointer(self.metadata, parent_pointer)
        if not isinstance(parent, dict):
            return value
        if member == 'sha256':
            path = parent.get('path')
        elif parent is self.metadata['extension'] and member == 'output_sha256':
            path = parent.get('raw_output')
        else:
            return value
        item = self.files.get(path) if isinstance(path, str) else None
        if item and value == item['sha256']:
            return self._artifact_value(path, value, group)
        return value

    def _explicit(self, selector, group):
        selector = required_object(selector, 'binding selector')
        if set(selector) == {'metadata'}:
            pointer = required_text(selector['metadata'], 'metadata pointer')
            source = {'metadata': pointer, 'run_id': self.run_id}
            return self._metadata_value(pointer, group), source
        allowed = ({'path'}, {'path', 'pointer'}, {'artifact', 'pointer'})
        if set(selector) not in allowed:
            raise ValueError('Binding needs path with optional pointer, artifact with pointer, or metadata')
        path = required_text(selector.get('path', selector.get('artifact')), 'binding path')
        mode = 'artifact' if 'artifact' in selector else 'path'
        source = {mode: path}
        if 'pointer' in selector:
            _pointer(None, selector['pointer'])  # Validate syntax even if the source is missing.
            source['pointer'] = selector['pointer']
        item = self.files.get(path)
        if item is None:
            return _MISSING, source
        source['sha256'] = item['sha256']
        if 'pointer' in selector:
            document = item if mode == 'artifact' else self._document(item)
            value = _pointer(document, selector['pointer'])
        else:
            value = item['sha256']
        # An inventory attribute describes this artifact. A retained JSON document
        # can separately describe an upstream input and its version.
        if mode == 'artifact' or value == item['sha256']:
            return self._artifact_value(path, value, group), source
        extension = self.metadata['extension']
        if selector.get('pointer') == '/output_sha256' and extension and path == extension.get('result'):
            return self._metadata_value('/extension/output_sha256', group), source
        return value, source

    def _inferred(self, group, key, selected):
        member = _member(key)
        metadata_paths = [f'/supplied_native/{group}{member}']
        if group == 'conditions':
            metadata_paths.append(f'/run/conditions{member}')
        else:
            metadata_paths.append(f'/extension/inputs_sha256{member}')
        retained = []
        for pointer in metadata_paths:
            value = _pointer(self.metadata, pointer)
            if value is not _MISSING:
                retained.append(_observation(value, metadata=pointer, run_id=self.run_id))
        if group == 'input_versions':
            for item in self.inputs:
                if key in (item['path'], PurePosixPath(item['path']).name, item.get('original_path')):
                    retained.append(_observation(item['sha256'], path=item['path'], sha256=item['sha256']))
            return retained

        for item in selected:
            if item.get(key) is not None and key not in ('path', 'sha256', 'role', 'original_path'):
                retained.append(_observation(item[key], artifact=item['path'], pointer=member,
                                             sha256=item['sha256']))
        # Inspect only top-level keys of retained input JSON, not arbitrary result files.
        seen = set()
        for item in self.inputs:
            if not item['path'].endswith('.json') or item['sha256'] in seen:
                continue
            seen.add(item['sha256'])
            value = _pointer(self._document(item), member)
            if value is not _MISSING:
                retained.append(_observation(value, path=item['path'], pointer=member, sha256=item['sha256']))
        return retained

    def assess(self, plan, bindings, selected):
        bindings = required_object(bindings, 'bindings')
        if bindings.keys() - set(_GROUPS):
            raise ValueError('bindings supports only conditions and input_versions')
        checks = []
        for group in _GROUPS:
            selectors = required_object(bindings.get(group, {}), f'bindings.{group}')
            if selectors.keys() - plan[group].keys():
                raise ValueError(f'bindings.{group} contains a field not declared in the plan')
            for key, claimed in plan[group].items():
                inferred = self._inferred(group, key, selected)
                values = _values(inferred)
                evidence = inferred
                missing_source = None
                source_not_input = False
                if key in selectors:
                    value, source = self._explicit(selectors[key], group)
                    if value is _MISSING or value is _NOT_INPUT:
                        missing_source = source
                        source_not_input = value is _NOT_INPUT
                    else:
                        explicit = _observation(value, **source)
                        # An explicit selector can disambiguate sources, but cannot
                        # override an unambiguous contradictory run record.
                        resolves_ambiguity = len(values) > 1 and any(_equal(value, actual) for actual in values)
                        evidence = [explicit] if resolves_ambiguity else [explicit, *inferred]
                observed = _values(evidence)
                status = 'unverified'
                reason = 'No matching retained evidence'
                if len(observed) == 1 and not _equal(claimed, observed[0]):
                    status, reason = 'conflict', 'Claim differs from retained evidence'
                elif len(observed) > 1 and key in selectors and missing_source is None:
                    status, reason = 'conflict', 'Explicit value disagrees with the inferred retained evidence'
                elif missing_source is not None:
                    reason = ('Retained artifact is not recorded as an input to this run' if source_not_input
                              else 'Explicit retained source or value is unavailable')
                elif len(observed) == 1:
                    status, reason = 'verified', 'Claim matches retained evidence'
                elif observed:
                    reason = 'Multiple retained values match this key; specify the intended source'
                check = {'field': f'plan.{group}.{key}', 'claimed': claimed, 'status': status,
                         'reason': reason, 'evidence': evidence}
                if missing_source is not None:
                    check['requested_source'] = missing_source
                if source_not_input:
                    check['reason_code'] = 'source_not_input'
                checks.append(check)
        states = {check['status'] for check in checks}
        status = 'conflict' if 'conflict' in states else 'unverified' if 'unverified' in states else 'verified'
        return {'status': status, 'checks': checks}


def describe(check):
    retained = ', '.join(
        f"{json.dumps(item['retained'], ensure_ascii=False)} from "
        f"{json.dumps(item['source'], ensure_ascii=False)}" for item in check['evidence']
    )
    detail = f'retained {retained}' if retained else check['reason']
    if 'requested_source' in check:
        if retained and check['status'] == 'unverified':
            detail += f". {check['reason']}"
        detail += f" (source: {json.dumps(check['requested_source'], ensure_ascii=False)})"
    if 'recorded_status' in check:
        detail += f". Previously recorded as {check['recorded_status']}"
    return f"{check['field']}: declared {json.dumps(check['claimed'], ensure_ascii=False)}; {detail}"
