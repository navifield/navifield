"""Resolve one explicitly selected record against the live run archive."""
import re

from .evidence_bindings import RunClaims, _equal
from .run_evidence import reopen
from .run_evidence_sources import checked_path, read_object
from .run_sources import digest


def _match(expected, observed, names):
    for key, original in names.items():
        if expected.get(key) != observed.get(original):
            raise ValueError(f"Target {key}={expected.get(key)!r} conflicts with evidence "
                             f"{original}={observed.get(original)!r}.")


def _files(root, link):
    files = link.get("input_files", {})
    if not isinstance(files, dict) or any(not isinstance(k, str) or not k for k in files):
        raise ValueError("input_files must map retained version keys to project-relative input files")
    return {key: digest(checked_path(root, path)) for key, path in files.items()}


def _time_check(requested, recorded, conditions):
    from decimal import Decimal, InvalidOperation
    time = str(requested if requested is not None else "").strip()
    retained = recorded.get("write_time")
    stable = {"steady", "steady state", "steady_state", "\u7a33\u6001"}
    if time.casefold() in stable:
        if any(str(conditions.get(key, "")).strip().casefold() in stable for key in ("state", "time", "time_kind")):
            return []
        return ["A steady-state target requires retained evidence of a steady physical state."]
    if retained is None:
        if time and any(time == str(conditions.get(key, "")) for key in ("time", "time_window", "statistic")):
            return []
        return ["The requested time, sampling window or statistic lacks a retained binding."]
    if time == str(retained):
        return []
    try:
        a, b = Decimal(time), Decimal(str(retained))
        if a.is_finite() and b.is_finite() and a == b:
            return []
    except InvalidOperation:
        return ["State the exact retained write_time or bind a documented sampling window."]
    raise ValueError(f"Target time {time!r} conflicts with retained write_time {retained!r}")


