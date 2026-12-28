"""Exact point-ID comparison of two explicitly mapped CSV observations."""
from __future__ import annotations

import csv
from decimal import Decimal
from fractions import Fraction
import io
import json
import math

from .run_evidence_sources import required_object, required_text


SIDES = ('simulation', 'reference')
DEFINITIONS = ('quantity', 'unit', 'location', 'statistic')
OUTPUT_COLUMNS = ('point_id', 'pairing', 'simulation', 'reference', 'difference',
                  'absolute_difference', 'relative_error_pct', 'simulation_line',
                  'reference_line', 'simulation_column', 'reference_column',
                  'simulation_source_cells', 'reference_source_cells')


def difference_unit(unit):
    """An additive difference between two percentages is measured in percentage points."""
    return 'pp' if unit.strip().casefold() in ('%', '％', 'pct', 'percent', 'percentage') else unit


def _conditions(value, label):
    conditions = required_object(value, label)
    if not conditions:
        raise ValueError(f'Supply {label}')
    for key, item in conditions.items():
        required_text(key, label)
        if isinstance(item, float) and not math.isfinite(item):
            raise ValueError(f'Supply a finite condition for {label}.{key}')
        if isinstance(item, bool) or not isinstance(item, (str, float, int)) or not str(item).strip():
            raise ValueError(f'Supply a scalar condition for {label}.{key}')
    return conditions


def _match(label, left, right):
    if left != right:
        raise ValueError(f'{label} conflict: simulation={left!r}, reference={right!r}')


def validate(request):
    for side in SIDES:
        spec = required_object(request.get(side), side)
        for key in ('path', 'source', *DEFINITIONS):
            required_text(spec.get(key), f'{side}.{key}')
        _conditions(spec.get('conditions'), f'{side}.conditions')
        columns = required_object(spec.get('columns'), f'{side}.columns')
        if set(columns) != {'id', 'value'}:
            raise ValueError(f'Supply {side}.columns.id and .value')
        context = required_object(spec.get('point_fields', {}), f'{side}.point_fields')
        names = [required_text(v, f'{side} column') for v in (*columns.values(), *context.values())]
        trace = spec.get('source_columns', [])
        if not isinstance(trace, list) or any(not isinstance(c, str) or not c for c in trace):
            raise ValueError(f'{side}.source_columns must list column names')
        parents = spec.get('originals', [])
        if not isinstance(parents, list) or any(not isinstance(p, str) or not p for p in parents):
            raise ValueError(f'{side}.originals must list upstream project-relative files')
        if len(names) != len(set(names)):
            raise ValueError(f'{side} maps multiple roles to the same column')
    sim, ref = (request[k] for k in SIDES)
    for key in (*DEFINITIONS, 'conditions'):
        _match(key, sim[key], ref[key])
    _match('point_fields', sorted(sim.get('point_fields', {})), sorted(ref.get('point_fields', {})))
    tolerance = request.get('abs_tolerance')
    if tolerance is not None:
        if (isinstance(tolerance, bool) or not isinstance(tolerance, (int, float))
                or not math.isfinite(tolerance) or tolerance < 0):
            raise ValueError('abs_tolerance must be a finite nonnegative number')
        required_text(request.get('acceptance_basis'), 'acceptance_basis for this reference and tolerance')
    if 'limitations' in request:
        required_text(request['limitations'], 'limitations')


