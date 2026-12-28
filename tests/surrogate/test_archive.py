"""Cross the actual Open capture and sample interfaces, including independent reference columns."""
import csv
import hashlib

import pytest

np = pytest.importorskip('numpy')
torch = pytest.importorskip('torch')

from surrogates.manufactured import Heat, archive
from navifield.project import init_project
from navifield.run_evidence_sources import capture
from navifield.sample_bundle import export_bundle
from navifield.surrogate import Config, Physics, Problem, from_bundle, load_model, train


@pytest.fixture(autouse=True, scope='module')
def cpu_threads():
    before = torch.get_num_threads()
    torch.set_num_threads(1)
    yield
    torch.set_num_threads(before)


def _capture(folder, offset, fault=None):
    project = folder/'project'
    init_project(project)
    p = Problem(parameters={'p':'W'}, axes={'x':'m', 't':'s'}, fields={'u':'K'},
                inputs={'forcing':'W/m'}, coordinates=((0., .5, 1.), (0., 1., 2., 3.)),
                scope='Synthetic grid with separate reference column')
    meta = dict(dataset_id='tiny', source_version='synthetic-v1',
                source_kind='external_simulation', citation='Synthetic fixture', scope=p.scope,
                features=['p', 'x', 't', 'forcing'], target='u', reference='obs',
                units={**p.parameters, **p.axes, **p.inputs, **p.fields, 'obs':'K'}, group_by=['p'])
    table = project/'content'/'grid.csv'
    with table.open('x', newline='') as f:
        writer = csv.writer(f)
        writer.writerow([*meta['features'], 'u', 'obs'])
        for k in (1., 5., 2., 3.):
            for x in p.coordinates[0]:
                for t in p.coordinates[1]:
                    if fault == 'missing' and (k, x, t) == (2., 1., 0.):
                        continue
                    u = 300 + k + x + 2*t
                    forcing = u if fault == 'copy' else 2*k + t - x
                    writer.writerow([k, x, t, forcing, u, u+offset])
                    if fault == 'duplicate' and x==t==0:
                        writer.writerow([k, x, t, forcing+1, u, u+offset])
    receipt = capture(project, dict(producer=dict(program='fixture', version='1', origin='external'),
                      conditions=dict(sample_spec=meta), input_versions={'formula':'synthetic-1'},
                      files=[{'role':'sample_table', 'path':'content/grid.csv',
                              'sha256':hashlib.sha256(table.read_bytes()).hexdigest()}]))
    item = receipt['files'][0]
    bundle = folder/'samples.json'
    export_bundle(project, receipt['run_id'], dict(meta, csv_path=item['path'], csv_sha256=item['sha256']), bundle)
    return from_bundle(project, bundle, hashlib.sha256(bundle.read_bytes()).hexdigest(), p,
                       {'train':[(1,), (5,)], 'validation':[(2,)], 'test':[(3,)]})


@pytest.mark.parametrize('fault', ['missing','duplicate','copy'])
def test_bad_csv_grid(tmp_path, fault):
    with pytest.raises(ValueError, match='Incomplete grid|Duplicate cell|duplicates training label'):
        _capture(tmp_path, 1, fault)


def test_reference_never_in_features(tmp_path):
    a = _capture(tmp_path/'first', 1)
    b = _capture(tmp_path/'second', 10000)
    cfg = Config('fno', steps=2, modes=(1,2), width=4, depth=1, seed=3)
    first = train(a, Physics(), cfg, tmp_path/'model-a')
    second = train(b, Physics(), cfg, tmp_path/'model-b')
    assert a.provenance['bundle_sha256'] != b.provenance['bundle_sha256']
    assert set(first.scales) == {'p','forcing','u'}
    assert first.scales == second.scales and first.history == second.history
    for v, w in zip(first.net.parameters(), second.net.parameters()):
        assert torch.equal(v,w)
    with pytest.raises(ValueError, match='provenance'):
        first.evaluate(b)


def test_archived_plan_and_best_checkpoint(tmp_path):
    case = Heat()
    project, bundle, pin = archive(tmp_path/'heat', case)
    plan = case.groups()
    plan['train'][1], plan['test'][0] = plan['test'][0], plan['train'][1]
    with pytest.raises(ValueError, match='group plan'):
        from_bundle(project, bundle, pin, case.problem(), plan)
    ds = from_bundle(project, bundle, pin, case.problem(), case.groups())
    cfg = Config('fno', steps=20, lr=.055, width=10, depth=2, modes=(2,2),
                 seed=843, batch_size=5, validate_every=1)
    model = train(ds, case, cfg, tmp_path/'model')
    loaded = load_model(tmp_path/'model', case, expected_sha256=model.manifest_sha256)
    best = min(model.history, key=lambda h: h['validation_mse'])
    assert best['step'] == loaded.metadata['selected_step']
    assert best['step'] < cfg.steps
    validation = ds.partition('validation')
    with torch.no_grad():
        _, pred = loaded.forward([(s.parameters, s.inputs) for s in validation])
        actual = loaded.error(pred, loaded.labels(validation)).item()
    assert actual == pytest.approx(best['validation_mse'], rel=1e-6)
