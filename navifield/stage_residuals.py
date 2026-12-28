"""Incremental residual samples from a registered native solver log."""
import math
import re

from .foam_readers import ResidualParser

_GETDP_SOLVE = re.compile(r'(?:Info\s*:\s*)?Solve\[([^\]]+)\]')
_GETDP_RESIDUAL = re.compile(r'(?:Info\s*:\s*)?(\d+)\s+KSP Residual norm\s+(\S+)\s*$')


class StageResidualParser:
    def __init__(self, solver):
        self.solver = solver
        self.partial = b''
        self.line = 0
        self.axis = None
        self.index = 0
        self.segment = 0
        self.region = ''
        self.system = 'KSP'
        self.outer = None
        self.counts = {}

    def feed(self, data):
        lines = (self.partial + data).split(b'\n')
        self.partial = lines.pop()
        for raw in lines:
            self.line += 1
            line = raw.decode('utf-8', errors='replace').strip()
            try:
                point = self._line(line)
            except (ValueError, OverflowError):
                continue
            if point:
                yield {**point, 'line': self.line}
        if len(self.partial) > 65536:
            self.partial = b''

    def _line(self, line):
        if self.solver == 'getdp':
            match = _GETDP_SOLVE.fullmatch(line)
            if match:
                self.system = match[1]
                self.index += 1
                self.axis = None
                return None
            match = _GETDP_RESIDUAL.fullmatch(line)
            if not match:
                return None
            index, value = int(match[1]), float(match[2])
            if not math.isfinite(value) or value < 0:
                return None
            if self.axis is not None and index <= self.axis:
                self.index += 1
            self.axis = index
            return {'series': self.system, 'axis': index, 'value': value,
                    'system': self.system, 'solve_index': max(self.index, 1),
                    'metric': 'KSP Residual norm'}

        match = ResidualParser._time.fullmatch(line)
        if match:
            axis = float(match[1])
            if math.isfinite(axis) and axis >= 0:
                if self.axis is not None and axis <= self.axis:
                    self.segment += 1
                self.axis, self.region, self.outer, self.counts = axis, '', None, {}
            return None
        match = ResidualParser._region.fullmatch(line)
        if match:
            self.region = match[1]
            return None
        match = ResidualParser._outer.match(line)
        if match:
            self.outer = int(match[1])
            return None
        match = ResidualParser._solve.search(line)
        if match is None or self.axis is None:
            return None
        variable, value = match[1], float(match[2])
        if not math.isfinite(value) or value < 0:
            return None
        series = f'{self.region}:{variable}' if self.region else variable
        self.counts[series] = self.counts.get(series, 0) + 1
        return {'series': series, 'axis': self.axis, 'value': value, 'equation': variable,
                'segment': self.segment, 'outer_iteration': self.outer,
                'solve_index': self.counts[series], 'metric': 'Initial residual'}
