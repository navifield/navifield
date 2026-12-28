"""CPU networks on batches of rectangular, channels-last fields.

The caller supplies the coordinate channels, normalization, physical residuals
and any output constraints. FNO and PINO share the same forward operator.
"""

import torch
from torch import nn
from torch.nn import functional as F


def _positive(name, value):
    if type(value) is not int or value < 1:
        raise ValueError(f'{name} must be a positive integer')
    return value


def _pair(name, values):
    if not isinstance(values, (tuple, list)) or len(values) != 2:
        raise ValueError(f'{name} must have two positive integer entries')
    return tuple(_positive(name, v) for v in values)


def _linear(inputs, outputs):
    return nn.Linear(inputs, outputs, device='cpu', dtype=torch.float32)


class _FourierBlock(nn.Module):
    """Channel mixing for each retained frequency plus a local linear map."""

    def __init__(self, width, modes):
        super().__init__()
        self.modes = modes
        rows, cols = modes
        # Use a real state dict for portable serialization. Each final pair
        # represents the real and imaginary parts of one Fourier coefficient.
        weights = torch.randn(2 * rows, cols, width, width, 2, device='cpu', dtype=torch.float32)
        self.weights = nn.Parameter(weights * (0.5 / width) ** 0.5)
        self.local = _linear(width, width)

    def forward(self, x):
        rows, cols = self.modes
        spectrum = torch.fft.rfft2(x, dim=(1, 2), norm='ortho')
        # rfft2 compresses only the column axis. Retain both signed row bands.
        bands = torch.cat((spectrum[:, :rows, :cols], spectrum[:, -rows:, :cols]), dim=1)
        mixed = torch.einsum('bhwi,hwio->bhwo', bands, torch.view_as_complex(self.weights))
        out = torch.zeros_like(spectrum)
        out[:, :rows, :cols] = mixed[:, :rows]
        out[:, -rows:, :cols] = mixed[:, rows:]
        # The original width is ambiguous for a half-spectrum with odd width.
        nonlocal_term = torch.fft.irfft2(out, s=x.shape[1:3], dim=(1, 2), norm='ortho')
        return F.gelu(self.local(x) + nonlocal_term)


class _GridNetwork(nn.Module):
    def __init__(self, kind, in_channels, out_channels, width, depth, modes, padding, shape):
        super().__init__()
        self.input_shape = (*shape, in_channels)
        self.padding = 0 if kind == 'pinn' else padding
        if kind == 'pinn':
            # No spatial mixing. Autograd of the sum over points therefore
            # yields the derivative at each point, including higher derivatives.
            self.lift = nn.Identity()
            layers = []
            for layer in range(depth):
                layers.extend((_linear(width if layer else in_channels, width), nn.Tanh()))
            self.backbone = nn.Sequential(*layers)
            self.project = _linear(width, out_channels)
        else:
            self.lift = _linear(in_channels, width)
            self.backbone = nn.Sequential(*(_FourierBlock(width, modes) for _ in range(depth)))
            self.project = nn.Sequential(_linear(width, width), nn.GELU(), _linear(width, out_channels))

    def forward(self, x):
        if (not isinstance(x, torch.Tensor) or x.layout != torch.strided
                or x.device.type != 'cpu' or x.dtype != torch.float32):
            raise ValueError('Expected a dense CPU float32 tensor')
        if x.ndim != 4 or x.shape[0] == 0 or x.shape[1:] != self.input_shape:
            raise ValueError(f'Expected nonempty batch with per-example shape {self.input_shape}')
        if not torch.isfinite(x).all():
            raise ValueError('Network inputs must be finite')
        z = self.lift(x)
        if self.padding:
            z = F.pad(z, (0, 0, 0, self.padding, 0, self.padding))
        z = self.backbone(z)
        y = self.project(z[:, :x.shape[1], :x.shape[2]])
        if not torch.isfinite(y).all():
            raise ValueError('Non-finite network output')
        return y


def build_network(kind: str, in_channels: int, out_channels: int, *, width: int, depth: int,
                  modes: tuple[int, int], padding: int, shape: tuple[int, int]) -> nn.Module:
    """Build a pointwise tanh PINN or a padded 2-D spectral operator.

    Inputs and outputs use [batch, rows, columns, channels]. For spectral
    operators, padding extends the high end of each axis in latent space.
    modes counts rows per signed band and nonnegative columns including DC.
    PINN uses neither spectral modes nor padding.
    """
    if not isinstance(kind, str) or kind not in ('pinn', 'fno', 'pino'):
        raise ValueError('Network kind must be pinn, fno or pino')
    _positive('in_channels', in_channels)
    _positive('out_channels', out_channels)
    _positive('width', width)
    _positive('depth', depth)
    if type(padding) is not int or padding < 0:
        raise ValueError('padding must be a nonnegative integer')
    shape = _pair('shape', shape)
    modes = _pair('modes', modes)
    if kind != 'pinn':
        if 2 * modes[0] > shape[0] + padding:
            raise ValueError('Fourier modes overlap on the padded row axis')
        if modes[1] > (shape[1] + padding) // 2 + 1:
            raise ValueError('Fourier modes exceed the padded real half-spectrum on the column axis')
    return _GridNetwork(kind, in_channels, out_channels, width, depth, modes, padding, shape)
