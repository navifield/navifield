"""Portable plots and per-point tables for the existing offline evidence report."""
import csv
from html import escape
import io
import json
import os
import tempfile
from urllib.parse import quote

from .evidence_tables import DEFINITIONS, OUTPUT_COLUMNS, SIDES, difference_unit
from .run_evidence_sources import checked_path


def _e(value):
    return escape(str(value), quote=True) if value is not None else '—'


def _number(value):
    return format(value, '.8g') if value is not None else '—'


def write_text(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf-8', newline='',
                                     delete=False) as stream:
        stream.write(content)
    try:
        os.replace(stream.name, path)
    finally:
        if os.path.exists(stream.name):
            os.unlink(stream.name)


def _chart(record, delta):
    rows = [r for r in record['rows'] if r['pairing'] == 'matched']
    if not rows:
        return ''
    series = [('difference', '#803d86', '计算 − 参照')] if delta else [
        ('simulation', '#195ea0', '计算'), ('reference', '#ba4d16', '参照')]
    values = [float(row[key]) for row in rows for key, _, _ in series]
    if delta:
        values.append(0.)
    scale = max(abs(min(values)), abs(max(values))) or 1.
    lo, hi = min(values) / scale, max(values) / scale
    if lo == hi:
        lo, hi = min(lo, 0.), max(hi, 0.)
        if lo == hi:
            hi = 1.
    def y(value):
        return 212 - 146 * (value / scale - lo) / (hi - lo)

    def x(index):
        return 480 if len(rows) == 1 else 88 + 800 * index / (len(rows) - 1)

    spec = record['request']['simulation']
    unit = difference_unit(spec['unit']) if delta else spec['unit']
    label = f'{"差值" if delta else spec["quantity"]} [{unit}]'
    title = ('逐点偏差' if delta else '计算与参照') + f' · {len(rows)} 点'
    conditions = ', '.join(f'{k}={v}' for k, v in spec['conditions'].items())
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 980 296" role="img" '
           'style="width:100%;font:13px sans-serif;background:#fff" aria-label="' + _e(title) + '">',
           f'<title>{_e(title)} · {_e(conditions)}</title>',
           f'<text x="12" y="22" font-weight="bold">{_e(title)}</text>',
           f'<text x="12" y="48">{_e(label)}</text>']
    for tick in range(5):
        norm = lo + (hi - lo) * tick / 4
        pos = 212 - 146 * tick / 4
        svg.append(f'<path d="M88 {pos}H888" stroke="#dce3e7"/>'
                   f'<text x="82" y="{pos+4}" text-anchor="end">{_e(format(norm * scale, ".4g"))}</text>')
    if delta:
        svg.append(f'<path d="M88 {y(0):.2f}H888" stroke="#39464f"/>')
    for i, (key, color, name) in enumerate(series):
        svg.append(f'<text x="{715+i*95}" y="22" fill="{color}">● {_e(name)}</text>')
        for index, row in enumerate(rows):
            svg.append(f'<circle cx="{x(index):.2f}" cy="{y(float(row[key])):.2f}" r="3.3" '
                       f'fill="{color}" fill-opacity=".8"><title>{_e(row["point_id"])} · '
                       f'{_e(name)} {_e(row[key])}</title></circle>')
    for index in sorted({round(k * (len(rows) - 1) / min(7, len(rows) - 1 or 1))
                         for k in range(min(8, len(rows)))}):
        svg.append(f'<text x="{x(index):.2f}" y="235" text-anchor="middle">{_e(rows[index]["point_id"])}</text>')
    svg.append('<text x="488" y="259" text-anchor="middle">测点号（等距排列）</text>'
               f'<text x="12" y="283">{_e(conditions)}</text></svg>')
    return ''.join(svg)


def _table(headers, rows):
    return ('<table><thead><tr>' + ''.join('<th>' + _e(h) + '</th>' for h in headers)
            + '</tr></thead><tbody>' + ''.join('<tr>' + ''.join('<td>' + _e(cell) + '</td>' for cell in row)
                                              + '</tr>' for row in rows) + '</tbody></table>')


