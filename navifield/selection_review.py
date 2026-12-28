"""Bind read-only selection answers to individual targets in a requirement record."""
import hashlib
import json
from pathlib import Path

from .capability_benchmark import benchmark
from .model_selection import IDENTIFIER
from .requirement_record import record_requirements
from .run_sources import digest


def _digest(base, path, cache):
    if path not in cache:
        try:
            source = base / path
            cache[path] = digest(source) if source.is_file() else None
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
            cache[path] = None
    return cache[path]


def _binding(record, scenario, target, role, base, cache):
    targets = {item['id']: item for item in record['targets']}
    pending = [target['id']]
    dependencies = set()
    while pending:
        ident = pending.pop()
        if ident not in dependencies:
            dependencies.add(ident)
            pending.extend(targets[ident].get('depends_on', []))
    affected = [targets[key] for key in sorted(dependencies)]

    def relevant(items):
        return sorted((item for item in items if not item.get('target_ids')
                       or dependencies.intersection(item['target_ids'])), key=lambda item: item['id'])

    methods = relevant(record['original_methods'])
    unknowns = relevant(record['unknowns'])
    refs = {ref['source_id'] for item in [*affected, *methods, *unknowns] for ref in item.get('evidence', [])}
    # An unassigned source is common. Explicit target/method references scope
    # evidence to its users; adding an independent target preserves prior bindings.
    assigned = {ref['source_id'] for section in ('targets', 'original_methods', 'unknowns')
                for item in record[section] for ref in item.get('evidence', [])}
    sources = sorted((s for s in record['sources'] if s['id'] in refs or s['id'] not in assigned),
                     key=lambda source: source['id'])
    files = {s['path']: _digest(base, s['path'], cache) for s in sources if s.get('path')}
    context = ['selection-evidence-v2', record['original_request'], sorted(record['intents']),
               scenario, target['id'], role, affected, methods, unknowns, sources, files]
    canonical = json.dumps(context, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(canonical.encode('utf8')).hexdigest(), files, {s['id'] for s in sources}


def _verify_files(ident, proposal, query, files, sources, base, cache):
    # A proposal can introduce an unlisted file. Its identity must come from
    # the reviewed proposal, never from a fresh hash adopted on replay.
    pins = proposal.get('source_sha256', {})
    if not isinstance(pins, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                              for k, v in pins.items()):
        raise ValueError(f'{ident}: source_sha256 must map reviewed paths to SHA-256.')
    refs = [e['source'] for field in ('project_gaps', 'project_evidence') for e in query.get(field, []) if 'source' in e]
    refs.extend(s for route in query.get('external_routes', []) for s in route.get('evidence', []))
    refs.extend(sources)
    paths = set(files) | set(pins) | {s['path'] for s in refs if s.get('path')}
    observed = {}
    for path in sorted(paths):
        actual = _digest(base, path, cache)
        if actual is None:
            raise ValueError(f'{ident}: local evidence file does not exist: {path}')
        if pins.get(path, files.get(path)) != actual:
            raise ValueError(f'{ident}: review {path} and bind its current content in source_sha256.')
        observed[path] = actual
    return observed


def _role(value):
    if value not in ('solver', 'readout'):
        raise ValueError('Selection roles must be solver or readout.')
    return value


def _route_roles(rows):
    if not isinstance(rows, list):
        raise ValueError('route_roles must be a list.')
    roles = {}
    for row in rows:
        if (not isinstance(row, dict) or row.keys() - {'solver', 'model', 'version', 'role'}
                or not all(isinstance(row.get(k), str) and row[k].strip() for k in ('solver', 'model'))
                or row.get('version') is not None and not isinstance(row['version'], str)):
            raise ValueError('Each route role needs a solver, model, optional version, and role.')
        key = (row['solver'], row['model'], row.get('version'))
        if key in roles:
            raise ValueError('Duplicate route role declaration.')
        roles[key] = _role(row.get('role'))
    return roles


def _text_value(value):
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)


def _query(target, supplement):
    if not isinstance(supplement, dict):
        raise ValueError('benchmark must be a request object.')
    quantity = target['quantity']
    if supplement.get('target', quantity) != quantity:
        raise ValueError('The proposed benchmark target differs from the bound quantity.')
    conditions = target.get('conditions', {})
    merged = dict(conditions) if isinstance(conditions, dict) else {}
    extra = supplement.get('conditions', {})
    if not isinstance(extra, dict):
        raise ValueError('benchmark.conditions must be an object.')
    for key, value in extra.items():
        if key in merged and _text_value(value) != _text_value(merged[key]):
            raise ValueError(f'Proposed condition {key} differs from the bound target.')
        merged[key] = value
    tokens = {k: _text_value(v) for k, v in merged.items()
              if isinstance(v, (str, int, float)) and IDENTIFIER.fullmatch(k) and IDENTIFIER.fullmatch(_text_value(v))}
    return dict(supplement, target=quantity, conditions=tokens), merged


def _check_roles(answer, roles, conditions):
    """Check declared values even for conditions outside the catalogue token vocabulary."""
    found = set()
    for row in [*answer['routes'], *answer['gaps']]:
        key = (row['solver'], row['model'], row.get('version'))
        found.add(key)
        if key in roles:
            row['declared_role'] = roles[key]
        for field, declared in row.get('conditions', {}).items():
            allowed = declared if isinstance(declared, list) else [declared]
            if field in conditions and not any(_text_value(conditions[field]) == _text_value(v) for v in allowed):
                row.setdefault('condition_conflicts', {})[field] = {
                    'requested': conditions[field], 'declared': declared}
    if roles.keys() - found:
        raise ValueError('A route_roles entry does not identify a returned solver, model and version.')


