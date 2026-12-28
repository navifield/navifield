"""Check a declared physical quantity interface without opening source data."""

from dataclasses import dataclass
from fractions import Fraction
import math
import re


_LABELS = {
    "direct": "可直接传递",
    "conversion_required": "需明确转换",
    "insufficient_information": "资料不足",
    "incompatible": "不兼容",
}
_FIELDS = (
    "quantity_id", "definition", "dimension", "unit", "rank", "basis", "frame",
    "region", "orientation", "reference", "time", "operating_state", "source",
)
_FIELD_ZH = dict(zip(_FIELDS, (
    "物理量标识", "物理量定义", "量纲", "单位", "数据秩", "数据基准", "坐标系",
    "作用区域", "方向约定", "参考状态", "时间及统计口径", "工况", "来源",
)))
_UNKNOWN = {"", "-", "?", "unknown", "unspecified", "null", "none", "tbd", "未知", "未说明", "待补"}
_NA = {"not_applicable", "not applicable", "n/a", "na", "不适用"}
_TIME_UNSET = _UNKNOWN | _NA | {
    "unavailable", "undisclosed", "unrecorded", "not disclosed", "not given",
    "not provided", "not recorded", "not reported", "not specified", "pending",
    "未披露", "未公开", "未记录", "未提供", "未指定", "待定", "保密",
}
_SIDES = ("producer", "consumer")
_SI = ("kg", "m", "s", "A", "K", "mol", "cd")


def _powers(**values):
    return tuple(values.get(symbol, 0) for symbol in _SI)


_DIMENSIONS = {
    "dimensionless": _powers(),
    "angle": _powers(),
    "mass": _powers(kg=1),
    "length": _powers(m=1),
    "area": _powers(m=2),
    "volume": _powers(m=3),
    "time": _powers(s=1),
    "frequency": _powers(s=-1),
    "angular_velocity": _powers(s=-1),
    "velocity": _powers(m=1, s=-1),
    "acceleration": _powers(m=1, s=-2),
    "force": _powers(kg=1, m=1, s=-2),
    "pressure": _powers(kg=1, m=-1, s=-2),
    "stress": _powers(kg=1, m=-1, s=-2),
    "energy": _powers(kg=1, m=2, s=-2),
    "power": _powers(kg=1, m=2, s=-3),
    "heat_flux": _powers(kg=1, s=-3),
    "temperature": _powers(K=1),
    "temperature_difference": _powers(K=1),
    "density": _powers(kg=1, m=-3),
    "mass_flow_rate": _powers(kg=1, s=-1),
    "volumetric_flow_rate": _powers(m=3, s=-1),
    "dynamic_viscosity": _powers(kg=1, m=-1, s=-1),
    "kinematic_viscosity": _powers(m=2, s=-1),
    "electric_current": _powers(A=1),
    "voltage": _powers(kg=1, m=2, s=-3, A=-1),
    "electric_charge": _powers(A=1, s=1),
    "magnetic_flux_density": _powers(kg=1, s=-2, A=-1),
    "amount_of_substance": _powers(mol=1),
    "luminous_intensity": _powers(cd=1),
    "illuminance": _powers(cd=1, m=-2),
}


@dataclass(frozen=True)
class _Unit:
    dimension: tuple
    scale: float = 1.0
    offset: float = 0.0
    mode: str = "linear"
    phase_power: int = 0


_UNITS = {
    "1": _Unit(_DIMENSIONS["dimensionless"]),
    "%": _Unit(_DIMENSIONS["dimensionless"], 0.01),
    "ppm": _Unit(_DIMENSIONS["dimensionless"], 1e-6),
    "rad": _Unit(_DIMENSIONS["angle"], phase_power=1),
    "deg": _Unit(_DIMENSIONS["angle"], math.pi / 180, phase_power=1),
    "rev": _Unit(_DIMENSIONS["angle"], 2 * math.pi, phase_power=1),
    "cycle": _Unit(_DIMENSIONS["angle"], 2 * math.pi, phase_power=1),
    "dB": _Unit(_DIMENSIONS["dimensionless"], mode="log"),
    "g": _Unit(_DIMENSIONS["mass"], 0.001),
    "m": _Unit(_DIMENSIONS["length"]),
    "s": _Unit(_DIMENSIONS["time"]),
    "min": _Unit(_DIMENSIONS["time"], 60),
    "h": _Unit(_DIMENSIONS["time"], 3600),
    "Hz": _Unit(_DIMENSIONS["frequency"], 2 * math.pi, phase_power=1),
    "rpm": _Unit(_DIMENSIONS["angular_velocity"], 2 * math.pi / 60, phase_power=1),
    "N": _Unit(_DIMENSIONS["force"]),
    "Pa": _Unit(_DIMENSIONS["pressure"]),
    "bar": _Unit(_DIMENSIONS["pressure"], 100000),
    "atm": _Unit(_DIMENSIONS["pressure"], 101325),
    "psi": _Unit(_DIMENSIONS["pressure"], 6894.757293168),
    "J": _Unit(_DIMENSIONS["energy"]),
    "eV": _Unit(_DIMENSIONS["energy"], 1.602176634e-19),
    "W": _Unit(_DIMENSIONS["power"]),
    "K": _Unit(_DIMENSIONS["temperature"]),
    "degC": _Unit(_DIMENSIONS["temperature"], offset=273.15, mode="absolute"),
    "degF": _Unit(_DIMENSIONS["temperature"], 5 / 9, 273.15 - 32 * 5 / 9, "absolute"),
    "delta_K": _Unit(_DIMENSIONS["temperature"], mode="interval"),
    "delta_degC": _Unit(_DIMENSIONS["temperature"], mode="interval"),
    "delta_degF": _Unit(_DIMENSIONS["temperature"], 5 / 9, mode="interval"),
    "A": _Unit(_DIMENSIONS["electric_current"]),
    "V": _Unit(_DIMENSIONS["voltage"]),
    "C": _Unit(_DIMENSIONS["electric_charge"]),
    "T": _Unit(_DIMENSIONS["magnetic_flux_density"]),
    "Ohm": _Unit(_powers(kg=1, m=2, s=-3, A=-2)),
    "S": _Unit(_powers(kg=-1, m=-2, s=3, A=2)),
    "Wb": _Unit(_powers(kg=1, m=2, s=-2, A=-1)),
    "F": _Unit(_powers(kg=-1, m=-2, s=4, A=2)),
    "H": _Unit(_powers(kg=1, m=2, s=-2, A=-2)),
    "mol": _Unit(_DIMENSIONS["amount_of_substance"]),
    "cd": _Unit(_DIMENSIONS["luminous_intensity"]),
    "lm": _Unit(_DIMENSIONS["luminous_intensity"]),
    "lx": _Unit(_DIMENSIONS["illuminance"]),
    "L": _Unit(_DIMENSIONS["volume"], 0.001),
}
_PREFIXES = {"da": 1e1, "T": 1e12, "G": 1e9, "M": 1e6, "k": 1e3, "h": 1e2,
             "d": 1e-1, "c": 1e-2, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}
_PREFIXABLE = {"g", "m", "s", "Hz", "N", "Pa", "bar", "J", "eV", "W", "K", "A", "V",
               "C", "T", "Ohm", "S", "Wb", "F", "H", "mol", "cd", "lm", "lx", "L", "rad"}
_SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺", "0123456789-+")
_UNIT_ATOM = re.compile(r"([A-Za-z_%]+|1)(?:\^?([+-]?[0-9]{1,2}))?")
_RANKS = {"scalar": 0, "vector": 1, "tensor": 2}
_TEMPERATURE_KINDS = {"absolute", "difference"}
_TEMPERATURE_ORIGIN_SHIFTS = {"absolute": Fraction(1), "difference": Fraction(0)}
_INTERVAL_WORDS = r"difference|delta|interval|increment|decrement|change|rise|drop|span|deviation"
_CONVERSIONS = {
    "reference": ("offset",), "frame": ("rotation",), "orientation": ("sign",),
    "region": ("mapping",), "basis": ("mapping", "reduction"), "time": ("reduction",),
}
_STATIC_BASES = {"design_parameter", "material_property"}
_DERIVED_FIELDS = {"quantity_id", "definition", "dimension", "unit"}
_SCOPE_FIELDS = ("basis", "region", "time", "operating_state")


@dataclass(frozen=True)
class _Role:
    ids: tuple[str, ...]
    dimension: str
    unit_mode: str = "linear"
    value_check: str = ""


