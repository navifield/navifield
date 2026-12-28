"""CPU fitting, validation-only checkpoint choice and separate held-out evaluation."""
from __future__ import annotations

import hashlib
import io
import json
import math
import platform
from dataclasses import asdict
from pathlib import Path

import numpy as np
import torch

from .. import __version__
from .data import Dataset, Problem, grid_digest, require
from .runtime import Config, Runtime, fit_scales


def _digest(b):
    return hashlib.sha256(b).hexdigest()


def _json(obj):
    return (json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2)+'\n').encode()


def _write(path, content):
    with path.open('xb') as f:
        f.write(content)
    return _digest(content)


def _arrays(values):
    data = io.BytesIO()
    np.savez(data, **values)
    return data.getvalue()


def _blocks(rows, batch_size):
    for i in range(0, len(rows), batch_size):
        yield rows[i:i+batch_size]


def _residuals(name, value):
    terms = value if isinstance(value, dict) else {name: value}
    require(terms, f'Empty {name} residual')
    for k, t in terms.items():
        require(isinstance(k, str) and k and isinstance(t, torch.Tensor) and t.numel()
                and t.is_floating_point() and torch.isfinite(t).all(), f'Invalid {name} residual {k}')
        yield f'{name}/{k}', t


def _grad_norm(loss, net, name):
    require(loss.requires_grad, f'Detached loss: {name}')
    gradients = torch.autograd.grad(loss, tuple(net.parameters()), retain_graph=True, allow_unused=True)
    require(any(g is not None for g in gradients), f'No model parameter path for {name}')
    norm = math.sqrt(sum(g.detach().double().square().sum().item() for g in gradients if g is not None))
    require(math.isfinite(norm), f'Non-finite parameter gradient: {name}')
    return norm


def _projection(t, rate):
    i = torch.arange(t.numel(), device=t.device, dtype=t.dtype)
    return (t.flatten() * (1.5 + torch.cos(i * rate))).mean()


def _zero_gradient(rt, ctx, y, key, name, residual):
    """A zero loss gradient is not a graph test. Look for independent witnesses.

    First test the residual Jacobian, not just its contraction with the
    residual. For stationary points or an exact hard constraint, also probe
    the physical residual off the decoder manifold. These are diagnostics,
    never optimizer gradients. A finite set of probes cannot prove constancy.
    """
    for rate in (.73, 2.17):
        if _grad_norm(_projection(residual, rate), rt.net, name) > 0:
            return 'residual_jacobian'
    index = torch.arange(y.numel(), device=y.device, dtype=y.dtype).reshape(y.shape)
    for rate, magnitude in ((.73, .001), (2.17, -.003), (1.21, .05)):
        amp = y.new_tensor(magnitude, requires_grad=True)
        phase = (ctx.coords[..., :1] + 1.7 * ctx.coords[..., 1:] + index) * rate
        changed = y + (1. + y.detach().abs()) * amp * (1.5 + torch.sin(phase))
        probed = dict(_residuals(key, getattr(rt.physics, key)(ctx, changed)))
        require(name in probed and probed[name].shape == residual.shape,
                f'Inconsistent {name} during sensitivity check')
        r = probed[name]
        if not r.requires_grad or torch.equal(r, residual):
            continue
        slope, = torch.autograd.grad(_projection(r, rate), amp, retain_graph=True, allow_unused=True)
        if slope is not None and torch.isfinite(slope) and slope.item() != 0:
            return 'off_manifold'
    raise ValueError(f'Inconclusive sensitivity for {name}: graph connected but neither residual '
                     'Jacobian probes nor off-manifold probes showed an active derivative. '
                     'Check for a zero or detached hook, saturated region or unsupported constraint.')


def _step(rt, rows, checks):
    cfg = rt.config
    ctx, y = rt.forward([(s.parameters, s.inputs) for s in rows], derivatives=cfg.kind == 'pinn')
    losses, residuals = {}, {}
    if cfg.data_weight:
        target = rt.labels(rows)
        losses['data'] = cfg.data_weight * rt.error(y, target)
        residuals['data'] = y - target
    for key in ('equation', 'boundary'):
        weight = getattr(cfg, key+'_weight')
        if weight:
            value = getattr(rt.physics, key)(ctx, y)
            for name, residual in _residuals(key, value):
                losses[name] = weight*residual.square().mean()
                residuals[name] = residual
    require(not checks or set(checks) == set(losses), 'Loss terms changed across training batches')
    for name, loss in losses.items():
        require(torch.isfinite(loss) and loss.requires_grad, f'Non-finite or detached loss: {name}')
        norm = _grad_norm(loss, rt.net, name)
        info = checks.setdefault(name, dict(first_norm=norm, exact_batches=0, nonzero_batches=0,
                                            first_nonzero_norm=None, zero_gradient_checks={}))
        if not torch.count_nonzero(residuals[name]).item():
            info['exact_batches'] += 1
        else:
            info['nonzero_batches'] += 1
        if norm > 0 and info['first_nonzero_norm'] is None:
            info['first_nonzero_norm'] = norm
        if norm == 0:
            reason = ('supervised_zero_gradient' if name == 'data' else
                      _zero_gradient(rt, ctx, y, name.split('/')[0], name, residuals[name]))
            counts = info['zero_gradient_checks']
            counts[reason] = counts.get(reason, 0) + 1
    sum(losses.values()).backward()
    torch.nn.utils.clip_grad_norm_(rt.net.parameters(), 10., error_if_nonfinite=True)
    return {k: float(v.detach()) for k, v in losses.items()}


