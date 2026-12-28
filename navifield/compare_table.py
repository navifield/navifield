"""Compare two groups from one UTF-8 CSV using the public evidence workflow."""

import csv
import hashlib
import io
import json
import math
from pathlib import Path
import tempfile


def register(sub):
    action = sub.add_parser('compare-table', help='Compare two groups in one CSV and save an offline report',
                            description='Pair exact keys in a CSV. Report left minus right without solving.')
    add_arguments(action)


def add_arguments(action, *, require_mapping=True, require_project=True):
    action.add_argument('--csv', required=True, type=Path, help='Input CSV relative to the current directory or absolute')
    action.add_argument('--project', required=require_project, type=Path,
                        help='Local evidence project' + ('' if require_project else ' (default: <report stem>.evidence beside --out)'))
    action.add_argument('--group', required=require_mapping, help='Column defining the two groups')
    action.add_argument('--left', required=require_mapping, help='Exact group label for the left side')
    action.add_argument('--right', required=require_mapping, help='Exact group label for the right side')
    action.add_argument('--keys', required=require_mapping, help='Comma-separated columns identifying a point within each group')
    action.add_argument('--value', required=require_mapping, help='Numeric value column')
    action.add_argument('--unit', required=require_mapping, help='Common value unit, no conversion')
    action.add_argument('--quantity', required=require_mapping, help='Physical meaning of the compared value')
    action.add_argument('--where', action='append', default=[], metavar='COLUMN=TEXT',
                        help='Keep rows satisfying this exact condition on both sides. Repeat for more conditions.')
    action.add_argument('--unit-column', help='Check units in selected rows. Auto-detects unit, units or 单位.')


def _numeric_vector(value):
    """A column of numeric arrays cannot be a column of scalar engineering unit labels."""
    if not value.lstrip().startswith('['):
        return False
    try:
        items = json.loads(value)
    except (ValueError, RecursionError):
        return False
    return (isinstance(items, list) and bool(items)
            and all(type(x) in (int, float) and math.isfinite(x) for x in items))


def _select(args, raw):
    """Preserve lexical keys, raw readings and the first physical line of every source record."""
    reader = csv.reader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
    names = next(reader, [])
    if not names or any(not name.strip() for name in names) or len(set(names)) != len(names):
        raise ValueError('Expected a nonempty CSV header with unique column names')
    keys = [key.strip() for key in args.keys.split(',')]
    if args.left == args.right or any(not x.strip() for x in (args.left, args.right, args.quantity, args.unit)):
        raise ValueError('Supply distinct nonempty groups, a quantity and a common unit')
    filters = {}
    for condition in args.where:
        col, sep, term = condition.partition('=')
        if not sep or col in filters or not term.strip():
            raise ValueError(f'Expected a single COLUMN=TEXT condition per column: {condition!r}')
        filters[col] = term
    unit = args.unit_column
    if unit is None:
        candidates = [name for name in names if name.strip().casefold() in ('unit', 'units', '单位')]
        if len(candidates) > 1:
            raise ValueError('Multiple unit columns. Specify --unit-column.')
        unit = candidates[0] if candidates else None
    required = [args.group, *keys, args.value, *filters]
    if unit is not None:
        required.append(unit)
    if len(set(required)) != len(required):
        raise ValueError('Use distinct group, key, value, filter and unit columns')
    missing = set(required) - set(names)
    if missing:
        raise ValueError(f'Missing columns {sorted(missing)}. Available: {names}')
    groups = {args.left: {}, args.right: {}}
    vectors = 0
    while True:
        line = reader.line_num + 1
        values = next(reader, None)
        if values is None:
            break
        if len(values) != len(names):
            raise ValueError(f'Line {line}: expected {len(names)} columns, found {len(values)}')
        row = dict(zip(names, values))
        group = row[args.group]
        if group not in groups or any(row[k] != v for k, v in filters.items()):
            continue
        if unit is not None and row[unit] != args.unit:
            if args.unit_column is not None or not _numeric_vector(row[unit]):
                raise ValueError(f'Line {line}: unit conflict {row[unit]!r} vs {args.unit!r}')
            vectors += 1
        parts = [row[k] for k in keys]
        if any(not part.strip() for part in parts):
            raise ValueError(f'Line {line}: missing key for {keys}')
        point = json.dumps(parts, ensure_ascii=False, separators=(',', ':'))
        bucket = groups[group]
        if point in bucket:
            raise ValueError(f'Duplicate key {point} for {group!r} at lines {bucket[point][0]} and {line}')
        value = row[args.value]
        try:
            number = float(value)
        except ValueError:
            number = math.nan
        if not math.isfinite(number):
            raise ValueError(f'Line {line}: expected a finite number in {args.value!r}')
        bucket[point] = (line, value)
    for group, bucket in groups.items():
        if not bucket:
            raise ValueError(f'No rows for {args.group}={group!r} after filtering')
    if vectors:
        if vectors != sum(map(len, groups.values())):
            raise ValueError(f'Mixed scalar labels and arrays in unit column {unit!r}')
        unit = f'(declared, {unit!r} contains numeric arrays)'
    return keys, filters, groups, unit or '(declared)'


