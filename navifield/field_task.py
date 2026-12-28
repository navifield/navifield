"""One bounded mesh batch or one external solver watch, with a single closeout."""

from __future__ import annotations

import hashlib
import json
import math
import time
from pathlib import Path

from .path_safety import assert_safe_components


def register(sub):
    mesh = sub.add_parser(
        "mesh-block", help="Preview or execute a graded block and dual quality checks"
    )
    mesh.add_argument("--dict", dest="dictionary", required=True, type=Path)
    mesh.add_argument("--tool-json", required=True, type=Path)
    mesh.add_argument("--project", required=True, type=Path)
    mesh.add_argument("--max-rounds", type=int, default=4)
    mesh.add_argument("--max-cells", type=int, default=352512)
    mesh.add_argument("--wall-seconds", type=int, default=600)
    mesh.add_argument("--execute", action="store_true")
    mesh.add_argument("--approve", help="Digest from the reviewed preview")
    mesh.add_argument(
        "--report", type=Path, help="Write an HTML + JSON pair after execution"
    )

    watch = sub.add_parser(
        "watch-run", help="Follow an external solver through exit and deliver a report"
    )
    watch.add_argument("--log", required=True, type=Path)
    watch.add_argument(
        "--exit-file",
        type=Path,
        help="Optional atomic runner exit JSON bound to the log",
    )
    watch.add_argument(
        "--fv-solution",
        type=Path,
        help="Check terminal simpleFoam initial residuals against static SIMPLE controls",
    )
    watch.add_argument(
        "--solver", default="auto", choices=("auto", "simpleFoam", "pimpleFoam")
    )
    watch.add_argument(
        "--target-time",
        type=float,
        help="Required physical end time in seconds for a transient job",
    )
    watch.add_argument(
        "--expected-dt", type=float, help="Fixed physical time step in seconds"
    )
    watch.add_argument(
        "--expected-steps",
        type=int,
        help="Expected number of physical steps in the current log",
    )
    watch.add_argument("--max-co", type=float, help="Maximum permitted Courant number")
    watch.add_argument(
        "--heartbeat", type=float, help="Local event journal heartbeat in seconds"
    )
    watch.add_argument(
        "--milestone-steps", type=int, help="Journal progress every N completed steps"
    )
    watch.add_argument(
        "--require-flow",
        action="store_true",
        help="Require flow_check evidence from the external host",
    )
    verify = sub.add_parser(
        "verify-report", help="Verify an existing HTML/JSON pair in place"
    )
    verify.add_argument("--report", type=Path, required=True)
    verify.add_argument(
        "--expected-sha256", help="Previously recorded SHA256 of the JSON bytes"
    )
    watch.add_argument("--interval", default=3.0, type=float)
    watch.add_argument("--stall", default=300.0, type=float)
    watch.add_argument("--timeout", default=3600.0, type=float)
    watch.add_argument("--events", type=Path)
    watch.add_argument("--report", required=True, type=Path)


def _unique(items):
    row = dict(items)
    if len(row) != len(items):
        raise ValueError("Duplicate key in exit record")
    return row


def _limit_hash(path):
    from .mesh_history import local

    path = local(path)
    if not path.is_file() or path.stat().st_size > 512 * 1024:
        raise ValueError("Expected a static fvSolution file up to 512 KiB")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _receipt(path, log):
    """Read a local host's evidence of exit. Identity of that host is a caller trust decision."""
    assert_safe_components(path)
    assert_safe_components(log)
    if not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("Missing or oversized exit record")
    doc = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)
    if not isinstance(doc, dict) or doc.get("schema") != "navifield.job-exit/1":
        raise ValueError("Unexpected exit record")
    with log.open("rb") as stream:
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1048576), b""):
            h.update(chunk)
        digest = h.hexdigest()
    if doc.get("log_sha256") != digest:
        raise ValueError("Exit record does not match the final log")
    fields = {
        "solver_started": bool,
        "exit_code": int,
        "job_empty": bool,
        "check_mesh_ok": bool,
        "cells": int,
        "elapsed_s": (float, int),
        "reason": str,
        "log_sha256": str,
    }
    if any(
        type(doc.get(k)) not in (t if isinstance(t, tuple) else (t,))
        for k, t in fields.items()
    ):
        raise ValueError("Missing or invalid runner fields")
    if not math.isfinite(doc["elapsed_s"]) or doc["elapsed_s"] < 0 or doc["cells"] < 0:
        raise ValueError("Invalid elapsed time or cell count")
    receipt = {k: doc[k] for k in fields}
    if "flow_check" in doc:
        from .transient_check import host_flow

        receipt["flow_check"] = host_flow(doc["flow_check"])
    return receipt


