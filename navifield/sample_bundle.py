"""Export and independently reopen an attributed table from a captured evidence run."""

from __future__ import annotations

import argparse
import csv
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
import unicodedata

from . import __version__, run_evidence
from .project import read_run
from .run_evidence_sources import checked_path, checked_source, read_object


SCHEMA = 'navifield.sample-bundle/1'
_METADATA = {'dataset_id', 'source_kind', 'source_version', 'citation', 'scope',
             'features', 'target', 'reference', 'units', 'group_by'}
_HASH = re.compile(r'[0-9a-f]{64}')
_NUMBER = re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?')


def _text(value, field):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f'{field} must be nonempty text without surrounding whitespace')
    return value


def _names(values, field):
    if not isinstance(values, list) or not values:
        raise ValueError(f'{field} must be a nonempty list of column names')
    names = [_text(value, field) for value in values]
    normalized = {unicodedata.normalize('NFKC', name).casefold() for name in names}
    if len(normalized) != len(names):
        raise ValueError(f'{field} contains duplicate or ambiguous column names')
    return names


def _columns(spec):
    if not isinstance(spec, dict) or set(spec) != _METADATA | {'csv_path', 'csv_sha256'}:
        raise ValueError('Expected explicit dataset, source, column, group and CSV fields')
    for field in ('dataset_id', 'source_kind', 'source_version', 'citation', 'scope', 'csv_path'):
        _text(spec[field], field)
    if spec['source_kind'] not in ('external_publication', 'external_simulation'):
        raise ValueError('Expected an externally supplied publication or simulation')
    if not _HASH.fullmatch(_text(spec['csv_sha256'], 'csv_sha256')):
        raise ValueError('Invalid csv_sha256')
    features = _names(spec['features'], 'features')
    outputs = [spec['target']]
    if spec['reference'] is not None:
        outputs.append(spec['reference'])
    columns = _names(features + outputs, 'feature, target and reference roles')
    if not set(_names(spec['group_by'], 'group_by')).issubset(features):
        raise ValueError('group_by must only contain features')
    if not isinstance(spec['units'], dict) or set(spec['units']) != set(columns):
        raise ValueError('units must name exactly the declared columns')
    for column, unit in spec['units'].items():
        _text(unit, f'units.{column}')
    return columns


def _rows(data, spec, columns):
    reader = csv.reader(io.StringIO(data.decode('utf-8-sig'), newline=''), strict=True)
    header = next(reader, [])
    if len(header) != len(columns) or set(header) != set(columns):
        raise ValueError('CSV header must contain each declared column exactly once')
    rows, feature_keys, group_spellings = [], set(), {}
    for cells in reader:
        line = reader.line_num
        if len(cells) != len(header):
            raise ValueError(f'CSV row width differs from the header at line {line}')
        values = dict(zip(header, cells))
        numeric = {}
        for name, raw in values.items():
            if not _NUMBER.fullmatch(raw):
                raise ValueError(f'Invalid or missing numeric value at line {line}, column {name}')
            value = float(raw)
            if not math.isfinite(value) or (value == 0 and Decimal(raw) != 0):
                raise ValueError(f'Value outside finite float range at line {line}, column {name}')
            numeric[name] = value
        key = tuple(numeric[name] for name in spec['features'])
        if key in feature_keys:
            raise ValueError(f'Duplicate numeric feature coordinates at line {line}')
        feature_keys.add(key)
        group = tuple(numeric[name] for name in spec['group_by'])
        spelling = tuple(values[name] for name in spec['group_by'])
        if group_spellings.setdefault(group, spelling) != spelling:
            raise ValueError(f'Aliased numeric group coordinates at line {line}')
        rows.append({'line': line, 'values': values})
    if not rows:
        raise ValueError('CSV contains no sample rows')
    return rows


