"""Wait once for external simulation evidence; detailed progress stays on disk."""

import csv
import hashlib
import json
import math
import os
import re
import stat
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace

from .path_safety import assert_safe_components
from .watch_native import NativeLog
from .watch_transient import TransientLog, pimple_header


def _positive(value):
    n = float(value)
    if not math.isfinite(n) or n <= 0:
        raise ValueError("Use a positive finite number")
    return n


def register(sub):
    parser = sub.add_parser(
        "watch",
        help="Watch one or more local logs, batch reports and numeric tables. Return one event.",
    )
    parser.add_argument(
        "--log",
        type=Path,
        action="append",
        help="OpenFOAM log for one run (repeatable)",
    )
    parser.add_argument(
        "--solver",
        choices=("auto", "simpleFoam", "pimpleFoam"),
        default="auto",
        help="Detect native solvers by Exec header or declare one for a headerless log",
    )
    parser.add_argument(
        "--exit-file",
        type=Path,
        help="Producer exit marker for a single log. Its contents are not read",
    )
    parser.add_argument(
        "--status-json",
        type=Path,
        action="append",
        help="Batch JSON with alive, done, plan and current_phase (repeatable)",
    )
    parser.add_argument(
        "--csv",
        type=Path,
        action="append",
        help="Headerless numeric table with increasing time (repeatable, same columns)",
    )
    parser.add_argument(
        "--until",
        choices=("all", "any"),
        default="all",
        help="Wait for all targets or the first one. Alerts always stop the wait",
    )
    parser.add_argument(
        "--target-time",
        type=_positive,
        metavar="S",
        help="Physical time target in seconds for logs and CSV tables",
    )
    parser.add_argument(
        "--target-done",
        type=int,
        metavar="N",
        help="Completion count target for each batch",
    )
    parser.add_argument(
        "--time-column", type=int, default=1, help="One-based CSV time column"
    )
    parser.add_argument(
        "--value-column",
        type=int,
        help="One-based CSV value column, arithmetic mean of all rows",
    )
    parser.add_argument(
        "--samples", type=int, help="Optional CSV sample-count notification"
    )
    parser.add_argument(
        "--max-co",
        type=_positive,
        help="Return for review above this explicit Courant limit",
    )
    parser.add_argument(
        "--expected-dt",
        type=_positive,
        metavar="S",
        help="Verify each pimpleFoam physical increment, in seconds",
    )
    parser.add_argument(
        "--heartbeat",
        type=_positive,
        metavar="S",
        help="Throttle --events and retain one local heartbeat per period",
    )
    parser.add_argument(
        "--milestone-steps",
        type=int,
        metavar="N",
        help="Write --events when crossing this many complete steps",
    )
    parser.add_argument(
        "--interval", type=_positive, default=5, help="Local check interval in seconds"
    )
    parser.add_argument(
        "--timeout", type=_positive, default=3600, help="Maximum wait in seconds"
    )
    parser.add_argument(
        "--stall",
        type=_positive,
        default=900,
        help="Report lack of measurable progress after this many seconds",
    )
    parser.add_argument(
        "--snapshot",
        action="store_true",
        help="Inspect once without inferring that the producer is live",
    )
    parser.add_argument(
        "--events",
        type=Path,
        help="New local JSONL file for progress changes; stdout still returns one event",
    )
    parser.add_argument(
        "--record",
        type=Path,
        help="New local JSON file for the final result and evidence locations",
    )


def _number(x):
    try:
        value = float(x)
    except (ValueError, TypeError, OverflowError):
        raise ValueError("Expected a finite measurement") from None
    if isinstance(x, bool) or not math.isfinite(value):
        raise ValueError("Expected a finite measurement")
    return value


def _tag(x):
    return str(x)[:64] if isinstance(x, (str, int)) else None


