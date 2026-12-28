"""Read a literal segmented Cartesian block and vary only its transition grading."""

from __future__ import annotations

import math
import re

from .foam_case import NUMBER, clean, require
from .mesh_astra import _file
from .mesh_history import local

# Cyclic rotations retain the declared outward orientation of a patch face.
_FACES = (
    (0, 3, 2, 1),
    (4, 5, 6, 7),
    (0, 1, 5, 4),
    (1, 2, 6, 5),
    (2, 3, 7, 6),
    (3, 0, 4, 7),
)
_BITS = (
    (0, 0, 0),
    (1, 0, 0),
    (1, 1, 0),
    (0, 1, 0),
    (0, 0, 1),
    (1, 0, 1),
    (1, 1, 1),
    (0, 1, 1),
)
_TOKEN = re.compile(r'(?:"system"|[A-Za-z_][A-Za-z0-9_]*|' + NUMBER + r"|[{}();])")


def read_block(path):
    """Whitelist a small grammar. No variables, code, includes or unknown entries."""
    raw = clean(_file(local(path), 256 * 1024).decode("utf-8-sig"))
    tokens = []
    i = 0
    for m in _TOKEN.finditer(raw):
        require(not raw[i : m.start()].strip(), "不支持字典指令、路径或表达式")
        tokens.append(m.group())
        i = m.end()
    require(not raw[i:].strip() and len(tokens) < 4096, "字典包含额外内容")
    cursor = 0

    def take(expected=None):
        nonlocal cursor
        require(cursor < len(tokens), "字典截断")
        t = tokens[cursor]
        cursor += 1
        require(
            expected is None or t == expected,
            "仅支持单个显式正交 hex 与分段 simpleGrading",
        )
        return t

    def peek(value):
        return cursor < len(tokens) and tokens[cursor] == value

    def number():
        v = float(take())
        require(math.isfinite(v) and abs(v) < 1e8, "坐标或分段值无效")
        return v

    def integer():
        t = take()
        require(t.isdigit() and len(t) <= 7, "需要整数")
        return int(t)

    def group(n, read):
        take("(")
        g = [read() for _ in range(n)]
        take(")")
        return g

    take("FoamFile")
    take("{")
    header = {}
    while not peek("}"):
        key = take()
        require(key not in header, "重复字典头")
        header[key] = take()
        take(";")
    take("}")
    require(
        header.pop("location", '"system"') in ('"system"', "system")
        and header
        == {
            "version": "2.0",
            "format": "ascii",
            "class": "dictionary",
            "object": "blockMeshDict",
        },
        "blockMeshDict 需要 ASCII 标准字典头",
    )
    require(take() in ("scale", "convertToMeters"), "需要显式长度比例")
    scale = number()
    require(1e-9 <= scale <= 1e3, "长度比例无效")
    take(";")
    take("vertices")
    vertices = group(8, lambda: group(3, number))
    take(";")
    low, high = vertices[0], vertices[6]
    lengths = [b - a for a, b in zip(low, high)]
    require(
        all(v > 0 for v in lengths)
        and all(
            p == [[low, high][b][j] for j, b in enumerate(bits)]
            for p, bits in zip(vertices, _BITS)
        ),
        "需要按标准次序的轴对齐长方体",
    )
    take("blocks")
    take("(")
    take("hex")
    require(group(8, integer) == list(range(8)), "仅支持标准顶点次序")
    counts = group(3, integer)
    require(
        all(1 < n <= 10000 for n in counts) and math.prod(counts) <= 1000000,
        "网格规模越界",
    )
    take("simpleGrading")
    take("(")
    sections = []
    indices = []
    for dim, n in enumerate((3, 3, 2)):
        take("(")
        axis = []
        for _ in range(n):
            take("(")
            length = number()
            count = integer()
            indices.append(cursor)
            ratio = number()
            take(")")
            require(
                length > 0 and count >= 2 and ratio == 1,
                "需要原始均匀分段和显式正长度、每段至少两个单元",
            )
            axis.append([length, count])
        take(")")
        require(
            sum(s[1] for s in axis) == counts[dim]
            and math.isclose(sum(s[0] for s in axis), lengths[dim], rel_tol=1e-10),
            "分段长度和单元数必须与整个方向一致",
        )
        sections.append(axis)
    take(")")
    take(")")
    take(";")
    take("edges")
    group(0, integer)
    take(";")
    take("boundary")
    take("(")
    patches = {}
    seen = set()
    while not peek(")"):
        name = take()
        require(
            re.fullmatch("[A-Za-z_][A-Za-z0-9_]*", name) and name not in patches,
            "补丁名称无效",
        )
        take("{")
        take("type")
        kind = take()
        require(
            kind in ("patch", "wall", "symmetryPlane", "symmetry"), "不支持此补丁类型"
        )
        take(";")
        take("faces")
        take("(")
        size = 0
        while not peek(")"):
            face = tuple(group(4, integer))
            matches = [
                f for f in _FACES if any(face == f[i:] + f[:i] for i in range(4))
            ]
            require(
                len(matches) == 1 and matches[0] not in seen, "补丁面次序或唯一性异常"
            )
            seen.add(matches[0])
            size += math.prod(
                counts[j] for j in range(3) if len({_BITS[p][j] for p in face}) > 1
            )
        require(size, "补丁为空")
        patches[name] = [size, kind]
        take(")")
        take(";")
        take("}")
    take(")")
    take(";")
    require(len(seen) == 6 and cursor == len(tokens), "缺失边界面或存在额外内容")
    return {
        "counts": counts,
        "sections": sections,
        "origin": low,
        "scale": scale,
        "patches": patches,
        "tokens": tokens,
        "indices": indices,
    }


