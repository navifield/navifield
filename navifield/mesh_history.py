"""Read previously reviewed mesh *summaries*. Never import an external tool for replay."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from uuid import uuid4


def save(path, payload):
    """Write once per immutable item. Never overwrite user paths."""
    with path.open("x", encoding="utf-8") as out:
        json.dump(payload, out, ensure_ascii=False, allow_nan=False, indent=2)


def local(path: Path) -> Path:
    """Require local, non-linked paths for inputs and output parents."""
    if ".." in path.parts or str(path).startswith(("\\\\", "//")):
        raise ValueError("请指定不含上级跳转的本地路径")
    path = path.absolute()
    if path.drive.startswith("\\\\"):
        raise ValueError("不接受网络路径")
    if os.name == "nt":
        from ctypes import windll

        if windll.kernel32.GetDriveTypeW(path.anchor) == 4:
            raise ValueError("不接受网络驱动器")
        if path.is_reserved() or any(
            ":" in p or p.endswith((" ", ".")) for p in path.parts[1:]
        ):
            raise ValueError("本地路径不明确")
    for item in (*reversed(path.parents), path):
        try:
            meta = item.lstat()
        except FileNotFoundError:
            continue
        if item.is_symlink() or getattr(meta, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"拒绝链接或重解析点 {item.name}")
    return path


def new_folder(project):
    folder = local(Path(project)) / ("mesh-loop-" + uuid4().hex[:12])
    folder.mkdir(parents=True, exist_ok=False)
    return folder


def _read(path, digests, optional=False):
    path = local(path)
    if optional and not path.exists():
        return []
    if not path.is_file() or path.stat().st_size > 32 * 1024**2:
        raise ValueError(f"需要 32 MiB 以内的记录文件 {path.name}")
    raw = path.read_bytes()
    digests[path.name] = hashlib.sha256(raw).hexdigest()
    records = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
        raise ValueError(f"记录格式错误 {path.name}")
    return records


def _recorded_pass(item):
    # A local correction may have no separate raw entry. Keep historical verdicts only.
    needed = (
        "jobs",
        "source",
        "fluid",
        "phase_match",
        "cad_matches_occt",
        "port_match",
        "reported",
        "verified",
        "original_admission",
    )
    phase = item.get("optimized") or {}
    flags = (
        "standard",
        "extended",
        "all_checks",
        "original_gate",
        "original_screen",
        "closed",
        "volume",
        "face_areas",
        "positions",
        "port_normals",
    )
    return (
        item["state"] == "complete"
        and all(item.get(k) is True for k in needed)
        and all(phase.get(k) is True for k in flags)
        and (not item.get("parent") or item.get("cumulative_shape") is True)
    )


def replay(path, project, sample=None):
    path = local(Path(path))
    source = path / "all-mesh.json" if path.is_dir() else path
    if source.name != "all-mesh.json":
        raise ValueError("请选择 all-mesh.json 或其所在目录")
    digests, defects, changes = {}, {}, {}
    history = _read(source, digests)
    for row in _read(source.with_name("defect-counts.json"), digests, optional=True):
        key = (row["sample"], row["rev"], row["phase"])
        if key in defects:
            raise ValueError("缺陷集合记录不唯一")
        defects[key] = row
    for row in _read(source.with_name("node-changes.json"), digests, optional=True):
        changes.setdefault(row["sample"], []).append(row)
    rows, samples, links = {}, {}, []
    for entry in history:
        label = entry["sample"]
        if sample is not None and label != sample:
            continue
        # Earlier Auto workspaces also used all-mesh.json, with different
        # acceptance rules. Missing fields do not mean a failed Curve check.
        if "phase_match" not in entry or "original_admission" not in entry:
            raise ValueError("历史格式不兼容，需含 phase_match 和 original_admission 的 Curve 复核记录")
        rev = entry["revision"]
        if (
            not isinstance(label, str)
            or not label
            or not re.fullmatch("[a-fA-F0-9]{7,64}", rev)
        ):
            raise ValueError("历史记录缺少样本或版本")
        key = (label, rev)
        if key in rows:
            raise ValueError("历史记录的样本和版本组合重复")
        passed = _recorded_pass(entry)
        rows[key] = {
            "mode": "replay",
            "native_run": False,
            "recorded_pass": passed,
            "historical_record": entry,
            "defects": {
                phase: defects[label, rev, phase]
                for phase in ("raw", "optimized")
                if (label, rev, phase) in defects
            },
        }
        count = samples.setdefault(label, {"records": 0, "passed": 0})
        count["records"] += 1
        count["passed"] += int(passed)
        if entry.get("parent"):
            links.append({"sample": label, "parent": entry["parent"], "revision": rev})
    if not rows:
        raise ValueError("没有匹配的网格记录")
    for link in links:
        parent = rows.get((link["sample"], link["parent"]))
        if not parent or parent["historical_record"].get("parent"):
            raise ValueError("找不到同一样本的原始父网格记录")
    folder = new_folder(project)
    for number, row in enumerate(rows.values(), 1):
        save(folder / f"trial-{number:03d}.json", row)
    passed = sum(s["passed"] for s in samples.values())
    summary = {
        "status": "replayed",
        "mode": "replay",
        "native_run": False,
        "solver_started": False,
        "records": len(rows),
        "passed": passed,
        "blocked": len(rows) - passed,
        "independent_trials": len(rows) - len(links),
        "linked_repairs": len(links),
        "links": links[:4],
        "details": str(folder),
        "note": "历史复核摘要，非本次原生运行。不同版本试验不计为自动重试。",
    }
    save(
        folder / "history.json",
        {
            **summary,
            "source": str(source),
            "sha256": digests,
            "samples": samples,
            "links": links,
            "node_changes_by_sample": {
                k: v for k, v in changes.items() if k in samples
            },
        },
    )
    return summary