@dataclass(frozen=True)
class _Relation:
    producer: _Role
    consumer: _Role
    companions: dict[str, _Role]
    expression: str
    reference_pairs: tuple[tuple[str, str], ...]


_DENSITY = _Role(("mass_density", "density"), "density", value_check="positive_if_given")
_DERIVATIONS = {
    "kinematic_to_dynamic_viscosity": _Relation(
        _Role(("kinematic_viscosity",), "kinematic_viscosity"),
        _Role(("dynamic_viscosity",), "dynamic_viscosity"),
        {"density": _DENSITY},
        "consumer = density * producer",
        (("producer", "consumer"), ("producer", "density")),
    ),
    "piezometric_head_to_absolute_pressure": _Relation(
        _Role(("piezometric_head",), "length"),
        _Role(("absolute_static_pressure", "static_pressure"), "pressure"),
        {
            "elevation": _Role(("elevation",), "length"),
            "density": _DENSITY,
            "gravity": _Role(("gravitational_acceleration", "gravity_magnitude"), "acceleration",
                             value_check="positive_if_given"),
            "atmospheric_pressure": _Role(("atmospheric_pressure",), "pressure",
                                          value_check="positive_if_given"),
        },
        "consumer = atmospheric_pressure + density * gravity * (producer - elevation)",
        (("producer", "elevation"), ("consumer", "atmospheric_pressure")),
    ),
    "voltage_phasor_to_normalized_db": _Relation(
        _Role(("voltage_phasor", "output_voltage_phasor"), "voltage"),
        _Role(("normalized_voltage_amplitude_db",), "dimensionless", unit_mode="log"),
        {
            "input_voltage": _Role(("input_voltage_phasor", "voltage_phasor"), "voltage", value_check="nonzero"),
            "reference_amplitude": _Role(("reference_transfer_amplitude",), "dimensionless",
                                         value_check="nonzero"),
        },
        "consumer = 20 * log10(abs(producer / input_voltage) / abs(reference_amplitude))",
        (("producer", "input_voltage"), ("consumer", "reference_amplitude")),
    ),
}
_TIME_INTEGRALS = {
    rate: _Relation(_Role((rate,), rate_dimension), _Role((total,), total_dimension),
                    {}, "consumer = integral(producer, time)", (("producer", "consumer"),))
    for rate, rate_dimension, total, total_dimension in (
        ("mass_flow_rate", "mass_flow_rate", "net_transferred_mass", "mass"),
        ("volumetric_flow_rate", "volumetric_flow_rate", "net_transferred_volume", "volume"),
        ("electric_current", "electric_current", "net_transferred_charge", "electric_charge"),
        ("power", "power", "net_transferred_energy", "energy"),
        ("heat_transfer_rate", "power", "net_transferred_heat", "energy"),
    )
}


def _marker(value, options):
    return isinstance(value, str) and value.strip().casefold() in options


def _known(value):
    if isinstance(value, str):
        return not _marker(value, _UNKNOWN | _NA)
    if isinstance(value, (list, tuple)):
        return bool(value) and all(_known(entry) for entry in value)
    if isinstance(value, dict):
        return bool(value) and all(_known(key) and _known(entry) for key, entry in value.items())
    if isinstance(value, float):
        return math.isfinite(value)
    return isinstance(value, (int, bool))


def _text(value):
    return isinstance(value, str) and _known(value)


def _clean(value):
    if isinstance(value, str):
        return "not_applicable" if _marker(value, _NA) else value.strip()
    if isinstance(value, list):
        return [_clean(entry) for entry in value]
    if isinstance(value, dict):
        return {key: _clean(entry) for key, entry in value.items()}
    return value


def _describe(value):
    return isinstance(value, (str, list, dict)) and _known(value)


def _dimension(value):
    if isinstance(value, str):
        return _DIMENSIONS.get(value.casefold())
    if isinstance(value, dict) and set(value) <= set(_SI):
        if all(type(power) is int and abs(power) <= 24 for power in value.values()):
            return _powers(**value)
    return None


def _rank(value):
    if isinstance(value, str):
        return _RANKS.get(value.casefold())
    if type(value) is int and 0 <= value <= 2:
        return value
    return None


def _unit_atom(symbol):
    if symbol.casefold().endswith("ohm"):
        symbol = symbol[:-3] + "Ohm"
    if symbol in _UNITS:
        return _UNITS[symbol]
    for prefix, scale in _PREFIXES.items():
        if symbol.startswith(prefix) and symbol[len(prefix):] in _PREFIXABLE:
            base_unit = _UNITS[symbol[len(prefix):]]
            return _Unit(base_unit.dimension, base_unit.scale * scale, phase_power=base_unit.phase_power)
    return None


def _unit(value):
    if not _text(value) or len(value) > 128:
        return None
    value = value.replace("℃", "°C").replace("℉", "°F")
    if (interval := re.fullmatch(r"[Δδ\u2206]\s*(K|°\s*[CF])", value.strip())) is not None:
        scale = interval[1][-1]
        return _UNITS["delta_K" if scale == "K" else f"delta_deg{scale}"]
    value = value.replace("µ", "u").replace("μ", "u").replace("Ω", "Ohm").replace("Ω", "Ohm")
    value = value.replace("°C", "degC").replace("°F", "degF").replace("°", "deg").replace("−", "-")
    value = {"dimensionless": "1", "unitless": "1", "Å": "angstrom"}.get(value, value)
    value = re.sub(r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺]+", lambda match: "^" + match[0].translate(_SUPERSCRIPTS), value)
    value = re.sub(r"\s*([/*·×])\s*", r"\1", value).replace("·", "*").replace("×", "*")
    value = re.sub(r"\s+", "*", value)
    if value == "angstrom":
        return _Unit(_DIMENSIONS["length"], 1e-10)
    if value in _UNITS:
        return _UNITS[value]
    # Each slash divides its next factor. A parenthesized denominator divides all of its factors.
    group = re.fullmatch(r"([^()]+)/\(([^()/]+)\)", value)
    if group:
        value = group[1] + "/" + group[2].replace("*", "/")
    atoms = re.split(r"([*/])", value)
    dimension, scale, phase_power = _powers(), 1.0, 0
    try:
        for index in range(0, len(atoms), 2):
            match = _UNIT_ATOM.fullmatch(atoms[index])
            if match is None:
                return None
            symbol, exponent = match.groups()
            atom = _unit_atom(symbol)
            exponent = int(exponent or 1)
            if atom is None or atom.mode != "linear" or abs(exponent) > 12:
                return None
            if index and atoms[index - 1] == "/":
                exponent = -exponent
            dimension = tuple(left + right * exponent for left, right in zip(dimension, atom.dimension))
            scale *= atom.scale ** exponent
            phase_power += atom.phase_power * exponent
    except (OverflowError, ZeroDivisionError):
        return None
    if scale == 0 or not math.isfinite(scale):
        return None
    return _Unit(dimension, scale, phase_power=phase_power)


def _datum_required(quantity_id, dimension):
    if not _text(quantity_id):
        return False
    words = set(re.split(r"[^a-z]+", re.sub(r"([a-z])([A-Z])", r"\1_\2", quantity_id).casefold()))
    datum_quantities = {"pressure", "potential", "enthalpy", "elevation"}
    datum_labels = ("压力", "势", "焓", "高程")
    # An offset convention belongs to absolute temperature, not to quantities
    # such as a temperature rate whose declared dimension includes time.
    if dimension in (None, _DIMENSIONS["temperature"]):
        datum_quantities.add("temperature")
        datum_labels += ("温度",)
    relative_quantities = {"difference", "drop", "gradient", "rise", "increment", "change", "fluctuation"}
    has_datum = words & datum_quantities or any(word in quantity_id for word in datum_labels)
    is_relative = words & relative_quantities or any(word in quantity_id for word in ("差", "梯度", "增量", "变化"))
    return bool(has_datum and not is_relative)


def _na_allowed(field, endpoint):
    if field in {"frame", "orientation"}:
        return _rank(endpoint.get("rank")) == 0 and (
            field == "orientation" or _marker(endpoint.get("orientation"), _NA)
        )
    if field == "reference":
        return _text(endpoint.get("quantity_id")) and not _datum_required(
            endpoint["quantity_id"], _dimension(endpoint.get("dimension")),
        )
    return field in {"time", "operating_state"} and endpoint.get("basis") in tuple(_STATIC_BASES)


def _number(value):
    return type(value) in {float, int} and _known(value)


def _time_window(value):
    return (isinstance(value, list) and len(value) == 2
            and all(_number(bound) for bound in value) and value[0] < value[1])


