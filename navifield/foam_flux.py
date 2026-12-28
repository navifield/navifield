"""Validate stored initial fluxes and related ASCII topology without a solver."""

from __future__ import annotations

import math
import mmap
import re
import struct
from array import array
from pathlib import Path

from .foam_case import MESH, existing
from .foam_checks import _blocks, _entry

_SKIP = re.compile(rb"(?:\s+|//[^\r\n]*|/\*[\s\S]*?\*/)*")
_TOKEN = re.compile(rb'"[^"\\\r\n#$]*"|[{}();\[\]]|[A-Za-z0-9_+.<>\-]+')
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_FORMAT = "初始面通量格式不受支持或内容不完整，禁止丢弃后启动"
_SIZE = "初始面通量与网格面数、补丁类型或数组字节长度不符"


def _require(condition, message=_FORMAT):
    if not condition:
        raise ValueError(message)


def _number(token):
    _require(_NUMBER.fullmatch(token))
    value = float(token)
    _require(math.isfinite(value), "初始面通量含非有限值")
    return value


def _list_span(buf):
    head = buf[:4096]
    header = re.search(rb"FoamFile\s*\{([^{}]*)\}", head)
    _require(
        header and re.search(rb"\bformat\s+ascii\s*;", header[1]), "网格须为 ASCII"
    )
    start = re.search(rb"(\d+)\s*\(", head[header.end() :])
    _require(start, "网格列表缺少长度")
    first, end = header.end() + start.end(), buf.rfind(b")")
    _require(end >= first, "网格列表不完整")
    return int(start[1]), first, end


def _labels(path):
    """Stream only declared ASCII cell labels into compact integer arrays."""
    with (
        path.open("rb") as stream,
        mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as buf,
    ):
        n, start, end = _list_span(buf)
        labels = array("q")
        for match in re.compile(rb"\S+").finditer(buf, start, end):
            token = match[0]
            _require(len(labels) < n and re.fullmatch(rb"\+?[0-9]+", token), _SIZE)
            labels.append(int(token))
        _require(len(labels) == n, _SIZE)
    return labels


def point_count(path):
    with (
        path.open("rb") as stream,
        mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as buf,
    ):
        count, start, end = _list_span(buf)
        vector = re.compile(rb"\s*\(\s*(\S+?)\s+(\S+?)\s+([^\s()]+)\s*\)")
        for _ in range(count):
            m = vector.match(buf, start, end)
            _require(m, "网格点记录数错误")
            for value in m.groups():
                _number(value.decode("ascii"))
            start = m.end()
        _require(not buf[start:end].strip(), "网格点记录数错误")
    return count


def topology(paths):
    with (
        paths["boundary"].open("rb") as stream,
        mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as buf,
    ):
        count, start, end = _list_span(buf)
        text = re.sub(rb"/\*.*?\*/|//[^\n]*", b"", buf[start:end], flags=re.DOTALL)
        groups = _blocks(text.decode("ascii"))
        _require(count == len(groups), _SIZE)
    with paths["owner"].open("rb") as stream:
        info = re.search(rb"\bnCells:\s*(\d+)", stream.read(4096))
    owner, neighbour = _labels(paths["owner"]), _labels(paths["neighbour"])
    _require(len(owner) > len(neighbour), _SIZE)
    cells = 1 + max(max(owner), max(neighbour, default=0))
    _require(cells <= len(owner) and (not info or cells == int(info[1])), _SIZE)
    specs = {}
    cursor = len(neighbour)
    for name, block in groups.items():
        n, first = int(_entry(block, "nFaces")), int(_entry(block, "startFace"))
        _require(first == cursor and n >= 0, _SIZE)
        cursor += n
        specs[name] = (_entry(block, "type"), slice(first, cursor))
    _require(cursor == len(owner), _SIZE)
    return owner, neighbour, cells, specs