def _status(path):
    if path.stat().st_size > 16 * 1024**2:
        raise ValueError("Batch status exceeds 16 MiB")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or not isinstance(data.get("state", {}), dict):
        raise TypeError("Invalid batch state")
    state = data.get("state", {})
    done, plan, alive = data.get("done"), data.get("plan"), data.get("alive")
    if (
        type(done) is not int
        or not isinstance(plan, list)
        or not plan
        or not 0 <= done <= len(plan)
        or type(alive) is not bool
    ):
        raise ValueError("Expected a batch count, nonempty plan and alive flag")
    row = {
        "phase": _tag(data.get("current_phase") or state.get("phase")),
        "tag": _tag(state.get("tag")),
        "case": _tag(state.get("key")),
        "done": done,
        "total": len(plan),
        "reported_alive": alive,
    }
    if state.get("phase") and state["phase"] != row["phase"]:
        row["launcher_phase"] = _tag(state["phase"])
    for source, name in (
        (data, "time_s"),
        (data, "time"),
        (data, "recent_co"),
        (state, "end"),
        (data, "log_age"),
    ):
        if source.get(name) is not None:
            row[
                {"time": "observed_at", "recent_co": "co", "end": "end_s"}.get(
                    name, name
                )
            ] = _number(source[name])
    if "time_s" in row and row.get("end_s", 0) > 0:
        row["case_fraction"] = _number(row["time_s"] / row["end_s"])
    # Only infer a step for a consistent, fixed-dt producer declaration.
    if "time_s" in row and type(state.get("steps")) is int and state["steps"] > 0:
        row["steps_total"] = state["steps"]
        dt = _number(state["dt"]) if state.get("dt") is not None else 0
        if dt > 0 and math.isclose(
            dt * state["steps"], row.get("end_s", -1), rel_tol=1e-9
        ):
            step = _number(row["time_s"] / dt)
            if 0 <= step and math.isclose(step, round(step), abs_tol=1e-7, rel_tol=0):
                row["active_step"] = round(step)
    residuals = data.get("recent_residuals")
    if residuals is not None and not isinstance(residuals, dict):
        raise ValueError("Expected a residual object")
    if residuals:
        row["max_abs_residual"] = max(abs(_number(x)) for x in residuals.values())
        row["residual_source"] = "producer"
    phases = [
        data.get("current_phase"),
        state.get("phase"),
        data.get("status"),
        state.get("status"),
    ]
    bad = next(
        (
            v.strip().casefold()
            for v in phases
            if isinstance(v, str)
            and v.strip().casefold()
            in {
                "fail",
                "failed",
                "error",
                "cancelled",
                "canceled",
                "aborted",
                "failure",
                "fatal",
                "timeout",
                "timed_out",
                "killed",
                "crashed",
                "diverged",
                "out_of_memory",
                "stalled",
            }
        ),
        None,
    )
    if bad or any(
        item.get("issues")
        or item.get("error")
        or item.get("failed")
        or item.get("exit_code") not in (None, 0)
        for item in (data, state)
    ):
        if bad:
            row["failed_phase"] = bad
        row["reason"] = "producer_alert"
    elif done == len(plan):
        row["reason"] = "plan_count_reached"
    elif not alive:
        row["reason"] = "inactive_before_target"
    return {k: v for k, v in row.items() if v is not None}