def _time_label(value):
    return _text(value) and not _marker(re.sub(r"[_\s-]+", " ", value), _TIME_UNSET)


def _time_gaps(value):
    if isinstance(value, str):
        if value == "steady":
            return []
        if value.startswith("frequency_grid:"):
            return [] if _time_label(value.removeprefix("frequency_grid:")) else ["grid_id"]
    if not isinstance(value, dict):
        return ["kind", "statistic", "clock", "at_s_or_window_s"]
    kind = value.get("kind")
    if kind == "steady":
        if {"statistic", "clock", "at_s", "window_s"} & value.keys():
            return ["kind"]
        return []
    if kind == "frequency_grid":
        return [key for key in ("grid_id", "clock", "statistic")
                if (key == "grid_id" or key in value) and not _time_label(value.get(key))]
    if kind not in ("instant", "history", "summary"):
        return ["kind"]
    gaps = [key for key in ("statistic", "clock") if not _time_label(value.get(key))]
    if kind == "instant":
        if "statistic" not in gaps and value["statistic"] != "instantaneous":
            gaps.append("statistic")
        return gaps + ([] if _number(value.get("at_s")) else ["at_s"])
    return gaps + ([] if _time_window(value.get("window_s")) else ["window_s"])


def _temperature_kinds(record, unit):
    """Collect explicit evidence; an offset-bearing unit alone cannot prove an absolute quantity."""
    kinds = set()
    identifier = record.get("quantity_id") or ""
    definition = record.get("definition") or ""
    identifier = re.sub(r"([a-z])([A-Z])", r"\1 \2", identifier).replace("_", " ").casefold()
    clauses = re.split(r"[,.;，。；]", definition.casefold())
    affirmative = " ".join(clause for clause in clauses
                           if not re.search(r"\b(?:not|neither)\b|不是|并非|不代表|而非", clause))
    if (unit.mode == "interval" or _marker(record.get("dimension"), {"temperature_difference"})
            or re.search(rf"\b(?:temperature|temp|thermal)\s+(?:{_INTERVAL_WORDS})\b"
                         rf"|\b(?:{_INTERVAL_WORDS})\s+(?:of\s+|in\s+)?(?:temperature|temp)\b", identifier)
            or re.search(r"温差|温[升降]|温度(?:差|增量|变化|偏差)|温度.{0,24}(?:之差|减去)", identifier + " " + affirmative)
            or re.search(rf"\btemperature\s+(?:{_INTERVAL_WORDS})\b"
                         rf"|\b(?:{_INTERVAL_WORDS})\s+(?:in|of)\s+temperature\b"
                         r"|\btemperature\b[^.!?]{0,60}\bminus\b[^.!?]{0,60}\btemperature\b"
                         r"|\bdelta\s*t\b|[δ\u2206]\s*t\b", identifier + " " + affirmative)):
        kinds.add("difference")
    reference = record.get("reference")
    if (_marker(reference, {"thermodynamic_absolute"})
            or (isinstance(reference, str) and reference.startswith("absolute:")
                and _text(reference.removeprefix("absolute:")))
            or (isinstance(reference, dict) and reference.get("kind") == "absolute"
                and _text(reference.get("datum")))
            or re.search(r"\b(?:absolute|thermodynamic)\s+temperature\b|绝对温度|热力学温度",
                         identifier + " " + affirmative)):
        kinds.add("absolute")
    explicit = record.get("temperature_kind")
    if _marker(explicit, _TEMPERATURE_KINDS):
        kinds.add(explicit.casefold())
    return kinds


def _check_temperature(side, record, values, unit, reasons):
    kind_path = f"{side}.temperature_kind"
    unit_path = f"{side}.unit"
    kinds = _temperature_kinds(record, unit)
    if "temperature_kind" in record and not _marker(record["temperature_kind"], _TEMPERATURE_KINDS):
        reasons.append(_problem(kind_path, "temperature_kind_missing", "insufficient_information",
                                "请明确该温度量是绝对值还是差值。", [kind_path]))
    if len(kinds) > 1:
        reasons.append(_problem(kind_path, "temperature_kind_conflict", "incompatible",
                                "温度量的定义、单位或参考状态声明相互冲突。", [kind_path, unit_path]))
        values.pop("unit")
        return
    if kinds:
        values["temperature_kind"] = next(iter(kinds))
    if unit.mode == "absolute" and "difference" in kinds:
        reasons.append(_problem(unit_path, "temperature_kind_unit_conflict", "incompatible",
                                "温度差值请用区间单位，绝对温标偏移不适用。", [unit_path]))
        values.pop("unit")
    elif unit.mode == "absolute" and not kinds:
        if "temperature_kind" not in record:
            reasons.append(_problem(kind_path, "temperature_kind_missing", "insufficient_information",
                                    "请确认该温标单位对应的物理量为绝对温度。", [kind_path]))
        values.pop("unit")
    elif values.get("temperature_kind") == "absolute" and values.get("reference") == "not_applicable":
        reasons.append(_problem(f"{side}.reference", "affine_temperature_requires_datum", "insufficient_information",
                                "绝对温度量需要明确温度基准。", [f"{side}.reference"]))


def _problem(field, code, outcome, message, required_fields=(), **context):
    return {
        "field": field, "code": code, "outcome": outcome, "message": message,
        "required_fields": list(required_fields), **context,
    }


def _endpoint(side, record, reasons):
    values = {}
    if not isinstance(record, dict):
        reasons.append(_problem(side, "missing_endpoint", "insufficient_information",
                                "请提供该接口端的记录。", [side]))
        return values
    record = _clean(record)

    for field in _FIELDS:
        value = record.get(field)
        path = f"{side}.{field}"
        if _marker(value, _NA):
            if _na_allowed(field, record):
                values[field] = value
                continue
        elif field == "dimension" and _dimension(value) is not None:
            values[field] = _dimension(value)
            continue
        elif field == "unit" and _unit(value) is not None:
            values[field] = value
            continue
        elif field == "rank" and _rank(value) is not None:
            values[field] = _rank(value)
            continue
        elif field in {"quantity_id", "definition"} and _text(value):
            values[field] = value
            continue
        elif field in {"basis", "frame", "region", "orientation", "reference", "time", "operating_state", "source"}:
            if field == "time" and (gaps := _time_gaps(value)):
                reasons.append(_problem(path, "incomplete_time_definition", "insufficient_information",
                                        "请提供可对齐的时间点或采样窗口及统计定义。",
                                        [f"{path}.{key}" for key in gaps]))
                continue
            if _describe(value):
                values[field] = value
                continue
        reasons.append(_problem(path, "missing_or_unrecognized_metadata", "insufficient_information",
                                f"请提供有效的{_FIELD_ZH[field]}。", [path]))

    if "unit" in values and "dimension" in values:
        unit = _unit(values["unit"])
        if unit.dimension != values["dimension"]:
            reasons.append(_problem(f"{side}.unit", "unit_dimension_conflict", "incompatible",
                                    "单位对应的量纲与同一接口端声明的量纲冲突。",
                                    side=side, unit=values["unit"]))
        if unit.dimension == values["dimension"] == _DIMENSIONS["temperature"]:
            _check_temperature(side, {**record, "quantity_id": values.get("quantity_id"),
                                      "definition": values.get("definition")}, values, unit, reasons)
    return values


def _rotation(matrix):
    if not isinstance(matrix, list) or len(matrix) != 3 or any(
        not isinstance(row, list) or len(row) != 3 or not all(_number(x) and abs(x) <= 1 for x in row)
        for row in matrix
    ):
        return False
    for i, row in enumerate(matrix):
        for j, other in enumerate(matrix):
            if not math.isclose(sum(x * y for x, y in zip(row, other)), int(i == j), abs_tol=1e-8):
                return False
    a, b, c = matrix
    determinant = (
        a[0] * (b[1] * c[2] - b[2] * c[1])
        - a[1] * (b[0] * c[2] - b[2] * c[0])
        + a[2] * (b[0] * c[1] - b[1] * c[0])
    )
    return math.isclose(determinant, 1, abs_tol=1e-8)


