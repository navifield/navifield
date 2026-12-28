"""Read-only checks for Foundation constant-viscosity kOmegaSST SIMPLE inputs.

Check whether the declared dictionaries fit the supported OpenCFD mapping.
No dictionaries are generated, edited or executed.
"""

from __future__ import annotations

import math
import re

_FIELDS = {
    "U": "0 1 -1 0 0 0 0",
    "p": "0 2 -2 0 0 0 0",
    "k": "0 2 -2 0 0 0 0",
    "omega": "0 0 -1 0 0 0 0",
    "nut": "0 2 -1 0 0 0 0",
}
_TYPES = {
    "patch": (
        "pressureInletOutletVelocity",
        "fixedValue",
        "inletOutlet",
        "inletOutlet",
        "calculated",
    ),
    "wall": (
        "noSlip",
        "zeroGradient",
        "kqRWallFunction",
        "omegaWallFunction",
        "nutkWallFunction",
    ),
}
_BOUNDARY = "constant/polyMesh/boundary"
_PHYSICAL = "constant/physicalProperties"
_MOMENTUM = "constant/momentumTransport"
_SCHEMES = "system/fvSchemes"
_SOLUTION = "system/fvSolution"
_REQUIRED = {_PHYSICAL, _MOMENTUM, _SCHEMES, _SOLUTION, *("0/" + n for n in _FIELDS)}
_NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
_NAME = re.compile(r"[A-Za-z_][A-Za-z_0-9.-]*")
_SYNTAX = "仅支持完整的 ASCII 字面量字典，不能含外部引用、表达式或重复键"
_FIELD_ERROR = "需要一致的压力开口、无滑移壁面和 SST 湍流边界条件"


def _require(ok, message=_SYNTAX):
    if not ok:
        raise ValueError(message)


def _number(token):
    _require(isinstance(token, str) and re.fullmatch(_NUMBER, token), "需要有限数值")
    value = float(token)
    _require(math.isfinite(value), "需要有限数值")
    return value


def _tokens(text):
    _require(isinstance(text, str) and len(text) <= 4 * 1024**2)
    text = re.sub(r"/\*.*?\*/|//[^\r\n]*", " ", text.lstrip("\ufeff"), flags=re.DOTALL)
    _require(
        text.isascii() and not re.search(r"[#$\\\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", text)
    )
    return re.findall(r'[{};]|"[^"\r\n]*"|[^\s{};"]+|"', text)


def _dictionary(tokens, closing=None, depth=0):
    _require(depth <= 6)
    result = {}
    for key in tokens:
        if closing and key == closing:
            return result
        _require(key not in result and key not in ("{", "}", ";", '"'))
        value = next(tokens, None)
        if value == "{":
            result[key] = _dictionary(tokens, "}", depth + 1)
        else:
            parts = []
            while value != ";":
                _require(value not in (None, "{", "}", '"'))
                parts.append(value)
                value = next(tokens, None)
            result[key] = " ".join(parts)
    _require(not closing)
    return result


def _keys(d, required, optional=()):
    _require(
        isinstance(d, dict)
        and set(required) <= d.keys() <= set(required) | set(optional),
        "缺少必需条目或存在未适配的设置",
    )


def _read(path, text):
    tokens = iter(_tokens(text))
    _require(next(tokens, None) == "FoamFile" and next(tokens, None) == "{")
    header = _dictionary(tokens, "}")
    _keys(header, ("class", "object", "format"), ("location", "version"))
    directory, name = path.rsplit("/", 1)
    kind = "dictionary"
    if directory == "0":
        kind = "volVectorField" if name == "U" else "volScalarField"
    elif path == _BOUNDARY:
        kind = "polyBoundaryMesh"
    _require(
        header["format"] == "ascii"
        and header["object"] == name
        and header["class"] == kind
        and header.get("location", f'"{directory}"') == f'"{directory}"'
        and _number(header.get("version", "2.0")) == 2,
        "文件头类型、格式或对象不符合输入要求",
    )
    if path == _BOUNDARY:
        count = next(tokens, "")
        _require(count.isdigit() and next(tokens, "") == "(")
        entries = _dictionary(tokens, ")")
        _require(len(entries) == int(count) and next(tokens, None) is None)
        return entries
    return _dictionary(tokens)