def _route_key(row):
    return row['solver'], row['model'], row.get('version')


def _verdict(answer, role, readouts):
    eligible = [row for row in answer['routes']
                if row['status'] == 'candidate' and not row.get('condition_conflicts')]
    matched = [row for row in eligible if role and row.get('declared_role') == role]
    gaps = [gap for gap in answer['gaps'] if not gap.get('condition_conflicts')]
    for candidate in matched:
        if (any(candidate.get(k) for k in ('missing_inputs', 'missing_conditions', 'missing_mechanisms',
                                           'unreviewed_conditions', 'exclusions', 'custom_work'))
                or any(_route_key(gap) == _route_key(candidate) and gap.get('source') and gap.get('required_work')
                       for gap in gaps)):
            return True, '已给出有依据的候选及剩余工作，角色由客户声明。仍须核对工况、实际输入和科学适用性。'
    if role == 'readout' and any(
        option['method']['id'] in answer['readout_methods'] and option['method'].get('evidence')
        and (option.get('minimum_followup') or option['method'].get('limitations'))
        for option in readouts
    ):
        return True, '已有资料读法可供评估。还需核对实际数据、参照与方法适用性。'
    for gap in gaps:
        if (gap['category'] == 'implementation_gap' and gap.get('scope') and gap.get('claim')
                and gap.get('source', {}).get('locator') and gap.get('acceptance_checks')
                and (not role or gap.get('declared_role') == role)):
            return True, '已给出所查方案在声明范围内的具体不足。其他软件或工况仍可继续调研。'
    if matched:
        if any(c.get('scope') and c.get('readback') and c.get('required_inputs')
               and any(s.get('path') and s.get('locator') for s in c['sources']) for c in matched):
            return True, '项目方案已给出本地实现位置、适用范围、输入与读法。仍需核查文件、依赖和请求工况。'
        return False, '请说明该版本和模型在本题还缺什么，并给出相应依据。只列所需输入无法确定本题已具备哪些输入。'
    if any(row.get('condition_conflicts') for row in [*answer['routes'], *answer['gaps']]) and not eligible:
        return False, '已申报的方案与目标工况冲突。请检查冲突字段，并补充适用于该工况的依据。'
    if eligible or answer['readout_methods'] or answer['status'] == 'scoped_gap':
        return False, '请明确本目标要独立求解（solver）还是读已有数据（readout），并为相应具名方案申报匹配的角色。'
    return False, answer['message']


def review_selection(request, proposals, *, include_benchmark=False, base=Path('.'), handoff_sources=None):
    record = (record_requirements({}, request) if 'schema_version' in request or 'review' in request
              else record_requirements(request))
    ids = {t['id'] for t in record['targets']}
    scenario = dict(record['scenario'])
    roles = scenario.pop('selection_roles', {})
    if not isinstance(roles, dict) or roles.keys() - ids:
        raise ValueError('scenario.selection_roles must map requirement target IDs to roles.')
    if not isinstance(proposals, dict) or proposals.keys() - ids:
        raise ValueError('proposals must map existing requirement target IDs to supplements.')
    rows = []
    cache = {}
    for target in record['targets']:
        ident = target['id']
        role = _role(roles[ident]) if ident in roles else None
        binding, files, bound_ids = _binding(record, scenario, target, role, base, cache)
        row = dict(id=ident, quantity=target.get('quantity'), binding=binding, target=target, evidence_files=files)
        proposal = proposals.get(ident, {})
        if ident in proposals and (
                not isinstance(proposal, dict) or proposal.keys() - {'binding', 'benchmark', 'requested_role', 'route_roles', 'source_sha256'}
                or proposal.get('binding') != binding or 'benchmark' not in proposal):
            raise ValueError(f'{ident} needs the current target binding and a benchmark request.')
        if 'requested_role' in proposal:
            proposed = _role(proposal['requested_role'])
            if role and role != proposed:
                raise ValueError(f'{ident} requested_role differs from the requirement.')
            role = proposed
        if f'targets.{ident}.quantity' in record['review']['missing_fields']:
            row.update(answered=False, selection_answer=None, reason='需求缺少用于对标的目标物理量。')
        else:
            query, conditions = _query(target, proposal.get('benchmark', {}))
            result = benchmark(query)
            if include_benchmark:
                row['benchmark'] = result
            answer = result['selection_answer']
            _check_roles(answer, _route_roles(proposal.get('route_roles', [])), conditions)
            readouts = result.get('readout_options', [])
            answered, reason = _verdict(answer, role, readouts)
            row.update(requested_role=role, benchmark_status=result['status'], selection_answer=answer,
                       queried_conditions=query['conditions'], answered=answered, reason=reason)
            if readouts:
                row['readout_options'] = readouts
        if ident in proposals:
            action_sources = (handoff_sources or {}).get(ident, [])
            if any(s['id'] not in bound_ids for s in action_sources):
                raise ValueError(f'{ident}: cite the handoff source in this target evidence before binding.')
            # Missing quantities have no applicable benchmark. Local handoff
            # sources must still be checked when reading an existing result.
            supplement = proposal['benchmark'] if row['selection_answer'] is not None else {}
            row['evidence_files'] = _verify_files(ident, proposal, supplement, files, action_sources, base, cache)
        rows.append(row)
    missing = [row['id'] for row in rows if not row['answered']]
    return dict(schema_version=1, targets=rows, missing_target_ids=missing, all_targets_answered=bool(rows) and not missing,
                execution_authorized=False, requested_target_validated=False)