def compare(args):
    from .evidence_cli import compare_and_report
    from .evidence_tables import SIDES, difference_unit
    from .run_evidence_sources import checked_path

    root = args.project.resolve()
    raw = args.csv.read_bytes()
    keys, filters, groups, unit = _select(args, raw)
    digest = hashlib.sha256(raw).hexdigest()
    content = checked_path(root, 'content')
    content.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='comparison-', dir=content))
    original = folder / 'input.csv'
    original.write_bytes(raw)
    source = original.relative_to(root).as_posix()
    conditions = {'source': args.csv.name, 'groups': json.dumps(list(groups), ensure_ascii=False),
                  'group_column': args.group, 'key_columns': json.dumps(keys, ensure_ascii=False),
                  'value_column': args.value, 'unit_column': unit,
                  'filters': json.dumps(filters, ensure_ascii=False)}
    percent = difference_unit(args.unit) != args.unit
    request = {'limitations': '同一张表的分组对照。计算列为左组，参照列为右组，按原始文本键配对。'
               '仅描述差异，不构成独立验证。original_line 指向输入原表的起始行，计入表头。'
               + ('两组原值以百分数表示，差值与绝对差的单位为百分点（pp）。' if percent else '')}
    for side, (group, bucket) in zip(SIDES, groups.items()):
        path = folder / (side + '.csv')
        with path.open('x', encoding='utf-8', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(['point', 'value', 'group', 'original_line'])
            for point, (line, value) in bucket.items():
                writer.writerow([point, value, group, line])
        request[side] = {
            'path': path.relative_to(root).as_posix(),
            'source': f'{args.csv.name} · {args.group}={group} · {args.value}',
            'originals': [source], 'source_columns': ['group', 'original_line'],
            'columns': {'id': 'point', 'value': 'value'}, 'quantity': args.quantity,
            'unit': args.unit, 'location': args.keys, 'statistic': 'Raw CSV reading',
            'conditions': conditions,
        }
    item = compare_and_report(root, None, request)

    def decoded(point):
        return dict(zip(keys, json.loads(point)))

    rows = []
    for pair in item['rows']:
        point = pair['point_id']
        row = {'keys': decoded(point), 'difference': pair['difference']}
        for side, group in [('left', args.left), ('right', args.right)]:
            line, value = groups[group].get(point, (None, None))
            row[side] = float(value) if value is not None else None
            row[side + '_line'] = line
        rows.append(row)
    return {
        'status': item['status'], 'run_id': item['run_id'], 'comparison_id': item['id'],
        'project': str(root), 'report': item['report'], 'solver_started': False,
        'source_sha256': digest, 'group': args.group, 'left': args.left, 'right': args.right,
        'where': filters, 'quantity': args.quantity, 'unit': args.unit, 'value': args.value,
        'unit_column': unit, 'difference_unit': difference_unit(args.unit),
        'difference_basis': 'left - right', 'matched_count': item['matched_count'],
        'left_only': [decoded(p) for p in item['simulation_only']],
        'right_only': [decoded(p) for p in item['reference_only']],
        'max_absolute_difference': item['max_absolute_difference'],
        'max_keys': [decoded(p) for p in item['max_point_ids']], 'rows': rows,
    }


def run(args):
    try:
        result = compare(args)
        code = 0 if result['status'] == 'descriptive' else 1
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError, csv.Error) as error:
        result = {'status': 'invalid', 'message': str(error)}
        code = 2
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(',', ':')))
    return code
