"""Diagnostic only: inspect a moving-gas velocity expression and the supplied inputs.

This module never evaluates boundary expressions, executes imported scripts,
changes a dictionary or authorizes an application. Run once per source copy.
"""

from __future__ import annotations

import gzip
import math
import re
from collections.abc import Mapping
from itertools import pairwise
from pathlib import Path

from .foam_case import (
    BOUNDARIES,
    CONTROL,
    CORE,
    DIMS,
    MESH,
    MOTION,
    NUMBER,
    SCHEMES,
    SOLUTION,
    THERMO,
    TURB,
    clean,
    existing,
    guard,
    scalar,
    syntax,
)
from .foam_checks import check_native, control_settings
from .foam_expression import _dictionary, _one, inspect_velocity
from .foam_flux import point_count, topology

_FIELDS = ("U", "p", "T", "k", "omega", "alphat", "nut", "pointDisplacement")
_MAX = 16 * 1024**2

_ALLOWED = {
    "fixedValue": {"type", "value"},
    "movingWallVelocity": {"type", "value"},
    "pressureInletOutletVelocity": {"type", "value"},
    "cyclicAMI": {"type"},
    "uniformFixedValue": {"type", "value", "uniformValue"},
}
_TEXT = re.compile(r'"([^"\\\r\n]*)"|//[^\r\n]*|/\*[\s\S]*?\*/|["\\\x60#\x00$]|/\*|\*/')
_ERROR = "速度表达式、初始场或位移驱动未通过隔离短窗预检，保留只读"


def _check(ok):
    if not ok:
        raise ValueError(_ERROR)


def _number(token):
    _check(isinstance(token, str) and re.fullmatch(NUMBER, token))
    value = float(token)
    _check(math.isfinite(value))
    return value


def _read(root, rel):
    path = existing(root, rel)
    _check(path.stat().st_size <= _MAX)
    with gzip.open(path) if path.suffix == ".gz" else path.open("rb") as f:
        data = f.read(_MAX + 1)
    _check(len(data) <= _MAX)
    return data


def _table(tokens, start, end):
    _check(tokens[:2] == ["table", "("] and tokens[-1:] == [")"])
    rows = tokens[2:-1]
    _check(len(rows) >= 16 and len(rows) % 8 == 0)
    times = []
    for offset in range(0, len(rows), 8):
        row = rows[offset : offset + 8]
        _check(row[0] == row[2] == "(" and row[6:] == [")", ")"])
        times.append(_number(row[1]))
        for v in row[3:6]:
            _number(v)
    _check(
        times[0] <= start < end <= times[-1] and all(a < b for a, b in pairwise(times))
    )
    return len(times)


def _internal(tokens, name, cells):
    if name in ("U", "pointDisplacement"):
        _check(
            len(tokens) == 6 and tokens[:2] == ["uniform", "("] and tokens[-1] == ")"
        )
        for t in tokens[2:-1]:
            _number(t)
        return False
    dense = tokens[0] == "nonuniform"
    if dense:
        _check(
            tokens[1:4] == ["List<scalar>", str(cells), "("]
            and tokens[-1] == ")"
            and len(tokens) == cells + 5
        )
        values = tokens[4:-1]
    else:
        _check(len(tokens) == 2 and tokens[0] == "uniform")
        values = tokens[1:]
    for token in values:
        v = _number(token)
        _check(v > 0 if name in ("p", "T", "omega") else v >= 0)
    return dense


_VECTOR = re.compile(rf"\(\s*{NUMBER}\s+{NUMBER}\s+{NUMBER}\s*\)")
_DENSE = re.compile(
    r"\binternalField\s+nonuniform\s+List<vector>\s*(\d+)\s*\(([^;]*)\)\s*;"
)


