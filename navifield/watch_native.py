"""Bounded per-iteration observations for a single native simpleFoam log."""

import math
import re

from .foam_readers import ResidualParser

_EXEC = re.compile(r'^Exec\s*:\s*(?:"([^"]+)"|(\S+))', re.IGNORECASE)
_TIME = re.compile(r"^Time\s*=\s*(\S+)$")
_CONTINUITY = re.compile(
    r"time step continuity errors\s*:\s*sum local\s*=\s*([^,]+),"
    r"\s*global\s*=\s*([^,]+),\s*cumulative\s*=\s*(\S+)"
)
_TIMING = re.compile(r"ExecutionTime\s*=\s*(\S+)\s+s(?:\s+ClockTime\s*=\s*(\S+)\s+s)?")
_REPORTED = re.compile(r"SIMPLE solution converged in (\d+) iterations?\.?")


def _finite(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite solver measurement")
    return number


class NativeLog:
    """Use the existing follower's complete lines. Never guess from integer time."""

    def __init__(self, data, solver):
        self.data = data
        self.number = 0
        self.evidence = {}
        self.alerts = []
        self.failure = None
        self.active = solver == "simpleFoam"

    def _alert(self, name):
        if name not in self.alerts:
            self.alerts.append(name)
            self.evidence[name + "_line"] = self.number

    def _step(self, value):
        if value < 0 or not value.is_integer():
            raise ValueError("Expected an integer iteration for simpleFoam")
        n = int(value)
        data = self.data
        previous = data.get("last_iteration")
        if previous is not None and n < previous:
            self.failure = "time_regressed"
        elif n == previous:
            self._alert("duplicate_iteration")
            data["residuals"] = {}
            for key in ("continuity", "max_abs_residual", "timing_iteration"):
                data.pop(key, None)
            self.evidence.pop("continuity_line", None)
        else:
            if previous is not None and n > previous + 1:
                self._alert("iteration_gap")
            self.evidence.setdefault("first_iteration_line", self.number)
            self.evidence["last_iteration_line"] = self.number
            data.setdefault("first_iteration", n)
            data.update(last_iteration=n, steps=data.get("steps", 0) + 1, residuals={})
            # An interrupted step must never inherit previous equation results.
            for key in ("continuity", "max_abs_residual"):
                data.pop(key, None)
            self.evidence.pop("continuity_line", None)

    def _residual(self, match):
        name, first, final, count = match.groups()
        residuals = self.data["residuals"]
        initial, final = _finite(first), _finite(final)
        if min(initial, final) < 0:
            raise ValueError("Negative residual")
        if len(name) > 64 or (name not in residuals and len(residuals) >= 24):
            self._alert("residuals_truncated")
            return
        if name in residuals:
            self._alert("repeated_equation")
        residuals[name] = {"initial": initial, "final": final, "iterations": int(count)}
        self.data["max_abs_residual"] = max(v["initial"] for v in residuals.values())

    def line(self, line):
        self.number += 1
        data = self.data
        if header := _EXEC.match(line):
            exe = re.split(r"[\\/]", header[1] or header[2])[-1].lower()
            simple = exe in {"simplefoam", "simplefoam.exe"}
            if (simple or self.active) and (
                "steps" in data or "end_line" in self.evidence
            ):
                self.failure = "input_restarted"
            elif self.active and not simple:
                raise ValueError("The solver disagrees with the Exec header")
            self.active |= simple
        if not self.active or self.failure:
            return
        if (
            "FOAM FATAL" in line
            or "Segmentation fault" in line
            or "job aborted" in line
        ):
            self.evidence.setdefault("fatal_line", self.number)
        if line == "End":
            self.evidence["end_line"] = self.number
            if "steps" not in data:
                self.failure = "incomplete_log"
            if "reported_converged_iteration" not in data:
                self._alert("no_convergence_marker")
        elif "FOAM Warning" in line:
            self._alert(
                "allow_system_operations"
                if "allowSystemOperations" in line
                else "foam_warning"
            )
        elif line.startswith("bounding "):
            self._alert("bounding")
        elif line.startswith("SIMPLE solution did not converge"):
            self.failure = "reported_nonconvergence"
        elif match := _REPORTED.fullmatch(line):
            self.evidence["convergence_line"] = self.number
            data["reported_converged_iteration"] = int(match[1])
            if int(match[1]) != data.get("last_iteration"):
                self._alert("convergence_iteration_mismatch")
        elif match := _TIME.fullmatch(line):
            if "end_line" in self.evidence:
                self.failure = "input_restarted"
            else:
                self._step(_finite(match[1]))
        elif "last_iteration" in data:
            try:
                if match := ResidualParser._solve.search(line):
                    self._residual(match)
                elif match := _CONTINUITY.fullmatch(line):
                    data["continuity"] = {
                        "sum_local": _finite(match[1]),
                        "global": _finite(match[2]),
                        "cumulative": _finite(match[3]),
                    }
                    self.evidence["continuity_line"] = self.number
                elif match := _TIMING.fullmatch(line):
                    clock_s = _finite(match[2]) if match[2] is not None else None
                    execution_s = _finite(match[1])
                    if execution_s < 0 or (clock_s is not None and clock_s < 0):
                        raise ValueError("Negative solver timing")
                    data.update(
                        execution_s=execution_s,
                        timing_iteration=data["last_iteration"],
                    )
                    if clock_s is not None:
                        data["clock_s"] = clock_s
                    else:
                        data.pop("clock_s", None)
                    self.evidence["timing_line"] = self.number
            except (ValueError, OverflowError):
                self.failure = "fatal"
                data["diagnostic"] = "invalid or non-finite solver measurement"
                self.evidence["fatal_line"] = self.number

    def summary(self, offset):
        row = dict(
            self.data,
            axis="iteration",
            solver="simpleFoam",
            evidence=dict(self.evidence, bytes=offset),
            alerts=self.alerts.copy(),
        )
        if self.failure:
            row["reason"] = self.failure
        return row
