"""Synthetic CPU tests for the lightweight model. No solver or Torch needed."""

import hashlib
import json

import pytest

np = pytest.importorskip('numpy')

from navifield.experiment.pod import PodGP


def test_scalar_design_uncertainty_and_bounds():
    x = np.linspace(0., 1., 11)[:, None]
    y = np.sin(2 * np.pi * x[:, 0])
    model = PodGP.fit(x, y)
    assert model.describe()['rank'] == 1
    np.testing.assert_allclose(model.predict([[.25], [.75]]), [1, -1], atol=.005)
    # Compare the acquisition score with a direct covariance solve.
    candidate = np.array([[.2], [.95], [2.]])
    length = model.describe()['length_scale']
    k = np.exp(-.5 * ((x - x.T) / length) ** 2)
    c = np.exp(-.5 * ((x - candidate.T) / length) ** 2)
    factor = np.linalg.solve(k + np.eye(len(x)) * model.nugget, c)
    expected = np.sqrt(np.maximum(1 - (c * factor).sum(0), 0))
    actual = model.uncertainty(candidate)
    np.testing.assert_allclose(actual, expected, atol=1e-8)
    assert actual[0] < actual[-1]
    with pytest.raises(ValueError, match='outside'):
        model.predict(candidate)


def test_affine_multifield_rank_and_fit_inputs_are_training_only():
    x = np.array([[0, 9], [1, 9], [0, 12], [1, 12], [10, 80]], float)
    base = np.arange(12.).reshape(2, 3, 2)
    direction = np.stack((base, base[::-1]))
    y = 30. + (x @ direction.reshape(2, -1)).reshape((len(x), 2, 3, 2))
    model = PodGP.fit(x[:4], y[:4])
    limited = PodGP.fit(x[:4], y[:4], max_rank=1)
    summary = model.describe()
    assert summary['input_max'] == [1., 12.] and summary['rank'] == 2
    assert limited.describe()['captured_energy'] < summary['captured_energy']
    assert limited.describe()['rank'] == 1
    assert PodGP.fit(x[:4], y[:4], energy=0.8).describe()['rank'] == 1
    np.testing.assert_allclose(model.mean, y[:4].mean(0))
    with pytest.raises(ValueError, match='outside'):
        model.predict(x[-1:])
    # Caller-side mutation and withheld outliers never modify the fitted state.
    x[:] = -9
    y[:] = 1e25
    query = np.array([[.2, 10.]])
    expected = 30. + .2 * direction[0] + 10. * direction[1]
    np.testing.assert_allclose(model.predict(query)[0], expected, atol=1e-11)
    assert model.describe() == summary


@pytest.mark.parametrize('constant', [True, False])
@pytest.mark.parametrize('shape', [(), (3, 2)])
def test_save_restore_and_constant_axis(tmp_path, shape, constant):
    x = np.column_stack((np.arange(5), np.ones(5)))
    y = np.full((5, *shape), .7)
    if not constant:
        y[2] += 3
    model = PodGP.fit(x, y)
    assert model.describe()['rank'] == int(not constant)
    np.testing.assert_allclose(model.predict(x), y, atol=1e-6)
    with pytest.raises(ValueError, match='outside'):
        model.predict([[2., 1.1]])
    path = tmp_path / 'model.npz'
    digest = model.save(path)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    with pytest.raises(FileExistsError):
        model.save(path)
    restored = PodGP.load(path, expected_sha256=digest)
    assert json.loads(json.dumps(model.describe(), allow_nan=False)) == restored.describe()
    np.testing.assert_array_equal(restored.predict(x), model.predict(x))
    np.testing.assert_array_equal(restored.uncertainty(x), model.uncertainty(x))
    path.write_bytes(path.read_bytes() + b'x')
    with pytest.raises(ValueError, match='SHA256'):
        PodGP.load(path, expected_sha256=digest)


def test_invalid_input():
    x, y = [[0], [1]], [1., 2.]
    for X, Y in (([0, 1], y), ([[0], [0]], y), (x, [1]), (x, 1), (x, [True, True]),
                 (x, [1., np.inf]), ([[0], [np.nan]], y), (x, ['0', '1']), (x, [[], []])):
        with pytest.raises(ValueError):
            PodGP.fit(X, Y)
    for options in (dict(max_rank=0), dict(max_rank=True), dict(energy=np.nan), dict(nugget=0)):
        with pytest.raises(ValueError):
            PodGP.fit(x, y, **options)
    model = PodGP.fit(x, y)
    for invalid in ([0], [[0., 1.]], [[np.nan]], [[1j]], []):
        with pytest.raises(ValueError):
            model.predict(invalid)
        with pytest.raises(ValueError):
            model.uncertainty(invalid)


def test_nearby_samples_and_response_unit_rescaling():
    x = np.array([[0], [1e-12], [.2], [.4], [.7], [1]])
    y = np.cos(3 * x)
    query = np.array([[.1], [.6], [.95]])
    original = PodGP.fit(x, y)
    scaled = PodGP.fit(x, 1e-18 * y)
    assert original.length_scale == scaled.length_scale
    np.testing.assert_allclose(scaled.predict(query) / 1e-18, original.predict(query), atol=1e-8)
    assert np.isfinite(original.uncertainty(query)).all()
