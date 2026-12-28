"""Explicit field and split contracts. A sample is a whole grid, never one cell."""
from __future__ import annotations

import hashlib
import json
import math
import unicodedata
from dataclasses import dataclass, field
from numbers import Real
from pathlib import Path
from typing import Mapping

import numpy as np

from ..sample_bundle import verify_bundle
from ..run_evidence_sources import checked_path


def require(ok, message):
    if not ok:
        raise ValueError(message)


def _name(s):
    return isinstance(s, str) and bool(s.strip()) and s == s.strip()


def number(x):
    require(isinstance(x, Real) and not isinstance(x, (bool, np.bool_)) and math.isfinite(x),
            'Expected a finite real number')
    return float(x)


def _units(values):
    require(isinstance(values, Mapping) and all(_name(k) and _name(v) for k, v in values.items()),
            'Names and units must be explicit strings')
    return dict(values)


def _axis(values):
    axis = np.asarray(values)
    require(axis.dtype.kind in 'fiu' and axis.ndim == 1 and len(axis) >= 2,
            'Expected a numeric axis with at least two points')
    axis = axis.astype(np.float64)
    delta = np.diff(axis)
    require(np.isfinite(axis).all() and np.isfinite(delta).all() and (delta > 0).all()
            and np.allclose(delta, delta[0], rtol=1e-6, atol=0)
            and (np.diff(axis.astype(np.float32)) > 0).all() and np.isfinite(axis.astype(np.float32)).all(),
            'Only strictly increasing, uniform axes representable at float32 are supported')
    return tuple(axis.tolist())


@dataclass(frozen=True)
class Problem:
    """Ordered channel names and units. Both grid and channel order are model identity."""
    parameters: dict[str, str]
    axes: dict[str, str]
    coordinates: tuple
    fields: dict[str, str]
    scope: str
    bounds: dict = field(default_factory=dict)
    inputs: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        names = []
        for key in ('parameters', 'axes', 'fields', 'inputs'):
            spec = _units(getattr(self, key))
            object.__setattr__(self, key, spec)
            names.extend(spec)
        require(len({unicodedata.normalize('NFKC', n).casefold() for n in names}) == len(names),
                'Parameter, coordinate, input and target names must be disjoint')
        require(_name(self.scope) and self.fields and (self.parameters or self.inputs),
                'Declare scope, output fields and conditioning parameters or fields')
        require(len(self.axes) == 2 and len(self.coordinates) == 2, 'Only two-dimensional grids are supported')
        object.__setattr__(self, 'coordinates', tuple(_axis(a) for a in self.coordinates))
        require(set(self.bounds) <= set(self.parameters), 'Bounds must refer to declared parameters')
        bounds = {}
        for k, pair in self.bounds.items():
            require(len(pair) == 2, 'Invalid bounds')
            lo, hi = map(number, pair)
            require(lo <= hi, 'Reversed parameter bounds')
            bounds[k] = (lo, hi)
        object.__setattr__(self, 'bounds', bounds)

    @property
    def shape(self):
        return tuple(map(len, self.coordinates))

    def describe(self):
        # Using lists of pairs prevents a sorted JSON dump from reordering channels.
        return dict(parameters=list(self.parameters.items()), axes=list(self.axes.items()),
                    fields=list(self.fields.items()), inputs=list(self.inputs.items()),
                    coordinates=self.coordinates, bounds=self.bounds, scope=self.scope)

    @classmethod
    def restore(cls, description):
        d = dict(description)
        for key in ('parameters', 'axes', 'fields', 'inputs'):
            d[key] = dict(d[key])
        return cls(**d)


@dataclass(frozen=True)
class Sample:
    id: str
    group: tuple
    split: str
    parameters: dict
    fields: dict
    inputs: dict = field(default_factory=dict)


def grids(arrays, units, shape):
    require(isinstance(arrays, Mapping) and set(arrays) == set(units), 'Missing or unexpected grid field')
    result = {}
    for name in units:
        a = np.asarray(arrays[name])
        require(a.shape == shape and a.dtype.kind in 'fiu' and np.isfinite(a).all(),
                f'Invalid shape, type or non-finite values for {name}, expected {shape}')
        result[name] = np.array(a, dtype=np.float64, order='C', copy=True)
        result[name].flags.writeable = False
    return result


