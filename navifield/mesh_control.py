"""Bounded attempts using the original request, local repair and JobManager-backed execute API."""

from __future__ import annotations

import json
import time
from pathlib import Path

from .mesh_history import save

_POLY = "optimized/constant/polyMesh/"
_FILES = ("points", "faces", "owner", "neighbour", "boundary")


class _NoLocalRepair(ValueError):
    """The original method does not offer a local repair for this parent."""


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _proposal(mesh, plan, root, divisions, parent):
    if parent is None:
        source = Path(plan["step"])
        corners = plan["mode"] == "layered"
        req = mesh.request(
            source, divisions, refine=False, corners=corners, adaptive=True
        )
        ports = (
            json.loads(
                source.with_suffix(".ports.json").read_text(encoding="utf-8-sig")
            )
            if plan["ports_sha256"]
            else {}
        )
        _require(
            req
            == {
                "cad_sha256": plan["cad_sha256"],
                "ports": ports,
                "divisions": divisions,
                "refine": False,
                "corners": corners,
                "adaptive": True,
            },
            "原始网格输入与计划不符",
        )
        return req
    original = mesh.reopen(root, parent["id"])
    _require(
        original == parent and not parent.get("parent_mesh"), "父网格记录已变更或已修复"
    )
    # No global dual reconstruction. Astra decides whether its local mode is applicable.
    try:
        req = mesh.repair(original, "optimized", 30, local=True)
    except ValueError as exc:
        raise _NoLocalRepair(str(exc)) from exc
    expected = {name: original["outputs"][_POLY + name] for name in _FILES}
    _require(
        req["parent"] == parent["id"]
        and req["phase"] == "optimized"
        and req["source"] == plan["cad_sha256"]
        and req["files"] == expected
        and req["local"] is True
        and req["sets"]
        and all(
            original["outputs"][_POLY + "sets/" + k] == v
            for k, v in req["sets"].items()
        ),
        "修复请求未绑定原始 STEP、父网格及缺陷集合",
    )
    return req


def _check_evidence(mesh, root, plan, rec, req):
    owner = rec["owner"]
    _require(
        rec["status"] == "complete"
        and rec["revision"] == plan["revision"]
        and rec["approved"] == mesh.signature(req)
        and rec["outputs"]["source.step"] == plan["cad_sha256"]
        and owner["job_status"] == "complete"
        and rec["jobs"][-1]["job_id"] == owner["job_id"]
        and rec["fields_bound"] is False,
        "版本、几何或作业依据不完整",
    )
    if "parent" in req:
        _require(
            rec["parent_mesh"] == req["parent"]
            and rec["parent_phase"] == req["phase"]
            and rec["input_mesh"] == req["files"]
            and rec["local"] is True,
            "修复后的记录未绑定指定父网格",
        )
    else:
        _require(not rec.get("parent_mesh"), "非预期的父网格")
    checks = {}
    for stage in rec["stages"]:
        outcome = stage["outcome"]
        _require(
            stage["app"] in {"Gmsh", "gmshToFoam", "transformPoints", "checkMesh"}
            and outcome["exit_code"] == 0
            and not outcome.get("stopped")
            and outcome["isolation"]["remaining_job_processes"] == 0
            and outcome["isolation"]["cleanup_status"] == "PASS",
            "原生网格阶段未正常收尾",
        )
        if stage["app"] == "checkMesh":
            checks.setdefault(stage["phase"], []).append(stage["log_sha"])
    for phase in ["optimized"] if "parent" in req else ["raw", "optimized"]:
        _require(
            checks.get(phase)
            == [
                rec["outputs"][phase + "/" + log]
                for log in ("checkMesh.log", "checkMesh-extended.log")
            ],
            "缺少标准或扩展 checkMesh 复检记录",
        )
    opt = rec["optimized"]
    cells = opt["cells"]
    _require(type(cells) is int and cells > 0, "缺少单元数")
    metrics = {k: opt[k] for k in ("max_non_ortho", "max_skewness", "min_volume_m3")}
    gates = {
        "quality": rec["quality_passed"],
        "screen": opt["screen"],
        "native_gate": opt["native_quality_passed"],
        "extended": opt["extended_ok"],
        "audit": opt["passed"],
        "coverage": opt["coverage"]["passed"],
        "comparison": rec["comparison"]["passed"],
        "limits": (
            opt["regions"] == 1
            and 0 < opt["min_volume_m3"]
            and 0 <= opt["max_non_ortho"] <= 80
            and 0 <= opt["max_skewness"] <= 4
        ),
    }
    if "parent" in req:
        # A local improvement must also preserve the original comparison baseline.
        original = mesh.reopen(root, req["parent"])
        gates["cumulative_shape"] = mesh.compare_mesh(original["raw"], opt)["passed"]
    failed = [key for key, ok in gates.items() if ok is not True]
    detail = {
        "id": rec["id"],
        "jobs": [job["job_id"] for job in rec["jobs"]],
        "failed_checks": failed,
        "cells": cells,
        **metrics,
        "issues": opt["issues"],
        "defects": mesh.defect_counts(root, rec, "optimized"),
        "mesh": {name: rec["outputs"][_POLY + name] for name in _FILES},
    }
    if req.get("polish"):
        detail["changed_points"] = mesh.changed_points(root, rec)
    return detail


