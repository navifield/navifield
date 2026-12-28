"""Validate two independent checkMesh logs and the written Cartesian grid."""

from __future__ import annotations

import itertools
import math
import re
from decimal import Decimal

from .foam_case import CORE, MESH, NUMBER, clean, existing, require
from .foam_checks import _blocks, _entry
from .foam_counts import _topology
from .mesh_astra import _file, _hash
from .mesh_block_dict import lines, suggest
from .mesh_history import local

TARGETS = {
    "min_face_weight": 0.35,
    "min_volume_ratio": 0.50,
    "max_aspect_ratio": 10.0,
    "max_non_orthogonality_deg": 0.01,
    "max_skewness": 0.001,
}
ASPECT_POLICY = {
    "rule": "strict_nonincrease",
    "tolerance": 0,
    "comparison": "decimal_checkMesh_log",
    "near_rounding_relative_hint_only": 1e-12,
    "positive_delta_status": "needs_decision",
}
_ASPECT = r"Max aspect ratio\s*[=:]"


def _log(path):
    text = _file(local(path), 8 * 1024**2).decode("utf8", errors="replace")
    require(
        len(re.findall(r"(?m)^[ \t]*End[ \t]*\r?$", text)) == 1
        and text.rstrip().endswith("End")
        and not re.search(
            r"FOAM FATAL|segmentation fault|failed\s+\d+\s+mesh|MPI_ABORT|^\s*\*{3}\w",
            text,
            re.IGNORECASE | re.MULTILINE,
        ),
        f"{path.name} 未正常结束或包含失败标记",
    )
    return text


def _token(text, pattern):
    matches = re.findall(
        pattern + r"\s*(" + NUMBER + r")(?=\.?(?:\s|$))",
        text,
        re.IGNORECASE | re.MULTILINE,
    )
    require(
        len(matches) == 1 and math.isfinite(float(matches[0])),
        "质量指标缺失或重复 " + pattern,
    )
    return matches[0]


def _value(text, pattern):
    return float(_token(text, pattern))


def _check(text, extended):
    require(
        len(re.findall(r"^\s*Mesh OK\.\s*$", text, re.MULTILINE)) == 1
        and _value(text, r"Number of regions\s*:") == 1
        and "Non-orthogonality check OK." in text
        and "Face vertices OK." in text
        and "Face pyramids OK." in text,
        "缺少完整的单区 Mesh OK 证据",
    )
    result = {
        "cells": _value(text, r"^\s*cells:"),
        "max_aspect_ratio": _value(text, _ASPECT),
        "max_non_orthogonality_deg": _value(text, r"Mesh non-orthogonality Max\s*[=:]"),
        "max_skewness": _value(text, r"Max skewness\s*="),
        "min_volume_m3": _value(text, r"Min(?:imum)? volume\s*="),
        "total_volume_m3": _value(text, r"Total volume\s*="),
    }
    if extended:
        result.update(
            min_face_weight=_value(text, r"Face interpolation weight\s*:\s*minimum:"),
            min_volume_ratio=_value(text, r"Face volume ratio\s*:\s*minimum:"),
        )
    return result


def _points(path, expected):
    # Each grid point must occupy one unique Cartesian product index.
    text = clean(_file(path, 128 * 1024**2).decode("ascii"))
    match = re.fullmatch(
        r"\s*FoamFile\s*\{[^{}]+\}\s*(\d+)\s*\((.*)\)\s*;?\s*", text, re.DOTALL
    )
    nx, ny, nz = map(len, expected)
    require(match and int(match[1]) == nx * ny * nz, "网格点数与声明不符")
    lookup = [{round(x, 10): i for i, x in enumerate(axis)} for axis in expected]
    require(all(len(a) == len(b) for a, b in zip(lookup, expected)), "坐标间距过小")
    seen = bytearray(nx * ny * nz)
    actual = [[None] * len(axis) for axis in expected]
    before = 0
    body = match[2]
    for row in re.finditer(r"\(([^()]*)\)", body):
        require(not body[before : row.start()].strip(), "坐标格式异常")
        before = row.end()
        xyz = row[1].split()
        require(len(xyz) == 3, "网格点维度异常")
        position = 0
        for d, raw in enumerate(xyz):
            value = float(raw)
            index = lookup[d].get(round(value, 10))
            if index is None:
                # Permit last-digit round-off either side of a quantization boundary.
                import bisect

                at = bisect.bisect_left(expected[d], value)
                index = min(
                    (max(at - 1, 0), min(at, len(expected[d]) - 1)),
                    key=lambda k: abs(expected[d][k] - value),
                )
            require(
                abs(value - expected[d][index]) <= 1e-10, "实际分区线或几何轮廓发生变化"
            )
            actual[d][index] = value
            position = position * len(expected[d]) + index
        require(not seen[position], "出现重复网格点")
        seen[position] = 1
    require(not body[before:].strip() and all(seen), "网格点记录不完整")
    return actual


