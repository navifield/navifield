"""Replay reviewed Astra records and retain raw, internal and child-repair evidence."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

from .mesh_astra import _file, _hash
from .mesh_control import _check_evidence, _require
from .mesh_history import local


def _port_normals(poly, mapping):
    # Reuse the snapshot's native oriented face reader. It is loaded only in
    # the isolated worker after the complete external source tree is pinned.
    import numpy as np
    from backend.diagnostic_viewer.general_fields import (
        _list_span,
        _mesh_array,
        _polygon_data,
        _topology,
    )

    paths = {
        key: local(poly / key)
        for key in ("points", "faces", "owner", "neighbour", "boundary")
    }
    _, _, _, specs = _topology(paths)
    points = _mesh_array(paths["points"], True)
    raw = _file(paths["faces"], 256 * 1024**2)
    n, start, end = _list_span(raw)
    stops = (
        np.flatnonzero(np.frombuffer(raw, np.uint8, end - start, start) == 41)
        + start
        + 1
    )
    _require(len(stops) == n, "原生多边形面数不符")
    result = {}
    for label, name in mapping.items():
        span = specs[name][1]
        a, b = span.start, span.stop
        _require(b > a, "端口面为空")
        _, area, vec = _polygon_data(
            raw[stops[a - 1] if a else start : stops[b - 1]],
            points,
            b - a,
            oriented=True,
        )
        normal = vec.sum(axis=0) / area.sum()
        _require(
            np.isfinite(normal).all() and np.linalg.norm(normal) >= 1 - 1e-6,
            "端口不是同向平面，不自动接受",
        )
        result[label] = normal.tolist()
    return result


def _surface_diagnostics(rec, ports):
    """Explain the existing 1% gate without treating all patch names as openings."""
    raw = rec["raw"]
    areas = rec.get("comparison", {}).get("opening_area_relative_change", {})
    roles = {v: k for k, v in ports.items()}
    changes = {}
    for role, patch in ports.items():
        if patch in areas:
            _require(math.isfinite(areas[patch]), "端口面积变化无效")
            changes[role] = areas[patch]
    violations = []
    coverage = rec["optimized"]["coverage"]
    for metric in ("relative_area_error", "center_error", "bounds_error"):
        for patch, value in sorted(coverage[metric].items()):
            if value <= 0.01:
                continue
            prior = raw.get("coverage", {}).get(metric, {}).get(patch)
            change = areas.get(patch) if metric == "relative_area_error" else None
            area = rec["geometry"]["faces"][patch].get("area")
            _require(
                all(v is None or math.isfinite(v) for v in (prior, change, area)),
                "CAD 面诊断无效",
            )
            violations.append(
                {
                    "patch": patch,
                    "role": roles.get(patch, "wall" if ports else "unassigned"),
                    "metric": metric,
                    "raw_error": prior,
                    "final_error": value,
                    "limit": 0.01,
                    "change_from_raw": change,
                    "area_mm2": area,
                }
            )
    return {"cad_deviations": violations, "port_area_changes": changes}


def _surface_check(plan, rec, work):
    geo = rec["geometry"]
    faces = geo["faces"]
    opt = rec["optimized"]
    coverage = opt["coverage"]
    _require(
        faces and set(faces) == set(opt["patches"]) == set(rec["raw"]["patches"]),
        "CAD 面组与原始、优化网格不一致",
    )
    errors = {}
    for key in ("relative_area_error", "center_error", "bounds_error"):
        values = coverage[key]
        _require(
            set(values) == set(faces)
            and all(math.isfinite(v) and v >= 0 for v in values.values()),
            "缺失或无效的 CAD 面误差",
        )
        errors[key] = max(values.values())
    volume = coverage["relative_volume_error"]
    _require(math.isfinite(volume) and volume >= 0, "无效体积误差")
    errors["relative_volume_error"] = volume
    _require(coverage["passed"] is (max(errors.values()) <= 0.01), "CAD 误差门槛不一致")
    ports = {}
    if plan.get("ports_sha256"):
        path = local(Path(plan["step"]).with_suffix(".ports.json"))
        _require(_hash(path) == plan["ports_sha256"], "端口依据已变化")
        rows = json.loads(_file(path, 1024**2).decode("utf-8-sig"))["ports"]
        expected = geo.get("legacy", faces)
        size = max(b - a for a, b in zip(geo["bounds_mm"][:3], geo["bounds_mm"][3:]))
        for row in rows:
            label = row["label"]
            matches = [
                name
                for name, face in expected.items()
                if math.isclose(face["area"], row["area_mm2"], rel_tol=1e-5)
                and math.dist(face["center"], row["center_mm"])
                <= max(1e-6, size * 1e-6)
            ]
            _require(
                len(matches) == 1
                and label not in ports
                and matches[0] not in ports.values()
                and faces[matches[0]].get("candidate") == label,
                "端口面积、质心或候选标识不唯一",
            )
            ports[label] = matches[0]
    _require(
        {k: v["candidate"] for k, v in faces.items() if v.get("candidate")}
        == {name: label for label, name in ports.items()},
        "端口映射不完整",
    )
    if ports:
        raw, final = (
            _port_normals(work / phase / "constant/polyMesh", ports)
            for phase in ("raw", "optimized")
        )
        _require(
            all(math.dist(raw[k], final[k]) <= 1e-5 for k in ports), "端口方向变化"
        )
    return {
        **_surface_diagnostics(rec, ports),
        "cad_face_count": len(faces),
        "cad_error_max": errors,
        "ports": ports,
        "port_orientation_preserved": True if ports else None,
    }


def _phase(work, rec, name):
    info = rec[name]
    logs = []
    for file in ("checkMesh.log", "checkMesh-extended.log"):
        path = local(work / name / file)
        _require(
            _hash(path) == rec["outputs"][name + "/" + file], "原生网格检查日志已变化"
        )
        text = _file(path, 8 * 1024**2).decode("utf8", errors="replace")
        _require(
            text.rstrip().endswith("End")
            and "FOAM FATAL" not in text
            and re.findall(r"(?m)^\s*cells:\s*(\d+)\s*$", text) == [str(info["cells"])],
            "原生检查未完整结束或单元数冲突",
        )
        ok = bool(re.search(r"(?m)^\s*Mesh OK\.\s*$", text)) and not re.search(
            r"Failed\s+\d+\s+mesh", text
        )
        logs.append(ok)
    return {
        "cells": info["cells"],
        "regions": info["regions"],
        "max_non_ortho": info["max_non_ortho"],
        "max_skewness": info["max_skewness"],
        "min_volume_m3": info["min_volume_m3"],
        "standard_ok": logs[0],
        "extended_ok": logs[1],
        "coverage_ok": info["coverage"]["passed"],
        "native_gate": info["native_quality_passed"],
    }


def _check_commands(plan, rec, req, work):
    expected = []
    if "parent" not in req or req.get("polish"):
        script = Path(plan["astra_root"]) / "backend/diagnostic_viewer/general_step.py"
        expected.append(
            ("Gmsh", "data", plan["astra_python_sha256"], ["-I", "-B", str(script)])
        )
    for phase in ["optimized"] if "parent" in req else ["raw", "optimized"]:
        for extra in ([], ["-allTopology", "-allGeometry"]):
            expected.append(
                (
                    "checkMesh",
                    phase,
                    plan["binaries"]["checkMesh"],
                    ["-case", (work / phase).as_posix(), *extra],
                )
            )
    _require(len(expected) == len(rec["stages"]), "原生步骤数量不符")
    for (name, phase, sha, args), stage in zip(expected, rec["stages"]):
        process = stage["process"]
        _require(
            stage["app"] == name
            and stage["phase"] == phase
            and process["sha256"] == sha
            and process["argv"][1:] == args,
            "原生程序、原始命令或双检参数不符",
        )


def inspect_attempt(mesh, workspace, plan, rec, req, idx, divisions):
    detail = _check_evidence(mesh, workspace, plan, rec, req)
    rid = rec["id"]
    _require(
        re.fullmatch("m[0-9a-f]{12}", rid) and rec["jobs"][-1]["status"] == "complete",
        "原生网格作业状态不完整",
    )
    root = local(workspace / "meshes" / rid)
    work = root / "data"
    _check_commands(plan, rec, req, work)
    child = "parent" in req
    geo = rec["geometry"]
    check = _phase(work, rec, "optimized")
    extra = _surface_check(plan, rec, work)
    if not child:
        raw = _phase(work, rec, "raw")
        raw["defects"] = mesh.defect_counts(workspace, rec, "raw")
    else:
        raw = None
        parent = mesh.reopen(workspace, req["parent"])
        _require(
            geo == parent["geometry"] and rec["raw"] == parent["optimized"],
            "父网格或原几何发生变化",
        )
    if plan["mode"] == "layered":
        _require(geo.get("method") == "layered", "曲面分层路线不符")
        if child:
            _require(
                req.get("polish")
                and detail["changed_points"] > 0
                and all(
                    detail["mesh"][k] == req["files"][k]
                    for k in ("owner", "neighbour", "faces", "boundary")
                ),
                "局部修复未保持父网格拓扑或未移动节点",
            )
    # The upstream native gate is composite. Report the two command outcomes separately.
    if "extended" in detail["failed_checks"] and check["extended_ok"]:
        detail["failed_checks"][detail["failed_checks"].index("extended")] = (
            "extended_gate"
        )
    for k in ("standard", "extended"):
        if not check[k + "_ok"] and k not in detail["failed_checks"]:
            detail["failed_checks"].append(k)
    polish = (rec if child else geo).get("polish", {})
    trace = {
        "polish_steps": len(polish.get("steps", [])),
        "moved_in_memory": polish.get("moved", 0),
        "before": polish.get("before"),
        "after": polish.get("after"),
    }
    if not child:
        trace.update(
            ring_repairs=len(geo.get("ring_repairs", [])),
            edge_star_passes=len(geo.get("edge_stars", [])),
            fans=len(geo.get("fans", [])),
            flips=geo.get("flips"),
            interior_stars_applied=geo.get("interior_stars", {}).get("applied"),
            joint_trials=len(geo.get("joint", [])),
        )
    paths = {
        "audit": str(root / "audit.json"),
        "round_file": str(workspace.parent / f"round-{idx:02}.json"),
        "standard_log": str(work / "optimized/checkMesh.log"),
        "extended_log": str(work / "optimized/checkMesh-extended.log"),
    }
    if not child:
        paths.update(
            raw_standard_log=str(work / "raw/checkMesh.log"),
            raw_extended_log=str(work / "raw/checkMesh-extended.log"),
        )
    return {
        **detail,
        **extra,
        "action": "repair_local" if child else "generate",
        "divisions": divisions,
        "method": geo.get("method"),
        "parent_mesh": rec.get("parent_mesh"),
        "raw": raw,
        "internal_repair": trace,
        "quality": {
            **check,
            "quality_passed": not detail["failed_checks"],
            "comparison_ok": rec["comparison"]["passed"],
        },
        "evidence": paths,
        "audit_sha256": _hash(root / "audit.json"),
    }
