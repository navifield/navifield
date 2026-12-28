"""Read a limited ASCII connectivity inventory. Never grant a quality verdict."""

from __future__ import annotations

import math
import re
from pathlib import Path

from . import foam_case as case
from . import foam_checks as checks

_SIZE = 32 * 1024**2
_LIST = re.compile(r"^\s*FoamFile\s*\{([^{}]+)\}\s*(\d+)\s*\(([^()]*)\)\s*;?\s*$")


def _read(root, relative, header=False):
    path = case.existing(root, relative)
    with path.open("rb") as f:
        data = f.read(16384 if header else _SIZE + 1)
    if len(data) > _SIZE:
        raise ValueError("ASCII 清单超过 32 MiB，请单独核验")
    text = case.clean(data.decode("utf-8-sig"))
    if case.scalar(text, "format") != "ascii" or "#" in text or "$" in text:
        raise ValueError("仅处理不含指令或变量的 ASCII 网格")
    return text


def _labels(name, text, seen, owner=None):
    m = _LIST.fullmatch(text)
    if not m or checks._header(m[1], name, "labelList"):
        raise ValueError("无法确认网格标签数组")
    count = int(m[2])
    if count > 4_000_000 or (owner is not None and count > len(owner)):
        raise ValueError("面标签数超出本次核查范围")
    from array import array

    values = array("I")
    for idx, match in enumerate(re.finditer(r"\S+", m[3])):
        token = match[0]
        if idx >= count or not token.isascii() or not token.isdigit():
            raise ValueError("网格标签无效")
        n = int(token)
        if n >= len(seen) or (owner is not None and n == owner[idx]):
            raise ValueError("无效相邻单元")
        seen[n] = 1
        values.append(n)
    if len(values) != count:
        raise ValueError("面标签记录数不一致")
    return values


def _topology(root):
    folder = case.MESH
    raw = {
        folder + n: _read(root, folder + n, n in ("points", "faces")) for n in case.CORE
    }
    for name in ("points", "faces"):
        head = raw[folder + name]
        allowed = {"points": {"vectorField", "pointField"}, "faces": {"faceList"}}
        if (
            case.scalar(head, "object") != name
            or case.scalar(head, "class") not in allowed[name]
        ):
            raise ValueError("网格对象与路径不符")
    patches, stated, points = checks._mesh(raw)
    if points < 4:
        raise ValueError("点数声明不足")
    faces = checks._list_header(raw[folder + "owner"])
    if not 1 <= faces <= 4_000_000:
        raise ValueError("网格面数超出快速核查范围")
    seen = bytearray(faces + 1)
    owners = _labels("owner", raw[folder + "owner"], seen)
    neighbours = _labels("neighbour", raw[folder + "neighbour"], seen, owners)
    ncells = seen.count(1)
    if not all(seen[:ncells]) or stated not in (None, ncells):
        raise ValueError("单元编号不连续或与声明不符")
    return {
        "source": "polyMesh",
        "cells": ncells,
        "faces": faces,
        "internal_faces": len(neighbours),
        "points": points,
        "point_face_headers_only": True,
        "boundary_faces": {k: v[0] for k, v in patches.items()},
    }


def _blocks(root):
    text = _read(root, "system/blockMeshDict")
    checks._header(checks._blocks(text)["FoamFile"], "blockMeshDict", "dictionary")
    # Limit to explicit hex blocks and literal positive integer counts.
    # A nested dictionary can carry another blocks entry.
    flat = text
    for _ in range(64):
        if "{" not in flat:
            break
        flat = re.sub(r"\{[^{}]*\}", " ; ", flat)
    if "{" in flat or "}" in flat:
        raise ValueError("无法确认顶层网格字典")
    found = re.findall(r"(?:^|;)\s*blocks\s*\(([^;]*)\)\s*(?=;)", flat)
    if len(found) != 1 or not found[0].strip():
        raise ValueError("无法识别显式 blocks")
    body = found[0].strip()
    sections = re.split(r"(?<!\w)hex\b", body)
    if sections[0].strip() or len(sections) < 2:
        raise ValueError("仅核查显式 hex 块")
    dims = []
    for section in sections[1:]:
        m = re.fullmatch(
            r"\s*\(\s*(?:[0-9]+\s+){7}[0-9]+\s*\)\s*(?:[A-Za-z_]\w*\s*)?"
            r"\(\s*([1-9][0-9]*)\s+([1-9][0-9]*)\s+([1-9][0-9]*)\s*\)\s*"
            r"(?:simpleGrading|edgeGrading)\s*(\([0-9eE+.\s()\-]+\))\s*",
            section,
        )
        if not m or m[4].count("(") != m[4].count(")"):
            raise ValueError("hex 块含有未识别的设置")
        dims.append([int(x) for x in m.groups()[:3]])
    return {
        "source": "blockMeshDict",
        "estimated_cells": sum(map(math.prod, dims)),
        "blocks": len(dims),
        "dimensions": dims[:12],
    }


def inventory(root: Path):
    """Keep independent sources separate, especially when the dictionary is stale."""
    rows = []
    for name, where, reader in (
        ("polyMesh", case.MESH.rstrip("/"), _topology),
        ("blockMeshDict", "system/blockMeshDict", _blocks),
    ):
        try:
            case.existing(root, where)
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as exc:
            rows.append({"source": name, "error": str(exc)})
            continue
        try:
            rows.append(reader(root))
        except (OSError, ValueError, KeyError, IndexError, OverflowError) as exc:
            rows.append({"source": name, "error": str(exc)})
    return {"case": root.name, "records": rows, "quality_verified": False}
