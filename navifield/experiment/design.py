"""CPU designs and sequential selection. The pool contains only eligible groups.

No labels or validation/test rows belong in this module. The caller supplies
pre-solve features and, optionally, scores from a model fit to acquired rows.
"""
from __future__ import annotations

import itertools
import math
from numbers import Integral

import numpy as np


def _integer(value, name, low=1):
    if isinstance(value, bool) or not isinstance(value, Integral) or value < low:
        raise ValueError(f'{name} must be an integer >= {low}')
    return int(value)


def _numbers(values, name):
    a = np.asarray(values)
    if a.dtype.kind not in 'iuf':
        raise ValueError(f'{name} must be finite real numbers')
    with np.errstate(over='ignore'):
        a = a.astype(np.float64, copy=False)
    if not np.isfinite(a).all():
        raise ValueError(f'{name} must be finite real numbers')
    return a


def _span(lo, hi):
    with np.errstate(over='ignore'):
        width = hi - lo
    if not np.isfinite(width).all() or np.any(width <= 0):
        raise ValueError('Each axis needs a positive finite span. Remove fixed parameters.')
    return width


def _accepted(row, feasible):
    if feasible is None:
        return True
    if not callable(feasible):
        raise ValueError('feasible must be a callable')
    result = feasible(row.copy())
    if not isinstance(result, (bool, np.bool_)):
        raise ValueError('feasible must return one Boolean per candidate')
    return bool(result)


def design(bounds, n, *, method='lhs', seed=0, feasible=None):
    """Draw n distinct rows from (lower, upper) bounds in physical units.

    LHS independently permutes n equal strata on each axis. Scrambled Sobol
    requires SciPy and a power-of-two n. Filtering returns the first n feasible
    rows within 64 batches, without a guarantee of Latin strata or Sobol balance
    after rejection. Neither construction guarantees endpoints.
    """
    n = _integer(n, 'n')
    rng = np.random.default_rng(_integer(seed, 'seed', 0))
    limits = _numbers(bounds, 'bounds')
    if limits.ndim != 2 or limits.shape[1] != 2 or not len(limits):
        raise ValueError('bounds must contain at least one (lower, upper) pair')
    lo, hi = limits.T
    span = _span(lo, hi)
    d = len(lo)
    if method == 'sobol':
        if n & (n - 1):
            raise ValueError('Sobol n must be a power of two')
        try:
            from scipy.stats import qmc
        except ImportError as exc:
            raise ImportError('Sobol requires optional SciPy. LHS and random need NumPy only.') from exc
        engine = qmc.Sobol(d, scramble=True, seed=rng)
    elif method not in ('lhs', 'random'):
        raise ValueError('method must be lhs, random or sobol')

    accepted = []
    seen = set()
    for batch in range(64 if feasible is not None else 1):
        if method == 'sobol':
            u = engine.random(n) if batch else engine.random_base2(n.bit_length() - 1)
        else:
            u = rng.random((n, d))
            if method == 'lhs':
                for j in range(d):
                    u[:, j] = (rng.permutation(n) + u[:, j]) / n
        for row in lo + u * span:
            key = tuple(row)
            if key not in seen and _accepted(row, feasible):
                accepted.append(row.copy())
                seen.add(key)
                if len(accepted) == n:
                    return np.stack(accepted)
    raise ValueError(f'Only {len(accepted)}/{n} distinct feasible points. Check bounds and constraints.')


def factorial(levels, *, feasible=None, max_points=1_000_000):
    """Enumerate explicit levels in input axis order, last axis fastest.

    max_points limits the unfiltered Cartesian product before materialization.
    """
    axes = [_numbers(values, 'levels') for values in levels]
    if not axes or any(a.ndim != 1 or len(a) < 2 or len(np.unique(a)) != len(a) for a in axes):
        raise ValueError('Each axis needs at least two distinct levels without repeats')
    if math.prod(map(len, axes)) > _integer(max_points, 'max_points'):
        raise ValueError('Factorial design exceeds max_points')
    rows = [row for row in itertools.product(*axes) if _accepted(np.asarray(row), feasible)]
    if not rows:
        raise ValueError('No feasible factorial points')
    return np.asarray(rows)


def _scores(values, name, available):
    a = _numbers(values, name)
    if a.shape != available.shape or np.any(a < 0):
        raise ValueError(f'{name} must be a nonnegative vector of pool length')
    lower, upper = a[available].min(), a[available].max()
    result = np.zeros(len(a))
    if upper > lower:
        result[available] = (a[available] - lower) / (upper - lower)
    return result


def select(x, selected, count, *, strategy, seed=0, uncertainty=None, residual=None):
    """Return count NEW integer indices into a finite, distinct N by d pool.

    With no acquired rows, greedily cover all marginal extrema, then sample
    randomly for random or by maximin for all other strategies. This ensures
    marginal coverage only. Resolve ties in a seeded random order.

    Subsequent active batches use .5D + .5U, physics uses .5D + .25U + .25R.
    D is distance to the nearest selected row in unit-range coordinates,
    divided by the maximum distance and refreshed for each pick. U (model
    uncertainty proxy) and R (predicted physics violation) are nonnegative
    pool vectors scaled to [0,1] over unselected rows at batch start. Constant
    scores contribute zero. Neither score establishes actual prediction error.
    """
    if strategy not in ('random', 'maximin', 'active', 'physics'):
        raise ValueError('Unknown selection strategy')
    x = _numbers(x, 'x')
    if x.ndim != 2 or not x.size or len(np.unique(x, axis=0)) != len(x):
        raise ValueError('Expected distinct candidate rows in a nonempty matrix')
    low = x.min(axis=0)
    width = _span(low, x.max(axis=0))
    z = (x - low) / width
    n = len(z)
    count = _integer(count, 'count')
    rng = np.random.default_rng(_integer(seed, 'seed', 0))
    prior = [_integer(i, 'index', 0) for i in selected]
    if len(set(prior)) != len(prior) or any(i >= n for i in prior):
        raise ValueError('Invalid or repeated selected indices')
    if count > n - len(prior):
        raise ValueError('Selection budget exceeds remaining pool')
    available = np.ones(n, dtype=bool)
    available[prior] = False
    order = rng.permutation(n)
    picks = []
    if not prior:
        # Greedy set cover can include several extrema in a single solve.
        uncovered = np.column_stack((x == low, x == x.max(axis=0)))
        while uncovered.any():
            if len(picks) == count:
                raise ValueError('Increase initial budget to cover all axis extrema')
            i = int(order[uncovered.sum(axis=1)[order].argmax()])
            picks.append(i)
            available[i] = False
            uncovered[:, uncovered[i].copy()] = False

    if strategy == 'random':
        remaining = order[available[order]]
        return picks + remaining[:count - len(picks)].tolist()

    bonus = np.zeros(n)
    if prior and strategy in ('active', 'physics'):
        bonus = _scores(uncertainty, 'uncertainty', available)
        if strategy == 'physics':
            bonus = (bonus + _scores(residual, 'residual', available)) / 2

    nearest = np.full(n, np.inf)
    for i in prior + picks:
        nearest = np.minimum(nearest, np.linalg.norm(z - z[i], axis=1))
    while len(picks) < count:
        scale = nearest.max()
        if scale == 0:
            raise ValueError('Candidate distances collapsed at float64 precision')
        score = nearest / scale + bonus
        score[~available] = -np.inf
        i = int(order[score[order].argmax()])
        picks.append(i)
        available[i] = False
        nearest = np.minimum(nearest, np.linalg.norm(z - z[i], axis=1))
    return picks
