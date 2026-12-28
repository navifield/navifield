"""Read-only additional checks for OpenCFD input already scanned by foam_case.

Text is comment-free. Binary nonuniform bodies were skipped by masked() after
checking their byte length. Supply mesh list headers and control head in the
validation copy to cross-check global lengths and the original start policy.
"""

from __future__ import annotations

import math
import re

_MESH = "constant/polyMesh/"
_FLOAT = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
_VECTOR = re.compile(rf"\(\s*({_FLOAT})\s+({_FLOAT})\s+({_FLOAT})\s*\)")
_SCALAR = re.compile(rf"({_FLOAT})")
_KEY = re.compile(r"([A-Za-z_][\w.:-]*)\s*$")
_REF = re.compile(r"\b(?:p(?:_rgh)?Ref(?:Cell|Point|Value)?|pressureReference)\b")
_SPECIAL = {
    "pressureInletOutletVelocity": "U",
    "flowRateInletVelocity": "U",
    "movingWallVelocity": "U",
    "rotatingWallVelocity": "U",
    "noSlip": "U",
    "totalPressure": "p",
    "uniformTotalPressure": "p",
    "totalTemperature": "T",
    "inletOutletTotalTemperature": "T",
    "nutkWallFunction": "nut",
    "kqRWallFunction": "k",
    "omegaWallFunction": "omega",
    "compressible::alphatWallFunction": "alphat",
    "uniformInterpolatedDisplacement": "pointDisplacement",
}


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _blocks(text):
    """Direct named children only. Skip nested solver or function dictionaries."""
    found = {}
    depth = start = pos = 0
    name = None
    for item in re.finditer("[{}]", text):
        if item[0] == "{":
            if not depth:
                key = _KEY.search(text[pos : item.start()])
                name = key[1] if key else None
                start = item.end()
            depth += 1
        else:
            depth -= 1
            _require(depth >= 0, "字典括号不匹配")
            if not depth:
                if name:
                    _require(name not in found, "字典块重复")
                    found[name] = text[start : item.start()]
                pos = item.end()
    _require(depth == 0, "字典括号不匹配")
    return found


def _entry(text, name, optional=False):
    values = re.findall(
        r"(?:^|(?<=[;{}]))\s*" + re.escape(name) + r"\s+([^;{}]*);", text
    )
    if not values and optional:
        return None
    _require(len(values) == 1 and values[0].strip(), "字段缺失或重复：" + name)
    return values[0].strip()


def _header(body, name, kind):
    _require(
        _entry(body, "class") == kind and _entry(body, "object").strip('"') == name,
        "场文件类型或对象名不匹配",
    )
    fmt = _entry(body, "format")
    _require(fmt in ("ascii", "binary"), "不支持的文件编码")
    return fmt == "binary"


def _list_header(text):
    text = re.sub(r"//[^\n]*|/\*.*?\*/", " ", text, flags=re.DOTALL)
    match = re.search(r"\bFoamFile\s*\{[^{}]*\}\s*(\d+)\s*\(", text)
    _require(match, "缺少网格列表计数")
    return int(match[1])


def _mesh(txt):
    boundary = txt[_MESH + "boundary"]
    declared = _list_header(boundary)
    blocks = _blocks(boundary)
    _header(blocks.pop("FoamFile", ""), "boundary", "polyBoundaryMesh")
    _require(len(blocks) == declared and declared > 0, "网格补丁数量不匹配")
    sizes = {}
    start = end = None
    for name, patch in blocks.items():
        first, size = _entry(patch, "startFace"), _entry(patch, "nFaces")
        _require(first.isdigit() and size.isdigit(), "补丁面数及起点须为非负整数")
        first, size = int(first), int(size)
        if start is None:
            start = first
        _require(end is None or first == end, "网格补丁面范围重叠或有缺口")
        end = first + size
        sizes[name] = (size, _entry(patch, "type"))
    for name, count in (("neighbour", start), ("owner", end), ("faces", end)):
        if _MESH + name in txt:
            _require(
                _list_header(txt[_MESH + name]) == count, "网格面数与补丁范围不一致"
            )
    points = _list_header(txt[_MESH + "points"]) if _MESH + "points" in txt else None
    notes = re.findall(r"\bnCells\s*:\s*(\d+)", txt.get(_MESH + "owner", ""))
    cells = int(notes[0]) if notes else None
    return sizes, cells, points


def _array(value, vector, binary, expected):
    """Validate a literal uniform field or a dense nonuniform list."""
    count = 1
    literal = re.fullmatch(r"uniform\s+(.+)", value, re.DOTALL)
    if literal:
        body = literal[1]
    else:
        m = re.fullmatch(
            r"nonuniform\s+List<(scalar|vector)>\s*(\d+)\s*\((.*)\)", value, re.DOTALL
        )
        _require(
            m and m[1] == ("vector" if vector else "scalar"),
            "非均匀场元素类型错误或列表不完整",
        )
        count, body = int(m[2]), m[3]
        _require(expected is None or count == expected, "场列表长度与网格不一致")
        if binary:
            _require(not body.strip(), "二进制数组长度未通过检查")
            return
    pattern = _VECTOR if vector else _SCALAR
    cursor = values = 0
    for match in pattern.finditer(body):
        _require(
            not body[cursor : match.start()].strip()
            and (not values or vector or match.start() > cursor),
            "场数据含无效字符",
        )
        _require(
            all(math.isfinite(float(n)) for n in match.groups()), "场数据必须为有限数值"
        )
        cursor = match.end()
        values += 1
    _require(
        values == count and not body[cursor:].strip(),
        "场数据与标注的列表长度或分量不符",
    )


