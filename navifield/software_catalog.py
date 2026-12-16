"""Catalogue of open-source simulation packages, including those without capability records."""

import json
import re
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

KINDS = ("solver", "framework", "mesher", "coupler", "visualizer")
WINDOWS = ("native", "wsl", "not_supported")
DOMAINS = {
    "cfd_incompressible": ("incompressible flow", "不可压流动"),
    "cfd_compressible": ("compressible flow", "可压缩流动"),
    "turbulence": ("turbulent flow", "湍流"),
    "multiphase_flow": ("multiphase flow", "多相流"),
    "free_surface_flow": ("free surface flow", "自由液面流动"),
    "heat_transfer": ("heat transfer", "传热"),
    "conjugate_heat_transfer": ("conjugate heat transfer", "共轭传热"),
    "combustion": ("combustion", "燃烧"),
    "chemical_kinetics": ("chemical kinetics", "化学动力学"),
    "fire_smoke": ("fire and smoke", "火灾与烟气"),
    "structural_mechanics": ("structural mechanics", "结构力学"),
    "structural_dynamics": ("structural dynamics and vibration", "结构动力学与振动"),
    "contact_mechanics": ("contact mechanics", "接触力学"),
    "geomechanics": ("geomechanics", "岩土力学"),
    "porous_media": ("porous media flow", "多孔介质流动"),
    "groundwater": ("groundwater", "地下水"),
    "reservoir": ("petroleum and storage reservoirs", "油气与封存储层"),
    "electromagnetics_low_frequency": ("static and low-frequency electromagnetics", "静态与低频电磁"),
    "electromagnetics_high_frequency": ("high-frequency and wave electromagnetics", "高频与波动电磁"),
    "acoustics": ("acoustics", "声学"),
    "fluid_structure_interaction": ("fluid-structure interaction", "流固耦合"),
    "particles_dem": ("granular particles, discrete elements", "颗粒与离散元"),
    "molecular_dynamics": ("molecular dynamics", "分子动力学"),
    "electrochemistry_battery": ("batteries", "电池"),
    "wind_turbine": ("wind turbines", "风力机"),
    "offshore_hydrodynamics": ("waves and offshore structures", "波浪与海工结构"),
    "shape_optimization": ("shape optimization", "外形优化"),
    "pde_framework": ("user-defined partial differential equations", "自定义偏微分方程"),
    "meshing": ("mesh generation", "网格生成"),
    "coupling": ("coupling of separate solvers", "求解器耦合"),
    "postprocessing": ("visualization of results", "结果可视化"),
}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _url(value):
    return _text(value) and urlsplit(value).scheme == "https" and bool(urlsplit(value).hostname)


def _validate(row):
    if not _text(row.get("id")) or not re.fullmatch(r"[a-z][a-z0-9_]*", row["id"]) or not _text(row.get("name")):
        raise ValueError("Expected a lower-case id and a name")
    if row.get("kind") not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    domains = row.get("domains")
    if not isinstance(domains, list) or not domains or len(set(domains)) != len(domains) or not set(domains) <= set(DOMAINS):
        raise ValueError("Expected known, unique domains")
    for key in ("summary", "check_first"):
        if not isinstance(row.get(key), dict) or not all(_text(row[key].get(lang)) for lang in ("en", "zh")):
            raise ValueError(f"Expected {key} in English and Chinese")
    if not isinstance(row.get("keywords"), list) or not all(_text(item) for item in row["keywords"]):
        raise ValueError("Expected a keyword list")
    license_ = row.get("license")
    if not isinstance(license_, dict) or not _text(license_.get("id")) or not _url(license_.get("source")):
        raise ValueError("Expected a license id and its source")
    links = row.get("links")
    if (not isinstance(links, dict) or not all(_url(links.get(key)) for key in ("home", "documentation"))
            or not (links.get("repository") is None or _url(links["repository"]))):
        raise ValueError("Expected home, documentation and repository links")
    release = row.get("release")
    if not isinstance(release, dict) or not _text(release.get("version")) or not _url(release.get("source")):
        raise ValueError("Expected a release version and its source")
    if release.get("date") is not None:
        date.fromisoformat(release["date"])
    date.fromisoformat(row["checked_on"])
    evidence = row.get("evidence")
    if not isinstance(evidence, list) or not evidence or not all(
            isinstance(item, dict) and _url(item.get("source")) and _text(item.get("scope")) for item in evidence):
        raise ValueError("Expected evidence with source and scope")
    if "windows" in row and (row["windows"].get("support") not in WINDOWS or not _url(row["windows"].get("source"))):
        raise ValueError("Expected Windows support with its source")


