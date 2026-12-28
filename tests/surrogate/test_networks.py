"""Small CPU checks for the spatial operators, independent of any case physics."""

import math

import pytest

torch = pytest.importorskip('torch')

from navifield.surrogate.networks import _FourierBlock, build_network


@pytest.fixture(scope='module', autouse=True)
def isolated_cpu():
    threads = torch.get_num_threads()
    with torch.random.fork_rng(devices=[]):
        torch.set_num_threads(1)
        try:
            yield
        finally:
            torch.set_num_threads(threads)


def make(kind='fno', **overrides):
    config = dict(in_channels=3, out_channels=2, width=5, depth=2, shape=(7, 9),
                  modes=(3, 4), padding=0)
    return build_network(kind, **{**config, **overrides})


@pytest.mark.parametrize('kind', ['pinn', 'fno', 'pino'])
@pytest.mark.parametrize('padding', [0, 1, 2])
def test_rectangular_training_and_replay(kind, padding):
    torch.manual_seed(735)
    net = make(kind, padding=padding)
    x = torch.randn(2, 7, 9, 3, requires_grad=True)
    y = net(x)
    assert y.shape == (2, 7, 9, 2)
    assert y.dtype == torch.float32
    y.square().mean().backward()
    assert x.grad.abs().sum() > 0
    for param in net.parameters():
        assert param.dtype == torch.float32
        assert param.grad is not None and torch.isfinite(param.grad).all()
        assert param.grad.abs().sum() > 0
    torch.manual_seed(735)
    second = make(kind, padding=padding)
    assert torch.equal(second(x), y)
    with torch.no_grad():
        for param in net.parameters():
            param.sub_(0.01 * param.grad)
        assert not torch.equal(net(x), y)
        second.load_state_dict(net.state_dict(), strict=True)
        assert torch.equal(second(x), net(x))


def test_pinn_pointwise_second_derivatives():
    torch.manual_seed(12)
    net = make('pinn')
    x = torch.randn(2, 7, 9, 3, requires_grad=True)
    y = net(x)
    single = torch.autograd.grad(y[0, 2, 3, 0], x, retain_graph=True)[0]
    assert torch.equal(single.sum(dim=(0, 1, 2)), single[0, 2, 3])
    dy = torch.autograd.grad(y[..., 0].sum(), x, create_graph=True)[0]
    dxx = torch.autograd.grad(dy[..., 0].sum(), x, create_graph=True)[0][..., 0]
    assert torch.isfinite(dxx).all() and dxx.abs().sum() > 0
    dxx.square().mean().backward()
    assert next(net.parameters()).grad.abs().sum() > 0


@pytest.mark.parametrize(('row_frequency', 'kept'), [(1, True), (-1, True), (3, False)])
def test_signed_bands_and_truncation(row_frequency, kept):
    layer = _FourierBlock(1, (2, 2))
    with torch.no_grad():
        layer.local.weight.zero_()
        layer.local.bias.zero_()
        layer.weights.zero_()
        layer.weights[..., 0] = 1
    i, j = torch.meshgrid(torch.arange(7), torch.arange(9), indexing='ij')
    wave = torch.cos(2 * math.pi * (row_frequency * i / 7 + j / 9))[None, :, :, None]
    expected = torch.nn.functional.gelu(wave) if kept else torch.zeros_like(wave)
    torch.testing.assert_close(layer(wave), expected, atol=2e-6, rtol=0)


@pytest.mark.parametrize('config', [
    dict(kind='gp'), dict(shape=(7, 0)), dict(shape=(7, 9, 1)), dict(modes=(4, 2)),
    dict(modes=(1, 6)), dict(modes=(1,)), dict(modes=(True, 1)), dict(padding=-1),
    dict(depth=0), dict(width=2.5), dict(out_channels=0), dict(in_channels=-1),
])
def test_reject_invalid_configuration(config):
    with pytest.raises(ValueError):
        make(**config)


def test_spectral_limits_use_padded_grid():
    # 8 by 10 after padding, exactly fitting both signed bands and the half-spectrum.
    net = make('pino', modes=(4, 6), padding=1)
    assert net(torch.zeros(1, 7, 9, 3)).shape == (1, 7, 9, 2)


def test_reject_invalid_inputs_and_nonfinite_output():
    net = make()
    x = torch.zeros(1, 7, 9, 3)
    for invalid in (None, x.double(), x[0], x[:0], x[..., :2], x.transpose(1, 2),
                    x + float('nan'), x + float('inf')):
        with pytest.raises(ValueError):
            net(invalid)
    with torch.no_grad():
        next(net.parameters()).fill_(float('nan'))
    with pytest.raises(ValueError, match='output'):
        net(x)
