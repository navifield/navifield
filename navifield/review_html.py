"""Offline report for compare-table JSON and optional navifield.preflight/1 JSON."""

from __future__ import annotations

from html import escape
from math import isfinite

_STYLE = """
*{box-sizing:border-box}body{margin:auto;max-width:1140px;padding:4vw;color:#152f42;
font:15px/1.65 system-ui,"Microsoft YaHei",sans-serif;overflow-wrap:anywhere}
header{border-top:5px solid #006859;padding-top:18px}
small{color:#006859;font-weight:bold;letter-spacing:.08em}
h1{margin:6px 0;font-size:1.8rem}h2{margin:30px 0 10px;font-size:1.25rem}
h3{font-size:1rem;margin-bottom:6px}h2,h3{break-after:avoid}
.summary{padding:14px 18px;background:#e9f5f2;border-left:4px solid #006859}
strong{font-size:1.15rem;color:#00584d}aside{padding:10px 16px;background:#fff6e3;border-left:4px solid #ad6c00}
div{overflow:auto}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:.92em}
th,td{padding:8px 10px;border-bottom:1px solid #d3dfe5;text-align:left;vertical-align:top}
th{background:#edf2f6}tbody th{width:23%}.data td,.data th{text-align:right;white-space:pre}
.data .key{text-align:left}.peak{color:#00584d;background:#e9f5f2;font-weight:600}
tr{break-inside:avoid}td,span{white-space:pre-wrap}footer{color:#466073;font-size:.9em}
@media print{body{padding:0;font-size:10pt}div{overflow:visible}.data td,.data th{white-space:pre-wrap}
td,th{padding:4px}table{table-layout:fixed}thead{display:table-header-group}}
"""


def _text(value):
    return escape(str(value)) if value is not None else "未提供"


def _pairs(items):
    return "，".join(f"{_text(k)}={_text(v)}" for k, v in items.items())


def _fields(entries):
    return (
        "<table><tbody>"
        + "".join(
            f'<tr><th scope="row">{_text(k)}</th><td>{_text(v)}</td></tr>'
            for k, v in entries
        )
        + "</tbody></table>"
    )


def _case(case, index):
    status = case["status"]
    verdict = {
        "read_only": "仅可只读复核，当前工作台不能原样复算。",
        "plannable": "可生成工作台计划，尚未确认能否原样复算。",
        "error": "预检失败，无法判断能否原样复算。",
    }.get(status, "未识别的预检状态，无法判断能否原样复算。")
    missing = (
        "信息不完整"
        if status == "error" or case.get("unreadable_metadata")
        else "预检未列出"
    )
    files = case.get("library_files", {})
    libraries = sorted(set(case.get("libraries", [])).union(*files.values()))
    dependencies = [
        f"{lib} ← "
        + (
            "、".join(path for path, libs in files.items() if lib in libs)
            or "未给出文件"
        )
        for lib in libraries
    ]
    boundaries = [
        f"{entry['type']} ← {entry['file']}"
        for entry in case.get("unsupported_boundaries", [])
    ]
    entries = [
        ("原样复算", verdict),
        ("预检状态与原因", f"{status} · {case.get('reason') or '未说明'}"),
        ("求解器 / application", case.get("application") or missing),
        ("求解模块 / solver", case.get("solver") or missing),
        ("动态库与声明文件", "\n".join(dependencies) or missing),
        ("源项及附加配置文件", "\n".join(case.get("extra_sources", [])) or missing),
        ("不支持的边界类型与文件", "\n".join(boundaries) or missing),
    ]
    if case.get("unreadable_metadata"):
        entries.append(("未能读取的文件", "\n".join(case["unreadable_metadata"])))
    if case.get("planned_applications"):
        entries.append(("计划使用的程序", "、".join(case["planned_applications"])))
    entries.append(("后续核对", case.get("next_action")))
    return f"<h3>算例 {index}　{_text(case.get('path'))}</h3>" + _fields(entries)


def _preflight(data):
    if data is None:
        return "<p>未提供算例预检，无法判断能否原样复算。</p>"
    if (
        data.get("schema") != "navifield.preflight/1"
        or data.get("solver_started") is not False
    ):
        raise ValueError("需要原始只读 preflight/1 预检结果")
    return (
        "<p>来源为 NaviField Open 只读预检。求解器和模块取自各算例的 system/controlDict。"
        "结果表与输入算例是否属于同一版本尚未核实，预检未启动求解。</p>"
        + (
            "".join(_case(case, i) for i, case in enumerate(data["cases"], 1))
            or "<p>未列出算例，无法判断能否原样复算。</p>"
        )
    )


