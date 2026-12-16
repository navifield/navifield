"""Free-text search over the capability database in English and Chinese.

Exact lookups stay in ``capability_kb.query``. This module helps find the right
identifier: it knows common synonyms, ranks by how much of the question a record
covers, and reports words that match nothing.
"""

import json
import math
import re
import sqlite3
import unicodedata
from contextlib import closing
from pathlib import Path

from . import capability_kb, software_catalog

FIRST_CJK, LAST_CJK = chr(0x3400), chr(0x9FFF)
WORD = re.compile(f"[a-z0-9]+|[{FIRST_CJK}-{LAST_CJK}]+")
CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
STOP_WORDS = """a an and any are as at be by can compute calculate do does find for from get gets given has have
how i in into is it its large like me much my of on one or our out over per predict run set simulate simulation small some
solve that the their there these this through to under up use using want we what when where which with within would your
around inside onto between due during along across case model problem results result value values number study analysis"""
STOP_ZH = re.compile("计算|模拟|仿真|分析|预测|求解|如何|怎么|怎样|多少|什么|我想|需要|一个|一种|问题|里面|以及|进行|[的和与在中里对是有求想要用从到了及或]")
RECORD_LIMIT = 240


def _stem(word):
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


STOP_EN = frozenset(_stem(word) for word in STOP_WORDS.split())


def _words(text):
    text = unicodedata.normalize("NFKC", text).replace("+", " plus ")
    return [_stem(word) for word in WORD.findall(text.casefold())]


def _index(text):
    """Searchable text; forceCoeffs is found both as one word and as "force coeffs"."""
    words = _words(text)
    split = CAMEL.sub(" ", text)
    if split != text:
        words += ["|"] + _words(split)
    return " " + " ".join(words) + " "


def _phrase(text):
    joined = " ".join(_words(text))
    return joined if joined and joined[0] >= FIRST_CJK else f" {joined} "


def load_terms(db, source):
    """Store reviewed terms.

    ``groups`` hold phrases that mean the same; the first one names the group. ``related``
    works one way: when the question uses an ``asked`` phrase, also look for the others.
    """
    db.execute("CREATE TABLE search_terms (concept INTEGER, ordinal INTEGER, phrase TEXT NOT NULL, "
               "asked INTEGER NOT NULL, look_for INTEGER NOT NULL, PRIMARY KEY (concept, ordinal))")
    path = Path(source) / "search" / "terms.json"
    if not path.exists():
        return
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if data.get("schema_version") != 1 or not isinstance(data.get("groups"), list) or not isinstance(data.get("related"), list):
        raise ValueError("Invalid search terms")
    concepts = [[(phrase, 1, 1) for phrase in group] for group in data["groups"]]
    for row in data["related"]:
        concepts.append([(phrase, 1, 0) for phrase in row["asked"]] + [(phrase, 0, 1) for phrase in row["look_for"]])
    names = set()
    for concept, phrases in enumerate(concepts):
        if len(phrases) < 2 or not all(isinstance(phrase, str) and _words(phrase) for phrase, _, _ in phrases):
            raise ValueError(f"Invalid search term group: {phrases}")
        if len({(phrase, asked) for phrase, asked, _ in phrases}) != len(phrases):
            raise ValueError(f"Repeated phrase in search term group: {phrases[0][0]}")
        if phrases[0][1] and phrases[0][2] and phrases[0][0] in names:
            raise ValueError(f"Search term group named twice: {phrases[0][0]}")
        names.add(phrases[0][0])
        db.executemany("INSERT INTO search_terms VALUES (?, ?, ?, ?, ?)",
                       ((concept, i, *phrase) for i, phrase in enumerate(phrases)))


def _concepts(db, text):
    """Split the question into (name, equivalent phrases, whether it is a reviewed term)."""
    names, look_for, owners = {}, {}, {}
    for concept, phrase, asked, wanted in db.execute(
            "SELECT concept, phrase, asked, look_for FROM search_terms ORDER BY concept, ordinal"):
        names.setdefault(concept, phrase)
        if wanted:
            look_for.setdefault(concept, []).append(_phrase(phrase))
        if asked:
            owners.setdefault(_phrase(phrase), []).append(concept)
    remaining = " " + " ".join(_words(text)) + " "
    hits = {}
    # Longest phrases first, so "heat transfer coefficient" is not read as "coefficient".
    for phrase in sorted(owners, key=lambda p: (-len(p.strip()), p)):
        position = remaining.find(phrase)
        if position >= 0:
            for concept in owners[phrase]:
                hits.setdefault(concept, (position, phrase))
            remaining = remaining.replace(phrase, "  ")
    # The asker's own wording comes first; _match prefers it over synonyms.
    found = {}
    for concept, (position, used) in hits.items():
        key = used if used not in look_for[concept] else names[concept]
        found.setdefault(key.strip(), (position, key.strip(), [used], True))[2].extend(p for p in look_for[concept] if p != used)
    found = list(found.values())
    for word in remaining.split():
        if word[0] >= FIRST_CJK:
            found += [(remaining.find(part), part, [part], False) for part in STOP_ZH.sub(" ", word).split() if len(part) > 1]
        elif word not in STOP_EN and len(word) > 1:
            found.append((remaining.find(f" {word} "), word, [f" {word} "], False))
    unique = {}
    for _, name, phrases, reviewed in sorted(found, key=lambda item: item[0]):
        unique.setdefault(name, (name, phrases, reviewed))
    return list(unique.values())