def _check_field(text, name, sizes, cells, points):
    fields = _blocks(text)
    point = name == "pointDisplacement"
    vector = point or name == "U"
    kind = (
        "pointVectorField"
        if point
        else "volVectorField"
        if vector
        else "volScalarField"
    )
    binary = _header(fields.get("FoamFile", ""), name, kind)
    internal = _entry(text, "internalField")
    _array(internal, vector, binary, points if point else cells)
    patches = _blocks(fields.get("boundaryField", ""))
    _require(patches.keys() == sizes.keys(), "边界名称与网格不一致")
    datum = False
    for patch, body in patches.items():
        size, category = sizes[patch]
        condition = _entry(body, "type")
        _require(
            condition not in ("patch", "wall")
            and _SPECIAL.get(condition, name) == name,
            "边界条件与场类型不匹配",
        )
        if condition.endswith("WallFunction") or condition in (
            "noSlip",
            "movingWallVelocity",
            "rotatingWallVelocity",
        ):
            _require(category == "wall", "壁面条件必须匹配网格壁面")
        for key in ("value", "inletValue"):
            raw = _entry(body, key, optional=True)
            if raw is not None and (raw.startswith(("uniform", "nonuniform"))):
                _array(raw, vector, binary, None if point else size)
            if (key == "value" and condition == "fixedValue") or (
                key == "inletValue" and condition == "inletOutlet"
            ):
                _require(
                    raw is not None and re.match(r"(?:non)?uniform\s+", raw),
                    "固定边界缺少明确场值",
                )
        if (
            name == "p"
            and size
            and condition
            in (
                "fixedValue",
                "uniformFixedValue",
                "totalPressure",
                "uniformTotalPressure",
            )
        ):
            datum = True
    return datum


def _unquoted(text):
    masked = re.sub(r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')""", "?", text)
    _require('"' not in masked and "'" not in masked, "字典含未闭合的引号")
    return masked


def _direct(body):
    direct = []
    depth = 0
    for char in body:
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if not depth:
                direct.append("}")
        elif not depth:
            direct.append(char)
    return "".join(direct)


def control_settings(text):
    """Inspect the whole controlDict, including entries after a functions block."""
    raw = _unquoted(text)
    _blocks(raw)
    top = _direct(raw)
    starts = re.findall(r"\bstartFrom\b", raw)
    if starts:
        _require(len(starts) == 1, "起算方式重复或嵌套")
        _require(
            _entry(top, "startFrom") in {"startTime", "firstTime", "latestTime"},
            "起算方式不明确",
        )
    return top


def _pressure_reference(body, cells):
    """Only literal entries directly inside the active algorithm set the datum."""
    text = _direct(body)
    cell = _entry(text, "pRefCell", optional=True)
    point = _entry(text, "pRefPoint", optional=True)
    _require((cell is None) != (point is None), "压力基准必须且只能指定一个单元或坐标")
    value = _entry(text, "pRefValue")
    _require(
        re.fullmatch(_FLOAT, value) and math.isfinite(float(value)),
        "压力参考值必须是有限数",
    )
    if cell is not None:
        _require(
            re.fullmatch(r"[0-9]+", cell) and cells is not None and int(cell) < cells,
            "压力参考单元越界、无效或网格缺少可核对的单元数",
        )
    else:
        coords = _VECTOR.fullmatch(point)
        _require(
            coords and all(math.isfinite(float(v)) for v in coords.groups()),
            "压力参考点需要三个有限坐标",
        )


def can_switch(solution: str) -> bool:
    """A rebuilt PIMPLE block cannot silently drop pressure-reference controls."""
    return not _REF.search(solution)


def check_native(
    txt: dict[str, str], compressible: bool, *, from_initial: bool = False
) -> None:
    """Check the native branch before removing boundary and listing applications."""
    _require(
        {_MESH + "boundary", "system/fvSchemes", "system/fvSolution"} <= txt.keys(),
        "缺少边界或离散与求解字典",
    )
    scheme = _blocks(txt["system/fvSchemes"])
    ddt = _entry(scheme.get("ddtSchemes", ""), "default")
    steady = ddt == "steadyState"
    cn = re.fullmatch(r"CrankNicolson\s+(" + _FLOAT + ")", ddt)
    _require(
        ddt == "Euler"
        if compressible
        else steady or ddt in ("Euler", "backward") or (cn and 0 <= float(cn[1]) <= 1),
        "需要明确可识别的时间离散格式",
    )
    # Quoted solver keys and strings are not executable dictionary entries.
    solution = _blocks(_unquoted(txt["system/fvSolution"]))
    method = "SIMPLE" if steady else "PIMPLE"
    _require(method in solution, "缺少与时间离散匹配的独立耦合算法块")
    if "system/controlDict" in txt:
        control = control_settings(txt["system/controlDict"])
        expected = (
            "rhoPimpleFoam"
            if compressible
            else "simpleFoam"
            if steady
            else "pimpleFoam"
        )
        _require(_entry(control, "application") == expected, "应用与时间离散不匹配")
        restart = _entry(control, "startFrom", optional=True)
        _require(
            restart in (None, "startTime", "firstTime")
            or (restart == "latestTime" and from_initial),
            "不支持隐式从旧结果续算，请确认初始场",
        )
    sizes, cells, points = _mesh(txt)
    _require("0/U" in txt and "0/p" in txt, "缺少速度或压力初始场")
    for key, text in txt.items():
        if not key.startswith("0/"):
            continue
        name = key[2:]
        has_datum = _check_field(text, name, sizes, cells, points)
        if name == "p" and not compressible and not has_datum:
            _pressure_reference(solution[method], cells)
