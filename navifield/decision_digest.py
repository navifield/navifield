"""Bounded read-only summaries of local R3 decision requests and D6 receipts."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
import sys
from collections import Counter
from pathlib import Path

from .path_safety import assert_safe_components

_SCHEMA = "navifield.preprocess.decision-request.v1"
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}")
_SECRET = re.compile(
    r"(?i)authorization|bearer|secret|api.?key|password|token|sk[-_]|https?://|[a-z]:[\\/]"
)
_TOKENS = (
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "prompt_cache_hit_tokens",
    "prompt_cache_miss_tokens",
)
_METRICS = (
    "cells",
    "min_sicn",
    "max_nonorthogonality",
    "max_non_ortho",
    "max_skewness",
    "min_volume",
    "volume_relative_error",
    "negative_volume_cells",
    "failed_checks",
    "failed_gate_count",
    "low_sicn_fraction",
    "eligible_for_execution",
    "execution_ready",
    "plan_ready",
    "physical_guards_passed",
    "volume_change_rel",
    "wetted_area_change_rel",
    "shared_volume_mm3",
    "shared_volume_relative_to_smallest_owner",
    "same_material",
    "discarded_volume_fraction",
    "geometry_checks_passed",
    "physical_checks_passed",
    "topology_changed",
    "valid",
    "closed",
    "box_count",
    "minimum_measured_positive_gap_mm",
    "approval_count",
    "location_count",
    "failure_location_count",
    "failed_section_count",
    "fuzzy_mm",
    "maximum_native_level",
    "target_mesh_mm",
    "minimum_wall_thickness_mm",
    "peak_mb",
    "seconds",
    "native_flagged_entity_count",
    "sliver_count",
    "min_area_mm2",
    "max_area_mm2",
    "total_area_mm2",
    "triangles",
    "degenerate_facets",
    "self_intersections",
)


def register(sub):
    parser = sub.add_parser(
        "decision-digest",
        help="Compare local D1–D6 decision records without calling a model",
    )
    parser.add_argument(
        "paths",
        nargs="+",
        type=Path,
        metavar="PATH",
        help="Request JSON, decisions directory, run or D6 receipt bundle",
    )
    parser.add_argument("--request-id", help="Show only this decision")
    parser.add_argument("--evidence", metavar="NAME", help="Expand one listed local evidence item")
    parser.add_argument("--json", action="store_true", help="Compact JSON (default)")


def _require(ok, code="invalid_decision"):
    if not ok:
        raise ValueError(code)


def _canonical(data):
    return json.dumps(
        data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode()


def _sha(data):
    return hashlib.sha256(_canonical(data)).hexdigest()


def _short(value):
    if not isinstance(value, str) or _SECRET.search(value):
        return None
    return " ".join(value.split())[:140]


def _id(value):
    _require(isinstance(value, str) and _ID.fullmatch(value) and _short(value))
    return value


def _metrics(obj):
    return {
        k: obj[k]
        for k in _METRICS
        if k in obj and (type(obj[k]) is bool or type(obj[k]) in (int, float) and math.isfinite(obj[k]))
    }


def _safe(path):
    path = Path(path)
    _require(
        ".." not in path.parts and not str(path).startswith(("//", "\\\\")),
        "unsafe_path",
    )
    path = path.absolute()
    _require(path.parent != path, "unsafe_path")
    if os.name == "nt":
        from ctypes import windll

        _require(
            not path.drive.startswith("\\\\")
            and not path.is_reserved()
            and not any(":" in p or p.endswith((" ", ".")) for p in path.parts[1:])
            and windll.kernel32.GetDriveTypeW(path.anchor) != 4,
            "unsafe_path",
        )
    assert_safe_components(path)
    return path


def _read(path, limit=16 * 1024**2):
    info = _safe(path).lstat()
    _require(
        stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= limit,
        "unsafe_or_oversize_file",
    )
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    _require(len(data) == info.st_size, "input_changed")
    return data


def _ledger(path):
    if not _safe(path).exists():
        return None
    lines = _read(path).splitlines()
    _require(len(lines) <= 20000, "ledger_too_long")
    rows = [json.loads(line) for line in lines]
    _require(all(isinstance(row, dict) for row in rows), "invalid_ledger")
    return rows


def _usage(events):
    # New ledgers book a dispatch BEFORE a response. Legacy usage has no attempt ID.
    starts, pending, unknown = set(), set(), set()
    total = dict.fromkeys(("model_calls", *_TOKENS), 0)
    for e in events:
        kind, key = e.get("event"), e.get("request_attempt_id")
        if kind == "model_request_started":
            _require(
                isinstance(key, str) and key and key not in starts and e.get("model_calls") == 1,
                "invalid_dispatch",
            )
            starts.add(key)
            pending.add(key)
            total["model_calls"] += 1
        elif kind in {"model_usage", "model_unavailable"}:
            if key is not None:
                _require(key in pending, "unlinked_usage")
                pending.remove(key)
            for name in _TOKENS if key is not None else total:
                value = e.get(name)
                if type(value) is int and value >= 0:
                    total[name] += value
                else:
                    unknown.add(name)
    if pending:
        unknown.update(_TOKENS)
    return {name: None if name in unknown else n for name, n in total.items()}


def _history(request, ledger):
    if ledger is None:
        return {"usage": None, "cache": "unknown", "confirmation_receipt": "unknown"}
    events = [row for row in ledger if row.get("request_id") == request["request_id"]]
    anchors = [row for row in events if row.get("event") == "requested"]
    if not anchors:
        return _history(request, None)
    _require(
        all(
            e.get("evidence_sha256") == request["evidence_sha256"]
            and e.get("node") == request["node"]
            and e.get("tier") == request["tier"]
            for e in anchors
        ),
        "ledger_binding_mismatch",
    )
    cache, confirmation, answer, outcome = "not_recorded", set(), None, None
    for e in events:
        name = e["event"]
        if name in {
            "cache_rejected",
            "cache_suggestion",
            "replayed",
            "cache_preserved",
            "cache_unavailable",
        }:
            cache = name
        elif name == "human_confirmed":
            confirmation.add(e["answer_sha256"])
        elif name in {"answered", "answer_read"}:
            answer = e["answer"]
            _require(
                answer["request_id"] == request["request_id"]
                and answer["evidence_sha256"] == request["evidence_sha256"],
                "answer_binding_mismatch",
            )
        elif name in {
            "execution_failed",
            "execution_started",
            "execution_incomplete",
            "executed",
        }:
            outcome = name
    matched = bool(answer and answer.get("human_confirmation") and _sha(answer) in confirmation)
    info = {
        "usage": _usage(events),
        "cache": cache,
        "confirmation_receipt": "matched" if matched else "not_matched",
    }
    if answer:
        option_id = _id(answer["option_id"])
        _require(
            not request["options"] or option_id in {o["id"] for o in request["options"]},
            "unknown_answer_option",
        )
        info["recorded_option"] = option_id
    if outcome:
        info["last_execution_event"] = outcome
    return info


def _receipt(path, ledger):
    # Archived single-attempt bundles retain the original five-rung summary inside
    # the failed execution. They do not contain the original full options list.
    report = json.loads(_read(path))
    _require(
        report.get("scope") == "D6_EXISTING_FAILURES_SINGLE_ATTEMPT" and ledger,
        "missing_d6_receipts",
    )
    decisions = report["decisions"]
    [ref] = decisions["requests"]
    [stage] = report["stages"]
    [attempt] = stage["attempts"]
    params = attempt["params"]
    identity = attempt["binding"]["identity"]
    summary = params["failure_summary"]
    _require(
        ref["node"] == "D6"
        and ref["tier"] == "B"
        and summary["schema"] == "navifield.preprocess.mesh-failure-summary.v1"
        and summary["node"] == ref["node"]
        and summary["ladder_exhausted"] is True
        and _sha(params) == attempt["params_sha256"]
        and summary["summary_sha256"]
        == _sha({k: v for k, v in summary.items() if k != "summary_sha256"}),
        "d6_summary_mismatch",
    )
    result = decisions["execution"]["result"]
    _require(
        result["action_stage"] == stage
        and any(
            row.get("request_id") == ref["request_id"]
            and row.get("event") in {"execution_failed", "executed"}
            and row.get("result") == result
            for row in ledger
        ),
        "d6_execution_mismatch",
    )
    request = {k: ref[k] for k in ("node", "tier", "request_id")}
    request.update(
        input_step_sha256=identity["input_sha256"],
        evidence_sha256=identity["request_evidence_sha256"],
        evidence=summary,
        options=[],
        question=None,
    )
    execution = {
        "option": _id(ref["option_id"]),
        "verdict": _short(attempt["verdict"]),
        "reason": _short(attempt.get("reason")),
        "mesh_acceptance": _short(decisions.get("mesh_acceptance")),
        "solver": _short(report.get("solver")),
        **_metrics(attempt),
    }
    return request, execution


def _request(path):
    r = json.loads(_read(path, 48 * 1024))
    _require(
        r["schema"] == _SCHEMA
        and len(_canonical(r)) <= 12 * 1024
        and isinstance(r["question"], str)
        and isinstance(r["evidence"], dict)
        and 1 <= len(r["options"]) <= 30
        and len({_id(option["id"]) for option in r["options"]}) == len(r["options"])
    )
    _require(
        _sha({k: v for k, v in r.items() if k not in {"request_id", "evidence_sha256"}})
        == r["evidence_sha256"],
        "request_digest_mismatch",
    )
    return r


def _records(item):
    path = _safe(item)
    if path.is_file() and path.name != "report.json":
        folder = path.parent.parent if path.parent.name == "requests" else path.parent
        yield _request(path), path, _ledger(folder / "ledger.jsonl"), None
        return
    if path.is_file():
        path = path.parent
    if _safe(path / "decisions").is_dir():
        path /= "decisions"
    if path.name == "requests":
        path = path.parent
    ledger = _ledger(path / "ledger.jsonl")
    folder = _safe(path / "requests")
    if folder.is_dir():
        files = []
        for n, f in enumerate(folder.iterdir()):
            _require(n < 512, "too_many_request_files")
            if f.suffix == ".json" and not f.name.endswith(".detail.json"):
                files.append(f)
        for f in sorted(files):
            yield _request(f), f, ledger, None
    elif _safe(path / "execution-request.json").is_file():
        f = path / "execution-request.json"
        yield _request(f), f, ledger, None
    else:
        r, execution = _receipt(path / "report.json", ledger)
        yield r, path / "report.json", ledger, execution


def _options(request):
    result = []
    for item in request["options"]:
        c = item.get("consequence", {})
        row = {"id": _id(item["id"]), "action": _id(item["action"])}
        for key in (
            "trial_status",
            "status",
            "mesh_acceptance",
            "tested_rung",
            "target_route",
            "reason",
        ):
            if _short(c.get(key)):
                row[key] = _short(c[key])
        row.update(_metrics(c))
        row.update(_metrics(c.get("worst_metrics", {})))
        result.append(row)
    return result


def _attempts(evidence):
    rows = list(evidence.get("attempts", []))
    for stage in evidence.get("mesh_stages", []):
        rows.extend(stage.get("attempts", []))
    for a in rows:
        row = {
            key: _short(a[key]) for key in ("label", "attempt_id", "id", "verdict", "reason") if key in a
        }
        row.update(_metrics(a))
        row.update(_metrics(a.get("metrics", {})))
        if a.get("checkmesh"):
            row["checks"] = [
                {"phase": _short(c.get("phase")), **_metrics(c)} for c in a["checkmesh"][:4]
            ]
        yield row


def _local_names(request):
    e = request["evidence"]
    names = []
    if request["options"]:
        names.append("options")
    if "failure_locations" in e:
        names.append("failure_locations")
    if "attempts" in e or "mesh_stages" in e:
        names.append("mesh_attempts")
    return names + ["trial:" + _id(k) for k in e.get("trial_record_sha256_by_option", {})]


def _summary(facts):
    summary = _metrics(facts)
    for key in ("route", "execution_policy", "local_refinement_status"):
        if _short(facts.get(key)):
            summary[key] = _short(facts[key])
    if facts.get("codes"):
        summary["codes"] = [_short(v) for v in facts["codes"][:6]]
    attempts = list(_attempts(facts))
    if attempts:
        summary["attempt_count"] = len(attempts)
        summary["reasons"] = sorted({a["reason"] for a in attempts if a.get("reason")})[:5]
    if facts.get("original_ladders"):
        summary["rungs"] = sum(len(s["labels"]) for s in facts["original_ladders"])
    return summary


def _expand(request, path, name):
    e = request["evidence"]
    if name == "options":
        return _options(request)
    if name == "mesh_attempts":
        return list(_attempts(e))
    if name == "failure_locations":
        rows = []
        for loc in e["failure_locations"]:
            row = {
                k: _short(loc[k])
                for k in (
                    "location_uid",
                    "attempt_id",
                    "entity_kind",
                    "region",
                    "phase",
                )
                if k in loc
            }
            for key in ("bounds_mm", "point_mm", "center_mm"):
                xyz = loc.get(key)
                if (
                    isinstance(xyz, list)
                    and len(xyz) in (3, 6)
                    and all(type(n) in (float, int) and math.isfinite(n) for n in xyz)
                ):
                    row[key] = xyz
            rows.append(row)
        return rows
    option = name.split(":", 1)[1]
    detail = json.loads(_read(path.with_suffix(".detail.json")))
    trial = detail["trial_records"][option]
    _require(
        _sha(trial) == e["trial_record_sha256_by_option"][option],
        "trial_digest_mismatch",
    )
    c = trial["consequence"]
    row = {
        "action": _id(trial["action"]),
        "status": _short(c.get("trial_status", c.get("status"))),
        **_metrics(c),
    }
    for group in ("features", "summary", "surface_check", "worst_metrics"):
        row.update(_metrics(c.get(group, {})))
    return [row]


def _bounded(rows, limit):
    selected = []
    for row in rows:
        if len(_canonical([*selected, row])) > limit:
            break
        selected.append(row)
    return {"rows": selected, "omitted": len(rows) - len(selected)}


def _diff(old, current):
    previous, new = old["evidence"], current["evidence"]
    # Never print raw property names from arbitrary embedded payloads.
    keys = sorted(set(previous) | set(new))
    changed = [k for k in keys if k not in previous or k not in new or _sha(previous[k]) != _sha(new[k])]
    before, after = _metrics(previous), _metrics(new)
    changes = {k: [before.get(k), after.get(k)] for k in changed if k in before or k in after}
    earlier = {option["id"]: _sha(option) for option in old["options"]}
    latest = {option["id"]: _sha(option) for option in current["options"]}
    return {
        "from": old["request_id"],
        "changed_fields": [k for k in changed if _ID.fullmatch(k) and _short(k)][:12],
        "changed_count": len(changed),
        "metric_changes": dict(list(changes.items())[:8]),
        "changed_options": [
            k for k in sorted(earlier.keys() | latest.keys()) if earlier.get(k) != latest.get(k)
        ][:8],
        "options_changed": _sha(current["options"]) != _sha(old["options"]),
        "tier_changed": current["tier"] != old["tier"],
        "action_sources_changed": current.get("action_source_sha256") != old.get("action_source_sha256"),
    }


def digest(paths, *, request_id=None, evidence=None):
    """Summarize in argument order, with a separate history for every occurrence."""
    _require(1 <= len(paths) <= 32, "too_many_inputs")
    seen, prior, failures, rows = {}, {}, {}, []
    counts = Counter()
    for source, item in enumerate(paths, 1):
        for r, path, ledger, execution in _records(item):
            rid = _id(r["request_id"])
            if request_id and rid != request_id:
                continue
            _require(len(rows) < 128, "too_many_requests")
            node, tier, facts = r["node"], r["tier"], r["evidence"]
            _require(node in {"D1", "D2", "D3", "D4", "D5", "D6"} and tier in {"A", "B", "C"})
            _require(
                all(
                    re.fullmatch(r"[a-f0-9]{64}", r[k]) for k in ("input_step_sha256", "evidence_sha256")
                )
            )
            identity = (node, r["input_step_sha256"])
            exact = (*identity, r["evidence_sha256"], bool(execution))
            failure = facts.get("failure_summary_sha256") or facts.get("summary_sha256")
            if failure is not None:
                _require(re.fullmatch(r"[a-f0-9]{64}", failure), "invalid_failure_digest")
            group = (*identity, r["question"])
            row = {
                "source": source,
                "request_id": rid,
                "node": node,
                "tier": tier,
                "review": {
                    "A": "record_only",
                    "B": "human_confirmation",
                    "C": "human_decision",
                }[tier],
                **_history(r, ledger),
            }
            if execution:
                _require(
                    row.get("recorded_option") == execution["option"],
                    "execution_option_mismatch",
                )
                row["single_attempt"] = execution
            if exact in seen:
                row["duplicate_of"] = seen[exact]
                counts["repeated_requests"] += 1
            else:
                row["origin"] = "execution_receipt_only" if execution else "request"
                row["evidence_sha256"] = r["evidence_sha256"]
                row["question"] = _short(r["question"])
                if not execution:
                    row["max_drilldown_calls"] = r["limits"]["max_drilldown_calls"]
                    _require(
                        type(row["max_drilldown_calls"]) is int and 0 <= row["max_drilldown_calls"] <= 5
                    )
                    row["registered_queries"] = [_id(name) for name in r.get("drilldown", [])[:5]]
                if group in prior:
                    row["delta"] = _diff(prior[group], r)
                row["option_count"] = len(r["options"]) if not execution else None
                if r["options"]:
                    row["options"] = _bounded(_options(r), 1200)
                if failure and (*identity, failure) in failures:
                    row["same_failure_as"] = failures[(*identity, failure)]
                    counts["repeated_failures"] += 1
                else:
                    row["evidence"] = _summary(facts)
                    if failure:
                        failures[(*identity, failure)] = rid
                names = _local_names(r)
                row["evidence_names"] = names[:32]
                if evidence:
                    _require(evidence in names, "unknown_evidence")
                    row["expanded"] = _bounded(_expand(r, path, evidence), 2000)
                seen[exact] = rid
            prior[group] = r
            rows.append(row)
    _require(rows, "no_matching_requests")
    return {
        "schema": "navifield.decision-digest/1",
        "status": "read_only",
        "solver_started": False,
        "model_called": False,
        "approved": False,
        "request_count": len(rows),
        "unique_requests": len(seen),
        "repeated_requests": counts["repeated_requests"],
        "repeated_failures": counts["repeated_failures"],
        **_bounded(rows, 14 * 1024),
    }


def run(args):
    try:
        result = digest(args.paths, request_id=args.request_id, evidence=args.evidence)
        code = 0
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        ArithmeticError,
        RecursionError,
    ) as exc:
        reason = (
            str(exc)
            if type(exc) is ValueError and re.fullmatch("[a-z_]{1,64}", str(exc))
            else "invalid_or_unreadable_input"
        )
        result = {
            "status": "invalid",
            "error": reason,
            "model_called": False,
            "solver_started": False,
            "approved": False,
        }
        code = 2
    print(
        json.dumps(
            result,
            ensure_ascii=sys.stdout.encoding != "utf-8",
            allow_nan=False,
            separators=(",", ":"),
        )
    )
    return code
