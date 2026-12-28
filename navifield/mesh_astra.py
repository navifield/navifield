"""Pin a trusted, external Astra distribution. Tool code is imported only in the worker."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
import sys
import time
from pathlib import Path

from .mesh_history import local, save

MESH_API = "backend/diagnostic_viewer/general_mesh.py"
_MIB = 1024**2


def approval(plan):
    return hashlib.sha256(
        json.dumps(plan, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def _file(path, maximum):
    if not path.is_file() or path.stat().st_size > maximum:
        raise ValueError(f"缺少文件或大小超限 {path.name}")
    return path.read_bytes()


def _hash(path, maximum=256 * _MIB):
    return hashlib.sha256(_file(path, maximum)).hexdigest()


def _source(root, revision):
    manifest = _file(local(root / "code.json"), 8 * _MIB)
    meta = json.loads(manifest.decode("utf-8-sig"))
    if meta["revision"] != revision or not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("Astra 版本与 code.json 不一致")
    expected = {
        name: digest
        for name, digest in meta["files"].items()
        if name.startswith("backend/")
    }
    if MESH_API not in expected:
        raise ValueError("版本清单缺少网格工具")
    actual = {}
    # Do not silently import a changed or unlisted helper from the snapshot.
    pending = [local(root / "backend")]
    while pending:
        for entry in pending.pop().iterdir():
            if (
                entry.is_symlink()
                or getattr(entry.lstat(), "st_file_attributes", 0) & 0x400
            ):
                raise ValueError("Astra 工具目录含链接")
            if entry.is_dir():
                pending.append(entry)
            else:
                actual[entry.relative_to(root).as_posix()] = _hash(entry)
    if actual != expected:
        raise ValueError("Astra 源码目录与清单不符，需干净的受信快照")
    return hashlib.sha256(manifest).hexdigest()


def _openfoam(path):
    data = _file(path, 2 * _MIB)
    tool = json.loads(data.decode("utf-8-sig"))
    roots = tool["roots"]
    if (
        not isinstance(roots, list)
        or not roots
        or tool.get("environment_script")
        or not all(isinstance(r, str) and Path(r).is_absolute() for r in roots)
    ):
        raise ValueError("需要本地 OpenFOAM 工具配置")
    hashes = {}
    for program in ("checkMesh", "gmshToFoam", "transformPoints"):
        paths = [local(Path(r) / (program + ".exe")) for r in roots]
        matches = [p for p in paths if p.is_file()]
        if len(matches) != 1:
            raise ValueError(f"无法唯一定位 {program}")
        hashes[program] = _hash(matches[0])
    return hashlib.sha256(data).hexdigest(), hashes


def _inputs(step):
    if step.suffix.lower() not in (".step", ".stp"):
        raise ValueError("需已提取的单流体 STEP")
    if local(step.with_suffix(".assembly.json")).exists():
        raise ValueError("本地局部网格修复仅支持单流体域，不能忽略分区文件")
    data = _file(step, 256 * _MIB)
    cad = hashlib.sha256(data).hexdigest()
    data = data.upper()
    if (
        not data.strip().startswith(b"ISO-10303-21;")
        or b"END-ISO-10303-21;" not in data
        or b"EXTERNAL" in data
        or b"REFERENCE;" in data
        or not re.search(rb"SI_UNIT\s*\(\s*\.MILLI\.\s*,\s*\.METRE\.\s*\)", data)
    ):
        raise ValueError("需要毫米单位的完整 STEP，不接受外部引用")
    ports_path = local(step.with_suffix(".ports.json"))
    if not ports_path.exists():
        return cad, None
    contents = _file(ports_path, _MIB)
    ports = json.loads(contents.decode("utf-8-sig"))
    if (
        ports["cad_sha256"] != cad
        or not isinstance(ports["ports"], list)
        or not re.fullmatch("[a-fA-F0-9]{64}", ports["evidence_sha256"])
    ):
        raise ValueError("端口依据与几何不匹配")
    return cad, hashlib.sha256(contents).hexdigest()


def prepare(spec):
    paths = {
        name: local(Path(spec[name]))
        for name in ("step", "astra_root", "astra_python", "tool_json", "project")
    }
    if spec.get("astra_site"):
        site = local(Path(spec["astra_site"]))
        if site.name != "site-packages" or not site.is_dir():
            raise ValueError("仅支持已核实的 site-packages 目录")
        paths["astra_site"] = site
    limits = {"max_rounds": 12, "wall_seconds": 18000, "max_cells": 1000000}
    if any(
        type(spec[k]) is not int or not 1 <= spec[k] <= cap for k, cap in limits.items()
    ):
        raise ValueError("网格预算超出允许范围")
    grids = spec["divisions"]
    if (
        not grids
        or not all(type(n) is int and 10 <= n <= 100 for n in grids)
        or len(grids) > spec["max_rounds"]
        or len(set(grids)) != len(grids)
    ):
        raise ValueError("分段数须互异且在 10–100 之间，数量不超过作业上限")
    if spec["mode"] not in ("auto", "layered"):
        raise ValueError("不支持此网格模式")
    output = paths["project"]
    if (output.exists() and not output.is_dir()) or output.is_relative_to(
        paths["astra_root"]
    ):
        raise ValueError("请指定独立的输出目录")
    if not re.fullmatch(
        r"python(?:3(?:\.\d+)?)?(?:\.exe)?", paths["astra_python"].name, re.IGNORECASE
    ):
        raise ValueError("需要受信的 Python 解释器")
    cad, ports = _inputs(paths["step"])
    source = _source(paths["astra_root"], spec["revision"])
    config, binaries = _openfoam(paths["tool_json"])
    return {
        "schema": "navifield.mesh-loop/1",
        **{k: str(v) for k, v in paths.items()},
        "revision": spec["revision"],
        "mode": spec["mode"],
        "divisions": grids,
        **{name: spec[name] for name in limits},
        "cad_sha256": cad,
        "ports_sha256": ports,
        "manifest_sha256": source,
        "controller_sha256": approval(
            {
                name: _hash(Path(__file__).with_name(f"mesh_{name}.py"))
                for name in ("astra", "control", "history", "loop")
            }
        ),
        "astra_python_sha256": _hash(paths["astra_python"]),
        "tool_sha256": config,
        "binaries": binaries,
        "policy": "adaptive-optimized-local-once-v1",
    }


def _load_tool(plan):
    root = Path(plan["astra_root"])
    if plan.get("astra_site"):
        # Append only an explicit directory, without processing startup .pth files.
        sys.path.append(plan["astra_site"])
    sys.path.insert(0, str(root))
    module = importlib.import_module("backend.diagnostic_viewer.general_mesh")
    if Path(module.__file__).resolve() != root / MESH_API:
        raise ValueError("网格工具导入来源不符")
    checks = importlib.import_module("backend.diagnostic_viewer.astra_project").BINS
    if any(checks.get(k) != digest for k, digest in plan["binaries"].items()):
        raise ValueError("原生网格程序版本与 Astra 核准清单不符")
    return module


def worker():
    """Called by the Open controller inside the explicitly selected isolated Python."""
    from .mesh_control import drive

    start = time.monotonic()
    folder = Path.cwd()
    result = {
        "mode": "native",
        "native_run": False,
        "solver_started": False,
        "details": str(folder),
    }
    try:
        digest = sys.stdin.read(65)
        plan = json.loads((folder / "plan.json").read_text(encoding="utf8"))
        if (
            not sys.flags.isolated
            or os.name != "nt"
            or not sys.dont_write_bytecode
            or Path(sys.executable).resolve() != Path(plan["astra_python"]).resolve()
            or Path(plan["project"]).resolve() != folder.parent
            or approval(plan) != digest
            or prepare(plan) != plan
        ):
            raise ValueError("执行环境或批准摘要不符")
        tool = json.loads(Path(plan["tool_json"]).read_text(encoding="utf-8-sig"))
        mesh = _load_tool(plan)
        result.update(drive(mesh, tool, plan, folder, start, prepare))
    except Exception as exc:  # noqa: BLE001 -- translate isolated tool failures to JSON
        result.update(status="failed", reason=f"{type(exc).__name__}: {exc}"[:320])
    save(folder / "result.json", result)