def _conversion_requirements(field, entry, source, target):
    """Return method prerequisites and a conflict, if one is already established."""
    left, right = source[field], target[field]
    if left == "not_applicable" or right == "not_applicable":
        return {}, "两端对该物理条件的适用性不同。"
    if field == "orientation":
        if source.get("rank") not in (None, 0) or target.get("rank") not in (None, 0):
            return {}, "符号反转仅适用于有方向约定的标量。"
        return {"factor": lambda v: _number(v) and v == -1,
                "relationship": lambda v: v == "opposite"}, None
    if field == "frame":
        if source.get("rank") == 0 or target.get("rank") == 0:
            return {}, "坐标旋转不构成标量空间坐标或网格之间的映射。"
        return {"matrix": _rotation}, None
    if field == "reference":
        offset_unit = _unit(entry.get("unit"))
        if offset_unit and target.get("dimension") is not None:
            if offset_unit.dimension != target["dimension"] or offset_unit.mode in {"absolute", "log"}:
                return {}, "参考偏移量需要与目标量同量纲的线性差值单位。"
        if offset_unit and "unit" in target and offset_unit.phase_power != _unit(target["unit"]).phase_power:
            return {}, "参考偏移量与目标量须采用可对齐的相位单位。"
        return {"offset": _number, "unit": lambda v: _unit(v) is not None,
                "scope": lambda v: v == "constant_over_interface"}, None
    if field == "region" or (field == "basis" and entry["method"] == "mapping"):
        return {"mapping": _describe, "relationship": lambda v: v == "same_physical_region",
                "coverage": lambda v: v == "complete"}, None
    if field == "basis":
        return {"operation": lambda v: v in ("weighted_mean", "mean", "sample"),
                "data": _describe, "weights_or_selector": _describe,
                "coverage": lambda v: v == "complete"}, None

    if not isinstance(left, dict) or not isinstance(right, dict):
        return {"sampling_definition": lambda _: False}, None
    if left.get("kind") != "history" or left.get("statistic") != "instantaneous" or right.get("kind") != "summary":
        return {}, "时间归约需要瞬时历史样本和目标统计定义。"
    if left.get("clock") != right.get("clock"):
        return {}, "两端时间起点不一致，无法按当前方法归约。"
    if not _time_window(left.get("window_s")) or not _time_window(right.get("window_s")):
        return {"sampling_definition": lambda _: False}, None
    if not left["window_s"][0] <= right["window_s"][0] < right["window_s"][1] <= left["window_s"][1]:
        return {}, "生产方时间窗口未覆盖目标统计窗口。"
    if right.get("statistic") not in ("mean", "rms", "min", "max", "weighted_mean"):
        return {}, "目标时间统计量缺少受支持的明确归约定义。"
    return {"operation": lambda v: v == right.get("statistic"),
            "sampling_rule": _describe, "coverage": lambda v: v == "complete"}, None


def _explicit_conversion(field, entry, source, target):
    path = f"conversion.{field}"
    if not isinstance(entry, dict) or not _text(entry.get("method")):
        return _problem(field, "missing_conversion_method", "insufficient_information",
                        f"请声明{_FIELD_ZH[field]}的转换方法和前提。", [f"{path}.method"]), None
    if entry["method"] not in _CONVERSIONS[field]:
        return _problem(field, "unsupported_conversion_method", "incompatible",
                        f"该方法无法处理{_FIELD_ZH[field]}差异。"), None

    expected = {"from": source[field], "to": target[field]}
    if any(_describe(entry.get(key)) and entry[key] != value for key, value in expected.items()):
        return _problem(field, "conversion_endpoints_conflict", "incompatible",
                        f"{_FIELD_ZH[field]}转换声明与当前接口端不一致。"), None

    prerequisites, conflict = _conversion_requirements(field, entry, source, target)
    if conflict:
        return _problem(field, "conversion_prerequisite_conflict", "incompatible", conflict), None
    checks = {"from": _describe, "to": _describe, "evidence": _describe, **prerequisites}
    incomplete = [f"{path}.{key}" for key, check in checks.items() if not check(entry.get(key))]
    if incomplete:
        return _problem(field, "incomplete_conversion", "insufficient_information",
                        f"请补齐{_FIELD_ZH[field]}转换的定义、覆盖或证据。", incomplete), None
    operation = {"field": field, **{key: entry[key] for key in ("method", *checks)}}
    return _problem(field, "explicit_conversion", "conversion_required",
                    f"需要按已声明的{_FIELD_ZH[field]}转换交接。"), operation


def _unit_conversion(source, target):
    left, right = source["unit"], target["unit"]
    origin, destination = _unit(left), _unit(right)
    modes = {origin.mode, destination.mode}
    if origin.dimension != destination.dimension:
        return _problem("unit", "unit_dimension_mismatch", "incompatible",
                        "生产方和消费方单位对应的量纲不同。"), None
    if origin.dimension == _DIMENSIONS["temperature"]:
        left_kind, right_kind = source.get("temperature_kind"), target.get("temperature_kind")
        if left_kind and right_kind and left_kind != right_kind:
            return _problem("unit", "temperature_kind_mismatch", "incompatible",
                            "绝对温度和温度差值不能仅靠单位换算交接。"), None
        if left_kind != right_kind:
            missing = [f"{side}.temperature_kind" for side, kind in zip(_SIDES, (left_kind, right_kind))
                       if kind is None]
            return _problem("unit", "temperature_kind_missing", "insufficient_information",
                            "请核对两端温度量是绝对值还是差值。", missing), None
    if left == right or origin == destination:
        return None, None
    if origin.phase_power != destination.phase_power:
        return _problem("unit", "phase_convention_missing", "insufficient_information",
                        "请用带弧度或周期等明确相位约定的单位，避免仅用相同的 SI 量纲判定。",
                        ["producer.unit", "consumer.unit"]), None
    if "log" in modes or {"absolute", "interval"} <= modes:
        return _problem("unit", "unit_representation_mismatch", "incompatible",
                        "这些单位表示需按各自的物理定义处理，线性或仿射换算无法对齐。"), None

    factor = origin.scale / destination.scale
    offset = (origin.offset - destination.offset) / destination.scale
    if factor == 0 or not math.isfinite(factor) or not math.isfinite(offset):
        return _problem("unit", "unit_conversion_out_of_range", "insufficient_information",
                        "单位换算系数超出数值范围。", ["producer.unit", "consumer.unit"]), None
    if (origin.dimension == _DIMENSIONS["temperature"]
            and source.get("temperature_kind") == target.get("temperature_kind") == "difference"
            and factor == 1.0 and offset == 0.0):
        return None, None
    return _problem("unit", "unit_conversion", "conversion_required",
                    "需要按所列倍率和偏移换算单位。"), {
        "field": "unit", "method": "affine", "from": left, "to": right, "factor": factor, "offset": offset,
    }


def _derivation_conflict(path, message, **context):
    return _problem(path, "derivation_conflict", "incompatible", message, **context)


def _derivation_missing(path, message):
    return _problem(path, "derivation_missing_input", "insufficient_information", message, [path])


def _role_conflicts(path, role, endpoint, raw):
    """Verify the quantity signature and reject unsupported numerical domains."""
    failures = []
    expected = {"quantity_id": role.ids, "dimension": (_DIMENSIONS[role.dimension],), "rank": (0,)}
    for field, allowed in expected.items():
        if field in endpoint and endpoint[field] not in allowed:
            failures.append(_derivation_conflict(f"{path}.{field}", "接口端不满足该派生步骤的物理量定义、量纲或数据秩。",
                                                  actual=endpoint[field], expected=allowed))
    if "unit" in endpoint:
        unit = _unit(endpoint["unit"])
        if unit.mode != role.unit_mode or unit.phase_power != 0:
            failures.append(_derivation_conflict(f"{path}.unit", "单位表示不适用于该派生步骤。",
                                                  actual=endpoint["unit"]))

    if not isinstance(raw, dict):
        return failures
    known_value = _number(raw.get("value"))
    if "value" in raw and not known_value:
        failures.append(_derivation_missing(f"{path}.value", "请提供有限数值，或从接口描述中去掉该可选字段。"))
    if role.value_check == "nonzero":
        if raw.get("nonzero") is False or (known_value and raw["value"] == 0):
            failures.append(_derivation_conflict(f"{path}.nonzero", "分母的已知零值无法用于该派生步骤。"))
        elif raw.get("nonzero") is not True and not known_value:
            failures.append(_derivation_missing(f"{path}.nonzero", "请提供适用范围内分母始终非零的证据。"))
    if role.value_check == "positive_if_given" and known_value and raw["value"] <= 0:
        failures.append(_derivation_conflict(f"{path}.value", "该物理量的已给定数值须为正。"))
    return failures


def _frequency_grid(value):
    if isinstance(value, str) and value.startswith("frequency_grid:"):
        return _text(value.removeprefix("frequency_grid:"))
    return isinstance(value, dict) and value.get("kind") == "frequency_grid" and _text(value.get("grid_id"))


