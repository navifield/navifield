"""Two manufactured field problems through the Open archive and surrogate APIs.

From the repository root:
    py -3.12 -B -m examples.surrogates.manufactured NEW_DIRECTORY --steps 150

The analytic labels vary linearly with load. Interpolation between two training
loads should be nearly exact. This is an integration exercise, not a benchmark
against a physical device, and the test inputs are public.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path

import numpy as np
import torch

from navifield.project import init_project
from navifield.run_evidence_sources import capture
from navifield.sample_bundle import export_bundle, verify_bundle
from navifield.surrogate import Config, Context, Physics, Problem, from_bundle, load_model, train


def _derivative(value, coords):
    # Only for a pointwise coordinate MLP. Fourier layers couple different nodes.
    return torch.autograd.grad(value.sum(), coords, create_graph=True)[0]


class _Manufactured(Physics):
    def problem(self):
        return Problem(
            parameters=self.parameters, axes=self.axes, fields=self.fields,
            coordinates=self.coordinates, scope=self.scope,
            bounds={self.parameter: (self.train_values[0], self.train_values[-1])},
        )

    @property
    def parameter(self):
        return next(iter(self.parameters))

    @property
    def field(self):
        return next(iter(self.fields))

    def groups(self):
        return {key: [(v,) for v in values] for key, values in (
            ('train', self.train_values), ('validation', self.validation_values),
            ('test', self.test_values))}

    def validate(self, problem):
        if (problem.inputs or problem.parameters != self.parameters or problem.fields != self.fields
                or list(problem.axes.items()) != list(self.axes.items())
                or len(problem.coordinates) != 2
                or not all(np.array_equal(a, b) for a, b in zip(problem.coordinates, self.coordinates))):
            raise ValueError(f'{self.identity} requires its declared loads, units, axes and grid')


class Membrane(_Manufactured):
    """Unit square. -tau Laplacian(w) = 2 p [x(1-x)+y(1-y)], w=0 on edges."""

    identity = 'manufactured-square-membrane-v1'
    parameters = {'pressure': 'Pa'}
    axes = {'x': 'm', 'y': 'm'}
    fields = {'deflection': 'm'}
    coordinates = (tuple(np.linspace(0, 1, 10)), tuple(np.linspace(0, 1, 13)))
    train_values = (0.4, 0.7, 1.0, 1.3, 1.6)
    validation_values = (0.85, 1.45)
    test_values = (0.55, 1.15)
    scope = 'Synthetic Poisson membrane, side 1 m, tension 10 N/m, fixed edges w=0.'
    tension = 10.0  # N/m
    length = 1.0  # m

    def exact(self, p, x, y):
        xi, eta = x / self.length, y / self.length
        return (p * self.length**2 / self.tension) * xi * (1 - xi) * eta * (1 - eta)

    def equation(self, ctx, y):
        w = y[..., 0]
        xi, eta = (ctx.coords / self.length).unbind(-1)
        forcing = 2 * ctx.parameters['pressure'] * (xi * (1 - xi) + eta * (1 - eta))
        if ctx.kind == 'pinn':
            wx, wy = _derivative(w, ctx.coords).unbind(-1)
            lap = _derivative(wx, ctx.coords)[..., 0] + _derivative(wy, ctx.coords)[..., 1]
        else:
            dx, dy = (float(a[1] - a[0]) for a in self.coordinates)
            lap = (w.diff(n=2, dim=1)[:, :, 1:-1] / dx**2
                   + w.diff(n=2, dim=2)[:, 1:-1, :] / dy**2)
            forcing = forcing[:, 1:-1, 1:-1]
        return (-self.tension * lap - forcing) / 1.0  # scale 1 Pa

    def boundary(self, ctx, y):
        w = y[..., 0] / 0.01  # scale 0.01 m
        return {'x_edges': w[:, [0, -1], :], 'y_edges': w[:, 1:-1, [0, -1]]}


class Heat(_Manufactured):
    """Rod diffusion T_t = alpha T_xx with a parabolic start and cooling ends."""

    identity = 'manufactured-rod-heat-v1'
    parameters = {'amplitude': 'K'}
    axes = {'x': 'm', 'time': 's'}
    fields = {'temperature': 'K'}
    coordinates = (tuple(np.linspace(0, 1, 9)), tuple(np.linspace(0, 2, 11)))
    train_values = (5., 12.5, 20., 27.5, 35.)
    validation_values = (16.25, 31.25)
    test_values = (8.75, 23.75)
    scope = 'Synthetic heat equation, 1 m rod, 0–2 s, alpha=0.025 m^2/s, 300 K reference.'
    alpha = 0.025  # m^2/s
    length = 1.0  # m

    def exact(self, amplitude, x, t):
        xi = x / self.length
        return 300 + amplitude * (4 * xi * (1 - xi) - 8 * self.alpha * t / self.length**2)

    def equation(self, ctx, y):
        u = y[..., 0]
        if ctx.kind == 'pinn':
            ux, ut = _derivative(u, ctx.coords).unbind(-1)
            uxx = _derivative(ux, ctx.coords)[..., 0]
        else:
            dx, dt = (float(a[1] - a[0]) for a in self.coordinates)
            ut = (u[:, 1:-1, 2:] - u[:, 1:-1, :-2]) / (2 * dt)
            uxx = u.diff(n=2, dim=1)[:, :, 1:-1] / dx**2
        return (ut - self.alpha * uxx) / 4.0  # scale 4 K/s

    def boundary(self, ctx, y):
        u = y[..., 0]
        xi, t = ctx.coords[:, :, 0, 0] / self.length, ctx.coords[:, 0, :, 1]
        amplitude = ctx.parameters['amplitude'][:, 0, :]
        initial = 300 + amplitude * 4 * xi * (1 - xi)
        ends = 300 - amplitude * 8 * self.alpha * t / self.length**2
        return {'initial': (u[:, :, 0] - initial) / 20.0,
                'ends': (u[:, [0, -1], :] - ends[:, None, :]) / 20.0}  # scale 20 K


CASES = {'membrane': Membrane, 'heat': Heat}
KINDS = ('pinn', 'fno', 'pino')


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write(path, data):
    with path.open('x', encoding='utf8') as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)


def archive(root, case):
    """Capture a synthetic table, preserving the group assignment as an attachment."""
    root.mkdir(parents=True, exist_ok=False)
    project = root / 'project'
    init_project(project)
    data = project / 'content' / 'manufactured.csv'
    groups = data.with_name('groups.json')
    _write(groups, case.groups())
    features = [case.parameter, *case.axes]
    with data.open('x', encoding='utf8', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow([*features, case.field])
        for values in case.groups().values():
            for (p,) in values:
                for x in case.coordinates[0]:
                    for y in case.coordinates[1]:
                        writer.writerow([p, x, y, case.exact(p, x, y)])
    meta = dict(
        dataset_id=case.identity, source_kind='external_simulation',
        source_version=case.identity, citation='Synthetic polynomial in examples/surrogates/manufactured.py',
        scope=case.scope, features=features, target=case.field, reference=None,
        group_by=[case.parameter], units={**case.parameters, **case.axes, **case.fields},
    )
    receipt = capture(project, {
        'producer': {'program': 'manufactured.py', 'version': case.identity, 'origin': 'external'},
        'conditions': {'sample_spec': meta, 'evidence_class': 'synthetic_manufactured'},
        'input_versions': {'formula_sha256': _sha(Path(__file__))},
        'files': [{'role': role, 'path': f'content/{p.name}', 'sha256': _sha(p)}
                  for role, p in [('sample_table', data), ('group_plan', groups)]],
    })
    table = receipt['files'][0]
    bundle = root / 'samples.json'
    spec = dict(meta, csv_path=table['path'], csv_sha256=table['sha256'])
    export_bundle(project, receipt['run_id'], spec, bundle)
    return project, bundle, _sha(bundle)


def interpolation_error(case, rows):
    """Use two endpoint training planes, and only then score the held-out planes."""

    def plane(p):
        return np.array([float(r['values'][case.field]) for r in rows
                         if float(r['values'][case.parameter]) == p])

    lo, hi = case.train_values[0], case.train_values[-1]
    left, right = plane(lo), plane(hi)
    errors = [left + (right - left) * ((p - lo) / (hi - lo)) - plane(p)
              for p in case.test_values]
    return float(np.sqrt(np.square(errors).mean()))


def discrete_check(case, prediction_file, stats):
    """One common finite difference diagnostic, including for continuous PINN predictions."""
    if _sha(prediction_file) != stats['prediction']['file_sha256']:
        raise ValueError('Saved predictions changed')
    with np.load(prediction_file, allow_pickle=False) as archive:
        pred = torch.from_numpy(archive['fields']).double()
    grid = torch.meshgrid(*(torch.tensor(a, dtype=torch.float64) for a in case.coordinates),
                          indexing='ij')
    coords = torch.stack(grid, -1).expand(len(pred), -1, -1, -1)
    loads = torch.tensor([r['group'] for r in stats['cases']], dtype=torch.float64)[:, :, None]
    # Choose the discrete stencil for comparison, independent of training method.
    ctx = Context(kind='pino', coords=coords, parameters={case.parameter: loads}, inputs={})
    return dict(equation_rms=float(case.equation(ctx, pred).square().mean().sqrt()),
                boundary_max=max(float(v.abs().max()) for v in case.boundary(ctx, pred).values()))


def run_case(root, case, steps=150):
    project, bundle, digest = archive(root, case)
    problem = case.problem()
    ds = from_bundle(project, bundle, digest, problem, split=case.groups())
    report = dict(source='synthetic_manufactured', scope=case.scope, bundle_sha256=digest,
                  split=case.groups(), target=case.field, unit=case.fields[case.field], methods={})
    restored = {}
    for kind in KINDS:
        cfg = Config(kind=kind, steps=steps, width=16, depth=3, modes=(3, 3),
                     lr=0.003, seed=241225, batch_size=5, validate_every=max(1, steps // 5),
                     data_weight=1.0, equation_weight=0.0 if kind == 'fno' else 0.1,
                     boundary_weight=0.0 if kind == 'fno' else 0.1)
        model = train(ds, case, cfg, root / kind)
        reloaded = load_model(root / kind, case, expected_sha256=model.manifest_sha256)
        for p in case.test_values:
            params = {case.parameter: p}
            a = model.predict(params, units=problem.parameters)[case.field]
            b = reloaded.predict(params, units=problem.parameters)[case.field]
            np.testing.assert_array_equal(a, b)
        restored[kind] = reloaded
    # All configurations and checkpoints are fixed before any test score is requested.
    for kind, model in restored.items():
        dest = root / f'{kind}-test'
        stats = model.evaluate(ds, output=dest)
        report['methods'][kind] = dict(
            test=stats['fields'][case.field], reload_exact=True,
            manifest_sha256=model.manifest_sha256, selected_step=model.metadata['selected_step'],
            scaled_discrete=discrete_check(case, dest / 'predictions.npz', stats))
    report['two_training_endpoints_rmse'] = interpolation_error(
        case, verify_bundle(project, bundle, digest)['rows'])
    _write(root / 'report.json', report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='a new directory')
    parser.add_argument('--steps', type=int, default=150)
    parser.add_argument('--case', choices=['all', *CASES], default='all')
    args = parser.parse_args()
    if args.steps < 1:
        parser.error('--steps must be positive')
    torch.set_num_threads(1)
    args.output.mkdir(parents=True, exist_ok=False)
    for name, cls in CASES.items():
        if args.case in ('all', name):
            print(json.dumps(run_case(args.output / name, cls(), args.steps), allow_nan=False))


if __name__ == '__main__':
    main()
