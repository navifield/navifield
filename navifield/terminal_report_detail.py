"""Read-only sections for physical-time watches and native STEP mesh checks."""

from __future__ import annotations

import re

from .review_html import _fields

STEP = "navifield.step-mesh/1"
_STEP_STATUS = {
    "passed": "STEP 网格检查通过",
    "needs_review": "需复核，网格未放行",
    "budget_exhausted": "预算已用尽，网格未放行",
    "stalled": "网格改善停滞，需复核",
    "failed": "建网或检查失败",
    "cancelled": "网格作业取消",
    "continue": "当前轮结束，仍需下一轮检查",
    "invalid": "输入无效",
    "preview": "计划预览，尚未建网",
}
_CONDITIONS = {
    "process": "宿主退出与进程清理",
    "end": "End 标记",
    "complete": "日志及末步完整",
    "timestep": "时间步长",
    "target": "目标物理时刻",
    "step_count": "完成步数",
    "courant": "Courant 数",
    "residuals": "线性求解残差记录",
    "continuity": "连续性记录",
    "flow": "宿主通量核查",
}


def _status(flag):
    return "通过" if flag is True else "未通过" if flag is False else "未核验"


def _rows(obj, keys):
    return [(name, obj.get(key)) for key, name in keys]


def _checks(checks, labels):
    return [(title, _status(checks.get(key))) for key, title in labels.items()]


def _list(values):
    if not isinstance(values, list):
        return None
    return "、".join(map(str, values)) or "无"


def _sha(value):
    return (
        isinstance(value, str)
        and re.fullmatch(r"[0-9a-f]{64}", value, re.IGNORECASE) is not None
    )


def _provided(obj, *keys):
    return all(obj.get(key) not in (None, "", [], {}) for key in keys)


def coverage(result, summary):
    """Report what is documented, never infer a successful verification."""
    groups = {"terminal": True, "scope": True}
    if result["schema"] == STEP:
        trials = result.get("attempts") or []
        groups.update(
            input=_provided(result, "source", "step_sha256", "approval_sha256"),
            budget=_provided(
                result, "max_cells", "max_rounds", "wall_seconds", "elapsed_seconds"
            ),
            metrics=_provided(
                result, "cells", "max_non_ortho", "max_skewness", "min_volume_m3"
            ),
            quality=_provided(result, "standard_ok", "extended_ok", "coverage_ok"),
            attempts=bool(trials),
            defects=isinstance(result.get("defects"), dict),
            ports=_provided(result, "ports", "port_orientation_preserved"),
            cad=bool(result.get("cad_face_count")),
            toolchain=bool(result.get("toolchain")),
            evidence=bool(trials)
            and all(
                _provided(
                    t.get("evidence") or {},
                    "audit",
                    "standard_log",
                    "extended_log",
                    "round_file",
                )
                for t in trials
            ),
        )
    elif result["schema"] == "navifield.mesh-block/1":
        groups.update(
            baseline=bool(result.get("baseline")),
            final=bool(result.get("final")),
            aspect_check=bool(result.get("aspect_check")),
            evidence=bool(result.get("details")),
        )
    elif "rows" in result:
        groups["sources"] = bool(result["rows"])
    elif "solver" in result or "log_path" in result or "transient_check" in result:
        groups.update(
            evidence=bool(result.get("evidence")) and bool(result.get("log_path")),
            process=bool(result.get("process")),
            log_hash=_sha(result.get("observed_log_sha256")),
            timing=_provided(result, "execution_s", "clock_s"),
            end_marker=_provided(result, "end_seen"),
            residuals=bool(result.get("residuals")),
            continuity=_provided(
                result.get("continuity") or {}, "sum_local", "global", "cumulative"
            ),
        )
        if result.get("solver") == "pimpleFoam" or "transient_check" in result:
            groups.update(
                physical_time=_provided(
                    result, "first_time_s", "time_s", "completed_steps"
                ),
                timestep=_provided(result, "min_delta_t_s", "max_delta_t_s"),
                target=_provided(result, "target_time_s", "target_reached"),
                courant=_provided(result, "peak_co", "max_co"),
                transient_check=bool(result.get("transient_check")),
                flow_check=bool(result.get("flow_check")),
            )
        elif result.get("solver") == "simpleFoam":
            groups.update(
                iterations=_provided(result, "first_iteration", "last_iteration"),
                residual_control=bool(result.get("residual_control")),
            )
    summary.update(
        covered=[k for k, v in groups.items() if v],
        missing=[k for k, v in groups.items() if not v],
    )