class _Stream:
    """Track one generation. Never combine metrics across different log files."""

    def __init__(self, path, args, *, is_log):
        from .live_monitor import LogFollower

        self.path, self.args = path, args
        self.data = {}
        self.identity = None
        self.anchor = b""
        self.offset = 0
        self.partial = b""
        self.stream_hash = (
            hashlib.sha256() if is_log and getattr(args, "exit_file", None) else None
        )
        self.follow = (
            LogFollower(
                path,
                on_line=self.line,
                on_chunk=self.stream_hash.update if self.stream_hash else None,
            )
            if is_log
            else None
        )
        self.native = (
            NativeLog(self.data, getattr(args, "solver", "auto")) if is_log else None
        )
        if is_log and getattr(args, "solver", "auto") == "pimpleFoam":
            self.native = TransientLog(self.data, args)
        self.regressed = False
        self.end_seen = False
        self.restarted = False

    def line(self, line):
        line = line.strip()
        if not self.native.active and pimple_header(line):
            self.native = TransientLog(self.data, self.args, self.native.number)
        self.native.line(line)
        if line == "End":
            self.end_seen = True
            self.data["reason"] = "end_marker"
        elif self.native.active:
            return
        elif line.startswith("Time"):
            match = re.fullmatch(r"Time\s*=\s*([^\s]+?)\s*s?", line)
            if match:
                axis = _number(match[1])
                previous = self.data.get("time_s")
                if self.end_seen:
                    self.restarted = True
                if previous is not None and axis < previous:
                    self.regressed = True
                self.data.setdefault("first_time_s", axis)
                self.data["time_s"] = axis
                if axis != previous:
                    self.data["steps"] = self.data.get("steps", 0) + 1
                self.data.pop("reason", None)
        elif line.startswith("deltaT"):
            match = re.fullmatch(r"deltaT\s*=\s*([^\s]+?)\s*s?", line)
            if match:
                self.data["delta_t_s"] = _number(match[1])
        elif line.startswith("Courant Number"):
            found = re.search(r"\bmax:\s*(\S+)", line)
            if found:
                co = _number(found[1])
                self.data["co"] = co
                self.data["peak_co"] = max(co, self.data.get("peak_co", co))

    def csv_data(self, f):
        f.seek(self.offset)
        # Bound each pass by the observed end even when the writer is faster.
        end = os.fstat(f.fileno()).st_size
        while chunk := f.read(min(65536, end - f.tell())):
            lines = (self.partial + chunk).split(b"\n")
            self.partial = lines.pop()
            if len(self.partial) > 65536:
                raise ValueError("Oversized CSV row")
            for raw in lines:
                if not raw.strip() or raw.lstrip().startswith(b"#"):
                    continue
                cells = next(csv.reader([raw.decode("utf-8-sig")], strict=True))
                axis = _number(cells[self.args.time_column - 1])
                value = _number(cells[self.args.value_column - 1])
                if self.data and axis <= self.data["time_s"]:
                    raise ValueError(
                        "Non-increasing sample time. Check restart or duplicate rows"
                    )
                n = self.data.get("samples", 0) + 1
                mean = self.data.get("mean", 0.0)
                self.data.setdefault("first_time_s", axis)
                self.data.update(
                    time_s=axis,
                    last=value,
                    samples=n,
                    value_column=self.args.value_column,
                    mean=_number(mean + (value - mean) / n),
                )
        self.offset = f.tell()

    def poll(self, *, finished=False):
        catching_up = False
        with self.path.open("rb") as f:
            info = os.fstat(f.fileno())
            identity = (info.st_dev, info.st_ino)
            f.seek(self.offset - len(self.anchor))
            if (
                self.identity is not None
                and self.identity != identity
                or info.st_size < self.offset
                or f.read(len(self.anchor)) != self.anchor
            ):
                if isinstance(self.native, TransientLog):
                    row = self.native.summary(self.offset)
                    row.update(reason="input_replaced", log_complete=False)
                    if "dt_verified" in row:
                        row["dt_verified"] = False
                    if self.stream_hash:
                        row["observed_log_sha256"] = self.stream_hash.hexdigest()
                    return row
                return {"reason": "input_replaced"}
            self.identity = identity
            if self.follow is None:
                self.csv_data(f)
                if self.args.snapshot and self.partial.strip():
                    self.data["partial_row_pending"] = True
                    self.data["reason"] = "incomplete_row"
            else:
                self.follow.poll()
                self.offset = self.follow.offset
                if self.args.snapshot or finished:
                    while self.offset < info.st_size:
                        self.follow.poll()
                        if self.follow.offset <= self.offset:
                            raise OSError("Cannot finish reading the log")
                        self.offset = self.follow.offset
                    self.follow.finish()
                    if self.follow.pending_line.strip() == "End":
                        self.line("End")
                    elif self.follow.pending_line.strip() and isinstance(
                        self.native, TransientLog
                    ):
                        self.native.tail(self.follow.pending_line.strip())
                if self.restarted:
                    self.data.update(reason="input_restarted")
                elif self.regressed:
                    self.data.update(reason="time_regressed")
                if not self.native.active and self.follow.latest():
                    self.data["max_abs_residual"] = max(
                        abs(v) for v in self.follow.latest().values()
                    )
                if self.offset < info.st_size and not (
                    self.follow.fatal
                    or self.regressed
                    or self.restarted
                    or self.native.failure
                ):
                    catching_up = True
            f.seek(max(0, self.offset - 4096))
            self.anchor = f.read(min(4096, self.offset))
        row = (
            self.native.summary(self.offset)
            if self.native and self.native.active
            else dict(self.data)
        )
        if self.stream_hash:
            row["observed_log_sha256"] = self.stream_hash.hexdigest()
        if self.follow and self.follow.fatal:
            row.update(reason="fatal", diagnostic=self.follow.fatal)
            if "log_complete" in row:
                row["log_complete"] = False
                if "dt_verified" in row:
                    row["dt_verified"] = False
        if catching_up:
            row["catching_up"] = True
        return row