def _fit(rt, train_rows, validation):
    cfg = rt.config
    rng = np.random.default_rng(cfg.seed)
    opt = torch.optim.Adam(rt.net.parameters(), lr=cfg.lr)
    best, state, history, gradients = math.inf, None, [], {}
    for step in range(1, cfg.steps+1):
        rt.net.train()
        ix = rng.choice(len(train_rows), min(cfg.batch_size, len(train_rows)), replace=False)
        opt.zero_grad(set_to_none=True)
        losses = _step(rt, [train_rows[i] for i in ix], gradients)
        opt.step()
        if step % cfg.validate_every and step != cfg.steps:
            continue
        rt.net.eval()
        total = 0.
        with torch.no_grad():
            for batch in _blocks(validation, cfg.batch_size):
                _, y = rt.forward([(s.parameters, s.inputs) for s in batch])
                total += rt.error(y, rt.labels(batch)).item()*len(batch)
        score = total/len(validation)
        require(math.isfinite(score), 'Non-finite validation score')
        history.append(dict(step=step, validation_mse=score, training_terms=losses))
        if score < best:
            chosen, best = step, score
            state = {k: v.detach().clone() for k, v in rt.net.state_dict().items()}
    rt.net.load_state_dict(state)
    return history, chosen, gradients


def _metrics(diff):
    return dict(mae=float(np.abs(diff).mean()), rmse=float(np.sqrt(np.square(diff).mean())),
                max_abs=float(np.abs(diff).max()))


class Model(Runtime):
    """A model bound to its problem and a trusted, explicit physics adapter."""
    def _freeze(self, meta, seal):
        self.manifest_sha256 = _digest(seal)
        self._identity = (self.manifest_sha256, _digest(meta), self._state_digest())

    def _state_digest(self):
        digest = hashlib.sha256()
        for name, t in list(self.net.state_dict().items()) + [
                ('offset', self.offset), ('scale', self.factor), ('grid', self.grid)]:
            a = t.detach().numpy()
            digest.update(_json([name, a.dtype.str, a.shape]))
            digest.update(a.tobytes())
        return digest.hexdigest()

    def _check_frozen(self):
        identity = (self.manifest_sha256, _digest(_json(self.metadata)), self._state_digest())
        require(identity == self._identity and self.physics.identity == self.metadata['physics']
                and _json(self.scales) == _json(self.metadata['normalization'])
                and _json(self.problem.describe()) == _json(self.metadata['problem'])
                and _json(asdict(self.config)) == _json(self.metadata['config']),
                'Model weights, metadata or preprocessing changed after selection')

    @property
    def history(self):
        return self.metadata['history']

    def predict(self, parameters, *, units, inputs=None, coordinates=None):
        self._check_frozen()
        return super().predict(parameters, units=units, inputs=inputs, coordinates=coordinates)

    def evaluate(self, dataset, output=None):
        """Predict every original test case before reading its labels for scoring."""
        require(self.problem.describe() == dataset.problem.describe(), 'Evaluation problem changed')
        require(dataset.inventory() == self.metadata['inventory'] and dataset.provenance == self.metadata['source'],
                'Evaluation inputs, groups, splits or provenance changed')
        require(dataset.fingerprint == self.metadata['dataset_sha256'], 'Evaluation dataset changed')
        self._check_frozen()
        rows = dataset.partition('test')
        predict = super().predict
        pred = [predict(s.parameters, inputs=s.inputs, units={**self.problem.parameters, **self.problem.inputs})
                for s in rows]
        values = np.stack([np.stack([r[k] for k in self.problem.fields], -1) for r in pred])
        pinned = dict(ids=[r.id for r in rows], fields=self.problem.fields, manifest_sha256=self.manifest_sha256,
                      prediction_sha256=grid_digest(values))
        if output is not None:
            dest = Path(output)
            dest.mkdir(parents=True, exist_ok=False)
            pinned['file_sha256'] = _write(dest/'predictions.npz', _arrays({'fields': values}))
            _write(dest/'predictions.json', _json(pinned))
        target = np.stack([np.stack([s.fields[k] for k in self.problem.fields], -1) for s in rows])
        require(target.shape == values.shape, 'Evaluation target and prediction shapes differ')
        errors = values.astype(np.float64)-target
        def per_field(e):
            return {k: _metrics(e[..., i]) for i, k in enumerate(self.problem.fields)}
        stats = dict(split='test', prediction=pinned, target_sha256=grid_digest(target),
                     fields=per_field(errors), cases=[dict(id=s.id, group=list(s.group), fields=per_field(err))
                                                     for s, err in zip(rows, errors)])
        encoded = _json(stats)
        if output is not None:
            _write(dest/'metrics.json', encoded)
        return stats