def _flow(flow, table):
    if not flow:
        return "<aside>未提供末场通量记录，流量平衡未核验。</aside>"
    body = "<h3>宿主末场核查</h3>" + _fields(
        [
            ("核查结果", _status(flow.get("passed"))),
            *_rows(
                flow,
                (
                    ("inlet_mL_min", "入口流量（mL/min）"),
                    ("outlet_mL_min", "出口流量（mL/min）"),
                    ("body_m3_s", "内部截面流量（m³/s）"),
                    ("section_faces", "内部截面面数"),
                    ("flow_error", "进出口相对偏差（无量纲）"),
                    ("body_flux_error", "内部截面相对偏差（无量纲）"),
                    ("fields_sha256", "末场文件摘要 SHA-256"),
                ),
            ),
        ]
    )
    if flow.get("checks"):
        body += _fields(
            _checks(
                flow["checks"],
                {
                    "inlet_target": "入口目标",
                    "no_outlet_backflow": "出口无回流",
                    "flow_balance": "进出口平衡",
                    "body_balance": "内部截面平衡",
                    "wall_zero": "壁面通量为零",
                },
            )
        )
        checkpoints = {}
        for key, value in flow["checks"].items():
            if m := re.fullmatch(
                r"(checkpoint|k_positive|omega_positive|nut_positive)_(\d+)", key
            ):
                checkpoints.setdefault(int(m[2]), {})[m[1]] = value
        if checkpoints:
            body += "<h3>宿主各保存时刻的检查</h3>" + table(
                ("步号", "截面与边界通量", "k ≥ 0", "ω > 0", "νt ≥ 0"),
                [
                    (
                        step,
                        *(
                            _status(items.get(k))
                            for k in (
                                "checkpoint",
                                "k_positive",
                                "omega_positive",
                                "nut_positive",
                            )
                        ),
                    )
                    for step, items in sorted(checkpoints.items())
                ],
            )
    if flow.get("checkpoints"):
        rows = [
            (
                pt.get("step"),
                pt.get("time_s"),
                pt.get("max_speed_m_s"),
                pt.get("p_range_m2_s2"),
                pt.get("fields_sha256"),
            )
            for pt in flow["checkpoints"]
        ]
        body += "<h3>保存时刻</h3>" + table(
            (
                "步号",
                "时刻（s）",
                "最大速度（m/s）",
                "运动压力范围（m²/s²）",
                "场文件摘要 SHA-256",
            ),
            rows,
        )
    return body