_TARGETS = {
    "end_marker",
    "plan_count_reached",
    "sample_target",
    "time_target",
    "batch_target",
}
_WAITING = {
    "watching",
    "awaiting_input",
    "pending_update",
    "catching_up",
    "awaiting_exit",
}
_FAULTS = (
    ValueError,
    OSError,
    IndexError,
    TypeError,
    OverflowError,
    RecursionError,
    csv.Error,
)


def _local(path):
    if str(path).startswith(("//", "\\\\")):
        raise ValueError("Choose a local file")
    path = Path(os.path.abspath(path))
    if os.name == "nt":
        from ctypes import windll

        if (
            path.drive.startswith("\\\\")
            or path.is_reserved()
            or any(":" in part or part.endswith((" ", ".")) for part in path.parts[1:])
            or windll.kernel32.GetDriveTypeW(path.anchor) == 4
        ):
            raise ValueError("Choose a local file")
    assert_safe_components(path)
    return path


def _inputs(args):
    paths = []
    for kind in ("log", "csv", "status_json"):
        values = getattr(args, kind)
        if values:
            for path in values if isinstance(values, list) else [values]:
                paths.append((kind, _local(path)))
    if not 1 <= len(paths) <= 32:
        raise ValueError("Choose 1 to 32 inputs with --log, --csv or --status-json")
    unique = {p for _, p in paths}
    if len(unique) != len(paths):
        raise ValueError("Each input must be distinct")
    if (marker := getattr(args, "exit_file", None)) is not None:
        marker = _local(marker)
        if len(paths) != 1 or not args.log or marker in unique:
            raise ValueError("--exit-file requires a single distinct log")
        unique.add(marker)
    for output in (args.events, getattr(args, "record", None)):
        if output is not None:
            path = _local(output)
            if path in unique or path.exists() or not path.parent.is_dir():
                raise ValueError(
                    "Choose distinct new output files in existing directories"
                )
            unique.add(path)
    solver = getattr(args, "solver", "auto")
    if solver not in ("auto", "simpleFoam", "pimpleFoam") or (
        solver != "auto" and not args.log
    ):
        raise ValueError("Use a supported --solver only with --log")
    if getattr(args, "expected_dt", None) is not None and (
        not args.log or solver == "simpleFoam"
    ):
        raise ValueError("--expected-dt requires a pimpleFoam log")
    milestones = getattr(args, "milestone_steps", None)
    if milestones is not None and (
        type(milestones) is not int or milestones < 1 or not args.log
    ):
        raise ValueError("--milestone-steps requires a positive count and a log")
    for name in ("expected_dt", "max_co", "target_time", "heartbeat"):
        value = getattr(args, name, None)
        if value is not None:
            if type(value) not in (float, int):
                raise ValueError("Expected a positive number")
            _positive(value)
    if args.csv:
        if (
            not args.value_column
            or args.time_column < 1
            or args.value_column < 1
            or args.time_column == args.value_column
            or (args.samples is not None and args.samples < 1)
        ):
            raise ValueError(
                "Use distinct positive time/value columns and a positive sample target"
            )
    elif args.value_column is not None or args.samples is not None:
        raise ValueError("Table columns and sample counts require --csv")
    if args.max_co and not (args.log or args.status_json):
        raise ValueError("--max-co requires a log or batch status")
    if args.target_time and not (args.log or args.csv):
        raise ValueError("--target-time requires a log or CSV")
    if args.target_done is not None and (args.target_done < 1 or not args.status_json):
        raise ValueError("--target-done requires a positive count and batch status")
    for duration in (args.interval, args.timeout, args.stall):
        _positive(duration)
    if args.interval < 0.05:
        raise ValueError("Minimum check interval is 0.05 seconds")
    return paths


