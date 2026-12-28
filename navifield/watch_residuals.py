"""Compare one steady watch record with literal fvSolution thresholds only."""

import math
import re
import stat
from pathlib import Path

from .foam_compat import _dictionary, _number, _tokens
from .watch import _local

_FIELDS = {"Ux": "U", "Uy": "U", "Uz": "U", "p": "p", "k": "k", "omega": "omega"}
_MAX_BYTES = 512 * 1024


def _require(test, message):
    if not test:
        raise ValueError(message)


def _controls(path):
    source = _local(Path(path))
    info = source.stat()
    _require(
        stat.S_ISREG(info.st_mode) and 0 < info.st_size <= _MAX_BYTES,
        "需要不超过 512 KiB 的本地常规文件",
    )
    with source.open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    _require(len(raw) == info.st_size, "读取期间文件大小改变")
    text = raw.decode("utf-8-sig")
    # A quote may not conceal a comment delimiter, directive or substitution.
    # Use the existing non-executing dictionary reader after this lexical check.
    for token in re.finditer(
        r'//[^\r\n]*|/\*.*?\*/|"[^"\r\n]*"|/\*|\*/|"', text, re.DOTALL
    ):
        value = token[0]
        _require(
            value not in {'"', "/*", "*/"}
            and not (
                value.startswith('"') and any(s in value for s in ("//", "/*", "*/"))
            ),
            "不支持不完整或含歧义的注释或引号",
        )
    tokens = _tokens(text)
    _require(
        tokens.count("SIMPLE") == 1 and tokens.count("residualControl") == 1,
        "仅支持一个 SIMPLE 和一个 residualControl",
    )
    root = _dictionary(iter(tokens))
    _require(
        set(root) <= {"FoamFile", "solvers", "SIMPLE", "relaxationFactors"}
        and all(isinstance(item, dict) for item in root.values()),
        "存在未支持的顶层配置",
    )
    if "FoamFile" in root:
        header = root["FoamFile"]
        _require(
            header.get("object") == "fvSolution"
            and header.get("format") == "ascii"
            and header.get("class") == "dictionary",
            "需要 ASCII fvSolution 字典",
        )
    simple = root.get("SIMPLE", {})
    _require(
        all(
            re.fullmatch(r"[A-Za-z_]\w*", key)
            and (key == "residualControl" or isinstance(value, str) and value)
            for key, value in simple.items()
        ),
        "SIMPLE 含未支持的模式或嵌套配置",
    )
    controls = simple.get("residualControl")
    _require(
        isinstance(controls, dict) and set(controls) == set(_FIELDS.values()),
        "SIMPLE.residualControl 必须且只能逐项指定 p、U、k、omega",
    )
    limits = {key: _number(value) for key, value in controls.items()}
    _require(all(value > 0 for value in limits.values()), "阈值必须是正有限标量")
    return limits


def _integer(value):
    return type(value) is int and value >= 0


def _measurement(value):
    return type(value) in (float, int) and value >= 0 and math.isfinite(value)


def _last_initials(result):
    _require(
        isinstance(result, dict)
        and result.get("schema") == "navifield.watch/1"
        and result.get("solver") == "simpleFoam"
        and result.get("axis") == "iteration"
        and result.get("event") == "end_marker"
        and result.get("end_seen") is True,
        "缺少单次 simpleFoam 正常结束的日志标记",
    )
    first, last, steps = (
        result.get(k) for k in ("first_iteration", "last_iteration", "steps")
    )
    _require(
        all(_integer(v) for v in (first, last, steps))
        and steps > 0
        and last - first + 1 == steps,
        "迭代编号或步数不完整",
    )
    alerts = result.get("alerts", [])
    _require(
        isinstance(alerts, list)
        and not set(alerts).intersection(
            {
                "duplicate_iteration",
                "repeated_equation",
                "iteration_gap",
                "residuals_truncated",
                "convergence_iteration_mismatch",
            }
        )
        and result.get("reported_converged_iteration", last) == last,
        "日志存在迭代或方程重复、缺步、残差截断或迭代号冲突",
    )
    _require(
        _integer(result.get("timing_iteration"))
        and result["timing_iteration"] == last
        and _measurement(result.get("execution_s")),
        "末步缺少一致的计时记录",
    )
    evidence = result.get("evidence")
    _require(
        isinstance(evidence, dict)
        and all(
            _integer(evidence.get(key))
            for key in ("last_iteration_line", "timing_line", "end_line")
        )
        and 0
        < evidence["last_iteration_line"]
        < evidence["timing_line"]
        < evidence["end_line"],
        "末步、计时、结束行证据缺失或顺序异常",
    )
    residuals = result.get("residuals")
    _require(isinstance(residuals, dict), "缺少末步残差")
    initials = {}
    for field in _FIELDS:
        row = residuals.get(field)
        _require(
            isinstance(row, dict)
            and _measurement(row.get("initial"))
            and _measurement(row.get("final"))
            and _integer(row.get("iterations")),
            f"末步 {field} 的残差记录不完整或无效",
        )
        initials[field] = row["initial"]
    return initials


def evaluate_controls(result: dict, path: str | Path) -> dict:
    """Never execute a dictionary, modify the observation or infer convergence."""
    out = {
        "criterion": "last_initial_lt_limit",
        "convergence_verified": False,
        "met": None,
    }
    try:
        limits = _controls(path)
    except (OSError, TypeError, UnicodeError, OverflowError):
        return dict(
            out, status="unsupported", reason="无法读取本地 UTF-8 fvSolution 字典"
        )
    except ValueError as exc:
        return dict(out, status="unsupported", reason=str(exc))
    out["limits"] = limits
    try:
        initials = _last_initials(result)
    except (TypeError, OverflowError):
        return dict(out, status="indeterminate", reason="日志记录含无效值")
    except ValueError as exc:
        return dict(out, status="indeterminate", reason=str(exc))
    equations = {}
    failed = []
    for field, key in _FIELDS.items():
        value, limit = initials[field], limits[key]
        equations[field] = {"initial": value, "limit": limit, "met": value < limit}
        if value >= limit:
            failed.append(field)
    return dict(
        out,
        status="not_met" if failed else "met",
        met=not failed,
        reason="末步初始残差未全部低于阈值" if failed else "末步六项初始残差均低于阈值",
        iteration=result["last_iteration"],
        equations=equations,
        failed=failed,
    )