def _absolute_pressure_reference(value):
    return value == "absolute:vacuum" or (
        isinstance(value, dict) and value.get("kind") == "absolute" and value.get("datum") == "vacuum"
    )


def _integration_checks(entry, source, target):
    settings = {}
    reasons = []
    history, integral = source.get("time"), target.get("time")
    if history is not None and not (isinstance(history, dict)
                                    and history.get("kind") == "history"
                                    and history.get("statistic") == "instantaneous"):
        reasons.append(_derivation_conflict("producer.time", "时间积分需要带时间点的瞬时速率历史。"))
    if integral is not None and not (isinstance(integral, dict)
                                     and integral.get("kind") == "summary"
                                     and integral.get("statistic") == "time_integral"):
        reasons.append(_derivation_conflict("consumer.time", "消费量须声明时间积分及目标窗口。"))
    if isinstance(history, dict) and isinstance(integral, dict):
        if history.get("clock") != integral.get("clock"):
            reasons.append(_derivation_conflict("consumer.time.clock", "积分窗口和历史数据须采用同一时间零点。"))
        available, requested = history.get("window_s"), integral.get("window_s")
        if _time_window(available) and _time_window(requested) and not (
            available[0] <= requested[0] < requested[1] <= available[1]
        ):
            reasons.append(_derivation_conflict("consumer.time.window_s", "历史数据未覆盖目标积分窗口。"))
        settings.update(history=history, integral=integral)
    quadrature = entry.get("quadrature")
    if not _text(quadrature):
        reasons.append(_derivation_missing("derivation.quadrature", "请给出随历史样本采用的时间积分规则。"))
    elif quadrature not in ("trapezoid", "left_hold", "right_hold"):
        reasons.append(_derivation_conflict("derivation.quadrature", "当前检查器缺少该时间积分规则。"))
    for field, valid in (("sampling", _describe), ("coverage", lambda v: v == "complete")):
        if not valid(entry.get(field)):
            reasons.append(_derivation_missing(f"derivation.{field}", "请补齐历史采样定义与窗口覆盖证据。"))
    settings.update(quadrature=quadrature, sampling=entry.get("sampling"), coverage=entry.get("coverage"))
    return reasons, settings


def _derivation_checks(entry, source, target, request):
    """Use only curated relationships. User data supplies operands and scope, never executable expressions."""
    path = "derivation"
    reasons = []
    relation_id = entry.get("relation") if isinstance(entry, dict) else None
    if not _text(relation_id):
        return [_derivation_missing(f"{path}.relation", "请指定受支持的物理派生关系。")], None
    if relation_id == "time_integral":
        rate = source.get("quantity_id")
        if rate is None:
            return [], None  # The original endpoint checks identify the missing rate metadata.
        relation = _TIME_INTEGRALS.get(rate)
        if relation is None:
            return [_derivation_conflict("producer.quantity_id", "当前检查器缺少此速率与累计量的积分关系。")], None
    else:
        relation = _DERIVATIONS.get(relation_id)
    if relation is None:
        return [_derivation_conflict(f"{path}.relation", "当前检查器缺少该物理派生关系。", relation=relation_id)], None
    if not _describe(entry.get("evidence")):
        reasons.append(_derivation_missing(f"{path}.evidence", "请提供该派生关系和适用前提的证据定位。"))
    if "expression" in entry and entry["expression"] != relation.expression:
        reasons.append(_derivation_conflict(f"{path}.expression", "给定表达式与指定的物理派生关系不同。"))

    companions = entry.get("companions")
    if not isinstance(companions, dict):
        companions = {}
    endpoints = {"producer": source, "consumer": target}
    paths = {side: side for side in _SIDES}
    for side, role in zip(_SIDES, (relation.producer, relation.consumer)):
        reasons.extend(_role_conflicts(side, role, endpoints[side], request.get(side)))
    for operand, role in relation.companions.items():
        operand_path = f"{path}.companions.{operand}"
        raw = companions.get(operand)
        paths[operand] = operand_path
        endpoints[operand] = endpoint = _endpoint(operand_path, raw, reasons)
        reasons.extend(_role_conflicts(operand_path, role, endpoint, raw))
        for field in _SCOPE_FIELDS:
            if field not in source or field not in endpoint:
                continue
            expected = source[field]
            if field == "region" and operand == "input_voltage":
                if "input_region" in entry or endpoint[field] != expected:
                    if not _describe(entry.get("input_region")):
                        reasons.append(_derivation_missing(f"{path}.input_region", "请标明参与归一化的输入端所在区域。"))
                        continue
                    expected = entry["input_region"]
            if endpoint[field] != expected:
                reasons.append(_derivation_conflict(f"{operand_path}.{field}",
                                                    f"辅助量的{_FIELD_ZH[field]}与该派生步骤的适用范围不同。",
                                                    actual=endpoint[field], expected=expected))
    for operand in sorted(set(companions) - set(relation.companions)):
        reasons.append(_derivation_conflict(f"{path}.companions.{operand}", "该物理关系没有此操作数。"))

    for first, second in relation.reference_pairs:
        left = endpoints[first].get("reference")
        right = endpoints[second].get("reference")
        if left is not None and right is not None and left != right:
            reasons.append(_derivation_conflict(f"{paths[second]}.reference",
                                                "辅助量与关联的主接口端采用不同参考状态。",
                                                actual=right, expected=left))
    if relation_id == "piezometric_head_to_absolute_pressure":
        if source.get("reference") == "not_applicable":
            reasons.append(_derivation_missing("producer.reference", "请提供测压水头与高程共同采用的垂直基准。"))
        if "reference" in target and not _absolute_pressure_reference(target["reference"]):
            reasons.append(_derivation_conflict("consumer.reference", "绝对静压须以真空为基准。"))
        for field in ("frame", "orientation"):
            elevation = endpoints["elevation"]
            if field in elevation and field in source and elevation[field] != source[field]:
                reasons.append(_derivation_conflict(f"{paths['elevation']}.{field}", "高程与测压水头的垂直轴定义不同。"))
    if relation_id == "voltage_phasor_to_normalized_db":
        if "time" in source and not _frequency_grid(source["time"]):
            reasons.append(_derivation_missing("producer.time", "请提供输出相量、输入相量和归一化目标共用的频率网格标识。"))
        for side in _SIDES:
            if endpoints[side].get("reference") == "not_applicable":
                reasons.append(_derivation_missing(f"{side}.reference", "请提供相量参考或目标归一化基准。"))

    settings = {}
    if relation_id == "time_integral":
        findings, settings = _integration_checks(entry, source, target)
        reasons.extend(findings)

    if reasons or any(not all(field in endpoint for field in _FIELDS) for endpoint in endpoints.values()):
        return reasons, None
    operation = {
        "field": "quantity_id", "method": "physical_derivation", "relation": relation_id,
        "expression": relation.expression, "evidence": entry["evidence"],
        "operands": {
            name: {"quantity_id": endpoint["quantity_id"], "unit": endpoint["unit"],
                   "source": endpoint["source"], "region": endpoint["region"]}
            for name, endpoint in endpoints.items()
        },
        **settings,
    }
    return [_problem("quantity_id", "physical_derivation", "conversion_required",
                     "需要按所列物理关系及已声明的辅助量派生消费量。")], operation


_DECLARED_BINDING = ("quantity_id", "definition", "dimension", "unit", "rank", "reference")
_DECLARED_SCOPE = ("basis", "region", "time", "operating_state")
_DOMAIN_RULES = {"nonzero", "positive", "nonnegative", "unit_vector"}
_SYMBOL_ARITY = {"add": (2, 8), "sub": (2, 2), "mul": (2, 8), "div": (2, 2),
                 "pow": (1, 1), "sqrt": (1, 1), "cos": (1, 1), "log10": (1, 1),
                 "dot": (2, 2), "projection": (2, 2)}
_SYMBOL_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}")


@dataclass(frozen=True)
class _Symbol:
    dimension: tuple
    rank: int
    phase: int
    shape: tuple
    roles: frozenset[str] = frozenset()
    proofs: frozenset[str] = frozenset()
    operators: frozenset[str] = frozenset()
    physical_literal: bool = False
    log: bool = False
    supplied_value: object = None
    # Shift in coherent units when all pure absolute-temperature inputs shift by one.
    uses_temperature: bool = False
    carries_temperature_type: bool = False
    temperature_shift: Fraction | None = None
    scalar_constant: Fraction | None = None


def _as_object(value):
    return value if isinstance(value, dict) else {}