def _event(kind, row, args):
    reason = row.pop("reason", None)
    if reason and reason not in _TARGETS:
        return reason
    if args.max_co and row.get("peak_co", row.get("co", -math.inf)) > args.max_co:
        return "courant_limit"
    if row.get("catching_up"):
        return "catching_up"
    if kind == "log" and row.get("solver") == "pimpleFoam":
        # A time label alone never closes a transient solve.
        return reason or "watching"
    if (
        kind == "log"
        and getattr(args, "expected_dt", None) is not None
        and ("steps" in row or reason)
    ):
        raise ValueError("--expected-dt requires a pimpleFoam log")
    if kind == "status_json" and args.target_done is not None and "done" in row:
        if args.target_done > row["total"]:
            raise ValueError("Batch target exceeds the plan")
        if row["done"] >= args.target_done:
            return "batch_target"
    if kind != "status_json" and args.target_time:
        if row.get("axis") == "iteration":
            raise ValueError("--target-time cannot be used with steady iterations")
        axis = row.get("time_s")
        if axis is None or (
            axis < args.target_time
            and not math.isclose(axis, args.target_time, rel_tol=1e-12)
        ):
            return "end_before_target" if reason == "end_marker" else "watching"
        if kind != "csv" or args.samples is None:
            return "time_target"
    if kind == "csv" and args.samples and row.get("samples", 0) >= args.samples:
        return "sample_target"
    return reason or "watching"


class _Source:
    """A separate file generation, progress clock and terminal reason per source."""

    def __init__(self, kind, path, args, index, start):
        self.kind, self.path, self.args = kind, path, args
        self.label = {"id": index, "kind": kind, "source": path.name}
        self.stream = (
            None if kind == "status_json" else _Stream(path, args, is_log=kind == "log")
        )
        self.changed = start
        self.malformed = 0
        self.last = None
        self.previous_event = None
        self.emitted = None
        self.last_emit_s = None
        self.bucket = 0
        self.seen = False
        self.stamp = self.cached = None

    def _read(self, *, finished=False):
        info = _local(self.path).stat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Expected a regular input file")
        if self.stream:
            row = self.stream.poll(finished=finished)
            if self.kind == "log":
                row["end_seen"] = bool(self.stream.end_seen)
            return row
        stamp = (
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )
        if self.stamp != stamp:
            self.cached = _status(self.path)
            self.stamp = stamp
        return self.cached.copy()

    def poll(self, clock, *, finished=False):
        try:
            row = self._read(finished=finished)
            self.seen = True
            self.malformed = 0
            event = _event(self.kind, row, self.args)
            # Ignore producer timestamps, heartbeats, residual fluctuations and
            # repeated time lines. A different file can never reset this clock.
            position = tuple(
                row.get(k) for k in ("phase", "tag", "case", "done", "samples")
            ) + (row.get("last_iteration", row.get("time_s")),)
            if (
                self.kind == "status_json"
                and self.last
                and event in _TARGETS | _WAITING
            ):
                old_time = self.last[-1]
                if row["done"] < self.last[3] or (
                    self.last[:4] == position[:4]
                    and old_time is not None
                    and row.get("time_s", old_time) < old_time
                ):
                    event = "batch_regressed"
            if position != self.last:
                self.last, self.changed = position, clock()
                self.previous_event = None
        except FileNotFoundError:
            event = "input_lost" if self.seen else "awaiting_input"
            if self.args.snapshot and not finished:
                event = "input_missing"
            row = {"phase": "awaiting_input"}
            if self.kind == "log":
                row["end_seen"] = False
        except (json.JSONDecodeError, UnicodeDecodeError):
            if self.kind != "status_json":
                raise
            self.malformed += 1
            row = {"phase": "pending_update"}
            event = (
                "invalid_status"
                if self.args.snapshot or self.malformed >= 3
                else "pending_update"
            )
        return dict(self.label, event=event, **row)