def load_software(db, source):
    db.executescript("""
        CREATE TABLE software (
            id TEXT PRIMARY KEY, kind TEXT NOT NULL, indexed_solver TEXT UNIQUE, body TEXT NOT NULL);
        CREATE TABLE software_domains (
            domain TEXT NOT NULL, software TEXT NOT NULL REFERENCES software(id), PRIMARY KEY (domain, software));
    """)
    solvers = {solver for (solver,) in db.execute("SELECT DISTINCT solver FROM capabilities")}
    files = sorted((Path(source) / "software").glob("*.json"))
    for path in files:
        row = json.loads(path.read_text(encoding="utf-8-sig"))
        try:
            _validate(row)
            if row["id"] != path.stem:
                raise ValueError("The file name must match the id")
            if row.get("indexed_solver") is not None and row["indexed_solver"] not in solvers:
                raise ValueError("indexed_solver has no capability records")
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"{path.name}: {exc}") from exc
        db.execute("INSERT INTO software VALUES (?, ?, ?, ?)",
                   (row["id"], row["kind"], row.get("indexed_solver"), json.dumps(row, ensure_ascii=False)))
        db.executemany("INSERT INTO software_domains VALUES (?, ?)", ((domain, row["id"]) for domain in row["domains"]))
    listed = {solver for (solver,) in db.execute("SELECT indexed_solver FROM software WHERE indexed_solver IS NOT NULL")}
    if files and listed != solvers:
        raise ValueError(f"Indexed solvers missing from the software catalogue: {sorted(solvers - listed)}")


def records(db):
    """Return full entries with what the capability database knows about each package."""
    indexed = {solver: {"version": version, "capabilities": count} for solver, version, count in db.execute(
        "SELECT solver, max(version), count(*) FROM capabilities GROUP BY solver")}
    result = []
    for (body,) in db.execute("SELECT body FROM software ORDER BY id"):
        row = json.loads(body)
        known = indexed.get(row.get("indexed_solver"))
        row["depth"] = "capability_records" if known else "catalogue_only"
        if known:
            row["indexed"] = known
        result.append(row)
    return result


def compact(row):
    item = {key: row[key] for key in ("id", "name", "kind", "depth")}
    item["summary"] = row["summary"]
    item["license"] = row["license"]["id"]
    item["latest_release"] = row["release"]["version"]
    if "indexed" in row:
        item["indexed_version"] = row["indexed"]["version"]
    return item


def query(db, *, identifier=None, domain=None, kind=None):
    rows = records(db)
    if identifier is not None:
        for row in rows:
            if row["id"] == identifier:
                return row
        raise ValueError(f"Unknown software: {identifier}")
    if domain is not None and domain not in DOMAINS:
        raise ValueError(f"Unknown domain. Choose from: {', '.join(DOMAINS)}")
    return [compact(row) for row in rows
            if (domain is None or domain in row["domains"]) and (kind is None or row["kind"] == kind)]


def domains(db):
    counts = dict(db.execute("SELECT domain, count(*) FROM software_domains GROUP BY domain"))
    return [{"domain": key, "en": en, "zh": zh, "packages": counts.get(key, 0)} for key, (en, zh) in DOMAINS.items()]