def _law_evidence(value):
    return isinstance(value, dict) and _text(value.get("source")) and _text(value.get("locator"))


def _number_facts(value):
    if not (_number(value) or isinstance(value, Fraction)):
        return set()
    return {name for name, holds in (("positive", value > 0), ("nonnegative", value >= 0),
                                     ("nonzero", value != 0)) if holds}


def _domain_facts(claims, path, reasons, value=None):
    facts = _number_facts(value)
    for name, evidence in _as_object(claims).items():
        if name not in _DOMAIN_RULES:
            reasons.append(_derivation_conflict(f"{path}.{name}", "该数值域前提超出支持范围。"))
        elif not _law_evidence(evidence):
            reasons.append(_derivation_missing(f"{path}.{name}", "请提供数值域声明的来源和定位。"))
        elif (_number(value) or isinstance(value, Fraction)) and name != "unit_vector" and name not in facts:
            reasons.append(_derivation_conflict(f"{path}.{name}", "数值域声明与已给定的数值相冲突。"))
        else:
            facts.add(name)
    if "positive" in facts:
        facts.update(("nonzero", "nonnegative"))
    return frozenset(facts)


def _require_fact(symbol, fact, path, reasons):
    if fact in symbol.proofs:
        return
    if symbol.shape[0] == "literal" or (
        (_number(symbol.supplied_value) or symbol.scalar_constant is not None) and fact != "unit_vector"
    ):
        reasons.append(_derivation_conflict(path, "已给定的数值无法满足此运算的数值域前提。",
                                            constraint=fact))
    else:
        needed = f"derivation.prerequisites.{symbol.shape[1]}.{fact}" if symbol.shape[0] == "operand" else path
        reasons.append(_derivation_missing(needed, f"请提供 {fact} 数值域前提及适用证据。"))


def _literal(value, unit, path, reasons):
    recognized = _unit(unit)
    if not _number(value) or recognized is None or recognized.mode not in {"linear", "interval"}:
        reasons.append(_derivation_missing(path, "请提供有限常量和有效的线性单位。"))
        return None
    dimensioned = recognized.dimension != _powers() or recognized.phase_power != 0
    interval = recognized.mode == "interval"
    constant = None if dimensioned else (
        (Fraction(value) if type(value) is int else Fraction(str(value))) * Fraction(str(recognized.scale))
    )
    return _Symbol(recognized.dimension, 0, recognized.phase_power, ("literal", value, unit),
                   proofs=frozenset(_number_facts(value)), physical_literal=dimensioned and value != 0,
                   uses_temperature=recognized.dimension == _DIMENSIONS["temperature"],
                   temperature_shift=_TEMPERATURE_ORIGIN_SHIFTS["difference"] if interval else None,
                   scalar_constant=constant)


def _effective_shape(op, args, exponent):
    shapes = [
        ("literal", 0, "declared") if _number(symbol.supplied_value) and symbol.supplied_value == 0
        else symbol.shape for symbol in args
    ]
    dimensionless_zero = ("literal", 0, "1")
    dimensionless_one = ("literal", 1, "1")
    if op == "mul":
        if any(value[0] == "literal" and value[1] == 0 for value in shapes):
            return dimensionless_zero
        shapes = [value for value in shapes if value != dimensionless_one]
        return (shapes[0] if len(shapes) == 1 else ("mul", *shapes)) if shapes else dimensionless_one
    if op == "add":
        shapes = [value for value in shapes if not (value[0] == "literal" and value[1] == 0)]
        return (shapes[0] if len(shapes) == 1 else ("add", *shapes)) if shapes else dimensionless_zero
    if op == "sub":
        if shapes[0] == shapes[1]:
            return dimensionless_zero
        if shapes[1][0] == "literal" and shapes[1][1] == 0:
            return shapes[0]
    if op == "div":
        if shapes[0] == shapes[1]:
            return dimensionless_one
        if shapes[1] == dimensionless_one:
            return shapes[0]
    if op == "pow":
        if exponent == 0:
            return dimensionless_one
        if exponent == 1:
            return shapes[0]
        return ("pow", exponent, shapes[0])
    return (op, *shapes)


def _scalar_constant(op, args, dimension, rank, phase):
    values = [arg.scalar_constant for arg in args]
    if dimension != _powers() or rank or phase or any(value is None for value in values):
        return None
    if op == "add":
        return sum(values, Fraction(0))
    if op == "sub":
        return values[0] - values[1]
    if op == "mul":
        return math.prod(values)
    if op == "div" and values[1] != 0:
        return values[0] / values[1]
    return None


def _temperature_shift(op, args, dimension, phase, exponent):
    shifts = [arg.temperature_shift for arg in args]
    if all(shift == 0 or (not arg.uses_temperature and arg.dimension != _DIMENSIONS["temperature"])
           for arg, shift in zip(args, shifts)):
        # Once the temperature-origin dependency cancels it stays cancelled, even across dimensions.
        return Fraction(0)
    if dimension != _DIMENSIONS["temperature"] or phase:
        return None
    if op in ("add", "sub") and all(shift is not None for shift in shifts):
        return sum(shifts, Fraction(0)) if op == "add" else shifts[0] - shifts[1]
    if op == "pow" and exponent == 1:
        return shifts[0]
    if op == "div" and shifts[0] is not None and args[1].scalar_constant not in (None, 0):
        return shifts[0] / args[1].scalar_constant
    if op == "mul":
        temperature = [arg for arg in args if arg.dimension == _DIMENSIONS["temperature"] and not arg.phase]
        if len(temperature) == 1 and temperature[0].temperature_shift is not None:
            factors = [arg.scalar_constant for arg in args if arg is not temperature[0]]
            if all(factor is not None for factor in factors):
                return temperature[0].temperature_shift * math.prod(factors)
    return None


