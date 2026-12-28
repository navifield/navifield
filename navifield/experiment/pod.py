"""NumPy-only proper orthogonal decomposition and Gaussian process regression.

This is a small-data model. Training costs include a thin SVD of the snapshot
matrix and dense n-by-n Cholesky factorizations. Provide training rows only
and use commensurate, aligned output components (Euclidean snapshot norm).
The caller owns feature ordering, physical units and group isolation.
"""

from dataclasses import dataclass
import hashlib
import io
from pathlib import Path

import numpy as np


def _numeric(value):
    a = np.asarray(value)
    if not a.size or a.dtype.kind not in 'iuf':
        raise ValueError('Expected a nonempty real numeric array')
    a = np.asarray(a, dtype=np.float64)
    if not np.isfinite(a).all():
        raise ValueError('Values must be finite')
    return a


def _scale(x, low, high):
    span = high - low
    return (x - low) / np.where(span == 0, 1., span)


def _distance2(a, b):
    # Keep the temporary memory proportional to the pair count.
    d = np.zeros((len(a), len(b)))
    for u, v in zip(a.T, b.T, strict=True):
        d += (u[:, None] - v) ** 2
    return d


def _affine(x):
    return np.column_stack((np.ones(len(x)), x))


def _kernel(d2, length):
    return np.exp(-0.5 * d2 / length**2)


def _gp(z, coeff, nugget):
    # An OLS trend reproduces affine retained modes in a full-rank design.
    design = _affine(z)
    if not coeff.size:
        L = np.linalg.cholesky(_kernel(_distance2(z, z), 0.5) + nugget * np.eye(len(z)))
        return np.empty((design.shape[1], 0)), 0.5, L, coeff
    amplitude = np.abs(coeff).max()
    coeff = coeff / amplitude
    # Do not fit an unbounded trend in nearly unidentifiable directions.
    trend = np.linalg.lstsq(design, coeff, rcond=1e-6)[0]
    # With correlated inputs an apparently perfect OLS fit can yield huge
    # coefficients even above the singular-value cutoff. Bound the range of
    # the trend over the entire unit box relative to the largest training
    # coefficient. Leave variation to the kernel when the trend is unstable.
    if np.abs(trend[1:]).sum(axis=0).max() > 10.:
        trend[1:] = 0.
        trend[0] = coeff.mean(axis=0)
    residual = coeff - design @ trend
    d2 = _distance2(z, z)
    regularizer = nugget * np.eye(len(z))
    # Profile the common GP amplitude out of the residual log likelihood.
    # With no informative residual, pick a fixed design-space length.
    flat = np.linalg.norm(residual) <= 1e-12 * np.linalg.norm(coeff)
    lengths = (0.5,) if flat else np.geomspace(0.05, 4., 17)
    best = np.inf
    for length in lengths:
        factor = np.linalg.cholesky(_kernel(d2, length) + regularizer)
        whitened = np.linalg.solve(factor, residual)
        score = 0. if flat else (2 * np.log(factor.diagonal()).sum()
                                 + len(z) * np.log((whitened ** 2).sum()))
        if score < best:
            best, chosen, chol, white = score, float(length), factor, whitened
    return trend * amplitude, chosen, chol, np.linalg.solve(chol.T, white) * amplitude