class _Flux:
    """Consume binary data by the declared length, never search inside payloads."""

    def __init__(self, data):
        self.data = data
        self.pos = 0
        self.binary = False

    def skip(self):
        self.pos = _SKIP.match(self.data, self.pos).end()

    def read(self, expected=None):
        self.skip()
        token = _TOKEN.match(self.data, self.pos)
        _require(token)
        self.pos = token.end()
        value = token[0].decode("ascii")
        _require(expected is None or value == expected)
        return value

    def header(self):
        self.read("FoamFile")
        self.read("{")
        fields = {}
        while (key := self.read()) != "}":
            _require(
                key in {"version", "format", "class", "object", "location", "arch"}
                and key not in fields
            )
            fields[key] = self.read()
            self.read(";")
        _require(
            fields.get("class") == "surfaceScalarField"
            and fields.get("object") == "phi"
        )
        _require(
            fields.get("format") in ("ascii", "binary")
            and _number(fields.get("version", "2.0")) == 2
        )
        self.binary = fields["format"] == "binary"
        if self.binary:
            _require(
                fields.get("arch") == '"LSB;label=32;scalar=64"',
                "仅支持已核验的小端双精度二进制面通量",
            )
        time = _number(fields.get("location", '"0"').strip('"'))
        _require(time >= 0)
        return {"binary": self.binary, "historical": time > 0}

    def values(self, count, wall=False):
        mode = self.read()
        if mode == "uniform":
            nonzero = _number(self.read()) != 0
        else:
            _require(mode == "nonuniform")
            self.read("List<scalar>")
            length = self.read()
            _require(length.isdigit() and int(length) == count, _SIZE)
            self.read("(")
            if self.binary:
                end = self.pos + count * 8
                _require(self.data[end : end + 1] == b")", _SIZE)
                nonzero = False
                for (v,) in struct.iter_unpack(
                    "<d", memoryview(self.data)[self.pos : end]
                ):
                    _require(math.isfinite(v), "初始面通量含非有限值")
                    nonzero |= v != 0
                self.pos = end
            else:
                nonzero = False
                for _ in range(count):
                    nonzero |= _number(self.read()) != 0
            self.read(")")
        self.read(";")
        _require(not wall or not nonzero, "壁面初始通量非零，需单独核对运动或渗透条件")

    def boundary(self, specs):
        self.read("{")
        seen = set()
        while (name := self.read()) != "}":
            _require(name in specs and name not in seen, _SIZE)
            seen.add(name)
            kind, span = specs[name]
            _require(kind in ("wall", "patch"), "初始通量含未核对的网格边界类型")
            self.read("{")
            entries = set()
            while (key := self.read()) != "}":
                _require(key not in entries and key in ("type", "value"))
                entries.add(key)
                if key == "type":
                    self.read("calculated")
                    self.read(";")
                else:
                    self.values(span.stop - span.start, wall=kind == "wall")
            _require(entries == {"type", "value"})
        _require(seen == specs.keys(), _SIZE)


def _validate(data, root, compressible):
    paths = {
        key: existing(root, MESH + key)
        for key in ("owner", "neighbour", "faces", "boundary")
    }
    owner, neighbour, _, specs = topology(paths)
    with (
        paths["faces"].open("rb") as file,
        mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as buf,
    ):
        count, start, end = _list_span(buf)
        _require(count == len(owner), _SIZE)
        # Face lists use a single (...) per polygon. Check the body as well as its label.
        left = right = 0
        for pos in range(start, end, 1024**2):
            chunk = buf[pos : min(pos + 1024**2, end)]
            left += chunk.count(b"(")
            right += chunk.count(b")")
        _require(left == right == count, _SIZE)
    _require(all(a != b for a, b in zip(owner, neighbour)), _SIZE)
    flux = _Flux(data)
    meta = flux.header()
    keys = set()
    while True:
        flux.skip()
        if flux.pos == len(data):
            break
        key = flux.read()
        _require(key not in keys)
        keys.add(key)
        if key == "dimensions":
            flux.read("[")
            dims = tuple(flux.read() for _ in range(7))
            expected = ("1", "0") if compressible else ("0", "3")
            _require(
                dims == (*expected, "-1", "0", "0", "0", "0"),
                "初始面通量量纲与质量或体积通量要求不符",
            )
            flux.read("]")
            flux.read(";")
        elif key == "oriented":
            _require(
                flux.read() in {"true", "yes", "on", "oriented"},
                "初始面通量必须保留方向",
            )
            flux.read(";")
        elif key == "internalField":
            flux.values(len(neighbour))
        elif key == "boundaryField":
            flux.boundary(specs)
        else:
            raise ValueError(_FORMAT)
    _require({"dimensions", "internalField", "boundaryField"} <= keys)
    return meta


def check_initial_phi(data: bytes, root: Path, compressible: bool) -> dict[str, bool]:
    """Validate a stored initial phi without rewriting it or assuming convergence.

    The caller must retain the bytes unchanged, including the original location.
    An existing nonzero location is recorded as a historical initial condition.
    """
    _require(isinstance(data, bytes) and data and isinstance(compressible, bool))
    try:
        return _validate(data, root, compressible)
    except (
        OSError,
        ValueError,
        TypeError,
        IndexError,
        KeyError,
        OverflowError,
        BufferError,
    ) as error:
        raise ValueError("无法核验初始面通量，必须保留原件并检查字段与网格") from error