def section(root, output, record):
    if record['status'] in ('integrity_error', 'invalid_reference'):
        reasons = record['integrity']['issues'] or [record.get('reason')]
        return (f'<section><h2>{_e(record["id"])} · {_e(record["status"])}</h2>'
                f'<p>{_e(" ".join(reasons))}</p></section>')
    request = record['request']
    folder = output.parent / record['id']
    folder.mkdir(parents=True, exist_ok=True)
    csv_text = io.StringIO(newline='')
    writer = csv.DictWriter(csv_text, fieldnames=OUTPUT_COLUMNS)
    writer.writeheader()
    writer.writerows(record['rows'])
    write_text(folder / 'points.csv', csv_text.getvalue())
    headings = ('测点', '配对状态', '计算', '参照', '计算 − 参照', '绝对差', '有符号相对差 (%)',
                '计算行', '参照行', '计算列', '参照列', '计算来源单元格', '参照来源单元格')
    parts = [f'<section><h2>{_e(request["simulation"]["quantity"])} · {_e(record["id"])}</h2>',
             f'<p>归档时间 {_e(record["created_at"])} · 运行 {_e(record["run_id"])} · '
             f'计算 {record["simulation_count"]} 点，参照 {record["reference_count"]} 点，'
             f'配对 {record["matched_count"]} 点。</p>']
    status = {'within_tolerance': '全量逐点在给定容差内', 'outside_tolerance': '存在超差测点',
              'descriptive': '描述差异（无容差）', 'no_matches': '无相同测点号',
              'source_changed': '项目原件已更新或移除，所列数值仅重现封存版本，需用新参照复核',
              'conditions_unverified': '工况与留存字段未完整对应，待核对',
              'partial': '部分配对，仅统计匹配子集'}[record['status']]
    unit = _e(difference_unit(request['simulation']['unit']))
    parts.append(f'<p>{status}。平均绝对差 {_number(record["mae"])} {unit}，'
                 f'最大绝对差 {_number(record["max_absolute_difference"])} {unit}，'
                 f'对应点号 {_e(", ".join(record["max_point_ids"]) or None)}。</p>')
    parts.append(_table(('端点', '工况绑定'), (
        (side, json.dumps(binding, ensure_ascii=False)) for side, binding in record['condition_binding'].items())))
    if record['source_changes']:
        parts.append(_table(('来源', '路径', '封存 SHA-256', '当前 SHA-256'), (
            (item['role'], item['path'], item['archived_sha256'], item['current_sha256'])
            for item in record['source_changes'])))
    if request.get('abs_tolerance') is not None:
        parts.append(f'<p>逐点绝对容差 {_e(request["abs_tolerance"])} {unit} · {_e(request["acceptance_basis"])}</p>')
    if request.get('limitations'):
        parts.append(f'<p>{_e(request["limitations"])}</p>')
    for side, title in zip(SIDES, ('计算', '参照')):
        spec, pin = request[side], record['sources'][side]
        rel = os.path.relpath(checked_path(root, pin['path']), output.parent).replace(os.sep, '/')
        parts.append(f'<h3>{title}来源</h3><p>{_e(spec["source"])} · <a href="{quote(rel)}">{_e(pin["path"])}</a></p>')
        parts.append(_table(('字段', '归档值'), [
            ('原路径', spec['path']), ('SHA-256', pin['sha256']), ('来源运行', pin.get('run_id')),
            *((key, spec[key]) for key in DEFINITIONS),
            *((key, json.dumps(spec.get(key, {}), ensure_ascii=False)) for key in ('conditions', 'columns', 'point_fields'))]))
        for path in spec.get('originals', []):
            upstream = record['originals'][path]
            link = os.path.relpath(checked_path(root, upstream['path']), output.parent).replace(os.sep, '/')
            parts.append(f'<p>上游原件 <a href="{quote(link)}">{_e(path)}</a> · {_e(upstream["sha256"])}</p>')
    for delta, name in ((False, 'overlay'), (True, 'deviation')):
        svg = _chart(record, delta)
        if svg:
            write_text(folder / (name + '.svg'), svg)
            parts.append('<figure>' + svg + '</figure>')
    parts.append(f'<p><a href="{record["id"]}/points.csv">逐点对照 CSV</a> · '
                 '差值按计算减参照，MAE 对配对点等权。有符号相对差为差值除以参照绝对值；'
                 '参照为零或超出数值范围时留空。行号从 1 起并计入表头。</p>')
    parts.append(_table(headings, ([r[k] for k in OUTPUT_COLUMNS] for r in record['rows'])))
    return ''.join(parts) + '</section>'