@dataclass(frozen=True)
class PodGP:
    """Train with fit(x, y). A scalar response uses at most one mode."""

    x: np.ndarray
    mean: np.ndarray
    basis: np.ndarray
    trend: np.ndarray
    alpha: np.ndarray
    chol: np.ndarray
    length_scale: float
    energy: float
    captured_energy: float
    max_rank: int | None
    nugget: float

    @classmethod
    def fit(cls, x, y, *, energy=0.9999999999, max_rank=None, nugget=1e-10):
        """Fit [n,d] parameters and [n,...] fields using only the n supplied rows.

        The rank cap takes precedence over the fraction of centered snapshot
        energy requested. A truncated basis has irreducible projection error.
        """
        x, y = _numeric(x), _numeric(y)
        if x.ndim != 2 or len(x) < 2 or not y.ndim or len(x) != len(y):
            raise ValueError('Expected x[n,d], y[n,...] with n >= 2')
        if len(np.unique(x, axis=0)) != len(x):
            raise ValueError('Duplicate training input')
        if type(energy) not in (int, float) or not 0 < energy <= 1:
            raise ValueError('energy must lie in (0,1]')
        if max_rank is not None and (type(max_rank) is not int or not 1 <= max_rank < 2**53):
            raise ValueError('max_rank must be a positive integer')
        if type(nugget) not in (int, float) or not 1e-14 <= nugget <= 1:
            raise ValueError('nugget must lie in [1e-14,1]')

        # Offset before centering so constant data has exactly zero rank.
        with np.errstate(over='raise', invalid='raise'):
            z = _scale(x, x.min(0), x.max(0))
            mean = np.asarray(y[0] + (y - y[0]).mean(0))
            snapshots = (y - mean).reshape(len(x), -1)
            _, sigma, vt = np.linalg.svd(snapshots, full_matrices=False)
            rank, captured = 0, 1.
            if sigma[0] > 0:
                cumulative = np.cumsum((sigma / sigma[0]) ** 2)
                cumulative /= cumulative[-1]
                rank = min(max_rank or len(sigma), int(np.searchsorted(cumulative, energy)) + 1)
                captured = float(cumulative[rank - 1])
            basis = vt[:rank].copy()
            coeff = snapshots @ basis.T
            trend, length, chol, alpha = _gp(z, coeff, nugget)
        return cls(x.copy(), mean, basis, trend, alpha, chol, length, energy, captured,
                   max_rank, nugget)

    def __post_init__(self):
        n, d = self.x.shape
        rank = len(self.basis)
        if (n < 2 or not d or not self.mean.size or rank > min(n, self.mean.size)
                or self.basis.shape != (rank, self.mean.size) or self.trend.shape != (d + 1, rank)
                or self.alpha.shape != (n, rank) or self.chol.shape != (n, n)
                or not (self.chol.diagonal() > 0).all() or not 0 < self.length_scale <= 4
                or not 0 < self.energy <= 1 or not 0 < self.captured_energy <= 1
                or not 1e-14 <= self.nugget <= 1
                or (self.max_rank is not None and self.max_rank < max(1, rank))):
            raise ValueError('Invalid POD-GP state')
        for a in self._arrays().values():
            if a.dtype != np.float64 or not np.isfinite(a).all():
                raise ValueError('Invalid POD-GP array')
            a.setflags(write=False)

    def _arrays(self):
        return dict(x=self.x, mean=self.mean, basis=self.basis, trend=self.trend,
                    alpha=self.alpha, chol=self.chol)

    def _query(self, x, *, check_bounds):
        x = _numeric(x)
        if x.ndim != 2 or x.shape[1] != self.x.shape[1]:
            raise ValueError('Expected query matrix with training feature count')
        low, high = self.x.min(0), self.x.max(0)
        if check_bounds and ((x < low).any() or (x > high).any()):
            raise ValueError('Query outside training axis bounds')
        z = _scale(x, low, high)
        return z, _kernel(_distance2(z, _scale(self.x, low, high)), self.length_scale)

    def predict(self, x):
        """Predict within each training axis range. Joint feasibility is external."""
        z, kernel = self._query(x, check_bounds=True)
        coeff = _affine(z) @ self.trend + kernel @ self.alpha
        result = (coeff @ self.basis).reshape((len(z), *self.mean.shape)) + self.mean
        if not np.isfinite(result).all():
            raise ValueError('Non-finite prediction')
        return result

    def uncertainty(self, x):
        """Unit-prior latent GP SD for acquisition, even beyond training bounds.

        This omits trend uncertainty and discarded modes. It is a design
        indicator, with no calibration to physical units or predictive error.
        """
        _, kernel = self._query(x, check_bounds=False)
        weights = np.linalg.solve(self.chol, kernel.T)
        return np.sqrt(np.maximum(0., 1. - (weights ** 2).sum(axis=0)))

    def describe(self):
        return dict(schema='navifield.pod-gp/1', kernel='rbf', trend='affine_ols' if np.any(self.trend[1:]) else 'constant',
                    trend_rcond=1e-6, trend_range_cap=10.,
                    length_scale=self.length_scale, nugget=self.nugget, rank=len(self.basis),
                    max_rank=self.max_rank, energy=self.energy, captured_energy=self.captured_energy,
                    n_train=len(self.x), input_min=self.x.min(0).tolist(), input_max=self.x.max(0).tolist(),
                    output_shape=list(self.mean.shape))

    def save(self, path):
        """Write a new NPZ and return the digest to pin outside the model."""
        config = [1, self.length_scale, self.energy, self.captured_energy, self.max_rank or 0, self.nugget]
        buffer = io.BytesIO()
        np.savez(buffer, config=config, **self._arrays())
        data = buffer.getvalue()
        with Path(path).open('xb') as f:
            f.write(data)
        return hashlib.sha256(data).hexdigest()

    @classmethod
    def load(cls, path, *, expected_sha256):
        data = Path(path).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected_sha256:
            raise ValueError('POD-GP SHA256 mismatch')
        with np.load(io.BytesIO(data), allow_pickle=False) as state:
            keys = ('x', 'mean', 'basis', 'trend', 'alpha', 'chol')
            if sorted(state.files) != sorted((*keys, 'config')):
                raise ValueError('Unexpected POD-GP artifact')
            version, length, energy, captured, cap, nugget = state['config'].tolist()
            if version != 1 or not float(cap).is_integer():
                raise ValueError('Unexpected POD-GP configuration')
            return cls(*(state[k] for k in keys), length, energy, captured, int(cap) or None, nugget)