def _materials(physical, momentum):
    _keys(physical, ("viscosityModel", "nu"))
    _require(physical["viscosityModel"] == "constant", "仅支持恒定运动黏度")
    match = re.fullmatch(
        r"\[\s*0 2 -1 0 0 0 0\s*\]\s*(" + _NUMBER + ")", physical["nu"]
    )
    _require(match and _number(match[1]) > 0, "运动黏度必须为正，单位 m²/s")
    _keys(momentum, ("simulationType", "RAS"))
    ras = momentum["RAS"]
    _keys(ras, ("model", "turbulence"), ("printCoeffs",))
    _require(
        momentum["simulationType"] == "RAS"
        and ras["model"] == "kOmegaSST"
        and ras["turbulence"] in ("yes", "on", "true"),
        "仅适配启用的 RAS kOmegaSST",
    )
    _require(
        ras.get("printCoeffs", "off") in ("on", "off", "true", "false", "yes", "no")
    )


def _uniform(field, data, *, initial=False):
    _require(
        isinstance(data, str) and data.startswith("uniform "),
        "暂不适配非均匀初值或边界",
    )
    literal = data[len("uniform ") :]
    if field == "U":
        _require(literal.startswith("(") and literal.endswith(")"), "速度需要三分量")
        parts = literal[1:-1].split()
        _require(len(parts) == 3, "速度需要三分量")
        for part in parts:
            _number(part)
    else:
        value = _number(literal)
        if field in ("k", "omega"):
            _require(
                value > 0 if initial else value >= 0,
                "湍动能及比耗散率初值和来流值必须为正",
            )
        if field == "nut":
            _require(value >= 0, "湍流运动黏度必须非负")


def _fields(data, mesh):
    patches = None
    for name, dim in _FIELDS.items():
        field = data["0/" + name]
        _keys(field, ("dimensions", "internalField", "boundaryField"))
        _require(
            re.fullmatch(r"\[\s*" + dim + r"\s*\]", field["dimensions"]), "场量纲不匹配"
        )
        _uniform(name, field["internalField"], initial=True)
        boundaries = field["boundaryField"]
        _require(isinstance(boundaries, dict) and boundaries, _FIELD_ERROR)
        if patches is None:
            patches = set(boundaries)
        _require(set(boundaries) == patches, "各场边界与网格补丁必须一致")
    if mesh is not None:
        _require(set(mesh) == patches, "网格补丁与初始场不一致")
        end = None
        for patch in mesh.values():
            _keys(patch, ("type", "nFaces", "startFace"), ("inGroups", "physicalType"))
            _require(patch["nFaces"].isdigit() and patch["startFace"].isdigit())
            start, count = int(patch["startFace"]), int(patch["nFaces"])
            _require((end is None or end == start) and count > 0, "网格补丁面范围异常")
            end = start + count
    kinds = []
    for patch in patches:
        _require(_NAME.fullmatch(patch), "仅支持显式边界名称，不支持正则匹配")
        conditions = [data["0/" + n]["boundaryField"][patch] for n in _FIELDS]
        _require(all(isinstance(d, dict) for d in conditions), _FIELD_ERROR)
        types = tuple(d.get("type") for d in conditions)
        kind = next((k for k, v in _TYPES.items() if types == v), None)
        _require(kind and (mesh is None or mesh[patch]["type"] == kind), _FIELD_ERROR)
        kinds.append(kind)
        for name, d in zip(_FIELDS, conditions):
            cond = d["type"]
            missing_value = cond in ("noSlip", "zeroGradient")
            required = ["type"] if missing_value else ["type", "value"]
            if cond == "inletOutlet":
                required.append("inletValue")
                _uniform(name, d["inletValue"], initial=True)
            _keys(d, required, ("value",))
            if "value" in d:
                _uniform(name, d["value"])
    _require(kinds.count("patch") >= 2 and "wall" in kinds, _FIELD_ERROR)


