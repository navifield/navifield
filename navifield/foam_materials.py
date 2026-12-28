"""Read-only material, thermal boundary and time-scheme checks."""

from __future__ import annotations

import math
import re

from .foam_checks import _blocks, _entry

NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?"
NU = rf"\bnu\s+(?:nu\s+)?\[\s*0\s+2\s+-1\s+0\s+0\s+0\s+0\s*\]\s*({NUMBER})\s*;"


def _plain(text):
    return re.sub(r'"(?:\\.|[^"\\])*"', lambda m: "?" * len(m[0]), text)


def _block(text, key, offset=0):
    """Get a single direct child, never a similarly named sub-block or quoted string."""
    depth = 0
    found = []
    last = start = 0
    selected = False
    for b in re.finditer("[{}]", text):
        if b[0] == "{":
            if depth == 0:
                selected = bool(
                    re.search(
                        r"(?:^|[;\s])" + re.escape(key) + r"\s*$",
                        text[last : b.start()],
                    )
                )
                start = b.end()
            depth += 1
        else:
            depth -= 1
            if depth < 0:
                return None
            if depth == 0:
                if selected:
                    found.append((text[start : b.start()], offset + start))
                last = b.end()
    return found[0] if not depth and len(found) == 1 else None


def viscosity(text):
    # Retain token offsets while blanking sub-dictionaries and strings.
    plain = _plain(text)
    direct = list(plain)
    depth = 0
    for i, ch in enumerate(plain):
        if ch == "{":
            depth += 1
        if depth:
            direct[i] = " "
        if ch == "}":
            depth -= 1
            if depth == 0:
                direct[i] = ";"
    flat = "".join(direct)
    if depth or len(re.findall(r"(?:^|;)\s*nu\s+", flat)) != 1:
        return None
    return re.search(r"(?:^|;)\s*" + NU, flat)


def time_scheme(text, *, switch=False):
    block = _block(_plain(text), "ddtSchemes")
    if not block:
        raise ValueError("时间离散字典不明确")
    body, _ = block
    matches = list(re.finditer(r"(?:^|;)\s*default\s+([^;]+);", body))
    if len(matches) != 1:
        raise ValueError("时间离散默认项不唯一")
    m = matches[0]
    if switch and not re.fullmatch(r"\s*default\s+steadyState\s*;\s*", body):
        raise ValueError("存在独立时间格式，不能直接切换")
    return m[1].strip()


_WORD = re.compile(r"[A-Za-z_][A-Za-z_0-9.-]*")
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_TOKEN = re.compile(r'"[^"\r\n]*"|[{};]|[^"\s{};]+|"')
# molWeight is kg/kmol. The specific gas constant has units J/(kg K).
_R_KMOL = 1000.0 * 6.02214076e23 * 1.380649e-23
_SIMPLE_BC = {
    "fixedValue",
    "uniformFixedValue",
    "zeroGradient",
    "inletOutlet",
    "empty",
    "symmetry",
    "symmetryPlane",
    "cyclicAMI",
    "wedge",
}


def _literal_tree(text):
    """Keep match spans and scope. Decline directives, quoted keys and expressions."""
    if (
        not isinstance(text, str)
        or len(text) > 1024**2
        or re.search(r"[#$\\\x00]", text)
    ):
        raise ValueError
    tree = {}
    stack = [tree]
    tokens = _TOKEN.finditer(text)
    for item in tokens:
        key = item[0]
        if key == "}" and len(stack) > 1:
            stack.pop()
            continue
        if not _WORD.fullmatch(key) or key in stack[-1]:
            raise ValueError
        value = next(tokens)
        if value[0] == "{":
            if len(stack) >= 12:
                raise ValueError
            child = {}
            stack[-1][key] = child
            stack.append(child)
        else:
            if value[0] in {'"', ";", "}"} or next(tokens)[0] != ";":
                raise ValueError
            stack[-1][key] = value
    if len(stack) != 1:
        raise ValueError
    return tree


def _number(token):
    if not _NUMBER.fullmatch(token[0]):
        raise ValueError
    value = float(token[0])
    if not math.isfinite(value):
        raise ValueError
    return value