def render_transient(row, summary, table):
    audit = row.get("transient_check") or {}
    flow = row.get("flow_check")
    checks = dict(audit.get("checks") or {})
    for key in audit.get("missing", []):
        checks[key] = None
    status = audit.get("status")
    if status not in (None, "passed", "failed", "incomplete"):
        raise ValueError("Unknown transient check status")
    if audit.get("engineering_validated"):
        raise ValueError("Monitoring cannot validate engineering performance")
    if status == "passed" and (
        row.get("event") != "end_marker"
        or row.get("end_seen") is not True
        or row.get("log_complete") is not True
        or any(checks.get(k) is not True for k in _CONDITIONS if k != "flow" or flow)
        or any(x is not True for x in checks.values())
        or row.get("process_verified") is not True
        or row.get("target_reached") is not True
        or row.get("dt_verified") is not True
        or row.get("steps") != audit.get("expected_steps")
        or row.get("completed_steps") != row.get("steps")
        or not _provided(row, "peak_co", "max_co", "continuity", "residuals")
        or not 0 <= row["peak_co"] <= row["max_co"]
        or checks.get("flow") is True
        and not flow
        or (flow and flow.get("passed") is not True)
    ):
        raise ValueError("Inconsistent transient acceptance result")
    summary["transient_check"] = {
        "status": status,
        "failed": [k for k in _CONDITIONS if checks.get(k) is False],
        "missing": [
            k
            for k in _CONDITIONS
            if type(checks.get(k)) is not bool and (k != "flow" or "flow" in checks)
        ],
    }
    summary.update(
        completed_steps=row.get("completed_steps"), peak_co=row.get("peak_co")
    )
    if flow:
        summary["flow_check"] = {"passed": flow.get("passed")}
    verdict = {
        "passed": "已核对的运行条件通过",
        "failed": "运行条件未通过",
        "incomplete": "运行证据不足",
    }.get(status, "未提供运行验收结论")
    body = f"<h2>瞬态监测 · {verdict}</h2>"
    body += _fields(
        [
            ("结论依据", audit.get("reason")),
            ("计划步数", audit.get("expected_steps")),
            ("规定步长（s）", audit.get("expected_dt_s", row.get("expected_dt_s"))),
            *_rows(
                row,
                (
                    ("start_time_s", "起始物理时刻（s）"),
                    ("completed_steps", "计时完整的时间步数"),
                    ("last_complete_time_s", "末个完整时间步的物理时刻（s）"),
                    ("target_time_s", "目标物理时刻（s）"),
                    ("first_delta_t_s", "首个时间步长（s）"),
                    ("min_delta_t_s", "最小时间步长（s）"),
                    ("max_delta_t_s", "最大时间步长（s）"),
                    ("timing_time_s", "计时对应物理时刻（s）"),
                    ("execution_s", "求解器 ExecutionTime（s）"),
                    ("clock_s", "求解器 ClockTime（s）"),
                    ("first_co", "首个 Courant 数"),
                    ("max_co", "指定 Courant 数上限"),
                    ("outer_iterations", "末步 PIMPLE 外迭代编号"),
                    ("pimple_nonconverged_steps", "PIMPLE 自报未收敛步数"),
                    ("stall_s", "无进展时限（s）"),
                    ("timeout_s", "监测时限（s）"),
                ),
            ),
        ]
    )
    if row.get("missing_equations"):
        body += _fields([("缺少方程", _list(row["missing_equations"]))])
    body += "<h3>逐项验收</h3>" + _fields(_checks(checks, _CONDITIONS))
    if not checks or summary["transient_check"]["missing"] or not flow:
        body += "<aside>未核验的条件不计为通过。</aside>"
    body += _flow(flow, table)
    locations = _rows(
        row,
        (
            ("events_path", "监测事件文件"),
            ("observed_log_sha256", "实时读取的日志 SHA-256"),
        ),
    )
    evidence = row.get("evidence") or {}
    line_names = {
        "first_time_line": "首步时刻行",
        "last_time_line": "末步时刻行",
        "peak_co_line": "峰值 Courant 数所在行",
        "start_time_line": "初场时刻行",
    }
    locations += [
        (line_names.get(key, key), value)
        for key, value in evidence.items()
        if key.endswith("_line")
        and key not in {"timing_line", "continuity_line", "end_line", "fatal_line"}
    ]
    body += "<h3>监测证据</h3>" + _fields(locations)
    body += "<aside>物理时刻与求解耗时分别记录。残差取各方程最近一次线性求解。连续性累计值不可解释为进出口流量偏差。时间步精度、网格无关性和实验符合程度仍需独立验证。</aside>"
    return body


_STEP_METRICS = (
    ("cells", "单元数（个）"),
    ("max_non_ortho", "最大非正交角（°）"),
    ("max_skewness", "最大偏斜度"),
    ("min_volume_m3", "最小单元体积（m³）"),
)
_STEP_GATES = {
    "standard_ok": "标准 checkMesh",
    "extended_ok": "扩展 checkMesh",
    "coverage_ok": "CAD 覆盖",
    "comparison_ok": "几何比较",
    "quality_passed": "网格质量",
}
_FAILED_LABELS = {
    "quality": "网格质量汇总",
    "screen": "质量初筛",
    "native_gate": "原生质量综合判定",
    "standard": "标准 checkMesh",
    "extended": "扩展 checkMesh",
    "audit": "网格审计",
    "coverage": "CAD 覆盖",
    "comparison": "几何比较",
    "cumulative_shape": "相对初始网格的几何比较",
    "limits": "网格指标限值",
}
_ROLES = {"inlet": "入口", "outlet": "出口", "wall": "壁面"}
_CAD_METRICS = {
    "relative_area_error": "相对面积误差",
    "center_error": "归一化中心偏差",
    "bounds_error": "归一化包围盒偏差",
}