def numeric(values, spec):
    require(isinstance(values, Mapping) and set(values) == set(spec), 'Missing or unexpected parameter')
    return {name: number(values[name]) for name in spec}


def group_key(values):
    require(isinstance(values, (list, tuple)) and len(values), 'Nonempty numeric group tuple required')
    return tuple(number(v) for v in values)


def _copy(problem, row):
    require(_name(row.id) and row.split in ('train', 'validation', 'test'), 'Invalid sample ID or split')
    params = numeric(row.parameters, problem.parameters)
    for k, (lo, hi) in problem.bounds.items():
        require(lo <= params[k] <= hi, f'{row.id} outside declared bounds for {k}')
    return Sample(row.id, group_key(row.group), row.split, params,
                  grids(row.fields, problem.fields, problem.shape),
                  grids(row.inputs, problem.inputs, problem.shape))


def grid_digest(a):
    # Canonicalize signed zero for comparisons across archives and platforms.
    a = np.asarray(a)
    require(a.dtype.kind in 'fiu' and np.isfinite(a).all(), 'Invalid grid values')
    canonical = a.astype('<f8') + 0.
    shape = json.dumps([canonical.dtype.str, canonical.shape]).encode()
    return hashlib.sha256(shape + canonical.tobytes()).hexdigest()


class Dataset:
    """Validated snapshot, with optional source receipts from Open evidence capture."""
    def __init__(self, problem, samples, provenance=None):
        self.problem = Problem.restore(problem.describe())
        self.provenance = json.loads(json.dumps(provenance or {}, allow_nan=False))
        require(isinstance(self.provenance, dict), 'Expected a JSON provenance object')
        self.samples = tuple(_copy(self.problem, row) for row in samples)
        ids, groups, features = set(), {}, set()
        for s in self.samples:
            require(s.id not in ids, f'Duplicate sample ID {s.id}')
            ids.add(s.id)
            require(groups.setdefault(s.group, s.split) == s.split, f'Group leakage at {s.id}')
            key = (tuple(s.parameters.values()), tuple(grid_digest(v) for v in s.inputs.values()))
            require(key not in features, f'Duplicate input condition at {s.id}')
            features.add(key)
        require(len({len(g) for g in groups}) == 1, 'Inconsistent group dimensions')
        require(set(groups.values()) == {'train', 'validation', 'test'}, 'Nonempty train, validation and test required')
        training = self.partition('train')
        for x in self.problem.inputs:
            for y in self.problem.fields:
                require(not all(np.array_equal(s.inputs[x], s.fields[y]) for s in training),
                        f'Input field {x} duplicates training label {y}')
        self._fingerprint = self._digest()

    def _digest(self):
        labels = [{k: grid_digest(v) for k, v in s.fields.items()} for s in self.samples]
        payload = [self.problem.describe(), self.inventory(), labels, self.provenance]
        return hashlib.sha256(json.dumps(payload, allow_nan=False).encode()).hexdigest()

    @property
    def fingerprint(self):
        require(self._fingerprint == self._digest(), 'Dataset contents changed after validation')
        return self._fingerprint

    def partition(self, role):
        return tuple(r for r in self.samples if r.split == role)

    def inventory(self):
        # No output labels are part of a request or supplied to a physics hook.
        return [dict(id=r.id, group=list(r.group), split=r.split, parameters=r.parameters,
                     inputs={k: grid_digest(a) for k, a in r.inputs.items()}) for r in self.samples]