def inspect(root, ident, target, link, runs, *, tracked_originals=()):
    rid, eid = link["run_id"], link["evidence_id"]
    if not isinstance(rid, str) or not re.fullmatch(r"r[0-9]+", rid):
        raise ValueError("Supply an existing run_id such as r001")
    if not isinstance(eid, str) or not re.fullmatch(r"[ac][0-9a-f]{32}", eid):
        raise ValueError("Supply an exact evidence attempt or CSV comparison ID")
    if rid not in runs:
        try:
            runs[rid] = reopen(root, rid)
        except (ValueError, OSError, TypeError, KeyError) as error:
            runs[rid] = str(error)
    view = runs[rid]
    if isinstance(view, str):
        raise ValueError(view)
    is_table = eid.startswith("c")
    records = view["comparisons" if is_table else "attempts"]
    item = next((r for r in records if r["id"] == eid), None)
    if item is None or item["run_id"] != rid:
        raise ValueError(f"Evidence {eid} does not belong to project {view['project_id']}, run {rid}.")
    if item.get("status") == "integrity_error" or item.get("integrity", {}).get("status") in {"mismatch", "integrity_error"}:
        raise ValueError(f"Evidence {eid} failed source integrity: {item.get('integrity')}")
    if item["project_id"] != view["project_id"]:
        raise ValueError("Selected record has a different project identity.")
    conditions = target.get("conditions") or {}
    if not isinstance(conditions, dict):
        raise ValueError("Target conditions must be a named object to bind evidence")
    unresolved = []
    original_files, original_changes = [], []
    if not conditions:
        unresolved.append("Supply the conditions for this target and match them to the retained run.")
    if is_table:
        sim = item["request"]["simulation"]
        _match(target, sim, {"quantity": "quantity", "unit": "unit", "region": "location", "time": "statistic"})
        observed = sim["conditions"]
        status = {"within_tolerance": "verified", "partial": "partial", "no_matches": "no_matches"}.get(
            item["status"], item["status"])
        if status == "source_changed":
            changes = {change["path"] for change in item.get("source_changes", [])}
            ref = item["request"]["reference"]
            reference_paths = {ref["path"], *ref.get("originals", [])}
            simulation_paths = {sim["path"], *sim.get("originals", [])}
            status = ("reference_changed" if changes and changes <= reference_paths
                      and not changes & simulation_paths else "needs_review")
        if status == "conditions_unverified":
            unresolved.append("Run conditions have unbound fields; see condition_binding.")
        for side, binding in item.get("condition_binding", {}).items():
            if binding["status"] == "unverified":
                unresolved.append(f"{side}: declared conditions are not verified against the run.")
        # An explicit reference can invalidate a comparison. It cannot restore a
        # simulation whose current source, binding or independent basis already failed.
        if "reference_file" in link and status in {
                "verified", "descriptive", "partial", "outside_tolerance", "no_matches", "reference_changed"}:
            actual = checked_path(root, link["reference_file"])
            if not actual.exists() or digest(actual) != item["sources"]["reference"]["sha256"]:
                status = "reference_changed" if actual.exists() else "missing_reference"
        sources = list(item["sources"].values())
        locator = sim["columns"]
        metrics = {k: item[k] for k in ("matched_count", "simulation_count", "reference_count", "mae",
                                           "max_absolute_difference") if k in item}
        reference = item["sources"]["reference"]
        extra_checks = []
    else:
        _match(target, item["target"], {"id": "id", "quantity": "quantity_id", "definition": "definition",
                                        "unit": "unit", "region": "region"})
        if item["integrity"]["status"] != "verified":
            raise ValueError(f"Source integrity failed for {eid}: {item['integrity']['issues']}")
        observed = item["plan"]["conditions"]
        unresolved.extend(_time_check(target.get("time"), item["target"], observed))
        status = {"complete": "verified", "missing_reference": "value_only"}.get(item["status"], item["status"])
        sources = item["sources"]
        locator = item.get("readback")
        metrics = {"readback": locator, "comparison": item["comparison"]}
        reference = item.get("reference")
        for source in sources:
            name = source.get("original_path")
            if not name or name == source["path"]:
                continue
            original = checked_path(root, name)
            if original.is_file():
                original_files.append(name)
                if digest(original) != source["sha256"]:
                    original_changes.append(name)
            elif name in tracked_originals:
                original_changes.append(name)
        if original_changes:
            status = "needs_review"
        extra_checks = item["binding"]["checks"]
        if "reference_file" in link and sources and locator and status in {
                "verified", "value_only", "outside_tolerance"}:
            ref_file = checked_path(root, link["reference_file"])
            if not ref_file.exists() or not _equal(read_object(ref_file), reference):
                status = "reference_changed" if ref_file.exists() else "missing_reference"
    for key, value in conditions.items():
        if key not in observed:
            unresolved.append(f"Target condition {key} is absent from this evidence.")
        elif not _equal(value, observed[key]):
            raise ValueError(f"Target condition {key}={value!r} conflicts with retained {observed[key]!r}")
    versions = _files(root, link)
    checks = RunClaims(root, view).assess({"conditions": {**observed, **conditions}, "input_versions": versions},
                                         {} if is_table else {"conditions": item.get("bindings", {}).get("conditions", {})},
                                         [s for s in sources if s.get("path")])
    all_checks = checks["checks"] + extra_checks
    conflicts = [c["field"] for c in all_checks if c["status"] == "conflict"]
    if conflicts:
        raise ValueError("Retained claims conflict: " + ", ".join(conflicts))
    unresolved.extend(c["field"] for c in all_checks if c["status"] == "unverified")
    if unresolved and status not in {"integrity_error", "needs_review", "reference_changed", "missing_reference"}:
        status = "missing_information"
    record_path = f"result/{rid}/evidence/{eid}" + ("/comparison.json" if is_table else ".json")
    declared = [side for side, binding in item.get("condition_binding", {}).items()
                if binding["status"] == "declared"]
    scope = ("Numeric comparison under " + ", ".join(declared) + " table condition declarations."
             if declared else "Numeric comparison for the selected archived evidence and its retained conditions.")
    return {"status": status, "run_id": rid, "evidence_id": eid, "sources": sources, "scope": scope,
            "record_path": record_path, "record_sha256": digest(checked_path(root, record_path)),
            "location": locator, "metrics": metrics, "reference": reference,
            "original_files": original_files, "original_changes": original_changes,
            "missing": list(dict.fromkeys(unresolved)) + ["Review changed source: " + path for path in original_changes],
            "input_versions": versions, "checks": all_checks, "condition_binding": item.get("condition_binding", {}),
            "recorded_evidence_status": item.get("recorded_status", item["status"]),
            "source_reusable": not unresolved and bool(sources) and status in {
                "verified", "value_only", "partial", "descriptive", "outside_tolerance", "no_matches",
                "reference_changed", "missing_reference"}}