def _failed_step(row):
    failed = row.get("failed_checks")
    if (
        not isinstance(failed, list)
        or not failed
        or not all(isinstance(key, str) for key in failed)
    ):
        return _list(failed)
    quality = row.get("quality") or row
    labels = []
    for key in failed:
        # Earlier records used "standard" for the aggregate native gate.
        # Never contradict the independently parsed standard checkMesh log.
        if key == "standard" and quality.get("standard_ok") is True:
            key = (
                "native_gate"
                if quality.get("native_gate") is False
                else "旧版质量标记（来源待核实）"
            )
        label = _FAILED_LABELS.get(key, key)
        if label not in labels:
            labels.append(label)
    return _list(labels)


def _within_limit(item):
    value, limit = item.get("final_error"), item.get("limit")
    if type(value) in (int, float) and type(limit) in (int, float):
        return 0 <= value <= limit
    return None


def _cad_details(trial, table):
    deviations = trial.get("cad_deviations") or []
    ports = trial.get("port_area_changes") or {}
    body = ""
    if deviations:
        rows = []
        for item in deviations:
            role, metric = item.get("role"), item.get("metric")
            rows.append(
                (
                    item.get("patch"),
                    _ROLES.get(role, role),
                    item.get("area_mm2"),
                    _CAD_METRICS.get(metric, metric),
                    item.get("raw_error"),
                    item.get("final_error"),
                    item.get("limit"),
                    _status(_within_limit(item)),
                    item.get("change_from_raw")
                    if metric == "relative_area_error"
                    else "—",
                )
            )
        body += "<h3>CAD 面偏差定位</h3>" + table(
            (
                "面组",
                "用途",
                "CAD 面积（mm²）",
                "指标",
                "原始误差",
                "优化后误差",
                "误差上限",
                "优化后判定",
                "面积相对变化",
            ),
            rows,
        )
        body += "<p>原始误差和优化后误差均以 CAD 为基准。</p>"
    if ports:
        body += "<h3>指定端口的面积相对变化</h3>" + _fields(
            _rows(ports, (("inlet", "入口"), ("outlet", "出口")))
        )
    if deviations or ports:
        body += "<p>面积相对变化以本轮原始网格为基准，负值表示缩小。端口方向保持不能证明壁面几何达标。</p>"
    return body


