"""Generate an Open training set on a laptop using NumPy.

Run: py -3.12 -B -m examples.surrogates.plate_study NEW_DIRECTORY

Synthetic numerical exercise. A stationary 1.2 m by 0.75 m plate with no
through-thickness gradients has four edges at 300 K. Solve -k Laplacian(T)
= q(x,y) in W/m^3 at interior nodes. The Gaussian source moves with x0 and
the constant conductivity k varies across solves. The finite-difference
residual checks this discretization only. No physical measurements are used.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from navifield.experiment import (
    Observation, Policy, capture_dataset, design, factorial, fit_study, make_cases, score_study,
)
from navifield.surrogate import Problem


VERSION = 'plate-fd-v1'
X, Y = np.linspace(0., 1.2, 11), np.linspace(0., 0.75, 8)
DX, DY = X[1], Y[1]
EDGE_K = 300.
PEAK_W_M3 = 5000.
PROBLEM = Problem(
    parameters={'conductivity': 'W/(m K)', 'source_x': 'm'},
    bounds={'conductivity': (4., 15.), 'source_x': (0.25, 0.95)},
    axes={'x': 'm', 'y': 'm'}, coordinates=(X, Y), fields={'temperature': 'K'},
    scope='Synthetic steady conduction, five-point stencil, 300 K edges, Gaussian heating '
          '5000 W/m^3 peak, sigma 0.13 m, center (source_x, 0.30 m). No measurements.',
)


def _source(x0):
    r2 = (X[1:-1, None] - x0)**2 + (Y[None, 1:-1] - 0.30)**2
    return PEAK_W_M3 * np.exp(-r2 / (2 * 0.13**2))


def _operator(n, h):
    return (2 * np.eye(n) - np.eye(n, k=1) - np.eye(n, k=-1)) / h**2


def solve(k, x0):
    """Solve for temperature rise from the isothermal boundary in kelvin."""
    q = _source(x0)
    nx, ny = q.shape
    a = np.kron(_operator(nx, DX), np.eye(ny)) + np.kron(np.eye(nx), _operator(ny, DY))
    rise = np.linalg.solve(k * a, q.ravel()).reshape(q.shape)
    return EDGE_K + np.pad(rise, 1)


def defect(k, x0, temperature):
    """Interior residual in W/m^3 evaluated independently of the dense matrix."""
    laplacian = (np.diff(temperature, n=2, axis=0)[:, 1:-1] / DX**2
                 + np.diff(temperature, n=2, axis=1)[1:-1, :] / DY**2)
    return -k * laplacian - _source(x0)


def acquisition_residual(x, predictions):
    # Candidate labels are unavailable here. Only probe model outputs.
    return np.array([np.sqrt(np.mean(defect(k, x0, t[..., 0])**2)) / PEAK_W_M3
                     for (k, x0), t in zip(x, predictions, strict=True)])


def observe(case):
    k, x0 = case.parameters['conductivity'], case.parameters['source_x']
    t = solve(k, x0)
    interior = float(np.max(np.abs(defect(k, x0, t))))
    boundary = float(np.max(np.abs(np.r_[t[[0, -1], :].ravel(), t[:, [0, -1]].ravel()] - EDGE_K)))
    digest = hashlib.sha256(np.asarray([k, x0], dtype='<f8').tobytes() + t.astype('<f8').tobytes())
    return Observation(
        case, PROBLEM, {'temperature': t},
        checks={'equation': interior <= 1e-10 * PEAK_W_M3, 'edges': boundary <= 1e-12,
                'no_undershoot': bool(t.min() >= EDGE_K)},
        source={'version': VERSION, 'run_id': case.id, 'sha256': digest.hexdigest(),
                'digest_layout': 'float64 LE [conductivity, source_x, temperature.ravel(C)]',
                'max_residual_W_m3': interior, 'max_edge_error_K': boundary},
    )


def run(output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    bounds = list(PROBLEM.bounds.values())
    # Only the training pool contains corners. New LHS draws reserve disjoint
    # whole conditions for validation and for post-freeze numerical scoring.
    cases = make_cases(
        PROBLEM, train=np.vstack([factorial(bounds), design(bounds, 32, seed=10)]),
        validation=design(bounds, 5, seed=11), test=design(bounds, 6, seed=12),
    )
    policy = Policy(initial=12, batch=4, budget=20, seed=13, strategy='physics',
                    checks=('equation', 'edges', 'no_undershoot'))
    study = output / 'study'
    pin = fit_study(
        PROBLEM, cases, policy, observe, study, residual=acquisition_residual,
        provenance={'version': VERSION, 'design': 'four corners plus 32 LHS, independent 5/6 LHS',
                    'lhs_seeds': [10, 11, 12], 'source_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                    'max_residual_W_m3': 1e-10 * PEAK_W_M3, 'max_edge_error_K': 1e-12},
    )
    dataset, _ = score_study(study, pin, observe)
    pins = capture_dataset(
        dataset, output / 'archive', identity='synthetic-plate', version=VERSION,
        citation='examples/surrogates/plate_study.py, NumPy finite differences', evidence_class='synthetic',
    )
    return {'evidence': 'synthetic numerical', 'study': json.loads((study / 'report.json').read_bytes()),
            'bundles': pins}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    print(json.dumps(run(parser.parse_args().output), indent=2))
