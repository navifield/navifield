"""Bounded per-step observations for the native pimpleFoam log protocol."""

import math
import re
from decimal import Decimal

from .foam_readers import ResidualParser
from .watch_native import _CONTINUITY, _EXEC, _TIMING, NativeLog, _finite

_TIME = re.compile(r"Time\s*=\s*(\S+?)\s*s?")
_START = re.compile(r"Create (?:dynamic )?mesh for time\s*=\s*(\S+?)\s*s?")
_DT = re.compile(r"deltaT\s*=\s*(\S+?)\s*s?")
_CO = re.compile(r"Courant Number\s+mean:\s*(\S+)\s+max:\s*(\S+)")
_OUTER = re.compile(r"PIMPLE:\s*iteration\s+(\d+)\b", re.IGNORECASE)
_CRASH = re.compile(
    r"\b(?:SIGSEGV|SIGABRT|EXCEPTION_ACCESS_VIOLATION|bad_alloc)\b"
    r"|access violation|stack overflow|aborted \(core dumped\)|out of memory"
    r"|^\s*SIGFPE\b(?!\s*:\s*Floating point exception trapping enabled)|^FOAM exiting\b",
    re.IGNORECASE,
)


def _matches(actual, expected, scale):
    # Allow display/float roundoff, never a substantial fraction of a step.
    tolerance = min(abs(scale) * 1e-3, max(16 * math.ulp(expected), abs(scale) * 1e-8))
    return abs(actual - expected) <= tolerance


def pimple_header(line):
    match = _EXEC.match(line)
    return bool(
        match
        and re.split(r"[\\/]", match[1] or match[2])[-1].lower()
        in {"pimplefoam", "pimplefoam.exe"}
    )


