"""Assemble a local, target-bound alternative assessment without executing a case."""
from contextlib import closing
from pathlib import Path

from . import capability_kb, paper_cases, selection_leads
from .capability_benchmark import benchmark
from .requirement_record import record_requirements
from .selection_review import review_selection


SEARCH_GUIDE = {
    "quantity": "改用目标量或可能的中间量查询，保留用户要求的量义。",
    "process": "按物理过程查软件线索、手册功能和文献。",
    "method": "按原文算法或读回操作查功能和文献。",
    "model": "按相近模型名称查软件线索、手册功能和文献。",
    "case": "按相近案例名或论文关键词找参照，重新核对工况。",
}
DIMENSIONS = ("definition", "region", "time", "version", "conditions")
ACTIONS = {"clarify": "补充资料", "read_existing": "读取已有结果",
           "confirm_trial": "提交待确认试算方案", "develop": "交付项目内开发缺口"}


def _discover(record, searches):
    original = record["original_request"]
    route = capability_kb.brief(capability_kb.analyze({"original_request": original, "offline": True}))
    log = [dict(kind="original", term=original, result=route)]
    with closing(capability_kb.connect()) as db:
        for doi in paper_cases.explicit_dois(original):
            log.append(dict(kind="doi", term=doi, result=paper_cases.query(db, doi=doi)))
        for query in searches:
            kind, sep, term = query.partition("=")
            term = term.strip()
            if not sep or kind not in SEARCH_GUIDE or not term:
                raise ValueError("Use --search quantity|process|method|model|case=TERM.")
            if kind == "quantity":
                result = benchmark({"target": term})
            else:
                result = {"software_leads": selection_leads.lookup(db, text=term),
                          "features": capability_kb.find_features(term=term, limit=8),
                          "papers": paper_cases.query(db, term=term)}
            log.append(dict(kind=kind, term=term, relaxation=SEARCH_GUIDE[kind], result=result))
    return log


def _action(row, handoff, record, base):
    ident, target = row["id"], row["target"]
    questions = [q for q in record["unknowns"] if q["status"] == "open"
                 and (not q.get("target_ids") or ident in q["target_ids"])]
    questions.sort(key=lambda q: not q["blocking"])
    missing = [field.split(".")[-1] for field in record["review"]["missing_fields"]
               if field.startswith(f"targets.{ident}.")]
    default = {"kind": "clarify", "operation": questions[0]["question"] if questions else
               ("请从原文或用户处确定 " + "、".join(missing) if missing else row["reason"]),
               "inputs": target.get("comparison") or "目标定义及对应资料位置",
               "output": "带出处的目标量和可选路线", "acceptance": target.get("acceptance") or "逐项核对目标及参照定义"}
    if handoff is None:
        return default
    keys = {"kind", "operation", "inputs", "output", "acceptance", "source_id", "checks", "missing", "gap_step"}
    if not isinstance(handoff, dict) or handoff.keys() - keys or handoff.get("kind") not in ACTIONS:
        raise ValueError(f"{ident}: invalid handoff fields or action.")
    for key in ("operation", "inputs", "output", "acceptance"):
        if not isinstance(handoff.get(key), str) or not handoff[key].strip():
            raise ValueError(f"{ident}: handoff requires {key}.")
    action = dict(handoff)
    kind = action["kind"]
    if "missing" in action and not isinstance(action["missing"], str):
        raise ValueError(f"{ident}: missing must be text.")
    if kind in ("confirm_trial", "read_existing"):
        sources = {s["id"]: s for s in record["sources"]}
        source = sources.get(action.get("source_id"))
        if not source or not source.get("locator"):
            raise ValueError(f"{ident}: identify the located source for the case or existing result.")
        checks = action.get("checks")
        if not isinstance(checks, dict) or set(checks) != set(DIMENSIONS):
            raise ValueError(f"{ident}: review definition, region, time, version and conditions.")
        for key, check in checks.items():
            if (not isinstance(check, dict) or set(check) != {"status", "detail"}
                    or check["status"] not in ("aligned", "different", "unknown")
                    or not isinstance(check["detail"], str) or not check["detail"].strip()):
                raise ValueError(f"{ident}: invalid comparability declaration for {key}.")
        action["source"] = source
        if kind == "read_existing":
            if not source.get("path") or not (base / source["path"]).is_file():
                raise ValueError(f"{ident}: read_existing needs a local result file relative to the requirements.")
            action["scope"] = "已有文件定位；读数及可比性须另行核对"
        elif (not (source.get("path") and (base / source["path"]).is_file() or source.get("url"))
              or "trial" not in record["intents"] or any(q["blocking"] for q in questions)
              or missing or any(c["status"] != "aligned" for c in checks.values())
              or not row["answered"] or row.get("requested_role") != "solver"
              or not any(r.get("declared_role") == "solver" and r["status"] == "candidate"
                         and not r.get("condition_conflicts") and not any(
                             gap["category"] == "implementation_gap" and not gap.get("condition_conflicts")
                             and all(gap.get(k) == r.get(k) for k in ("solver", "version", "model"))
                             for gap in row["selection_answer"]["gaps"])
                         for r in row["selection_answer"]["routes"])):
            raise ValueError(f"{ident}: trial plan needs trial intent, a bound solver candidate and a comparable case with no blocking unknowns.")
    elif kind == "develop":
        gaps = [g for g in row.get("benchmark", {}).get("project_gaps", [])
                if g["category"] == "implementation_gap" and g.get("scope") and g["source"]["locator"]
                and not g["condition_conflicts"] and g["step"] == action.get("gap_step")]
        if len(gaps) != 1:
            raise ValueError(f"{ident}: develop needs one scoped, evidenced project implementation gap at gap_step.")
        action["gap"] = gaps[0]
    return action


def assess(request, proposals, searches=(), base=Path(".")):
    record = (record_requirements({}, request) if "schema_version" in request
              else record_requirements(request))
    if not isinstance(proposals, dict) or not all(isinstance(v, dict) for v in proposals.values()):
        raise ValueError("proposals must map target IDs to bound benchmark requests.")
    bound = {key: {k: v for k, v in value.items() if k != "handoff"} for key, value in proposals.items()}
    sources = {s['id']: s for s in record['sources']}
    handoff_sources = {}
    for key, value in proposals.items():
        action = value.get('handoff')
        if isinstance(action, dict) and isinstance(action.get('source_id'), str):
            source = sources.get(action['source_id'])
            if source:
                handoff_sources[key] = [source]
    review = review_selection(record, bound, include_benchmark=True, base=base, handoff_sources=handoff_sources)
    for row in review["targets"]:
        row["methods"] = [m["id"] for m in record["original_methods"]
                          if row["id"] in m.get("target_ids", []) or
                          (not m.get("target_ids") and len(review["targets"]) == 1)]
        row["next_action"] = _action(row, proposals.get(row["id"], {}).get("handoff"), record, base)
    return {"schema_version": 1, "requirements": record, "searches": _discover(record, searches),
            "search_guide": SEARCH_GUIDE, "selection": review,
            "execution_authorized": False, "requested_target_validated": False}