def drive(mesh, tool, plan, folder, start, prepare):
    """Call Astra only for approved candidates. Store every attempt and return once."""
    workspace = folder / "workspace"
    workspace.mkdir()
    current = {
        "mode": "native",
        "native_run": False,
        "solver_started": False,
        "details": str(folder),
        "rounds": 0,
    }
    seen = set()

    def done(status, reason):
        return {**current, "status": status, "reason": reason[:320]}

    def stop():
        return time.monotonic() - start >= plan["wall_seconds"]

    for divisions in plan["divisions"]:
        parent = None
        for action in ("generate", "repair_local"):
            if stop() or current["rounds"] >= plan["max_rounds"]:
                return done("budget_exhausted", "已达到时间或网格轮次上限")
            index = current["rounds"] + 1
            detail = {"action": action, "divisions": divisions}
            try:
                _require(prepare(plan) == plan, "输入或工具版本已变化")
                try:
                    req = _proposal(mesh, plan, workspace, divisions, parent)
                except _NoLocalRepair as exc:
                    # An unavailable local repair is not another native attempt.
                    save(
                        folder / f"repair-hold-{index:02d}.json",
                        {**detail, "reason": str(exc)},
                    )
                    break
                if stop():
                    return done("budget_exhausted", "已达到时间上限")
                save(folder / f"request-{index:02d}.json", req)
                with (folder / f"progress-{index:02d}.log").open(
                    "x", encoding="utf-8"
                ) as progress:
                    current.update(rounds=index, native_run=True)
                    result = mesh.execute(
                        workspace,
                        plan["revision"],
                        Path(plan["step"]),
                        req,
                        tool,
                        lambda text: print(text, file=progress, flush=True),
                        stop,
                    )
                rec = mesh.reopen(workspace, result["id"])
                _require(prepare(plan) == plan, "运行期间输入或工具版本已变化")
                detail.update(_check_evidence(mesh, workspace, plan, rec, req))
                save(folder / f"round-{index:02d}.json", detail)
            except Exception as exc:  # noqa: BLE001 -- preserve external tool failures
                save(
                    folder / f"failure-{index:02d}.json",
                    {**detail, "reason": str(exc), "type": type(exc).__name__},
                )
                return done("budget_exhausted" if stop() else "failed", str(exc))
            current.update(
                mesh_id=rec["id"],
                owner_job_id=rec["owner"]["job_id"],
                cells=detail["cells"],
                max_non_ortho=detail["max_non_ortho"],
                max_skewness=detail["max_skewness"],
                failed_checks=detail["failed_checks"],
            )
            if stop() or max(rec["raw"]["cells"], detail["cells"]) > plan["max_cells"]:
                return done("budget_exhausted", "已达到时间上限或读回单元数超出预算")
            fingerprint = tuple(detail["mesh"].values())
            if fingerprint in seen or detail.get("changed_points") == 0:
                return done("stalled", "网格重复或修复后没有坐标变化")
            if not detail["failed_checks"]:
                return done(
                    "passed", "已通过原生网格检查与几何复核，不代表网格独立性或求解收敛"
                )
            seen.add(fingerprint)
            parent = rec
    if current["rounds"] >= plan["max_rounds"]:
        return done("budget_exhausted", "未获质量放行，已达到网格轮次上限")
    return done("needs_review", "未获质量放行，已无适用的局部修复或其他已确认分段数")