class TransientLog(NativeLog):
    """Handle both Courant-before-Time and Courant-within-step log layouts."""

    def __init__(self, data, args, number=0):
        super().__init__(data, "pimpleFoam")
        self.active = True
        self.number = number
        self.failure = (
            "input_restarted" if "steps" in data or "reason" in data else None
        )
        self.target = args.target_time
        self.expected = getattr(args, "expected_dt", None)
        self.required = {"Ux", "Uy", "Uz", "p"}
        self.pending = {}
        self.in_step = False
        self.nonconverged = False
        self.previous = None
        self.last_complete = None
        data.update(steps=0, completed_steps=0, pimple_nonconverged_steps=0)
        for key, value in (
            ("expected_dt_s", self.expected),
            ("target_time_s", self.target),
            ("max_co", args.max_co),
        ):
            if value is not None:
                data[key] = value

    def _fail(self, event, diagnostic):
        self.failure = event
        self.data["diagnostic"] = diagnostic
        self.evidence["failure_line"] = self.number

    def _step(self, value):
        data = self.data
        if self.in_step:
            self._fail("incomplete_log", "New time before preceding step timing")
            return
        if value < 0 or (self.previous is not None and value <= self.previous):
            self._fail("time_regressed", "Expected a strictly increasing physical time")
            return
        for key in (
            "continuity",
            "max_abs_residual",
            "co",
            "delta_t_s",
            "outer_iterations",
        ):
            data.pop(key, None)
        self.evidence.pop("continuity_line", None)
        self.evidence.setdefault("first_time_line", self.number)
        self.evidence["last_time_line"] = self.number
        data.setdefault("first_time_s", value)
        data.update(time_s=value, steps=data["steps"] + 1, residuals={}, **self.pending)
        self.pending.clear()
        self.in_step = True
        self.nonconverged = False
        # Constant-step v2606 logs commonly omit deltaT. Subtract decimal labels.
        self.measured = None
        if self.previous is not None:
            self.measured = float(Decimal(str(value)) - Decimal(str(self.previous)))
            data.setdefault("delta_t_s", self.measured)
        self.previous = value

    def _time_check(self):
        data = self.data
        dt = data.get("delta_t_s")
        if dt is None:
            self._alert("missing_step_size")
            if self.expected:
                self._fail(
                    "time_step_unverified", "No measured or reported first step size"
                )
            return
        if data["steps"] == 1:
            data["first_delta_t_s"] = dt
        data["min_delta_t_s"] = min(dt, data.get("min_delta_t_s", dt))
        data["max_delta_t_s"] = max(dt, data.get("max_delta_t_s", dt))
        if self.expected and (
            not _matches(dt, self.expected, self.expected)
            or self.measured is not None
            and not _matches(self.measured, self.expected, self.expected)
        ):
            self._fail(
                "time_step_mismatch",
                "Physical increment disagrees with expected step size",
            )

    def _residual(self, match):
        name, first, last, count = match.groups()
        initial, final = _finite(first), _finite(last)
        if min(initial, final) < 0:
            raise ValueError
        if name == "omega":
            self.required.update(("k", "omega"))
        rows = self.data["residuals"]
        if len(name) > 64 or (name not in rows and len(rows) >= 24):
            self._alert("residuals_truncated")
            return
        previous = rows.get(name, {})
        # Multiple pressure corrections and outer sweeps are normal for PIMPLE.
        rows[name] = {
            "initial": initial,
            "final": final,
            "iterations": int(count),
            "solves": previous.get("solves", 0) + 1,
            "max_initial": max(initial, previous.get("max_initial", initial)),
        }
        self.data["max_abs_residual"] = max(
            initial, self.data.get("max_abs_residual", 0)
        )

    def _finish(self, match):
        data = self.data
        cpu = _finite(match[1])
        wall = _finite(match[2]) if match[2] is not None else None
        if cpu < data.get("execution_s", 0) or (
            wall is not None and wall < data.get("clock_s", 0)
        ):
            self._fail("time_regressed", "Solver timing decreased")
            return
        self.evidence["timing_line"] = self.number
        data.update(timing_time_s=data["time_s"], execution_s=cpu)
        if wall is not None:
            data["clock_s"] = wall
        else:
            data.pop("clock_s", None)
        self._time_check()
        if self.failure:
            return
        missing = sorted(self.required.difference(data["residuals"]))
        if missing:
            data["missing_equations"] = missing
        if missing or "continuity" not in data or "co" not in data or wall is None:
            self._fail(
                "incomplete_log",
                "Step lacks equations, continuity, Courant number or clock",
            )
            return
        if data["steps"] == 1:
            data["first_co"] = data["co"]
        data.update(
            last_complete_time_s=data["time_s"],
            completed_steps=data["completed_steps"] + 1,
        )
        self.last_complete = {
            key: data[key]
            for key in (
                "time_s",
                "co",
                "delta_t_s",
                "residuals",
                "continuity",
                "clock_s",
                "execution_s",
            )
            if key in data
        }
        self.in_step = False

    def line(self, line):
        self.number += 1
        if self.failure:
            return
        try:
            self._parse(line)
        except (ValueError, OverflowError):
            self._fail("fatal", "Invalid or non-finite transient measurement")

    def tail(self, line):
        """A final unterminated diagnostic must not be hidden behind an End."""
        if self.failure:
            return
        if _CRASH.search(line):
            self.number += 1
            self._fail("fatal", "Native solver crash marker")
        elif "end_line" in self.evidence:
            self.number += 1
            self._fail("incomplete_log", "Unterminated content after End")

    def _parse(self, line):
        data = self.data
        if _EXEC.match(line):
            if data["steps"]:
                self._fail("input_restarted", "New solver invocation in the same log")
            elif not pimple_header(line):
                self._fail("invalid", "The solver disagrees with the Exec header")
            return
        if _CRASH.search(line) or "FOAM FATAL" in line or "Segmentation fault" in line:
            self._fail("fatal", "Native solver crash marker")
            return
        if line == "End":
            if "end_line" in self.evidence:
                self._fail("input_restarted", "Repeated End")
            self.evidence["end_line"] = self.number
            return
        if "end_line" in self.evidence and (
            line.startswith(("Courant Number", "ExecutionTime", "PIMPLE:", "deltaT"))
            or _TIME.fullmatch(line)
        ):
            self._fail("input_restarted", "Solver data after End")
            return
        if match := _START.fullmatch(line):
            if self.previous is not None:
                self._fail("input_restarted", "Repeated initial time")
                return
            self.previous = data["start_time_s"] = _finite(match[1])
            self.evidence["start_time_line"] = self.number
        elif line.startswith("Selecting RAS turbulence model kOmega"):
            self.required.update(("k", "omega"))
        elif match := _TIME.fullmatch(line):
            self._step(_finite(match[1]))
        elif line.startswith("Time") and re.match(r"Time\s*=", line):
            self._fail("incomplete_log", "Malformed time label")
        elif match := _CO.match(line):
            mean, co = _finite(match[1]), _finite(match[2])
            if min(mean, co) < 0:
                raise ValueError
            (data if self.in_step else self.pending)["co"] = co
            if co > data.get("peak_co", -1):
                data["peak_co"] = co
                self.evidence["peak_co_line"] = self.number
        elif match := _DT.fullmatch(line):
            dt = _finite(match[1])
            if dt <= 0:
                raise ValueError
            (data if self.in_step else self.pending)["delta_t_s"] = dt
        elif "FOAM Warning" in line:
            self._alert(
                "allow_system_operations"
                if "allowSystemOperations" in line
                else "foam_warning"
            )
        elif line.startswith("bounding "):
            self._alert("bounding")
        elif "PIMPLE" in line and (
            "not converged" in line or "did not converge" in line
        ):
            self._alert("pimple_nonconvergence")
            if not self.nonconverged:
                data["pimple_nonconverged_steps"] += 1
                self.nonconverged = True
        elif match := _OUTER.match(line):
            data["outer_iterations"] = max(
                data.get("outer_iterations", 0), int(match[1])
            )
        elif match := ResidualParser._solve.search(line):
            if self.in_step:
                self._residual(match)
            elif data["steps"]:
                self._fail("incomplete_log", "Equation outside a physical step")
        elif match := _CONTINUITY.fullmatch(line):
            if self.in_step:
                data["continuity"] = {
                    "sum_local": _finite(match[1]),
                    "global": _finite(match[2]),
                    "cumulative": _finite(match[3]),
                }
                self.evidence["continuity_line"] = self.number
            elif data["steps"]:
                self._fail("incomplete_log", "Continuity outside a physical step")
        elif match := _TIMING.fullmatch(line):
            if self.in_step:
                self._finish(match)
            elif data["steps"]:
                self._fail("incomplete_log", "Timing outside a physical step")
        elif "time step continuity errors" in line and re.search(
            r"=\s*[+-]?(?:nan|inf)", line, re.IGNORECASE
        ):
            self._fail("fatal", "Non-finite continuity error")

    def summary(self, offset):
        row = dict(
            self.data,
            axis="physical_time",
            solver="pimpleFoam",
            evidence=dict(self.evidence, bytes=offset),
            alerts=self.alerts.copy(),
        )
        ended = "end_line" in self.evidence
        row["log_complete"] = (
            ended
            and not self.failure
            and not self.pending
            and row["steps"] == row["completed_steps"] > 0
            and "residuals_truncated" not in self.alerts
        )
        if self.expected:
            row["dt_verified"] = row["log_complete"]
        if self.in_step and self.last_complete is not None:
            row["last_complete_step"] = self.last_complete
        if self.target:
            last = row.get("last_complete_time_s")
            scale = row.get("min_delta_t_s", self.target * 1e-4)
            row["target_reached"] = last is not None and (
                last >= self.target or _matches(last, self.target, scale)
            )
        if self.failure:
            row["reason"] = self.failure
        elif ended and not row["log_complete"]:
            row["reason"] = "incomplete_log"
        elif ended and row.get("target_reached") is False:
            row["reason"] = "end_before_target"
        return row
