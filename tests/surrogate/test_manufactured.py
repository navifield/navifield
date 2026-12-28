"""Manufactured PDE adapters, archive binding and CPU training through public APIs."""

import json
import math
from dataclasses import replace
from types import SimpleNamespace

import pytest

np = pytest.importorskip('numpy')
torch = pytest.importorskip('torch')

from surrogates import manufactured as demo
from navifield.surrogate import from_bundle, load_model


@pytest.fixture(autouse=True, scope='module')
def cpu_threads():
    original = torch.get_num_threads()
    torch.set_num_threads(1)
    yield
    torch.set_num_threads(original)


@pytest.mark.parametrize('factory', [demo.Heat, demo.Membrane])
@pytest.mark.parametrize('kind', ['pinn', 'pino'])
def test_manufactured_equations_and_boundaries(factory, kind):
    case = factory()
    grid = torch.meshgrid(*(torch.tensor(a, dtype=torch.float64)
                            for a in case.coordinates), indexing='ij')
    coords = torch.stack(grid, -1).repeat(2, 1, 1, 1).requires_grad_()
    loads = torch.tensor(case.test_values, dtype=torch.float64)[:, None, None]
    ctx = SimpleNamespace(kind=kind, coords=coords, parameters={case.parameter: loads})
    x, y = coords.unbind(-1)
    field = case.exact(loads, x, y)[..., None]
    assert case.equation(ctx, field).abs().max() < 1e-10
    assert all(value.abs().max() < 1e-10 for value in case.boundary(ctx, field).values())
    # The same perturbation violates both equations and at least one condition.
    amplitude = torch.tensor(1., dtype=torch.float64, requires_grad=True)
    bad = field + amplitude * (x**2 + y)[..., None]
    for residuals in ([case.equation(ctx, bad)], case.boundary(ctx, bad).values()):
        loss = sum(value.square().mean() for value in residuals)
        assert loss > 1e-8
        gradient, = torch.autograd.grad(loss, amplitude, retain_graph=True)
        assert torch.isfinite(gradient) and gradient.abs() > 1e-8


def test_group_alias_wrong_unit_and_archive_pin_are_rejected(tmp_path):
    case = demo.Heat()
    project, bundle, pin = demo.archive(tmp_path / 'data', case)
    problem = case.problem()
    split = case.groups()
    split['test'].append((int(case.train_values[0]),))
    with pytest.raises(ValueError, match='group'):
        from_bundle(project, bundle, pin, problem, split=split)
    with pytest.raises(ValueError, match='[Uu]nit'):
        from_bundle(project, bundle, pin, replace(problem, fields={case.field: 'degC'}),
                    split=case.groups())
    with pytest.raises(ValueError, match='SHA-256'):
        from_bundle(project, bundle, '0' * 64, problem, split=case.groups())
    with pytest.raises(ValueError):
        case.validate(demo.Membrane().problem())


@pytest.mark.parametrize('factory', [demo.Heat, demo.Membrane])
def test_manufactured_end_to_end(tmp_path, factory):
    case = factory()
    root = tmp_path / 'example'
    result = demo.run_case(root, case, steps=5)
    ds = from_bundle(root / 'project', root / 'samples.json', result['bundle_sha256'],
                     case.problem(), split=case.groups())
    assert ds.provenance['schema'] == 'navifield.sample-bundle/1'
    assert [len(ds.partition(role)) for role in ('train', 'validation', 'test')] == [5, 2, 2]
    assert result['two_training_endpoints_rmse'] < 1e-10
    for kind in demo.KINDS:
        report = result['methods'][kind]
        assert report['reload_exact']
        assert math.isfinite(report['test']['rmse'])
        assert all(math.isfinite(x) for x in report['scaled_discrete'].values())
        model = load_model(root / kind, case, expected_sha256=report['manifest_sha256'])
        gradients = model.metadata['first_weighted_gradient_norms']
        assert all(value > 0 and math.isfinite(value) for value in gradients.values())
        assert {term.split('/')[0] for term in gradients} == (
            {'data'} if kind == 'fno' else {'data', 'equation', 'boundary'})
        assert min(model.history, key=lambda r: r['validation_mse'])['step'] == report['selected_step']
        field = model.predict({case.parameter: case.test_values[0]}, units=case.parameters)
        assert field[case.field].shape == case.problem().shape
        metrics = json.loads((root / f'{kind}-test' / 'metrics.json').read_text(encoding='utf8'))
        assert len(metrics['cases']) == 2
        assert metrics['fields'][case.field]['rmse'] == report['test']['rmse']
        assert (root / f'{kind}-test' / 'predictions.npz').is_file()
    with pytest.raises(FileExistsError):
        demo.archive(root, case)
