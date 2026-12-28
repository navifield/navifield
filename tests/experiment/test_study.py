"""End-to-end NumPy study on synthetic fields. Never require the historical archive."""
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys

import pytest

np = pytest.importorskip('numpy')

from navifield.experiment import (Observation, PodGP, Policy, capture_dataset, fit_study, make_cases,
                                  predict, score_study)
from navifield.surrogate import Problem, from_bundle


P = Problem({'load': 'N'}, {'x': 'm', 'y': 'm'}, ((0., 2.), (0., .3, .6)), {'u': 'm', 'v': 'm'},
            'Manufactured two-channel field', {'load': (0., 12.)})
ROWS = make_cases(P, train=[[i] for i in range(11)], validation=[[2.1]], test=[[1.5], [3.5]])
POLICY = Policy(4, 2, 7, ('balanced',), seed=42)


def observe(case):
    force = case.parameters['load']
    y = np.arange(6).reshape(P.shape)*np.sin(force)
    return Observation(case, P, {'u': y, 'v': 2*y}, {'balanced': True},
                       dict(version='fixture', run_id=case.id, sha256='1'*64))


def test_sequential_decisions_ignore_unqueried_labels_and_fixed_budget_validation(tmp_path):
    runs = []
    for name in ('original', 'poison'):
        seen = []
        def acquire(case):
            assert case.split != 'test'
            assert case.id not in seen
            seen.append(case.id)
            o = observe(case)
            if name == 'poison' and case.split == 'validation':
                o.fields['u'] += 1e8
            return o
        dest = tmp_path/name
        pin = fit_study(P, ROWS, POLICY, acquire, dest)
        frozen = json.loads((dest/'freeze.json').read_bytes())
        assert len(seen) == 8
        assert [h['count'] for h in frozen['history']] == [4, 6, 7]
        assert len(set(frozen['train_ids'])) == 7
        assert set(frozen['train_ids'] + frozen['validation_ids']) == set(seen)
        assert not (dest/'reference.npz').exists()

        def evaluate(case):
            assert case.split == 'test' and (dest/'freeze.json').is_file()
            o = observe(case)
            if name == 'poison':
                o.fields['v'] += 1e7
            return o
        ds, pred = score_study(dest, pin, evaluate)
        assert len(ds.samples) == 10 and pred.shape == (2, 2, 3, 2)
        with pytest.raises(ValueError, match='already attempted'):
            score_study(dest, pin, evaluate)
        runs.append((frozen, json.loads((dest/'report.json').read_bytes())))
    (a, sa), (b, sb) = runs
    for key in ('model', 'train_ids', 'predictions'):
        assert a[key] == b[key]
    assert a['history'][-1]['validation_max_rmse'] < b['history'][-1]['validation_max_rmse']
    assert sa['test_max_rmse'] < sb['test_max_rmse']


def test_stopping_and_named_prediction(tmp_path):
    out = tmp_path/'study'
    pin = fit_study(P, ROWS, replace(POLICY, tolerance=1e5), observe, out)
    freeze = json.loads((out/'freeze.json').read_bytes())
    assert len(freeze['train_ids']) == 4 and freeze['validation_met']
    assert predict(out, pin, {'load': 4.}, units=P.parameters)['v'].shape == P.shape
    for kwargs in (dict(units={'load': 'lbf'}), dict(units=P.parameters, feasible=lambda x: 'False'),
                   dict(units=P.parameters, feasible=lambda x: False)):
        with pytest.raises(ValueError):
            predict(out, pin, {'load': 4.}, **kwargs)
    for bad in ({}, {'load': 11.}, {'load': True}):
        with pytest.raises(ValueError):
            predict(out, pin, bad, units=P.parameters)


