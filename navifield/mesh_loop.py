"""Single-response controller for approved Astra mesh generation or offline history."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from .mesh_astra import approval, prepare
from .mesh_history import new_folder, replay, save


def register(sub):
    parser = sub.add_parser(
        "mesh-loop",
        help="Review mesh history or preview Astra STEP",
        description="No solver. Only Astra STEP accepts execution with approval of the exact preview SHA-256.",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--step", type=Path, help="Single fluid STEP in mm, optionally with .ports.json"
    )
    source.add_argument(
        "--replay", type=Path, help="Previously reviewed all-mesh.json or its directory"
    )
    parser.add_argument("--sample", help="Replay one exact sample name")
    parser.add_argument(
        "--project",
        required=True,
        type=Path,
        help="Output parent for a fresh run directory",
    )
    parser.add_argument(
        "--astra-root",
        type=Path,
        help="Trusted Astra snapshot with code.json and backend/",
    )
    parser.add_argument(
        "--astra-python", type=Path, help="Trusted local Python with Astra dependencies"
    )
    parser.add_argument(
        "--astra-site",
        type=Path,
        help="Optional trusted site-packages directory for missing Astra dependencies",
    )
    parser.add_argument(
        "--tool-json", type=Path, help="Trusted Astra Windows OpenFOAM tool.json"
    )
    parser.add_argument("--revision", help="Full 40-character Astra source revision")
    parser.add_argument(
        "--mode",
        choices=["auto", "layered"],
        help="Adaptive partitioning or curved layered mode (adaptive + corners)",
    )
    parser.add_argument(
        "--divisions",
        help="Ordered, comma-separated initial grids, 10..100",
    )
    parser.add_argument(
        "--max-rounds",
        type=int,
        help="Total job limit (Astra default 2, maximum 12)",
    )
    parser.add_argument(
        "--wall-seconds",
        type=int,
        help="Total wall budget in seconds, 1..18000 (default 3600)",
    )
    parser.add_argument(
        "--max-cells",
        type=int,
        default=1000000,
        help="Per-grid cell limit, 1..1000000",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Run only after user confirmation of this plan",
    )
    parser.add_argument(
        "--approve", help="Exact approval_sha256 of the user-confirmed preview"
    )
    parser.add_argument(
        "--step-batch",
        choices=("once", "optimize"),
        help="Bounded STEP batch. Run a single operation or all eligible operations",
    )
    parser.add_argument(
        "--previous", type=Path, help="Resume a pending --step-batch once directory"
    )
    parser.add_argument(
        "--report", type=Path, help="STEP batch terminal report basename"
    )


def _launch(plan, approved):
    if os.name != "nt":
        raise ValueError("原生网格工具仅支持本机 Windows")
    folder = new_folder(plan["project"])
    save(folder / "plan.json", plan)
    module = Path(__file__).resolve().parent.parent
    # The child gets only the requested package root and the verified tool snapshot.
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from navifield.mesh_astra import worker; worker()"
    )
    command = [plan["astra_python"], "-I", "-B", "-X", "utf8", "-c", code, str(module)]
    verdict = {
        "mode": "native",
        "solver_started": False,
        "native_run": None,
        "details": str(folder),
    }
    try:
        with (folder / "worker.log").open("xb") as log:
            child = subprocess.run(
                command,
                cwd=folder,
                stdout=log,
                stderr=subprocess.STDOUT,
                input=approved.encode("ascii"),
                timeout=plan["wall_seconds"] + 30,
                check=False,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        if child.returncode == 0:
            return json.loads((folder / "result.json").read_text(encoding="utf8"))
        verdict.update(status="failed", reason="Astra 适配器退出，请检查 worker.log")
    except subprocess.TimeoutExpired:
        verdict.update(
            status="budget_exhausted", reason="超出总时限及清理窗口，请核对作业状态"
        )
    except (OSError, ValueError) as exc:
        verdict.update(status="failed", reason=str(exc)[:320])
    save(folder / "controller-error.json", verdict)
    return verdict


def _dispatch(args):
    if args.step_batch is not None and not args.step:
        raise ValueError("--step-batch 仅适用于 --step")
    if args.previous is not None and (args.step_batch != "once" or not args.execute):
        raise ValueError("--previous 仅用于执行待续的 --step-batch once")
    if args.report is not None and not args.step_batch:
        raise ValueError("--report 仅用于 --step-batch")
    if args.replay:
        if args.execute or args.approve is not None:
            raise ValueError("历史回放不能执行原生作业")
        return replay(args.replay, args.project, args.sample)
    if args.sample is not None or args.execute != (args.approve is not None):
        raise ValueError("--sample 仅用于回放。执行要求同时给出 --execute 和 --approve")
    if not all((args.astra_root, args.astra_python, args.tool_json, args.revision)):
        raise ValueError("请指定 --astra-root --astra-python --tool-json --revision")
    spec = {
        "step": str(args.step),
        "project": str(args.project),
        "astra_root": str(args.astra_root),
        "astra_site": str(args.astra_site) if args.astra_site else None,
        "astra_python": str(args.astra_python),
        "tool_json": str(args.tool_json),
        "revision": args.revision,
        "mode": args.mode or "auto",
        "divisions": [
            int(x)
            for x in ("32" if args.divisions is None else args.divisions).split(",")
        ],
        "max_rounds": 2 if args.max_rounds is None else args.max_rounds,
        "max_cells": args.max_cells,
        "wall_seconds": 3600 if args.wall_seconds is None else args.wall_seconds,
    }
    if args.step_batch:
        from .mesh_step import pinned

        plan = pinned({**spec, "step_batch": args.step_batch})
    else:
        plan = prepare(spec)
    digest = approval(plan)
    if not args.execute:
        return {
            "status": "preview",
            "solver_started": False,
            "native_run": False,
            "approval_sha256": digest,
            **plan,
            "note": "仅预览。每个原始网格至多做一次局部修复，随后仅按列出的分段数重建。"
            "单元上限在网格读回时核对。不会放宽原质量条件或启动求解。",
        }
    if args.approve != digest:
        raise ValueError("确认摘要不匹配，请复核输入、工具版本及资源预算")
    if args.step_batch:
        from .mesh_step import launch

        if args.report:
            from .terminal_report import report_paths, write_terminal_report

            step = Path(plan["step"])
            protected = [
                Path(plan[k]) for k in ("astra_root", "astra_site") if plan.get(k)
            ]
            protected.extend(
                [Path(plan[k]).parent for k in ("astra_python", "tool_json")]
            )
            protected.append(Path(plan["project"]) / "mesh-step")
            for target in report_paths(args.report):
                if (
                    target.exists()
                    or any(target.is_relative_to(path) for path in protected)
                    or target
                    in {
                        step.with_suffix(".ports.json"),
                        step.with_suffix(".assembly.json"),
                    }
                ):
                    raise ValueError("请选择独立、未使用的终态报告路径")
        result = launch(plan, digest, args.previous)
        if args.report and result["status"] != "continue":
            try:
                result["report"] = write_terminal_report(result, args.report)
            except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
                result["report_error"] = str(exc)[:320]
        return result
    return _launch(plan, digest)


def _safe(args, binding=None):
    try:
        if binding is not None:
            from .mesh_binding import PATHS, verify_binding

            trusted = verify_binding(binding)
            for key in (*PATHS, "revision"):
                setattr(args, key, trusted[key])
            if (
                args.step_batch not in ("once", "optimize")
                or type(args.execute) is not bool
            ):
                raise ValueError("需要明确的批次模式及布尔执行标志")
            if not isinstance(args.divisions, str):
                args.divisions = ",".join(str(n) for n in args.divisions)
        result = _dispatch(args)
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        OverflowError,
        RuntimeError,
        AttributeError,
    ) as exc:
        result = {
            "status": "invalid",
            "native_run": False,
            "solver_started": False,
            "reason": str(exc)[:320],
        }
    return result


def run_step(
    *,
    step,
    project,
    binding,
    step_batch="optimize",
    mode="auto",
    divisions=(32,),
    max_rounds=2,
    max_cells=1000000,
    wall_seconds=3600,
    execute=False,
    approve=None,
    previous=None,
    report=None,
):
    """Preview or run an explicitly approved STEP batch from a trusted host, without printing."""
    args = argparse.Namespace(
        step=step,
        project=project,
        step_batch=step_batch,
        mode=mode,
        divisions=divisions,
        max_rounds=max_rounds,
        max_cells=max_cells,
        wall_seconds=wall_seconds,
        execute=execute,
        approve=approve,
        previous=previous,
        report=report,
        sample=None,
        replay=None,
    )
    return _safe(args, {} if binding is None else binding)


def run(args):
    result = _safe(args)
    if result.get("report") and result.get("schema") == "navifield.step-mesh/1":
        result = {
            k: result[k]
            for k in (
                "schema",
                "status",
                "reason",
                "solver_started",
                "native_run",
                "rounds",
                "cells",
                "standard_ok",
                "extended_ok",
                "coverage_ok",
                "max_non_ortho",
                "max_skewness",
                "min_volume_m3",
                "regions",
                "failed_checks",
                "elapsed_seconds",
                "details",
                "approval_sha256",
                "step_sha256",
                "report",
            )
            if k in result
        }
    print(
        json.dumps(
            result,
            ensure_ascii=sys.stdout.encoding != "utf-8",
            allow_nan=False,
            separators=(",", ":"),
        )
    )
    if result.get("report_error"):
        return 2
    if result["status"] in ("passed", "replayed", "preview", "continue"):
        return 0
    return 2 if result["status"] in ("failed", "invalid") else 1


def main(argv=None):
    parser = argparse.ArgumentParser()
    register(parser.add_subparsers(required=True))
    return run(
        parser.parse_args(["mesh-loop", *(sys.argv[1:] if argv is None else argv)])
    )


if __name__ == "__main__":
    sys.exit(main())
