"""Render the concise reader view of an alternative assessment."""
import html
import json
import os
from pathlib import Path
from urllib.parse import quote

from .alternative_assessment import ACTIONS


def _text(value):
    if isinstance(value, (list, tuple)):
        return "；".join(_text(item).rstrip("。；") for item in value)
    elif isinstance(value, dict):
        value = json.dumps(value, ensure_ascii=False)
    return html.escape(" ".join(str(value or "待补").split()), quote=False).replace("|", r"\|")


def _source(source, base, output_dir):
    parts = []
    if source.get("path"):
        path = base / source["path"]
        try:
            relative = Path(os.path.relpath(path, output_dir)).as_posix()
            href = quote(relative, safe="/:")
        except ValueError:  # The file is on a different Windows volume.
            href = path.resolve().as_uri()
        parts.append(f"[{_text(path.name)}](<{href}>)")
    url = source.get("href") or source.get("url") or source.get("catalogue_href")
    if url and url.startswith(("https://", "http://")):
        parts.append("[上游](<" + quote(url, safe=":/?=&%#@+,") + ">)")
    if not parts:
        parts.append(_text(source.get("doi") or source.get("reference")))
    return " · ".join(parts) + (" · " + _text(source["locator"]) if source.get("locator") else "")


def markdown(report, base=Path("."), output_dir=Path(".")):
    rec, review = report["requirements"], report["selection"]
    methods = {m["id"]: m for m in rec["original_methods"]}
    refs = {}
    def cite(source):
        rendered = _source(source, base, output_dir)
        return f"[{refs.setdefault(rendered, len(refs) + 1)}]"

    sources = {s["id"]: s for s in rec["sources"]}
    def citations(evidence):
        return "".join(cite({**sources[item["source_id"]], **item}) for item in evidence)

    lines = ["# 开源替代评估", "", "> " + _text(rec["original_request"]), ""]
    direct = report["searches"][0]["result"]
    leads = direct.get("selection_leads", [])
    for lead in leads:
        changes = lead.get("search_changes", [])
        terms = "；".join(f'{_text(c["observed"])} → {_text(c["searched"])}（{_text(c["check"])}）' for c in changes)
        lines.append(f'检索线索 · {_text(lead["solver"])} {_text(lead["version"])}。'
                     + (terms + " " if terms else "") + cite(lead["sources"][0])
                     + ("" if review["targets"] else " " + _text(lead["scope"])))
    for case in direct.get("paper_reproductions", []):
        lines.append("论文目录 · " + _text(case.get("case_id")) + " · " + _text(case.get("doi")))
    if not review["targets"]:
        lines.extend(["", "待界定目标。请先从所引图表或用户描述确定观测量、区域和量义。"])
    else:
        answered = sum(r["answered"] for r in review["targets"])
        lines.extend(["", f"已满足选型结构检查 {answered}/{len(review['targets'])} 项。本次仅做资料与路线评估。"])
    labels = {"disclosed": "原文", "inferred": "推断", "undisclosed": "未披露"}
    seen_methods = {}
    for row in review["targets"]:
        target = row["target"]
        detail = " · ".join(_text(target[k]) for k in ("definition", "unit", "region", "time") if target.get(k))
        lines.extend(["", f'## {_text(row["id"])} · {_text(row["quantity"])}', "",
                      (detail or "待补量义与位置") + " " + citations(target.get("evidence", []))])
        original = [f'{labels[m["disclosure"]]} · {_text(m["description"])}' + citations(m.get("evidence", []))
                    + ("（" + _text(m["rationale"]) + "）" if m.get("rationale") else "")
                    for m in (methods[i] for i in row["methods"])]
        group = tuple(row["methods"])
        description = "；".join(original) or "待补目标对应的原方法与出处。"
        if group and group in seen_methods:
            description = "与 " + _text(seen_methods[group]) + " 共用原方法。"
        seen_methods[group] = row["id"]
        lines.extend(["", "- **原方案** " + description])
        answer = row["selection_answer"] or {}
        options = []
        for route in answer.get("routes", []):
            role = "工况冲突" if route.get("condition_conflicts") else "待核候选"
            operation = route.get("readback") or route.get("scope") or route["model"]
            if isinstance(operation, list):
                operation = operation[-1] if operation else route["model"]
            options.append(f'{role} · {_text(route["solver"])} {_text(route.get("version"))}，{_text(operation)}'
                           + "".join(cite(s) for s in route["sources"][:1]))
        for lead in answer.get("leads", []) if not options else ():
            options.append("线索 · " + _text(lead["solver"]) + "，" + _text(lead["scope"])
                           + "".join(cite(s) for s in lead["sources"][:1]))
        for readout in row.get("readout_options", []):
            options.append("已有读法 · " + _text(readout["method"]["id"]))
        b = row.get("benchmark", {})
        integrations = []
        for candidate in b.get("candidates", []):
            layer = candidate["evidence"]["navifield_integration"]
            for s in layer["sources"][:1]:
                integrations.append(_text(candidate["solver"]) + " · " + _text(s.get("prepare_command") or s.get("scope") or layer["status"]) + cite(s))
        for item in b.get("project_evidence", []):
            if item["layer"] == "navifield_integration":
                integrations.append("项目声明待核 · " + _text(item["claim"]) + cite(item["source"]))
        lines.append("- **开源可做的步骤** " + ("；".join(options[:3]) or "尚缺本目标的具名路线。"))
        if len(options) > 3:
            lines[-1] += f"（共 {len(options)} 条，详见结构化记录）"
        lines.append("- **Open 调用依据** " + ("；".join(integrations[:2]) if integrations else "未查到本目标的直接调用依据。"))
        action = row["next_action"]
        gaps = [q["question"] for q in rec["unknowns"] if q["status"] == "open"
                and (not q.get("target_ids") or row["id"] in q["target_ids"])]
        missing = action.get("missing") or "；".join(gaps) or row["reason"]
        lines.append("- **关键缺口** " + _text(missing))
        step = _text(action["operation"])
        if "source" in action:
            step += cite(action["source"])
        if "gap" in action:
            step += cite(action["gap"]["source"])
        lines.extend(["- **" + ACTIONS[action["kind"]] + "** " + step,
                      "- **交接** 输入 " + _text(action["inputs"]).rstrip("。") + "。产物 " + _text(action["output"]).rstrip("。")
                      + "。验收 " + _text(action["acceptance"])])
        if action.get("checks"):
            names = dict(definition="量义", region="区域", time="时刻或统计", version="版本", conditions="工况")
            status = dict(aligned="已对齐", unknown="待核", different="不同")
            differences = [names[k] + "（" + status[v["status"]] + "）" + _text(v["detail"]).rstrip("。")
                           for k, v in action["checks"].items() if v["status"] != "aligned"]
            lines.append("- **可比性声明** " + ("；".join(differences) or "五项均由资料提交者申报为已对齐。"))
    extra = report["searches"][1:]
    if extra:
        lines.extend(["", "补查记录 · " + "；".join(_text(x["kind"]) + " = " + _text(x["term"]) for x in extra)])
    if not review["all_targets_answered"]:
        lines.extend(["", "补查可沿目标量、物理过程、方法、相近模型或案例继续。逐次记录放宽条件，按原目标复核。"])
    if refs:
        lines.extend(["", "<details><summary>依据与原件</summary>", ""])
        lines.extend(f"{index}. {ref}" for ref, index in refs.items())
        lines.extend(["", "</details>"])
    return "\n".join(lines) + "\n"
