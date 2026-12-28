"""Check native transient evidence, keeping the host and the engineering verdict separate."""

import math
import re


def _finite(n):
    return type(n) in (int, float) and math.isfinite(n)


def host_flow(flow):
    """Accept only a finite typed host observation. The case owner supplies its physical limits."""
    if not isinstance(flow, dict) or type(flow.get("passed")) is not bool:
        raise ValueError("Expected a host flow result and an explicit verdict")
    for name in ("inlet_mL_min", "outlet_mL_min", "flow_error", "body_flux_error"):
        v = flow.get(name)
        if not _finite(v) or (name.endswith("error") and v < 0):
            raise ValueError("Missing or invalid flow evidence: " + name)
    if not isinstance(flow.get("fields_sha256"), str) or not re.fullmatch(
        "[a-f0-9]{64}", flow["fields_sha256"]
    ):
        raise ValueError("Expected a field digest")
    checks = flow.get("checks")
    if checks is not None and (
        not isinstance(checks, dict)
        or not checks
        or any(type(v) is not bool for v in checks.values())
        or (flow["passed"] and not all(checks.values()))
    ):
        raise ValueError("Inconsistent host flow verdict")
    for name in ("body_m3_s", "outlet_min_m3_s", "inlet_m3_s", "outlet_m3_s"):
        if name in flow and not _finite(flow[name]):
            raise ValueError("Invalid host flow observation: " + name)
    if "section_faces" in flow and (
        type(flow["section_faces"]) is not int or flow["section_faces"] <= 0
    ):
        raise ValueError("Invalid section face count")
    # Restrict which host properties can appear in the delivered result.
    record = {
        k: flow[k]
        for k in (
            "passed",
            "inlet_mL_min",
            "outlet_mL_min",
            "flow_error",
            "body_flux_error",
            "fields_sha256",
            "checks",
            "inlet_m3_s",
            "outlet_m3_s",
            "outlet_min_m3_s",
            "body_m3_s",
            "section_faces",
        )
        if k in flow
    }

    if "checkpoints" in flow:
        points = flow["checkpoints"]
        if not isinstance(points, list) or any(not isinstance(p, dict) for p in points):
            raise ValueError("Invalid host checkpoints")
        record["checkpoints"] = []
        previous_step = previous_time = None
        for point in points:
            step, time = point.get("step"), point.get("time_s")
            if (
                type(step) is not int
                or step < 0
                or not _finite(time)
                or (
                    previous_step is not None
                    and (step <= previous_step or time <= previous_time)
                )
            ):
                raise ValueError("Invalid checkpoint sequence")
            previous_step, previous_time = step, time
            digest = point.get("fields_sha256")
            if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
                raise ValueError("Invalid checkpoint digest")
            entry = {"step": step, "time_s": time, "fields_sha256": digest}
            for key in ("max_speed_m_s", "flow_error", "body_flux_error"):
                if key in point:
                    if not _finite(point[key]) or point[key] < 0:
                        raise ValueError("Invalid checkpoint " + key)
                    entry[key] = point[key]
            limits = point.get("p_range_m2_s2")
            if "p_range_m2_s2" in point:
                if (
                    not isinstance(limits, list)
                    or len(limits) != 2
                    or not all(map(_finite, limits))
                    or limits[0] > limits[1]
                ):
                    raise ValueError("Invalid pressure range")
                entry["p_range_m2_s2"] = limits
            record["checkpoints"].append(entry)
    return record


def assess(
    result, *, expected_steps, expected_dt, target_time, max_co, require_flow=False
):
    """Compare declared controls against the observed last *completed* step."""
    checks = {}
    missing = []

    def add(name, available, ok):
        if not available:
            missing.append(name)
        checks[name] = bool(available and ok)

    add("process", bool(result.get("process")), result.get("process_verified") is True)
    checks["end"] = (
        result.get("event") == "end_marker" and result.get("end_seen") is True
    )
    steps = result.get("steps")
    checks["complete"] = bool(
        result.get("log_complete") is True
        and type(steps) is int
        and steps > 0
        and result.get("completed_steps") == steps
        and result.get("pimple_nonconverged_steps", 0) == 0
    )
    add("timestep", expected_dt is not None, result.get("dt_verified") is True)
    when = result.get("time_s")
    add(
        "target",
        target_time is not None and _finite(when),
        bool(
            target_time is not None
            and _finite(when)
            and result.get("target_reached") is True
            and math.isclose(when, target_time, rel_tol=1e-10, abs_tol=1e-12)
        ),
    )
    add("step_count", expected_steps is not None, steps == expected_steps)
    co = result.get("peak_co")
    add(
        "courant",
        max_co is not None and _finite(co),
        max_co is not None and _finite(co) and 0 <= co <= max_co,
    )
    equations = result.get("residuals") or {}
    required = ("Ux", "Uy", "Uz", "p")
    checks["residuals"] = all(k in equations for k in required) and all(
        all(_finite(row.get(name)) and row[name] >= 0 for name in ("initial", "final"))
        for row in equations.values()
    )
    cont = result.get("continuity") or {}
    checks["continuity"] = all(
        _finite(cont.get(name)) for name in ("sum_local", "global", "cumulative")
    )
    if require_flow or "flow_check" in result:
        add(
            "flow",
            "flow_check" in result,
            result.get("flow_check", {}).get("passed") is True,
        )
    failed = [k for k, v in checks.items() if not v and k not in missing]
    status = "failed" if failed else "incomplete" if missing else "passed"
    reason = {
        "passed": "所列瞬态检查均通过",
        "incomplete": "核对所需的条件或证据不足",
        "failed": "一项或多项瞬态检查未通过",
    }[status]
    return {
        "status": status,
        "checks": checks,
        "reason": reason,
        "expected_steps": expected_steps,
        "expected_dt_s": expected_dt,
        "missing": missing,
        "failed": failed,
        "engineering_validated": False,
    }
