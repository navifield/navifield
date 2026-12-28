"""Publish one deterministic local report for a mesh check or monitor result."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from .mesh_history import local
from .review import _save
from .review_html import _STYLE, _fields, _text
from .terminal_report_detail import STEP, coverage, render_step, render_transient

_MESH = "navifield.mesh-block/1"
_WATCH = "navifield.watch/1"
_BATCH = "navifield.watch.batch/1"

_METRICS = (
    ("cells", "单元数", "个"),
    ("max_non_orthogonality_deg", "最大非正交角", "°"),
    ("max_skewness", "最大偏斜度", "无量纲"),
    ("max_aspect_ratio", "最大长宽比", "无量纲"),
    ("min_volume_m3", "最小单元体积", "m³"),
    ("total_volume_m3", "总体积", "m³"),
    ("min_face_weight", "最小面插值权重", "无量纲"),
    ("min_volume_ratio", "最小体积比", "无量纲"),
)

_EVENTS = {
    "snapshot": "已读取快照",
    "fatal": "日志报告致命错误",
    "timeout": "达到监测时限",
    "no_progress": "监测窗口内无进展",
    "producer_alert": "数据源报告异常",
    "courant_limit": "超过指定 Courant 数上限",
    "end_marker": "日志出现 End 标记",
    "end_before_target": "出现 End 标记，未达到目标",
    "inactive_before_target": "数据源停止，未达到目标",
    "targets_reached": "已达到各项监测目标",
    "target_reached": "已达到一项监测目标",
    "batch_target": "已达到指定批次计数",
    "plan_count_reached": "已达到计划计数",
    "sample_target": "已达到样本数目标",
    "time_target": "已达到时间目标",
    "invalid": "输入无效",
    "input_lost": "输入文件丢失",
    "input_replaced": "输入已更换或截断",
    "input_missing": "缺少输入",
    "watching": "仍在监测",
    "time_regressed": "记录轴回退",
    "input_restarted": "日志在结束标记后重新开始",
    "exited_without_end": "进程已退出，日志未见 End",
    "batch_regressed": "批次进度回退",
    "invalid_status": "状态文件无效",
    "incomplete_log": "日志或末步记录不完整",
    "time_step_mismatch": "实际步长与指定值不符",
    "reported_nonconvergence": "求解器自报未收敛",
}


def report_paths(output: str | Path) -> tuple[Path, Path]:
    """Return the HTML and JSON paths without creating either."""
    stem = local(Path(output))
    if not stem.name or stem.suffix not in ("", ".html", ".json"):
        raise ValueError("Specify a report name, .html or .json")
    return local(stem.with_suffix(".html")), local(stem.with_suffix(".json"))


def _table(labels, rows):
    head = "".join(f'<th scope="col">{_text(x)}</th>' for x in labels)
    body = "".join(
        "<tr>" + "".join(f"<td>{_text(x)}</td>" for x in row) + "</tr>" for row in rows
    )
    return (
        f"<div><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"
    )


def _present(row, labels):
    return [(label, row[key]) for key, label in labels if row.get(key) is not None]


def _mesh(result, summary):
    status = result.get("status")
    label = {
        "preview": "计划预览，尚未执行",
        "passed": "背景网格检查通过",
        "needs_decision": "需人工复核",
        "budget_exhausted": "已到预算限制",
        "failed": "网格检查未通过",
        "cancelled": "作业已取消",
        "continue": "当前轮已结束，仍需下一轮检查",
        "invalid": "输入无效",
    }.get(status)
    if not label:
        raise ValueError("Unknown block mesh status")
    before, after = (
        result.get(k) if result.get(k) is not None else {}
        for k in ("baseline", "final")
    )
    if not isinstance(before, dict) or not isinstance(after, dict):
        raise TypeError("Expected baseline and final mesh metrics")
    if status == "passed" and (
        result.get("native_run") is not True
        or type(after.get("cells")) is not int
        or after["cells"] < 1
        or after.get("failed_checks")
        or after.get("standard_ok") is not True
        or after.get("extended_ok") is not True
        or type(after.get("min_volume_m3")) not in (int, float)
        or after["min_volume_m3"] <= 0
    ):
        raise ValueError("Inconsistent mesh success record")
    summary.update(
        status=status,
        native_run=result.get("native_run"),
        rounds_used=result.get("rounds_used"),
        cells=after.get("cells"),
    )
    if isinstance(result.get("reason"), str):
        summary["reason"] = result["reason"][:240]
    entries = _present(
        result,
        (
            ("reason", "终止原因"),
            ("mode", "模式"),
            ("rounds_used", "已用轮数"),
            ("elapsed_seconds", "批次耗时（s）"),
            ("details", "本机证据目录"),
            ("approval_sha256", "计划 SHA-256"),
        ),
    )
    rows = []
    for key, name, unit in _METRICS:
        a, b = before.get(key), after.get(key)
        if any(x is not None and type(x) not in (int, float) for x in (a, b)):
            raise ValueError("Expected numeric mesh metrics")
        rows.append((name, unit, a, b))
    body = _fields(entries) if entries else ""
    if before or after:
        for k, label_text in (
            ("standard_ok", "标准检查通过"),
            ("extended_ok", "扩展检查通过"),
        ):
            rows.append(
                (
                    label_text,
                    "—",
                    *[
                        "是"
                        if item.get(k) is True
                        else "否"
                        if item.get(k) is False
                        else None
                        for item in (before, after)
                    ],
                )
            )
        body += "<h2>背景网格指标</h2>" + _table(
            ("指标", "单位", "基准", "最近已核对轮次"), rows
        )
        strict = result.get("aspect_check")
        if strict:
            summary["aspect_check"] = {
                k: strict.get(k)
                for k in ("strict_pass", "delta_decimal", "near_rounding")
            }
            body += "<h3>纵横比严格比较</h3>" + _fields(
                [
                    ("基线原值", strict.get("baseline_raw")),
                    ("末轮原值", strict.get("current_raw")),
                    ("末轮减基线", strict.get("delta_decimal")),
                    ("满足不增加", "是" if strict.get("strict_pass") is True else "否"),
                ]
            )
            if strict.get("near_rounding") and not strict.get("strict_pass"):
                body += "<aside>增量接近舍入误差。按原值未达标，需复核，未自动放宽要求。</aside>"
        if after.get("boundary_faces"):
            body += "<h3>边界面数</h3>" + _fields(after["boundary_faces"].items())
        if status in ("failed", "cancelled", "budget_exhausted"):
            body += "<p>表中仅展示已有测量。未完成的轮次可能没有新指标。</p>"
    return (
        label,
        body,
        (
            "本次只记录背景网格检查。单元数和几何指标不能证明实际部件的几何保真度、"
            "网格独立性或流动求解收敛。未提供的指标不作通过判定。"
        ),
    )


def _watch_section(row):
    event = row.get("event")
    if not isinstance(event, str) or not event:
        raise ValueError("Missing watch event")
    steady = row.get("axis") == "iteration" or row.get("solver") == "simpleFoam"
    transient = row.get("solver") == "pimpleFoam"
    residual_label = "最大初始残差" if steady else "数据源自报最大绝对残差"
    if transient:
        # The pimpleFoam reader resets this maximum on each Time marker.
        residual_label = (
            "末步最大初始残差（含各次校正）"
            if row.get("end_seen") or event == "end_marker"
            else "当前步最大初始残差（截至所读记录）"
        )
    values = [("监测事件", _EVENTS.get(event, event))]
    values.extend(
        _present(
            row,
            (
                ("log_path", "监测日志"),
                ("exit_path", "退出记录"),
                ("process_error", "退出核查异常"),
                ("message", "说明"),
                ("reason", "原始终止标记"),
                ("diagnostic", "诊断"),
                ("failed_phase", "失败阶段"),
                ("solver", "求解器"),
                ("phase", "阶段"),
                ("launcher_phase", "启动器阶段"),
                ("case", "当前工况"),
                ("tag", "工况组"),
                ("done", "已完成数"),
                ("total", "计划数"),
                ("active_step", "当前步"),
                ("steps_total", "工况计划步数"),
                ("idle_s", "无进展时长（s）"),
                ("co", "最近 Courant 数"),
                ("peak_co", "峰值 Courant 数"),
                ("max_abs_residual", residual_label),
            ),
        )
    )
    labels = (
        (
            ("first_iteration", "首个迭代号"),
            ("last_iteration", "末个迭代号"),
            ("steps", "本段迭代记录数"),
            ("reported_converged_iteration", "求解器自报收敛迭代号"),
            ("timing_iteration", "计时对应迭代号"),
            ("execution_s", "求解器 ExecutionTime（s）"),
            ("clock_s", "求解器 ClockTime（s）"),
        )
        if steady
        else (
            ("first_time_s", "首个物理时刻（s）"),
            ("time_s", "末个物理时刻（s）"),
            ("delta_t_s", "时间步长（s）"),
            ("end_s", "目标时刻（s）"),
            ("steps", "本段时间步数"),
        )
    )
    values.extend(_present(row, labels))
    if row.get("alerts"):
        values.append(("日志提示", "、".join(str(alert) for alert in row["alerts"])))
    if "end_seen" in row:
        values.append(("End 标记", "已见" if row["end_seen"] is True else "未见"))
    if "samples" in row:
        unit = row.get("value_unit") or row.get("unit") or "源列单位未声明"
        values.extend(
            _present(
                row,
                (
                    ("samples", "样本数"),
                    ("value_column", "取值列序号"),
                    ("mean", f"算术均值（{unit}）"),
                    ("last", f"末值（{unit}）"),
                ),
            )
        )
    body = _fields(values)
    residuals = row.get("residuals")
    if residuals:
        if not isinstance(residuals, dict) or not all(
            isinstance(v, dict) for v in residuals.values()
        ):
            raise TypeError("Expected per-equation residuals")
        entries = [
            (k, v.get("initial"), v.get("final"), v.get("iterations"))
            for k, v in residuals.items()
        ]
        labels = ("变量", "初始残差", "最终残差", "线性迭代次数")
        if transient:
            labels += ("本步求解次数", "本步最大初始残差")
            entries = [
                (
                    *line,
                    residuals[line[0]].get("solves"),
                    residuals[line[0]].get("max_initial"),
                )
                for line in entries
            ]
        body += "<h3>最近一次记录的线性求解残差</h3>" + _table(labels, entries)
    control = row.get("residual_control")
    if control:
        label = {
            "met": "末轮初始残差达标",
            "not_met": "末轮初始残差未达标",
            "unsupported": "字典不支持自动核对",
            "indeterminate": "证据不足",
        }.get(control["status"], "需复核")
        body += "<h3>SIMPLE 残差条件</h3>" + _fields(
            [
                ("核对结果", label),
                ("字典", control.get("source")),
                ("起始 SHA-256", control.get("initial_sha256")),
                ("核对迭代", control.get("iteration")),
                ("依据", control.get("reason")),
            ]
        )
        if control.get("equations"):
            body += _table(
                ("变量", "末轮初始残差", "上限（严格小于）", "达标"),
                [
                    (name, eq["initial"], eq["limit"], "是" if eq["met"] else "否")
                    for name, eq in control["equations"].items()
                ],
            )
        body += "<p>本项只比较日志末轮初始残差与输入字典阈值。守恒、实验符合程度和网格无关性仍需独立核验。</p>"
    continuity = row.get("continuity")
    if continuity:
        if not isinstance(continuity, dict):
            raise TypeError("Expected continuity metrics")
        body += "<h3>连续性误差</h3>" + _fields(
            _present(
                continuity,
                (("sum_local", "局部总和"), ("global", "全局"), ("cumulative", "累计")),
            )
        )
    evidence = row.get("evidence")
    if isinstance(evidence, dict):
        locations = _present(
            evidence,
            (
                ("bytes", "已读字节"),
                ("first_iteration_line", "首个迭代行"),
                ("last_iteration_line", "末个迭代行"),
                ("timing_line", "计时行"),
                ("continuity_line", "连续性误差行"),
                ("convergence_line", "收敛声明行"),
                ("end_line", "End 所在行"),
                ("fatal_line", "错误行"),
            ),
        )
        if locations:
            body += "<h3>日志定位</h3>" + _fields(locations)
    return body


def _watch(result, summary):
    rows = result.get("rows") if result["schema"] == _BATCH else [result]
    event = result.get("event")
    if (
        not isinstance(rows, list)
        or not rows
        or not all(isinstance(row, dict) for row in rows)
        or not isinstance(event, str)
        or not event
    ):
        raise ValueError("Invalid watch event or source list")
    summary.update(
        status=event, event=event, sources=len(rows), waited_s=result.get("waited_s")
    )
    if len(rows) == 1:
        if rows[0].get("residual_control"):
            controls = rows[0]["residual_control"]
            summary["residual_control"] = {
                k: controls.get(k) for k in ("status", "met", "failed")
            }
        summary.update(
            {
                k: rows[0][k]
                for k in (
                    "steps",
                    "first_iteration",
                    "last_iteration",
                    "clock_s",
                    "reported_converged_iteration",
                    "end_seen",
                    "time_s",
                    "samples",
                    "mean",
                    "last",
                    "done",
                    "total",
                    "active_step",
                    "steps_total",
                )
                if k in rows[0]
            }
        )
    entries = _present(
        result, (("checks", "检查次数"), ("waited_s", "监测等待时长（s）"))
    )
    body = _fields(entries) if entries else ""
    for pos, row in enumerate(rows, 1):
        if row.get("solver") == "pimpleFoam" or "transient_check" in row:
            body += render_transient(row, summary if len(rows) == 1 else {}, _table)
        body += (
            f"<h2>{pos:02d}　{_text(row.get('source', '未指定来源'))}</h2>"
            + _watch_section(row)
        )
    return (
        _EVENTS.get(event, event),
        body,
        (
            "监测结果只反映所读记录。稳态迭代号不表示物理时间。End、达到监测目标和求解器自报收敛"
            "均不能单独证明工程收敛或网格独立性。不同数据源分别解读。"
        ),
    )


def _process(result, summary):
    process = result.get("process")
    if process is None and "process_verified" not in result:
        return ""
    if process is None and result.get("process_verified") is False:
        summary["process_verified"] = False
        return "<aside>外部进程尚未核验。请核对本次退出记录。</aside>"
    if not isinstance(process, dict):
        raise TypeError("Expected a process record")
    verified = result.get("process_verified")
    if verified is not None and type(verified) is not bool:
        raise TypeError("Expected a process verification flag")
    summary["process_verified"] = verified
    fields = (
        ("exit_code", "进程退出码"),
        ("job_empty", "作业内进程已清空"),
        ("solver_started", "宿主已启动求解器"),
        ("elapsed_s", "宿主耗时（s）"),
        ("check_mesh_ok", "checkMesh 检查通过"),
        ("cells", "网格单元数（个）"),
        ("reason", "宿主终止原因"),
        ("log_sha256", "日志 SHA-256"),
    )
    summary["process"] = {k: process[k] for k, _ in fields[:6] if k in process}
    entries = [("宿主报告已核验进程", verified)] + [
        (label, process.get(key)) for key, label in fields
    ]
    rows = [
        (label, ("是" if v else "否") if type(v) is bool else v) for label, v in entries
    ]
    note = ""
    if (
        process.get("exit_code") not in (0, None)
        or process.get("job_empty") is False
        or process.get("check_mesh_ok") is False
        or verified is False
    ):
        note = "<aside>外部作业有异常或未完成核验。监测事件不能代替作业验收。</aside>"
    return "<h2>外部作业记录</h2>" + note + _fields(rows)


def _render(result, report, record, title):
    if not isinstance(result, dict) or result.get("schema") not in (
        _MESH,
        _WATCH,
        _BATCH,
        STEP,
    ):
        raise ValueError("Unsupported terminal result schema")
    if (
        result.get("solver_started") is not False
        or result.get("convergence_verified", False) is not False
    ):
        raise ValueError("Expected a non-solving, unverified result")
    mesh = result["schema"] in (_MESH, STEP)
    heading = title or {
        _MESH: "背景网格检查报告",
        STEP: "STEP 流体域网格验收报告",
    }.get(
        result["schema"],
        "瞬态计算监测报告"
        if result.get("solver") == "pimpleFoam" or "transient_check" in result
        else "计算监测记录",
    )
    data = json.dumps(
        result, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False
    )
    digest = hashlib.sha256(data.encode()).hexdigest()
    summary = {
        "schema": "navifield.terminal-report/1",
        "source_schema": result["schema"],
        "html": str(report),
        "record": str(record),
        "solver_started": False,
        "convergence_verified": False,
    }
    snapshot = json.loads(data)
    if snapshot["schema"] == STEP:
        label, body, boundary = render_step(snapshot, summary, _table)
    else:
        label, body, boundary = (_mesh if mesh else _watch)(snapshot, summary)
    process = _process(snapshot, summary)
    coverage(snapshot, summary)
    content = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_text(heading)}</title><style>{_STYLE}</style></head><body>
<header><small>NaviField Open　/　工程复核</small><h1>{_text(heading)}</h1></header>
<p class="summary"><strong>{_text(label)}</strong>　{_text(summary["status"])}</p>
{process}{body}<h2>工程限制</h2><aside>{boundary} {"网格检查工具" if mesh else "监测工具"}未启动求解器。</aside>
<footer><p>配套数据　{_text(record.name)}　·　{_text(result["schema"])}</p>
<p>JSON 内容摘要（UTF-8，LF）　SHA-256　{digest}</p></footer></body></html>"""
    return summary, content, data