def _join(*values):
    parts = []
    for value in values:
        if isinstance(value, dict):
            parts.append(_join(*value.values()))
        elif isinstance(value, (list, tuple)):
            parts.append(_join(*value))
        elif value is not None:
            parts.append(str(value))
    return " / ".join(part for part in parts if part)


def _documents(db):
    """Yield (section, card, [(weight, text), ...]) for every searchable record."""
    for (body,) in db.execute("SELECT body FROM capabilities ORDER BY id"):
        row = json.loads(body)
        outputs = [[q["id"], q.get("aliases", [])] for q in row["outputs"]]
        yield "records", dict(
            type="capability", id=row["id"], solver=row["solver"], version=row["version"], text=row["scope"],
            has_run_record=bool(row["evidence"]["integration"] or row["evidence"]["workstation"]),
            show=f"navifield capabilities show {row['id']}",
        ), [(5, _join(outputs)), (4, _join(row["id"].split(".", 1)[-1], row["module"])), (2, _join(row["conditions"], row["scope"])),
            (3, row["solver"]), (1, _join(row["inputs"], row["validation"]))]
    for domain, solver, version, model, body in db.execute("SELECT * FROM model_profiles ORDER BY domain, solver, model"):
        row = json.loads(body)
        yield "records", dict(
            type="model", id=model, solver=solver, version=version, text=row["label"],
            show=f"navifield capabilities model-profiles --domain {domain} --solver {solver} --model {model}",
        ), [(4, _join(row["label"], model, row.get("outputs"))), (4, _join(row["goals"], row["mechanisms"])), (3, solver),
            (2, _join(domain, row["conditions"], row.get("assumptions"))), (1, _join(row["inputs"]))]
    for solver, version, target, role, body in db.execute("SELECT * FROM target_profiles ORDER BY target, solver"):
        row = json.loads(body)
        yield "records", dict(
            type="target", id=target, solver=solver, version=version, text=row["model"],
            show=f"navifield capabilities target-inventory --target {target} --solver {solver}",
        ), [(5, target), (3, _join(row["model"], solver)), (2, row["applicability"]), (1, _join(row.get("inputs")))]
    for solver, version, chain, scope, spec in db.execute(
            "SELECT c.solver, c.version, c.chain, json_extract(c.body, '$.scope'), p.body FROM device_chains c "
            "JOIN chain_specs p USING (domain, chain) ORDER BY c.chain, c.solver"):
        row = json.loads(spec)
        yield "records", dict(
            type="chain", id=chain, solver=solver, version=version, text=row["title"],
            show=f"navifield capabilities chain-inventory --chain {chain} --solver {solver}",
        ), [(4, _join(chain, row["title"], row["goals"])), (3, _join(row["mechanisms"], solver)), (2, _join(scope, row["conditions"]))]
    for (body,) in db.execute("SELECT body FROM paper_cases ORDER BY id"):
        row = json.loads(body)
        yield "papers", dict(
            id=row["id"], doi=row["doi"], year=row["year"], software=row["software"], text=row["title"],
            show=f"navifield capabilities paper-cases --id {row['id']}",
        ), [(4, _join(row["title"], row.get("keywords"), row["targets"])), (3, _join(row["industry"], row["software"])),
            (1, _join(row["conditions"], row["model_chain"]))]
    for row in software_catalog.records(db):
        labels = [software_catalog.DOMAINS[d] for d in row["domains"]]
        yield "software", dict(
            software_catalog.compact(row), show=f"navifield capabilities software --id {row['id']}",
        ), [(5, _join(row["name"], row["id"], row["keywords"])), (4, _join(labels)), (3, _join(row["summary"]))]


def _features(db, solver):
    for owner, version, ident, name, section, status in db.execute(
            "SELECT solver, version, id, name, section, status FROM features WHERE ? IS NULL OR solver = ?", (solver, solver)):
        yield dict(id=ident, solver=owner, version=version, name=name, status=status), [(4, name), (1, section), (2, owner)]


