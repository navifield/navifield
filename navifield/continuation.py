"""Project-local associations between current requirements and immutable run evidence."""
from graphlib import TopologicalSorter
from pathlib import Path

from .continuation_evidence import inspect
from .execution_common import _case_writer
from .requirement_record import record_requirements
from .selection_review import _binding
from .run_evidence import _hash
from .run_evidence_sources import checked_path, read_object, write_new_json
from .run_sources import digest


INDEX = ".navifield/continuation.json"
ACTIONS = {
    "verified": "Reuse the checked evidence for the stated target and conditions.",
    "unlinked": "Select a retained run and its exact comparison or attempt ID.",
    "descriptive": "Supply an independent acceptance basis and tolerance to judge the difference.",
    "partial": "Obtain the missing points and repeat the comparison on the retained simulation table.",
    "no_matches": "Review point IDs and locations before repeating the comparison.",
    "outside_tolerance": "Inspect the largest differences, target definition and operating conditions.",
    "value_only": "Supply an independent reference for the retained readback and repeat the check.",
    "reference_changed": "Compare the checked simulation source against the updated reference.",
    "missing_reference": "Locate the reference and repeat the comparison against the retained result.",
    "needs_review": "Review the changed target, physical input or operating conditions against its source.",
    "dependency_review": "Review the affected upstream targets before reusing this result.",
    "missing_information": "Resolve the listed fields before reusing this result.",
    "integrity_error": "Recover or inspect the named original and reopen this exact run and record.",
    "assessment_review": "Regenerate the assessment with the current requirement and reviewed sources.",
    "invalid_reference": "Select an independent reference and repeat the comparison.",
}


def _project_id(root):
    return read_object(checked_path(root, ".navifield/project.json"))["project_id"]


def _load_index(root, project_id):
    path = checked_path(root, INDEX)
    if not path.exists():
        return []
    doc = read_object(path)
    records = doc["revisions"]
    if doc["project_id"] != project_id or not records or doc["sha256"] != _hash([project_id, records]):
        raise ValueError("Continuation index belongs to a different project or its history has changed.")
    return records


def _pin(root, relative):
    file = checked_path(root, relative)
    return digest(file) if file.is_file() else None


def _records(root, spec):
    path = checked_path(root, spec["requirements"])
    raw = read_object(path)
    raw = raw.get("requirements", raw)
    requirements = record_requirements({}, raw) if "schema_version" in raw else record_requirements(raw)
    assessment = {}
    if spec.get("assessment"):
        try:
            assessment = read_object(checked_path(root, spec["assessment"]))
        except (OSError, ValueError) as error:
            assessment = {"load_error": str(error)}
    return requirements, assessment


def _target_context(root, spec, req):
    targets = {t["id"]: t for t in req["targets"]}
    dependencies = {i: t.get("depends_on", []) for i, t in targets.items()}
    keys = list(TopologicalSorter(dependencies).static_order())
    contexts = {}
    for ident in keys:
        target = targets[ident]
        methods = [m for m in req["original_methods"] if not m.get("target_ids") or ident in m["target_ids"]]
        citations = {e["source_id"] for row in [target, *methods] for e in row.get("evidence", [])}
        sources = [s for s in req["sources"] if s["id"] in citations]
        base = Path(spec["requirements"]).parent
        pins = {s["path"]: _pin(root, (base / s["path"]).as_posix()) for s in sources if s.get("path")}
        link = spec.get("links", {}).get(ident, {})
        inputs = {name: [filename, _pin(root, filename)] for name, filename in link.get("input_files", {}).items()}
        physical = {k: v for k, v in target.items() if k not in ("comparison", "acceptance")}
        scenario = {k: v for k, v in req["scenario"].items() if k != "selection_roles"}
        contexts[ident] = {"physical": _hash([req["original_request"], scenario, physical, methods, sources, pins,
                                             inputs, {i: contexts[i]["physical"] for i in dependencies[ident]}]),
                           "criteria": _hash([target.get("comparison"), target.get("acceptance")]),
                           "upstream": _hash({i: [spec.get("links", {}).get(i), contexts[i]["upstream"]]
                                              for i in dependencies[ident]}),
                           "missing_files": [p for p, v in pins.items() if v is None] +
                                            [p for p, v in inputs.values() if v is None]}
    return targets, keys, contexts


def _assessment_rows(assessment):
    return {r["id"]: _hash(r) for r in assessment.get("selection", {}).get("targets", [])}