def _driver(data, name, specs, points):
    text = clean(data.decode("utf-8-sig"))
    guard(text)
    dense = _DENSE.search(text)
    if dense:
        body = dense[2]
        _check(int(dense[1]) == points)
        remainder, count = _VECTOR.subn("", body)
        _check(not remainder.strip() and count == points)
        for m in _VECTOR.finditer(body):
            for item in m[0][1:-1].split():
                _number(item)
        # The full vector payload was checked above. Do not tokenize it again.
        text = text[: dense.start()] + "internalField checked;" + text[dense.end() :]
    doc = _dictionary(text)
    _check(set(doc) == {"FoamFile", "dimensions", "internalField", "boundaryField"})
    header = doc["FoamFile"]
    _check(
        _one(header, "object") == name
        and _one(header, "format") == "ascii"
        and _one(header, "class") == "pointVectorField"
    )
    _check(doc["dimensions"] == ["[", *map(str, DIMS["pointDisplacement"]), "]"])
    if dense:
        _check(doc["internalField"] == ["checked"])
    else:
        _internal(doc["internalField"], "pointDisplacement", None)
    patches = doc["boundaryField"]
    _check(patches.keys() == specs.keys())
    for patch, body in patches.items():
        _check(
            body
            == {
                "type": [
                    "cyclicAMI" if specs[patch][0] == "cyclicAMI" else "calculated"
                ]
            }
        )

    return bool(dense)


def _frames(root, names, specs, start, end):
    _check(names)
    files = {}
    for folder in root.iterdir():
        if not re.fullmatch(NUMBER, folder.name):
            continue
        directory = existing(root, folder.name)
        if not directory.is_dir():
            continue
        for name in names:
            for suffix in ("", ".gz"):
                if not (directory / (name + suffix)).is_file():
                    continue
                t = _number(folder.name)
                _check((name, t) not in files and t >= 0 and len(files) < 5000)
                files[name, t] = (
                    (directory / (name + suffix)).relative_to(root).as_posix()
                )
    points = point_count(existing(root, MESH + "points"))
    dense = 0
    for (name, _), rel in files.items():
        dense += _driver(_read(root, rel), name, specs, points)
    covered = True
    for name in names:
        times = [t for key, t in files if key == name]
        if not (len(times) >= 2 and min(times) <= start < end <= max(times)):
            covered = False
    return len(files), covered, dense