def render(block, grading):
    require(
        len(grading) == 8
        and all(type(x) in (int, float) and 0.25 <= x <= 4 for x in grading),
        "需要八个 0.25..4 的分段末端/首端宽度比",
    )
    require(all(grading[i] == 1 for i in (1, 4, 7)), "中间细段与第三轴末段保持不变")
    tokens = block["tokens"].copy()
    for i, value in zip(block["indices"], grading):
        tokens[i] = format(value, ".15g")
    return (" ".join(tokens) + "\n").encode("ascii")


def widths(section, ratio):
    length, n = section
    weights = [ratio ** (i / (n - 1)) for i in range(n)]
    factor = length / math.fsum(weights)
    return [w * factor for w in weights]


def lines(block, grading):
    result = []
    ratios = iter(grading)
    for start, axis in zip(block["origin"], block["sections"]):
        coords = [start]
        for section in axis:
            for dx in widths(section, next(ratios)):
                coords.append(coords[-1] + dx)
        result.append([x * block["scale"] for x in coords])
    return result


def suggest(block, actual, current):
    """Solve endpoint widths directly, leaving margin under the 1.857 jump limit."""
    result = current.copy()
    for d, (coords, axis) in enumerate(zip(actual, block["sections"])):
        # Preserve x and y central fine zones and the far z slab.
        for segment, edge, slot in (
            ((0, -1, 3 * d), (2, 0, 3 * d + 2)) if d < 2 else ((0, -1, 6),)
        ):
            k = sum(n for _, n in axis[: segment + (edge == -1)])
            left, right = coords[k] - coords[k - 1], coords[k + 1] - coords[k]
            own, other = (left, right) if edge == -1 else (right, left)
            jump = max(own / other, other / own)
            if jump <= 1.8:
                continue
            target = 1.78
            want = other * (target if own > other else 1 / target) / block["scale"]
            lo, hi = 0.25, 4.0
            for _ in range(38):
                mid = (lo + hi) / 2
                endpoint = widths(axis[segment], mid)[edge]
                if (endpoint < want) == (edge == -1):
                    lo = mid
                else:
                    hi = mid
            result[slot] = round((lo + hi) / 2, 10)
    return result
