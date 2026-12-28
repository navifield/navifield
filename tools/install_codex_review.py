"""Install the optional Codex CFD review skill with explicit, trusted local product roots."""

import argparse
import hashlib
import json
import os
import runpy
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SKILL = REPO / "skills" / "navifield-cfd"
PARTS = ("agents/openai.yaml", "scripts/nf.py", "SKILL.md")
OLD_RENDERER = "scripts/review_html.py"
LEGACY = (*PARTS, OLD_RENDERER)
BINDING = "scripts/local.json"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def check_path(path):
    path = path.expanduser().absolute()
    if ".." in path.parts or path.drive.startswith(("\\\\", "//")):
        raise ValueError(f"Choose a direct local path: {path}")
    for part in [*reversed(path.parents), path]:
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if (
            stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0)
            & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(f"Redirected path: {part}")
    return path


def workspace_file(directory):
    path = check_path(directory / "AGENTS.md")
    if not path.parent.is_dir():
        raise ValueError(f"Choose an existing workspace: {path.parent}")
    guide = (REPO / "tools/cfd-workspace.md").read_bytes()
    if path.exists() and (not path.is_file() or path.read_bytes() != guide):
        raise ValueError(
            f"Preserving existing instructions: {path}. Merge tools/cfd-workspace.md manually if desired."
        )
    return path, guide


def replace_managed(dest, fresh, contents, original):
    touched = []
    try:
        for name in (*PARTS, BINDING):
            target = dest / name
            if name not in original:
                if target.exists():
                    raise ValueError(f"Preserving local file: {target}")
                with target.open("xb") as stream:
                    stream.write(contents[name])
                touched.append(name)
                continue
            if target.read_bytes() != original[name]:
                raise ValueError(f"Concurrent edit: {target}")
            if contents[name] != original[name]:
                (fresh / name).replace(target)
                touched.append(name)
        # Move only the previously managed, unmodified legacy renderer.
        if OLD_RENDERER in original:
            path = check_path(dest / OLD_RENDERER)
            if path.read_bytes() != original[OLD_RENDERER]:
                raise ValueError(f"Concurrent edit: {path}")
            path.replace(fresh / OLD_RENDERER)
    except Exception:
        for name in reversed(touched):
            if (dest / name).read_bytes() == contents[name]:
                if name not in original:
                    (dest / name).unlink()
                    continue
                (fresh / name).write_bytes(original[name])
                (fresh / name).replace(dest / name)
        raise


def install(args):
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    dest = (
        args.skills_dir or home / "skills"
    ).expanduser().absolute() / "navifield-cfd"
    check_path(dest)
    guide = workspace_file(args.workspace) if args.workspace else None
    launcher = runpy.run_path(str(SKILL / "scripts/nf.py"))
    fingerprint = launcher["fingerprint"]
    contents = {rel: (SKILL / rel).read_bytes() for rel in PARTS}
    cfg = {
        "managed_by": "navifield-cfd/1",
        "files": {k: sha(v) for k, v in contents.items()},
    }
    prev = {}
    original = {}
    if dest.exists():
        if not args.update or not check_path(dest / BINDING).is_file():
            raise ValueError(
                "Destination exists. --update only replaces an intact managed installation."
            )
        original[BINDING] = (dest / BINDING).read_bytes()
        prev = json.loads(original[BINDING])
        if (
            not isinstance(prev, dict)
            or prev.get("managed_by") != "navifield-cfd/1"
            or not isinstance(prev.get("files"), dict)
            or set(prev.get("files", {})) not in (set(PARTS), set(LEGACY))
        ):
            raise ValueError("Unknown installation")
        cfg = {**prev, **cfg}
        for item in prev["files"]:
            target = check_path(dest / item)
            if target.resolve() != target or not target.is_file():
                raise ValueError(f"Invalid destination {target}")
            original[item] = target.read_bytes()
            if sha(original[item]) != prev["files"][item]:
                raise ValueError(f"Preserving local edit {target}")
    if args.without_pro:
        if args.pro_root or args.pro_python or args.pro_revision:
            raise ValueError("Do not combine --without-pro and Pro configuration")
        cfg.pop("pro", None)
    if not args.open_root and "open" not in cfg and args.pro_root:
        args.open_root = args.pro_root
        args.open_python = args.pro_python
    for key in ("open", "pro"):
        root = getattr(args, key + "_root")
        if not root:
            if getattr(args, key + "_revision") or getattr(args, key + "_python"):
                raise ValueError(
                    f"--{key}-root required when changing its label or interpreter"
                )
            continue
        revision = getattr(args, key + "_revision")
        python = getattr(args, key + "_python") or Path(sys.executable)
        root = check_path(root).resolve(strict=True)
        cfg[key] = {
            "root": str(root),
            "core_sha256": fingerprint(root, key),
            "python": str(python.absolute()),
            "revision": revision or "local",
        }
    if "open" not in cfg:
        raise ValueError("Supply --open-root for the shared Open package")
    if args.without_astra:
        cfg.pop("astra", None)
    elif args.astra_binding is not None:
        cfg["astra"] = launcher["check_binding"](cfg, check_path(args.astra_binding))
    elif "astra" in cfg:
        cfg["astra"] = launcher["check_binding"](cfg)
    contents[BINDING] = json.dumps(cfg, ensure_ascii=False, indent=2).encode("utf8")
    with tempfile.TemporaryDirectory(prefix="review-check-") as tmp:
        test = Path(tmp)
        for name in ("scripts/nf.py", BINDING):
            path = test / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(contents[name])
        check = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(test / "scripts/nf.py"), "status"],
            cwd=test,
            capture_output=True,
            check=False,
            encoding="utf8",
            timeout=50,
        )
        result = json.loads(check.stdout)
        for key in ("open", "pro"):
            if (key == "open" or args.pro_root) and not result[key]["available"]:
                raise ValueError(f"{key} failed preflight: {result[key]}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".nf-", dir=dest.parent) as tmp:
        fresh = Path(tmp) / dest.name
        for name, data in contents.items():
            path = fresh / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)
        if not prev:
            if dest.exists():
                raise FileExistsError(dest)
            fresh.rename(dest)
        else:
            replace_managed(dest, fresh, contents, original)
    if guide:
        path, data = guide
        if not path.exists():
            with path.open("xb") as stream:
                stream.write(data)
    print(
        json.dumps({"skill": str(dest), "checks": result}, ensure_ascii=False, indent=2)
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--astra-binding", type=Path, help="Explicit verified local Astra binding JSON"
    )
    group.add_argument(
        "--without-astra", action="store_true", help="Forget the local Astra binding"
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        help="Opt in an existing simulation workspace, never replace other AGENTS.md content",
    )
    parser.add_argument(
        "--skills-dir",
        type=Path,
        help="Parent of the new skill. Default CODEX_HOME/skills",
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="Refresh an intact managed skill, keeping omitted bindings.",
    )
    parser.add_argument(
        "--without-pro",
        action="store_true",
        help="Remove the optional enterprise binding, preserving its installed files.",
    )
    for product in ("open", "pro"):
        parser.add_argument(
            f"--{product}-root",
            type=Path,
            help="Trusted source tree or isolated installed package directory",
        )
        parser.add_argument(
            f"--{product}-python",
            type=Path,
            help="Interpreter with the product's dependencies, default current Python",
        )
        parser.add_argument(
            f"--{product}-revision",
            help="Optional build label to report with capability checks",
        )
    try:
        install(parser.parse_args())
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()
