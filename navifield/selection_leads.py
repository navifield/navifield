"""Documented software starting points for selection-only questions."""
import json
from pathlib import Path

from . import chain_intake


# Broader search terms only. They never establish a target ID or a conversion.
SEARCH_TERMS = {
    "表面压力": (("静压", "压力", "压强", "static pressure", "pressure"),
               "核对测点在流体内或壁面、静压或总压、单位和基准。Pa 与无量纲 Cp 分开。"),
    "摩擦因子": (("沿程阻力因子", "沿程阻力系数", "摩阻因子", "pipe resistance factor"),
               "核对 Darcy 或 Fanning 定义及雷诺数基准。"),
}


def _expanded_match(groups, text):
    changes = []
    for group in groups:
        if any(chain_intake._mentions(term, text) for term in group):
            continue
        for indexed in group:
            variants, caution = SEARCH_TERMS.get(indexed, ((), ""))
            observed = next((term for term in variants if chain_intake._mentions(term, text)), None)
            if observed:
                changes.append(dict(observed=observed, searched=indexed, check=caution))
                break
        else:
            return None
    return changes


def _texts(values):
    return isinstance(values, list) and bool(values) and all(
        isinstance(value, str) and value.strip() for value in values
    )


def load_leads(db, source):
    from .capability_benchmark import _public_url

    db.execute("CREATE TABLE selection_leads (id TEXT PRIMARY KEY, body TEXT NOT NULL)")
    for path in sorted((Path(source) / "selection_leads").glob("*.json")):
        for card in json.loads(path.read_text(encoding="utf-8-sig")):
            if not all(isinstance(card.get(key), str) and card[key].strip()
                       for key in ("id", "solver", "solver_id", "version", "scope")):
                raise ValueError(f"Missing selection lead identity or scope in {path.name}")
            if not (_texts(card.get("targets")) and _texts(card.get("limitations"))
                    and card.get("terms") and all(_texts(group) for group in card["terms"])
                    and ("outside_scope" not in card or _texts(card["outside_scope"]))
                    and all(_texts(group) for group in card.get("conditions", {}).values())):
                raise ValueError(f"Invalid selection lead scope in {card['id']}")
            if not card.get("sources") or not all(
                _public_url(item.get("url")) and item.get("locator") and item.get("title")
                for item in card["sources"]
            ):
                raise ValueError(f"Missing selection lead source in {card['id']}")
            db.execute("INSERT INTO selection_leads VALUES (?,?)", (card["id"], json.dumps(card)))


def lookup(db, *, text="", targets=(), solver=None, version=None, conditions=None):
    # A user may point the API at a catalogue built by an earlier release.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='selection_leads'").fetchone():
        return []
    normalized = chain_intake._normalize(text)
    wanted = {t.strip().casefold() for t in targets}
    results = []
    for (body,) in db.execute("SELECT body FROM selection_leads ORDER BY id"):
        card = json.loads(body)
        if (solver and solver != card["solver_id"]) or (version and version != card["version"]):
            continue
        if any(key in (conditions or {}) and conditions[key] not in allowed
               for key, allowed in card.get("conditions", {}).items()):
            continue
        if any(chain_intake._mentions(word, normalized) for word in card.get("outside_scope", [])):
            continue
        changes = _expanded_match(card["terms"], normalized) if normalized else None
        matched = [name for name in card["targets"] if name.casefold() in wanted]
        if changes is None and not matched:
            continue
        results.append({
            "id": card["id"], "solver": card["solver"], "version": card["version"],
            "scope": card["scope"], "limitations": card["limitations"], "sources": card["sources"],
            "matched_by": ("terminology_lead" if changes else
                           "description" if changes is not None else "quantity_only"),
            "search_changes": changes or [],
            "matched_targets": matched, "source_kind": "catalogue_software_lead",
        })
    return results


def for_request(db, request):
    text = "\n".join(str(request.get(key, "")) for key in ("original_request", "description"))
    return lookup(db, text=text, targets=request.get("goals", []),
                  solver=request.get("solver"), version=request.get("version"))


def guidance(leads):
    if leads:
        message = "这些软件有相关公开资料。按目标说明各自能做哪一步、限制及还缺什么；已有数据可用时先评估读回方案。"
    else:
        message = "没有找到可直接采用的路线。目标已明确时，按物理过程和所需输出查软件资料；交代候选、依据和缺口，或说明查过的具体方案为何不适用。"
    return {"selection_leads": leads, "selection_guidance": message}
