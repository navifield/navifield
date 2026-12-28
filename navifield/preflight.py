"""Read-only OpenFOAM import planning for local, trusted cases. No service or solve."""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import zlib
from collections import Counter
from pathlib import Path

from . import foam_case as deck
from .foam_case import _is_link_or_reparse, existing
from .foam_checks import _blocks, _direct, _entry, control_settings

_SOURCE_NAMES = {
    "fvOptions",
    "fvModels",
    "fvConstraints",
    "MRFProperties",
    "porosityProperties",
    "radiationProperties",
}
_LIBS = re.compile(r"\b\w*libs\s*\(([^()]*)\)\s*;", re.IGNORECASE)
_LIB_KEY = re.compile(r"\b\w*libs\b", re.IGNORECASE)
_LIB_ITEM = r'(?:"[^"\\\r\n]+"|[^\s"\\();]+)'
_LIB_ITEMS = re.compile(rf"(?:{_LIB_ITEM}(?:\s+{_LIB_ITEM})*)?")
_POSTPROCESS = {"surfaceFieldValue", "writeCellCentres", "writeCellVolumes"}
_TYPE = re.compile(r"\btype\s+([\w:.-]+)\s*;")
_TOPOLOGY = {deck.MESH + k for k in ("points", "faces", "owner", "neighbour")}


def _local_directory(path: Path) -> Path:
    """Check ancestors before resolving. Never descend into a linked root."""
    if ".." in path.parts or str(path).startswith(("\\\\", "//")):
        raise ValueError("需要无上级跳转的本地目录")
    if os.name == "nt" and (
        (path.drive and not path.is_absolute())
        or path.is_reserved()
        or any(
            ":" in part or part.endswith((" ", "."))
            for part in path.parts[1 if path.anchor else 0 :]
        )
    ):
        raise ValueError("本地目录路径不明确")
    absolute = path.absolute()
    if absolute.drive.startswith("\\\\") or absolute.parent == absolute:
        raise ValueError("请指定本地工程，不可扫描整盘")
    if os.name == "nt":
        from ctypes import windll

        if windll.kernel32.GetDriveTypeW(absolute.anchor) == 4:  # DRIVE_REMOTE
            raise ValueError("网络驱动器不支持离线预检，请使用本地副本")
    for part in (*reversed(absolute.parents), absolute):
        if _is_link_or_reparse(part):
            raise ValueError("链接或重解析点，请指定已确认的本地实体目录或独立副本")
    if not absolute.is_dir():
        raise ValueError("需要本地算例目录")
    return absolute.resolve(strict=True)


def _check_entry(path: Path) -> os.stat_result:
    info = path.lstat()
    if _is_link_or_reparse(path):
        raise ValueError(f"拒绝链接或重解析点 {path.name}")
    if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
        raise ValueError(f"拒绝硬链接 {path.name}")
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise ValueError(f"拒绝特殊文件 {path.name}")
    return info


def _check_inputs(root: Path):
    """Validate the input trees before reading any dictionary."""
    pending = [root]
    count = 0
    while pending:
        current = pending.pop()
        for path in current.iterdir():
            if current == root and os.path.normcase(path.name) not in {
                "system",
                "constant",
                "0",
            }:
                if re.fullmatch(deck.NUMBER, path.name):
                    _check_entry(path)
                continue
            info = _check_entry(path)
            count += 1
            if count > 20000:
                raise ValueError("工程输入文件过多")
            if stat.S_ISDIR(info.st_mode):
                pending.append(path)
            elif (
                info.st_size > 128 * 1024**2
                and path.relative_to(root).as_posix() not in _TOPOLOGY
            ):
                raise ValueError(f"超出预检字典大小限制 {path.name}")


def _dependencies(root: Path, result: dict):
    names = set(deck.discover(root))
    result["extra_sources"] = sorted(
        k for k in names if k.split("/")[-1] in _SOURCE_NAMES
    )
    additional = {
        deck.CONTROL,
        deck.MOTION,
        deck.SCHEMES,
        deck.SOLUTION,
        deck.MATERIAL,
        deck.THERMO,
        deck.TURB,
        "constant/physicalProperties",
        "constant/momentumTransport",
        "system/functions",
        *result["extra_sources"],
    }
    for name in sorted(names):
        field = name.startswith("0/")
        mesh = name == deck.MESH + "boundary"
        if not field and not mesh and name not in additional:
            continue
        try:
            text = deck.clean(deck.masked(existing(root, name).read_bytes()))
        except ValueError:
            result.setdefault("unreadable_metadata", []).append(name)
            continue
        groups = _LIBS.findall(text)
        if _LIB_KEY.search(_LIBS.sub("", text)) or any(
            not _LIB_ITEMS.fullmatch(group.strip()) for group in groups
        ):
            result.setdefault("unreadable_metadata", []).append(name)
        libs = {
            item.strip('"')
            for group in groups
            for item in re.findall(r'"[^"]+"|[^\s"]+', group)
        }
        if libs:
            result["library_files"][name] = sorted(libs)
        if name == deck.CONTROL:
            try:
                top = control_settings(text)
            except ValueError:
                if name not in result.get("unreadable_metadata", []):
                    result.setdefault("unreadable_metadata", []).append(name)
                continue
            for key in ("application", "solver"):
                result[key] = deck.scalar(top, key) or None
        if not field and not mesh:
            continue
        if field:
            if "boundaryField" not in text:
                continue
            text = text.split("boundaryField", 1)[1]
        for kind in sorted(set(_TYPE.findall(text)) - deck.BOUNDARIES):
            result["unsupported_boundaries"].append({"file": name, "type": kind})
    result["libraries"] = sorted(
        {lib for group in result["library_files"].values() for lib in group}
    )