def mesh_files(case):
    return {name: _hash(existing(case, MESH + name)) for name in CORE}


def audit(folder, block, grading):
    case = folder / "case"
    _log(folder / "blockMesh.log")
    standard, extended = (
        _log(folder / name) for name in ("standard.log", "extended.log")
    )
    std = _check(standard, False)
    ext = _check(extended, True)
    require(
        all(
            math.isclose(v, ext[k], rel_tol=1e-6, abs_tol=1e-16) for k, v in std.items()
        ),
        "标准和扩展检查指标冲突",
    )
    raw = _token(extended, _ASPECT)
    require(
        Decimal(raw) == Decimal(_token(standard, _ASPECT)), "标准与扩展纵横比不一致"
    )
    ext["max_aspect_ratio_raw"] = raw
    inventory = _topology(case)
    require(
        inventory["cells"] == math.prod(block["counts"]) == ext["cells"],
        "声明和实际单元数不符",
    )
    expected = block["patches"]
    boundary = _blocks(
        clean(existing(case, MESH + "boundary").read_text(encoding="ascii"))
    )
    require(
        inventory["boundary_faces"] == {k: v[0] for k, v in expected.items()}
        and all(_entry(boundary[k], "type") == v[1] for k, v in expected.items()),
        "补丁类型或面数发生变化",
    )
    actual = _points(existing(case, MESH + "points"), lines(block, grading))
    widths = [[b - a for a, b in itertools.pairwise(axis)] for axis in actual]
    jumps = [max(max(a / b, b / a) for a, b in itertools.pairwise(w)) for w in widths]
    worst = max(jumps)
    for key, value in (
        ("min_face_weight", 1 / (1 + worst)),
        ("min_volume_ratio", 1 / worst),
        ("min_volume_m3", math.prod(min(w) for w in widths)),
        ("total_volume_m3", math.prod(sum(w) for w in widths)),
    ):
        require(
            ext[key] > 0 and math.isclose(ext[key], value, rel_tol=2e-5),
            "checkMesh 与坐标实测不符 " + key,
        )
    for key in ("max_aspect_ratio", "max_non_orthogonality_deg", "max_skewness"):
        require(0 <= ext[key] <= TARGETS[key], "超过固定质量限制 " + key)
    ends = []
    for axis, sections in zip(widths, block["sections"]):
        offset = 0
        for _, n in sections:
            ends.append([axis[offset], axis[offset + n - 1]])
            offset += n
    ext.update(
        segment_end_widths_m=ends,
        cells=inventory["cells"],
        axis_jumps=jumps,
        standard_ok=True,
        extended_ok=True,
        boundary_faces=inventory["boundary_faces"],
    )
    return ext, suggest(block, actual, grading)


def aspect_check(history, metrics):
    """Use printed decimals for acceptance. The round-off flag never admits an increase."""
    baseline = history[0]["metrics"] if history else metrics
    first = str(baseline.get("max_aspect_ratio_raw", baseline["max_aspect_ratio"]))
    last = str(metrics.get("max_aspect_ratio_raw", metrics["max_aspect_ratio"]))
    before, after = Decimal(first), Decimal(last)
    delta = after - before
    threshold = before * Decimal(str(ASPECT_POLICY["near_rounding_relative_hint_only"]))
    near = 0 < delta <= threshold
    return {
        **ASPECT_POLICY,
        "baseline_raw": first,
        "current_raw": last,
        "delta": float(delta),
        "delta_decimal": str(delta),
        "strict_pass": after <= before
        and after <= Decimal(str(TARGETS["max_aspect_ratio"])),
        "near_rounding": near,
        "hint": "纵横比微增，可能受舍入影响。严格不升条件未满足，需人工判断。"
        if near
        else None,
    }


def decision(history, metrics, proposed, grading):
    check = aspect_check(history, metrics)
    if not check["strict_pass"]:
        if check["near_rounding"]:
            return "needs_decision", "ASPECT_RATIO_INCREASE_NEAR_ROUNDING"
        return "needs_decision", "ASPECT_RATIO_WORSENED"
    if all(metrics[k] >= TARGETS[k] for k in ("min_face_weight", "min_volume_ratio")):
        return "passed", "QUALITY_TARGET_MET"
    if (
        history
        and metrics["min_face_weight"]
        <= history[-1]["metrics"]["min_face_weight"] + 1e-6
    ):
        return "needs_decision", "NO_IMPROVEMENT"
    if proposed == grading or any(p["grading"] == proposed for p in history):
        return "needs_decision", "NO_NEW_GRADING"
    return "continue", "TRANSITION_LIMIT"
