"""Only trusted caller code implements physics. No code is deserialized from data."""
from __future__ import annotations

from dataclasses import dataclass

from torch import Tensor

from .data import Problem


@dataclass(frozen=True)
class Context:
    """Physical coordinates, parameters and optional input grids. No reference fields."""
    kind: str
    coords: Tensor                        # [batch, axis0, axis1, 2]
    parameters: dict[str, Tensor]          # physical scalars [batch, 1, 1]
    inputs: dict[str, Tensor]              # physical fields [batch, axis0, axis1]


class Physics:
    """Override identity and validate for a versioned equation or output transform."""
    identity = 'data-only/1'

    def validate(self, problem: Problem):
        """Reject incompatible grids, units, field order or assumptions."""

    def check_request(self, parameters, inputs):
        """Reject unsupported combinations inside the training box."""

    def decode(self, ctx: Context, raw: Tensor, physical: Tensor) -> Tensor:
        return physical

    def equation(self, ctx: Context, y: Tensor):
        raise ValueError('An equation residual is required for physics training')

    def boundary(self, ctx: Context, y: Tensor):
        raise ValueError('An explicit boundary residual is required at this weight')