def from_bundle(project: Path, bundle: Path, sha: str, problem: Problem, split: Mapping) -> Dataset:
    """Reopen an existing Open sample-bundle/1. Assemble complete, single-target CSV grids."""
    data = verify_bundle(Path(project), Path(bundle), sha)
    spec = data['spec']
    require(list(problem.fields) == [spec['target']],
            'CSV adapter requires the declared single target')
    require(spec['features'] == [*problem.parameters, *problem.axes, *problem.inputs]
            and set(spec['group_by']) <= set(problem.parameters),
            'Archive features must be parameters, axes, input fields. Group only by conditions')
    for name, unit in {**problem.parameters, **problem.axes, **problem.inputs, **problem.fields}.items():
        require(spec['units'][name] == unit, f'Unit mismatch for {name}')
    def assignment(plan):
        require(isinstance(plan, Mapping) and set(plan) == {'train', 'validation', 'test'},
                'Incomplete or unknown split')
        owners = {}
        for role, groups in plan.items():
            require(isinstance(groups, (list, tuple)), 'Expected lists of group keys')
            for group in groups:
                key = group_key(group)
                require(len(key) == len(spec['group_by']) and key not in owners, 'Duplicate or invalid group in split')
                owners[key] = role
        return owners

    owners = assignment(split)
    plans = [f for f in data['archive']['files'] if f['role'] == 'group_plan']
    if plans:
        require(len(plans) == 1, 'Ambiguous group plan')
        raw = checked_path(Path(project).resolve(), plans[0]['path']).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == plans[0]['sha256']
                and owners == assignment(json.loads(raw)), 'Split differs from archived group plan')
    axes = [{v: i for i, v in enumerate(a)} for a in problem.coordinates]
    stacked = {}
    for row in data['rows']:
        v = row['values']
        cond = tuple(float(v[k]) for k in problem.parameters)
        if cond not in stacked:
            stacked[cond] = {k: np.full(problem.shape, np.nan) for k in (*problem.inputs, spec['target'])}
        try:
            pos = tuple(index[float(v[k])] for k, index in zip(problem.axes, axes))
        except KeyError as exc:
            raise ValueError(f'Unknown grid coordinate at line {row["line"]}') from exc
        for name, array in stacked[cond].items():
            require(np.isnan(array[pos]), 'Duplicate cell')
            array[pos] = float(v[name])
    rows = []
    for i, (cond, values) in enumerate(stacked.items()):
        params = dict(zip(problem.parameters, cond))
        group = tuple(params[k] for k in spec['group_by'])
        require(group in owners, f'Unassigned group {group}')
        target = values.pop(spec['target'])
        require(np.isfinite(target).all(), f'Incomplete grid for {cond}')
        rows.append(Sample(f'case-{i+1:05}', group, owners[group], params, {spec['target']: target}, values))
    require(set(owners) == {s.group for s in rows}, 'Extraneous group in split')
    source = {k: data[k] for k in ('schema', 'project_id', 'run_id', 'open_version', 'spec')}
    source.update(bundle_sha256=sha, receipt_sha256=data['archive']['receipt']['sha256'],
                  producer=data['archive']['producer'], input_versions=data['archive']['input_versions'],
                  attribution=data['archive']['attribution'])
    conditions = data['archive']['conditions']
    if 'evidence_class' in conditions:
        source['evidence_class'] = conditions['evidence_class']
    lineage = [f for f in data['archive']['files'] if f['role'] == 'study_lineage']
    if lineage:
        # The table groups by unique input tuples. Restore the original physical
        # keys only after checking the pinned mapping and split row by row.
        require(len(lineage) == 1, 'Ambiguous study lineage')
        raw = checked_path(Path(project).resolve(), lineage[0]['path']).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == lineage[0]['sha256'], 'Changed study lineage')
        detail = json.loads(raw)
        contract = Problem.restore(detail['problem'])
        require(detail['fingerprint'] == source['input_versions']['dataset_sha256']
                and contract.fields.get(spec['target']) == problem.fields[spec['target']]
                and contract.scope == problem.scope and contract.bounds == problem.bounds
                and contract.parameters == problem.parameters and contract.axes == problem.axes
                and contract.coordinates == problem.coordinates and not contract.inputs,
                'Study lineage contract mismatch')
        restored = []
        for row, key in zip(rows, detail['physical_groups'], strict=True):
            require(key['split'] == row.split and numeric(key['parameters'], problem.parameters) == row.parameters,
                    'Study condition mismatch')
            restored.append(Sample(key['id'], group_key(key['group']), row.split, row.parameters, row.fields))
        rows = restored
        source['lineage_sha256'] = lineage[0]['sha256']
    return Dataset(problem, rows, source)
