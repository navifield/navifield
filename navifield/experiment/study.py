"""Budgeted, whole-condition experiments. Only the caller's adapter can produce labels."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import math
from pathlib import Path
import platform
import re
from time import perf_counter

import numpy as np

from .. import __version__
from ..surrogate.data import (Dataset, Problem, Sample, grids, group_key, number,
                              numeric, require)
from .design import select
from .pod import PodGP


@dataclass(frozen=True)
class Case:
    id: str
    group: tuple
    split: str
    parameters: dict


@dataclass(frozen=True)
class Observation:
    """Echo the actual case and field contract, plus check outcomes and source identity."""
    case: Case
    problem: Problem
    fields: dict
    checks: dict
    source: dict


@dataclass(frozen=True)
class Policy:
    initial: int
    batch: int
    budget: int  # Training solves only. Validation and test are separately charged.
    checks: tuple[str, ...]
    strategy: str = 'active'
    seed: int = 0
    tolerance: float | None = None  # Worst validation-case RMSE in common field units.
    max_array_mib: int = 512

    def __post_init__(self):
        require(all(type(k) is int and k > 0 for k in
                    (self.initial, self.batch, self.budget, self.max_array_mib))
                and 2 <= self.initial <= self.budget, 'Invalid training budget')
        require(type(self.seed) is int and self.seed >= 0, 'Invalid seed')
        require(self.strategy in ('random', 'maximin', 'active', 'physics'), 'Invalid selection strategy')
        require(isinstance(self.checks, (tuple, list)) and self.checks
                and all(isinstance(k, str) and k.strip() for k in self.checks)
                and len(set(self.checks)) == len(self.checks), 'Require explicit quality checks')
        object.__setattr__(self, 'checks', tuple(self.checks))
        if self.tolerance is not None:
            require(number(self.tolerance) >= 0, 'Invalid validation tolerance')


def make_cases(problem, *, train, validation, test):
    """For one group per condition. Use explicit Case rows for other physical keys."""
    rows = []
    keys = list(problem.parameters)
    for role, matrix in [('train', train), ('validation', validation), ('test', test)]:
        for i, row in enumerate(matrix):
            key = group_key(tuple(row))
            require(len(key) == len(keys), 'Design dimension does not match parameters')
            rows.append(Case(f'{role}-{i+1:05}', key, role, dict(zip(keys, key))))
    return _validated(problem, rows)


def _validated(p, rows):
    require(not p.inputs and p.parameters and set(p.bounds) == set(p.parameters),
            'Require scalar parameters with explicit bounds, no spatial input channels')
    require(len(set(p.fields.values())) == 1, 'Scale different field units separately before fitting')
    ids, owners, features = set(), set(), set()
    result = []
    for c in rows:
        require(isinstance(c.id, str) and c.id.strip() and c.id == c.id.strip()
                and c.id not in ids, 'Duplicate or invalid case ID')
        group, params = group_key(c.group), numeric(c.parameters, p.parameters)
        require(group not in owners, 'Group leakage or multiple rows per physical group')
        require(tuple(params.values()) not in features, 'Duplicate feature vector')
        for name, v in params.items():
            lo, hi = p.bounds[name]
            require(lo <= v <= hi, f'{c.id} outside bounds of {name}')
        result.append(Case(c.id, group, c.split, params))
        ids.add(c.id)
        owners.add(group)
        features.add(tuple(params.values()))
    require(len({len(g) for g in owners}) == 1, 'Group width mismatch')
    require({r.split for r in result} == {'train', 'validation', 'test'}, 'Require all three splits')
    return tuple(result)


def _sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _write(path, value):
    text = json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)
    with path.open('x', encoding='utf8') as f:
        f.write(text)
    return _sha(path)


def _x(rows):
    return np.array([list(c.parameters.values()) for c in rows], dtype=float)


def _fields(problem, y):
    return {k: y[..., i] for i, k in enumerate(problem.fields)}


def _collect(folder, problem, policy, cases, observe):
    arrays = []
    for case in cases:
        record = {'id': case.id, 'split': case.split}
        t = perf_counter()
        try:
            obs = observe(Case(case.id, case.group, case.split, dict(case.parameters)))
            require(isinstance(obs, Observation), 'Expected Observation')
            require(obs.case == case and numeric(obs.case.parameters, problem.parameters) == case.parameters
                    and group_key(obs.case.group) == case.group and obs.problem.describe() == problem.describe(),
                    f'{case.id} misbound condition, grid or units')
            # A snapshot keeps subsequent calls from changing earlier receipts.
            evidence = json.loads(json.dumps([obs.checks, obs.source], allow_nan=False))
            checks, source = evidence
            record.update(checks=checks, source=source)
            require(isinstance(source, dict) and all(isinstance(source.get(k), str) and source[k].strip()
                    for k in ('version', 'sha256', 'run_id'))
                    and re.fullmatch('[a-f0-9]{64}', source['sha256']), 'Missing version/run/digest')
            require(isinstance(checks, dict) and set(policy.checks) <= checks.keys()
                    and all(v is True for v in checks.values()), f'{case.id} failed quality checks')
            values = grids(obs.fields, problem.fields, problem.shape)
            y = np.stack(list(values.values()), axis=-1)
            record.update(accepted=True, field_sha256=hashlib.sha256(y.astype('<f8').tobytes()).hexdigest())
            arrays.append(y)
        except Exception as exc:
            record.update(accepted=False, error=str(exc))
            raise
        finally:
            record['seconds'] = perf_counter() - t
            with (folder / 'calls.jsonl').open('a', encoding='utf8') as f:
                f.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + '\n')
    return np.stack(arrays)


def _arrays(path, **arrays):
    with path.open('xb') as f:
        np.savez(f, **arrays)
    return _sha(path)


def _estimate(problem, policy, pool, other):
    # Preflight heuristic, not a bound on LAPACK workspace, the provider or the OS.
    n, f = policy.budget, math.prod(problem.shape) * len(problem.fields)
    return math.ceil(8 * (f * (10*n + 5*other + 3*min(32, pool))
                          + 10*n*n + 5*n*pool + pool*len(problem.parameters)*4) / 2**20)


def fit_study(problem, cases, policy, observe, output, *, residual=None, provenance=None):
    """Select training groups, fit and freeze predictions. Never ask observe for test labels."""
    t0 = perf_counter()
    p = Problem.restore(problem.describe())
    rows = _validated(p, cases)
    train, val, test = ([r for r in rows if r.split == s] for s in ('train', 'validation', 'test'))
    require(policy.budget <= len(train), 'Training budget exceeds unique pool')
    require(policy.strategy != 'physics' or callable(residual), 'Missing physics residual callback')
    estimate = _estimate(p, policy, len(train), len(val) + len(test))
    require(estimate <= policy.max_array_mib, f'Estimated array working space {estimate} MiB exceeds budget')
    x, xv, xt = map(_x, (train, val, test))
    require(all(((a >= x.min(0)) & (a <= x.max(0))).all() for a in (xv, xt)),
            'Evaluation outside training candidate box')
    dest = Path(output)
    dest.mkdir(parents=True, exist_ok=False)
    plan = dict(problem=p.describe(), cases=[asdict(c) for c in rows], policy=asdict(policy),
                provenance=provenance or {}, estimated_array_mib=estimate,
                environment=dict(open=__version__, numpy=np.__version__, python=platform.python_version()))
    plan_sha = _write(dest / 'plan.json', plan)
    selected, history, labels = [], [], []
    while len(selected) < policy.budget:
        n = min(policy.initial if not selected else policy.batch, policy.budget - len(selected))
        opts = {}
        if selected and policy.strategy in ('active', 'physics'):
            opts['uncertainty'] = model.uncertainty(x)
            if policy.strategy == 'physics':
                # Only input parameters and predicted grids reach the caller's residual.
                scores = []
                for start in range(0, len(train), 32):
                    z = x[start:start + 32].copy()
                    score = np.asarray(residual(z, model.predict(z)))
                    require(score.shape == (len(z),) and score.dtype.kind in 'fiu'
                            and np.isfinite(score).all() and (score >= 0).all(),
                            'Expected one finite nonnegative residual per candidate')
                    scores.extend(score.tolist())
                opts['residual'] = np.asarray(scores)
        added = select(x, selected, n, strategy=policy.strategy, seed=policy.seed + len(history), **opts)
        chosen = [train[i] for i in added]
        step = dict(added=[c.id for c in chosen], **{k: v.tolist() for k, v in opts.items()})
        _write(dest / f'proposal-{len(history):03}.json', step)
        labels.append(_collect(dest, p, policy, chosen, observe))
        selected.extend(added)
        y = np.concatenate(labels)
        start = perf_counter()
        model = PodGP.fit(x[selected], y)
        fit_time = perf_counter() - start
        if not history:
            yv = _collect(dest, p, policy, val, observe)
        errors = (model.predict(xv) - yv).reshape(len(val), -1)
        worst = float(np.sqrt(np.mean(errors**2, axis=1)).max())
        history.append(dict(**step, count=len(selected), fit_seconds=fit_time, model=model.describe(),
                            validation_max_rmse=worst))
        if policy.tolerance is not None and worst <= policy.tolerance:
            break

    weight = dest / 'pod.npz'
    model_sha = model.save(weight)
    loaded = PodGP.load(weight, expected_sha256=model_sha)
    prediction = loaded.predict(xt)
    require(np.allclose(prediction, model.predict(xt), rtol=1e-12, atol=1e-12), 'Reload mismatch')
    dev_sha = _arrays(dest / 'development.npz', train=y, validation=yv)
    pred_sha = _arrays(dest / 'predictions.npz', test=prediction)
    calls = (dest / 'calls.jsonl').read_bytes()
    return _write(dest / 'freeze.json', dict(
        plan=plan_sha, model=model_sha, predictions=pred_sha, development=dev_sha,
        calls_sha256=hashlib.sha256(calls).hexdigest(), calls_bytes=len(calls),
        train_ids=[train[i].id for i in selected], validation_ids=[c.id for c in val],
        test_ids=[c.id for c in test], history=history, development_seconds=perf_counter()-t0,
        validation_met=None if policy.tolerance is None else worst <= policy.tolerance))


def _reopen(folder, pin):
    require(_sha(folder/'freeze.json') == pin, 'Untrusted or changed freeze')
    frozen = json.loads((folder/'freeze.json').read_bytes())
    for filename, key in [('plan.json', 'plan'), ('development.npz', 'development'),
                          ('predictions.npz', 'predictions')]:
        require(_sha(folder/filename) == frozen[key], f'Changed {filename}')
    calls = (folder/'calls.jsonl').read_bytes()[:frozen['calls_bytes']]
    require(hashlib.sha256(calls).hexdigest() == frozen['calls_sha256'], 'Changed development receipts')
    plan = json.loads((folder/'plan.json').read_bytes())
    problem = Problem.restore(plan['problem'])
    rows = _validated(problem, [Case(**r) for r in plan['cases']])
    model = PodGP.load(folder/'pod.npz', expected_sha256=frozen['model'])
    return problem, rows, Policy(**plan['policy']), frozen, model


def predict(folder, pin, parameters, *, units, feasible=None):
    """Caller must supply any joint feasibility constraint beyond the training box."""
    p, _, _, _, model = _reopen(Path(folder), pin)
    require(units == p.parameters, 'Parameter unit mismatch')
    values = numeric(parameters, p.parameters)
    if feasible is not None:
        allowed = feasible(dict(values))
        require(isinstance(allowed, (bool, np.bool_)) and allowed, 'Infeasible parameter combination')
    return _fields(p, model.predict([list(values.values())])[0])


def score_study(output, pin, observe):
    """Open a frozen study once. Return Open Dataset and matching predictions in test order."""
    dest = Path(output)
    p, rows, policy, frozen, model = _reopen(dest, pin)
    require((dest/'calls.jsonl').stat().st_size == frozen['calls_bytes'] and not (dest/'report.json').exists(),
            'Scoring already attempted. Use a fresh study')
    by_id = {c.id: c for c in rows}
    test = [by_id[k] for k in frozen['test_ids']]
    with np.load(dest/'predictions.npz', allow_pickle=False) as archive:
        prediction = archive['test']
    require(np.allclose(model.predict(_x(test)), prediction, rtol=1e-10, atol=1e-10),
            'Cold prediction mismatch')
    with np.load(dest/'development.npz', allow_pickle=False) as archive:
        labels = {k: archive[k] for k in ('train', 'validation')}
    # An exclusive marker prevents two concurrent scorers both invoking a costly provider.
    _write(dest/'scoring.json', {'freeze_sha256': pin})
    labels['test'] = _collect(dest, p, policy, test, observe)
    _arrays(dest/'reference.npz', test=labels['test'])
    samples = []
    for role, arrays in labels.items():
        for ident, fields in zip(frozen[role + '_ids'], arrays, strict=True):
            c = by_id[ident]
            samples.append(Sample(c.id, c.group, c.split, c.parameters, _fields(p, fields)))
    calls = [json.loads(line) for line in (dest/'calls.jsonl').read_bytes().splitlines()]
    dataset = Dataset(p, samples, {'study': pin, 'observations': calls})
    rmse = np.sqrt(np.mean((prediction - labels['test'])**2, axis=(1, 2, 3)))
    _write(dest/'report.json', dict(
        freeze_sha256=pin, dataset_sha256=dataset.fingerprint,
        reference_sha256=_sha(dest/'reference.npz'), units=next(iter(p.fields.values())),
        test_rmse_by_id=dict(zip(frozen['test_ids'], rmse.tolist())),
        test_max_rmse=float(rmse.max()), test_mean_rmse=float(rmse.mean()),
        worst_id=test[int(rmse.argmax())].id, training_count=len(labels['train']),
        validation_count=len(labels['validation']), test_count=len(test), total_calls=len(calls)))
    return dataset, prediction
