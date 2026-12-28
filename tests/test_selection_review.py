import json
from copy import deepcopy

import pytest

from navifield import selection_review
from navifield.local_cli import main
from navifield.requirement_record import record_requirements


EXAMPLE = {
    'original_request': 'Choose how to obtain the settling time for two suspensions.',
    'scenario': {'description': 'Settling experiment', 'selection_roles': {'heavy': 'solver'}},
    'intents': ['selection', 'reproduction'],
    'targets': [
        {'id': 'light', 'quantity': 'settling_time', 'object': 'suspension', 'definition': 'Time to settle',
         'region': 'bulk', 'unit': 's', 'time': 'after injection', 'conditions': {'loading': 1}},
        {'id': 'heavy', 'quantity': 'settling_time', 'object': 'suspension', 'definition': 'Time to settle',
         'region': 'bulk', 'unit': 's', 'time': 'after injection', 'conditions': {'loading': 2, 'medium': '稀油 混合物'}},
    ],
}
ROUTE = {'solver': 'Bench Solver', 'model': 'settling', 'version': '2.0'}


@pytest.fixture
def bench(monkeypatch):
    calls = []

    def assess(query):
        calls.append(deepcopy(query))
        answer = {'routes': [], 'gaps': [], 'readout_methods': [], 'leads': [],
                  'status': 'needs_selection', 'message': 'Identify a suitable route.'}
        readouts = []
        if query.get('external_routes'):
            answer.update(routes=[dict(ROUTE, status='candidate', conditions=r.get('conditions', {}),
                                       required_inputs=['volume'], missing_inputs=r.get('missing_inputs', []))
                                  for r in query['external_routes']], status='candidates_to_review')
        if query.get('project_gaps'):
            gap_solver = query['project_gaps'][0].get('solver', ROUTE['solver'])
            answer.update(gaps=[dict({**ROUTE, 'solver': gap_solver}, category='implementation_gap',
                          scope='only the inspected example', claim='Omits settling coupling',
                          source={'href': 'https://example.org/src', 'locator': 'README §2'},
                          required_work='Check particle coupling',
                          acceptance_checks=['Compare mechanism with the case'], conditions={})])
            if not answer['routes']:
                answer['status'] = 'scoped_gap'
        elif query.get('related_quantities'):
            answer.update(status='leads_to_review', leads=[{'solver': 'Unverified lead'}])
        elif query.get('inputs'):
            answer.update(status='readout_to_review', readout_methods=['analyse_existing_profile'])
            readouts = [{'method': {'id': 'analyse_existing_profile', 'evidence': ['manual'],
                                    'limitations': ['requires synchronized profiles']}}]
        return {'status': 'pending_verification', 'selection_answer': answer, 'readout_options': readouts}

    monkeypatch.setattr(selection_review, 'benchmark', assess)
    return calls


def candidate(binding, role='solver', **query):
    return {'binding': binding, 'benchmark': {'external_routes': [{'missing_inputs': ['volume']}], **query},
            'route_roles': [dict(ROUTE, role=role)]}


def test_same_quantity_portable_records_and_partial_answers(bench):
    first = selection_review.review_selection(EXAMPLE, {})
    assert first['missing_target_ids'] == ['light', 'heavy']
    light, heavy = first['targets']
    assert light['binding'] != heavy['binding']
    assert bench == [{'target': 'settling_time', 'conditions': {'loading': '1'}},
                     {'target': 'settling_time', 'conditions': {'loading': '2'}}]
    portable = record_requirements(EXAMPLE)
    portable['review'] = {'execution_authorized': True}
    partial = selection_review.review_selection(portable, {'heavy': candidate(heavy['binding'])})
    assert partial['missing_target_ids'] == ['light']
    assert partial['targets'][1]['target']['conditions'] == EXAMPLE['targets'][1]['conditions']
    assert partial['targets'][1]['binding'] == heavy['binding']
    assert partial['requested_target_validated'] is partial['execution_authorized'] is False


@pytest.mark.parametrize('change', ['definition', 'conditions', 'object', 'scenario', 'intents', 'original_request'])
def test_target_and_study_edits_invalidate_previously_bound_answers(bench, change):
    old = selection_review.review_selection(EXAMPLE, {})['targets'][1]['binding']
    edited = deepcopy(EXAMPLE)
    if change in ('definition', 'conditions', 'object'):
        edited['targets'][1][change] = {'loading': 3} if change == 'conditions' else 'other'
    elif change == 'scenario':
        edited['scenario']['description'] = 'another object'
    else:
        edited[change] = ['interpretation'] if change == 'intents' else 'other question'
    with pytest.raises(ValueError, match='binding'):
        selection_review.review_selection(edited, {'heavy': candidate(old)})