def monitor(args):
    from .watch import watch_log

    if not all(
        math.isfinite(t) and t > 0 for t in (args.timeout, args.stall, args.interval)
    ):
        raise ValueError("Use finite positive time limits")
    gates = (args.target_time, args.expected_dt, args.expected_steps, args.max_co)
    is_transient = (
        any(v is not None for v in gates)
        or args.require_flow
        or args.solver == "pimpleFoam"
    )
    if any(
        v is not None and (not math.isfinite(v) or v <= 0)
        for v in (*gates, args.heartbeat, args.milestone_steps)
    ):
        raise ValueError("Expected finite positive controls")
    if is_transient and (args.fv_solution or args.solver == "simpleFoam"):
        raise ValueError("Separate steady and transient controls")
    if args.require_flow and not args.exit_file:
        raise ValueError("Require an exit record to check flow evidence")
    if (args.heartbeat or args.milestone_steps) and not args.events:
        raise ValueError("Choose a new --events path for progress records")
    initial_hash = None
    if args.fv_solution:
        if any(
            p and p.absolute() == args.fv_solution.absolute()
            for p in (args.log, args.exit_file, args.events)
        ):
            raise ValueError("Use a distinct fvSolution file")
        initial_hash = _limit_hash(args.fv_solution)
    end = time.monotonic() + args.timeout
    if args.exit_file:
        assert_safe_components(args.exit_file)
    code, result = watch_log(
        args.log,
        solver=args.solver,
        interval=args.interval,
        stall=args.stall,
        timeout=args.timeout,
        events=args.events,
        exit_file=args.exit_file,
        expected_dt=args.expected_dt,
        target_time=args.target_time,
        max_co=args.max_co,
        heartbeat=args.heartbeat,
        milestone_steps=args.milestone_steps,
    )
    result.update(log_path=str(args.log), stall_s=args.stall, timeout_s=args.timeout)
    if args.events:
        result["events_path"] = str(args.events)
    if args.max_co is not None:
        result["max_co"] = args.max_co
    if args.target_time is not None:
        result["target_time_s"] = args.target_time
    result["process_verified"] = False
    if args.exit_file:
        result["exit_path"] = str(args.exit_file)
        # End can precede the OS exit. Never give the host a second full timeout.
        while result.get("event") == "end_marker" and not args.exit_file.exists():
            left = end - time.monotonic()
            if left <= 0:
                break
            time.sleep(min(0.5, left))
        if args.exit_file.exists():
            try:
                p = result["process"] = _receipt(args.exit_file, args.log)
                if result.get("observed_log_sha256") != p["log_sha256"]:
                    raise ValueError("Observed bytes differ from the closed log")
                parsed_bytes = result.get("evidence", {}).get("bytes")
                if parsed_bytes is not None and args.log.stat().st_size != parsed_bytes:
                    raise ValueError("Final log changed after the monitor stopped")
                result["process_verified"] = (
                    p["solver_started"]
                    and p["exit_code"] == 0
                    and p["job_empty"]
                    and p["check_mesh_ok"]
                    and p["cells"] > 0
                    and p["reason"] == "completed"
                )
            except (OSError, ValueError, OverflowError, RecursionError) as exc:
                result["process_error"] = str(exc)[:160]
        else:
            result["process_error"] = "No exit record at closeout"
        if not result["process_verified"]:
            code = code or 2
    if args.fv_solution:
        from .watch_residuals import evaluate_controls

        try:
            if args.exit_file and not result["process_verified"]:
                raise ValueError(
                    "宿主退出状态或最终日志未通过核验，不能据此判定残差达标"
                )
            controls = evaluate_controls(result, args.fv_solution)
            if initial_hash != _limit_hash(args.fv_solution):
                raise ValueError("fvSolution changed during monitoring")
        except (OSError, ValueError) as exc:
            controls = {
                "status": "indeterminate",
                "reason": str(exc)[:180],
                "met": None,
                "convergence_verified": False,
            }
        result["residual_control"] = dict(
            controls, source=str(args.fv_solution), initial_sha256=initial_hash
        )
        if controls.get("met") is not True:
            code = code or 2
    if result.get("solver") == "pimpleFoam" or is_transient:
        from .transient_check import assess

        if result.get("process_verified") and "flow_check" in result.get("process", {}):
            result["flow_check"] = result["process"].pop("flow_check")
        verdict = result["transient_check"] = assess(
            result,
            expected_steps=args.expected_steps,
            expected_dt=args.expected_dt,
            target_time=args.target_time,
            max_co=args.max_co,
            require_flow=args.require_flow,
        )
        if verdict["status"] == "failed" or (
            args.require_flow and verdict["status"] != "passed"
        ):
            code = code or 2
    result["convergence_verified"] = False
    if result.get("event") != "end_marker":
        code = code or 2
    return code, result


def dispatch(args):
    from .terminal_report import report_paths, write_terminal_report

    if args.action == "verify-report":
        from .terminal_report import verify_terminal_report

        return 0, verify_terminal_report(
            args.report, expected_sha256=args.expected_sha256
        )
    if args.report:
        pair = report_paths(args.report)
        if any(p.exists() for p in pair):
            raise FileExistsError(
                "Existing report. Use its evidence or choose a new name."
            )
        if args.action == "watch-run" and any(
            p is not None and p.absolute() in pair
            for p in (args.log, args.exit_file, args.events, args.fv_solution)
        ):
            raise ValueError("Use separate report and monitoring paths")

    if args.action == "watch-run":
        code, result = monitor(args)
    else:
        from .mesh_block import run as run_batch

        if args.execute != bool(args.approve):
            raise ValueError("Execution requires --execute together with --approve")
        result = run_batch(
            "optimize",
            dictionary=args.dictionary.absolute(),
            project=args.project.absolute(),
            tool_json=args.tool_json,
            max_rounds=args.max_rounds,
            max_cells=args.max_cells,
            wall_seconds=args.wall_seconds,
            execute=args.execute,
            approve=args.approve,
        )
        if not args.execute:
            return (0 if result.get("status") == "preview" else 2), result
        code = 0 if result.get("status") == "passed" else 2
    if not args.report or not result.get("schema"):
        return code, result
    summary = write_terminal_report(result, args.report)
    if args.action == "watch-run":
        summary["process_verified"] = result["process_verified"]
        if "transient_check" in result:
            verdict = result["transient_check"]
            summary["transient_check"] = {
                k: verdict[k] for k in ("status", "missing", "failed")
            }
        if result.get("process_error"):
            summary["process_error"] = result["process_error"]
    return code, summary


def run(args):
    try:
        code, summary = dispatch(args)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RuntimeError,
        OverflowError,
    ) as exc:
        code, summary = 2, {"status": "error", "message": str(exc)[:220]}
    print(
        json.dumps(summary, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    )
    return code