def _step_trial(num, trial, table):
    quality = trial.get("quality") or {}
    raw = trial.get("raw") or {}
    repair = trial.get("internal_repair") or {}
    action = {"generate": "生成网格", "repair_local": "独立局部修复"}.get(
        trial.get("action"), "未知动作"
    )
    body = f"<h3>第 {num} 轮 · {action}</h3>"
    body += _fields(
        _rows(
            trial,
            (
                ("id", "网格编号"),
                ("method", "方法"),
                ("parent_mesh", "父网格"),
                ("divisions", "分段数"),
                ("changed_points", "独立修复移动节点数"),
            ),
        )
        + [
            ("作业编号", _list(trial.get("jobs"))),
            ("未通过项", _failed_step(trial)),
        ]
    )
    metrics = [*_STEP_METRICS, ("regions", "连通区域数")]
    rows = [(label, raw.get(k), trial.get(k, quality.get(k))) for k, label in metrics]
    rows.extend(
        (label, _status(raw.get(k)), _status(quality.get(k)))
        for k, label in list(_STEP_GATES.items())[:3]
    )
    if "native_gate" in raw or "native_gate" in quality:
        rows.append(
            (
                _FAILED_LABELS["native_gate"],
                _status(raw.get("native_gate")),
                _status(quality.get("native_gate")),
            )
        )
    body += table(("检查项目", "原始网格", "优化后网格"), rows)
    if repair:
        adjustments = _rows(
            repair,
            (
                ("ring_repairs", "环带修复次数"),
                ("edge_star_passes", "边星调整次数"),
                ("polish_steps", "平滑步数"),
                ("moved_in_memory", "内存中移动的节点数"),
            ),
        )
        for key, label in (("fans", "扇区数"), ("joint_trials", "联合试验次数")):
            if key in repair:
                adjustments.append((label, repair[key]))
        if type(repair.get("interior_stars_applied")) is bool:
            adjustments.append(
                ("应用内部星形调整", "是" if repair["interior_stars_applied"] else "否")
            )
        flips = repair.get("flips") or {}
        for name, count in flips.items():
            label = {"3to2": "3→2", "2to3": "2→3"}.get(name, name)
            adjustments.append((f"{label} 拓扑翻转次数", count))
        body += "<h3>Astra 内置调整</h3>" + _fields(adjustments)
        if any(type(n) is int and n > 0 for n in flips.values()):
            body += "<aside>本轮内部发生拓扑翻转。内置调整不另计为独立局部修复轮次。</aside>"
    if trial.get("issues"):
        body += "<h3>本轮风险</h3>" + _fields([("原生检查提示", trial["issues"])])
    if trial.get("cad_error_max"):
        body += "<h3>CAD 覆盖误差</h3>" + _fields(
            _rows(
                trial["cad_error_max"],
                (
                    ("relative_area_error", "最大面积相对误差"),
                    ("relative_volume_error", "体积相对误差"),
                    ("center_error", "最大归一化中心偏差"),
                    ("bounds_error", "最大归一化包围盒偏差"),
                ),
            )
        )
    body += _cad_details(trial, table)
    defects = trial.get("defects") or {}
    original = raw.get("defects") or {}
    if defects or original:
        body += "<h3>缺陷计数</h3>" + table(
            ("缺陷", "原始网格", "优化后网格"),
            [
                (k, original.get(k), defects.get(k))
                for k in sorted(set(original) | set(defects))
            ],
        )
    evidence = trial.get("evidence") or {}
    raw_logs = "raw_standard_log" in evidence or "raw_extended_log" in evidence
    logs = (
        (
            ("raw_standard_log", "原始标准检查日志"),
            ("raw_extended_log", "原始扩展检查日志"),
            ("standard_log", "优化后标准检查日志"),
            ("extended_log", "优化后扩展检查日志"),
        )
        if raw_logs
        else (("standard_log", "标准检查日志"), ("extended_log", "扩展检查日志"))
    )
    body += "<h3>本轮证据</h3>" + _fields(
        _rows(
            evidence,
            (
                ("round_file", "轮次记录"),
                ("audit", "网格审计"),
                *logs,
            ),
        )
        + [("审计文件 SHA-256", trial.get("audit_sha256"))]
    )
    return body