def _read_table(data, spec):
    label = spec['path']
    stream = io.StringIO(data.decode('utf-8-sig'), newline='')
    reader = csv.reader(stream, strict=True)
    columns = spec['columns']
    fields = spec.get('point_fields', {})
    headers = next(reader, [])
    if len(headers) != len(set(headers)) or any(not name.strip() for name in headers):
        raise ValueError(f'{label}: duplicate or empty header')
    trace = list(dict.fromkeys([*fields.values(), *spec.get('source_columns', [])]))
    missing = set((*columns.values(), *trace)) - set(headers)
    if missing:
        raise ValueError(f'{label}: missing columns {sorted(missing)}. Available: {headers}')
    rows = {}
    while True:
        line = reader.line_num + 1
        record = next(reader, None)
        if record is None:
            break
        if len(record) != len(headers):
            raise ValueError(f'{label}:{line}: expected {len(headers)} columns, found {len(record)}')
        cells = dict(zip(headers, record))
        point = cells[columns['id']]
        if not point.strip():
            raise ValueError(f'{label}:{line}: missing point ID')
        if point in rows:
            raise ValueError(f'{label}:{line}: duplicate ID {point!r}, first seen at line {rows[point]["line"]}')
        raw = cells[columns['value']]
        try:
            value = float(raw)
        except ValueError:
            value = math.nan
        if not math.isfinite(value):
            raise ValueError(f'{label}:{line}:{columns["value"]}: expected finite number, got {raw!r}')
        decimal = Decimal(raw.strip())
        if value == 0 and decimal:
            raise ValueError(f'{label}:{line}: nonzero reading below supported numeric range')
        context = {name: required_text(cells[col], f'{label}:{line}:{col}') for name, col in fields.items()}
        rows[point] = {'line': line, 'raw': raw, 'value': value, 'exact': Fraction(decimal), 'context': context,
                       'source_cells': {name: cells[name] for name in trace}}
    if not rows:
        raise ValueError(f'{label}: supply at least one observation')
    return rows


def evaluate(request, data):
    validate(request)
    try:
        sim, ref = (_read_table(raw, request[key]) for key, raw in zip(SIDES, data))
    except csv.Error as exc:
        raise ValueError(f'Malformed CSV: {exc}') from exc
    rows, matched = [], []
    exact_errors = {}
    for point in [*sim, *(p for p in ref if p not in sim)]:
        left, right = sim.get(point), ref.get(point)
        row = {'point_id': point, 'pairing': 'matched' if left and right else
               'simulation_only' if left else 'reference_only', 'difference': None,
               'absolute_difference': None, 'relative_error_pct': None}
        for side, reading in zip(SIDES, (left, right)):
            row[side] = reading['raw'] if reading else None
            row[f'{side}_source_cells'] = (json.dumps(reading['source_cells'], ensure_ascii=False)
                                           if reading and reading['source_cells'] else None)
            row[f'{side}_line'] = reading['line'] if reading else None
            row[f'{side}_column'] = request[side]['columns']['value'] if reading else None
        if left and right:
            _match(f'point {point!r} (lines {left["line"]}/{right["line"]})',
                   left['context'], right['context'])
            exact = left['exact'] - right['exact']
            exact_errors[point] = abs(exact)
            try:
                difference = float(exact)
            except OverflowError as exc:
                raise ValueError(f'Difference exceeds numeric range at point {point!r}') from exc
            row.update(difference=difference, absolute_difference=abs(difference))
            if right['value'] != 0:
                pct = (difference / abs(right['value'])) * 100
                if math.isfinite(pct):
                    row['relative_error_pct'] = pct
            matched.append(row)
        rows.append(row)
    n = len(matched)
    maximum = max(exact_errors.values(), default=None)
    tolerance = request.get('abs_tolerance')
    status = 'no_matches' if not n else 'partial' if n != len(rows) else 'descriptive'
    if status == 'descriptive' and tolerance is not None:
        status = 'within_tolerance' if maximum <= Decimal(str(tolerance)) else 'outside_tolerance'
    return {'status': status, 'simulation_count': len(sim), 'reference_count': len(ref), 'matched_count': n,
            'simulation_only': [p for p in sim if p not in ref], 'reference_only': [p for p in ref if p not in sim],
            'mae': math.fsum(r['absolute_difference'] / n for r in matched) if n else None,
            'max_absolute_difference': float(maximum) if n else None,
            'max_point_ids': [point for point, error in exact_errors.items() if error == maximum],
            'rows': rows}
