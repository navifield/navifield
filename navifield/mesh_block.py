"""Approved Windows blockMesh plus two checkMesh passes. Never run a solver."""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
import time
from pathlib import Path

import psutil

from . import mesh_block_native as native
from .foam_case import require
from .mesh_astra import _file, _hash, approval
from .mesh_block_audit import (
    ASPECT_POLICY,
    TARGETS,
    aspect_check,
    audit,
    decision,
    mesh_files,
)
from .mesh_block_dict import read_block, render
from .mesh_history import local, save

SCHEMA = "navifield.mesh-block/1"


def _load(file):
    return json.loads(_file(local(file), 2**20))


def _prepare(mode, dictionary, tool_json, project, max_rounds, max_cells, wall_seconds):
    require(mode in ("once", "optimize"), "需要 once 或 optimize")
    require(
        all(
            type(v) is int and 1 <= v <= cap
            for v, cap in ((max_rounds, 4), (max_cells, 1000000), (wall_seconds, 600))
        ),
        "最多 4 轮、100 万单元和 600 秒",
    )
    path, tool, output = [local(Path(p)) for p in (dictionary, tool_json, project)]
    require(
        len(str(output)) <= 100
        and re.fullmatch("[a-zA-Z0-9_:/.-]+", output.as_posix()),
        "请指定不含空格的本机短 ASCII 输出路径（不超过 100 字符）",
    )
    source = path.parent.parent if path.parent.name.lower() == "system" else path.parent
    require(
        not output.is_relative_to(source) and not output.is_relative_to(tool.parent),
        "输出目录应独立于输入和工具目录",
    )
    digest = _hash(path)
    block = read_block(path)
    require(
        math.prod(block["counts"]) <= max_cells and digest == _hash(path),
        "单元超限或字典发生变化",
    )
    pins, _ = native.tools(tool)
    modules = (
        "mesh_block",
        "mesh_block_dict",
        "mesh_block_audit",
        "mesh_block_native",
        "foam_case",
        "foam_counts",
        "foam_checks",
        "mesh_astra",
        "mesh_history",
        "resource_owner_core",
        "resource_limits",
        "toolchains",
    )
    plan = {
        "schema": SCHEMA,
        "mode": mode,
        "project": str(output),
        "dictionary": str(path),
        "dictionary_sha256": digest,
        "tool_json": str(tool),
        "tools": pins,
        "max_rounds": max_rounds,
        "max_cells": max_cells,
        "wall_seconds": wall_seconds,
        "resources": native.RESOURCE,
        "tool_seconds": native.TOOL_SECONDS,
        "policy_sha256": approval(
            {m: _hash(Path(__file__).with_name(m + ".py")) for m in modules}
        ),
        "targets": TARGETS,
        "aspect_may_increase": False,
        "aspect_policy": ASPECT_POLICY,
        "grading_range": [0.25, 4],
        "locked_segments": ["x2", "y2", "z2"],
        "cells": math.prod(block["counts"]),
        "geometry": {k: v for k, v in block.items() if k not in ("tokens", "indices")},
        "programs": ["blockMesh", "checkMesh", "checkMesh -allTopology -allGeometry"],
    }
    return plan, block


def _evidence(folder):
    files = (
        "request.json",
        "case/system/controlDict",
        "case/system/blockMeshDict",
        "case/system/fvSchemes",
        "case/system/fvSolution",
        *(k + ".log" for k, _, _ in native.JOBS),
        *(k + "/owner.json" for k, _, _ in native.JOBS),
    )
    return {name: _hash(local(folder / name)) for name in files}


def _restore(batch, digest, block):
    require(
        not local(batch / "terminal.json").exists()
        and approval(_load(batch / "plan.json")) == digest,
        "该批作业已终止或版本、输入、预算发生变化",
    )
    history = []
    proposal = None
    original = _load(batch / "start.json")
    require(original["approval_sha256"] == digest, "批次审批不符")
    for i, folder in enumerate(sorted(batch.glob("round-*")), 1):
        require(local(folder).name == f"round-{i:02}" and i <= 4, "轮次不连续")
        record = _load(folder / "record.json")
        grading = record["grading"]
        request = _load(folder / "request.json")
        require(
            record["status"] == "continue"
            and request["approval_sha256"] == digest
            and request["grading"] == grading
            and request["round"] == i
            and request["start"] == original
            and request["prior_sha256"] == approval(history)
            and (i > 1 or grading == [1] * 8)
            and record["files"] == _evidence(folder)
            and record["mesh"] == mesh_files(folder / "case"),
            "历史不完整或已被修改",
        )
        for name, raw in native.deck(block, grading).items():
            require(
                _file(local(folder / "case/system" / name), 2**20) == raw,
                "历史网格输入已变更",
            )
        metrics, proposal = audit(folder, block, grading)
        require(
            metrics == record["metrics"]
            and aspect_check(history, metrics) == record["aspect_check"]
            and decision(history, metrics, proposal, grading)[0] == "continue",
            "历史指标与复核不符",
        )
        history.append(record)
    require(history, "缺少原始轮次")
    return original, history, proposal