def test_different_id_quantity_or_condition_cannot_be_substituted(bench):
    light, heavy = selection_review.review_selection(EXAMPLE, {})['targets']
    for proposal, match in [
        ({'new': candidate(heavy['binding'])}, 'target IDs'),
        ({'heavy': candidate(light['binding'])}, 'binding'),
        ({'heavy': candidate(heavy['binding'], target='mean_speed')}, 'quantity'),
        ({'heavy': candidate(heavy['binding'], conditions={'loading': '3'})}, 'condition loading'),
        ({'heavy': candidate(heavy['binding'], conditions={'medium': 'water'})}, 'condition medium'),
        ({'heavy': {**candidate(heavy['binding']), 'requested_role': 'readout'}}, 'requested_role'),
    ]:
        with pytest.raises(ValueError, match=match):
            selection_review.review_selection(EXAMPLE, proposal)
    proposal = candidate(heavy['binding'], external_routes=[{'conditions': {'medium': '其他 油品'}}])
    row = selection_review.review_selection(EXAMPLE, {'heavy': proposal})['targets'][1]
    assert not row['answered']
    assert row['selection_answer']['routes'][0]['condition_conflicts']['medium']['requested'] == '稀油 混合物'


def test_incomplete_inputs_readback_and_unreviewed_roles_cannot_answer_solver_selection(bench):
    binding = selection_review.review_selection(EXAMPLE, {})['targets'][1]['binding']
    for query in [{'related_quantities': ['fall_time']}, {'external_evidence': [{'href': 'https://example.org/doc'}]},
                  {'inputs': ['old_data']}, {'external_routes': [{}]}]:
        row = selection_review.review_selection(EXAMPLE, {'heavy': {'binding': binding, 'benchmark': query}})['targets'][1]
        assert not row['answered']
    assert not selection_review.review_selection(EXAMPLE, {'heavy': candidate(binding, 'readout')})['targets'][1]['answered']
    with pytest.raises(ValueError, match='identify a returned solver'):
        wrong = candidate(binding)
        wrong['route_roles'][0]['version'] = '1.9'
        selection_review.review_selection(EXAMPLE, {'heavy': wrong})


def test_required_inputs_alone_and_another_routes_gap_do_not_close_the_answer(bench):
    binding = selection_review.review_selection(EXAMPLE, {})['targets'][1]['binding']
    proposal = candidate(binding, external_routes=[{}])
    assert not selection_review.review_selection(EXAMPLE, {'heavy': proposal})['targets'][1]['answered']
    proposal['benchmark']['project_gaps'] = [{'solver': 'Different solver'}]
    assert not selection_review.review_selection(EXAMPLE, {'heavy': proposal})['targets'][1]['answered']
    proposal['benchmark']['project_gaps'] = [{}]
    assert selection_review.review_selection(EXAMPLE, {'heavy': proposal})['targets'][1]['answered']


def test_cli_emits_report_on_incomplete_and_accepts_a_scoped_exclusion(tmp_path, capsys, bench):
    req, proposals, output = (tmp_path/name for name in ('req.json', 'proposals.json', 'out.json'))
    req.write_text(json.dumps(EXAMPLE), encoding='utf8')
    args = ['assess', 'selection', str(req), '--output', str(output)]
    assert main(args) == 0
    first = json.loads(capsys.readouterr().out)
    assert main([*args, '--require-answer']) == 1
    assert json.loads(capsys.readouterr().out) == first == json.loads(output.read_text('utf8'))
    light, heavy = first['targets']
    additions = {
        'light': {'binding': light['binding'], 'requested_role': 'readout', 'benchmark': {'inputs': ['old_data']}},
        'heavy': {'binding': heavy['binding'], 'benchmark': {'project_gaps': [{}]},
                  'route_roles': [dict(ROUTE, role='solver')]},
    }
    proposals.write_text(json.dumps(additions), encoding='utf8')
    assert main([*args, '--require-answer', '--proposals', str(proposals)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['all_targets_answered'] and not result['execution_authorized']
    assert result['targets'][1]['selection_answer']['status'] == 'scoped_gap'
    additions['heavy']['binding'] = 'stale'
    proposals.write_text(json.dumps(additions), encoding='utf8')
    assert main([*args, '--require-answer', '--proposals', str(proposals)]) == 2
    assert json.loads(capsys.readouterr().out)['status'] == 'invalid_input'


def test_clarifiable_requirements_and_empty_targets(bench):
    blank = {'original_request': 'Choose a solver.', 'targets': [{'id': 'g'}]}
    result = selection_review.review_selection(blank, {})
    assert result['missing_target_ids'] == ['g'] and bench == []
    assert not selection_review.review_selection({'original_request': 'Choose a solver.'}, {})['all_targets_answered']