def _match(fields, concepts):
    """Best field weight for each concept, 0 when it does not occur, with a small bonus for the asker's own words."""
    texts = [(weight, _index(text)) for weight, text in fields if text]
    return [max((weight + (phrases[0] in text) * 0.5 for weight, text in texts
                 if any(phrase in text for phrase in phrases)), default=0) for _, phrases, _ in concepts]


def _score(hits, weights, minimum):
    """Reward strong fields, scaled by the share of the question covered; a small share counts as no match."""
    share = sum(weight for weight, hit in zip(weights, hits) if hit) / (sum(weights) or 1)
    return sum(weight * hit for weight, hit in zip(weights, hits)) * share if share >= minimum else 0


def _rank(scored, limit, minimum=0.4):
    ranked = sorted(((score, card) for score, card in scored if score), key=lambda item: (-item[0], item[1]["id"]))
    return [card for score, card in ranked if score >= minimum * ranked[0][0]][:limit]


def _shorten(card):
    text = " ".join(card.get("text", "").split())
    if len(text) > RECORD_LIMIT:
        card = dict(card, text=text[:RECORD_LIMIT].rstrip() + "…")
    return card


def search(text, solver=None, database=capability_kb.DATABASE, *, limit=8):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Enter a quantity, a physical process or a question")
    if not 1 <= limit <= 50:
        raise ValueError("limit must be 1..50")
    with closing(capability_kb.connect(database)) as db:
        try:
            concepts = _concepts(db, text)
            documents = list(_documents(db))
        except sqlite3.OperationalError as exc:
            raise ValueError(f"This database was built without search support; rebuild it ({exc})") from exc
        if solver is not None:
            known = {s for (s,) in db.execute("SELECT DISTINCT solver FROM capabilities")}
            if solver not in known:
                raise ValueError(f"Unknown solver. Choose from: {', '.join(sorted(known))}")
        matched = []
        for section, card, fields in documents:
            hits = _match(fields, concepts)
            card["matched"] = [name for (name, _, _), hit in zip(concepts, hits) if hit]
            matched.append((section, card, hits))
        features = [(card, _match(fields, concepts)) for card, fields in _features(db, solver)] if concepts else []
    counts = [sum(bool(hits[i]) for _, _, hits in matched) for i in range(len(concepts))]
    # Rare words say more, and a reviewed engineering term says more than an ordinary word.
    understood = any(reviewed and count for count, (_, _, reviewed) in zip(counts, concepts))
    weights = []
    for count, (_, _, reviewed) in zip(counts, concepts):
        rarity = math.log(1 + len(matched) / count) if count else 0
        weights.append(rarity and (1.5 + rarity if reviewed else rarity * (0.25 if understood else 1)))
    in_features = [any(hits[i] for _, hits in features) for i in range(len(concepts))]
    for minimum in (0.4, 0.15):  # Accept partial matches only when nothing covers the question better.
        sections = {name: [(_score(hits, weights, minimum), card) for section, card, hits in matched if section == name]
                    for name in ("records", "papers", "software")}
        if any(score for name in ("records", "software") for score, _ in sections[name]):
            break
    # A package also counts as relevant through its own matching records, and NaviField can help more with those.
    best = {}
    for score, card in sections["records"]:
        if score > best.get(card["solver"], (0, None))[0]:
            best[card["solver"]] = score, card["matched"]
    for score, card in sections["software"]:
        if not score and card["id"] in best:
            card["matched"] = best[card["id"]][1]
    sections["software"] = [(max(score, 0.6 * best.get(card["id"], (0, None))[0]) * (1.1 if "indexed_version" in card else 1), card) for score, card in sections["software"]]
    if solver is not None:
        sections["records"] = [(score, card) for score, card in sections["records"] if card["solver"] == solver]
        sections["software"] = [(score, card) for score, card in sections["software"] if card["id"] == solver]
        sections["papers"] = []
    feature_weights = [weight or 1 for weight in weights]
    result = {
        "query": text.strip(),
        "understood_as": [name for name, _, _ in concepts],
        "not_found": [name for (name, _, _), count, feature in zip(concepts, counts, in_features) if not count and not feature],
        "software": _rank(sections["software"], 5),
        "records": [_shorten(card) for card in _rank(sections["records"], limit)],
        "papers": _rank(sections["papers"], 3),
        "features": _rank([(_score(hits, feature_weights, 0.4), card) for card, hits in features], 5),
    }
    if not any(result[name] for name in ("software", "records", "papers", "features")):
        result["note"] = ("No match in this database. That does not show that no open-source solver can do it. "
                          "Try a quantity such as 'pressure drop', or list fields with 'navifield capabilities software --domains'.")
    return result
