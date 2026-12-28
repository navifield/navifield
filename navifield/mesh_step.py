"""Serial, approved STEP batches sharing the Astra mesh-loop API and repair gates."""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path

from .mesh_astra import _file, _hash, _load_tool, approval, prepare
from .mesh_control import _NoLocalRepair, _proposal, _require
from .mesh_history import local, save
from .mesh_step_evidence import inspect_attempt

SCHEMA = "navifield.step-mesh/1"
RESOURCES = {"cores": 2, "memory_bytes": 4 * 1024**3}


def pinned(spec):
    from .mesh_binding import PATHS, make_binding

    binding = make_binding(**{k: spec.get(k) for k in (*PATHS, "revision")})
    plan = prepare(spec)
    _require(
        all(plan.get(k) == v for k, v in binding.items() if k != "schema"),
        "Astra 工具签名不一致",
    )
    batch = spec["step_batch"]
    out = Path(plan["project"])
    _require(
        batch in ("once", "optimize")
        and len(str(out)) <= 90
        and re.fullmatch("[a-zA-Z0-9_:/.-]+", out.as_posix())
        and out != Path(plan["step"]).parent,
        "需要与输入分离的本机短 ASCII 工程路径（最多 90 字符，无空格）",
    )
    return {
        **plan,
        "step_batch": batch,
        "resources": dict(RESOURCES),
        "batch_policy_sha256": approval(
            {
                key: _hash(Path(__file__).with_name(key + ".py"))
                for key in (
                    "mesh_step",
                    "mesh_step_evidence",
                    "mesh_binding",
                    "resource_owner_core",
                    "resource_limits",
                )
            }
        ),
        "quality_limits": {
            "max_non_ortho": 80,
            "max_skewness": 4,
            "cad_relative": 0.01,
            "regions": 1,
            "two_checks": True,
            "positive_volume": True,
        },
        "policy": "astra-step-batch-v1",
    }


def _load(path):
    return json.loads(_file(local(path), 32 * 1024**2))


def _summary(plan, folder, attempts):
    result = {
        "schema": SCHEMA,
        "mode": "native",
        "solver_started": False,
        "native_run": bool(attempts),
        "details": str(folder),
        "attempts": attempts,
        "step_sha256": plan["cad_sha256"],
        "source": plan["step"],
        "resources": dict(RESOURCES),
        "mesh_mode": plan["mode"],
        "divisions": plan["divisions"],
        "approval_sha256": approval(plan),
        "rounds": len(attempts),
        "toolchain": {
            k: plan[k]
            for k in ("revision", "manifest_sha256", "binaries", "tool_sha256")
        },
        **{
            k: plan[k]
            for k in (
                "step_batch",
                "max_rounds",
                "max_cells",
                "wall_seconds",
                "ports_sha256",
            )
        },
    }
    if attempts:
        last = attempts[-1]
        result.update(
            mesh_id=last["id"],
            owner_job_id=last["jobs"][-1],
            **{
                k: last[k]
                for k in (
                    "cad_face_count",
                    "cad_error_max",
                    "ports",
                    "port_orientation_preserved",
                    "failed_checks",
                    "defects",
                    "evidence",
                )
            },
            **last["quality"],
        )
    return result


def _geometry_hold(detail):
    q = detail["quality"]
    failures = []
    if q["regions"] != 1:
        failures.append(f"连通域数量为 {q['regions']}，要求为 1")
    if not q["coverage_ok"]:
        deviations = detail.get("cad_deviations", [])
        if deviations:
            metric = {
                "relative_area_error": "面积相对误差",
                "center_error": "归一化中心偏差",
                "bounds_error": "归一化包围盒偏差",
            }
            worst = max(deviations, key=lambda row: row["final_error"])
            failures.append(
                f"CAD 面 {worst['patch']} 的{metric[worst['metric']]}为 {worst['final_error']:.6%}，超过 1%"
            )
        volume = detail.get("cad_error_max", {}).get("relative_volume_error", 0)
        if volume > 0.01:
            failures.append(f"CAD 体积相对误差为 {volume:.6%}，超过 1%")
        elif not deviations:
            failures.append("CAD 覆盖未通过")
    return "，".join([*failures, "停止自动调整"])


