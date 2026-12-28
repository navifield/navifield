"""Validate a machine-local Astra location record without loading Astra.

A record is not a mesh authorization. Callers must accept it only from their
explicitly configured local installation, never from a case or a working dir.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from . import mesh_astra
from .mesh_history import local

SCHEMA = "navifield.astra-mesh/1"
PATHS = ("astra_root", "astra_python", "tool_json", "astra_site")
PINS = ("manifest_sha256", "astra_python_sha256", "tool_sha256")
PROGRAMS = ("checkMesh", "gmshToFoam", "transformPoints")
PROJECT = "backend/diagnostic_viewer/astra_project.py"
LIMIT = 64 * 1024


def direct(path):
    """Accept only explicit absolute local paths, never relative to the case."""
    if not isinstance(path, (str, Path)) or not Path(path).is_absolute():
        raise ValueError("需要明确指定本机绝对路径")
    return local(Path(path))


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("配置包含重复键")
    return result


def _data(path, maximum):
    raw = mesh_astra._file(direct(path), maximum)
    try:
        item = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    except RecursionError:
        raise ValueError("配置嵌套过深") from None
    if not isinstance(item, dict) or not item:
        raise ValueError("需要非空 JSON 对象")
    return item


def _approved_programs(path):
    # Read only the literal BINS table from the checked source snapshot.
    # Neither import the module nor evaluate expressions from it.
    raw = mesh_astra._file(direct(path), 2 * 1024**2)
    try:
        nodes = ast.parse(raw.decode("utf-8-sig")).body
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("无法读取 Astra BINS 表") from exc
    tables = [
        n.value
        for n in nodes
        if isinstance(n, ast.Assign)
        and len(n.targets) == 1
        and isinstance(n.targets[0], ast.Name)
        and n.targets[0].id == "BINS"
    ]
    if len(tables) != 1 or not isinstance(tables[0], ast.Dict):
        raise ValueError("需要唯一的静态 Astra BINS 表")
    table = tables[0]
    if not all(
        isinstance(t, ast.Constant) and isinstance(t.value, str)
        for t in (*table.keys, *table.values)
    ):
        raise ValueError("Astra BINS 只允许字符串常量")
    return _unique([(k.value, v.value) for k, v in zip(table.keys, table.values)])


def make_binding(*, astra_root, astra_python, tool_json, revision, astra_site=None):
    """Pin an already trusted installation; this does not grant trust or run it."""
    root, python, tool = map(direct, (astra_root, astra_python, tool_json))
    site = direct(astra_site) if astra_site is not None else None
    if site is not None and (site.name != "site-packages" or not site.is_dir()):
        raise ValueError("需要已核实的 site-packages 目录")
    if not re.fullmatch(
        r"python(?:3(?:\.\d+)?)?(?:\.exe)?", python.name, re.IGNORECASE
    ):
        raise ValueError("需要受信的 Python 解释器")
    if not isinstance(revision, str) or not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("需要完整的 40 位小写 Astra 源码版本")
    if tool.suffix.lower() != ".json":
        raise ValueError("需要 OpenFOAM JSON 配置")
    manifest = _data(root / "code.json", 8 * 1024**2)
    files = manifest.get("files")
    if (
        not isinstance(files, dict)
        or PROJECT not in files
        or manifest.get("revision") != revision
    ):
        raise ValueError("Astra 版本或程序清单不符")
    tools = _data(tool, 2 * 1024**2)
    if "roots" not in tools:
        raise ValueError("缺少 OpenFOAM 工具目录")
    manifest_hash = mesh_astra._source(root, revision)
    tool_hash, binaries = mesh_astra._openfoam(tool)
    approved = _approved_programs(root / PROJECT)
    if any(approved.get(key) != binaries[key] for key in PROGRAMS):
        raise ValueError("OpenFOAM 程序摘要与 Astra BINS 不符")
    return {
        "schema": SCHEMA,
        "astra_root": str(root),
        "astra_python": str(python),
        "astra_site": str(site) if site else None,
        "tool_json": str(tool),
        "revision": revision,
        "manifest_sha256": manifest_hash,
        "astra_python_sha256": mesh_astra._hash(python),
        "tool_sha256": tool_hash,
        "binaries": binaries,
    }


def verify_binding(binding):
    """Return a fresh canonical record or fail if paths, shape or pins changed."""
    if (
        not isinstance(binding, dict)
        or set(binding) != {"schema", "revision", *PATHS, *PINS, "binaries"}
        or binding.get("schema") != SCHEMA
    ):
        raise ValueError("Astra 绑定字段或版本无效")
    hashes = binding["binaries"]
    if (
        not isinstance(hashes, dict)
        or set(hashes) != set(PROGRAMS)
        or not all(
            isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)
            for value in (*hashes.values(), *(binding[k] for k in PINS))
        )
    ):
        raise ValueError("Astra 绑定摘要无效")
    actual = make_binding(**{k: binding[k] for k in (*PATHS, "revision")})
    if actual != binding:
        raise ValueError("Astra 路径或内容已变更，需重新核验后注册")
    return actual


def read_binding(path):
    """Revalidate the local snapshot and all pinned binaries on each use."""
    path = direct(path)
    if path.suffix.lower() != ".json":
        raise ValueError("绑定文件必须为 JSON")
    return verify_binding(_data(path, LIMIT))
