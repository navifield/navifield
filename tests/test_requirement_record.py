import json

import pytest

from navifield.local_cli import main
from navifield.requirement_record import record_requirements


def test_sources_and_updates_survive_portable_cli_roundtrip(tmp_path, capsys):
    raw = 'Can I compare the published resonance frequency to my measurement?'
    request = {
        'original_request': raw, 'intents': ['selection', 'interpretation'],
        'scenario': {'description': 'Modal frequency on a clamped specimen'},
        'sources': [{'id': 'paper', 'doi': '10.1234/example', 'locator': 'p. 3, section 2'}],
        'targets': [{'id': 'g1', 'object': 'specimen', 'quantity': 'first_natural_frequency',
                     'definition': 'First flexural eigenfrequency', 'unit': 'Hz', 'time': 'linear modal',
                     'region': 'specimen', 'comparison': 'measurement under the same constraint'}],
        'original_methods': [
            {'id': 'm1', 'category': 'numerics', 'description': 'Linear eigenvalue analysis',
             'disclosure': 'disclosed', 'evidence': [{'source_id': 'paper'}]},
            {'id': 'm2', 'category': 'boundary', 'description': 'Fixture stiffness is absent',
             'disclosure': 'undisclosed'}],
        'unknowns': [{'id': 'u1', 'field': 'fixture', 'question': 'What is the fixture stiffness?',
                      'impact': 'Affects the modal comparison', 'target_ids': ['g1']}],
    }
    incoming = tmp_path / 'request.json'
    record = tmp_path / 'project' / 'record.json'
    incoming.write_text(json.dumps(request), encoding='utf-8')
    assert main(['assess', 'requirements', str(incoming), '--output', str(record)]) == 0
    initial = json.loads(capsys.readouterr().out)
    assert initial['review']['next_action'] == 'clarify_route_changing_unknowns'
    assert initial['review']['blocking_unknowns'] == ['u1']
    update = {'targets': [{'id': 'g1', 'acceptance': 'Compare at equal constraint'}],
              'unknowns': [{'id': 'u1', 'status': 'resolved', 'resolution': 'Manufacturer supplies stiffness'}],
              'notes': ['The customer sent fixture data.']}
    incoming.write_text(json.dumps(update), encoding='utf-8')
    assert main(['assess', 'requirements', str(incoming), '--existing', str(record), '--output', str(record)]) == 0
    final = json.loads(capsys.readouterr().out)
    assert final == json.loads(record.read_text(encoding='utf-8'))
    assert final['original_request'] == raw
    assert final['original_methods'] == initial['original_methods']
    assert final['targets'][0]['quantity'] == 'first_natural_frequency'
    assert final['targets'][0]['acceptance'] == 'Compare at equal constraint'
    assert final['review'] == {'missing_fields': [], 'blocking_unknowns': [],
                               'next_action': 'research_or_review', 'execution_authorized': False}


@pytest.mark.parametrize('disclosure', ['disclosed', 'inferred'])
def test_disclosure_requires_specific_source(disclosure):
    with pytest.raises(ValueError, match='requires evidence'):
        record_requirements({'original_request': 'Read this excerpt', 'original_methods': [
            {'id': 'm', 'category': 'boundary', 'description': 'Periodic condition',
             'disclosure': disclosure, 'evidence': []}]})


def test_inference_is_explicit_and_source_is_local():
    record = record_requirements({
        'original_request': 'Can we tell what averaging was used?',
        'sources': [{'id': 's', 'path': 'method-note.txt'}],
        'original_methods': [{'id': 'm', 'category': 'readout', 'description': 'Possibly time averaged',
                              'disclosure': 'inferred', 'rationale': 'The legend uses an overbar.',
                              'evidence': [{'source_id': 's', 'locator': 'figure caption'}]}],
    })
    assert record['original_methods'][0]['disclosure'] == 'inferred'
    assert record['review']['next_action'] == 'clarify_route_changing_unknowns'


def test_rejects_cycles_and_rewriting_the_original():
    with pytest.raises(ValueError, match='cycle'):
        record_requirements({'original_request': 'Two outputs', 'targets': [
            {'id': 'g1', 'depends_on': ['g2']}, {'id': 'g2', 'depends_on': ['g1']}]})
    record = record_requirements({'original_request': 'Original request'})
    with pytest.raises(ValueError, match='fixed'):
        record_requirements({'original_request': 'Following up'}, record)


def test_trial_never_grants_execution():
    result = record_requirements({'original_request': 'Please try the defined frequency check in my project',
                                  'intents': ['trial'], 'targets': [{'id': 'g1', 'quantity': 'frequency'}]})
    assert result['review']['next_action'] == 'prepare_plan_for_user_confirmation'
    assert not result['review']['execution_authorized']


def test_cli_rejects_malformed_assessment_file(tmp_path, capsys):
    incoming = tmp_path / 'request.json'
    incoming.write_text('[]', encoding='utf-8')
    assert main(['assess', 'interface', str(incoming)]) == 2
    assert json.loads(capsys.readouterr().out)['status'] == 'invalid_input'