def _readings(c):
    rows = c["rows"]
    if not rows or c["matched_count"] != len(rows) or c["left_only"] or c["right_only"]:
        raise ValueError("需要完整配对的数据")
    keys = list(rows[0]["keys"])
    if not keys:
        raise ValueError("缺少配对键")
    header = "".join(f'<th class="key">{_text(k)}</th>' for k in keys)
    unit = _text(c["unit"])
    du = _text(c["difference_unit"])
    header += (
        f"<th>左组 · {_text(c['left'])} [{unit}]</th><th>右组 · {_text(c['right'])} [{unit}]</th>"
        f"<th>左减右 [{du}]</th><th>绝对差 [{du}]</th><th>左源行</th><th>右源行</th>"
    )
    body = []
    peak = c["max_absolute_difference"]
    seen = set()
    maxima = {tuple(point[k] for k in keys) for point in c["max_keys"]}
    for row in rows:
        point = tuple(row["keys"][k] for k in keys)
        if point in seen or set(row["keys"]) != set(keys):
            raise ValueError("配对键重复或不一致")
        seen.add(point)
        values = [row[k] for k in ("left", "right", "difference")]
        if not all(type(v) in (float, int) and isfinite(v) for v in values):
            raise ValueError("对照值必须为有限数")
        absolute = abs(row["difference"])
        if absolute > peak or (point in maxima and absolute != peak):
            raise ValueError("最大绝对差与明细不符")
        mark = ' class="peak"' if point in maxima else ""
        cells = "".join(f'<td class="key">{_text(v)}</td>' for v in point)
        values.extend([absolute, row["left_line"], row["right_line"]])
        cells += "".join(f"<td>{_text(v)}</td>" for v in values)
        body.append(f"<tr{mark}>{cells}</tr>")
    if not maxima or not maxima <= seen:
        raise ValueError("最大绝对差对应的键不在明细内")
    return (
        f'<div><table class="data"><thead><tr>{header}</tr></thead>'
        f"<tbody>{''.join(body)}</tbody></table></div>"
    )


def _mesh_rows(preflight):
    inventory = (preflight or {}).get("mesh_inventory")
    if not inventory:
        return ""
    rows = []
    for item in inventory:
        for r in item["records"] or [{}]:
            values = (
                item["case"],
                r.get("source", "无可核对记录"),
                r.get("cells", "—"),
                r.get("estimated_cells", "—"),
                r.get("error", "—"),
            )
            rows.append(
                "<tr>" + "".join(f"<td>{_text(v)}</td>" for v in values) + "</tr>"
            )
    return (
        "<h2>网格规模与证据</h2><p>单元编号读回与字典估算分列。"
        "点和面仅检查表头声明。此项不验证网格质量，也不代表表中的网格版本已匹配。</p>"
        "<div><table><thead><tr><th>算例</th><th>来源</th><th>网格单元</th>"
        "<th>字典预计单元</th><th>限制</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>"
    )


def render(comparison: dict, preflight: dict | None, note: str = "") -> str:
    """Return self-contained UTF-8 HTML text. Inputs, including note, are plain data."""
    c = comparison
    if (
        c.get("status") != "descriptive"
        or c.get("solver_started") is not False
        or c.get("difference_basis") != "left - right"
    ):
        raise ValueError("需要 compare-table 完整的描述性对照结果")
    table = _readings(c)
    maxima = "；".join(_pairs(point) for point in c["max_keys"])
    du = _text(c["difference_unit"])
    if du == "pp":
        du += "（百分点）"
    where = _pairs(c["where"]) or "未指定额外筛选"
    remarks = f"<h2>复核备注</h2><span>{_text(note)}</span>" if note else ""
    source = _fields(
        [
            ("项目目录", c["project"]),
            ("原证据报告（项目内）", c["report"]),
            ("记录号 / 对照编号", f"{c['run_id']} / {c['comparison_id']}"),
            ("原始 CSV · SHA-256", c["source_sha256"]),
            ("单位来源", c["unit_column"]),
        ]
    )
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>{_text(c["quantity"])} · 工程复核</title><style>{_STYLE}</style></head>
<body><header><small>NAVIFIELD　/　工程复核</small>
<h1>{_text(c["quantity"])} · 两组数据对照</h1>
<p>分组列 <span>{_text(c["group"])}</span>　左组 <span>{_text(c["left"])}</span>　右组 <span>{_text(c["right"])}</span></p></header>
<section class="summary">共 {_text(c["matched_count"])} 对　最大绝对差
<strong>{_text(c["max_absolute_difference"])} {du}</strong><br>对应工况　<span>{maxima}</span></section>
<p>数值列 <span>{_text(c["value"])}</span> [{_text(c["unit"])}]　共同筛选条件　<span>{where}</span></p>
<aside>两档数据仅描述已配对工况的差异，不能据此确立网格独立性或时间步独立性，也不能替代实验验证。</aside>
<h2>逐项对照</h2>{table}
<p>按原始文本键配对，差值为左组减右组。源行是 CSV 中记录的起始行号，表头计为第 1 行。</p>
{_mesh_rows(preflight)}<h2>输入算例与复算条件</h2>{_preflight(preflight)}{remarks}
<footer><h2>NF Open 对照记录</h2>{source}</footer></body></html>"""