def drive_batch(mesh, tool, plan, folder, count, deadline):
    """Replay prior rounds before a manual continuation. Never retry an execution error."""
    workspace = local(folder / "workspace")
    workspace.mkdir(exist_ok=count > 0)
    local(workspace / "meshes")
    local(folder / "mesh-jobs")
    attempts = []
    seen = set()

    def done(status, reason):
        return {**_summary(plan, folder, attempts), "status": status, "reason": reason}

    def stop():
        return time.monotonic() >= deadline

    for divisions in plan["divisions"]:
        parent = None
        for action in ("generate", "repair_local"):
            index = len(attempts) + 1
            if stop() or index > plan["max_rounds"]:
                return done("budget_exhausted", "达到时间或轮次上限")
            request_path = folder / f"request-{index:02}.json"
            record_path = folder / f"round-{index:02}.json"
            invoked = False
            try:
                _require(pinned(plan) == plan, "输入或工具版本已变化")
                try:
                    req = _proposal(mesh, plan, workspace, divisions, parent)
                except _NoLocalRepair as exc:
                    if index > count:
                        hold = folder / f"repair-hold-{index:02}.json"
                        if not hold.exists():
                            save(
                                hold, {"reason": str(exc)[:320], "divisions": divisions}
                            )
                    break
                if index <= count:
                    prior = _load(record_path)
                    _require(_load(request_path) == req, "历史请求已变化")
                    rid = prior["id"]
                else:
                    if plan["step_batch"] == "once" and index > count + 1:
                        return {
                            **done("continue", "待下一次已批准的单轮操作"),
                            "next_operation": {
                                "action": action,
                                "divisions": divisions,
                                "parent_mesh": req.get("parent"),
                            },
                        }
                    if stop():
                        return done("budget_exhausted", "已达到时间上限")
                    save(request_path, req)
                    with (folder / f"progress-{index:02}.log").open(
                        "x", encoding="utf8"
                    ) as log:
                        invoked = True
                        rid = mesh.execute(
                            workspace,
                            plan["revision"],
                            Path(plan["step"]),
                            req,
                            tool,
                            lambda text: print(text, file=log, flush=True),
                            stop,
                        )["id"]
                rec = mesh.reopen(workspace, rid)
                _require(pinned(plan) == plan, "执行期间输入或工具版本已变化")
                detail = inspect_attempt(
                    mesh, workspace, plan, rec, req, index, divisions
                )
                if index <= count:
                    _require(detail == prior, "历史诊断与重新核验不符")
                else:
                    save(record_path, detail)
            except Exception as exc:  # noqa: BLE001 - external Astra error, never retry
                error = {
                    "action": action,
                    "divisions": divisions,
                    "round": index,
                    "type": type(exc).__name__,
                    "reason": str(exc)[:400],
                }
                save(folder / f"failure-{index:02}.json", error)
                status = (
                    "budget_exhausted"
                    if stop() or isinstance(exc, MemoryError)
                    else "failed"
                )
                return {
                    **done(status, error["reason"]),
                    "failure": error,
                    "native_run": invoked or bool(attempts) or bool(count),
                    "rounds": max(count, len(attempts) + int(invoked)),
                }
            attempts.append(detail)
            if stop() or max(rec["raw"]["cells"], detail["cells"]) > plan["max_cells"]:
                return done("budget_exhausted", "已达时间或读回单元数超过上限")
            fingerprint = tuple(detail["mesh"].values())
            if fingerprint in seen or detail.get("changed_points") == 0:
                return done("stalled", "重复网格或未发生实际节点调整")
            seen.add(fingerprint)
            if not detail["failed_checks"]:
                return done(
                    "passed",
                    "原生双检、几何和网格质量通过。未验证求解、工况或网格独立性。",
                )
            if (
                not detail["quality"]["coverage_ok"]
                or detail["quality"]["regions"] != 1
            ):
                return done("needs_review", _geometry_hold(detail))
            parent = rec
    if len(attempts) >= plan["max_rounds"]:
        return done("budget_exhausted", "用尽已批准轮次，未获质量放行")
    return done("needs_review", "没有适用的局部修复或更多已批准分段")


def worker():
    import sys

    packet = json.loads(sys.stdin.buffer.read(4096))
    folder = Path.cwd().parent
    plan = _load(folder / "plan.json")
    _require(
        sys.flags.isolated
        and sys.dont_write_bytecode
        and os.name == "nt"
        and Path(sys.executable).resolve() == Path(plan["astra_python"]).resolve()
        and Path(plan["project"]) / "mesh-step" == folder
        and packet["approved"] == approval(plan)
        and pinned(plan) == plan,
        "执行环境、批准范围或工具已变化",
    )
    tool = _load(Path(plan["tool_json"]))
    mesh = _load_tool(plan)
    result = drive_batch(mesh, tool, plan, folder, packet["count"], packet["deadline"])
    save(Path("response.json"), result)