def render_step(row, summary, table):
    status = row.get("status")
    if status not in _STEP_STATUS:
        raise ValueError("Unknown STEP status")
    trials = row.get("attempts") or []
    if not isinstance(trials, list) or not all(isinstance(t, dict) for t in trials):
        raise ValueError("Invalid STEP attempts")
    if status == "passed":
        last = trials[-1] if trials else {}
        q = last.get("quality") or {}
        if (
            not trials
            or row.get("native_run") is not True
            or row.get("rounds") != len(trials)
            or len(trials) > row.get("max_rounds", len(trials))
            or row.get("elapsed_seconds", 0) > row.get("wall_seconds", float("inf"))
            or not last.get("id")
            or row.get("mesh_id") != last["id"]
            or any(row.get(k) is not True or q.get(k) is not True for k in _STEP_GATES)
            or row.get("native_gate") is False
            or q.get("native_gate") is False
            or any(_within_limit(d) is False for d in last.get("cad_deviations") or [])
            or row.get("failed_checks") != []
            or last.get("failed_checks") != []
            or type(row.get("cells")) is not int
            or row["cells"] <= 0
            or row["cells"] > row.get("max_cells", row["cells"])
            or any(
                type(row.get(k)) not in (float, int) or row[k] != last.get(k)
                for k, _ in _STEP_METRICS
            )
            or row["min_volume_m3"] <= 0
            or q.get("regions") != 1
            or row.get("regions") != 1
            or row.get("port_orientation_preserved") is False
            or row.get("ports")
            and row.get("port_orientation_preserved") is not True
            or not 0 <= row["max_non_ortho"] <= 80
            or not 0 <= row["max_skewness"] <= 4
        ):
            raise ValueError("Inconsistent STEP success record")
    summary.update(
        status=status,
        native_run=row.get("native_run"),
        rounds=row.get("rounds"),
        mesh_id=row.get("mesh_id"),
        cells=row.get("cells"),
        reason=str(row.get("reason") or "")[:240],
    )
    body = _fields(
        _rows(
            row,
            (
                ("reason", "终态依据"),
                ("source", "输入 STEP"),
                ("mesh_mode", "网格策略"),
                ("step_batch", "执行方式"),
                ("divisions", "已批准的分段数"),
                ("details", "本机证据目录"),
                ("worker_log", "执行器日志"),
                ("mesh_id", "末次网格编号"),
                ("owner_job_id", "末次作业编号"),
                ("rounds", "已用轮数"),
                ("max_rounds", "轮次上限"),
                ("max_cells", "单网格单元数上限"),
                ("elapsed_seconds", "批次耗时（s）"),
                ("wall_seconds", "总时限（s）"),
            ),
        )
    )
    actions = [t.get("action") for t in trials]
    if all(a in ("generate", "repair_local") for a in actions) and any(
        "native_gate" in (t.get("quality") or {})
        or "cad_deviations" in t
        or "port_area_changes" in t
        for t in trials
    ):
        body += _fields(
            [
                ("已完成生成轮数", actions.count("generate")),
                ("已完成独立局部修复轮数", actions.count("repair_local")),
            ]
        )
    if status == "needs_review" and trials:
        if row.get("coverage_ok") is False and row.get("regions") == 1:
            body += "<aside>当前未放行。网格只有 1 个连通区域，CAD 覆盖未达标，已停止自动调整。汇总判定可能涉及同一缺陷。</aside>"
        else:
            body += "<aside>当前未放行。自动调整已停止，请按未通过项复核。汇总判定可能涉及同一缺陷。</aside>"
    elif status != "passed":
        body += (
            "<aside>当前未放行。中断时可能只保留前一轮读数，缺失字段未核验。</aside>"
        )
    resource = row.get("resource_observation")
    if resource:
        body += _fields(
            _rows(
                resource,
                (
                    ("cores", "核数上限"),
                    ("memory_limit_bytes", "内存上限（字节）"),
                    ("peak_job_commit_bytes", "作业峰值提交量（字节）"),
                    ("exit_code", "执行器退出码"),
                ),
            )
            + [
                (
                    "进程树已清空",
                    "是"
                    if resource.get("tree_empty") is True
                    else "否"
                    if resource.get("tree_empty") is False
                    else "未核验",
                )
            ]
        )
    body += "<h2>最近一次完成的网格检查</h2>" + _fields(
        _rows(
            row,
            (*_STEP_METRICS, ("regions", "连通区域数"), ("cad_face_count", "CAD 面数")),
        )
        + _checks(row, _STEP_GATES)
        + [("未通过项", _failed_step(row))]
    )
    body += "<p>本路线要求单连通域、正体积、最大非正交角 ≤ 80°、最大偏斜度 ≤ 4、CAD 归一化偏差 ≤ 0.01，并核对标准和扩展 checkMesh。单元上限按每次建网读回值检查。</p>"
    ports = row.get("ports")
    if ports:
        body += "<h3>端口与 CAD 面</h3>" + _fields(ports.items())
        body += _fields(
            [("端口方向保持", _status(row.get("port_orientation_preserved")))]
        )
    else:
        body += "<aside>未提供端口映射，端口方向未核验。</aside>"
    if row.get("defects") and not trials:
        body += "<h3>缺陷计数</h3>" + _fields(row["defects"].items())
    if trials:
        body += "<h2>逐轮记录</h2>" + "".join(
            _step_trial(i, trial, table) for i, trial in enumerate(trials, 1)
        )
    tools = row.get("toolchain") or {}
    body += "<h2>输入与工具证据</h2>" + _fields(
        _rows(
            row,
            (
                ("step_sha256", "STEP 文件 SHA-256"),
                ("ports_sha256", "端口依据 SHA-256"),
                ("approval_sha256", "审批摘要 SHA-256"),
            ),
        )
        + _rows(
            tools,
            (
                ("revision", "Astra 版本"),
                ("manifest_sha256", "工具清单 SHA-256"),
                ("tool_sha256", "OpenFOAM 配置 SHA-256"),
            ),
        )
    )
    if isinstance(tools.get("binaries"), dict):
        body += _fields([(f"{key} SHA-256", v) for key, v in tools["binaries"].items()])
    return (
        _STEP_STATUS[status],
        body,
        "原生双检与 CAD 覆盖结果限于本次 STEP 流体域。网格放行不证明网格独立性、边界条件正确性、求解收敛或实验符合程度。",
    )