def _outcome(rows, args, expired):
    # Evaluate *all* files before returning. A target never masks another file's failure.
    events = [row["event"] for row in rows]
    for error in ("fatal", "producer_alert", "courant_limit", "invalid"):
        if error in events:
            return (2 if error == "invalid" else 1), error
    for event in events:
        if event not in _TARGETS | _WAITING | {"snapshot", "no_progress", "timeout"}:
            return 1, event
    if "no_progress" in events:
        return 3, "no_progress"
    if args.snapshot:
        return 0, "snapshot"
    complete = [event in _TARGETS for event in events]
    if all(complete):
        return 0, "targets_reached"
    if (
        args.until == "any"
        and any(complete)
        and "pending_update" not in events
        and not any(row.get("catching_up") for row in rows)
    ):
        return 0, "target_reached"
    if expired:
        return 3, "timeout"
    return None


def observe(args, events=None, *, clock=time.monotonic, sleep=time.sleep):
    return _observe(args, _inputs(args), events, clock, sleep)


def _ledger_entry(src, row, outcome, waited):
    heartbeat = getattr(src.args, "heartbeat", None)
    interval = getattr(src.args, "milestone_steps", None)
    label = row["event"]
    waiting = label in _WAITING
    if not outcome and waiting and (heartbeat or interval):
        bucket = (
            row.get("completed_steps", row.get("steps", 0)) // interval
            if interval
            else 0
        )
        if bucket > src.bucket:
            label = "milestone"
        elif src.emitted != label:
            label = "progress"
        elif heartbeat and waited - src.last_emit_s >= heartbeat:
            label = "heartbeat"
        else:
            return None
        src.bucket = bucket
    elif not outcome and label == src.previous_event:
        return None
    elif waiting:
        label = "progress"
    src.previous_event = src.emitted = row["event"]
    src.last_emit_s = waited
    entry = dict(row, after_s=waited, event=label)
    if not outcome and waiting and row.get("axis") in ("iteration", "physical_time"):
        for key in (
            "residuals",
            "continuity",
            "evidence",
            "observed_log_sha256",
            "last_complete_step",
        ):
            entry.pop(key, None)
    return entry