def _schemes(s):
    simple = {
        "ddtSchemes": {"default": "steadyState"},
        "gradSchemes": {"default": "Gauss linear"},
        "interpolationSchemes": {"default": "linear"},
        "wallDist": {"method": "meshWave"},
    }
    _keys(s, (*simple, "divSchemes", "laplacianSchemes", "snGradSchemes"))
    _require(all(s[k] == v for k, v in simple.items()), "仅适配已核对的稳态离散格式")
    viscous = "div((nuEff*dev2(T(grad(U)))))"
    convective = [f"div(phi,{field})" for field in ("U", "k", "omega")]
    div = s["divSchemes"]
    _keys(div, ("default", viscous, *convective))
    _require(div["default"] == "none" and div[viscous] == "Gauss linear")
    for key in convective:
        _require(
            div[key] in ("bounded Gauss upwind", "Gauss upwind"), "未适配的对流离散格式"
        )
    for key, prefix in (("laplacianSchemes", "Gauss linear "), ("snGradSchemes", "")):
        _keys(s[key], ("default",))
        value = s[key]["default"]
        _require(value.startswith(prefix))
        suffix = value[len(prefix) :]
        if suffix not in ("corrected", "uncorrected", "orthogonal"):
            _require(
                suffix.startswith("limited ") and 0 <= _number(suffix[8:]) <= 1,
                "无法保留非正交修正设置",
            )


def _expanded(d, expected):
    # Expand only literal alternatives over known field names. No user regex.
    _require(isinstance(d, dict))
    result = {}
    for key, value in d.items():
        match = re.fullmatch(r'"\((?:U|k|omega)(?:\|(?:U|k|omega))+\)"', key)
        for name in key[2:-2].split("|") if match else (key,):
            _require(name in expected and name not in result, "字段分组不明确或重复")
            result[name] = value
    _keys(result, expected)
    return result


def _solution(s):
    _keys(s, ("solvers", "SIMPLE", "relaxationFactors"), ("cache",))
    names = ("p", "U", "k", "omega")
    s["solvers"] = _expanded(s["solvers"], names)
    for name, solver in s["solvers"].items():
        _keys(solver, ("solver", "tolerance", "relTol", "smoother"))
        _require(
            solver["solver"] == ("GAMG" if name == "p" else "smoothSolver")
            and solver["smoother"] in ("GaussSeidel", "symGaussSeidel"),
            "未适配的线性求解器",
        )
        _require(
            _number(solver["tolerance"]) > 0 and 0 <= _number(solver["relTol"]) < 1
        )
    simple = s["SIMPLE"]
    _keys(
        simple,
        ("nNonOrthogonalCorrectors",),
        ("consistent", "residualControl", "momentumPredictor"),
    )
    _require(simple["nNonOrthogonalCorrectors"].isdigit())
    for key in ("consistent", "momentumPredictor"):
        _require(simple.get(key, "no") in ("yes", "no", "true", "false", "on", "off"))
    if "residualControl" in simple:
        residuals = _expanded(simple["residualControl"], names)
        _require(all(_number(v) > 0 for v in residuals.values()))
        simple["residualControl"] = residuals
    factors = s["relaxationFactors"]
    _keys(factors, ("fields", "equations"))
    for key, group in (("fields", ("p",)), ("equations", names[1:])):
        factors[key] = _expanded(factors[key], group)
        _require(all(0 < _number(v) <= 1 for v in factors[key].values()))
    _require(s.get("cache", {}) in ({}, {"grad(U)": ""}))


def check_foundation(files: dict[str, str]) -> None:
    """Check literal dictionaries and match patches against the provided mesh."""
    try:
        _keys(files, _REQUIRED | {_BOUNDARY})
        data = {name: _read(name, text) for name, text in files.items()}
        _fields(data, data.pop(_BOUNDARY))
        _materials(data[_PHYSICAL], data[_MOMENTUM])
        _schemes(data[_SCHEMES])
        _solution(data[_SOLUTION])
    except (AttributeError, KeyError, TypeError, OverflowError):
        raise ValueError(_SYNTAX) from None