def _raw(text):
    # review._save uses the platform's native newline conversion.
    return text.replace("\n", os.linesep).encode("utf-8")


def _checked_pair(summary, report, record, content, data, reused, expected):
    for path, text, key in (
        (record, data, "json_sha256"),
        (report, content, "html_sha256"),
    ):
        raw = _raw(text)
        if (
            not path.is_file()
            or path.stat().st_size != len(raw)
            or path.read_bytes() != raw
        ):
            raise ValueError(f"Missing or inconsistent terminal report: {path.name}")
        summary[key] = hashlib.sha256(raw).hexdigest()
    if expected is not None and (
        not isinstance(expected, str)
        or not re.fullmatch("[0-9a-fA-F]{64}", expected)
        or expected.lower() != summary["json_sha256"]
    ):
        raise ValueError("Terminal JSON does not match the expected SHA-256")
    return dict(
        summary,
        reused=reused,
        pair_verified=True,
        expected_sha256_matched=True if expected is not None else None,
    )


def verify_terminal_report(
    output: str | Path, *, expected_sha256: str | None = None, title: str | None = None
) -> dict:
    """Check an existing pair without a solver, project reads or any writes.

    Pin the original JSON file digest to detect replacement of both files together.
    A matching pair by itself is an integrity check, never an engineering verdict.
    """
    report, record = report_paths(output)
    if not record.is_file() or not report.is_file():
        raise FileNotFoundError("Both the HTML and JSON report files are required")
    if record.stat().st_size > 32 * 1024**2:
        raise ValueError("Terminal JSON exceeds the 32 MiB read limit")
    try:
        result = json.loads(record.read_bytes().decode("utf-8"))
        summary, content, data = _render(result, report, record, title)
    except (
        RecursionError,
        OverflowError,
        TypeError,
        AttributeError,
        KeyError,
        IndexError,
    ) as exc:
        raise ValueError("Malformed terminal report record") from exc
    # Compare canonical bytes too, rejecting duplicate keys and edited metadata.
    return _checked_pair(summary, report, record, content, data, True, expected_sha256)


def write_terminal_report(
    result: dict, output: str | Path, *, title: str | None = None
) -> dict:
    """Write exactly one pair. Reuse identical contents and reject other collisions."""
    report, record = report_paths(output)
    summary, content, data = _render(result, report, record, title)
    if len(_raw(data)) > 32 * 1024**2:
        raise ValueError("Terminal JSON exceeds the 32 MiB read limit")
    reuse = report.exists() or record.exists()
    if reuse:
        try:
            return _checked_pair(summary, report, record, content, data, True, None)
        except ValueError as exc:
            raise FileExistsError("Existing report differs or is incomplete.") from exc
    report.parent.mkdir(parents=True, exist_ok=True)
    _save(report, record, content, data)
    return _checked_pair(summary, report, record, content, data, False, None)