def run(
    mode,
    *,
    dictionary,
    tool_json,
    project,
    max_rounds=4,
    max_cells=352512,
    wall_seconds=600,
    execute=False,
    approve=None,
    previous=None,
    grading=None,
):
    """One batch approval. A continuation must reproduce every previous round."""
    result = {
        "schema": SCHEMA,
        "native_run": False,
        "solver_started": False,
        "rounds_used": 0,
        "mode": mode,
    }
    started = False
    batch = None
    try:
        require(
            type(execute) is bool and execute == (approve is not None),
            "执行要求 --execute 和 --approve 同时提供",
        )
        require(
            (previous is None and grading is None)
            or (previous is not None and mode == "once"),
            "首轮必须使用原始配置，只有 once 续轮可指定 grading",
        )
        plan, block = _prepare(
            mode, dictionary, tool_json, project, max_rounds, max_cells, wall_seconds
        )
        digest = approval(plan)
        batch = local(Path(plan["project"]) / "mesh-block")
        result.update(approval_sha256=digest, details=str(batch))
        require(not execute or approve == digest, "批准摘要不匹配")
        if previous is None:
            require(not batch.exists(), "整批目录已存在，不允许重置预算")
            start = {
                "approval_sha256": digest,
                "utc": time.time(),
                "monotonic": time.monotonic(),
            }
            history = []
            proposed = [1.0] * 8
        else:
            require(
                local(Path(previous)) == batch and batch.is_dir(),
                "需要同一项目的原整批目录",
            )
            start, history, proposed = _restore(batch, digest, block)
        require(len(history) < max_rounds, "总轮次已耗尽")
        if grading is not None:
            proposed = list(grading)
        render(block, proposed)
        require(
            not any(rec["grading"] == proposed for rec in history), "禁止重复网格参数"
        )
        if not execute:
            return {
                **result,
                "status": "preview",
                "plan": plan,
                "grading": proposed,
                "rounds_used": len(history),
            }
        if not history:
            batch.mkdir(parents=True, exist_ok=False)
            save(batch / "plan.json", plan)
            save(batch / "start.json", start)
        now = time.monotonic()
        elapsed = max(time.time() - start["utc"], now - start["monotonic"])
        require(0 <= elapsed and now >= start["monotonic"], "批次时钟无效")
        deadline = now + wall_seconds - elapsed
        result["rounds_used"] = len(history)
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError("总墙钟预算耗尽")
            index = len(history) + 1
            require(index <= max_rounds, "总轮次已耗尽")
            folder = local(batch / f"round-{index:02}")
            folder.mkdir()
            started = True
            result.update(rounds_used=index, round_dir=str(folder), grading=proposed)
            save(
                folder / "request.json",
                {
                    "round": index,
                    "approval_sha256": digest,
                    "grading": proposed,
                    "start": start,
                    "prior_sha256": approval(history),
                },
            )
            require(
                _hash(local(Path(plan["dictionary"]))) == plan["dictionary_sha256"],
                "字典已变化",
            )
            result["native_run"] = None
            mesh = native.generate(folder, plan, block, proposed, deadline)
            result["native_run"] = True
            metrics, following = audit(folder, block, proposed)
            require(
                _hash(local(Path(plan["dictionary"]))) == plan["dictionary_sha256"]
                and mesh == mesh_files(folder / "case"),
                "核验期间输入或网格发生变化",
            )
            status, reason = decision(history, metrics, following, proposed)
            if status == "continue" and index >= max_rounds:
                status, reason = "budget_exhausted", "ROUND_LIMIT"
            if time.monotonic() >= deadline:
                status, reason = "budget_exhausted", "WALL_LIMIT"
            record = {
                "grading": proposed,
                "aspect_check": aspect_check(history, metrics),
                "status": status,
                "reason": reason,
                "metrics": metrics,
                "mesh": mesh,
                "files": _evidence(folder),
            }
            history.append(record)
            result.update(
                status=status,
                reason=reason,
                baseline=history[0]["metrics"],
                final=metrics,
                aspect_check=record["aspect_check"],
                elapsed_seconds=round(time.monotonic() - start["monotonic"], 3),
            )
            save(folder / "record.json", record)
            save(folder / "result.json", result)
            if status != "continue":
                save(batch / "terminal.json", result)
                return result
            if mode == "once":
                return result
            proposed = following
    except (
        KeyboardInterrupt,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        RuntimeError,
        ArithmeticError,
        psutil.Error,
        subprocess.SubprocessError,
    ) as exc:
        status = "failed" if started else "invalid"
        if isinstance(exc, TimeoutError):
            status = "budget_exhausted"
        if isinstance(exc, KeyboardInterrupt):
            status = "cancelled"
        result.update(status=status, reason=str(exc)[:300] or type(exc).__name__)
        if started:
            try:
                save(local(batch / "terminal.json"), result)
            except (ValueError, OSError):
                result["record_write_failed"] = True
        return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("mode", choices=("once", "optimize"))
    p.add_argument("--dict", dest="dictionary", type=Path, required=True)
    p.add_argument("--project", type=Path, required=True)
    p.add_argument("--tool-json", type=Path, required=True)
    p.add_argument("--max-rounds", type=int, default=4)
    p.add_argument("--max-cells", type=int, default=352512)
    p.add_argument("--wall-seconds", type=int, default=600)
    p.add_argument("--previous", type=Path)
    p.add_argument("--grading", type=lambda s: [float(v) for v in s.split(",")])
    p.add_argument("--execute", action="store_true")
    p.add_argument("--approve")
    result = run(**vars(p.parse_args(argv)))
    print(
        json.dumps(
            result,
            allow_nan=False,
            ensure_ascii=sys.stdout.encoding != "utf-8",
            separators=(",", ":"),
        )
    )
    if result["status"] in ("passed", "preview", "continue"):
        return 0
    return 2 if result["status"] in ("invalid", "failed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