def _owned(task, plan, packet):
    try:
        from .resource_limits import ResourceOwner
    except ModuleNotFoundError as exc:
        if exc.name != "psutil" or not plan.get("astra_site"):
            raise
        # Some hosts run under -I. Expose only the explicitly trusted dependency
        # directory during this import, without processing startup .pth files.
        import sys

        sys.path.append(plan["astra_site"])
        try:
            from .resource_limits import ResourceOwner
        finally:
            sys.path.pop()

    owner = ResourceOwner(RESOURCES, task)
    process = None
    command = [
        plan["astra_python"],
        "-I",
        "-B",
        "-X",
        "utf8",
        "-c",
        "import sys;sys.path.insert(0,sys.argv[1]);from navifield.mesh_step import worker;worker()",
        str(Path(__file__).resolve().parent.parent),
    ]
    try:
        flags = owner.spawn_options()
        flags["creationflags"] |= subprocess.CREATE_NO_WINDOW
        env = owner.environment()
        with (task / "worker.log").open("xb") as log:
            process = subprocess.Popen(
                command,
                cwd=task,
                stdout=log,
                stderr=subprocess.STDOUT,
                stdin=subprocess.PIPE,
                env=env,
                shell=False,
                **flags,
            )
            owner.attach_and_resume(process)
            process.communicate(
                input=json.dumps(packet).encode("ascii"),
                timeout=max(0.01, packet["deadline"] - time.monotonic()),
            )
            _require(
                process.returncode == 0,
                "隔离的 Astra 执行器失败，查看 worker.log 和资源峰值",
            )
    finally:
        try:
            if process is not None:
                try:
                    owner.terminate(process)
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.wait(timeout=5)
                owner.wait_empty(process)
                save(
                    task / "resources.json",
                    {
                        **owner.observation(),
                        "exit_code": process.returncode,
                        "tree_empty": True,
                    },
                )
        finally:
            owner.close()
    return _load(task / "response.json")


def launch(plan, digest, previous):
    _require(
        os.name == "nt" and digest == approval(plan), "需要已批准版本及 Windows 环境"
    )
    folder = local(Path(plan["project"]) / "mesh-step")
    if previous is None:
        folder.mkdir(parents=True, exist_ok=False)
        start = {"time": time.time(), "clock": time.monotonic(), "approval": digest}
        save(folder / "start.json", start)
        save(folder / "plan.json", plan)
        count = 0
    else:
        _require(
            plan["step_batch"] == "once"
            and folder == local(Path(previous))
            and not local(folder / "result.json").exists()
            and _load(folder / "plan.json") == plan,
            "禁止重启或变更已批准批次",
        )
        start = _load(folder / "start.json")
        count = len(list(folder.glob("round-*.json")))
        _require(
            start["approval"] == digest and 1 <= count < plan["max_rounds"],
            "无待续轮次",
        )
        prior = _load(folder / f"result-{count:02}.json")
        _require(
            prior["status"] == "continue"
            and prior["rounds"] == count
            and prior["approval_sha256"] == digest
            and prior["start_sha256"] == approval(start),
            "已批准的起点或历史结果发生变化",
        )
    task = local(folder / f"worker-{count + 1:02}")
    task.mkdir()
    now = time.monotonic()
    deadline = (
        now
        + plan["wall_seconds"]
        - max(now - start["clock"], time.time() - start["time"])
    )
    result = _summary(plan, folder, [])
    result.update(status="failed", native_run=None, reason="未能核实执行状态")
    try:
        if deadline <= now or now < start["clock"]:
            raise TimeoutError("总墙钟预算耗尽或系统时钟变化")
        result = _owned(
            task, plan, {"approved": digest, "count": count, "deadline": deadline}
        )
        _require(result["approval_sha256"] == digest, "执行结果摘要不匹配")
        if time.monotonic() >= deadline:
            result.update(status="budget_exhausted", reason="总墙钟期限已到")
    except (subprocess.TimeoutExpired, TimeoutError):
        result.update(status="budget_exhausted", reason="已到达整批时限，停止作业")
    except KeyboardInterrupt:
        result.update(status="cancelled", reason="用户中止")
    except Exception as exc:  # noqa: BLE001 - return errors only after cleanup
        result.update(status="failed", reason=str(exc)[:300])
    result.update(
        start_sha256=approval(start),
        elapsed_seconds=round(time.monotonic() - start["clock"], 3),
        worker_log=str(task / "worker.log"),
    )
    if result["native_run"] is None:
        # An interrupted worker may have started a job without ever returning
        # a checked record. Do not invent a verdict from partial output.
        requested = sorted(folder.glob("request-*.json"))
        result["rounds"] = len(requested)
        result["unverified_round_files"] = [
            str(p) for p in sorted(folder.glob("round-*.json"))
        ]
        if count:
            result["native_run"] = True
    if (task / "resources.json").exists():
        result["resource_observation"] = _load(task / "resources.json")
    save(folder / f"result-{count + 1:02}.json", result)
    if result["status"] != "continue":
        save(folder / "result.json", result)
    return result
