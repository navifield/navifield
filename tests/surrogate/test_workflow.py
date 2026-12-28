"""Small regressions for physical losses, provenance, group isolation and persistence."""
from dataclasses import replace
import json

import pytest

np = pytest.importorskip('numpy')
torch = pytest.importorskip('torch')

from navifield.surrogate import Config, Dataset, Physics, Problem, Sample, load_model, train
from navifield.surrogate.runtime import fit_scales
from navifield.surrogate.workflow import _step, Model


@pytest.fixture(autouse=True, scope='module')
def cpu_threads():
    before = torch.get_num_threads()
    torch.set_num_threads(1)
    yield
    torch.set_num_threads(before)


def dataset(spatial=False):
    p = Problem(parameters={'load': 'N'}, axes={'x': 'm', 'z': 'm'},
                coordinates=((0., .5, 1., 1.5), (0., 1., 2., 3., 4.)), fields={'u': 'm'},
                scope='synthetic fixed grid test', inputs={'force': 'Pa'} if spatial else {})
    x, z = np.meshgrid(*p.coordinates, indexing='ij')
    rows = [Sample(str(i), (v,), part, {'load': v}, {'u': v*(x+z)+2},
                   {'force': v+x-z} if spatial else {})
            for i, (v, part) in enumerate([(1, 'train'), (4, 'train'), (3, 'validation'), (2, 'test')])]
    return Dataset(p, rows, {'evidence': 'synthetic'})


def config(kind='fno', **kwargs):
    return replace(Config(kind=kind, steps=4, batch_size=2, modes=(2, 2), width=6, depth=2,
                          validate_every=1, equation_weight=float(kind!='fno')), **kwargs)


class FixedEdge(Physics):
    identity = 'test-hard-edge/1'

    def validate(self, problem):
        if problem.fields != {'u': 'm'}:
            raise ValueError('unsupported field')

    def decode(self, ctx, raw, physical):
        return physical * ctx.coords[..., :1]

    def equation(self, ctx, y):
        return y[:, 1:] - ctx.parameters['load'][..., None]

    def boundary(self, ctx, y):
        return y[:, 0]


@pytest.mark.parametrize('kind', ['pinn', 'pino'])
def test_hard_edge_zero_is_not_a_broken_path(tmp_path, kind):
    ds = dataset()
    fit = train(ds, FixedEdge(), config(kind, boundary_weight=1.), tmp_path/'fit')
    checks = fit.metadata['gradient_checks']
    assert checks['boundary/boundary'] == dict(first_norm=0., first_nonzero_norm=None,
                                               exact_batches=4, nonzero_batches=0,
                                               zero_gradient_checks={'off_manifold':4})
    assert checks['equation/equation']['first_nonzero_norm'] > 0
    assert np.count_nonzero(fit.predict({'load': 2}, units={'load':'N'})['u'][0]) == 0


def test_first_zero_then_active_and_then_disconnected():
    class Mixed(FixedEdge):
        def boundary(self, ctx, y):
            return y[:, 0] if ctx.parameters['load'].max() < 2 else y[:, -1]

    ds = dataset()
    rows = ds.partition('train')
    fit = Model(ds.problem, Mixed(), config('pino', boundary_weight=1.),
                fit_scales(ds.problem, rows, True))
    seen = {}
    _step(fit, [rows[0]], seen)
    _step(fit, [rows[1]], seen)
    b = seen['boundary/boundary']
    assert b['first_norm'] == 0 and b['first_nonzero_norm'] > 0
    assert b['exact_batches'] == b['nonzero_batches'] == 1
    fit.physics.boundary = lambda ctx, y: y[:, -1].detach()
    with pytest.raises(ValueError, match='detached'):
        _step(fit, [rows[1]], seen)


@pytest.mark.parametrize('hook', ['boundary', 'equation'])
@pytest.mark.parametrize('bad', [
    lambda c,y: y.detach() + 2.,
    lambda c,y: y*0 + 1.,
    lambda c,y: y*0,
    lambda c,y: y.detach()+0*y,
    lambda c,y: y[:, 0].detach()+0*y[:, 0],
    lambda c,y: torch.ones_like(y, requires_grad=True),
    lambda c,y: c.coords[..., 0],
    lambda c,y: {},
    lambda c,y: y[:, :0],
    lambda c,y: y * float('nan'),
])
def test_broken_hooks_are_not_masked_by_another_loss(tmp_path, hook, bad):
    phys = FixedEdge()
    setattr(phys, hook, bad)
    with pytest.raises(ValueError):
        train(dataset(), phys, config('pinn', boundary_weight=.1), tmp_path/'bad')
    assert not (tmp_path/'bad'/'manifest.json').exists()