def train(dataset: Dataset, physics, config: Config, output) -> Model:
    """Fit in a new directory. Neither test labels nor validation labels reach optimization."""
    dest = Path(output)
    require(not dest.exists(), 'Training output already exists')
    data = Dataset(dataset.problem, dataset.samples, dataset.provenance)
    require(dataset.fingerprint == data.fingerprint, 'Dataset changed before training')
    training, validation = data.partition('train'), data.partition('validation')
    scales = fit_scales(data.problem, training, config.data_weight > 0)
    with torch.random.fork_rng(devices=[]):
        torch.random.default_generator.manual_seed(config.seed)
        rt = Model(data.problem, physics, config, scales)
        for s in data.samples:
            rt.check(s.parameters, s.inputs)
        history, selected, gradients = _fit(rt, training, validation)
    rt.metadata = dict(schema='navifield.field-model/1', physics=physics.identity, problem=data.problem.describe(),
                       config=asdict(config), normalization=scales, source=data.provenance, inventory=data.inventory(),
                       dataset_sha256=data.fingerprint,
                       selection='minimum validation field MSE in training scale, earliest tie',
                       selected_step=selected, history=history, gradient_checks=gradients,
                       first_weighted_gradient_norms={name: v['first_norm'] for name, v in gradients.items()},
                       environment=dict(open=__version__, torch=str(torch.__version__), numpy=np.__version__,
                                        python=platform.python_version(), threads=torch.get_num_threads(), device='cpu'))
    meta = _json(rt.metadata)
    weights = _arrays({k: v.detach().numpy() for k, v in rt.net.state_dict().items()})
    dest.mkdir(parents=True, exist_ok=False)
    manifest = {name: _write(dest/name, content) for name, content in
                [('weights.npz', weights), ('metadata.json', meta)]}
    _write(dest/'manifest.json', _json(manifest))
    rt._freeze(meta, _json(manifest))
    return rt


def load_model(path, physics, *, expected_sha256=None) -> Model:
    """Read named numeric arrays, never pickle or an adapter specified by an archive."""
    root = Path(path)
    seal = (root/'manifest.json').read_bytes()
    if expected_sha256 is not None:
        require(_digest(seal) == expected_sha256, 'Model manifest SHA-256 mismatch')
    blobs = {key: (root/key).read_bytes() for key in ('metadata.json', 'weights.npz')}
    require({k: _digest(b) for k, b in blobs.items()} == json.loads(seal), 'Model file digest mismatch')
    m = json.loads(blobs['metadata.json'])
    require(m['schema'] == 'navifield.field-model/1' and physics.identity == m['physics'],
            'Incompatible model format or physics adapter')
    require(min(m['history'], key=lambda row: (row['validation_mse'], row['step']))['step'] == m['selected_step'],
            'Inconsistent checkpoint selection')
    with torch.random.fork_rng(devices=[]):
        rt = Model(Problem.restore(m['problem']), physics, Config(**m['config']), m['normalization'])
    expected = rt.net.state_dict()
    with np.load(io.BytesIO(blobs['weights.npz']), allow_pickle=False) as z:
        require(sorted(z.files) == sorted(expected), 'Unexpected weight names')
        state = {}
        for k, template in expected.items():
            a = z[k]
            require(a.shape == tuple(template.shape) and a.dtype == np.float32 and np.isfinite(a).all(),
                    f'Invalid weight {k}')
            state[k] = torch.from_numpy(a)
    rt.net.load_state_dict(state, strict=True)
    rt.net.eval()
    rt.metadata = m
    rt._freeze(blobs['metadata.json'], seal)
    return rt