def _observe(args, inputs, events, clock, sleep):
    if events is None and (
        getattr(args, "heartbeat", None) or getattr(args, "milestone_steps", None)
    ):
        raise ValueError("Heartbeat and milestones require --events")
    exit_file = getattr(args, "exit_file", None)
    start = clock()
    sources = [
        _Source(kind, path, args, i, start) for i, (kind, path) in enumerate(inputs, 1)
    ]
    checks = 0
    while True:
        checks += 1
        rows = []
        for src in sources:
            try:
                row = src.poll(clock)
                wait_exit = (
                    row["event"] == "end_marker"
                    and row.get("solver") == "pimpleFoam"
                    and not args.snapshot
                )
                if exit_file and (
                    row["event"] in _WAITING | {"input_missing"} or wait_exit
                ):
                    marker = _local(exit_file)
                    if marker.exists():
                        if not marker.is_file():
                            raise ValueError("Expected a regular exit marker")
                        # The launcher closes the log before creating the marker.
                        # Drain any last write, including an unterminated final line.
                        row = src.poll(clock, finished=True)
                        if row["event"] in _WAITING:
                            if row["event"] == "awaiting_input":
                                row["phase"] = "missing_log"
                            row.update(event="exited_without_end", end_seen=False)
                    elif wait_exit:
                        row["event"] = "awaiting_exit"
                rows.append(row)
            except _FAULTS as exc:
                rows.append(dict(src.label, event="invalid", message=str(exc)[:180]))
        now = clock()
        expired = now - start >= args.timeout
        delays = [args.interval, args.timeout - (now - start)]
        for src, row in zip(sources, rows):
            if row["event"] in _WAITING:
                idle = now - src.changed
                delays.append(args.stall - idle)
                if args.snapshot:
                    row["event"] = "snapshot"
                elif idle >= args.stall:
                    row.update(event="no_progress", idle_s=round(idle, 3))
                elif expired and row["event"] == "pending_update":
                    row["event"] = "invalid_status"
                elif expired:
                    row["event"] = "timeout"
        outcome = _outcome(rows, args, expired)
        waited = round(now - start, 3)
        if events:
            for src, row in zip(sources, rows):
                if entry := _ledger_entry(src, row, outcome, waited):
                    events.write(
                        json.dumps(
                            entry,
                            ensure_ascii=False,
                            allow_nan=False,
                            separators=(",", ":"),
                        )
                        + "\n"
                    )
            events.flush()
        if outcome:
            code, reason = outcome
            result = {
                "schema": "navifield.watch/1",
                "checks": checks,
                "waited_s": waited,
                "solver_started": False,
                "convergence_verified": False,
            }
            if len(rows) == 1:
                row = rows[0]
                del row["id"], row["kind"]
                result.update(row)
            else:
                result.update(schema="navifield.watch.batch/1", event=reason, rows=rows)
            return code, result
        sleep(max(0.0, min(delays)))


def _collect(args):
    try:
        inputs = _inputs(args)
        if not args.events and (
            getattr(args, "heartbeat", None) or getattr(args, "milestone_steps", None)
        ):
            raise ValueError("Heartbeat and milestones require --events")
        with ExitStack() as stack:

            def create(path):
                if path is not None:
                    return stack.enter_context(_local(path).open("x", encoding="utf-8"))

            record = create(getattr(args, "record", None))
            events = create(args.events)
            code, result = _observe(args, inputs, events, time.monotonic, time.sleep)
            if record:
                json.dump(
                    result,
                    record,
                    ensure_ascii=False,
                    allow_nan=False,
                    separators=(",", ":"),
                )
                record.write("\n")
    except _FAULTS as exc:
        code, result = (
            2,
            {
                "schema": "navifield.watch/1",
                "event": "invalid",
                "message": str(exc)[:180],
                "solver_started": False,
                "convergence_verified": False,
            },
        )
    return code, result


def watch_log(
    path,
    *,
    solver="auto",
    interval=5.0,
    timeout=3600.0,
    stall=900.0,
    record=None,
    events=None,
    snapshot=False,
    exit_file=None,
    target_time=None,
    max_co=None,
    expected_dt=None,
    heartbeat=None,
    milestone_steps=None,
) -> tuple[int, dict]:
    """Wait once without stdout, solver startup or process control."""
    args = SimpleNamespace(
        log=Path(path),
        solver=solver,
        interval=interval,
        timeout=timeout,
        stall=stall,
        record=Path(record) if record is not None else None,
        events=Path(events) if events is not None else None,
        snapshot=snapshot,
        exit_file=Path(exit_file) if exit_file is not None else None,
        csv=None,
        status_json=None,
        value_column=None,
        samples=None,
        max_co=max_co,
        target_time=target_time,
        expected_dt=expected_dt,
        heartbeat=heartbeat,
        milestone_steps=milestone_steps,
        target_done=None,
        until="all",
    )
    return _collect(args)


def run(args):
    code, result = _collect(args)
    print(
        json.dumps(
            result,
            ensure_ascii=sys.stdout.encoding != "utf-8",
            separators=(",", ":"),
            allow_nan=False,
        )
    )
    return code