def _assessment(root, spec, assessment, req, target, pinned):
    ident = target["id"]
    rows = assessment.get("selection", {}).get("targets", [])
    row = next((r for r in rows if r["id"] == ident), None)
    if "assessment" not in spec:
        return None
    base_result = {"path": spec["assessment"], "location": f"selection.targets[id={ident}]"}
    if not row or _hash(row) != pinned or assessment.get("load_error"):
        issue = assessment.get("load_error") or "Assessment target is missing or its recorded content changed."
        return {**base_result, "status": "needs_review", "issues": [issue], "next_action": None}
    original = assessment.get("requirements", {})
    base = Path(spec["requirements"]).parent
    issues = []
    if original.get("original_request") != req["original_request"] or row.get("target") != target:
        issues.append("Assessment target definition changed.")
    if original.get("scenario") != req["scenario"]:
        issues.append("Assessment scenario changed.")
    for key in ("original_methods", "unknowns"):
        def scoped(doc):
            return [m for m in doc.get(key, []) if not m.get("target_ids") or ident in m["target_ids"]]
        if scoped(original) != scoped(req):
            issues.append(f"Assessment {key} changed.")
    if row.get("next_action", {}).get("kind") in {"confirm_trial", "develop", "read_existing"} and not row.get("evidence_files"):
        issues.append("The legacy assessment did not pin local source versions. Reassess the proposed action.")
    if "evidence_files" in row:
        scenario = dict(req["scenario"])
        roles = scenario.pop("selection_roles", {})
        current, _, _ = _binding(req, scenario, target, roles.get(ident), root / base, {})
        if row.get("binding") != current:
            issues.append("Assessment requirement or source versions changed. Reassess before using its next action.")
    files = row.get("evidence_files", {})
    for name, pinned in files.items():
        if not pinned or _pin(root, (base / name).as_posix()) != pinned:
            issues.append(f"Assessment source requires review: {name}")
    return {**base_result, "status": "needs_review" if issues else "current", "issues": issues,
            "next_action": row.get("next_action") if not issues else None}


def bind(root, spec):
    root = Path(root).resolve()
    pid = _project_id(root)
    if set(spec) - {"project_id", "requirements", "assessment", "links"} or spec.get("project_id") != pid:
        raise ValueError("Specify the current project_id, requirements, optional assessment and target links.")
    links = spec.get("links", {})
    if not isinstance(links, dict):
        raise ValueError("links must be an object indexed by requirement target ID.")
    with _case_writer(root, root):
        history = _load_index(root, pid)
        req, assessment = _records(root, spec)
        if assessment.get("load_error"):
            raise ValueError(assessment["load_error"])
        targets, keys, contexts = _target_context(root, spec, req)
        if links.keys() - targets.keys():
            raise ValueError("A link refers to an unknown requirement target ID.")
        runs, pins = {}, {}
        for ident, link in links.items():
            if not isinstance(link, dict) or set(link) - {"run_id", "evidence_id", "input_files", "reference_file"}:
                raise ValueError(f"Invalid link for {ident}")
            if not {"run_id", "evidence_id"} <= link.keys():
                raise ValueError(f"{ident} needs run_id and evidence_id")
            # An unchanged link keeps its original basis while a different target is updated.
            # Reopening below reports the current status against that earlier basis.
            if history and history[-1]["spec"].get("links", {}).get(ident) == link:
                pins[ident] = history[-1]["pins"][ident]
                continue
            info = inspect(root, ident, targets[ident], link, runs)
            if info["status"] in ("reference_changed", "invalid_reference", "integrity_error"):
                raise ValueError(f"{ident}: refresh the reference or restore the source before binding.")
            physical = contexts[ident]["physical"]
            criteria = contexts[ident]["criteria"]
            for rev in history:
                old = rev["spec"].get("links", {}).get(ident)
                if old and old["run_id"] == link["run_id"]:
                    old_pin = rev["pins"][ident]
                    if old_pin["physical"] != physical or old_pin["upstream"] != contexts[ident]["upstream"]:
                        raise ValueError(f"{ident}: this run belongs to a previous physical context; review the changed inputs.")
                    if old["evidence_id"] == link["evidence_id"] and old_pin["criteria"] != criteria:
                        raise ValueError(f"{ident}: changed acceptance or reference needs a new comparison.")
            pins[ident] = {"physical": physical, "criteria": criteria, "upstream": contexts[ident]["upstream"],
                           "record_sha256": info["record_sha256"], "original_files": info["original_files"]}
        revision = {"spec": spec, "pins": pins, "assessment_rows": _assessment_rows(assessment), "requirements_sha256": _pin(root, spec["requirements"]),
                    "assessment_sha256": _pin(root, spec["assessment"]) if spec.get("assessment") else None}
        if not history or history[-1] != revision:
            history.append(revision)
            write_new_json(checked_path(root, INDEX), {"project_id": pid, "revisions": history,
                                                      "sha256": _hash([pid, history])})
    return show(root)