def _standard_postprocessing(control):
    """Allow the reviewed field library only on explicit, named postprocessors."""
    keyword = re.compile(
        r'\blibs\s*\(\s*(?:fieldFunctionObjects|"fieldFunctionObjects")\s*\)\s*;'
    )
    accepted = 0
    functions = _blocks(control).get("functions", "")
    for body in _blocks(functions).values():
        if keyword.search(_direct(body)):
            if _entry(_direct(body), "type") not in _POSTPROCESS:
                return False
            accepted += 1
    return accepted > 0 and accepted == len(_LIBS.findall(control))


def _require_supported_dependencies(root, result):
    """Only reviewed declarations may reach the literal planner. Never load libraries."""
    if result.get("unreadable_metadata"):
        raise ValueError("无法完整核对输入元数据，仅可查看")
    if result["extra_sources"]:
        raise ValueError("存在附加源项或参考系，不能忽略")
    for name, libraries in result["library_files"].items():
        if name == deck.CONTROL and libraries == ["fieldFunctionObjects"]:
            control = deck.clean(existing(root, name).read_text(encoding="utf-8-sig"))
            if _standard_postprocessing(control):
                continue
        # The motion dictionary is separately checked for the exact solver and syntax.
        if name == deck.MOTION and set(libraries) <= {
            "libfvMotionSolvers",
            "libfvMotionSolvers.dll",
        }:
            continue
        raise ValueError(f"存在未核验的动态库，仅可查看　{name}")


def inspect_case(root: Path) -> dict:
    result = {
        "path": str(root),
        "application": None,
        "solver": None,
        "libraries": [],
        "library_files": {},
        "extra_sources": [],
        "unsupported_boundaries": [],
    }
    try:
        root = _local_directory(root)
        _check_inputs(root)
        _dependencies(root, result)
        try:
            _require_supported_dependencies(root, result)
            apps = deck.plan(root)
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            result.update(
                status="read_only",
                reason=str(exc),
                next_action="保留原设置，核对原生版本和未支持项，可先复核已有结果",
            )
        else:
            result.update(
                status="plannable",
                planned_applications=apps,
                reason="可生成工作台计划，尚未求解",
                next_action="核对物理设置与资源，确认后另建工况",
            )
    except (
        OSError,
        ValueError,
        KeyError,
        IndexError,
        OverflowError,
        RuntimeError,
        EOFError,
        zlib.error,
    ) as exc:
        result.update(
            status="error", reason=str(exc), next_action="核对本地输入目录及文件"
        )
    return result


def _scan(root: Path):
    pending = [_local_directory(root)]
    seen = 0
    while pending:
        folder = pending.pop()
        seen += 1
        if seen > 4096:
            raise ValueError("扫描超过 4096 个目录，请缩小范围")
        try:
            if stat.S_ISDIR(_check_entry(folder / "system").st_mode):
                (folder / deck.CONTROL).lstat()
                yield folder
                continue
        except FileNotFoundError:
            pass
        children = []
        for item in folder.iterdir():
            if not item.name.startswith(".") and stat.S_ISDIR(
                _check_entry(item).st_mode
            ):
                children.append(item)
        pending.extend(sorted(children, reverse=True))


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--scan", action="store_true", help="Find case roots by system/controlDict"
    )
    parser.add_argument("paths", type=Path, metavar="CASE_DIR", nargs="+")


def collect(paths: list[Path], scan: bool = False) -> dict:
    """Inspect local inputs without printing, opening a solver or changing the tree."""
    cases = []
    for item in paths:
        try:
            dirs = list(_scan(item)) if scan else [item]
            if not dirs:
                raise ValueError("未找到 system/controlDict")
        except (OSError, ValueError, RuntimeError) as exc:
            cases.append({"path": str(item), "status": "error", "reason": str(exc)})
            continue
        cases.extend(inspect_case(folder) for folder in dirs)
    counts = Counter(case["status"] for case in cases)
    return {
        "schema": "navifield.preflight/1",
        "solver_started": False,
        "counts": counts,
        "cases": cases,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    add_arguments(parser)
    args = parser.parse_args(argv)
    payload = collect(args.paths, scan=args.scan)
    print(
        json.dumps(
            payload, ensure_ascii=sys.stdout.encoding != "utf-8", separators=(",", ":")
        )
    )
    return 2 if payload["counts"]["error"] else 0


if __name__ == "__main__":
    sys.exit(main())
