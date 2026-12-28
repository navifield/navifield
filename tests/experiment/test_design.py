"""Finite-pool and prospective design checks without training a solver."""
import pytest

np = pytest.importorskip('numpy')

from navifield.experiment.design import design, factorial, select


def test_lhs_counts_every_stratum_once_and_keeps_global_rng():
    bounds = [(-2, 14), (0, 4), (8, 16)]
    state = np.random.get_state()
    rows = design(bounds, 16, seed=19)
    np.testing.assert_array_equal(rows, design(bounds, 16, seed=19))
    assert not np.array_equal(rows, design(bounds, 16, seed=20))
    np.testing.assert_array_equal(state[1], np.random.get_state()[1])
    strata = np.floor(16 * (rows - [-2, 0, 8]) / [16, 4, 8])
    np.testing.assert_array_equal(np.sort(strata, axis=0), np.repeat(np.arange(16)[:, None], 3, axis=1))


def test_optional_sobol():
    pytest.importorskip('scipy.stats')
    bounds = [(0, 1), (1, 2)]
    small = design(bounds, 4, method='sobol', seed=7)
    large = design(bounds, 16, method='sobol', seed=7)
    np.testing.assert_array_equal(small, large[:4])


@pytest.mark.parametrize('method', ['lhs', 'random', 'sobol'])
def test_coupled_constraints(method):
    if method == 'sobol':
        pytest.importorskip('scipy.stats')
    rows = design([(0, 2), (0, 2)], 16, method=method, feasible=lambda x: x.sum() <= 1)
    assert rows.shape == (16, 2)
    assert len(np.unique(rows, axis=0)) == 16 and np.all(rows.sum(axis=1) <= 1)


def test_factorial_order_constraints_and_budget():
    rows = factorial([[3, 2, 0], [8, 9]], feasible=lambda x: x[0] + x[1] <= 10)
    np.testing.assert_array_equal(rows, [[2, 8], [0, 8], [0, 9]])
    with pytest.raises(ValueError, match='max_points'):
        factorial([[0, 1]] * 50)
    with pytest.raises(ValueError, match='distinct'):
        factorial([[0, 0]])
    with pytest.raises(ValueError, match='No feasible'):
        factorial([[0, 1]], feasible=lambda x: False)


@pytest.mark.parametrize('bounds,n,kwargs', [
    ([], 2, {}), ([[0, 0]], 2, {}), ([[2, -1]], 2, {}), ([[0, np.inf]], 2, {}),
    ([[0, 1]], 0, {}), ([[0, 1]], True, {}), ([[0, 1]], 1.1, {}),
    ([[0, 1]], 3, dict(method='sobol')), ([[0, 1]], 3, dict(method='unknown')),
    ([[0, 1]], 3, dict(seed=-1)), ([[0, 1]], 2, dict(feasible=lambda row: False)),
    ([[0, 1]], 2, dict(feasible=lambda row: 'yes')),
])
def test_invalid_design(bounds, n, kwargs):
    with pytest.raises(ValueError):
        design(bounds, n, **kwargs)


@pytest.mark.parametrize('strategy', ['random', 'maximin', 'active', 'physics'])
def test_anchors_and_no_repeats(strategy):
    x = factorial([[-5, 0, 5], [20, 31, 47], [1, 1.2, 1.5]])
    first = select(x, [], 7, strategy=strategy, seed=12)
    assert first == select(x, [], 7, strategy=strategy, seed=12)
    if strategy in ('active', 'physics'):
        assert first == select(x, [], 7, strategy='maximin', seed=12)
    np.testing.assert_array_equal(x[first].min(axis=0), x.min(axis=0))
    np.testing.assert_array_equal(x[first].max(axis=0), x.max(axis=0))
    later = select(x, first, len(x) - 7, strategy=strategy, seed=12,
                   uncertainty=np.zeros(len(x)), residual=np.ones(len(x)))
    assert sorted(first + later) == list(range(len(x)))


def test_sequential_distance_update_and_effect_of_model_scores():
    x = np.array([[0], [2], [3], [5], [8], [10]])
    selected = [0, 5]
    first, second = select(x, selected, 2, strategy='maximin')
    assert first == 3 and second in (1, 2, 4)
    # An enormous proxy on an acquired row must not dilute the scores.
    u = [1e8, 1, 0, 0, 0, 0]
    assert select(x, selected, 1, strategy='active', uncertainty=u) == [1]
    r = [0, 0, 0, 0, 1, 0]
    assert select(x, selected, 1, strategy='physics', uncertainty=[0] * 6, residual=r) == [3]
    r = [0, 0, 1, 0, 0, 0]
    assert select(x, selected, 1, strategy='physics', uncertainty=[0] * 6, residual=r) == [2]
    assert selected == [0, 5]


def test_batch_diversity_and_affine_invariance():
    x = np.array([[0, 0], [4, 4], [5, 5], [7, 7], [10, 10]])
    for scale in ([1, 1], [1e-3, 1e6]):
        points = x * scale
        # After selecting the center, 7 lies farther from the enlarged
        # design than 4. A frozen top-two acquisition would pick 4 instead.
        assert select(points, [0, 4], 2, strategy='maximin') == [2, 3]
        assert select(points, [0, 4], 2, strategy='active', uncertainty=np.ones(5)) == [2, 3]


def test_invalid_candidates_and_anchors():
    for x in ([[1, 0], [2, 0]], [[0], [1], [0]], [[np.nan], [2]], [[1j], [2]], []):
        with pytest.raises(ValueError):
            select(x, [], 2, strategy='maximin')
    with pytest.raises(ValueError, match='extrema'):
        select([[0, 1], [1, 0], [2, 2]], [], 2, strategy='random')


@pytest.mark.parametrize('prior,count,kwargs', [
    ([0, 0], 1, {}), ([True], 1, {}), ([-1], 1, {}), ([4], 1, {}),
    ([1], 3, {}), ([0], 0, {}), ([1], 1, dict(strategy='bad')),
    ([0], 1, dict(strategy='active')), ([0], 1, dict(strategy='active', uncertainty=[1, 2])),
    ([0], 1, dict(strategy='active', uncertainty=[1, 2, -1])),
    ([0], 1, dict(strategy='physics', uncertainty=[1, 2, 0])),
    ([0], 1, dict(strategy='physics', uncertainty=[1, 2, 0], residual=[0, np.inf, 0])),
])
def test_invalid_selection(prior, count, kwargs):
    with pytest.raises(ValueError):
        select([[0], [1], [2]], prior, count, **{'strategy': 'random', **kwargs})
