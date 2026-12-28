"""Model configuration and physical-unit transformations for a single fixed grid."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import torch

from .data import Problem, grids, number, numeric, require
from .networks import build_network
from .physics import Context, Physics


@dataclass(frozen=True)
class Config:
    kind: str
    steps: int = 200
    width: int = 24
    depth: int = 3
    modes: tuple[int, int] = (3, 3)
    padding: int = 0
    seed: int = 17
    lr: float = .003
    batch_size: int = 4
    validate_every: int = 20
    data_weight: float = 1.
    equation_weight: float = 0.
    boundary_weight: float = 0.

    def __post_init__(self):
        require(self.kind in ('pinn', 'fno', 'pino'), 'Unsupported model kind')
        for k in ('steps', 'width', 'depth', 'batch_size', 'validate_every'):
            require(type(getattr(self, k)) is int and getattr(self, k) > 0, f'Invalid {k}')
        require(type(self.seed) is int and 0 <= self.seed < 2**63 and number(self.lr) > 0,
                'Invalid seed or learning rate')
        require(isinstance(self.modes, (list, tuple)), 'Expected a pair of modes')
        object.__setattr__(self, 'modes', tuple(self.modes))
        require(all(number(w) >= 0 for w in (self.data_weight, self.equation_weight, self.boundary_weight)),
                'Loss weights must be finite and nonnegative')
        if self.kind == 'fno':
            require(self.data_weight > 0 and not (self.equation_weight or self.boundary_weight),
                    'Use pino for spectral training with physical losses')
        else:
            require(self.equation_weight > 0, 'PINN and PINO require a positive equation weight')
            require(self.kind != 'pino' or self.data_weight > 0, 'PINO requires supervised data')


def fit_scales(problem, rows, supervised):
    require(rows and all(r.split == 'train' for r in rows), 'Only training rows may fit normalization')
    result = {}
    for role in ('parameters', 'inputs', 'fields'):
        for key in getattr(problem, role):
            if role == 'fields' and not supervised:
                result[key] = dict(mean=0., scale=1.)
                continue
            a = np.asarray([getattr(r, role)[key] for r in rows], dtype=np.float64)
            result[key] = dict(mean=float(a.mean()), scale=float(a.std()) or 1.,
                               low=float(a.min()), high=float(a.max()))
    return result


def _tensor(value):
    t = torch.as_tensor(np.asarray(value), dtype=torch.float32, device='cpu')
    require(torch.isfinite(t).all(), 'Physical value out of float32 range')
    return t


def _finite(value, shape, label):
    require(isinstance(value, torch.Tensor) and value.is_floating_point() and value.device.type == 'cpu'
            and tuple(value.shape) == shape and torch.isfinite(value).all(), f'Invalid {label} {shape}')


class Runtime:
    def __init__(self, problem: Problem, physics: Physics, config: Config, scales):
        require(config.kind != 'pinn' or not problem.inputs,
                'Pointwise PINN supports scalar parameters only, not spatial input fields')
        require(isinstance(physics, Physics) and isinstance(physics.identity, str) and physics.identity.strip(),
                'An explicit physics adapter with a versioned identity is required')
        if type(physics) is not Physics:
            require(physics.identity != Physics.identity and type(physics).validate is not Physics.validate,
                    'Implement validate and set the identity of custom physics')
        for method in ('equation', 'boundary'):
            if getattr(config, method+'_weight'):
                require(getattr(type(physics), method) is not getattr(Physics, method),
                        f'Missing {method} residual')
        physics.validate(problem)
        self.problem, self.physics, self.config, self.scales = problem, physics, config, scales
        require(set(scales) == set(problem.parameters) | set(problem.fields) | set(problem.inputs),
                'Mismatched normalization channels')
        for k, s in scales.items():
            require(number(s['scale']) > 0 and np.isfinite(number(s['mean'])), f'Invalid normalization for {k}')
            if k not in problem.fields:
                require(number(s['low']) <= number(s['high']), f'Invalid range for {k}')
        self.offset = _tensor([scales[k]['mean'] for k in problem.fields])
        self.factor = _tensor([scales[k]['scale'] for k in problem.fields])
        require((self.factor > 0).all(), 'Output scale too small')
        self.grid = _tensor(np.stack(np.meshgrid(*problem.coordinates, indexing='ij'), axis=-1))
        self.net = build_network(config.kind, 2 + len(problem.parameters) + len(problem.inputs),
                                 len(problem.fields), width=config.width, depth=config.depth,
                                 padding=config.padding, modes=config.modes, shape=problem.shape)

    def check(self, parameters, inputs):
        params = numeric(parameters, self.problem.parameters)
        grids_in = grids(inputs, self.problem.inputs, self.problem.shape)
        for k, v in {**params, **grids_in}.items():
            scale = self.scales[k]
            require(np.min(v) >= scale['low'] and np.max(v) <= scale['high'],
                    f'Outside training range for {k}')
        self.physics.check_request(params, grids_in)
        return params, grids_in

    def forward(self, requests, *, derivatives=False):
        # Only request tuples reach the model. Physics consumes physical units.
        p = self.problem
        n = len(requests)
        coords = self.grid.expand(n, -1, -1, -1).clone().requires_grad_(derivatives)
        params = {k: torch.tensor([r[0][k] for r in requests], dtype=torch.float64)[:, None, None]
                  for k in p.parameters}
        inputs = {k: _tensor(np.stack([r[1][k] for r in requests])) for k in p.inputs}
        ctx = Context(self.config.kind, coords, params, inputs)
        # Coordinates come from the declared grid, not from any field labels.
        pos = 2 * (coords - self.grid[0, 0]) / (self.grid[-1, -1] - self.grid[0, 0]) - 1
        channels = [pos]
        for k, v in {**params, **inputs}.items():
            z = (v - self.scales[k]['mean']) / self.scales[k]['scale']
            channels.append(z.float().expand(n, *p.shape).unsqueeze(-1))
        raw = self.net(torch.cat(channels, -1))
        y = self.physics.decode(ctx, raw, raw*self.factor + self.offset)
        _finite(y, (n, *p.shape, len(p.fields)), 'decoded field')
        return ctx, y

    def labels(self, rows):
        return _tensor(np.stack([np.stack([r.fields[k] for k in self.problem.fields], -1) for r in rows]))

    def error(self, prediction, target):
        return ((prediction-target)/self.factor).square().mean()

    def predict(self, parameters, *, units, inputs=None, coordinates=None):
        """Return a named field dict. The grid defaults to the one bound at fit time."""
        require(units == {**self.problem.parameters, **self.problem.inputs}, 'Missing or incompatible request units')
        if coordinates is not None:
            require(len(coordinates) == 2 and all(np.array_equal(a, b) for a, b in
                    zip(coordinates, self.problem.coordinates)), 'Request grid differs from fitted grid')
        request = self.check(parameters, {} if inputs is None else inputs)
        self.net.eval()
        with torch.no_grad():
            _, y = self.forward([request])
        return {k: y[0, :, :, i].numpy().copy() for i, k in enumerate(self.problem.fields)}