@pytest.mark.parametrize('change', ['case', 'group', 'echo', 'grid', 'units', 'nan', 'no-receipt', 'no-quality'])
def test_bad_callback_stops_and_logs_failure(tmp_path, change):
    names = ['balanced']
    options = Policy(3, 2, 6, names)
    names.clear()

    def broken(case):
        o = observe(case)
        if change == 'case':
            return replace(o, case=replace(case, id='other'))
        if change == 'group':
            return replace(o, case=replace(case, group=(False,)))
        if change == 'echo':
            return replace(o, case=replace(case, parameters={'load': False}))
        if change == 'grid':
            return replace(o, fields={'u': np.ones((5, 6))})
        if change == 'units':
            return replace(o, problem=replace(P, fields={'u': 'mm', 'v': 'm'}))
        if change == 'nan':
            o.fields['u'][0, 0] = np.nan
            return o
        return replace(o, **({'source': {}} if change == 'no-receipt' else {'checks': {}}))

    out = tmp_path/'run'
    with pytest.raises(ValueError):
        fit_study(P, ROWS, options, broken, out)
    calls = [json.loads(s) for s in (out/'calls.jsonl').read_bytes().splitlines()]
    assert any(c['accepted'] is False for c in calls) and not (out/'freeze.json').exists()


@pytest.mark.parametrize('changes', [dict(id=' trailing '), dict(group=(0.,)),
                                     dict(parameters={'load': 1.}), dict(parameters={'load': 11.}),
                                     dict(parameters={'load': 30.}), dict(parameters={})])
def test_design_rejected_before_solver(tmp_path, changes):
    bad = ROWS[:-1] + (replace(ROWS[-1], **changes),)
    with pytest.raises(ValueError):
        fit_study(P, bad, POLICY, lambda r: pytest.fail('solver ran'), tmp_path/'bad')


def test_resource_limit_and_required_physics(tmp_path):
    p = replace(P, coordinates=(np.arange(200.), np.arange(500.)))
    with pytest.raises(ValueError, match='working space'):
        fit_study(p, ROWS, replace(POLICY, max_array_mib=1), observe, tmp_path/'large')
    physics = replace(POLICY, strategy='physics')
    with pytest.raises(ValueError, match='callback'):
        fit_study(P, ROWS, physics, observe, tmp_path/'missing')
    with pytest.raises(ValueError, match='residual per candidate'):
        fit_study(P, ROWS, physics, observe, tmp_path/'bad', residual=lambda x, y: -np.ones(len(x)))


@pytest.mark.parametrize('file', ['freeze.json', 'development.npz', 'predictions.npz',
                                  'plan.json', 'calls.jsonl', 'pod.npz'])
def test_refuse_tampering_before_scoring(tmp_path, file):
    dest = tmp_path/'study'
    pin = fit_study(P, ROWS, POLICY, observe, dest)
    raw = (dest/file).read_bytes()
    (dest/file).write_bytes(b'!' + raw[1:])
    with pytest.raises(ValueError):
        score_study(dest, pin, lambda c: pytest.fail('test queried'))


@pytest.mark.parametrize('eps', [1e-8, 1e-5, 1e-3])
def test_ill_conditioned_trend(eps):
    model = PodGP.fit([[0, 0], [.5, .5 + eps], [1, 1]], [0, .25, 1])
    assert abs(model.predict([[.5, .45]]).item()) < 1.


def test_multifield_roundtrip_separate_physical_group(tmp_path):
    rows = [replace(c, group=(i+1., i*2.)) for i, c in enumerate(ROWS)]
    study, folder = tmp_path/'study', tmp_path/'bundles'
    pin = fit_study(P, rows, POLICY, observe, study)
    ds, _ = score_study(study, pin, observe)
    bundles = capture_dataset(ds, folder, identity='test', version='1',
                              citation='fixture', evidence_class='synthetic')
    assert list(bundles) == ['u', 'v']
    plan = json.loads((folder/'pins.json').read_bytes())
    for k, info in bundles.items():
        fields = replace(P, fields={k: 'm'})
        rebuilt = from_bundle(folder/'project', folder/info['file'], info['sha256'], fields, plan['split'])
        assert rebuilt.inventory() == ds.inventory()
        assert rebuilt.provenance['evidence_class'] == 'synthetic'


def test_no_neural_or_scipy_import():
    code = """
import sys
sys.modules.update(torch=None, scipy=None, sklearn=None)
from navifield.experiment import PodGP, design
from examples.surrogates import plate_study
x = design([(1,2)], 10)
assert PodGP.fit(x, x).predict(x).shape == (10, 1)
"""
    subprocess.run([sys.executable, '-B', '-c', code], check=True, cwd=Path(__file__).resolve().parents[2])