def review_velocity_inputs(root: Path) -> dict:
    """Return only bounded categories and counts for the selected input root."""
    status = {
        "runnable": False,
        "initial_fields_ok": False,
        "tables_ok": False,
        "driver_fields_ok": False,
        "driver_coverage": False,
        "expression_ok": False,
    }
    phase = "setup"
    try:
        root = Path(root)
        _check(root.is_absolute() and not str(root).startswith(("//", "\\\\")))
        ctrl = clean(_read(root, CONTROL).decode("utf-8-sig"))
        top = control_settings(ctrl)
        _check(scalar(top, "application") == "rhoPimpleFoam")
        start = _number(scalar(top, "startTime"))
        end = _number(scalar(top, "endTime"))
        _check(start == 0 and end > start)
        status.update(
            adaptive=scalar(top, "adjustTimeStep") in {"true", "yes", "on"},
            has_functions=bool(re.search(r"\bfunctions\b", ctrl)),
            has_libraries=bool(re.search(r"\b(?:libs|functionObjectLibs)\b", ctrl)),
        )
        paths = {k: existing(root, MESH + k) for k in CORE}
        _, _, cells, specs = topology(paths)
        txt = {CONTROL: ctrl}
        for key, path in paths.items():
            if key == "boundary":
                txt[MESH + key] = syntax(MESH + key, _read(root, MESH + key))
            else:
                with path.open("rb") as f:
                    txt[MESH + key] = f.read(8192).decode("ascii")
        for key in (MOTION, TURB, THERMO, SCHEMES, SOLUTION):
            txt[key] = syntax(key, _read(root, key))
        for key in ("cellZones", "faceZones"):
            with existing(root, MESH + key).open("rb") as f:
                txt[MESH + key] = f.read(8192).decode("ascii")
        phase = "initial_fields"
        fields = {}
        dense = 0
        for name in _FIELDS:
            path = "0/" + name
            raw = _read(root, path)
            if name == "U":
                # exprFixedValue is only accepted here for descriptive analysis.
                text = clean(raw.decode("utf-8-sig"))
                guard(text)
            else:
                text = syntax(path, raw)
            txt[path] = text
            f = _dictionary(text)
            _check(_one(f["FoamFile"], "format") == "ascii")
            dense += int(_internal(f["internalField"], name, cells))
            patches = f["boundaryField"]
            _check(patches.keys() == specs.keys())
            for key, entry in patches.items():
                bc = _one(entry, "type")
                _check(bc in BOUNDARIES or (name == "U" and bc == "exprFixedValue"))
                _check((bc == "cyclicAMI") == (specs[key][0] == "cyclicAMI"))
            fields[name] = patches
        check_native(txt, True, from_initial=True)
        status.update(initial_fields_ok=True, dense_fields=dense)
        phase = "expression"
        expressions = []
        for patch, b in fields["U"].items():
            if _one(b, "type") == "exprFixedValue":
                _check(specs[patch][0] == "patch")
                expressions.append(inspect_velocity(txt["0/U"], patch, txt))
        status["expressions"] = expressions
        _check(
            expressions
            and all(
                entry["syntax_ok"] and entry["field_units_ok"] for entry in expressions
            )
        )
        status["expression_ok"] = True
        phase = "tables"
        tables = [
            _table(b["uniformValue"], start, end)
            for b in fields["U"].values()
            if _one(b, "type") == "uniformFixedValue"
        ]
        status.update(tables_ok=True, tables=len(tables))
        phase = "drivers"
        names = set()
        for body in fields["pointDisplacement"].values():
            bc = _one(body, "type")
            if bc != "uniformInterpolatedDisplacement":
                _check(bc in ("calculated", "cyclicAMI"))
                continue
            _check(_one(body, "interpolationScheme") == "linear")
            field = _one(body, "field")
            _check(
                re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", field)
                and field not in (*_FIELDS, "phi", "rho")
            )
            names.add(field)
        count, covered, dense_drivers = _frames(root, names, specs, start, end)
        status.update(
            driver_fields_ok=count > 0,
            driver_count=count,
            dense_drivers=dense_drivers,
            driver_coverage=covered,
        )
        status["reason"] = (
            "runtime_validation_required" if covered else "missing_driver_coverage"
        )
    except (
        OSError,
        ArithmeticError,
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        IndexError,
        RecursionError,
        EOFError,
    ):
        status["reason"] = phase
    return status


def _velocity(data):
    _check(type(data) is bytes and 0 < len(data) <= 8 * 1024**2)
    text = data.decode("ascii")
    for match in _TEXT.finditer(text):
        if match[1] is not None:
            _check(not re.search(r"//|/\*|\*/|[#\x00$\\\x60']", match[1]))
        else:
            _check(
                match[0].startswith("//")
                or (
                    match[0].startswith("/*")
                    and match[0].endswith("*/")
                    and "/*" not in match[0][2:]
                )
            )
    text = clean(text)
    guard(text)
    doc = _dictionary(text)
    _check(doc.keys() == {"FoamFile", "dimensions", "internalField", "boundaryField"})
    header = doc["FoamFile"]
    _check(set(header) <= {"class", "format", "object", "location", "arch", "version"})
    _check(
        _one(header, "object") == "U"
        and _one(header, "class") == "volVectorField"
        and _one(header, "format") == "ascii"
    )
    if "location" in header:
        _check(_one(header, "location") in ('"0"', "0"))
    if "version" in header:
        _check(_one(header, "version") == "2.0")
    if "arch" in header:
        _check(_one(header, "arch") == '"LSB;label=32;scalar=64"')
    _check(doc["dimensions"] == ["[", "0", "1", "-1", "0", "0", "0", "0", "]"])
    count = 0
    for body in doc["boundaryField"].values():
        kind = _one(body, "type")
        if kind == "exprFixedValue":
            count += 1
        else:
            _check(kind in _ALLOWED and set(body) == _ALLOWED[kind])
    _check(count)
    return text, count


