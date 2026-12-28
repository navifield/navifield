"""Summarise a single benchmark for a user choosing how to obtain its target."""

GAP_LABELS = {
    "missing_input": "缺少输入",
    "environment": "待核运行环境",
    "validation_reference": "缺少验证参照",
    "implementation_gap": "实现缺口",
}


def _documents(row):
    sources = []
    for entry in row["evidence"]["solver_documentation"]["sources"]:
        if entry.get("href") or entry.get("path"):
            source = {key: entry[key] for key in ("href", "path", "locator", "scope") if entry.get(key)}
            if source not in sources:
                sources.append(source)
    return sources


def _route_summary(row, origin):
    sources = _documents(row)
    path = row["reverse_path"]
    scope = row.get("applicability")
    result = dict(solver=row["solver"], version=row.get("version"), model=row["model"],
                  scope=scope, origin=origin, sources=sources, required_inputs=row["required_inputs"])
    for key in ("conditions", "missing_inputs", "missing_conditions", "missing_mechanisms",
                "unreviewed_conditions", "condition_conflicts", "exclusions", "custom_work"):
        if row.get(key):
            result[key] = row[key]
    missing = []
    if not sources:
        missing.append("支持该实现的上游资料")
    if origin == "client":
        if not scope and not row["conditions"]:
            missing.append("模型适用工况")
        if not row["required_inputs"]:
            missing.append("所需输入或已知输入说明")
        if not path["reduction"] and path["target"] not in path["native_quantity"]:
            missing.append("从原生输出得到目标量的读法")
        result["readback"] = path["reduction"]
        result["native_quantities"] = path["native_quantity"]
    if missing:
        result["needs"] = missing
    if row.get("condition_conflicts"):
        result["status"] = "condition_conflict"
    elif missing:
        result["status"] = "incomplete"
    else:
        result["status"] = "candidate"
    return result


def _gap_summaries(result):
    for row in result["project_gaps"]:
        yield dict(origin="client", **row["route"], category=row["category"], step=row["step"],
                   scope=row.get("scope"), conditions=row["conditions"], source=row["source"],
                   condition_conflicts=row["condition_conflicts"], claim=row["claim"],
                   required_work=row["required_work"], acceptance_checks=row["acceptance_checks"])
    for row in result["implementation_gaps"]:
        yield dict(origin="catalogue", solver=row["solver"], version=row["version"], model=row["model"],
                   category="implementation_gap", step=row["step"], scope=row["scope"],
                   source={"href": row["catalogue_href"]}, required_work=row["required_work"],
                   acceptance_checks=row["checks"])


def selection_answer(result):
    """Report the stage reached and what to check; the benchmark retains the full evidence."""
    routes = [_route_summary(row, "catalogue") for row in result["candidates"]]
    routes.extend(_route_summary(row, "client") for row in result["external_candidates"])
    gaps = list(_gap_summaries(result))
    leads = list(result.get("selection_leads", []))
    for row in result["catalogue_scope_notes"]:
        sources = _documents(row)
        if sources:
            leads.append(dict(solver=row["solver"], model=row["model"], version=row["version"],
                              scope=row["applicability"], limitations=row.get("exclusions", []),
                              role=row["implementation"], sources=sources))
    target = result["target"]
    candidates = [row for row in routes if row["status"] == "candidate"]
    readouts = [row["method"]["id"] for row in result["readout_options"]]
    scoped = [gap for gap in gaps if gap["category"] == "implementation_gap"
              and (gap.get("scope") or gap.get("conditions")) and not gap.get("condition_conflicts")]
    if candidates:
        status = "candidates_to_review"
        names = []
        for origin, label in (("catalogue", "目录收录"), ("client", "客户助手提交")):
            solvers = dict.fromkeys(row["solver"] for row in candidates if row["origin"] == origin)
            if solvers:
                names.append(label + "的 " + "、".join(solvers))
        message = f"针对 {target}，可评估{'，以及'.join(names)}。请核对所列模型、工况、输入和目标量读法。"
    elif readouts:
        status = "readout_to_review"
        message = f"目录列出了 {target} 的既有数据读法 {'、'.join(readouts)}。请核对观测条件及所需数据。"
    elif scoped:
        status = "scoped_gap"
        names = "、".join(dict.fromkeys(gap["solver"] for gap in scoped))
        message = f"针对 {target}，已有 {names} 在所列模型、步骤和工况下的实现缺口记录。可继续查找其他实现。"
    elif any(row.get("condition_conflicts") for row in routes + gaps):
        status = "condition_conflict"
        message = f"针对 {target}，提交的工况声明与需求有冲突。请核实相应差异，或查询匹配工况的候选。"
    elif leads:
        status = "leads_to_review"
        names = "、".join(dict.fromkeys(lead["solver"] for lead in leads))
        message = f"本机收录的 {names} 提供了调研起点。请核实其覆盖步骤，并补充通向 {target} 的工况、输入和读回方法。"
    else:
        status = "needs_selection"
        message = f"要给出 {target} 的选型建议，还需查证具名软件或已有数据读法，并说明来源、适用工况、输入及如何得到目标量。"
        if result["external_evidence"] or result["reference_candidates"] or result["related_quantity_results"]:
            message += "现有来源或相关量可以作为继续检索的线索。"
    if gaps:
        kinds = dict.fromkeys(GAP_LABELS[gap["category"]] for gap in gaps if not gap.get("condition_conflicts"))
        if kinds:
            message += "本题记录了" + "、".join(kinds) + "，请按对应的来源和步骤核对。"
    return dict(status=status, message=message, routes=routes, gaps=gaps, leads=leads,
                readout_methods=readouts)