@pytest.mark.parametrize('kind', ['pinn', 'pino'])
@pytest.mark.parametrize('case,reason', [('stationary', 'off_manifold'), ('cancel', 'residual_jacobian')])
def test_nonzero_residual_with_zero_gradient_is_valid(kind, case, reason):
    ds = dataset()
    rows = ds.partition('train')
    physics = FixedEdge()
    fit = Model(ds.problem, physics, config(kind), fit_scales(ds.problem, rows, True))
    # A fixed reference equal to the initial output gives d=0. The scalar
    # objectives (1+d²)² and ((d+1)²+(d-1)²)/2 both have zero gradient there.
    _, y0 = fit.forward([(s.parameters, s.inputs) for s in rows], derivatives=kind=='pinn')
    reference = y0.detach().clone()
    def residual(ctx, y):
        d = y - reference
        return 1 + d.square() if case == 'stationary' else torch.stack([d+1, d-1])
    physics.equation = residual
    seen = {}
    losses = _step(fit, rows, seen)
    info = seen['equation/equation']
    assert losses['equation/equation'] == 1.
    assert info['first_norm'] == 0 and info['nonzero_batches'] == 1
    assert info['zero_gradient_checks'] == {reason:1}
    physics.equation = lambda ctx, y: y.detach() + y*0
    with pytest.raises(ValueError, match='Inconclusive sensitivity'):
        _step(fit, rows, seen)


def test_train_only_scaling_grouping_and_held_label_independence(tmp_path):
    ds = dataset()
    before = train(ds, Physics(), config(), tmp_path/'before')
    params = before.scales['load']
    assert params == dict(mean=2.5, scale=1.5, low=1., high=4.)
    training = np.stack([s.fields['u'] for s in ds.partition('train')])
    assert before.scales['u']['mean'] == training.mean()
    assert before.scales['u']['scale'] == training.std()
    with pytest.raises(ValueError):
        fit_scales(ds.problem, ds.samples, True)
    rows = list(ds.samples)
    rows[-1] = replace(rows[-1], fields={'u': rows[-1].fields['u'] + 1e6})
    altered = Dataset(ds.problem, rows, ds.provenance)
    after = train(altered, Physics(), config(), tmp_path/'after')
    assert before.history == after.history
    assert before.scales == after.scales
    for a, b in zip(before.net.parameters(), after.net.parameters()):
        assert torch.equal(a, b)
    with pytest.raises(ValueError, match='dataset changed'):
        before.evaluate(altered)
    rows[-2] = replace(rows[-2], fields={'u': rows[-2].fields['u'] - 9999.})
    alt = train(Dataset(ds.problem, rows), Physics(), config(), tmp_path/'validation')
    assert alt.scales == before.scales
    assert [h['training_terms'] for h in alt.history] == [h['training_terms'] for h in before.history]
    assert alt.history != before.history


def test_data_free_pinn_does_not_scale_with_training_labels(tmp_path):
    ds = dataset()
    a = config('pinn', data_weight=0.)
    model = train(ds, FixedEdge(), a, tmp_path/'a')
    assert model.scales['u'] == dict(mean=0., scale=1.)
    assert 'data' not in model.metadata['gradient_checks']
    samples = [replace(s, fields={'u': s.fields['u'] + 100}) if s.split=='train' else s for s in ds.samples]
    other = train(Dataset(ds.problem, samples), FixedEdge(), a, tmp_path/'b')
    assert model.history == other.history


def test_eval_shape_and_physical_group_guards(tmp_path):
    ds = dataset()
    t = ds.samples[-1]
    for bad in [replace(t, id='0'), replace(t, group=(1.,)), replace(t, group=(1., 2.)),
                replace(t, parameters={'load': 4.}), replace(t, parameters={}), replace(t, fields={}),
                replace(t, fields={'u':np.ones((2, 3))}), replace(t, fields={'u':t.fields['u']*np.nan})]:
        with pytest.raises(ValueError):
            Dataset(ds.problem, [*ds.samples[:-1], bad])
    model = train(ds, Physics(), config(), tmp_path/'fit')
    t.fields['u'] = t.fields['u'][None]
    with pytest.raises(ValueError, match='contents changed'):
        model.evaluate(ds)


