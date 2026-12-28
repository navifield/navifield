"""Verify actual generated samples, acquisition history and post-freeze calls."""
import hashlib
import json

import pytest

np = pytest.importorskip('numpy')

from surrogates import plate_study as plate
from navifield.experiment import predict
from navifield.surrogate import Problem, from_bundle


def test_plate_study(tmp_path):
    output = tmp_path / 'plate'
    result = plate.run(output)
    study, archive = output / 'study', output / 'archive'
    report = result['study']
    assert [report[f'{role}_count'] for role in ('training', 'validation', 'test')] == [20, 5, 6]
    assert report['total_calls'] == 31 and report['units'] == 'K'
    assert np.isfinite(report['test_max_rmse'])
    freeze = (study / 'freeze.json').read_bytes()
    assert hashlib.sha256(freeze).hexdigest() == report['freeze_sha256']
    history = json.loads(freeze)['history']
    assert [step['count'] for step in history] == [12, 16, 20]
    for step in history[1:]:
        for key in ('uncertainty', 'residual'):
            assert len(step[key]) == 36 and max(step[key]) > 0

    log = (study / 'calls.jsonl').read_bytes()
    cutoff = json.loads(freeze)['calls_bytes']
    before = [json.loads(line) for line in log[:cutoff].splitlines()]
    after = [json.loads(line) for line in log[cutoff:].splitlines()]
    assert {c['split'] for c in before} == {'train', 'validation'}
    assert [c['id'] for c in after] == json.loads(freeze)['test_ids']
    assert len(before) == 25 and len(after) == 6
    for call in before + after:
        assert call['accepted'] and all(call['checks'].values())
        assert call['source']['max_residual_W_m3'] < 5e-7
        assert call['source']['max_edge_error_K'] == 0.

    pins = json.loads((archive / 'pins.json').read_bytes())
    assert pins['dataset_sha256'] == report['dataset_sha256']
    pin = result['bundles']['temperature']
    recovered = from_bundle(archive / 'project', archive / pin['file'], pin['sha256'],
                            Problem.restore(pins['problem']), pins['split'])
    assert recovered.provenance['evidence_class'] == pins['evidence_class'] == 'synthetic'
    assert [r.id for r in recovered.partition('test')] == json.loads(freeze)['test_ids']
    assert recovered.problem.shape == (11, 8)
    assert len({s.group for s in recovered.samples}) == 31
    assert recovered.problem.fields == {'temperature': 'K'}
    with np.load(study / 'predictions.npz', allow_pickle=False) as data:
        for i, sample in enumerate(recovered.partition('test')):
            field = sample.fields['temperature']
            assert field.max() > 300 and field.min() == 300
            k, x0 = sample.group
            assert np.max(np.abs(plate.defect(k, x0, field))) < 5e-7
            check = predict(study, report['freeze_sha256'], sample.parameters, units=recovered.problem.parameters)
            np.testing.assert_allclose(check['temperature'], data['test'][i, ..., 0], atol=1e-9, rtol=0)


def test_faulty_plate_is_rejected(monkeypatch, tmp_path):
    output = tmp_path / 'rejected'
    monkeypatch.setattr(plate, 'solve', lambda k, x0: np.full(plate.PROBLEM.shape, 300.))
    with pytest.raises(ValueError, match='quality checks'):
        plate.run(output)
    record = json.loads((output / 'study' / 'calls.jsonl').read_bytes())
    assert record['checks']['edges'] and not record['checks']['equation']
    assert not record['accepted'] and not (output / 'study' / 'freeze.json').exists()