def show(root):
    root = Path(root).resolve()
    pid = _project_id(root)
    history = _load_index(root, pid)
    if not history:
        raise ValueError("No continuation binding. Use continue bind with a project-relative requirements path.")
    rev = history[-1]
    spec = rev["spec"]
    req, assessment = _records(root, spec)
    targets, keys, contexts = _target_context(root, spec, req)
    rows, runs = {}, {}
    for ident in keys:
        target = targets[ident]
        link = spec.get("links", {}).get(ident)
        row = {"id": ident, "definition": target.get("definition"), "quantity": target.get("quantity"),
               "unit": target.get("unit"), "conditions": target.get("conditions"), "depends_on": target.get("depends_on", []),
               "status": "unlinked", "source_reusable": False, "missing": [], "sources": []}
        original_status = None
        if link:
            row.update(run_id=link["run_id"], evidence_id=link["evidence_id"])
            pin = rev["pins"][ident]
            if pin["physical"] != contexts[ident]["physical"] or pin["upstream"] != contexts[ident]["upstream"]:
                row["status"] = "needs_review"
                row["missing"].append("Physical context, relevant method/source, input version or upstream definition changed.")
            else:
                try:
                    row.update(inspect(root, ident, target, link, runs, tracked_originals=pin.get("original_files", [])))
                    if pin["record_sha256"] != row["record_sha256"]:
                        raise ValueError("The originally selected evidence record digest changed: " + row["record_path"])
                    if pin["criteria"] != contexts[ident]["criteria"] and row["source_reusable"]:
                        row["status"] = "reference_changed"
                except (OSError, ValueError, TypeError, KeyError) as error:
                    row.update(status="integrity_error", missing=[str(error)], source_reusable=False)
        gaps = [u["question"] for u in req["unknowns"] if u["blocking"] and u["status"] == "open"
                and (not u.get("target_ids") or ident in u["target_ids"])]
        gaps += [f for f in req["review"]["missing_fields"] if f.startswith(f"targets.{ident}.")]
        gaps += contexts[ident]["missing_files"]
        row["assessment"] = _assessment(root, spec, assessment, req, target, rev["assessment_rows"].get(ident))
        if row["assessment"] and row["assessment"]["issues"] and row["status"] == "unlinked":
            row["status"] = "assessment_review"
        if gaps:
            row["missing"].extend(gaps)
            if row["status"] not in ("needs_review", "integrity_error"):
                original_status, row["status"] = row["status"], "missing_information"
            row["source_reusable"] = False
        upstream = [i for i in row["depends_on"] if rows[i]["status"] != "verified"]
        if upstream:
            row["missing"].append("Review upstream target(s): " + ", ".join(upstream))
            if row["status"] not in ("needs_review", "integrity_error"):
                original_status, row["status"] = row["status"], "dependency_review"
            row["source_reusable"] = False
        if original_status:
            row["evidence_status"] = original_status
        row["next_action"] = ACTIONS.get(row["status"], "Inspect the retained evidence and resolve its outstanding conditions.")
        rows[ident] = row
    summaries = [{"revision": i, "requirements_sha256": r["requirements_sha256"],
                  "assessment_sha256": r["assessment_sha256"], "links": r["spec"].get("links", {})}
                 for i, r in enumerate(history, 1)]
    current_assessment = _pin(root, spec["assessment"]) if spec.get("assessment") else None
    return {"project_id": pid, "revision": len(history), "requirements": spec["requirements"],
            "assessment_file": {"path": spec.get("assessment"), "recorded_sha256": rev["assessment_sha256"],
                                "current_sha256": current_assessment,
                                "status": ("absent" if not spec.get("assessment") else "missing" if current_assessment is None
                                           else "current" if current_assessment == rev["assessment_sha256"] else "changed")},
            "original_request": req["original_request"], "targets": [rows[t["id"]] for t in req["targets"]],
            "history": summaries, "execution_authorized": False, "solver_started": False}