def _operator(node, args, path, reasons):
    op = node["op"]
    left, right = args[0], args[-1]
    dimension, rank, phase = left.dimension, left.rank, left.phase
    same_type = all((arg.dimension, arg.rank, arg.phase) == (dimension, rank, phase) for arg in args)
    proved = set()
    exponent = node.get("exponent")

    if op in ("add", "sub"):
        valid = same_type
        if same_type and dimension == _DIMENSIONS["temperature"] and op == "sub" and (
            left.temperature_shift, right.temperature_shift
        ) == (0, 1):
            reasons.append(_derivation_conflict(path, "温度差值不能直接减去绝对温度。"))
            return None
    elif op in ("mul", "div", "dot", "projection"):
        if op == "div":
            valid = right.rank == 0
            _require_fact(right, "nonzero", f"{path}.args.1.guarantees.nonzero", reasons)
        elif op == "mul":
            valid = sum(arg.rank > 0 for arg in args) <= 1
        else:
            valid = left.rank == right.rank == 1
            if op == "projection":
                valid = valid and right.dimension == _powers() and right.phase == 0
                _require_fact(right, "unit_vector", f"{path}.args.1.guarantees.unit_vector", reasons)
        rank = max(arg.rank for arg in args) if op == "mul" else left.rank if op == "div" else 0
        signs = (1, -1) if op == "div" else (1,) * len(args)
        dimension = tuple(sum(power * sign for power, sign in zip(powers, signs))
                          for powers in zip(*(arg.dimension for arg in args)))
        phase = sum(arg.phase * sign for arg, sign in zip(args, signs))
        if rank == 0 and op in ("mul", "div"):
            proved = {fact for fact in ("positive", "nonzero", "nonnegative")
                      if all(fact in arg.proofs for arg in args)}
    elif op == "pow":
        if type(exponent) is not int or not -8 <= exponent <= 8:
            reasons.append(_derivation_conflict(f"{path}.exponent", "幂指数须为 −8 至 8 之间的整数。"))
            return None
        valid = rank == 0
        if exponent <= 0:
            _require_fact(left, "nonzero", f"{path}.args.0.guarantees.nonzero", reasons)
        dimension, phase = tuple(power * exponent for power in dimension), phase * exponent
        if "nonzero" in left.proofs:
            proved.add("nonzero")
        if "positive" in left.proofs or (exponent % 2 == 0 and "nonzero" in left.proofs):
            proved.update(("positive", "nonnegative"))
        elif exponent > 0 and exponent % 2 == 0:
            proved.add("nonnegative")
    elif op == "sqrt":
        valid = rank == 0 and all(power % 2 == 0 for power in (*dimension, phase))
        _require_fact(left, "nonnegative", f"{path}.args.0.guarantees.nonnegative", reasons)
        dimension, phase = tuple(power // 2 for power in dimension), phase // 2
        proved = left.proofs & {"nonnegative", "positive", "nonzero"}
    else:
        valid = rank == 0 and dimension == _powers() and phase == int(op == "cos")
        if op == "log10":
            _require_fact(left, "positive", f"{path}.args.0.guarantees.positive", reasons)
        phase = 0
    if not valid:
        reasons.append(_derivation_conflict(path, "运算所用的量纲、数据秩或角度表示不匹配。", operator=op))
        return None
    scalar_constant = _scalar_constant(op, args, dimension, rank, phase)
    proved = frozenset(proved) | _domain_facts(node.get("guarantees"), f"{path}.guarantees", reasons, scalar_constant)
    uses_temperature = any(arg.uses_temperature or arg.dimension == _DIMENSIONS["temperature"] for arg in args)
    # A dimensionless temperature ratio can enter a separate law as a coefficient.
    # A temperature produced by that law does not inherit the ratio's interval type.
    carries_temperature_type = any(
        arg.dimension == _DIMENSIONS["temperature"] or
        (arg.carries_temperature_type and arg.dimension != _powers()) for arg in args
    )
    return _Symbol(
        dimension, rank, phase, _effective_shape(op, args, exponent),
        frozenset().union(*(arg.roles for arg in args)), proved,
        frozenset({op}).union(*(arg.operators for arg in args)),
        any(arg.physical_literal for arg in args), op == "log10" or any(arg.log for arg in args),
        uses_temperature=uses_temperature,
        carries_temperature_type=carries_temperature_type,
        temperature_shift=_temperature_shift(op, args, dimension, phase, exponent) if uses_temperature else None,
        scalar_constant=scalar_constant,
    )


def _expression(node, endpoint_symbols, reasons, path="derivation.expression", depth=0, budget=None):
    if budget is None:
        budget = [64]
    budget[0] -= 1
    if depth > 12 or budget[0] < 0:
        reasons.append(_derivation_conflict(path, "符号表达式超出节点数或嵌套深度上限。"))
        return None
    if _text(node) and _SYMBOL_NAME.fullmatch(node):
        if node not in endpoint_symbols:
            if node in ("producer", "consumer"):
                reasons.append(_derivation_conflict(path, "表达式只能引用生产端和已绑定的辅助量。"))
            else:
                reasons.append(_derivation_missing(f"derivation.companions.{node}", "请提供表达式引用的辅助量。"))
        return endpoint_symbols.get(node)
    if _number(node):
        return _literal(node, "1", path, reasons)
    if not isinstance(node, dict):
        reasons.append(_derivation_missing(path, "请声明有限的符号表达式。"))
        return None
    if "value" in node:
        if set(node) - {"value", "unit", "evidence"}:
            reasons.append(_derivation_conflict(path, "该常量包含未支持字段。"))
            return None
        result = _literal(node["value"], node.get("unit", "1"), path, reasons)
        if result and (result.dimension != _powers() or result.phase) and not _law_evidence(node.get("evidence")):
            reasons.append(_derivation_missing(f"{path}.evidence", "带单位的常量需要来源和定位。"))
        return result

    op, args = node.get("op"), node.get("args")
    if not _text(op) or op not in _SYMBOL_ARITY:
        reasons.append(_derivation_conflict(f"{path}.op", "该符号运算超出支持范围。"))
        return None
    allowed = {"op", "args", "guarantees"} | ({"exponent"} if op == "pow" else set())
    if set(node) - allowed:
        reasons.append(_derivation_conflict(path, "该运算包含未支持字段。"))
        return None
    minimum, maximum = _SYMBOL_ARITY[op]
    if not isinstance(args, list) or not minimum <= len(args) <= maximum:
        reasons.append(_derivation_conflict(f"{path}.args", "符号运算的操作数数量不匹配。"))
        return None
    resolved = [_expression(arg, endpoint_symbols, reasons, f"{path}.args.{i}", depth + 1, budget)
                for i, arg in enumerate(args)]
    return _operator(node, resolved, path, reasons) if all(resolved) else None


def _binding(endpoint, binding, path, reasons):
    for field in _DECLARED_BINDING:
        subpath = f"{path}.{field}"
        if field not in binding:
            reasons.append(_derivation_missing(subpath, "请在关系中绑定该接口端的相应物理属性。"))
            continue
        value = binding[field]
        if field == "dimension":
            value = _dimension(value)
        elif field == "rank":
            value = _rank(value)
        if value is None or (field != "reference" and _marker(value, _UNKNOWN | _NA)):
            reasons.append(_derivation_missing(subpath, "请提供有效的绑定值。"))
        elif field in endpoint and endpoint[field] != value:
            reasons.append(_derivation_conflict(subpath, "绑定值与实际接口端不一致。",
                                                actual=endpoint[field], expected=value))


def _declared_alignment(name, field, left, right, entry, result, reasons, reference_dimension_changed):
    path = f"derivation.alignments.{name}.{field}"
    alignments = _as_object(_as_object(entry.get("alignments")).get(name))
    if left == right:
        if field in alignments:
            reasons.append(_derivation_conflict(path, "该字段已经一致，另设变换会使适用范围不明确。"))
        return
    step = _as_object(alignments.get(field))
    method = step.get("method")
    if field in ("basis", "region"):
        valid = method == "sample_correspondence"
    elif field == "reference":
        valid = method == "independent_reference" and (name != "consumer" or reference_dimension_changed)
        if name == "consumer" and method == "reference_transform":
            valid = result is None or (
                bool(result.operators & {"add", "sub"}) and (len(result.roles) > 1 or result.physical_literal)
            )
    else:
        valid = False
    if not valid or ("from" in step and step["from"] != left) or ("to" in step and step["to"] != right):
        reasons.append(_derivation_conflict(path, "该字段不同且缺少匹配的已支持对齐方式。",
                                            actual=right, expected=left))
        return
    for key, check in (("from", lambda _: "from" in step), ("to", lambda _: "to" in step),
                       ("evidence", _law_evidence), ("rationale", _text)):
        if not check(step.get(key)):
            reasons.append(_derivation_missing(f"{path}.{key}", "请补齐对齐端点、依据及适用说明。"))


def _declared_derivation(entry, source, target, request):
    reasons = []
    law = _as_object(entry.get("law"))
    for field in ("id", "statement", "application"):
        if not _text(law.get(field)):
            reasons.append(_derivation_missing(f"derivation.law.{field}", "请给出关系名称、物理表述及本次适用条件。"))
    if not _law_evidence(entry.get("evidence")):
        reasons.append(_derivation_missing("derivation.evidence", "请给出关系依据的来源和定位。"))
    scope = _as_object(law.get("scope"))
    for field in _DECLARED_SCOPE:
        path = f"derivation.law.scope.{field}"
        if not (_describe(scope.get(field)) or scope.get(field) == source.get(field) == "not_applicable"):
            reasons.append(_derivation_missing(path, "请声明此关系所用的区域、采样和工况适用范围。"))
        elif field in source and source[field] != scope[field]:
            reasons.append(_derivation_conflict(path, "声明的物理关系不适用于生产端的该字段。",
                                                actual=source[field], expected=scope[field]))

    bindings = _as_object(entry.get("bindings"))
    companions = _as_object(entry.get("companions"))
    requirements = _as_object(law.get("requires"))
    claims = _as_object(entry.get("prerequisites"))
    if "consumer" in requirements or "consumer" in claims:
        reasons.append(_derivation_conflict("derivation.law.requires.consumer", "待派生的消费量不能充当输入域证据。"))
    names = (set(bindings) | set(companions) | set(requirements) | set(claims)) - set(_SIDES)
    if len(names) > 20 or any(not _SYMBOL_NAME.fullmatch(name) for name in names) or set(companions) & set(_SIDES):
        reasons.append(_derivation_conflict("derivation.companions", "辅助量标识无效，或数量超出上限。"))
        return reasons, None

    endpoints = {"producer": source, "consumer": target}
    endpoints.update({name: _endpoint(f"derivation.companions.{name}", companions.get(name), reasons)
                      for name in sorted(names)})
    symbols = {}
    for name, endpoint in endpoints.items():
        _binding(endpoint, _as_object(bindings.get(name)), f"derivation.bindings.{name}", reasons)
        if name == "consumer" or not all(field in endpoint for field in ("dimension", "rank", "unit")):
            if name != "consumer":
                symbols[name] = None
            continue
        raw = _as_object(request.get(name) if name == "producer" else companions.get(name))
        proof_path = f"derivation.prerequisites.{name}"
        value = raw.get("value")
        unit = _unit(endpoint["unit"])
        if unit.mode == "log":
            reasons.append(_derivation_conflict(f"{proof_path}.unit", "对数表示须先有明确定义的线性量输入。"))
        if "value" in raw and (not _number(value) or endpoint["rank"] != 0):
            reasons.append(_derivation_missing(f"{proof_path}.value", "数值域前提可用有限标量或证据声明。"))
        domain_value = value if unit.offset == 0 else None
        domain = _domain_facts(claims.get(name), proof_path, reasons, domain_value)
        symbol = _Symbol(endpoint["dimension"], endpoint["rank"], unit.phase_power, ("operand", name),
                         frozenset({name}), domain, supplied_value=domain_value,
                         uses_temperature=endpoint["dimension"] == _DIMENSIONS["temperature"],
                         temperature_shift=_TEMPERATURE_ORIGIN_SHIFTS.get(endpoint.get("temperature_kind")))
        symbols[name] = symbol
        required = requirements.get(name, [])
        if not isinstance(required, list) or any(not isinstance(fact, str) or fact not in _DOMAIN_RULES for fact in required):
            reasons.append(_derivation_conflict(f"derivation.law.requires.{name}", "定律前提包含未支持的约束。"))
            continue
        for fact in sorted(set(required)):
            if _number(domain_value) and fact not in domain:
                reasons.append(_derivation_conflict(f"{proof_path}.{fact}", "所给数值无法满足关系的适用条件。"))
            else:
                _require_fact(symbol, fact, f"{proof_path}.{fact}", reasons)

    expression = entry.get("expression")
    result = _expression(expression, symbols, reasons)
    dimension_changed = (
        "dimension" in source and "dimension" in target and source["dimension"] != target["dimension"]
    )
    for name, endpoint in endpoints.items():
        if name == "producer":
            continue
        for field in (*_DECLARED_SCOPE, "reference"):
            if field in source and field in endpoint:
                _declared_alignment(name, field, source[field], endpoint[field], entry, result, reasons, dimension_changed)
        if name != "consumer" and endpoint.get("rank", 0) > 0 and "frame" in source and "frame" in endpoint:
            if source["frame"] != endpoint["frame"]:
                reasons.append(_derivation_conflict(f"derivation.companions.{name}.frame", "向量辅助量需使用同一坐标系。"))

    if result is None:
        return reasons, None
    if "producer" not in result.roles or result.shape[0] in ("operand", "literal") or names - result.roles:
        reasons.append(_derivation_conflict("derivation.expression", "表达式须实际使用生产量和所绑定的辅助量，不能只是常量或物理量重命名。"))
    if ("dimension" in source and "dimension" in target and not dimension_changed
            and source.get("rank") == target.get("rank") and
            result.roles == {"producer"} and not result.physical_literal):
        reasons.append(_derivation_conflict("derivation.expression", "同量纲同数据秩的关系须绑定能解释物理差异的操作量。"))
    if all(field in target for field in ("dimension", "rank", "unit")):
        unit = _unit(target["unit"])
        if (result.dimension, result.rank, result.phase) != (target["dimension"], target["rank"], unit.phase_power):
            reasons.append(_derivation_conflict("consumer.dimension", "表达式的量纲、数据秩或角度表示与消费端不一致。",
                                                derived_rank=result.rank, derived_dimension=result.dimension))
        if result.log != (unit.mode == "log"):
            reasons.append(_derivation_conflict("consumer.unit", "结果的线性或对数表示与消费端单位不一致。"))
        if (result.uses_temperature and result.dimension == target["dimension"] == _DIMENSIONS["temperature"]
                and (result.carries_temperature_type or result.temperature_shift != 0)):
            target_kind = target.get("temperature_kind")
            if result.temperature_shift not in (0, 1):
                reasons.append(_derivation_missing("derivation.expression",
                    "请提供足以确定结果为绝对温度或温差的操作量和表达式。"))
            elif target_kind is None:
                reasons.append(_derivation_missing("consumer.temperature_kind", "请明确消费端为绝对温度或温差。"))
            elif result.temperature_shift != _TEMPERATURE_ORIGIN_SHIFTS[target_kind]:
                reasons.append(_derivation_conflict("consumer.temperature_kind",
                                                    "表达式所得的温度量定义与消费端不一致。"))
    if reasons or any(not all(field in endpoint for field in _FIELDS) for endpoint in endpoints.values()):
        return reasons, None
    return [_problem("quantity_id", "declared_physical_derivation", "conversion_required",
                     "声明的关系、操作量及接口条件通过结构核对，仍须查证物理依据。")], {
        "field": "quantity_id", "method": "declared_physical_derivation", "relation": law["id"],
        "scientific_verification": "pending", "evidence": entry["evidence"], "expression": expression,
        "unit_policy": "normalize_operands_to_coherent_si", "operands": {
            name: {"quantity_id": endpoint["quantity_id"], "unit": endpoint["unit"], "source": endpoint["source"]}
            for name, endpoint in endpoints.items()
        },
    }


def check_interface(request: dict) -> dict:
    """Classify a declared producer/consumer interface. See docs/quantity-interface.md."""
    if not isinstance(request, dict):
        request = {}
    reasons, operations = [], []
    source, target = (_endpoint(side, request.get(side), reasons) for side in _SIDES)
    conversions = _clean(request.get("conversion", {}))
    if not isinstance(conversions, dict):
        reasons.append(_problem("conversion", "invalid_conversion_record", "insufficient_information",
                                "请用对象声明各字段的拟议转换。", ["conversion"]))
        conversions = {}

    for field in sorted(set(conversions) - set(_CONVERSIONS)):
        reasons.append(_problem(f"conversion.{field}", "unsupported_conversion_field", "incompatible",
                                "该字段的变更需要重新核对物理定义或工况。"))

    derived_fields = set()
    if "derivation" in request:
        raw_derivation = request["derivation"]
        relation_id = _clean(_as_object(raw_derivation).get("relation"))
        if relation_id == "declared":
            derivation = _clean({key: value for key, value in raw_derivation.items() if key != "expression"})
            derivation["expression"] = raw_derivation.get("expression")
            derived_fields = _DERIVED_FIELDS | {"rank", "reference", *_DECLARED_SCOPE}
            derivation_reasons, derivation_operation = _declared_derivation(derivation, source, target, request)
        else:
            derivation = _clean(raw_derivation)
            derived_fields = _DERIVED_FIELDS | ({"reference"} if relation_id in (
                "piezometric_head_to_absolute_pressure", "voltage_phasor_to_normalized_db",
            ) else set())
            if relation_id == "time_integral":
                derived_fields = derived_fields | {"time"}
            derivation_reasons, derivation_operation = _derivation_checks(derivation, source, target, request)
        reasons.extend(derivation_reasons)
        if derivation_operation is not None:
            operations.append(derivation_operation)

    for field in _FIELDS:
        if field in derived_fields:
            if field in conversions:
                reasons.append(_derivation_conflict(f"conversion.{field}", "该字段已由所选派生关系处理。"))
            continue
        if field == "source" or field not in source or field not in target:
            continue
        left, right = source[field], target[field]
        if field == "unit":
            reason, operation = _unit_conversion(source, target)
        elif left == right:
            if field in conversions:
                reasons.append(_problem(field, "unexpected_conversion", "incompatible",
                                        f"两端{_FIELD_ZH[field]}一致，拟议转换会改变接口量。"))
            continue
        elif field in _CONVERSIONS and field in conversions:
            reason, operation = _explicit_conversion(field, conversions[field], source, target)
        else:
            reason = _problem(field, "field_mismatch", "incompatible",
                              f"两端{_FIELD_ZH[field]}不同，当前记录没有可用的交接路径。")
            operation = None
        if reason is not None:
            reasons.append({**reason, "producer": left, "consumer": right})
        if operation is not None:
            operations.append(operation)

    outcomes = {reason["outcome"] for reason in reasons}
    status = next((value for value in ("incompatible", "insufficient_information", "conversion_required")
                   if value in outcomes), "direct")
    path_ready = status in ("direct", "conversion_required")
    if status == "direct":
        reasons.append(_problem("interface", "metadata_match", "direct", "两端已声明的物理条件一致。"))
    required_fields = list(dict.fromkeys(field for reason in reasons for field in reason["required_fields"]))
    return {
        "status": status, "label_zh": _LABELS[status], "path_ready": path_ready,
        "reasons": reasons, "required_fields": required_fields, "conversions": operations,
    }