@pytest.mark.parametrize('bad', [
    {'parameters':{'load':5.}, 'units':{'load':'N'}},
    {'parameters':{'load':float('inf')}, 'units':{'load':'N'}},
    {'parameters':{'load':2., 'u':1.}, 'units':{'load':'N'}},
    {'parameters':{'load':2.}, 'units':{'load':'kN'}},
    {'parameters':{}, 'units':{}},
    {'parameters':{'load':2.}, 'units':{'load':'N'}, 'coordinates':([0,1], [0,1])},
])
def test_inference_rejects_invalid_conditions(bad, tmp_path):
    model = train(dataset(), Physics(), config(), tmp_path/'a')
    with pytest.raises(ValueError):
        model.predict(**bad)


def test_multiple_fields_and_spatial_condition(tmp_path):
    ds = dataset(True)
    prob = replace(ds.problem, fields={'u':'m', 'w':'K'})
    rows = [replace(s, fields=dict(s.fields, w=s.fields['u'] + 10)) for s in ds.samples]
    ds = Dataset(prob, rows)
    model = train(ds, Physics(), config(), tmp_path/'f')
    req = ds.samples[-1]
    kw = dict(units={'load':'N','force':'Pa'}, inputs=req.inputs)
    pred = load_model(tmp_path/'f', Physics()).predict(req.parameters, **kw)
    assert list(pred) == ['u','w']
    assert all(v.shape == prob.shape for v in pred.values())
    assert model.scales['force']['mean'] == np.mean([s.inputs['force'] for s in rows[:2]])
    for field in [None, {'force':np.ones((5,4))}, {'force':np.full(prob.shape, 100.)}]:
        with pytest.raises(ValueError):
            model.predict(req.parameters, units=kw['units'], inputs=field)
    with pytest.raises(ValueError, match='duplicates training label'):
        Dataset(prob, [replace(s, inputs={'force': s.fields['u']}) for s in rows])
    with pytest.raises(ValueError, match='Pointwise'):
        train(ds, FixedEdge(), config('pinn'), tmp_path/'p')


@pytest.mark.parametrize('field', ['weights', 'normalization', 'scale', 'grid'])
def test_reject_modified_model(tmp_path, field):
    ds = dataset()
    path = tmp_path/'model'
    m = train(ds, Physics(), config(), path)
    reopened = load_model(path, Physics(), expected_sha256=m.manifest_sha256)
    assert reopened.evaluate(ds) == m.evaluate(ds)
    with torch.no_grad():
        if field == 'weights':
            next(reopened.net.parameters()).zero_()
        elif field == 'normalization':
            reopened.scales['load']['mean'] += 1.
        elif field == 'scale':
            reopened.factor.zero_()
        else:
            reopened.grid.zero_()
    with pytest.raises(ValueError, match='changed'):
        reopened.evaluate(ds)
    with pytest.raises(ValueError, match='changed'):
        reopened.predict({'load':2.}, units={'load':'N'})


def test_reload_pins_and_unsupported_grids(tmp_path):
    p = tmp_path/'fit'
    ds = dataset()
    train(ds, Physics(), config(), p)
    with pytest.raises(ValueError, match='exists'):
        train(ds, Physics(), config(), p)
    with pytest.raises(ValueError):
        load_model(p, FixedEdge())
    with pytest.raises(ValueError):
        load_model(p, Physics(), expected_sha256='0'*64)
    path = p/'metadata.json'
    raw = json.loads(path.read_text())
    raw['selected_step'] += 1
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match='digest'):
        load_model(p, Physics())
    for change in [dict(coordinates=((0, 1, 4), (1, 2))), dict(fields={'load':'m'}),
                   dict(axes={'x':'m'}), dict(scope='')]:
        with pytest.raises(ValueError):
            replace(ds.problem, **change)
    with pytest.raises(ValueError, match='Missing equation'):
        train(ds, Physics(), config('pinn'), tmp_path/'bad')
