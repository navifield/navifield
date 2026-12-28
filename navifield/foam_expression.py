"""Non-executing diagnostic for a small, explicit subset of patch expressions.

Never compiles or evaluates formulas. No file I/O or symbol lookup outside the
supplied strings. Even a successful review never authorises a solver launch.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from fractions import Fraction

_NAME = re.compile(r"[A-Za-z_][A-Za-z_0-9.-]*")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
_NUM = r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
_FILE_TOKEN = re.compile(r'"[^"\\]*"|[{}();\[\]]|[^\s"{}();\[\]]+')
_EXPR_TOKEN = re.compile(rf"\s+|{_NUM}|[A-Za-z_][A-Za-z_0-9]*|[-+*/(),=;]")
_CALLS = {
    "normal": 0,
    "area": 0,
    "sqrt": 1,
    "weightAverage": 1,
    "sum": 1,
    "pow": 2,
    "min": 2,
    "max": 2,
}
_UNSAFE = re.compile(
    r"(?:.*(?:coded|libs).*|code\w*|file|fileName|tableFile|externalFile|systemCall|execute|redirectType|expression)",
    re.IGNORECASE,
)
_UNITS = {"U": (0, 1, -1, 0), "p": (1, -1, -2, 0), "T": (0, 0, 0, 1)}
_LIMIT = 512


class _Rejected(ValueError):
    pass


def _check(ok, reason="syntax"):
    if not ok:
        raise _Rejected(reason)


def _dictionary(text):
    _check(isinstance(text, str) and 0 < len(text) <= 8 * 1024**2, "field")
    _check(not re.search(r"[#\x00$\\\x60']|//|/\*|\*/", text), "directive")
    tokens = (m[0] for m in _FILE_TOKEN.finditer(text))

    def parse(depth):
        _check(depth <= 10, "limit")
        entries = {}
        for name in tokens:
            if name == "}" and depth:
                return entries
            _check(_NAME.fullmatch(name) and name not in entries, "scope")
            _check(not _UNSAFE.fullmatch(name), "directive")
            first = next(tokens, None)
            if first == "{":
                entries[name] = parse(depth + 1)
                continue
            parts = []
            nesting = []
            while first != ";" or nesting:
                _check(first is not None and first not in ("{", "}"))
                if first in ("(", "["):
                    _check(len(nesting) < 12, "limit")
                    nesting.append(")" if first == "(" else "]")
                if first in (")", "]"):
                    _check(nesting and nesting.pop() == first)
                parts.append(first)
                _check(len(parts) <= 300000, "limit")
                first = next(tokens, None)
            _check(parts)
            entries[name] = parts
        _check(not depth)
        return entries

    doc = parse(0)
    # finditer may skip an unmatched quote. Reject it even in unrelated data.
    _check(text.count('"') % 2 == 0)
    return doc


def _quoted(token):
    _check(
        isinstance(token, str)
        and token.startswith('"')
        and token.endswith('"')
        and len(token) > 2
    )
    return token[1:-1]


def _one(d, k):
    seq = d.get(k)
    _check(isinstance(seq, list) and len(seq) == 1, "scope")
    return seq[0]


def _field(text, name, patch):
    doc = _dictionary(text)
    header = doc.get("FoamFile", {})
    _check(
        _one(header, "object") == name
        and _one(header, "class")
        == ("volVectorField" if name == "U" else "volScalarField"),
        "field",
    )
    _check(_one(header, "format") == "ascii", "field")
    dims = ["[", *[str(v) for v in _UNITS[name]], "0", "0", "0", "]"]
    _check(doc.get("dimensions") == dims, "field_units")
    groups = doc.get("boundaryField")
    _check(isinstance(groups, dict) and isinstance(groups.get(patch), dict), "patch")
    return groups[patch]


@dataclass(frozen=True)
class _Node:
    op: str
    args: tuple = ()
    literal: str = ""


def _tokens(text, remaining):
    _check(len(text) <= 4096, "limit")
    pos = 0
    while pos < len(text):
        m = _EXPR_TOKEN.match(text, pos)
        _check(m)
        pos = m.end()
        if m[0].isspace():
            continue
        remaining[0] -= 1
        _check(remaining[0] >= 0, "limit")
        yield m[0]


class _Parser:
    def __init__(self, text, remaining, declared):
        self.stream = iter(_tokens(text, remaining))
        self.declared = declared
        self.token = next(self.stream, None)

    def take(self, need=None):
        token = self.token
        _check(token is not None and (need is None or token == need))
        self.token = next(self.stream, None)
        return token

    def tree(self, minimum=0, depth=0):
        _check(depth <= 32, "limit")
        token = self.take()
        if token == "(":
            left = self.tree(0, depth + 1)
            self.take(")")
        elif token in ("+", "-"):
            left = _Node("sign", (self.tree(3, depth + 1),), token)
        elif re.fullmatch(_NUM, token):
            _check(len(token) <= 32 and math.isfinite(float(token)), "number")
            left = _Node("number", literal=token)
        elif self.token == "(":
            _check(token in _CALLS, "function")
            self.take("(")
            args = []
            for index in range(_CALLS[token]):
                if index:
                    self.take(",")
                args.append(self.tree(0, depth + 1))
            self.take(")")
            left = _Node(token, tuple(args))
        else:
            _check(token in {"p", "T"} or token in self.declared, "symbol")
            left = _Node("symbol", literal=token)
        while (
            priority := {"+": 1, "-": 1, "*": 2, "/": 2}.get(self.token, 0)
        ) > minimum:
            op = self.take()
            left = _Node(op, (left, self.tree(priority, depth + 1)))
        return left


def _expressions(body):
    _check(
        {"type", "valueExpr", "value", "evaluateOnConstruction"}
        <= body.keys()
        <= {"type", "valueExpr", "value", "evaluateOnConstruction", "variables"},
        "scope",
    )
    _check(
        _one(body, "type") == "exprFixedValue"
        and _one(body, "evaluateOnConstruction") in ("off", "no", "false"),
        "initialization",
    )
    initial = body["value"]
    _check(
        isinstance(initial, list)
        and len(initial) == 6
        and initial[:2] == ["uniform", "("]
        and initial[-1] == ")"
        and all(
            re.fullmatch(r"[+-]?" + _NUM, n) and math.isfinite(float(n))
            for n in initial[2:-1]
        ),
        "initialization",
    )
    defs = body.get("variables", ["(", ")"])
    _check(
        isinstance(defs, list)
        and 2 <= len(defs) <= 34
        and defs[0] == "("
        and defs[-1] == ")",
        "scope",
    )
    declared = {}
    remaining = [_LIMIT]
    for part in defs[1:-1]:
        parse = _Parser(_quoted(part), remaining, declared)
        name = parse.take()
        _check(
            _IDENT.fullmatch(name)
            and name not in declared
            and name not in _CALLS
            and name not in _UNITS
            and not _UNSAFE.fullmatch(name),
            "symbol",
        )
        parse.take("=")
        value = parse.tree()
        parse.take(";")
        _check(parse.token is None)
        declared[name] = value
    parse = _Parser(_quoted(_one(body, "valueExpr")), remaining, declared)
    result = parse.tree()
    _check(parse.token is None)
    return declared, result


# Dimension vectors are linear expressions over unknown units of bare literals.
# Coordinates 0..3 represent M,L,t,temperature. No field values are evaluated.
def _combine(a, b, scale=1):
    out = dict(a)
    for k, v in b.items():
        out[k] = out.get(k, 0) + v * scale
        if not out[k]:
            del out[k]
    return out


def _known(dims):
    return {k: Fraction(v) for k, v in enumerate(dims) if v}


class _Dimensions:
    def __init__(self):
        self.rows = {}
        self.symbols = {}
        self.methods = set()
        self.dependencies = set()
        self.count = 0

    def equal(self, a, b):
        diff = _combine(a, b, -1)
        while diff:
            pivot = max(diff)
            _check(pivot >= 4, "inconsistent_units")
            if pivot not in self.rows:
                self.rows[pivot] = {
                    k: Fraction(v, diff[pivot]) for k, v in diff.items()
                }
                return
            diff = _combine(diff, self.rows[pivot], -diff[pivot])

    def classify(self, node, depth=0):
        _check(depth <= 48, "limit")
        op = node.op
        if op == "number":
            self.count += 1
            _check(self.count <= 80, "limit")
            return False, {3 + self.count: Fraction(1)}
        if op == "symbol":
            if node.literal in self.symbols:
                return self.symbols[node.literal]
            self.dependencies.add(node.literal)
            return False, _known(_UNITS[node.literal])
        if op in _CALLS:
            self.methods.add(op)
        if op == "normal":
            return True, {}
        if op == "area":
            return False, {1: Fraction(2)}
        va, a = self.classify(node.args[0], depth + 1)
        if op == "sign":
            return va, a
        if op in ("sum", "weightAverage"):
            _check(not va, "shape")
            return False, a
        if op == "sqrt":
            _check(not va, "shape")
            return False, _combine({}, a, Fraction(1, 2))
        if op == "pow":
            exponent = node.args[1]
            _check(not va and exponent.op == "number", "power")
            # A non-integer power in this subset requires a dimensionless base.
            if re.fullmatch(r"[0-9]{1,2}", exponent.literal):
                return False, _combine({}, a, int(exponent.literal))
            self.equal(a, {})
            return False, {}
        if op == "/" and node.args[1].op == "number":
            _check(float(node.args[1].literal) != 0, "domain")
        vb, b = self.classify(node.args[1], depth + 1)
        if op in ("+", "-", "min", "max"):
            _check(va == vb and not (va and op in ("min", "max")), "shape")
            self.equal(a, b)
            return va, a
        _check(op in ("*", "/") and not (va and vb) and not (op == "/" and vb), "shape")
        return va or vb, _combine(a, b, 1 if op == "*" else -1)


def _lookup(fields, key):
    aliases = (key, "0/" + key) if key in _UNITS else (key, "constant/" + key)
    matches = [fields[a] for a in aliases if a in fields]
    _check(len(matches) == 1, "field")
    return matches[0]


def inspect_velocity(text: str, patch: str, fields: dict[str, str]) -> dict:
    """Diagnose one named patch in already comment-stripped ASCII field text.

    No expressions, constants, patch names or source excerpts are returned.
    Controls remain disabled even when the dimension constraints are consistent.
    """
    out = {
        "runnable": False,
        "syntax_ok": False,
        "field_units_ok": False,
        "units": "unknown",
        "dependencies": [],
        "geometry": [],
        "reductions": [],
        "moving": False,
    }
    try:
        _check(
            isinstance(fields, dict)
            and isinstance(patch, str)
            and _NAME.fullmatch(patch),
            "patch",
        )
        if "U" in fields or "0/U" in fields:
            _check(text == _lookup(fields, "U"), "field")
        body = _field(text, "U", patch)
        declarations, tree = _expressions(body)
        out["syntax_ok"] = True
        dims = _Dimensions()
        for name, value in declarations.items():
            dims.symbols[name] = dims.classify(value)
        vector, units = dims.classify(tree)
        _check(vector, "shape")
        dims.equal(units, _known(_UNITS["U"]))
        out.update(
            dependencies=sorted(dims.dependencies),
            geometry=sorted(dims.methods & {"normal", "area"}),
            reductions=sorted(dims.methods & {"sum", "weightAverage"}),
            moving="constant/dynamicMeshDict" in fields or "dynamicMeshDict" in fields,
            units="implicit" if dims.count else "consistent",
        )
        for name in dims.dependencies:
            bc = _field(_lookup(fields, name), name, patch)
            _check(_one(bc, "type") == "zeroGradient", "coupling")
        if dims.dependencies:
            thermo = _dictionary(_lookup(fields, "thermophysicalProperties"))
            model = thermo.get("thermoType", {})
            _check(_one(model, "equationOfState") == "perfectGas", "material")
        out.update(field_units_ok=True, reason="runtime_validation_required")
        out["blockers"] = [
            "native_support",
            "initialization",
            "numeric_domain",
            "physical_equivalence",
        ]
        if dims.count:
            out["blockers"].append("implicit_literal_units")
        if out["moving"]:
            out["blockers"].extend(["geometry_refresh", "driver_time_coverage"])
    except _Rejected as exc:
        out["reason"] = exc.args[0]
    except (
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        ArithmeticError,
        RecursionError,
    ):
        out["reason"] = "syntax"
    return out