def _regular_drivers(root, end):
    point = _dictionary(clean(_read(root, "0/pointDisplacement").decode("ascii")))
    names = set()
    for body in point["boundaryField"].values():
        kind = _one(body, "type")
        if kind == "uniformInterpolatedDisplacement":
            _check(
                set(body) == {"type", "field", "interpolationScheme", "value"}
                and _one(body, "interpolationScheme") == "linear"
            )
            field = _one(body, "field")
            _check(re.fullmatch(r"[A-Za-z_][A-Za-z_0-9.-]*", field))
            names.add(field)
        else:
            _check(kind in ("calculated", "cyclicAMI") and set(body) == {"type"})
    _check(names)
    times = {name: [] for name in names}
    for item in root.iterdir():
        if not re.fullmatch(NUMBER, item.name):
            continue
        folder = existing(root, item.name)
        if folder.is_dir():
            for name in names:
                for ext in ("", ".gz"):
                    path = folder / (name + ext)
                    if path.is_file():
                        existing(root, path.relative_to(root).as_posix())
                        times[name].append(float(item.name))
    for seq in times.values():
        seq.sort()
        _check(
            len(seq) >= 3
            and seq[0] == 0
            and seq[-1] >= end
            and all(math.isfinite(t) for t in seq)
        )
        interval = seq[1]
        _check(
            interval > 0
            and all(
                math.isclose(t - seq[i - 1], interval, rel_tol=1e-6)
                for i, t in enumerate(seq[1:], 1)
            )
        )
    return sum(map(len, times.values()))


def _verify(profile, count, frames):
    _check(
        all(
            profile.get(k) is True
            for k in (
                "initial_fields_ok",
                "tables_ok",
                "driver_fields_ok",
                "driver_coverage",
                "expression_ok",
            )
        )
    )
    _check(
        profile.get("driver_count") == frames
        and profile.get("reason") == "runtime_validation_required"
    )
    reports = profile["expressions"]
    _check(len(reports) == count)
    for r in reports:
        _check(
            r.get("syntax_ok") is True
            and r.get("field_units_ok") is True
            and r.get("moving") is True
            and r.get("reason") == "runtime_validation_required"
        )
        _check(
            set(r["dependencies"]) == {"p", "T"}
            and "normal" in r["geometry"]
            and r["units"] in ("implicit", "consistent")
        )


def validated_velocity(root: Path, raw: bytes | Mapping[str, bytes]) -> str:
    """Inspect patch syntax, dimensions and driver coverage without evaluating expressions."""
    try:
        root = Path(root)
        _check(root.is_absolute() and not str(root).startswith(("//", "\\\\")))
        data = raw["0/U"] if isinstance(raw, Mapping) else raw
        text, count = _velocity(data)
        _check(data == _read(root, "0/U"))
        ctrl = clean(_read(root, CONTROL).decode("utf-8-sig"))
        _check(not re.search(r"#|\$|\b(?:coded\w*|codeStream|systemCall)\b", ctrl))
        top = control_settings(ctrl)
        _check(
            scalar(top, "application") == "rhoPimpleFoam"
            and scalar(top, "startFrom") == "startTime"
            and float(scalar(top, "startTime")) == 0
            and scalar(top, "stopAt") == "endTime"
        )
        end = float(scalar(top, "endTime"))
        dt = float(scalar(top, "deltaT"))
        _check(math.isfinite(end) and math.isfinite(dt) and 0 < dt <= end)
        frames = _regular_drivers(root, end)
        profile = review_velocity_inputs(root)
        _verify(profile, count, frames)
        if isinstance(raw, Mapping):
            for key in (
                "0/U",
                "0/p",
                "0/T",
                "0/pointDisplacement",
                "0/k",
                "0/omega",
                "0/nut",
                "0/alphat",
                "constant/dynamicMeshDict",
                "constant/thermophysicalProperties",
                "constant/turbulenceProperties",
                "constant/polyMesh/boundary",
                "system/fvSchemes",
                "system/fvSolution",
            ):
                _check(raw[key] == _read(root, key))
        else:
            _check(data == _read(root, "0/U"))
        return text
    except (
        ValueError,
        TypeError,
        OSError,
        AttributeError,
        IndexError,
        KeyError,
        OverflowError,
        EOFError,
        RecursionError,
    ):
        raise ValueError(_ERROR) from None