def _rebuild(project, rid, spec):
    columns = _columns(spec)
    if not isinstance(rid, str) or not re.fullmatch(r'r[0-9]{3,}', rid):
        raise ValueError('Invalid run ID')
    root = Path(project).resolve()
    view = run_evidence.reopen(root, rid)
    if (view['run_id'] != rid or view['status'] != 'open' or view['source_kind'] != 'supplied_native'
            or view['run']['execution']['state'] != 'completed'):
        raise ValueError('Expected an intact, completed external capture from the selected run')
    receipt = view['supplied_native']
    frozen = {key: spec[key] for key in _METADATA}
    if receipt['conditions'].get('sample_spec') != frozen:
        raise ValueError('Sample specification conflicts with conditions.sample_spec in the archive')
    sources = {item['path']: item for item in view['sources']}
    tables = [item for item in receipt['files'] if item['role'] == 'sample_table']
    if (len(tables) != 1 or tables[0]['path'] != spec['csv_path']
            or tables[0]['sha256'] != spec['csv_sha256']
            or PurePosixPath(spec['csv_path']).suffix.lower() != '.csv'):
        raise ValueError('CSV path, role or digest differs from the single captured sample table')
    for item in receipt['files']:
        if item != sources.get(item['path']):
            raise ValueError(f"Captured original differs from the reopened inventory: {item['path']}")
        origin = PurePosixPath(item['original_path']).parts
        if (len(origin) >= 2 and origin[0].casefold() in {'result', 'model', 'report', 'temporal', 'simulation_setup'}
                and re.fullmatch(r'r[0-9]{3,}', origin[1], re.IGNORECASE) and origin[1] != rid):
            raise ValueError('Capture lists an original from another run')
    data = checked_path(root, spec['csv_path']).read_bytes()
    if hashlib.sha256(data).hexdigest() != spec['csv_sha256']:
        raise ValueError('CSV contents changed during export')
    pin = read_run(root, rid)['supplied_native']
    if pin['path'] != f'result/{rid}/capture.json':
        raise ValueError('Capture receipt is bound to a different run')
    receipt_source = checked_source(root, pin['path'], 'capture_receipt', sha256=pin['sha256'])
    return {'schema': SCHEMA, 'project_id': view['project_id'], 'run_id': rid, 'spec': spec,
            'archive': {'kind': view['source_kind'], 'solver_started': False,
                        'receipt': receipt_source, 'attribution': 'declared_by_capture_producer',
                        'producer': receipt['producer'], 'conditions': receipt['conditions'],
                        'input_versions': receipt['input_versions'], 'files': receipt['files']},
            'open_version': __version__, 'rows': _rows(data, spec, columns)}


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2) + '\n'


def export_bundle(project, rid, spec, output):
    """Create a new UTF-8 JSON file and return its complete, source-checked contents."""
    try:
        result = _rebuild(project, rid, spec)
        payload = _json(result).encode('utf-8')
        path = Path(output)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
        try:
            temp.write_bytes(payload)
            os.link(temp, path)  # Publish the completed file only if the name is still unused.
        finally:
            temp.unlink()
        return result
    except (OSError, KeyError, TypeError, AttributeError, csv.Error, InvalidOperation) as exc:
        raise ValueError(f'Cannot export sample bundle: {exc}') from exc


def verify_bundle(project, bundle, expected_sha256):
    """Check the caller's external pin, then rebuild from the current archived originals."""
    try:
        if not isinstance(expected_sha256, str) or not _HASH.fullmatch(expected_sha256):
            raise ValueError('Invalid expected SHA-256')
        data = Path(bundle).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected_sha256:
            raise ValueError('Bundle does not match the expected SHA-256')
        saved = json.loads(data.decode('utf-8'))
        if not isinstance(saved, dict) or saved.get('schema') != SCHEMA:
            raise ValueError('Unrecognized sample bundle schema')
        result = _rebuild(project, saved['run_id'], saved['spec'])
        if data != _json(result).encode('utf-8'):
            raise ValueError('Bundle contents do not match the reconstructed project archive')
        return result
    except (OSError, KeyError, TypeError, AttributeError, csv.Error, InvalidOperation) as exc:
        raise ValueError(f'Cannot verify sample bundle: {exc}') from exc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    export = commands.add_parser('export')
    export.add_argument('--project', required=True, type=Path)
    export.add_argument('--run-id', required=True)
    export.add_argument('--spec', required=True, type=Path)
    export.add_argument('--output', required=True, type=Path)
    verify = commands.add_parser('verify')
    verify.add_argument('--project', required=True, type=Path)
    verify.add_argument('--bundle', required=True, type=Path)
    verify.add_argument('--sha256', required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'export':
            result = export_bundle(args.project, args.run_id, read_object(args.spec), args.output)
        else:
            result = verify_bundle(args.project, args.bundle, args.sha256)
    except (ValueError, OSError) as exc:
        parser.exit(1, f'{exc}\n')
    print(json.dumps({'project_id': result['project_id'], 'run_id': result['run_id'],
                      'rows': len(result['rows'])}))


if __name__ == '__main__':
    main()