def _uncoupled(fields):
    """A scalar capacity edit is unsafe when a patch also fixes gamma or total conditions."""
    try:
        groups = []
        for name in ("T", "p"):
            value = fields.get("0/" + name, fields.get(name))
            if not isinstance(value, str) or ("0/" + name in fields and name in fields):
                return False
            start = value.find("boundaryField")
            if start < 0:
                return False
            # Leave potentially large nonuniform internal fields out of the patch scan.
            boundary = value[start:]
            if re.search(
                r"\b(?:gamma|T0|p0|\w*[Tt]otal(?:Pressure|Temperature))\b", boundary
            ):
                return False
            patches = _blocks(_blocks(boundary)["boundaryField"])
            if not patches or any(
                _entry(patch, "type") not in _SIMPLE_BC for patch in patches.values()
            ):
                return False
            groups.append(patches.keys())
        return groups[0] == groups[1]
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def _range_ok(value, reference=0.0):
    low = reference + 0.8 * (value - reference)
    high = reference + 1.2 * (value - reference)
    return 0 < low < value < high and math.isfinite(high)


def _gas_properties(text, fields):
    """Check whether the literal mixture has a usable range for planning."""
    try:
        tree = _literal_tree(text)
        model = tree["thermoType"]
        kind = model["thermo"][0]
        if (
            model["type"][0] not in {"heRhoThermo", "hePsiThermo"}
            or model["mixture"][0] != "pureMixture"
            or model["transport"][0] != "const"
            or model["specie"][0] != "specie"
            or model["equationOfState"][0] != "perfectGas"
            or kind not in {"hConst", "eConst"}
            or model["energy"][0] not in {"sensibleEnthalpy", "sensibleInternalEnergy"}
        ):
            return False
        mix = tree["mixture"]
        tr = mix["transport"]
        thermal = mix["thermodynamics"]
        key = "Cp" if kind == "hConst" else "Cv"
        if (
            "kappa" in tr
            or "nu" in tr
            or "equationOfState" in mix
            or ("Cv" if key == "Cp" else "Cp") in thermal
        ):
            return False
        weight = _number(mix["specie"]["molWeight"])
        if weight <= 0:
            return False
        if "Hf" in thermal:
            _number(thermal["Hf"])
        gas_r = _R_KMOL / weight
        heat = _number(thermal[key])
        cv = heat - gas_r if key == "Cp" else heat
        if not (0 < cv and math.isfinite(cv + gas_r)):
            return False
        uncoupled = not re.search(r"\bgamma\b", text) and _uncoupled(fields)
        return (
            _range_ok(_number(tr["mu"]))
            and _range_ok(_number(tr["Pr"]))
            and (not uncoupled or _range_ok(heat, gas_r if key == "Cp" else 0.0))
        )
    except (KeyError, TypeError, ValueError, StopIteration, AttributeError):
        return False


def check_materials(texts, patches, fields, gas):
    """Preserve planner limits on pressure and temperature without creating edits."""
    found = False
    for field in ("T", "p") if gas else ("p",):
        path = "0/" + field
        if path not in texts:
            continue
        group = _block(_plain(texts[path]), "boundaryField")
        if not group:
            continue
        for patch, kind in patches:
            if kind != "patch":
                continue
            target = _block(group[0], patch, group[1])
            if not target:
                continue
            body, _ = target
            if "{" in body:
                continue
            bc = fields[field][patch]
            if re.findall(r"(?:^|;)\s*type\s+(\w+)\s*;", body) != [bc]:
                continue
            if field == "T" and bc in {
                "totalTemperature",
                "inletOutletTotalTemperature",
            }:
                key = "T0"
            elif field == "p" and bc == "fixedValue":
                key = "value"
            elif field == "p" and bc == "totalPressure":
                key = "p0"
            else:
                continue
            prefix = r"uniform\s+" if key != "T0" else r"(?:uniform\s+)?"
            pattern = rf"(?:^|(?<=;))\s*{key}\s+{prefix}({NUMBER})\s*;"
            m = re.search(pattern, body)
            if not m or len(re.findall(rf"(?:^|;)\s*{key}\s+", body)) != 1:
                continue
            value = float(m[1])
            if not math.isfinite(value) or (gas and value <= 0):
                raise ValueError("热力压力与温度必须为有限正数")
            found = True
    if gas:
        if not found and not _gas_properties(
            texts["constant/thermophysicalProperties"], texts
        ):
            raise ValueError("未找到可确认的物性或边界条件")
    else:
        value = float(viscosity(texts["constant/transportProperties"])[1])
        if not math.isfinite(value) or value <= 0:
            raise ValueError("运动黏度必须为有限正数")
